"""BU demand stays company-free until the buyer converts the signed selection."""

import json
from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import flt, now
from frappe.utils.caching import request_cache
from frappe.utils.user import get_users_with_role

from . import procurement_agency as agency
from . import procurement_group_routes as routes
from . import procurement_sourcing_quotations as quotes
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .bu_directory import _registry, unit_labels, unit_name
from .operations import UNITS, _allow, _check, _text

BUYERS = "__bu_buyers__"
TRADE_DUE = {
	"order": ("下单时", "al hacer el pedido"),
	"before_shipment": ("出货前", "antes del envío"),
	"shipment": ("出货时", "al enviar"),
	"receipt": ("入库时", "al recibir"),
	"invoice": ("开票时", "al facturar"),
}


def trade_payment(value):
	"""Commercial terms only. No accounting entry or disbursement authority."""
	data = frappe.parse_json(value)
	_check(isinstance(data, dict) and data.get("terms") in ("cash", "credit", "pending"))
	if data["terms"] == "pending":
		_check(set(data) == {"terms"})
		return {"terms": "pending"}
	credit = data["terms"] == "credit"
	pct = terms.number(data.get("deposit", 0), "定金 %")
	days = terms.number(data.get("days", 0), "账期天数")
	_check(
		pct < 100 and round(pct, 2) == pct,
		"全款填 0，定金比例须低于 100%，最多两位小数。",
		"Usa 0 para pago único o un porcentaje menor de 100 con hasta dos decimales.",
	)
	_check(
		days.is_integer() and (days > 0 if credit else days == 0),
		"有账期请填写正整数天数。",
		"Indica días de crédito enteros y positivos.",
	)
	_check(
		isinstance(data.get("due"), str)
		and data["due"] in TRADE_DUE
		and not (credit and data["due"] == "before_shipment"),
		"请选择付款节点。",
		"Elige la fecha base de pago.",
	)
	return dict(terms=data["terms"], deposit=pct, due=data["due"], days=int(days))


def trade_label(plan):
	if not plan:
		return ""
	if plan["terms"] == "pending":
		return _text("待确认", "Por confirmar")
	deposit = Decimal(str(plan["deposit"]))
	due = _text(*TRADE_DUE[plan["due"]])
	if plan["terms"] == "credit":
		due = _text(f"自{due}起 {plan['days']} 天", f"a {plan['days']} días de la fecha base ({due})")
	head = _text("有账期", "A crédito") if plan["days"] else _text("无账期", "Sin crédito")
	if not deposit:
		return f"{head} · " + _text(f"{due}付全款", f"Pago total {due}")
	first, last = (
		format(x, "f").rstrip("0").rstrip(".") if x % 1 else str(int(x)) for x in (deposit, 100 - deposit)
	)
	return f"{head} · " + _text(
		f"定金 {first}% · {due}付尾款 {last}%", f"Anticipo {first}% · Saldo {last}% {due}"
	)


def can_set_trade_payment(doc, state):
	return (
		state.get("purchase_type") == "Trade"
		and doc.source_type == "Manual"
		and state.get("unit")
		and not doc.orders
		and doc.status in ("Sourcing", "Rejected")
		and (
			frappe.session.user == "Administrator"
			or rec.can_quote(doc, state)
			or (doc.owner == frappe.session.user and not doc.eligible)
		)
	)


MODES = ("Local", "BUCN007", "Self")
TYPES = ("Production", "Daily")
# Old applications and unlinked purchase orders only identify the broad group.
CATEGORIES = {
	"Materials": ("原材料、辅料、包材", "Materias primas, insumos y empaques"),
	"Equipment": ("设备、模具、五金工具", "Equipos, moldes y herramientas"),
	"IT": ("IT 设备、软件", "Equipos y software de TI"),
	"Office": ("办公用品、行政消耗品", "Papelería y consumibles de oficina"),
	"Other": ("其他货物", "Otros bienes"),
}

# OA-SOP 8–15 (order), 25–30 (production MRO), 32–45 (office MRO).
# Order and MRO describe the intended use, not a permanent property of an item.
ORDER_GOODS = {"Raw", "Auxiliary", "Tooling", "ProductionEquipment", "SemiFinished", "OrderSpares"}
GOODS = {
	"Production": {
		"Raw": ("Materials", "订单 · 原材料", "Pedido · Materias primas"),
		"Auxiliary": ("Materials", "订单 · 辅料", "Pedido · Materiales auxiliares"),
		"Tooling": ("Equipment", "订单 · 模具与治具", "Pedido · Moldes y herramientas auxiliares"),
		"ProductionEquipment": ("Equipment", "订单 · 生产设备", "Pedido · Equipos de producción"),
		"SemiFinished": ("Materials", "订单 · 半成品", "Pedido · Semielaborados"),
		"OrderSpares": ("Equipment", "订单 · 备品备件", "Pedido · Refacciones"),
		"EquipmentParts": (
			"Equipment",
			"工厂运维 · 设备备件",
			"Mantenimiento y operación de planta · Refacciones para equipos",
		),
		"MaintenanceTools": (
			"Equipment",
			"工厂运维 · 维护工具",
			"Mantenimiento y operación de planta · Herramientas de mantenimiento",
		),
		"RepairMaterials": (
			"Materials",
			"工厂运维 · 维修材料",
			"Mantenimiento y operación de planta · Materiales para reparaciones",
		),
		"BuildingMaterials": (
			"Materials",
			"工厂运维 · 建筑材料",
			"Mantenimiento y operación de planta · Materiales de construcción",
		),
		"Packaging": (
			"Materials",
			"工厂运维 · 包装耗材",
			"Mantenimiento y operación de planta · Consumibles de empaque y embalaje",
		),
		"Chemicals": (
			"Materials",
			"工厂运维 · 化工材料",
			"Mantenimiento y operación de planta · Productos químicos",
		),
	},
	"Daily": {
		"OfficeIT": ("IT", "办公设备 · 电脑、打印机等", "Equipo de oficina · Cómputo e impresión"),
		"OfficeFurniture": ("Office", "办公设备 · 家具等", "Equipo de oficina · Mobiliario y otros"),
		"OfficeSupplies": ("Office", "办公耗材", "Consumibles de oficina"),
		"Stationery": ("Office", "办公文具", "Papelería"),
		"Workwear": ("Office", "劳保用品", "Artículos de protección laboral"),
		"Cleaning": ("Office", "清洁和卫生用品", "Artículos de limpieza e higiene"),
		"Safety": ("Equipment", "安全设备及个人防护装备", "Equipos de seguridad y protección personal"),
		"Facilities": ("Other", "公共设施", "Instalaciones comunes"),
	},
	# Match the existing Trade / Other purchase order classification and buyer pool.
	"Trade": {
		"TradeOrder": ("Other", "按单采购", "Compra por pedido"),
		"TradeStock": ("Other", "备货采购", "Compra para inventario"),
	},
}


def default_rules():
	return [
		dict(category=category, scope=scope, unit=unit)
		for category, scope, unit in (
			("Materials", "*", agency.CENTER),
			("Equipment", "*", agency.CENTER),
			("IT", "*", "BUCN003"),
			("Office", "MX", "BUMX009"),
			("Office", "CN", "BUCN001"),
			("Other", "*", agency.CENTER),
		)
	]


DETAILS = {key: group for rows in GOODS.values() for key, (group, _, _) in rows.items()}


def _rule_catalog(config):
	# Expand old group settings on read. Only an explicit admin save replaces them.
	rules = []
	for rule in config.get("rules", default_rules()):
		key = rule["category"]
		if key in CATEGORIES:
			rules.extend(dict(rule, category=k) for k, group in DETAILS.items() if group == key)
		else:
			rules.append(rule)
	choices = {
		kind: {
			key: dict(route=key, group=group, label=_text(zh, es)) for key, (group, zh, es) in rows.items()
		}
		for kind, rows in GOODS.items()
	}
	for key, row in choices["Production"].items():
		row["purpose"] = "Order" if key in ORDER_GOODS else "MRO"
	return dict(
		goods_choices=choices,
		rules=rules,
		categories={key: row["label"] for items in choices.values() for key, row in items.items()},
	)


def options():
	return {code: unit_name(code) for code in UNITS}


def demand_unit(state):
	"""Cost attribution includes external services; their approvals still use company scope."""
	return state.get("unit") or (state.get("service") or {}).get("request_unit")


def unit_of(doc):
	if doc.get("group_request") and doc.get("source_type") == "Manual" and doc.get("payload"):
		return json.loads(doc.payload).get("unit")


def active(user):
	return user not in ("Guest", "Administrator", None) and frappe.db.exists(
		"User", {"name": user, "user_type": "System User", "enabled": 1}
	)


def _person(user):
	return bool(active(user) and user.partition("@")[0] not in ("mes.api", "dingtalk"))


def goods_applicant():
	"""A Desk account can file a BU demand without an Employee or purchasing role."""
	return _person(frappe.session.user)


def goods_award(state):
	return bool(state.get("unit") and not state.get("service") and state.get("purchase_type") in GOODS)


@request_cache
def award_reviewers(unit):
	"""Named signatories for the requesting BU, independent of buyer and signing company."""
	from .procurement_internal_service import owners

	owner = owners().get(unit)
	candidates = [owner[0]] if owner else []
	candidates.extend(_settings().get("award", []))
	return [user for user in dict.fromkeys(candidates) if _person(user)] + ["Administrator"]


def approvers(stage, state):
	from .procurement_demand_approval import GROUP_ROLE

	if stage == "award" and goods_award(state):
		return award_reviewers(state["unit"])
	role = GROUP_ROLE if stage == "demand" else "Purchase Manager"
	return sorted(u for u in get_users_with_role(role) if active(u))


def _settings():
	return routes._flows().get(BUYERS, {}).get("Goods", {})


def eligible_buyer(user):
	return bool(
		active(user)
		and routes.buyer(user)
		and rec.can_write(user)
		and frappe.has_permission("Supplier", "read", user=user)
		and frappe.has_permission("Supplier Quotation", "read", user=user)
		and frappe.has_permission("Item", "read", user=user)
	)


def _assignable(user):
	return user.partition("@")[0] not in ("mes.api", "dingtalk") and eligible_buyer(user)


def _modes(unit):
	return MODES if unit.startswith("BUMX") else ("Local", "Self")


@frappe.whitelist(methods=["GET"])
def buyer_settings():
	_allow(frappe.session.user == "Administrator")
	config = _settings()
	candidates = set(get_users_with_role("Purchase User")) | set(get_users_with_role("Purchase Manager"))
	people = frappe.get_all(
		"User",
		filters={"name": ["in", sorted(candidates) or [""]]},
		fields=["name", "full_name"],
		order_by="full_name, name",
	)
	return dict(
		version=config.get("version", ""),
		assignments=config.get("assignments", {}),
		units=options(),
		unit_labels=unit_labels(_registry()),
		**_rule_catalog(config),
		pools=config.get("pools", {}),
		people=[u for u in people if _assignable(u.name)],
	)


@frappe.whitelist(methods=["POST"])
def save_buyers(assignments: str, version: str = ""):
	_allow(frappe.session.user == "Administrator")
	try:
		matrix = json.loads(assignments)
	except ValueError:
		matrix = None
	_check(isinstance(matrix, dict) and set(matrix) == set(TYPES))
	checked = set()
	for rows in matrix.values():
		_check(isinstance(rows, dict))
		for unit, modes in rows.items():
			_check(unit in UNITS and isinstance(modes, dict) and set(modes) <= set(_modes(unit)))
			for user in modes.values():
				_check(
					isinstance(user, str) and (user in checked or eligible_buyer(user)),
					"请选择有采购和报价权限的有效经办人",
					"Elige un comprador activo con permisos de compra y cotización",
				)
				checked.add(user)
	entry = routes.save_route(BUYERS, "Goods", {**_settings(), "assignments": matrix}, version)
	return {"version": entry["version"]}


@frappe.whitelist(methods=["POST"])
def save_rules(rules: list | str, pools: dict | str, version: str = ""):
	_allow(frappe.session.user == "Administrator")
	rules, pools = frappe.parse_json(rules), frappe.parse_json(pools)
	_check(isinstance(rules, list) and isinstance(pools, dict))
	checked = set()
	for unit, people in pools.items():
		_check(unit in UNITS and isinstance(people, list) and people)
		for user in people:
			_check(
				isinstance(user, str) and (user in checked or _assignable(user)),
				"请选择有采购和报价权限的有效经办人",
				"Elige un comprador con permisos de compra y cotización",
			)
			checked.add(user)
		_check(len(people) == len(set(people)))
	config = _settings()
	# Only a pre-upgrade settings window can still submit a complete set of broad rules.
	legacy = not any(r["category"] in DETAILS for r in config.get("rules", ()))
	seen = set()
	for rule in rules:
		_check(isinstance(rule, dict) and set(rule) <= {"category", "scope", "unit", "buyer"})
		key, scope, unit = rule.get("category"), rule.get("scope"), rule.get("unit")
		_check(all(isinstance(s, str) for s in (key, scope, unit)))
		if not seen:
			allowed = CATEGORIES if legacy and key in CATEGORIES else DETAILS
		_check(key in allowed and unit in UNITS and (scope in ("*", "MX", "CN") or scope in UNITS))
		_check(not rule.get("buyer") or rule["buyer"] in pools.get(unit, []))
		_check((key, scope) not in seen, "同一采购类别和范围不能重复", "No repitas la categoría y el ámbito")
		seen.add((key, scope))
	entry = routes.save_route(BUYERS, "Goods", {**config, "rules": rules, "pools": pools}, version)
	return {"version": entry["version"]}


def _allocation_preview(config):
	# Only configured, currently eligible people are sent to applicants.
	pools = config.get("pools", {})
	users = {user for people in pools.values() for user in people}
	names = {
		user: label
		for user, label in frappe.get_all(
			"User", filters={"name": ["in", list(users) or [""]]}, fields=["name", "full_name"], as_list=True
		)
		if _assignable(user)
	}
	return dict(
		**_rule_catalog(config),
		rules_version=config.get("version", ""),
		names=names,
		pools={unit: [user for user in people if user in names] for unit, people in pools.items()},
	)


def allocation(unit, execution, category, executing_unit, person, version, purchase_type):
	config = _settings()
	if (
		purchase_type in TYPES
		and not (category or executing_unit or person or version)
		and "rules" not in config
	):
		return None
	service = purchase_type == "Service"
	detail = None if service else GOODS[purchase_type].get(category)
	# Open dialogs from before the split still post a routing key.
	legacy = {"Production": ("Materials", "Equipment"), "Daily": ("Office", "IT", "Other")}.get(
		purchase_type, ()
	)
	_check(
		service or detail or category in legacy,
		"采购类别与采购类型不符，请重新选择",
		"La categoría no corresponde al tipo de compra. Vuelve a elegirla.",
	)
	_check(
		version == config.get("version", "") and executing_unit in UNITS,
		"请重新打开申请，确认最新分配规则",
		"Vuelve a abrir la solicitud para revisar las reglas actualizadas",
	)
	if service:
		_check(
			executing_unit != unit and execution == "Local",
			"请选择其他 BU 执行服务。",
			"Elige otra unidad para prestar el servicio.",
		)
		category = "Service"
	_check(
		person and person in config.get("pools", {}).get(executing_unit, []),
		"请选择该执行方授权的经办人",
		"Elige un comprador autorizado para esta unidad",
	)
	expected = "Self" if executing_unit == unit else "Local"
	_check(
		execution == expected
		or (execution == agency.CENTER and executing_unit == agency.CENTER and unit.startswith("BUMX"))
	)
	result = dict(category=detail[0] if detail else category, unit=executing_unit, buyer=person)
	if detail:
		result["detail"] = category
	return result


def _trade_sources(name=None, *, linked=False):
	"""Only CRM trade lines of original commercial orders visible to this requester."""
	from .purchase_payment_service import _require_fields
	from .sales_shipment_status import commercial_orders, crm_history

	child = "Sales Order Item"
	if not frappe.get_meta(child).has_field("custom_product_source"):
		return {}
	fields = {
		"item_code",
		"item_name",
		"description",
		"qty",
		"uom",
		"custom_product_source",
		"custom_crm_order_item_id",
		"custom_specifications",
		"delivered_qty",
	}
	filters = dict(
		parenttype="Sales Order", parentfield="items", docstatus=1, custom_product_source="EXTERNAL_PURCHASE"
	)
	# Only an already authorized, persisted demand can use its stored link for
	# internal validation. Browsing and new requests always use list permissions.
	if not linked:
		if not frappe.has_permission("Sales Order", "read"):
			return {}
		_require_fields("Sales Order", {"company", "custom_crm_order_no", "status", "custom_process_status"})
		_require_fields(child, fields, "Sales Order")
		names = (
			[name]
			if name
			else frappe.get_all(
				child,
				filters=filters,
				pluck="parent",
				distinct=True,
				order_by="parent desc",
				limit_page_length=0,
			)
		)
		docs = commercial_orders(names) if names else {}
		if not docs or (name and name not in docs):
			return {}
	if name:
		# Lock the header before the lines even for the first application.
		current = frappe.db.get_value(
			"Sales Order",
			name,
			[
				"name",
				"docstatus",
				"status",
				"customer",
				"custom_crm_order_id",
				"custom_process_status",
				"custom_crm_order_no",
				"company",
				"custom_factory_parent",
			],
			for_update=True,
			as_dict=True,
		)
		if not current or current.docstatus != 1 or current.custom_factory_parent:
			return {}
		current["items"] = frappe.db.get_values(
			child,
			{"parent": name, "parenttype": "Sales Order", "parentfield": "items"},
			["name", "item_code", "qty", "custom_crm_order_item_id"],
			as_dict=True,
			for_update=True,
		)
		docs = {name: current}
	history = crm_history(docs)
	orders = {
		key: dict(sales_order=key, crm_order_no=d.custom_crm_order_no, company=d.company, lines=[])
		for key, d in docs.items()
		if d.custom_crm_order_no
		and d.status not in ("Closed", "Cancelled", "Completed", "On Hold", "To Bill")
		and d.custom_process_status not in ("Rejected", "Cancelled", "MES Rejected")
		and history.get(key, {}).get("state") != "full"
	}
	if not orders:
		return {}
	if not name:
		for key, order in orders.items():
			if history.get(key, {}).get("state") == "partial":
				order["partial_dispatch"] = True
	for row in frappe.db.get_values(
		child,
		{**filters, "parent": ["in", list(orders)]},
		["parent", "name", "idx", *sorted(fields)],
		order_by="parent desc, idx asc",
		as_dict=True,
		for_update=bool(name),
	):
		if row.custom_product_source != "EXTERNAL_PURCHASE" or row.qty <= (row.delivered_qty or 0):
			continue
		# Some CRM variants only carry their colour in the sales line description.
		spec = (row.custom_specifications or "").strip()
		if not spec:
			description = quotes._specification(row.description)
			if description != row.item_name and len(description) <= 8000:
				spec = description
		orders[row.parent]["lines"].append(
			dict(
				key=row.name,
				idx=row.idx,
				item_code=row.item_code,
				item_name=row.item_name,
				specification=spec or None,
				uom=row.uom,
				crm_order_item_id=row.custom_crm_order_item_id,
				ordered_qty=row.qty,
			)
		)
	return {key: order for key, order in orders.items() if order["lines"]}


def _trade_balances(orders, *, lock=False, exclude=None):
	"""Aggregate across BUs and buyers. A returned demand must compete again on resubmission."""
	from .procurement_demand_approval import KEY, RETURNED

	if not orders:
		return
	used = defaultdict(Decimal)
	awarded = {}
	for doc in frappe.db.get_values(
		rec.REQUEST,
		{"source_type": "Manual", "source_name": ["in", list(orders)]},
		["name", "source_name", "payload", "status"],
		as_dict=True,
		order_by="name",
		for_update=lock,
	):
		if doc.name == exclude:
			continue
		state = json.loads(doc.payload)
		if (state.get(KEY) or {}).get("state") == RETURNED:
			continue
		if (state.get("allocation") or {}).get("detail") == "TradeOrder":
			for line in state["lines"]:
				used[doc.source_name, line["key"]] += Decimal(str(line["qty"]))
			if not lock and doc.status == "Ordered":
				for row in state["submission"]["snapshot"]["rows"]:
					awarded[doc.name, row["supplier_quotation_item"]] = row["key"]
	for key, order in orders.items():
		for line in order["lines"]:
			qty = used[key, line["key"]]
			line.update(
				requested_qty=float(qty), available_qty=float(max(0, Decimal(str(line["ordered_qty"])) - qty))
			)
	return awarded


def _allocate_trade_supply(rows, balance, purchases, awarded):
	"""One warehouse and SKU, in stock units. Give dedicated supply to its own line first."""
	dedicated, converted = defaultdict(float), defaultdict(float)
	incoming = visible_pending = 0
	keys = {item.name for item, _ in rows}
	for po in purchases:
		received = max(0, flt(po.received_qty)) * po.conversion_factor
		qty = po.qty * po.conversion_factor
		open_qty = (
			0 if po.status in ("Closed", "Cancelled", "Delivered", "Completed") else max(0, qty - received)
		)
		visible_pending += open_qty
		if po.status == "On Hold":
			open_qty = 0
		# A submitted award is already in the bin or on its way. Don't also deduct the request.
		key = awarded.get((po.trade_request, po.supplier_quotation_item))
		if key:
			converted[key] += min(qty, received + open_qty)
		key = key or po.sales_order_item
		if key in keys:
			dedicated[key] += open_qty
		elif not (key or po.sales_order or po.trade_request):
			incoming += open_qty
	# The bin can include an order outside the reader's scope or subcontracted supply.
	if flt(balance.ordered_qty - visible_pending, 9) > 0:
		return

	# Bin.reserved_qty includes these sales lines. Hard reservations overlap the soft ones.
	def pending(item):
		return max(0, item.qty - flt(item.delivered_qty) - flt(item.returned_qty)) * item.conversion_factor

	hard = sum(flt(i.stock_reserved_qty) for i, _ in rows)
	other = max(0, flt(balance.reserved_qty) - sum(pending(i) for i, _ in rows))
	other += sum(
		max(0, flt(balance.get(k)))
		for k in (
			"reserved_qty_for_production",
			"reserved_qty_for_sub_contract",
			"reserved_qty_for_production_plan",
		)
	)
	other = max(other, flt(balance.reserved_stock) - hard)
	stock = flt(balance.actual_qty) - hard - other
	incoming = max(0, incoming + min(0, stock))
	stock = max(0, stock)
	for item, line in rows:
		factor = item.conversion_factor
		own, inbound = flt(item.stock_reserved_qty), dedicated[item.name]
		unconverted = max(0, line["requested_qty"] * factor - converted[item.name])
		need = max(0, pending(item) - unconverted - own - inbound)
		short = max(0, need - stock - incoming)
		line.update(
			warehouse=item.warehouse,
			available_stock=flt((own + stock) / factor, 9),
			in_transit_qty=flt((inbound + incoming) / factor, 9),
			suggested_qty=min(line["available_qty"], flt(short / factor, 9)),
		)
		incoming = max(0, incoming - max(0, need - stock))
		stock = max(0, stock - need)


def _trade_supply(orders, awarded):
	"""Read-only advice. Never infer a warehouse or show a hidden balance as zero."""
	from .purchase_payment_service import can_read_fields

	lines = {l["key"]: l for o in orders.values() if not o.get("partial_dispatch") for l in o["lines"]}
	so_fields = {
		"warehouse",
		"item_code",
		"qty",
		"stock_qty",
		"conversion_factor",
		"delivered_qty",
		"returned_qty",
		"delivered_by_supplier",
		"stock_reserved_qty",
		"delivery_date",
	}
	bin_fields = {
		"warehouse",
		"item_code",
		"actual_qty",
		"ordered_qty",
		"reserved_qty",
		"reserved_stock",
		"reserved_qty_for_production",
		"reserved_qty_for_sub_contract",
		"reserved_qty_for_production_plan",
	}
	po_fields = {
		"warehouse",
		"item_code",
		"qty",
		"received_qty",
		"conversion_factor",
		"delivered_by_supplier",
		"sales_order",
		"sales_order_item",
		"supplier_quotation_item",
	}
	if not lines or not (
		can_read_fields("Sales Order Item", so_fields, "Sales Order")
		and can_read_fields("Purchase Order Item", po_fields, "Purchase Order")
		and all(
			frappe.has_permission(dt, "read") and can_read_fields(dt, fields)
			for dt, fields in (
				("Bin", bin_fields),
				("Purchase Order", {"company", "items", "status"}),
				("Warehouse", {"company", "disabled", "is_group", "is_rejected_warehouse", "warehouse_type"}),
			)
		)
	):
		return
	items = frappe.get_all(
		"Sales Order Item",
		filters={
			"parent": ["in", list(orders)],
			"parenttype": "Sales Order",
			"parentfield": "items",
			"name": ["in", list(lines)],
			"docstatus": 1,
			"delivered_by_supplier": 0,
		},
		fields=["parent", "name", *sorted(so_fields)],
		order_by="delivery_date, parent, idx",
		limit=0,
	)
	warehouses = {i.warehouse for i in items if i.warehouse}
	if not warehouses:
		return
	companies = {
		w.name: w.company
		for w in frappe.get_list(
			"Warehouse",
			filters={
				"name": ["in", list(warehouses)],
				"disabled": 0,
				"is_group": 0,
				"is_rejected_warehouse": 0,
			},
			fields=["name", "company", "warehouse_type"],
			limit=0,
		)
		if w.warehouse_type != "Transit"
	}
	groups = defaultdict(list)
	no_returns = frappe.get_cached_value(
		"Selling Settings", "Selling Settings", "dont_reserve_sales_order_qty_on_sales_return"
	)
	for i in items:
		if (
			i.warehouse in companies
			and companies[i.warehouse] == orders[i.parent]["company"]
			and i.conversion_factor > 0
			and i.stock_qty > 0
			and i.item_code == lines[i.name]["item_code"]
		):
			if not no_returns:
				i.returned_qty = 0
			groups[i.warehouse, i.item_code].append((i, lines[i.name]))
	if not groups:
		return
	filters = {"warehouse": ["in", list(companies)], "item_code": ["in", list({code for _, code in groups})]}
	bins = frappe.get_list("Bin", filters=filters, fields=sorted(bin_fields), limit=0)
	parents = {
		p.name: p
		for p in frappe.get_list(
			"Purchase Order",
			filters={
				"docstatus": 1,
				"company": ["in", list(set(companies.values()))],
				**{"items." + k: v for k, v in filters.items()},
			},
			fields=["name", "company", "status"],
			distinct=True,
			limit=0,
		)
	}
	purchases = defaultdict(list)
	if parents:
		# Trade POs link through the sourcing request, even when the original sale
		# is closed or outside the picker. Never pool that order's dedicated supply.
		trade = dict(
			frappe.db.sql(
				"""SELECT o.purchase_order, o.parent FROM `tabDLP Sourcing Order` o
			JOIN `tabDLP Sourcing Request` r ON r.name=o.parent
			WHERE o.purchase_order IN %s AND r.source_type='Manual'
			AND JSON_UNQUOTE(JSON_EXTRACT(r.payload, '$.allocation.detail'))='TradeOrder'""",
				(list(parents),),
			)
		)
		for po in frappe.get_all(
			"Purchase Order Item",
			filters={
				**filters,
				"parent": ["in", list(parents)],
				"parenttype": "Purchase Order",
				"parentfield": "items",
				"docstatus": 1,
				"delivered_by_supplier": 0,
			},
			fields=["parent", *sorted(po_fields)],
			limit=0,
		):
			if companies[po.warehouse] == parents[po.parent].company:
				po.status = parents[po.parent].status
				po.trade_request = trade.get(po.parent)
				purchases[po.warehouse, po.item_code].append(po)
	for balance in bins:
		pair = balance.warehouse, balance.item_code
		if pair in groups:
			_allocate_trade_supply(groups[pair], balance, purchases[pair], awarded)


@frappe.whitelist(methods=["GET"])
def trade_orders():
	_allow(frappe.session.user == "Administrator" or goods_applicant())
	orders = _trade_sources()
	awarded = _trade_balances(orders)
	_trade_supply(orders, awarded)
	for order in orders.values():
		for line in order["lines"]:
			line.pop("crm_order_item_id", None)
	return [order for order in orders.values() if any(line["available_qty"] for line in order["lines"])]


def trade_source(name, *, linked=False):
	name = terms.plain(name)
	_check(name, "按单采购请选择销售订单", "Elige el pedido de venta para esta compra")
	order = _trade_sources(name, linked=linked).get(name)
	_check(
		order,
		"销售订单无可申请的贸易明细或无权查看，请重新选择",
		"El pedido no tiene partidas de reventa disponibles o no tienes acceso. Elige otro.",
	)
	return order


def trade_lines(order, rows):
	# Only the original line identifier and this instalment come from the browser.
	lines = {line["key"]: line for line in order["lines"]}
	selected = []
	for row in rows:
		key = terms.plain(row.get("key"), required=True)
		line = lines.pop(key, None)
		_check(
			line and set(row) == {"key", "qty"},
			"请勾选该销售订单的贸易明细，同一行不能重复勾选",
			"Selecciona partidas de reventa de este pedido sin repetirlas.",
		)
		selected.append(dict(line, goods_type="Material", qty=row["qty"]))
	return selected


def check_trade_qty(doc, state, order=None):
	name = state["allocation"]["sales_order"]
	_check(doc.source_type == "Manual" and doc.source_name == name)
	order = order or trade_source(name, linked=True)
	_check(
		order["crm_order_no"] == state["allocation"]["crm_order_no"],
		"关联销售订单已变更，请核对原单",
		"El pedido vinculado cambió. Revisa el original.",
	)
	_trade_balances({name: order}, lock=True, exclude=doc.name)
	lines = {line["key"]: line for line in order["lines"]}
	for row in state["lines"]:
		line = lines.pop(row["key"], None)
		_check(
			line
			and line["item_code"] == row["source"]["item_code"]
			and line["uom"] == row["uom"]
			and line["crm_order_item_id"] == row["source"]["crm_order_item_id"],
			"销售订单明细已变更，请重新选择",
			"Las partidas del pedido cambiaron. Vuelve a seleccionarlas.",
		)
		_check(
			0 < row["qty"] <= line["available_qty"],
			f"销售订单第 {line['idx']} 行本次最多可申请 {line['available_qty']:g} {line['uom']}，请核对数量",
			f"Partida {line['idx']} del pedido. Puedes solicitar hasta {line['available_qty']:g} {line['uom']}.",
		)


def assignment_label(state):
	if route := state.get("allocation"):
		unit = route["unit"]
		if state.get("service"):
			return f"{_text('执行 BU', 'Unidad ejecutora')} · {unit} {unit_name(unit)}"
		label = (
			GOODS[state["purchase_type"]][route["detail"]][1:]
			if route.get("detail")
			else CATEGORIES[route["category"]]
		)
		return f"{_text(*label)} · {unit} {_text(*UNITS[unit][1:])}"


def buyer_preview():
	config = _settings()
	matrix = config.get("assignments", {})
	users = {u for rows in matrix.values() for modes in rows.values() for u in modes.values()}
	names = {
		u: label
		for u, label in frappe.get_all(
			"User", filters={"name": ["in", list(users) or [""]]}, fields=["name", "full_name"], as_list=True
		)
		if eligible_buyer(u)
	}
	reg = _registry()
	rules = reg.get("agency", {})
	return dict(
		**_allocation_preview(config),
		buyers={
			kind: {unit: {mode: names.get(u) for mode, u in modes.items()} for unit, modes in rows.items()}
			for kind, rows in matrix.items()
		},
		unit_labels=unit_labels(reg),
		agency_ready=[
			unit
			for unit, rule in rules.items()
			if rule.get("enabled") and rule["starts"] <= frappe.utils.today() and active(rule["signer"])
		],
	)


def execution_mode(unit, mode, agency_unit):
	_check(
		mode in _modes(unit) and (not agency_unit or (mode == agency.CENTER and agency_unit == unit)),
		"请选择适用的采购执行方，旧页面请先刷新",
		"Elige una modalidad válida. Actualiza la página si estaba abierta.",
	)
	return mode


def assigned_buyer(state):
	if not state.get("execution"):
		return None
	if state.get("contract"):
		return state["contract"]["by"]
	if route := state.get("allocation"):
		if route["buyer"] in _settings().get("pools", {}).get(route["unit"], []):
			return route["buyer"]
		return None
	matrix = _settings().get("assignments", {})
	return matrix.get(state["purchase_type"], {}).get(state["unit"], {}).get(state["execution"])


def require_buyer(state):
	user = assigned_buyer(state)
	_check(
		eligible_buyer(user),
		"该执行方缺少有效经办人，请联系管理员检查采购分配规则",
		"Falta un comprador autorizado para esta modalidad. Pide al administrador que lo configure en Compras.",
	)
	return user


def bind_company(doc, state, company, revision):
	"""Create native quote reservations only once the signing entity is known."""
	from . import procurement_demand_approval as demand
	from .procurement_group_dingtalk import routing_snapshot

	sub = state.get("submission") or {}
	_allow(rec.can_quote(doc, state) and routes.scope_allows(company))
	_check(
		doc.status == "Approved"
		and sub.get("submission_id") == revision
		and not doc.company
		and (state.get("decision") or {}).get("decision") == "Approve",
		"请刷新并确认选商已通过",
		"Actualiza y revisa la aprobación del proveedor",
	)
	demand.require_approved(doc, state)
	if service := state.get("service"):
		from .procurement_services import require_acceptor

		require_acceptor(service["acceptor"], company)
	agency.require_offer(doc, state)
	_check(
		sub["snapshot"] == terms.selection(doc, state) and not doc.quotes,
		"报价有变，请重新送审",
		"La cotización cambió. Solicita otra aprobación",
	)
	route = routes.assignment(company, lock=True)
	_check(
		route.get("enabled") and route.get("boss") and route.get("finance"),
		"请先启用签约公司的订单审批路线",
		"Activa la ruta de aprobación de la empresa contratante",
	)
	sub["routing"] = routing_snapshot(route, frappe.session.user)
	sub["approved_terms"] = sub["snapshot"]
	# The native order approval template requires a company for the receiving entity.
	doc.company = doc.beneficiary_company = company
	offers = {o["id"]: o for o in state["offers"]}
	for row in sub["snapshot"]["rows"]:
		offer = offers[row["id"]]
		if row.get("allocation_key"):
			offer["quoted_qty"] = row["qty"]
		quotes.quote_for(doc, row, offer)
	sub["snapshot"] = terms.selection(doc, state)
	quotes.approve_quotes(doc, sub["snapshot"])
	state["contract"] = dict(company=company, at=now(), by=frappe.session.user)
