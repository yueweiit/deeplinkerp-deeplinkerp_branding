"""Handle a production purchasing decision on the original DingTalk task, never a second approval."""

import json
from html import unescape

import frappe

from . import procurement_group_dingtalk as ding
from . import procurement_group_routes as routes
from . import procurement_sourcing_terms as terms
from . import purchase_source_service as sources
from . import site_cache
from .operating_expense_contract import digest

# Quote entry, execution, cashier and warehouse tasks require other actions in the original form.
APPROVAL_NODES = {"审批人", "总经理CEO", "YW MOLDES/UV CEO", "YUEWEI MX CEO", "LEMOS CEO", "拉丁购CEO"}
PROXY_LOG = "生产性采购代审批"
RECEIPT = {"checking": "钉钉结果待核实", "rejected": "钉钉未接受", "confirmed": "钉钉已确认"}
LOG_FILTERS = {
	"reference_doctype": sources.DOCTYPE,
	"comment_type": "Workflow",
	"owner": "Administrator",
	"subject": ["like", PROXY_LOG + " {%"],
}


def _snapshot(instance, payload):
	from overseas_costing.services.approval_center_tasks import current_tasks

	active = []
	if (
		payload.get("status") == "RUNNING"
		and payload.get("result") in (None, "", "agree")
		and not payload.get("finishTime")
		and payload.get("bizAction") in (None, "", "NONE")
	):
		open_tasks = [
			t
			for t in payload.get("tasks") or []
			if isinstance(t, dict) and t.get("result") in (None, "", "NONE")
		]
		for task in current_tasks(instance, {"tasks": open_tasks}, []):
			active.append({k: task[k] for k in ("user_id", "task_id", "node_name", "activity_id")})
	return dict(
		number=payload.get("businessId"),
		status=payload.get("status"),
		result=payload.get("result"),
		active=active,
	)


def _task(snapshot, actor, originator, verified=None):
	proxy = frappe.session.user == "Administrator"
	tasks = (
		snapshot["active"] if proxy else [t for t in snapshot["active"] if actor and t["user_id"] == actor]
	)
	if len(tasks) != 1:
		return
	task = tasks[0]
	uid = task["user_id"]
	if (
		not uid
		or uid == originator
		or task["node_name"] not in APPROVAL_NODES
		or not task["task_id"].isdecimal()
	):
		return
	if not proxy:
		return task

	from .procurement_demand_approval import original_requester

	# An imported OA record can be owned by Administrator. Check the actual applicant.
	if not task["activity_id"] or original_requester(
		frappe._dict(source_type="OA"),
		{"oa_handoff": {"originator_user_id": originator}},
		"Administrator",
		admin_proxy=True,
	):
		return
	# Reuse repeated names in this list only. The live read independently verifies the binding.
	if verified is None:
		verified = {}
	if uid not in verified:
		user = frappe.db.get_value(
			"User",
			{"dingtalk_user_id": uid, "enabled": 1, "user_type": "System User"},
			["name", "full_name"],
			as_dict=True,
		)
		verified[uid] = (
			user
			if (
				user
				and user.name not in ("Administrator", "Guest")
				and routes._binding_status(user.name)[0] == uid
			)
			else None
		)
	if user := verified[uid]:
		return dict(task, proxy_for=user.full_name or user.name, proxy_account=user.name)


def _task_key(ref):
	return "procurement:oa:" + sources.contract.oa.application_id(ref)


def _sent_key(ref, task):
	return _task_key(ref) + ":sent:" + task["task_id"]


def _batch(corp, refs):
	from .procurement_sourcing_queue import _archive_connection, _query_budget

	# One archive query for cache misses, never a DingTalk request per row.
	keys = {ref["process_instance_id"]: _task_key(ref) for ref in refs if ref["corp_id"] == corp}
	if not keys:
		return {}
	cached = site_cache.read_many(frappe.cache, keys.values())
	states = {i: json.loads(v) for i, v in zip(keys, cached, strict=True) if v}
	missing = list(keys.keys() - states.keys())
	if missing:
		with _archive_connection() as conn, conn.cursor() as cur:
			_query_budget(cur)
			cur.execute(
				"""SELECT process_instance_id, business_id, status, result, finish_time,
				raw_payload::jsonb->'tasks' AS tasks, raw_payload::jsonb->>'bizAction' AS action
				FROM costing_read.approval_instances_v2 WHERE corp_id=%s AND process_instance_id=ANY(%s)
				AND process_code=ANY(%s) AND deleted_at IS NULL""",
				(corp, missing, list(sources.contract.PROCESS_CODES)),
			)
			for raw in cur.fetchall():
				instance = raw["process_instance_id"]
				state = _snapshot(
					instance,
					dict(
						businessId=raw["business_id"],
						status=raw["status"],
						result=raw["result"],
						finishTime=raw["finish_time"],
						tasks=raw["tasks"],
						bizAction=raw["action"],
					),
				)
				# A live decision may have finished while the archive query was running.
				if not site_cache.write(frappe.cache, keys[instance], json.dumps(state), ex=45, nx=True):
					state = json.loads(site_cache.read(frappe.cache, keys[instance]) or "null")
				if state:
					states[instance] = state
	return states


def annotate(running):
	corp = ding.setting("dingtalk_corp_id") or ding.setting("overseas_costing_dingtalk_corp_id")
	if not corp or not frappe.conf.get("purchase_source_sync_enabled"):
		return
	user = frappe.session.user
	actor = routes._binding_status(user)[0] if user not in ("Administrator", "Guest") else None
	states = _batch(corp, [ref for _, ref in running.values()])
	verified = {}
	for row, ref in running.values():
		state = states.get(ref["process_instance_id"])
		if not state or ref["corp_id"] != corp or state["number"] != ref["business_id"]:
			continue
		row.update(oa_status=state["status"], oa_result=state["result"])
		if state["active"]:
			row["oa_node"] = state["active"][0]["node_name"]
		if task := _task(state, actor, row["originator"], verified):
			if site_cache.read(frappe.cache, _sent_key(ref, task)):
				row["oa_checking"] = True
				continue
			row["oa_task"] = digest([row["name"], task])
			row["oa_node"] = task["node_name"]
			if task.get("proxy_for"):
				row["oa_proxy_for"] = task["proxy_for"]


def _current(name, actor):
	from .procurement_ledger import ledger

	# Re-apply company, line visibility, ERP handoff and order checks on every read and write.
	row = next((r for r in ledger("Production")["rows"] if r["name"] == name and r.get("oa_task")), None)
	if not row:
		return None
	source = sources._json(frappe.db.get_value(sources.DOCTYPE, row["source_name"], sources.SOURCE_FIELD))
	ref = source["oa_identity"]
	instance = ref["process_instance_id"]
	if row["source_url"] != sources.contract.dingtalk_approval_url(instance, identity=ref):
		return None
	client = ding.Client()
	detail = client.detail(instance)
	if not _matches(detail, source):
		return None
	state = _snapshot(instance, detail)
	site_cache.write(frappe.cache, _task_key(ref), json.dumps(state), ex=45)
	task = _task(state, actor, source["originator_user_id"])
	if not task or digest([name, task]) != row["oa_task"]:
		return None
	fields = detail.get("formComponentValues")
	if not fields:
		return None
	live = sources._normalize(
		dict(
			ref,
			business_id=detail["businessId"],
			process_code=source["process_code"],
			originator_user_id=detail["originatorUserId"],
			create_time=detail["createTime"],
			status=state["status"],
			result=state["result"],
			form_component_values=fields,
		)
	)
	if any(
		source.get(k) != live.get(k)
		for k in (
			"original_fields",
			"requested_amount",
			"currency",
			"sourcing_tables",
			"goods_lane",
			"sourcing_kind",
			"is_reimbursement",
			"approval_purchasing_subject",
		)
	):
		return None
	revision = digest([row["oa_task"], row["source_version"], fields, detail.get("operationRecords")])
	return row, source, task, revision, client


def _matches(detail, source):
	return (
		isinstance(detail, dict)
		and detail.get("businessId") == source["business_id"]
		and detail.get("originatorUserId") == source["originator_user_id"]
		and detail.get("processCode", source["process_code"]) == source["process_code"]
		and all(
			detail.get(key, source["oa_identity"][k]) == source["oa_identity"][k]
			for key, k in (("corpId", "corp_id"), ("processInstanceId", "process_instance_id"))
		)
	)


@frappe.whitelist(methods=["GET"])
def get_review(name: str):
	return _review(name)


@frappe.whitelist(methods=["POST"])
def decide(name: str, revision: str, decision: str, reason: str = ""):
	if decision not in ("agree", "refuse") or not revision:
		terms.denied()
	proxy = frappe.session.user == "Administrator"
	reason = terms.plain(reason, required=proxy or decision == "refuse", limit=800 if proxy else 1024)
	return _review(name, revision, decision, reason)


def _review(name, revision=None, decision=None, reason=None):
	actor = None
	if frappe.session.user != "Administrator":
		routes.named_user(frappe.session.user)
		actor = routes.binding(frappe.session.user)
	try:
		current = _current(name, actor)
	except ding.DingError:
		return {"state": "unavailable"}
	if not current:
		return {"state": "changed"}
	row, source, task, version, client = current
	if not decision:
		return {"state": "ready", "revision": version, "row": row}
	if revision != version:
		return {"state": "changed"}
	return _execute(client, source, task, decision, reason, row["source_name"])


def _signed_tasks():
	"""Only settled personal tasks. A confirmed proxy belongs to its operator."""
	user = frappe.session.user
	acted = set()
	for entry in frappe.get_all(
		"Comment",
		filters=dict(LOG_FILTERS),
		fields=["creation", "subject", "content"],
		order_by="creation asc",
		limit=0,
	):
		meta = json.loads(entry.subject.removeprefix(PROXY_LOG + " "))
		key = (meta["identity"], str(meta["task"]["task_id"]))
		if not entry.content.startswith(RECEIPT["rejected"]):
			acted.add(key)
		if user == "Administrator" and entry.content.startswith(RECEIPT["confirmed"]):
			yield (
				key[0],
				dict(
					mode="ledger_oa", at=str(entry.creation), approved=meta["decision"] == "agree", proxy=True
				),
			)
	if user == "Administrator":
		return
	corp = ding.setting("dingtalk_corp_id") or ding.setting("overseas_costing_dingtalk_corp_id")
	actor = routes._binding_status(user)[0]
	if not corp or not actor:
		return
	from .procurement_sourcing_queue import _archive_connection, requested_time

	with _archive_connection() as conn, conn.cursor() as cur:
		cur.execute(
			"""SELECT corp_id, process_instance_id, task->>'taskId' AS task_id,
			COALESCE(NULLIF(task->>'finishTime',''),task->>'endTime') AS finished, finish_time, create_time,
			upper(task->>'result') AS result
			FROM costing_read.approval_instances_v2 CROSS JOIN LATERAL
			jsonb_array_elements(CASE WHEN jsonb_typeof(raw_payload::jsonb->'tasks')='array'
				THEN raw_payload::jsonb->'tasks' ELSE '[]'::jsonb END) AS t(task)
			WHERE corp_id=%s AND process_code=ANY(%s) AND deleted_at IS NULL AND create_time >= %s
			AND task->>'userId'=%s AND COALESCE(NULLIF(task->>'nodeName',''), task->>'taskGroupName')=ANY(%s)
			AND upper(task->>'status') IN ('COMPLETED','FINISHED') AND upper(task->>'result') IN ('AGREE','REFUSE')
			AND COALESCE(NULLIF(task->>'finishTime',''),task->>'endTime') IS NOT NULL""",
			(
				corp,
				list(sources.contract.PROCESS_CODES),
				sources.contract.oa.START,
				actor,
				list(APPROVAL_NODES),
			),
		)
		for row in cur.fetchall():
			sid = sources.contract.oa.application_id(row)
			if (sid, row["task_id"]) not in acted:
				at = requested_time(row["finished"], row["finish_time"] or row["create_time"])
				yield sid, dict(mode="ledger_oa", at=str(at), approved=row["result"] == "AGREE")


def signed_rows(name, unavailable):
	from . import procurement_sourcing_queue as queue
	from . import procurement_transition as transition
	from .procurement_ledger import _linked_orders

	if not routes.buyer() or not frappe.conf.get("purchase_source_sync_enabled"):
		return []
	trails = {}
	try:
		for sid, event in _signed_tasks():
			if not name or sid == queue.mirror_identity(name):
				trails.setdefault(sid, []).append(event)
	except Exception:
		frappe.log_error(title="DingTalk procurement history unavailable")
		unavailable.add("OA")
		return []
	if not trails:
		return []
	data = dict(rows=[], dingtalk_partial=False)
	transition.merge_ledger(data, identities=list(trails))
	if data.get("dingtalk_unavailable") or data.get("dingtalk_partial"):
		unavailable.add("OA")
	result = []
	for doc in data["rows"]:
		trail = trails.get(queue.mirror_identity(doc["name"]))
		if not trail or not doc.get("all_items") or (name and doc["name"] != name):
			continue
		trail.sort(key=lambda e: e["at"])
		row = dict(
			name=doc["name"],
			purchase_type="Production",
			title=doc.get("title"),
			company=doc.get("company"),
			applicant=doc.get("applicant"),
			trail=trail,
			folio=(doc.get("source_ref") or {}).get("business_id") or doc["name"],
		)
		if name:
			detail = {
				k: doc.get(k)
				for k in ("name", "source_url", "source_ref", "oa_status", "oa_result", "item_preview")
			}
			detail.update(_linked_orders(doc.get("purchase_orders") or []))
			detail["orders_partial"] = doc.get("orders_partial")
			row["detail"] = detail
		result.append(row)
	return result


@frappe.whitelist(methods=["GET"])
def proxy_history(start: int = 0):
	if frappe.session.user != "Administrator" or start < 0:
		terms.denied()
	entries = frappe.get_all(
		"Comment",
		filters=dict(LOG_FILTERS),
		fields=["creation", "name", "subject", "content"],
		order_by="creation desc, name desc",
		limit_start=start,
		limit_page_length=31,
	)
	rows = []
	for r in entries[:30]:
		meta = json.loads(r.subject.removeprefix(PROXY_LOG + " "))
		rows.append(
			dict(
				at=r.creation,
				folio=meta["folio"],
				text=unescape(r.content),
				check=r.name if r.content.startswith(RECEIPT["checking"]) else None,
			)
		)
	return {"rows": rows, "more": len(entries) > 30}


@frappe.whitelist(methods=["POST"])
def check_proxy_receipt(name: str):
	if frappe.session.user != "Administrator":
		terms.denied()
	record = frappe.db.get_value(
		"Comment",
		dict(LOG_FILTERS, name=name),
		["name", "subject", "content", "reference_name"],
		as_dict=True,
	)
	if not record or not record.content.startswith(RECEIPT["checking"]):
		terms.denied()
	meta = json.loads(record.subject.removeprefix(PROXY_LOG + " "))
	source = sources._json(frappe.db.get_value(sources.DOCTYPE, record.reference_name, sources.SOURCE_FIELD))
	if (
		source.get("business_id") != meta["folio"]
		or source.get("process_code") not in sources.contract.PROCESS_CODES
		or sources.contract.oa.application_id(source["oa_identity"]) != meta["identity"]
	):
		return {"state": "changed"}
	try:
		outcome = _receipt(ding.Client(), source, meta["task"], meta["decision"], meta["remark_digest"])
	except ding.DingError:
		return {"state": "unavailable"}
	_update_record(record, outcome)
	return outcome


def _record_proxy(source_name, source, task, decision, remark):
	# Keep matching keys independent of the translated, human-readable timeline entry.
	meta = dict(
		folio=source["business_id"],
		identity=sources.contract.oa.application_id(source["oa_identity"]),
		task={k: task[k] for k in ("task_id", "user_id", "activity_id")},
		decision=decision,
		remark_digest=digest(remark),
	)
	text = " · ".join((remark, task["node_name"], task["proxy_account"]))
	record = frappe.get_doc(
		doctype="Comment",
		reference_doctype=sources.DOCTYPE,
		reference_name=source_name,
		comment_type="Workflow",
		subject=PROXY_LOG + " " + json.dumps(meta),
		comment_by=frappe.session.user,
		content=frappe.utils.escape_html(RECEIPT["checking"] + " · " + text),
	).insert()
	# A lost HTTP response cannot roll back a DingTalk decision. Persist the intent before sending it.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	return record


def _update_record(record, outcome):
	if outcome["state"] in ("confirmed", "rejected"):
		frappe.db.set_value(
			"Comment",
			record.name,
			"content",
			record.content.replace(RECEIPT["checking"], RECEIPT[outcome["state"]], 1),
		)


def _execute(client, source, task, decision, reason, source_name):
	ref = source["oa_identity"]
	proxy = task.get("proxy_for")
	if proxy:
		action = "同意当前节点" if decision == "agree" else "拒绝本次申请"
		reason = (
			f"【ERP 代审批】Administrator 代 {proxy} {action}。代审批原因 {reason}（任务 {task['task_id']}）"
		)
		if len(reason) > 1024:
			terms.fail("请缩短代审批原因")
	# Two browser tabs can both pass the last live read. Never retry a write with an uncertain response.
	sent = _sent_key(ref, task)
	if not site_cache.write(frappe.cache, sent, "1", ex=900, nx=True):
		return {"state": "checking"}
	if proxy:
		try:
			record = _record_proxy(source_name, source, task, decision, reason)
		except Exception:
			site_cache.remove(frappe.cache, sent)
			raise
	outcome = _send(client, source, task, decision, reason)
	if proxy:
		_update_record(record, outcome)
	return outcome


def _send(client, source, task, decision, reason):
	ref = source["oa_identity"]
	instance, task_id = ref["process_instance_id"], task["task_id"]
	log = frappe.logger("procurement")
	log.info(
		"DingTalk review user=%s folio=%s task=%s decision=%s",
		frappe.session.user,
		source["business_id"],
		task_id,
		decision,
	)
	try:
		response = client.api(
			"POST",
			"/workflow/processInstances/execute",
			json={
				"processInstanceId": instance,
				"taskId": int(task_id),
				"actionerUserId": task["user_id"],
				"result": decision,
				"remark": reason or "",
			},
		)
		accepted = response.get("success") is True and response.get("result") is True
	except ding.Rejected:
		site_cache.remove(frappe.cache, _sent_key(ref, task))
		return {"state": "rejected"}
	except ding.DingError:
		accepted = False
	outcome = _receipt(client, source, task, decision, digest(reason) if task.get("proxy_for") else None)
	log.info(
		"DingTalk review folio=%s task=%s accepted=%s state=%s",
		source["business_id"],
		task_id,
		accepted,
		outcome["state"],
	)
	return outcome


def _receipt(client, source, task, decision, remark_digest):
	ref = source["oa_identity"]
	try:
		detail = client.detail(ref["process_instance_id"])
	except ding.DingError:
		detail = None
	if _matches(detail, source):
		state = _snapshot(ref["process_instance_id"], detail)
		site_cache.write(frappe.cache, _task_key(ref), json.dumps(state), ex=60)
		finished = any(
			str(t.get("taskId")) == task["task_id"]
			and t.get("userId") == task["user_id"]
			and t.get("status") in ("COMPLETED", "FINISHED")
			and str(t.get("result")).lower() == decision
			for t in detail.get("tasks") or []
		)
		# A simultaneous personal approval with the same decision is not a proxy receipt.
		if finished and remark_digest:
			finished = any(
				op.get("userId") == task["user_id"]
				and op.get("activityId") == task["activity_id"]
				and str(op.get("result")).lower() == decision
				and digest(op.get("remark")) == remark_digest
				for op in detail.get("operationRecords") or []
			)
		if finished:
			return {"state": "confirmed", "status": state["status"], "result": state["result"]}
	return {"state": "checking"}
