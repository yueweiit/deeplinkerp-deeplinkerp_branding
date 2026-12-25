"""The purchasing worklist projects native documents. Only submitted invoices contribute to AP."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import re
from html import unescape

import frappe
from frappe import _

from . import purchase_document_actions as actions
from . import purchase_payment_service as service
from .purchase_reversal_progress import projection
from .unified_purchase_service import _require_export_permission

ORDER, RECEIPT, INVOICE = "Purchase Order", "Purchase Receipt", "Purchase Invoice"
LABELS = {
    "name": "单据编号", "stage": "付款状态", "company": "公司", "supplier": "供应商",
    "posting_date": "业务日期", "due_date": "到期日", "bill_no": "供应商发票号", "status": "单据状态",
    "order_total": "订单金额", "advance_paid": "累计预付款", "advance_open": "未核销预付款", "grand_total": "应付原币金额",
    "total": "应付金额", "settled": "已付 / 核销", "outstanding": "未付余额", "currency": "币种",
    "orders": "来源采购订单", "receipts": "关联采购入库", "materials": "物料", "purchase_type": "采购类型",
}
ORDER_FIELDS = {"transaction_date", "grand_total", "rounded_total", "advance_paid", "party_account_currency",
                "per_billed", "per_received"}
BASE_FIELDS = {"name", "modified", "supplier", "company", "currency", "status", "docstatus"}
STAGES = {"advance": "订单预付", "invoice": "待建应付", "edit": "应付草稿", "pay": "待付款",
          "settled": "已结清", "history": "历史单据", "draft": "订单草稿", "hold": "暂停付款",
          "receipt": "采购入库", "closed": "已关闭", "ordered": "已订货"}


@frappe.whitelist()
def worklist(scope="todo", company=None, supplier=None, search=None, from_date=None, to_date=None,
             start=0, page_length=100, order_by=None, export_format=None, columns=None, purchase_type=None):
    if not frappe.has_permission("Payment Entry", "read"):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    if scope not in ("todo", "all") or (purchase_type and purchase_type not in service.PURCHASE_TYPES):
        frappe.throw(_("Invalid filter"))
    start, page_length = service._pagination(start, page_length)
    filters = {k: v for k, v in (("company", company), ("supplier", supplier)) if v}
    reader = service._RecordReader()
    token = service._record_reader.set(reader)
    try:
        invoice_rows = service._get_purchase_payables(company, supplier, None, None, None, 0, 100,
                                                     all_rows=True)
        rows = list(_invoice_rows(invoice_rows, reader))
        if frappe.has_permission(RECEIPT, "read"):
            rows.extend(_receipt_rows(filters, invoice_rows))
        if frappe.has_permission(ORDER, "read"):
            rows.extend(_order_rows(filters, invoice_rows))
        query = str(search or "").strip().casefold()
        rows = [r for r in rows if (not from_date or str(r["posting_date"]) >= str(from_date))
                and (not to_date or str(r["posting_date"]) <= str(to_date))
                and (not query or any(query in str(v or "").casefold() for v in
                     (r["name"], r["supplier"], r.get("bill_no"), *(r.get("orders") or []), *(r.get("receipts") or []))))]
        if purchase_type:
            _categories(rows)
            rows = [row for row in rows if row["purchase_kind"] == purchase_type]
        counts = {"all": len(rows), "todo": sum(bool(r["action"] or r.get("order_todo")) for r in rows)}
        if scope == "todo":
            rows = [r for r in rows if r["action"] or r.get("order_todo")]
        field, _space, direction = (order_by or "posting_date desc").partition(" ")
        if field not in {"posting_date", "name", "company", "supplier", "stage", "due_date", "status"} or direction not in ("asc","desc"):
            frappe.throw(_("Invalid sort order"))
        rows.sort(key=lambda r: (str(r.get(field) or ""), r["name"], r["stage"]), reverse=direction == "desc")
        page = rows if export_format else rows[start:start + page_length]
        if not purchase_type:
            _categories(page)
        if export_format:
            return _export(page, columns, export_format)
        return {"rows": page, "total_count": len(rows), "counts": counts,
                "totals": _totals(rows)}
    finally:
        service._record_reader.reset(token)


def _categories(rows):
    categories = service._order_categories({n for r in rows if r["doctype"] != INVOICE for n in r["orders"]})
    for row in rows:
        if row["doctype"] == INVOICE:
            continue
        row["purchase_kind"] = service.purchase_kind(row["orders"], categories)
        row["purchase_type"] = _(service.PURCHASE_TYPES.get(row["purchase_kind"], "其他采购"))


def _carried(names):
    from .procurement_settlement import CONTRACT, enabled
    return set(frappe.get_all(CONTRACT, filters={"source_kind":ORDER, "source_name":["in",sorted(set(names))],
        "history":["like","%carry_advance%"]}, pluck="source_name")) if names and enabled() else set()


def _invoice_rows(invoices, reader):
    carried = _carried([name for r in invoices for name in r.get("orders", [])])
    plans = _trade_plans([r["orders"][0] for r in invoices if len(r.get("orders") or []) == 1
                          and r.get("purchase_kind") == "Trade" and not r.get("warnings")])
    for row in invoices:
        doc = reader.doc(INVOICE, row["name"])
        status = row["docstatus"]
        kind = "history"
        action = None
        if status == 0:
            kind = "edit"
            if not row["warnings"] and doc.has_permission("write"):
                action = kind
        elif status == 1 and not row["is_return"]:
            kind = "hold" if row.get("blocked") else "pay" if row["outstanding"] > 0 else "settled"
            from .procurement_project_control import retained
            if kind == "pay" and retained(doc) >= row["outstanding"]:
                kind = "hold"
            if kind == "pay" and row["can_pay"]:
                action = kind
        from .procurement_contracts import missing
        from .procurement_invoice import payment_hold
        if kind == "pay" and payment_hold(doc.name):
            kind, action = "hold", None
        if kind == "pay" and carried.intersection(row["orders"]):
            try:
                with service._quiet_link_errors():
                    limit = {"outstanding":row["outstanding"]}
                    _offset_invoice(doc, [service._read(ORDER, n) for n in row["orders"]], limit)
                    row = dict(row, payable_now=limit["outstanding"])
                    if not limit["outstanding"]:
                        kind, action = "hold", None
            except (frappe.PermissionError, frappe.ValidationError):
                kind, action = "hold", None
        blocked = kind == "pay" and missing([r.purchase_order for r in doc.items if r.purchase_order])
        if kind == "pay" and len(row["orders"]) == 1 and row["orders"][0] in plans and not row.get("warnings"):
            order = row["orders"][0]
            # Cashier registration of a BU order must go through supplier payment approval.
            from .procurement_settlement import ACCEPTANCE, enabled
            if enabled() and frappe.db.exists(ACCEPTANCE, {"invoice":doc.name, "purchase_order":order, "status":"Approved"}):
                yield {**row, "doctype": INVOICE, "stage": STAGES[kind], "action": None, "order_todo": True,
                       "invoice_order": order, "stamp_missing": bool(blocked), "modified": str(doc.modified),
                       "currency": row.get("currency") or doc.currency}
                continue
        yield {**row, "doctype": INVOICE, "stage": _("待补盖章合同") if blocked else STAGES[kind],
               "action": None if blocked else action, "modified": str(doc.modified),
               "currency": row.get("currency") or doc.currency}


def _list(doctype, filters, fields):
    fields = BASE_FIELDS | fields
    if not service.can_read_fields(doctype, fields):
        return []
    return frappe.get_list(doctype, filters=filters, fields=sorted(fields), order_by="name", limit_page_length=0)


def _receipt_rows(filters, invoices):
    existing = {n for row in invoices if row["docstatus"] == 0 for n in row["receipts"]}
    can_invoice = frappe.has_permission(INVOICE, "create")
    candidates = _list(RECEIPT, filters, {"posting_date", "per_billed", "is_return"})
    reader = service._record_reader.get()
    reader.preload(RECEIPT, {r.name for r in candidates})
    reader.preload("Company", {r.company for r in candidates})
    reader.preload(ORDER, {item.purchase_order for r in candidates if (doc := reader.docs.get((RECEIPT, r.name)))
                           for item in doc.items if item.purchase_order})
    for r in candidates:
        action = None
        try:
            with service._quiet_link_errors():
                doc = service._read(RECEIPT, r.name)
                warnings = []
                orders = service._source_links(doc, ORDER, "purchase_order", warnings)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            continue
        if r.docstatus == 1 and not r.is_return and r.status != "Closed" and (r.per_billed or 0) < 100:
            if not warnings and can_invoice and r.name not in existing:
                chain = service.get_purchase_chain(RECEIPT, r.name, include_payments=False)
                if chain["can_create_invoice"]:
                    action = "invoice"
        yield {**r, "doctype": RECEIPT, "stage": STAGES[action or "receipt"], "action": action,
               "receipts": [r.name], "orders": orders, "modified": str(r.modified)}


def _trade_plans(names):
    # Project only declared terms for already readable orders, never bids or the full payload.
    if not names or not frappe.db.exists("DocType", "DLP Sourcing Order"):
        return {}
    return {name: frappe.parse_json(plan) for name, plan in frappe.db.sql("""
        SELECT l.purchase_order, JSON_EXTRACT(r.payload, '$.trade_payment')
        FROM `tabDLP Sourcing Order` l JOIN `tabDLP Sourcing Request` r ON r.name = l.parent
        WHERE l.purchase_order IN %(names)s AND r.source_type = 'Manual'
        AND JSON_UNQUOTE(JSON_EXTRACT(r.payload, '$.purchase_type')) = 'Trade'
        AND JSON_EXTRACT(r.payload, '$.trade_payment') IS NOT NULL
    """, {"names": names})}


def _trade_stage(base, plan, held, scope):
    from . import operation_orders as orders
    from .bu_procurement import trade_label
    from .operations import _text
    from .procurement_contracts import missing
    name = base["name"]
    base.update(action=None, trade_label=trade_label(plan), order_todo=True)
    if base["docstatus"] == 0:
        return dict(base, stage=STAGES["draft"])
    if base["company"] not in scope.companies.values():
        return dict(base, stage=_text("请核对付款公司", "Verifica la empresa pagadora"))
    try:
        orders._readable_fields()
        row = orders._read(name, held[name])
    except (frappe.PermissionError, frappe.ValidationError):
        frappe.clear_messages()
        return dict(base, stage=_text("请核对采购订单", "Revisa la orden"))
    if row["blocked"]:
        return dict(base, stage=row["blocked"])
    offer = row["trade"]
    base.update(order_total=row["total"]/100, order_paid=row["paid"]/100, order_pending=row["pending"]/100,
                order_available=offer["available"]/100, order_suggested=offer["suggested"]/100)
    if not offer["available"]:
        if row["pending"]:
            return dict(base, stage=_text("付款申请中", "Pago en trámite"))
        return dict(base, stage=_text("已付清", "Pagada") if row["paid"] >= row["total"]
                    else _text("暂无可预付金额", "Sin anticipo disponible"), order_todo=False)
    return dict(base, stage=STAGES["advance"], request_advance=True, stamp_missing=bool(missing([name])))


def _order_rows(filters, invoices):
    draft_orders = {n for r in invoices if r["docstatus"] == 0 for n in r["orders"]}
    can_pay = (frappe.has_permission("Payment Entry", "create")
               and service.can_read_fields(ORDER, {"terms", "items", "payment_schedule", "base_grand_total", "base_rounded_total"})
               and service.can_read_fields("Payment Schedule", {"payment_term", "payment_amount"}, ORDER))
    can_invoice = frappe.has_permission(INVOICE, "create")
    from .procurement_subcontract_control import BATCH, ORDER as PROCESSING_ORDER
    candidates = _list(ORDER, filters, ORDER_FIELDS)
    carried = _carried([r.name for r in candidates])
    plans = _trade_plans([r.name for r in candidates])
    if plans:
        from . import operation_orders as orders
        scope = orders.op._scope()
        held = orders._reservations()
    processing = set(frappe.get_all(PROCESSING_ORDER, filters={"purchase_order": ["in", [r.name for r in candidates]],
        BATCH: ["is", "set"], "docstatus": ["<", 2]}, pluck="purchase_order")) if (
            candidates and frappe.get_meta(PROCESSING_ORDER).has_field(BATCH)) else set()
    for r in candidates:
        base = {"doctype": ORDER, "name": r.name, "supplier": r.supplier, "company": r.company,
                "currency": r.currency, "docstatus": r.docstatus, "status": r.status, "posting_date": r.transaction_date,
                "order_total": r.grand_total, "advance_paid": r.advance_paid or 0,
                "advance_currency": r.party_account_currency or r.currency, "advance_open": 0, "orders": [r.name], "receipts": [],
                "modified": str(r.modified)}
        if r.advance_paid:
            base["advance_open"] = float(open_advance(service._read(ORDER, r.name)))
        position = None
        if r.name in carried and r.docstatus == 1:
            try:
                with service._quiet_link_errors():
                    position = cashier_position(service._read(ORDER, r.name))
                    base["cashier"] = position["summary"]
            except (frappe.PermissionError, frappe.ValidationError):
                yield dict(base, stage=STAGES["hold"], action=None)
                continue
        kinds = []
        if r.name in plans:
            from .bu_procurement import trade_label
            base["trade_label"] = trade_label(plans[r.name])
        if r.name in plans and r.name not in processing and r.docstatus == 0:
            yield _trade_stage(base, plans[r.name], held, scope)
            continue
        if r.docstatus == 1 and r.status not in ("Closed", "Completed", "On Hold", "Cancelled") and (r.per_billed or 0) < 100:
            # This row is the order commitment. Only finance-confirmed invoices count towards AP.
            doc = service._read(ORDER, r.name)
            progress = projection(doc)
            if r.name not in processing and not service.order_execution_reason(doc) and not (progress and progress["stage"] != "completed"):
                if r.name in plans:
                    yield _trade_stage(base, plans[r.name], held, scope)
                    continue
                if can_pay:
                    balance = advance_balance(doc, base["advance_open"], position=position)
                    base["advance_currency"] = balance["currency"]
                    if balance["outstanding"] > 0:
                        kinds.append("advance")
                if can_invoice and r.name not in draft_orders and _service_order(doc) and actions._invoice_capability(doc)[0]:
                    kinds.append("invoice")
        if kinds:
            for kind in kinds:
                from .procurement_contracts import missing
                blocked = kind == "advance" and missing([r.name])
                yield {**base, "stage": _("待补盖章合同") if blocked else STAGES[kind], "action": None if blocked else kind}
        else:
            kind = "draft" if r.docstatus == 0 else "closed" if r.status == "Closed" else "ordered" if r.docstatus == 1 else "history"
            yield {**base, "stage": STAGES[kind], "action": None}


def _service_order(doc):
    codes = {i.item_code for i in doc.items}
    if not codes or None in codes or not frappe.has_permission("Item", "read"):
        return False
    return service.can_read_fields("Item", {"is_stock_item", "is_fixed_asset"}) and set(frappe.get_list(
        "Item", filters={"name": ["in", sorted(codes)], "is_stock_item": 0, "is_fixed_asset": 0},
        pluck="name", limit_page_length=0)) == codes


def open_advance(order, *, lock=False):
    if not order.advance_paid and not lock:
        return Decimal(0)
    from erpnext.accounts.party import get_party_account
    # ERPNext keeps the cumulative advance on the PO after it has been allocated to a PI.
    invoice = frappe.new_doc(INVOICE)
    invoice.company, invoice.supplier, invoice.currency = order.company, order.supplier, order.currency
    invoice.credit_to = get_party_account("Supplier", order.supplier, order.company)
    invoice.append("items", {"purchase_order": order.name})
    entries = invoice.get_advance_entries(include_unallocated=False)
    if lock:
        # ERPNext reads a snapshot. A second worker may have waited on the PO while a payment committed.
        from .operations import _check
        current = {}
        for kind, child, field, filters in (
            ("Payment Entry", "Payment Entry Reference", "allocated_amount", {"reference_doctype": ORDER}),
            ("Journal Entry", "Journal Entry Account", "debit_in_account_currency",
             {"reference_type": ORDER, "party_type": "Supplier", "party": order.supplier}),
        ):
            rows = frappe.db.get_values(child, dict(filters, reference_name=order.name, docstatus=1),
                                        ["name", field], for_update=True, order_by="name")
            current.update({(kind, key): service.amount(value) for key, value in rows if value})
        _check(current == {(r.reference_type, r.reference_row): service.amount(r.amount) for r in entries if r.amount},
               "订单预付款记录有变化，请刷新并核对往来科目。", "Actualiza y verifica los anticipos y la cuenta del proveedor.")
    return sum((service.amount(entry.amount) for entry in entries), Decimal(0))


def unbilled_amount(order, currency, total):
    if not order.per_billed:
        return total
    if order.per_billed >= 100:
        return Decimal(0)
    # Percent billed is net-of-tax. Use actual native bills when their whole gross belongs to this PO.
    names = service._invoice_names(ORDER, order.name)
    remaining = total
    billed = False
    for name in names:
        with service._quiet_link_errors():
            try:
                invoice = service._read(INVOICE, name, service.PI_FIELDS)
            except (frappe.PermissionError, frappe.DoesNotExistError):
                return Decimal(0)
        if invoice.docstatus != 1:
            continue
        if invoice.company != order.company or invoice.supplier != order.supplier or any(row.purchase_order != order.name for row in invoice.items):
            return Decimal(0)
        bill = (invoice.rounded_total or invoice.grand_total) if currency == invoice.currency else (
            (invoice.base_rounded_total or invoice.base_grand_total) if currency == frappe.get_cached_value("Company",order.company,"default_currency") else None)
        if bill is None:
            return Decimal(0)
        remaining -= service.amount(bill)
        billed = True
    return max(Decimal(0), remaining) if billed else Decimal(0)


def is_deposit(name):
    # A term name is a label, not a contract parser. Unrecognised/negated terms stay manual.
    return bool(re.fullmatch(r"(?:\d+(?:[.,]\d+)?\s*%\s*[-:/]?\s*)?(?:预付(?:款)?|定金|订金|advance(?: payment)?|deposit|down payment|anticipo)(?:\s*[-:/]?\s*\d+(?:[.,]\d+)?\s*%)?",
                             str(name or "").strip(), re.I))


def contract_deposit(text, currency, gross):
    """Recognise a single explicit deposit clause on the signed order or bound approval."""
    from frappe.utils import strip_html
    if not isinstance(text, str) or not text.strip():
        return None
    clause = unescape(strip_html(text)).strip().strip(".。").strip()
    marker = r"(?:预付(?:款)?|定金|订金|advance(?: payment)?|deposit|down payment|anticipo(?: del)?)"
    number = r"(\d+(?:[.,]\d+)?)"
    match = re.fullmatch(marker + r"\s*[:：-]?\s*" + number + r"\s*[%％]", clause, re.I)
    if not match:
        match = re.fullmatch(number + r"\s*[%％]\s*(?:de\s+)?" + marker, clause, re.I)
    if match:
        pct = Decimal(match[1].replace(",", "."))
        if 0 < pct <= 100:
            return gross * pct / 100
        return None
    unit = re.escape(currency)
    amount = r"(\d+(?:\.\d{1,2})?)"
    match = re.fullmatch(marker + r"\s*[:：-]?\s*(?:" + unit + r"\s*" + amount + "|" + amount + r"\s*" + unit + ")", clause, re.I)
    if match:
        fixed = Decimal(match[1] or match[2])
        if 0 < fixed <= gross:
            return fixed
    return None


def _agreed_deposit(doc):
    gross = service.amount(doc.grand_total)
    schedule = sum((service.amount(row.payment_amount) for row in doc.payment_schedule
                    if is_deposit(row.payment_term)), Decimal(0))
    if schedule:
        return schedule
    agreed = contract_deposit(doc.get("terms"), doc.currency, gross)
    if (agreed is not None or not doc.get("custom_oa_purchase_expense")
            or not service.can_read_fields(ORDER, {"custom_oa_purchase_expense"})):
        return agreed
    from . import purchase_source_service as source
    if not frappe.has_permission(source.DOCTYPE, "read") or not service.can_read_fields(
            source.DOCTYPE, {"purchase_order", "target_company", source.BOUND_FIELD, source.SOURCE_FIELD}):
        return None
    if not frappe.db.exists(source.DOCTYPE, doc.custom_oa_purchase_expense):
        return None
    oa = frappe.get_doc(source.DOCTYPE, doc.custom_oa_purchase_expense)
    if not oa.has_permission("read") or (oa.purchase_order, oa.target_company) != (doc.name, doc.company):
        return None
    approval = source._json(oa.get(source.SOURCE_FIELD)) or {}
    if not approval.get("eligible") or not oa.get(source.BOUND_FIELD) or approval.get("version") != oa.get(source.BOUND_FIELD):
        return None
    if (approval.get("supplier") or approval.get("payee"), approval.get("currency")) != (doc.supplier, doc.currency):
        return None
    return contract_deposit(approval.get("original_fields", {}).get("payment_terms"), doc.currency, gross)


def _money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _private_journal(order, invoice_names, ref, amount):
    """Only a specifically referenced non-cash supplier journal can replace the opening credit."""
    from .operations import _check
    keys = frappe.get_all("Journal Entry", filters={"company":order.company, "docstatus":1,
        "cheque_no":ref}, pluck="name")
    if not keys:
        for kind, names in ((ORDER, [order.name]), (INVOICE, sorted(invoice_names))):
            if names:
                _check(not frappe.db.exists("Journal Entry Account", {"reference_type":kind,
                    "reference_name":["in",names], "docstatus":1, "party_type":"Supplier", "party":order.supplier,
                    "debit_in_account_currency":[">",0]}),
                    "有其他供应商凭证，请先核对历史定金。", "Revisa el anticipo y las pólizas del proveedor.")
        return False
    _check(len(keys) == 1 and _is_private_posting(frappe.get_doc("Journal Entry", keys[0]), order,
        invoice_names, ref, amount), "请核对私户定金的入账凭证。", "Verifica el asiento del anticipo.")
    return True


def _is_private_posting(doc, order, invoices, ref, amount):
    if (doc.doctype != "Journal Entry" or doc.company != order.company or doc.cheque_no != ref
            or doc.voucher_type != "Journal Entry" or doc.is_opening == "Yes"):
        return False
    if any(frappe.get_cached_value("Account", r.account, "account_type") in ("Cash", "Bank") for r in doc.accounts):
        return False
    rows = [r for r in doc.accounts if r.party_type == "Supplier" and r.party == order.supplier and
            ((r.reference_type == ORDER and r.reference_name == order.name) or
             (r.reference_type == INVOICE and r.reference_name in invoices))]
    return bool(rows and all(r.account_currency == (order.party_account_currency or order.currency)
                and r.debit_in_account_currency > 0 for r in rows)
                and sum(service.amount(r.debit_in_account_currency) for r in rows) == amount)


def cashier_position(order, *, lock=False, credit=None):
    """Allocate a verified private payment once, oldest posted bill first. Never alter GL outstanding."""
    from .procurement_settlement import carried_advance
    from .procurement_contracts import basis, _order_value
    from .operations import _check
    credit = credit or carried_advance(order.name, lock=lock)
    if not credit:
        return
    _check(credit["basis"] == basis(order), "订单有变动，请复核历史定金。", "Revisa el anticipo de la orden modificada.")
    gross = _order_value(order)
    paid = Decimal(credit["paid"]) / 100
    currency = order.party_account_currency or order.currency
    base = currency != order.currency
    _check(not base or currency == frappe.get_cached_value("Company", order.company, "default_currency"))
    rate = service.amount(order.conversion_rate) if base else Decimal(1)
    _check(rate > 0)
    ref = "CN-CASHIER-" + str(credit["ref"])
    names = set(frappe.db.get_values(INVOICE+" Item", {"docstatus":1,"purchase_order":order.name},
                                    "parent", pluck=True, for_update=lock))
    booked = _private_journal(order, names, ref, _money(paid * rate))
    left = Decimal(0) if booked else paid
    unbilled, unpaid, shares = gross, Decimal(0), {}
    bills = frappe.db.get_values(INVOICE, {"name":["in",sorted(names)],"docstatus":1}, "name",
                                 pluck=True, for_update=lock, order_by="creation asc, name asc") if names else []
    for name in bills:
        bill = frappe.get_doc(INVOICE, name, for_update=lock)
        _check(not bill.is_return and (bill.company, bill.supplier, bill.currency, bill.party_account_currency)
               == (order.company, order.supplier, order.currency, currency)
               and all(i.purchase_order == order.name for i in bill.items),
               "退货或跨单应付请先核对历史定金。", "Concilia el anticipo antes de pagar devoluciones o facturas compartidas.")
        value = _order_value(bill)
        total = service.amount(service.invoice_balance(bill)["total"])
        _check(total > 0 and value > 0)
        # Only the amount still open can absorb a credit. ERP may have applied another advance.
        balance = service.amount(bill.outstanding_amount)
        _check(0 <= balance <= total)
        outstanding = _money(balance * value / total)
        part = min(left, outstanding)
        shares[name] = _money(part * total / value)
        left -= part
        unbilled -= value
        unpaid += outstanding - part
    _check(unbilled >= 0, "请核对超订单应付。", "Revisa el exceso facturado.")
    native_open = open_advance(order, lock=lock)
    # Never subtract MXN bills at a different FX rate from the MXN order. Work in PO currency.
    due = unpaid + unbilled - left - native_open / rate
    _check(not booked or _money(due) <= gross - paid,
           "请先核对定金入账及核销金额。", "Verifica el registro y la aplicación del anticipo.")
    prepay = max(Decimal(0), _money((unbilled - left) * rate) - native_open)
    summary = dict(ref=credit["ref"], date=credit["date"], amount=float(paid), booked=booked,
                   remaining=float(max(0, _money(due))), currency=order.currency)
    return dict(summary=summary, shares=shares, unbilled=_money(left * rate), ref=ref,
                equivalent=_money(paid * rate), prepay=prepay, native_open=native_open, unit=credit["unit"])


def _offset_invoice(doc, orders, balance):
    for order in orders:
        position = cashier_position(order)
        if position and not position["summary"]["booked"]:
            deduction = position["shares"].get(doc.name)
            if deduction is None or len(orders) != 1:
                frappe.throw(_("请核对订单历史定金。"))
            balance["outstanding"] = float(max(0, service.amount(balance["outstanding"]) - deduction))


def advance_balance(doc, open_amount=None, *, position=None):
    from erpnext.accounts.party import get_party_account_currency
    from frappe.utils import flt
    currency = doc.party_account_currency or get_party_account_currency("Supplier", doc.supplier, doc.company)
    total = service.amount(doc.rounded_total or doc.grand_total) if currency == doc.currency else (
        service.amount(doc.base_rounded_total or doc.base_grand_total) if currency == frappe.get_cached_value(
            "Company", doc.company, "default_currency") else Decimal(0))
    if position:
        available = position["prepay"]
    else:
        outstanding_advance = open_advance(doc) if open_amount is None else service.amount(open_amount)
        available = max(Decimal(0), unbilled_amount(doc, currency, total) - outstanding_advance)
    covered = service.amount(doc.advance_paid)
    if position and not position["summary"]["booked"]:
        covered += position["equivalent"]
    from .procurement_service_contracts import advance_limit
    from .procurement_source_kind import GENERAL_SERVICE
    deposit = advance_limit(doc.name) if any(i.item_code == GENERAL_SERVICE for i in doc.items) else None
    if deposit is None:
        deposit = _agreed_deposit(doc)
    if deposit and currency != doc.currency and doc.grand_total:
        deposit *= total / service.amount(doc.grand_total)
    if deposit is not None:
        available = max(Decimal(0), min(available, deposit - covered))
    if doc.get("custom_retention_percent"):
        # Outstanding advances can only be offset against the released portion of each milestone.
        cap = total * (1 - service.amount(doc.custom_retention_percent) / 100)
        available = max(Decimal(0), min(available, cap - covered))
    suggested = available if deposit else None
    precision = doc.precision("advance_paid")
    return {"currency": currency, "reference_doctype": ORDER, "outstanding": flt(available, precision),
            "suggested": flt(suggested, precision) if suggested else None}


def _totals(rows):
    totals = defaultdict(lambda: defaultdict(Decimal))
    orders = set()
    for row in rows:
        currency = row.get("currency")
        if row["doctype"] == ORDER and row["docstatus"] == 1 and row["name"] not in orders:
            orders.add(row["name"])
            totals[currency]["order_total"] += service.amount(row["order_total"])
            for key in ("advance_paid", "advance_open"):
                totals[row["advance_currency"]][key] += service.amount(row[key])
        elif row["doctype"] == INVOICE and row["docstatus"] == 1 and not row["is_return"]:
            for key in ("total", "settled", "outstanding"):
                totals[currency][key] += service.amount(row.get(key))
    return [{"currency": c, **{k: float(n) for k, n in values.items()}} for c, values in sorted(totals.items())]


def _export(rows, columns, fmt):
    columns = frappe.parse_json(columns) if columns else list(LABELS)
    if fmt != "xlsx" or not isinstance(columns, list) or not columns or any(k not in LABELS for k in columns):
        frappe.throw(_("Invalid export columns"))
    for kind in (ORDER, RECEIPT, INVOICE):
        records = [r for r in rows if r["doctype"] == kind]
        if records:
            _require_export_permission(kind, records)
    from frappe.utils.xlsxutils import make_xlsx
    keys = list(dict.fromkeys([*columns, "currency"]))
    def value(row, key):
        v = row.get(key)
        if key == "materials":
            doc = service._read(row["doctype"], row["name"], {"items"})
            service._require_fields(doc.doctype + " Item", {"item_name"}, doc.doctype)
            v = [i.item_name for i in doc.items]
        if isinstance(v, list):
            v = ", ".join(str(item) for item in v if item)
        if key in ("grand_total","advance_paid","advance_open") and v is not None:
            v = f"{v} {row.get('invoice_currency' if key == 'grand_total' else 'advance_currency') or row['currency']}"
        if isinstance(v, str) and v.lstrip().startswith(("=", "-", "+", "@")):
            return "'" + v
        return v
    data = [[_(LABELS[k]) for k in keys]] + [[value(r, k) for k in keys] for r in rows]
    frappe.response.update({"filename":"Purchase_Payables.xlsx", "filecontent":make_xlsx(data, "Purchasing").getvalue(),
                            "type":"binary"})


def payment_targets(doctype, sources, check_versions, require_create=True):
    from .purchase_source_service import payment_guard
    if doctype not in (ORDER, INVOICE) or (require_create and not frappe.has_permission("Payment Entry", "create")):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    selected = actions._batch_sources(sources)
    targets = []
    for row in selected:
        doc = service._current(doctype, row["name"])
        if check_versions:
            actions._version(doc, row.get("modified"))
        orders = [doc]
        if doctype == ORDER:
            service._require_fields(ORDER, ORDER_FIELDS | {"items","company","supplier","currency","payment_schedule",
                "base_grand_total","base_rounded_total","terms"})
            service._require_fields("Payment Schedule", {"payment_amount","payment_term"}, ORDER)
            balance = advance_balance(doc, position=cashier_position(doc))
        else:
            service._require_fields(INVOICE, service.PI_FIELDS)
            service._require_fields("Purchase Invoice Item", {"purchase_order", "purchase_receipt"}, INVOICE)
            if not service.invoice_payment_eligible(doc):
                frappe.throw(_("应付单未提交、为退货或已暂停付款"))
            warnings = []
            names = set(service._source_links(doc, ORDER, "purchase_order", warnings))
            receipts = service._source_links(doc, RECEIPT, "purchase_receipt", warnings)
            if frappe.conf.get("procurement_settlement_start"):
                from .procurement_invoice import payment_hold
                payment_hold(doc.name, enforce=require_create)
            managed = frappe.conf.get("procurement_settlement_start") and frappe.db.exists(
                "DLP Purchase Acceptance", {"invoice":doc.name, "status":"Approved"})
            for name in receipts:
                receipt = service._source(RECEIPT, name)
                service._require_fields("Purchase Receipt Item", {"purchase_order"}, RECEIPT)
                if receipt.docstatus != 1 or receipt.is_return:
                    frappe.throw(service.LINK_WARNING)
                if not managed:
                    names.update(service._source_links(receipt, ORDER, "purchase_order", warnings))
            if warnings or not (names or receipts):
                frappe.throw(service.LINK_WARNING)
            orders = [service._source(ORDER, name) for name in sorted(names)]
            from .procurement_project_control import retained
            balance = service.invoice_balance(doc)
            balance["outstanding"] = max(0, balance["outstanding"] - retained(doc))
            _offset_invoice(doc, orders, balance)
            if any(open_advance(order) > 0 for order in orders):
                frappe.throw(_("请先将订单预付款核销到应付单，再付剩余金额。"))
        if require_create and frappe.conf.get("procurement_settlement_start"):
            from .procurement_contracts import missing
            from .operation_orders import guard_native
            guard_native({order.name for order in orders})
            missing([order.name for order in orders], enforce=True)
        for order in orders:
            reason = service.order_execution_reason(order, allow_completed_invoice_payment=doctype == INVOICE,
                                                    allow_closed_invoice_payment=doctype == INVOICE)
            rev = projection(order)
            if reason or rev and rev["stage"] != "completed":
                frappe.throw(_(reason or "采购冲销未完成，相关操作暂缓办理"))
            payment_guard(order)
        rev = projection(doc)
        if rev and rev["stage"] != "completed":
            frappe.throw(_("采购冲销未完成，相关操作暂缓办理"))
        if service.amount(balance["outstanding"]) <= 0:
            frappe.throw(_("没有可办理的余额，请刷新。"))
        targets.append((doc, balance))
    if len({(d.company, d.supplier, b["currency"]) for d, b in targets}) != 1:
        frappe.throw(_("合并付款要求同公司、供应商和币种"))
    return {"sources": [doc for doc, _ in targets], "targets": targets}


def _draft_terms(doc):
    # Separate records with supporting evidence or a workflow even if their amounts agree.
    from frappe.model.workflow import get_workflow_name

    related = {"attached_to_doctype": doc.doctype, "attached_to_name": doc.name}
    if (get_workflow_name(doc.doctype) or frappe.db.exists("File", related)
            or frappe.db.exists("Comment", {"reference_doctype": doc.doctype, "reference_name": doc.name,
                                            "comment_type": "Comment"})):
        return doc.name
    values = doc.as_dict()
    identity = ("name", "creation", "modified")
    for key in identity:
        values.pop(key, None)
    for field in doc.meta.get_table_fields():
        for child in values.get(field.fieldname) or []:
            for key in (*identity, "parent"):
                child.pop(key, None)
    return frappe.as_json(values)


def payment_drafts(doctype, names, company, supplier):
    service._require_fields("Payment Entry", {"posting_date", "paid_from", "paid_amount", "paid_from_account_currency",
                                              "company", "party", "references"})
    service._require_fields("Payment Entry Reference", {"reference_name", "reference_doctype", "allocated_amount"}, "Payment Entry")
    candidates = frappe.get_list("Payment Entry", filters=[
        ["Payment Entry", "docstatus", "=", 0], ["Payment Entry", "payment_type", "=", "Pay"],
        ["Payment Entry", "company", "=", company], ["Payment Entry", "party", "=", supplier],
        ["Payment Entry", "party_type", "=", "Supplier"],
        ["Payment Entry Reference", "reference_doctype", "=", doctype],
        ["Payment Entry Reference", "reference_name", "in", names]],
        fields=["name", "creation"], distinct=True, order_by="creation desc, name desc", limit_page_length=0)
    result, comparable = [], {}
    reference_visible = service.can_read_fields("Payment Entry", {"reference_no"})
    for candidate in candidates:
        doc = service._read("Payment Entry", candidate.name)
        refs = [r for r in doc.references if r.allocated_amount]
        # A draft can also cover other invoices. Do not offer it as payment for this selection.
        exact = bool(refs) and all(r.reference_doctype == doctype and r.reference_name in names for r in refs)
        reason = "" if exact else "含其他单据"
        account = None
        with service._quiet_link_errors():
            try:
                account = service._bank_account(doc.paid_from, doc.company, doc.paid_from_account_currency).name
            except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError):
                exact = False
                reason = "付款账户不可用"
        # The group is display-only. Every draft keeps its own identity and version checks.
        group = comparable.setdefault(_draft_terms(doc), doc.name) if exact and len(candidates) > 1 else doc.name
        result.append({"name": doc.name, "posting_date": doc.posting_date, "bank_account":account,
                      "terms_group": group, "created": str(doc.creation), "created_by": doc.owner,
                      "reference_no": doc.reference_no if reference_visible else None,
                      "amount":doc.paid_amount, "currency":doc.paid_from_account_currency, "eligible":exact, "reason":reason,
                      "references": sorted({r.reference_name for r in refs if r.reference_doctype == doctype and r.reference_name in names})})
    return result
