"""ERP-originated operations. Monetary values are integer minor units, never pay calculations."""

import base64
import hashlib
import json
import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

import frappe
from frappe.utils import now_datetime, today
from frappe.utils.password import decrypt, encrypt

from . import operation_requests as payment
from .operating_expenses import SOURCE

ORIGIN = "erp-operations"
PAYROLL_TYPES = ("salary", "social", "housing")
FREIGHT_SHEET = "logistics:pay"
COMPANIES = {
	"MX001": "YUEWEI MX",
	"MX002": "YW MOLDES",
	"MX003": "LEMOS MX",
	"MX004": "UV IMPRESION",
	"MX005": "LATINGO MX",
	"MX006": "AmigoMart",
	"MX007": "IMPRISHOW MX",
	"CN001": "深圳柠檬树电子有限公司",
	"CN002": "拉丁购国际电子商务（东莞）有限公司",
	"CN003": "广州凌翔电子产品有限公司",
	"CN004": "东莞市星铭贸易有限公司",
	"CN005": "悦为智能技术（东莞）有限公司",
	"CN006": "意印派科技（东莞）有限公司",
	"HK001": "凌翔香港有限公司",
}
UNITS = {
	"BUMX001": ("MX003", "销售1组", "Ventas 1"),
	"BUMX002": ("MX003", "销售2组", "Ventas 2"),
	"BUMX003": ("MX002", "制造1部", "Producción 1"),
	"BUMX004": ("MX001", "制造2部", "Producción 2"),
	"BUMX005": ("MX006", "电商服务 1", "Servicio de e-commerce 1"),
	"BUMX006": ("MX005", "企业服务 1", "Servicios corporativos 1"),
	"BUMX007": ("MX004", "制造3部", "Producción 3"),
	"BUMX008": ("MX007", "POD MX", "POD MX"),
	"BUMX009": ("MX001", "HR MX", "HR MX"),
	"BUCN001": ("CN004", "HR CN中心", "RR. HH. CN"),
	"BUCN002": ("CN004", "FC CN中心", "Finanzas CN"),
	"BUCN003": ("CN005", "悦为智能YWZN", "悦为智能YWZN"),
	"BUCN004": ("CN002", "电商货盘1组", "Catálogo e-commerce 1"),
	"BUCN005": ("CN001", "电商货盘2组", "Catálogo e-commerce 2"),
	"BUCN006": ("CN003", "电商货盘3组", "Catálogo e-commerce 3"),
	"BUCN007": ("CN003", "采购物流中心", "Centro de Compras y Logística"),
	"BUCN008": ("CN003", "产品开发1组", "Grupo de Desarrollo de Producto 1"),
	"BUCN009": ("CN003", "CEO办公室", "Oficina del CEO"),
	"BUCN010": ("CN002", "电商运营1组", "Operaciones E-commerce 1"),
	"BUCN011": ("CN002", "外部合作 1", "Colaboración externa 1"),
	"BUCN012": ("CN003", "外部合作 2", "Colaboración externa 2"),
}
GROUPS = (
	"allocation-owner",
	"approval",
	"salary-approval",
	"cashier",
	"bank-match",
	"salary-cashier",
	"finance",
	"salary-finance",
	"payment",
	"salary-payment",
)
FINANCE = {"Accounts Manager", "Accounts User", "China Finance Manager", "China Finance User"}
PAYMENT_GROUPS = {"CN003": ("pay-BUCN006", "pay-BUCN007"), "CN006": ("direct-BUMX008",)}


def _text(zh, es):
	return es if str(frappe.local.lang).startswith("es") else zh


def _check(ok, zh="申请信息不完整或无效", es="Solicitud incompleta o no válida", *, denied=False):
	if not ok:
		frappe.throw(_text(zh, es), frappe.PermissionError if denied else frappe.ValidationError)


def _allow(ok):
	_check(ok, "您没有此操作或公司的权限", "No tienes acceso a esta operación o empresa", denied=True)


def _string(val, length=100, optional=False):
	_check(isinstance(val, str) and (optional or val.strip()) and len(val) <= length)
	return val.strip()


def _date(val):
	try:
		return date.fromisoformat(_string(val, 10))
	except ValueError:
		frappe.throw(_text("日期无效", "Fecha no válida"))


def _positive(val, maximum=99999999999):
	_check(
		type(val) is int and 0 < val <= maximum, "金额或人数无效", "Importe o número de personas no válido"
	)
	return val


def _period(region, cycle, start):
	first = _date(start)
	last = monthrange(first.year, first.month)[1]
	if region == "MX" and cycle == "week" and first.weekday() == 0:
		end = first + timedelta(days=6)
	elif region == "MX" and cycle == "half" and first.day in (1, 16):
		end = first.replace(day=15 if first.day == 1 else last)
	elif region == "CN" and cycle == "month" and first.day == 1:
		end = first.replace(day=last)
	else:
		frappe.throw(_text("工资期间与地区不符", "Periodo de nómina no válido para la región"))
	return {"cycle": cycle, "start": first.isoformat(), "end": end.isoformat()}


def _group(co, action):
	return f"DLP Ops {co} {action}"


def _group_keys(co):
	return (
		*GROUPS,
		*PAYMENT_GROUPS.get(co, ()),
		*("settle-" + unit for unit, owner in UNITS.items() if owner[0] == co),
	)


def _members():
	# Native System Manager-maintained User Groups. Never infer an approver from an ERP role.
	groups = {_group(c, k): (c, k) for c in COMPANIES for k in _group_keys(c)}
	rows = frappe.get_all(
		"User Group Member",
		filters={
			"parenttype": "User Group",
			"parent": ["in", list(groups)],
		},
		fields=["parent", "user"],
	)
	valid = (
		set(
			frappe.get_all(
				"User",
				filters={"name": ["in", [r.user for r in rows]], "user_type": "System User", "enabled": 1},
				pluck="name",
			)
		)
		if rows
		else set()
	)
	result = {}
	for co, key in groups.values():
		result.setdefault(key, {})[co] = set()
	for row in rows:
		if row.user in valid:
			co, key = groups[row.parent]
			result[key][co].add(row.user)
	return result


def _bound_reader_units(user):
	# No Company permission: require an independent BU reader binding as well as the settlement group.
	if "BU Finance Reader" not in frappe.get_roles(user) or frappe.has_permission(
		"Company", "read", user=user
	):
		return set()
	from budget.services.group_directory import reader_units

	from .bu_directory import _registry

	return reader_units(_registry(), user)


def _scope():
	user = frappe.session.user
	_allow(user != "Guest" and frappe.db.get_value("User", user, "user_type") == "System User")
	allowed = (
		set(frappe.get_list("Company", pluck="name", limit_page_length=0))
		if frappe.has_permission("Company", "read")
		else set()
	)
	companies = {c: n for c, n in COMPANIES.items() if n in allowed}
	roles = set(frappe.get_roles())
	members = _members()
	for prefix in ("", "salary-"):
		for co in COMPANIES:
			# Build complete approval routes, then restrict grants to the applicant below.
			members[prefix + "payment"][co].update(members[prefix + "approval"][co])
	grants = {k: [c for c in companies if user in members[k][c]] for k in GROUPS}
	assigned = [
		unit
		for unit, (co, *_) in UNITS.items()
		if co in COMPANIES and (user == "Administrator" or user in members["settle-" + unit][co])
	]
	bound = _bound_reader_units(user) if assigned and not companies else set()
	grants["settlement"] = [unit for unit in assigned if UNITS[unit][0] in companies or unit in bound]
	# Payroll capture belongs to the named HR preparers. Keep the grant key used by Desk and BU reports.
	grants["payroll"] = list(companies) if user == "Administrator" else grants["allocation-owner"]
	if not (FINANCE & roles or user == "Administrator"):
		grants["salary-cashier"] = []
		grants["cashier"] = []
		grants["bank-match"] = []
		grants["finance"] = []
		grants["salary-finance"] = []
	return frappe._dict(
		user=user,
		companies=companies,
		grants=grants,
		members=members,
		countersign=payment.approval.signer(user),
		admin=user == "Administrator" or "System Manager" in roles,
	)


def _funding(scope, units):
	# The fallback belongs to this BU repayment only. Never expand scope.companies.
	_allow(units and all(unit in scope.grants["settlement"] for unit in units))
	if scope.companies:
		return scope.companies
	return {co: COMPANIES[co] for co in {UNITS[unit][0] for unit in units}}


def _bank_rules(scope):
	from .bu_directory import _registry

	if "payment_accounts" not in scope:
		reg = _registry()
		if "group_finance" in reg:
			from budget.services.group_directory import payment_accounts

			scope.payment_accounts = payment_accounts(reg)
		else:
			scope.payment_accounts = None
	return scope.payment_accounts


def _bank_rule(scope, name):
	if _bank_rules(scope) is None:
		return {}
	return scope.payment_accounts.get(name) or dict(review=True, preferred=[], shared=False)


def _usable(scope, rule, unit):
	if rule.get("designated"):
		return unit in rule["preferred"]
	return (
		scope.user == "Administrator"
		or "preferred" not in rule
		or (not rule.get("review") and (rule["shared"] or unit in rule["preferred"]))
	)


def _accounts(scope, *, funding=None, ordinary=False):
	companies = scope.companies if funding is None else funding
	if not companies:
		return []
	bank_read = frappe.has_permission("Bank Account", "read")
	ledger_read = frappe.has_permission("Account", "read")
	# A repayment grant alone never opens ordinary payments. Limit masked reads to pinned accounts.
	masked = funding is None and not (bank_read and ledger_read)
	filters = {"company": ["in", list(companies.values())], "is_company_account": 1, "disabled": 0}
	if masked:
		units = [
			u
			for u, (co, *_) in UNITS.items()
			if co in companies and scope.user in scope.members.get("pay-" + u, {}).get(co, ())
		]
		if not ordinary or not units:
			return []
		names = [
			name
			for name, rule in (_bank_rules(scope) or {}).items()
			if rule.get("designated")
			and not rule.get("personal")
			and set(units).intersection(rule["preferred"])
		]
		if not names:
			return []
		filters["name"] = ["in", names]
	result = []
	if ordinary and bank_read and not masked:
		for name, rule in (_bank_rules(scope) or {}).items():
			if (
				rule.get("personal")
				and rule["co"] in companies
				and frappe.has_permission("Bank Account", "read", name)
			):
				result.append(rule.copy())
	banks = frappe.get_list(
		"Bank Account",
		ignore_permissions=not bank_read,
		filters=filters,
		fields=["name", "bank", "company", "account", "account_name", "bank_account_no"],
		limit_page_length=0,
		order_by="name asc",
	)
	if not banks:
		return result
	ledger = {
		a.name: a
		for a in frappe.get_list(
			"Account",
			ignore_permissions=not ledger_read,
			filters={
				"name": ["in", [b.account for b in banks if b.account]],
				"disabled": 0,
				"is_group": 0,
			},
			fields=["name", "company", "account_currency"],
			limit_page_length=0,
		)
	}
	codes = {n: c for c, n in companies.items()}
	for bank in banks:
		ac = ledger.get(bank.account)
		if not ac or ac.company != bank.company:
			continue
		rule = _bank_rule(scope, bank.name)
		if codes[bank.company] == "HK001" and not rule.get("designated"):
			continue
		if masked:
			rule = dict(rule, preferred=[u for u in units if u in rule["preferred"]], masked=True)
		if rule.get("review") and scope.user != "Administrator":
			continue
		key = _digest(bank.name + "|" + bank.account)[:20]
		digits = re.sub(r"\D", "", bank.get("bank_account_no") or "")
		label = bank.account_name if re.fullmatch(r"MXBK[A-Z]{2,4}\d{3}", bank.account_name or "") else ""
		label = (
			" · ".join(value for value in [label, "••••" + digits[-4:] if len(digits) > 4 else ""] if value)
			or key[:6]
		)
		result.append(
			dict(
				co=codes[bank.company],
				cur=ac.account_currency,
				key=key,
				label=f"{bank.bank} · {label}",
				**rule,
			)
		)
	return result


def _cash_accounts(scope):
	if not scope.companies or not frappe.has_permission("Account", "read"):
		return []
	codes = {n: c for c, n in scope.companies.items()}
	rows = frappe.get_list(
		"Account",
		filters={"company": ["in", list(codes)], "account_type": "Cash", "disabled": 0, "is_group": 0},
		fields=["name", "company", "account_currency"],
		order_by="name",
		limit=0,
	)
	return [
		dict(
			co=codes[r.company],
			cur=r.account_currency,
			key="cash-" + _digest(r.name)[:20],
			label=r.name,
			cash=True,
		)
		for r in rows
	]


def _digest(data):
	return hashlib.sha256(data.encode()).hexdigest()


def _bank(scope, co, cur, key, *, unit, freight=False, funding=None, ordinary=False):
	accounts = (
		_cash_accounts(scope)
		if freight and key.startswith("cash-")
		else _accounts(scope, funding=funding, ordinary=ordinary)
	)
	match = next((a for a in accounts if (a["co"], a["cur"], a["key"]) == (co, cur, key)), None)
	_check(
		match and _usable(scope, match, unit),
		"请重新选择该付款 BU、公司和币种可用的账户",
		"Elige una cuenta válida para la unidad pagadora, empresa y moneda.",
	)
	return match["label"]


def _can_review(user, co):
	from frappe.permissions import get_user_permissions

	if not frappe.has_permission("Company", "read", doc=COMPANIES[co], user=user):
		return False
	scope = get_user_permissions(user).get("Company", [])
	return not scope or COMPANIES[co] in {row.doc for row in scope}


def _proof(name, *, owner, attachment=None, excel=False):
	doc = frappe.get_doc("File", _string(name, 140))
	_allow(
		doc.is_private
		and doc.owner == owner
		and not doc.is_folder
		and (doc.file_url or "").startswith("/private/files/")
	)
	if attachment:
		_allow(doc.attached_to_doctype == "Overseas Cost Attachment" and doc.attached_to_name == attachment)
	else:
		_allow(not doc.attached_to_doctype)
	extensions = (".png", ".jpg", ".jpeg", ".pdf") + ((".xlsx", ".xls") if excel else ())
	_check(
		doc.file_size and 0 < doc.file_size <= 5 * 1024 * 1024 and doc.file_name.lower().endswith(extensions),
		"请上传 5 MB 以内的私密文件 " + " / ".join(extensions),
		"Adjunta un archivo privado de hasta 5 MB " + " / ".join(extensions),
	)
	return doc


def _purchase_receipt(doc, name, scope):
	from .purchase_payment_attachments import _temporary

	_allow(any(row.get("trade_order") for row in doc["orders"]))
	file = _temporary(_string(name, 140))
	_proof(file.name, owner=scope.user)
	_check(
		file.content_hash
		and file.content_hash != doc.get("proof_hash")
		and all(row["hash"] != file.content_hash for row in doc.get("invoices", [])),
		"请上传本次实际付款的银行回单。",
		"Adjunta el comprobante bancario de este pago.",
	)
	return file


def _stored_proof(doc):
	owner = doc.get("proof_owner", doc["applicant"])
	attachment = doc.get("freight", {}).get("support")
	file = _proof(
		doc["proof"],
		owner=owner,
		attachment=attachment,
		excel=doc.get("category") in ("daily", "wage") and not doc.get("hours"),
	)
	_allow(file.content_hash and file.content_hash == doc["proof_hash"])
	return file


def _excel_rows(ws):
	# Keep a numeric identifier's displayed leading zeros. Ignore stale worksheet dimensions.
	ws.reset_dimensions()
	for row in ws.iter_rows(max_col=10):
		values = [c.value for c in row]
		guide = values[0]
		if type(guide) in (int, float) and guide == int(guide):
			mask = row[0].number_format or ""
			values[0] = str(int(guide)).zfill(len(mask) if re.fullmatch("0{1,40}", mask) else 0)
		yield values


def _read_sheet(workbook, sheet, parse, *, select_first=False):
	from io import BytesIO
	from zipfile import ZipFile

	from openpyxl import load_workbook

	_check(0 < len(workbook) <= 7_000_000, "请选择 5 MB 以内的 .xlsx 文件", "Elige un .xlsx de hasta 5 MB")
	try:
		content = BytesIO(base64.b64decode(workbook, validate=True))
		with ZipFile(content) as source:
			_check(
				sum(f.file_size for f in source.infolist()) <= 50_000_000,
				"工作簿过大，请粘贴明细。",
				"El archivo es demasiado grande. Pega las filas.",
			)
		book = load_workbook(content, read_only=True, data_only=True, keep_links=False)
		try:
			if select_first and not sheet and len(book.sheetnames) > 1:
				return dict(sheets=book.sheetnames, sheet="", text="")
			ws = book[sheet] if sheet else book.active
			result = parse(_excel_rows(ws))
			return dict(result, sheet=ws.title, sheets=book.sheetnames)
		finally:
			book.close()
	except frappe.ValidationError:
		raise
	except Exception:
		frappe.throw(
			_text(
				"无法读取工作表，请使用未加密的 .xlsx 或直接粘贴",
				"Usa un .xlsx sin contraseña o pega las filas",
			)
		)


@frappe.whitelist(methods=["POST"])
def wage_sheet(workbook: str, sheet: str = ""):
	"""Read the selected worksheet in memory. Never save the workbook as a payroll attachment."""
	_allow(_scope().grants["payroll"])

	def read_rows(rows):
		lines = []
		for number, row in enumerate(rows, 1):
			_check(number <= 5001, "工作表最多 5000 行明细", "La hoja admite hasta 5000 partidas")
			cells = [str(v).strip() if v is not None else "" for v in row]
			if not any(cells):
				continue
			_check(
				not any(cells[5:]) and all(len(v) <= 100 and not re.search(r"[\r\n\t]", v) for v in cells),
				f"第 {number} 行请按模板保留工号到承担金额五列",
				f"Fila {number}. Usa solo las cinco columnas de la plantilla",
			)
			lines.append("\t".join(cells[:5]).rstrip("\t"))
		return dict(text="\n".join(lines))

	return _read_sheet(workbook, sheet, read_rows, select_first=True)


@frappe.whitelist(methods=["POST"])
def wage_template():
	from io import BytesIO

	from openpyxl import Workbook
	from openpyxl.styles import Font, PatternFill

	_allow(_scope().grants["payroll"])
	book = Workbook()
	ws = book.active
	ws.title = _text("员工明细", "Empleados")
	ws.append(
		_text(
			["工号", "姓名", "金额", "承担 BU", "承担金额"],
			["N.º empleado", "Nombre", "Total", "Unidad responsable", "Importe"],
		)
	)
	ws.freeze_panes = "A2"
	for cell in ws[1]:
		cell.font = Font(bold=True, color="FFFFFF")
		cell.fill = PatternFill("solid", fgColor="235799")
		ws.column_dimensions[cell.column_letter].width = 25
	ws.column_dimensions["A"].number_format = "@"
	content = BytesIO()
	book.save(content)
	return dict(
		name=_text("工资分摊模板.xlsx", "Reparto de nómina.xlsx"),
		content=base64.b64encode(content.getvalue()).decode(),
	)


def _employee_rows(doc, people):
	_check(isinstance(people, list) and 0 < len(people) <= 2000)
	seen = set()
	for i, person in enumerate(people, 1):
		_check(isinstance(person, dict) and set(person) == {"id", "name", "sum", "splits"})
		person["id"] = _string(person["id"], 40).upper()
		person["name"] = _string(person["name"], 100)
		_positive(person["sum"])
		_check(
			person["id"] not in seen,
			f"第 {i} 行工号重复，请在同一人下增加 BU",
			f"Fila {i}. Número de empleado duplicado. Añade las unidades al mismo empleado.",
		)
		seen.add(person["id"])
	rows = payment.item_totals([p["splits"] for p in people], [p["sum"] for p in people])
	doc["people"] = people
	doc["headcount"] = len(people)
	return rows


def _payroll_units(region, grants):
	local = {co for co in grants if co[:2] == region}
	units = [bu for bu, (co, *_) in UNITS.items() if bu.startswith("BU" + region) and co in local]
	# The sole exception is a cost allocation. It grants no access to CN005 payroll.
	if region == "MX" and local:
		units.append("BUCN003")
	return units


def _payroll_readable(co, region, grants):
	# Keep applicants' own historical allocations readable under the original scope.
	return co in grants or co[:2] != region


def _salary(data, scope, doc):
	_allow(doc["payer"] in scope.grants["payroll"])
	region = data.get("region") or doc["payer"][:2]
	_check(
		doc["payer"][:2] == region,
		"付款公司与发薪地区不符",
		"La empresa pagadora no corresponde a la región de nómina",
	)
	eligible = _payroll_units(region, scope.grants["payroll"])
	doc.update(_period(region, data.get("cycle"), data.get("start")))
	if data.get("payroll_note"):
		doc["payroll_note"] = _string(data["payroll_note"], 500)
	if data.get("sheet_url"):
		url = _string(data["sheet_url"], 2048)
		try:
			parts = urlsplit(url)
			valid = parts.scheme == "https" and parts.hostname and parts.username is None and parts.port != 0
		except ValueError:
			valid = False
		_check(
			valid and re.fullmatch(r"https://[^\s\\]+", url, re.I),
			"请填写完整的 HTTPS 知识库链接",
			"Usa un enlace HTTPS completo",
		)
		doc["sheet_url"] = url
	if "people" in data:
		_check("rows" not in data)
		rows = _employee_rows(doc, data["people"])
	else:
		rows = data.get("rows")
	_check(isinstance(rows, list) and 0 < len(rows) <= len(UNITS))
	parts, seen = {}, set()
	for row in rows:
		# Older Desk tabs include co. Only the BU directory determines the permission scope.
		_check(isinstance(row, dict) and set(row) - {"co"} == {"bu", "count", "sum"})
		bu = _string(row.get("bu"))
		_check(bu in UNITS and bu not in seen, "业务单元重复或无效", "Unidad duplicada o inválida")
		seen.add(bu)
		co = UNITS[bu][0]
		_check(
			bu in eligible,
			f"本发薪地区不可选择 {bu}，请重新选择承担 BU",
			f"No puedes seleccionar {bu} en esta región. Elige otra unidad.",
			denied=True,
		)
		part = parts.setdefault(co, dict(co=co, amounts=[], count=0, sum=0, status="pending"))
		count = _positive(row["count"], 999999) if row["count"] is not None else None
		amount = _positive(row["sum"])
		part["count"] = part["count"] + count if part["count"] is not None and count else None
		part["sum"] += amount
		part["amounts"].append(dict(bu=bu, count=count, sum=amount))
	doc["parts"] = list(parts.values())
	if doc.get("people"):
		for co, part in parts.items():
			part["count"] = sum(any(UNITS[s["bu"]][0] == co for s in p["splits"]) for p in doc["people"])


def _expense(data, scope, doc):
	bu = _string(data.get("bu"))
	_check(bu in UNITS)
	co = _string(data["entity"]) if "entity" in data else UNITS[bu][0]
	if "line_splits" in data:
		_check(data.get("category") == "daily" and not data.get("freight") and co == UNITS[bu][0])
	_allow(co in scope.companies)
	rows = data.get("lines")
	_check(isinstance(rows, list) and 0 < len(rows) <= 100)
	lines = []
	for row in rows:
		_check(
			isinstance(row, list)
			and len(row) == 4
			and type(row[0]) is int
			and (
				0 <= row[0] < 10
				or (row[0] in (11, 12, 13) and data.get("category") == "daily")
				or (row[0] == 10 and data.get("freight") and doc["type"] == "pay")
				or (row[0] == 14 and data.get("nature") == "hourly")
			)
		)
		lines.append([row[0], _date(row[1]).isoformat(), _string(row[2]), _positive(row[3])])
	if data.get("proof"):
		proof = _proof(
			data.get("proof"),
			owner=scope.user,
			excel=data.get("category") == "daily"
			and data.get("nature") != "hourly"
			and "freight" not in data,
		)
		proof.check_permission("read")
		doc.update(proof=proof.name, file=proof.file_name, proof_hash=proof.content_hash)
	payee = doc["applicant_name"] if data.get("nature") == "hourly" else _string(data.get("payee"), 140)
	doc.update(
		bu=bu,
		entity=co,
		lines=lines,
		invoice=False,
		payee=payee,
		basis="" if data.get("category") == "supplier" else _string(data.get("basis", ""), optional=True),
		parts=[dict(co=co, sum=sum(r[3] for r in lines), status="pending")],
	)


def _ordinary(data):
	return (
		data.get("type") == "pay"
		and data.get("category", "daily") in ("daily", "other")
		and "freight" not in data
		and data.get("nature") != "hourly"
	)


def _build(data, scope):
	_check(isinstance(data, dict))
	kind, payer = data.get("type"), _string(data.get("payer"))
	_check(kind in ("wage", "pay", "claim"))
	cur = data.get("cur")
	ordinary = _ordinary(data)
	_check(cur in ("CNY", "MXN", "USD") or (payer == "HK001" and cur == "EUR"))
	bank = _string(data.get("bank", ""), optional=True)
	if payer == "HK001":
		_check(
			(ordinary or data.get("category") == "settlement") and cur in ("USD", "EUR") and bank,
			"请选择本 BU 的香港美元或欧元账户",
			"Selecciona la cuenta de Hong Kong en USD o EUR de la unidad",
		)
	doc = dict(
		type=kind,
		cur=cur,
		payer=payer,
		bank=bank,
		date=_date(data.get("date")).isoformat(),
		applicant=scope.user,
		applicant_name=frappe.get_cached_value("User", scope.user, "full_name") or scope.user,
	)
	if data.get("category") == "settlement":
		_check(kind == "pay" and bank and not data.get("freight") and not data.get("orders"))
		unit = _string(data.get("bu"))
		funding = _funding(scope, [unit])
		_allow(payer in funding)
		doc.update(
			category="settlement",
			bu=unit,
			bank_label=_bank(scope, payer, cur, bank, unit=unit, funding=funding),
		)
		return doc
	_allow(payer in scope.companies)
	if kind == "wage":
		_salary(data, scope, doc)
	else:
		_expense(data, scope, doc)
	payment.paying_unit(doc, data)
	_check(
		payer == "HK001"
		or cur == ("MXN" if payer.startswith("MX") else "CNY")
		or (cur == "USD" and kind != "wage")
		or any(
			a["co"] == payer and a["cur"] == cur and _usable(scope, a, doc["bu"]) for a in _accounts(scope)
		)
	)
	if bank:
		doc["bank_label"] = _bank(
			scope,
			payer,
			cur,
			bank,
			unit=doc["bu"],
			freight=bool(data.get("freight") or data.get("nature") == "hourly"),
			ordinary=ordinary,
		)
		if bank.startswith("private-"):
			doc["personal_advance"] = True
	return doc


def _route(doc, scope, parts):
	if doc.get("freight"):
		_check(
			scope.members["cashier"][doc["payer"]],
			"付款公司尚未配置出纳，请先检查运营授权。",
			"Falta tesorería para la empresa pagadora. Revisa los accesos.",
		)
	key = "salary-approval" if doc["type"] == "wage" else "approval"
	for part in parts:
		co = part["co"]
		possible = scope.members[key][co] - {doc["applicant"]} - set(doc.get("freight", {}).get("owners", []))
		_check(
			any(_can_review(u, co) for u in possible),
			f"{COMPANIES[co]} 未指定有效的独立审批人，请检查运营授权",
			f"{COMPANIES[co]}: asigna un aprobador independiente en Accesos de Operaciones",
		)


def _save(doc, action, **changes):
	# Keep the private parent and ownership. Native File checks this field before it can move or
	# unlink bytes. No payment scan or decryption is needed on unrelated file operations.
	if doc.get("freight") and doc.get("proof") and action in ("submitted", "corrected", "back"):
		frappe.db.set_value(
			"File",
			{"name": doc["proof"], "content_hash": doc["proof_hash"], "is_private": 1},
			"attached_to_field",
			"dlp_freight_proof",
			update_modified=False,
		)
	return _persist(
		doc, action, _cycle_key(doc), _status(doc), _reference(doc) if doc.get("ref") else "", **changes
	)


def _persist(doc, action, sheet, status, reference, **changes):
	# Keep the same managed source lifecycle as OA, with independent encrypted snapshots.
	# Legacy import/recognition must never interpret an ERP request as an approved OA payable.
	from .operating_expenses import _save as save_source

	actor = frappe.session.user
	doc.setdefault("history", []).append(dict(action=action, by=actor, time=str(now_datetime()), **changes))
	doc["version"] = len(doc["history"])
	if doc["version"] == 1:
		record = frappe.new_doc(SOURCE)
		record.source_id = doc["id"]
		record.source_system = ORIGIN
		record.applicant = doc["applicant"]
		record.request_date = today()
		record.application_type = {
			"claim": "reimbursement",
			"bu_stock": "unclassified",
			"personal_journal": "unclassified",
		}.get(doc["type"], "payment")
		record.approval_state = "blocked"
		record.source_sheet = sheet
	else:
		record = frappe.get_doc(SOURCE, doc["id"], for_update=True)
		_allow(record.source_system == ORIGIN and int(record.source_version) + 1 == doc["version"])
	codes = [p["co"] for p in doc["parts"]]
	if doc.get("flow") and doc["type"] != "wage":
		codes.extend(v["co"] for v in doc["assigned"].values())
	if doc.get("flow"):
		record.source_sheet = sheet
	record.source_company = "|" + "|".join(dict.fromkeys(codes)) + "|"
	if doc.get("internal_only"):
		# Frappe reapplies the user's default company during insert even after an explicit None.
		record.dont_update_if_missing = (*record.dont_update_if_missing, "company")
	record.company = None if doc.get("internal_only") else COMPANIES[doc["payer"]]
	record.source_status = status
	record.source_version = str(doc["version"])
	record.updated_at = str(now_datetime())
	record.summary = reference
	_check(bool(frappe.conf.encryption_key), "站点加密不可用", "Cifrado del sitio no disponible")
	record.source_json = json.dumps(
		{"origin": ORIGIN, "encrypted": encrypt(json.dumps(doc, ensure_ascii=False))}
	)
	save_source(record)
	return {"id": doc["id"], "version": doc["version"]}


def _status(doc):
	if all(p["status"] == "paid" for p in doc["parts"]):
		return "paid"
	if all(p["status"] == "approved" for p in doc["parts"]):
		return "ready"
	return "review"


def _cycle_key(doc):
	if doc.get("settlements"):
		return "operations:settlement"
	if doc.get("freight"):
		return FREIGHT_SHEET
	if doc.get("orders"):
		return "operations:purchase"
	if doc["type"] == "wage":
		return (doc.get("nature") or "salary") + ":" + doc["cycle"] + ":" + doc["start"]
	return doc["type"]


def _reference(doc):
	return _digest(doc["payer"] + "|" + doc["ref"].strip().casefold())


def _open(row):
	_allow(row.source_system == ORIGIN)
	doc = json.loads(decrypt(json.loads(row.source_json)["encrypted"]))
	_allow(doc["id"] == row.name and str(doc["version"]) == row.source_version)
	return doc


def _record(name, lock=False):
	_check(isinstance(name, str) and re.fullmatch(r"OP-[a-f0-9]{20}", name))
	record = frappe.db.get_value(
		SOURCE,
		name,
		["name", "source_system", "source_version", "source_json"],
		as_dict=True,
		for_update=lock,
	)
	_allow(record)
	return _open(record)


def _payroll_keys(doc):
	key = _cycle_key(doc)
	keys = {key}
	if doc.get("people") and doc.get("region") == "MX":
		# A weekly and a half-month payroll may overlap even if the employee changes BU.
		day, end = _date(doc["start"]), _date(doc["end"])
		while day <= end:
			if doc["cycle"] == "week":
				other, first = "half", day.replace(day=1 if day.day <= 15 else 16)
			else:
				other, first = "week", day - timedelta(days=day.weekday())
			keys.add(f"{key.split(':')[0]}:{other}:{first.isoformat()}")
			day += timedelta(days=1)
	return sorted(keys)


def _unique(doc):
	# Lock the short ERP key range, not the legacy synchronizer's rows. Use current reads
	# even if MariaDB has already opened a consistent snapshot for permissions.
	if not doc.get("ref") and doc["type"] != "wage":
		return
	# Two submissions for the same BU always lock the same directory entry, even with different payers.
	keys = [doc["payer"]] if doc.get("ref") else sorted({p["co"] for p in doc["parts"]})
	if doc.get("people") and not doc.get("ref"):
		# One employee can span companies. Serialize same-region checks even if the BU changes.
		keys = sorted(set(keys) | {UNITS[doc["bu"]][0]})
	for key in keys:
		frappe.db.get_value("Company", COMPANIES[key], "name", for_update=True)
	table = frappe.qb.DocType(SOURCE)
	query = (
		frappe.qb.from_(table)
		.select(table.name)
		.where((table.source_system == ORIGIN) & table.name.like("OP-%") & (table.name != doc["id"]))
	)
	if doc.get("ref"):
		matches = query.where(table.summary == _reference(doc)).for_update().run()
		_check(not matches, "该公司已登记此付款参考号", "Referencia de pago ya registrada en esta empresa")
	else:
		matches = (
			query.select(table.source_system, table.source_version, table.source_json)
			.where(table.source_sheet.isin(_payroll_keys(doc)))
			.for_update()
			.run(as_dict=True)
		)
		requested = {s["bu"] for s in doc["shares"]}
		employees = {p["id"] for p in doc.get("people", [])}
		for row in matches:
			existing = _open(row)
			_check(
				not any(p["id"] in employees for p in existing.get("people", [])),
				"本期已有相同工号的申请，请核对原单",
				"El empleado ya tiene una solicitud para este periodo",
			)
			if _cycle_key(existing) != _cycle_key(doc):
				continue
			for entry in payment.wage_rows(existing):
				unit = entry["bu"]
				_check(
					unit not in requested,
					f"{unit} 本期该款项已申请，请核对原单",
					f"{unit}: ya existe una solicitud de este concepto y periodo. Revisa la original.",
				)


def _contract_hold(doc):
	if doc.get("orders") and _status(doc) == "ready" and frappe.conf.get("procurement_settlement_start"):
		from .procurement_contracts import missing

		return missing([r["name"] for r in doc["orders"]])
	return []


def _visible(doc, scope, view):
	if view == "desk" and _contract_hold(doc):
		return []
	wage = doc["type"] == "wage"
	payer = doc["payer"]
	if scope.user == "Administrator":
		if view == "mine":
			return doc["parts"]
		if not doc.get("flow") and (
			(view == "review" and _status(doc) == "review") or (view == "desk" and _status(doc) == "ready")
		):
			return doc["parts"]
	if view == "mine":
		if doc.get("settlements"):
			if doc["applicant"] != scope.user or doc["bu"] not in scope.grants["settlement"]:
				return []
			return doc["parts"] if payer in _funding(scope, [doc["bu"]]) else []
		allowed = scope.grants["payroll"] if wage else scope.companies
		if doc["applicant"] != scope.user or payer not in allowed:
			return []
		if wage and doc.get("flow"):
			return (
				doc["parts"]
				if all(_payroll_readable(p["co"], doc["region"], allowed) for p in doc["parts"])
				else []
			)
		return doc["parts"] if all(p["co"] in allowed for p in doc["parts"]) else []
	if doc.get("flow"):
		return payment.approval.visible(doc, scope, view)
	if view == "review":
		if doc["applicant"] == scope.user or scope.user in doc.get("freight", {}).get("owners", []):
			return []
		grants = scope.grants["salary-approval" if wage else "approval"]
		return [p for p in doc["parts"] if p["co"] in grants]
	if view == "desk":
		grants = scope.grants["salary-cashier" if wage else "cashier"]
		# A designated cashier for the payer receives only the approved aggregate
		# and allocations in their authorized companies, never unrelated pending requests.
		if payer in grants and _status(doc) != "review":
			return doc["parts"]
	return []


def _can_read_original(row, scope):
	if scope.user == "Administrator":
		return True
	group = "finance" if row.get("category") == "daily" else "salary-finance"
	if row["company"] not in scope.grants[group]:
		return False
	original = _record(row["original"])
	return scope.user in original["assigned"]["finance"]["users"]


def _can_read_receipt(doc, scope, view):
	# Being able to choose a masked account does not grant access to an unredacted bank receipt.
	if not doc.get("settlements") or view != "mine" or scope.user == "Administrator":
		return True
	if "readable_banks" not in scope:
		scope.readable_banks = {(b["co"], b["key"]) for b in _accounts(scope)}
	return (doc["payer"], doc["bank"]) in scope.readable_banks


def _project(doc, scope, view):
	parts = _visible(doc, scope, view)
	if not parts:
		return None
	if view == "review" and doc.get("flow") == "split":
		if scope.user != "Administrator":
			return payment.approval.split_projection(doc, parts)
		parts = doc["parts"]
	visible = {p["co"] for p in parts}
	result = {
		k: v
		for k, v in doc.items()
		if k
		not in (
			"proof",
			"proof_hash",
			"proof_owner",
			"bank",
			"history",
			"assigned",
			"invoices",
			"advance_receipt",
		)
	}
	if doc.get("advance_receipt"):
		result["receipt_file"] = doc["advance_receipt"]["file"]
	if result.get("purchase_voucher") and not frappe.has_permission(
		"Payment Entry", "read", result["purchase_voucher"]
	):
		result.pop("purchase_voucher")
	result["invoices"] = [{"file": r["file"], "stage": r["stage"]} for r in doc.get("invoices", [])]
	if view == "mine" and (blocked := _contract_hold(doc)):
		result["missing_contracts"] = blocked
	if doc.get("flow"):
		result["responsible"] = {
			key: [frappe.get_cached_value("User", u, "full_name") or u for u in v["users"]]
			for key, v in doc["assigned"].items()
		}
	if "freight" in doc:
		bill = doc["freight"]
		result["freight"] = dict(
			currency=bill["currency"],
			mode=bill["mode"],
			historical=bool(bill.get("historical")),
			proof_only=bool(bill.get("retained_support")),
			**{k: bill[k] for k in ("statement_id", "statement_cents", "statement_count") if k in bill},
			lines=[
				{
					k: r.get(k)
					for k in (
						"name",
						"key",
						"revision",
						"carrier",
						"actual",
						"splits",
						"tracking",
						"batch_no",
						"label",
						"estimate",
						"company",
						"statement_method",
					)
				}
				for r in bill["lines"]
			],
		)
		if "source_line" in bill["lines"][0]:
			result["lines"] = [
				[*doc["lines"][r["source_line"]][:3], int(Decimal(r["amount"]) * 100)] for r in bill["lines"]
			]
		if bill["mode"] == "direct" and view == "mine" and not doc.get("proof_return"):
			from .logistics_payables import can_request

			result["freight"]["can_link"] = can_request(scope)
		result.pop("freight_cost", None)
	result["parts"] = parts
	if view == "desk" and doc["type"] == "wage" and scope.user != "Administrator":
		result.pop("people", None)
		result.pop("payroll_note", None)
		if result.pop("sheet_url", None) and doc["nature"] == "salary" and not doc.get("proof"):
			result["needs_wage_proof"] = True
		result["shares"] = [p for p in result.get("shares", []) if p["co"] in scope.grants["salary-cashier"]]
		result["parts"] = [
			{**p, "amounts": []} if p["co"] not in scope.grants["salary-cashier"] else p for p in parts
		]
	if doc.get("settlements"):
		result["settlements"] = [
			dict(r, can_read_invoice=_can_read_original(r, scope)) for r in doc["settlements"]
		]
		if doc.get("proof") and not _can_read_receipt(doc, scope, view):
			result.pop("file", None)
			result["receipt_linked"] = True
	if view == "review":
		if not doc.get("settlements") and not (doc.get("flow") == "finance" and _ordinary(doc)):
			result.pop("bank_label", None)
		for key in ("ref", "paid_on"):
			result.pop(key, None)
	else:
		result["bank"] = doc["bank"]
	result["history"] = [
		_history_item(e, i)
		for i, e in enumerate(doc["history"], 1)
		if (not e.get("co") or e["co"] in visible)
		and (not e.get("companies") or visible.intersection(e["companies"]))
		and (view != "review" or e["action"] != "paid")
	]
	return result


def _history_item(event, revision):
	# Persist standard back/corrected actions so the existing approval notifications still apply.
	item = {k: event[k] for k in ("action", "time", "by", "stage", "bu") if k in event}
	if event.get("proof_change"):
		if event["action"] == "back":
			item.update(action="proof_returned", note=event["note"])
		elif event["action"] == "corrected":
			item.update(action="proof_resubmitted", old_proof=revision)
	return item


def _issued_units(scope):
	from pypika.terms import Criterion

	table = frappe.qb.DocType(SOURCE)
	query = _request_query(table, scope, "mine").where(
		Criterion.any([table.source_sheet.like(kind + ":%") for kind in PAYROLL_TYPES])
	)
	items = []
	for row in query.run(as_dict=True):
		doc = _open(row)
		if _visible(doc, scope, "mine"):
			items.append(
				dict(
					id=doc["id"],
					cycle=doc["cycle"],
					start=doc["start"],
					nature=doc.get("nature") or "salary",
					units=[r["bu"] for r in payment.wage_rows(doc)],
				)
			)
	return items


@frappe.whitelist(methods=["POST"])
def recent_payees(payer: str, cur: str):
	"""Only the applicant's own daily payments. Keep distinct accounts for the same beneficiary."""
	from pypika.enums import Order

	scope = _scope()
	_allow(payer in scope.companies)
	table = frappe.qb.DocType(SOURCE)
	query = _request_query(table, scope, "mine").where(
		(table.company == COMPANIES[payer]) & table.source_sheet.isin(["pay", "claim"])
	)
	choices = {}
	for row in query.orderby(table.modified, order=Order.desc).run(as_dict=True):
		doc = _open(row)
		if (
			doc.get("category") != "daily"
			or doc.get("hours")
			or not doc.get("receive")
			or doc["cur"] != cur
			or doc["payer"] != payer
			or doc.get("flow") == "back"
			or not _visible(doc, scope, "mine")
		):
			continue
		key = (doc["payee"].strip().casefold(), doc["receive"])
		if key not in choices:
			choices[key] = dict(
				payee=doc["payee"], receive=doc["receive"], receive_bank=doc.get("receive_bank", "")
			)
	return list(choices.values())


@frappe.whitelist(methods=["POST"])
def options(freight: int = 0, payroll: int = 0):
	from .bu_directory import _registry, unit_labels

	scope = _scope()
	available = {}
	if payroll and scope.grants["payroll"]:
		available["issued"] = _issued_units(scope)
	if freight:
		available["reviewers"] = [
			co for co in scope.companies if scope.members["approval"][co] - {scope.user}
		]
		available["cashiers"] = [co for co in scope.companies if scope.members["cashier"][co]]
	from .logistics_payables import DIRECT_FEES, can_request, can_view

	if freight and can_request(scope):
		available["freight_types"] = DIRECT_FEES
	if freight:
		available["cash_accounts"] = _cash_accounts(scope)
	return dict(
		companies=COMPANIES,
		units=UNITS,
		amount_policy=payment.approval.preview_policy(),
		logistics=can_view(),
		purchase=frappe.has_permission("Purchase Order", "read"),
		can_configure=scope.user == "Administrator",
		can_manage_requests=scope.user == "Administrator",
		access=list(scope.companies),
		grants=scope.grants,
		**available,
		payroll_units={r: _payroll_units(r, scope.grants["payroll"]) for r in ("CN", "MX")},
		allocation_owners={
			co: [
				frappe.get_cached_value("User", user, "full_name") or user
				for user in sorted(scope.members["allocation-owner"][co])
			]
			for co in scope.companies
		},
		unit_labels=unit_labels(_registry()),
		banks=_accounts(scope, ordinary=True),
		admin=scope.admin,
		today=today(),
		direct_payment=payment.approval.direct_applicant(scope, payment.approval._limit()),
		full_name=frappe.get_cached_value("User", scope.user, "full_name") or scope.user,
	)


@frappe.whitelist(methods=["POST"])
def payables(with_accounts: int = 0):
	from .business_units import settlement_dues

	scope = _scope()
	units = scope.grants["settlement"]
	_allow(units)
	rows = list(settlement_dues(units))
	ids = {r["request"] for r in rows if r["request"]}
	if ids:
		# Only link to a full application that this user can open in My Requests.
		requests_by_id = {
			r.name: r
			for r in frappe.get_all(
				SOURCE,
				filters={
					"name": ["in", list(ids)],
					"source_system": ORIGIN,
					"source_sheet": "operations:settlement",
				},
				fields=["name", "source_status", "applicant", "company"],
			)
		}
		for row in rows:
			request = requests_by_id.get(row["request"])
			if request:
				row["can_open"] = scope.user == "Administrator" or (
					request.applicant == scope.user
					and request.company in _funding(scope, [row["bu"]]).values()
				)
				row["ready"] = request.source_status == "ready"
	if with_accounts:
		open_rows = [
			r for r in rows if r["state"] == "open" or (r.get("can_open") and r["state"] == "pending")
		]
		if not open_rows:
			return dict(rows=rows, banks=[])
		funding = _funding(scope, {r["bu"] for r in open_rows})
		banks = []
		for bank in _accounts(scope, funding=funding):
			eligible = {
				r["bu"]
				for r in open_rows
				if r["cur"] == bank["cur"]
				and r["account"] != bank["key"]
				and _usable(scope, bank, r["bu"])
				and (scope.companies or bank["co"] == UNITS[r["bu"]][0])
			}
			if "preferred" in bank:
				bank["preferred"] = sorted(eligible.intersection(bank["preferred"]))
			if eligible:
				banks.append(bank)
		return dict(rows=rows, banks=banks)
	return rows


@frappe.whitelist(methods=["POST"])
def requests(view: str, offset: int = 0, operation: str = "", all_requests: int = 0):
	scope = _scope()
	_check(view in ("mine", "review", "desk") and offset >= 0)
	_allow(not all_requests or (view == "mine" and scope.user == "Administrator"))
	if operation:
		linked = _record(operation)
		_allow(view == "mine" or _status(linked) == {"review": "review", "desk": "ready"}[view])
		item = _project(linked, scope, view)
		_allow(
			item
			and (
				linked.get("freight")
				or linked.get("settlements")
				or linked["type"] == "wage"
				or (linked.get("flow") and _ordinary(linked))
			)
		)
		return {"items": [item], "next": None}
	from pypika.enums import Order

	table = frappe.qb.DocType(SOURCE)
	q = _request_query(table, scope, view, all_requests)
	if q is None:
		return {"items": [], "next": None}
	items = []
	# Bound the encrypted projection; filtering on the grant is mandatory even after SQL scoping.
	rows = (
		q.orderby(table.modified, order=Order.desc)
		.orderby(table.name)
		.offset(offset)
		.limit(101)
		.run(as_dict=True)
	)
	for row in rows[:100]:
		offset += 1
		projection = _project(_open(row), scope, view)
		if projection and (view != "review" or any(p["status"] == "pending" for p in projection["parts"])):
			items.append(projection)
	return {"items": items, "next": offset if len(rows) > 100 else None}


def _request_query(table, scope, view, all_requests=False):
	from pypika.terms import Criterion

	q = frappe.qb.from_(table).select(
		table.name, table.source_system, table.source_json, table.source_version
	)
	q = q.where((table.source_system == ORIGIN) & table.name.like("OP-%"))
	if view == "mine":
		if not all_requests:
			q = q.where(table.applicant == scope.user)
	elif scope.user == "Administrator":
		q = q.where(table.source_status == ("review" if view == "review" else "ready"))
	elif view == "review":
		cos = set(
			scope.grants["approval"]
			+ scope.grants["salary-approval"]
			+ scope.grants["finance"]
			+ scope.grants["salary-finance"]
		)
		cos.update(scope.grants["payment"] + scope.grants["salary-payment"])
		if scope.countersign:
			cos.update(scope.companies)
		if not cos:
			return None
		q = q.where(
			(table.applicant != scope.user)
			& (table.source_status == "review")
			& (
				Criterion.any([table.source_company.like("%|" + co + "|%") for co in cos])
				| table.company.isin([COMPANIES[c] for c in cos])
				| Criterion.any([table.source_sheet.like(kind + ":%") for kind in PAYROLL_TYPES])
			)
		)
	else:
		cos = set(scope.grants["cashier"] + scope.grants["salary-cashier"])
		if not cos:
			return None
		q = q.where((table.source_status == "ready") & table.company.isin([COMPANIES[c] for c in cos]))
	return q


@frappe.whitelist(methods=["POST"])
def proof(name: str, view: str, index: int = -1, original: str = "", revision: int = 0):
	scope = _scope()
	doc = _record(name)
	_allow(
		_visible(doc, scope, view)
		and (scope.user == "Administrator" or not (view == "review" and doc.get("flow") == "split"))
	)
	if revision:
		_allow(not original and index == -1 and doc.get("freight") and 0 < revision <= len(doc["history"]))
		entry = doc["history"][revision - 1]
		_allow(entry.get("proof_change") and entry["action"] == "corrected")
		doc = entry["previous"]
	if original:
		row = next((r for r in doc.get("settlements", []) if r["original"] == original), None)
		_allow(row and 0 <= index < row["invoice_count"] and _can_read_original(row, scope))
		doc = _record(original)
	if index == -2:
		_allow(not original and not revision and doc.get("personal_advance") and doc.get("advance_receipt"))
		file = payment.receipt_file(doc)
	elif index >= 0:
		file = payment.invoice_file(doc, index)
	else:
		_allow(doc.get("proof") and _can_read_receipt(doc, scope, view))
		file = _stored_proof(doc)
	# Some valid PDFs also decode as text. A payment proof must round-trip as its original bytes.
	content = file.get_content(encodings=())
	_allow(isinstance(content, bytes))
	filename = doc["file"] if index < 0 and doc.get("freight") else file.file_name
	return dict(name=filename, content=base64.b64encode(content).decode())


def _draft_allowed(form, scope, *, saving=False):
	if form["category"] == "daily":
		return form["payer"] in scope.companies and UNITS.get(form.get("bu"), ("",))[0] in scope.companies
	grants = scope.grants["payroll"]
	region = form["region"]
	if form["payer"] not in grants or not any(co[:2] == region for co in grants):
		return False
	units = [r["bu"] for r in form.get("rows", [])] + [
		s["bu"] for p in form.get("people", []) for s in p["splits"]
	]
	if saving:
		eligible = _payroll_units(region, grants)
		return form["payer"][:2] == region and all(not b or b in eligible for b in units)
	return all(not b or (b in UNITS and _payroll_readable(UNITS[b][0], region, grants)) for b in units)


def _draft(scope, key, version=None):
	_check(isinstance(key, str) and re.fullmatch(r"OD-[a-f0-9]{20}", key))
	row = frappe.db.get_value(
		SOURCE,
		{
			"name": key,
			"source_system": ORIGIN,
			"applicant": scope.user,
			"source_status": "draft",
			"source_sheet": "operations:draft",
		},
		["name", "source_system", "source_version", "source_json"],
		as_dict=True,
		for_update=version is not None,
	)
	_check(
		row,
		"草稿已提交或不可用，请查看我的申请",
		"Borrador enviado o no disponible. Consulta Mis solicitudes.",
	)
	doc = _open(row)
	_allow(doc["applicant"] == scope.user and _draft_allowed(doc["form"], scope))
	_check(
		version is None or version == doc["version"],
		"草稿已更新，请重新打开",
		"El borrador cambió. Vuelve a abrirlo",
	)
	return doc


@frappe.whitelist(methods=["POST"])
def save_draft(form: dict | str, key: str = "", version: int = 0):
	"""Store incomplete input, never approvals, reservations, imported workbooks or totals to post."""
	scope = _scope()
	form = frappe.parse_json(form) if isinstance(form, str) else form
	_check(isinstance(form, dict))
	wage = form.get("type") == "wage"
	_check(
		(wage and form.get("category") == "wage")
		or (form.get("type") in ("pay", "claim") and form.get("category") == "daily")
	)
	keys = "type category payer bank date proof file attachments".split()
	keys += (
		"nature region start end cycle people rows payroll_note sheet_url"
		if wage
		else "bu cur payee receive receive_bank from_history staff_bank month defaultFee lines matrix"
	).split()
	values = {k: form[k] for k in keys if k in form}
	if wage:
		_check(values.get("nature") in PAYROLL_TYPES and values.get("region") in ("CN", "MX"))
		values.update(_period(values["region"], values.get("cycle"), values.get("start")))
		_check(isinstance(values.get("rows"), list) and isinstance(values.get("people", []), list))
	else:
		_check(isinstance(values.get("matrix"), list) and isinstance(values.get("lines"), list))
	_allow(_draft_allowed(values, scope, saving=True))
	if key:
		doc = _draft(scope, key, version)
		_check(doc["form"]["category"] == values["category"])
	else:
		doc = dict(id="OD-" + frappe.generate_hash(length=20), applicant=scope.user, parts=[])
	doc.update(type=values["type"], payer=values["payer"], form=values)
	return _persist(doc, "save", "operations:draft", "draft", "")


@frappe.whitelist(methods=["POST"])
def drafts(category: str, key: str = ""):
	scope = _scope()
	_check(category in ("daily", "wage"))
	if key:
		doc = _draft(scope, key)
		_check(doc["form"]["category"] == category)
		return dict(id=key, version=doc["version"], form=doc["form"])
	rows = frappe.get_all(
		SOURCE,
		filters={
			"source_system": ORIGIN,
			"applicant": scope.user,
			"source_status": "draft",
			"source_sheet": "operations:draft",
		},
		order_by="modified desc",
		fields=["name", "source_system", "source_version", "source_json", "modified"],
	)
	items = []
	for row in rows:
		form = _open(row)["form"]
		if form["category"] == category and _draft_allowed(form, scope):
			items.append(
				dict(
					id=row.name,
					type=form["type"],
					payer=form["payer"],
					date=form.get("date"),
					start=form.get("start"),
					nature=form.get("nature"),
					payee=form.get("payee"),
					modified=str(row.modified)[:16],
				)
			)
	return items


@frappe.whitelist(methods=["POST"])
def submit(data: dict | str, token: str):
	data = frappe.parse_json(data) if isinstance(data, str) else data
	scope = _scope()
	_check(re.fullmatch(r"[a-f0-9]{32}", token))
	key = "OP-" + _digest(scope.user + ":" + token)[:20]
	_check(
		not frappe.db.exists(SOURCE, key), "已提交，请查看我的申请", "Ya se envió. Consulta Mis solicitudes."
	)
	draft = None
	if data.get("draft_id"):
		_check(type(data.get("draft_version")) is int)
		draft = _draft(scope, data["draft_id"], data["draft_version"])
	doc = _build(data, scope)
	doc["id"] = key
	payment.prepare(doc, data, scope)
	if draft:
		_check(doc["category"] == draft["form"]["category"])
		del draft["form"]
		_persist(draft, "submitted", "operations:draft", "submitted", "", operation=key)
	if doc.get("freight") and "accounts" in data["freight"]:
		from .logistics_payables import split_by_account

		orders = split_by_account(doc, scope, data["freight"]["accounts"])
		ids = [_save(order, "submitted")["id"] for order in orders]
		return dict(id=ids[0], ids=ids, version=1)
	return _save(doc, "submitted")


def _correct(doc, scope, data):
	_allow(_visible(doc, scope, "mine"))
	back = [p for p in doc["parts"] if p["status"] == "back"]
	_check(back)
	if doc["type"] == "wage":
		co = _string(data.get("co"))
		part = next((p for p in back if p["co"] == co), None)
		_check(part)
		temp = {"payer": doc["payer"]}
		_salary({"rows": data.get("rows"), "start": doc["start"], "cycle": doc["cycle"]}, scope, temp)
		_check(len(temp["parts"]) == 1 and temp["parts"][0]["co"] == co)
		_route(doc, scope, [part])
		previous = part.copy()
		part.clear()
		part.update(temp["parts"][0])
	else:
		if doc.get("freight") and not data.get("proof"):
			_check(_proof(doc["proof"], owner=scope.user).content_hash == doc["proof_hash"])
			data = {**data, "proof": doc["proof"]}
		revised = _build({**data, "type": doc["type"]}, scope)
		if "freight" in doc or "freight" in data:
			from .logistics_payables import bind_payment

			_check("freight" in doc and "freight" in data)
			bind_payment(revised, data["freight"], previous=doc)
		_route(revised, scope, revised["parts"])
		previous = {k: v for k, v in doc.items() if k != "history"}
		doc.update(revised)
		co = doc["parts"][0]["co"]
	return _save(doc, "corrected", co=co, previous=previous)


@frappe.whitelist(methods=["POST"])
def decide(name: str, version: int, action: str, data: dict | str):
	data = frappe.parse_json(data) if isinstance(data, str) else data
	_check(isinstance(data, dict))
	scope = _scope()
	if action in ("invoice", "correct") and frappe.db.get_value(SOURCE, name, "source_sheet") in (
		"pay",
		"claim",
	):
		# Match submit's lock order before locking a single request for revision.
		payment.lock_expenses()
	doc = _record(name, lock=True)
	_check(doc["version"] == version, "单据已变化，请刷新", "La solicitud cambió. Actualiza la página.")
	if action == "resubmit_proof":
		from .logistics_payables import resubmit_proof

		_allow(
			not data
			and doc.get("proof_return")
			and doc.get("flow") == "back"
			and doc.get("freight")
			and doc.get("proof")
			and _visible(doc, scope, "mine")
			and all(p["status"] == "back" for p in doc["parts"])
		)
		return resubmit_proof(doc, scope)
	_allow(not doc.get("proof_return"))
	if action == "invoice":
		return payment.upload(doc, scope, data)
	if action == "wage_proof":
		_allow(
			doc["type"] == "wage"
			and doc.get("nature") == "salary"
			and doc.get("sheet_url")
			and not doc.get("proof")
			and doc.get("flow") != "paid"
			and data.get("view") in ("mine", "desk")
			and _visible(doc, scope, data["view"])
		)
		payment.wage_proof(doc, scope, data["file"])
		return _save(doc, "wage_proof", stage=doc["flow"])
	if action == "annotate":
		_allow(scope.user == "Administrator" and _status(doc) == "paid")
		previous = doc.get("payment_note", "")
		doc["payment_note"] = _string(data.get("note"), 500, optional=True)
		return _save(doc, "annotated", previous_note=previous)
	if doc.get("flow"):
		if action == "correct":
			return payment.correct(doc, scope, data)
		if action != "paid":
			return payment.approval.decide(doc, scope, action, data)
	if action == "correct":
		_check(data.get("proof") or doc.get("proof"))
		return _correct(doc, scope, data)
	if action == "paid":
		_allow(_visible(doc, scope, "desk") and _status(doc) == "ready")
		bank = doc["bank"] or _string(data.get("bank"))
		if bank.startswith("private-") or doc["payer"] == "HK001":
			_allow(doc["bank"] == bank and (not data.get("bank") or data["bank"] == bank))
			_allow(bank.startswith("private-") == bool(doc.get("personal_advance")))
		doc["bank_label"] = _bank(
			scope,
			doc["payer"],
			doc["cur"],
			bank,
			unit=doc.get("bu"),
			freight=bool(doc.get("freight") or doc.get("hours")),
			ordinary=_ordinary(doc),
		)
		doc["bank"] = bank
		doc["ref"] = _string(data.get("ref"), 80)
		doc["paid_on"] = _date(data.get("paid_on")).isoformat()
		_check(doc["paid_on"] <= today(), "实付日不能晚于今天", "La fecha de pago no puede ser futura")
		_check(
			data.get("amount") == sum(p["sum"] for p in doc["parts"]),
			"实付总额不一致",
			"El importe no coincide con el total aprobado",
		)
		if doc.get("settlements"):
			_check(
				not data.get("bank") or data["bank"] == bank,
				"请使用审批通过的付款账户",
				"Usa la cuenta autorizada",
			)
			if data.get("receipt"):
				file = _proof(data["receipt"], owner=scope.user)
				file.check_permission("read")
				doc.update(
					proof=file.name, file=file.file_name, proof_hash=file.content_hash, proof_owner=scope.user
				)
		else:
			if doc.get("personal_advance"):
				payment.advance_receipt(doc, scope, data.get("receipt"))
			payment.check_bank(doc)
		if doc.get("orders"):
			from .operation_orders import verify

			verify(doc)
		_unique(doc)
		if doc.get("orders") and frappe.conf.get("procurement_settlement_start"):
			from .procurement_disbursement import register

			receipt = _purchase_receipt(doc, data["receipt"], scope) if data.get("receipt") else None
			register(doc)
			if receipt:
				_allow(doc.get("purchase_voucher"))
				receipt.create_attachment_copy("Payment Entry", doc["purchase_voucher"])
		if doc.get("flow"):
			doc["flow"] = "paid"
			if doc.get("settlements"):
				payment.settle(doc, "paid")
			else:
				payment.allocate(doc)
			frappe.local.operation_principal = None
		for p in doc["parts"]:
			p.update(status="paid")
		return _save(doc, "paid")

	_check(action in ("approved", "back"))
	target = _string(data.get("co"))
	parts = [
		p
		for p in _visible(doc, scope, "review")
		if p["status"] == "pending" and (p["co"] == target or (target == "all" and action == "approved"))
	]
	_allow(parts)
	note = _string(data.get("note")) if action == "back" else ""
	for part in parts:
		part.update(status=action, note=note, reviewer=scope.user)
	return _save(doc, action, companies=[p["co"] for p in parts], note=note)


@frappe.whitelist(methods=["POST"])
def groups(co: str):
	scope = _scope()
	_allow(scope.admin and co in scope.companies)
	members = _members()
	keys = _group_keys(co)
	users = sorted({user for k in keys for user in members[k][co]})
	names = (
		{
			r.name: r.full_name
			for r in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "full_name"])
		}
		if users
		else {}
	)
	return {
		k: dict(
			name=_group(co, k),
			users=sorted(members[k][co]),
			labels=[names.get(user) or user for user in sorted(members[k][co])],
			exists=bool(frappe.db.exists("User Group", _group(co, k))),
		)
		for k in keys
	}


@frappe.whitelist(methods=["POST"])
def create_group(co: str, action: str, user: str):
	scope = _scope()
	_allow(scope.admin and co in scope.companies and action in _group_keys(co))
	_allow(frappe.has_permission("User Group", "create", throw=False))
	_check(
		frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"})
		and (
			_can_review(user, co)
			or (action.startswith("settle-") and action[7:] in _bound_reader_units(user))
		),
		"用户不可用或无此公司权限",
		"El usuario no está activo o no tiene acceso a la empresa",
	)
	if action in PAYMENT_GROUPS.get(co, ()):
		_allow(scope.user == "Administrator")
	elif not action.startswith("settle-") and action not in (
		"allocation-owner",
		"approval",
		"salary-approval",
		"payment",
		"salary-payment",
	):
		_check(
			user == "Administrator" or FINANCE.intersection(frappe.get_roles(user)),
			"请指定有财务权限的用户",
			"Selecciona un usuario de Finanzas",
		)
	name = _group(co, action)
	_check(
		not frappe.db.exists("User Group", name),
		"已有授权组，请刷新",
		"El grupo ya existe. Actualiza la página.",
	)
	group = frappe.new_doc("User Group")
	group.append("user_group_members", {"user": user})
	group.insert(set_name=name)
	return name
