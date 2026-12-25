"""Apply DingTalk approval to linked supplier payments, including reconciled advances."""

import json

import frappe

from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms


def validate_payment(doc, method=None):
	if not frappe.db.exists("DocType", rec.ORDER_LINK) or not frappe.get_meta(rec.ORDER_LINK).has_field(
		"approval_key"
	):
		return
	from .bu_vouchers import authorized

	if (
		method not in ("before_update_after_submit", "reserve_draft")
		and doc.doctype in ("Journal Entry", "Payment Entry")
		and doc.name
		and not authorized.get()
	):
		for payload in frappe.get_all(
			rec.REQUEST,
			filters={"status": "Ordered", "payload": ["like", '%"vouchers":%' + doc.name + "%"]},
			pluck="payload",
		):
			if any(
				v["name"] == doc.name and v["doctype"] == doc.doctype
				for p in json.loads(payload).get("bu_pay", {}).values()
				for v in p.get("vouchers", [])
			):
				terms.fail("Registra el pago en Compras BU / 请从 BU 采购付款登记实付")
	items = []
	advances = {}
	if doc.doctype == "Purchase Invoice":
		if not doc.is_paid or not doc.paid_amount or doc.is_return:
			return
		items = doc.items
		refs = []
	elif doc.doctype == "Payment Entry":
		if doc.payment_type != "Pay" or doc.party_type != "Supplier":
			return
		refs = [(r.reference_doctype, r.reference_name) for r in doc.references if r.allocated_amount]
	else:
		refs = [
			(r.reference_type, r.reference_name)
			for r in doc.accounts
			if r.party_type == "Supplier" and (r.debit_in_account_currency or r.debit)
		]
	from .procurement_project_control import KIND, check_allocations

	if method != "reserve_draft" and any(k == "Purchase Invoice" for k, _ in refs):
		check_allocations(doc)
	if method not in ("before_update_after_submit", "reserve_draft") and any(
		k == "Purchase Order" for k, _ in refs
	):
		from . import purchase_payment_service as payment
		from .procurement_service_contracts import advance_limit

		for ref in doc.references if doc.doctype == "Payment Entry" else doc.accounts:
			if doc.doctype == "Payment Entry":
				if ref.reference_doctype != "Purchase Order":
					continue
				name, amount = ref.reference_name, ref.allocated_amount
			else:
				if ref.reference_type != "Purchase Order" or ref.party_type != "Supplier":
					continue
				name, amount = ref.reference_name, ref.debit_in_account_currency
			advances[name] = advances.get(name, 0) + payment.amount(amount)
		for name in sorted(advances):
			managed = False
			if frappe.conf.get("procurement_settlement_start"):
				from .procurement_settlement import ACCEPTANCE, enrolled

				managed = enrolled(frappe.get_doc("Purchase Order", name, for_update=True)) or bool(
					frappe.db.exists(ACCEPTANCE, {"purchase_order": name})
				)
			if (
				managed
				or advance_limit(name) is not None
				or (
					frappe.get_meta("Purchase Order").has_field(KIND)
					and frappe.db.get_value("Purchase Order", name, KIND)
				)
			):
				from .procurement_payables import advance_balance

				order = frappe.get_doc("Purchase Order", name, for_update=True)
				if advances[name] > payment.amount(advance_balance(order)["outstanding"]):
					terms.fail("The advance exceeds the approved amount.")
	orders = {name for kind, name in refs if kind == "Purchase Order" and name}
	invoices = {name for kind, name in refs if kind == "Purchase Invoice" and name}
	if invoices:
		if frappe.conf.get("procurement_settlement_start") and method != "before_update_after_submit":
			from .procurement_invoice import payment_hold

			for name in sorted(invoices):
				payment_hold(name, enforce=True)
		items = frappe.get_all(
			"Purchase Invoice Item",
			filters={"parent": ["in", invoices]},
			fields=["purchase_order", "purchase_receipt", "pr_detail", "po_detail"],
		)
	if items:
		orders.update(r.purchase_order for r in items if r.purchase_order)
		po_items = {r.po_detail for r in items if r.po_detail}
		details = {r.pr_detail for r in items if r.pr_detail}
		receipts = {r.purchase_receipt for r in items if r.purchase_receipt and not r.pr_detail}
		for key, names in (("name", details), ("parent", receipts)):
			if names:
				receipt_rows = frappe.get_all(
					"Purchase Receipt Item",
					filters={key: ["in", names]},
					fields=["purchase_order", "purchase_order_item"],
				)
				orders.update(r.purchase_order for r in receipt_rows if r.purchase_order)
				po_items.update(r.purchase_order_item for r in receipt_rows if r.purchase_order_item)
		if po_items:
			orders.update(
				frappe.get_all("Purchase Order Item", filters={"name": ["in", po_items]}, pluck="parent")
			)
	if orders and frappe.db.exists("DocType", "DLP Shipment Receipt"):
		from .bu_delivery import cross_rows

		orders.update(r.purchase_order for r in cross_rows(local_order=orders))
	if orders and frappe.db.exists("DocType", "Purchase Fulfilment Link"):
		orders.update(
			frappe.get_all(
				"Purchase Fulfilment Link",
				filters={"active": 1, "internal_order": ["in", sorted(orders)]},
				pluck="external_order",
			)
		)
	from .operation_orders import guard_native

	if method != "before_update_after_submit":
		guard_native(orders, doc)
		if orders and frappe.conf.get("procurement_settlement_start"):
			from .procurement_payables import _carried

			for order in sorted(_carried(orders)):
				_check_carried_payment(doc, order)
	if method == "reserve_draft":
		return
	client = None
	for name in sorted(orders):
		client = check_original(name, doc=doc, method=method, client=client, orders=orders)


def _check_carried_payment(doc, order):
	"""Repeat the worklist ceiling under lock for direct entries and native bulk submission."""
	from erpnext.accounts.party import get_party_account

	from .operations import _check
	from .procurement_payables import INVOICE, ORDER, _is_private_posting, advance_balance, cashier_position
	from .purchase_payment_service import amount

	po = frappe.get_doc(ORDER, order, for_update=True)
	position = cashier_position(po, lock=True)
	_check(position)
	shares = position["shares"]
	if doc.doctype == "Journal Entry":
		_check(
			not position["summary"]["booked"]
			and _is_private_posting(doc, po, shares, position["ref"], position["equivalent"]),
			"请核对私户定金入账凭证。",
			"Verifica el asiento del anticipo.",
		)
		return
	_check(
		doc.doctype == "Payment Entry"
		and doc.paid_to_account_currency == (po.party_account_currency or po.currency),
		"有历史定金，请从采购应付办理。",
		"Tramita el saldo en Cuentas por pagar.",
	)
	totals = {}
	for row in doc.references:
		kind, name = row.reference_doctype, row.reference_name
		if row.allocated_amount and (
			(kind == ORDER and name == order) or (kind == INVOICE and name in shares)
		):
			_check(row.allocated_amount > 0)
			totals[kind, name] = totals.get((kind, name), 0) + amount(row.allocated_amount)
	_check(totals and not doc.unallocated_amount, "请逐单分配付款金额。", "Asigna el pago a sus documentos.")
	for (kind, name), value in totals.items():
		if kind == ORDER:
			_check(
				doc.paid_to in get_party_account("Supplier", po.supplier, po.company, include_advance=True),
				"请核对供应商往来科目或预付科目。",
				"Verifica la cuenta del proveedor o de anticipos.",
			)
			limit = amount(advance_balance(po, position=position)["outstanding"])
		else:
			_check(not position["native_open"], "请先核销订单预付。", "Aplica el anticipo de la orden.")
			limit = (
				amount(frappe.db.get_value(INVOICE, name, "outstanding_amount", for_update=True))
				- shares[name]
			)
		_check(value <= limit, "付款超过抵扣定金后的余额。", "El pago excede el saldo tras el anticipo.")


def check_original(name, doc=None, method=None, client=None, *, orders=()):
	from . import purchase_source_service as source

	if frappe.conf.get("procurement_settlement_start") and method != "before_update_after_submit":
		from .procurement_contracts import missing

		missing([name], enforce=True)
	# Also covers payments entered directly against a linked invoice or order.
	if frappe.get_meta("Purchase Order").has_field("custom_oa_purchase_expense") and frappe.get_meta(
		source.DOCTYPE
	).has_field(source.RECONCILIATION_FIELD):
		oa = frappe.db.get_value("Purchase Order", name, "custom_oa_purchase_expense")
		if oa:
			review = frappe.db.get_value(source.DOCTYPE, oa, source.RECONCILIATION_FIELD, for_update=True)
			source.guard_cashier_receipt(source._json(review))
	from .bu_vouchers import authorized

	row = frappe.db.get_value(
		rec.ORDER_LINK,
		{"purchase_order": name, "approval_key": ["is", "set"]},
		["parent", "approval_state", "instance_id", "approval_payload"],
		as_dict=True,
		for_update=True,
	)
	if not row:
		from .procurement_sourcing_handoff import guard_payment

		guard_payment(name)
		return client
	if (
		doc is not None
		and method != "before_update_after_submit"
		and json.loads(frappe.db.get_value(rec.REQUEST, row.parent, "payload")).get("unit")
	):
		from .operations import _check
		from .procurement_disbursement import registering

		_check(
			doc in (authorized.get() or []) or (name in orders and registering(doc, orders)),
			"请从 BU 采购付款申请登记实付",
			"Registra el pago desde la solicitud de compras de la unidad",
		)
	if row.approval_state == "Approved" and row.instance_id:
		from . import procurement_group_dingtalk as ding

		payload = json.loads(row.approval_payload)
		try:
			settings = ding.validated_settings()
			if (settings["corp"], settings["process"]) == (payload["corp"], payload["process"]):
				client = client or ding.Client()
				status, _note = ding.verified_result(client.detail(row.instance_id), payload)
				if status == "Approved":
					return client
		except ding.DingError as error:
			terms.fail(str(error))
	frappe.throw(frappe._("DingTalk financial approval is required before paying order {0}.").format(name))
