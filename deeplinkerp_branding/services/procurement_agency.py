"""Internal offers on a goods requisition. Amounts are minor units, rates are basis points."""

import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe.utils import now, today

from . import bu_directory
from . import procurement_demand_approval as demand
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .operations import COMPANIES, UNITS, _allow, _check, _string
from .purchase_repost_boundary import procurement_entry

CENTER = "BUCN007"


def company():
	return COMPANIES[UNITS[CENTER][0]]


def destination(unit):
	_check(
		unit in UNITS and unit.startswith("BUMX"),
		"请选择墨西哥需求 BU",
		"Elige la unidad solicitante de México",
	)
	return COMPANIES[UNITS[unit][0]]


def valid_signer(co, user):
	return bool(user and user not in ("Administrator", "Guest") and demand.eligible_user(co, user))


def options(ctx):
	return {
		k: dict(company=destination(k), label=bu_directory.unit_name(k))
		for k in UNITS
		if k.startswith("BUMX") and destination(k) in ctx["companies"]
	}


def percent(value):
	bps = Decimal(str(terms.number(value, "rate", positive=True))) * 100
	_check(
		bps <= 10000 and bps == int(bps), "费率须在 0.01% 至 100% 之间", "La tasa debe ser de 0.01% a 100%"
	)
	return int(bps)


def cents(amount):
	return int((Decimal(str(amount)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def fee(base, bps):
	return (base * bps + 5000) // 10000


def mark_changed(state):
	agency = state.get("agency")
	if agency and (quote := agency.get("quote")) and quote["status"] in ("Confirmed", "Pending"):
		quote.update(status="Changed", changed=now())


def summary(state):
	a = state.get("agency")
	if not a:
		return {}
	return dict(unit=a["unit"], center=CENTER, status=a.get("quote", {}).get("status", "New"))


def _rule(doc, unit, lock=False):
	from .bu_procurement import active, unit_of

	independent = unit_of(doc)
	if not independent:
		_check(doc.company == company() and doc.beneficiary_company == destination(unit))
	rule = bu_directory._registry(lock).get("agency", {}).get(unit, {})
	_check(
		rule.get("enabled")
		and rule["starts"] <= today()
		and (
			active(rule["signer"]) if independent else valid_signer(doc.beneficiary_company, rule["signer"])
		),
		"请先在组织 → 业务单元配置有效费率和确认人",
		"Configura la tasa y el responsable en Organización → Unidades de negocio",
	)
	return rule


def _basis(doc, state):
	offers = {o["id"]: o for o in state["offers"] if not o.get("superseded")}
	rows = [
		{**line, **offers.get(part["offer_id"], {}), "qty": part["qty"]}
		for line in state["lines"]
		for part in (terms.selected_parts(line) or [{"offer_id": None, "qty": line["qty"]}])
	]
	data = [
		demand.basis(doc, state),
		state[demand.KEY]["revision"],
		None if state.get("unit") else doc.company,
		state["agency"]["unit"],
		[
			[r.get(k) for k in ("key", "id", "supplier", "rate", "currency", "qty", "uom", "item_code")]
			for r in rows
		],
	]
	return hashlib.sha256(rec.encode(data).encode()).hexdigest()


def quote_lines(rows, taxes, bps):
	lines, totals = [], {}
	rows = [dict(row, key=row.get("allocation_key", row["key"])) for row in rows]
	_check(isinstance(taxes, dict) and len(taxes) == len(rows) and set(taxes) == {r["key"] for r in rows})
	for row in rows:
		cur, key = row["currency"], row["key"]
		_check(cur in ("CNY", "MXN", "USD"), "暂不支持该结算币种", "Moneda de liquidación no admitida")
		base = cents(Decimal(str(row["rate"])) * Decimal(str(row["qty"])))
		tax = taxes[key]
		_check(type(tax) is int and 0 <= tax <= 99999999999 and base > 0)
		charge = fee(base, bps)
		line = {k: row[k] for k in ("key", "item_code", "uom", "qty", "rate", "currency")}
		line.update(base=base, tax=tax, fee=charge, total=base + tax + charge)
		lines.append(line)
		group = totals.setdefault(cur, dict.fromkeys(("base", "tax", "fee", "total"), 0))
		for k in group:
			group[k] += line[k]
	return lines, totals


def public(agency):
	return {
		k: v for k, v in agency.get("quote", {}).items() if k not in ("basis", "by", "signer", "confirmed_by")
	}


def require_offer(doc, state):
	if not (a := state.get("agency")):
		return
	q = a.get("quote", {})
	_check(
		q.get("status") == "Confirmed" and q["basis"] == _basis(doc, state),
		"请先取得需求 BU 对本版报价的确认",
		"Falta la confirmación de esta cotización por la unidad solicitante",
	)
	if doc.status != "Ordered":
		rule = _rule(doc, a["unit"], lock=True)
		_check(
			(q["rate"], q["signer"]) == (rule["rate"], rule["signer"]),
			"费率或确认人已变更，请重新发出内部报价",
			"Cambió la tasa o el responsable. Emite otra cotización interna",
		)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def send(name: str, taxes: dict | str, version: int, preview: int = 0, expected: str = ""):
	from .procurement_sourcing import _working

	doc, state = _working(name)
	a = state.get("agency")
	_check(
		a and a.get("quote", {}).get("v", 0) == version,
		"报价已更新，请刷新",
		"La cotización cambió, actualiza",
	)
	rule = _rule(doc, a["unit"], lock=True)
	_check(
		rule["signer"] not in rec.selection_makers(doc, state),
		"需求确认人不能是申请人或报价参与人",
		"El responsable no puede ser solicitante ni cotizador",
	)
	rows = terms.selection(doc, state)["rows"]
	lines, totals = quote_lines(rows, frappe.parse_json(taxes), rule["rate"])
	q = dict(
		status="Pending",
		v=version + 1,
		rate=rule["rate"],
		lines=lines,
		totals=totals,
		by=frappe.session.user,
		signer=rule["signer"],
		at=now(),
		basis=_basis(doc, state),
	)
	check = hashlib.sha256(rec.encode([q["basis"], rule, lines]).encode()).hexdigest()
	if preview:
		return dict(public({"quote": q}), check=check)
	if expected:
		_check(check == expected, "报价已变动，请重新预览", "La cotización cambió. Revisa la vista previa")
	if not preview:
		if a.get("quote"):
			a["history"].append(a["quote"])
		a["quote"] = q
		state["participants"] = sorted(set(state["participants"]) | {frappe.session.user})
		rec.persist_user_terms(doc, state, "agency_offer", version=q["v"])
	return public({"quote": q})


def assigned(doc, state):
	a = state.get("agency") or {}
	q = a.get("quote") or {}
	return bool(
		q.get("status") == "Pending"
		and q["signer"] == frappe.session.user
		and doc.status in ("Sourcing", "Rejected")
		and (state.get("unit") or demand.in_scope(doc.beneficiary_company))
	)


def inbox():
	from frappe.query_builder import CustomFunction

	user = frappe.session.user
	rows = frappe.qb.DocType(rec.REQUEST)
	contains = CustomFunction("JSON_CONTAINS", ["document", "value", "path"])
	query = frappe.qb.from_(rows).select(
		rows.name,
		rows.company,
		rows.beneficiary_company,
		rows.payload,
		rows.title,
		rows.owner,
		rows.creation,
		rows.status,
		rows.source_type,
		rows.group_request,
		rows.currency,
	)
	query = query.where(
		rows.status.isin(["Sourcing", "Rejected"])
		& (contains(rows.payload, json.dumps(user), "$.agency.quote.signer") == 1)
	)
	for doc in query.run(as_dict=True):
		state = json.loads(doc.pop("payload"))
		if assigned(doc, state):
			yield doc, state


@frappe.whitelist(methods=["POST"])
def view(name: str):
	doc = rec.request_doc(name)
	state = json.loads(doc.payload)
	a = state.get("agency")
	_allow(a)
	if not (
		assigned(doc, state)
		or (
			doc.owner == frappe.session.user
			and (state.get("unit") or demand.in_scope(doc.beneficiary_company))
		)
	):
		rec.require_buyer()
		_allow(rec.visible(doc) and rec.can_quote(doc, state) and rec.can_write())
		rec.require_write_scope(doc, state)
	return dict(
		**summary(state),
		quote=public(a),
		history=[public({"quote": q}) for q in a["history"]],
		can_confirm=assigned(doc, state),
		ref=doc.group_request,
		beneficiary=doc.beneficiary_company,
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def confirm(name: str, version: int, accept: int, reason: str = ""):
	doc = rec.request_doc(name, lock=True)
	state = json.loads(doc.payload)
	_allow(assigned(doc, state))
	demand.require_approved(doc, state)
	a = state["agency"]
	q = a["quote"]
	rule = _rule(doc, a["unit"], lock=True)
	_allow(rule["signer"] == q["signer"] and q["signer"] not in (doc.owner, q["by"], *state["participants"]))
	_check(
		q["v"] == version and q["basis"] == _basis(doc, state) and q["rate"] == rule["rate"],
		"报价或费率有变，请重新报价",
		"Cambió la cotización o la tasa, vuelve a cotizar",
	)
	q.update(
		status="Confirmed" if accept else "Returned",
		confirmed_by=frappe.session.user,
		decided=now(),
		reason="" if accept else _string(reason, 500),
	)
	rec.persist(doc, state, "agency_decision", version=version, decision=q["status"])
	return public(a)
