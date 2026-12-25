"""One native supplier voucher per actual Operations cashier registration."""

from contextvars import ContextVar

import frappe

from . import operations as op
from .procurement_agency import cents
from .procurement_settlement import ACCEPTANCE, PI, PO, enabled, enrolled

_registering = ContextVar("procurement_cashier_entry", default=None)
PE = "Payment Entry"


def registering(doc, orders):
	pair = _registering.get()
	return bool(pair and pair[0] is doc and set(orders) == pair[1])


def targets(doc, order, amount, pending=0):
	"""Only real, finance-confirmed liabilities or a PO advance. Values are in cents."""
	if not enabled():
		return []
	po = frappe.get_doc(PO, order, for_update=True)
	if not enrolled(po) and not frappe.db.exists(ACCEPTANCE, {"purchase_order": order}):
		return []
	op._check(
		op.COMPANIES[doc["payer"]] == po.company
		and po.currency == doc["cur"]
		and po.party_account_currency in ("", None, po.currency),
		"跨公司或需换汇的订单请从采购应付核对往来科目和汇率。",
		"Verifica las cuentas y divisas en Cuentas por pagar.",
	)
	from .procurement_payables import cashier_position

	position = cashier_position(po, lock=True)
	if doc["nature"] == "advance":
		from .procurement_payables import advance_balance

		balance = advance_balance(po, position=position)
		op._check(
			balance["currency"] == po.currency and amount + pending <= cents(balance["outstanding"]),
			"申请超过可预付余额。",
			"El anticipo supera el saldo disponible.",
		)
		return [(PO, order, amount)]
	records = frappe.get_all(
		ACCEPTANCE,
		filters={"purchase_order": order, "status": "Approved"},
		pluck="invoice",
		order_by="creation asc, name asc",
	)
	remaining, result, available = amount, [], 0
	from .procurement_payables import open_advance
	from .procurement_project_control import retained

	op._check(not open_advance(po), "请先在应付中核销订单预付。", "Aplica el anticipo antes de pagar.")
	for name in dict.fromkeys(value for value in records if value):
		invoice = frappe.get_doc(PI, name, for_update=True)
		if invoice.docstatus != 1 or invoice.on_hold or invoice.is_return or invoice.outstanding_amount <= 0:
			continue
		op._check(
			(invoice.company, invoice.supplier, invoice.currency, invoice.party_account_currency)
			== (po.company, po.supplier, po.currency, po.currency)
			and all(i.purchase_order == order for i in invoice.items)
		)
		due = max(0, cents(invoice.outstanding_amount) - cents(retained(invoice)))
		if position:
			op._check(name in position["shares"])
			due = max(0, due - cents(position["shares"][name]))
		available += due
		part = min(remaining, due)
		if part:
			result.append((PI, name, part))
			remaining -= part
	op._check(
		not remaining and available >= amount + pending,
		"超过财务已确认的应付余额。提前付款请选择订单预付。",
		"Saldo confirmado insuficiente. Para anticipos selecciona Anticipo.",
	)
	return result


def register(doc):
	# Called after the original Operations controls, never from an approval callback.
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	refs, names = [], set()
	for row in doc["orders"]:
		items = targets(doc, row["name"], row["sum"])
		if items:
			names.add(row["name"])
			refs.extend(items)
	if not names:
		return
	op._check(
		len(names) == len(doc["orders"]), "新旧订单请分开办理。", "Separa las órdenes anteriores y nuevas."
	)
	company = op.COMPANIES[doc["payer"]]
	banks = frappe.get_list(
		"Bank Account",
		filters={"company": company, "is_company_account": 1, "disabled": 0},
		fields=["name", "account"],
		limit=0,
	)
	account = next(
		(b for b in banks if b.account and op._digest(b.name + "|" + b.account)[:20] == doc["bank"]), None
	)
	op._check(
		account and frappe.get_cached_value("Account", account.account, "account_currency") == doc["cur"],
		"请核对本公司付款账户和币种。",
		"Revisa la cuenta y moneda de la empresa.",
	)
	op._check(
		not frappe.db.exists(PE, {"company": company, "reference_no": doc["ref"], "docstatus": ["<", 2]}),
		"付款参考号已有收付款单，请核对原记录。",
		"La referencia ya tiene un pago. Revisa el registro.",
	)
	total = sum(r[2] for r in refs)
	op._check(total == sum(p["sum"] for p in doc["parts"]))
	kind, name, _ = refs[0]
	entry = get_payment_entry(kind, name, bank_account=account.account, bank_amount=total / 100)
	entry.update(
		dict(
			posting_date=doc["paid_on"],
			reference_no=doc["ref"],
			reference_date=doc["paid_on"],
			bank_account=account.name,
			paid_amount=total / 100,
			received_amount=total / 100,
		)
	)
	entry.set("references", [])
	for typ, key, value in refs:
		entry.append(
			"references", dict(reference_doctype=typ, reference_name=key, allocated_amount=value / 100)
		)
	entry.set_missing_ref_details(force=True)
	op._check(
		entry.company == company
		and entry.party == doc["payee"]
		and entry.paid_from == account.account
		and entry.paid_from_account_currency == entry.paid_to_account_currency == doc["cur"]
	)
	token = _registering.set((entry, names))
	try:
		entry.insert()
		entry.submit()
	finally:
		_registering.reset(token)
	op._check(
		cents(entry.paid_amount) == total
		and not entry.unallocated_amount
		and [(r.reference_doctype, r.reference_name, cents(r.allocated_amount)) for r in entry.references]
		== refs
	)
	doc["purchase_voucher"] = entry.name
