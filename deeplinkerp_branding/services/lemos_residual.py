"""Separate the unsupplied balance of an existing factory order from its posted deliveries."""

from collections import defaultdict
from copy import copy
from decimal import Decimal

import frappe
from frappe import _

from .lemos_cutover import downstream, reservation_totals
from .lemos_orders import _make_factory_order, factory_document_name, plan_order
from .mexico_factory import MOLDES, YUEWEI
from .mexico_stock_migration import amount


def rehome_remaining(name):
	from erpnext.stock.stock_balance import get_reserved_qty, update_bin_qty

	order = frappe.get_doc("Sales Order", name, for_update=True)
	if order.get("custom_production_company") or order.company != YUEWEI or order.docstatus != 1:
		return "out_of_scope"
	if order.get("custom_factory_residual"):
		child = frappe.get_doc("Sales Order", factory_document_name(order.name, MOLDES))
		if child.docstatus != 1 or child.custom_factory_parent != name:
			raise ValueError(f"Missing residual factory order: {name}")
		return child.name
	if (
		order.custom_delegated_fulfilment
		or order.custom_factory_parent
		or order.status in ("Closed", "On Hold", "Completed")
		or not 0 < order.per_delivered < 100
	):
		return "out_of_scope"
	groups = plan_order(order)
	if (
		set(groups) != {MOLDES}
		or order.taxes
		or order.discount_amount
		or order.packed_items
		or order.advance_paid
		or order.per_billed
	):
		return "linked_or_priced_separately"
	if downstream(order, allow_posted_deliveries=True):
		return "linked_fulfilment"
	for dt, field, value in (
		("Payment Entry Reference", "reference_name", name),
		("Journal Entry Account", "reference_name", name),
		("Sales Invoice Item", "sales_order", name),
	):
		if frappe.db.exists(dt, {field: value, "docstatus": ["!=", 2]}):
			return "linked_finance"
	deliveries = frappe.db.sql(
		"""SELECT i.so_detail, i.item_code, i.qty, d.company, d.customer, d.is_return
		FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` d ON d.name=i.parent
		WHERE i.against_sales_order=%s AND d.docstatus=1 ORDER BY d.name,i.name FOR UPDATE""",
		name,
		as_dict=True,
	)
	shipped = defaultdict(Decimal)
	for row in deliveries:
		if row.is_return or row.company != order.company or row.customer != order.customer or row.qty <= 0:
			return "historical_return_or_party"
		shipped[row.so_detail, row.item_code] += amount(row.qty)
	if not deliveries or any(
		shipped[row.name, row.item_code] != amount(row.delivered_qty) for row in order.items
	):
		return "delivery_evidence"
	rows = []
	locations = set()
	already_supplied = Decimal(0)
	for origin, stage in groups[MOLDES]:
		if origin.returned_qty or origin.delivered_by_supplier or origin.item_tax_template:
			return "historical_return_or_tax"
		left = amount(origin.qty) - amount(origin.delivered_qty)
		if left < 0:
			return "overdelivery"
		already_supplied += amount(origin.delivered_qty) * amount(origin.net_rate)
		if left:
			line = copy(origin)
			line.qty = float(left)
			line.stock_qty = float(left * amount(origin.conversion_factor))
			rows.append((line, stage))
			if origin.warehouse:
				locations.add((origin.item_code, origin.warehouse))
	keys = [r.item_code for r in order.items]
	before = reservation_totals(keys)
	reference = order.custom_crm_order_no or order.po_no or name
	child = _make_factory_order(order, MOLDES, rows, {"discount": {MOLDES: Decimal(0)}}, reference)
	if amount(child.grand_total) + already_supplied != amount(order.grand_total):
		raise ValueError(f"Delivered and unsupplied values do not reconcile: {name}")
	# Posted deliveries keep their links to the active original for billing. Only
	# the unfilled lines release their planned warehouse to the new native order.
	for row in order.items:
		if row.warehouse:
			locations.add((row.item_code, row.warehouse))
		frappe.db.set_value(
			"Sales Order Item",
			row.name,
			{"custom_factory_previous_warehouse": row.warehouse, "warehouse": None},
			update_modified=False,
		)
	order.db_set(
		{
			"custom_factory_residual": 1,
			"custom_delegated_fulfilment": 1,
			"custom_agency_order_no": reference,
			"set_warehouse": None,
		},
		notify=False,
	)
	child.db_set("custom_process_status", "Pending Final Payment", notify=False)
	for code, wh in sorted(locations):
		update_bin_qty(code, wh, {"reserved_qty": get_reserved_qty(code, wh)})
	if before != reservation_totals(keys):
		raise ValueError(f"Residual reservations do not reconcile: {name}")
	return child.name


def check_historical_issuer(invoice, explicit_orders):
	"""Keep original deliveries on their posted company until Finance corrects their billing basis."""
	origins = set(explicit_orders)
	so_rows = {r.get("so_detail") for r in invoice.items if r.get("so_detail")}
	dn_rows = {r.get("dn_detail") for r in invoice.items if r.get("dn_detail")}
	if so_rows:
		origins.update(
			frappe.get_all(
				"Sales Order Item",
				filters={"name": ["in", sorted(so_rows)]},
				pluck="parent",
				limit_page_length=0,
			)
		)
	if dn_rows:
		origins.update(
			frappe.get_all(
				"Delivery Note Item",
				filters={"name": ["in", sorted(dn_rows)]},
				pluck="against_sales_order",
				limit_page_length=0,
			)
		)
	# Some native invoice imports provide a delivery number and SKU without its row ID.
	notes = {
		(r.delivery_note, r.item_code)
		for r in invoice.items
		if r.get("delivery_note") and not r.get("dn_detail")
	}
	if notes:
		items = frappe.get_all(
			"Delivery Note Item",
			filters={"parent": ["in", sorted({n for n, _ in notes})]},
			fields=["parent", "item_code", "against_sales_order"],
			limit_page_length=0,
		)
		origins.update(r.against_sales_order for r in items if (r.parent, r.item_code) in notes)
	origins.discard(None)
	origins.discard("")
	if not origins:
		return
	for record in frappe.get_all(
		"Sales Order",
		filters={"name": ["in", sorted(origins)], "custom_historical_billing_company": ["is", "set"]},
		fields=["name", "company", "custom_historical_billing_company"],
		limit_page_length=0,
	):
		issuer = record.custom_historical_billing_company
		if record.company != issuer or invoice.company != issuer:
			frappe.throw(
				_(
					"Finanzas debe ajustar la entrega del pedido {0} antes de facturar con {1}. "
					"订单 {0} 的历史出库由 {1} 开票，请先完成财务调整。"
				).format(record.name, issuer)
			)


def historic_delivery_bill(invoice, order):
	if (
		invoice.doctype != "Sales Invoice"
		or invoice.update_stock
		or invoice.company != order.company
		or invoice.customer != order.customer
	):
		return False
	rows = [r for r in invoice.items if r.sales_order == order.name]
	if not rows or any(not r.dn_detail or not r.delivery_note or not r.so_detail for r in rows):
		return False
	names = tuple(sorted({r.dn_detail for r in rows}))
	# Serialize the available billable quantity on each original delivery line.
	evidence = frappe.db.sql(
		"""SELECT i.name, i.item_code,i.so_detail,i.parent,i.stock_qty FROM `tabDelivery Note Item` i
		JOIN `tabDelivery Note` d ON d.name=i.parent WHERE d.docstatus=1 AND d.company=%s AND d.customer=%s
		AND i.against_sales_order=%s AND i.name IN %s AND NOT d.is_return ORDER BY i.name FOR UPDATE""",
		(order.company, order.customer, order.name, names),
		as_dict=True,
	)
	by_line = {r.name: r for r in evidence}
	billed = defaultdict(Decimal)
	for dn, qty in frappe.db.sql(
		"""SELECT COALESCE(NULLIF(i.dn_detail,''), orig.dn_detail), i.stock_qty
		FROM `tabSales Invoice Item` i LEFT JOIN `tabSales Invoice Item` orig ON orig.name=i.sales_invoice_item
		WHERE i.docstatus=1 AND (i.dn_detail IN %s OR orig.dn_detail IN %s) AND i.parent != %s
		ORDER BY i.name FOR UPDATE""",
		(names, names, invoice.name or ""),
	):
		billed[dn] += amount(qty)
	returned = defaultdict(Decimal)
	for dn, qty in frappe.db.sql(
		"""SELECT i.dn_detail,i.stock_qty FROM `tabDelivery Note Item` i
		JOIN `tabDelivery Note` d ON d.name=i.parent WHERE d.docstatus=1 AND d.is_return=1
		AND i.dn_detail IN %s ORDER BY i.name FOR UPDATE""",
		(names,),
	):
		returned[dn] += abs(amount(qty))
	for row in rows:
		dn = by_line.get(row.dn_detail)
		if not dn or (dn.item_code, dn.so_detail, dn.parent) != (
			row.item_code,
			row.so_detail,
			row.delivery_note,
		):
			return False
		qty = amount(row.qty) * amount(row.conversion_factor)
		if not qty or (qty < 0) != bool(invoice.is_return):
			return False
		billed[row.dn_detail] += qty
	if invoice.is_return:
		return bool(invoice.return_against) and all(billed[k] >= 0 for k in names)
	return all(0 <= billed[k] <= amount(by_line[k].stock_qty) - returned[k] for k in names)


def historic_return(doc, order):
	if (
		not doc.is_return
		or not doc.return_against
		or doc.company != order.company
		or doc.customer != order.customer
	):
		return False
	previous = frappe.db.sql(
		"""SELECT i.name, i.so_detail, i.item_code FROM `tabDelivery Note Item` i
		JOIN `tabDelivery Note` d ON d.name=i.parent WHERE d.docstatus=1 AND NOT d.is_return
		AND d.company=%s AND d.customer=%s AND d.name=%s AND i.against_sales_order=%s""",
		(order.company, order.customer, doc.return_against, order.name),
	)
	identity = {r[0]: r[1:] for r in previous}
	return all(
		row.qty < 0 and identity.get(row.dn_detail) == (row.so_detail, row.item_code)
		for row in doc.items
		if row.against_sales_order == order.name
	)


def check_historical_cancel(doc, method=None):
	if not doc.is_return and any(
		frappe.get_cached_value("Sales Order", name, "custom_factory_residual")
		for name in {r.against_sales_order for r in doc.items if r.against_sales_order}
	):
		frappe.throw(
			_("Registre una devolución de la entrega original. Su saldo ya se asignó al pedido de fábrica.")
		)


def factory_manifest(master, child, manifest):
	from crm_integration.crm_integration.api import _crm_number, _crm_source_matches_row

	bound = {str(r.custom_crm_order_item_id): r for r in master.items if r.custom_crm_order_item_id}
	by_origin = {r.custom_factory_origin_row: r for r in child.items}
	result = []
	for raw in manifest:
		identity = str(raw.get("id") or raw.get("crm_order_item_id") or raw.get("crmOrderItemId") or "")
		origin = bound.get(identity)
		if not origin:
			supply = _crm_number(raw.get("supplyPrice"))
			source = dict(
				raw,
				qty=_crm_number(raw.get("quantity")),
				rate=supply if supply and supply > 0 else _crm_number(raw.get("unitPrice")),
			)
			matches = [
				r
				for r in master.items
				if not r.custom_crm_order_item_id and _crm_source_matches_row(source, r)
			]
			if len(matches) != 1:
				frappe.throw(_("No se pudo identificar la línea {0} del pedido original.").format(identity))
			origin = matches[0]
		if line := by_origin.get(origin.name):
			row = dict(raw)
			if master.get("custom_factory_residual"):
				row["quantity"] = line.qty
			result.append(row)
	return result
