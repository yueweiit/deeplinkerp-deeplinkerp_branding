"""MES source identity and deterministic ERP item/unit matching."""

import json
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256

from .inventory_bom_lookup import EQUIVALENT_MEASURES, GRAMS, KILOGRAMS


def unit_key(unit):
	value = (unit or "").strip().casefold().replace(":", "：")
	for aliases in (*EQUIVALENT_MEASURES, GRAMS, KILOGRAMS):
		if value in aliases:
			return sorted(aliases)[0]
	return value


def product_materials(sources, route="", article=""):
	routes = {s["route"]: s["route_name"] for s in sources if s["route"]}
	choices, variants = {}, {}
	unknown = 0
	for s in sources:
		if route and route != s["route"]:
			continue
		for sku, info in s["articles"].items():
			choices.setdefault(sku, {k: info.get(k) for k in ("model", "color", "color_es")})
			if article and article != sku:
				continue
			recipe = s["recipes"].get(info["recipe"])
			if not recipe or not info["unit"]:
				unknown += 1
				continue
			base = (Decimal(str(s["output"])), unit_key(info["unit"]))
			# A shared recipe applies once, no matter how many SKUs use it.
			variants[(s["id"], info["recipe"], base)] = recipe
		if not s["articles"] and not article:
			unknown += 1

	rows = material_ranges(variants)
	varies = any(r["partial"] or r["low"] != r["high"] for r in rows)
	return dict(
		rows=rows,
		routes=[dict(code=k, name=v) for k, v in sorted(routes.items())],
		unknown=unknown,
		articles=[dict(code=k, **v) for k, v in sorted(choices.items())]
		if varies or article or unknown
		else [],
	)


def material_ranges(variants, *, by_operation=False):
	"""Sum within a recipe only. Compare alternatives on the same production basis."""
	amounts, names, bases = defaultdict(list), {}, Counter()
	for (_, _, base), recipe in variants.items():
		bases[base] += 1
		totals = Counter()
		for code, label, qty, unit, *node in recipe:
			key = (node[0] if by_operation else "", code, unit_key(unit), base)
			totals[key] += Decimal(str(qty))
			if label and not names.get(key):
				names[key] = label
		for key, qty in totals.items():
			amounts[key].append(qty)

	rows = []
	for key, quantities in sorted(amounts.items()):
		node, code, unit, base = key
		partial = len(quantities) < (bases[base] if by_operation else len(variants))
		low = min(*quantities, Decimal(0)) if by_operation and partial else min(quantities)
		row = dict(
			code=code,
			name=names.get(key, ""),
			unit=unit,
			low=_decimal_text(low),
			high=_decimal_text(max(quantities)),
			partial=partial,
			base_qty=_decimal_text(base[0]),
			base_unit=base[1],
		)
		if by_operation:
			row["step"] = node
		rows.append(row)
	return rows


def _decimal_text(value):
	text = format(value, "f")
	return text.rstrip("0").rstrip(".") if "." in text else text


def stock_quantity(qty, unit, item):
	if not item or not unit or not item["stock_uom"]:
		return None
	qty = Decimal(str(qty))
	if not qty.is_finite() or qty <= 0:
		return None
	src, dst = unit_key(unit), unit_key(item["stock_uom"])
	factors = {Decimal(str(f)) for u, f in item.get("conversions", []) if unit_key(u) == src and f and f > 0}
	if len(factors) > 1:
		return None
	if src == dst:
		result = qty
	elif src in (unit_key("g"), unit_key("kg")) and dst in (unit_key("g"), unit_key("kg")):
		result = qty / 1000 if dst == unit_key("kg") else qty * 1000
	else:
		if len(factors) != 1:
			return None
		result = qty * next(iter(factors))
	if factors and result != qty * next(iter(factors)):
		return None
	if item.get("whole") and result != result.to_integral_value():
		return None
	return result


def recipe_signature(output, components, output_unit=""):
	# Labels can be translated without changing the recipe. Repeated ingredients stay distinct.
	lines = sorted((c[0], str(Decimal(str(c[2])).normalize()), unit_key(c[3])) for c in components)
	return sha256(
		json.dumps([str(Decimal(str(output)).normalize()), unit_key(output_unit), lines]).encode()
	).hexdigest()


def slot_key(source, sku, signature):
	return sha256(json.dumps([source["id"], sku, signature], ensure_ascii=False).encode()).hexdigest()


def resolve(source, sku, items, picks=None):
	picks = picks or {}
	info = source["articles"][sku]
	recipe = source["recipes"].get(info["recipe"], [])
	target = picks.get("parent") or sku
	parent = items.get(target)
	output = stock_quantity(source["output"], info["unit"], parent)
	issues = [] if parent else ["parent"]
	if target != sku and sku in items:
		issues.append("parent_conflict")
	if parent and output is None:
		issues.append("output_unit")
	if not recipe:
		issues.append("scope")
	lines, quantities = [], Counter()
	for code, label, qty, unit in recipe:
		target_code = picks.get("items", {}).get(code) or code
		item = items.get(target_code)
		converted = stock_quantity(qty, unit, item)
		state = (
			"missing"
			if not item
			else "self"
			if target_code == target
			else "unit"
			if converted is None
			else "ok"
		)
		if state != "ok":
			issues.append(state)
		else:
			quantities[target_code] += converted
		lines.append(
			dict(
				code=code,
				label=label,
				qty=qty,
				unit=unit,
				target=target_code if item else "",
				stock_uom=item["stock_uom"] if item else "",
				converted=str(converted) if converted is not None else "",
				state=state,
			)
		)
	signature = recipe_signature(source["output"], recipe, info["unit"])
	preview = sha256(
		json.dumps(
			[
				signature,
				target,
				parent["stock_uom"] if parent else "",
				str(output),
				[(r["code"], r["target"], r["stock_uom"], r["converted"]) for r in lines],
			],
			ensure_ascii=False,
		).encode()
	).hexdigest()
	return dict(
		parent=target if parent else "",
		parent_unit=parent["stock_uom"] if parent else "",
		output=str(output) if output is not None else "",
		issues=sorted(set(issues)),
		lines=lines,
		quantities={k: str(v) for k, v in quantities.items()},
		signature=signature,
		preview=preview,
		key=slot_key(source, sku, signature),
	)


def stage_inputs(source, article, step, live):
	"""Verify the published bill against its operation graph. Only immediate predecessors are inputs."""
	info = source["articles"][article]
	if (
		not live
		or live.get("article") != article
		or any(live.get(k) != source[k] for k in ("product", "route", "bom", "version"))
		or Decimal(live["output"]) != Decimal(source["output"])
		or unit_key(live["unit"]) != unit_key(info["unit"])
	):
		raise ValueError("stale")
	nodes = {n["id"]: n for n in live["nodes"]}
	recipe, assigned = source.get("op_recipes", {}).get(info.get("op_recipe"), (None, []))
	lines = source["recipes"].get(info.get("recipe"), [])
	if (
		not recipe
		or recipe != info["recipe"]
		or len(lines) != len(assigned)
		or len(nodes) != len(live["nodes"])
		or step not in nodes
		or not all(assigned)
		or {n["id"]: n["operation"] for n in source["steps"]} != {k: n["operation"] for k, n in nodes.items()}
		or any(v not in nodes or status != "confirmed" for *_, v, status in live["rows"])
	):
		raise ValueError("stale")

	def signature(code, label, quantity, unit, node):
		return (node, code, Decimal(quantity), unit_key(unit))

	if sorted(signature(*r, node) for r, node in zip(lines, assigned, strict=False)) != sorted(
		signature(*r[:5]) for r in live["rows"]
	):
		raise ValueError("stale")

	def output(key):
		node = nodes.get(key)
		if (
			not node
			or not node.get("output")
			or node["status"] not in ("resolved", "configured", "base_resolved")
			or "每套" in node["label"]
			or "各 1 件" in node["label"]
		):
			raise ValueError("output")
		return node["output"]

	parent = output(step)
	if nodes[step]["mode"] != "single" or Decimal(live["output"]) != 1:
		raise ValueError("output")
	direct = [r for r, node in zip(lines, assigned, strict=False) if node == step]
	explicit = {r[0] for r in direct}
	previous = [output(a) for a, b in live["edges"] if b == step]
	if len(set(previous)) != len(previous) or parent in previous:
		raise ValueError("output")
	inferred = sorted(set(previous) - explicit)
	for code in inferred:
		direct.append([code, "", "1", info["unit"]])
	return parent, direct, inferred


def stage_recipe(company, source, article, step, inputs, items, precision):
	parent, direct, inferred = inputs
	identity = dict(
		id=["maquila", company, source["id"], source["version"], article, step],
		output="1",
		articles={parent: dict(recipe=step, unit=source["articles"][article]["unit"])},
		recipes={step: direct},
	)
	data = resolve(identity, parent, items)
	for row in data["lines"]:
		if not row["label"]:
			row["label"] = items.get(row["code"], {}).get("item_name") or row["code"]
	# ERP rounds stock quantities, so store the smallest exact integer lot, never a rounded per-piece dose.
	from math import lcm

	multiple = lcm(*[(Decimal(q) * 10**precision).as_integer_ratio()[1] for q in data["quantities"].values()])
	if (data["output"] and Decimal(data["output"]) != 1) or multiple > 1000000:
		data["issues"].append("precision")
	data["output"] = str(multiple)
	data["quantities"] = {k: str(Decimal(v) * multiple) for k, v in data["quantities"].items()}
	data["stage"] = dict(
		company=company, sku=parent, source=source["id"], article=article, step=step, inferred=inferred
	)
	data["preview"] = slot_key(identity, [parent, multiple, inferred], data["preview"])
	data["key"] = "stage-" + data["preview"]
	return data
