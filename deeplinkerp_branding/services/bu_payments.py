"""After-receipt payment requests, tied to one native invoice, not to the BU directory's old company."""

import json

import frappe
from frappe.utils import now, today

from . import bu_directory
from . import bu_vouchers as vouchers
from . import procurement_demand_approval as demand
from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from .operation_orders import order_payer
from .operations import _allow, _bank_rule, _can_review, _check, _date, _string, _usable
from .procurement_agency import cents
from .purchase_payment_service import invoice_balance
from .purchase_repost_boundary import procurement_entry


def permitted(doc, state, scope):
	return bool(
		state.get("unit")
		and doc.status == "Ordered"
		and (
			(scope.finance and doc.company in scope.companies.values())
			or (routes.buyer() and rec.visible(doc))
			or demand.group_reviewer()
			or any(
				p["code"] in scope.grants["approval"]
				for p in state.get("bu_pay", {}).values()
				if p["status"] == "authorize"
			)
		)
	)


def actions(doc, pay, scope):
	user, status = scope.user, pay.get("status", "new")
	company = doc.company
	finance = scope.finance and company in scope.companies.values()
	if status in ("new", "returned"):
		if routes.buyer() and rec.visible(doc) and rec.can_write() and (not pay or user == pay["applicant"]):
			return ["request"]
	elif status == "purpose" and demand.group_reviewer() and user != pay["applicant"]:
		return ["approve_use", "return"]
	elif status == "finance" and finance and user != pay["applicant"]:
		return ["arrange", "return"]
	elif status == "authorize":
		if (
			pay["code"] in scope.grants["approval"]
			and user not in (pay["applicant"], pay["reviewer"])
			and _can_review(user, pay["code"])
		):
			return ["approve", "return"]
	elif status in ("ready", "draft") and finance and pay["code"] in scope.companies:
		valid = user != pay["approver"] and user != pay["applicant"]
		if status == "ready" and valid:
			return ["draft", "return"]
		if (
			status == "draft"
			and valid
			and pay["code"] in scope.grants["cashier"]
			and (not pay.get("registrar") or user in (pay["registrar"], "Administrator"))
		):
			return ["post"]
	return []


def invoices(po):
	from .bu_delivery import cross_rows

	links = {
		r.name
		for r in frappe.get_all(
			"Purchase Receipt Item", filters={"docstatus": 1, "purchase_order": po.name}, fields=["name"]
		)
	}
	links.update(r.name for r in cross_rows(purchase_order=[po.name]))
	filters = [["purchase_order", "=", po.name]]
	if links:
		filters.append(["pr_detail", "in", list(links)])
	return sorted(
		set(
			frappe.get_all(
				"Purchase Invoice Item", filters={"docstatus": 1}, or_filters=filters, pluck="parent"
			)
		)
	)


def payable(pi, po):
	from .bu_delivery import covered

	if (
		pi.docstatus != 1
		or po.docstatus != 1
		or pi.is_return
		or pi.is_paid
		or pi.update_stock
		or (pi.supplier, pi.currency) != (po.supplier, po.currency)
		or not pi.items
		or pi.outstanding_amount <= 0
		or not covered(pi, po)
	):
		return 0
	if invoice_balance(pi)["currency"] != po.currency:
		if not pi.conversion_rate or pi.outstanding_amount != invoice_balance(pi)["total"]:
			return 0
		return cents(pi.grand_total if pi.disable_rounded_total or not pi.rounded_total else pi.rounded_total)
	return cents(pi.outstanding_amount)


def registrars(pay, pi, scope):
	from .operations import FINANCE

	candidates = scope.members["cashier"][pay["code"]] - {pay["applicant"], pay["approver"]}
	return {
		u: frappe.get_cached_value("User", u, "full_name") or u
		for u in sorted(candidates)
		if _can_review(u, pay["code"])
		and routes.scope_allows(pi.company, u)
		and (u == "Administrator" or FINANCE.intersection(frappe.get_roles(u)))
		and frappe.has_permission(
			"Journal Entry" if pi.company != pay["payer"] else "Payment Entry", "submit", user=u
		)
	}


def describe(doc, state, po, pi, scope, detail=False):
	pay = state.get("bu_pay", {}).get(pi.name, {})
	can = actions(doc, pay, scope)
	amount = payable(pi, po)
	item = dict(
		invoice=pi.name,
		amount=pay.get("amount", amount),
		company=pi.company,
		remaining=amount or cents(pi.outstanding_amount),
		balance_currency=pi.currency if amount else invoice_balance(pi)["currency"],
		status=pay.get("status", "new"),
		version=pay.get("version", 0),
		actions=can,
		due=pay.get("due"),
		note=pay.get("note"),
		reason=pay.get("reason"),
	)
	if not amount or amount != item["amount"]:
		item["actions"] = [k for k in can if k == "return"]
		item["blocked"] = item["status"] != "paid"
	oa = next((o for o in doc.orders if o.purchase_order == po.name), None)
	if item["status"] != "paid" and (not oa or oa.approval_state != "Approved" or not oa.instance_id):
		item["actions"] = [k for k in can if k == "return"]
		item["awaiting_oa"] = True
	if pi.supplier != po.supplier or pi.currency != po.currency:
		item["mismatch"] = True
	if item["status"] in ("ready", "draft") and frappe.conf.get("procurement_settlement_start"):
		from .procurement_contracts import missing

		if missing([po.name]):
			item.update(missing_contract=True, actions=[k for k in can if k == "return"])
	if "draft" in item["actions"]:
		item["registrars"] = registrars(pay, pi, scope)
	if (
		scope.finance
		and doc.company in scope.companies.values()
		and pay.get("payer") in scope.companies.values()
	) or "approve" in can:
		item.update(
			payer=pay.get("payer"),
			bank=pay.get("bank"),
			ar=pay.get("ar"),
			ap=pay.get("ap"),
			registrar=frappe.get_cached_value("User", pay["registrar"], "full_name")
			if pay.get("registrar")
			else None,
			vouchers=pay.get("vouchers", []),
			reference=pay.get("reference"),
			fx=pay.get("fx"),
		)
		if pay.get("status") == "paid" and scope.finance:
			item["posted"] = vouchers.posted(pay)
			rows = vouchers.movements(pay)
			item["matched"] = sum(r["amount"] for r in rows)
			item["transactions"] = [
				r for r in rows if frappe.has_permission("Bank Transaction", "read", doc=r["name"])
			]
			remaining = pay.get("fx", {}).get("bank_amount", item["amount"]) - item["matched"]
			if (
				item["posted"]
				and remaining > 0
				and pay["code"] in scope.grants["cashier"]
				and (not pay.get("registrar") or scope.user in (pay["registrar"], "Administrator"))
				and frappe.has_permission("Bank Transaction", "write")
			):
				item["actions"].append("match")
				if detail and vouchers.delegated(pay, scope):
					item["withdrawals"] = vouchers.withdrawals(pay, pi.currency, remaining)
	return item


def _arrange(pay, pi, data, scope):
	code = _string(data.get("code"))
	_allow(code in scope.companies)
	company = scope.companies[code]
	pay.update(payer=company, code=code, reviewer=scope.user, bank=_string(data.get("bank"), 140))
	cur = pi.currency
	if company != pi.company:
		account = frappe.db.get_value("Bank Account", pay["bank"], "account")
		_check(account)
		cur = frappe.get_cached_value("Account", account, "account_currency")
	pay["account"] = vouchers.bank(company, pay["bank"], cur)
	if company != pi.company:
		fx = pay["fx"] = vouchers.conversion(pi, pay, data)
		pay["ap"] = vouchers.clearing(pi.company, _string(data.get("ap"), 140), "Liability", fx["bill"])
		pay["ar"] = vouchers.clearing(company, _string(data.get("ar"), 140), "Asset", fx["payer"])
	approvers = {
		u for u in scope.members["approval"][code] - {scope.user, pay["applicant"]} if _can_review(u, code)
	}
	_check(
		approvers,
		"请在运营授权配置独立的付款公司审批人",
		"Asigna un aprobador independiente en Accesos de Operaciones",
	)
	cashiers = scope.members["cashier"][code] - {pay["applicant"]}
	_check(
		any(
			u != a and _can_review(u, code) and routes.scope_allows(pi.company, u)
			for a in approvers
			for u in cashiers
		),
		"缺少有两方权限的独立出纳，请检查运营授权",
		"Falta un cajero independiente autorizado en ambas empresas",
	)
	pay.update(status="authorize")


def resolve(order, lock=False):
	key = frappe.db.get_value(rec.ORDER_LINK, {"purchase_order": order}, "parent")
	_allow(key)
	doc = rec.request_doc(key, lock=lock)
	state = json.loads(doc.payload)
	scope = bu_directory.access()
	_allow(permitted(doc, state, scope) and any(o.purchase_order == order for o in doc.orders))
	po = frappe.get_doc("Purchase Order", order, for_update=lock)
	_check(po.company == doc.company and po.docstatus == 1)
	return doc, state, po, scope


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def act(order: str, invoice: str, action: str, version: int, data: dict | str):
	doc, state, po, scope = resolve(order, True)
	data = frappe.parse_json(data)
	_check(isinstance(data, dict) and invoice in invoices(po))
	pi = frappe.get_doc("Purchase Invoice", invoice, for_update=True)
	if action in ("arrange", "draft", "post", "match"):
		_allow(pi.company in scope.companies.values() and routes.scope_allows(pi.company))
	label = describe(doc, state, po, pi, scope)
	_check(
		not label.get("awaiting_oa") or action == "return",
		"请先取得钉钉付款审批",
		"Primero obtén la aprobación de pago en DingTalk",
	)
	_allow(action in label["actions"])
	_check(label["version"] == version, "申请已更新，请刷新", "La solicitud cambió. Actualiza la vista")
	pay = state.setdefault("bu_pay", {}).setdefault(invoice, {})
	user = scope.user
	if action in ("arrange", "draft", "post"):
		unit = order_payer(state) or state["unit"]
		bank = _string(data.get("bank"), 140) if action == "arrange" else pay["bank"]
		_check(
			pay.get("bu", unit) == unit and _usable(scope, _bank_rule(scope, bank), unit),
			"请核对付款 BU 和银行账户",
			"Revisa la unidad pagadora y la cuenta bancaria",
		)
	if action == "request":
		from .operation_orders import guard_native

		guard_native([order])
		if pay:
			state.setdefault("bu_returns", []).append(dict(invoice=invoice, **pay))
			pay.clear()
		pay.update(
			order=order,
			applicant=user,
			status="purpose",
			due=_date(data.get("due")).isoformat(),
			note=_string(data.get("note"), 500),
			amount=label["amount"],
		)
	elif action == "approve_use":
		pay.update(status="finance", purpose_by=user)
	elif action == "return":
		pay.update(status="returned", reason=_string(data.get("reason"), 500))
	elif action == "arrange":
		_arrange(pay, pi, data, scope)
		pay["bu"] = unit
	elif action == "approve":
		pay.update(status="ready", approver=user)
	elif action in ("draft", "post"):
		from .procurement_contracts import missing

		missing([po.name], enforce=True)
		_check(
			scope.companies[pay["code"]] == pay["payer"]
			and vouchers.bank(pay["payer"], pay["bank"], pay.get("fx", {}).get("bank_currency", pi.currency))
			== pay["account"]
		)
		if action == "draft":
			date = _date(data.get("date"))
			_check(str(date) <= today() and str(date) >= str(pi.posting_date))
			pay.update(reference=_string(data.get("reference")), date=str(date))
			pay.update(vouchers=vouchers.draft(pi, pay, pay["reference"], str(date)), status="draft")
			if clerk := data.get("registrar"):
				_allow(isinstance(clerk, str) and clerk in label.get("registrars", {}))
				vouchers.handoff(pi, pay, clerk)
				pay["registrar"] = clerk
		else:
			vouchers.post(pay)
			_check(cents(frappe.db.get_value("Purchase Invoice", invoice, "outstanding_amount")) == 0)
			pay.update(status="paid", cashier=user)
	elif action == "match":
		vouchers.match(pay, data.get("transaction"), pi.currency, scope)
	pay.update(version=version + 1, modified=now())
	rec.persist(doc, state, "bu_payment_" + action, order=order, invoice=invoice, version=version + 1)
	return pay["status"]
