"""Product leads submit their own work; Purchasing alone reviews it and creates the PO."""

import hashlib

import frappe

from . import procurement_group_routes as routes
from .maquila_catalog import require
from .procurement_subcontract import FACTORIES

GROUP = "__maquila_owners__"


def identity(user):
	row = (
		frappe.db.get_value("User", user, ["enabled", "dingtalk_user_id"], as_dict=True)
		if (frappe.get_meta("User").has_field("dingtalk_user_id"))
		else None
	)
	if row and row.enabled and row.dingtalk_user_id:
		return hashlib.sha256(row.dingtalk_user_id.encode()).hexdigest()


def bindings(user=None, *, lock=False):
	user = user or frappe.session.user
	rules = routes._flows(lock=lock).get(GROUP, {})
	mine = {p: r for p, r in rules.items() if r.get("user") == user and p in FACTORIES}
	if not mine:
		return {}
	token = identity(user)
	return {
		p: r
		for p, r in mine.items()
		if token and r.get("identity") == token and routes.scope_allows(FACTORIES[p], user)
	}


def payee(rule):
	party = frappe.db.get_value(
		"Supplier", rule["supplier"], ["name", "supplier_name", "supplier_type", "disabled"], as_dict=True
	)
	require(
		party
		and not party.disabled
		and party.supplier_type == "Individual"
		and party.supplier_name == rule["payee"],
		"负责人收款档案有变，请核对。",
		"Revisa los datos de pago del responsable.",
	)
	return party


def configured(product, user, *, lock=False):
	rule = bindings(user, lock=lock).get(product)
	require(
		rule,
		"请由已绑定收款档案的产品负责人本人提交。",
		"Debe enviar la solicitud el responsable registrado del producto.",
	)
	return payee(rule)


def accessible():
	if routes.buyer():
		return None
	allowed = bindings()
	if not allowed:
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	return allowed


def available_orders(*, sales_detail=None):
	from . import maquila_catalog as catalog

	own = accessible()
	companies = {FACTORIES[p] for p in own} if own else catalog.scope()
	return {
		k: o
		for k, o in catalog.catalog(companies, sales_detail=sales_detail).items()
		if not own or o["product"] in own
	}


@frappe.whitelist(methods=["GET"])
def assigned():
	return {"assigned": bool(bindings())}
