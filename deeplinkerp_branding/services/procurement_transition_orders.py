"""Post-sync processing for final DingTalk production requisitions; never submit or pay."""

import json
from datetime import UTC, datetime, timezone
from decimal import Decimal

import frappe
from frappe.utils import today

from . import procurement_demand_approval as demand
from . import procurement_sourcing_handoff as handoff
from . import procurement_sourcing_intake as intake
from . import procurement_sourcing_queue as queue
from . import procurement_sourcing_quotations as quotes
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_source_contract as contract
from . import purchase_source_rules as rules
from . import purchase_source_service as service
from .procurement_transition import _links
from .purchase_repost_boundary import procurement_entry


def _candidates():
	rows = frappe.get_all(
		service.DOCTYPE,
		fields=["name", service.SOURCE_FIELD, service.SOURCE_ID_FIELD],
		filters={
			service.SOURCE_ID_FIELD: ["is", "set"],
			"purchase_order": ["is", "not set"],
			"approval_status": "COMPLETED",
			"source_invalid": 0,
		},
		limit=0,
	)
	candidates = {}
	for row in rows:
		source = service._json(row.get(service.SOURCE_FIELD))
		if intake.production_approval(source) and source.get("source_id") == row.get(service.SOURCE_ID_FIELD):
			candidates[row.name] = source
	if not candidates:
		return {}
	linked = _links(candidates)
	existing = frappe.get_all(
		rec.REQUEST,
		filters={"source_type": "OA", "source_name": ["in", list(candidates)]},
		fields=["source_name", "status", "payload"],
		limit=0,
	)
	for row in existing:
		if not _untouched(row.status, json.loads(row.payload)):
			candidates.pop(row.source_name, None)
	return {n: s for n, s in candidates.items() if n not in linked}


def _untouched(status, state):
	return (
		status == "Sourcing"
		and not state.get("offers")
		and not state.get(handoff.KEY)
		and not state.get(demand.KEY)
		and not state.get("submission")
		and not state.get("decision")
		and all(a["action"] in ("Source admitted", "Source display updated") for a in state.get("audit", []))
	)


def _as_stock_unit(raw):
	# Only expand the exact first language of a bilingual UOM; no quantity conversion.
	unit = raw.get("uom")
	stock = frappe.db.get_value("Item", raw.get("item_code"), "stock_uom") if raw.get("item_code") else None
	if unit and stock and stock.partition("：")[0] == unit and not frappe.db.exists("UOM", unit):
		return dict(raw, uom=stock)
	return raw


def _plan(doc, source, evidence, company, lines):
	if not all(line.get("rate") and Decimal(line["rate"]) > 0 for line in lines):
		return "quote", None
	if not source.get("items") or len(source["items"]) != len(lines):
		return "items", None
	for raw, line in zip(source["items"], lines, strict=True):
		if not raw.get("item_code") or not frappe.db.exists("Item", raw["item_code"]):
			return "items", None
		if (
			raw.get("item_code") != line.get("item_code")
			or raw.get("uom") != line.get("uom")
			or line.get("currency") != source.get("currency")
			or any(
				not raw.get(k) or not line.get(k) or Decimal(raw[k]) != Decimal(line[k])
				for k in ("qty", "rate")
			)
		):
			return "amount", None
	adapted = dict(source, items=[_as_stock_unit(raw).copy() for raw in source["items"]])
	plan = rules.preview(adapted, evidence, doc=doc, draft_defaults=True)
	if (
		plan.get("amount_adjustment")
		or not plan.get("total_amount")
		or not source.get("requested_amount")
		or Decimal(str(plan["total_amount"])) != Decimal(str(source["requested_amount"]))
	):
		return "amount", None
	if (
		plan["blocking_reasons"]
		or plan["new_items"]
		or company != plan.get("company")
		or plan.get("amount_basis") != "detail_sum"
		or not plan.get("supplier")
		or not frappe.db.exists("Supplier", plan["supplier"])
	):
		return "check", None
	# ERP rounds the unit rate before multiplying. Reject loss of precision even for a draft.
	order = frappe.new_doc("Purchase Order")
	order.company, order.currency = company, plan["currency"]
	for field in ("qty", "rate", "amount"):
		precision = order.precision(field, "items")
		if precision is None or any(
			Decimal(str(row[field])) != round(Decimal(str(row[field])), precision) for row in plan["items"]
		):
			return "precision", None
	return "draft", plan


def _warehouse(order, code):
	from erpnext.stock.get_item_details import get_item_warehouse_

	item = frappe.get_cached_doc("Item", code)
	if not item.is_stock_item or get_item_warehouse_(order, item, True):
		return None
	# Only suggest a consistent prior receiving location on the unsubmitted draft.
	po = frappe.qb.DocType("Purchase Order")
	line = frappe.qb.DocType("Purchase Order Item")
	previous = (
		frappe.qb.from_(po)
		.join(line)
		.on(line.parent == po.name)
		.select(line.warehouse)
		.where(
			(po.company == order.company)
			& (po.docstatus < 2)
			& (line.item_code == code)
			& (line.warehouse != "")
		)
		.distinct()
		.limit(2)
		.run()
	)
	if len(previous) == 1:
		name = previous[0][0]
		if frappe.db.get_value("Warehouse", name, "warehouse_type") != "Transit":
			return name


def _insert(doc, source, evidence, plan):
	service._validate_approval_company(source, plan["company"], doc)
	service._validate_buyer_company(doc, plan["company"], "", automatic=True)
	order = quotes.buying_doc("Purchase Order", plan["company"], plan["supplier"], plan["currency"])
	order.schedule_date = max(today(), plan["schedule_date"] or today())
	order.custom_oa_purchase_expense = doc.name
	for line in plan["items"]:
		row = {
			**line,
			**terms.item_terms(line),
			"specification": line.get("description"),
			"warehouse": _warehouse(order, line["item_code"]),
		}
		quotes.append_item(order, row, schedule_date=order.schedule_date)
	with service.managed_write():
		quotes.write_native(order)
	order.reload()
	if (
		order.company != plan["company"]
		or order.supplier != plan["supplier"]
		or order.custom_oa_purchase_expense != doc.name
	):
		frappe.throw(frappe._("Unexpected purchase draft identity"))
	service._check_automatic_amounts(order, service._adapted_source(source, plan))
	service._bind(doc, order, source, evidence, adaptation=dict(plan, verify_amounts_on_submit=True))
	return order.name


def _adopt(request, state, source, facts, reason):
	company, due, lines, version, _ = facts
	request.company = company
	handoff.prepare_demand(request, state, source, due, lines, version)
	state[handoff.KEY]["transition"] = reason
	# Record the external decision, not a decision by the ERP sync user. Selection stays independent.
	state[demand.KEY] = dict(
		state=demand.APPROVED,
		basis=demand.basis(request, state),
		revision=version,
		by=None,
		at=source.get("apply_date"),
		decision=dict(
			source="DingTalk", by=None, at=source.get("completed_at"), business_id=source["business_id"]
		),
	)
	request.eligible = 1
	return rec.persist_user_terms(
		request,
		state,
		"dingtalk_approved",
		route=reason,
		business_id=source["business_id"],
		version=source["version"],
	)


@procurement_entry
def _process(name, cached, cashier, dry_run):
	doc = service._source(name, write=not dry_run)
	if doc.purchase_order or service._working_state(doc) or _links({name: cached}):
		return "existing", None
	key = rec.key_for("OA", name)
	if frappe.db.get_value(rec.REQUEST, key, "name", for_update=not dry_run):
		request = rec.request_doc(key, lock=not dry_run)
		state = json.loads(request.payload)
		if request.orders or request.quotes or not _untouched(request.status, state):
			return "existing", None
	else:
		request, state = rec.new_request("OA", name)
	source, evidence = service._fresh_source(doc, cashier=cashier)
	if (
		not intake.production_approval(source)
		or source.get("process_code") not in contract.PROCESS_CODES
		or not source.get("business_id")
		or not source.get("originator_user_id")
		or source["business_id"] != cached.get("business_id")
		or source.get("source_id") != doc.get(service.SOURCE_ID_FIELD)
		or source["source_id"] != contract.oa.application_id(source["oa_identity"])
		or source.get("version") != cached.get("version")
		or any(source.get(k) != 1 for k in ("instance_count", "business_count"))
	):
		return "changed", None
	facts = queue.source_facts(doc, source)
	company, _, lines, _, _ = facts
	if not company or not lines or queue.phase_for(source, lines) != "ready" or source.get("processors"):
		return "review", None
	reason, plan = _plan(doc, source, evidence, company, lines)
	if dry_run:
		return reason, None
	if plan:
		return reason, _insert(doc, source, evidence, plan)
	return reason, _adopt(request, state, source, facts, reason)


def sync(dry_run=1):
	"""Called by the host on the current web release, outside the Frappe worker pool."""
	if frappe.session.user != "Administrator" or not frappe.utils.cint(
		frappe.conf.purchase_source_sync_enabled
	):
		terms.denied()
	if str(dry_run) not in ("0", "1"):
		raise ValueError("Expected 0 or 1")
	preview = str(dry_run) == "1"
	result = {}
	with frappe.cache.lock("purchase-transition:" + frappe.local.site, timeout=480, blocking_timeout=1):
		candidates = _candidates()
		if not candidates:
			return result
		cashier = service._cashier_snapshot(datetime.now(UTC).isoformat())
		for name, cached in candidates.items():
			try:
				stage, target = _process(name, cached, cashier, preview)
				if not preview:
					frappe.db.commit()
				result[name] = [stage, target]
			except Exception as error:
				frappe.db.rollback()
				if not preview:
					frappe.log_error(title="Production purchase handoff: " + name)
				result[name] = ["error", type(error).__name__]
	return result
