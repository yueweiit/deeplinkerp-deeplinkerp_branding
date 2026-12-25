"""Trace confirmed agency collections without duplicating cash at the receiving factory."""

from decimal import Decimal

import frappe
from frappe.utils import getdate

from .lemos_orders import dispatch_order, hold_commercial_order
from .mexico_factory import MOLDES, SUFFIX, YUEWEI, load_catalog

# These four receipts have an explicit ownership instruction and are already allocated.
CONFIRMED = {
	"ACC-PAY-2026-00037": ("SAL-ORD-2026-00347", Decimal("88044")),
	"ACC-PAY-2026-00038": ("SAL-ORD-2026-00343", Decimal("22800")),
	"ACC-PAY-2026-00039": ("SAL-ORD-2026-00344", Decimal("594000")),
	"ACC-PAY-2026-00040": ("SAL-ORD-2026-00342", Decimal("55200")),
}


def clearing_account(company):
	source = company == YUEWEI
	label = "Por pagar a YW MOLDES" if source else "Por cobrar a YUEWEI MX"
	parent = ("Current Liabilities" if source else "Current Assets") + SUFFIX[company]
	name = label + SUFFIX[company]
	if not frappe.db.exists("Account", name):
		doc = frappe.get_doc(
			dict(
				doctype="Account",
				company=company,
				account_name=label,
				parent_account=parent,
				is_group=0,
				account_currency="MXN",
			)
		)
		doc.insert()
		if doc.name != name:
			raise ValueError(f"Account name mismatch: {doc.name}")
	meta = frappe.db.get_value(
		"Account",
		name,
		["company", "parent_account", "is_group", "disabled", "account_currency"],
		as_dict=True,
	)
	if (meta.company, meta.parent_account, meta.is_group, meta.disabled, meta.account_currency) != (
		company,
		parent,
		0,
		0,
		"MXN",
	):
		raise ValueError(f"Invalid clearing account {name}")
	return name


def book_confirmed_collections():
	catalog = load_catalog()
	clearing = {co: clearing_account(co) for co in (YUEWEI, MOLDES)}
	result = []
	for receipt, (order_id, approved) in CONFIRMED.items():
		pe = frappe.get_doc("Payment Entry", receipt, for_update=True)
		order = frappe.get_doc("Sales Order", order_id, for_update=True)
		refs = [
			(r.reference_doctype, r.reference_name, Decimal(str(r.allocated_amount))) for r in pe.references
		]
		if (
			pe.docstatus,
			pe.payment_type,
			pe.company,
			pe.party_type,
			pe.party,
			pe.paid_from_account_currency,
			pe.paid_to_account_currency,
		) != (1, "Receive", YUEWEI, "Customer", order.customer, "MXN", "MXN"):
			raise ValueError(f"Original receipt or allocation changed: {receipt}")
		if (
			order.company != YUEWEI
			or order.currency != "MXN"
			or any(catalog.assign(i.item_code).company != MOLDES for i in order.items)
		):
			raise ValueError(f"Order ownership changed: {order_id}")
		cash = frappe.db.sql(
			"""SELECT account,debit,credit FROM `tabGL Entry` WHERE voucher_type='Payment Entry'
			AND voucher_no=%s AND is_cancelled=0""",
			receipt,
		)
		if len(cash) != 2 or {a: Decimal(str(dr)) - Decimal(str(cr)) for a, dr, cr in cash} != {
			pe.paid_to: approved,
			pe.paid_from: -approved,
		}:
			raise ValueError(f"Original GL mismatch: {receipt}")
		if Decimal(str(order.grand_total)) != approved or len(refs) != 1:
			raise ValueError(f"Order or receipt has already been fulfilled: {receipt}")
		[target_order] = dispatch_order(order)
		hold_commercial_order(order)
		factory = frappe.get_doc("Sales Order", target_order)
		if (
			factory.custom_process_status == "Pending Deposit Confirmation"
			and order.custom_process_status == "Pending Production"
		):
			from crm_integration.crm_integration.sales_order import set_process_status

			set_process_status(factory, order.custom_process_status)
		names = [
			"MX-COBRO-" + receipt.removeprefix("ACC-PAY-") + SUFFIX[co].replace(" ", "")
			for co in (YUEWEI, MOLDES)
		]
		original = refs == [("Sales Order", order_id, approved)]
		if not original and (
			refs != [("Journal Entry", names[0], approved)]
			or pe.references[0].advance_voucher_type != "Sales Order"
			or pe.references[0].advance_voucher_no != order_id
		):
			raise ValueError(f"Original receipt or allocation changed: {receipt}")
		journals = []
		for company in (YUEWEI, MOLDES):
			source = company == YUEWEI
			name = names[len(journals)]
			party_acct = (
				pe.paid_from
				if source
				else frappe.get_cached_value("Company", MOLDES, "default_receivable_account")
			)
			if frappe.db.get_value("Account", party_acct, "account_currency") != "MXN":
				raise ValueError(f"Account currency mismatch: {party_acct}")
			entries = [
				dict(
					account=party_acct,
					party_type="Customer",
					party=pe.party,
					is_advance="No" if source else "Yes",
					reference_type=None if source else "Sales Order",
					reference_name=None if source else target_order,
					debit_in_account_currency=approved if source else 0,
					credit_in_account_currency=0 if source else approved,
				),
				dict(
					account=clearing[company],
					debit_in_account_currency=0 if source else approved,
					credit_in_account_currency=approved if source else 0,
				),
			]
			if not frappe.db.exists("Journal Entry", name):
				journal = frappe.get_doc(
					dict(
						doctype="Journal Entry",
						voucher_type="Inter Company Journal Entry",
						posting_date=getdate(),
						company=company,
						accounts=entries,
						inter_company_journal_entry_reference=None if source else journals[0],
						user_remark=f"Cobro por cuenta de YW MOLDES · {receipt} · {order_id} · {order.custom_crm_order_no or ''}",
					)
				)
				journal.insert(set_name=name)
				journal.submit()
			posted = frappe.get_doc("Journal Entry", name)
			ledger = frappe.db.sql(
				"""SELECT account,party,debit,credit FROM `tabGL Entry`
				WHERE voucher_type='Journal Entry' AND voucher_no=%s AND is_cancelled=0""",
				name,
			)
			measured = {
				(account, party or ""): Decimal(str(dr)) - Decimal(str(cr))
				for account, party, dr, cr in ledger
			}
			expected = {
				(entry["account"], entry.get("party", "")): Decimal(str(entry["debit_in_account_currency"]))
				- Decimal(str(entry["credit_in_account_currency"]))
				for entry in entries
			}
			if (
				posted.company != company
				or posted.docstatus != 1
				or receipt not in posted.user_remark
				or len(ledger) != 2
				or measured != expected
			):
				raise ValueError(f"Clearing GL does not balance: {name}")
			journals.append(name)
		if original:
			apply_original_receipt(pe, journals[0], approved)
		verify_advance(pe, order_id, target_order, journals, approved)
		result.append(
			dict(
				receipt=receipt,
				order=order_id,
				factory_order=target_order,
				external=order.custom_crm_order_no,
				amount=str(approved),
				journals=journals,
			)
		)
	return result


def apply_original_receipt(pe, journal, amount):
	from erpnext.accounts.utils import reconcile_against_document

	value = float(amount)
	reconcile_against_document(
		[
			frappe._dict(
				voucher_type="Payment Entry",
				voucher_no=pe.name,
				voucher_detail_no=pe.references[0].name,
				against_voucher_type="Journal Entry",
				against_voucher=journal,
				account=pe.paid_from,
				party_type="Customer",
				party=pe.party,
				dr_or_cr="credit_in_account_currency",
				is_advance="Yes",
				unreconciled_amount=value,
				unadjusted_amount=value,
				allocated_amount=value,
				outstanding_amount=value,
				grand_total=value,
				exchange_rate=1,
				difference_amount=0,
			)
		]
	)


def verify_advance(pe, source_order, target_order, journals, approved):
	from erpnext.controllers.accounts_controller import (
		get_advance_journal_entries,
		get_advance_payment_entries,
	)

	refs = frappe.get_all(
		"Payment Entry Reference",
		filters={"parent": pe.name},
		fields=[
			"reference_doctype",
			"reference_name",
			"allocated_amount",
			"advance_voucher_type",
			"advance_voucher_no",
		],
	)
	if len(refs) != 1 or (
		refs[0].reference_doctype,
		refs[0].reference_name,
		Decimal(str(refs[0].allocated_amount)),
		refs[0].advance_voucher_type,
		refs[0].advance_voucher_no,
	) != ("Journal Entry", journals[0], approved, "Sales Order", source_order):
		raise ValueError(f"Receipt still available twice: {pe.name}")
	source = get_advance_payment_entries("Customer", pe.party, [pe.paid_from], "Sales Order", [source_order])
	if any(r.reference_name == pe.name for r in source):
		raise ValueError(f"The old customer advance is still selectable: {pe.name}")
	receivable = frappe.get_cached_value("Company", MOLDES, "default_receivable_account")
	target = get_advance_journal_entries(
		"Customer", pe.party, [receivable], "credit_in_account_currency", "Sales Order", [target_order], False
	)
	available = sum(
		(
			Decimal(str(r.amount))
			for r in target
			if r.reference_name == journals[1] and r.against_order == target_order
		),
		Decimal(0),
	)
	applied = frappe.db.sql(
		"""SELECT COALESCE(SUM(a.credit_in_account_currency),0) FROM `tabJournal Entry Account` a
		JOIN `tabSales Invoice` si ON si.name=a.reference_name AND si.docstatus=1 AND si.company=%s AND si.customer=%s
		WHERE a.parent=%s AND a.reference_type='Sales Invoice' AND a.advance_voucher_type='Sales Order' AND a.advance_voucher_no=%s""",
		(MOLDES, pe.party, journals[1], target_order),
	)[0][0]
	if available + Decimal(str(applied)) != approved:
		raise ValueError(f"Target advance unavailable: {target_order}")
	outstanding = frappe.db.sql(
		"""SELECT COALESCE(SUM(amount_in_account_currency),0) FROM `tabPayment Ledger Entry`
		WHERE company=%s AND account=%s AND party_type='Customer' AND party=%s AND delinked=0
		AND against_voucher_type='Journal Entry' AND against_voucher_no=%s""",
		(YUEWEI, pe.paid_from, pe.party, journals[0]),
	)[0][0]
	if Decimal(str(outstanding)) != 0:
		raise ValueError(f"Source journal is still outstanding: {journals[0]}")
