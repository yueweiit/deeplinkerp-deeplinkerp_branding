"""Route ERP approval events to named participants, never to a role broadcast."""

import json
from decimal import Decimal
from urllib.parse import quote, urlencode

import frappe

from .approval_private_chat import Notice, deliver, plain


def _shipment(doc, action, targets):
	data = json.loads(doc.transport_data)
	quotes = data.get("quotes", [])
	query = urlencode({"panel": "approvals" if action == "request" else "requests", "ticket": doc.name})
	path = "logistics?" + query
	if action in ("withdraw", "reject"):
		labels = (
			("物流申请已撤回", "Solicitud logística retirada")
			if action == "withdraw"
			else ("物流申请已驳回", "Solicitud logística devuelta")
		)
		for user in targets:
			yield Notice(user, action, labels, path, doc.decision if action == "reject" else "")
		return

	pending = action == "request"
	labels = (
		("物流申请待审批", "Solicitud logística por aprobar")
		if pending
		else ("物流申请已通过", "Solicitud logística aprobada")
	)
	index = data.get("recommended") if pending else data.get("choice")
	if pending and index is None and len(quotes) == 1:
		index = 0
	details = (f"共 {len(quotes)} 个报价", f"{len(quotes)} cotizaciones")
	if type(index) is int and 0 <= index < len(quotes):
		q = quotes[index]
		mode = q["mode"]
		modo = {"快递": "Mensajería", "空运": "Aéreo", "海运": "Marítimo", "陆运": "Terrestre"}.get(
			mode, mode
		)
		amount = f"{plain(q['currency'])} {Decimal(str(q['amount'])):,.2f}"
		carrier = plain(q["carrier"])
		details = (
			f"{carrier} · {plain(mode)}\n\n{'参考' if pending else '核准'}运费：**{amount}**",
			f"{carrier} · {plain(modo)}\n\nFlete {'propuesto' if pending else 'aprobado'}: **{amount}**",
		)
	if pending:
		applicant = plain(frappe.get_cached_value("User", doc.owner, "full_name"))
		one = len({q["carrier"].strip().casefold() for q in quotes}) == 1
		details = (
			f"申请人：{applicant}\n\n{details[0]}" + ("\n\n⚠️ 仅一家报价" if one else ""),
			f"Solicitante: {applicant}\n\n{details[1]}" + ("\n\n⚠️ Un solo proveedor cotizó" if one else ""),
		)
	else:
		details = (details[0] + "\n\n请安排发货。", details[1] + "\n\nOrganiza el envío.")
	for user in targets:
		yield Notice(user, action, labels, path, details=details)


def _purchase(doc, prior):
	from . import procurement_demand_approval as demand
	from . import procurement_group_routes as routes
	from . import procurement_sourcing_record as rec
	from .procurement_sourcing_queue import request_type

	state = json.loads(doc.payload)
	prior = prior or {}
	if not state.get("audit"):
		return
	action = state["audit"][-1]["action"]
	entry = state.get(demand.KEY) or {}
	new_review = entry.get("state") == demand.PENDING and doc.status == "Sourcing" and not doc.eligible
	if not new_review and len(state["audit"]) <= prior.get("audit_count", 0):
		return
	if not new_review and action not in {
		"decide_demand",
		"agency_offer",
		"agency_decision",
		"submit_selection",
		"decide_selection",
		"reopen_selection",
	}:
		return
	stream = "Service" if state.get("service") else state.get("purchase_type") or request_type(doc, state)
	page = {
		"Daily": "procurement-nonproduction",
		"Trade": "procurement-trade",
		"Service": "procurement-services",
		"Projects": "procurement-project-requests",
	}.get(stream, "procurement-sourcing")
	path = f"{page}/{quote(doc.name, safe='')}"
	if new_review:
		# ERP submissions and handoffs use the same demand revision. Ignore edits to an open request.
		if not demand.ready(doc, state) or not entry.get("revision"):
			return
		users = entry.get("approvers")
		if users is None:
			users = [demand.assigned_reviewer(doc, entry), *demand._group_users()]
		if entry["revision"] == prior.get("revision"):
			users = set(entry.get("approvers", [])) - set(prior.get("approvers", []))
		for user in users:
			if user and demand._reviewer_matches(doc, state, entry, user):
				yield Notice(
					user,
					"demand",
					("采购需求待审批", "Solicitud de compra por aprobar"),
					path + "/demand-review",
				)
	elif action == "decide_demand":
		ok = entry["state"] == demand.APPROVED
		buyers = []
		if ok:
			if entry.get("buyer"):
				buyers = [entry["buyer"]]
			else:
				buyers = [u for u in routes.configured(doc, state, "quote") if demand.quote_eligible(doc, u)]
		if entry["by"] not in buyers:
			labels = (
				("采购需求已通过", "Solicitud de compra aprobada")
				if ok
				else ("采购需求已退回", "Solicitud de compra devuelta")
			)
			yield Notice(
				entry["by"],
				action,
				labels,
				path + "/mine" if doc.group_request else path,
				"" if ok else entry["decision"]["reason"],
			)
		for user in buyers:
			yield Notice(
				user, "buyer", ("采购需求已通过，请报价", "Compra aprobada, prepara la cotización"), path
			)
	elif action in {"agency_offer", "agency_decision"}:
		q = state["agency"]["quote"]
		if action == "agency_offer":
			yield Notice(
				q["signer"],
				action,
				("代采报价待确认", "Cotización interna por confirmar"),
				path + "/internal",
			)
		else:
			ok = q["status"] == "Confirmed"
			labels = (
				("代采报价已确认", "Cotización interna confirmada")
				if ok
				else ("代采报价已退回", "Cotización interna devuelta")
			)
			yield Notice(q["by"], action, labels, path, "" if ok else q["reason"])
	elif action in {"submit_selection", "decide_selection", "reopen_selection"}:
		sub = prior.get("submission") if action == "reopen_selection" else state["submission"]
		if not sub:
			return
		if action == "decide_selection":
			ok = state["decision"]["decision"] == "Approve"
			labels = (
				("选商已通过", "Selección de proveedor aprobada")
				if ok
				else ("选商已驳回", "Selección de proveedor rechazada")
			)
			yield Notice(sub["by"], action, labels, path, "" if ok else state["decision"]["reason"])
			return
		users = sub.get("approvers") or [(sub.get("routing") or {}).get("boss")]
		for user in users:
			if user == "Administrator" and "approvers" in sub:
				continue  # Desk access only. No personal DingTalk recipient.
			if not user or (
				action == "submit_selection"
				and "approvers" in sub
				and not rec.award_eligible(doc, state, user)
			):
				continue
			labels = (
				("选商待审批", "Selección de proveedor por aprobar")
				if action == "submit_selection"
				else ("选商已撤回", "Selección de proveedor retirada")
			)
			yield Notice(user, action, labels, path + "/review" if doc.group_request else path)


def _operations(doc):
	from . import operation_approval as flow
	from . import operations as op

	data = op._open(doc)
	history = data["history"][-1]
	action, stage = history["action"], data.get("flow")
	if action not in {
		"submitted",
		"corrected",
		"approved",
		"back",
		"split",
		"payment",
		"countersign",
		"finance",
	}:
		return
	owner, payroll = data["applicant"], data["type"] == "wage"
	proof_change = data.get("freight") and history.get("proof_change")
	# Guest Desk redirects keep the path but discard query parameters.
	url = ("/" if proof_change else "?freight_operation=") + quote(doc.name, safe="")
	if action == "back":
		note = "" if payroll else data.get("reason") or history.get("note", "")
		if proof_change:
			yield Notice(
				owner,
				"back",
				("物流付款凭证待更换", "Sustituye el comprobante del pago logístico"),
				"operations-mine" + url,
				note,
				link=("更换凭证", "Sustituir comprobante"),
			)
			return
		yield Notice(
			owner,
			"back",
			("运营申请已退回", "Solicitud de operaciones devuelta"),
			"operations-mine" + url,
			note,
		)
		return
	if stage == "split" and action == "split":
		return  # Other units already received their assignment.
	if not stage:
		if op._status(data) == "ready":
			stage = "cashier"
		elif action == "approved":
			return
		else:
			stage = "split"
	if stage == "payment" and data.get("first_payment_by"):
		stage = "countersign"
	cashier = stage == "cashier"
	if cashier:
		yield Notice(
			owner,
			"approved",
			("运营申请已通过，待付款", "Solicitud aprobada, pendiente de pago"),
			"operations-mine" + url,
		)
	labels = {
		"split": ("运营申请待审批", "Solicitud de operaciones por aprobar"),
		"payment": ("付款申请待审批", "Solicitud de pago por aprobar"),
		"countersign": ("付款申请待复核", "Pago por validar"),
		"finance": ("运营申请待财务审核", "Solicitud por revisar en Finanzas"),
		"cashier": ("审批已通过，待登记付款", "Pago aprobado, pendiente de registro"),
	}
	members = op._members()
	if data.get("flow"):
		keys = [s["bu"] for s in data["shares"] if s["status"] == "pending"] if stage == "split" else [stage]
		entries = [data["assigned"][key] for key in keys]
	elif cashier:
		entries = [{"co": data["payer"]}]
	else:
		entries = [p for p in data["parts"] if p["status"] == "pending"]
	excluded = {owner, *data.get("freight", {}).get("owners", [])}
	# The first signer cannot countersign, but may also be the assigned freight finance reviewer.
	if not (stage == "finance" and data.get("freight")):
		excluded.add(data.get("first_payment_by"))
	for item in entries:
		co = item["co"]
		if stage == "countersign":
			allowed = {u for u in item["users"] if flow._active(u) and op._can_review(u, co)}
		else:
			grants = set(members[flow._group(payroll, stage)][co])
			if stage == "payment":
				grants.update(members[flow._group(payroll, "split")][co])
			allowed = {u for u in item.get("users", grants) if u in grants and flow._valid(u, co, stage)}
		for user in sorted(allowed - excluded):
			if proof_change and stage == "finance":
				yield Notice(
					user,
					stage,
					(
						"物流付款凭证已更新，待财务审核",
						"Comprobante actualizado del pago logístico por revisar",
					),
					"operations-review" + url,
					link=("审核凭证", "Revisar comprobante"),
				)
			else:
				yield Notice(
					user, stage, labels[stage], ("operations-desk" if cashier else "operations-review") + url
				)


def _sales(doc, event, reason):
	from crm_integration.crm_integration import finance_release as release

	from . import approval_flows as flows

	path = "sales-order/" + quote(doc.name, safe="")
	if event == "On Submit":
		if (
			doc.docstatus != 1
			or doc.custom_process_status != release.PENDING
			or doc.get("custom_factory_parent")
		):
			return
		from draft_notifications.draft_notifications import draft_notification as rules

		fixed = set()
		for rule in rules.get_enabled_rules("Sales Order", "On Submit", company=doc.company):
			if rule.recipient_type == "Fixed Users" and rule.notification_channel == "DingTalk Private Chat":
				fixed.update(rules.get_fixed_users(rule.name))
		from .sales_review import reviewer

		managed = reviewer()
		if managed:
			fixed.add(managed)
		assigned = set(json.loads(doc.get(flows.FIELD) or "[]"))
		if not assigned and not managed:
			yield Notice(None, "release", ("销售订单未指定放行人", "Pedido sin aprobador asignado"), path)
		for user in sorted(assigned - fixed - {doc.owner}):
			if flows.eligible(doc.company, "Sales", user) and doc.has_permission("read", user=user):
				yield Notice(
					user,
					"release",
					("销售订单待财务放行", "Pedido pendiente de autorización financiera"),
					path,
				)
		return
	if event == "On Cancel":
		if doc.custom_process_status != "Rejected":
			return
		labels = ("销售订单已驳回", "Pedido de venta rechazado")
	else:
		labels = ("销售订单已放行", "Pedido de venta autorizado")
	for user in {doc.owner, *_sales_team(doc)}:
		if user and doc.has_permission("read", user=user):
			yield Notice(user, "sales-result", labels, path, reason)


def _sales_team(doc):
	for member in doc.get("sales_team") or []:
		employee = frappe.db.get_value("Sales Person", member.sales_person, "employee")
		if employee:
			yield frappe.db.get_value("Employee", {"name": employee, "status": "Active"}, "user_id")


def _shipping_event(doc, old):
	if not old or not doc.transport_data or doc.archive or doc.oa_root or doc.oa_batch:
		return
	was = set((old.approvers or "").splitlines())
	current = set((doc.approvers or "").splitlines())
	if doc.stage == "待审批" and doc.approval == "审批中":
		targets = current - was if old.stage == doc.stage else current
		if targets:
			return "request", tuple(sorted(targets - {doc.owner}))
	elif old.stage == "待审批" and doc.approval in ("已通过", "已驳回"):
		return ("approve" if doc.approval == "已通过" else "reject"), (doc.owner,)
	elif old.stage in ("待审批", "待发货") and doc.approval == "已撤回" and old.approval != doc.approval:
		return "withdraw", tuple(sorted(was - {doc.owner}))


def on_document_event(doc, event, previous):
	"""No side effects on drafts, imports, background retries, or unrelated document edits."""
	if frappe.flags.in_test or frappe.flags.in_import or frappe.flags.in_migrate or doc.flags.in_import:
		return
	kind, key, version = doc.doctype, doc.name, str(doc.modified)
	extra = None
	if kind == "Sales Order":
		if event not in ("On Submit", "On Cancel"):
			return
		if event == "On Cancel":
			extra = frappe.form_dict.get("remark") or ""
	elif kind == "CRM Integration Log":
		if (
			event != "After Insert"
			or doc.event != "Finance Production Release"
			or doc.reference_doctype != "Sales Order"
			or not doc.reference_name
		):
			return
		extra = doc.reference_name
	elif event != "On Update":
		return
	elif kind == "DLP Shipment":
		extra = _shipping_event(doc, previous)
		if not extra:
			return
	elif kind == "DLP Sourcing Request":
		if not doc.payload or (previous and doc.payload == previous.payload):
			return
		if previous:
			state = json.loads(previous.payload or "{}")
			entry = state.get("demand_approval") or {}
			extra = dict(
				revision=entry.get("revision"),
				approvers=entry.get("approvers") or [],
				audit_count=len(state.get("audit") or []),
			)
			if previous.status in ("Pending Approval", "Approved") and doc.status == "Sourcing":
				extra["submission"] = state.get("submission")
	elif kind == "Operating Expense Source":
		if doc.source_system != "erp-operations" or doc.source_status not in ("review", "ready"):
			return
		if previous and previous.source_version == doc.source_version:
			return
	else:
		return
	after = frappe.request.after_response
	frappe.db.after_commit.add(lambda: after.add(lambda: _committed(kind, key, version, event, extra)))


def _committed(kind, key, version, event, extra):
	"""Reload persisted state: after_commit alone is not sufficient for a rolled-back savepoint."""
	try:
		doc = frappe.get_doc(kind, key)
		if kind == "CRM Integration Log":
			if (
				doc.status != "Success"
				or doc.reference_name != extra
				or doc.event != "Finance Production Release"
			):
				return
			result = json.loads(doc.response_payload or "{}")
			doc = frappe.get_doc("Sales Order", extra)
			if (
				doc.docstatus != 1
				or not result.get("process_status")
				or result["process_status"] != doc.custom_process_status
			):
				return
			version = key
			notices = _sales(doc, "release", "")
		elif kind == "Sales Order":
			if event == "On Cancel" and doc.docstatus != 2:
				return
			notices = _sales(doc, event, extra or "")
		elif str(doc.modified) != version:
			return
		elif kind == "DLP Shipment":
			action, users = extra
			if action == "request":
				from .logistics import approvers

				users = set(users).intersection(approvers(doc))
			readers = [u for u in users if doc.has_permission("read", user=u)]
			notices = _shipment(doc, action, readers)
		elif kind == "DLP Sourcing Request":
			state = json.loads(doc.payload)
			audit = state.get("audit") or []
			task = audit[-1].get("details", {}).get("service_task") if audit else None
			if (state.get("service") or {}).get("executing_unit"):
				from .service_notices import assignments

				if not task or len(audit) <= (extra or {}).get("audit_count", 0):
					return
				version = task["revision"]
				notices = list(assignments(doc, state, task))
			else:
				notices = _purchase(doc, extra)
		else:
			notices = _operations(doc)
		distinct = {n.user: n for n in notices}
		deliver(doc.doctype, doc.name, version, distinct.values())
	except Exception as exc:
		frappe.db.rollback()
		frappe.logger().error("Approval routing failed: %s %s", kind, type(exc).__name__)
