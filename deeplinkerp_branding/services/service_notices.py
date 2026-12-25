"""Private handoffs for internal service requests. The request remains the only workflow."""

import json
from collections import defaultdict
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone

from . import approval_private_chat as chat
from . import business_units as books
from . import procurement_demand_approval as demand
from . import procurement_internal_service as service
from . import procurement_sourcing_record as rec
from .operations import _allow, _check

LABELS = {
	"demand": ("请审批内部服务需求", "Revisa la solicitud de servicio interno"),
	"revise": ("需求已退回，请修改后重新送审", "Corrige y reenvía la solicitud devuelta"),
	"internal": ("请接单并报价", "Toma la solicitud y cotiza el servicio"),
	"confirmBU": ("请确认内部报价", "Confirma la cotización interna"),
	"working": (
		"报价已确认，请执行并提交结果",
		"Cotización confirmada. Realiza el servicio y entrega el resultado",
	),
	"receive": ("请验收服务成果", "Revisa y acepta el servicio entregado"),
	"serviceFinance": ("请复核内部交易", "Revisa la operación interna"),
}
RETURNED = ("已退回，请重新报价", "Devuelta. Actualiza la cotización")
REWORK = ("验收退回，请修改并重新提交", "Entrega devuelta. Corrige y vuelve a entregar")
REMIND = "service-reminder"


def record_assignment(doc, state, details):
	"""Attach one receipt key to the audit event, never to incidental saves or reads."""
	work = state.get("service_work")
	entry = state.get(demand.KEY) or {}
	if work:
		stage, revision = work["stage"], work["revision"]
	elif entry.get("state") == demand.PENDING:
		stage, revision = "demand", entry["revision"]
	elif entry.get("state") == demand.RETURNED:
		stage, revision = "revise", entry["revision"]
	else:
		stage, revision = "closed", entry.get("revision")
	last = _latest(state)
	if last and (last["stage"], last["revision"]) == (stage, revision):
		return
	users = []
	if stage == "demand":
		users = entry.get("approvers", [])
	elif stage == "revise":
		users = [doc.owner]
	elif stage == "serviceFinance":
		user = books.service_reviewer()
		_check(
			user and books.can_review_service(books._read(work["trade"]), user),
			"请先核对集团财务复核人和复核权限。本次验收未保存。",
			"Revisa el responsable y los permisos de Finanzas del grupo. No se guardó la aceptación.",
		)
		users = [user]
	elif stage in service._NEXT:
		users = [state["service"][service._NEXT[stage]]]
	details["service_task"] = dict(stage=stage, revision=revision, users=users)


def _latest(state):
	return next(
		(
			e["details"]["service_task"]
			for e in reversed(state["audit"])
			if e.get("details", {}).get("service_task")
		),
		None,
	)


def _eligible(doc, state, task, user):
	if not task or user not in task["users"] or doc.status != "Sourcing" or doc.eligible or doc.orders:
		return False
	if task["stage"] == "demand":
		entry = state[demand.KEY]
		return (
			entry["state"] == demand.PENDING
			and entry["revision"] == task["revision"]
			and demand.ready(doc, state)
			and demand._reviewer_matches(doc, state, entry, user)
		)
	if task["stage"] == "revise":
		entry = state[demand.KEY]
		return (
			entry["state"] == demand.RETURNED and entry["revision"] == task["revision"] and doc.owner == user
		)
	work = state["service_work"]
	if work["revision"] != task["revision"] or work["stage"] != task["stage"]:
		return False
	if task["stage"] == "serviceFinance":
		tx = books._read(work["trade"])
		return (
			tx.get("service_request") == doc.name
			and tx["state"] == "review"
			and books.service_reviewer() == user
			and books.can_review_service(tx, user)
		)
	return not service.stale(state)


def _route(doc, state, stage):
	if stage == "serviceFinance":
		return "operations-trade/" + quote(state["service_work"]["trade"], safe="")
	view = {"demand": "demand-review", "revise": "mine"}.get(stage, "service")
	return f"procurement-services/{quote(doc.name, safe='')}/{view}"


def assignments(doc, state, task):
	stage = task["stage"]
	if stage not in LABELS:
		return
	labels = LABELS[stage]
	work = state.get("service_work") or {}
	if work.get("reason") and stage in ("working", "internal"):
		labels = REWORK if stage == "working" else RETURNED
	# Never copy payroll, candidate info, deliverables or free text into chat.
	path = _route(doc, state, stage)
	ref = " · ".join(
		chat.plain(v) for v in (doc.group_request, state["unit"], state["service"]["executing_unit"])
	)
	info = (f"{ref}\n\n要求完成：{doc.due_date}", f"{ref}\n\nFecha solicitada: {doc.due_date}")
	for user in task["users"]:
		if _eligible(doc, state, task, user):
			yield chat.Notice(
				user, "service-" + stage, labels, path, details=info, link=("打开办理", "Abrir y gestionar")
			)


def _key(doc, task, user, reminder=False):
	phase = REMIND if reminder else "service-" + task["stage"]
	return chat._log_key(rec.REQUEST, doc.name, task["revision"], chat.Notice(user, phase, ("", ""), ""))


def _logs(keys):
	if not keys or not frappe.db.exists("DocType", chat.LOG):
		return {}
	return {
		v.name: v
		for v in frappe.get_all(
			chat.LOG, filters={"name": ["in", keys]}, fields=["name", "status", "creation"]
		)
	}


def _history(doc, state, user, opened):
	events = [
		(e, e["details"]["service_task"]) for e in state["audit"] if e.get("details", {}).get("service_task")
	]
	items = []
	for i, (_event, task) in enumerate(events):
		if task["stage"] not in LABELS:
			continue
		following = events[i + 1][0] if i + 1 < len(events) else None
		for person in task["users"] or [None]:
			items.append((task, person, following))
	keys = [_key(doc, task, person) for task, person, _ in items]
	digests = [_key(doc, task, person, True) for task, person, _ in items]
	viewed = (
		{
			v.name: v.creation
			for v in frappe.get_all("View Log", filters={"name": ["in", keys]}, fields=["name", "creation"])
		}
		if keys
		else {}
	)
	logs = _logs(keys + digests)
	people = (
		{
			u.name: u.full_name
			for u in frappe.get_all(
				"User",
				filters={"name": ["in", list({p for _, p, _ in items if p})]},
				fields=["name", "full_name"],
			)
		}
		if keys
		else {}
	)
	rows = []
	for (task, person, following), key, reminder in zip(items, keys, digests, strict=True):
		log = logs.get(key)
		result = ""
		if following:
			if following["by"] != person or (
				following["action"] in ("service_reassign", "revise_demand") and task["stage"] != "revise"
			):
				result = "closed"
			elif following["action"] in ("service_return", "service_finance_return") or (
				following["action"] == "decide_demand"
				and following["details"]["demand"]["state"] == demand.RETURNED
			):
				result = "returned"
			else:
				result = "done"
		if not following and person == user and opened == task["revision"] and key not in viewed:
			# The same source may return to this person multiple times. Bind the view to this turn.
			entry = frappe.new_doc("View Log")
			entry.update(dict(viewed_by=user, reference_doctype=rec.REQUEST, reference_name=doc.name))
			entry.insert(ignore_permissions=True, set_name=key, ignore_if_duplicate=True)
			viewed[key] = get_datetime(entry.creation)
		rows.append(
			dict(
				stage=task["stage"],
				person=people.get(person),
				sent=log.creation if log else None,
				status=log.status if log else "Unsent",
				viewed=viewed.get(key),
				result=result,
				finished=following["at"] if following else None,
				reminder=logs[reminder].status if reminder in logs else None,
			)
		)
	return rows


@frappe.whitelist(methods=["POST"])
def receipts(name: str, revision: str = "", trade: str = "", version: int = 0):
	"""Only the assigned viewer can acknowledge a currently rendered task."""
	user = frappe.session.user
	doc = rec.request_doc(name)
	state = json.loads(doc.payload)
	_allow(doc.source_type == "Manual" and service.is_internal(state))
	task = _latest(state)
	work = state.get("service_work") or {}
	if trade:
		tx = books._load(trade, books.access())
		_allow(tx.get("service_request") == name and tx["version"] == version and tx.get("internal_only"))
		if task and task["stage"] == "serviceFinance" and trade == work.get("trade"):
			revision = task["revision"]
		else:
			revision = ""
	else:
		_allow(
			doc.owner == user
			or user == "Administrator"
			or service.participant(doc, state)
			or demand._reviewer_allowed(doc, state)
		)
		if work.get("stage") == "serviceFinance":
			revision = ""
	opened = (
		revision
		if revision and task and task["revision"] == revision and _eligible(doc, state, task, user)
		else ""
	)
	rows = _history(doc, state, user, opened)
	return [r for r in rows if r["stage"] == "serviceFinance"] if trade else rows


def run(dry_run=True):
	"""Read only current tasks. One next-workday digest per person, never retry an uncertain send."""
	if dry_run:
		return _scan(True)
	with frappe.cache.lock("service-reminders:" + frappe.local.site, timeout=240, blocking_timeout=1):
		frappe.db.rollback()
		return _scan(False)


def _scan(dry_run):
	pending = defaultdict(list)
	rows = frappe.qb.DocType(rec.REQUEST)
	from frappe.query_builder import CustomFunction

	extract = CustomFunction("JSON_EXTRACT", ["document", "path"])
	requests = (
		frappe.qb.from_(rows)
		.select(rows.name)
		.where(
			(rows.source_type == "Manual")
			& (rows.status == "Sourcing")
			& (rows.eligible == 0)
			& extract(rows.payload, "$.service.executing_unit").notnull()
		)
	).run(pluck=True)
	for name in requests:
		doc = rec.request_doc(name)
		state = json.loads(doc.payload)
		task = _latest(state)
		if not task or task["stage"] not in LABELS:
			continue
		logs = _logs(
			[_key(doc, task, user, reminder) for user in task["users"] for reminder in (False, True)]
		)
		for user in task["users"]:
			receipt = logs.get(_key(doc, task, user))
			if not receipt or receipt.status != "Sent" or _key(doc, task, user, True) in logs:
				continue
			if due(user, receipt.creation) and _eligible(doc, state, task, user):
				pending[user].append((doc.name, task["revision"]))
	pending = {u: batch for u, batch in pending.items() if not _reminded_today(u)}
	results = {"due": sum(len(value) for value in pending.values()), "messages": len(pending), "failed": 0}
	if not dry_run:
		for user, batch in pending.items():
			frappe.db.rollback()
			if _remind(user, batch) in ("Failed", "Skipped"):
				results["failed"] += 1
	return results


def _local_zone(user):
	return ZoneInfo(frappe.get_cached_value("User", user, "time_zone") or get_system_timezone())


def _reminded_today(user):
	# Include queued/failed receipts: an uncertain send must not lead to a second message.
	midnight = datetime.now(_local_zone(user)).replace(hour=0, minute=0, second=0, microsecond=0)
	start = midnight.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	return frappe.db.exists(
		chat.LOG, {"user": user, "notification_period": "approval:" + REMIND, "creation": [">=", start]}
	)


def due(user, created):
	zone = _local_zone(user)
	now = datetime.now(zone)
	sent = get_datetime(created).replace(tzinfo=ZoneInfo(get_system_timezone())).astimezone(zone)
	return (
		now.weekday() < 5 and (now.hour, now.minute) >= (9, 30) and now.hour < 11 and sent.date() < now.date()
	)


def _remind(user, batch):
	members, links = [], []
	for name, revision in batch:
		doc = rec.request_doc(name)
		state = json.loads(doc.payload)
		task = _latest(state)
		if not task or task["revision"] != revision or not _eligible(doc, state, task, user):
			continue
		members.append((name, revision))
		links.append((chat.plain(doc.group_request), task["stage"], _route(doc, state, task["stage"])))
	if not members:
		return

	def body(i):
		return "\n\n".join(
			f"[{ref} · {LABELS[stage][i]}](https://deeplinkerp.com/desk/{path})"
			for ref, stage, path in links[:-1]
		)

	ref, stage, path = links[-1]
	notice = chat.Notice(
		user,
		REMIND,
		("内部服务待办", "Servicios internos pendientes"),
		path,
		details=(body(0), body(1)),
		link=tuple(f"{ref} · {label}" for label in LABELS[stage]),
	)
	return chat.deliver_digest(rec.REQUEST, str(len(members)), members, notice)
