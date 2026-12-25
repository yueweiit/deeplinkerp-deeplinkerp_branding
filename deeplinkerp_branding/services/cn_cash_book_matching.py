"""Keep journal associations separate from original import and payment facts."""
from collections import Counter, defaultdict
from decimal import Decimal
import json

import frappe
from frappe import _
from frappe.model import get_permitted_fields

from . import operating_expenses as expenses
from .cn_cash_book_match_rules import MatchIndex, approval_details, payment_evidence, reference
from .operating_expense_contract import digest
from .operating_oa_source import SOURCE_SYSTEM
from .operating_payment_service import PAYMENT

DOCTYPE = "CN Cash Journal Entry"
SOURCE = expenses.SOURCE
MATCH_FIELDS = ("oa_match_source", "oa_match_key", "oa_match_rejected_key")
BANK_FACTS = ("company", "currency", "account", "posting_date", "direction", "amount", "reference_number", "counterparty")
JOURNAL_FIELDS = {*BANK_FACTS, "name", "summary", "dingtalk_approval_number"}
SOURCE_FIELDS = {"company", "source_id", "payee_name", "currency", "amount", "approval_state", "source_status"}
PAYMENT_FIELDS = ("name", "source", "company", "payment_date", "bank_currency", "bank_amount", "bank_account", "bank_reference")
MATCH_WRITE = object()


def queue_after_sync():
    if _matching_ready():
        frappe.db.after_commit.add(_enqueue_matching)


def _enqueue_matching():
    try:
        frappe.enqueue(auto_match, queue="default")
    except Exception:
        frappe.logger("cn_cash_journal").exception("Could not enqueue journal approval matching")


def auto_match():
    """Called only by the OA sync worker, after the archive cache commits."""
    if not _matching_ready():
        return {"linked": 0}
    user = frappe.session.user
    if user == "Administrator":
        return _auto_match_entries()
    frappe.set_user("Administrator")
    try:
        return _auto_match_entries()
    finally:
        frappe.set_user(user)


def _auto_match_entries():
    entries = frappe.get_all(DOCTYPE, filters={"direction": "expense", "reference_number": ["is", "set"]},
                             fields=list(JOURNAL_FIELDS | set(MATCH_FIELDS)), order_by="name", limit=0)
    counts = Counter(_reference_scope(row) for row in entries)
    accounts = {row.account for row in entries if row.account and _unlinked(row)}
    if not accounts:
        return {"linked": 0}
    banks = frappe.get_all("Account", filters={"name": ["in", sorted(accounts)], "account_type": "Bank",
                           "is_group": 0, "disabled": 0}, fields=["name", "company", "account_currency"], limit=0)
    scopes = {(bank.name, bank.company, bank.account_currency) for bank in banks}
    pending = [row for row in entries if (row.account, row.company, row.currency) in scopes
               and _unlinked(row) and counts[_reference_scope(row)] == 1]
    if not pending:
        return {"linked": 0}
    index = _index({row.company for row in pending}, internal=True)
    linked = 0
    for row in pending:
        strong, _ = index.choices(row)
        if len(strong) != 1:
            continue
        candidate = strong[0]
        try:
            linked += _attach_automatic(row, candidate, index)
        except frappe.UniqueValidationError:
            frappe.db.rollback()
            continue
        # Clear source and journal locks between independent matches.
        frappe.db.commit()
    return {"linked": linked}


def _attach_automatic(row, candidate, index):
    if not _current_source(candidate):
        return 0
    journal = frappe.get_doc(DOCTYPE, row.name, for_update=True)
    if (journal.account != row.account or not _unlinked(journal) or candidate.key == journal.oa_match_rejected_key
            or index.choices(journal)[0] != [candidate] or _reserved(candidate, journal, for_update=True)):
        return 0
    _save_match(journal, candidate)
    return 1


def add_page_links(page, rows, readable):
    if not JOURNAL_FIELDS <= readable or not _matching_ready():
        return
    page["can_match_approvals"] = _can_read_sources()
    if not rows:
        return
    by_name = {row.name: row for row in rows}
    links = frappe.get_all(DOCTYPE, filters={"name": ["in", list(by_name)], "oa_match_source": ["is", "set"]},
                            fields=["name", "oa_match_source"], limit=0)
    page["linked_entries"] = [link.name for link in links]
    if not page["can_match_approvals"]:
        return
    names = {link.oa_match_source for link in links}
    sources = _read_sources({"name": ["in", list(names)]}) if names else []
    allowed = {source.name: (source.company, approval_details(_snapshot(source))) for source in sources}
    page["approval_matches"] = {}
    for link in links:
        company, details = allowed.get(link.oa_match_source, (None, None))
        if company == by_name[link.name].company and details:
            page["approval_matches"][link.name] = {"number": details[0], "url": details[1]}


@frappe.whitelist(methods=["GET", "POST"])
def get_candidates(name: str):
    journal = _journal_for_matching(name)
    return [_public(candidate) for candidate in _available(journal)]


@frappe.whitelist(methods=["POST"])
def confirm(name: str, choice: str):
    journal = _journal_for_matching(name)
    if _same_choice(journal, choice):
        return {"linked": True}
    candidate = next((item for item in _available(journal) if item.choice == choice), None)
    if not candidate or not _current_source(candidate):
        _match_unavailable()
    journal = _journal_for_matching(name, for_update=True)
    if _same_choice(journal, choice):
        return {"linked": True}
    if (not _unlinked(journal) or not any(MatchIndex([candidate]).choices(journal))
            or _reserved(candidate, journal, for_update=True)):
        _match_unavailable()
    try:
        _save_match(journal, candidate)
    except frappe.UniqueValidationError:
        _match_unavailable()
    return {"linked": True}


@frappe.whitelist(methods=["POST"])
def unlink(name: str):
    journal = _journal_for_matching(name, for_update=True, require_source_access=False)
    if journal.oa_match_source:
        _save_match(journal, None)
    return {"linked": False}


def _journal_for_matching(name, for_update=False, require_source_access=True):
    doc = frappe.get_doc(DOCTYPE, name, for_update=for_update)
    doc.check_permission("read")
    doc.check_permission("write")
    if (not JOURNAL_FIELDS <= _readable(DOCTYPE) or require_source_access and not _can_read_sources()
            or "dingtalk_approval_number" not in get_permitted_fields(DOCTYPE, permission_type="write")):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    return doc


def _matching_ready():
    return frappe.db.table_exists(DOCTYPE) and frappe.db.has_column(DOCTYPE, "oa_match_rejected_key")


def _same_choice(journal, choice):
    return journal.oa_match_key and digest([journal.oa_match_source, journal.oa_match_key]) == choice


def _match_unavailable():
    frappe.throw(_("This approval match is no longer available. Refresh the journal and choose again."))


def _readable(doctype):
    fields = set(get_permitted_fields(doctype, permission_type="read", ignore_virtual=True))
    return fields.difference(df.fieldname for df in frappe.get_meta(doctype).get_masked_fields())


def _can_read_sources():
    return frappe.has_permission(SOURCE, "read") and SOURCE_FIELDS <= _readable(SOURCE)


def _available(journal):
    if not _unlinked(journal) or journal.direction != "expense":
        return []
    strong, possible = _choices(journal, _index({journal.company}))
    return [item for item in strong + possible if not _reserved(item, journal)]


def _choices(journal, index, look_for_candidates=False):
    strong, possible = index.choices(journal, look_for_candidates=look_for_candidates)
    proven_sources = {item.source for item in strong}
    return (list({item.choice: item for item in strong}.values()),
            list({item.choice: item for item in possible if item.source not in proven_sources}.values()))


def _unlinked(row):
    return not (row.get("dingtalk_approval_number") or row.get("oa_match_source") or row.get("oa_match_key"))


def _reference_scope(row):
    return row.company, row.currency, reference(row.reference_number)


def _snapshot(source):
    try:
        item = json.loads(source.source_json or "{}")
    except (TypeError, ValueError):
        return {}
    return item if isinstance(item, dict) else {}


def _read_sources(filters, internal=False):
    if not internal:
        companies = set(expenses._companies())
        if scope := filters.get("company"):
            companies.intersection_update(scope[1])
        if not companies:
            return []
        filters = {**filters, "company": ["in", sorted(companies)]}
        names = frappe.get_list(SOURCE, filters=filters, pluck="name", limit=0)
        if not names:
            return []
        filters = {**filters, "name": ["in", names]}
    return frappe.get_all(SOURCE, filters=filters, fields=["name", "company", "source_version", "source_json"], limit=0)


def _index(companies, internal=False):
    sources = _read_sources({"company": ["in", sorted(companies)], "source_system": SOURCE_SYSTEM}, internal)
    payments = defaultdict(list)
    if sources and (internal or frappe.has_permission(PAYMENT, "read") and set(PAYMENT_FIELDS) <= _readable(PAYMENT)):
        reader = frappe.get_all if internal else frappe.get_list
        rows = reader(PAYMENT, filters={"source": ["in", [source.name for source in sources]], "status": "Registered"},
                      fields=list(PAYMENT_FIELDS), limit=0)
        for row in rows:
            payments[(row.source, row.company)].append(row)
    maps = expenses._maps(expenses._settings())
    evidence = []
    originals = defaultdict(set)
    include_summary = not internal and "summary" in _readable(SOURCE)
    for source in sources:
        raw = _snapshot(source)
        if raw.get("source_id") == source.name and source.company == expenses._mapped_company(raw, maps):
            if details := approval_details(raw):
                originals[(source.company, details[0])].add(details[1])
                originals[source.name].add(details)
            if not include_summary:
                raw.pop("summary", None)
            evidence.extend(payment_evidence(source, raw, payments[(source.name, source.company)]))
    return MatchIndex(evidence, originals)


def _current_source(candidate):
    current = frappe.db.get_value(SOURCE, candidate.source, ["company", "source_version", "source_system"],
                                  for_update=True)
    if not current or tuple(current) != (candidate.company, candidate.version, SOURCE_SYSTEM):
        return False
    if candidate.identity.startswith("erp:"):
        return frappe.db.get_value(PAYMENT, candidate.identity.removeprefix("erp:"), "status",
                                   for_update=True) == "Registered"
    if candidate.kind == "cashier":
        return not frappe.db.get_value(PAYMENT, {"source": candidate.source, "status": "Registered"}, "name",
                                       for_update=True)
    return True


def _reserved(candidate, journal, for_update=False):
    # A cashier-date suggestion can account for only one row until a receipt
    # confirms which transfer it represents.
    keys = [candidate.key, digest([candidate.source, "approval"])]
    others = {"name": ["!=", journal.name]}
    if frappe.db.get_value(DOCTYPE, {**others, "oa_match_key": ["in", keys]}, "name", for_update=for_update):
        return True
    if candidate.kind == "cashier" and frappe.db.get_value(
        DOCTYPE, {**others, "oa_match_source": candidate.source}, "name", for_update=for_update
    ):
        return True
    manual = frappe.get_all(DOCTYPE, filters={"name": ["!=", journal.name], "company": candidate.company,
                            "currency": candidate.currency, "direction": "expense",
                            "dingtalk_approval_number": candidate.number},
                            fields=["reference_number", "account", "posting_date", "amount"], limit=0)
    return _manual_reservation(candidate, journal, manual)


def _manual_reservation(candidate, journal, manual):
    if manual and candidate.kind == "cashier":
        return True
    for row in manual:
        other_reference = reference(row.reference_number)
        if other_reference and candidate.reference:
            if other_reference == candidate.reference:
                return True
            continue
        if row.account and journal.account and row.account != journal.account:
            continue
        if str(row.posting_date) == candidate.day and Decimal(str(row.amount)) == candidate.amount:
            return True
    return False


def _save_match(doc, candidate):
    doc.oa_match_rejected_key = None if candidate else doc.oa_match_key
    doc.oa_match_source = candidate.source if candidate else None
    doc.oa_match_key = candidate.key if candidate else None
    doc.flags.cash_book_match = MATCH_WRITE
    # Only these derived fields are changed after checking the journal's native
    # write permission, or in the trusted sync worker.
    doc.save(ignore_permissions=True)


def _public(item):
    return {"choice": item.choice, "number": item.number, "url": item.url, "date": item.day,
            "kind": item.kind, "payee": item.payee, "amount": format(item.amount, ".2f"), "currency": item.currency}


class ReviewReservations:
    """Read existing reservations once for a preview. The writer checks them again under lock."""

    def __init__(self, evidence, company, currency):
        candidates = {item.choice: item for item in evidence}.values()
        self.occupied = defaultdict(set)
        self.sources = defaultdict(set)
        self.manual = defaultdict(list)
        names = sorted({item.source for item in candidates})
        keys = sorted({item.key for item in candidates} | {digest([source, "approval"]) for source in names})
        numbers = sorted({item.number for item in candidates})
        if not keys:
            return
        for row in frappe.get_all(DOCTYPE, or_filters={"oa_match_key": ["in", keys], "oa_match_source": ["in", names]},
                                  fields=["name", "oa_match_key", "oa_match_source"], limit=0):
            self.occupied[row.oa_match_key].add(row.name)
            self.sources[row.oa_match_source].add(row.name)
        for row in frappe.get_all(DOCTYPE, filters={"company": company, "currency": currency, "direction": "expense",
                                  "dingtalk_approval_number": ["in", numbers]}, limit=0,
                                  fields=["name", "dingtalk_approval_number", "reference_number", "account", "posting_date", "amount"]):
            self.manual[row.dingtalk_approval_number].append(row)

    def reserved(self, candidate, journal):
        others = (self.occupied[candidate.key] | self.occupied[digest([candidate.source, "approval"])]) - {journal.name}
        if others or candidate.kind == "cashier" and self.sources[candidate.source] - {journal.name}:
            return True
        return _manual_reservation(candidate, journal, [row for row in self.manual[candidate.number]
                                                        if row.name != journal.name])
