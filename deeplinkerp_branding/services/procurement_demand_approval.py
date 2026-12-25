"""Demand approval is independent of the supplier award on the same requisition."""

import hashlib
import json

import frappe
from frappe.permissions import get_user_permissions
from frappe.utils import now
from frappe.utils.caching import request_cache
from frappe.utils.user import get_users_with_role
from pypika import CustomFunction

from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .purchase_repost_boundary import procurement_entry

KEY = "demand_approval"
GROUP_ROLE = "Group Purchase Demand Approver"
PENDING, RETURNED, APPROVED = "Pending", "Returned", "Approved"
HEADERS = (
	"name",
	"title",
	"company",
	"beneficiary_company",
	"group_request",
	"source_type",
	"due_date",
	"currency",
)
LINE_FIELDS = ("key", "item_code", "item_name", "specification", "qty", "uom", "goods_type")


def subject(doc):
	return doc.get("beneficiary_company") or doc.company


def basis(doc, state):
	lines = [
		[
			line.get("key"),
			line.get("item_code"),
			line.get("item_name"),
			line.get("specification"),
			line.get("qty"),
			line.get("uom"),
			line.get("goods_type"),
		]
		for line in state["lines"]
	]
	data = [state.get("unit") or subject(doc), doc.title, doc.due_date, lines]
	if (state.get("service") or {}).get("request_unit"):
		data.append(doc.company)
	if state.get("agency"):
		data.extend([None if state.get("unit") else doc.company, state["agency"]["unit"]])
	if state.get("execution"):
		data.append(state["execution"])
	if state.get("allocation"):
		data.append(state["allocation"])
	if state.get("purchase_type"):
		data.extend([state["purchase_type"], state.get("service"), doc.currency])
	return hashlib.sha256(rec.encode(data).encode()).hexdigest()


def open_review(doc, state, *, trade_order=None):
	"""Record one revision; old awards cannot authorize the new requisition."""
	from .procurement_agency import mark_changed
	from .procurement_services import validate_lines

	if (state.get("allocation") or {}).get("sales_order"):
		from .bu_procurement import check_trade_qty

		check_trade_qty(doc, state, trade_order)
	mark_changed(state)
	validate_lines(state)
	previous = state.get(KEY)
	if previous and previous["basis"] != basis(doc, state):
		for offer in state["offers"]:
			offer["superseded"] = True
	for line in state["lines"]:
		terms.clear_selection(line)
	state.pop("submission", None)
	state.pop("decision", None)
	state[KEY] = {
		"state": PENDING,
		"revision": frappe.generate_hash(length=24),
		"basis": basis(doc, state),
		"by": frappe.session.user,
		"at": now(),
	}
	doc.status = "Sourcing"
	doc.eligible = 0
	if state.get("execution"):
		from .bu_procurement import require_buyer

		state[KEY]["buyer"] = require_buyer(state)
	people = routes.configured(doc, state, "demand")
	if people:
		approval = state[KEY]
		approval["approvers"] = people
		approval["approvers"] = [user for user in people if _reviewer_matches(doc, state, approval, user)]
		if not approval["approvers"]:
			terms.fail("No eligible demand approver. Check company, applicant and DingTalk binding.")


def refresh_review(doc, state):
	if state.get(KEY) and state[KEY]["basis"] != basis(doc, state):
		open_review(doc, state)


def ready(doc, state):
	return bool(
		(state.get("unit") or subject(doc))
		and doc.title
		and state["lines"]
		and all(
			(l.get("item_code") or l.get("item_name") or (l.get("source") or {}).get("item_code"))
			and (l.get("qty") or 0) > 0
			and l["uom"]
			for l in state["lines"]
		)
	)


def needs_review(doc, state):
	# Previously submitted awards and real native quotes may finish. Unquoted ERP
	# demands enter the new gate only when a buyer explicitly continues them.
	return (
		not state.get(KEY)
		and doc.source_type in ("Manual", "Material Request")
		and doc.eligible
		and doc.status == "Sourcing"
		and not any(o.get("supplier_quotation") and o.get("by") for o in state["offers"])
	)


def approved(doc, state):
	approval = state.get(KEY)
	return (
		not needs_review(doc, state)
		if not approval
		else approval["state"] == APPROVED and approval["basis"] == basis(doc, state)
	)


def require_approved(doc, state):
	if not approved(doc, state):
		terms.fail("Approve the purchase demand before recording or selecting a quotation.")


def status(doc, state):
	approval = state.get(KEY)
	if not approval:
		return None
	reviewer = (approval.get("decision") or {}).get("by")
	if approval["state"] == PENDING:
		if "approvers" in approval:
			reviewer = next(
				(u for u in approval["approvers"] if _reviewer_matches(doc, state, approval, u)), None
			)
		else:
			reviewer = assigned_reviewer(doc, approval)
	return {
		"state": approval["state"],
		"revision": approval["revision"],
		"approver_name": _name(reviewer)
		if approval["state"] != PENDING or show_reviewer(subject(doc), reviewer)
		else None,
		"can_review": _reviewer_allowed(doc, state),
		"unassigned": approval["state"] == PENDING
		and (not reviewer or original_requester(doc, state, reviewer)),
		"incomplete": approval["state"] != APPROVED and not ready(doc, state),
		"reason": (approval.get("decision") or {}).get("reason"),
		"origin": (approval.get("decision") or {}).get("source"),
	}


def assigned_reviewer(doc, approval, *, lock=False):
	company = subject(doc)
	if not company:
		return ""
	if not frappe.get_meta("Company").has_field(routes.FIELDS[0]):
		return ""
	route = routes.assignment(company, lock=lock)
	user = route.get("boss")
	if not route.get("enabled") or user in (None, "", "Administrator", "Guest", doc.owner, approval["by"]):
		return ""
	if not frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"}):
		return ""
	return user


def reviewer_companies():
	"""The company assignment also controls awards. Global demand review never grants awards."""
	if frappe.session.user == "Administrator":
		return set(frappe.get_all("Company", pluck="name"))
	return {company for company in routes.reviewers() if in_scope(company)}


def assignments(stage):
	"""Find open assignments from the saved revision even after the template changes."""
	status, key = ("Sourcing", KEY) if stage == "demand" else ("Pending Approval", "submission")
	user = frappe.session.user
	if user in (None, "Guest") or (user == "Administrator" and stage != "award"):
		return {}
	rows = frappe.qb.DocType(rec.REQUEST)
	contains = CustomFunction("JSON_CONTAINS", ["document", "value", "path"])
	query = (
		frappe.qb.from_(rows)
		.select(rows.name, rows.company, rows.beneficiary_company, rows.payload)
		.where(
			(rows.status == status) & (contains(rows.payload, json.dumps(user), f"$.{key}.approvers") == 1)
		)
	)
	if stage == "demand":
		query = query.where(contains(rows.payload, json.dumps(PENDING), f"$.{key}.state") == 1)
	return {
		row.name: subject(row)
		for row in query.run(as_dict=True)
		if in_scope(subject(row), user) or json.loads(row.payload).get("unit")
	}


def eligible_user(company, user):
	return bool(
		in_scope(company, user)
		and frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"})
	)


def group_reviewer(user=None):
	user = user or frappe.session.user
	return user == "Administrator" or GROUP_ROLE in frappe.get_roles(user)


def in_scope(company, user=None):
	allowed = get_user_permissions(user or frappe.session.user).get("Company", [])
	return bool(company and (not allowed or company in {permission.doc for permission in allowed}))


def _reviewer_allowed(doc, state, *, lock=False):
	approval = state.get(KEY)
	if not (
		approval
		and approval["state"] == PENDING
		and doc.status == "Sourcing"
		and not doc.eligible
		and ready(doc, state)
	):
		return False
	return _reviewer_matches(doc, state, approval, frappe.session.user, lock=lock)


def _reviewer_matches(doc, state, approval, user, *, lock=False):
	if "approvers" in approval:
		if state.get("unit"):
			from .bu_procurement import active

			if not active(user) or not group_reviewer(user) or user not in approval["approvers"]:
				return False
		elif user not in approval["approvers"] or not eligible_user(subject(doc), user):
			return False
	elif not group_reviewer(user) and (
		not in_scope(subject(doc), user) or assigned_reviewer(doc, approval, lock=lock) != user
	):
		return False
	# Administrator can forward a named DingTalk request on behalf of its originator.
	handoff = state.get("oa_handoff") or {}
	proxy = user == "Administrator" and doc.source_type == "OA" and bool(handoff.get("originator_user_id"))
	if doc.source_type == "Manual" and doc.owner == user == frappe.session.user and rec.admin_rehearsal():
		return True
	if user in (doc.owner, approval["by"]) and not proxy:
		return False
	return not original_requester(doc, state, user, admin_proxy=proxy)


def original_requester(doc, state, user, *, admin_proxy=False):
	if user and user in state.get("freight_bill", {}).get("owners", []):
		return True
	requester = state.get("requester")
	if not requester and doc.source_type == "Material Request":
		requester = frappe.db.get_value("Material Request", doc.source_name, "owner")
	if user and requester == user:
		return True
	handoff = state.get("oa_handoff")
	if not (user and handoff):
		return False
	fields = ("dingtalk_user_id", "custom_dingtalk_identity_verified")
	if not all(frappe.get_meta("User").has_field(field) for field in fields):
		return True
	identity, verified = frappe.db.get_value("User", user, fields) or (None, None)
	originator = handoff.get("originator_user_id")
	if originator in (user, "Guest"):
		return True
	if admin_proxy and not identity:
		return not originator
	return not (originator and verified and identity and identity != originator)


@request_cache
def _group_users():
	return sorted(get_users_with_role(GROUP_ROLE))


def show_reviewer(company, user):
	"""Limit suggested names by beneficiary, without changing rights or recorded decisions."""
	scopes = frappe.conf.get("procurement_reviewer_display_company") or {}
	return bool(user and user != "Administrator" and (user not in scopes or scopes[user] == company))


def _name(user):
	return frappe.db.get_value("User", user, "full_name", cache=True) if user else None


def _award_names(doc, state):
	from .bu_procurement import goods_award

	named = goods_award(state)
	return [
		_name(user)
		for user in state["submission"]["approvers"]
		if (named or show_reviewer(subject(doc), user)) and rec.award_eligible(doc, state, user)
	]


def reviewers(doc, state, *, preview=False):
	"""Display names only. A configured route is not evidence of who signed."""
	approval = state.get(KEY) or {}
	if doc.status == "Pending Approval" and "approvers" in (state.get("submission") or {}):
		return _award_names(doc, state)
	if doc.status == "Pending Approval" and doc.get("group_request"):
		routing = (state.get("submission") or {}).get("routing") or {}
		boss = routing.get("boss")
		if routing.get("rehearsal") or not show_reviewer(subject(doc), boss):
			return []
		route = routes.assignment(subject(doc))
		if (
			route.get("enabled")
			and route.get("boss") == boss
			and in_scope(subject(doc), boss)
			and not rec.selection_conflict(doc, state, boss)
			and frappe.db.exists("User", {"name": boss, "enabled": 1, "user_type": "System User"})
		):
			return [_name(boss)]
		return []
	if preview:
		approval = {"by": frappe.session.user}
		people = routes.configured(doc, state, "demand")
		if people:
			approval["approvers"] = people
		if doc.get("ding_stage") == "ready":
			state = {**state, "oa_handoff": {"originator_user_id": doc.get("originator")}}
	elif (
		approval.get("state") != PENDING or doc.status != "Sourcing" or doc.eligible or not ready(doc, state)
	):
		return []
	candidates = approval.get("approvers")
	if candidates is None:
		candidates = dict.fromkeys([assigned_reviewer(doc, approval), *_group_users()])
	return [
		label
		for user in candidates
		if show_reviewer(subject(doc), user)
		and _reviewer_matches(doc, state, approval, user)
		and (label := _name(user))
	]


def quote_eligible(doc, user):
	company = subject(doc)
	return (
		show_reviewer(company, user)
		and eligible_user(company, user)
		and routes.quote_operator(company, user)
		and (not doc.company or doc.company == company or routes.scope_allows(doc.company, user))
	)


def quote_names(doc, state, *, preview=False):
	"""Assignments describe open work. Completed steps use the recorded submitter."""
	if state.get("execution"):
		return [_name(u) for u in routes.configured(doc, state, "quote")]
	if doc.status not in ("Sourcing", "Rejected") or (not preview and not doc.eligible):
		return []
	return [_name(user) for user in routes.configured(doc, state, "quote") if quote_eligible(doc, user)]


def award_preview(doc, state):
	"""Preview known participants. Submission also checks the live native quotation owners."""
	people = routes.configured(doc, state, "award")
	if not people and doc.get("group_request"):
		route = routes.assignment(subject(doc))
		if route.get("enabled") and route.get("boss"):
			people = [route["boss"]]
	if not people or "participants" not in state:
		return []
	preview = {**state, "submission": {"approvers": people, "makers": rec.selection_makers(doc, state)}}
	return _award_names(doc, preview)


def progress(doc, state):
	"""Only current revision facts, never the private quotation snapshot or routing payload."""
	from .bu_procurement import assignment_label, trade_label
	from .procurement_contracts import demand_contract

	approval = state.get(KEY) or {}
	preview = doc.get("ding_stage") == "ready" or needs_review(doc, state)

	def event(record):
		if record:
			return {"name": _name(record.get("by")), "at": record.get("at")}

	return {
		"reviewers": reviewers(doc, state, preview=preview),
		"buyers": []
		if (state.get("service") or {}).get("executing_unit")
		else quote_names(doc, state, preview=True),
		"execution": state.get("execution"),
		"assignment": assignment_label(state),
		"contract": demand_contract(doc, state),
		"trade_payment": state.get("trade_payment"),
		"payment_label": trade_label(state.get("trade_payment")),
		"sales_order": (state.get("allocation") or {}).get("sales_order"),
		"crm_order_no": (state.get("allocation") or {}).get("crm_order_no"),
		"sent": event(approval),
		"review": event(approval.get("decision")),
		"selection": event(state.get("submission")),
		"award": event(state.get("decision")),
	}


def can_revise(doc, state):
	approval = state.get(KEY)
	user = frappe.session.user
	return bool(
		approval
		and not state.get("service_work")
		and not state.get("shortage_selection")
		and user not in (None, "Guest")
		and not doc.orders
		and doc.status != "Ordered"
		and (approval["state"] == RETURNED or doc.source_type == "Manual")
		and (state.get("unit") or in_scope(subject(doc)))
		and (
			employee_owner(doc)
			or (
				routes.buyer()
				and rec.can_write()
				and rec.visible(doc)
				and (not state.get("execution") or doc.owner == user or rec.can_quote(doc, state))
			)
		)
	)


def employee_owner(doc):
	from . import bu_procurement as bu

	return bool(
		doc.source_type == "Manual"
		and doc.owner == frappe.session.user
		and (
			routes.employee_company() == subject(doc)
			if subject(doc)
			else routes.staff() or bu.goods_applicant()
		)
	)


def _summary(doc, state):
	from . import procurement_agency
	from .procurement_sourcing_queue import request_type

	return {
		**({"agency": procurement_agency.summary(state)} if state.get("agency") else {}),
		**{k: doc.get(k) for k in (*HEADERS, "creation", "status")},
		"demand_approval": status(doc, state),
		"unit": state.get("unit"),
		"line_count": len(state["lines"]),
		"purchase_type": request_type(doc, state),
		"service": state.get("service"),
		"currency": doc.get("currency"),
	}


def pending_reviews(excluded=None, *, unavailable=None, stream="Goods"):
	"""The badge, worklist and shortcuts use the same unpaginated approval scope."""
	from .procurement_sourcing_queue import excluded_native

	assigned = assignments("demand")
	companies = (
		set(frappe.get_all("Company", pluck="name"))
		if group_reviewer()
		else reviewer_companies() | (set(assigned.values()) - {None})
	)
	if not companies and not assigned:
		return None
	rows = []
	if stream == "Service":
		excluded = set()
	if excluded is None:
		excluded = excluded_native(unavailable=unavailable)
	offset = 0
	while True:
		batch = frappe.get_all(
			rec.REQUEST,
			filters={"eligible": 0, "status": "Sourcing"},
			or_filters=[
				["beneficiary_company", "in", sorted(companies) or [""]],
				["company", "in", sorted(companies) or [""]],
				["name", "in", list(assigned) or [""]],
			],
			fields=[*HEADERS, "owner", "source_name", "creation", "status", "eligible", "payload"],
			order_by="creation desc, name asc",
			limit_start=offset,
			limit_page_length=64,
		)
		for doc in batch:
			if doc.name in excluded or (subject(doc) not in companies and doc.name not in assigned):
				continue
			state = json.loads(doc.payload)
			if bool(state.get("service")) == (stream == "Service") and _reviewer_allowed(doc, state):
				rows.append((doc, state))
		if len(batch) < 64:
			break
		offset += len(batch)
	return rows


def _review_lines(lines, specs):
	from .procurement_source_kind import placeholder_item_code

	for line in lines:
		row = {k: line.get(k) for k in LINE_FIELDS}
		raw = line.get("source") or {}
		row["item_name"] = row["item_name"] or raw.get("item_name")
		code = row["item_code"] or raw.get("item_code")
		row["item_code"] = None if placeholder_item_code(code) else code
		if not row["specification"] and (
			not line.get("item_code") or line["item_code"] == raw.get("item_code")
		):
			row["source_specification"] = specs.get(line["key"])
		yield row


@frappe.whitelist(methods=["GET"])
def review_queue(start: int = 0, page_length: int = 30, stream: str = "Goods"):
	from .procurement_sourcing_read import aligned_specs

	if stream not in ("Goods", "Service") or start < 0 or not 1 <= page_length <= 100:
		terms.fail("Invalid sourcing queue filters.")
	unavailable = set()
	pending = pending_reviews(unavailable=unavailable, stream=stream)
	page = (pending or [])[start : start + page_length]
	specs = aligned_specs(page)
	rows = []
	for doc, state in page:
		ref = state.get("source_ref")
		folio = (
			ref.get("business_id")
			if isinstance(ref, dict)
			else doc.source_name
			if doc.source_type == "Material Request"
			else None
		)
		rows.append(
			{
				**_summary(doc, state),
				"submitted_at": state[KEY].get("at"),
				"folio": folio,
				"item_preview": list(_review_lines(state["lines"][:3], specs.get(doc.name, {}))),
			}
		)
	return {
		"rows": rows,
		"has_more": len(pending or []) > start + page_length,
		"review_unavailable": bool(unavailable),
		"review_count": len(pending) if pending is not None else None,
		"buyer": routes.buyer(),
	}


@frappe.whitelist(methods=["GET"])
def get_review(name: str):
	doc, state = _review_request(name)
	return _review_details(doc, state)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def decide(name: str, revision: str, decision: str, reason: str | None = None):
	if decision not in (APPROVED, RETURNED):
		terms.fail("Choose approve or return for this purchase demand.")
	reason = terms.plain(reason, required=decision == RETURNED, limit=4000)
	doc, state = _review_request(name, lock=True)
	approval = state[KEY]
	if revision != approval["revision"] or basis(doc, state) != approval["basis"]:
		terms.fail("The demand has changed. Open its current revision before approving.")
	if doc.orders or doc.status != "Sourcing":
		terms.fail("This sourcing request is frozen.")
	if doc.source_type == "OA" and (decision == APPROVED or state.get("oa_handoff")):
		rec.assert_current(doc, state)
		materials = (state.get("oa_handoff") or {}).get("materials") or {}
		if (
			decision == APPROVED
			and materials.get("pending")
			and any(not line["item_code"] for line in state["lines"])
		):
			terms.fail("请先核对原申请的物料编码、型号和单位")
	if decision == APPROVED and doc.source_type == "Material Request" and state.get("shortage_selection"):
		from .procurement_sourcing_shortages import check_approval

		check_approval(doc, state)
	if decision == APPROVED and state.get("execution"):
		if doc.source_type == "Manual":
			rec.assert_current(doc, state)
		from .bu_procurement import require_buyer

		approval["buyer"] = require_buyer(state)
	approval["state"] = decision
	approval["decision"] = {"source": "ERP", "by": frappe.session.user, "at": now(), "reason": reason}
	doc.eligible = int(decision == APPROVED)
	if doc.eligible and (state.get("service") or {}).get("executing_unit"):
		from .procurement_internal_service import start

		start(state, doc.currency)
		doc.eligible = 0  # Never offer an internal assignment to the supplier-quotation APIs.
	rec.persist(doc, state, "decide_demand", demand=approval)
	return _review_details(doc, state)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def start_review(name: str, title: str | None = None):
	doc, state = rec.load_request(name, write=True)
	if not needs_review(doc, state):
		terms.fail("This purchase demand already has a review or a supplier quotation.")
	if doc.source_type == "Material Request":
		from .procurement_sourcing_sources import confirm

		return {"name": confirm(doc.source_name)}
	doc.title = terms.plain(title or doc.title, required=True)
	if not ready(doc, state):
		terms.fail("Complete the purchase purpose, materials, quantities and units.")
	open_review(doc, state)
	rec.persist(doc, state, "submit_demand", demand=state[KEY])
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def resubmit(
	name: str,
	revision: str,
	title: str | None = None,
	lines: list | str | None = None,
	replace_lines: bool = False,
):
	"""The requester may revise quantity and purpose without re-entering the demand."""
	doc, state = _load(name, lock=True)
	approval = state.get(KEY)
	if not can_revise(doc, state):
		terms.denied()
	if not employee_owner(doc):
		rec.require_write_scope(doc, state)
	if revision != approval["revision"]:
		terms.fail("The demand has changed. Open its current revision before approving.")
	changes = terms.rows(lines or [], empty=True)
	if (title or changes) and doc.source_type != "Manual":
		terms.fail("Revise the original application before changing its purchase demand.")
	previous_title = doc.title
	if title is not None:
		doc.title = terms.plain(title, required=True)
	seen = set()
	for row in changes:
		key = terms.plain(row.get("key"), required=True)
		if key in seen or set(row) - {"key", "qty", "specification"}:
			terms.fail("Invalid sourcing correction.")
		seen.add(key)
		line = terms.by_key(state["lines"], "key", key)
		if "qty" in row:
			line["qty"] = terms.number(row["qty"], "qty", positive=True)
		if "specification" in row:
			line["specification"] = terms.plain(row["specification"], limit=8000)
	removed = []
	if replace_lines:
		if not (
			seen and approval["state"] == RETURNED and (state.get("allocation") or {}).get("sales_order")
		):
			terms.fail("Keep at least one original line of the returned trade demand.")
		removed = [line for line in state["lines"] if line["key"] not in seen]
		state["lines"] = [line for line in state["lines"] if line["key"] in seen]
	if state.get("service"):
		line = state["lines"][0]
		description = (line.get("specification") or "").removeprefix(f"{previous_title} · ")
		line["item_name"] = doc.title
		line["specification"] = f"{doc.title} · {terms.plain(description, required=True, limit=7500)}"
	changed = basis(doc, state) != approval["basis"]
	if not changed and approval["state"] != RETURNED:
		terms.fail("Revise a demand or resubmit one that was returned.")
	if doc.source_type == "OA":
		rec.assert_current(doc, state)
	open_review(doc, state)
	rec.persist(
		doc, state, "submit_demand", demand=state[KEY], **({"removed_lines": removed} if removed else {})
	)
	return _review_details(doc, state)


def _load(name, *, lock=False):
	name = terms.plain(name, required=True)
	doc = rec.request_doc(name, lock=lock)
	return doc, json.loads(doc.payload)


def _review_request(name, *, lock=False):
	from .procurement_sourcing_queue import excluded_native

	doc, state = _load(name, lock=lock)
	if not _reviewer_allowed(doc, state, lock=lock) or doc.name in excluded_native():
		terms.denied()
	return doc, state


def _review_details(doc, state):
	from .procurement_sourcing_read import aligned_specs

	ref = state.get("source_ref")
	source = (
		{"source_name": doc.source_name}
		if doc.source_type == "Material Request"
		and frappe.has_permission("Material Request", "read", doc.source_name, throw=False)
		else {}
	)
	if doc.source_type == "OA" and isinstance(ref, dict):
		from .purchase_source_contract import dingtalk_approval_url

		source = {
			"source_ref": {"business_id": ref.get("business_id")},
			"source_url": dingtalk_approval_url(ref.get("process_instance_id"), identity=ref),
		}
	summary = _summary(doc, state)
	return {
		**summary,
		**source,
		"approval_flow": progress(doc, state),
		"lines": list(_review_lines(state["lines"], aligned_specs([(doc, state)]).get(doc.name, {}))),
		"can_decide_demand": bool((summary["demand_approval"] or {}).get("can_review")),
	}
