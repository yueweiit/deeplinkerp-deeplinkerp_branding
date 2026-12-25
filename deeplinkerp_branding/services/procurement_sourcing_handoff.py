"""Adopt an eligible DingTalk requisition without changing its source."""

import json

import frappe
from frappe.utils import now

from . import procurement_demand_approval as demand
from . import procurement_sourcing_intake as intake
from . import procurement_sourcing_queue as worklist
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_source_contract as contract
from . import purchase_source_service as service
from .operating_expense_contract import digest
from .procurement_source_kind import goods_lane
from .purchase_repost_boundary import procurement_entry

KEY = "oa_handoff"
UNAVAILABLE = "This DingTalk request is archived or already has a purchase order."


def candidate(doc, state):
	ref = state.get("source_ref")
	return (
		doc.get("ding_stage") == "ready"
		and state.get("purchase_type") != "Production"
		and doc.company
		and doc.source_version
		and not state.get(KEY)
		and isinstance(ref, dict)
		and bool(ref.get("business_id"))
		and not doc.orders
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def continue_purchase(
	name: str,
	source_version: str,
	codes: list | str | None = None,
	shipment: str = "",
	material_version: str = "",
):
	from . import procurement_sourcing_read as read

	rec.require_buyer()
	if not rec.can_write():
		terms.denied()
	doc, state = _request(terms.plain(name, required=True), shipment=shipment)
	if doc.source_type != "OA" or not doc.source_name or not rec.visible(doc):
		terms.denied()
	rec.require_write_scope(doc, state)
	source = frappe.get_doc(service.DOCTYPE, doc.source_name)
	previous = state.get(KEY)
	shipment = (previous or {}).get("shipment") or shipment
	if shipment:
		from .logistics_procurement import verify_handoff

		logistics_source = verify_handoff(shipment, source, doc.company)
	if source_version != doc.source_version and not (
		previous and source_version == previous["initial_version"]
	):
		terms.fail("The original purchase demand changed. Open it again before continuing.")
	if (
		doc.orders
		or not source.get(service.SOURCE_ID_FIELD)
		or worklist._linked_sources([source.name], include_cancelled=True)
	):
		terms.fail(UNAVAILABLE)
	current, company, due, raw_lines, version, _ = _snapshot(source, shipment=bool(shipment))
	if not shipment and not previous and goods_lane(current) == "Production":
		terms.fail(UNAVAILABLE)
	if not previous and version != source_version:
		terms.fail("The original purchase demand changed. Open it again before continuing.")
	if previous and previous["version"] == version:
		return read.detail(doc, state)
	if previous and source_version != doc.source_version:
		terms.fail("The original purchase demand changed. Open it again before continuing.")
	if not company or company != doc.company:
		terms.fail("Confirm the original service company before continuing this requisition.")
	company = service._native("Company", company).name
	prepare_demand(doc, state, current, due, raw_lines, version)
	if shipment:
		state[KEY]["shipment"] = shipment
	# The mirror has the final form and past task decisions, not the form revision
	# attached to each decision after a return. Retain it as origin, not ERP approval.
	changes = []
	if shipment:
		from .logistics_procurement import confirm_materials

		if codes and material_version:
			terms.fail("Check the current specification before confirming the item.")
		changes = confirm_materials(logistics_source, current, state, material_version)
	if codes:
		from .procurement_sourcing_bulk import apply_codes

		changes = apply_codes(doc, state, codes)
	demand.open_review(doc, state)
	rec.persist_user_terms(doc, state, "continue_dingtalk_demand", demand=state[demand.KEY], changes=changes)
	return read.detail(doc, state)


def prepare_demand(doc, state, current, due, raw_lines, version):
	lines = terms.source_lines(raw_lines)
	for offer in state["offers"]:
		offer["superseded"] = True
	previous = state.get(KEY)
	original_version = doc.source_version or version
	doc.title = str(current.get("description") or current.get("business_id") or "").strip()[:140]
	doc.due_date, doc.currency, doc.source_version = due, current.get("currency"), version
	state.update(
		lines=lines,
		source_ref={"business_id": current.get("business_id"), **current["oa_identity"]},
		requested_amount=current.get("requested_amount"),
		purchase_type=goods_lane(current),
		goods_category=current.get("goods_category"),
		participants=[],
		source_facts={"lines": [l["source"] for l in lines]},
		oa_handoff={
			"by": frappe.session.user,
			"at": now(),
			"version": version,
			"routing_version": 2,
			"initial_version": previous["initial_version"] if previous else original_version,
			"originator_user_id": current.get("originator_user_id"),
		},
	)


def _request(name, *, shipment=""):
	if not name.startswith((worklist.LIVE_PREFIX, worklist.HISTORY_PREFIX)):
		doc = rec.request_doc(name, lock=True)
		return doc, json.loads(doc.payload)
	identity = worklist.mirror_identity(name)
	source_name = frappe.db.get_value(
		service.DOCTYPE, {service.SOURCE_ID_FIELD: identity}, "name", for_update=True
	)
	if not source_name:
		terms.fail(UNAVAILABLE)
	key = rec.key_for("OA", source_name)
	if frappe.db.get_value(rec.REQUEST, key, "name", for_update=True):
		doc, state = _request(key)
		if state.get(KEY):
			return doc, state
	else:
		doc, state = rec.new_request("OA", source_name)
	header, original = worklist.source_detail(name)
	if (header.ding_stage != "ready" and not shipment) or header.source_name != source_name:
		terms.fail(UNAVAILABLE)
	doc.company, doc.source_version = header.company, header.source_version
	state.update({k: v for k, v in original.items() if k not in ("audit", "offers")})
	return doc, state


def assert_current(doc, source, state, *, check_payment=False):
	legacy_order = doc.status == "Ordered" and not state[KEY].get("routing_version")
	current, company, _, _, version, evidence = _snapshot(
		source,
		check_payment=check_payment,
		legacy_order=legacy_order,
		shipment=bool(state[KEY].get("shipment")),
	)
	if state[KEY].get("transition") and not intake.production_approval(current):
		terms.fail(UNAVAILABLE)
	if company != doc.company or version != state[KEY]["version"]:
		terms.fail("The original purchase demand changed. Check the DingTalk approval before proceeding.")
	if check_payment and (reason := service.cashier_payment_reason(evidence)):
		terms.fail(reason)


def prevent_parallel_order(source):
	"""Run under the same source lock as the existing native OA binding."""
	payload = frappe.db.get_value(rec.REQUEST, rec.key_for("OA", source.name), "payload", for_update=True)
	if payload and json.loads(payload).get(KEY):
		terms.fail("Continue this DingTalk requisition through its ERP purchasing request.")


def guard_payment(order_name):
	if not order_name or not frappe.db.exists("DocType", rec.ORDER_LINK):
		return
	parent = frappe.db.get_value(
		rec.ORDER_LINK, {"purchase_order": order_name, "parenttype": rec.REQUEST}, "parent"
	)
	row = (
		frappe.db.get_value(
			rec.REQUEST, parent, ["source_type", "source_name", "company", "payload"], as_dict=True
		)
		if parent
		else None
	)
	adoption = json.loads(row.payload).get(KEY) if row and row.source_type == "OA" else None
	if not adoption:
		return
	source = frappe.get_doc(service.DOCTYPE, row.source_name)
	current, company, _, _, version, evidence = _snapshot(
		source,
		check_payment=True,
		legacy_order=not adoption.get("routing_version"),
		shipment=bool(adoption.get("shipment")),
	)
	if company != row.company or version != adoption["version"]:
		terms.fail("The original purchase demand changed. Check the DingTalk approval before proceeding.")
	if reason := service.cashier_payment_reason(evidence):
		terms.fail(reason)
	if contract.approval_stage(current) != "pending":
		terms.fail("The original purchase application must be approved before payment.")


def _snapshot(source, *, check_payment=False, legacy_order=False, shipment=False):
	# The local source row is locked by the caller. Read the mirrored approval, never call DingTalk.
	if source.get("purchase_order") or (
		frappe.get_meta("Purchase Order").has_field("custom_oa_purchase_expense")
		and frappe.db.get_value(
			"Purchase Order", {"custom_oa_purchase_expense": source.name}, "name", for_update=True
		)
	):
		terms.fail(UNAVAILABLE)
	current, evidence = service._fresh_source(source, cashier=None if check_payment else [])
	if (
		not current.get("business_id")
		or not current.get("originator_user_id")
		or current.get("source_id") != source.get(service.SOURCE_ID_FIELD)
	):
		terms.fail(UNAVAILABLE)
	if legacy_order:
		if contract.approval_stage(current) != "pending":
			terms.fail(UNAVAILABLE)
		company, due, lines, version = intake._source_facts(source, current)
		title = str(current.get("description") or current["business_id"]).strip()[:140]
		return current, company, due, lines, digest([version, title]), evidence
	company, due, lines, version, _ = worklist.source_facts(source, current)
	if worklist.phase_for(current, lines, shipment=shipment) != "ready":
		terms.fail(UNAVAILABLE)
	return current, company, due, lines, version, evidence
