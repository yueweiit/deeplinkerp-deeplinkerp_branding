"""DingTalk's internal-app workflow API and the immutable, bilingual order form."""

import json
import os
from decimal import Decimal
from time import time
from uuid import uuid4

import frappe
import requests
from frappe.utils import get_url_to_form

from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms

TITLE = "集团采购订单审批 / Aprobación de órdenes de compra del grupo"
LABELS = {
	"key": "ERP 核验编号 / Referencia de control ERP",
	"order": "采购订单 / Orden de compra",
	"revision": "版本 / Revisión",
	"beneficiary": "服务主体 / Empresa beneficiaria",
	"company": "业务单元 / Unidad de negocio",
	"supplier": "供应商 / Proveedor",
	"currency": "币种 / Moneda",
	"total": "订单金额 / Importe de la orden",
	"items": "采购明细 / Partidas de compra",
}
BASE = "https://api.dingtalk.com/v1.0"
OLD_PURCHASE = "PROC-BFDF6F09-4551-43B3-8C55-537AA74A241B"


def _order_label(label):
	# DingTalk keeps the field names used at the time an instance was created.
	return LABELS["company"] if label == "采购签约主体 / Empresa contratante" else label


class DingError(Exception):
	"""Safe operator message. No request headers, tokens or provider response bodies."""


class Rejected(DingError):
	"""The provider explicitly rejected the request without creating an instance."""


def setting(key):
	return (os.environ.get(key.upper()) or frappe.conf.get(key) or "").strip()


def credentials():
	key, secret = (setting("group_purchase_dingtalk_" + s) for s in ("app_key", "app_secret"))
	if not key and not secret:
		key, secret = setting("dingtalk_app_key"), setting("dingtalk_app_secret")
	if not key or not secret:
		raise DingError("Configure the DingTalk purchasing application's credentials.")
	return key, secret


def validated_settings():
	corp = setting("dingtalk_corp_id") or setting("overseas_costing_dingtalk_corp_id")
	template = setting("group_purchase_dingtalk_process") or frappe.db.get_single_value(
		"Buying Settings", "custom_group_dingtalk_template"
	)
	from .operating_oa_source import PROCESS_CODES as expense_sources
	from .purchase_source_contract import PROCESS_CODES as purchase_sources

	if (
		not corp
		or not template
		or not template.startswith("PROC-")
		or template
		in {*purchase_sources, *expense_sources, OLD_PURCHASE, "PROC-7E3AC885-C5B6-46B5-9580-E4D197933A9A"}
	):
		terms.fail("Configure the dedicated group purchase order template in DingTalk.")
	try:
		credentials()
	except DingError as e:
		terms.fail(str(e))
	return {"corp": corp, "process": template}


def routing_snapshot(route, buyer):
	finance = sorted(routes.binding(person) for person in route["finance"].splitlines())
	sender = routes.binding(buyer)
	if sender in finance:
		terms.fail("The submitting buyer cannot approve their own DingTalk order.")
	return {
		**validated_settings(),
		"buyer": buyer,
		"sender": sender,
		"boss": route["boss"],
		"finance": finance,
	}


def decimal_text(value):
	return format(Decimal(str(value)), "f")


def new_dispatch(doc, state, order, revision=1):
	routing = state["submission"]["routing"]
	key = uuid4().hex
	parts = []
	for line in order.items:
		parts.append(
			f"{line.item_code} · {line.item_name} · {line.description or ''} | "
			f"{decimal_text(line.qty)} {line.uom} × {decimal_text(line.rate)} = {decimal_text(line.amount)}"
		)
	fields = {
		"key": key,
		"order": order.name,
		"revision": str(revision),
		"beneficiary": doc.beneficiary_company,
		"company": order.company,
		"supplier": order.supplier,
		"currency": order.currency,
		"total": decimal_text(order.grand_total),
		"items": "\n".join(parts),
	}
	payload = {
		**routing,
		"fields": fields,
		"url": get_url_to_form("Purchase Order", order.name),
		"coordinator": state.get("coordinator"),
	}
	return {
		"revision": revision,
		"approval_key": key,
		"approval_state": "Queued",
		"approval_payload": rec.encode(payload),
	}


def form_definition():
	fields = []
	for key, label in LABELS.items():
		props = {"label": label, "required": True, "bizAlias": "erp_purchase_" + key}
		kind = "TextareaField" if key == "items" else "TextField"
		if key == "beneficiary":
			kind = "DDSelectField"
			props["options"] = [
				{"key": name, "value": name}
				for name in frappe.get_all("Company", pluck="name", order_by="name")
			]
		fields.append({"componentType": kind, "props": props})
	return {"name": TITLE, "templateConfig": {"hidden": True}, "formComponents": fields}


def _call(method, url, **kwargs):
	try:
		response = requests.request(method, url, timeout=(5, 18), allow_redirects=False, **kwargs)
		data = response.json()
	except (requests.RequestException, ValueError):
		raise DingError("DingTalk did not return a verifiable response.") from None
	if response.status_code in (400, 401, 403, 404, 422):
		code = (
			str(data.get("code") or response.status_code)[:100]
			if isinstance(data, dict)
			else str(response.status_code)
		)
		raise Rejected(f"DingTalk rejected the request ({code}).")
	if (
		not isinstance(data, dict)
		or not response.ok
		or data.get("errcode") not in (None, 0)
		or data.get("success") is False
	):
		raise DingError(f"DingTalk rejected the request (HTTP {response.status_code}).")
	return data


class Client:
	def __init__(self):
		key, secret = credentials()
		token = _call("POST", BASE + "/oauth2/accessToken", json={"appKey": key, "appSecret": secret}).get(
			"accessToken"
		)
		if not token:
			raise DingError("DingTalk authorization failed.")
		self.headers = {"x-acs-dingtalk-access-token": token}

	def api(self, method, path, **kwargs):
		return _call(method, BASE + path, headers=self.headers, **kwargs)

	def controls(self, process, beneficiary=None):
		schema = self.api("GET", "/workflow/forms/schemas/processCodes", params={"processCode": process}).get(
			"result", {}
		)
		if (
			schema.get("name") != TITLE
			or schema.get("formCode") != process
			or schema.get("status") != "PUBLISHED"
		):
			raise DingError("The active DingTalk template is not the group purchase order template.")
		fields = {}
		for row in schema.get("schemaContent", {}).get("items", []):
			props = row.get("props") or {}
			label = _order_label(props.get("label"))
			if label in LABELS.values():
				if label in fields or not props.get("id"):
					raise DingError("Check the fields in the DingTalk order template.")
				if beneficiary and label == LABELS["beneficiary"]:
					options = [
						json.loads(option) if isinstance(option, str) else option
						for option in props.get("options", [])
					]
					if row.get("componentName") != "DDSelectField" or beneficiary not in {
						opt.get("value") for opt in options if isinstance(opt, dict)
					}:
						raise DingError("Check the fields in the DingTalk order template.")
				fields[label] = {"id": props["id"], "name": props["label"]}
			elif props.get("required"):
				raise DingError("Check the fields in the DingTalk order template.")
		if fields.keys() != set(LABELS.values()):
			raise DingError("Check the fields in the DingTalk order template.")
		return fields, schema.get("appUuid")

	def directory_user(self, uid):
		user = _call(
			"POST",
			"https://oapi.dingtalk.com/topapi/v2/user/get",
			params={"access_token": self.headers["x-acs-dingtalk-access-token"]},
			json={"userid": uid},
		).get("result", {})
		if user.get("userid") != uid or user.get("active") is not True:
			raise DingError("Configure a verified DingTalk account for each purchasing and approval user.")
		return user

	def prepare(self, order):
		controls, app = self.controls(order["process"], order["fields"]["beneficiary"])
		values = [{**controls[LABELS[k]], "value": v} for k, v in order["fields"].items()]
		directory = self.directory_user(order["sender"])
		depts = directory.get("dept_id_list") or []
		mapping = frappe.conf.get("group_purchase_buyer_departments") or {}
		dept = mapping.get(order["buyer"]) if isinstance(mapping, dict) else None
		if not dept and len(depts) == 1:
			dept = depts[0]
		if not dept or int(dept) not in depts or directory.get("userid") != order["sender"]:
			raise DingError("Confirm the buyer's DingTalk department.")
		args = {"processCode": order["process"], "deptId": int(dept), "formComponentValues": values}
		result = {**args, "originatorUserId": order["sender"], "bizDetailPageUrl": order["url"]}
		config = self.api(
			"GET",
			"/workflow/forms/schemaAndProcess",
			params={"processCode": order["process"], "appUuid": app},
		).get("result", {})
		# DingTalk does not forecast templates without workflow nodes. Use its named-approver mode only for
		# the verified, published group form with an explicitly empty native workflow and no signature rule.
		if (
			config.get("name") == TITLE
			and config.get("processConfig") in ([], "[]")
			and str(config.get("handSignEnable")).lower() in ("false", "0")
		):
			people = order["finance"]
			if not people or order["sender"] in people or len(set(people)) != len(people):
				raise DingError("DingTalk could not verify the approval route.")
			for person in people:
				self.directory_user(person)
			return {
				**result,
				"approvers": [{"actionType": "NONE" if len(people) == 1 else "AND", "userIds": people}],
			}
		forecast = self.api(
			"POST", "/workflow/processes/forecast", json={**args, "userId": order["sender"]}
		).get("result", {})
		if (
			forecast.get("processCode") not in (None, order["process"])
			or forecast.get("isForecastSuccess") is not True
		):
			raise DingError("DingTalk could not verify the approval route.")
		approvers, selectable = set(), []
		for activity in forecast.get("workflowActivityRules") or []:
			kind = (activity.get("activityType") or "").lower()
			if kind in (
				"start",
				"startnode",
				"start_event",
				"startevent",
				"end",
				"endnode",
				"endevent",
				"cc",
				"notifier",
			):
				continue
			users = {a.get("userId") for a in activity.get("activityActioners") or [] if a.get("userId")}
			if activity.get("isTargetSelect") and activity.get("activityId"):
				selectable.append(activity["activityId"])
				continue
			if not users:
				raise DingError("DingTalk could not verify the approval route.")
			approvers.update(users)
		if len(selectable) == 1 and not approvers:
			args["targetSelectActioners"] = [
				{"actionerKey": selectable[0], "actionerUserIds": order["finance"]}
			]
			approvers.update(order["finance"])
		elif selectable:
			raise DingError("DingTalk could not verify the approval route.")
		if not approvers or approvers != set(order["finance"]):
			raise DingError("The DingTalk route does not match the beneficiary's financial approvers.")
		return {**args, "originatorUserId": order["sender"], "bizDetailPageUrl": order["url"]}

	def start(self, payload):
		result = self.api("POST", "/workflow/processInstances", json=payload)
		if not result.get("instanceId"):
			raise DingError("DingTalk did not return the approval instance ID.")
		return result["instanceId"]

	def instances(self, order, dispatched):
		body = {
			"processCode": order["process"],
			"startTime": int((dispatched - 3600) * 1000),
			"endTime": int(min(time() + 1, dispatched + 86400) * 1000),
			"userIds": [order["sender"]],
			"maxResults": 20,
		}
		seen = set()
		while True:
			page = self.api("POST", "/workflow/processes/instanceIds/query", json=body).get("result", {})
			yield from page.get("list") or []
			cursor = page.get("nextToken")
			if cursor in (None, "", 0, "0"):
				return
			if cursor in seen:
				raise DingError("DingTalk returned an incomplete approval list.")
			seen.add(cursor)
			body["nextToken"] = cursor

	def detail(self, instance):
		return self.api("GET", "/workflow/processInstances", params={"processInstanceId": instance}).get(
			"result", {}
		)


def verified_result(detail, order):
	fields = detail.get("formComponentValues") or []
	values = {}
	for row in fields:
		label = _order_label(row.get("name"))
		values.setdefault(label, []).append(row.get("value"))
	expected = {LABELS[k]: v for k, v in order["fields"].items()}
	if (
		any(values.get(label) != [value] for label, value in expected.items())
		or detail.get("originatorUserId") != order["sender"]
		or detail.get("processCode") not in (None, order["process"])
		or detail.get("corpId") not in (None, order["corp"])
	):
		raise DingError("The DingTalk instance does not match the approved ERP order.")
	status, result = detail.get("status"), (detail.get("result") or "").lower()
	if (
		(detail.get("bizAction") or "").upper() == "REVOKE"
		or status in ("TERMINATED", "CANCELED", "CANCELLED")
		or (status == "COMPLETED" and result in ("refuse", "reject"))
	):
		records = detail.get("operationRecords") or []
		reason = next((r.get("remark") for r in reversed(records) if r.get("remark")), "")
		return "Returned", str(reason)[:1000]
	if status == "COMPLETED" and result == "agree" and (detail.get("bizAction") or "NONE").upper() == "NONE":
		approved = {
			t.get("userId")
			for t in detail.get("tasks") or []
			if t.get("status") in ("COMPLETED", "FINISHED")
			and (t.get("result") or "").lower() == "agree"
			and t.get("finishTime")
		}
		if set(order["finance"]) <= approved and order["finance"]:
			return "Approved", ""
		raise DingError("The financial approvers have not all approved this order.")
	if status == "RUNNING":
		return "Pending", ""
	raise DingError("DingTalk has not confirmed a payable order.")
