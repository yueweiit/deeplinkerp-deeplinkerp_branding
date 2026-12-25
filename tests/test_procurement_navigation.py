"""Navigation configuration contracts; no database or role mutations."""

import copy
import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class Row(dict):
	def __getattr__(self, key):
		if key.startswith("__"):
			raise AttributeError(key)
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value

	def set(self, key, value):
		self[key] = value


class Doc(Row):
	def append(self, table, values):
		row = Row(values, name=f"new-{len(self[table])}")
		self[table].append(row)
		return row


fake = types.ModuleType("frappe")
spec = importlib.util.spec_from_file_location(
	"navigation_contract", Path(__file__).parents[1] / "deeplinkerp_branding/procurement_navigation.py"
)
navigation = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"frappe": fake}):
	spec.loader.exec_module(navigation)


class ProcurementNavigationTest(unittest.TestCase):
	def test_shared_sidebar_keeps_native_row_identity_and_custom_filtered_routes(self):
		rows = [
			Row(name="home", link_to="Buying", label="Home"),
			Row(name="material", link_type="DocType", link_to="Material Request", label="Material Request"),
			Row(name="order", link_type="DocType", link_to="Purchase Order", label="Purchase Order"),
			Row(name="old-goods", link_type="Page", link_to="procurement-quotations", label="货物采购报价"),
			Row(
				name="old-service",
				link_type="Page",
				link_to="procurement-service-quotes",
				label="服务采购报价",
			),
			Row(name="invoice", link_type="DocType", link_to="Purchase Invoice", label="Purchase Invoice"),
			Row(
				name="custom",
				link_type="DocType",
				link_to="Purchase Order",
				label="My filter",
				filters='[["status","=","Draft"]]',
			),
			Row(name="report", link_type="Report", link_to="Purchase Analytics", label="Analytics"),
		]
		doc = Doc(items=rows)
		custom = copy.deepcopy(rows[6])
		self.assertTrue(navigation.reconcile_links(doc, "items"))
		self.assertEqual(
			[row.link_to for row in doc["items"]],
			[
				"Buying",
				"procurement-sourcing",
				"procurement-nonproduction",
				"procurement-services",
				"procurement-subcontract",
				"procurement-projects",
				"Purchase Order",
				"Purchase Receipt",
				"purchase-payables",
				"purchase-payment-records",
				"Purchase Order",
				"Purchase Analytics",
			],
		)
		self.assertEqual(doc["items"][1].link_type, "Page")
		self.assertEqual(doc["items"][2].link_type, "Page")
		self.assertEqual([r.label for r in doc["items"][1:4]], ["生产性采购", "非生产性采购", "服务采购"])
		self.assertEqual(doc["items"][6].name, "order")
		self.assertEqual(doc["items"][-2].filters, custom["filters"])
		self.assertEqual(doc["items"][-2].name, custom["name"])
		snapshot = copy.deepcopy(doc)
		self.assertFalse(navigation.reconcile_links(doc, "items"))
		self.assertEqual(doc, snapshot)

	def test_workspace_keeps_custom_shortcut_chart_and_card_content(self):
		doc = Doc(
			links=[
				Row(name="card", type="Card Break", label="Buying"),
				Row(name="po", link_to="Purchase Order", label="Purchase Order"),
				Row(
					name="material", link_type="DocType", link_to="Material Request", label="Material Request"
				),
				Row(
					name="legacy-report",
					link_type="Report",
					link_to="Material Requests for which Supplier Quotations are not created",
				),
			],
			shortcuts=[
				Row(
					name="mine",
					type="DocType",
					link_to="Purchase Invoice",
					label="My operations",
					filters='[["company","=","C"]]',
				)
			],
			content=json.dumps(
				[
					{"id": "chart", "type": "chart", "data": {"chart_name": "Purchase Order Trends"}},
					{"id": "mine", "type": "shortcut", "data": {"shortcut_name": "My operations", "col": 4}},
				]
			),
		)
		self.assertTrue(navigation.reconcile_workspace(doc))
		content = json.loads(doc.content)
		self.assertEqual(
			[block["data"]["shortcut_name"] for block in content[: len(navigation.ENTRIES)]],
			[entry[0] for entry in navigation.ENTRIES],
		)
		self.assertEqual(content[-1]["id"], "mine")
		self.assertEqual(doc.shortcuts[-1].name, "mine")
		self.assertEqual(doc.links[0].name, "card")
		self.assertEqual([row.name for row in doc.links if row.name in {"material", "legacy-report"}], [])
		snapshot = copy.deepcopy(doc)
		self.assertFalse(navigation.reconcile_workspace(doc))
		self.assertEqual(doc, snapshot)

	def test_sourcing_entry_replaces_a_filtered_material_request_shortcut(self):
		custom = Row(
			name="custom",
			label="采购需求",
			link_to="Material Request",
			type="DocType",
			filters='[["material_request_type","=","Purchase"]]',
		)
		block = {"id": "custom", "type": "shortcut", "data": {"shortcut_name": "采购需求", "col": 5}}
		doc = Doc(links=[], shortcuts=[custom], content=json.dumps([block]))
		self.assertTrue(navigation.reconcile_workspace(doc))
		self.assertNotIn(block, json.loads(doc.content))
		self.assertEqual(
			[row.link_to for row in doc.shortcuts if row.label == "生产性采购"], ["procurement-sourcing"]
		)
		self.assertIn("procurement-sourcing", [row.link_to for row in doc.links])
		self.assertFalse(navigation.reconcile_workspace(doc))

	def test_buying_keeps_a_native_new_order_shortcut_beside_the_canonical_list(self):
		new = Row(name="new", type="DocType", link_to="Purchase Order", doc_view="New", label="New order")
		old = Row(
			name="list", type="DocType", link_to="Purchase Order", doc_view="List", label="Purchase Order"
		)
		block = {"id": "native-new", "type": "shortcut", "data": {"shortcut_name": "New order"}}
		doc = Doc(links=[], shortcuts=[new, old], content=json.dumps([block]))
		self.assertTrue(navigation.reconcile_workspace(doc))
		self.assertEqual(
			[row.name for row in doc.shortcuts if row.link_to == "Purchase Order"], ["new", "list"]
		)
		self.assertEqual(new.doc_view, "New")
		self.assertIn(block, json.loads(doc.content))
		self.assertFalse(navigation.reconcile_workspace(doc))

	def test_missing_sourcing_page_does_not_publish_a_broken_link(self):
		fake.db = types.SimpleNamespace(
			exists=lambda dt, name: (dt, name) != ("Page", "procurement-sourcing")
		)
		with patch.object(fake, "get_doc", create=True) as get_doc:
			self.assertEqual(
				navigation.ensure_procurement_navigation(),
				{"ok": False, "missing_page": "procurement-sourcing"},
			)
			get_doc.assert_not_called()

	def test_configuration_hook_does_not_save_pages_roles_or_other_workspaces(self):
		sidebar = Doc(items=[], flags=Row())
		workspace = Doc(links=[], shortcuts=[], content="[]", flags=Row())
		saved = []
		sidebar.save = lambda **kwargs: saved.append("Workspace Sidebar")
		workspace.save = lambda **kwargs: saved.append("Workspace")
		fake.db = types.SimpleNamespace(exists=lambda doctype, name: True)
		fake.get_doc = lambda doctype, name: {"Workspace Sidebar": sidebar, "Workspace": workspace}[doctype]
		fake.flags = Row(in_import=False)
		fake.conf = Row(developer_mode=True)
		self.assertEqual(
			navigation.ensure_procurement_navigation()["changed"], ["Workspace Sidebar", "Workspace"]
		)
		self.assertEqual(navigation.ensure_procurement_navigation()["changed"], [])
		self.assertEqual(saved, ["Workspace Sidebar", "Workspace"])
		self.assertFalse(fake.flags.in_import)
		self.assertTrue(fake.conf.developer_mode)
