"""Zero-cost fallback for incoming semi-finished and finished stock only."""

import erpnext
import frappe
from erpnext.stock.stock_ledger import get_valuation_rate
from frappe.utils import flt

from .inventory_detail_service import get_category_definition


def prepare_receipt_rates(doc):
	rows = [
		row
		for row in doc.get("items")
		if row.item_code and row.t_warehouse and not row.s_warehouse and flt(row.transfer_qty) > 0
	]
	if not rows:
		return

	codes = {row.item_code for row in rows}
	codes.update(old.item_code for row in rows if (old := row.get_doc_before_save()))
	eligible = _product_codes(codes)
	for row in rows:
		if row.item_code not in eligible:
			# A draft can retain the previous product's checkbox when its SKU changes.
			old = row.get_doc_before_save()
			if (
				old
				and old.item_code in eligible
				and old.allow_zero_valuation_rate
				and not frappe.get_cached_value("Item", row.item_code, "is_customer_provided_item")
			):
				row.allow_zero_valuation_rate = 0
			continue

		# ERPNext clears a positive basic rate when the zero-rate checkbox is set.
		# Recheck zero-cost drafts as costs may have arrived before submission.
		if not flt(row.basic_rate):
			row.basic_rate = _receipt_rate(doc, row)
			row.set_basic_rate_manually = 0
		row.allow_zero_valuation_rate = int(not flt(row.basic_rate))


def _product_codes(codes):
	# Use the item master, never the pasted group or the destination warehouse.
	item = frappe.qb.DocType("Item")
	group = frappe.qb.DocType("Item Group")
	root = group.as_("product_root")
	roots = [get_category_definition(key)["root_item_group"] for key in ("semi_finished", "finished_goods")]
	return set(
		frappe.qb.from_(item)
		.join(group)
		.on(item.item_group == group.name)
		.join(root)
		.on((group.lft >= root.lft) & (group.rgt <= root.rgt))
		.select(item.name)
		.where(root.name.isin(roots) & (root.lft > 0) & (root.rgt > root.lft))
		.where(item.name.isin(codes) & (item.is_stock_item == 1) & (item.is_customer_provided_item == 0))
		.run(pluck=True)
	)


def _receipt_rate(doc, row):
	args = dict(
		item_code=row.item_code,
		voucher_type=doc.doctype,
		voucher_no=doc.name,
		company=doc.company,
		currency=erpnext.get_company_currency(doc.company),
		allow_zero_rate=True,
		raise_error_if_no_rate=False,
	)
	# A zero ledger rate masks later master prices in the native lookup.
	rate = get_valuation_rate(
		warehouse=row.t_warehouse,
		batch_no=row.batch_no,
		serial_and_batch_bundle=row.serial_and_batch_bundle,
		fallbacks=False,
		**args,
	)
	return rate or get_valuation_rate(warehouse=None, **args) or 0
