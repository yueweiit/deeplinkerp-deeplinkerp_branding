from types import SimpleNamespace

import frappe
import pytest
from frappe.query_builder.builder import MariaDB
from frappe.query_builder.utils import prepare_query
from pypika.queries import QueryBuilder

from deeplinkerp_branding.services import factory_inventory_access as inventory
from deeplinkerp_branding.services import mexico_stock_migration as stock
from deeplinkerp_branding.services import procurement_sourcing_queue as queue
from deeplinkerp_branding.services import procurement_sourcing_read as sourcing


@pytest.fixture
def queries(monkeypatch):
	calls = []

	def run(query):
		sql, args = prepare_query(query)
		calls.append((sql, args))
		if "ORDER BY" in sql:
			return [("header",)]
		return []

	monkeypatch.setattr(frappe, "qb", MariaDB)
	monkeypatch.setattr(QueryBuilder, "run", run, raising=False)
	return calls


def test_warehouse_check_locks_each_range_then_header_then_matches(queries, monkeypatch):
	monkeypatch.setattr(frappe, "db", SimpleNamespace(sql=lambda q: [("REPEATABLE-READ",)]))
	stock.open_warehouse_links(["ABC'23"], lock_codes=True)
	assert len(queries) == 24
	for index in range(0, len(queries), 3):
		child, header, matches = queries[index : index + 3]
		for sql, _args in (child, header, matches):
			assert "FOR UPDATE" in sql
			assert "ABC'23" not in sql
		assert "ABC'23" in child[1].values() and "ABC'23" in matches[1].values()
		assert "header" in header[1].values()
		assert "JOIN" in matches[0]


def test_source_order_links_keep_both_lookup_paths_separate(queries, monkeypatch):
	monkeypatch.setattr(
		frappe,
		"get_meta",
		lambda _: SimpleNamespace(has_field=lambda field: field == "custom_sourcing_request"),
	)
	queue.order_links(["oa-source"], include_cancelled=False)
	assert len(queries) == 2
	for sql, params in queries:
		assert "oa-source" in params.values()
		assert "docstatus" in sql
	assert "tabDLP Sourcing Order" in queries[0][0]
	assert "tabDLP Sourcing Order" not in queries[1][0]
	assert "custom_sourcing_request" in queries[1][0]


def test_factory_item_labels_are_bound_without_changing_prefix_precedence():
	company = "Factory"
	catalog = SimpleNamespace(
		molds={"M'1"},
		components={},
		stages=["AB", "ABC"],
		stage_lengths=[3, 2],
		assign=lambda code: SimpleNamespace(company="Other" if code == "ABC" else company),
	)
	sql, params = inventory._catalog_item_condition(catalog, company, True)
	assert "M'1" not in sql
	assert list(params.values()) == [("M'1",), ("ABC",), ("AB",)]
	assert sql.index("THEN 0") < sql.index("THEN 1")


def test_label_lookup_batches_bind_values_and_keep_item_collation(monkeypatch):
	calls = []

	def lookup(sql, values):
		assert "SELECT name AS label FROM `tabItem` WHERE 1=0" in sql
		assert sql.count("%s") == len(values)
		assert "SKU'" not in sql
		calls.append(len(values))
		return [(code, None) for code in values]

	monkeypatch.setattr(frappe, "db", SimpleNamespace(sql=lookup))
	labels = {f"SKU'{i}" for i in range(501)}
	assert sourcing._item_names(labels) == dict.fromkeys(labels)
	assert calls == [500, 1]


def test_stock_entry_uses_erpnext_args_keyword(monkeypatch):
	from erpnext.stock.doctype.stock_entry import stock_entry

	data = {"item_code": "SKU", "warehouse": "Stock", "company": "Factory"}
	monkeypatch.setattr(frappe, "session", SimpleNamespace(user="operator"))
	monkeypatch.setattr(inventory, "_company_scope", lambda user: None)
	monkeypatch.setattr(stock_entry, "get_warehouse_details", lambda args: args)
	assert inventory.stock_entry_warehouse_details(args=data) == data
