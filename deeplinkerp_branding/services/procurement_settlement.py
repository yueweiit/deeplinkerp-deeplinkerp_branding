"""Common boundary for line-level acceptance and contract evidence. No direct Desk CRUD."""

import json
from contextvars import ContextVar

import frappe
from frappe.model.document import Document
from frappe.utils import get_datetime, now

from .operations import _allow, _check
from .procurement_sourcing_record import encode, key_for

ACCEPTANCE = "DLP Purchase Acceptance"
CONTRACT = "DLP Purchase Contract"
PO = "Purchase Order"
PR = "Purchase Receipt"
PI = "Purchase Invoice"
_writing = ContextVar("purchase_settlement_write", default=None)


class SettlementRecord(Document):
	def validate(self):
		_allow(_writing.get() is self)

	def on_trash(self):
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)


def enabled():
	# One explicit cutover, independent of installation and posting date.
	return bool(frappe.conf.get("procurement_settlement_start"))


def enrolled(doc):
	return enabled() and get_datetime(doc.creation or now()) >= get_datetime(
		frappe.conf.procurement_settlement_start
	)


def record(kind, source, name, *, lock=False):
	key = key_for(kind, encode([source, name]))
	if frappe.db.get_value(kind, key, "name", for_update=lock):
		return frappe.get_doc(kind, key, for_update=lock)
	item = frappe.new_doc(kind)
	item.record_key = key
	return item


def expect(item, revision):
	_check(
		int(item.revision or 0) == revision,
		"资料已更新，请刷新核对。",
		"Los datos cambiaron. Actualiza y revisa.",
	)


def store(item, action, **changes):
	history = json.loads(item.history or "[]")
	history.append(dict(action=action, user=frappe.session.user, at=now(), **changes))
	item.history, item.revision = encode(history), len(history)
	token = _writing.set(item)
	try:
		item.save(ignore_permissions=True)
	finally:
		_writing.reset(token)
	return item


def managed_receipt(doc):
	return enrolled(doc) and not doc.get("is_return") and any(r.purchase_order for r in doc.items)


def payment_basis(order, *, lock=False):
	"""Read the order's beneficiary and any verified opening credit under the same lock."""
	if not enabled():
		return "", None
	key = key_for(CONTRACT, encode([PO, order]))
	row = frappe.db.get_value(CONTRACT, key, ["unit", "history"], as_dict=True, for_update=lock)
	if not row:
		return "", None
	credit = None
	if row.history:
		first = json.loads(row.history)[0]
		if first["action"] == "carry_advance":
			credit = dict(first["cashier"], unit=row.unit)
	return row.unit or "", credit


def carried_advance(order, *, lock=False):
	"""Only a reviewed opening event counts. Neither order notes nor uploaded scans create credit."""
	return payment_basis(order, lock=lock)[1]


def carry_advance(name, unit, cashier, *, modified):
	"""Administrator-only cutover of a verified private payment on an unreceived standalone PO."""
	from . import operation_orders as orders
	from . import procurement_contracts as contracts
	from .operations import UNITS
	from .procurement_agency import cents
	from .procurement_discussion import _original

	_allow(frappe.session.user == "Administrator" and enabled())
	link, po = contracts._scope(PO, name, write=True)
	_check(
		link.is_new()
		and contracts.source(po) == (PO, name)
		and unit in UNITS
		and str(po.modified) == modified
		and po.docstatus == 1
		and enrolled(po)
		and po.status == "To Receive and Bill"
		and not po.per_received
		and not po.per_billed
		and not frappe.db.exists(ACCEPTANCE, {"purchase_order": name})
	)
	_check(not orders._reservations(True).get(name) and orders._balance(po, True) == (0, ""))
	original = _original(po)
	_check(
		original
		and original["number"] == cashier["number"]
		and cashier["currency"] == po.currency
		and cashier["total"] == cents(contracts._order_value(po))
		and 0 < cashier["paid"] < cashier["total"]
		and cashier["ref"] > 0
		and cashier["date"]
		and cashier["receipts"]
	)
	# Serialize competing imports on the actual OA source, then recheck its immutable cashier reference.
	source = frappe.db.get_value(contracts.OA, cashier["source"], "name", for_update=True)
	_check(source and source in po.terms)
	table = frappe.qb.DocType(CONTRACT)
	for (raw,) in (
		frappe.qb.from_(table)
		.select(table.history)
		.where((table.source_kind == PO) & table.history.like("%carry_advance%"))
		.for_update()
	).run():
		old = json.loads(raw)[0].get("cashier", {})
		_check(old.get("ref") != cashier["ref"] and old.get("number") != cashier["number"])
	link.update(dict(source_kind=PO, source_name=name, unit=unit))
	store(link, "carry_advance", unit=unit, cashier=dict(cashier, basis=contracts.basis(po)))
