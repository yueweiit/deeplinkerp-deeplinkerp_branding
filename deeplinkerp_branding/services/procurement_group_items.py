"""Purchasing confirms existing goods or issues an ordinary FL number in the same transaction."""

from html import escape

import frappe
from frappe.database.query import Engine
from frappe.permissions import get_user_permissions
from frappe.query_builder import Case

from . import procurement_group_routes as routes
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .inventory_detail_service import get_category_definition
from .procurement_source_kind import item_suggestion
from .purchase_order_scope import TRADE_GROUPS
from .purchase_repost_boundary import procurement_entry
from .purchase_source_service import _native

SERIES = "DLP-GROUP-MATERIAL-FL"


def _catalogue_query(goods_type, fields):
	item = frappe.qb.DocType("Item")
	# A requisitioner without Item desk access may look up these identification fields.
	# Keep the same document and item-group restrictions that apply to native links.
	native_access = frappe.has_permission("Item", "select", throw=False) or frappe.has_permission(
		"Item", "read", throw=False
	)
	engine = Engine()
	query = engine.get_query(
		"Item",
		fields=fields,
		filters={"disabled": 0, "is_purchase_item": 1, "has_variants": 0},
		ignore_permissions=not native_access,
	)
	if not native_access:
		for condition in (
			*engine.get_user_permission_conditions("Item", item),
			*engine.get_permission_query_conditions("Item"),
		):
			query = query.where(condition)

	root = get_category_definition("mold")["root_item_group"]
	group = frappe.qb.DocType("Item Group")
	bounds = frappe.db.get_value("Item Group", root, ["lft", "rgt"])
	mould_groups = (
		frappe.qb.from_(group).select(group.name).where((group.lft >= bounds[0]) & (group.rgt <= bounds[1]))
		if bounds
		else [root]
	)
	query = query.where(
		item.item_group.isin(mould_groups) if goods_type == "Mould" else item.item_group.notin(mould_groups)
	)
	return query.where((item.is_stock_item == 1) | (item.is_fixed_asset == 1))


def _purchase_hint(group, name, mould):
	"""Use catalogue hints for the form only. A shared supply may serve several purposes."""
	key = (group or "").split(" ", 1)[0].upper()
	if mould:
		return dict(suggested_type="Production", suggested_category="Tooling")
	if key in TRADE_GROUPS:
		return dict(suggested_type="Trade")
	if key == "IT":
		return dict(suggested_type="Daily", suggested_category="OfficeIT")
	kind = item_suggestion(group, name)
	detail = (
		{"YL": "Raw", "GJ": "MaintenanceTools", "MJ": "Tooling"}.get(key) if kind == "Production" else None
	)
	return dict(suggested_type=kind, suggested_category=detail)


@frappe.whitelist(methods=["GET", "POST"])
def search_goods(txt: str, goods_type: str = "Material", exact_field: str | None = None):
	"""Return selectable goods, or at most two exact matches so the form can detect ambiguous names."""
	if not (routes.staff() or (routes.buyer() and rec.can_write())):
		terms.denied()
	term = (txt or "").strip()
	if (
		not term
		or len(term) > 140
		or goods_type not in ("Material", "Mould")
		or exact_field not in (None, "item_name", "item_code")
	):
		return []
	item = frappe.qb.DocType("Item")
	fields = ["name", "item_name", "stock_uom", "item_group"]
	if frappe.get_meta("Item").has_field("custom_specifications"):
		fields.append("custom_specifications")
	query = _catalogue_query(goods_type, fields)
	if exact_field:
		column = item.name if exact_field == "item_code" else item.item_name
		rows = query.where(column == term).limit(2).run(as_dict=True)
	else:
		literal = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
		contains, prefix = "%" + literal + "%", literal + "%"
		rank = (
			Case()
			.when(item.name == term, 0)
			.when(item.item_name == term, 1)
			.when(item.name.like(prefix), 2)
			.when(item.item_name.like(prefix), 3)
			.else_(4)
		)
		rows = (
			query.where(item.name.like(contains) | item.item_name.like(contains))
			.orderby(rank, item.name)
			.limit(20)
			.run(as_dict=True)
		)
	return [
		{
			"value": r.name,
			"label": escape(r.name),
			"item_name": r.item_name,
			"stock_uom": r.stock_uom,
			"specification": r.get("custom_specifications"),
			**_purchase_hint(r.get("item_group"), r.item_name, goods_type == "Mould"),
			"description": escape(
				" · ".join(value for value in [r.item_name, r.get("custom_specifications")] if value)
			),
		}
		for r in rows
	]


def link_catalogue_goods(lines):
	"""Resolve submitted codes using the same visible goods as the picker; retain the typed source."""
	item = frappe.qb.DocType("Item")
	for kind in ("Material", "Mould"):
		requested = [
			line
			for line in lines
			if line["goods_type"] == kind
			and line["source"].get("item_code")
			and not (line.get("item_code") and line.get("item_name"))
		]
		if not requested:
			continue
		codes = {line["source"]["item_code"] for line in requested}
		matches = _catalogue_query(kind, ["name", "item_name"]).where(item.name.isin(codes)).run(as_dict=True)
		by_code = {m.name.casefold(): m for m in matches}
		for line in requested:
			match = by_code.get(line["source"]["item_code"].casefold())
			if match:
				line["item_code"] = match.name
				line["item_name"] = line["item_name"] or match.item_name


def _next_number(lock=False):
	if lock:
		frappe.db.sql(
			"insert into tabSeries (name, current) values (%s, 0) on duplicate key update current=current",
			SERIES,
		)
	current = frappe.db.sql(
		"select current from tabSeries where name=%s" + (" for update" if lock else ""), SERIES
	)
	latest = frappe.db.sql(
		"select name from tabItem where name between 'FL000000' and 'FL999999' and name regexp '^FL[0-9]{6}$' order by name desc limit 1"
		+ (" for update" if lock else "")
	)
	n = max(int(current[0][0]) if current else 0, int(latest[0][0][2:]) if latest else 0) + 1
	if n > 999999:
		terms.fail("The six-digit FL series is exhausted.")
	return n


def _mould_group(group):
	root = get_category_definition("mold")["root_item_group"]
	if group == root:
		return True
	bounds = frappe.db.get_value("Item Group", root, ["lft", "rgt"])
	node = frappe.db.get_value("Item Group", group, ["lft", "rgt"]) if bounds else None
	return bool(node and bounds[0] <= node[0] <= node[1] <= bounds[1])


def validate_goods(line):
	if not line.get("item_code"):
		terms.fail("Purchasing must confirm every missing item code before approval.")
	item = _native("Item", line["item_code"])
	if (not item.is_stock_item and not item.is_fixed_asset) or (
		_mould_group(item.item_group) != (line["goods_type"] == "Mould")
	):
		terms.fail("Choose a physical item in the matching material or mould group.")
	if line["goods_type"] == "Mould" and line["source"]["item_code"] != item.name:
		terms.fail("Confirm the exact existing mould application number.")
	terms.item_terms(line)


def _working_line(name, line_key, write=False):
	doc, state = rec.load_request(name, write=write, quote=True)
	if (
		state.get("service")
		or not doc.group_request
		or doc.status not in ("Sourcing", "Rejected")
		or not rec.can_write()
	):
		terms.denied()
	if not write:
		rec.require_write_scope(doc, state)
	return doc, state, terms.by_key(state["lines"], "key", line_key)


@frappe.whitelist(methods=["GET", "POST"])
def suggest(name: str, line_key: str):
	_doc, _state, line = _working_line(name, line_key)
	requested = line["source"]["item_code"]
	matches = []
	if line["item_name"]:
		matches = frappe.get_list(
			"Item",
			filters={"item_name": line["item_name"], "disabled": 0, "is_purchase_item": 1},
			fields=["name", "item_name", "stock_uom"],
			limit_page_length=12,
		)
	from .procurement_sourcing_bulk import material_defaults

	previous = material_defaults(line)
	if previous:
		matches = [{"name": code} for code in previous] + [m for m in matches if m.name not in previous]
	if (
		requested
		and frappe.db.exists("Item", requested)
		and frappe.has_permission("Item", "read", doc=requested)
	):
		matches.insert(0, {"name": requested})
	return {
		"matches": matches,
		"can_remember": previous is not None,
		"ambiguous": len(previous or []) > 1,
		"proposed": requested if line["goods_type"] == "Mould" else f"FL{_next_number():06d}",
		"goods_type": line["goods_type"],
		"uom": line["uom"],
		"item_name": line["item_name"],
		"specification": line["specification"],
	}


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def confirm(name: str, line_key: str, mode: str, code: str, item_group: str | None = None, remember: int = 1):
	doc, state, line = _working_line(name, line_key, write=True)
	code = terms.plain(code, required=True)
	if line.get("item_code"):
		if line["item_code"] != code:
			terms.fail("This line already has a confirmed item.")
		validate_goods(line)
		return read.detail(doc, state)
	if mode == "new" and line["goods_type"] != "Mould":
		from .procurement_sourcing_bulk import _group_identities, _identity, material_defaults

		if _identity(line) in _group_identities([line]) or material_defaults(line):
			terms.fail("This material already exists. Choose an existing item code.")
	from . import procurement_demand_approval as demand

	# Only creating the missing code for the exact approved line is administrative.
	keep_review = (
		mode == "new"
		and state.get("unit")
		and state.get(demand.KEY)
		and not line["source"].get("item_code")
		and demand.approved(doc, state)
	)
	apply_code(line, mode, code, item_group)
	if mode == "existing" and remember == 1:
		from .procurement_sourcing_bulk import remember_material

		remember_material(state, line)
	if keep_review:
		state[demand.KEY]["basis"] = demand.basis(doc, state)
	else:
		demand.refresh_review(doc, state)
	if doc.eligible:
		rec.reopen(doc, state)
	state["participants"] = sorted({*state["participants"], frappe.session.user})
	rec.persist_user_terms(doc, state, "confirm_item", line_key=line_key, item_code=code, mode=mode)
	return read.detail(doc, state)


def apply_code(line, mode, code, item_group, *, historical_fl=False):
	if mode == "existing":
		line["item_code"] = _native("Item", code).name
	elif mode == "new":
		group = _native("Item Group", terms.plain(item_group, required=True))
		if _mould_group(group.name) != (line["goods_type"] == "Mould"):
			terms.fail("Choose a matching material or mould group.")
		if line["goods_type"] == "Mould":
			if code != line["source"]["item_code"] or code.upper().startswith("FL"):
				terms.fail("Confirm the exact existing mould application number.")
		elif historical_fl:
			# The verified OA and shipment already own this number. Do not consume a new one.
			if code != line["source"]["item_code"] or not group.name.startswith("FL "):
				terms.fail("Choose a matching material or mould group.")
			frappe.has_permission("Item", "create", throw=True)
		else:
			n = _next_number(lock=True)
			if code != f"FL{n:06d}":
				terms.fail("The suggested FL code has changed. Review the new suggestion.")
			frappe.db.sql("update tabSeries set current=%s where name=%s", (n, SERIES))
		if frappe.db.exists("Item", code):
			terms.fail("This code already exists. Review the item and select it explicitly.")
		allowed = get_user_permissions(frappe.session.user).get("UOM", [])
		if allowed and line["uom"] not in {r.doc for r in allowed}:
			terms.denied()
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": line["item_name"] or code,
				"description": line["specification"] or line["item_name"] or code,
				"is_stock_item": 1,
				"is_purchase_item": 1,
				"item_group": group.name,
				"stock_uom": line["uom"],
			}
		)
		if (
			line["specification"]
			and len(line["specification"]) <= 140
			and item.meta.has_field("custom_specifications")
		):
			item.custom_specifications = line["specification"]
		item.insert(ignore_permissions=not historical_fl)
		if item.name != code:
			terms.fail("The ERP naming rule changed the confirmed code.")
		line["item_code"] = code
	else:
		terms.fail("Choose an existing item or explicitly confirm creation.")
	validate_goods(line)
