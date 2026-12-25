"""Shipment workflow. Approval evidence is always read from the original source."""

import json

import frappe
from frappe import _
from frappe.utils import get_fullname, now_datetime, today

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import (
	STAGES,
	load,
	save_operation,
)

from . import approval_flows
from . import procurement_group_routes as routes
from . import procurement_service_costs as costs
from .logistics_orders import lock_orders
from .purchase_fulfilment_logistics import local_source

MODE = {
	"SEA_DDP": "海运 DDP",
	"SEA_STANDARD": "海运",
	"AIR_DDP": "空运 DDP",
	"AIR_STANDARD": "空运",
	"EXPRESS": "快递",
}
WAYPOINTS = {
	"运输中": "departed_on",
	"已到港": "arrived_on",
	"清关中": None,
	"派送中": "picked_on",
	"已到厂": "delivered_on",
}


def approvers(doc):
	from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import companies_for

	flows = routes._flows()
	assigned = flows.get(routes.LOGISTICS_GROUP, {}).get("Logistics", {}).get("approve") or flows.get(
		doc.company, {}
	).get("Logistics", {}).get("approve", [])
	return [
		u
		for u in assigned
		if u != doc.owner
		and all(approval_flows.eligible(c, "Logistics", u) for c in companies_for(doc))
		and frappe.db.exists("User", {"name": u, "enabled": 1})
	]


def can_review(doc):
	"""A proxy can only act for a still-valid assignment on someone else's ERP request."""
	user = frappe.session.user
	if doc.stage != "待审批" or doc.archive or doc.owner == user:
		return False
	assigned = (doc.approvers or "").splitlines()
	if user == "Administrator":
		return bool(
			doc.transport_data
			and not (doc.oa_root or doc.oa_batch)
			and set(assigned).intersection(approvers(doc))
		)
	return user in assigned and user in approvers(doc)


def proxy_for(doc):
	"""Snapshot the original assignment after checking review access, never from the request payload."""
	if frappe.session.user != "Administrator":
		return []
	return [{"user": u, "name": get_fullname(u)} for u in doc.approvers.splitlines()]


def official_source(source):
	from overseas_costing.scripts.import_oa_logistics import resolve_logistics_process_code

	return bool(
		source
		and source.get("kind") == "logistics"
		and source.get("process_code") == resolve_logistics_process_code()
	)


def _approval_context(batch, *, required=True):
	# The cost app owns the internal source identifiers. Use its batch access
	# check and public approval context without requesting private batch fields.
	batch = costs._batch(batch)
	from overseas_costing.services.effective_logistics_source import current_source_bundle, public_context

	bundle = current_source_bundle(batch)
	if not bundle:
		return local_source(batch, required=required).get("context") or {}
	if not official_source(bundle.get("source")):
		if not required:
			return {}
		frappe.throw(_("请核实国际物流审批实例"))
	return public_context(bundle["context"])


def review_source(doc):
	info = _approval_context(doc.oa_batch)
	if (
		info.get("root_kind") != "logistics"
		or not info.get("available")
		or not info.get("approved")
		or info.get("invalid")
		or source_key(info) != doc.oa_root
	):
		frappe.throw(_("钉钉审批未通过或来源已变化，请先核对"))


def source_key(ctx):
	from hashlib import sha256

	return sha256(json.dumps([ctx.get("corp_id"), ctx.get("instance_id")]).encode()).hexdigest()


@frappe.whitelist(methods=["POST"])
def transition(
	name: str, modified: str, action: str, reason: str = "", date: str = "", options: dict | str | None = None
):
	try:
		return _transition(name, modified, action, reason, date, options)
	except frappe.QueryDeadlockError:
		# MariaDB snapshot isolation can signal 1020 instead of returning the new balance.
		# Abort this request. Never retry an approval on behalf of the user.
		frappe.throw(_("订单或物流占用已变化，请刷新后重新核对可安排数量"))


def _transition(name, modified, action, reason, date, options=None):
	if action in ("request", "approve", "运输中"):
		# Always acquire shared PO locks in the same order before locking a shipment.
		lock_orders(load(name, modified, permission="read"))
	doc = load(name, modified)
	stage = doc.stage
	if doc.archive or stage == "已作废":
		frappe.throw(_("归档或作废单据只读"))
	if stage == "待发货" and action in ("withdraw", "void"):
		from .logistics_payables import guard_withdrawal

		guard_withdrawal(name)
	user = frappe.session.user
	reviewing = stage == "待审批" and action in ("approve", "reject")
	delegation = []
	if reviewing:
		if not can_review(doc):
			frappe.throw(_("仅限指定的独立审批人办理"), frappe.PermissionError)
		delegation = proxy_for(doc)
		reason = (reason or "").strip()
		if (delegation or action == "reject") and not reason:
			frappe.throw(_("请填写原因"))
	if doc.transport_data:
		from .logistics_request import apply_action

		apply_action(doc, action, options or {}, reason, date, proxy_for=delegation)
	if action == "request" and stage == "草稿":
		if doc.oa_root and not doc.transport_data:
			review_source(doc)
			doc.stage, doc.approval = "待发货", "钉钉已通过"
		else:
			people = approvers(doc)
			if not people:
				frappe.throw(_("请先在审批流中配置独立的物流审批人"))
			doc.stage, doc.approval, doc.approvers = "待审批", "审批中", "\n".join(people)
			doc.requested_at = now_datetime()
		doc.decision = doc.decided_by = None
	elif reviewing:
		doc.stage, doc.approval = ("待发货", "已通过") if action == "approve" else ("草稿", "已驳回")
		doc.decided_by, doc.decision = user, reason
	elif action == "withdraw" and stage in ("待审批", "待发货") and doc.owner == user and not doc.cost_batch:
		doc.stage, doc.approval, doc.approvers = "草稿", "已撤回", None
	elif action == "void" and stage in ("草稿", "待审批", "待发货"):
		if doc.receipts or doc.cost_batch or not reason.strip():
			frappe.throw(_("请先核对关联凭证并填写作废原因"))
		if user != doc.owner:
			frappe.only_for(("Logistics Manager", "Purchase Manager", "System Manager"))
		doc.stage, doc.decision = "已作废", reason.strip()
	elif action in WAYPOINTS and 2 <= STAGES.index(stage) < STAGES.index(action):
		if stage == "待发货":
			if action != "运输中":
				frappe.throw(_("请先确认发货"))
			if doc.oa_root:
				review_source(doc)
			if not (doc.tracking or doc.bill or doc.containers):
				frappe.throw(_("请填写运单号、提单号或柜号"))
		field = WAYPOINTS[action]
		if field:
			doc.set(field, date or doc.get(field) or today())
		doc.stage = action
	else:
		frappe.throw(_("物流状态已改变，请刷新后重试"))
	save_operation(doc)
	return doc.stage


@frappe.whitelist(methods=["GET"])
def candidates(search: str = "", start: int = 0):
	frappe.has_permission("DLP Shipment", "read", throw=True)
	if not costs.can_access():
		return []
	terms = [
		"name",
		"batch_no",
		"source_approval_no",
		"waybill_no",
		"container_no",
		"sea_bill_no",
		"business_type",
		"source_approval_status",
	]
	used = frappe.get_all("DLP Shipment", filters={"cost_batch": ["is", "set"]}, pluck="cost_batch")
	return frappe.get_list(
		"Overseas Cost Batch",
		filters={"name": ["not in", used]} if used else {},
		fields=terms,
		or_filters=[[k, "like", "%" + search.strip() + "%"] for k in terms[:6]] if search else None,
		order_by="modified desc, name desc",
		start=max(0, int(start)),
		limit=41,
	)


@frappe.whitelist(methods=["POST"])
def from_oa(batch: str, company: str, name: str = "", modified: str = "", split_reason: str = ""):
	"""Bind a reviewed local DingTalk record, or reuse its previous shipment on retry."""
	if not routes.scope_allows(company):
		frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
	batch = costs._batch(batch)
	frappe.db.get_value("Overseas Cost Batch", batch, "name", for_update=True)
	info = _approval_context(batch)
	if info.get("root_kind") != "logistics" or not info.get("corp_id") or not info.get("instance_id"):
		frappe.throw(_("请核实国际物流审批实例"))
	root = source_key(info)
	if name:
		existing = load(name, permission="read")
		if existing.oa_root == root and existing.company == company:
			return existing.name
	first = frappe.db.get_value("DLP Shipment", {"oa_root": root}, "name", for_update=True)
	if first:
		prior = load(first, permission="read")
		if prior.company != company or (name and name != first and not split_reason.strip()):
			frappe.throw(_("已有物流单，请核对关联或填写拆票原因"))
		if not name or name == first:
			return first
	src = frappe.get_doc("Overseas Cost Batch", batch)
	if name:
		doc = load(name, modified)
		if (
			doc.company != company
			or doc.stage != "草稿"
			or doc.oa_root
			or doc.cost_batch
			or doc.archive
			or doc.transport_data
		):
			frappe.throw(_("仅可绑定未关联的同公司草稿"))
	else:
		if src.business_type not in MODE:
			frappe.throw(_("请先核对货运方式"))
		doc = frappe.new_doc("DLP Shipment")
		doc.update(
			dict(
				company=company,
				mode=MODE[src.business_type],
				tracking=src.waybill_no,
				bill=src.sea_bill_no,
				containers=src.container_no,
				invoice=src.commercial_invoice_no,
			)
		)
		for key in ("tracking", "bill", "containers", "invoice"):
			if doc.get(key) and frappe.db.exists("DLP Shipment", {key: doc.get(key), "company": company}):
				frappe.throw(_("存在同号记录，请在原物流单核对后关联"))
	doc.oa_root, doc.oa_batch, doc.approval_no = root, batch, src.source_approval_no
	doc.requested_at = None
	doc.approval = "钉钉待核对"
	doc.source_label = "DingTalk " + (src.source_approval_no or batch) + " " + split_reason.strip()
	if not first:
		doc.source_key = root
	save_operation(doc)
	return doc.name


@frappe.whitelist(methods=["GET"])
def status(name: str):
	from .logistics_receiving import quantities

	doc = load(name, permission="read")
	result = {
		"rows": quantities(doc),
		"cost": costs.can_access(batch=doc.cost_batch or None),
		"incomplete": missing_cost_lines(doc),
	}
	if doc.oa_root and costs.can_access(batch=doc.oa_batch):
		info = _approval_context(doc.oa_batch, required=False)
		result["nodes"] = None
		if info.get("root_kind") == "logistics" and info.get("available") and source_key(info) == doc.oa_root:
			from .logistics_procurement import local_milestones

			result["nodes"] = local_milestones(info)
			if result["nodes"]:
				result["can_reconcile"] = not info.get("invalid") and routes.buyer()
				result["can_sync"] = costs.can_access("write", batch=doc.oa_batch)
		result["approval"] = (
			"已通过"
			if (
				info.get("approved")
				and info.get("available")
				and not info.get("invalid")
				and source_key(info) == doc.oa_root
			)
			else "待核对"
		)
	return result


def missing_cost_lines(doc):
	if not doc.get("transport_data") and not any(r.kind == "样品" for r in doc.cargo):
		return []
	return [
		r.name for r in doc.cargo if not r.weight or (r.kind == "样品" and not (r.department or r.project))
	]


@frappe.whitelist(methods=["POST"])
def complete_cost_data(
	name: str, modified: str, line: str, weight: float = 0.0, project: str = "", department: str = ""
):
	from math import isfinite

	doc = load(name, modified)
	if doc.archive or doc.cost_batch or doc.stage not in WAYPOINTS or line not in missing_cost_lines(doc):
		frappe.throw(_("请核对待补的物流明细"))
	row = next(r for r in doc.cargo if r.name == line)
	if not row.weight:
		if not isfinite(weight) or weight <= 0:
			frappe.throw(_("请核对实发数量和毛重"))
		row.weight = weight
	if row.kind == "样品" and not row.project and not row.department:
		if bool(project) == bool(department):
			frappe.throw(_("请选择项目或部门其中一项"))
		field, dt, value = (
			("project", "Project", project) if project else ("department", "Department", department)
		)
		target = frappe.get_doc(dt, value)
		target.check_permission("read")
		if target.company != (row.delivery_company or doc.company) or target.get("is_group"):
			frappe.throw(_("项目或部门与收货公司不一致"))
		row.set(field, value)
	save_operation(doc)
	return True
