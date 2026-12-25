"""Project the authorized Operations desk into this user's boot, without shared workspace edits."""

from base64 import b64encode

import frappe

LOGO = (
	"data:image/svg+xml;base64,"
	+ b64encode(b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">
<rect width="32" height="32" rx="8" fill="#006fca"/>
<g stroke="#fff" fill="none" stroke-width="2" stroke-linejoin="round">
<path d="M24 12V9a1 1 0 0 0-1.3-1l-14 3A2 2 0 0 0 7 13v9a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1V13a1 1 0 0 0-1-1H8"/>
<path d="M25 16h-5a2 2 0 0 0 0 4h5" /></g></svg>""").decode()
)

PAGES = (
	("wage", "工资申请", "Solicitud de nómina", "wallet"),
	("pay", "付款申请", "Solicitud de pago", "credit-card"),
	("claim", "费用报销", "Reembolso de gastos", "receipt"),
	("mine", "我的申请", "Mis solicitudes", "files"),
	("review", "运营审批", "Aprobaciones", "file-check"),
	("desk", "付款登记", "Registro de pagos", "landmark"),
	("access", "运营授权", "Accesos", "settings"),
)


def _insert_payables(items, pages, after, route, es):
	index = next((i for i, item in enumerate(items) if item.get("link_to") == after), None)
	if index is None:
		return
	label = "Pagos de logística" if es else "物流应付"
	pages[route] = dict(title=label, freight=True, modified="2026-12-22 09:00:00")
	items.insert(
		index + 1,
		dict(type="Link", icon="receipt", label=label, link_type="Page", link_to=route, child=0, indent=0),
	)


def boot(info):
	if frappe.session.user == "Guest":
		return
	from .services import bu_stock, logistics_payables
	from .services.bu_directory import ENTITIES, _registry, access, company_labels

	es = str(frappe.local.lang).startswith("es")
	sidebars = dict(info.get("workspace_sidebar_item", {}))
	pages = {}
	freight = logistics_payables.can_view()
	if freight and "logistics" in sidebars and "logistics" in info.get("page_info", {}):
		route = "logistics-payables"
		items = [r for r in sidebars["logistics"].get("items", []) if r.get("link_to") != route]
		_insert_payables(items, pages, "logistics", route, es)
		sidebars["logistics"] = dict(sidebars["logistics"], items=items)
	if bu_stock._admin() or bu_stock._units(_registry()):
		label = "Inventario por unidad" if es else "BU 库存"
		route = "operations-bu-stock"
		area = "stock" if "stock" in sidebars else "organization"
		if area in sidebars:
			items = [r for r in sidebars[area].get("items", []) if r.get("link_to") != route]
			items.insert(
				1,
				dict(
					type="Link",
					icon="package",
					label=label,
					link_type="Page",
					link_to=route,
					child=0,
					indent=0,
				),
			)
			sidebars[area] = dict(sidebars[area], items=items)
		pages[route] = dict(title=label, bu=True, modified="2026-12-21 15:00:00")
	company_access = frappe.has_permission("Company", "read")
	scope = access() if company_access or "BU Finance Reader" in frappe.get_roles() else None
	if scope is None or not (company_access or scope.grants["settlement"]):
		info["workspace_sidebar_item"] = sidebars
		info["operations_pages"] = pages
		info["page_info"] = {**info.get("page_info", {}), **pages}
		return
	if company_access:
		info["company_labels"] = company_labels()
		# Directory membership is not permission. Only expose IDs already readable at boot.
		info["company_directory"] = [name for name in ENTITIES.values() if name in info["company_labels"]]
	g = scope.grants
	all_requests = frappe.session.user == "Administrator"
	enabled = dict(
		wage=g["payroll"] or scope.admin,
		review=all_requests
		or g["approval"]
		or g["salary-approval"]
		or g.get("finance")
		or g.get("salary-finance")
		or g.get("payment")
		or g.get("salary-payment")
		or scope.get("countersign"),
		desk=all_requests or g["cashier"] or g["salary-cashier"],
		access=scope.admin,
	)
	title = "Operaciones" if es else "运营"
	links = []
	for key, zh, spanish, icon in PAGES:
		if not scope.companies and key not in ("pay", "mine"):
			continue
		if not enabled.get(key, True):
			continue
		label = spanish if es else zh
		route = "operations-" + key
		links.append(
			dict(type="Link", icon=icon, label=label, link_type="Page", link_to=route, child=0, indent=0)
		)
		pages[route] = dict(title=label, modified="2026-12-17 10:00:00")
	for area, key, zh, spanish, icon in (
		("organization", "units", "业务单元", "Unidades de negocio", "network"),
		("organization", "entities", "子公司简称", "Nombres cortos", "building"),
		("", "allocation", "费用分摊", "Prorrateo de gastos", "receipt"),
		("", "trade", "内部交易", "Operaciones internas", "repeat"),
		("finance center", "settle", "内部结算", "Liquidación interna", "landmark"),
		("finance center", "books", "BU 管理账", "Saldos por unidad", "book-open"),
	):
		if not company_access or (area != "organization" and not (scope.finance and scope.companies)):
			continue
		if area and area not in sidebars:
			continue
		label = spanish if es else zh
		route = "operations-" + key
		item = dict(type="Link", icon=icon, label=label, link_type="Page", link_to=route, child=0, indent=0)
		pages[route] = dict(title=label, bu=True, modified="2026-12-17 15:00:00")
		if not area:
			links.insert(3 if enabled["wage"] else 2, item)
			continue
		items = [r for r in sidebars[area].get("items", []) if r.get("link_to") != route]
		items.insert((1 if key == "units" else 2) if area == "organization" else len(items), item)
		sidebars[area] = dict(sidebars[area], items=items)
	if freight and scope.companies:
		_insert_payables(links, pages, "operations-pay", "operations-logistics-payables", es)
	info["workspace_sidebar_item"] = sidebars
	info["operations_pages"] = pages
	info["page_info"] = {**info.get("page_info", {}), **pages}
	if not scope.companies and not g["settlement"]:
		return
	info["workspace_sidebar_item"] = {
		**sidebars,
		title.lower(): dict(
			label=title, module="Deeplinkerp Branding", app="deeplinkerp_branding", items=links
		),
	}
	icons = [i for i in info.get("desktop_icons", []) if i.get("name") != "DLP Operations"]
	idx = next((n for n, item in enumerate(icons) if item.get("name") == "Finance Center"), len(icons))
	icons.insert(
		idx,
		dict(
			name="DLP Operations",
			app="deeplinkerp_branding",
			icon_type="Link",
			label=title,
			link_type="Workspace Sidebar",
			link_to=title,
			hidden=0,
			standard=1,
			logo_url=LOGO,
		),
	)
	info["desktop_icons"] = icons
