"""Reconcile only identifiable native supplier payments and beneficiary receipts."""

from collections import defaultdict
from decimal import Decimal

import frappe

from . import agency_fulfilment as fulfil
from . import purchase_fulfilment_service as links
from . import purchase_payment_service as payments
from .operations import _check
from .procurement_agency import cents, fee


def evidence(request, order):
	doc, state, po, rows = fulfil.source(request, order)
	_check(po.docstatus == 1, "请先提交对外采购订单", "Primero envía la orden de compra externa")
	q = state["agency"]["quote"]
	quote = {line["key"]: line for line in q["lines"]}
	out = dict(
		request=request,
		ref=doc.group_request,
		order=order,
		currency=po.currency,
		unit=state["agency"]["unit"],
		rate=q["rate"],
		version=q["v"],
		receipts=[],
		lines=[],
		advances=[],
		repayments=[],
		internal=[],
		invoices=[],
		base=0,
		charge=0,
		principal=0,
		repaid=0,
	)
	from .operation_orders import paid_orders

	registered = paid_orders(native=False).get(po.name, 0)
	out["principal"] = cash(po, out["advances"], out["invoices"]) + registered
	if registered:
		out["advances"].append(dict(type="Operations", name=po.name, order=po.name, amount=registered))
	by_order = defaultdict(list)
	for link in fulfil.active(po):
		by_order[link.internal_order].append(link)
	accepted = defaultdict(Decimal)
	for name, group in sorted(by_order.items()):
		inside = links._order(name)
		_check(inside.company == doc.beneficiary_company and inside.currency == po.currency)
		links._internal_supplier(inside, po.company)
		out["internal"].append(name)
		if inside.docstatus == 0:
			continue
		_check(inside.docstatus == 1)
		mapping = _mapping(po, inside, group)
		out["repaid"] += cash(inside, out["repayments"], out["invoices"])
		for receipt in _receipts(inside):
			for item in receipt.items:
				if item.purchase_order != inside.name:
					continue
				_check(
					item.purchase_order_item in mapping and item.uom == mapping[item.purchase_order_item].uom
				)
				line = mapping[item.purchase_order_item]
				_check(line.item_code == item.item_code)
				accepted[line.name] += Decimal(str(item.qty))
				out["receipts"].append(
					dict(
						receipt=receipt.name,
						order=inside.name,
						line=item.name,
						item=item.item_code,
						qty=item.qty,
						uom=item.uom,
					)
				)
	for item, row in zip(po.items, rows, strict=True):
		current = quote[row.get("allocation_key", row["key"])]
		qty = accepted[item.name]
		_check(
			0 <= qty <= Decimal(str(item.qty)),
			"入库净数超出委托数量",
			"Cantidad recibida fuera de la cantidad encargada",
		)
		base = cents(qty * Decimal(str(current["rate"])))
		charge = fee(base, q["rate"])
		out["lines"].append(dict(**current, received=str(qty), accepted=base, charge=charge))
		if po.name in paid_orders():
			actual = cents(qty * Decimal(str(item.net_rate)))
			spread = base - actual
			service = fee(actual, q["rate"])
			out["lines"][-1].update(spread=spread, service=service, charge=spread + service, accepted=actual)
			out["base"] += actual
			out["charge"] += spread + service
		else:
			out["base"] += base
			out["charge"] += charge
	return out


def _mapping(po, inside, group):
	external = {r.name: r for r in po.items}
	items = {r.name: r for r in inside.items}
	mapping = {}
	for link in group:
		a, b = external.get(link.external_item), items.get(link.internal_item)
		_check(
			a
			and b
			and b.name not in mapping
			and a.item_code == b.item_code
			and a.uom == b.uom
			and a.conversion_factor == b.conversion_factor
			and a.rate == b.rate
			and a.rate == b.net_rate
			and Decimal(str(link.allocated_qty)) == Decimal(str(b.qty)),
			"内部订单行的价格、单位或关联数量需核对",
			"Revisa el precio, la unidad o la cantidad vinculada",
		)
		mapping[b.name] = a
	_check(
		len(mapping) == len(items), "内部订单与其他订单共用，请先核对", "Revisa la orden interna compartida"
	)
	return mapping


def _receipts(po):
	payments._require_fields(
		"Purchase Receipt Item",
		{"item_code", "purchase_order", "purchase_order_item", "qty", "uom"},
		"Purchase Receipt",
	)
	for name in sorted(
		set(
			frappe.get_all(
				"Purchase Receipt Item", filters={"purchase_order": po.name, "docstatus": 1}, pluck="parent"
			)
		)
	):
		receipt = payments._read("Purchase Receipt", name, {"company", "supplier", "items", "is_return"})
		_check(receipt.company == po.company and receipt.supplier == po.supplier and receipt.docstatus == 1)
		yield receipt


def receipt_bills(receipts, lines, submitted=False):
	# Different orders on the same receipt can have independent approved invoices.
	if not receipts:
		return set()
	filters = {"docstatus": 1} if submitted else {}
	names = (
		set(
			frappe.get_all(
				"Purchase Invoice Item", filters={**filters, "pr_detail": ["in", list(lines)]}, pluck="parent"
			)
		)
		if lines
		else set()
	)
	names.update(
		frappe.get_all(
			"Purchase Invoice Item",
			filters={
				**filters,
				"purchase_receipt": ["in", list(receipts)],
				"purchase_order": ["is", "not set"],
				"pr_detail": ["is", "not set"],
			},
			pluck="parent",
		)
	)
	return names


def cash(po, entries, invoices):
	"""Use cash references, not the invoice's settled total (includes offsets and advances)."""
	names = set(payments._invoice_names("Purchase Order", po.name))
	sources = list(_receipts(po))
	receipts = {r.name for r in sources}
	names.update(
		receipt_bills(receipts, {i.name for r in sources for i in r.items if i.purchase_order == po.name})
	)
	if names:
		names.update(
			frappe.get_all("Purchase Invoice", filters={"return_against": ["in", list(names)]}, pluck="name")
		)
	refs = {"Purchase Order": [po.name], "Purchase Invoice": []}
	for name in sorted(names):
		invoice = payments._read(
			"Purchase Invoice",
			name,
			{"company", "supplier", "currency", "items", "is_paid", "paid_amount", "return_against"},
		)
		if invoice.docstatus != 1:
			continue
		payments._require_fields(
			"Purchase Invoice Item", {"purchase_order", "purchase_receipt"}, "Purchase Invoice"
		)
		_check(
			invoice.company == po.company
			and invoice.currency == po.currency
			and invoice.supplier == po.supplier
			and all(
				(item.purchase_order == po.name if item.purchase_order else item.purchase_receipt in receipts)
				or (not item.purchase_order and not item.purchase_receipt and invoice.return_against in names)
				for item in invoice.items
			),
			"应付跨单或币种不一致，请先核对",
			"Revisa la factura compartida o con moneda diferente",
		)
		refs["Purchase Invoice"].append(name)
		invoices.append(dict(name=name, order=po.name))
		if invoice.is_paid and invoice.paid_amount:
			entries.append(
				dict(type="Purchase Invoice", name=name, order=po.name, amount=cents(invoice.paid_amount))
			)
	for kind, keys in refs.items():
		if keys:
			_payment_entries(po, entries, kind, keys)
			_journals(po, entries, kind, keys)
	result = sum(e["amount"] for e in entries if e["order"] == po.name)
	_check(result >= 0, "退款超过实付金额，请核对", "El reembolso supera el pago, revisa la referencia")
	return result


def _payment_entries(po, entries, kind, keys):
	fields = {"reference_doctype", "reference_name", "allocated_amount"}
	payments._require_fields("Payment Entry Reference", fields, "Payment Entry")
	names = frappe.get_all(
		"Payment Entry Reference",
		filters={"reference_doctype": kind, "reference_name": ["in", keys], "docstatus": 1},
		pluck="parent",
	)
	for name in sorted(set(names)):
		pe = payments._read(
			"Payment Entry",
			name,
			{
				"company",
				"party_type",
				"party",
				"payment_type",
				"paid_to_account_currency",
				"paid_from_account_currency",
				"references",
			},
		)
		refund = pe.payment_type == "Receive"
		cur = pe.paid_from_account_currency if refund else pe.paid_to_account_currency
		_check(
			pe.docstatus == 1
			and pe.company == po.company
			and pe.payment_type in ("Pay", "Receive")
			and pe.party_type == "Supplier"
			and pe.party == po.supplier
			and cur == po.currency,
			"付款账户币种或供应商不匹配",
			"No coinciden la moneda de pago o el proveedor",
		)
		for r in pe.references:
			if r.reference_doctype == kind and r.reference_name in keys:
				value = cents(r.allocated_amount)
				entries.append(
					dict(
						type="Payment Entry",
						name=name,
						order=po.name,
						line=r.name,
						amount=-abs(value) if refund else value,
					)
				)


def _journals(po, entries, kind, keys):
	names = frappe.get_all(
		"Journal Entry Account",
		filters={
			"reference_type": kind,
			"reference_name": ["in", keys],
			"party_type": "Supplier",
			"docstatus": 1,
		},
		pluck="parent",
	)
	for name in sorted(set(names)):
		journal = payments._read("Journal Entry", name, {"company", "accounts"})
		payments._require_fields(
			"Journal Entry Account",
			{
				"party_type",
				"party",
				"reference_type",
				"reference_name",
				"account_currency",
				"debit_in_account_currency",
				"credit_in_account_currency",
				"account",
			},
			"Journal Entry",
		)
		_check(
			journal.docstatus == 1
			and journal.company == po.company
			and any(
				frappe.get_cached_value("Account", row.account, "account_type") in ("Cash", "Bank")
				for row in journal.accounts
			),
			"请核对非现金核销",
			"Revisa la compensación sin movimiento de efectivo",
		)
		for r in journal.accounts:
			if r.party_type == "Supplier" and r.reference_type == kind and r.reference_name in keys:
				_check(r.party == po.supplier and r.account_currency == po.currency)
				entries.append(
					dict(
						type="Journal Entry",
						name=name,
						order=po.name,
						line=r.name,
						amount=cents(r.debit_in_account_currency) - cents(r.credit_in_account_currency),
					)
				)
