"""MES report evidence and posted receipts, projected per original sales order."""

from collections import Counter, defaultdict
from decimal import Decimal

import frappe

from .purchase_payment_service import _require_fields


def production_progress(docs, reports):
	from .inventory_bom_lookup import EQUIVALENT_MEASURES

	received, started = _receipts(docs)
	result = {}
	for name in started | reports.keys():
		order = docs[name]
		demand = Counter()
		lines = order.get("items")
		for line in lines:
			if line.stock_qty and line.stock_qty > 0:
				demand[line.item_code] += Decimal(str(line.stock_qty))
		total = sum(demand.values())
		if not total:
			continue
		# Extra pieces on one SKU cannot cover shortages on a different SKU.
		done = sum(min(qty, received[name][sku]) for sku, qty in demand.items())
		report = reports.get(name) or {}
		reported = Decimal(str(report.get("finished") or 0))
		row = {"dlp_production": "started"}
		if done:
			row["dlp_production"] = "received" if done == total else "partial"
		elif reported:
			row["dlp_production"] = "reported" if reported == total else "report_partial"
		units = {i.get("stock_uom") for i in lines}
		if units <= EQUIVALENT_MEASURES[0]:
			units = {"pieza"}
		if len(units) == 1 and None not in units:
			row.update(dlp_finished_qty=float(done), dlp_target_qty=float(total), dlp_stock_unit=units.pop())
			if reported:
				row["dlp_reported_qty"] = float(reported)
		result[name] = row
	return result


def _receipts(docs):
	received, started = defaultdict(Counter), set()
	if not docs or not frappe.has_permission("Stock Entry", "read"):
		return received, started
	fields = {"stock_entry_type", "custom_sales_order", "custom_mes_receipt", "items"}
	try:
		_require_fields("Stock Entry", fields)
		_require_fields("Stock Entry Detail", {"transfer_qty", "item_code", "t_warehouse"}, "Stock Entry")
	except frappe.PermissionError:
		return received, started
	headers = frappe.get_list(
		"Stock Entry",
		filters={
			"docstatus": 1,
			"custom_mes_receipt": 1,
			"custom_sales_order": ["in", list(docs)],
			"stock_entry_type": ["in", ["Finished Goods Receipt", "Semi Finished Goods Receipt"]],
		},
		fields=["name", "custom_sales_order", "stock_entry_type"],
		limit_page_length=0,
	)
	started.update(h.custom_sales_order for h in headers)
	finished = {
		h.name: h.custom_sales_order for h in headers if h.stock_entry_type == "Finished Goods Receipt"
	}
	if finished:
		for line in frappe.get_all(
			"Stock Entry Detail",
			filters={
				"parenttype": "Stock Entry",
				"parentfield": "items",
				"parent": ["in", list(finished)],
				"t_warehouse": ["is", "set"],
			},
			fields=["parent", "item_code", "transfer_qty"],
			limit_page_length=0,
		):
			received[finished[line.parent]][line.item_code] += Decimal(str(line.transfer_qty))
	return received, started
