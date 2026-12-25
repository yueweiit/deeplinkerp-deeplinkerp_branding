"""International dispatch: quotes and signatures belong to the shipment, never to a PO."""

import json
import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import unescape

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import now, strip_html, today

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load, save_operation

from . import logistics_mydhl
from . import logistics_orders as orders
from . import operations as op
from .logistics import MODE, WAYPOINTS
from .logistics_packing import _quantity, _text, _tracking, manifest, tracking_date
from .procurement_group_routes import scope_allows


def _spec(line):
	text = unescape(strip_html(line.description or "")).strip()
	return text if text != line.item_name else ""


def cargo_details(doc):
	"""Read PO context for the current viewer, not from untrusted or stale draft fields."""
	rows = [r.as_dict() for r in doc.cargo]
	if doc.transport_data:
		add_purchase_context(rows, prices=True, balances=True)
	return rows


def _balance(line, held, breakdown):
	return dict(
		ordered=line.qty,
		available=float(orders.remaining(line, held)),
		committed={k: float(v) for k, v in breakdown.get(line.name, {}).items()},
		received_qty=line.received_qty or 0,
	)


def _read_prices():
	from .purchase_payment_service import can_read_fields

	return can_read_fields("Purchase Order", {"currency"}) and can_read_fields(
		"Purchase Order Item", {"rate"}, "Purchase Order"
	)


def add_purchase_context(rows, *, demands=False, prices=False, balances=False):
	"""One PO line may be split across shipments. Only use exact, readable links."""
	from .purchase_payment_service import can_read_fields

	wanted = defaultdict(list)
	for row in rows:
		if row.purchase_order and row.po_line:
			wanted[row.purchase_order, row.po_line].append(row)
	if not (
		wanted
		and frappe.has_permission("Purchase Order", "read")
		and can_read_fields("Purchase Order", {"company", "supplier", "items"})
		and can_read_fields("Purchase Order Item", {"description", "item_name"}, "Purchase Order")
	):
		return
	found = defaultdict(list)
	prices = prices and _read_prices()
	fields = ["name", "company", "supplier", "items.name as po_line", "items.item_name", "items.description"]
	show_net = bool(frappe.conf.get("procurement_settlement_start") and demands)
	can_quantities = (balances or show_net) and can_read_fields(
		"Purchase Order Item", {"qty", "received_qty"}, "Purchase Order"
	)
	balances = balances and can_quantities
	if can_quantities:
		fields.extend(["items.qty", "items.received_qty"])
	by_line = {}
	if prices:
		fields.extend(["currency", "items.rate as purchase_rate"])
	for line in frappe.get_list(
		"Purchase Order",
		filters={"name": ["in", list({order for order, _line in wanted})]},
		fields=fields,
		limit=0,
	):
		for row in wanted.get((line.name, line.po_line), ()):
			if row.source_company == line.company and scope_allows(line.company):
				row.update(supplier=line.supplier, spec=_spec(line))
				if can_quantities:
					by_line[line.po_line] = frappe._dict(
						name=line.po_line, qty=line.qty, received_qty=line.received_qty
					)
				if prices:
					row.update(purchase_rate=line.purchase_rate, purchase_currency=line.currency)
				found[line.name].append(row)
	if by_line and show_net:
		from .bu_delivery import net_quantities

		net = net_quantities(list(found))
		for items in found.values():
			for row in items:
				row.order_received = float(net[row.po_line])
				row.order_qty = by_line[row.po_line].qty
	if by_line and balances:
		breakdown = {}
		held = orders.reservations(list(found), breakdown=breakdown)
		for items in found.values():
			for row in items:
				row.update(_balance(by_line[row.po_line], held, breakdown))
	if demands and found:
		_add_demands(found)


def _add_demands(found):
	from . import procurement_sourcing_record as rec
	from .procurement_group_routes import buyer

	if not buyer() or not frappe.db.exists("DocType", rec.ORDER_LINK):
		return
	by_request = defaultdict(list)
	for link in frappe.get_all(
		rec.ORDER_LINK,
		filters={"purchase_order": ["in", list(found)], "parenttype": rec.REQUEST},
		fields=["parent", "purchase_order"],
		limit=0,
	):
		by_request[link.parent].extend(found[link.purchase_order])
	if not by_request:
		return
	for doc in frappe.get_all(
		rec.REQUEST,
		filters={"name": ["in", list(by_request)], "status": "Ordered"},
		fields=[
			"name",
			"title",
			"due_date",
			"company",
			"beneficiary_company",
			"group_request",
			"source_type",
			"source_name",
			"payload",
		],
		limit=0,
	):
		if rec.visible(doc):
			for row in by_request[doc.name]:
				row.update(demand=doc.name, demand_title=doc.title, required_on=doc.due_date)


@frappe.whitelist(methods=["GET"])
def available(search: str = "", company: str = "", start: int = 0):
	frappe.has_permission("DLP Shipment", "create", throw=True)
	breakdown = {}
	rows, physical, held = orders.shipping_candidates(
		company, search=search, drafts=True, breakdown=breakdown
	)
	offset = max(start, 0)
	prices = _read_prices()
	result = []
	for row in rows[offset : offset + 30]:
		po = frappe.get_doc("Purchase Order", row["name"])
		po.check_permission("read")
		items = orders.available_rows(po, held=held, physical=physical)["items"]
		if not items:
			continue
		by_line = {item["po_line"]: item for item in items}
		unavailable = []
		for line in po.items:
			if line.item_code not in physical or line.get("delivered_by_supplier"):
				continue
			item = by_line.get(line.name)
			if item:
				if prices:
					item.update(purchase_rate=line.rate, purchase_currency=po.currency)
				item.update(
					source_company=po.company,
					delivery_company=po.company,
					project=line.get("project") or po.project or "",
				)
			else:
				# Preview only. Never mix these lines into the selectable cargo.
				item = dict(
					po_line=line.name,
					item_code=line.item_code,
					description=line.item_name,
					uom=line.uom,
				)
				unavailable.append(item)
			item.update(idx=line.idx, spec=_spec(line), **_balance(line, held, breakdown))
		result.append(
			dict(
				name=po.name,
				company=po.company,
				supplier=po.supplier,
				docstatus=po.docstatus,
				transaction_date=po.transaction_date,
				items=items,
				unavailable=unavailable,
			)
		)
	return {"orders": result, "more": len(rows) > offset + 30}


def _money(value):
	try:
		amount = Decimal(str(value))
		if amount.is_finite() and 0 <= amount < 10**12 and amount == amount.quantize(Decimal("0.01")):
			return str(amount.quantize(Decimal("0.01")))
	except InvalidOperation:
		pass
	frappe.throw(_("请填写非负金额，最多两位小数"))


def _pricing(row, gross, draft):
	"""An old quote is already a whole-shipment amount. Never multiply it by weight."""
	if "basis" not in row:
		return dict(amount="" if draft and row.get("amount") in ("", None) else _money(row.get("amount")))
	basis = row["basis"]
	op._check(basis in ("shipment", "kg"), "请选择计价方式", "Elige la base de la tarifa")
	weight = str(row.get("weight") or "").strip() if basis == "kg" else ""
	if weight:
		weight = _quantity(weight)
	units = Decimal(weight or str(gross or 0)) if basis == "kg" else Decimal(1)
	rate = "" if draft and row.get("rate") in (None, "") else _money(row.get("rate"))
	extra = _money(row.get("extra") or 0)
	op._check(
		draft or (units > 0 and Decimal(rate) > 0),
		"请核对报价和计费重量",
		"Revisa la tarifa y el peso facturable",
	)
	amount = ""
	if rate and units:
		base = (Decimal(rate) * units).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
		amount = _money(base + Decimal(extra))
		op._check(draft or Decimal(amount) > 0, "报价合计须大于零", "El total debe ser positivo")
	return dict(
		basis=basis,
		weight=weight,
		rate=rate,
		extra=extra,
		amount=amount,
		billed_kg=str(units) if basis == "kg" else "",
	)


def _proposal(data, *, draft=False):
	quotes = data.get("quotes", [])
	index = data.get("recommended")
	reason = str(data.get("recommendation") or "").strip()
	op._check(
		type(index) is int and 0 <= index < len(quotes), "请选择推荐方案", "Elige una oferta recomendada"
	)
	op._check(
		len(reason) <= 500 and (draft or len(quotes) > 1 or reason),
		"单一报价请说明原因，理由限 500 字",
		"Justifica la oferta única (máximo 500 caracteres)",
	)
	rows = data.get("splits")
	op._check(isinstance(rows, list) and 0 < len(rows) <= len(op.UNITS))
	splits = []
	for row in rows:
		op._check(isinstance(row, dict) and isinstance(row.get("bu"), str))
		pct = row.get("pct")
		splits.append(dict(bu=row["bu"], pct="" if draft and pct in ("", None) else _money(pct)))
	if not draft:
		op._check(
			len({r["bu"] for r in splits}) == len(splits)
			and all(r["bu"] in op.UNITS and Decimal(r["pct"]) > 0 for r in splits)
			and sum(Decimal(r["pct"]) for r in splits) == 100,
			"请选择不同的承担 BU，分摊比例须为正且合计 100%",
			"Elige BU distintas con porcentajes positivos que sumen 100 %",
		)
	return dict(recommended=index, recommendation=reason, splits=splits)


def allocate_freight(splits, cents):
	"""Round cumulative shares, so even the last cent belongs to exactly one BU."""
	result = []
	percent = previous = 0
	for row in splits:
		percent += int(Decimal(row["pct"]) * 100)
		target = (cents * percent + 5000) // 10000
		result.append(dict(bu=row["bu"], sum=target - previous))
		previous = target
	return result


def _quotes(rows, name, *, draft=False, gross=0):
	op._check(isinstance(rows, list) and len(rows) <= 50 and all(isinstance(r, dict) for r in rows))
	result = []
	for r in rows:
		if (
			draft
			and "basis" not in r
			and not (
				r.get("carrier")
				or r.get("days")
				or r.get("amount") not in ("", None)
				or r.get("included")
				or r.get("attachment")
			)
		):
			continue
		carrier = str(r.get("carrier") or "").strip()
		if r.get("mode") not in MODE.values() or len(carrier) > 140 or (not draft and not carrier):
			frappe.throw(_("请填写运输方式和承运商"))
		days = "" if r.get("days") is None else str(r["days"]).strip()
		if not frappe.db.exists("Currency", str(r.get("currency") or "-")) or (
			days and not (len(days) <= 4 and days.isascii() and days.isdigit() and 0 < int(days) <= 3650)
		):
			frappe.throw(_("请核对币种，参考天数可留空或填 1 至 3650 的整数"))
		file = r.get("attachment")
		if file:
			if not name or not frappe.db.exists(
				"File",
				{
					"file_url": file,
					"is_private": 1,
					"attached_to_doctype": "DLP Shipment",
					"attached_to_name": name,
				},
			):
				frappe.throw(_("请上传本票私有附件"))
		result.append(
			dict(
				mode=r["mode"],
				carrier=carrier,
				days=int(days) if days else "",
				**_pricing(r, gross, draft),
				currency=r["currency"],
				included=str(r.get("included") or ""),
				attachment=file,
			)
		)
	return result


@frappe.whitelist(methods=["POST"])
def save(payload: dict | str, name: str = "", modified: str = ""):
	payload = frappe.parse_json(payload)
	doc = load(name, modified) if name else frappe.new_doc("DLP Shipment")
	if name and (
		doc.stage != "草稿" or doc.owner != frappe.session.user or not doc.transport_data or doc.archive
	):
		frappe.throw(_("仅申请人可以修改物流申请草稿"), frappe.PermissionError)
	if name:
		doc.company = payload.get("company", doc.company)
	else:
		doc.company = payload["company"]
		doc.check_permission("create")
	if not scope_allows(doc.company):
		frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
	cargo = []
	sources = {}
	for row in payload.get("cargo", []):
		company = row.get("delivery_company") or doc.company
		if not scope_allows(company):
			frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
		item = {key: row.get(key) for key in ("volume", "project", "department", "purpose")}
		item["qty"] = float(_quantity(str(row.get("qty", ""))))
		item.update(delivery_company=company)
		if row.get("purchase_order"):
			# Older editors sent a typed purpose as a Project link.
			project = (row.get("project") or "").strip()
			if project and not frappe.db.exists("Project", project):
				if not item["purpose"]:
					item["purpose"] = project
				project = ""
			item["project"] = project
			key = row["purchase_order"]
			if key not in sources:
				sources[key] = orders.order(key, allow_draft=True)
			po = sources[key]
			line = next((i for i in po.items if i.name == row["po_line"]), None)
			if not line or line.item_code != row["item_code"] or line.uom != row["uom"]:
				frappe.throw(_("采购明细已变化，请重新选择"))
			item.update(
				kind="采购货物",
				purchase_order=po.name,
				po_line=line.name,
				item_code=line.item_code,
				description=line.item_name,
				uom=line.uom,
				source_company=po.company,
			)
		else:
			item.update(
				kind="样品",
				receive_mode="直接签收",
				receiver=row.get("receiver"),
				description=row.get("description"),
				uom=row.get("uom"),
			)
		cargo.append(item)
	doc.set("cargo", cargo)
	for k in ("origin", "destination", "depart_on", "plan", "remarks"):
		doc.set(k, payload.get(k) or None)
	packing, doc.gross_kg = manifest(payload.get("packing", []), doc.cargo)
	doc.boxes = len(packing)
	previous = json.loads(doc.transport_data or "{}")
	quotes = _quotes(payload.get("quotes", []), name, draft=True, gross=doc.gross_kg)
	proposal = {}
	if (
		"splits" in previous
		or "recommended" in payload
		or "splits" in payload
		or any("basis" in q for q in quotes)
	):
		op._check(
			all("basis" in q for q in quotes),
			"请刷新页面后重新填写报价",
			"Actualiza la página y revisa las ofertas",
		)
		proposal = _proposal({**payload, "quotes": quotes}, draft=True)
	doc.mode = quotes[proposal.get("recommended", 0)]["mode"] if quotes else "快递"
	doc.transport_data = json.dumps(
		dict(
			**proposal,
			**logistics_mydhl.shipment_quote(payload.get("customs"), doc.cargo, packing, quotes, previous),
			quotes=quotes,
			packing=packing,
			purpose=payload.get("purpose"),
			history=previous.get("history", []),
			**{key: previous[key] for key in ("wanted", "business_type") if key in previous},
		),
		ensure_ascii=False,
	)
	save_operation(doc)
	return doc.name


def can_dispatch(doc, data):
	"""The caller also checks shipment write access, including all cargo companies."""
	if (
		not doc.transport_data
		or doc.archive
		or doc.oa_root
		or doc.oa_batch
		or doc.approval != "已通过"
		or doc.delivered_on
		or data.get("choice") is None
		or doc.stage not in ("待发货", "运输中", "已到港", "清关中", "派送中")
	):
		return False
	return frappe.session.user in ("Administrator", doc.owner, doc.responsible) or bool(
		{"Purchase User", "Purchase Manager", "Logistics User", "Logistics Manager"} & set(frappe.get_roles())
	)


DISPATCH_DATES = ("departed_on", "handoff_on", "eta", "booked_on", "loaded_on", "eta_port")


def _dispatch_keys(mode):
	keys = {"tracking", "forwarder", "carrier", "handoff_on", "eta", "invoice", "chargeable_kg", "memo"}
	if mode.startswith(("海运", "空运")):
		keys.update(("bill", "port_from", "port_to", "eta_port", "customs_agent"))
	if mode.startswith("海运"):
		keys.update(("containers", "seal", "container_type", "booked_on", "loaded_on", "vessel", "free_days"))
	elif mode.startswith("空运"):
		keys.add("flight")
	return keys


def dispatch_fields(doc, data):
	quote = data["quotes"][data["choice"]]
	extra = data.get("shipping", {})
	values = {k: extra.get(k, doc.get(k)) for k in _dispatch_keys(doc.mode)}
	values["chargeable_kg"] = values["chargeable_kg"] or quote.get("billed_kg") or ""
	if doc.stage == "待发货":
		if doc.mode == "快递" and values["carrier"] == "中外运-敦豪广东分公司":
			values["carrier"] = "DHL"
		values["estimate"] = quote["amount"]
		values.update(data.get("dispatch_draft", {}))
	else:
		values["date"] = doc.departed_on
	return values


@frappe.whitelist(methods=["POST"])
@rate_limit(key="name", limit=12, seconds=60)
def dispatch_dates(name: str, modified: str, tracking: str):
	from .logistics_mydhl import dispatch_preview

	# Do not hold a shipment write lock while waiting for the carrier.
	doc = load(name, modified, permission="read")
	doc.check_permission("write")
	data = json.loads(doc.transport_data or "{}")
	if doc.stage != "待发货" or doc.mode != "快递" or not can_dispatch(doc, data):
		frappe.throw(_("仅可查询有权登记的待发货快递单"), frappe.PermissionError)
	if not re.search(r"\bDHL\b", dispatch_fields(doc, data)["carrier"] or "", re.I):
		return {"error": "carrier"}
	return dispatch_preview(tracking)


def _dispatch_values(doc, data, changes, *, confirming=False, correcting=False):
	if not can_dispatch(doc, data):
		frappe.throw(_("仅限有权限的人员登记已通过审批且未到厂的物流单"), frappe.PermissionError)
	if not isinstance(changes, dict):
		frappe.throw(_("请核对发货资料"))
	pending = doc.stage == "待发货"
	current = dispatch_fields(doc, data)
	fields = {}
	submitted = changes.keys() | data.get("dispatch_draft", {}).keys()
	if pending:
		submitted.update(("carrier", "chargeable_kg"))
	for key in _dispatch_keys(doc.mode) & submitted:
		value = changes.get(key, current[key])
		value = _text(value if value is not None else "")
		if key in ("tracking", "bill", "containers"):
			numbers = [line.strip() for line in value.splitlines() if line.strip()]
			if (key == "bill" and len(numbers) > 1) or len(set(n.upper() for n in numbers)) != len(numbers):
				frappe.throw(_("请核对单号，不能重复填写"))
			for number in numbers:
				if number.casefold() == doc.name.casefold():
					frappe.throw(_("请填写承运商单号，不能用物流申请单号代替"))
				_tracking({}, {}, {"tracking": number}, approval_no=doc.approval_no)
			value = "\n".join(numbers)
		elif key == "free_days":
			if value and not (value.isascii() and value.isdigit() and len(value) <= 5):
				frappe.throw(_("免柜天数请填非负整数"))
		elif key == "chargeable_kg":
			value = _quantity(value) if value else ""
		elif value and key in DISPATCH_DATES:
			value = tracking_date(value)
		elif len(value) > (2000 if key == "memo" else 140):
			frappe.throw(_("发货资料过长，请核对"))
		if not pending and key in ("tracking", "bill", "containers", "carrier", "forwarder"):
			if current[key] and value != current[key] and not (correcting and key == "tracking"):
				frappe.throw(_("已发货的单号、承运商和货代不可在此替换"))
		fields[key] = value
	if pending:
		estimate = _money(changes.get("estimate", current["estimate"]))
		if estimate != current["estimate"]:
			if frappe.session.user != doc.owner:
				frappe.throw(_("只有申请人可以调整预估运费"), frappe.PermissionError)
			if not confirming:
				frappe.throw(_("运费差异请在确认发货时填写，暂存时请保留原报价"))
		if confirming:
			fields["estimate"] = estimate
		draft_date = changes.get("date", current.get("date"))
		if draft_date and not confirming:
			fields["date"] = tracking_date(_text(draft_date))
		# Retain provenance so replacing a saved draft guide only clears suggested dates.
		suggested = changes.get("dhl_fields")
		if not confirming and isinstance(suggested, list) and doc.mode == "快递" and fields.get("tracking"):
			fields["dhl_fields"] = [
				k for k in ("date", "handoff_on", "eta") if k in suggested and fields.get(k)
			]
	elif "date" in changes:
		# Once dispatched, correct the actual departure on the shipment, never its planned date.
		fields["departed_on"] = tracking_date(_text(changes["date"]))
	return fields


def _record_shipping(doc, data, fields):
	# Keep the approved vendor used for freight payments independent of tracking labels.
	extra = data.setdefault("shipping", {})
	if fields.get("carrier") and fields["carrier"] != doc.carrier:
		extra.setdefault("forwarder", doc.forwarder or "")
		doc.forwarder = doc.forwarder or doc.carrier
	for key, value in fields.items():
		if key in ("forwarder", "memo", "seal", "container_type", "flight", "vessel"):
			extra[key] = value
		elif key == "carrier":
			doc.carrier = value or doc.carrier
		elif key not in ("date", "estimate"):
			doc.set(key, value or None)
	data.pop("dispatch_draft", None)


@frappe.whitelist(methods=["POST"])
def save_dispatch(name: str, modified: str, fields: dict | str, previous_tracking: str = ""):
	doc = load(name, modified)
	data = json.loads(doc.transport_data or "{}")
	changes = frappe.parse_json(fields)
	values = _dispatch_values(doc, data, changes, correcting=bool(previous_tracking))
	pending = doc.stage == "待发货"
	if previous_tracking:
		from . import logistics_arrival as arrival
		from .logistics_payables import guard_withdrawal

		if (
			pending
			or set(changes) != {"tracking"}
			or not values.get("tracking")
			or previous_tracking != doc.tracking
		):
			frappe.throw(_("请刷新后核对原运单号和新运单号"))
		if previous_tracking == values["tracking"]:
			return doc.stage
		if (
			doc.cost_batch
			or doc.receipts
			or frappe.db.exists(arrival.packing.DOCTYPE, arrival._id({"key": "shipment:" + name}))
		):
			frappe.throw(_("本票已有核算批次或收货记录，请先核对原单"))
		guard_withdrawal(name)
		# Scans are keyed to the old guide. The carrier cache can still serve other tickets.
		data.pop("scans", None)
	date_changes = {}
	if pending:
		# A printed label must not send an unshipped parcel to a carrier or consume stock.
		data["dispatch_draft"] = values
	else:
		for key in DISPATCH_DATES:
			if key in values:
				before = str(doc.get(key) or "")
				if before != values[key]:
					date_changes[key] = [before, values[key]]
		if not date_changes and values.keys() <= set(DISPATCH_DATES):
			return doc.stage
		_record_shipping(doc, data, values)
	data["history"].append(
		dict(
			action="waybill_corrected"
			if previous_tracking
			else "dispatch_saved"
			if pending
			else "shipping_updated",
			**({"previous_tracking": previous_tracking} if previous_tracking else {}),
			**({"date_changes": date_changes} if date_changes else {}),
			actor=frappe.session.user,
			at=now(),
			date=today(),
			tracking=values.get("tracking") or values.get("bill") or values.get("containers"),
		)
	)
	doc.transport_data = json.dumps(data, ensure_ascii=False)
	save_operation(doc)
	return doc.stage


def apply_action(doc, action, options, reason, date, *, proxy_for=None):
	options = frappe.parse_json(options)
	data = json.loads(doc.transport_data)
	if action == "request" and doc.owner != frappe.session.user:
		frappe.throw(_("仅限本票申请人"), frappe.PermissionError)
	if action in ("request", "withdraw", "void"):
		data.pop("dispatch_draft", None)
	if action == "request":
		packing, gross = manifest(data["packing"], doc.cargo, complete=True)
		data["packing"] = packing
		data.pop("choice", None)
		if not (doc.origin and doc.destination and doc.depart_on and data["quotes"]):
			frappe.throw(_("请补齐收寄信息、计划发货日和报价"))
		data["quotes"] = _quotes(data["quotes"], doc.name, gross=gross)
		if "splits" in data:
			_proposal(data)
	elif action == "approve":
		index = options.get("choice")
		if type(index) is not int or not 0 <= index < len(data["quotes"]):
			frappe.throw(_("请选择运输方案"))
		quote = data["quotes"][index]
		data["choice"] = index
		if "splits" in data:
			data["allocation"] = allocate_freight(data["splits"], int(Decimal(quote["amount"]) * 100))
		doc.mode, doc.carrier, doc.ddp_terms = quote["mode"], quote["carrier"], quote["included"]
	elif action == "withdraw":
		data.pop("choice", None)
		data.pop("allocation", None)
		doc.ddp_terms = None
		doc.carrier = None
	elif action == "运输中":
		if doc.stage != "待发货" or data.get("choice") is None:
			frappe.throw(_("物流状态已改变，请刷新后重试"))
		quote = data["quotes"][data["choice"]]
		values = _dispatch_values(doc, data, options, confirming=True)
		estimate = values["estimate"]
		if estimate != quote["amount"] and not reason.strip():
			frappe.throw(_("请说明预估运费与报价的差异"))
		data["estimate"] = estimate
		_record_shipping(doc, data, values)
		if doc.mode == "海运" and not (doc.bill or doc.containers):
			frappe.throw(_("请填写提单号或柜号"))
		if doc.mode == "快递" and not doc.tracking:
			frappe.throw(_("请填写运单号"))
		if estimate != quote["amount"]:
			from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

			enqueue_create_notification(
				[doc.decided_by],
				{
					"type": "Alert",
					"document_type": doc.doctype,
					"document_name": doc.name,
					"subject": _("预估运费变动")
					+ f" · {doc.name}: {quote['amount']} → {estimate} {quote['currency']}",
					"from_user": frappe.session.user,
				},
			)
	event = dict(
		action=action, actor=frappe.session.user, at=now(), date=date or today(), note=reason.strip()
	)
	if proxy_for:
		event.update(proxy_for=proxy_for, date=today())
	if action in ("approve", "request"):
		event.update(
			{k: data[k] for k in ("recommended", "recommendation", "splits", "allocation") if k in data}
		)
		event.update(
			quotes=data["quotes"],
			choice=data.get("choice"),
			packing=data["packing"],
			cargo=[
				dict(
					order=r.purchase_order,
					item=r.item_code or r.description,
					qty=r.qty,
					company=r.delivery_company,
					uom=r.uom,
				)
				for r in doc.cargo
			],
		)
	if action in WAYPOINTS:
		event["tracking"] = doc.tracking or doc.bill or doc.containers
	data["history"].append(event)
	doc.transport_data = json.dumps(data, ensure_ascii=False)


def configure_group_tiffany(preview=1):
	"""One-off administrator setup. Never overwrite a subsequent assignment on migration."""
	from . import approval_flows
	from . import procurement_group_routes as routes

	current = routes.get_flow(routes.LOGISTICS_GROUP, "Logistics")
	users = [u.name for u in current["people"] if "tiffany" in (u.full_name or "").casefold()]
	if len(users) != 1 or not all(
		approval_flows.eligible(c, "Logistics", users[0])
		for c in ("YUEWEI MX", "YW MOLDES", "YW 中国共享中心")
	):
		frappe.throw(_("请核对独立物流审批人 Tiffany"))
	if current.get("approve") and current.get("approve") != users:
		frappe.throw(_("审批配置已变更，请手工核对"))
	if not int(preview) and not current.get("approve"):
		routes.set_flow(
			routes.LOGISTICS_GROUP, "Logistics", json.dumps({"approve": users}), current.get("version", "")
		)
	return {"selected": users, "preview": bool(int(preview))}
