"""Reserve external PO principal once, across Operations and native purchasing."""

import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

import frappe

from . import operations as op
from . import procurement_sourcing_record as rec
from . import purchase_payment_service as payments
from .bu_procurement import demand_unit
from .procurement_agency import CENTER, cents, fee

PO = "Purchase Order"
SHEET = "operations:purchase"


def _reservations(lock=False, skip="", *, include_vouchers=False):
	table = frappe.qb.DocType(op.SOURCE)
	query = frappe.qb.from_(table).select(
		table.name, table.source_system, table.source_json, table.source_version
	)
	query = query.where(
		(table.source_system == op.ORIGIN) & (table.source_sheet == SHEET) & (table.name != skip)
	)
	result = defaultdict(lambda: dict(paid=0, pending=0))
	for row in (query.for_update() if lock else query).run(as_dict=True):
		request = op._open(row)
		if request.get("purchase_voucher") and not include_vouchers:
			# Already in PO/PI cash references. Never subtract a second time.
			if frappe.db.get_value("Payment Entry", request["purchase_voucher"], "docstatus") != 1:
				for item in request["orders"]:
					result[item["name"]]["reconcile"] = True
			continue
		for item in request["orders"]:
			result[item["name"]]["paid" if request["flow"] == "paid" else "pending"] += item["sum"]
	return result


def paid_orders(*, native=True):
	"""Registered amounts for the receipt and management views. Never post twice."""
	if getattr(frappe.local, "operation_principal", None) is None:
		frappe.local.operation_principal = {}
	cache = frappe.local.operation_principal
	if native not in cache:
		cache[native] = {
			name: r["paid"] for name, r in _reservations(include_vouchers=native).items() if r["paid"]
		}
	return cache[native]


def guard_native(orders, doc=None):
	"""Old payment paths must not spend a second time against an Operations request."""
	if not orders or not frappe.db.exists("DocType", op.SOURCE):
		return
	from .procurement_disbursement import registering

	if registering(doc, orders):
		return
	for name in sorted(orders):
		frappe.db.get_value(PO, name, "name", for_update=True)
	op._check(
		not set(orders).intersection(_reservations(True)),
		"该订单已有运营付款申请，请从原申请办理，避免重复付款。",
		"Hay una solicitud en Operaciones. Usa el registro original para evitar duplicar el pago.",
	)


def _source(po, lock):
	if not frappe.db.exists("DocType", rec.ORDER_LINK):
		return {}, ""
	row = frappe.db.get_value(
		rec.ORDER_LINK,
		{"purchase_order": po.name},
		["parent", "approval_key", "instance_id", "approval_state"],
		as_dict=True,
		for_update=lock,
	)
	if not row:
		return {}, ""
	state = json.loads(frappe.db.get_value(rec.REQUEST, row.parent, "payload", for_update=lock))
	if row.approval_key and (row.approval_state != "Approved" or not row.instance_id):
		return state, op._text("原采购单尚未完成付款审批", "Falta la aprobación de la orden")
	if any(
		v["order"] == po.name and v["status"] not in ("returned", "paid")
		for v in state.get("bu_pay", {}).values()
	):
		return state, op._text("已有 BU 采购付款申请", "Existe una solicitud de Compras BU")
	if state.get("freight") or state.get("freight_bill") or state.get("service"):
		return state, op._text("请从服务采购原单结算", "Liquida desde la orden de servicios")
	return state, ""


def _balance(po, lock, *, position=None):
	# A paid invoice can include an advance already counted on the PO. Use cash references once.
	from .agency_evidence import cash, receipt_bills

	names = set(
		frappe.get_all(
			"Purchase Invoice Item", filters={"purchase_order": po.name, "docstatus": 1}, pluck="parent"
		)
	)
	links = frappe.get_all(
		"Purchase Receipt Item",
		filters={"purchase_order": po.name, "docstatus": 1},
		fields=["parent", "name"],
	)
	if frappe.db.exists("DocType", "DLP Shipment Receipt"):
		from .bu_delivery import cross_rows

		links.extend(cross_rows(purchase_order=[po.name]))
	names.update(receipt_bills({r.parent for r in links}, {r.name for r in links}, submitted=True))
	refs = {PO: [po.name]}
	if names:
		refs["Purchase Invoice"] = sorted(names)
	posted = bool(names)
	for typ, ids in refs.items():
		for table, ref, key in (
			("Payment Entry Reference", "reference_doctype", "reference_name"),
			("Journal Entry Account", "reference_type", "reference_name"),
		):
			entry = frappe.qb.DocType(table)
			query = (
				frappe.qb.from_(entry)
				.select(entry.docstatus)
				.where((entry[ref] == typ) & entry[key].isin(ids) & (entry.docstatus < 2))
			)
			hits = [r[0] for r in (query.for_update() if lock else query).run()]
			if 0 in hits:
				return 0, op._text("已有付款或凭证草稿", "Existe un pago o póliza en borrador")
			posted = posted or bool(hits)
	if position:
		return cents((not po.disable_rounded_total and po.rounded_total) or po.grand_total) - cents(
			position["summary"]["remaining"]
		), ""
	if not posted and not po.advance_paid:
		return 0, ""
	invoices = []
	paid = cash(po, [], invoices)
	if names.difference(r["name"] for r in invoices) or (
		po.advance_paid and po.party_account_currency not in (None, "", po.currency)
	):
		return 0, op._text(
			"请从采购应付核实跨单或跨币种付款", "Verifica las facturas o divisas en Cuentas por pagar"
		)
	return max(paid, cents(po.advance_paid or 0)), ""


def order_payer(state):
	return CENTER if state.get("agency") else (state.get("allocation") or {}).get("unit") or ""


def _terms(po, state, order_unit=""):
	agency = state.get("agency") or {}
	unit = demand_unit(state) or agency.get("unit") or order_unit
	payer = order_payer(state)
	if unit:
		op._check(unit in op.UNITS)
	if not agency:
		return unit, payer, 0, 0, []
	quote = agency.get("quote") or {}
	op._check(quote.get("status") == "Confirmed", "请先确认内部报价", "Confirma la cotización interna")
	detail, spread, base = [], 0, 0
	for row in po.items:
		rates = {
			Decimal(str(r["rate"]))
			for r in quote["lines"]
			if r["item_code"] == row.item_code and r["currency"] == po.currency and r["uom"] == row.uom
		}
		op._check(len(rates) == 1, "采购单与确认报价明细不一致", "La cotización no corresponde a la orden")
		inside = rates.pop()
		qty, actual = (
			Decimal(str(row.qty)),
			Decimal(str(row.net_rate if row.net_rate is not None else row.rate)),
		)
		base += cents(actual * qty)
		spread += cents((inside - actual) * qty)
		detail.append(dict(item=row.item_code, qty=str(qty), inside=str(inside), actual=str(actual)))
	return unit, payer, fee(base, quote["rate"]), spread, detail


def received_spread(po, state, accepted):
	"""Only settled Operations orders use the new spread. Never reprice historical orders."""
	if not accepted or not state.get("agency") or po.name not in paid_orders():
		return 0
	items = frappe.get_all(
		"Purchase Order Item",
		filters={"parent": po.name},
		fields=["name", "item_code", "uom", "net_rate", "rate", "qty"],
	)
	full = SimpleNamespace(currency=po.currency, items=items)
	terms = _terms(full, state)[4]
	return sum(
		cents((Decimal(term["inside"]) - Decimal(term["actual"])) * accepted.get(row.name, 0))
		for row, term in zip(items, terms, strict=True)
	)


def _suggest_advance(plan, total, paid, pending, limit):
	"""Suggest the remainder of the current instalment, in the PO's minor units."""
	deposit = fee(total, cents(plan.get("deposit", 0)))
	if paid < deposit:
		return min(limit, max(0, deposit - paid - pending))
	if plan["terms"] == "cash" and plan["due"] in ("order", "before_shipment", "shipment"):
		return limit
	return 0


def _trade_offer(po, plan, total, paid, pending):
	from .bu_procurement import trade_label
	from .procurement_payables import advance_balance

	balance = advance_balance(po)
	limit = (
		max(0, min(total - paid, cents(balance["outstanding"])) - pending)
		if balance["currency"] == po.currency
		else 0
	)
	return dict(
		label=trade_label(plan),
		available=limit,
		suggested=_suggest_advance(plan, total, paid, pending, limit),
	)


def _read(name, reserved, lock=False):
	from .procurement_project_control import KIND
	from .procurement_settlement import payment_basis

	po = frappe.get_doc(PO, name, for_update=lock)
	if not lock:
		po.check_permission("read")
	state, reason = _source(po, lock)
	if reserved.get("reconcile"):
		reason = op._text(
			"运营登记的付款凭证已变化，请先核对。", "Verifica la cancelación del pago de Operaciones."
		)
	if (
		po.docstatus != 1
		or po.status in ("Closed", "On Hold", "Cancelled")
		or po.is_subcontracted
		or po.get(KIND)
	):
		reason = op._text("请核对订单状态或从原业务办理", "Verifica la orden o usa el trámite de origen")
	if (
		po.get("custom_oa_logistics_code")
		or po.get("custom_latingo_source_pending")
		or po.get("custom_latingo_source_invalid")
	):
		reason = op._text("请从原业务办理", "Usa el trámite de origen")
	order_unit, credit = payment_basis(name, lock=lock)
	unit, payer, charge, spread, terms = _terms(po, state, order_unit)
	total = cents((not po.disable_rounded_total and po.rounded_total) or po.grand_total)
	from .procurement_payables import cashier_position

	position = cashier_position(po, lock=lock, credit=credit) if credit and not reason else None
	paid, problem = (0, "") if reason else _balance(po, lock, position=position)
	paid += reserved["paid"]
	pending = reserved["pending"]
	# Advice for the picker only. bind/targets recheck live balances under lock.
	extra = {"trade_order": True} if state.get("trade_payment") else {}
	if not lock and state.get("trade_payment") and not (reason or problem):
		extra["trade"] = _trade_offer(po, state["trade_payment"], total, paid, pending)
	return dict(
		name=name,
		supplier=po.supplier,
		supplier_name=po.supplier_name,
		company=po.company,
		cur=po.currency,
		**extra,
		item="、".join(dict.fromkeys(r.item_name or r.item_code for r in po.items)),
		unit=unit,
		bu=payer,
		total=total,
		paid=paid,
		pending=pending,
		available=max(0, total - paid - pending),
		fee=charge,
		spread=spread,
		terms=terms,
		legacy_agency=bool(state.get("agency") and not state.get("unit")),
		blocked=reason or problem,
		revision=str(po.modified),
	)


def _readable_fields():
	payments._require_fields(
		PO, {"supplier", "supplier_name", "company", "currency", "grand_total", "advance_paid", "items"}
	)
	payments._require_fields(
		"Purchase Order Item", {"item_code", "item_name", "rate", "qty", "net_rate", "uom"}, PO
	)


def _matches(filters, query):
	# Look up permitted orders before searching their lines. Paginate after filtering.
	parents = frappe.get_list(
		PO, filters=filters, fields=["name", "supplier", "supplier_name"], limit_page_length=0
	)
	if not parents:
		return []
	names = [r.name for r in parents]
	matches = {r.name for r in parents if any(query in (v or "").casefold() for v in r.values())}
	like = "%" + query + "%"
	matches.update(
		frappe.get_all(
			"Purchase Order Item",
			filters={"parent": ["in", names]},
			or_filters=[["item_name", "like", like], ["item_code", "like", like]],
			pluck="parent",
		)
	)
	if any(query in u.casefold() for u in op.UNITS) and frappe.db.exists("DocType", rec.ORDER_LINK):
		links = frappe.get_all(
			rec.ORDER_LINK, filters={"purchase_order": ["in", names]}, fields=["purchase_order", "parent"]
		)
		if links:
			requests = frappe.get_all(
				rec.REQUEST,
				filters={"name": ["in", list({r.parent for r in links})]},
				fields=["name", "payload"],
			)
			units = {}
			for req in requests:
				data = json.loads(req.payload)
				agency = data.get("agency") or {}
				units[req.name] = (demand_unit(data) or agency.get("unit") or "", order_payer(data))
			matches.update(
				r.purchase_order for r in links if any(query in u.casefold() for u in units.get(r.parent, ()))
			)
	return list(matches)


@frappe.whitelist(methods=["POST"])
def choices(search: str = "", offset: int = 0, operation: str = ""):
	scope = op._scope()
	op._allow(scope.companies and frappe.has_permission(PO, "read", throw=False))
	if operation:
		doc = op._record(operation)
		op._allow(doc.get("orders") and op.payment.can_correct(doc, scope))
	op._check(offset >= 0)
	_readable_fields()
	filters = {
		"company": ["in", list(scope.companies.values())],
		"docstatus": 1,
		"status": ["not in", ["On Hold", "Closed", "Cancelled"]],
	}
	query = op._string(search, 80, optional=True).casefold()
	if query:
		found = _matches(filters, query)
		if not found:
			return dict(items=[], next=None)
		filters["name"] = ["in", found]
	held = _reservations(skip=operation)
	items = []
	names = frappe.get_list(
		PO,
		filters=filters,
		pluck="name",
		order_by="transaction_date desc, name desc",
		limit_start=offset,
		limit_page_length=26,
	)
	for name in names[:25]:
		try:
			row = _read(name, held[name])
		except (frappe.PermissionError, frappe.ValidationError):
			frappe.clear_messages()
			items.append(
				dict(
					name=name,
					blocked=op._text("请从采购应付核实原单", "Revisa la orden en Cuentas por pagar"),
				)
			)
			continue
		items.append(row)
	return dict(items=items, next=offset + 25 if len(names) > 25 else None)


def _scale(value, amount, total):
	return int((Decimal(value) * amount / total).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def bind(doc, orders, scope, *, paying=False):
	op._check(
		isinstance(orders, list) and 1 <= len(orders) <= 25 and all(isinstance(r, dict) for r in orders)
	)
	if not paying:
		_readable_fields()
	names = sorted({op._string(r.get("name"), 140) for r in orders})
	op._check(len(names) == len(orders))
	for name in names:
		frappe.db.get_value(PO, name, "name", for_update=True)
	held = _reservations(True, doc["id"])
	rows, groups, modes = [], {}, set()
	for selected in orders:
		name = selected["name"]
		if not paying:
			op._allow(scope and frappe.has_permission(PO, "read", name, throw=False))
		row = _read(name, held[name], True)
		op._check(not row["blocked"], row["blocked"], row["blocked"])
		op._check(
			row["company"] == op.COMPANIES[doc["entity"]]
			and row["cur"] == doc["cur"]
			and row["supplier"] == doc["payee"]
			and row["revision"] == selected.get("revision")
			and (not row["bu"] or row["bu"] == doc["bu"]),
			"订单已变化或付款信息不一致，请重新选择",
			"La orden o los datos del pago cambiaron. Vuelve a elegir",
		)
		unit = row["unit"] or op._string(selected.get("unit"))
		op._check(
			unit in op.UNITS and unit == selected.get("unit"),
			"承担 BU 与采购订单不一致，请重新核对。",
			"La unidad responsable no coincide con la orden de compra. Revísala.",
		)
		amount = op._positive(selected.get("sum"))
		op._check(amount <= row["available"], "申请超过可付余额", "El importe supera el saldo disponible")
		if frappe.conf.get("procurement_settlement_start"):
			from .procurement_disbursement import targets

			modes.add(bool(targets(doc, name, amount, row["pending"])))
			op._check(len(modes) == 1, "新旧订单请分开办理。", "Separa las órdenes anteriores y nuevas.")
		group = groups.setdefault(unit, dict(bu=unit, sum=0, fee=0, spread=0))
		group["sum"] += amount
		start = row["paid"] + row["pending"]
		if paying:
			start = selected["start"]
		row.update(unit=unit, sum=amount, start=start)
		for key in ("fee", "spread"):
			value = row[key]
			row[key + "_part"] = _scale(value, start + amount, row["total"]) - _scale(
				value, start, row["total"]
			)
			group[key] += row[key + "_part"]
		rows.append(row)
	op._check(
		len({r["legacy_agency"] for r in rows}) == 1,
		"请分开申请历史委托结算订单",
		"Separa las órdenes históricas de intermediación",
	)
	doc["orders"] = rows
	doc["lines"] = [[9, doc["date"], row["name"], row["sum"]] for row in rows]
	doc["basis"] = ", ".join(names)
	return list(groups.values())


def verify(doc):
	from .procurement_group_payments import check_original

	updated = doc.copy()
	groups = bind(updated, doc["orders"], None, paying=True)
	from .operation_requests import _shares

	check = _shares(doc, groups)
	op._check(
		[(p["bu"], p["sum"], p["fee"], p["spread"]) for p in check]
		== [(p["bu"], p["sum"], p["fee"], p["spread"]) for p in doc["shares"]],
		"采购分摊已变化，请退回修改",
		"Cambió el reparto. Devuelve la solicitud",
	)
	for row in doc["orders"]:
		check_original(row["name"])
