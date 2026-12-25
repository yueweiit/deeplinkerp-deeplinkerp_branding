"""Regional review of archived supplier payments, separate from native payment permissions."""

import json

import frappe
from frappe import _

from . import purchase_cashier_review as cashier
from . import purchase_source_service as source
from .operating_expense_contract import digest
from .purchase_payment_history import OA, PO, _edges, cashier_snapshot, ledger, payment

GROUPS = {"CN": "DLP-CN-Purchase-History-Review", "MX": cashier.MX_REVIEW_GROUP}


def region_of(src, proof, company, execution=None):
    from .operations import COMPANIES

    # A cross-border purchase can be paid locally. Only a matched cashier record overrides the buyer.
    if proof.get("cashier_source_id"):
        return {"china": "CN", "mexico": "MX"}.get(execution, "check")
    region = origin_region(src)
    if company and region and any(n == company and k.startswith(region) for k, n in COMPANIES.items()):
        return region
    return "check"


def origin_region(src):
    value = source.oa.normalized(src.get("region"))
    if value in source.contract.EXECUTION_REGIONS:
        return "CN" if value.startswith(("中国", "china")) else "MX"


def current_region(src, proof, company, snapshot=None):
    execution = None
    if proof.get("cashier_source_id"):
        if snapshot is None:
            snapshot = cashier_snapshot(cashier.datetime.now(cashier.UTC).isoformat())
        found = [i for i in snapshot if i.get("source_type") == "purchase"
                 and str(i["source_id"]) == str(proof["cashier_source_id"]) and source.oa.matches(src, i)]
        cashier._require(len(found) == 1)
        execution = found[0].get("execution_region")
    return region_of(src, proof, company, execution)


class ReviewScope:
    def __init__(self, *, lock=False):
        self.admin = frappe.session.user == "Administrator"
        self.allowed = ledger._load_company_scope(cashier.companies())
        self.regions = {}
        if not self.admin and self.allowed:
            for region, group in GROUPS.items():
                companies = cashier.regional_scope(self.allowed, region, group, lock=lock)
                if companies:
                    self.regions[region] = companies
        self.enabled = bool(self.admin or self.regions)

    def permits(self, region, company, *, unmatched=False):
        return self.admin or (region in self.regions and (unmatched or company in self.regions[region]))

    def supplement(self, candidates, visible):
        # The regional role grants only a projection, not access to OA, native documents or exports.
        known = {d.name for d, *_ in candidates}
        allowed = set().union(*self.regions.values())
        fields = ["name", "purchase_order", "target_company", "custom_purchase_company_confirmed",
                  "process_instance_id", "approval_status", "modified"]
        docs = frappe.db.get_values(OA, {"purchase_order": ["is", "set"],
            "target_company": ["in", sorted(allowed)]}, fields, as_dict=True)
        docs += frappe.db.get_values(OA, {"purchase_order": ["is", "not set"],
            source.EVIDENCE_FIELD: ["like", "%cashier_source_id%"]}, fields, as_dict=True)
        docs = [d for d in docs if d.name not in known]
        names = {d.purchase_order for d in docs if d.purchase_order}
        orders = {o.name: o for o in frappe.db.get_values(PO, {"name": ["in", sorted(names)],
            "company": ["in", sorted(allowed)], "docstatus": 0},
            ["name", "company", "supplier", "currency", "grand_total", "transaction_date", "creation",
             "docstatus", "custom_oa_purchase_expense"], as_dict=True) if ledger.historical_order(o)} if names else {}
        edges = _edges(orders)
        private = ledger._private_oa_fields([d.name for d in docs], [source.SOURCE_FIELD, source.EVIDENCE_FIELD,
                                            source.RECONCILIATION_FIELD, source.BOUND_FIELD])
        for doc in docs:
            entry = ledger._prepare_request(private.get(doc.name, {}))
            src, proof = entry["_source"], entry["_proof"]
            number = src.get("business_id")
            if (not number or src.get("process_instance_id") != doc.process_instance_id
                    or src.get("business_count") != 1 or src.get("instance_count") != 1):
                continue
            order = orders.get(doc.purchase_order)
            if doc.purchase_order:
                if (not order or doc.target_company != order.company or order.custom_oa_purchase_expense != doc.name
                        or any(e["bank"] or e["journal"] or e["order"] != order.name for e in edges[number])):
                    continue
                visible[order.name] = order
            elif not proof.get("cashier_source_id"):
                continue
            doc.delegated = True
            doc.bound_version = entry.get(source.BOUND_FIELD)
            candidates.append((doc, entry, number, {order.name} if order else set(), set(), []))

    def include(self, row, doc, src, proof, supplement, reconciliation, order):
        if row["record_scope"] != "review":
            return not doc.get("delegated")
        region = region_of(src, proof, row["company"], (supplement or {}).get("execution_region"))
        # An unmatched purchase requires both the source region and a verified execution record.
        unmatched = (not row["company"] and not row["orders"] and region == origin_region(src)
                     and bool(supplement and supplement.get("payments") and proof.get("cashier_source_id")))
        permitted = self.permits(region, row["company"], unmatched=unmatched)
        if (self.regions or doc.get("delegated")) and not permitted:
            return False
        if doc.get("delegated"):
            row.update(approval_url=None, limited_review=True)
            row["limited_bound"] = bool(order and doc.purchase_order == order.name
                                        and doc.get("bound_version") == src.get("version"))
        row["review_region"] = region
        if permitted:
            case = reconciliation.get("cashier_case") or {}
            row.update(can_review=True, review_version=version(doc, src, proof, reconciliation),
                       review_note=case.get("note"), review_order=case.get("order"),
                       review_by=case.get("by"), review_at=case.get("at"))
            if row.get("limited_review") and order and not row.get("limited_bound"):
                row["reason"] = "订单关联版本待核"
            elif doc.approval_status != "COMPLETED" or not src.get("eligible"):
                row["reason"] = "原申请未通过"
            elif case.get("order") and row["orders"] and row["orders"] != [case["order"]]:
                row["reason"] = "核对关联与正式订单不一致"
            elif case.get("open"):
                row["reason"] = "差异待处理"
            elif case.get("order") and not row["orders"]:
                row["reason"] = "已关联待复核"
        return True


def version(doc, src, proof, review):
    return digest([doc.name, str(doc.modified), doc.purchase_order, doc.target_company, doc.approval_status,
                   src.get("version"), proof.get("version"), review])


def _review(name, expected):
    result = payment.get_payment_records(record_scope="review", search=name, page_length=2500)
    row = next((r for r in result["rows"] if r["name"] == name and r.get("can_review")), None)
    cashier._require(row and row["review_version"] == expected)
    return row


def _case_file(row):
    doc = frappe.db.get_value(OA, row["name"], [source.SOURCE_FIELD, "process_instance_id"], as_dict=True)
    src = source._json(doc[source.SOURCE_FIELD])
    cashier._require(doc.process_instance_id == src.get("process_instance_id"))
    entry = frappe._dict(src=src, facts={"approval": row["number"]}, doc=doc)
    if row.get("limited_review"):
        if row["orders"]:
            if not row.get("limited_bound"):
                return {}
            entry.delegated = True
            entry.order = frappe._dict(creation=frappe.db.get_value(PO, row["orders"][0], "creation"))
        else:
            entry.direct_only = True
    evidence = next(cashier._evidence({row["name"]: entry}, inspect=True), None)
    return {k: v for k, v in evidence.images.items() if v[2]} if evidence else {}


@frappe.whitelist(methods=["POST"])
def detail(name: str, expected: str):
    row = _review(name, expected)
    ready = cashier.pending([name]) if row["orders"] and row["reason"] == "付款凭证待核实" else []
    if ready:
        return ready[0]
    images = _case_file(row)
    lines = {}
    if row.get("limited_bound") and len(row["orders"]) == 1:
        order = row["orders"][0]
        entries = [frappe._dict(order=frappe._dict(name=order), delegated=True)]
        lines = {"lines": cashier._order_lines(entries)[order], "date": frappe.db.get_value(PO, order, "transaction_date")}
    return {"inspect_only": True, "order_preview": lines, "images": [
        {"id": key, "day": value[1]} for key, value in images.items()]}


@frappe.whitelist(methods=["POST"])
def inspect_image(name: str, expected: str, image: str):
    images = _case_file(_review(name, expected))
    cashier._require(image in images)
    data, kind = cashier._read_image(images[image][0])
    return cashier.image_url(data, kind)


def _match(order, row, src, access):
    # A historical cross-reference is not a purchasing approval and cannot replace the native PO link.
    doc = source._native(PO, order)
    cashier._require(doc.company in access.allowed and access.permits(row["review_region"], doc.company) and doc.docstatus != 2
                     and doc.currency == row["currency"] and doc.custom_oa_purchase_expense in ("", None, row["name"])
                     and (not row["company"] or row["company"] == doc.company)
                     and (not row["orders"] or row["orders"] == [order])
                     and payment.amount(doc.grand_total) == payment.amount(src.get("requested_amount")) > 0,
                     "请核对采购订单的公司、金额、币种及原有关联")
    return doc.name


@frappe.whitelist(methods=["POST"])
def save_case(name: str, expected: str, action: str, note: str, order: str = ""):
    cashier._require(action in ("flag", "resolve", "match", "unlink") and 0 < len(note.strip()) <= 500,
                     "请填写核对说明（最多 500 字）")
    row = _review(name, expected)
    if row["cashier_id"]:
        data = frappe.db.get_value(OA, name, [source.SOURCE_FIELD, source.EVIDENCE_FIELD], as_dict=True)
        region = current_region(source._json(data[source.SOURCE_FIELD]), source._json(data[source.EVIDENCE_FIELD]),
                                row["company"])
        cashier._require(region == row["review_region"])
    # Serialize references across reviewers; a proposed match never turns a payment into a posted one.
    refs = frappe.db.get_values(OA, {}, ["name", "purchase_order", cashier.REVIEW],
                                as_dict=True, for_update=True, order_by="name")
    doc = frappe.db.get_value(OA, name, ["name", "purchase_order", "target_company", "modified",
        "approval_status", source.SOURCE_FIELD, source.EVIDENCE_FIELD, cashier.REVIEW], as_dict=True, for_update=True)
    src = source._json(doc[source.SOURCE_FIELD])
    proof = source._json(doc[source.EVIDENCE_FIELD])
    review = source._json(doc[cashier.REVIEW])
    access = ReviewScope(lock=True)
    cashier._require(access.permits(row["review_region"], row["company"],
                     unmatched=bool(row["cashier_id"] and not row["orders"] and not row["company"]
                                    and row["review_region"] == origin_region(src)))
                     and version(doc, src, proof, review) == expected and not review.keys() - {"cashier_case"})
    old = review.get("cashier_case", {})
    match = old.get("order")
    if action == "unlink":
        cashier._require(match)
        match = None
    if action == "match":
        cashier._require(order and not doc.purchase_order and not row["orders"])
        match = _match(order, row, src, access)
        for other in refs:
            if other.name != name:
                case = source._json(other[cashier.REVIEW]).get("cashier_case") or {}
                cashier._require(match not in (other.purchase_order, case.get("order")), cashier.CONFLICT)
    if action == "resolve":
        cashier._require(old.get("open"))
    event = {"by": frappe.session.user, "at": frappe.utils.now(), "note": note.strip(),
             "order": match, "action": action}
    review["cashier_case"] = dict(event, open=action == "flag" or (action != "resolve" and bool(old.get("open"))),
                                  events=[*old.get("events", []), event])
    frappe.db.set_value(OA, name, cashier.REVIEW, json.dumps(review, ensure_ascii=False))
    return {"saved": True}
