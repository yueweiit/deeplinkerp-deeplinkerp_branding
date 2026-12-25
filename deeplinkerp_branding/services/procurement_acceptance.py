"""One decision per submitted receipt, signing order and beneficiary BU."""

import json
from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import flt

from . import bu_delivery
from . import procurement_sourcing_record as rec
from .operations import UNITS, _allow, _check
from .procurement_settlement import ACCEPTANCE, CONTRACT, PI, PO, PR, enabled, enrolled, expect, record, store
from .procurement_sourcing_terms import plain
from .purchase_repost_boundary import procurement_entry


def _review_units():
	# A directory label or a cashier assignment is not a mandate to approve goods.
	user = frappe.session.user
	if user == "Administrator":
		return set(UNITS)
	if not frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"}):
		return set()
	groups = {"DLP Purchase Acceptance " + unit: unit for unit in UNITS}
	return {
		groups[name]
		for name in frappe.get_all(
			"User Group Member",
			filters={"user": user, "parenttype": "User Group", "parent": ["in", list(groups)]},
			pluck="parent",
		)
	}


def _origin(order):
	link = frappe.db.get_value(rec.ORDER_LINK, {"purchase_order": order}, "parent")
	if link:
		from .bu_procurement import demand_unit

		state = json.loads(frappe.db.get_value(rec.REQUEST, link, "payload"))
		unit = demand_unit(state)
		kind = (
			"Service"
			if state.get("service")
			else state.get("purchase_type") or state.get("order_purchase_type")
		)
		return unit, kind or "Production", (state.get("allocation") or {}).get("unit")
	sub = frappe.db.get_value("DLP Maquila Request", {"purchase_order": order}, "name")
	return None, "Subcontract" if sub else "Production", None


def _basis(pr):
	# Keep the physical receipt line as identity even when there is a second, local order.
	returns = bu_delivery.returned_stock([r.name for r in pr.items])
	# At submission, only the receipt reference is authoritative. A local order line may be split
	# over several imports. Never pick whichever shipment happens to be returned first.
	links = {}
	for ref in bu_delivery.cross_rows(receipts=[pr.name]):
		_check(
			links.setdefault(ref.name, (ref.purchase_order, ref.po_line))
			== (ref.purchase_order, ref.po_line),
			"入库行关联多张签约订单，请核对。",
			"La recepción corresponde a más de una orden.",
		)
	local = {
		r.local_line
		for r in frappe.get_all(
			"DLP Shipment Line",
			filters={
				"local_line": [
					"in",
					[r.purchase_order_item for r in pr.items if r.purchase_order_item] or ["-"],
				]
			},
			fields=["local_line", "delivery_company", "source_company"],
		)
		if r.source_company != r.delivery_company
	}
	groups = defaultdict(list)
	orders = {}
	for row in pr.items:
		if not row.purchase_order or not row.purchase_order_item:
			continue
		order, key = links.get(row.name, (row.purchase_order, row.purchase_order_item))
		if order not in orders:
			orders[order] = frappe.get_doc(PO, order)
		po = orders[order]
		line = next((i for i in po.items if i.name == key), None)
		_check(
			line and line.item_code == row.item_code and po.docstatus == 1,
			"入库明细与采购订单不一致。",
			"La recepción no coincide con la orden.",
		)
		stock = Decimal(str(row.stock_qty)) - returns[row.name]
		if stock <= 0:
			continue
		qty = stock / Decimal(str(line.conversion_factor))
		groups[order].append(
			dict(
				receipt_line=row.name,
				order_line=key,
				item_code=row.item_code,
				item_name=row.item_name,
				qty=float(qty),
				uom=line.uom,
				rate=line.rate,
				amount=flt(
					row.net_amount
					if order == row.purchase_order and not returns[row.name]
					else qty * Decimal(str(line.net_rate)),
					line.precision("net_amount"),
				),
				physical_order=row.purchase_order,
				unlinked=row.purchase_order_item in local and row.name not in links,
				physical_line=row.purchase_order_item,
				physical_qty=float(stock / Decimal(str(row.conversion_factor))),
			)
		)
	for order, lines in sorted(groups.items()):
		po = orders[order]
		unit, kind, buyer = _origin(order)
		if not unit:
			from .procurement_contracts import source

			for k, n in [(PO, order), source(po)]:
				unit = frappe.db.get_value(CONTRACT, {"source_kind": k, "source_name": n}, "unit")
				if unit:
					break
		yield (
			order,
			unit,
			kind,
			dict(
				company=po.company,
				supplier=po.supplier,
				currency=po.currency,
				buyer=buyer,
				date=str(pr.posting_date),
				report=pr.remarks if kind == "Service" else "",
				period=pr.get("custom_service_month") if kind == "Service" else "",
				lines=lines,
				total=flt(sum(r["amount"] for r in lines), po.precision("net_total")),
			),
		)


def _sync(pr):
	current = set()
	if pr.docstatus == 1:
		for order, unit, kind, data in _basis(pr):
			item = record(ACCEPTANCE, pr.name, order, lock=True)
			current.add(item.record_key)
			if item.snapshot == rec.encode(data) and (not unit or item.unit == unit):
				continue
			if not item.is_new():
				# Do not mutate the approved basis, draft or posted amounts on a return.
				store_review(item, "quantity_changed")
				continue
			item.update(
				dict(
					receipt=pr.name,
					purchase_order=order,
					unit=unit or "",
					purchase_type=kind,
					status="Unlinked"
					if any(r["unlinked"] for r in data["lines"])
					else "Pending"
					if unit in UNITS
					else "Unassigned",
					snapshot=rec.encode(data),
				)
			)
			store(item, "received", unit=unit, basis=data)
	for name in frappe.get_all(ACCEPTANCE, filters={"receipt": pr.name}, pluck="name"):
		if name not in current:
			item = frappe.get_doc(ACCEPTANCE, name, for_update=True)
			if item.status == "Unlinked" and current:
				item.status = "Relinked"
				store(item, "linked_to_signing_order")
			else:
				store_review(item, "cancelled" if pr.docstatus == 2 else "returned")


def store_review(item, reason):
	if item.status != "Reconcile":
		item.status = "Reconcile"
		store(item, reason, invoice=item.invoice)


def receipt_event(doc, method):
	if method not in ("on_submit", "on_cancel") or not enabled():
		return
	if doc.is_return:
		if doc.return_against and frappe.db.exists(ACCEPTANCE, {"receipt": doc.return_against}):
			_sync(frappe.get_doc(PR, doc.return_against, for_update=True))
	elif enrolled(doc):
		_sync(doc)


def inbox():
	if not enabled():
		return
	units = _review_units()
	if not units:
		return
	for row in frappe.get_all(
		ACCEPTANCE,
		filters={"unit": ["in", sorted(units)], "status": "Pending"},
		fields=[
			"name",
			"receipt",
			"purchase_order",
			"unit",
			"purchase_type",
			"revision",
			"creation",
			"snapshot",
		],
	):
		data = json.loads(row.pop("snapshot"))
		row.update(
			dict(
				company=data["company"],
				title=f"{row.receipt} · {row.purchase_order} · {data['supplier']}",
				group_request=row.receipt,
			)
		)
		yield row.purchase_type, "acceptance", row, {"unit": row.unit}


def _check_live(item, pr):
	_check(pr.docstatus == 1 and not pr.is_return)
	for order, unit, _kind, data in _basis(pr):
		if order != item.purchase_order:
			continue
		_check(not unit or item.unit == unit, "请核对原承担 BU。", "Revisa la unidad beneficiaria.")
		_check(
			rec.encode(data) == item.snapshot,
			"入库数量或订单已变，请重新核对。",
			"Cambió la orden o recepción.",
		)
		_check(
			not any(r["unlinked"] for r in data["lines"]),
			"请先关联物流收货明细。",
			"Vincula la recepción de logística.",
		)
		if any(r["physical_order"] != order for r in data["lines"]):
			linked = {r.name for r in bu_delivery.cross_rows(receipts=[pr.name], purchase_order=[order])}
			_check(
				all(r["physical_order"] == order or r["receipt_line"] in linked for r in data["lines"]),
				"跨公司入库尚未核对。",
				"Falta vincular la recepción entre empresas.",
			)
		return data
	_check(False, "本批已撤销或全部退回。", "La recepción fue cancelada o devuelta.")


@frappe.whitelist(methods=["GET"])
def review(name: str):
	_allow(enabled())
	item = frappe.get_doc(ACCEPTANCE, name)
	_allow(item.unit in _review_units() and item.status == "Pending")
	return dict(
		name=name,
		revision=item.revision,
		receipt=item.receipt,
		order=item.purchase_order,
		receipt_link=bool(frappe.has_permission(PR, "read", item.receipt)),
		order_link=bool(frappe.has_permission(PO, "read", item.purchase_order)),
		unit=item.unit,
		**_check_live(item, frappe.get_doc(PR, item.receipt)),
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def decide(name: str, revision: int, action: str, reason: str = "", unit: str = ""):
	from .procurement_invoice import draft

	_allow(enabled())
	key = frappe.db.get_value(ACCEPTANCE, name, ["receipt", "purchase_order"], as_dict=True)
	_allow(key)
	pr = frappe.get_doc(PR, key.receipt, for_update=True)
	po = frappe.get_doc(PO, key.purchase_order, for_update=True)
	item = frappe.get_doc(ACCEPTANCE, name, for_update=True)
	if action == "resubmit":
		_allow(
			po.has_permission("write")
			and pr.has_permission("read")
			and item.status in ("Returned", "Unassigned", "Reconcile")
			and not item.invoice
		)
		expect(item, revision)
		reason = plain(reason, required=True, limit=800)
		origin, _, _ = _origin(po.name)
		_check(unit in UNITS and (not origin or origin == unit))
		_check(pr.docstatus == 1)
		current = next((data for order, _, _, data in _basis(pr) if order == po.name), None)
		_check(current)
		item.status, item.unit, item.snapshot = "Pending", unit, rec.encode(current)
		_check_live(item, pr)
		store(item, action, unit=unit, reason=reason, basis=current)
	else:
		_allow(item.unit in _review_units() and action in ("approve", "return"))
		if (
			action == "approve"
			and item.status == "Approved"
			and item.invoice
			and item.revision == revision + 1
		):
			return dict(status=item.status, invoice=item.invoice)
		expect(item, revision)
		_check(item.status == "Pending")
		data = _check_live(item, pr)
		if action == "return":
			reason = plain(reason, required=True, limit=800)
			item.status = "Returned"
			store(item, action, reason=reason)
		else:
			item.invoice = draft(item, pr, po, data)
			item.status = "Approved" if item.invoice else "Reconcile"
			store(
				item, action if item.invoice else "overlap", invoice=item.invoice, unit=item.unit, basis=data
			)
	return dict(status=item.status, invoice=item.invoice)


def progress(**filters):
	if not enabled():
		return []
	result = []
	for row in frappe.get_all(
		ACCEPTANCE,
		filters=filters,
		fields=[
			"name",
			"purchase_order",
			"receipt",
			"unit",
			"revision",
			"status",
			"invoice",
			"history",
			"purchase_type",
		],
		order_by="creation",
	):
		if row.status == "Relinked":
			continue
		last = json.loads(row.pop("history"))[-1]
		row.reason = last.get("reason")
		row.unassigned = row.status == "Pending" and not frappe.db.exists(
			"User Group Member", {"parenttype": "User Group", "parent": "DLP Purchase Acceptance " + row.unit}
		)
		row.posted = bool(row.invoice and frappe.db.get_value(PI, row.invoice, "docstatus") == 1)
		result.append(row)
	return result


def order_facts(order):
	from .purchase_payment_service import can_read_fields

	result = dict(shipments=[], lines=[], batches=[], docstatus=order.docstatus)
	if can_read_fields(PO, {"status"}):
		result["order_status"] = order.status
	if can_read_fields(PO + " Item", {"item_code", "qty", "received_qty", "uom"}, PO):
		net = bu_delivery.net_quantities([order.name])
		result["lines"] = [
			dict(item_code=r.item_code, qty=r.qty, received=float(net[r.name]), uom=r.uom)
			for r in order.items
		]
	if frappe.has_permission("DLP Shipment", "read"):
		result["shipments"] = frappe.get_list(
			"DLP Shipment",
			filters=[["DLP Shipment Line", "purchase_order", "=", order.name]],
			fields=["name", "tracking", "stage"],
			distinct=True,
			limit=0,
		)
	if can_read_fields(PO, {"advance_paid"}):
		result["advance"] = order.advance_paid
	from .procurement_contracts import missing

	result["held"] = bool(missing([order.name]))
	if frappe.has_permission(PR, "read"):
		for batch in progress(purchase_order=order.name):
			if not frappe.has_permission(PR, "read", batch.receipt):
				result["batches_partial"] = True
				continue
			if batch.invoice and not frappe.has_permission(PI, "read", batch.invoice):
				batch.invoice = None
			if (
				batch.invoice
				and batch.posted
				and can_read_fields(PI, {"outstanding_amount", "party_account_currency"})
			):
				batch.balance, batch.currency = frappe.db.get_value(
					PI, batch.invoice, ["outstanding_amount", "party_account_currency"]
				)
			result["batches"].append(batch)
	return result


def _unit_labels(batches, units):
	from .bu_directory import _registry, unit_labels

	codes = (set(units) | {row.get("unit") for row in batches}).intersection(UNITS)
	return unit_labels(_registry(), sorted(codes)) if codes else {}


@frappe.whitelist(methods=["GET"])
def overview(kind: str, name: str):
	if not enabled():
		return
	_allow(kind in (PO, PR, PI))
	doc = frappe.get_doc(kind, name)
	doc.check_permission("read")
	if kind == PO:
		from .procurement_contracts import _current
		from .procurement_discussion import order_journey
		from .procurement_group_routes import buyer

		facts = order_facts(doc)
		journey = order_journey(doc, facts)
		if journey is not None:
			from .procurement_payables import cashier_position
			from .purchase_payment_service import _quiet_link_errors, can_read_fields

			decl, link = _current(doc)
			facts["unit"] = _origin(name)[0] or link.unit or decl.unit
			if doc.docstatus == 1 and can_read_fields(PO, {"currency", "grand_total", "advance_paid"}):
				try:
					with _quiet_link_errors():
						if position := cashier_position(doc):
							facts["cashier"] = position["summary"]
				except (frappe.PermissionError, frappe.ValidationError):
					facts["cashier_review"] = True
		can_contract = frappe.session.user == "Administrator" or (buyer() and doc.has_permission("write"))
		# Before a first receipt, a carry-over may still lack the BU that would receive its approval.
		# Existing batches have their own snapshot and are corrected on the receipt instead.
		if (
			can_contract
			and journey is not None
			and doc.docstatus == 1
			and doc.status not in ("Closed", "On Hold")
			and not facts["batches"]
			and not facts.get("batches_partial")
			and not journey.get("request")
			and not _origin(name)[0]
			and any(line["received"] < line["qty"] for line in facts["lines"])
		):
			facts["needs_unit"] = not facts["unit"]
		return dict(
			**facts,
			journey=journey,
			can_contract=can_contract,
			unit_labels=_unit_labels(facts["batches"], [facts.get("unit")]),
		)
	batches = progress(**{"receipt" if kind == PR else "invoice": name})
	for row in batches:
		row.edit = bool(
			kind == PR
			and not row.invoice
			and row.status in ("Returned", "Unassigned", "Reconcile")
			and frappe.has_permission(PO, "write", row.purchase_order, throw=False)
		)
		if row.invoice and not frappe.has_permission(PI, "read", row.invoice):
			row.invoice = None
	from .operations import FINANCE

	units = sorted(UNITS) if any(r.edit for r in batches) else []
	return dict(
		batches=batches,
		units=units,
		unit_labels=_unit_labels(batches, units),
		can_refresh=kind == PI
		and doc.docstatus == 0
		and doc.has_permission("submit")
		and (frappe.session.user == "Administrator" or bool(FINANCE.intersection(frappe.get_roles()))),
	)
