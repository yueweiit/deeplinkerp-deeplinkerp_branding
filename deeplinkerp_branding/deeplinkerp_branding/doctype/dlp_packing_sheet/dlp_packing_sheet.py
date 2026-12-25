"""One working sheet per source. Always authorize through its private workbook or shipment."""

import frappe
from frappe import _
from frappe.model.document import Document


class DLPPackingSheet(Document):
	def validate(self):
		if not self.flags.from_packing:
			frappe.throw(_("请在物流台账中编辑"), frappe.PermissionError)

	def on_trash(self):
		frappe.throw(_("请在物流台账中编辑"), frappe.PermissionError)
