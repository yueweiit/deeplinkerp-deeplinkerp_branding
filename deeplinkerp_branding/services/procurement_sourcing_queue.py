"""Which legacy DingTalk requests still belong in the buyer's requisition queue."""

import json
import pickle
import re
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from time import monotonic

import frappe
from frappe.utils import convert_utc_to_system_timezone
from pypika import CustomFunction

from . import procurement_source_kind as kinds
from . import procurement_sourcing_intake as intake
from . import procurement_sourcing_terms as terms
from . import purchase_source_contract as contract
from . import purchase_source_service as service
from .operating_expense_contract import digest

LIVE_PREFIX = "OA-REQ-"
HISTORY_PREFIX = "OA-HISTORY-"
ARCHIVES = {"history", "service", "subcontract", "mixed", "unclassified"}
_ledger_timing = ContextVar("procurement_ledger_timing", default=None)


@contextmanager
def interactive_ledger():
	"""A list GET can show incomplete sources. Decisions and warmers cannot."""
	started = monotonic()
	timing = {"lock": 0, "connect": 0, "refresh": 0, "deadline": started + 4, "index_error": False}
	token = _ledger_timing.set(timing)
	try:
		yield timing
	finally:
		_ledger_timing.reset(token)
		elapsed = monotonic() - started
		if elapsed >= 2:
			frappe.logger("procurement").warning(
				"Slow ledger (s): total=%.3f lock=%.3f connect=%.3f index_query=%.3f",
				elapsed,
				timing["lock"],
				timing["connect"],
				timing["refresh"],
			)


def requested_time(raw, stored):
	# DingTalk's original approval form uses Beijing wall time with a trailing Z, including older imports.
	beijing = timezone(timedelta(hours=8))
	try:
		if (isinstance(raw, (int, float)) and not isinstance(raw, bool)) or (
			isinstance(raw, str) and raw.isdecimal()
		):
			stored = datetime.fromtimestamp(float(raw) / 1000, UTC)
		elif isinstance(raw, str) and raw:
			parsed = datetime.fromisoformat(raw.removesuffix("Z"))
			stored = parsed if parsed.tzinfo else parsed.replace(tzinfo=beijing)
	except (OverflowError, OSError, ValueError):
		pass
	if stored.tzinfo is None:
		stored = stored.replace(tzinfo=beijing)
	return convert_utc_to_system_timezone(stored.astimezone(UTC)).replace(tzinfo=None)


def warm_source_index():
	"""Refresh only the shared routing headers. Never sync, submit or notify from this job."""
	if frappe.conf.get("purchase_source_sync_enabled") and not frappe.conf.get("maintenance_mode"):
		_source_index(warm=True)


@contextmanager
def _measure_part(part):
	timing = _ledger_timing.get()
	if timing is None:
		yield
		return
	started = monotonic()
	try:
		yield
	finally:
		timing[part] += monotonic() - started


def _query_budget(cursor):
	"""Cap each read by the remaining interactive budget, never the background refresh."""
	timing = _ledger_timing.get()
	if timing is not None:
		remaining = int((timing["deadline"] - monotonic()) * 1000)
		if remaining <= 0:
			raise TimeoutError("Ledger archive read budget exhausted")
		cursor.execute(f"SET LOCAL statement_timeout = {remaining}")


def _archive_connection():
	"""Retry opening the read-only source once. Never replay an operation."""
	from psycopg.errors import ConnectionTimeout

	from .operating_expenses import _oa_connection

	source = _oa_connection()
	timing = _ledger_timing.get()
	if timing is not None:
		if timing["deadline"] - monotonic() < 2:
			raise ConnectionTimeout("Ledger archive connection budget exhausted")
		source.config = replace(source.config, connect_timeout=min(source.config.connect_timeout, 2))
		with _measure_part("connect"):
			return source._connection()
	try:
		return source._connection()
	except ConnectionTimeout:
		return source._connection()


def _source_index(*, warm=False):
	timing = _ledger_timing.get()
	if timing is None:
		return _read_source_index(warm)
	if timing["index_error"]:
		raise TimeoutError("Approval index unavailable for this list")
	try:
		return _read_source_index(warm)
	except Exception:
		# A failed refresh is shared only inside this one read, never between users.
		timing["index_error"] = True
		raise


def _read_source_index(warm):
	key = "procurement-sourcing:original-form-routing:v8"
	cache = frappe.cache

	def current():
		# Refresh in advance under the same lock. Readers can still use unexpired headers.
		if warm and cache.ttl(cache.make_key(key)) <= 45:
			return None
		return cache.get_value(key, use_local_cache=False)

	cached = current()
	if cached is not None:
		return cached
	timing = _ledger_timing.get()
	wait = max(0, 1 - timing["lock"]) if timing is not None else 45
	with ExitStack() as stack:
		with _measure_part("lock"):
			lock = stack.enter_context(
				cache.lock(cache.make_key(key + ":refresh"), timeout=120, blocking_timeout=wait)
			)
		cached = current()
		if cached is not None:
			return cached
		previous = cache.get_value(key + ":by-revision", use_local_cache=False) or {}
		with _archive_connection() as conn, conn.cursor() as cursor:
			with _measure_part("refresh"):
				active = _index_updates(cursor, previous)
		return _publish_index(cache, key, lock, active)


def _publish_index(cache, key, lock, active):
	from frappe.utils.redis_wrapper import DEFAULT_PICKLE_PROTOCOL

	headers = {sid: pair[1] for sid, pair in active.items()}
	# Publish both Frappe cache values only while we still own the lock, even after a worker pause.
	with cache.pipeline() as tx:
		tx.watch(lock.name)
		if not lock.owned():
			raise TimeoutError("Procurement source refresh lease expired")
		tx.multi()
		tx.set(cache.make_key(key + ":by-revision"), pickle.dumps(active, DEFAULT_PICKLE_PROTOCOL), ex=86400)
		tx.set(cache.make_key(key), pickle.dumps(headers, DEFAULT_PICKLE_PROTOCOL), ex=60)
		tx.execute()
	return headers


def _index_updates(cursor, previous, batch_size=64):
	from psycopg.errors import QueryCanceled

	# Read the active identities first. A withdrawal disappears even if its former revision is cached.
	_query_budget(cursor)
	cursor.execute(
		"""SELECT corp_id, process_instance_id, create_time, updated_at, status
		FROM costing_read.approval_instances_v2 WHERE process_code=ANY(%s) AND deleted_at IS NULL
			AND create_time >= %s AND ((status='RUNNING' AND finish_time IS NULL AND COALESCE(result,'') IN ('','agree'))
				OR (status='COMPLETED' AND result='agree'))""",
		(list(contract.PROCESS_CODES), contract.oa.START),
	)
	changed, active = [], {}
	for row in cursor.fetchall():
		sid = contract.oa.application_id(row)
		stamp = (row["updated_at"], row["create_time"], row["status"])
		if row["updated_at"] is not None and sid in previous and previous[sid][0] == stamp:
			active[sid] = previous[sid]
		else:
			changed.append((sid, stamp, row))
	pattern = _choice_pattern()
	batches = [changed[start : start + batch_size] for start in range(0, len(changed), batch_size)][::-1]
	while batches:
		batch = batches.pop()
		_query_budget(cursor)
		try:
			rows = _changed_rows(cursor, pattern, batch)
		except QueryCanceled as error:
			if _ledger_timing.get() is not None:
				raise
			if len(batch) <= 16 or not str(error).startswith("canceling statement due to statement timeout"):
				raise
			# This reader owns a read-only OA connection. Retry only this batch, never a partial index.
			cursor.connection.rollback()
			mid = len(batch) // 2
			batches.extend((batch[mid:], batch[:mid]))
			continue
		wanted = {sid: stamp for sid, stamp, row in batch}
		for row in rows:
			sid = contract.oa.application_id(row)
			stamp = (row["updated_at"], row["create_time"], row["status"])
			if wanted.get(sid) != stamp:
				continue  # The source changed mid-read. Do not advertise it until the next refresh.
			header = kinds.routing_header([json.loads(c, parse_float=str) for c in row["choices"] or []])
			header["apply_date"] = (
				contract.oa.timestamp(row["create_time"])
				.astimezone(timezone(timedelta(hours=8)))
				.date()
				.isoformat()
			)
			header["created"] = requested_time(row["raw_created"], row["create_time"])
			active[sid] = (stamp, header)
	return active


def _choice_pattern():
	labels = (
		label
		for group in (*kinds.FIELDS.values(), kinds.DATE_LABELS, *kinds.TABLE_LABELS.values())
		for label in group
	)
	pattern = "^(" + "|".join(re.escape(label).replace(r"\ ", "[[:space:]]*") for label in labels) + ")"
	return pattern


def _changed_rows(cursor, pattern, batch, *, archive=False):
	# Archived withdrawals/refusals must never enter the active index.
	status = (
		""
		if archive
		else """AND (
		(status='RUNNING' AND finish_time IS NULL AND COALESCE(result,'') IN ('','agree'))
		OR (status='COMPLETED' AND result='agree'))"""
	)
	cursor.execute(
		"""SELECT corp_id, process_instance_id, updated_at, status, result, create_time, raw_payload::jsonb->>'createTime' AS raw_created,
			ARRAY(SELECT (CASE WHEN COALESCE(NULLIF(btrim(c->>'name'),''),btrim(c->>'label')) ~* %s
				THEN c ELSE c - 'value' END)::text
				FROM jsonb_array_elements(CASE WHEN jsonb_typeof(form_component_values)='array'
					THEN form_component_values ELSE '[]'::jsonb END) c
				WHERE (COALESCE(NULLIF(btrim(c->>'name'),''),btrim(c->>'label')) ~* %s AND NULLIF(c->>'value','') IS NOT NULL)
					OR c ?| ARRAY['details','children','items']) AS choices
			FROM costing_read.approval_instances_v2 WHERE (corp_id, process_instance_id) IN
				(SELECT * FROM unnest(%s::text[],%s::text[])) AND deleted_at IS NULL """
		+ status,
		(
			pattern,
			pattern,
			[r["corp_id"] for _, _, r in batch],
			[r["process_instance_id"] for _, _, r in batch],
		),
	)
	return cursor.fetchall()


def request_class(doc, state):
	"""Project pre-split requests without changing a signed demand's approval basis."""
	if state.get("purchase_type") or state.get("order_purchase_type"):
		return state.get("purchase_type") or state["order_purchase_type"], state.get("goods_category")
	if doc.source_type == "OA":
		if doc.get("ding_stage"):
			return None, None  # Outside the goods queues.
		ref = state.get("source_ref") or {}
		if state.get("oa_handoff") and ref.get("corp_id") and ref.get("process_instance_id"):
			try:
				index = _source_index()
			except Exception:
				if _ledger_timing.get() is None:
					raise
				return None, None
			header = index.get(contract.oa.application_id(ref))
			if header:
				return kinds.goods_lane(dict(header, business_id=ref.get("business_id"))), header.get(
					"goods_category"
				)
	if doc.source_type == "Manual":
		hints = {
			kinds.item_suggestion(None, line.get("item_name"), line.get("goods_type") == "Mould")
			for line in state.get("lines", [])
		}
		if hints == {"Daily"}:
			return "Daily", None
	return "Production", None


def request_type(doc, state):
	return request_class(doc, state)[0]


def managed(source_name):
	return bool(
		source_name
		and frappe.get_meta(service.DOCTYPE).has_field(service.SOURCE_ID_FIELD)
		and frappe.db.get_value(service.DOCTYPE, source_name, service.SOURCE_ID_FIELD)
	)


def _linked_sources(names, *, include_cancelled=False):
	return set(order_links(names, include_cancelled=include_cancelled))


def order_links(names, *, include_cancelled=True):
	"""Internal identity map; caller must check PO visibility before disclosing any names."""
	linked = {}
	if not names:
		return linked
	meta = frappe.get_meta("Purchase Order")
	if meta.has_field("custom_oa_purchase_expense"):
		filters = {"custom_oa_purchase_expense": ["in", names]}
		if not include_cancelled:
			filters["docstatus"] = ["!=", 2]
		for source, order in frappe.get_all(
			"Purchase Order",
			filters=filters,
			fields=["custom_oa_purchase_expense", "name"],
			as_list=True,
			limit_page_length=0,
		):
			linked.setdefault(source, set()).add(order)
	# Both join paths are independent; an order may be linked through either or both.
	request = frappe.qb.DocType("DLP Sourcing Request")
	order_doc = frappe.qb.DocType("Purchase Order")
	link = frappe.qb.DocType("DLP Sourcing Order")
	base = frappe.qb.from_(request)
	paths = [
		base.join(link)
		.on(link.parent == request.name)
		.join(order_doc)
		.on(order_doc.name == link.purchase_order)
	]
	if meta.has_field("custom_sourcing_request"):
		paths.append(base.join(order_doc).on(order_doc.custom_sourcing_request == request.name))
	for path in paths:
		query = (
			path.select(request.source_name, order_doc.name)
			.distinct()
			.where((request.source_type == "OA") & request.source_name.isin(names))
		)
		if not include_cancelled:
			query = query.where(order_doc.docstatus < 2)
		for source, order in query.run():
			linked.setdefault(source, set()).add(order)
	return linked


def excluded_native(*, unavailable=None):
	"""Use identities only. A buyer does not need access to an order's contents to leave this queue."""
	from . import procurement_sourcing_record as rec
	from .procurement_sourcing_sources import CLOSED

	hidden = set()
	if frappe.get_meta(service.DOCTYPE).has_field(service.SOURCE_ID_FIELD):
		hidden.update(
			r[0]
			for r in frappe.db.sql("""SELECT r.name FROM `tabDLP Sourcing Request` r
			JOIN `tabOA Purchase Request` s ON s.name=r.source_name
			WHERE r.source_type='OA' AND (COALESCE(s.purchase_order,'') != '' OR
				(COALESCE(s.custom_purchase_source_id,'') != '' AND JSON_EXTRACT(r.payload,'$.oa_handoff') IS NULL))""")
		)
	hidden.update(
		r[0]
		for r in frappe.db.sql(
			"""SELECT r.name FROM `tabDLP Sourcing Request` r
		JOIN `tabMaterial Request` mr ON mr.name=r.source_name WHERE r.source_type='Material Request'
		AND (mr.docstatus!=1 OR mr.status IN %(closed)s)""",
			{"closed": CLOSED},
		)
	)
	hidden.update(
		frappe.get_all(
			"DLP Sourcing Order",
			filters={"parenttype": rec.REQUEST, "purchase_order": ["is", "set"]},
			pluck="parent",
			limit_page_length=0,
		)
	)
	if frappe.get_meta("Purchase Order").has_field("custom_sourcing_request"):
		hidden.update(
			frappe.get_all(
				"Purchase Order",
				filters={"custom_sourcing_request": ["is", "set"], "docstatus": ["!=", 2]},
				pluck="custom_sourcing_request",
				limit_page_length=0,
			)
		)
	return hidden | inactive_adoptions(unavailable=unavailable)


def inactive_adoptions(*, unavailable=None):
	if not frappe.get_meta(service.DOCTYPE).has_field(service.SOURCE_FIELD):
		return set()
	rows = frappe.qb.DocType("DLP Sourcing Request")
	mirror = frappe.qb.DocType(service.DOCTYPE)
	extract = CustomFunction("JSON_EXTRACT", ["document", "path"])
	found = (
		frappe.qb.from_(rows)
		.join(mirror)
		.on(rows.source_name == mirror.name)
		.select(
			rows.name,
			extract(rows.payload, "$.oa_handoff.shipment").as_("shipment"),
			mirror.name.as_("source_name"),
			mirror[service.SOURCE_FIELD],
			mirror.target_company,
			mirror[service.CONFIRMED_FIELD],
			mirror[service.BENEFICIARY_FIELD],
		)
		.where(
			(rows.source_type == "OA")
			& (rows.status != "Ordered")
			& extract(rows.payload, "$.oa_handoff").isnotnull()
		)
		.run(as_dict=True)
	)
	hidden = set()
	if not found:
		return hidden
	try:
		index = _source_index()
	except Exception:
		frappe.log_error(title="Procurement queue: DingTalk eligibility unavailable")
		hidden.update(row.name for row in found)
		if unavailable is not None:
			unavailable.update(hidden)
		return hidden
	for row in found:
		source = service._json(row.get(service.SOURCE_FIELD))
		header = index.get(source.get("source_id"))
		if not header:
			hidden.add(row.name)
			continue
		source.update(header)
		if (
			phase_for(
				source,
				source_facts(frappe._dict(row, name=row.source_name), source)[2],
				shipment=bool(row.shipment),
			)
			!= "ready"
		):
			hidden.add(row.name)
	return hidden


def open_sources(name=None, *, scope=None, company_filter=None, unreadable=None):
	return _source_pairs(name, "ready", scope, company_filter, unreadable)


def archived_sources(name=None, *, scope=None, company_filter=None, unreadable=None, stage="history"):
	return _source_pairs(name, stage, scope, company_filter, unreadable)


def source_detail(name):
	rows = _source_pairs(name, None, None, None, None)
	if not rows:
		frappe.throw(frappe._("This request is no longer in the purchasing queue."), frappe.DoesNotExistError)
	return rows[0]


def mirror_identity(name):
	return "oa:" + name.removeprefix(LIVE_PREFIX).removeprefix(HISTORY_PREFIX)


def source_facts(doc, source):
	# A DingTalk status transition alone does not change an ERP-approved material list.
	company, due, lines, _ = intake._source_facts(doc, {**source, "eligible": True})
	title = str(source.get("description") or source.get("business_id") or "").strip()[:140]
	lines = intake.original_goods_cells(source, lines)
	basis = source.get("sourcing_tables") or [
		source.get("items"),
		source.get("sourcing_line_terms"),
		source.get("processors"),
	]
	return (
		company,
		due,
		lines,
		digest(
			[
				source.get("oa_identity"),
				company,
				due,
				title,
				lines,
				basis,
				kinds.application_day(source),
				source.get("sourcing_kind"),
				source.get("currency"),
				source.get("originator_user_id"),
				source.get("business_id"),
			]
		),
		title,
	)


def phase_for(source, lines, services=None, *, shipment=False):
	if services is None:
		services = kinds.catalogue_services(line.get("item_code") for line in lines)
	return intake.handoff_stage(source, lines, services, shipment=shipment)


def recent_pairs(start, end, scope, unreadable, *, lane=None, pending_only=False, identities=None):
	"""Read all statuses, including closed/linked mirrors. Never publish these as orderable requests."""
	from .operating_expenses import _oa_connection

	if not frappe.get_meta(service.DOCTYPE).has_field(service.SOURCE_ID_FIELD):
		return []
	filters = {service.SOURCE_ID_FIELD: ["is", "set"]}
	if identities is not None:
		filters[service.SOURCE_ID_FIELD] = ["in", identities]
	if pending_only:
		# Written alongside the mirror payload. Skip completed history before reading its lines.
		filters["approval_status"] = "RUNNING"
	if not lane:
		filters["apply_date"] = ["between", [start, end]]
	docs = frappe.get_all(
		service.DOCTYPE,
		fields=[
			"name",
			service.SOURCE_FIELD,
			service.SOURCE_ID_FIELD,
			*([service.EVIDENCE_FIELD] if lane else []),
			"apply_date",
			"target_company",
			"purchase_order",
			service.CONFIRMED_FIELD,
			service.BENEFICIARY_FIELD,
		],
		filters=filters,
		order_by="apply_date desc, name",
		limit_page_length=0,
	)
	mirrors = {}
	for doc in docs:
		try:
			source = service._json(doc.get(service.SOURCE_FIELD))
			sid = doc.get(service.SOURCE_ID_FIELD)
			if (
				source.get("source_id") != sid
				or contract.oa.application_id(source["oa_identity"]) != sid
				or source.get("process_code") not in contract.PROCESS_CODES
			):
				raise ValueError
			mirrors[sid] = (doc, source)
		except (TypeError, ValueError, KeyError, AttributeError):
			unreadable.append(doc.name)
	if not mirrors:
		return []
	if lane:
		# Full ledger uses the regular sync snapshot, including records with no legacy apply_date.
		index = _source_index()
		prepared = []
		for sid, (doc, source) in mirrors.items():
			source.update(index.get(sid, {}))
			if kinds.goods_lane(source) != lane or source.get("deleted_at") or source.get("out_of_scope"):
				continue
			try:
				prepared.append((doc, source, source_facts(doc, source)))
			except (TypeError, ValueError, KeyError, frappe.ValidationError):
				unreadable.append(doc.name)
		return _comparison_pairs(prepared, scope, unreadable, lane)
	batch = [(sid, None, s["oa_identity"]) for sid, (_, s) in mirrors.items()]
	originals = {}
	with _oa_connection()._connection() as conn, conn.cursor() as cursor:
		for offset in range(0, len(batch), 48):
			for row in _changed_rows(cursor, _choice_pattern(), batch[offset : offset + 48], archive=True):
				originals[contract.oa.application_id(row)] = row

	prepared = []
	for sid, (doc, source) in mirrors.items():
		row = originals.get(sid)
		if not row:
			continue  # deleted upstream
		try:
			source.update(
				kinds.routing_header([json.loads(c, parse_float=str) for c in row["choices"] or []])
			)
			if not kinds.goods_lane(source):
				continue
			source.update(status=row["status"], result=row["result"])
			prepared.append((doc, source, source_facts(doc, source)))
		except (TypeError, ValueError, KeyError, frappe.ValidationError):
			unreadable.append(doc.name)
	return _comparison_pairs(prepared, scope, unreadable)


def _comparison_pairs(prepared, scope, unreadable, lane=None):
	services = kinds.catalogue_services(
		line.get("item_code") for _, _, facts in prepared for line in facts[2]
	)
	rows = []
	for doc, source, facts in prepared:
		try:
			pair = _open_pair(doc, source, facts, "comparison", scope, None, services)
			if not pair:
				continue
			header, state = pair
			header.update(
				requested_at=header.requested_at if lane else str(doc.apply_date),
				archive_status=source.get("status"),
				archive_result=source.get("result"),
				original_category=source.get("goods_category"),
				original_type=source.get("goods_lane"),
				linked_order=doc.get("purchase_order"),
			)
			if lane:
				header.application_day = source.get("apply_date")
				header.cashier_status = service._json(doc.get(service.EVIDENCE_FIELD)).get(
					"payment_evidence_status"
				)
				header.oa_reviewable = (
					contract.approval_stage(source) == "running"
					and source.get("business_count") == source.get("instance_count") == 1
					and source.get("sourcing_kind") == "goods"
					and not source.get("is_reimbursement")
					and bool(source.get("business_id") and source.get("originator_user_id"))
				)
			rows.append((header, state))
		except (TypeError, ValueError, KeyError, frappe.ValidationError):
			unreadable.append(doc.name)
	return _resolve_codes(rows)


def adopted_sources(names):
	if not names:
		return set()
	return set(
		frappe.db.sql_list(
			"""SELECT source_name FROM `tabDLP Sourcing Request` WHERE source_type='OA'
		AND source_name IN %(names)s AND JSON_EXTRACT(payload,'$.oa_handoff') IS NOT NULL""",
			{"names": names},
		)
	)


def _source_pairs(name, stage, scope, company_filter, unreadable):
	meta = frappe.get_meta(service.DOCTYPE)
	if not meta.has_field(service.SOURCE_ID_FIELD):
		return []
	filters = {
		service.SOURCE_ID_FIELD: ["is", "set"],
		"purchase_order": ["is", "not set"],
		"approval_status": ["in", ["RUNNING", "COMPLETED"]],
	}
	reference = stage == "service_reference"
	if reference:
		filters.pop("purchase_order")
		filters["approval_status"] = "COMPLETED"
	if name:
		filters[service.SOURCE_ID_FIELD] = mirror_identity(name)
	if not frappe.db.exists(service.DOCTYPE, filters):
		return []
	index = _source_index()
	if not name:
		ids = [
			sid
			for sid, header in index.items()
			if (
				header.get("sourcing_kind") == "service" and not header.get("is_reimbursement")
				if reference
				else stage in (None, "history") or kinds.application_day(header) >= intake.HANDOFF_START
			)
		]
		if not ids:
			return []
		filters[service.SOURCE_ID_FIELD] = ["in", ids]
	docs = frappe.get_all(
		service.DOCTYPE,
		filters=filters,
		fields=[
			"name",
			service.SOURCE_FIELD,
			service.SOURCE_ID_FIELD,
			"approval_status",
			"apply_date",
			"target_company",
			"purchase_order",
			service.CONFIRMED_FIELD,
			service.BENEFICIARY_FIELD,
		],
		limit_page_length=0,
	)
	names = [doc.name for doc in docs]
	linked = set() if reference else _linked_sources(names, include_cancelled=True)
	adopted = set() if reference else adopted_sources(names)
	prepared = []
	for doc in docs:
		sid = doc.get(service.SOURCE_ID_FIELD)
		if doc.name in linked or sid not in index:
			continue
		try:
			source = service._json(doc.get(service.SOURCE_FIELD))
			source.update(index[sid])
			if (
				not contract.approval_stage(source)
				or sid != source.get("source_id")
				or not source.get("oa_identity")
				or sid != contract.oa.application_id(source["oa_identity"])
			):
				continue
			prepared.append((doc, source, source_facts(doc, source)))
		except (ValueError, TypeError, KeyError, frappe.ValidationError):
			if unreadable is None:
				raise
			unreadable.append(doc.name)
			frappe.log_error(title="Procurement queue: invalid DingTalk record")
	services = kinds.catalogue_services(
		line.get("item_code") for _, _, facts in prepared for line in facts[2]
	)
	rows = []
	for doc, source, facts in prepared:
		try:
			pair = _open_pair(doc, source, facts, stage, scope, company_filter, services)
			if pair and not (pair[0].ding_stage == "ready" and doc.name in adopted):
				rows.append(pair)
		except (ValueError, TypeError, KeyError, frappe.ValidationError):
			if unreadable is None:
				raise
			unreadable.append(doc.name)
			frappe.log_error(title="Procurement queue: invalid DingTalk record")
	return _resolve_codes(rows)


def _resolve_codes(rows):
	from .procurement_sourcing_read import _item_names

	items = [line for _, state in rows for line in state["lines"]]
	codes = _item_names({line["source"]["item_code"] for line in items if line["source"]["item_code"]})
	for line in items:
		line["item_code"] = codes.get(line["source"]["item_code"])
	return rows


def _open_pair(doc, source, facts, stage, scope, company_filter, services):
	sid = doc.get(service.SOURCE_ID_FIELD)
	company, due, lines, version, title = facts
	phase = phase_for(source, lines, services)
	if stage == "comparison":
		if not kinds.goods_lane(source) or phase in ("service", "mixed", "subcontract"):
			return None
		beneficiary = doc.get(service.BENEFICIARY_FIELD)
		if beneficiary and (
			not scope
			or not scope.allowed("Company", beneficiary)
			or not frappe.has_permission("Company", "read", doc=beneficiary)
		):
			return None
		phase = "comparison"
	elif stage == "service_reference":
		beneficiary = doc.get(service.BENEFICIARY_FIELD)
		if beneficiary and (
			not scope
			or not scope.allowed("Company", beneficiary)
			or not frappe.has_permission("Company", "read", doc=beneficiary)
		):
			return None
		if (
			not company
			or contract.approval_stage(source) != "pending"
			or source.get("sourcing_kind") != "service"
			or source.get("is_reimbursement")
			or source.get("processors")
			or (source.get("sourcing_tables") or {}).get("processors")
			or source.get("ambiguous_purchase_tables")
			or source.get("sourcing_tables_uncertain")
			or any(
				kinds.line_kind(line, services) == "subcontract"
				or (
					not kinds.placeholder_item_code(line.get("item_code"))
					and kinds.line_kind(line, services) == "goods"
				)
				for line in lines
			)
		):
			return None
		phase = "service_reference"
	elif (stage == "history" and phase not in ARCHIVES) or (stage and stage != "history" and phase != stage):
		return None
	subject = source.get(contract.PURCHASING_SUBJECT_FIELD) or {}
	stated = subject.get("status") == "unique" or source.get("purchasing_company_status") == "unique"
	if not company and stated and frappe.session.user != "Administrator":
		return None
	if (company_filter and company_filter != company) or (
		scope and not (company in scope.companies if company else scope.unassigned)
	):
		return None
	requested_at = source.get("created") or source.get("apply_date")
	header = frappe._dict(
		name=(LIVE_PREFIX if phase == "ready" else HISTORY_PREFIX) + sid[3:],
		source_type="OA",
		source_name=doc.name,
		company=company,
		title=title,
		status="Sourcing",
		source_version=version,
		eligible=0,
		originator=source.get("originator_user_id"),
		applicant=source.get("originator_user_name"),
		creation=requested_at,
		requested_at=requested_at,
		due_date=due,
		currency=source.get("currency"),
		orders=[],
		ding_stage=phase,
	)
	state = {
		"purchase_type": kinds.goods_lane(source),
		"goods_category": source.get("goods_category"),
		"source_ref": {"business_id": source.get("business_id"), **source["oa_identity"]},
		"requested_amount": source.get("requested_amount"),
		"source_scope_incomplete": bool(
			source.get("sourcing_tables_uncertain") or source.get("ambiguous_purchase_tables")
		),
		"offers": [],
		"audit": [],
		"lines": terms.source_lines(lines, resolve_items=False),
	}
	return header, state
