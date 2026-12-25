"""Project the three native customer ledgers into one Lemos statement by currency and cutoff."""

from decimal import Decimal

import frappe

from .factory_statement_history import statement_books
from .lemos_collections import CONFIRMED
from .mexico_factory import LEMOS, MOLDES, SUFFIX, YUEWEI


def settlement_journals(receipt):
	return tuple(
		"MX-COBRO-" + receipt.removeprefix("ACC-PAY-") + SUFFIX[co].replace(" ", "")
		for co in (YUEWEI, MOLDES)
	)


def consolidated_statement(customer, currency, start, end):
	from crm_integration.crm_integration import statement_ledger as native

	native._require_customer(LEMOS, customer)
	start, end = native._period(start, end)
	currency = native._currency(currency)
	companies = (LEMOS, YUEWEI, MOLDES)
	for company in companies:
		native._require_customer(company, customer)
	parts = [
		native._statement(company, customer, currency, start, end, book)
		for company, book in statement_books(companies, customer, end)
	]
	all_orders = [r["name"] for data in parts for r in data["orders"]]
	rows = (
		frappe.get_all(
			"Sales Order",
			filters={"name": ["in", all_orders]},
			fields=[
				"name",
				"company",
				"creation",
				"custom_factory_parent",
				"custom_factory_residual",
				"custom_agency_order_no",
				"custom_crm_order_no",
			],
			limit_page_length=0,
		)
		if all_orders
		else []
	)
	orders = {r.name: r for r in rows}
	from frappe.utils import getdate

	future = {r.name for r in rows if r.custom_factory_parent and getdate(r.creation) > end}
	parents = {r.custom_factory_parent for r in rows if r.custom_factory_parent and r.name not in future}
	residuals = {
		name: Decimal(0) for name in parents if name in orders and orders[name].custom_factory_residual
	}
	for part in parts:
		for row in part["orders"]:
			owner = orders.get(row["name"])
			if owner and owner.custom_factory_parent in residuals and owner.name not in future:
				residuals[owner.custom_factory_parent] += Decimal(str(row["amount"]))
	movements = movement_orders(parts, orders, end)
	transfers = {}
	mirrors = set()
	for receipt, (source, _) in CONFIRMED.items():
		if source not in parents:
			continue
		names = settlement_journals(receipt)
		if (
			frappe.db.count(
				"Journal Entry", {"name": ["in", names], "docstatus": 1, "posting_date": ["<=", end]}
			)
			== 2
		):
			transfers[receipt] = source
			mirrors.update(names)
	out = dict(parts[0], company=LEMOS, consolidated=True)
	for key in ("orders", "deliveries", "receivables", "advances", "transactions"):
		out[key] = []
		for data in parts:
			for raw in data[key]:
				row = dict(raw, factory_company=data["company"])
				name = row["name"]
				if (
					key == "orders" and (name in future or (name in parents and name not in residuals))
				) or name in mirrors:
					continue
				if key == "orders":
					if name in residuals and not row.get("original_company"):
						row["amount"] = float(Decimal(str(row["amount"])) - residuals[name])
					row["agency_order"] = (
						orders[name].custom_agency_order_no or orders[name].custom_crm_order_no or name
					)
				else:
					if "orders" in row and row.get("doctype") == "Delivery Note":
						ids = row["orders"]
					else:
						ids = (
							(row.get("order") or "").split(", ")
							if row.get("order")
							else sorted(movements.get((row.get("doctype"), name), set()))
						)
					row["agency_order"] = ", ".join(
						dict.fromkeys(
							(orders[n].custom_agency_order_no or orders[n].custom_crm_order_no or n)
							for n in ids
							if n in orders
						)
					)
				if name in transfers:
					row.update(
						factory_company=MOLDES,
						agency_order=orders[transfers[name]].custom_crm_order_no or transfers[name],
					)
				out[key].append(row)
	out["transactions"].sort(key=lambda r: (r["date"], r["name"]))
	out["orders"].sort(key=lambda r: (r["date"], r["agency_order"], r["factory_company"]), reverse=True)
	out["totals"] = total_balances(parts)
	return out


def total_balances(parts):
	result = {}
	for key in parts[0]["totals"]:
		values = [p["totals"][key] for p in parts]
		result[key] = None if None in values else float(sum(Decimal(str(v)) for v in values))
	return result


def movement_orders(parts, orders, cutoff):
	from collections import defaultdict

	from frappe.utils import getdate

	names = defaultdict(set)
	for part in parts:
		for key in ("transactions", "advances", "receivables"):
			for row in part[key]:
				if row.get("doctype"):
					names[row["doctype"]].add(row["name"])
	refs = []
	if names["Payment Entry"]:
		refs = frappe.get_all(
			"Payment Entry Reference",
			filters={"parent": ["in", sorted(names["Payment Entry"])], "parenttype": "Payment Entry"},
			fields=[
				"parent",
				"reference_doctype",
				"reference_name",
				"advance_voucher_type",
				"advance_voucher_no",
				"creation",
				"reconcile_effect_on",
			],
			limit_page_length=0,
		)
	result = defaultdict(set)
	for r in refs:
		if r.reference_doctype == "Sales Invoice":
			names["Sales Invoice"].add(r.reference_name)
	for dt, field in (("Sales Invoice", "sales_order"), ("Delivery Note", "against_sales_order")):
		if names[dt]:
			for r in frappe.get_all(
				dt + " Item",
				filters={"parent": ["in", sorted(names[dt])], "parenttype": dt},
				fields=["parent", field],
				limit_page_length=0,
			):
				if r.get(field) in orders:
					result[dt, r.parent].add(r.get(field))
	for r in refs:
		key = ("Payment Entry", r.parent)
		if r.advance_voucher_type == "Sales Order" and r.advance_voucher_no in orders:
			result[key].add(r.advance_voucher_no)
		if r.reconcile_effect_on and getdate(r.reconcile_effect_on) > cutoff:
			continue
		if r.reference_doctype == "Sales Order" and r.reference_name in orders:
			result[key].add(r.reference_name)
		if r.reference_doctype == "Sales Invoice":
			result[key].update(result[r.reference_doctype, r.reference_name])
	for r in refs:
		if r.reference_doctype == "Payment Entry":
			result["Payment Entry", r.parent].update(result["Payment Entry", r.reference_name])
	return result
