"""Native PI drafts are built only from a locked, approved receipt share."""

from contextvars import ContextVar
from decimal import Decimal

import frappe
from frappe.model.mapper import get_mapped_doc

from .operations import FINANCE, _allow, _check
from .procurement_settlement import ACCEPTANCE, PI, PO, PR, enabled, enrolled
from .procurement_sourcing_record import atomic
from .purchase_repost_boundary import procurement_entry

_creating = ContextVar("purchase_acceptance_draft", default=None)


def creating(doc):
	return _creating.get() is doc and doc.docstatus == 0


def _advance_rows(doc):
	return sorted(
		(r.reference_type, r.reference_name, r.reference_row or "", round(r.allocated_amount, 6))
		for r in doc.advances
		if r.allocated_amount
	)


def _set_advances(doc, po):
	doc.only_include_allocated_payments = 1
	doc.allocate_advances_automatically = 0
	doc.set("advances", [])
	if po.advance_paid:
		from .procurement_project_control import reserve_warranty

		doc.set_advances()
		reserve_warranty(doc, po.name)
	doc.run_method("calculate_taxes_and_totals")


def _same(a, b):
	return abs(Decimal(str(a)) - Decimal(str(b))) < Decimal("0.000001")


def _contents(doc, po, item, data):
	cross = any(r["physical_order"] != po.name for r in data["lines"])
	expected = {r["order_line" if cross else "receipt_line"]: r for r in data["lines"]}
	_check(len(expected) == len(data["lines"]))
	_check(
		(doc.supplier, doc.company, doc.currency) == (po.supplier, po.company, po.currency)
		and not (doc.update_stock or doc.is_paid or doc.is_return)
		and len(expected) == len(doc.items),
		"应付必须与审批通过的批次一致。",
		"La factura no coincide con la recepción aprobada.",
	)
	for row in doc.items:
		r = expected.pop(row.po_detail if cross else row.pr_detail, None)
		linked = (
			not (row.pr_detail or row.purchase_receipt) if cross else row.purchase_receipt == item.receipt
		)
		_check(
			r
			and row.purchase_order == po.name
			and linked
			and row.po_detail == r["order_line"]
			and row.item_code == r["item_code"]
			and row.uom == r["uom"]
			and _same(row.qty, r["qty"])
			and _same(row.rate, r["rate"])
			and _same(row.net_amount, r["amount"]),
			"应付行与已审批的收货行不一致。",
			"Cambió una línea aprobada.",
		)


def draft(item, pr, po, data):
	# A blocked overlap is left for finance. Never take over a user's draft.
	keys = [r["receipt_line"] for r in data["lines"]]
	if frappe.db.exists(PI + " Item", {"docstatus": ["<", 2], "pr_detail": ["in", keys]}):
		return
	unbound = frappe.get_all(
		PI + " Item",
		filters={"docstatus": ["<", 2], "purchase_order": po.name, "pr_detail": ["is", "not set"]},
		pluck="parent",
	)
	if any(not frappe.db.exists(ACCEPTANCE, {"invoice": pi, "status": "Approved"}) for pi in set(unbound)):
		return
	cross = any(r["physical_order"] != po.name for r in data["lines"])
	if (
		cross
		and frappe.db.get_single_value("Buying Settings", "pr_required") == "Yes"
		and not frappe.db.get_value(
			"Supplier", po.supplier, "allow_purchase_invoice_creation_without_purchase_receipt"
		)
	):
		return
	if not cross and (po.company, po.supplier, po.currency) != (pr.company, pr.supplier, pr.currency):
		return
	base = po if cross else pr
	lines = {r["order_line" if cross else "receipt_line"]: r for r in data["lines"]}
	if len(lines) != len(keys):
		return
	if (
		len(lines) != len(base.items) or any(not _same(lines[r.name]["qty"], r.qty) for r in base.items)
	) and (base.discount_amount or any(t.charge_type == "Actual" for t in base.taxes)):
		return
	# The reviewer is never given access to the supplier master or PI creation.
	# Derive every value from the locked sources. Keep the decision under the real actor.
	from .procurement_group import _native_buyer

	with _native_buyer("Administrator", require_binding=False):
		return _build(item, base, po, data, lines)


def _build(item, base, po, data, lines):
	def quantity(source, target, parent):
		r = lines[source.name]
		target.qty = target.received_qty = r["qty"]
		target.stock_qty = target.qty * source.conversion_factor

	mapping = (
		{"name": "po_detail", "parent": "purchase_order"}
		if base.doctype == PO
		else {
			"name": "pr_detail",
			"parent": "purchase_receipt",
			"purchase_order_item": "po_detail",
			"purchase_order": "purchase_order",
		}
	)
	doc = get_mapped_doc(
		base.doctype,
		base.name,
		{
			base.doctype: {"doctype": PI, "validation": {"docstatus": ["=", 1]}},
			base.doctype + " Item": {
				"doctype": PI + " Item",
				"condition": lambda d: d.name in lines,
				"field_map": mapping,
				"postprocess": quantity,
			},
			"Purchase Taxes and Charges": {"doctype": "Purchase Taxes and Charges", "reset_value": True},
		},
		ignore_permissions=True,
	)
	doc.update_stock = doc.is_paid = 0
	doc.run_method("set_missing_values")
	doc.run_method("calculate_taxes_and_totals")
	doc.set_payment_schedule()
	_set_advances(doc, po)
	token = _creating.set(doc)
	try:
		doc.insert(ignore_permissions=True)
		_check(doc.docstatus == 0)
		_contents(doc, po, item, data)
	finally:
		_creating.reset(token)
	return doc.name


def _locked(doc):
	from .procurement_acceptance import _check_live

	entry = frappe.db.get_value(
		ACCEPTANCE, {"invoice": doc.name}, ["name", "receipt", "purchase_order"], as_dict=True
	)
	if not entry:
		return
	pr = frappe.get_doc(PR, entry.receipt, for_update=True)
	po = frappe.get_doc(PO, entry.purchase_order, for_update=True)
	item = frappe.get_doc(ACCEPTANCE, entry.name, for_update=True)
	_check(
		item.status == "Approved" and item.invoice == doc.name,
		"本批入库已变，请先核对差额。",
		"Cambió la recepción. Revisa las diferencias.",
	)
	data = _check_live(item, pr)
	_contents(doc, po, item, data)
	return po


def validate(doc, *, posting=False):
	if not enabled() or _creating.get() is doc:
		return
	po = _locked(doc)
	if not po:
		if doc.is_return:
			return
		for row in doc.items:
			if row.purchase_receipt and frappe.db.exists(ACCEPTANCE, {"receipt": row.purchase_receipt}):
				_check(False, "请从本批 BU 审批生成应付。", "Usa la factura de la recepción aprobada.")
			if row.purchase_order:
				order = frappe.get_doc(PO, row.purchase_order, for_update=True)
				# A pre-cutover PR remains independently billable even if the same PO receives a new lot.
				historical = (
					row.purchase_receipt
					and row.pr_detail
					and frappe.db.exists(
						PR + " Item",
						{
							"parent": row.purchase_receipt,
							"name": row.pr_detail,
							"purchase_order": row.purchase_order,
							"purchase_order_item": row.po_detail,
							"docstatus": 1,
						},
					)
					and not enrolled(frappe.get_doc(PR, row.purchase_receipt))
				)
				_check(
					historical
					or (
						not enrolled(order)
						and not frappe.db.exists(ACCEPTANCE, {"purchase_order": order.name})
					),
					"按实际入库或验收生成应付，提前付款请用订单预付。",
					"Usa la recepción aprobada o registra un anticipo.",
				)
		return
	if posting:
		_finance(doc)
		saved = frappe.get_doc(PI, doc.name, for_update=True)
		prior = _advance_rows(saved)
		_check(_advance_rows(doc) == prior)
		_set_advances(doc, po)
		_check(
			_advance_rows(doc) == prior,
			"可抵扣预付已变化，请重新核对预付后提交。",
			"Cambió el saldo del anticipo. Vuelve a calcular antes de registrar.",
		)


def _finance(doc):
	_allow(frappe.session.user == "Administrator" or bool(FINANCE.intersection(frappe.get_roles())))
	doc.check_permission("submit")


@frappe.whitelist(methods=["POST"])
@procurement_entry
@atomic
def refresh_advances(invoice: str, modified: str):
	doc = frappe.get_doc(PI, invoice, for_update=True)
	_finance(doc)
	_check(enabled() and str(doc.modified) == modified and doc.docstatus == 0)
	po = _locked(doc)
	_check(po)
	_set_advances(doc, po)
	doc.save()
	return dict(invoice=doc.name, advances=doc.total_advance, due=doc.outstanding_amount)


def invoice_event(doc, method):
	if method == "on_update" and doc.docstatus == 0:
		validate(doc)
	if method == "on_cancel":
		release(doc, "invoice_cancelled")


def release(doc, reason):
	from .procurement_settlement import store

	key = frappe.db.get_value(ACCEPTANCE, {"invoice": doc.name}, "name", for_update=True)
	if key:
		item = frappe.get_doc(ACCEPTANCE, key, for_update=True)
		item.status, item.invoice = "Reconcile", None
		store(item, reason, invoice=doc.name)


def payment_hold(name, *, enforce=False):
	"""Old invoices have no acceptance. A changed approved receipt must be reconciled first."""
	if not enabled():
		return False
	status = frappe.db.get_value(ACCEPTANCE, {"invoice": name}, "status", for_update=enforce)
	held = bool(status and status != "Approved")
	if enforce:
		_check(
			not held,
			"本批已退货或验收发生变化，须先核对应付差额。",
			"Concilia la devolución o cambio antes de pagar.",
		)
	return held
