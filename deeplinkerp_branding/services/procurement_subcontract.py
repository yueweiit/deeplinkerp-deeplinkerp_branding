"""Operate on the ERPNext subcontracting chain. No second inventory or AP ledger."""

import json
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt

from . import material_request_workspace as requests
from . import mes_bom_register as register
from . import procurement_sourcing_record as rec
from . import procurement_stage_bom as stages
from . import procurement_subcontract_control as control
from .procurement_sourcing_terms import plain
from .procurement_subcontract_control import BATCH, ORDER, PI, PO, PR, RECEIPT, check, get_order
from .purchase_payment_service import _RecordReader, can_read_fields, order_execution_reason
from .purchase_repost_boundary import procurement_entry
from .purchase_reversal_progress import projection

MOVEMENT = "Stock Entry"
ACTIONS = {
	"send": MOVEMENT,
	"recall": MOVEMENT,
	"receive": RECEIPT,
	"return": RECEIPT,
	"service": PR,
	"invoice": PI,
}


def _read(dt, name, *, lock=False):
	doc = frappe.get_doc(dt, plain(name, required=True), for_update=lock)
	doc.check_permission("read")
	if doc.get("company"):
		frappe.get_doc("Company", doc.company).check_permission("read")
	return doc


def purchase(name, lock=False):
	po = _read(PO, name, lock=lock)
	_require_open(po)
	check(
		po.is_subcontracted and not po.is_old_subcontracting_flow and po.supplier_warehouse,
		"Select a submitted subcontract purchase order with a supplier warehouse.",
	)
	check(
		po.currency == frappe.get_cached_value("Company", po.company, "default_currency")
		and control.close(po.conversion_rate, 1),
		"Use a processing order in the factory currency.",
	)
	return po


def _require_open(po, allow_completed=False):
	reason = order_execution_reason(po, allow_completed_invoice_payment=allow_completed)
	if reason:
		frappe.throw(_(reason))
	progress = projection(po)
	check(not progress or progress["stage"] == "completed", "采购冲销未完成，相关操作暂缓办理")


def source_line(po, detail):
	row = next((i for i in po.items if i.name == detail), None)
	check(
		row
		and row.fg_item
		and row.fg_item_qty > 0
		and row.qty > 0
		and row.rate > 0
		and control.close(row.net_rate, row.rate),
		"Check the output SKU, quantity and net processing rate.",
	)
	return row


# MES final operations, keyed by complete product code (also used by the CRM sales catalog).
FACTORIES = {
	**dict.fromkeys(
		("NBA4030", "NBB4030", "NBC4030", "NWV4030", "NWW4030", "NWX4030", "NDN4030", "NDP4030", "NDQ4030"),
		"YUEWEI MX",
	),
	"NFA4020": "YW MOLDES",
	"NFB4020": "YW MOLDES",
	"NHA4030": "YW MOLDES",
	"NBD4030": "YW MOLDES",
}


def _production(po, request):
	mr = _read("Material Request", request)
	po = po or mr
	check(
		mr.company == po.company and mr.docstatus == 1 and mr.status not in ("Stopped", "Cancelled"),
		"Use a submitted material request of the production company.",
	)
	if not requests._can_read_articles(requests._fields(requests.MR)):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	source = requests.get_production_order(mr.name)["order"]
	check(
		source.get("company") == po.company
		and source.get("kind") == "production"
		and source.get("odt")
		and source.get("product_code"),
		"Check the ODT and production company in MES.",
	)
	check(
		FACTORIES.get(source["product_code"], po.company) == po.company,
		"Check the ODT and production company in MES.",
	)
	return source, {r.article_code for r in mr.get("custom_item_details") or [] if r.article_code}


def _recipes(source, articles, article):
	product = source["product_code"]
	_read("Item", article)
	check(article in articles, "The finished SKU must appear on the MES material request.")
	frappe.has_permission("BOM", "read", throw=True)
	# An MES snapshot can belong to the catalog company. For a shared recipe, project
	# only the published operation labels for this exact authorised ODT and article.
	if register.can_read_product_view(product):
		sources = register.index(product).values()
	else:
		rows = frappe.get_all(
			register.SOURCE,
			filters={"company": register.COMPANY, "product": product, "current_source": 1},
			pluck="payload",
		)
		sources = [s for payload in rows for s in json.loads(payload) if s.get("shared") is True]
	for s in sources:
		match = s["articles"].get(article)
		if (
			s.get("product") != product
			or not match
			or match.get("uncertified_sku")
			or (source["company"] != register.COMPANY and s.get("shared") is not True)
			or not s.get("recipes", {}).get(match.get("recipe"))
			or not s.get("route")
		):
			continue
		yield s


def _routes(source, articles, article):
	for s in _recipes(source, articles, article):
		for step in s["steps"]:
			if step.get("id") and step.get("operation"):
				yield dict(
					odt=source["odt"],
					article=article,
					source=s["id"],
					route=f"{s['route']} / {s['bom']} v{s['version']}",
					step=step["id"],
					operation=" / ".join(
						dict.fromkeys(value for value in [step.get("es"), step.get("zh")] if value)
					)
					or step["operation"],
				)


def production_context(po, line, request, article, source, step):
	production, articles = _production(po, request)
	check(
		line.fg_item == article
		or (
			article.startswith("N")
			and line.fg_item[:3] == article[:3]
			and line.fg_item[7:11] == article[7:11]
			and len(article) >= 11
		),
		"The output SKU does not match the MES product and model.",
	)
	matches = [
		r for r in _routes(production, articles, article) if r["source"] == source and r["step"] == step
	]
	check(len(matches) == 1, "Select a published MES recipe and operation for this SKU.")
	return dict(request=request, **matches[0])


@frappe.whitelist()
def options(purchase_order: str, request: str, article: str | None = None):
	frappe.has_permission(ORDER, "create", throw=True)
	po = purchase(purchase_order)
	data = _choices(po, request, article)
	data["lines"] = [
		dict(
			name=r.name,
			sku=r.fg_item,
			**stages.purchase_stage(r.bom),
			available=flt((r.qty - r.subcontracted_qty) * r.fg_item_qty / r.qty, 6),
		)
		for r in po.items
		if r.fg_item and r.fg_item_qty and r.qty > r.subcontracted_qty
	]
	return data


def _choices(po, request, article):
	production, articles = _production(po, request)
	allowed = (
		frappe.get_list(
			"Item",
			filters={"name": ["in", sorted(articles)], "disabled": 0},
			pluck="name",
			order_by="name",
			limit_page_length=0,
		)
		if articles
		else []
	)
	check(allowed, "The finished SKU must appear on the MES material request.")
	article = plain(article) or allowed[0]
	check(article in allowed, "The finished SKU must appear on the MES material request.")
	return dict(
		company=production["company"],
		odt=production["odt"],
		articles=allowed,
		article=article,
		steps=list(_routes(production, articles, article)),
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def subcontract_outputs(
	doctype: str,
	txt: str,
	searchfield: str,
	start: int | str,
	page_len: int | str,
	filters: str | dict | list | None = None,
):
	"""The native picker requires a global default, which would be wrong for factory-specific BOMs."""
	company = (frappe.parse_json(filters) or {}).get("company")
	if doctype != "Item" or company not in FACTORIES.values():
		return []
	frappe.get_doc("Company", company).check_permission("read")
	outputs = frappe.get_list(
		"BOM", filters=control.stage_filters(company), pluck="item", limit_page_length=0
	)
	if not outputs:
		return []
	return frappe.get_list(
		"Item",
		filters={"disabled": 0, "is_stock_item": 1, "is_sub_contracted_item": 1, "name": ["in", outputs]},
		fields=["name", "item_name", "stock_uom"],
		or_filters={k: ["like", "%" + txt[:120] + "%"] for k in ("name", "item_name")} if txt else {},
		as_list=True,
		start=max(0, cint(start)),
		limit_page_length=min(50, max(1, cint(page_len))),
		order_by="name",
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def production_requests(
	doctype: str,
	txt: str,
	searchfield: str,
	start: int | str,
	page_len: int | str,
	filters: str | dict | list | None = None,
):
	stages.access()
	fields = requests._fields(requests.MR)
	if doctype != requests.MR or not requests.IDENTITY <= fields or not requests._can_read_articles(fields):
		return []
	conditions = {
		"docstatus": 1,
		"status": ["not in", ["Stopped", "Cancelled"]],
		"custom_odt": ["is", "set"],
		"custom_material_request_no": ["is", "set"],
		"company": ["in", sorted(set(FACTORIES.values()))],
	}
	company = (frappe.parse_json(filters) or {}).get("company")
	if company and company in FACTORIES.values():
		conditions["company"] = company
	fields = ["name", "custom_odt", "company", "custom_material_request_no"]
	return frappe.get_list(
		requests.MR,
		filters=conditions,
		fields=fields,
		or_filters={k: ["like", "%" + txt[:120] + "%"] for k in fields} if txt else {},
		as_list=True,
		start=max(0, cint(start)),
		limit_page_length=min(30, max(1, cint(page_len))),
		order_by="modified desc",
	)


@frappe.whitelist(methods=["GET"])
def stage_options(request: str, article: str = ""):
	stages.access()
	return _choices(None, request, article)


def _stage(request, article, source, step):
	stages.access()
	production, articles = _production(None, request)
	company = production["company"]
	check(FACTORIES.get(production["product_code"]) == company, stages.WRONG_FACTORY)
	if not register.product_source_visible(company=company):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	s = next((s for s in _recipes(production, articles, article) if s["id"] == source), None)
	check(s and any(n["id"] == step for n in s["steps"]), stages.STALE)
	return s, stages.calculate(company, s, article, step)


@frappe.whitelist(methods=["GET"])
def stage_preview(request: str, article: str, source: str, step: str):
	_, data = _stage(request, article, source, step)
	return stages.preview(data)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def enable_stage(request: str, article: str, source: str, step: str, preview: str):
	stages.access(write=True)
	_read("Material Request", request, lock=True)
	s, data = _stage(request, article, source, step)
	check(data["preview"] == preview, stages.STALE)
	return stages.enable(s, data)


def _link(doc):
	doc.check_permission("read")
	return {"doctype": doc.doctype, "name": doc.name, "docstatus": doc.docstatus}


def _save(doc):
	doc.check_permission("create")
	return _link(doc.insert())


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def prepare(
	purchase_order: str,
	detail: str,
	request: str,
	article: str,
	source: str,
	step: str,
	batch: str,
	basis: str,
	warehouse: str,
	qty: float,
	bom: str,
	locations: dict | str | None = None,
):
	from erpnext.buying.doctype.purchase_order.purchase_order import make_subcontracting_order

	from . import maquila_issue

	frappe.has_permission(ORDER, "create", throw=True)
	po = purchase(purchase_order, lock=True)
	line = source_line(po, detail)
	bom = bom or line.bom
	auto = stages.registered(bom)
	batch = plain(batch, required=True)
	check(basis in control.BASES and qty > 0, "Check the processing quantity and fee basis.")
	existing = frappe.db.get_value(
		ORDER,
		{
			"purchase_order": po.name,
			BATCH: batch,
			"custom_maquila_step": step,
			"custom_maquila_article": article,
			"docstatus": ["<", 2],
		},
		"name",
		for_update=True,
	)
	if existing:
		doc = _read(ORDER, existing)
		check(
			doc.custom_maquila_request == request
			and doc.custom_maquila_basis == basis
			and doc.custom_maquila_source == source
			and doc.items[0].purchase_order_item == detail
			and doc.items[0].bom == bom
			and control.close(doc.items[0].qty, qty)
			and (auto or doc.set_reserve_warehouse == warehouse),
			"This processing lot already exists.",
		)
		return _link(doc)
	check(
		qty * line.qty / line.fg_item_qty <= line.qty - line.subcontracted_qty + 0.000001,
		"The processing lot quantity has been exceeded.",
	)
	context = dict(request=request, article=article, source=source, step=step)
	control.require_stage_bom(po.company, line.fg_item, plain(bom) or "")
	positions = {}
	if auto:
		_read("BOM", bom)
		positions = maquila_issue.pick(
			maquila_issue.plan(po.company, po.supplier_warehouse, auto, qty, required=True),
			frappe.parse_json(locations) if locations is not None else None,
		)
		sources = set(positions.values())
		warehouse = next(iter(sources)) if len(sources) == 1 else None
	else:
		wh = _read("Warehouse", warehouse)
		check(
			wh.company == po.company
			and not wh.is_group
			and not wh.disabled
			and wh.name != po.supplier_warehouse,
			"Use a source warehouse of the production company.",
		)
	doc = make_subcontracting_order(po.name)
	doc.set("items", [r for r in doc.items if r.purchase_order_item == detail])
	doc.set("service_items", [r for r in doc.service_items if r.purchase_order_item == detail])
	doc.items[0].qty = qty
	doc.items[0].bom = plain(bom, required=True)
	doc.set_reserve_warehouse = warehouse
	doc.flags.maquila_locations = positions
	for k, v in dict(context, batch=batch, basis=basis).items():
		doc.set("custom_maquila_" + k, v)
	return _save(doc)


def _existing(dt, filters):
	name = frappe.db.get_value(dt, filters, "name", for_update=True)
	return _read(dt, name) if name else None


def _settlement(dt, source):
	field = "subcontracting_receipt_item" if dt == PR else "pr_detail"
	parent = frappe.db.get_value(
		dt + " Item", {field: source, "docstatus": ["<", 2]}, "parent", for_update=True
	)
	return _read(dt, parent) if parent else None


def _mapped_service(scr):
	from erpnext.subcontracting.doctype.subcontracting_receipt.subcontracting_receipt import (
		make_purchase_receipt,
	)

	doc = make_purchase_receipt(scr.name)
	control.normalize_service_receipt(doc)
	return doc


def _map_receipt(order, accepted, rejected, loss, rework, finished, rejected_warehouse):
	from erpnext.subcontracting.doctype.subcontracting_order.subcontracting_order import (
		make_subcontracting_receipt,
	)

	check(
		accepted > 0 and min(rejected, loss, rework, finished) >= 0,
		"Enter accepted units and non-negative rejects, loss and rework.",
	)
	if rejected:
		wh = _read("Warehouse", rejected_warehouse)
		check(
			wh.company == order.company
			and not wh.disabled
			and not wh.is_group
			and wh.name not in (order.supplier_warehouse, order.items[0].warehouse),
			"Select a separate warehouse for rejected units.",
		)
	doc = make_subcontracting_receipt(order.name)
	row = doc.items[0]
	row.qty, row.received_qty = accepted, accepted + rejected + loss
	row.rejected_qty, row.process_loss_qty = rejected, loss
	row.rejected_warehouse = rejected_warehouse if rejected else None
	doc.custom_maquila_rework = rework
	doc.custom_maquila_finished = finished
	return doc


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def draft(
	order: str,
	action: str,
	receipt: str | None = None,
	accepted: float = 0,
	rejected: float = 0,
	loss: float = 0,
	rework: float = 0,
	finished: float = 0,
	rejected_warehouse: str | None = None,
):
	"""Leave serials, batch selection, approval and posting on the original native form."""
	from erpnext.controllers.subcontracting_controller import (
		make_return_stock_entry_for_subcontract,
		make_rm_stock_entry,
	)
	from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice
	from erpnext.subcontracting.doctype.subcontracting_receipt.subcontracting_receipt import (
		make_subcontract_return,
	)

	check(action in ACTIONS, "Unknown processing action.")
	target = ACTIONS[action]
	frappe.has_permission(target, "create", throw=True)
	doc = get_order(plain(order, required=True), write=True)
	po = _read(PO, doc.purchase_order)
	_require_open(po, allow_completed=action in ("return", "service", "invoice"))
	if target == MOVEMENT:
		old = _existing(
			MOVEMENT, {"subcontracting_order": doc.name, "docstatus": 0, "is_return": int(action == "recall")}
		)
		if old:
			return _link(old)
		if action == "send":
			return _save(frappe.get_doc(make_rm_stock_entry(doc.name)))
		doc.initialized_fields()
		doc.subcontract_orders = [doc.name]
		doc.get_available_materials()
		check(doc.available_materials, "This lot does not have enough stock at the supplier.")
		return _save(
			make_return_stock_entry_for_subcontract(
				doc.available_materials, doc, [i.name for i in doc.supplied_items], ORDER
			)
		)
	if action == "receive":
		open_row = frappe.db.get_value(
			RECEIPT + " Item",
			{"subcontracting_order": doc.name, "docstatus": 0, "qty": [">", 0]},
			"parent",
			for_update=True,
		)
		if open_row:
			return _link(_read(RECEIPT, open_row))
		return _save(_map_receipt(doc, accepted, rejected, loss, rework, finished, rejected_warehouse))
	scr = _read(RECEIPT, receipt, lock=True)
	check(
		scr.docstatus == 1
		and not scr.is_return
		and len(scr.items) == 1
		and scr.items[0].subcontracting_order == doc.name,
		"Select a submitted processing receipt.",
	)
	row = scr.items[0]
	if action == "return":
		old = _existing(RECEIPT, {"return_against": scr.name, "docstatus": 0})
		if old:
			return _link(old)
		check(
			not _settlement(PR, row.name),
			"Reverse the linked processing bill and service receipt before returning goods.",
		)
		qty = control.net_accepted(row, control.receipts(doc.name))
		check(qty > 0, "No accepted units remain to return.")
		ret = make_subcontract_return(scr.name)
		ret.items[0].purchase_order = row.purchase_order
		ret.items[0].purchase_order_item = row.purchase_order_item
		ret.items[0].received_qty = ret.items[0].qty = -qty
		ret.items[0].process_loss_qty = ret.items[0].rejected_qty = 0
		ret.items[0].rejected_warehouse = None
		return _save(ret)
	pr = _settlement(PR, row.name)
	if action == "service":
		return _link(pr) if pr else _save(_mapped_service(scr))
	check(pr and pr.docstatus == 1, "Use the submitted processing service receipt.")
	item = next(i for i in pr.items if i.subcontracting_receipt_item == row.name)
	check(len(pr.items) == 1, "Open the combined receipt to create the bill.")
	bill = _settlement(PI, item.name)
	return _link(bill) if bill else _save(make_purchase_invoice(pr.name))


def _summary(order, rows, pending):
	item = order.items[0]
	raw = control.materials(order)
	required = control.material_qty(order.supplied_items, "required_qty")
	covered = min((raw[k] * item.qty / n for k, n in required.items() if n), default=0)
	basis = order.custom_maquila_basis
	return dict(
		name=order.name,
		status=order.status,
		docstatus=order.docstatus,
		company=order.company,
		purchase_order=order.purchase_order,
		supplier=order.supplier,
		supplier_warehouse=order.supplier_warehouse,
		request=order.custom_maquila_request,
		odt=order.custom_maquila_odt,
		article=order.custom_maquila_article,
		sku=item.item_code,
		bom=item.bom,
		operation=order.custom_maquila_operation,
		route=order.custom_maquila_route,
		batch=order.get(BATCH),
		planned=item.qty,
		uom=item.stock_uom,
		basis=basis,
		rate=item.service_cost_per_qty,
		accepted=sum(r.qty for r in rows),
		rejected=sum(r.rejected_qty for r in rows),
		loss=sum(r.process_loss_qty for r in rows),
		rework=pending,
		available=flt(covered, 6),
		billable=sum(control.billed_qty(r, basis) for r in rows),
		fee=sum(control.billed_qty(r, basis) * r.service_cost_per_qty for r in rows),
		currency=frappe.get_cached_value("Company", order.company, "default_currency"),
	)


def _visible(names):
	frappe.has_permission(RECEIPT, "read", throw=True)
	receipts = defaultdict(list)
	for row in control.receipts(names):
		receipts[row.subcontracting_order].append(row)
	parents = {r.parent for rows in receipts.values() for r in rows}
	visible = {}
	if parents:
		visible = {
			r.name: r
			for r in frappe.get_list(
				RECEIPT,
				filters={"name": ["in", sorted(parents)]},
				fields=["name", "custom_maquila_rework", "custom_maquila_finished"],
				limit_page_length=0,
			)
		}
		if parents != set(visible):
			frappe.throw(_("Not permitted"), frappe.PermissionError)
	return receipts, visible


def _caps():
	return dict(
		{
			key: bool(frappe.has_permission(dt, "create"))
			for key, dt in {**ACTIONS, "prepare": ORDER, "purchase": PO}.items()
		},
		stages=stages.can_preview(),
	)


@frappe.whitelist()
def worklist(
	company: str = "",
	supplier: str = "",
	purchase_order: str = "",
	odt: str = "",
	article: str = "",
	batch: str = "",
	start: int = 0,
):
	filters = {BATCH: ["is", "set"], "docstatus": ["<", 2]}
	for key, val in (("company", company), ("supplier", supplier), ("purchase_order", purchase_order)):
		if plain(val):
			filters[key] = plain(val)
	for key, val in (("custom_maquila_odt", odt), ("custom_maquila_article", article), (BATCH, batch)):
		if plain(val):
			filters[key] = ["like", "%" + plain(val) + "%"]
	names = frappe.get_list(
		ORDER,
		filters=filters,
		order_by="modified desc, name desc",
		pluck="name",
		start=max(0, cint(start)),
		limit_page_length=31,
	)
	result = []
	if names:
		reader = _RecordReader()
		reader.preload(ORDER, names[:30])
		orders = [reader.doc(ORDER, name) for name in names[:30]]
		reader.preload("Company", {o.company for o in orders})
		for order in orders:
			reader.check(order)
			reader.check(reader.doc("Company", order.company))
		by_order, visible = _visible(names[:30])
		for order in orders:
			rows = by_order[order.name]
			result.append(_summary(order, rows, control.rework_balance(visible[r.parent] for r in rows)))
	can = _caps()
	missing_bom = (
		(can["prepare"] or can["purchase"])
		and frappe.has_permission("BOM", "read", throw=False)
		and not frappe.get_list(
			"BOM", filters=control.stage_filters(plain(company)), pluck="name", limit_page_length=1
		)
	)
	return dict(rows=result, more=len(names) > 30, can=can, missing_bom=bool(missing_bom))


def _reference(dt, field, ref):
	if not frappe.has_permission(dt, "read"):
		return None
	names = frappe.get_list(
		dt,
		filters=[[dt + " Item", field, "=", ref], [dt, "docstatus", "<", 2]],
		pluck="name",
		limit_page_length=1,
	)
	if names:
		return _read(dt, names[0])


@frappe.whitelist()
def detail(order: str):
	doc = _read(ORDER, order)
	check(doc.get(BATCH) and doc.docstatus != 2, "Select a submitted processing order.")
	by_order, rework = _visible([doc.name])
	rows = by_order[doc.name]
	items = []
	for row in rows:
		ref = dict(
			name=row.parent,
			rework=rework[row.parent].custom_maquila_rework,
			finished=rework[row.parent].custom_maquila_finished,
			qty=row.qty,
			rejected=row.rejected_qty,
			loss=row.process_loss_qty,
			returned=bool(row.subcontracting_receipt_item),
			remaining=control.net_accepted(row, rows),
			billable=control.target_qty(row, rows, doc.custom_maquila_basis),
			fee=control.billed_qty(row, doc.custom_maquila_basis) * row.service_cost_per_qty,
		)
		if not ref["returned"]:
			pr = _reference(PR, "subcontracting_receipt_item", row.name)
			if pr:
				ref["service"] = _link(pr)
				pr_detail = next(i.name for i in pr.items if i.subcontracting_receipt_item == row.name)
				bill = _reference(PI, "pr_detail", pr_detail)
				if bill:
					ref["invoice"] = _link(bill)
		items.append(ref)
	stock = [
		dict(
			sku=r.rm_item_code,
			uom=r.stock_uom,
			required=r.required_qty,
			sent=r.supplied_qty,
			returned=r.returned_qty,
			used=r.consumed_qty,
			outside=flt(r.total_supplied_qty - r.consumed_qty, 9),
		)
		for r in doc.supplied_items
	]
	moves = (
		frappe.get_list(
			MOVEMENT,
			filters={"subcontracting_order": doc.name, "docstatus": ["<", 2]},
			fields=["name", "docstatus", "is_return"],
			order_by="creation",
			limit_page_length=0,
		)
		if frappe.has_permission(MOVEMENT, "read")
		else []
	)
	drafts = frappe.get_list(
		RECEIPT,
		filters=[[RECEIPT + " Item", "subcontracting_order", "=", doc.name], [RECEIPT, "docstatus", "=", 0]],
		fields=["name", "is_return"],
		limit_page_length=0,
	)
	summary = _summary(doc, rows, control.rework_balance(rework.values()))
	summary["stock_value"] = _stock_value(doc, rows)
	return dict(order=summary, stock=stock, receipts=items, movements=moves, drafts=drafts, can=_caps())


def _stock_value(order, rows):
	"""Current native inventory value of accepted output, net of physical returns."""
	dt = "Stock Ledger Entry"
	fields = {"voucher_no", "warehouse", "item_code", "actual_qty", "stock_value_difference"}
	if not rows or not frappe.has_permission(dt, "read") or not can_read_fields(dt, fields):
		return None
	names = {r.parent for r in rows}
	entries = frappe.get_list(
		dt,
		filters={
			"company": order.company,
			"voucher_type": RECEIPT,
			"voucher_no": ["in", sorted(names)],
			"item_code": order.items[0].item_code,
			"is_cancelled": 0,
		},
		fields=list(fields),
		limit_page_length=0,
	)
	# Missing access to even one warehouse must not present a partial cost as a whole.
	output = [r for r in entries if r.warehouse != order.supplier_warehouse]
	visible = {}
	for r in output:
		visible[r.voucher_no] = visible.get(r.voucher_no, 0) + r.actual_qty
	if any(not control.close(visible.get(r.parent, 0), r.qty + r.rejected_qty) for r in rows):
		return None
	return sum(r.stock_value_difference for r in output)
