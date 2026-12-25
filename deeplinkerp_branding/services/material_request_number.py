"""Warehouse-facing request numbers; native ERP and MES identities remain unchanged."""

import frappe
from frappe.model.naming import getseries
from frappe.utils import getdate

from .material_request_workspace import ISSUE_TYPES, MR

FIELD = "custom_picking_request_no"


def _next_number(day):
	prefix = getdate(day).strftime("MR%Y%m%d-")
	return prefix + getseries(prefix, 2)


def _eligible(doc):
	return doc.get("material_request_type") in ISSUE_TYPES or bool(
		doc.get("custom_material_request_no") or doc.get("custom_odt")
	)


def assign_number(doc, method=None):
	if not doc.meta.has_field(FIELD):
		return
	previous = doc.get_doc_before_save()
	if previous and previous.get(FIELD):
		doc.set(FIELD, previous.get(FIELD))
	else:
		doc.set(FIELD, _next_number(doc.transaction_date) if _eligible(doc) else None)


def install():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(
		{
			MR: [
				dict(
					fieldname=FIELD,
					label="Picking Request No",
					fieldtype="Data",
					insert_after="transaction_date",
					read_only=1,
					no_copy=1,
					unique=1,
					in_standard_filter=1,
				)
			]
		}
	)
	# Stable ordering makes initial numbering repeatable; reruns skip numbered requests.
	optional = [f for f in ("custom_material_request_no", "custom_odt") if frappe.get_meta(MR).has_field(f)]
	rows = frappe.get_all(
		MR,
		filters={FIELD: ["is", "not set"]},
		or_filters=[
			["material_request_type", "in", sorted(ISSUE_TYPES)],
			*[[f, "is", "set"] for f in optional],
		],
		fields=["name", "transaction_date", "creation"],
		order_by="transaction_date, creation, name",
	)
	for row in rows:
		frappe.db.set_value(
			MR, row.name, FIELD, _next_number(row.transaction_date or row.creation), update_modified=False
		)
