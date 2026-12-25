"""Purchase shortages by source line, with one allocation per physical balance."""

import hashlib
import json
from collections import defaultdict

import frappe
from frappe.utils import flt

from . import material_request_workspace as warehouse
from . import procurement_demand_approval as demand
from . import procurement_source_kind as kinds
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_sources as sources
from . import procurement_sourcing_terms as terms

MR = warehouse.MR


def _changed():
	if (frappe.local.lang or "").startswith("es"):
		terms.fail("El faltante cambió. Actualiza la lista y vuelve a seleccionar los artículos.")
	terms.fail("缺料数量或来源已变化，请刷新缺料清单后重新选择。")


def worklist():
	_, rows = _project(with_locations=True)
	unavailable = set()
	reviews = demand.pending_reviews(unavailable=unavailable)
	return {
		"rows": rows,
		"can_submit": rec.can_write(),
		"review_count": len(reviews) if reviews is not None else None,
		"review_unavailable": bool(unavailable),
	}


def _requests(companies):
	rec.require_buyer()
	scope = read._Scope(companies)
	fields = scope.fields(MR)
	line_fields = scope.fields(warehouse.ITEM, MR)
	if not (
		frappe.has_permission(MR, "read")
		and {"company", "items", "material_request_type", "schedule_date"} <= fields
		and {"qty", "item_code", "uom", "ordered_qty", "stock_qty"} <= line_fields
	):
		terms.denied()
	if not scope.companies:
		return scope, {}
	names = frappe.get_list(
		MR,
		filters={
			"docstatus": 1,
			"company": ["in", sorted(scope.companies)],
			"material_request_type": ["in", sorted(warehouse.ISSUE_TYPES | {"Purchase"})],
			"status": ["not in", sources.CLOSED],
		},
		pluck="name",
		limit_page_length=0,
	)
	return scope, read._documents(MR, set(names))


def _open_orders(names):
	"""Issue requests link to PO rows through their awarded supplier quotation rows."""
	if not names:
		return {}
	items = frappe.db.sql(
		"""SELECT o.parent, i.supplier_quotation_item, i.qty, i.received_qty
		FROM `tabDLP Sourcing Order` o
		JOIN `tabPurchase Order` p ON p.name=o.purchase_order
		JOIN `tabPurchase Order Item` i ON i.parent=p.name
		WHERE o.parent IN %(names)s AND p.docstatus < 2 AND p.status NOT IN ('Closed', 'Completed')""",
		{"names": names},
		as_dict=True,
	)
	return {(r.parent, r.supplier_quotation_item): max(0, flt(r.qty) - flt(r.received_qty)) for r in items}


def _reserve(requests, rows, locked, required):
	"""Reserve live orders first. A returned or superseded selection cannot hold up its replacement."""
	records = frappe.db.get_values(
		rec.REQUEST,
		{"source_type": MR, "source_name": ["in", list(requests)]},
		["name", "source_name", "source_version", "status", "payload"],
		as_dict=True,
		order_by="creation desc, name",
		for_update=locked,
	)
	open_orders = _open_orders(
		[
			r.name
			for r in records
			if r.status == "Ordered" and requests[r.source_name].material_request_type != "Purchase"
		]
	)
	remaining = {row.key: row.qty for row in rows if row.qty}
	active = set()
	selections = []
	for record in records:
		state = json.loads(record.payload)
		if record.status == "Ordered":
			# Purchase MRs already deduct their own linked PO quantities.
			if requests[record.source_name].material_request_type != "Purchase":
				for line in state["submission"]["snapshot"]["rows"]:
					key = line["key"]
					if key in remaining:
						remaining[key] -= open_orders.get((record.name, line["supplier_quotation_item"]), 0)
		elif (
			not state.get("shortage_selection")
			or (state.get(demand.KEY) or {}).get("state") != demand.RETURNED
		):
			selections.append((record, state))
	for record, state in selections:
		# One approval covers all its selected lines. It cannot be quoted partially after replenishment.
		if state.get("shortage_selection"):
			selected = {l["key"]: l["qty"] for l in state["lines"]}
			if any(flt(remaining.get(key, 0), 9) < qty for key, qty in selected.items()):
				continue
			if sources.shortage_lines(requests[record.source_name], selected)[1] != record.source_version:
				continue
		active.add(record.name)
		for line in state["lines"]:
			if line["key"] in remaining:
				remaining[line["key"]] -= line["qty"]
	if required and required not in active:
		_changed()
	for row in rows:
		if row.key in remaining:
			row.reserved = flt(row.qty - remaining[row.key], 9)
			row.qty = flt(remaining[row.key], 9)


def _project(*, companies=None, with_locations=False, required=None, locked=False):
	scope, requests = _requests(companies)
	if not requests:
		if required:
			_changed()
		return {}, []
	purchases = [m for m in requests.values() if m.material_request_type == "Purchase"]
	open_qty = sources.purchase_open_quantities(purchases)
	issues = [name for name, m in requests.items() if m.material_request_type != "Purchase"]
	views = {}
	for i in range(0, len(issues), 100):
		views.update(warehouse.get_workspace(issues[i : i + 100]))
	picks = {l.name: l for view in views.values() for l in view["lines"]}
	items = [item for m in requests.values() for item in m.items]
	prices = read._Prices(scope, [{"offers": [], "lines": items}])
	headers = scope.fields(MR)
	fields = scope.fields(warehouse.ITEM, MR)
	remaining, rows, locations = {}, [], defaultdict(list)

	def priority(item):
		mr = requests[item.parent]
		return (
			str(item.schedule_date or mr.schedule_date or "9999-12-31"),
			str(mr.creation),
			mr.name,
			item.idx,
		)

	# Filters are applied to these results, never to the pool sharing a balance.
	for item in sorted(items, key=priority):
		mr = requests[item.parent]
		if not prices.item_allowed(item) or kinds.line_is_service(item, prices.service_items):
			continue
		purchase = mr.material_request_type == "Purchase"
		available = issue = None
		if purchase:
			pending = gross = open_qty.get(item.name, 0)
			pick = frappe._dict(location=None)
		else:
			pick = picks.get(item.name)
			if not pick or not pick.get("pending"):
				continue
			pending = flt(pick.pending, 9)
			if pick.pick_state in ("short", "sufficient"):
				gross = sources.allocate_stock(remaining, mr.company, pick)
				available = flt(pending - gross, 9)
			else:
				gross, issue = None, pick.pick_state
		if gross is not None and gross <= 0:
			continue
		source = views.get(mr.name, {}).get("source") or {}
		row = frappe._dict(
			material_request=mr.name,
			key=item.name,
			company=mr.company,
			odt=mr.get("custom_odt") if "custom_odt" in headers else None,
			product=source.get("product"),
			product_code=source.get("product_code"),
			item_code=item.item_code,
			item_name=(item.item_name if "item_name" in fields else None)
			or prices.item_labels.get(item.item_code),
			uom=item.uom,
			due_date=item.schedule_date
			if "schedule_date" in fields and item.schedule_date
			else mr.schedule_date,
			pending=pending,
			available=available,
			reserved=0,
			qty=gross,
			issue=issue,
			purchase=purchase,
			location=pick.location,
			warehouse=pick.get("display_warehouse"),
			bin=pick.get("display_bin"),
		)
		rows.append(row)
	_reserve(requests, rows, locked, required)
	rows = [r for r in rows if r.qty is None or r.qty > 0]
	for row in rows:
		mr = requests[row.material_request]
		if row.qty:
			row.version = hashlib.sha256(rec.encode([row, mr.modified]).encode()).hexdigest()
		if with_locations:
			locations[mr.company].append(row)
	for group in locations.values():
		# The warehouse reader scopes alternative locations to a single company.
		lookups = [
			frappe._dict(row, parent=row.material_request, pick_state="short" if row.qty else "unlocated")
			for row in group
		]
		warehouse._other_stock_locations(lookups, requests)
		for row, lookup in zip(group, lookups, strict=True):
			row.other_bins = lookup.get("other_bins", [])
	return requests, rows


def _stock_fingerprint(mr, lines):
	"""Reviewers may lack warehouse access. Compare the evidence without returning stock or changing user."""
	keys = {line["key"] for line in lines}
	if mr.material_request_type == "Purchase":
		quantities = sources.purchase_open_quantities([mr])
		facts = {key: quantities.get(key) for key in keys}
	else:
		issued = {item.name: item.ordered_qty for item in mr.items}
		if "mes_integration" in frappe.get_installed_apps():
			from mes_integration.mes_integration.material_request import (
				get_realtime_issued_stock_qty_by_mr_item,
			)

			issued = get_realtime_issued_stock_qty_by_mr_item(keys)
		balances = {
			(r.warehouse, r.item_code): r.actual_qty
			for r in frappe.get_all(
				"Bin",
				filters={
					"item_code": ["in", list({l["item_code"] for l in lines})],
					"warehouse": ["in", list({l["warehouse"] for l in lines})],
				},
				fields=["warehouse", "item_code", "actual_qty"],
			)
		}
		facts = {
			i.name: [
				i.qty,
				i.conversion_factor,
				issued.get(i.name, 0),
				balances.get((warehouse._issue_location(mr, i), i.item_code)),
			]
			for i in mr.items
			if i.name in keys
		}
	return hashlib.sha256(rec.encode(facts).encode()).hexdigest()


def check_approval(doc, state):
	mr = frappe.get_doc(MR, doc.source_name, for_update=True)
	if mr.company != doc.company or mr.docstatus != 1 or mr.status in sources.CLOSED:
		_changed()
	lines, version = sources.shortage_lines(mr, {l["key"]: l["qty"] for l in state["lines"]})
	if version != doc.source_version or state["shortage_selection"] != _stock_fingerprint(mr, lines):
		if (frappe.local.lang or "").startswith("es"):
			terms.fail(
				"Cambió la demanda o el inventario. Devuelve la solicitud para recalcular el faltante."
			)
		terms.fail("需求或库存已变化，请退回，由采购按最新缺料数量重新提交。")


def submit(lines, contract=None):
	rec.require_buyer()
	if not rec.can_write():
		terms.denied()
	selected = defaultdict(dict)
	for row in lines:
		name, key, version = (
			terms.plain(row.get(field), required=True) for field in ("material_request", "key", "version")
		)
		if key in selected[name] or set(row) != {"material_request", "key", "version"}:
			terms.fail("Select each material request line only once.")
		selected[name][key] = version
	companies = set()
	for name in sorted(selected):
		mr = frappe.get_doc(MR, name, for_update=True)
		mr.check_permission("read")
		companies.add(mr.company)
	requests, rows = _project(companies=companies, locked=True)
	current = {(r.material_request, r.key): r for r in rows if r.qty}
	created = []
	for name, keys in selected.items():
		quantities = {}
		for key, version in keys.items():
			row = current.get((name, key))
			if not row or row.version != version:
				_changed()
			quantities[key] = row.qty
		mr = requests[name]
		doc, state = rec.new_request(MR)
		doc.source_name = name
		chosen, basis = sources.shortage_lines(mr, quantities)
		if {line["key"]: line["qty"] for line in chosen} != quantities:
			_changed()
		state["shortage_selection"] = _stock_fingerprint(mr, chosen)
		created.append(sources.save_shortage(mr, doc, state, chosen, basis))
		if frappe.conf.get("procurement_settlement_start"):
			from .procurement_contracts import DEMAND, declare

			if len(created) == 1:
				evidence = declare(DEMAND, doc.name, contract)
			else:
				from .procurement_settlement import CONTRACT, record, store

				another = record(CONTRACT, DEMAND, doc.name, lock=True)
				if not another.is_new():
					terms.fail("Review the existing contract.")
				another.update(
					dict(
						source_kind=DEMAND, source_name=doc.name, choice=evidence.choice, proof=evidence.proof
					)
				)
				store(another, "shared", original=evidence.record_key)
	return {"requests": created, "count": len(lines)}


def check_selection(doc, mr):
	"""Allow a later top-up, but never quote more than the remaining need."""
	_project(companies={mr.company}, required=doc.name)
