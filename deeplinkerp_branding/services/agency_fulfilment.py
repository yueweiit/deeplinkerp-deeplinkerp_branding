"""A native Mexican receipt order is a goods document, never a second external award."""

import json
from decimal import Decimal

import frappe
from frappe.utils import today

from . import procurement_agency as agency
from . import procurement_sourcing_quotations as quotes
from . import procurement_sourcing_record as rec
from . import purchase_fulfilment_service as links
from .operations import _allow, _check
from .purchase_repost_boundary import procurement_entry


def source(name, order, *, write=False):
	doc = rec.request_doc(name, lock=write)
	state = json.loads(doc.payload)
	_allow(
		doc.status == "Ordered"
		and not state.get("unit")
		and state.get("agency")
		and any(o.purchase_order == order for o in doc.orders)
	)
	agency.require_offer(doc, state)
	po = links._order(order, write=write, lock=write)
	_check(po.company == doc.company and po.docstatus != 2)
	rows = [
		r
		for r in state["submission"]["snapshot"]["rows"]
		if (r["supplier"], r["currency"]) == (po.supplier, po.currency)
	]
	_check(len(rows) == len(po.items))
	for item, row in zip(po.items, rows, strict=True):
		_check(item.supplier_quotation_item == row["supplier_quotation_item"] and matches(item, row))
	return doc, state, po, rows


def matches(item, other):
	return all(item.get(k) == other.get(k) for k in ("item_code", "uom", "stock_uom")) and all(
		Decimal(str(item.get(k))) == Decimal(str(other.get(k))) for k in ("rate", "qty", "conversion_factor")
	)


def pairs(po, candidate):
	items = list(candidate["items"])
	if po.currency != candidate["currency"] or len(items) != len(po.items):
		return []
	result = []
	for item in po.items:
		found = next((i for i, c in enumerate(items) if matches(item, c)), None)
		if found is None:
			return []
		result.append((item, items.pop(found)["name"]))
	return result


def active(po):
	return frappe.get_all(
		links.DOCTYPE,
		filters={"active": 1, "external_order": po.name},
		fields=["name", "external_item", "internal_order", "internal_item", "allocated_qty"],
		order_by="name",
	)


def _choices(po, beneficiary):
	candidates = links.get_link_candidates(po.name, beneficiary)["purchase_orders"]
	return {
		c["name"]: c["modified"]
		for c in candidates
		if pairs(po, c) and not frappe.db.exists(links.DOCTYPE, {"internal_order": c["name"], "active": 1})
	}


@frappe.whitelist(methods=["POST"])
def options(name: str, order: str):
	doc, _state, po, _rows = source(name, order)
	current = active(po)
	linked = sorted({links._order(link.internal_order).name for link in current if link.internal_order})
	return dict(
		linked=linked,
		choices={} if current else _choices(po, doc.beneficiary_company),
		modified=str(po.modified),
		company=doc.beneficiary_company,
		live=po.docstatus == 1,
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def connect(name: str, order: str, modified: str, target: str = "", revision: str = ""):
	rec.require_buyer()
	doc, _state, po, _rows = source(name, order, write=True)
	_check(po.docstatus == 1 and po.status not in ("Closed", "On Hold") and str(po.modified) == modified)
	_check(
		not links._current_allocations(po.name, None),
		"订单已有内部关联，请刷新",
		"La orden ya tiene vínculo interno, actualiza",
	)
	co = doc.beneficiary_company
	if target:
		inside = links._order(target, lock=True)
		_check(inside.company == co and str(inside.modified) == revision and inside.docstatus != 2)
		_check(not links._current_allocations(po.name, target))
	else:
		_check(not _choices(po, co), "请先核对已有内部订单", "Revisa primero las órdenes internas existentes")
		inside = _draft(po, co)
	mapping = pairs(po, links.order_data(inside))
	_check(
		mapping and inside.status not in ("Closed", "On Hold"),
		"请在采购订单逐行核对关联",
		"Revisa los vínculos por partida en la orden",
	)
	for item, key in mapping:
		links.save_link(
			po.name,
			item.name,
			po.company,
			co,
			"external_internal",
			item.qty,
			str(po.modified),
			inside.name,
			key,
			str(inside.modified),
		)
	return dict(order=inside.name)


def suppliers_for_center():
	return frappe.get_list(
		"Supplier",
		filters={"is_internal_supplier": 1, "represents_company": agency.company(), "disabled": 0},
		pluck="name",
		limit=2,
	)


def _draft(po, co):
	suppliers = suppliers_for_center()
	_check(
		len(suppliers) == 1,
		"请先配置广州凌翔对应的唯一内部供应商",
		"Configura un único proveedor interno que represente a Guangzhou Lingxiang",
	)
	order = quotes.buying_doc("Purchase Order", co, suppliers[0], po.currency)
	order.schedule_date = max(today(), str(po.schedule_date or today()))
	for item in po.items:
		row = {k: item.get(k) for k in ("item_code", "qty", "uom", "stock_uom", "conversion_factor", "rate")}
		quotes.append_item(order, row, schedule_date=order.schedule_date)
	quotes.write_native(order)
	order.reload()
	_check(order.docstatus == 0 and order.company == co)
	for item, original in zip(order.items, po.items, strict=True):
		quotes.check_row(order, item, original.as_dict())
	quotes.check_totals(order)
	return order
