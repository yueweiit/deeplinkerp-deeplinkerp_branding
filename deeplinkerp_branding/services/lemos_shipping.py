"""Route a commercial shipment through the existing per-factory preview and fulfilment checks."""

from collections import defaultdict
from contextlib import nullcontext
from copy import deepcopy
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import getdate

from .lemos_collections import CONFIRMED
from .lemos_statement import settlement_journals
from .mexico_factory import MOLDES, YUEWEI


def assigned_collection(order, cutoff, lock=False):
	"""An assigned cross-company collection has one real receipt, even after invoice application."""
	if order.company != MOLDES or not order.get("custom_factory_parent"):
		return {}
	result = {}
	for receipt, (source, approved) in CONFIRMED.items():
		if source != order.custom_factory_parent:
			continue
		source_je, target_je = settlement_journals(receipt)
		rows = frappe.db.sql(
			"""SELECT pe.name FROM `tabPayment Entry` pe
			JOIN `tabPayment Entry Reference` ref ON ref.parent=pe.name
			JOIN `tabJournal Entry` sj ON sj.name=ref.reference_name AND sj.docstatus=1
			JOIN `tabJournal Entry` tj ON tj.name=%s AND tj.company=%s AND tj.docstatus=1
			WHERE pe.name=%s AND pe.docstatus=1 AND pe.company=%s AND pe.party_type='Customer' AND pe.party=%s
			AND ref.allocated_amount=%s AND ref.reference_doctype='Journal Entry' AND sj.name=%s
			AND ref.advance_voucher_type='Sales Order' AND ref.advance_voucher_no=%s
			AND GREATEST(pe.posting_date,sj.posting_date,tj.posting_date)<=%s"""
			+ (" FOR UPDATE" if lock else ""),
			(target_je, MOLDES, receipt, YUEWEI, order.customer, approved, source_je, source, cutoff),
		)
		if not rows:
			continue
		journal = frappe.get_doc("Journal Entry", target_je, for_update=lock)
		applied = sum(
			(
				Decimal(str(row.credit_in_account_currency or 0))
				- Decimal(str(row.debit_in_account_currency or 0))
				for row in journal.accounts
				if row.party_type == "Customer"
				and row.party == order.customer
				and (
					(row.reference_type == "Sales Order" and row.reference_name == order.name)
					or (row.advance_voucher_type == "Sales Order" and row.advance_voucher_no == order.name)
				)
			),
			Decimal(0),
		)
		if applied != approved:
			frappe.throw(_("La asignación del cobro {0} ha cambiado.").format(receipt))
		refunded = frappe.db.sql(
			"""SELECT COALESCE(SUM(ABS(pr.allocated_amount)),0) FROM `tabPayment Entry Reference` pr
			JOIN `tabPayment Entry` p ON p.name=pr.parent AND p.docstatus=1 AND p.payment_type='Pay'
			WHERE p.party_type='Customer' AND p.party=%s AND p.posting_date<=%s AND
			((p.company=%s AND pr.reference_doctype='Payment Entry' AND pr.reference_name=%s) OR
			 (p.company=%s AND pr.reference_doctype='Journal Entry' AND pr.reference_name=%s))""",
			(order.customer, cutoff, YUEWEI, receipt, MOLDES, target_je),
		)[0][0]
		result[receipt] = max(0, float(applied - Decimal(str(refunded))))
	return result


def _part_rows(master, orders, requests):
	origins = {row.name: row for row in master.items}
	items = [row for order in orders for row in order.items]
	parts = defaultdict(list)
	for request in requests:
		name = request.get("sales_order_item") or request.get("name")
		crm_id = request.get("crm_order_item_id")

		def matches(row):
			return (
				(not request.get("item_code") or request["item_code"] == row.item_code)
				and (
					"custom_version" not in request
					or (request.get("custom_version") or "") == (row.get("custom_version") or "")
				)
				and (not request.get("uom") or request["uom"] == row.uom)
			)

		candidates = [
			r for r in items if matches(r) and (not name or name in (r.name, r.custom_factory_origin_row))
		]
		if crm_id:
			# The original order includes fully delivered rows missing from the factory balance.
			identities = {
				r.name: str(r.custom_crm_order_item_id) for r in master.items if r.custom_crm_order_item_id
			}
			for line in items:
				if line.custom_crm_order_item_id:
					key, known = line.custom_factory_origin_row, str(line.custom_crm_order_item_id)
					if key in identities and identities[key] != known:
						frappe.throw(_("El identificador CRM de la línea ha cambiado."))
					identities[key] = known
			prior = [key for key, value in identities.items() if value == str(crm_id)]
			if not prior:
				allowed = {r.custom_factory_origin_row for r in candidates} if name else origins.keys()
				prior = [key for key in allowed if key not in identities and matches(origins[key])]
			if len(prior) != 1:
				frappe.throw(
					_("Indique la línea original del pedido para el identificador CRM {0}.").format(crm_id)
				)
			candidates = [r for r in candidates if r.custom_factory_origin_row == prior[0]]
		if not candidates or len({r.parent for r in candidates}) != 1:
			frappe.throw(
				_("No se pudo identificar la fábrica de la línea {0}.").format(
					name or crm_id or request.get("item_code")
				)
			)
		row = candidates[0]
		next_row = deepcopy(request)
		if name or crm_id:
			if len(candidates) != 1:
				frappe.throw(_("La línea de origen no es única."))
			next_row["sales_order_item"] = row.name
			next_row.pop("name", None)
		source_row = origins[row.custom_factory_origin_row]
		if request.get("warehouse") and request["warehouse"] in (
			source_row.warehouse,
			source_row.get("custom_factory_previous_warehouse"),
		):
			next_row["warehouse"] = row.warehouse
		parts[row.parent].append(next_row)
	return parts


def shipment(payload, *, execute):
	from crm_integration.crm_integration import delivery_note as native

	payload = native.normalize_crm_shipment_payload(payload)
	native.validate_crm_shipment_payload(payload)
	master = native.get_crm_shipment_sales_order(payload)
	if master.get("custom_factory_residual") and native.get_delivery_note_by_crm_shipment_no(
		payload[native.CRM_SHIPMENT_FIELD]
	):
		# Let native receipt identity and original row allocations verify old shipment retries.
		operation = (
			native.create_and_submit_delivery_note_from_crm
			if execute
			else native.preview_delivery_note_from_crm
		)
		return operation(payload, _factory_part=True)
	names = frappe.get_all(
		"Sales Order",
		filters={"custom_factory_parent": master.name, "docstatus": 1},
		pluck="name",
		order_by="name",
		limit_page_length=0,
	)
	if not names:
		return None
	orders = [frappe.get_doc("Sales Order", name) for name in names]
	grouped = _part_rows(master, orders, payload["items"])
	source = native.get_crm_shipment_source_fingerprint(payload)
	event = payload[native.CRM_SHIPMENT_FIELD]
	key = native.crm_shipment_fingerprint([event])
	with native.crm_shipment_lock("factory-" + key) if execute else nullcontext():
		record = frappe.db.get_value(
			"Agency Shipment Route",
			key,
			["source_key", "sales_order", "documents"],
			as_dict=True,
			for_update=execute,
		)
		if record and (record.source_key != source or record.sales_order != master.name):
			native.throw_crm_shipment_identity_conflict(_("El evento de envío ya tiene otro origen."))
		manifest = payload.get("_crm_order_items")
		if isinstance(manifest, list):
			check = native.get_crm_order_completion_preview(master, payload) or {}
			if check.get("blockers") or check.get("added_items"):
				frappe.throw(
					"\n".join(check.get("blockers") or [])
					or _("El manifiesto no coincide con el pedido comercial.")
				)
		parts = []
		for order in orders:
			if order.name not in grouped:
				continue
			action = deepcopy(payload)
			for field in ("custom_crm_order_no", "source_fingerprint", "preview_fingerprint"):
				action.pop(field, None)
			action.update(sales_order=order.name, items=grouped[order.name])
			if isinstance(manifest, list):
				from .lemos_residual import factory_manifest

				action["_crm_order_items"] = factory_manifest(master, order, manifest)
			if action.get("source_organization") and action.get("event_id"):
				action["event_id"] = native.crm_shipment_fingerprint([payload["event_id"], order.company])
			else:
				action[native.CRM_SHIPMENT_FIELD] = "factory-" + native.crm_shipment_fingerprint(
					[event, order.company]
				)
			preview = native.preview_delivery_note_from_crm(action, _factory_part=True)
			parts.append((order, action, preview))
		token = native.crm_shipment_fingerprint(
			[(o.name, v.get("preview_fingerprint"), v.get("source_fingerprint")) for o, _, v in parts]
		)
		blockers = [reason for _, _, v in parts for reason in v.get("blockers", [])]
		ready = all(v.get("can_execute") for _, _, v in parts)
		header = dict(
			crm_shipment_no=event,
			sales_order=master.name,
			source_fingerprint=source,
			preview_fingerprint=token,
			can_execute=ready,
			blockers=blockers,
			companies=[o.company for o, _, _ in parts],
		)
		if not execute:
			return dict(
				header,
				status="success",
				factory_shipments=[dict(v, factory_company=o.company) for o, _, v in parts],
			)
		if native.is_strict_crm_shipment(payload):
			if payload.get("source_fingerprint") != source or not payload.get("preview_fingerprint"):
				native.throw_crm_shipment_identity_conflict(_("La vista previa ya no coincide con el envío."))
			stored = frappe.parse_json(record.documents) if record else {}
			complete = bool(record) and all(
				v.get("stock_updated") or v.get("idempotent_replay") for _, _, v in parts
			)
			if payload["preview_fingerprint"] != token and not (
				complete and stored.get("preview") == payload["preview_fingerprint"]
			):
				native.throw_crm_shipment_identity_conflict(
					_("La disponibilidad ha cambiado. Actualice la vista previa.")
				)
		if not ready:
			frappe.throw("\n".join(blockers) or _("El envío tiene líneas sin validar."))
		results = []
		for order, action, v in parts:
			if native.is_strict_crm_shipment(payload):
				action.update(
					source_fingerprint=v["source_fingerprint"],
					preview_fingerprint=v.get("preview_fingerprint"),
				)
			result = native.create_and_submit_delivery_note_from_crm(action, _factory_part=True)
			results.append(dict(result, factory_company=order.company))
		if not record:
			doc = frappe.get_doc(
				dict(
					doctype="Agency Shipment Route",
					sales_order=master.name,
					source_key=source,
					documents=frappe.as_json(dict(preview=token, documents=[r.get("name") for r in results])),
				)
			)
			doc.insert(set_name=key, ignore_permissions=True)
		all_posted = all(r.get("docstatus") == 1 for r in results)
		updated = any(r.get("stock_updated") for r in results)
		return {
			**results[0],
			**header,
			"status": "success" if all_posted else ("partially_shipped" if updated else "pending_finance"),
			"docstatus": 1 if all_posted else (None if updated else 0),
			"stock_updated": updated,
			"valuation_pending": any(r.get("valuation_pending") for r in results),
			"supplement_ids": [name for r in results for name in r.get("supplement_ids", [])],
			"factory_shipments": results,
			"delivery_notes": [r.get("name") for r in results],
		}
