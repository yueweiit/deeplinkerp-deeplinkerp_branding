"""Read-only Mexico BOM projection used by the inventory page."""

from __future__ import annotations

from collections import defaultdict

from . import inventory_detail_service as inventory
from .inventory_mes_client import MesCatalogUnavailable, read_projection
from .inventory_product_catalog import ProductSeries, active_series, routed_item
from .inventory_quick_lookup import COMPANY, warehouse_scope
from .mexico_factory import SUFFIX

LOOKUP_ROLE = "Inventory BOM Lookup"
PRINTING_FIELD = "custom_printing_required"
OUTPUT_CATEGORIES = ("finished_goods", "semi_finished")
COMPONENT_FIELDS = ["item_code", "stock_qty", "stock_uom", "bom_no", "do_not_explode", "parent"]
EQUIVALENT_MEASURES = (
	{"个", "件", "个：pieza", "件：pieza", "pieza"},
	{"张", "片", "张：hoja", "hoja"},
	{"卷", "卷：rollo", "rollo"},
)
GRAMS = {"g", "克", "gramo"}
KILOGRAMS = {"kg", "千克", "公斤", "kilogramo"}


def can_lookup_bom(company: str) -> bool:
	frappe = inventory.frappe
	return (
		company in SUFFIX
		and frappe is not None
		and (frappe.session.user == "Administrator" or LOOKUP_ROLE in frappe.get_roles())
	)


def _require_lookup(company: str) -> None:
	frappe = inventory.frappe
	inventory._require_categorized_inventory_read_permission()
	if not can_lookup_bom(company):
		frappe.throw(inventory._("没有权限查看产品用料库存。"), frappe.PermissionError)
	inventory._require_company_permission(company)


@inventory._whitelist
def get_bom_catalog(company: str, product: str = "", keyword: str = "") -> dict:
	_require_lookup(company)
	catalog = active_series()
	if catalog is not None:
		return _active_bom_catalog(
			[s for s in catalog if not s.company or s.company == company],
			inventory._text(product),
			inventory._text(keyword),
		)
	frappe = inventory.frappe
	roots = {inventory.CATEGORY_DEFINITIONS[key]["root_item_group"]: key for key in OUTPUT_CATEGORIES}
	products = frappe.get_list(
		"Item Group",
		filters={"parent_item_group": ["in", tuple(roots)]},
		fields=["name", "parent_item_group", "lft", "rgt"],
		order_by="name asc",
		limit_page_length=0,
	)
	choices = [{"product": row["name"], "category": roots[row["parent_item_group"]]} for row in products]
	product, keyword = inventory._text(product), inventory._text(keyword)
	selection = next((row for row in choices if row["product"] == product), None)
	if product and selection is None:
		frappe.throw(inventory._("没有权限查看所选产品。"), frappe.PermissionError)
	if not product and not keyword:
		return {"products": choices, "items": []}

	if selection:
		anchor = next(row for row in products if row["name"] == product)
		group_filters = [{"group_lft": anchor["lft"], "group_rgt": anchor["rgt"]}]
	else:
		group_filters = [_category_context(category) for category in OUTPUT_CATEGORIES]

	groups = {group for bounds in group_filters for group in inventory._list_category_item_groups(bounds)}
	if not groups:
		return {"products": choices, "items": []}

	return _search_bom_items(choices, groups, keyword)


def _active_bom_catalog(catalog: list[ProductSeries], product: str, keyword: str) -> dict:
	if not catalog:
		return {"products": [], "items": []}
	groups = {
		group: category
		for category in OUTPUT_CATEGORIES
		for group in inventory._list_category_item_groups(_category_context(category))
	}
	if not groups:
		return {"products": [], "items": []}
	items = inventory.frappe.get_list(
		"Item",
		filters={"disabled": 0, "is_stock_item": 1},
		fields=["name", "item_group"],
		limit_page_length=0,
	)
	choices, allowed = [], set()
	for series in catalog:
		matches = {
			row["name"] for row in items if any(series.matches(c, row["name"]) for c in OUTPUT_CATEGORIES)
		}
		if matches:
			choices.append({"product": series.label, "code": series.code})
			if (product and product in (series.code, series.label)) or (not product and keyword):
				allowed.update(matches)
	return _search_bom_items(choices, set(groups), keyword, sorted(allowed))


def _search_bom_items(
	choices: list[dict], groups: set[str], keyword: str, allowed: list[str] | None = None
) -> dict:
	if not groups or allowed == []:
		return {"products": choices, "items": []}
	frappe = inventory.frappe
	fields = ["name", "item_name", "item_group"]
	for field in ("custom_specifications", "custom_sku"):
		if inventory._readable_inventory_item_field(field):
			fields.append(field)
	terms = {}
	if keyword:
		pattern = "%" + keyword + "%"
		terms = {field: ["like", pattern] for field in ("name", "item_name", "custom_sku") if field in fields}
	base = {"disabled": 0, "is_stock_item": 1}
	if allowed is not None:
		base["name"] = ["in", allowed]
	else:
		base["item_group"] = ["in", sorted(groups)]
	items = frappe.get_list(
		"Item",
		filters=base,
		or_filters=terms,
		fields=fields,
		order_by="item_name asc, name asc",
		limit_page_length=51,
	)
	return {"products": choices, "items": items[:50], "truncated": len(items) > 50}


@inventory._whitelist
def get_inventory_bom_stock(
	company: str,
	item_code: str,
	bom: str = "",
	view: str = "exploded",
	printing: str = "",
) -> dict:
	_require_lookup(company)
	frappe = inventory.frappe
	if view not in ("direct", "exploded"):
		raise ValueError(inventory._("不支持的物料清单视图。"))
	if printing not in ("", "Yes", "No"):
		raise ValueError(inventory._("请选择是否打印。"))
	item_code, bom = inventory._text(item_code), inventory._text(bom)
	item = _require_output_item(item_code, company)
	item_code = item["name"]
	try:
		mes = _read_mes_catalog(item_code)
	except MesCatalogUnavailable:
		mes = {}
		mes_available = False
	else:
		mes_available = True
	if mes.get("versions") or mes.get("needs_review"):
		result = _mes_inventory(item, mes["versions"], bom, printing, company=company)
		if mes["needs_review"]:
			result["issues"].append("mes_recipe_review")
		return result

	# This role grants a restricted projection, not access to the BOM form or costing fields.
	fields = ["name", "is_default", "quantity", "uom", "routing", "track_semi_finished_goods"]
	if frappe.get_meta("BOM").has_field(PRINTING_FIELD):
		fields.append(PRINTING_FIELD)
	all_versions = frappe.get_all(
		"BOM",
		filters={
			"company": company,
			"item": item_code,
			"docstatus": 1,
			"is_active": 1,
		},
		fields=fields,
		order_by="is_default desc, name asc",
		limit_page_length=0,
	)
	versions = [row for row in all_versions if not printing or row.get(PRINTING_FIELD) == printing]
	chosen = (
		_select_version(versions, bom, prefer_default=not printing) if mes_available or versions else None
	)
	result = {
		"item": item,
		"versions": [row["name"] for row in versions],
		"rows": [],
		"version_details": [
			{"name": row["name"], "route": row["routing"], "printing": row.get(PRINTING_FIELD) or ""}
			for row in versions
		],
		"has_mexico_bom": bool(all_versions),
		"bom": chosen["name"] if chosen else "",
		"view": view,
		"source": "erp",
		"issues": [],
	}
	if not chosen:
		if not mes_available and not all_versions:
			result["issues"].append("mes_unavailable")
		return result

	output_qty = float(chosen["quantity"] or 0)
	if output_qty <= 0:
		result["issues"].append("invalid_output_quantity")
		return result
	direct = _read_bom_components([chosen["name"]])
	components = direct
	if view == "exploded":
		if chosen["track_semi_finished_goods"] or not _valid_child_boms(chosen, direct, company):
			result["issues"].append("sub_bom_review")
			result["view"] = "direct"
		elif any(row["bom_no"] and not row["do_not_explode"] for row in direct):
			components = frappe.get_all(
				"BOM Explosion Item",
				filters={
					"parent": chosen["name"],
					"parenttype": "BOM",
					"parentfield": "exploded_items",
				},
				fields=["item_code", "stock_qty", "stock_uom"],
				order_by="idx asc",
				limit_page_length=0,
			)
			if not components:
				result["issues"].append("sub_bom_review")
				result["view"] = "direct"
				components = direct

	result["rows"] = _with_inventory(components, output_qty, company=company)
	return result


def _read_mes_catalog(item_code: str) -> dict:
	data = read_projection("inventory-boms", {"article_code": item_code})
	if data is None:
		return {}
	if (
		not isinstance(data, dict)
		or not isinstance(data.get("versions"), list)
		or not isinstance(data.get("needs_review"), bool)
	):
		raise MesCatalogUnavailable
	return data


def _mes_inventory(
	item: dict, all_versions: list[dict], requested: str, printing: str, company: str = COMPANY
) -> dict:
	versions = [
		{
			"name": row["id"],
			"reference": row["bom"],
			"route": row["route"],
			"is_default": 0,
			"printing": {True: "Yes", False: "No", None: ""}[row["printing"]],
			"recipe": row,
		}
		for row in all_versions
	]
	versions = [row for row in versions if not printing or row["printing"] == printing]
	chosen = _select_version(versions, requested)
	result = {
		"item": item,
		"versions": [row["name"] for row in versions],
		"rows": [],
		"version_details": [
			{key: row[key] for key in ("name", "reference", "route", "printing")} for row in versions
		],
		"has_mexico_bom": True,
		"bom": chosen["name"] if chosen else "",
		"source": "mes",
		"view": "direct",
		"issues": [],
	}
	if not chosen:
		return result
	recipe = chosen["recipe"]
	output_qty = float(recipe["output_qty"] or 0)
	if output_qty <= 0:
		result["issues"].append("invalid_output_quantity")
		return result
	components = [
		{
			"item_code": row["code"],
			"stock_qty": row["quantity"],
			"stock_uom": row["unit"],
			"source_name": row["name"],
			"unit_es": row["unit_es"],
		}
		for row in recipe["components"]
	]
	result["rows"] = _with_inventory(components, output_qty, from_mes=True, company=company)
	return result


def _require_output_item(item_code: str, company: str = COMPANY) -> dict:
	frappe = inventory.frappe
	items = frappe.get_list(
		"Item",
		filters={"name": item_code, "disabled": 0, "is_stock_item": 1},
		fields=["name", "item_name", "item_group", "stock_uom"],
		limit_page_length=1,
	)
	if items:
		owner, stage = routed_item(active_series() or [], item_code)
		if owner and owner != company:
			frappe.throw(inventory._("没有权限查看所选产品。"), frappe.PermissionError)
		if stage in OUTPUT_CATEGORIES:
			return items[0]
		group = items[0]["item_group"]
		for category in OUTPUT_CATEGORIES:
			if group in inventory._list_category_item_groups(_category_context(category)):
				return items[0]
	frappe.throw(inventory._("没有权限查看所选产品。"), frappe.PermissionError)


def _category_context(category: str) -> dict:
	definition = inventory.get_category_definition(category)
	# These boundaries only restrict a permission-filtered query. They are never exposed.
	bounds = inventory.frappe.db.get_value("Item Group", definition["root_item_group"], ["lft", "rgt"])
	return {"group_lft": bounds[0], "group_rgt": bounds[1]} if bounds else {"group_lft": 1, "group_rgt": 0}


def _select_version(versions: list[dict], requested: str, *, prefer_default: bool = True) -> dict | None:
	if requested:
		version = next((row for row in versions if row["name"] == requested), None)
		if version is None:
			inventory.frappe.throw(
				inventory._("没有权限查看所选物料清单。"), inventory.frappe.PermissionError
			)
		return version
	defaults = [row for row in versions if row["is_default"]]
	if prefer_default and len(defaults) == 1:
		return defaults[0]
	return versions[0] if len(versions) == 1 else None


def _read_bom_components(parents: list[str]) -> list[dict]:
	return inventory.frappe.get_all(
		"BOM Item",
		filters={
			"parent": ["in", parents],
			"parenttype": "BOM",
			"parentfield": "items",
		},
		fields=COMPONENT_FIELDS,
		order_by="idx asc",
		limit_page_length=0,
	)


def _valid_child_boms(root: dict, direct: list[dict], company: str = COMPANY) -> bool:
	frappe = inventory.frappe
	seen = {root["name"]: {}}
	nodes = {root["name"]: direct}
	rows = direct
	while rows:
		expected = defaultdict(set)
		for row in rows:
			if row["bom_no"] and not row["do_not_explode"]:
				expected[row["bom_no"]].add(row["item_code"])
		new = sorted(set(expected) - set(seen))
		if not new:
			break
		child_boms = frappe.get_all(
			"BOM",
			filters={
				"name": ["in", new],
				"company": company,
				"is_active": 1,
				"docstatus": 1,
			},
			fields=["name", "item", "quantity"],
			limit_page_length=0,
		)
		found = {row["name"]: row for row in child_boms}
		if any(
			name not in found or expected[name] != {found[name]["item"]} or not (found[name]["quantity"] > 0)
			for name in new
		):
			return False
		seen.update(found)
		rows = _read_bom_components(new)
		if {row["parent"] for row in rows} != set(new):
			return False
		exploded = frappe.get_all(
			"BOM Explosion Item",
			filters={
				"parent": ["in", new],
				"parenttype": "BOM",
				"parentfield": "exploded_items",
			},
			pluck="parent",
			distinct=True,
			limit_page_length=0,
		)
		if set(exploded) != set(new):
			return False
		for row in rows:
			nodes.setdefault(row["parent"], []).append(row)

	def validate_tree(name, ancestors):
		if name in ancestors:
			return False
		return all(
			not row["bom_no"]
			or row["do_not_explode"]
			or (
				seen.get(row["bom_no"], {}).get("item") == row["item_code"]
				and validate_tree(row["bom_no"], ancestors | {name})
			)
			for row in nodes.get(name, [])
		)

	return validate_tree(root["name"], set())


def _with_inventory(
	components: list[dict], output_qty: float, *, from_mes: bool = False, company: str = COMPANY
) -> list[dict]:
	frappe = inventory.frappe
	usage = defaultdict(float)
	source_lines = {}
	for row in components:
		key = (row["item_code"], row["stock_uom"])
		usage[key] += float(row["stock_qty"] or 0) / output_qty
		source_lines[key] = row
	if not usage:
		return []
	codes = {key[0] for key in usage}
	items = frappe.get_list(
		"Item",
		filters={"name": ["in", sorted(codes)]},
		fields=["name", "item_name", "stock_uom", "item_group", "is_stock_item", "disabled"],
		limit_page_length=0,
	)
	by_code = {row["name"]: row for row in items}
	missing = codes - set(by_code) if from_mes else set()
	if missing:
		# Do not expose details of ERP items hidden by a User Permission.
		missing -= set(
			frappe.get_all(
				"Item", filters={"name": ["in", sorted(missing)]}, pluck="name", limit_page_length=0
			)
		)
	group_category = {
		group: category
		for category in ("semi_finished", "finished_goods", "mold")
		for group in inventory._list_category_item_groups(_category_context(category))
	}
	catalog = active_series() or []
	codes_by_category = defaultdict(list)
	for item in items:
		if item["is_stock_item"] and not item["disabled"]:
			_, stage = routed_item(catalog, item["name"])
			codes_by_category[stage or group_category.get(item["item_group"], "material")].append(
				item["name"]
			)
	stocks = {}
	for category, codes in codes_by_category.items():
		stocks.update(_stock_by_item(category, codes, company))

	output = []
	for (code, uom), per_unit in usage.items():
		item = by_code.get(code)
		if not item and code not in missing:
			continue
		item = item or {}
		source = source_lines[(code, uom)]
		stock_uom = item.get("stock_uom", "")
		usage_uom = uom or ("—" if from_mes else stock_uom)
		if from_mes and frappe.local.lang == "es":
			usage_uom = source["unit_es"] or usage_uom
		stock = stocks.get(code, {})
		output.append(
			{
				"item_code": code,
				"item_name": item.get("item_name") or source.get("source_name", ""),
				"usage_uom": usage_uom,
				"usage_per_unit": per_unit,
				"stock_uom": stock_uom,
				"is_stock_item": bool(item.get("is_stock_item")),
				"item_missing": code in missing,
				"unit_review": _needs_unit_review(uom, stock_uom),
				"actual_qty": stock.get("actual_qty"),
				"pending_qty": stock.get("pending_qty", 0),
				"locations": stock.get("locations", []),
			}
		)
	return output


def _needs_unit_review(used: str, stocked: str) -> bool:
	if not stocked or used == stocked:
		return False
	units = {used.casefold() if used else "", stocked.casefold()}
	# Usage and stock keep separate units. Known metric scales need no data correction.
	return not any(units <= measure for measure in (*EQUIVALENT_MEASURES, GRAMS | KILOGRAMS))


def _stock_by_item(category: str, codes: list[str], company: str = COMPANY) -> dict:
	frappe = inventory.frappe
	scope = warehouse_scope(category, company=company)
	can_locate = any(not slot.get("location_pending") for slot in scope.locations.values())
	result = {
		code: {"actual_qty": 0.0 if can_locate else None, "pending_qty": 0.0, "locations": []}
		for code in codes
	}
	if not scope.names:
		return result
	bins = frappe.get_list(
		"Bin",
		filters={
			"item_code": ["in", codes],
			"warehouse": ["in", scope.names],
			"actual_qty": ["!=", 0],
		},
		fields=["item_code", "warehouse", "actual_qty"],
		order_by="warehouse asc",
		limit_page_length=0,
	)
	for row in bins:
		slot = scope.locations.get(row["warehouse"])
		quantity = float(row["actual_qty"])
		item = result[row["item_code"]]
		item["actual_qty"] = (item["actual_qty"] or 0) + quantity
		if not slot or slot.get("location_pending"):
			item["locations"].append(
				{
					"warehouse": slot["display_warehouse"] if slot else row["warehouse"],
					"location": "",
					"actual_qty": quantity,
				}
			)
			continue
		item["locations"].append(
			{
				"warehouse": slot["display_warehouse"],
				"location": slot["warehouse_location"],
				"actual_qty": quantity,
			}
		)
	return result
