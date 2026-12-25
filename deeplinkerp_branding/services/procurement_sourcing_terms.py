"""Source evidence and comparable offer terms. An application total is never a quote."""

import json
from datetime import date
from decimal import Decimal, InvalidOperation

import frappe
from frappe.permissions import get_user_permissions
from frappe.utils import today

from .purchase_source_adaptation import SERVICE_COUNT_UNITS
from .purchase_source_contract import PENDING_SUPPLIERS
from .purchase_source_service import _native


def fail(message):
	frappe.throw(frappe._(message))


def denied():
	frappe.throw(frappe._("Not permitted"), frappe.PermissionError)


def plain(value, *, required=False, limit=140):
	if value is not None and not isinstance(value, str):
		fail("Expected text.")
	value = (value or "").strip()
	if (required and not value) or len(value) > limit:
		fail("Missing or invalid sourcing text.")
	return value or None


def _exact_number(value, *, positive=False):
	n = Decimal(str(value))
	if not n.is_finite() or n < 0 or (positive and not n) or n >= 10**12:
		raise ValueError
	if n != n.quantize(Decimal("0.000000001")) or Decimal(str(float(n))) != n:
		raise ValueError
	return float(n)


def number(value, label, *, positive=False, optional=False):
	if value in (None, "") and optional:
		return None
	try:
		return _exact_number(value, positive=positive)
	except (ValueError, InvalidOperation, OverflowError):
		frappe.throw(frappe._("Invalid number: {0}").format(label))


def _source_rate(value, manual):
	if manual or value in (None, ""):
		rate = number(value, "rate", optional=True)
		return rate, rate
	try:
		rate = _exact_number(value)
		return rate, rate
	except (ValueError, InvalidOperation, OverflowError):
		# Keep the archived price as evidence. Do not round it into an orderable offer.
		return str(value), None


def iso_date(value):
	if value in (None, ""):
		return None
	try:
		return date.fromisoformat(str(value)).isoformat()
	except ValueError:
		fail("Use a valid ISO date.")


def rows(value, *, empty=False):
	try:
		value = json.loads(value) if isinstance(value, str) else value
	except ValueError:
		fail("Invalid sourcing rows.")
	if (
		not isinstance(value, list)
		or (not value and not empty)
		or any(not isinstance(r, dict) for r in value)
	):
		fail("Invalid sourcing rows.")
	return value


def source_lines(value, *, manual=False, resolve_items=True):
	lines = []
	seen = set()
	for i, row in enumerate(rows(value, empty=not manual), 1):
		key = plain(row.get("key") or (str(i) if manual else None), required=True)
		if key in seen:
			fail("Duplicate source line key.")
		seen.add(key)
		raw = {
			k: plain(row.get(k), limit=8000 if k in ("item_name", "specification") else 140)
			for k in ("item_code", "item_name", "specification", "uom", "supplier", "currency")
		}
		evidence_rate, usable_rate = _source_rate(row.get("rate"), manual)
		raw.update(
			key=key,
			qty=number(row.get("qty"), "qty", positive=manual, optional=not manual),
			rate=evidence_rate,
		)
		if manual and not (raw["item_code"] or raw["item_name"]):
			fail("Enter an item or item description.")
		# MariaDB may match a case variant. Keep the spelling from the approval in
		# source, but always use the real ERP primary key in a working line or PO.
		code = frappe.db.exists("Item", raw["item_code"]) if resolve_items and raw["item_code"] else None
		if code and manual:
			_native("Item", code)
		uom = raw["uom"]
		if code and not manual and uom:
			item = frappe.get_cached_doc("Item", code)
			explicit = {
				item.stock_uom: 1,
				**{r.uom: r.conversion_factor for r in item.uoms if r.conversion_factor},
			}
			pieces = SERVICE_COUNT_UNITS | {"pzs"}
			if uom not in explicit and uom.casefold() in pieces:
				candidates = [u for u, factor in explicit.items() if u.casefold() in pieces and factor == 1]
				if len(candidates) == 1:
					uom = candidates[0]
		lines.append(
			{**raw, "rate": usable_rate, "item_code": code, "uom": uom, "source": raw, "selected_offer": None}
		)
	return lines


def item_terms(line):
	item = _native("Item", plain(line.get("item_code"), required=True))
	uom = plain(line.get("uom"), required=True)
	# Purchase User can read the item's explicit units without read access to the UOM master form.
	allowed = get_user_permissions(frappe.session.user).get("UOM", [])
	if allowed and uom not in {p.doc for p in allowed}:
		denied()
	factor = (
		1 if uom == item.stock_uom else next((r.conversion_factor for r in item.uoms if r.uom == uom), None)
	)
	if (
		not factor
		or item.disabled
		or not item.is_purchase_item
		or item.has_variants
		or not frappe.get_cached_value("UOM", uom, "enabled")
	):
		fail("Select an enabled purchasable item and unit.")
	return {
		"stock_uom": item.stock_uom,
		"conversion_factor": number(factor, "conversion factor", positive=True),
	}


def offer_terms(supplier, currency, rate, note=None, lead_days=None, valid_until=None, unit_extra=None):
	days = number(lead_days, "lead days", optional=True)
	if days is not None and not days.is_integer():
		fail("Lead days must be a whole number.")
	return {
		"supplier": plain(supplier, required=True),
		"currency": plain(currency, required=True),
		"rate": number(rate, "rate", positive=True),
		"note": plain(note, limit=4000),
		"lead_days": int(days) if days is not None else None,
		"valid_until": iso_date(valid_until),
		"unit_extra": number(unit_extra, "unit extra", optional=True),
	}


def valid_offer(offer):
	return (
		not offer.get("superseded")
		and offer["rate"] > 0
		and (not offer.get("valid_until") or offer["valid_until"] >= today())
	)


def check_offer(offer):
	if not valid_offer(offer):
		fail("The selected offer is expired or superseded.")
	supplier = _native("Supplier", offer["supplier"])
	if supplier.disabled or supplier.name in PENDING_SUPPLIERS:
		fail("Select an active, confirmed supplier.")
	if not _native("Currency", offer["currency"]).enabled:
		fail("Select an enabled currency.")


def seed_offers(lines, header_currency=None):
	offers = []
	for line in lines:
		supplier, currency = line["supplier"], line["currency"] or header_currency
		if not (supplier and supplier not in PENDING_SUPPLIERS and currency and line["rate"]):
			continue
		if not (
			frappe.db.exists("Supplier", {"name": supplier, "disabled": 0})
			and frappe.db.exists("Currency", {"name": currency, "enabled": 1})
		):
			continue
		offers.append(
			{
				**offer_terms(supplier, currency, line["rate"]),
				"id": frappe.generate_hash(length=20),
				"line_key": line["key"],
				"origin": "Source",
				"by": None,
			}
		)
	return offers


def by_key(entries, field, value):
	for entry in entries:
		if entry[field] == value:
			return entry
	fail("Unknown sourcing line or offer.")


def selected_parts(line):
	if line.get("splits"):
		return line["splits"]
	if line.get("selected_offer"):
		return [{"offer_id": line["selected_offer"], "qty": line["qty"]}]
	return []


def clear_selection(line):
	line.update(selected_offer=None, selected_by=None, selection_reason=None)
	line.pop("splits", None)


def selection(doc, state):
	if not (doc.company or state.get("unit")) or not state["lines"]:
		fail("Resolve the company and demand lines before submitting.")
	if doc.company:
		_native("Company", doc.company)
	offers = {o["id"]: o for o in state["offers"]}
	result = []
	for line in state["lines"]:
		parts = selected_parts(line)
		if not parts or sum(Decimal(str(p["qty"])) for p in parts) != Decimal(str(line["qty"])):
			fail("Select an offer for every line.")
		base = {
			k: line.get(k)
			for k in (
				"key",
				"item_code",
				"uom",
				"specification",
				"warehouse",
				"purchase_mr",
				"selected_by",
				"selection_reason",
			)
		}
		base.update(item_terms(line))
		for part in parts:
			offer = offers.get(part["offer_id"])
			if not offer or offer["line_key"] != line["key"]:
				fail("Select an offer for every line.")
			check_offer(offer)
			row = {**base, **offer, "qty": number(part["qty"], "qty", positive=True)}
			if line.get("splits"):
				# Keep the source line for order links. Each award has its own tax and settlement basis.
				row.update(
					allocation_key="split:" + offer["id"], quoted_qty=offer.get("quoted_qty", line["qty"])
				)
			result.append(row)
	return {
		"company": doc.company,
		"source_version": doc.source_version,
		"due_date": iso_date(doc.due_date),
		"rows": result,
		**({"trade_payment": state["trade_payment"]} if state.get("trade_payment") else {}),
	}
