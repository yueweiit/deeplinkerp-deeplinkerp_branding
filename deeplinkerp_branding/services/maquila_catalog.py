"""MES selects the production batch. ERP controls sale fulfilment, permissions and vendor identity."""

import re
from collections import defaultdict

import frappe

from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from . import procurement_subcontract as lots
from .mes_bom_source_reader import read_source
from .purchase_source_adaptation import OUTSOURCE_SERVICE_CODE, SERVICE_ITEM_CODE

HOURLY_SERVICE = "DLP-SVC-OUTSOURCING-HOUR"
HOUR = "小时 / hora"
HISTORY_CODES = (OUTSOURCE_SERVICE_CODE, SERVICE_ITEM_CODE, HOURLY_SERVICE)


def tr(zh, es):
	return es if (frappe.local.lang or "").startswith("es") else zh


def require(ok, zh, es):
	if not ok:
		frappe.throw(tr(zh, es))


def scope():
	rec.require_buyer()
	return {c for c in set(lots.FACTORIES.values()) if routes.scope_allows(c)}


def _operation(step):
	# Template names may identify the wrong component: use the exact route node.
	zh = step.get("zh") or ""
	es = step.get("es") or zh
	for a, b in (
		("部件夹子-上盖", "del clip: tapa superior"),
		("部件夹子-下盖", "del clip: tapa inferior"),
		("部件夹子-扣子", "del clip: broche"),
		("部件夹子-支架", "del clip: soporte"),
		("部件前盖", "tapa frontal"),
		("部件后盖", "tapa trasera"),
		("垫圈", "arandela"),
		("注塑", "Inyección "),
		("部件", ""),
		("组装和打包", "Ensamble y empaque"),
		("喷油", "pintura"),
		("染色", "teñido"),
		("打印", "impresión"),
	):
		es = es.replace(a, " " + b + " ")
	match = re.findall(r"(?<![A-Z])(TPU|ABS|PC|PP|PET)(?![A-Z])", zh.upper())
	material = list(dict.fromkeys(match or re.findall(r"(?:^|_)(TPU|ABS|PC|PP|PET)(?=_|$)", step["op"])))
	return dict(
		step=step["step"], operation=step["op"], zh=zh, es=" ".join(es.split()), material="/".join(material)
	)


def _sales(names):
	# This is a production-company-scoped projection, not customer or price access.
	columns = ["name", "status", "docstatus", "per_delivered"]
	meta = frappe.get_meta("Sales Order")
	for field in ("custom_odt", "custom_production_company", "custom_crm_order_no"):
		if meta.has_field(field):
			columns.append(field)
	sales = {
		s.name: s for s in frappe.get_all("Sales Order", filters={"name": ["in", names]}, fields=columns)
	}
	if not sales:
		return {}
	items = frappe.get_all(
		"Sales Order Item",
		filters={"parent": ["in", list(sales)]},
		fields=["name", "parent", "item_code", "item_name", "qty", "delivered_qty"],
	)
	dn = frappe.qb.DocType("Delivery Note Item")
	from frappe.query_builder.functions import Sum

	delivered = dict(
		(
			frappe.qb.from_(dn)
			.select(dn.so_detail, Sum(dn.qty))
			.where((dn.docstatus == 1) & dn.so_detail.isin([i.name for i in items]))
			.groupby(dn.so_detail)
		).run()
	)
	for i in items:
		left = max(0, i.qty - max(i.delivered_qty or 0, float(delivered.get(i.name) or 0)))
		sales[i.parent].setdefault("balances", []).append((i.item_code or "", left))
		sales[i.parent].setdefault("items", []).append((i.item_code or "", i.item_name, i.qty, left))
	return sales


def _project(order, sales):
	code = order["product_code"]
	company = lots.FACTORIES[code]
	issue = ""
	links, crms = [], []
	if order.get("company") and order["company"] != company:
		issue = "factory"
	if not order["sales"] or len(order["sales"]) != order["source_sales_order_count"]:
		issue = "link"
	for name in sorted(value for value in order["sales"] if value):
		s = sales.get(name)
		if not s or s.docstatus != 1 or (s.get("custom_odt") and s.custom_odt.strip() != order["odt"]):
			issue = "link"
			continue
		if s.get("custom_production_company") and s.custom_production_company != company:
			issue = "factory"
		balances = [n for sku, n in s.get("balances", []) if sku.startswith(code)]
		if s.per_delivered >= 100 or s.status in ("Completed", "Closed") or (balances and not any(balances)):
			continue
		if s.status == "On Hold":
			issue = "hold"
		if not balances:
			issue = "product"
		links.append(name)
		if s.get("custom_crm_order_no"):
			crms.append(s.custom_crm_order_no)
	if not links and not issue:
		return
	return dict(
		odt=order["odt"],
		product=code,
		company=company,
		sales=links,
		crm=crms,
		issue=issue,
		zh=order.get("product_name_cn") or order["product_name"] or code,
		es=order.get("product_name_es") or order["product_name"] or code,
		route=order["route"],
		ids=[order["id"]],
		boms=[order["bom_code"]],
	)


def catalog(companies, *, fresh=False, sales_detail=None):
	key = "maquila:mes:orders:v1"
	raw = None if fresh else frappe.cache.get_value(key)
	if not raw:
		raw = read_source("maquila")
		frappe.cache.set_value(key, raw, expires_in_sec=45)
	operations = {(p, route): [_operation(node) for node in nodes] for p, route, nodes in raw["routes"]}
	orders = [o for o in raw["orders"] if lots.FACTORIES.get(o["product_code"]) in companies and o["odt"]]
	sales = _sales(list({name for o in orders for name in o["sales"] if name})) if orders else {}
	if sales_detail is not None:
		sales_detail.update(sales)
	result = {}
	for order in orders:
		item = _project(order, sales)
		if not item:
			continue
		key = item["odt"]
		other = result.get(key)
		if other:
			if any(other[k] != item[k] for k in ("product", "company", "route")):
				other["issue"] = "conflict"
				continue
			for field in ("sales", "crm", "ids", "boms"):
				other[field] = sorted(set(other[field] + item[field]))
			other["issue"] = other["issue"] or item["issue"]
			continue
		item["steps"] = operations.get((item["product"], item["route"]), [])
		if not item["steps"] and not item["issue"]:
			item["issue"] = "route"
		result[key] = item
	return result


def piece_type(step):
	for word, key in (("注塑", "injection"), ("喷油", "paint"), ("组装", "assembly")):
		if word in step["zh"]:
			return key
	return ""


@frappe.whitelist(methods=["GET"])
def choices():
	from .maquila_leads import available_orders, bindings

	orders = list(available_orders().values())
	for order in orders:
		order["steps"] = [dict(step, piece_type=piece_type(step)) for step in order["steps"]]
	beneficiaries = frappe.get_list("Company", pluck="name", order_by="name", limit=0)
	payees = {p: rule["payee"] for p, rule in bindings().items()}
	return dict(orders=orders, beneficiaries=beneficiaries, payees=payees, suppliers=[])


def _history_fields(description):
	parts = dict(re.findall(r"(?m)^(加工商|加工材料|ODT)[ \t]*[：:][ \t]*([^\r\n]+)", description or ""))
	if "加工材料" not in parts and " · " in parts.get("ODT", ""):
		parts["ODT"], parts["加工材料"] = parts["ODT"].split(" · ", 1)
	return parts


def odt_numbers(value):
	"""Expand only written numbers, never the gaps between them or a guessed prefix."""
	text = re.sub(r"\bY(?=[A-Z]{2,5}\d)", "", (value or "").upper())
	codes = {}
	for match in re.finditer(r"\b([A-Z]{2,5})(\d{2,6})\b((?:\s*(?:[-/,，;]|Y)\s*\d{2,6}\b)*)", text):
		prefix, first, tail = match.groups()
		for number in [first, *re.findall(r"\d+", tail)]:
			codes.setdefault((prefix, int(number)), prefix + number.zfill(len(first)))
	return list(codes.values())


def _odt_key(value):
	return re.sub(r"^([A-Z]+)0+(?=\d)", r"\1", value.upper())


def matching_history_orders(candidates, keyword):
	key = _odt_key(keyword)
	if not lots.can_read_fields("Purchase Order Item", {"description"}, "Purchase Order"):
		return set()
	names = historical_order_names(candidates)
	if not names:
		return set()
	items = frappe.get_all(
		"Purchase Order Item",
		filters={"parent": ["in", names], "item_code": ["in", HISTORY_CODES]},
		fields=["parent", "description"],
	)
	return {
		item.parent
		for item in items
		if any(_odt_key(code) == key for code in odt_numbers(_history_fields(item.description).get("ODT")))
	}


def _history_filters(companies):
	return {
		"company": ["in", sorted(companies)],
		"docstatus": ["<", 2],
		"items.item_code": ["in", HISTORY_CODES],
	}


def historical_order_names(candidates):
	"""Classify visible legacy POs for display only; never authorize receipt or issue from a service code."""
	if not candidates or not lots.can_read_fields("Purchase Order Item", {"item_code"}, "Purchase Order"):
		return []
	filters = _history_filters(set(lots.FACTORIES.values()))
	filters["name"] = ["in", sorted(candidates)]
	return frappe.get_list("Purchase Order", filters=filters, pluck="name", distinct=True, limit=0)


@frappe.whitelist(methods=["GET"])
def history():
	from frappe.utils import add_years, today

	fields = ["parent", "idx", "description", "qty", "rate", "amount", "item_code"]
	if not lots.can_read_fields("Purchase Order Item", fields, "Purchase Order"):
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	filters = _history_filters(scope())
	filters["transaction_date"] = ["between", [add_years(today(), -1), today()]]
	orders = frappe.get_list(
		"Purchase Order",
		filters=filters,
		fields=["name", "company", "transaction_date", "currency", "supplier", "docstatus", "creation"],
		distinct=True,
		order_by="transaction_date desc, creation desc",
		limit=0,
	)
	grouped = defaultdict(list)
	if orders:
		for item in frappe.get_all(
			"Purchase Order Item",
			filters={"parent": ["in", [o.name for o in orders]], "item_code": ["in", HISTORY_CODES]},
			fields=fields,
			order_by="idx",
		):
			parts = _history_fields(item.description)
			grouped[item.parent].append(
				dict(
					qty=item.qty,
					rate=item.rate,
					amount=item.amount,
					hourly=item.item_code == HOURLY_SERVICE,
					description=parts.get("加工材料") or item.description,
					odt=parts.get("ODT"),
					odts=odt_numbers(parts.get("ODT")),
					pds=parts.get("加工商"),
				)
			)
	return [dict(o, lines=grouped[o.name]) for o in orders]
