"""Product → published BOM → route node. A SKU is a member of a bill, not of every bill of its product."""

from collections import defaultdict
from decimal import Decimal

from .mes_bom_rules import material_ranges, unit_key


def validate_operations(source):
	nodes = {n["id"] for n in source["steps"]}
	if "" in nodes or len(nodes) != len(source["steps"]):
		raise ValueError("Invalid published route nodes")
	for recipe, targets in source["op_recipes"].values():
		lines = source["recipes"].get(recipe) or source["display_recipes"][recipe]
		if len(lines) != len(targets) or set(targets) - nodes - {""}:
			raise ValueError("Invalid published ingredient assignment")
	if any(
		a.get("op_recipe") and a["op_recipe"] not in source["op_recipes"] for a in source["articles"].values()
	):
		raise ValueError("Invalid SKU operation recipe")


def product_list(sources):
	products = defaultdict(list)
	for source in sources:
		if source["route"]:
			products[source["product"]].append(source)
	return [
		dict(
			_product(rows[0]),
			bills=len({s["draft_key"] for s in rows}),
			routes=len({s["route"] for s in rows}),
		)
		for _, rows in sorted(products.items())
	]


def product_detail(sources, bill="", article=""):
	groups = defaultdict(list)
	for s in sources:
		if s["route"]:
			groups[s["draft_key"]].append(s)
	if not groups:
		return {"unavailable": True}
	choices = [
		dict(
			id=key,
			code=rows[0]["bom"],
			version=rows[0]["version"],
			spec=rows[0].get("specification", ""),
			route=rows[0]["route"] if len(rows) == 1 else "",
			route_name=rows[0]["route_name"] if len(rows) == 1 else "",
		)
		for key, rows in groups.items()
	]
	choices.sort(key=lambda b: (b["code"], b["version"], b["id"]))
	key = bill or choices[0]["id"]
	if key not in groups:
		return {"unavailable": True}
	routes = sorted(groups[key], key=lambda s: s["route"])
	members = {}
	for s in routes:
		for sku, info in s["articles"].items():
			if info.get("uncertified_sku"):
				continue
			member = members.setdefault(sku, dict(code=sku, model="", color="", color_es="", routes=[]))
			member["routes"].append(s["route"])
			for field in ("model", "color", "color_es"):
				member[field] = member[field] or info.get(field) or ""
	if article and article not in members:
		return {"unavailable": True}
	return dict(
		product=_product(routes[0]),
		bills=choices,
		bill=key,
		route_options=[dict(code=s["route"], name=s["route_name"]) for s in routes],
		members=[members[k] for k in sorted(members)],
		article=article,
		routes=[
			_operation_rows(s, article)
			for s in routes
			if not article or s["route"] in members[article]["routes"]
		],
	)


def _product(s):
	return {k: s[k] for k in ("product", "zh", "es")}


def _operation_rows(s, article):
	steps = s["steps"]
	variants = {}
	unknown = 0
	for sku, info in s["articles"].items():
		if (article and sku != article) or info.get("uncertified_sku"):
			continue
		key = info.get("op_recipe")
		if not key or not info.get("unit"):
			unknown += 1
			continue
		base = (Decimal(s["output"]), unit_key(info["unit"]))
		variant = (s["id"], key, base)
		if variant not in variants:
			recipe, nodes = s["op_recipes"][key]
			lines = s["recipes"].get(recipe) or s["display_recipes"][recipe]
			variants[variant] = [[*line, node] for line, node in zip(lines, nodes, strict=True)]
	rows = material_ranges(variants, by_operation=True)
	order = {n["id"]: i for i, n in enumerate(steps)}
	rows.sort(key=lambda row: (order.get(row["step"], len(order)), row["code"], row["unit"], row["base_qty"]))
	return dict(code=s["route"], name=s["route_name"], steps=steps, rows=rows, unknown=unknown)
