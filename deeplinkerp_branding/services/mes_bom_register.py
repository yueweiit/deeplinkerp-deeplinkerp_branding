"""ERP-only archive of published MES recipes. No fallback to historical ERP BOMs."""

import json
from decimal import Decimal

import frappe
from frappe import _

from ..deeplinkerp_branding.doctype.mes_bom_registration.mes_bom_registration import register_action
from .inventory_detail_service import _require_company_permission
from .inventory_quick_lookup import COMPANY
from .mes_bom_product_view import product_detail, product_list
from .mes_bom_rules import product_materials, recipe_signature, resolve
from .mes_bom_source_reader import read_source

REGISTER = "MES BOM Registration"
SOURCE = "MES BOM Source Draft"
PAGE = "mes-bom-register"


def product_source_visible(user=None, company=COMPANY):
	"""A product snapshot is a whole recipe, not a permission-filtered native BOM."""
	from frappe.permissions import get_allowed_docs_for_doctype, get_role_permissions, get_user_permissions

	user = user or frappe.session.user
	read = get_role_permissions("BOM", user=user)
	if not read.get("read") or "read" in read.get("if_owner", {}):
		return False
	if not frappe.has_permission("Company", "read", doc=company, user=user):
		return False
	rights = get_user_permissions(user)
	if not rights:
		return True
	bom = frappe.get_meta("BOM")
	metas = [bom, *(frappe.get_meta(f.options) for f in bom.get_table_fields())]
	for meta in metas:
		# A restriction can apply to the BOM as a whole or to one of its child tables.
		linked = {"BOM", "Company", meta.name} | {
			f.options for f in meta.get_link_fields() if not f.ignore_user_permissions
		}
		for dt in linked.intersection(rights):
			for scope in {"BOM", meta.name}:
				allowed = get_allowed_docs_for_doctype(rights[dt], scope)
				if allowed and (dt != "Company" or company not in allowed):
					return False
	return True


def source_query_condition(user=None):
	return "" if product_source_visible(user) else "1=0"


def registration_query(user=None):
	# A factory can see its own operation records without opening the shared catalog.
	clauses = []
	if product_source_visible(user):
		clauses.append("`tabMES BOM Registration`.company = " + frappe.db.escape(COMPANY))
	if product_source_visible(user, "YW MOLDES"):
		clauses.append(
			"(`tabMES BOM Registration`.company = 'YW MOLDES' AND LEFT(`tabMES BOM Registration`.scope_key, 6) = 'stage-')"
		)
	return "(" + " OR ".join(clauses) + ")" if clauses else "1=0"


def source_document_permission(doc, user=None, ptype=None):
	if doc.doctype == REGISTER and str(doc.scope_key).startswith("stage-"):
		return doc.company in (COMPANY, "YW MOLDES") and product_source_visible(user, doc.company)
	return doc.company == COMPANY and product_source_visible(user)


def access(action="read"):
	_require_company_permission(COMPANY)
	if (
		not product_source_visible()
		or not frappe.has_permission(REGISTER, "read")
		or not frappe.has_permission("BOM", action)
	):
		frappe.throw(_("没有物料清单建档权限。"), frappe.PermissionError)


def index(product=""):
	filters = {"company": COMPANY, "current_source": 1}
	if product:
		filters["product"] = product
	rows = frappe.get_list(
		SOURCE,
		filters=filters,
		fields=["name", "payload", "matched_outputs"],
		order_by="product asc, route_code asc, source_bom asc",
		limit_page_length=0,
	)
	return {s["id"]: s for r in rows for s in json.loads(r.payload)}


def can_read_product_view(product):
	frappe.has_permission("BOM", "read", throw=True)
	company = frappe.defaults.get_user_default("Company")
	if (not product and company and company != COMPANY) or not product_source_visible():
		return False
	return bool(frappe.has_permission(SOURCE, "read"))


@frappe.whitelist(methods=["GET"])
def browse(product: str = "", bill: str = "", article: str = "") -> dict:
	"""Return only the catalog, or the selected product and bill. Never return native filing data."""
	if not can_read_product_view(product):
		return {"native_list": True}
	sources = list(index(product).values())
	if any("steps" not in s for s in sources if s["route"]):
		return {"pending_refresh": True}
	if not product:
		return {"products": product_list(sources)}
	return product_detail(sources, bill, article)


@frappe.whitelist(methods=["GET"])
def product_bom(product: str = "", route: str = "", article: str = "", with_products: int = 0) -> dict:
	"""Previous aggregate read contract. Cached Desk clients can finish an open session."""
	if not can_read_product_view(product):
		return {"native_list": True}
	sources = list(index("" if with_products else product).values())
	products = {}
	if with_products or not product:
		for source in sources:
			products.setdefault(source["product"], {k: source[k] for k in ("product", "zh", "es")})
		product = product or next(iter(products), "")
		sources = [s for s in sources if s["product"] == product]
	matching = [
		s for s in sources if (not route or s["route"] == route) and (not article or article in s["articles"])
	]
	if len({s["draft_key"] for s in matching}) > 1:
		if str(frappe.local.lang or "").startswith("es"):
			frappe.throw(
				_("Hay varias listas publicadas. Actualiza la página y selecciona una lista de materiales.")
			)
		frappe.throw(_("有多份已发布清单。请刷新页面，再选择一份物料清单。"))
	return dict(
		company=COMPANY,
		product=product,
		products=list(products.values()),
		**product_materials(matching, route, article),
	)


def read_items(codes):
	items = {}
	codes = sorted(set(codes) - {""})
	for start in range(0, len(codes), 400):
		part = codes[start : start + 400]
		rows = frappe.get_list(
			"Item",
			filters={"name": ["in", part], "disabled": 0, "is_stock_item": 1, "has_variants": 0},
			fields=["name", "item_name", "stock_uom", "end_of_life", "default_bom"],
			limit_page_length=0,
		)
		today = frappe.utils.today()
		defaults = {r.default_bom for r in rows if r.default_bom}
		phantoms = (
			set(
				frappe.get_all(
					"BOM", filters={"name": ["in", list(defaults)], "is_phantom_bom": 1}, pluck="name"
				)
			)
			if defaults
			else set()
		)
		batch = {
			r.name: dict(r, conversions=[])
			for r in rows
			if r.default_bom not in phantoms
			and (not r.end_of_life or str(r.end_of_life).startswith("0000") or str(r.end_of_life) > today)
		}
		if not batch:
			continue
		whole = set(
			frappe.get_all(
				"UOM",
				filters={
					"name": ["in", list({r["stock_uom"] for r in batch.values()})],
					"must_be_whole_number": 1,
				},
				pluck="name",
			)
		)
		for r in batch.values():
			r["whole"] = r["stock_uom"] in whole
		for row in frappe.get_all(
			"UOM Conversion Detail",
			filters={"parenttype": "Item", "parentfield": "uoms", "parent": ["in", list(batch)]},
			fields=["parent", "uom", "conversion_factor"],
		):
			batch[row.parent]["conversions"].append((row.uom, row.conversion_factor))
		items.update(batch)
	return items


def source_for(source, article=None):
	doc = frappe.get_doc(SOURCE, source.split(".", 1)[0])
	doc.check_permission("read")
	entry = (
		next((s for s in json.loads(doc.payload) if s["id"] == source), None)
		if doc.company == COMPANY and doc.current_source
		else None
	)
	if not entry or (article is not None and article not in entry["articles"]):
		frappe.throw(_("该成品不在此 MES 清单的适用范围内。"))
	return entry


def source_header(s):
	return {
		k: s[k]
		for k in (
			"id",
			"draft_key",
			"product",
			"zh",
			"es",
			"bom",
			"version",
			"route",
			"route_name",
			"output",
			"shared",
		)
	}


@frappe.whitelist()
def catalog():
	access()
	return [
		dict(source_header(s), count=len(s["articles"]), variants=len(s["recipes"]), matched=s["matched"])
		for s in index().values()
	]


@frappe.whitelist()
def articles(source: str):
	access()
	s = source_for(source)
	records = {
		r.name: r.erp_bom
		for r in frappe.get_list(
			REGISTER,
			filters={
				"source_bom": s["bom"],
				"route_code": s["route"],
				"product": s["product"],
				"company": COMPANY,
			},
			fields=["name", "erp_bom"],
			limit_page_length=0,
		)
	}
	codes = set(s["articles"]) | {r[0] for recipe in s["recipes"].values() for r in recipe}
	items = read_items(codes)
	states = {k: resolve(s, k, items) for k in s["articles"]}
	return [
		dict(
			article=k,
			model=v["model"],
			color=v["color"],
			color_es=v["color_es"],
			state="filed" if states[k]["key"] in records else "review" if states[k]["issues"] else "ready",
		)
		for k, v in s["articles"].items()
	]


@frappe.whitelist()
def files(search: str = "", start: int | str = 0):
	access()
	start = max(0, frappe.utils.cint(start))
	pattern = "%" + str(search or "")[:120] + "%"
	rows = frappe.get_list(
		REGISTER,
		filters={"company": COMPANY},
		or_filters={
			k: ["like", pattern] for k in ("source_bom", "article", "product", "erp_bom", "target_item")
		}
		if search
		else {},
		fields=[
			"name",
			"product",
			"source_bom",
			"article",
			"mes_version",
			"route_code",
			"erp_bom",
			"target_item",
		],
		order_by="creation desc",
		start=start,
		limit_page_length=51,
	)
	visible = (
		{
			b.name: int(b.docstatus)
			for b in frappe.get_list(
				"BOM",
				filters={"name": ["in", [r.erp_bom for r in rows if r.erp_bom]]},
				fields=["name", "docstatus"],
				limit_page_length=0,
			)
		}
		if rows
		else {}
	)
	return dict(
		more=len(rows) > 50,
		rows=[dict(r, status=visible[r.erp_bom]) for r in rows[:50] if r.erp_bom in visible],
	)


def picks_for(s, article, picks=None):
	picks = frappe.parse_json(picks) if picks else {}
	if not isinstance(picks, dict) or set(picks) - {"parent", "items"}:
		frappe.throw(_("请重新选择 ERP 物料。"))
	recipe = s["recipes"].get(s["articles"][article]["recipe"], [])
	codes = {r[0] for r in recipe}
	overrides = picks.get("items", {})
	if (
		not isinstance(overrides, dict)
		or set(overrides) - codes
		or any(not isinstance(v, str) or not v.strip() or len(v) > 140 for v in overrides.values())
		or not isinstance(picks.get("parent", ""), str)
		or len(picks.get("parent", "")) > 140
	):
		frappe.throw(_("请重新选择 ERP 物料。"))
	return picks, codes | {article, picks.get("parent", ""), *overrides.values()}


def registration(key, lock=False):
	if not frappe.db.get_value(REGISTER, key, "name", for_update=lock):
		return None, None
	record = frappe.get_doc(REGISTER, key, for_update=lock)
	record.check_permission("read")
	bom = frappe.get_doc("BOM", record.erp_bom)
	bom.check_permission("read")
	return record, bom


@frappe.whitelist()
def detail(source: str, article: str, picks: str | dict | None = None):
	access()
	s = source_for(source, article)
	picks, codes = picks_for(s, article, picks)
	data = resolve(s, article, read_items(codes), picks)
	record, doc = registration(data["key"])
	if record:
		picks, codes = picks_for(s, article, record.mapping)
		current = resolve(s, article, read_items(codes), picks)
		if not record.approved_recipe:
			frappe.throw(_("草稿已变更，请重新核对。"))
		data = json.loads(record.approved_recipe)
		if data["preview"] != current["preview"] or current["issues"]:
			for code in {data["parent"], *data["quantities"]}:
				frappe.get_doc("Item", code).check_permission("read")
			data["issues"] = ["mapping_changed"]
	return dict(
		data,
		doc=doc.name if doc else None,
		status=int(doc.docstatus) if doc else None,
		article=article,
		info=s["articles"][article],
		source=source_header(s),
		can_create=frappe.has_permission("BOM", "create"),
		can_submit=frappe.has_permission("BOM", "submit"),
	)


def assert_published(s, article, data):
	v = read_source("verify", article, s["product"], s["bom"], s["route"], data["parent"])
	if v and v.get("version") == s["version"] and v["id"] == s["route"] and v["bom"] == s["bom"]:
		lines = [[c["code"], c["name"], c["quantity"], c["unit"]] for c in v["components"]]
		if recipe_signature(v["output_qty"], lines, v["unit"]) == data["signature"]:
			return
	frappe.throw(_("MES 已发布版本或用料已变更，请刷新来源目录后重试。"))


@frappe.whitelist(methods=["POST"])
def create_draft(source: str, article: str, preview: str | dict | list, picks: str | dict | None = None):
	access("create")
	frappe.db.get_value(SOURCE, source.split(".", 1)[0], "name", for_update=True)
	s = source_for(source, article)
	picks, codes = picks_for(s, article, picks)
	data = resolve(s, article, read_items(codes), picks)
	if data["preview"] != preview:
		frappe.throw(_("草稿已变更，请重新核对。"))
	existing, bom = registration(data["key"], lock=True)
	if existing:
		if (
			not existing.approved_recipe
			or json.loads(existing.mapping) != picks
			or json.loads(existing.approved_recipe)["preview"] != preview
		):
			frappe.throw(_("草稿已变更，请重新核对。"))
		if bom.docstatus == 0:
			verify_draft(bom, data)
		return existing.erp_bom
	if data["issues"]:
		frappe.throw(_("请先核对成品、用料和单位。"))
	target = data["parent"]
	frappe.db.get_value("Item", target, "name", for_update=True)
	if (target != article and frappe.db.exists("Item", article)) or frappe.db.get_value(
		REGISTER, {"target_item": target, "article": ["!=", article]}, "name", for_update=True
	):
		frappe.throw(_("该成品已有其他编码对应，请重新核对。"))
	assert_published(s, article, data)
	return insert_draft(s, article, data, picks)


def insert_draft(s, article, data, picks, *, company=COMPANY):
	# The unique deterministic registry row is inserted first, in the same transaction as the BOM.
	token = register_action.set(data["key"])
	try:
		record = frappe.get_doc(
			doctype=REGISTER,
			scope_key=data["key"],
			company=company,
			product=s["product"],
			source_bom=s["bom"],
			mes_version=s["version"],
			article=article,
			route_code=s["route"],
			target_item=data["parent"],
			mapping=json.dumps(picks, ensure_ascii=False),
			approved_recipe=json.dumps(data, ensure_ascii=False),
		)
		record.insert()
		doc = frappe.new_doc("BOM")
		doc.update(
			dict(
				company=company,
				item=data["parent"],
				quantity=data["output"],
				is_default=0,
				is_active=0,
				rm_cost_as_per="Valuation Rate",
				set_rate_of_sub_assembly_item_based_on_bom=0,
			)
		)
		if data.get("stage"):
			doc.currency = frappe.get_cached_value("Company", company, "default_currency")
			doc.conversion_rate = 1
		units = {r["target"]: r["stock_uom"] for r in data["lines"]}
		for code, qty in data["quantities"].items():
			doc.append(
				"items",
				dict(
					item_code=code,
					qty=qty,
					stock_uom=units[code],
					uom=units[code],
					conversion_factor=1,
					do_not_explode=1,
				),
			)
		doc.insert()
		verify_draft(doc.reload(), data)
		record.erp_bom = doc.name
		record.save()
		return doc.name
	finally:
		register_action.reset(token)


def verify_draft(doc, data, *, active=False):
	actual = {r.item_code: Decimal(str(r.stock_qty)) for r in doc.items}
	units = {r["target"]: r["stock_uom"] for r in data["lines"]}
	if (
		doc.docstatus != int(active)
		or bool(doc.is_active) != active
		or doc.is_default
		or doc.item != data["parent"]
		or doc.uom != data["parent_unit"]
		or Decimal(str(doc.quantity)) != Decimal(data["output"])
		or len(doc.items) != len(actual)
		or actual != {k: Decimal(v) for k, v in data["quantities"].items()}
		or any(
			r.bom_no
			or not r.do_not_explode
			or r.uom != units.get(r.item_code)
			or r.stock_uom != r.uom
			or r.conversion_factor != 1
			or Decimal(str(r.qty)) != actual[r.item_code]
			for r in doc.items
		)
	):
		frappe.throw(_("ERP 草稿与 MES 用料不一致，未执行操作。"))


def impact_for(doc):
	item = frappe.get_doc("Item", doc.item)
	item.check_permission("read")
	old = item.default_bom or ""
	base = dict(
		can_switch=bool(doc.has_permission("submit") and item.has_permission("write") and safe_owner(item)),
		orders_visible=bool(frappe.has_permission("Work Order", "read", throw=False)),
		plans_visible=bool(frappe.has_permission("Production Plan", "read", throw=False)),
	)
	if not old:
		return dict(base, old="", parents=[], open_orders=[], history=0, plans=[])
	old_bom = frappe.get_doc("BOM", old)
	old_bom.check_permission("read")
	base["can_switch"] = base["can_switch"] and old_bom.has_permission("write")
	parent_ids = frappe.get_all("BOM Item", filters={"parenttype": "BOM", "bom_no": old}, pluck="parent")
	parents = (
		frappe.get_list("BOM", filters={"name": ["in", parent_ids]}, pluck="name", limit_page_length=0)
		if parent_ids
		else []
	)
	orders = (
		frappe.get_list(
			"Work Order",
			filters={"bom_no": old, "company": COMPANY},
			fields=["name", "docstatus"],
			limit_page_length=0,
		)
		if frappe.has_permission("Work Order", "read")
		else []
	)
	plans = frappe.get_all(
		"Production Plan Item", filters={"parenttype": "Production Plan", "bom_no": old}, pluck="parent"
	)
	plans += frappe.get_all(
		"Production Plan Sub Assembly Item",
		filters={"parenttype": "Production Plan", "bom_no": old},
		pluck="parent",
	)
	visible = (
		frappe.get_list(
			"Production Plan",
			filters={"name": ["in", plans], "company": COMPANY},
			pluck="name",
			limit_page_length=0,
		)
		if plans and frappe.has_permission("Production Plan", "read", throw=False)
		else []
	)
	return dict(
		base,
		old=old,
		parents=parents,
		open_orders=[r.name for r in orders if not r.docstatus],
		history=sum(bool(r.docstatus) for r in orders),
		plans=visible,
	)


@frappe.whitelist()
def impact(source: str, article: str):
	data = detail(source, article)
	if not data["doc"]:
		return None
	info = impact_for(frappe.get_doc("BOM", data["doc"]))
	allowed = _visible_refs(info)
	return dict(
		info,
		queued=[
			r
			for r in frappe.parse_json(frappe.db.get_value(REGISTER, data["key"], "review_refs") or "[]")
			if tuple(r) in allowed
		],
	)


def _visible_refs(refs):
	return (
		{("BOM", n) for n in refs["parents"]}
		| {("Work Order", n) for n in refs["open_orders"]}
		| {("Production Plan", n) for n in refs["plans"]}
	)


@frappe.whitelist(methods=["POST"])
def review_refs(source: str, article: str, old: str, selection: str | dict | list):
	access("write")
	data = detail(source, article)
	if not data["doc"]:
		frappe.throw(_("请先核对成品、用料和单位。"))
	doc = frappe.get_doc("BOM", data["doc"])
	doc.check_permission("write")
	refs = impact_for(doc)
	selected = frappe.parse_json(selection)
	allowed = _visible_refs(refs)
	if (
		old != refs["old"]
		or not isinstance(selected, list)
		or any(
			not isinstance(r, list)
			or len(r) != 2
			or not all(isinstance(v, str) for v in r)
			or tuple(r) not in allowed
			for r in selected
		)
	):
		frappe.throw(_("默认清单已变更，请重新核对。"))
	record = frappe.get_doc(REGISTER, data["key"], for_update=True)
	record.check_permission("write")
	hidden = [r for r in frappe.parse_json(record.review_refs or "[]") if tuple(r) not in allowed]
	record.db_set("review_refs", json.dumps(hidden + selected, ensure_ascii=False))


@frappe.whitelist(methods=["POST"])
def activate(
	source: str, article: str, expected_old: str | dict, expected_doc: str | dict, preview: str | dict | list
):
	access("submit")
	data = detail(source, article)
	if not data["doc"] or data["doc"] != expected_doc or data["issues"] or data["preview"] != preview:
		frappe.throw(_("草稿已变更，请重新核对。"))
	doc = frappe.get_doc("BOM", data["doc"], for_update=True)
	doc.check_permission("submit")
	item = frappe.get_doc("Item", doc.item, for_update=True)
	item.check_permission("write")
	if not safe_owner(item):
		frappe.throw(_("默认 BOM 对所有公司生效，此物料的公司归属待核对。"))
	if (item.default_bom or "") != expected_old:
		frappe.throw(_("默认清单已变更，请重新核对。"))
	# The native default flag is global by item. Never unset flags in another company.
	defaults = frappe.get_all(
		"BOM", filters={"item": doc.item, "is_default": 1}, fields=["name", "company", "docstatus"]
	)
	if any(d.company != COMPANY or d.name != expected_old or d.docstatus != 1 for d in defaults):
		frappe.throw(_("该成品存在其他默认清单，请先核对。"))
	if expected_old:
		old = frappe.get_doc("BOM", expected_old)
		old.check_permission("write")
		if old.company != COMPANY or old.item != doc.item:
			frappe.throw(_("该成品存在其他默认清单，请先核对。"))
	verify_draft(doc, data)
	assert_published(source_for(source, article), article, data)
	token = register_action.set(data["key"])
	try:
		doc.is_active = doc.is_default = 1
		doc.submit()
	finally:
		register_action.reset(token)
	return doc.name


def guard_bom(doc, method=None):
	key = frappe.db.get_value(REGISTER, {"erp_bom": doc.name}, "name")
	if key and register_action.get() != key:
		frappe.throw(_("请通过 MES 物料清单建档操作。"), frappe.PermissionError)


def safe_owner(item):
	# Item.default_bom is global. Do not infer exclusive ownership from a single warehouse.
	if item.get("custom_overseas_business_entity") != COMPANY or any(
		r.company and r.company != COMPANY for r in item.get("item_defaults", [])
	):
		return False
	for dt, field in (
		("BOM", "item"),
		("Stock Ledger Entry", "item_code"),
		("Work Order", "production_item"),
	):
		if frappe.db.exists(dt, {field: item.name, "company": ["!=", COMPANY]}):
			return False
	return True
