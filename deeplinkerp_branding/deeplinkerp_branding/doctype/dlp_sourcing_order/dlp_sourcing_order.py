from frappe.model.document import Document

from ..dlp_sourcing_request.dlp_sourcing_request import deny_direct_write


class DLPSourcingOrder(Document):
	# Parent.save writes children internally; independent child CRUD is never valid.
	validate = on_trash = before_rename = deny_direct_write
