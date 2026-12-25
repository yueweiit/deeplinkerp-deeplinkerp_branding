"""Contract declaration belongs to the request. Stamped evidence belongs to the signing order."""

import json
from decimal import Decimal
from urllib.parse import quote

import frappe
from frappe.utils import today

from . import procurement_group_routes as routes
from . import procurement_sourcing_record as rec
from .operations import UNITS, _allow, _check
from .procurement_settlement import CONTRACT, PO, enabled, enrolled, expect, record, store
from .purchase_payment_service import _quiet_link_errors
from .purchase_repost_boundary import procurement_entry

OA = "OA Purchase Request"
MQ = "DLP Maquila Request"
DEMAND = "Demand"
MISSING = ("待补盖章合同", "Falta el contrato sellado")
CHOICE = ("请明确选择是否有合同。", "Indica si hay contrato.")


def origin(doc):
	if doc.source_type == "OA":
		return OA, doc.source_name
	return DEMAND, doc.group_request or doc.name


def source(po):
	if po.get("custom_oa_purchase_expense"):
		return OA, po.custom_oa_purchase_expense
	link = frappe.db.get_value(rec.ORDER_LINK, {"purchase_order": po.name}, "parent")
	if link:
		return origin(frappe.get_doc(rec.REQUEST, link))
	sub = frappe.db.get_value(MQ, {"purchase_order": po.name}, "name")
	return (MQ, sub) if sub else (PO, po.name)


def _proof(item):
	return json.loads(item.proof or "{}")


def _evidence(file, parent, name):
	_check(
		file.is_private
		and not file.is_folder
		and file.content_hash
		and file.file_url.startswith("/private/files/")
		and file.attached_to_doctype == parent
		and file.attached_to_name == name
		and file.exists_on_disk(),
		"合同附件无效，请重新上传私密文件。",
		"Adjunta un archivo privado válido.",
	)
	return dict(file=file.name, digest=file.content_hash, parent=parent, ref=name, filename=file.file_name)


def _file(url, item):
	from .purchase_payment_attachments import _temporary

	_allow(isinstance(url, str) and url.startswith("/private/files/"))
	ids = frappe.get_all(
		"File",
		{
			"file_url": url,
			"owner": frappe.session.user,
			"is_private": 1,
			"attached_to_doctype": ["is", "not set"],
		},
		pluck="name",
	)
	_allow(len(ids) == 1)
	file = _temporary(ids[0])
	file.attached_to_doctype, file.attached_to_name = CONTRACT, item.record_key
	file.save(ignore_permissions=True)
	return _evidence(file, CONTRACT, item.record_key)


def _verified(saved):
	_check(saved and frappe.db.exists("File", saved["file"]), *MISSING)
	doc = frappe.get_doc("File", saved["file"])
	_check(saved == _evidence(doc, saved["parent"], saved["ref"]), *MISSING)
	return doc


def _signed(name, po=None, *, permission=False):
	from .procurement_service_contracts import _signed as verify

	contract = frappe.get_doc("Contract", name, for_update=True)
	_check(
		contract.document_type in (PO, "Purchase Invoice") and contract.document_name,
		"框架合同须先关联同一签约公司和币种的采购订单或应付。",
		"Vincula una orden o factura del mismo contrato.",
	)
	if po is None:
		po = frappe.get_doc(contract.document_type, contract.document_name)
		po.check_permission("read")
	result = verify(name, po.supplier, po.company, po.currency, check_permission=permission)
	return dict(**result, supplier=po.supplier, company=po.company, currency=po.currency)


def _framework_proof(name, file_id=None):
	files = frappe.get_all(
		"File",
		filters={
			"attached_to_doctype": "Contract",
			"attached_to_name": name,
			"is_private": 1,
			"is_folder": 0,
		},
		pluck="name",
	)
	if not file_id and len(files) == 1:
		file_id = files[0]
	_check(file_id in files, "请选择框架合同的盖章附件。", "Selecciona el archivo sellado del contrato.")
	file = frappe.get_doc("File", file_id)
	file.check_permission("read")
	return _evidence(file, "Contract", name)


def declare(kind, name, values, unit="", revision=0):
	if not enabled():
		return
	data = frappe.parse_json(values) or {}
	_check(isinstance(data, dict) and data.get("choice") in ("Yes", "No"), *CHOICE)
	item = record(CONTRACT, kind, name, lock=True)
	expect(item, revision)
	choice = data["choice"]
	_check(
		item.choice != "Yes" or choice == "Yes",
		"已有合同不可改为无合同。",
		"No se puede quitar el contrato declarado.",
	)
	proof = _proof(item)
	if choice == "Yes":
		if data.get("framework"):
			signed = _signed(data["framework"], permission=True)
			proof = dict(candidate=signed, original=_framework_proof(data["framework"], data.get("file_id")))
		elif data.get("original"):
			proof = dict(original=_file(data["original"], item))
		_check(
			proof.get("original"),
			"请上传合同原件或关联有效盖章合同。",
			"Adjunta el contrato o selecciona uno firmado.",
		)
		_verified(proof["original"])
	else:
		_check(not (data.get("framework") or data.get("original")))
	item.update(
		dict(source_kind=kind, source_name=name, choice=choice, unit=unit or "", proof=rec.encode(proof))
	)
	return store(item, "declare", choice=choice, proof=proof, unit=item.unit)


def _oa(name, *, lock=False):
	from . import procurement_sourcing_queue as queue
	from . import purchase_source_service as service

	if name.startswith((queue.LIVE_PREFIX, queue.HISTORY_PREFIX)):
		source_id = queue.mirror_identity(name)
		name = frappe.db.get_value(OA, {service.SOURCE_ID_FIELD: source_id}, "name")
	elif name.startswith("DLP-SR-"):
		name = frappe.db.get_value(rec.REQUEST, {"name": name, "source_type": "OA"}, "source_name")
	_allow(name)
	original = frappe.get_doc(OA, name, for_update=lock)
	raw = service._json(original.get(service.SOURCE_FIELD))
	identity, issue = routes._binding_status(frappe.session.user)
	owner = not issue and identity and identity == raw.get("originator_user_id")
	_allow(
		owner
		or frappe.session.user == "Administrator"
		or (
			routes.buyer()
			and rec.can_write()
			and rec.visible(
				frappe._dict(
					company=service._confirmed_company(original) or original.get("target_company"),
					source_type="OA",
					source_name=name,
				)
			)
		)
	)
	return original.name


def _read_declaration(doc, state):
	if doc.source_type != "Manual":
		return False
	if doc.owner == frappe.session.user or (routes.buyer() and rec.visible(doc)):
		return True
	from . import procurement_demand_approval as demand
	from .procurement_group import can_view_award
	from .procurement_ledger import _signed_steps
	from .procurement_sourcing_queue import excluded_native

	if can_view_award(doc, state) or (
		demand._reviewer_allowed(doc, state) and doc.name not in excluded_native()
	):
		return True
	# The same signed demand and current role/scope as "My approvals".
	subject = demand.subject(doc)
	return bool(
		(not subject or demand.in_scope(subject))
		and demand.group_reviewer()
		and any(event["mode"] == "demand-review" for event in _signed_steps(state["audit"]))
	)


def demand_contract(doc, state):
	if (
		not enabled()
		or not doc.get("name")
		or doc.get("source_type") != "Manual"
		or not _read_declaration(doc, state)
	):
		return None
	item = record(CONTRACT, *origin(doc))
	if item.choice:
		return dict(choice=item.choice, filename=(_proof(item).get("original") or {}).get("filename"))


def _scope(kind, name, *, write=False):
	if kind == OA:
		key = _oa(name, lock=write)
		return record(CONTRACT, OA, key, lock=write), None
	if kind == DEMAND:
		doc = rec.request_doc(name, lock=write)
		if write:
			_allow(
				doc.source_type == "Manual"
				and (doc.owner == frappe.session.user or (rec.visible(doc) and routes.buyer()))
			)
		else:
			_allow(_read_declaration(doc, json.loads(doc.payload)))
		return record(CONTRACT, *origin(doc), lock=write), None
	_allow(kind == PO)
	po = frappe.get_doc(PO, name, for_update=write)
	po.check_permission("read")
	_allow(
		po.docstatus != 2
		and (frappe.session.user == "Administrator" or (routes.buyer() and po.has_permission("write")))
	)
	return record(CONTRACT, *source(po), lock=write), po


def _order_value(po):
	return Decimal(str((not po.disable_rounded_total and po.rounded_total) or po.grand_total))


def _usage(name, exclude):
	# Serialize reservations on the signed contract; count each live order once.
	total, limits = Decimal(0), set()
	table = frappe.qb.DocType(CONTRACT)
	for row in (
		frappe.qb.from_(table)
		.select(table.source_name, table.proof)
		.where((table.source_kind == PO) & (table.framework == name))
		.for_update()
	).run(as_dict=True):
		if row.source_name == exclude:
			continue
		order = frappe.db.get_value(
			PO,
			row.source_name,
			["docstatus", "grand_total", "rounded_total", "disable_rounded_total"],
			as_dict=True,
		)
		if order and order.docstatus != 2:
			total += _order_value(order)
			limits.add(Decimal(json.loads(row.proof)["cap"]))
	return total, limits


def _capacity(po, signed, cap):
	total, limits = _usage(signed["contract"], po.name)
	_check(
		cap.is_finite() and cap > 0 and not limits.difference({cap}) and total + _order_value(po) <= cap,
		"框架合同额度不符或余额不足。",
		"Revisa el límite y el saldo disponible del contrato.",
	)


def _options(po):
	if not frappe.has_permission("Contract", "read"):
		return []
	results = []
	for name in frappe.get_list(
		"Contract",
		filters={
			"party_type": "Supplier",
			"party_name": po.supplier,
			"docstatus": 1,
			"is_signed": 1,
			"start_date": ["<=", today()],
			"end_date": [">=", today()],
		},
		pluck="name",
		limit=0,
	):
		contract = frappe.get_doc("Contract", name)
		if contract.document_type not in (PO, "Purchase Invoice") or not contract.document_name:
			continue
		ref = frappe.db.get_value(
			contract.document_type,
			contract.document_name,
			["company", "supplier", "currency", "docstatus"],
			as_dict=True,
		)
		if (
			not ref
			or ref.docstatus == 2
			or (ref.company, ref.supplier, ref.currency) != (po.company, po.supplier, po.currency)
		):
			continue
		files = frappe.get_list(
			"File",
			filters={
				"attached_to_doctype": "Contract",
				"attached_to_name": name,
				"is_private": 1,
				"is_folder": 0,
			},
			fields=["name", "file_name"],
			limit=0,
		)
		if files:
			used, caps = _usage(name, po.name)
			results.append(
				dict(
					name=name,
					files=files,
					used=str(used),
					cap=str(next(iter(caps), "")),
					end=str(contract.end_date),
				)
			)
	return results


def basis(po):
	return [po.company, po.supplier, po.currency, str(_order_value(po).normalize())]


def _current(po, *, lock=False):
	key = source(po)
	decl = record(CONTRACT, *key, lock=lock)
	link = decl if key[0] == PO else record(CONTRACT, PO, po.name, lock=lock)
	return decl, link


def _ready(po, decl, link):
	if decl.is_new() and link.is_new() and not enrolled(po):
		return
	_check(decl.choice in ("Yes", "No"), *CHOICE)
	if decl.choice == "No":
		_check(link.choice != "Yes", *MISSING)
		return
	files = _proof(link)
	_check(
		files.get("basis") == basis(po) and files.get("source") == [decl.record_key, decl.revision], *MISSING
	)
	_verified(_proof(decl).get("original"))
	_verified(files.get("stamp"))
	if link.framework:
		signed = _signed(link.framework, po)
		_check(signed == files["signed"], *MISSING)
		_capacity(po, signed, Decimal(files["cap"]))


def missing(orders, *, enforce=False):
	if not enabled():
		return []
	problems = []
	for name in sorted(set(orders)):
		po = frappe.get_doc(PO, name, for_update=enforce)
		decl, link = _current(po, lock=enforce)
		if enforce:
			_ready(po, decl, link)
		else:
			with _quiet_link_errors():
				try:
					_ready(po, decl, link)
				except (frappe.ValidationError, frappe.DoesNotExistError):
					problems.append(name)
	return problems


@frappe.whitelist(methods=["GET"])
def settings():
	return {"active": enabled()}


@frappe.whitelist(methods=["GET"])
def details(kind: str, name: str):
	_allow(enabled())
	decl, po = _scope(kind, name)
	link = record(CONTRACT, PO, name) if po else decl
	proof, signed = _proof(decl), _proof(link)
	result = dict(
		choice=decl.choice,
		revision=decl.revision or 0,
		version=link.revision or 0,
		original=(proof.get("original") or {}).get("filename"),
		stamp=(signed.get("stamp") or {}).get("filename"),
		framework=link.framework or (proof.get("candidate") or {}).get("contract"),
		unit=link.unit or decl.unit,
	)
	if po:
		from .bu_directory import _registry, unit_labels
		from .procurement_acceptance import _origin

		result.update(
			basis=basis(po),
			options=_options(po),
			blocked=bool(missing([po.name])),
			cap=signed.get("cap"),
			unit=_origin(name)[0] or result["unit"],
			units=sorted(UNITS),
			unit_labels=unit_labels(_registry(), UNITS),
		)
	return result


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def save(kind: str, name: str, revision: int, version: int, values: dict | str):
	_allow(enabled())
	data = frappe.parse_json(values)
	_check(isinstance(data, dict))
	decl, po = _scope(kind, name, write=True)
	expect(decl, revision)
	if not po:
		_check(kind == OA or not decl.choice)
		_check(
			not frappe.db.exists(
				CONTRACT, {"source_kind": PO, "proof": ["like", "%" + decl.record_key + "%"]}
			),
			"订单已核对合同，请在订单上补充盖章件。",
			"Confirma los documentos en la orden.",
		)
		declare(
			OA if kind == OA else DEMAND,
			_oa(name) if kind == OA else origin(rec.request_doc(name))[1],
			data,
			revision=revision,
		)
		return {"ok": True}
	_check(data.get("basis") == basis(po), "订单已变化，请重新核对。", "Cambió la orden.")
	key = source(po)
	link = decl if key[0] == PO else record(CONTRACT, PO, name, lock=True)
	expect(link, version)
	from .procurement_acceptance import _origin

	unit = _origin(name)[0] or data.get("unit") or link.unit
	_check(not unit or unit in UNITS)
	# A carry-over can already have a beneficiary and cashier evidence before contract review.
	if decl.is_new() or (key[0] == PO and not decl.choice):
		decl = declare(*key, data, unit=unit if key[0] == PO else "", revision=revision)
		if key[0] == PO:
			link = decl
	_check(decl.choice == data.get("choice"), *CHOICE)
	evidence = _proof(link) if key[0] == PO else {}
	if decl.choice == "Yes":
		_check(
			data.get("confirmed"),
			"请确认合同适用于本订单。",
			"Confirma que el contrato corresponde a la orden.",
		)
		framework = data.get("framework")
		if framework:
			doc = _signed(framework, po, permission=True)
			try:
				cap = Decimal(str(data.get("cap")))
			except ArithmeticError:
				_check(False, "请核对框架合同额度。", "Verifica el importe del contrato.")
			_capacity(po, doc, cap)
			evidence.update(stamp=_framework_proof(framework, data.get("file_id")), cap=str(cap), signed=doc)
		else:
			_check(data.get("stamp"), *MISSING)
			evidence.pop("signed", None)
			evidence.pop("cap", None)
			evidence.update(stamp=_file(data["stamp"], link))
		evidence.update(basis=basis(po), source=[decl.record_key, decl.revision + int(key[0] == PO)])
		link.framework = framework or None
	link.update(
		dict(
			source_kind=PO, source_name=name, choice=decl.choice, proof=rec.encode(evidence), unit=unit or ""
		)
	)
	store(link, "confirm", choice=link.choice, unit=link.unit, framework=link.framework, proof=evidence)
	_ready(po, decl, link)
	return {"ok": True}


@frappe.whitelist(methods=["GET"])
def download(kind: str, name: str, part: str, preview: int = 0):
	_allow(enabled() and part in ("original", "stamp"))
	decl, po = _scope(kind, name)
	item = record(CONTRACT, PO, po.name) if po and part == "stamp" else decl
	file = _verified(_proof(item).get(part))
	content = file.get_content(encodings=())
	inline = preview and file.file_name.lower().endswith(".pdf") and content.startswith(b"%PDF-")
	disposition = "inline" if inline else "attachment"
	frappe.local.response.update(
		type="download", filename=file.file_name, filecontent=content, display_content_as=disposition
	)
	# Frappe's legacy download header mangles non-ASCII names in the PDF viewer.
	if not file.file_name.isascii():
		frappe.local.response_headers["Content-Disposition"] = (
			f"{disposition}; filename*=UTF-8''{quote(file.file_name, safe='')}"
		)


def protect_file(file):
	# Guard both the bound scan and aliases pointing at the same private file.
	old = frappe.db.get_value(
		"File", file.name, ["file_url", "attached_to_doctype"], as_dict=True, for_update=True
	)
	if not old or not old.file_url:
		return
	refs = frappe.get_all(
		"File",
		filters={"file_url": old.file_url, "attached_to_doctype": ["in", [CONTRACT, "Contract"]]},
		fields=["name", "attached_to_doctype"],
	)
	for ref in refs:
		if ref.attached_to_doctype == CONTRACT or frappe.db.exists(
			CONTRACT, {"history": ["like", '%"file":' + json.dumps(ref.name) + "%"]}
		):
			_check(
				False,
				"已关联的采购合同须保留原件，请在订单上更新。",
				"Conserva el contrato original. Actualiza la orden.",
			)
