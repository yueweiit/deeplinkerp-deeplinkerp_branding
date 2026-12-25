"""Private record storage. Native CRUD does not confer sourcing or approval authority."""

import hashlib
import json
from copy import deepcopy
from functools import wraps
from uuid import uuid4

import frappe
from frappe.permissions import get_user_permissions
from frappe.utils import now

from ..deeplinkerp_branding.doctype.dlp_sourcing_request.dlp_sourcing_request import active_write
from .procurement_sourcing_terms import denied, fail, valid_offer

REQUEST = "DLP Sourcing Request"
ORDER_LINK = "DLP Sourcing Order"
NATIVE = {"OA": "OA Purchase Request", "Material Request": "Material Request"}


def atomic(action):
	@wraps(action)
	def run(*args, **kwargs):
		session = frappe.local.purchase_session
		attempts = 3 if session.depth == 1 and not frappe.db.transaction_writes else 1
		for attempt in range(attempts):
			epoch = session.epoch
			point = "sourcing_" + uuid4().hex
			response, messages = deepcopy(frappe.response), list(frappe.message_log)
			frappe.db.savepoint(point)
			try:
				result = action(*args, **kwargs)
				if session.epoch != epoch:
					# A native controller restarted. Its new transaction no longer owns the request locks.
					frappe.db.rollback()
					fail("The native transaction restarted. Retry the complete sourcing action.")
			except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
				# InnoDB 1020/1213 may already have rolled back the whole transaction and its savepoints.
				if session.poisoned:
					raise
				frappe.db.rollback()
				if attempt + 1 == attempts or frappe.db.transaction_writes:
					raise
				frappe.response.clear()
				frappe.response.update(response)
				frappe.message_log[:] = messages
				continue
			except Exception:
				if session.epoch == epoch and not session.poisoned:
					frappe.db.rollback(save_point=point)
				raise
			frappe.db.release_savepoint(point)
			return result

	return run


def key_for(kind, source):
	token = hashlib.sha256(f"{kind}:{source}".encode()).hexdigest() if source else uuid4().hex
	return "DLP-SR-" + token[:28]


def encode(value):
	return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True, separators=(",", ":"))


def require_buyer():
	from .procurement_group_routes import buyer

	if frappe.session.user in (None, "Guest") or not buyer():
		denied()


def can_write(user=None):
	return bool(frappe.has_permission("Purchase Order", "create", user=user))


def can_quote(doc, state):
	"""Narrow the existing buyer scope. Approving a selection never requires handling it."""
	from . import procurement_group_routes as routes
	from .procurement_demand_approval import quote_eligible

	people = routes.configured(doc, state, "quote")
	user = frappe.session.user
	if state.get("execution"):
		from .bu_procurement import eligible_buyer

		return bool(doc.eligible and user in people and eligible_buyer(user))
	return not people or (user in people and quote_eligible(doc, user))


def admin_price_entry(doc, state):
	"""Administrator may price an approved demand without becoming its assigned buyer."""
	from . import procurement_demand_approval as demand

	return bool(
		frappe.session.user == "Administrator"
		and doc.eligible
		and state.get(demand.KEY)
		and doc.status in ("Sourcing", "Rejected")
		and demand.approved(doc, state)
	)


def admin_rehearsal():
	return (
		frappe.session.user == "Administrator"
		and frappe.local.site.startswith("test-")
		and frappe.local.site.endswith(".localhost")
		and bool(frappe.conf.get("allow_tests"))
		and frappe.conf.get("procurement_admin_rehearsal") == 1
	)


def is_manager():
	return frappe.session.user not in (None, "Guest") and "Purchase Manager" in frappe.get_roles()


def can_resolve():
	return "Purchase Manager" in frappe.get_roles() and not get_user_permissions(frappe.session.user).get(
		"Company"
	)


def visible_before_signing(doc):
	from .bu_procurement import assigned_buyer, eligible_buyer
	from .procurement_group_routes import buyer

	if not (
		doc.get("group_request") and doc.get("source_type") == "Manual" and doc.get("payload") and buyer()
	):
		return False
	state = json.loads(doc.payload)
	if not state.get("unit") or (state.get("service") or {}).get("executing_unit"):
		return False
	if state.get("purchase_type") == "Service" and frappe.session.user not in (
		"Administrator",
		doc.get("owner"),
	):
		return assigned_buyer(state) == frappe.session.user and eligible_buyer(frappe.session.user)
	return True


def visible(doc):
	if (
		not doc.company
		and doc.get("group_request")
		and doc.get("source_type") == "Manual"
		and doc.get("payload")
	):
		return visible_before_signing(doc)
	if doc.company:
		allowed = get_user_permissions(frappe.session.user).get("Company", [])
		if (allowed and doc.company not in {p.doc for p in allowed}) or not frappe.has_permission(
			"Company", "read", doc=doc.company
		):
			return False
	elif not can_resolve():
		return False
	if doc.get("group_request"):
		from .procurement_group_routes import scope_allows

		if not scope_allows(doc.beneficiary_company):
			return False
	# OA read includes private finance fields. The company-scoped purchasing projection
	# is a different authorization boundary; never grant/open the entire OA document.
	return doc.source_type != "Material Request" or bool(
		frappe.has_permission("Material Request", "read", doc=doc.source_name)
	)


def request_doc(name, *, lock=False):
	if lock:
		# Intake, confirmation and conversion take the native source lock first.
		src = frappe.db.get_value(REQUEST, name, ["source_type", "source_name"], as_dict=True)
		if src and src.source_type in NATIVE:
			frappe.db.get_value(NATIVE[src.source_type], src.source_name, "name", for_update=True)
		elif src and src.source_type == "Manual" and src.source_name:
			# Linked trade requests serialize on the same order as new applications.
			frappe.db.get_value("Sales Order", src.source_name, "name", for_update=True)
	return frappe.get_doc(REQUEST, name, for_update=lock)


def load_request(name, *, write=False, quote=False, price_only=False):
	require_buyer()
	if write and not can_write():
		denied()
	doc = request_doc(name, lock=write)
	if not visible(doc):
		denied()
	state = json.loads(doc.payload)
	# Demand intake and corrections before approval keep their existing access rules.
	if (
		(quote or price_only)
		and (doc.eligible or state.get("execution"))
		and not can_quote(doc, state)
		and not (price_only and admin_price_entry(doc, state))
	):
		denied()
	if write:
		from .procurement_sourcing_queue import managed

		if (
			doc.source_type == "OA"
			and doc.status != "Ordered"
			and not state.get("oa_handoff")
			and managed(doc.source_name)
		):
			fail("This historical requisition is read-only.")
		require_write_scope(doc, state)
	return doc, state


def require_write_scope(doc, state):
	"""Writes act on the entire current plan, never on a filtered read projection."""
	from .procurement_sourcing_read import MR, PO, _Prices, _Scope

	scope = _Scope({doc.company} if doc.company else set())
	tables = (PO, MR) if doc.source_type == MR else (PO,)
	if not scope.visible([doc]) or any(
		"items" not in scope.fields(dt) or not {"item_code", "qty", "uom"} <= scope.fields(dt + " Item", dt)
		for dt in tables
	):
		denied()
	prices = _Prices(scope, [state])
	if not state["lines"] and not prices.unmapped:
		denied()
	for line in state["lines"]:
		if not prices.item_allowed(line) or (
			line.get("source") and not prices.item_allowed(line["source"], raw=True)
		):
			denied()
	# An unverified vendor string in the original evidence is not a registered offer.
	for offer in state["offers"]:
		if valid_offer(offer) and (not prices.quote_fields or not prices.disclosed(doc, offer)):
			denied()


def persist_user_terms(doc, state, action, **details):
	# New/corrected lines and native quote links must also remain in scope.
	require_write_scope(doc, state)
	return persist(doc, state, action, **details)


def new_request(kind, source=None):
	doc = frappe.new_doc(REQUEST)
	doc.request_key = key_for(kind, source)
	doc.source_name = source
	doc.source_type = kind
	doc.eligible = 1
	doc.status = "Sourcing"
	return doc, {"audit": [], "offers": [], "lines": [], "participants": []}


def persist(doc, state, action, **details):
	if state.get("agency") and action in ("correct_material_code", "confirm_item", "submit_demand"):
		from .procurement_agency import mark_changed

		mark_changed(state)
	if (state.get("service") or {}).get("executing_unit"):
		from .service_notices import record_assignment

		record_assignment(doc, state, details)
	state["audit"].append({"action": action, "by": frappe.session.user, "at": now(), "details": details})
	doc.payload = encode(state)
	token = active_write.set(doc)
	try:
		# This private DocType has no client CRUD. All commands authorize before reaching here.
		doc.save(ignore_permissions=True)
	finally:
		active_write.reset(token)
	return doc.name


def editable(doc):
	if not doc.eligible or doc.status == "Ordered" or doc.orders:
		fail("This sourcing request is frozen.")


def reopen(doc, state):
	from .procurement_agency import mark_changed

	editable(doc)
	mark_changed(state)
	doc.status = "Sourcing"
	state.pop("submission", None)
	state.pop("decision", None)


def selection_makers(doc, state):
	return {
		doc.owner,
		frappe.session.user,
		*state["participants"],
		*(o.get("by") for o in state["offers"]),
		*(line.get("selected_by") for line in state["lines"]),
	}


def selection_conflict(doc, state, user):
	from .bu_procurement import assigned_buyer
	from .procurement_demand_approval import original_requester

	return (
		user in state["submission"].get("makers", [])
		or original_requester(doc, state, user)
		or user == assigned_buyer(state)
	)


def award_eligible(doc, state, user):
	from .procurement_demand_approval import eligible_user, subject

	if user not in state["submission"]["approvers"] or selection_conflict(doc, state, user):
		return False
	if state.get("unit"):
		from .bu_procurement import active, award_reviewers, goods_award

		if goods_award(state):
			# Both the submitted list and the current named assignment must still authorize the user.
			return user in award_reviewers(state["unit"])
		return bool(active(user) and "Purchase Manager" in frappe.get_roles(user))
	return eligible_user(subject(doc), user)


def decision_allowed(doc, state):
	from .procurement_demand_approval import approved, reviewer_companies

	submission = state.get("submission") or {}
	if not (
		doc.eligible and doc.status == "Pending Approval" and submission.get("by") and approved(doc, state)
	):
		return False
	user = frappe.session.user
	routing = submission.get("routing") or {}
	if "approvers" in submission:
		return award_eligible(doc, state, user)
	if routing.get("rehearsal"):
		return admin_rehearsal()
	if selection_conflict(doc, state, user):
		return False
	if doc.get("group_request"):
		return user == "Administrator" or (
			doc.beneficiary_company in reviewer_companies() and routing.get("boss") == user
		)
	return is_manager()


def submission_id(state):
	submission = state.get("submission")
	if not submission:
		return None
	return submission.get("submission_id") or hashlib.sha256(encode(submission).encode()).hexdigest()


def assert_current(doc, state=None, *, check_payment=False):
	if doc.source_type == "Manual" and state and (state.get("allocation") or {}).get("sales_order"):
		from .bu_procurement import check_trade_qty

		check_trade_qty(doc, state)
	elif doc.source_type == "OA":
		from .procurement_sourcing_intake import assert_current as assert_current_oa

		source = frappe.get_doc("OA Purchase Request", doc.source_name)
		if historical_order(source):
			fail("The original application already has a purchase order.")
		if state and state.get("oa_handoff"):
			from .procurement_sourcing_handoff import assert_current as assert_handoff

			return assert_handoff(doc, source, state, check_payment=check_payment)
		assert_current_oa(doc.source_name, doc.source_version)
	elif doc.source_type == "Material Request":
		from .procurement_sourcing_sources import check_shortage

		check_shortage(doc)


def historical_order(source):
	if source.get("purchase_order"):
		return True
	return frappe.get_meta("Purchase Order").has_field("custom_oa_purchase_expense") and bool(
		frappe.db.exists("Purchase Order", {"custom_oa_purchase_expense": source.name})
	)
