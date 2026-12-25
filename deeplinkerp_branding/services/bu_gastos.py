"""Narrow, read-only projection of the Gastos form already available to ERP."""

import base64
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

import frappe

from .bu_directory import access
from .operations import COMPANIES, _allow, _check, _digest, _positive, _text

PROCESS = "PROC-B5DDA7C9-FE83-4806-824B-4D56F1480C3E"
ENTITIES = {n.upper(): c for c, n in COMPANIES.items()}
ENTITIES.update(
	{
		"YW MOLDES MX": "MX002",
		"UV IMPRESION MX": "MX004",
		"UV IMPRESIÓN MX": "MX004",
		"IMPRISHOW": "MX007",
		"东莞意印派": "CN006",
		"YW TECH_AI悦为智能": "CN005",
		"AMIGOMART MX": "MX006",
	}
)


def _cents(raw):
	try:
		value = Decimal(str(raw).replace(",", "")) * 100
		_check(value.is_finite() and 0 < value <= 99999999999 and value == value.to_integral_value())
		return _positive(int(value))
	except InvalidOperation:
		frappe.throw(_text("原单金额格式不符", "Importe de origen no válido"))


def _array(value):
	if not value:
		return []
	items = json.loads(value) if isinstance(value, str) else value
	_check(isinstance(items, list))
	return items


def _field(row, suffix, name="label"):
	hits = [v.get("value") for v in row if str(v.get(name, "")).strip().endswith(suffix)]
	_check(len(hits) <= 1)
	return hits[0] if hits else None


def project(record, scope):
	form = _array(record["form_component_values"])
	entries = _array(_field(form, "填写主体，事项说明和金额", "name"))
	_check(0 < len(entries) <= 150, "该原单没有可用的分摊明细", "Sin partidas de prorrateo válidas")
	rows = []
	for entry in entries:
		line = entry["rowValue"]
		name = str(_field(line, "费用承担主体") or "").strip()
		co = ENTITIES.get(name.upper())
		_allow(co in scope.companies or (not co and scope.admin))
		rows.append(
			dict(
				co=co,
				entity=name,
				note=str(_field(line, "事项说明") or "")[:500],
				amount=_cents(_field(line, "金额")),
			)
		)
	cur = str(_field(form, "币种", "name") or "")
	cur = {"Peso比索": "MXN", "人民币": "CNY", "美元": "USD"}.get(cur, cur.upper())
	_check(cur in ("MXN", "USD", "CNY"), "请核对原单币种", "Verifica la moneda de origen")
	declared = _field(form, "总金额", "name")
	total = sum(r["amount"] for r in rows)
	proofs = []
	for f in form:
		if str(f.get("name", "")).endswith(("分摊凭证", "关键凭证")):
			for a in _array(f.get("value")):
				if a.get("fileId") and a.get("fileName"):
					proofs.append(dict(name=a["fileName"], key=_digest(str(a["fileId"]))))
	approved = record["status"] == "COMPLETED" and str(record["result"]).lower() == "agree"
	return dict(
		rows=rows,
		cur=cur,
		total=total,
		declared=_cents(declared) if declared else None,
		proofs=proofs,
		approved=approved,
		stamp=str(record["updated_at"]),
	)


def _record(number, scope):
	from .operating_expenses import _oa_connection

	_allow(scope.finance)
	_check(bool(re.fullmatch(r"[0-9]{15,32}", number)), "请填完整审批号", "Folio incompleto")
	try:
		with _oa_connection()._connection() as db, db.cursor() as cursor:
			cursor.execute(
				"""
				SELECT corp_id, process_instance_id, process_code, deleted_at, status, result, updated_at, form_component_values
				FROM costing_read.approval_instances_v2 WHERE business_id = %s LIMIT 2
			""",
				(number,),
			)
			hits = cursor.fetchall()
	except Exception:
		frappe.throw(_text("暂时无法读取审批，请稍后再试", "Origen no disponible. Inténtalo más tarde."))
	_check(
		len(hits) == 1 and hits[0]["process_code"] == PROCESS and not hits[0]["deleted_at"],
		"未找到唯一有效的 Gastos 原单",
		"No hay un folio único y vigente de Gastos",
	)
	return hits[0]


def source(number, scope):
	return project(_record(number, scope), scope)


def _linked(doc, scope):
	from .operating_oa_http import configuration

	_allow(doc.get("oa") and doc["type"] == "allocation")
	row = _record(doc["ref"], scope)
	url, corps = configuration()
	_allow(row["corp_id"] in corps)
	current = project(row, scope)
	saved = doc["oa"]
	_check(
		current["approved"] and all(current[k] == saved[k] for k in ("rows", "cur", "total", "declared")),
		"原单已变更或撤销，请核对入账记录",
		"El origen cambió o fue revocado. Revisa el registro.",
	)
	return row, url, current


def links(doc, scope):
	row, _, _ = _linked(doc, scope)
	from overseas_costing.utils.dingtalk import build_desktop_approval_url, build_mobile_approval_url

	instance = row["process_instance_id"]
	_check(bool(re.fullmatch(r"[A-Za-z0-9_-]{1,200}", instance)))
	return dict(desktop=build_desktop_approval_url(instance), mobile=build_mobile_approval_url(instance))


def voucher(doc, scope, index):
	from . import operating_oa_http as api
	from .operating_oa_source import archive_integrity

	_allow(doc.get("oa") and any(index in r.get("proofs", []) for r in doc["rows"]))
	proof = doc["oa"]["proofs"][index]
	row, url, current = _linked(doc, scope)
	_allow(proof in current["proofs"])
	error = _text(
		"凭证暂不可用，请在钉钉原单核对", "Comprobante no disponible. Consulta el original en DingTalk."
	)
	try:
		files = api.attachment_manifests(url, [row], exact=True)
		matches = [
			f
			for f in files
			if f["corp_id"] == row["corp_id"]
			and f["process_instance_id"] == row["process_instance_id"]
			and _digest(str(f["file_id"])) == proof["key"]
			and f["file_name"] == proof["name"]
		]
		if len(matches) != 1:
			raise ValueError
		manifest = matches[0]
		checksum, size = archive_integrity(manifest)
		if not 0 < size <= api.MAX_DOWNLOAD_BYTES:
			raise ValueError
		content = api.download_attachment(url, manifest, size)
		if len(content) != size or hashlib.sha256(content).hexdigest() != checksum:
			raise ValueError
	except (ValueError, frappe.ValidationError):
		frappe.throw(error)
	return dict(name=proof["name"], content=base64.b64encode(content).decode("ascii"))


@frappe.whitelist(methods=["POST"])
def lookup(number: str):
	return source(number.strip(), access())
