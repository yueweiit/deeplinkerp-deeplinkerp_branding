"""Read-only projection of procurement archives. Never create a Payment Entry from a source."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re

import frappe
from frappe import _

from . import purchase_payment_service as payment
from . import unified_purchase_service as ledger

OA = ledger.OA_REQUEST
PO = ledger.PURCHASE_ORDER
BANK = "Bank Transaction"
JOURNAL = "Journal Entry"
SCOPES = ("erp", "history", "review")


def combined(rows, scope, sorting, filters, native_only):
    from .purchase_review_queue import ReviewScope

    if scope not in (*SCOPES, "all"):
        frappe.throw(_("付款记录范围无效"))
    region = filters.get("review_region") or "all"
    if region not in ("all", "CN", "MX", "check"):
        frappe.throw(_("付款记录范围无效"))
    _receipt_orders(rows)
    for row in rows:
        row["record_scope"] = "erp"
    notice = ""
    access = None
    if not native_only and _history_allowed():
        access = ReviewScope()
        history, notice = _history(rows, access, exporting=filters.get("exporting"))
        rows.extend(history)
    elif native_only:
        notice = "单据状态和高级条件仅适用于 ERP 付款"
    rows = [row for row in rows if _matches(row, filters)]
    key = str(filters.get("search") or "").strip().casefold()
    if key:
        rows = [row for row in rows if key in _keywords(row)]
    rows = payment._by_kind(rows, filters["kind"],
        lambda row: (order for ref in row["references"] for order in (ref["orders"] or [None])))
    counts = Counter(row["record_scope"] for row in rows)
    counts["all"] = len(rows)
    regions = Counter(row["review_region"] for row in rows if row["record_scope"] == "review")
    if scope != "all":
        rows = [row for row in rows if row["record_scope"] == scope]
    if scope == "review" and region != "all":
        rows = [row for row in rows if row["review_region"] == region]
    for clause in reversed(sorting.split(", ")):
        field, direction = clause.split()
        key = {"party": "supplier"}.get(field, field)
        rows.sort(key=lambda row: str(row.get(key) if row.get(key) is not None else "").casefold(),
                  reverse=direction == "desc")
        if key == "posting_date":
            rows.sort(key=lambda row: not row.get(key))
    return rows, {"counts": counts, "notice": notice, "record_scope": scope,
                  "review_counts": regions, "can_review_history": bool(access and access.enabled)}


def _receipt_orders(rows):
    refs = [ref for row in rows for ref in row["references"] if ref.get("receipts")]
    if not refs or not payment.can_read_fields("Purchase Receipt Item", {"purchase_order"}, "Purchase Receipt"):
        return
    # An invoice can carry just a receipt. Use the already authorized receipt chain.
    receipts = {n: payment._read_doc("Purchase Receipt", n) for ref in refs for n in ref["receipts"]}
    payment._record_reader.get().preload(PO, {i.purchase_order for r in receipts.values()
                                             for i in r.items if i.get("purchase_order")})
    for ref in refs:
        indirect = {order for name in ref["receipts"]
                    for order in payment._source_links(receipts[name], PO, "purchase_order", [])}
        ref["orders"] = sorted(set(ref["orders"]) | indirect)


def _matches(row, f):
    orders = {n for ref in row["references"] for n in ref["orders"]}
    day = str(row["posting_date"] or "")
    return (all(not f[k] or f[k] == row[k] for k in ("company", "supplier"))
            and (not f["order"] or f["order"] in orders)
            and (not f["receipt"] or f["receipt_orders"].intersection(orders)
                 or any(f["receipt"] in ref.get("receipts", ()) for ref in row["references"]))
            and (not f["start"] or day >= str(f["start"]))
            and (not f["end"] or day and day <= str(f["end"])))


def _keywords(row):
    ids = [row["name"], row["supplier"], row.get("number"), row.get("journal"), row.get("bank"),
           row.get("cashier_id"), row.get("payee"), row.get("review_order")]
    for ref in row["references"]:
        ids.extend([ref["name"], *ref["orders"]])
    ids.extend(item["source_id"] for item in row.get("cashier_lines", []))
    return " ".join(str(v) for v in ids if v).casefold()


def _history_allowed():
    if not (frappe.db.exists("DocType", OA) and frappe.has_permission(OA, "read")
            and frappe.has_permission(PO, "read") and ledger.cashier_evidence_readable()
            and payment.can_read_fields(PO, {"company", "supplier", "grand_total", "currency",
                                           "docstatus", "custom_oa_purchase_expense", "transaction_date"})):
        return False
    from .purchase_source_service import _source_read_fields
    with payment._quiet_link_errors():
        try:
            _source_read_fields()
        except frappe.PermissionError:
            return False
    return True

def _history(native, access=None, *, exporting=False):
    from .purchase_source_service import _confirmed_company
    reader = payment._record_reader.get()
    manager = frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()
    companies = ledger._load_company_scope(frappe.get_list("Company", pluck="name", limit_page_length=0))
    if not companies:
        return [], ""
    orders = frappe.get_list(PO, fields=["name", "company", "supplier", "currency", "grand_total",
        "custom_oa_purchase_expense", "transaction_date", "creation", "docstatus"],
        filters={"company": ["in", list(companies)]}, limit_page_length=0)
    ledger._draft_context(orders, {"scope": "desk", "ledger": "history"})
    forward, memos = defaultdict(set), defaultdict(set)
    for order in orders:
        if order.custom_oa_purchase_expense:
            forward[order.custom_oa_purchase_expense].add(order.name)
        elif order.get("_memo_number"):
            memos[order["_memo_number"]].add(order.name)
    orders = {order.name: order for order in orders}
    edges = _edges(orders)
    sources = frappe.get_list(OA, fields=["name", "purchase_order", "target_company", "oa_code",
        "custom_purchase_company_confirmed", "process_instance_id", "approval_status", "modified"], limit_page_length=0)
    scoped = []
    for oa in sources:
        company = _confirmed_company(oa)
        if (company not in companies if company else not manager) or (oa.purchase_order and oa.purchase_order not in orders):
            continue
        scoped.append(oa)
    private = ledger._private_oa_fields([o.name for o in scoped], ("custom_purchase_source_json",
        "custom_cashier_payment_evidence", "custom_purchase_payment_reconciliation"))
    candidates = []
    for oa in scoped:
        entry = ledger._prepare_request(private.get(oa.name, {}))
        src, proof = entry["_source"], entry["_proof"]
        number = src.get("business_id") or oa.oa_code
        if not number or not src or src.get("process_instance_id") != oa.process_instance_id:
            continue
        links = set(forward[oa.name])
        if oa.purchase_order:
            links.add(oa.purchase_order)
        marks = [m for m in edges[number] if m.get("oa") == oa.name]
        links.update(m["order"] for m in marks)
        hints = memos[number] - links
        if not (marks or hints or entry.get("custom_purchase_payment_reconciliation")
                or proof.get("payments") or proof.get("paid_amount") or proof.get("cashier_source_id")
                or any(ledger.historical_order(orders[n]) for n in links)):
            continue
        candidates.append((oa, entry, number, links, hints, marks))
    visible = ledger._readable_oa_documents(o.name for o, *_ in candidates)
    candidates = [c for c in candidates if c[0].name in visible]
    names = {n for _, _, _, links, hints, _ in candidates for n in links | hints}
    reader.preload(PO, names)
    visible_orders = {n: orders[n] for n in names if payment._related(PO, n, [])}
    if access and access.regions and not exporting:
        access.supplement(candidates, visible_orders)
    return _project(candidates, visible_orders, native, reader, access)



def _edges(orders):
    # Only an audit link. Neither free text nor a posted amount in a comment proves payment.
    edges = defaultdict(list)
    if not orders:
        return edges
    notes = frappe.db.get_values("Comment", {"reference_doctype": PO, "comment_type": "Info",
        "reference_name": ["in", list(orders)], "owner": "Administrator", "subject": ["like", "DLP-PAY-EVIDENCE:%"]},
        ["subject", "content", "reference_name"], as_dict=True)
    for note in notes:
        pointers = dict(re.findall(r'href="/desk/(oa-purchase-request|journal-entry|bank-transaction)/([\w-]+)"', note.content or ""))
        edges[note.subject.split(":", 1)[1]].append({"order": note.reference_name,
            "oa": pointers.get("oa-purchase-request"), "bank": pointers.get("bank-transaction"),
            "journal": pointers.get("journal-entry")})
    return edges


_LAST_CASHIER_IDS = "purchase:cashier-payment-ids:v1"


def cashier_snapshot(until):
    # Retry only the idempotent snapshot GET at the same cutoff. Never retry validation or writes.
    from requests import ConnectionError, Timeout
    from .purchase_source_service import _cashier_snapshot

    with payment._quiet_link_errors():
        try:
            return _cashier_snapshot(until)
        except frappe.ValidationError as error:
            if not isinstance(error.__context__, (ConnectionError, Timeout)):
                raise
    return _cashier_snapshot(until)


def _supplement():
    # Local unknown snapshots intentionally omit lines. Keep only a short-lived lookup for review.
    key = "purchase:unverified-lines:v2"
    records = frappe.cache.get_value(key)
    if records is None:
        records = {}
        for item in cashier_snapshot(datetime.now(timezone.utc).isoformat()):
            if item.get("source_type") != "purchase":
                continue
            data = {k: item.get(k) for k in ("corp_id", "process_instance_id", "approval_no",
                    "approval_identity_status", "identity_conflict", "execution_region")}
            data["payments"] = [_line(p) for p in item.get("payments") or []]
            records[str(item["source_id"])] = data
        frappe.cache.set_value(key, records, expires_in_sec=120)
        frappe.cache.set_value(_LAST_CASHIER_IDS, [k for k, v in records.items() if v["payments"]],
                               expires_in_sec=86400)
    return records


def _line(p):
    return {k: p.get(k) for k in ("source_id", "payment_date", "amount", "currency", "evidence_status", "bank_reference")}


def _project(candidates, orders, native, reader, access=None):
    from . import operating_oa_source as oa
    from .purchase_source_service import _json
    notice = ""
    extra = {}
    missing = set()
    if any(x["_proof"].get("cashier_source_id") and (access or not x["_proof"].get("payments")) for _, x, *_ in candidates):
        try:
            with payment._quiet_link_errors():
                extra = _supplement()
        except frappe.ValidationError:
            notice = "部分出纳明细暂不可用，请稍后刷新"
            # Retain known pending identities for the administrator, never stale evidence or routing.
            if access and access.admin:
                missing = set(frappe.cache.get_value(_LAST_CASHIER_IDS) or ())
    marks = [m for *_, group in candidates for m in group if m["bank"] and m["journal"]]
    banks = Counter(m["bank"] for m in marks)
    journals = Counter(m["journal"] for m in marks)
    # This is the protected reconciliation field, never a comment or an approval result.
    reviews = {d.name: _json(data.get("custom_purchase_payment_reconciliation"))
               for d, data, *_ in candidates}
    receipts = {key: rec["cashier_receipt"] for key, rec in reviews.items()
                if isinstance(rec.get("cashier_receipt"), dict)}
    uses = Counter(digest for rec in receipts.values() for digest in _receipt_ids(rec))
    if marks and frappe.has_permission(BANK, "read") and frappe.has_permission(JOURNAL, "read"):
        reader.preload(BANK, banks)
        reader.preload(JOURNAL, journals)
    posted = defaultdict(set)
    for row in native:
        if row["docstatus"] == 1 and row["payment_type"] == "Pay":
            for ref in row["references"]:
                for order in ref["orders"]:
                    posted[order].add(row["name"])
    results = []
    seen = set()
    for doc, data, number, links, hints, edges in candidates:
        if not (links | hints) <= orders.keys():
            continue
        src, proof = data["_source"], data["_proof"]
        cashier_id = str(proof.get("cashier_source_id") or "")
        supplement = extra.get(cashier_id)
        lines = [_line(p) for p in proof.get("payments", [])]
        if supplement and not oa.matches(src, supplement):
            supplement = None
        if not lines and supplement:
            lines = supplement["payments"]
        if not lines and not (cashier_id in missing or edges or hints or doc.name in receipts
                              or payment.amount(proof.get("paid_amount")) > 0
                              or any(ledger.historical_order(orders[n]) for n in links)):
            continue
        ident = (src.get("corp_id"), src.get("process_instance_id") or number)
        if ident in seen:
            continue
        seen.add(ident)
        refs = sorted(links | hints)
        order = orders[refs[0]] if len(refs) == 1 else None
        reconciliation = reviews[doc.name]
        matches = posted.get(order.name, set()) if order else set()
        if (matches and reconciliation.get("verified") and proof.get("version") and
                reconciliation.get("evidence_version") == proof["version"] and
                reconciliation.get("payment_entries") and set(reconciliation["payment_entries"]) <= matches):
            continue
        row = _review_row(doc, number, src, proof, order, refs, lines, cashier_id)
        edge = edges[0] if len(edges) == 1 else {}
        if matches:
            row["reason"] = "已有 ERP 付款，核对是否同笔"
        elif hints or len(refs) > 1:
            row["reason"] = "仅备注引用，未分配" if hints else "多张订单待分配"
        elif order and doc.name in receipts:
            receipt = receipts[doc.name]
            if any(uses[digest] > 1 for digest in _receipt_ids(receipt)):
                row["reason"] = "疑似重复凭证"
            elif not (reconciliation.get("verified") or reconciliation.get("payment_entries")
                      or any(m.get("bank") or m.get("journal") for m in edges)):
                _verify_receipt(row, order, doc, src, proof, receipt)
        elif order and edge.get("bank") and edge.get("journal"):
            if banks[edge["bank"]] == journals[edge["journal"]] == 1:
                _verify_bank(row, order, edge, doc, proof)
            else:
                row["reason"] = "疑似重复凭证"
        if access and not access.include(row, doc, src, proof, supplement, reconciliation, order):
            continue
        results.append(row)
    return results, notice


def _review_row(doc, number, src, proof, order, refs, lines, cashier_id):
    from .purchase_source_contract import dingtalk_approval_url
    from .purchase_source_service import _confirmed_company
    reason = "付款凭证待核实" if refs else "待匹配采购订单"
    dates = [str(p["payment_date"]) for p in lines if p.get("payment_date")]
    if order and proof.get("paid_amount") and payment.amount(proof["paid_amount"]) != payment.amount(order.grand_total):
        reason = "出纳金额与订单不符"
    if any(p.get("currency") != src.get("currency") for p in lines):
        reason = "付款币种待核实"
    for key in ("source_id", "bank_reference"):
        ids = [p[key] for p in lines if p[key]]
        if len(ids) != len(set(ids)):
            reason = "疑似重复凭证"
    return {
        "row_type": "oa_request", "record_scope": "review", "state": "待核实", "reason": reason,
        "name": doc.name, "number": number, "orders": refs, "company": order.company if order else _confirmed_company(doc),
        "supplier": order.supplier if order else None, "payee": src.get("payee"),
        "payment_type": "History", "docstatus": None, "amount": None,
        "currency": src.get("currency"), "posting_date": max(dates, default=None),
        "requested": src.get("requested_amount"), "cashier_id": cashier_id,
        "cashier_lines": [{k: v for k, v in p.items() if k != "bank_reference"} for p in lines],
        "approval_url": dingtalk_approval_url(doc.process_instance_id, identity=src.get("oa_identity")),
        "can_edit": False, "allowed_actions": [], "warnings": [], "vouchers": [],
        "references": [{"doctype": PO, "name": n, "orders": [n]} for n in refs]}

def _receipt_ids(receipt):
    ids = receipt.get("digests")
    if isinstance(ids, list) and all(isinstance(d, str) and re.fullmatch("[a-f0-9]{64}", d) for d in ids):
        return ids
    return []


def receipt_facts(row, order, doc, src, proof):
    """Immutable PO and approval facts shared by review and history."""
    if (row["reason"] != "付款凭证待核实"
            or doc.approval_status != "COMPLETED" or not src.get("eligible") or src.get("result") != "agree"
            or doc.purchase_order != order.name or doc.name != order.custom_oa_purchase_expense
            or doc.target_company != order.company or order.docstatus == 2 or proof.get("issues")
            or src.get("beneficiary_company") not in (None, "", order.company)
            or src.get("currency") != order.currency or not row["approval_url"]):
        return
    expected = {"approval": row["number"], "order": order.name, "company": order.company,
                "currency": order.currency, "supplier": order.supplier,
                "source_version": src.get("version"), "evidence_version": proof.get("version")}
    return expected if all(expected.values()) else None


def _verify_receipt(row, order, doc, src, proof, receipt):
    ids = _receipt_ids(receipt)
    expected = receipt_facts(row, order, doc, src, proof)
    batch = receipt.get("method") == "cashier_batch"
    if (not expected or any(receipt.get(k) != v for k, v in expected.items())
            or not ids or not receipt.get("confirmed_at") or not receipt.get("cashier_event")):
        return
    if batch:
        if (not receipt.get("confirmed_by") or not receipt.get("review_version")
                or len(receipt.get("images") or []) != len(ids)):
            return
    elif receipt.get("confirmed_by") != "Administrator":
        return
    try:
        when = datetime.strptime(receipt["date"], "%Y-%m-%d").date()
        value = payment.amount(receipt["amount"])
    except (KeyError, ValueError, TypeError):
        return
    if not 0 < value == payment.amount(order.grand_total) == payment.amount(row["requested"]):
        return
    if proof.get("cashier_source_id") or row["cashier_lines"] or proof.get("paid_amount") is not None:
        if (proof.get("payment_evidence_status") != "recorded" or proof.get("currency") != order.currency
                or value != payment.amount(proof.get("paid_amount"))):
            return
    row.update(record_scope="history", state="历史已付", reason="钉钉出纳凭证已核对",
               amount=float(value), posting_date=when, receipt_ref=ids[0][:16])
    if batch:
        row.update(confirmed_by=receipt["confirmed_by"], confirmed_at=receipt["confirmed_at"],
                   reason="出纳批量核对凭证", receipt_images=receipt["images"])


def _verify_bank(row, order, edge, doc, proof):
    if (doc.purchase_order != order.name or doc.name != order.custom_oa_purchase_expense
            or doc.target_company != order.company or row["currency"] != order.currency or order.docstatus == 2
            or row["reason"] in ("疑似重复凭证", "付款币种待核实") or not frappe.has_permission(BANK, "read")
            or not frappe.has_permission(JOURNAL, "read") or not payment.can_read_fields(
                "Bank Transaction Payments", {"payment_document", "payment_entry", "allocated_amount"}, BANK)):
        return
    bank = payment._related(BANK, edge["bank"], [], {"company", "status", "withdrawal", "currency",
        "payment_entries", "date", "docstatus", "party", "party_type", "unallocated_amount", "deposit"}, order.company)
    journal = payment._related(JOURNAL, edge["journal"], [], {"company", "docstatus", "posting_date", "total_credit"}, order.company)
    if not (bank and journal and bank.docstatus == journal.docstatus == 1 and bank.status == "Reconciled"
            and bank.currency == order.currency and len(bank.payment_entries) == 1
            and not bank.deposit and not bank.unallocated_amount and journal.posting_date == bank.date
            and (not bank.party or (bank.party_type == "Supplier" and bank.party == order.supplier))):
        return
    ref = bank.payment_entries[0]
    value = payment.amount(bank.withdrawal)
    if (ref.payment_document != JOURNAL or ref.payment_entry != journal.name or
            value != payment.amount(ref.allocated_amount) or not 0 < value <= payment.amount(order.grand_total)
            or value != payment.amount(journal.total_credit)):
        return
    if proof.get("paid_amount") is not None:
        if (proof.get("payment_evidence_status") != "recorded" or proof.get("currency") != bank.currency
                or value != payment.amount(proof["paid_amount"])):
            return
    elif (proof.get("issues") or doc.approval_status != "COMPLETED"
          or value != payment.amount(row["requested"]) or value != payment.amount(order.grand_total)):
        return
    row.update(record_scope="history", state="历史已付", bank=bank.name, journal=journal.name,
               amount=float(value), posting_date=bank.date,
               reason="部分付款" if value < payment.amount(order.grand_total) else "银行流水已核对")


def export_records(rows, columns):
    for dt, key in ((OA, "name"), (PO, "orders"), (BANK, "bank"), (JOURNAL, "journal")):
        names = {name for row in rows if row["record_scope"] != "erp"
                 for name in (row["orders"] if key == "orders" else [row.get(key)]) if name}
        if names:
            ledger._require_export_permission(dt, ({"name": n, "owner": payment._read_doc(dt, n).owner} for n in names))
    fields = {**payment.PAYMENT_COLUMNS, "category": "记录类别", "number": "钉钉审批号", "order_ids": "采购订单",
              "proof_ids": "付款凭证", "reason": "核对说明"}
    selected = frappe.parse_json(columns) if isinstance(columns, str) else columns or list(payment.PAYMENT_COLUMNS)
    if not isinstance(selected, list):
        frappe.throw(_("导出列无效"))
    for key in ("category", "number", "order_ids", "proof_ids", "reason"):
        if key not in selected:
            selected.append(key)
    for row in rows:
        erp = row["record_scope"] == "erp"
        row["category"] = _("ERP 付款") if erp else _(row["state"])
        row["order_ids"] = ", ".join(sorted({n for ref in row["references"] for n in ref["orders"]}))
        row["proof_ids"] = ", ".join(v["name"] for v in row["vouchers"]) if erp else ", ".join(
            v for v in (row.get("bank"), row.get("journal"), row.get("cashier_id"), row.get("receipt_ref")) if v)
        if not erp:
            row.update(name=row["number"], payment_type=row["category"], reason=_(row["reason"]))
        row["state"] = _(row["state"])
    return payment._export("Payment Entry", rows, selected, {k: _(label) for k, label in fields.items()})
