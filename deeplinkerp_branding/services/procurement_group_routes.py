"""Company-specific purchasing responsibilities. Only Administrator can change the assignments."""

import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import get_user_permissions

from . import procurement_sourcing_terms as terms

FIELDS = (
	"custom_group_procurement_enabled",
	"custom_group_procurement_boss",
	"custom_group_procurement_finance",
	"custom_group_procurement_buyer_company",
)
PREFIX = "custom_group_procurement_"
FLOW_FIELD = "custom_procurement_approval_flows"
LOGISTICS_GROUP = "__group_logistics__"
REVIEW_STAGES = ("demand", "award")
STAGES = ("demand", "quote", "award")


def install():
	fields = []
	for name, kind, label, options in (
		("enabled", "Check", "Group purchasing enabled", None),
		("boss", "Link", "Quotation approver", "User"),
		("finance", "Small Text", "DingTalk order approvers", None),
		("buyer_company", "Link", "Business unit", "Company"),
	):
		fields.append(
			dict(
				fieldname=PREFIX + name,
				fieldtype=kind,
				label=label,
				options=options,
				read_only=1,
				no_copy=1,
				hidden=1,
				ignore_user_permissions=1,
			)
		)
	create_custom_fields(
		{
			"Purchase Receipt": [
				dict(
					fieldname="custom_service_month",
					fieldtype="Data",
					label="Service month",
					no_copy=1,
					depends_on="eval:doc.custom_service_month",
					insert_after="remarks",
				)
			],
			"Company": fields,
			"Buying Settings": [
				dict(
					fieldname=FLOW_FIELD,
					fieldtype="Long Text",
					label="Purchase approval flows",
					hidden=1,
					read_only=1,
					no_copy=1,
					permlevel=1,
				),
				dict(
					fieldname="custom_group_dingtalk_template",
					fieldtype="Data",
					label="Group order template",
					hidden=1,
					read_only=1,
					no_copy=1,
				),
				dict(
					fieldname="custom_group_purchase_contact",
					fieldtype="Link",
					options="User",
					label="Default procurement and logistics coordinator",
					hidden=1,
					read_only=1,
					no_copy=1,
					ignore_user_permissions=1,
				),
			],
		},
		update=True,
	)


def guard_settings(doc, method=None):
	prior = doc.get_doc_before_save()
	if any(
		(doc.get(k) or None) != (prior.get(k) or None if prior else None)
		for k in (FLOW_FIELD, "custom_group_dingtalk_template", "custom_group_purchase_contact")
	):
		terms.fail("Change procurement assignments from the purchasing configuration.")


def guard_company(doc, method=None):
	before = doc.get_doc_before_save()
	if any((doc.get(k) or None) != (before.get(k) or None if before else None) for k in FIELDS):
		terms.fail("Change procurement assignments from the purchasing configuration.")


def buyer(user=None):
	return bool(
		{"Purchase User", "Purchase Manager"} & set(frappe.get_roles(user))
		and frappe.has_permission("Purchase Order", "read", user=user)
	)


def quote_operator(company, user):
	from . import procurement_sourcing_record as rec

	return buyer(user) and rec.can_write(user) and scope_allows(company, user)


def staff():
	return bool(
		frappe.session.user not in (None, "Guest")
		and frappe.db.exists("DocType", "Employee")
		and frappe.db.exists("Employee", {"user_id": frappe.session.user, "status": "Active"})
	)


def employee_company():
	if frappe.session.user in (None, "Guest") or not frappe.db.exists("DocType", "Employee"):
		return None
	rows = frappe.get_all(
		"Employee", filters={"user_id": frappe.session.user, "status": "Active"}, pluck="company"
	)
	return rows[0] if rows and len(set(rows)) == 1 else None


def scope_allows(company, user=None):
	user = user or frappe.session.user
	allowed = get_user_permissions(user).get("Company", [])
	return bool(
		company
		and (not allowed or company in {p.doc for p in allowed})
		and frappe.has_permission("Company", "read", doc=company, user=user)
	)


def assignment(company, *, lock=False):
	row = frappe.db.get_value("Company", company, FIELDS, as_dict=True, for_update=lock)
	return {name.removeprefix(PREFIX): row.get(name) for name in FIELDS} if row else {}


def reviewers():
	if frappe.session.user in (None, "Guest", "Administrator"):
		return []
	return frappe.get_all("Company", filters={FIELDS[0]: 1, FIELDS[1]: frappe.session.user}, pluck="name")


def _flows(*, lock=False):
	if not frappe.get_meta("Buying Settings").has_field(FLOW_FIELD):
		return {}
	if lock:
		frappe.db.get_value("DocType", "Buying Settings", "name", for_update=True)
	return json.loads(frappe.db.get_single_value("Buying Settings", FLOW_FIELD, for_update=lock) or "{}")


def has_approver(user):
	return any(
		user in rule.get(stage, [])
		for company in _flows().values()
		for rule in company.values()
		for stage in REVIEW_STAGES
	)


def configured(doc, state, stage):
	from .procurement_demand_approval import subject
	from .procurement_sourcing_queue import request_type

	if state.get("unit"):
		from .bu_procurement import approvers

		if stage == "quote":
			from .bu_procurement import assigned_buyer

			person = assigned_buyer(state)
			return [person] if person else []
		people = approvers(stage, state)
		if not people:
			from .operations import _check

			_check(
				False,
				"请配置集团需求审批角色及独立采购经理",
				"Configura revisores del grupo y un gerente de compras independiente",
			)
		return people
	company_rules = _flows().get(subject(doc), {})
	if company_rules:
		return company_rules.get(request_type(doc, state), {}).get(stage, [])
	return []


def _check_flow(company, purchase_type):
	from . import operation_approval as ops
	from .approval_flows import DOCUMENTS

	if frappe.session.user != "Administrator":
		terms.denied()
	if ops.lane(purchase_type):
		if not frappe.get_meta("Buying Settings").has_field(FLOW_FIELD):
			terms.fail("Purchase approval settings are not installed.")
		return ops.stages(company, purchase_type)
	group = company == LOGISTICS_GROUP and purchase_type == "Logistics"
	if purchase_type not in ("Production", "Daily", "Projects", "Service", *DOCUMENTS) or not (
		group or frappe.db.exists("Company", company)
	):
		terms.fail("Invalid sourcing queue filters.")
	if not frappe.get_meta("Buying Settings").has_field(FLOW_FIELD):
		terms.fail("Purchase approval settings are not installed.")
	return ("approve",) if purchase_type in DOCUMENTS else STAGES


@frappe.whitelist(methods=["GET"])
def get_flow(company: str, purchase_type: str):
	from . import procurement_demand_approval as demand

	stages = _check_flow(company, purchase_type)
	from . import operation_approval as ops

	if ops.lane(purchase_type):
		return ops.settings(company, purchase_type)
	entry = _flows().get(company, {}).get(purchase_type, {})
	defaults = {}
	route = assignment(company) if stages == STAGES else {}
	if stages == STAGES:
		boss = route.get("boss") if route.get("enabled") else None
		suggested = [
			u for u in dict.fromkeys([boss, *demand._group_users()]) if demand.show_reviewer(company, u)
		]
		defaults = {"demand": suggested, "award": [boss] if boss in suggested else []}
	people = frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest"]]},
		fields=["name", "full_name"],
		order_by="full_name, name",
	)
	people = [u for u in people if _eligible_signer(company, purchase_type, u.name)]
	buyers = [u.name for u in people if quote_operator(company, u.name)] if stages == STAGES else []
	limits = {}
	if buyers and route.get("enabled"):
		for user in buyers:
			if user in (route.get("finance") or "").splitlines():
				limits[user] = "finance"
			elif route.get("buyer_company") and not scope_allows(route["buyer_company"], user):
				limits[user] = "company"
			elif _binding_status(user)[1]:
				limits[user] = "binding"
	return {**entry, "defaults": defaults, "people": people, "buyers": buyers, "quote_limits": limits}


@frappe.whitelist(methods=["POST"])
def set_flow(company: str, purchase_type: str, reviewers: str, version: str = ""):
	stages = _check_flow(company, purchase_type)
	try:
		selection = json.loads(reviewers)
	except ValueError:
		terms.fail("Invalid approval list.")
	# An already-open two-step form must not erase a later buyer assignment.
	legacy = stages == STAGES and isinstance(selection, dict) and set(selection) == set(REVIEW_STAGES)
	if not isinstance(selection, dict) or (not legacy and set(selection) != set(stages)):
		terms.fail("Invalid approval list.")
	from . import operation_approval as ops

	valid = ops.settings(company, purchase_type)["eligible"] if ops.lane(purchase_type) else None
	entry = {}
	for stage, people in selection.items():
		if not isinstance(people, list):
			terms.fail("Invalid approval list.")
		if people:
			entry[stage] = list(dict.fromkeys(terms.plain(u, required=True) for u in people))
			for user in entry[stage]:
				if valid is not None:
					if user not in valid[stage]:
						terms.fail("The approver is not available for this company.")
					continue
				named_user(user)
				if not _eligible_signer(company, purchase_type, user):
					terms.fail("The approver is not available for this company.")
				if stage == "quote" and not quote_operator(company, user):
					terms.fail("Select a buyer with purchase order permissions for this company.")
	return save_route(company, purchase_type, entry, version, legacy=legacy)


def save_route(company, purchase_type, entry, version, *, legacy=False):
	flows = _flows(lock=True)
	company_rules = flows.setdefault(company, {})
	current = company_rules.get(purchase_type, {})
	if current.get("version", "") != version:
		terms.fail("Approval settings changed. Reopen the flow before saving.")
	if legacy and current.get("quote"):
		entry["quote"] = current["quote"]
	entry.update(version=frappe.generate_hash(length=16), by=frappe.session.user, at=frappe.utils.now())
	company_rules[purchase_type] = entry
	frappe.db.set_single_value("Buying Settings", FLOW_FIELD, json.dumps(flows, ensure_ascii=False))
	frappe.db.value_cache["Buying Settings"].pop(FLOW_FIELD, None)
	return entry


def _eligible_signer(company, lane, user):
	from .approval_flows import eligible

	if company == LOGISTICS_GROUP and lane == "Logistics":
		return frappe.has_permission("DLP Shipment", "write", user=user)
	return eligible(company, lane, user)


def binding(user):
	identity, issue = _binding_status(user)
	if issue:
		terms.fail(issue)
	return identity


def _binding_status(user):
	identity_field, verified_field = "dingtalk_user_id", "custom_dingtalk_identity_verified"
	if not frappe.get_meta("User").has_field(verified_field):
		return None, "Configure verified ERP user bindings for DingTalk."
	row = frappe.db.get_value("User", user, ["enabled", identity_field, verified_field], as_dict=True)
	if not row or not row.enabled or not row.get(verified_field):
		return None, "Configure a verified DingTalk account for each purchasing and approval user."
	identity = (row.get(identity_field) or "").strip()
	users = (
		frappe.get_all(
			"User", filters={"enabled": 1, "user_type": "System User", identity_field: identity}, pluck="name"
		)
		if identity
		else []
	)
	if users != [user]:
		return None, "Configure a unique DingTalk account for each purchasing and approval user."
	return identity, None


def guard_binding(doc, method=None):
	old = doc.get_doc_before_save()
	if frappe.session.user != "Administrator" and any(
		(doc.get(k) or None) != (old.get(k) or None if old else None)
		for k in ("dingtalk_user_id", "custom_dingtalk_identity_verified")
	):
		terms.denied()


def named_user(user):
	if user in (None, "Guest", "Administrator") or not frappe.db.exists(
		"User", {"name": user, "enabled": 1, "user_type": "System User"}
	):
		terms.fail("Select a named, enabled ERP user.")


@frappe.whitelist(methods=["POST"])
def set_route(
	company: str, boss: str, finance: str, buyer_company: str, enabled: int = 0, buyer: str | None = None
):
	if frappe.session.user != "Administrator":
		terms.denied()
	for name in (company, buyer_company):
		if not frappe.db.exists("Company", terms.plain(name, required=True)):
			terms.fail("Select an existing ERP company.")
	named_user(boss)
	people = list(dict.fromkeys(n.strip() for n in finance.splitlines() if n.strip()))
	if not people:
		terms.fail("Select the DingTalk financial approvers for this company.")
	for person in people:
		named_user(person)
	if enabled:
		from .procurement_group_template import check_route

		probe_buyer = buyer or frappe.db.get_single_value("Buying Settings", "custom_group_purchase_contact")
		check_route(company, buyer_company, boss, people, probe_buyer)
	values = dict(zip(FIELDS, (int(bool(enabled)), boss, "\n".join(people), buyer_company), strict=True))
	frappe.db.set_value("Company", company, values)
	return assignment(company)


@frappe.whitelist(methods=["GET", "POST"])
def get_route(company: str):
	if frappe.session.user != "Administrator":
		terms.denied()
	return assignment(company)
