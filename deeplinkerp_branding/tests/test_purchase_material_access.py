from unittest.mock import patch

from deeplinkerp_branding.services import purchase_material_lines as lines


def test_receipt_denied_table_cannot_load_children():
	with patch.object(lines, "frappe") as site, patch.object(lines, "get_permitted_fields", return_value=[]):
		assert lines.get_material_lines(lines.RECEIPT, ["PR1"]) == {
			"restricted": True,
			"fields": [],
			"documents": {},
		}
		site.get_all.assert_not_called()
		site.get_list.assert_not_called()


def test_receipt_fields_and_parents_are_filtered_before_query():
	with (
		patch.object(lines, "frappe") as site,
		patch.object(lines, "get_permitted_fields", side_effect=[["items"], ["item_code", "qty"]]),
	):
		site.get_list.return_value = ["PR1"]
		site.get_all.return_value = [{"parent": "PR1", "item_code": "MAT", "qty": 2}]
		result = lines.get_material_lines(lines.RECEIPT, ["PR1", "DENIED"])
		assert result["documents"] == {"PR1": [{"item_code": "MAT", "qty": 2}]}
		assert site.get_all.call_args.kwargs["fields"] == ["parent", "idx", "item_code", "qty"]
		assert site.get_all.call_args.kwargs["filters"]["parent"] == ["in", ["PR1"]]
