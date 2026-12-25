from contextvars import ContextVar

import frappe
from frappe.model.document import Document

register_action = ContextVar("mes_bom_register_action", default=None)


class MESBOMRegistration(Document):
	def validate(self):
		if register_action.get() != self.scope_key:
			frappe.throw(frappe._("请通过 MES 物料清单建档操作。"), frappe.PermissionError)

	def on_trash(self):
		frappe.throw(frappe._("请通过 MES 物料清单建档操作。"), frappe.PermissionError)
