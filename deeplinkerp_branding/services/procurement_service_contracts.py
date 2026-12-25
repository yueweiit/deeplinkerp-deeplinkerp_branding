"""Signed supplier contracts. Each approved line reserves its limit once and has one acceptance per period."""

import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal

import frappe
from frappe.utils import add_months, getdate, today

from . import procurement_service_evidence as evidence
from . import procurement_sourcing_terms as terms


def _amount(n):
	return Decimal(str(n))


def _signed(name, supplier, company, currency, *, check_permission=True):
	contract = frappe.get_doc("Contract", name, for_update=True)
	if check_permission:
		contract.check_permission("read")
	if (
		contract.docstatus != 1
		or not contract.is_signed
		or not contract.contract_terms
		or contract.party_type != "Supplier"
		or contract.party_name != supplier
		or not contract.start_date
		or not contract.end_date
		or contract.status == "Cancelled"
		or not str(contract.start_date) <= today() <= str(contract.end_date)
	):
		terms.fail("Select a signed, active contract for this supplier.")
	# A native supplier contract has no mandatory company. A linked purchasing document does.
	if contract.document_type in ("Purchase Order", "Purchase Invoice") and contract.document_name:
		match = frappe.db.get_value(
			contract.document_type,
			contract.document_name,
			["company", "supplier", "currency", "docstatus"],
			as_dict=True,
			for_update=True,
		)
		if (
			not match
			or match.docstatus == 2
			or (match.company, match.supplier, match.currency) != (company, supplier, currency)
		):
			terms.fail("The original contract or its registered limits differ.")
	return {
		"contract": contract.name,
		"start": str(contract.start_date),
		"end": str(contract.end_date),
		"terms_hash": hashlib.sha256(contract.contract_terms.encode()).hexdigest(),
	}


def _periods(signed, first, count, basis, interval=1):
	"""Use the original anchor for each period. A 30th must not drift after February."""
	if basis not in ("calendar", "anniversary"):
		terms.fail("Select a valid monthly billing cycle.")
	start, end = getdate(signed["start"]), getdate(signed["end"])
	base = getdate(first + "-01")
	offset = (base.year - start.year) * 12 + base.month - start.month
	limit = (end.year - base.year) * 12 + end.month - base.month + 1
	if (
		not isinstance(interval, int)
		or interval < 1
		or offset < 0
		or offset % interval
		or not count.is_integer()
		or count <= 0
		or count * interval > limit
	):
		terms.fail("All service months must be within the signed term.")
	anchor = start if basis == "anniversary" else start.replace(day=1)
	dates = [getdate(add_months(anchor, offset + n * interval)) for n in range(int(count) + 1)]
	if dates[0] < start or dates[-1] - timedelta(days=1) > end:
		terms.fail("All service months must be within the signed term.")
	return {
		str(day)[:7]: [str(day), str(dates[i + 1] - timedelta(days=1))] for i, day in enumerate(dates[:-1])
	}


def period_started(plan, month, as_of):
	return bool(month in plan["months"] and plan["periods"][month][0] <= as_of)


def _schedule(signed, raw, count, basis):
	if basis in ("calendar", "anniversary"):
		first = terms.plain(raw.get("first_month"), required=True)
		if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", first) or not "1900" <= first[:4] <= "9900":
			terms.fail("Use YYYY-MM for the first service month.")
		interval = terms.number(raw.get("interval", 1), "interval", positive=True)
		if not interval.is_integer():
			terms.fail("Select a valid monthly billing cycle.")
		return _periods(signed, first, count, basis, int(interval)), {}, int(interval)

	if basis not in ("visit", "hour", "quantity", "milestone"):
		terms.fail("Choose a service billing method.")
	periods, units = {}, {}
	for row in terms.rows(raw.get("schedule")):
		start, end = terms.iso_date(row.get("start")), terms.iso_date(row.get("end"))
		key = terms.plain(row.get("reference"), required=True, limit=80).upper()
		qty = terms.number(row.get("qty"), "qty", positive=True)
		if (
			not start
			or not end
			or not signed["start"] <= start <= end <= signed["end"]
			or key in periods
			or any(a <= end and start <= b for a, b in periods.values())
			or (basis == "milestone" and qty != 1)
			or (basis == "visit" and not qty.is_integer())
		):
			terms.fail("Check the service references, dates and units. Periods cannot overlap.")
		periods[key] = [start, end]
		units[key] = qty
	if sum(_amount(value) for value in units.values()) != _amount(count):
		terms.fail("The scheduled quantity must equal the requested quantity.")
	return periods, units, None


def _quantity(plan):
	return (
		sum(_amount(value) for value in plan.get("units", {}).values())
		if plan.get("units")
		else len(plan["months"])
	)


def validate_period(plan, key, qty, as_of):
	if not period_started(plan, key, as_of) or qty != plan.get("units", {}).get(key, 1):
		terms.fail("Choose a started service period and its exact approved quantity.")


def contract_plan(doc, state, values, raw):
	if isinstance(raw, str):
		raw = frappe.parse_json(raw)
	if (
		not isinstance(raw, dict)
		or not state.get("service")
		or values["currency"] != doc.currency
		or raw.get("verified") not in (1, "1")
		or values.get("unit_extra")
	):
		terms.fail("Check the original service contract and its currency.")
	signed = _signed(
		terms.plain(raw.get("contract"), required=True), values["supplier"], doc.company, doc.currency
	)
	folio = terms.plain(raw.get("folio"), required=True)
	line = terms.plain(raw.get("line"), required=True)
	if not re.fullmatch(r"[0-9]{10,40}", folio) or not re.fullmatch(r"[1-9][0-9]{0,5}", line):
		terms.fail("Enter the original DingTalk approval number and contract line number.")
	count = terms.number(state["lines"][0]["qty"], "qty", positive=True)
	basis = raw.get("basis", "calendar")
	periods, units, interval = _schedule(signed, raw, count, basis)
	acceptance = terms.plain(
		raw.get("acceptance") or state["lines"][0].get("specification"), required=True, limit=7500
	)
	advance = terms.number(raw.get("advance") or 0, "advance")
	if _amount(advance) > _amount(values["rate"]) * _amount(count):
		terms.fail("The advance exceeds the approved amount.")
	payment_terms = terms.plain(raw.get("payment_terms"), required=True, limit=500)
	cap = terms.number(raw.get("cap"), "limit", positive=True)
	prior = terms.number(raw.get("prior"), "prior")
	precision = frappe.get_precision("Purchase Order", "net_total", currency=doc.currency)
	if any(
		_amount(v) != round(_amount(v), precision)
		for v in (
			prior,
			cap,
			advance,
			values["rate"],
			*(_amount(q) * _amount(values["rate"]) for q in units.values()),
		)
	):
		terms.fail("Enter amounts at the precision of the contract currency.")
	proof = evidence.verify(folio, doc.company, doc.currency, raw.get("original"), read_content=True)
	plan = {
		**signed,
		"folio": folio,
		"line": line,
		"months": list(periods),
		"cap": cap,
		"prior": prior,
		"units": units,
		"acceptance": acceptance,
		"advance": advance,
		"original": proof,
		"basis": basis,
		"interval": interval,
		"periods": periods,
		"payment_terms": payment_terms,
		"company": doc.company,
		"beneficiary": doc.beneficiary_company,
		"currency": doc.currency,
		"rate": values["rate"],
		"supplier": values["supplier"],
		"verified_by": frappe.session.user,
	}
	plan["remaining_after"] = _check_capacity(plan)
	return plan


def _check_capacity(plan, order=None):
	# The native Contract row is already locked. Count awarded drafts as commitments too.
	used = _amount(plan["prior"])
	rows = frappe.db.sql(
		"""
		SELECT req.payload, link.purchase_order
		FROM `tabDLP Sourcing Order` link
		JOIN `tabDLP Sourcing Request` req ON req.name = link.parent
		JOIN `tabPurchase Order` po ON po.name = link.purchase_order
		WHERE (link.service_contract = %s OR link.service_original_sha256 = %s) AND po.docstatus < 2
		FOR UPDATE
	""",
		(plan["contract"], plan["original"]["sha256"]),
		as_dict=True,
	)
	for row in rows:
		if row.purchase_order == order:
			continue
		other = selected(json.loads(row.payload))
		if not other or any(
			other[k] != plan[k]
			for k in (
				"contract",
				"folio",
				"company",
				"supplier",
				"currency",
				"start",
				"end",
				"cap",
				"prior",
				"terms_hash",
				"original",
			)
		):
			terms.fail("The original contract or its registered limits differ.")
		if other["line"] == plan["line"]:
			if any(
				other.get(k) != plan.get(k)
				for k in ("beneficiary", "rate", "basis", "interval", "payment_terms", "acceptance")
			):
				terms.fail("The original contract or its registered limits differ.")
			if set(other["months"]).intersection(plan["months"]) or any(
				a <= d and c <= b for a, b in other["periods"].values() for c, d in plan["periods"].values()
			):
				terms.fail("This contract line already covers a selected month.")
		used += _amount(other["rate"]) * _quantity(other)
	remaining = _amount(plan["cap"]) - used - _amount(plan["rate"]) * _quantity(plan)
	if remaining < 0:
		terms.fail("The contract limit would be exceeded.")
	return float(remaining)


def selected(state):
	rows = (state.get("submission") or {}).get("snapshot", {}).get("rows") or []
	return rows[0].get("monthly") if len(rows) == 1 else None


def validate_plan(doc, state, *, order=None):
	plan = selected(state)
	if not plan:
		return {}
	signed = _signed(
		plan["contract"], plan["supplier"], doc.company, doc.currency, check_permission=not order
	)
	row = state["submission"]["snapshot"]["rows"][0]
	if (
		not state.get("service")
		or any(plan[k] != value for k, value in signed.items())
		or (doc.company, doc.beneficiary_company, doc.currency)
		!= (plan["company"], plan["beneficiary"], plan["currency"])
		or str(doc.due_date) > plan["end"]
		or any(row[k] != plan[k] for k in ("supplier", "currency", "rate"))
		or _amount(row["qty"]) != _quantity(plan)
	):
		terms.fail("The contract terms changed. Check the original again.")
	proof = plan.get("original") or {}
	if not proof or evidence.verify(plan["folio"], doc.company, doc.currency, proof["version"]) != proof:
		terms.fail(evidence.CHANGED)
	remaining = _check_capacity(plan, order)
	if not order and remaining != plan["remaining_after"]:
		terms.fail("The available contract balance changed. Review the price again.")
	return {
		"service_contract": plan["contract"],
		"service_folio": plan["folio"],
		"service_original_sha256": proof["sha256"],
	}


def advance_limit(order):
	if not frappe.db.exists("DocType", "DLP Sourcing Order") or not frappe.get_meta(
		"DLP Sourcing Order"
	).has_field("service_contract"):
		return None
	payload = frappe.db.sql(
		"""
		SELECT req.payload FROM `tabDLP Sourcing Order` link
		JOIN `tabDLP Sourcing Request` req ON req.name = link.parent
		WHERE link.purchase_order = %s AND (NULLIF(link.service_contract, '') IS NOT NULL
			OR JSON_CONTAINS_PATH(req.payload, 'one', '$.freight_bill'))
	""",
		order,
	)
	state = json.loads(payload[0][0]) if payload else {}
	if bill := state.get("freight_bill"):
		return _amount(bill["advance"])
	plan = selected(state)
	if plan and "advance" in plan:
		return _amount(plan["advance"])


def open_months(order, plan):
	used = {
		r[0]
		for r in frappe.db.sql(
			"""
		SELECT pr.custom_service_month FROM `tabPurchase Receipt` pr
		JOIN `tabPurchase Receipt Item` item ON item.parent = pr.name
		WHERE item.purchase_order = %s AND pr.docstatus < 2
	""",
			order,
		)
	}
	return [m for m in plan["months"] if period_started(plan, m, today()) and m not in used]


def validate_settlement(doc, line, plan):
	# Native forms, workflows and Desk use the same server-side gate.
	if not plan:
		if doc.get("custom_service_month"):
			terms.fail("Select a monthly service contract.")
		return
	if (
		len(doc.items) != 1
		or doc.company != plan["company"]
		or doc.supplier != plan["supplier"]
		or doc.currency != plan["currency"]
		or _amount(line.rate) != _amount(plan["rate"])
		or _amount(line.net_amount) != _amount(plan["rate"]) * _amount(line.qty)
		or doc.get("update_stock")
	):
		terms.fail("Settle one service period at the approved rate.")
	if doc.doctype == "Purchase Receipt":
		month = doc.get("custom_service_month")
		validate_period(plan, month, line.qty, min(today(), str(doc.posting_date)))
		frappe.db.get_value("Purchase Order", line.purchase_order, "name", for_update=True)
		existing = frappe.db.sql(
			"""
			SELECT pr.name FROM `tabPurchase Receipt` pr
			JOIN `tabPurchase Receipt Item` item ON item.parent = pr.name
			WHERE item.purchase_order = %s AND pr.custom_service_month = %s
			AND pr.docstatus < 2 AND pr.name != %s FOR UPDATE
		""",
			(line.purchase_order, month, doc.name),
		)
	else:
		month = frappe.db.get_value(
			"Purchase Receipt", line.purchase_receipt, "custom_service_month", for_update=True
		)
		validate_period(plan, month, line.qty, min(today(), str(doc.posting_date)))
		existing = frappe.db.sql(
			"""
			SELECT name FROM `tabPurchase Invoice Item`
			WHERE pr_detail = %s AND docstatus < 2 AND parent != %s FOR UPDATE
		""",
			(line.pr_detail, doc.name),
		)
	if existing:
		terms.fail("This period already has an acceptance or invoice.")
