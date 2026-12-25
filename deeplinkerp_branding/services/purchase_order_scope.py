"""Read-only order list annotations. Never assign tasks or change receiving/settlement rules."""

from collections import defaultdict

from . import procurement_source_kind as source

TRADE_GROUPS = {"CW", "LX"}


def _line(line):
	"""Historical PO line -> order type and existing purchasing desk category."""
	code = (line.get("item_code") or "").strip().upper()
	group = (line.get("item_group") or "").split(" ", 1)[0].upper()
	name = (line.get("item_name") or "").strip()
	kind = source.line_kind(line)
	if kind == "subcontract" or code in {"LGO-SVC-PDS", "DLP-SVC-OUTSOURCING-HOUR"}:
		return "Subcontract", None
	if kind == "service" or code.startswith(("LGO-SVC-", "DLP-SVC-")) or group == "LGO":
		return "Service", None
	if not code and not name:
		return "Other", None
	if group in TRADE_GROUPS:
		return "Trade", "Other"
	if (
		group == "IT"
		or "cat6网线" in name.casefold()
		or name.startswith(
			("移动硬盘", "笔记本电脑", "台式电脑", "Disco duro externo", "网线", "千兆USB转以太网适配器")
		)
	):
		return "Daily", "IT"
	if group == "SP" and name.casefold().startswith(("marcatextos", "hojas blancas", "hisopos")):
		return "Daily", "Office"
	if group == "SB":
		return "Projects", "Equipment"
	if group in {"MJ", "GJ", "MIM", "WJ"} or "模具设计" in name:
		return "Production", "Equipment"
	suggested = source.item_suggestion(line.get("item_group"), name)
	if suggested == "Daily":
		return "Daily", "Office"
	if suggested or group in {"FL", "GL", "KG", "SP"} or group.startswith(("M", "N", "JIM", "TMK")):
		return "Production", "Materials"
	return "Other", "Other"


def _classify(lines, declared, category):
	pairs = {_line(line) for line in lines}
	kinds = {kind for kind, _ in pairs}
	# Service codes in a mixed order must remain excludable, even if its header says goods.
	services = {"Service", "Subcontract"}
	if declared in services:
		return {declared}, set()
	if declared and declared != "Other":
		kinds = {declared} | (kinds & services)
	categories = {category} if category else {desk for _, desk in pairs if desk}
	return kinds or {"Other"}, set() if kinds & services else categories


def _china_order(regions, transport, supplier_country, currency):
	# Execution region takes precedence over supplier defaults. Never infer it from the payer.
	if regions:
		return regions == {"CN"}
	if transport == "本地采购":
		return False
	return currency == "CNY" and (supplier_country == "China" or transport == "需国际运输")


def _rules(preview):
	"""Only a unique eligible default at the China desk may stand in for an unassigned buyer."""
	from .procurement_agency import CENTER

	defaults = {}
	for rule in sorted(preview["rules"], key=lambda r: r["scope"] == "CN"):
		if rule["scope"] not in ("CN", "*"):
			continue
		unit = rule["unit"]
		pool = preview["pools"].get(unit, [])
		buyer = rule.get("buyer") or (pool[0] if len(pool) == 1 else None)
		defaults[rule["category"]] = buyer if unit == CENTER and buyer in pool else None
	# Old orders have no detailed use. A split group cannot identify a single buyer.
	groups = defaultdict(set)
	for kind, choices in preview["goods_choices"].items():
		for key, item in choices.items():
			groups[kind, item["group"]].add(defaults.get(key))
			groups[None, item["group"]].add(defaults.get(key))
	return {key: next(iter(people)) if len(people) == 1 else None for key, people in groups.items()}


def _select(filters, supported):
	view = filters.get("order_view") or "all"
	include = filters.get("purchase_types", [])
	exclude = filters.get("excluded_purchase_types", [])
	if filters.get("purchase_type"):
		include = [filters["purchase_type"]]
	if view not in ("mine", "all") or not all(
		isinstance(values, list) and all(isinstance(k, str) and k in supported for k in values)
		for values in (include, exclude)
	):
		from frappe import _, throw

		throw(_("不支持的采购类型。"))
	return view, set(include), set(exclude)


def _matches(selection, kinds, buyers, user):
	view, include, exclude = selection
	tags = kinds | ({"Mixed"} if len(kinds) > 1 else set())
	return (view == "all" or user in buyers) and (not include or bool(include & tags)) and not exclude & tags


def _buyers(names):
	import frappe

	# Project only the effective buyer and routing category, never the quotation payload.
	routes = defaultdict(set)
	categories = {}
	if frappe.db.exists("DocType", "DLP Sourcing Order"):
		for name, buyer, category in frappe.db.sql(
			"""
			SELECT links.purchase_order,
				COALESCE(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(req.payload, '$.contract.by')), ''),
					JSON_UNQUOTE(JSON_EXTRACT(req.payload, '$.allocation.buyer'))),
				JSON_UNQUOTE(JSON_EXTRACT(req.payload, '$.allocation.category'))
			FROM `tabDLP Sourcing Order` links
			JOIN `tabDLP Sourcing Request` req ON req.name = links.parent
			WHERE links.purchase_order IN %(orders)s
		""",
			{"orders": names},
		):
			categories[name] = category
			if buyer and buyer != "null":
				routes[name].add(buyer)
	# Open native assignments on the same, already authorized POs override any historical guess.
	for name, buyer in frappe.get_all(
		"ToDo",
		filters={"reference_type": "Purchase Order", "reference_name": ["in", names], "status": "Open"},
		fields=["reference_name", "allocated_to"],
		as_list=True,
	):
		if buyer and name not in categories:
			routes[name].add(buyer)
	return routes, categories


def _origins(orders):
	import frappe

	from . import logistics_orders as logistics
	from . import purchase_source_contract as contract
	from .purchase_payment_service import can_read_fields

	if not orders:
		return set()
	names = list(orders)
	starts = logistics._origins(names)
	scopes = {}
	if can_read_fields("Purchase Order", {logistics.SCOPE}):
		scopes = dict(
			frappe.get_list(
				"Purchase Order",
				fields=["name", logistics.SCOPE],
				filters={"name": ["in", names]},
				as_list=True,
				limit_page_length=0,
			)
		)
	suppliers = {row["supplier"] for row in orders.values() if row.get("supplier")} - set(
		contract.PENDING_SUPPLIERS
	)
	countries = {}
	if suppliers and frappe.has_permission("Supplier", "read") and can_read_fields("Supplier", {"country"}):
		countries = dict(
			frappe.get_list(
				"Supplier",
				fields=["name", "country"],
				filters={"name": ["in", sorted(suppliers)]},
				as_list=True,
				limit_page_length=0,
			)
		)
	china = set()
	for name, row in orders.items():
		values = {contract.oa.normalized(ref.execution_region) for ref in starts.get(name, [])}
		regions = {
			"CN" if v in contract.EXECUTION_REGIONS and v.startswith(("中国", "china")) else "?"
			for v in values
		}
		if _china_order(regions, scopes.get(name), countries.get(row.get("supplier")), row.get("currency")):
			china.add(name)
	return china


def _details(names):
	import frappe

	from .purchase_payment_service import can_read_fields

	lines = defaultdict(list)
	fields = {"item_code", "item_name", "item_group"}
	if can_read_fields("Purchase Order Item", fields, "Purchase Order"):
		for line in frappe.get_list(
			"Purchase Order Item",
			parent_doctype="Purchase Order",
			fields=["parent", *sorted(fields)],
			filters={"parent": ["in", names]},
			limit_page_length=0,
		):
			lines[line.parent].append(line)
	return lines


def filter_orders(rows, filters):
	import frappe
	from frappe import _

	from . import bu_procurement as bu
	from . import purchase_payment_service as pay

	labels = {**pay.PURCHASE_TYPES, "Trade": "贸易商品"}
	selection = _select(filters, labels)
	orders = {
		r["name"]: r
		for r in rows
		if r["row_type"] == "purchase_order" and (r.get("order_progress") or {}).get("state") != "restricted"
	}
	if not orders:
		return rows if selection[0] == "all" and not selection[1] else []
	names = sorted(orders)
	declared = pay._order_categories(names)
	buyers, linked = _buyers(names)
	lines = _details(names)
	classes = {n: _classify(lines[n], declared.get(n), linked.get(n)) for n in names}
	legacy = {n: orders[n] for n in names if n not in linked and not buyers[n] and classes[n][1]}
	recommended = set()
	people = {user for users in buyers.values() for user in users}
	display = (
		dict(
			frappe.get_all(
				"User", filters={"name": ["in", sorted(people)]}, fields=["name", "full_name"], as_list=True
			)
		)
		if people
		else {}
	)
	if legacy:
		preview = bu._allocation_preview(bu._settings())
		defaults = _rules(preview)
		display.update(preview["names"])
		for name in _origins(legacy):
			kinds, categories = classes[name]
			kind = next(iter(kinds)) if len(kinds) == 1 else None
			matches = {defaults.get((kind, cat), defaults.get((None, cat))) for cat in categories}
			if len(matches) == 1 and None not in matches:
				buyers[name] = matches
				recommended.add(name)
	result = []
	for row in rows:
		name = row["name"]
		if row["row_type"] != "purchase_order" or name not in orders:
			if selection[0] == "all" and not selection[1]:
				result.append(row)
			continue
		kinds, _categories = classes[name]
		if not _matches(selection, kinds, buyers[name], frappe.session.user):
			continue
		kind = "Mixed" if len(kinds) > 1 else next(iter(kinds))
		row["purchase_type_label"] = _(labels.get(kind, labels["Other"]))
		buyer = " / ".join(sorted(display.get(user) or _("已指定") for user in buyers[name]))
		row["order_buyer"] = (
			_("{0}（规则推荐）").format(buyer) if name in recommended else buyer or _("未指定")
		)
		result.append(row)
	return result
