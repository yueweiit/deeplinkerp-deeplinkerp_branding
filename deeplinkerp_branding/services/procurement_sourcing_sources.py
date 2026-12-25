"""Intake and revalidation of real OA applications and native material demand."""

import hashlib
import json
from collections import defaultdict
from math import isfinite

import frappe
from frappe.utils import flt

from . import procurement_demand_approval as demand
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .procurement_source_kind import require_goods
from .purchase_source_service import _native


def upsert_source(
	source_name,
	company,
	source_version,
	lines,
	source_ref=None,
	requested_amount=None,
	currency=None,
	due_date=None,
	eligible=True,
):
	"""Trusted intake only; return a stable request name, or None for an unadmitted source."""
	source_name = terms.plain(source_name, required=True)
	version = terms.plain(source_version, required=True)
	if type(eligible) not in (bool, int) or eligible not in (0, 1):
		terms.fail("Invalid source eligibility.")
	# Serialize first admission against the actual source, including other native PO writers.
	source = frappe.get_doc("OA Purchase Request", source_name, for_update=True)
	key = rec.key_for("OA", source_name)
	exists = frappe.db.get_value(rec.REQUEST, key, "name", for_update=True)
	eligible = bool(eligible and not rec.historical_order(source))
	if not exists and not eligible:
		return None
	doc, state = _current("OA", source_name, exists)
	if not eligible or doc.status == "Ordered":
		observed = [version, eligible]
		if state.get("observation") == observed:
			return doc.name
		state["observation"] = observed
		doc.eligible = int(eligible)
		if doc.status != "Ordered":
			doc.status = "Sourcing"
			state.pop("submission", None)
			state.pop("decision", None)
			for line in state["lines"]:
				terms.clear_selection(line)
		return rec.persist(doc, state, "Source observed", source_version=version, eligible=eligible)
	company = terms.plain(company)
	if company and not frappe.db.exists("Company", company):
		company = None
	if isinstance(source_ref, dict):
		source_ref = {
			k: terms.plain(source_ref[k], limit=240)
			for k in ("business_id", "process_instance_id", "oa_code", "corp_id")
			if k in source_ref
		}
	else:
		source_ref = terms.plain(source_ref, limit=500)
	try:
		budget = float(requested_amount)
	except (TypeError, ValueError, OverflowError):
		budget = None
	return _replace(
		doc,
		state,
		version,
		company,
		terms.source_lines(lines),
		source_ref,
		budget if budget is not None and isfinite(budget) else None,
		terms.plain(currency),
		terms.iso_date(due_date),
	)


def confirm(material_request):
	rec.require_buyer()
	if not rec.can_write():
		terms.denied()
	mr = frappe.get_doc("Material Request", material_request, for_update=True)
	mr.check_permission("read")
	_native("Company", mr.company)
	key = rec.key_for("Material Request", mr.name)
	doc, state = _current(
		"Material Request", mr.name, frappe.db.get_value(rec.REQUEST, key, "name", for_update=True)
	)
	if not doc.is_new():
		rec.require_write_scope(doc, state)
	if doc.status == "Ordered":
		return doc.name
	lines, version = _shortage(mr)
	return save_shortage(mr, doc, state, lines, version)


def save_shortage(mr, doc, state, lines, version):
	if not lines:
		terms.fail("No confirmed outstanding purchase demand or verified stock shortage.")
	require_goods(lines)
	doc.company = mr.company
	state["requester"] = mr.owner
	rec.require_write_scope(doc, {"lines": lines, "offers": []})
	purpose = str(mr.get("remarks") or mr.get("title") or mr.name).strip()[:140] or mr.name
	return _replace(
		doc,
		state,
		version,
		mr.company,
		lines,
		mr.name,
		None,
		None,
		terms.iso_date(mr.schedule_date),
		demand_title=purpose,
	)


def check_shortage(doc):
	mr = frappe.get_doc("Material Request", doc.source_name, for_update=True)
	mr.check_permission("read")
	state = json.loads(doc.payload)
	if state.get("shortage_selection"):
		from .procurement_sourcing_shortages import check_selection

		return check_selection(doc, mr)
	_, version = _shortage(mr)
	if version != doc.source_version:
		terms.fail("Material demand changed. Confirm the shortage again before proceeding.")


def purchase_open_quantities(requests):
	# Native ordered_qty is in stock units. Draft orders reserve stock units separately.
	reserved = defaultdict(float)
	if requests:
		for r in frappe.get_all(
			"Purchase Order Item",
			filters={"material_request": ["in", [m.name for m in requests]], "docstatus": 0},
			fields=["material_request_item", "stock_qty"],
			limit_page_length=0,
		):
			reserved[r.material_request_item] += r.stock_qty
	return {
		r.name: flt(
			(r.stock_qty - max(r.ordered_qty or 0, r.received_qty or 0) - reserved[r.name])
			/ r.conversion_factor,
			r.precision("qty"),
		)
		for m in requests
		for r in m.items
		if r.conversion_factor > 0
	}


def allocate_stock(remaining, company, line):
	# A balance is shared by all outstanding rows at the same physical location.
	key = (company, line["location"], line["item_code"])
	stock = remaining.setdefault(key, max(0, line["stock"]))
	needed = line["pending"] * line["conversion_factor"]
	remaining[key] = max(0, stock - needed)
	return flt(max(0, needed - stock) / line["conversion_factor"], 9)


CLOSED = ("Stopped", "Cancelled", "Draft", "Ordered", "Received", "Issued", "Transferred")


def _shortage(mr):
	if mr.docstatus != 1 or mr.status in CLOSED:
		terms.fail("Confirm an open, submitted Material Request.")
	if mr.material_request_type == "Purchase":
		quantities = purchase_open_quantities([mr])
	else:
		from .material_request_workspace import ISSUE_TYPES, get_workspace

		if mr.material_request_type not in ISSUE_TYPES:
			terms.fail("This Material Request does not represent a confirmed shortage.")
		view = get_workspace([mr.name])[mr.name]
		remaining, quantities = {}, {}
		for line in view["lines"]:
			if line.get("pick_state") != "short":
				continue
			quantities[line["name"]] = allocate_stock(remaining, mr.company, line)
	return shortage_lines(mr, quantities)


def shortage_lines(mr, quantities):
	from .material_request_workspace import _issue_location

	lines = []
	for row in mr.items:
		if quantities.get(row.name, 0) > 0:
			lines.append(
				{
					"key": row.name,
					"item_code": row.item_code,
					"item_name": row.item_name,
					"specification": row.description,
					"qty": quantities[row.name],
					"uom": row.uom,
				}
			)
	lines = terms.source_lines(lines)
	by_name = {r.name: r for r in mr.items}
	for line in lines:
		item = by_name[line["key"]]
		line["purchase_mr"] = mr.material_request_type == "Purchase"
		line["warehouse"] = item.warehouse if line["purchase_mr"] else _issue_location(mr, item)
	version = hashlib.sha256(
		rec.encode([mr.company, mr.schedule_date, mr.get("remarks"), mr.get("title"), lines]).encode()
	).hexdigest()
	return lines, version


def _current(kind, source, exists):
	if exists:
		doc = frappe.get_doc(rec.REQUEST, rec.key_for(kind, source), for_update=True)
		return doc, json.loads(doc.payload)
	return rec.new_request(kind, source)


def _replace(doc, state, version, company, lines, ref, amount, currency, due, *, demand_title=None):
	facts = {
		"source_version": version,
		"company": company,
		"due_date": due,
		"lines": [l["source"] for l in lines],
	}
	if (
		(doc.eligible or state.get(demand.KEY))
		and facts == state.get("source_facts")
		and not (demand_title and demand.needs_review(doc, state))
	):
		if (state.get("requested_amount"), state.get("source_ref"), doc.currency) != (amount, ref, currency):
			doc.currency = currency
			state.update(requested_amount=amount, source_ref=ref)
			rec.persist(
				doc,
				state,
				"Source display updated",
				requested_amount=amount,
				currency=currency,
				source_ref=ref,
			)
		return doc.name
	doc.eligible, doc.status = 1, "Sourcing"
	doc.source_version, doc.company, doc.currency, doc.due_date = version, company, currency, due
	state.update(
		lines=lines,
		source_facts=facts,
		source_ref=ref,
		requested_amount=amount,
		observation=[version, True],
		participants=[],
	)
	state.pop("submission", None)
	state.pop("decision", None)
	if demand_title:
		doc.title = demand_title
		for offer in state["offers"]:
			offer["superseded"] = True
		demand.open_review(doc, state)
	else:
		state["offers"] = terms.seed_offers(lines)
	return rec.persist(
		doc,
		state,
		"Source admitted" if doc.is_new() else "Source refreshed",
		evidence=facts,
		requested_amount=amount,
		currency=currency,
		source_ref=ref,
		demand=state.get(demand.KEY),
	)


def correct(doc, state, company, changes, additions):
	additions = terms.rows(additions or [], empty=True)
	known = {l["key"]: l for l in state["lines"]}
	new_rows = {}
	for fields in additions:
		key = terms.plain(fields.get("key"), required=True)
		basis = {
			"item_code": terms.plain(fields.get("item_code"), required=True),
			"uom": terms.plain(fields.get("uom"), required=True),
			"qty": terms.number(fields.get("qty"), "qty", positive=True),
			"specification": terms.plain(fields.get("specification"), limit=8000),
			"item_name": terms.plain(fields.get("item_name"), limit=8000),
		}
		if key in known:
			if known[key].get("supplement_input") != basis:
				terms.fail("This supplemental line key was already used with different demand data.")
		elif key in new_rows and new_rows[key] != basis:
			terms.fail("Conflicting supplemental line keys.")
		else:
			new_rows[key] = basis
	if additions and not new_rows and not changes and (not company or company == doc.company):
		return
	if not state.get(demand.KEY):
		rec.editable(doc)
	elif doc.orders:
		terms.fail("This sourcing request is frozen.")
	else:
		rec.assert_current(doc, state)
	if doc.status not in ("Sourcing", "Rejected") or doc.source_type == "Material Request":
		terms.fail("A frozen selection or native material request cannot be corrected.")
	changed = []
	if company and company != doc.company:
		if doc.company:
			terms.fail("A confirmed source company cannot be reassigned.")
		doc.company = _native("Company", terms.plain(company, required=True)).name
		changed.append({"company": doc.company})
	facts = state.get("source_facts") or {}
	if additions and (doc.source_type != "OA" or facts.get("lines")):
		terms.fail("Supplemental lines require an OA source with no structured lines.")
	seen = set()
	for fields in terms.rows(changes or [], empty=True):
		key = terms.plain(fields.get("key"), required=True)
		if key in seen or set(fields) - {"key", "item_code", "qty", "uom"}:
			terms.fail("Invalid sourcing correction.")
		seen.add(key)
		line = terms.by_key(state["lines"], "key", key)
		updates = {k: terms.plain(fields[k], required=True) for k in ("item_code", "uom") if k in fields}
		if (
			state.get(demand.KEY)
			and line.get("item_code")
			and "item_code" in updates
			and updates["item_code"] != line["item_code"]
		):
			# The quantity/unit editor has no authority to bypass a code correction preview.
			terms.denied()
		if "qty" in fields:
			qty = terms.number(fields["qty"], "qty", positive=True)
			if doc.source_type == "OA" and (line["source"] or {}).get("qty") and qty != line["source"]["qty"]:
				terms.fail("The original source quantity cannot be replaced.")
			updates["qty"] = qty
		if all(line.get(k) == v for k, v in updates.items()):
			continue
		line.update(updates)
		terms.item_terms(line)
		terms.clear_selection(line)
		# A quote for a different SKU, quantity or unit isn't evidence for the corrected line.
		for o in state["offers"]:
			if o["line_key"] == key:
				o["superseded"] = True
		changed.append({"key": key, **updates})
	for key, basis in new_rows.items():
		line = terms.source_lines([{**basis, "key": key}], manual=True)[0]
		if not line["item_code"]:
			terms.fail("Choose a known item and a unique supplemental line.")
		terms.item_terms(line)
		line.update(
			source=None,
			origin="Supplement",
			supplement_input=basis,
			rate=None,
			supplier=None,
			currency=None,
			recorded_by=frappe.session.user,
			recorded_at=frappe.utils.now(),
		)
		state["lines"].append(line)
		changed.append(dict(line))
	if changed:
		require_goods(state["lines"])
		demand.refresh_review(doc, state)
		if doc.eligible:
			rec.reopen(doc, state)
		state["participants"] = sorted({*state["participants"], frappe.session.user})
		rec.persist_user_terms(doc, state, "correct_request", changes=changed)
