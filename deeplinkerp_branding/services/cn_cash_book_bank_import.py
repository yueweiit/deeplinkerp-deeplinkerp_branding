"""Resolve workbook rows against saved journal movements before writing."""

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe import _

from .cn_cash_book_import import DOCTYPE, IMPORT_TOKEN
from .cn_cash_book_match_rules import reference
from .cn_cash_book_matching import JOURNAL_FIELDS, MATCH_FIELDS
from .operating_expense_contract import digest


def reconcile_bank_rows(rows, scope, for_update=False):
    book = bank_statement_key(rows)
    journal = frappe.qb.DocType(DOCTYPE)
    prior = (frappe.qb.from_(journal).select(journal.name).where(journal.company == scope["company"])
             .where(journal.source_book == book)
             .where((journal.account != scope["account"]) | (journal.currency != scope["currency"])).limit(1))
    if (prior.for_update() if for_update else prior).run():
        frappe.throw(_("This workbook has already been imported for a different bank account in this company."))
    entries = _bank_history(rows, scope, for_update)
    by_reference, legacy = defaultdict(list), defaultdict(list)
    for row in entries:
        if ref := reference(row.reference_number):
            by_reference[ref].append(row)
        else:
            legacy[_transaction_facts(row)].append(row)
    plan = {}
    for row_id, bank in rows.items():
        matches = by_reference[reference(bank["reference_number"])]
        if not matches:
            action = "conflict" if legacy[_transaction_facts(bank)] else "new"
            plan[row_id] = (action, None)
        elif (len(matches) == 1 and _same_movement(matches[0], bank, scope)
              and frappe.has_permission(DOCTYPE, "read", doc=frappe.get_doc({"doctype": DOCTYPE, **matches[0]}))):
            plan[row_id] = ("existing", matches[0])
        else:
            plan[row_id] = ("conflict", None)
    return plan


def create_bank_entry(row, scope, book):
    identity = digest(["bank-statement", scope["company"], scope["currency"], scope["account"],
                       reference(row["reference_number"])])
    doc = frappe.get_doc({"doctype": DOCTYPE, **scope, **row, "import_key": identity,
                          "source_book": book, "source_order": 2147483647})
    doc.flags.cash_book_import = IMPORT_TOKEN
    return doc.insert()


def bank_statement_key(rows):
    facts = sorted([reference(row["reference_number"]), str(row["posting_date"]), row["direction"], row["amount"]]
                   for row in rows.values())
    return "Bank Excel " + digest(facts)


def _bank_history(rows, scope, for_update):
    dates = sorted(row["posting_date"] for row in rows.values())
    refs = [row["reference_number"] for row in rows.values()]
    journal = frappe.qb.DocType(DOCTYPE)
    fields = JOURNAL_FIELDS | set(MATCH_FIELDS) | {"modified", "owner"}
    query = (frappe.qb.from_(journal).select(*(journal[field] for field in sorted(fields)))
             .where(journal.company == scope["company"]).where(journal.currency == scope["currency"])
             .where((journal.account == scope["account"]) | journal.account.isnull() | (journal.account == ""))
             .where(journal.posting_date.between(dates[0], dates[-1]) | journal.reference_number.isin(refs))
             .orderby(journal.name))
    return (query.for_update() if for_update else query).run(as_dict=True)


def _transaction_facts(row):
    return str(row["posting_date"]), row["direction"], Decimal(str(row["amount"]))


def _same_movement(saved, bank, scope):
    return saved.account == scope["account"] and _transaction_facts(saved) == _transaction_facts(bank)
