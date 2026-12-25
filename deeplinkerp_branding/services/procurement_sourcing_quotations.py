"""Materialize real offers using native buying documents and normal native permissions."""

from collections import Counter
from contextvars import ContextVar
from decimal import Decimal
from html import unescape

import frappe
from erpnext.setup.utils import get_exchange_rate
from frappe.utils import flt, strip_html, today

from . import procurement_sourcing_terms as terms
from .purchase_source_service import _check_automatic_price_writes, _native, _write_fields

SQ = "Supplier Quotation"
SYNC_HOOK = "custom_filters.quote_pricing.sync_quotation_tiers_on_submit"
_pricing_doc = ContextVar("sourcing_pricing_doc", default=None)
_approval_quote = ContextVar("sourcing_approval_quote", default=None)


def is_approved_quote_submission(doc):
	return _approval_quote.get() is doc and doc.doctype == SQ and doc.docstatus == 1


def is_sourcing_only_quote(doc):
	"""Durable evidence for later native cancel/resync; never true merely because a quote was linked."""
	return bool(
		doc.doctype == SQ
		and doc.name
		and frappe.db.exists("DocType", "DLP Sourcing Quote")
		and frappe.get_meta("DLP Sourcing Quote").has_field("scope_only_submission")
		and frappe.db.exists(
			"DLP Sourcing Quote",
			{
				"supplier_quotation": doc.name,
				"parenttype": "DLP Sourcing Request",
				"parentfield": "quotes",
				"scope_only_submission": 1,
			},
		)
	)


def requires_submitted_quotation():
	if SYNC_HOOK not in frappe.get_doc_hooks().get(SQ, {}).get("on_submit", []):
		return False
	return not getattr(frappe.get_attr(SYNC_HOOK), "respects_sourcing_price_scope", False)


def is_sourcing_price_context(ctx):
	"""Native Item Price writer opt-out, only for a real sourcing document and exact native row."""
	doc = _pricing_doc.get()
	if doc is not None:
		return (
			ctx.get("doctype") == doc.doctype
			and ctx.get("name") == doc.name
			and any(
				r.name and (r.name, r.item_code) == (ctx.get("child_docname"), ctx.get("item_code"))
				for r in doc.items
			)
		)
	if (
		ctx.get("doctype") not in ("Purchase Order", SQ)
		or not ctx.get("name")
		or not ctx.get("child_docname")
	):
		return False
	dt, name = ctx["doctype"], ctx["name"]
	if dt == SQ:
		kind = "DLP Sourcing Quote"
		if not frappe.db.exists("DocType", kind) or not frappe.get_meta(kind).has_field(
			"scope_only_submission"
		):
			return False
		filters = {
			"supplier_quotation": name,
			"supplier_quotation_item": ctx["child_docname"],
			"scope_only_submission": 1,
		}
	else:
		kind, filters = "DLP Sourcing Order", {"purchase_order": name}
	return bool(
		frappe.db.exists("DocType", kind)
		and frappe.db.exists(kind, filters)
		and frappe.db.exists(
			dt + " Item",
			{
				"parenttype": dt,
				"parent": name,
				"parentfield": "items",
				"name": ctx["child_docname"],
				"item_code": ctx.get("item_code"),
			},
		)
	)


def write_native(doc, *, submit=False):
	from erpnext.stock.get_item_details import insert_item_price

	if not getattr(insert_item_price, "respects_sourcing_price_scope", False):
		_check_automatic_price_writes(doc)
	token = _pricing_doc.set(doc)
	try:
		if submit:
			return doc.submit()
		return doc.insert() if doc.is_new() else doc.save()
	finally:
		_pricing_doc.reset(token)


def review_evidence(offers):
	names = sorted(
		{
			o[k]
			for o in offers
			if not o.get("superseded")
			for k in ("supplier_quotation", "price_source")
			if o.get(k)
		}
	)
	evidence = {}
	for name in names:
		quote = frappe.get_doc(SQ, name, for_update=True)
		quote.check_permission("read")
		evidence[name] = {
			"owner": quote.owner,
			"modified_by": quote.modified_by,
			"modified": str(quote.modified),
		}
	return evidence


def revise_draft(doc, line, offer, previous):
	if not previous.get("managed_draft") or not previous.get("supplier_quotation"):
		return
	quote = frappe.get_doc(SQ, previous["supplier_quotation"], for_update=True)
	if quote.docstatus != 0:
		return  # A new offer may never rewrite a submitted or external quotation.
	quote.check_permission("write")
	check_quote(doc, line, previous, quote, allow_expired=True)
	row = next(r for r in quote.items if r.name == previous["supplier_quotation_item"])
	row.rate = row.price_list_rate = offer["rate"]
	row.lead_time_days = offer.get("lead_days")
	quote.valid_till = offer["valid_until"]
	write_native(quote)
	offer.update(managed_draft=True, supplier_quotation=quote.name, supplier_quotation_item=row.name)


def current_reference(offer, source):
	return bool(
		source
		and source.docstatus == 1
		and source.status not in ("Stopped", "Expired", "Cancelled")
		and str(source.modified) == offer["price_source_version"]
	)


def quote_for(doc, line, offer, *, create=True):
	if offer.get("price_source") and not current_reference(
		offer,
		frappe.db.get_value(
			SQ, offer["price_source"], ["docstatus", "status", "modified"], as_dict=True, for_update=True
		),
	):
		terms.fail("The quotation changed. Refresh before replacing this price.")
	if not offer.get("supplier_quotation"):
		if (
			not create
			or not doc.company
			or not line.get("item_code")
			or not line.get("uom")
			or not line.get("qty")
		):
			return None
		row = {**line, **terms.item_terms(line), **offer}
		quote = buying_doc(SQ, doc.company, offer["supplier"], offer["currency"])
		quote.valid_till = offer["valid_until"]
		append_item(quote, row, lead_time_days=offer.get("lead_days"))
		write_native(quote)
		offer.update(
			managed_draft=True, supplier_quotation=quote.name, supplier_quotation_item=quote.items[0].name
		)
	else:
		quote = frappe.get_doc(SQ, offer["supplier_quotation"], for_update=True)
		quote.check_permission("read")
		if not offer.get("managed_draft"):
			if quote.docstatus != 1:
				terms.fail("Select an already submitted supplier quotation.")
			native_line = next((r for r in quote.items if r.name == offer["supplier_quotation_item"]), None)
			if native_line and offer.get("lead_days") is None:
				offer["lead_days"] = native_line.get("lead_time_days") or 0
	check_quote(doc, line, offer, quote)
	item = offer["supplier_quotation_item"]
	reservation = next((q for q in doc.quotes if q.supplier_quotation_item == item), None)
	if reservation:
		if reservation.line_key != line["key"] or reservation.supplier_quotation != quote.name:
			terms.fail("This quotation line already belongs to another demand line.")
	else:
		if frappe.db.get_value(
			"Purchase Order Item", {"supplier_quotation_item": item}, for_update=True
		) or frappe.db.get_value(
			"Purchase Order Item",
			{"supplier_quotation": quote.name, "supplier_quotation_item": ["is", "not set"]},
			for_update=True,
		):
			terms.fail("This quotation line already belongs to a purchase order.")
		if frappe.db.get_value("DLP Sourcing Quote", {"supplier_quotation_item": item}, for_update=True):
			terms.fail("This quotation line already belongs to a sourcing offer.")
		doc.append(
			"quotes",
			{
				"offer_id": offer["id"],
				"line_key": line["key"],
				"supplier_quotation": quote.name,
				"supplier_quotation_item": item,
			},
		)
	return quote


def check_quote(doc, line, offer, quote, *, allow_expired=False):
	if (
		quote.company != doc.company
		or quote.supplier != offer["supplier"]
		or quote.currency != offer["currency"]
		or quote.docstatus == 2
		or quote.status in ("Cancelled", "Stopped")
		or (
			not allow_expired
			and (quote.status == "Expired" or (quote.valid_till and str(quote.valid_till) < today()))
		)
		or terms.iso_date(quote.valid_till) != offer["valid_until"]
	):
		terms.fail("The native supplier quotation does not match the selected terms.")
	row = next((r for r in quote.items if r.name == offer.get("supplier_quotation_item")), None)
	if row is None:
		terms.fail("The quoted item does not belong to this supplier quotation.")
	if line.get("specification") and _specification(row.description) != _specification(line["specification"]):
		terms.fail("The quotation specification does not match the purchase demand.")
	if offer.get("lead_days") is not None and (row.get("lead_time_days") or 0) != offer["lead_days"]:
		terms.fail("The lead time differs from the native supplier quotation.")
	expected = {**line, **offer, **terms.item_terms(line)}
	# A pre-existing quote covers the requested quantity. The PO is checked against its award.
	if "quoted_qty" in offer:
		expected["qty"] = offer["quoted_qty"]
	check_row(quote, row, expected)
	check_totals(quote)


def _specification(value):
	return " ".join(unescape(strip_html(value or "")).split())


def approve_quotes(doc, snapshot):
	# Record locks are taken in stable order when multiple external quotations are selected.
	groups = {}
	for row in snapshot["rows"]:
		groups.setdefault(row["supplier_quotation"], []).append(row)
	for name, rows in sorted(groups.items()):
		quote = frappe.get_doc(SQ, name, for_update=True)
		quote.check_permission("read")
		for row in rows:
			check_quote(doc, row, row, quote)
		if quote.docstatus == 0:
			if Counter(r.name for r in quote.items) != Counter(r["supplier_quotation_item"] for r in rows):
				terms.fail("Cannot submit unselected lines on a supplier quotation.")
			if requires_submitted_quotation():
				terms.fail(
					"Submitting this quotation would write master prices. Select an already submitted supplier quotation."
				)
			quote.check_permission("submit")
			token = _approval_quote.set(quote)
			try:
				write_native(quote, submit=True)
			finally:
				_approval_quote.reset(token)
			for row in rows:
				check_quote(doc, row, row, quote)
			for link in doc.quotes:
				if link.supplier_quotation == name:
					link.scope_only_submission = 1


def buying_doc(doctype, company, supplier, currency):
	_native("Company", company)
	frappe.has_permission(doctype, "create", throw=True)
	_write_fields(doctype, {"company", "supplier", "currency", "items"})
	_write_fields(doctype + " Item", {"item_code", "uom", "qty", "rate"}, doctype)
	doc = frappe.new_doc(doctype)
	doc.company, doc.supplier, doc.currency = company, supplier, currency
	doc.transaction_date = today()
	base = frappe.get_cached_value("Company", company, "default_currency")
	doc.conversion_rate = get_exchange_rate(currency, base, doc.transaction_date, args="for_buying")
	if not doc.conversion_rate or doc.conversion_rate <= 0:
		terms.fail("An ERP buying exchange rate is required.")
	# Purchase User usually lacks permlevel 1. Never override that permission:
	# native pricing may run, but the terms must still match exactly or the transaction rolls back.
	if doc.has_permlevel_access_to("ignore_pricing_rule", permission_type="write"):
		doc.ignore_pricing_rule = 1
	doc.disable_rounded_total = 1
	doc.set("items", [])
	return doc


def _unlocated_warehouse(doc, code):
	"""Use the buying company's unlocated balance only if ERP has no warehouse."""
	from erpnext.stock.get_item_details import get_item_warehouse_
	from frappe.utils.nestedset import get_ancestors_of

	from .inventory_detail_service import get_category_definition
	from .mexico_factory import BRANCHES, SUFFIX

	if doc.company not in SUFFIX or doc.doctype != "Purchase Order":
		return
	item = frappe.get_cached_doc("Item", code)
	if not item.is_stock_item or get_item_warehouse_(doc, item, True):
		return
	groups = {item.item_group, *get_ancestors_of("Item Group", item.item_group)}
	category = next(
		(
			key
			for key in ("mold", "semi_finished", "finished_goods")
			if get_category_definition(key)["root_item_group"] in groups
		),
		"material",
	)
	label = BRANCHES[category]
	active = {"company": doc.company, "disabled": 0}
	parent = frappe.db.get_value("Warehouse", {**active, "warehouse_name": label, "is_group": 1})
	if not parent:
		return
	options = frappe.get_list(
		"Warehouse",
		filters={**active, "is_group": 0, "parent_warehouse": parent, "warehouse_name": "Saldo " + label},
		pluck="name",
		limit_page_length=2,
	)
	if len(options) == 1:
		return options[0]


def append_item(doc, row, **links):
	values = {k: row[k] for k in ("item_code", "qty", "uom", "stock_uom", "conversion_factor", "rate")}
	target = None
	if doc.doctype == "Purchase Order":
		target = row.get("warehouse") or _unlocated_warehouse(doc, row["item_code"])
	if target:
		warehouse = _native("Warehouse", target)
		if warehouse.company != doc.company or warehouse.disabled or warehouse.is_group:
			terms.fail("Invalid material request warehouse.")
		values["warehouse"] = warehouse.name
	if row.get("specification"):
		values["description"] = row["specification"]
	doc.append("items", {**values, **links, "price_list_rate": row["rate"]})


def check_row(doc, actual, expected):
	if any(actual.get(k) != expected.get(k) for k in ("item_code", "uom", "stock_uom")):
		terms.fail("The item or unit differs from the approved offer.")
	for field in ("qty", "conversion_factor", "rate", "price_list_rate", "net_rate"):
		value = expected["rate" if field in ("net_rate", "price_list_rate") else field]
		if Decimal(str(actual.get(field) or 0)) != Decimal(str(value)):
			terms.fail("The native quantity or price differs from the approved offer.")
	expected_amount = flt(
		Decimal(str(expected["rate"])) * Decimal(str(expected["qty"])), actual.precision("amount")
	)
	if (
		actual.amount != expected_amount
		or actual.net_amount != expected_amount
		or any(
			actual.get(k)
			for k in (
				"discount_amount",
				"discount_percentage",
				"margin_rate_or_amount",
				"distributed_discount_amount",
				"is_free_item",
				"pricing_rules",
			)
		)
	):
		terms.fail("The native amount or discount differs from the approved offer.")


def check_totals(doc):
	if (
		any(
			doc.get(k)
			for k in (
				"discount_amount",
				"additional_discount_percentage",
				"base_discount_amount",
				"pricing_rules",
			)
		)
		or doc.grand_total != doc.net_total
		or doc.net_total != doc.total
		or any(r.tax_amount or r.get("base_tax_amount") for r in doc.get("taxes") or [])
	):
		terms.fail("Unapproved discounts or charges on a sourcing document.")
