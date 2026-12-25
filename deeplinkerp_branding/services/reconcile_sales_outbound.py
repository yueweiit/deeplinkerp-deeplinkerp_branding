"""Administrator-only CRM dispatch evidence. Never submits a stock or accounting document."""

import hashlib
import json
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import frappe
import requests
from frappe.utils import get_system_timezone

from .sales_shipment_status import (
	CRM_DISPATCH,
	CRM_REVIEW,
	MES_PROGRESS,
	_history,
	crm_history,
	dispatch_signature,
	shipment_states,
)


def _totals(rows, key, field):
	totals = Counter()
	for row in rows:
		totals[row[key]] += Decimal(str(row.get(field) or 0))
	return totals


def _batch_digest(details, keys):
	"""Detect edits between batches without copying the CRM lines into ERP."""
	return hashlib.sha256(json.dumps([(k, details[k]) for k in sorted(keys)]).encode()).hexdigest()


def dispatch_record(order, row, events, zone, *, incremental=False, previous=None):
	"""Verify original order, line coverage and posted batches, not the order's modification time."""
	if (
		row.get("approvalStatus") != "APPROVED"
		or row.get("status") == "cancelled"
		or row.get("orderNo") != order.custom_crm_order_no
		or not row.get("orderId")
		or (order.custom_crm_order_id and order.custom_crm_order_id != row["orderId"])
	):
		return
	items = row.get("items") or []
	lines = order.get("items")
	demand = _totals(items, "orderItemId", "totalQuantity")
	shipped = _totals(items, "orderItemId", "shippedQuantity")
	if (
		not items
		or not all(demand)
		or len(items) != len(demand)
		or not all(q > 0 and 0 <= shipped[k] <= q for k, q in demand.items())
		or sum(demand.values()) != Decimal(str(row["totalQuantity"]))
		or sum(shipped.values()) != Decimal(str(row["shippedQuantity"]))
		or sum(demand.values()) != sum(_totals(lines, "item_code", "qty").values())
	):
		return
	full = shipped == demand
	if not sum(shipped.values()) or row["deliveryStatus"] != ("COMPLETED" if full else "PARTIAL"):
		return
	codes = {i["orderItemId"]: i["itemCode"] for i in items}
	if any(i.custom_crm_order_item_id for i in lines):
		if demand != _totals(lines, "custom_crm_order_item_id", "qty") or any(
			codes.get(i.custom_crm_order_item_id) != i.item_code for i in lines
		):
			return
	sku_match = _totals(items, "itemCode", "totalQuantity") == _totals(lines, "item_code", "qty")
	same_sale = (
		order.customer_name
		and order.customer_name == row.get("customerName")
		and order.currency == row.get("currency")
		and order.grand_total == row.get("dealAmount")
	)
	if incremental and not order.custom_crm_order_id and not same_sale:
		return
	if not sku_match and (
		incremental
		or not (
			full
			and not order.custom_crm_order_id
			and len(items) == len(lines)
			and same_sale
			and order.grand_total > 0
		)
	):
		return
	batches, event_ids, keys = {}, set(), set()
	prior_batches = set(previous["batches"]) if previous else set()
	prior_qty = Decimal(0)
	dispatched = Counter()
	for event in events:
		uid, key = event.get("id"), event.get("idempotencyKey")
		batch = (event.get("batchNo") or "").strip() or ("event:" + str(uid) if uid else None)
		if (
			event["orderId"] != row["orderId"]
			or not batch
			or batch in batches
			or event.get("eventType") != "SHIPMENT"
			or not event.get("createTime")
			or (uid and uid in event_ids)
			or (key and key in keys)
		):
			return
		event_ids.add(uid)
		keys.add(key)
		details = event.get("items") or []
		if not details or any(
			i["orderItemId"] not in demand
			or Decimal(str(i["quantity"])) < 0
			or (i.get("itemCode") and i["itemCode"] != codes[i["orderItemId"]])
			or (i.get("eventId") and i["eventId"] != uid)
			or (i.get("orderId") and i["orderId"] != row["orderId"])
			for i in details
		):
			return
		parts = _totals(details, "orderItemId", "quantity")
		if not sum(parts.values()) or event["createTime"] <= 0:
			return
		if batch in prior_batches:
			prior_qty += sum(parts.values())
		dispatched.update(parts)
		batches[batch] = (event["createTime"], uid, sorted((k, str(q.normalize())) for k, q in parts.items()))
	if not batches or shipped != dispatched:
		return
	last = max(b[0] for b in batches.values())
	if last <= 0 or last > datetime.now(zone).timestamp() * 1000:
		return
	at = datetime.fromtimestamp(last / 1000, zone).strftime("%Y-%m-%d %H:%M:%S")
	if previous and (
		previous["state"] != "partial"
		or previous["crm_id"] != row["orderId"]
		or not prior_batches < batches.keys()
		or prior_qty != Decimal(previous["quantity"])
		or at < previous["at"]
		or (
			previous.get("batch_digest") and previous["batch_digest"] != _batch_digest(batches, prior_batches)
		)
	):
		return
	record = {
		"signature": dispatch_signature(order),
		"crm_id": row["orderId"],
		"state": "full" if full else "partial",
		"sku_match": sku_match,
		"at": at,
		"batches": sorted(batches),
		"quantity": str(sum(dispatched.values())),
	}
	if not full and incremental:
		record["batch_digest"] = _batch_digest(batches, batches)
	return record


def _response(response):
	response.raise_for_status()
	result = response.json()["data"]
	if result.get("data") is None:
		raise ValueError("CRM outbound lookup failed")
	return result["data"]


def _candidates():
	from .sales_shipment_status import commercial_orders

	orders = list(commercial_orders().values())
	frequency = Counter(doc.custom_crm_order_no for doc in orders)
	return {
		doc.custom_crm_order_no: doc
		for doc in orders
		if doc.custom_crm_order_no and frequency[doc.custom_crm_order_no] == 1
	}


def _headers(client, base, numbers):
	for start in range(0, len(numbers), 25):
		group = numbers[start : start + 25]
		result = _response(
			client.post(
				base + "/outbound/list",
				json={
					"orderNos": group,
					"pageSize": 100,
					"page": 1,
				},
				timeout=(5, 45),
				allow_redirects=False,
			)
		)
		rows = result["records"]
		keys = {r["orderNo"] for r in rows}
		if result["total"] != len(rows) or len(keys) != len(rows) or not keys.issubset(group):
			raise ValueError("Incomplete or ambiguous CRM response")
		yield from rows


def _collect(orders, history, report):
	from crm_integration.crm_integration.sales_order import get_crm_status_api_key, get_crm_status_api_url

	url = get_crm_status_api_url()
	if not url.startswith("https://") or not url.endswith("/external/receive/status"):
		raise ValueError("Unsupported CRM endpoint")
	base = url.removesuffix("/external/receive/status") + "/api/external/order"
	zone = ZoneInfo(get_system_timezone())
	found = {}
	incremental = history is not None
	with requests.Session() as client:
		client.headers["X-API-Key"] = get_crm_status_api_key()
		for row in _headers(client, base, sorted(orders)):
			doc = orders[row["orderNo"]]
			report["matched"] += 1
			previous = history.get(doc.name) if incremental else None
			try:
				qty = Decimal(str(row["shippedQuantity"]))
				prior = Decimal(previous["quantity"]) if previous else Decimal(0)
				if (
					qty < prior
					or not qty.is_finite()
					or not row["orderId"].isalnum()
					or (previous and previous["crm_id"] != row["orderId"])
				):
					report["review"].append(doc.name)
					continue
				if qty == prior:
					report["unchanged"] += 1
					continue
			except (InvalidOperation, KeyError, TypeError, AttributeError):
				report["review"].append(doc.name)
				continue
			try:
				events = _response(
					client.get(
						f"{base}/{row['orderId']}/outbound/events", timeout=(5, 15), allow_redirects=False
					)
				)
			except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
				if not incremental:
					raise
				report["failed"].append(doc.name)
				continue
			try:
				record = dispatch_record(doc, row, events, zone, incremental=incremental, previous=previous)
			except (InvalidOperation, KeyError, ValueError, TypeError, AttributeError, OverflowError):
				record = None
			if record:
				found[doc.name] = record
			else:
				report["review"].append(doc.name)
	return found


def collect():
	"""Manual historical audit, including orders with no active CRM identity."""
	if frappe.session.user != "Administrator":
		raise frappe.PermissionError
	report = dict(matched=0, unchanged=0, review=[])
	found = _collect(_candidates(), None, report)
	for name in report["review"]:
		print("Unresolved", name)
	return found


def _pending():
	# CRM's date range filters the order date. An old order can still ship a new batch today.
	enabled = set(frappe.get_all("Company", filters={"custom_enable_crm_integration": 1}, pluck="name"))
	docs = {
		d.name: d
		for d in _candidates().values()
		if d.company in enabled
		and d.custom_process_status not in ("Cancelled", "Rejected")
		and d.status != "Cancelled"
	}
	history = crm_history(docs)
	reviews = _history(docs, "CRM", CRM_REVIEW)
	pending = {
		name: d
		for name, d in docs.items()
		if history.get(name, {}).get("state") != "full"
		and reviews.get(name, {}).get("kind") not in ("test", "cancelled")
	}
	posted = shipment_states(pending, {"stock_qty", "item_code", "custom_factory_origin_row"})
	return {name: d for name, d in pending.items() if posted.get(name) in (None, "partial")}, history


def sync_incremental(dry_run=True):
	"""Standalone CLI transaction. Only the latest verified cumulative evidence is projected."""
	if frappe.session.user != "Administrator" or frappe.db.transaction_writes or type(dry_run) is not bool:
		raise frappe.PermissionError
	with frappe.cache.lock("sales-outbound:" + frappe.local.site, timeout=900, blocking_timeout=1) as lock:
		docs, history = _pending()
		report = dict(scanned=len(docs), matched=0, unchanged=0, review=[], failed=[], written=0)
		frappe.db.rollback()  # Do not hold the order read snapshot while waiting for CRM.
		found = _collect({d.custom_crm_order_no: d for d in docs.values()}, history, report)
		report["missing"] = len(docs) - report["matched"]
		report["partial"] = sum(v["state"] == "partial" for v in found.values())
		report["full"] = len(found) - report["partial"]
		if found and not dry_run:
			frappe.db.rollback()
			try:
				report["written"] = record_verified(found, expected=(docs, history))
				if not lock.owned():
					raise RuntimeError("Lost CRM outbound lock")
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				raise
		return report


def historical_evidence(orders, rows, reports, zone):
	"""Reconcile audited CRM history and MES lines when no current outbound header/receipt exists."""
	results = {CRM_DISPATCH: {}, CRM_REVIEW: {}, MES_PROGRESS: {}}
	seen = set()
	for row in rows:
		order = orders[row["orderNo"]]
		if (
			order.name in seen
			or not row.get("orderId")
			or (order.custom_crm_order_id and order.custom_crm_order_id != row["orderId"])
		):
			raise ValueError("Ambiguous CRM history")
		seen.add(order.name)
		if row["events"]:
			record = dispatch_record(order, row, row["events"], zone)
			if not record or row["master"] != "-":
				raise ValueError("Unverified historical shipment")
			if row["backfilled"]:
				record["backfilled"] = True
			results[CRM_DISPATCH][order.name] = record
			continue
		if row["master"] == "cancelled" and row["erp"] == order.name:
			kind = "cancelled"
		elif (
			row["master"] == "-"
			and row["status"] == "deal"
			and row["approvalStatus"] == "APPROVED"
			and order.customer_name == "测试"
			and not Decimal(row["shippedQuantity"])
			and not any(Decimal(item["shippedQuantity"]) for item in row["items"])
			and _totals(order.get("items"), "item_code", "qty")
			== _totals(row["items"], "itemCode", "totalQuantity")
		):
			kind = "test"
		else:
			raise ValueError("Unverified historical order")
		if order.grand_total != 0 or order.custom_process_status != "Pending Production":
			raise ValueError("Order no longer eligible for review")
		results[CRM_REVIEW][order.name] = {
			"signature": dispatch_signature(order),
			"crm_id": row["orderId"],
			"kind": kind,
		}
	for report in reports:
		order = orders[report["orderNo"]]
		lines = report["lines"]
		if (
			report["erp"] != order.name
			or not lines
			or order.name in results[MES_PROGRESS]
			or _totals(order.get("items"), "item_code", "stock_qty") != _totals(lines, "sku", "qty")
			or any(not 0 <= Decimal(i["finished"]) <= Decimal(i["qty"]) for i in lines)
		):
			raise ValueError("Unverified MES allocation")
		results[MES_PROGRESS][order.name] = {
			"signature": dispatch_signature(order),
			"mes_id": report["mes_id"],
			"at": report["at"],
			"finished": str(sum(Decimal(i["finished"]) for i in lines)),
		}
	return results


def record_verified(found, event=CRM_DISPATCH, *, expected=None):
	from crm_integration.crm_integration.integration_log import create_crm_log

	if frappe.session.user != "Administrator":
		raise frappe.PermissionError
	if event == MES_PROGRESS:
		from mes_integration.mes_integration.integration_log import create_mes_log

		source, write = "MES", create_mes_log
	elif event in (CRM_REVIEW, CRM_DISPATCH):
		source, write = "CRM", create_crm_log
	else:
		raise ValueError("Unknown reconciliation event")
	if expected is not None:
		before, prior = expected
		current, history = _pending()
	else:
		current = {d.name: d for d in _candidates().values()}
		history = _history(current, source, event)
	written = 0
	for name, record in found.items():
		if expected is not None and (
			name not in current
			or prior.get(name) != history.get(name)
			or any(
				before[name].get(k) != current[name].get(k)
				for k in ("customer_name", "currency", "grand_total")
			)
		):
			continue
		if dispatch_signature(current[name]) != record["signature"]:
			if expected is not None:
				continue
			raise ValueError("Order changed during comparison")
		existing = history.get(name)
		if existing and "batch_digest" not in record and "batch_digest" in existing:
			existing = {k: v for k, v in existing.items() if k != "batch_digest"}
		if existing == record:
			continue
		if (
			existing
			and event == CRM_DISPATCH
			and (
				existing["state"] != "partial"
				or record["crm_id"] != existing["crm_id"]
				or not set(existing["batches"]) < set(record["batches"])
				or Decimal(record["quantity"]) <= Decimal(existing["quantity"])
				or record["at"] < existing["at"]
			)
		):
			raise ValueError("Refusing to replace previous CRM batches")
		if not write(
			"Outbound",
			event,
			reference_doctype="Sales Order",
			reference_name=name,
			source=source,
			response_payload=record,
			http_status_code=200,
		):
			raise RuntimeError("Could not store verified evidence")
		written += 1
	return written
