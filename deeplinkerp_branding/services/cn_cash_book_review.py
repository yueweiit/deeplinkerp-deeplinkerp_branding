"""Preview bank journal imports and apply the user's approval choices in one transaction."""

import time
from decimal import Decimal
from pathlib import PurePath
from uuid import UUID, uuid4

import frappe
from frappe import _
from frappe.model import get_permitted_fields
from frappe.permissions import get_role_permissions
from frappe.utils import escape_html

from . import cn_cash_book_matching as matching
from .cn_cash_book import ORDER, _month_range
from .cn_cash_book_bank_import import bank_statement_key, create_bank_entry, reconcile_bank_rows
from .cn_cash_book_import import DOCTYPE, lock_import_account
from .cn_cash_book_match_rules import MatchIndex, conflicting_choices
from .cn_cash_book_review_ai import MAX_OPTIONS, analyze
from .cn_cash_book_review_plan import apply_suggestions, bank_revision, candidate_proof, plan_review
from .cn_cash_book_xlsx import MAX_FILE_BYTES, MAX_TRANSACTIONS, WorkbookError, read_workbook
from .operating_expenses import _account

BANK_FIELDS = ("posting_date", "reference_number", "counterparty", "summary", "direction", "amount")
CACHE_SECONDS = 30 * 60
AI_SECONDS = 150


@frappe.whitelist(methods=["POST"])
def preview_import(company: str, account: str, currency: str):
    scope = _scope(company, account, currency, importing=True)
    file = frappe.request.files.get("file")
    if not file:
        frappe.throw(_("Choose an Excel .xlsx file of up to 8 MB."))
    try:
        bank = read_workbook(file.stream.read(MAX_FILE_BYTES + 1), file.filename, currency)
    except WorkbookError as error:
        values = [escape_html(_(value)) if i == 2 and error.label == "Sheet {0}, row {1}: {2}" else escape_html(str(value))
                  for i, value in enumerate(error.values)]
        frappe.throw(_(error.label).format(*values))
    rows = {str(index): row for index, row in enumerate(bank, 1)}
    return _start_review(scope, rows, reconcile_bank_rows(rows, scope), filename=PurePath(file.filename).name)


@frappe.whitelist(methods=["POST"])
def preview_journal(company: str, account: str, currency: str, from_month: str = "", to_month: str = ""):
    scope = _scope(company, account, currency)
    first, last = _month_range(from_month, to_month)
    filters = {**scope, "direction": "expense"}
    if first:
        filters["posting_date"] = ["between", [first, last]]
    names = frappe.get_list(DOCTYPE, filters=filters, pluck="name", order_by=ORDER, limit=MAX_TRANSACTIONS + 1)
    if len(names) > MAX_TRANSACTIONS:
        frappe.throw(_("Select a shorter journal period to preview up to {0} transactions.").format(MAX_TRANSACTIONS))
    journal = frappe.get_all(DOCTYPE, filters={"name": ["in", names]}, limit=0,
                             fields=list(matching.JOURNAL_FIELDS | set(matching.MATCH_FIELDS) | {"modified"})) if names else []
    by_name = {row.name: row for row in journal}
    rows = {name: _bank_values(by_name[name]) for name in names}
    return _start_review(scope, rows, {name: ("existing", by_name[name]) for name in names})


@frappe.whitelist(methods=["GET", "POST"])
def review_status(review: str):
    batch = _get_review(review)
    _scope(**batch["scope"], importing=bool(batch["filename"]))
    result = _cached(review, "ai")
    if result:
        if not matching._can_read_sources() or not _can_write_match():
            return {"state": "unavailable", "suggestions": {}}
        rows = [row for row in batch["rows"] if row["id"] in result["suggestions"]]
        allowed = {row["id"] for row in _accessible_ai_rows(rows, batch["scope"])}
        return {**result, "suggestions": {key: value for key, value in result["suggestions"].items() if key in allowed}}
    pending = batch["needs_ai"] and time.time() < batch["deadline"]
    return {"state": "pending" if pending else "unavailable", "suggestions": {}}


@frappe.whitelist(methods=["POST"])
def confirm_review(review: str, selections: str):
    batch = _get_review(review)
    importing = bool(batch["filename"])
    scope = _scope(**batch["scope"], importing=importing)
    selected = _selected_candidates(batch["rows"], selections)
    if selected and (not matching._can_read_sources() or not _can_write_match()):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    frappe.db.savepoint("before_cash_journal_review")
    try:
        candidates = _lock_candidates(batch["rows"], scope, selected) if selected else {}
        if importing:
            lock_import_account(scope["account"])
        return _apply_review(batch["rows"], scope, selected, candidates, importing)
    except frappe.QueryDeadlockError:
        frappe.db.rollback()
        frappe.throw(_("Another journal or approval update ran at the same time. Try again."))
    except Exception:
        frappe.db.rollback(save_point="before_cash_journal_review")
        raise


def run_ai_review(review, user):
    if frappe.session.user != user:
        return
    batch = _cached(review, "batch")
    if not batch:
        return
    try:
        _scope(**batch["scope"], importing=bool(batch["filename"]))
        can_match = matching._can_read_sources() and _can_write_match()
        rows = _accessible_ai_rows(_ai_rows(batch["rows"]), batch["scope"]) if can_match else []
        state, suggestions = analyze(rows, batch["deadline"]) if rows else ("unavailable", {})
        result = {"state": state, "suggestions": apply_suggestions(batch["rows"], suggestions)}
    except Exception:
        frappe.logger("cn_cash_journal").warning("Journal approval AI review failed")
        result = {"state": "unavailable", "suggestions": {}}
    _cache_set(review, "ai", result)


def _scope(company, account, currency, importing=False):
    if not company or not currency or not account:
        frappe.throw(_("Select a company, currency and bank account."))
    if not matching._matching_ready():
        frappe.throw(_("The bank journal matching fields are unavailable."))
    document = frappe.get_doc("Company", company)
    document.check_permission("read")
    if document.is_group or _account(account, company, {"Bank"}).account_currency != currency:
        frappe.throw(_("Select an enabled bank account in the journal currency."))
    if (not frappe.has_permission(DOCTYPE, "read") or not matching.JOURNAL_FIELDS <= matching._readable(DOCTYPE)
            or (importing and (not frappe.has_permission(DOCTYPE, "create") or
                               not (set(BANK_FIELDS) | {"company", "account", "currency"}) <=
                               set(get_permitted_fields(DOCTYPE, permission_type="write"))))
            or (not importing and (not _can_write_match() or not matching._can_read_sources()))):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    return {"company": company, "account": account, "currency": currency}


def _can_write_match():
    return ((frappe.has_permission(DOCTYPE, "write") or get_role_permissions(DOCTYPE, is_owner=True)["if_owner"].get("write"))
            and "dingtalk_approval_number" in get_permitted_fields(DOCTYPE, permission_type="write"))


def _start_review(scope, bank_rows, entries, filename=""):
    can_match = matching._can_read_sources() and _can_write_match()
    rows = plan_review(bank_rows, entries, scope, can_match)
    token = uuid4().hex
    needs_ai = bool(_ai_rows(rows))
    batch = {"scope": scope, "filename": filename, "rows": rows, "needs_ai": needs_ai,
             "deadline": time.time() + AI_SECONDS}
    _cache_set(token, "batch", batch)
    ai_state = "pending" if needs_ai else "idle"
    if needs_ai:
        try:
            frappe.enqueue(run_ai_review, queue="default", timeout=AI_SECONDS + 15,
                           review=token, user=frappe.session.user)
        except Exception:
            ai_state = "unavailable"
            _cache_set(token, "ai", {"state": ai_state, "suggestions": {}})
    return {"review": token, "scope": scope, "filename": filename, "rows": [_public_row(row) for row in rows],
            "ai_state": ai_state}


def _ai_rows(rows):
    return [row for row in rows if row["status"] == "uncertain" and 0 < len(row["candidates"]) <= MAX_OPTIONS
            and any(not option["rejected"] for option in row["candidates"])]


def _accessible_ai_rows(rows, scope):
    if not rows:
        return []
    names = {row["name"] for row in rows if row["name"]}
    entries = frappe.get_list(DOCTYPE, filters={**scope, "name": ["in", sorted(names)]}, limit=0,
                              fields=["name", "modified"]) if names else []
    revisions = {row.name: str(row.modified) for row in entries}
    sources = sorted({option["proof"]["source"] for row in rows for option in row["candidates"]})
    readable = matching._read_sources({"company": ["in", [scope["company"]]], "name": ["in", sources]})
    versions = {row.name: row.source_version for row in readable}
    can_read_summary = "summary" in matching._readable(matching.SOURCE)
    return [row for row in rows if (not row["name"] or (revisions.get(row["name"]) == row["modified"]
            and frappe.has_permission(DOCTYPE, "write", doc=row["name"])))
            and all((can_read_summary or not option["summary"])
                    and versions.get(option["proof"]["source"], False) == option["proof"]["version"]
                    for option in row["candidates"])]


def _public_row(row):
    fields = ("id", "bank", "action", "group", "status", "selected", "approval")
    public = {field: row[field] for field in fields if field in row}
    options = row.get("candidates", ())
    if row["group"] == "rule":
        options = [option for option in options if option["choice"] == row["selected"]]
    public["candidates"] = [{key: value for key, value in option.items() if key not in {"proof", "rejected"}}
                            for option in options]
    return public


def _selected_candidates(rows, selections):
    choices = frappe.parse_json(selections)
    if not isinstance(choices, dict) or len(choices) > MAX_TRANSACTIONS:
        frappe.throw(_("Invalid journal approval selection."))
    known = {row["id"]: row for row in rows}
    selected = {}
    for row_id, choice in choices.items():
        row = known.get(row_id)
        if not row or not isinstance(choice, str) or row["group"] not in {"rule", "review"}:
            frappe.throw(_("Invalid journal approval selection."))
        option = next((item for item in row.get("candidates", ()) if item["choice"] == choice), None)
        if not option or row["group"] == "rule" and row["selected"] != choice:
            frappe.throw(_("Invalid journal approval selection."))
        selected[row_id] = option
    if conflicting_choices({key: option["proof"] for key, option in selected.items()}):
        frappe.throw(_("A payment is selected for more than one transaction. Change the selection and retry."))
    return selected


def _lock_candidates(rows, scope, selected):
    index = matching._index({scope["company"]})
    candidates = {}
    for row in rows:
        option = selected.get(row["id"])
        if not option:
            continue
        bank = {**scope, **row["bank"]}
        choices = matching._choices(bank, index, look_for_candidates=True)
        candidate = next((item for group in choices for item in group
                          if item.choice == option["choice"] and candidate_proof(item) == option["proof"]), None)
        if not candidate:
            matching._match_unavailable()
        candidates[row["id"]] = candidate
    for candidate in sorted(candidates.values(), key=lambda item: (item.source, item.identity)):
        if not matching._current_source(candidate):
            matching._match_unavailable()
    return candidates


def _apply_review(rows, scope, selected, candidates, importing):
    bank_rows = {row["id"]: row["bank"] for row in rows} if importing else {}
    resolved = reconcile_bank_rows(bank_rows, scope, for_update=True) if importing else {}
    book = bank_statement_key(bank_rows) if importing else ""
    inserted = linked = 0
    for row in sorted(rows, key=lambda item: item["name"] or ""):
        row_id = row["id"]
        if row["action"] == "conflict":
            continue
        action, saved = resolved[row_id] if importing else ("existing", None)
        name = saved.name if saved else row["name"]
        if importing and (action == "conflict" or name and row["name"] and name != row["name"]
                          or action == "new" and row["action"] != "new"):
            frappe.throw(_("Bank transactions changed since preview. Open a new preview and try again."))
        if action == "new":
            journal = create_bank_entry(row["bank"], scope, book)
            name = journal.name
            inserted += 1
        if row_id not in selected:
            continue
        journal = matching._journal_for_matching(name, for_update=True)
        if row["revision"] and bank_revision(journal) != row["revision"]:
            matching._match_unavailable()
        candidate = candidates[row_id]
        if matching._same_choice(journal, candidate.choice):
            continue
        if ((row["modified"] and str(journal.modified) != row["modified"])
                or journal.oa_match_rejected_key != row["rejected_key"]
                or not matching._unlinked(journal) or not any(MatchIndex([candidate]).choices(journal, look_for_candidates=True))
                or matching._reserved(candidate, journal, for_update=True)):
            matching._match_unavailable()
        matching._save_match(journal, candidate)
        linked += 1
    return {"imported": inserted, "linked": linked, "skipped": sum(row["action"] == "conflict" for row in rows)}


def _bank_values(row):
    values = {field: str(row.get(field) or "") for field in BANK_FIELDS}
    values["amount"] = format(Decimal(str(row.amount)), ".2f")
    return values


def _get_review(token):
    try:
        valid = UUID(hex=token).hex == token
    except (TypeError, ValueError, AttributeError):
        valid = False
    batch = _cached(token, "batch") if valid else None
    if not batch:
        frappe.throw(_("This preview has expired. Open a new preview and try again."))
    return batch


def _cached(token, part):
    return frappe.cache.get_value(f"cash-journal-review:{token}:{part}", user=frappe.session.user)


def _cache_set(token, part, value):
    frappe.cache.set_value(f"cash-journal-review:{token}:{part}", value, user=frappe.session.user,
                           expires_in_sec=CACHE_SECONDS)
