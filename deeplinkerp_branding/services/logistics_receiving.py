"""Link the exact shipment line to a native receipt, or record personal acceptance."""

import re
from collections import defaultdict
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import now_datetime

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load, save_operation

from . import purchase_document_actions as actions

PR, STOCK = "Purchase Receipt", "Stock Entry"


def quantities(doc):
	return progress([doc])[doc.name]


def progress(docs):
	refs = defaultdict(set)
	for doc in docs:
		for r in doc.receipts:
			if r.reference:
				refs[r.ref_type].add(r.reference)
	# Only use status to count stock. Access to the actual voucher is checked separately.
	states = {
		(dt, r.name): r.docstatus
		for dt, names in refs.items()
		for r in frappe.get_all(dt, filters={"name": ["in", list(names)]}, fields=["name", "docstatus"])
	}
	returned = (
		{
			r.name: float(r.returned_qty or 0)
			for r in frappe.get_all(
				"Purchase Receipt Item",
				filters={"parent": ["in", list(refs[PR])]},
				fields=["name", "returned_qty"],
			)
		}
		if refs[PR]
		else {}
	)
	result = {}
	for doc in docs:
		rows = {
			r.name: {
				"received": 0.0,
				"draft": 0.0,
				"remaining": float(r.qty),
				"returned": 0.0,
				"cancelled": False,
			}
			for r in doc.cargo
		}
		for entry in doc.receipts:
			status = states.get((entry.ref_type, entry.reference), 2) if entry.reference else 1
			if status == 2:
				rows[entry.line_id]["cancelled"] = True
			if entry.reversed_by or status == 2:
				continue
			row = rows[entry.line_id]
			if status == 1 and entry.ref_type == PR:
				row["returned"] += returned.get(entry.ref_row, 0)
			row["received" if status == 1 else "draft"] += float(entry.qty)
			row["remaining"] = round(row["remaining"] - float(entry.qty), 6)
		result[doc.name] = rows
	return result


def _positive(value):
	try:
		number = Decimal(str(value))
	except ArithmeticError:
		number = None
	if not number or not number.is_finite() or number <= 0 or number != number.quantize(Decimal("0.000001")):
		frappe.throw(_("实收数量无效"))
	return number


def _selection(doc, entries):
	rows = {r.name: r for r in doc.cargo}
	state = quantities(doc)
	selection = {}
	if not isinstance(entries, list) or not entries:
		frappe.throw(_("请勾选本次实收的货物"))
	for data in entries:
		row = rows.get(data.get("line")) if isinstance(data, dict) else None
		if not row or row.name in selection or row.kind == "待核对":
			frappe.throw(_("收货明细重复或无效"))
		qty = _positive(data.get("qty"))
		if qty > Decimal(str(state[row.name]["remaining"])):
			frappe.throw(_("实收数量超过本票剩余数量，请核对入库草稿"))
		if row.receive_mode == "直接签收":
			if row.receiver != frappe.session.user:
				frappe.throw(_("仅限指定接收人签收"), frappe.PermissionError)
		else:
			warehouse = frappe.get_doc("Warehouse", data.get("warehouse") or "")
			warehouse.check_permission("read")
			if (
				warehouse.is_group
				or warehouse.company != (row.delivery_company or doc.company)
				or warehouse.disabled
			):
				frappe.throw(_("请选择收货公司的可用明细仓库"))
		item = frappe._dict(row.as_dict())
		if row.source_company and row.source_company != row.delivery_company:
			if not row.local_line:
				frappe.throw(_("请先匹配当地采购订单，或仅登记签收"))
			item.purchase_order, item.po_line = row.local_order, row.local_line
		selection[row.name] = frappe._dict(row=item, qty=float(qty), warehouse=data.get("warehouse"))
	return selection


@frappe.whitelist(methods=["POST"])
def match_order(name: str, modified: str, line: str, purchase_order: str, po_line: str):
	from .logistics_orders import order, remaining, reservations

	po = order(purchase_order, lock=True)
	doc = load(name, modified)
	row = next((r for r in doc.cargo if r.name == line), None)
	item = next((i for i in po.items if i.name == po_line), None)
	if (
		not row
		or not item
		or not row.source_company
		or row.local_line
		or doc.archive
		or doc.stage not in ("运输中", "已到港", "清关中", "派送中", "已到厂")
		or row.source_company == row.delivery_company
		or po.company != row.delivery_company
		or row.item_code != item.item_code
		or row.uom != item.uom
		or item.get("delivered_by_supplier")
		or Decimal(str(row.qty)) > remaining(item, reservations([purchase_order], lock=True))
	):
		frappe.throw(_("请核对当地订单的公司、物料、单位和可收数量"))
	row.local_order, row.local_line = po.name, item.name
	save_operation(doc)
	return doc.name


@frappe.whitelist(methods=["POST"])
def sign_pending(name: str, modified: str, line: str, qty: float, note: str = ""):
	"""Physical delivery before an overseas PO exists. Not a stock receipt."""
	import json

	doc = load(name, modified)
	row = next((r for r in doc.cargo if r.name == line), None)
	if (
		doc.stage != "已到厂"
		or not row
		or not row.source_company
		or row.local_line
		or row.source_company == row.delivery_company
		or _positive(qty) > Decimal(str(row.qty))
	):
		frappe.throw(_("请核对本票实收数量"))
	data = json.loads(doc.transport_data)
	previous = sum(
		Decimal(str(e["qty"])) for e in data["history"] if e["action"] == "签收待匹配" and e["line"] == line
	)
	if previous + _positive(qty) > Decimal(str(row.qty)):
		frappe.throw(_("请核对本票实收数量"))
	data["history"].append(
		dict(
			action="签收待匹配",
			at=str(now_datetime()),
			actor=frappe.session.user,
			line=line,
			qty=qty,
			note=note,
		)
	)
	doc.transport_data = json.dumps(data, ensure_ascii=False)
	save_operation(doc)
	return doc.name


def _drafts(doc, selected):
	from .logistics_orders import order

	found = {}
	for name in sorted({s.row.purchase_order for s in selected.values() if s.row.purchase_order}):
		company = next(
			s.row.delivery_company or doc.company for s in selected.values() if s.row.purchase_order == name
		)
		po = order(name, company, lock=True)
		drafts = actions._current_drafts(po, PR, return_documents=True)
		if not drafts:
			continue
		draft = drafts[0]
		draft.check_permission("write")
		if (
			len(drafts) != 1
			or draft.is_return
			or draft.company != company
			or len({i.purchase_order_item for i in draft.items}) != len(draft.items)
			or draft.supplier != po.supplier
			or actions.receipt_shipment_references(draft.remarks)
			or frappe.db.exists("DLP Shipment Receipt", {"ref_type": PR, "reference": draft.name})
		):
			frappe.throw(_("请先核对已有入库草稿"))
		rows = {i.name: i for i in po.items}
		for item in draft.items:
			line = rows.get(item.purchase_order_item)
			if (
				not line
				or item.purchase_order != name
				or item.item_code != line.item_code
				or item.uom != line.uom
				or item.rejected_qty
				or item.get("serial_and_batch_bundle")
				or item.get("serial_no")
				or item.get("batch_no")
				or item.qty != line.qty - (line.received_qty or 0)
			):
				frappe.throw(_("草稿已调整或包含其他来源，请从原单核对后关联"))
		found[name] = draft
	return found


def _purchases(doc, selected, request_id, preview_only, drafts):
	by_item = {s.row.po_line: s for s in selected.values() if s.row.purchase_order}
	if not by_item:
		return []
	ref = doc.name + "/" + request_id
	groups = []
	for name, draft in drafts.items():
		items, labels = [], []
		for i in draft.items:
			key = i.purchase_order_item
			s = by_item.pop(key, None)
			if s:
				if s.qty > i.qty:
					frappe.throw(_("采购入库数量已变化，请刷新"))
				s.reference, s.ref_row, s.ref_type = draft.name, i.name, PR
				items.append(dict(key=key, qty=s.qty, warehouse=s.warehouse))
			else:
				items.append(dict(key=key, qty=0))
			labels.append(
				dict(
					item=i.item_code,
					before=i.qty,
					qty=s.qty if s else 0,
					warehouse=s.warehouse if s else None,
					previous_warehouse=i.warehouse,
				)
			)
		if any(s.row.purchase_order == name for s in by_item.values()):
			frappe.throw(_("草稿缺少本票订单行，请核对"))
		groups.append(dict(supplier=draft.supplier, receipt=draft.name, items=labels))
		if not preview_only:
			actions._save_document_draft(
				"Purchase Order",
				name,
				PR,
				{"items": items},
				draft.name,
				str(draft.modified),
				shipment_reference=ref,
			)
	if not by_item:
		return groups
	sources = [{"name": name} for name in sorted({s.row.purchase_order for s in by_item.values()})]
	preview = actions.preview_document_batch(sources, merge="shipment", shipment_reference=ref)
	changes, matched = [], set()
	for entry in preview["documents"]:
		draft = entry["document"]
		if draft.get("name"):
			frappe.throw(_("请先核对已有入库草稿"))
		items, labels = [], []
		for item in draft["items"]:
			key = item["key"]
			if key in by_item:
				s = by_item[key]
				matched.add(key)
				items.append(dict(key=key, qty=s.qty, warehouse=s.warehouse))
				labels.append(dict(item=s.row.item_code, qty=s.qty, warehouse=s.warehouse))
			else:
				items.append(dict(key=key, qty=0))
		changes.append(dict(items=items))
		groups.append(dict(supplier=draft.get("supplier"), items=labels))
	if set(by_item) != matched:
		frappe.throw(_("部分订单行不再可收，请刷新"))
	if preview_only:
		return groups
	saved = actions.record_document_batch(
		preview["sources"], changes, request_id, merge="shipment", shipment_reference=ref
	)
	for entry in saved["documents"]:
		receipt = frappe.get_doc(PR, entry["document"]["name"])
		for i in receipt.items:
			s = by_item.get(i.purchase_order_item)
			if not s or s.qty != i.qty:
				frappe.throw(_("采购入库数量已变化，请刷新"))
			s.reference, s.ref_row, s.ref_type = receipt.name, i.name, PR
	return groups


def _samples(doc, selected, request_id, company=None):
	items = [r for r in selected.values() if r.row.receive_mode == "样品入库"]
	if not items:
		return
	se = frappe.new_doc(STOCK)
	se.company = company or doc.company
	se.stock_entry_type = "Material Receipt"
	se.purpose = "Material Receipt"
	se.remarks = doc.name + "/" + request_id
	for s in items:
		item = frappe.get_doc("Item", s.row.item_code)
		item.check_permission("read")
		if not item.is_stock_item or item.disabled:
			frappe.throw(_("请选择库存物料"))
		s.record = se.append(
			"items",
			dict(
				item_code=item.name, qty=s.qty, uom=s.row.uom, t_warehouse=s.warehouse, project=s.row.project
			),
		)
	se.insert()
	for s in items:
		s.reference, s.ref_row, s.ref_type = se.name, s.record.name, STOCK


@frappe.whitelist(methods=["POST"])
def receive(
	name: str,
	modified: str,
	entries: str,
	request_id: str,
	note: str = "",
	preview: int = 1,
	draft_versions: str = "",
):
	if not re.fullmatch("[a-zA-Z0-9-]{16,60}", request_id):
		frappe.throw(_("无效的收货批号"))
	doc = load(name)
	prior = [i for i in doc.receipts if i.request_key == request_id]
	if prior:
		return {"documents": sorted({i.reference for i in prior if i.reference}), "reused": True}
	if doc.archive or doc.stage != "已到厂" or str(doc.modified) != modified:
		frappe.throw(_("请刷新物流单并核对到厂状态"))
	selected = _selection(doc, frappe.parse_json(entries))
	if len({s.row.po_line for s in selected.values() if s.row.po_line}) != sum(
		bool(s.row.po_line) for s in selected.values()
	):
		frappe.throw(_("收货明细重复或无效"))
	drafts = _drafts(doc, selected)
	versions = {d.name: str(d.modified) for d in drafts.values()}
	if not int(preview) and versions != (frappe.parse_json(draft_versions) if draft_versions else {}):
		frappe.throw(_("入库草稿已变化，请重新预览"))
	groups = []
	parts = defaultdict(dict)
	for key, s in selected.items():
		parts[s.row.delivery_company or doc.company][key] = s
	for company, part in parts.items():
		group_drafts = {k: d for k, d in drafts.items() if d.company == company}
		sub_id = request_id
		if len(parts) > 1:
			from hashlib import sha256

			sub_id = sha256((request_id + company).encode()).hexdigest()[:32]
		groups.extend(_purchases(doc, part, sub_id, int(preview), group_drafts))
		if not int(preview):
			_samples(doc, part, sub_id, company)
	if int(preview):
		return {"groups": groups, "draft_versions": versions}
	return _record(doc, selected, request_id, note)


def _record(doc, selected, request_id, note):
	for s in selected.values():
		if s.row.receive_mode != "直接签收" and not s.reference:
			frappe.throw(_("请核对原始入库凭证"))
		doc.append(
			"receipts",
			dict(
				line_id=s.row.name,
				method=s.row.receive_mode,
				qty=s.qty,
				description=(s.row.item_code or s.row.description)[:140],
				ref_type=s.ref_type,
				reference=s.reference,
				ref_row=s.ref_row,
				request_key=request_id,
				signature=note,
				receiver=frappe.session.user,
				received_at=now_datetime(),
			),
		)
	save_operation(doc)
	return {"documents": sorted({s.reference for s in selected.values() if s.reference})}


@frappe.whitelist(methods=["POST"])
def adopt(name: str, modified: str, receipt: str, preview: int = 1, receipt_modified: str = ""):
	"""Relate one whole existing voucher. Never rewrite an OA-generated draft or stock."""
	doc = load(name)
	voucher = frappe.get_doc(PR, receipt, for_update=True)
	voucher.check_permission("read")
	if voucher.docstatus == 0:
		voucher.check_permission("write")
	else:
		frappe.has_permission(PR, "create", throw=True)
	if (
		voucher.company not in {i.delivery_company or doc.company for i in doc.cargo}
		or doc.stage != "已到厂"
		or doc.archive
		or voucher.docstatus == 2
		or voucher.is_return
		or not voucher.items
	):
		frappe.throw(_("请核对收货公司、到厂状态及原入库单"))
	link = frappe.db.get_value(
		"DLP Shipment Receipt", {"reference": receipt, "ref_type": PR}, "parent", for_update=True
	)
	if link == name:
		return {"documents": [receipt], "reused": True}
	if link or actions.receipt_shipment_references(voucher.remarks or ""):
		frappe.throw(_("该入库单已关联物流，请核对原凭证"))
	if str(doc.modified) != modified or (not int(preview) and str(voucher.modified) != receipt_modified):
		frappe.throw(_("单据已更新，请刷新后重试"))
	rows = {
		i.local_line or i.po_line: i
		for i in doc.cargo
		if i.purchase_order and (i.delivery_company or doc.company) == voucher.company
	}
	remaining = quantities(doc)
	selected, items = {}, []
	for i in voucher.items:
		row = rows.get(i.purchase_order_item)
		if (
			not row
			or row.name in selected
			or (row.local_order or row.purchase_order) != i.purchase_order
			or i.item_code != row.item_code
			or i.uom != row.uom
			or i.get("rejected_qty")
			or _positive(i.qty) > Decimal(str(remaining[row.name]["remaining"]))
		):
			frappe.throw(_("原入库单行与本票订单、单位或剩余数量不符"))
		frappe.get_doc("Purchase Order", i.purchase_order).check_permission("read")
		selected[row.name] = frappe._dict(row=row, qty=i.qty, ref_type=PR, reference=receipt, ref_row=i.name)
		items.append(
			dict(order=i.purchase_order, item=i.item_code, qty=i.qty, uom=i.uom, warehouse=i.warehouse)
		)
	if int(preview):
		return {
			"items": items,
			"receipt_modified": str(voucher.modified),
			"submitted": bool(voucher.docstatus),
		}
	result = _record(doc, selected, frappe.generate_hash(length=24), _("关联已有采购入库"))
	if voucher.docstatus == 1 and frappe.conf.get("procurement_settlement_start"):
		from .procurement_acceptance import receipt_event

		receipt_event(voucher, "on_submit")
	return result


@frappe.whitelist(methods=["POST"])
def correct_signature(name: str, modified: str, receipt: str, reason: str):
	doc = load(name, modified)
	entry = next((r for r in doc.receipts if r.name == receipt), None)
	if not entry or entry.reference or entry.reversed_by or not reason.strip():
		frappe.throw(_("请核对签收记录并填写原因"))
	if entry.receiver != frappe.session.user:
		frappe.only_for(("Logistics Manager", "Stock Manager", "System Manager"))
	entry.reversed_by = frappe.session.user
	entry.signature = (entry.signature or "") + "\n" + reason
	save_operation(doc)
	return True


def validate_native(doc, method=None):
	if doc.is_new() or not frappe.db.exists("DocType", "DLP Shipment Receipt"):
		return
	links = frappe.get_all(
		"DLP Shipment Receipt",
		filters={"ref_type": doc.doctype, "reference": doc.name},
		fields=["ref_row", "line_id", "qty", "parent"],
	)
	if not links:
		return
	items = {r.name: r for r in doc.items}
	if (
		len(items) != len(links)
		or doc.get("is_return")
		or (doc.doctype == STOCK and doc.purpose != "Material Receipt")
	):
		frappe.throw(_("请按物流收货明细办理入库"))
	for link in links:
		item = items.get(link.ref_row)
		line = frappe.db.get_value(
			"DLP Shipment Line",
			link.line_id,
			["po_line", "local_line", "delivery_company", "item_code", "uom"],
			as_dict=True,
		)
		if (
			not item
			or item.qty != link.qty
			or item.item_code != line.item_code
			or item.uom != line.uom
			or doc.company
			!= (line.delivery_company or frappe.db.get_value("DLP Shipment", link.parent, "company"))
			or (
				doc.doctype == PR
				and (
					item.purchase_order_item != (line.local_line or line.po_line) or item.get("rejected_qty")
				)
			)
		):
			frappe.throw(_("入库内容与本票不符，请先撤回原草稿再办理"))
