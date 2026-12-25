"""One read model for the purchasing desks. Writes stay on the source documents."""

import json

import frappe

from . import bu_directory
from . import procurement_agency as agency
from . import procurement_demand_approval as demand
from . import procurement_group as group
from . import procurement_internal_service as delegated_service
from . import procurement_services as services
from . import procurement_sourcing_queue as worklist
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_workflow as workflow
from .bu_procurement import demand_unit


def pending_approvals(unavailable=None):
	"""One current decision per request for both the menu and the approval desk."""
	from . import maquila_requests
	from . import procurement_group_routes as routes

	if frappe.conf.get("procurement_settlement_start"):
		from .procurement_acceptance import inbox

		yield from inbox()
	pending = {}
	for stream in ("Goods", "Service"):
		for doc, state in demand.pending_reviews(set(), stream=stream) or []:
			pending[doc.name] = ("demand-review", doc, state)
		for doc, state in group.group_rows({"status": "Pending Approval"}, stream):
			if rec.decision_allowed(doc, state):
				pending[doc.name] = ("review", doc, state)
	if any(not state.get("service") for _, _, state in pending.values()):
		for name in worklist.excluded_native(unavailable=unavailable):
			if name in pending and not pending[name][2].get("service"):
				del pending[name]
	for doc, state in agency.inbox():
		pending[doc.name] = ("internal", doc, state)
	for doc, state in delegated_service.inbox():
		if (
			state["service_work"]["stage"] == "confirmBU"
			and state["service"]["confirmer"] == frappe.session.user
		):
			pending[doc.name] = ("service", doc, state)
	for mode, doc, state in pending.values():
		kind = "Service" if state.get("service") else worklist.request_type(doc, state)
		yield kind, mode, doc, state
	for doc in maquila_requests.pending_reviews():
		yield "Subcontract", "maquila", doc, {}
	if not routes.buyer():
		return
	if (
		rec.is_manager()
		and rec.can_write()
		and frappe.db.exists(
			rec.REQUEST, {"status": "Pending Approval", "eligible": 1, "group_request": ["is", "not set"]}
		)
	):
		# Without a designated reviewer the original buyer projection decides access.
		data = read.queue("Pending Approval", None, 0, 100, None, None, None, ledger=True, award_inbox=True)
		if unavailable is not None:
			unavailable.update(data["unavailable"])
		for row in data["rows"]:
			if row["name"] not in pending and "decide_selection" in row["actions"]:
				yield (
					"Service" if row.get("service") else row["purchase_type"],
					"selection",
					frappe._dict(row),
					row,
				)
	if not frappe.conf.get("purchase_source_sync_enabled"):
		return
	if frappe.session.user != "Administrator" and not routes._binding_status(frappe.session.user)[0]:
		return
	from .procurement_transition import merge_ledger

	data = dict(rows=[], dingtalk_partial=False)
	merge_ledger(data, pending_only=True)
	if unavailable is not None and any(
		data.get(k) for k in ("dingtalk_unavailable", "dingtalk_partial", "review_unavailable")
	):
		unavailable.add("OA")
	for row in data["rows"]:
		if row.get("oa_task") and row.get("mirror_only") and row.get("oa_status") == "RUNNING":
			yield "Production", "ledger_oa", frappe._dict(row), row


@frappe.whitelist(methods=["GET"])
def approvals():
	"""Only disclose authorized summaries. Every action still uses its original detail endpoint."""
	if (
		frappe.session.user in (None, "Guest")
		or frappe.get_cached_value("User", frappe.session.user, "user_type") != "System User"
	):
		terms.denied()
	rows, unavailable = [], set()
	for kind, mode, doc, state in pending_approvals(unavailable):
		ref = state.get("source_ref")
		folio = ref.get("business_id") if isinstance(ref, dict) else None
		row = dict(
			name=doc.name,
			purchase_type=kind,
			mode=mode,
			requested_at=doc.get("requested_at") or doc.creation,
			folio=folio or doc.get("group_request") or doc.name,
			title=doc.get("title") or doc.get("supplier"),
			unit=demand_unit(state),
			company=doc.get("beneficiary_company") or doc.company,
			requester=state.get("requester")
			or (doc.owner if mode == "maquila" or doc.get("source_type") == "Manual" else None),
			originator=doc.get("originator") or (state.get("oa_handoff") or {}).get("originator_user_id"),
		)
		if mode == "acceptance":
			row["revision"] = doc.revision
			row["folio"] = f"{doc.receipt} · {doc.purchase_order}"
		elif mode == "demand-review":
			row["revision"] = state[demand.KEY]["revision"]
		elif mode == "internal":
			row["revision"] = state["agency"]["quote"]["v"]
		elif mode == "service":
			row["revision"] = state["service_work"]["revision"]
		elif mode == "maquila":
			row["revision"] = str(doc.modified)
		elif mode in ("review", "selection"):
			row["revision"] = state["submission_id"] if mode == "selection" else rec.submission_id(state)
			row["creates_orders"] = (
				state.get("creates_orders")
				if mode == "selection"
				else not state.get("unit")
				if doc.get("group_request")
				else bool(state["submission"].get("split_on_approval"))
			)
		elif mode == "ledger_oa":
			row["revision"] = doc.get("source_version")
			row.update(
				{
					k: doc.get(k)
					for k in (
						"oa_node",
						"oa_proxy_for",
						"oa_task",
						"source_url",
						"applicant",
						"requested_amount",
						"currency",
						"item_preview",
					)
				}
			)
		rows.append(row)
	_applicants(rows)
	return dict(
		rows=sorted(rows, key=lambda r: (str(r["requested_at"]), r["name"])),
		review_unavailable=bool(unavailable),
	)


def _signed_steps(audit):
	"""Assignments, submissions and withdrawn revisions are not signatures."""
	for event in audit:
		if event.get("by") != frappe.session.user:
			continue
		details = event.get("details") or {}
		action = event.get("action")
		if action == "decide_demand":
			mode, decision = "demand-review", (details.get("demand") or {}).get("state")
		elif action == "decide_selection":
			mode, decision = "review", details.get("decision")
		elif action == "agency_decision":
			mode, decision = "internal", details.get("decision")
		elif action == "service_confirm" or (
			action == "service_return" and details.get("stage") == "internal"
		):
			yield dict(
				mode="service", at=event["at"], approved=action == "service_confirm", amount=details["amount"]
			)
			continue
		else:
			continue
		if decision in ("Approved", "Approve", "Confirmed", "Reject", "Returned"):
			yield dict(mode=mode, at=event["at"], approved=decision not in ("Reject", "Returned"))


def _signed_requests(name):
	from frappe.query_builder import CustomFunction

	from . import procurement_group_routes as routes

	req = frappe.qb.DocType(rec.REQUEST)
	contains = CustomFunction("JSON_CONTAINS", ["document", "value", "path"])
	query = frappe.qb.from_(req).select(
		*(req[key] for key in read.HEADERS), req.payload, req.owner, req.creation
	)
	query = query.where(contains(req.payload, json.dumps({"by": frappe.session.user}), "$.audit") == 1)
	if name:
		query = query.where(req.name == name)
	documents = query.run(as_dict=True)
	candidates = [(doc, json.loads(doc.payload)) for doc in documents]
	buyer = routes.buyer() and bool(candidates)
	if buyer:
		scope = read._Scope(None)
		allowed = {doc.name for doc in scope.visible(documents)}
		prices = read._Prices(scope, [state for doc, state in candidates if doc.name in allowed])
	for doc, state in candidates:
		trail = list(_signed_steps(state["audit"]))
		if not trail:
			continue
		# Re-check current authority. The review projection never grants access to buyer fields.
		subject = demand.subject(doc)
		if subject and not demand.in_scope(subject):
			continue
		if doc.source_type == "Material Request" and not frappe.has_permission(
			doc.source_type, "read", doc.source_name
		):
			continue
		modes = {e["mode"] for e in trail}
		approval = state.get(demand.KEY)
		as_demand = "demand-review" in modes and (
			demand.group_reviewer()
			or (
				not state.get("unit")
				and approval
				and demand._reviewer_matches(doc, state, approval, frappe.session.user)
			)
		)
		as_award = "review" in modes and group.can_view_award(doc, state)
		view = prices.project(doc, state) if buyer and doc.name in allowed else None
		as_buyer = bool(
			view and view.all_items and prices.unmapped and len(view.lines) == len(state["lines"])
		)
		internal = state.get("agency") or {}
		versions = {
			e["details"]["version"]
			for e in state["audit"]
			if e.get("action") == "agency_decision" and e["by"] == frappe.session.user
		}
		quotes = [
			agency.public({"quote": q})
			for q in [*internal.get("history", []), internal.get("quote") or {}]
			if q.get("confirmed_by") == frappe.session.user and q.get("v") in versions
		]
		as_service = "service" in modes and delegated_service.participant(doc, state)
		if not (as_buyer or as_award or as_demand or quotes or as_service):
			continue
		ref = state.get("source_ref") or {}
		folio = ref.get("business_id") if isinstance(ref, dict) else doc.source_name
		row = dict(
			name=doc.name,
			purchase_type="Service" if state.get("service") else worklist.request_type(doc, state),
			trail=trail,
			title=doc.title,
			folio=folio or doc.group_request or doc.name,
			unit=demand_unit(state),
			company=subject,
			requester=state.get("requester") or (doc.owner if doc.source_type == "Manual" else None),
			originator=(state.get("oa_handoff") or {}).get("originator_user_id"),
		)
		if name:
			original = frappe.get_doc(rec.REQUEST, name)
			data = demand._review_details(original, state)
			if quotes:
				data.update(internal_quote=quotes[-1], internal_history=quotes[:-1])
			data.pop("can_decide_demand", None)
			if data.get("demand_approval"):
				data["demand_approval"].pop("can_review", None)
			flow = data["approval_flow"]
			if flow.get("sales_order") and not read._documents("Sales Order", {flow["sales_order"]}):
				flow["sales_order"] = flow["crm_order_no"] = None
			offers = view.offers if as_buyer else []
			if as_buyer and not (as_award or as_demand or quotes):
				data.update(
					lines=[
						{k: line.get(k) for k in (*demand.LINE_FIELDS, "selected_offer", "splits")}
						for line in view.lines
					],
					service=view.summary.get("service"),
					currency=view.summary.get("currency"),
				)
				data["offers"] = offers
			if as_award:
				award = group.progress(name, "review")
				offers = data["offers"] = award["offers"]
				data["lines"] = award["lines"]
			data["quotations"] = sorted(
				read._documents(
					"Supplier Quotation",
					{o["supplier_quotation"] for o in offers if o.get("supplier_quotation")},
				)
			)
			if "offers" in data:
				fields = (
					"id",
					"line_key",
					"supplier",
					"currency",
					"rate",
					"valid_until",
					"unit_extra",
					"lead_days",
					"monthly",
					"inactive",
				)
				data["offers"] = [{k: o.get(k) for k in fields} for o in offers]
			data.update(_linked_orders([r.purchase_order for r in original.orders]))
			row["detail"] = data
		yield row


def _linked_orders(ids):
	from .procurement_acceptance import order_facts

	ids = set(ids)
	orders = read._documents(read.PO, ids)
	visible = []
	for order in orders.values():
		if (
			order.docstatus == 2
			or not demand.in_scope(order.company)
			or not read.can_read_fields(read.PO, {"supplier", "currency", "company", "items"})
		):
			continue
		facts = order_facts(order)
		_trace_documents(order, facts)
		visible.append(
			dict(name=order.name, supplier=order.supplier, currency=order.currency, receiving=facts)
		)
	return dict(orders=visible, order_count=len(ids))


def _trace_documents(order, facts):
	"""Native references only. An order advance can precede any receipt or invoice."""

	def linked(kind, child, filters):
		if not frappe.has_permission(kind, "read") or not read.can_read_fields(child, set(filters), kind):
			return {}
		names = frappe.get_list(
			kind,
			filters=[[child, field, "in", values] for field, values in filters.items()]
			+ [[kind, "docstatus", "!=", 2]],
			pluck="name",
			distinct=True,
			limit=0,
		)
		return read._documents(kind, set(names))

	receipts = linked("Purchase Receipt", "Purchase Receipt Item", {"purchase_order": [order.name]})
	facts["receipts"] = sorted(name for name, doc in receipts.items() if doc.docstatus == 1)
	invoices = linked("Purchase Invoice", "Purchase Invoice Item", {"purchase_order": [order.name]})
	facts["invoices"] = [dict(name=name, posted=doc.docstatus == 1) for name, doc in invoices.items()]
	references = {(read.PO, order.name)} | {("Purchase Invoice", name) for name in invoices}
	references.update(("Purchase Invoice", b.invoice) for b in facts["batches"] if b.invoice)
	payments = linked(
		"Payment Entry",
		"Payment Entry Reference",
		{
			"reference_doctype": list({dt for dt, _ in references}),
			"reference_name": [key for _, key in references],
		},
	)
	facts["payments"] = sorted(
		key
		for key, doc in payments.items()
		if doc.docstatus == 1
		and doc.company == order.company
		and doc.party_type == "Supplier"
		and doc.party == order.supplier
		and any((r.reference_doctype, r.reference_name) in references for r in doc.references)
	)


def _signed_receipts(name):
	from . import procurement_acceptance as acc

	units = acc._review_units() if acc.enabled() else set()
	if not units:
		return
	filters = {"unit": ["in", sorted(units)]}
	if name:
		filters["name"] = name
	for item in frappe.get_all(
		acc.ACCEPTANCE,
		filters=filters,
		fields=[
			"name",
			"unit",
			"purchase_type",
			"purchase_order",
			"receipt",
			"history",
			"snapshot",
			"status",
		],
		limit=0,
	):
		trail, unit = [], None
		for event in json.loads(item.history):
			unit = event.get("unit", unit)
			if (
				unit == item.unit
				and event["user"] == frappe.session.user
				and event["action"] in ("approve", "return", "overlap")
			):
				trail.append(dict(mode="acceptance", at=event["at"], approved=event["action"] != "return"))
		if not trail:
			continue
		snapshot = json.loads(item.snapshot)
		row = dict(
			name=item.name,
			unit=item.unit,
			purchase_type=item.purchase_type,
			trail=trail,
			folio=f"{item.receipt} · {item.purchase_order}",
			title=snapshot["supplier"],
			company=snapshot["company"],
		)
		if name:
			row["detail"] = dict(
				snapshot,
				name=name,
				unit=item.unit,
				receipt=item.receipt,
				batch_status=item.status,
				receipt_link=bool(read._documents("Purchase Receipt", {item.receipt})),
				purchase_type=item.purchase_type,
				status="Ordered",
				**_linked_orders([item.purchase_order]),
			)
		yield row


def _signed_maquila(name):
	from . import maquila_requests as sub

	if not rec.is_manager() or not sub.routes.buyer() or not frappe.has_permission(sub.REQUEST, "read"):
		return
	for doc in sub._visible_requests(None, sub.scope(), review=name):
		if doc.reviewer != frappe.session.user or not doc.reviewed_at:
			continue
		row = dict(
			name=doc.name,
			purchase_type="Subcontract",
			title=doc.supplier,
			requester=doc.owner,
			company=doc.company,
			folio=doc.name,
			trail=[dict(mode="maquila", at=doc.reviewed_at, approved=doc.status != "Rejected")],
		)
		if name:
			application = doc.application or {}
			lines = [
				dict(
					item_name=line.get("es" if (frappe.lang or "").startswith("es") else "zh")
					or line.get("product"),
					item_code=line.get("odt"),
					specification=" · ".join(
						value for value in [line.get("step"), line.get("work")] if value
					),
					qty=line["qty"],
					uom=sub.HOUR if application.get("pds") == "hour" else "个：pieza",
					rate=line.get("rate"),
				)
				for line in json.loads(doc.lines_json)
			]
			row["detail"] = dict(
				name=name,
				status="Ordered" if doc.purchase_order else doc.status,
				reason=doc.reason,
				currency=application.get("currency") or "MXN",
				lines=lines,
				**_linked_orders([doc.purchase_order] if doc.purchase_order else []),
			)
		yield row


@frappe.whitelist(methods=["GET"])
def reviewed(name: str | None = None, mode: str | None = None):
	"""Read only. Always authorize list and selected record from the session's own decisions."""
	if (
		frappe.session.user in (None, "Guest")
		or frappe.get_cached_value("User", frappe.session.user, "user_type") != "System User"
	):
		terms.denied()
	rows, unavailable = [], set()
	if not name or mode in ("review", "demand-review", "internal", "service"):
		rows.extend(_signed_requests(name))
	if not name or mode == "acceptance":
		rows.extend(_signed_receipts(name))
	if not name or mode == "maquila":
		rows.extend(_signed_maquila(name))
	if not name or mode == "ledger_oa":
		from . import procurement_oa_review as oa

		rows.extend(oa.signed_rows(name, unavailable))
	if name:
		if len(rows) != 1 or not any(e["mode"] == mode for e in rows[0]["trail"]):
			terms.denied()
		return dict(rows[0]["detail"], trail=rows[0]["trail"])
	_applicants(rows)
	for row in rows:
		row.update(mode=row["trail"][-1]["mode"], requested_at=row["trail"][-1]["at"])
	return dict(
		rows=sorted(rows, key=lambda row: str(row["requested_at"]), reverse=True),
		review_unavailable=bool(unavailable),
	)


@frappe.whitelist(methods=["GET"])
def ledger(stream: str):
	# Approval reads and decisions also call ledger() to recheck the original task.
	if (getattr(frappe.local, "form_dict", None) or {}).get("cmd") != f"{__name__}.ledger":
		return _ledger(stream)
	with worklist.interactive_ledger() as timing:
		data = _ledger(stream)
		if timing["index_error"]:
			data.update(dingtalk_unavailable=True, oa_task_timeout=True)
			data["rows"] = [row for row in data["rows"] if row.get("purchase_type")]
		return data


def _ledger(stream):
	lane = stream if stream in ("Production", "Daily", "Trade", "Projects") else None
	if lane:
		stream = "Goods"
	if stream not in ("Goods", "Service"):
		terms.fail("Invalid sourcing queue filters.")
	ctx = group.context()
	service = stream == "Service"
	data = {"rows": [], "unavailable": set()}
	if ctx["buyer"]:
		data = read.queue(
			None, None, 0, 100, None, None, None, ledger=True, purchase_type="Service" if service else lane
		)
		if lane == "Production":
			from .procurement_transition import merge_ledger

			merge_ledger(data)
		_order_progress(data["rows"], service, ctx["can_receive"])
	unavailable = data.pop("unavailable")
	excluded = data.pop("excluded", None)
	if excluded is None:
		excluded = set() if service or lane == "Trade" else worklist.excluded_native(unavailable=unavailable)
	rows = {r["name"]: r for r in data["rows"]}
	# These grants are independent. A reviewer need not have access to the buyer's file.
	for mode in ["mine", "review"] if ctx["reviewer"] else ["mine"]:
		for doc, state in group.group_rows(group.group_filters(mode), stream):
			if doc.name in excluded and doc.status != "Ordered":
				continue
			if doc.name not in rows:
				rows[doc.name] = _personal(doc, state, mode)
			if mode == "review" and rec.decision_allowed(doc, state):
				rows[doc.name]["can_review_selection"] = True
	for doc, state in demand.pending_reviews(excluded, unavailable=unavailable, stream=stream) or []:
		if doc.name not in rows:
			rows[doc.name] = _personal(doc, state, "demand-review")
		rows[doc.name]["can_review_demand"] = True
	if service and ctx["can_receive"]:
		_assigned_orders(rows)
	if service:
		for doc, state in delegated_service.inbox():
			rows[doc.name] = _personal(doc, state, "service")
	if not service:
		for doc, state in agency.inbox():
			if doc.name not in rows:
				rows[doc.name] = _personal(doc, state, "internal")
			rows[doc.name]["can_confirm_agency"] = True
	if lane:
		rows = {key: row for key, row in rows.items() if row["purchase_type"] == lane}
	_applicants(rows.values())
	if service:
		for row in rows.values():
			if (row.get("service") or {}).get("request_unit"):
				row.update(unit=demand_unit(row), execution="External")
	units = {row.get("unit") for row in rows.values()} & ctx["business_units"].keys()
	if units:
		ctx["unit_labels"] = bu_directory.unit_labels(bu_directory._registry(), units)
	if ctx.get("settlement"):
		from .procurement_group_routes import _binding_status

		identity, _ = _binding_status(frappe.session.user)
		for row in rows.values():
			if row.get("source_type") == "OA" and (
				ctx["buyer"] or (identity and identity == row.get("originator"))
			):
				row["can_contract"] = True
	data.update(
		context=ctx,
		rows=sorted(rows.values(), key=lambda r: str(r.get("requested_at") or ""), reverse=True),
		review_unavailable=bool(unavailable or data.get("review_unavailable")),
	)
	return data


@frappe.whitelist(methods=["GET"])
def comparison():
	"""Rolling DingTalk applications. One OA identity, irrespective of ERP handoff or order count."""
	from frappe.utils import add_months, today

	rec.require_buyer()
	end = today()
	start = str(add_months(end, -2))
	scope = read._Scope(None)
	unreadable = []
	pairs = worklist.recent_pairs(start, end, scope, unreadable)
	visible = {d.name for d in scope.visible([d for d, _ in pairs])}
	pairs = [(d, s) for d, s in pairs if d.name in visible]
	prices = read._Prices(scope, [s for _, s in pairs])
	orders = read._documents(read.PO, {d.linked_order for d, _ in pairs if d.linked_order})
	active = read.queue(None, None, 0, 100, None, None, None, ledger=True)
	index = {r["name"]: r for r in active["rows"] if r["source_type"] == "OA" and r["all_items"]}
	partial = bool(
		unreadable or active["dingtalk_partial"] or active["dingtalk_unavailable"] or active["unavailable"]
	)
	rows = []
	for doc, state in pairs:
		view = prices.project(doc, state)
		if not view:
			continue
		info = view.summary
		order = orders.get(doc.linked_order)
		match = index.get(rec.key_for("OA", doc.source_name)) or index.get(
			doc.name.replace(worklist.HISTORY_PREFIX, worklist.LIVE_PREFIX, 1)
		)
		progress = (
			{
				k: match.get(k)
				for k in (
					"status",
					"demand_state",
					"ding_stage",
					"needs_codes",
					"coverage",
					"quoted_count",
					"line_count",
				)
			}
			if match and view.all_items
			else None
		)
		rows.append(
			{
				**{
					key: info.get(key)
					for key in (
						"requested_at",
						"source_ref",
						"source_url",
						"title",
						"company",
						"purchase_type",
						"requested_amount",
						"currency",
					)
				},
				"erp": progress,
				"original_type": doc.original_type,
				"original_category": doc.original_category,
				"status": doc.archive_status,
				"result": doc.archive_result,
				"applicant": doc.applicant if view.all_items else None,
				"order": order.name if order and order.company == doc.company and view.all_items else None,
				"item_preview": read._item_preview(view, "", limit=None),
			}
		)
	return {"rows": rows, "start": start, "end": end, "partial": partial}


def _personal(doc, state, mode):
	# Same fields as progress/get_review, with no bids, supplier prices or private source data.
	lines = [
		dict(
			item_name=line.get("item_name"),
			item_code=line.get("item_code"),
			specification=line.get("specification"),
			qty=line.get("qty"),
			uom=line.get("uom"),
		)
		for line in state["lines"]
	]
	if mode == "mine" and doc.source_type == "Manual":
		for preview, line in zip(lines, state["lines"], strict=True):
			preview["requested_code"] = line["source"].get("item_code")
	ref = state.get("source_ref") or {}
	purchase_type, category = worklist.request_class(doc, state)
	from .bu_procurement import assignment_label

	execution = "External" if (state.get("service") or {}).get("request_unit") else state.get("execution")
	delegated = delegated_service.is_internal(state)
	assignment = assignment_label(state)
	if delegated:
		execution = "Local"
		svc = state["service"]
		assignment = svc["executing_unit"] + " · " + svc["executor_name"]
	return dict(
		name=doc.name,
		mode=mode,
		unit=demand_unit(state),
		execution=execution,
		assignment=assignment,
		service_work=delegated_service.progress(state) if delegated else None,
		agency=agency.summary(state) or None,
		company=doc.company,
		beneficiary_company=doc.beneficiary_company,
		group_request=doc.group_request,
		title=doc.title,
		source_type=doc.source_type,
		requested_at=doc.creation,
		requester=state.get("requester") or (doc.owner if doc.source_type == "Manual" else None),
		originator=(state.get("oa_handoff") or {}).get("originator_user_id"),
		source_ref={"business_id": ref.get("business_id")} if isinstance(ref, dict) else None,
		source_name=doc.source_name if doc.source_type == "Material Request" else None,
		item_preview=lines,
		line_count=len(lines),
		status=doc.status,
		purchase_type=purchase_type,
		category=category,
		reviewers=demand.reviewers(doc, state),
		buyers=demand.quote_names(doc, state),
		demand_state=(state.get(demand.KEY) or {}).get("state"),
		currency=doc.currency,
		requested_amount=(state.get("service") or {}).get("budget"),
		can_revise=mode == "mine" and doc.demand_state == demand.RETURNED and demand.can_revise(doc, state),
	)


def _applicants(rows):
	sources = {r["oa_creator_source"] for r in rows if r.get("oa_creator_source")}
	creators = (
		dict(
			frappe.get_all(
				"OA Purchase Request",
				filters={"name": ["in", sorted(sources)]},
				fields=["name", "creator"],
				as_list=True,
			)
		)
		if sources and frappe.get_meta("OA Purchase Request").has_field("creator")
		else {}
	)
	users = {r["requester"] for r in rows if r.get("requester")}
	names = (
		dict(
			frappe.get_all(
				"User", filters={"name": ["in", sorted(users)]}, fields=["name", "full_name"], as_list=True
			)
		)
		if users
		else {}
	)
	ids = {r["originator"] for r in rows if r.get("originator")}
	bindings = {}
	if ids and all(
		frappe.get_meta("User").has_field(k)
		for k in ("dingtalk_user_id", "custom_dingtalk_identity_verified")
	):
		for user, identity, label in frappe.get_all(
			"User",
			filters={
				"enabled": 1,
				"custom_dingtalk_identity_verified": 1,
				"dingtalk_user_id": ["in", sorted(ids)],
			},
			fields=["name", "dingtalk_user_id", "full_name"],
			as_list=True,
		):
			bindings[identity] = (user, label) if identity not in bindings else (None, None)
	for row in rows:
		user = row.pop("requester", None)
		identity = row.pop("originator", None)
		account, label = bindings.get(identity, (user, names.get(user)))
		row["mine"] = account == frappe.session.user
		source = row.pop("oa_creator_source", None)
		row["applicant"] = row.get("applicant") or creators.get(source) or label


def _assigned_orders(rows):
	start = 0
	while True:
		page = services.acceptance_queue(start=start, page_length=100)
		for order in page["rows"]:
			key = order["request"]
			row = rows.setdefault(
				key,
				dict(
					name=key,
					title=order["title"],
					company=order["company"],
					status="Ordered",
					mode="accept",
					item_preview=[{"specification": order.get("description")}],
				),
			)
			row.update(fulfilment="receive", assigned_order=order["name"], can_accept=order["can_accept"])
		if not page["has_more"]:
			break
		start += 100


def _order_progress(rows, service, can_receive):
	ordered = {
		row["name"]: row
		for row in rows
		if row.pop("all_items") and row["status"] == "Ordered" and not row.get("mirror_only")
	}
	if not ordered or not read.can_read_fields(read.PO, {"company", "per_received", "status"}):
		return
	links = {}
	for key, order in frappe.get_all(
		"DLP Sourcing Order",
		filters={"parenttype": rec.REQUEST, "parent": ["in", list(ordered)]},
		fields=["parent", "purchase_order"],
		as_list=True,
	):
		links.setdefault(key, []).append(order)
	visible = read._documents(read.PO, {name for group_names in links.values() for name in group_names})
	for key, names in links.items():
		row = ordered[key]
		orders = [visible[n] for n in names if n in visible and visible[n].company == row["company"]]
		if len(orders) != len(names):
			continue
		if all(o.docstatus == 1 and (o.per_received or 0) >= 100 for o in orders):
			row["fulfilment"] = "done"
			continue
		pending = [
			o
			for o in orders
			if o.docstatus == 1
			and (o.per_received or 0) < 100
			and o.status not in ("Closed", "Cancelled", "Completed", "On Hold")
		]
		if pending:
			row["fulfilment"] = "receive"
			if not service and can_receive:
				row["receivable"] = [
					o.name
					for o in pending
					if not o.get("is_subcontracted")
					and (check := workflow._receiving_order(frappe._dict(name=o.name), True))
					and check["eligible"]
				]
