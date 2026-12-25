"""Administrator actions for the dedicated DingTalk template and its beneficiary-routing check."""

import frappe
from frappe.utils import get_url

from . import procurement_group_dingtalk as ding
from . import procurement_group_routes as routes
from . import procurement_sourcing_terms as terms

TEMPLATE_FIELD = "custom_group_dingtalk_template"


@frappe.whitelist(methods=["POST"])
def configure_template(process: str | None = None, create: int = 0, coordinator: str | None = None):
	if frappe.session.user != "Administrator":
		terms.denied()
	if coordinator:
		routes.named_user(coordinator)
		routes.binding(coordinator)
	frappe.db.get_value("DocType", "Buying Settings", "name", for_update=True)
	current = frappe.db.get_single_value("Buying Settings", TEMPLATE_FIELD, cache=False)
	if process:
		if not process.startswith("PROC-") or (
			current and current.startswith("PROC-") and process != current
		):
			terms.fail("Check the existing group order template before linking a new one.")
		ding.Client().controls(process)
	elif current and current.startswith("PROC-"):
		process = current
	elif create:
		if current == "CREATING":
			terms.fail("Check DingTalk for the previously requested template and enter its process code.")
		client = ding.Client()
		form = ding.form_definition()
		frappe.db.set_single_value("Buying Settings", TEMPLATE_FIELD, "CREATING")
		# Persist CREATING before the remote request to prevent duplicate templates.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		try:
			response = client.api("POST", "/workflow/processCentres/schemas", json=form)
		except ding.Rejected:
			frappe.db.set_single_value("Buying Settings", TEMPLATE_FIELD, "")
			frappe.db.commit()
			raise
		process = response.get("result", {}).get("processCode")
		if not process or not process.startswith("PROC-"):
			terms.fail("Check DingTalk for the previously requested template and enter its process code.")
	if process:
		frappe.db.set_single_value("Buying Settings", TEMPLATE_FIELD, process)
	if coordinator:
		frappe.db.set_single_value("Buying Settings", "custom_group_purchase_contact", coordinator)
	return {"process": process or "", "coordinator": coordinator}


def check_route(beneficiary, buyer_company, boss, finance, buyer):
	"""A forecast is a read-only routing calculation. It does not send an approval."""
	routes.named_user(buyer)
	route = {"boss": boss, "finance": "\n".join(finance)}
	snapshot = ding.routing_snapshot(route, buyer)
	if snapshot["sender"] in snapshot["finance"]:
		terms.fail("The submitting buyer cannot approve their own DingTalk order.")
	data = {
		**snapshot,
		"url": get_url(),
		"fields": {
			"key": "ERP-ROUTE-CHECK",
			"order": "ERP-ROUTE-CHECK",
			"revision": "1",
			"beneficiary": beneficiary,
			"company": buyer_company,
			"supplier": "ERP",
			"currency": frappe.get_cached_value("Company", buyer_company, "default_currency"),
			"total": "1",
			"items": "ERP",
		},
	}
	try:
		ding.Client().prepare(data)
	except ding.DingError as e:
		terms.fail(str(e))
