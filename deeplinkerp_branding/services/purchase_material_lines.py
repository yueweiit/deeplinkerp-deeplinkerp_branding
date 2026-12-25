"""Material lines for procurement lists: one bounded read per page under native permissions."""

import frappe
from frappe import _
from frappe.model import get_permitted_fields

ORDER = "Purchase Order"
RECEIPT = "Purchase Receipt"
INVOICE = "Purchase Invoice"
LIMIT = 100
# Row ids used only to join source lines; never sent to the browser.
INTERNAL = ("purchase_order_item", "po_detail", "pr_detail")
LINES = {
	ORDER: (
		"Purchase Order Item",
		("item_code", "item_name", "qty", "uom", "rate", "amount", "received_qty", "warehouse"),
	),
	RECEIPT: (
		"Purchase Receipt Item",
		(
			"item_code",
			"item_name",
			"qty",
			"uom",
			"rate",
			"amount",
			"warehouse",
			"purchase_order",
			"purchase_order_item",
			"billed_amt",
		),
	),
	INVOICE: (
		"Purchase Invoice Item",
		(
			"item_code",
			"item_name",
			"qty",
			"uom",
			"rate",
			"amount",
			"purchase_order",
			"po_detail",
			"purchase_receipt",
			"pr_detail",
		),
	),
}


def _permitted(doctype, parenttype=None):
	return set(
		get_permitted_fields(doctype, parenttype=parenttype, permission_type="read", ignore_virtual=True)
	)


def _readable(doctype, names):
	if not names or not frappe.has_permission(doctype, "read"):
		return set()
	return set(
		frappe.get_list(doctype, filters={"name": ["in", sorted(names)]}, pluck="name", limit_page_length=0)
	)


def _linked_lines(parent_doctype, child, parents, line_names, fields):
	"""Child rows of readable parents only; an unreadable source yields no figures, never a guess."""
	from .purchase_payment_service import can_read_fields

	if (
		not line_names
		or not can_read_fields(parent_doctype, {"items"})
		or not fields <= _permitted(child, parent_doctype)
	):
		return {}
	parents = _readable(parent_doctype, parents)
	if not parents:
		return {}
	rows = frappe.get_all(
		child,
		filters={
			"parenttype": parent_doctype,
			"parent": ["in", sorted(parents)],
			"name": ["in", sorted(line_names)],
		},
		fields=["name", *sorted(fields)],
		limit_page_length=0,
	)
	return {row.name: row for row in rows}


def _number(value):
	return float(value or 0)


def _receipt_line(row, orders):
	line = orders.get(row.get("purchase_order_item"))
	if line:
		row["order_qty"] = line.qty
		row["order_received"] = line.received_qty
		row["order_pending"] = max(_number(line.qty) - _number(line.received_qty), 0)
	if "billed_amt" in row and "amount" in row:
		row["payable_pending"] = max(_number(row["amount"]) - _number(row["billed_amt"]), 0)
	return row


def _invoice_line(row, receipts):
	line = receipts.get(row.get("pr_detail"))
	if line:
		row["receipt_qty"] = line.qty
		row["qty_gap"] = _number(row.get("qty")) - _number(line.qty)
	return row


@frappe.whitelist()
def get_material_lines(doctype: str, names: list | str):
	names = frappe.parse_json(names) if isinstance(names, str) else names
	if doctype not in LINES:
		frappe.throw(_("不支持读取该单据的物料"))
	if not isinstance(names, list) or len(names) > LIMIT:
		frappe.throw(_("每次最多读取 {0} 张单据的物料").format(LIMIT))
	if not frappe.has_permission(doctype, "read"):
		frappe.throw(_("没有单据读取权限"), frappe.PermissionError)
	child, wanted = LINES[doctype]
	# Frappe excludes Table fields from get_permitted_fields. Include native permlevels.
	from .purchase_payment_service import can_read_fields

	if not can_read_fields(doctype, {"items"}):
		return {"restricted": True, "fields": [], "documents": {}}
	permitted = _permitted(child, doctype)
	fields = [field for field in wanted if field in permitted]
	if not {"item_code", "qty"} <= set(fields):
		return {"restricted": True, "fields": [], "documents": {}}
	readable = _readable(doctype, {str(name) for name in names if name})
	rows = (
		frappe.get_all(
			child,
			filters={"parenttype": doctype, "parent": ["in", sorted(readable)]},
			fields=["parent", "idx", *fields],
			order_by="parent asc, idx asc",
			limit_page_length=0,
		)
		if readable
		else []
	)
	if doctype == ORDER:

		def build(row):
			return {
				**row,
				"pending_qty": max(row["qty"] - row["received_qty"], 0) if "received_qty" in row else None,
			}
	elif doctype == RECEIPT:
		links = _linked_lines(
			ORDER,
			"Purchase Order Item",
			{r.purchase_order for r in rows if r.get("purchase_order")},
			{r.purchase_order_item for r in rows if r.get("purchase_order_item")},
			{"qty", "received_qty"},
		)

		def build(row):
			return _receipt_line(row, links)
	else:
		links = _linked_lines(
			RECEIPT,
			"Purchase Receipt Item",
			{r.purchase_receipt for r in rows if r.get("purchase_receipt")},
			{r.pr_detail for r in rows if r.get("pr_detail")},
			{"qty"},
		)

		def build(row):
			return _invoice_line(row, links)

	documents = {name: [] for name in readable}
	for row in rows:
		parent = row.pop("parent")
		row.pop("idx", None)
		line = build(dict(row))
		for key in INTERNAL:
			line.pop(key, None)
		documents[parent].append(line)
	return {
		"restricted": False,
		"fields": [field for field in fields if field not in INTERNAL],
		"documents": documents,
	}
