"""Resolve the cash recipient without changing the saved commercial order."""

from copy import copy
from decimal import Decimal

import frappe


def cash_limits(names, company, cutoff, *, known_factory=False):
	"""Per-voucher cash factor and eligible allocation sign for release and commission."""
	if not names:
		return {}
	if not known_factory:
		names = [
			r[0]
			for r in frappe.db.sql(
				"""SELECT DISTINCT r.parent FROM `tabPayment Entry Reference` r
			LEFT JOIN `tabSales Invoice Item` i ON r.reference_doctype='Sales Invoice' AND i.parent=r.reference_name
			JOIN `tabSales Order` s ON s.name=CASE
				WHEN r.reference_doctype='Sales Order' THEN r.reference_name
				WHEN r.advance_voucher_type='Sales Order' THEN r.advance_voucher_no ELSE i.sales_order END
			WHERE r.parent IN %s AND s.custom_production_company=%s""",
				(tuple(names), company),
			)
		]
		if not names:
			return {}
	limits = {name: (1, Decimal(0)) for name in names}
	for r in frappe.db.sql(
		"""SELECT p.name,p.payment_type,p.source_exchange_rate,p.target_exchange_rate,
		p.base_received_amount,p.base_paid_amount,p.unallocated_amount, bank.account_type,
		(SELECT SUM(g.debit-g.credit) FROM `tabGL Entry` g WHERE g.voucher_type='Payment Entry'
		 AND g.voucher_no=p.name AND g.company=p.company AND g.account=bank.name AND g.is_cancelled=0 AND g.posting_date<=%s) AS posted,
		SUM(GREATEST(a.allocated_amount,0)) AS pos, SUM(GREATEST(-a.allocated_amount,0)) AS neg
		FROM `tabPayment Entry` p JOIN `tabPayment Entry Reference` a ON a.parent=p.name AND a.parenttype='Payment Entry' AND a.parentfield='references'
		LEFT JOIN `tabAccount` bank ON bank.name=IF(p.payment_type='Receive',p.paid_to,p.paid_from) AND bank.company=p.company
		WHERE p.docstatus=1 AND p.company=%s AND p.name IN %s GROUP BY p.name""",
		(cutoff, company, tuple(names)),
		as_dict=True,
	):
		incoming = r.payment_type == "Receive"
		sign = 1 if incoming or not r.neg else -1
		amount = r.pos if sign == 1 else r.neg
		rate = r.source_exchange_rate if incoming else r.target_exchange_rate
		if r.account_type not in ("Bank", "Cash") or not amount or not rate:
			continue
		posted = (r.posted or 0) * (1 if incoming else -1)
		cash = min(posted, r.base_received_amount if incoming else r.base_paid_amount)
		available = max(0, cash / rate - max(0, r.unallocated_amount or 0))
		limits[r.name] = sign, min(Decimal(1), Decimal(str(available)) / Decimal(str(amount)))
	return limits


def payment_source(order):
	factory = order.get("custom_production_company")
	if not factory or factory == order.company:
		return order
	order.check_permission("read")
	frappe.has_permission("Company", "read", doc=factory, throw=True)
	frappe.has_permission("Payment Entry", "create", throw=True)
	context = copy(order)
	context.company = factory
	context.cost_center = frappe.get_cached_value("Company", factory, "cost_center")
	context.letter_head = frappe.get_cached_value("Company", factory, "default_letter_head")
	return context


def order_cash_filter(company, customer, filters):
	"""Only expose a cross-company order if the user can read its original."""
	base = {
		"company": ["!=", company],
		"custom_production_company": company,
		"docstatus": 1,
		"customer": customer,
	}
	if (filters or {}).get("vouchers"):
		base["name"] = [
			"in",
			[r.get("voucher_no") for r in filters["vouchers"] if r.get("voucher_type") == "Sales Order"],
		]
	visible = []
	if frappe.has_permission("Company", "read", doc=company):
		names = (
			frappe.get_list("Sales Order", filters=base, pluck="name", limit_page_length=0)
			if frappe.has_permission("Sales Order", "read")
			else []
		)
		visible = [n for n in names if frappe.has_permission("Sales Order", "read", doc=n)]
	return (
		"((company=%s AND COALESCE(NULLIF(custom_production_company,''), company)=company)"
		" OR (custom_production_company=%s AND name IN %s))",
		(company, company, tuple(visible) or ("",)),
	)
