"""Two views of the same documents. No ledger writes during reporting."""

import json

import frappe

from . import bu_directory
from . import bu_payments as pay
from . import bu_vouchers as vouchers
from . import procurement_sourcing_record as rec
from .operations import _allow, _bank_rule, _check, _positive, _string, _usable
from .procurement_agency import CENTER, cents, fee
from .purchase_repost_boundary import procurement_entry


def _orders(scope, currency=None):
	filters = {"source_type": "Manual", "status": "Ordered", "payload": ["like", '%"unit":%']}
	if currency:
		filters["company"] = ["in", list(scope.companies.values())]
	docs = {}
	for doc in frappe.get_all(
		rec.REQUEST,
		filters=filters,
		fields=[
			"name",
			"company",
			"group_request",
			"title",
			"status",
			"source_type",
			"beneficiary_company",
			"payload",
		],
	):
		state = json.loads(doc.payload)
		if pay.permitted(doc, state, scope):
			docs[doc.name] = (doc, state)
	if not docs:
		return
	for link in frappe.get_all(
		rec.ORDER_LINK,
		filters={"parent": ["in", list(docs)]},
		fields=["parent", "purchase_order", "approval_state", "instance_id"],
		order_by="creation desc",
	):
		doc, state = docs[link.parent]
		doc.orders = [link]
		po = frappe.db.get_value(
			"Purchase Order",
			link.purchase_order,
			["name", "company", "currency", "transaction_date", "docstatus", "net_total", "grand_total"],
			as_dict=True,
		)
		if (
			po
			and po.docstatus == 1
			and po.company == doc.company
			and (not currency or po.currency == currency)
		):
			yield doc, state, po


def _receipts(po):
	from .bu_delivery import balances

	return balances(po)[0]


def _amounts(state, po):
	from .bu_delivery import balances
	from .operation_orders import paid_orders, received_spread

	rows, accepted = balances(po)
	spread = received_spread(po, state, accepted)
	total = sum(r["amount"] for r in rows)
	quote = state.get("agency", {}).get("quote") or {}
	rate = quote.get("rate", 0)
	charge = fee(abs(total), rate) * (1 if total >= 0 else -1)
	payments = [
		dict(payer=p["payer"], amount=p["amount"], date=p["date"], unit=p.get("bu") or state["unit"])
		for p in state.get("bu_pay", {}).values()
		if p["order"] == po.name and vouchers.posted(p)
	]
	flows = state.get("service_settlements", {}).get(po.name, [])
	return dict(
		receipts=rows,
		received=total,
		rate=rate,
		fee=charge + spread,
		service=charge,
		spread=spread,
		operations_paid=paid_orders().get(po.name, 0),
		payments=payments,
		paid=sum(p["amount"] for p in payments) + paid_orders().get(po.name, 0),
		settled=sum(p["amount"] for p in flows if p.get("confirmed")),
	)


def postings(scope, cur):
	for doc, state, po in _orders(scope, cur):
		values = _amounts(state, po)
		if not values["receipts"] and not values["paid"]:
			continue
		entry = dict(
			id=po.name,
			ref=doc.group_request,
			type="trade",
			kind="purchase",
			state="posted",
			unit=state["unit"],
			cur=cur,
			version=1,
			note=doc.title,
			service_purchase=bool(state.get("service")),
		)
		yield dict(**entry, payer=po.company, date=str(po.transaction_date), **values)
		for p in values["payments"]:
			yield dict(entry, unit=p["unit"], payer=p["payer"], date=p["date"], movement=p["amount"])


def entries(d):
	if "movement" in d:
		for target in (d["unit"], "group"):
			yield target, dict(bank=-d["movement"]), None, d["payer"]
		return
	total, cost, paid = d["received"], d["fee"], d["settled"]
	if d.get("service_purchase"):
		# Non-stock acceptance is an expense of the requesting BU, never a goods receipt.
		for target in (d["unit"], "group"):
			yield target, dict(expense=total), None, d["payer"]
		return
	values = dict(inventory=total)
	if cost or paid:
		yield CENTER, dict(income=cost, ar=cost - paid, inner=paid), None, d["payer"]
		values.update(expense=cost, ap=cost - paid, inner=-paid)
	yield d["unit"], values, None, d["payer"]
	yield "group", dict(inventory=total), None, d["payer"]


def _journal(links, scope):
	if not links or not frappe.has_permission("GL Entry", "read"):
		return []
	rows = []
	for doctype, name in dict.fromkeys(links):
		if not frappe.has_permission(doctype, "read", doc=name):
			continue
		rows.extend(
			frappe.get_list(
				"GL Entry",
				filters={
					"voucher_type": doctype,
					"voucher_no": name,
					"is_cancelled": 0,
					"company": ["in", list(scope.companies.values())],
				},
				fields=[
					"voucher_type",
					"voucher_no",
					"company",
					"account",
					"account_currency",
					"debit_in_account_currency",
					"credit_in_account_currency",
				],
				limit_page_length=0,
			)
		)
	return rows


def _view(doc, state, po, scope, detail):
	full = scope.finance and po.company in scope.companies.values()
	buyer = pay.routes.buyer() and rec.visible(doc)
	values = _amounts(state, po)
	values.pop("payments")
	links = [("Purchase Receipt", r["name"]) for r in values["receipts"]]
	rows = []
	for name in pay.invoices(po):
		pi = frappe.get_doc("Purchase Invoice", name)
		if pi.company != po.company and not (
			pay.routes.scope_allows(pi.company) or pay.demand.group_reviewer()
		):
			continue
		item = pay.describe(doc, state, po, pi, scope, detail=detail)
		if not full and not buyer and not item["actions"]:
			continue
		if not full and not buyer:
			item.pop("vouchers", None)
		item.update(
			total=cents(
				pi.grand_total if pi.disable_rounded_total or not pi.rounded_total else pi.rounded_total
			),
			currency=pi.currency,
			net=cents(pi.net_total),
			tax=cents(pi.total_taxes_and_charges),
		)
		rows.append(item)
		if full:
			links.append(("Purchase Invoice", name))
			links.extend((v["doctype"], v["name"]) for v in item.get("vouchers", []))
	if not (full or buyer or rows):
		return
	if not (full or buyer):
		values = {}
	if full and detail:
		values["settlements"] = state.get("service_settlements", {}).get(po.name, [])
	return dict(
		order=po.name,
		request=doc.name,
		ref=doc.group_request,
		title=doc.title,
		unit=state["unit"],
		company=po.company,
		currency=po.currency,
		net=cents(po.net_total),
		gross=cents(po.grand_total),
		invoices=rows,
		journal=_journal(links, scope) if full and detail else [],
		finance=full,
		**values,
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def settle(order: str, version: int, action: str, due: int, ref: str = "", amount: int = 0):
	from frappe.utils import now

	doc, state, po, scope = pay.resolve(order, True)
	_allow(scope.finance and po.company in scope.companies.values() and state.get("agency"))
	flows = state.setdefault("service_settlements", {}).setdefault(order, [])
	values = _amounts(state, po)
	pending = next((p for p in flows if not p.get("confirmed") and not p.get("declined")), None)
	_check(
		len(flows) == version
		and action in ("register", "confirm", "decline")
		and (action == "decline" or due == values["fee"] - values["settled"] != 0),
		"结算已变化，请刷新",
		"La liquidación cambió. Actualiza la vista.",
	)
	if action == "register":
		ref = _string(ref, 100)
		_check(
			not pending and not any(p["ref"].casefold() == ref.casefold() for p in flows),
			"有未确认记录或单号重复",
			"Hay un registro pendiente o un folio duplicado",
		)
		value = _positive(amount, abs(due)) * (1 if due > 0 else -1)
		flows.append(dict(ref=ref, by=scope.user, date=now(), amount=value))
	else:
		_allow(pending and pending["by"] != scope.user)
		if action == "confirm":
			_check(0 < pending["amount"] <= due or due <= pending["amount"] < 0)
			pending.update(confirmed=scope.user, confirmed_at=now())
		else:
			pending.update(declined=scope.user, reason=_string(ref, 200))
	rec.persist(doc, state, "bu_fee_" + action, order=order, version=version, ref=ref)
	return True


@frappe.whitelist(methods=["POST"])
def view(order: str = ""):
	scope = bu_directory.access()
	if order:
		doc, state, po, scope = pay.resolve(order)
		row = _view(doc, state, po, scope, True)
		_allow(row)
		rows = [row]
	else:
		rows = [row for doc, state, po in _orders(scope) if (row := _view(doc, state, po, scope, False))]
	companies = scope.companies if scope.finance else {}
	return dict(
		rows=rows,
		companies=companies,
		user=scope.user,
		currencies={c: frappe.get_cached_value("Company", c, "default_currency") for c in companies.values()},
		accounts=bank_options(scope, pay.order_payer(state) or state["unit"]) if order and companies else [],
	)


def settlement_rows(scope, company):
	if not scope.finance:
		return
	for doc, state, po in _orders(scope):
		code = next((k for k, v in scope.companies.items() if v == po.company), None)
		if not code or (company and company != code) or not state.get("agency"):
			continue
		values = _amounts(state, po)
		if not (values["fee"] or values["settled"]):
			continue
		flows = state.get("service_settlements", {}).get(po.name, [])
		pending = any(not s.get("confirmed") and not s.get("declined") for s in flows)
		yield dict(
			id=po.name,
			ref=doc.group_request or po.name,
			payer=code,
			kind="purchase",
			type="trade",
			state="posted",
			a=CENTER,
			b=state["unit"],
			date=str(po.transaction_date),
			cur=po.currency,
			note=doc.title,
			total=values["fee"],
			parts=[dict(co=code, amount=values["fee"], paid=values["settled"], pending=pending)],
		)


def bank_options(scope, unit):
	companies = scope.companies
	if not companies or not frappe.has_permission("Bank Account", "read"):
		return []
	banks = frappe.get_list(
		"Bank Account",
		filters=dict(company=["in", list(companies.values())], disabled=0, is_company_account=1),
		fields=["name", "company", "account"],
		limit_page_length=0,
	)
	result = []
	for b in banks:
		if not b.account or not frappe.has_permission("Account", "read", doc=b.account):
			continue
		rule = _bank_rule(scope, b.name)
		if _usable(scope, rule, unit):
			result.append(
				dict(
					name=b.name,
					company=b.company,
					currency=frappe.get_cached_value("Account", b.account, "account_currency"),
					preferred=unit in rule.get("preferred", ()),
					shared=bool(rule.get("shared")),
					review=bool(rule.get("review")),
				)
			)
	return sorted(result, key=lambda r: (r["review"], not r["preferred"], not r["shared"]))


@frappe.whitelist(methods=["POST"])
def related(kind: str, name: str, summary: int = 0):
	"""Only expose linked orders for a readable native document, never the raw request."""
	from .bu_delivery import cross_rows

	_check(
		kind
		in (
			"Purchase Order",
			"Purchase Invoice",
			"Purchase Receipt",
			"Payment Entry",
			"Journal Entry",
			"Bank Transaction",
		)
	)
	if not frappe.has_permission(kind, "read", doc=name):
		return []
	scope = bu_directory.access()
	if not scope.finance and not pay.routes.buyer():
		return []
	if kind == "Bank Transaction":
		items = frappe.get_all(
			"Bank Transaction Payments",
			filters={"parent": name, "docstatus": 1},
			fields=["payment_document", "payment_entry"],
		)
		return sorted(
			{
				o
				for r in items
				if r.payment_document in ("Journal Entry", "Payment Entry")
				for o in related(r.payment_document, r.payment_entry)
			}
		)
	if kind == "Purchase Order":
		orders = {name} | {r.purchase_order for r in cross_rows(local_order=[name])}
	elif kind in ("Purchase Invoice", "Purchase Receipt"):
		orders = set(
			frappe.get_all(kind + " Item", filters={"parent": name, "docstatus": 1}, pluck="purchase_order")
		)
		receipts = (
			[name]
			if kind == "Purchase Receipt"
			else frappe.get_all(
				"Purchase Invoice Item", filters={"parent": name, "docstatus": 1}, pluck="purchase_receipt"
			)
		)
		orders.update(r.purchase_order for r in cross_rows(receipts=[n for n in receipts if n]))
	else:
		orders = set()
		for raw in frappe.get_all(
			rec.REQUEST,
			filters={"status": "Ordered", "payload": ["like", '%"vouchers":%' + name + "%"]},
			pluck="payload",
		):
			for p in json.loads(raw).get("bu_pay", {}).values():
				if any(v["name"] == name and v["doctype"] == kind for v in p.get("vouchers", [])):
					orders.add(p["order"])
	if not orders:
		return []
	found = [
		po.name
		for doc, state, po in _orders(scope)
		if po.name in orders
		and (
			(scope.finance and po.company in scope.companies.values())
			or (pay.routes.buyer() and rec.visible(doc))
		)
	]
	if summary and kind == "Purchase Order" and name in found:
		from .bu_delivery import balances

		po = frappe.get_doc(kind, name)
		receipts, qty = balances(po)
		if any(r.get("shipment") for r in receipts):
			return dict(
				orders=found,
				lines=[
					dict(item=r.item_code, uom=r.uom, ordered=r.qty, received=float(qty.get(r.name, 0)))
					for r in po.items
				],
			)
	return found
