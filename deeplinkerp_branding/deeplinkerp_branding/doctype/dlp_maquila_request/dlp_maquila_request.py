"""The signed line snapshot can only be written through the guarded transitions."""

import json
from contextvars import ContextVar

import frappe
from frappe.model.document import Document

from deeplinkerp_branding.services import procurement_group_routes as routes
from deeplinkerp_branding.services.procurement_sourcing_record import is_manager

writing = ContextVar("maquila_request", default=None)


def deny(*args, **kwargs):
	frappe.throw(frappe._("Not permitted"), frappe.PermissionError)


def store(doc):
	token = writing.set(doc)
	try:
		doc.save()
	finally:
		writing.reset(token)


def application(doc):
	return json.loads(doc.terms_json or "{}").get("application", {})


class DLPMaquilaRequest(Document):
	def _own_application(self, user):
		from deeplinkerp_branding.services.maquila_leads import bindings

		if user != self.owner or application(self).get("responsible") != user:
			return False
		product = json.loads(self.lines_json)[0]["product"]
		return bindings(user).get(product, {}).get("supplier") == self.supplier

	def has_permission(self, permtype="read", *, debug=False, user=None):
		if permtype == "create" and writing.get() is self and self.is_new():
			if self._own_application(user or frappe.session.user):
				return True
		if permtype == "read" and not self.is_new() and self.owner == (user or frappe.session.user):
			if self._own_application(self.owner):
				return routes.scope_allows(application(self)["beneficiary"], self.owner)
		if not super().has_permission(permtype, debug=debug, user=user):
			return False
		beneficiary = application(self).get("beneficiary")
		return not beneficiary or routes.scope_allows(beneficiary, user)

	def validate(self):
		if writing.get() is not self or self.docstatus or not routes.scope_allows(self.company):
			deny()
		old = self.get_doc_before_save()
		if self.is_new():
			if (
				self.status != "Pending"
				or self.reviewer
				or self.purchase_order
				or not (routes.buyer() or self._own_application(frappe.session.user))
			):
				deny()
			return
		if (
			not old
			or application(self) != application(old)
			or any(
				self.get(k) != old.get(k)
				for k in ("owner", "company", "supplier", "lines_json", "amount", "with_stock", "request_key")
			)
		):
			deny()
		if old.status == "Pending" and self.status in ("Approved", "Rejected"):
			if not is_manager() or self.reviewer != frappe.session.user or self.reviewer == old.owner:
				deny()
		elif old.status == "Approved" and self.status == "Ordered":
			if (
				not self.purchase_order
				or not self.terms_json
				or self.reviewer != old.reviewer
				or not routes.buyer()
			):
				deny()
		else:
			deny()

	on_trash = before_rename = deny
