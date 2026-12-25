"""Resolve MES stock receipts to the actual supplying factory before the native receipt is created."""

import frappe
from frappe import _

from .lemos_orders import company_account, single_order_producer
from .mexico_factory import LEMOS, SUFFIX, branch_for, stock_catalog
from .mexico_stock_migration import ensure_warehouse, holding_warehouse, posting_parent, warehouse_index

_MIGRATION = object()


def assignments(items):
	catalog = stock_catalog()
	if not catalog:
		frappe.throw(_("No se pudo consultar el catálogo de productos MES."))
	codes = {r.get("item_code") for r in items if r.get("item_code")}
	masters = (
		frappe.get_all(
			"Item",
			filters={"name": ["in", sorted(codes)]},
			fields=["name", "item_group", "custom_mes_bom_product", "item_name"],
			limit_page_length=0,
		)
		if codes
		else []
	)
	return {
		m.name: catalog.assign(m.name, m.item_group, m.custom_mes_bom_product, m.item_name) for m in masters
	}


def factory_order(order, company):
	if not order:
		return None
	if order.get("custom_factory_parent") or not order.get("custom_delegated_fulfilment"):
		if (single_order_producer(order) or order.company) != company:
			frappe.throw(_("Falta el pedido de la fábrica {0} para la recepción.").format(company))
		return order
	child = frappe.db.get_value(
		"Sales Order", {"custom_factory_parent": order.name, "company": company, "docstatus": 1}, "name"
	)
	if not child:
		frappe.throw(_("Falta el pedido de la fábrica {0} para la recepción.").format(company))
	target = frappe.get_doc("Sales Order", child)
	target.check_permission("read")
	return target


def route_native_receipt(data, order):
	"""Called by the authenticated native producer. The source key remains unique across retries."""
	from mes_integration.mes_integration.stock_entry import (
		MES_RECEIPT_STOCK_ENTRY_TYPES,
		lock_mes_receipt_idempotency,
	)

	source = data.get("company") or order.company
	data.pop("custom_factory_receipt_origin", None)
	if source not in (*SUFFIX, LEMOS):
		return order
	number = (data.get("custom_stock_entry_no") or "").strip()
	with lock_mes_receipt_idempotency("MX factory receipt route", number):
		existing = (
			frappe.db.sql(
				"""SELECT name, company FROM `tabStock Entry`
			WHERE custom_stock_entry_no=%s AND custom_mes_receipt=1 AND stock_entry_type IN %s
			AND COALESCE(NULLIF(custom_factory_receipt_origin,''),company)=%s ORDER BY name FOR UPDATE""",
				(number, tuple(sorted(MES_RECEIPT_STOCK_ENTRY_TYPES)), source),
				as_dict=True,
			)
			if number
			else []
		)
		if len(existing) > 1:
			frappe.throw(_("El número MES {0} ya identifica varias recepciones de origen.").format(number))
		if existing and existing[0].company == source:
			return order
		owners = {a.company for a in assignments(data.get("items") or []).values() if a.company}
		if len(owners) > 1:
			frappe.throw(
				_("Separe las recepciones de fábricas distintas e indique un número MES para cada una.")
			)
		owner = next(iter(owners), source)
		if (
			(existing and existing[0].company != owner)
			or source not in (order.company, owner)
			or owner not in SUFFIX
		):
			frappe.throw(_("La empresa de la recepción no corresponde al pedido original."))
		if not frappe.has_permission("Company", "read", doc=owner):
			raise frappe.PermissionError
		order = factory_order(order, owner)
		if owner != source:
			data["custom_factory_receipt_origin"] = source
		data["company"] = owner
	return order


def receipt_locations(data):
	from custom_filters.warehouse_query import warehouse_location_code

	owner = data.get("company")
	if owner not in SUFFIX:
		return
	locations = warehouse_index()
	identities = assignments(data.get("items", []))
	for row in data.get("items", []):
		identity = identities.get(row.get("item_code"))
		if not identity:
			continue
		if identity.company and identity.company != owner:
			frappe.throw(_("El material {0} corresponde a otra fábrica.").format(row.get("item_code")))
		stage = identity.category or "material"
		warehouse = row.get("t_warehouse") or data.get("to_warehouse")
		old = (
			frappe.db.get_value(
				"Warehouse",
				warehouse,
				["company", "parent_warehouse", "warehouse_name", "disabled", "is_group"],
				as_dict=True,
			)
			if warehouse
			else None
		)
		if old and old.company not in SUFFIX:
			frappe.throw(_("El almacén de destino no pertenece a la fábrica."))
		branch = branch_for(old.parent_warehouse, old.company) if old else ""
		if old and not old.disabled and not old.is_group and old.company == owner and branch == stage:
			row["t_warehouse"] = warehouse
			continue
		slot = (
			warehouse_location_code(old.warehouse_name)
			if old and branch == stage and not old.disabled and not old.is_group
			else ""
		)
		target = locations.get((owner, stage, slot)) if slot else None
		if not target:
			target = holding_warehouse(owner, stage)
			ensure_warehouse(target, owner, posting_parent(stage, owner), False)
		row["t_warehouse"] = target
	if data.get("to_warehouse"):
		targets = {r.get("t_warehouse") for r in data.get("items", [])}
		data["to_warehouse"] = targets.pop() if len(targets) == 1 else None


def protect_origin(doc, method=None):
	old = doc.get_doc_before_save()
	origin = doc.get("custom_factory_receipt_origin")
	if (origin or "") == ((old.get("custom_factory_receipt_origin") if old else None) or ""):
		return
	if doc.flags.get("factory_receipt_migration") is _MIGRATION:
		return
	if doc.is_new() and not old:
		if doc.flags.get("mes_receipt_request"):
			from mes_integration.mes_integration.stock_entry import is_mes_api_user

			if is_mes_api_user():
				return
		elif _is_manual_stock_default(doc, origin):
			# Frappe also defaults read-only Company links for single-company users.
			doc.custom_factory_receipt_origin = None
			return
	raise frappe.PermissionError


def _is_manual_stock_default(doc, origin):
	from frappe.utils import cint
	from mes_integration.mes_integration.stock_entry import is_mes_api_user, is_mes_receipt_stock_entry

	if doc.stock_entry_type == "Material Issue":
		# The MES receipt classifier does not apply to issues.
		if cint(doc.get("custom_mes_receipt")) or is_mes_api_user():
			return False
	elif doc.stock_entry_type != "Material Receipt" or is_mes_receipt_stock_entry(doc):
		return False
	return (
		not doc.get("custom_stock_entry_no")
		and not doc.get("custom_mes_receipt_request_hash")
		and origin == doc.company
		and origin == frappe.new_doc("Stock Entry", as_dict=True).get("custom_factory_receipt_origin")
	)


def migrate_draft(name):
	doc = frappe.get_doc("Stock Entry", name, for_update=True)
	if (
		doc.docstatus
		or doc.company not in SUFFIX
		or doc.purpose != "Material Receipt"
		or doc.work_order
		or doc.from_bom
	):
		return "out_of_scope"
	if doc.get("custom_mes_receipt_request_hash") or doc.get("custom_mes_status") == "Pushed":
		return "retained_source"
	if any(
		r.s_warehouse
		or r.material_request
		or r.get("batch_no")
		or r.get("serial_no")
		or r.get("serial_and_batch_bundle")
		for r in doc.items
	):
		return "linked_source"
	entries = assignments(doc.items)
	if any(not entries.get(r.item_code) or not entries[r.item_code].company for r in doc.items):
		return "unassigned_material"
	owners = {entries[r.item_code].company for r in doc.items}
	if len(owners) != 1:
		return "mixed_draft"
	source = doc.company
	owner = owners.pop()
	if not frappe.has_permission("Company", "read", doc=owner):
		raise frappe.PermissionError
	previous_order = doc.get("custom_sales_order")
	order = factory_order(frappe.get_doc("Sales Order", previous_order), owner) if previous_order else None
	if owner != source and doc.additional_costs:
		return "additional_costs"

	def quantities():
		return [(r.name, r.item_code, r.uom, r.stock_uom, r.qty, r.transfer_qty, r.amount) for r in doc.items]

	before = quantities()
	locations = (doc.to_warehouse, [r.t_warehouse for r in doc.items])
	ticket = doc.get("custom_stock_entry_no")
	if owner != source:
		doc.custom_factory_receipt_origin = source
		doc.company = owner
		for row in doc.items:
			if row.expense_account:
				row.expense_account = company_account(row.expense_account, owner)
			if row.cost_center:
				old = frappe.get_cached_value("Cost Center", row.cost_center, "cost_center_name")
				new = frappe.db.get_value(
					"Cost Center", {"company": owner, "cost_center_name": old, "is_group": 0}
				)
				if not new:
					frappe.throw(_("Falta un centro de costos equivalente para {0}.").format(row.cost_center))
				row.cost_center = new
	if order:
		doc.custom_sales_order = order.name
	data = {"company": owner, "to_warehouse": doc.to_warehouse, "items": [r.as_dict() for r in doc.items]}
	receipt_locations(data)
	doc.to_warehouse = data["to_warehouse"]
	for row, resolved in zip(doc.items, data["items"], strict=True):
		row.t_warehouse = resolved.t_warehouse
	if (
		owner == source
		and previous_order == doc.get("custom_sales_order")
		and locations == (doc.to_warehouse, [r.t_warehouse for r in doc.items])
	):
		return "retained"
	doc.flags.factory_receipt_migration = _MIGRATION
	doc.save()
	doc.reload()
	if doc.docstatus or doc.custom_stock_entry_no != ticket or quantities() != before or doc.company != owner:
		raise ValueError(f"Draft stock receipt changed quantity, value or identity: {name}")
	return "reassigned"
