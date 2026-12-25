"""Route the chosen DingTalk purchasing category, not company names or incidental expenses."""

import json
import unicodedata
from datetime import date

from .purchase_source_adaptation import OUTSOURCE_SERVICE_CODE, OUTSOURCE_SERVICE_GROUP, SERVICE_ITEM_CODE

GENERAL_SERVICE = "DLP-SVC-GENERAL"


def _key(value):
	return "".join(c for c in unicodedata.normalize("NFKD", str(value or "").casefold()) if c.isalnum())


def field_name(field):
	return (field.get("name") or "").strip() or (field.get("label") or "").strip()


# Only choice fields in the active purchasing branch count. Other branches can retain default values.
FIELDS = {
	"root": ("采购支出", "Gastos de compra"),
	"service": ("服务类采购", "Adquisiciones de servicios"),
	"mro": ("MRO分类", "Clasificación MRO"),
	"productive": ("生产性", "Productivo MRO"),
	"nonproductive": ("非生产性", "No productivo MRO"),
	"investment": ("投资采购", "Compra de inversión"),
	"development": (
		"项目开发采购",
		"Compra para el desarrollo de proyectos",
		"开发类采购",
		"费用分类",
		"Clasificación de gastos",
	),
	"order": ("订单采购", "Compras por pedido"),
}
DATE_LABELS = ("申请日期", "Fecha de solicitud")
TABLE_LABELS = {
	"goods": ("需求明细", "Desglose de los gastos"),
	"processors": (
		"加工商明细",
		"Detalle de maquila",
		"Detalles de maquila",
		"Detalle del procesador",
		"Detalles del procesador",
	),
}


def routing_header(components):
	from overseas_costing.scripts.import_oa_logistics import _iter_form_components

	from .procurement_sourcing_intake import form_tables

	if isinstance(components, str):
		components = json.loads(components, parse_float=str)
	fields = list(_iter_form_components({"form_component_values": components}))
	days = set()
	for field in fields:
		if _starts(_key(field_name(field)), DATE_LABELS) and field.get("value"):
			try:
				days.add(date.fromisoformat(str(field["value"])[:10]).isoformat())
			except ValueError:
				days.add("")  # An invalid recorded date must not qualify via a later creation time.
	kind, lane, category = _form_route(fields)
	return {
		"goods_lane": lane,
		"goods_category": category,
		"sourcing_kind": _queue_kind(kind),
		"is_reimbursement": kind == "reimbursement",
		**form_tables(fields),
		"sourcing_form_day": next(iter(days)) if len(days) == 1 else "" if days else None,
	}


def application_day(source):
	form_day = source.get("sourcing_form_day")
	return str(source.get("apply_date") or "") if form_day is None else form_day


def _starts(value, labels):
	return any(value.startswith(_key(label)) for label in labels)


def form_kind(components):
	return _queue_kind(_form_route(components)[0])


def _queue_kind(kind):
	# Reimbursements remain visible in the old service archive, never as reusable estimates.
	return "service" if kind == "reimbursement" else kind


def _form_route(components):
	fields = {}
	for field in components:
		if not isinstance(field, dict) or not field.get("value"):
			continue
		label = _key(field_name(field))
		for key, labels in FIELDS.items():
			if _starts(label, labels):
				fields.setdefault(key, {})[_key(field["value"])] = str(field["value"]).strip()[:140]
				break

	def chosen(key, *labels):
		values = fields.get(key) or set()
		return len(values) == 1 and _starts(next(iter(values)), labels)

	kind = _form_class(chosen)
	lane, branch = None, None
	if kind == "goods":
		if chosen("root", "订单采购", "产品采购", "Compras por pedido", "Compra de productos"):
			lane, branch = "Production", "order"
		elif chosen("root", "投资采购", "Compra de inversión"):
			lane, branch = "Projects", "investment"
		elif chosen("mro", "非生产性", "No productivo"):
			lane, branch = "Daily", "nonproductive"
		elif chosen("mro", "生产性", "Productivo"):
			lane, branch = "Production", "productive"
	elif kind == "unclassified" and chosen("root", "项目开发采购", "Compra para el desarrollo de proyectos"):
		lane, branch = "Projects", "development"
	elif (
		kind == "unclassified"
		and chosen("root", "MRO采购", "Compras de MRO")
		and chosen("mro", "非生产性", "No productivo")
		and chosen("nonproductive", "公共设施", "Instalaciones públicas")
	):
		lane, branch = "Daily", "nonproductive"
	values = fields.get(branch) or {}
	return kind, lane, next(iter(values.values())) if len(values) == 1 else None


def goods_lane(source):
	lane = source.get("goods_lane")
	# Confirmed use for this one security SIM. Do not reclassify other order consumables.
	folio = str(source.get("business_id"))
	if lane == "Projects" and folio in {"202610160939000120735", "202610131104000512665"}:
		return "Other"  # Archived pet supplies. No evidence of equipment or a confirmed end use.
	if lane == "Production" and folio == "202611120133000137702":
		return "Daily"
	return lane


def item_suggestion(group, name, mould=False):
	"""A hint only. The same supply can be used in an office or on the production line."""
	key = _key(name)
	if mould:
		return "Production"
	if str(group or "").startswith("RC ") or any(
		token in key
		for token in (
			"办公用",
			"办公耗材",
			"卫生纸",
			"洗手液",
			"洗洁精",
			"防护口罩",
			"劳保手套",
			"papelhigienico",
			"jabonparamanos",
			"papelparaimpresora",
			"cubrebocas",
			"articulosdeoficina",
			"equipodeproteccionpersonal",
			"劳保用品",
		)
	):
		return "Daily"
	if str(group or "").startswith(("YL ", "MJ ", "MIM ", "GJ ")) or any(
		token in key
		for token in (
			"原料",
			"色母",
			"脱模剂",
			"包装盒",
			"机械备件",
			"包装袋",
			"materiaprima",
			"masterbatch",
			"desmoldante",
			"cajadeempaque",
			"herramientademantenimiento",
		)
	):
		return "Production"


def _form_class(chosen):
	if chosen("root", "服务类采购", "Compra de servicios"):
		if chosen("service", "服务采购类报销", "报销", "Reembolso"):
			return "reimbursement"
		return (
			"subcontract"
			if chosen("service", "外包服务", "委外加工", "Servicios de PDS", "Maquila")
			else "service"
		)
	if chosen("root", "订单采购", "产品采购", "Compras por pedido", "Compra de productos"):
		if chosen("order", "报销", "Reembolso"):
			return "reimbursement"
		if chosen("order", "服务", "Servicios"):
			return "service"
		return "goods"
	if chosen("root", "投资采购", "Compra de inversión"):
		if chosen("investment", "辅助性生产设备", "Equipos de producción", "生产设备"):
			return "goods"
		if chosen("investment", "投资采购报销", "Reembolso"):
			return "reimbursement"
		if chosen("investment", "软件系统", "Sistemas de software"):
			return "service"
	if chosen("root", "项目开发采购", "Compra para el desarrollo de proyectos"):
		if chosen("development", "开发费用报销", "Reembolso"):
			return "reimbursement"
	if chosen("root", "MRO采购", "Compras de MRO"):
		branch = (
			"productive"
			if chosen("mro", "生产性", "Productivo")
			else "nonproductive"
			if chosen("mro", "非生产性", "No productivo")
			else None
		)
		if chosen(branch, "MRO报销", "Reembolso"):
			return "reimbursement"
		if chosen(branch, "服务", "Servicios"):
			return "service"
		if chosen(
			branch,
			"包装耗材",
			"设备备件",
			"维修材料",
			"维护工具",
			"化工材料",
			"清洁和卫生用品",
			"办公耗材",
			"办公用品",
			"劳保用品",
			"防护用品",
			"个人防护",
			"equipo de protección personal",
			"equipos de protección personal",
			"EPP",
			"artículos de oficina",
			"materiales de embalaje",
			"repuestos de equipos",
			"materiales de reparación",
			"herramientas de mantenimiento",
			"materiales químicos",
			"artículos de limpieza",
			"consumibles de oficina",
		):
			return "goods"
	return "unclassified"


def placeholder_item_code(value):
	code = "".join(str(value or "").casefold().split())
	return not code.strip("0") or code in {
		"/",
		"-",
		"--",
		"n/a",
		"s/c",
		"sincodigo",
		"sincódigo",
		"无",
		"暂无",
		"未填写",
	}


def service_groups():
	import frappe
	from frappe.utils.nestedset import get_descendants_of

	if not frappe.db.exists("Item Group", OUTSOURCE_SERVICE_GROUP):
		return set()
	return {
		OUTSOURCE_SERVICE_GROUP,
		*get_descendants_of("Item Group", OUTSOURCE_SERVICE_GROUP, ignore_permissions=True),
	}


def catalogue_services(codes):
	"""An ordinary non-stock good is not necessarily a service. Use the explicit ERP service group."""
	import frappe

	result = {SERVICE_ITEM_CODE.casefold(), OUTSOURCE_SERVICE_CODE.casefold()}
	codes = {c for c in codes if c}
	if codes and (groups := service_groups()):
		result.update(
			code.casefold()
			for code in frappe.get_all(
				"Item",
				pluck="name",
				filters={"name": ["in", sorted(codes)], "item_group": ["in", sorted(groups)]},
				limit_page_length=0,
			)
		)
	return result


def line_kind(line, services=()):
	original = line.get("source") or {}
	codes = {
		str(code).strip().casefold() for code in (line.get("item_code"), original.get("item_code")) if code
	}
	names = {_key(name) for name in (line.get("item_name"), original.get("item_name")) if name}
	# Check the purchased line, never a comment, specification, company name or shipping budget.
	if (
		str(line.get("key") or "").startswith("service:")
		or codes & {SERVICE_ITEM_CODE.casefold(), OUTSOURCE_SERVICE_CODE.casefold()}
		or any(
			n == "maquila"
			or n.startswith(
				(
					"委外加工费",
					"外协加工费",
					"外包加工费",
					"加工服务",
					"加工费",
					"maquilade",
					"serviciodemaquila",
					"serviciosdemaquila",
				)
			)
			for n in names
		)
	):
		return "subcontract"
	if (
		GENERAL_SERVICE.casefold() in codes
		or any(c in services for c in codes)
		or any(
			n.startswith(
				(
					"维修服务费",
					"维修服务",
					"维修费",
					"报关费",
					"运输费",
					"运费",
					"软件订阅费",
					"技术服务费",
					"serviciodemantenimiento",
					"serviciodetransporte",
					"serviciodereparacion",
					"servicioaduanal",
					"suscripciondesoftware",
				)
			)
			for n in names
		)
	):
		return "service"
	return "goods"


def line_is_service(line, services=()):
	return line_kind(line, services) != "goods"


def require_goods(lines):
	from . import procurement_sourcing_terms as terms

	services = catalogue_services(
		code for row in lines for code in (row.get("item_code"), (row.get("source") or {}).get("item_code"))
	)
	if any(line_is_service(row, services) for row in lines):
		terms.fail("Use the goods requisition for physical goods only. Separate services before quoting.")
