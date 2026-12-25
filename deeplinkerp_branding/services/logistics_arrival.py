"""Physical delivery confirmations. These never create stock or financial entries."""

import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import now_datetime

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load

from . import logistics, logistics_ledger
from . import logistics_packing as packing
from . import procurement_service_costs as costs
from .procurement_group_routes import scope_allows

MARKER = "warehouse-arrival"
MOVING = {"运输中", "已到港", "清关中", "派送中"}
ATTACHMENT = "Overseas Cost Attachment"
PROOF_FIELDS = ["owner", "modified", "parse_status", "parse_result_json", "mapped_result_json"]


def mexico_today():
	return datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()


def _source(row):
	kind, _, name = row["key"].partition(":")
	if kind == "shipment":
		return packing.SHIPMENT, name
	if kind == "batch":
		return costs.BATCH, name
	return "File", name.partition(":")[0]


def _id(row):
	return packing._digest(*_source(row), MARKER, row["key"])


def _identity(row):
	return packing._digest(row["key"], row.get("tracking"), row.get("approval_no"))


def _eligible(row):
	if (
		row.get("arrival_restricted")
		or row.get("archive")
		or row.get("shared_approval")
		or row.get("follow")
		or not row.get("tracking")
	):
		return False
	if row.get("oa_status") in ("REJECTED", "TERMINATED") or row.get("delivered_on"):
		return False
	if (row.get("oa_receipt") or {}).get("problem") in ("guide", "shared", "conflict", "return"):
		return False
	if (row.get("dhl") or {}).get("returned") or row.get("stage") in ("已到厂", "已作废", "草稿", "待审批"):
		return False
	if row["key"].startswith("shipment:") and row.get("stage") not in MOVING:
		return False
	from .logistics_merge import _node

	return _node(row) not in ("已退回", "已终止", "已驳回", "到货未核实", "已到厂")


def _scope(row, batch_write, companies):
	kind, _name = _source(row)
	company = row.get("company")
	if company and company not in companies:
		companies[company] = _company_access(company)
	if company and not companies[company]:
		return False
	if kind == packing.SHIPMENT:
		return bool(company)
	if kind == costs.BATCH:
		# Unassigned OA guides are held for users who can maintain this batch.
		return bool(batch_write)
	return bool((row.get("excel") or {}).get("sheet_ref"))


def _company_access(company):
	# Free text in an old address is not a Company permission.
	return bool(frappe.db.exists("Company", company) and scope_allows(company))


def attach(rows, cost_access):
	"""Bulk projection, only onto rows already visible in the current user's register."""
	if not rows or not packing.available():
		return
	saved = {
		s.name: s
		for s in frappe.get_all(
			packing.DOCTYPE,
			filters={"source_row": MARKER},
			fields=["name", "source_version", "sheet_data", "modified"],
			limit=0,
		)
	}
	write = frappe.has_permission(packing.SHIPMENT, "write")
	batch_write = cost_access and costs.can_access("write")
	companies = {}
	for row in rows:
		record = saved.get(_id(row)) if saved else None
		if record:
			row.pop("waybill_revision", None)
		if record and record.source_version != _identity(row):
			row["review"] = True
			row["arrival_conflict"] = True
			continue
		if record:
			events = json.loads(record.sheet_data)["events"]
			last = events[-1]
			row["arrival_record"] = {k: last[k] for k in ("date", "boxes", "receiver", "issue", "recorded")}
			if last["issue"] != "ok":
				row["review"] = True
			else:
				row["delivered_on"] = last["date"]
		if write and _eligible(row) and _scope(row, batch_write, companies):
			row["arrival_revision"] = packing._revision(
				packing._digest(
					_identity(row),
					row.get("stage"),
					row.get("company"),
					row.get("boxes"),
					row.get("departed_on"),
					row.get("oa_status"),
				),
				record,
			)


def _visible(key):
	if not key or len(key) > 260:
		raise frappe.PermissionError
	rows = logistics_ledger.register(view="combined", row_key=key, inbox="all")["rows"]
	row = next((r for r in rows if r["key"] == key), None)
	if not row:
		raise frappe.PermissionError
	return row


def _history(row):
	if row.get("arrival_restricted") or (row.get("company") and not _company_access(row["company"])):
		return []
	name = _id(row)
	if not frappe.db.exists(packing.DOCTYPE, name):
		return []
	doc = frappe.get_doc(packing.DOCTYPE, name)
	if doc.source_version != _identity(row):
		return []
	return json.loads(doc.sheet_data)["events"]


@frappe.whitelist(methods=["GET"])
def proof(key: str, photo: str):
	row = _visible(key)
	if not photo or not any(e.get("photo") == photo for e in _history(row)):
		raise frappe.PermissionError
	f = frappe.get_doc("File", photo)
	if (
		not f.is_private
		or f.is_folder
		or f.is_remote_file
		or f.attached_to_doctype != packing.DOCTYPE
		or f.attached_to_name != _id(row)
	):
		raise frappe.PermissionError
	frappe.response.update(
		type="download",
		display_content_as="inline",
		filename=f.file_name,
		filecontent=f.get_content(encodings=[]),
	)


def _validate(row, received, boxes, issue, note):
	try:
		day = date.fromisoformat(received).isoformat()
	except ValueError:
		raise frappe.ValidationError(_("请填写实际到厂日期")) from None
	if day != received or day > mexico_today() or day < str(row.get("departed_on") or "")[:10]:
		frappe.throw(_("到厂日期不能早于发货日期或晚于墨西哥当地今天"))
	if not re.fullmatch(r"[1-9]\d{0,5}", boxes):
		frappe.throw(_("实收箱数应为正整数"))
	if issue not in ("ok", "short", "damaged", "other") or len(note) > 600:
		frappe.throw(_("请核对收货情况和备注"))
	if issue == "ok" and row.get("boxes") and frappe.utils.flt(row["boxes"]) != int(boxes):
		frappe.throw(_("箱数不符，请登记异常并说明原因"))
	if issue != "ok" and not note.strip():
		frappe.throw(_("请说明收货差异"))


@frappe.whitelist(methods=["POST"])
def confirm(key: str, revision: str, received: str, boxes: str, issue: str = "ok", note: str = ""):
	frappe.has_permission(packing.SHIPMENT, "write", throw=True)
	row = _visible(key)
	if not revision or row.get("arrival_revision") != revision:
		frappe.throw(_("请刷新物流状态后再确认到厂"))
	kind, name = _source(row)
	native = None
	if kind == packing.SHIPMENT:
		native = load(name)
		if (
			native.stage != row["stage"]
			or native.company != row["company"]
			or native.archive
			or (native.tracking or native.containers or native.bill) != row.get("tracking")
		):
			frappe.throw(_("物流状态已变更"))
	elif kind == costs.BATCH:
		if not costs.can_access("write", name):
			raise frappe.PermissionError
	else:
		packing._workbook(name, write=True)
	_validate(row, received, boxes, issue, note)
	sheet_key = _id(row)
	identity = _identity(row)
	previous = frappe.db.get_value(
		packing.DOCTYPE, sheet_key, ["name", "modified"], as_dict=True, for_update=True
	)
	if previous:
		doc = frappe.get_doc(packing.DOCTYPE, sheet_key, for_update=True)
		data = json.loads(doc.sheet_data)
		last = data["events"][-1]
		if (
			doc.source_version != identity
			or last["issue"] == "ok"
			or received < last["date"]
			or last["recorded"] != (row.get("arrival_record") or {}).get("recorded")
		):
			frappe.throw(_("请刷新收货记录后重试"))
	else:
		doc = frappe.get_doc(
			doctype=packing.DOCTYPE,
			sheet_key=sheet_key,
			source_type=kind,
			source_name=name,
			source_row=MARKER,
			source_version=identity,
		)
		data = {"events": []}
	event = dict(
		date=received,
		boxes=int(boxes),
		issue=issue,
		note=note.strip(),
		user=frappe.session.user,
		receiver=frappe.utils.get_fullname(),
		recorded=str(now_datetime()),
	)
	if getattr(frappe.local, "request", None) and frappe.request.files.get("photo"):
		content, ext = packing._read_upload("photo")
		if not doc.name:
			doc.sheet_data = "{}"
			doc.flags.from_packing = True
			doc.save(ignore_permissions=True)
		event["photo"] = (
			frappe.get_doc(
				doctype="File",
				file_name=f"receipt-{frappe.generate_hash(length=14)}.{ext}",
				content=content,
				is_private=1,
				attached_to_doctype=packing.DOCTYPE,
				attached_to_name=doc.name,
			)
			.insert(ignore_permissions=True)
			.name
		)
	data["events"].append(event)
	if native and issue == "ok":
		logistics.transition(name, str(native.modified), "已到厂", date=received)
	packing._save_sheet(doc, data, set(), set())
	if native and issue == "ok" and row.get("cost_draft"):
		return dict(event, modified=str(frappe.db.get_value(packing.SHIPMENT, name, "modified")))
	return event


SLOTS = {
	"bill": ("运费账单", "Logistics Bill"),
	"clearance_fee": ("清关费用资料", "Other"),
	"tax_certificate": ("完税凭证", "Tax Certificate"),
	"commercial_invoice": ("商业发票", "Commercial Invoice"),
	"other": ("其他补充资料", "Other"),
}


def _batch(row):
	name = row.get("batch") or row.get("cost_reference")
	return name if name and costs.can_access(batch=name) else None


def _can_upload(row, batch, *, draft=False):
	return bool(
		(batch or (draft and row.get("cost_draft")))
		and not row.get("shared_approval")
		and not row.get("arrival_restricted")
		and (not row.get("company") or _company_access(row["company"]))
		and not row.get("archive")
		and row.get("stage") != "已作废"
		and row.get("oa_status") not in ("TERMINATED", "REJECTED")
		and row.get("cost") != "Confirmed"
		and costs.can_access("write", batch)
		and frappe.has_permission("File", "create")
		and frappe.has_permission("Overseas Cost Attachment", "create")
	)


@frappe.whitelist(methods=["GET"])
def panel(key: str):
	return _panel(_visible(key))


def _manual_proof(doc, file):
	if not (
		(file.file_url or "").startswith("/private/files/expense-")
		and file.content_hash
		and doc.get("parse_status") == "Draft"
		and not doc.get("mapped_result_json")
	):
		return
	meta = frappe.parse_json(doc.get("parse_result_json") or "{}")
	# DingTalk expense imports are also stored as Manual. They belong to their original approval.
	if not (meta.get("manual_document") or {}).get("slot_code") or meta.get("gastos"):
		return
	return meta


def _proof_revision(doc, file):
	meta = _manual_proof(doc, file)
	if (
		not meta
		or meta.get("payment_revision")
		or not (
			frappe.session.user == doc.get("owner") == file.owner
			or frappe.session.user == "Administrator"
			or "System Manager" in frappe.get_roles()
		)
	):
		return
	return packing._digest(doc.get("name"), doc.get("modified"), file.name, file.content_hash)


def _link_proofs(documents):
	"""Expose only the private File bound to this visible cost attachment."""
	urls = {doc["name"]: doc.pop("file_url", None) for doc in documents}
	if not any(urls.values()) or not frappe.has_permission("File", "read"):
		return
	files = frappe.get_list(
		"File",
		filters={
			"attached_to_doctype": ATTACHMENT,
			"attached_to_name": ["in", list(urls)],
			"is_private": 1,
			"is_folder": 0,
		},
		fields=["attached_to_name", "file_url", "owner", "name", "content_hash"],
		limit=0,
	)
	available = {(f.attached_to_name, f.file_url): f for f in files}
	for doc in documents:
		name = doc["name"]
		url = urls[name] or ""
		if (name, url) in available and re.fullmatch(
			r"/private/files/[^/\\?#]+\.(?:jpe?g|png|webp|gif|pdf)", url, re.I
		):
			doc["url"] = url
			if token := _proof_revision(doc, available[name, url]):
				doc["proof_revision"] = token


def _panel(row):
	batch = _batch(row)
	result = dict(events=_history(row), documents=[], upload=False)
	if "overseas_costing" in frappe.get_installed_apps() and (
		batch or not (row.get("batch") or row.get("cost_reference"))
	):
		from . import logistics_fee_links

		result["payment_proofs"] = []
		result["fee_links"] = logistics_fee_links.visible(row=row, payment_proofs=result["payment_proofs"])
	if not batch:
		if (
			_can_upload(row, None, draft=True)
			and costs.can_access("create")
			and frappe.has_permission("Overseas Cost Item", "create")
		):
			return _draft_panel(row, result)
		return result
	result["batch"] = batch
	if row.get("approval_no"):
		from overseas_costing.api.batch import get_dingtalk_order_link

		order = get_dingtalk_order_link(batch).get("dingtalk_order") or {}
		url = order.get("open_url") or ""
		if url.startswith("dingtalk://dingtalkclient/") or re.match(
			r"^https://([\w-]+\.)*dingtalk\.com/", url
		):
			result["dingtalk"] = url
	from overseas_costing.services.transport_fee_service import is_other_fee_key, resolve_transport_mode

	from .logistics_costs import receiving_fees, receiving_slots

	version, mode = frappe.db.get_value(costs.BATCH, batch, ["current_version", "transport_mode"])
	if not version:
		return result
	slots = receiving_slots(mode)
	result["fee_slots"] = {slot: label for slot, label in slots.values()}
	result["sea"] = resolve_transport_mode(mode) == "SEA"
	if _can_upload(row, batch):
		result["upload"] = packing._digest(batch, version, _identity(row))
	if result["upload"] or result.get("fee_links"):
		try:
			current = receiving_fees(batch, version)[0]
			result["estimates"] = (
				current
				if result["upload"]
				else {
					"values": {
						slot: dict(fee, editable=False) for slot, fee in current.get("values", {}).items()
					}
				}
			)
		except ValueError:
			# Keep document intake available when settlement sources need manual review.
			result["estimates"] = {}
	if (row.get("key") or "").startswith("shipment:") and re.search(
		r"DHL|敦豪", row.get("carrier") or "", re.I
	):
		from .logistics_gastos import DHL_LABEL

		shipment = load(_source(row)[1], permission="read")
		quote = json.loads(shipment.transport_data or "{}").get("landed")
		if quote and shipment.cost_batch == batch:
			result["landed"] = quote
			try:
				current = result["estimates"] if "estimates" in result else receiving_fees(batch, version)[0]
			except ValueError:
				current = {}
			result["comparison"] = _destination_comparison(quote, current.get("values", {}), DHL_LABEL)
	if frappe.has_permission(ATTACHMENT, "read"):
		result["documents"] = frappe.get_list(
			ATTACHMENT,
			filters={"batch": batch, "version": version, "source_type": "Manual"},
			fields=["name", "file_name", "file_url", "source_doc_no", "creation", *PROOF_FIELDS],
			order_by="creation desc",
			limit=0,
		)
		_link_proofs(result["documents"])
		used = {r.get("support") for r in result.get("payment_proofs", [])}
		from .logistics_merge import _document_code

		for doc in result["documents"]:
			if doc.name in used:
				doc.pop("proof_revision", None)
			code = _document_code(doc.parse_result_json)
			for field in PROOF_FIELDS:
				doc.pop(field, None)
			slot = code.partition("_")[2]
			if code.startswith("fee_evidence_"):
				key = code.removeprefix("fee_evidence_")
				if is_other_fee_key(key):
					doc["slot"] = key
					continue
				slot = slots[key][0] if key in slots else "other"
			elif slot == "forwarder_bill":
				slot = "bill"
			doc["slot"] = (
				slot if slot in SLOTS or slot in result["fee_slots"] or code == "sea_deposit" else "other"
			)
		refs = {r["attachment"]: r["key"] for r in result.get("estimates", {}).get("references", [])}
		if refs:
			for doc in frappe.get_list(
				"Overseas Cost Attachment",
				filters={"batch": batch, "version": version, "name": ["in", list(refs)]},
				fields=["name", "file_name"],
				limit=0,
			):
				result["documents"].append(dict(doc, slot=refs[doc.name], reference=True))
	return result


def _draft_panel(row, result):
	"""Use the costing templates for an unlinked ERP ticket. Opening a drawer never creates a batch."""
	from overseas_costing.services.fee_service import build_default_fee_templates

	from .logistics_costs import receiving_slots

	doc = load(_source(row)[1], permission="read")
	mode = next((k.split("_")[0] for k, v in logistics.MODE.items() if v == doc.mode), None)
	if not mode or doc.cost_batch or doc.archive or doc.oa_batch:
		return result
	slots = receiving_slots(mode)
	values = {}
	for fee in build_default_fee_templates(mode):
		slot = slots[fee["logical_fee_key"]][0]
		values[slot] = dict(amount=fee["amount"], currency=fee["currency"], editable=True)
	if row.get("estimate") and "bill" in values:
		values["bill"]["reference"] = row["estimate"]
		if row.get("estimate_currency") in ("USD", "MXN"):
			values["bill"]["currency"] = row["estimate_currency"]
	result.update(
		draft=str(doc.modified),
		upload=True,
		sea=mode == "SEA",
		fee_slots={slot: label for slot, label in slots.values()},
		estimates=dict(values=values, can_add_local=True),
	)
	if doc.tracking and frappe.db.exists(costs.BATCH, {"waybill_no": doc.tracking}):
		result["same_guide"] = True
	return result


def _destination_comparison(quote, values, combined_label):
	"""Only compare a complete local-currency declaration with its corresponding scope."""
	combined = [v for v in values.values() if v.get("label") == combined_label]
	rows = [values.get(k) or {} for k in ("tax_certificate", "clearance_fee")]
	if combined:
		if len(combined) != 1 or any(Decimal(str(v.get("amount") or 0)) for v in rows):
			return None
		rows = combined
	if not all(
		v.get("currency") == "MXN"
		and v.get("amount") not in ("", None)
		and v.get("status") in ("ACTUAL", "ESTIMATED")
		for v in rows
	):
		return None
	amount = sum(Decimal(str(v["amount"])) for v in rows)
	if amount <= 0:
		return None
	return dict(
		amount=float(amount),
		actual=all(v["status"] == "ACTUAL" for v in rows),
		difference=float(amount - Decimal(str(quote["destination"]["total"]))),
	)


@frappe.whitelist(methods=["POST"])
def save_estimates(key: str, revision: str, fee_revision: str, amounts: str):
	from .logistics_costs import save_receiving_fees

	row = _visible(key)
	batch = _batch(row)
	if not _can_upload(row, batch):
		raise frappe.PermissionError
	version = frappe.db.get_value(costs.BATCH, batch, "current_version")
	if not version or revision != packing._digest(batch, version, _identity(row)):
		frappe.throw(_("批次已变更，请重新打开运单"))
	changes = frappe.parse_json(amounts)
	if not isinstance(changes, dict) or not changes:
		frappe.throw(_("请填写暂估费用"))
	for slot, change in changes.items():
		fields = {"amount", "currency"}
		if slot.startswith("other_custom:"):
			fields.add("label")
		if (
			not isinstance(change, dict)
			or set(change) != fields
			or ("label" in fields and not isinstance(change["label"], str))
			or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", str(change["amount"]))
		):
			frappe.throw(_("请检查金额和币种"))
	try:
		return save_receiving_fees(batch, version, fee_revision, changes)
	except ValueError as exc:
		frappe.throw(str(exc))


def expense_extension(filename, content):
	from io import BytesIO

	from pypdf import PdfReader, errors

	if filename.lower().endswith(".pdf"):
		try:
			if not content.startswith(b"%PDF-") or not len(PdfReader(BytesIO(content)).pages):
				raise ValueError
		except (errors.PdfReadError, ValueError, OSError) as exc:
			raise frappe.ValidationError(_("请选择可读取的 PDF 文件")) from exc
		return "pdf"
	return packing.image_extension(content)


def _expense_file(*, payment=None):
	frappe.has_permission("File", "create", throw=True)
	part = frappe.request.files.get("evidence")
	if not part or not part.filename:
		frappe.throw(_("请选择费用资料"))
	content = part.read()
	if payment and (
		len(content) > 5 * 1024 * 1024
		or not re.fullmatch(r"[^/\\\x00-\x1f]{1,136}\.(?:pdf|png|jpe?g)", part.filename, re.I)
		or len(part.filename) > 140
	):
		frappe.throw(_("请上传 5 MB 以内的 PDF、PNG 或 JPG"))
	ext = expense_extension(part.filename, content)
	if payment and part.filename.rsplit(".", 1)[-1].lower() not in (
		{"jpg", "jpeg"} if ext == "jpeg" else {ext}
	):
		frappe.throw(_("凭证内容与文件格式不符"))
	file = frappe.get_doc(
		doctype="File",
		is_private=1,
		content=content,
		file_name=f"expense-{frappe.generate_hash(length=14)}.{ext}",
	).insert()
	# The native registrar resolves by URL. Never let it re-parent an existing private attachment.
	if not file.is_private:
		raise frappe.PermissionError
	if frappe.db.exists("File", {"file_url": file.file_url, "name": ["!=", file.name]}):
		# Account splits share one statement. Each OP gets its own private File, never a new parent
		# for an existing one. Frappe deduplicates the bytes on disk.
		if payment and (statement := payment["freight"].get("statement_id")):
			from . import logistics_payables

			if any(
				d["id"] != payment["id"]
				and d["applicant"] == payment["applicant"]
				and d["freight"].get("statement_id") == statement
				and d.get("proof_hash") == file.content_hash
				and logistics_payables.op._stored_proof(d).file_url == file.file_url
				for d in logistics_payables._payments()
			):
				return file
		frappe.throw(_("该文件已存在，请在费用与凭证中核对"))
	return file


def _upload_target(key, revision):
	row = _visible(key)
	batch = _batch(row)
	if not _can_upload(row, batch):
		raise frappe.PermissionError
	b = frappe.db.get_value(
		costs.BATCH,
		batch,
		["current_version", "confirm_status", "business_type", "transport_mode"],
		as_dict=True,
		for_update=True,
	)
	if (
		not b.current_version
		or b.confirm_status == "Confirmed"
		or revision != packing._digest(batch, b.current_version, _identity(row))
	):
		frappe.throw(_("批次已变更，请重新打开运单"))
	return row, batch, b


@frappe.whitelist(methods=["POST"])
def upload(key: str, revision: str, slot: str):
	"""Use the same slots and permission-checked evidence intake as the costing workspace."""
	from overseas_costing.api.import_api import register_manual_document_attachment
	from overseas_costing.services.transport_fee_service import is_other_fee_key, resolve_transport_mode

	from .logistics_costs import receiving_fees, receiving_slots

	_row, batch, b = _upload_target(key, revision)
	kind = resolve_transport_mode(b.transport_mode or b.business_type)
	if not kind:
		frappe.throw(_("请先确认批次运输方式"))
	if slot in SLOTS:
		label, doc_type = SLOTS[slot]
		suffix = "forwarder_bill" if slot == "bill" and kind != "EXPRESS" else slot
		code = f"{kind.lower()}_{suffix}"
	elif slot == "deposit" and kind == "SEA":
		# Keep refundable deposits outside the allocation rules and the fee evidence matcher.
		label, doc_type, code = "保证金", "Other", "sea_deposit"
	elif is_other_fee_key(slot):
		view, _editable = receiving_fees(batch, b.current_version, lock=True)
		fee = view.get("values", {}).get(slot)
		if not fee or not fee.get("label"):
			frappe.throw(_("请先保存本票的费用明细"))
		label, doc_type, code = fee["label"], "Other", "fee_evidence_" + slot
	else:
		slots = receiving_slots(kind)
		if slot not in slots or slots[slot][0] != slot:
			raise frappe.PermissionError
		label, doc_type = slots[slot][1], "Other"
		code = "fee_evidence_" + slot
	file = _expense_file()
	result = register_manual_document_attachment(
		batch_name=batch,
		version_name=b.current_version,
		logistics_type=kind,
		slot_code=code,
		slot_label=label,
		attachment_type=doc_type,
		file_url=file.file_url,
		file_name=frappe.request.files["evidence"].filename[:140],
	)
	if not result.get("ok"):
		frappe.throw(_("费用资料登记失败"))
	doc = {
		"name": result["attachment"]["name"],
		"source_doc_no": label,
		"slot": slot,
		"file_name": result["attachment"]["file_name"],
	}
	# Registration already committed. A preview lookup failure must not invite a second upload.
	try:
		if frappe.has_permission(ATTACHMENT, "read", doc=doc["name"]):
			proof = frappe.db.get_value(
				ATTACHMENT, doc["name"], ["name", "file_url", *PROOF_FIELDS], as_dict=True
			)
			_link_proofs([proof])
			doc.update({k: proof[k] for k in ("url", "proof_revision") if proof.get(k)})
	except Exception:
		frappe.logger().warning("Logistics preview unavailable for attachment %s", doc["name"])
	return doc


def _locked_proof(batch, version, attachment, revision):
	"""Restrict the exception to costing's delete permission to one exact, owned upload."""
	if not frappe.db.get_value(
		ATTACHMENT,
		{
			"name": attachment,
			"batch": batch,
			"version": version,
			"source_type": "Manual",
		},
		"name",
		for_update=True,
	):
		frappe.throw(_("凭证已变更，请重新打开运单"))
	doc = frappe.get_doc(ATTACHMENT, attachment, for_update=True)
	doc.check_permission("write")
	files = frappe.db.get_values(
		"File",
		{
			"attached_to_doctype": ATTACHMENT,
			"attached_to_name": doc.name,
		},
		"name",
		for_update=True,
	)
	if len(files) != 1:
		frappe.throw(_("请先核对凭证与附件的关联"))
	file = frappe.get_doc("File", files[0][0], for_update=True)
	file.check_permission("read")
	if (
		not file.is_private
		or file.is_folder
		or file.file_url != doc.file_url
		or not revision
		or _proof_revision(doc, file) != revision
	):
		raise frappe.PermissionError
	file.validate_protected_file()
	return doc, file


def _pending_links(doc, file, *, replacing=None):
	from . import logistics_payables

	if logistics_payables.proof_in_use(doc.name, file.name, replacing=replacing):
		if replacing:
			return None
		frappe.throw(_("该凭证已用于付款申请，请保留原件"))
	links = []
	for evidence in frappe.db.get_values(
		"Overseas Cost Fee Evidence",
		{"attachment": doc.name},
		[
			"batch",
			"version",
			"fee_rule",
			"evidence_role",
			"validation_status",
			"is_final",
			"validated_at",
			"attachment_fingerprint",
		],
		as_dict=True,
		for_update=True,
	):
		rule = evidence.fee_rule and frappe.db.get_value(
			"Overseas Cost Allocation Rule",
			evidence.fee_rule,
			["name", "batch", "version", "amount_status", "is_final", "source_binding_id"],
			as_dict=True,
			for_update=True,
		)
		if (
			evidence.validation_status != "PENDING"
			or evidence.is_final
			or evidence.validated_at
			or evidence.attachment_fingerprint
			or not rule
			or rule.is_final
			or rule.source_binding_id
			or rule.amount_status not in ("ESTIMATED", "MISSING")
			or not (
				doc.batch == rule.batch == evidence.batch and doc.version == rule.version == evidence.version
			)
		):
			if replacing:
				return None
			frappe.throw(_("该凭证已用于核算，请保留原件"))
		links.append((rule, evidence.evidence_role))
	return links


def _replacement_meta(meta):
	meta.pop("automatic_processing", None)
	meta["manual_document"]["registered_at"] = now_datetime().isoformat(timespec="seconds")
	return frappe.as_json(meta)


def replace_payment_proof(payment, old, new, filename):
	"""Only the locked, returned payment may advance its own manual proof. No deletes or commits."""
	from .logistics_costs import receiving_fees

	attachment = payment["freight"]["support"]
	batch = frappe.db.get_value(ATTACHMENT, attachment, "batch")
	if not batch or not any(line["name"] == "batch:" + batch for line in payment["freight"]["lines"]):
		raise frappe.PermissionError
	version = frappe.db.get_value(costs.BATCH, batch, "current_version", for_update=True)
	if not version or not costs.can_access("write", batch):
		return False
	doc = frappe.get_doc(ATTACHMENT, attachment, for_update=True)
	meta = _manual_proof(doc, old)
	if not (
		doc.batch == batch
		and doc.version == version
		and doc.source_type == "Manual"
		and doc.file_url == old.file_url
		and meta
		and frappe.has_permission(ATTACHMENT, "write", doc=doc)
	):
		return False
	view, _editable = receiving_fees(batch, version, lock=True)
	if not view.get("can_add_local") or _pending_links(doc, old, replacing=payment["id"]) is None:
		return False
	# Preserve the exact old File and its parent for history. Current readers resolve by parent AND URL.
	frappe.db.set_value(
		"File",
		new.name,
		{"attached_to_doctype": ATTACHMENT, "attached_to_name": attachment, "attached_to_field": "file_url"},
	)
	meta["payment_revision"] = payment["version"] + 1
	frappe.db.set_value(
		ATTACHMENT,
		attachment,
		{"file_name": filename, "file_url": new.file_url, "parse_result_json": _replacement_meta(meta)},
	)
	frappe.db.set_value(
		"Overseas Cost Fee Evidence",
		{"attachment": attachment},
		"source_revision",
		frappe.db.get_value(ATTACHMENT, attachment, "modified"),
	)
	frappe.get_doc(costs.BATCH, batch).add_comment("Info", _("按财务退回更正物流凭证 {0}").format(attachment))
	return True


def _replace_proof(original):
	# The normal upload registrar commits mid-request. Keep this replacement in the caller's transaction.
	file = _expense_file()
	meta = frappe.parse_json(original.parse_result_json)
	new = frappe.get_doc(
		doctype=ATTACHMENT,
		batch=original.batch,
		version=original.version,
		source_type="Manual",
		attachment_type=original.attachment_type,
		source_doc_no=original.source_doc_no,
		parse_status="Draft",
		parse_result_json=_replacement_meta(meta),
		file_name=frappe.request.files["evidence"].filename[:140],
		file_url=file.file_url,
	).insert()
	# Inserting the Attach field binds the private File. Fail closed if that association changed.
	if not frappe.db.get_value(
		"File",
		{
			"name": file.name,
			"attached_to_doctype": ATTACHMENT,
			"attached_to_name": new.name,
			"file_url": new.file_url,
			"is_private": 1,
		},
		"name",
		for_update=True,
	):
		frappe.throw(_("凭证关联失败，请重新打开运单"))
	return new


@frappe.whitelist(methods=["POST"])
def correct_proof(key: str, revision: str, attachment: str, proof_revision: str, action: str):
	from overseas_costing.services import fee_service

	from .logistics_costs import receiving_fees

	if action not in ("remove", "replace"):
		raise frappe.PermissionError
	row, batch, header = _upload_target(key, revision)
	view, _editable = receiving_fees(batch, header.current_version, lock=True)
	if not view.get("can_add_local"):
		frappe.throw(_("当前核算批次不可修改，请重新打开运单"))
	doc, file = _locked_proof(batch, header.current_version, attachment, proof_revision)
	links = _pending_links(doc, file)
	new = _replace_proof(doc) if action == "replace" else None
	message = (
		_("替换物流凭证 {0} → {1}").format(doc.name, new.name)
		if new
		else _("删除物流凭证 {0}").format(doc.name)
	)
	fee_service.unlink_fee_evidence_for_attachment(doc.name, reason=message)
	if new:
		for rule, role in links:
			fee_service.link_pending_document(rule, new.as_dict(), role)
	frappe.get_doc(costs.BATCH, batch).add_comment("Info", message)
	# File.on_trash would unlink bytes before the last link check. A failed request must keep the original.
	frappe.delete_doc("File", file.name, ignore_on_trash=True)
	frappe.delete_doc(ATTACHMENT, doc.name, ignore_permissions=True)

	def cleanup():
		# Never report a committed replacement as failed or remove bytes still referenced by a cost record.
		try:
			if not frappe.db.exists(ATTACHMENT, {"file_url": file.file_url}):
				file._delete_file_on_disk()
		except Exception:
			frappe.logger().exception("Failed to clean up logistics File %s after correction", file.name)

	frappe.db.after_commit.add(cleanup)
	return _panel(row)


def _series(batches, items, normalize_uom=str.strip):
	"""Never blend currencies, units, drafts or old versions of the same batch."""
	groups = defaultdict(lambda: [Decimal(0), Decimal(0)])
	for item in items:
		b = batches.get(item.batch)
		if not b or b.current_version != item.version or b.status not in ("Confirmed", "Calculated"):
			continue
		try:
			values = json.loads(item.derived_json or "{}")
			unit = values.get("shipping_unit_cost") or {}
			uom = (unit.get("uom") or "").strip()
			uom = normalize_uom(uom) or uom
			price = Decimal(str(unit.get("amount_rmb")))
			qty = Decimal(str(values.get("shipping_quantity")))
			if (
				not uom
				or not price.is_finite()
				or not qty.is_finite()
				or qty <= 0
				or price <= 0
				or values.get("calculation_schema") != 2
			):
				continue
		except AttributeError, InvalidOperation, TypeError, ValueError:
			continue
		group = groups[item.batch, uom]
		group[0] += price * qty
		group[1] += qty
	points = []
	for (name, uom), (amount, qty) in groups.items():
		b = batches[name]
		points.append(
			dict(
				batch=b.batch_no or name,
				guide=b.waybill_no,
				date=str(b.source_created_at or b.creation)[:10],
				unit=uom,
				qty=float(qty),
				price=round(float(amount / qty), 6),
				confirmed=b.confirm_status == "Confirmed" and b.status == "Confirmed",
			)
		)
	return sorted(points, key=lambda x: (x["date"], x["batch"]))


@frappe.whitelist(methods=["GET"])
def trend(item: str):
	frappe.has_permission(packing.SHIPMENT, "read", throw=True)
	if not costs.can_access():
		raise frappe.PermissionError
	code = item.strip()
	if not code or len(code) > 140:
		frappe.throw(_("请选择物料编码"))
	batches = {
		b.name: b
		for b in frappe.get_list(
			costs.BATCH,
			filters={"status": ["in", ["Calculated", "Confirmed"]]},
			fields=[
				"name",
				"batch_no",
				"waybill_no",
				"current_version",
				"source_created_at",
				"creation",
				"status",
				"confirm_status",
			],
			limit=0,
		)
		if b.current_version
	}
	if not batches:
		return []
	items = frappe.get_all(
		"Overseas Cost Item",
		filters={
			"batch": ["in", list(batches)],
			"material_code": code,
			"is_excluded": 0,
			"version": ["in", [b.current_version for b in batches.values()]],
		},
		fields=["batch", "version", "derived_json"],
		limit=0,
	)
	from overseas_costing.services.erp_routing_service import normalize_erp_uom

	return _series(batches, items, normalize_erp_uom)
