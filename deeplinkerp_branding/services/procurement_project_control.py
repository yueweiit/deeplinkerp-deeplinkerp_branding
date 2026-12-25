"""Purchase Order owns classification. Receipts, invoices, assets and payments stay native."""

from collections import defaultdict
from itertools import pairwise

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import flt, getdate, today

from .procurement_source_kind import GENERAL_SERVICE
from .procurement_sourcing_terms import fail
from .procurement_subcontract_control import PI, PO, PR, check, close

KIND = "custom_project_purchase"
PRODUCT = "custom_project_product"
DECISION = "custom_project_treatment"
STEPS = ("custom_equipment_delivery", "custom_equipment_installation", "custom_equipment_trial")
MACHINES = ("Equipment", "Mould")
CONTROLLED = (*MACHINES, "Construction", "License")
RESEARCH = ("Trial", "Sample", "Materials", "Testing", "External")
KINDS = (*CONTROLLED, *RESEARCH)
MILESTONE = "custom_project_milestone"
PERCENT = "custom_retention_percent"
DUE = "custom_retention_expiry"
HELD = "custom_warranty_retention"


def install():
	def field(key, label, kind="Data", **opts):
		return dict(fieldname=key, label=label, fieldtype=kind, no_copy=1, **opts)

	fields = [
		field(
			KIND, "Project purchase type", "Select", options="\n" + "\n".join(KINDS), insert_after="project"
		),
		field(PRODUCT, "Product / SKU", depends_on="eval:doc.custom_project_purchase"),
		field(
			PERCENT,
			"Warranty retention (%)",
			"Percent",
			depends_on="eval:doc.custom_project_purchase=='Construction'",
		),
		field(
			DUE, "Retention due date", "Date", depends_on="eval:doc.custom_project_purchase=='Construction'"
		),
		field(DECISION, "Finance treatment", read_only=1, depends_on="eval:doc.custom_project_purchase"),
	]
	for key, label in zip(
		STEPS, ("Equipment delivery", "Installation completed", "Trial completed"), strict=True
	):
		fields.append(field(key, label, "Date", read_only=1, depends_on="eval:doc." + key))
	for previous, current in pairwise(fields):
		current["insert_after"] = previous["fieldname"]
	create_custom_fields(
		{
			PO: fields,
			PR: [
				field(
					MILESTONE,
					"Acceptance milestone",
					insert_after="remarks",
					depends_on="eval:doc.custom_project_milestone",
				)
			],
			PI: [
				field(
					HELD,
					"Warranty retention",
					"Currency",
					options="currency",
					read_only=1,
					depends_on="eval:doc.custom_warranty_retention",
					insert_after="due_date",
				),
				field(
					DUE,
					"Retention due date",
					"Date",
					read_only=1,
					depends_on="eval:doc.custom_warranty_retention",
					insert_after=HELD,
				),
			],
		},
		update=True,
	)


def controlled(order):
	return order.get(KIND) in CONTROLLED


def asset_setup_missing(company):
	accounts = {"company_name": company} if company else {}
	return not (
		frappe.db.exists("Location", {"is_group": 0})
		and frappe.db.exists("Item", {"is_fixed_asset": 1, "disabled": 0, "asset_category": ["is", "set"]})
		and frappe.db.exists("Asset Category Account", {**accounts, "fixed_asset_account": ["is", "set"]})
	)


def require_asset_setup(company, rows, *, require_location=False, capitalize=False):
	codes = {r.item_code for r in rows if r.item_code}
	if not codes:
		return
	items = dict(
		frappe.get_all(
			"Item",
			filters={"name": ["in", sorted(codes)], "is_fixed_asset": 1, "disabled": 0},
			fields=["name", "asset_category"],
			as_list=True,
		)
	)
	check(
		all(r.item_code in items for r in rows if capitalize or r.get("is_fixed_asset")),
		"Select an enabled fixed asset item with an asset category before capitalization.",
	)
	if not items:
		return
	for category in set(items.values()):
		setup = category and frappe.db.get_value(
			"Asset Category", category, ["enable_cwip_accounting", "non_depreciable_category"], as_dict=True
		)
		check(setup, "Assign an asset category to the fixed asset item.")
		fields = ["fixed_asset_account"]
		if not setup.non_depreciable_category:
			fields.extend(["accumulated_depreciation_account", "depreciation_expense_account"])
		if setup.enable_cwip_accounting:
			fields.append("capital_work_in_progress_account")
		accounts = frappe.db.get_value(
			"Asset Category Account", {"parent": category, "company_name": company}, fields, as_dict=True
		)
		check(
			accounts
			and all(accounts.values())
			and frappe.db.count(
				"Account",
				{"company": company, "disabled": 0, "is_group": 0, "name": ["in", list(accounts.values())]},
			)
			== len(fields),
			"Complete the asset category accounts for this company before purchasing a fixed asset.",
		)
	if require_location:
		for location in {r.get("asset_location") for r in rows if r.item_code in items}:
			check(
				location and frappe.db.exists("Location", {"name": location, "is_group": 0}),
				"Select a storage location for each fixed asset before acceptance.",
			)
	else:
		check(
			frappe.db.exists("Location", {"is_group": 0}), "Create a storage location for fixed assets first."
		)


def validate_asset_setup(doc, method=None):
	if doc.docstatus == 2 or doc.get("is_return") or (doc.doctype == PO and not doc.docstatus):
		return
	require_asset_setup(
		doc.company, doc.items, require_location=doc.doctype == PR or bool(doc.get("update_stock"))
	)


def validate_order(doc, method=None):
	kind = doc.get(KIND)
	before = doc.get_doc_before_save()
	for key in (DECISION, *STEPS):
		if str(doc.get(key) or "") != str(before.get(key) or "" if before else ""):
			fail("Record project decisions in the purchasing workspace.")
	if method == "before_update_after_submit":
		if before and (kind or before.get(KIND)):
			check(
				all(
					str(before.get(k) or "") == str(doc.get(k) or "")
					for k in (KIND, PRODUCT, PERCENT, DUE, "project")
				),
				"Submitted project terms cannot be edited.",
			)
		return
	if not kind:
		return
	check(kind in KINDS and doc.items, "Select a project purchase type.")
	if kind in RESEARCH or kind == "Construction":
		check(doc.project, "Select a project of the ordering company.")
	if doc.project:
		project = frappe.get_doc("Project", doc.project)
		project.check_permission("read")
		check(
			project.company == doc.company and project.status != "Cancelled",
			"Select a project of the ordering company.",
		)
		for row in doc.items:
			check(not row.project or row.project == doc.project, "Use one project per order.")
			row.project = doc.project
	if kind in RESEARCH:
		check((doc.get(PRODUCT) or "").strip(), "Enter the product for this research purchase.")
	if kind in CONTROLLED:
		check(
			not doc.is_subcontracted and not any(i.item_code == GENERAL_SERVICE for i in doc.items),
			"Use service procurement for subscriptions and the original process for subcontracting.",
		)
		if kind == "Construction":
			check(
				all(
					not (i.is_fixed_asset or frappe.get_cached_value("Item", i.item_code, "is_stock_item"))
					for i in doc.items
				),
				"Use non-stock work items for milestones.",
			)
	percent = flt(doc.get(PERCENT))
	check(
		0 <= percent < 100
		and (
			not percent
			or (
				kind == "Construction"
				and doc.get(DUE)
				and getdate(doc.get(DUE)) > getdate(doc.transaction_date)
				and doc.currency == frappe.get_cached_value("Company", doc.company, "default_currency")
			)
		),
		"Check the retention percentage, release date and company currency.",
	)


def _linked_orders(doc):
	if not frappe.get_meta(PO).has_field(KIND):
		return {}
	links = {r.purchase_order for r in doc.items if r.purchase_order}
	# Resolve direct child references even if a client omits the parent field.
	line_field = "po_detail" if doc.doctype == PI else "purchase_order_item"
	items = [r.get(line_field) for r in doc.items if r.get(line_field)]
	if items:
		links.update(frappe.get_all(PO + " Item", filters={"name": ["in", items]}, pluck="parent"))
	# A direct native invoice can have only the receipt-item link.
	if doc.doctype == PI:
		details = [r.pr_detail for r in doc.items if r.pr_detail]
		if details:
			links.update(
				frappe.get_all(PR + " Item", filters={"name": ["in", details]}, pluck="purchase_order")
			)
	links.discard(None)
	if not links:
		return {}
	return {
		r.name: r
		for r in frappe.get_all(
			PO,
			filters={"name": ["in", list(links)], KIND: ["is", "set"]},
			fields=["name", "company", "project", KIND, DECISION, *STEPS, PERCENT, DUE],
		)
	}


def validate_document(doc, method=None):
	if doc.doctype == PI and frappe.get_meta(PI).has_field(HELD):
		doc.set(HELD, 0)
		doc.set(DUE, None)
	orders = _linked_orders(doc)
	if not orders or doc.is_return:
		return
	check(
		set(orders).issubset({r.purchase_order for r in doc.items}),
		"Check the company and project on each line.",
	)
	if any(o[KIND] in CONTROLLED for o in orders.values()):
		check(
			len(orders) == 1 and all(r.purchase_order in orders for r in doc.items),
			"Use one project order per acceptance or invoice.",
		)
	for row in doc.items:
		order = orders.get(row.purchase_order)
		if not order:
			continue
		kind = order[KIND]
		check(
			order.company == doc.company and (not order.project or row.project == order.project),
			"Check the company and project on each line.",
		)
		if doc.doctype == PI or kind in CONTROLLED:
			check(order[DECISION], "Finance must confirm the accounting treatment.")
		if (
			doc.doctype == PI
			and doc.docstatus == 1
			and not row.is_fixed_asset
			and not frappe.get_cached_value("Item", row.item_code, "is_stock_item")
		):
			root = frappe.get_cached_value("Account", row.expense_account, "root_type")
			check(
				root == ("Asset" if order[DECISION] == "Capitalize" else "Expense"),
				"Match the invoice account to the finance decision.",
			)
		if kind not in CONTROLLED:
			continue
		if kind in MACHINES:
			check(
				order[STEPS[-1]] and getdate(order[STEPS[-1]]) <= getdate(doc.posting_date),
				"Complete delivery, installation and trial before acceptance.",
			)
		if doc.doctype == PR:
			check(row.purchase_order_item and (doc.remarks or "").strip(), "Enter the acceptance report.")
		else:
			check(
				not doc.update_stock
				and row.pr_detail
				and row.purchase_receipt
				and frappe.db.exists(
					PR + " Item",
					{
						"name": row.pr_detail,
						"parent": row.purchase_receipt,
						"purchase_order": order.name,
						"docstatus": 1,
						"purchase_order_item": row.po_detail,
						"item_code": row.item_code,
						"qty": [">", 0],
					},
				),
				"Invoice the submitted project acceptance first.",
			)
	if len(orders) != 1:
		return
	order = next(iter(orders.values()))
	if order[KIND] not in CONTROLLED:
		return
	if doc.doctype == PR:
		_validate_acceptance(doc, order)
	else:
		_validate_bill(doc, order)


def _validate_acceptance(doc, order):
	frappe.db.get_value(PO, order.name, "name", for_update=True)
	check(len(doc.items) == 1, "Accept one order line at a time.")
	line = doc.items[0]
	item = frappe.db.get_value(
		PO + " Item",
		{"parent": order.name, "name": line.purchase_order_item},
		["qty", "received_qty", "item_code", "rate"],
		as_dict=True,
		for_update=True,
	)
	check(
		item
		and item.item_code == line.item_code
		and close(item.rate, line.rate)
		and 0 < line.qty <= flt(item.qty - item.received_qty, 6),
		"Check the order line, quantity and price.",
	)
	if order[KIND] == "Construction":
		key = (doc.get(MILESTONE) or "").strip()
		check(key, "Enter the milestone reference.")
		doc.set(MILESTONE, key)
		duplicate = frappe.db.sql(
			"""SELECT r.name FROM `tabPurchase Receipt` r JOIN `tabPurchase Receipt Item` i
			ON i.parent=r.name WHERE i.purchase_order=%s AND r.docstatus<2 AND r.is_return=0
			AND r.custom_project_milestone=%s AND r.name!=%s LIMIT 1 FOR UPDATE""",
			(order.name, key, doc.name or ""),
		)
		check(not duplicate, "This milestone already has an acceptance.")


def _validate_bill(doc, order):
	check(len(doc.items) == 1, "Invoice one acceptance at a time.")
	line = doc.items[0]
	item = frappe.db.get_value(PR + " Item", line.pr_detail, ["qty", "rate"], as_dict=True, for_update=True)
	check(
		close(line.qty, item.qty) and close(line.rate, item.rate),
		"Invoice the exact accepted quantity and price.",
	)
	other = frappe.db.get_value(
		PI + " Item",
		{
			"pr_detail": line.pr_detail,
			"docstatus": ["<", 2],
			"parent": ["!=", doc.name or ""],
			"qty": [">", 0],
		},
		"parent",
		for_update=True,
	)
	check(not other, "This acceptance already has an invoice.")
	if order[PERCENT]:
		check(
			doc.currency == doc.party_account_currency,
			"Check the retention percentage, release date and company currency.",
		)
		doc.set(HELD, _hold_amount(doc, order[PERCENT]))
		doc.set(DUE, order[DUE])
		check(
			not retained(doc)
			or (
				not doc.is_paid
				and flt(doc.total_advance) + flt(doc.write_off_amount)
				<= flt((doc.rounded_total or doc.grand_total) - retained(doc), doc.precision("grand_total"))
			),
			"Keep the warranty amount unpaid until release.",
		)


def _hold_amount(invoice, percent):
	return flt((invoice.rounded_total or invoice.grand_total) * percent / 100, invoice.precision(HELD))


def reserve_warranty(invoice, order_name):
	"""Apply advances only up to the released part. Keep the rest against the PO."""
	if not frappe.get_meta(PO).has_field(PERCENT):
		return
	percent, due = frappe.db.get_value(PO, order_name, [PERCENT, DUE]) or (0, None)
	if not percent or not _locked(due, invoice.posting_date):
		return
	remaining = (invoice.rounded_total or invoice.grand_total) - _hold_amount(invoice, percent)
	invoice.allocate_advances_automatically = 0
	for advance in invoice.advances:
		advance.allocated_amount = flt(
			min(remaining, advance.allocated_amount), advance.precision("allocated_amount")
		)
		remaining = max(0, remaining - advance.allocated_amount)


def _locked(due, posting_date):
	return due and getdate(due) > min(getdate(today()), getdate(posting_date))


def retained(invoice, posting_date=None):
	due = invoice.get(DUE)
	if _locked(due, posting_date):
		return flt(invoice.get(HELD))
	return 0


def _allocations(doc):
	allocations = defaultdict(float)
	if doc.doctype == "Payment Entry":
		for r in doc.references:
			if r.reference_doctype == PI:
				allocations[r.reference_name] += flt(r.allocated_amount)
	elif doc.doctype == "Journal Entry":
		for r in doc.accounts:
			if r.reference_type == PI and r.party_type == "Supplier":
				allocations[r.reference_name] += flt(r.debit_in_account_currency)
	return allocations


def check_allocations(doc):
	if not frappe.get_meta(PI).has_field(HELD):
		return
	allocations = _allocations(doc)
	previous = doc.get_doc_before_save()
	prior = _allocations(previous) if previous and previous.docstatus == 1 else {}
	for name in sorted(allocations):
		already = prior.get(name, 0)
		if allocations[name] <= already:
			continue
		invoice = frappe.db.get_value(
			PI, name, [DUE, HELD, "outstanding_amount"], as_dict=True, for_update=True
		)
		if invoice and (hold := retained(invoice, doc.posting_date)):
			if previous and previous.docstatus == 1:
				# A submitted invoice already nets the advances it is now reconciling in ERPNext.
				applied = frappe.get_all(
					PI + " Advance",
					filters={
						"parent": name,
						"docstatus": 1,
						"reference_type": doc.doctype,
						"reference_name": doc.name,
					},
					pluck="allocated_amount",
				)
				already = max(already, sum(applied))
			check(
				flt(allocations[name] - already + hold, 6) <= flt(invoice.outstanding_amount, 6),
				"Keep the warranty amount unpaid until release.",
			)
