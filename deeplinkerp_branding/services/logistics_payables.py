"""Approved charges are reserved once across operations payments and service purchases."""

import csv
import json
import re
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from io import StringIO

import frappe
from frappe import _
from frappe.utils import today
from frappe.utils.caching import request_cache

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import STAGES, load

from . import logistics_costs as logistics
from . import operations as op
from . import procurement_demand_approval as demand
from . import procurement_group as group
from . import procurement_group_routes as routes
from . import procurement_service_costs as costs
from . import procurement_services as services
from . import procurement_sourcing as sourcing
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_payment_service as payment
from .logistics_request import _money, allocate_freight
from .operations import FINANCE
from .purchase_repost_boundary import procurement_entry

MODES = {"advance": "预付", "delivery": "到付", "monthly": "月结"}
SHIPMENT = "DLP Shipment"
MAX_PAYMENT_LINES = 100
DIRECT_FEES = {
	"clearance_fee": "清关费",
	"tax_certificate": "进口税费",
	"bill": "运费",
	"destination_delivery": "当地配送费",
	"express_surcharge": "快递附加费",
	"other_inspection": "海关查验费",
	"other_port_misc": "港口杂费",
	"other_custom": "其他物流费",
}


def can_view():
	return bool(
		frappe.has_permission(SHIPMENT, "read")
		and (
			routes.buyer()
			or (set(frappe.get_roles()) & FINANCE and frappe.has_permission("Purchase Invoice", "read"))
		)
	)


def can_request(scope=None):
	return bool(can_view() and routes.buyer() and rec.can_write() and (scope or op._scope()).companies)


def _eligible(doc):
	return (
		not doc.archive
		and doc.stage in STAGES[2:]
		and doc.approval == "已通过"
		and not doc.oa_root
		and not doc.oa_batch
		and doc.decided_by
		and doc.decided_by != doc.owner
	)


def _requests(*, lock=False):
	"""Get settled and open reservations, including ones the viewer must not open."""
	return frappe.db.sql(
		"""
		SELECT name, title, due_date, owner, eligible, currency, company, beneficiary_company,
			group_request, source_type, source_name, status, payload
		FROM `tabDLP Sourcing Request` WHERE JSON_CONTAINS_PATH(payload, 'one', '$.service')
		ORDER BY name
	"""
		+ (" FOR UPDATE" if lock else ""),
		as_dict=True,
	)


def _bills(requests):
	for req in requests:
		state = json.loads(req.payload)
		if bill := state.get("freight_bill"):
			yield req, state, bill


def _payments(*, lock=False, sheets=(op.FREIGHT_SHEET,), wait=True):
	# Include returned and paid requests. A return is corrected on its original OP number.
	table = frappe.qb.DocType(op.SOURCE)
	query = frappe.qb.from_(table).select(
		table.name, table.source_system, table.source_json, table.source_version
	)
	query = query.where(
		(table.source_system == op.ORIGIN) & table.source_sheet.isin(sheets) & table.name.like("OP-%")
	).orderby(table.name)
	return (op._open(row) for row in (query.for_update(nowait=not wait) if lock else query).run(as_dict=True))


def proof_in_use(attachment, file, *, replacing=None):
	# A returned application may have moved the original proof into a prior approval snapshot.
	def uses(doc):
		return doc.get("proof") == file or (doc.get("freight") or {}).get("support") == attachment

	try:
		# Payment corrections can hold the request lock before taking our batch lock. Never wait in reverse.
		for doc in _payments(lock=True, wait=False):
			if replacing and doc.get("id") == replacing:
				continue
			if uses(doc) or any(uses(event.get("previous") or {}) for event in doc.get("history", [])):
				return True
		return False
	except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
		frappe.throw(_("付款申请正在更新，请稍后重新打开运单核对"))


def resubmit_proof(doc, scope):
	"""Only operations.decide supplies the locked request. Never rebuild a payment from client fields."""
	from . import logistics_arrival as arrival

	old = op._stored_proof(doc)
	new = arrival._expense_file(payment=doc)
	filename = frappe.request.files["evidence"].filename
	op._check(
		new.content_hash
		and new.content_hash != old.content_hash
		and all(r["hash"] != new.content_hash for r in doc.get("invoices", [])),
		"请选择与原凭证及发票不同的文件",
		"Elige un archivo diferente del comprobante anterior y de las facturas.",
	)
	previous = {k: doc[k] for k in ("applicant", "proof", "proof_hash", "proof_owner", "file") if k in doc}
	previous["freight"] = {"support": doc["freight"].get("support")}
	bill = doc["freight"]
	if bill.get("support") and not arrival.replace_payment_proof(doc, old, new, filename):
		# A shared/confirmed logistics original remains authoritative for its other uses.
		# This payment and all linked trips now show the new proof under this OP only.
		bill["retained_support"] = bill.pop("support")
	doc.update(
		proof=new.name, proof_owner=scope.user, proof_hash=new.content_hash, file=filename, flow="finance"
	)
	op._stored_proof(doc)
	del doc["proof_return"], doc["reason"]
	for part in doc["parts"]:
		part["status"] = "pending"
		del part["note"], part["reviewer"]
	return op._save(doc, "corrected", previous=previous, stage="finance", proof_change=True)


def _reserved(requests, exclude=None):
	for _req, _state, bill in _bills(requests):
		yield bill
	for doc in _payments(lock=True):
		if doc["id"] != exclude:
			yield doc["freight"]


def guard_withdrawal(name):
	for bill in _reserved(_requests(lock=True)):
		if any(line["name"] == name for line in bill["lines"]):
			frappe.throw(_("本票已有物流结算申请，请先核对服务订单和预付款。"))


def _charges(doc, *, include_missing=False):
	"""Use the same dynamic keys as the receiving drawer. A quote fills only the freight gap."""
	data = json.loads(doc.transport_data or "{}")
	quote = data["quotes"][data["choice"]] if data.get("choice") is not None else {}
	values, labels, blocked = {}, {}, False
	if doc.cost_batch:
		if not costs.can_access(batch=doc.cost_batch):
			return []
		batch = costs._batch(doc.cost_batch)
		version, mode, source = frappe.db.get_value(
			costs.BATCH, batch, ["current_version", "transport_mode", "source_type"]
		)
		view, _editable = logistics.receiving_fees(batch, version)
		values = view.get("values", {})
		labels = dict(logistics.receiving_slots(mode).values())
		blocked = (
			not view
			or source != "manual"
			or bool(
				frappe.db.exists(
					"Overseas Cost Audit Log", {"batch": batch, "field_name": ["like", "gastos:%"]}
				)
			)
		)
	if not doc.cost_batch:
		values["bill"] = {}
		if include_missing:
			for slot in ("clearance_fee", "tax_certificate", "destination_delivery"):
				values[slot] = {"editable": True}
				labels[slot] = DIRECT_FEES[slot]
	rows = []
	for key, fee in values.items():
		if fee.get("status") in ("NOT_INCURRED", "INCLUDED"):
			continue
		amount = fee.get("amount")
		currency = fee.get("currency")
		if key == "bill" and amount in (None, ""):
			amount, currency = data.get("estimate", quote.get("amount")), quote.get("currency")
		if key != "bill" and not amount and not fee.get("editable"):
			continue
		label = labels.get(key) or fee.get("label") or _("运费")
		if any(word in label.casefold() for word in ("保证金", "押金", "garantía", "garantia", "deposit")):
			continue
		rows.append(
			dict(
				name=doc.name,
				key=key,
				label=label,
				tracking=doc.tracking or doc.bill or doc.containers,
				company=doc.company,
				carrier=doc.forwarder or doc.carrier,
				arrived=doc.stage == "已到厂",
				quote=quote.get("amount") if key == "bill" else None,
				quote_currency=quote.get("currency"),
				splits=data.get("splits") if quote else None,
				amount=amount,
				currency="CNY" if currency == "RMB" else currency,
				actual=fee.get("status") == "ACTUAL",
				blocked=blocked or bool(fee and not fee.get("editable") and fee.get("status") != "ACTUAL"),
				revision=rec.key_for(
					"shipment-charge", rec.encode([str(doc.modified), key, fee, amount, currency])
				),
			)
		)
	return rows


def _manual_match(doc, requests):
	refs = {x for x in [doc.name, doc.tracking, doc.bill, doc.containers] if x}
	for req in requests:
		state = json.loads(req.payload)
		if state.get("freight_bill"):
			continue
		src = state.get("cost_assignment") or state.get("service") or {}
		if (doc.cost_batch and src.get("cost_batch") == doc.cost_batch) or (state.get("service") or {}).get(
			"reference"
		) in refs:
			return True
	return False


def _invoice(order, *, lock=False):
	"""A single full service acceptance and its invoice must cover exactly this statement."""
	names = set(
		frappe.get_all(
			"Purchase Invoice Item", filters={"purchase_order": order, "docstatus": 1}, pluck="parent"
		)
	)
	if len(names) == 1:
		doc = frappe.get_doc("Purchase Invoice", names.pop(), for_update=lock)
		if (
			doc.has_permission("read")
			and doc.docstatus == 1
			and not doc.is_return
			and len(doc.items) == 1
			and doc.items[0].purchase_order == order
			and not frappe.db.exists("Purchase Invoice", {"return_against": doc.name, "docstatus": 1})
		):
			return doc


def _progress(req, state, bill):
	result = dict(
		request=req.name,
		reference=bill["reference"],
		supplier=bill["supplier"],
		company=req.company,
		mode=bill["mode"],
		currency=bill["currency"],
		total=bill["total"],
		advance=bill["advance"],
		lines=[{k: row[k] for k in ("name", "tracking", "label", "amount")} for row in bill["lines"]],
		written=bool(state.get("freight_cost")),
	)
	result["stage"] = {"Pending Approval": "待选商审批", "Rejected": "选商已驳回", "Ordered": "已转订单"}.get(
		req.status,
		{"Pending": "需求待审", "Approved": "待确认报价", "Returned": "需求已退回"}.get(
			state[demand.KEY]["state"], "待核对"
		),
	)
	if req.status != "Ordered":
		result["quote"] = bool(
			req.status == "Sourcing"
			and demand.approved(req, state)
			and routes.buyer()
			and rec.can_write()
			and rec.can_quote(req, state)
		)
		return result
	order = frappe.db.get_value(rec.ORDER_LINK, {"parent": req.name}, "purchase_order")
	if not order or not frappe.has_permission("Purchase Order", "read", doc=order):
		return result
	po = payment._read(
		"Purchase Order",
		order,
		{"advance_paid", "docstatus", "per_received", "currency", "party_account_currency"},
	)
	result.update(
		order=order, paid_advance=po.advance_paid, advance_currency=po.party_account_currency or po.currency
	)
	result["stage"] = "订单草稿" if not po.docstatus else "待验收" if po.docstatus == 1 else "订单已取消"
	if po.docstatus != 1:
		return result
	if po.per_received >= 100:
		result["stage"] = "待建应付"
	elif Decimal(bill["advance"]) and not po.advance_paid:
		result["stage"] = "待预付"
	if frappe.has_permission("Purchase Invoice", "read") and payment.can_read_fields(
		"Purchase Invoice", {"currency", "outstanding_amount", "credit_to", "items", "party_account_currency"}
	):
		if invoice := _invoice(order):
			unpaid = invoice.outstanding_amount
			result.update(
				invoice=invoice.name,
				outstanding=unpaid,
				account_currency=invoice.party_account_currency or invoice.currency,
				stage="待付款" if unpaid else "已结清",
			)
			if not unpaid and not result["written"] and costs.can_access("write"):
				from overseas_costing.services.fee_service import can_verify_fees

				result["can_write_cost"] = can_verify_fees()
	return result


def _payment_progress(doc, scope):
	bill = doc["freight"]
	view = next(
		(
			k
			for k in ("mine", "review", "desk")
			if op._visible(doc, scope, k)
			and (k == "mine" or op._status(doc) == {"review": "review", "desk": "ready"}[k])
		),
		None,
	)
	stage = {"pending": "付款审批中", "approved": "待付款", "back": "付款已退回", "paid": "已付款"}[
		doc["parts"][0]["status"]
	]
	stage = {"split": "分摊确认", "payment": "付款审批", "finance": "财务审核", "cashier": "出纳登记"}.get(
		doc.get("flow"), stage
	)
	if doc.get("flow") == "payment" and doc.get("first_payment_by"):
		stage = "付款审批 · 集团复核"
	result = dict(
		operation=doc["id"],
		mode=bill["mode"],
		stage=stage,
		lines=[{k: row[k] for k in ("name", "tracking", "label")} for row in bill["lines"]],
	)
	# An authorized shipment alone never grants access to an Operations payment's details.
	if view == "review" and doc.get("flow") == "split":
		result["view"] = view
		return result
	if not view and not (set(frappe.get_roles()) & op.FINANCE and doc["payer"] in scope.companies):
		return result
	result.update(
		reference=bill["reference"],
		company=bill["company"],
		supplier=bill["supplier"],
		currency=bill["currency"],
		total=bill["total"],
		written=bool(doc.get("freight_cost")),
		view=view,
	)
	for row, item in zip(result["lines"], bill["lines"], strict=True):
		row["amount"] = item["amount"]
		row["company"] = item.get("company")
	if doc.get("proof_return"):
		result["stage"] = "待更换凭证"
	if view and doc.get("proof"):
		result["proof_name"] = doc["file"]
		result["proof_only"] = bool(bill.get("retained_support"))
	if bill["mode"] == "direct" and view == "mine" and not doc.get("proof_return") and can_request(scope):
		result["can_link"] = True
	if stage == "已付款" and bill["mode"] != "direct" and not result["written"] and costs.can_access("write"):
		from overseas_costing.services.fee_service import can_verify_fees

		result["can_write_cost"] = can_verify_fees()
	return result


def _history_batches(batch=None):
	"""Historical approval and allocation evidence never imply a bank payment or a debt."""
	if not costs.can_access():
		terms.denied()
	from overseas_costing.services.logistics_settlement.runtime import installed

	# The archive fields source_type and source_approval_no can have a higher permission level.
	# List only readable batch fields, then narrow that scope to linked logistics approvals.
	if not installed():
		return []
	filters = {"source_approval_status": "COMPLETED"}
	if batch:
		filters["name"] = batch
	rows = frappe.get_list(
		costs.BATCH,
		filters=filters,
		fields=[
			"name",
			"batch_no",
			"waybill_no",
			"sea_bill_no",
			"container_no",
			"current_version",
			"source_created_at",
			"subsidiary_code",
			"transport_mode",
			"source_creator_name",
		],
		order_by="source_created_at desc, name desc",
		limit=0,
	)
	if not rows:
		return []
	visible = {row.name: row for row in rows}
	for name, approved, invalid, uid, creator, approval_no, corp in frappe.db.sql(
		"""
		SELECT m.batch, JSON_VALUE(s.data, '$.approved'), JSON_VALUE(s.data, '$.invalid'),
			JSON_VALUE(s.data, '$.raw.originatorUserId'), JSON_VALUE(s.data, '$.raw.originatorUserName'),
			JSON_VALUE(s.data, '$.approval_no'), s.corp
		FROM oc_ls_batch_map m JOIN oc_ls_source s ON s.id=m.source_id
		WHERE m.batch IN %s AND JSON_VALUE(s.data, '$.deleted_at') IS NULL
			AND JSON_VALUE(s.data, '$.kind') = 'logistics'
	""",
		(tuple(visible),),
	):
		row = visible[name]
		row.approved = approved in ("1", "true", 1) and invalid in ("0", "false", 0)
		row._approval = approval_no
		row._corp = corp
		# Older imports put the DingTalk user ID in the name field and sometimes used the approval as a waybill.
		label = (row.source_creator_name or "").strip()
		if label and (label.isdecimal() or label == uid):
			person = (creator or "").strip()
			row.source_creator_name = (
				person if label == uid and person != uid and not person.isdecimal() else ""
			)
		if approval_no and row.waybill_no == approval_no:
			row.waybill_no = ""
	return [row for row in rows if "approved" in row]


def _payee(value):
	# The OA beneficiary field can include bank details on subsequent lines.
	from .purchase_approval_supplier import payee_organization

	line = (value or "").partition("\n")[0].strip()
	line = re.sub(r"^(账户名|户名|受益人|beneficiario)\s*[:：]\s*", "", line, flags=re.I)
	return payee_organization(line) or (
		line if re.fullmatch(r"[\u3400-\u9fff（）()·A-Za-z -]{2,55}分公司", line) else ""
	)


def _unpriced_fees(row):
	"""Expose editable empty slots on one selected waybill without posting a cost estimate."""
	if not row.approved or not row.current_version:
		return
	view, _editable = logistics.receiving_fees(row.name, row.current_version)
	for key, (slot, label) in logistics.receiving_slots(row.transport_mode).items():
		value = view.get("values", {}).get(slot, {})
		if not value.get("editable") or value["status"] not in ("MISSING", "ESTIMATED"):
			continue
		if value.get("amount") and Decimal(str(value["amount"])) != 0:
			continue
		fees = row.setdefault("fees", [])
		existing = [f for f in fees if f["key"] == key]
		if any(f["bound"] or f["final"] or f["actual"] or Decimal(f["amount"]) != 0 for f in existing):
			continue
		fee = dict(
			key=key,
			label=label,
			bound=False,
			final=False,
			actual=False,
			unpriced=True,
			amount="0",
			currency="CNY" if value["currency"] == "RMB" else value["currency"],
			revision=rec.key_for("shipment-charge", rec.encode([row.name, key, view["revision"]])),
		)
		if not existing:
			fees.append(fee)
		elif len(existing) == 1:
			existing[0].update(fee)


def _history(batches=None, *, fill=False):
	from .operating_oa_source import application_id

	visible = {r.name: r for r in (_history_batches() if batches is None else batches)}
	if not visible:
		return []
	# Read the current costing version in bulk. OA's headline currency can differ from tax currency.
	rules = "Overseas Cost Allocation Rule"
	if frappe.has_permission(rules, "read"):
		for fee in frappe.get_list(
			rules,
			filters={
				"batch": ["in", list(visible)],
				"is_active": 1,
				"is_enabled": 1,
				"amount_status": ["in", ["ACTUAL", "ESTIMATED"]],
			},
			fields=[
				"batch",
				"version",
				"expense_category",
				"currency",
				"amount",
				"amount_status",
				"logical_fee_key",
				"included_in_fee_key",
				"source_binding_id",
				"is_final",
				"modified",
			],
			order_by="priority_no, name",
			limit=0,
		):
			row = visible[fee.batch]
			if (
				not row.approved
				or not fee.version
				or row.current_version != fee.version
				or fee.amount is None
			):
				continue
			if fee.included_in_fee_key:
				continue
			row.setdefault("fees", []).append(
				dict(
					label=fee.expense_category,
					amount=str(fee.amount),
					key=fee.logical_fee_key,
					bound=bool(fee.source_binding_id),
					final=bool(fee.is_final),
					revision=rec.key_for(
						"shipment-charge",
						rec.encode(
							[
								fee.batch,
								fee.version,
								fee.logical_fee_key,
								fee.modified,
								fee.amount,
								fee.amount_status,
								fee.currency,
								row._approval,
								row.waybill_no,
							]
						),
					),
					currency="CNY" if fee.currency == "RMB" else fee.currency,
					actual=fee.amount_status == "ACTUAL",
				)
			)
	# Only the batch link is shared. Project beneficiary names under the source's own read scope.
	links = {}
	admin = frappe.session.user == "Administrator"
	for name, approval, corp, instance, payee, fee_key in frappe.db.sql(
		"""
		SELECT c.batch, JSON_VALUE(c.data, '$.approval_no'), JSON_VALUE(s.data,'$.corp'),
			JSON_VALUE(s.data,'$.instance'), IF(%s, JSON_VALUE(s.data,'$.fields."收款人beneficiario"'), NULL),
			JSON_VALUE(c.data,'$.logical_fee_key')
		FROM oc_ls_payment_claim c LEFT JOIN oc_ls_source s ON s.id=c.source_id
			AND JSON_VALUE(s.data,'$.snapshot')=JSON_VALUE(c.data,'$.source_snapshot')
			AND JSON_VALUE(s.data,'$.deleted_at') IS NULL AND JSON_VALUE(s.data,'$.invalid')='0'
			AND JSON_VALUE(s.data,'$.approved')='1'
		WHERE c.status='active' AND c.batch IN %s UNION
		SELECT batch, JSON_VALUE(data, '$.approval_no'), NULL, NULL, NULL, NULL FROM oc_ls_freight_claim WHERE batch IN %s
	""",
		(int(admin), tuple(visible), tuple(visible)),
	):
		row = visible[name]
		row.setdefault("_claims", []).append((fee_key, approval, bool(instance)))
		if approval and approval not in row.get("references", []):
			row.setdefault("references", []).append(approval)
		if corp and instance:
			if admin:
				if company := _payee(payee):
					row.setdefault("payees", set()).add(company)
			else:
				source = application_id(dict(corp_id=corp, process_instance_id=instance))
				links.setdefault(source, set()).add(name)
	if links and frappe.has_permission(op.SOURCE, "read"):
		for source in frappe.get_list(
			op.SOURCE,
			filters={"source_system": "dingtalk-oa", "source_id": ["in", list(links)]},
			fields=["source_id", "payee_name"],
			limit=0,
		):
			if company := _payee(source.payee_name):
				for name in links[source.source_id]:
					visible[name].setdefault("payees", set()).add(company)
	templates = {}
	for row in visible.values():
		row.payees = sorted(row.get("payees", []))
		if fill and frappe.has_permission(rules, "read"):
			_unpriced_fees(row)
		if row.transport_mode and row.get("fees"):
			if row.transport_mode not in templates:
				templates[row.transport_mode] = logistics.receiving_slots(row.transport_mode)
			for fee in row.fees:
				fee["slot"] = templates[row.transport_mode].get(fee["key"], (fee["key"],))[0]
		row.pop("current_version", None)
	return list(visible.values())


@frappe.whitelist(methods=["GET"])
def history_files(batch: str, panel: int = 0, review: int = 0):
	"""Only existing, accessible support files. Never prepare or download from OA on a page open."""
	if not can_view() or not batch:
		terms.denied()
	rows = _history_batches(costs._batch(batch))
	if len(rows) != 1:
		terms.denied()
	row = rows[0]
	files = _files(row)
	if not panel:
		return files
	result = _tracking_panel(row, files)
	if review:
		result["review"] = _review_context(row)
	return result


def _tracking_panel(row, files):
	from . import logistics_arrival as arrival

	# A carrier can reuse the same number. Only an authorized, exact ledger key may open the editor.
	native = frappe.get_list(
		SHIPMENT, or_filters={"oa_batch": row.name, "cost_batch": row.name}, pluck="name", limit=2
	)
	if len(native) > 1:
		return dict(row={}, info={}, files=files)
	key = "shipment:" + native[0] if native else "batch:" + row.name
	try:
		tracking = arrival._visible(key)
	except frappe.PermissionError:
		return dict(row={}, info={"shared": bool(logistics._shared_approval(row.name))}, files=files)
	if arrival._batch(tracking) != row.name or (
		row._approval and tracking.get("approval_no") != row._approval
	):
		terms.denied()
	info = arrival._panel(tracking)
	info["shared"] = bool(tracking.get("shared_approval"))
	if not row.approved:
		info["upload"] = False
	# The route shares the tracking drawer, without the purchase, receipt and editing controls.
	fields = (
		"key",
		"batch",
		"tracking",
		"mode",
		"stage",
		"carrier",
		"forwarder",
		"gross_kg",
		"approval_no",
		"approval_progress",
		"node",
		"bucket",
		"status",
		"scan",
		"scans",
		"dhl",
		"dhl_tracks",
		"forwarder_track",
		"eta",
		"signed_on",
		"delivered_on",
		"handoff_on",
		"departed_on",
		"arrived_on",
		"cleared_on",
		"picked_on",
		"loaded_on",
		"milestones",
		"oa_receipt",
	)
	return dict(row={k: tracking[k] for k in fields if k in tracking}, info=info, files=files)


def _files(row):
	dt = "Overseas Cost Attachment"
	if not frappe.has_permission(dt, "read"):
		return []
	files = frappe.get_list(
		dt,
		filters={"batch": row.name, "version": row.current_version},
		fields=["file_name", "file_url"],
		order_by="creation, name",
		limit=0,
	)
	urls = {f.file_url for f in files if f.file_url and f.file_url.startswith("/private/files/")}
	available = (
		set(
			frappe.get_list(
				"File", filters={"file_url": ["in", list(urls)], "is_private": 1}, pluck="file_url", limit=0
			)
		)
		if urls and frappe.has_permission("File", "read", throw=False)
		else set()
	)
	return [
		dict(name=f.file_name, url=f.file_url if f.file_url in available else "")
		for f in files
		if f.file_name
	]


def _support_files(batches, *, selected=None):
	"""Only the current batch's manually supplied private documents can be reused on a payment."""
	dt = "Overseas Cost Attachment"
	if not batches or not frappe.has_permission(dt, "read") or not frappe.has_permission("File", "read"):
		return {}
	versions = dict(
		frappe.get_all(
			costs.BATCH,
			filters={"name": ["in", list(batches)]},
			fields=["name", "current_version"],
			as_list=True,
			limit=0,
		)
	)
	filters = {"batch": ["in", list(batches)], "source_type": "Manual"}
	if selected:
		filters["name"] = selected
	fields = ["name", "file_url", "file_name", "batch", "version"]
	if selected:
		fields.append("parse_result_json")
	query = frappe.get_list(dt, filters=filters, fields=fields, limit=0, run=False)
	# Lock the current selection, even if an earlier read saw a now replaced document.
	docs = {
		d.name: d
		for d in (query.for_update() if selected else query).run(as_dict=True)
		if d.version and d.version == versions.get(d.batch) and d.file_name
	}
	if not docs:
		return {}
	files = frappe.get_list(
		"File",
		filters={
			"attached_to_doctype": dt,
			"attached_to_name": ["in", list(docs)],
			"is_private": 1,
			"is_folder": 0,
			"file_size": ["between", [1, 5 * 1024 * 1024]],
		},
		fields=["name", "attached_to_name", "file_url", "file_name", "owner"],
		limit=0,
	)
	return {
		d.name: (d, f)
		for f in files
		if (d := docs.get(f.attached_to_name))
		and d.file_url == f.file_url
		and (f.file_url or "").startswith("/private/files/")
		and (f.file_name or "").lower().endswith((".pdf", ".png", ".jpg", ".jpeg"))
	}


def _bind_support(doc, freight, previous, selected):
	if support := freight.get("support"):
		op._check(not doc.get("proof") and isinstance(support, str))
		support, _, expected = support.partition("~")
		batches = {line["name"][6:] for line in selected if line["name"].startswith("batch:")}
		options = _support_files(batches, selected=support)
		op._allow(support in options)
		source, file = options[support]
		# Legacy selectors had only the attachment ID. A correction keeps that ID but changes its File.
		op._check(
			expected == file.name
			or (
				not expected
				and not (frappe.parse_json(source.get("parse_result_json") or "{}") or {}).get(
					"payment_revision"
				)
			),
			"随单凭证已更换，请刷新后重新选择",
			"El comprobante cambió. Actualiza y vuelve a elegirlo.",
		)
		proof = op._proof(file.name, owner=file.owner, attachment=support)
		proof.check_permission("read")
		op._allow(proof.content_hash and proof.file_url == source.file_url)
		doc.update(
			proof=file.name, proof_owner=file.owner, proof_hash=proof.content_hash, file=source.file_name
		)
		doc["freight"]["support"] = support
	elif previous and previous["freight"].get("support") and doc.get("proof") == previous.get("proof"):
		doc["freight"]["support"] = previous["freight"]["support"]


def _bank_movements():
	# Match on the server. No account numbers, descriptions or raw bank rows leave this boundary.
	# A journal created by OA alone is not evidence of a bank withdrawal.
	if frappe.db.exists("DocType", "CN Bank Journal Source"):
		yield from frappe.db.sql("""
			SELECT j.name, j.company, j.currency, j.amount, j.posting_date,
				GROUP_CONCAT(DISTINCT r.approval_number SEPARATOR ' '),
				CONCAT_WS(' ', j.summary, j.remarks, j.reference_number, j.dingtalk_approval_number)
			FROM `tabCN Cash Journal Entry` j
			JOIN `tabCN Bank Journal Source` s ON s.entry=j.name AND s.book=j.custom_budget_journal_book AND s.source='Import'
			LEFT JOIN `tabCN Bank Journal Reference` r ON r.entry=j.name AND r.book=s.book
			WHERE j.direction='expense' AND IFNULL(j.custom_budget_journal_void,0)=0 AND j.amount>0 AND j.docstatus<2
			GROUP BY j.name
		""")
	if frappe.db.exists("DocType", "Bank Transaction"):
		yield from frappe.db.sql("""
			SELECT t.name, a.company, t.currency, t.withdrawal, t.date, NULL,
				CONCAT_WS(' ', t.description, t.reference_number)
			FROM `tabBank Transaction` t JOIN `tabBank Account` a ON a.name=t.bank_account
			WHERE t.docstatus=1 AND t.withdrawal>0
		""")


def _reviewed_aliases(rows):
	"""Additional whole guides on approved packing links are blocking evidence only, never a payment key."""
	from . import logistics_packing as packing
	from .logistics_import import REGISTER_FOLDER, _display_rows

	if not packing.available():
		return
	linked = {"batch:" + r.name: r for r in rows if r.approved and r._approval}
	if not linked:
		return
	files = frappe.db.sql(
		"""
		SELECT DISTINCT p.source_name FROM `tabDLP Packing Sheet` p
		JOIN `tabFile` f ON f.name=p.source_name AND f.is_private=1 AND f.folder=%s
		WHERE p.source_type='File' AND JSON_VALUE(p.sheet_data,'$.decision.link') IN %s
	""",
		(REGISTER_FOLDER, tuple(linked)),
	)
	for (name,) in files:
		file = frappe.get_doc("File", name)
		for sheet in packing.working_rows(file, _display_rows(file.get_content())):
			decision = sheet["decision"]
			row = linked.get(decision.get("link"))
			proof = decision.get("oa") or {}
			if not row or decision.get("follow") or row._approval != proof.get("number"):
				continue
			yield dict(
				key=row.name,
				tracking=sheet.get("tracking"),
				containers=sheet.get("containers"),
				waybill=sheet["fields"].get("tracking"),
			)


def _evidence(rows):
	"""Resolve exact identifiers only. Repeated amounts, names and dates do not link shipments."""
	from .logistics_gastos import IDENTIFIER, _index

	guides = [
		dict(
			key=r.name,
			waybill=r.waybill_no,
			bill=r.sea_bill_no,
			containers=r.container_no,
			approval_no=r._approval,
		)
		for r in rows
	]
	index = _index([*guides, *_reviewed_aliases(rows)])

	hits, holds = defaultdict(set), set()

	def matches(text, number=None):
		matched = set()
		for token in IDENTIFIER.findall((text or "").upper()):
			for key in index.get(token, ()):
				matched.add(key)
				if number:
					hits[key, number].add(token)
		return matched

	# Supplemental OA references can be in the expense form even before adoption in costing.
	hints, sources, registered = defaultdict(set), {}, set()
	# General expenses can predate the dedicated freight route. Never inspect payroll or BU transfers.
	for doc in _payments(sheets=("pay", "claim", "operations:purchase")):
		for text in [doc.get("basis"), *(r[2] for r in doc.get("lines", []))]:
			for name in matches(text):
				hints[name].add(doc["id"])
				holds.add(name)
	for batch, field in frappe.db.sql(
		"""
		SELECT batch, field_name FROM `tabOverseas Cost Audit Log`
		WHERE batch IN %s AND field_name LIKE 'gastos:%%'
	""",
		(tuple(r.name for r in rows),),
	):
		hints[batch].add(field.removeprefix("gastos:"))
		holds.add(batch)
	from overseas_costing.services.logistics_settlement.model import number as parse_number

	approvals = {}
	for doc in _expense_sources():
		number = doc.approval_no
		for name in matches(doc.form, number) | matches(doc.linked, number):
			hints[name].add(number)
		doc.amount = parse_number(doc.amount)
		doc.approved = doc.approved in ("1", "true", 1)
		# A reused number is not enough to identify an approval.
		approvals[number] = None if number in approvals else doc
	for number, company, amount, currency, summary, remark, state, paid in frappe.db.sql("""
		SELECT JSON_VALUE(s.source_json,'$.approval_no'), s.company, s.amount, s.currency, s.summary,
			JSON_VALUE(s.source_json,'$.remark'), s.approval_state,
			EXISTS(SELECT 1 FROM `tabOperating Expense Payment` p WHERE p.source=s.name AND p.status='Registered')
		FROM `tabOperating Expense Source` s WHERE s.source_system='dingtalk-oa'
			AND s.application_type IN ('payment','reimbursement')
	"""):
		if not number:
			continue
		for name in matches(summary, number) | matches(remark, number):
			hints[name].add(number)
		if paid:
			registered.add(number)
		if number in sources or state != "eligible" or not company or not amount:
			sources[number] = None
		else:
			sources[number] = (company, currency, payment.amount(amount))

	refs = {a for r in rows for a in r.get("references", [])}
	refs.update(a for numbers in hints.values() for a in numbers if a)
	bank, signals = defaultdict(list), set()
	for _entry, company, currency, amount, day, links, note in _bank_movements():
		linked = set((links or "").split())
		tokens = linked | set(IDENTIFIER.findall((note or "").upper()))
		signals.update(matches(note))
		for ref in refs.intersection(tokens):
			# Compare the complete payment application, never a single line of a monthly statement.
			exact = (
				linked == {ref}
				and refs.intersection(tokens) == {ref}
				and sources.get(ref) == (company, currency, payment.amount(amount))
			)
			bank[ref].append(str(day) if exact else "")
	# The MX DHL applications list individual waybills in comments, outside the form.
	# Check reviewed aliases as well, without transferring the claim to unrelated freight.
	customs = {name: claim for guide, claim in _clearance_claims().items() for name in index.get(guide, ())}
	return frappe._dict(
		hints=hints,
		bank=bank,
		signals=signals,
		registered=registered,
		hits=hits,
		holds=holds,
		approvals=approvals,
		customs=customs,
	)


@request_cache
def _clearance_claims():
	"""Use the same reconciled guide breakdown as Logistics → Review expenses, including pending OA."""
	if "overseas_costing" not in frappe.get_installed_apps():
		return {}
	from . import logistics_gastos as gastos

	output = frappe.db.get_value(
		"Integration Request",
		{"integration_request_service": gastos.SERVICE, "owner": "Administrator"},
		"output",
		order_by="creation desc",
	)
	if not output:
		return {}
	admin = frappe.session.user == "Administrator"
	reviewer = admin or gastos.can_review()
	claims = {}
	for report in json.loads(output):
		parts = report.get("guides")
		if not parts or report["status"] not in ("pending", "linked", "review", "failed"):
			continue
		companies = {p.get("company") for p in parts}
		visible = admin or (reviewer and all(c and routes.scope_allows(c) for c in companies))
		state = "oa_pending" if report["status"] == "pending" else "oa_claim"
		for part in parts:
			claims[_normalized(part["guide"])] = (state, report["approval"] if visible else "")
	return claims


REVIEW_PREFIX = "freight-review:"


def _expense_sources():
	"""Same archive and financial summary as the cost workbench's find_expenses."""
	return frappe.db.sql(
		"""
		SELECT corp, instance, JSON_VALUE(data,'$.approval_no') AS approval_no,
			JSON_VALUE(data,'$.snapshot') AS snapshot, JSON_VALUE(data,'$.title') AS title,
			JSON_VALUE(data,'$.raw.createTime') AS created, JSON_VALUE(data,'$.status') AS status,
			JSON_VALUE(data,'$.approved') AS approved, JSON_VALUE(data,'$.currency') AS currency,
			COALESCE(JSON_VALUE(data,'$.amount'),
				JSON_VALUE(data,'$.fields."本次申请付款总额Importe total del pago solicitado"')) AS amount,
			JSON_QUERY(data,'$.fields') AS form, JSON_QUERY(data,'$.related') AS linked
		FROM oc_ls_source WHERE kind='expense'
			AND JSON_VALUE(data,'$.deleted_at') IS NULL AND JSON_VALUE(data,'$.invalid')='0'
			AND (JSON_VALUE(data,'$.approved')='1' OR JSON_VALUE(data,'$.status')='RUNNING')
	""",
		as_dict=True,
	)


def _source_detail(doc, tokens):
	from overseas_costing.services.logistics_settlement.freight_runtime import financial_summary

	summary = financial_summary(doc)
	detail = dict(
		number=doc.approval_no,
		title=summary["title"],
		approved=summary["approved"],
		date=(doc.created or "")[:10],
		amount=summary["amount"],
		matches=sorted(tokens),
		currency="CNY" if summary["currency"] == "RMB" else summary["currency"],
		url=summary["open_url"],
	)
	# Batch access grants the financial summary only. Never forward the raw form or bank fields.
	if frappe.session.user == "Administrator":
		form = json.loads(doc.form or "{}")
		detail["payee"] = _payee(
			form.get("收款人beneficiario") or form.get("物流服务商Proveedor de servicios logísticos")
		)
		memo = next(
			(
				v
				for k, v in form.items()
				if k.startswith(("付款事由", "规格明细需求说明", "事项说明", "补充说明"))
				and isinstance(v, str)
				and v.strip()
			),
			"",
		)
		detail["memo"] = "\n".join(
			line.strip()
			for line in memo.splitlines()
			if line.strip()
			and not re.search(r"银行|卡号|账号|账户|开户|cuenta|clabe|banco|\d{12,}|://", line, re.I)
		)[:600]
	return detail


def _review_log(rows):
	latest = {}
	for entry in frappe.db.sql(
		"""
		SELECT name, batch, field_name, new_value, creation, operator_name
		FROM `tabOverseas Cost Audit Log` WHERE batch IN %s AND field_name LIKE 'freight-review:%%'
		ORDER BY creation DESC, name DESC
	""",
		(tuple(r.name for r in rows),),
		as_dict=True,
	):
		latest.setdefault((entry.batch, entry.field_name.removeprefix(REVIEW_PREFIX)), entry)
	return latest


def _reviewable_fee(fee, fees, final):
	return bool(
		fee["key"]
		and sum(v["key"] == fee["key"] for v in fees) == 1
		and (not final or fee["actual"])
		and fee["currency"] in ("CNY", "MXN", "USD")
		and not re.search(r"保证金|押金|garant[ií]a|deposit", fee["label"] or "", re.I)
	)


def _apply_review(fee, refs, sources, hits, entry, *, detail):
	# Bind a decision to the exact fee and evidence. A new match or changed approval requires a fresh review.
	proof = [
		(
			a,
			sources[a].instance,
			sources[a].snapshot,
			sources[a].status,
			sources[a].approved,
			sources[a].amount,
			sources[a].currency,
			sorted(hits[a]),
		)
		for a in sorted(refs)
	]
	token = rec.key_for("freight-evidence", rec.encode([fee["revision"], fee["state"], proof]))
	last = json.loads(entry.new_value) if entry else {}
	fee["revision"] = rec.key_for("freight-review", rec.encode([token, entry.name if entry else None]))
	if detail:
		fee["review"] = dict(token=token, references=sorted(refs), direct=fee["state"] == "claimed")
	if last.get("token") != token or last.get("action") == "undo":
		return
	if last.get("action") == "original" and last.get("reference") in refs:
		fee.update(state="original", reference=last["reference"])
	elif last.get("action") == "new" and fee["state"] == "related":
		fee["state"] = "cleared"
	else:
		return
	if detail:
		fee.update(
			reviewed_on=str(entry.creation)[:16], reviewed_by=frappe.utils.get_fullname(entry.operator_name)
		)


def _match_history(rows, requests, payments, *, detail=False):
	"""One entry per cost item. Unknown bank coverage must never be labeled unpaid."""
	if not rows:
		return []
	evidence = _evidence(rows)
	bank, sources = evidence.bank, evidence.approvals
	latest = _review_log(rows)
	operations = defaultdict(dict)
	for doc in payments:
		for line in doc["freight"]["lines"]:
			operations[line["name"]][line["key"]] = (doc, line)
	pending = []
	for row in rows:
		name = "batch:" + row.name
		claims = row.pop("_claims", [])
		approval = row.pop("_approval", None)
		corp = row.pop("_corp", None)
		fees = row.setdefault("fees", [])
		# A request may precede the cost entry. Keep it visible without inventing a posted amount.
		for key, (document, item) in operations[name].items():
			if not any(f["key"] == key for f in fees):
				fees.append(
					dict(
						key=key,
						label=item["label"],
						actual=False,
						amount=None,
						currency=document["cur"],
						bound=False,
						final=False,
					)
				)
		manual = _manual_match(
			frappe._dict(
				name=approval,
				tracking=row.waybill_no,
				bill=row.sea_bill_no,
				containers=row.container_no,
				cost_batch=row.name,
			),
			requests,
		)
		direct = set(row.get("references", []))
		extra = evidence.hints[row.name] - direct
		visible = {a for a in direct | extra if a and corp and sources.get(a) and sources[a].corp == corp}
		matched = {a: evidence.hits[row.name, a] for a in visible}
		if extra:
			row.related = sorted(
				a for a in extra if a and (a in visible or frappe.session.user == "Administrator")
			)
		if detail:
			row.documents = [_source_detail(sources[a], matched[a]) for a in sorted(visible)]
		for f in fees:
			key = f["key"]
			customs = (
				evidence.get("customs", {}).get(row.name) if f.get("slot", key) == "clearance_fee" else None
			)
			bound, final = f.pop("bound"), f.pop("final")
			linked = [(a, valid) for k, a, valid in claims if k == key or not k]
			refs = {a for a, _ in linked if a} | extra
			document, _ = operations[name].get(key, (None, None))
			if document:
				f["state"] = "recorded" if op._status(document) == "paid" else "requested"
			elif not row.approved or (not f.get("unpriced") and payment.amount(f["amount"]) <= 0):
				f["state"] = "excluded"
			elif (
				bound
				and f["actual"]
				and not extra
				and not manual
				and len(linked) == 1
				and linked[0][1]
				and linked[0][0]
				and len(bank[linked[0][0]]) == 1
				and bank[linked[0][0]][0]
			):
				f["state"] = "paid"
				if frappe.session.user == "Administrator":
					f["paid_on"] = bank[linked[0][0]][0]
			elif evidence.registered.intersection(refs):
				f["state"] = "registered"
			elif customs:
				f["state"], f["reference"] = customs
			elif row.name in evidence.signals or any(bank[a] for a in refs):
				f["state"] = "bank"
			elif linked or bound or manual:
				f["state"] = "claimed"
			elif extra:
				f["state"] = "related"
			else:
				f["state"] = "unmatched"
			if f["state"] not in ("unmatched", "claimed", "related"):
				continue
			if not _reviewable_fee(f, fees, final):
				f["state"] = "excluded"
				continue
			if f["state"] != "unmatched":
				# A live claim can only continue on its original approval, never as a second request.
				if (
					manual
					or row.name in evidence.holds
					or not refs
					or not refs <= visible
					or any(not sources[a].snapshot or not sources[a].instance for a in refs)
					or (f["state"] == "claimed" and (extra or len(linked) != 1 or not linked[0][1]))
				):
					continue
				_apply_review(f, refs, sources, matched, latest.get((row.name, key)), detail=detail)
			if f["state"] in ("unmatched", "original", "cleared"):
				pending.append(
					dict(
						name=name,
						key=key,
						slot=f.get("slot", key),
						company=row.subsidiary_code or "",
						carrier="",
						label=f["label"],
						revision=f["revision"],
						actual=f["actual"],
						amount=None if f.get("unpriced") else f["amount"],
						currency=f["currency"],
						tracking=row.waybill_no or row.container_no or row.sea_bill_no,
						historical=True,
						batch_no=row.batch_no,
						blocked=f["state"] == "original",
						state=f["state"],
						reference=f.get("reference"),
					)
				)
	return pending


def _can_review(batch):
	return bool(costs.can_access("write", batch) and (can_request() or set(frappe.get_roles()) & FINANCE))


def _review_context(batch, *, lock=False):
	(row,) = _history([batch])
	_match_history([row], _requests(lock=lock), list(_payments(lock=lock)), detail=True)
	row.can_review = _can_review(row.name)
	return row


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def review_history(batch: str, key: str, revision: str, action: str, reference: str = "", confirmed: int = 0):
	"""Record the operator's decision without altering the original approval, payment or cost."""
	if not can_view() or not _can_review(batch):
		terms.denied()
	batches = _history_batches(costs._batch(batch, "write"))
	if len(batches) != 1:
		terms.denied()
	batch_row = batches[0]
	version = batch_row.current_version
	row = _review_context(batch_row, lock=True)
	fee = next((f for f in row.fees or [] if f["key"] == key and f.get("review")), None)
	if not fee or fee["revision"] != revision:
		terms.fail("费用、原单或付款记录已变化，请刷新后重新核对。")
	review = fee["review"]
	recorded = fee["state"] in ("original", "cleared")
	if (
		confirmed != 1
		or action not in ("original", "new", "undo")
		or recorded != (action == "undo")
		or (action == "original" and reference not in review["references"])
		or (action != "original" and reference)
		or (action == "new" and review["direct"])
	):
		terms.fail("请核对关联单和未付状态。已关联的付款申请只能按原单办理。")
	from overseas_costing.services.calculate_service import _insert_audit_log

	label = {"original": "按原单办理", "new": "线索与本费用无关", "undo": "撤回核对"}[action]
	_insert_audit_log(
		batch_doc_name=row.name,
		version_name=version,
		action_type="EDIT",
		field_name=REVIEW_PREFIX + key,
		action_remark=f"物流应付 · {fee['label']} · {label}",
		new_value=rec.encode(
			dict(**review, action=action, reference=reference, amount=fee["amount"], currency=fee["currency"])
		),
	)
	return dict(batch=row.name, key=key, action=action)


@frappe.whitelist(methods=["GET"])
def worklist(shipment: str = "", history: int = 0, include_history: int = 0, for_payment: int = 0):
	return _worklist(shipment, history, include_history, for_payment)


def _worklist(shipment="", history=0, include_history=0, for_payment=0, *, statement=None):
	if not can_view():
		terms.denied()
	requests = _requests()
	payments = list(_payments())
	if history:
		rows = _history()
		_match_history(rows, requests, payments)
		return {"history": rows}
	bills, reserved, pending, occupied = [], set(), [], set()
	filters = {"approval": "已通过", "stage": ["in", STAGES[2:]], "archive": 0}
	names = set(frappe.get_list(SHIPMENT, filters=filters, pluck="name", limit=0))
	scope = op._scope()
	available = costs.can_access()
	customs = _clearance_claims()
	if statement is not None:
		archive = (
			_history(
				[
					r
					for r in _history_batches()
					if r.approved
					and _normalized(r.waybill_no or r.container_no or r.sea_bill_no) in statement
				],
				fill=True,
			)
			if available
			else []
		)
		for row in archive:
			statement[_normalized(row.waybill_no or row.container_no or row.sea_bill_no)].add(
				"batch:" + row.name
			)
	elif for_payment and shipment.startswith("batch:"):
		op._allow(available and can_request(scope))
		archive = _history(_history_batches(costs._batch(shipment[6:])), fill=True)
	else:
		archive = _history() if include_history and available and not shipment else None
	batches = {"batch:" + row.name for row in archive or []}
	scoped_history = shipment and available
	if statement is not None:
		scoped_history = available
	for doc in payments:
		if doc["freight"]["mode"] == "direct":
			if not shipment:
				progress = _payment_progress(doc, scope)
				if progress.get("view") or progress.get("reference"):
					bills.append(progress)
			continue
		lines = doc["freight"]["lines"]
		reserved.update((r["name"], r["key"]) for r in lines)
		occupied.update(_waybills(lines))
		refs = {r["name"] for r in lines}
		if statement is not None and not refs.intersection(names | batches):
			continue
		if shipment and shipment not in refs:
			continue
		# Even in a single-shipment view, verify access to every guide on the joint payment.
		if scoped_history and any(name.startswith("batch:") and name not in batches for name in refs):
			batches.update("batch:" + row.name for row in _history_batches())
			scoped_history = False
		if refs <= (names | batches):
			bills.append(_payment_progress(doc, scope))
	for req, state, bill in _bills(requests):
		refs = {line["name"] for line in bill["lines"]}
		reserved.update((line["name"], line["key"]) for line in bill["lines"])
		occupied.update(_waybills(bill["lines"]))
		if (not shipment or shipment in refs) and refs <= names and rec.visible(req):
			bills.append(_progress(req, state, bill))
	for name in sorted(names & {shipment} if shipment else names, reverse=True):
		doc = load(name, permission="read")
		if not _eligible(doc):
			continue
		if statement is not None:
			guide = _normalized(doc.tracking or doc.bill or doc.containers)
			if guide not in statement or not routes.scope_allows(doc.company):
				continue
			statement[guide].add(name)
		manual = _manual_match(doc, requests)
		for charge in _charges(doc, include_missing=bool(for_payment)):
			if charge["key"] == "clearance_fee" and _normalized(charge["tracking"]) in customs:
				continue
			if (name, charge["key"]) not in reserved:
				charge["blocked"] |= manual
				pending.append(charge)
	candidates = _match_history(archive, requests, payments)
	create = bool(scope.companies and routes.buyer() and rec.can_write())
	if create and candidates:
		by_name = {r.name: r for r in archive}
		for source, file in _support_files({r["name"].removeprefix("batch:") for r in candidates}).values():
			by_name[source.batch].setdefault("support", []).append(
				dict(id=source.name + "~" + file.name, label=source.file_name)
			)
	pending.extend(candidates)
	if occupied:
		pending = [
			r for r in pending if (_normalized(r["tracking"]), r.get("slot", r["key"])) not in occupied
		]
	if statement is not None:
		return _statement_index(statement, pending, archive, requests, payments, bills, available, customs)
	return dict(pending=pending, bills=bills, can_create=create, history_available=available, history=archive)


def _normalized(value):
	return "".join((value or "").casefold().split())


def _waybills(lines):
	return [(_normalized(r["tracking"]), r.get("slot", r["key"])) for r in lines if r.get("tracking")]


def _statement_index(guides, pending, archive, requests, payments, bills, available, customs=None):
	"""Index the same fee slots and reservations as submission. Only disclose readable references."""
	options, holds = defaultdict(list), {}
	for row in pending:
		options[_normalized(row["tracking"]), row.get("slot", row["key"])].append(row)
	for batch in archive:
		guide = _normalized(batch.waybill_no or batch.container_no or batch.sea_bill_no)
		for fee in batch.get("fees", []):
			state = fee["state"]
			if state in ("paid", "registered", "recorded"):
				holds[guide, fee.get("slot", fee["key"])] = ("paid", "")
			elif state in ("oa_pending", "oa_claim"):
				holds[guide, "clearance_fee"] = (state, fee["reference"])
			elif state in ("requested", "claimed", "original", "related", "bank"):
				status = "review" if state in ("related", "bank") else "requested"
				holds[guide, fee.get("slot", fee["key"])] = (status, "")
	readable = {
		b.get("operation") or b.get("request"): b["stage"]
		for b in bills
		if b.get("view") or b.get("reference")
	}
	for source, bill in [(r.name, b) for r, _item, b in _bills(requests)] + [
		(d["id"], d["freight"]) for d in payments
	]:
		for line in bill["lines"]:
			guide = _normalized(line.get("tracking"))
			if guide in guides:
				status = "paid" if readable.get(source) == "已付款" else "requested"
				holds[guide, line.get("slot", line["key"])] = (status, source if source in readable else "")
	for guide, claim in (customs or {}).items():
		holds.setdefault((guide, "clearance_fee"), claim)
	tracking = _tracking_matches(guides) if available and guides else {}
	support = [
		dict(name=r.name, waybill_no=r.waybill_no or r.container_no or r.sea_bill_no, support=r.support)
		for r in archive
		if r.get("support")
	]
	return options, holds, tracking, support


def _tracking_matches(guides):
	"""Explain ledger-only matches. Only the approved, writable charge can authorize settlement."""
	from . import logistics_import as ledger
	from . import logistics_merge as merge

	sheets, _ = ledger.source_rows(ledger.source_files(), "", "", "", "", "", "", unified=True)
	sheets = [
		s
		for s in sheets
		if _normalized(s["fields"].get("tracking") or s["tracking"]) in guides
		or _normalized((s["decision"].get("oa") or {}).get("tracking")) in guides
	]
	links = {
		s["decision"]["link"].removeprefix("batch:")
		for s in sheets
		if s["decision"].get("oa") and s["decision"].get("link")
	}
	visible = frappe.get_list(
		costs.BATCH,
		pluck="name",
		limit=0,
		or_filters={"waybill_no": ["in", list(guides)], "name": ["in", list(links)]},
	)
	batches = (
		{
			b.name: b
			for b in frappe.get_all(
				costs.BATCH,
				filters={"name": ["in", visible]},
				fields=[
					"name",
					"source_approval_status",
					"source_approval_no",
					"waybill_no",
					"sea_bill_no",
					"container_no",
				],
				limit=0,
			)
		}
		if visible
		else {}
	)
	if batches:
		merge._approval_states(batches)
	matches, linked = {}, set()
	for sheet in sheets:
		guide = _normalized(sheet["fields"].get("tracking") or sheet["tracking"])
		decision = sheet["decision"]
		proof = decision.get("oa")
		batch = batches.get((decision.get("link") or "").removeprefix("batch:"))
		if guide in guides and not guides[guide]:
			matches.setdefault(guide, dict(tracking_state="ledger"))
		if not batch or not proof or batch.source_approval_status in merge.INACTIVE_OA:
			continue
		original = merge._batch_number(batch)
		number = batch.source_approval_no
		target = dict(tracking=original, approval_no=number, oa_status=batch.source_approval_status)
		if decision.get("follow") or proof["shared"] or not merge._reviewed_target(target, sheet, proof):
			if guide in guides:
				matches[guide] = dict(tracking_state="conflict", original=original)
			continue
		linked.add(batch.name)
		if guide in guides:
			state = (
				"waiting"
				if batch.source_approval_status == "RUNNING"
				else "updated"
				if _normalized(original) != guide
				else "matched"
			)
			matches[guide] = dict(
				tracking_state=state, logistics_ref=number, original=original if state == "updated" else ""
			)
		if (
			original
			and _normalized(original) != guide
			and "batch:" + batch.name in guides.get(_normalized(original), ())
		):
			matches[_normalized(original)] = dict(tracking_state="conflict", original=guide)
	for batch in batches.values():
		guide = _normalized(merge._batch_number(batch))
		if batch.name in linked or guide not in guides or batch.source_approval_status in merge.INACTIVE_OA:
			continue
		if batch.source_approval_status == "RUNNING":
			state = "conflict" if guides[guide] else "waiting"
			matches[guide] = dict(tracking_state=state, logistics_ref=batch.source_approval_no)
		elif "batch:" + batch.name in guides[guide]:
			matches.setdefault(guide, dict(tracking_state="matched", logistics_ref=batch.source_approval_no))
	return matches


def _statement_cents(value, currency):
	# A comma is a thousands separator only. Never round ambiguous or over-precise amounts.
	text = str(value or "").strip().upper()
	text = text.removeprefix(currency).strip().removeprefix("$").strip()
	if re.fullmatch(r"(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,2})?", text):
		return int(Decimal(text.replace(",", "")) * 100)
	return None


def _statement_rows(lines, currency):
	"""PAQUETERIAS A/H/I/J or two columns copied from Excel. Stop before the worksheet's notes."""
	rows, columns, declared = [], None, None
	for number, values in enumerate(lines, 1):
		cells = [str(v).strip() if v is not None else "" for v in values]
		if not any(cells):
			continue
		cells += [""] * max(0, 10 - len(cells))
		if columns is None:
			headers = [v.upper().replace("Í", "I").lstrip("\ufeff") for v in cells]
			g = [
				i
				for i, v in enumerate(headers)
				if v in ("GUIA", "运单号", "WAYBILL", "TRACKING", "NÚMERO DE GUIA")
			]
			a = [
				i
				for i, v in enumerate(headers)
				if v in ("CANTIDAD DE PAGO", "金额", "IMPORTE", "MONTO", "AMOUNT")
			]
			if g or a:
				op._check(
					len(g) == len(a) == 1,
					"请核对运单号和金额两列表头。",
					"Revisa los encabezados de guía e importe.",
				)
				columns = g[0], a[0]
				continue
			columns = (0, 7) if any(cells[2:]) else (0, 1)
		i, j = columns
		guide = cells[i]
		if guide.upper().rstrip(":：") in ("TOTAL", "合计") or (
			not guide and j == 7 and cells[6].upper().rstrip(":：") in ("TOTAL", "合计")
		):
			declared = _statement_cents(cells[j], currency)
			break
		op._check(
			len(rows) < MAX_PAYMENT_LINES,
			"每次最多导入 100 行，请分批核对。",
			"Importa hasta 100 filas por vez. Revisa el resto por separado.",
		)
		rows.append(
			dict(
				row=number,
				guide=guide,
				cents=_statement_cents(cells[j], currency),
				raw=cells[j][:40],
				hint=cells[8][:80] if j == 7 else "",
				method=cells[9][:40] if j == 7 else "",
			)
		)
	op._check(
		rows,
		"没有找到运单明细，请核对工作表或粘贴内容。",
		"No hay guías. Revisa la hoja o los datos pegados.",
	)
	return dict(rows=rows, declared=declared)


def _statement_source(paste, workbook, sheet, currency):
	op._check(
		bool(paste.strip()) != bool(workbook),
		"请选择 Excel 或粘贴两列明细。",
		"Elige un Excel o pega dos columnas.",
	)
	op._check(
		len(workbook) <= 7_000_000 and len(paste) <= 500_000,
		"文件过大，请只保留本次账单或粘贴两列。",
		"Archivo demasiado grande. Pega solo las dos columnas.",
	)
	try:
		if paste:
			return _statement_rows(csv.reader(StringIO(paste), delimiter="\t", strict=True), currency)
		return op._read_sheet(workbook, sheet, lambda rows: _statement_rows(rows, currency))
	except frappe.ValidationError:
		raise
	except Exception:
		frappe.throw(
			op._text(
				"无法读取账单，请使用未加密的 .xlsx 或粘贴两列明细。",
				"No se pudo leer la factura. Usa un archivo .xlsx sin contraseña o pega las dos columnas.",
			)
		)


@frappe.whitelist(methods=["POST"])
def preview_statement(fee: str, currency: str, paste: str = "", workbook: str = "", sheet: str = ""):
	"""Read-only preview. The existing submit/link transaction rechecks every selected line under lock."""
	op._allow(can_request())
	op._check(fee in DIRECT_FEES and currency in ("MXN", "USD", "CNY"))
	result = _statement_source(paste, workbook, sheet, currency)
	counts = Counter(_normalized(r["guide"]) for r in result["rows"])
	guides = {key: set() for key in counts if key}
	options, holds, tracking, result["history"] = _worklist(statement=guides, for_payment=1)
	for row in result["rows"]:
		guide = _normalized(row["guide"])
		choices = options[guide, fee]
		row.update(tracking.get(guide, {}))
		state = row.get("tracking_state")
		if len(choices) == 1:
			row["company"] = choices[0]["company"]
		if not guide or not row["cents"]:
			row["status"] = "invalid"
		elif counts[guide] > 1:
			row["status"] = "duplicate"
		elif (guide, fee) in holds:
			row["status"], row["reference"] = holds[guide, fee]
		elif state == "conflict":
			row["status"] = "ambiguous"
		elif not guides[guide]:
			row["status"] = state if state in ("waiting", "ledger", "updated") else "missing"
		elif len(guides[guide]) > 1 or len(choices) > 1:
			row["status"] = "ambiguous"
		elif not choices or choices[0]["blocked"] or not (choices[0]["company"] or "").strip():
			row["status"] = "review"
		else:
			charge = choices[0]
			if charge["currency"] and charge["currency"] != currency:
				row.update(status="currency", expected=charge["currency"])
			elif charge["actual"] and Decimal(str(charge["amount"])) * 100 != row["cents"]:
				row.update(status="amount", expected=_money(charge["amount"]))
			else:
				row.update(status="ready", charge=dict(charge, currency=currency))
	return result


def _check_reserved(
	requests,
	lines,
	currency,
	company,
	supplier,
	reference,
	correcting,
	*,
	linking=False,
	statement=None,
	payment_mode=False,
):
	"""A bill without a waybill must be resolved before the same fee can be claimed again."""

	def concepts(items):
		# A direct request may cover the entire invoice or just one shipment.
		totals = defaultdict(Decimal)
		amounts = set()
		for row in items:
			key, amount = row.get("slot", row["key"]), Decimal(row["amount"])
			totals[key] += amount
			amounts.add((key, amount))
		return amounts.union(totals.items())

	keys = {(r["name"], r["key"]) for r in lines if r["name"]}
	guides = _waybills(lines)
	if len(set(guides)) != len(guides):
		terms.fail("请逐项选择费用，同一费用不可重复结算。")
	if any(slot == "clearance_fee" for _, slot in guides):
		customs = _clearance_claims()
		if any(slot == "clearance_fee" and guide in customs for guide, slot in guides):
			frappe.throw(
				op._text(
					"该票清关费已有钉钉费用申请，请核对原单。",
					"El despacho de esta guía ya tiene una solicitud en DingTalk. Revisa el folio original.",
				)
			)
	amounts = concepts(lines)
	previous_cents = 0
	for other in _reserved(requests, correcting):
		same_supplier = _normalized(other["supplier"]) == _normalized(supplier)
		existing = _waybills(other["lines"])
		if keys.intersection((r["name"], r["key"]) for r in other["lines"]) or set(guides).intersection(
			existing
		):
			frappe.throw(
				op._text(
					"该运单的这项费用已申请，请在结算进度查看原单。",
					"Este concepto ya está solicitado para la guía. Consulta Seguimiento.",
				)
			)
		if (
			same_supplier
			and other["company"] == company
			and _normalized(other["reference"]) == _normalized(reference)
		):
			# Only linked payment lines can identify a distinct installment. Service invoices and
			# direct requests without guides still need their original reconciliation.
			sibling = statement and statement == other.get("statement_id")
			if not sibling and not (
				payment_mode
				and other.get("unpaid_checked_by")
				and len(guides) == len(lines)
				and len(existing) == len(other["lines"])
			):
				frappe.throw(
					op._text(
						"该账单已有未关联运单的申请或服务采购，请先核对原单。",
						"Esta factura ya tiene una solicitud sin guía o una compra de servicio. Revisa el original.",
					)
				)
			if currency == other["currency"]:
				previous_cents += int(Decimal(other["total"]) * 100)
		if (
			not linking
			and same_supplier
			and currency == other["currency"]
			and (other["mode"] == "direct" or not keys)
			and amounts.intersection(concepts(other["lines"]))
		):
			if other["mode"] == "direct":
				frappe.throw(
					op._text(
						"已有同收款方、同项目、同币种同金额的独立申请。请先在物流应付 → 结算进度关联原申请的运单。",
						"Hay una solicitud directa con el mismo beneficiario, concepto, moneda e importe. Vincula primero su guía en Pagos de logística → Seguimiento.",
					)
				)
			frappe.throw(
				op._text(
					"同一收款方已有同项目同金额的付款申请。请用「选择运单费用」核对并选择其他运单。",
					"Ya hay una solicitud con el mismo beneficiario, concepto e importe. Usa «Elegir gastos de envío» para elegir otra guía.",
				)
			)
	return previous_cents


def _select_lines(
	lines, mode, currency, supplier, company, reference, *, correcting=None, linking=False, statement=None
):
	keys = [
		(terms.plain(r.get("name"), required=True), terms.plain(r.get("key"), required=True))
		for r in lines
		if isinstance(r, dict)
	]
	if len(keys) != len(lines) or len(set(keys)) != len(lines):
		terms.fail("请逐项选择费用，同一费用不可重复结算。")
	names = sorted({name for name, _ in keys})
	historical = {name for name in names if name.startswith("batch:")}
	docs, valid = {}, {}
	if historical and mode != "payment":
		terms.fail("请将钉钉历史费用单独申请付款。")
	for name in names:
		if name in historical:
			batch = costs._batch(name[6:])
			frappe.db.get_value(costs.BATCH, batch, "name", for_update=True)
		else:
			doc = frappe.get_doc(SHIPMENT, name, for_update=True)
			doc.check_permission("read")
			if not routes.scope_allows(doc.company) or not _eligible(doc):
				terms.denied()
			if mode in ("delivery", "monthly") and doc.stage != "已到厂":
				terms.fail("到付和月结请先确认到厂。")
			docs[name] = doc
	if mode != "payment" and (
		len({d.company for d in docs.values()}) != 1 or (mode != "monthly" and len(docs) != 1)
	):
		terms.fail("合并多票请使用月结，并按同一收货公司分别对账。")
	requests = _requests(lock=True)
	if historical:
		batches = [r for r in _history_batches() if "batch:" + r.name in historical]
		archive = _history(batches, fill=any(r.get("unpriced") for r in lines))
		if len(archive) != len(historical) or (
			len(names) > 1 and any(not (r.subsidiary_code or "").strip() for r in archive)
		):
			frappe.throw(
				op._text(
					"请核实每票的收货公司后再合并。",
					"Verifica la empresa receptora de cada guía antes de agrupar.",
				)
			)
		for row in _match_history(archive, requests, []):
			valid[row["name"], row["key"]] = row
	for doc in docs.values():
		if _manual_match(doc, requests):
			terms.fail("已有对应服务采购，请核对原单。")
		for row in _charges(doc, include_missing=mode == "payment"):
			valid[doc.name, row["key"]] = row
	selected = []
	for pair, entry in zip(keys, lines, strict=True):
		row = valid.get(pair)
		if (
			not row
			or row["blocked"]
			or (
				(row.get("historical") or linking or not correcting)
				and row["revision"] != entry.get("revision")
			)
		):
			terms.fail("费用已变更或有其他付款来源，请重新核对。")
		amount = _money(entry.get("amount"))
		if Decimal(amount) <= 0 or (row["currency"] and row["currency"] != currency):
			terms.fail("请核对费用金额与币种。")
		if row["actual"] and Decimal(amount) != Decimal(str(row["amount"])):
			terms.fail("账单与已确认实际金额不符，请财务复核。")
		method = op._string(entry.get("statement_method", ""), 40, optional=True)
		selected.append(
			dict(
				name=row["name"],
				key=row["key"],
				label=row["label"],
				tracking=row["tracking"],
				**({"statement_method": method} if method else {}),
				amount=amount,
				estimate=row["amount"],
				carrier=row["carrier"],
				revision=row["revision"],
				actual=row["actual"],
				company=row["company"],
				splits=row.get("splits"),
				**({"batch_no": row["batch_no"], "slot": row["slot"]} if row.get("historical") else {}),
			)
		)
	previous_cents = _check_reserved(
		requests,
		selected,
		currency,
		company,
		supplier,
		reference,
		correcting,
		linking=linking,
		statement=statement,
		payment_mode=mode == "payment",
	)
	return selected, docs, previous_cents


def _direct_lines(doc, items, company, correcting):
	keys = [op._string(item.get("key")) for item in items]
	op._check(
		all(key in DIRECT_FEES for key in keys) and len(keys) == len(set(keys)),
		"请选择费用项目，相同项目请合并金额。",
		"Elige los conceptos y agrupa los importes repetidos.",
	)
	op._check(not any(r.get("name") or r.get("revision") for r in items))
	selected = []
	for key, row in zip(keys, doc["lines"], strict=True):
		row[0] = 10
		selected.append(
			dict(
				key=key,
				name="",
				tracking="",
				label=DIRECT_FEES[key],
				amount=_money(Decimal(row[3]) / 100),
				actual=False,
				splits=None,
			)
		)
	_check_reserved(
		_requests(lock=True), selected, doc["cur"], company, doc["payee"], doc["basis"], correcting
	)
	return selected


def bind_payment(doc, freight, previous=None):
	"""Bind validated Operations amounts to locked shipment charges in the submit transaction."""
	rec.require_buyer()
	company = op.COMPANIES[doc["payer"]]
	if not can_view() or not rec.can_write() or not routes.scope_allows(company):
		terms.denied()
	op._check(doc["type"] == "pay" and isinstance(freight, dict))
	items = freight.get("lines")
	op._check(
		isinstance(items, list)
		and 1 <= len(items) == len(doc["lines"]) <= MAX_PAYMENT_LINES
		and all(isinstance(item, dict) for item in items)
	)
	if "bill_cents" in freight:
		op._check(
			op._positive(freight["bill_cents"]) == doc["parts"][0]["sum"],
			"各票合计与本批申请总额不符，请核对金额。",
			"La suma por guía no coincide con el total de este lote.",
		)
	op._check(
		doc["basis"] and freight.get("checked") is True,
		"请填写账单依据，并核对收款方、已付款和在审记录。",
		"Indica la referencia y verifica el beneficiario y los pagos previos.",
	)
	direct = freight.get("mode") == "direct"
	correcting = previous["id"] if previous else None
	group = {}
	if previous and previous["freight"].get("statement_id"):
		old = previous["freight"]
		op._check(
			all(doc[k] == previous[k] for k in ("payer", "payee", "basis", "cur", "bank"))
			and doc["parts"][0]["sum"] == previous["parts"][0]["sum"],
			"分账户申请须保留原账单、付款账户和分单金额。",
			"Conserva la factura, la cuenta y el importe de este pago.",
		)
		group = {k: old[k] for k in ("statement_id", "statement_cents", "statement_count")}
	if previous:
		op._check(direct == (previous["freight"]["mode"] == "direct"))
	if previous and not direct:
		op._check(
			[(i.get("name"), i.get("key")) for i in items]
			== [(i["name"], i["key"]) for i in previous["freight"]["lines"]]
		)
	if direct:
		op._check(not freight.get("support"))
		selected, docs, mode = _direct_lines(doc, items, company, correcting), {}, "direct"
	else:
		lines = [
			dict(item, amount=Decimal(row[3]) / 100) for item, row in zip(items, doc["lines"], strict=True)
		]
		selected, docs, previous_cents = _select_lines(
			lines,
			"payment",
			doc["cur"],
			doc["payee"],
			company,
			doc["basis"],
			correcting=correcting,
			statement=group.get("statement_id"),
		)
		# Approval uses the full imported amount, never less than all installments already reserved.
		current = doc["parts"][0]["sum"]
		imported = op._positive(freight["statement_cents"]) if "statement_cents" in freight else 0
		original = previous["freight"].get("statement_cents", 0) if previous else 0
		principal = max(current + previous_cents, imported, original)
		if principal > current:
			group["statement_cents"] = principal
		mode = "monthly" if len({r["name"] for r in selected}) > 1 else "single"
		for line, row in zip(selected, doc["lines"], strict=True):
			row[0] = 10
			row[2] = " · ".join(
				dict.fromkeys(
					value
					for value in (line.get("batch_no") or line["name"], line["tracking"], line["label"])
					if value
				)
			)[:100]
	doc["freight"] = dict(
		company=company,
		supplier=doc["payee"],
		reference=doc["basis"],
		mode=mode,
		currency=doc["cur"],
		unpaid_checked_by=frappe.session.user,
		total=_money(Decimal(doc["parts"][0]["sum"]) / 100),
		lines=selected,
		owners=sorted({d.owner for d in docs.values()}),
		**group,
	)
	if any("batch_no" in r for r in selected):
		doc["freight"]["historical"] = True
		_bind_support(doc, freight, previous, selected)
	return _freight_shares(doc, selected)


def _freight_shares(doc, selected):
	if any(line["splits"] for line in selected):
		totals = {}
		for line in selected:
			splits = line["splits"] or [dict(bu=doc["bu"], pct="100")]
			for part in allocate_freight(splits, int(Decimal(line["amount"]) * 100)):
				unit = part["bu"]
				totals[unit] = totals.get(unit, 0) + part["sum"]
		return {unit: amount for unit, amount in totals.items() if amount}


def _take_shares(remaining, amount):
	"""Pro-rate a manual BU split in cents, conserving both row and column totals."""
	total = sum(remaining.values())
	cumulative = assigned = 0
	parts = {}
	for unit, balance in remaining.items():
		cumulative += balance
		target = (amount * cumulative + total // 2) // total
		if target > assigned:
			parts[unit] = target - assigned
			remaining[unit] -= parts[unit]
		assigned = target
	return parts


def split_by_account(doc, scope, accounts):
	"""After locking the full statement, prepare every payment before saving any of them."""
	bill = doc["freight"]
	op._check(
		bill["mode"] != "direct"
		and not doc["bank"]
		and isinstance(accounts, list)
		and len(accounts) == len(bill["lines"])
	)
	groups = defaultdict(list)
	for i, key in enumerate(accounts):
		groups[op._string(key)].append(i)
	op._check(
		len(groups) == 1 or not bill.get("support"),
		"跨账户付款请上传整张账单或发票。",
		"Adjunta la factura o el comprobante de toda la cuenta.",
	)
	remaining = {s["bu"]: s["sum"] for s in doc["shares"]}
	approved = any(r["splits"] for r in bill["lines"])
	orders = []
	for number, (key, indices) in enumerate(groups.items()):
		label = op._bank(scope, doc["payer"], doc["cur"], key, unit=doc["bu"], freight=True)
		child = deepcopy(doc)
		child.update(bank=key, bank_label=label, lines=[doc["lines"][i] for i in indices])
		if number:
			child["id"] = "OP-" + op._digest(doc["id"] + "|" + key)[:20]
		lines = [bill["lines"][i] for i in indices]
		amount = sum(row[3] for row in child["lines"])
		child["parts"][0]["sum"] = amount
		child["freight"].update(
			lines=lines,
			total=_money(Decimal(amount) / 100),
			mode="monthly" if len({r["name"] for r in lines}) > 1 else "single",
			historical=any("batch_no" in r for r in lines),
		)
		if len(groups) > 1:
			child["freight"].update(
				statement_id=doc["id"],
				statement_cents=bill.get("statement_cents", doc["parts"][0]["sum"]),
				statement_count=len(groups),
			)
		if approved:
			shares = _freight_shares(doc, lines) or {doc["bu"]: amount}
			for unit, part in shares.items():
				remaining[unit] -= part
		else:
			shares = _take_shares(remaining, amount)
		child["shares"] = op.payment._shares(child, [dict(bu=u, sum=v) for u, v in shares.items()])
		# Retain the whole statement's amount decision and independent approvals, only narrow BU confirmations.
		for unit in remaining.keys() - shares.keys():
			child["assigned"].pop(unit, None)
		orders.append(child)
	op._check(not any(remaining.values()))
	return orders


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def link_shipment(operation: str, version: int, lines: list | str):
	"""Reserve existing charges on the original application without changing the approved payment."""
	scope = op._scope()
	op._allow(can_request(scope))
	doc = op._record(operation)
	bill = doc.get("freight")
	op._allow(
		bill
		and not doc.get("proof_return")
		and op._visible(doc, scope, "mine")
		and doc["payer"] in scope.companies
		and routes.scope_allows(bill["company"])
	)
	op._check(
		doc["version"] == version and bill["mode"] == "direct" and not doc.get("freight_cost"),
		"申请已更新或已关联，请刷新结算进度。",
		"La solicitud cambió o ya está vinculada. Actualiza el seguimiento.",
	)
	lines = frappe.parse_json(lines)
	originals = bill["lines"]
	op._check(
		isinstance(lines, list)
		and len(originals) <= len(lines) <= MAX_PAYMENT_LINES
		and all(isinstance(r, dict) for r in lines)
	)
	# Earlier clients sent one reference per fee in the original order.
	legacy = len(lines) == len(originals) and all("allocated_cents" not in r for r in lines)
	refs = [
		dict(
			name=r.get("name"),
			key=r.get("key"),
			revision=r.get("revision"),
			statement_method=r.get("statement_method", ""),
			unpriced=r.get("unpriced") is True,
			amount=originals[i]["amount"]
			if legacy
			else Decimal(op._positive(r.get("allocated_cents"))) / 100,
		)
		for i, r in enumerate(lines)
	]
	selected, docs, _prior = _select_lines(
		refs,
		"payment",
		bill["currency"],
		bill["supplier"],
		bill["company"],
		bill["reference"],
		correcting=operation,
		linking=True,
	)
	# Take the same locks in the same order as submission, then recheck against a current read.
	op._check(
		op._record(operation, lock=True)["version"] == version,
		"申请已变化，请刷新后重试。",
		"La solicitud cambió. Actualiza la página.",
	)
	# Direct bills have one line per fee. Keep the original approval lines intact.
	indices = {r["key"]: i for i, r in enumerate(originals)}
	allocated = [0] * len(originals)
	for i, row in enumerate(selected):
		index = indices.get(row.get("slot", row["key"]))
		op._check(
			index is not None and (not legacy or index == i),
			"请逐项关联相同的费用项目。",
			"Vincula cada gasto con el mismo concepto.",
		)
		row["source_line"] = index
		allocated[index] += int(Decimal(row["amount"]) * 100)
	op._check(
		allocated == [r[3] for r in doc["lines"]] and sum(allocated) == Decimal(bill["total"]) * 100,
		"每个费用项目的分配合计必须等于原申请金额。",
		"La suma por concepto debe coincidir con el importe solicitado.",
	)
	shares = _freight_shares(doc, selected)
	op._check(
		not shares or shares == {r["bu"]: r["sum"] for r in doc["shares"]},
		"运单分摊与原申请不同，请先核对承担 BU 和金额。",
		"Revisa las unidades e importes. El reparto de la guía es distinto.",
	)
	owners = {d.owner for d in docs.values()}
	# The shipment initiator may not approve the payment via a later link.
	excluded = owners - {"Administrator"}
	op._check(
		not any(
			e["by"] in excluded and e["action"] in ("split", "payment", "finance", "countersign", "paid")
			for e in doc["history"]
		),
		"运单申请人已参与付款审批或登记，请核对原单。",
		"El solicitante del envío ya autorizó o registró este pago. Revisa la solicitud.",
	)
	for step in doc.get("assigned", {}).values():
		step["users"] = [u for u in step["users"] if u not in excluded]
		op._check(
			step["users"],
			"关联后没有独立审批人或出纳，请先核对原申请。",
			"Falta un responsable independiente. Revisa la solicitud.",
		)
	doc["freight"] = dict(
		bill,
		mode="single" if len({r["name"] for r in selected}) == 1 else "monthly",
		historical=any("batch_no" in r for r in selected),
		lines=selected,
		owners=sorted(owners),
	)
	return op._save(
		doc, "shipment_linked", previous_freight=bill, charges=[[r["name"], r["key"]] for r in selected]
	)


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def register(
	lines: list | str,
	mode: str,
	company: str,
	supplier: str,
	currency: str,
	reference: str,
	acceptor: str,
	due_date: str,
	advance: str = "0",
	checked: int = 0,
	contract: dict | str | None = None,
):
	rec.require_buyer()
	if not can_view() or not rec.can_write() or not routes.scope_allows(company):
		terms.denied()
	lines = frappe.parse_json(lines)
	if mode not in MODES or not isinstance(lines, list) or not 1 <= len(lines) <= 50 or checked != 1:
		terms.fail("请核对原账单、钉钉申请和银行付款记录，确认没有重复付款。")
	reference = terms.plain(reference, required=True)
	supplier = terms.plain(supplier, required=True)
	party = frappe.get_doc("Supplier", supplier)
	party.check_permission("read")
	if party.disabled:
		terms.fail("请选择有效收款供应商。")
	selected, docs, _prior = _select_lines(lines, mode, currency, supplier, company, reference)
	total = sum(Decimal(r["amount"]) for r in selected)
	advance = _money(advance)
	if (mode == "advance" and not 0 < Decimal(advance) <= total) or (mode != "advance" and Decimal(advance)):
		terms.fail("请核对预付额度，不能超过本单金额。")
	bill = dict(
		company=company,
		supplier=supplier,
		reference=reference,
		mode=mode,
		currency=currency,
		total=str(total),
		advance=advance,
		lines=selected,
		owners=sorted({d.owner for d in docs.values()}),
	)
	title = _("{0}{1} · {2}").format(_("物流"), _(MODES[mode]), reference[:110])
	items = [f"{r['name']} {r['tracking'] or ''} {r['label']} {r['amount']} {currency}" for r in selected]
	details = [f"{supplier} · {currency} {total} · " + _("约定预付") + " " + advance, *items]
	first = next(iter(docs.values()))
	line = dict(
		beneficiary_company=first.company,
		category="freight",
		department=_("物流"),
		acceptor=acceptor,
		reference=reference,
		qty=1,
		specification="\n".join(details),
		budget=str(total),
		evidence=_("已核对原账单、钉钉付款申请及银行回单"),
	)
	if len(docs) == 1 and first.cost_batch:
		line.update(cost_batch=first.cost_batch, direction="import")
	# A verified freight bill retains its original company scope, not a guessed demand BU.
	result = group._create(
		company,
		[line],
		frappe.generate_hash(length=28),
		title,
		due_date,
		currency,
		purchase_type="Service",
		contract=contract,
	)
	doc, state = rec.load_request(result["name"], write=True)
	state["freight_bill"] = bill
	rec.persist(doc, state, "register_freight", reference=reference, checked=True)
	return result


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def submit_quote(request: str):
	"""Re-use the signed demand and supplier bill, retaining the independent award and payment gates."""
	doc, state = rec.load_request(request, write=True, quote=True)
	bill = state.get("freight_bill")
	if not bill or not can_view() or doc.status != "Sourcing":
		terms.denied()
	demand.require_approved(doc, state)
	line = state["lines"][0]["key"]
	result = sourcing.save_offer(
		request,
		line,
		bill["supplier"],
		bill["currency"],
		bill["total"],
		note=bill["reference"],
		demand_revision=state[demand.KEY]["revision"],
	)
	offer = next(
		r
		for r in result["offers"]
		if r["supplier"] == bill["supplier"] and r["currency"] == bill["currency"] and not r.get("superseded")
	)
	sourcing.select_offer(request, line, offer["id"])
	sourcing.submit_selection(request)
	return doc.name


def check_selection(doc, state):
	bill = state["freight_bill"]
	(row,) = terms.selection(doc, state)["rows"]
	if (
		(doc.company, row["supplier"], row["currency"])
		!= (bill["company"], bill["supplier"], bill["currency"])
		or row["qty"] != 1
		or Decimal(str(row["rate"])) != Decimal(bill["total"])
		or row.get("unit_extra")
		or row.get("monthly")
	):
		terms.fail("物流结算须与已核对的收款方、签约公司、币种及账单金额一致。")


def check_acceptance(doc, line, bill):
	if (
		len(doc.items) != 1
		or line.qty != 1
		or (doc.company, doc.supplier, doc.currency) != (bill["company"], bill["supplier"], bill["currency"])
	):
		terms.fail("请按完整物流账单验收及开票。")
	if doc.doctype == "Purchase Receipt":
		for name in sorted({r["name"] for r in bill["lines"]}):
			if frappe.db.get_value(SHIPMENT, name, "stage") != "已到厂":
				terms.fail("请先确认到厂，再验收物流服务。")
	elif payment.amount(line.net_amount) != Decimal(bill["total"]):
		terms.fail("应付未税金额与物流对账单不一致。")


def _cost_rows(name, lines):
	if not name.startswith("batch:"):
		doc = load(name, permission="read")
		if doc.stage != "已到厂" or not doc.cost_batch:
			frappe.throw(_("{0} 请先确认到厂并关联综合成本批次。").format(doc.name))
		return costs._batch(doc.cost_batch, "write"), _charges(doc)

	from . import logistics_arrival, logistics_merge

	batch = costs._batch(name[6:], "write")
	shipment = logistics_arrival._visible(name)
	if (
		shipment.get("batch") != batch
		or not logistics_merge._stage(shipment, "landed")
		or shipment.get("arrival_restricted")
	):
		terms.fail("请先核对运单到厂状态和综合成本批次，已锁定或共用的批次不能直接回写。")
	archive = _history(_history_batches(batch), fill=True)
	if len(archive) != 1 or any(r["batch_no"] != archive[0].batch_no for r in lines):
		terms.fail("运单来源已变化，请重新核对。")
	# Ignore this payment's reservation, but retain OA claims, bank evidence and source restrictions.
	return batch, _match_history(archive, _requests(), [])


def _write_actual(name, lines, currency, invoice):
	batch, charges = _cost_rows(name, lines)
	version = frappe.db.get_value(costs.BATCH, batch, "current_version")
	rows = {r["key"]: r for r in charges}
	view, _editable = logistics.receiving_fees(batch, version, lock=True)
	changes = {}
	for line in lines:
		key = line["key"]
		current = rows.get(key)
		if (
			not current
			or current["blocked"]
			or (
				current["currency"]
				and current["currency"] != currency
				and current["amount"] not in ("", None)
			)
		):
			frappe.throw(_("费用来源或币种已变化，请核对综合成本。"))
		slot = current.get("slot", key)
		value = view.get("values", {}).get(slot)
		if (
			not value
			or (line.get("company") and line["company"] != current["company"])
			or (current.get("historical") and line["tracking"] != current["tracking"])
		):
			terms.fail("运单或费用已变化，请核对综合成本。")
		if value["status"] == "ACTUAL":
			if (
				payment.amount(value["amount"]) != Decimal(line["amount"])
				or ("CNY" if value["currency"] == "RMB" else value["currency"]) != currency
			):
				frappe.throw(_("已有实际费用和应付金额不符，未覆盖。"))
			continue
		changes[slot] = {"amount": line["amount"], "currency": "RMB" if currency == "CNY" else currency}
	if changes:
		logistics.save_receiving_fees(
			batch,
			version,
			view["revision"],
			changes,
			origin=_("物流应付已结清") + " · " + invoice,
			verified=True,
		)
	return dict(batch=batch, version=version, keys=[line["key"] for line in lines])


def _apply_actual(bill, reference):
	grouped = {}
	for row in bill["lines"]:
		grouped.setdefault(row["name"], []).append(row)
	return [_write_actual(name, grouped[name], bill["currency"], reference) for name in sorted(grouped)]


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def write_cost(order: str = "", invoice: str = "", operation: str = ""):
	"""Finance confirms the paid invoice. An entire statement posts or rolls back together."""
	if not can_view() or not costs.can_access("write"):
		terms.denied()
	from overseas_costing.services.fee_service import require_fee_verifier

	require_fee_verifier()
	if operation:
		doc = op._record(operation, lock=True)
		scope = op._scope()
		if (
			not doc.get("freight")
			or doc["payer"] not in scope.companies
			or not (
				set(frappe.get_roles()) & op.FINANCE
				or any(op._visible(doc, scope, k) for k in ("mine", "desk"))
			)
		):
			terms.denied()
		if op._status(doc) != "paid":
			terms.fail("请先确认出纳已登记付款。")
		if doc["freight"]["mode"] == "direct":
			terms.fail("该申请未关联运单，不能回写运单成本。")
		if not doc.get("freight_cost"):
			doc["freight_cost"] = dict(batches=_apply_actual(doc["freight"], operation))
			op._save(doc, "costed")
		return operation
	req, state = services._assignment(order, lock=True)
	bill = state.get("freight_bill")
	if not bill or not rec.visible(req):
		terms.denied()
	po = payment._read("Purchase Order", order, {"company", "supplier", "currency", "docstatus"})
	payment._require_fields(
		"Purchase Invoice", {"supplier", "company", "currency", "outstanding_amount", "items"}
	)
	payment._require_fields("Purchase Invoice Item", {"net_amount", "purchase_order"}, "Purchase Invoice")
	doc = _invoice(order, lock=True)
	if (
		not doc
		or doc.name != invoice
		or doc.outstanding_amount != 0
		or po.docstatus != 1
		or (doc.company, doc.supplier, doc.currency) != (bill["company"], bill["supplier"], bill["currency"])
		or payment.amount(doc.items[0].net_amount) != Decimal(bill["total"])
	):
		frappe.throw(_("请先核对应付单、退货及未清余额。"))
	if state.get("freight_cost"):
		if state["freight_cost"]["invoice"] != invoice:
			frappe.throw(_("原回写应付单已变更，请核对。"))
		return req.name
	updates = _apply_actual(bill, invoice)
	state["freight_cost"] = dict(invoice=invoice, batches=updates)
	return rec.persist(req, state, "confirm_freight_cost", invoice=invoice, order=order)
