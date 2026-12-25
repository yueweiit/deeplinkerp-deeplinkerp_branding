"""Stock selectors use the enabled MES series that are still on sale in CRM."""

from __future__ import annotations

from dataclasses import dataclass

from . import inventory_detail_service as inventory
from .inventory_market_scope import InventoryMarketScope
from .inventory_mes_client import MesCatalogUnavailable, read_projection
from .mexico_factory import YUEWEI

CACHE_KEY = "inventory_active_product_series"
LAST_VERIFIED_KEY = "inventory_active_product_series_last_verified"


@dataclass(frozen=True)
class ProductSeries:
	code: str
	label: str
	stage_prefixes: tuple[str, ...]
	mold_codes: frozenset[str]

	@property
	def company(self):
		from .mexico_factory import product_owner

		return product_owner(self.label.split(" · ")[0])

	def matches(self, category: str, item_code: str) -> bool:
		if category == "mold":
			return item_code in self.mold_codes
		if category == "semi_finished":
			return not item_code.startswith(self.code) and item_code.startswith(self.stage_prefixes)
		return item_code.startswith(self.code)

	def option(self) -> dict[str, str]:
		return {"value": self.code, "label": self.label}


def active_series() -> list[ProductSeries] | None:
	frappe = inventory.frappe
	cache = getattr(frappe, "cache", None)
	rows = cache.get_value(CACHE_KEY) if cache else None
	if rows is None:
		try:
			rows = read_projection("inventory-products")
		except MesCatalogUnavailable:
			previous = cache.get_value(LAST_VERIFIED_KEY) if cache else None
			if cache:
				cache.set_value(CACHE_KEY, previous or [], expires_in_sec=15)
			rows = previous or []
		else:
			if rows is None:
				return None
			if not isinstance(rows, list):
				return []
			if cache:
				cache.set_value(CACHE_KEY, rows, expires_in_sec=300)
				cache.set_value(LAST_VERIFIED_KEY, rows, expires_in_sec=1800)
	return [_product(row) for row in rows]


def _product(row: dict) -> ProductSeries:
	code = row["code"]
	label = " · ".join(dict.fromkeys(name for name in (row["name_es"], row["name_zh"], code) if name))
	# ERP stage codes retain the series letters for stock from earlier processes.
	prefixes = tuple(row["stages"])
	return ProductSeries(code, label, prefixes, frozenset(row["molds"]))


def routed_item(catalog, code):
	if not code.startswith(("N", "M")):
		return "", ""
	matches = [
		(s.company, cat)
		for s in catalog
		for cat in ("finished_goods", "semi_finished", "mold")
		if s.matches(cat, code)
	]
	owners = {owner for owner, _ in matches}
	kinds = {kind for _, kind in matches}
	return (next(iter(owners)) if len(owners) == 1 else "", next(iter(kinds)) if len(kinds) == 1 else "")


def scoped_items(
	category,
	company,
	groups,
	scope,
	factory,
	*,
	group_filter=False,
	product_code="",
	mes_codes=None,
	keyword="",
):
	"""Respect Item permissions; MES defines the stock stage even in a legacy ERP group."""
	catalog = active_series()
	material = category == "material"
	market = None
	if company == YUEWEI and category in ("semi_finished", "finished_goods"):
		market = InventoryMarketScope(catalog or ())
	context = {"product_catalog": catalog}
	series = next((s for s in catalog or [] if s.code == product_code), None) if product_code else None
	if product_code and (not series or series.company not in ("", company)):
		return (), context

	bins = (
		inventory.frappe.get_list(
			"Bin",
			filters={"warehouse": ["in", scope.names]},
			fields=["name", "item_code", "warehouse", "actual_qty"],
			limit_page_length=0,
		)
		if scope.names
		else []
	)
	context["readable_bins"] = tuple(row["name"] for row in bins)
	if not catalog and not factory and not material:
		context["unlocated_items"] = ()
		return inventory._accessible_category_items(groups), context
	stocked = {row["item_code"] for row in bins if row["actual_qty"]}
	local_items = {row["item_code"] for row in bins if row["warehouse"] in scope.locations}
	if material:
		local_items.update(inventory.FREQUENT_MATERIALS.get(company, ()))
		local_items.update(mes_codes or ())
	fields = ["name", "item_group", "item_name"]
	if material and inventory._readable_inventory_item_field("custom_mes_bom_product"):
		fields.append("custom_mes_bom_product")
	groups = set(groups)

	def select(or_filters=None):
		permitted = inventory.frappe.get_list(
			"Item",
			filters={"disabled": 0, "is_stock_item": 1},
			or_filters=or_filters,
			fields=fields,
			limit_page_length=0,
		)
		selected = []
		unlocated = []
		for item in permitted:
			in_group = item["item_group"] in groups
			if factory:
				resolved = factory.assign(
					item["name"],
					item["item_group"],
					item.get("custom_mes_bom_product") or "",
					item.get("item_name") or "",
				)
				owner, stage = resolved.company, resolved.category
			else:
				owner, stage = routed_item(catalog or [], item["name"])
			if market:
				owner, stage = market.stock_assignment(item["name"], item["item_group"], owner, stage)
				if market.hidden_model(item["name"]):
					continue
			if series:
				exact = series.matches(category, item["name"])
				if not exact and not (
					factory
					and stage == "mold"
					and resolved.evidence.startswith("ERP 专用模具组")
					and product_code in resolved.evidence.split(" · ")[-1].split(", ")
				):
					continue
			if group_filter and not in_group:
				continue
			company_item = owner == company or item["name"] in local_items
			if material and not (company_item or item["name"] in stocked):
				continue
			if (stage == category if stage else in_group) and (
				not owner or owner == company or item["name"] in stocked
			):
				selected.append(item["name"])
				if company_item:
					unlocated.append(item["name"])
		return selected, unlocated

	if keyword and not material:
		selected, unlocated = select(_search_candidates(category, catalog, keyword))
		if keyword not in selected:
			# The existing keyword search also matches model, name, colour and SKU.
			selected, unlocated = select()
	else:
		selected, unlocated = select()
	if not material:
		context["unlocated_items"] = tuple(unlocated)
	return tuple(selected), context


def _search_candidates(category, catalog, keyword):
	"""Keep evidence for ownerless dropdown entries even when the row is an exact hit."""
	names = {keyword}
	prefixes = set()
	for product in catalog or ():
		if product.company:
			continue
		if category == "mold":
			names.update(product.mold_codes)
		elif category == "semi_finished":
			prefixes.update(product.stage_prefixes)
		else:
			prefixes.add(product.code)
	conditions = [["name", "in", sorted(names)]]
	for prefix in sorted(prefixes):
		if not prefix or "\\" in prefix:
			return None
		conditions.append(["name", "like", prefix + "%"])
	return conditions
