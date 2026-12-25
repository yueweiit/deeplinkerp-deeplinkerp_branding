"""One decision per factory and supplier; never create a real receipt from an approval."""

import hashlib
import json
import re
from decimal import Decimal

import frappe
from frappe.utils import flt, now

from ..deeplinkerp_branding.doctype.dlp_maquila_request.dlp_maquila_request import application, deny, store
from . import maquila_leads as leads
from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import procurement_subcontract as lots
from .maquila_allocation import REQUEST, allocate, by_article
from .maquila_catalog import HOUR, HOURLY_SERVICE, catalog, piece_type, require, scope
from .purchase_repost_boundary import procurement_entry


def _fields(values, with_stock):
	require(
		isinstance(values, dict) and values.get("pds") in ("piece", "hour"),
		"请选择 PDS 分类：计件或计时。",
		"Elige la clasificación PDS: por pieza o por hora.",
	)
	info = {}
	for key, options in (
		("pds", ("piece", "hour")),
		("production", ("production", "other")),
		("region", ("MX", "CN")),
		("currency", ("MXN", "CNY", "USD")),
		("payment", ("cash", "transfer", "installments", "monthly")),
		("available", ("yes", "no")),
	):
		require(values.get(key) in options, "请核对申请和付款选项。", "Revisa los datos de solicitud y pago.")
		info[key] = values[key]
	if info["pds"] == "piece":
		require(
			values.get("piece_type") in ("paint", "assembly", "injection"),
			"请选择计件外包分类。",
			"Elige el tipo de maquila por pieza.",
		)
		info["piece_type"] = values["piece_type"]
	else:
		require(
			not with_stock and not values.get("piece_type"),
			"计时按工时验收，不能按小时发料。",
			"Las horas se reciben como servicio, no como piezas.",
		)
		service = lots._read("Item", HOURLY_SERVICE)
		unit = frappe.get_cached_doc("UOM", HOUR)
		require(
			not service.disabled
			and service.is_purchase_item
			and not service.is_stock_item
			and service.stock_uom == HOUR
			and unit.enabled
			and not unit.must_be_whole_number,
			"请核对计时服务和小时单位。",
			"Revisa el servicio de maquila por hora y su unidad.",
		)
	if with_stock:
		require(info["currency"] == "MXN", "需发料时请用工厂本币 MXN。", "Para enviar materiales, usa MXN.")
	beneficiary = terms.plain(values.get("beneficiary"), required=True)
	if not routes.scope_allows(beneficiary):
		deny()
	for key in ("requested", "delivery", "pay_date"):
		info[key] = terms.iso_date(values.get(key))
	require(
		all(info[k] for k in ("requested", "delivery", "pay_date")) and info["delivery"] >= info["requested"],
		"请填写申请、交付和付款日期，交付不能早于申请。",
		"Revisa las tres fechas. La entrega no puede preceder a la solicitud.",
	)
	for key in ("budget", "used"):
		info[key] = terms.number(values.get(key), key, optional=True)
	return dict(
		info,
		beneficiary=beneficiary,
		expense="service",
		category="outsourcing",
		requirements=terms.plain(values.get("requirements"), required=True, limit=2000),
	)


def _contact(values):
	files = values.get("files", [])
	require(
		isinstance(files, list) and len(files) <= 10 and all(isinstance(i, str) and i for i in files),
		"请核对凭证。",
		"Revisa los comprobantes.",
	)
	return dict(
		phone=terms.plain(values.get("phone"), required=True, limit=60), files=list(dict.fromkeys(files))
	)


def validate_proof(file, old_parent):
	if old_parent or not file.is_private or file.is_remote_file or file.owner != frappe.session.user:
		deny()
	doc = lots._read(REQUEST, file.attached_to_name)
	if (
		doc.owner != frappe.session.user
		or doc.status != "Pending"
		or file.name not in application(doc).get("files", [])
	):
		deny()


def _bind_files(doc, names):
	from .purchase_payment_attachments import _temporary

	for name in names:
		file = _temporary(name)
		if file.is_remote_file:
			deny()
		file.attached_to_doctype, file.attached_to_name = REQUEST, doc.name
		file.save()


def line_total(line):
	return flt(Decimal(str(line["qty"])) * Decimal(line["rate"]), 2)


def _rows(values, companies, info, *, sales=None):
	orders = catalog(companies, fresh=True, sales_detail=sales)
	vendors = set()
	families = set()
	for row in values:
		require(
			isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("odt", "step")),
			"请检查委外行。",
			"Revisa los renglones.",
		)
		odt = orders.get(row["odt"])
		require(
			odt and not odt["issue"],
			"ODT 已出库、暂停或关联异常，请重新选择。",
			"ODT entregada, suspendida o con datos pendientes. Vuelve a elegir.",
		)
		prefix = re.match(r"[A-Z]+", odt["odt"].strip().upper())
		families.add((prefix[0] if prefix else odt["odt"], odt["product"]))
		require(
			len(families) == 1,
			"同一申请只能选择同一产品、相同缩写的 ODT。",
			"Usa solo ODT del mismo producto y prefijo por solicitud.",
		)
		step = next((s for s in odt["steps"] if s["step"] == row["step"]), None)
		require(step, "工序与 MES 路线不符。", "El proceso no corresponde a la ruta del MES.")
		vendor = row.get("supplier") if sales is None else None
		if sales is None and vendor not in vendors:
			s = lots._read("Supplier", vendor)
			require(
				not s.disabled and "供应商待确认" not in (s.name, s.supplier_name),
				"请先确认加工商。",
				"Confirma el proveedor.",
			)
			vendors.add(vendor)
		hourly = info.get("pds") == "hour"
		amount = terms.number(row.get("qty"), "h" if hourly else "qty", positive=True)
		price = terms.number(row.get("rate"), "rate", positive=True)
		require(
			amount < 10**9
			and price < 10**7
			and round(amount, 2 if hourly else 0) == amount
			and round(price, 2) == price,
			"件数须为整数，工时和单价最多两位小数。",
			"Usa piezas enteras y hasta dos decimales para horas y precios.",
		)
		line = {
			**{k: v for k, v in odt.items() if k not in ("steps", "issue")},
			"process": step,
			"step": step["step"],
			"supplier": vendor,
			"qty": amount if hourly else int(amount),
			"rate": f"{price:.2f}",
		}
		if info:
			line["work"] = terms.plain(row.get("work"), required=True, limit=240)
			require(
				hourly or not piece_type(step) or piece_type(step) == info["piece_type"],
				"工序与计件分类不一致，请分开申请。",
				"El tipo no coincide con el proceso. Separa las solicitudes.",
			)
			require(line_total(line) > 0, "行金额过小，请核对单价。", "Revisa el importe de la partida.")
		yield line


def revalidate(doc):
	lines = json.loads(doc.lines_json)
	info = application(doc)
	if info:
		if not routes.scope_allows(info["beneficiary"]):
			deny()
		if info["files"]:
			found = frappe.db.get_values(
				"File",
				{
					"name": ["in", info["files"]],
					"is_private": 1,
					"attached_to_doctype": REQUEST,
					"attached_to_name": doc.name,
				},
				"name",
				for_update=True,
			)
			require(
				{row[0] for row in found} == set(info["files"]),
				"凭证有变化，请退回核实。",
				"Los comprobantes cambiaron. Devuelve la solicitud para revisarla.",
			)
	if info.get("responsible"):
		current, party = _assigned(lines, info, doc.owner, doc.name, doc.with_stock)
		if (
			doc.owner != info["responsible"]
			or doc.supplier != party.name
			or info["payee"] != party.supplier_name
		):
			deny()
	else:
		current = list(_rows(lines, scope(), info))
	require(
		lines == current,
		"工单、销售单或工序已变更，请重新核对。",
		"Cambió la ODT, el pedido o el proceso. Revisa la solicitud.",
	)
	return lines


def _load(name):
	companies = scope()
	doc = lots._read(REQUEST, name, lock=True)
	doc.check_permission("write")
	if doc.company not in companies:
		deny()
	return doc


def _reviewer(doc):
	return doc.status == "Pending" and rec.is_manager() and doc.owner != frappe.session.user


def _assigned(data, info, user, key, stock):
	sales = {}
	companies = {c for c in set(lots.FACTORIES.values()) if routes.scope_allows(c)}
	lines = list(_rows(data, companies, info, sales=sales))
	party = leads.configured(lines[0]["product"], user, lock=True)
	for line in lines:
		line["supplier"] = party.name
	if info["pds"] == "piece":
		allocate(lines, data, sales, stock, key)
		if stock:
			lines = list(by_article(lines))
	return lines, party


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def apply(
	lines: list | str,
	with_stock: int,
	operation_id: str,
	fields: str | dict | None = None,
	contract: str | dict | None = None,
):
	leads.accessible()
	data = frappe.parse_json(lines)
	require(
		isinstance(data, list)
		and 0 < len(data) <= 100
		and with_stock in (0, 1)
		and re.fullmatch(r"[a-zA-Z0-9_-]{10,80}", operation_id),
		"请检查申请明细。",
		"Revisa la solicitud.",
	)
	values = frappe.parse_json(fields)
	info = _fields(values, with_stock)
	user = frappe.session.user
	key = "MQ-" + hashlib.sha256(rec.encode([user, operation_id, 0]).encode()).hexdigest()[:16]
	rows, party = _assigned(data, info, user, key, with_stock)
	amount = flt(sum(line_total(r) for r in rows), 2)
	details = dict(info, **_contact(values), amount=amount, responsible=user, payee=party.supplier_name)
	if frappe.db.exists(REQUEST, key):
		doc = frappe.get_doc(REQUEST, key)
		require(
			doc.owner == user
			and doc.with_stock == with_stock
			and doc.lines_json == rec.encode(rows)
			and application(doc) == details,
			"申请已变，请重新打开。",
			"Solicitud modificada. Vuelve a abrirla.",
		)
	else:
		doc = frappe.new_doc(REQUEST)
		doc.update(
			dict(
				request_key=key,
				company=rows[0]["company"],
				supplier=party.name,
				status="Pending",
				with_stock=with_stock,
				lines_json=rec.encode(rows),
				terms_json=rec.encode({"application": details}),
				amount=amount if info["currency"] == "MXN" else None,
			)
		)
		store(doc)
		if frappe.conf.get("procurement_settlement_start"):
			from .procurement_contracts import declare

			declare(REQUEST, doc.name, contract)
		_bind_files(doc, details["files"])
	return [doc.name]


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def review(name: str, decision: str, reason: str = "", revision: str | None = None):
	doc = _load(name)
	if (
		not _reviewer(doc)
		or decision not in ("Approved", "Rejected")
		or (revision and str(doc.modified) != revision)
	):
		deny()
	if decision == "Approved":
		revalidate(doc)
	else:
		require(reason.strip(), "请填写退回原因。", "Indica por qué se devuelve.")
	doc.status = decision
	doc.reviewer = frappe.session.user
	doc.reviewed_at = now()
	doc.reason = reason.strip()[:500]
	store(doc)
	return doc.name


def _visible_requests(own, companies, *, pending=False, review=None):
	fields = ["name", "owner", "creation", "modified", "company", "supplier", "status", "terms_json"]
	if not pending or review:
		fields.extend(
			["reviewer", "reviewed_at", "reason", "with_stock", "amount", "lines_json", "purchase_order"]
		)
	filters = {"company": ["in", list(companies)]}
	if own:
		filters["owner"] = frappe.session.user
	if pending:
		filters["status"] = "Pending"
	if review:
		filters["name"] = review
	rows = (
		(frappe.get_all if own else frappe.get_list)(
			REQUEST, filters=filters, fields=fields, order_by="creation desc", limit_page_length=0
		)
		if companies
		else []
	)
	visible = set(frappe.get_list("Company", pluck="name", limit=0)) if rows else set()
	for r in rows:
		r.application = application(r)
		r.pop("terms_json")
	return [r for r in rows if not r.application or r.application["beneficiary"] in visible]


def pending_reviews():
	if not rec.is_manager() or not routes.buyer() or not frappe.has_permission(REQUEST, "read"):
		return []
	return [r for r in _visible_requests(None, scope(), pending=True) if _reviewer(r)]


@frappe.whitelist(methods=["GET"])
def queue(review: str | None = None):
	own = leads.accessible()
	companies = {lots.FACTORIES[p] for p in own} if own else scope()
	can_create = not own and rec.can_write()
	rows = _visible_requests(own, companies, pending=bool(review), review=review)
	if review:
		rows = [r for r in rows if not own and _reviewer(r)]
	orders = [r.purchase_order for r in rows if r.purchase_order]
	progress = {}
	if orders and not own:
		from .maquila_orders import progress_for

		progress = progress_for(orders)
	for r in rows:
		r.amount = r.application.get("amount", r.amount)
		r.lines = json.loads(r.pop("lines_json"))
		if r.owner != frappe.session.user and not rec.is_manager() and frappe.session.user != "Administrator":
			for line in r.lines:
				line.pop("allocations", None)
		r.can_review = not own and _reviewer(r)
		r.progress = progress.get(r.purchase_order)
	return dict(
		rows=rows, can_create=bool(own or can_create), own_only=bool(own), companies=sorted(companies)
	)
