"""ERP goods requisitions. Each beneficiary owns an independent award inside one requisition."""

import hashlib
import json
from collections import defaultdict
from contextlib import contextmanager
from copy import copy

import frappe
from frappe.utils import now

from . import bu_procurement as bu
from . import procurement_agency as agency
from . import procurement_demand_approval as demand
from . import procurement_group_items as goods
from . import procurement_group_routes as routes
from . import procurement_internal_service as internal
from . import procurement_services as services
from . import procurement_sourcing_orders as orders
from . import procurement_sourcing_quotations as quotations
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .operations import _check
from .purchase_repost_boundary import procurement_entry


@frappe.whitelist(methods=["GET", "POST"])
def context(service_count: bool = False, include_buyers: bool = False, include_service_owners: bool = False):
	from .procurement_service_costs import can_access

	employee = routes.employee_company()
	staff = employee or routes.staff()
	buyer = routes.buyer()
	can_create = bool(staff or (buyer and rec.can_write()))
	can_request_goods = can_create or bu.goods_applicant()
	boss_for = (
		routes.reviewers()
		or routes.has_approver(frappe.session.user)
		or demand.assignments("demand")
		or demand.assignments("award")
	)
	acceptor = services.can_receive()
	if not (
		can_request_goods or buyer or boss_for or demand.group_reviewer() or acceptor or any(agency.inbox())
	):
		terms.denied()
	companies = sorted(read._Scope(None).companies) if buyer else ([employee] if employee else [])
	return {
		**(bu.buyer_preview() if include_buyers and (can_request_goods or buyer) else {}),
		"business_units": bu.options(),
		"agency_units": agency.options({"companies": companies}),
		"agency_company": agency.company(),
		**(internal.preview() if include_service_owners and can_create else {}),
		"service_count": len(demand.pending_reviews(stream="Service") or []) if service_count else None,
		"settlement": bool(frappe.conf.get("procurement_settlement_start")),
		"buyer": buyer,
		"can_receive": acceptor,
		"can_create": can_create,
		"can_request_goods": can_request_goods,
		"employee": employee,
		"companies": companies,
		"reviewer": bool(boss_for) or demand.group_reviewer(),
		"admin": frappe.session.user == "Administrator",
		"can_cost": can_access(),
		"rehearsal": rec.admin_rehearsal(),
		"service_categories": services.CATEGORIES,
		"service_configured": bool(frappe.db.exists("Item", services.GENERAL_SERVICE)),
		"units": frappe.get_all("UOM", filters={"enabled": 1}, pluck="name", order_by="name")
		if can_request_goods or buyer
		else [],
		"contracting_company": (routes.assignment(employee).get("buyer_company") or employee)
		if employee
		else None,
	}


@frappe.whitelist(methods=["POST"])
def create(
	company: str,
	lines: list | str,
	operation_id: str,
	title: str,
	due_date: str | None = None,
	currency: str | None = None,
	purchase_type: str | None = None,
	agency_unit: str | None = None,
	business_unit: str | None = None,
	execution: str | None = None,
	category: str | None = None,
	executing_unit: str | None = None,
	buyer_user: str | None = None,
	rules_version: str | None = None,
	sales_order: str | None = None,
	contract: dict | str | None = None,
	trade_payment: dict | str | None = None,
):
	if purchase_type == "Service":
		_check(
			business_unit and execution in ("External", "Local"),
			"请选择需求 BU 和服务执行方式，旧页面请先刷新。",
			"Selecciona la unidad solicitante y quién prestará el servicio. Actualiza la página si estaba abierta.",
		)
	return _create(
		company,
		lines,
		operation_id,
		title,
		due_date,
		currency,
		purchase_type=purchase_type,
		agency_unit=agency_unit,
		business_unit=business_unit,
		execution=execution,
		category=category,
		executing_unit=executing_unit,
		buyer_user=buyer_user,
		rules_version=rules_version,
		sales_order=sales_order,
		contract=contract,
		trade_payment=trade_payment,
	)


@procurement_entry
@rec.atomic
def _create(
	company,
	lines,
	operation_id,
	title,
	due_date,
	currency,
	*,
	purchase_type,
	agency_unit=None,
	business_unit=None,
	execution=None,
	category=None,
	executing_unit=None,
	buyer_user=None,
	rules_version=None,
	sales_order=None,
	contract=None,
	trade_payment=None,
):
	ctx = context()
	is_service = purchase_type == "Service"
	external = is_service and execution == "External"
	delegated = is_service and execution == "Local"
	if not (ctx["can_request_goods"] if business_unit and not is_service else ctx["can_create"]):
		terms.denied()
	if is_service and (agency_unit or category or (external and business_unit not in ctx["business_units"])):
		terms.denied()
	buyer = ctx["buyer"] and rec.can_write()
	unit_route = bool(business_unit) and not external
	if not unit_route and not buyer and not ctx["employee"]:
		terms.denied()
	company = terms.plain(company, required=not unit_route)
	allocation = None
	if unit_route:
		if (
			business_unit not in ctx["business_units"]
			or purchase_type not in (*bu.GOODS, "Service")
			or company
		):
			terms.denied()
		if delegated:
			if buyer_user or contract:
				terms.denied()
		else:
			execution = bu.execution_mode(business_unit, execution, agency_unit)
			allocation = bu.allocation(
				business_unit, execution, category, executing_unit, buyer_user, rules_version, purchase_type
			)
		agency_unit = business_unit if execution == agency.CENTER else None
		company = None
	elif (
		purchase_type == "Trade"
		or (execution and not external)
		or category
		or executing_unit
		or buyer_user
		or rules_version
	):
		terms.denied()
	elif agency_unit:
		if (
			agency_unit not in ctx["agency_units"]
			or purchase_type not in ("Daily", "Production")
			or company != agency.company()
			or (buyer and company not in ctx["companies"])
		):
			terms.denied()
	elif (buyer and company not in ctx["companies"]) or (not buyer and company != ctx["contracting_company"]):
		terms.denied()
	operation_id = terms.plain(operation_id, required=True)
	title, due_date, currency = (
		terms.plain(title, required=True),
		terms.iso_date(due_date),
		terms.plain(currency),
	)
	if delegated:
		_check(
			currency in ("CNY", "MXN", "USD"),
			"内部服务请选择 CNY、MXN 或 USD。",
			"Para servicios internos elige CNY, MXN o USD.",
		)
	if currency and not frappe.db.exists("Currency", {"name": currency, "enabled": 1}):
		terms.fail("Select an enabled currency.")
	if purchase_type not in (None, *bu.GOODS, "Service"):
		terms.fail("Invalid procurement type.")
	service = None
	groups = defaultdict(list)
	raw_rows = terms.rows(lines)
	if len(raw_rows) > 300:
		terms.fail("A requisition can contain up to 300 lines.")
	trade_order = None
	if category == "TradeOrder":
		trade_order = bu.trade_source(sales_order)
		allocation.update(sales_order=trade_order["sales_order"], crm_order_no=trade_order["crm_order_no"])
		raw_rows = bu.trade_lines(trade_order, raw_rows)
	elif sales_order:
		terms.denied()
	for idx, raw in enumerate(raw_rows, 1):
		beneficiary = terms.plain(raw.get("beneficiary_company"), required=not unit_route)
		if unit_route:
			if beneficiary:
				terms.denied()
			beneficiary = business_unit
		elif agency_unit and beneficiary != agency.destination(agency_unit):
			terms.denied()
		if not unit_route and beneficiary not in (ctx["companies"] if buyer else [ctx["employee"]]):
			terms.denied()
		if is_service:
			service, entry = services.service_request(raw_rows, title, currency, due_date, company)
			if delegated:
				service.update(
					internal.assign(business_unit, executing_unit, service["acceptor"], rules_version)
				)
			if external:
				# Keep company approval and signing scope separate from the BU bearing the cost.
				service["request_unit"] = business_unit
			if raw.get("history_name"):
				if not external:
					terms.denied()
				service["history"] = services.reference_source(company, raw)
			groups[beneficiary].append(entry)
			continue
		kind = raw.get("goods_type")
		if kind not in ("Material", "Mould"):
			terms.fail("Choose material or mould for each line.")
		line = {k: raw.get(k) for k in ("item_code", "item_name", "specification", "qty", "uom")}
		if not line["uom"] or not frappe.db.exists("UOM", {"name": line["uom"], "enabled": 1}):
			terms.fail("Select an enabled unit.")
		if kind == "Mould" and not terms.plain(line["item_code"]):
			terms.fail("Enter the existing mould number from the mould application.")
		line["key"] = raw["key"] if trade_order else str(idx)
		entry = terms.source_lines([line], manual=True, resolve_items=buyer)[0]
		if trade_order:
			entry["source"]["crm_order_item_id"] = raw["crm_order_item_id"]
		entry["goods_type"] = kind
		groups[beneficiary].append(entry)
	group_id = "PR-" + rec.key_for("Group", rec.encode([frappe.session.user, operation_id]))[7:].upper()
	basis = [
		company,
		title,
		due_date,
		currency,
		{co: [(l["source"], l["goods_type"]) for l in ll] for co, ll in groups.items()},
	]
	if purchase_type:
		basis.extend([purchase_type, service])
	if agency_unit:
		basis.append(agency_unit)
	if execution:
		basis.append(execution)
	if allocation:
		basis.append(allocation)
	if ctx.get("settlement") and contract:
		basis.append(frappe.parse_json(contract))
	payment = None
	if trade_payment is not None:
		if purchase_type != "Trade":
			terms.denied()
		payment = bu.trade_payment(trade_payment)
		basis.append(payment)
	fingerprint = hashlib.sha256(rec.encode(basis).encode()).hexdigest()
	first_key = rec.key_for("Beneficiary", rec.encode([group_id, sorted(groups)[0]]))
	frappe.db.get_value("User", frappe.session.user, "name", for_update=True)
	existing = frappe.db.get_value(
		rec.REQUEST, {"group_request": group_id}, ["name", "payload"], as_dict=True, for_update=True
	)
	if existing:
		if json.loads(existing.payload).get("input_hash") != fingerprint:
			terms.fail("This operation ID was already used with different request data.")
		return {"name": first_key, "group_request": group_id}
	if ctx.get("settlement") and not delegated:
		from .procurement_contracts import DEMAND, declare

		declare(DEMAND, group_id, contract, business_unit)
	if not service and ctx["can_create"]:
		goods.link_catalogue_goods([line for entries in groups.values() for line in entries])
	for beneficiary, entries in sorted(groups.items()):
		doc, state = rec.new_request("Manual")
		if trade_order:
			doc.source_name = trade_order["sales_order"]
		doc.request_key = rec.key_for("Beneficiary", rec.encode([group_id, beneficiary]))
		doc.group_request, doc.beneficiary_company, doc.company = (
			group_id,
			None if unit_route else beneficiary,
			company,
		)
		doc.title, doc.due_date, doc.currency = title, due_date, currency
		state.update(
			lines=entries,
			input_hash=fingerprint,
			coordinator=frappe.db.get_single_value("Buying Settings", "custom_group_purchase_contact"),
		)
		if purchase_type:
			state["purchase_type"] = purchase_type
		if payment:
			state["trade_payment"] = payment
		if unit_route:
			state["unit"] = business_unit
			if not delegated:
				state["execution"] = execution
			if allocation:
				state["allocation"] = allocation
			doc.payload = rec.encode(state)
		if agency_unit:
			state["agency"] = dict(unit=agency_unit, history=[])
		if service:
			state.update(service=service, requested_amount=service["budget"])
		if buyer and not delegated:
			rec.require_write_scope(doc, state)
			for entry in entries:
				if entry["item_code"] and not service:
					goods.validate_goods(entry)
		demand.open_review(doc, state, trade_order=trade_order)
		rec.persist(
			doc,
			state,
			"create_service" if service else "create_goods",
			beneficiary_company=beneficiary,
			demand=state[demand.KEY],
		)
	return {"name": first_key, "group_request": group_id}


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def set_trade_payment(name: str, version: str, trade_payment: dict | str):
	doc, state = rec.load_request(name, write=True)
	if not bu.can_set_trade_payment(doc, state):
		terms.denied()
	bu._check(
		str(doc.modified) == version, "需求已更新，请刷新后核对。", "Actualiza la solicitud antes de guardar."
	)
	plan = bu.trade_payment(trade_payment)
	before = state.get("trade_payment")
	if before != plan:
		state["trade_payment"] = plan
		# An already-open review must re-read the revised terms before deciding.
		review = state.get(demand.KEY)
		if review and review["state"] == demand.PENDING:
			review["revision"] = frappe.generate_hash(length=24)
		rec.persist_user_terms(doc, state, "trade_payment", previous=before, payment=plan)
	return read.detail(*rec.load_request(name))


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def set_contracting_company(name: str, company: str):
	doc, _state = rec.load_request(name)
	rec.require_buyer()
	if not doc.group_request or not rec.can_write() or not routes.scope_allows(company):
		terms.denied()
	keys = sorted(frappe.get_all(rec.REQUEST, filters={"group_request": doc.group_request}, pluck="name"))
	locked = [rec.load_request(key, write=True, quote=True) for key in keys]
	if any(
		part.status not in ("Sourcing", "Rejected")
		or state["offers"]
		or state.get("agency")
		or bu.demand_unit(state)
		for part, state in locked
	):
		terms.fail("Confirm the business unit before recording supplier quotations.")
	for part, state in locked:
		if part.company != company:
			part.company = company
			rec.persist_user_terms(part, state, "assign_contracting_company", company=company)
	return read.detail(*rec.load_request(name))


def overview(doc):
	return {
		k: doc.get(k)
		for k in ("name", "group_request", "beneficiary_company", "company", "title", "status", "modified")
	}


@frappe.whitelist(methods=["GET", "POST"])
def queue(view: str = "mine", start: int = 0, page_length: int = 30, stream: str = "Goods"):
	if stream not in ("Goods", "Service") or not 1 <= page_length <= 100 or start < 0:
		terms.fail("Invalid sourcing queue filters.")
	filters = group_filters(view)
	pending = None
	unavailable = set()
	if view == "mine":
		filters["status"] = ["!=", "Ordered"]
		from .procurement_sourcing_queue import excluded_native

		linked = set() if stream == "Service" else excluded_native(unavailable=unavailable)
		if linked:
			filters["name"] = ["not in", sorted(linked)]
		pending = demand.pending_reviews(linked, stream=stream)
	data = []
	for row, _state in group_rows(filters, stream):
		for key in ("owner", "eligible", "source_type", "currency"):
			row.pop(key)
		data.append(row)
		if len(data) > start + page_length:
			break
	data = data[start:]
	return {
		"rows": data[:page_length],
		"has_more": len(data) > page_length,
		"review_unavailable": bool(unavailable),
		"review_count": len(pending) if pending is not None else None,
	}


def group_filters(view):
	filters = {"group_request": ["is", "set"]}
	if view == "mine" and frappe.session.user not in (None, "Guest"):
		filters["owner"] = frappe.session.user
	elif view == "review":
		filters = {"status": ["in", ["Pending Approval", "Rejected", "Ordered"]]}
	else:
		terms.denied()
	return filters


def group_rows(filters, stream):
	review = "owner" not in filters
	alternatives = None
	if review:
		alternatives = {
			"beneficiary_company": ["in", sorted(demand.reviewer_companies()) or [""]],
			"name": ["in", list(demand.assignments("award")) or [""]],
		}
	offset = 0
	while True:
		rows = frappe.get_all(
			rec.REQUEST,
			filters=filters,
			or_filters=alternatives,
			fields=[
				"name",
				"group_request",
				"beneficiary_company",
				"company",
				"title",
				"due_date",
				"status",
				"modified",
				"creation",
				"payload",
				"owner",
				"eligible",
				"source_type",
				"currency",
			],
			order_by="creation desc, name asc",
			limit_start=offset,
			limit_page_length=64,
		)
		for row in rows:
			state = json.loads(row.pop("payload"))
			if review and not can_view_award(row, state):
				continue
			if bool(state.get("service")) == (stream == "Service"):
				row["demand_state"] = (state.get(demand.KEY) or {}).get("state")
				yield row, state
		if len(rows) < 64:
			break
		offset += len(rows)


def can_view_award(doc, state):
	if "approvers" in (state.get("submission") or {}):
		if doc.status == "Pending Approval":
			return rec.decision_allowed(doc, state)
		return (
			doc.status in ("Rejected", "Approved", "Ordered")
			and ((state.get("unit") and not doc.company) or demand.in_scope(demand.subject(doc)))
			and (state.get("decision") or {}).get("by") == frappe.session.user
		)
	return (
		doc.group_request
		and doc.status in ("Pending Approval", "Rejected", "Ordered")
		and doc.beneficiary_company in demand.reviewer_companies()
	)


@frappe.whitelist(methods=["GET", "POST"])
def progress(name: str, view: str = "mine"):
	from .procurement_sourcing_queue import request_type

	doc = frappe.get_doc(rec.REQUEST, name)
	state = json.loads(doc.payload)
	review = view == "review"
	if view == "service":
		if not internal.participant(doc, state):
			terms.denied()
	elif not (
		can_view_award(doc, state) if review else doc.group_request and doc.owner == frappe.session.user
	):
		terms.denied()
	data = {
		**overview(doc),
		"service": state.get("service"),
		"currency": doc.currency,
		"purchase_type": request_type(doc, state),
		"unit": state.get("unit"),
	}
	if internal.is_internal(state):
		data["service_work"] = internal.progress(state, detail=True)
		data.update(
			due_date=doc.due_date,
			can_reassign=doc.owner == frappe.session.user
			and (state.get("service_work") or {}).get("stage") not in ("completed", "serviceFinance")
			and internal.stale(state),
		)
	data["demand_approval"] = demand.status(doc, state)
	data["approval_flow"] = demand.progress(doc, state)
	data["can_revise_demand"] = not review and demand.can_revise(doc, state)
	data["lines"] = [
		{
			k: row.get(k)
			for k in (
				"key",
				"goods_type",
				"item_code",
				"item_name",
				"specification",
				"qty",
				"uom",
				*(("selected_offer", "selection_reason", "splits") if review else ()),
			)
		}
		for row in state["lines"]
	]
	for shown, row in zip(data["lines"], state["lines"], strict=True):
		shown["requested_code"] = row["source"].get("item_code")
	data["submission_id"] = (state.get("submission") or {}).get("submission_id") if review else None
	data["decision"] = state.get("decision") or {}
	data["coordinator"] = state.get("coordinator")
	data["orders"] = [{"name": o.purchase_order, "approval_state": o.approval_state} for o in doc.orders]
	data["offers"] = (
		[
			{k: o.get(k) for k in read.OFFER_FIELDS if k not in ("by", "supplier_quotation_item", "note")}
			for o in state["offers"]
			if not o.get("superseded")
		]
		if review
		else []
	)
	data["can_decide"] = review and rec.decision_allowed(doc, state)
	if state.get("agency"):
		data["agency"] = agency.summary(state)
		data["internal_quote"] = agency.public(state["agency"])
	return data


def prepare_submission(doc, state, *, explicit=False):
	from . import procurement_group_dingtalk as ding
	from . import procurement_group_items as items

	if state.get("service"):
		services.validate_lines(state)
		if state.get("freight_bill"):
			from .logistics_payables import check_selection

			check_selection(doc, state)
	else:
		for line in state["lines"]:
			items.validate_goods(line)
	if state.get("unit"):
		return {"unit": state["unit"]}
	if not explicit and doc.source_type == "Manual" and rec.admin_rehearsal():
		return {"rehearsal": True, "boss": "Administrator"}
	route = routes.assignment(doc.beneficiary_company, lock=True)
	if not route.get("enabled") or not route.get("boss"):
		terms.fail("The beneficiary's purchasing approval route is not enabled.")
	routes.named_user(frappe.session.user)
	if not explicit and route["boss"] in {doc.owner, frappe.session.user, *state["participants"]}:
		terms.fail("The assigned quotation approver participated in this requisition.")
	return ding.routing_snapshot(route, frappe.session.user)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def decide(
	name: str, decision: str, submission_id: str, reason: str | None = None, confirm_contract: int = 0
):
	doc = rec.request_doc(name, lock=True)
	state = json.loads(doc.payload)
	if not doc.group_request or not rec.decision_allowed(doc, state):
		terms.denied()
	if decision not in ("Approve", "Reject"):
		terms.fail("Choose Approve or Reject.")
	if decision == "Approve":
		agency.require_offer(doc, state)
		if doc.source_type == "Manual":
			rec.assert_current(doc, state)
	reason = terms.plain(reason, required=decision == "Reject", limit=4000)
	boss, submission = frappe.session.user, state["submission"]
	if not submission_id or submission.get("submission_id") != submission_id:
		terms.fail("This quotation was replaced. Open the current quotation before deciding.")
	unit = state.get("unit")
	route = {} if unit else routes.assignment(doc.beneficiary_company, lock=True)
	rehearsal = submission["routing"].get("rehearsal") and rec.admin_rehearsal()
	if (
		not unit
		and not rehearsal
		and (not route.get("enabled") or route["boss"] != submission["routing"]["boss"])
	):
		terms.denied()
	if decision == "Reject":
		doc.status = "Rejected"
		state["decision"] = {"by": boss, "decision": decision, "reason": reason, "at": now()}
		rec.persist(doc, state, "decide_selection", **state["decision"])
	else:
		from .procurement_service_contracts import selected

		if selected(state) and confirm_contract not in (1, "1"):
			terms.fail("Confirm the verified contract price and limit before approval.")
		# The decision belongs to the boss. Native purchasing actions retain the submitting buyer's ACLs.
		with _native_buyer(submission["by"], require_binding=not unit):
			rec.require_buyer()
			if not rec.visible(doc) or not rec.can_write():
				terms.denied()
			rec.require_write_scope(doc, state)
			from .procurement_group_dingtalk import routing_snapshot

			if (
				not unit
				and not rehearsal
				and routing_snapshot(route, frappe.session.user) != submission["routing"]
			):
				terms.fail("The approval route changed. Reopen the quotation and submit it again.")
			if submission["quote_evidence"] != quotations.review_evidence(state["offers"]) or submission[
				"snapshot"
			] != terms.selection(doc, state):
				terms.fail(
					"A supplier quotation changed after submission. Reopen and submit the selection again."
				)
			if not unit:
				quotations.approve_quotes(doc, submission["snapshot"])
		doc.status = "Approved"
		state["decision"] = {"by": boss, "decision": decision, "reason": reason, "at": now()}
		if selected(state):
			state["decision"]["contract_confirmed"] = True
		rec.persist(doc, state, "decide_selection", **state["decision"])
		if not unit:
			with _native_buyer(submission["by"]):
				if (service := state.get("service")) and service.get("request_unit"):
					services.require_acceptor(service["acceptor"], doc.company, doc.beneficiary_company)
				orders.create(doc, state)
	return progress(name, "review")


@contextmanager
def _native_buyer(user, *, require_binding=True):
	if user == frappe.session.user and rec.admin_rehearsal():
		yield
		return
	if require_binding:
		routes.named_user(user)
	# set_user resets request and permission caches. Preserve the HTTP session, SID, inputs and actor's caches.
	local = frappe.local
	keys = (
		"session",
		"cache",
		"form_dict",
		"jenv_restricted",
		"jenv_unrestricted",
		"role_permissions",
		"new_doc_templates",
		"user_perms",
	)
	previous = {k: getattr(local, k, None) for k in keys}
	try:
		local.session = copy(local.session)
		frappe.set_user(user)
		yield
	finally:
		for key, value in previous.items():
			setattr(local, key, value)
