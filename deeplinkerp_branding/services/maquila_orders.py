"""Map approved work to native purchase orders; keep AP and inventory in ERPNext."""

import json

import frappe
from frappe.utils import today

from . import procurement_sourcing_quotations as buying
from . import procurement_sourcing_record as rec
from . import procurement_subcontract as lots
from .maquila_catalog import HOUR, HOURLY_SERVICE, require
from .maquila_requests import REQUEST, _load, application, deny, revalidate, store
from .procurement_sourcing_orders import _native_terms
from .procurement_subcontract_control import PI, PO, PR
from .purchase_repost_boundary import procurement_entry
from .purchase_source_adaptation import OUTSOURCE_SERVICE_CODE as SERVICE


def _stock(approved, po, lines, settings):
	from .maquila_issue import matches, unique

	for target, key in (("supplier_warehouse", "outside"), ("set_warehouse", "destination")):
		warehouse = lots._read("Warehouse", settings.get(key))
		require(
			warehouse.company == po.company and not warehouse.disabled and not warehouse.is_group,
			"请选择本公司明细仓。",
			"Elige un almacén de la fábrica.",
		)
		po.set(target, warehouse.name)
	boms = settings.get("boms") or [None] * len(lines)
	require(
		len(boms) == len(lines) and po.supplier_warehouse != po.set_warehouse,
		"请逐行选择工序 BOM 并区分供应商仓和收货仓。",
		"Selecciona una BOM por fila y dos almacenes distintos.",
	)
	po.is_subcontracted = 1
	for row, name, line in zip(po.items, boms, lines, strict=True):
		name = unique(matches(line), name)
		bom = lots._read("BOM", name)
		data = lots.stages.registered(name)
		lots.stages.validate_current(name, data, approved.company, bom.item)
		row.update(dict(fg_item=bom.item, fg_item_qty=row.qty, bom=name, warehouse=po.set_warehouse))


def _terms(po):
	return dict(
		_native_terms(po),
		external=po.supplier_warehouse or "",
		outputs=[[i.fg_item or "", float(i.fg_item_qty or 0), i.bom or ""] for i in po.items],
	)


def _payment_terms(po):
	return [
		[str(p.due_date), float(p.invoice_portion or 0), float(p.payment_amount), p.description or ""]
		for p in po.payment_schedule
	]


def description(line):
	step = line["process"]
	work = f" · {frappe.utils.escape_html(line['work'])}" if line.get("work") else ""
	return (
		f"ODT: {line['odt']} · {line['zh']} / {line['es']} · {step['zh']} / {step['es']}"
		f" · {step['material'] or '—'}{work}\nSO: {', '.join(line['sales'])}"
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def order(name: str, settings: str | dict | None = None):
	doc = _load(name)
	if not rec.can_write():
		deny()
	if doc.purchase_order:
		return lots._link(lots._read(PO, doc.purchase_order))
	if doc.status != "Approved" or not doc.reviewer or doc.reviewer == doc.owner:
		deny()
	lines = revalidate(doc)
	info = application(doc)
	hourly = info.get("pds") == "hour"
	item = lots._read("Item", HOURLY_SERVICE if hourly else SERVICE)
	require(
		not item.is_stock_item
		and item.is_purchase_item
		and not item.disabled
		and (not hourly or item.stock_uom == HOUR),
		"请核对委外服务档案。",
		"Verifica el servicio de maquila.",
	)
	currency = info.get("currency", "MXN")
	po = buying.buying_doc(PO, doc.company, doc.supplier, currency)
	po.schedule_date = max(info.get("delivery", today()), today())
	po.remarks = f"Maquila · {doc.name}"
	if info:
		payment = {
			"cash": "付现 / Contado",
			"transfer": "银行转账 / Transferencia bancaria",
			"monthly": "月结 / Pago mensual",
			"installments": "分期付款 / Pago a plazos",
		}[info["payment"]]
		po.remarks += f" · {payment} · {info['pay_date']}"
		if info["payment"] != "installments":
			po.set("payment_schedule", [])
			po.append(
				"payment_schedule",
				{"due_date": info["pay_date"], "invoice_portion": 100, "description": payment},
			)
	for line in lines:
		po.append(
			"items",
			dict(
				item_code=item.name,
				description=description(line),
				qty=line["qty"],
				uom=item.stock_uom,
				schedule_date=po.schedule_date,
				rate=float(line["rate"]),
				price_list_rate=float(line["rate"]),
			),
		)
	if doc.with_stock:
		_stock(doc, po, lines, frappe.parse_json(settings) or {})
	buying.write_native(po)
	po.reload()
	for row, line in zip(po.items, lines, strict=True):
		buying.check_row(
			po,
			row,
			dict(
				item_code=item.name,
				uom=item.stock_uom,
				stock_uom=item.stock_uom,
				qty=line["qty"],
				conversion_factor=1,
				rate=line["rate"],
			),
		)
	buying.check_totals(po)
	require(
		po.docstatus == 0
		and lots.control.close(po.total, info.get("amount", doc.amount))
		and po.company == doc.company
		and po.supplier == doc.supplier
		and po.currency == currency,
		"订单与审批不符。",
		"La orden no coincide con la aprobación.",
	)
	terms = dict(_terms(po), application=info)
	if info and info["payment"] != "installments":
		require(
			len(po.payment_schedule) == 1 and str(po.payment_schedule[0].due_date) == info["pay_date"],
			"付款日期与审批不符。",
			"La fecha de pago no coincide con la aprobación.",
		)
		terms["payment"] = _payment_terms(po)
	doc.status, doc.purchase_order, doc.terms_json = "Ordered", po.name, rec.encode(terms)
	store(doc)
	return lots._link(po)


def _request(po):
	if not po or not frappe.db.exists("DocType", REQUEST):
		return
	return frappe.db.get_value(
		REQUEST,
		{"purchase_order": po},
		["name", "company", "owner", "supplier", "with_stock", "lines_json", "terms_json"],
		as_dict=True,
	)


def protect(po, method=None, *args, **kwargs):
	if po.is_new():
		if po.amended_from and _request(po.amended_from):
			deny()
		return
	doc = _request(po.name)
	if not doc:
		return
	snapshot = json.loads(doc.terms_json)
	snapshot.pop("application", None)
	if "payment" in snapshot:
		require(
			_payment_terms(po) == snapshot.pop("payment"),
			"请保留已审批的付款计划。",
			"Conserva el calendario de pagos aprobado.",
		)
	require(
		method not in ("before_rename", "on_trash") and _terms(po) == snapshot,
		"请保留已审批的加工采购条款。",
		"Conserva los datos aprobados de maquila.",
	)
	if method == "before_submit":
		revalidate(doc)
		po.flags.oa_manual_receipt = True


def check_lot(po, line, context):
	doc = _request(po.name)
	if doc:
		row = json.loads(doc.lines_json)[line.idx - 1]
		require(
			doc.with_stock and context["odt"] == row["odt"] and context["step"] == row["step"],
			"发料与审批的 ODT 或工序不符。",
			"La ODT o el proceso no coincide con la aprobación.",
		)


def validate_service(doc):
	if doc.is_return:
		return
	seen = set()
	for name in sorted({i.purchase_order for i in doc.items if i.purchase_order}):
		record = _request(name)
		if not record:
			continue
		po = lots._read(PO, name, lock=True)
		require(
			po.docstatus == 1
			and (doc.company, doc.supplier, doc.currency) == (po.company, po.supplier, po.currency)
			and not doc.get("update_stock"),
			"请按已批准的委外采购验收。",
			"Usa la orden de maquila aprobada.",
		)
		by_name = {i.name: i for i in po.items}
		for row in (i for i in doc.items if i.purchase_order == name):
			is_pr = doc.doctype == PR
			line = by_name.get(row.purchase_order_item if is_pr else row.po_detail)
			valid = bool(
				line
				and row.item_code == line.item_code
				and row.uom == line.uom
				and row.qty > 0
				and row.qty <= line.qty
				and lots.control.close(row.rate, line.rate)
				and lots.control.close(row.net_rate, line.net_rate)
			)
			if record.with_stock:
				valid = valid and bool(row.subcontracting_receipt_item if is_pr else row.pr_detail)
			elif not is_pr:
				pr = lots._read(PR, row.purchase_receipt) if row.purchase_receipt else None
				source = next((r for r in pr.items if r.name == row.pr_detail), None) if pr else None
				valid = (
					valid
					and source
					and pr.docstatus == 1
					and source.purchase_order_item == line.name
					and row.qty == source.qty
				)
				valid = (
					valid
					and row.pr_detail not in seen
					and not frappe.db.get_value(
						PI + " Item",
						{"pr_detail": row.pr_detail, "docstatus": ["<", 2], "parent": ["!=", doc.name]},
						for_update=True,
					)
				)
				seen.add(row.pr_detail)
			require(
				valid,
				"请按审批单价和验收数量结算，不能重复入账。",
				"Usa el precio aprobado y la cantidad recibida, sin duplicar facturas.",
			)


def _visible(dt, names):
	if not names or not frappe.has_permission(dt, "read"):
		return {}
	return {
		r.name: r.docstatus
		for r in frappe.get_list(
			dt,
			filters={"name": ["in", list(names)], "docstatus": ["<", 2]},
			fields=["name", "docstatus"],
			limit_page_length=0,
		)
	}


def progress_for(names):
	results = {
		po: {"docstatus": status, "receipts": [], "invoices": []}
		for po, status in _visible(PO, names).items()
	}
	for dt, key in ((PR, "receipts"), (PI, "invoices")):
		if not results:
			break
		links = frappe.get_all(
			dt + " Item",
			filters={"purchase_order": ["in", list(results)], "docstatus": ["<", 2]},
			fields=["purchase_order", "parent"],
			distinct=True,
			order_by="parent desc",
		)
		statuses = _visible(dt, {r.parent for r in links})
		for r in links:
			if r.parent in statuses:
				results[r.purchase_order][key].append(dict(name=r.parent, docstatus=statuses[r.parent]))
	return results


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def settle(purchase_order: str, receipt: str = ""):
	from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt
	from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice

	po = lots._read(PO, purchase_order, lock=True)
	approval = _request(po.name)
	if not approval or approval.with_stock or not frappe.has_permission(PI if receipt else PR, "create"):
		deny()
	lots._require_open(po, allow_completed=True)
	if receipt:
		pr = lots._read(PR, receipt, lock=True)
		require(
			pr.docstatus == 1 and not pr.is_return and all(i.purchase_order == po.name for i in pr.items),
			"请提交对应验收单。",
			"Confirma la recepción correspondiente.",
		)
		old = lots._settlement(PI, pr.items[0].name)
		return lots._link(old) if old else lots._save(make_purchase_invoice(pr.name))
	old = frappe.db.get_value(
		PR + " Item", {"purchase_order": po.name, "docstatus": 0}, "parent", for_update=True
	)
	if old:
		return lots._link(lots._read(PR, old))
	require(po.per_received < 100, "本单已验收。", "Orden recibida.")
	return lots._save(make_purchase_receipt(po.name))
