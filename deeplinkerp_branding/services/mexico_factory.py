"""MES product ownership and the five Mexican factory warehouse branches."""

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

YUEWEI = "YUEWEI MX"
MOLDES = "YW MOLDES"
LEMOS = "LEMOS MX"
SUFFIX = {YUEWEI: " - YWFM", MOLDES: " - MOLD"}
BRANCHES = {
	"material": "Almacén general de materiales 综合物料仓",
	"semi_finished": "Almacén de semielaborados 半成品仓",
	"finished_goods": "Almacén de productos terminados 成品仓",
	"iml": "Almacén IML 仓",
	"mold": "Almacén de moldes 模具仓",
}
OLD_LABELS = {
	"material": "INVENTARIO ALMACÉN GENERAL",
	"iml": "ALMACEN IML",
	"semi_finished": "INVENTARIO SEMITERMINADO",
	"finished_goods": "INVENTARIO TERMINADO",
	"mold": "Almacén de moldes",
}
FAMILIES = {
	"RAINBOW 2.0": YUEWEI,
	"WAVESHELL": YUEWEI,
	"ALTERNA": YUEWEI,
	"TITANIO": MOLDES,
	"FANTASY": MOLDES,
	"SUPER CAPITAN": MOLDES,
	"BLINDAJE": MOLDES,
}
COMPANY_ROOT = {YUEWEI: "墨西哥仓库 - YWFM", MOLDES: "All Warehouses - MOLD"}


@dataclass(frozen=True)
class Assignment:
	company: str = ""
	category: str = ""
	evidence: str = ""


def branch_for(warehouse, company):
	for key, label in BRANCHES.items():
		if warehouse in (label + SUFFIX[company], OLD_LABELS[key] + SUFFIX[company]):
			return key
	return ""


SELLER_FINISHED_GROUPS = {
	"NFL4030 Funda de silicona para AirPods",
	"NSF4030 MICA-9H钢化膜-9H",
	"NST4030 MICA 9D-钢化膜-9D",
}


def seller_finished(code, group):
	return group in SELLER_FINISHED_GROUPS and code.startswith(group.split()[0])


def normalize(text):
	return "".join(c for c in unicodedata.normalize("NFD", text.upper()) if not unicodedata.combining(c))


PRODUCT_NAMES = {
	"NFA4020": ("FANTASIA", "FANTASY", "骑士一代"),
	"NFB4020": ("TITANIO", "骑士二代", "骑士2.0", "骑士 2.0"),
	"NHA4030": ("SUPER CAPITAN", "超级队长"),
	"NBD4030": ("BLINDAJE", "圣殿"),
	"NBA4030": ("RAINBOW 2.0", "亮甲2.0", "亮甲 2.0"),
	"NDN4030": ("ALTERNA", "幻甲"),
	"NWV4030": ("WAVESHELL", "薇武士"),
}


def product_owner(name):
	return FAMILIES.get(re.sub(r" (STAR|KICKSTAND)$", "", normalize(name.strip())), "")


class FactoryCatalog:
	def __init__(self, series, drafts):
		self.stages = defaultdict(set)
		self.molds = defaultdict(set)
		self.components = defaultdict(set)
		self.recipe_products = set()
		self.products = {}
		self.names = {}
		for row in series:
			name = row["name_es"].strip().upper()
			owner = product_owner(name)
			final = row["code"]
			self.products[final] = owner
			self.names[final] = name
			for stage in set(row["stages"]) | {final}:
				self.stages[stage].add((final, "finished_goods" if stage == final else "semi_finished"))
			for code in row["molds"]:
				self.molds[code].add(final)
		self.stage_lengths = sorted({len(stage) for stage in self.stages}, reverse=True)
		for draft in drafts:
			recipes = draft.get("recipes", {}).values()
			if any(recipes):
				self.recipe_products.add(draft["product"])
			for recipe in recipes:
				for component in recipe:
					self.components[component[0]].add(draft["product"])

	def assign(self, code, item_group="", named_product="", item_name=""):
		if code in self.molds:
			return self._resolve(self.molds[code], "mold", "MES 模具")
		if code.startswith("N"):
			stage = next((code[:n] for n in self.stage_lengths if code[:n] in self.stages), None)
			if stage:
				match = self.stages[stage]
				categories = {category for _, category in match}
				if len(categories) == 1:
					return self._resolve(
						{product for product, _ in match}, categories.pop(), "MES 工序 " + stage
					)
		products = self.components.get(code, set())
		# A recipe proves consumption, not ownership of unallocated common stock.
		# The material master must also designate this product or its line.
		if named_product and named_product in products:
			return self._resolve(products, "material", "物料主档与 MES 用料清单")
		if code.startswith("FL") and item_name:
			name = normalize(item_name)
			named = {p for p, names in PRODUCT_NAMES.items() if any(term in name for term in names)}
			if "亮甲" in name and any(
				self.products.get(p) == YUEWEI and p in ("NBA4030", "NBB4030", "NBC4030") for p in products
			):
				named.add("NBA4030")
			if (
				named
				and named & products
				and not any(term in name for term in ("通用", "共用", "UNIVERSAL", "GENERICO"))
			):
				return self._resolve(named | products, "material", "专用物料名称 " + item_name)
		if not products and code.startswith("M") and item_group:
			# Legacy molds omitted from active MES can still have a dedicated group
			# carrying a verified MES mold family and its product's name.
			family = code[:3]
			if len(family) == 3 and item_group.upper().startswith(family):
				series = {p for mold, ps in self.molds.items() if mold.startswith(family) for p in ps}
				if any(
					self.names[p] in normalize(item_group)
					or any(alias in normalize(item_group) for alias in PRODUCT_NAMES.get(p, ()))
					for p in series
				):
					return self._resolve(series, "mold", "ERP 专用模具组 " + item_group)
		if code.startswith("M") and (
			item_group.startswith("MIM ") or (item_group == "MJ Molde模具/模架" and "模具" in item_name)
		):
			return Assignment(category="mold", evidence="ERP 模具物料组，缺少货主依据")
		return Assignment(
			evidence="共用物料，需实盘分量"
			if len({self.products.get(p) for p in products}) > 1
			else "缺少货主依据"
		)

	def component_codes(self, company):
		return frozenset(
			code
			for code, products in self.components.items()
			if any(self.products.get(product) == company for product in products)
		)

	def has_complete_recipes(self, company):
		products = {product for product, owner in self.products.items() if owner == company}
		return bool(products) and products <= self.recipe_products

	def _resolve(self, products, category, basis):
		owners = {self.products.get(p) for p in products}
		if len(owners) != 1 or not all(owners):
			return Assignment(evidence="货主未唯一确定")
		return Assignment(owners.pop(), category, basis + " · " + ", ".join(sorted(products)))


def load_catalog():
	import frappe

	from .inventory_mes_client import read_projection

	series = read_projection("inventory-products")
	if not series or not all(
		any(row["name_es"].strip().upper() == key for row in series) for key in FAMILIES
	):
		raise ValueError("MES 产品主档未完整返回")
	drafts = []
	for row in frappe.get_all(
		"MES BOM Source Draft",
		filters={"current_source": 1, "company": ["in", tuple(SUFFIX)]},
		fields=["payload"],
		limit_page_length=0,
	):
		drafts.extend(json.loads(row.payload))
	return FactoryCatalog(series, drafts)


def stock_catalog():
	import frappe

	from .inventory_mes_client import MesCatalogUnavailable

	key = "mexico_factory_stock_catalog_v3"
	cache = getattr(frappe, "cache", None)
	if cache is None:
		return None
	if cached := cache.get_value(key):
		return cached
	try:
		catalog = load_catalog()
	except (MesCatalogUnavailable, ValueError):
		return cache.get_value(key + "_verified")
	cache.set_value(key, catalog, expires_in_sec=300)
	cache.set_value(key + "_verified", catalog, expires_in_sec=86400)
	return catalog
