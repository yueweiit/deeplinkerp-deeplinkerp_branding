"""BU ownership of ERP stock by leaf warehouse. Money is in integer cents."""

import re
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe.utils import now_datetime, today

from . import bu_custody as custody
from .bu_directory import FIELDS, _registry, unit_labels
from .operations import ORIGIN, SOURCE, UNITS, _allow, _check, _digest, _open, _persist, _string, _text


def _admin():
	return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


def _units(reg):
	return [
		k for k, users in reg.get("stock_users", {}).items() if k in UNITS and frappe.session.user in users
	]


def _enabled(user):
	return frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"})


def _posting_access(unit):
	_allow(unit in UNITS and _enabled(frappe.session.user))
	reg = _registry(lock=True)
	_allow(unit in _units(reg))
	return reg


@frappe.whitelist(methods=["POST"])
def authorize(unit: str, user: str, enabled: int, version: int):
	_allow(_admin() and unit in UNITS)
	reg = _registry(True)
	_check(reg["version"] == version, "授权已更新，请刷新", "Los permisos cambiaron. Actualiza la página.")
	users = reg.setdefault("stock_users", {}).setdefault(unit, [])
	if enabled:
		_check(
			user not in users and _enabled(user),
			"请选择有效且未授权的系统用户",
			"Selecciona un usuario activo sin acceso",
		)
		users.append(user)
	else:
		_check(user in users)
		users.remove(user)
	return _persist(
		reg, "stock_access", "bu:directory", "directory", "", unit=unit, user=user, enabled=bool(enabled)
	)


def _read(name):
	row = frappe.db.get_value(SOURCE, name, FIELDS, as_dict=True, for_update=True)
	return _open(row) if row else None


def _new(name, **values):
	return dict(
		id=name,
		type="bu_stock",
		internal_only=True,
		parts=[],
		applicant=frappe.session.user,
		date=today(),
		**values,
	)


def _quantity(qty, whole, allow_zero=False):
	_check(
		isinstance(qty, str) and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,6})?", qty),
		"请输入最多六位小数的数量",
		"Indica una cantidad con hasta seis decimales",
	)
	value = Decimal(qty)
	_check(
		(allow_zero or value > 0) and (not whole or value == int(value)),
		"请核对数量和库存单位",
		"Verifica la cantidad y la unidad",
	)
	return str(value)


def _rounded(value):
	return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _lines(rows, kind):
	_check(isinstance(rows, list) and 0 < len(rows) <= 100 and all(isinstance(r, dict) for r in rows))
	codes = [_string(r.get("item"), 140) for r in rows]
	_check(len(codes) == len(set(codes)), "请合并同一物料再提交", "Agrupa las partidas del mismo artículo")
	found = _items({"name": ["in", codes]})
	items = {i.name: i for i in found}
	_check(
		set(codes) == set(items),
		"请选择有权限的有效库存物料",
		"Selecciona artículos de inventario activos y permitidos",
	)
	whole = set(frappe.get_all("UOM", filters={"must_be_whole_number": 1}, pluck="name"))
	lines = []
	for r, k in zip(rows, codes, strict=False):
		uom = items[k].stock_uom
		qty = _quantity(r.get("qty"), uom in whole)
		_check(
			r.get("warehouse"),
			"请选择实际仓库或库位，请刷新后重试",
			"Actualiza y selecciona el almacén o ubicación real",
		)
		line = dict(
			item=k, label=items[k].item_name, uom=uom, qty=qty, warehouse=_string(r["warehouse"], 140)
		)
		if kind not in ("out", "relocate"):
			price = r.get("price")
			_check(
				isinstance(price, str) and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?", price),
				"请填写单价，最多六位小数",
				"Indica el precio unitario con hasta seis decimales",
			)
			amount = _rounded(Decimal(qty) * Decimal(price) * 100)
			_check(
				amount > 0 or (kind == "opening" and not Decimal(price)),
				"请核对单价，仅期初可暂填 0",
				"Usa cero solo para el costo inicial pendiente",
			)
			line.update(price=price, amount=amount)
		lines.append(line)
	_check(sum(l.get("amount", 0) for l in lines) <= 99999999999)
	return lines


def _items(filters, or_filters=None, limit=100):
	return frappe.get_list(
		"Item",
		filters={"disabled": 0, "is_stock_item": 1, "has_variants": 0, **filters},
		or_filters=or_filters,
		fields=["name", "item_name", "stock_uom"],
		order_by="name",
		limit_page_length=limit,
	)


@frappe.whitelist(methods=["POST"])
def search(unit: str, query: str):
	_allow(unit in _units(_registry()) and _enabled(frappe.session.user))
	match = ["like", "%" + _string(query, 140) + "%"]
	return _items({}, {"name": match, "item_name": match}, 30)


@frappe.whitelist(methods=["POST"])
def positions(unit: str, item: str):
	_allow(unit in _units(_registry()) and _enabled(frappe.session.user))
	_allow(_items({"name": _string(item, 140)}))
	return custody.positions(item)


def _save_move(move, event, **values):
	sheet = f"bu:stock|{move['unit']}|{move['target']}|"
	return _persist(move, event, sheet, "stock:" + move["state"], _reference(move), **values)


def _reference(move):
	key = " ".join(move["ref"].casefold().split())
	return _digest("|".join((move["unit"], move["kind"], key)))


def _trade(move):
	from .business_units import _part, _save

	ref = move["id"]
	lines = move["lines"]
	total = sum(l["amount"] for l in lines)
	trade = dict(
		id="BU-" + _digest("trade|" + ref.casefold())[:20],
		type="trade",
		internal_only=True,
		by_unit=True,
		kind="goods",
		a=move["unit"],
		b=move["target"],
		cur=move["cur"],
		payer="",
		ref=ref,
		date=today(),
		note=move["ref"] or lines[0]["label"],
		applicant=move["applicant"],
		state="posted",
		stock_lines=lines,
		total=total,
		cost_total=sum(l["cost"] for l in lines),
		parts=[{**_part(""), "amount": total}],
	)
	move["trade"] = _save(trade, "accept")["id"]


def _return_state(move, event):
	from .business_units import _save

	original = _read(move["original"])
	trade = _read(original["trade"])
	_allow(trade["ref"] == original["id"] and trade["b"] == move["unit"] and trade["a"] == move["target"])
	if event == "transfer":
		trade["return_pending"] = original["return_pending"] = move["id"]
	else:
		_check(trade.pop("return_pending") == original.pop("return_pending") == move["id"])
		if event == "accept":
			# Net unpaid claims immediately. Any prior settlement becomes a refund, never a new sale.
			trade["parts"][0]["amount"] = 0
			original["reversed_by"] = trade["reversed_by"] = move["id"]
	_save(trade, "credit_" + event, ref=move["id"], note=move["reason"])
	_save_move(original, "credit_" + event, ref=move["id"])


def _post(move, event):
	source, target = move["unit"], move["target"]
	custody.bind(move, event)
	for line in move["lines"]:
		if event == "transfer" and move["mode"] != "ship":
			dest = _read(_account(target, line["item"], line.get("to_warehouse", line["warehouse"])))
			_check(
				not dest or dest.get("reset") or dest.get("cur") == move["cur"],
				"接收 BU 的该物料币种不同，不能直接交接",
				"La moneda del artículo no coincide con la unidad receptora",
			)
		_change(source, line, move, event)
		if event == "accept":
			_change(target, line, move, event, receiving=True)
		elif move["kind"] == "relocate":
			_change(source, line, move, event, receiving=True)
	if event not in ("reject", "cancel"):
		custody.verify_capacity(move["lines"])
	if event == "accept":
		move["posted_on"] = today()
	if target and move.get("original"):
		_return_state(move, event)
	elif event == "accept":
		_trade(move)
	return _save_move(move, event)


def _account(unit, item, warehouse):
	return "BSQ-" + _digest(unit + "|" + custody.position(item, warehouse))[:32]


def _change(unit, line, move, event, receiving=False):
	warehouse = line.get("to_warehouse", line["warehouse"]) if receiving else line["warehouse"]
	name = _account(unit, line["item"], warehouse)
	account = _read(name)
	_check(
		not account or account.get("reset") or move["kind"] != "opening",
		"已有流水，不能重复录期初",
		"Ya hay movimientos; no repitas la apertura",
	)
	if not account:
		account = _new(
			name,
			unit=unit,
			item=line["item"],
			uom=line["uom"],
			warehouse=warehouse,
			qty="0",
			held="0",
			value=0,
			basis=0,
			held_value=0,
			held_basis=0,
			cur=move["cur"],
		)
	if account.get("reset"):
		account["cur"] = move["cur"]
	_check(
		account.get("cur") == move["cur"],
		"币种与该物料库存不一致",
		"Moneda distinta a la del saldo del artículo",
	)
	_check(account["uom"] == line["uom"], "单位已变更，需先核对", "La unidad de medida cambió. Revísala.")
	on_hand, held, q = (Decimal(value) for value in (account["qty"], account["held"], line["qty"]))
	reversal = bool(move.get("original"))
	kind = move["kind"]
	_check(
		not account.get("pending_cost") or (reversal and kind == "opening"),
		f"{line['item']}：请先补期初成本",
		f"{line['item']}: completa primero el costo inicial",
	)
	if kind == "opening":
		account["pending_cost"] = move["id"] if not reversal and not line["amount"] else ""
	account["opening"] = move["id"] if kind == "opening" and not reversal else ""
	if event in ("opening", "in"):
		line["cost"] = line["basis"] = line["amount"]
	if event in ("out", "sale", "transfer", "relocate") and not reversal and not receiving:
		free = on_hand - held
		_check(
			free >= q, f"{line['item']}：BU 可用库存不足", f"{line['item']}: saldo disponible insuficiente"
		)
		# Reserve at the available pool's moving average; the final issue uses all remaining cents.
		for key, field in (("value", "cost"), ("basis", "basis")):
			line[field] = _rounded((account[key] - account["held_" + key]) * q / free)
		if kind in ("out", "relocate"):
			line["amount"] = line["cost"]
	value = line["amount"] if kind == "transfer" and receiving != reversal else line["cost"]
	reserve = delta = 0
	if receiving:
		delta = 1
	elif kind == "relocate":
		# A reversal already exchanged the two warehouse keys.
		delta = -1
	elif event == "transfer":
		reserve = 1
	elif event in ("reject", "cancel", "accept"):
		reserve = -1
		delta = -1 if event == "accept" else 0
	else:
		delta = 1 if (kind in ("opening", "in")) != reversal else -1
	if not on_hand and delta > 0:
		account["since"] = str(now_datetime())
	if kind == "transfer" and move["mode"] != "keep" and reserve:
		account["departed"] = str(Decimal(account.get("departed", "0")) + reserve * q)
	on_hand += delta * q
	held += reserve * q
	_check(
		on_hand >= held >= 0,
		f"{line['item']}：BU 可用库存不足",
		f"{line['item']}: saldo disponible insuficiente en la unidad",
	)
	for key, amount in (("value", value), ("basis", line["basis"])):
		account[key] += delta * amount
		account["held_" + key] += reserve * amount
		remain = account[key] - account["held_" + key]
		_check(
			remain >= 0 and (on_hand > held or remain == 0),
			"原单成本与可用结存不符，请先核对后续流水",
			"El costo original no coincide con el saldo. Revisa movimientos posteriores.",
		)
	account["reset"] = reversal and kind == "opening" and not on_hand
	account.update(label=line["label"], qty=str(on_hand), held=str(held))
	_persist(
		account,
		event,
		"bu:balance:" + unit,
		"stock:balance",
		custody.position(line["item"], warehouse),
		move=move["id"],
	)


def _receiver(reg, unit, target):
	_check(target in UNITS and unit != target, "请选择不同的接收 BU", "Selecciona otra unidad receptora")
	users = reg["stock_users"].get(target, [])
	_check(
		any(u != frappe.session.user and _enabled(u) for u in users),
		"接收 BU 没有其他已授权人员，请联系管理员",
		"La unidad receptora necesita otro usuario autorizado",
	)


@frappe.whitelist(methods=["POST"])
def submit(
	unit: str,
	kind: str,
	rows: list | str,
	token: str,
	target: str = "",
	ref: str = "",
	cur: str = "",
	mode: str = "keep",
	voucher: str = "",
	arrival: str = "",
):
	_check(
		kind in ("opening", "in", "out", "sale", "transfer", "relocate")
		and re.fullmatch(r"[a-f0-9]{32}", token)
	)
	_check(
		mode in ("keep", "move", "ship")
		and (mode != "keep" if kind == "relocate" else kind == "transfer" or mode == "keep")
	)
	_check(not arrival or (kind == "relocate" and mode == "ship"))
	_check(cur in ("CNY", "MXN", "USD"), "请选择币种或刷新页面", "Elige la moneda o actualiza la página")
	reg = _posting_access(unit)
	if kind == "transfer":
		_receiver(reg, unit, target)
	else:
		_check(not target)
	name = "BSM-" + _digest(frappe.session.user + "|" + token)[:32]
	_check(not _read(name), "已提交，请查看流水", "Ya se envió. Revisa los movimientos.")
	lines = _lines(frappe.parse_json(rows) if isinstance(rows, str) else rows, kind)
	move = _new(
		name,
		kind=kind,
		unit=unit,
		target=target,
		cur=cur,
		ref=_string(ref, 140, optional=kind != "sale"),
		lines=lines,
		mode=mode,
		voucher=voucher.strip(),
		arrival=arrival.strip(),
		state="pending" if target else "posted",
	)
	if kind == "sale":
		_check(
			not frappe.db.get_value(
				SOURCE,
				{"source_system": ORIGIN, "source_sheet": f"bu:stock|{unit}||", "summary": _reference(move)},
				"name",
				for_update=True,
			),
			"该销售发货单号已登记，请核对流水",
			"Este envío ya está registrado. Revisa los movimientos.",
		)
	return _post(move, kind)


@frappe.whitelist(methods=["POST"])
def complete_cost(unit: str, name: str, item: str, price: str):
	"""Price an unconsumed opening balance once, in its original BU currency."""
	_posting_access(unit)
	_check(re.fullmatch(r"BSM-[a-f0-9]{32}", name))
	move = _read(name)
	_allow(move and move["unit"] == unit and move["kind"] == "opening" and move["state"] == "posted")
	line = next((r for r in move["lines"] if r["item"] == item), None)
	_check(
		line and not line["amount"] and not move.get("reversed_by"),
		"期初已变更，请刷新",
		"El saldo inicial cambió. Actualiza la página",
	)
	account = _read(_account(unit, item, line["warehouse"]))
	_check(account and account.get("pending_cost") == name and account["qty"] == line["qty"])
	(priced,) = _lines([dict(line, price=price)], "in")
	line.update(price=price, amount=priced["amount"], cost=priced["amount"], basis=priced["amount"])
	account.update(value=line["amount"], basis=line["amount"], pending_cost="")
	_persist(
		account,
		"cost",
		"bu:balance:" + unit,
		"stock:balance",
		custody.position(item, line["warehouse"]),
		move=name,
		price=price,
	)
	return _save_move(move, "cost", item=item, previous_price="0", price=price)


def _can_count(unit, reg):
	return (
		(frappe.session.user == "Administrator" or unit in _units(reg))
		and all(frappe.has_permission("Stock Reconciliation", p) for p in ("create", "submit"))
		and bool(frappe.has_permission("Bin", "read"))
	)


@frappe.whitelist(methods=["POST"])
def recount(unit: str, rows: list | str, reason: str):
	"""Adjust only the still-open initial allocation, with native reconciliation in the same transaction."""
	from .purchase_repost_boundary import initialize

	initialize()
	reg = _registry(lock=True)
	_allow(unit in UNITS and _enabled(frappe.session.user) and _can_count(unit, reg))
	rows = frappe.parse_json(rows) if isinstance(rows, str) else rows
	_check(isinstance(rows, list) and 0 < len(rows) <= 100 and all(isinstance(r, dict) for r in rows))
	reason = _string(reason, 200)
	return [_recount_line(unit, r, reason) for r in rows]


def _recount_line(unit, row, reason):
	from .inventory_detail_service import _require_company_permission, _validate_item
	from .material_request_stock import _count

	code = _string(row.get("item"), 140)
	wh = _string(row.get("warehouse"), 140)
	account = _read(_account(unit, code, wh))
	_allow(
		account and account["unit"] == unit and account["warehouse"] == wh and wh in custody._warehouses({wh})
	)
	_check(
		account.get("opening") and not Decimal(account["held"]) and row.get("version") == account["version"],
		"期初余额已变动，请刷新核对",
		"El saldo inicial cambió, actualiza la página",
	)
	move = _read(account["opening"])
	_allow(move and move["kind"] == "opening" and move["unit"] == unit and not move.get("reversed_by"))
	line = next(l for l in move["lines"] if l["item"] == code and l["warehouse"] == wh)
	item = _validate_item(code)
	company = frappe.db.get_value("Warehouse", wh, "company")
	_require_company_permission(company)
	_check(
		not item.has_batch_no
		and not item.has_serial_no
		and item.stock_uom == account["uom"]
		and not frappe.get_cached_value("Company", company, "enable_perpetual_inventory"),
		"有批次、序列号或自动财务过账，请由仓管核对",
		"Verifica lotes, series o contabilización automática con almacén",
	)
	whole = frappe.db.get_value("UOM", item.stock_uom, "must_be_whole_number")
	counted = _quantity(row.get("qty"), whole, allow_zero=True)
	previous = account["qty"]
	delta = Decimal(counted) - Decimal(previous)
	_check(delta and previous == line["qty"], "数量未变，请核对", "Revisa el conteo, no hubo cambios")
	actual = Decimal(
		str(
			frappe.db.get_value("Bin", {"warehouse": wh, "item_code": code}, "actual_qty", for_update=True)
			or 0
		)
	)
	_check(
		actual == Decimal(_quantity(row.get("actual"), False, allow_zero=True)),
		"仓库实物已变化，请刷新",
		"Cambió el saldo físico. Actualiza la página.",
	)
	custody.verify_capacity([line])
	rec = _count(company, item, wh, float(actual + delta), float(actual), True)
	_check(rec.docstatus == 1, "仓库调账未通过，未修改货权", "Ajuste no registrado. No se modificó el saldo")
	current = frappe.db.get_value("Bin", {"warehouse": wh, "item_code": code}, "actual_qty", for_update=True)
	_check(Decimal(str(current)) == actual + delta)
	amount = _rounded(Decimal(counted) * Decimal(line["price"]) * 100)
	line.update(qty=counted, amount=amount, cost=amount, basis=amount)
	account.update(qty=counted, value=amount, basis=amount)
	if not Decimal(previous):
		account["since"] = str(now_datetime())
	change = dict(
		item=code, warehouse=wh, previous_qty=previous, qty=counted, reason=reason, voucher=rec.name
	)
	_persist(account, "count", "bu:balance:" + unit, "stock:balance", custody.position(code, wh), **change)
	_save_move(move, "count", **change)
	return rec.name


@frappe.whitelist(methods=["POST"])
def decide(unit: str, name: str, action: str, arrival: str = ""):
	_check(re.fullmatch(r"BSM-[a-f0-9]{32}", name) and action in ("accept", "reject", "cancel"))
	_posting_access(unit)
	move = _read(name)
	_allow(move and move.get("kind") == "transfer")
	if action == "cancel":
		_allow(unit == move["unit"])
	else:
		_allow(unit == move["target"] and frappe.session.user != move["applicant"])
	_check(move["state"] == "pending", "这笔交接已经处理", "Este traspaso ya fue procesado")
	if action == "accept":
		_validate_items(move)
		_check(not arrival or move["mode"] == "ship")
		move["arrival"] = arrival.strip()
	move["state"] = {"accept": "posted", "reject": "rejected", "cancel": "cancelled"}[action]
	return _post(move, action)


def _validate_items(move):
	items = dict(
		frappe.get_all(
			"Item",
			filters={"name": ["in", [r["item"] for r in move["lines"]]], "disabled": 0, "is_stock_item": 1},
			fields=["name", "stock_uom"],
			as_list=True,
		)
	)
	_check(
		all(items.get(r["item"]) == r["uom"] for r in move["lines"]),
		"物料或单位已变更，请先核对",
		"Cambió el artículo o la unidad. Revisa los datos.",
	)


@frappe.whitelist(methods=["POST"])
def reverse(unit: str, name: str, reason: str, version: int, voucher: str = "", arrival: str = ""):
	_check(re.fullmatch(r"BSM-[a-f0-9]{32}", name))
	reg = _posting_access(unit)
	doc = _read(name)
	_allow(doc and (doc["target"] or doc["unit"]) == unit)
	_check(
		doc["state"] == "posted"
		and doc["version"] == version
		and doc.get("cur")
		and not any(doc.get(k) for k in ("original", "reversed_by", "return_pending")),
		"原单已变更或已冲回，请刷新",
		"El original cambió o ya se revirtió. Actualiza la página",
	)
	_validate_items(doc)
	target = doc["unit"] if doc["target"] else ""
	if target:
		_receiver(reg, unit, target)
	key = "BSM-" + _digest(f"return|{name}|{version}")[:32]
	lines = [
		{k: v for k, v in l.items() if k not in ("voucher", "arrival", "voucher_key", "arrival_key")}
		for l in doc["lines"]
	]
	for line in lines:
		if "to_warehouse" in line:
			line["warehouse"], line["to_warehouse"] = line["to_warehouse"], line["warehouse"]
	_check(not arrival or (doc["kind"] == "relocate" and doc["mode"] == "ship"))
	move = _new(
		key,
		kind=doc["kind"],
		original=name,
		ref=doc["ref"],
		cur=doc["cur"],
		reason=_string(reason, 200),
		unit=unit,
		target=target,
		lines=lines,
		mode=doc["mode"],
		voucher=voucher.strip(),
		arrival=arrival.strip(),
		state="pending" if target else "posted",
	)
	if target:
		move["trade"] = doc["trade"]
		return _post(move, "transfer")
	doc["reversed_by"] = key
	_save_move(doc, "reverse", ref=key)
	return _post(move, "reverse")


def _records(sheet, status="", start=0, limit=0):
	filters = dict(source_system=ORIGIN, source_sheet=sheet)
	if status:
		filters["source_status"] = status
	for row in frappe.get_all(
		SOURCE,
		filters=filters,
		fields=FIELDS,
		order_by="modified desc, name",
		limit_start=start,
		limit_page_length=limit,
	):
		yield _open(row)


@frappe.whitelist(methods=["POST"])
def view(unit: str = "", page: int = 0):
	_check(0 <= page <= 100000)
	reg = _registry()
	mine = _units(reg)
	admin = _admin()
	visible = list(UNITS) if admin else mine
	_allow(visible and _enabled(frappe.session.user))
	unit = unit or (mine or visible)[0]
	_allow(unit in visible)
	balances = []
	for d in _records("bu:balance:" + unit):
		_allow(d["unit"] == unit)
		if d.get("reset"):
			continue
		balances.append(
			dict(
				item=d["item"],
				label=d["label"],
				uom=d["uom"],
				qty=d["qty"],
				held=d["held"],
				warehouse=d.get("warehouse"),
				departed=d.get("departed", "0"),
				pending_cost=d.get("pending_cost", ""),
				opening=d.get("opening", ""),
				version=d["version"],
				cur=d.get("cur"),
				value=d.get("value"),
				free_value=d.get("value", 0) - d.get("held_value", 0),
				available=str(Decimal(d["qty"]) - Decimal(d["held"])),
			)
		)
	custody.annotate(balances)
	sheet = ["like", f"bu:stock%|{unit}|%"]
	history = list(_records(sheet, start=page * 50, limit=51))
	pending = list(_records(sheet, "stock:pending"))
	_allow(all(unit in (d["unit"], d["target"]) for d in history + pending))
	for doc in history + pending:
		for line in doc["lines"]:
			line.pop("voucher_key", None)
			line.pop("arrival_key", None)
			line.pop("basis", None)
			if doc["target"] and unit == (doc["unit"] if doc.get("original") else doc["target"]):
				line.pop("cost", None)
	return dict(
		unit=unit,
		units={k: _text(zh, es) for k, (_, zh, es) in UNITS.items()},
		unit_labels=unit_labels(reg),
		mine=mine,
		visible=visible,
		admin=admin,
		users=reg.get("stock_users", {}).get(unit, []) if admin else [],
		can_count=_can_count(unit, reg),
		version=reg["version"],
		balances=balances,
		pending=pending,
		history=history[:50],
		more=len(history) > 50,
	)
