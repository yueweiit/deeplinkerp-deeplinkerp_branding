"""Controls on native documents shared by Desk, imports and the maquila workspace."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import flt

ORDER = "Subcontracting Order"
RECEIPT = "Subcontracting Receipt"
PO = "Purchase Order"
PR = "Purchase Receipt"
PI = "Purchase Invoice"
BATCH = "custom_maquila_batch"
TRACK = ("request", "odt", "article", "source", "route", "step", "operation", "batch", "basis")
BASES = ("Accepted", "Processed")


def install():
	fields = []
	for key, label, link in (
		("request", "Production material request", "Material Request"),
		("odt", "ODT", None),
		("article", "Finished SKU", "Item"),
		("source", "MES recipe ID", None),
		("route", "MES route / BOM", None),
		("step", "MES operation ID", None),
		("operation", "MES operation", None),
		("batch", "Processing lot", None),
		("basis", "Processing fee basis", None),
	):
		fields.append(
			dict(
				fieldname="custom_maquila_" + key,
				label=label,
				fieldtype="Link" if link else "Data",
				options=link,
				read_only=1,
				no_copy=1,
				depends_on="eval:doc.custom_maquila_batch",
			)
		)
	create_custom_fields(
		{
			ORDER: fields,
			RECEIPT: [
				dict(
					fieldname="custom_maquila_rework",
					label="Units held for rework",
					fieldtype="Float",
					non_negative=1,
					no_copy=1,
					read_only=1,
					depends_on="eval:doc.custom_maquila_rework",
				),
				dict(
					fieldname="custom_maquila_finished",
					label="Reworked units inspected",
					fieldtype="Float",
					non_negative=1,
					no_copy=1,
					read_only=1,
					depends_on="eval:doc.custom_maquila_finished",
				),
			],
		},
		update=True,
	)


def check(condition, reason):
	if not condition:
		frappe.throw(_(reason))


def tracked(name):
	return name and frappe.get_meta(ORDER).has_field(BATCH) and frappe.db.get_value(ORDER, name, BATCH)


def close(left, right):
	return abs(flt(left) - flt(right)) < 0.000001


def billed_qty(item, basis):
	return item.qty if basis == "Accepted" else item.received_qty


def get_order(name, *, write=False):
	order = frappe.get_doc(ORDER, name, for_update=write)
	order.check_permission("read")
	check(order.docstatus == 1 and order.get(BATCH), "Select a submitted processing order.")
	return order


def stage_filters(company=None, sku=None):
	filters = {"docstatus": 1, "is_active": 1}
	if company:
		filters["company"] = company
	if sku:
		filters["item"] = sku
	return filters


def require_stage_bom(company, sku, name=None):
	check(
		sku and frappe.db.exists("Item", {"name": sku, "is_sub_contracted_item": 1, "disabled": 0}),
		"Enable subcontracting on the output SKU before placing this order.",
	)
	filters = stage_filters(company, sku)
	if name is not None:
		filters["name"] = name
	check(
		company and frappe.db.exists("BOM", filters),
		"Submit an active stage BOM for the output SKU in this company before subcontracting.",
	)


class StageProcessingOrder:
	def create_raw_materials_supplied_or_received(self, raw_material_table="supplied_items"):
		old = self.get_doc_before_save()
		locations = self.flags.maquila_locations
		if old and old.get(BATCH) and not locations:
			locations = {r.rm_item_code: r.reserve_warehouse for r in old.supplied_items}
		super().create_raw_materials_supplied_or_received(raw_material_table)
		if self.get(BATCH) and locations:
			for raw in self.supplied_items:
				if raw.rm_item_code in locations:
					raw.reserve_warehouse = locations[raw.rm_item_code]

	def calculate_supplied_items_qty_and_amount(self):
		# Mapping uses the global default before the workspace can set its lot fields.
		if self.is_new() and self.purchase_order:
			from .procurement_stage_bom import registered

			by_line = dict(
				frappe.db.get_values(
					"Purchase Order Item",
					{"parent": self.purchase_order, "bom": ["is", "set"]},
					["name", "bom"],
				)
			)
			for item in self.items:
				name = by_line.get(item.purchase_order_item)
				if name and registered(name):
					item.bom = name
		super().calculate_supplied_items_qty_and_amount()


class FactoryStageBOM:
	"""ERPNext otherwise sets the first submitted BOM as this item's default across all companies."""

	def manage_default_bom(self):
		from .mes_bom_register import register_action

		if not (register_action.get() or "").startswith("stage-"):
			return super().manage_default_bom()


def validate_stage(doc, method=None):
	if doc.doctype == PO:
		if doc.docstatus == 1 and doc.is_subcontracted and not doc.is_old_subcontracting_flow:
			from . import procurement_stage_bom as stages

			for row in doc.items:
				if data := stages.registered(row.bom):
					stages.validate_current(row.bom, data, doc.company, row.fg_item)
			for sku in {r.fg_item for r in doc.items}:
				require_stage_bom(doc.company, sku)
	elif doc.docstatus != 2:
		for row in doc.items:
			require_stage_bom(doc.company, row.item_code, row.bom or "")


def validate_order(doc, method=None):
	old = doc.get_doc_before_save()
	if old and old.get(BATCH):
		check(
			all(doc.get("custom_maquila_" + k) == old.get("custom_maquila_" + k) for k in TRACK)
			and doc.purchase_order == old.purchase_order,
			"Processing lot references cannot be changed.",
		)
	from . import procurement_stage_bom as stages

	if not doc.get(BATCH):
		if doc.docstatus != 2:
			check(not any(stages.registered(r.bom) for r in doc.items), stages.MISMATCH)
		return
	from .procurement_subcontract import production_context, purchase, source_line

	po = purchase(doc.purchase_order, lock=True)
	check(
		doc.company == po.company
		and doc.supplier == po.supplier
		and doc.supplier_warehouse == po.supplier_warehouse
		and len(doc.items) == len(doc.service_items) == 1
		and doc.supplied_items,
		"One processing lot must match one purchase line and its supplier warehouse.",
	)
	item, service = doc.items[0], doc.service_items[0]
	line = source_line(po, item.purchase_order_item)
	check(
		item.qty * line.qty / line.fg_item_qty <= line.qty - line.subcontracted_qty + 0.000001
		and item.item_code == line.fg_item
		and service.item_code == line.item_code
		and service.purchase_order_item == line.name
		and item.qty > 0
		and close(service.rate, line.rate)
		and close(item.service_cost_per_qty, line.rate * line.qty / line.fg_item_qty)
		and doc.custom_maquila_basis in BASES,
		"The processing rate or SKU differs from the purchase order.",
	)
	bom = frappe.get_doc("BOM", item.bom)
	bom.check_permission("read")
	check(
		bom.company == po.company
		and bom.docstatus == 1
		and bom.is_active
		and bom.item == item.item_code
		and close(bom.cost_allocation_per, 100)
		and not bom.get("secondary_items"),
		"Select an active single-output stage BOM of the same factory.",
	)
	check(
		not frappe.db.get_value(
			ORDER,
			{
				"purchase_order": po.name,
				BATCH: doc.get(BATCH),
				"custom_maquila_article": doc.custom_maquila_article,
				"custom_maquila_step": doc.custom_maquila_step,
				"docstatus": ["<", 2],
				"name": ["!=", doc.name],
			},
			for_update=True,
		),
		"This processing lot already exists.",
	)
	stages.validate_batch(doc, item, line)
	if stages.registered(item.bom):
		from .maquila_issue import check_stock

		check_stock(doc)
	if doc.is_new() or doc.docstatus == 1:
		context = production_context(
			po,
			line,
			doc.custom_maquila_request,
			doc.custom_maquila_article,
			doc.custom_maquila_source,
			doc.custom_maquila_step,
		)
		from .maquila_orders import check_lot

		check_lot(po, line, context)
		if doc.is_new():
			for k, value in context.items():
				doc.set("custom_maquila_" + k, value)
		else:
			check(
				all(doc.get("custom_maquila_" + k) == v for k, v in context.items()),
				"The MES route or ODT has changed. Check the production order.",
			)


def stage_consumption(order, rows, quantity):
	"""Balance the last receipt to the issued quantity, not the sum of rounded slices."""
	from .procurement_stage_bom import doses, registered

	data = registered(order.items[0].bom)
	if not data:
		return None
	cumulative = sum(r.received_qty for r in rows) + quantity
	consumed = material_qty(order.supplied_items, "consumed_qty")
	if not cumulative:
		return {k: -v for k, v in consumed.items()}
	return {k: flt(target - consumed[k], 9) for k, _, target in doses(data, cumulative)}


class ProcessingReceipt:
	"""ERPNext also calls this calculation on stock ledger reposts."""

	def _get_materials_from_bom(self, item_code, bom_no, exploded_item=0):
		rows = super()._get_materials_from_bom(item_code, bom_no, exploded_item)
		if len(self.items) != 1 or self.docstatus == 2:
			return rows
		item = self.items[0]
		if not item.received_qty or item.bom != bom_no or not tracked(item.subcontracting_order):
			return rows
		order = get_order(item.subcontracting_order)
		prior = receipts(order.name)
		if self.get("_action") == "submit":
			prior = [r for r in prior if r.parent != self.name]
		elif any(r.parent == self.name for r in prior):
			return rows
		expected = stage_consumption(order, prior, item.received_qty)
		if expected is not None:
			for row in rows:
				if row.rm_item_code in expected:
					row.qty_consumed_per_unit = expected[row.rm_item_code] / item.received_qty
		return rows

	def calculate_items_qty_and_amount(self):
		super().calculate_items_qty_and_amount()
		for item in self.items:
			if not item.bom or not item.qty or not tracked(item.subcontracting_order):
				continue
			basis = frappe.db.get_value(ORDER, item.subcontracting_order, "custom_maquila_basis")
			# The native rate spreads raw material and service over received units.
			# Only adjust the service component. Preserve loss absorption and landed costs.
			excess = (item.received_qty - billed_qty(item, basis)) * flt(item.service_cost_per_qty)
			item.amount -= excess
			item.rate = item.amount / item.qty
			self.total -= excess


def material_qty(rows, field):
	result = defaultdict(float)
	for row in rows:
		result[row.rm_item_code] += flt(row.get(field))
	return result


def materials(order):
	sent = material_qty(order.supplied_items, "total_supplied_qty")
	used = material_qty(order.supplied_items, "consumed_qty")
	return {code: flt(sent[code] - used[code], 9) for code in sent}


def receipts(name, lock=False):
	orders = ["in", name] if isinstance(name, list) else name
	return frappe.db.get_values(
		RECEIPT + " Item",
		filters={"subcontracting_order": orders, "docstatus": 1},
		as_dict=True,
		fieldname=[
			"parent",
			"name",
			"subcontracting_order",
			"qty",
			"process_loss_qty",
			"rejected_qty",
			"received_qty",
			"service_cost_per_qty",
			"amount",
			"subcontracting_receipt_item",
		],
		for_update=lock,
	)


def rework_balance(docs):
	return sum(flt(d.custom_maquila_rework) - flt(d.custom_maquila_finished) for d in docs)


def held(rows):
	names = [r.parent for r in rows]
	if not names:
		return 0
	return rework_balance(
		frappe.get_all(
			RECEIPT,
			filters={"name": ["in", names], "docstatus": 1},
			fields=["custom_maquila_rework", "custom_maquila_finished"],
		)
	)


def net_accepted(row, rows):
	return row.qty + sum(r.qty for r in rows if r.subcontracting_receipt_item == row.name)


def validate_movement(doc, method=None):
	if not tracked(doc.subcontracting_order):
		return
	order = get_order(doc.subcontracting_order, write=True)
	check(order.company == doc.company, "The processing company does not match.")
	balance = materials(order)
	sources = {r.name: r for r in order.supplied_items}
	for item in doc.items:
		raw = sources.get(item.sco_rm_detail)
		check(
			raw
			and raw.rm_item_code == item.item_code
			and item.transfer_qty > 0
			and (item.s_warehouse if doc.is_return else item.t_warehouse) == order.supplier_warehouse,
			"Use the supplier warehouse and supplied items of this processing lot.",
		)
		balance[item.item_code] += (
			item.transfer_qty * (-1 if doc.is_return else 1) * (-1 if method == "before_cancel" else 1)
		)
	_check_supply(order, balance, held(receipts(order.name)))
	if not doc.is_return and method != "before_cancel":
		from .maquila_issue import check_stock
		from .procurement_stage_bom import registered

		if registered(order.items[0].bom):
			check_stock(order, doc.items)


def _check_supply(order, balance, rework):
	required = material_qty(order.supplied_items, "required_qty")
	check(
		all(balance[k] + 0.000001 >= required[k] * rework / order.items[0].qty for k in required),
		"This lot does not have enough stock at the supplier.",
	)


def validate_receipt(doc, method=None):
	names = {i.subcontracting_order for i in doc.items if tracked(i.subcontracting_order)}
	if not names:
		check(
			not doc.get("custom_maquila_rework") and not doc.get("custom_maquila_finished"),
			"Select a submitted processing order.",
		)
		return
	check(len(doc.items) == 1, "Receive each processing lot separately.")
	order = get_order(names.pop(), write=True)
	item, fg = doc.items[0], order.items[0]
	check(
		(
			doc.company,
			doc.supplier,
			doc.supplier_warehouse,
			item.purchase_order,
			item.purchase_order_item,
			item.subcontracting_order_item,
			item.item_code,
			item.bom,
		)
		== (
			order.company,
			order.supplier,
			order.supplier_warehouse,
			order.purchase_order,
			fg.purchase_order_item,
			fg.name,
			fg.item_code,
			fg.bom,
		)
		and close(item.service_cost_per_qty, fg.service_cost_per_qty),
		"The processing rate or SKU differs from the purchase order.",
	)
	rows = receipts(order.name, lock=True)
	rework = flt(doc.get("custom_maquila_rework"))
	finished = flt(doc.get("custom_maquila_finished"))
	pending = held(rows)
	if method == "before_cancel":
		check(
			pending - rework + finished >= 0
			and not frappe.db.exists(
				PR + " Item", {"subcontracting_receipt_item": item.name, "docstatus": ["<", 2]}
			),
			"Reverse downstream processing documents first.",
		)
		check(
			sum(r.received_qty for r in rows) - item.received_qty + pending - rework + finished
			<= fg.qty + 0.000001,
			"Reverse downstream processing documents first.",
		)
		reversed_use = material_qty(doc.supplied_items, "consumed_qty")
		free = materials(order)
		_check_supply(order, {k: free[k] + reversed_use[k] for k in free}, pending - rework + finished)
		return
	check(0 <= finished <= min(pending, max(0, item.received_qty)), "Check the quantity held for rework.")
	if doc.is_return:
		original = next(
			(
				r
				for r in rows
				if r.name == item.subcontracting_receipt_item and r.parent == doc.return_against
			),
			None,
		)
		check(
			original
			and original.qty > 0
			and not item.rejected_qty
			and not item.process_loss_qty
			and item.qty < 0
			and net_accepted(original, rows) + item.qty >= 0
			and not rework
			and item.warehouse == frappe.db.get_value(RECEIPT + " Item", original.name, "warehouse"),
			"Return only accepted units against their original receipt.",
		)
		check(
			not frappe.db.exists(
				PR + " Item", {"subcontracting_receipt_item": original.name, "docstatus": ["<", 2]}
			),
			"Reverse the linked processing bill and service receipt before returning goods.",
		)
	else:
		check(
			item.qty > 0 and min(rework, flt(item.rejected_qty), flt(item.process_loss_qty)) >= 0,
			"Enter accepted units and non-negative rejects, loss and rework.",
		)
		if item.rejected_qty:
			check(
				item.rejected_warehouse
				and item.rejected_warehouse not in (item.warehouse, order.supplier_warehouse),
				"Select a separate warehouse for rejected units.",
			)
	check(
		sum(r.received_qty for r in rows) + item.received_qty + pending + rework - finished
		<= fg.qty + 0.000001,
		"The processing lot quantity has been exceeded.",
	)
	used = material_qty(doc.supplied_items, "consumed_qty")
	free = materials(order)
	required = material_qty(order.supplied_items, "required_qty")
	expected = stage_consumption(order, rows, item.received_qty)
	if expected is None:
		expected = {k: v * item.received_qty / fg.qty for k, v in required.items()}
	check(
		set(used) == set(required) == set(expected) and all(close(used[k], expected[k]) for k in required),
		"Check the material consumption against the stage BOM.",
	)
	_check_supply(order, {k: free[k] - used[k] for k in required}, pending + rework - finished)


def _managed_lines(items, field):
	lines = {r.get(field) for r in items if r.get(field)}
	orders = {r.purchase_order for r in items if r.purchase_order}
	if not lines and not orders:
		return set(), set()
	# Match native purchase lines in one query, even when the parent link is absent.
	rows = frappe.db.sql(
		"""
		select i.purchase_order_item, o.purchase_order from `tabSubcontracting Order` o
		join `tabSubcontracting Order Item` i on i.parent = o.name
		where (i.purchase_order_item in %(lines)s or o.purchase_order in %(orders)s)
			and o.docstatus < 2 and ifnull(o.custom_maquila_batch,'') != ''
	""",
		{"lines": tuple(lines) or ("",), "orders": tuple(orders) or ("",)},
	)
	return {r[0] for r in rows}, {r[1] for r in rows}


def target_qty(source, rows, basis):
	return billed_qty(source, basis) + sum(
		r.qty for r in rows if r.subcontracting_receipt_item == source.name
	)


def normalize_service_receipt(doc, method=None):
	if doc.is_return or not doc.is_new():
		return
	for row in doc.items:
		ref = row.subcontracting_receipt_item
		if not ref:
			continue
		name = frappe.db.get_value(RECEIPT + " Item", ref, "subcontracting_order")
		if not tracked(name):
			continue
		order = get_order(name)
		rows = receipts(name)
		source = next((r for r in rows if r.name == ref and r.qty > 0), None)
		check(source, "Select a submitted processing receipt.")
		# This PR represents only the non-stock service. Rejects were already booked in the SCR.
		row.qty = row.received_qty = (
			target_qty(source, rows, order.custom_maquila_basis)
			* order.items[0].subcontracting_conversion_factor
		)
		row.rejected_qty = 0
		row.rejected_warehouse = None


def _check_single_link(doc, field, ref):
	check(
		not frappe.db.get_value(
			doc.doctype + " Item",
			{field: ref, "docstatus": ["<", 2], "parent": ["!=", doc.name]},
			for_update=True,
		),
		"A settlement already exists for this processing receipt.",
	)


def validate_settlement(doc, method=None):
	"""No manual PO invoicing, surplus, duplicate or cross-lot billing on a tracked line."""
	from .maquila_orders import validate_service

	validate_service(doc)
	if not frappe.get_meta(ORDER).has_field(BATCH):
		return
	is_pr = doc.doctype == PR
	lines, orders = _managed_lines(doc.items, "purchase_order_item" if is_pr else "po_detail")
	details = {r.pr_detail for r in doc.items if not is_pr and r.pr_detail}
	links = (
		{
			r.name: r
			for r in frappe.get_all(
				PR + " Item",
				filters={"name": ["in", sorted(details)]},
				fields=[
					"name",
					"parent",
					"docstatus",
					"subcontracting_receipt_item",
					"purchase_order_item",
					"qty",
				],
			)
		}
		if details
		else {}
	)
	seen = set()
	for row in doc.items:
		po_line = row.purchase_order_item if is_pr else row.po_detail
		source = row if is_pr else links.get(row.pr_detail)
		ref = source and source.subcontracting_receipt_item
		name = frappe.db.get_value(RECEIPT + " Item", ref, "subcontracting_order") if ref else None
		if not tracked(name):
			check(
				po_line not in lines and (po_line or row.purchase_order not in orders),
				"Receive the processing lot before settling its service fee.",
			)
			continue
		check(
			not doc.is_return and ref not in seen and (is_pr or not doc.update_stock),
			"Reverse downstream processing documents first.",
		)
		seen.add(ref)
		order = get_order(name, write=True)
		rows = receipts(name, lock=True)
		scr = next((r for r in rows if r.name == ref and r.qty > 0), None)
		check(scr, "Select a submitted processing receipt.")
		frappe.get_doc(RECEIPT, scr.parent).check_permission("read")
		po = frappe.get_doc(PO, order.purchase_order)
		po.check_permission("read")
		line = next(i for i in po.items if i.name == order.items[0].purchase_order_item)
		expected = target_qty(scr, rows, order.custom_maquila_basis) * line.qty / line.fg_item_qty
		check(
			(doc.company, doc.supplier, doc.currency, row.item_code, row.purchase_order, po_line, row.uom)
			== (po.company, po.supplier, po.currency, line.item_code, po.name, line.name, line.uom)
			and close(row.rate, line.rate)
			and close(row.net_rate, line.net_rate)
			and close(row.qty, expected)
			and expected > 0
			and not row.rejected_qty
			and close(row.conversion_factor, line.conversion_factor),
			"Settle only the agreed processing quantity and rate.",
		)
		if is_pr:
			_check_single_link(doc, "subcontracting_receipt_item", ref)
		else:
			check(
				source.docstatus == 1
				and row.purchase_receipt == source.parent
				and source.purchase_order_item == po_line
				and close(source.qty, expected),
				"Use the submitted processing service receipt.",
			)
			frappe.get_doc(PR, source.parent).check_permission("read")
			_check_single_link(doc, "pr_detail", row.pr_detail)
