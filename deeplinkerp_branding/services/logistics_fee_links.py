"""Shipment evidence index. Neither a statement row nor its approval is a second charge."""

import json
import re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

import frappe

from . import logistics_gastos as gastos
from . import logistics_ledger as ledger
from . import logistics_packing as packing
from . import logistics_payables as payables

SERVICE = "Logistics Fee Links"
CURRENCY = {"CNY": "RMB", "RMB": "RMB", "MXN": "MXN", "USD": "USD"}
SLOTS = {
	"freight": "bill",
	"customs": "clearance_fee",
	"tax": "tax_certificate",
	"mexico_inland": "destination_delivery",
}
TOPICS = {
	"bill": r"运输费|海运|空运|运费|快递费|FLETE INTERNACIONAL",
	"clearance_fee": r"清关费|报关费|DESPACHO ADUANAL",
	"tax_certificate": r"进口税|关税|ARANCEL",
	"destination_delivery": r"自提费|提货费|当地配送|RECOLECCION DE|FLETE LOCAL",
}


def reconcile(dry_run=True, expected_digest=None):
	"""Called by the existing daily runner or once for all history. Never run the payment jobs here."""
	frappe.only_for("System Manager")
	with gastos._sync_lock():
		rows = ledger.register(view="combined", inbox="all", export=1)["rows"]
		result = refresh(rows, dry_run)
		if not dry_run and (not expected_digest or result["digest"] != expected_digest):
			frappe.db.rollback()
			raise frappe.ValidationError("Shipment evidence changed. Preview again.")
		if not dry_run:
			# Persist only a verified reconciliation batch, never a preview.
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
		return result


def refresh(rows, dry_run):
	rows = [
		r
		for r in rows
		if not r.get("archive")
		and r.get("stage") != "已作废"
		and r.get("oa_status") not in ("TERMINATED", "REJECTED", "CANCELED")
	]
	index = gastos._index(rows)
	sources, lines = _archive()
	matches = match(index, sources, lines, _expenses())
	content = {}
	for row in rows:
		if items := matches.get(row["key"]):
			content[row["key"]] = {
				"batch": row.get("batch") or row.get("cost_reference"),
				"identity": _identity(row),
				"items": items,
			}
	digest = packing._digest(content)
	previous = _last()
	tally = dict(
		shipments=len(content),
		**Counter(item["kind"] for value in content.values() for item in value["items"]),
	)
	metadata = json.dumps({"digest": digest})
	changed = not previous or previous.data != metadata
	if not dry_run and (changed or frappe.utils.date_diff(frappe.utils.today(), previous.creation) >= 14):
		frappe.get_doc(
			doctype="Integration Request",
			integration_request_service=SERVICE,
			status="Completed",
			data=metadata,
			output=json.dumps(content, ensure_ascii=False, separators=(",", ":")),
		).insert(ignore_permissions=True)
	return dict(**tally, changed=changed, digest=digest)


def _identity(row):
	return packing._digest(
		*(
			row.get(k) or ""
			for k in (
				"key",
				"tracking",
				"approval_no",
				"containers",
				"bill",
				"batch",
				"cost_reference",
				"waybill",
				"company",
				"split",
				"shared_approval",
				"differences",
			)
		)
	)


def _last():
	return frappe.db.get_value(
		"Integration Request",
		{"integration_request_service": SERVICE, "owner": "Administrator", "status": "Completed"},
		["data", "output", "creation"],
		order_by="creation desc",
		as_dict=True,
	)


def _archive():
	from overseas_costing.services.logistics_settlement import freight_matching
	from overseas_costing.services.logistics_settlement.store import Store

	sources = frappe.db.sql(
		"""
		SELECT id, snapshot, corp, instance, JSON_VALUE(data,'$.approval_no') AS number,
			JSON_VALUE(data,'$.status') AS status, JSON_VALUE(data,'$.currency') AS currency,
			JSON_QUERY(data,'$.fields."物流费用明细"') AS details
		FROM oc_ls_source WHERE kind='expense'
			AND JSON_VALUE(data,'$.deleted_at') IS NULL AND JSON_VALUE(data,'$.invalid')='0'
			AND (JSON_VALUE(data,'$.approved')='1' OR JSON_VALUE(data,'$.status')='RUNNING')
		ORDER BY id
	""",
		as_dict=True,
	)
	return sources, freight_matching.current_lines_many(Store.frappe(), sources)


def _expenses(numbers=None):
	if not frappe.db.exists("DocType", "Mexico Expense Line"):
		return []
	rows = frappe.get_all(
		"Mexico Expense Line",
		filters={"is_active": 1, **({"approval_no": ["in", list(numbers)]} if numbers else {})},
		fields=[
			"approval_no",
			"approval_status",
			"description",
			"amount",
			"currency",
			"source",
			"source_version",
			"company",
			"regional_company",
		],
		order_by="name",
		limit=0,
	)
	if rows:
		sources = {
			s.name: s
			for s in frappe.get_all(
				"Mexico Expense Source",
				filters={"name": ["in", list({r.source for r in rows})]},
				fields=["name", "corp_id", "process_instance_id"],
				limit=0,
			)
		}
		for row in rows:
			source = sources.get(row.source)
			row.origin = (source.corp_id, source.process_instance_id) if source else None
	return rows


def _amount(value):
	try:
		num = Decimal(str(value))
		if num.is_finite() and num > 0:
			return str(num.quantize(Decimal("0.01")))
	except InvalidOperation:
		return None


def _slot(note):
	found = [k for k, pattern in TOPICS.items() if re.search(pattern, note)]
	return found[0] if len(found) == 1 else "review"


def _unique(index, text, *, direct=False):
	tokens = set(gastos.IDENTIFIER.findall(gastos._plain(text)))
	found = {}
	for token in tokens:
		if token in index:
			found.update(index[token])
		elif direct and re.search(r"\d{4}", token) and not re.fullmatch(r"\d+\.\d{1,2}", token):
			return
	if len(found) == 1:
		row = next(iter(found.values()))
		if not (
			row.get("shared_approval") or row.get("split") or "tracking" in (row.get("differences") or {})
		):
			return row["key"]


def _claims(index, doc, expenses):
	from overseas_costing.services.logistics_settlement.model import decoded, fields_of

	if doc and doc.details:
		details = decoded(doc.details)
		for row in details if isinstance(details, list) else [details]:
			fields = fields_of(row)

			def read(prefix):
				return next((str(v or "") for k, v in fields.items() if str(k).startswith(prefix)), "")

			yield (
				_unique(index, read("对应物流单号"), direct=True),
				_slot(read("费用项目")),
				(_amount(read("本次申请付款金额")), CURRENCY.get(doc.currency)),
			)
		return
	for expense in expenses:
		note = gastos._plain(expense.description or "")
		slot = _slot(note)
		if (
			slot != "review"
			and (
				re.search(r"MXT\d{5,}|关联物流流程|运单号|双清单号", note)
				or any(t in index for t in gastos.IDENTIFIER.findall(note))
			)
			and not re.search(r"押金|保证金|GARANTIA|预付定金|退款", note)
		):
			yield (
				_unique(index, note, direct=True),
				slot,
				(_amount(expense.amount), CURRENCY.get(expense.currency)),
			)


def _bill(index, line):
	proof = line.get("evidence") or {}
	if not proof.get("document_hash") or line.get("ambiguous") or line["scope"] not in SLOTS:
		return
	guide = line.get("waybill") or ""
	target = _unique(index, guide or line.get("approval_no") or "", direct=True)
	if guide and (line.get("approval_no") or "").isdigit():
		if target != _unique(index, line["approval_no"], direct=True):
			return
	amount = _amount(line["amount"])
	currency = CURRENCY.get(line.get("currency"))
	if target and amount and currency:
		return target, dict(
			kind="bill",
			slot=SLOTS[line["scope"]],
			amount=amount,
			currency=currency,
			file=proof.get("file_name"),
			sheet=proof.get("sheet"),
			row=proof.get("row"),
			hash=proof["document_hash"],
		)


def match(index, sources, lines, expenses):
	"""Match a bill per line, an approval per explicit reference. Never apply a document total per guide."""
	docs = defaultdict(list)
	facts = defaultdict(list)
	for doc in sources:
		docs[doc.number].append(doc)
	for expense in expenses:
		facts[expense.approval_no].append(expense)

	matches = defaultdict(list)
	seen = set()
	for number in sorted(set(docs) | set(facts), key=str):
		if not re.fullmatch(r"\d{15,32}", number or "") or len(docs[number]) > 1:
			continue
		doc = docs[number][0] if docs[number] else None
		rows = facts[number]
		if (
			len({row.source for row in rows}) > 1
			or (doc and any(r.origin != (doc.corp, doc.instance) for r in rows))
			or any(r.approval_status not in ("approved", "pending") for r in rows)
		):
			continue
		stamp = _stamp(doc, rows)
		pending = (doc and doc.status == "RUNNING") or any(r.approval_status == "pending" for r in rows)
		refs = list(_claims(index, doc, rows))
		bills = [b for line in lines.get(doc.id, []) if (b := _bill(index, line))] if doc else []
		for target, slot, (amount, currency) in refs:
			if target and amount and currency:
				matches[target].append(
					dict(
						kind="approval",
						slot=slot,
						number=number,
						pending=pending,
						stamp=stamp,
						amount=amount,
						currency=currency,
					)
				)
		for target, bill in bills:
			if refs and not any(key == target for key, _, _ in refs):
				continue
			identity = (target, bill["hash"], bill["sheet"], bill["row"], bill["slot"])
			if identity not in seen:
				seen.add(identity)
				bill.update(source=number, stamp=stamp)
				matches[target].append(bill)
	return matches


def _stamp(doc, rows):
	return packing._digest((doc.id, doc.snapshot, doc.status, doc.corp) if doc else None, rows)


def _current(items):
	from overseas_costing.utils.dingtalk import build_desktop_approval_url

	numbers = {item.get("number") or item["source"] for item in items}
	docs = frappe.db.sql(
		"""
		SELECT id, snapshot, instance, corp, JSON_VALUE(data,'$.approval_no') AS number,
			JSON_VALUE(data,'$.status') AS status
		FROM oc_ls_source WHERE kind='expense' AND JSON_VALUE(data,'$.approval_no') IN %s
			AND JSON_VALUE(data,'$.deleted_at') IS NULL AND JSON_VALUE(data,'$.invalid')='0'
			AND (JSON_VALUE(data,'$.approved')='1' OR JSON_VALUE(data,'$.status')='RUNNING')
	""",
		(tuple(numbers),),
		as_dict=True,
	)
	expenses = _expenses(numbers)
	valid, urls = {}, {}
	for number in numbers:
		found = [doc for doc in docs if doc.number == number]
		if len(found) <= 1:
			valid[number] = _stamp(
				found[0] if found else None, [e for e in expenses if e.approval_no == number]
			)
			if found:
				urls[number] = build_desktop_approval_url(found[0].instance)
	visible = []
	for item in items:
		number = item.get("number")
		if item["stamp"] != valid.get(number or item["source"]):
			continue
		detail = {k: v for k, v in item.items() if k not in {"hash", "stamp", "source"}}
		if number in urls:
			detail["url"] = urls[number]
		visible.append(detail)
	return visible


def _native(row, payment_proofs=None):
	"""ERP freight requests already store the shipment and fee slot; no OA matching is needed."""
	if not payables.can_view():
		return []
	names = {row["key"].removeprefix("shipment:")}
	if row["key"].startswith("shipment:") and (batch := gastos.arrival._batch(row)):
		names.add("batch:" + batch)
	scope = None
	items = []
	for doc in payables._payments():
		bill = doc["freight"]
		if bill["mode"] == "direct" or not any(line["name"] in names for line in bill["lines"]):
			continue
		scope = scope or payables.op._scope()
		progress = payables._payment_progress(doc, scope)
		if "reference" not in progress:
			continue
		# Opening a shipment never grants access to the payment file. The link rechecks the current role.
		if payment_proofs is not None and progress.get("proof_name"):
			payment_proofs.append(
				dict(
					operation=doc["id"],
					view=progress["view"],
					file=progress["proof_name"],
					returned=bool(doc.get("proof_return")),
					proof_only=progress["proof_only"],
					support=bill.get("support") or bill.get("retained_support"),
				)
			)
		for line in bill["lines"]:
			if line["name"] in names:
				items.append(
					dict(
						kind="erp",
						slot=line.get("slot") or line["key"],
						number=doc["id"],
						amount=line["amount"],
						currency=CURRENCY.get(bill["currency"], bill["currency"]),
						state=doc["parts"][0]["status"],
					)
				)
	return items


def _archive_reader():
	# A consignee's permission does not entitle it to see the payer's approvals.
	if frappe.session.user == "Administrator":
		return True
	if "budget" not in frappe.get_installed_apps():
		return False
	from budget.services.finance_access import is_group_reader

	return is_group_reader()


def visible(*, row=None, batch=None, payment_proofs=None):
	"""Return only this visible trip's evidence, never a joint statement or financial form."""
	can_review = gastos.can_review()
	if not can_review and (not row or payment_proofs is None):
		return []
	report = _last() if can_review and _archive_reader() else None
	data = json.loads(report.output) if report else {}
	if not row:
		keys = [key for key, entry in data.items() if entry["batch"] == batch]
		if not keys and batch:
			keys = [
				"shipment:" + name
				for name in frappe.get_list(
					"DLP Shipment", filters={"cost_batch": batch, "archive": 0}, pluck="name", limit=2
				)
			]
		if not batch or len(keys) != 1:
			return []
		try:
			row = gastos.arrival._visible(keys[0])
			if gastos.arrival._batch(row) != batch:
				return []
		except frappe.PermissionError:
			return []
	if (
		row.get("arrival_restricted")
		or row.get("shared_approval")
		or row.get("archive")
		or row.get("split")
		or "tracking" in (row.get("differences") or {})
		or row.get("stage") == "已作废"
		or row.get("oa_status") in ("TERMINATED", "REJECTED", "CANCELED")
		or (row.get("company") and not gastos.arrival._company_access(row["company"]))
	):
		return []
	entry = data.get(row["key"])
	items = _current(entry["items"]) if entry and entry["identity"] == _identity(row) else []
	native = _native(row, payment_proofs)
	return items + native if can_review else []
