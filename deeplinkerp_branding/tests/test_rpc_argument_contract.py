from inspect import unwrap

import frappe
import pytest
from frappe.model.document import Document
from frappe.utils.typing_validations import transform_parameter_types

from deeplinkerp_branding.services import (
	factory_posting,
	material_request_workspace,
	operating_expenses,
	operating_payment_service,
	purchase_cashier_http,
)
from deeplinkerp_branding.tests._purchase_test_support import native_throw


@pytest.mark.parametrize(
	"mapper",
	[
		factory_posting.make_delivery_note,
		factory_posting.make_sales_invoice,
		material_request_workspace.make_stock_entry,
	],
)
def test_composed_mapper_preserves_previous_target_document(mapper):
	# Frappe maps each successive source onto the same in-memory target.
	target = object.__new__(Document)
	for previous in (None, target):
		_, kwargs = transform_parameter_types(
			unwrap(mapper), (), {"source_name": "SRC", "target_doc": previous}
		)
		assert kwargs["target_doc"] is previous


@pytest.mark.parametrize("raw", [0.0, 1.0])
def test_discard_confirmation_cannot_be_supplied_as_a_float(raw, monkeypatch):
	monkeypatch.setattr(frappe, "throw", native_throw)
	_, kwargs = transform_parameter_types(
		unwrap(operating_payment_service.reverse_payment), (), {"discard_drafts": raw}
	)
	with pytest.raises(frappe.ValidationError):
		operating_payment_service._confirmation(kwargs["discard_drafts"])


@pytest.mark.parametrize("raw", [None, {}, 0, False, ["synthetic"], b"synthetic"])
def test_invalid_token_is_not_coerced_before_authorization(monkeypatch, raw):
	authorize = []
	monkeypatch.setattr(operating_expenses, "_manager", lambda: authorize.append(True))
	monkeypatch.setattr(
		operating_expenses, "_settings", lambda **kwargs: pytest.fail("Unexpected settings lookup")
	)
	monkeypatch.setattr(frappe, "throw", native_throw)
	save = unwrap(purchase_cashier_http.save_settings)
	args, kwargs = transform_parameter_types(save, (), {"api_token": raw})
	assert kwargs["api_token"] is raw
	with pytest.raises(frappe.ValidationError) as error:
		save(*args, **kwargs)
	assert "synthetic" not in str(error.value)
	assert authorize == [True]
