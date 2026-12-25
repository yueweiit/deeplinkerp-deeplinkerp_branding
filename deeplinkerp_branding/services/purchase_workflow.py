"""Read the native procurement chain and orders for an international shipment."""

import frappe
from frappe import _
from frappe.model import get_permitted_fields

from . import purchase_payment_service as payment
from .purchase_document_actions import (
    SHIPMENT_WAREHOUSE_PERMISSION,
    can_use_receiving_warehouse,
    receipt_shipment_references,
)
from .purchase_source_contract import PENDING_SUPPLIERS
from .unified_purchase_service import _readable_oa_documents, contains_pattern, visible_order_approvals

ORDER = "Purchase Order"
RECEIPT = "Purchase Receipt"
INVOICE = "Purchase Invoice"
SHIPMENT_LIMIT = 100


@frappe.whitelist(methods=["GET"])
def get_original_approval(corp_id: str, process_instance_id: str, number: str) -> dict:
    """Read a verified original within Approval Center or the user's permitted OA purchase archive."""
    from . import purchase_source_service as ps

    identity = {"corp_id": corp_id, "process_instance_id": process_instance_id}
    if not number or len(number) > 180 or not ps.contract.dingtalk_approval_url(process_instance_id, identity=identity):
        return {}
    with payment._quiet_link_errors():
        if frappe.db.exists("Page", "dingtalk-approvals") and "overseas_costing" in frappe.get_installed_apps():
            try:
                from overseas_costing.services.approval_center_access import get_access
                from overseas_costing.services.approval_center_details import get_approval
                access = get_access()
                if access["corp_id"] == corp_id and (access["is_manager"] or access["binding_state"] == "ready"):
                    approval = get_approval(process_instance_id)
                    if str(approval.get("approval_no")) != number:
                        return {}
                    approval.pop("dingtalk", None)
                    return {"approval": approval}
            except (frappe.PermissionError, frappe.DoesNotExistError):
                pass
            except Exception:
                # Archive/network failure must neither widen access nor break the ERP detail page.
                frappe.logger("procurement").warning("DingTalk approval unavailable. Checking the local purchase archive.")
        try:
            if not frappe.has_permission(ps.DOCTYPE, "read"):
                return {}
            names = frappe.get_list(ps.DOCTYPE, filters={ps.SOURCE_ID_FIELD: ps.contract.oa.application_id(identity)},
                                    pluck="name", limit_page_length=2)
            if len(names) != 1:
                return {}
            doc = ps._source(names[0])
            source = ps._json(doc.get(ps.SOURCE_FIELD))
            if source.get("oa_identity") != identity or str(source.get("business_id")) != number:
                return {}
        except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError):
            return {}
    fields = ("business_id", "apply_date", "originator_user_name", "description", "currency",
              "requested_amount", "schedule_date", "department", "updated_at")
    columns = ("item_code", "item_name", "specification", "qty", "uom", "rate", "amount")
    snapshot = {k: source.get(k) for k in fields}
    snapshot["items"] = [{k: row.get(k) for k in columns} for row in source.get("items") or []]
    snapshot["company"] = ps._confirmed_company(doc)
    snapshot["state"] = ps.contract.oa.approval_state(source.get("status"), source.get("result"))
    snapshot["filenames"] = _original_filenames(source.get("attachments"))
    return {"archive": snapshot}


def _original_filenames(raw):
    # Raw DingTalk metadata may contain private links. Do not expose IDs, previews or access URLs.
    if isinstance(raw, str):
        try:
            raw = frappe.parse_json(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    return [r["fileName"] for r in raw if isinstance(r, dict) and isinstance(r.get("fileName"), str)]


@frappe.whitelist(methods=["GET"])
def get_document_flow(doctype: str, name: str) -> dict:
    """Project existing links without creating or updating procurement records."""
    if doctype == INVOICE:
        return _invoice_flow(name)
    chain = payment.get_purchase_chain(doctype, name, include_payments=False)
    if doctype == ORDER:
        order = payment._source(ORDER, name)
        chain["approvals"] = visible_order_approvals(order)
        chain["receipts"] = _order_receipts(order)
        chain["supplier_pending"] = order.supplier in PENDING_SUPPLIERS
    elif payment.can_read_fields(RECEIPT, {"remarks"}):
        references = receipt_shipment_references(payment._source(RECEIPT, name).remarks)
        chain["shipment_reference"] = next(iter(references)) if len(references) == 1 else None
    return chain


@frappe.whitelist(methods=["GET"])
def find_receiving_orders(reference: str = "", order_search: str = "") -> dict:
    """Find exact logistics matches or search order numbers for a manual selection."""
    reference, order_search = reference.strip(), order_search.strip()
    if bool(reference) == bool(order_search) or max(len(reference), len(order_search)) > 140:
        frappe.throw(_("请输入物流编号或采购订单号"))
    if not can_use_receiving_warehouse():
        frappe.throw(_(SHIPMENT_WAREHOUSE_PERMISSION), frappe.PermissionError)
    fields = {"name", "company", "supplier", "supplier_name", "docstatus", "status", "modified", "per_received"}
    payment._require_fields(ORDER, fields)
    filters = {"docstatus": 1}
    if reference:
        or_filters, excluded = _shipment_filters(reference)
        if excluded:
            filters["name"] = ["not in", sorted(excluded)]
    else:
        or_filters = [["name", "like", contains_pattern(order_search)]]
    if not or_filters:
        return {"orders": [], "has_more": False}
    matches = frappe.get_list(ORDER, fields=sorted(fields), filters=filters, or_filters=or_filters,
        order_by="transaction_date desc, name asc", limit_page_length=SHIPMENT_LIMIT + 1)
    can_create = frappe.has_permission(RECEIPT, "create")
    reader = payment._RecordReader()
    token = payment._record_reader.set(reader)
    try:
        reader.preload(ORDER, [row.name for row in matches[:SHIPMENT_LIMIT]])
        reader.preload("Company", {row.company for row in matches[:SHIPMENT_LIMIT]})
        orders = [_receiving_order(row, can_create) for row in matches[:SHIPMENT_LIMIT]]
    finally:
        payment._record_reader.reset(token)
    return {"orders": [row for row in orders if row], "has_more": len(matches) > SHIPMENT_LIMIT}


def _invoice_flow(name):
    doc = payment._read(INVOICE, name, payment.PI_FIELDS)
    payment._require_fields(f"{INVOICE} Item", {"purchase_order", "purchase_receipt"}, INVOICE)
    warnings = []
    orders = payment._source_links(doc, ORDER, "purchase_order", warnings)
    receipts = payment._source_links(doc, RECEIPT, "purchase_receipt", warnings)
    invoice = payment.invoice_balance(doc) if doc.docstatus == 1 else None
    return {"orders": orders, "receipts": receipts, "balance": invoice, "warnings": warnings}


def _order_receipts(order):
    if not frappe.has_permission(RECEIPT, "read") or not payment.can_read_fields(RECEIPT, {"items"}) or not payment.can_read_fields(f"{RECEIPT} Item", {"purchase_order"}, RECEIPT):
        return []
    names = frappe.get_list(RECEIPT, filters=[[f"{RECEIPT} Item", "purchase_order", "=", order.name]],
        pluck="name", distinct=True, limit_page_length=100)
    return [name for name in names
        if payment._related(RECEIPT, name, [], {"company", "supplier"}, order.company, order.supplier)]


def _shipment_filters(reference):
    filters = []
    po_fields = _permitted(ORDER)
    batch = "Overseas Cost Batch"
    batch_fields = _readable_fields(batch)
    batch_names = [reference]
    if "name" in batch_fields:
        identifiers = batch_fields & {"name", "batch_no", "source_approval_no", "waybill_no"}
        matches = frappe.get_list(batch, or_filters=[[field, "=", reference] for field in sorted(identifiers)],
            pluck="name", limit_page_length=2)
        if len(matches) > 1:
            frappe.throw(_("编号对应多个物流批次，请按具体批次号查询或手动选单"))
        batch_names = list(dict.fromkeys([*batch_names, *matches]))
    if "custom_oa_logistics_code" in po_fields:
        filters.append(["custom_oa_logistics_code", "=", reference])
    if "custom_overseas_batch_no" in po_fields:
        filters.append(["custom_overseas_batch_no", "in", batch_names])
    names, excluded = _fulfilment_orders(batch_names)
    names.update(_oa_order_names(reference, po_fields))
    if {"oa_batch", "approval_no", "tracking", "bill", "containers", "stage", "archive"} <= _readable_fields("DLP Shipment"):
        shipments = frappe.get_list("DLP Shipment", fields=["name", "company"], limit_page_length=0,
            filters={"stage": ["not in", ["草稿", "已作废"]], "archive": 0},
            or_filters=[["oa_batch", "in", batch_names]] +
                [[field, "=", reference] for field in ("name", "tracking", "bill", "containers", "approval_no")])
        if shipments and "purchase_order" in _permitted("DLP Shipment Line", "DLP Shipment"):
            names.update(frappe.get_all("DLP Shipment Line", pluck="purchase_order",
                filters={"parent": ["in", [s.name for s in shipments]], "parenttype": "DLP Shipment",
                         "purchase_order": ["is", "set"]}, limit_page_length=0))
    if names:
        filters.append(["name", "in", sorted(names)])
    return filters, excluded


def _oa_order_names(reference, po_fields):
    doctype = "OA Purchase Request"
    fields = {"name", "purchase_order", "target_company"}
    pointer = "custom_oa_purchase_expense"
    if not (fields | {"oa_logistics_code"}) <= _readable_fields(doctype) or pointer not in po_fields:
        return set()
    requests = frappe.get_list(doctype, filters={"oa_logistics_code": reference}, fields=sorted(fields), limit_page_length=0)
    visible = _readable_oa_documents(row.name for row in requests)
    known = {row.name: row for row in requests if row.name in visible and row.target_company}
    if not known:
        return set()
    predicates = [[pointer, "in", sorted(known)]]
    reverse = {}
    for row in known.values():
        if row.purchase_order:
            reverse[row.purchase_order] = None if row.purchase_order in reverse else row
    if reverse:
        predicates.append(["name", "in", sorted(reverse)])
    names = set()
    for order in frappe.get_list(ORDER, or_filters=predicates, fields=["name", "company", pointer], limit_page_length=0):
        direct = order.get(pointer)
        source = known.get(direct) if direct else reverse.get(order.name)
        if source and source.target_company == order.company and source.purchase_order in (None, "", order.name):
            names.add(order.name)
    return names


def _fulfilment_orders(batch_names):
    from . import purchase_fulfilment_service as fulfilment

    if not frappe.db.exists("DocType", fulfilment.DOCTYPE):
        return set(), set()
    rows = frappe.get_all(fulfilment.DOCTYPE, filters={"cost_batch": ["in", batch_names], "active": 1},
        fields=["*"], limit_page_length=0)
    names = set()
    # Never offer the upstream order through a legacy batch field if the shipment goes to its internal order.
    upstream = {row.external_order for row in rows if row.flow_kind == "external_internal"}
    if not {"cost_batch", "flow_kind", "external_order", "internal_order"} <= _readable_fields(fulfilment.DOCTYPE):
        return set(), upstream
    for row in rows:
        with payment._quiet_link_errors():
            try:
                external, internal, _ = fulfilment.authorize_link(frappe.get_doc({"doctype": fulfilment.DOCTYPE, **row}), require_cost=True)
                names.add((internal if row.flow_kind == "external_internal" else external).name)
            except (frappe.DoesNotExistError, frappe.PermissionError, frappe.ValidationError):
                continue
    return names, upstream - names


def _receiving_order(row, can_create):
    from .purchase_reversal_progress import projection

    with payment._quiet_link_errors():
        try:
            order = payment._read(ORDER, row.name)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            return None
        reversal = projection(order)
        rule = payment.receipt_eligibility(order, can_create=can_create,
            reversal_pending=bool(reversal and reversal["stage"] != "completed"))
        reason = rule["reason"] or payment.order_execution_reason(order)
    return {**row, "eligible": not reason, "reason": reason}


def _permitted(doctype, parenttype=None):
    return set(get_permitted_fields(doctype, parenttype=parenttype, permission_type="read", ignore_virtual=True))


def _readable_fields(doctype):
    return _permitted(doctype) if frappe.db.exists("DocType", doctype) and frappe.has_permission(doctype, "read") else set()


