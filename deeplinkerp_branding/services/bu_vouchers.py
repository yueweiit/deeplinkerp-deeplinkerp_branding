"""Native accounting only. A procurement approval never moves money or submits a voucher."""

from contextvars import ContextVar
from decimal import Decimal, InvalidOperation

import frappe
from frappe.utils import today

from . import purchase_payment_service as payments
from .operations import _allow, _check, _string
from .procurement_agency import cents

authorized = ContextVar("bu_approved_vouchers", default=None)
PI = "Purchase Invoice"
PE = "Payment Entry"
JE = "Journal Entry"


def bank(company, name, currency):
	b = payments._read("Bank Account", name, {"company", "account", "disabled", "is_company_account"})
	_allow(b.company == company and b.is_company_account and not b.disabled and b.account)
	payments._bank_account(b.account, company, currency)
	return b.account


def _rate(value, currency, base):
	if currency == base:
		return 1
	try:
		rate = Decimal(str(value))
	except InvalidOperation:
		rate = Decimal(0)
	_check(
		rate.is_finite() and 0 < rate < 1000000 and rate == round(rate, 9),
		f"请核实汇率：1 {currency} 折合多少 {base}",
		f"Verifica el tipo de cambio: 1 {currency} en {base}",
	)
	return float(rate)


def conversion(pi, pay, data):
	bill = frappe.get_cached_value("Company", pi.company, "default_currency")
	payer = frappe.get_cached_value("Company", pay["payer"], "default_currency")
	bank_cur = frappe.get_cached_value("Account", pay["account"], "account_currency")
	_check(
		bank_cur in (pi.currency, payer),
		"请选择发票币种或付款公司本位币账户",
		"Selecciona una cuenta en la moneda de factura o en la moneda base de la pagadora",
	)
	bill_rate = _rate(data.get("bill_rate"), pi.currency, bill)
	payer_rate = bill_rate if payer == bill else _rate(data.get("payer_rate"), pi.currency, payer)
	value = Decimal(pay["amount"]) / 100
	carry = (
		cents(pi.outstanding_amount)
		if pi.party_account_currency == bill
		else cents(value * Decimal(str(pi.conversion_rate)))
	)
	book = cents(value * Decimal(str(bill_rate)))
	out = cents(value * Decimal(str(payer_rate)))
	_check(min(out, book, carry) > 0)
	diff = book - carry
	exchange = None
	if diff:
		exchange = data.get("exchange") or frappe.get_cached_value(
			"Company", pi.company, "exchange_gain_loss_account"
		)
		_check(exchange, "请选择汇兑损益科目", "Selecciona la cuenta de diferencias cambiarias")
		ac = frappe.get_doc("Account", exchange)
		ac.check_permission("read")
		_check(
			ac.company == pi.company
			and not ac.disabled
			and not ac.is_group
			and ac.account_currency == bill
			and ac.root_type in ("Expense", "Income"),
			"汇兑损益科目无效",
			"Cuenta de diferencia cambiaria no válida",
		)
	return dict(
		bill=bill,
		payer=payer,
		bill_rate=bill_rate,
		payer_rate=payer_rate,
		book=book,
		out=out,
		bank_currency=bank_cur,
		bank_amount=out if bank_cur == payer else pay["amount"],
		diff=diff,
		exchange=exchange,
		carry=carry,
	)


def clearing(company, name, root, currency):
	ac = payments._read(
		"Account", name, {"company", "disabled", "is_group", "root_type", "account_type", "account_currency"}
	)
	_check(
		ac.company == company
		and not ac.disabled
		and not ac.is_group
		and ac.account_currency == currency
		and ac.root_type == root
		and ac.account_type in ("", None, "Current Asset", "Current Liability"),
		"请选择对应公司同币种的非统驭往来明细科目",
		"Elige una cuenta auxiliar de enlace en la empresa y moneda correctas",
	)
	return ac.name


def draft(pi, pay, reference, date):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	ref = _string(reference, 100)
	account = bank(pay["payer"], pay["bank"], pay.get("fx", {}).get("bank_currency", pi.currency))
	value = pay["amount"] / 100
	if pi.company == pay["payer"]:
		doc = get_payment_entry(PI, pi.name, bank_account=account, bank_amount=value)
		doc.update(dict(posting_date=date, reference_no=ref, reference_date=date, bank_account=pay["bank"]))
		doc.insert()
		_check(
			doc.paid_from == account
			and cents(doc.paid_amount) == pay["amount"]
			and len(doc.references) == 1
			and cents(doc.references[0].allocated_amount) == pay["amount"]
			and doc.references[0].reference_name == pi.name
		)
		docs = [doc]
	else:
		fx = pay.get("fx") or conversion(pi, pay, {})
		_check(
			fx == conversion(pi, pay, fx),
			"汇率或金额已变化，请退回重审",
			"El importe o tipo de cambio cambió, devuelve la solicitud.",
		)
		ar = clearing(pay["payer"], pay["ar"], "Asset", fx["payer"])
		ap = clearing(pi.company, pay["ap"], "Liability", fx["bill"])
		parties = [
			dict(
				account=pi.credit_to,
				party_type="Supplier",
				party=pi.supplier,
				reference_type=PI,
				reference_name=pi.name,
				debit_in_account_currency=pi.outstanding_amount,
				exchange_rate=pi.conversion_rate,
			),
			dict(account=ap, credit_in_account_currency=fx["book"] / 100),
		]
		if fx["diff"]:
			delta = fx["diff"] / 100
			parties.append(
				dict(
					account=fx["exchange"],
					debit_in_account_currency=max(0, delta),
					credit_in_account_currency=max(0, -delta),
					cost_center=frappe.get_cached_value("Company", pi.company, "cost_center"),
				)
			)
		funds = [
			dict(account=ar, debit_in_account_currency=fx["out"] / 100),
			dict(
				account=account,
				credit_in_account_currency=fx["bank_amount"] / 100,
				exchange_rate=fx["payer_rate"],
			),
		]
		docs = []
		for company, rows in [(pi.company, parties), (pay["payer"], funds)]:
			doc = frappe.new_doc(JE)
			doc.update(
				dict(
					company=company,
					voucher_type="Journal Entry",
					posting_date=date,
					multi_currency=1,
					cheque_no=ref,
					cheque_date=date,
					user_remark=f"{pi.name} · {pi.company} / {pay['payer']} · {ref}",
				)
			)
			for line in rows:
				doc.append("accounts", line)
			doc.insert()
			_check(
				cents(doc.total_debit) == cents(doc.total_credit)
				and cents(doc.accounts[0].debit) == (fx["carry"] if company == pi.company else fx["out"])
			)
			docs.append(doc)
	return [dict(doctype=d.doctype, name=d.name, modified=str(d.modified)) for d in docs]


def handoff(pi, pay, clerk):
	"""Only a preparer with the native sharing rights can hand off this approved payment."""
	from frappe.share import add, get_share_name

	def grant(doctype, name, submit=False):
		permission = "submit" if submit else "read"
		if not name or frappe.has_permission(doctype, permission, doc=name, user=clerk):
			return
		_check(
			not get_share_name(doctype, name, clerk, 0),
			"已有单独授权，请先核实凭证权限",
			"Ya hay un permiso individual. Verifica el acceso.",
		)
		add(doctype, name, user=clerk, read=1, write=int(submit), submit=int(submit), notify=0)
		_allow(frappe.has_permission(doctype, permission, doc=name, user=clerk, throw=False))

	if pi.company == pay["payer"]:
		grant(PI, pi.name)
		sources = {("Purchase Receipt", r.purchase_receipt) for r in pi.items if r.purchase_receipt}
		warehouses = {r.warehouse for r in pi.items if r.warehouse}
		for kind, name in sorted(sources):
			receipt = frappe.get_doc(kind, name)
			_allow(
				receipt.docstatus == 1 and receipt.company == pi.company and receipt.supplier == pi.supplier
			)
			grant(kind, name)
			warehouses.update(r.warehouse for r in receipt.items if r.warehouse)
		for name in {r.purchase_order for r in pi.items if r.purchase_order}:
			po = frappe.get_doc("Purchase Order", name)
			_allow(po.docstatus == 1 and po.company == pi.company and po.supplier == pi.supplier)
			grant("Purchase Order", name)
			warehouses.update(r.warehouse for r in po.items if r.warehouse)
		for warehouse in warehouses:
			_allow(frappe.get_cached_value("Warehouse", warehouse, "company") == pi.company)
			grant("Warehouse", warehouse)
	for voucher in pay["vouchers"]:
		grant(voucher["doctype"], voucher["name"], submit=True)


def post(pay):
	_check(pay.get("vouchers"))
	docs = []
	for row in pay["vouchers"]:
		doc = frappe.get_doc(row["doctype"], row["name"], for_update=True)
		doc.check_permission("submit")
		_check(
			doc.docstatus == 0 and str(doc.modified) == row["modified"],
			"凭证已变更，请先退回重审",
			"El comprobante cambió. Devuelve la solicitud para revisión",
		)
		docs.append(doc)
	token = authorized.set(docs)
	try:
		for doc in docs:
			doc.submit()
	finally:
		authorized.reset(token)


def movements(pay):
	if pay.get("status") != "paid":
		return []
	v = pay["vouchers"][-1]
	rows = frappe.get_all(
		"Bank Transaction Payments",
		filters={"payment_document": v["doctype"], "payment_entry": v["name"], "docstatus": 1},
		fields=["parent", "allocated_amount"],
	)
	return [
		dict(name=r.parent, amount=cents(r.allocated_amount))
		for r in rows
		if frappe.db.exists(
			"Bank Transaction", {"name": r.parent, "bank_account": pay["bank"], "docstatus": 1}
		)
	]


def posted(pay):
	return pay.get("status") == "paid" and all(
		frappe.db.get_value(r["doctype"], r["name"], "docstatus") == 1 for r in pay["vouchers"]
	)


def delegated(pay, scope):
	return (
		pay["code"] in scope.grants["bank-match"]
		and pay["code"] in scope.grants["cashier"]
		and scope.user == (pay.get("registrar") or pay.get("cashier"))
		and scope.user not in (pay["applicant"], pay["approver"])
		and pay["payer"] == scope.companies[pay["code"]]
	)


def withdrawals(pay, currency, remaining):
	currency = pay.get("fx", {}).get("bank_currency", currency)
	_allow(bank(pay["payer"], pay["bank"], currency) == pay["account"])
	v = pay["vouchers"][-1]
	frappe.get_doc(v["doctype"], v["name"]).check_permission("read")
	bt = frappe.qb.DocType("Bank Transaction")
	lines = frappe.qb.DocType("Bank Transaction Payments")
	return (
		frappe.qb.from_(bt)
		.left_join(lines)
		.on(lines.parent == bt.name)
		.select(bt.name, bt.date, bt.unallocated_amount)
		.where(
			(bt.company == pay["payer"])
			& (bt.bank_account == pay["bank"])
			& (bt.currency == currency)
			& (bt.docstatus == 1)
			& (bt.deposit == 0)
			& (bt.withdrawal > 0)
			& lines.name.isnull()
			& (bt.unallocated_amount > 0)
			& (bt.unallocated_amount <= Decimal(remaining) / 100)
		)
		.orderby(bt.date, order=frappe.qb.desc)
		.orderby(bt.name)
		.run(as_dict=True)
	)


def match(pay, transaction, currency, scope):
	from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers
	from frappe.share import add_docshare, get_share_name

	v = pay["vouchers"][-1]
	frappe.get_doc(v["doctype"], v["name"], for_update=True).check_permission("read")
	currency = pay.get("fx", {}).get("bank_currency", currency)
	bt = frappe.get_doc("Bank Transaction", _string(transaction, 140), for_update=True)
	restricted = not bt.has_permission("write") or not bt.has_permission("submit")
	if restricted:
		_allow(delegated(pay, scope) and bt.company == pay["payer"] and bt.bank_account == pay["bank"])
		_allow(bank(pay["payer"], pay["bank"], currency) == pay["account"])
		_allow(not get_share_name(bt.doctype, bt.name, scope.user, 0))
	rows = movements(pay)
	amount = cents(bt.unallocated_amount)
	_check(
		posted(pay)
		and bt.docstatus == 1
		and bt.bank_account == pay["bank"]
		and not bt.deposit
		and bt.withdrawal > 0
		and bt.currency == currency
		and not bt.payment_entries
		and 0
		< amount
		<= pay.get("fx", {}).get("bank_amount", pay["amount"]) - sum(r["amount"] for r in rows),
		"请选择同账户、同币种、未核销且不超过待核金额的支出流水",
		"Elige un retiro sin conciliar de la misma cuenta y moneda que no supere el saldo",
	)
	import json

	# Updating a submitted withdrawal requires submit. Only this locked row, inside act's savepoint.
	if restricted:
		grant = add_docshare(
			bt.doctype, bt.name, user=scope.user, submit=1, flags={"ignore_share_permission": True}
		)
	reconcile_vouchers(bt.name, json.dumps([dict(payment_doctype=v["doctype"], payment_name=v["name"])]))
	if restricted:
		grant.write = grant.submit = 0
		grant.save()
	_check(dict(name=bt.name, amount=amount) in movements(pay))
