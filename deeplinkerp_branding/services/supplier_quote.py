"""Supplier quotation worklist and form. Sourcing owns all price, award and order writes."""

import frappe
from frappe.utils import today

from . import procurement_group_routes as routes
from . import procurement_sourcing_quotations as quotations
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .bu_directory import _registry, unit_labels
from .purchase_payment_service import can_read_fields


def _sources(rows):
	units = {r[key] for r in rows for key in ("unit", "buying_unit") if r[key]}
	return {"requests": rows, "units": unit_labels(_registry(), units) if units else {}}


@frappe.whitelist(methods=["GET"])
def choices(worklist: bool = False):
	if not routes.buyer() or not rec.can_write() or not frappe.has_permission(read.SQ, "create"):
		return _sources([])
	rows = read.queue(
		None,
		None,
		0,
		100,
		None,
		None,
		None,
		erp_quotes=True,
		ledger=True,
		quote_picker="list" if worklist else "form",
	)["rows"]
	data = _sources(rows)
	if worklist:
		data["worklist"] = True
	return data


def reference_prices(view, name, *, lock=False):
	"""Reuse unit prices without reserving a general quotation for a single buying company."""
	name = terms.plain(name, required=True)
	if lock:
		frappe.db.get_value(read.SQ, name, "name", for_update=True)
	quote = read._documents(read.SQ, {name}).get(name)
	if (
		not quote
		or "save_offer" not in view["actions"]
		or not can_read_fields(
			"Supplier Quotation Item", {"description", "item_code", "qty", "uom", "rate"}, read.SQ
		)
	):
		terms.denied()
	scope = read._Scope({quote.company})
	if (
		quote.company not in scope.companies
		or not scope.allowed("Supplier", quote.supplier)
		or not scope.allowed("Currency", quote.currency)
	):
		terms.denied()
	if (
		quote.docstatus != 1
		or quote.status in ("Stopped", "Expired", "Cancelled")
		or (quote.valid_till and str(quote.valid_till) < today())
		or (view["company"] and quote.company != view["company"])
	):
		terms.fail("The native supplier quotation does not match the selected terms.")
	quotations.check_totals(quote)
	prices = {}
	for line in view["lines"]:
		spec = line.get("display_specification") or line.get("specification")
		matches = [
			i
			for i in quote.items
			if line["item_code"]
			and i.item_code == line["item_code"]
			and i.qty == line["qty"]
			and i.uom == line["uom"]
			and (
				not spec or quotations._specification(i.description or "") == quotations._specification(spec)
			)
		]
		if len(matches) == 1 and matches[0].rate > 0 and matches[0].rate == matches[0].net_rate:
			prices[line["key"]] = {"rate": matches[0].rate, "item": matches[0].name}
	return dict(
		name=name,
		version=str(quote.modified),
		supplier=quote.supplier,
		currency=quote.currency,
		valid_until=terms.iso_date(quote.valid_till),
		prices=prices,
	)


@frappe.whitelist(methods=["GET"])
def reference(name: str, quotation: str):
	return reference_prices(read.detail(*rec.load_request(name, price_only=True)), quotation)


@frappe.whitelist(methods=["GET"])
def links(name: str):
	name = terms.plain(name, required=True)
	if name not in read._documents(read.SQ, {name}):
		terms.denied()
	rows, orders = [], {}
	if routes.buyer():
		parents = frappe.get_all(
			"DLP Sourcing Quote",
			filters={"supplier_quotation": name, "parenttype": rec.REQUEST, "parentfield": "quotes"},
			pluck="parent",
			limit_page_length=0,
		)
		# A copied price is recorded in the offer, not in the unique reservation table.
		token = rec.encode({"price_source": name})[1:-1]
		candidates = frappe.get_all(
			rec.REQUEST, filters={"payload": ["like", f"%{token}%"]}, pluck="name", limit_page_length=0
		)
		for parent in sorted(set(parents + candidates)):
			try:
				doc, state = rec.load_request(parent)
				view = read.detail(doc, state)
			except frappe.PermissionError:
				continue
			copied = {o["id"] for o in state["offers"] if o.get("price_source") == name}
			offers = [
				o
				for o in view["offers"] + view["inactive_offers"]
				if o["supplier_quotation"] == name or o["id"] in copied
			]
			if not offers:
				continue
			rows.append(
				dict(read.quote_source(view, state, []), reference=all(o["id"] in copied for o in offers))
			)
			items = {
				(o["supplier_quotation"], o["supplier_quotation_item"])
				for o in offers
				if o["supplier_quotation_item"]
			}
			# One demand can produce multiple POs. Never show a competing supplier's order.
			if not can_read_fields(
				"Purchase Order Item", {"supplier_quotation", "supplier_quotation_item"}, read.PO
			):
				continue
			for key, order in read._documents(read.PO, {o["name"] for o in view["orders"]}).items():
				if any((i.supplier_quotation, i.supplier_quotation_item) in items for i in order.items):
					orders[key] = dict(name=key, docstatus=order.docstatus)
	return {**_sources(rows), "orders": list(orders.values())}
