"""Use the ERP's existing release and submit operations as approval decisions."""

import json

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from . import procurement_group_routes as routes

DOCUMENTS = {
	"Sales": "Sales Order",
	"Finance": "Journal Entry",
	"Payment": "Payment Entry",
	"Inventory": "Stock Reconciliation",
}
LANES = {doctype: lane for lane, doctype in DOCUMENTS.items()}
# Shipment release uses the same configuration and its own dispatch action.
DOCUMENTS["Logistics"] = "DLP Shipment"
FIELD = "custom_erp_approval_assignment"
PAGE = "approval-flows"


def install():
	from deeplinkerp_branding.procurement_navigation import reconcile_links, save_navigation

	create_custom_fields(
		{
			dt: [
				dict(
					fieldname=FIELD,
					fieldtype="Long Text",
					label="Approval assignment",
					hidden=1,
					read_only=1,
					no_copy=1,
					permlevel=1,
				)
			]
			for dt in LANES
		},
		update=False,
	)
	sidebar = "Deeplinkerp Settings"
	if frappe.db.exists("Workspace Sidebar", sidebar) and frappe.db.exists("Page", PAGE):
		doc = frappe.get_doc("Workspace Sidebar", sidebar)
		entries = [("Approval Flows", "Page", PAGE, "git-branch")]
		if reconcile_links(doc, "items", entries=entries, anchor=2):
			save_navigation(doc)


@frappe.whitelist(methods=["GET"])
def companies():
	if frappe.session.user != "Administrator":
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return frappe.get_all("Company", pluck="name", order_by="name")


def eligible(company, lane, user):
	"""Configuring a signer never grants a role or extends their company scope."""
	from . import procurement_demand_approval as demand

	if not demand.show_reviewer(company, user) or not demand.in_scope(company, user):
		return False
	if lane not in DOCUMENTS:
		return True
	if not routes.scope_allows(company, user):
		return False
	if lane == "Logistics":
		return frappe.has_permission(DOCUMENTS[lane], "write", user=user)
	if lane == "Sales":
		capability = "Sales Production Release Permission"
		return bool(
			frappe.db.exists("DocType", capability)
			and frappe.has_permission(capability, "read", user=user)
			and frappe.has_permission("Sales Order", "read", user=user)
		)
	return all(
		frappe.has_permission(DOCUMENTS[lane], action, user=user) for action in ("read", "write", "submit")
	)


def _lane(doc):
	if doc.doctype == "Payment Entry" and doc.get("payment_type") != "Pay":
		return None
	return LANES[doc.doctype]


def _assigned(doc, lane):
	rule = routes._flows().get(doc.company, {}).get(lane, {})
	return rule.get("approve") or []


def bind(doc, method=None):
	"""Only the persisted assignment is trusted, never the one sent by a form or import."""
	lane = _lane(doc)
	old = doc.get_doc_before_save()
	if not lane or not doc.company or (lane == "Sales" and doc.docstatus == 0):
		doc.set(FIELD, None)
		return
	if old and old.company == doc.company and _lane(old) == lane and old.get(FIELD):
		doc.set(FIELD, old.get(FIELD))
		return
	users = _assigned(doc, lane)
	if not users:
		doc.set(FIELD, None)
		return
	if not doc.meta.has_field(FIELD):
		frappe.throw(_("Approval settings are not installed."))
	author = old.owner if old else frappe.session.user
	users = [
		u
		for u in users
		if u != author
		and eligible(doc.company, lane, u)
		and frappe.db.exists("User", {"name": u, "enabled": 1, "user_type": "System User"})
	]
	if not users:
		frappe.throw(_("No independent approver is available for this company and document."))
	doc.set(FIELD, json.dumps(users))


def sales_reason(doc):
	users = json.loads(doc.get(FIELD) or "[]")
	if users and not _can_sign(doc, users):
		return _("Only the assigned approver can decide on this document.")
	return ""


def _can_sign(doc, users):
	user = frappe.session.user
	return (
		user in users
		and user != doc.owner
		and eligible(doc.company, _lane(doc), user)
		and frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"})
	)


def require_signer(doc, method=None):
	bind(doc)
	if doc.doctype == "Sales Order" or not doc.get(FIELD):
		return
	old = doc.get_doc_before_save()
	if not old or old.company != doc.company or _lane(old) != _lane(doc):
		frappe.throw(_("Save the draft first so an assigned approver can submit it."))
	if not _can_sign(old, json.loads(doc.get(FIELD))):
		frappe.throw(_("Only the assigned approver can decide on this document."), frappe.PermissionError)
	old.check_permission("submit")


def onload(doc, method=None):
	if doc.docstatus or not _lane(doc) or doc.doctype == "Sales Order":
		return
	users = json.loads(doc.get(FIELD) or "[]") or _assigned(doc, _lane(doc))
	if users:
		doc.set_onload(
			"approval_review",
			{
				"names": [
					frappe.get_cached_value("User", u, "full_name") or u for u in users if u != doc.owner
				],
				"can_submit": bool(_can_sign(doc, users) and doc.has_permission("submit")),
			},
		)
