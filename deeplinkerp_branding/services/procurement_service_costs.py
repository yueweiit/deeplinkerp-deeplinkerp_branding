"""Bind settled service lines to the active overseas allocation, without posting a second expense."""

import json

import frappe

from . import procurement_group_routes as routes
from . import procurement_services as services
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_payment_service as payment
from .purchase_repost_boundary import procurement_entry

CATEGORIES = ("freight", "storage", "customs")
BATCH = "Overseas Cost Batch"


def _batch(name, permission="read"):
	if "overseas_costing" not in frappe.get_installed_apps() or not frappe.db.exists("DocType", BATCH):
		terms.fail("The overseas cost workbench is unavailable.")
	from overseas_costing.services.access_control import require_batch_permission

	batch = require_batch_permission(terms.plain(name, required=True), permission)
	if permission == "write":
		frappe.db.get_value(BATCH, batch, "name", for_update=True)
	return batch


def can_access(permission="read", batch=None):
	if "overseas_costing" not in frappe.get_installed_apps() or not frappe.db.exists("DocType", BATCH):
		return False
	from overseas_costing.services.access_control import OVERSEAS_COST_ROLES

	return bool(
		set(OVERSEAS_COST_ROLES).intersection(frappe.get_roles())
		and frappe.has_permission(BATCH, permission, doc=batch)
	)


def _cost_target(state):
	return state.get("cost_assignment") or state["service"]


def order_options(state, po):
	if state["service"]["category"] not in CATEGORIES or po.docstatus != 1:
		return {}
	target = _cost_target(state)
	batch = target.get("cost_batch")
	if not can_access(batch=batch):
		return {}
	return {
		"cost_batch": batch,
		"cost_direction": target.get("direction"),
		"can_link_batch": bool(
			not state["service"].get("cost_batch")
			and not state.get("cost_links")
			and rec.can_write()
			and routes.buyer()
			and can_access("write", batch)
		),
	}


def _writable_order(order):
	request, state = services._assignment(terms.plain(order, required=True), lock=True)
	if not rec.visible(request) or not routes.buyer() or not rec.can_write():
		terms.denied()
	rec.require_write_scope(request, state)
	po = payment._read("Purchase Order", order, {"company"})
	if po.docstatus != 1 or po.company != request.company:
		terms.denied()
	return request, state


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def link_batch(order: str, batch: str, direction: str, previous: str | None = None):
	"""Keep a later operational link separate from the approved request and budget."""
	request, state = _writable_order(order)
	service = state["service"]
	if service["category"] not in CATEGORIES or service.get("cost_batch"):
		terms.denied()
	if direction not in ("import", "export"):
		terms.fail("Choose material import or finished goods export for the logistics service.")
	prior = state.get("cost_assignment") or {}
	if prior:
		_batch(prior["cost_batch"], "write")
	target = {"cost_batch": _batch(batch, "write"), "direction": direction}
	if target == prior:
		return request.name
	if state.get("cost_links") or prior.get("cost_batch") != (previous or None):
		terms.fail("Refresh the settlement before changing its source.")
	state["cost_assignment"] = target
	return rec.persist(request, state, "service_batch", order=order, previous=prior, **target)


def logistics(category, row):
	if not (row.get("direction") or row.get("cost_batch") or row.get("tax_budget")):
		return {}
	if category not in CATEGORIES or row.get("direction") not in ("import", "export"):
		terms.fail("Choose material import or finished goods export for the logistics service.")
	return {
		"direction": row["direction"],
		"cost_batch": _batch(row.get("cost_batch")),
		"tax_budget": terms.number(row.get("tax_budget"), "tax", optional=True),
	}


def _worklist(batch):
	from overseas_costing.services.fee_service import get_fee_worklist

	return get_fee_worklist(batch)


def _fees(batch):
	current = _worklist(batch)
	if current.get("summary", {}).get("source_pending") or current.get("source_context", {}).get("invalid"):
		return {}
	return {
		r["name"]: {
			"rule": r["name"],
			"label": r["expense_category"],
			"basis": r["allocation_basis"],
			"currency": "CNY" if r["currency"] == "RMB" else r["currency"],
			"amount": payment.amount(r["amount"]),
			"allocated_cny": r["allocation"]["allocated_total"],
			"version": current["version_name"],
		}
		for r in current["fees"]
		if r.get("name")
		and r.get("amount_status") == "ACTUAL"
		and r["allocation"]["status"] == "ALLOCATED"
		and r.get("is_enabled", 1)
		and r.get("is_active", 1)
	}


def _invoice_lines(order):
	payment._require_fields(
		"Purchase Invoice Item",
		{"purchase_order", "item_code", "net_amount", "pr_detail"},
		"Purchase Invoice",
	)
	rows = {}
	for name in frappe.get_list(
		"Purchase Invoice",
		filters=[
			["docstatus", "=", 1],
			["is_return", "=", 0],
			["Purchase Invoice Item", "purchase_order", "=", order],
		],
		distinct=True,
		pluck="name",
		limit=0,
	):
		doc = payment._read(
			"Purchase Invoice", name, {"items", "currency", "total_taxes_and_charges", "grand_total"}
		)
		for item in doc.items:
			if item.purchase_order == order and item.item_code == services.GENERAL_SERVICE and item.pr_detail:
				rows[item.name] = {
					"line": item.name,
					"invoice": name,
					"currency": doc.currency,
					"net": item.net_amount,
					"tax": doc.total_taxes_and_charges if len(doc.items) == 1 else None,
					"gross": doc.grand_total if len(doc.items) == 1 else None,
				}
	return rows


def _matches(line, fee):
	return line["currency"] == fee["currency"] and payment.amount(line["net"]) == payment.amount(
		fee["amount"]
	)


@frappe.whitelist(methods=["GET"])
def charges(order: str):
	request, state = services._assignment(terms.plain(order, required=True))
	if not rec.visible(request):
		terms.denied()
	payment._read("Purchase Order", order)
	service = _cost_target(state)
	batch = _batch(service.get("cost_batch"))
	fees = _fees(batch)
	rows = []
	for line in _invoice_lines(order).values():
		selected = state.get("cost_links", {}).get(line["line"])
		matches = [r for r in fees.values() if _matches(line, r)]
		rows.append(
			{
				**line,
				"matches": matches,
				"selected": selected,
				"active": bool(selected and any(r["rule"] == selected for r in matches)),
			}
		)
	return {
		"batch": batch,
		"currency": request.currency,
		"direction": service["direction"],
		"tax_budget": state["service"].get("tax_budget"),
		"rows": rows,
		"can_bind": rec.can_write() and routes.buyer() and can_access("write", batch),
	}


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def bind_charge(order: str, line: str, rule: str, previous: str | None = None):
	request, state = _writable_order(order)
	batch = _batch(_cost_target(state).get("cost_batch"), "write")
	line, rule = terms.plain(line, required=True), terms.plain(rule)
	links = state.setdefault("cost_links", {})
	if links.get(line) == (rule or None):
		return request.name
	if links.get(line) != (previous or None):
		terms.fail("Refresh the settlement before changing its source.")
	if rule:
		item = _invoice_lines(order).get(line)
		fee = _fees(batch).get(rule)
		if not item or not fee or not _matches(item, fee):
			terms.fail("Select a current allocated fee in the invoice currency for the same net amount.")
		for (payload,) in frappe.db.sql(
			"""
			SELECT payload FROM `tabDLP Sourcing Request`
			WHERE JSON_UNQUOTE(COALESCE(JSON_EXTRACT(payload, '$.cost_assignment.cost_batch'),
				JSON_EXTRACT(payload, '$.service.cost_batch'))) = %s
			AND JSON_CONTAINS_PATH(payload, 'one', '$.cost_links') FOR UPDATE
		""",
			batch,
		):
			for source, existing in json.loads(payload)["cost_links"].items():
				if existing == rule and frappe.db.exists(
					"Purchase Invoice Item", {"name": source, "docstatus": 1}
				):
					terms.fail("This overseas fee already has a source invoice line.")
		links[line] = rule
	else:
		del links[line]
	return rec.persist(request, state, "service_charge", order=order, line=line, rule=rule, previous=previous)


@frappe.whitelist(methods=["GET"])
def batch_orders(batch: str):
	batch = _batch(batch)
	rows = []
	for name, order in frappe.db.sql(
		"""
		SELECT req.name, link.purchase_order FROM `tabDLP Sourcing Request` req
		JOIN `tabDLP Sourcing Order` link ON req.name = link.parent
		WHERE JSON_UNQUOTE(COALESCE(JSON_EXTRACT(req.payload, '$.cost_assignment.cost_batch'),
			JSON_EXTRACT(req.payload, '$.service.cost_batch'))) = %s AND req.status = 'Ordered'
	""",
		batch,
	):
		if not rec.visible(rec.request_doc(name)) or not frappe.has_permission(
			"Purchase Order", "read", doc=order
		):
			continue
		rows.append(
			{
				"request": name if routes.buyer() else None,
				"order": order,
				"invoices": sorted({r["invoice"] for r in _invoice_lines(order).values()})
				if frappe.has_permission("Purchase Invoice", "read")
				else [],
			}
		)
	return rows


@frappe.whitelist(methods=["GET"])
def source_order(order: str):
	order = terms.plain(order, required=True)
	po = payment._read("Purchase Order", order, {"items"})
	if (
		not payment.can_read_fields("Purchase Order Item", {"item_code"}, "Purchase Order")
		or not any(i.item_code == services.GENERAL_SERVICE for i in po.items)
		or payment._order_categories({order}).get(order) != "Service"
	):
		return {}
	request, state = services._assignment(order)
	if not rec.visible(request):
		return {}
	result = {"request": request.name} if routes.buyer() else {}
	batch = _cost_target(state).get("cost_batch")
	if batch and can_access(batch=batch):
		result["batch"] = _batch(batch)
	return result
