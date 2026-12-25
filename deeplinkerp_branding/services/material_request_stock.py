"""Pick locations, allocate unassigned stock and record physical counts on open ERP requests."""

from math import isfinite

import frappe
from frappe.utils import escape_html, flt, now_datetime

from . import material_request_workspace as requests
from .approval_flows import FIELD as APPROVERS
from .inventory_detail_service import _require_company_permission, _validate_item
from .inventory_location_edit import _transfer_balance, stock_entry_warehouses
from .inventory_quick_lookup import _location_display, legacy_issue_warehouses

RECONCILIATION = "Stock Reconciliation"
FIELDS = {"name", "warehouse_name", "company", "parent_warehouse", "is_group", "disabled"}


def locations(companies: set, names: set | None = None) -> dict:
    """Only active physical slots visible for stock entries, indexed by full warehouse name."""
    companies = sorted(filter(None, companies))
    if not companies or names == set() or not FIELDS <= requests._fields("Warehouse"):
        return {}
    filters = {"company": ["in", companies], "is_group": 0, "disabled": 0}
    if names is not None:
        filters["name"] = ["in", sorted(names)]
    rows = frappe.get_list("Warehouse", filters=filters, fields=sorted(FIELDS),
                           reference_doctype="Stock Entry", limit_page_length=0)
    allowed = stock_entry_warehouses(row.name for row in rows)
    rows = [row for row in rows if row.name in allowed and row.parent_warehouse
            and not row.name.startswith("Saldo ") and row.name not in legacy_issue_warehouses(row.company)]
    if not rows:
        return {}
    parents = frappe.get_list("Warehouse", filters={"name": ["in", list({r.parent_warehouse for r in rows})],
        "disabled": 0, "is_group": 1}, fields=["name", "company", "warehouse_name"], limit_page_length=0)
    parents = {p.name: p for p in parents}
    result = {}
    for row in rows:
        parent = parents.get(row.parent_warehouse)
        if parent and parent.company == row.company:
            row.bin = _location_display(row, parent, parents).get("warehouse_location")
            if row.bin:
                result[row.name] = row
    return result


def _label(zh, es):
    return es if (frappe.local.lang or "").startswith("es") else zh


def _context(request: str, line_id: str, *, lock=False):
    doc = frappe.get_doc(requests.MR, request, for_update=lock)
    doc.check_permission("read")
    if (doc.company not in ("YW MOLDES", "YUEWEI MX") or doc.docstatus != 1
            or doc.status in ("Stopped", "Cancelled") or doc.material_request_type not in requests.ISSUE_TYPES):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
    _require_company_permission(doc.company)
    for dt in ("Bin", "Warehouse", "Item"):
        frappe.has_permission(dt, "read", throw=True)
    if not {"warehouse", "actual_qty", "item_code"} <= requests._fields("Bin") or "stock_uom" not in requests._fields("Item"):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
    data = requests.get_workspace([request]).get(request, {})
    line = next((l for l in data.get("lines", []) if l.name == line_id and l.get("item_code")), None)
    if not line or not line.get("pending") or line.pick_state == "restricted":
        frappe.throw(_label("该行不可操作，请刷新需求单。", "Esta partida no está disponible. Actualiza la solicitud."))
    item = _validate_item(line.item_code)
    slots = locations({doc.company})
    if not slots:
        frappe.throw(_label("没有可用的实际库位。", "No hay ubicaciones físicas disponibles."))
    rows = frappe.get_list("Bin", filters={"item_code": item.name, "warehouse": ["in", list(slots)]},
                           fields=["warehouse", "actual_qty"], reference_doctype="Stock Entry", limit_page_length=0)
    balances = {b.warehouse: flt(b.actual_qty) for b in rows}
    for w in slots.values():
        w.qty = balances.get(w.name, 0)
    simple = not (item.has_batch_no or item.has_serial_no)
    can_pick = (doc.material_request_type != "Material Transfer for Manufacture"
                and "custom_verified_pick_warehouse" in requests._fields(requests.ITEM, requests.MR)
                and doc.has_permission("write") and doc.has_permission("submit")
                and frappe.has_permission("Stock Entry", "create"))
    access = dict(pick=bool(can_pick),
                  move=bool(simple and can_pick and line.get("unassigned") and flt(line.get("stock")) > 0
                            and frappe.has_permission("Stock Entry", "submit")),
                  count=bool(simple and frappe.has_permission(RECONCILIATION, "create")),
                  submit=bool(frappe.has_permission(RECONCILIATION, "submit")))
    return doc, line, item, slots, access


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def review(request: str, line_id: str) -> dict:
    """Reload balances under the request's company, not the operator's default company."""
    doc, line, item, slots, access = _context(request, line_id)
    choices = sorted(slots.values(), key=lambda w: (w.qty <= 0, w.parent_warehouse != line.get("display_warehouse"),
                                                    -w.qty, w.bin, w.name))
    return dict(company=doc.company, ref=doc.get("custom_picking_request_no") or doc.name, item=item.name,
                title=line.get("item_name"), unit=item.stock_uom, pending=line.pending, uom=line.uom,
                source=line.location or "", stock=line.get("stock"), warehouse=line.get("display_warehouse"),
                unassigned=bool(line.get("unassigned")), access=access, modified=str(doc.modified),
                slots=[dict(name=w.name, bin=w.bin, warehouse=w.parent_warehouse, qty=w.qty) for w in choices])


def _quantity(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float("nan")
    if not isfinite(number) or number < 0:
        frappe.throw(_label("请输入非负的实盘数量。", "Ingresa una cantidad física válida, igual o mayor a cero."))
    return number


def _stale():
    frappe.throw(_label("库存或领料行已变化，请重新打开核对。",
                        "Cambió la existencia o la partida. Vuelve a abrir la revisión."))


@frappe.whitelist(methods=["POST"])
def apply_review(request: str, line_id: str, action: str, target: str, modified: str, expected: str,
                 source: str = "", original: str = "", counted: str = "", reason: str = "") -> dict:
    """Record one explicit choice. Never issue material or derive a count from pending demand."""
    from frappe.utils import get_link_to_form

    doc, line, item, slots, access = _context(request, line_id, lock=True)
    if action not in ("pick", "move", "count") or not access[action] or target not in slots:
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
    if modified != str(doc.modified) or source != (line.location or ""):
        _stale()
    dest = slots[target]
    expected = _quantity(expected)
    if dest.qty != expected:
        _stale()
    if action != "pick" and (not reason.strip() or len(reason) > 240):
        frappe.throw(_label("请填写原因（最多 240 字）。", "Escribe el motivo (máximo 240 caracteres)."))
    note = f'{escape_html(item.name)} · #{line.idx} · {escape_html(target)}'
    result = {}
    set_pick = action in ("pick", "move")
    if action == "move":
        if dest.parent_warehouse != line.display_warehouse or _quantity(original) != line.stock:
            _stale()
        _check_balance(item.name, target, expected)
        name = _transfer_balance(item.name, source, target, line.stock, doc.company)
        voucher = frappe.get_doc("Stock Entry", name)
        note += f" · {escape_html(source)} → {line.stock} {escape_html(item.stock_uom)}"
    elif action == "count":
        if line.get("unassigned") and flt(line.get("stock")) > 0:
            frappe.throw(_label("请先分配未分配库存，再核对实盘数。", "Asigna primero el saldo sin ubicación."))
        qty = _quantity(counted)
        if qty == expected:
            frappe.throw(_label("实盘数与账面一致，无需调账。", "El conteo coincide. No se necesita ajuste."))
        voucher = _count(doc.company, item, target, qty, expected, access["submit"])
        set_pick = bool(voucher.docstatus and access["pick"] and qty > 0)
        note += f" · {expected} → {qty} {escape_html(item.stock_uom)}"
    elif not dest.qty > 0 or source == target:
        _stale()

    if action != "pick":
        note += " · " + escape_html(reason.strip())
        voucher.add_comment("Comment", get_link_to_form(doc.doctype, doc.name) + " · " + note)
        note += " · " + get_link_to_form(voucher.doctype, voucher.name)
        result = dict(doctype=voucher.doctype, name=voucher.name, draft=not voucher.docstatus)
        if action == "count":
            result["needs_rate"] = bool(voucher.flags.needs_rate)
    if set_pick and target != source:
        row = next(r for r in doc.items if r.name == line_id)
        row.custom_verified_pick_warehouse = target
        doc.save()
        result["picked"] = True
    doc.add_comment("Comment", note)
    return result


def _check_balance(code, target, expected):
    balance = frappe.db.get_value("Bin", {"warehouse": target, "item_code": code},
                                  ["actual_qty", "valuation_rate"], as_dict=True, for_update=True)
    if flt(balance.actual_qty if balance else 0) != expected:
        _stale()
    return flt(balance.valuation_rate) if balance else 0


def _count(company, item, target, qty, expected, submit):
    from .purchase_repost_boundary import document_boundary

    posting = now_datetime()
    rec = frappe.new_doc(RECONCILIATION)
    rec.update(dict(purpose=RECONCILIATION, company=company, posting_date=posting.date(),
                    posting_time=posting.time(), set_posting_time=1,
                    expense_account=frappe.get_cached_value("Company", company, "stock_adjustment_account"),
                    cost_center=frappe.get_cached_value("Company", company, "cost_center")))
    row = rec.append("items", dict(warehouse=target, item_code=item.name, item_name=item.item_name,
                                  stock_uom=item.stock_uom, qty=qty))
    with document_boundary(frappe.get_doc({**rec.as_dict(), "docstatus": 1}), creating=True):
        rate = _check_balance(item.name, target, expected)
        row.valuation_rate = rate or None
        row.allow_zero_valuation_rate = int(not rate and not frappe.get_cached_value(
            "Company", company, "enable_perpetual_inventory"))
        rec.insert()
        if flt(row.current_qty) != expected or flt(row.qty) != qty:
            _stale()
        rec.flags.needs_rate = bool(qty and not row.valuation_rate and not row.allow_zero_valuation_rate)
        if submit and not rec.get(APPROVERS) and not rec.flags.needs_rate:
            rec.submit()
    return rec
