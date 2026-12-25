app_name = "deeplinkerp_branding"
app_title = "Deeplinkerp Branding"
app_publisher = "yuewei"
app_description = "DeeplinkERP 品牌与全局业务定制"
app_email = "308642281@qq.com"
app_license = "mit"
required_apps = ["erpnext"]
app_logo_url = "/assets/deeplinkerp_branding/logo/erp_logo_rounded_192.png?v=0.0.9"
favicon = "/assets/deeplinkerp_branding/logo/erp_logo_rounded_64.png?v=0.0.9"
splash_image = "/assets/deeplinkerp_branding/logo/erp_logo_rounded_192.png?v=0.0.9"

# Apps
# ------------------

add_to_apps_screen = [
	{
		"name": app_name,
		"logo": "/assets/deeplinkerp_branding/logo/erp_logo_rounded_192.png?v=0.0.9",
		"title": app_title,
		"route": "/app/deeplinkerp-settings",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_css = [
	"/assets/deeplinkerp_branding/css/dlp_ui.css?v=0.0.2",
	"/assets/deeplinkerp_branding/css/desk_first_load.css?v=1",
	"/assets/deeplinkerp_branding/css/stock_entry_form.css?v=0.0.6",
	"/assets/deeplinkerp_branding/css/stock_entry_view.css?v=1",
	"/assets/deeplinkerp_branding/css/stock_movement_workspace.css?v=5",
	"/assets/deeplinkerp_branding/css/deeplinkerp_navigation.css?v=0.0.15",
	"/assets/deeplinkerp_branding/css/logistics_workspace.css?v=20261215-3",
	"/assets/deeplinkerp_branding/css/purchase_payments.css?v=proc-group-20261214-1",
	"/assets/deeplinkerp_branding/css/list_chrome.css?v=0.0.3",
	"/assets/deeplinkerp_branding/css/purchase_order_list.css?v=0.0.48",
	"/assets/deeplinkerp_branding/css/operating_expenses.css?v=0.0.11",
	"/assets/deeplinkerp_branding/css/sales_order_list.css?v=0.0.19",
	"/assets/deeplinkerp_branding/css/doc_overview.css?v=0.0.2",
	"/assets/deeplinkerp_branding/css/inventory_detail.bundle.css?v=0.0.19",
	"/assets/deeplinkerp_branding/css/item_create_layout.css?v=0.0.1",
	"/assets/deeplinkerp_branding/css/form_grid_insert.css?v=0.0.1",
	"/assets/deeplinkerp_branding/css/business_tables.css?v=1",
	"/assets/deeplinkerp_branding/css/stock_ledger_view.css?v=3",
	"/assets/deeplinkerp_branding/css/permission_editor.css?v=0.0.2",
]
app_include_js = [
	"/assets/deeplinkerp_branding/js/desk_first_load.js?v=4",
	"/assets/deeplinkerp_branding/js/procurement_proofs.js?v=proc234-20261213b",
	"/assets/deeplinkerp_branding/js/compact_list.js?v=proc-split-20261213-1",
	"/assets/deeplinkerp_branding/js/sales_order_status.js?v=0.0.4",
	"/assets/deeplinkerp_branding/js/doc_overview.js?v=0.0.2",
	"/assets/deeplinkerp_branding/js/purchase_material_list.js?v=ap-20261211-1",
	"/assets/deeplinkerp_branding/js/material_request_workspace.js?v=10",
	"/assets/deeplinkerp_branding/js/purchase_payments.js?v=proc-split-20261213-1",
	"/assets/deeplinkerp_branding/js/purchase_workflow.js?v=proc-group-20261214-1",
	"/assets/deeplinkerp_branding/js/sales_receipt_form.js?v=0.0.4",
	"/assets/deeplinkerp_branding/js/crossborder_procurement.js?v=0.0.5",
	"/assets/deeplinkerp_branding/js/purchase_source.js?v=proc-group-20261214-1",
	"/assets/deeplinkerp_branding/js/oa_purchase_request.js?v=0.0.1",
	"/assets/deeplinkerp_branding/js/operating_payment_panel.js?v=0.0.8",
	"/assets/deeplinkerp_branding/js/operating_expense_settings.js?v=0.0.2",
	"/assets/deeplinkerp_branding/js/operating_expense_drawer.js?v=0.0.25",
	"/assets/deeplinkerp_branding/js/operating_expenses.js?v=0.0.14",
	"/assets/deeplinkerp_branding/js/unified_purchase_list.js?v=proc-links-20261213-1",
	"/assets/deeplinkerp_branding/js/deeplinkerp_navigation.js?v=0.0.27",
	"/assets/deeplinkerp_branding/js/logistics_workspace.js?v=20261216-1",
	"/assets/deeplinkerp_branding/js/deeplinkerp_interface_mode.js?v=0.0.3",
	"/assets/deeplinkerp_branding/js/deeplinkerp_branding.js?v=0.0.37",
	"/assets/deeplinkerp_branding/js/inventory_detail.bundle.js?v=0.0.41",
	"/assets/deeplinkerp_branding/js/inventory_bom_lookup.js?v=0.0.4",
	"/assets/deeplinkerp_branding/js/inventory_number_display.js?v=3",
	"/assets/deeplinkerp_branding/js/selection_dropdown.bundle.js",
	"/assets/deeplinkerp_branding/js/form_grid_insert.js?v=0.0.3",
	"/assets/deeplinkerp_branding/js/stock_ledger_view.js?v=3",
]

# include js, css files in header of web template
web_include_css = "/assets/deeplinkerp_branding/css/deeplinkerp_branding.css"
# web_include_js = "/assets/deeplinkerp_branding/js/deeplinkerp_branding.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "deeplinkerp_branding/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
doctype_list_js = {
	**{
		doctype: "public/js/compact_list.js"
		for doctype in (
			"Request for Quotation",
			"Supplier Quotation",
			"Quotation",
			"Purchase Invoice",
			"Payment Entry",
			"Sales Invoice",
			"Delivery Note",
			"POS Invoice",
			"POS Opening Entry",
			"POS Closing Entry",
			"OA Purchase Request",
		)
	},
	"Purchase Receipt": "public/js/purchase_receipt_list.js",
	"Sales Order": "public/js/sales_order_list.js",
	"Purchase Order": "public/js/purchase_order_list.js",
	"Material Request": "public/js/material_request_list.js",
	"Stock Entry": "public/js/stock_movement_list.js",
}
doctype_js = {
	"Material Request": "public/js/material_request_form.js",
	**{
		doctype: "public/js/purchase_payment_form.js"
		for doctype in ("Purchase Order", "Purchase Receipt", "Purchase Invoice", "Payment Entry")
	},
}
doctype_js["OA Purchase Request"] = "public/js/oa_purchase_request.js"
doctype_js["Item"] = "public/js/item_form.js"
doctype_js["Sales Order"] = [
	"public/js/sales_order_company.js",
	"public/js/sales_order_form.js",
	"public/js/sales_order_overview.js",
]
doctype_js["Stock Entry"] = [
	"public/js/stock_entry_quantity_labels.js",
	"public/js/stock_entry_location_dropdown.js",
	"public/js/stock_entry_locations.js",
	"public/js/stock_entry_items.js",
	"public/js/stock_entry_form.js",
	"public/js/stock_entry_zero_receipt.js",
	"public/js/stock_entry_view.js",
]
for permission_doctype in ("User", "Role Profile", "Module Profile"):
	doctype_js[permission_doctype] = "public/js/permission_editor.js"
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "deeplinkerp_branding/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

boot_session = "deeplinkerp_branding.deeplinkerp_branding.branding.apply_boot_branding"

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "deeplinkerp_branding.utils.jinja_methods",
# 	"filters": "deeplinkerp_branding.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "deeplinkerp_branding.install.before_install"
after_install = [
	"deeplinkerp_branding.purchase_reversal_install.install_native_intent_index",
	"deeplinkerp_branding.inventory_install.after_install",
	"deeplinkerp_branding.procurement_navigation.ensure_procurement_navigation",
	"deeplinkerp_branding.operating_navigation.ensure_operating_navigation",
]
after_install.append("deeplinkerp_branding.mexico_expense_install.after_migrate")

# Uninstallation
# ------------

# before_uninstall = "deeplinkerp_branding.uninstall.before_uninstall"
# after_uninstall = "deeplinkerp_branding.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "deeplinkerp_branding.utils.before_app_install"
# after_app_install = "deeplinkerp_branding.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "deeplinkerp_branding.utils.before_app_uninstall"
# after_app_uninstall = "deeplinkerp_branding.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "deeplinkerp_branding.build.after_build"
after_migrate = [
	"deeplinkerp_branding.deeplinkerp_branding.branding.apply_deeplinkerp_settings_branding",
	"deeplinkerp_branding.inventory_install.after_migrate",
	"deeplinkerp_branding.procurement_navigation.ensure_procurement_navigation",
	"deeplinkerp_branding.operating_expense_install.after_migrate",
	"deeplinkerp_branding.purchase_source_install.after_migrate",
	"deeplinkerp_branding.purchase_fulfilment_install.after_migrate",
	"deeplinkerp_branding.purchase_reversal_install.after_migrate",
	"deeplinkerp_branding.services.logistics_orders.install_scope",
	"deeplinkerp_branding.operating_navigation.ensure_operating_navigation",
	"deeplinkerp_branding.mexico_expense_install.after_migrate",
	"deeplinkerp_branding.operating_expense_install.ensure_sync_templates",
]

permission_query_conditions = {
	dt: "deeplinkerp_branding.services.operating_expenses.permission_query_conditions"
	for dt in (
		"Operating Expense Source",
		"Operating Expense Mapping",
		"Operating Expense Event",
		"Operating Expense Takeover",
		"Operating Expense Payment",
	)
}
has_permission = {
	dt: "deeplinkerp_branding.services.operating_expenses.has_permission"
	for dt in (
		"Operating Expense Source",
		"Operating Expense Mapping",
		"Operating Expense Event",
		"Operating Expense Takeover",
		"Operating Expense Payment",
	)
}
permission_query_conditions["OA Purchase Request"] = (
	"deeplinkerp_branding.services.purchase_source_service.permission_query_conditions"
)
has_permission["OA Purchase Request"] = "deeplinkerp_branding.services.purchase_source_service.has_permission"
permission_query_conditions["Purchase Fulfilment Link"] = (
	"deeplinkerp_branding.services.purchase_fulfilment_service.permission_query_conditions"
)
has_permission["Purchase Fulfilment Link"] = (
	"deeplinkerp_branding.services.purchase_fulfilment_service.has_permission"
)
permission_query_conditions["DLP Shipment"] = (
	"deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment.permission_query_conditions"
)
has_permission["DLP Shipment"] = (
	"deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment.has_permission"
)
permission_query_conditions["Mexico Expense Line"] = (
	"deeplinkerp_branding.services.mexico_expenses.permission_query_conditions"
)
has_permission["Mexico Expense Line"] = "deeplinkerp_branding.services.mexico_expenses.has_permission"
permission_query_conditions["Mexico Expense Source"] = (
	"deeplinkerp_branding.services.mexico_expenses.source_permission_query_conditions"
)
has_permission["Mexico Expense Source"] = (
	"deeplinkerp_branding.services.mexico_expenses.source_has_permission"
)
has_permission["Mexico Expense Settings"] = (
	"deeplinkerp_branding.services.mexico_expenses.settings_has_permission"
)
permission_query_conditions["Item"] = (
	"deeplinkerp_branding.services.factory_inventory_access.item_query_conditions"
)
has_permission["Item"] = "deeplinkerp_branding.services.factory_inventory_access.has_item_permission"
has_permission["Prepared Report"] = (
	"deeplinkerp_branding.services.factory_inventory_access.has_prepared_report_permission"
)
doc_events = {
	"DocShare": {
		"validate": "deeplinkerp_branding.services.factory_inventory_access.validate_inventory_share"
	},
	"Journal Entry": {
		"validate": "deeplinkerp_branding.services.operating_expenses.validate_operating_journal"
	},
	"File": {
		"validate": "deeplinkerp_branding.services.operating_payment_service.validate_payment_file",
		"on_trash": "deeplinkerp_branding.services.operating_payment_service.validate_payment_file",
	},
}
doc_events["OA Purchase Request"] = {
	"validate": "deeplinkerp_branding.services.purchase_source_service.validate_managed_source",
	"before_rename": "deeplinkerp_branding.services.purchase_source_service.protect_managed_source_identity",
	"on_trash": "deeplinkerp_branding.services.purchase_source_service.protect_managed_source_identity",
}
doc_events["Company"] = {
	"on_update": "deeplinkerp_branding.services.regional_expense_automatic.company_changed"
}
doc_events["Purchase Order"] = {
	"validate": "deeplinkerp_branding.services.purchase_source_service.validate_managed_order",
	"before_submit": "deeplinkerp_branding.services.purchase_source_service.validate_source_before_submit",
}
for event in ("before_update_after_submit", "before_rename", "on_trash"):
	doc_events["Purchase Order"][event] = (
		"deeplinkerp_branding.services.procurement_sourcing_orders.validate_order"
	)
doc_events["Journal Entry"]["before_submit"] = (
	"deeplinkerp_branding.services.purchase_source_service.validate_draft_supplier_before_submit"
)
doc_events["Supplier"] = {
	event: "deeplinkerp_branding.services.purchase_source_service.protect_draft_supplier"
	for event in ("before_rename", "on_trash")
}
for procurement_doctype in ("Purchase Order", "Purchase Receipt", "Purchase Invoice", "Payment Entry"):
	events = doc_events.setdefault(procurement_doctype, {})
	if procurement_doctype != "Purchase Order":
		events["before_submit"] = (
			"deeplinkerp_branding.services.purchase_source_service.validate_draft_supplier_before_submit"
		)
	for procurement_event in ("on_update", "on_submit", "on_cancel", "on_update_after_submit"):
		events[procurement_event] = "deeplinkerp_branding.services.purchase_consistency.register_document"
doc_events.setdefault("Stock Entry", {})["before_submit"] = (
	"deeplinkerp_branding.services.material_request_workspace.validate_issue_location"
)
doc_events["Integration Request"] = {
	"on_trash": "deeplinkerp_branding.services.purchase_operation.protect_audit",
	"before_rename": "deeplinkerp_branding.services.purchase_operation.protect_audit",
}
doc_events["Repost Item Valuation"] = {
	"on_submit": "deeplinkerp_branding.services.purchase_consistency.check_native_repost",
	"on_trash": "deeplinkerp_branding.services.purchase_native_repost.protect_task",
	"before_rename": "deeplinkerp_branding.services.purchase_native_repost.protect_task",
}
extend_doctype_class = {
	"File": ["deeplinkerp_branding.services.purchase_native_repost.CheckpointFileBoundary"],
	**{
		doctype: ["deeplinkerp_branding.services.purchase_consistency.ProcurementControllerBoundary"]
		for doctype in ("Purchase Order", "Purchase Receipt", "Purchase Invoice", "Payment Entry")
	},
	"Integration Request": ["deeplinkerp_branding.services.purchase_operation.ProcurementAuditRetention"],
	**{
		doctype: ["deeplinkerp_branding.services.purchase_repost_boundary.NativeRangeBoundary"]
		for doctype in (
			"Stock Entry",
			"Delivery Note",
			"Sales Invoice",
			"Stock Reconciliation",
			"Landed Cost Voucher",
			"Material Request",
		)
	},
	**{
		doctype: ["deeplinkerp_branding.services.purchase_repost_boundary.PointerBoundary"]
		for doctype in ("Bin", "Repost Item Valuation")
	},
}
before_request = ["deeplinkerp_branding.services.purchase_repost_boundary.before_execution"]
for _status_doctype in ("Purchase Order", "Purchase Receipt", "Material Request"):
	extend_doctype_class[_status_doctype].append(
		"deeplinkerp_branding.services.purchase_repost_boundary.NativeStatusBoundary"
	)
before_job = ["deeplinkerp_branding.services.purchase_repost_boundary.before_execution"]
override_whitelisted_methods = {
	"oa_purchase_request.oa_purchase_request.oa_purchase_request.create_purchase_order": "deeplinkerp_branding.services.purchase_source_service.legacy_create_purchase_order"
}
override_whitelisted_methods.update(
	{
		"erpnext.stock.utils.get_stock_balance": "deeplinkerp_branding.services.factory_inventory_access.stock_balance",
		"erpnext.stock.utils.get_latest_stock_qty": "deeplinkerp_branding.services.factory_inventory_access.latest_stock_qty",
		"erpnext.stock.doctype.stock_entry.stock_entry.get_warehouse_details": "deeplinkerp_branding.services.factory_inventory_access.stock_entry_warehouse_details",
		"frappe.desk.query_report.run": "deeplinkerp_branding.services.factory_inventory_access.run_stock_report",
		"frappe.desk.query_report.export_query": "deeplinkerp_branding.services.factory_inventory_access.export_stock_report",
		"frappe.core.doctype.prepared_report.prepared_report.make_prepared_report": "deeplinkerp_branding.services.factory_inventory_access.prepare_stock_report",
	}
)
override_whitelisted_methods["erpnext.stock.doctype.material_request.material_request.make_stock_entry"] = (
	"deeplinkerp_branding.services.material_request_workspace.make_stock_entry"
)
override_whitelisted_methods.update(
	{
		"frappe.desk.form.save.savedocs": "deeplinkerp_branding.services.purchase_consistency.savedocs",
		"frappe.desk.form.save.cancel": "deeplinkerp_branding.services.purchase_consistency.cancel",
		"erpnext.buying.doctype.purchase_order.purchase_order.update_status": "deeplinkerp_branding.services.purchase_repost_boundary.update_purchase_order_status",
		"erpnext.buying.doctype.purchase_order.purchase_order.close_or_unclose_purchase_orders": "deeplinkerp_branding.services.purchase_repost_boundary.close_or_unclose_purchase_orders",
		"erpnext.controllers.accounts_controller.update_child_qty_rate": "deeplinkerp_branding.services.purchase_repost_boundary.update_child_qty_rate",
	}
)
scheduler_events = {
	"cron": {
		"*/15 * * * *": [
			"deeplinkerp_branding.services.operating_expenses.scheduled_sync",
			"deeplinkerp_branding.services.purchase_source_service.scheduled_sync",
			"deeplinkerp_branding.services.purchase_reversal_progress.recover",
		]
	}
}
scheduler_events["cron"]["*/30 * * * *"] = ["deeplinkerp_branding.services.mexico_expenses.scheduled_sync"]
website_context = {
	"favicon": "/assets/deeplinkerp_branding/logo/erp_logo_rounded_64.png?v=0.0.9",
	"splash_image": "/assets/deeplinkerp_branding/logo/erp_logo_rounded_192.png?v=0.0.9",
}

website_redirects = [
	{
		"source": "/favicon.ico",
		"target": "/assets/deeplinkerp_branding/logo/erp_logo_rounded_64.png?v=0.0.9",
		"redirect_http_status": 302,
	},
	{
		"source": "/apple-touch-icon.png",
		"target": "/assets/deeplinkerp_branding/logo/erp_logo_rounded_180.png?v=0.0.9",
		"redirect_http_status": 302,
	},
	{
		"source": "/apple-touch-icon-precomposed.png",
		"target": "/assets/deeplinkerp_branding/logo/erp_logo_rounded_180.png?v=0.0.9",
		"redirect_http_status": 302,
	},
	{
		"source": "/site.webmanifest",
		"target": "/assets/deeplinkerp_branding/manifest.webmanifest?v=0.0.9",
		"redirect_http_status": 302,
	},
	{
		"source": "/manifest.json",
		"target": "/assets/deeplinkerp_branding/manifest.webmanifest?v=0.0.9",
		"redirect_http_status": 302,
	},
]

update_website_context = "deeplinkerp_branding.web_context.update_context"
# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "deeplinkerp_branding.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"deeplinkerp_branding.tasks.all"
# 	],
# 	"daily": [
# 		"deeplinkerp_branding.tasks.daily"
# 	],
# 	"hourly": [
# 		"deeplinkerp_branding.tasks.hourly"
# 	],
# 	"weekly": [
# 		"deeplinkerp_branding.tasks.weekly"
# 	],
# 	"monthly": [
# 		"deeplinkerp_branding.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "deeplinkerp_branding.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "deeplinkerp_branding.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "deeplinkerp_branding.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "deeplinkerp_branding.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["deeplinkerp_branding.utils.before_request"]
# after_request = ["deeplinkerp_branding.utils.after_request"]

# Job Events
# ----------
# before_job = ["deeplinkerp_branding.utils.before_job"]
# after_job = ["deeplinkerp_branding.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"deeplinkerp_branding.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

extend_doctype_class.setdefault("Stock Entry", []).append(
	"deeplinkerp_branding.services.stock_entry_print.StockIssuePrint"
)
override_whitelisted_methods["frappe.utils.print_format.download_pdf"] = (
	"deeplinkerp_branding.services.stock_entry_print.download_pdf"
)
after_install.append("deeplinkerp_branding.services.stock_entry_print.install_issue_order_field")
after_migrate.append("deeplinkerp_branding.services.stock_entry_print.install_issue_order_field")

after_install.append("deeplinkerp_branding.services.material_request_number.install")
after_migrate.append("deeplinkerp_branding.services.material_request_number.install")
assert "before_validate" not in doc_events.get("Material Request", {})
doc_events.setdefault("Material Request", {})["before_validate"] = (
	"deeplinkerp_branding.services.material_request_number.assign_number"
)

# MES BOM register: opt-in future default only; never rewrite historical references.
after_migrate.append("deeplinkerp_branding.mes_bom_install.maintain_product_view")
for source_type in ("MES BOM Source Draft", "MES BOM Registration"):
	permission_query_conditions[source_type] = (
		"deeplinkerp_branding.services.mes_bom_register.source_query_condition"
	)
	has_permission[source_type] = "deeplinkerp_branding.services.mes_bom_register.source_document_permission"
permission_query_conditions["MES BOM Registration"] = (
	"deeplinkerp_branding.services.mes_bom_register.registration_query"
)
doc_events.setdefault("BOM", {}).update(
	{
		event: "deeplinkerp_branding.services.mes_bom_register.guard_bom"
		for event in ("validate", "before_submit", "before_cancel", "before_update_after_submit", "on_trash")
	}
)

# Mexican factory fulfilment and the Lemos statement.
after_migrate.append("deeplinkerp_branding.services.lemos_setup.install")
after_install.append("deeplinkerp_branding.services.lemos_setup.install")

for dt, events in {
	"Sales Order": {
		"before_validate": "factory_posting.set_order_warehouses",
		"before_insert": "lemos_orders.guard_child_identity",
		"validate": "lemos_orders.validate_identity",
		"before_update_after_submit": "lemos_orders.validate_parent_change",
		"before_cancel": "lemos_orders.cancel_open_children",
	},
	"Stock Entry": {
		"before_validate": "lemos_receipts.protect_origin",
		"before_update_after_submit": "lemos_receipts.protect_origin",
	},
	"Material Request": {
		"before_validate": "lemos_material_request.check_request",
		"before_update_after_submit": "lemos_material_request.check_request",
	},
	"Delivery Note": {
		"validate": "lemos_orders.guard_fulfilment",
		"before_cancel": "lemos_residual.check_historical_cancel",
	},
	"Sales Invoice": {"validate": "lemos_orders.guard_fulfilment"},
	"Payment Entry": {"before_submit": "lemos_orders.protect_parent_allocations"},
	"Lemos Commission Settlement": {"validate": "lemos_commission.populate"},
}.items():
	for event, path in events.items():
		hooks = doc_events.setdefault(dt, {})
		existing = hooks.get(event, [])
		hooks[event] = ([existing] if isinstance(existing, str) else list(existing)) + [
			"deeplinkerp_branding.services." + path
		]

extend_doctype_class.setdefault("Sales Order", []).append(
	"deeplinkerp_branding.services.lemos_orders.FactorySalesOrder"
)
sales_order_cash_filter = "deeplinkerp_branding.services.factory_cash.order_cash_filter"
sales_order_cash_source = "deeplinkerp_branding.services.factory_cash.payment_source"
for dt in ("Delivery Note", "Sales Invoice"):
	extend_doctype_class.setdefault(dt, []).append(
		"deeplinkerp_branding.services.factory_posting.FactoryPostingReference"
	)
for mapper in ("make_delivery_note", "make_sales_invoice"):
	override_whitelisted_methods["erpnext.selling.doctype.sales_order.sales_order." + mapper] = (
		"deeplinkerp_branding.services.factory_posting." + mapper
	)

permission_query_conditions["Lemos Commission Settlement"] = (
	"deeplinkerp_branding.services.lemos_commission.settlement_conditions"
)
has_permission["Lemos Commission Settlement"] = (
	"deeplinkerp_branding.services.lemos_commission.settlement_permission"
)


# Group procurement extends the native handlers used by existing orders and payments.
def _add_group_handler(mapping, key, handler):
	existing = mapping.get(key, [])
	handlers = [existing] if isinstance(existing, str) else list(existing)
	if handler not in handlers:
		handlers.append(handler)
	mapping[key] = handlers


_add_group_handler(doctype_js, "Purchase Order", "public/js/procurement_group_order.js")
after_migrate.append("deeplinkerp_branding.services.procurement_group_routes.install")
_add_group_handler(
	scheduler_events.setdefault("cron", {}),
	"*/5 * * * *",
	"deeplinkerp_branding.services.procurement_group_dispatch.scheduled_sync",
)
for _doctype, _guard in (
	("User", "guard_binding"),
	("Company", "guard_company"),
	("Buying Settings", "guard_settings"),
):
	_add_group_handler(
		doc_events.setdefault(_doctype, {}),
		"validate",
		"deeplinkerp_branding.services.procurement_group_routes." + _guard,
	)
for _doctype in ("Purchase Receipt", "Purchase Invoice"):
	_add_group_handler(
		doc_events.setdefault(_doctype, {}),
		"before_submit",
		"deeplinkerp_branding.services.procurement_services.validate_fulfilment",
	)
for _doctype in ("Payment Entry", "Journal Entry", "Purchase Invoice"):
	for _event in ("before_submit", "before_update_after_submit"):
		_add_group_handler(
			doc_events.setdefault(_doctype, {}),
			_event,
			"deeplinkerp_branding.services.procurement_group_payments.validate_payment",
		)

# Native documents still own inventory, accounting, and cancellation.
_maquila = "deeplinkerp_branding.services.procurement_subcontract_control."
extend_doctype_class.setdefault("BOM", []).append(_maquila + "FactoryStageBOM")
extend_doctype_class.setdefault("Subcontracting Order", []).append(_maquila + "StageProcessingOrder")
after_migrate.append(_maquila + "install")
after_install.append(_maquila + "install")
extend_doctype_class.setdefault("Subcontracting Receipt", []).append(_maquila + "ProcessingReceipt")
for _doctype in ("Purchase Order", "Subcontracting Order"):
	_add_group_handler(doc_events.setdefault(_doctype, {}), "before_validate", _maquila + "validate_stage")
_add_group_handler(doc_events["Subcontracting Order"], "validate", _maquila + "validate_order")
for _event in ("validate", "before_cancel"):
	_add_group_handler(
		doc_events.setdefault("Subcontracting Receipt", {}), _event, _maquila + "validate_receipt"
	)
for _event in ("before_submit", "before_cancel"):
	_add_group_handler(doc_events["Stock Entry"], _event, _maquila + "validate_movement")
_add_group_handler(doc_events["Purchase Receipt"], "before_validate", _maquila + "normalize_service_receipt")
for _doctype in ("Purchase Receipt", "Purchase Invoice"):
	_add_group_handler(doc_events[_doctype], "validate", _maquila + "validate_settlement")

_project_purchase = "deeplinkerp_branding.services.procurement_project_control."
after_migrate.append(_project_purchase + "install")
after_install.append(_project_purchase + "install")
for _doctype in ("Purchase Order", "Purchase Receipt", "Purchase Invoice"):
	_add_group_handler(doc_events[_doctype], "before_validate", _project_purchase + "validate_asset_setup")
for _event in ("validate", "before_update_after_submit"):
	_add_group_handler(doc_events["Purchase Order"], _event, _project_purchase + "validate_order")
for _doctype in ("Purchase Receipt", "Purchase Invoice"):
	_add_group_handler(doc_events[_doctype], "validate", _project_purchase + "validate_document")

_approvals = "deeplinkerp_branding.services.approval_flows."
after_install.append(_approvals + "install")
after_migrate.append(_approvals + "install")
sales_release_checks = [_approvals + "sales_reason"]
for _doctype in ("Sales Order", "Journal Entry", "Payment Entry", "Stock Reconciliation"):
	_add_group_handler(doc_events.setdefault(_doctype, {}), "before_save", _approvals + "bind")
	_add_group_handler(doc_events[_doctype], "before_submit", _approvals + "require_signer")
	if _doctype != "Sales Order":
		_add_group_handler(doc_events[_doctype], "onload", _approvals + "onload")
		_add_group_handler(doctype_js, _doctype, "public/js/approval_flow_form.js")

_add_group_handler(doctype_js, "Purchase Order", "public/js/logistics_order.js")
for _doctype in ("Purchase Receipt", "Stock Entry"):
	_add_group_handler(
		doc_events.setdefault(_doctype, {}),
		"validate",
		"deeplinkerp_branding.services.logistics_receiving.validate_native",
	)
_add_group_handler(
	scheduler_events.setdefault("cron", {}),
	"0 8 * * *",
	"deeplinkerp_branding.services.logistics_dhl.schedule",
)
# Recheck active OA IDs after a cache clear. Bump the routing version when parsing rules change.
persistent_cache_keys = ["logistics:dhl:*", "procurement-sourcing:original-form-routing:v*:by-revision"]
_add_group_handler(
	scheduler_events["cron"], "45 8 * * *", "deeplinkerp_branding.services.logistics_tracking.collect_sea"
)
