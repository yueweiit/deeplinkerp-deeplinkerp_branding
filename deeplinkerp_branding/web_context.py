from hashlib import sha256
from urllib.parse import quote, urlencode

import frappe
from werkzeug.wrappers import Response

BRAND_BASE_TEMPLATE = "deeplinkerp_branding/templates/deeplinkerp_branding_base.html"
BRAND_FAVICON = "/assets/deeplinkerp_branding/logo/erp_logo_rounded_64.png?v=0.0.9"
BRAND_SPLASH_IMAGE = "/assets/deeplinkerp_branding/logo/erp_logo_rounded_192.png?v=0.0.9"
# Frappe substitutes its own logo for a blank source. Keep the native removal timing.
STARTUP_DOTS = "data:image/svg+xml," + quote(
	'<svg xmlns="http://www.w3.org/2000/svg" width="28" height="6" fill="#8996a4">'
	"<style>@media (prefers-reduced-motion:no-preference){"
	"circle{animation:pulse 1.2s ease-in-out infinite alternate}"
	"@keyframes pulse{from{opacity:.3}to{opacity:1}}}</style>"
	'<circle cx="3" cy="3" r="3"/><circle cx="14" cy="3" r="3" style="animation-delay:-.4s"/>'
	'<circle cx="25" cy="3" r="3" style="animation-delay:-.8s"/></svg>'
)


DESK_ASSET_UPDATES = {
	"/assets/deeplinkerp_branding/js/procurement_proofs.js?v=proc234-20261213b": "2b2b936ecb90",
	"/assets/deeplinkerp_branding/js/procurement_proofs.js?v=proc-20261212-4": "2b2b936ecb90",
	"/assets/deeplinkerp_branding/js/unified_purchase_list.js?v=proc-links-20261213-1": "f3e269439477",
	"/assets/deeplinkerp_branding/js/purchase_material_list.js?v=ap-20261211-1": "c4fc3d59b3c6",
	"/assets/deeplinkerp_branding/js/logistics_workspace.js?v=20261216-1": "23fc2bd07062",
	"/assets/deeplinkerp_branding/js/deeplinkerp_navigation.js?v=0.0.27": "290bce40aa87",
	"/assets/deeplinkerp_branding/js/desk_first_load.js?v=4": "0074f1e3d216",
	"/assets/deeplinkerp_branding/js/inventory_detail.bundle.js?v=0.0.41": "d5071d50dbf8",
	"/assets/deeplinkerp_branding/js/deeplinkerp_branding.js?v=0.0.37": "51e972babb51",
	"/assets/deeplinkerp_branding/css/deeplinkerp_navigation.css?v=0.0.15": "9c5336496dcd",
	"/assets/deeplinkerp_branding/js/material_request_workspace.js?v=10": "b655692a5085",
	"/assets/budget/js/budget_navigation.js": "ce63a77a6114",
	"/assets/custom_filters/js/right_sidebar.js?v=2026.08.31.1": "936658cda548",
	"/assets/custom_filters/js/desk_tabs.js?v=menu-20261216-1": "8de19ddb0a10",
	"/assets/deeplinkerp_branding/js/purchase_workflow.js?v=proc-group-20261214-1": "2e9716f48851",
	"/assets/deeplinkerp_branding/css/purchase_payments.css?v=proc-group-20261214-1": "9649039f75b8",
	"/assets/deeplinkerp_branding/css/purchase_order_list.css?v=0.0.48": "fabd7ae6d477",
	"/assets/custom_filters/js/grid_column_resize.js?v=2026.09.30.1": "4e5cb13bca89",
}


# Only independent, route-specific assets belong here. Keep global handlers (including
# payment actions shared by Sales and Expenses) in the original Desk script order.
ROUTE_ASSETS = {
	(
		"inventory-location-detail",
		"semi-finished-inventory-detail",
		"finished-goods-inventory-detail",
		"mold-inventory-detail",
	): (
		"js/inventory_detail.bundle.js",
		"js/inventory_bom_lookup.js",
		"css/inventory_detail.bundle.css",
	),
	# The consolidated ExpenseManagementPage already loads its own dependencies.
	(
		"operating-expenses",
		"china-expenses",
		"china-expense-details",
		"china-expense-review",
		"china-expense-reports",
		"china-budget-execution",
		"china-management-reports",
		"china-personnel-report",
	): (
		"js/operating_payment_panel.js",
		"js/operating_expense_settings.js",
		"js/operating_expense_drawer.js",
		"js/operating_expenses.js",
		"css/operating_expenses.css",
	),
	(
		"purchase-order",
		"purchase-receipt",
		"purchase-invoice",
		"purchase-payables",
		"purchase-payment-records",
		"payment-entry",
		"oa-purchase-request",
		"procurement-sourcing",
		"procurement-nonproduction",
		"procurement-trade",
		"procurement-services",
		"procurement-project-requests",
		"procurement-projects",
		"procurement-subcontract",
		"procurement-quotations",
		"procurement-service-quotes",
	): (
		# Order and receipt metadata can capture DeepLinkERPMaterialList before routing.
		# Keep purchase_material_list.js in the original Desk includes.
		"js/crossborder_procurement.js",
	),
	("sales-order",): ("js/sales_receipt_form.js", "css/sales_order_list.css"),
	("stock-entry", "stock-movement"): ("css/stock_entry_view.css", "css/stock_movement_workspace.css"),
}
ASSET_ROUTES = {
	"/assets/deeplinkerp_branding/" + path: routes for routes, files in ROUTE_ASSETS.items() for path in files
}

# All run on the same Desk, at their original (including hot) URLs. None installs
# a route or an app_ready handler. Classic mode needs its sidebar immediately.
AFTER_LEDGER = {
	"/assets/deeplinkerp_branding/css/item_create_layout.css",
	"/assets/deeplinkerp_branding/css/form_grid_insert.css",
	"/assets/deeplinkerp_branding/css/stock_ledger_view.css",
	"/assets/deeplinkerp_branding/css/permission_editor.css",
	"/assets/deeplinkerp_branding/css/purchase_order_list.css",
	"/assets/deeplinkerp_branding/css/purchase_payments.css",
	"/assets/deeplinkerp_branding/js/procurement_proofs.js",
	"/assets/deeplinkerp_branding/js/purchase_source.js",
	"/assets/deeplinkerp_branding/js/oa_purchase_request.js",
	"/assets/deeplinkerp_branding/js/purchase_workflow.js",
	"/assets/deeplinkerp_branding/js/material_request_workspace.js",
	"/assets/custom_filters/css/grid_column_resize.css",
	"/assets/custom_filters/css/list_column_resize.css",
	"/assets/custom_filters/css/list_horizontal_scroll.css",
	"/assets/custom_filters/js/right_sidebar.js",
	"/assets/custom_filters/js/grid_column_resize.js",
	"/assets/custom_filters/js/list_column_resize.js",
}


def update_context(context):
	"""Use the Deeplinkerp base template where Frappe would use the default base."""
	template = context.get("template")
	values = {
		"favicon": BRAND_FAVICON,
		"splash_image": STARTUP_DOTS
		if template in ("www/desk.html", "www/login.html")
		else BRAND_SPLASH_IMAGE,
	}
	if template == "www/login.html" and context.get("logo") == BRAND_SPLASH_IMAGE:
		values["logo"] = BRAND_FAVICON
	if template == "www/desk.html" and context.get("boot"):
		_desk_assets(context, values)
		# Replace only known old hook URLs. A newer include wins on the next image update.
		for key in ("app_include_js", "app_include_css"):
			assets = values.get(key, context.get(key, []))
			if any(url in DESK_ASSET_UPDATES for url in assets):
				values[key] = [
					url.partition("?")[0] + "?v=" + DESK_ASSET_UPDATES[url]
					if url in DESK_ASSET_UPDATES
					else url
					for url in assets
				]
		_defer_route_assets(context, values)

	base_template_path = context.get("base_template_path")
	if base_template_path and base_template_path != "templates/base.html":
		return values

	values["base_template_path"] = BRAND_BASE_TEMPLATE
	return values


def _defer_route_assets(context, values):
	request = getattr(frappe.local, "request", None)
	if not request or (request.path != "/desk" and not request.path.startswith("/desk/")):
		return
	scripts = values.get("app_include_js", context.get("app_include_js", []))
	if not any(
		url.partition("?")[0] == "/assets/deeplinkerp_branding/js/desk_first_load.js" for url in scripts
	):
		return
	# Direct links keep native parallel downloads. Preserve hook URLs (including hot revisions).
	entry = request.path.removeprefix("/desk").strip("/").split("/")[0] or context["boot"].get("home_page")
	boot = values.get("boot", context["boot"])
	late = []
	loader = "/assets/deeplinkerp_branding/js/desk_first_load.js?v="
	mode = (boot.get("deeplinkerp_interface_mode") or {}).get("effective_mode")
	ledger = (
		entry == "logistics"
		and boot.get("dlp_initial_logistics")
		and mode in ("dl", "classic")
		and (loader + DESK_ASSET_UPDATES[loader + "4"]) in scripts
	)
	deferred = {}
	for key in ("app_include_css", "app_include_js"):
		keep = []
		for url in values.get(key, context.get(key, [])):
			path = url.partition("?")[0]
			if ledger and path in AFTER_LEDGER and (mode == "dl" or not path.endswith("/right_sidebar.js")):
				late.append(url)
				continue
			routes = ASSET_ROUTES.get(path)
			if routes and entry not in routes:
				deferred.setdefault(routes, []).append(url)
			else:
				keep.append(url)
		values[key] = keep
	# Preserve original hook parameters and defer lists. Only a deployed, matching
	# asset revision may opt out of revalidation in the browser.
	manifest = request.headers.get("X-ERP-Assets")
	if manifest:
		import re

		revisions = dict(re.findall(r"(?:^|,)(/assets/[\w./-]+):([a-f0-9]{16})(?=,|$)", manifest))
		for key in ("app_include_css", "app_include_js"):
			for i, url in enumerate(values[key]):
				path, sep, _ = url.partition("?")
				if path in revisions and "#" not in url:
					values[key][i] = url + ("&" if sep else "?") + "dlp_rev=" + revisions[path]
	if entry == "purchase-order" and not request.args:
		boot = frappe._dict(boot)
		_initial_purchase_order(boot, request.path)
		values["boot"] = boot
	if ledger or boot.get("dlp_initial_order"):
		_preload_register_assets(values)
	if deferred or late:
		values["boot"] = frappe._dict(boot, dlp_route_assets=list(deferred.items()))
		if late:
			values["boot"]["dlp_after_ledger"] = late


def _initial_purchase_order(boot, path):
	"""Use the same read and permissions as opening the form, only on this private Desk response."""
	import re

	from frappe.desk.form.load import getdoc

	match = re.fullmatch(r"/desk/purchase-order/(PUR-ORD-[\w-]+)", path)
	if not match or "Purchase Order" not in boot.get("user", {}).get("can_read", []):
		return
	previous, messages = frappe.local.response, frappe.local.message_log
	try:
		frappe.local.response = frappe._dict(docs=[])
		frappe.local.message_log = []
		getdoc("Purchase Order", match[1])
		response = frappe.local.response
		if response.docs and response.docinfo and not frappe.local.message_log:
			data = _boot_json(response)
			if len(data.encode()) <= 350_000:
				boot["dlp_initial_order"] = data
	except (frappe.PermissionError, frappe.DoesNotExistError):
		pass  # Native routing owns the error page.
	except Exception:
		frappe.logger().warning("Desk will load the purchase order on demand", exc_info=True)
	finally:
		frappe.local.response, frappe.local.message_log = previous, messages


def _preload_register_assets(values):
	# Hint the authorized, content-addressed page script before the inline boot
	# document finishes downloading. Never include the ledger data or filters.
	import re

	from frappe.utils.jinja_globals import bundled_asset
	from frappe.website import utils

	versions = {url.partition("?")[0] + "?v=" + rev for url, rev in DESK_ASSET_UPDATES.items()}
	page = "/api/method/deeplinkerp_branding.web_context.desk_page?name=logistics&panel=&v="
	hints = [
		f"<{url}>; rel=preload; as=script"
		for url in values["app_include_js"]
		if url.startswith(page) and re.fullmatch("[a-f0-9]{64}", url[len(page) :])
	][:1]
	# Revalidated scripts take precedence over year-long cached framework bundles.
	bundles = []
	for key, kind in (("app_include_css", "style"), ("app_include_js", "script")):
		for url in values[key]:
			if url.partition("&dlp_rev=")[0] in versions:
				hints.append(f"<{bundled_asset(url)}>; rel=preload; as={kind}")
			elif url in ("desk.bundle.css", "libs.bundle.js", "desk.bundle.js"):
				bundles.append(f"<{bundled_asset(url)}>; rel=preload; as={kind}")
	hints.extend(bundles)
	if hasattr(utils, "_fit_links_within_limit"):
		hints = utils._fit_links_within_limit(hints, 1000)
	else:
		while len(",".join(hints).encode()) > 1000:
			hints.pop()
	if hints:
		frappe.local.response_headers.setdefault("Link", ",".join(hints))


def _desk_assets(context, values):
	from frappe.translate import get_messages_for_boot

	boot = frappe._dict(context["boot"])
	# Reuse the small tab icon for built-in Desk icons without changing the cached session.
	if icons := boot.get("desktop_icons"):
		boot["desktop_icons"] = [
			dict(icon, logo_url=BRAND_FAVICON) if icon.get("logo_url") == BRAND_SPLASH_IMAGE else icon
			for icon in icons
		]
		values["boot"] = boot
	messages = boot.get("__messages")
	# An app can extend this user's boot dictionary. Only the shared catalogue is cacheable.
	if not messages or messages != get_messages_for_boot():
		return
	version = sha256(_translation_script(messages)).hexdigest()
	query = urlencode({"v": version, "_lang": context["lang"]})
	url = f"/api/method/deeplinkerp_branding.web_context.desk_messages?{query}"
	# Desk initializes both references before loading the app scripts. Leave the session cache intact.
	boot["__messages"] = {}
	values["boot"] = boot
	values["app_include_js"] = [url, *_initial_pages(boot), *context["app_include_js"]]


def _initial_pages(boot):
	"""Let the browser fetch the authorized entry page alongside Desk's own assets."""
	request = getattr(frappe.local, "request", None)
	if not request or not request.path.startswith("/desk/"):
		return
	name = request.path.split("/")[2]
	if name == "procurement-trade":
		name = "procurement-sourcing"
	pages = boot.get("page_info") or {}
	if name not in pages:
		return
	targets = [(name, "")]
	if name == "logistics":
		from deeplinkerp_branding.services.logistics_ledger import PANELS

		panel = request.args.get("panel")
		if PANELS.get(panel) in pages:
			targets.append((PANELS[panel], panel))
	for page, panel in targets:
		try:
			script = _page_script(page, panel)
		except (frappe.PermissionError, frappe.DoesNotExistError):
			# desk_page.get marks a denied API response. Desk itself must still be usable.
			frappe.response.pop("403", None)
			continue
		except Exception:
			frappe.logger().warning("Desk will load %s on demand", page, exc_info=True)
			continue
		if script:
			if panel == "cost":
				_initial_cost_list(boot)
			elif page == "logistics" and not request.args and request.path.rstrip("/") == "/desk/logistics":
				_initial_logistics(boot)
			elif page == "finance-center" and "budget" in frappe.get_installed_apps():
				_initial_finance(boot)
			query = urlencode({"name": page, "panel": panel, "v": sha256(script).hexdigest()})
			yield f"/api/method/deeplinkerp_branding.web_context.desk_page?{query}"


def _boot_json(data):
	"""Encode response-only data inside the inline Desk boot script."""
	from frappe.utils.response import json_handler

	return frappe.utils.orjson_dumps(data, default=json_handler).replace("<", "\\u003c")


def _initial_logistics(boot):
	"""Only the current Desk response may carry this user's unfiltered first page."""
	try:
		from .services.logistics_desk import home

		if frappe.has_permission("DLP Shipment", "read"):
			data = _boot_json(home(view="combined", year="follow"))
			if len(data.encode()) <= 350_000:
				boot["dlp_initial_logistics"] = data
	except frappe.PermissionError:
		return
	except Exception:
		frappe.logger().warning("Logistics will load on demand", exc_info=True)


def _initial_finance(boot):
	try:
		from budget.api.finance_center import context

		# Use the same user and permission checks as the JSON endpoint. Never place this in desk_page.
		boot["dlp_initial_finance"] = _boot_json(context())
	except frappe.PermissionError:
		# Leave access messages to the normal endpoint without breaking the Desk shell.
		return
	except Exception:
		frappe.logger().warning("Finance Center will request its context on demand", exc_info=True)


def _initial_cost_list(boot):
	"""One authorized first page for this no-store HTML response only."""
	try:
		from overseas_costing.api.workbench import get_batches

		result = get_batches(filters_json={"include_history": 1, "review_status": "pending"}, list_view=1)
		if result.get("ok"):
			boot["dlp_initial_cost_list"] = _boot_json(result)
	except Exception:
		# The normal list request handles errors and retries without blocking the Desk shell.
		frappe.logger().warning("Cost workbench will load its first page on demand", exc_info=True)


def _page_script(name, panel):
	from frappe.desk.desk_page import get

	if panel:
		from deeplinkerp_branding.services.logistics_ledger import PANELS, panel_page

		if PANELS.get(panel) != name:
			raise frappe.PermissionError
		page = panel_page(name)
	else:
		page = get(name)
	if page.get("_dynamic_page") or page.get("standard") != "Yes" or not page.get("script"):
		return
	# PageView consumes only the static definition. Never ship user data or child rows.
	fields = (
		("name", "script", "style")
		if panel
		else (
			"doctype",
			"name",
			"title",
			"module",
			"script",
			"style",
			"content",
		)
	)
	data = frappe.utils.orjson_dumps({field: page.get(field) for field in fields}, decode=False)
	if panel:
		return b"frappe.boot.dlp_logistics_panel=" + data + b";"
	return b"frappe.boot.docs.push(" + data + b");"


@frappe.whitelist(methods=["GET"])
def desk_page(name: str, v: str, panel: str = ""):
	if frappe.session.data.get("user_type") != "System User":
		raise frappe.PermissionError
	script = _page_script(name, panel)
	if not script:
		raise frappe.DoesNotExistError
	return _private_script(script, v)


def _translation_script(messages):
	return (
		b"frappe._messages=frappe.boot.__messages=" + frappe.utils.orjson_dumps(messages, decode=False) + b";"
	)


@frappe.whitelist(methods=["GET"])
def desk_messages(v: str):
	from frappe.translate import get_messages_for_boot

	if frappe.session.data.get("user_type") != "System User":
		raise frappe.PermissionError
	return _private_script(_translation_script(get_messages_for_boot()), v)


def _private_script(script, v):
	response = Response(script, mimetype="application/javascript")
	response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
	# A deployment between rendering the HTML and fetching a script must not poison the old URL.
	if v == sha256(script).hexdigest():
		response.headers["Cache-Control"] = "private, max-age=2592000, immutable"
	else:
		response.headers["Cache-Control"] = "no-store"
	return response
