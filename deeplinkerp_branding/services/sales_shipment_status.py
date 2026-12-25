"""Read-only dispatch evidence for visible commercial orders and their historical factory orders."""

import json
from collections import defaultdict
from decimal import Decimal

import frappe

from .purchase_payment_service import _require_fields


def shipment_states(docs, item_fields, posted_at=None, batches=None, quantities=None):
	if not docs or not {"stock_qty", "item_code"} <= item_fields:
		return {}

	orders = {name: name for name in docs}
	lines = {(doc.name, row.name): row.name for doc in docs.values() for row in doc.get("items")}
	targets = {
		doc.name: {
			row.name: Decimal(str(row.stock_qty))
			for row in doc.get("items")
			if row.stock_qty and row.stock_qty > 0
		}
		for doc in docs.values()
	}
	legacy = [doc.name for doc in docs.values() if doc.get("custom_delegated_fulfilment")]
	if legacy and "custom_factory_origin_row" in item_fields:
		children = frappe.get_list(
			"Sales Order",
			filters={"custom_factory_parent": ["in", legacy], "docstatus": 1},
			fields=["name", "custom_factory_parent"],
			limit_page_length=0,
		)
		for child in children:
			orders[child.name] = child.custom_factory_parent
		if children:
			for row in frappe.get_all(
				"Sales Order Item",
				filters={
					"parent": ["in", [c.name for c in children]],
					"parenttype": "Sales Order",
					"parentfield": "items",
				},
				fields=["name", "parent", "custom_factory_origin_row"],
				limit_page_length=0,
			):
				if row.custom_factory_origin_row in targets[orders[row.parent]]:
					lines[row.parent, row.name] = row.custom_factory_origin_row

	net = defaultdict(lambda: defaultdict(Decimal))
	returned = set()
	for dt, link, origin in (
		("Delivery Note", "against_sales_order", "dn_detail"),
		("Sales Invoice", "sales_order", "sales_invoice_item"),
	):
		_add_posted(net, returned, orders, lines, dt, link, origin, posted_at, batches)
	if quantities is not None and "qty" in item_fields:
		for name, qty in net.items():
			# Convert each posted stock unit back to its own order unit. Ignore ambiguous mappings.
			if not qty.keys() <= targets[name].keys() or any(
				q < 0 or q > targets[name][k] for k, q in qty.items()
			):
				continue
			quantities[name] = sum(
				qty[i.name] * Decimal(str(i.qty)) / targets[name][i.name]
				for i in docs[name].get("items")
				if i.name in qty
			)
	return {
		name: (
			"returned"
			if not any(q > 0 for q in qty.values())
			else "full"
			if targets[name] and all(qty.get(k, 0) >= v for k, v in targets[name].items())
			else "partial_returned"
			if name in returned
			else "partial"
		)
		for name, qty in net.items()
	}


def _add_posted(net, returned, orders, lines, dt, link, origin, posted_at, batches):
	if not frappe.has_permission(dt, "read"):
		return
	child = dt + " Item"
	invoice = dt == "Sales Invoice"
	fields = {"so_detail", link, "stock_qty", origin, "item_code"} | (
		{"dn_detail", "delivery_note"} if invoice else set()
	)
	doc_filters = {"docstatus": 1, **({"update_stock": 1} if invoice else {})}
	try:
		_require_fields(
			dt, {"items", "is_return", "return_against"} | ({"update_stock"} if invoice else set())
		)
		_require_fields(child, fields, dt)
	except frappe.PermissionError:
		return
	by_detail = {row: order for order, row in lines}
	dates = []
	if posted_at is not None:
		try:
			_require_fields(dt, {"posting_date", "posting_time"})
			dates = ["posting_date", "posting_time"]
			if (
				not invoice
				and batches is not None
				and frappe.get_meta(dt).has_field("custom_crm_shipment_no")
			):
				_require_fields(dt, {"custom_crm_shipment_no"})
				dates.append("custom_crm_shipment_no")
		except frappe.PermissionError:
			pass
	headers = frappe.get_list(
		dt,
		filters=doc_filters,
		or_filters=[[child, link, "in", list(orders)], [child, "so_detail", "in", list(by_detail) or [""]]],
		fields=["name", "is_return", "return_against", *dates],
		distinct=True,
		limit_page_length=0,
	)
	if not headers:
		return
	notes = {h.name: h for h in headers}
	outgoing = [h.name for h in headers if not h.is_return]
	if outgoing:
		for h in frappe.get_list(
			dt,
			filters={**doc_filters, "is_return": 1, "return_against": ["in", outgoing]},
			fields=["name", "is_return", "return_against"],
			limit_page_length=0,
		):
			notes[h.name] = h
	rows = frappe.get_all(
		child,
		filters={"parent": ["in", list(notes)], "parenttype": dt, "parentfield": "items"},
		fields=["name", "parent", *sorted(fields)],
		limit_page_length=0,
	)
	source = {}
	for row in rows:
		order = row.get(link) or by_detail.get(row.so_detail)
		if notes[row.parent].is_return or not row.stock_qty or row.stock_qty <= 0 or order not in orders:
			continue
		if invoice and (row.dn_detail or row.delivery_note):
			continue  # The delivery, not its invoice, owns the stock movement.
		name = orders[order]
		line = lines.get((order, row.so_detail))
		net[name][line] += Decimal(str(row.stock_qty))
		note = notes[row.parent]
		if batches is not None:
			batches[name].add(note.get("custom_crm_shipment_no") or "")
		if dates and line and note.posting_date:
			stamp = str(note.posting_date)
			if note.posting_time is not None:
				stamp += " " + str(note.posting_time).split(".")[0].zfill(8)
			posted_at[name] = max(stamp, posted_at.get(name, ""))
		source[row.name] = (row.parent, row.item_code, name, line)
	for row in rows:
		if not notes[row.parent].is_return or not row.stock_qty or row.stock_qty >= 0:
			continue
		order = row.get(link) or by_detail.get(row.so_detail)
		original = source.get(row.get(origin))
		if original and original[:2] == (notes[row.parent].return_against, row.item_code):
			name, line = original[2:]
		elif order in orders:
			name = orders[order]
			line = lines.get((order, row.so_detail))
		else:
			continue
		if name in net and line in net[name]:
			net[name][line] += Decimal(str(row.stock_qty))
			returned.add(name)


CRM_DISPATCH = "Sales Outbound Evidence"
CRM_REVIEW = "Sales Order History Review"
MES_PROGRESS = "Sales Order Report Evidence"
ORDER_FIELDS = {
	"custom_crm_order_no",
	"custom_crm_order_id",
	"custom_delegated_fulfilment",
	"custom_factory_parent",
	"currency",
	"company",
	"customer",
	"customer_name",
	"grand_total",
	"party_account_currency",
	"advance_paid",
	"per_billed",
	"rounded_total",
	"base_grand_total",
	"base_rounded_total",
	"total",
	"status",
	"docstatus",
	"custom_process_status",
}


def commercial_orders(names=None):
	"""Lightweight original orders under the caller's list permissions, not factory copies."""
	from frappe.model import get_permitted_fields

	fields = set(get_permitted_fields("Sales Order", permission_type="read"))
	try:
		_require_fields("Sales Order", {"custom_factory_parent", "items"})
	except frappe.PermissionError:
		return {}
	filters = {"custom_factory_parent": ["is", "not set"], "docstatus": 1}
	if names is not None:
		filters["name"] = ["in", names]
	docs = {
		d.name: d
		for d in frappe.get_list(
			"Sales Order",
			filters=filters,
			fields=["name", *sorted(ORDER_FIELDS & fields)],
			limit_page_length=0,
		)
	}
	if not docs:
		return {}
	child = set(get_permitted_fields("Sales Order Item", parenttype="Sales Order", permission_type="read"))
	if not {"qty", "item_code", "stock_qty"} <= child:
		return {}
	for doc in docs.values():
		doc["items"] = []
	for item in frappe.get_all(
		"Sales Order Item",
		filters={
			"parent": ["in", list(docs)],
			"parenttype": "Sales Order",
			"parentfield": "items",
		},
		fields=[
			"parent",
			"name",
			*sorted(child & {"item_code", "stock_qty", "stock_uom", "qty", "custom_crm_order_item_id"}),
		],
		limit_page_length=0,
	):
		docs[item.parent]["items"].append(item)
	return docs


def dispatch_signature(order):
	import hashlib

	lines = sorted(
		(i.name, i.item_code, str(i.qty), i.get("custom_crm_order_item_id")) for i in order.get("items")
	)
	identity = [
		order.name,
		order.get("custom_crm_order_no"),
		order.get("custom_crm_order_id"),
		order.get("customer"),
		order.get("company"),
		lines,
	]
	return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def crm_history(docs):
	return _history(docs, "CRM", CRM_DISPATCH)


def _history(docs, source, event):
	# Only project verified facts onto orders already visible to the caller.
	if not docs or source.lower() + "_integration" not in frappe.get_installed_apps():
		return {}
	history = {}
	for log in frappe.get_all(
		source + " Integration Log",
		filters={
			"event": event,
			"status": "Success",
			"direction": "Outbound",
			"source": source,
			"reference_doctype": "Sales Order",
			"reference_name": ["in", list(docs)],
		},
		fields=["reference_name", "response_payload"],
		order_by="creation asc, name asc",
		limit_page_length=0,
	):
		record = json.loads(log.response_payload)
		if record.get("signature") == dispatch_signature(docs[log.reference_name]):
			history[log.reference_name] = record
	return history


def _settled(docs):
	"""Only allocated customer receipts or fully paid invoices. Never use production release or intercompany advances."""
	paid = set()
	for dt, table, link, fields in (
		(
			"Payment Entry",
			"references",
			"reference_name",
			{"party", "payment_type", "paid_from_account_currency"},
		),
		(
			"Sales Invoice",
			"items",
			"sales_order",
			{"status", "outstanding_amount", "customer", "is_return", "currency"},
		),
	):
		invoice = dt == "Sales Invoice"
		names = (
			[d.name for d in docs.values() if (d.get("per_billed") or 0) >= 100]
			if invoice
			else [
				d.name for d in docs.values() if (d.get("advance_paid") or 0) > 0 and not d.get("per_billed")
			]
		)
		if not names or not frappe.has_permission(dt, "read"):
			continue
		child = "Sales Invoice Item" if invoice else "Payment Entry Reference"
		columns = {"amount"} if invoice else {"reference_doctype", "allocated_amount"}
		try:
			_require_fields(dt, fields | {"company", table})
			_require_fields(child, columns | {link}, dt)
		except frappe.PermissionError:
			continue
		parents = {
			r.name: r
			for r in frappe.get_list(
				dt,
				filters=[[dt, "docstatus", "=", 1], [child, link, "in", names]],
				fields=["name", "company", *sorted(fields)],
				distinct=True,
				limit_page_length=0,
			)
		}
		if not parents:
			continue
		totals, blocked = defaultdict(Decimal), set()
		for line in frappe.get_all(
			child,
			filters={
				"parent": ["in", list(parents)],
				"parenttype": dt,
				"parentfield": table,
				link: ["in", names],
			},
			fields=["parent", link, *sorted(columns)],
			limit_page_length=0,
		):
			entry, name = parents[line.parent], line.get(link)
			order = docs[name]
			if entry.company != order.get("company") or (
				entry.customer if invoice else entry.party
			) != order.get("customer"):
				continue
			if invoice:
				if (
					entry.is_return
					or entry.status != "Paid"
					or entry.outstanding_amount
					or entry.currency != order.get("currency")
				):
					blocked.add(name)
				totals[name] += Decimal(str(line.amount))
			elif line.reference_doctype == "Sales Order":
				if entry.payment_type != "Receive" or entry.paid_from_account_currency != order.get(
					"party_account_currency"
				):
					blocked.add(name)
				totals[name] += Decimal(str(line.allocated_amount))
		for name, amount in totals.items():
			if name in blocked:
				continue
			order = docs[name]
			if invoice:
				due = order.get("total")
			else:
				due = order.get("rounded_total") or order.get("grand_total")
				if order.get("currency") != order.get("party_account_currency"):
					if frappe.get_cached_value("Company", order.company, "default_currency") != order.get(
						"party_account_currency"
					):
						continue
					due = order.get("base_rounded_total") or order.get("base_grand_total")
				amount = min(amount, Decimal(str(order.advance_paid)))
			if due and due > 0 and amount >= Decimal(str(due)):
				paid.add(name)
	return paid


def _order_progress(docs):
	from .sales_production import production_progress

	rows = production_progress(docs, _history(docs, "MES", MES_PROGRESS))
	for name, review in _history(docs, "CRM", CRM_REVIEW).items():
		doc = docs[name]
		if doc.get("custom_process_status") != "Pending Production":
			continue
		kind = review["kind"]
		if kind == "historical":
			if review.get("basis") != "business_confirmation":
				continue
		elif kind not in ("test", "cancelled") or doc.get("grand_total") != 0:
			continue
		if kind == "test" and doc.get("customer_name") != "测试":
			continue
		rows.setdefault(name, {})["dlp_review"] = kind
	return rows


def dispatch_rows(docs, item_fields):
	posted_at, batches, quantities = {}, defaultdict(set), {}
	states = shipment_states(docs, item_fields, posted_at, batches, quantities)
	history = crm_history(docs)
	cleared = _settled(docs)
	out = _order_progress(docs) if {"stock_qty", "item_code"} <= item_fields else {}
	for name, doc in docs.items():
		if doc.get("docstatus") != 1 or doc.get("custom_process_status") in ("Rejected", "Cancelled"):
			out.pop(name, None)
			continue
		state = states.get(name)
		stamp = posted_at.get(name)
		source = "ERP"
		record = history.get(name)
		if record and (
			not state
			or (
				state == "partial"
				and batches[name]
				and record["state"] in ("partial", "full")
				and batches[name] < set(record["batches"])
				and (name not in quantities or Decimal(record["quantity"]) > quantities[name])
			)
		):
			# Never add the two totals: the local document may be one of the CRM batches.
			state = record["state"]
			stamp = max(stamp or "", record["at"])
			source = "CRM"
		if not state:
			continue
		row = out.setdefault(name, {})
		# Business closure can coexist with partial evidence, never override returns or full dispatch.
		if state != "partial" or row.get("dlp_review") != "historical":
			row.pop("dlp_review", None)
		row.update(dlp_posted_shipment=state, dlp_dispatch_source=source, dlp_dispatched_at=stamp)
		quantity = record.get("quantity") if source == "CRM" else quantities.get(name)
		if quantity:
			row["dlp_shipped_qty"] = float(quantity)
			row["dlp_order_qty"] = sum(i.qty for i in doc.get("items"))
			if source == "CRM" and record.get("backfilled"):
				row["dlp_backfilled"] = True
		if state == "full":
			paid = None if doc.get("grand_total") is None else (doc.grand_total == 0 or name in cleared)
			row["dlp_settlement"] = "complete" if paid else "pending" if paid is False else "unknown"
	return out
