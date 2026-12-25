from types import SimpleNamespace
from unittest.mock import patch

import frappe
import pytest

from deeplinkerp_branding.services import purchase_material_lines as lines
from deeplinkerp_branding.services import purchase_payment_service as payments
from deeplinkerp_branding.tests._purchase_test_support import native_throw


@pytest.fixture
def table_access(monkeypatch):
	levels = []
	meta = SimpleNamespace(
		fields=[frappe._dict(fieldtype="Table", fieldname="items", permlevel=1)],
		get_permlevel_access=lambda **kwargs: levels,
	)
	monkeypatch.setattr(payments, "get_permitted_fields", lambda *a, **k: ["name"])
	monkeypatch.setattr(frappe, "get_meta", lambda dt: meta)
	monkeypatch.setattr(frappe, "throw", native_throw)
	return levels


def test_receipt_denied_table_cannot_load_children(table_access):
	table_access.append(0)
	with patch.object(lines, "frappe") as site, patch.object(lines, "get_permitted_fields", return_value=[]):
		assert lines.get_material_lines(lines.RECEIPT, ["PR1"]) == {
			"restricted": True,
			"fields": [],
			"documents": {},
		}
		site.get_all.assert_not_called()
		site.get_list.assert_not_called()


def test_receipt_fields_and_parents_are_filtered_before_query(table_access):
	table_access.append(1)
	with (
		patch.object(lines, "frappe") as site,
		patch.object(lines, "get_permitted_fields", return_value=["item_code", "qty"]),
	):
		site.get_list.return_value = ["PR1"]
		site.get_all.return_value = [{"parent": "PR1", "item_code": "MAT", "qty": 2}]
		result = lines.get_material_lines(lines.RECEIPT, ["PR1", "DENIED"])
		assert result["documents"] == {"PR1": [{"item_code": "MAT", "qty": 2}]}
		assert site.get_all.call_args.kwargs["fields"] == ["parent", "idx", "item_code", "qty"]
		assert site.get_all.call_args.kwargs["filters"]["parent"] == ["in", ["PR1"]]
