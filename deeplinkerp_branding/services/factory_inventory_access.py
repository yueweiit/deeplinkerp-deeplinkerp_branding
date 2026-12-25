"""Company boundaries for users assigned the factory inventory role."""

import frappe
from frappe import _
from frappe.permissions import get_user_permissions
from frappe.utils import sbool
from frappe.utils.caching import request_cache

ROLE = "Factory Inventory Viewer"
STOCK_REPORTS = frozenset(("Stock Balance", "Stock Ledger"))
SCOPED_SHARE_TYPES = frozenset(
	(
		"Item",
		"Bin",
		"Warehouse",
		"Company",
		"Stock Entry",
		"Stock Ledger Entry",
		"Stock Reconciliation",
		"Inventory Original Location Snapshot",
		"Prepared Report",
	)
)


@request_cache
def _company_scope(user: str) -> str | None:
	"""None is unrestricted; an empty string denies an incomplete assignment."""
	if user == "Administrator" or ROLE not in frappe.get_roles(user):
		return None
	grants = get_user_permissions(user)
	companies = {p.doc for p in grants.get("Company", ()) if not p.applicable_for}
	warehouses = [p for p in grants.get("Warehouse", ()) if not p.applicable_for]
	return next(iter(companies)) if len(companies) == 1 and warehouses else ""


def _item_condition(company: str, *, bind: bool = False):
	# A shared Item can be present at both factories, but Bin access stays warehouse-scoped.
	owner = "%(owner)s" if bind else frappe.db.escape(company, percent=False)
	catalog_sql, params = _catalog_condition(company, bind)
	condition = f"""(
		EXISTS (
			SELECT 1 FROM `tabBin` bin
			INNER JOIN `tabWarehouse` warehouse ON warehouse.name = bin.warehouse
			WHERE bin.item_code = `tabItem`.name AND warehouse.company = {owner}
				AND warehouse.disabled = 0 AND warehouse.is_group = 0
		)
		OR EXISTS (
			SELECT 1 FROM `tabItem Default` item_default
			WHERE item_default.parent = `tabItem`.name AND item_default.company = {owner}
				AND item_default.parenttype = 'Item' AND item_default.parentfield = 'item_defaults'
		) OR {catalog_sql}
	)"""
	return condition, {**params, "owner": company}


@request_cache
def _catalog_condition(company: str, bind: bool):
	from .mexico_factory import stock_catalog

	# Some ERP sites only have the native inventory tables.
	catalog = stock_catalog() if frappe.db.exists("DocType", "MES BOM Source Draft") else None
	return _catalog_item_condition(catalog, company, bind) if catalog else ("1 = 0", {})


def _catalog_item_condition(catalog, company: str, bind: bool):
	params = {}

	def literals(values):
		if bind:
			key = f"labels_{len(params)}"
			params[key] = tuple(sorted(values))
			return f"%({key})s"
		return "(" + ", ".join(frappe.db.escape(value, percent=False) for value in sorted(values)) + ")"

	exact = {code for code in catalog.molds if catalog.assign(code).company == company} | {
		code
		for code, products in catalog.components.items()
		if any(catalog.products.get(product) == company for product in products)
	}
	terms = [f"`tabItem`.name IN {literals(exact)}"] if exact else []
	prefixes = [(code, catalog.assign(code).company == company) for code in catalog.stages]
	branches = []
	for length in catalog.stage_lengths:
		# A longer known stage overrides a shorter prefix, including when it belongs to another factory.
		for allowed in (True, False):
			codes = [code for code, owns in prefixes if len(code) == length and owns == allowed]
			if codes:
				branches.append(
					f"WHEN SUBSTR(`tabItem`.name, 1, {int(length)}) IN {literals(codes)} THEN {int(allowed)}"
				)
	if branches:
		terms.append("(CASE " + " ".join(branches) + " ELSE 0 END = 1)")
	return ("(" + " OR ".join(terms) + ")" if terms else "1 = 0"), params


def item_query_conditions(user: str | None = None) -> str:
	"""Apply the same condition to lists, links, and Item document reads."""
	company = _company_scope(user or frappe.session.user)
	if company is None:
		return ""
	return _item_condition(company)[0] if company else "1 = 0"


def has_item_permission(doc, user=None, ptype=None) -> bool:
	"""Narrow native permissions without granting extra document actions."""
	company = _company_scope(user or frappe.session.user)
	if company is None:
		return True
	if not company:
		return False
	if ptype == "create" and doc.is_new():
		return True
	# Desk hooks require an escaped SQL predicate, but a direct lookup can bind every value.
	condition, params = _item_condition(company, bind=True)
	return bool(
		frappe.db.sql(
			"SELECT 1 FROM `tabItem` WHERE name = %(item)s AND " + condition + " LIMIT 1",
			{**params, "item": doc.name},
		)
	)


def _require_scope(company: str, doctype: str, name: str) -> None:
	if not company or not isinstance(name, str) or not name:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if doctype == "Warehouse" and frappe.db.get_value(doctype, name, "company") != company:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if doctype == "Item":
		# Shared materials may have unrelated company default fields on the full Item document.
		if frappe.has_permission("Item", "read") and frappe.get_list(
			"Item", filters={"name": name}, pluck="name"
		):
			return
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	frappe.has_permission(doctype, "read", doc=name, throw=True)


def validate_inventory_share(doc, method=None):
	"""Do not let direct grants to a scoped account override inventory restrictions."""
	if doc.share_doctype in SCOPED_SHARE_TYPES and doc.user and _company_scope(doc.user) is not None:
		frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def stock_balance(
	item_code: str,
	warehouse: str,
	posting_date: str | None = None,
	posting_time: str | None = None,
	with_valuation_rate: bool | int | str = False,
	with_serial_no: bool | int | str = False,
	inventory_dimensions_dict: str | dict | None = None,
):
	from erpnext.stock.utils import get_stock_balance

	company = _company_scope(frappe.session.user)
	if company is not None:
		_require_scope(company, "Item", item_code)
		_require_scope(company, "Warehouse", warehouse)
		# The native serial lookup is not warehouse-specific.
		if sbool(with_serial_no):
			frappe.throw(_("Not permitted"), frappe.PermissionError)
		with_serial_no = False
	return get_stock_balance(
		item_code,
		warehouse,
		posting_date,
		posting_time,
		with_valuation_rate,
		with_serial_no,
		inventory_dimensions_dict,
	)


@frappe.whitelist()
def latest_stock_qty(item_code: str, warehouse: str | None = None):
	from erpnext.stock.utils import get_latest_stock_qty

	company = _company_scope(frappe.session.user)
	if company is None:
		return get_latest_stock_qty(item_code, warehouse)
	_require_scope(company, "Item", item_code)
	bin_filters = {"item_code": item_code}
	if warehouse:
		_require_scope(company, "Warehouse", warehouse)
		lft, rgt = frappe.db.get_value("Warehouse", warehouse, ("lft", "rgt"))
		leaves = frappe.get_list(
			"Warehouse",
			filters={"company": company, "is_group": 0, "lft": [">=", lft], "rgt": ["<=", rgt]},
			pluck="name",
			limit_page_length=0,
		)
		if not leaves:
			return None
		bin_filters["warehouse"] = ["in", leaves]
	rows = frappe.get_list(
		"Bin",
		filters=bin_filters,
		fields=[{"SUM": "actual_qty", "as": "qty"}],
		order_by=None,
	)
	return rows[0]["qty"] if rows else None


@frappe.whitelist()
def stock_entry_warehouse_details(args: str | dict):
	"""Keep the native get_warehouse_details(args) contract used by ERPNext's Stock Entry form."""
	from erpnext.stock.doctype.stock_entry.stock_entry import get_warehouse_details

	company = _company_scope(frappe.session.user)
	if company is not None:
		data = frappe.parse_json(args)
		if not isinstance(data, dict) or data.get("company") not in (None, "", company):
			frappe.throw(_("Not permitted"), frappe.PermissionError)
		if data.get("item_code"):
			_require_scope(company, "Item", data["item_code"])
		if data.get("warehouse"):
			_require_scope(company, "Warehouse", data["warehouse"])
		args = {**data, "company": company}
	return get_warehouse_details(args)


def _report_is_stock(report_name):
	from frappe.desk.query_report import get_reference_report

	return bool(
		report_name
		and get_reference_report(frappe.get_cached_doc("Report", report_name)).name in STOCK_REPORTS
	)


def has_prepared_report_permission(doc, user=None, ptype=None):
	user = user or frappe.session.user
	company = _company_scope(user)
	if company is None or not _report_is_stock(doc.report_name):
		return True
	filters = frappe.parse_json(doc.filters) or {}
	return bool(
		company and doc.owner == user and isinstance(filters, dict) and filters.get("company") == company
	)


def _scope_report_filters(report_name, filters):
	from frappe.desk.query_report import get_report_doc

	company = _company_scope(frappe.session.user)
	if company is None or get_report_doc(report_name).name not in STOCK_REPORTS:
		return None
	filters = frappe.parse_json(filters) or {}
	if not company or not isinstance(filters, dict) or filters.get("company") not in (None, "", company):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	warehouses = filters.get("warehouse") or []
	if not isinstance(warehouses, (str, list, tuple)):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	for warehouse in [warehouses] if isinstance(warehouses, str) else warehouses:
		_require_scope(company, "Warehouse", warehouse)
	if name := filters.get("prepared_report_name"):
		if not isinstance(name, str):
			frappe.throw(_("Not permitted"), frappe.PermissionError)
		prepared = frappe.get_doc("Prepared Report", name)
		if prepared.report_name != report_name or not has_prepared_report_permission(prepared):
			frappe.throw(_("Not permitted"), frappe.PermissionError)
		prepared.check_permission("read")
	return {**filters, "company": company}


@frappe.whitelist()
@frappe.read_only()
def run_stock_report(
	report_name: str,
	filters: str | dict | list | None = None,
	user: str | None = None,
	ignore_prepared_report: bool | int | str = False,
	custom_columns: list | str | None = None,
	is_tree: bool | int | str = False,
	parent_field: str | None = None,
	are_default_filters: bool | int | str = True,
	js_filters: str | dict | list | None = None,
):
	from frappe.desk.query_report import run

	scoped = _scope_report_filters(report_name, filters)
	if scoped is not None:
		filters, user, are_default_filters = scoped, frappe.session.user, False
	return run(
		report_name,
		filters,
		user,
		ignore_prepared_report,
		custom_columns,
		is_tree,
		parent_field,
		are_default_filters,
		js_filters,
	)


@frappe.whitelist()
def prepare_stock_report(report_name: str, filters: str | dict | list | None = None):
	from frappe.core.doctype.prepared_report.prepared_report import make_prepared_report

	scoped = _scope_report_filters(report_name, filters)
	return make_prepared_report(report_name, filters if scoped is None else scoped)


@frappe.whitelist()
def export_stock_report():
	from frappe.desk.query_report import export_query

	form = frappe.local.form_dict
	scoped = _scope_report_filters(form.get("report_name"), form.get("filters"))
	if scoped is not None:
		form["filters"] = scoped
	return export_query()
