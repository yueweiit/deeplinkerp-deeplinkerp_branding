"""Permission-scoped warehouse rows and their confirmed MES production order."""

from collections import defaultdict

import frappe
from frappe.model import get_permitted_fields
from frappe.utils import cint, flt

from .inventory_mes_client import MesCatalogUnavailable, read_projection

MR = "Material Request"
ITEM = "Material Request Item"
USE = "MES Material Request Item Detail"
ISSUE_TYPES = {"Material Issue", "Material Transfer for Manufacture", "Injection Molding Issuance"}
IDENTITY = {"company", "custom_material_request_no", "custom_odt"}
HEADERS = IDENTITY | {"material_request_type", "status", "docstatus", "schedule_date",
                     "transaction_date", "custom_mes_issue_category", "custom_picking_request_no", "set_warehouse", "set_from_warehouse"}
LINE_FIELDS = {"item_code", "item_name", "qty", "uom", "stock_uom", "ordered_qty",
               "conversion_factor", "warehouse", "from_warehouse", "custom_verified_pick_warehouse"}
USE_FIELDS = {"material_request_item", "material_request_item_idx", "model", "color",
              "article_code", "order_qty", "issue_qty", "uom", "batch_no", "item_code"}
LIST_LINE_FIELDS = ("name", "idx", "item_code", "item_name", "spec", "qty", "issued", "pending", "uom",
                    "summary_uom", "location", "bin_label", "pick_state", "stages")
PICK_HINTS = {
    "unlocated": "确认发料库位", "short": "库位库存不足", "unit_review": "核对单位换算",
    "restricted": "联系库位负责人", "no_balance": "未查到库位库存", "unverified": "核实可发数量",
    "sufficient": "库存够发", "done": "已发完",
}


@frappe.whitelist()
@frappe.read_only()
def get_list_page(doctype, fields, filters=None, or_filters=None, order_by=None, group_by=None,
                  start=0, page_length=100, with_comment_count=0):
    """Return native list rows and their picking summaries in one response."""
    from frappe.desk.reportview import compress, execute, validate_args

    if doctype != MR or not 1 <= cint(page_length) <= 2500 or cint(start) < 0:
        frappe.throw(frappe._("Invalid request"))
    query = validate_args(frappe._dict(doctype=MR, fields=fields, filters=filters, or_filters=or_filters,
                                       order_by=order_by, group_by=group_by))
    rows = execute(**query, start=cint(start), page_length=cint(page_length), with_comment_count=cint(with_comment_count))
    if not rows:
        return []
    page = compress(rows, args=query)
    contexts = {}
    for offset in range(0, len(rows), 100):
        contexts.update(get_workspace([row.name for row in rows[offset:offset + 100] if row.get("name")]))
    for context in contexts.values():
        context["lines"] = [[line.get(key) for key in LIST_LINE_FIELDS] for line in context["lines"]]
    page["picking"] = {"keys": LIST_LINE_FIELDS, "requests": contexts, "labels": PICK_HINTS}
    return page


@frappe.whitelist()
def get_workspace(names: list[str] | str, detail: bool = False):
    names = frappe.parse_json(names) if isinstance(names, str) else names
    if (not isinstance(names, list) or len(names) > 100 or (detail and len(names) != 1)
            or any(not isinstance(name, str) or not name or len(name) > 140 for name in names)):
        frappe.throw(frappe._("Invalid request"))
    if detail:
        document = frappe.get_doc(MR, names[0])
        document.check_permission("read")
    headers = _headers(names)
    docs = {h.name: {"lines": [], "source": None} for h in headers}
    if not headers:
        return docs
    if detail:
        docs[names[0]]["pick_labels"] = PICK_HINTS
        docs[names[0]]["stock_company"] = headers[0].get("company")
        docs[names[0]]["siblings"] = _siblings(headers[0])
    permitted = _fields(MR)
    if IDENTITY <= permitted:
        read_plan = (detail and {"custom_item_details","items"} <= permitted and frappe.db.exists("DocType",USE)
                     and (USE_FIELDS | {"remarks"}) <= _fields(USE, MR))
        matches, unavailable = _sources(headers, picking_plan=True) if read_plan else _sources(headers)
        for h in headers:
            source = _match(h, matches.get(h.custom_material_request_no, []))
            if source is not None:
                source = dict(source)
                plan = source.pop("plan", None)
                if read_plan and _is_request_plan(plan,h.custom_material_request_no):
                    docs[h.name]["plan"] = plan
            docs[h.name]["source"] = source
            docs[h.name]["unavailable"] = bool(unavailable and h.custom_material_request_no)
        historical = [h.name for h in headers if h.custom_odt and not docs[h.name]["source"]]
        if historical and _can_read_articles(permitted):
            products, _ = _allocation_products(historical)
            for name, product in products.items():
                docs[name]["source"] = product
    for header in headers:
        docs[header.name]["request_kind"] = _request_kind(header, docs[header.name]["source"])
    if "items" not in permitted:
        return docs
    lines = _children(ITEM, "items", LINE_FIELDS, list(docs))
    by_name = {h.name: h for h in headers}
    issued = None
    issue_lines = [line.name for line in lines if by_name[line.parent].get("material_request_type") in ISSUE_TYPES]
    if issue_lines and "mes_integration" in frappe.get_installed_apps() and "ordered_qty" in lines[0] and "conversion_factor" in lines[0]:
        from mes_integration.mes_integration.material_request import get_realtime_issued_stock_qty_by_mr_item

        issued = get_realtime_issued_stock_qty_by_mr_item(issue_lines)
    for line in lines:
        header = by_name[line.parent]
        issue = header.get("material_request_type") in ISSUE_TYPES
        if issue and "qty" in line and "ordered_qty" in line and flt(line.get("conversion_factor")) > 0:
            stock_issued = issued.get(line.name, 0) if issued is not None else line.ordered_qty
            line["issued"] = flt(stock_issued) / line.conversion_factor
            if header.docstatus == 1 and header.get("status") not in ("Stopped", "Cancelled"):
                line["pending"] = max(0, flt(line.qty) - line.issued)
        line["location"] = _issue_location(header, line) if issue else None
        line.pop("custom_verified_pick_warehouse", None)
        docs[line.parent]["lines"].append(line)
    _picking_status([line for line in lines if by_name[line.parent].get("material_request_type") in ISSUE_TYPES], by_name)
    _other_stock_locations(lines, by_name, detail)
    if lines:
        spec_lines = [l for l in lines if detail or docs[l.parent]["request_kind"] == "consumable"]
        codes = {line.item_code for line in spec_lines if line.get("item_code")}
        if codes and frappe.has_permission("Item", "read") and "custom_specifications" in _fields("Item"):
            specs = dict(frappe.get_list("Item", filters={"name": ["in", sorted(codes)]},
                fields=["name", "custom_specifications"], as_list=True, limit_page_length=0))
            for line in spec_lines:
                line["spec"] = specs.get(line.get("item_code"))
    production = [name for name, data in docs.items() if (data["source"] or {}).get("kind") == "production"]
    use_parents = list(docs) if detail else production
    if use_parents and "custom_item_details" in permitted and frappe.db.exists("DocType", USE):
        fields = USE_FIELDS if detail else {"material_request_item", "material_request_item_idx"}
        _uses(lines, _children(USE, "custom_item_details", fields | {"remarks"}, use_parents), docs, detail)
    if detail and docs[names[0]].get("plan"):
        _attach_plan_basis(docs[names[0]])
    return docs


def _siblings(header):
    if not header.get("company") or not header.get("custom_odt"):
        return []
    fields = ["name", *sorted(_fields(MR) & {"custom_picking_request_no", "custom_material_request_no"})]
    return frappe.get_list(MR, filters={"company": header.company, "custom_odt": header.custom_odt},
        fields=fields, order_by="creation, name", limit_page_length=0)


def _issue_view(header):
    if header.get("docstatus") != 1 or header.get("material_request_type") not in ISSUE_TYPES or header.get("status") in ("Stopped", "Cancelled"):
        return None
    if header.get("per_ordered") is None:
        return None
    return "mes_issued" if flt(header.get("per_ordered")) >= 100 else "mes_pending"


def _needs_check(line):
    return flt(line.get("pending")) > 0 and (line.get("unassigned") or line.get("pick_state") not in ("sufficient", "done"))


def _issue_progress(doc, lines):
    if _issue_view(doc) is None:
        return None
    if not lines or any(line.get("pending") is None for line in lines):
        return "issued" if _issue_view(doc) == "mes_issued" else "partial" if flt(doc.get("per_ordered")) else "pending"
    if not any(flt(line.get("pending")) > 0 for line in lines):
        return "issued"
    return "partial" if any(flt(line.get("issued")) > 0 for line in lines) else "pending"


def _issue_documents(headers, with_batches):
    """Use the same permission-checked progress, locations and stock as the picking form."""
    fields = (*LIST_LINE_FIELDS, "display_warehouse", "display_bin", "stock", "balance_unit", "shortfall",
              "unassigned", "alternative")
    batches = defaultdict(set)
    for start in range(0, len(headers), 100):
        part = headers[start:start + 100]
        names = [h.name for h in part]
        contexts = get_workspace(names)
        if with_batches:
            for row in _children(USE, "custom_item_details", {"batch_no"}, names):
                if row.batch_no:
                    batches[row.parent].add(row.batch_no)
        for h in part:
            context = contexts.get(h.name)
            if not context:
                continue
            source = context.get("source") or {}
            lines = [{key: line[key] for key in fields if line.get(key) is not None} for line in context["lines"]]
            yield dict(h, custom_odt=source.get("odt") or h.get("custom_odt"), product=source.get("product"),
                       kind=context.get("request_kind"), source_kind=source.get("kind"), unavailable=context.get("unavailable"),
                       lines=lines, batches=sorted(batches[h.name]), progress=_issue_progress(h, lines))


def _issue_groups(docs, layout, search, hits, warehouse):
    groups = defaultdict(list)
    for doc in docs:
        name, odt = doc["name"], doc.get("custom_odt")
        if layout in ("order", "consumable") and doc["kind"] != layout:
            continue
        if layout == "lines":
            match = hits.get("lines", {}).get(name) or {}
            for line in doc["lines"]:
                if warehouse and line.get("display_warehouse") != warehouse:
                    continue
                if search and match and line.get("name") not in match["ids"] and line.get("idx") not in match["indexes"]:
                    continue
                yield [dict(doc, lines=[line], progress=_issue_progress(doc, [line]))]
        else:
            key = (doc["company"], odt) if layout == "order" and doc.get("company") and odt else (None, name)
            groups[key].append(doc)
    for group in groups.values():
        if warehouse and not any(l.get("display_warehouse") == warehouse for d in group for l in d["lines"]):
            continue
        yield group


def _issue_row(group):
    states = {d["progress"] for d in group}
    progress = next(iter(states)) if len(states) == 1 else ("partial" if states & {"partial", "pending"} else None)
    lines = [line for d in group for line in d["lines"]]
    return dict(name=group[0]["name"], docs=group, progress=progress, review=sum(map(_needs_check, lines)),
                requests=len(group), line_count=len(lines), company=group[0].get("company"),
                warehouses=sorted({l["display_warehouse"] for l in lines if l.get("display_warehouse")}),
                schedule_date=group[0].get("schedule_date"))


@frappe.whitelist()
@frappe.read_only()
def get_issue_page(filters=None, or_filters=None, order_by=None, layout="forms", view="all", start=0,
                   page_length=100, search="", warehouse="", review_only=0, stage="", with_batches=0):
    """Filter before pagination. The counting unit is a request, a company/ODT, or a physical line."""
    from frappe.desk.reportview import validate_args

    start, size = cint(start), cint(page_length)
    if (layout not in ("forms", "order", "consumable", "lines") or view not in ("all", "mes_pending", "mes_issued")
            or stage not in ("", "pending", "partial", "issued") or start < 0 or not 1 <= size <= 2500
            or not isinstance(search, str) or len(search) > 120):
        frappe.throw(frappe._("Invalid request"))
    allowed = _fields(MR)
    fields = sorted(allowed & (HEADERS | {"name", "per_ordered", "owner", "department"}))
    query = validate_args(frappe._dict(doctype=MR, fields=fields, filters=filters or [], or_filters=or_filters or [],
                                      order_by=order_by or "creation desc, name"))
    hits = find_requests(search) if search else {}
    filters = list(query.filters or [])
    if search and layout != "order":
        filters.append([MR, "name", "in", hits["names"] or [""]])
    headers = frappe.get_list(MR, fields=fields, filters=filters, or_filters=query.or_filters,
                              order_by=query.order_by, limit_page_length=0)
    batched = (cint(with_batches) and "custom_item_details" in allowed and frappe.db.exists("DocType", USE)
               and "batch_no" in _fields(USE, MR))
    docs = list(_issue_documents(list({h.name: h for h in headers}.values()), batched))
    warehouses = sorted({l["display_warehouse"] for d in docs for l in d["lines"] if l.get("display_warehouse")})
    rows, counts = [], {"all": 0, "mes_pending": 0, "mes_issued": 0}
    matches = set(hits.get("names", []))
    for group in _issue_groups(docs, layout, search, hits, warehouse):
        if search and not any(d["name"] in matches for d in group):
            continue
        row = _issue_row(group)
        if (cint(review_only) and not row["review"]) or (stage and row["progress"] != stage):
            continue
        bucket = {"pending": "mes_pending", "partial": "mes_pending", "issued": "mes_issued"}.get(row["progress"])
        if view in ("all", bucket) and start <= counts[view] < start + size:
            row["focus"] = next((d["name"] for d in group if d["name"] in matches), None)
            rows.append(row)
        counts["all"] += 1
        if bucket:
            counts[bucket] += 1
    return dict(rows=rows, total_count=counts[view], counts=counts, warehouses=warehouses,
                unavailable=bool(hits.get("unavailable") or any(d["unavailable"] for d in docs)))


@frappe.whitelist()
@frappe.read_only()
def get_order_page(filters=None, or_filters=None, view="all", start=0, page_length=100, order_by=None, match_names=None, with_batches=False):
    from frappe.desk.reportview import validate_args

    if view not in ("all", "mes_pending", "mes_issued") or cint(start) < 0 or not 1 <= cint(page_length) <= 2500:
        frappe.throw(frappe._("Invalid request"))
    hits = frappe.parse_json(match_names) if isinstance(match_names, str) else match_names
    if hits is not None and (not isinstance(hits, list) or any(not isinstance(n, str) for n in hits)):
        frappe.throw(frappe._("Invalid request"))
    hits = set(hits) if hits is not None else None
    allowed = _fields(MR)
    fields = sorted(allowed & (IDENTITY | {"name", "material_request_type", "docstatus", "status", "per_ordered"}))
    query = validate_args(frappe._dict(doctype=MR, fields=fields, filters=filters or [], or_filters=or_filters or [],
                                       order_by=order_by or "creation desc, name"))
    headers = frappe.get_list(MR, fields=fields, filters=query.filters, or_filters=query.or_filters,
                              order_by=query.order_by, limit_page_length=0)
    # Paginate ODTs, not documents. Never combine missing or hidden identities.
    groups = defaultdict(dict)
    unmatched = [h for h in headers if not h.get("custom_odt") and IDENTITY <= allowed and h.get("custom_material_request_no")]
    verified = {}
    for i in range(0, len(unmatched), 100):
        part = unmatched[i:i + 100]
        sources, _ = _sources(part)
        for h in part:
            source = _match(h, sources.get(h.custom_material_request_no, []))
            if source and source.get("kind") == "production":
                verified[h.name] = source
    for h in headers:
        if not h.get("custom_odt"):
            if h.name not in verified:
                continue
            h.custom_odt = verified[h.name].get("odt")
        key = (h.company, h.custom_odt) if h.get("company") and h.get("custom_odt") else (None, h.name)
        groups[key][h.name] = h
    counts = {"all": 0, "mes_pending": 0, "mes_issued": 0}
    selected = []
    for docs in groups.values():
        matches = [h for h in docs.values() if hits is None or h.name in hits]
        if not matches:
            continue
        states = {_issue_view(h) for h in docs.values()}
        bucket = "mes_pending" if "mes_pending" in states else "mes_issued" if states == {"mes_issued"} else None
        counts["all"] += 1
        if bucket:
            counts[bucket] += 1
        if view == "all" or view == bucket:
            selected.append(list(docs.values()))
    page = selected[cint(start):cint(start) + cint(page_length)]
    names = [h.name for group in page for h in group]
    contexts = {}
    batches = defaultdict(set)
    read_batches = (cint(with_batches) and "custom_item_details" in allowed and frappe.db.exists("DocType", USE)
                    and "batch_no" in _fields(USE, MR))
    for i in range(0, len(names), 100):
        chunk = names[i:i + 100]
        contexts.update(get_workspace(chunk))
        if read_batches:
            for detail in _children(USE, "custom_item_details", {"batch_no"}, chunk):
                if detail.batch_no:
                    batches[detail.parent].add(detail.batch_no)
    rows = []
    for group in page:
        matches = [h for h in group if hits is None or h.name in hits]
        target = next((h for h in matches if _issue_view(h) == view), matches[0])
        data = [contexts[h.name] for h in group if h.name in contexts]
        lines = [line for entry in data for line in entry["lines"]]
        pending = [line for line in lines if flt(line.get("pending")) > 0]
        products = [entry["source"]["product"] for entry in data if (entry.get("source") or {}).get("product")]
        rows.append(dict(name=target.name, members=[h.name for h in group], odt=target.get("custom_odt"), company=target.get("company"),
            products=products, batches=sorted({b for h in group for b in batches[h.name]}),
            materials=list(dict.fromkeys(l.item_name for l in pending if l.get("item_name"))),
            requests=len(group), unfinished=sum(_issue_view(h) == "mes_pending" for h in group),
            review=sum(map(_needs_check, pending)),
            progress=("partial" if any(flt(l.get("issued")) > 0 for l in lines) else "pending") if pending else
                ("issued" if all(_issue_view(h) == "mes_issued" for h in group) else None)))
    return {"rows": rows, "total_count": counts[view], "counts": counts}


def _request_kind(header, source):
    if source:
        return {"production": "order", "allocation": "order", "general": "consumable"}.get(source.get("kind"))
    if header.get("custom_odt"):
        return "order"
    if header.get("custom_mes_issue_category") in {"consumable", "consumable_replenishment"}:
        return "consumable"
    return None


@frappe.whitelist()
def requests_by_kind(kind: str):
    if kind not in ("order", "consumable"):
        frappe.throw(frappe._("Invalid request"))
    sections = request_kinds()
    return {"names": sections[kind], "unavailable": sections["unavailable"]}


@frappe.whitelist()
def request_kinds():
    allowed = _fields(MR)
    headers = frappe.get_list(MR, fields=["name", *sorted(allowed & (IDENTITY | {"custom_mes_issue_category"}))],
                              order_by="name", limit_page_length=0)
    result = {"order": [], "consumable": []}
    unavailable = False
    for start in range(0, len(headers), 100):
        batch = headers[start:start + 100]
        sources, failed = _sources(batch) if IDENTITY <= allowed else ({}, False)
        unavailable |= failed
        for h in batch:
            source = _match(h, sources.get(h.get("custom_material_request_no"), []))
            kind = _request_kind(h, source)
            if kind:
                result[kind].append(h.name)
    return {**result, "unavailable": unavailable}


@frappe.whitelist()
def get_consumable_usage(name: str):
    document = frappe.get_doc(MR, name)
    document.check_permission("read")
    if not (IDENTITY | {"items"}) <= _fields(MR) or "item_code" not in _fields(ITEM, MR):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
    if not document.get("custom_material_request_no") or not document.company:
        return {"verified": False, "rows": []}
    try:
        data = read_projection("inventory-consumable-usage", {
            "ref": document.custom_material_request_no, "erp": name, "company": document.company,
        })
    except MesCatalogUnavailable:
        data = None
    if data is None:
        frappe.throw(frappe._("MES 生产订单暂时无法读取，请重试"))
    if not data.get("verified") or data.get("material_code") not in {row.item_code for row in document.items}:
        return {"verified": False, "rows": []}
    anchors = {h.name: h for h in _headers(list({c["erp"] for r in data["rows"] for c in r["candidates"]}))}
    can_read_unlinked = frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()
    visible = []
    for row in data["rows"]:
        candidates = row.pop("candidates")
        row["erp"] = next((c["erp"] for c in candidates if (anchor := anchors.get(c["erp"]))
                           and anchor.company == document.company and anchor.custom_material_request_no == c["ref"]
                           and (not anchor.custom_odt or anchor.custom_odt == row.get("odt"))), None)
        if row["erp"] or (not candidates and can_read_unlinked):
            visible.append(row)
    data["rows"] = visible
    return data


@frappe.whitelist()
def get_production_order(name: str):
    frappe.get_doc(MR, name).check_permission("read")
    anchor = _headers([name])
    if not anchor or not IDENTITY <= _fields(MR) or not anchor[0].get("custom_material_request_no"):
        frappe.throw(frappe._("未匹配到 MES 生产订单"))
    anchor = anchor[0]
    try:
        rows = read_projection("inventory-material-requests", {"ref": anchor.custom_material_request_no, "related": 1})
    except MesCatalogUnavailable:
        rows = None
    if rows is None:
        frappe.throw(frappe._("MES 生产订单暂时无法读取，请重试"))
    source = _match(anchor, [r for r in rows if r["ref"] == anchor.custom_material_request_no])
    if not source or source["kind"] != "production":
        frappe.throw(frappe._("未匹配到 MES 生产订单"))
    same = [r for r in rows if r.get("order_id") == source["order_id"] and r.get("company") == anchor.company]
    headers = {h.name: h for h in _headers([r["erp"] for r in same if r.get("erp")])}
    # A timed-out push may have created an ERP request without returning its ID to MES.
    missing = [r["ref"] for r in same if not r.get("erp") and not r.get("conflict")]
    existing = defaultdict(list)
    if missing:
        for doc in frappe.get_all(MR, filters={"company": anchor.company, "custom_material_request_no": ["in", missing]},
                                  fields=["name", "custom_material_request_no"]):
            existing[doc.custom_material_request_no].append(doc.name)
        headers.update({h.name: h for h in _headers([name for group in existing.values() for name in group])})
    linked = []
    for row in same:
        if row.get("conflict"):
            continue
        candidates = existing.get(row["ref"], [])
        if not row.get("erp") and len(candidates) == 1:
            row = dict(row, erp=candidates[0])
        erp = headers.get(row.get("erp"))
        if erp and _match(erp, [row]):
            linked.append(dict(name=erp.name, ref=row["ref"], date=erp.get("schedule_date"), status=erp.get("status"),
                               category=erp.get("custom_mes_issue_category") or erp.get("material_request_type"),
                               stages=row["stages"]))
        elif not row.get("erp") and not candidates and row.get("push_status") == "not_pushed":
            linked.append(dict(name=None, ref=row["ref"], date=None, status=row["mes_status"],
                               category=row["category"], stages=row["stages"]))
    return {"order": source, "requests": linked}


@frappe.whitelist()
def find_requests(text: str):
    text = text.strip()
    if not text or len(text) > 120:
        return {"names": [], "unavailable": False}
    frappe.has_permission(MR, "read", throw=True)
    allowed = _fields(MR)
    pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    columns = {"name", "custom_odt", "custom_material_request_no", "custom_picking_request_no"} & allowed
    names = set(frappe.get_list(MR, or_filters=[[f, "like", pattern] for f in columns], pluck="name", limit_page_length=0))
    matched_lines = defaultdict(lambda: {"ids": set(), "indexes": set()})
    if ("items" in allowed and "item_code" in _fields(ITEM, MR) and frappe.has_permission("Item", "read")
            and "custom_specifications" in _fields("Item")):
        codes = frappe.get_list("Item", filters={"custom_specifications":["like", pattern]}, pluck="name", limit_page_length=0)
        if codes:
            for row in frappe.get_list(ITEM, parent_doctype=MR, filters={"parenttype":MR, "parentfield":"items",
                    "item_code":["in", codes]}, fields=["parent", "name"], limit_page_length=0):
                matched_lines[row.parent]["ids"].add(row.name)
    for dt, field, columns in ((ITEM, "items", {"item_name","item_code","from_warehouse","warehouse"}),
                               (USE, "custom_item_details", {"model","article_code","color"})):
        if field not in allowed or not frappe.db.exists("DocType", dt):
            continue
        readable = _fields(dt, MR) & columns
        if readable:
            pointers = {"name"} if dt == ITEM else {"material_request_item","material_request_item_idx"} & _fields(dt, MR)
            rows = frappe.get_list(dt, parent_doctype=MR, filters={"parenttype": MR, "parentfield": field},
                or_filters=[[f, "like", pattern] for f in readable], fields=["parent", *sorted(pointers)], limit_page_length=0)
            for row in rows:
                match = matched_lines[row.parent]
                line_id = row.get("name") if dt == ITEM else row.get("material_request_item")
                if line_id:
                    match["ids"].add(line_id)
                elif row.get("material_request_item_idx"):
                    match["indexes"].add(row.material_request_item_idx)
    if matched_lines:
        names.update(h.name for h in _headers(list(matched_lines)))
    unavailable = False
    if IDENTITY <= allowed:
        try:
            source_rows = read_projection("inventory-material-requests", {"search": text})
        except MesCatalogUnavailable:
            source_rows = None
        unavailable = source_rows is None
        by_erp = defaultdict(list)
        for row in source_rows or []:
            by_erp[row.get("erp")].append(row)
        for h in _headers([name for name in by_erp if name]):
            if _match(h, by_erp[h.name]):
                names.add(h.name)
        if _can_read_articles(allowed):
            found, failed = _find_allocation_products(text, names)
            names.update(found)
            unavailable |= failed
    return {"names": sorted(names), "unavailable": unavailable,
            "lines": {p: {k: sorted(v) for k,v in match.items()} for p,match in matched_lines.items() if p in names}}


def _issue_location(header, line):
    # The destination on a manufacturing transfer must never appear as its picking location.
    if header.material_request_type == "Material Transfer for Manufacture":
        return line.get("from_warehouse") or header.get("set_from_warehouse")
    if header.material_request_type in ISSUE_TYPES and line.get("custom_verified_pick_warehouse"):
        return line.custom_verified_pick_warehouse
    return line.get("warehouse") or line.get("from_warehouse") or header.get("set_warehouse") or header.get("set_from_warehouse")


def _fields(doctype, parent=None):
    fields = set(get_permitted_fields(doctype, parenttype=parent, permission_type="read"))
    if doctype == MR:
        meta = frappe.get_meta(MR)
        levels = set(meta.get_permlevel_access(permission_type="read"))
        if 0 not in levels and frappe.share.get_shared(MR, rights=["read"], limit=1):
            levels.add(0)
        # Table fields have no database column, so get_permitted_fields omits them.
        fields.update(df.fieldname for df in meta.get_table_fields() if df.permlevel in levels)
    return fields


def _headers(names):
    if not names:
        return []
    return frappe.get_list(MR, filters={"name": ["in", names]}, fields=["name", *sorted(_fields(MR) & HEADERS)],
                           limit_page_length=0)


def _children(doctype, parentfield, fields, parents):
    return frappe.get_list(doctype, parent_doctype=MR, filters={"parent": ["in", parents],
        "parenttype": MR, "parentfield": parentfield}, fields=["name", "parent", "idx", *sorted(fields & _fields(doctype, MR))],
        order_by="parent, idx", limit_page_length=0)


def _is_request_plan(plan, ref):
    return (isinstance(plan, dict) and plan.get("schema") == 1 and ref and plan.get("ref") == ref
            and isinstance(plan.get("allocations", []), list)
            and isinstance(plan.get("groups"), list) and all(isinstance(g, dict)
            and isinstance(g.get("materials"), list) and all(isinstance(m, dict) for m in g["materials"])
            and isinstance(g.get("sources", []), list) and all(isinstance(s, dict) for s in g.get("sources", []))
            for g in plan["groups"]))


def _attach_plan_basis(doc):
    plan = doc["plan"]
    allocations = {a["detail_idx"]: a for a in plan.pop("allocations", []) if isinstance(a, dict) and a.get("detail_idx")}
    group_sources = defaultdict(list)
    for group in plan["groups"]:
        for source in group.get("sources", []):
            for m in group["materials"]:
                group_sources[source.get("operation_task_line_id"), group.get("target_process_name"), m.get("code")].append((group, source, m))
    linked = []
    for line in doc["lines"]:
        for use in line.get("uses", []):
            a = allocations.get(use.idx)
            if not a or a.get("material_request_item_idx") != line.idx or a.get("item_code") != line.get("item_code"):
                continue
            if (any((a.get(k) or "") != (use.get(k) or "") for k in ("article_code", "model", "color"))
                    or any(a.get(k) is None or use.get(k) is None or flt(a[k]) != flt(use[k]) for k in ("issue_qty", "order_qty"))):
                continue
            hits = group_sources[a.get("source_line_id"), a.get("stage"), a["item_code"]]
            if len(hits) == 1:
                group, source, m = hits[0]
                use["basis"] = dict(part=group.get("part"), count=source.get("execution_planned_qty") if
                    group.get("planned_qty") is not None else None, unit=group.get("plan_qty_unit"),
                    ratio=m.get("ratio"), grams=m.get("grams"), loss=m.get("loss"))
                linked.append((use, group, m))
    # A group total is not a per-source quantity. Show it only on a unique source and allocation.
    from collections import Counter
    counts = Counter(id(m) for _, _, m in linked)
    for use, group, m in linked:
        if counts[id(m)] == 1 and len(group["sources"]) == 1:
            use["basis"].update(plan_qty=m.get("qty"), plan_unit=m.get("unit"))


def _sources(headers, *, picking_plan=False):
    refs = sorted({h.custom_material_request_no for h in headers if h.get("custom_material_request_no")})
    by_ref = defaultdict(list)
    if not refs:
        return by_ref, False
    try:
        rows = read_projection("inventory-material-requests", {"ref": refs, **({"picking_plan":1} if picking_plan else {})})
    except MesCatalogUnavailable:
        rows = None
    for row in rows or []:
        by_ref[row["ref"]].append(row)
    return by_ref, rows is None


def _match(header, candidates):
    confirmed = [r for r in candidates if r.get("company") and not r.get("conflict") and r.get("ref") == header.get("custom_material_request_no")
                 and r.get("erp") == header.name and r.get("company") == header.get("company")
                 and (not header.get("custom_odt") or header.custom_odt == r.get("odt"))]
    return confirmed[0] if len(confirmed) == 1 else None


def _can_read_articles(allowed):
    return ("custom_item_details" in allowed and frappe.db.exists("DocType", USE)
            and "article_code" in _fields(USE, MR))


def _allocation_products(names):
    """Identify a product from the finished articles saved on the request, independently of order linkage."""
    if not names:
        return {}, False
    rows = frappe.get_list(USE, parent_doctype=MR, filters={"parent": ["in", names], "parenttype": MR,
        "parentfield": "custom_item_details"}, fields=["parent", "article_code"], group_by="parent, article_code",
        order_by="parent", limit_page_length=0)
    allocations = defaultdict(set)
    for row in rows:
        allocations[row.parent].add(row.article_code)
    articles = sorted({row.article_code for row in rows if row.article_code})
    catalog = defaultdict(set)
    failed = False
    for start in range(0, len(articles), 100):
        try:
            matches = read_projection("inventory-article-products", {"article": articles[start:start + 100]})
        except MesCatalogUnavailable:
            matches = None
        if matches is None:
            failed = True
            break
        for match in matches:
            catalog[match["article"]].add((match["product_code"], *match["product"]))
    products = {}
    for name, codes in allocations.items():
        if not all(catalog.get(code) for code in codes):
            continue
        series = {item for code in codes for item in catalog[code]}
        if len(series) == 1:
            code, zh, es = series.pop()
            products[name] = {"kind": "allocation", "product_code": code, "product": [zh, es]}
    return products, failed


def _find_allocation_products(text, known):
    try:
        articles = read_projection("inventory-article-products", {"search": text})
    except MesCatalogUnavailable:
        articles = None
    if not articles:
        return set(), articles is None
    parents = set()
    for start in range(0, len(articles), 500):
        parents.update(frappe.get_list(USE, parent_doctype=MR, filters={"parenttype": MR,
            "parentfield": "custom_item_details", "article_code": ["in", articles[start:start + 500]]},
            pluck="parent", group_by="parent", order_by="parent", limit_page_length=0))
    candidates = [h for h in _headers(list(parents - known)) if h.custom_odt]
    found = set()
    needle = text.casefold()
    for start in range(0, len(candidates), 100):
        batch = candidates[start:start + 100]
        sources, unavailable = _sources(batch)
        if unavailable:
            return found, True
        missing = [h.name for h in batch if not _match(h, sources[h.custom_material_request_no])]
        # Recheck the entire allocation, including articles outside the search results.
        products, failed = _allocation_products(missing)
        found.update(name for name, p in products.items() if
                     any(needle in value.casefold() for value in (p["product_code"], *p["product"]) if value))
        if failed:
            return found, True
    return found, False


def _uses(lines, rows, docs, detail):
    by_id = {(line.parent, line.name): line for line in lines}
    by_idx = {(line.parent, line.idx): line for line in lines}
    stages = {name: {pair[0]: pair for pair in (doc["source"] or {}).get("stages", [])} for name, doc in docs.items()}
    for row in rows:
        item_id = row.get("material_request_item")
        line = by_id.get((row.parent, item_id)) if item_id else by_idx.get((row.parent, row.get("material_request_item_idx")))
        if line is None or (row.get("item_code") and line.get("item_code") and row.item_code != line.item_code):
            continue
        # The MES push writes the demand snapshot as "<stage> - <material>" on each allocation.
        saved_stage = (row.pop("remarks", None) or "").partition(" - ")[0]
        stage = stages[row.parent].get(saved_stage)
        if stage:
            row["stage"] = stage
            if stage not in line.setdefault("stages", []):
                line["stages"].append(stage)
        if detail:
            line.setdefault("uses", []).append(row)


def _picking_status(lines, headers):
    from .inventory_bom_lookup import EQUIVALENT_MEASURES
    from .inventory_location_edit import stock_entry_warehouses
    from .inventory_quick_lookup import _location_display, legacy_issue_warehouses

    if not lines:
        return
    locations = set()
    for line in lines:
        company = headers[line.parent].get("company")
        location = line.get("location")
        line.pick_state = "unverified"
        if not location or location in legacy_issue_warehouses(company):
            line.pick_state = "unlocated"
            line.location = None
        elif company:
            locations.add(location)
        # These equivalent labels all count single pieces; other units retain their own totals.
        line.summary_uom = "件：pieza" if (line.get("uom") or "").casefold() in EQUIVALENT_MEASURES[0] else line.get("uom")

    scoped = stock_entry_warehouses(locations)
    if not scoped or not frappe.has_permission("Warehouse", "read"):
        for line in lines:
            if line.location:
                line.location = None
                line.pick_state = "restricted"
        return
    warehouse_fields = {"company", "is_group", "disabled", "warehouse_name", "parent_warehouse"}
    if not warehouse_fields <= _fields("Warehouse"):
        for line in lines:
            line.location = None
        return
    visible = frappe.get_list("Warehouse", filters={"name": ["in", sorted(scoped)]},
        fields=["name", *sorted(warehouse_fields)], reference_doctype="Stock Entry", limit_page_length=0)
    by_name = {w.name: w for w in visible}
    parents = {w.parent_warehouse for w in visible if w.parent_warehouse}
    parents = {w.name: w for w in frappe.get_list("Warehouse", filters={"name": ["in", list(parents)]},
        fields=["name", "warehouse_name"], limit_page_length=0)} if parents else {}
    for line in lines:
        if not line.location:
            continue
        warehouse = by_name.get(line.location)
        if not warehouse or warehouse.company != headers[line.parent].get("company"):
            line.location = None
            line.pick_state = "restricted"
        elif warehouse.disabled or warehouse.is_group:
            line.location = None
            line.pick_state = "unlocated"
        else:
            parent = parents.get(warehouse.parent_warehouse)
            line.display_warehouse = warehouse.name
            if parent:
                line.display_bin = _location_display(warehouse, parent, parents).get("warehouse_location")
                if warehouse.name.startswith("Saldo "):
                    line.unassigned = True
                if line.display_bin or line.get("unassigned"):
                    line.display_warehouse = parent.name
                if line.display_bin:
                    line.bin_label = line.display_bin
            line.bin_label = line.get("bin_label") or warehouse.warehouse_name
    _compare_bin_balances([line for line in lines if line.location])


def _compare_bin_balances(lines):
    from .inventory_bom_lookup import GRAMS, KILOGRAMS, _needs_unit_review

    codes = {line.get("item_code") for line in lines if line.get("item_code")}
    if not codes or not all(frappe.has_permission(dt, "read") for dt in ("Item", "Bin")):
        return
    if "stock_uom" not in _fields("Item") or not {"actual_qty", "item_code", "warehouse"} <= _fields("Bin"):
        return
    units = dict(frappe.get_list("Item", filters={"name": ["in", list(codes)]},
        fields=["name", "stock_uom"], as_list=True, limit_page_length=0))
    if not units:
        return
    balances = {(b.warehouse, b.item_code): b.actual_qty for b in frappe.get_list("Bin",
        filters={"warehouse": ["in", list({line.location for line in lines})], "item_code": ["in", list(units)]},
        fields=["warehouse", "item_code", "actual_qty"], reference_doctype="Stock Entry", limit_page_length=0)}
    needed = defaultdict(float)
    comparable = []
    for line in lines:
        key = (line.location, line.get("item_code"))
        if key not in balances:
            if key[1] in units:
                line.pick_state = "no_balance"
            continue
        line.stock = balances[key]
        line.balance_unit = units[key[1]]
        if not (line.get("uom") and line.get("stock_uom") and line.balance_unit) or line.get("conversion_factor") in (None, ""):
            continue
        line.unit_review = _needs_unit_review(line.get("uom"), line.balance_unit)
        factor = flt(line.get("conversion_factor"))
        measure, balance_measure = (line.get("uom") or "").casefold(), (line.balance_unit or "").casefold()
        ratio = 1000 if measure in KILOGRAMS and balance_measure in GRAMS else 0.001 if measure in GRAMS and balance_measure in KILOGRAMS else 1
        if abs(factor - ratio) > 1e-9:
            line.unit_review = True
        if line.unit_review or line.stock_uom != line.balance_unit:
            line.pick_state = "unit_review"
            continue
        if line.get("pending") is not None:
            needed[line.parent, *key] += line.pending * factor
            comparable.append(line)
    available = {}
    for line in comparable:
        key = (line.parent, line.location, line.item_code)
        line.pick_state = "sufficient" if flt(needed[key], 9) <= flt(line.stock, 9) else "short"
        # Attribute a shared bin only once within the request, in original line order.
        balance = available.get(key, max(0, flt(line.stock)))
        factor = flt(line.conversion_factor)
        if factor > 0:
            line.shortfall = max(0, flt(line.pending - balance / factor, 9))
            available[key] = max(0, balance - line.pending * factor)


def _other_stock_locations(lines, headers, detail=False):
    """Other visible physical balances are evidence for a check, never a replacement source."""
    from .material_request_stock import locations

    pending = [line for line in lines if line.get("pending") and line.get("item_code")
               and (line.get("unassigned") or line.get("pick_state") in {"unlocated", "short", "no_balance"})]
    if not pending or not all(frappe.has_permission(dt, "read") for dt in ("Bin", "Warehouse", "Item")):
        return
    if not {"warehouse","item_code","actual_qty"} <= _fields("Bin") or "stock_uom" not in _fields("Item"):
        return
    units = dict(frappe.get_list("Item", filters={"name": ["in", list({l.item_code for l in pending if l.item_code})]},
        fields=["name","stock_uom"], as_list=True, limit_page_length=0))
    if not units:
        return
    bins = frappe.get_list("Bin", filters={"item_code":["in", list(units)], "actual_qty":[">", 0]},
        fields=["warehouse","item_code","actual_qty"], reference_doctype="Stock Entry", limit_page_length=0)
    visible = locations({headers[l.parent].get("company") for l in pending}, {b.warehouse for b in bins})
    by_item = defaultdict(list)
    for b in bins:
        if b.warehouse in visible:
            w = visible[b.warehouse]
            by_item[w.company, b.item_code].append(
                dict(location=b.warehouse, qty=b.actual_qty, uom=units[b.item_code], bin=w.bin, parent=w.parent_warehouse))
    for line in pending:
        options = by_item[headers[line.parent].get("company"), line.item_code]
        others = sorted((b for b in options if b["location"] != line.location),
                        key=lambda b: (b["parent"] != line.get("display_warehouse"), -b["qty"], b["location"]))
        if others:
            line.alternative = others[0]
            if detail:
                line.other_bins = others


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def pick_warehouse_query(doctype, txt, searchfield, start, page_len, filters):
    from custom_filters.warehouse_query import warehouse_query
    from .inventory_quick_lookup import legacy_issue_warehouses

    filters = frappe.parse_json(filters) or {}
    filters["exclude_warehouses"] = list(legacy_issue_warehouses(filters.get("company")))
    filters["stock_first"] = 1
    return warehouse_query(doctype, txt, searchfield, start, page_len, filters)


@frappe.whitelist()
def make_stock_entry(source_name, target_doc=None):
    from erpnext.stock.doctype.material_request.material_request import make_stock_entry as native_mapper

    target = native_mapper(source_name, target_doc)
    if target.company in ("YUEWEI MX", "YW MOLDES") and target.purpose == "Material Issue":
        clear_unassigned_sources(target, frappe.get_doc(MR, source_name))
        target.set_transfer_qty()
        target.set_actual_qty()
        target.calculate_rate_and_amount(raise_error_if_no_rate=False)
    return target


def clear_unassigned_sources(target, source=None):
    """Only choose a physical, permitted source on a newly mapped issue draft."""
    from .inventory_quick_lookup import legacy_issue_warehouses
    from .inventory_location_edit import stock_entry_warehouses

    if source and source.material_request_type in ISSUE_TYPES:
        verified = {row.name for row in source.items if row.get("custom_verified_pick_warehouse")}
        if verified:
            projection = get_workspace([source.name]).get(source.name, {})
            by_id = {row.name: row for row in projection.get("lines", []) if row.name in verified}
            for line in list(target.items):
                if line.material_request_item not in verified:
                    continue
                row = by_id.get(line.material_request_item)
                line.s_warehouse = row.get("location") if row else None
                factor = flt(line.conversion_factor)
                stock_qty = flt(row.pending) * flt(row.conversion_factor) if (
                    row and row.pick_state == "sufficient" and flt(row.pending) > 0 and factor > 0
                ) else 0
                if stock_qty:
                    line.qty, line.transfer_qty = stock_qty / factor, stock_qty
                else:
                    # Posted stock entry rows require a positive quantity. The issue dialog permits partial picking.
                    target.remove(line)
                if target.from_warehouse != line.s_warehouse:
                    target.from_warehouse = None
    names = {line.s_warehouse for line in target.items if line.s_warehouse}
    if target.from_warehouse:
        names.add(target.from_warehouse)
    names = stock_entry_warehouses(names) - legacy_issue_warehouses(target.company)
    allowed = set(frappe.get_list("Warehouse", filters={"name":["in", list(names)], "company":target.company,
        "is_group":0, "disabled":0}, pluck="name", reference_doctype="Stock Entry", limit_page_length=0)) if names and frappe.has_permission("Warehouse","read") else set()
    if target.from_warehouse not in allowed:
        target.from_warehouse = None
    for line in target.items:
        if line.s_warehouse not in allowed:
            line.s_warehouse = None
            target.from_warehouse = None


def validate_issue_location(doc, method=None):
    from .inventory_quick_lookup import legacy_issue_warehouses

    legacy = legacy_issue_warehouses(doc.company)
    if legacy:
        for line in doc.items:
            if line.get("material_request") and line.get("s_warehouse") in legacy:
                frappe.throw(frappe._("第 {0} 行请选择实际发料库位。").format(line.idx))
