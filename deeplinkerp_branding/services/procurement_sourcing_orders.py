"""One native draft per approved supplier/currency; the reverse link survives native form edits."""

import json
from collections import defaultdict
from contextvars import ContextVar

import frappe
from frappe.utils import today

from . import procurement_demand_approval as demand
from . import procurement_sourcing_quotations as quotations
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .procurement_source_kind import GENERAL_SERVICE

ORDER = "Purchase Order"
creating_order = ContextVar("sourcing_native_order", default=None)
HEADER = (
	"company",
	"supplier",
	"currency",
	"conversion_rate",
	"buying_price_list",
	"price_list_currency",
	"transaction_date",
	"set_warehouse",
	"tax_category",
	"plc_conversion_rate",
	"schedule_date",
	"ignore_pricing_rule",
	"discount_amount",
	"base_discount_amount",
	"additional_discount_percentage",
	"apply_discount_on",
	"taxes_and_charges",
	"total",
	"net_total",
	"base_total",
	"base_net_total",
	"total_taxes_and_charges",
	"grand_total",
	"base_grand_total",
	"rounded_total",
	"base_rounded_total",
	"rounding_adjustment",
	"disable_rounded_total",
	"is_subcontracted",
	"custom_oa_purchase_expense",
	"custom_sourcing_request",
)
ITEM = (
	"name",
	"item_code",
	"item_name",
	"description",
	"warehouse",
	"item_tax_template",
	"item_tax_rate",
	"qty",
	"stock_qty",
	"uom",
	"stock_uom",
	"conversion_factor",
	"rate",
	"amount",
	"net_rate",
	"net_amount",
	"base_rate",
	"base_amount",
	"base_net_rate",
	"base_net_amount",
	"price_list_rate",
	"base_price_list_rate",
	"discount_amount",
	"discount_percentage",
	"distributed_discount_amount",
	"margin_type",
	"margin_rate_or_amount",
	"is_free_item",
	"pricing_rules",
	"supplier_quotation",
	"supplier_quotation_item",
	"material_request",
	"material_request_item",
	"schedule_date",
)
TAX = (
	"charge_type",
	"account_head",
	"add_deduct_tax",
	"category",
	"rate",
	"tax_amount",
	"total",
	"included_in_print_rate",
	"row_id",
	"base_tax_amount",
)


def create(doc, state):
	if doc.orders or doc.status == "Ordered":
		if not doc.orders or doc.status != "Ordered":
			terms.fail("Inconsistent sourcing order links.")
		return
	if (
		not doc.eligible
		or doc.status != "Approved"
		or (state.get("decision") or {}).get("decision") != "Approve"
	):
		terms.fail("Only an independently approved selection can create purchase order drafts.")
	demand.require_approved(doc, state)
	rec.assert_current(doc, state, check_payment=True)
	snapshot = state["submission"]["snapshot"]
	if snapshot != terms.selection(doc, state):
		terms.fail("The selection changed after approval.")
	from . import procurement_service_contracts as contracts

	if contracts.selected(state) and not state["decision"].get("contract_confirmed"):
		terms.denied()
	contract_link = contracts.validate_plan(doc, state)
	groups = defaultdict(list)
	for row in snapshot["rows"]:
		quote = quotations.quote_for(doc, row, row, create=False)
		if not quote or quote.docstatus != 1:
			terms.fail("The selected supplier quotation must be submitted.")
		groups[row["supplier"], row["currency"]].append(row)
	for (supplier, currency), rows in sorted(groups.items()):
		order = quotations.buying_doc(ORDER, doc.company, supplier, currency)
		if (state.get("oa_handoff") or {}).get("shipment"):
			from .logistics_orders import SCOPE

			order.set(SCOPE, "需国际运输")
		if doc.source_type == "OA" and state.get("purchase_type") == "Projects":
			# Only equipment is eligible for goods handoff. R&D stays in the project flow.
			from .procurement_project_control import KIND

			order.set(KIND, "Equipment")
		# Keep the original requested date on the request. Native PO dates cannot precede today.
		order.schedule_date = max(snapshot["due_date"] or today(), today())
		for row in rows:
			links = {k: row[k] for k in ("supplier_quotation", "supplier_quotation_item")}
			if row["purchase_mr"]:
				links.update(material_request=doc.source_name, material_request_item=row["key"])
			warehouse = (state.get("contract") or {}).get("warehouse")
			planned = dict(row, warehouse=warehouse) if warehouse and not row.get("warehouse") else row
			quotations.append_item(order, planned, schedule_date=order.schedule_date, **links)
		token = creating_order.set(order)
		try:
			quotations.write_native(order)
		finally:
			creating_order.reset(token)
		order.reload()
		if (
			order.docstatus != 0
			or (order.company, order.supplier, order.currency) != (doc.company, supplier, currency)
			or order.get("custom_oa_purchase_expense")
			or len(order.items) != len(rows)
		):
			terms.fail("The native order differs from the approved group.")
		for item, row in zip(order.items, rows, strict=True):
			quotations.check_row(order, item, row)
			if row.get("warehouse") and row["warehouse"] != item.warehouse:
				terms.fail("The native order differs from the approved group.")
			if (item.supplier_quotation, item.supplier_quotation_item) != (
				row["supplier_quotation"],
				row["supplier_quotation_item"],
			):
				terms.fail("The native order lost its approved quotation link.")
		quotations.check_totals(order)
		workflow = {}
		if (state["submission"].get("routing") or {}).get("rehearsal"):
			if not rec.admin_rehearsal():
				terms.denied()
		elif doc.get("group_request"):
			from .procurement_group_dingtalk import new_dispatch

			workflow = new_dispatch(doc, state, order)
		doc.append(
			"orders",
			{
				**workflow,
				**contract_link,
				"purchase_order": order.name,
				"supplier": supplier,
				"currency": currency,
				"native_terms": rec.encode(_native_terms(order)),
			},
		)
	doc.status = "Ordered"
	if state.get("oa_handoff") and not state.get("purchase_type"):
		# Previous approvals did not sign a type. Preserve that basis and classify downstream views.
		from .procurement_sourcing_queue import request_type

		state["order_purchase_type"] = request_type(doc, state)
	rec.persist(doc, state, "create_draft_orders", orders=[r.purchase_order for r in doc.orders])


def validate_order(order, method=None, *args, **kwargs):
	"""Hook for validate/before_submit/before_update_after_submit/on_trash/before_rename."""
	if order.doctype != ORDER:
		return
	from .maquila_orders import protect

	protect(order, method)
	claim = order.get("custom_sourcing_request")
	if not frappe.db.exists("DocType", rec.ORDER_LINK):
		if claim:
			terms.fail("Sourcing order links are not installed.")
		return
	link = (
		frappe.db.get_value(
			rec.ORDER_LINK,
			{"purchase_order": order.name, "parenttype": rec.REQUEST, "parentfield": "orders"},
			["parent", "native_terms"],
			as_dict=True,
		)
		if order.name
		else None
	)
	if claim and (not link or claim != link.parent):
		terms.fail("A sourcing request cannot be attached from the purchase order.")
	if not link:
		if creating_order.get() is order:
			return  # This instance is checked against approval immediately after insert, in this transaction.
		if order.get("amended_from") and frappe.db.exists(
			rec.ORDER_LINK, {"purchase_order": order.amended_from}
		):
			terms.fail("Do not amend a sourced order without a new authorized sourcing request.")
		if _uses_reserved_quote(order) or any(
			line.item_code == GENERAL_SERVICE for line in order.get("items", [])
		):
			terms.fail("Create this order through its approved sourcing request.")
		return  # Never reinterpret an unlinked historical order.
	if method in ("before_rename", "on_trash"):
		terms.fail("A sourced purchase order must retain its original identity.")
	if json.loads(link.native_terms) != _native_terms(order):
		terms.fail("Purchase order terms differ from the approved sourcing record.")
	if method == "before_submit":
		if any(item.item_code == GENERAL_SERVICE for item in order.items):
			from .procurement_service_contracts import validate_plan

			request = rec.request_doc(link.parent, lock=True)
			validate_plan(request, json.loads(request.payload), order=order.name)
		source = frappe.db.get_value(rec.REQUEST, link.parent, ["source_type", "source_name"], as_dict=True)
		if source.source_type == "OA":
			frappe.db.get_value("OA Purchase Request", source.source_name, "name", for_update=True)
			request = frappe.get_doc(rec.REQUEST, link.parent, for_update=True)
			if not request.eligible or request.status != "Ordered":
				terms.fail("The sourcing request is no longer eligible.")
			state = json.loads(request.payload)
			if state.get("purchase_type") == "Projects":
				from .procurement_project_control import KIND

				if order.get(KIND) != "Equipment":
					terms.fail("Select a project purchase type.")
			demand.require_approved(request, state)
			rec.assert_current(request, state, check_payment=True)


def _uses_reserved_quote(order):
	items = {r.supplier_quotation_item for r in order.items if r.get("supplier_quotation_item")}
	headers = {r.supplier_quotation for r in order.items if r.get("supplier_quotation")}
	if not items and not headers:
		return False
	# Serialize an ordinary PO claiming the same native quote with a sourcing reservation.
	# A repeatable-read snapshot taken before the reservation committed is not evidence of absence.
	if items:
		headers.update(
			frappe.get_all("Supplier Quotation Item", filters={"name": ["in", sorted(items)]}, pluck="parent")
		)
	for name in sorted(headers):
		frappe.db.get_value("Supplier Quotation", name, "name", for_update=True)
	header_only = {
		r.supplier_quotation
		for r in order.items
		if r.get("supplier_quotation") and not r.get("supplier_quotation_item")
	}
	return bool(
		(
			items
			and frappe.db.get_value(
				"DLP Sourcing Quote", {"supplier_quotation_item": ["in", sorted(items)]}, for_update=True
			)
		)
		or (
			header_only
			and frappe.db.get_value(
				"DLP Sourcing Quote", {"supplier_quotation": ["in", sorted(header_only)]}, for_update=True
			)
		)
	)


def _native_terms(order):
	# Normalize MariaDB Decimals, floats, dates and empty strings across form/DB reloads.
	def fields(row, names):
		result = {}
		for k in names:
			value = row.get(k)
			df = row.meta.get_field(k)
			if df and df.fieldtype in ("Float", "Currency", "Percent", "Int", "Check"):
				result[k] = float(value or 0)
			else:
				result[k] = str(value) if value not in (None, "") else None
		return result

	return {
		"header": fields(order, HEADER),
		"items": [fields(r, ITEM) for r in order.items],
		"taxes": [fields(r, TAX) for r in order.get("taxes") or []],
	}
