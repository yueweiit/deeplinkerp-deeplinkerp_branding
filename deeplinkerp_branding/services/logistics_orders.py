"""Use the receiving company's submitted order rows and their purchase UOM."""

from collections import defaultdict
from decimal import Decimal
from math import isfinite

import frappe
from frappe import _
from frappe.utils import escape_html

from .procurement_group_routes import scope_allows

SCOPE = "custom_dlp_transport_scope"
START = "2026-08-01"


def freight_codes(lines):
	"""Use the item master, including physical fixed assets without stock ledgers."""
	codes = {r.item_code for r in lines if r.item_code and not r.get("delivered_by_supplier")}
	if not codes:
		return set()
	return set(
		frappe.get_all(
			"Item",
			filters={"name": ["in", list(codes)]},
			or_filters={"is_stock_item": 1, "is_fixed_asset": 1},
			pluck="name",
			limit=0,
		)
	)


def install_scope():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	if not frappe.get_meta("Purchase Order").has_field(SCOPE):
		create_custom_fields(
			{
				"Purchase Order": [
					dict(
						fieldname=SCOPE,
						label="国际运输需求",
						fieldtype="Select",
						options="\n需国际运输\n本地采购",
						insert_after="schedule_date",
						allow_on_submit=1,
						no_copy=1,
					)
				]
			}
		)


def check_cargo(doc, strict=False):
	if strict and not doc.cargo:
		frappe.throw(_("请添加发货明细"))
	seen = set()
	physical = freight_codes(r for r in doc.cargo if r.purchase_order)
	for row in doc.cargo:
		if not isfinite(row.qty) or row.qty <= 0 or not isfinite(row.weight or 0) or (row.weight or 0) < 0:
			frappe.throw(_("请核对实发数量和毛重"))
		if row.kind == "待核对" and strict:
			frappe.throw(_("请先核对货物来源"))
		if row.purchase_order:
			po = order(
				row.purchase_order, row.source_company or doc.company, allow_draft=bool(doc.transport_data)
			)
			line = next((i for i in po.items if i.name == row.po_line), None)
			if not line or row.item_code != line.item_code or row.uom != line.uom or line.name in seen:
				frappe.throw(_("请从采购订单选择正确且不重复的物料行"))
			if line.item_code not in physical or line.get("delivered_by_supplier"):
				frappe.throw(_("请选择可发运的实物采购行"))
			seen.add(line.name)
			row.receive_mode = "采购入库"
		elif row.po_line or (strict and row.kind == "采购货物"):
			frappe.throw(_("请关联采购订单行"))
		if row.kind == "样品":
			if not row.purchase_order and row.receive_mode not in ("直接签收", "样品入库"):
				frappe.throw(_("请选择样品收货方式"))
			if strict and (
				not (row.item_code or row.description) or (not doc.transport_data and not row.purpose)
			):
				frappe.throw(_("样品需填品名及用途"))
			if row.project and row.department:
				frappe.throw(_("请选择项目或部门其中一项"))
			if strict and (
				(row.receive_mode == "直接签收" and not row.receiver)
				or (row.receive_mode == "样品入库" and not row.item_code)
			):
				frappe.throw(_("请指定签收人或入库物料"))
		for key, dt in (("project", "Project"), ("department", "Department")):
			if row.get(key):
				target = frappe.get_doc(dt, row.get(key))
				target.check_permission("read")
				if target.company and target.company != (row.delivery_company or doc.company):
					frappe.throw(_("项目或部门与收货公司不一致"))


def order(name, company=None, *, lock=False, allow_draft=False):
	doc = frappe.get_doc("Purchase Order", name, for_update=lock)
	doc.check_permission("read")
	if not scope_allows(doc.company) or (company and doc.company != company):
		frappe.throw(_("请选择实际收货公司的采购订单"), frappe.PermissionError)
	if (doc.docstatus != 1 and not (allow_draft and doc.docstatus == 0)) or doc.status in (
		"Closed",
		"On Hold",
		"Cancelled",
	):
		frappe.throw(_("采购订单未生效或已关闭"))
	if doc.is_subcontracted:
		frappe.throw(_("委外采购请从委外流程办理"))
	if doc.get(SCOPE) == "本地采购":
		frappe.throw(_("订单已标为本地采购，请先核对国际运输需求"))
	return doc


def reservations(names, exclude="", *, lock=False, breakdown=None):
	"""Do not deduct a posted receipt twice when it came from a reserved line."""
	if not names:
		return {}
	lines = frappe.qb.DocType("DLP Shipment Line")
	parent = frappe.qb.DocType("DLP Shipment")
	query = (
		frappe.qb.from_(lines)
		.join(parent)
		.on(lines.parent == parent.name)
		.select(
			lines.name,
			parent.stage,
			lines.po_line,
			lines.qty,
			lines.local_line,
			lines.purchase_order,
			lines.local_order,
			lines.delivery_company,
			lines.source_company,
		)
		.where(
			parent.stage.notin(["草稿", "已作废"])
			& (parent.archive == 0)
			& (parent.name != exclude)
			& (lines.purchase_order.isin(names) | lines.local_order.isin(names))
		)
	)
	# A confirmation may have waited for another transaction after establishing its read view.
	rows = (query.for_update() if lock else query).run(as_dict=True)
	if not rows:
		return {}
	receipt = frappe.qb.DocType("DLP Shipment Receipt")
	posted = frappe.qb.DocType("Purchase Receipt")
	detail = frappe.qb.DocType("Purchase Receipt Item")
	received = defaultdict(Decimal)
	query = (
		frappe.qb.from_(receipt)
		.join(posted)
		.on(receipt.reference == posted.name)
		.join(detail)
		.on((detail.name == receipt.ref_row) & (detail.parent == posted.name))
		.select(receipt.line_id, receipt.qty, detail.returned_qty)
		.where(
			(posted.docstatus == 1)
			& (receipt.ref_type == "Purchase Receipt")
			& receipt.line_id.isin([r.name for r in rows])
		)
	)
	for line, qty, returned in (query.for_update() if lock else query).run():
		received[line] += max(Decimal(0), Decimal(str(qty)) - Decimal(str(returned or 0)))
	held = defaultdict(Decimal)

	def hold(line, amount, stage):
		held[line] += amount
		if breakdown is not None and amount:
			bucket = {"待审批": "pending", "待发货": "ready"}.get(stage, "shipped")
			parts = breakdown.setdefault(line, {})
			parts[bucket] = parts.get(bucket, 0) + amount

	for row in rows:
		qty = Decimal(str(row.qty))
		net = max(Decimal(0), qty - received[row.name])
		if row.purchase_order in names:
			cross_company = row.source_company and row.delivery_company != row.source_company
			hold(row.po_line, qty if cross_company else net, row.stage)
		if row.local_order in names and row.local_line:
			hold(row.local_line, net, row.stage)
	return held


def remaining(row, held):
	return max(
		Decimal(0), Decimal(str(row.qty)) - Decimal(str(row.received_qty or 0)) - held.get(row.name, 0)
	)


def lock_orders(doc):
	names = sorted({r.purchase_order for r in doc.cargo if r.purchase_order})
	for name in names:
		frappe.db.get_value("Purchase Order", name, "name", for_update=True)
	return names


def check_packing_weight(doc):
	if doc.gross_kg and abs(sum(r.weight or 0 for r in doc.cargo) - doc.gross_kg) > 0.000001:
		frappe.throw(_("请核对整票和明细毛重"))


def _dispatch_weights(doc):
	if doc.transport_data:
		from .logistics_packing import manifest

		boxes, gross = manifest(frappe.parse_json(doc.transport_data)["packing"], doc.cargo, complete=True)
		if len(boxes) != doc.boxes or abs(gross - (doc.gross_kg or 0)) > 0.000001:
			frappe.throw(_("请核对整票和明细毛重"))
	if not doc.cargo:
		frappe.throw(_("请添加发货明细"))
	for row in doc.cargo:
		if not isfinite(row.weight or 0) or (row.weight or 0) <= 0:
			frappe.throw(
				_("第 {0} 行 {1} 缺少装箱毛重，请补齐混箱分项重量后发货").format(
					row.idx, escape_html(row.item_code or row.description or "")
				)
			)
		if not row.purchase_order and row.kind != "样品":
			frappe.throw(_("请关联采购订单行"))
	check_packing_weight(doc)


def reserve(doc):
	dispatch = doc.stage == "运输中"
	if dispatch:
		_dispatch_weights(doc)
	names = lock_orders(doc)
	held = reservations(names, doc.name, lock=True)
	for name in names:
		company = next(i.source_company or doc.company for i in doc.cargo if i.purchase_order == name)
		po = order(name, company, lock=True, allow_draft=bool(doc.transport_data and doc.stage != "运输中"))
		rows = {i.name: i for i in po.items if not i.get("delivered_by_supplier")}
		for item in doc.cargo:
			if item.purchase_order != name:
				continue
			line = rows.get(item.po_line)
			if (
				not line
				or line.item_code != item.item_code
				or line.uom != item.uom
				or Decimal(str(item.qty)) > remaining(line, held)
			):
				frappe.throw(_("本次发货超过订单行可安排数量"))
			# Use the same order unit and price as the costing handoff, without exposing prices.
			if dispatch and (
				not (po.currency or "").strip()
				or not isfinite(line.rate or 0)
				or (line.rate or 0) <= 0
				or not isfinite(item.qty or 0)
				or (item.qty or 0) <= 0
			):
				frappe.throw(
					_("第 {0} 行 {1} 缺少货值，请核对采购单价、币种和发货数量").format(
						item.idx, escape_html(item.item_code or "")
					)
				)


@frappe.whitelist(methods=["GET"])
def available(purchase_order: str):
	frappe.has_permission("DLP Shipment", "create", throw=True)
	return available_rows(order(purchase_order))


def available_rows(doc, *, held=None, physical=None):
	if held is None:
		held = reservations([doc.name])
	if physical is None:
		physical = freight_codes(doc.items)
	return {
		"company": doc.company,
		"items": [
			dict(
				purchase_order=doc.name,
				po_line=i.name,
				item_code=i.item_code,
				description=i.item_name,
				qty=float(remaining(i, held)),
				uom=i.uom,
				kind="采购货物",
				receive_mode="采购入库",
			)
			for i in doc.items
			if i.item_code in physical and not i.get("delivered_by_supplier") and remaining(i, held) > 0
		],
	}


def _origins(names):
	from . import purchase_source_contract as contract
	from .purchase_payment_service import can_read_fields
	from .purchase_source_service import _json

	starts = defaultdict(list)
	source = "OA Purchase Request"
	if frappe.db.exists("DocType", source) and frappe.has_permission(source, "read"):
		fields = ["name", "apply_date", "purchase_order", "execution_region"]
		if not can_read_fields(source, set(fields) - {"name"}):
			return starts
		for r in frappe.get_list(
			source,
			fields=fields,
			filters={"purchase_order": ["in", names]},
			limit_page_length=0,
		):
			starts[r.purchase_order].append(r)
		# The sourcing flow keeps one original request across several supplier orders.
		demand = frappe.qb.DocType("DLP Sourcing Request")
		links = frappe.qb.DocType("DLP Sourcing Order")
		pairs = (
			frappe.qb.from_(links)
			.join(demand)
			.on(links.parent == demand.name)
			.select(demand.source_name, links.purchase_order)
			.where((demand.source_type == "OA") & links.purchase_order.isin(names))
		).run()
		if pairs:
			visible = {
				r.name: r
				for r in frappe.get_list(
					source,
					filters={"name": ["in", [s for s, po in pairs]]},
					fields=fields,
					limit=0,
				)
			}
			for key, name in pairs:
				if key in visible and visible[key].purchase_order != name:
					starts[name].append(visible[key])
		# Some legacy imports only populated the execution region on the original form.
		missing = {r.name for rows in starts.values() for r in rows if not r.execution_region}
		if missing and can_read_fields(source, {"raw_payload"}):
			regions = {}
			for row in frappe.get_list(
				source, filters={"name": ["in", list(missing)]}, fields=["name", "raw_payload"], limit=0
			):
				try:
					form = _json(row.raw_payload)
					regions[row.name] = contract.fields(
						{
							"form_component_values": form.get("formComponentValues")
							or form.get("form_component_values")
						}
					).get("region")
				except (ValueError, TypeError, AttributeError):
					continue
			for rows in starts.values():
				for row in rows:
					if row.name in regions:
						row.execution_region = regions[row.name]
	return starts


def shipping_candidates(company="", *, search="", since=START, drafts=False, breakdown=None):
	"""Filter authorized orders and their open physical lines before applying either page size."""
	from frappe.utils import getdate

	from . import purchase_source_contract as contract
	from .purchase_payment_service import _require_fields

	frappe.has_permission("Purchase Order", "read", throw=True)
	fields = ["name", "company", "supplier", "creation", "transaction_date", "docstatus", SCOPE]
	_require_fields(
		"Purchase Order", {SCOPE, "company", "supplier", "status", "is_subcontracted", "per_received"}
	)
	filters = {
		"docstatus": ["<", 2] if drafts else 1,
		"status": ["not in", ["Closed", "Cancelled", "On Hold"]],
		"is_subcontracted": 0,
		"per_received": ["<", 100],
	}
	if company:
		filters["company"] = company
	term = search.strip()
	data = frappe.get_list(
		"Purchase Order",
		fields=fields,
		filters=filters,
		or_filters=[[key, "like", f"%{term}%"] for key in ("name", "supplier")] if term else None,
		order_by="modified desc, name" if drafts else "creation desc, name desc",
		limit=0,
	)
	allowed = {c for c in {d.company for d in data} if scope_allows(c)}
	data = [d for d in data if d.company in allowed and d.get(SCOPE) != "本地采购"]
	names = [d.name for d in data]
	if not names:
		return [], set(), {}
	_require_fields(
		"Purchase Order Item", {"item_code", "qty", "received_qty", "delivered_by_supplier"}, "Purchase Order"
	)
	lines = frappe.get_all(
		"Purchase Order Item",
		fields=["parent", "name", "item_code", "qty", "received_qty"],
		filters={"parent": ["in", names], "parenttype": "Purchase Order", "delivered_by_supplier": 0},
		limit=0,
	)
	physical = freight_codes(lines)
	held = reservations(names, breakdown=breakdown)
	free = {i.parent for i in lines if i.item_code in physical and remaining(i, held) > 0}
	starts = _origins(list(free)) if free else {}
	rows = []
	for d in data:
		if d.name not in free:
			continue
		oa = starts.get(d.name, [])
		original = oa[0].apply_date if len(oa) == 1 else None
		region = oa[0].execution_region if len(oa) == 1 else ""
		normalized = contract.oa.normalized(region)
		if (
			d.get(SCOPE) != "需国际运输"
			and normalized in contract.EXECUTION_REGIONS
			and normalized.startswith(("墨西哥", "mexico", "méxico"))
		):
			continue
		when = getdate(original or d.transaction_date or d.creation)
		if since and when < getdate(since):
			continue
		rows.append(
			dict(
				name=d.name,
				company=d.company,
				supplier=d.supplier,
				initiated=when,
				basis="申请日期" if original else "订单日期" if d.transaction_date else "ERP 创建日期",
				region=region or "",
				scope=d.get(SCOPE) or "待核对",
				docstatus=d.docstatus,
				transaction_date=d.transaction_date,
			)
		)
	return rows, physical, held


@frappe.whitelist(methods=["GET"])
def pending(company: str = "", since: str = START, start: int = 0):
	frappe.has_permission("DLP Shipment", "read", throw=True)
	rows, _, _ = shipping_candidates(company, since=since)
	offset = max(0, int(start))
	return {"rows": rows[offset : offset + 50], "total": len(rows)}
