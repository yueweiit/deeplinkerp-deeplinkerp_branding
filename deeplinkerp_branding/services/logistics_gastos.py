"""Daily, approved logistics expenses from configured applicants in the ERP OA mirror."""

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils.file_manager import get_content_hash
from frappe.utils.password import get_decrypted_password
from overseas_costing.services import fee_service as fees
from overseas_costing.services.calculate_service import _insert_audit_log
from overseas_costing.services.effective_logistics_source import current_source_bundle
from overseas_costing.services.logistics_settlement.fee_policy import is_final
from overseas_costing.services.logistics_settlement.store import Store

from . import bu_gastos as gastos
from . import logistics_arrival as arrival
from . import logistics_costs as costs
from . import logistics_dhl, logistics_ledger, operating_oa_http
from .operating_expenses import _oa_connection
from .operations import COMPANIES, FINANCE

SERVICE = "Logistics Gastos"
ADDITIONAL = "logistics_gastos_applicant"
LEGACY = "PROC-0DC5DE17-A29A-497C-8A1F-1324298A04AA"
DHL_PAYMENT = re.compile(r"PAGO DE LLEGADA DE (\d+) GUIAS? DHL[. ]*")
DHL_LABEL = "DHL 进口清关合计（含税费）"
GUIDE_REVIEW = "awb_allocation_plan:"
GUIDE_ESTIMATE = "estimate_after_approval"
GUIDE_NEEDS_PROOF = "awaiting_guide_proof"
DESTINATION_SLOTS = {"customs_clearance_fee": "clearance_fee", "import_tax": "tax_certificate"}
ATTACHMENT = "Overseas Cost Attachment"
CURRENCIES = {"Peso比索": "MXN", "Dólar美元": "USD", "美元": "USD", "人民币": "RMB", "CNY": "RMB"}
MODES = {"海运": "SEA", "空运": "AIR", "快递": "EXPRESS"}
# Require whole identifiers. In particular, endings printed on bank receipts are not unique.
IDENTIFIER = re.compile(r"(?<![A-Z0-9])[A-Z0-9][A-Z0-9.-]{5,30}[A-Z0-9](?![A-Z0-9])")
CHARGES = {
	"deposit": r"GARANTIA|保证金|押金",
	"tax_certificate": r"IMPUESTO|ARANCEL|PEDIMENTO|进口税|关税|税费",
	"clearance_fee": r"GESTION (?:DEL AGENTE|ADUANAL)|DESPACHO|HONORARIOS (?:ADUANALES|DEL AGENTE)|GASTOS ADUANALES|清关费|报关费",
	"destination_delivery": r"TRANSPORTE TERRESTRE|FLETE (?:LOCAL|TERRESTRE)|ENTREGA LOCAL|当地配送|当地快递|陆运费",
	"express_surcharge": r"COMBUSTIBLE|FUEL SURCHARGE|燃油附加|快递附加费",
	"超重费": r"SOBRE ?PESO|EXCESO DE PESO|超重费",
	"bill": r"FLETE (?:INTERNACIONAL|AEREO|MARITIMO)|INTERNATIONAL FREIGHT|国际运费|国际快递费|国际空运费|国际海运费",
	"卸柜操作费": r"DISCHARGE|DESCARGA|卸柜|卸货",
	"仓储费": r"ALMACENAJE|ALMACENAMIENTO|仓储费",
	"滞箱费": r"DEMORAS|DEMURRAGE|滞箱费",
	"船公司放货及集装箱操作杂费": r"CARGOS LOCALES|LIBERACION (?:DE|DEL) CONTENEDOR|放货费",
}


class Review(Exception):
	"""A known ambiguity. Never substitute a guessed shipment, split, or amount."""


def _lines(form):
	return [r["rowValue"] for r in gastos._array(gastos._field(form, "填写主体，事项说明和金额", "name"))]


def _classify(item):
	# An old form has no cost-bearing company. Keep those statements for restricted review only.
	if item.process_code == LEGACY:
		old = {str(f.get("name")): f.get("value") for f in item.form}
		item.form = [
			{
				"name": "币种",
				"value": "MXN" if gastos._field(item.form, "币种Moneda", "name") == "比索Peso" else "",
			},
			{
				"name": "填写主体，事项说明和金额",
				"value": [
					{
						"rowValue": [
							{
								"label": "事项说明",
								"value": next((v for k, v in old.items() if k.startswith("事项说明")), ""),
							},
							{"label": "金额", "value": gastos._field(item.form, "金额importe", "name")},
						]
					}
				],
			},
		]
	notes = [_plain(str(gastos._field(line, "事项说明") or "")).strip() for line in _lines(item.form)]
	kind = str(gastos._field(item.form, "费用类型", "name") or "")
	# Angelica's DHL statements have appeared under both professional services and electricity.
	item.pooled = any("DHL" in note and re.search(r"\bGUIAS\b|LLEGADA|多票", note) for note in notes)
	if item.pooled:
		return True
	if item.process_code == LEGACY:
		return False
	if kind.endswith("运输物流"):
		return True
	return any(
		re.search(r"ADUAN|PEDIMENTO|ARANCEL|进口税|清关费|报关费", n)
		or (kind.endswith("税费") and "IMPUESTOS FEDERALES" not in n)
		for n in notes
	)


def _read(corp, user, instance=None, *, reported=None):
	from dataclasses import replace

	from psycopg.errors import ConnectionTimeout

	# The review drawer may read only the server's most recent scheduled worklist.
	where, value = (
		("business_id=ANY(%s)", reported) if reported is not None else ("originator_user_id=%s", user)
	)
	source = _oa_connection()
	try:
		db = source._connection()
	except ConnectionTimeout:
		# Retry the read-only handshake before any query. Do not replay a guide or serve stale evidence.
		source.config = replace(source.config, connect_timeout=max(10, source.config.connect_timeout))
		db = source._connection()
	with db, db.cursor() as cur:
		cur.execute(
			f"""SELECT corp_id,process_instance_id,business_id,originator_user_id,status,result,deleted_at,
				updated_at,form_component_values,process_code,raw_payload->'operationRecords' as operations
			FROM costing_read.approval_instances_v2
			WHERE corp_id=%s AND process_code=ANY(%s) AND {where}
			AND form_component_values::text ~* '物流|税费|DHL|ADUAN|PEDIMENTO|ARANCEL|进口税|清关费|报关费'
			"""
			+ (" AND process_instance_id=%s" if instance else " ORDER BY create_time,business_id"),
			(corp, [gastos.PROCESS, LEGACY], value) + ((instance,) if instance else ()),
		)
		items = {}
		for raw in cur.fetchall():
			form = gastos._array(raw["form_component_values"])
			item = frappe._dict(raw, form=form, documents=[])
			if _classify(item):
				if not item.pooled:
					item.pop("operations")
				items[item.process_instance_id] = item
		if items:
			cur.execute(
				"""SELECT corp_id,process_instance_id,file_id,file_name,sha256,attachment_origin,
					actual_size,archive_status,content_quality FROM costing_read.attachment_archives_v2
				WHERE corp_id=%s AND process_instance_id=ANY(%s) AND retired_at IS NULL
				ORDER BY process_instance_id,file_id""",
				(corp, list(items)),
			)
			for entry in cur.fetchall():
				items[entry["process_instance_id"]].documents.append(dict(entry))
	return list(items.values())


def _index(rows):
	result = defaultdict(dict)
	for row in rows:
		for field in ("tracking", "bill", "waybill", "containers", "approval_no"):
			for token in IDENTIFIER.findall(str(row.get(field) or "").upper()):
				if re.search(r"\d{4}", token):
					result[token][row["key"]] = row
	return result


def _match(index, note):
	candidates = {}
	for token in IDENTIFIER.findall(note):
		if token in index:
			candidates.update(index[token])
		elif re.search(r"\d{6}", token):
			raise Review("unknown_number")
	if len(candidates) != 1:
		raise Review("check_shipment")
	row = next(iter(candidates.values()))
	if row.get("review") or row.get("shared_approval") or row.get("split"):
		raise Review("check_shipment")
	return row


def _plain(text):
	return "".join(c for c in unicodedata.normalize("NFKD", text.upper()) if not unicodedata.combining(c))


def _charge(form, note, mode, category=""):
	route = str(gastos._field(form, "物流", "name") or "")
	if route and not route.endswith(mode):
		raise Review("mode_mismatch")
	subtype = str(gastos._field(form, mode, "name") or "")
	if re.search(r"ANTICIPO|REEMBOLSO|DEVOLUCION|CANCELA|INCLUID|退回|冲销|预付|已含", note):
		raise Review("check_breakdown")
	hits = [key for key, rx in CHARGES.items() if re.search(rx, note)]
	if not hits and "保证金" in subtype:
		hits = ["deposit"]
	if not hits and mode == "海运" and "陆运费" in subtype and re.search(r"\bTRANSPORTE\b", note):
		hits = ["destination_delivery"]
	if not hits and "本地费用" in subtype:
		hits = ["本地费用"]
	if not hits and category in CHARGES:
		hits = [category]
	if len(hits) != 1:
		raise Review("check_breakdown")
	slot = hits[0]
	if slot == "超重费" and mode == "快递":
		slot = "express_surcharge"
	if slot == "bill" and "陆运费" in subtype:
		raise Review("check_breakdown")
	if "本地费用" in subtype and slot in ("bill", "tax_certificate", "deposit"):
		raise Review("check_breakdown")
	if ("保证金" in subtype and slot != "deposit") or ("税费" in subtype and slot != "tax_certificate"):
		raise Review("check_breakdown")
	if slot == "deposit" and mode != "海运":
		raise Review("check_breakdown")
	return slot


def _parse(item, index, *, selected=None, category=""):
	form = item.form
	lines = gastos._array(gastos._field(form, "填写主体，事项说明和金额", "name"))
	if len(lines) != 1:
		raise Review("check_breakdown")
	line = lines[0]["rowValue"]
	note = _plain(str(gastos._field(line, "事项说明") or ""))
	row = selected or _match(index, note)
	if row.get("shared_approval") or row.get("split"):
		raise Review("check_shipment")
	mode = str(row.get("mode") or "").split(" ")[0]
	if mode not in MODES:
		raise Review("check_mode")
	slot = _charge(form, note, mode, category)
	if category and slot != category:
		raise Review("check_breakdown")
	raw = str(gastos._field(form, "币种", "name") or "").strip()
	currency = CURRENCIES.get(raw, raw.upper())
	amount = gastos._cents(gastos._field(line, "金额"))
	total = gastos._field(form, "总金额", "name")
	company = str(gastos._field(line, "费用承担主体") or "").strip()
	if (
		currency not in ("MXN", "USD", "RMB")
		or not company
		or (total not in (None, "") and amount != gastos._cents(total))
	):
		raise Review("check_amount")
	return row, frappe._dict(
		slot=slot,
		amount=str(Decimal(amount) / 100),
		currency=currency,
		company=company,
		mode=MODES[mode],
		instance=item.process_instance_id,
		approval=item.business_id,
	)


def _company(value):
	name = _plain(value).strip()
	for alias, code in gastos.ENTITIES.items():
		if name == alias or (
			name.startswith(alias) and re.fullmatch(r"[\s\u4e00-\u9fff]+", name[len(alias) :])
		):
			return code
	return ""


def _guide_basis(item, row, source):
	# Approvals can advance without changing the statement or the consignment.
	sheet = row.get("excel") or {}
	return arrival.packing._digest(
		item.corp_id,
		item.process_instance_id,
		item.originator_user_id,
		_lines(item.form),
		[(note, [a.get("fileId") for a in op.get("attachments") or []]) for op, note in _comments(item)],
		row["key"],
		row.get("company"),
		row.get("destination"),
		sheet.get("label"),
		sheet.get("goods"),
		source.get("id"),
		source.get("fields"),
	)


def _manifest_digest(item):
	# Keep approval transitions out of the fingerprint. The reviewed evidence and amounts must stay identical.
	return arrival.packing._digest(
		_guide_basis(item, {"key": ""}, {}),
		item.business_id,
		sorted(
			(str(d["file_id"]), d["sha256"])
			for d in item.documents
			if d["attachment_origin"] == "comment" or str(d["file_name"]).lower().endswith(".xlsx")
		),
	)


def _approved_plan(item, row, charge, head, source, files):
	# Only the reviewed expense instance and the original batch/version can replace an OA estimate.
	plans = frappe.db.sql(
		"""SELECT batch, version, new_value FROM `tabOverseas Cost Audit Log`
		WHERE field_name=%s AND action_type='EDIT' AND operator_name='Administrator'
		AND JSON_VALUE(new_value,'$.guide')=%s ORDER BY creation DESC LIMIT 1""",
		(GUIDE_REVIEW + item.business_id, charge.guide),
		as_dict=True,
	)
	if not plans:
		return None
	record = plans[0]
	plan = json.loads(record.new_value)
	if plan.get("financial_action") != GUIDE_ESTIMATE or not _approved(item):
		raise Review("check_existing")
	proof = plan["receipt"]["evidence"]
	if files != {proof["file_id"]: proof["sha256"]}:
		raise Review("changed_document")
	if (
		record.batch != arrival._batch(row)
		or record.version != head["current_version"]
		or head.get("waybill_no") != charge.guide
		or plan["expense_approval"] != charge.approval
		or (plan["logistics_approval"] or "") != (source.get("approval_no") or "")
		or plan["basis_digest"] != _guide_basis(item, row, source)
		or (plan.get("manifest_digest") and plan["manifest_digest"] != _manifest_digest(item))
		or plan["currency"] != charge.currency
		or plan["total_cents"] != gastos._cents(charge.amount)
		or [(s["company"], s["cents"]) for s in plan["allocation"]] != [(charge.company, plan["total_cents"])]
	):
		raise Review("changed_target")
	return plan


def _target(item, row, charge, *, files=None):
	batch = arrival._batch(row)
	if not arrival._can_upload(row, batch):
		raise Review("not_writable")
	bundle = current_source_bundle(batch, lock=True)
	if not bundle:
		raise Review("not_writable")
	head = bundle["batch"]
	version = head["current_version"]
	if not costs.accepts_fee_import(batch, version, bundle) or head.get("writeback_status") != "Not Started":
		raise Review("not_writable")
	source = bundle.get("source") or {}
	if source and (source.get("corp") != item.corp_id or source["approval_no"] != row.get("approval_no")):
		raise Review("check_shipment")
	if charge.mode != fees.resolve_transport_mode(head["transport_mode"]):
		raise Review("mode_mismatch")
	company = _company(charge.company)
	plan = _approved_plan(item, row, charge, head, source, files) if charge.get("guide") else None
	entities = [str(v) for k, v in (source.get("fields") or {}).items() if "业务主体" in k and v]
	if row.get("company"):
		entities.append(row["company"])
	if charge.get("guide"):
		# Only an explicit recipient-company label may corroborate a charge. No city or nickname guesses.
		destination = _plain(str(row.get("destination") or ""))
		match = re.search(r"NOMBRE DE EMPRESA\s*[:：]\s*(.+?)(?=\s+RFC\b|[\r\n]|$)", destination)
		if match:
			entities.append(match[1].strip())
		if not entities and not plan:
			raise Review("company_mismatch")
	if not company or (not plan and any(_company(v) != company for v in entities)):
		raise Review("company_mismatch")
	if (bundle["context"].get("freight") or {}).get("selected"):
		raise Review("settlement_in_use")
	if ("DDP" in str(head.get("business_type")) or "DDP" in row["mode"]) and charge.slot in (
		"tax_certificate",
		"clearance_fee",
		DHL_LABEL,
	):
		raise Review("check_ddp")
	store = Store.frappe()
	for s in store.find("source", corp=item.corp_id, instance=item.process_instance_id):
		if (
			store.find("binding", expense_id=s["id"])
			or store.find("freight_claim", source_id=s["id"])
			or any(r["status"] == "active" for r in store.find("payment_claim", source_id=s["id"]))
		):
			raise Review("settlement_in_use")
	return batch, version, plan


def _plan(batch, version, charge, previous, *, reviewed=None):
	view, editable = costs.receiving_fees(batch, version, lock=True)
	if not view.get("can_add_local"):
		raise Review("not_writable")
	if previous and (previous.batch != batch or previous.version != version):
		raise Review("changed_target")
	if charge.slot == "deposit":
		return None, None, {}
	rules = fees._query_rules(batch, version)
	protected = [r for r in rules if is_final(r) or r.source_binding_id]
	if protected and not (
		reviewed
		and reviewed.get("manifest_digest")
		and charge.get("guide")
		and charge.slot == DHL_LABEL
		and all(r.logical_fee_key == "international_express_fee" for r in protected)
	):
		raise Review("settlement_in_use")
	if charge.get("guide"):
		if reviewed and reviewed["rules_digest"] != arrival.packing._digest(rules):
			raise Review("changed_fee")
		# Existing manual zeroes stay untouched. The ordinary path refuses any nonzero component.
		if reviewed and reviewed.get("preserve_zero"):
			reviewed = None
		for k, v in view["values"].items():
			if reviewed and k in DESTINATION_SLOTS.values():
				continue
			if k != "bill" and (v.get("status") == "ACTUAL" or Decimal(str(v.get("amount") or 0))):
				raise Review("amount_conflict")
		for key, alias in DESTINATION_SLOTS.items():
			components = [r for r in rules if fees.map_historical_fee_key(r, charge.mode) == key]
			if reviewed and (
				alias not in editable
				or (not components and view["values"][alias]["amount"] not in (None, ""))
			):
				raise Review("changed_fee")
			if len(components) > 1 or any(
				not fees.fee_is_active(r)
				or r.amount_status not in ("MISSING", "ESTIMATED")
				or (r.amount and not reviewed)
				or (
					reviewed
					and (
						r.currency != "MXN"
						or not str(r.amount_revision).startswith("oa:")
						or r.scope_revision != r.amount_revision
					)
				)
				or frappe.db.exists("Overseas Cost Fee Evidence", {"fee_rule": r.name})
				for r in components
			):
				raise Review("check_existing")
	elif charge.slot != "bill" and any(v.get("label") == DHL_LABEL for v in view["values"].values()):
		raise Review("check_existing")
	slots = {v[0]: k for k, v in costs.receiving_slots(charge.mode).items()}
	slot = charge.slot
	change = dict(amount=charge.amount, currency=charge.currency)
	if slot not in slots:
		if slot in ("bill", "express_surcharge", "destination_delivery", "tax_certificate", "clearance_fee"):
			raise Review("mode_mismatch")
		change["label"] = slot
		slot = "other_custom:" + hashlib.sha256(charge.instance.encode()).hexdigest()[:32]
	key = slots.get(slot, slot)
	existing = [r for r in rules if fees.map_historical_fee_key(r, charge.mode) == key]
	rule = existing[0] if existing else None
	if len(existing) > 1 or (
		rule
		and (
			not fees.fee_is_active(rule)
			or slot not in editable
			or frappe.db.exists("Overseas Cost Fee Evidence", {"fee_rule": rule.name, "is_final": 1})
		)
	):
		raise Review("protected")
	if previous and (not rule or previous.saved.get("rule") != rule.name):
		raise Review("changed_fee")
	value = view["values"].get(slot)
	if value and value["amount"] not in (None, ""):
		if value["currency"] == charge.currency and Decimal(str(value["amount"])) == Decimal(charge.amount):
			if (
				rule
				and not previous
				and (
					str(rule.remark or "").startswith("钉钉费用支出 ")
					or frappe.db.exists("Overseas Cost Fee Evidence", {"fee_rule": rule.name})
				)
			):
				raise Review("check_existing")
			if rule:
				return key, rule, {}
		elif rule or Decimal(str(value["amount"])):
			raise Review("amount_conflict")
	if previous:
		raise Review("changed_fee")
	if value and slot not in editable:
		raise Review("protected")
	for other, data in view["values"].items():
		if reviewed and other in DESTINATION_SLOTS.values():
			continue
		if (
			other != slot
			and "label" in change
			and data.get("label") == change["label"]
			and data["currency"] == charge.currency
		):
			raise Review("check_existing")
		if other != slot and data["currency"] == charge.currency and data["amount"] not in ("", None):
			if Decimal(str(data["amount"])) == Decimal(charge.amount):
				raise Review("check_existing")
	update = dict(batch=batch, version=version, revision=view["revision"], amounts={slot: change})
	if reviewed:
		update["included"] = dict.fromkeys(DESTINATION_SLOTS.values(), key)
	return key, rule, update


def _available(doc):
	return (
		doc["archive_status"] == "archived"
		and doc["content_quality"] == "original"
		and doc["sha256"]
		and (doc.get("file_name") or "").lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif"))
	)


def _original(url, doc):
	raw = operating_oa_http.download_attachment(url, doc, doc["actual_size"])
	if len(raw) != doc["actual_size"] or hashlib.sha256(raw).hexdigest() != doc["sha256"]:
		raise Review("bad_document")
	return raw, arrival.expense_extension(doc["file_name"], raw)


def _documents(url, item, previous):
	known = (previous.saved.get("files") if previous else {}) or {}
	available = {str(doc["file_id"]): doc["sha256"] for doc in item.documents}
	if any(available.get(k) != v for k, v in known.items()):
		raise Review("changed_document")
	new, pending = [], int(not item.documents)
	seen = set(known.values())
	for doc in item.documents:
		digest = doc["sha256"]
		if not _available(doc):
			pending += 1
			continue
		if digest in seen:
			continue
		raw, ext = _original(url, doc)
		new.append((doc, raw, ext))
		seen.add(digest)
	return new, pending


def _existing_file(raw):
	# The OA archive can already have an unassigned private File in ERP.
	matches = frappe.get_all(
		"File",
		filters={"content_hash": get_content_hash(raw)},
		fields=["name", "file_url", "is_private", "attached_to_doctype", "attached_to_name"],
	)
	if not matches:
		return None
	if (
		any(not f.is_private or f.attached_to_doctype or f.attached_to_name for f in matches)
		or len({f.file_url for f in matches}) != 1
		or frappe.db.exists(ATTACHMENT, {"file_url": matches[0].file_url})
	):
		raise Review("document_in_use")
	file = frappe.get_doc("File", matches[0].name)
	if file.get_content(encodings=()) != raw:
		raise Review("file_conflict")
	return file


def _attach(item, batch, version, mode, rule, doc, raw, ext, existing):
	# The interactive registrar commits and starts AI review. These originals must commit with the estimate.
	code = "fee_evidence_" + rule.logical_fee_key if rule else "sea_deposit"
	label = rule.expense_category if rule else "保证金"
	note = "钉钉费用支出 " + item.business_id
	meta = dict(
		manual_document=dict(
			slot_code=code,
			slot_label=label,
			logistics_type=mode,
			manual_note=note,
			required=False,
			registered_at=str(frappe.utils.now_datetime()),
		),
		gastos=dict(
			doc,
			business_id=item.business_id,
			process_code=item.process_code or gastos.PROCESS,
			approval_status=item.status,
		),
		automatic_processing=dict(status="REVIEW_REQUIRED" if rule else "AUDIT_ONLY", changed_count=0),
	)
	if not rule:
		meta.update(excluded=True, cost_source_allowed=False, exclusion_reason="保证金仅留档")
	row = frappe.get_doc(
		doctype=ATTACHMENT,
		batch=batch,
		version=version,
		source_type="Manual",
		source_doc_no=item.business_id,
		oa_attachment_origin="Comment" if doc["attachment_origin"] == "comment" else "Form",
		attachment_type="Other",
		file_name=doc["file_name"][:140],
		parse_status="Draft",
		parse_result_json=json.dumps(meta, ensure_ascii=False),
		remark=note,
	).insert()
	file = (
		existing.create_attachment_copy(ATTACHMENT, row.name, attached_to_field="file_url")
		if existing
		else frappe.get_doc(
			doctype="File",
			is_private=1,
			content=raw,
			file_name=f"expense-{frappe.generate_hash(length=16)}.{ext}",
			attached_to_doctype=ATTACHMENT,
			attached_to_name=row.name,
			attached_to_field="file_url",
		).insert()
	)
	if (
		not file.is_private
		or not file.file_url.startswith("/private/files/")
		or file.attached_to_name != row.name
	):
		raise Review("file_conflict")
	row.file_url = file.file_url
	row.save()
	if rule:
		fees.link_pending_document(rule, row.as_dict(), rule.required_evidence_role or "expense_invoice")


def _approved(item):
	return not item.deleted_at and item.status == "COMPLETED" and str(item.result).lower() == "agree"


def _process(item, index, url, user, dry_run, *, selected=None, category="", ledger=None):
	if item.pooled:
		# A multi-guide payment must never go through the single-shipment manual action.
		raise Review("check_breakdown")
	number = item.business_id
	if not re.fullmatch(r"\d{15,32}", number or ""):
		raise Review("bad_approval")
	field = "gastos:" + number
	previous = frappe.db.get_value(
		"Overseas Cost Audit Log",
		{"field_name": field},
		["batch", "version", "new_value"],
		order_by="creation desc",
		as_dict=True,
	)
	# The first, manually reconciled approvals can span multiple fees, including adjusted invoices.
	old = frappe.get_all(
		ATTACHMENT, filters={"source_doc_no": number}, fields=["batch", "version", "parse_result_json"]
	)
	if selected and (previous or old or not _approved(item)):
		raise Review("check_existing")
	if not _approved(item):
		if item.status == "RUNNING" and not item.deleted_at:
			return dict(status="pending")
		return dict(status="check_withdrawn" if old or previous else "excluded")
	if not previous and old:
		if any(
			(json.loads(d.parse_result_json or "{}").get("gastos") or {}).get("process_instance_id")
			!= item.process_instance_id
			for d in old
		):
			raise Review("check_existing")
		return dict(
			status="previously_linked", missing=sum(d["archive_status"] != "archived" for d in item.documents)
		)
	if previous:
		previous.saved = json.loads(previous.new_value)
		chosen = previous.saved.get("selection")
		if chosen:
			selected = (ledger or {}).get(chosen["key"])
			if not selected or chosen["identity"] != arrival._identity(selected):
				raise Review("changed_target")
			category = chosen["category"]
	row, charge = _parse(item, index, selected=selected, category=category)
	if selected:
		charge["statement"] = arrival.packing._digest(item.form)
	if previous:
		if previous.saved["charge"] != charge or any(
			(d.batch, d.version) != (previous.batch, previous.version) for d in old
		):
			raise Review("changed_approval")
		if len(old) != len(previous.saved["files"]):
			raise Review("changed_document")
	new, missing = _documents(url, item, previous)
	if previous and not new:
		return dict(status="unchanged", missing=missing)
	if charge.slot == "deposit" and not new:
		raise Review("missing_deposit_document")
	if _read(item.corp_id, user, item.process_instance_id) != [item]:
		raise Review("source_changed")
	# Start a fresh transaction after external I/O. Recheck settlement ownership and finance locks here.
	frappe.db.rollback()
	selection = dict(key=row["key"], identity=arrival._identity(row), category=category) if selected else None
	return _apply(item, row, charge, previous, new, missing, dry_run, selection=selection)


def _apply(item, row, charge, previous, new, missing, dry_run, *, selection=None):
	number = item.business_id
	files = previous.saved["files"] if previous else {}
	files.update({str(doc["file_id"]): doc["sha256"] for doc, _, _ in new})
	batch, version, plan = _target(item, row, charge, files=files)
	key, rule, change = _plan(batch, version, charge, previous, reviewed=plan)
	existing = [_existing_file(raw) for _, raw, _ in new]
	if change and not dry_run:
		origin = "钉钉费用支出 " + number
		if plan:
			origin += " · " + charge.guide + " · 费用承担 " + charge.company
			if plan.get("mixed_cargo"):
				origin += " · 合寄待核实"
		costs.save_receiving_fees(**change, origin=origin)
		rules = fees._query_rules(batch, version)
		(rule,) = [r for r in rules if r.logical_fee_key == key]
		if (
			plan
			and not plan.get("preserve_zero")
			and {
				r.logical_fee_key
				for r in rules
				if r.amount_status == "INCLUDED" and r.included_in_fee_key == key
			}
			!= DESTINATION_SLOTS.keys()
		):
			raise Review("verify_amount")
		if (
			rule.amount_status != "ESTIMATED"
			or Decimal(str(rule.amount)) != Decimal(charge.amount)
			or rule.currency != charge.currency
		):
			raise Review("verify_amount")
	if not dry_run:
		for (doc, raw, ext), file in zip(new, existing, strict=True):
			_attach(item, batch, version, charge.mode, rule, doc, raw, ext, file)
		_insert_audit_log(
			batch_doc_name=batch,
			version_name=version,
			action_type="EDIT",
			field_name="gastos:" + number,
			new_value=json.dumps(
				dict(charge=charge, rule=rule.name if rule else None, files=files, selection=selection),
				ensure_ascii=False,
			),
			action_remark=("手动关联 " if selection else "") + "钉钉费用支出 " + number,
		)
	return dict(
		status="estimated" if change else ("deposit" if not key else "matched"),
		batch=batch,
		documents=len(new),
		missing=missing,
	)


def _comments(item):
	for op in gastos._array(item.operations):
		if op.get("type") == "ADD_REMARK" and op.get("userId") == item.originator_user_id:
			note = str(op.get("remark") or "").strip()
			if re.match(r"^\d{10}(?!\d)", note):
				yield op, note


def _statement(item):
	"""Only amounts actually written by the applicant, reconciled to the whole MXN claim."""
	lines = _lines(item.form)
	raw = gastos._field(item.form, "币种", "name")
	if not lines or CURRENCIES.get(raw, raw) != "MXN":
		raise Review("check_amount")
	expected, counts = Counter(), Counter()
	for line in lines:
		number = DHL_PAYMENT.fullmatch(_plain(str(gastos._field(line, "事项说明") or "")).strip())
		entity = _company(str(gastos._field(line, "费用承担主体") or ""))
		if not number or (not entity and item.process_code != LEGACY):
			raise Review("check_breakdown")
		expected[entity] += gastos._cents(gastos._field(line, "金额"))
		counts[entity] += int(number[1])
	total = gastos._field(item.form, "总金额", "name")
	if total and gastos._cents(total) != sum(expected.values()):
		raise Review("check_amount")

	parts, references = [], []
	aliases = {"YW": "MX002", "YUEWEI": "MX001", "LEMOS": "MX003"}
	for op, note in _comments(item):
		cells = [c.strip() for c in note.split("\t")]
		price = next((i for i, c in enumerate(cells) if c.startswith("$")), -1)
		if price == -1 and len(expected) == 1 and len(cells) == 3 and re.fullmatch(r"\d{10}", cells[0]):
			references.append(cells[0])
			counts[next(iter(expected))] -= 1
			continue
		if price < 1 or not re.fullmatch(r"\$\s*(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?", cells[price]):
			raise Review("check_breakdown")
		amount = gastos._cents(cells[price].lstrip("$ "))
		tag = cells[price + 1].upper() if len(cells) > price + 1 else ""
		entity = aliases.get(tag) or _company(tag)
		if not tag and len(expected) == 1:
			entity = next(iter(expected))
		proofs = [
			str(a["fileId"])
			for a in op.get("attachments") or []
			if a.get("fileId")
			and str(a.get("fileName", "")).lower().endswith((".pdf", ".jpg", ".png", ".jpeg"))
		]
		if not re.fullmatch(r"\d{10}", cells[0]):
			raise Review("check_breakdown")
		parts.append(frappe._dict(guide=cells[0], cents=amount, entity=entity, tag=tag, proofs=proofs))
	if sum(p.cents for p in parts) != sum(expected.values()):
		raise Review("check_amount")
	# A shared guide appears once in the statement but once per company in the header.
	# Validate the residual, never allocate it to either company automatically.
	for p in parts:
		if p.entity in expected:
			expected[p.entity] -= p.cents
			counts[p.entity] -= 1
		elif p.tag == "YW-YUE" and {"MX001", "MX002"} <= expected.keys():
			for entity in ("MX001", "MX002"):
				counts[entity] -= 1
		else:
			raise Review("company_mismatch")
	if (
		any(counts.values())
		or any(v < 0 for v in expected.values())
		or any(v and k not in ("MX001", "MX002") for k, v in expected.items())
	):
		raise Review("check_breakdown")
	if references and (not parts or len(references) != 1 or references[0] in {p.guide for p in parts}):
		raise Review("check_breakdown")
	if item.get("business_id") and item.get("pooled"):
		plans = _guide_reviews([item]).get(item.business_id, {})
		if references or any(p.get("manifest_digest") for p in plans.values()):
			_review_manifest(item, parts, references, plans)
	elif references:
		raise Review("check_breakdown")
	return parts


def _review_manifest(item, parts, references, plans):
	"""Resolve only signed-off guide rows. Never infer a fee from a blank line or an adjacent receipt."""
	digest = _manifest_digest(item)
	proofs = {str(d["file_id"]): d["sha256"] for d in item.documents if _available(d)}
	used = Counter(
		p["receipt"]["evidence"]["sha256"]
		for p in plans.values()
		if p.get("manifest_digest") and p.get("financial_action") != GUIDE_NEEDS_PROOF
	)
	for part in parts:
		plan = plans.get(part.guide) or {}
		if references and not plan:
			part.hold = "check_breakdown"
			continue
		if not references and not plan.get("manifest_digest"):
			continue
		if (
			plan.get("manifest_digest") != digest
			or plan.get("reference_guides", []) != references
			or plan.get("source_company") != COMPANIES.get(part.entity)
			or plan.get("total_cents") != part.cents
			or len(plan.get("allocation", [])) != 1
		):
			part.hold = "changed_target"
			continue
		share = plan["allocation"][0]
		company = _company(share["company"])
		if plan.get("financial_action") == GUIDE_NEEDS_PROOF:
			# The company is confirmed, but the attachment belongs to a different guide.
			part.hold, part.proofs = "missing_guide_proof", []
			if company and share["cents"] == part.cents:
				part.entity = company
			else:
				part.hold = "changed_target"
			continue
		proof = plan["receipt"]["evidence"]
		if not company or share["cents"] != part.cents or plan.get("financial_action") != GUIDE_ESTIMATE:
			part.hold = "check_existing"
		elif proofs.get(proof["file_id"]) != proof["sha256"] or used[proof["sha256"]] != 1:
			part.hold = "changed_document"
		else:
			part.entity, part.proofs = company, [proof["file_id"]]
			part.reviewed = True


def _guide_charge(item, part, row, url, dry_run):
	if part.get("hold"):
		raise Review(part.hold)
	if (
		row.get("tracking") != part.guide
		or row.get("mode") != "快递"
		or not re.search(r"DHL|敦豪", str(row.get("carrier") or ""), re.I)
	):
		raise Review("check_shipment")
	if not part.entity:
		raise Review("company_mismatch")
	charge = frappe._dict(
		slot=DHL_LABEL,
		amount=str(Decimal(part.cents) / 100),
		currency="MXN",
		mode="EXPRESS",
		company=COMPANIES[part.entity],
		guide=part.guide,
		instance=item.process_instance_id,
		approval=item.business_id,
	)
	# Keep gastos:<approval> intact for the payable evidence collector. The guide is part of the charge.
	prior = frappe.db.sql(
		"""
		SELECT batch,version,new_value FROM `tabOverseas Cost Audit Log`
		WHERE field_name LIKE 'gastos:%%' AND JSON_VALUE(new_value,'$.charge.guide')=%s
		ORDER BY creation DESC LIMIT 1
	""",
		(part.guide,),
		as_dict=True,
	)
	docs = [
		d for d in item.documents if d["attachment_origin"] == "comment" and str(d["file_id"]) in part.proofs
	]
	if prior:
		saved = json.loads(prior[0].new_value)
		if prior[0].batch != arrival._batch(row) or saved["charge"] != charge:
			raise Review("check_existing")
		if prior[0].version != frappe.db.get_value("Overseas Cost Batch", prior[0].batch, "current_version"):
			raise Review("changed_target")
		if saved["files"] != {str(d["file_id"]): d["sha256"] for d in docs}:
			raise Review("changed_document")
		return dict(status="unchanged")
	if not docs or len(docs) != len(part.proofs) or not all(_available(d) for d in docs):
		raise Review("missing_guide_proof")
	digests = {d["sha256"] for d in docs}
	if not part.get("reviewed") and any(
		d["sha256"] in digests and str(d["file_id"]) not in part.proofs for d in item.documents
	):
		raise Review("changed_document")
	new, missing = _documents(url, frappe._dict(documents=docs), None)
	if not new or missing:
		raise Review("missing_guide_proof")
	for doc, _raw, _ext in new:
		# Other attachments on the approval belong to other companies. Only attach the comment's file.
		numbers = re.findall(r"(?<!\d)\d{10}(?!\d)", doc["file_name"])
		if numbers and set(numbers) != {part.guide}:
			raise Review("changed_document")
	if _read(item.corp_id, item.originator_user_id, item.process_instance_id) != [item]:
		raise Review("source_changed")
	frappe.db.rollback()
	return _apply(item, row, charge, None, new, 0, dry_run)


def _pool(item, parts, index, duplicates, url, dry_run):
	out = []
	review = False
	for p in parts:
		try:
			if duplicates[p.guide] > 1:
				raise Review("duplicate_guide")
			if p.get("hold"):
				raise Review(p.hold)
			if not p.entity:
				raise Review("company_mismatch")
			row = _match(index, p.guide)
			if not _approved(item):
				result = dict(status="pending")
			else:
				result = _guide_charge(item, p, row, url, dry_run)
				if not dry_run and result.get("batch"):
					# Keep one reconciled shipment independent of failures on later rows.
					frappe.db.commit()  # nosemgrep: frappe-manual-commit
		except Review as exc:
			review = True
			result = dict(status="review", reason=str(exc))
		except Exception as exc:
			# Previous guides may already have committed. Keep those results and retry only failures.
			result = dict(status="failed", reason=type(exc).__name__)
		finally:
			frappe.db.rollback()
		result.pop("batch", None)
		out.append(
			dict(guide=p.guide, company=COMPANIES.get(p.entity), amount=f"{p.cents / 100:.2f}", **result)
		)
	status = "pending" if not _approved(item) else ("review" if review else "linked")
	if any(o["status"] == "failed" for o in out):
		status = "failed"
	return dict(status=status, guides=out, documents=sum(o.get("documents", 0) for o in out))


def can_review():
	return bool(
		set(frappe.get_roles()) & (FINANCE | {"System Manager"})
		and frappe.has_permission("DLP Shipment", "read")
		and frappe.has_permission(ATTACHMENT, "read")
		and arrival.costs.can_access("write")
	)


def _review_items(number=None):
	"""Recheck the last server run against OA and the live ledger, including links made since the run."""
	if not can_review():
		raise frappe.PermissionError
	run = frappe.db.get_value(
		"Integration Request",
		{"integration_request_service": SERVICE, "owner": "Administrator"},
		["creation", "output"],
		order_by="creation desc",
		as_dict=True,
	)
	reports = (
		{
			r["approval"]: r
			for r in json.loads(run.output)
			if (not number or r["approval"] == number)
			and (r["status"] in ("review", "failed", "pending", "check_withdrawn") or r.get("missing"))
		}
		if run
		else {}
	)
	if not reports:
		return "", run and run.creation, []
	url, corps = operating_oa_http.configuration()
	if len(corps) != 1:
		raise frappe.PermissionError
	items = _read(corps[0], None, reported=list(reports))
	counts = Counter(item.business_id for item in items)
	linked = set(
		frappe.get_all(ATTACHMENT, filters={"source_doc_no": ["in", list(reports)]}, pluck="source_doc_no")
	)
	linked.update(
		k.removeprefix("gastos:")
		for k in frappe.get_all(
			"Overseas Cost Audit Log",
			filters={"field_name": ["in", ["gastos:" + n for n in reports]]},
			pluck="field_name",
		)
	)
	result = []
	for item in items:
		n = item.business_id
		if counts[n] != 1 or not re.fullmatch(r"\d{15,32}", n or "") or item.deleted_at:
			continue
		r = reports[n]
		if item.status == "RUNNING":
			group = "pending"
		elif not _approved(item):
			continue
		elif n in linked and not item.pooled:
			if not r.get("missing"):
				continue
			group = "proof"
		else:
			group = "review"
		lines = gastos._array(gastos._field(item.form, "填写主体，事项说明和金额", "name"))
		parts = []
		for line in lines:
			cells = line["rowValue"]
			entity = str(gastos._field(cells, "费用承担主体") or "").strip()
			company = COMPANIES.get(_company(entity))
			if not company and item.process_code == LEGACY and frappe.session.user == "Administrator":
				company = "DHL · MX"
			elif not company or not arrival._company_access(company):
				break
			parts.append(
				dict(
					company=company,
					note=str(gastos._field(cells, "事项说明") or ""),
					amount=str(gastos._field(cells, "金额") or ""),
				)
			)
		else:
			if parts:
				if item.pooled:
					# Suppress a stale per-guide split as soon as OA changes.
					item.guides = (
						r.get("guides", []) if r.get("stamp") == arrival.packing._digest(item) else []
					)
					if any(p["company"] and not arrival._company_access(p["company"]) for p in item.guides):
						continue
				result.append((item, group, parts, r.get("reason")))
	return url, run.creation, result


def _review_one(number, stamp):
	url, _synced, entries = _review_items(number)
	if not number or len(entries) != 1:
		raise frappe.PermissionError
	item, group, parts, _reason = entries[0]
	if stamp != arrival.packing._digest(item):
		frappe.throw(_("钉钉原单或附件已变化，请刷新后重新核对"))
	return url, item, group, parts


def _guide_reviews(items):
	"""Read the manual allocation on the current batch. It never creates a payable or a fee."""
	prefix = GUIDE_REVIEW
	keys = [prefix + item.business_id for item in items if item.pooled]
	plans = defaultdict(dict)
	if keys:
		for row in frappe.db.sql(
			"""
			SELECT a.field_name, a.batch, a.new_value, b.waybill_no, b.source_approval_no
			FROM `tabOverseas Cost Audit Log` a
			JOIN `tabOverseas Cost Batch` b ON b.name=a.batch AND b.current_version=a.version
			WHERE a.field_name IN %s AND a.action_type='EDIT' AND a.operator_name='Administrator'
			ORDER BY a.creation
			""",
			(keys,),
			as_dict=True,
		):
			plan = json.loads(row.new_value)
			number = row.field_name.removeprefix(prefix)
			if (
				plan["expense_approval"] == number
				and (plan["logistics_approval"] or "") == (row.source_approval_no or "")
				and plan["guide"] == row.waybill_no
				and arrival.costs.can_access(batch=row.batch)
			):
				plans[number][row.waybill_no] = plan
	return plans


def _reviewed_guides(item, parts, plans):
	# The original guide list is included in the stamp for viewing private documents.
	if not plans:
		return item.guides or []
	guides = [dict(g) for g in item.guides]
	totals = Counter()
	for line in parts:
		totals[line["company"]] += gastos._cents(line["amount"])
	proofs = {str(d["file_id"]): d["sha256"] for d in item.documents if _available(d)}
	attachments = {
		(note[:10], str(doc["fileId"]))
		for op, note in _comments(item)
		for doc in op.get("attachments") or []
		if doc.get("fileId")
	}
	for guide in guides:
		plan = plans.get(guide["guide"])
		if plan and plan.get("financial_action") == GUIDE_NEEDS_PROOF:
			# Project a decision made after the last daily run without altering the original OA report.
			if (
				guide.get("reason") == "check_breakdown"
				and guide["status"] == "review"
				and plan.get("source_company") == guide["company"]
				and plan.get("manifest_digest") == _manifest_digest(item)
				and plan.get("total_cents") == gastos._cents(guide["amount"])
				and len(plan.get("allocation", [])) == 1
			):
				share = plan["allocation"][0]
				if share["cents"] == plan["total_cents"] and arrival._company_access(share["company"]):
					guide.update(company=share["company"], reason="missing_guide_proof")
			continue
		if not plan or guide.get("reason") not in (
			None,
			"check_shipment",
			"company_mismatch",
			"amount_conflict",
			"check_existing",
		):
			continue
		if guide["status"] not in ("pending", "review"):
			continue
		proof = plan["receipt"]["evidence"]
		reviewed = bool(plan.get("manifest_digest"))
		if reviewed and plan["manifest_digest"] != _manifest_digest(item):
			continue
		if (
			(not reviewed and (guide["guide"], proof["file_id"]) not in attachments)
			or proofs.get(proof["file_id"]) != proof["sha256"]
			or plan["total_cents"] != gastos._cents(guide["amount"])
		):
			continue
		shares = {s["company"]: s["cents"] for s in plan["allocation"]}
		if (
			not shares
			or (not reviewed and not shares.keys() <= totals.keys())
			or sum(shares.values()) != plan["total_cents"]
		):
			continue
		if guide["company"]:
			if set(shares) != {guide["company"]}:
				continue
		else:
			remaining = totals.copy()
			for other in guides:
				if other is not guide:
					remaining[other["company"]] -= gastos._cents(other["amount"])
			if remaining != Counter(shares):
				continue
		guide["allocation_cents"] = shares
		if plan.get("financial_action") == GUIDE_ESTIMATE and guide["status"] == "pending":
			guide["linked_pending"] = True
			guide["mixed_cargo"] = bool(plan.get("mixed_cargo"))
	return guides


@frappe.whitelist(methods=["GET"])
def review_queue():
	from overseas_costing.utils.dingtalk import build_desktop_approval_url

	_url, synced, entries = _review_items()
	plans = _guide_reviews([item for item, *_ in entries if item.guides])
	rows = []
	for item, group, parts, reason in entries:
		raw = str(gastos._field(item.form, "币种", "name") or "").strip()
		rows.append(
			dict(
				number=item.business_id,
				stamp=arrival.packing._digest(item),
				status=group,
				reason=reason,
				parts=parts,
				pooled=bool(item.pooled),
				guides=_reviewed_guides(item, parts, plans.get(item.business_id)),
				currency=CURRENCIES.get(raw, raw.upper()),
				url=build_desktop_approval_url(item.process_instance_id),
				documents=[dict(name=d["file_name"], available=bool(_available(d))) for d in item.documents],
			)
		)
	return dict(synced=synced, rows=rows)


@frappe.whitelist(methods=["GET"])
def proof(number: str, stamp: str, index: int):
	url, item, _group, _parts = _review_one(number, stamp)
	if not 0 <= index < len(item.documents) or not _available(item.documents[index]):
		raise frappe.PermissionError
	try:
		raw, ext = _original(url, item.documents[index])
	except Review:
		frappe.throw(_("凭证内容已变化，请回到钉钉核对原件"))
	frappe.response.update(
		type="download",
		display_content_as="inline",
		filename=f"{number}-{index + 1}.{ext}",
		filecontent=raw,
	)


@frappe.whitelist(methods=["GET"])
def shipments(number: str, stamp: str, query: str):
	_url, item, group, parts = _review_one(number, stamp)
	if item.pooled or group != "review" or len(parts) != 1 or not query.strip():
		return []
	route = str(gastos._field(item.form, "物流", "name") or "")
	found = []
	for row in logistics_ledger.register(view="combined", query=query.strip())["rows"]:
		mode = str(row.get("mode") or "").split(" ")[0]
		if mode not in MODES or (route and not route.endswith(mode)) or row.get("split"):
			continue
		if row.get("company") and _company(row["company"]) != _company(parts[0]["company"]):
			continue
		if not arrival._can_upload(row, arrival._batch(row)):
			continue
		found.append(
			dict(
				key=row["key"],
				identity=arrival._identity(row),
				mode=row["mode"],
				guide=row.get("tracking") or row.get("bill") or row.get("name"),
				approval=row.get("approval_no"),
				company=row.get("company"),
				summary=row.get("summary"),
				date=row.get("date"),
			)
		)
		if len(found) == 30:
			break
	return found


def _sync_lock():
	return frappe.cache.lock("logistics-gastos:" + frappe.local.site, timeout=4800, blocking_timeout=1)


@frappe.whitelist(methods=["POST"])
def associate(number: str, stamp: str, key: str, identity: str, category: str = ""):
	with _sync_lock():
		url, item, group, parts = _review_one(number, stamp)
		if item.pooled or group != "review" or len(parts) != 1 or (category and category not in CHARGES):
			raise frappe.PermissionError
		row = arrival._visible(key)
		if identity != arrival._identity(row):
			frappe.throw(_("物流单已变化，请重新选择"))
		try:
			result = _process(item, {}, url, item.originator_user_id, False, selected=row, category=category)
		except Review as exc:
			frappe.db.rollback()
			return dict(status="review", reason=str(exc))
		# Release the shared scheduler lock only after the next reader can see the audit marker.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		return result


def daily(originator, dry_run=True):
	"""Run only from the active site CLI. Each approved source commits together with its audit marker."""
	frappe.only_for("System Manager")
	url, corps = operating_oa_http.configuration()
	if (
		len(corps) != 1
		or not originator
		or frappe.db.count("User", {"dingtalk_user_id": originator, "enabled": 1}) != 1
	):
		raise frappe.ValidationError("Check the Gastos organization and applicant")
	with _sync_lock():
		items = _read(corps[0], originator)
		extra = get_decrypted_password(*logistics_dhl._AUTH, fieldname=ADDITIONAL, raise_exception=False)
		if extra and extra != originator:
			if (
				frappe.db.count(
					"User", {"dingtalk_user_id": extra, "enabled": 1, "custom_dingtalk_identity_verified": 1}
				)
				== 1
			):
				items.extend(_read(corps[0], extra))
		rows = logistics_ledger.register(view="combined", inbox="all", export=1)["rows"]
		index, ledger = _index(rows), {r["key"]: r for r in rows}
		counts = Counter(item.business_id for item in items)
		pools, duplicates = {}, Counter()
		for item in items:
			if item.pooled and not item.deleted_at and (_approved(item) or item.status == "RUNNING"):
				duplicates.update(note[:10] for _, note in _comments(item))
				try:
					pools[item.business_id] = _statement(item)
				except (Review, frappe.ValidationError) as exc:
					pools[item.business_id] = str(exc) if isinstance(exc, Review) else "check_amount"
		details = []
		for item in items:
			try:
				if not re.fullmatch(r"\d{15,32}", item.business_id or "") or counts[item.business_id] != 1:
					raise Review("duplicate_approval")
				if item.pooled:
					parts = pools.get(item.business_id)
					if parts is None:
						result = dict(
							status="check_withdrawn"
							if frappe.db.exists(ATTACHMENT, {"source_doc_no": item.business_id})
							else "excluded"
						)
					elif isinstance(parts, str):
						result = dict(
							status="pending" if item.status == "RUNNING" else "review", reason=parts
						)
					else:
						result = _pool(item, parts, index, duplicates, url, dry_run)
					result["stamp"] = arrival.packing._digest(item)
				else:
					result = _process(item, index, url, item.originator_user_id, dry_run, ledger=ledger)
				if not dry_run and result.get("batch"):
					# Each successfully matched batch is a separate recovery boundary.
					frappe.db.commit()  # nosemgrep: frappe-manual-commit
			except Review as exc:
				result = dict(status="review", reason=str(exc))
			except Exception as exc:
				result = dict(status="failed", reason=type(exc).__name__)
			finally:
				frappe.db.rollback()
			details.append(dict(approval=item.business_id, **result))
		tally = Counter(r["status"] for r in details)
		try:
			from . import logistics_fee_links

			links = logistics_fee_links.refresh(rows, dry_run)
		except Exception as exc:
			frappe.db.rollback()
			links = dict(state="failed", reason=type(exc).__name__)
		report = dict(
			fee_links=links,
			state="failed" if tally["failed"] or links.get("state") == "failed" else "complete",
			total=len(items),
			counts=dict(tally),
			guides=dict(Counter(g["status"] for r in details for g in r.get("guides", []))),
			documents=sum(r.get("documents", 0) for r in details),
			missing=sum(r.get("missing", 0) for r in details),
		)
		if not dry_run:
			frappe.get_doc(
				doctype="Integration Request",
				integration_request_service=SERVICE,
				status="Failed" if tally["failed"] else "Completed",
				data=json.dumps(report),
				output=json.dumps(details, ensure_ascii=False, indent=2),
			).insert(ignore_permissions=True)
			# Save the completed run report before releasing the processing lock.
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
		else:
			report["details"] = details
		return report
