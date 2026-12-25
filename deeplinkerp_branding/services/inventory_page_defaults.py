"""Explicit BU to physical warehouse assignments for the four stock pages."""

from . import inventory_detail_service as inventory
from .mexico_factory import SUFFIX, branch_for


def _branch(name, company):
	if company in SUFFIX:
		key = branch_for(name, company)
		return "material" if key == "iml" else key
	return ""


def warehouse_options(companies):
	"""Directory editor: business warehouses, never their individual storage bins."""
	if not companies:
		return {}
	rows = inventory.frappe.get_list(
		"Warehouse",
		filters={"disabled": 0, "company": ["in", list(companies)]},
		fields=["name", "company", "parent_warehouse", "is_group", "warehouse_name"],
		order_by="company, name",
		limit_page_length=0,
	)
	roots = {r["name"] for r in rows if not r["parent_warehouse"] and r["is_group"]}
	options = {}
	for row in rows:
		name, company = row["name"], row["company"]
		fixed = _branch(name, company)
		if company in SUFFIX:
			if not fixed or not row["is_group"]:
				continue
		elif row["parent_warehouse"] not in roots or row["warehouse_name"] in (
			"Stores",
			"Work In Progress",
			"Finished Goods",
			"Goods In Transit",
			"仓库",
			"进行中",
			"成品",
			"在途物料",
		):
			continue
		options[name] = dict(company=company, category=fixed)
	return options


def _visible_warehouses(names, companies):
	# A worker can have access to a leaf without a Link permission on its parent.
	if not names or not companies:
		return {}
	frappe = inventory.frappe
	rows = frappe.get_all(
		"Warehouse",
		filters={"name": ["in", sorted(names)], "disabled": 0, "company": ["in", sorted(companies)]},
		fields=["name", "company", "lft", "rgt", "is_group"],
	)
	visible = {}
	for row in rows:
		leaf = {"company": row["company"], "is_group": 0, "disabled": 0}
		if row["is_group"]:
			# Standard (non-factory) queries also require direct read access to the group.
			if not inventory._quick_lookup_enabled(
				row["company"], {"quick_lookup": 1}
			) and not frappe.get_list(
				"Warehouse", filters={"name": row["name"]}, pluck="name", limit_page_length=1
			):
				continue
			leaf.update(lft=[">", row["lft"]], rgt=["<", row["rgt"]])
		else:
			leaf.update(name=row["name"])
		if frappe.get_list("Warehouse", filters=leaf, pluck="name", limit_page_length=1):
			visible[row["name"]] = row["company"]
	return visible


def _unit_options(category, allowed):
	from .bu_directory import UNITS, _registry, unit_labels

	reg = _registry()
	links = reg.get("stock_warehouses", {})
	names = {name for pairs in links.values() for name, kind in pairs.items() if kind == category}
	visible = _visible_warehouses(names, allowed)
	labels = unit_labels(reg, [unit for unit in UNITS if unit in links])
	options = {}
	for code, label in labels.items():
		warehouses = {
			name: visible[name] for name, kind in links[code].items() if kind == category and name in visible
		}
		if warehouses:
			options[code] = dict(label=label, warehouses=warehouses)
	return options


def validate_warehouse(category, company, filters):
	"""A BU narrows the stock query; the existing company/leaf ACLs still apply."""
	from .bu_directory import UNITS, _registry

	unit = inventory._text(filters.get("business_unit"))
	name = inventory._text(filters.get("warehouse"))
	if (
		unit not in UNITS
		or not name
		or inventory._truthy(filters.get("all_companies"))
		or _registry().get("stock_warehouses", {}).get(unit, {}).get(name) != category
		or name not in _visible_warehouses({name}, {company})
	):
		frappe = inventory.frappe
		frappe.throw(inventory._("没有权限查看所选仓库。"), frappe.PermissionError)


@inventory._whitelist
def get_defaults(category: str, company: str = "", include_page: int = 0) -> dict:
	inventory.get_category_definition(category)
	inventory._require_categorized_inventory_read_permission()
	requested = inventory._text(company)
	if requested:
		inventory._require_company_permission(requested)
	allowed = set(inventory.frappe.get_list("Company", pluck="name", limit_page_length=0))
	units = _unit_options(category, allowed)
	preferred = requested or _default_company(allowed)
	# A company preference may choose between approved pairs, never add one.
	pairs = [(code, name, co) for code, row in units.items() for name, co in row["warehouses"].items()]
	match = [p for p in pairs if p[2] == preferred]
	if not match and len(units) == 1 and not requested:
		match = pairs
	unit, warehouse, company = (
		min(match, key=lambda p: (p[0], "IML" in p[1], p[1])) if match else ("", "", "")
	)
	if company:
		inventory._require_company_permission(company)
	frequent = (
		category == "material"
		and company in getattr(inventory, "FREQUENT_MATERIALS", {})
		and branch_for(warehouse, company) == "material"
	)
	defaults = dict(
		company=company, warehouse=warehouse, only_frequent=frequent, business_unit=unit, units=units
	)
	if not requested and inventory._truthy(include_page) and warehouse:
		filters = dict(business_unit=unit, company=company, warehouse=warehouse, only_with_stock=0)
		if inventory._quick_lookup_enabled(company, {"quick_lookup": 1}):
			filters.update(quick_lookup=1, bom_usage_scope="company")
		if frequent:
			filters["only_frequent"] = 1
		defaults["initial_page"] = {
			"filters": filters,
			"payload": inventory.get_inventory_detail_page(category, filters=filters),
		}
	return defaults


def _default_company(allowed) -> str:
	frappe = inventory.frappe
	defaults = frappe.defaults
	rules = defaults.get_user_permissions().get("Company", ())
	for scope in ({"Bin", "Warehouse"}, {"", None}):
		marked = {
			p["doc"]
			for p in rules
			if p.get("is_default") and p.get("applicable_for") in scope and p["doc"] in allowed
		}
		if len(marked) == 1:
			return marked.pop()
	# Lowercase company is the personal/site preference. Do not fold in
	# defaults that apply only to another DocType, such as Purchase Order.
	preference = defaults.get_defaults().get("company")
	if isinstance(preference, (tuple, list)):
		preference = preference[0] if len(preference) == 1 else None
	if preference in allowed:
		return preference
	return next(iter(allowed)) if len(allowed) == 1 else ""
