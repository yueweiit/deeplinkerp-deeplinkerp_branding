"""Link the daily tracking readers to ERP-originated tickets without any inventory action."""

import json
from collections import defaultdict

import frappe
from frappe.utils import getdate, now

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import save_operation

from . import logistics_dhl as dhl
from .logistics import WAYPOINTS


def active():
	return frappe.get_all(
		"DLP Shipment",
		filters={
			"archive": 0,
			"stage": ["in", [s for s in WAYPOINTS if s != "已到厂"]],
			"transport_data": ["is", "set"],
		},
		fields=["name", "tracking", "mode", "bill", "containers", "carrier", "transport_data", "departed_on"],
		limit=0,
	)


def persist(row, scans):
	if not scans:
		return
	doc = frappe.get_doc("DLP Shipment", row.name, for_update=True)
	if doc.stage not in WAYPOINTS or doc.stage == "已到厂" or doc.transport_data != row.transport_data:
		return
	data = json.loads(doc.transport_data)
	data.setdefault("scans", {}).update(scans)
	value = json.dumps(data, ensure_ascii=False)
	if value != doc.transport_data:
		doc.transport_data = value
		save_operation(doc)


def collect_express():
	for row in active():
		if "DHL" not in (row.carrier or "").upper():
			continue
		scans = {}
		for number in (row.tracking or "").upper().splitlines():
			scan = frappe.cache.get_value(dhl._key(number.strip()))
			if scan and scan.get("latest"):
				# Only persist the operational milestone; detailed scans expire with the carrier cache.
				scans[number.strip()] = {
					"status": scan["code"],
					"updated": scan["updated"],
					"eta": scan["eta"],
					"latest": scan["latest"],
				}
		persist(row, scans)


def collect_sea():
	if "overseas_costing" not in frappe.get_installed_apps():
		return
	from overseas_costing.services import ocean_sync as sea
	from overseas_costing.services.ocean_identification import valid_box

	key = sea.api_key()
	if not key:
		return
	rows = [row for row in active() if row.mode.startswith("海运")]
	groups, updates = defaultdict(list), defaultdict(dict)
	previous = {
		r.name: json.loads(r.snapshot)
		for r in frappe.get_all(sea.DOCTYPE, fields=["name", "snapshot"], limit=0)
	}
	for row in rows:
		prior = json.loads(row.transport_data).get("scans", {})
		refs = (
			["bl:" + row.bill.strip().upper()]
			if row.bill
			else [
				"container:" + v.strip().upper()
				for v in (row.containers or "").splitlines()
				if valid_box(v.strip().upper())
			]
		)
		for ref in set(refs):
			state = dict(prior.get(ref, {}))
			if state.get("live", {}).get("inactive") or state.get("live", {}).get("delivered"):
				continue
			previous[(row.name, ref)] = state
			groups[ref].append(state)
			updates[row.name][ref] = state
	if groups:
		sea.refresh_references(groups, previous, getdate(), now(), key)
		for row in rows:
			persist(row, updates[row.name])
