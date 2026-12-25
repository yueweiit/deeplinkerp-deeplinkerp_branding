"""Use the confirmed producer for stock and receivables, without a second Sales Order."""

import json

import frappe
from frappe import _
from frappe.model.document import Document

from .lemos_orders import _line_warehouse, company_account, single_order_producer


def posting_company(order):
	return order.get("custom_production_company") or order.get("company")


def set_order_warehouses(order, method=None):
	from .mexico_factory import stock_catalog

	factory = single_order_producer(order)
	if not factory or factory == order.company:
		return
	# The price and totals are in the original document's base currency.
	if frappe.get_cached_value("Company", factory, "default_currency") != frappe.get_cached_value(
		"Company", order.company, "default_currency"
	):
		frappe.throw(_("Las monedas base de las dos empresas no coinciden."))
	if (
		order.set_warehouse
		and frappe.get_cached_value("Warehouse", order.set_warehouse, "company") != factory
	):
		order.set_warehouse = None
	catalog = None
	for row in order.items:
		if row.warehouse and frappe.get_cached_value("Warehouse", row.warehouse, "company") == factory:
			continue
		catalog = catalog or stock_catalog()
		if not catalog:
			frappe.throw(_("No se pudo verificar el almacén de producción."))
		assignment = catalog.assign(row.item_code)
		if assignment.company != factory or assignment.category not in ("finished_goods", "semi_finished"):
			frappe.throw(_("Revise el almacén de la fábrica: {0}.").format(row.item_code))
		row.warehouse = _line_warehouse(factory, row, assignment.category)


class FactoryPostingReference:
	def get_prev_doc_reference_details(self, reference_names, reference_doctype, fields):
		details = super().get_prev_doc_reference_details(reference_names, reference_doctype, fields)
		if reference_doctype != "Sales Order" or not any(f == "company" for f, _condition in fields):
			return details
		for name, values in details.items():
			order = frappe.get_cached_doc("Sales Order", name)
			factory = single_order_producer(order)
			if not factory or factory == order.company:
				continue
			order.check_permission("read")
			source_rows = {r.name: r.item_code for r in order.items}
			link = "against_sales_order" if self.doctype == "Delivery Note" else "sales_order"
			for row in self.items:
				if row.get(link) == name and source_rows.get(row.so_detail) != row.item_code:
					frappe.throw(_("La línea no pertenece al pedido de origen."))
			# Native comparison still checks customer, project, currency, and row identifiers.
			# It compares the posting company to the approved issuer, never to client input.
			values.company = factory
		return details


def validate_source_lines(doc, link):
	"""A factory invoice must refer to the same order line as the delivery it bills."""
	so_ids = {r.so_detail for r in doc.items if r.get("so_detail")}
	dn_ids = {r.dn_detail for r in doc.items if r.get("dn_detail") and doc.doctype == "Sales Invoice"}
	deliveries = (
		{
			r.name: r
			for r in frappe.get_all(
				"Delivery Note Item",
				filters={"name": ["in", list(dn_ids)]},
				fields=["name", "parent", "against_sales_order", "so_detail"],
			)
		}
		if dn_ids
		else {}
	)
	so_ids.update(r.so_detail for r in deliveries.values() if r.so_detail)
	orders = {r.get(link) for r in doc.items if r.get(link)}
	note_only = {
		r.delivery_note
		for r in doc.items
		if doc.doctype == "Sales Invoice" and r.get("delivery_note") and not r.get("dn_detail")
	}
	if note_only and frappe.db.sql(
		"""SELECT 1 FROM `tabDelivery Note Item` i JOIN `tabSales Order` s
		ON s.name=i.against_sales_order WHERE i.parent IN %s AND IFNULL(s.custom_production_company,'')!='' LIMIT 1""",
		(tuple(note_only),),
	):
		frappe.throw(_("Seleccione la línea exacta de la entrega de la fábrica."))
	if not so_ids and not orders:
		return
	rows = (
		{
			r.name: r
			for r in frappe.get_all(
				"Sales Order Item",
				filters={"name": ["in", list(so_ids)]},
				fields=["name", "parent", "item_code"],
			)
		}
		if so_ids
		else {}
	)
	orders.update(r.parent for r in rows.values())
	orders.update(r.against_sales_order for r in deliveries.values() if r.against_sales_order)
	tracked = (
		set(
			frappe.get_all(
				"Sales Order",
				filters={"name": ["in", list(orders)], "custom_production_company": ["is", "set"]},
				pluck="name",
			)
		)
		if orders
		else set()
	)
	for r in doc.items:
		source = rows.get(r.get("so_detail"))
		parent = source.parent if source else None
		delivery = deliveries.get(r.get("dn_detail"))
		if not ({parent, r.get(link), delivery.against_sales_order if delivery else None} & tracked):
			continue
		if (
			parent != r.get(link)
			or not source
			or source.item_code != r.item_code
			or (
				doc.doctype == "Sales Invoice"
				and (r.get("delivery_note") or r.get("dn_detail"))
				and (
					not delivery
					or (delivery.parent, delivery.against_sales_order, delivery.so_detail)
					!= (r.get("delivery_note"), r.get(link), r.get("so_detail"))
				)
			)
		):
			frappe.throw(_("La línea no pertenece al pedido de origen."))


def set_factory_output(target, order):
	"""Rebuild company defaults on a newly mapped document, never on a posted voucher."""
	factory = single_order_producer(order)
	if not factory or factory == order.company:
		return target
	if not target.is_new() or target.docstatus != 0 or target.company not in (order.company, factory):
		frappe.throw(_("La empresa del documento no coincide con el pedido."))
	from erpnext.accounts.party import get_party_account
	from erpnext.setup.doctype.company.company import get_default_company_address
	from frappe.permissions import has_permission

	target.company = factory
	if not has_permission("Company", "read", doc=factory) or not has_permission(
		target.doctype, "create", doc=target
	):
		raise frappe.PermissionError
	target.set("company_address", get_default_company_address(factory))
	target.set("company_address_display", None)
	target.set("taxes_and_charges", None)
	target.set("cost_center", None)
	target.set("set_warehouse", None)
	if target.doctype == "Sales Invoice":
		target.debit_to = get_party_account("Customer", order.customer, factory)
		target.set("advances", [])
		target.set("write_off_account", None)
		target.set("write_off_cost_center", None)
		target.set("cash_bank_account", None)
	for tax in target.taxes:
		tax.account_head = company_account(tax.account_head, factory)
		tax.cost_center = None
	source = {r.name: r for r in order.items}
	for row in target.items:
		if row.so_detail not in source:
			frappe.throw(_("Seleccione líneas de un solo pedido."))
		row.warehouse = row.warehouse or source[row.so_detail].warehouse
		if row.warehouse and frappe.get_cached_value("Warehouse", row.warehouse, "company") != factory:
			frappe.throw(_("El almacén no pertenece a la empresa de producción."))
		for field in ("income_account", "expense_account", "cost_center"):
			row.set(field, None)
		set_item_tax_company(row, factory)
	target.run_method("set_missing_values")
	target.run_method("calculate_taxes_and_totals")
	if not has_permission(target.doctype, "create", doc=target):
		raise frappe.PermissionError
	return target


def set_item_tax_company(row, factory):
	if (
		row.get("item_tax_template")
		and frappe.get_cached_value("Item Tax Template", row.item_tax_template, "company") != factory
	):
		title = frappe.get_cached_value("Item Tax Template", row.item_tax_template, "title")
		templates = frappe.get_all(
			"Item Tax Template",
			filters={"company": factory, "title": title, "disabled": 0},
			pluck="name",
			limit_page_length=2,
		)
		if len(templates) != 1:
			frappe.throw(_("Falta la plantilla de impuestos de la fábrica: {0}.").format(title))
		row.item_tax_template = templates[0]
	if row.get("item_tax_rate"):
		rates = frappe.parse_json(row.item_tax_rate)
		row.item_tax_rate = json.dumps(
			{company_account(account, factory): rate for account, rate in rates.items()}
		)


@frappe.whitelist()
def make_delivery_note(
	source_name: str, target_doc: str | dict | Document | None = None, kwargs: str | dict | None = None
):
	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note as native

	order = frappe.get_doc("Sales Order", source_name)
	order.check_permission("read")
	return set_factory_output(native(source_name, target_doc, kwargs), order)


@frappe.whitelist()
def make_sales_invoice(
	source_name: str, target_doc: str | dict | Document | None = None, args: str | dict | None = None
):
	from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice as native

	order = frappe.get_doc("Sales Order", source_name)
	order.check_permission("read")
	return set_factory_output(native(source_name, target_doc, args=args), order)
