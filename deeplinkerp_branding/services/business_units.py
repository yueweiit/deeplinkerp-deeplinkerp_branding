"""Management subledger: never submits a GL voucher, stock entry, payment order or bank instruction."""

import base64
import re
from collections import defaultdict

import frappe
from frappe.utils import today

from .bu_directory import FIELDS, REGISTRY, access
from .bu_gastos import source
from .operations import (
	ORIGIN,
	SOURCE,
	UNITS,
	_allow,
	_check,
	_date,
	_digest,
	_open,
	_persist,
	_positive,
	_proof,
	_string,
)

TYPES = ("service", "share", "advance", "goods")
BILLS = ("water", "power", "rent", "utilities")


def _co(unit, s):
	_check(unit in UNITS, "请确认业务单元主体", "Confirma la entidad de la unidad")
	code = UNITS[unit][0]
	_allow(code in s.companies)
	return code


def _files(ids, owner):
	_check(isinstance(ids, list) and len(ids) <= 10)
	files = []
	for name in dict.fromkeys(ids):
		doc = _proof(name, owner=owner)
		files.append(dict(id=doc.name, name=doc.file_name, hash=doc.content_hash))
	return files


def _part(co):
	return dict(co=co, amount=0, flows=[], pending=None, paid=0)


def _trade(d, data, s):
	_check(_string(data.get("b")) in UNITS)
	co = "" if d.get("internal_only") else _co(data["b"], s)
	_check(data["b"] != d["a"] and data.get("kind") in TYPES)
	q = _positive(data.get("q"), 99999999)
	p = _positive(data.get("p"))
	cost = _positive(data.get("cost")) if data["kind"] == "goods" else 0
	d.update(
		b=data["b"],
		kind=data["kind"],
		q=q,
		p=p,
		cost=cost,
		total=_positive(q * p),
		files=_files(data.get("files", []), s.user),
		parts=[{**_part(co), "amount": q * p}],
	)
	_check(cost * q <= 99999999999)


def _split(d, data, s):
	rows = data.get("rows")
	_check(isinstance(rows, list) and 0 < len(rows) <= 200)
	oa = source(d["ref"], s) if data.get("oa") is True else None
	total = _positive(data.get("total"))
	if oa:
		_check(
			oa["approved"]
			and oa["stamp"] == data.get("stamp")
			and oa["cur"] == d["cur"]
			and oa["total"] == total
			and oa["declared"] in (None, total),
			"请复核审批状态、原单版本和金额",
			"Revisa el estado, la versión y el importe originales",
		)
	else:
		_check(
			not re.fullmatch(r"\d{15,32}", d["ref"]),
			"钉钉审批号请从原单导入",
			"Usa la importación para folios de DingTalk",
		)
	d.update(
		rows=[],
		oa=oa,
		total=total,
		files=_files(data.get("files", []), s.user),
		payment=_string(data.get("payment"), 100),
	)
	totals, groups, seen = defaultdict(int), {}, set()
	for row in rows:
		_check(isinstance(row, dict))
		unit = _string(row.get("unit"))
		_check(unit in UNITS)
		co = _string(row.get("co")) if d.get("by_unit") else _co(unit, s)
		_allow(co in s.companies)
		idx = row.get("idx") if oa else len(d["rows"])
		proofs = row.get("proofs", [])
		_check(
			isinstance(proofs, list)
			and all(oa and type(j) is int and 0 <= j < len(oa["proofs"]) for j in proofs)
		)
		if oa:
			_check(type(idx) is int and 0 <= idx < len(oa["rows"]) and (idx, unit) not in seen)
			line = oa["rows"][idx]
			_check(line["co"] == co, "承担主体与原单不一致", "La empresa no corresponde al origen")
			seen.add((idx, unit))
		kind = row.get("kind")
		_check(kind in (*BILLS, "other"))
		files = _files(row.get("files", []), s.user)
		_check(files or proofs or kind in BILLS, "一般费用每行需附凭证", "Falta un comprobante de la partida")
		amount = _positive(row.get("amount"))
		totals[idx] += amount
		groups.setdefault(co, _part(co))["amount"] += amount
		d["rows"].append(
			dict(
				idx=idx,
				unit=unit,
				co=co,
				note=_string(row.get("note"), 500),
				kind=kind,
				amount=amount,
				files=files,
				proofs=proofs,
			)
		)
	_check(
		sum(totals.values()) == total
		and (not oa or all(totals[i] == r["amount"] for i, r in enumerate(oa["rows"]))),
		"分摊金额与原单不符",
		"El prorrateo no coincide con el original",
	)
	d["parts"] = list(groups.values())
	for part in d["parts"]:
		if part["co"] == d["payer"]:
			part["paid"] = part["amount"]  # own share, not an intercompany payment
			part["local"] = True


def _internal_scope(s):
	from frappe.permissions import get_user_permissions

	return s.finance and not get_user_permissions(s.user).get("Company")


def service_reviewer():
	from .operation_approval import _active, _limit
	from .operations import FINANCE

	user = _limit().get("reviewer")
	if (
		user
		and _active(user)
		and _internal_scope(frappe._dict(user=user, finance=FINANCE.intersection(frappe.get_roles(user))))
	):
		return user


def can_review_service(doc, user):
	if user != doc["applicant"]:
		return True
	if not (
		doc.get("service_request")
		and doc.get("internal_only")
		and doc.get("kind") == "service"
		and doc.get("type") == "trade"
		and doc.get("state") == "review"
		and user == service_reviewer()
	):
		return False
	return frappe.db.get_global("dlp_internal_service_self_reviewer") == user


def _authorized(doc, s):
	if doc.get("operation") and doc.get("category") == "wage":
		if doc["payer"] not in s.grants["salary-finance"] and doc["payer"] not in s.grants["payroll"]:
			return False
	if doc.get("internal_only"):
		return _internal_scope(s)
	return (
		s.finance
		and doc["payer"] in s.companies
		and all((UNITS[p["unit"]][0] if p.get("unit") else p["co"]) in s.companies for p in doc["parts"])
	)


def _read(name, lock=False):
	_check(re.fullmatch(r"BU-[a-f0-9]{20}", name) and name != REGISTRY)
	row = frappe.db.get_value(SOURCE, name, FIELDS, as_dict=True, for_update=lock)
	_allow(row)
	return _open(row)


def _load(name, s, lock=False):
	doc = _read(name, lock)
	_allow(_authorized(doc, s))
	return doc


def _save(doc, event, **values):
	return _persist(doc, event, "bu:" + doc["type"], "bu:" + doc["state"], _digest(doc["ref"]), **values)


def _fresh(doc, version):
	_check(doc["version"] == version, "记录已更新，请刷新后重试", "La operación cambió. Actualiza la página.")


@frappe.whitelist(methods=["POST"])
def submit(data: dict | str):
	data = frappe.parse_json(data) if isinstance(data, str) else data
	_check(isinstance(data, dict))
	s = access()
	_allow(s.finance)
	t = data.get("type")
	_check(t in ("allocation", "trade") and data.get("cur") in ("MXN", "CNY", "USD"))
	ref = _string(data.get("ref"))
	_check(
		not re.fullmatch(r"OP-[a-f0-9]{20}", ref, re.I),
		"付款申请在出纳登记时自动分摊",
		"El pago se distribuye al registrarlo en tesorería",
	)
	_check(
		not ref.upper().startswith("BSM-"),
		"BU 库存交接自动记账，无需重填",
		"Los traspasos de inventario se registran automáticamente",
	)
	if re.fullmatch(r"(?:PR|DLP-SR)-[a-f0-9]{28}", ref, re.I):
		from .procurement_internal_service import check_manual_reference

		check_manual_reference(ref)
	key = t + "|" + " ".join(ref.casefold().split())
	name = "BU-" + _digest(key)[:20]
	d = dict(
		id=name,
		ref=ref,
		type=t,
		cur=data["cur"],
		a=_string(data.get("a")),
		date=_date(data.get("date")).isoformat(),
		note=_string(data.get("note"), 500),
		applicant=s.user,
		state="review",
	)
	_check(d["a"] in UNITS)
	if data.get("by_unit") is True:
		d["by_unit"] = True
		if t == "trade":
			_allow(_internal_scope(s))
			d.update(payer="", internal_only=True)
		else:
			d["payer"] = _string(data.get("payer"))
			_allow(d["payer"] in s.companies)
	else:
		d["payer"] = _co(d["a"], s)
	if t == "allocation":
		_split(d, data, s)
	else:
		_trade(d, data, s)
	if data.get("id"):
		_check(name == data["id"], "更正时不能更换原单", "No puedes cambiar la referencia")
		old = _load(name, s, True)
		_check(old.get("kind") != "agency")
		_fresh(old, data.get("version"))
		_allow(
			old["applicant"] == s.user
			and old["state"] == "returned"
			and bool(old.get("by_unit")) == bool(d.get("by_unit"))
		)
		d.update(history=old.pop("history"), version=old["version"])
		return _save(d, "resubmit", previous=old)
	_check(not frappe.db.exists(SOURCE, name), "原单已经登记", "Este folio ya está registrado")
	return _save(d, "submit")


@frappe.whitelist(methods=["POST"])
def act(name: str, version: int, action: str, co: str = "", ref: str = "", amount: int = 0, unit: str = ""):
	s = access()
	doc = _load(name, s, True)
	_fresh(doc, version)
	agency = doc.get("kind") == "agency"
	if agency and (doc["state"] == "review" or doc.get("change")):
		from .agency_settlement import review

		return review(doc, s.user, action, ref)
	if agency and action in ("register", "receive"):
		from .agency_settlement import require_current

		require_current(doc["agency"])
	if doc["state"] == "review":
		_allow(can_review_service(doc, s.user))
		_check(action in ("return", "accept"))
		doc["state"] = "posted" if action == "accept" else "returned"
		doc["reason"] = _string(ref, 200) if action == "return" else ""
		if doc.get("service_request"):
			from .procurement_internal_service import reviewed

			reviewed(doc)
		if action == "accept" and doc.get("oa"):
			_check(
				source(doc["ref"], s) == doc["oa"],
				"原单发生变动，请退回",
				"Devuelve la solicitud: cambió el origen",
			)
		return _save(doc, action, note=doc["reason"])
	_check(doc["state"] == "posted")
	_check(
		not doc.get("return_pending"), "退货待确认，暂不能结算", "Devolución pendiente; no se puede liquidar"
	)
	part = next(
		(p for p in doc["parts"] if p["co"] == co and p.get("unit", "") == unit and not p.get("local")), None
	)
	_check(part and part["amount"] != part["paid"])
	_check(
		not part.get("request"),
		"已发起付款申请，请按原申请办理",
		"Hay una solicitud en curso. Usa la solicitud original.",
	)
	target = dict(unit=unit) if unit else dict(co=co)
	due = part["amount"] - part["paid"]
	flow = part["pending"]
	if action == "register":
		_check(not flow)
		ref = _string(ref, 100)
		_check_reference(part, ref)
		flow = dict(
			ref=ref, amount=_positive(amount, abs(due)) * (1 if due > 0 else -1), by=s.user, date=today()
		)
		if unit or co != doc["payer"]:
			part["pending"] = flow
			return _save(doc, action, ref=ref, amount=amount, **target)
	else:
		_check(flow and action in ("receive", "decline"))
		_allow(s.user != flow["by"])
		part["pending"] = None
		if action == "decline":
			return _save(doc, action, note=_string(ref, 200), flow=flow, **target)
	flow.update(confirmed=s.user, confirmed_date=today())
	part["paid"] += flow["amount"]
	part["flows"].append(flow)
	return _save(doc, action, ref=flow["ref"], amount=flow["amount"], **target)


def public_record(doc):
	if doc.get("service_request") and doc["state"] == "review":
		doc["can_review_service"] = can_review_service(doc, frappe.session.user)
	doc["history"] = [{k: v for k, v in h.items() if k != "previous"} for h in doc["history"]]
	return doc


def documents(s, page=None, posted=False, section="", company=""):
	if not s.finance:
		return
	filters = {
		"source_system": ORIGIN,
		"source_sheet": ["in", ["bu:trade", "bu:allocation"]],
		"company": ["in", list(s.companies.values())],
	}
	if _internal_scope(s):
		filters.pop("company")
	if section in ("trade", "allocation"):
		filters["source_sheet"] = "bu:" + section
	if posted:
		filters["source_status"] = "bu:posted"
	shown = 0
	for doc in _records(filters):
		if not _authorized(doc, s):
			continue
		if company and company != doc["payer"] and not any(p["co"] == company for p in doc["parts"]):
			continue
		shown += 1
		if page is not None and shown <= page * 50:
			continue
		yield public_record(doc)
		if page is not None and shown == (page + 1) * 50:
			return


def _records(filters):
	offset = 0
	while True:
		rows = frappe.get_all(
			SOURCE,
			filters=filters,
			fields=FIELDS,
			order_by="modified desc, name",
			limit_start=offset,
			limit_page_length=100,
		)
		for row in rows:
			yield _open(row)
		if len(rows) < 100:
			return
		offset += len(rows)


def _check_reference(part, ref):
	_check(
		not any(ref.casefold() == p["ref"].casefold() for p in part["flows"]),
		"结算凭据重复",
		"Comprobante duplicado",
	)


def _settlement_part(doc, unit):
	_allow(doc.get("operation") and doc.get("category") in ("wage", "daily") and doc["state"] == "posted")
	part = next((p for p in doc["parts"] if p.get("unit") == unit and not p["local"]), None)
	_allow(part)
	return part


def _settlement_original(doc):
	from .operations import _record

	original = _record(doc["operation"])
	_allow(
		original.get("allocation") == doc["id"]
		and original["flow"] == "paid"
		and original["category"] == doc["category"]
	)
	return original


def _settlement_due(doc, part, original):
	# Only disclose the selected BU's expense types, never the original employee or bill details.
	items = []
	period = doc["note"]
	if doc["category"] == "daily":
		period = original.get("period") or original["date"][:7]
		items = list(
			dict.fromkeys(
				r["expense_type"]
				for r in doc["rows"]
				if not r["co"] and r["unit"] == part["unit"] and "expense_type" in r
			)
		)
		if not items:
			items = list(dict.fromkeys(r[0] for r in original["lines"]))
	return dict(
		source=doc["id"],
		original=doc["operation"],
		period=period,
		nature=doc["nature"],
		category=doc["category"],
		expense_types=items,
		bu=part["unit"],
		to=doc["a"],
		cur=doc["cur"],
		company=doc["payer"],
		account=original["bank"],
		account_label=original["bank_label"],
		invoice_count=len(original.get("invoices", [])),
		amount=part["amount"],
		sum=part["amount"] - part["paid"],
	)


def settlement_dues(units):
	for doc in _records(dict(source_system=ORIGIN, source_status="bu:posted", source_sheet="bu:allocation")):
		if not doc.get("operation") or doc.get("category") not in ("wage", "daily"):
			continue
		visible = [part for part in doc["parts"] if part.get("unit") in units and not part["local"]]
		if not visible:
			continue
		original = _settlement_original(doc)
		for part in visible:
			line = _settlement_due(doc, part, original)
			latest = part["flows"][-1] if part["flows"] else {}
			line.update(
				request=part.get("request") or latest.get("request", ""),
				state="paid"
				if not line["sum"]
				else "pending"
				if part["pending"] or part.get("request")
				else "open",
			)
			yield line


@frappe.whitelist(methods=["POST"])
def records(page: int = 0, section: str = "", company: str = "", service_trade: str = ""):
	_check(page >= 0 and section in ("", "trade", "allocation", "settle"))
	scope = access()
	if service_trade:
		_allow(section == "trade")
		doc = _load(service_trade, scope)
		_allow(doc.get("service_request") and doc.get("internal_only") and doc["type"] == "trade")
		return [public_record(doc)]
	if section == "settle":
		from itertools import chain, islice

		from .bu_order_books import settlement_rows

		rows = chain(settlement_rows(scope, company), documents(scope, posted=True, company=company))
		return list(islice(rows, page * 50, (page + 1) * 50))
	return list(documents(scope, page, section=section, company=company))


@frappe.whitelist(methods=["POST"])
def attachment(name: str, file_id: str):
	doc = _load(name, access())
	for row in [doc, *doc.get("rows", [])]:
		for f in row.get("files", []):
			if f["id"] == file_id:
				item = _proof(file_id, owner=doc["applicant"])
				_allow(item.content_hash == f["hash"])
				return dict(name=f["name"], content=base64.b64encode(item.get_content()).decode("ascii"))
	_allow(False)
