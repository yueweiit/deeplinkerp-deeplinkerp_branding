"""Four-stage payment requests. Use the unified rules, restricted by live Operations grants."""

from decimal import ROUND_HALF_UP, Decimal

import frappe

from . import operations as op
from . import procurement_group_routes as routes

STAGES = ("split", "payment", "finance", "cashier")
LABELS = dict(
	split=("分摊确认", "Confirmación de reparto"),
	payment=("付款审批", "Autorización de pago"),
	finance=("财务审核", "Revisión financiera"),
	cashier=("出纳登记", "Registro de tesorería"),
)
LANES = ("Operations", "Payroll")


LIMITS = "__group_operations__"


def _limit(flows=None):
	return (flows if flows is not None else routes._flows()).get(LIMITS, {}).get("payment", {})


def _active(user):
	return user not in ("Administrator", "Guest") and frappe.db.exists(
		"User", {"name": user, "enabled": 1, "user_type": "System User"}
	)


def signer(user):
	# Current and earlier assignees can open their existing inbox. Each decision rechecks
	# the individual signed assignment and company access, never a group-wide permission.
	rule = _limit()
	return user == rule.get("reviewer") or user in rule.get("previous", [])


@frappe.whitelist(methods=["GET"])
def amount_policy():
	op._allow(frappe.session.user == "Administrator")
	rule = _limit()
	users = frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest"]]},
		fields=["name", "full_name"],
		order_by="full_name, name",
	)
	return dict(
		companies=list(op.COMPANIES.values()),
		people=users,
		threshold=rule.get("threshold"),
		reviewer=rule.get("reviewer"),
		version=rule.get("version", ""),
	)


@frappe.whitelist(methods=["POST"])
def set_amount_policy(threshold: int, reviewer: str, version: str = ""):
	op._allow(frappe.session.user == "Administrator")
	op._check(frappe.get_meta("Buying Settings").has_field(routes.FLOW_FIELD))
	op._positive(threshold)
	routes.named_user(reviewer)
	op._check(
		all(op._can_review(reviewer, co) for co in op.COMPANIES),
		"集团复核人须已有所有运营公司的访问权限",
		"El responsable debe tener acceso a todas las empresas de Operaciones",
	)
	current = _limit()
	previous = set(current.get("previous", []))
	if current.get("reviewer"):
		previous.add(current["reviewer"])
	previous.discard(reviewer)
	entry = dict(threshold=threshold, reviewer=reviewer, previous=sorted(previous))
	return routes.save_route(LIMITS, "payment", entry, version)


def _rate(currency):
	if currency == "CNY":
		return {"date": op.today(), "rate": "1"}
	rows = frappe.get_all(
		"Currency Exchange",
		filters={
			"from_currency": currency,
			"to_currency": "CNY",
			"for_buying": 1,
			"date": ["<=", op.today()],
		},
		fields=["date", "exchange_rate"],
		order_by="date desc, modified desc",
		limit_page_length=1,
	)
	if rows and rows[0].exchange_rate and rows[0].exchange_rate > 0:
		return {"date": str(rows[0].date), "rate": str(rows[0].exchange_rate)}
	return None


def _person(rule):
	user = rule["reviewer"]
	return frappe.get_cached_value("User", user, "full_name") or user


def preview_policy():
	rule = _limit()
	if not rule:
		return None
	return dict(
		threshold=rule["threshold"],
		name=_person(rule),
		rates={cur: _rate(cur) for cur in ("CNY", "MXN", "USD", "EUR")},
	)


def _amount(doc, rule):
	rate = _rate(doc["cur"])
	if not rate and doc["cur"] == "EUR" and doc["payer"] == "HK001":
		doc["conversion"] = dict(
			missing=True,
			required=True,
			threshold=rule["threshold"],
			version=rule["version"],
			name=_person(rule),
		)
		return True
	op._check(rate, "缺少兑人民币的采购汇率，无法确定审批人", "Falta el tipo de cambio de compra a CNY")
	principal = sum(p["sum"] for p in doc["parts"])
	# Dividing one freight statement across bank and cash accounts never lowers its approval threshold.
	principal = doc.get("freight", {}).get("statement_cents", principal)
	value = int((Decimal(rate["rate"]) * principal).quantize(Decimal(1), rounding=ROUND_HALF_UP))
	doc["conversion"] = dict(
		**rate,
		cny=value,
		threshold=rule["threshold"],
		version=rule["version"],
		required=value > rule["threshold"],
		name=_person(rule),
	)
	return doc["conversion"]["required"]


def lane(key):
	return key.split(":")[0] in LANES


def _code(company):
	code = next((k for k, v in op.COMPANIES.items() if company == v), None)
	op._check(code, "请在运营范围内选择付款公司", "Selecciona una empresa de Operaciones")
	return code


def stages(company, key):
	co = _code(company)
	if ":" in key:
		op._check(op.UNITS.get(key.partition(":")[2], (None,))[0] == co)
		return STAGES[:2]
	return STAGES


def _group(wage, stage):
	return ("salary-" if wage else "") + ("approval" if stage == "split" else stage)


def _valid(user, co, stage):
	if not op._can_review(user, co):
		return False
	return (
		stage in STAGES[:2]
		or user == "Administrator"
		or bool(op.FINANCE.intersection(frappe.get_roles(user)))
	)


def settings(company, key):
	from . import bu_directory

	co = _code(company)
	members = op._members()
	rules = routes._flows().get(company, {})
	base = key.partition(":")[0]
	eligible, defaults = {}, {}
	for stage in stages(company, key):
		users = members[_group(base == "Payroll", stage)][co]
		if stage == "payment":
			users = users | members[_group(base == "Payroll", "split")][co]
		eligible[stage] = sorted(u for u in users if _valid(u, co, stage))
		defaults[stage] = rules.get(base, {}).get(stage) if base != key else None
		defaults[stage] = defaults[stage] or eligible[stage]
	names = {u for group in eligible.values() for u in group}
	people = (
		frappe.get_all(
			"User",
			filters={"name": ["in", sorted(names)]},
			fields=["name", "full_name"],
			order_by="full_name, name",
		)
		if names
		else []
	)
	reg = bu_directory._registry()
	units = {k: bu_directory.unit_caption(k, reg) for k, v in op.UNITS.items() if v[0] == co}
	return dict(rules.get(key, {}), eligible=eligible, defaults=defaults, people=people, units=units)


def direct_applicant(scope, rule):
	# The exception is separately assigned. Neither a new countersigner nor a BU clerk inherits it.
	return (
		scope.user == rule.get("reviewer")
		and "CN006" in scope.companies
		and scope.user in scope.members.get("direct-BUMX008", {}).get("CN006", ())
	)


def bind(doc, scope):
	rules = routes._flows()
	wage = doc["type"] == "wage"
	base = "Payroll" if wage else "Operations"
	exclude = {doc["applicant"], *doc.get("freight", {}).get("owners", [])}
	assigned = {}

	co = op.UNITS[doc["bu"]][0]
	rule = _limit(rules)
	direct = (
		op._ordinary(doc)
		and doc["bu"] == "BUMX008"
		and doc["payer"] == "CN006"
		and doc["entity"] in ("MX007", "CN006")
		and doc["applicant"] == scope.user
		and direct_applicant(scope, rule)
		and all(p["bu"] == doc["bu"] for p in doc["shares"])
	)
	if doc["cur"] == "EUR":
		op._check(rule, "请配置集团复核人", "Configura la segunda firma del grupo")
	if rule and _amount(doc, rule) and not direct:
		lead = rule["reviewer"]
		independent = lead not in exclude and _active(lead) and op._can_review(lead, co)
		op._check(
			independent or (scope.user == "Administrator" and doc["cur"] != "EUR"),
			"集团复核人不可自审，且须有付款 BU 所属公司权限",
			"El responsable debe ser independiente y tener acceso a la empresa de la unidad pagadora",
		)
		assigned["countersign"] = dict(co=co, users=[lead if independent else scope.user])

	def select(stage, co, unit=""):
		candidates = scope.members[_group(wage, stage)][co] - exclude
		entries = rules.get(op.COMPANIES[co], {})
		configured = entries.get(base + ":" + unit, {}).get(stage) or entries.get(base, {}).get(stage)
		if configured:
			candidates = candidates.intersection(configured)
		if stage == "payment" and "countersign" in assigned:
			candidates = candidates.difference(assigned["countersign"]["users"])
		users = sorted(u for u in candidates if _valid(u, co, stage))
		# Only an administrator's own submission or revision can fill an unassigned step.
		if not users and scope.user == "Administrator":
			users = [scope.user]
		zh, es = LABELS[stage]
		where = unit or op.COMPANIES[co]
		op._check(
			users,
			f"{where} 缺少独立的{zh}人员，请检查运营授权和审批流配置。",
			f"{where} · {es}: falta un responsable independiente. Revisa los accesos y el flujo.",
		)
		assigned[unit if stage == "split" else stage] = dict(co=co, users=users)

	if direct:
		doc["direct_approval"] = True
		for part in doc["shares"]:
			part.update(status="approved", automatic=True)
		doc["conversion"]["automatic"] = True
	else:
		for part in doc["shares"]:
			select("split", part["co"], part["bu"])
		select("payment", op.UNITS[doc["bu"]][0], doc["bu"])
	for stage in ("finance", "cashier"):
		select(stage, doc["payer"])
	# Repayments already had split confirmation on the source payroll.
	doc.update(
		flow="finance" if direct else "payment" if doc.get("settlements") else "split", assigned=assigned
	)


def _entitled(doc, scope, stage, key):
	# A manual action on the current step. Never impersonate the assigned signer or skip a step.
	if scope.user == "Administrator":
		return True
	if stage == "payment" and doc.get("first_payment_by"):
		entry = doc["assigned"]["countersign"]
		return (
			scope.user in entry["users"]
			and scope.user != doc["first_payment_by"]
			and entry["co"] in scope.companies
			and _active(scope.user)
			and op._can_review(scope.user, entry["co"])
		)
	entry = doc["assigned"][key]
	return (
		scope.user in entry["users"]
		and entry["co"] in scope.grants[_group(doc["type"] == "wage", stage)]
		and _valid(scope.user, entry["co"], stage)
	)


def visible(doc, scope, view):
	stage = doc["flow"]
	if view == "review" and stage == "split":
		return [
			p for p in doc["shares"] if p["status"] == "pending" and _entitled(doc, scope, stage, p["bu"])
		]
	if (view == "review" and stage in ("payment", "finance")) or (view == "desk" and stage == "cashier"):
		if _entitled(doc, scope, stage, stage):
			return doc["parts"]
	return []


def split_projection(doc, parts):
	# A split reviewer never receives other units, external totals, account data or original files.
	keys = ("id", "version", "type", "cur", "date", "bu", "flow", "category", "nature", "applicant_name")
	if doc["type"] == "wage":
		keys += ("cycle", "start", "end")
	elif doc.get("hours"):
		keys += ("period",)
	result = {
		**{k: doc.get(k) for k in keys},
		"restricted": True,
		"shares": parts,
		"history": [],
		"parts": [dict(co=p["co"], sum=p["total"], status="pending") for p in parts],
	}
	units = {p["bu"] for p in parts}
	if doc.get("people"):
		result["people"] = []
		for person in doc["people"]:
			own = [s for s in person["splits"] if s["bu"] in units]
			if own:
				result["people"].append(
					dict(id=person["id"], name=person["name"], sum=sum(s["sum"] for s in own), splits=own)
				)
	if doc.get("line_splits"):
		result.update(lines=[], line_splits=[])
		for line, splits in zip(doc["lines"], doc["line_splits"], strict=False):
			own = [s for s in splits if s["bu"] in units]
			if own:
				result["lines"].append([*line[:3], sum(s["sum"] for s in own)])
				result["line_splits"].append(own)
	return result


def decide(doc, scope, action, data):
	stage = doc["flow"]
	view = "desk" if stage == "cashier" else "review"
	parts = visible(doc, scope, view)
	op._allow(parts and action in ("approved", "back", "return_proof"))
	if action == "return_proof":
		op._allow(
			stage == "finance"
			and doc.get("freight")
			and doc.get("proof")
			and all(p["status"] == "pending" for p in doc["parts"])
		)
	unit = data.get("bu", "") if stage == "split" else ""
	if stage == "split":
		part = next((p for p in parts if p["bu"] == unit), None)
		op._allow(part)
	if action in ("back", "return_proof"):
		note = op._string(data.get("note"), 500)
		if doc.get("settlements"):
			op.payment.settle(doc, "release")
		doc.update(flow="back", reason=note)
		for p in doc["parts"]:
			p.update(status="back", note=note, reviewer=scope.user)
		if action == "return_proof":
			doc["proof_return"] = True
			return op._save(doc, "back", stage=stage, note=note, proof_change=True)
	elif stage == "split":
		part.update(status="approved", reviewer=scope.user)
		if all(p["status"] == "approved" for p in doc["shares"]):
			doc["flow"] = "payment"
	elif stage == "payment":
		if "countersign" in doc["assigned"] and not doc.get("first_payment_by"):
			doc["first_payment_by"] = scope.user
		else:
			if "countersign" in doc["assigned"]:
				stage = "countersign"
				doc["conversion"].update(confirmed=True, confirmed_by=scope.user)
			doc["flow"] = "finance"
	elif stage == "finance":
		doc["flow"] = "cashier"
		for p in doc["parts"]:
			p["status"] = "approved"
	else:
		op._allow(False)
	return op._save(doc, "back" if action == "back" else stage, stage=stage, bu=unit)
