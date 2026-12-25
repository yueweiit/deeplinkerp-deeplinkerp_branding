"""Move open commitments through native company orders while retaining their sales history."""

import frappe

from .lemos_orders import _line_warehouse, dispatch_order, hold_commercial_order, plan_order
from .mexico_factory import MOLDES, SUFFIX, YUEWEI, seller_finished
from .mexico_stock_migration import amount


def reservation_totals(codes):
	return {
		c: amount(qty)
		for c, qty in frappe.db.sql(
			"""SELECT b.item_code,SUM(b.reserved_qty)
		FROM `tabBin` b JOIN `tabWarehouse` w ON w.name=b.warehouse
		WHERE w.company IN %s AND b.item_code IN %s GROUP BY b.item_code""",
			(tuple(SUFFIX), tuple(sorted(set(codes)))),
		)
		if qty
	}


def downstream(order, *, allow_posted_deliveries=False):
	for dt, field in (
		("Work Order", "sales_order"),
		("Delivery Note Item", "against_sales_order"),
		("Sales Invoice Item", "sales_order"),
		("Pick List Item", "sales_order"),
		("Material Request Item", "sales_order"),
		("Purchase Order Item", "sales_order"),
		("Production Plan Sales Order", "sales_order"),
		("Stock Reservation Entry", "voucher_no"),
	):
		status = (
			0 if allow_posted_deliveries and dt in ("Delivery Note Item", "Sales Invoice Item") else ["!=", 2]
		)
		if frappe.db.exists(dt, {field: order.name, "docstatus": status}):
			return dt
	return None


def rehome_open_order(name):
	from erpnext.stock.stock_balance import get_reserved_qty, update_bin_qty

	master = frappe.get_doc("Sales Order", name, for_update=True)
	if (
		master.get("custom_production_company")
		or master.company != YUEWEI
		or master.docstatus != 1
		or master.custom_factory_parent
	):
		return "out_of_scope"
	if master.custom_delegated_fulfilment:
		return "dispatched"
	if master.status in ("On Hold", "Closed", "Cancelled", "Completed"):
		return "closed"
	if master.packed_items:
		return "historical_fulfilment"
	groups = plan_order(master)
	if set(groups) not in ({YUEWEI}, {MOLDES}):
		return "ownership"
	factory, lines = next(iter(groups.items()))
	partial = any(amount(row.delivered_qty) for row, _ in lines)
	if partial and factory == YUEWEI and any(amount(r.qty) > amount(r.delivered_qty) for r, _ in lines):
		if downstream(master, allow_posted_deliveries=True):
			return "linked_fulfilment"
		lines = [(r, stage) for r, stage in lines if amount(r.qty) > amount(r.delivered_qty)]
	elif partial or amount(master.per_billed) or downstream(master):
		return "historical_fulfilment"
	direct = all(
		seller_finished(row.item_code, frappe.get_cached_value("Item", row.item_code, "item_group"))
		for row, _ in lines
	)
	if factory != YUEWEI and (
		amount(master.advance_paid)
		or frappe.db.exists(
			"Payment Entry Reference",
			{"reference_doctype": "Sales Order", "reference_name": name, "docstatus": 1},
		)
		or frappe.db.exists(
			"Journal Entry Account", {"reference_type": "Sales Order", "reference_name": name, "docstatus": 1}
		)
	):
		return "existing_advance"
	if (
		master.get("custom_agency_order_no")
		and factory == YUEWEI
		and (
			not partial
			or not master.set_warehouse
			or any(r.warehouse == master.set_warehouse for r, _stage in lines)
		)
	):
		return "retained"
	codes = [row.item_code for row, _ in lines]
	before = reservation_totals(codes)
	if factory == MOLDES:
		[child] = dispatch_order(master)
		hold_commercial_order(master)
		doc = frappe.get_doc("Sales Order", child)
		if master.custom_process_status in ("Pending Production", "Pending Final Payment", "Deliverable"):
			# Existing MES/CRM production identity remains on the commercial order.
			doc.db_set("custom_process_status", master.custom_process_status, notify=False)
		result = "moved_to_factory"
	else:
		changed = set()
		for row, stage in lines:
			new = _line_warehouse(factory, row, stage)
			if new != row.warehouse:
				changed.update(((row.item_code, row.warehouse), (row.item_code, new)))
				frappe.db.set_value("Sales Order Item", row.name, "warehouse", new, update_modified=False)
			if row.custom_factory_company != factory:
				frappe.db.set_value(
					"Sales Order Item", row.name, "custom_factory_company", factory, update_modified=False
				)
		warehouses = {
			r[0]
			for r in frappe.db.sql(
				"""SELECT DISTINCT warehouse FROM `tabSales Order Item`
			WHERE parent=%s AND qty>delivered_qty AND warehouse IS NOT NULL AND warehouse!=''""",
				name,
			)
		}
		set_wh = master.set_warehouse
		if set_wh and set_wh not in warehouses:
			set_wh = next(iter(warehouses)) if len(warehouses) == 1 else None
		values = {"set_warehouse": set_wh}
		if not direct:
			values["custom_agency_order_no"] = master.custom_crm_order_no or master.po_no or name
		master.db_set(values, notify=False)
		for code, warehouse in sorted(changed):
			if warehouse:
				update_bin_qty(code, warehouse, {"reserved_qty": get_reserved_qty(code, warehouse)})
		result = "seller_stock" if direct else "retained_in_factory"
	if before != reservation_totals(codes):
		raise ValueError(f"Group reserved quantities changed: {name}")
	return result
