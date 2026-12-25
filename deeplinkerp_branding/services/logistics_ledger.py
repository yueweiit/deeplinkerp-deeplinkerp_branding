"""Company-filtered shipment register, reverse order lookup and pending work."""

import json
from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import getdate, today

from .logistics import can_review, missing_cost_lines
from .logistics_dhl import show_tracking
from .logistics_history import GOODS_FIELDS, TEMPLATE_FIELDS
from .logistics_import import REVIEW_ROLES, source_files, source_rows
from .logistics_packing import ACTUAL_DATES, EXTRA_FIELDS, HEADERS, STATES, WORK_DATES, available
from .logistics_receiving import progress
from .procurement_group_routes import scope_allows
from .procurement_service_costs import can_access

FIELDS = [
	"owner",
	"transport_data",
	"approvers",
	"destination",
	"boxes",
	"gross_kg",
	"name",
	"mode",
	"company",
	"stage",
	"approval",
	"responsible",
	"plan",
	"approval_no",
	"carrier",
	"forwarder",
	"bill",
	"tracking",
	"creation",
	"depart_on",
	"handoff_on",
	"containers",
	"invoice",
	"departed_on",
	"eta",
	"exception",
	"archive",
	"cost_batch",
	"oa_batch",
	"oa_root",
	"remarks",
	"source_label",
	"modified",
	"source_key",
]
TIMELINE_FIELDS = [
	"origin",
	"delivered_on",
	"port_from",
	"port_to",
	"booked_on",
	"loaded_on",
	"eta_port",
	"arrived_on",
	"cleared_on",
	"picked_on",
	"customs_agent",
	"free_days",
	"chargeable_kg",
	"ddp_terms",
]
FIELDS += TIMELINE_FIELDS


def shipment_sources(doc, batch, oa_batch):
	"""Read the visible shipment's goods and purchase references without starting a handoff."""
	from overseas_costing.services.material_input_service import resolve_effective_quantity

	from . import logistics_procurement as procurement
	from .procurement_group_routes import buyer

	source, purchases, goods = None, [], []
	if oa_batch and doc.oa_root and not doc.archive and doc.stage != "已作废":
		source = procurement._source(doc, required=False)
		if source and not source.get("invalid") and buyer():
			purchases, _, _ = procurement._purchase_rows(doc, source, summary=True)
	kits = {code: pair for ref in purchases for code, pair in ref.pop("kit_units", {}).items()}
	nodes = procurement.milestones(source) if source else {}
	if doc.cargo:
		return purchases, goods, nodes

	version = frappe.db.get_value("Overseas Cost Batch", batch, "current_version")
	items = (
		frappe.get_all(
			"Overseas Cost Item",
			filters={"batch": batch, "version": version, "is_excluded": 0},
			fields=[
				"material_code",
				"product_name",
				"spec_model",
				"quantity",
				"unit",
				"purchase_uom",
				"actual_shipped_qty",
				"actual_shipped_qty_mode",
				"shipped_uom",
				"extra_json",
			],
			order_by="row_no asc",
			limit=0,
		)
		if version
		else []
	)
	by_code = defaultdict(list)
	for item in items:
		by_code[(item.material_code or "").strip()].append(item)
	# An approval may request many more products than this shipment actually carries.
	manifest = source.get("goods") if source and source.get("approved") and not source.get("invalid") else []
	for line in manifest or items:
		code = (line.get("material_code") or "").strip()
		matches = by_code[code]
		item = matches[0] if manifest and len(matches) == 1 and code else line
		effective = resolve_effective_quantity(line)
		unit, quantity = effective["uom"], effective["quantity"]
		if manifest and item is not line and item.get("unit") and procurement._unit(unit, {item.unit: 1}):
			unit = item.unit
		kit = kits.get(code)
		paired = bool(kit and unit == "套" and quantity and float(quantity) == kit[1])
		goods.append(
			dict(
				item=code,
				description=item.get("product_name"),
				spec=item.get("spec_model"),
				qty=quantity,
				unit=kit[0].split("：")[0] if paired else unit,
				kit=kit[1] if paired else None,
				company=doc.company,
				origin="oa" if manifest else "cost",
			)
		)
	return purchases, goods, nodes


def _match(doc, text):
	return not text or any(
		text in str(value or "").casefold()
		for value in (
			doc.name,
			doc.plan,
			doc.responsible,
			doc.approval_no,
			doc.destination,
			doc.carrier,
			doc.forwarder,
			doc.bill,
			doc.tracking,
			doc.containers,
			doc.invoice,
			doc.remarks,
			doc.source_label,
			*(
				v
				for r in doc.cargo
				for v in (r.item_code, r.purchase_order, r.description, r.project, r.department)
			),
		)
	)


PANELS = {"cost": "overseas-cost-workbench", "compare": "air-sea-cost-comparison"}


def panel_page(name: str):
	from frappe.desk.desk_page import get

	if name not in PANELS.values() or not can_access():
		raise frappe.PermissionError
	return get(name)


@frappe.whitelist(methods=["GET"])
def panel_assets(name: str):
	"""Recheck access on every load, including requests for an unchanged panel."""
	from werkzeug.wrappers import Response

	page = panel_page(name)
	assets = {"script": page.script, "style": page.style}
	response = Response(frappe.as_json({"message": assets}, ensure_ascii=False), mimetype="application/json")
	if page.get("_dynamic_page"):
		return response
	response.headers["Cache-Control"] = "private, no-cache, must-revalidate"
	response.add_etag(weak=True)
	return response.make_conditional(frappe.local.request)


@frappe.whitelist(methods=["GET"])
def register(
	query: str = "",
	company: str = "",
	mode: str = "",
	stage: str = "",
	view: str = "",
	purchase_order: str = "",
	start: int = 0,
	date_from: str = "",
	date_to: str = "",
	export: int = 0,
	source: str = "",
	year: str = "",
	inbox: str = "",
	sort: str = "",
	row_key: str = "",
):
	combined = view == "combined"
	if combined:
		frappe.has_permission("DLP Shipment", "read", throw=True)
		if inbox == "all_requests":
			if frappe.session.user != "Administrator":
				raise frappe.PermissionError
		elif inbox not in ("requested", "to_approve", "dispatch"):
			inbox = "all"
	if int(export):
		frappe.has_permission("DLP Shipment", "export", throw=True)
	files = source_files()
	if view == "excel":
		frappe.only_for(REVIEW_ROLES)
		rows, years = source_rows(files, source, year, mode, query, date_from, date_to, stage)
		return _page(rows, start, export, files, {}, can_access(), years)
	filters = {} if combined else {"archive": int(view == "history")}
	overview = combined and inbox in ("all_requests", "dispatch")
	if overview:
		filters["transport_data"] = ["is", "set"]
	if combined and inbox == "dispatch":
		filters.update(approval="已通过", archive=0)
	for key, value in (("company", company), ("mode", mode), ("stage", stage)):
		if value and not combined:
			filters[key] = value
	if not combined and (date_from or date_to):
		filters["departed_on"] = ["between", [date_from or "1900-01-01", date_to or "2999-12-31"]]
	if purchase_order:
		frappe.get_doc("Purchase Order", purchase_order).check_permission("read")
	if purchase_order and not combined:
		filters["name"] = [
			"in",
			frappe.get_all("DLP Shipment Line", filters={"purchase_order": purchase_order}, pluck="parent"),
		]
	docs = frappe.get_list("DLP Shipment", filters=filters, fields=FIELDS, order_by="modified desc", limit=0)
	allowed = {c for c in {d.company for d in docs} if scope_allows(c)}
	docs = [d for d in docs if d.company in allowed]
	applicants = {}
	if overview and docs:
		applicants = {
			u.name: u.full_name
			for u in frappe.get_list(
				"User",
				filters={"name": ["in", list({d.owner for d in docs})]},
				fields=["name", "full_name"],
				limit=0,
			)
		}
	index = {d.name: d for d in docs}
	for doc in docs:
		doc.cargo, doc.receipts = [], []
	for dt, table, fields in (
		(
			"DLP Shipment Line",
			"cargo",
			[
				"name",
				"kind",
				"idx",
				"item_code",
				"delivery_company",
				"source_company",
				"qty",
				"weight",
				"volume",
				"uom",
				"purchase_order",
				"po_line",
				"purpose",
				"description",
				"project",
				"department",
				"receiver",
			],
		),
		(
			"DLP Shipment Receipt",
			"receipts",
			["line_id", "qty", "ref_type", "reference", "ref_row", "reversed_by"],
		),
	):
		if index:
			for row in frappe.get_all(
				dt,
				filters={"parent": ["in", list(index)]},
				fields=["parent", *fields],
				order_by="parent, idx",
				limit=0,
			):
				index[row.parent][table].append(row)
	if combined:
		from .logistics_request import add_purchase_context, can_dispatch

		write = frappe.has_permission("DLP Shipment", "write")

		# Older single-company OA handoffs stored the purchasing company on the shipment.
		for doc in docs:
			if doc.oa_root and not doc.transport_data:
				for line in doc.cargo:
					line.source_company = line.source_company or doc.company
		add_purchase_context((line for doc in docs for line in doc.cargo), demands=True)
	term = "" if combined else query.strip().casefold()
	if not inbox:
		docs = [d for d in docs if _match(d, term)]
	states = progress(docs)
	batches = {d.cost_batch for d in docs if d.cost_batch}
	cost_access = can_access()
	cost_enabled = combined and "overseas_costing" in frappe.get_installed_apps()
	oa_pending = set()
	visible_sources = set()
	source_ids = {d.oa_batch for d in docs if d.oa_batch}
	if cost_access and source_ids:
		from overseas_costing.scripts.import_oa_logistics import is_completed_approval_status

		for source in frappe.get_list(
			"Overseas Cost Batch",
			filters={"name": ["in", list(source_ids)]},
			fields=["name", "source_approval_status"],
			limit=0,
		):
			visible_sources.add(source.name)
			if not is_completed_approval_status(source.source_approval_status, allow_empty=False):
				oa_pending.add(source.name)
	costs = (
		{
			d.name: d
			for d in frappe.get_list(
				"Overseas Cost Batch",
				fields=["name", "status", "confirm_status"],
				filters={"name": ["in", list(batches)]},
				limit=0,
			)
		}
		if cost_access and batches
		else {}
	)
	counts, rows = Counter(), []
	now = getdate()
	for d in docs:
		flags = []
		if d.stage != "已作废" and not d.archive:
			if (
				any(i.kind == "待核对" or (i.kind == "采购货物" and not i.purchase_order) for i in d.cargo)
				or not d.cargo
			):
				flags.append("missing")
			if d.exception:
				flags.append("exception")
			if any(s["returned"] or (s["cancelled"] and s["remaining"]) for s in states[d.name].values()):
				flags.append("discrepancy")
			if d.oa_batch in oa_pending:
				flags.append("source")
			if missing_cost_lines(d):
				flags.append("incomplete")
			if d.eta and d.stage != "已到厂":
				days = (getdate(d.eta) - now).days
				if days < 0:
					flags.append("late")
				elif days <= 7:
					flags.append("soon")
			if d.stage == "待审批":
				flags.append("approval")
			if d.stage == "已到厂" and any(s["remaining"] or s["draft"] for s in states[d.name].values()):
				flags.append("receive")
			if (
				cost_access
				and d.stage not in ("草稿", "待审批", "待发货")
				and (
					not d.cost_batch
					or (d.cost_batch in costs and costs[d.cost_batch].confirm_status != "Confirmed")
				)
			):
				flags.append("cost")
		counts.update(flags)
		if view not in ("", "history", "combined") and view not in flags:
			continue
		done = sum(1 for r in states[d.name].values() if not r["remaining"] and not r["draft"])
		cost = costs.get(d.cost_batch)
		if inbox and not combined:
			complete = (
				d.stage == "已到厂" and done == len(d.cargo) and cost and cost.confirm_status == "Confirmed"
			)
			if inbox == "mine":
				if not (
					(d.stage in ("草稿", "待发货") and d.owner == frappe.session.user)
					or (d.stage == "待审批" and frappe.session.user in (d.approvers or "").splitlines())
					or (d.stage == "已到厂" and ("receive" in flags or "cost" in flags))
				):
					continue
			elif inbox == "transit":
				if d.stage not in ("运输中", "已到港", "清关中", "派送中"):
					continue
			elif inbox == "cost":
				if d.stage != "已到厂" or "cost" not in flags:
					continue
			elif inbox == "done":
				if not complete:
					continue
			elif inbox != "all" and inbox != d.stage:
				continue
		reference = (cost.name if cost else None) or (
			d.oa_batch if not d.cost_batch and d.oa_batch in visible_sources else None
		)
		purchases, goods = [], []
		if (
			inbox
			and reference
			and (combined or term or int(export) or int(start) <= len(rows) < int(start) + 50)
		):
			purchases, goods, _nodes = shipment_sources(d, reference, d.oa_batch in visible_sources)
		if (
			inbox
			and not _match(d, term)
			and not any(
				term in str(value or "").casefold()
				for value in (
					*(r["number"] for r in purchases),
					*(o["name"] for r in purchases for o in r["orders"]),
					*(g[k] for g in goods for k in ("item", "description", "spec")),
				)
			)
		):
			continue
		boxes = defaultdict(list)
		transport = json.loads(d.transport_data) if d.transport_data and inbox else {}
		quote = {}
		shipping = transport.get("shipping", {})
		dispatchable = bool(combined and write and can_dispatch(d, transport))
		draft = transport.get("dispatch_draft", {}) if dispatchable else {}
		if transport:
			if transport.get("choice") is not None:
				quote = transport["quotes"][transport["choice"]]
			for group in transport.get("packing", []):
				for part in group["items"]:
					boxes[part["index"] + 1].append(f"{group['box']} × {part['qty']:g}")
		rows.append(
			dict(
				**(
					{
						"key": "shipment:" + d.name,
						"archive": d.archive,
						"source_key": d.source_key,
						"source_label": d.source_label,
						"oa_link": d.oa_batch if d.oa_batch in visible_sources else None,
						"scans": transport.get("scans", {}),
						"volume": sum(x.volume or 0 for x in d.cargo) or None,
						"estimate": transport.get("estimate", quote.get("amount")),
						"estimate_currency": quote.get("currency"),
						"quote_days": quote.get("days"),
						"quote_amount": quote.get("amount"),
						"quote_currency": quote.get("currency"),
						"purpose": transport.get("purpose"),
						"containers": d.containers,
						"supplier": " / ".join(dict.fromkeys(x.supplier for x in d.cargo if x.supplier)),
						"memo": " · ".join(value for value in [d.remarks, shipping.get("memo")] if value),
						"can_dispatch": dispatchable,
						"waybill_revision": str(d.modified)
						if (
							dispatchable
							and d.tracking
							and d.stage != "待发货"
							and not d.cost_batch
							and not d.receipts
						)
						else None,
						"cost_draft": bool(
							cost_enabled
							and d.transport_data
							and not (d.archive or d.cost_batch or d.oa_batch)
							and d.approval == "已通过"
							and d.stage in ("运输中", "已到港", "清关中", "派送中", "已到厂")
						),
						"draft_tracking": draft.get("tracking")
						or draft.get("bill")
						or draft.get("containers"),
						**{
							key: shipping[key]
							for key in ("vessel", "flight", "container_type", "seal")
							if key in shipping
						},
						"approval": d.approval,
						"requested_by_me": d.owner == frappe.session.user and not d.archive and not d.oa_root,
						**({"applicant": applicants.get(d.owner) or d.owner} if overview else {}),
						"bill": d.bill,
						"invoice": d.invoice,
						**{key: d.get(key) for key in TIMELINE_FIELDS},
						"chargeable_kg": d.chargeable_kg or quote.get("billed_kg") or None,
					}
					if combined
					else {}
				),
				name=d.name,
				international=bool(d.transport_data),
				mine=d.owner == frappe.session.user,
				assigned=can_review(d)
				if combined
				else frappe.session.user in (d.approvers or "").splitlines(),
				destination=d.destination,
				boxes=d.boxes,
				gross_kg=d.gross_kg,
				approval_no=d.approval_no,
				companies=sorted({x.delivery_company or d.company for x in d.cargo}),
				company=d.company,
				mode=d.mode,
				stage=d.stage,
				forwarder=shipping.get("forwarder", d.forwarder) or d.carrier,
				plan=d.plan,
				departed_on=d.departed_on,
				eta=d.eta,
				tracking=d.tracking or d.containers or d.bill,
				carrier=d.carrier,
				created_on=str(d.creation)[:10],
				handoff_on=d.handoff_on,
				depart_on=d.depart_on,
				waybill=d.tracking,
				flags=flags,
				orders=sorted({x.purchase_order for x in d.cargo if x.purchase_order}),
				projects=sorted({x.project or x.department for x in d.cargo if x.project or x.department}),
				purchases=purchases,
				detail=goods
				or [
					dict(
						item=x.item_code or x.description,
						receiver=x.receiver,
						description=x.description if x.item_code else "",
						**(
							{
								k: x.get(k)
								for k in (
									"spec",
									"kind",
									"supplier",
									"project",
									"department",
									"purpose",
									"weight",
									"volume",
									"demand",
									"demand_title",
									"required_on",
									"order_qty",
									"order_received",
								)
								if x.get(k)
							}
							if combined
							else {}
						),
						box=" · ".join(boxes[x.idx]),
						company=x.delivery_company or d.company,
						order=x.purchase_order,
						qty=x.qty,
						unit=x.uom,
						received=states[d.name][x.name]["received"],
						draft=states[d.name][x.name]["draft"],
					)
					for x in d.cargo
				],
				receiving=f"{done}/{len(d.cargo)}",
				cost=(cost.confirm_status or cost.status) if cost else None,
				cost_reference=reference,
			)
		)
	if combined:
		from .logistics_merge import combine

		records, years = combine(
			rows,
			files,
			cost_access,
			query=query,
			mode=mode,
			year=year,
			stage=stage,
			inbox=inbox,
			row_key=row_key,
			purchase_order=purchase_order,
			company=company,
			sort=sort,
			date_from=date_from,
			date_to=date_to,
		)
		if inbox == "dispatch":
			records = [row for row in records if row.get("can_dispatch")]
		return _page(records, start, export, files, {}, cost_access, years, combined=True)
	return _page(rows, start, export, files, counts, cost_access)


def _page(rows, start, export, files, counts, cost_access, years=None, *, combined=False):
	offset = max(0, int(start))
	page = rows if int(export) else rows[offset : offset + (350 if combined else 50)]
	if not int(export) and not combined:
		show_tracking(page)
	headers = (*HEADERS, *sorted(EXTRA_FIELDS)) if combined else HEADERS
	day = today()
	return dict(
		total=len(rows),
		counts=dict(counts),
		rows=page,
		cost=cost_access,
		can_import=bool(set(REVIEW_ROLES).intersection(frappe.get_roles())),
		workbooks=files,
		years=years or [],
		template_fields=TEMPLATE_FIELDS if years else {},
		goods_fields={"box": "箱号", "box_kg": "整箱毛重 (kg)", **GOODS_FIELDS},
		packing=available(),
		work_fields=headers,
		work_dates={k: day if k in ACTUAL_DATES else None for k in headers if k in WORK_DATES},
		work_states=STATES,
	)
