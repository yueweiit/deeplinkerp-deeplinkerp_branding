"""Permission-scoped purchasing views. The private OA document and audit snapshots are never returned."""

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import frappe
from frappe.model import get_permitted_fields
from frappe.model.meta import get_field_precision
from frappe.permissions import (
	get_allowed_docs_for_doctype,
	get_doc_permissions,
	get_role_permissions,
	get_user_permissions,
)
from frappe.share import get_shared
from frappe.utils import today

from . import procurement_demand_approval as demand
from . import procurement_source_kind as kinds
from . import procurement_sourcing_queue as worklist
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_source_contract as contract
from . import purchase_source_service as source_service
from .procurement_sourcing_quotations import current_reference, requires_submitted_quotation
from .purchase_payment_service import _RecordReader, can_read_fields

PO, SQ, MR = "Purchase Order", "Supplier Quotation", "Material Request"
HEADERS = (
	"name",
	"title",
	"status",
	"source_type",
	"source_name",
	"source_version",
	"company",
	"currency",
	"due_date",
	"eligible",
	"modified",
	"group_request",
	"beneficiary_company",
)
LINE_FIELDS = {
	"item_code": "item_code",
	"item_name": "item_name",
	"specification": "description",
	"qty": "qty",
	"uom": "uom",
	"warehouse": "warehouse",
}
OFFER_FIELDS = (
	"id",
	"line_key",
	"supplier",
	"currency",
	"rate",
	"valid_until",
	"unit_extra",
	"lead_days",
	"origin",
	"by",
	"note",
	"supplier_quotation",
	"supplier_quotation_item",
	"monthly",
)


@dataclass
class _View:
	summary: dict
	lines: list
	offers: list
	inactive: list
	all_items: bool
	complete: bool


def queue(
	status,
	source_type,
	start,
	page_length,
	company,
	search,
	coverage,
	erp_quotes=False,
	desk_stage=None,
	purchase_type=None,
	*,
	ledger=False,
	award_inbox=False,
	quote_picker=None,
):
	rec.require_buyer()
	if (
		purchase_type not in (None, "", "Production", "Daily", "Trade", "Projects", "Service")
		or start < 0
		or not 1 <= page_length <= 100
		or coverage not in (None, "", "zero", "partial", "full")
		or desk_stage
		not in (None, "demand", "quote", "compare", "award", "service_quote", *worklist.ARCHIVES)
		or (desk_stage == "service_quote" and purchase_type != "Service")
	):
		terms.fail("Invalid sourcing queue filters.")
	search = (terms.plain(search) or "").casefold()
	scope = _Scope(None)
	writable = rec.can_write()
	filters = {k: v for k, v in (("status", status), ("source_type", source_type)) if v}
	archive = desk_stage in worklist.ARCHIVES
	excluded = None
	unavailable = set()
	if purchase_type in ("Service", "Trade"):
		filters["source_type"] = "Manual"
	if not archive and status != "Ordered":
		filters.update(eligible=1, status=status or ["!=", "Ordered"])
		if purchase_type not in ("Service", "Trade") and (
			excluded := worklist.excluded_native(unavailable=unavailable)
		):
			filters["name"] = ["not in", sorted(excluded)]
		if award_inbox:
			filters["group_request"] = ["is", "not set"]
		elif quote_picker == "form":
			filters["status"] = ["in", ["Sourcing", "Rejected"]]
		elif ledger:
			# Closed sources leave the work queue. Completed requests remain in the ledger.
			filters = {"source_type": "Manual"} if purchase_type in ("Service", "Trade") else {}
		elif desk_stage == "demand":
			filters.pop("eligible", None)
		elif desk_stage in ("quote", "compare", "service_quote"):
			filters["status"] = ["in", ["Sourcing", "Rejected"]]
		elif desk_stage == "award":
			filters["status"] = ["in", ["Pending Approval", "Approved"]]
	company_filters = [["company", "in", sorted(scope.companies)]] if scope.companies else []
	if not company:
		company_filters.append(["company", "is", "not set"])

	def project(pairs):
		prices = _Prices(scope, [state for _, state in pairs])
		specifications = _source_specs(pairs, scope)
		for doc, state in pairs:
			if (
				not state.get("service")
				and not doc.get("ding_stage")
				and doc.status != "Ordered"
				and any(kinds.line_is_service(line, prices.service_items) for line in state["lines"])
			):
				continue
			review = state.get(demand.KEY)
			if (ledger or desk_stage == "demand") and not (
				doc.eligible or review or doc.get("ding_stage") or doc.status == "Ordered"
			):
				continue
			if (
				quote_picker or desk_stage in ("quote", "compare", "award", "service_quote")
			) and not demand.approved(doc, state):
				continue
			view = prices.project(doc, state, specifications.get(doc.name))
			if (
				view
				and desk_stage in ("quote", "compare")
				and ((desk_stage == "compare") != (view.summary["coverage"] == "full"))
			):
				continue
			if not view or (
				coverage and (coverage != view.summary["coverage"] or doc.get("ding_stage") == "unconfirmed")
			):
				continue
			preview = _item_preview(view, search, limit=None if ledger else 3)
			if preview is None:
				continue
			actions = []
			if ledger or (
				desk_stage in ("demand", "service_quote")
				and doc.status in ("Sourcing", "Rejected")
				and view.lines
			):
				actions = _actions(doc, state, view, prices, writable)
			if quote_picker:
				if row := _quote_row(doc, state, view, actions, preview, quote_picker):
					yield row
				continue
			yield {
				**view.summary,
				"item_preview": preview,
				**(
					{
						"actions": actions,
						"all_items": view.all_items,
						**(
							{
								"submission_id": rec.submission_id(state),
								"creates_orders": bool(state["submission"].get("split_on_approval")),
							}
							if award_inbox and "decide_selection" in actions
							else {}
						),
						"needs_codes": bool(
							review
							and ("confirm_item" in actions or "correct_request" in actions)
							and any(not line["item_code"] for line in view.lines)
						),
						"applicant": doc.get("applicant") if view.all_items else None,
						"reviewers": demand.reviewers(doc, state) if view.all_items else [],
						"buyers": demand.quote_names(doc, state) if view.all_items else [],
						"oa_creator_source": doc.source_name
						if view.all_items and doc.source_type == "OA" and state.get("oa_handoff")
						else None,
						"requester": (
							state.get("requester")
							or (doc.get("owner") if doc.source_type == "Manual" else None)
						)
						if view.all_items
						else None,
						"can_revise": bool(
							view.all_items
							and view.summary["demand_state"] == demand.RETURNED
							and demand.can_revise(doc, state)
						),
						"originator": (
							doc.get("originator") or (state.get("oa_handoff") or {}).get("originator_user_id")
						)
						if view.all_items
						else None,
					}
					if ledger
					else {}
				),
				"can_review_selection": bool(state.get("service") and rec.decision_allowed(doc, state)),
				"submission_entry": next(
					(a for a in actions if a in ("continue_purchase", "start_demand_review")), None
				),
				"quote_entry": "save_offer"
				if "save_offer" in actions and view.summary["demand_state"] == demand.APPROVED
				else None,
			}

	rows, offset = [], 0
	end = start + page_length
	while company_filters and not archive:
		batch = frappe.get_all(
			rec.REQUEST,
			fields=[*HEADERS, "creation", "owner", "payload"],
			filters=filters,
			or_filters=company_filters,
			order_by="creation desc, name asc",
			limit_start=offset,
			limit_page_length=64,
		)
		pairs = [
			(doc, json.loads(doc.payload))
			for doc in scope.visible(batch)
			if not (ledger and doc.status != "Ordered" and excluded and doc.name in excluded)
			if not company or (doc.get("beneficiary_company") or doc.company) == company
		]
		if award_inbox:
			pairs = [
				(doc, state) for doc, state in pairs if "approvers" not in (state.get("submission") or {})
			]
		elif not quote_picker:
			pairs = [
				(doc, state)
				for doc, state in pairs
				if (
					_purchase_type(doc, state) == purchase_type if purchase_type else not state.get("service")
				)
			]
		if pairs:
			rows.extend(project(pairs))
		if len(batch) < 64 or (not ledger and len(rows) > end):
			break
		offset += len(batch)
	dingtalk_unavailable = False
	unreadable = []
	if (
		not award_inbox
		and not (ledger and purchase_type == "Production")
		and purchase_type not in ("Service", "Trade")
		and (archive or desk_stage in (None, "demand"))
		and not erp_quotes
		and company_filters
		and source_type in (None, "", "OA")
		and status in (None, "", "Sourcing", "Pending Approval", "Rejected")
		and coverage in (None, "", "zero")
	):
		try:
			options = dict(scope=scope, company_filter=company, unreadable=unreadable)
			pairs = (
				worklist.archived_sources(stage=desk_stage, **options)
				if archive
				else worklist.open_sources(**options)
			)
			pending = [
				(doc, state)
				for doc, state in pairs
				if (not purchase_type or state.get("purchase_type") == purchase_type)
				and (not status or status == doc.status)
				and not (desk_stage == "history" and doc.get("ding_stage") == "service")
			]
		except Exception:
			frappe.log_error(title="Procurement queue: DingTalk read failed")
			pending, dingtalk_unavailable = [], True
		visible = {d.name for d in scope.visible([d for d, _ in pending])}
		if visible:
			rows.extend(project([(d, s) for d, s in pending if d.name in visible]))
			# Both sources use the site's wall clock. Break timestamp ties deterministically before slicing.
			rows.sort(key=lambda r: r["name"])
			rows.sort(key=lambda r: str(r["requested_at"] or ""), reverse=True)
	if ledger:
		return {
			"rows": rows,
			"excluded": excluded,
			"unavailable": unavailable,
			"dingtalk_unavailable": dingtalk_unavailable,
			"dingtalk_partial": bool(unreadable),
		}
	actions = ["create_manual"] if writable else []
	if desk_stage in ("quote", "compare", "award") and demand.reviewer_companies():
		actions.append("review_goods")
	show_reviews = desk_stage in ("demand", "service_quote", *worklist.ARCHIVES) or status == "Ordered"
	stream = "Service" if purchase_type == "Service" or desk_stage == "service" else "Goods"
	pending = (
		demand.pending_reviews(excluded, unavailable=unavailable, stream=stream) if show_reviews else None
	)
	if pending is not None:
		actions.append("review_demand")
		reviewable = {doc.name for doc, _ in pending}
		for row in rows[start:end]:
			row["can_review_demand"] = row["name"] in reviewable
	return {
		"rows": rows[start:end],
		"has_more": len(rows) > end,
		"actions": actions,
		"review_count": len(pending) if pending is not None else None,
		"review_unavailable": bool(unavailable),
		"dingtalk_unavailable": dingtalk_unavailable or bool(unavailable),
		"dingtalk_partial": bool(unreadable),
	}


def _quote_row(doc, state, view, actions, preview, mode):
	if not doc.eligible or not view.all_items or not view.lines or not (doc.company or state.get("unit")):
		return
	ready = sum(1 for line in view.lines if line["item_code"] and line["qty"] and line["uom"])
	editable = "save_offer" in actions and ready > 0
	frozen = doc.status not in ("Sourcing", "Rejected")
	# Expired prices no longer cover open work but remain evidence after selection.
	offers = view.offers + view.inactive if frozen else view.offers
	if not editable:
		if mode == "form" or (not offers and (frozen or not state.get(demand.KEY))):
			return
		if frappe.session.user != "Administrator" and not rec.can_quote(doc, state):
			return
	row = dict(
		quote_source(view.summary, state, demand.quote_names(doc, state)),
		item_preview=preview,
		due_date=view.summary.get("due_date"),
	)
	if mode == "list":
		if frozen:
			row["quoted_count"] = len({o["line_key"] for o in offers})
		row.update(
			can_quote=editable,
			quoted=frozen or view.summary["coverage"] == "full",
			missing_count=len(view.lines) - ready,
			suppliers=sorted({o["supplier"] for o in offers}),
		)
	return row


def quote_source(summary, state, buyers):
	return dict(
		name=summary["name"],
		title=summary.get("title") or summary["first_item_name"],
		folio=(summary.get("source_ref") or {}).get("business_id"),
		company=summary.get("company"),
		quoted_count=summary["quoted_count"],
		purchase_type=summary["purchase_type"],
		unit=summary.get("unit"),
		buyers=buyers,
		buying_unit=(state.get("allocation") or {}).get("unit"),
		line_count=summary["line_count"],
	)


def _purchase_type(doc, state):
	return worklist.request_type(doc, state)


def detail(doc, state):
	rec.require_buyer()
	scope = _Scope({doc.company} if doc.company else set())
	if not scope.visible([doc]):
		terms.denied()
	history = list(_audit_facts(state["audit"]))
	native_orders = _documents(PO, {r.purchase_order for r in doc.orders if r.purchase_order})
	order_items = [r for order in native_orders.values() for r in order.get("items")]
	prices = _Prices(scope, [state], [*history, *native_orders.values(), *order_items])
	if (
		not state.get("service")
		and not doc.get("ding_stage")
		and doc.status != "Ordered"
		and any(kinds.line_is_service(line, prices.service_items) for line in state["lines"])
	):
		doc.ding_stage = "service"
	view = prices.project(doc, state, _source_specs([(doc, state)], scope).get(doc.name))
	if not view:
		terms.denied()
	orders = []
	for order in native_orders.values():
		if (
			view.all_items
			and order.company == doc.company
			and order.supplier in prices.suppliers
			and {"supplier", "currency", "items"} <= scope.fields(PO)
			and scope.allowed("Currency", order.currency)
			and all(r.item_code in prices.items for r in order.get("items"))
		):
			orders.append({"name": order.name, "supplier": order.supplier, "currency": order.currency})
			if frappe.conf.get("procurement_settlement_start"):
				from .procurement_acceptance import order_facts

				orders[-1]["receiving"] = order_facts(order)
				if state.get("trade_payment") and frappe.has_permission("Payment Entry", "read"):
					orders[-1]["receiving"]["trade_payable"] = True
			if state.get("service"):
				from .procurement_services import order_progress

				orders[-1].update(order_progress(doc, state, order))
	complete = (
		view.complete and len(orders) == len(doc.orders) and all(prices.disclosed(doc, f) for f in history)
	)
	if not complete:
		for row in [*view.offers, *view.inactive]:
			row["note"] = None
		for line in view.lines:
			line["selection_reason"] = None
	writable = rec.can_write()
	actions = _actions(doc, state, view, prices, writable)
	if "select_offer" in actions and not state.get("service"):
		_split_precision(view.lines)
	if writable and complete and state.get("purchase_type") == "Trade":
		from .bu_procurement import can_set_trade_payment

		if can_set_trade_payment(doc, state):
			actions.append("set_trade_payment")
			view.summary["trade_payment_version"] = str(doc.modified)
	plan = state.get("supplier_plan")
	if plan and view.all_items:
		defaults = set(plan["default_ids"])
		for line in view.lines:
			if line["selected_offer"] in defaults:
				line["use_default_supplier"] = True
		view.summary["assigned_by_line"] = plan["ids"] == [
			part["offer_id"] for line in view.lines for part in terms.selected_parts(line)
		]
	if (
		writable
		and view.all_items
		and state.get(demand.KEY)
		and not state.get("service")
		and doc.source_type in ("Manual", "OA")
		and not doc.orders
		and not doc.get("ding_stage")
		and doc.status in ("Sourcing", "Rejected", "Pending Approval", "Approved")
		and {"item_code", "item_name", "description", "uom"} <= scope.fields(PO + " Item", PO)
		and rec.can_quote(doc, state)
	):
		from .procurement_sourcing_bulk import _kind

		for line in view.lines:
			if line["item_code"] and line["uom"] and _kind(line) == "Material":
				line["can_recode"] = True
		if any(line.get("can_recode") for line in view.lines):
			actions.append("correct_material_code")
	if state.get("agency") and complete:
		from . import procurement_agency as agency

		view.summary["internal_quote"] = agency.public(state["agency"])
		view.summary["internal_history"] = [agency.public({"quote": q}) for q in state["agency"]["history"]]
		if orders:
			from .bu_directory import access

			view.summary["agency_finance"] = access().finance
	return {
		**view.summary,
		"lines": view.lines,
		"offers": view.offers,
		"inactive_offers": view.inactive,
		"orders": orders,
		"actions": actions,
		"quote_defaults": _quote_defaults(doc, view, prices) if "save_offer" in actions else {},
		"quote_precision": min(
			get_field_precision(frappe.get_meta(SQ + " Item").get_field(k), currency=doc.currency)
			for k in ("rate", "price_list_rate", "net_rate")
		)
		if "save_offer" in actions
		else None,
		"can_recheck_dingtalk": view.all_items
		and bool(state.get("oa_handoff") and not doc.orders and rec.can_write()),
		"demand_approval": demand.status(doc, state) if view.all_items else None,
		"approval_flow": demand.progress(doc, state) if view.all_items else None,
		"award_preview": demand.award_preview(doc, state) if "submit_selection" in actions else [],
		"can_revise_demand": view.all_items and demand.can_revise(doc, state),
		"requires_submitted_quotation": requires_submitted_quotation(),
		"audit": _audit(state["audit"], complete),
		"submission_id": rec.submission_id(state)
		if "decide_selection" in actions or "create_draft_orders" in actions
		else None,
		"submitted_by": (state.get("submission") or {}).get("by"),
		"decided_by": (state.get("decision") or {}).get("by"),
	}


def _split_precision(lines):
	from .inventory_detail_service import is_count_uom
	from .procurement_sourcing_bulk import PIECES, _normal

	# Imported bilingual piece units may not have the native whole-number flag.
	units = {line["uom"] for line in lines if line.get("uom")}
	whole = {u for u in units if _normal(u) in PIECES or is_count_uom(u)}
	if remaining := units - whole:
		whole.update(
			frappe.get_all(
				"UOM", filters={"name": ["in", sorted(remaining)], "must_be_whole_number": 1}, pluck="name"
			)
		)
	precision = min(
		9, *(get_field_precision(frappe.get_meta(dt + " Item").get_field("qty")) for dt in (SQ, PO))
	)
	for line in lines:
		line["split_precision"] = 0 if line.get("uom") in whole else precision


class _Scope:
	def __init__(self, companies):
		self.permissions = get_user_permissions(frappe.session.user)
		self.companies = set(_documents("Company", companies))
		self.beneficiaries = None
		if allowed := self.permissions.get("Company"):
			self.companies.intersection_update(p.doc for p in allowed)
		self.unassigned = rec.can_resolve()
		self.columns = {}
		self.restrictions = {}

	def visible(self, docs):
		mrs = _documents(MR, {d.source_name for d in docs if d.source_type == MR})
		if any(d.get("group_request") for d in docs) and self.beneficiaries is None:
			self.beneficiaries = set(_documents("Company", None))
			if self.permissions.get("Company"):
				self.beneficiaries.intersection_update(p.doc for p in self.permissions["Company"])
		return [
			d
			for d in docs
			if (not d.company and rec.visible_before_signing(d))
			or (
				(not d.get("group_request") or d.beneficiary_company in self.beneficiaries)
				and (d.company in self.companies if d.company else self.unassigned)
				and (
					d.source_type != MR or (d.source_name in mrs and mrs[d.source_name].company == d.company)
				)
			)
		]

	def allowed(self, master, name):
		if master not in self.restrictions:
			rules = self.permissions.get(master, [])
			self.restrictions[master] = [
				set(ids) for dt in (master, PO, SQ) if (ids := get_allowed_docs_for_doctype(rules, dt))
			]
		return all(name in ids for ids in self.restrictions[master])

	def fields(self, dt, parent=None):
		key = (dt, parent)
		if key not in self.columns:
			meta = frappe.get_meta(dt)
			fields = set(get_permitted_fields(dt, parenttype=parent, permission_type="read"))
			if meta.has_field("items") and can_read_fields(dt, {"items"}):
				fields.add("items")
			fields.difference_update(f.fieldname for f in meta.fields if f.hidden)
			fields.difference_update(f.fieldname for f in meta.get_masked_fields())
			self.columns[key] = fields
		return self.columns[key]


def _documents(dt, names):
	"""Batch both list ACLs and document ACLs (including child-link restrictions and explicit shares)."""
	if names == set() or not frappe.has_permission(dt, "read"):
		return {}
	filters = {"name": ["in", sorted(names)]} if names is not None else {}
	candidates = frappe.get_list(dt, filters=filters, pluck="name", limit_page_length=0, order_by="name")
	reader = _RecordReader()
	reader.preload(dt, candidates)
	docs = {name: doc for name in candidates if (doc := reader.docs.get((dt, name))) is not None}
	if frappe.session.user != "Administrator":
		denied = {
			name for name, doc in docs.items() if not get_doc_permissions(doc, ptype="read").get("read")
		}
		if denied:
			denied.difference_update(
				get_shared(dt, rights=["read"], filters=[["share_name", "in", sorted(denied)]])
			)
			for name in denied:
				del docs[name]
	return docs


def _source_specs(pairs, scope):
	if "description" not in scope.fields(PO + " Item", PO):
		return {}
	return aligned_specs(pairs)


def aligned_specs(pairs):
	"""Read the existing bilingual OA projection without changing signed demand revisions."""
	requests = {
		doc.source_name: (doc.name, state)
		for doc, state in pairs
		if doc.source_type == "OA"
		and (doc.get("ding_stage") == "ready" or state.get("oa_handoff"))
		and not state.get("source_scope_incomplete")
	}
	field = source_service.SOURCE_FIELD
	if not requests or not frappe.get_meta(source_service.DOCTYPE).has_field(field):
		return {}
	result = {}
	for row in frappe.get_all(
		source_service.DOCTYPE,
		filters={"name": ["in", list(requests)]},
		fields=["name", field],
		limit_page_length=0,
	):
		name, state = requests[row.name]
		try:
			source = source_service._json(row.get(field))
		except (TypeError, ValueError):
			continue
		ref = state.get("source_ref") or {}
		if (
			not isinstance(source, dict)
			or source.get("ambiguous_purchase_tables")
			or not ref.get("business_id")
			or source.get("business_id") != ref["business_id"]
		):
			continue
		result[name] = _matching_specs(state["lines"], source.get("items"))
	return result


def _matching_specs(lines, items):
	# The two parsers can use different units (e.g. 个 and pcs). Require the entire
	# ordered sequence of original names, codes and quantities to agree.
	if not isinstance(items, list) or len(items) != len(lines):
		return {}
	result = {}
	for index, (line, item) in enumerate(zip(lines, items, strict=False), 1):
		original = line.get("source") or {}
		if (
			not isinstance(item, dict)
			or line.get("key") != f"goods:{index}"
			or not original.get("qty")
			or not (original.get("item_name") or original.get("item_code"))
			or any(
				str(original.get(k) or "").strip() != str(item.get(k) or "").strip()
				for k in ("item_code", "item_name")
			)
		):
			return {}
		try:
			if Decimal(str(item.get("qty"))) != Decimal(str(original["qty"])):
				return {}
		except InvalidOperation:
			return {}
		spec = item.get("specification")
		if isinstance(spec, str) and not kinds.placeholder_item_code(spec):
			result[line["key"]] = spec.strip()
	return result


class _Prices:
	def __init__(self, scope, states, history=()):
		self.scope = scope
		facts = list(history)
		source_suppliers = set()
		for state in states:
			facts.extend(state["offers"])
			for line in state["lines"]:
				source = line.get("source") or {}
				if label := source.get("supplier"):
					source_suppliers.add(label)
				facts.extend((line, source))
		self.suppliers = _documents(
			"Supplier", {s for f in facts if (s := f.get("supplier")) and scope.allowed("Supplier", s)}
		)
		self.quotes = _documents(
			SQ, {q for f in facts for k in ("supplier_quotation", "price_source") if (q := f.get(k))}
		)
		self.rows = {(q.name, r.name): r for q in self.quotes.values() for r in q.get("items") or []}
		codes = {code for f in facts if (code := f.get("item_code"))}
		codes.update(r.item_code for r in self.rows.values() if r.item_code)
		names = _item_names(codes)
		readable = _documents(
			"Item", {name for name in names.values() if name and scope.allowed("Item", name)}
		)
		groups = kinds.service_groups() if readable else set()
		self.service_items = {name.casefold() for name, item in readable.items() if item.item_group in groups}
		self.items = {code: name for code, name in names.items() if name in readable}
		self.item_labels = (
			{name: doc.item_name for name, doc in readable.items()}
			if "item_name" in scope.fields("Item")
			else {}
		)
		self.quotes = {
			name: q
			for name, q in self.quotes.items()
			if all(r.item_code in self.items for r in q.get("items"))
		}
		self.unmapped = (
			frappe.has_permission("Item", "read", throw=False)
			and scope.allowed("Item", None)
			and scope.allowed("Item Group", None)
		)
		self.missing_items = {code for code, name in names.items() if name is None and self.unmapped}
		currencies = {c for f in facts if (c := f.get("currency")) and scope.allowed("Currency", c)}
		self.currencies = (
			set(
				frappe.get_all(
					"Currency",
					filters={"name": ["in", sorted(currencies)], "enabled": 1},
					pluck="name",
					limit_page_length=0,
				)
			)
			if currencies
			else set()
		)
		self.price_fields = {"supplier", "currency", "items"} <= scope.fields(PO) and "rate" in scope.fields(
			PO + " Item", PO
		)
		self.quote_fields = (
			self.price_fields
			and frappe.has_permission(SQ, "read", throw=False)
			and {"supplier", "company", "currency", "items", "valid_till", "status"} <= scope.fields(SQ)
			and {"item_code", "rate", "qty", "uom"} <= scope.fields(SQ + " Item", SQ)
		)
		self.unscoped_supplier_read = self.quote_fields and _unscoped_supplier_read(scope)
		self.unmatched_suppliers = (
			_absent_suppliers(source_suppliers - self.suppliers.keys())
			if self.unscoped_supplier_read
			else set()
		)
		self.day = today()

	def disclosed(self, doc, fact):
		supplier, currency, name = (fact.get(k) for k in ("supplier", "currency", "supplier_quotation"))
		if "item_code" in fact and not self.item_allowed(fact, raw=True):
			return False
		if (
			not self.price_fields
			or (supplier and supplier not in self.suppliers)
			or not self.scope.allowed("Currency", currency)
		):
			return False
		if not name:
			return not fact.get("supplier_quotation_item") and not (
				fact.get("rate") and not supplier and not self.unscoped_supplier_read
			)
		quote = self.quotes.get(name)
		row = self.rows.get((name, fact.get("supplier_quotation_item")))
		return bool(
			self.quote_fields
			and quote
			and (quote.company, quote.supplier, quote.currency) == (doc.company, supplier, currency)
			and row
			and row.item_code in self.items
		)

	def item_allowed(self, line, *, raw=False):
		code = line.get("item_code")
		if not code:
			return self.unmapped
		return code in self.items or (raw and code in self.missing_items)

	def evidence(self, doc, key, source, fields, hidden, *, original=False):
		row = {k: source.get(k) if native in fields else None for k, native in LINE_FIELDS.items()}
		if not original and row["item_code"]:
			row["item_code"] = self.items[row["item_code"]]
		supplier = source.get("supplier")
		unmatched = original and doc.source_type == "OA" and supplier in self.unmatched_suppliers
		# An unverified OA label can support an original price, never a supplier identity or an offer.
		evidence = {**source, "supplier": None} if unmatched else source
		allowed = (key, supplier) not in hidden and self.disclosed(doc, evidence)
		row.update({k: evidence.get(k) if allowed else None for k in ("supplier", "currency", "rate")})
		return row, allowed and not unmatched

	def project(self, doc, state, specifications=None):
		scope = self.scope
		tables = (PO, MR) if doc.source_type == MR else (PO,)
		show_lines = all("items" in scope.fields(dt) for dt in tables)
		fields = set.intersection(*(scope.fields(dt + " Item", dt) for dt in tables))
		visible_lines = {
			l["key"]: l
			for l in state["lines"]
			if self.item_allowed(l) and (not l.get("source") or self.item_allowed(l["source"], raw=True))
		}
		if not visible_lines and (state["lines"] or not self.unmapped):
			return None
		all_items = len(visible_lines) == len(state["lines"]) and not state.get("source_scope_incomplete")
		line_map = visible_lines if show_lines else {}
		valid, inactive, hidden = {}, [], set()
		for offer in state["offers"]:
			key = offer["line_key"]
			if (
				not self.quote_fields
				or key not in line_map
				or not {"item_code", "qty", "uom"} <= fields
				or not offer.get("supplier")
				or not self.disclosed(doc, offer)
			):
				hidden.add((key, offer["supplier"]))
				continue
			if offer.get("superseded"):
				continue
			quote = self.quotes.get(offer.get("supplier_quotation"))
			row = {k: offer.get(k) for k in OFFER_FIELDS}
			row["quotation_docstatus"] = quote.docstatus if quote else None
			if quote and "lead_time_days" not in scope.fields(SQ + " Item", SQ):
				row["lead_days"] = None
			if self.valid(offer, line_map[key], quote):
				valid[offer["id"]] = row
			else:
				inactive.append(row)
		lines = []
		# Unstructured notes and reasons can quote a past item that no longer has a linked native row.
		complete = (
			all_items
			and self.unmapped
			and show_lines
			and self.quote_fields
			and set(LINE_FIELDS.values()) <= fields
			and not hidden
		)
		for key, raw in line_map.items():
			line, allowed = self.evidence(doc, key, raw, fields, hidden)
			complete &= allowed
			line.update(
				key=key,
				goods_type=raw.get("goods_type"),
				source=None,
				**{k: raw.get(k) for k in ("origin", "recorded_by", "recorded_at")},
			)
			if raw.get("source") is not None:
				line["source"], allowed = self.evidence(
					doc, key, raw["source"], fields, hidden, original=True
				)
				complete &= allowed
			# Display only. Keep the original evidence and confirmed Item link distinct.
			original = line["source"] or {}
			line["display_specification"] = line["specification"]
			if specifications and "description" in fields and key in specifications:
				original["display_specification"] = original.get("specification") or specifications[key]
				same_item = not raw.get("item_code") or line["item_code"] == self.items.get(
					raw["source"].get("item_code")
				)
				if same_item and not line["specification"]:
					line["display_specification"] = original["display_specification"]
			code = line["item_code"] or original.get("item_code")
			line["display_code"] = None if kinds.placeholder_item_code(code) else code
			label = line["item_name"] or original.get("item_name")
			if "item_name" in fields and (not label or label == code):
				label = self.item_labels.get(line["item_code"]) or label
			line["display_name"] = label
			selected = valid.get(raw.get("selected_offer"))
			selected = selected if selected and selected["line_key"] == key else None
			if raw.get("splits") and all(
				valid.get(p["offer_id"], {}).get("line_key") == key for p in raw["splits"]
			):
				line["splits"] = raw["splits"]
			chosen = selected or line.get("splits")
			line.update(
				selected_offer=selected["id"] if selected else None,
				selected_by=raw.get("selected_by") if chosen else None,
				selection_reason=raw.get("selection_reason") if chosen else None,
				missing_price=not line["rate"],
				missing_supplier=not line["supplier"] or line["supplier"] in contract.PENDING_SUPPLIERS,
			)
			lines.append(line)
		ref = state.get("source_ref")
		source_url = None
		if isinstance(ref, dict):
			if all_items and doc.source_type == "OA":
				source_url = contract.dingtalk_approval_url(ref.get("process_instance_id"), identity=ref)
			ref = {k: ref[k] for k in ("business_id", "oa_code") if ref.get(k)}
		can_show_currency = "currency" in scope.fields(PO) and scope.allowed("Currency", doc.get("currency"))
		currency = doc.get("currency") if can_show_currency else None
		quoted = len({o["line_key"] for o in valid.values()})
		summary = {
			**{k: doc.get(k) for k in HEADERS},
			"eligible": bool(doc.eligible),
			"currency": currency,
			"requested_at": doc.get("requested_at") or doc.get("creation"),
			"ding_stage": doc.get("ding_stage"),
			"requested_amount": state.get("requested_amount")
			if all_items and "grand_total" in scope.fields(PO) and can_show_currency
			else None,
			"source_ref": ref,
			"source_url": source_url,
			"first_item_name": (lines[0]["item_name"] or lines[0]["item_code"]) if lines else None,
			"line_count": len(lines),
			"quoted_count": quoted,
			"selected_count": sum(bool(l["selected_offer"] or l.get("splits")) for l in lines),
			"source_priced_count": sum(_positive_source_rate(line) for line in lines),
			"demand_state": (
				(state.get(demand.KEY) or {}).get("state")
				or ("NotSubmitted" if demand.needs_review(doc, state) else None)
			)
			if all_items
			else None,
			"coverage": "zero" if not quoted else "full" if quoted == len(lines) else "partial",
		}
		if state.get("unit"):
			summary["unit"] = state["unit"]
			summary["execution"] = state.get("execution")
			from .bu_procurement import assignment_label

			summary["assignment"] = assignment_label(state)
		if state.get("agency") and all_items:
			from . import procurement_agency as agency

			summary["agency"] = agency.summary(state)
		if all_items and (state.get("oa_handoff") or {}).get("transition"):
			summary["transition"] = state["oa_handoff"]["transition"]
		summary["purchase_type"], summary["category"] = worklist.request_class(doc, state)
		if state.get("service") and all_items and self.unmapped:
			summary["service"] = {**state["service"], "budget": summary["requested_amount"]}
		if not all_items or not self.unmapped:
			summary["title"] = (
				None  # A free-text title or whole-request amount can identify the excluded item.
			)
		return _View(summary, lines, list(valid.values()), inactive, all_items, complete)

	def valid(self, offer, line, quote):
		if offer.get("price_source") and not current_reference(offer, self.quotes.get(offer["price_source"])):
			return False
		if (
			not terms.valid_offer(offer)
			or offer["supplier"] in contract.PENDING_SUPPLIERS
			or self.suppliers[offer["supplier"]].disabled
			or offer["currency"] not in self.currencies
		):
			return False
		if not quote:
			return True
		row = self.rows[quote.name, offer["supplier_quotation_item"]]
		expiry = str(quote.valid_till) if quote.valid_till else None
		return (
			quote.docstatus in (0, 1)
			and quote.status not in ("Cancelled", "Expired", "Stopped")
			and (not expiry or expiry >= self.day)
			and expiry == (offer.get("valid_until") or None)
			and (self.items[row.item_code], row.uom) == (self.items.get(line["item_code"]), line["uom"])
			and all(
				actual is not None and expected is not None and Decimal(str(actual)) == Decimal(str(expected))
				for actual, expected in (
					(row.qty, offer.get("quoted_qty", line["qty"])),
					(row.rate, offer["rate"]),
				)
			)
			and (offer.get("lead_days") is None or (row.get("lead_time_days") or 0) == offer["lead_days"])
		)


def _unscoped_supplier_read(scope):
	if not (
		scope.allowed("Supplier", None)
		and scope.allowed("Supplier Group", None)
		and frappe.has_permission("Supplier", "read")
	):
		return False
	if scope.permissions:
		links = {
			f.options for f in frappe.get_meta("Supplier").get_link_fields() if not f.ignore_user_permissions
		}
		if any(get_allowed_docs_for_doctype(scope.permissions.get(dt, []), "Supplier") for dt in links):
			return False
		if any(r.get("applicable_for") == "Supplier" for rules in scope.permissions.values() for r in rules):
			return False
	perms = get_role_permissions("Supplier", is_owner=False)
	# A share or owner-only rule grants access to individual records, not unmatched supplier evidence.
	return frappe.session.user == "Administrator" or (
		perms.get("read") and "read" not in perms.get("if_owner", {})
	)


def _label_batches(labels):
	labels = sorted(labels)
	for start in range(0, len(labels), 500):
		batch = labels[start : start + 500]
		yield batch


def _label_placeholders(count: int) -> str:
	"""Only the batch size controls query shape; labels are always bound separately."""
	if not 1 <= count <= 500:
		raise ValueError("Invalid label batch size")
	return " UNION ALL ".join(["SELECT %s AS label"] * count)


def _item_names(codes):
	"""Resolve identities before authorization; only a NULL match proves the raw label is not an Item."""
	names = {}
	for batch in _label_batches(codes):
		# The empty first arm carries the Item identifier's collation, not the connection's default.
		names.update(
			frappe.db.sql(
				"SELECT src.label, item.name FROM (SELECT name AS label FROM `tabItem` WHERE 1=0 UNION ALL "
				+ _label_placeholders(len(batch))
				+ ") src LEFT JOIN `tabItem` item ON item.name = src.label",
				batch,
			)
		)
	return names


def _absent_suppliers(labels):
	"""Only return input labels matching neither a real ID nor a display name under the database collation."""
	absent = set()
	for batch in _label_batches(labels):
		absent.update(
			frappe.db.sql_list(
				"SELECT src.label FROM ("
				+ _label_placeholders(len(batch))
				+ ") src WHERE NOT EXISTS (SELECT 1 FROM `tabSupplier` s WHERE s.name = src.label OR s.supplier_name = src.label)",
				batch,
			)
		)
	return absent


def _positive_source_rate(line):
	# Archived rates may be exact numeric text outside the precision permitted for an offer.
	try:
		rate = Decimal(str((line["source"] or {}).get("rate") or 0))
	except InvalidOperation:
		return False
	return rate.is_finite() and rate > 0


def _quote_defaults(doc, view, prices):
	scope = prices.scope
	company_currency = (
		frappe.get_cached_value("Company", doc.company, "default_currency")
		if (doc.company and "default_currency" in scope.fields("Company"))
		else None
	)
	base = (view.summary["currency"], company_currency)
	choices = [(l, l["source"] or {}) for l in view.lines]
	currencies = {*base, *(l["currency"] for l, _ in choices), *(s.get("currency") for _, s in choices)}
	readable = _documents("Currency", {c for c in currencies if c and scope.allowed("Currency", c)})
	enabled = {name for name, currency in readable.items() if currency.enabled}
	fallback = next((c for c in base if c in enabled), None)
	defaults = {}
	for line, source in choices:
		supplier = prices.suppliers.get(source.get("supplier"))
		defaults[line["key"]] = {
			"supplier": supplier.name
			if supplier and not supplier.disabled and supplier.name not in contract.PENDING_SUPPLIERS
			else None,
			"currency": next(
				(c for c in (line["currency"], source.get("currency")) if c in enabled), fallback
			),
		}
	return defaults


def _actions(doc, state, view, prices, writable):
	if not view.all_items or not writable:
		return []
	if doc.get("ding_stage"):
		from .procurement_sourcing_handoff import candidate

		return ["continue_purchase"] if candidate(doc, state) else []
	can_quote = rec.can_quote(doc, state)
	quoteable = (
		any(l["item_code"] and l["qty"] and l["uom"] for l in view.lines)
		if state.get(demand.KEY)
		else bool(view.lines)
	)
	price_action = ["save_offer"] if quoteable and prices.quote_fields else []
	if not can_quote and rec.admin_price_entry(doc, state):
		return price_action
	if state.get("execution") and not can_quote:
		return []
	if demand.needs_review(doc, state):
		return ["start_demand_review"]
	if not doc.eligible or not demand.approved(doc, state):
		if not state.get(demand.KEY) or doc.orders or doc.status != "Sourcing":
			return []
		if doc.get("group_request") and any(not line["item_code"] for line in view.lines):
			return ["confirm_item"]
		if doc.source_type == "OA" and doc.company and "items" in prices.scope.fields(PO):
			return ["correct_request"]
		return []
	lines, offers = view.lines, view.offers
	ready = bool(
		lines
		and (doc.company or state.get("unit"))
		and view.summary["selected_count"] == len(lines)
		and all(l["item_code"] and l["uom"] and l["qty"] for l in lines)
	)
	if doc.status in ("Sourcing", "Rejected"):
		if not can_quote:
			return []
		actions = ["correct_request"] if doc.source_type != MR and "items" in prices.scope.fields(PO) else []
		if doc.get("group_request"):
			actions = ["confirm_item"] if any(not l["item_code"] for l in lines) else []
			from .bu_procurement import demand_unit

			if not state["offers"] and not state.get("agency") and not demand_unit(state):
				actions.append("set_contracting_company")
		return (
			actions
			+ price_action
			+ (["select_offer"] if offers else [])
			+ (["submit_selection"] if ready else [])
		)
	reopen = ["reopen_selection"] if doc.status in ("Pending Approval", "Approved") and can_quote else []
	if doc.status == "Pending Approval":
		return (
			["decide_selection"]
			if not doc.get("group_request") and ready and rec.decision_allowed(doc, state)
			else []
		) + reopen
	if doc.status == "Approved":
		return (["create_draft_orders"] if ready else []) + reopen
	return []


def _audit_facts(events):
	for event in events:
		d = event.get("details") or {}
		if d.get("offer"):
			yield d["offer"]
		yield from d.get("offers", [])
		yield from (d.get("submission", {}).get("snapshot", {}).get("rows", []))
		for line in [*d.get("lines", []), *d.get("evidence", {}).get("lines", []), *d.get("changes", [])]:
			yield line
			if line.get("source"):
				yield line["source"]


def _audit(events, complete):
	result = []
	for event in events:
		action, d = event["action"], event.get("details") or {}
		if action == "manage_material_match":  # Private alias maintenance does not change approval history.
			continue
		if not complete and action in ("save_offer", "select_offer", "create_draft_orders"):
			continue
		details = (
			{"decision": d["decision"]}
			if action == "decide_selection" and d.get("decision") in ("Approve", "Reject")
			else {}
		)
		if action == "trade_payment" and complete:
			from .bu_procurement import trade_label

			details["note"] = trade_label(d.get("payment"))
		if (
			complete
			and d.get("reason")
			and action in ("select_offer", "decide_selection", "reopen_selection", "return_service")
		):
			details["reason"] = d["reason"]
		result.append({**{k: event.get(k) for k in ("action", "by", "at")}, "details": details})
	return result


def _item_preview(view, search, limit=3):
	"""Keep matching items in sight, using only the rows and fields this buyer may read."""
	lines = view.lines
	if search:

		def matches(row, fields):
			return any(search in str(row[k]).casefold() for k in fields if row.get(k))

		items = [
			line
			for line in lines
			if matches(line, ("display_code", "display_name", "item_name", "display_specification"))
		]
		if items:
			lines = items
		elif not matches(
			view.summary,
			("name", "title", "source_name", "source_ref", "group_request", "beneficiary_company"),
		):
			return None
	return [
		{
			"item_name": line["display_name"],
			"item_code": line["display_code"],
			"qty": line["qty"],
			"uom": line["uom"],
			"specification": line["display_specification"],
		}
		for line in lines[:limit]
	]
