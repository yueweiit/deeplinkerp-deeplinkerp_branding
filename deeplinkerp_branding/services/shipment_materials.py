"""International shipment material lists for receiving: read the overseas cost batch, match open order lines.

Nothing here writes. Cost users read the batch under its native permissions; people who
may create purchase receipts get only the fixed logistics fields below. Order lines
come only from readable, receivable purchase orders. Quantities are suggestions the
receiving drawer pre-fills and the user still confirms line by line.
"""

import re

import frappe
from frappe import _

from . import purchase_payment_service as payment
from .purchase_document_actions import SHIPMENT_WAREHOUSE_PERMISSION, can_use_receiving_warehouse
from .purchase_workflow import _permitted, _readable_fields, _receiving_order

BATCH = "Overseas Cost Batch"
ITEM = "Overseas Cost Item"
ORDER = "Purchase Order"
ORDER_ITEM = "Purchase Order Item"
BATCH_FIELDS = {"name", "batch_no", "waybill_no", "container_no", "current_version", "status", "transport_mode"}
BATCH_KEYS = ("name", "batch_no", "source_approval_no", "waybill_no")
ITEM_FIELDS = {"material_code", "product_name", "quantity", "actual_shipped_qty", "unit", "shipped_uom", "purchase_order_no", "supplier"}
ORDER_FIELDS = {"name", "company", "supplier", "supplier_name", "docstatus", "status", "modified", "per_received", "transaction_date"}
LINE_FIELDS = {"item_code", "qty", "received_qty", "uom"}
LINE_LIMIT = 500
ORDER_LIMIT = 200
CLOSED = ["Closed", "Completed", "On Hold", "Cancelled", "Delivered"]
# Logistics sheets and ERP spell the same unit differently ("个" vs "个：pieza", "pcs", "set").
UNIT_ALIASES = {
    "个": "个", "pcs": "个", "pc": "个", "pieza": "个", "piezas": "个", "nos": "个", "unit": "个", "units": "个",
    "套": "套", "set": "套", "sets": "套", "conjunto": "套",
    "kg": "kg", "公斤": "kg", "千克": "kg",
    "双": "双", "pair": "双", "par": "双",
}


def unit_key(value):
    text = re.split(r"[：:]", str(value or "").strip(), maxsplit=1)[0].strip().lower()
    return UNIT_ALIASES.get(text, text)


def _number(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def material_lines(rows):
    """One entry per material code in sheet order; shipped quantity falls back to the purchase quantity."""
    lines = {}
    for row in rows:
        code = str(row.get("material_code") or "").strip()
        if not code:
            continue
        line = lines.setdefault(code, {"material_code": code, "item_name": "", "shipped_qty": 0.0, "unit": "",
            "purchase_orders": [], "suppliers": []})
        line["item_name"] = line["item_name"] or (row.get("product_name") or "")
        line["unit"] = line["unit"] or (row.get("shipped_uom") or row.get("unit") or "")
        shipped = _number(row.get("actual_shipped_qty"))
        line["shipped_qty"] += shipped if shipped > 0 else _number(row.get("quantity"))
        for key, field in (("purchase_orders", "purchase_order_no"), ("suppliers", "supplier")):
            value = str(row.get(field) or "").strip()
            if value and value not in line[key]:
                line[key].append(value)
    return list(lines.values())


def allocate(lines, candidates):
    """Assign each material's shipped quantity to pending order lines.

    Order lines named on the sheet come first, then the sheet's supplier, then the
    oldest order. Each order line is used up before the next and never twice.
    """
    remaining = {row["line"]: row["pending"] for row in candidates}
    result = []
    for line in lines:
        pool = [row for row in candidates if row["item_code"] == line["material_code"]]
        named = set(line["purchase_orders"])
        suppliers = set(line["suppliers"])
        if named & {row["order"] for row in pool}:
            pool = [row for row in pool if row["order"] in named]
        pool.sort(key=lambda row: (not (suppliers & {row["supplier"], row["supplier_name"]}), str(row["transaction_date"] or ""), row["order"], row["idx"]))
        left, allocations = line["shipped_qty"], []
        for row in pool:
            if left <= 1e-9:
                break
            take = min(left, remaining[row["line"]])
            if take <= 1e-9:
                continue
            remaining[row["line"]] -= take
            left -= take
            allocations.append({"order": row["order"], "line": row["line"], "qty": take, "pending": row["pending"], "uom": row["uom"]})
        orders = {row["order"] for row in pool}
        result.append({
            "material_code": line["material_code"], "item_name": line["item_name"], "shipped_qty": line["shipped_qty"],
            "unit": line["unit"], "allocations": allocations, "unmatched_qty": max(left, 0.0),
            "candidate_orders": len(orders),
            "unit_mismatch": any(unit_key(row["uom"]) != unit_key(line["unit"]) for row in pool) if line["unit"] else False,
        })
    return result


def _reference(value):
    value = (value or "").strip()
    if not re.fullmatch(r"[^\x00-\x1f<>]{1,140}", value):
        frappe.throw(_("请填写有效的物流编号"))
    return value


def _access():
    """native: the cost app's own permissions; receiving: the fixed logistics projection for people who receive goods."""
    if (BATCH_FIELDS | {"source_approval_no"}) <= _readable_fields(BATCH) \
            and ITEM_FIELDS | {"batch", "version", "is_excluded"} <= _readable_fields(ITEM):
        return "native"
    # Receivers see what is physically on the truck, never prices, costs or profit: only the
    # constant BATCH_FIELDS / ITEM_FIELDS are ever selected on this path.
    if frappe.has_permission("Purchase Receipt", "create"):
        return "receiving"
    return None


def _read(access):
    return frappe.get_list if access == "native" else frappe.get_all


def _batch(reference, access):
    rows = _read(access)(BATCH, or_filters=[[key, "=", reference] for key in BATCH_KEYS],
        fields=sorted(BATCH_FIELDS), limit_page_length=2)
    if len(rows) > 1:
        frappe.throw(_("编号对应多个物流批次，请按具体批次号查询或手动选单"))
    return rows[0] if rows else False


def _candidates(codes):
    if not codes or not frappe.has_permission(ORDER, "read") or not ORDER_FIELDS <= _permitted(ORDER) \
            or not LINE_FIELDS <= _permitted(ORDER_ITEM, ORDER):
        return [], []
    orders = frappe.get_list(ORDER, fields=sorted(ORDER_FIELDS),
        filters=[["docstatus", "=", 1], ["status", "not in", CLOSED], ["per_received", "<", 100],
                 [ORDER_ITEM, "item_code", "in", sorted(codes)]],
        order_by="transaction_date asc, name asc", distinct=True, limit_page_length=ORDER_LIMIT)
    orders = list({row.name: row for row in orders}.values())
    if not orders:
        return [], []
    can_create = frappe.has_permission("Purchase Receipt", "create")
    reader = payment._RecordReader()
    token = payment._record_reader.set(reader)
    try:
        reader.preload(ORDER, [row.name for row in orders])
        reader.preload("Company", {row.company for row in orders})
        receiving = [row for row in (_receiving_order(row, can_create) for row in orders) if row]
    finally:
        payment._record_reader.reset(token)
    eligible = {row["name"]: row for row in receiving if row["eligible"]}
    lines = frappe.get_all(ORDER_ITEM, filters={"parenttype": ORDER, "parent": ["in", sorted(eligible)], "item_code": ["in", sorted(codes)]},
        fields=["name", "parent", "idx", *sorted(LINE_FIELDS)], order_by="parent asc, idx asc", limit_page_length=0) if eligible else []
    candidates = [{
        "order": row.parent, "line": row.name, "idx": row.idx, "item_code": row.item_code, "uom": row.uom,
        "pending": max(_number(row.qty) - _number(row.received_qty), 0.0),
        "supplier": eligible[row.parent].get("supplier"), "supplier_name": eligible[row.parent].get("supplier_name"),
        "transaction_date": eligible[row.parent].get("transaction_date"),
    } for row in lines]
    return [row for row in candidates if row["pending"] > 1e-9], receiving


@frappe.whitelist(methods=["GET"])
def get_shipment_materials(reference: str = "") -> dict:
    """The batch's material list with suggested receipt quantities per open order line."""
    reference = _reference(reference)
    if not can_use_receiving_warehouse():
        frappe.throw(_(SHIPMENT_WAREHOUSE_PERMISSION), frappe.PermissionError)
    if not frappe.db.exists("DocType", BATCH) or not frappe.db.exists("DocType", ITEM):
        return {"state": "unavailable"}
    access = _access()
    if not access:
        return {"state": "restricted"}
    batch = _batch(reference, access)
    if batch is False:
        return {"state": "not_found"}
    rows = _read(access)(ITEM, filters={"batch": batch.name, "version": batch.current_version, "is_excluded": 0},
        fields=sorted(ITEM_FIELDS), order_by="row_no asc, idx asc", limit_page_length=LINE_LIMIT + 1)
    lines = material_lines(rows[:LINE_LIMIT])
    candidates, orders = _candidates({line["material_code"] for line in lines})
    allocated = allocate(lines, candidates)
    quantities = {}
    for line in allocated:
        for row in line["allocations"]:
            quantities[row["line"]] = quantities.get(row["line"], 0.0) + row["qty"]
    used = {row["order"] for line in allocated for row in line["allocations"]}
    return {
        "state": "ok", "access": access, "batch": dict(batch), "lines": allocated, "truncated": len(rows) > LINE_LIMIT,
        "orders": [row for row in orders if row["name"] in used], "quantities": quantities,
    }
