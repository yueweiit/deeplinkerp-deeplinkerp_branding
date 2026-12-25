"""库存库位快照分组、筛选、数量格式和 Excel 导出测试。"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from deeplinkerp_branding.services import inventory_detail_service as service
from deeplinkerp_branding.services.inventory_detail_service import (
	CATEGORY_DEFINITIONS,
	build_categorized_inventory_payload,
	build_categorized_inventory_xlsx,
	build_inventory_location_payload,
	build_inventory_location_xlsx,
	format_quantity,
	get_category_definition,
)

ROWS = [
	{
		"snapshot_key": "YWFM-2026-09-29",
		"snapshot_date": "2026-09-29",
		"company": "YUEWEI MX",
		"item_code": "FL002917",
		"item_name": "PET片材 / PET SHEET",
		"warehouse": "IML 仓库 - YWFM",
		"original_location": "AI-11-A02",
		"location_qty": 1865,
		"stock_uom": "张：hoja",
		"item_group": "FL Suministros Auxiliares辅料",
		"dpci": "",
		"external_code": "EXT-2917",
		"original_identifier_alias": "PET 2917",
	},
	{
		"snapshot_key": "YWFM-2026-09-29",
		"snapshot_date": "2026-09-29",
		"company": "YUEWEI MX",
		"item_code": "FL002917",
		"item_name": "PET片材 / PET SHEET",
		"warehouse": "IML 仓库 - YWFM",
		"original_location": "AI-12-T02",
		"location_qty": 695,
		"stock_uom": "张：hoja",
		"item_group": "FL Suministros Auxiliares辅料",
		"dpci": "",
		"external_code": "EXT-2917",
		"original_identifier_alias": "PET 2917",
	},
	{
		"snapshot_key": "YWFM-2026-09-29",
		"snapshot_date": "2026-09-29",
		"company": "YUEWEI MX",
		"item_code": "FL007979",
		"item_name": "色母粒 / MASTERBATCH AZUL",
		"warehouse": "综合仓库 - YWFM",
		"original_location": "AI-4-C01",
		"location_qty": 19.6,
		"stock_uom": "kg",
		"item_group": "FL Suministros Auxiliares辅料",
		"dpci": "",
		"external_code": "FL000164",
		"original_identifier_alias": "FL000164",
	},
]


def test_count_catalog_uses_permitted_stock_or_placement_not_requests(monkeypatch):
	from deeplinkerp_branding.services.mexico_factory import FactoryCatalog

	black, white, spray = "NHA1010122902", "NHA1020122904", "NHA3020122902"
	final, unknown, restricted = "NHA4030122902", "NFA4030062902", "NHA1010111102"
	parts, swapped = "NHA00001", "NHA1020122902"
	catalog = FactoryCatalog(
		[
			dict(
				name_es="SUPER CAPITAN",
				code="NHA4030",
				stages=["NHA1010", "NHA1020", "NHA3020", parts],
				molds=[],
			)
		],
		[],
	)
	live = [black]

	def permitted(dt, filters, **kwargs):
		if dt == "Bin":
			assert filters["actual_qty"] == ["!=", 0]
			return live
		if dt == "Stock Ledger Entry":
			assert filters["is_cancelled"] == 0 and filters["warehouse"] == ["in", ("A",)]
			return [black, restricted, final, spray, swapped, parts]
		if isinstance(filters, list):
			return [white]
		return [
			{"name": name, "custom_specifications": "Blanco" if name == white else "Negro\t"}
			for name in filters["name"][1]
			if name != restricted
		]

	monkeypatch.setattr(
		service, "frappe", SimpleNamespace(get_list=permitted, has_permission=lambda *_: True)
	)
	monkeypatch.setattr(service, "_inventory_color_field", lambda _: "custom_specifications")

	def view(stage="", **filters):
		return set(
			service._moldes_items(
				"semi_finished", ("A",), (white,), dict(stock_stage=stage, **filters), True, catalog
			)
		)

	assert view() == {black, white}
	assert view(product_code="NHA4030") == {white}
	assert view("paint") == {spray}
	assert view("components") == {parts}
	assert view("review") == {swapped}
	live.append(final)
	assert view("review") == {swapped, final}
	assert service._moldes_items("semi_finished", (), (), {}, True, catalog) == ()
	with pytest.raises(ValueError):
		view("finished_goods")
	live[:] = [unknown, final, restricted]
	assert service._moldes_items("finished_goods", ("A",), (final, unknown), {}, False, catalog) == (final,)
	assert service._moldes_items(
		"finished_goods", ("A",), (final,), {"stock_stage": "review"}, False, catalog
	) == (unknown,)


def test_moldes_verified_outputs_keep_live_codes_and_recheck_scope(monkeypatch):
	from deeplinkerp_branding.services.mexico_factory import FactoryCatalog

	catalog = FactoryCatalog(
		[dict(name_es="FANTASY", code="NFA4020", stages=["NFA1010", "NFA1020", "NFA3020"], molds=[])], []
	)
	legacy, final = "NFA4030062902", "NFA4020062902"
	empty, part = "NFA1010120532", "NFA1010120502"
	live = [legacy, final]

	def permitted(dt, filters, **kw):
		if dt == "Bin":
			return live
		if dt == "Stock Ledger Entry":
			return [empty]
		if isinstance(filters, list):
			return []
		if "custom_item_classification" in filters:
			return [
				{"name": k, "custom_item_classification": v}
				for k, v in (
					(legacy, "MOLD:FG:" + final),
					(empty, "MOLD:WIP:" + part),
					("NFA4030062907", "MOLD:FG:" + final),
				)
			]
		return [{"name": k, "custom_specifications": "Negro"} for k in filters["name"][1]]

	monkeypatch.setattr(
		service, "frappe", SimpleNamespace(get_list=permitted, has_permission=lambda *_: True)
	)
	monkeypatch.setattr(service, "_inventory_color_field", lambda _: "custom_specifications")
	monkeypatch.setattr(service, "_readable_inventory_item_field", lambda _: True)

	def view(kind, allowed, stage=""):
		links, stages = service._moldes_classifications(kind, allowed, catalog, {}, ())
		return set(
			service._moldes_items(
				kind, ("W",), allowed, {"stock_stage": stage}, kind == "semi_finished", catalog, links, stages
			)
		)

	assert view("finished_goods", (final,)) == {legacy, final}
	assert view("finished_goods", (final,), "review") == set()
	assert view("finished_goods", (part,), "review") == {legacy}
	live.clear()
	assert view("semi_finished", (part,)) == {part}
	assert view("semi_finished", (part,), "review") == set()
	assert view("semi_finished", (), "review") == {empty}
	live.append(empty)
	assert view("semi_finished", (part,), "review") == {empty}


def test_moldes_historical_stage_without_sku_preserves_original_and_warehouse_scope(monkeypatch):
	from deeplinkerp_branding.services.mexico_factory import FactoryCatalog

	catalog = FactoryCatalog(
		[
			dict(name_es="FANTASY", code="NFA4020", stages=["NFA1010"], molds=[]),
			dict(name_es="SUPER CAPITAN", code="NHA4030", stages=["NHA1020"], molds=[]),
		],
		[],
	)
	old, other, part, printed = "NFA4030085313", "NFA4030085307", "NHA1020106502", "NHA2020061804"
	records = [
		(old, "MOLD:FG", "NFA4020 Ensamble"),
		(other, "MOLD:FG", "NFB4020 Ensamble"),
		(part, "MOLD:WIP", "NHA1020 PC"),
		(printed, "MOLD:WIP", "NHA2020 Pintura"),
	]

	def permitted(dt, filters, **kwargs):
		if dt == "Bin":
			return [old, other] if filters["warehouse"][1] == ("F",) else []
		if dt == "Stock Ledger Entry":
			return [part, printed]
		if isinstance(filters, list):
			return []
		if "custom_item_classification" in filters:
			return [dict(name=k, custom_item_classification=tag, item_group=g) for k, tag, g in records]
		return [{"name": k} for k in filters["name"][1]]

	monkeypatch.setattr(
		service, "frappe", SimpleNamespace(get_list=permitted, has_permission=lambda *_: True)
	)
	monkeypatch.setattr(service, "_inventory_color_field", lambda _: "custom_specifications")
	monkeypatch.setattr(service, "_readable_inventory_item_field", lambda _: True)

	def view(wh, **filters):
		kind = "semi_finished" if wh == "S" else "finished_goods"
		links, stages = service._moldes_classifications(kind, (), catalog, filters, ())
		assert not links
		return service._moldes_items(kind, (wh,), (), filters, wh == "S", catalog, links, stages)

	assert view("F", product_code="NFA4020") == (old,)
	assert not view("F", product_code="NFB4020")
	assert not view("F", item_group="Other")
	assert not view("X")
	assert view("F", stock_stage="review") == (other,)
	assert view("S") == (part,)
	assert view("S", stock_stage="paint", product_code="NHA4030") == (printed,)
	assert not view("S", stock_stage="review")


def test_moldes_uses_mes_stage_before_color_and_group():
	from deeplinkerp_branding.services.mexico_factory import FactoryCatalog

	catalog = FactoryCatalog(
		[dict(name_es="BLINDAJE", code="NBD4030", stages=["NBD1010", "NBD1020"], molds=[])], []
	)
	assert service._moldes_stage(catalog, "NBD1010000102", " NEGRO ") == "semi_finished"
	assert service._moldes_stage(catalog, "NBD1020000102", "Negro") == "components"
	assert service._moldes_stage(catalog, "NBD1010000102", "Blanco") == "review"
	assert service._moldes_stage(catalog, "NFA1010000102", "Negro") == "review"
	with pytest.raises(ValueError, match="MES"):
		service._moldes_items("semi_finished", ("A",), (), {}, True, None)


def test_empty_count_has_a_warehouse_label_but_no_pickable_shelf():
	context = dict(
		company="YW MOLDES",
		count_warehouse="Semis",
		warehouse_is_group=True,
		warehouses=("Shelf",),
		quick_scope=SimpleNamespace(locations={"Shelf": {"warehouse_location": "P04"}}),
	)
	row = dict(item_code="PC", warehouse="", actual_qty=0)
	filters = service._category_payload_filters({"warehouse": "Semis"}, context)
	assert service._matches_category_filters(row, filters)
	assert not service._matches_category_filters(row, {**filters, "only_with_stock": 1})
	service._apply_quick_scope({"groups": [row]}, context)
	assert (row["display_warehouse"], row["warehouse_location"], row["warehouse"]) == ("Semis", "", "")


@pytest.mark.parametrize(
	("category", "field"), [("material", "custom_specifications"), ("mold", "item_name")]
)
def test_exact_inventory_filters_are_in_shared_candidate_query(monkeypatch, category, field):
	monkeypatch.setattr(service, "_readable_inventory_item_field", lambda fieldname: fieldname == "item_name")
	scope = SimpleNamespace(
		pending=(),
		storage_locations=("W1",),
		locations={"W1": {"warehouse_location": "AI-12-A01"}, "W2": {"warehouse_location": ""}},
	)
	context = {
		"company": "YUEWEI MX",
		"category": category,
		"warehouses": ("W1", "W2"),
		"items": ("A", "B"),
		"group_lft": 1,
		"group_rgt": 4,
		"snapshot_key": "",
		"quick_scope": scope,
		"color_field": "custom_specifications",
	}
	_, where, params = service._category_candidate_query(
		context,
		{"model": "HR X6D 5G", "product_name": "Rainbow 2.0", "warehouse_location": "ai-12"},
	)
	assert f"BINARY TRIM(item.{field}) = BINARY %(model)s" in where
	assert ("BINARY %(product_name)s" in where) == (category == "material")
	assert params["model"] == "HR X6D 5G"
	assert params["location_warehouses"] == ("W1",)
	assert "candidate.warehouse IN %(location_warehouses)s" in where


def test_model_choice_search_uses_inventory_scope_and_only_returns_distinct_labels(monkeypatch):
	def sql(query, params, as_dict):
		assert as_dict and "DISTINCT BINARY TRIM(item.item_name)" in query and "LIMIT 50" in query
		assert params["items"] == ("A",) and params["warehouses"] == ("W",)
		assert params["option_term"] == "X6"
		assert not params["model"]
		return [{"option_value": b"HR X6D 5G"}]

	def context(category, filters):
		assert category == "finished_goods"
		assert filters == {"company": "C1", "warehouse": "W", "product_code": "NBA4030"}
		return {
			"company": "C1",
			"category": category,
			"items": ("A",),
			"warehouses": ("W",),
			"snapshot_key": "",
			"group_lft": 1,
			"group_rgt": 4,
		}

	company_checks = []
	monkeypatch.setattr(service, "frappe", SimpleNamespace(db=SimpleNamespace(sql=sql)))
	monkeypatch.setattr(
		service, "_require_categorized_inventory_read_permission", lambda: company_checks.append("read")
	)
	monkeypatch.setattr(service, "_require_company_permission", company_checks.append)
	monkeypatch.setattr(service, "_resolve_company", lambda company: company)
	monkeypatch.setattr(service, "_category_query_context", context)
	monkeypatch.setattr(service, "_readable_inventory_item_field", lambda fieldname: fieldname == "item_name")
	result = service.search_inventory_filter_options(
		"finished_goods",
		"model",
		"X6",
		filters={"company": "C1", "warehouse": "W", "product_code": "NBA4030", "model": "stale"},
	)
	assert company_checks == ["read", "C1"]
	assert result == [{"value": "HR X6D 5G", "label": "HR X6D 5G"}]


@pytest.mark.parametrize(("category", "field"), [("material", "product_name"), ("mold", "model")])
def test_hidden_item_name_is_not_a_filter_choice(monkeypatch, category, field):
	def forbidden(*args, **kwargs):
		pytest.fail("Search must not read names without field permission")

	monkeypatch.setattr(service, "frappe", SimpleNamespace(db=SimpleNamespace(sql=forbidden)))
	monkeypatch.setattr(service, "_require_categorized_inventory_read_permission", lambda: None)
	monkeypatch.setattr(service, "_require_company_permission", lambda company: None)
	monkeypatch.setattr(service, "_resolve_company", lambda company: company)
	monkeypatch.setattr(service, "_readable_inventory_item_field", lambda fieldname: False)
	monkeypatch.setattr(
		service,
		"_category_query_context",
		lambda *args: {
			"category": category,
			"items": ("A",),
			"warehouses": ("W",),
		},
	)
	assert service.search_inventory_filter_options(category, field, filters={"company": "C1"}) == []


def test_payload_groups_locations_and_keeps_complete_warehouse_total_when_location_filtered() -> None:
	payload = build_inventory_location_payload(
		ROWS,
		{
			"company": "YUEWEI MX",
			"original_location": "AI-11-A02",
		},
	)

	assert payload["snapshot_key"] == "YWFM-2026-09-29"
	assert len(payload["groups"]) == 1
	group = payload["groups"][0]
	assert group["item_code"] == "FL002917"
	assert group["total_qty"] == 2560
	assert group["locations"] == [{"original_location": "AI-11-A02", "location_qty": 1865}]


def test_payload_filters_keyword_warehouse_and_item_group_before_grouping() -> None:
	payload = build_inventory_location_payload(
		ROWS,
		{
			"keyword": "masterbatch",
			"warehouse": "综合仓库 - YWFM",
			"item_group": "FL Suministros Auxiliares辅料",
		},
	)

	assert [row["item_code"] for row in payload["groups"]] == ["FL007979"]
	assert payload["groups"][0]["total_qty"] == 19.6


def test_quantity_format_uses_integer_count_units_and_two_decimal_continuous_units() -> None:
	assert format_quantity(2560, "张：hoja") == "2,560"
	assert format_quantity(1.5, "个：pieza") == "1.50"
	assert format_quantity(19.6, "kg") == "19.60"
	assert format_quantity(19, "kg") == "19.00"


def test_company_document_permission_is_checked_before_raw_snapshot_queries(monkeypatch) -> None:
	checked: list[str] = []

	class FakeCompany:
		@staticmethod
		def check_permission(permission_type: str) -> None:
			checked.append(permission_type)

	class FakeFrappe:
		@staticmethod
		def get_doc(doctype: str, name: str):
			assert (doctype, name) == (
				"Company",
				"YUEWEI MX",
			)
			return FakeCompany()

	monkeypatch.setattr(service, "frappe", FakeFrappe())
	service._require_company_permission("YUEWEI MX")

	assert checked == ["read"]


def test_snapshot_sql_is_limited_to_permission_filtered_items_and_warehouses(monkeypatch) -> None:
	queries: list[tuple[str, dict]] = []

	class FakeDB:
		@staticmethod
		def sql(query: str, values: dict, as_dict: bool):
			assert as_dict is True
			queries.append((query, values))
			return []

	class FakeFrappe:
		db = FakeDB()
		get_meta = staticmethod(lambda _doctype: SimpleNamespace(has_field=lambda _field: False))

	monkeypatch.setattr(service, "frappe", FakeFrappe())
	monkeypatch.setattr(service, "_accessible_items", lambda: ("ITEM-ALLOWED",))
	monkeypatch.setattr(
		service,
		"_accessible_warehouses",
		lambda company, *, include_disabled: ("WAREHOUSE-ALLOWED",)
		if company == "ACME" and include_disabled
		else (),
	)
	service._load_snapshot_rows({"company": "ACME", "snapshot_key": "SNAPSHOT-1"})

	query, values = queries[0]
	assert "snapshot.item_code IN %(items)s" in query
	assert "snapshot.warehouse IN %(warehouses)s" in query
	assert values["items"] == ("ITEM-ALLOWED",)
	assert values["warehouses"] == ("WAREHOUSE-ALLOWED",)


def test_category_sql_is_limited_to_permission_filtered_items(monkeypatch) -> None:
	queries: list[tuple[str, dict]] = []

	class FakeDB:
		@staticmethod
		def sql(query: str, values: dict, as_dict: bool):
			assert as_dict is True
			queries.append((query, values))
			return []

	class FakeFrappe:
		db = FakeDB()

	monkeypatch.setattr(service, "frappe", FakeFrappe())
	context = {
		"company": "ACME",
		"warehouses": ("WAREHOUSE-ALLOWED",),
		"items": ("ITEM-ALLOWED",),
		"group_lft": 1,
		"group_rgt": 2,
	}
	service._load_category_stock_rows(context)

	query, values = queries[0]
	assert "item.name IN %(items)s" in query
	assert values["items"] == ("ITEM-ALLOWED",)


def test_xlsx_export_merges_group_fields_but_keeps_location_rows_separate() -> None:
	payload = build_inventory_location_payload(ROWS, {})
	workbook = load_workbook(BytesIO(build_inventory_location_xlsx(payload)))
	sheet = workbook.active

	assert sheet.title == "物料库存明细"
	assert [sheet.cell(1, column).value for column in range(1, 13)] == [
		"正式物料编码",
		"物料名称（双语）",
		"仓库",
		"原始库位",
		"库位数量",
		"总库存",
		"BOM 用料状态",
		"库存单位",
		"物料组",
		"DPCI",
		"外部编码",
		"原始标识/别名",
	]
	# FL002917 has two locations; shared fields are true merged cells.
	merged = {str(cell_range) for cell_range in sheet.merged_cells.ranges}
	for column in ("A", "B", "C", "F", "G", "H", "I", "J", "K", "L"):
		assert f"{column}2:{column}3" in merged
	assert sheet["G2"].value == "未用于 BOM"
	assert sheet["D2"].value == "AI-11-A02"
	assert sheet["D3"].value == "AI-12-T02"
	assert sheet["E2"].value == 1865
	assert sheet["E3"].value == 695
	assert sheet["F2"].value == 2560
	assert sheet["E2"].number_format == "#,##0"
	assert sheet["E4"].number_format == "#,##0.00"


def test_material_bom_usage_filter_runs_before_pagination_and_export() -> None:
	rows = [*ROWS, {**ROWS[0], "warehouse": "SECOND W", "original_location": "L-X"}]
	statuses = {"FL002917": "used", "FL007979": "unused"}
	payload = build_inventory_location_payload(
		rows,
		{"bom_usage_status": "used"},
		bom_usage_statuses=statuses,
		start=1,
		page_length=1,
	)
	assert payload["total_count"] == 2
	assert payload["has_previous"] is True
	assert payload["has_next"] is False
	assert payload["groups"][0]["item_code"] == "FL002917"
	assert payload["groups"][0]["bom_usage_status"] == "used"

	full = build_inventory_location_payload(
		ROWS,
		{"bom_usage_status": "used"},
		bom_usage_statuses=statuses,
		page_length=None,
	)
	sheet = load_workbook(BytesIO(build_inventory_location_xlsx(full))).active
	assert sheet["G1"].value == "BOM 用料状态"
	assert sheet["G2"].value == "已用于 BOM"
	assert "G2:G3" in {str(merged) for merged in sheet.merged_cells.ranges}

	unused = build_inventory_location_payload(
		ROWS,
		{"bom_usage_status": "unused"},
		bom_usage_statuses=statuses,
	)
	assert unused["total_count"] == 1
	assert unused["groups"][0]["bom_usage_status"] == "unused"
	legacy_other = build_inventory_location_payload(
		ROWS,
		{"bom_usage_status": "other_company"},
		bom_usage_statuses=statuses,
	)
	assert legacy_other["total_count"] == full["total_count"]
	assert (
		build_inventory_location_payload(
			ROWS,
			{"bom_usage_status": "unknown"},
			bom_usage_statuses=statuses,
		)["total_count"]
		== 0
	)
	with pytest.raises(ValueError, match="不支持的 BOM 用料状态"):
		build_inventory_location_payload(ROWS, {"bom_usage_status": "bogus"})
	assert service._material_bom_candidate_codes(ROWS, {"keyword": "no-match"}) == set()
	assert service._material_bom_candidate_codes(
		ROWS, {"original_location": "AI-11", "bom_usage_status": "used"}
	) == {"FL002917"}


CATEGORY_STOCK_ROWS = [
	{
		"item_code": "NSEMI-001",
		"item_name": "注塑半成品",
		"warehouse": "半成品仓 - YWFM",
		"actual_qty": 12,
		"stock_uom": "个：pieza",
		"item_group": "注塑半成品",
		"dpci": "D-001",
		"external_code": "EXT-S1",
		"original_identifier_alias": "SEMI-1",
	},
	{
		"item_code": "NSEMI-001",
		"item_name": "注塑半成品",
		"warehouse": "待检仓 - YWFM",
		"actual_qty": -2,
		"stock_uom": "个：pieza",
		"item_group": "注塑半成品",
		"dpci": "D-001",
		"external_code": "EXT-S1",
		"original_identifier_alias": "SEMI-1",
	},
	{
		"item_code": "NSEMI-002",
		"item_name": "喷油半成品",
		"warehouse": "",
		"actual_qty": 0,
		"stock_uom": "个：pieza",
		"item_group": "喷油半成品",
		"dpci": "",
		"external_code": "",
		"original_identifier_alias": "",
	},
]

CATEGORY_SNAPSHOT_ROWS = [
	{
		**CATEGORY_STOCK_ROWS[0],
		"snapshot_key": "YWFM-2026-09-29",
		"snapshot_date": "2026-09-29",
		"original_location": "A-01",
		"location_qty": 5,
	},
	{
		**CATEGORY_STOCK_ROWS[0],
		"snapshot_key": "YWFM-2026-09-29",
		"snapshot_date": "2026-09-29",
		"original_location": "A-02",
		"location_qty": 5,
	},
]


def test_category_definitions_are_server_whitelisted_and_use_erp_item_group_roots() -> None:
	assert set(CATEGORY_DEFINITIONS) == {"material", "semi_finished", "finished_goods", "mold"}
	assert get_category_definition("material")["root_item_group"] == ""
	assert get_category_definition("semi_finished")["root_item_group"] == "半成品Semiterminado"
	assert get_category_definition("finished_goods")["root_item_group"] == "成品Producto terminado"
	assert get_category_definition("mold")["root_item_group"] == "模具Moldes"

	try:
		get_category_definition("N-prefix")
	except ValueError as error:
		assert "不支持的库存分类" in str(error)
	else:  # pragma: no cover - invalid category must never be accepted
		raise AssertionError("invalid category was accepted")


def test_missing_category_root_returns_an_empty_page_instead_of_a_server_error(monkeypatch) -> None:
	missing_group = "半成品Semiterminado"
	monkeypatch.setattr(service, "_require_categorized_inventory_read_permission", lambda: None)
	monkeypatch.setattr(service, "_require_company_permission", lambda _company: None)
	monkeypatch.setattr(
		service,
		"_movement_permission_payload",
		lambda: {"can_create_stock_entry": False, "movement_disabled_reason": "测试环境"},
	)
	monkeypatch.setattr(
		service,
		"_category_query_context",
		lambda _category, _filters: {
			"company": "Yuewei",
			"missing_item_group": missing_group,
			"warehouses": (),
			"snapshot_key": "",
		},
	)
	monkeypatch.setattr(
		service,
		"_load_category_stock_rows",
		lambda _context: (_ for _ in ()).throw(AssertionError("stock query should be skipped")),
	)
	monkeypatch.setattr(
		service,
		"_load_category_snapshot_rows",
		lambda _context: (_ for _ in ()).throw(AssertionError("snapshot query should be skipped")),
	)

	payload = service.get_categorized_inventory_detail(
		"semi_finished",
		filters={"company": "Yuewei"},
		start=0,
		page_length=100,
	)

	assert payload["total_count"] == 0
	assert payload["groups"] == []
	assert payload["item_group_options"] == []
	assert payload["warning"] == f"ERP 未维护分类物料组：{missing_group}"


def test_categorized_payload_keeps_real_time_qty_and_marks_snapshot_difference_and_missing_location() -> None:
	payload = build_categorized_inventory_payload(
		CATEGORY_STOCK_ROWS,
		CATEGORY_SNAPSHOT_ROWS,
		category="semi_finished",
		filters={},
		start=0,
		page_length=100,
	)

	assert payload["total_count"] == 3
	assert payload["page_count"] == 3
	assert payload["has_next"] is False
	groups = {(row["item_code"], row["warehouse"]): row for row in payload["groups"]}

	current = groups[("NSEMI-001", "半成品仓 - YWFM")]
	assert current["actual_qty"] == 12
	assert current["snapshot_qty"] == 10
	assert current["difference_qty"] == 2
	assert current["inventory_status"] == "库存差异"
	assert current["locations"] == [
		{"reference_location": "A-01", "snapshot_location_qty": 5, "snapshot_date": "2026-09-29"},
		{"reference_location": "A-02", "snapshot_location_qty": 5, "snapshot_date": "2026-09-29"},
	]

	missing = groups[("NSEMI-002", "")]
	assert missing["actual_qty"] == 0
	assert missing["snapshot_qty"] is None
	assert missing["difference_qty"] is None
	assert missing["inventory_status"] == "无参考快照"
	assert missing["locations"][0]["reference_location"] == "无参考快照"


def test_categorized_payload_filters_locations_stock_and_paginates_groups() -> None:
	location_payload = build_categorized_inventory_payload(
		CATEGORY_STOCK_ROWS,
		CATEGORY_SNAPSHOT_ROWS,
		category="semi_finished",
		filters={"reference_location": "A-02"},
		start=0,
		page_length=100,
	)
	assert location_payload["total_count"] == 1
	assert location_payload["groups"][0]["actual_qty"] == 12
	assert location_payload["groups"][0]["locations"] == [
		{"reference_location": "A-02", "snapshot_location_qty": 5, "snapshot_date": "2026-09-29"}
	]

	stock_payload = build_categorized_inventory_payload(
		CATEGORY_STOCK_ROWS,
		CATEGORY_SNAPSHOT_ROWS,
		category="semi_finished",
		filters={"only_with_stock": 1},
		start=1,
		page_length=1,
	)
	assert stock_payload["total_count"] == 2
	assert stock_payload["page_count"] == 1
	assert stock_payload["has_previous"] is True
	assert stock_payload["has_next"] is False
	assert stock_payload["groups"][0]["actual_qty"] == -2


def test_selected_parent_item_group_keeps_rows_already_limited_to_its_descendants() -> None:
	payload = build_categorized_inventory_payload(
		CATEGORY_STOCK_ROWS,
		CATEGORY_SNAPSHOT_ROWS,
		category="semi_finished",
		filters={"item_group": "半成品Semiterminado"},
		start=0,
		page_length=100,
	)

	assert payload["total_count"] == 3


def test_category_pagination_parsing_falls_back_safely() -> None:
	assert service._parse_start("not-a-number") == 0
	assert service._parse_start(-10) == 0
	assert service._parse_start("200") == 200
	assert service.parse_page_length(None) == 200
	assert service.parse_page_length(500) == 500
	with pytest.raises(ValueError):
		service.parse_page_length("invalid")


def test_categorized_inventory_checks_snapshot_item_bin_and_warehouse_permissions(monkeypatch) -> None:
	checked: list[tuple[str, str]] = []

	class FakeFrappe:
		PermissionError = PermissionError

		@staticmethod
		def has_permission(doctype: str, permission_type: str) -> bool:
			checked.append((doctype, permission_type))
			return True

	monkeypatch.setattr(service, "frappe", FakeFrappe())
	service._require_categorized_inventory_read_permission()

	assert checked == [
		(service.SNAPSHOT_DOCTYPE, "read"),
		("Item", "read"),
		("Bin", "read"),
		("Warehouse", "read"),
	]


def test_real_time_query_uses_bin_and_item_group_bounds_not_code_prefixes(monkeypatch) -> None:
	captured: list[tuple[str, dict]] = []

	class FakeDB:
		@staticmethod
		def sql(query: str, params: dict, as_dict: bool):
			assert as_dict is True
			captured.append((query, params))
			return []

	monkeypatch.setattr(service, "frappe", SimpleNamespace(db=FakeDB()))
	context = {
		"company": "YUEWEI MX",
		"group_lft": 10,
		"group_rgt": 20,
		"warehouses": ("半成品仓 - YWFM",),
		"items": ("NSEMI-001",),
		"snapshot_key": "YWFM-2026-09-29",
	}
	service._load_category_stock_rows(context)

	query, params = captured[0]
	assert "`tabBin`" in query and "bin.actual_qty" in query
	assert "item.disabled = 0" in query and "item.is_stock_item = 1" in query
	assert "item_group.lft >= %(group_lft)s" in query
	assert "item_group.rgt <= %(group_rgt)s" in query
	assert "LIKE 'M%'" not in query and "LIKE 'N%'" not in query
	assert params["warehouses"] == ("半成品仓 - YWFM",)


def test_snapshot_only_warehouse_replaces_synthetic_zero_warehouse() -> None:
	snapshot = {
		**CATEGORY_STOCK_ROWS[2],
		"warehouse": "半成品仓 - YWFM",
		"snapshot_key": "YWFM-2026-09-29",
		"snapshot_date": "2026-09-29",
		"original_location": "B-01",
		"location_qty": 0,
	}
	payload = build_categorized_inventory_payload(
		[CATEGORY_STOCK_ROWS[2]],
		[snapshot],
		category="semi_finished",
		filters={},
		start=0,
		page_length=100,
	)

	assert [(row["warehouse"], row["actual_qty"]) for row in payload["groups"]] == [("半成品仓 - YWFM", 0)]
	assert payload["groups"][0]["inventory_status"] == "库存一致"


def test_categorized_xlsx_exports_live_inventory_once_per_group_without_snapshot_columns() -> None:
	payload = build_categorized_inventory_payload(
		CATEGORY_STOCK_ROWS,
		CATEGORY_SNAPSHOT_ROWS,
		category="semi_finished",
		filters={},
		start=0,
		page_length=None,
	)
	workbook = load_workbook(BytesIO(build_categorized_inventory_xlsx(payload)))
	sheet = workbook.active

	assert sheet.title == "半成品库存明细"
	assert [sheet.cell(1, column).value for column in range(1, 10)] == [
		"正式物料编码",
		"物料名称（双语）",
		"颜色",
		"物料组",
		"仓库",
		"库位",
		"实时库存",
		"BOM 用料状态",
		"库存单位",
	]
	assert sheet.max_row == len(payload["groups"]) + 1
	assert sheet["G2"].value == 12
	assert sheet["H2"].value == "未用于 BOM"


@pytest.mark.parametrize("category", list(CATEGORY_DEFINITIONS))
@pytest.mark.parametrize("field", ["dpci", "external_code", "original_identifier_alias"])
def test_hidden_auxiliary_identifiers_still_find_inventory_without_being_exported(category, field) -> None:
	stock = [
		{
			"item_code": "ITEM-1",
			"item_name": "Item 1",
			"warehouse": "W1",
			"actual_qty": 3,
			field: "AUX-CODE-123",
		},
		{"item_code": "ITEM-2", "item_name": "Item 2", "warehouse": "W1", "actual_qty": 5, field: "OTHER"},
	]
	payload = build_categorized_inventory_payload(
		stock, [], category=category, filters={"keyword": "aux-code-123"}
	)
	assert payload["total_count"] == 1
	assert payload["groups"][0]["item_code"] == "ITEM-1"
	assert payload["groups"][0][field] == "AUX-CODE-123"
	sheet = load_workbook(BytesIO(build_categorized_inventory_xlsx(payload))).active
	show_color = category in service.COLOR_INVENTORY_CATEGORIES
	assert sheet.max_column == (9 if show_color else 8)
	assert sheet["A2"].value == "ITEM-1" and sheet.cell(2, 7 if show_color else 5).value == 3
	assert "AUX-CODE-123" not in [cell.value for cell in sheet[2]]


@pytest.mark.parametrize("category", list(CATEGORY_DEFINITIONS))
def test_live_warehouse_location_is_separate_from_snapshot_reference(category: str) -> None:
	leaf = "P04R01S INVENTARIO SEMITERMINADO - YWFM"
	stock = [
		{
			"item_code": "ITEM-1",
			"warehouse": leaf,
			"warehouse_name": "P04R01S INVENTARIO SEMITERMINADO",
			"parent_warehouse": "INVENTARIO SEMITERMINADO - YWFM",
			"parent_warehouse_name": "INVENTARIO SEMITERMINADO",
			"actual_qty": 4,
		}
	]
	snapshots = [{"item_code": "ITEM-1", "warehouse": leaf, "original_location": "OLD-01", "location_qty": 3}]
	group = build_categorized_inventory_payload(stock, snapshots, category=category)["groups"][0]
	assert group["warehouse"] == leaf  # Keep the leaf identity for stock entry and existing API consumers.
	assert group["display_warehouse"] == "INVENTARIO SEMITERMINADO - YWFM"
	assert group["warehouse_location"] == "P04R01S"
	assert group["locations"][0]["reference_location"] == "OLD-01"
	sheet = load_workbook(
		BytesIO(build_categorized_inventory_xlsx({"category": category, "title": "库存", "groups": [group]}))
	).active
	offset = 2 if category in service.COLOR_INVENTORY_CATEGORIES else 0
	assert [sheet.cell(2, column + offset).value for column in (3, 4, 5)] == [
		"INVENTARIO SEMITERMINADO - YWFM",
		"P04R01S",
		4,
	]
	assert "OLD-01" not in [cell.value for cell in sheet[2]]


def test_plain_leaf_warehouse_does_not_invent_a_location() -> None:
	group = build_categorized_inventory_payload(
		[
			{
				"item_code": "ITEM-1",
				"warehouse": "半成品 - YWFM",
				"warehouse_name": "半成品",
				"parent_warehouse": "墨西哥仓库 - YWFM",
				"parent_warehouse_name": "墨西哥仓库",
				"actual_qty": 4,
			}
		],
		[],
		category="semi_finished",
	)["groups"][0]
	assert group["display_warehouse"] == "半成品 - YWFM"
	assert group["warehouse_location"] == ""
	assert group["inventory_status"] == "无参考快照"


@pytest.mark.parametrize("prefix", ["A-01", "P04R01S", "AG-B-E02", "AI-21-A01", "123"])
def test_location_codes_accept_existing_alphanumeric_and_hyphen_formats(prefix: str) -> None:
	assert service._warehouse_display_fields(
		{
			"warehouse": f"{prefix} General - CO",
			"warehouse_name": f"{prefix} General",
			"parent_warehouse": "General - CO",
			"parent_warehouse_name": "General",
		}
	) == {"display_warehouse": "General - CO", "warehouse_location": prefix}


@pytest.mark.parametrize("prefix", ["Acrigel-aceros", "Overflow", "Area 2", "=1+1", "P_01", ""])
def test_descriptive_or_unrecognized_prefixes_keep_the_original_warehouse(prefix: str) -> None:
	leaf = f"{prefix} General - CO".strip()
	assert service._warehouse_display_fields(
		{
			"warehouse": leaf,
			"warehouse_name": f"{prefix} General",
			"parent_warehouse": "General - CO",
			"parent_warehouse_name": "General",
		}
	) == {"display_warehouse": leaf, "warehouse_location": ""}


def test_bom_usage_query_batches_direct_components_across_companies(monkeypatch) -> None:
	queries: list[tuple[str, dict]] = []

	class FakeDB:
		@staticmethod
		def sql(query: str, params: dict, as_dict: bool):
			assert as_dict is True
			assert "`tabBOM Item`" in query and "`tabBOM`" in query
			assert "component.parentfield = 'items'" in query
			assert "bom.docstatus = 1" in query and "bom.is_active = 1" in query
			assert "company" not in query
			queries.append((query, params))
			return [{"item_code": code} for code in params["item_codes"] if code in ("B", "C")]

	monkeypatch.setattr(service, "frappe", SimpleNamespace(db=FakeDB()))
	monkeypatch.setattr(service, "BOM_USAGE_BATCH_SIZE", 2)
	assert service._load_bom_usage_statuses([]) == {}
	assert queries == []
	assert service._load_bom_usage_statuses(["C", "A", "B", "A"]) == {"A": "unused", "B": "used", "C": "used"}
	assert [params["item_codes"] for _, params in queries] == [("A", "B"), ("C",)]


@pytest.mark.parametrize("category", ["semi_finished", "finished_goods", "mold"])
def test_categorized_bom_usage_filter_runs_before_group_pagination(category: str) -> None:
	rows = [
		{
			"item_code": item_code,
			"item_name": item_code,
			"warehouse": warehouse,
			"actual_qty": 2,
			"stock_uom": "个：pieza",
			"item_group": "成品",
		}
		for item_code, warehouse in (("A", "W1"), ("A", "W2"), ("B", "W1"))
	]
	payload = build_categorized_inventory_payload(
		rows,
		[],
		category=category,
		filters={"bom_usage_status": "used"},
		bom_usage_statuses={"A": "used", "B": "unused"},
		start=1,
		page_length=1,
	)
	assert payload["total_count"] == 2
	assert payload["has_previous"] is True
	assert payload["has_next"] is False
	assert [(row["item_code"], row["bom_usage_status"]) for row in payload["groups"]] == [("A", "used")]

	unused = build_categorized_inventory_payload(
		rows,
		[],
		category=category,
		filters={"bom_usage_status": "unused"},
		bom_usage_statuses={"A": "used", "B": "unused"},
		page_length=None,
	)
	assert unused["total_count"] == 1
	assert {row["bom_usage_status"] for row in unused["groups"]} == {"unused"}
	legacy_other = build_categorized_inventory_payload(
		rows,
		[],
		category=category,
		filters={"bom_usage_status": "other_company"},
		bom_usage_statuses={"A": "used", "B": "unused"},
		page_length=None,
	)
	assert legacy_other["total_count"] == payload["total_count"]
	assert (
		build_categorized_inventory_payload(
			rows,
			[],
			category=category,
			filters={"bom_usage_status": "unknown"},
			bom_usage_statuses={"A": "used", "B": "unused"},
			page_length=None,
		)["total_count"]
		== 0
	)
	with pytest.raises(ValueError, match="不支持的 BOM 用料状态"):
		build_categorized_inventory_payload(
			rows,
			[],
			category=category,
			filters={"bom_usage_status": "bogus"},
		)


def test_category_bom_candidates_keep_snapshot_only_groups_and_apply_location_filter() -> None:
	stock = [
		{"item_code": "A", "item_name": "Alpha", "warehouse": "W1", "actual_qty": 2},
		{"item_code": "B", "item_name": "Beta", "warehouse": "", "actual_qty": 0},
	]
	snapshots = [
		{"item_code": "A", "warehouse": "W1", "original_location": "L1"},
		{"item_code": "B", "warehouse": "W2", "original_location": "L2"},
	]
	lookup = service._category_bom_candidate_codes
	assert lookup(stock, snapshots, {"keyword": "no-match"}) == set()
	assert lookup(stock, snapshots, {"keyword": "Beta", "warehouse": "W2"}) == {"B"}
	assert lookup(stock, snapshots, {"warehouse": "W2", "reference_location": "L2"}) == {"B"}
	assert lookup(stock, snapshots, {"warehouse": "W2", "reference_location": "L1"}) == set()
	assert lookup(stock, snapshots, {"warehouse": "W2", "only_with_stock": 1}) == set()
	assert lookup(stock, snapshots, {"bom_usage_status": "unknown"}) == set()


@pytest.mark.parametrize("category", list(CATEGORY_DEFINITIONS))
def test_categorized_xlsx_exports_bom_usage_for_every_category(category: str) -> None:
	payload = build_categorized_inventory_payload(
		[CATEGORY_STOCK_ROWS[0]],
		CATEGORY_SNAPSHOT_ROWS,
		category=category,
		filters={},
		bom_usage_statuses={"NSEMI-001": "used"},
		page_length=None,
	)
	sheet = load_workbook(BytesIO(build_categorized_inventory_xlsx(payload))).active
	offset = int(category in service.COLOR_INVENTORY_CATEGORIES)
	assert sheet.max_column == 8 + offset
	assert sheet.cell(1, 5 + 2 * offset).value == "实时库存"
	assert sheet.cell(1, 6 + 2 * offset).value == "BOM 用料状态"
	assert sheet.cell(2, 6 + 2 * offset).value == "已用于 BOM"
	assert sheet.max_row == 2
	assert not sheet.merged_cells.ranges
	assert "2026-09-29" not in [cell.value for cell in sheet[2]]
