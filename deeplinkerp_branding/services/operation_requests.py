"""Payment request allocation, revision and private invoice evidence."""

import frappe

from . import operation_approval as approval
from . import operations as op


def invoice(doc, scope, name):
	file = op._proof(name, owner=scope.user)
	file.check_permission("read")
	rows = doc.setdefault("invoices", [])
	op._check(
		len(rows) < 10
		and file.content_hash
		and file.content_hash != doc.get("proof_hash")
		and file.content_hash != doc.get("advance_receipt", {}).get("hash")
		and all(r["hash"] != file.content_hash for r in rows),
		"请上传独立的发票，最多 10 份",
		"Adjunta facturas distintas del comprobante, máximo 10",
	)
	rows.append(
		dict(
			id=file.name,
			owner=scope.user,
			file=file.file_name,
			hash=file.content_hash,
			stage=doc.get("flow", "draft"),
		)
	)


def invoice_file(doc, index):
	rows = doc.get("invoices", [])
	op._check(0 <= index < len(rows))
	return _evidence_file(rows[index])


def _evidence_file(row):
	file = op._proof(row["id"], owner=row["owner"])
	op._allow(file.content_hash and file.content_hash == row["hash"])
	return file


def upload(doc, scope, data):
	view = data.get("view")
	op._check(not doc.get("settlements"))
	op._allow((scope.user == "Administrator" or op._status(doc) != "paid") and op._visible(doc, scope, view))
	invoice(doc, scope, data.get("file"))
	if doc.get("category") == "daily":
		duplicate(doc)
	return op._save(doc, "invoice", stage=doc.get("flow"))


def advance_receipt(doc, scope, name):
	op._check(name, "私户代付必须上传本次付款回单", "Adjunta el comprobante del pago por cuenta personal")
	file = op._proof(name, owner=scope.user)
	file.check_permission("read")
	op._check(
		file.content_hash
		and file.content_hash != doc.get("proof_hash")
		and all(r["hash"] != file.content_hash for r in doc.get("invoices", [])),
		"请上传本次实际付款的回单，不能复用申请凭证或发票",
		"El comprobante debe ser distinto del soporte y la factura",
	)
	doc["advance_receipt"] = dict(id=file.name, owner=scope.user, file=file.file_name, hash=file.content_hash)


def receipt_file(doc):
	return _evidence_file(doc["advance_receipt"])


def check_bank(doc):
	# The cashier has just resolved this key against an active cash ledger or a company bank account.
	cash = (doc.get("freight") or doc.get("hours")) and doc["bank"].startswith("cash-")
	if doc["type"] == "wage" and doc.get("nature") == "salary" and doc.get("sheet_url"):
		op._check(doc.get("proof"), "请先补传工资凭证", "Adjunta el comprobante de nómina antes de pagar")
	if doc["type"] == "wage" and doc.get("nature", "salary") == "salary" and doc.get("proof"):
		op._stored_proof(doc)
		if not doc.get("invoices"):
			return
	if doc.get("personal_advance"):
		op._allow(doc["bank"].startswith("private-") and doc.get("advance_receipt"))
		receipt_file(doc)
	else:
		op._check(
			cash or doc.get("invoices"),
			"公户付款请先上传发票",
			"Adjunta la factura antes de registrar el pago empresarial",
		)
	for i in range(len(doc.get("invoices", []))):
		invoice_file(doc, i)


def wage_rows(doc):
	return [row for part in doc["parts"] for row in part["amounts"]]


def wage_proof(doc, scope, name):
	file = op._proof(name, owner=scope.user, excel=True)
	file.check_permission("read")
	op._check(
		file.content_hash and all(r["hash"] != file.content_hash for r in doc.get("invoices", [])),
		"工资凭证不能与发票重复",
		"El comprobante de nómina debe ser distinto de la factura",
	)
	doc.update(proof=file.name, file=file.file_name, proof_hash=file.content_hash, proof_owner=scope.user)


def item_totals(items, amounts):
	"""Validate one distribution per amount before combining it for the existing BU workflow."""
	op._check(isinstance(items, list) and len(items) == len(amounts))
	totals = {}
	for index, (splits, amount) in enumerate(zip(items, amounts, strict=True), 1):
		op._check(isinstance(splits, list) and 0 < len(splits) <= len(op.UNITS))
		seen, allocated = set(), 0
		for split in splits:
			op._check(isinstance(split, dict) and set(split) == {"bu", "sum"})
			unit = split["bu"] = op._string(split["bu"])
			op._check(
				unit in op.UNITS and unit not in seen,
				f"第 {index} 行承担 BU 重复或无效",
				f"Fila {index}. Unidad duplicada o no válida",
			)
			seen.add(unit)
			allocated += op._positive(split["sum"])
			row = totals.setdefault(unit, dict(bu=unit, sum=0, count=0))
			row["sum"] += split["sum"]
			row["count"] += 1
		op._check(
			allocated == amount,
			f"第 {index} 行分摊与金额不符",
			f"Fila {index}. El reparto no coincide con el importe",
		)
	return list(totals.values())


def _manual(doc, data):
	if doc["type"] == "wage":
		return wage_rows(doc)
	if doc["category"] == "daily" and "line_splits" in data:
		op._check("shares" not in data)
		doc["line_splits"] = data["line_splits"]
		rows = item_totals(doc["line_splits"], [r[3] for r in doc["lines"]])
		return [dict(bu=r["bu"], sum=r["sum"]) for r in rows]
	rows = data.get("shares", [dict(bu=doc["bu"], sum=doc["parts"][0]["sum"])])
	op._check(isinstance(rows, list) and 0 < len(rows) <= len(op.UNITS))
	op._check(all(isinstance(r, dict) and set(r) == {"bu", "sum"} for r in rows))
	return rows


def _shares(doc, rows):
	seen, result = set(), []
	for row in rows:
		unit = op._string(row.get("bu"))
		op._check(
			unit in op.UNITS and unit not in seen,
			"请合并同一承担 BU 的金额",
			"Agrupa los importes por unidad",
		)
		seen.add(unit)
		base = op._positive(row.get("sum"))
		fee, spread = row.get("fee", 0), row.get("spread", 0)
		result.append(
			dict(
				co=op.UNITS[unit][0],
				bu=unit,
				sum=base,
				fee=fee,
				spread=spread,
				total=op._positive(base + fee + spread),
				status="pending",
				count=row.get("count"),
			)
		)
	op._check(
		sum(r["sum"] for r in result) == sum(p["sum"] for p in doc["parts"]),
		"分摊合计与付款金额不一致",
		"El reparto no coincide con el pago",
	)
	return result


def _hourly(doc, data):
	hours = data.get("hours")
	op._check(
		doc["category"] == "daily"
		and doc["type"] == "pay"
		and "line_splits" not in data
		and doc["entity"] == op.UNITS[doc["bu"]][0]
		and isinstance(hours, list)
		and len(hours) == len(doc["lines"])
	)
	op._string(data.get("period"), 7)
	for row, line in zip(hours, doc["lines"], strict=True):
		op._check(isinstance(row, list) and len(row) == 2 and line[0] == 14)
		# Hundredths of an hour times the hourly price in minor units, rounded per line.
		duration, rate = (op._positive(value) for value in row)
		op._check(
			(duration * rate + 50) // 100 == line[3],
			"工时与时薪计算的金额不符，请重新核对",
			"El importe no coincide con las horas y la tarifa.",
		)
	doc.update(hours=hours, payee=doc["applicant_name"])
	if not doc["bank"]:
		doc["requested_account"] = op._string(data.get("requested_account"), 70)


def paying_unit(doc, data):
	"""Resolve the payer before checking account access, independently of expense allocations."""
	wage = doc["type"] == "wage"
	region = (data.get("region") or doc["payer"][:2]) if wage else doc["entity"][:2]
	op._check(region in ("MX", "CN"))
	doc["region"] = region
	if wage:
		op._check(doc["cur"] == ("CNY" if region == "CN" else "MXN"))
	if wage or (
		data.get("category", "daily") == "daily"
		and "freight" not in data
		and "line_splits" not in data
		and any(r[0] in (2, 5, 12, 13) or (r[0] == 11 and region == "MX") for r in doc["lines"])
	):
		doc["bu"] = "BUCN001" if region == "CN" else "BUMX006"


def _fields(doc, data):
	wage = doc["type"] == "wage"
	category = "wage" if wage else "freight" if "freight" in data else data.get("category", "daily")
	op._check(
		category in ("daily", "other", "supplier")
		or (category == "wage" and wage)
		or (category == "freight" and "freight" in data)
	)
	op._check(bool(data.get("orders")) == (category == "supplier"))
	natures = {
		"wage": op.PAYROLL_TYPES,
		"supplier": ("advance", "progress", "final", "monthly"),
		"other": ("deposit", "refund", "government", "other"),
	}
	nature = data.get("nature") or ("salary" if wage else "")
	if category in natures:
		op._check(nature in natures[category])
	doc.update(category=category, nature=op._string(nature, optional=True))
	if nature == "hourly":
		_hourly(doc, data)
	else:
		op._check("hours" not in data and "requested_account" not in data)
	if category == "other":
		op._check(len(doc["lines"]) == 1 and doc["lines"][0][0] == 9)
	if category == "other":
		op._check(data.get("party") in ("company", "person", "government"))
		doc.update(
			party=data["party"], refund=op._date(data["refund"]).isoformat() if data.get("refund") else ""
		)
	if category == "daily" and data.get("period"):
		doc["period"] = op._date(data["period"] + "-01").isoformat()[:7]
	if category == "daily" and nature != "hourly" and "receive_bank" in data:
		doc["receive_bank"] = op._string(data["receive_bank"], 70, optional=True)
	if not wage:
		doc["receive"] = op._string(data.get("receive", ""), optional=category in ("freight", "supplier"))
	if doc["type"] == "claim":
		doc.update(staff=doc["applicant_name"], staff_bank=op._string(data.get("staff_bank")))
	if category in ("other", "supplier"):
		doc["purpose"] = op._string(data.get("purpose"), 500)


def prepare(doc, data, scope, previous=None):
	if doc.get("category") == "settlement":
		return _prepare_settlement(doc, data, scope, previous)
	_fields(doc, data)
	if previous:
		op._check((doc["category"], doc["type"]) == (previous["category"], previous["type"]))
		op._check(bool(doc.get("hours")) == bool(previous.get("hours")))
		if doc["category"] == "daily" and previous.get("basis"):
			doc["basis"] = previous["basis"]
		op._check(
			all(k not in previous or k in data for k in ("people", "line_splits")),
			"请刷新后保留逐项分摊明细",
			"Actualiza la página y conserva el desglose de cada fila",
		)
		doc.update(history=previous["history"], invoices=previous.get("invoices", []).copy())
	if data.get("proof") and doc["type"] == "wage":
		wage_proof(doc, scope, data["proof"])
	files = data.get("invoices", [])
	op._check(isinstance(files, list) and len(files) <= 10)
	for name in files:
		invoice(doc, scope, name)
	freight_shares = None
	if doc["category"] == "freight":
		from .logistics_payables import bind_payment

		freight_shares = bind_payment(doc, data["freight"], previous=previous)
	link = doc["type"] == "wage" and not doc.get("people") and doc.get("sheet_url")
	if doc["type"] == "wage" and doc["nature"] == "salary" and not link:
		legacy = (
			previous
			and previous.get("nature") == "salary"
			and not previous.get("sheet_url")
			and not previous.get("proof")
		)
		op._check(
			doc.get("proof") or (legacy and previous.get("invoices")),
			"请上传工资凭证",
			"Adjunta el comprobante de nómina",
		)
	op._check(
		link or doc.get("proof") or doc.get("invoices"),
		"请上传凭证或发票",
		"Adjunta el comprobante o la factura",
	)
	if doc.get("proof_hash"):
		op._check(all(r["hash"] != doc["proof_hash"] for r in doc.get("invoices", [])))
	if doc["category"] == "supplier":
		from .operation_orders import bind

		rows = bind(doc, data["orders"], scope)
	else:
		rows = _manual(doc, data)
	doc["shares"] = _shares(doc, rows)
	if freight_shares:
		op._check(
			{r["bu"]: r["sum"] for r in doc["shares"]} == freight_shares,
			"分摊与物流审批不一致，请刷新后核对",
			"El reparto no coincide con la autorización logística. Actualiza y revisa.",
		)
	approval.bind(doc, scope)
	duplicate(doc)
	op._unique(doc)


def _prepare_settlement(doc, data, scope, previous):
	"""Use approved BU balances, never caller-supplied beneficiaries, totals or invoices."""
	from . import business_units as bu

	unit = doc["bu"]
	op._allow(unit in scope.grants["settlement"])
	items = data.get("settlements")
	op._check(isinstance(items, list) and 0 < len(items) <= 100)
	expected = {}
	for item in items:
		op._check(isinstance(item, dict))
		key = op._string(item.get("source"))
		op._check(key not in expected, "同一笔应付请勿重复勾选", "Selecciona cada saldo una sola vez")
		expected[key] = op._positive(item.get("sum"))
	if previous:
		op._check(previous.get("settlements") and previous["bu"] == unit)
		doc["history"] = previous["history"]
		if previous["flow"] != "back":
			settle(previous, "release")
	locked, rows = [], []
	for key in sorted(expected):
		source = bu._read(key, lock=True)
		part = bu._settlement_part(source, unit)
		op._check(
			not part["pending"]
			and not part.get("request")
			and part["amount"] - part["paid"] == expected[key],
			"应付已申请或余额已变化，请刷新后核对",
			"El saldo cambió o ya está solicitado. Actualiza la lista.",
		)
		original = bu._settlement_original(source)
		check_bank(original)
		rows.append(bu._settlement_due(source, part, original))
		locked.append((source, part))
	first = rows[0]
	op._check(
		all(
			r["cur"] == doc["cur"] and r["to"] == first["to"] and r["account"] == first["account"]
			for r in rows
		),
		"请按收款 BU、收款账户和币种分别申请",
		"Separa por unidad receptora, cuenta y moneda",
	)
	op._check(
		doc["bank"] != first["account"],
		"付款账户与收款账户相同，请核对",
		"Las cuentas de origen y destino coinciden",
	)
	total = op._positive(sum(r["sum"] for r in rows))
	doc.update(
		settlements=rows,
		payee=first["to"],
		shares=[],
		parts=[dict(co=doc["payer"], sum=total, status="pending")],
	)
	approval.bind(doc, scope)
	for source, part in locked:
		part["request"] = doc["id"]
		bu._save(source, "reserve", unit=unit, request=doc["id"])


def settle(doc, action):
	"""Change the original AR/AP pair in the cashier's transaction. No second expense or payout."""
	from . import business_units as bu

	for row in doc["settlements"]:
		source = bu._read(row["source"], lock=True)
		part = bu._settlement_part(source, doc["bu"])
		op._check(
			part.get("request") == doc["id"] and part["amount"] - part["paid"] == row["sum"],
			"应付已变化，请刷新后核对",
			"El saldo cambió. Actualiza la lista.",
		)
		if action == "paid":
			original = bu._settlement_original(source)
			op._check(original["id"] == row["original"] and original["bank"] == row["account"])
			check_bank(original)
			bu._check_reference(part, doc["ref"])
			op._check(
				doc["paid_on"] >= original["paid_on"],
				"还款日不能早于原代付日",
				"La fecha de liquidación no puede ser anterior al pago original",
			)
			part["paid"] += row["sum"]
			part["flows"].append(
				dict(
					request=doc["id"],
					amount=row["sum"],
					ref=doc["ref"],
					by=doc["applicant"],
					confirmed=frappe.session.user,
					date=doc["date"],
					confirmed_date=doc["paid_on"],
				)
			)
		del part["request"]
		bu._save(source, action, request=doc["id"], unit=doc["bu"], amount=row["sum"])


def can_correct(doc, scope):
	return (
		op._status(doc) != "paid"
		and (doc["flow"] == "back" or scope.user == "Administrator")
		and op._visible(doc, scope, "mine")
	)


def correct(doc, scope, data):
	op._allow(can_correct(doc, scope))
	new = op._build({**data, "type": doc["type"]}, scope)
	new.update(id=doc["id"], applicant=doc["applicant"], applicant_name=doc["applicant_name"])
	if data.get("proof"):
		new["proof_owner"] = scope.user
	elif doc.get("proof") and data.get("remove_proof") is not True:
		owner = doc.get("proof_owner", doc["applicant"])
		file = op._stored_proof(doc)
		new.update(proof=file.name, file=doc["file"], proof_hash=file.content_hash, proof_owner=owner)
	prepare(new, data, scope, previous=doc)
	return op._save(new, "corrected", previous={k: v for k, v in doc.items() if k != "history"})


def lock_expenses():
	frappe.db.get_value("DocType", op.SOURCE, "name", for_update=True)


def duplicate(doc):
	daily = doc["category"] == "daily"
	if not daily and (not doc.get("basis") or doc["category"] != "other"):
		return
	# The same invoice can be presented again under another payment BU or as a reimbursement.
	lock_expenses()
	table = frappe.qb.DocType(op.SOURCE)
	query = frappe.qb.from_(table).select(
		table.name, table.source_system, table.source_version, table.source_json
	)
	rows = query.where(
		(table.source_system == op.ORIGIN)
		& (table.name != doc["id"])
		& table.source_sheet.isin(["pay", "claim"])
	)
	if not daily:
		rows = rows.where(table.source_company.like("%|" + doc["entity"] + "|%"))

	def identity(d):
		return (
			d.get("entity"),
			d["cur"],
			d["payee"].casefold(),
			d.get("basis", "").casefold(),
			d["parts"][0]["sum"],
		)

	def evidence(d):
		return {i["hash"] for i in d.get("invoices", [])} | (
			{d["proof_hash"]} if d.get("proof_hash") else set()
		)

	files = evidence(doc)
	for row in rows.for_update().run(as_dict=True):
		other = op._open(row)
		if daily and other.get("category") == "daily":
			op._check(
				not files.intersection(evidence(other)),
				"凭证或发票已用于其他日常费用申请，请核对原单",
				"El comprobante o la factura ya figura en otra solicitud de gastos. Revisa el original.",
			)
		op._check(
			not doc.get("basis") or identity(other) != identity(doc),
			"同一收款方、单号和金额已有申请",
			"Ya existe una solicitud con este beneficiario, referencia e importe",
		)


def allocate(doc):
	"""One management allocation for registered principal, without issuing another external payment."""
	from . import business_units as bu

	# Legacy agency orders have their own receipt/cash reconciliation.
	if any(r.get("legacy_agency") for r in doc.get("orders", [])):
		return
	ref = doc["id"]
	key = "BU-" + op._digest("allocation|" + ref.casefold())[:20]
	op._check(not frappe.db.exists(op.SOURCE, key), "付款已分摊", "Pago ya distribuido")
	rows, parts = [], {}
	wage = doc["category"] == "wage"
	note = f"{doc['start']} – {doc['end']}" if wage else ref
	kinds = {2: "utilities", 5: "rent", 12: "water", 13: "power"}
	if doc.get("line_splits"):
		for i, splits in enumerate(doc["line_splits"]):
			category, day, memo, _ = doc["lines"][i]
			for split in splits:
				unit = split["bu"]
				rows.append(
					dict(
						idx=len(rows),
						line=i,
						unit=unit,
						co="" if category in kinds else op.UNITS[unit][0],
						note=memo,
						kind=kinds.get(category, "other"),
						expense_type=category,
						occurred=day,
						files=[],
						proofs=[],
						amount=split["sum"],
					)
				)
	else:
		# Older daily requests only hold a total per BU. Don't guess the split of a mixed bill.
		by_unit = (
			wage
			or bool(doc.get("hours"))
			or (doc["category"] == "daily" and all(r[0] in kinds for r in doc["lines"]))
		)
		for i, r in enumerate(doc["shares"]):
			rows.append(
				dict(
					idx=i,
					unit=r["bu"],
					co="" if by_unit else r["co"],
					note=note,
					kind="other",
					files=[],
					proofs=[],
					amount=r["sum"],
				)
			)
	# A BU debtor chooses a funding company later. Keep existing company settlements for other expenses.
	for row in rows:
		co, unit = row["co"], row["unit"]
		part = parts.setdefault(co or unit, bu._part(co))
		if not co:
			part["unit"] = unit
		part["amount"] += row["amount"]
		if unit == doc["bu"]:
			part["paid"] += row["amount"]
	op._check(sum(r["amount"] for r in rows) == sum(p["sum"] for p in doc["parts"]))
	for part in parts.values():
		part["local"] = part["paid"] == part["amount"]
		part["own"] = part["paid"]
	# Actual fees and spreads belong to the accepted receipt, never the payment estimate.
	allocation = dict(
		id=key,
		type="allocation",
		by_unit=True,
		payer=doc["payer"],
		a=doc["bu"],
		ref=ref,
		payment=ref,
		cur=doc["cur"],
		applicant=doc["applicant"],
		state="posted",
		date=doc["paid_on"],
		rows=rows,
		parts=list(parts.values()),
		note=note,
		total=sum(r["amount"] for r in rows),
		files=[],
		oa=None,
		operation=ref,
		category=doc["category"],
		nature=doc["nature"],
	)
	bu._save(allocation, "accept", operation=ref)
	doc["allocation"] = key
