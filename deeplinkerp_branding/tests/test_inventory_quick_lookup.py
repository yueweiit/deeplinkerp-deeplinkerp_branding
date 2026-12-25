from types import SimpleNamespace

import pytest

from deeplinkerp_branding.services import inventory_bom_lookup as bom
from deeplinkerp_branding.services import inventory_detail_service as inventory
from deeplinkerp_branding.services import inventory_quick_lookup as quick
from deeplinkerp_branding.services.inventory_product_catalog import ProductSeries


def test_scoped_parent_rename_keeps_leaf_codes_and_rejects_old_company(monkeypatch):
	parent = _warehouse("Almacén de semielaborados 半成品仓", 10, 15, group=1)
	leaf = _warehouse("P01R34P INVENTARIO SEMITERMINADO", 11, 12, parent=parent["name"])
	other = _warehouse("半成品", 20, 21)
	frappe = SimpleNamespace(
		get_all=lambda *args, **kwargs: [parent],
		get_list=lambda *args, **kwargs: [parent, leaf, other],
		PermissionError=PermissionError,
		throw=_raise,
	)
	monkeypatch.setattr(inventory, "frappe", frappe)
	scope = quick.warehouse_scope("semi_finished")
	assert scope.locations[leaf["name"]]["warehouse_location"] == "P01R34P"
	assert scope.locations[leaf["name"]]["display_warehouse"] == parent["name"]
	assert scope.pending == (other["name"],)
	assert quick.warehouse_scope("semi_finished", parent["name"]).names == (leaf["name"],)
	with pytest.raises(PermissionError):
		quick.warehouse_scope("semi_finished", "半成品 - YC")


def test_link_validation_prioritizes_exact_warehouse_even_with_many_descendants(monkeypatch):
	parent = "INVENTARIO SEMITERMINADO - YWFM"
	leaves = tuple(f"A{i} {parent}" for i in range(385))
	monkeypatch.setattr(
		quick,
		"warehouse_scope",
		lambda *args, company=None: quick.WarehouseScope((), (), {}, (*leaves, parent)),
	)
	monkeypatch.setattr(inventory, "frappe", None)
	assert quick.warehouse_query("Warehouse", parent, "name", 0, 25000, {"category": "semi_finished"})[0] == (
		parent,
	)


def test_mexico_bom_version_must_be_explicit_for_two_valid_versions(monkeypatch):
	monkeypatch.setattr(inventory, "frappe", SimpleNamespace(PermissionError=PermissionError, throw=_raise))
	versions = [{"name": "MEX-A", "is_default": 0}, {"name": "MEX-B", "is_default": 0}]
	assert bom._select_version(versions, "") is None
	assert bom._select_version(versions, "MEX-B") is versions[1]
	versions[0]["is_default"] = 1
	assert bom._select_version(versions, "") is versions[0]
	assert bom._select_version(versions, "", prefer_default=False) is None
	with pytest.raises(PermissionError):
		bom._select_version(versions, "SHARED-BOM")


def test_sub_bom_without_explosion_is_not_treated_as_complete(monkeypatch):
	direct = [{"bom_no": "MEX-SUB", "item_code": "SUB", "do_not_explode": 0, "parent": "MEX-ROOT"}]
	child = [{"bom_no": "", "item_code": "RAW", "do_not_explode": 0, "parent": "MEX-SUB"}]

	def get_all(doctype, **kwargs):
		if doctype == "BOM":
			assert kwargs["filters"]["company"] == quick.COMPANY
			return [{"name": "MEX-SUB", "item": "SUB", "quantity": 1}]
		return []

	monkeypatch.setattr(inventory, "frappe", SimpleNamespace(get_all=get_all))
	monkeypatch.setattr(bom, "_read_bom_components", lambda *args: child)
	assert not bom._valid_child_boms({"name": "MEX-ROOT"}, direct)


def test_mes_route_uses_the_print_filter_and_preserves_the_material_unit(monkeypatch):
	monkeypatch.setattr(inventory, "frappe", SimpleNamespace(PermissionError=PermissionError, throw=_raise))
	monkeypatch.setattr(bom, "_with_inventory", lambda components, output_qty, **_: components)
	not_printed = {
		"id": "PLAIN",
		"bom": "PLAIN-BOM",
		"route": "Plain",
		"printing": False,
		"output_qty": 1,
		"components": [{"code": "SHEET", "name": "Material", "quantity": 1, "unit": "张", "unit_es": "hoja"}],
	}
	printed = {**not_printed, "id": "PRINT", "bom": "PRINT-BOM", "printing": True}
	item = {"name": "EXACT-SKU"}
	assert bom._mes_inventory(item, [not_printed, printed], "", "")["bom"] == ""
	result = bom._mes_inventory(item, [not_printed, printed], "", "Yes")
	assert result["bom"] == "PRINT" and result["source"] == "mes"
	assert result["rows"][0]["stock_uom"] == "张"
	with pytest.raises(PermissionError):
		bom._mes_inventory(item, [not_printed, printed], "PLAIN", "Yes")
	assert bom._needs_unit_review("张", "卷：rollo")
	assert not bom._needs_unit_review("g", "kg")


def test_stock_product_uses_series_codes_for_stock_and_exact_mes_mold_bindings():
	series = ProductSeries("NBB4030", "Rainbow Star", ("NBB", "OTHER-STAGE"), frozenset({"MBA101030"}))
	assert series.matches("finished_goods", "NBB4030129531")
	assert not series.matches("finished_goods", "NBA4030129531")
	assert series.matches("semi_finished", "NBB3010129531")
	assert series.matches("semi_finished", "OTHER-STAGE01")
	assert series.matches("mold", "MBA101030")
	assert not series.matches("mold", "MBA101030X")


def _warehouse(label, left, right, *, group=0, parent=None):
	return {
		"name": label + quick.COMPANY_SUFFIX,
		"warehouse_name": label,
		"lft": left,
		"rgt": right,
		"is_group": group,
		"parent_warehouse": parent,
	}


def _raise(message, error):
	raise error(message)
