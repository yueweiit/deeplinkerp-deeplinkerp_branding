"""Actionable Desk approvals for the current session. Never return source records."""

import json
from collections import Counter

import frappe


def _shipments():
	from . import logistics
	from .procurement_group_routes import scope_allows

	if not frappe.has_permission("DLP Shipment", "read"):
		return 0
	user = frappe.session.user
	filters = {"stage": "待审批", "archive": 0, "owner": ["!=", user]}
	if user != "Administrator":
		filters["approvers"] = ["like", f"%{user}%"]
	names = frappe.get_list("DLP Shipment", filters=filters, pluck="name", limit_page_length=0)
	total = 0
	for name in names:
		doc = frappe.get_doc("DLP Shipment", name)
		if scope_allows(doc.company) and doc.has_permission("write") and logistics.can_review(doc):
			total += 1
	return total


def _operations():
	from . import operations as op

	if not frappe.has_permission("Company", "read"):
		return 0
	if not frappe.db.exists(op.SOURCE, {"source_system": op.ORIGIN, "source_status": "review"}):
		return 0
	scope = op._scope()
	table = frappe.qb.DocType(op.SOURCE)
	query = op._request_query(table, scope, "review")
	if query is None:
		return 0
	# Count a request once, not each assignment, company or split. Don't project salary or proofs.
	total = offset = 0
	while True:
		rows = query.orderby(table.name).offset(offset).limit(100).run(as_dict=True)
		for row in rows:
			parts = op._visible(op._open(row), scope, "review")
			total += any(p["status"] == "pending" for p in parts)
		if len(rows) < 100:
			return total
		offset += len(rows)


def _purchases():
	from .procurement_ledger import pending_approvals

	return Counter(kind for kind, *_ in pending_approvals())


def _sales():
	return len(pending_sales_orders())


def pending_sales_orders():
	"""One permission-checked set for the sidebar and the sales worklist."""
	if "crm_integration" not in frappe.get_installed_apps() or not frappe.has_permission(
		"Sales Order", "read"
	):
		return []
	from crm_integration.crm_integration import finance_release as release

	if not release.has_release_permission():
		return []
	filters = {"docstatus": 1, "custom_process_status": release.PENDING}
	names = frappe.get_list("Sales Order", filters=filters, pluck="name", limit_page_length=0)
	pending = []
	for name in names:
		try:
			review = release.review_order(release.read_order(name))
		except (frappe.DoesNotExistError, frappe.PermissionError, frappe.ValidationError):
			continue
		if review["can_release"] or review["can_reject"]:
			pending.append(name)
	return pending


def _native(doctype):
	from . import approval_flows as flows

	if not frappe.has_permission(doctype, "submit") or not frappe.get_meta(doctype).has_field(flows.FIELD):
		return 0
	# The assignment field is private. The text match only narrows candidates; it grants nothing.
	user = frappe.session.user
	filters = {"docstatus": 0, "owner": ["!=", user], flows.FIELD: ["like", f"%{json.dumps(user)}%"]}
	if doctype == "Payment Entry":
		filters["payment_type"] = "Pay"
	total = 0
	for name in frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=0):
		doc = frappe.get_doc(doctype, name)
		if doc.docstatus == 0 and doc.has_permission("read") and doc.has_permission("submit"):
			total += bool(flows._can_sign(doc, json.loads(doc.get(flows.FIELD) or "[]")))
	return total


@frappe.whitelist(methods=["GET"])
def counts() -> dict:
	user = frappe.session.user
	if not user or user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "System User":
		raise frappe.PermissionError
	result = {}
	for key, counter in (
		("Logistics", _shipments),
		("Operations", _operations),
		("Buying", _purchases),
		("Sales", _sales),
	):
		try:
			value = counter()
			if key == "Buying":
				result.update(value)
			else:
				result[key] = value
		except Exception:
			frappe.logger().exception("Could not count approvals: %s", key)
	for doctype in ("Journal Entry", "Payment Entry", "Stock Reconciliation"):
		try:
			result[doctype] = _native(doctype)
		except Exception:
			frappe.logger().exception("Could not count approvals: %s", doctype)
	return {key: n for key, n in result.items() if n}
