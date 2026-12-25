"""Native boundary tests: source evidence must not bypass purchase permissions."""

import json
import unittest
from contextlib import contextmanager, nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import DEFAULT, MagicMock, Mock, patch

import frappe

from deeplinkerp_branding.services import purchase_payment_service
from deeplinkerp_branding.services import purchase_source_service as service

try:
	from deeplinkerp_branding.services import purchase_cashier_http as cashier_transport
except ImportError:
	from deeplinkerp_branding.services import operating_expenses as cashier_transport


@contextmanager
def purchase_field_access(header=("supplier",), rows=(), *, write=False):
	"""Native field grants for the site-free detail projection."""
	grants = {"Purchase Order": header, "Purchase Order Item": rows}
	native_meta = frappe.get_meta
	meta = SimpleNamespace(fields=[], get_permlevel_access=lambda **kwargs: [0])

	def permitted(dt, *, permission_type, parenttype=None):
		return grants[dt] if permission_type == "read" or write else ()

	with (
		patch.object(frappe, "flags", frappe._dict(mute_messages=False)),
		patch.object(frappe, "get_meta", side_effect=lambda dt: meta if dt in grants else native_meta(dt)),
		patch.object(purchase_payment_service, "get_permitted_fields", side_effect=permitted),
		patch.object(service, "get_permitted_fields", side_effect=permitted),
	):
		yield


class PurchaseSourceServiceTests(unittest.TestCase):
	def setUp(self):
		# These boundary tests run both with an initialized native site and in
		# CI's site-free pytest process. Do not depend on thread-local DB/flags.
		self.enterContext(patch("frappe.translate.get_all_translations", return_value={}))
		self.db = Mock()
		self.db.get_value.return_value = None
		self.reverse_orders = {}
		self.db.exists.side_effect = self.db_exists

		# These existing source contract tests own an in-memory DB/order. Real
		# physical leases and native _bind writes are covered by NativeAtomic.
		for method in ("execution", "initialize", "document_boundary"):
			guard = patch(
				"deeplinkerp_branding.services.purchase_repost_boundary." + method,
				return_value=nullcontext() if method != "initialize" else None,
			)
			guard.start()
			self.addCleanup(guard.stop)
		self.db_patch = patch.object(frappe, "db", self.db)
		self.db_patch.start()
		self.addCleanup(self.db_patch.stop)

		def throw(message, exc=frappe.ValidationError, **kwargs):
			raise exc(message)

		self.throw_patch = patch.object(frappe, "throw", side_effect=throw)
		self.throw_patch.start()
		self.addCleanup(self.throw_patch.stop)
		date_patch = patch.object(frappe.utils, "nowdate", return_value="2026-10-06")
		date_patch.start()
		self.addCleanup(date_patch.stop)
		datetime_patch = patch.object(frappe.utils, "now_datetime", return_value="2026-10-07 10:00:00")
		datetime_patch.start()
		self.addCleanup(datetime_patch.stop)
		session_patch = patch.object(frappe, "session", frappe._dict(user="Administrator"))
		session_patch.start()
		self.addCleanup(session_patch.stop)
		self.source = dict(
			version="source-v1",
			eligible=True,
			currency="CNY",
			items=[dict(item_code="I", qty="2", uom="个", amount="100")],
			issues=[],
		)
		self.doc = frappe._dict(
			name="OA",
			target_company="China",
			purchase_order=None,
			custom_purchase_source_json=json.dumps(self.source),
			custom_cashier_payment_evidence="{}",
		)

	def test_inline_items_are_archived_rows_without_draft_or_payment_data(self):
		self.doc.modified = "v1"
		source = {
			**self.source,
			"apply_date": "2026-10-07",
			"status": "RUNNING",
			"result": "",
			"eligible": False,
			"items": [
				{"item_code": "I", "qty": 0, "specification": "A", "amount": 70},
				{"item_code": "I", "qty": 2, "specification": "B"},
			],
			"processors": "historical free text",
			"description": "private",
		}
		self.doc.custom_purchase_source_json = json.dumps(source)
		with (
			patch.object(service, "_source", return_value=self.doc) as checked,
			patch.object(service, "list_item_access", return_value=(True, True)),
			patch(
				"deeplinkerp_branding.services.purchase_payment_service.can_read_fields", return_value=False
			),
			patch.object(service, "_working_state", side_effect=AssertionError("not an editor")),
			patch.object(service, "_fresh_source", side_effect=AssertionError("no network")),
		):
			value = service.get_purchase_source_detail("OA", items_only=1)
			checked.assert_called_once_with("OA", item_access=(True, True))
			self.assertEqual(
				[(row["specification"], row["qty"]) for row in value["items"]], [("A", 0), ("B", 2)]
			)
			self.assertNotIn("amount", value["items"][0])
			self.assertIsNone(value["description"])
			self.assertTrue(value["notice"])
			self.assertEqual(value["header"]["source_version"], "source-v1")
			source["processors"] = [{"qty": "2", "uom": "Horas", "processing_materials": "Molde"}]
			self.doc.custom_purchase_source_json = json.dumps(source)
			with patch.object(frappe, "get_meta") as meta:
				meta.return_value.has_field.return_value = False
				items = service.get_purchase_source_detail("OA", items_only=1)["items"]
			self.assertEqual(items[-1]["uom"], "Horas")
			self.reverse_orders["linked"] = self.doc.name
			with self.assertRaises(frappe.ValidationError):
				service.get_purchase_source_detail("OA", items_only=1)

	def db_exists(self, doctype, filters=None, **kwargs):
		if (
			doctype == "Purchase Order"
			and isinstance(filters, dict)
			and "custom_oa_purchase_expense" in filters
		):
			matching = [
				name
				for name, source in self.reverse_orders.items()
				if source == filters["custom_oa_purchase_expense"]
			]
			name = filters.get("name")
			if isinstance(name, str):
				return name if name in matching else None
			if name is not None:
				op, other = name
				self.assertEqual(op, "!=")
				matching = [order for order in matching if order != other]
			return next(iter(matching), None)
		if doctype == "DLP Sourcing Request":
			return None
		return DEFAULT

	def test_unbound_cache_rejects_old_write_routes_without_touching_orders_or_working_data(self):
		self.source.update(
			status="COMPLETED",
			result="agree",
			apply_date="2026-10-07",
			schedule_date="2026-10-08",
			purchasing_company="China",
			supplier="Supplier",
			requested_amount="100",
		)
		self.doc[service.SOURCE_FIELD] = json.dumps(self.source)
		working = {"revision": "r1", "data": {"header": {"supplier": "Archived supplier"}}}
		self.doc[service.source_rules.ADOPTION_FIELD] = json.dumps({"working": working})
		self.doc.check_permission = Mock()
		version = service._version(self.source, {})
		rows = [{"item_code": "I", "qty": 2, "uom": "个", "rate": 50}]
		with (
			patch.object(frappe, "get_doc", return_value=self.doc) as read,
			patch.object(service, "_source_read_fields"),
			patch.object(service, "initialize"),
			patch.object(service, "_fresh_source") as fresh,
			patch.object(frappe, "new_doc") as new,
		):

			def create():
				return service.create_purchase_order_from_source(
					"OA", version, "China", "Supplier", "CNY", "2026-10-08", rows, working_revision="r1"
				)

			for label, action in (
				("create", create),
				("legacy URL", lambda: service.legacy_create_purchase_order("OA", "Supplier")),
				(
					"save",
					lambda: service.save_purchase_working_draft(
						"OA", json.dumps({"header": {"supplier": "Supplier"}}), "r1", self.source["version"]
					),
				),
				(
					"unrelated PO",
					lambda: service.associate_purchase_order(
						"OA", "PO-unrelated", version, working_revision="r1"
					),
				),
			):
				with (
					self.subTest(label=label),
					self.assertRaisesRegex(frappe.ValidationError, "采购需求.*选定供应商.*采购经理审批"),
				):
					action()
			self.reverse_orders["PO-history"] = self.doc.name
			with self.assertRaisesRegex(frappe.ValidationError, "采购需求.*采购经理审批"):
				create()
		self.assertTrue(all(call.args == (service.DOCTYPE, "OA") for call in read.call_args_list))
		self.assertEqual(service._working_state(self.doc), working)
		fresh.assert_not_called()
		new.assert_not_called()
		self.db.set_value.assert_not_called()
		self.db.commit.assert_not_called()

	def test_retired_source_commands_still_require_current_source_access(self):
		self.doc.check_permission = Mock(side_effect=frappe.PermissionError("OA denied"))
		with (
			patch.object(frappe, "get_doc", return_value=self.doc),
			patch.object(service, "initialize"),
			patch.object(frappe, "new_doc") as new,
		):
			for permission, action, args in (
				("read", service.save_purchase_working_draft, ("OA", "{}", "rev", "v")),
				(
					"write",
					service.create_purchase_order_from_source,
					("OA", "v", "China", "Supplier", "CNY", "2026-10-08", []),
				),
				("write", service.associate_purchase_order, ("OA", "PO-unrelated", "v")),
			):
				with self.subTest(action=action.__name__), self.assertRaises(frappe.PermissionError):
					action(*args)
				self.doc.check_permission.assert_called_once_with(permission)
				self.doc.check_permission.reset_mock()
		new.assert_not_called()
		self.db.set_value.assert_not_called()

	def test_legacy_draft_cannot_submit_under_wrong_approval_company(self):
		self.db.get_value.return_value = self.doc.custom_purchase_source_json
		order = frappe._dict(company="Default", supplier="Vendor", custom_oa_purchase_expense="OA")
		doc = frappe._dict(target_company="Default", custom_purchase_bound_version="source-v1")
		source = {
			**self.source,
			service.contract.PURCHASING_SUBJECT_FIELD: {"value": "Amigo", "status": "unique"},
		}
		with (
			patch.object(frappe, "get_meta", return_value=Mock()),
			patch.object(service, "_source", return_value=doc),
			patch.object(service, "_fresh_source", return_value=(source, {})),
			patch.object(service, "_role_candidate", return_value={"value": "Amigo", "status": "unique"}),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "采购公司不一致"):
				service.validate_source_before_submit(order)
			order.company = doc.target_company = "Amigo"
			service.validate_source_before_submit(order)

	def test_reverse_only_link_checks_audited_company_without_raw_subject(self):
		self.db.get_value.return_value = self.doc.custom_purchase_source_json
		order = frappe._dict(name="PO-1", company="Default", supplier="Vendor")
		doc = frappe._dict(target_company="Default", custom_purchase_bound_version="source-v1")
		with (
			patch.object(frappe, "get_meta", return_value=Mock()),
			patch.object(frappe, "get_all", return_value=["OA"]),
			patch.object(service, "_source", return_value=doc) as read_source,
			patch.object(service, "_fresh_source", return_value=(self.source, {})),
			patch.object(service.source_rules, "reviewed_subsidiary", return_value="Amigo"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "采购公司不一致"):
				service.validate_source_before_submit(order)
			read_source.assert_called_once_with("OA")

	@contextmanager
	def historical_order(
		self,
		*,
		company="China",
		project="",
		reverse=True,
		candidates=None,
		project_company="China",
		active="Yes",
		project_fields=("company", "is_active"),
		allowed_companies=(),
	):
		order = SimpleNamespace(
			name="PO-history",
			company=company,
			currency="CNY",
			project=project,
			docstatus=0,
			status="Draft",
			custom_oa_purchase_expense=self.doc.name if reverse else None,
			items=[frappe._dict(item_code="I", qty=2, uom="个", rate=50)],
			check_permission=Mock(),
			save=Mock(),
			meta=Mock(has_field=lambda field: field == "custom_oa_purchase_expense"),
		)
		order.get = lambda key, default=None: getattr(order, key, default)
		if reverse:
			self.reverse_orders[order.name] = self.doc.name
		self.doc.check_permission = Mock()
		self.doc.add_comment = Mock()

		def read(dt, name, **kwargs):
			if dt == service.DOCTYPE and name == self.doc.name:
				return self.doc
			if dt == "Purchase Order" and name == order.name:
				return order
			if dt == "Company":
				return frappe._dict(name=name, check_permission=Mock())
			if dt == "Project":
				return frappe._dict(
					name=name, company=project_company, is_active=active, check_permission=Mock()
				)
			self.fail(f"Unexpected native read: {dt} {name}")

		def meta(dt):
			return SimpleNamespace(
				has_field=lambda f: dt != "Project" or f in project_fields,
				fields=[],
				get_permlevel_access=lambda **kw: [0],
			)

		grants = {
			"Purchase Order": {"custom_oa_purchase_expense"},
			service.DOCTYPE: {
				"purchase_order",
				"target_company",
				service.BENEFICIARY_FIELD,
				service.PROJECT_FIELD,
			},
		}
		with (
			patch.object(frappe, "get_doc", side_effect=read),
			patch.object(frappe, "get_meta", side_effect=meta),
			patch.object(frappe, "get_list", side_effect=lambda dt, **kw: (candidates or {}).get(dt, [])),
			patch(
				"frappe.permissions.get_user_permissions",
				return_value={"Company": [frappe._dict(doc=c) for c in allowed_companies]},
			),
			patch.object(service, "get_permitted_fields", side_effect=lambda dt, **kw: grants[dt]),
			patch.object(service, "initialize"),
			patch.object(service, "_source_read_fields"),
			patch.object(service, "_fresh_source", return_value=(self.source, {})),
		):
			yield order

	def recheck(self, order, **kwargs):
		return service.associate_purchase_order(
			self.doc.name, order.name, service._version(self.source, {}), **kwargs
		)

	def test_recheck_rejects_parallel_order_for_adopted_demand(self):
		with self.historical_order() as order:
			self.db.get_value.return_value = '{"oa_handoff":{"shipment":"WL-test"}}'
			with self.assertRaisesRegex(frappe.ValidationError, "Continue this DingTalk"):
				self.recheck(order)
			order.save.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_another_forward_or_reverse_link_stops_recheck_before_source_refresh(self):
		for direction, reason in (("forward", "来源已关联"), ("reverse", "已有采购订单反向关联")):
			with self.subTest(direction=direction), self.historical_order(reverse=False) as order:
				self.doc.purchase_order = "PO-other" if direction == "forward" else None
				if direction == "reverse":
					self.reverse_orders["PO-other"] = self.doc.name
				with (
					patch.object(service, "_fresh_source") as reread,
					self.assertRaisesRegex(frappe.ValidationError, reason),
				):
					self.recheck(order)
				reread.assert_not_called()
				order.save.assert_not_called()
				self.db.set_value.assert_not_called()

	def test_historical_recheck_checks_current_evidence_and_approval_before_binding(self):
		with self.historical_order() as order:
			for eligible, token, reason in (
				(True, service._version(self.source, {"version": "previous-payment"}), "付款证据已变化"),
				(False, service._version(self.source, {}), "未审批通过"),
			):
				self.source["eligible"] = eligible
				with self.subTest(eligible=eligible), self.assertRaisesRegex(frappe.ValidationError, reason):
					service.associate_purchase_order(self.doc.name, order.name, token)
			order.save.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_reverse_only_imported_buyer_proposal_requires_audited_reason_for_correction(self):
		self.doc.backfill_imported = 1
		with self.historical_order(company="Mexico") as order:
			with self.assertRaisesRegex(frappe.ValidationError, "说明"):
				self.recheck(order)
			self.db.set_value.assert_not_called()
			result = self.recheck(order, correction_reason="核对订单公司为 Mexico")
			self.assertEqual(result, {"doctype": "Purchase Order", "name": order.name})
			written = self.db.set_value.call_args.args[2]
			self.assertEqual((written["target_company"], written["purchase_order"]), ("Mexico", order.name))
			self.assertEqual(written[service.CONFIRMED_FIELD], 1)
			self.doc.add_comment.assert_called_once_with("Comment", "采购来源人工核对：核对订单公司为 Mexico")
			order.check_permission.assert_any_call("write")
			order.save.assert_not_called()

	def test_nonimported_or_manually_confirmed_buyer_cannot_be_overridden_on_recheck(self):
		with self.historical_order(company="Mexico") as order:
			for imported, confirmed in ((0, 0), (1, 1)):
				self.doc.backfill_imported, self.doc[service.CONFIRMED_FIELD] = imported, confirmed
				with (
					self.subTest(imported=imported),
					self.assertRaisesRegex(frappe.ValidationError, "公司.*不一致"),
				):
					self.recheck(order, correction_reason="申请组织变化")
			self.doc.add_comment.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_unique_beneficiary_does_not_replace_purchaser_or_existing_native_project(self):
		self.doc.purchase_order = "PO-history"
		self.source.update(beneficiary_company="Mexico Factory", project="Raw project")
		matches = {"Company": [{"name": "Factory"}], "Project": [{"name": "SOURCE-PROJECT"}]}
		with self.historical_order(project="NATIVE-PROJECT", candidates=matches) as order:
			projection = service._role_projection(self.doc, self.source)
			self.assertEqual(projection["beneficiary_company_candidate"], "Factory")
			self.assertEqual(projection["project_candidate"], "SOURCE-PROJECT")
			self.recheck(order)
			written = self.db.set_value.call_args.args[2]
			self.assertEqual(
				(
					written["target_company"],
					written[service.BENEFICIARY_FIELD],
					written[service.PROJECT_FIELD],
				),
				("China", "Factory", "NATIVE-PROJECT"),
			)
			order.save.assert_not_called()

	def test_ambiguous_source_roles_require_verified_beneficiary_and_preserve_native_blank_project(self):
		self.source.update(beneficiary_company_status="ambiguous", project_status="ambiguous")
		with self.historical_order() as order:
			projection = service._role_projection(self.doc, self.source)
			self.assertEqual(projection["project_status"], "ambiguous")
			self.assertIsNone(projection["project_candidate"])
			self.assertIn("不唯一", "；".join(projection["role_warnings"]))
			with self.assertRaisesRegex(frappe.ValidationError, "明确选择已有受益公司"):
				self.recheck(order)
			self.db.set_value.assert_not_called()
			self.recheck(order, beneficiary_company="Factory")
			written = self.db.set_value.call_args.args[2]
			self.assertEqual(
				(written[service.BENEFICIARY_FIELD], written[service.PROJECT_FIELD]), ("Factory", "")
			)

	def test_company_display_name_multiple_matches_never_select_arbitrary_beneficiary(self):
		self.source.update(beneficiary_company="Mexico", beneficiary_company_status="unique")
		with self.historical_order(candidates={"Company": [{"name": "A"}, {"name": "B"}]}) as order:
			with self.assertRaisesRegex(frappe.ValidationError, "明确选择已有受益公司"):
				self.recheck(order)
		self.db.set_value.assert_not_called()

	def test_project_candidates_and_existing_order_projects_require_active_matching_company(self):
		self.doc.purchase_order = "PO-history"
		self.source.update(project="Source molds", project_status="unique")
		for fields, company, active in (
			({"is_active"}, "China", "Yes"),
			({"company"}, "China", "Yes"),
			({"company", "is_active"}, None, "Yes"),
			({"company", "is_active"}, "", "Yes"),
			({"company", "is_active"}, "Mexico", "Yes"),
			({"company", "is_active"}, "China", "No"),
			({"company", "is_active"}, "China", None),
		):
			with (
				self.subTest(fields=fields, company=company, active=active),
				self.historical_order(
					project="PROJECT",
					project_company=company,
					active=active,
					project_fields=fields,
					candidates={"Project": [{"name": "PROJECT"}]},
				) as order,
			):
				projection = service._role_projection(self.doc, self.source)
				self.assertIsNone(projection["project_candidate"])
				self.assertEqual(projection["project_status"], "incompatible")
				with self.assertRaisesRegex(frappe.ValidationError, "项目.*公司"):
					self.recheck(order, project="PROJECT")
				self.db.set_value.assert_not_called()
				order.save.assert_not_called()

	def test_inactive_source_project_projection_warns_without_filling_native_project(self):
		self.doc.has_permission = lambda permission: True
		self.doc.purchase_order = "PO"
		raw = {
			**self.source,
			"oa_identity": {"process_instance_id": "instance"},
			"project": "Inactive molds",
			"project_status": "unique",
		}
		self.doc.custom_purchase_source_json = json.dumps(raw)
		from deeplinkerp_branding.services import unified_purchase_service

		def native(dt, name, *args):
			return frappe._dict(name=name, company="China" if dt == "Project" else None, is_active="No")

		with (
			patch.object(service, "_source", return_value=self.doc),
			patch.object(unified_purchase_service, "cashier_evidence_readable", return_value=False),
			patch.object(frappe, "has_permission", return_value=True),
			patch.object(frappe, "get_list", return_value=[frappe._dict(name="INACTIVE-PROJECT")]),
			patch.object(frappe, "get_meta", return_value=Mock(has_field=lambda _: True)),
			patch.object(service, "_native", side_effect=native),
			purchase_field_access(),
		):
			payload = service.get_purchase_source_detail("OA")
		self.assertIsNone(payload.get("project_candidate"))
		self.assertEqual(payload.get("project_status"), "incompatible")
		self.assertIn("启用", "；".join(payload.get("role_warnings") or []))
		self.assertEqual(payload["source"]["project"], "Inactive molds")

	def test_explicit_role_selection_obeys_native_company_permission(self):
		with self.historical_order(allowed_companies=["China"]) as order:
			with self.assertRaises(frappe.PermissionError):
				self.recheck(order, beneficiary_company="DENIED")
			order.save.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_empty_native_project_clears_old_verified_project_without_adopting_source_hint(self):
		self.doc[service.PROJECT_FIELD] = "OLD-PROJECT"
		self.source.update(project="Source hint", project_status="unique")
		with self.historical_order(candidates={"Project": [{"name": "SOURCE-PROJECT"}]}) as order:
			self.recheck(order, project="")
			self.assertEqual(self.db.set_value.call_args.args[2][service.PROJECT_FIELD], "")
			self.assertEqual(order.project, "")

	def test_explicit_role_controls_reject_non_string_values_before_any_binding(self):
		with self.historical_order() as order:
			for role in ("beneficiary_company", "project"):
				for value in (0, [], {}):
					with (
						self.subTest(role=role, value=value),
						self.assertRaisesRegex(frappe.ValidationError, "公司|项目"),
					):
						self.recheck(order, **{role: value})
			order.save.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_forward_only_historical_order_can_restore_its_reverse_link_without_changing_project(self):
		self.doc.purchase_order = "PO-history"
		with self.historical_order(project="NATIVE-PROJECT", reverse=False) as order:
			result = self.recheck(order, beneficiary_company="Factory", project="NATIVE-PROJECT")
			self.assertEqual(result["name"], order.name)
			self.assertEqual(
				(order.custom_oa_purchase_expense, order.project), (self.doc.name, "NATIVE-PROJECT")
			)
			order.save.assert_called_once_with()
			written = self.db.set_value.call_args.args[2]
			self.assertEqual(
				(written[service.BENEFICIARY_FIELD], written[service.PROJECT_FIELD]),
				("Factory", "NATIVE-PROJECT"),
			)
			self.db.commit.assert_not_called()

	def test_association_rejects_explicit_project_change_before_any_binding(self):
		with self.historical_order(project="NATIVE-PROJECT") as order:
			with self.assertRaisesRegex(frappe.ValidationError, "已有采购订单.*项目"):
				self.recheck(order, project="DIFFERENT-PROJECT")
			self.db.set_value.assert_not_called()
			order.save.assert_not_called()

	def test_existing_link_is_idempotent_not_second_order(self):
		self.doc.purchase_order = "PO-history"
		args = ("OA", "old-token", "China", "Supplier", "CNY", "2026-10-08", [])
		with self.historical_order() as order, patch.object(frappe, "new_doc") as new:
			self.assertEqual(
				service.create_purchase_order_from_source(*args),
				{"name": order.name, "doctype": "Purchase Order"},
			)
			order.check_permission.assert_called_once_with("read")
			order.check_permission.side_effect = frappe.PermissionError("Order read revoked")
			with self.assertRaises(frappe.PermissionError):
				service.create_purchase_order_from_source(*args)
			order.save.assert_not_called()
			new.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_historical_paid_evidence_requires_explicit_reconciliation(self):
		self.assertTrue(
			service.cashier_payment_reason({"paid_amount": "20", "payment_evidence_status": "recorded"}, None)
		)
		self.assertTrue(
			service.cashier_payment_reason({"paid_amount": None, "payment_evidence_status": "unknown"}, None)
		)
		self.assertFalse(
			service.cashier_payment_reason({"paid_amount": "0", "payment_evidence_status": "recorded"}, None)
		)
		self.assertFalse(
			service.cashier_payment_reason(
				{"paid_amount": "20", "payment_evidence_status": "recorded"}, {"verified": True}
			)
		)

	def test_zero_document_sync_replay_rechecks_source_acl_and_current_version(self):
		receipt = {
			"documents": [],
			"result": {"pending": 1},
			"acknowledgements": [{"name": "OA", "version": "old", "purchase_order": None}],
		}
		with patch.object(service, "_source", side_effect=frappe.PermissionError("current source ACL")):
			with self.assertRaises(frappe.PermissionError):
				service._sync_replay(receipt)
		with patch.object(service, "_source", return_value=self.doc):
			with self.assertRaisesRegex(frappe.ValidationError, "已变化"):
				service._sync_replay(receipt)

	def test_historical_creation_receipt_reads_existing_order_and_rejects_changed_evidence_or_acl(self):
		from deeplinkerp_branding.services.purchase_consistency import artifact_evidence

		self.doc.purchase_order = "PO-history"
		self.db.get_values.return_value = []
		with self.historical_order() as order, patch.object(frappe, "has_permission", return_value=True):
			order.doctype, order.modified = "Purchase Order", "2026-10-07 10:00:00"
			order.as_dict = lambda: {"name": order.name, "company": order.company, "items": order.items}
			ref = {"doctype": order.doctype, "name": order.name}
			# This is a receipt saved before the policy change, not a request to create an order now.
			receipt = {
				"result": {"created": 1, "new_items": 0},
				"documents": [ref],
				"artifacts": [
					{
						**ref,
						"permission": "write",
						"docstatus": 0,
						"modified": order.modified,
						"evidence": artifact_evidence(order),
					}
				],
				"acknowledgements": [
					{
						"name": self.doc.name,
						"version": service._version(self.source, {}),
						"purchase_order": order.name,
					}
				],
			}
			self.assertEqual(
				service._sync_replay(receipt),
				{"created": 1, "new_items": 0, "documents": [ref], "reused": True},
			)
			order.check_permission.assert_called_with("read")
			with (
				patch.object(frappe, "has_permission", return_value=False),
				self.assertRaises(frappe.PermissionError),
			):
				service._sync_replay(receipt)
			order.items[0].qty = 3
			with self.assertRaises(frappe.ValidationError) as changed:
				service._sync_replay(receipt)
			self.assertEqual(changed.exception.purchase_error_id, "replay_evidence_changed")
			order.save.assert_not_called()
			self.db.set_value.assert_not_called()

	def test_cashier_snapshot_accepts_equivalent_timezone_serializations(self):
		from deeplinkerp_branding.services import operating_expenses

		until = "2026-10-06T09:00:00.123456+00:00"
		for returned in ("2026-10-06T09:00:00.123456Z", "2026-10-06T17:00:00.123456+08:00"):
			with (
				self.subTest(returned=returned),
				patch.object(
					cashier_transport,
					"_request",
					return_value={
						"until": returned,
						"items": [{"source_id": "purchase-1"}],
						"end": True,
					},
				) as request,
			):
				self.assertEqual(service._cashier_snapshot(until), [{"source_id": "purchase-1"}])
				self.assertEqual(request.call_args.args[1]["until"], until)
		self.db.commit.assert_not_called()

	def test_cashier_snapshot_rejects_different_or_unverifiable_instant(self):
		from deeplinkerp_branding.services import operating_expenses

		until = "2026-10-06T09:00:00.123456+00:00"
		for returned in ("2026-10-06T09:00:00.123457Z", "2026-10-06T09:00:00.123456", "invalid", None):
			with (
				self.subTest(returned=returned),
				patch.object(
					cashier_transport,
					"_request",
					return_value={
						"until": returned,
						"items": [],
						"end": True,
					},
				),
			):
				with self.assertRaisesRegex(frappe.ValidationError, "快照时间不符"):
					service._cashier_snapshot(until)
		self.db.commit.assert_not_called()

	def test_source_refresh_does_not_overwrite_manual_fields(self):
		incoming = {
			**self.source,
			"source_id": "oa:test",
			"oa_identity": {"corp_id": "corp", "process_instance_id": "instance"},
			"status": "COMPLETED",
			"result": "agree",
		}
		self.doc.items = [{"qty": 99}]
		self.doc.target_company = "Manual Company"
		with (
			patch.object(service, "_cached_doc", return_value=self.doc),
			patch.object(frappe.db, "set_value") as save,
		):
			service._cache_source(incoming, {}, "Suggested Company")
			values = save.call_args.args[2]
			self.assertNotIn("items", values)
			self.assertNotIn("target_company", values)
			self.assertNotIn("payment_amount", values)
			self.assertNotIn("purchase_order", values)
			for field in (
				"custom_purchase_beneficiary_company",
				"custom_purchase_project",
				"custom_purchase_company_confirmed",
				"custom_purchase_company_confirmed_by",
				"custom_purchase_company_confirmed_on",
			):
				self.assertNotIn(field, values)

	def test_service_subject_refresh_keeps_order_binding_but_refreshes_review_token(self):
		row = {
			"corp_id": "corp",
			"process_instance_id": "instance",
			"process_code": service.contract.PROCESS_CODES[0],
			"create_time": "2026-11-25T02:00:00+00:00",
			"status": "COMPLETED",
			"result": "agree",
			"form_component_values": [{"name": "执行地区", "value": "墨西哥"}],
		}
		before = service.contract.normalize(row)
		row["form_component_values"].append({"name": "服务主体Cliente", "value": "YW MOLDES MX/生产计划"})
		first = service.contract.normalize(row)
		row["form_component_values"][-1]["value"] = "UV IMPRESION MX/印刷"
		second = service.contract.normalize(row)
		self.assertEqual(before["version"], first["version"])
		self.assertEqual(first["version"], second["version"])
		old_review = service._version(before, {})
		self.assertNotEqual(old_review, service._version(first, {}))
		self.assertNotEqual(service._version(first, {}), service._version(second, {}))
		with self.assertRaises(frappe.ValidationError):
			service._assert_current(first, {}, old_review)

		self.doc.custom_purchase_bound_version = before["version"]
		self.doc.purchase_order = "PO-1"
		self.doc.custom_purchase_beneficiary_company = "Manual Factory"
		with patch.object(service, "_cached_doc", return_value=self.doc):
			service._cache_source(first, {})
		values = self.db.set_value.call_args.args[2]
		self.assertEqual(values["source_stale"], 0)
		self.assertNotIn("custom_purchase_beneficiary_company", values)
		self.assertEqual(json.loads(values[service.SOURCE_FIELD])["beneficiary_company"], "YW MOLDES")

	def test_new_cache_keeps_applicant_company_as_hint_without_order_or_buyer_confirmation(self):
		incoming = {
			**self.source,
			"source_id": "oa:test",
			"oa_identity": {"corp_id": "corp", "process_instance_id": "instance"},
			"process_instance_id": "instance",
			"process_code": "purchase",
			"apply_date": "2026-10-07",
			"status": "COMPLETED",
			"beneficiary_company": "Mexico Factory",
			"project": "Raw factory project",
		}
		doc = Mock()
		doc.name = "cache"
		doc.get.return_value = None
		with (
			patch.object(service, "_cached_doc", return_value=None),
			patch.object(frappe, "new_doc", return_value=doc) as new,
		):
			service._cache_source(incoming, {}, "China Applicant Proposal")
		values = doc.update.call_args.args[0]
		self.assertFalse(values.get("target_company"))
		self.assertEqual(values.get("custom_purchase_company_proposal"), "China Applicant Proposal")
		self.assertFalse(values.get("custom_purchase_company_confirmed"))
		self.assertFalse(values.get("purchase_order"))
		self.assertFalse(values.get("custom_purchase_beneficiary_company"))
		self.assertEqual(json.loads(values[service.SOURCE_FIELD])["beneficiary_company"], "Mexico Factory")
		new.assert_called_once_with(service.DOCTYPE)
		self.db.commit.assert_not_called()

	@contextmanager
	def cached_sync(self, source, evidence):
		from deeplinkerp_branding.services import procurement_sourcing_record as records
		from deeplinkerp_branding.services import purchase_operation

		self.doc[service.SOURCE_FIELD] = json.dumps(source)
		self.doc[service.EVIDENCE_FIELD] = json.dumps(evidence)
		self.doc.check_permission = Mock()
		# The native storage boundary assigns the request name; routing, line selection,
		# source acknowledgements and the serialized request are produced by the services.
		docs = {(service.DOCTYPE, self.doc.name): self.doc}
		key = records.key_for("OA", self.doc.name)
		request = frappe._dict(name=key, is_new=lambda: (records.REQUEST, key) not in docs)
		request.save = Mock(
			side_effect=lambda **kw: docs.update({(records.REQUEST, request.request_key): request})
		)

		def exists(dt, filters, **kw):
			if dt == "DocType":
				return filters == service.DOCTYPE
			if dt == records.REQUEST:
				return filters if (dt, filters) in docs else None
			return self.db_exists(dt, filters, **kw)

		with (
			patch.object(frappe, "local", frappe._dict(site="qa-source")),
			patch.object(frappe, "cache", Mock(lock=Mock(return_value=nullcontext()))),
			patch.object(frappe, "get_meta", return_value=Mock(has_field=lambda field: True)),
			patch.object(frappe, "get_doc", side_effect=lambda dt, name, **kw: docs[(dt, name)]),
			patch.object(frappe, "new_doc", side_effect={records.REQUEST: request}.__getitem__) as new,
			patch.object(self.db, "exists", side_effect=exists, return_value=None),
			patch.object(
				self.db,
				"get_value",
				side_effect=lambda dt, name, field, **kw: docs.get((dt, name), {}).get(field),
			),
			patch.object(service, "_cached_doc", return_value=self.doc),
			patch.object(service, "initialize"),
			patch.object(service, "_source_read_fields"),
			patch.object(service, "_read_sync_snapshot", return_value=([(source, evidence, None)], 1)),
			patch.object(service, "_cashier_snapshot", return_value=[]),
			patch.object(service, "_fresh_source", return_value=(source, evidence)),
			patch.object(purchase_operation, "current", return_value={}),
			patch.object(records, "now", return_value="2026-10-07 10:00:00"),
		):
			yield request, new

	def test_sync_and_selected_backfill_route_approved_cache_to_sourcing_without_items_or_orders(self):
		source = {
			**self.source,
			"source_id": "source-1",
			"status": "COMPLETED",
			"result": "agree",
			"apply_date": "2026-07-01",
			"requested_amount": "950",
			"business_id": "APP-123",
		}
		evidence = {"version": "proof", "paid_amount": "75"}
		with self.cached_sync(source, evidence) as (request, new):
			first = service.sync_purchase_sources("qa-source-routing-1")
			second = service.backfill_purchase_source_drafts(["OA"], "qa-source-routing-2")
			for result in (first, second):
				self.assertEqual((result["created"], result["new_items"], result["documents"]), (0, 0, []))
				self.assertEqual((result["count"], result["sourcing_requests"], result["pending"]), (1, 1, 0))
				(outcome,) = result["outcomes"]
				self.assertEqual(
					(outcome["status"], outcome["sourcing_request"], outcome["purchase_order"]),
					("sourcing", request.request_key, None),
				)
				self.assertIn("采购经理审批", outcome["reason"])
				self.assertEqual(result["acknowledgements"][0]["version"], service._version(source, evidence))
			self.assertEqual(request.status, "Sourcing")
			state = json.loads(request.payload)
			self.assertEqual(
				(state["source_ref"]["business_id"], state["requested_amount"]), ("APP-123", 950)
			)
			(line,) = state["lines"]
			self.assertEqual(
				(line["source"]["item_code"], line["qty"], line["rate"], line["selected_offer"]),
				("I", 2, None, None),
			)
			self.assertEqual(state["offers"], [])
			self.assertNotIn("decision", state)
			self.assertEqual([a["action"] for a in state["audit"]], ["Source admitted"])
			request.save.assert_called_once()
			new.assert_called_once_with("DLP Sourcing Request")
			self.assertTrue(
				all(
					call.args[:2] == (service.DOCTYPE, self.doc.name)
					for call in self.db.set_value.call_args_list
				)
			)
			self.db.commit.assert_not_called()

	def test_sync_keeps_pre_window_sources_and_historical_orders_out_of_sourcing(self):
		source = {**self.source, "source_id": "source-1", "status": "COMPLETED", "result": "agree"}
		with self.cached_sync({**source, "apply_date": "2026-06-30"}, {}) as (_, new):
			result = service.sync_purchase_sources("qa-before-intake-window")
			self.assertEqual((result["count"], result["sourcing_requests"], result["outcomes"]), (1, 0, []))
			self.assertEqual(result["acknowledgements"][0]["name"], self.doc.name)
			new.assert_not_called()

		self.doc.purchase_order = "PO-history"
		self.doc[service.BOUND_FIELD] = "old-version"
		with (
			self.cached_sync({**source, "apply_date": "2026-07-01"}, {}) as (_, new),
			patch.object(service, "_native") as native,
		):
			result = service.sync_purchase_sources("qa-keep-historical-order")
			self.assertEqual(
				(result["already_linked"], result["sourcing_requests"], result["created"]), (1, 0, 0)
			)
			(outcome,) = result["outcomes"]
			self.assertEqual(
				(outcome["status"], outcome["purchase_order"], outcome["sourcing_request"]),
				("linked", "PO-history", None),
			)
			native.assert_any_call("Purchase Order", "PO-history")
			updated = self.db.set_value.call_args.args[2]
			self.assertEqual(updated["source_stale"], 1)
			self.assertNotIn(service.BOUND_FIELD, updated)
			self.assertNotIn("purchase_order", updated)
			new.assert_not_called()

	def test_reverse_only_sync_receipt_rechecks_source_access_before_replaying_outcome(self):
		self.reverse_orders["PO-existing"] = self.doc.name
		source = {
			**self.source,
			"source_id": "source-1",
			"apply_date": "2026-10-07",
			"business_id": "APP-123",
			"status": "COMPLETED",
			"result": "agree",
		}
		with self.cached_sync(source, {}) as (_, new):
			receipt = service.sync_purchase_sources("qa-reverse-only-sync")
			self.assertEqual(
				(receipt["pending"], receipt["sourcing_requests"], receipt["created"]), (1, 0, 0)
			)
			self.assertEqual(receipt["outcomes"][0]["name"], self.doc.name)
			new.assert_not_called()
			self.doc.check_permission.side_effect = frappe.PermissionError("current source ACL")
			with self.assertRaises(frappe.PermissionError):
				service._sync_replay(receipt)

	def test_source_sync_uses_small_pages_without_dropping_or_duplicating_sources(self):
		from deeplinkerp_branding.services import operating_expenses

		rows = [{"source_id": "source-" + str(index)} for index in range(201)]

		def read_page(connection, limit, until, cursor=None, **kwargs):
			start = int(cursor or 0)
			end = min(start + limit, len(rows))
			return rows[start:end], str(end) if end < len(rows) else None

		applicant = {"user_id": "u", "employee_name": "Synthetic"}

		def resolve(path, data):
			return {"items": [{**value, "status": "unknown"} for value in data["applicants"]]}

		with (
			patch.object(frappe, "cache", Mock(lock=Mock(return_value=MagicMock()))),
			patch.object(frappe, "local", SimpleNamespace(site="synthetic-source-test")),
			patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda _: True)),
			patch.object(frappe, "get_all", return_value=[]),
			patch.object(operating_expenses, "_manager"),
			patch.object(
				operating_expenses, "_oa_connection", return_value=SimpleNamespace(_connection=object())
			),
			patch.object(cashier_transport, "_request", side_effect=resolve),
			patch.object(service, "_cashier_snapshot", return_value=[]),
			patch.object(service.oa, "read_page", side_effect=read_page) as read,
			patch.object(service.oa, "resolution_applicant", return_value=applicant),
			patch.object(service.contract, "in_scope", return_value=True),
			patch.object(service, "_normalize", side_effect=lambda row, **kwargs: dict(row)),
			patch.object(service.contract, "payment_evidence", return_value={}),
			patch.object(service, "_cache_source") as save,
			patch.object(service, "_reconcile_cached_sources") as reconcile,
		):
			snapshots, count = service._read_sync_snapshot("2026-10-06T00:00:00Z")
		self.assertEqual(count, 201)
		self.assertEqual(
			[source["source_id"] for source, _, _ in snapshots], [row["source_id"] for row in rows]
		)
		save.assert_not_called()
		self.assertEqual([call.args[1] for call in read.call_args_list], [100, 100, 100])
		self.assertEqual([call.kwargs["cursor"] for call in read.call_args_list], [None, "100", "200"])
		self.assertEqual(reconcile.call_args.args[2], {row["source_id"] for row in rows})
		self.db.commit.assert_not_called()

	def test_last_upstream_page_failure_never_writes_partial_cache(self):
		from deeplinkerp_branding.services import operating_expenses

		row = {
			"corp_id": "corp",
			"process_instance_id": "instance",
			"process_code": service.contract.PROCESS_CODES[0],
			"create_time": "2026-01-01T00:00:00Z",
			"status": "COMPLETED",
			"result": "agree",
			"form_component_values": [{"name": "执行地区", "value": "中国China"}],
		}
		applicant = {"user_id": "u", "employee_name": "Synthetic"}
		with (
			patch.object(frappe, "cache", Mock(lock=Mock(return_value=MagicMock()))),
			patch.object(frappe, "local", SimpleNamespace(site="synthetic-source-test")),
			patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda _: True)),
			patch.object(frappe, "get_all", return_value=[]),
			patch.object(operating_expenses, "_manager"),
			patch.object(
				operating_expenses, "_oa_connection", return_value=SimpleNamespace(_connection=object())
			),
			patch.object(
				cashier_transport, "_request", return_value={"items": [{**applicant, "status": "unknown"}]}
			),
			patch.object(service, "_cashier_snapshot", return_value=[]),
			patch.object(
				service.oa, "read_page", side_effect=[([row], "next"), RuntimeError("late upstream failure")]
			),
			patch.object(service.oa, "resolution_applicant", return_value=applicant),
			patch.object(
				service, "_normalize", side_effect=lambda row, **kw: service.contract.normalize(row, **kw)
			),
			patch.object(service, "_cache_source") as save,
		):
			with self.assertRaisesRegex(RuntimeError, "late upstream failure"):
				service._read_sync_snapshot("2026-10-06T00:00:00Z")
		save.assert_not_called()

	def test_sync_normalizes_once_per_row_and_resolves_company_bridge_once_for_the_run(self):
		from deeplinkerp_branding.services import operating_expenses

		rows = [
			{
				"corp_id": "corp",
				"process_instance_id": str(index),
				"process_code": service.contract.PROCESS_CODES[0],
				"create_time": "2026-01-01T00:00:00Z",
				"status": "COMPLETED",
				"result": "agree",
				"form_component_values": [{"name": "执行地区", "value": "墨西哥Mexico"}],
			}
			for index in range(3)
		]
		applicant = {"user_id": "u", "employee_name": "Synthetic"}

		def resolution(path, data):
			return {
				"items": [
					{**value, "status": "matched", "assigned_department": "拉丁购"}
					for value in data["applicants"]
				]
			}

		with (
			patch.object(frappe, "cache", Mock(lock=Mock(return_value=MagicMock()))),
			patch.object(frappe, "local", SimpleNamespace(site="synthetic-source-test")),
			patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda _: True)),
			patch.object(frappe, "get_all", return_value=["拉丁购国际电子商务（东莞）有限公司"]) as companies,
			patch.object(operating_expenses, "_manager"),
			patch.object(
				operating_expenses, "_oa_connection", return_value=SimpleNamespace(_connection=object())
			),
			patch.object(cashier_transport, "_request", side_effect=resolution),
			patch.object(service, "_cashier_snapshot", return_value=[]),
			patch.object(service.oa, "read_page", return_value=(rows, None)),
			patch.object(service.oa, "resolution_applicant", return_value=applicant),
			patch.object(
				service,
				"_normalize",
				side_effect=lambda row, **kwargs: service.contract.normalize(row, **kwargs),
			),
			patch.object(
				service.contract, "_field_occurrences", wraps=service.contract._field_occurrences
			) as occurrences,
			patch.object(service, "_cache_source") as save,
			patch.object(service, "_reconcile_cached_sources"),
		):
			snapshots, count = service._read_sync_snapshot("2026-10-06T00:00:00Z")
		self.assertEqual(count, 3)
		self.assertEqual(occurrences.call_count, 3)
		companies.assert_called_once()
		self.assertEqual(companies.call_args.args[0], "Company")
		self.assertEqual({proposal for _, _, proposal in snapshots}, {"拉丁购国际电子商务（东莞）有限公司"})
		self.assertTrue(all(source["region"] == "墨西哥Mexico" for source, _, _ in snapshots))
		save.assert_not_called()

	def test_small_page_sync_keeps_original_twenty_thousand_source_bound(self):
		from deeplinkerp_branding.services import operating_expenses

		with (
			# This test mocks Redis locking; translation resources are covered
			# separately and must not be read from that lock-only cache mock.
			patch.object(service, "_i18n", side_effect=lambda text: text),
			patch.object(frappe, "cache", Mock(lock=Mock(return_value=MagicMock()))),
			patch.object(frappe, "local", SimpleNamespace(site="synthetic-source-test")),
			patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda _: True)),
			patch.object(frappe, "get_all", return_value=[]),
			patch.object(operating_expenses, "_manager"),
			patch.object(
				operating_expenses, "_oa_connection", return_value=SimpleNamespace(_connection=object())
			),
			patch.object(service, "_cashier_snapshot", return_value=[]),
			patch.object(
				service.oa,
				"read_page",
				side_effect=lambda *args, **kwargs: ([], str(int(kwargs.get("cursor") or 0) + args[1])),
			) as read,
			patch.object(service, "_reconcile_cached_sources") as reconcile,
		):
			with self.assertRaisesRegex(frappe.ValidationError, "超过本次同步上限"):
				service._read_sync_snapshot("2026-10-06T00:00:00Z")
		self.assertEqual(len(read.call_args_list), 200)
		self.assertEqual({call.args[1] for call in read.call_args_list}, {100})
		self.assertEqual(len(read.call_args_list) * read.call_args.args[1], 20000)
		reconcile.assert_not_called()
		self.db.commit.assert_not_called()

	def test_clearing_managed_payload_cannot_erase_provenance_guard(self):
		changed = frappe._dict(self.doc)
		changed.custom_purchase_source_json = ""
		changed.get_doc_before_save = lambda: self.doc
		with self.assertRaises(frappe.PermissionError):
			service.validate_managed_source(changed)

	def test_native_approval_and_identity_fields_remain_protected(self):
		for key in (
			"approval_status",
			"source_invalid",
			"source_pending",
			"source_stale",
			"process_instance_id",
		):
			changed = frappe._dict(self.doc)
			changed[key] = "changed"
			changed.get_doc_before_save = lambda: self.doc
			with self.subTest(field=key), self.assertRaises(frappe.PermissionError):
				service.validate_managed_source(changed)

	def test_managed_company_permissions_are_registered(self):
		from deeplinkerp_branding import hooks

		self.assertEqual(
			hooks.permission_query_conditions.get("OA Purchase Request"),
			"deeplinkerp_branding.services.purchase_source_service.permission_query_conditions",
		)
		self.assertEqual(
			hooks.has_permission.get("OA Purchase Request"),
			"deeplinkerp_branding.services.purchase_source_service.has_permission",
		)

	def test_unconfirmed_managed_buyer_remains_admin_only_even_if_beneficiary_is_allowed(self):
		doc = frappe._dict(
			custom_purchase_source_id="source-1",
			target_company="China",
			custom_purchase_beneficiary_company="Mexico",
			purchase_order=None,
			custom_purchase_company_confirmed=0,
		)
		with (
			patch.object(frappe, "get_roles", return_value=["Purchase User"]),
			patch.object(frappe, "has_permission", return_value=True),
			patch(
				"frappe.permissions.get_user_permissions",
				return_value={"Company": [frappe._dict(doc="China"), frappe._dict(doc="Mexico")]},
			),
		):
			self.assertFalse(service.has_permission(doc, user="buyer@example.test", ptype="read"))
		with patch.object(frappe, "get_roles", return_value=["System Manager"]):
			self.assertTrue(service.has_permission(doc, user="manager@example.test", ptype="read"))

	def test_source_query_scope_requires_confirmed_buyer_or_native_order_link(self):
		from deeplinkerp_branding.services import operating_expenses

		with (
			patch.object(operating_expenses, "_companies", return_value=["China"]),
			patch.object(frappe, "get_roles", return_value=["Purchase User"]),
		):
			self.db.escape.side_effect = lambda value: repr(value)
			condition = service.permission_query_conditions(user="buyer@example.test")
		self.assertIn("custom_purchase_company_confirmed", condition)
		self.assertIn("purchase_order", condition)
		self.assertNotIn("beneficiary_company", condition)

	def test_confirmation_and_verified_roles_cannot_be_written_through_native_source_save(self):
		for key in (
			"custom_purchase_beneficiary_company",
			"custom_purchase_project",
			"custom_purchase_company_proposal",
			"custom_purchase_company_confirmed",
			"custom_purchase_company_confirmed_by",
			"custom_purchase_company_confirmed_on",
		):
			changed = frappe._dict(self.doc)
			changed[key] = "changed"
			changed.get_doc_before_save = lambda: self.doc
			with self.subTest(field=key), self.assertRaises(frappe.PermissionError):
				service.validate_managed_source(changed)

	def test_source_import_marker_cannot_be_changed_to_gain_buyer_company_exception(self):
		for source_payload in (self.doc.custom_purchase_source_json, ""):
			for old_value, new_value in ((0, 1), (1, 0), (0, "changed")):
				old = frappe._dict(self.doc)
				old.custom_purchase_source_json = source_payload
				old.backfill_imported = old_value
				changed = frappe._dict(old)
				changed.backfill_imported = new_value
				changed.get_doc_before_save = lambda: old
				with (
					self.subTest(source=bool(source_payload), marker=new_value),
					self.assertRaises(frappe.PermissionError),
				):
					service.validate_managed_source(changed)

	def test_new_manual_source_cannot_preset_import_marker(self):
		doc = frappe._dict(name="manual", backfill_imported=1)
		doc.get_doc_before_save = lambda: None
		with self.assertRaises(frappe.PermissionError):
			service.validate_managed_source(doc)

	def test_unmanaged_native_source_keeps_regular_header_edits_and_blank_marker_default(self):
		old = frappe._dict(name="manual", target_company="China", description="old")
		changed = frappe._dict(old)
		changed.target_company = "Mexico"
		changed.description = "new"
		changed.backfill_imported = 0
		changed.get_doc_before_save = lambda: old
		service.validate_managed_source(changed)

	def test_unmanaged_source_confirmation_audit_cannot_be_planted_before_source_sync(self):
		for field, value in (
			(service.CONFIRMED_FIELD, 1),
			(service.CONFIRMED_BY_FIELD, "fake@example.test"),
			(service.CONFIRMED_ON_FIELD, "2026-10-07 10:00:00"),
		):
			for existing in (False, True):
				old = frappe._dict(name="manual", target_company="China") if existing else None
				changed = frappe._dict(old or {"name": "manual"})
				changed[field] = value
				changed.get_doc_before_save = lambda: old
				with self.subTest(field=field, existing=existing), self.assertRaises(frappe.PermissionError):
					service.validate_managed_source(changed)

	def test_unmanaged_source_confirmation_audit_cannot_be_cleared_outside_managed_write(self):
		for field, value, cleared in (
			(service.CONFIRMED_FIELD, 1, 0),
			(service.CONFIRMED_BY_FIELD, "server@example.test", ""),
			(service.CONFIRMED_ON_FIELD, "2026-10-07 10:00:00", None),
		):
			old = frappe._dict(name="manual")
			old[field] = value
			changed = frappe._dict(old)
			changed[field] = cleared
			changed.get_doc_before_save = lambda: old
			with self.subTest(field=field), self.assertRaises(frappe.PermissionError):
				service.validate_managed_source(changed)

	def test_native_audit_defaults_and_unchanged_serialized_audit_time_allow_header_edits(self):
		new = frappe._dict(
			name="manual",
			custom_purchase_company_confirmed=0,
			custom_purchase_company_confirmed_by="",
			custom_purchase_company_confirmed_on=None,
		)
		new.get_doc_before_save = lambda: None
		service.validate_managed_source(new)
		old = frappe._dict(self.doc)
		old.custom_purchase_company_confirmed = 1
		old.custom_purchase_company_confirmed_by = "server@example.test"
		old.custom_purchase_company_confirmed_on = datetime(2026, 10, 7, 10)
		changed = frappe._dict(old)
		changed.description = "manual edit"
		changed.custom_purchase_company_confirmed_on = "2026-10-07 10:00:00"
		changed.get_doc_before_save = lambda: old
		service.validate_managed_source(changed)

	def test_unmanaged_oa_retains_native_controller_permission(self):
		self.assertIs(service.has_permission(frappe._dict(name="legacy")), True)

	def test_managed_order_link_and_company_cannot_be_changed_via_native_save(self):
		old = frappe._dict(custom_oa_purchase_expense="OA", company="China")
		for changed in (
			frappe._dict(custom_oa_purchase_expense="", company="China"),
			frappe._dict(custom_oa_purchase_expense="Other", company="China"),
			frappe._dict(custom_oa_purchase_expense="OA", company="Mexico"),
		):
			changed.get_doc_before_save = lambda: old
			with (
				patch.object(frappe, "get_meta", return_value=Mock(has_field=lambda field: True)),
				patch.object(frappe.db, "get_value", return_value="source-1"),
				self.assertRaises(frappe.PermissionError),
			):
				service.validate_managed_order(changed)

	def test_managed_order_link_updates_use_narrow_authorized_context(self):
		order = frappe._dict(custom_oa_purchase_expense="OA", company="China")
		order.get_doc_before_save = lambda: None
		with service.managed_write():
			service.validate_managed_order(order)

	def test_orders_without_source_do_not_require_optional_oa_app(self):
		order = frappe._dict(company="China")
		order.get_doc_before_save = lambda: None
		with patch.object(frappe, "get_meta", side_effect=AssertionError("optional OA missing")):
			service.validate_managed_order(order)

	def test_managed_source_cannot_be_renamed_or_deleted_even_by_admin(self):
		for event in ("before_rename", "on_trash"):
			with self.subTest(event=event), self.assertRaises(frappe.PermissionError):
				service.protect_managed_source_identity(self.doc, event, "old", "new", False)

	def test_legacy_source_identity_operations_keep_native_behavior(self):
		service.protect_managed_source_identity(frappe._dict(name="legacy"), "before_rename")

	def test_binding_checks_native_field_write_permissions_before_any_mutation(self):
		order = frappe._dict(name="PO", company="China")
		order.get = lambda key: None
		with (
			patch.object(service, "_write_fields", side_effect=frappe.PermissionError),
			patch.object(frappe.db, "set_value") as save,
		):
			with self.assertRaises(frappe.PermissionError):
				service._bind(self.doc, order, self.source, {})
			save.assert_not_called()

	def test_same_submitted_order_recheck_does_not_rewrite_native_provenance_field(self):
		order = Mock()
		order.name = "PO"
		order.company = "China"
		order.docstatus = 1
		order.get.return_value = self.doc.name
		order.meta.get_field.return_value = frappe._dict(allow_on_submit=0)
		with patch.object(service, "_write_fields"):
			service._bind(self.doc, order, self.source, {})
		order.save.assert_not_called()
		self.assertEqual(self.db.set_value.call_args.args[2][service.BOUND_FIELD], "source-v1")

	def test_binding_records_server_buyer_confirmation_and_retains_previous_manual_roles(self):
		order = Mock()
		order.name = "PO"
		order.company = "China"
		order.docstatus = 1
		order.get.return_value = self.doc.name
		self.doc.custom_purchase_beneficiary_company = "Manual Mexico"
		self.doc.custom_purchase_project = "MANUAL-PROJECT"
		with (
			patch.object(service, "_write_fields"),
			patch.object(frappe, "session", frappe._dict(user="reviewer@example.test")),
			patch.object(frappe.utils, "now_datetime", return_value="2026-10-07 10:00:00"),
		):
			service._bind(self.doc, order, self.source, {})
		values = self.db.set_value.call_args.args[2]
		self.assertEqual(values.get("custom_purchase_company_confirmed"), 1)
		self.assertEqual(values.get("custom_purchase_company_confirmed_by"), "reviewer@example.test")
		self.assertEqual(values.get("custom_purchase_company_confirmed_on"), "2026-10-07 10:00:00")
		self.assertNotIn("custom_purchase_beneficiary_company", values)
		self.assertNotIn("custom_purchase_project", values)

	def test_original_payment_json_requires_native_payment_field_scope(self):
		self.doc.check_permission = Mock()
		fields = {
			"target_company",
			"purchase_order",
			"approval_status",
			"process_instance_id",
			"currency",
			"payment_amount",
			"detail_total_amount",
			"items_json",
			"processors_json",
			"payee",
			"description",
		}
		with (
			patch.object(frappe, "get_doc", return_value=self.doc),
			patch.object(service, "get_permitted_fields", return_value=fields),
			patch.object(service, "_native"),
		):
			with self.assertRaises(frappe.PermissionError):
				service.get_purchase_source_detail("OA")

	def test_attachment_denied_after_payment_permission_revoked_before_transport(self):
		from deeplinkerp_branding.services import operating_expenses

		with (
			patch.object(operating_expenses, "_finance"),
			patch.object(service, "_source", return_value=self.doc),
			patch.object(frappe, "has_permission", return_value=False),
			patch.object(service, "_fresh_source") as fresh,
			patch.object(cashier_transport, "_request") as transport,
		):
			with self.assertRaises(frappe.PermissionError):
				service.download_source_attachment("OA", "file-1", "v1")
			fresh.assert_not_called()
			transport.assert_not_called()

	def test_attachment_control_is_disabled_without_finance_role(self):
		source = {**self.source, "oa_identity": {"process_instance_id": "instance"}}
		self.doc.custom_purchase_source_json = json.dumps(source)
		self.doc.custom_cashier_payment_evidence = json.dumps(
			{
				"version": "v1",
				"attachments": [
					{"source_id": "file-1", "url": "/api/integrations/erp/purchase-expenses/attachments/1"}
				],
			}
		)
		self.doc.has_permission = lambda permission: True
		from deeplinkerp_branding.services import unified_purchase_service

		with (
			patch.object(service, "_source", return_value=self.doc),
			patch.object(unified_purchase_service, "cashier_evidence_readable", return_value=True),
			patch.object(frappe, "session", frappe._dict(user="purchase@example.test")),
			patch.object(frappe, "get_roles", return_value=["Purchase User"]),
			patch.object(frappe, "has_permission", return_value=True),
			purchase_field_access(),
		):
			payload = service.get_purchase_source_detail("OA")
		self.assertFalse(payload["cashier"]["attachments"][0]["downloadable"])
		self.assertFalse(payload["can_reconcile"])

	def test_missing_source_is_invalidated_without_removing_manual_values(self):
		cached = {
			**self.source,
			"source_id": "source-1",
			"oa_identity": {"corp_id": "corp", "process_instance_id": "instance"},
			"status": "COMPLETED",
		}
		row = frappe._dict(name="OA", custom_purchase_source_json=json.dumps(cached))
		with (
			patch.object(frappe, "get_all", return_value=[row]),
			patch.object(service.oa, "read_page", return_value=([], None)),
			patch.object(service, "_cache_source") as save,
		):
			snapshots = service._reconcile_cached_sources(Mock(), "2026-10-06T00:00:00Z", set(), [])
			invalid = snapshots[0][0]
			self.assertFalse(invalid["eligible"])
			self.assertEqual(invalid["items"], cached["items"])
			self.assertIn("不存在", "；".join(invalid["issues"]))
			save.assert_not_called()

	def test_duplicate_local_legacy_instances_never_choose_arbitrary_binding(self):
		source = {
			**self.source,
			"source_id": "source-1",
			"oa_identity": {"corp_id": "corp", "process_instance_id": "instance"},
			"instance_count": 1,
		}
		with (
			patch.object(frappe.db, "get_value", side_effect=[None, "legacy-first"]),
			patch.object(
				frappe,
				"get_all",
				return_value=[frappe._dict(name="legacy-first"), frappe._dict(name="legacy-second")],
			),
			patch.object(frappe, "get_doc") as read,
		):
			with self.assertRaises(frappe.ValidationError):
				service._cached_doc(source)
			read.assert_not_called()

	def test_archived_working_data_is_read_only_and_still_requires_field_and_link_access(self):
		from deeplinkerp_branding.services.procurement_sourcing_record import key_for

		source = {**self.source, "status": "COMPLETED", "result": "agree", "apply_date": "2026-10-07"}
		data = {"header": {"company": "China", "supplier": "Archived supplier"}}
		self.doc[service.SOURCE_FIELD] = json.dumps(source)
		self.doc[service.source_rules.ADOPTION_FIELD] = json.dumps(
			{"working": {"owner": "buyer", "data": data, "revision": "r1"}}
		)
		self.doc[service.CONFIRMED_FIELD] = 1
		self.doc.has_permission = lambda action: True
		self.doc.check_permission = Mock()
		vendor = frappe._dict(name="Archived supplier", check_permission=Mock())
		docs = {
			(service.DOCTYPE, self.doc.name): self.doc,
			("Supplier", vendor.name): vendor,
			("Company", "China"): frappe._dict(name="China", check_permission=Mock()),
		}
		header = {"company", "supplier", "currency", "schedule_date", "items"}
		rows = {"item_code", "qty", "uom", "rate", "description"}
		key = key_for("OA", self.doc.name)
		with (
			patch.object(frappe, "get_doc", side_effect=lambda dt, name, **kw: docs[(dt, name)]),
			patch.object(frappe, "session", frappe._dict(user="buyer")),
			patch.object(frappe, "get_roles", return_value=["Purchase User"]),
			patch.object(frappe, "has_permission", return_value=True),
			patch("frappe.permissions.get_user_permissions", return_value={}),
			patch.object(service, "_source_read_fields"),
			patch.object(
				self.db, "exists", side_effect=lambda dt, name: (dt, name) == ("DLP Sourcing Request", key)
			),
			patch(
				"deeplinkerp_branding.services.unified_purchase_service.cashier_evidence_readable",
				return_value=False,
			),
		):
			with purchase_field_access(header, rows, write=True):
				detail = service.get_purchase_source_detail("OA")
				self.assertEqual((detail["working_draft"], detail["working_revision"]), (data, "r1"))
				self.assertEqual(detail["sourcing_request"], key)
				self.assertFalse(detail["can_save_working"])
				self.assertFalse(detail["can_write"])
				self.assertFalse(detail["can_create"])
			with purchase_field_access(header, rows - {"rate"}, write=True):
				self.assertIsNone(service.get_purchase_source_detail("OA")["working_draft"])
			vendor.check_permission.side_effect = frappe.PermissionError("revoked supplier")
			with purchase_field_access(header, rows, write=True):
				denied = service.get_purchase_source_detail("OA")
				self.assertIsNone(denied["working_draft"])
				self.assertEqual(denied["working_revision"], "")
				self.assertNotIn(vendor.name, json.dumps(denied))
		self.db.set_value.assert_not_called()

	def test_explicit_detail_refresh_returns_current_version_without_cache_write(self):
		self.doc.has_permission = lambda permission: True
		current = {**self.source, "oa_identity": {"process_instance_id": "instance"}, "version": "new"}
		from deeplinkerp_branding.services import unified_purchase_service

		with (
			patch.object(service, "_source", return_value=self.doc),
			patch.object(service, "_fresh_source", return_value=(current, {})) as fresh,
			patch.object(unified_purchase_service, "cashier_evidence_readable", return_value=False),
			patch.object(frappe, "session", frappe._dict(user="Administrator")),
			patch.object(frappe, "has_permission", return_value=True),
			purchase_field_access(),
		):
			payload = service.get_purchase_source_detail("OA", fresh=1)
		fresh.assert_called_once_with(self.doc)
		self.assertEqual(payload["version"], service._version(current, {}))
		self.assertEqual(payload["source"]["version"], "new")
		self.db.set_value.assert_not_called()
		self.db.commit.assert_not_called()

	def test_detail_separates_raw_beneficiary_verified_roles_and_buyer_proposal(self):
		self.doc.has_permission = lambda permission: True
		self.doc.backfill_imported = 1
		self.doc.custom_purchase_company_proposal = "China"
		self.doc.custom_purchase_beneficiary_company = "Manual Factory"
		self.doc.custom_purchase_project = "MANUAL-PROJECT"
		raw = {
			**self.source,
			"oa_identity": {"process_instance_id": "instance"},
			"beneficiary_company": "New source Factory",
			"beneficiary_company_status": "unique",
			"project": "Factory molds",
			"project_status": "unique",
		}
		self.doc.custom_purchase_source_json = json.dumps(raw)
		from deeplinkerp_branding.services import unified_purchase_service

		def candidates(dt, **kwargs):
			return [frappe._dict(name="NEW-FACTORY" if dt == "Company" else "SOURCE-PROJECT")]

		def native(dt, name, *args):
			return frappe._dict(name=name, company="China" if dt == "Project" else None, is_active="Yes")

		with (
			patch.object(service, "_source", return_value=self.doc),
			patch.object(unified_purchase_service, "cashier_evidence_readable", return_value=False),
			patch.object(frappe, "has_permission", return_value=True),
			patch.object(frappe, "get_list", side_effect=candidates),
			patch.object(frappe, "get_meta", return_value=Mock(has_field=lambda _: True)),
			patch.object(service, "_native", side_effect=native),
			purchase_field_access(),
		):
			payload = service.get_purchase_source_detail("OA")
		self.assertIsNone(payload.get("purchasing_company"))
		self.assertFalse(payload.get("company_confirmed"))
		self.assertEqual(payload.get("buyer_company_proposal"), "China")
		self.assertEqual(payload.get("beneficiary_company"), "Manual Factory")
		self.assertEqual(payload.get("project"), "MANUAL-PROJECT")
		self.assertEqual(payload.get("beneficiary_company_candidate"), "NEW-FACTORY")
		self.assertEqual(payload["source"]["beneficiary_company"], "New source Factory")
		self.assertEqual(payload["source"]["project"], "Factory molds")
		self.db.set_value.assert_not_called()

	def test_detail_warns_when_raw_project_is_incompatible_without_exposing_hidden_company_hint(self):
		self.doc.has_permission = lambda permission: True
		self.doc.purchase_order = "PO"
		self.doc.custom_purchase_company_proposal = "PRIVATE-COMPANY"
		raw = {
			**self.source,
			"oa_identity": {"process_instance_id": "instance"},
			"project": "Mexico molds",
			"project_status": "unique",
		}
		self.doc.custom_purchase_source_json = json.dumps(raw)
		from deeplinkerp_branding.services import unified_purchase_service

		def native(dt, name, *args):
			if name == "PRIVATE-COMPANY":
				raise frappe.PermissionError("Company denied")
			return frappe._dict(name=name, company="Mexico" if dt == "Project" else None)

		with (
			patch.object(service, "_source", return_value=self.doc),
			patch.object(unified_purchase_service, "cashier_evidence_readable", return_value=False),
			patch.object(frappe, "has_permission", return_value=True),
			patch.object(frappe, "get_list", return_value=[frappe._dict(name="MX-PROJECT")]),
			patch.object(frappe, "get_meta", return_value=Mock(has_field=lambda _: True)),
			patch.object(service, "_native", side_effect=native),
			purchase_field_access(),
		):
			payload = service.get_purchase_source_detail("OA")
		self.assertEqual(payload.get("purchasing_company"), "China")
		self.assertTrue(payload.get("company_confirmed"))
		self.assertIsNone(payload.get("buyer_company_proposal"))
		self.assertIsNone(payload.get("project_candidate"))
		self.assertEqual(payload.get("project_status"), "incompatible")
		self.assertIn("公司", "；".join(payload.get("role_warnings") or []))
		self.assertEqual(payload["source"]["project"], "Mexico molds")
		self.assertNotIn("PRIVATE-COMPANY", json.dumps(payload))

	def test_detail_cannot_leak_legacy_target_company_when_its_visible_proposal_is_denied(self):
		self.doc.has_permission = lambda permission: True
		self.doc.backfill_imported = 1
		self.doc.target_company = "PRIVATE-LEGACY-COMPANY"
		self.doc.custom_purchase_source_json = json.dumps(
			{**self.source, "oa_identity": {"process_instance_id": "instance"}}
		)
		from deeplinkerp_branding.services import unified_purchase_service

		with (
			patch.object(service, "_source", return_value=self.doc),
			patch.object(unified_purchase_service, "cashier_evidence_readable", return_value=False),
			patch.object(frappe, "has_permission", return_value=True),
			patch.object(service, "_native", side_effect=frappe.PermissionError("Company denied")) as native,
			patch.object(service, "_role_projection", wraps=service._role_projection) as projection,
			purchase_field_access(),
		):
			payload = service.get_purchase_source_detail("OA")
		self.assertIsNone(payload.get("target_company"))
		self.assertIsNone(payload.get("buyer_company_proposal"))
		self.assertNotIn("PRIVATE-LEGACY-COMPANY", json.dumps(payload))
		native.assert_called_once_with("Company", "PRIVATE-LEGACY-COMPANY")
		projection.assert_called_once()


if __name__ == "__main__":
	unittest.main()
