"""Receipt evidence for the visible register. Approval and stock documents stay independent."""

import base64
import json
import re
from collections import Counter
from datetime import date
from io import BytesIO

import frappe
import requests
from frappe.utils import getdate
from PIL import Image

from . import logistics_packing as packing

_MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
_DATE = re.compile(
	r"(?<!\d)(?:(20\d{2})[./-](\d{1,2})[./-](\d{1,2})|(\d{1,2})[/-](\d{1,2})[/-](20\d{2})"
	r"|(\d{1,2})\s*de\s*([a-z]+)\s+de\s+(20\d{2}))(?!\d)",
	re.I,
)
_GUIDE = re.compile(
	r"(?:DHL|FEDEX|货柜号|运单号|(?<!订)单号|c[oó]digo de rastreo)\s*(?:快递)?\s*(?:单号)?\s*[:：]?\s*"
	r"([a-z]{0,4}\d{6,15})(?!\d)",
	re.I,
)
_DELIVERY = re.compile(
	r"已(?:经)?(?:签收|送达|收货|到工厂|到厂|入库)|收货确认完毕|env[ií]o entregado|recibo de contenedor"
	r"|\b(?:mercanc[ií]a recibida|recibid[oa] el|(?:hemos recibido|se recibi[oó]) (?:el paquete|la mercanc[ií]a))\b",
	re.I,
)
_NEGATIVE = re.compile(
	r"未(?:收|到|签)|还没|没有(?:收|到|签)|尚未|拒收|[?？¿]|是否|请确认|预计|待签收|如果|未能|尚不|"
	r"单据|发票|文件已|资料已|货代已|转运仓|货代仓|签收单|已入库申请|已到厂复核|已送达服务点|"
	r"\b(?:no|sin recibir|pendiente|a[uú]n no|por confirmar|estimad[oa]|previst[oa]|eta)\b",
	re.I,
)
_SHORT = re.compile(
	r"少发|少收|收货差异|到货不符|缺(?:少|货)|短装|部分(?:签收|到货|收货)|"
	r"\b(?:faltando|faltantes?|incomplet[oa]s?|recepci[oó]n parcial|solo se recibe)\b",
	re.I,
)
_RETURN = re.compile(r"退回发件人|已退回|retornad[oa] al remitente|devuelto al remitente", re.I)
_IMAGE = re.compile(r"https://static\.dingtalk\.com/media/[\w.-]+\.(?:png|jpe?g|webp)", re.I)
_RECEIPT_FILE = re.compile(
	r"(?:签收|收货凭证|收货回单|comprobante de entrega|acuse de recibo|recepci[oó]n|proof of delivery|"
	r"\bPOD\b).*\.(?:png|jpe?g|webp)$",
	re.I,
)


def source(row, number):
	from .logistics_procurement import milestones

	operations = frappe.parse_json(row.operations or "[]")
	raw = dict(operationRecords=operations, tasks=frappe.parse_json(row.tasks or "[]"))
	nodes = milestones(dict(raw=raw, status=row.state))
	return dict(
		number=number,
		corp=row.corp,
		instance=row.instance,
		operations=operations,
		related=frappe.parse_json(row.related or "[]"),
		files=[
			m
			for m in frappe.parse_json(row.receipts or "[]")
			if m.get("corp_id") == row.corp
			and m.get("process_instance_id") == row.instance
			and m.get("archive_status") == "archived"
			and not m.get("retired_at")
			and 0 < (m.get("actual_size") or 0) <= 4_000_000
			and m.get("sha256")
			and _RECEIPT_FILE.search(m.get("file_name") or "")
		],
		nodes={k: nodes[k] for k in ("warehouse", "review") if nodes.get(k)},
	)


def _dates(text):
	for m in _DATE.finditer(text):
		try:
			if m[1]:
				yield date(int(m[1]), int(m[2]), int(m[3]))
			elif m[4]:
				yield date(int(m[6]), int(m[5]), int(m[4]))
			else:
				yield date(int(m[9]), _MONTHS.index(m[8].lower()) + 1, int(m[7]))
		except ValueError:
			continue


def _messages(ops):
	for op in ops:
		if op.get("type") == "ADD_REMARK" or (
			op.get("type") == "EXECUTE_TASK_NORMAL" and op.get("result") == "AGREE"
		):
			remark = re.sub(r"\[[^\]]+\]\([^)]+\)|https?://\S+", " ", op.get("remark") or "")
			yield op, remark.strip()


def _guides(src):
	return {
		number.upper()
		for _, text in _messages(src["operations"])
		for number in _GUIDE.findall(re.sub(r"(?<=\d) +(?=\d)", "", text))
	}


def _pictures(src):
	for m in src.get("files", []):
		key = packing._digest(src["corp"], src["instance"], m["file_id"], m["sha256"])
		yield key, m, str(m.get("comment_time") or m.get("archived_at") or getdate())[:10]
	for op, text in _messages(src["operations"]):
		if not re.search("入库|仓库验货|清关负责人|收货|签收", op.get("showName") or "") and not (
			_DELIVERY.search(text) or re.search("收货凭证|签收单|comprobante de entrega", text, re.I)
		):
			continue
		for url in op.get("images") or []:
			if isinstance(url, str) and _IMAGE.fullmatch(url):
				yield (
					packing._digest(src["corp"], src["instance"], op["date"], url),
					url,
					str(op["date"])[:10],
				)


def _within(day, row, observed, today):
	start = row.get("departed_on") or row.get("loaded_on") or row.get("handoff_on")
	return (not start or str(start)[:10] <= day) and day <= min(str(today), observed)


def _read(row, src, today):
	"""Only a stated delivery date or verified proof can supply the physical date."""
	info = dict(src["nodes"])
	guides, dates = _guides(src), set()
	seen = False
	for op, text in _messages(src["operations"]):
		if not text:
			continue
		stamp = str(op.get("date") or "")[:10]
		if _RETURN.search(text):
			info["problem"] = "return"
			continue
		if _SHORT.search(text) and not re.search(
			r"没有差异|无差异|sin faltantes|缺少(?:单号|文件|资料|凭证)", text, re.I
		):
			info["shortage"] = True
		if _NEGATIVE.search(text):
			if re.search(r"未签收|未收到|没[有]?收到|no (?:lo )?hemos recibido|no recibido", text, re.I):
				info["negative"] = stamp
			continue
		if not _DELIVERY.search(text):
			continue
		# A partial receipt never establishes that the whole delivery was signed for.
		if _SHORT.search(text):
			continue
		seen = True
		info["note"] = stamp
		# ETA is not a delivery timestamp. A second dated confirmation or proof can supply one.
		if re.search(r"签收|到厂|到工厂|收货|entregado|recibid[oa]", text, re.I):
			candidates = {str(d) for d in _dates(text)}
			if len(candidates) == 1:
				day = candidates.pop()
				if _within(day, row, stamp, today):
					dates.add(day)
				else:
					info["problem"] = "dates"
	guide = (row.get("tracking") or "").strip().upper()
	if len(guides) == 1:
		info["guide"] = next(iter(guides))
	if len(guides) > 1 or (guide and guides and guide not in guides):
		info["problem"] = "guide"
	proof = src.get("proof") or {}
	pictures = {key: when for key, _, when in _pictures(src)}
	if pictures:
		info["picture"] = True
	if guide and proof.get("guide") == guide and proof.get("key") in pictures:
		if _within(proof["date"], row, pictures[proof["key"]], today):
			dates.add(proof["date"])
			info["proof"] = proof["date"]
			seen = True
		else:
			info["problem"] = "dates"
	negative = info.pop("negative", "")
	if len(dates) > 1:
		info["problem"] = "dates"
	if negative and (seen or info.get("warehouse")) and negative >= max(dates or {info.get("note", "")}):
		info["problem"] = "conflict"
	if not seen and info.get("warehouse"):
		info.setdefault("problem", "warehouse")
	if info.get("shortage") and not seen and info.get("problem") in (None, "warehouse"):
		info["problem"] = "partial"
	if not seen and not info.get("problem") and (info.get("review") or info.get("picture")):
		info["problem"] = "unverified"
	if seen:
		info["received"] = True
		if len(dates) == 1:
			info["date"] = next(iter(dates))
	return info


def _purchase_issues(sources):
	"""A procurement can ship in several consignments. Bind only a named guide or a reviewed comment."""
	wanted = set()
	for src in sources.values():
		wanted.update(src["related"])
		if link := (src.get("proof") or {}).get("purchase"):
			wanted.add(link["instance"])
	if not wanted:
		return {}
	return {
		(r.corp, r.instance): [
			(str(op.get("date", "")), text)
			for op, text in _messages(frappe.parse_json(r.ops or "[]"))
			if _SHORT.search(text) and not re.search("无差异|没有差异|sin faltantes", text, re.I)
		]
		for r in frappe.db.sql(
			"""SELECT corp, instance, JSON_QUERY(data,'$.raw.operationRecords') AS ops
			   FROM oc_ls_source WHERE instance IN %(ids)s AND kind='expense'
			    AND JSON_VALUE(data,'$.status') IN ('RUNNING','COMPLETED')
			    AND JSON_VALUE(data,'$.invalid')='0' AND JSON_VALUE(data,'$.approval_result') != 'refuse'""",
			dict(ids=list(wanted)),
			as_dict=True,
		)
	}


def apply(rows, sources, today):
	from .logistics_merge import CLOSED, _node, _number

	numbers = Counter(_number(r.get("tracking")) for r in rows)
	active = {}
	for row in rows:
		name = row.get("batch") or row.get("oa_link") or row.get("cost_reference")
		src = sources.get(name)
		if not src or row.get("approval_no") != src["number"] or row.get("archive"):
			continue
		if _node(row) in CLOSED or row.get("stage") in CLOSED:
			continue
		active.setdefault(name, []).append(row)
	issues = _purchase_issues({name: sources[name] for name in active})
	for name, trips in active.items():
		src = sources[name]
		for row in trips:
			info = _read(row, src, today)
			if not (info.get("received") or info.get("problem")):
				continue
			guide = _number(row.get("tracking"))
			work = row.get("working") or {}
			if row.get("shared_approval") or len(trips) > 1:
				info["problem"] = "shared"
			elif (
				(guide and numbers[guide] > 1)
				or (not guide and numbers[info.get("guide")] > 0)
				or row.get("review")
				or row.get("split")
				or "tracking" in (row.get("differences") or {})
			):
				info["problem"] = "guide"
			elif (row.get("follow") and row.get("excel")) or (
				any(k in work for k in ("signed_on", "delivered_on"))
				or work.get("status") not in (None, "", "待确认")
			):
				info["problem"] = "manual"
			_check_purchase(src, guide, info, issues)
			row["oa_receipt"] = info
			if info.get("problem") or info.get("shortage"):
				row["review"] = True
			if info.get("problem"):
				continue
			# A number recovered from a remark must never change workbook matching or tracking API calls.
			if (
				not guide
				and info.get("guide")
				and info.get("warehouse")
				and not row.get("excel")
				and "tracking" not in work
			):
				row["tracking"] = info["guide"]
				row["oa_guide"] = True
			if row.get("placeholder") and not row.get("excel"):
				row["follow"] = False
			if info.get("date"):
				row["signed_on"] = info["date"]


def _check_purchase(src, guide, info, issues):
	if not guide:
		return
	link = (src.get("proof") or {}).get("purchase") if info.get("proof") else None
	for instance in set(src["related"]) | ({link["instance"]} if link else set()):
		for stamp, comment in issues.get((src["corp"], instance), []):
			if (
				link and instance == link["instance"] and packing._digest(stamp, comment) == link["event"]
			) or (re.search(rf"(?<![A-Z0-9]){re.escape(guide)}(?![A-Z0-9])", comment, re.I)):
				info.update(shortage=True, purchase_note=stamp[:10])
				if re.search("未登记|编码不存在|no tenemos registrado", comment, re.I):
					info["code_check"] = True
	if link and not info.get("purchase_note"):
		info["problem"] = "conflict"


def _proof_date(text, guide, has_warehouse):
	"""Require a complete waybill and one date on its line, with receipt context."""
	if _NEGATIVE.search(text) or _RETURN.search(text) or _SHORT.search(text):
		return
	if re.search(r"factura|invoice|cotizaci[oó]n|fecha de salida|报价|出货日期", text, re.I):
		return
	if not re.search(r"recepci[oó]n|fecha de llegada|entregado|签收|收货", text, re.I) and not (
		has_warehouse and re.search(r"\b(DHL|FedEx|UPS)\b", text, re.I)
	):
		return
	lines = [
		line
		for line in text.splitlines()
		if re.search(rf"(?<![A-Z0-9]){re.escape(guide)}(?![A-Z0-9])", line, re.I)
	]
	if len(lines) == 1:
		dates = list(_dates(lines[0]))
		if len(dates) == 1:
			return str(dates[0])


def _image_text(ref):
	# Only the scheduled CLI has access to the isolated OCR engine. No URLs or images in Desk responses.
	if isinstance(ref, dict):
		from overseas_costing.services.import_service import _get_minio_archive_client

		data, _ = _get_minio_archive_client().download(ref)
	else:
		with requests.get(ref, timeout=(4, 12), allow_redirects=False, stream=True) as response:
			if response.status_code != 200:
				return ""
			data = response.raw.read(4_000_001, decode_content=True)
			if len(data) > 4_000_000:
				return ""
	with Image.open(BytesIO(data)) as image:
		if image.width * image.height > 5_000_000:
			return ""
		factor = min(4, 2400 / max(image.size))
		png = BytesIO()
		image.convert("RGB").resize(tuple(max(1, round(n * factor)) for n in image.size)).save(
			png, format="PNG"
		)
	print("RECEIPT " + base64.b64encode(png.getvalue()).decode("ascii"), flush=True)
	text = json.loads(input())
	if text is None:
		raise ValueError("OCR unavailable")
	return text


def _candidates():
	from .logistics_ledger import register

	rows = register(view="combined", export=1)["rows"]
	return {
		r["batch"]: r
		for r in rows
		if r.get("batch")
		and r.get("tracking")
		and not r.get("shared_approval")
		and (info := r.get("oa_receipt"))
		and info.get("picture")
		and not info.get("proof")
		and info.get("problem") in (None, "unverified", "warehouse")
		and not info.get("date")
	}


def scan_receipts(*, read_image=_image_text, reviewed=None, dry_run=False):
	"""Internal, not whitelisted. Only a reviewed purchase comment can resolve an unlinked split order."""
	from .logistics_merge import BATCH_FIELDS, _approval_states, waybill_version

	frappe.only_for("System Manager")
	rows = _candidates()
	report = dict(state="complete", candidates=len(rows), saved=0, failed=0, pending=0)
	if not rows:
		return report
	batches = {
		r.name: r
		for r in frappe.get_all(
			packing.costs.BATCH,
			filters={"name": ["in", list(rows)]},
			fields=BATCH_FIELDS,
			limit=0,
		)
	}
	sources = _approval_states(batches, receipts=True) or {}
	sheets = {
		d.source_name: d
		for d in frappe.get_all(
			packing.DOCTYPE,
			filters={"source_type": packing.costs.BATCH, "source_name": ["in", list(rows)]},
			fields=["source_name", "source_row", "modified", "source_version", "sheet_data"],
			limit=0,
		)
		if not d.source_row
	}
	checks, changes = {}, []
	for name, src in sources.items():
		row, batch, sheet = rows[name], batches[name], sheets.get(name)
		version = waybill_version(batch)
		if not version or src["number"] != row["approval_no"] or (sheet and sheet.source_version != version):
			continue
		guide = row["tracking"].strip().upper()
		found = []
		for key, ref, when in _pictures(src):
			try:
				text = read_image(ref)
			except Exception:
				# Archive or OCR failure is local to one attachment. Do not log the URL or receipt contents.
				report["failed"] += 1
				continue
			day = _proof_date(text, guide, src["nodes"].get("warehouse"))
			if day and _within(day, row, when, getdate()):
				found.append(dict(key=key, date=day, guide=guide))
		if len({f["date"] for f in found}) != 1:
			report["pending"] += 1
			continue
		check = found[0]
		if approval := (reviewed or {}).get(src["number"]):
			if approval["guide"] != guide or approval["date"] != check["date"]:
				frappe.throw(packing.STALE)
			check["purchase"] = dict(instance=approval["instance"], event=approval["event"])
			src["proof"] = check
			check_info = dict(proof=check["date"])
			_check_purchase(src, guide, check_info, _purchase_issues({name: src}))
			if not check_info.get("shortage"):
				frappe.throw(packing.STALE)
		checks[name] = check
		changes.append(
			dict(ref=dict(batch=name, revision=packing._revision(version, sheet, batch)), fields={})
		)
	if dry_run:
		report["checks"] = checks
	elif changes:
		report["saved"] = packing._save(changes, receipt_checks=checks)
	if report["failed"]:
		report["state"] = "partial"
	return report
