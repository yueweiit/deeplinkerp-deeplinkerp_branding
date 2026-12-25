"""Read a supplier statement from submitted native documents, without recreating journal rows."""

from collections import defaultdict
from decimal import Decimal

import frappe

from . import procurement_payables as ap
from . import procurement_services as services
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_payment_service as payment
from .purchase_repost_boundary import procurement_entry


@frappe.whitelist(methods=["GET"])
def statement(order: str):
	request, _ = services._assignment(terms.plain(order, required=True))
	if not rec.visible(request) or not all(
		frappe.has_permission(dt, "read") for dt in (ap.ORDER, ap.RECEIPT, ap.INVOICE, "Payment Entry")
	):
		terms.denied()
	po = payment._read(ap.ORDER, order, {"company", "supplier"})
	party = {"company": po.company, "supplier": po.supplier}
	totals = defaultdict(lambda: defaultdict(Decimal))
	lines, documents, shared = [], set(), []
	payment._require_fields("Purchase Order Item", {"qty", "received_qty", "rate"}, ap.ORDER)
	for row in _pages(ap.worklist, scope="all", purchase_type="Service", **party):
		key = (row["doctype"], row["name"])
		if row["docstatus"] != 1 or key in documents or row["doctype"] == ap.RECEIPT:
			continue
		if row["doctype"] == ap.ORDER:
			parent, state = services._assignment(row["name"])
			if not rec.visible(parent):
				continue
			native = payment._read(ap.ORDER, row["name"], {"items"})
			item = native.items[0]
			if state.get("deposit_vouchers") and frappe.has_permission("Journal Entry", "read"):
				for record in deposits(native, state):
					key_name = "deposit" if record["amount"] > 0 else "returned"
					totals[native.currency][key_name] += abs(record["amount"])
					lines.append(
						dict(
							doctype="Journal Entry",
							name=record["voucher"],
							currency=native.currency,
							orders=[native.name],
							total=record["amount"],
						)
					)
			accepted = payment.amount(item.received_qty) * payment.amount(item.rate)
			paid, pending = payment.amount(row["advance_paid"]), payment.amount(row["advance_open"])
			settled = totals[row["advance_currency"]]
			settled["advance"] += paid
			settled["applied"] += paid - pending
			settled["unapplied"] += pending
			totals[row["currency"]]["accepted_net"] += accepted
			lines.append(
				dict(
					doctype=ap.ORDER,
					name=row["name"],
					currency=row["currency"],
					qty=item.qty,
					accepted=item.received_qty,
					accepted_net=accepted,
					advance=paid,
					applied=paid - pending,
					advance_currency=row["advance_currency"],
				)
			)
		else:
			if row["warnings"] or len(row["orders"]) != 1 or row.get("shared"):
				shared.append(row["name"])
				continue
			parent, _ = services._assignment(row["orders"][0])
			if not rec.visible(parent):
				continue
			group = totals[row["currency"]]
			group["credit" if row["is_return"] else "invoiced"] += payment.amount(row["total"])
			group["outstanding"] += payment.amount(row["outstanding"])
			lines.append(
				{
					k: row[k]
					for k in ("doctype", "name", "currency", "orders", "total", "outstanding", "is_return")
				}
			)
		documents.add(key)
	transfers = []
	for pe in _pages(payment.get_payment_records, status="Submitted", **party):
		for ref in pe["references"]:
			if (ref["doctype"], ref["name"]) not in documents:
				continue
			refund = pe["payment_type"] == "Receive"
			amount = payment.amount(ref["allocated"])
			if refund:
				amount = abs(amount)
			totals[ref["currency"]]["refunds" if refund else "paid"] += amount
			transfers.append(
				dict(
					name=pe["name"],
					target=ref["name"],
					doctype=ref["doctype"],
					refund=refund,
					currency=ref["currency"],
					amount=amount,
					bank=pe["bank_account"],
					date=pe["posting_date"],
				)
			)
	_attach_banking(transfers, po.company)
	return {
		**party,
		"totals": [{"currency": currency, **values} for currency, values in sorted(totals.items())],
		"lines": lines,
		"transfers": transfers,
		"shared": shared,
	}


def _pages(reader, **query):
	start = 0
	while True:
		page = reader(**query, start=start, page_length=100)
		yield from page["rows"]
		start += len(page["rows"])
		if not page["rows"] or start >= page["total_count"]:
			return


def _attach_banking(transfers, company):
	names = {r["name"] for r in transfers}
	if not names:
		return
	banks, journals = defaultdict(list), defaultdict(list)
	if frappe.has_permission("Bank Transaction", "read") and payment.can_read_fields(
		"Bank Transaction Payments", {"payment_document", "payment_entry"}, "Bank Transaction"
	):
		for row in frappe.get_list(
			"Bank Transaction",
			filters=[
				["company", "=", company],
				["docstatus", "=", 1],
				["Bank Transaction Payments", "payment_document", "=", "Payment Entry"],
				["Bank Transaction Payments", "payment_entry", "in", sorted(names)],
			],
			pluck="name",
			distinct=True,
			limit=0,
		):
			for link in payment._read("Bank Transaction", row, {"payment_entries"}).payment_entries:
				if link.payment_document == "Payment Entry" and link.payment_entry in names:
					banks[link.payment_entry].append(row)
	# A matching amount or date alone must never identify a payment in the cash journal.
	if (
		"budget" in frappe.get_installed_apps()
		and frappe.db.exists("DocType", "CN Cash Journal Entry")
		and frappe.has_permission("CN Cash Journal Entry", "read")
	):
		from budget.api import bank_journal as journal

		if company in journal.allowed_companies():
			for row in frappe.get_list(
				journal.ENTRY,
				filters={"company": company, journal.VOID: 0, "reference_number": ["in", sorted(names)]},
				fields=["name", "reference_number", journal.BOOK_FIELD],
				limit=0,
			):
				if row.get(journal.BOOK_FIELD):
					journals[row.reference_number].append(row.name)
	for row in transfers:
		row.update(bank_records=banks[row["name"]], journal_records=journals[row["name"]])


def _deposit_voucher(doc, company, currency):
	"""The two legs of a deposit are a bank/cash movement and a recoverable asset."""
	payment._require_fields(
		"Journal Entry Account",
		{
			"account",
			"account_currency",
			"debit_in_account_currency",
			"credit_in_account_currency",
			"party",
			"party_type",
		},
		"Journal Entry",
	)
	if (
		doc.docstatus != 1
		or doc.company != company
		or len(doc.accounts) != 2
		or any(r.account_currency != currency for r in doc.accounts)
	):
		terms.fail("Choose a submitted deposit voucher for the same company and currency.")
	bank = asset = None
	for row in doc.accounts:
		account = frappe.get_cached_doc("Account", row.account)
		if account.account_type in ("Bank", "Cash"):
			bank = row
		elif account.root_type == "Asset" and account.account_type not in (
			"Receivable",
			"Stock",
			"Fixed Asset",
			"Tax",
		):
			asset = row
	if not asset or not bank:
		terms.fail("Choose a deposit voucher with a bank and a refundable asset account.")
	amount = payment.amount(asset.debit_in_account_currency) - payment.amount(
		asset.credit_in_account_currency
	)
	if not amount or amount != payment.amount(bank.credit_in_account_currency) - payment.amount(
		bank.debit_in_account_currency
	):
		terms.fail("The deposit and bank movement must balance.")
	return {"voucher": doc.name, "date": doc.posting_date, "amount": amount, "account": asset.account}


def deposits(po, state):
	rows = []
	for name in state.get("deposit_vouchers", []):
		doc = payment._read("Journal Entry", name, {"posting_date", "accounts", "company"})
		if doc.docstatus == 1:
			rows.append(_deposit_voucher(doc, po.company, po.currency))
	return rows


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def attach_deposit(order: str, voucher: str):
	"""Finance links a posted voucher. Neither its amount nor direction comes from Desk."""
	if not frappe.has_permission("Journal Entry", "submit"):
		terms.denied()
	order = terms.plain(order, required=True)
	voucher = terms.plain(voucher, required=True)
	po = payment._read(ap.ORDER, order, {"company", "supplier", "currency"})
	request, state = services._assignment(order, lock=True)
	if not rec.visible(request) or po.docstatus != 1:
		terms.denied()
	keys = state.setdefault("deposit_vouchers", [])
	if voucher in keys:
		return request.name
	doc = frappe.get_doc("Journal Entry", voucher, for_update=True)
	doc.check_permission("read")
	payment._require_fields("Journal Entry", {"accounts", "company", "posting_date"})
	value = _deposit_voucher(doc, po.company, po.currency)
	if any(r.party and (r.party_type != "Supplier" or r.party != po.supplier) for r in doc.accounts):
		terms.fail("The deposit belongs to another supplier.")
	if frappe.db.sql(
		"""
		SELECT name FROM `tabDLP Sourcing Request`
		WHERE JSON_CONTAINS(payload, JSON_QUOTE(%s), '$.deposit_vouchers') LIMIT 1 FOR UPDATE
	""",
		voucher,
	):
		terms.fail("This deposit voucher already belongs to another order.")
	prior = deposits(po, state)
	# A later refund may already have used the deposit when linking a backdated voucher.
	daily = defaultdict(Decimal)
	for movement in [*prior, value]:
		if movement["account"] == value["account"]:
			daily[movement["date"]] += movement["amount"]
	balance = Decimal(0)
	for date in sorted(daily):
		balance += daily[date]
		if balance < 0:
			terms.fail("The refund exceeds the deposit balance.")
	keys.append(voucher)
	return rec.persist(request, state, "service_deposit", order=order, voucher=voucher)
