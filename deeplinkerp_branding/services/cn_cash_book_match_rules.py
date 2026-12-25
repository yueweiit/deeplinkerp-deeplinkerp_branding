"""Evidence matching for bank journal withdrawals and OA expense approvals."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from .operating_expense_contract import digest, money
from .operating_oa_source import SOURCE_SYSTEM, normalized


@dataclass(frozen=True)
class Evidence:
    source: str
    version: str | None
    number: str
    url: str
    company: str
    currency: str
    amount: Decimal
    day: str
    payee: str
    account: str
    reference: str
    kind: str
    identity: str
    summary: str = ""

    @property
    def key(self):
        if self.reference:
            return digest(["bank", self.company, self.currency, self.reference])
        return digest([self.source, self.identity])

    @property
    def choice(self):
        return digest([self.source, self.key])


def reference(value):
    return value.strip().casefold() if isinstance(value, str) else ""


def approval_details(item):
    identity = item.get("oa_identity")
    if item.get("source_system") != SOURCE_SYSTEM or not isinstance(identity, dict):
        return None
    instance = identity.get("process_instance_id")
    number = item.get("approval_no")
    if not isinstance(instance, str) or not instance.strip() or not identity.get("corp_id"):
        return None
    if not isinstance(number, (int, str)) or not str(number).strip():
        return None
    mobile = ("https://aflow.dingtalk.com/dingtalk/mobile/homepage.htm"
              "?showmenu=false&dd_progress=false#/approval?" + urlencode({"procInstId": instance.strip()}))
    url = "https://applink.dingtalk.com/page/link?" + urlencode({"url": mobile, "pc_slide": "true"})
    return str(number).strip(), url


def payment_evidence(source, item, registered=()):
    details = approval_details(item)
    approval = item.get("approvals") or {}
    if (not details or not isinstance(approval, dict) or approval.get("eligibility") != "eligible"
            or any(item.get(key) for key in ("source_conflict", "currency_conflict", "source_withdrawn"))):
        return
    payee = item.get("payee_name")
    payee = payee.strip() if isinstance(payee, str) else ""
    summary = item.get("summary")
    summary = summary.strip()[:1000] if isinstance(summary, str) else ""
    registered_signatures = set()
    exact = {}
    for payment in registered:
        evidence = _evidence(source, details, payee, "payment", "erp:" + payment["name"],
                             payment["payment_date"], payment["bank_currency"], payment["bank_amount"],
                             payment["bank_reference"], payment["bank_account"], summary)
        if evidence:
            signature = (evidence.key, evidence.amount, evidence.day)
            registered_signatures.add(signature)
            exact[(*signature, evidence.account)] = evidence

    # Historical receipts support an association only after matching the bank's
    # own reference and amount. They are not restored as OA settlement facts.
    retired = item.get("retired_cashier_evidence")
    retired = retired if isinstance(retired, dict) else {}
    for kind, values in (("payment", item.get("payments")), ("archived_payment", retired.get("payments"))):
        for payment in _recorded_payments(values):
            evidence = _evidence(source, details, payee, kind, payment["source_id"], payment.get("payment_date"),
                                 payment.get("currency"), payment.get("amount"), payment.get("bank_reference"),
                                 summary=summary)
            if not evidence or kind == "archived_payment" and not evidence.reference:
                continue
            signature = (evidence.key, evidence.amount, evidence.day)
            if signature not in registered_signatures:
                exact.setdefault((*signature, evidence.account), evidence)

    yield from exact.values()
    if any(item.kind == "payment" for item in exact.values()):
        return
    workflow = item.get("workflow_summary")
    cashier = workflow.get("cashier") if isinstance(workflow, dict) else None
    if isinstance(cashier, dict) and cashier.get("status") == "completed":
        candidate = _evidence(source, details, payee, "cashier", "approval", cashier.get("date"),
                              item.get("currency"), item.get("amount"), summary=summary)
        if candidate:
            yield candidate


def _evidence(source, details, payee, kind, identity, day, currency, amount, bank_reference=None, account=None,
              summary=""):
    try:
        parsed = money(str(amount), precision=2, positive=True)
        value = date.fromisoformat(str(day)).isoformat()
    except (TypeError, ValueError):
        return None
    if not isinstance(currency, str) or len(currency) != 3:
        return None
    return Evidence(source["name"], source.get("source_version"), *details, source["company"], currency, parsed, value, payee, account or "",
                    reference(bank_reference), kind, identity, summary)


def _recorded_payments(items):
    if isinstance(items, list):
        for row in items:
            if (isinstance(row, dict) and row.get("evidence_status") == "recorded"
                    and isinstance(row.get("source_id"), str) and row["source_id"].strip()):
                yield row


class MatchIndex:
    def __init__(self, evidence, originals=None):
        self.by_amount = defaultdict(list)
        self.originals = originals or {}
        for item in evidence:
            self.by_amount[(item.company, item.currency, item.amount)].append(item)

    def choices(self, row, look_for_candidates=False):
        if row.get("direction") != "expense":
            return [], []
        try:
            amount = money(str(row.get("amount")), positive=True, precision=2)
        except ValueError:
            return [], []
        scope = (row.get("company"), row.get("currency"), amount)
        bank_ref = reference(row.get("reference_number"))
        party = normalized(row.get("counterparty"))
        party_hint = party or normalized(row.get("summary"))
        day = str(row.get("posting_date"))
        if look_for_candidates:
            try:
                posting_date = date.fromisoformat(day)
            except ValueError:
                return [], []
        strong, possible = [], []
        for item in self.by_amount.get(scope, ()):
            if item.account and row.get("account") and item.account != row["account"]:
                continue
            if bank_ref and item.reference and bank_ref != item.reference:
                continue
            if bank_ref and bank_ref == item.reference and day == item.day and row.get("account"):
                if not party or not item.payee or party == normalized(item.payee):
                    strong.append(item)
                    continue
            if item.kind == "archived_payment":
                continue
            if look_for_candidates and (party_hint or bank_ref) and abs(
                (posting_date - date.fromisoformat(item.day)).days
            ) <= 3:
                possible.append(item)
            elif day == item.day and party_hint and party_hint == normalized(item.payee):
                possible.append(item)
        return strong, possible


def conflicting_choices(evidence):
    """Separate receipts may share an approval. A cashier-only match uses the whole approval."""
    keys = defaultdict(list)
    sources = defaultdict(list)
    for row_id, candidate in evidence.items():
        keys[candidate["key"]].append(row_id)
        sources[candidate["source"]].append((row_id, candidate["kind"]))
    conflicts = {row_id for group in keys.values() if len(group) > 1 for row_id in group}
    for group in sources.values():
        if len(group) > 1 and any(kind == "cashier" for _, kind in group):
            conflicts.update(row_id for row_id, _ in group)
    return conflicts
