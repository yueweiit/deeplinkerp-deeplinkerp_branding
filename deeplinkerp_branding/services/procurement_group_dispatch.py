"""Durable per-order dispatch. An ambiguous POST can only be reconciled, never replayed."""

import json
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, now

from . import procurement_group_dingtalk as ding
from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .purchase_source_contract import dingtalk_approval_url

STATES = ("Queued", "Configuration", "Sending", "Uncertain", "Pending", "Review")
COLUMNS = [
	"name",
	"parent",
	"purchase_order",
	"instance_id",
	"approval_key",
	"approval_payload",
	"approval_state",
	"revision",
	"dispatch_at",
	"approval_note",
	"checked_at",
	"approval_history",
]


def row_for(order, lock=False):
	return frappe.db.get_value(
		rec.ORDER_LINK,
		{"purchase_order": order, "approval_key": ["is", "set"]},
		COLUMNS,
		as_dict=True,
		for_update=lock,
	)


def check_instance(client, row, payload):
	if row.instance_id:
		# This ID came from our authenticated start response or a unique template-list reconciliation.
		state, note = ding.verified_result(client.detail(row.instance_id), payload)
		return {"approval_state": state, "approval_note": note, "instance_id": row.instance_id}
	start = get_datetime(row.dispatch_at).replace(tzinfo=ZoneInfo(get_system_timezone())).timestamp()
	candidates = []
	for instance in client.instances(payload, start):
		if row.instance_id and instance != row.instance_id:
			continue
		detail = client.detail(instance)
		if row.instance_id or any(
			f.get("name") == ding.LABELS["key"] and f.get("value") == row.approval_key
			for f in detail.get("formComponentValues") or []
		):
			candidates.append((instance, detail))
	if len(candidates) != 1:
		raise ding.DingError("The order must match exactly one instance in its DingTalk template.")
	instance, detail = candidates[0]
	status, note = ding.verified_result(detail, payload)
	return {"approval_state": status, "approval_note": note, "instance_id": instance}


def _update(row, values):
	if values.get("approval_state") == "Sending":
		native = frappe.get_doc("Purchase Order", row.purchase_order, for_update=True)
		if native.docstatus == 2 or native.status in ("Cancelled", "Closed", "On Hold"):
			values = {
				"approval_state": "Cancelled" if native.docstatus == 2 else "Configuration",
				"approval_note": "The purchase order is cancelled, closed or on hold.",
			}
			_update(row, values)
			return False
		from .procurement_sourcing_orders import validate_order

		validate_order(native)
	current = row_for(row.purchase_order, lock=True)
	if not current or (row.approval_key, row.approval_state, row.checked_at) != (
		current.approval_key,
		current.approval_state,
		current.checked_at,
	):
		frappe.db.rollback()
		return False
	frappe.db.set_value(rec.ORDER_LINK, row.name, {**values, "checked_at": now()}, update_modified=False)
	# Make the dispatch state visible before the next external action.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	return True


def process(order):
	row = row_for(order)
	if not row or row.approval_state not in STATES:
		return
	data = json.loads(row.approval_payload)
	starting = row.approval_state in ("Configuration", "Queued")
	try:
		settings = ding.validated_settings()
		if (data["corp"], data["process"]) != (settings["corp"], settings["process"]):
			raise ding.DingError("The configured DingTalk enterprise or template has changed.")
		client = ding.Client()
		if not starting:
			_update(row, check_instance(client, row, data))
			return
		native = frappe.get_doc("Purchase Order", row.purchase_order)
		if native.docstatus == 2 or native.status in ("Cancelled", "Closed", "On Hold"):
			_update(
				row,
				{
					"approval_state": "Cancelled" if native.docstatus == 2 else "Configuration",
					"approval_note": "The purchase order is cancelled, closed or on hold.",
				},
			)
			return
		from .procurement_sourcing_orders import validate_order

		validate_order(native)
		route = routes.assignment(data["fields"]["beneficiary"])
		if not route.get("enabled") or ding.routing_snapshot(route, data["buyer"]) != {
			k: data[k] for k in ("corp", "process", "buyer", "sender", "boss", "finance")
		}:
			raise ding.DingError("The approval assignments or the buyer's binding changed.")
		args = client.prepare(data)
		# Commit before the only external write. A crashed worker resumes by reading the template list.
		if not _update(row, {"approval_state": "Sending", "dispatch_at": now(), "approval_note": ""}):
			return
		row = row_for(order)
		instance = client.start(args)
		_update(row, {"approval_state": "Pending", "instance_id": instance, "approval_note": ""})
	except (ding.DingError, frappe.ValidationError) as exc:
		message = str(exc)[:800]
		fallback = (
			"Configuration"
			if starting and (row.approval_state != "Sending" or isinstance(exc, ding.Rejected))
			else ("Uncertain" if not row.instance_id else "Review")
		)
		_update(row, {"approval_state": fallback, "approval_note": message})


def attach_order_subjects(orders):
	if (
		not orders
		or not frappe.db.exists("DocType", rec.ORDER_LINK)
		or not frappe.get_meta(rec.ORDER_LINK).has_field("approval_state")
	):
		return
	by_name = {r["name"]: r for r in orders}
	links = frappe.get_all(
		rec.ORDER_LINK,
		filters={"purchase_order": ["in", list(by_name)], "approval_key": ["is", "set"]},
		fields=["parent", "purchase_order", "approval_state"],
	)
	if not links:
		return
	subjects = {
		r.name: r.beneficiary_company
		for r in frappe.get_all(
			rec.REQUEST,
			filters={"name": ["in", list({l.parent for l in links})]},
			fields=["name", "beneficiary_company"],
		)
	}
	visible = {c for c in set(subjects.values()) if routes.scope_allows(c)}
	for link in links:
		co = subjects.get(link.parent)
		if co in visible and frappe.has_permission("Purchase Order", "read", doc=link.purchase_order):
			row = by_name[link.purchase_order]
			row["group_beneficiary"], row["group_approval_state"] = co, link.approval_state


def scheduled_sync():
	if not frappe.db.exists("DocType", rec.ORDER_LINK) or not frappe.get_meta(rec.ORDER_LINK).has_field(
		"approval_key"
	):
		return
	for order in frappe.get_all(
		rec.ORDER_LINK,
		filters={"approval_state": ["in", STATES]},
		pluck="purchase_order",
		order_by="checked_at asc, creation asc",
		limit_page_length=100,
	):
		frappe.enqueue(process, order=order, job_id="group-order-" + order, deduplicate=True)


@frappe.whitelist(methods=["GET", "POST"])
def order_status(order: str):
	order_doc = frappe.get_doc("Purchase Order", order)
	order_doc.check_permission("read")
	row = row_for(order)
	if not row:
		return {"linked": False}
	data = json.loads(row.approval_payload)
	if not routes.scope_allows(data["fields"]["beneficiary"]):
		return {"linked": False}
	return {
		"linked": True,
		"beneficiary": data["fields"]["beneficiary"],
		"buyer": data["buyer"],
		"coordinator": data.get("coordinator"),
		"purchasing_company": order_doc.company,
		"approval_state": row.approval_state,
		"revision": row.revision,
		"note": row.approval_note,
		"checked_at": row.checked_at,
		"url": dingtalk_approval_url(
			row.instance_id, identity={"corp_id": data["corp"], "process_instance_id": row.instance_id}
		),
		"can_retry": row.approval_state == "Returned"
		and frappe.session.user == data["buyer"]
		and routes.buyer()
		and rec.can_write(),
	}


@frappe.whitelist(methods=["POST"])
def resubmit(order: str, revision: int):
	row = row_for(order, lock=True)
	if not row or not routes.buyer() or not rec.can_write():
		terms.denied()
	doc, state = rec.load_request(row.parent, write=True)
	native = frappe.get_doc("Purchase Order", order, for_update=True)
	native.check_permission("write")
	if row.revision != revision or row.approval_state != "Returned" or native.docstatus == 2:
		terms.fail("Only a returned order can be resubmitted.")
	from .procurement_sourcing_orders import validate_order

	validate_order(native)
	route = routes.assignment(doc.beneficiary_company, lock=True)
	original = state["submission"]
	if original["by"] != frappe.session.user:
		terms.denied()
	if not route.get("enabled") or original["routing"] != ding.routing_snapshot(route, original["by"]):
		terms.fail("The approval route changed. Review the original purchase terms.")
	history = json.loads(row.approval_history or "[]")
	history.append(
		{
			k: row.get(k)
			for k in (
				"revision",
				"instance_id",
				"approval_key",
				"approval_note",
				"approval_state",
				"checked_at",
			)
		}
	)
	history[-1].update(resubmitted_by=frappe.session.user, resubmitted_at=now())
	values = ding.new_dispatch(doc, state, native, revision + 1)
	frappe.db.set_value(
		rec.ORDER_LINK,
		row.name,
		{
			**values,
			"approval_history": rec.encode(history),
			"instance_id": None,
			"approval_note": "",
			"dispatch_at": None,
			"checked_at": None,
		},
		update_modified=False,
	)
	return order_status(order)
