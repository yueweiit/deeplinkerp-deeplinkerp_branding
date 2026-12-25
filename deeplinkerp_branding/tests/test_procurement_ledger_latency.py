"""The Desk may stop waiting for OA; an internal approval must keep its checks."""

from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe
from overseas_costing.integrations.dingtalk_approval_source import ApprovalSourceConfig
from psycopg.errors import ConnectionTimeout
from redis.exceptions import LockError

from deeplinkerp_branding.services import operating_expenses
from deeplinkerp_branding.services import procurement_ledger as ledger
from deeplinkerp_branding.services import procurement_sourcing_queue as queue


class TestLedgerLatency(TestCase):
	def test_unavailable_index_marks_partial_read_and_releases_request_scope(self):
		def read(stream):
			queue._ledger_timing.get()["index_error"] = True
			return {"rows": [{"purchase_type": None}, {"purchase_type": "Daily"}]}

		with (
			patch.object(ledger, "_ledger", side_effect=read),
			patch.object(frappe.local, "form_dict", frappe._dict(cmd=ledger.__name__ + ".ledger")),
		):
			result = ledger.ledger("Goods")
			self.assertTrue(result["dingtalk_unavailable"])
			self.assertTrue(result["oa_task_timeout"])
			self.assertEqual(result["rows"], [{"purchase_type": "Daily"}])
			self.assertIsNone(queue._ledger_timing.get())

	def test_uncertain_handoff_is_not_assigned_when_index_is_unavailable(self):
		request = frappe._dict(source_type="OA")
		state = {"oa_handoff": True, "source_ref": {"corp_id": "test", "process_instance_id": "source"}}
		with patch.object(queue, "_read_source_index", side_effect=TimeoutError) as fetch:
			with queue.interactive_ledger() as timing:
				for _ in range(2):
					self.assertEqual(queue.request_class(request, state), (None, None))
				self.assertTrue(timing["index_error"])
				fetch.assert_called_once()
			with self.assertRaises(TimeoutError):
				queue.request_class(request, state)

	def test_expired_read_stops_before_querying_or_publishing(self):
		cursor = MagicMock()
		with queue.interactive_ledger() as timing:
			timing["deadline"] = 0
			with self.assertRaises(TimeoutError):
				queue._index_updates(cursor, {})
			cursor.execute.assert_not_called()
		queue._query_budget(cursor)
		cursor.execute.assert_not_called()

	def test_only_direct_desk_read_limits_wait_and_never_uses_stale_data(self):
		cache = MagicMock()
		cache.get_value.return_value = None
		cache.lock.return_value.__enter__.side_effect = LockError("held")
		with (
			patch.object(frappe, "cache", cache),
			patch.object(ledger, "_ledger", side_effect=lambda stream: queue._source_index()),
			patch.object(frappe.local, "form_dict", frappe._dict(cmd=ledger.__name__ + ".ledger")),
		):
			with self.assertRaises(LockError):
				ledger.ledger("Production")
			self.assertLessEqual(cache.lock.call_args.kwargs["blocking_timeout"], 1)
			cache.get_value.assert_called_once()
			frappe.local.form_dict.cmd = "deeplinkerp_branding.services.procurement_oa_review.decide"
			with self.assertRaises(LockError):
				ledger.ledger("Production")
			self.assertEqual(cache.lock.call_args.kwargs["blocking_timeout"], 45)

	def test_connection_timeout_does_not_retry_on_the_list(self):
		config = ApprovalSourceConfig("example.invalid", 5432, "qa", "qa", "")
		with patch.object(operating_expenses, "_oa_connection") as factory:
			source = factory.return_value
			source.config = config
			source._connection.side_effect = ConnectionTimeout()
			with self.assertRaises(ConnectionTimeout), queue.interactive_ledger():
				queue._archive_connection()
			self.assertEqual(source.config.connect_timeout, 2)
			self.assertEqual(source._connection.call_count, 1)
			source.config = config
			with self.assertRaises(ConnectionTimeout):
				queue._archive_connection()
			self.assertEqual(source._connection.call_count, 3)
			self.assertEqual(source.config.connect_timeout, 5)
