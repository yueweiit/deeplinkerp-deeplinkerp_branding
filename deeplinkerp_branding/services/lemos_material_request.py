"""Assign Mexican factory issue requests from their production order and MES articles."""

import json

import frappe
from frappe import _
from frappe.utils import flt

from .lemos_orders import company_account
from .mexico_factory import SUFFIX, branch_for, stock_catalog
from .mexico_stock_migration import ensure_warehouse, holding_warehouse, posting_parent, warehouse_index

_CUTOVER = object()
ISSUE_TYPES = ("Material Issue", "Injection Molding Issuance")
ROW_WAREHOUSES = ("warehouse", "from_warehouse", "custom_verified_pick_warehouse")


def request_owner(doc):
	if doc.company not in SUFFIX or doc.material_request_type not in ISSUE_TYPES:
		return None
	catalog = stock_catalog()
	if not catalog:
		frappe.throw(_("No se pudo consultar el catálogo de productos MES."))
	articles = {r.article_code for r in doc.get("custom_item_details", []) if r.article_code}
	article_owners = {catalog.assign(code).company for code in articles} - {""}
	order_owners = set()
	if doc.get("custom_odt"):
		rows = frappe.db.sql(
			"""SELECT DISTINCT i.item_code, so.company, so.custom_factory_parent
			FROM `tabSales Order` so JOIN `tabSales Order Item` i ON i.parent=so.name
			WHERE so.custom_odt=%s AND so.docstatus=1 AND so.company IN %s""",
			(doc.custom_odt, tuple(SUFFIX)),
			as_dict=True,
		)
		factories = {r.company for r in rows if r.custom_factory_parent}
		order_owners = factories or {catalog.assign(r.item_code).company for r in rows} - {""}
	if len(article_owners) > 1 or (order_owners and article_owners - order_owners):
		frappe.throw(_("La ODT y los artículos corresponden a distintas fábricas."))
	owners = article_owners or order_owners
	if len(owners) > 1:
		frappe.throw(_("Seleccione los artículos de una sola fábrica para esta ODT."))
	return next(iter(owners), None)


def legacy_identity_request(doc):
	"""Validate retries against the original MES warehouse fields after a documented reassignment."""
	locations = doc.get("custom_factory_original_locations")
	if not locations:
		return doc
	source = json.loads(locations)
	request = frappe.get_doc(doc.as_dict())
	request.company = source["company"]
	request.set_from_warehouse = source["set_from_warehouse"]
	for row in request.items:
		row.warehouse = source["rows"][row.name]
	return request


def before_detach_mes_details(doc):
	# Native MES temporarily detaches the article table while inserting the request.
	if doc.company in SUFFIX and doc.material_request_type in ISSUE_TYPES:
		doc.flags.production_owner = (_CUTOVER, request_owner(doc))


def target_warehouse(name, owner, locations, stage="material", verified=False):
	from custom_filters.warehouse_query import warehouse_location_code

	if not name:
		return name
	old = frappe.db.get_value(
		"Warehouse",
		name,
		["company", "parent_warehouse", "warehouse_name", "disabled", "is_group"],
		as_dict=True,
	)
	if not old or old.company not in SUFFIX or old.is_group:
		frappe.throw(_("Verifique el almacén de la solicitud: {0}").format(name))
	branch = branch_for(old.parent_warehouse, old.company)
	if branch and old.company == owner and not old.disabled:
		return name
	slot = warehouse_location_code(old.warehouse_name) if branch else ""
	if slot and (mapped := locations.get((owner, branch, slot))):
		return mapped
	if verified:
		return None
	branch = branch or stage
	target = holding_warehouse(owner, branch)
	ensure_warehouse(target, owner, posting_parent(branch, owner), False)
	return target


def assign_request(doc, owner):
	source = doc.company
	locations = warehouse_index()
	for field in ("set_from_warehouse", "set_warehouse"):
		doc.set(field, target_warehouse(doc.get(field), owner, locations))
	catalog = stock_catalog()
	masters = {
		r.name: r
		for r in frappe.get_all(
			"Item",
			filters={"name": ["in", [r.item_code for r in doc.items]]},
			fields=["name", "item_group", "custom_mes_bom_product", "item_name"],
			limit_page_length=0,
		)
	}
	for row in doc.items:
		item = masters[row.item_code]
		identity = catalog.assign(item.name, item.item_group, item.custom_mes_bom_product, item.item_name)
		if identity.company and identity.company != owner:
			frappe.throw(
				_("El propietario del material {0} difiere del pedido de producción.").format(row.item_code)
			)
		for field in ROW_WAREHOUSES:
			if row.get(field):
				row.set(
					field,
					target_warehouse(
						row.get(field),
						owner,
						locations,
						identity.category or "material",
						verified=field == "custom_verified_pick_warehouse",
					),
				)
		if source != owner and row.get("expense_account"):
			row.expense_account = company_account(row.expense_account, owner)
		if source != owner and row.get("cost_center"):
			center = frappe.db.get_value("Cost Center", row.cost_center, "cost_center_name")
			match = frappe.db.get_value(
				"Cost Center", {"company": owner, "cost_center_name": center, "is_group": 0}
			)
			if not match and row.cost_center == frappe.get_cached_value("Company", source, "cost_center"):
				match = frappe.get_cached_value("Company", owner, "cost_center")
			if not match:
				frappe.throw(_("Falta el centro de costos equivalente a {0}.").format(row.cost_center))
			row.cost_center = match
	if source != owner:
		doc.custom_factory_request_origin = doc.get("custom_factory_request_origin") or source
		doc.company = owner


def check_request(doc, method=None):
	old = doc.get_doc_before_save()
	internal = doc.flags.get("factory_cutover") is _CUTOVER
	if not internal:
		for field in ("custom_factory_request_origin", "custom_factory_original_locations"):
			if (doc.get(field) or "") != ((old.get(field) if old else None) or ""):
				raise frappe.PermissionError
	if doc.company not in SUFFIX or doc.material_request_type not in ISSUE_TYPES or internal:
		return
	# Posted issues retain their historical factory. Changes to verified picking
	# still have to select a warehouse owned by the factory that issued the request.
	if old and old.docstatus == 1:
		if doc.company != old.company:
			raise frappe.PermissionError
		for row in doc.items:
			for field in ROW_WAREHOUSES:
				if (
					row.get(field)
					and frappe.get_cached_value("Warehouse", row.get(field), "company") != doc.company
				):
					frappe.throw(_("El almacén debe pertenecer a la empresa de la solicitud."))
		return
	prepared = doc.flags.get("production_owner")
	owner = prepared[1] if isinstance(prepared, tuple) and prepared[0] is _CUTOVER else request_owner(doc)
	if owner:
		if not frappe.has_permission("Company", "read", doc=owner):
			raise frappe.PermissionError
		assign_request(doc, owner)
		doc.flags.factory_cutover = _CUTOVER
		doc.check_permission("create" if doc.is_new() else "write")


def migrate_unissued(name):
	from erpnext.stock.stock_balance import get_indented_qty, update_bin_qty

	doc = frappe.get_doc("Material Request", name, for_update=True)
	if (
		doc.company not in SUFFIX
		or doc.docstatus != 1
		or doc.status != "Pending"
		or doc.get("custom_factory_request_origin")
	):
		return "retained"
	if doc.material_request_type not in ISSUE_TYPES:
		return "other_type"
	owner = request_owner(doc)
	if not owner:
		return "no_production_owner"
	if any(row.ordered_qty or row.get("received_qty") for row in doc.items) or doc.work_order:
		return "already_used"
	row_ids = [row.name for row in doc.items]
	for dt in ("Stock Entry Detail", "Pick List Item", "Purchase Order Item"):
		for field, value in (("material_request", name), ("material_request_item", ["in", row_ids])):
			if frappe.db.exists(dt, {field: value, "docstatus": ["!=", 2]}):
				return "linked"
	previous = doc.company
	stock = [(r.name, r.item_code, r.stock_qty) for r in doc.items]

	def warehouses():
		return (
			doc.set_warehouse,
			doc.set_from_warehouse,
			tuple(tuple(row.get(field) for field in ROW_WAREHOUSES) for row in doc.items),
		)

	old_wh = warehouses()
	bins = {(r.item_code, r.warehouse) for r in doc.items if r.warehouse}
	raw_identity = None
	if (
		doc.custom_material_request_no
		and not doc.custom_mes_request_hash
		and not doc.get("custom_factory_original_locations")
	):
		raw_identity = {
			"company": previous,
			"set_from_warehouse": doc.set_from_warehouse,
			"rows": {row.name: row.warehouse for row in doc.items},
		}
	assign_request(doc, owner)
	if previous == owner and old_wh == warehouses():
		return "retained"
	if raw_identity:
		doc.custom_factory_original_locations = json.dumps(raw_identity, ensure_ascii=False, sort_keys=True)
	doc.flags.factory_cutover = _CUTOVER
	doc.flags.ignore_validate_update_after_submit = True
	doc.save()
	doc.reload()
	if (
		doc.company != owner
		or doc.docstatus != 1
		or stock != [(r.name, r.item_code, r.stock_qty) for r in doc.items]
	):
		raise ValueError(f"Material Request identity or demand changed: {name}")
	bins.update((r.item_code, r.warehouse) for r in doc.items if r.warehouse)
	for code, warehouse in sorted(bins):
		expected = get_indented_qty(code, warehouse)
		update_bin_qty(code, warehouse, {"indented_qty": expected})
		if flt(
			frappe.db.get_value("Bin", {"item_code": code, "warehouse": warehouse}, "indented_qty")
		) != flt(expected):
			raise ValueError(f"Requested quantity mismatch: {code} / {warehouse}")
	return "reassigned"
