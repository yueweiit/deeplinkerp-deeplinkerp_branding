"""Per-row working sheets, authorized through the original file, shipment or approval batch."""

import hashlib
import json
import re
from decimal import Decimal
from io import BytesIO

import frappe
from frappe import _
from frappe.utils import today
from frappe.utils.file_manager import get_content_hash
from frappe.utils.image import optimize_image
from PIL import Image

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load

from . import procurement_service_costs as costs
from .logistics_history import GOODS_FIELDS, TEMPLATE_DATES, clean, parse_date

DOCTYPE = "DLP Packing Sheet"
SHIPMENT = "DLP Shipment"
STATES = (
	"待确认",
	"待发货",
	"已交货代",
	"已装柜",
	"运输中",
	"已到港",
	"清关中",
	"已放行",
	"派送中",
	"已提货",
	"已到厂",
	"已签收",
	"异常",
	"已退回",
)
# Only the working ledger is editable. Original spreadsheet cells and official stages are immutable here.
HEADERS = (
	"status",
	"depart_on",
	"departed_on",
	"eta_port",
	"eta",
	"delivered_on",
	"memo",
	"forwarder",
	"carrier",
	"project",
	"invoice",
	"bill",
	"total",
	"currency",
	"order_ref",
	"destination",
)
# Working columns may evolve independently of the published workbook template.
EXTRA_DATES = {"arrived_on", "picked_on", "signed_on"}
WORK_DATES = set(TEMPLATE_DATES) | EXTRA_DATES
ACTUAL_DATES = {"departed_on", "delivered_on", "handoff_on", "loaded_on", *EXTRA_DATES}
EXTRA_FIELDS = {
	"handoff_on",
	"origin",
	"loaded_on",
	"port_from",
	"port_to",
	"vessel",
	"container_type",
	"customs_agent",
	"seal",
	"free_days",
	"flight",
	"air_bill",
	"airport_from",
	"airport_to",
	"chargeable_kg",
	"net_kg",
	"volume",
	"ddp_terms",
	"ddp_fee",
	"ddp_extra",
	"tax",
	"receiver",
	"supplier",
	"company_hint",
	"customs",
	"customs_currency",
	"tax_currency",
	"ddp_fee_currency",
	"ddp_extra_currency",
	"misc_fee",
	"insurance",
	"pickup_fee",
	"unit_price",
	*EXTRA_DATES,
}
ITEM_KEYS = (set(GOODS_FIELDS) - {"number"}) | {"box", "box_kg"}
STALE = "台账或原单已更新，请刷新后再编辑"


def available():
	return bool(frappe.db.exists("DocType", DOCTYPE))


def _require_storage():
	if not available():
		frappe.throw(_("临时编辑仅支持复制到 Excel，关闭后不保留"))


def _digest(*parts):
	return hashlib.sha256(json.dumps(parts, default=str, sort_keys=True).encode()).hexdigest()


def _revision(original, sheet, batch=None):
	if batch:
		original = _digest(
			original, batch.current_version, batch.waybill_no, batch.sea_bill_no, batch.container_no
		)
	return _digest(original, str(sheet.modified) if sheet else "")


def _stored(kind, name):
	return {
		r.source_row or "": r
		for r in frappe.get_all(
			DOCTYPE,
			filters={"source_type": kind, "source_name": name},
			fields=["source_row", "source_version", "sheet_data", "modified", "modified_by"],
			limit=0,
		)
	}


def working_rows(file, original):
	"""Caller has already checked the workbook's read permission. Never change cached source rows."""
	installed = available()
	editable = file.has_permission("write") and frappe.has_permission(SHIPMENT, "write", throw=False)
	saved = _stored("File", file.name) if installed else {}
	for raw in original:
		label = f"{raw['sheet']} · {raw['row']}"
		sheet = saved.get(label)
		stale = bool(sheet and sheet.source_version != raw["review"])
		data = json.loads(sheet.sheet_data) if sheet and not stale else {}
		fields = {**raw["fields"], **data.get("fields", {})}
		if "goods" in data:
			fields.update(data["summary"])
		yield {
			**raw,
			"label": label,
			"fields": fields,
			"working": data.get("fields", {}),
			"goods": data.get("goods", raw["goods"]),
			"images": data.get("images", []),
			"decision": data.get("decision", {}),
			"issues": [*raw["issues"], _("原表已变化，装箱待核对")] if stale else raw["issues"],
			"sheet_ref": {"file": file.name, "label": label, "revision": _revision(raw["review"], sheet)}
			if editable and not stale
			else None,
			"edited": str(sheet.modified) if sheet else "",
			"editor": sheet.modified_by if sheet else "",
		}


def _quantity(value, *, zero=False):
	if not re.fullmatch(r"\d{1,12}(?:[.,]\d{1,6})?", value):
		frappe.throw(_("请填写有效数字，最多六位小数"))
	number = Decimal(value.replace(",", "."))
	if not zero and not number:
		frappe.throw(_("数量和重量应大于零"))
	return format(number, "f")


def _text(value):
	if not isinstance(value, (str, int, float)) or isinstance(value, bool) or len(str(value)) > 32000:
		frappe.throw(_("单元格内容无效或过长"))
	return clean(value)


def tracking_date(value):
	day = parse_date(value)
	if not day:
		frappe.throw(_("请使用年-月-日格式"))
	return day


def _tracking(original, previous, changes, *, approval_no=""):
	if not isinstance(changes, dict) or changes.keys() - set(HEADERS) - EXTRA_FIELDS - {"tracking"}:
		frappe.throw(_("只能更新跟进字段"))
	fields = previous.copy()
	for key, raw in changes.items():
		if key == "tracking" and not isinstance(raw, str):
			frappe.throw(_("单元格内容无效或过长"))
		value = _text(raw)
		if key == "tracking":
			if value and (
				value == approval_no
				or len(value) > 140
				or not value.isprintable()
				or not re.search(r"[A-Za-z0-9]", value)
			):
				frappe.throw(_("请填写有效的运单号或柜号，不能使用钉钉审批号"))
		if value and key == "status" and value not in STATES:
			frappe.throw(_("物流状态无效"))
		if value and key in WORK_DATES:
			value = tracking_date(value)
			if key in ACTUAL_DATES and value > today():
				frappe.throw(_("实际日期不能晚于今天"))
		if (
			key
			in {
				"total",
				"net_kg",
				"volume",
				"chargeable_kg",
				"ddp_fee",
				"ddp_extra",
				"tax",
				"customs",
				"misc_fee",
				"insurance",
				"pickup_fee",
				"unit_price",
			}
			and value
		):
			value = _quantity(value, zero=True)
		if (key == "currency" or key.endswith("_currency")) and value:
			value = value.upper()
			if not re.fullmatch(r"[A-Z]{3}", value):
				frappe.throw(_("请填写三位币种代码"))
		fields[key] = value
	all_fields = {**original, **fields}
	if (
		all_fields.get("departed_on")
		and all_fields.get("delivered_on")
		and all_fields["departed_on"] > all_fields["delivered_on"]
	):
		frappe.throw(_("请核对实际运输日期的先后顺序"))
	return fields


def _pack(rows, original, native):
	if not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
		frappe.throw(_("请保留 1 至 2000 行货物"))
	goods, weights = [], {}
	unpacked = 0
	for i, line in enumerate(rows, 1):
		if not isinstance(line, dict) or (line.keys() - {"images"}) - (
			{"box", "box_kg", "line"} if native else ITEM_KEYS
		):
			frappe.throw(_("货物明细字段无效"))
		item = {
			key: _text(value)
			for key, value in line.items()
			if key != "images" and value is not None and value != ""
		}
		if "images" in line:
			item["images"] = line["images"]
		if not native:
			if not any(item.get(k) for k in ("name", "spanish", "code")):
				frappe.throw(_("第 {0} 行缺物料编码或名称").format(i))
			for k in ("qty", "weight"):
				if item.get(k):
					item[k] = _quantity(item[k])
			if not item.get("qty") or not item.get("unit"):
				item["review"] = True
		box = item.get("box")
		kg = item.get("box_kg")
		if box:
			if len(box) > 64:
				frappe.throw(_("箱号不能超过64个字符"))
			weights.setdefault(box, "")
		else:
			unpacked += 1
		if kg:
			if not box:
				frappe.throw(_("第 {0} 行有毛重但没有箱号").format(i))
			value = _quantity(kg)
			if weights[box] and Decimal(value) != Decimal(weights[box]):
				frappe.throw(_("同一箱只能有一个毛重，请核对第 {0} 行").format(i))
			weights[box] = value
		goods.append(item)
	if native and sorted(row.get("line", "") for row in goods) != sorted(row["line"] for row in original):
		frappe.throw(_("请在原物流单上核对货物行"))
	for item in goods:
		if item.get("box"):
			if not weights[item["box"]]:
				frappe.throw(_("请填写每个箱子的毛重"))
			item["box_kg"] = weights[item["box"]]
	# Keep the original shipment totals while only part of it is assigned.
	summary = (
		{}
		if unpacked
		else {
			"boxes": str(len(weights)),
			"gross_kg": format(sum(Decimal(value) for value in weights.values()), "f"),
		}
	)
	return goods, summary


def manifest(boxes, cargo, *, complete=False):
	"""A box owns its gross mass. A PO line can contribute quantities to many boxes."""
	if not isinstance(boxes, list) or len(boxes) > 2000:
		frappe.throw(_("装箱单格式无效"))
	remaining = [Decimal(str(row.qty)) for row in cargo]
	masses = [Decimal(0) for _ in cargo]
	unknown, seen, rows, result = set(), set(), [], []
	for group in boxes:
		label = _text(group.get("box", ""))
		if not label or label.casefold() in seen or not group.get("items"):
			frappe.throw(_("请使用唯一的箱号，每箱至少装一项货物"))
		seen.add(label.casefold())
		gross = Decimal(_quantity(str(group.get("box_kg", ""))))
		unassigned = gross
		lines, used, pending = [], set(), []
		for part in group["items"]:
			idx = part.get("index")
			if type(idx) is not int or idx in used or not 0 <= idx < len(cargo):
				frappe.throw(_("请在原物流单上核对货物行"))
			used.add(idx)
			qty = Decimal(_quantity(str(part.get("qty", ""))))
			remaining[idx] -= qty
			if remaining[idx] < 0:
				frappe.throw(_("第 {0} 行装箱数量超过本票数量").format(idx + 1))
			line = dict(index=idx, qty=float(qty))
			if part.get("kg") not in (None, ""):
				mass = Decimal(_quantity(str(part["kg"])))
				masses[idx] += mass
				unassigned -= mass
				line["kg"] = float(mass)
			else:
				pending.append(line)
			lines.append(line)
			rows.append(dict(box=label, box_kg=str(gross), line=str(len(rows))))
		if (pending and unassigned <= 0) or (not pending and unassigned != 0):
			frappe.throw(_("箱 {0} 的分项重量与整箱毛重不符").format(label))
		if len(pending) == 1:
			masses[pending[0]["index"]] += unassigned
			pending[0]["kg"] = float(unassigned)
		else:
			unknown.update(line["index"] for line in pending)
		result.append(dict(box=label, box_kg=float(gross), items=lines))
	if complete and (not rows or any(remaining)):
		frappe.throw(_("请将本票货物全部装箱后再提交"))
	summary = _pack(rows, rows, True)[1] if rows else {}
	for i, row in enumerate(cargo):
		row.weight = None if i in unknown else float(masses[i])
	return result, float(summary.get("gross_kg", 0))


def manifest_rows(boxes, goods):
	return [
		{**goods[part["index"]], "qty": part["qty"], "box": group["box"], "box_kg": group["box_kg"]}
		for group in boxes
		for part in group["items"]
	]


def display_address(value):
	"""Unwrap a pasted spreadsheet cell for display only. Keep the saved address snapshot intact."""
	text = clean(value)
	if len(text) >= 2 and (text[0], text[-1]) in (('"', '"'), ("“", "”")):
		text = text[1:-1]
	parts = []
	for raw in text.splitlines():
		line = raw.strip()
		if not line:
			continue
		if parts and re.match(r"^(?:RFC|联系电话|电话|邮箱|Tel(?:éfono)?|E-?mail)\s*[:：]", line, re.I):
			parts[-1] += " · " + line
		else:
			parts.append(line)
	return "\n".join(parts)


@frappe.whitelist(methods=["GET"])
def download(name: str, modified: str):
	"""Use the approved packing data. Never merge item cells, even for identical SKUs."""
	from openpyxl import Workbook
	from openpyxl.styles import Alignment, Font, PatternFill
	from openpyxl.utils import get_column_letter

	doc = load(name, modified, permission="read")
	doc.check_permission("export")
	groups = json.loads(doc.transport_data or "{}").get("packing", [])
	manifest(groups, doc.cargo, complete=True)
	wb = Workbook()
	ws = wb.active
	es = (frappe.local.lang or "").startswith("es")
	ws.title = "Lista de empaque" if es else "装箱单"
	ws.sheet_view.showGridLines = False
	ws.sheet_properties.pageSetUpPr.fitToPage = True
	ws.page_setup.orientation = "landscape"
	ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
	ws.freeze_panes = "B4"
	ws.print_title_rows = "1:3"
	for i, width in enumerate([14, 25, 21, 32, 23, 15, 13, 18], 1):
		ws.column_dimensions[get_column_letter(i)].width = width

	def put(row, col, value, header=False):
		cell = ws.cell(row, col, value)
		if isinstance(value, str):
			cell.data_type = "s"
		cell.alignment = Alignment(
			vertical="center", wrap_text=True, horizontal="center" if col in (1, 6, 7, 8) else "left"
		)
		cell.font = Font(
			name="Calibri", size=11, bold=header or col in (1, 8), color="FFFFFF" if header else "20303C"
		)
		cell.fill = PatternFill(
			"solid", fgColor="244260" if header else ("EEF3F7" if col in (1, 8) else "FFFFFF")
		)

	addresses = " →\n".join(
		value for value in (display_address(part) for part in (doc.origin, doc.destination)) if value
	)
	for row, text in enumerate((ws.title + " · " + name, addresses), 1):
		ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=8)
		put(row, 1, text, row == 1)
		ws.row_dimensions[row].height = 36 if row == 1 else min(400, 18 * (2 + text.count("\n")))
	labels = (
		["Caja", "Orden", "Código", "Descripción", "Empresa", "Cantidad", "Unidad", "Peso bruto (kg)"]
		if es
		else ["箱号", "采购单号", "物料编码", "物料名称", "收货公司", "数量", "单位", "毛重 (kg)"]
	)
	for col, label in enumerate(labels, 1):
		put(3, col, label, True)
	row = 4
	for group in groups:
		top = row
		for part in group["items"]:
			line = doc.cargo[part["index"]]
			ws.row_dimensions[row].height = 32
			for col, v in enumerate(
				(
					line.purchase_order,
					line.item_code,
					line.description,
					line.delivery_company,
					part["qty"],
					line.uom,
				),
				2,
			):
				put(row, col, v)
			row += 1
		for col, value in ((1, group["box"]), (8, group["box_kg"])):
			if row > top + 1:
				ws.merge_cells(start_row=top, start_column=col, end_row=row - 1, end_column=col)
			put(top, col, value)
	put(row, 1, str(len(groups)) + (" cajas" if es else " 箱"), True)
	put(row, 8, doc.gross_kg, True)
	output = BytesIO()
	wb.save(output)
	frappe.response.update(filename=f"{name}-packing.xlsx", type="binary", filecontent=output.getvalue())


def _source_shipment(name, write):
	doc = load(name, permission="write" if write else "read")
	if write and doc.transport_data:
		frappe.throw(_("请从物流跟踪办理本票"), frappe.PermissionError)
	if doc.archive or doc.stage == "已作废":
		frappe.throw(_("归档或作废单据只读"))
	goods = [
		dict(
			line=g.name,
			code=g.item_code or "",
			name=g.description or g.item_code or g.kind,
			qty=g.qty,
			unit=g.uom,
			order_ref=g.purchase_order or "",
			project=g.project or "",
			department=g.department or "",
			receiver=g.receiver or "",
		)
		for g in doc.cargo
	]
	return doc, goods, _digest(goods)


@frappe.whitelist(methods=["GET"])
def shipment(name: str):
	_require_storage()
	doc, goods, version = _source_shipment(name, False)
	if doc.transport_data:
		boxes = json.loads(doc.transport_data)["packing"]
		return dict(
			tracking=doc.tracking or doc.name,
			repack=False,
			sheet_ref=None,
			goods=manifest_rows(boxes, goods),
			fields=dict(boxes=doc.boxes, gross_kg=doc.gross_kg),
		)
	sheet = _stored(SHIPMENT, name).get("")
	stale = bool(sheet and sheet.source_version != version)
	if sheet and not stale:
		by_line = {row["line"]: row for row in goods}
		goods = [{**by_line[g["line"]], **g} for g in json.loads(sheet.sheet_data)["goods"]]
	return dict(
		tracking=doc.tracking or doc.containers or doc.name,
		repack=stale,
		goods=goods,
		fields=dict(boxes=doc.boxes, gross_kg=doc.gross_kg),
		sheet_ref=dict(shipment=name, revision=_revision(version, sheet))
		if doc.has_permission("write")
		else None,
	)


def _workbook(name, *, write=False):
	from .logistics_import import REGISTER_FOLDER, REVIEW_ROLES

	frappe.only_for(REVIEW_ROLES)
	file = frappe.get_doc("File", name, for_update=write)
	file.check_permission("read")
	if write:
		file.check_permission("write")
	if (
		file.is_folder
		or not file.is_private
		or file.folder != REGISTER_FOLDER
		or not file.file_name.lower().endswith(".xlsx")
	):
		frappe.throw(_("请选择历史台账 XLSX 文件"), frappe.PermissionError)
	return file


def _source_file(name):
	from .logistics_import import _display_rows

	file = _workbook(name, write=True)
	return {f"{r['sheet']} · {r['row']}": r for r in _display_rows(file.get_content())}


def _waybill_source(name):
	from .logistics_merge import BATCH_FIELDS, _approval_states

	if costs._batch(name, "write") != name:
		frappe.throw(_(STALE))
	source = frappe.db.get_value(costs.BATCH, name, BATCH_FIELDS, as_dict=True, for_update=True)
	_approval_states({name: source})
	return source


def _waybill_change(name, change, *, receipt=False):
	from .logistics_merge import waybill_version

	fields = change.get("fields")
	if (
		set(change) != {"ref", "fields"}
		or set(change["ref"]) != {"batch", "revision"}
		or not isinstance(fields, dict)
		or (not fields and not receipt)
	):
		frappe.throw(_("只能更新跟进字段"))
	source = _waybill_source(name)
	version = waybill_version(source)
	if not version:
		frappe.throw(_(STALE))
	return version, source


def _image_ids(data):
	return {image_id for row in (data, *data.get("goods", [])) for image_id in row.get("images", [])}


@frappe.whitelist(methods=["GET"])
def image(file_id: str, thumbnail: int = 0):
	attachment = frappe.get_doc("File", file_id)
	if (
		attachment.attached_to_doctype != DOCTYPE
		or not attachment.is_private
		or attachment.is_folder
		or attachment.is_remote_file
	):
		frappe.throw(_("无权查看此图片"), frappe.PermissionError)
	doc = frappe.get_doc(DOCTYPE, attachment.attached_to_name)
	if doc.source_type == "File":
		_workbook(doc.source_name)
	elif doc.source_type == SHIPMENT:
		load(doc.source_name, permission="read")
	else:
		frappe.throw(_("无权查看此图片"), frappe.PermissionError)
	if file_id not in _image_ids(json.loads(doc.sheet_data)):
		frappe.throw(_("无权查看此图片"), frappe.PermissionError)
	content = attachment.get_content(encodings=[])
	if thumbnail:
		content = optimize_image(
			content, "image/" + attachment.file_name.rsplit(".", 1)[-1], max_width=200, max_height=200
		)
	frappe.local.response.update(
		type="download", display_content_as="inline", filename=attachment.file_name, filecontent=content
	)


def _read_upload(token):
	frappe.has_permission("File", "create", throw=True)
	part = frappe.request.files.get(token)
	content = part.read() if part else b""
	return content, image_extension(content)


def image_extension(content):
	try:
		with Image.open(BytesIO(content), formats=["PNG", "JPEG", "WEBP", "GIF"]) as photo:
			ext = photo.format.lower()
			photo.verify()
	except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
		raise frappe.ValidationError(_("请选择有效的 PNG、JPEG、WebP 或 GIF 图片")) from error
	return ext


def _save_sheet(doc, data, known_ids, uploads):
	doc.flags.from_packing = True
	resolved = {}
	for row in (data, *data.get("goods", [])):
		ids = row.get("images", [])
		if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
			frappe.throw(_("图片引用无效，请刷新后重试"))
		for token in ids:
			if token in known_ids or token in resolved:
				continue
			if not re.fullmatch(r"upload-\d+", token) or token in uploads:
				frappe.throw(_("图片引用无效，请刷新后重试"))
			uploads.add(token)
			content, ext = _read_upload(token)
			# File needs its parent before it can create the attachment. Both commit with the batch.
			if not doc.name:
				doc.sheet_data = "{}"
				doc.save(ignore_permissions=True)
			attachment = frappe.db.get_value(
				"File",
				dict(
					attached_to_doctype=DOCTYPE,
					attached_to_name=doc.name,
					is_private=1,
					content_hash=get_content_hash(content),
				),
				"name",
			)
			if not attachment:
				attachment = (
					frappe.get_doc(
						doctype="File",
						file_name=f"packing-{frappe.generate_hash(length=14)}.{ext}",
						content=content,
						is_private=1,
						attached_to_doctype=DOCTYPE,
						attached_to_name=doc.name,
					)
					.insert(ignore_permissions=True)
					.name
				)
			resolved[token] = attachment
		if ids:
			row["images"] = list(dict.fromkeys(resolved.get(i, i) for i in ids))
		else:
			row.pop("images", None)
	doc.sheet_data = json.dumps(data, ensure_ascii=False)
	doc.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def save(changes: str):
	"""Save one carton grid or an edited register page in one transaction."""
	return _save(frappe.parse_json(changes))


def _save(batch, *, approval_reviews=None, receipt_checks=None):
	# Only a server-side reconciliation can provide checked OA sources, never the grid payload.
	_require_storage()
	frappe.has_permission(SHIPMENT, "write", throw=True)
	if not isinstance(batch, list) or not 1 <= len(batch) <= 350:
		frappe.throw(_("每次最多保存一页台账"))
	sources, seen = {}, set()
	prepared = []
	for change in batch:
		if not isinstance(change, dict) or not isinstance(change.get("ref"), dict):
			frappe.throw(_(STALE))
		ref = change["ref"]
		native = bool(ref.get("shipment"))
		if "batch" in ref:
			kind, name, label = costs.BATCH, ref["batch"], ""
		elif native:
			kind, name, label = SHIPMENT, ref["shipment"], ""
		else:
			kind, name, label = "File", ref.get("file"), ref.get("label")
		if not isinstance(name, str) or not name or not isinstance(label, str):
			frappe.throw(_(STALE))
		key = _digest(kind, name, label)
		if key in seen:
			frappe.throw(_(STALE))
		seen.add(key)
		if kind == costs.BATCH:
			version, source = _waybill_change(
				name, change, receipt=bool(receipt_checks and name in receipt_checks)
			)
		elif native:
			_source_doc, original, version = _source_shipment(name, True)
			if "fields" in change or "goods" not in change:
				frappe.throw(_("请在原物流单上核对货物行"))
		else:
			if name not in sources:
				sources[name] = _source_file(name)
			row = sources[name].get(label)
			if not row:
				frappe.throw(_(STALE))
			original, version = row["goods"], row["review"]
		existing = frappe.db.exists(DOCTYPE, key)
		doc = frappe.get_doc(DOCTYPE, key, for_update=True) if existing else None
		if _revision(version, doc, source if kind == costs.BATCH else None) != ref.get("revision"):
			frappe.throw(_(STALE))
		if doc:
			if doc.source_version != version:
				if not native or change.get("repack") is not True:
					frappe.throw(_(STALE))
				doc.source_version = version
			data = json.loads(doc.sheet_data)
		else:
			doc = frappe.get_doc(
				doctype=DOCTYPE,
				sheet_key=key,
				source_type=kind,
				source_name=name,
				source_row=label,
				source_version=version,
			)
			data = {}
		known_ids = _image_ids(data)
		if "decision" in change:
			if native:
				frappe.throw(_("请在原物流单上核对货物行"))
			from .logistics_merge import review

			checked = approval_reviews.get((name, label)) if approval_reviews else None
			data["decision"] = review(row, data.get("decision", {}), change["decision"], checked=checked)
		if "images" in change:
			if native:
				frappe.throw(_("请在原物流单上核对货物行"))
			data["images"] = change["images"]
		if kind == costs.BATCH:
			data["fields"] = _tracking(
				{}, data.get("fields", {}), change["fields"], approval_no=source.source_approval_no
			)
			# Earlier web/queue readers require this key even for a fields-only save.
			data["fields"].setdefault("tracking", "")
			if receipt_checks and name in receipt_checks:
				data["receipt_check"] = receipt_checks[name]
		elif "fields" in change:
			data["fields"] = _tracking(row["fields"], data.get("fields", {}), change["fields"])
			if {"status", "delivered_on", "signed_on"} & change["fields"].keys():
				data.get("decision", {}).pop("follow", None)
		if "goods" in change:
			if (
				any(g.get("images") for g in data.get("goods", []))
				and isinstance(change["goods"], list)
				and any(not isinstance(g, dict) or "images" not in g for g in change["goods"])
			):
				frappe.throw(_(STALE))
			data["goods"], data["summary"] = _pack(change["goods"], original, native)
		if not data:
			frappe.throw(_("没有可保存的改动"))
		prepared.append((doc, data, known_ids))
	uploads = set()
	for doc, data, known_ids in prepared:
		# No generic CRUD permissions. The source's write rights and revision were checked above.
		_save_sheet(doc, data, known_ids, uploads)
	return len(prepared)
