"""Permission-scoped product and warehouse navigation for the Mexico inventory pages."""

from __future__ import annotations

from dataclasses import dataclass

from . import inventory_detail_service as inventory
from .mexico_factory import BRANCHES, OLD_LABELS, SUFFIX, YUEWEI

COMPANY = YUEWEI
COMPANY_SUFFIX = " - YWFM"
WAREHOUSE_RENAMES = {old: BRANCHES[key] for key, old in OLD_LABELS.items()}
WAREHOUSE_ROOTS = {
	"semi_finished": ("semi_finished",),
	"finished_goods": ("finished_goods",),
	"mold": ("mold",),
	"material": ("material", "iml"),
}
LEGACY_BALANCE_WAREHOUSES = {"semi_finished": "半成品 - YWFM", "finished_goods": "成品 - YWFM"}


def legacy_issue_warehouses(company: str) -> frozenset[str]:
	"""Historical Mexico balance accounts with no physical picking location."""
	if company != COMPANY:
		return frozenset()
	return frozenset((*LEGACY_BALANCE_WAREHOUSES.values(), "IML 仓库" + COMPANY_SUFFIX))


@dataclass(frozen=True)
class WarehouseScope:
	names: tuple[str, ...]
	pending: tuple[str, ...]
	locations: dict[str, dict[str, str]]
	choices: tuple[str, ...]
	targets: tuple[str, ...] | None = None
	warehouse_choices: tuple[str, ...] = ()

	@property
	def storage_locations(self) -> tuple[str, ...]:
		return tuple(
			name
			for name, display in self.locations.items()
			if not display.get("location_pending") and (self.targets is None or name in self.targets)
		)


def warehouse_scope(category: str, selected: str = "", company: str = COMPANY) -> WarehouseScope:
	frappe = inventory.frappe
	root_names = WAREHOUSE_ROOTS[category]
	if company not in SUFFIX:
		frappe.throw(inventory._("没有权限查看所选仓库。"), frappe.PermissionError)
	root_ids = {label + SUFFIX[company] for key in BRANCHES for label in (BRANCHES[key], OLD_LABELS[key])}
	fields = ["name", "warehouse_name", "parent_warehouse", "is_group", "lft", "rgt"]
	active = {"company": company, "disabled": 0}
	# A permitted leaf can be visible even when the root is not a selectable link.
	roots = frappe.get_all(
		"Warehouse",
		filters={**active, "is_group": 1, "name": ["in", sorted(root_ids)]},
		fields=fields,
		limit_page_length=0,
	)
	warehouses = frappe.get_list(
		"Warehouse", filters=active, fields=fields, order_by="name asc", limit_page_length=0
	)
	by_name = {row["name"]: row for row in warehouses}
	branches = {}
	for row in warehouses:
		for root in roots:
			if _inside(row, root):
				branches[row["name"]] = root
				break
	business_warehouses = {root["name"]: root for root in branches.values()}
	selected_node = by_name[selected] if selected in branches else business_warehouses.get(selected)
	if selected and not selected_node:
		frappe.throw(inventory._("没有权限查看所选仓库。"), frappe.PermissionError)

	leaves = [
		row
		for row in warehouses
		if row["name"] in branches
		and not row["is_group"]
		and (not selected_node or _inside(row, selected_node))
	]
	locations = {row["name"]: _location_display(row, branches[row["name"]], by_name) for row in leaves}
	targets = tuple(
		name
		for name, root in branches.items()
		if root["name"]
		in {label + SUFFIX[company] for key in root_names for label in (BRANCHES[key], OLD_LABELS[key])}
	)
	pending = [
		row["name"]
		for row in warehouses
		if not selected and not row["is_group"] and row["name"] not in branches
	]
	legacy = LEGACY_BALANCE_WAREHOUSES.get(category) if company == COMPANY else None
	if (
		not selected
		and legacy
		and legacy in by_name
		and legacy not in locations
		and not by_name[legacy]["is_group"]
	):
		if legacy not in pending:
			pending.append(legacy)
	return WarehouseScope(
		names=tuple(locations) + tuple(pending),
		pending=tuple(pending),
		locations=locations,
		choices=tuple(name for name in branches if not by_name[name]["warehouse_name"].startswith("Saldo ")),
		targets=targets,
		warehouse_choices=tuple(business_warehouses),
	)


def _inside(row: dict, root: dict) -> bool:
	return root["lft"] <= row["lft"] <= row["rgt"] <= root["rgt"]


def _location_display(row: dict, root: dict, by_name: dict[str, dict]) -> dict[str, str]:
	if row["warehouse_name"].startswith("Saldo "):
		return {"display_warehouse": root["name"], "warehouse_location": "", "location_pending": True}
	parent = by_name.get(row["parent_warehouse"]) or root
	parent_label = parent["warehouse_name"]
	previous = next((old for old, new in WAREHOUSE_RENAMES.items() if new == parent_label), parent_label)
	for label in dict.fromkeys((parent_label, previous)):
		display = inventory._warehouse_display_fields(
			{
				"warehouse": row["name"],
				"warehouse_name": row["warehouse_name"],
				"parent_warehouse": root["name"],
				"parent_warehouse_name": label,
			}
		)
		if display["warehouse_location"]:
			return display
		suffix = " " + label
		if row["warehouse_name"].endswith(suffix):
			return {
				"display_warehouse": root["name"],
				"warehouse_location": row["warehouse_name"][: -len(suffix)],
			}
	if inventory._is_location_code(row["warehouse_name"]):
		return {"display_warehouse": root["name"], "warehouse_location": row["warehouse_name"]}
	return {
		"display_warehouse": root["name"],
		"warehouse_location": "",
		"location_pending": True,
	}


@inventory._whitelist
def warehouse_query(doctype, txt, searchfield, start, page_len, filters):
	"""Return only selectable warehouses for the scoped inventory link field."""
	inventory._require_categorized_inventory_read_permission()
	parsed = inventory._parse_filters(filters)
	warehouse_only = inventory._truthy(parsed.get("warehouse_only"))
	if warehouse_only and not parsed.get("company"):
		return []
	company = parsed.get("company") or COMPANY
	inventory._require_company_permission(company)
	category = parsed.get("category")
	inventory.get_category_definition(category)
	all_companies = inventory._truthy(parsed.get("all_companies"))
	if warehouse_only and (company not in SUFFIX or all_companies):
		choices = _standard_warehouse_choices(company, all_companies)
	else:
		scope = warehouse_scope(category, company=company)
		choices = scope.warehouse_choices if warehouse_only else scope.choices
		if inventory._truthy(parsed.get("storage_only")):
			from .inventory_location_edit import stock_entry_warehouses

			inventory._require_stock_entry_create_permission()
			choices = stock_entry_warehouses(scope.storage_locations)
	term = inventory._text(txt).casefold()
	matches = sorted(
		(name for name in choices if term in name.casefold()),
		key=lambda name: (name.casefold() != term, name.casefold()),
	)
	offset = inventory._parse_start(start)
	length = max(1, min(100, inventory._parse_start(page_len)))
	return [(name,) for name in matches[offset : offset + length]]


def _standard_warehouse_choices(company: str, all_companies: bool) -> tuple[str, ...]:
	filters = {"company": company, "disabled": 0}
	if all_companies:
		companies, _ = inventory._accessible_inventory_companies_and_warehouses()
		if not companies:
			return ()
		filters["company"] = ["in", companies]
	rows = inventory.frappe.get_list(
		"Warehouse", filters=filters, fields=["name", "is_group"], limit_page_length=0
	)
	locations = inventory._warehouse_location_codes(tuple(row["name"] for row in rows if not row["is_group"]))
	return tuple(row["name"] for row in rows if row["name"] not in locations)


def exact_sku(context: dict, filters: dict) -> str:
	code = inventory._text(filters.get("exact_sku"))
	if code:
		return code
	keyword = inventory._text(filters.get("keyword"))
	if not keyword:
		return ""
	if keyword in context["items"]:
		return keyword
	if context["sku_field"]:
		matches = inventory.frappe.get_list(
			"Item",
			filters={
				"custom_sku": keyword,
				"name": ["in", context["items"]],
			},
			pluck="name",
			limit_page_length=2,
		)
		if len(matches) == 1:
			return matches[0]
	return ""
