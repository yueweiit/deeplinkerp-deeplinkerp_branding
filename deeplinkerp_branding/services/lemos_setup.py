"""Install the native factory-settlement register and durable CRM shipment routing keys."""

import frappe

from .lemos_orders import setup_fields


def field(key, label, kind, options=None, **kwargs):
	return dict(fieldname=key, label=label, fieldtype=kind, options=options, **kwargs)


def install(*, schema_only=False):
	setup_fields()
	common = dict(module="Deeplinkerp Branding", custom=1, engine="InnoDB")

	def ensure(name, fields, **kwargs):
		if not frappe.db.exists("DocType", name):
			frappe.get_doc(**dict(common, doctype="DocType", name=name, fields=fields, **kwargs)).insert()
		missing = [f["fieldname"] for f in fields if not frappe.get_meta(name).has_field(f["fieldname"])]
		if missing:
			raise ValueError(f"Missing columns in {name}: {missing}")

	ensure(
		"Agency Shipment Route",
		[
			field("sales_order", "Pedido / 订单", "Link", "Sales Order", reqd=1),
			field("source_key", "Firma del envío / 发货校验值", "Data", reqd=1),
			field("documents", "Documentos de salida / 出库单", "Small Text"),
		],
		permissions=[dict(role="System Manager", read=1)],
	)
	ensure(
		"Lemos Commission Line",
		[
			field("payment_entry", "Cobro o devolución / 收退款", "Link", "Payment Entry", in_list_view=1),
			field("factory_order", "Pedido de fábrica / 工厂订单", "Link", "Sales Order", in_list_view=1),
			field("order_number", "Pedido de Lemos / 对客订单号", "Data", in_list_view=1),
			field("customer", "Cliente / 客户", "Link", "Customer"),
			field("posting_date", "Fecha / 日期", "Date"),
			field(
				"merchandise_base",
				"Mercancía cobrada sin IVA / 未税实收货款",
				"Currency",
				"currency",
				in_list_view=1,
			),
			field("commission", "Comisión / 佣金", "Currency", "currency", in_list_view=1),
			field("currency", "Moneda / 币种", "Link", "Currency", hidden=1),
		],
		istable=1,
		permissions=[],
	)
	ensure(
		"Lemos Commission Settlement",
		[
			field("company", "Fábrica / 工厂", "Link", "Company", reqd=1, in_list_view=1),
			field("currency", "Moneda / 币种", "Link", "Currency", reqd=1, default="MXN", in_list_view=1),
			field("cutoff", "Fecha de corte / 截止日期", "Date", reqd=1, default="Today", in_list_view=1),
			field("items", "Cobros asignados / 已分配收款", "Table", "Lemos Commission Line", read_only=1),
			field(
				"total",
				"Comisión de Lemos (5%) / Lemos 佣金 (5%)",
				"Currency",
				"currency",
				read_only=1,
				in_list_view=1,
			),
			field(
				"amended_from",
				"Rectifica / 修订自",
				"Link",
				"Lemos Commission Settlement",
				read_only=1,
				no_copy=1,
			),
		],
		autoname="format:LEM-COM-{YYYY}-{#####}",
		is_submittable=1,
		permissions=[dict(role="System Manager", read=1)],
	)
	if not schema_only:
		doc = frappe.get_doc("DocType", "Lemos Commission Settlement")
		if not all(
			any(r.role == role and r.submit for r in doc.permissions)
			for role in ("Accounts Manager", "System Manager")
		):
			doc.set(
				"permissions",
				[
					dict(role=role, read=1, create=1, write=1, submit=1, cancel=1, amend=1, print=1, report=1)
					for role in ("Accounts Manager", "System Manager")
				],
			)
			doc.save()
