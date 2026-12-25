from contextvars import ContextVar

import frappe
from frappe.model.document import Document

# A browser-supplied document flag is not authority to write approval evidence.
active_write = ContextVar("dlp_sourcing_write", default=None)


def deny_direct_write(*args, **kwargs):
	frappe.throw(frappe._("Use the procurement sourcing actions."), frappe.PermissionError)


class DLPSourcingRequest(Document):
	def __setup__(self):
		# A missing source company needs confirmation, not the user's or site's default.
		if "company" not in self.dont_update_if_missing:
			self.dont_update_if_missing.append("company")

	def validate(self):
		if active_write.get() is not self or self.docstatus != 0:
			deny_direct_write()

	on_trash = before_rename = deny_direct_write
