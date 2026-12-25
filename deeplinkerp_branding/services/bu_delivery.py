"""Project confirmed physical receipts onto the signing PO, never create stock here."""

from collections import defaultdict
from decimal import Decimal

import frappe

from .procurement_agency import cents


def cross_rows(**filters):
	line = frappe.qb.DocType("DLP Shipment Line")
	ref = frappe.qb.DocType("DLP Shipment Receipt")
	item = frappe.qb.DocType("Purchase Receipt Item")
	q = (
		frappe.qb.from_(line)
		.join(ref)
		.on((ref.line_id == line.name) & (ref.parent == line.parent))
		.join(item)
		.on((item.name == ref.ref_row) & (item.parent == ref.reference))
		.where(
			(ref.ref_type == "Purchase Receipt")
			& (item.docstatus == 1)
			& (line.source_company != line.delivery_company)
			& (line.local_line == item.purchase_order_item)
			& (line.local_order == item.purchase_order)
			& (line.item_code == item.item_code)
			& (line.uom == item.uom)
			& (ref.qty == item.qty)
			& (ref.reversed_by.isnull() | (ref.reversed_by == ""))
		)
		.select(
			line.purchase_order,
			line.po_line,
			line.local_order,
			line.delivery_company,
			line.parent.as_("shipment"),
			item.parent,
			item.name,
			item.qty,
			item.returned_qty,
			item.conversion_factor,
			item.item_code,
			item.uom,
			item.purchase_order_item,
		)
	)
	for field, values in filters.items():
		if not values:
			return []
		q = q.where((item.parent if field == "receipts" else line[field]).isin(list(values)))
	return q.distinct().run(as_dict=True)


def balances(po):
	lines = {
		r.name: r
		for r in frappe.get_all(
			"Purchase Order Item",
			filters={"parent": po.name},
			fields=["name", "qty", "net_rate", "uom", "conversion_factor", "item_code"],
		)
	}
	by_doc, received = {}, defaultdict(Decimal)

	def add(row, key, qty, **extra):
		line = lines.get(key)
		if not line or line.item_code != row.item_code:
			return
		received[key] += qty
		entry = by_doc.setdefault(row.parent, dict(name=row.parent, value=Decimal(0), **extra))
		entry["value"] += qty * Decimal(str(line.net_rate))

	for row in frappe.get_all(
		"Purchase Receipt Item",
		filters={"docstatus": 1, "purchase_order": po.name},
		fields=["parent", "purchase_order_item", "stock_qty", "item_code"],
	):
		line = lines.get(row.purchase_order_item)
		if line and line.conversion_factor:
			add(row, line.name, Decimal(str(row.stock_qty)) / Decimal(str(line.conversion_factor)))
	refs = cross_rows(purchase_order=[po.name])
	returned = returned_stock([r.name for r in refs])
	for row in refs:
		if row.po_line in lines and row.uom == lines[row.po_line].uom:
			add(
				row,
				row.po_line,
				net_row(row, returned),
				shipment=row.shipment,
				company=row.delivery_company,
				local=row.local_order,
			)
	for row in by_doc.values():
		row["amount"] = cents(row.pop("value"))
	return list(by_doc.values()), received


def validate_claim(doc):
	"""Serialize claims for a BU line shared by the signing and receiving companies."""
	from . import procurement_sourcing_record as rec
	from .operations import _check

	invoice = doc.doctype == "Purchase Invoice"
	keys = {r.po_detail if invoice else r.purchase_order_item for r in doc.items} - {None, ""}
	if not keys:
		return
	cargo = frappe.get_all(
		"DLP Shipment Line",
		or_filters=[["po_line", "in", list(keys)], ["local_line", "in", list(keys)]],
		fields=["po_line", "local_line", "source_company", "delivery_company", "purchase_order"],
	)
	paths = defaultdict(dict)
	for line in cargo:
		if line.local_line and line.source_company != line.delivery_company:
			paths[line.purchase_order][line.local_line] = line.po_line
	if not paths:
		return
	for link in frappe.get_all(
		rec.ORDER_LINK,
		filters={"purchase_order": ["in", sorted(paths)]},
		fields=["purchase_order", "parent"],
		order_by="purchase_order asc",
	):
		if not frappe.db.exists(
			rec.REQUEST, {"name": link.parent, "status": "Ordered", "payload": ["like", '%"unit":%']}
		):
			continue
		po = frappe.get_doc("Purchase Order", link.purchase_order, for_update=True)
		mapping = paths[po.name]
		lines = {r.name: r for r in po.items if r.name in mapping.values()}
		_, received = balances(po)
		billed = defaultdict(Decimal)
		if invoice:
			if doc.supplier != po.supplier:
				continue
			for r in frappe.get_all(
				"Purchase Invoice Item",
				filters={
					"docstatus": 1,
					"po_detail": ["in", list(lines) + list(mapping)],
					"parent": ["!=", doc.name],
				},
				fields=["po_detail", "qty", "uom", "parent"],
			):
				if frappe.db.get_value("Purchase Invoice", r.parent, "supplier") == doc.supplier:
					billed[mapping.get(r.po_detail, r.po_detail)] += Decimal(str(r.qty))
		for row in doc.items:
			key = row.po_detail if invoice else row.purchase_order_item
			source = mapping.get(key, key)
			if source not in lines:
				continue
			_check(
				row.uom == lines[source].uom and (not invoice or not doc.update_stock),
				"跨公司收货请按原单位从物流入库",
				"Recibe por logística con la unidad original",
			)
			qty = Decimal(str(row.qty))
			if invoice:
				billed[source] += qty
				_check(
					billed[source] <= received[source] and (key not in mapping or row.pr_detail),
					"两家公司合计开票不得超过已入库量，当地开票须关联收货单",
					"La facturación conjunta no puede superar lo recibido. Vincula la recepción local.",
				)
			else:
				received[source] += qty
				_check(
					received[source] <= Decimal(str(lines[source].qty)),
					"两家公司合计收货超过原订单数量",
					"La recepción conjunta supera la orden original",
				)


def covered(pi, po):
	"""Accept a local receipt or a signing-company bill, but never bill the same delivery twice."""
	imports = {r.name: r for r in cross_rows(purchase_order=[po.name])}
	direct = {
		r.name: r
		for r in frappe.get_all(
			"Purchase Receipt Item",
			filters={"docstatus": 1, "purchase_order": po.name},
			fields=["name", "parent", "item_code", "qty", "purchase_order_item", "conversion_factor"],
		)
	}
	receipts = {**direct, **imports}
	returns = returned_stock(list(receipts))
	cross = {r.po_line for r in imports.values()}
	for item in pi.items:
		row = receipts.get(item.pr_detail)
		if row:
			if (
				row.parent != item.purchase_receipt
				or row.item_code != item.item_code
				or (row.delivery_company or po.company) != pi.company
				or item.qty <= 0
				or Decimal(str(item.qty)) > net_row(row, returns)
				or item.purchase_order not in (None, "", row.local_order or po.name)
			):
				return False
		elif (
			item.pr_detail
			or item.purchase_receipt
			or item.po_detail not in cross
			or item.purchase_order != po.name
			or pi.company != po.company
			or item.qty <= 0
		):
			return False
	if not imports:
		return True
	_, received = balances(po)
	billed = defaultdict(Decimal)
	for row in frappe.get_all(
		"Purchase Invoice Item",
		filters={"docstatus": 1},
		or_filters=[["purchase_order", "=", po.name], ["pr_detail", "in", list(imports)]],
		fields=["pr_detail", "po_detail", "qty"],
	):
		key = imports[row.pr_detail].po_line if row.pr_detail in imports else row.po_detail
		billed[key] += Decimal(str(row.qty))
	return all(0 <= qty <= received[key] for key, qty in billed.items())


def net_quantities(names):
	"""Authorized signing orders only. Count submitted receipts, including negative return lines."""
	totals = defaultdict(Decimal)
	if not names:
		return totals
	line = frappe.qb.DocType("Purchase Order Item")
	item = frappe.qb.DocType("Purchase Receipt Item")
	for row in (
		frappe.qb.from_(item)
		.join(line)
		.on(
			(item.purchase_order_item == line.name)
			& (item.purchase_order == line.parent)
			& (item.item_code == line.item_code)
		)
		.where((item.docstatus == 1) & line.parent.isin(names))
		.select(line.name, line.conversion_factor, item.stock_qty)
	).run(as_dict=True):
		if row.conversion_factor:
			totals[row.name] += Decimal(str(row.stock_qty)) / Decimal(str(row.conversion_factor))
	refs = cross_rows(purchase_order=names)
	returns = returned_stock([ref.name for ref in refs])
	for ref in refs:
		totals[ref.po_line] += net_row(ref, returns)
	return totals


def net_row(row, returns):
	return Decimal(str(row.qty)) - returns[row.name] / Decimal(str(row.conversion_factor))


def returned_stock(keys):
	"""Accepted goods only. ERPNext returned_qty includes rejected stock."""
	totals = defaultdict(Decimal)
	if keys:
		for row in frappe.get_all(
			"Purchase Receipt Item",
			fields=["purchase_receipt_item", "stock_qty"],
			filters={"docstatus": 1, "purchase_receipt_item": ["in", keys], "stock_qty": ["<", 0]},
		):
			totals[row.purchase_receipt_item] += abs(Decimal(str(row.stock_qty)))
	return totals
