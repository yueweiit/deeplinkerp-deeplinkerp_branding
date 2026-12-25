import frappe
from frappe.model.document import Document


class MESBOMSourceDraft(Document):
	def validate(self):
		if not frappe.flags.mes_bom_source_import:
			frappe.throw(frappe._("MES 来源目录只读。"), frappe.PermissionError)

	def on_trash(self):
		frappe.throw(frappe._("MES 来源目录只读。"), frappe.PermissionError)
