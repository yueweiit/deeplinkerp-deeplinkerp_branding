"""Per-order notification evidence. The CRM workflow alone owns the decision."""

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import frappe

from . import approval_private_chat as chat

KEY = "dlp_sales_review_user"
ORDER = "Sales Order"
ZONE = ZoneInfo("America/Mexico_City")
PHASE = "sales-review"
LEGACY = "销售订单私聊"
WAIT = {"payment": "等待到账 / En espera de pago", "proof": "缺少凭证 / Falta el comprobante"}
PREFIX = "Seguimiento ERP · "
DEFER = "凭证待补 / Comprobante pendiente · "
FILED = "已补凭证 / Comprobante adjunto · "


def reviewer():
	return frappe.db.get_global(KEY)


def local_date(stamp):
	return (
		frappe.utils.get_datetime(stamp)
		.replace(tzinfo=ZoneInfo(frappe.utils.get_system_timezone()))
		.astimezone(ZONE)
		.date()
	)


def history(names, user):
	"""Caller already checked document and company access. No robot IDs or errors in Desk."""
	rows = {}
	if not names or not user:
		return rows
	filters = {"reference_doctype": ORDER, "reference_name": ["in", list(names)]}
	# A rule-level failure predated per-user receipts. Only a definite non-send can join a digest.
	for log in frappe.get_all(
		chat.LOG,
		filters={**filters, "rule": LEGACY, "status": "Failed", "user": ["is", "not set"]},
		fields=["reference_name", "creation", "reason"],
		order_by="creation asc",
		limit_page_length=0,
	):
		rows[log.reference_name] = dict(
			delivery="Unsent" if "no message sent" in (log.reason or "") else "Failed", notified=log.creation
		)
	logs = frappe.get_all(
		chat.LOG,
		filters={**filters, "delivery_channel": chat.PRIVATE, "dingtalk_config": chat.CONFIG, "user": user},
		fields=["reference_name", "creation", "status", "rule", "notification_period"],
		order_by="creation asc",
		limit_page_length=0,
	)
	for log in logs:
		if log.rule != LEGACY and log.notification_period not in (
			"approval:" + PHASE,
			"approval:release",
			"approval:sales-proof",
		):
			continue
		row = rows.setdefault(log.reference_name, {})
		if log.notification_period == "approval:sales-proof":
			row["proof_notified"] = log.creation
		if log.status == "Skipped" and log.rule == LEGACY:
			continue
		row.update(delivery=log.status, notified=log.creation)
		if log.status == "Sent":
			row.setdefault("first", log.creation)
			row["sent"] = log.creation
			row["count"] = row.get("count", 0) + 1
	for view in frappe.get_all(
		"View Log",
		filters={**filters, "viewed_by": user},
		fields=["reference_name", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	):
		rows.setdefault(view.reference_name, {}).setdefault("viewed", view.creation)
	for note in frappe.get_all(
		"Comment",
		filters={**filters, "owner": user, "comment_type": "Info", "content": ["like", PREFIX + "%"]},
		fields=["reference_name", "content", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	):
		detail = note.content[len(PREFIX) :]
		if detail.startswith(DEFER):
			date_text, _, audit = detail[len(DEFER) :].partition(" · ")
			if not audit:
				continue
			try:
				due = date.fromisoformat(date_text)
			except ValueError:
				continue
			rows.setdefault(note.reference_name, {}).update(
				proof_due=due.isoformat(), requested=note.creation, proof_file=None, attempt=audit
			)
			continue
		if detail.startswith(FILED):
			row = rows.get(note.reference_name, {})
			if row.get("requested"):
				row["proof_file"] = detail[len(FILED) :]
			continue
		when, _, reason = detail.partition(" · ")
		if reason in WAIT.values():
			rows.setdefault(note.reference_name, {}).update(
				follow=when, reason=next(k for k, v in WAIT.items() if v == reason), scheduled=note.creation
			)
	deferred = [name for name, row in rows.items() if row.get("attempt")]
	if deferred:
		from crm_integration.crm_integration import finance_release as release

		logs = release.latest_order_logs(
			"CRM Integration Log", release.AUDIT_EVENT, deferred, ["name", "reference_name", "status", "user"]
		)
		success = {
			log.reference_name: log.name for log in logs if log.status == "Success" and log.user == user
		}
		for name in deferred:
			row = rows[name]
			if success.get(name) != row["attempt"]:
				for field in ("proof_due", "requested", "proof_file", "attempt"):
					row.pop(field, None)
	files = [r["proof_file"] for r in rows.values() if r.get("proof_file")]
	if files:
		uploads = {
			file.name: file
			for file in frappe.get_all(
				"File",
				filters={
					"name": ["in", files],
					"owner": user,
					"is_private": 1,
					"attached_to_doctype": ["is", "not set"],
				},
				fields=["name", "file_name", "creation"],
				limit_page_length=0,
			)
		}
		for row in rows.values():
			file = uploads.get(row.get("proof_file"))
			if (
				file
				and file.creation >= row["requested"]
				and file.file_name.startswith("proof-" + row["attempt"] + ".")
			):
				row["filed"] = file.creation
				if frappe.session.user in (user, "Administrator"):
					row["attachment"] = file.name
	for row in rows.values():
		row.pop("proof_file", None)
	return rows


def needs_proof(row):
	return bool(row.get("proof_due") and not row.get("filed"))


def deferred_names(user):
	return frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": ORDER,
			"owner": user,
			"comment_type": "Info",
			"content": ["like", PREFIX + DEFER + "%"],
		},
		pluck="reference_name",
		distinct=True,
		limit_page_length=0,
	)


def can_upload(doc, user):
	return (
		frappe.session.user == user
		and doc.has_permission("write")
		and frappe.has_permission("File", "create")
	)


@frappe.whitelist(methods=["POST"])
def authorize_later(sales_order: str, follow: str):
	"""Commit the reminder and the native release request together, never a payment."""
	from crm_integration.crm_integration import finance_release as release
	from crm_integration.crm_integration.sales_order import confirm_deposit_and_push_to_mes

	user = reviewer()
	if not user or frappe.session.user != user:
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	frappe.db.get_value(ORDER, sales_order, "name", for_update=True)
	doc = release.read_order(sales_order)
	if (
		processing(doc, release, user) != "pending"
		or not can_upload(doc, user)
		or not release.review_order(doc)["can_release"]
	):
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	when = future_date(follow)
	result = confirm_deposit_and_push_to_mes(doc.name)
	if not result.get("idempotent_replay"):
		audit = release.latest_order_logs(
			"CRM Integration Log", release.AUDIT_EVENT, [doc.name], ["name", "user", "status"]
		)[0]
		if audit.user != user or audit.status != "Pending":
			frappe.throw(frappe._("未能核实放行记录 / No se pudo validar la autorización."))
		doc.add_comment("Info", PREFIX + DEFER + when.isoformat() + " · " + audit.name)
	return {"orders": [dict(result, name=doc.name, state="processing")]}


def future_date(value):
	try:
		when = date.fromisoformat(value)
	except (TypeError, ValueError):
		when = None
	if not when or when <= datetime.now(ZONE).date():
		frappe.throw(frappe._("请选择未来的跟进日期 / Elige una fecha futura."))
	return when


def proof_extension(content):
	for signature, extension in (
		(b"%PDF-", "pdf"),
		(b"\x89PNG\r\n\x1a\n", "png"),
		(b"\xff\xd8\xff", "jpg"),
		(b"RIFF", "webp"),
	):
		if content and content.startswith(signature) and (extension != "webp" or content[8:12] == b"WEBP"):
			return extension
	frappe.throw(frappe._("请上传 PDF、JPG、PNG 或 WebP / Sube un PDF, JPG, PNG o WebP."))


@frappe.whitelist(methods=["POST"])
def submit_proof():
	"""Private uploader callback. Do not give every Sales Order reader access to a bank slip."""
	from crm_integration.crm_integration import finance_release as release

	user = reviewer()
	sales_order = frappe.form_dict.docname
	if not user or frappe.session.user != user or not sales_order or frappe.form_dict.doctype != ORDER:
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	frappe.db.get_value(ORDER, sales_order, "name", for_update=True)
	doc = release.read_order(sales_order)
	if not can_upload(doc, user) or processing(doc, release, user) != "released":
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	row = history([sales_order], user).get(sales_order, {})
	if not needs_proof(row):
		frappe.throw(frappe._("没有待补凭证 / No hay comprobante pendiente."))
	content = frappe.local.uploaded_file
	extension = proof_extension(content)
	name = "proof-" + row["attempt"] + "." + extension
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": name,
			"is_private": 1,
			"folder": "Home/Attachments",
			"content": content,
		}
	).insert()
	if not (
		file.is_private
		and not file.attached_to_doctype
		and file.owner == user
		and file.file_name == name
		and file.file_url.startswith("/private/files/")
		and file.file_size
	):
		frappe.throw(frappe._("请上传本单的私有凭证 / Adjunta un comprobante privado a este pedido."))
	doc.add_comment("Info", PREFIX + FILED + file.name)
	return file


def processing(doc, release, user):
	from .approval_flows import FIELD

	state = doc.get("custom_process_status")
	if state == "Rejected":
		return "rejected"
	if doc.docstatus == 2 or doc.status in {"Closed", "Cancelled", "Stopped"}:
		return "closed"
	if state in release.RELEASED_STATES:
		return "released"
	if state == release.PROCESSING:
		return "sync"
	if state == release.PENDING and doc.docstatus == 1:
		assigned = json.loads(doc.get(FIELD) or "[]")
		if (assigned and user not in assigned) or doc.owner == user:
			return "other"
		if doc.status == "On Hold" and not doc.get("custom_delegated_fulfilment"):
			return "paused"
		return "pending"
	return ""


def attach(docs, result):
	user = reviewer()
	if not user or not docs:
		return
	from crm_integration.crm_integration import finance_release as release

	records = history(docs, user)
	for name, doc in docs.items():
		if doc.get("custom_factory_parent"):
			continue
		state = processing(doc, release, user)
		if name in records or state == "pending":
			result[name]["dlp_review_notice"] = {**records.get(name, {}), "state": state}


@frappe.whitelist(methods=["POST"])
def inspect_order(sales_order: str, action: str = "read", reason: str = "", follow: str = ""):
	from crm_integration.crm_integration import finance_release as release

	user = reviewer()
	if not user:
		return
	doc = release.read_order(sales_order)
	if doc.get("custom_factory_parent"):
		return
	row = history([doc.name], user).get(doc.name, {})
	state = processing(doc, release, user)
	if state != "pending" and not row and action == "read":
		return
	review = release.review_order(doc)
	can_act = state == "pending" and review["can_release"] and frappe.session.user == user
	if action != "read" and not can_act:
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	today = datetime.now(ZONE).date()
	if action == "open" and not row.get("viewed"):
		doc.add_viewed(force=True, unique_views=True)
		row["viewed"] = frappe.utils.now_datetime()
	elif action == "follow":
		when = future_date(follow)
		if reason not in WAIT:
			frappe.throw(frappe._("请选择原因和未来的跟进日期 / Elige el motivo y una fecha futura."))
		if (row.get("follow"), row.get("reason")) != (when.isoformat(), reason):
			note = doc.add_comment("Info", f"{PREFIX}{when.isoformat()} · {WAIT[reason]}")
			row.update(follow=when.isoformat(), reason=reason, scheduled=note.creation)
	elif action not in ("read", "open"):
		frappe.throw(frappe._("Invalid action"))
	return dict(
		row,
		state=state,
		today=today,
		reviewer=frappe.get_cached_value("User", user, "first_name"),
		can_follow=can_act,
		can_release=review["can_release"],
		audit=review.get("last_confirmation"),
		can_upload=(can_act or (state == "released" and needs_proof(row))) and can_upload(doc, user),
		details=review,
	)
