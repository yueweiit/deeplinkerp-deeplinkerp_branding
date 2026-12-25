"""Apply the December cutover's provisional split only to source balances in the reviewed manifest."""

from collections import defaultdict
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

import frappe

from . import mexico_stock_migration as stock
from .mexico_factory import BRANCHES, MOLDES, SUFFIX, YUEWEI, branch_for

MEASURED_UNITS = {"g", "kg", "千克", "m²", "米：metro", "码：yarda"}
COMMON_GROUPS = {"FL Suministros Auxiliares辅料", "YL Materia prima原料"}


def split_shared(original):
	locations = stock.warehouse_index()
	codes = sorted({r["item_code"] for r in original if not r["target_company"]})
	if not codes:
		return []
	items = {
		r.name: r
		for r in frappe.get_all(
			"Item",
			filters={"name": ["in", codes]},
			fields=[
				"name",
				"item_name",
				"item_group",
				"is_customer_provided_item",
				"has_batch_no",
				"has_serial_no",
				"disabled",
			],
			limit_page_length=0,
		)
	}
	links = stock.open_warehouse_links(codes)
	warehouses = {
		r.name: r
		for r in frappe.get_all(
			"Warehouse",
			filters={"company": YUEWEI},
			fields=["name", "parent_warehouse", "warehouse_name"],
			limit_page_length=0,
		)
	}
	from .inventory_detail_service import CATEGORY_DEFINITIONS

	groups = {
		g.name: (g.lft, g.rgt)
		for g in frappe.get_all("Item Group", fields=["name", "lft", "rgt"], limit_page_length=0)
	}
	bounds = {
		category: groups.get(CATEGORY_DEFINITIONS[category]["root_item_group"])
		for category in ("mold", "finished_goods", "semi_finished")
	}
	native_step = Decimal(1).scaleb(-int(frappe.db.get_default("float_precision") or 2))
	result = []
	cumulative = defaultdict(Decimal)
	for row in sorted(original, key=lambda r: (r["item_code"], r["stock_uom"], r["source_warehouse"])):
		if row["source_company"] != YUEWEI or row["target_company"] or row["action"] != "保留原账":
			continue
		item = items[row["item_code"]]
		source = warehouses[row["source_warehouse"]]
		if (
			item.has_serial_no
			or item.has_batch_no
			or item.disabled
			or item.is_customer_provided_item
			or item.item_group.startswith("KG ")
		):
			continue
		if (
			item.item_group not in COMMON_GROUPS
			and source.warehouse_name != "OEM 仓库"
			and row["evidence"] != "共用物料，需实盘分量"
		):
			continue
		if any(
			term in item.item_name.casefold()
			for term in ("耳机保护套", "手机膜", "protector de pantalla", "funda de audífonos")
		):
			continue
		qty, value = stock.amount(row["quantity"]), stock.amount(row["stock_value"])
		if qty <= 0 or value < 0:
			continue
		fractional_material = (
			item.item_group == "YL Materia prima原料"
			and qty != qty.to_integral_value()
			and not frappe.get_cached_value("UOM", row["stock_uom"], "must_be_whole_number")
		)
		unit = (
			Decimal("0.000001") if row["stock_uom"] in MEASURED_UNITS or fractional_material else Decimal(1)
		)
		if qty != qty.quantize(unit, rounding=ROUND_DOWN):
			continue
		sku = (row["item_code"], row["stock_uom"])
		before = (cumulative[sku] / 2).quantize(unit, rounding=ROUND_DOWN)
		cumulative[sku] += qty
		first = (cumulative[sku] / 2).quantize(unit, rounding=ROUND_DOWN) - before
		first_value = (value * first / qty).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
		current = branch_for(source.parent_warehouse, YUEWEI)
		key = "iml" if current == "iml" or source.warehouse_name == "IML 仓库" else "material"
		if source.warehouse_name == "OEM 仓库" and (group := groups.get(item.item_group)):
			key = next(
				(
					category
					for category, root in bounds.items()
					if root and root[0] <= group[0] <= group[1] <= root[1]
				),
				key,
			)
		if item.item_group == "MJ Molde模具/模架" and item.name.startswith("M") and "模具" in item.item_name:
			key = "mold"
		slot = row["source_location"] if current == key else ""
		remaining_q, remaining_v = qty, value
		for owner, share, share_value in (
			(MOLDES, first, first_value),
			(YUEWEI, qty - first, value - first_value),
		):
			if not share:
				continue
			target = (
				(locations.get((owner, key, slot)) or (slot + " " + BRANCHES[key] + SUFFIX[owner]))
				if slot
				else stock.holding_warehouse(owner, key)
			)
			status = "原仓保留" if target == source.name else "按半数迁移"
			reason = "同 SKU 跨库位按整件分摊" if qty - first != first and unit == 1 else ""
			if links.get((source.name, item.name)) and status != "原仓保留":
				status = "联动未结业务"
				reason = ", ".join(sorted(links[source.name, item.name]))
			if any(n.quantize(native_step) != n for n in (qty, first, qty - first)):
				status, reason = "精度限制，保留原账", "原库存或各半数量超过 ERP 过账精度"
			result.append(
				dict(
					row,
					target_company=owner,
					target_branch=BRANCHES[key],
					target_location=slot,
					target_warehouse=target,
					quantity=str(share),
					stock_value=str(share_value),
					source_quantity_before=str(remaining_q),
					source_value_before=str(remaining_v),
					evidence="2026-12-07 确认共用料及 OEM 自有库存暂按各半；" + item.item_name,
					action=status,
					reason=reason,
				)
			)
			if target != source.name:
				remaining_q -= share
				remaining_v -= share_value
	return result


def execute_shared(rows):
	"""Use the frozen original manifest. Complete the MOLDES half before moving the source remainder."""
	from .purchase_repost_boundary import initialize

	initialize()
	grouped = defaultdict(list)
	for row in rows:
		if row["action"] == "按半数迁移":
			grouped[row["target_company"]].append(row)
	for owner in (MOLDES, YUEWEI):
		if owner == YUEWEI and grouped[MOLDES] and grouped[YUEWEI]:
			# ERP reconciliations on the same SKU within the same posting second can select the prior Bin value.
			import time

			time.sleep(1.05)
		lines = sorted(grouped[owner], key=lambda r: (r["source_warehouse"], r["item_code"]))
		for n in range(0, len(lines), 20):
			batch = lines[n : n + 20]
			try:
				names = stock.post_batch(batch)
				frappe.db.commit()
				print(f"{len(batch)} {names[0]} {names[1]}", flush=True)
			except Exception:
				frappe.db.rollback()
				raise
