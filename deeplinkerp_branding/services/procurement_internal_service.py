"""BU services stay in the private demand; they never enter supplier sourcing."""

import hashlib
import json
import re
from collections import defaultdict

import frappe
from frappe.utils import now, today

from . import bu_directory
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .operations import UNITS, _allow, _check
from .purchase_repost_boundary import procurement_entry


def owners():
	"""Use named BU signatories, not buyer pools, directory display names or admin overrides."""
	groups = {"DLP Service Owner " + unit: unit for unit in UNITS}
	members = defaultdict(set)
	for row in frappe.get_all(
		"User Group Member",
		filters={"parenttype": "User Group", "parent": ["in", list(groups)]},
		fields=["parent", "user"],
	):
		if row.user not in ("Administrator", "Guest"):
			members[groups[row.parent]].add(row.user)
	users = set().union(*members.values())
	active = (
		{
			u.name: u.full_name or u.name
			for u in frappe.get_all(
				"User",
				filters={"name": ["in", list(users)], "user_type": "System User", "enabled": 1},
				fields=["name", "full_name"],
			)
		}
		if users
		else {}
	)
	return {
		unit: (user, active[user])
		for unit, people in members.items()
		if len(people) == 1 and (user := next(iter(people))) in active
	}


def preview():
	people = owners()
	return dict(
		unit_labels=bu_directory.unit_labels(bu_directory._registry()),
		service_owners={key: label for key, (_, label) in people.items()},
		service_version=_version(people),
	)


def _version(people):
	return hashlib.sha256(rec.encode(sorted(people.items())).encode()).hexdigest()


def assign(unit, executing, acceptor, version):
	_check(
		executing in UNITS and executing != unit,
		"请选择其他 BU 执行服务。",
		"Elige otra unidad para prestar el servicio.",
	)
	people = owners()
	_check(
		version == _version(people),
		"负责人信息已变更，请重新打开申请。",
		"Los responsables cambiaron. Vuelve a abrir la solicitud.",
	)
	_check(
		executing in people,
		"执行 BU 未绑定唯一有效负责人，请先完善配置。",
		"Configura un único responsable activo para la unidad ejecutora.",
	)
	executor, label = people[executing]
	_check(
		acceptor != executor
		and frappe.db.exists("User", {"name": acceptor, "enabled": 1, "user_type": "System User"}),
		"请指定执行负责人以外的有效验收人。",
		"Elige a otra persona activa para aceptar el servicio.",
	)
	_check(
		unit in people and people[unit][0] != executor,
		"需求 BU 需要一位独立的报价确认负责人。",
		"Configura un responsable independiente para confirmar la cotización de la unidad solicitante.",
	)
	return dict(
		executing_unit=executing,
		executor=executor,
		executor_name=label,
		confirmer=people[unit][0],
		confirmer_name=people[unit][1],
	)


def is_internal(state):
	return state.get("purchase_type") == "Service" and bool(
		(state.get("service") or {}).get("executing_unit")
	)


def _valid(state, people):
	svc = state["service"]
	return (
		people.get(svc["executing_unit"], (None,))[0] == svc["executor"]
		and people.get(state["unit"], (None,))[0] == svc["confirmer"]
	)


def stale(state):
	svc = state["service"]
	return not (
		_valid(state, owners())
		and frappe.db.exists("User", {"name": svc["acceptor"], "enabled": 1, "user_type": "System User"})
	)


def _validate(state):
	_check(
		not stale(state),
		"负责人或验收人已变更，请先核对人员配置。",
		"Cambió algún responsable. Revisa la configuración antes de continuar.",
	)


def start(state, currency):
	_validate(state)
	_check(currency in ("CNY", "MXN", "USD") and not state.get("service_work"))
	state["service_work"] = dict(
		stage="internal",
		revision=frappe.generate_hash(length=24),
		trade=state.pop("returned_service_trade", None),
	)


_NEXT = {"internal": "executor", "confirmBU": "confirmer", "working": "executor", "receive": "acceptor"}


def participant(doc, state, people=None):
	if not is_internal(state) or not state.get("service_work") or doc.source_type != "Manual":
		return False
	user = frappe.session.user
	if user in ("Administrator", doc.owner):
		return True
	svc = state["service"]
	return user in (svc["executor"], svc["confirmer"], svc["acceptor"]) and _valid(
		state, people if people is not None else owners()
	)


def inbox():
	from frappe.query_builder import CustomFunction

	user = frappe.session.user
	rows = frappe.qb.DocType(rec.REQUEST)
	match = CustomFunction("JSON_CONTAINS", ["document", "value", "path"])
	query = (
		frappe.qb.from_(rows)
		.select(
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
			rows.source_name,
			rows.eligible,
			rows.due_date,
		)
		.where(
			(rows.source_type == "Manual")
			& (rows.status == "Sourcing")
			& (rows.eligible == 0)
			& (match(rows.payload, json.dumps("Service"), "$.purchase_type") == 1)
		)
	)
	if user != "Administrator":
		query = query.where(
			(rows.owner == user)
			| (match(rows.payload, json.dumps(user), "$.service.executor") == 1)
			| (match(rows.payload, json.dumps(user), "$.service.confirmer") == 1)
			| (match(rows.payload, json.dumps(user), "$.service.acceptor") == 1)
		)
	people = owners()
	for doc in query.run(as_dict=True):
		state = json.loads(doc.pop("payload"))
		if participant(doc, state, people):
			yield doc, state


def progress(state, *, detail=False):
	work = state.get("service_work")
	if not work:
		return None
	svc = state["service"]
	person = svc.get(_NEXT.get(work["stage"]))
	if work["stage"] == "serviceFinance":
		from .service_notices import _latest

		person = next(iter((_latest(state) or {}).get("users", [])), None)
	label = frappe.db.get_value("User", person, "full_name", cache=True) if person else None
	return dict(
		work if detail else {"stage": work["stage"]},
		assigned=label or person,
		can_act=bool(work["stage"] in _NEXT and person and person == frappe.session.user),
	)


def _change(doc, state, action, stage, **values):
	work = state["service_work"]
	work.update(values, stage=stage, revision=frappe.generate_hash(length=24), at=now())
	rec.persist(doc, state, "service_" + action, stage=stage, **values)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def reassign(name: str, revision: str, version: str, acceptor: str):
	"""A staff change starts a fresh demand on the same source; never retarget a signed quote."""
	from . import procurement_demand_approval as demand

	doc = rec.request_doc(name, lock=True)
	state = json.loads(doc.payload)
	work = state.get("service_work") or {}
	_allow(
		is_internal(state)
		and doc.source_type == "Manual"
		and doc.owner == frappe.session.user
		and not doc.orders
		and doc.status == "Sourcing"
		and not doc.eligible
		and stale(state)
		and work.get("stage") not in ("completed", "serviceFinance")
	)
	_check(
		revision == (work or state[demand.KEY])["revision"],
		"进度已更新，请刷新。",
		"El estado cambió. Actualiza la página.",
	)
	svc = state["service"]
	replacement = assign(state["unit"], svc["executing_unit"], acceptor, version)
	before = {key: svc[key] for key in (*replacement, "acceptor")}
	svc.update(replacement, acceptor=acceptor)
	if work.get("trade"):
		state["returned_service_trade"] = work["trade"]
	state.pop("service_work", None)
	demand.open_review(doc, state)
	rec.persist(doc, state, "service_reassign", previous=before, demand=state[demand.KEY])
	return doc.name


def _trade(doc, state):
	"""One service package, at the agreed total in minor units. No AP or payment."""
	from . import business_units as books

	work = state["service_work"]
	ref = doc.group_request
	key = "BU-" + books._digest("trade|" + ref.casefold())[:20]
	tx = dict(
		id=key,
		ref=ref,
		type="trade",
		cur=doc.currency,
		a=state["service"]["executing_unit"],
		date=today(),
		note=doc.title,
		applicant=frappe.session.user,
		state="review",
		by_unit=True,
		internal_only=True,
		payer="",
		service_request=doc.name,
	)
	books._trade(tx, dict(b=state["unit"], kind="service", q=1, p=work["amount"]), frappe.session)
	if work.get("trade"):
		old = books._read(key, lock=True)
		_allow(old.get("service_request") == doc.name and old["state"] == "returned" and work["trade"] == key)
		tx.update(history=old.pop("history"), version=old["version"])
		books._save(tx, "resubmit", previous=old)
	else:
		_check(not frappe.db.exists(books.SOURCE, key), "原单已经登记", "Este folio ya está registrado")
		books._save(tx, "submit")
	return key


def check_manual_reference(ref):
	field = "group_request" if ref.upper().startswith("PR-") else "name"
	payload = frappe.db.get_value(rec.REQUEST, {field: ref}, "payload")
	_check(
		not payload or not is_internal(json.loads(payload)),
		"内部服务由验收自动关联，无需重复登记。",
		"La aceptación vincula el servicio interno. No lo registres de nuevo.",
	)


def reviewed(tx):
	"""Called only under the existing finance role, scope, document and version checks."""
	doc = rec.request_doc(tx["service_request"], lock=True)
	state = json.loads(doc.payload)
	work = state["service_work"]
	_allow(
		work.get("trade") == tx["id"]
		and work["stage"] == "serviceFinance"
		and tx["total"] == work["amount"]
		and tx["cur"] == doc.currency
		and tx["b"] == state["unit"]
		and tx["a"] == state["service"]["executing_unit"]
	)
	if tx["state"] == "posted":
		_change(doc, state, "posted", "completed")
	else:
		_change(doc, state, "finance_return", "internal", reason=tx["reason"], result=None)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def act(name: str, revision: str, action: str, amount: str = "", note: str = ""):
	from . import procurement_demand_approval as demand

	doc = rec.request_doc(name, lock=True)
	state = json.loads(doc.payload)
	work = state.get("service_work") or {}
	stage = work.get("stage")
	_allow(
		is_internal(state)
		and doc.source_type == "Manual"
		and not doc.orders
		and not doc.eligible
		and doc.status == "Sourcing"
		and stage in _NEXT
		and state["service"][_NEXT[stage]] == frappe.session.user
	)
	_check(work["revision"] == revision, "进度已更新，请刷新。", "El estado cambió. Actualiza la página.")
	demand.require_approved(doc, state)
	_validate(state)
	if action == "quote" and stage == "internal":
		value = str(amount).strip().replace(",", ".")
		_check(
			re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", value),
			"请输入内部服务总价，免费请填 0，最多两位小数。",
			"Indica el total con hasta dos decimales. Escribe 0 si es gratuito.",
		)
		whole, _, cents = value.partition(".")
		_change(
			doc,
			state,
			action,
			"confirmBU",
			amount=int(whole) * 100 + int(cents.ljust(2, "0")),
			quote_note=terms.plain(note, limit=500),
			reason=None,
		)
	elif action == "confirm" and stage == "confirmBU":
		_change(doc, state, action, "working", reason=None, amount=work["amount"])
	elif action == "deliver" and stage == "working":
		_change(
			doc, state, action, "receive", result=terms.plain(note, required=True, limit=2000), reason=None
		)
	elif action == "return" and stage in ("confirmBU", "receive"):
		_change(
			doc,
			state,
			action,
			"internal" if stage == "confirmBU" else "working",
			reason=terms.plain(note, required=True, limit=500),
			amount=work["amount"],
		)
	elif action == "accept" and stage == "receive":
		trade = _trade(doc, state) if work["amount"] else None
		_change(
			doc,
			state,
			action,
			"serviceFinance" if trade else "completed",
			trade=trade,
			returned_trade=None if trade else work.get("trade"),
			report=terms.plain(note, limit=500),
		)
	else:
		terms.denied()
	return progress(state, detail=True)
