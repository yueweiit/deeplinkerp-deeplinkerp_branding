"""Cashier attestations on historical purchase sources. No payment or ledger writes."""

import base64
import hashlib
import json
import re
from datetime import UTC, date, datetime

import frappe
import requests
from frappe import _

from . import purchase_payment_history as history
from . import purchase_source_service as source
from .operating_expense_contract import digest
from .purchase_payment_history import OA, PO, ledger, payment

REVIEW = source.RECONCILIATION_FIELD
CHANGED = "订单、凭证或权限已变化，请刷新后重新核对"
CONFLICT = "已有付款、历史核对或重复凭证，整批未保存"
MAX_BYTES = 8 * 1024 * 1024
MX_REVIEW_GROUP = "DLP-MX-Purchase-History-Review"


def companies():
    from .operations import _scope

    if not history._history_allowed() or not frappe.has_permission(OA, "write"):
        return set()
    if frappe.session.user == "Administrator":
        return set(frappe.get_list("Company", pluck="name", limit_page_length=0))
    scope = _scope()
    return {scope.companies[key] for key in scope.grants["cashier"]}


def _require(condition, message=CHANGED):
    if not condition:
        frappe.throw(_(message))


def regional_scope(allowed, region, group, *, lock=False):
    """Supplement only this review, never Desk, exports or native document permissions."""
    from .operations import COMPANIES, _group

    user = frappe.session.user
    if user == "Administrator":
        return set()
    memberships = {"parenttype": "User Group", "parentfield": "user_group_members", "user": user}
    if not frappe.db.get_value("User Group Member", dict(memberships, parent=group),
                               "name", for_update=lock):
        return set()
    groups = {_group(code, "cashier"): name for code, name in COMPANIES.items()
              if code.startswith(region) and name in allowed}
    if not groups:
        return set()
    return {groups[g] for g, in frappe.db.get_values("User Group Member",
            dict(memberships, parent=["in", sorted(groups)]), ["parent"], for_update=lock)}


def _candidates(filters, allowed, delegated):
    fields = ["name", "purchase_order", "target_company", "process_instance_id", "approval_status", "modified"]
    docs = frappe.get_list(OA, filters=dict(filters, target_company=["in", sorted(allowed)]),
                           fields=fields, limit_page_length=0)
    visible = ledger._readable_oa_documents((d.name for d in docs), write=True)
    docs = {d.name: d for d in docs if d.name in visible}
    names = frappe.get_list(PO, filters={"name": ["in", [d.purchase_order for d in docs.values()]],
                            "company": ["in", sorted(allowed)]}, pluck="name", limit_page_length=0) if docs else []
    payment._record_reader.get().preload(PO, names)
    ordinary = {n: order for n in names if (order := payment._related(PO, n, []))}
    limited = {}
    if delegated:
        # The group permits a limited projection of explicitly linked historical drafts only.
        scope = ["in", sorted(delegated)]
        extra = frappe.db.get_values(OA, dict(filters, target_company=scope), fields, as_dict=True)
        if extra:
            rows = frappe.db.get_values(PO, {"name": ["in", [d.purchase_order for d in extra]],
                "company": scope, "docstatus": 0}, ["name", "company", "supplier", "currency", "grand_total",
                "custom_oa_purchase_expense", "transaction_date", "creation", "docstatus", "modified"], as_dict=True)
            limited = {o.name: o for o in rows if ledger.historical_order(o)}
            for d in extra:
                order = limited.get(d.purchase_order)
                if order and order.company == d.target_company and order.custom_oa_purchase_expense == d.name:
                    if d.name not in docs or d.purchase_order not in ordinary:
                        d.delegated = True
                        docs[d.name] = d
    return docs.values(), ordinary, limited


def _entries(names=None, *, confirmed=False):
    from .purchase_review_queue import ReviewScope, region_of

    access = ReviewScope()
    allowed = access.allowed
    if not allowed or not access.enabled:
        frappe.throw(_("没有对应公司的出纳核对权限"), frappe.PermissionError)
    filters = {"approval_status": "COMPLETED", "purchase_order": ["is", "set"]}
    if names is not None:
        filters["name"] = ["in", names]
    delegated = set().union(*access.regions.values())
    docs, ordinary, limited = _candidates(filters, allowed, delegated)
    details = ledger._private_oa_fields([d.name for d in docs],
                                        [source.SOURCE_FIELD, source.EVIDENCE_FIELD, source.BOUND_FIELD, REVIEW])
    edges = history._edges(ordinary.keys() | limited.keys())
    execution = None
    entries = {}
    for doc in docs:
        order = (limited if doc.delegated else ordinary).get(doc.purchase_order)
        if not order or order.company != doc.target_company or doc.name not in details:
            continue
        entry = ledger._prepare_request(details[doc.name])
        src, proof = entry["_source"], entry["_proof"]
        review = source._json(entry.get(REVIEW))
        receipt = review.get("cashier_receipt") or {}
        if (confirmed and receipt.get("method") != "cashier_batch") or (not confirmed and blocked(review, order.name)):
            continue
        recorded = proof.get("cashier_source_id")
        if recorded and execution is None:
            execution = history._supplement()
        origin = (execution or {}).get(str(recorded))
        region = region_of(src, proof, order.company, origin.get("execution_region")
                           if origin and source.oa.matches(src, origin) else None)
        if not access.permits(region, order.company):
            continue
        number = src.get("business_id")
        if (not number or src.get("process_instance_id") != doc.process_instance_id
                or src.get("business_count") != 1 or src.get("instance_count") != 1
                or not matching_evidence(proof, order)
                or any(e["bank"] or e["journal"] or e["order"] != doc.purchase_order for e in edges[number])):
            continue
        bound = entry.get(source.BOUND_FIELD) == src.get("version")
        if doc.delegated and not bound:
            continue
        if not 0 < payment.amount(order.grand_total) == payment.amount(src.get("requested_amount")):
            continue
        if not confirmed and not ledger.historical_order(order):
            continue
        row = history._review_row(doc, number, src, proof, order, [order.name],
                                  [history._line(p) for p in proof.get("payments") or []], str(recorded or ""))
        facts = history.receipt_facts(row, order, doc, src, proof)
        if facts:
            entries[doc.name] = frappe._dict(doc=doc, src=src, facts=facts, row=row, order=order, receipt=receipt,
                                             delegated=bool(doc.delegated), bound=bound, region=region,
                                             recorded=bool(recorded), proof=proof, case=review.get("cashier_case"))
    return entries


def blocked(review, order):
    case = review.get("cashier_case") or {}
    return bool(review.keys() - {"cashier_case"} or case.get("open") or case.get("order") not in (None, order))


def payment_keys(proof):
    keys = []
    if proof.get("cashier_source_id"):
        keys.append(digest(["cashier", str(proof["cashier_source_id"])]))
    for line in proof.get("payments") or []:
        for key in ("source_id", "bank_reference"):
            value = str(line.get(key) or "").strip().casefold()
            if value:
                keys.append(digest([key, value]))
    return keys


def matching_evidence(proof, order):
    lines = proof.get("payments") or []
    if not proof.get("cashier_source_id"):
        return not lines and proof.get("paid_amount") is None
    keys = payment_keys(proof)
    return (len(keys) == len(set(keys)) and proof.get("payment_evidence_status") == "recorded" and proof.get("currency") == order.currency
            and payment.amount(proof.get("paid_amount")) == payment.amount(order.grand_total)
            and bool(lines) and all(p.get("source_id") and p.get("currency") == order.currency
                                    and payment.amount(p.get("amount")) > 0 for p in lines)
            and sum(payment.amount(p["amount"]) for p in lines) == payment.amount(order.grand_total))


def _events(raw, *, imported=None, recorded=False, inspect=False, direct_only=False):
    tasks = {(t.get("activityId"), t.get("userId")) for t in raw["tasks"] or []
             if t.get("activityId") and t.get("userId") and t.get("status") == "COMPLETED"
             and str(t.get("result")).lower() == "agree"
             and re.search(r"出纳|付款.*凭证|Pago.*Comprobante|Cajero", t.get("taskGroupName") or "", re.I)}
    ops = raw["ops"] or []
    events = [o for o in ops if (o.get("activityId"), o.get("userId")) in tasks
              and str(o.get("result")).lower() == "agree"]
    if len(events) != 1:
        return None, {}
    decision = str(events[0].get("remark") or "").strip().upper()
    accepted = decision == "OK" or bool(re.fullmatch(r"PAGADO(?: EN EFECTIVO)?[.!]?|已付款|已付清", decision))
    if not (accepted or recorded or inspect):
        return None, {}
    images = {}
    for op in ops:
        if direct_only and op != events[0]:
            continue
        note = " ".join((op.get("remark") or "").split()).upper()
        paid = op == events[0] or bool(re.fullmatch(
            r"(?:OK )?PAGADO(?: EN EFECTIVO| OK PAGADO)?[.!]?|已付款|已付清", note))
        # A supplementary proof can be uploaded by someone other than the cashier.
        # Only an explicit paid remark from the pre-import trail qualifies for manual review.
        if imported and op != events[0]:
            day = str(op.get("date") or "")[:10]
            if (not paid or op.get("type") != "ADD_REMARK" or not op.get("userId")
                    or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or day > str(imported)[:10]):
                continue
        for url in op.get("images") or []:
            if isinstance(url, str) and re.fullmatch(r"https://static\.dingtalk\.com/media/[\w.-]+\.(?:jpg|png)", url):
                images[digest(url)] = (url, str(op.get("date") or "")[:10], paid)
    return digest(events[0]), dict(sorted(images.items(), key=lambda pair: not pair[1][2]))


def _archive_connection():
    # Only retry a connection timeout before the first read. Never replay a batch.
    from psycopg.errors import ConnectionTimeout
    from .operating_expenses import _oa_connection

    connect = _oa_connection()._connection
    try:
        return connect()
    except ConnectionTimeout:
        try:
            return connect()
        except ConnectionTimeout:
            frappe.throw(_("部分出纳明细暂不可用，请稍后刷新"))


def _archive_rows(entries, corps):
    with _archive_connection() as conn, conn.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("""
            SELECT corp_id, process_instance_id, business_id, process_code, updated_at,
                   raw_payload::jsonb->'tasks' AS tasks, raw_payload::jsonb->'operationRecords' AS ops
              FROM costing_read.approval_instances_v2
             WHERE process_instance_id = ANY(%s) AND corp_id = ANY(%s) AND deleted_at IS NULL
               AND status='COMPLETED' AND result='agree'
        """, ([e.src["process_instance_id"] for e in entries.values()], list(corps)))
        return {(r["corp_id"], r["process_instance_id"]): r for r in cursor.fetchall()}


def _evidence(entries, *, inspect=False):
    from .operating_oa_http import configuration

    _, corps = configuration()
    for attempt in range(2):
        try:
            raw = _archive_rows(entries, corps)
            break
        except Exception as error:
            from psycopg.errors import QueryCanceled
            if not isinstance(error, QueryCanceled) or error.diag.message_primary != "canceling statement due to statement timeout":
                raise
            if attempt:
                frappe.throw(_("部分出纳明细暂不可用，请稍后刷新"))
    for e in entries.values():
        s = e.src
        r = raw.get((s["corp_id"], s["process_instance_id"]))
        if (not r or r["business_id"] != s["business_id"] or r["process_code"] != s["process_code"]
                or str(r["updated_at"]) != s["updated_at"]):
            continue
        event, images = _events(r, imported=e.order.creation if e.delegated else None,
                                recorded=e.recorded, inspect=inspect, direct_only=e.direct_only)
        if not event:
            continue
        if inspect:
            e.images = images
            yield e
            continue
        e.event, e.images = event, images
        e.version = digest([e.facts, e.row["requested"], str(e.doc.modified), str(e.order.modified),
                            event, e.bound, e.region, list(images.items())])
        yield e


def _load(names=None, *, confirmed=False):
    token = payment._record_reader.set(payment._RecordReader())
    try:
        entries = _entries(names, confirmed=confirmed)
    finally:
        payment._record_reader.reset(token)
    if not entries:
        return {}
    loaded = {}
    for e in _evidence(entries):
        if e.delegated:
            e.images = {key: im for key, im in e.images.items() if im[2]}
        loaded[e.doc.name] = e
    return loaded


def _order_lines(entries):
    orders = {e.order.name: [] for e in entries if e.delegated}
    fields = ["item_code", "item_name", "qty", "uom", "amount"]
    if orders and payment.can_read_fields("Purchase Order Item", set(fields), PO):
        for item in frappe.db.get_values("Purchase Order Item",
                {"parenttype": PO, "parentfield": "items", "parent": ["in", sorted(orders)]},
                ["parent", *fields], as_dict=True, order_by="idx asc"):
            orders[item.pop("parent")].append(item)
    return orders


@frappe.whitelist(methods=["POST"])
def pending(names: list[str] | str | None = None):
    if names is not None:
        names = frappe.parse_json(names)
        _require(isinstance(names, list) and 0 < len(names) <= 2500
                 and all(isinstance(n, str) and n for n in names))
    entries = _load(names).values()
    lines = _order_lines(entries)
    return [dict(name=e.doc.name, version=e.version, order=e.order.name, company=e.order.company,
                 supplier=e.order.supplier, payee=e.row["payee"], number=e.row["number"],
                 amount=e.row["requested"], currency=e.order.currency,
                 approval_url=None if e.delegated else e.row["approval_url"],
                 order_preview={"date": e.order.transaction_date, "lines": lines[e.order.name]} if e.delegated else None,
                 bound=e.bound, review_region=e.region,
                 images=[{"id": key, "day": v[1], "payment": v[2]} for key, v in e.images.items()])
            for e in entries]


def _preview_key(e, image):
    return "purchase:cashier-view:" + digest([frappe.session.user, e.version, image])


def _read_image(url):
    message = "凭证无法读取或过大，请在钉钉原单核对"
    try:
        with requests.get(url, timeout=(3, 10), allow_redirects=False, stream=True) as response:
            _require(response.status_code == 200, message)
            data = bytearray()
            for part in response.iter_content(65536):
                _require(len(data) + len(part) <= MAX_BYTES, message)
                data.extend(part)
    except requests.RequestException:
        frappe.throw(_(message))
    if data.startswith(b"\xff\xd8\xff"):
        return data, "jpeg"
    _require(data.startswith(b"\x89PNG\r\n\x1a\n"), message)
    return data, "png"


@frappe.whitelist(methods=["POST"])
def preview(name: str, image: str, version: str = ""):
    e = _load([name], confirmed=not version).get(name)
    _require(e and image in e.images)
    if version:
        _require(version == e.version)
    else:
        _require(image in e.receipt["images"])
    data, kind = _read_image(e.images[image][0])
    sha = hashlib.sha256(data).hexdigest()
    if version:
        # Only the fingerprint is kept, never the image or the private media URL.
        frappe.cache.set_value(_preview_key(e, image), sha, expires_in_sec=8 * 3600)
    else:
        _require(sha == e.receipt["digests"][e.receipt["images"].index(image)])
    return image_url(data, kind)


def image_url(data, kind):
    return f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")


def _refresh(entries):
    # One snapshot per batch. Fail closed before taking ERP locks if either source is unavailable.

    from .purchase_review_queue import current_region
    until = datetime.now(UTC).isoformat()
    ids = {(e.src["corp_id"], e.doc.process_instance_id): e for e in entries.values()}
    rows, _cursor = source.oa.read_page(_archive_connection, len(ids), until, identities=ids,
                                        process_codes=source.contract.PROCESS_CODES, ongoing=True)
    _require(len(rows) == len(ids) == len(entries))
    snapshot = history.cashier_snapshot(until)
    for row in rows:
        entry = ids.pop((row["corp_id"], row["process_instance_id"]), None)
        _require(entry and source.contract.in_scope(row, ongoing=True))
        current = source._normalize(row)
        proof = source.contract.payment_evidence(current, snapshot)
        _require(current_region(current, proof, entry.order.company, snapshot) == entry.region)
        _require(current["version"] == entry.facts["source_version"] and current["eligible"]
                 and proof["version"] == entry.facts["evidence_version"])


def _receipt(entry, item):
    images = item.get("images")
    _require(entry and entry.bound and entry.version == item.get("version") and isinstance(images, list)
             and 0 < len(images) <= len(entry.images)
             and all(isinstance(k, str) and k in entry.images and entry.images[k][2] for k in images))
    _require(item.get("payee_checked") is True and item.get("currency") == entry.order.currency
             and item.get("payee") == entry.row["payee"]
             and item.get("payee") and re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", str(item.get("amount")))
             and payment.amount(item["amount"]) == payment.amount(entry.row["requested"]),
             "凭证金额、币种或收款方不一致，不能确认")
    try:
        when = date.fromisoformat(item["date"])
    except (KeyError, TypeError, ValueError):
        when = None
    _require(when and when <= frappe.utils.getdate(), "请按凭证填写实际付款日期，不能晚于今天")
    hashes = [frappe.cache.get_value(_preview_key(entry, image)) for image in images]
    if not all(hashes):
        frappe.throw(_("请重新打开并核对所选付款凭证") + " · " + frappe.utils.escape_html(entry.order.name))
    return dict(entry.facts, method="cashier_batch", review_version=entry.version, cashier_event=entry.event,
                images=images, digests=hashes, payment_keys=payment_keys(entry.proof),
                date=when.isoformat(), amount=str(entry.row["requested"]),
                payee=item["payee"],
                confirmed_at=frappe.utils.now(), confirmed_by=frappe.session.user)


def _verify_scoped_links(entries):
    # Check hidden competing links as well. Never return identities from this check.
    numbers = {e.facts["approval"] for e in entries.values()}
    orders = {e.order.name for e in entries.values()}
    _require(len(numbers) == len(orders) == len(entries), CONFLICT)
    others = frappe.db.get_values(PO, {"custom_oa_purchase_expense": ["in", sorted(entries)]},
                                  ["name", "custom_oa_purchase_expense"])
    _require(set(others) == {(e.order.name, n) for n, e in entries.items()}, CONFLICT)
    drafts = frappe.db.get_values(PO, {"docstatus": 0, "custom_oa_purchase_expense": ["is", "not set"],
                                       "terms": ["like", "%20%"]}, ["terms"])
    for terms, in drafts:
        _require(numbers.isdisjoint(re.findall(r"(?<![0-9A-Za-z_-])20\d{19}(?![0-9A-Za-z_-])", terms)), CONFLICT)
    comments = frappe.db.get_values("Comment", {"reference_doctype": PO, "comment_type": "Info",
        "owner": "Administrator", "subject": ["in", ["DLP-PAY-EVIDENCE:" + n for n in numbers]]},
        ["reference_name"])
    edges = history._edges({name for name, in comments})
    for e in entries.values():
        _require(not any(m["order"] != e.order.name or m["bank"] or m["journal"]
                         for m in edges[e.facts["approval"]]), CONFLICT)


def _verify_links(entries):
    scoped = {n: e for n, e in entries.items() if e.delegated}
    if scoped:
        _verify_scoped_links(scoped)
        entries = {n: e for n, e in entries.items() if not e.delegated}
        if not entries:
            return
    # Use the history projection itself to catch extra links by memo or approval number.
    token = payment._record_reader.set(payment._RecordReader())
    try:
        rows, _notice = history._history([])
    finally:
        payment._record_reader.reset(token)
    linked = {r["name"]: r["orders"] for r in rows if r["reason"] == "付款凭证待核实"}
    _require(all(linked.get(n) == [e.order.name] for n, e in entries.items()), CONFLICT)


def _lock_and_check(entries, receipts):
    # Serialize fingerprint claims across companies, including hidden sources.
    refs = frappe.db.get_values(OA, {},
        ["name", "modified", "purchase_order", "process_instance_id", REVIEW, source.EVIDENCE_FIELD],
        as_dict=True, for_update=True, order_by="name")
    current_docs = {d.name: d for d in frappe.db.get_values(OA, {"name": ["in", sorted(entries)]},
        ["name", source.SOURCE_FIELD, source.EVIDENCE_FIELD, source.BOUND_FIELD, "target_company",
         "approval_status"], as_dict=True, for_update=True, order_by="name")}
    claimed, linked = set(), {}
    for doc in refs:
        review = source._json(doc.get(REVIEW))
        stored = review.get("cashier_receipt") or {}
        claimed.update(history._receipt_ids(stored))
        if doc.name not in entries:
            claimed.update(stored.get("payment_keys", ()))
            claimed.update(payment_keys(source._json(doc.get(source.EVIDENCE_FIELD))))
        if doc.name in entries:
            _require(not blocked(review, doc.purchase_order) and doc.modified == entries[doc.name].doc.modified, CONFLICT)
            e = entries[doc.name]
            current = current_docs[doc.name]
            _require(source._json(current[source.SOURCE_FIELD]).get("version") == e.facts["source_version"]
                     == current[source.BOUND_FIELD] and current.target_company == e.order.company
                     and current.approval_status == "COMPLETED"
                     and source._json(current[source.EVIDENCE_FIELD]).get("version") == e.facts["evidence_version"])
            linked[doc.purchase_order] = doc.name
    _require(len(linked) == len(entries), CONFLICT)
    for receipt in receipts.values():
        for sha in [*receipt["digests"], *receipt["payment_keys"]]:
            _require(sha not in claimed, CONFLICT)
            claimed.add(sha)
    orders = frappe.db.get_values(PO, {"name": ["in", sorted(linked)]},
        ["name", "modified", "custom_oa_purchase_expense"], as_dict=True, for_update=True, order_by="name")
    _require(len(orders) == len(entries))
    for po in orders:
        e = entries[linked[po.name]]
        _require(e.doc.name == po.custom_oa_purchase_expense and e.order.modified == po.modified)
    allowed = companies()
    _require({r["company"] for r in receipts.values()} <= allowed)
    if frappe.session.user != "Administrator":
        from .purchase_review_queue import GROUPS
        for region in sorted({e.region for e in entries.values()}):
            _require(region in GROUPS)
            scope = regional_scope(allowed, region, GROUPS[region], lock=True)
            _require({e.order.company for e in entries.values() if e.region == region} <= scope)
    _require(all(d.name == linked[d.purchase_order] for d in refs if d.purchase_order in linked), CONFLICT)
    _check_native(sorted(linked))


def _check_native(orders):
    # Check even drafts and hidden accounting links; never reveal their identities.
    def active(doctype, **filters):
        return frappe.db.get_value(doctype, {"docstatus": ["!=", 2], **filters}, "name", for_update=True)

    keys = ["in", orders]
    _require(not active("Payment Entry Reference", reference_doctype=PO, reference_name=keys)
             and not active("Journal Entry Account", reference_type=PO, reference_name=keys)
             and not active("Purchase Invoice Item", purchase_order=keys)
             and not active("Purchase Receipt Item", purchase_order=keys), CONFLICT)


@frappe.whitelist(methods=["POST"])
def confirm(items: list[dict] | str):
    items = frappe.parse_json(items)
    _require(isinstance(items, list) and 0 < len(items) <= 150
             and all(isinstance(i, dict) and isinstance(i.get("name"), str) and i["name"] for i in items))
    names = sorted({i["name"] for i in items})
    _require(len(names) == len(items), CONFLICT)
    entries = _load(names)
    _require(len(entries) == len(items))
    receipts = {i["name"]: _receipt(entries[i["name"]], i) for i in items}
    _verify_links(entries)
    _refresh(entries)
    _lock_and_check(entries, receipts)
    for name in names:
        review = {"cashier_receipt": receipts[name]}
        if entries[name].case:
            review["cashier_case"] = entries[name].case
        frappe.db.set_value(OA, name, REVIEW, json.dumps(review, ensure_ascii=False))
    return {"confirmed": len(names)}
