"""External services use supplier sourcing. BU services share only the demand form."""

import json

import frappe

from . import procurement_service_contracts as contracts
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .procurement_source_kind import GENERAL_SERVICE, line_kind
from .purchase_repost_boundary import procurement_entry
from .purchase_source_adaptation import OUTSOURCE_SERVICE_GROUP, OUTSOURCE_SERVICE_UOM
from .purchase_source_rules import _service_purchase_defaults

CATEGORIES = {
	"maintenance": ("维修保养", "Mantenimiento y reparación"),
	"technical": ("技术服务", "Servicios técnicos"),
	"testing": ("检测认证", "Pruebas y certificación"),
	"freight": ("物流运输", "Transporte"),
	"customs": ("清关", "Despacho aduanal"),
	"storage": ("仓储", "Almacenaje"),
	"labour": ("劳务", "Mano de obra"),
	"rental": ("租赁", "Arrendamiento"),
	"it": ("信息技术", "Tecnología"),
	"accounting": ("财务做账", "Servicios contables"),
	"tax_filing": ("税务申报", "Declaraciones fiscales"),
	"audit": ("审计服务", "Auditoría"),
	"recruitment": ("招聘服务", "Reclutamiento y selección"),
	"payroll": ("算薪服务", "Cálculo de nómina"),
	"hr_outsourcing": ("人力资源外包", "Servicios externos de RR. HH."),
	"legal": ("法律服务", "Servicios jurídicos"),
	"consulting": ("咨询顾问", "Consultoría"),
	"advertising": ("广告及推广", "Publicidad y promoción"),
	"cleaning_security": ("保洁及安保", "Limpieza y seguridad"),
	"other": ("其他专业服务", "Otros servicios profesionales"),
}


@frappe.whitelist(methods=["POST"])
def setup_catalogue():
	if frappe.session.user != "Administrator":
		terms.denied()
	if not frappe.db.exists("Item", GENERAL_SERVICE):
		defaults = _service_purchase_defaults()
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": GENERAL_SERVICE,
				"item_name": "服务采购 / Compra de servicios",
				"item_group": defaults.get("service_group", OUTSOURCE_SERVICE_GROUP),
				"stock_uom": defaults.get("service_uom", OUTSOURCE_SERVICE_UOM),
				"is_purchase_item": 1,
				"is_sales_item": 0,
				"is_stock_item": 0,
			}
		).insert()
	return service_unit()


def service_unit():
	item = frappe.db.get_value(
		"Item",
		GENERAL_SERVICE,
		["disabled", "is_stock_item", "is_fixed_asset", "is_purchase_item", "stock_uom", "has_variants"],
		as_dict=True,
	)
	if (
		not item
		or item.disabled
		or item.is_stock_item
		or item.is_fixed_asset
		or not item.is_purchase_item
		or item.has_variants
	):
		terms.fail("Configure the non-stock service item before creating a service request.")
	return item.stock_uom


def require_acceptor(acceptor, *companies):
	from .procurement_group_routes import scope_allows

	if (
		not frappe.db.exists("User", {"name": acceptor, "enabled": 1, "user_type": "System User"})
		or not can_receive(acceptor)
		or not all(scope_allows(name, acceptor) for name in companies)
	):
		terms.fail("Select an active reviewer with order access and receipt submission permission.")


def service_request(rows, title, currency, due_date, company):
	from .procurement_service_costs import logistics

	if len(rows) != 1 or not due_date or not currency:
		terms.fail("Specify one service, its currency and required date.")
	row = rows[0]
	if line_kind({"item_name": title}) == "subcontract" or row.get("item_code") or row.get("warehouse"):
		terms.fail("A service request cannot contain stock items or subcontracting.")
	category = terms.plain(row.get("category"), required=True)
	if category not in CATEGORIES:
		terms.fail("Select a service category.")
	acceptor = terms.plain(row.get("acceptor"), required=True)
	# Internal acceptance is scoped to the assigned service, not a purchase receipt.
	if company:
		require_acceptor(acceptor, company, row["beneficiary_company"])
	budget = terms.number(row.get("budget"), "budget", optional=True)
	info = {
		**logistics(category, row),
		"category": category,
		"category_names": CATEGORIES[category],
		"acceptor": acceptor,
		"department": terms.plain(row.get("department"), required=True),
		"reference": terms.plain(row.get("reference")),
		"evidence": terms.plain(row.get("evidence"), limit=500),
		"budget": budget,
	}
	details = terms.plain(row.get("specification"), required=True, limit=7500)
	line = terms.source_lines(
		[
			{
				"key": "1",
				"item_code": GENERAL_SERVICE,
				"item_name": title,
				"specification": f"{title} · {details}",
				"qty": row.get("qty"),
				"uom": service_unit(),
			}
		],
		manual=True,
		resolve_items=False,
	)[0]
	line.update(item_code=GENERAL_SERVICE, goods_type="Service")
	return info, line


def validate_lines(state):
	from .procurement_source_kind import require_goods

	lines = state["lines"]
	if not state.get("service"):
		return require_goods(lines)
	if (
		len(lines) != 1
		or line_kind(lines[0]) != "service"
		or lines[0].get("item_code") != GENERAL_SERVICE
		or lines[0].get("goods_type") != "Service"
		or lines[0].get("warehouse")
		or lines[0]["uom"] != service_unit()
	):
		terms.fail("A service request cannot contain stock items.")


@frappe.whitelist(methods=["GET"])
def references(company: str, search: str = "", start: int = 0):
	company = terms.plain(company, required=True)
	search = (terms.plain(search) or "").casefold()
	if start < 0:
		terms.fail("Invalid sourcing queue filters.")
	rows, incomplete = _references(company, search)
	rows.sort(key=lambda r: str(r["date"]), reverse=True)
	return {"rows": rows[start : start + 15], "has_more": len(rows) > start + 15, "incomplete": incomplete}


def _references(company, search="", name=None):
	from . import procurement_sourcing_read as read

	rec.require_buyer()
	scope = read._Scope({company})
	if company not in scope.companies:
		terms.denied()
	unreadable = []
	pairs = read.worklist.archived_sources(
		name, scope=scope, company_filter=company, unreadable=unreadable, stage="service_reference"
	)
	prices = read._Prices(scope, [state for _, state in pairs])
	result = []
	for doc, state in pairs:
		view = prices.project(doc, state)
		if not view or not view.all_items or not view.summary["title"]:
			continue
		summary = view.summary
		folio = (summary.get("source_ref") or {}).get("business_id")
		if not folio:
			continue
		for line in view.lines or [{}]:
			title = line.get("display_name") or summary["title"]
			if not title or title == folio:
				continue
			description = line.get("display_specification")
			if not description and summary["title"] not in (title, folio):
				description = summary["title"]
			values = [folio, summary["title"], title, description, line.get("supplier")]
			if search and not any(search in str(v).casefold() for v in values if v):
				continue
			result.append(
				{
					"name": doc.name,
					"version": doc.source_version,
					"line": line.get("key"),
					"folio": folio,
					"date": str(doc.requested_at or "")[:10],
					"url": summary.get("source_url"),
					"title": title,
					"description": description,
					"supplier": line.get("supplier"),
					"amount": summary.get("requested_amount"),
					"currency": summary.get("currency"),
				}
			)
	return result, bool(unreadable)


def reference_source(company, row):
	from .procurement_sourcing_queue import HISTORY_PREFIX

	name = terms.plain(row["history_name"], required=True)
	if not name.startswith(HISTORY_PREFIX):
		terms.denied()
	rows, _ = _references(company, name=name)
	for ref in rows:
		if (
			ref["name"] == name
			and ref["version"] == row.get("history_version")
			and ref["line"] == row.get("history_line")
		):
			return {
				"company": company,
				**{k: ref[k] for k in ("name", "version", "line", "folio", "date", "url")},
			}
	terms.fail("The selected reference changed. Choose it again or create without a reference.")


def _assignment(order_name, *, lock=False):
	parent = order_name and frappe.db.get_value(rec.ORDER_LINK, {"purchase_order": order_name}, "parent")
	if parent:
		request = rec.request_doc(parent, lock=lock)
		state = json.loads(request.payload)
		if request.status == "Ordered" and state.get("service"):
			return request, state
	terms.fail("Select a service purchase order.")


def can_receive(user=None):
	return bool(
		frappe.has_permission("Purchase Order", "read", user=user)
		and all(
			frappe.has_permission("Purchase Receipt", action, user=user)
			for action in ("read", "create", "submit")
		)
	)


def _reviewer(request, state):
	return (
		frappe.session.user in (state["service"]["acceptor"], "Administrator")
		and rec.visible(request)
		and can_receive()
	)


def validate_fulfilment(doc, method=None):
	"""Manual entry and the purchasing desk share this gate on native submissions."""
	if doc.doctype == "Purchase Invoice" and frappe.conf.get("procurement_settlement_start"):
		from .procurement_invoice import validate

		validate(doc, posting=True)
	if not doc.get("is_return") and frappe.db.exists("DocType", "DLP Shipment Receipt"):
		from .bu_delivery import validate_claim

		validate_claim(doc)
	if doc.get("is_return") or not any(line.item_code == GENERAL_SERVICE for line in doc.items):
		return
	if any(line.item_code != GENERAL_SERVICE for line in doc.items):
		terms.fail("A service request cannot contain stock items.")
	for line in doc.items:
		request, state = _assignment(line.purchase_order)
		validate_lines(state)
		if state.get("freight_bill"):
			from .logistics_payables import check_acceptance

			check_acceptance(doc, line, state["freight_bill"])
		if doc.doctype == "Purchase Receipt":
			if not line.purchase_order_item or not frappe.db.exists(
				"Purchase Order Item",
				{
					"name": line.purchase_order_item,
					"parent": line.purchase_order,
					"item_code": GENERAL_SERVICE,
					"docstatus": 1,
				},
			):
				terms.fail("Select a service purchase order.")
			if not _reviewer(request, state):
				terms.denied()
			if not (doc.get("remarks") or "").strip():
				terms.fail("Enter the service acceptance report.")
		else:
			if not (
				line.purchase_receipt
				and line.pr_detail
				and frappe.db.exists(
					"Purchase Receipt Item",
					{
						"name": line.pr_detail,
						"parent": line.purchase_receipt,
						"docstatus": 1,
						"item_code": GENERAL_SERVICE,
						"purchase_order": line.purchase_order,
						"purchase_order_item": line.po_detail,
					},
				)
			):
				terms.fail("Confirm service acceptance before invoicing.")
		contracts.validate_settlement(doc, line, contracts.selected(state))


@frappe.whitelist(methods=["POST"])
def accept(order: str, quantity: float, report: str, operation_id: str, service_month: str | None = None):
	from . import purchase_document_actions as actions
	from . import purchase_payment_service as payment

	po = payment._read("Purchase Order", terms.plain(order, required=True), {"items", "company"})
	request, state = _assignment(po.name)
	if not _reviewer(request, state):
		terms.denied()
	validate_lines(state)
	if len(po.items) != 1 or po.items[0].item_code != GENERAL_SERVICE:
		terms.fail("Select a service purchase order.")
	changes = {
		"remarks": terms.plain(report, required=True, limit=4000),
		"items": [{"key": po.items[0].name, "qty": terms.number(quantity, "qty", positive=True)}],
	}
	if plan := contracts.selected(state):
		contracts.validate_period(plan, service_month, changes["items"][0]["qty"], frappe.utils.today())
		changes["custom_service_month"] = service_month
	result = actions.record_receipt(po.name, changes, operation_id)
	if result.get("failed"):
		if result.get("error_id"):
			terms.denied()
		frappe.throw(result["error"])
	return {k: result["document"][k] for k in ("name", "docstatus")}


def order_progress(request, state, order, *, include_finance=True):
	from . import purchase_payment_service as payment

	can_read = payment.can_read_fields("Purchase Order Item", {"qty", "received_qty"}, "Purchase Order")
	if not can_read or len(order.items) != 1 or order.items[0].item_code != GENERAL_SERVICE:
		return {}
	item = order.items[0]
	remaining = max(0, item.qty - item.received_qty)
	receipts = []
	if frappe.has_permission("Purchase Receipt", "read"):
		receipts = frappe.get_list(
			"Purchase Receipt",
			filters=[["Purchase Receipt Item", "purchase_order", "=", order.name], ["docstatus", "!=", 2]],
			fields=["name", "posting_date", "docstatus"],
			order_by="posting_date desc",
			limit=0,
		)
	finance = _finance(order, item, payment) if include_finance else {}
	if include_finance:
		from .procurement_service_costs import order_options

		finance.update(order_options(state, order))
	if include_finance and frappe.has_permission("Journal Entry", "read"):
		from .procurement_service_statement import deposits

		finance["can_deposit"] = bool(
			order.docstatus == 1 and frappe.has_permission("Journal Entry", "submit")
		)
		if state.get("deposit_vouchers") and "expected" in finance:
			try:
				finance["deposits"] = deposits(order, state)
			except frappe.PermissionError:
				finance.pop("can_deposit", None)
	periods = {}
	if plan := contracts.selected(state):
		periods = {
			"open_months": contracts.open_months(order.name, plan),
			"periods": plan["periods"],
			"units": plan.get("units"),
			"basis": plan["basis"],
			"acceptance": plan.get("acceptance"),
		}
		if include_finance and "expected" in finance:
			finance.update(agreed_advance=plan.get("advance"), contract=plan["contract"])
		if receipts and payment.can_read_fields("Purchase Receipt", {"custom_service_month"}):
			months = dict(
				frappe.get_all(
					"Purchase Receipt",
					filters={"name": ["in", [r.name for r in receipts]]},
					fields=["name", "custom_service_month"],
					as_list=True,
				)
			)
			for r in receipts:
				r["service_month"] = months.get(r.name)
			if invoices := {i["name"]: i for i in finance.get("invoices", []) if not i.get("shared")}:
				for name, receipt in frappe.get_all(
					"Purchase Invoice Item",
					filters={"parent": ["in", list(invoices)], "purchase_order": order.name},
					fields=["parent", "purchase_receipt"],
					as_list=True,
				):
					invoices[name]["service_month"] = months.get(receipt)
	return {
		"ordered": item.qty,
		"accepted": item.received_qty,
		"remaining": remaining,
		**periods,
		**finance,
		"feedback": next(
			(
				a["details"]["reason"]
				for a in reversed(state["audit"])
				if a["action"] == "return_service"
				and a["details"]["order"] == order.name
				and a["details"]["accepted"] == item.received_qty
			),
			None,
		),
		"receipts": receipts,
		"docstatus": order.docstatus,
		"status": order.status,
		"can_accept": bool(
			remaining
			and periods.get("open_months", True)
			and not payment.order_execution_reason(order)
			and _reviewer(request, state)
			and not any(r.docstatus == 0 for r in receipts)
		),
	}


def _finance(order, item, payment):
	summary = {}
	if payment.can_read_fields("Purchase Order Item", {"amount"}, "Purchase Order"):
		summary["expected"] = item.amount
	if payment.can_read_fields("Purchase Order", {"advance_paid", "party_account_currency"}):
		summary.update(
			advance_paid=order.advance_paid, advance_currency=order.party_account_currency or order.currency
		)
	if not all(frappe.has_permission(dt, "read") for dt in ("Payment Entry", "Purchase Invoice")):
		return summary
	try:
		chain = payment.get_purchase_chain("Purchase Order", order.name, include_payments=False)
	except frappe.PermissionError:
		return summary
	summary["invoices"] = chain["invoices"]
	summary["statement"] = frappe.has_permission("Purchase Receipt", "read")
	if summary.get("advance_paid"):
		from .procurement_payables import open_advance

		summary["advance_open"] = float(open_advance(order))
	return summary


@frappe.whitelist(methods=["GET"])
def acceptance_detail(order: str):
	"""Open a service order without exposing bids or the applicant's other requests."""
	from . import purchase_payment_service as payment

	po = payment._read(
		"Purchase Order", terms.plain(order, required=True), {"items", "supplier", "currency", "company"}
	)
	payment._require_fields("Purchase Order Item", {"item_code", "qty", "received_qty"}, "Purchase Order")
	request, state = _assignment(po.name)
	if po.company != request.company or not rec.visible(request):
		terms.denied()
	details = order_progress(request, state, po, include_finance=False)
	if not details:
		terms.denied()
	return {
		"title": request.title,
		"service": {},
		"orders": [dict(details, name=po.name, supplier=po.supplier, currency=po.currency)],
	}


@frappe.whitelist(methods=["GET"])
def acceptance_queue(start: int = 0, page_length: int = 30):
	from . import procurement_sourcing_read as read

	if not can_receive():
		terms.denied()
	if start < 0 or not 1 <= page_length <= 100:
		terms.fail("Invalid sourcing queue filters.")
	# Keep the assignment on the request. Never grant a reviewer access to the buyer's quotation file.
	rows = frappe.db.sql(
		"""
		SELECT req.name, req.title, req.company, req.beneficiary_company, req.group_request,
		       req.source_type, req.payload, link.purchase_order
		FROM `tabDLP Sourcing Request` req JOIN `tabDLP Sourcing Order` link ON link.parent = req.name
		WHERE req.source_type = 'Manual' AND req.status = 'Ordered'
		AND JSON_UNQUOTE(JSON_EXTRACT(req.payload, '$.service.acceptor')) = %s
		ORDER BY req.modified DESC, req.name
	""",
		(frappe.session.user,),
		as_dict=True,
	)
	orders = read._documents("Purchase Order", {r.purchase_order for r in rows})
	result = []
	for request in rows:
		order = orders.get(request.purchase_order)
		if not order or order.company != request.company or not rec.visible(request):
			continue
		state = json.loads(request.payload)
		if state["service"]["acceptor"] != frappe.session.user:
			continue
		progress = order_progress(request, state, order, include_finance=False)
		if (
			progress.get("remaining")
			and order.docstatus == 1
			and order.status not in ("Closed", "On Hold", "Completed")
		):
			result.append(
				dict(
					progress,
					name=order.name,
					request=request.name,
					title=request.title,
					company=request.beneficiary_company,
					description=state["lines"][0].get("specification"),
					reference=state["service"].get("reference"),
				)
			)
			if len(result) > start + page_length:
				break
	return {"rows": result[start : start + page_length], "has_more": len(result) > start + page_length}


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def return_service(order: str, reason: str, operation_id: str):
	from . import purchase_payment_service as payment

	po = payment._read("Purchase Order", terms.plain(order, required=True), {"items", "company"})
	request, state = _assignment(po.name, lock=True)
	if not _reviewer(request, state):
		terms.denied()
	reason = terms.plain(reason, required=True, limit=2000)
	key = terms.plain(operation_id, required=True)
	for event in state["audit"]:
		if event["action"] == "return_service" and event["details"]["id"] == key:
			if event["details"]["reason"] != reason or event["by"] != frappe.session.user:
				terms.denied()
			return request.name
	progress = order_progress(request, state, po, include_finance=False)
	if not progress.get("can_accept"):
		terms.fail("Select a service purchase order.")
	return rec.persist(
		request, state, "return_service", id=key, reason=reason, order=po.name, accepted=progress["accepted"]
	)
