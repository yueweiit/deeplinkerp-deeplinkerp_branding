"""Private supporting files on the original purchasing documents."""

import json

import frappe

from . import procurement_demand_approval as demand
from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from .procurement_sourcing_terms import denied, plain

DOCUMENTS = {
	"DLP Maquila Request",
	"Material Request",
	"Supplier Quotation",
	"Contract",
	"Purchase Order",
	"Purchase Receipt",
	"Purchase Invoice",
	"Payment Entry",
	"Subcontracting Order",
	"Subcontracting Receipt",
	"Stock Entry",
	"Asset",
	"Project",
}


def _request_access(name):
	# A requisition has no native Desk CRUD rights. Reuse its projected readers
	# without granting access to the private payload, prices or other documents.
	doc = rec.request_doc(name)
	state = json.loads(doc.payload)
	if frappe.session.user == "Administrator":
		return doc.source_type != "OA" or bool(state.get("oa_handoff"))
	if (
		doc.group_request
		and frappe.session.user == doc.owner
		and routes.scope_allows(doc.beneficiary_company)
	):
		return True
	if demand._reviewer_allowed(doc, state) and not routes.buyer():
		demand._review_request(name)
		return False
	from .procurement_group import can_view_award

	if can_view_award(doc, state) and not routes.buyer():
		return False
	rec.load_request(name)
	from .procurement_sourcing_queue import managed

	if doc.source_type == "OA" and not state.get("oa_handoff") and managed(doc.source_name):
		return False
	rec.require_write_scope(doc, state)
	return rec.can_write()


def _access(kind, name):
	if frappe.session.user in (None, "Guest"):
		denied()
	if kind == rec.REQUEST:
		return _request_access(name)
	if kind not in DOCUMENTS:
		denied()
	doc = frappe.get_doc(kind, name)
	doc.check_permission("read")
	if doc.get("company") and not routes.scope_allows(doc.company):
		denied()
	if kind == "DLP Maquila Request":
		return False  # Bound by the applicant before review.
	if kind == "Payment Entry" and doc.party_type != "Supplier":
		denied()
	return doc.docstatus != 2 and doc.has_permission("write")


@frappe.whitelist(methods=["GET"])
def list_files(kind: str, name: str):
	can_upload = _access(kind, name)
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": kind, "attached_to_name": name, "is_folder": 0, "is_private": 1},
		fields=["name", "file_name", "file_size", "creation", "owner"],
		order_by="creation desc",
	)
	return dict(can_upload=bool(can_upload), files=files)


@frappe.whitelist(methods=["POST"])
def upload():
	# Multipart transfer, type and size validation are handled by Frappe's uploader and File.
	ref = frappe.parse_json(frappe.form_dict.fieldname)
	if not isinstance(ref, list) or len(ref) != 2:
		denied()
	kind, name = (plain(value, required=True) for value in ref)
	if not _access(kind, name) or not frappe.local.uploaded_file or not frappe.local.uploaded_filename:
		denied()
	file = frappe.get_doc(
		dict(
			doctype="File",
			file_name=frappe.local.uploaded_filename,
			content=frappe.local.uploaded_file,
			is_private=1,
			attached_to_doctype=kind,
			attached_to_name=name,
		)
	)
	file.insert(ignore_permissions=kind == rec.REQUEST)
	return {"name": file.name, "file_name": file.file_name, "is_private": file.is_private}


@frappe.whitelist(methods=["GET"])
def download(file_id: str):
	file = frappe.get_doc("File", file_id)
	if not file.is_private or file.is_folder or not file.attached_to_name or file.is_remote_file:
		denied()
	_access(file.attached_to_doctype, file.attached_to_name)
	if file.attached_to_doctype != rec.REQUEST:
		file.check_permission("read")
	frappe.local.response.update(
		filename=file.file_name, filecontent=file.get_content(encodings=[]), type="download"
	)
