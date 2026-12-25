"""Public procurement sourcing API. Writes return the same projection as get_request."""

import frappe
from frappe.utils import now

from . import procurement_demand_approval as demand
from . import procurement_sourcing_orders as orders
from . import procurement_sourcing_quotations as quotations
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_sources as sources
from . import procurement_sourcing_terms as terms
from .purchase_repost_boundary import procurement_entry
from .purchase_source_service import _native

# Only these two internal callables are for trusted intake / native hook wiring; neither is whitelisted.
upsert_source = sources.upsert_source
validate_order = orders.validate_order


@frappe.whitelist(methods=["GET", "POST"])
def list_requests(
	status: str | None = None,
	source_type: str | None = None,
	start: int = 0,
	page_length: int = 50,
	company: str | None = None,
	search: str | None = None,
	coverage: str | None = None,
	erp_quotes: bool = False,
	desk_stage: str | None = None,
	purchase_type: str | None = None,
):
	return read.queue(
		status,
		source_type,
		start,
		page_length,
		company,
		search,
		coverage,
		erp_quotes,
		desk_stage,
		purchase_type,
	)


@frappe.whitelist(methods=["GET", "POST"])
def get_request(name: str, with_codes: bool = False):
	view = _request_detail(name)
	if (
		with_codes
		and not view.get("service")
		and any(not line["item_code"] for line in view["lines"])
		and {"confirm_item", "correct_request", "continue_purchase"}.intersection(view["actions"])
	):
		from .procurement_sourcing_bulk import code_preview

		view["code_preview"] = code_preview(view)
	return view


def _request_detail(name):
	name = terms.plain(name, required=True)
	if name.startswith((read.worklist.LIVE_PREFIX, read.worklist.HISTORY_PREFIX)):
		rec.require_buyer()
		from . import purchase_source_service as service

		source = frappe.db.get_value(
			service.DOCTYPE, {service.SOURCE_ID_FIELD: read.worklist.mirror_identity(name)}, "name"
		)
		native = rec.key_for("OA", source) if source else None
		if native and frappe.db.exists(rec.REQUEST, native):
			doc, state = rec.load_request(native)
			if state.get("oa_handoff") and (
				doc.status == "Ordered" or native not in read.worklist.inactive_adoptions()
			):
				return read.detail(doc, state)
		return read.detail(*read.worklist.source_detail(name))
	doc, state = rec.load_request(name)
	if (
		doc.source_type == "OA"
		and doc.status != "Ordered"
		and read.worklist.managed(doc.source_name)
		and (not state.get("oa_handoff") or name in read.worklist.inactive_adoptions())
	):
		from . import purchase_source_service as service

		sid = frappe.db.get_value(service.DOCTYPE, doc.source_name, service.SOURCE_ID_FIELD)
		if sid and not read.worklist._linked_sources([doc.source_name], include_cancelled=True):
			return read.detail(
				*read.worklist.source_detail(read.worklist.LIVE_PREFIX + sid.removeprefix("oa:"))
			)
		doc.eligible, doc.ding_stage = 0, "history"
	return read.detail(doc, state)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def create_manual(
	company: str,
	lines: list | str,
	operation_id: str,
	due_date: str | None = None,
	currency: str | None = None,
	title: str | None = None,
	contract: dict | str | None = None,
):
	rec.require_buyer()
	if not rec.can_write():
		terms.denied()
	operation_id = terms.plain(operation_id, required=True)
	key = rec.key_for("Manual", rec.encode([frappe.session.user, operation_id]))
	frappe.db.get_value("User", frappe.session.user, "name", for_update=True)
	# Keep idempotent retries of old requests, including after group purchasing is activated.
	if not frappe.db.exists(rec.REQUEST, key) and frappe.get_meta("Company").has_field(
		"custom_group_procurement_enabled"
	):
		from . import procurement_group

		result = procurement_group.create(
			company,
			[dict(r, beneficiary_company=company, goods_type="Material") for r in terms.rows(lines)],
			operation_id,
			title or company,
			due_date,
			currency,
			contract=contract,
		)
		return get_request(result["name"])
	return _legacy_manual(
		company, lines, operation_id, due_date, currency, title, require_demand=True, contract=contract
	)


@procurement_entry
@rec.atomic
def _legacy_manual(
	company,
	lines,
	operation_id,
	due_date=None,
	currency=None,
	title=None,
	*,
	require_demand=False,
	contract=None,
):
	# Replay existing records and exercise their unchanged approval contract in the native test suite.
	rec.require_buyer()
	if not rec.can_write():
		terms.denied()
	key = rec.key_for("Manual", rec.encode([frappe.session.user, operation_id]))
	doc, state = rec.new_request("Manual")
	doc.request_key = key
	doc.company = _native("Company", terms.plain(company, required=True)).name
	doc.currency = _native("Currency", currency).name if currency else None
	doc.due_date, doc.title = terms.iso_date(due_date), terms.plain(title)
	state["lines"] = terms.source_lines(lines, manual=True)
	basis = {
		"company": doc.company,
		"currency": doc.currency,
		"due_date": doc.due_date,
		"title": doc.title,
		"lines": [l["source"] for l in state["lines"]],
	}
	if frappe.db.get_value(rec.REQUEST, key, "name", for_update=True):
		existing, saved = rec.load_request(key, write=True)
		if saved.get("manual_input") != basis:
			terms.fail("This operation ID was already used with different request data.")
		return read.detail(existing, saved)
	state["manual_input"] = basis
	if require_demand and frappe.conf.get("procurement_settlement_start"):
		from .procurement_contracts import DEMAND, declare

		declare(DEMAND, key, contract)
	if require_demand:
		doc.title = terms.plain(title, required=True)
		demand.open_review(doc, state)
	else:
		state["offers"] = terms.seed_offers(state["lines"], doc.currency)
	for offer in state["offers"]:
		terms.check_offer(offer)
		offer["by"] = frappe.session.user
	rec.persist_user_terms(doc, state, "create_manual", operation_id=operation_id, lines=basis["lines"])
	return read.detail(doc, state)


@frappe.whitelist(methods=["GET"])
def list_shortages():
	from .procurement_sourcing_shortages import worklist

	return worklist()


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def submit_shortages(lines: list | str, contract: dict | str | None = None):
	from .procurement_sourcing_shortages import submit

	return submit(terms.rows(lines), contract)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def correct_request(
	name: str,
	company: str | None = None,
	lines: list | str | None = None,
	add_lines: list | str | None = None,
):
	doc, state = rec.load_request(name, write=True, quote=True)
	if doc.get("group_request"):
		terms.fail("Use the purchasing item confirmation for group requisitions.")
	sources.correct(doc, state, company, lines, add_lines)
	return read.detail(doc, state)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def save_offer(
	name: str,
	line_key: str,
	supplier: str,
	currency: str,
	rate: float | str,
	note: str | None = None,
	lead_days: int | str | None = None,
	valid_until: str | None = None,
	unit_extra: float | str | None = None,
	supplier_quotation: str | None = None,
	supplier_quotation_item: str | None = None,
	demand_revision: str | None = None,
	monthly: dict | str | None = None,
	quote_version: str | None = None,
	previous: str | None = None,
):
	doc, state = _working(name, price_only=True)
	if quote_version is not None:
		if str(doc.modified) != quote_version:
			terms.fail("The quotation changed. Refresh before replacing this price.")
		if previous and not any(
			o["id"] == previous
			and not o.get("superseded")
			and (o["line_key"], o["supplier"], o["currency"]) == (line_key, supplier, currency)
			for o in state["offers"]
		):
			terms.fail("The quotation changed. Refresh before replacing this price.")
	if bool(supplier_quotation) != bool(supplier_quotation_item):
		terms.fail("Provide both the native quotation and its item row.")
	values = terms.offer_terms(supplier, currency, rate, note, lead_days, valid_until, unit_extra)
	if monthly:
		from .procurement_service_contracts import contract_plan

		if not doc.company:
			terms.fail("The original contract or its registered limits differ.")

		plan = contract_plan(doc, state, values, monthly)
		values.update(monthly=plan, valid_until=plan["end"])
	offer, replaces = _record_offer(
		doc, state, line_key, demand_revision, values, supplier_quotation, supplier_quotation_item
	)
	if replaces is not None:
		rec.persist_user_terms(doc, state, "save_offer", offer=offer, replaces=replaces)
	return read.detail(doc, state)


def _record_offer(
	doc,
	state,
	line_key,
	demand_revision,
	values,
	supplier_quotation=None,
	supplier_quotation_item=None,
	*,
	batch=False,
	expected_id=None,
	inactive=(),
):
	line = terms.by_key(state["lines"], "key", line_key)
	if state.get(demand.KEY):
		if demand_revision != state[demand.KEY]["revision"]:
			terms.fail("The demand has changed. Open its current revision before quoting.")
		terms.item_terms(line)
		terms.number(line["qty"], "qty", positive=True)
	terms.check_offer(values)
	previous = [
		o
		for o in state["offers"]
		if not o.get("superseded")
		and (o["line_key"], o["supplier"], o["currency"])
		== (line_key, values["supplier"], values["currency"])
	]
	if batch and previous:
		# The spreadsheet edits only the rate. Keep conditions from the current offer.
		old = previous[-1]
		if (old["id"] != expected_id and old["rate"] != values["rate"]) or len(previous) > 1:
			terms.fail("The quotation changed. Refresh before replacing this price.")
		if old["id"] not in inactive and terms.valid_offer(old):
			values.update({k: old.get(k) for k in ("unit_extra", "lead_days", "valid_until", "note")})
	elif batch and expected_id:
		terms.fail("The quotation changed. Refresh before replacing this price.")
	for old in previous:
		if old["id"] in inactive:
			continue
		if (
			old.get("monthly") == values.get("monthly")
			and all(old.get(k) == v for k, v in values.items())
			and (
				not supplier_quotation
				or (old.get("supplier_quotation"), old.get("supplier_quotation_item"))
				== (supplier_quotation, supplier_quotation_item)
			)
		):
			if not old.get("supplier_quotation") and quotations.quote_for(doc, line, old):
				return old, []
			return old, None
	offer = {
		**values,
		"id": frappe.generate_hash(length=20),
		"line_key": line_key,
		"origin": "Buyer",
		"by": frappe.session.user,
		"supplier_quotation": supplier_quotation,
		"supplier_quotation_item": supplier_quotation_item,
	}
	rec.require_write_scope(doc, {"lines": [line], "offers": [offer]})
	if previous and not supplier_quotation and previous[-1]["id"] not in inactive:
		quotations.revise_draft(doc, line, offer, previous[-1])
	quotations.quote_for(doc, line, offer)
	for old in previous:
		old["superseded"] = True
		if any(part["offer_id"] == old["id"] for part in terms.selected_parts(line)):
			terms.clear_selection(line)
			state.pop("supplier_plan", None)
	rec.reopen(doc, state)
	state["offers"].append(offer)
	return offer, [o["id"] for o in previous]


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def select_offer(name: str, line_key: str, offer_id: str, reason: str | None = None):
	doc, state = _working(name)
	line = terms.by_key(state["lines"], "key", line_key)
	offer = checked_offer(doc, state, line, offer_id)
	reason = terms.plain(reason, limit=4000)
	if _choose(doc, state, line, offer, reason):
		rec.persist(doc, state, "select_offer", line_key=line_key, offer=offer, reason=reason)
	return read.detail(doc, state)


def checked_offer(doc, state, line, offer_id):
	offer = terms.by_key(state["offers"], "id", offer_id)
	if offer["line_key"] != line["key"]:
		terms.fail("This offer belongs to another line.")
	terms.check_offer(offer)
	if offer.get("supplier_quotation") or offer.get("price_source"):
		quotations.quote_for(doc, line, offer, create=False)
	return offer


def _choose(doc, state, line, offer, reason, splits=None):
	offer_id = None if splits else offer["id"]
	if (line["selected_offer"], line.get("selection_reason"), line.get("splits")) != (
		offer_id,
		reason,
		splits,
	):
		rec.reopen(doc, state)
		terms.clear_selection(line)
		if splits:
			line["splits"] = splits
		line.update(selected_offer=offer_id, selected_by=frappe.session.user, selection_reason=reason)
		state["participants"] = sorted({*state["participants"], frappe.session.user})
		state.pop("supplier_plan", None)
		return True
	return False


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def submit_selection(name: str):
	doc, state = _working(name)
	from .procurement_agency import require_offer

	require_offer(doc, state)
	from .procurement_group_routes import configured

	people = configured(doc, state, "award")
	routing = None
	if doc.get("group_request"):
		from .procurement_group import prepare_submission

		routing = prepare_submission(doc, state, explicit=bool(people))
	snapshot = terms.selection(doc, state)
	lines = {line["key"]: line for line in state["lines"]}
	offers = {offer["id"]: offer for offer in state["offers"]}
	for row in snapshot["rows"]:
		offer = offers[row["id"]]
		quotations.quote_for(doc, lines[row["key"]], offer)
		row.update(offer)
	native_evidence = quotations.review_evidence(state["offers"])
	makers = rec.selection_makers(doc, state)
	for quote in native_evidence.values():
		makers.update([quote["owner"], quote["modified_by"]])
	for row in snapshot["rows"]:
		makers.update([row["by"], row["selected_by"]])
	state["submission"] = {
		"by": frappe.session.user,
		"at": now(),
		"makers": sorted(m for m in makers if m),
		"submission_id": frappe.generate_hash(length=32),
		"snapshot": snapshot,
		"quote_evidence": native_evidence,
	}
	if (
		not doc.group_request
		and doc.company
		and not state.get("service")
		and not state.get("unit")
		and (
			state.get("supplier_plan", {}).get("ids") == [r["id"] for r in snapshot["rows"]]
			or any(line.get("splits") for line in state["lines"])
		)
	):
		state["submission"]["split_on_approval"] = True
	if state.get("service"):
		from .procurement_service_contracts import validate_plan

		validate_plan(doc, state)
	if people:
		submission = state["submission"]
		submission["approvers"] = people
		submission["approvers"] = [u for u in people if rec.award_eligible(doc, state, u)]
		if not submission["approvers"]:
			terms.fail("No independent quotation approver. Check the applicant, buyer and participants.")
	if routing:
		if not people and routing["boss"] in makers and not routing.get("rehearsal"):
			terms.fail("The assigned quotation approver participated in this requisition.")
		state["submission"]["routing"] = routing
	state.pop("decision", None)
	doc.status = "Pending Approval"
	rec.persist_user_terms(doc, state, "submit_selection", submission=state["submission"])
	return read.detail(doc, state)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def decide_selection(name: str, decision: str, reason: str | None = None, submission_id: str | None = None):
	doc, state = demand._load(name, lock=True)
	if doc.group_request or not rec.decision_allowed(doc, state):
		terms.denied()
	delegated = "approvers" in state["submission"]
	if not delegated:
		doc, state = rec.load_request(name, write=True)
		if "decide_selection" not in read.detail(doc, state)["actions"]:
			terms.denied()
	if not submission_id or submission_id != rec.submission_id(state):
		terms.fail("This quotation was replaced. Open the current quotation before deciding.")
	if decision not in ("Approve", "Reject"):
		terms.fail("Choose Approve or Reject.")
	reason = terms.plain(reason, required=decision == "Reject", limit=4000)
	if delegated:
		from .procurement_group import _native_buyer

		with _native_buyer(state["submission"]["by"]):
			rec.load_request(name, write=True)
			_review_quotation(doc, state, decision)
	else:
		_review_quotation(doc, state, decision)
	doc.status = "Approved" if decision == "Approve" else "Rejected"
	state["decision"] = {"decision": decision, "by": frappe.session.user, "at": now(), "reason": reason}
	rec.persist(doc, state, "decide_selection", **state["decision"])
	if decision == "Approve" and state["submission"].get("split_on_approval"):
		from .procurement_group import _native_buyer

		# The reviewer grants approval. The submitting buyer must still be able to create the drafts.
		with _native_buyer(state["submission"]["by"], require_binding=False):
			doc, state = rec.load_request(name, write=True, quote=True)
			orders.create(doc, state)
	return {"name": doc.name, "status": doc.status} if delegated else read.detail(doc, state)


def _review_quotation(doc, state, decision):
	if decision == "Approve" or state.get("oa_handoff"):
		rec.assert_current(doc, state)
	if decision == "Approve":
		if state["submission"]["quote_evidence"] != quotations.review_evidence(state["offers"]):
			terms.fail(
				"A supplier quotation changed after submission. Reopen and submit the selection again."
			)
		snapshot = state["submission"]["snapshot"]
		if snapshot != terms.selection(doc, state):
			terms.fail("The submitted selection changed. Submit a new selection.")
		quotations.approve_quotes(doc, snapshot)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def reopen_selection(name: str, reason: str):
	doc, state = rec.load_request(name, write=True, quote=True)
	if doc.status not in ("Pending Approval", "Approved"):
		terms.fail("There is no frozen selection to reopen.")
	if state.get("oa_handoff"):
		rec.assert_current(doc, state)
	reason = terms.plain(reason, required=True, limit=4000)
	rec.reopen(doc, state)
	for line in state["lines"]:
		terms.clear_selection(line)
	rec.persist(doc, state, "reopen_selection", reason=reason)
	return read.detail(doc, state)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def create_draft_orders(name: str, company: str = "", submission_id: str = "", warehouse: str = ""):
	doc, state = rec.load_request(name, write=True)
	if state.get("unit") and not doc.orders:
		from .bu_procurement import bind_company

		if warehouse and state.get("service"):
			terms.fail("A service request cannot contain stock items.")
		bind_company(doc, state, company, submission_id)
		if warehouse:
			state["contract"]["warehouse"] = warehouse
	orders.create(doc, state)
	return read.detail(doc, state)


def _working(name, *, price_only=False):
	doc, state = rec.load_request(name, write=True, quote=True, price_only=price_only)
	from .procurement_services import validate_lines

	validate_lines(state)
	demand.require_approved(doc, state)
	rec.editable(doc)
	if doc.status not in ("Sourcing", "Rejected"):
		terms.fail("This selection is frozen. Reopen it to start a new approval.")
	if state.get(demand.KEY):
		rec.assert_current(doc, state)
	return doc, state
