"""Apply inventory location edits through native transfers and Item Defaults."""

from __future__ import annotations

import math
from collections.abc import Iterable

from . import inventory_detail_service as inventory
from .inventory_detail_service import _
from .inventory_quick_lookup import COMPANY, WarehouseScope, warehouse_scope
from .mexico_factory import SUFFIX

frappe = inventory.frappe


def _http(method: str):
	return frappe.whitelist(methods=[method]) if frappe is not None else lambda function: function


@_http("POST")
def save_inventory_location(
	category: str,
	company: str,
	item_code: str,
	target_warehouse: str,
	expected_qty: float | str,
	source_warehouse: str = "",
) -> dict:
	"""Move one displayed balance, or set a preferred location when it is zero."""
	inventory._require_categorized_inventory_read_permission()
	inventory._require_stock_entry_create_permission()
	if company not in SUFFIX or category not in ("semi_finished", "finished_goods", "mold"):
		frappe.throw(_("没有该库位的操作权限。"), frappe.PermissionError)
	inventory._require_company_permission(company)
	try:
		quantity = float(expected_qty) if not isinstance(expected_qty, bool) else math.nan
	except (ValueError, TypeError):
		quantity = math.nan
	if not math.isfinite(quantity) or quantity < 0:
		frappe.throw(_("库存余额已变化，请刷新后重试。"))
	scope = warehouse_scope(category, company=company)
	permitted = stock_entry_warehouses(scope.names)
	if (
		target_warehouse not in scope.storage_locations
		or target_warehouse not in permitted
		or (source_warehouse and source_warehouse not in permitted)
	):
		frappe.throw(_("没有该库位的操作权限。"), frappe.PermissionError)
	item = inventory._validate_item(item_code)
	from .mexico_factory import stock_catalog

	catalog = stock_catalog()
	if not catalog and quantity == 0:
		frappe.throw(_("暂时无法读取 MES 用料，请稍后重试。"))
	assignment = (
		catalog.assign(item.name, item.item_group, item.get("custom_mes_bom_product"), item.item_name)
		if catalog
		else None
	)
	owner, stage = (assignment.company, assignment.category) if assignment else ("", "")
	if (stage and stage != category) or (
		not stage and inventory._category_group_bounds(category, item.item_group) is None
	):
		frappe.throw(_("物料不属于当前库存分类。"))

	result = {"warehouse": target_warehouse, **scope.locations[target_warehouse]}
	if quantity == 0:
		if owner and owner != company:
			frappe.throw(_("没有该库位的操作权限。"), frappe.PermissionError)
		_set_default_location(item.name, scope, source_warehouse, target_warehouse, company)
	else:
		result["stock_entry"] = _transfer_balance(
			item.name, source_warehouse, target_warehouse, quantity, company
		)
	return result


@_http("GET")
def get_receipt_default_location(company: str, item_code: str) -> str:
	from custom_filters.warehouse_query import stock_entry_warehouse_rows
	from erpnext.stock.doctype.item.item import get_item_defaults

	if company not in SUFFIX:
		return ""
	inventory._require_stock_entry_create_permission()
	inventory._require_company_permission(company)
	inventory._validate_item(item_code)
	preferred = get_item_defaults(item_code, company).get("default_warehouse")
	return preferred if preferred and stock_entry_warehouse_rows(company, [preferred]) else ""


def stock_entry_warehouses(warehouses: Iterable[str]) -> set[str]:
	"""Apply the same Stock Entry warehouse restrictions as the native document."""
	permitted = set(warehouses)
	if frappe.session.user != "Administrator":
		permissions = frappe.permissions.get_user_permissions(frappe.session.user).get("Warehouse", [])
		allowed = frappe.permissions.get_allowed_docs_for_doctype(permissions, "Stock Entry")
		if allowed:
			permitted.intersection_update(allowed)
	return permitted


def set_location_edit_permissions(rows: list[dict], scope: WarehouseScope) -> None:
	if not rows or not frappe.has_permission("Stock Entry", "create"):
		return
	permitted = stock_entry_warehouses(scope.names)
	if not permitted.intersection(scope.storage_locations):
		return
	can_transfer = frappe.has_permission("Stock Entry", "submit")
	can_set_default = frappe.has_permission("Item", "write")
	for row in rows:
		warehouse = row["warehouse"]
		quantity = row["actual_qty"]
		any_warehouse = not warehouse or warehouse in permitted
		row["can_edit_location"] = any_warehouse and (
			can_set_default if quantity == 0 else bool(warehouse) and quantity > 0 and can_transfer
		)


def _set_default_location(
	item_code: str, scope: WarehouseScope, source: str, target: str, company: str = COMPANY
) -> None:
	item = frappe.get_doc("Item", item_code, for_update=True)
	item.check_permission("write")
	defaults = next((row for row in item.item_defaults if row.company == company), None)
	current = defaults.default_warehouse if defaults else ""
	if current and (
		not stock_entry_warehouses((current,))
		or not frappe.get_cached_doc("Warehouse", current).has_permission("read")
	):
		frappe.throw(_("没有该库位的操作权限。"), frappe.PermissionError)
	visible_default = current if current in scope.storage_locations else ""
	if source != visible_default or frappe.db.get_value(
		"Bin",
		{
			"item_code": item_code,
			"warehouse": source or ["in", scope.names],
			"actual_qty": ["!=", 0],
		},
		"name",
		for_update=True,
	):
		frappe.throw(_("库存余额或库位已变化，请刷新后重试。"))
	if current == target:
		return
	if defaults:
		defaults.default_warehouse = target
	else:
		item.append("item_defaults", {"company": company, "default_warehouse": target})
	item.save()


def _transfer_balance(
	item_code: str, source: str, target: str, quantity: float, company: str = COMPANY
) -> str:
	from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
	from erpnext.stock.stock_ledger import get_previous_sle
	from frappe.utils import now_datetime

	from .purchase_repost_boundary import document_boundary

	if not frappe.has_permission("Stock Entry", "submit"):
		frappe.throw(_("没有提交物料移动单的权限。"), frappe.PermissionError)
	if not source or source == target:
		frappe.throw(_("请选择不同的目标库位。"))
	posting = now_datetime()
	entry = make_stock_entry(
		item_code=item_code,
		qty=quantity,
		company=company,
		from_warehouse=source,
		to_warehouse=target,
		purpose="Material Transfer",
		posting_date=posting.date(),
		posting_time=posting.time(),
		do_not_save=True,
	)
	entry.remarks = _("库存明细调整库位")
	# Take the submit boundary before checking the amount or saving the draft.
	posting_entry = frappe.get_doc({**entry.as_dict(), "docstatus": 1})
	with document_boundary(posting_entry, creating=True):
		balance = frappe.db.get_value(
			"Bin",
			{"item_code": item_code, "warehouse": source},
			["actual_qty", "valuation_rate"],
			as_dict=True,
			for_update=True,
		)
		if not balance or not math.isclose(float(balance.actual_qty), quantity, abs_tol=1e-9, rel_tol=0):
			frappe.throw(_("库存余额已变化，请刷新后重试。"))
		latest = get_previous_sle(
			frappe._dict(
				item_code=item_code,
				warehouse=source,
				posting_date=entry.posting_date,
				posting_time=entry.posting_time,
			),
			for_update=True,
		)
		if not latest or not math.isclose(
			float(latest.qty_after_transaction), quantity, abs_tol=1e-9, rel_tol=0
		):
			frappe.throw(_("来源库位的库存余额与库存流水不一致。"))
		entry.items[0].allow_zero_valuation_rate = int(balance.valuation_rate == latest.valuation_rate == 0)
		entry.insert()
		entry.submit()
	return entry.name
