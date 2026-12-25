"""Equipment, construction milestones and R&D procurement over native ERPNext records."""

import frappe
from frappe import _
from frappe.utils import getdate, today

from . import procurement_payables as payables
from . import procurement_sourcing_record as rec
from . import purchase_document_actions as documents
from . import purchase_payment_service as payment
from .procurement_group_routes import scope_allows
from .procurement_project_control import (
	CONTROLLED,
	DECISION,
	DUE,
	HELD,
	KIND,
	KINDS,
	MACHINES,
	MILESTONE,
	PERCENT,
	PI,
	PO,
	PR,
	PRODUCT,
	STEPS,
	asset_setup_missing,
	check,
	require_asset_setup,
)
from .procurement_sourcing_terms import denied, number, plain
from .procurement_subcontract import _link, _require_open, _save
from .purchase_repost_boundary import procurement_entry

FIELDS = {
	"name",
	"company",
	"project",
	"supplier",
	"currency",
	"grand_total",
	"docstatus",
	"status",
	KIND,
	PRODUCT,
	DECISION,
	PERCENT,
	DUE,
	*STEPS,
}


def _order(name, lock=False):
	name = plain(name, required=True)
	doc = payment._current(PO, name) if lock else payment._read(PO, name)
	payment._require_fields(PO, FIELDS | {"items"})
	if not scope_allows(doc.company):
		denied()
	check(doc.get(KIND) in KINDS, "Choose a project purchase order.")
	if doc.project:
		payment._read("Project", doc.project)
	return doc


def _finance():
	return frappe.session.user == "Administrator" or bool(
		{"Accounts User", "Accounts Manager"} & set(frappe.get_roles())
		and frappe.has_permission(PI, "submit")
	)


def _summary(row):
	values = {key: row.get(key) for key in FIELDS}
	values["next_step"] = (
		next((f for f in STEPS if not row.get(f)), None) if row.get(KIND) in MACHINES else None
	)
	return values


@frappe.whitelist()
def worklist(
	company: str = "", project: str = "", product: str = "", kind: str = "", search: str = "", start: int = 0
):
	check(not kind or kind in KINDS, "Select a project purchase type.")
	payment._require_fields(PO, FIELDS)
	filters = {KIND: kind or ["is", "set"], "docstatus": ["<", 2]}
	for key, value in (("company", company), ("project", project)):
		if plain(value):
			filters[key] = plain(value)
	if plain(product):
		filters[PRODUCT] = ["like", "%" + plain(product) + "%"]
	match = {k: ["like", "%" + plain(search) + "%"] for k in ("name", "supplier")} if plain(search) else {}
	rows = frappe.get_list(
		PO,
		filters=filters,
		or_filters=match,
		fields=sorted(FIELDS),
		order_by="modified desc, name desc",
		limit_start=max(0, start),
		limit_page_length=31,
	)
	results = [_summary(r) for r in rows[:30] if scope_allows(r.company)]
	return dict(
		rows=results,
		more=len(rows) > 30,
		missing_asset_setup=bool(
			frappe.has_permission(PO, "create")
			and (not plain(company) or scope_allows(plain(company)))
			and asset_setup_missing(plain(company))
		),
		create=bool(frappe.has_permission(PO, "create")),
		ledger=project_ledger(project, company) if project else None,
	)


def project_ledger(name, company):
	project = payment._read("Project", name, {"company"})
	if not scope_allows(project.company) or (company and project.company != company):
		denied()
	fields = {
		"company",
		"account",
		"project",
		"debit",
		"credit",
		"voucher_type",
		"voucher_no",
		"is_cancelled",
	}
	if not frappe.has_permission("GL Entry", "read") or not payment.can_read_fields("GL Entry", fields):
		return None
	rows = frappe.get_list(
		"GL Entry",
		filters={"company": project.company, "project": name, "is_cancelled": 0},
		fields=["account", {"SUM": "debit", "as": "debit"}, {"SUM": "credit", "as": "credit"}],
		group_by="account",
		order_by="account",
		limit_page_length=0,
	)
	return dict(
		project=project.name,
		company=project.company,
		currency=frappe.get_cached_value("Company", project.company, "default_currency"),
		accounts=rows,
	)


def _linked(dt, parent_type, source, name, fields):
	if not frappe.has_permission(dt, "read") or not payment.can_read_fields(dt, set(fields)):
		return []
	return frappe.get_list(
		dt,
		filters=[[parent_type, source, "=", name], [dt, "docstatus", "<", 2]],
		fields=fields,
		distinct=True,
		order_by="name",
		limit_page_length=0,
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def assign(order: str, kind: str, product: str = "", project: str = "", percent: float = 0, due: str = ""):
	po = payment._current(PO, plain(order, required=True))
	po.check_permission("write")
	if not scope_allows(po.company):
		denied()
	check(po.docstatus == 0 and kind in KINDS, "Choose a purchase order draft.")
	project = project or po.project
	check(not po.project or po.project == project, "Use one project per order.")
	po.update(
		{
			KIND: kind,
			PRODUCT: plain(product),
			"project": plain(project),
			PERCENT: number(percent, "rate") if kind == "Construction" else 0,
			DUE: (due or None) if kind == "Construction" and percent else None,
		}
	)
	po.save()
	return _link(po)


@frappe.whitelist()
def detail(order: str):
	po = _order(order)
	payment._require_fields(
		"Purchase Order Item", {"item_code", "item_name", "qty", "received_qty", "uom", "rate"}, PO
	)
	data = _summary(po)
	lines = [
		dict(
			name=i.name,
			item_code=i.item_code,
			item_name=i.item_name,
			qty=i.qty,
			received=i.received_qty,
			uom=i.uom,
			rate=i.rate,
			fixed=bool(frappe.get_cached_value("Item", i.item_code, "is_fixed_asset")),
		)
		for i in po.items
	]
	receipts = _linked(
		PR,
		PR + " Item",
		"purchase_order",
		po.name,
		[
			"name",
			"docstatus",
			"posting_date",
			"grand_total",
			"currency",
			MILESTONE,
			"per_billed",
			"is_return",
		],
	)
	bills = _linked(
		PI,
		PI + " Item",
		"purchase_order",
		po.name,
		[
			"name",
			"docstatus",
			"posting_date",
			"grand_total",
			"currency",
			"outstanding_amount",
			"party_account_currency",
			HELD,
			DUE,
		],
	)
	assets = []
	if (
		receipts
		and frappe.has_permission("Asset", "read")
		and payment.can_read_fields(
			"Asset", {"purchase_receipt", "company", "item_code", "location", "purchase_amount"}
		)
	):
		assets = frappe.get_list(
			"Asset",
			filters={
				"purchase_receipt": ["in", [r.name for r in receipts]],
				"company": po.company,
				"docstatus": ["<", 2],
			},
			fields=["name", "docstatus", "purchase_receipt", "item_code", "location", "purchase_amount"],
			limit_page_length=0,
		)
	transfers = []
	if frappe.has_permission("Payment Entry", "read") and payment.can_read_fields(
		PO, {"advance_paid", "party_account_currency"}
	):
		data.update(
			advance_paid=po.advance_paid,
			advance_open=float(payables.open_advance(po)),
			advance_currency=po.party_account_currency or po.currency,
		)
		names = [po.name] + [b.name for b in bills]
		transfers = frappe.get_list(
			"Payment Entry",
			filters=[
				["Payment Entry", "docstatus", "<", 2],
				["Payment Entry", "company", "=", po.company],
				["Payment Entry", "party", "=", po.supplier],
				["Payment Entry Reference", "reference_doctype", "in", [PO, PI]],
				["Payment Entry Reference", "reference_name", "in", names],
			],
			fields=["name", "docstatus"],
			distinct=True,
			limit_page_length=0,
			order_by="name",
		)
	active = po.docstatus == 1 and po.status not in ("Closed", "Completed", "On Hold", "Cancelled")
	can = dict(
		finance=active and not po.get(DECISION) and _finance(),
		step=active and data["next_step"] and frappe.has_permission(PR, "submit", throw=False),
		accept=active
		and po.get(KIND) in CONTROLLED
		and po.get(DECISION)
		and not data["next_step"]
		and frappe.has_permission(PR, "create", throw=False),
		invoice=active and po.get(KIND) in CONTROLLED and frappe.has_permission(PI, "create", throw=False),
		asset=po.docstatus == 1
		and po.get(DECISION) == "Capitalize"
		and frappe.has_permission("Asset", "create", throw=False),
	)
	return dict(
		order=data, lines=lines, receipts=receipts, invoices=bills, assets=assets, payments=transfers, can=can
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def confirm(order: str, step: str, value: str, note: str):
	po = _order(order, lock=True)
	_require_open(po)
	note = plain(note, required=True, limit=600)
	if step == DECISION:
		if not _finance():
			denied()
		check(value in ("Expense", "Capitalize"), "Select an accounting treatment.")
		if value == "Capitalize":
			require_asset_setup(po.company, po.items, capitalize=True)
		fixed = [bool(frappe.get_cached_value("Item", i.item_code, "is_fixed_asset")) for i in po.items]
		if any(fixed) or po.get(KIND) in (*MACHINES, "License"):
			check(
				all(f == (value == "Capitalize") for f in fixed),
				"Match the finance decision to the fixed asset flag on each item.",
			)
		label = _("Finance treatment") + " · " + _("Capitalize" if value == "Capitalize" else "Expense")
	else:
		frappe.has_permission(PR, "submit", throw=True)
		check(step in STEPS and po.get(KIND) in MACHINES, "Select the next equipment step.")
		prior = po.transaction_date if step == STEPS[0] else po.get(STEPS[STEPS.index(step) - 1])
		check(
			prior and value and getdate(prior) <= getdate(value) <= getdate(today()),
			"Complete each equipment step in date order.",
		)
		value = getdate(value)
		label = _(po.meta.get_label(step)) + " · " + str(value)
	if po.get(step):
		check(str(po.get(step)) == str(value), "This step has already been confirmed.")
		return _link(po)
	# Only this audited action updates the read-only sign-offs on a submitted order.
	po.db_set(step, value)
	po.add_comment("Comment", frappe.utils.escape_html(label + " · " + note))
	return _link(po)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def accept(order: str, line: str, qty: float, report: str, milestone: str = "", location: str = ""):
	po = _order(order, lock=True)
	_require_open(po)
	frappe.has_permission(PR, "create", throw=True)
	check(po.get(KIND) in CONTROLLED and po.get(DECISION), "Finance must confirm the accounting treatment.")
	item = next((i for i in po.items if i.name == line), None)
	check(item, "Check the order line, quantity and price.")
	qty = number(qty, "qty", positive=True)
	report, milestone = plain(report, required=True, limit=1600), plain(milestone)
	unposted = frappe.get_all(
		PR + " Item", filters={"purchase_order_item": line, "docstatus": 0}, pluck="parent"
	)
	if unposted:
		old = payment._read(PR, unposted[0], {MILESTONE, "remarks", "items"})
		check(
			len(old.items) == 1
			and old.items[0].qty == qty
			and old.remarks == report
			and (old.get(MILESTONE) or "") == (milestone or "")
			and (old.items[0].asset_location or "") == (location or ""),
			"Review the existing acceptance draft first.",
		)
		return _link(old)
	from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt

	doc = make_purchase_receipt(po.name, args={"filtered_children": [line]})
	check(
		len(doc.items) == 1 and doc.items[0].purchase_order_item == line,
		"Check the order line, quantity and price.",
	)
	row = doc.items[0]
	row.qty = row.received_qty = qty
	if row.is_fixed_asset:
		row.asset_location = plain(location)
		require_asset_setup(po.company, [row], require_location=True, capitalize=True)
		payment._read("Location", row.asset_location)
	doc.remarks = report
	if po.get(KIND) == "Construction":
		doc.set(MILESTONE, milestone)
	doc.calculate_taxes_and_totals()
	return _save(doc)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def settle(receipt: str, action: str):
	check(action in ("invoice", "asset"), "Choose a project purchase order.")
	pr = payment._current(PR, plain(receipt, required=True))
	check(pr.docstatus == 1 and not pr.is_return and len(pr.items) == 1, "Select a submitted acceptance.")
	line = pr.items[0]
	po = _order(line.purchase_order, lock=True)
	check(po.get(KIND) in CONTROLLED and po.get(DECISION), "Choose a project purchase order.")
	if action == "invoice":
		frappe.has_permission(PI, "create", throw=True)
		name = frappe.db.get_value(
			PI + " Item", {"pr_detail": line.name, "docstatus": ["<", 2], "qty": [">", 0]}, "parent"
		)
		if name:
			return _link(payment._read(PI, name))
		_require_open(po)
		return _save(documents._native(pr, PI))
	frappe.has_permission("Asset", "create", throw=True)
	check(line.is_fixed_asset and po.get(DECISION) == "Capitalize", "Use a fixed asset item.")
	existing = frappe.db.get_value(
		"Asset", {"purchase_receipt_item": line.name, "docstatus": ["<", 2]}, "name"
	)
	if existing:
		return _link(payment._read("Asset", existing))
	require_asset_setup(po.company, [line], require_location=True, capitalize=True)
	grouped = frappe.get_cached_value("Item", line.item_code, "is_grouped_asset")
	check(grouped or line.qty == 1, "Create individual asset cards from the receipt.")
	from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import get_dimensions

	name = pr.make_asset(line, get_dimensions(with_cost_center_and_project=True), is_grouped_asset=grouped)
	return _link(payment._read("Asset", name))
