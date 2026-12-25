"""Read local YW registers without recalculating, exporting or changing their cells."""

import hashlib
import re
from datetime import date, datetime
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import from_excel
from openpyxl.xml.functions import fromstring

TEMPLATE_SHEET = "物流台账"
TEMPLATE_FIELDS = {
	"mode": "运输方式",
	"number": "运单号 / 柜号",
	"project": "项目",
	"forwarder": "货代",
	"carrier": "承运商",
	"invoice": "发票号",
	"handoff_on": "交货给货代",
	"depart_on": "预计发货",
	"departed_on": "实际发货",
	"eta": "预计到厂",
	"delivered_on": "实际到厂",
	"boxes": "箱数",
	"gross_kg": "毛重 (kg)",
	"description": "货物描述",
	"destination": "收货地址",
	"order_ref": "采购订单号",
	"company_hint": "收货公司",
	"memo": "备注",
	"total": "运费总额",
	"currency": "运费币种",
	"customs": "清关费",
	"customs_currency": "清关币种",
	"unit_price": "单价 (CNY/kg)",
	"insurance": "保费 (CNY)",
	"pickup_fee": "提货费 (CNY)",
	"misc_fee": "其他费用 (CNY)",
	"bill": "提单号",
	"seal": "封号",
	"container_type": "柜型",
	"free_days": "免柜天数",
	"booked_on": "订柜日期",
	"loaded_on": "装柜日期",
	"port_from": "起运港",
	"eta_port": "预计到港",
	"customs_agent": "清关代理",
	"ocean_fee": "海运费 (USD)",
	"extra_fee": "运杂费 (CNY)",
	"declared": "申报金额 (USD)",
}
TEMPLATE_MODES = ["海运 DDP", "海运", "空运 DDP", "空运", "快递"]
TEMPLATE_DATES = (
	"handoff_on",
	"depart_on",
	"departed_on",
	"eta",
	"delivered_on",
	"booked_on",
	"loaded_on",
	"eta_port",
)


def clean(value):
	return "" if value is None else str(value).strip()


def parse_date(value):
	if isinstance(value, datetime):
		return value.date().isoformat()
	if isinstance(value, date):
		return value.isoformat()
	if isinstance(value, (int, float)) and 35000 < value < 60000:
		return from_excel(value).date().isoformat()
	if isinstance(value, str) and re.fullmatch(r"20\d\d[-/.]\d{1,2}[-/.]\d{1,2}", value.strip()):
		try:
			return date(*(int(value) for value in re.split("[-/.]", value.strip()))).isoformat()
		except ValueError:
			pass


def _numeric_tracking(content, sheet, column):
	# 运单号误用了日期格式时，openpyxl 会把超出日期范围的数字读成 #VALUE!。
	with ZipFile(BytesIO(content)) as source:
		root = fromstring(source.read(sheet._worksheet_path))
	return {
		cell.get("r"): cell.findtext("{*}v", "")
		for cell in root.iterfind(".//{*}c")
		if cell.get("t", "n") == "n" and cell.get("r", "").startswith(column)
	}


GOODS_SHEET = "货物明细"
GOODS_FIELDS = {
	"number": "运单号 / 柜号",
	"code": "物料编码",
	"name": "货物名称",
	"spanish": "西语名称",
	"spec": "规格型号",
	"qty": "数量",
	"unit": "单位",
	"receiver": "收货人",
	"order_ref": "采购订单号",
	"project": "项目",
	"department": "部门",
	"weight": "分摊重量 (kg)",
	"memo": "备注",
}

# 旧台账一格里有整票货物。仅识别有明确边界的编号和数量，不按编码合并。
_CODE = re.compile(r"(?<![a-zA-Z0-9])([A-Z]{2,5}(?:\d{2}D\d{4}|\d{6,7}))(?!\d)")
_NUMBER = r"\d+(?:[.,]\d+)?"
_AMOUNT = re.compile(
	r"("
	+ _NUMBER
	+ r")\s*(pcs?|pieces?|pzas?|pzs?|piezas?|sets?|kgs?|kgm|rollos?|rolls?|box(?:es)?|件|个|套|片|包|袋|小?桶|卷|支|台|箱|公斤|千克|吨|米|双|本|张|瓶|根|条|批|块|只|副|组|对|盒|把|辆|捆|枚|方|m³|cbm)$",
	re.I,
)
_STATUS = re.compile(
	r"^(?:快件|已送达|已到仓|已签收|已派送|已退回|已提货|已放行|清关已|清关中|显示清关|转运中|派送中|等待派送|TIZAYUCA|MEXICO CITY|JD\d{8,}|J\d{12,}|合计重量|总重量|Peso total|我们清关)",
	re.I,
)
_INDEX = re.compile(r"^(?:No\.\s*\d+\s*$|\d+[.、)）](?!\d)\s*|第?\d+号箱\s*$)", re.I)


def _goods_line(raw):
	line = _INDEX.sub("", raw).strip(' "，,')
	match = _CODE.search(line)
	good = {}
	if match:
		good["code"] = match[1]
		line = (line[: match.start()] + line[match.end() :]).strip()
	if (to := re.search(r"to\s+(.+)$", line, re.I)) and _AMOUNT.search(line[: to.start()].strip()):
		good["receiver"] = to[1].strip()
		line = line[: to.start()].strip()
	parts = [p.strip(' "，,') for p in re.split(r"\t+|[-－—]{2,}", line) if p.strip(' "，,')]
	if len(parts) > 1 and (parts[-2].isdigit() and _AMOUNT.fullmatch(parts[-2] + parts[-1])):
		parts[-2:] = [" ".join(parts[-2:])]
	if len(parts) >= 3 and re.fullmatch(_NUMBER, parts[-3]) and _AMOUNT.fullmatch(parts[-3] + parts[-2]):
		parts[-3:-1] = [" ".join(parts[-3:-1])]
	if len(parts) > 1 and _AMOUNT.fullmatch(parts[-2]):
		good["receiver"] = re.sub(r"^to\s+", "", parts.pop(), flags=re.I)
	if parts and (amount := _AMOUNT.search(parts[-1])):
		# A4600pieza、1.7x29.540000pieza 等规格和数量粘连时保留原文。
		prefix = parts[-1][: amount.start()]
		if not prefix or re.search(r"[\s:：,，/－）)\u4e00-\u9fff-]$", prefix):
			good["qty"], good["unit"] = amount.groups()
			parts.pop()
			if prefix.strip(" -/"):
				parts.append(prefix.strip(" -/"))
	if len(parts) == 3 and good.get("qty"):
		good["name"], good["spanish"], good["spec"] = parts
	elif len(parts) == 2 and good.get("qty"):
		good["name"], good["spec"] = parts
	else:
		good["name"] = " · ".join(parts) or raw
	if not good.get("qty") or not parts:
		good["review"] = True
	return good


def split_goods(text):
	goods, notes = [], []
	prefix = ""
	for raw in re.split(r"[\r\n]+|[；;](?=\s*(?:[A-Z]{2,5}\d{5}|\d+[.、]))", text):
		line = raw.strip(' "')
		if not line or re.fullmatch(r"[-－—=*_/ |]+", line):
			continue
		if _STATUS.match(line):
			notes.append(line)
			continue
		if _INDEX.fullmatch(line):
			prefix = line
			continue
		if goods and (amount := _AMOUNT.fullmatch(line)) and not goods[-1].get("qty") and not prefix:
			goods[-1].update(qty=amount[1], unit=amount[2])
			goods[-1].pop("review", None)
			continue
		row = _goods_line(line)
		starts = prefix or row.get("code") or _INDEX.match(line) or "\t" in line
		if not starts and goods:
			last = goods[-1]
			if line.startswith("模具") and "规格" in last.get("memo", "") and not last.get("qty"):
				last["memo"] += "\n" + line
				if re.fullmatch(r"模具\s*\d+\s*(?:sets?|pcs?|套)", line, re.I) and row.get("qty"):
					last.update(qty=row["qty"], unit=row["unit"])
					last.pop("review", None)
				continue
			if (
				line.startswith(
					("规格", "重量", "每箱", "合计", "，", "数量", "尺寸", "材质", "外箱", "包装方式")
				)
				or (not re.search(r"[\u4e00-\u9fff]", line) and re.search(r"[\u4e00-\u9fff]", last["name"]))
				or (not row.get("qty") and not _AMOUNT.search(line))
			):
				last["memo"] = "\n".join(value for value in [last.get("memo"), line] if value)
				continue
		if prefix:
			row["memo"] = prefix
			prefix = ""
		goods.append(row)
	if prefix:
		notes.append(prefix)
	return goods, notes


def _template_goods(book):
	if GOODS_SHEET not in book.sheetnames:
		return {}
	sheet = book[GOODS_SHEET]
	sheet.reset_dimensions()
	lines = sheet.iter_rows(min_row=3, max_col=len(GOODS_FIELDS), values_only=True)
	if tuple(clean(value) for value in next(lines, ())) != tuple(GOODS_FIELDS.values()):
		raise ValueError(f"{GOODS_SHEET} · 3")
	next(lines, None)
	groups = {}
	for n, values in enumerate(lines, 5):
		fields = {k: clean(v) for k, v in zip(GOODS_FIELDS, values, strict=True) if clean(v)}
		if not fields:
			continue
		number = fields.pop("number", "")
		if not number or not (fields.get("code") or fields.get("name") or fields.get("spanish")):
			raise ValueError(f"{GOODS_SHEET} · {n}")
		if (
			not re.fullmatch(_NUMBER, fields.get("qty", ""))
			or not fields.get("unit")
			or not re.search(r"[1-9]", fields["qty"])
		):
			fields["review"] = True
		groups.setdefault(number, []).append(fields)
	return groups


def read_register(content, *, show_cells=False):
	book = load_workbook(BytesIO(content), data_only=True, read_only=True, keep_links=False)
	try:
		groups = _template_goods(book)
		used = set()
		for sheet in book:
			match = re.match(r"(202[1-6])年?(海运|快递.*空运)$", sheet.title.strip())
			if not match and sheet.title != TEMPLATE_SHEET:
				continue
			year = int(match[1]) if match else None
			sea = bool(match and match[2] == "海运")
			start = 5 if not match else 2 if sea or year >= 2024 else 3
			width = 29 if match else len(TEMPLATE_FIELDS)
			header_row = start - 1 if match else 3
			# Some registers incorrectly declare a one-cell used range.
			sheet.reset_dimensions()
			header = next(
				sheet.iter_rows(min_row=header_row, max_row=header_row, max_col=width, values_only=True), ()
			)
			mode_index = 3 if year == 2025 else 4
			if not match:
				if tuple(clean(value) for value in header) != tuple(TEMPLATE_FIELDS.values()):
					raise ValueError(f"{sheet.title} · {header_row}")
			elif not header or (
				(
					sea
					and (
						"invoice" not in clean(header[1]).lower()
						or ("柜" not in clean(header[6]) and "ctnr" not in clean(header[6]).lower())
					)
				)
				or (
					not sea
					and (
						"运输方式" not in clean(header[mode_index])
						or "单号" not in clean(header[mode_index + 2])
					)
				)
			):
				raise ValueError(f"{sheet.title} · {start - 1}")
			raw_numbers = None
			for n, cells in enumerate(sheet.iter_rows(min_row=start, max_col=width, values_only=True), start):
				if not any(clean(value) for value in (cells[:8] if match else cells)):
					continue
				index = 1 if not match else 6 if sea else mode_index + 2
				if cells[index] == "#VALUE!":
					column = get_column_letter(index + 1)
					if raw_numbers is None:
						raw_numbers = _numeric_tracking(content, sheet, column)
					number = raw_numbers.get(f"{column}{n}")
					if number and number.isdecimal():
						cells = (*cells[:index], number, *cells[index + 1 :])
				values = cells[:28] if match else cells
				data = (
					_template_data(cells) if not match else _sea(year, values) if sea else _air(year, values)
				)
				notes = data.pop("notes")
				sequence = (
					"handoff_on",
					"loaded_on",
					"depart_on" if match else "departed_on",
					"eta" if match else "delivered_on",
				)
				dates = [data[k] for k in sequence if data.get(k)]
				if sorted(dates) != dates:
					notes.append("日期倒置")
				if not data["mode"]:
					notes.append("运输方式待核")
				identifier = data.get("tracking") or data.get("containers")
				if not identifier or identifier in ("无", "-", "#VALUE!"):
					notes.append("缺单号")
				key = (sheet.title, identifier, data.get("invoice"), clean(values[1]), clean(values[2]))
				digest = hashlib.sha256(repr(key).encode()).hexdigest()
				items = groups.get(identifier, []) if not match else []
				if items:
					if identifier in used:
						raise ValueError(f"{sheet.title} · {n}")
					used.add(identifier)
					if any(g.get("review") for g in items):
						notes.append("货物数量或单位待核")
					lines = [" · ".join(v for k, v in g.items() if k != "review") for g in items]
					data["remarks"] = "\n".join([data["remarks"], *lines]).strip()
					values = (*values, items)
				review = hashlib.sha256(repr((sheet.title, n, values, digest)).encode()).hexdigest()
				if show_cells:
					data["fields"] = _display_fields(data, cells, year, sea, header)
					data["goods"], data["goods_notes"] = (
						(items, []) if items else split_goods(data["fields"].get("description", ""))
					)
					data["cells"] = [
						(clean(heading) or get_column_letter(i), clean(value))
						for i, (heading, value) in enumerate(zip(header, cells, strict=True), 1)
						if clean(value)
					]
				yield {
					**data,
					"source_key": digest,
					"review": review,
					"sheet": sheet.title,
					"row": n,
					"issues": notes,
				}
		if groups.keys() - used:
			raise ValueError(f"{GOODS_SHEET} · {TEMPLATE_FIELDS['number']}")
	finally:
		book.close()


def _template_data(r):
	fields = dict(zip(TEMPLATE_FIELDS, r, strict=True))
	mode = clean(fields["mode"])
	sea = mode in ("海运", "海运 DDP")
	notes = []
	data = {
		key: _text(fields[key])
		for key in ("forwarder", "carrier", "invoice", "bill", "port_from", "customs_agent")
	}
	for key in TEMPLATE_DATES:
		data[key] = parse_date(fields[key])
		if clean(fields[key]) and not data[key]:
			notes.append("日期格式待核")
	for key in ("boxes", "free_days", "gross_kg"):
		value = fields[key]
		if clean(value) and (
			not isinstance(value, (float, int)) or value < 0 or (key != "gross_kg" and int(value) != value)
		):
			notes.append("数量或重量待核")
		data[key] = _number(value)
	for amount, currency in (("total", "currency"), ("customs", "customs_currency")):
		if clean(fields[amount]) and not clean(fields[currency]):
			notes.append("费用币种待核")
	refs = [
		f"{TEMPLATE_FIELDS[k]} · {clean(fields[k])}"
		for k in ("project", "order_ref", "seal", "container_type")
		if clean(fields[k])
	]
	data["containers" if sea else "tracking"] = clean(fields["number"])
	data.update(
		mode=mode if mode in TEMPLATE_MODES else None,
		notes=notes,
		company_hint=clean(fields["company_hint"]),
		destination=clean(fields["destination"]),
		remarks="\n".join([clean(fields["description"]), *refs, clean(fields["memo"])]),
	)
	return data


def _display_fields(data, cells, year, sea, header):
	if year is None:
		fields = dict(zip(TEMPLATE_FIELDS, cells, strict=True))
		for k in TEMPLATE_DATES:
			fields[k] = data[k] or fields[k]
	else:
		fields = {key: value for key, value in data.items() if key in TEMPLATE_FIELDS}
		fields["number"] = data.get("tracking") or data.get("containers")
		if sea:
			i = int(year == 2026)
			fields.update(
				description=cells[2],
				seal=cells[7],
				container_type=cells[9],
				free_days=cells[10],
				delivered_on=parse_date(cells[20 + i]),
				customs_agent=cells[25 + i if year >= 2024 else 28],
				memo=cells[24 + i if year >= 2024 else 23],
				declared=cells[12 + i],
			)
			if year == 2026:
				fields.update(ocean_fee=cells[11], extra_fee=cells[12])
			else:
				fields["legacy_freight"] = cells[11]
			if re.fullmatch(r"(?:20|40|45)(?:DC|GP|HQ|HC)", clean(cells[10]), re.I):
				fields["container_type"], fields["free_days"] = cells[10], None
			if not clean(fields["free_days"]).isdecimal():
				fields["free_days"] = None
		else:
			i = -1 if year == 2025 else 0
			price = 9 + i if year >= 2025 else 10
			fields.update(
				project=data["plan"],
				description=cells[2 + i],
				boxes=cells[7 + i],
				gross_kg=cells[price - 1],
				unit_price=cells[price],
				insurance=cells[price + 1],
				pickup_fee=cells[price + 2],
				misc_fee=cells[price + 3],
				customs=cells[price + 4],
				total=cells[price + 5],
				currency="CNY" if clean(cells[price + 5]) else "",
				destination=cells[price + 6],
				memo=cells[18 + i if year >= 2025 else 20],
			)
			if year <= 2024:
				fields["eta_mx"], fields["arrived_mx"] = fields.pop("eta"), parse_date(cells[19])
		# These legacy bilingual headers say ETA, but operators only fill them after receipt.
		# Keep the import digest and the modern template's estimated dates unchanged.
		for label, raw in zip(header, cells, strict=True):
			label = clean(label)
			if "提货状态" in label:
				fields["pickup_status"] = clean(raw)
			if "到工厂日期" not in label and "到厂日期" not in label:
				continue
			actual = fields.pop("eta", None)
			if not actual and re.fullmatch(r"\d{1,2}/\d{1,2}/20\d\d", clean(raw)):
				actual = parse_date("-".join(reversed(clean(raw).split("/"))))
			if actual and fields.get("delivered_on") and actual != fields["delivered_on"]:
				fields["factory_entry"] = actual
			elif actual:
				fields["delivered_on"] = actual
			elif clean(raw):
				fields["factory_note"] = clean(raw)
	return {k: clean(v) for k, v in fields.items() if clean(v)}


def _text(v):
	return clean(v)[:140]


def _air(year, r):
	i = -1 if year == 2025 else 0
	mode = clean(r[4 + i])
	carrier = _text(r[5 + i])
	notes = []
	if "快递" in mode:
		kind = "快递"
		if "双清" in mode or "DDP" in carrier.upper():
			notes.append("快递含双清标记")
	elif "空运" in mode:
		kind = "空运 DDP" if "双清" in mode or "DDP" in mode.upper() else "空运"
		if kind == "空运" and "DDP" in carrier.upper():
			notes.append("承运商与运输方式冲突")
	else:
		kind = None
	track = clean(r[6 + i])
	if re.search(r"[\s/]|二程|订单号", track):
		notes.append("核对多段运单")
	if r[14 + i] is None and year >= 2025:
		notes.append("运费待核")
	return dict(
		mode=kind,
		invoice=_text(r[0]) if year <= 2024 else "",
		plan=_text(r[0]) if year == 2026 else "",
		tracking=track,
		forwarder=_text(r[3 + i]),
		carrier=carrier,
		notes=notes,
		handoff_on=parse_date(r[1 + i]),
		depart_on=parse_date(r[16 + i if year >= 2025 else 17]),
		eta=parse_date(r[17 + i if year >= 2025 else 18]),
		boxes=_number(r[7 + i]),
		gross_kg=_number(r[8 + i if year >= 2025 else 9]),
		remarks="\n".join([clean(r[2 + i]), clean(r[18 + i if year >= 2025 else 20])]),
	)


def _number(v):
	return v if isinstance(v, (int, float)) and v >= 0 else 0


def _sea(year, r):
	i = int(year == 2026)
	ddp = any("双清" in clean(k) or "DDP" in clean(k).upper() for k in r[4:6])
	notes = []
	if clean(r[6]) and len(clean(r[6]).split()) > 1:
		notes.append("核对多段运单")
	if year == 2026 and clean(r[27]):
		notes.append("核对装箱单链接")
	return dict(
		mode="海运 DDP" if ddp else "海运",
		invoice=_text(r[1]),
		forwarder=_text(r[3]),
		carrier=_text(r[4]),
		bill="" if ddp and "双清" in clean(r[5]) else _text(r[5]),
		containers=clean(r[6]),
		notes=notes,
		booked_on=parse_date(r[0]),
		loaded_on=parse_date(r[13 + i]),
		port_from=_text(r[14 + i]),
		depart_on=parse_date(r[15 + i]),
		eta_port=parse_date(r[16 + i]),
		eta=parse_date(r[21 + i]),
		remarks="\n".join([clean(r[2]), " / ".join(clean(v) for v in r[7:11]), clean(r[27])]),
	)
