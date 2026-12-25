"""Read-only warehouse views over native Stock Entry documents and their actual lines."""

from collections import Counter, defaultdict
from datetime import date

import frappe
from frappe.model import get_permitted_fields
from frappe.permissions import get_role_permissions, get_user_permissions
from frappe.utils import cint

from custom_filters.warehouse_query import stock_entry_location_labels

ENTRY = "Stock Entry"
DETAIL = "Stock Entry Detail"
HEADER = {"name", "docstatus", "company", "posting_date", "posting_time", "purpose", "stock_entry_type",
          "custom_stock_entry_no", "custom_mes_receipt", "custom_sales_order", "custom_material_request_no",
          "custom_issue_order_number", "work_order", "custom_crm_delivery_note", "outgoing_stock_entry", "owner",
          "subcontracting_order", "purchase_receipt_no", "delivery_note_no", "sales_invoice_no"}
LINE = {"parent", "idx", "item_code", "item_name", "s_warehouse", "t_warehouse", "qty", "uom", "material_request"}
PURPOSES = {"in": "Material Receipt", "out": "Material Issue", "move": "Material Transfer"}


def _readable(dt, fields, parent=None):
    meta = frappe.get_meta(dt)
    allowed = set(get_permitted_fields(dt, parenttype=parent, permission_type="read"))
    return sorted((fields & allowed) - {df.fieldname for df in meta.get_masked_fields()})


def _needs_doc_check(dt):
    if frappe.session.user == "Administrator":
        return False
    hooks = frappe.get_hooks("has_permission")
    return (bool(hooks.get(dt) or hooks.get("*") or get_user_permissions(frappe.session.user))
            or not get_role_permissions(frappe.get_meta(dt), is_owner=False).get("read"))


def _allowed_rows(dt, rows):
    # Native get_list applies parent permissions. get_doc also checks child link restrictions,
    # controller hooks and shares. Only skip hydration for an unrestricted role or Administrator.
    return [r for r in rows if frappe.get_doc(dt, r.name).has_permission("read")] if _needs_doc_check(dt) else rows


def _headers(filters, start=0, size=0, *, notes=False):
    fields = _readable(ENTRY, HEADER | {"remarks"} if notes else HEADER)
    if any(f[0] not in fields for f in filters):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
    order = ", ".join(f"{field} desc" for field in ("posting_date", "posting_time", "name") if field in fields)
    return _allowed_rows(ENTRY, frappe.get_list(ENTRY, fields=fields, filters=filters, order_by=order,
                                                start=start, limit_page_length=size))


def _masters(dt, names, fields):
    if not names or not frappe.has_permission(dt, "read"):
        return {}
    names = sorted(set(filter(None, names)))
    fields = _readable(dt, {"name", *fields})
    result = {}
    for i in range(0, len(names), 500):
        rows = frappe.get_list(dt, filters={"name": ["in", names[i:i + 500]]}, fields=fields,
                               reference_doctype=ENTRY, limit_page_length=0)
        result.update((r.name, r) for r in _allowed_rows(dt, rows))
    return result


def _location_map(names):
    leaves = _masters("Warehouse", names, {"warehouse_name", "parent_warehouse"})
    parents = _masters("Warehouse", [r.parent_warehouse for r in leaves.values()], {"warehouse_name", "parent_warehouse"})
    return {name: stock_entry_location_labels(r, parents.get(r.parent_warehouse)) for name, r in leaves.items()}


def _table_readable():
    meta = frappe.get_meta(ENTRY)
    table = meta.get_field("items")
    return table and (meta.has_permlevel_access_to("items", table, "read") or
                      (not table.permlevel and frappe.share.get_shared(ENTRY, rights=["read"], limit=1)))


def _lines(headers):
    by_parent = defaultdict(list)
    if not headers or not _table_readable():
        return by_parent
    fields = _readable(DETAIL, LINE, ENTRY)
    if not {"parent", "idx"}.issubset(fields):
        return by_parent
    rows = frappe.get_list(DETAIL, parent_doctype=ENTRY, fields=fields, filters={
        "parenttype": ENTRY, "parentfield": "items", "parent": ["in", [h.name for h in headers]],
    }, order_by="parent, idx", limit_page_length=0)
    items = _masters("Item", [r.item_code for r in rows], {"custom_specifications"})
    labels = _location_map([v for r in rows for v in (r.s_warehouse, r.t_warehouse) if v])
    for r in rows:
        r.spec = (items.get(r.item_code) or {}).get("custom_specifications")
        for direction, raw in (("source", r.s_warehouse), ("target", r.t_warehouse)):
            loc = labels.get(raw) or {}
            r[direction] = loc.get("warehouse")
            r[direction + "_bin"] = loc.get("location") or (raw if not loc else None)
        by_parent[r.parent].append(r)
    return by_parent


def _mes(h):
    return bool(h.custom_mes_receipt or (h.custom_stock_entry_no and
                h.stock_entry_type in ("Finished Goods Receipt", "Semi Finished Goods Receipt")))


def _origin(h, lines):
    if _mes(h):
        return "mes"
    if h.custom_material_request_no or any(r.material_request for r in lines):
        return "request"
    sources = ("work_order", "custom_crm_delivery_note", "outgoing_stock_entry", "custom_sales_order",
               "subcontracting_order", "purchase_receipt_no", "delivery_note_no", "sales_invoice_no")
    if any(h.get(field) for field in sources):
        return "other"
    if any(field not in h and frappe.get_meta(ENTRY).has_field(field) for field in
           (*sources, "custom_mes_receipt", "custom_material_request_no")):
        return "other"
    return "direct"


def _refs(headers, lines):
    refs = {h.name: list(dict.fromkeys(x for x in [h.custom_material_request_no,
        *(r.material_request for r in lines[h.name])] if x)) for h in headers}
    dt = "Material Request"
    requests = _masters(dt, [x for ids in refs.values() for x in ids], {"custom_odt", "company"})
    external = defaultdict(list)
    numbers = {h.custom_material_request_no for h in headers if h.custom_material_request_no and h.company}
    fields = _readable(dt, {"custom_material_request_no", "company", "custom_odt", "name"})
    if numbers and frappe.has_permission(dt, "read") and len(fields) == 4:
        rows = frappe.get_list(dt, filters={"company": ["in", list({h.company for h in headers if h.company})],
            "custom_material_request_no": ["in", sorted(numbers)]}, fields=fields, limit_page_length=0)
        for req in _allowed_rows(dt, rows):
            external[req.company, req.custom_material_request_no].append(req)
    for h in headers:
        h.requests = refs[h.name]
        candidates = {r.name: r for r in external[h.company, h.custom_material_request_no]}
        linked = requests.get(h.custom_material_request_no)
        if linked and h.company and linked.company == h.company:
            candidates[linked.name] = linked
        h.header_odt = next(iter(candidates.values())).custom_odt if len(candidates) == 1 else None
        for r in lines[h.name]:
            r.odt = (requests.get(r.material_request) or {}).get("custom_odt")
        h.odts = list(dict.fromkeys(x for x in [h.header_odt, *(r.odt for r in lines[h.name])] if x))


def _contains(query, values):
    return any(query in str(v).casefold() for v in values if v)


def _matching(h, lines, query, warehouses):
    # Notes are document-wide, but a linked ODT must still match its own row.
    notes = None if query and _contains(query, h.odts or []) else h.remarks
    whole = not query or _contains(query, [h.name, h.custom_sales_order, h.custom_stock_entry_no,
        h.custom_issue_order_number, h.work_order, h.custom_material_request_no, h.header_odt, notes])
    result = [r for r in lines if (warehouses is None or r.s_warehouse in warehouses or r.t_warehouse in warehouses)
              and (whole or _contains(query, [r.item_code, r.item_name, r.spec, r.source, r.target,
                  r.source_bin, r.target_bin, r.s_warehouse, r.t_warehouse, r.material_request, r.odt]))]
    return result, bool(result) or (not lines and whole and warehouses is None)


def _warehouse_scope(warehouse):
    if not warehouse:
        return None
    node = _masters("Warehouse", [warehouse], {"lft", "rgt", "is_group"}).get(warehouse)
    if not node:
        return set()
    if not node.is_group or not node.lft or not node.rgt:
        return {node.name}
    return set(frappe.get_list("Warehouse", filters={"lft": [">=", node.lft], "rgt": ["<=", node.rgt]},
               pluck="name", reference_doctype=ENTRY, limit_page_length=0))


def _filters(kind, start_date, end_date, company):
    filters = []
    try:
        dates = [date.fromisoformat(str(v)) if v else None for v in (start_date, end_date)]
    except ValueError:
        frappe.throw(frappe._("Invalid date"))
    if all(dates) and dates[0] > dates[1]:
        frappe.throw(frappe._("Invalid date range"))
    for value, op in zip(dates, (">=", "<=")):
        if value:
            filters.append(["posting_date", op, value])
    if kind:
        filters.append(["purpose", "not in", list(PURPOSES.values())] if kind == "other"
                       else ["purpose", "=", PURPOSES[kind]])
    if company:
        filters.append(["company", "=", company])
    return filters


def _card(h, lines):
    return {"name": h.name, "docstatus": h.docstatus, "posting_date": h.posting_date, "posting_time": h.posting_time,
            "type": h.stock_entry_type or h.purpose, "purpose": h.purpose, "company": h.company, "rows": lines}


def _line_page(headers, status, start, size):
    """Count in the database; only fetch and enrich the lines of the visible documents."""
    counts, window, total = Counter(), [], 0
    if _table_readable():
        for i in range(0, len(headers), 500):
            batch = headers[i:i + 500]
            lengths = dict(frappe.get_list(DETAIL, parent_doctype=ENTRY, fields=["parent", {"COUNT":"name", "as":"n"}],
                filters={"parenttype":ENTRY, "parentfield":"items", "parent":["in", [h.name for h in batch]]},
                group_by="parent", order_by="parent", as_list=True, limit_page_length=0))
            for h in batch:
                n = lengths.get(h.name, 0)
                if not n:
                    continue
                counts[str(h.docstatus)] += n
                if status and str(h.docstatus) != status:
                    continue
                if total < start + size and total + n > start:
                    window.append((h, max(0, start-total), start+size-total))
                total += n
    rows = _lines([h for h, _, _ in window])
    return {"records": [_card(h, [r]) for h, lo, hi in window for r in rows[h.name][lo:hi]],
            "counts": counts, "total": total}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_page(mode="docs", status="", kind="", search="", warehouse="", origin="", start_date="", end_date="",
             company="", start=0, page_length=25):
    frappe.has_permission(ENTRY, "read", throw=True)
    status = "" if status is None else str(status)
    if (mode not in ("docs", "lines") or status not in ("", "0", "1", "2") or kind not in ("", *PURPOSES, "other")
            or origin not in ("", "direct", "request", "mes", "other") or not 1 <= cint(page_length) <= 100
            or cint(start) < 0 or any(not isinstance(v, str) or len(v) > 160 for v in (search, warehouse, company))):
        frappe.throw(frappe._("Invalid request"))
    pos, size = cint(start), cint(page_length)
    filters = _filters(kind, start_date, end_date, company)
    query = search.strip().casefold()
    counts, records, total = Counter(), [], 0
    if mode == "docs" and not (query or warehouse or origin):
        if not _needs_doc_check(ENTRY) and all(f[0] in _readable(ENTRY, HEADER) for f in filters):
            counts.update({str(r.docstatus): r.n for r in frappe.get_list(ENTRY, fields=["docstatus",
                {"COUNT": "name", "as": "n"}], filters=filters, group_by="docstatus", order_by="docstatus", limit_page_length=0)})
            page = _headers(filters + ([["docstatus", "=", cint(status)]] if status else []), pos, size)
            lines = _lines(page)
            return {"records": [_card(h, lines[h.name]) for h in page], "counts": counts,
                    "total": counts[status] if status else sum(counts.values())}
        headers = _headers(filters)
        counts.update(str(h.docstatus) for h in headers)
        selected = [h for h in headers if not status or str(h.docstatus) == status]
        page = selected[pos:pos + size]
        lines = _lines(page)
        return {"records": [_card(h, lines[h.name]) for h in page], "counts": counts, "total": len(selected)}
    # Filter the same child row for search and warehouse. Parent IDs always come from
    # the user's native Stock Entry query; never let a child query determine access.
    headers = _headers(filters, notes=bool(query))
    if mode == "lines" and not (query or warehouse or origin):
        return _line_page(headers, status, pos, size)
    warehouses = _warehouse_scope(warehouse)
    for offset in range(0, len(headers), 400):
        batch = headers[offset:offset + 400]
        by_parent = _lines(batch)
        if query:
            _refs(batch, by_parent)
        for h in batch:
            rows = by_parent[h.name]
            if origin and origin != _origin(h, rows):
                continue
            matches, included = _matching(h, rows, query, warehouses)
            if not included or (mode == "lines" and not matches):
                continue
            length = 1 if mode == "docs" else len(matches)
            counts[str(h.docstatus)] += length
            if status and status != str(h.docstatus):
                continue
            if total < pos + size and total + length > pos:
                if mode == "docs":
                    records.append(_card(h, rows))
                else:
                    records.extend(_card(h, [r]) for r in matches[max(0, pos-total):pos+size-total])
            total += length
    return {"records": records, "counts": counts, "total": total}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_detail(name: str):
    frappe.has_permission(ENTRY, "read", throw=True)
    headers = _headers([["name", "=", name]], notes=True)
    if not headers:
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
    h = headers[0]
    frappe.get_doc(ENTRY, name).check_permission("read")
    lines = _lines(headers)
    _refs(headers, lines)
    return {**_card(h, lines[name]), "recorded_by": h.owner, "remarks": h.remarks,
        "references": {"orders": h.odts, "requests": h.requests,
        "issue_order": h.custom_issue_order_number, "sales": h.custom_sales_order, "work": h.work_order,
        "mes": h.custom_stock_entry_no if _mes(h) else None, "mes_receipt": _mes(h)}}
