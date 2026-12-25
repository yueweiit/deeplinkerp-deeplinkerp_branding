"""Read-only amounts and their source entries share one posting rule, in integer cents."""

from collections import defaultdict

import frappe

from . import bu_gastos, bu_order_books, bu_stock
from .bu_directory import FINANCE_UNITS, access
from .business_units import _internal_scope, _load, documents, public_record
from .operations import _allow, _check

FIELDS = ("income", "expense", "profit", "inventory", "ar", "ap", "bank", "inner")
PAGE = 30


@frappe.whitelist(methods=["POST"])
def balances(cur: str):
	return totals(_posted(cur, access()), cur)


@frappe.whitelist(methods=["POST"])
def breakdown(cur: str, unit: str, field: str, page: int = 0):
	scope = access()
	_check(field in FIELDS and page >= 0)
	_allow(unit == "group" or unit in FINANCE_UNITS)
	start = page * PAGE
	count = total = 0
	rows = []
	visible = unit == "group" or FINANCE_UNITS[unit][0] in scope.companies
	for doc in _posted(cur, scope):
		if doc["cur"] != cur:
			continue
		for target, values, line, co in _entries(doc):
			if target == unit:
				visible = True
			if target != unit or field not in values:
				continue
			amount = values[field]
			if start <= count < start + PAGE:
				source = doc["rows"][line] if line is not None else doc
				payroll = doc.get("category") == "wage"
				kind = doc.get("nature", "salary") if payroll else doc.get("kind", "allocation")
				rows.append(
					dict(
						id=doc["id"],
						ref=doc["ref"],
						date=doc["date"],
						version=doc["version"],
						kind=kind,
						note=source["note"],
						oa=bool(doc.get("oa")),
						unit=(doc["b"] if target == doc["a"] else doc["a"])
						if doc.get("stock_lines")
						else doc["a"]
						if field == "ap" and doc.get("operation") and not co
						else source.get("unit"),
						payer=doc["payer"],
						co=co,
						line=line,
						amount=amount,
					)
				)
			total += amount
			count += 1
	_allow(visible)
	return dict(total=total, count=count, rows=rows, page=page, more=count > start + PAGE)


@frappe.whitelist(methods=["POST"])
def detail(name: str, version: int):
	doc = _document(name)
	_check(
		doc["version"] == version, "结算已更新，请刷新余额", "La liquidación cambió. Actualiza los saldos."
	)
	return public_record(doc)


@frappe.whitelist(methods=["POST"])
def original(name: str):
	scope = access()
	return bu_gastos.links(_document(name, scope), scope)


@frappe.whitelist(methods=["POST"])
def proof(name: str, index: int):
	scope = access()
	return bu_gastos.voucher(_document(name, scope), scope, index)


def _document(name, scope=None):
	scope = scope or access()
	if name.startswith("BSM-"):
		_allow(_internal_scope(scope))
		from .bu_directory import FIELDS
		from .operations import ORIGIN, SOURCE, _open

		row = frappe.db.get_value(
			SOURCE,
			{"name": name, "source_system": ORIGIN, "source_status": "stock:posted"},
			FIELDS,
			as_dict=True,
		)
		_allow(row)
		return _stock_doc(_open(row))
	doc = _load(name, scope)
	_allow(doc["state"] == "posted")
	return doc


def _posted(cur, scope):
	_allow(scope.finance)
	_check(cur in ("MXN", "CNY", "USD", "EUR"))
	from itertools import chain

	return chain(documents(scope, posted=True), bu_order_books.postings(scope, cur), _stock_docs(scope, cur))


def _stock_docs(scope, cur):
	if _internal_scope(scope):
		for move in bu_stock._records(["like", "bu:stock|%"], "stock:posted"):
			# Accepted transfers already have a trade for settlement. Never count them twice.
			if (
				move["kind"] != "relocate"
				and move.get("cur") == cur
				and (not move["target"] or move.get("original"))
			):
				yield _stock_doc(move)


def _stock_doc(move):
	_allow(move.get("cur") and (not move["target"] or move.get("original")))
	lines = move["lines"]
	return dict(
		move,
		a=move["unit"],
		b=move["target"] or move["unit"],
		payer="",
		stock_lines=lines,
		date=move.get("posted_on", move["date"]),
		ref=move["id"],
		note=move["ref"] or lines[0]["label"],
		total=sum(l["amount"] for l in lines),
		cost_total=sum(l["cost"] for l in lines),
	)


def _stock_entries(d):
	if d["kind"] == "relocate":
		return
	sign = -1 if d.get("original") else 1
	total, cost = sign * d["total"], sign * d["cost_total"]
	if d["kind"] == "transfer":
		# Physical return: the original trade already nets the open balance, including any refund due.
		yield d["a"], dict(inventory=total), None, ""
		yield d["b"], dict(income=total, expense=cost, inventory=-cost), None, ""
		return
	for target, amount in ((d["a"], cost), ("group", sign * sum(l["basis"] for l in d["lines"]))):
		if d["kind"] in ("opening", "in"):
			values = dict(inventory=amount)
		else:
			values = dict(inventory=-amount, expense=amount)
			if d["kind"] == "sale":
				values["income"] = total
		yield target, values, None, ""


def totals(docs, cur):
	rows = defaultdict(lambda: dict.fromkeys(FIELDS, 0))
	for d in docs:
		if d["cur"] != cur or d["state"] != "posted":
			continue
		for target, values, _, _ in _entries(d):
			row = rows[target]
			for field, amount in values.items():
				row[field] += amount
	return dict(rows)


def _entries(doc):
	entries = {"allocation": _allocation, "bu_stock": _stock_entries, "trade": _trade}[doc["type"]](doc)
	for target, values, line, co in entries:
		if "income" in values or "expense" in values:
			values["profit"] = values.get("income", 0) - values.get("expense", 0)
		yield target, values, line, co


def _payment(d):
	unit = d["a"]
	yield unit, dict(bank=-d["total"]), None, d["payer"]
	yield "group", dict(bank=-d["total"]), None, d["payer"]
	left = {}
	for part in d["parts"]:
		co = part["co"]
		key = part.get("unit") or co
		left[key] = part["paid"] - part["own"]
		if co and not part["local"]:
			channel = "inner" if co == d["payer"] else "bank"
			yield unit, {"ar": part["amount"] - part["paid"], channel: left[key]}, None, co
	for i, row in enumerate(d["rows"]):
		co = row["co"]
		values = {}
		if row["unit"] != unit:
			key = co or row["unit"]
			paid = min(left[key], row["amount"])
			left[key] -= paid
			values["ap"] = row["amount"] - paid
			if not co:
				yield unit, dict(ar=values["ap"], inner=paid), i, co
			values["inner" if not co or co == d["payer"] else "bank"] = -paid
		if d["category"] in ("daily", "wage"):
			values["expense"] = row["amount"]
			yield "group", dict(expense=row["amount"]), i, co
		yield row["unit"], values, i, co


def _allocation(d):
	if d.get("operation"):
		yield from _payment(d)
		return
	a, amt = d["a"], d["total"]
	yield a, dict(bank=-amt), None, d["payer"]
	yield "group", dict(bank=-amt), None, d["payer"]
	parts = {p["co"]: p for p in d["parts"]}
	left = {co: p["paid"] for co, p in parts.items()}
	for co, part in parts.items():
		if not part.get("local"):
			yield a, dict(ar=part["amount"] - part["paid"], bank=part["paid"]), None, co
	# Apply receipts in original line order, not by prorating rounded amounts.
	for i, r in enumerate(d["rows"]):
		co, amount = r["co"], r["amount"]
		paid = min(left[co], amount)
		left[co] -= paid
		values = dict(expense=amount)
		if not parts[co].get("local"):
			values.update(ap=amount - paid, bank=-paid)
		yield r["unit"], values, i, co
		yield "group", dict(expense=amount), i, co


def _trade(d):
	if d.get("kind") == "purchase":
		yield from bu_order_books.entries(d)
		return
	if d.get("kind") == "agency":
		from .agency_settlement import entries

		yield from entries(d)
		return
	a, b, amt = d["a"], d["b"], d["total"]
	k, p = d["kind"], d["parts"][0]
	same = p["co"] == d["payer"]
	paid, due = p["paid"], p["amount"] - p["paid"]
	funds = "inner" if same else "bank"
	sender = {"ar": due, funds: paid}
	receiver = {"ap": due, funds: -paid}
	if d.get("reversed_by") and due < 0:
		sender = {"ap": -due, funds: paid}
		receiver = {"ar": -due, funds: -paid}
	if k == "goods":
		cost = d["cost_total"] if "cost_total" in d else d["cost"] * d["q"]
		sender.update(income=amt, expense=cost, inventory=-cost)
		receiver["inventory"] = amt
	else:
		receiver["expense"] = amt
		if k == "service":
			sender["income"] = amt
		elif k == "share":
			sender["expense"] = -amt
		else:
			yield a, dict(bank=-amt), None, d["payer"]
			yield "group", dict(expense=amt, bank=-amt), None, p["co"]
	yield a, sender, None, p["co"]
	yield b, receiver, None, p["co"]
