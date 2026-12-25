"""Use a verified operation of a shared MES bill, scoped to the factory on the production request."""

import json
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import flt

from . import mes_bom_register as reg
from .mes_bom_rules import stage_inputs, stage_recipe
from .procurement_subcontract_control import ORDER, PO, check, stage_filters

STALE = "The MES version or operation materials have changed. Refresh the published bill and preview again."
WRONG_FACTORY = "The product or output SKU does not belong to the production company."
UNSUPPORTED = "MES does not define a unique reportable output and input ratio for this operation."
MISMATCH = "The operation BOM must match the purchase line, factory, finished SKU and MES operation."
SELECT = "Select the specific operation BOM from the MES preview for this output SKU."
UNAVAILABLE = "Complete the stock item and unit mappings for this operation before activation."


def can_preview():
	return bool(
		frappe.has_permission("BOM", "read")
		and (
			frappe.has_permission(ORDER, "create")
			or frappe.has_permission(PO, "create")
			or frappe.has_permission("BOM", "create")
		)
	)


def _can_write():
	return all(
		frappe.has_permission(dt, action)
		for dt, action in (
			("BOM", "create"),
			("BOM", "submit"),
			(reg.REGISTER, "create"),
			(reg.REGISTER, "write"),
			("Item", "write"),
		)
	)


def access(write=False):
	if not can_preview() or (write and not _can_write()):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def calculate(company, source, article, step):
	live = reg.read_source("stage", article, source["product"], source["bom"], source["route"])
	try:
		inputs = stage_inputs(source, article, step, live)
	except ValueError as exc:
		frappe.throw(_(UNSUPPORTED if str(exc) == "output" else STALE))
	parent, lines, _inferred = inputs
	items = reg.read_items([parent, *(r[0] for r in lines)])
	if parent in items and frappe.get_meta("Item").has_field("custom_overseas_business_entity"):
		owner = frappe.db.get_value("Item", parent, "custom_overseas_business_entity")
		check(not owner or owner == company, WRONG_FACTORY)
	precision = min(
		frappe.get_precision(dt, field)
		for dt, field in (
			("BOM Item", "stock_qty"),
			("Subcontracting Order Supplied Item", "required_qty"),
			("Stock Entry Detail", "qty"),
			("Subcontracting Receipt Supplied Item", "consumed_qty"),
		)
	)
	return stage_recipe(company, source, article, step, inputs, items, precision)


def _check_record(bom, data):
	check(
		bom.company == data["stage"]["company"]
		and bom.is_active
		and bom.docstatus == 1
		and bom.currency == frappe.get_cached_value("Company", bom.company, "default_currency")
		and bom.conversion_rate == 1,
		MISMATCH,
	)
	reg.verify_draft(bom, data, active=True)


def preview(data):
	name = frappe.db.get_value(reg.REGISTER, data["key"], "erp_bom")
	if name:
		bom = frappe.get_doc("BOM", name)
		bom.check_permission("read")
		_check_record(bom, data)
		if not frappe.db.get_value("Item", data["parent"], "is_sub_contracted_item"):
			name = None
	can_enable = (
		not data["issues"] and _can_write() and reg.product_source_visible(company=data["stage"]["company"])
	)
	return dict(
		data,
		bom=name,
		can_enable=can_enable,
		sku=data["stage"]["sku"],
		currency=frappe.get_cached_value("Company", data["stage"]["company"], "default_currency"),
	)


def enable(source, data):
	stage = data["stage"]
	company, article = stage["company"], stage["article"]
	check(reg.product_source_visible(company=company), WRONG_FACTORY)
	if data["issues"]:
		frappe.throw(_(UNAVAILABLE))
	# Serialize both the item flag and the idempotency check for this output.
	item = frappe.get_doc("Item", data["parent"], for_update=True)
	item.check_permission("write")
	previous = item.default_bom
	record, doc = reg.registration(data["key"], lock=True)
	if not record:
		name = reg.insert_draft(source, article, data, {}, company=company)
		doc = frappe.get_doc("BOM", name)
		token = reg.register_action.set(data["key"])
		try:
			doc.is_active = 1
			doc.submit()
		finally:
			reg.register_action.reset(token)
	_check_record(doc.reload(), data)
	check(item.reload().default_bom == previous, MISMATCH)
	if not item.is_sub_contracted_item:
		item.is_sub_contracted_item = 1
		item.save()
	return dict(doctype="BOM", name=doc.name, company=company, output=item.name)


def registered(name):
	if not name:
		return None
	row = frappe.db.get_value(reg.REGISTER, {"erp_bom": name}, ["name", "approved_recipe"], as_dict=True)
	if row and row.name.startswith("stage-"):
		return json.loads(row.approved_recipe)


def purchase_stage(name):
	data = registered(name)
	if data and frappe.has_permission("BOM", "read", doc=name):
		return dict(bom=name, **{k: data["stage"][k] for k in ("article", "source", "step")})
	return {}


def for_purchase(company, sku, selected):
	if selected and (item := registered(selected)) and item["parent"] == sku:
		return selected
	# Existing native orders with a normal default keep that choice. Never guess between routes.
	if not sku or frappe.db.get_value("Item", sku, "default_bom"):
		return None
	names = frappe.get_list("BOM", filters=stage_filters(company, sku), pluck="name", limit_page_length=0)
	if not names:
		return None
	rows = frappe.get_all(
		reg.REGISTER,
		filters={"erp_bom": ["in", names], "name": ["like", "stage-%"]},
		fields=["erp_bom", "article", "route_code", "approved_recipe"],
		order_by="creation desc",
	)
	if not rows:
		return None
	check(
		len({(r.article, r.route_code, json.loads(r.approved_recipe)["stage"]["step"]) for r in rows}) == 1,
		SELECT,
	)
	return rows[0].erp_bom


def validate_current(name, data, company, sku):
	from .procurement_subcontract import FACTORIES

	stage = data["stage"]
	check(stage["company"] == company and data["parent"] == sku, MISMATCH)
	bom = frappe.get_doc("BOM", name)
	bom.check_permission("read")
	_check_record(bom, data)
	# Only read the registered snapshot internally. Never export it to a purchasing user.
	row = frappe.db.get_value(reg.REGISTER, data["key"], ["product", "source_bom"], as_dict=True)
	check(FACTORIES.get(row.product) == company, WRONG_FACTORY)
	payloads = frappe.get_all(
		reg.SOURCE,
		filters={
			"company": reg.COMPANY,
			"product": row.product,
			"source_bom": row.source_bom,
			"current_source": 1,
		},
		pluck="payload",
	)
	source = next(
		(
			s
			for payload in payloads
			for s in json.loads(payload)
			if s["id"] == stage["source"] and (company == reg.COMPANY or s.get("shared") is True)
		),
		None,
	)
	check(source and stage["article"] in source["articles"], STALE)
	current = calculate(company, source, stage["article"], stage["step"])
	check(not current["issues"] and current["key"] == data["key"], STALE)


def doses(data, qty):
	"""Scale the approved bill once, at the native stock precision, not per piece."""
	from .maquila_catalog import require

	size = Decimal(str(qty))
	require(
		size.is_finite() and size > 0 and size == size.to_integral_value(),
		"委外数量请填写正整数。",
		"Indica una cantidad entera positiva.",
	)
	precision = frappe.get_precision("Subcontracting Order Supplied Item", "required_qty")
	for code, base in data["quantities"].items():
		exact = Decimal(base) * size / Decimal(data["output"])
		posted = flt(float(exact), precision)
		require(
			posted > 0,
			f"{code} 的用量不足最小库存精度，请合并批次。",
			f"La cantidad de {code} se redondea a cero. Agrupa más piezas.",
		)
		yield code, float(exact), posted


def validate_batch(doc, item, line):
	from .procurement_subcontract_control import material_qty

	data = registered(item.bom)
	if not data:
		check(not registered(line.bom), MISMATCH)
		return
	stage = data["stage"]
	check(
		(not line.bom or line.bom == item.bom)
		and all(stage[key] == doc.get("custom_maquila_" + key) for key in ("article", "step", "source")),
		MISMATCH,
	)
	validate_current(item.bom, data, doc.company, item.item_code)
	actual = material_qty(doc.supplied_items, "required_qty")
	expect = {code: posted for code, _, posted in doses(data, item.qty)}
	check(
		actual.keys() == expect.keys() and all(abs(actual[k] - q) < 1e-8 for k, q in expect.items()), MISMATCH
	)
