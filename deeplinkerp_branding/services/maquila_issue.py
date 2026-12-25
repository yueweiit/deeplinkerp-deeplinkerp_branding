"""Match a released MES operation to an authorised material request and actual source bins."""

import json
from collections import defaultdict

import frappe
from frappe.utils import flt

from . import maquila_catalog as catalog
from . import procurement_subcontract as lots
from .maquila_catalog import require
from .procurement_subcontract_control import ORDER, stage_filters


def _requests(company, odt):
	filters = dict(
		company=company,
		custom_odt=odt,
		docstatus=1,
		material_request_type="Material Issue",
		status=["not in", ["Stopped", "Cancelled", "Transferred", "Issued", "Completed"]],
	)
	for name in frappe.get_list("Material Request", filters=filters, pluck="name", limit_page_length=0):
		source, articles = lots._production(None, name)
		if source["odt"] == odt:
			yield name, source, articles


def matches(line):
	"""A shared product BOM is not a default for every SKU, colour or operation."""
	sales = catalog._sales(line["sales"])
	pending = {sku for sale in sales.values() for sku, left in sale.get("balances", []) if left > 0}
	if line.get("allocations"):
		pending &= {part["article"] for part in line["allocations"]}
	mrs = list(_requests(line["company"], line["odt"]))
	skus = pending & {sku for _, _, codes in mrs for sku in codes}
	if not skus:
		return []
	items = {
		i.name: i.item_name
		for i in frappe.get_list(
			"Item",
			filters={"name": ["in", sorted(skus)], "disabled": 0},
			fields=["name", "item_name"],
			limit_page_length=0,
		)
	}
	if not items:
		return []
	filters = dict(
		company=line["company"],
		product=line["product"],
		article=["in", list(items)],
		route_code=line["route"],
		source_bom=["in", line["boms"]],
		name=["like", "stage-%"],
	)
	records = frappe.get_all(lots.register.REGISTER, filters=filters, fields=["erp_bom", "approved_recipe"])
	if not records:
		return []
	active = set(
		frappe.get_list(
			"BOM",
			filters=dict(stage_filters(line["company"]), name=["in", [r.erp_bom for r in records]]),
			pluck="name",
			limit_page_length=0,
		)
	)
	result = []
	for row in records:
		stage = json.loads(row.approved_recipe)["stage"]
		sku = stage["article"]
		if row.erp_bom not in active or stage["step"] != line["step"] or sku not in items:
			continue
		for request, source, articles in mrs:
			if sku not in articles or source["product_code"] != line["product"]:
				continue
			if source.get("order_id") and source["order_id"] not in line["ids"]:
				continue
			result.append(
				dict(
					request=request,
					article=sku,
					label=items[sku],
					bom=row.erp_bom,
					sku=stage["sku"],
					step=stage["step"],
					source=stage["source"],
					odt=line["odt"],
				)
			)
	return sorted(result, key=lambda r: (r["article"], r["request"], r["bom"]))


def unique(choices, bom=None):
	options = [c for c in choices if not bom or c["bom"] == bom]
	require(
		len({c["bom"] for c in options}) == 1,
		"请按当前领料单选择型号，核对工序 BOM。",
		"Selecciona el modelo y verifica la BOM de la operación.",
	)
	return options[0]["bom"]


def locations(company, supplier_warehouse, needs, own=None):
	"""Use only readable leaf bins. Hard reservations can overlap sales reservations."""
	from .inventory_location_edit import stock_entry_warehouses
	from .inventory_quick_lookup import legacy_issue_warehouses

	bins = frappe.get_list(
		"Bin",
		filters={"item_code": ["in", list(needs)], "actual_qty": [">", 0]},
		fields=[
			"item_code",
			"warehouse",
			"actual_qty",
			"reserved_stock",
			"reserved_qty",
			"reserved_qty_for_production",
			"reserved_qty_for_sub_contract",
		],
		limit_page_length=0,
	)
	visible = set()
	if bins:
		visible = {
			w.name
			for w in frappe.get_list(
				"Warehouse",
				filters={
					"company": company,
					"is_group": 0,
					"disabled": 0,
					"name": ["in", list({b.warehouse for b in bins})],
				},
				fields=["name", "warehouse_type"],
				limit_page_length=0,
			)
			if w.name != supplier_warehouse and w.warehouse_type != "Transit"
		}
		visible = stock_entry_warehouses(visible) - legacy_issue_warehouses(company)
	choices = defaultdict(list)
	for b in bins:
		if b.warehouse not in visible:
			continue
		key = (b.item_code, b.warehouse)
		other = max(0, b.reserved_qty_for_sub_contract - (own or {}).get(key, 0))
		net = b.actual_qty - max(0, b.reserved_stock, b.reserved_qty + b.reserved_qty_for_production + other)
		if net > 0:
			choices[b.item_code].append((flt(net, 9), b.warehouse))
	return {code: sorted(options, key=lambda pair: (-pair[0], pair[1])) for code, options in choices.items()}


def plan(company, outside, data, qty, *, required=False):
	doses = list(lots.stages.doses(data, qty))
	choices = locations(company, outside, data["quantities"])
	uom = {r["target"]: r["stock_uom"] for r in data["lines"]}
	result = []
	for code, exact, posted in doses:
		available, warehouse = next(iter(choices.get(code, [])), (0, ""))
		enough = available >= posted
		if required:
			require(
				enough,
				f"{code} 单个库位可用 {available:g}，本批需 {posted:g}。请减小批量或先调拨。",
				f"{code}: disponible en una ubicación: {available:g}. Se requieren {posted:g}. Reduce el lote o transfiere existencias.",
			)
		result.append(
			dict(
				code=code,
				warehouse=warehouse,
				available=available,
				enough=enough,
				exact=exact,
				posted=posted,
				unit=uom[code],
			)
		)
	return result


@frappe.whitelist(methods=["GET"])
def models(name: str):
	from .maquila_requests import REQUEST, revalidate, scope

	doc = lots._read(REQUEST, name)
	doc.check_permission("write")
	require(
		doc.status == "Approved" and doc.with_stock and doc.company in scope(),
		"请选择已批准的发料申请。",
		"Selecciona una solicitud de materiales aprobada.",
	)
	return [matches(line) for line in revalidate(doc)]


def _line_options(po, record):
	lines = json.loads(record.lines_json)
	for row in po.items:
		if not row.fg_item or row.qty <= row.subcontracted_qty:
			continue
		line = lines[row.idx - 1]
		available = flt((row.qty - row.subcontracted_qty) * row.fg_item_qty / row.qty, 6)
		for match in matches(line):
			if match["bom"] == row.bom and match["sku"] == row.fg_item:
				yield dict(match, detail=row.name, available=available, process=line["process"])


@frappe.whitelist(methods=["GET"])
def batches(purchase_order: str):
	from .maquila_orders import _request

	frappe.has_permission(ORDER, "create", throw=True)
	po = lots.purchase(purchase_order)
	record = _request(po.name)
	if not record or not record.with_stock:
		return {"manual": True}
	return dict(lines=list(_line_options(po, record)), company=po.company)


@frappe.whitelist(methods=["GET"])
def preview(purchase_order: str, detail: str, qty: float):
	frappe.has_permission(ORDER, "create", throw=True)
	po = lots.purchase(purchase_order)
	line = lots.source_line(po, detail)
	require(
		0 < qty <= flt((line.qty - line.subcontracted_qty) * line.fg_item_qty / line.qty, 6),
		"本批数量超出订单可安排数量。",
		"La cantidad supera el saldo de la orden.",
	)
	data = lots.stages.registered(line.bom)
	require(
		data and data["stage"]["company"] == po.company and line.fg_item == data["parent"],
		"请先匹配工序 BOM。",
		"Vincula la BOM de la operación.",
	)
	bom = lots._read("BOM", line.bom)
	lots.stages._check_record(bom, data)
	return plan(po.company, po.supplier_warehouse, data, qty)


def pick(rows, previous=None):
	"""Keep the previewed positions, or ask for a refresh rather than silently switching."""
	selected = {r["code"]: r["warehouse"] for r in rows}
	if previous is not None:
		require(
			previous == selected,
			"可用库位已变，请重新查看发料明细。",
			"Cambiaron las ubicaciones. Actualiza el detalle del envío.",
		)
	return selected


def check_stock(order, movements=None):
	"""Check the assigned position again; a submitted order has its own reservation."""
	own, requested = defaultdict(float), defaultdict(float)
	for row in order.supplied_items:
		key = row.rm_item_code, row.reserve_warehouse
		if movements is None:
			requested[key] += row.required_qty
		else:
			own[key] += max(0, row.required_qty - row.total_supplied_qty)
	for row in movements or []:
		requested[row.item_code, row.s_warehouse] += row.transfer_qty
	choices = locations(order.company, order.supplier_warehouse, {k[0] for k in requested}, own)
	for (code, wh), amount in requested.items():
		available = next((n for n, loc in choices.get(code, []) if loc == wh), 0)
		require(
			0 < amount <= available + 1e-9,
			f"{code} 发料库位可用量不足，请核对库位和实发数量。",
			f"Existencias insuficientes de {code}. Revisa la ubicación y la cantidad a enviar.",
		)
