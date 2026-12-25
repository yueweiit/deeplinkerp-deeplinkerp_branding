"""Match BU rights against ERPNext stock. Never post or amend a warehouse document."""

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import get_datetime

from .bu_directory import FIELDS
from .operations import ORIGIN, SOURCE, _allow, _check, _digest, _open, _persist, _string


def position(item, warehouse):
	return _digest(f"{item}\n{warehouse}")


def _distribution(keys, lock=False):
	allocated = defaultdict(Decimal)
	if not keys:
		return allocated
	filters = {
		"source_system": ORIGIN,
		"source_status": ["in", ["stock:balance", "stock:arriving"]],
		"summary": ["in", list(keys)],
	}
	for row in frappe.db.get_values(SOURCE, filters, FIELDS, as_dict=True, for_update=lock):
		d = _open(row)
		allocated[position(d["item"], d["warehouse"])] += Decimal(d["qty"]) - Decimal(d.get("departed", "0"))
	return allocated


def _warehouses(names):
	if not names:
		return set()
	return set(
		frappe.get_list(
			"Warehouse",
			filters={"name": ["in", list(names)], "is_group": 0, "disabled": 0},
			pluck="name",
			limit_page_length=0,
		)
	)


def annotate(rows, bins=None):
	"""Never disclose other owners' identities, prices or restricted warehouse balances."""
	if not rows or not frappe.has_permission("Bin", "read"):
		return
	allowed = _warehouses({r.get("warehouse") for r in rows if r.get("warehouse")})
	if not allowed:
		return
	if bins is None:
		bins = frappe.get_list(
			"Bin",
			filters={
				"item_code": ["in", list({r["item"] for r in rows})],
				"warehouse": ["in", list(allowed)],
			},
			fields=["warehouse", "item_code", "actual_qty"],
			limit_page_length=0,
		)
	physical = {
		position(b.item_code, b.warehouse): Decimal(str(b.actual_qty)) for b in bins if b.warehouse in allowed
	}
	for row in rows:
		if row.get("opening") and row["warehouse"] in allowed and not Decimal(row["qty"]):
			physical.setdefault(position(row["item"], row["warehouse"]), Decimal(0))
	allocated = _distribution(physical)
	for row in rows:
		key = position(row["item"], row.get("warehouse"))
		if key in physical:
			row.update(actual=str(physical[key]), unassigned=str(physical[key] - allocated[key]))


def positions(item):
	bins = frappe.get_list(
		"Bin",
		filters={"item_code": item, "actual_qty": [">", 0]},
		fields=["warehouse", "item_code", "actual_qty"],
		order_by="warehouse",
		limit_page_length=0,
	)
	rows = [dict(item=item, warehouse=b.warehouse) for b in bins]
	annotate(rows, bins)
	return [r for r in rows if "actual" in r and Decimal(r["unassigned"]) > 0]


def verify_capacity(lines):
	# All ownership writers hold the directory lock. Use current (not snapshot) reads after posting.
	spots = {(l["item"], l[field]) for l in lines for field in ("warehouse", "to_warehouse") if l.get(field)}
	keys = {position(*spot) for spot in spots}
	allocated = _distribution(keys, lock=True)
	for item, warehouse in sorted(spots):
		actual = frappe.db.get_value(
			"Bin", {"warehouse": warehouse, "item_code": item}, "actual_qty", for_update=True
		)
		_check(
			0 <= allocated[position(item, warehouse)] <= Decimal(str(actual or 0)),
			f"{item}：货权超过该库位实物，请核对未关联出入库或可分配数量",
			f"{item}: el saldo asignado excede las existencias. Revisa los movimientos y el saldo sin asignar.",
		)


def _voucher(name, direction, recheck=False):
	_check(name, "请填写已提交的仓库单号", "Indica un comprobante de almacén registrado")
	name = _string(name, 140)
	for doctype in ("Stock Entry", "Delivery Note", "Purchase Receipt"):
		if not frappe.db.exists(doctype, name):
			continue
		doc = frappe.get_doc(doctype, name, for_update=True)
		if not recheck:
			doc.check_permission("read")
		expected = {"move": "Material Transfer", "in": "Material Receipt", "out": "Material Issue"}[direction]
		_check(
			doc.docstatus == 1
			and (doc.purpose == expected if doctype == "Stock Entry" else direction != "move"),
			"请核对仓库单类型及提交状态",
			"Verifica el tipo de movimiento y que esté registrado.",
		)
		rows = frappe.db.get_values(
			"Stock Ledger Entry",
			{"voucher_type": doctype, "voucher_no": doc.name, "is_cancelled": 0},
			["item_code", "warehouse", "actual_qty", "creation", "stock_uom"],
			as_dict=True,
			for_update=True,
		)
		return doc, rows
	_check(False, "请填写已提交的仓库单号", "Indica un comprobante de almacén registrado.")


def _bind(move, direction, arrival=False, recheck=False):
	from .bu_stock import _account, _new, _read

	field = "arrival" if arrival else "voucher"
	doc, rows = _voucher(move[field], direction, recheck)
	move[field] = doc.name
	for line in move["lines"]:
		item, qty = line["item"], Decimal(line["qty"])
		matches = [r for r in rows if r.item_code == item]
		totals = defaultdict(Decimal)
		for r in matches:
			_check(r.stock_uom == line["uom"])
			totals[r.warehouse] += Decimal(str(r.actual_qty))
		wh = line["warehouse"]
		expected = {wh: qty if direction == "in" else -qty}
		if arrival or direction == "move":
			incoming = [w for w, q in totals.items() if q == qty]
			_check(
				len(incoming) == 1
				and incoming[0] != wh
				and line.get("to_warehouse", incoming[0]) == incoming[0],
				f"{item}：请核对收货仓及实收数量",
				f"{item}: verifica destino y cantidad recibida",
			)
			line["to_warehouse"] = incoming[0]
			if arrival:
				expected.clear()
			expected[incoming[0]] = qty
		_check(
			totals == expected,
			f"{item}：仓库单的物料、库位、方向或数量不符",
			f"{item}: el artículo, ubicación, sentido o cantidad no coincide con el comprobante",
		)
		if not recheck:
			_allow(set(totals) == _warehouses(totals))
		if direction != "in":
			account = _read(_account(move["unit"], item, wh))
			_check(
				account and all(get_datetime(r.creation) >= get_datetime(account["since"]) for r in matches),
				"出库早于本 BU 取得货权，请核对",
				"La salida precede a la asignación del saldo",
			)
		key = "BSV-" + _digest(f"{doc.doctype}|{doc.name}|{item}")[:32]
		proof = _read(key) or _new(key, item=item)
		if recheck:
			_allow(proof.get("move") == move["id"])
		else:
			_check(not proof.get("move"), f"{item}：该仓库单已关联", f"{item}: comprobante ya vinculado")
		pending = move["state"] == "pending" and direction == "move"
		proof.update(move=move["id"], qty=line["qty"], warehouse=line.get("to_warehouse") or wh)
		_persist(
			proof,
			"bind",
			"bu:proof",
			"stock:arriving" if pending else "stock:proof",
			position(item, proof["warehouse"]),
			move=move["id"],
		)
		line[field] = doc.name
		line[field + "_key"] = key


def bind(move, event):
	from .bu_stock import _read

	kind, mode = move["kind"], move["mode"]
	if event in ("cancel", "reject"):
		for line in move["lines"]:
			if key := line.get("voucher_key"):
				proof = _read(key)
				_allow(proof["move"] == move["id"])
				proof["move"] = ""
				_persist(proof, event, "bu:proof", "stock:released", "", move=move["id"])
		return
	if event != "accept":
		names = {l["warehouse"] for l in move["lines"]}
		_allow(names == _warehouses(names))
	if kind == "opening" or (kind == "transfer" and mode == "keep"):
		_check(not move["voucher"] and not move.get("arrival"))
		if kind == "opening":
			_allow(frappe.has_permission("Bin", "read", throw=False))
		return
	if kind == "transfer":
		_bind(move, "move" if mode == "move" else "out", recheck=event == "accept")
		if event == "accept" and mode == "ship":
			_bind(move, "in", arrival=True)
	elif kind == "relocate":
		_bind(move, "move" if mode == "move" else "out")
		if mode == "ship":
			_bind(move, "in", arrival=True)
	else:
		_bind(move, "in" if (kind == "in") != bool(move.get("original")) else "out")
