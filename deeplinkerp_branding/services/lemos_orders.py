"""Route new commercial orders and preserve references on existing factory orders."""

import hashlib
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _

from .mexico_factory import BRANCHES, LEMOS, MOLDES, SUFFIX, YUEWEI, load_catalog, seller_finished
from .mexico_stock_migration import ensure_warehouse, holding_warehouse, posting_parent

_DISPATCH = object()
_ORIGIN = object()


def setup_producer_field():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(
		{
			"Sales Order": [
				dict(
					fieldname="custom_production_company",
					label="生产公司 / Empresa de producción",
					fieldtype="Link",
					options="Company",
					read_only=1,
					no_copy=1,
					insert_after="company",
				)
			]
		}
	)


def setup_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	setup_producer_field()
	create_custom_fields(
		{
			"Sales Order": [
				dict(
					fieldname="custom_historical_billing_company",
					label="Emisor de entregas históricas / 历史出库开票公司",
					fieldtype="Link",
					options="Company",
					read_only=1,
					no_copy=1,
					insert_after="company",
					depends_on="eval:!!doc.custom_historical_billing_company",
				),
				dict(
					fieldname="custom_factory_residual",
					label="Saldo surtido por la fábrica / 剩余数量分厂履约",
					fieldtype="Check",
					read_only=1,
					no_copy=1,
					insert_after="custom_factory_parent",
				),
				dict(
					fieldname="custom_factory_mes_order",
					label="Pedido original en MES / MES 原订单",
					fieldtype="Link",
					options="Sales Order",
					read_only=1,
					no_copy=1,
					insert_after="custom_factory_parent",
				),
				dict(
					fieldname="custom_agency_origin_company",
					label="Empresa de origen / 来源公司",
					fieldtype="Link",
					options="Company",
					read_only=1,
					no_copy=1,
					insert_after="po_no",
				),
				dict(
					fieldname="custom_delegated_fulfilment",
					label="Surtido por las fábricas / 分厂履约",
					fieldtype="Check",
					read_only=1,
					no_copy=1,
					insert_after="po_no",
				),
				dict(
					fieldname="custom_factory_parent",
					label="Pedido de origen / 来源订单",
					fieldtype="Link",
					options="Sales Order",
					insert_after="po_no",
					read_only=1,
					no_copy=1,
					search_index=1,
				),
				dict(
					fieldname="custom_agency_order_no",
					label="Pedido de Lemos / 对客订单号",
					fieldtype="Data",
					insert_after="custom_factory_parent",
					read_only=1,
					no_copy=1,
					search_index=1,
				),
			],
			"Stock Entry": [
				dict(
					fieldname="custom_factory_receipt_origin",
					label="Empresa de solicitud MES / MES 来源公司",
					fieldtype="Link",
					options="Company",
					read_only=1,
					no_copy=1,
					search_index=1,
					insert_after="company",
				),
			],
			"Material Request": [
				dict(
					fieldname="custom_factory_request_origin",
					label="Empresa de origen / 来源公司",
					fieldtype="Link",
					options="Company",
					read_only=1,
					no_copy=1,
					search_index=1,
					insert_after="company",
				),
				dict(
					fieldname="custom_factory_original_locations",
					label="Almacenes de origen MES / MES 原始领料仓",
					fieldtype="Long Text",
					read_only=1,
					hidden=1,
					no_copy=1,
					insert_after="custom_factory_request_origin",
				),
			],
			"Journal Entry": [
				dict(
					fieldname="custom_agency_cash_receipt",
					label="Cobro trasladado por YUEWEI / 悦为代收款划转",
					fieldtype="Link",
					options="Payment Entry",
					insert_after="inter_company_journal_entry_reference",
					depends_on="eval:doc.company=='YW MOLDES'",
					no_copy=1,
					search_index=1,
				),
			],
			"Sales Order Item": [
				dict(
					fieldname="custom_factory_previous_warehouse",
					label="Almacén anterior / 原预留仓",
					fieldtype="Link",
					options="Warehouse",
					read_only=1,
					no_copy=1,
					insert_after="warehouse",
				),
				dict(
					fieldname="custom_factory_company",
					label="Empresa de surtido / 供货子公司",
					fieldtype="Link",
					options="Company",
					insert_after="warehouse",
				),
				dict(
					fieldname="custom_factory_origin_row",
					label="Renglón de origen / 来源行",
					fieldtype="Data",
					read_only=1,
					no_copy=1,
					insert_after="custom_factory_company",
				),
			],
		}
	)


def company_account(old, company):
	if not old:
		return None
	row = frappe.db.get_value(
		"Account",
		old,
		["company", "account_name", "account_number", "account_type", "is_group"],
		as_dict=True,
	)
	if row.company == company:
		return old
	values = {"company": company, "disabled": 0, "is_group": row.is_group, "account_type": row.account_type}
	values["account_number" if row.account_number else "account_name"] = (
		row.account_number or row.account_name
	)
	names = frappe.get_all("Account", filters=values, pluck="name", limit_page_length=2)
	if len(names) != 1:
		frappe.throw(_("No se encontró una cuenta equivalente para {0} en {1}.").format(old, company))
	return names[0]


def split_amount(total, weights, precision):
	step = Decimal(1).scaleb(-precision)
	total = Decimal(str(total or 0))
	basis = sum(weights.values())
	if total and not basis:
		frappe.throw(_("Falta la base para distribuir el importe del pedido."))
	allocations = {}
	left = total
	for i, (key, weight) in enumerate(weights.items()):
		value = (
			left
			if i == len(weights) - 1
			else (total * weight / basis).quantize(step, rounding=ROUND_HALF_UP)
			if basis
			else Decimal(0)
		)
		allocations[key] = value
		left -= value
	return allocations


def factory_document_name(order, company):
	return "MX-PED-" + hashlib.sha256((order + "|" + company).encode()).hexdigest()[:16].upper()


def _line_warehouse(company, row, stage):
	if company == LEMOS:
		if row.warehouse and frappe.db.exists(
			"Warehouse", {"name": row.warehouse, "company": company, "disabled": 0, "is_group": 0}
		):
			return row.warehouse
		frappe.throw(_("Seleccione el almacén propio de Lemos para {0}.").format(row.item_code))
	from custom_filters.warehouse_query import warehouse_location_code

	from .mexico_factory import branch_for

	old = (
		frappe.db.get_value(
			"Warehouse", row.warehouse, ["company", "parent_warehouse", "warehouse_name"], as_dict=True
		)
		if row.warehouse
		else None
	)
	if old and old.company in SUFFIX and branch_for(old.parent_warehouse, old.company) == stage:
		if old.company == company and frappe.db.exists(
			"Warehouse", {"name": row.warehouse, "disabled": 0, "is_group": 0}
		):
			return row.warehouse
		code = warehouse_location_code(old.warehouse_name)
		if code:
			candidate = code + " " + BRANCHES[stage] + SUFFIX[company]
			if frappe.db.exists(
				"Warehouse", {"name": candidate, "company": company, "disabled": 0, "is_group": 0}
			):
				return candidate
	# A uniquely stocked location can supply the row without guessing a shelf.
	locations = frappe.db.sql(
		"""SELECT b.warehouse FROM `tabBin` b
		JOIN `tabWarehouse` w ON w.name=b.warehouse
		WHERE b.item_code=%s AND w.company=%s AND w.parent_warehouse=%s
		AND w.is_group=0 AND w.disabled=0 AND b.actual_qty-b.reserved_qty >= %s
		ORDER BY b.warehouse LIMIT 2""",
		(row.item_code, company, posting_parent(stage, company), abs(row.stock_qty or row.qty or 1)),
	)
	if len(locations) == 1 and frappe.has_permission("Warehouse", "read", doc=locations[0][0]):
		return locations[0][0]
	warehouse = holding_warehouse(company, stage)
	ensure_warehouse(warehouse, company, posting_parent(stage, company), False)
	return warehouse


def plan_order(order):
	from .mexico_factory import stock_catalog

	catalog = stock_catalog() or load_catalog()
	grouped = defaultdict(list)
	for line in order.items:
		item = frappe.get_cached_value(
			"Item", line.item_code, ["item_group", "custom_mes_bom_product", "item_name"], as_dict=True
		)
		result = catalog.assign(line.item_code, item.item_group, item.custom_mes_bom_product, item.item_name)
		declared = line.get("custom_factory_company")
		if result.company and declared and result.company != declared:
			frappe.throw(_("La empresa indicada no corresponde al producto {0}.").format(line.item_code))
		factory = (
			result.company
			or declared
			or (order.company if seller_finished(line.item_code, item.item_group) else None)
		)
		if factory not in SUFFIX and not (
			factory == LEMOS
			and order.company == LEMOS
			and (declared == LEMOS or seller_finished(line.item_code, item.item_group))
		):
			frappe.throw(
				_("Indique la empresa que vende {0} en la línea {1}.").format(line.item_code, line.idx)
			)
		if order.flags.get("agency_origin_verified") is not _ORIGIN and not frappe.has_permission(
			"Company", "read", doc=factory
		):
			raise frappe.PermissionError
		grouped[factory].append((line, result.category or "finished_goods"))
	return grouped


def _make_factory_order(master, factory, lines, allocations, reference):
	# Copy commercial fields explicitly. Source-party accounts, ERP links, approval flags
	# and the unique CRM identifier belong to the original customer document.
	keep = (
		"customer",
		"currency",
		"transaction_date",
		"delivery_date",
		"company_address",
		"po_no",
		"po_date",
		"order_type",
		"selling_price_list",
		"price_list_currency",
		"plc_conversion_rate",
		"conversion_rate",
		"apply_discount_on",
		"customer_address",
		"shipping_address_name",
		"contact_person",
		"tc_name",
		"terms",
		"territory",
		"customer_group",
		"disable_rounded_total",
		"custom_product_source",
	)
	values = {k: master.get(k) for k in keep}
	values.pop("company_address", None)
	doc = frappe.get_doc(
		**dict(
			values,
			doctype="Sales Order",
			company=factory,
			custom_factory_parent=master.name,
			custom_agency_order_no=reference,
			ignore_pricing_rule=1,
		)
	)
	doc.discount_amount = float(allocations["discount"][factory])
	for source, stage in lines:
		warehouse = _line_warehouse(factory, source, stage)
		keep_row = (
			"item_code",
			"item_name",
			"description",
			"qty",
			"uom",
			"stock_uom",
			"conversion_factor",
			"rate",
			"price_list_rate",
			"discount_percentage",
			"discount_amount",
			"delivery_date",
			"custom_crm_order_item_id",
			"custom_specifications",
			"custom_product",
			"custom_version",
			"custom_mes_route_scenario",
			"custom_product_source",
		)
		data = {k: source.get(k) for k in keep_row if source.meta.has_field(k)}
		doc.append(
			"items",
			dict(
				data,
				warehouse=warehouse,
				custom_factory_company=factory,
				custom_factory_origin_row=source.name,
			),
		)
	for tax in master.taxes:
		fields = (
			"charge_type",
			"description",
			"rate",
			"row_id",
			"included_in_print_rate",
			"included_in_paid_amount",
			"account_head",
		)
		data = {k: tax.get(k) for k in fields}
		data["account_head"] = company_account(tax.account_head, factory)
		if tax.charge_type == "Actual":
			data["tax_amount"] = float(allocations[tax.name][factory])
		doc.append("taxes", data)
	if master.payment_terms_template:
		doc.payment_terms_template = master.payment_terms_template
	if master.company in SUFFIX and master.custom_process_status in (
		"Pending Production",
		"Pending Final Payment",
		"Partially Delivered",
		"Deliverable",
		"Completed",
	):
		doc.custom_factory_mes_order = master.name
	doc.flags.factory_dispatch = _DISPATCH
	doc.insert(
		ignore_permissions=master.flags.get("agency_origin_verified") is _ORIGIN,
		set_name=factory_document_name(master.name, factory),
	)
	doc.submit()
	return doc


def dispatch_order(master):
	if single_order_producer(master):
		frappe.throw(_("Este pedido conserva el número de origen. No cree otro pedido."))
	frappe.db.get_value("Sales Order", master.name, "name", for_update=True)
	if master.custom_factory_parent:
		raise ValueError("Factory fulfilment order cannot be split again")
	if master.get("custom_factory_residual"):
		from .lemos_residual import rehome_remaining

		return [rehome_remaining(master.name)]
	reference = master.custom_crm_order_no or master.po_no or master.name
	groups = plan_order(master)
	existing = [factory_document_name(master.name, co) for co in groups]
	children = frappe.get_all(
		"Sales Order",
		filters={"custom_factory_parent": master.name, "docstatus": ["!=", 2]},
		fields=["name", "company", "customer", "currency", "docstatus", "grand_total"],
		limit_page_length=0,
	)
	if children:
		if {c.name for c in children} != set(existing):
			frappe.throw(_("La distribución existente no coincide con el pedido."))
		for child in children:
			if (
				child.docstatus != 1
				or child.customer != master.customer
				or child.currency != master.currency
				or child.name != factory_document_name(master.name, child.company)
			):
				frappe.throw(_("La distribución existente no coincide con el pedido."))
			source = {(r.name, r.item_code, Decimal(str(r.qty))) for r, _ in groups[child.company]}
			rows = frappe.get_all(
				"Sales Order Item",
				filters={"parent": child.name},
				fields=["custom_factory_origin_row", "item_code", "qty"],
				limit_page_length=0,
			)
			if len(source) != len(rows) or source != {
				(r.custom_factory_origin_row, r.item_code, Decimal(str(r.qty))) for r in rows
			}:
				frappe.throw(_("Las líneas del pedido de la fábrica difieren de las de origen."))
		if sum(Decimal(str(c.grand_total)) for c in children) != Decimal(str(master.grand_total)):
			frappe.throw(_("El importe de los pedidos de las fábricas difiere del original."))
		return existing
	if master.per_billed or master.per_delivered:
		frappe.throw(_("El pedido tiene entregas o facturas registradas."))
	weights = {
		co: sum((abs(Decimal(str(row.amount))) for row, _ in lines), Decimal(0))
		for co, lines in groups.items()
	}
	precision = master.precision("grand_total") or 2
	alloc = {"discount": split_amount(master.discount_amount, weights, precision)}
	for tax in master.taxes:
		if tax.charge_type == "Actual":
			alloc[tax.name] = split_amount(tax.tax_amount, weights, precision)
	orders = [_make_factory_order(master, co, lines, alloc, reference) for co, lines in groups.items()]
	for field in ("net_total", "total_taxes_and_charges", "grand_total"):
		total = sum((Decimal(str(doc.get(field) or 0)) for doc in orders), Decimal(0))
		if total != Decimal(str(master.get(field) or 0)):
			frappe.throw(_("El total de las fábricas difiere del pedido en {0}.").format(field))
	return [doc.name for doc in orders]


def hold_commercial_order(master):
	if single_order_producer(master):
		frappe.throw(_("No pause el pedido por su empresa de producción."))
	# Standard On Hold releases only this master's ordinary Bin reservations.
	# Its existing CRM and MES document/line identities remain available for callbacks.
	if master.get("custom_factory_residual"):
		return
	if not master.get("custom_delegated_fulfilment"):
		master.db_set(
			{
				"custom_delegated_fulfilment": 1,
				"custom_agency_order_no": master.custom_crm_order_no or master.po_no or master.name,
			}
		)
	if master.status != "On Hold":
		master.reload()
		master.update_status("On Hold")


def single_order_producer(order):
	"""Use explicit order and line markers, never infer an issuer from a historical SKU."""
	if not order.get("custom_production_company"):
		return None
	if (
		order.get("custom_factory_parent")
		or order.get("custom_delegated_fulfilment")
		or not order.get("custom_crm_order_no")
		or order.get("custom_crm_order_no") != order.get("custom_agency_order_no")
	):
		return None
	company = order.get("company")
	if company == LEMOS:
		if not _restored_lemos_order(order):
			return None
	elif company not in SUFFIX or company != order.get("custom_agency_origin_company"):
		return None
	producers = {row.get("custom_factory_company") for row in order.get("items")}
	if producers != {order.get("custom_production_company")} or not producers.issubset(SUFFIX):
		frappe.throw(_("No se pudo identificar una única empresa de producción para el pedido."))
	return producers.pop()


def _restored_lemos_order(order):
	"""The old LEMOS header stays on the original; only its cancelled dispatch proves this route."""
	name, producer = order.get("name"), order.get("custom_production_company")
	if (
		order.get("custom_agency_origin_company") != YUEWEI
		or producer not in SUFFIX
		or not name
		or order.get("__islocal")
		or order.get("docstatus") != 1
		or order.get("custom_factory_residual")
		or order.get("custom_historical_billing_company")
	):
		return False
	# Look at all statuses: a second sibling (including a draft replacement) is ambiguous.
	children = frappe.get_all(
		"Sales Order",
		filters={"custom_factory_parent": name},
		fields=["name", "docstatus", "company", "custom_agency_order_no", "customer", "currency"],
		limit_page_length=2,
	)
	if len(children) != 1:
		return False
	child = children[0]
	return (
		child.docstatus == 2
		and child.name == factory_document_name(name, producer)
		and child.company == producer
		and child.custom_agency_order_no == order.get("custom_agency_order_no")
		and child.customer == order.get("customer")
		and child.currency == order.get("currency")
	)


def guard_child_identity(doc, method=None):
	if doc.get("custom_production_company") and (
		doc.flags.get("agency_origin_verified") is not _ORIGIN or not single_order_producer(doc)
	):
		raise frappe.PermissionError
	if doc.get("custom_historical_billing_company"):
		raise frappe.PermissionError
	if any(r.get("custom_factory_previous_warehouse") for r in doc.items):
		raise frappe.PermissionError
	if doc.get("custom_agency_origin_company") and doc.flags.get("agency_origin_verified") is not _ORIGIN:
		raise frappe.PermissionError
	verified_agency = (
		doc.flags.get("agency_origin_verified") is _ORIGIN
		and doc.company in SUFFIX
		and doc.company == doc.get("custom_agency_origin_company")
		and doc.get("custom_crm_order_no") == doc.get("custom_agency_order_no")
	)
	if (
		doc.get("custom_factory_residual")
		or doc.custom_factory_parent
		or doc.get("custom_delegated_fulfilment")
		or (doc.get("custom_agency_order_no") and not verified_agency)
		or doc.get("custom_factory_mes_order")
	) and doc.flags.get("factory_dispatch") is not _DISPATCH:
		frappe.throw(_("Cree el pedido de la fábrica desde el pedido comercial."), frappe.PermissionError)


def guard_fulfilment(doc, method=None):
	field = "against_sales_order" if doc.doctype == "Delivery Note" else "sales_order"
	from .factory_posting import validate_source_lines

	validate_source_lines(doc, field)
	orders = {row.get(field) for row in doc.items if row.get(field)}
	if doc.doctype == "Sales Invoice":
		from .lemos_residual import check_historical_issuer

		check_historical_issuer(doc, orders)
	for order in orders:
		source = frappe.get_cached_doc("Sales Order", order)
		producer = single_order_producer(source)
		if (
			producer
			and doc.doctype == "Sales Invoice"
			and doc.get("update_stock")
			and not doc.get("is_return")
		):
			frappe.throw(
				_(
					"Para surtir este pedido, use una nota de entrega autorizada. La factura no debe volver a descontar existencias."
				)
			)
		if producer and producer != doc.company:
			frappe.throw(_("La empresa del documento no coincide con la empresa de producción del pedido."))
		if frappe.db.exists("Sales Order", {"custom_factory_parent": order, "docstatus": ["!=", 2]}):
			if frappe.get_cached_value("Sales Order", order, "custom_factory_residual"):
				from .lemos_residual import historic_delivery_bill, historic_return

				check = historic_delivery_bill if doc.doctype == "Sales Invoice" else historic_return
				if check(doc, frappe.get_doc("Sales Order", order)):
					continue
			frappe.throw(_("Seleccione el pedido de la fábrica para surtir o facturar: {0}.").format(order))


def canonical_order(doc):
	parent = doc.get("custom_factory_parent")
	return frappe.get_cached_doc("Sales Order", parent) if parent else doc


def crm_payload(payload):
	"""Keep the original seller and posting fields. Mark eligible agency orders for commission."""
	payload = {
		k: v
		for k, v in payload.items()
		if k
		not in (
			"custom_production_company",
			"custom_agency_origin_company",
			"custom_factory_parent",
			"custom_factory_residual",
			"custom_delegated_fulfilment",
			"custom_agency_order_no",
			"custom_factory_mes_order",
			"custom_historical_billing_company",
		)
	}
	if (
		payload.get("company") not in SUFFIX
		or not payload.get("custom_crm_order_no")
		or payload.get("crm_historical_replay")
	):
		return payload
	if frappe.db.exists(
		"Sales Order", {"custom_crm_order_no": payload["custom_crm_order_no"], "docstatus": 1}
	):
		return payload
	from .mexico_factory import stock_catalog

	catalog = stock_catalog() or load_catalog()
	items = payload.get("items") or []
	factories = [catalog.assign(row.get("item_code") or "").company for row in items]
	if not any(factories):
		return payload
	if len(set(factories)) != 1 or factories[0] not in SUFFIX:
		frappe.throw(_("No se pudo identificar una única empresa de producción para el pedido."))
	payload["items"] = [dict(row, custom_factory_company=factories[0]) for row in items]
	payload["custom_production_company"] = factories[0]
	payload["custom_agency_origin_company"] = payload["company"]
	payload["custom_agency_order_no"] = payload["custom_crm_order_no"]
	return payload


def sync_initial_finance(master, status):
	"""A single approved commercial deposit releases only the linked factory orders."""
	if not master.get("custom_delegated_fulfilment") or status not in (
		"Pending Production",
		"Pending Final Payment",
	):
		return
	for row in frappe.get_all(
		"Sales Order",
		filters={
			"custom_factory_parent": master.name,
			"docstatus": 1,
			"custom_process_status": [
				"in",
				["Pending Deposit Confirmation", "Deposit Confirmation Processing"],
			],
		},
		pluck="name",
		limit_page_length=0,
	):
		frappe.get_doc("Sales Order", row).db_set("custom_process_status", status)


def sync_new_factory_production(master):
	"""Each new production order uses its factory and original line identities at MES."""
	from crm_integration.crm_integration import sales_order as crm

	results = []
	for name in frappe.get_all(
		"Sales Order",
		filters={"custom_factory_parent": master.name, "docstatus": 1},
		pluck="name",
		order_by="name",
		limit_page_length=0,
	):
		child = frappe.get_doc("Sales Order", name)
		result = crm.push_sales_order_to_mes(child)
		if not isinstance(result, dict) or result.get("success") is not True:
			frappe.throw(_("MES no confirmó el pedido de {0}.").format(child.company))
		results.append(result)
	return dict(success=bool(results), factory_orders=results)


def mes_reference(doc):
	if doc.get("custom_factory_mes_order"):
		return frappe.get_cached_doc("Sales Order", doc.custom_factory_mes_order)
	return doc


def protect_parent_allocations(doc, method=None):
	for ref in doc.references:
		if ref.reference_doctype != "Sales Order":
			continue
		delegated, factory = frappe.db.get_value(
			"Sales Order", ref.reference_name, ["custom_delegated_fulfilment", "custom_production_company"]
		) or (None, None)
		if delegated or (factory and doc.company != factory):
			frappe.throw(_("Seleccione el pedido de la fábrica para asignar el cobro."))


def inherited_production_release(doc):
	if doc.get("status") != "On Hold" or not frappe.db.get_value(
		"Sales Order", doc.name, "custom_delegated_fulfilment"
	):
		return False
	rows = frappe.get_all(
		"Sales Order",
		filters={"custom_factory_parent": doc.name, "docstatus": 1},
		fields=["custom_process_status", "status"],
		limit_page_length=0,
	)
	from crm_integration.crm_integration.finance_release import RELEASED_STATES

	return bool(rows) and all(
		r.custom_process_status in RELEASED_STATES and r.status not in ("On Hold", "Closed", "Cancelled")
		for r in rows
	)


def cancel_open_children(doc, method=None):
	if not doc.get("custom_delegated_fulfilment"):
		return
	children = frappe.get_all(
		"Sales Order",
		filters={"custom_factory_parent": doc.name, "docstatus": 1},
		pluck="name",
		order_by="name",
		limit_page_length=0,
	)
	for name in children:
		child = frappe.get_doc("Sales Order", name, for_update=True)
		if (
			child.per_delivered
			or child.per_billed
			or child.advance_paid
			or frappe.db.exists("Agency Shipment Route", {"sales_order": doc.name})
		):
			frappe.throw(_("El pedido {0} tiene cobros o entregas.").format(name))
		child.cancel()


def validate_parent_change(doc, method=None):
	old = doc.get_doc_before_save()
	if not old:
		return
	identity = (
		"custom_production_company",
		"custom_factory_residual",
		"custom_agency_origin_company",
		"custom_factory_parent",
		"custom_agency_order_no",
		"custom_delegated_fulfilment",
		"custom_factory_mes_order",
		"custom_historical_billing_company",
	)
	if any(old.get(key) != doc.get(key) for key in identity):
		raise frappe.PermissionError
	if single_order_producer(old) != single_order_producer(doc):
		frappe.throw(_("La empresa de producción de un pedido confirmado no se puede cambiar."))
	if not (doc.get("custom_delegated_fulfilment") or doc.get("custom_factory_parent")):
		return
	if (
		old.get("custom_delegated_fulfilment")
		and not old.get("custom_factory_residual")
		and doc.get("status") != "On Hold"
	):
		frappe.throw(_("Este pedido se surte desde las fábricas."))

	def signature(order):
		return [
			(
				r.name,
				r.item_code,
				r.qty,
				r.rate,
				r.warehouse,
				r.custom_factory_company,
				r.custom_factory_origin_row,
				r.get("custom_factory_previous_warehouse"),
			)
			for r in order.items
		]

	if signature(old) != signature(doc) or any(
		old.get(k) != doc.get(k) for k in ("company", "customer", "currency", "grand_total", "set_warehouse")
	):
		frappe.throw(_("Rectifique el pedido comercial y sus pedidos de fábrica juntos."))


class FactorySalesOrder:
	def calculate_total_advance_from_ledger(self):
		from copy import copy

		producer = single_order_producer(self)
		if not producer or producer == self.company:
			return super().calculate_total_advance_from_ledger()
		context = copy(self)
		context.company = producer
		return super(FactorySalesOrder, context).calculate_total_advance_from_ledger()

	def validate_warehouse(self):
		from copy import copy

		producer = single_order_producer(self)
		if not producer or producer == self.company:
			return super().validate_warehouse()
		# Native SO reservations follow its actual row warehouses. Validate them for their actual owner.
		context = copy(self)
		context.company = producer
		return super(FactorySalesOrder, context).validate_warehouse()

	def update_status(self, status):
		if self.get("custom_delegated_fulfilment") and status != "On Hold":
			frappe.throw(_("El movimiento de este pedido se gestiona en las fábricas."))
		return super().update_status(status)


def validate_identity(doc, method=None):
	old = doc.get_doc_before_save()
	if not old:
		guard_child_identity(doc)
		return
	fields = (
		"custom_production_company",
		"custom_factory_residual",
		"custom_agency_origin_company",
		"custom_factory_parent",
		"custom_agency_order_no",
		"custom_delegated_fulfilment",
		"custom_factory_mes_order",
		"custom_historical_billing_company",
	)
	if any(old.get(k) != doc.get(k) for k in fields):
		raise frappe.PermissionError
	old_rows = {r.name: r.get("custom_factory_origin_row") for r in old.items}
	if any((r.get("custom_factory_origin_row") or "") != (old_rows.get(r.name) or "") for r in doc.items):
		raise frappe.PermissionError


def sync_shipping_status(order):
	parent = order.get("custom_factory_parent")
	if not parent:
		return
	# Lock then read the siblings with a current read, even for simultaneous shipments.
	frappe.db.get_value("Sales Order", parent, "name", for_update=True)
	rows = frappe.db.sql(
		"""SELECT per_delivered,custom_process_status FROM `tabSales Order`
		WHERE custom_factory_parent=%s AND docstatus=1 ORDER BY name FOR UPDATE""",
		parent,
	)
	if not rows:
		return
	if all(amount >= 100 for amount, _ in rows):
		state = "Completed"
	elif any(amount > 0 for amount, _ in rows):
		state = "Partially Delivered"
	elif all(status == "Pending Production" for _, status in rows):
		state = "Pending Production"
	elif all(status in ("Pending Final Payment", "Deliverable", "Pending Production") for _, status in rows):
		state = "Pending Final Payment"
	else:
		return
	frappe.db.set_value("Sales Order", parent, "custom_process_status", state)
