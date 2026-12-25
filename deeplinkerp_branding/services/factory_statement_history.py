"""Attribute historical deliveries to their billing factory while preserving the posted ledgers."""

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import flt, getdate

from .mexico_factory import MOLDES, YUEWEI


def historical_filters(customer, cutoff):
	return {
		"company": YUEWEI,
		"customer": customer,
		"docstatus": 1,
		"transaction_date": ["<=", cutoff],
		"custom_historical_billing_company": MOLDES,
	}


def statement_books(companies, customer, cutoff):
	from crm_integration.crm_integration import statement_ledger as ledger

	books = {}
	transfer = None
	if {YUEWEI, MOLDES}.intersection(companies) and frappe.get_meta(ledger.SO).has_field(
		"custom_historical_billing_company"
	):
		names = frappe.get_all(
			ledger.SO, filters=historical_filters(customer, cutoff), pluck="name", limit_page_length=0
		)
		if names:
			# A calculation involving another company's sources must pass the same statement
			# and voucher checks as opening those sources through the normal ledger.
			ledger.require_context(YUEWEI, customer)
			transfer = HistoricalDeliveries(names)
			books[YUEWEI] = ledger._book(YUEWEI, customer, cutoff, split_history=transfer)
	for company in companies:
		if company not in books:
			books[company] = ledger._book(company, customer, cutoff)
	if transfer and MOLDES in companies:
		transfer.add_to(books[MOLDES], customer, cutoff)
	return [(company, books[company]) for company in companies]


class HistoricalDeliveries:
	def __init__(self, orders):
		self.orders = set(orders)
		self.due = {}
		self.unavailable = set()
		self.order_rows = defaultdict(list)
		self.deliveries = defaultdict(list)
		self.movements = defaultdict(list)

	def take_from(self, book, notes, items, matches, remaining_due):
		from crm_integration.crm_integration import statement_ledger as ledger
		from crm_integration.crm_integration.statement_actual_due import _line_values

		financial, deliveries, orders, precision = book
		by_line = {row.name: row.against_sales_order for row in items}
		by_note = defaultdict(list)
		for row in items:
			by_note[row.parent].append(row)
		moved = {}
		references = {}
		for name, lines in by_note.items():
			order_for = {row.name: row.against_sales_order or by_line.get(row.dn_detail) for row in lines}
			selected = [row for row in lines if order_for[row.name] in self.orders]
			if not selected:
				continue
			linked = {order for order in order_for.values() if order}
			references[name] = sorted(linked & self.orders), sorted(linked - self.orders)
			note = notes[name]
			if len(selected) == len(lines):
				moved[name] = ledger._face(note)
			else:
				# Mixed documents need the native tax/rounding allocation for the selected lines.
				values = _line_values(ledger.DN, {name: note}, lines, precision)
				if any(values[row.name] is None for row in selected):
					ledger._incomplete()
				moved[name] = sum(values[row.name] for row in selected)

		for cur, rows in orders.items():
			self.order_rows[cur] = [
				dict(row, original_company=YUEWEI) for row in rows if row["name"] in self.orders
			]
			orders[cur] = [row for row in rows if row["name"] not in self.orders]
		for cur, rows in deliveries.items():
			self.deliveries[cur] = [
				dict(row, original_company=YUEWEI) for row in rows if row["order"] in self.orders
			]
			deliveries[cur] = [row for row in rows if row["order"] not in self.orders]
		if not moved:
			return

		# Keep invoice matches, returns and actual order funding in the native calculation.
		# Only the still-unbilled portion of the attributed shipments changes factory.
		residual = remaining_due(
			[
				(row, ledger.ZERO if row.against_sales_order in self.orders else pending, links)
				for row, pending, links in matches
			]
		)
		for cur in {notes[name].currency for name in moved}:
			bucket = financial[cur]
			before, after = bucket.get("actual_due", 0), residual.get(cur, 0)
			self.due[cur] = (
				None if before is None or after is None else Decimal(str(before)) - Decimal(str(after))
			)
			if bucket.get("unbilled_unavailable"):
				self.unavailable.add(cur)
			else:
				bucket["actual_due"] = after
			retained = []
			for row in bucket["transactions"]:
				if row["doctype"] != ledger.DN or row["name"] not in moved:
					retained.append(row)
					continue
				amount = flt(moved[row["name"]], precision(cur))
				attributed, retained_orders = references[row["name"]]
				self.movements[cur].append(
					dict(row, amount=amount, orders=attributed, original_company=YUEWEI)
				)
				remainder = flt(Decimal(str(row["amount"])) - Decimal(str(amount)), precision(cur))
				if remainder:
					retained.append(dict(row, amount=remainder, orders=retained_orders))
			bucket["transactions"] = retained

	def add_to(self, book, customer, cutoff):
		from crm_integration.crm_integration import statement_ledger as ledger

		financial, deliveries, orders, precision = book
		for cur, delta in self.due.items():
			bucket = financial[cur]
			bucket["historical_source_company"] = YUEWEI
			before = bucket.get("actual_due", 0)
			bucket["actual_due"] = (
				None if before is None or delta is None else flt(Decimal(str(before)) + delta, precision(cur))
			)
			if cur in self.unavailable:
				bucket["unbilled_unavailable"] = True
			bucket["transactions"].extend(self.movements[cur])
			deliveries[cur].extend(self.deliveries[cur])
			deliveries[cur].sort(key=lambda row: (row["date"], row["name"], row["order"]))
		children = ledger._read_parents(
			ledger.SO,
			{
				"company": MOLDES,
				"customer": customer,
				"docstatus": 1,
				"custom_factory_parent": ["in", sorted(self.orders)],
				"transaction_date": ["<=", cutoff],
			},
			["name", "custom_factory_parent", "creation"],
		)
		parents = {row.name: row.custom_factory_parent for row in children}
		future = {row.name for row in children if getdate(row.creation) > cutoff}
		for cur, historical in self.order_rows.items():
			if not historical:
				continue
			financial[cur]["historical_source_company"] = YUEWEI
			delegated = defaultdict(Decimal)
			orders[cur] = [row for row in orders[cur] if row["name"] not in future]
			for row in orders[cur]:
				if parent := parents.get(row["name"]):
					delegated[parent] += Decimal(str(row["amount"]))
			for row in historical:
				row["amount"] = flt(Decimal(str(row["amount"])) - delegated[row["name"]], precision(cur))
				orders[cur].append(row)
			orders[cur].sort(key=lambda row: (row["date"], row["name"]), reverse=True)
