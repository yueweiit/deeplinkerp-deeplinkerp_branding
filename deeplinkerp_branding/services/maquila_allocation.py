"""Order quantities and piecework reserved by signed maquila requests."""

import json
from collections import Counter

import frappe

from . import mes_bom_register as bom
from . import procurement_sourcing_terms as terms
from .maquila_catalog import require
from .maquila_leads import available_orders

REQUEST = "DLP Maquila Request"


def _models(orders, sales):
	# Use the same model segment as the stage BOM. Colour is not a separate job.
	products = {o["product"] for o in orders}
	labels = {}
	for payload in frappe.get_all(
		bom.SOURCE,
		filters={"company": bom.COMPANY, "current_source": 1, "product": ["in", list(products)]},
		pluck="payload",
	):
		for recipe in json.loads(payload):
			for sku, spec in recipe["articles"].items():
				if spec.get("model"):
					labels[sku[:11]] = spec["model"]
	result = {}
	for order in orders:
		models = {}
		for name in order["sales"]:
			for sku, title, quantity, left in sales[name].get("items", []):
				if not sku.startswith(order["product"]) or quantity <= 0:
					continue
				key = sku[:11] if len(sku) == 13 and sku[7:].isdigit() else sku
				group = models.setdefault(
					key,
					dict(
						model=key,
						label=labels.get(key) or title or sku,
						ordered=0,
						open=0,
						articles=Counter(),
						sku_ordered=Counter(),
					),
				)
				group["ordered"] += quantity
				group["open"] += left
				group["articles"][sku] += left
				group["sku_ordered"][sku] += quantity
		result[order["odt"]] = models
	return result


def _usage(company, models, *, exclude=None):
	# A locking read sees submissions committed while waiting for the Sales Order lock.
	filters = {"company": company, "status": ["in", ["Pending", "Approved", "Ordered"]]}
	if exclude:
		filters["name"] = ["!=", exclude]
	rows = frappe.db.get_values(
		REQUEST, filters, ["lines_json", "terms_json"], as_dict=True, for_update=bool(exclude)
	)
	used, by_sku = Counter(), Counter()
	for row in rows:
		if json.loads(row.terms_json or "{}").get("application", {}).get("pds") == "hour":
			continue
		for line in json.loads(row.lines_json):
			if line["odt"] not in models:
				continue
			key = line["odt"], line["step"]
			if not line.get("allocations"):
				# A signed legacy fee has no model breakdown. Do not guess one for a mixed ODT.
				choices = models[line["odt"]]
				for model, group in choices.items():
					used[key, model] += line["qty"] if len(choices) == 1 else group["open"]
			for part in line.get("allocations", []):
				used[key, part["model"]] += part["qty"]
				if part.get("article"):
					by_sku[key, part["article"]] += part["qty"]
	return used, by_sku


@frappe.whitelist(methods=["GET"])
def models(odt: str):
	sales = {}
	order = available_orders(sales_detail=sales).get(odt)
	require(order and not order["issue"], "请重新选择有效的 ODT。", "Elige una ODT vigente.")
	models = _models([order], sales)[odt]
	used, by_sku = _usage(order["company"], {odt: models})
	for row in models.values():
		row["used"] = {step: n for ((_, step), key), n in used.items() if key == row["model"]}
		row["sku_used"] = {
			sku: {step: n for ((_, step), code), n in by_sku.items() if code == sku}
			for sku in row["articles"]
		}
	return sorted(models.values(), key=lambda m: (m["label"], m["model"]))


def by_article(lines):
	# Native subcontracting needs a distinct finished item / BOM on each PO line.
	for line in lines:
		groups = {}
		for part in line["allocations"]:
			groups.setdefault(part["article"], []).append(part)
		for parts in groups.values():
			yield dict(line, qty=sum(p["qty"] for p in parts), allocations=parts)


def allocate(lines, data, sales, stock, request):
	"""Regenerate the signed snapshot from order lines, never client labels or balances."""
	orders = {l["odt"]: l for l in lines}
	parents = sorted({name for line in lines for name in line["sales"]})
	frappe.db.get_values("Sales Order", {"name": ["in", parents]}, "name", for_update=True, order_by="name")
	models = _models(orders.values(), sales)
	used, by_sku = _usage(lines[0]["company"], models, exclude=request)
	for line, raw in zip(lines, data, strict=True):
		rows = raw.get("allocations")
		require(
			isinstance(rows, list) and 0 < len(rows) <= 2000,
			"请按型号分配加工人员。",
			"Asigna personas por modelo.",
		)
		key = line["odt"], line["step"]
		result = []
		for part in rows:
			require(
				isinstance(part, dict) and isinstance(part.get("model"), str),
				"请核对分工。",
				"Revisa el reparto.",
			)
			model = models[line["odt"]].get(part["model"])
			require(model, "该型号不属于此 ODT。", "El modelo no pertenece a la ODT.")
			name = " ".join(terms.plain(part.get("worker"), required=True, limit=120).split())
			n = terms.number(part.get("qty"), "qty", positive=True)
			require(int(n) == n, "件数必须是正整数。", "Usa piezas enteras positivas.")
			count = int(n)
			code = part["model"]
			used[key, code] += count
			ok = used[key, code] <= model["open"]
			row = dict(worker=name, qty=count, model=code, label=model["label"], ordered=model["ordered"])
			if stock:
				sku = part.get("article")
				require(
					isinstance(sku, str) and sku in model["articles"],
					"请按需发料的 SKU 分配。",
					"Distribuye por SKU para el envío.",
				)
				row["article"] = sku
				row["ordered"] = model["sku_ordered"][sku]
				by_sku[key, sku] += count
				ok = ok and by_sku[key, sku] <= model["articles"][sku]
			require(
				ok,
				f"{key[0]} · {code} 超出此工序剩余件数。",
				f"{key[0]} · {code}: excede el saldo del proceso.",
			)
			result.append(row)
		require(
			line["qty"] == sum(r["qty"] for r in result),
			"分工件数与总数不符。",
			"El reparto no coincide con el total.",
		)
		line["allocations"] = result
