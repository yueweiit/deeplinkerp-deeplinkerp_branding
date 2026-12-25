"""Lemos commission on cash allocated to each factory's discounted merchandise."""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import getdate

from .lemos_collections import CONFIRMED
from .lemos_orders import factory_document_name
from .lemos_statement import settlement_journals
from .mexico_factory import LEMOS, MOLDES, YUEWEI

RATE = Decimal("0.05")
ZERO = Decimal(0)


def value(number):
	return Decimal(str(number or 0))


def allowed(factory):
	if factory not in (YUEWEI, MOLDES) or not frappe.has_permission("Company", "read", doc=factory):
		raise frappe.PermissionError
	if not frappe.has_permission("Payment Entry", "read") or not frappe.has_permission("Sales Order", "read"):
		raise frappe.PermissionError


def _visible_order(order):
	if not frappe.has_permission("Sales Order", "read", doc=order) or not frappe.has_permission(
		"Customer", "read", doc=order.customer
	):
		raise frappe.PermissionError


def _agency(order, factory, customer):
	_visible_order(order)
	return (
		order.docstatus == 1
		and (order.get("custom_production_company") or order.company) == factory
		and order.customer == customer
		and bool(order.custom_factory_parent or order.custom_agency_order_no)
	)


def _goods(lines):
	return sum(
		(value(r.net_amount) for r in lines if frappe.get_cached_value("Item", r.item_code, "is_stock_item")),
		ZERO,
	)


def shares(doctype, name, factory, customer, original=None):
	if doctype not in ("Sales Invoice", "Sales Order") or not name:
		return {}
	doc = frappe.get_doc(doctype, name)
	issuer = (
		(doc.get("custom_production_company") or doc.company) if doctype == "Sales Order" else doc.company
	)
	if doc.docstatus != 1 or issuer != factory or doc.customer != customer:
		return {}
	if doctype == "Sales Order":
		if not _agency(doc, factory, customer):
			return {}
		by_order = {doc.name: doc.items}
	else:
		by_order = defaultdict(list)
		for row in doc.items:
			order = row.sales_order
			if not order and row.get("sales_invoice_item"):
				order = frappe.db.get_value("Sales Invoice Item", row.sales_invoice_item, "sales_order")
			if order:
				by_order[order].append(row)
	denominator = max(abs(value(doc.rounded_total or doc.grand_total)), abs(_goods(doc.items)))
	if not denominator:
		return {}
	weights = {}
	for order, rows in by_order.items():
		if original and original != order:
			continue
		info = doc if doctype == "Sales Order" else frappe.get_cached_doc("Sales Order", order)
		if _agency(info, factory, customer):
			weights[order] = abs(_goods(rows)) / denominator
	if sum(weights.values()) > Decimal("1.0001"):
		frappe.throw(_("Revise el precio, el descuento y los impuestos de {0}.").format(name))
	return weights


def _receipt_parts(pe, factory, cutoff=None):
	receiving = pe.payment_type == "Receive"
	nonzero = [r for r in pe.references if value(r.allocated_amount)]
	signed_total = sum((value(r.allocated_amount) for r in nonzero), ZERO)
	total = abs(signed_total)
	account = pe.paid_to if receiving else pe.paid_from
	if frappe.get_cached_value("Account", account, "account_type") not in ("Bank", "Cash") or not total:
		return []
	exchange = value(pe.source_exchange_rate if receiving else pe.target_exchange_rate)
	if not exchange:
		frappe.throw(_("Falta el tipo de cambio de {0}.").format(pe.name))
	cash = value(pe.base_received_amount if receiving else pe.base_paid_amount) / exchange
	factor = min(Decimal(1), cash / total)
	from .factory_cash import cash_limits

	limit = cash_limits([pe.name], factory, cutoff or frappe.utils.today()).get(pe.name)
	# ERP can merge several dated allocations into one order reference or
	# carry that same advance on to an invoice. Partition the known amounts.
	past, future = defaultdict(Decimal), defaultdict(Decimal)
	if cutoff:
		for entry in frappe.get_all(
			"Customer Shipment Advance Use",
			filters={"payment_entry": pe.name, "company": factory, "customer": pe.party},
			fields=["sales_order", "posting_date", "amount"],
			limit_page_length=0,
		):
			bucket = past if getdate(entry.posting_date) <= getdate(cutoff) else future
			bucket[entry.sales_order] += value(entry.amount)

	def effective_date(ref):
		created_later = pe.creation and ref.creation and getdate(ref.creation) > getdate(pe.creation)
		return getdate(ref.reconcile_effect_on or (ref.creation if created_later else pe.posting_date))

	parts = []
	for ref in sorted(nonzero, key=effective_date, reverse=True):
		if limit and value(ref.allocated_amount) * limit[0] <= 0:
			continue
		original = ref.advance_voucher_no if ref.advance_voucher_type == "Sales Order" else None
		order_key = original or (ref.reference_name if ref.reference_doctype == "Sales Order" else None)
		allocation = abs(value(ref.allocated_amount))
		if cutoff:
			after = min(future[order_key], allocation)
			future[order_key] -= after
			allocation -= after
			explicit = min(past[order_key], allocation)
			past[order_key] -= explicit
			if effective_date(ref) > getdate(cutoff):
				allocation = explicit
			if not allocation:
				continue
		weights = shares(ref.reference_doctype, ref.reference_name, factory, pe.party, original)
		if original and ref.reference_doctype == "Sales Invoice":
			# A consumed order advance keeps its original order's agreed basis.
			weights = shares("Sales Order", original, factory, pe.party)
		original_limit = None
		if ref.reference_doctype == "Payment Entry" and not receiving:
			original_pe = frappe.get_doc("Payment Entry", ref.reference_name)
			if (
				original_pe.company == factory
				and original_pe.docstatus == 1
				and original_pe.party == pe.party
				and original_pe.payment_type == "Receive"
			):
				gross = value(original_pe.paid_amount)
				original_limit = cash_limits([original_pe.name], factory, pe.posting_date).get(
					original_pe.name
				)
				if original_limit:
					# A refund of unallocated customer cash is not a reversal of commission.
					gross = (
						sum((max(ZERO, value(r.allocated_amount)) for r in original_pe.references), ZERO)
						* original_limit[1]
					)
					refunded = _allocated_refund(pe, ref, original_pe, allocation, gross)
					allocation = refunded
					if not allocation or not gross:
						continue
				weights = defaultdict(Decimal)
				for order, eligible, _posting in _receipt_parts(original_pe, factory, pe.posting_date):
					if gross:
						weights[order] += eligible / gross
		for order, weight in weights.items():
			direction = 1 if value(ref.allocated_amount) > 0 else -1
			if not receiving and signed_total > 0:
				direction = -direction
			if not receiving and ref.reference_doctype == "Payment Entry":
				direction = -1
			cash_factor = (
				Decimal(1)
				if ref.reference_doctype == "Payment Entry" and not receiving and original_limit
				else (limit[1] if limit else factor)
			)
			eligible = allocation * cash_factor * weight * ((1 if receiving else -1) if limit else direction)
			parts.append((order, eligible, ref.reference_name))
	return parts


def _allocated_refund(pe, ref, original, allocation, remaining):
	"""Consume the receipt's free cash once, across submitted refunds in posting order."""
	from .factory_cash import cash_limits

	rows = frappe.db.sql(
		"""SELECT p.name,r.idx,r.allocated_amount FROM `tabPayment Entry` p
		JOIN `tabPayment Entry Reference` r ON r.parent=p.name AND r.parenttype='Payment Entry' AND r.parentfield='references'
		WHERE p.company=%s AND p.party_type='Customer' AND p.party=%s AND p.docstatus=1 AND p.payment_type='Pay'
		  AND p.posting_date<=%s AND r.reference_doctype='Payment Entry' AND r.reference_name=%s
		ORDER BY p.posting_date,p.creation,p.name,r.idx""",
		(pe.company, pe.party, pe.posting_date, original.name),
		as_dict=True,
	)
	factors = cash_limits({r.name for r in rows}, pe.company, pe.posting_date, known_factory=True)
	free = max(ZERO, value(original.unallocated_amount))
	for row in rows:
		sign, factor = factors[row.name]
		amount = value(row.allocated_amount)
		if row.name == pe.name and row.idx == ref.idx:
			return (
				min(remaining, max(ZERO, min(abs(amount), allocation) * factor - free))
				if sign * amount > 0
				else ZERO
			)
		if sign * amount > 0:
			remaining = max(ZERO, remaining - max(ZERO, abs(amount) * factor - free))
			free = max(ZERO, free - abs(amount) * factor)
	return ZERO


def remitted_receipts(cutoff):
	"""Signed cash received by the factory, traceable to each original agency receipt."""
	rows = frappe.db.sql(
		"""SELECT j.name,j.custom_agency_cash_receipt AS receipt,j.posting_date,
		a.account,acct.account_type,a.debit,a.credit
		FROM `tabJournal Entry` j JOIN `tabJournal Entry Account` a ON a.parent=j.name
		JOIN `tabAccount` acct ON acct.name=a.account
		WHERE j.company=%s AND j.docstatus=1 AND j.posting_date<=%s
		AND j.custom_agency_cash_receipt IN %s ORDER BY j.posting_date,j.name""",
		(MOLDES, cutoff, tuple(CONFIRMED)),
		as_dict=True,
	)
	by_journal = defaultdict(list)
	for row in rows:
		by_journal[row.name].append(row)
	receipts = defaultdict(Decimal)
	dates = {}
	for lines in by_journal.values():
		cash = sum(
			(value(r.debit) - value(r.credit) for r in lines if r.account_type in ("Bank", "Cash")), ZERO
		)
		clearing = sum(
			(value(r.credit) - value(r.debit) for r in lines if r.account == "Por cobrar a YUEWEI MX - MOLD"),
			ZERO,
		)
		if (
			cash
			and cash == clearing
			and all(
				r.account_type in ("Bank", "Cash") or r.account == "Por cobrar a YUEWEI MX - MOLD"
				for r in lines
			)
		):
			receipts[lines[0].receipt] += cash
			dates[lines[0].receipt] = lines[0].posting_date
	return receipts, dates


def accruals(factory, currency, cutoff, customer=None):
	allowed(factory)
	cutoff = getdate(cutoff)
	filters = {
		"company": factory,
		"docstatus": 1,
		"party_type": "Customer",
		"posting_date": ["<=", cutoff],
		"payment_type": ["in", ["Receive", "Pay"]],
	}
	if customer:
		filters["party"] = customer
	names = frappe.get_list(
		"Payment Entry", filters=filters, pluck="name", limit_page_length=0, order_by="posting_date,name"
	)
	if set(names) != set(frappe.get_all("Payment Entry", filters=filters, pluck="name", limit_page_length=0)):
		raise frappe.PermissionError
	rows = []
	for name in names:
		pe = frappe.get_doc("Payment Entry", name)
		denomination = (
			pe.paid_from_account_currency if pe.payment_type == "Receive" else pe.paid_to_account_currency
		)
		if denomination != currency:
			continue
		for order, amount, reference in _receipt_parts(pe, factory, cutoff):
			rows.append((name, order, pe.party, pe.posting_date, amount, reference))
	if factory == MOLDES and currency == "MXN":
		from .lemos_shipping import assigned_collection

		remitted, dates = remitted_receipts(cutoff)
		for receipt, (source, _amount) in CONFIRMED.items():
			target = factory_document_name(source, MOLDES)
			if remitted[receipt] <= 0 or not frappe.db.exists("Sales Order", target):
				continue
			order = frappe.get_doc("Sales Order", target)
			if customer and order.customer != customer:
				continue
			_visible_order(order)
			transferred = assigned_collection(order, cutoff).get(receipt)
			if transferred is not None:
				date = dates[receipt]
				weight = shares("Sales Order", target, factory, order.customer).get(target, ZERO)
				refunds = frappe.db.sql(
					"""SELECT COALESCE(SUM(ABS(r.allocated_amount)),0)
					FROM `tabPayment Entry Reference` r JOIN `tabPayment Entry` p ON p.name=r.parent
					WHERE p.docstatus=1 AND p.company=%s AND p.party_type='Customer' AND p.party=%s
					AND p.payment_type='Pay' AND p.posting_date<=%s AND r.reference_doctype='Journal Entry'
					AND r.reference_name=%s""",
					(MOLDES, order.customer, cutoff, settlement_journals(receipt)[1]),
				)[0][0]
				retained = max(ZERO, remitted[receipt] - value(refunds))
				rows.append(
					(
						receipt,
						target,
						order.customer,
						date,
						min(value(transferred), retained) * weight,
						source,
					)
				)
	result = {}
	for source, order, party, date, base, _reference in rows:
		key = (source, order)
		if key not in result:
			result[key] = dict(
				payment_entry=source,
				factory_order=order,
				customer=party,
				posting_date=date,
				order_number=frappe.get_cached_value("Sales Order", order, "custom_agency_order_no"),
				base=ZERO,
			)
		result[key]["base"] += base
	return result


def open_commissions(factory, currency, cutoff, customer=None, *, lock=False):
	entries = accruals(factory, currency, cutoff, customer)
	previous = frappe.db.sql(
		"""SELECT l.payment_entry,l.factory_order, l.merchandise_base AS settled,
		l.commission AS fee FROM `tabLemos Commission Line` l JOIN `tabLemos Commission Settlement` s ON s.name=l.parent
		WHERE s.docstatus=1 AND s.company=%s AND s.currency=%s AND s.cutoff<=%s
		ORDER BY s.name,l.idx"""
		+ (" FOR UPDATE" if lock else ""),
		(factory, currency, getdate(cutoff)),
		as_dict=True,
	)
	for row in previous:
		key = (row.payment_entry, row.factory_order)
		if key not in entries:
			order = frappe.get_doc("Sales Order", row.factory_order)
			_visible_order(order)
			if customer and order.customer != customer:
				continue
			entries[key] = dict(
				payment_entry=row.payment_entry,
				factory_order=row.factory_order,
				customer=order.customer,
				posting_date=cutoff,
				order_number=order.custom_agency_order_no,
				base=ZERO,
			)
		entries[key]["settled"] = entries[key].get("settled", ZERO) + value(row.settled)
		entries[key]["fee"] = entries[key].get("fee", ZERO) + value(row.fee)
	step = Decimal(1).scaleb(
		-(frappe.get_precision("Lemos Commission Line", "commission", currency=currency) or 2)
	)
	result = []
	for row in entries.values():
		base = row["base"].quantize(step, rounding=ROUND_HALF_UP)
		fee = (row["base"] * RATE).quantize(step, rounding=ROUND_HALF_UP) - row.get("fee", ZERO)
		diff = base - row.get("settled", ZERO)
		if diff or fee:
			result.append(
				dict(
					payment_entry=row["payment_entry"],
					factory_order=row["factory_order"],
					order_number=row["order_number"],
					customer=row["customer"],
					posting_date=row["posting_date"],
					merchandise_base=diff,
					commission=fee,
				)
			)
	return sorted(result, key=lambda r: (r["payment_entry"], r["factory_order"]))


def populate(doc, method=None):
	if not doc.company or not doc.currency or not doc.cutoff:
		return
	if getdate(doc.cutoff) > getdate():
		frappe.throw(_("La fecha de corte no puede ser futura."))
	# Serialize factory settlements through their native Company row; recompute the balance at final submit.
	frappe.db.get_value("Company", doc.company, "name", for_update=True)
	if frappe.db.sql(
		"""SELECT name FROM `tabLemos Commission Settlement` WHERE company=%s AND currency=%s AND docstatus=1 AND cutoff>%s ORDER BY name LIMIT 1 FOR UPDATE""",
		(doc.company, doc.currency, doc.cutoff),
	):
		frappe.throw(_("Existe una liquidación posterior para esta empresa y moneda."))
	rows = open_commissions(doc.company, doc.currency, doc.cutoff, lock=True)
	if doc.docstatus == 1 and not rows:
		frappe.throw(_("No hay comisión pendiente."))
	doc.set("items", [dict(row, currency=doc.currency) for row in rows])
	doc.total = sum((r["commission"] for r in rows), ZERO)


def can_read_settlement(doc, user=None):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	cache = {}

	def may_read(doctype, name):
		key = (doctype, name)
		if key not in cache:
			cache[key] = bool(
				name and frappe.has_permission(doctype, "read", doc=name, user=user, throw=False)
			)
		return cache[key]

	return may_read("Company", doc.company) and all(
		may_read("Customer", r.customer)
		and may_read("Sales Order", r.factory_order)
		and may_read("Payment Entry", r.payment_entry)
		for r in doc.get("items", [])
	)


def settlement_permission(doc, user=None, permission_type=None, **kwargs):
	if doc and not can_read_settlement(doc, user):
		return False
	return None


def settlement_conditions(user=None):
	user = user or frappe.session.user
	if user == "Administrator":
		return ""
	names = frappe.get_all("Lemos Commission Settlement", pluck="name", limit_page_length=0)
	permitted = [
		frappe.db.escape(name)
		for name in names
		if can_read_settlement(frappe.get_doc("Lemos Commission Settlement", name), user)
	]
	return "`tabLemos Commission Settlement`.`name` IN (" + ",".join(permitted) + ")" if permitted else "1=0"
