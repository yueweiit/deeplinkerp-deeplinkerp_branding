"""One permission-scoped inbox, with historical sources as references, never new orders."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import today

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import (
	can_change_company,
	load,
)

from . import logistics as flow
from . import (
	logistics_dhl,
	logistics_forwarders,
	logistics_ledger,
	logistics_mydhl,
	logistics_orders,
	logistics_receiving,
)
from . import procurement_group_routes as routes
from . import procurement_service_costs as costs
from .logistics_import import source_files, source_rows
from .logistics_merge import progress_labels
from .logistics_packing import display_address
from .logistics_request import can_dispatch, cargo_details, dispatch_fields
from .operating_expenses import _companies


def _settings():
	ocean = "overseas_costing" in frappe.get_installed_apps()
	connected = False
	if ocean:
		from overseas_costing.services import ocean_sync

		connected = bool(ocean_sync.api_key())
	express = logistics_mydhl.access()
	express["forwarder_run"] = logistics_forwarders.last_run()
	return dict(
		ocean=ocean, sea=connected, dhl=express["mydhl"] or bool(logistics_dhl._credential()), **express
	)


@frappe.whitelist(methods=["GET"])
def home(
	query: str = "",
	start: int = 0,
	tab: str = "",
	purchase_order: str = "",
	view: str = "",
	year: str = "",
	mode: str = "",
	stage: str = "",
	sort: str = "",
):
	frappe.has_permission("DLP Shipment", "read", throw=True)
	result = logistics_ledger.register(
		query=query,
		purchase_order=purchase_order,
		start=start,
		inbox=tab or "all",
		view="combined" if view == "combined" else "",
		year=year,
		mode=mode,
		stage=stage,
		sort=sort,
	)
	for row in result["rows"]:
		if row.get("international") and row.get("destination"):
			row["destination"] = display_address(row["destination"])
	companies = [c for c in _companies() if routes.scope_allows(c)]
	from .bu_directory import _registry, unit_labels
	from .logistics_payables import can_view

	review_fees = False
	if result["cost"]:
		from .logistics_gastos import can_review

		review_fees = can_review()
	return dict(
		payables=can_view(),
		review_fees=review_fees,
		rows=result["rows"],
		years=result["years"],
		editor={
			k: result[k]
			for k in (
				"template_fields",
				"goods_fields",
				"packing",
				"work_fields",
				"work_states",
				"work_dates",
			)
		},
		total=result["total"],
		companies=companies,
		default=frappe.defaults.get_user_default("Company"),
		user=frappe.session.user,
		create=bool(frappe.has_permission("DLP Shipment", "create")),
		dispatch_queue=bool(frappe.has_permission("DLP Shipment", "write")),
		admin=frappe.session.user == "Administrator",
		unit_labels=unit_labels(_registry()) if tab else {},
		cost=result["cost"],
		settings=_settings(),
		review=result["can_import"],
		today=today(),
		# Arrival estimates for the Mexico register use the receiving site's day.
		mexico_today=datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat(),
	)


@frappe.whitelist(methods=["POST"])
def refresh_waybill(key: str, tracking: str):
	"""Look up the committed correction, never an arbitrary guide from the browser."""
	from .logistics_arrival import _visible

	frappe.has_permission("DLP Shipment", "write", throw=True)
	row = _visible(key)
	if row.get("waybill_revision"):
		stored = row.get("waybill")
	elif row.get("tracking_ref") or (row.get("excel") or {}).get("sheet_ref"):
		stored = (row.get("working") or {}).get("tracking")
	else:
		raise frappe.PermissionError
	if not tracking or tracking != row.get("tracking") or tracking != stored:
		return {"state": "changed"}
	if identity := logistics_forwarders._identity(row):
		state = logistics_forwarders.refresh_waybill(*identity)
	else:
		state = logistics_mydhl.refresh_waybill(row)
	# A newly delivered trip may drop out of the current search or following tab.
	return {"state": state, "row": row if state == "manual" else _visible(key)}


@frappe.whitelist(methods=["GET"])
def detail(name: str):
	doc = load(name, permission="read")
	data = json.loads(doc.transport_data or "{}")
	user = frappe.session.user
	write = not doc.archive and doc.stage != "已作废" and doc.has_permission("write")
	result = {
		key: doc.get(key)
		for key in (
			"name",
			"company",
			"stage",
			"archive",
			"approval",
			"decision",
			"plan",
			"depart_on",
			"handoff_on",
			"loaded_on",
			"arrived_on",
			"cleared_on",
			"picked_on",
			"departed_on",
			"origin",
			"destination",
			"mode",
			"forwarder",
			"carrier",
			"tracking",
			"bill",
			"containers",
			"eta",
			"delivered_on",
			"remarks",
			"owner",
			"modified",
			"boxes",
			"gross_kg",
			"decided_by",
			"approval_no",
			"exception",
		)
	}
	cost = doc.cost_batch if doc.cost_batch and costs.can_access(batch=doc.cost_batch) else None
	oa = doc.oa_batch if doc.oa_batch and costs.can_access(batch=doc.oa_batch) else None
	purchases, goods, nodes = (
		logistics_ledger.shipment_sources(doc, cost or oa, oa) if cost or oa else ([], [], {})
	)
	result["created_on"] = str(doc.creation)[:10]
	result["international"] = bool(doc.transport_data)
	if result["international"] and doc.stage != "草稿":
		for field in ("origin", "destination"):
			result[field] = display_address(result[field])
	if (
		result["international"]
		and doc.approval == "已通过"
		and not (doc.archive or doc.oa_root or doc.oa_batch)
	):
		from .logistics_payables import can_request

		result["can_request_freight"] = can_request() and routes.scope_allows(doc.company)
	result["can_dispatch"] = bool(write and can_dispatch(doc, data))
	if result["can_dispatch"]:
		result["dispatch"] = dispatch_fields(doc, data)
	data.pop("dispatch_draft", None)
	if "forwarder" in data.get("shipping", {}):
		result["forwarder"] = data["shipping"]["forwarder"] or doc.carrier
	logistics_dhl.show_tracking([result])
	logistics_forwarders.show_tracking([result])
	result.update(progress_labels(result))
	review = bool(write and flow.can_review(doc))
	return dict(
		**result,
		purchases=purchases,
		goods=goods,
		milestones=nodes,
		**data,
		cargo=cargo_details(doc),
		receipts=[r.as_dict() for r in doc.receipts],
		progress=logistics_receiving.quantities(doc) if doc.transport_data else {},
		own=doc.owner == user,
		can_change_company=bool(write and can_change_company(doc)),
		export=bool(doc.has_permission("export")),
		write=bool(write),
		incomplete=flow.missing_cost_lines(doc),
		review=review,
		proxy_for=flow.proxy_for(doc) if review else [],
		cost_batch=cost,
		oa_batch=oa,
		can_cost=costs.can_access("write", batch=doc.cost_batch or None),
		attachments=frappe.get_list(
			"File",
			filters={"is_private": 1, "attached_to_doctype": doc.doctype, "attached_to_name": name},
			fields=["file_name", "file_url"],
			limit=0,
		)
		if frappe.has_permission("File", "read")
		else [],
	)


@frappe.whitelist(methods=["GET"])
def batch_tracking(batch: str):
	"""Resolve the same timeline from the costing list, never by a reused tracking number."""
	if not batch or not frappe.has_permission("DLP Shipment", "read") or not costs.can_access(batch=batch):
		return {}
	names = frappe.get_list(
		"DLP Shipment",
		filters={"archive": 0, "stage": ["!=", "已作废"]},
		or_filters={"cost_batch": batch, "oa_batch": batch},
		pluck="name",
		limit=2,
	)
	if len(names) != 1:
		return {}
	row = detail(names[0])
	if batch not in (row["cost_batch"], row["oa_batch"]):
		return {}
	return {
		key: row.get(key)
		for key in (
			"stage",
			"mode",
			"carrier",
			"tracking",
			"bill",
			"containers",
			"eta",
			"exception",
			"forwarder_track",
			"destination",
			"handoff_on",
			"departed_on",
			"delivered_on",
			"milestones",
			"scans",
			"dhl",
			"dhl_tracks",
			"history",
		)
	}


@frappe.whitelist(methods=["GET"])
def excel_goods(name: str):
	doc = load(name, permission="read")
	tracking = doc.tracking or doc.containers
	files = source_files()
	if not tracking or not files:
		return {}
	rows, _years = source_rows(files, "", "", "", tracking, "", "")
	found = [row for row in rows if row["tracking"] == tracking]
	if not found:
		return {}
	if len(found) != 1 or found[0]["matches"] != [name]:
		return {"ambiguous": True}
	row = found[0]
	return dict(
		label=row["label"],
		goods=row["goods"],
		boxes=row["fields"].get("boxes"),
		gross_kg=row["fields"].get("gross_kg"),
	)


@frappe.whitelist(methods=["GET"])
def options(name: str, line: str, kind: str = "warehouse"):
	doc = load(name, permission="read")
	row = next((r for r in doc.cargo if r.name == line), None)
	if not row:
		frappe.throw(_("请核对本票实收数量"))
	company = row.delivery_company or doc.company
	if kind == "warehouse":
		return frappe.get_list(
			"Warehouse",
			filters={"disabled": 0, "is_group": 0, "company": company},
			pluck="name",
			order_by="name",
			limit=0,
		)
	names = frappe.get_list(
		"Purchase Order",
		filters={
			"company": company,
			"docstatus": 1,
			"status": ["not in", ["Closed", "On Hold", "Cancelled"]],
		},
		pluck="name",
		limit=0,
	)
	if not names:
		return []
	lines = frappe.get_all(
		"Purchase Order Item",
		filters={
			"parent": ["in", names],
			"item_code": row.item_code,
			"uom": row.uom,
			"delivered_by_supplier": 0,
		},
		fields=["parent", "name", "idx", "qty", "received_qty"],
	)
	held = logistics_orders.reservations(list({r.parent for r in lines})) if lines else {}
	return [
		dict(purchase_order=r.parent, po_line=r.name, idx=r.idx)
		for r in lines
		if float(logistics_orders.remaining(r, held)) >= row.qty
	]
