"""Build one review model shared by Excel imports and saved bank journal entries."""

from collections import Counter
from decimal import Decimal

import frappe

from .cn_cash_book_match_rules import MatchIndex, conflicting_choices, reference
from .cn_cash_book_matching import BANK_FACTS, DOCTYPE, ReviewReservations, _choices, _index, _public, _unlinked
from .operating_expense_contract import digest


def plan_review(bank_rows, entries, scope, can_match):
    index = _index({scope["company"]}) if can_match else MatchIndex(())
    rows = []
    for row_id, bank in bank_rows.items():
        action, record = entries[row_id]
        journal = record or frappe._dict(**scope, **bank, name="")
        row = {"id": row_id, "bank": bank, "action": action, "name": journal.name,
               "revision": bank_revision(record) if record else None,
               "modified": str(journal.get("modified") or ""), "rejected_key": journal.get("oa_match_rejected_key")}
        if action == "conflict":
            row.update(group="review", status="conflict")
        elif not _unlinked(journal):
            row.update(group="linked", status="linked", approval=_linked_approval(journal, index))
        elif bank["direction"] == "income":
            row.update(group="bank", status="income")
        elif not can_match or record and not frappe.has_permission(DOCTYPE, "write", doc=record.name):
            row.update(group="bank", status="no_access")
        else:
            row.update(group="review", status="no_candidate",
                       evidence=_choices(journal, index, look_for_candidates=True), journal=journal)
        rows.append(row)
    reservations = ReviewReservations(
        (item for row in rows if "evidence" in row for choices in row["evidence"] for item in choices),
        scope["company"], scope["currency"],
    )
    counts = Counter(reference(row["bank"]["reference_number"]) for row in rows)
    strong = {}
    for row in rows:
        if "evidence" not in row:
            continue
        first, other = row.pop("evidence")
        journal = row.pop("journal")
        available = [item for item in sorted(first + other, key=lambda item: (item.day, item.number, item.choice))
                     if not reservations.reserved(item, journal)]
        row["candidates"] = [{**_public(item), "summary": item.summary, "proof": candidate_proof(item),
                              "rejected": item.key == journal.get("oa_match_rejected_key")} for item in available]
        exact = [candidate for candidate in row["candidates"] if len(first) == 1
                 and first[0].choice == candidate["choice"] and not candidate["rejected"]]
        if available:
            row["status"] = "uncertain"
        if len(exact) == 1 and counts[reference(journal.reference_number)] == 1:
            strong[row["id"]] = exact[0]
    conflicts = conflicting_choices({key: candidate["proof"] for key, candidate in strong.items()})
    for row in rows:
        if row["id"] in strong and row["id"] not in conflicts:
            row.update(group="rule", status="rule", selected=strong[row["id"]]["choice"])
    return rows


def apply_suggestions(rows, suggestions):
    """Keep exact matches ahead of AI. Leave disputed proposals for manual selection."""
    exact = {}
    proposed = {}
    for row in rows:
        choice = row.get("selected") or suggestions.get(row["id"], {}).get("choice")
        if choice:
            candidate = next((item for item in row["candidates"] if item["choice"] == choice), None)
            if candidate:
                (exact if row["group"] == "rule" else proposed)[row["id"]] = candidate["proof"]
    conflicts = conflicting_choices({**exact, **proposed})
    matching = {}
    for row_id in proposed:
        matching[row_id] = {"status": "contested"} if row_id in conflicts else {
            "status": "ai", **suggestions[row_id]}
    return matching


def bank_revision(journal):
    facts = [format(Decimal(str(journal.get(key))), ".2f") if key == "amount" else str(journal.get(key) or "")
             for key in (*BANK_FACTS, "summary")]
    return digest(facts)


def candidate_proof(item):
    return {"key": item.key, "source": item.source, "kind": item.kind, "version": item.version, "identity": item.identity,
            "review": digest([item.number, item.payee, item.day, format(item.amount, ".2f"), item.summary])}


def _linked_approval(journal, index):
    if journal.get("oa_match_source"):
        details = index.originals.get(journal.oa_match_source, ())
        if len(details) == 1:
            number, url = next(iter(details))
            return {"number": number, "url": url}
    number = journal.get("dingtalk_approval_number")
    if number:
        urls = index.originals.get((journal.company, number), ())
        return {"number": number, "url": next(iter(urls)) if len(urls) == 1 else ""}
    return None
