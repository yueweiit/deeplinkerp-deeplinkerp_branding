"""Item adoption must preserve existing master data and source confirmation."""

import importlib
import json
import unittest
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock, patch

from deeplinkerp_branding.tests.test_purchase_source_service import purchase_field_access


class PurchaseSourceAdaptationRuntimeTests(unittest.TestCase):
	def setUp(self):
		self.enterContext(patch("frappe.translate.get_all_translations", return_value={}))
		try:
			self.runtime = importlib.import_module("deeplinkerp_branding.services.purchase_source_rules")
		except ModuleNotFoundError:
			self.runtime = None
		self.assertIsNotNone(self.runtime, "采购来源物料适配运行时尚未实现")
		self.spec = dict(
			item_code="DLP-SVC-PROCESSING",
			item_name="加工服务",
			is_stock_item=0,
			item_group="Services",
			uom="Nos",
			company="QA Company",
		)
		self.item = dict(
			name=self.spec["item_code"],
			disabled=0,
			is_purchase_item=1,
			is_stock_item=0,
			stock_uom="Nos",
			item_group="Services",
			uoms=[],
		)

	def test_existing_item_is_read_only_and_must_match_stock_unit_and_owner(self):
		before = deepcopy(self.item)
		self.runtime.validate_existing_item(self.spec, self.item)
		self.assertEqual(self.item, before)
		for changes in (
			{"disabled": 1},
			{"is_purchase_item": 0},
			{"is_stock_item": 1},
			{"stock_uom": "Kg"},
			{"custom_overseas_business_entity": "Other Company"},
		):
			with self.subTest(changes=changes), self.assertRaises(ValueError):
				self.runtime.validate_existing_item(self.spec, {**self.item, **changes})

	def test_preview_discards_wrong_payers_rule_and_blocks_conflicting_manual_confirmation(self):
		service = self.runtime._service()
		source = {
			"version": "source",
			"eligible": True,
			"status": "COMPLETED",
			"result": "agree",
			"corp_id": "QA",
			"process_code": service.contract.PROCESS_CODES[0],
			"department": "采购",
			"apply_date": "2026-10-07",
			"schedule_date": "2026-10-08",
			"region": "中国",
			"currency": "CNY",
			"requested_amount": "6",
			"items": [{"item_code": "I", "qty": "2", "uom": "Nos", "rate": "3", "amount": "6"}],
			service.contract.PURCHASING_SUBJECT_FIELD: {"status": "unique", "value": "Approval buyer"},
		}
		rule = {"company": "Other", "supplier": "Other vendor"}
		db = Mock()
		db.exists.return_value = None
		with (
			patch.object(self.runtime, "rule_for", return_value=rule),
			patch.object(
				self.runtime, "read_item", return_value={**self.item, "name": "I", "is_stock_item": 1}
			),
			patch.object(service.frappe, "db", db),
			patch.object(service.frappe, "get_meta", return_value=Mock(has_field=lambda f: True)),
			patch.object(service.frappe, "get_list", return_value=[{"name": "BUYER"}]),
			patch.object(service, "_native", side_effect=lambda dt, name: service.frappe._dict(name=name)),
		):
			for confirmed in (None, "BUYER", "Manual buyer"):
				with self.subTest(confirmed=confirmed):
					doc = service.frappe._dict(
						target_company=confirmed, custom_purchase_company_confirmed=bool(confirmed)
					)
					plan = self.runtime.preview(source, {}, doc=doc, draft_defaults=True)
					self.assertEqual(
						(plan["company"], plan["buyer_basis"], plan["rule"]),
						("BUYER", "service_subject", None),
					)
					self.assertNotEqual(plan["supplier"], rule["supplier"])
					if confirmed == "Manual buyer":
						self.assertRegex("；".join(plan["blocking_reasons"]), "服务主体与采购公司不一致")
					else:
						self.assertEqual(plan["blocking_reasons"], [])
					self.assertEqual(doc.target_company, confirmed)
		self.assertNotIn("purchasing_company", source)
		db.set_value.assert_not_called()

	def test_alternate_purchase_unit_requires_an_explicit_positive_conversion(self):
		for factor in (None, 0, -1):
			with self.subTest(factor=factor), self.assertRaises(ValueError):
				self.runtime.validate_existing_item(
					{**self.spec, "uom": "Box"},
					{**self.item, "uoms": [dict(uom="Box", conversion_factor=factor)]},
				)
		self.runtime.validate_existing_item(
			{**self.spec, "uom": "Box"}, {**self.item, "uoms": [dict(uom="Box", conversion_factor=10)]}
		)

	def test_shared_service_item_is_created_once_for_six_rows_without_price_writes(self):
		plan = dict(company="QA Company", items=[deepcopy(self.spec) for _ in range(6)])
		created = Mock()
		created.name = self.spec["item_code"]
		created.meta.has_field.return_value = True
		with (
			patch.object(self.runtime, "read_item", return_value=None),
			patch.object(self.runtime, "check_item_creation"),
			patch.object(self.runtime, "_service", return_value=Mock()),
			patch.object(self.runtime.frappe, "new_doc", return_value=created) as new_doc,
		):
			result = self.runtime.ensure_items(plan)
		self.assertEqual(result, [self.spec["item_code"]])
		new_doc.assert_called_once_with("Item")
		created.insert.assert_called_once_with()
		self.assertEqual(created.is_stock_item, 0)
		self.assertEqual(created.stock_uom, "Nos")

	def test_missing_placeholder_codes_never_create_items_but_existing_codes_are_reused(self):
		for code in ("/", "N/A", "s/c", "0000", "SIN CODIGO", "Sin código"):
			with self.subTest(code=code):
				spec = {**self.spec, "item_code": code, "is_stock_item": 1}
				plan = dict(company="QA Company", items=[spec])
				service = Mock()
				service._native.return_value = {"is_group": 0}
				with (
					patch.object(self.runtime, "read_item", return_value=None),
					patch.object(self.runtime, "_service", return_value=service),
					patch.object(self.runtime.frappe, "has_permission", return_value=True),
					patch.object(self.runtime.frappe, "new_doc") as new_doc,
				):
					with self.assertRaisesRegex(ValueError, "可靠.*编码"):
						self.runtime.ensure_items(plan)
					new_doc.assert_not_called()
				with (
					patch.object(
						self.runtime,
						"read_item",
						return_value={**self.item, "name": code, "is_stock_item": 1},
					),
					patch.object(self.runtime.frappe, "new_doc") as new_doc,
				):
					self.assertEqual(self.runtime.ensure_items(plan), [])
					new_doc.assert_not_called()

	def test_existing_item_is_reused_without_insert_or_attribute_changes(self):
		plan = dict(company="QA Company", items=[deepcopy(self.spec)])
		with (
			patch.object(self.runtime, "read_item", return_value=deepcopy(self.item)),
			patch.object(self.runtime.frappe, "new_doc") as new_doc,
		):
			self.assertEqual(self.runtime.ensure_items(plan), [])
		new_doc.assert_not_called()

	def test_preview_fingerprint_serializes_real_item_dates_and_unit_children(self):
		service = self.runtime._service()
		plan = dict(
			items=[self.spec], company="QA Company", supplier="Supplier", currency="MXN", blocking_reasons=[]
		)
		item = {
			**self.item,
			"modified": datetime(2026, 10, 15),
			"uoms": [dict(uom="Nos", conversion_factor=1, modified=datetime(2026, 10, 15))],
		}
		with (
			patch.object(self.runtime, "rule_for", return_value=None),
			patch.object(self.runtime, "canonical_roles", return_value={}),
			patch.object(self.runtime, "processors", return_value=[]),
			patch(
				"deeplinkerp_branding.services.purchase_source_adaptation.build_plan",
				return_value=deepcopy(plan),
			),
			patch.object(
				service,
				"_native",
				side_effect=lambda dt, name: service.frappe._dict(name=name, modified=datetime(2026, 10, 15)),
			),
			patch.object(self.runtime, "read_item", return_value=item),
		):
			result = self.runtime.preview(dict(version="source"), dict(version="proof"))
		self.assertEqual(len(result["preview_fingerprint"]), 64)

	def test_conflicting_specs_for_one_item_never_create_anything(self):
		plan = dict(company="QA Company", items=[self.spec, {**self.spec, "is_stock_item": 1}])
		with patch.object(self.runtime.frappe, "new_doc") as new_doc, self.assertRaises(ValueError):
			self.runtime.ensure_items(plan)
		new_doc.assert_not_called()

	def test_unapproved_withdrawn_and_pre_window_sources_do_not_admit_a_new_demand(self):
		from deeplinkerp_branding.services import procurement_sourcing_intake as intake

		frappe = self.runtime.frappe
		doc = frappe._dict(name="OA", purchase_order=None)
		source = {
			"version": "v1",
			"eligible": True,
			"status": "COMPLETED",
			"result": "agree",
			"apply_date": "2026-07-01",
			"items": [self.spec],
		}
		db = Mock()
		db.get_value.return_value = db.exists.return_value = None
		with (
			patch.object(frappe, "db", db),
			patch.object(frappe, "get_doc", return_value=doc),
			patch.object(frappe, "new_doc") as new,
		):
			for change in (
				{"eligible": False, "status": "RUNNING", "result": ""},
				{"eligible": False, "result": "refuse"},
				{"deleted_at": "2026-10-15"},
				{"out_of_scope": True},
				{"apply_date": "2026-06-30"},
			):
				with self.subTest(change=change):
					self.assertIsNone(intake.route_cached(doc, {**source, **change}))
			new.assert_not_called()
			db.set_value.assert_not_called()
			db.commit.assert_not_called()

	def test_rule_configuration_is_only_saved_after_current_preview_and_never_creates_items(self):
		source = dict(corp_id="corp", process_code="p", region="中国", department="采购组", items=[{}])
		values = dict(company="QA", supplier="SETTLEMENT", item_group="Services", purchase_uom="Nos")
		with (
			patch(
				"deeplinkerp_branding.services.purchase_repost_boundary.acquire", return_value=nullcontext()
			),
			patch.object(
				self.runtime, "preview", return_value=dict(preview_fingerprint="current", blocking_reasons=[])
			),
			patch.object(self.runtime, "ensure_items") as ensure,
			patch.object(
				self.runtime.frappe,
				"throw",
				side_effect=lambda message: (_ for _ in ()).throw(ValueError(message)),
			),
			patch.object(self.runtime.frappe, "new_doc") as new_doc,
		):
			with self.assertRaisesRegex(ValueError, "重新预览"):
				self.runtime.confirm_rule(source, {}, values, "old")
		ensure.assert_not_called()
		new_doc.assert_not_called()

	def test_temporary_settlement_supplier_cannot_submit_even_without_an_oa_link(self):
		service = self.runtime._service()
		order = service.frappe._dict(supplier="墨西哥加工费待核对")
		with patch.object(
			service.frappe, "throw", side_effect=lambda message: (_ for _ in ()).throw(ValueError(message))
		):
			with self.assertRaisesRegex(ValueError, "结算供应商"):
				service.validate_source_before_submit(order)

	def test_original_department_enrichment_does_not_rewrite_bound_source_version(self):
		service = self.runtime._service()
		raw = dict(
			corp_id="QA",
			process_instance_id="QA",
			business_id="QA",
			process_code=service.contract.PROCESS_CODES[0],
			create_time="2026-10-09T00:00:00+00:00",
			status="COMPLETED",
			result="agree",
			form_component_values=[
				{"name": "执行地区", "value": "墨西哥Mexico"},
				{"name": "币种", "value": "MXN"},
			],
		)
		old = service._normalize(raw)
		raw.update(originator_dept_id="original-dept", originator_dept_name=None)
		current = service._normalize(raw)
		self.assertEqual(old["version"], current["version"])
		self.assertEqual(current["adaptation_context"]["originator_dept_id"], "original-dept")

	def test_read_only_detail_versions_use_full_evidence_before_cashier_redaction(self):
		service = self.runtime._service()
		frappe = service.frappe
		source = {
			"version": "source",
			"apply_date": "2026-10-07",
			"eligible": True,
			"status": "COMPLETED",
			"result": "agree",
			"currency": "CNY",
			"oa_identity": {"process_instance_id": "instance"},
		}
		doc = frappe._dict(
			name="OA",
			purchase_order=None,
			target_company="Buyer",
			custom_purchase_company_confirmed=1,
			custom_purchase_source_json=json.dumps(source),
			has_permission=lambda action: True,
		)
		db = Mock()
		db.exists.side_effect = lambda dt, name: dt == "DocType" and name == self.runtime.DOCTYPE
		tokens = []
		with (
			patch.object(service, "_source", return_value=doc),
			patch.object(frappe, "db", db),
			patch.object(service, "_native", side_effect=lambda dt, name: frappe._dict(name=name)),
			patch.object(frappe, "session", frappe._dict(user="buyer")),
			patch.object(frappe, "get_roles", return_value=["Purchase User"]),
			patch.object(frappe, "has_permission", return_value=True),
			purchase_field_access(
				header=("company", "supplier", "currency", "schedule_date", "items"),
				rows=("item_code", "qty", "uom", "rate", "description"),
				write=True,
			),
			patch(
				"deeplinkerp_branding.services.unified_purchase_service.cashier_evidence_readable",
				return_value=False,
			),
		):
			for proof in ("private-proof-1", "private-proof-2"):
				evidence = {"version": proof, "paid_amount": "75.25"}
				doc[service.EVIDENCE_FIELD] = json.dumps(evidence)
				detail = service.get_purchase_source_detail("OA")
				self.assertEqual(detail["cashier"]["payment_evidence_status"], "hidden")
				self.assertNotIn(proof, json.dumps(detail))
				self.assertNotIn("75.25", json.dumps(detail))
				self.assertEqual(detail["version"], service._version(source, evidence))
				self.assertEqual(
					detail["creation_version"], service._version(source, evidence, detail["adaptation"])
				)
				self.assertFalse(detail["can_create"])
				self.assertFalse(detail["can_save_working"])
				tokens.append((detail["creation_version"], detail["adaptation"]["preview_fingerprint"]))
		self.assertNotEqual(tokens[0][0], tokens[1][0])
		self.assertNotEqual(tokens[0][1], tokens[1][1])
		db.set_value.assert_not_called()

	def test_linked_detail_reads_only_originally_adopted_items_without_readopting(self):
		service = self.runtime._service()
		frappe = service.frappe
		source = {
			"version": "source",
			"eligible": True,
			"items": [self.spec, {**self.spec, "item_code": "OTHER"}],
		}
		adopted = {
			"company": "QA Company",
			"items": [{"item_code": "OTHER", "uom": "Nos", "qty": "2", "rate": "10"}],
		}
		doc = frappe._dict(
			name="OA",
			purchase_order="PO-history",
			target_company="QA Company",
			custom_purchase_source_json=json.dumps(source),
			has_permission=lambda action: True,
		)
		doc[self.runtime.ADOPTION_FIELD] = json.dumps({"source_version": "source", "plan": adopted})
		with (
			patch.object(service, "_source", return_value=doc),
			patch.object(frappe, "session", frappe._dict(user="Administrator")),
			purchase_field_access(),
			patch(
				"deeplinkerp_branding.services.unified_purchase_service.cashier_evidence_readable",
				return_value=False,
			),
			patch.object(frappe, "new_doc") as new,
			patch.object(frappe, "db", Mock()) as db,
		):
			detail = service.get_purchase_source_detail("OA")
		self.assertEqual(detail["purchase_order"], "PO-history")
		self.assertEqual(detail["adopted_adaptation"], adopted)
		self.assertEqual(
			[r["item_code"] for r in detail["source"]["items"]], [self.spec["item_code"], "OTHER"]
		)
		self.assertIsNone(detail["adaptation"])
		self.assertIsNone(detail["sourcing_request"])
		self.assertTrue(detail["can_write"])
		self.assertFalse(detail["can_create"])
		self.assertNotEqual(detail["recheck_version"], detail["version"])
		new.assert_not_called()
		db.set_value.assert_not_called()

	def test_batch_preview_requires_cached_source_document_and_field_access(self):
		service = self.runtime._service()
		source = dict(source_id="id", apply_date="2026-10-09", version="v")
		with (
			patch("deeplinkerp_branding.services.operating_expenses._manager"),
			patch.object(service, "_read_sync_snapshot", return_value=([(source, {}, None)], None)),
			patch.object(
				service, "_cached_doc", return_value=service.frappe._dict(name="OA", purchase_order=None)
			),
			patch.object(service, "_source", side_effect=service.frappe.PermissionError("denied")) as access,
			patch.object(self.runtime, "preview") as preview,
		):
			result = service.preview_purchase_source_adaptation(to_date="2026-10-15")
		access.assert_called_once_with("OA")
		preview.assert_not_called()
		self.assertEqual(result["rows"], [])

	def test_explicit_role_labels_reuse_permission_scoped_native_identity_matching(self):
		service = self.runtime._service()
		self.assertTrue(callable(getattr(self.runtime, "canonical_roles", None)))
		source = dict(
			purchasing_company="公司名称", supplier="供应商名称", items=[dict(supplier="供应商名称")]
		)
		with patch.object(
			service,
			"_role_candidate",
			side_effect=lambda src, key, dt: dict(
				value="COMP-ID" if dt == "Company" else "SUP-ID", status="unique"
			),
		):
			result = self.runtime.canonical_roles(source)
		self.assertEqual(result["supplier"], "SUP-ID")
		self.assertEqual(result["items"][0]["supplier"], "SUP-ID")
		self.assertEqual(result["purchasing_company"], "COMP-ID")
		self.assertEqual(source["supplier"], "供应商名称")

	def test_adopted_scope_change_requires_an_audited_explicit_human_recheck(self):
		service = self.runtime._service()
		self.assertTrue(callable(getattr(service, "_rechecked_adoption", None)))
		source = dict(
			corp_id="QA",
			process_code=service.contract.PROCESS_CODES[0],
			region="墨西哥",
			version="original",
			items=[dict(item_code="OLD")],
			processors=[],
		)
		source["department"] = "QA original organization"
		old_scope = dict(corp_id="old")
		doc = service.frappe._dict(
			{
				self.runtime.ADOPTION_FIELD: json.dumps(
					dict(plan=dict(scope=old_scope, items=[dict(item_code="OLD")]))
				)
			}
		)
		with patch.object(
			service.frappe, "throw", side_effect=lambda message: (_ for _ in ()).throw(ValueError(message))
		):
			with self.assertRaisesRegex(ValueError, "说明"):
				service._rechecked_adoption(doc, source, "")
		with (
			patch.object(service.frappe, "session", service.frappe._dict(user="buyer")),
			patch.object(service.frappe.utils, "now_datetime", return_value="2026-10-15 12:00:00"),
		):
			plan = service._rechecked_adoption(doc, source, "已核对原申请组织变化")
		self.assertEqual(plan["scope_rechecked_by"], "buyer")
		self.assertEqual(plan["previous_scope"], old_scope)
		self.assertEqual(plan["items"], [dict(item_code="OLD")])
		changed = {**source, "department": "Changed organization"}
		self.assertEqual(service._version(source, {}), service._version(changed, {}))
		self.assertNotEqual(
			service._version(source, {}, service._recheck_plan(doc, source)),
			service._version(changed, {}, service._recheck_plan(doc, changed)),
		)

	def test_ineligible_sync_outcomes_name_the_actual_approval_blocker(self):
		service = self.runtime._service()
		for source, label in (
			(dict(status="RUNNING"), "审批中"),
			(dict(status="TERMINATED"), "终止"),
			(dict(status="COMPLETED", result="refuse"), "拒绝"),
			(dict(deleted_at="2026-10-15"), "撤销"),
			(dict(status="COMPLETED", result="agree"), "来源待核对"),
		):
			with self.subTest(source=source):
				self.assertIn(label, service._approval_pending_reason(source))
				self.assertIn("不创建物料", service._approval_pending_reason(source))


if __name__ == "__main__":
	unittest.main()
