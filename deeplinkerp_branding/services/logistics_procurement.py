"""Connect one verified international approval to the existing purchasing and receiving flows."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

import frappe
from frappe import _

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load, save_operation

from . import logistics, logistics_orders
from . import procurement_group_items as goods
from . import procurement_service_costs as costs
from . import procurement_sourcing_bulk as bulk
from . import procurement_sourcing_queue as queue
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from . import purchase_source_service as mirror
from .operating_expense_contract import digest
from .procurement_source_kind import placeholder_item_code
from .procurement_sourcing_bulk import _unit


def local_milestones(context):
	from overseas_costing.services.logistics_settlement import runtime

	if runtime.installed():
		source = runtime.Store.frappe().get("source", context["root_source_id"])
		if logistics.official_source(source) and source.get("snapshot") == context.get("source_snapshot"):
			return milestones(source)


def _source(doc, *, required=True):
	if not doc.oa_batch or doc.archive or doc.stage == "已作废":
		frappe.throw(_("请核对钉钉物流来源"))
	context = logistics._approval_context(doc.oa_batch, required=required)
	if context.get("root_kind") != "logistics" or logistics.source_key(context) != doc.oa_root:
		if not required:
			return None
		frappe.throw(_("钉钉审批未通过或来源已变化，请先核对"))
	from overseas_costing.services.logistics_settlement.store import Store

	source = Store.frappe().get("source", context["root_source_id"])
	if (
		not source
		or not context.get("available")
		or source.get("snapshot") != context["source_snapshot"]
		or not logistics.official_source(source)
		or source.get("approval_no") != doc.approval_no
	):
		if not required:
			return None
		frappe.throw(_("请核对钉钉物流来源"))
	return source


def _references(source, *, purchases_only=False):
	from overseas_costing.scripts.import_oa_logistics import extract_linked_purchase_approvals

	from .logistics_merge import purchase_reference

	result = {}
	for ref in extract_linked_purchase_approvals(source["raw"]):
		if purchases_only and not purchase_reference(ref):
			continue
		instance, number = ref.get("source_instance_id"), ref.get("approval_no")
		if instance and number:
			identity = {"corp_id": source["corp"], "process_instance_id": instance}
			result[mirror.contract.oa.application_id(identity)] = (identity, number)
	return result


def _matches(source, original, references):
	sid = original.get(mirror.SOURCE_ID_FIELD)
	return (
		sid in references
		and source.get("source_id") == sid
		and (source.get("oa_identity"), source.get("business_id")) == references[sid]
		and (
			not original.get("process_instance_id")
			or original.process_instance_id == source["oa_identity"]["process_instance_id"]
		)
	)


def _history_evidence(row):
	"""Read numbers from the official relation and uniquely weight-matched original cartons only."""
	from overseas_costing.services.effective_logistics_source import current_source_bundle

	from . import logistics_arrival as arrival
	from . import logistics_merge as merge

	batch = arrival._batch(row)
	if not batch or row.get("arrival_restricted"):
		raise frappe.PermissionError
	source = (current_source_bundle(batch) or {}).get("source")
	if (
		not logistics.official_source(source)
		or source.get("approval_no") != row.get("approval_no")
		or source.get("deleted_at")
		or source.get("invalid")
	):
		return {}
	packed = merge.source_packing(row, source).get("references", {})
	refs = _references(source, purchases_only=True)
	numbers = dict.fromkeys([*(n for _, n in refs.values()), *packed])
	if not frappe.db.exists("DocType", mirror.DOCTYPE):
		return {}
	if not frappe.get_meta(mirror.DOCTYPE).has_field(mirror.SOURCE_FIELD):
		return {}
	version = arrival.packing._digest(batch, source["corp"], source["instance"], row["approval_no"])
	return dict(
		batch=batch,
		corp=source["corp"],
		version=version,
		numbers=list(numbers),
		packed=packed,
		refs=refs,
		review=merge.purchase_review(row),
	)


def _archive_candidates(evidence):
	# Most managed records have a DT-PUR ID in both name and oa_code. Only the original
	# business number within this corporation can resolve a plain packing-list reference.
	names = defaultdict(list)
	for result in frappe.db.sql(
		"""SELECT name, JSON_VALUE(custom_purchase_source_json, '$.business_id') AS number
		     FROM `tabOA Purchase Request`
		    WHERE JSON_VALUE(custom_purchase_source_json, '$.corp_id') = %s
		      AND JSON_VALUE(custom_purchase_source_json, '$.business_id') IN %s""",
		(evidence["corp"], tuple(evidence["numbers"])),
		as_dict=True,
	):
		names[result.number].append(result.name)
	return {n: group[0] for n, group in names.items() if len(group) == 1}


def _archive_original(name, number, evidence):
	from .purchase_payment_service import _quiet_link_errors

	with _quiet_link_errors():
		try:
			doc = mirror._source(name)
		except frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError:
			return None
	facts = mirror._json(doc.get(mirror.SOURCE_FIELD))
	identity = dict(corp_id=evidence["corp"], process_instance_id=doc.process_instance_id)
	if (
		not doc.process_instance_id
		or not facts.get("originator_user_id")
		or facts.get("deleted_at")
		or facts.get("is_reimbursement")
		or facts.get("process_code") not in mirror.contract.PROCESS_CODES
		or not _matches(facts, doc, {mirror.contract.oa.application_id(identity): (identity, number)})
	):
		return None
	direct = {k: v for k, v in evidence["refs"].items() if v[1] == number}
	if direct and (len(direct) != 1 or not _matches(facts, doc, direct)):
		return None
	return doc, facts


def _history_key(evidence):
	from . import logistics_merge as merge
	from . import logistics_packing as packing

	return packing._digest(merge.HISTORY_MARKER, evidence["version"])


def _shipped_codes(row):
	return {str(g.get("item") or "").strip().upper() for g in row["detail"]} - {""}


def record_history(row, *, dry_run=True, checked=None, note=None):
	"""Admin import for verified old shipments. Store ERP references only, never duplicate order data."""
	from . import logistics_arrival as arrival
	from . import logistics_merge as merge
	from . import logistics_packing as packing

	frappe.only_for("System Manager")
	evidence = _history_evidence(row)
	if not evidence or not (evidence["numbers"] or checked):
		return {}
	key, marker = _history_key(evidence), merge.HISTORY_MARKER
	if checked is not None:
		# Internal review only. Require an unchanged, visible consignment and explicit
		# per-order item codes. Never replace an existing approval-wide reference.
		marker = merge.CHECKED_HISTORY
		key = merge.checked_history_key(row, evidence["version"])
		current = arrival._visible(row["key"])
		if (
			not key
			or not checked
			or not note
			or not note.get("zh")
			or not note.get("es")
			or current.get("approval_no") != row.get("approval_no")
			or current.get("arrival_restricted")
			or arrival._batch(current) != evidence["batch"]
			or merge.checked_history_key(current, evidence["version"]) != key
			or set(evidence["numbers"]) - checked.keys()
		):
			frappe.throw(_("历史采购关联有变化，请先核对"))
		checked = {n: sorted({str(c).strip().upper() for c in codes}) for n, codes in checked.items()}
		evidence.update(numbers=list(checked), review=False)
	names = _archive_candidates(evidence)
	shipped = _shipped_codes(row) if checked is not None else set()
	for number in evidence["numbers"]:
		record = number in names and _archive_original(names[number], number, evidence)
		if not record:
			frappe.throw(_("采购原单不唯一或来源未核实，请先核对"))
		if checked is not None:
			facts = record[1]
			codes = {str(i.get("item_code") or "").strip().upper() for i in facts.get("items") or []}
			state = mirror.contract.oa.approval_state(facts.get("status"), facts.get("result"))
			if (
				state not in ("pending", "approved")
				or not checked[number]
				or not set(checked[number]) <= shipped & codes
				or any(placeholder_item_code(c) for c in checked[number])
			):
				frappe.throw(_("采购原单或本票物料不匹配，请先核对"))
	data = dict(orders=names, reference_only=evidence["review"])
	if checked is not None:
		partial = bool(shipped - set().union(*checked.values())) or any(
			not g.get("item") for g in row["detail"]
		)
		data.update(checked=checked, note=note, partial=partial)
	existing = frappe.db.get_value(packing.DOCTYPE, key, "sheet_data")
	if existing and frappe.parse_json(existing) != data:
		frappe.throw(_("历史采购关联有变化，请先核对"))
	if not dry_run and not existing:
		doc = frappe.get_doc(
			doctype=packing.DOCTYPE,
			sheet_key=key,
			source_type=costs.BATCH,
			source_name=evidence["batch"],
			source_row=marker,
			source_version=evidence["version"],
		)
		packing._save_sheet(doc, data, set(), set())
	return dict(numbers=evidence["numbers"], review=evidence["review"], existing=bool(existing))


def _erp_documents(doc):
	from . import purchase_workflow
	from .purchase_payment_service import can_read_fields

	fields = {"company", "supplier", "status", logistics_orders.SCOPE}
	if not frappe.has_permission("Purchase Order", "read") or not can_read_fields("Purchase Order", fields):
		return []
	orders = _orders(doc, rec.key_for("OA", doc.name), mirror._confirmed_company(doc), archive=True)
	result = []
	for order in orders:
		receipt_names = purchase_workflow._order_receipts(frappe.get_doc("Purchase Order", order.name))
		receipts = (
			frappe.get_list(
				"Purchase Receipt",
				filters={"name": ["in", receipt_names], "docstatus": 1, "is_return": 0},
				pluck="name",
				limit=0,
			)
			if receipt_names
			else []
		)
		result.append(dict(name=order.name, status=order.status, receipts=receipts))
	return result


@frappe.whitelist(methods=["GET"])
def history(key: str):
	"""The logistics ledger never advances purchasing, payments or stock by viewing a historical order."""
	from . import logistics_arrival as arrival
	from . import logistics_merge as merge
	from . import logistics_packing as packing

	row = arrival._visible(key)
	evidence = _history_evidence(row)
	if not evidence or not (evidence["numbers"] or row.get("purchase_checked")):
		return dict(orders=[], review=False)
	if not frappe.has_permission(mirror.DOCTYPE, "read"):
		raise frappe.PermissionError
	sheet = (
		merge.checked_history_key(row, evidence["version"])
		if row.get("purchase_checked")
		else _history_key(evidence)
	)
	saved = (
		frappe.db.get_value(packing.DOCTYPE, sheet, "sheet_data") if sheet and packing.available() else None
	)
	index = frappe.parse_json(saved) if saved else {}
	checked = index.get("checked") or {}
	if checked:
		evidence.update(numbers=list(checked), review=False)
	elif not evidence["numbers"]:
		return dict(orders=[], review=True)
	names = index.get("orders") or _archive_candidates(evidence)
	review = bool(evidence["review"] or index.get("reference_only"))
	shipped = _shipped_codes(row)
	orders = []
	for number in evidence["numbers"]:
		record = number in names and _archive_original(names[number], number, evidence)
		if not record:
			orders.append(dict(number=number, unavailable=True))
			continue
		doc, facts = record
		packed = evidence["packed"].get(number) or []
		codes = set(checked.get(number) or packed or shipped)
		fields = ("item_code", "item_name", "specification", "qty", "uom", "rate", "amount", "currency")
		items = [{k: item.get(k) for k in fields} for item in facts.get("items") or []]
		original_codes = set()
		for item in items:
			code = str(item["item_code"] or "").strip().upper()
			original_codes.add(code)
			item["on_shipment"] = not review and code in codes
		orders.append(
			dict(
				number=number,
				name=doc.name,
				date=facts.get("apply_date"),
				applicant=facts.get("originator_user_name"),
				company=mirror._confirmed_company(doc),
				currency=facts.get("currency"),
				amount=facts.get("requested_amount"),
				state=mirror.contract.oa.approval_state(facts.get("status"), facts.get("result")),
				url=mirror.contract.dingtalk_approval_url(
					doc.process_instance_id, identity=facts["oa_identity"]
				),
				items=items,
				packing_lines=len(packed),
				missing=sorted(codes - original_codes) if checked or packed else [],
				documents=_erp_documents(doc),
			)
		)
	return dict(orders=orders, review=review, recorded=bool(saved), note=index.get("note"))


def verify_handoff(shipment, original, company):
	doc = load(shipment, permission="read")
	source = _source(doc)
	facts = mirror._json(original.get(mirror.SOURCE_FIELD))
	if (
		doc.stage != "草稿"
		or source.get("invalid")
		or doc.company != company
		or not _matches(facts, original, _references(source))
	):
		frappe.throw(_("物流与原采购申请不一致，请重新核对"))
	return source


def _same_model(original, master):
	def model(value):
		return (
			bulk._compact(value)
			.removeprefix("圣殿")
			.replace("xiaomi", "xm")
			.replace("redmi", "rm")
			.replace("oppo", "op")
		)

	return bool(original and master and model(original) == model(master))


def _material_plan(source, facts, lines):
	"""Propose only changes backed by the original OA row and the actual consignment."""
	from .purchase_payment_service import _require_fields

	if not source["approved"] or source.get("invalid"):
		return dict(create=[], kits=[], pending=[], version="")
	_require_fields("Purchase Order Item", {"description"}, "Purchase Order")
	specs = read._matching_specs(lines, facts.get("items"))
	counts = Counter(row["source"]["item_code"] for row in lines)
	shipped = defaultdict(list)
	for row in source["goods"]:
		shipped[str(row.get("material_code") or "").strip()].append(row)
	proposals, parts = [], {}
	for line in lines:
		code = line["source"]["item_code"]
		spec = line.get("specification") or specs.get(line["key"])
		if not code or not spec or counts[code] != 1 or len(shipped[code]) != 1:
			continue
		row = shipped[code][0]
		if not line["qty"] or Decimal(str(row.get("quantity") or 0)) != Decimal(str(line["qty"])):
			continue
		if not line["item_code"] and re.fullmatch(r"FL[0-9]{6}", code) and line["item_name"]:
			unit = _unit(line["uom"])
			if unit and _unit(row.get("unit"), {unit: 1}) and bulk._kind(line) == "Material":
				proposals.append(dict(line, specification=spec, uom=unit))
		elif (
			line["item_code"] == code
			and re.fullmatch(r"MBD[12]0[0-9]+", code)
			and line["uom"] == row.get("unit") == "套"
		):
			item = mirror._native("Item", code)
			part = "TPU" if code.startswith("MBD10") else "PC"
			if (
				bulk._item_spec(item) == part
				and spec.upper().endswith("-" + part)
				and _same_model(spec.rsplit("-", 1)[0], item.item_name)
				and _same_model(line["item_name"], item.item_name)
				and _unit("pieza", {item.stock_uom: 1})
				and goods._mould_group(item.item_group)
				and item.is_purchase_item
				and not item.disabled
				and not item.has_variants
			):
				parts[code] = dict(
					key=line["key"],
					code=code,
					part=part,
					unit=item.stock_uom,
					qty=line["qty"],
					name=line["item_name"],
					model=item.item_name,
					spec=spec,
				)
	kits = []
	for code, tpu in parts.items():
		pc = parts.get("MBD20" + code[5:])
		if (
			tpu["part"] == "TPU"
			and pc
			and tpu["qty"] == pc["qty"]
			and tpu["name"]
			and tpu["name"] == pc["name"]
			and tpu["model"] == pc["model"]
		):
			kits.append(dict(qty=tpu["qty"], parts=[tpu, pc]))
	create = _missing_materials(proposals)
	confirmed = {part["code"] for kit in kits for part in kit["parts"]}
	confirmed.update(row["code"] for row in create)
	pending = []
	for line in lines:
		code = line["source"]["item_code"]
		if not code or code in confirmed:
			continue
		if re.fullmatch(r"FL[0-9]{6}", code):
			expected = line.get("specification") or specs.get(line["key"])
			if not line["item_code"]:
				pending.append(dict(key=line["key"], code=code, name=expected, reason="missing"))
				continue
			item = mirror._native("Item", code)
			spec = bulk._item_spec(item)
			if spec and expected and bulk._compact(spec) != bulk._compact(expected):
				pending.append(dict(key=line["key"], code=code, name=expected, model=spec, reason="model"))
			continue
		if not re.fullmatch(r"MBD[12]0[0-9]+", code):
			continue
		item = mirror._native("Item", code) if line["item_code"] else None
		if not item:
			reason = "missing"
		elif not _same_model(line["item_name"], item.item_name):
			reason = "model"
		elif (
			line["uom"] == "套"
			and item.stock_uom != "套"
			and not any(u.uom == "套" and u.conversion_factor for u in item.uoms)
		):
			reason = "unit"
		else:
			continue
		pending.append(
			dict(
				key=line["key"],
				code=code,
				name=line["item_name"],
				model=item.item_name if item else None,
				reason=reason,
			)
		)
	return dict(
		create=create,
		kits=kits,
		pending=pending,
		version=digest([source["snapshot"], facts["source_id"], create, kits, pending])
		if create or kits or pending
		else "",
	)


def _missing_materials(proposals):
	if not proposals or not frappe.has_permission("Item", "create"):
		return []
	groups = frappe.get_list(
		"Item Group", filters={"is_group": 0, "name": ["like", "FL %"]}, pluck="name", limit=2
	)
	if len(groups) != 1:
		return []
	known = bulk._group_identities(proposals)
	# A legacy number can also identify an item outside the buyer's visible catalogue.
	meta = frappe.get_meta("Item")
	fields = [
		f
		for f in ("custom_external_code", "custom_original_identifier_alias", "custom_sku")
		if meta.has_field(f)
	]
	codes = [line["source"]["item_code"] for line in proposals]
	aliases = set()
	if fields:
		for row in frappe.get_all("Item", fields=fields, or_filters={f: ["in", codes] for f in fields}):
			aliases.update(str(row.get(f) or "").strip().upper() for f in fields)
	history = bulk._material_history(proposals)
	matches = bulk._catalogue(proposals, {}, suggest=True, history=history)
	counts = Counter(bulk._identity(line) for line in proposals)
	result = []
	for line in proposals:
		identity, key = bulk._identity(line), line["key"]
		if (
			counts[identity] != 1
			or line["source"]["item_code"] in aliases
			or identity in known
			or history.get(key)
			or any(
				m.get("variant")
				or m.get("same")
				or m.get("case_shade")
				or (m.get("spec") and bulk._compact(m["spec"]) == identity[1])
				for m in matches[key]
			)
		):
			continue
		result.append(
			dict(
				key=key,
				code=line["source"]["item_code"],
				name=line["item_name"],
				spec=line["specification"],
				unit=line["uom"],
				group=groups[0],
			)
		)
	return result


def confirm_materials(source, facts, state, version):
	plan = _material_plan(source, facts, state["lines"])
	if version != plan["version"]:
		frappe.throw(_("物料或物流已变化，请重新核对"))
	if not version:
		return []
	by_key = {line["key"]: line for line in state["lines"]}
	changes = []
	for row in plan["create"]:
		line = by_key[row["key"]]
		line.update(goods_type="Material", specification=row["spec"], uom=row["unit"])
		goods.apply_code(line, "new", row["code"], row["group"], historical_fl=True)
		changes.append(dict(row, mode="original_fl"))
	for kit in plan["kits"]:
		for part in kit["parts"]:
			line = by_key[part["key"]]
			line.update(goods_type="Mould", specification=part["spec"], uom=part["unit"])
			goods.validate_goods(line)
			changes.append(dict(part, mode="mould_component"))
	for row in plan["pending"]:
		line = by_key[row["key"]]
		# A matching number alone cannot establish the model or the set composition.
		line.update(goods_type=bulk._kind(line), item_code=None)
	state["oa_handoff"]["materials"] = plan
	return changes


def _orders(original, key, company, *, archive=False):
	names = set(
		frappe.get_all(
			rec.ORDER_LINK, filters={"parent": key, "parenttype": rec.REQUEST}, pluck="purchase_order"
		)
	)
	if original.purchase_order:
		names.add(original.purchase_order)
	alternatives = [["name", "in", sorted(names)]] if names else []
	meta = frappe.get_meta("Purchase Order")
	for field, value in (("custom_sourcing_request", key), ("custom_oa_purchase_expense", original.name)):
		if meta.has_field(field):
			alternatives.append([field, "=", value])
	if not alternatives:
		return []
	return frappe.get_list(
		"Purchase Order",
		filters={"docstatus": ["<", 2], **({} if archive and not company else {"company": company})},
		or_filters=alternatives,
		fields=["name", "docstatus", "status", logistics_orders.SCOPE],
		limit=0,
	)


def _kit_units(active, shipment, cargo=None):
	if not active or active.get("shipment") != shipment:
		return {}
	units = {}
	for kit in (active.get("materials") or {}).get("kits", []):
		parts = {p["code"]: (p["unit"], kit["qty"]) for p in kit["parts"]}
		if len(parts) == 2 and (cargo is None or all(cargo.get(k) == v for k, v in parts.items())):
			units.update(parts)
	return units


def confirmed_cargo_units(doc):
	"""Read only the kit conversions confirmed for this shipment and the linked ERP order."""
	by_order = defaultdict(dict)
	for line in doc.cargo:
		if line.purchase_order and line.kind == "采购货物":
			by_order[line.purchase_order][line.item_code] = (line.uom, line.qty)
	if not by_order:
		return {}
	links = frappe.get_all(
		rec.ORDER_LINK,
		filters=dict(parenttype=rec.REQUEST, parentfield="orders", purchase_order=["in", list(by_order)]),
		fields=["purchase_order", "parent"],
	)
	units = {}
	for link in links:
		payload = frappe.db.get_value(
			rec.REQUEST, dict(name=link.parent, company=doc.company, source_type="OA"), "payload"
		)
		active = mirror._json(payload).get("oa_handoff") if payload else None
		units[link.purchase_order] = _kit_units(active, doc.name, by_order[link.purchase_order])
	return units


def approved_goods(source):
	"""Only unambiguous, original logistics rows can supply a weight or default quantity."""
	from overseas_costing.services.logistics_settlement.initial_intake import project_initial_logistics_items

	if not source.get("approved") or source.get("invalid"):
		return {}
	index = defaultdict(list)
	for row in project_initial_logistics_items(source)["rows"]:
		index[str(row.get("material_code") or "").strip()].append(row)
	return {
		code: rows[0]
		for code, rows in index.items()
		if code and len(rows) == 1 and rows[0].get("stable_line_key")
	}


def _purchase_rows(doc, source, *, summary=False):
	from .purchase_payment_service import _require_fields

	if not rec.visible(frappe._dict(company=doc.company, source_type="OA")):
		if summary:
			return [], [], []
		frappe.throw(_("无权限"), frappe.PermissionError)
	_require_fields("Purchase Order", {"items", "company", "status", logistics_orders.SCOPE})
	_require_fields(
		"Purchase Order Item", {"item_code", "item_name", "qty", "uom", "received_qty"}, "Purchase Order"
	)
	refs = _references(source)
	if not refs or not frappe.db.exists("DocType", mirror.DOCTYPE):
		return [], [], []
	if not frappe.get_meta(mirror.DOCTYPE).has_field(mirror.SOURCE_ID_FIELD):
		return [], [], []
	requests, choices, requested = [], [], []
	for name in frappe.get_all(
		mirror.DOCTYPE, filters={mirror.SOURCE_ID_FIELD: ["in", list(refs)]}, pluck="name"
	):
		original = frappe.get_doc(mirror.DOCTYPE, name)
		facts = mirror._json(original.get(mirror.SOURCE_FIELD))
		if not _matches(facts, original, refs):
			continue
		company, _due, lines, version, _title = queue.source_facts(original, facts)
		if company != doc.company:
			continue
		if facts.get("is_reimbursement"):
			if summary:
				continue
			requests.append(
				dict(number=facts["business_id"], orders=[], reason=_("报销申请仅供追溯，不能转采购订单"))
			)
			continue
		if not summary and queue.phase_for(facts, lines, shipment=True) != "ready":
			requests.append(
				dict(number=facts["business_id"], orders=[], reason=_("原申请类型或状态不支持货物转单"))
			)
			continue
		key = rec.key_for("OA", name)
		request = frappe.db.get_value(rec.REQUEST, key, ["company", "payload", "eligible"], as_dict=True)
		if request and request.company and request.company != company:
			continue
		orders = _orders(original, key, company)
		state = mirror._json(request.payload) if request else {}
		active = state.get("oa_handoff")
		row = dict(number=facts["business_id"], orders=[dict(name=o.name, status=o.status) for o in orders])
		kit_units = _kit_units(active, doc.name)
		if summary:
			row["review"] = original.get("source_state") == "待复核" or bool(request and not request.eligible)
			if active and active.get("shipment") == doc.name:
				row["request"] = key
				row["demand_pending"] = (state.get("demand_approval") or {}).get("state") == "Pending"
			row["kit_units"] = kit_units
			requests.append(row)
			continue
		for line in lines:
			if not placeholder_item_code(line.get("item_code")) and line.get("qty") and line.get("uom"):
				requested.append(
					dict(
						po_line=(name, line["key"]),
						item_code=line["item_code"].strip(),
						qty=line["qty"],
						uom=line["uom"],
					)
				)
		if active:
			row["request"] = key
			if active.get("shipment") == doc.name and active.get("materials"):
				_require_fields("Purchase Order Item", {"description"}, "Purchase Order")
				row["materials"] = active["materials"]
		elif (
			doc.stage == "草稿"
			and not orders
			and not original.purchase_order
			and not queue._linked_sources([name], include_cancelled=True)
			and rec.can_write()
		):
			row.update(start=queue.LIVE_PREFIX + facts["source_id"][3:], version=version)
			row["materials"] = _material_plan(source, facts, terms.source_lines(lines))
		row["line_count"] = len(lines)
		requests.append(row)
		for order in orders:
			if (
				order.docstatus == 1
				and order.status not in ("Closed", "On Hold", "Cancelled")
				and order.get(logistics_orders.SCOPE) != "本地采购"
			):
				po = logistics_orders.order(order.name, doc.company)
				for item in logistics_orders.available_rows(po)["items"]:
					if item["item_code"] in kit_units:
						item["confirmed_kit"] = kit_units[item["item_code"]]
					choices.append(item)
	return requests, choices, requested


def _match(source, choices):
	totals = defaultdict(Decimal)
	for r in source["goods"]:
		code, unit = str(r.get("material_code") or "").strip(), str(r.get("unit") or "").strip()
		qty = Decimal(str(r.get("quantity") or 0))
		if placeholder_item_code(code) or not unit or not qty.is_finite() or qty <= 0:
			return [], [dict(reason=_("请核实货物编码、单位和数量"))]
		totals[code, unit] += qty
	matched, problems, seen = [], [], set()
	for (code, unit), qty in totals.items():
		candidates = [r for r in choices if r["item_code"] == code]
		rows = [
			r
			for r in candidates
			if _unit(unit, {r["uom"]: 1})
			or (unit == "套" and r.get("confirmed_kit") == (r["uom"], float(qty)))
		]
		if not rows:
			reason = _("单位不一致") if candidates else _("未匹配到物料编码")
		elif len(rows) != 1 or rows[0]["po_line"] in seen:
			reason = _("订单行不唯一")
		elif qty > Decimal(str(rows[0]["qty"])):
			reason = _("本次发货超过订单行可安排数量")
		else:
			seen.add(rows[0]["po_line"])
			matched.append(dict(rows[0], qty=float(qty)))
			matched[-1].pop("confirmed_kit", None)
			continue
		problem = dict(item=code, qty=float(qty), unit=unit, reason=reason)
		if len(candidates) == 1:
			problem.update(expected_qty=candidates[0]["qty"], expected_uom=candidates[0]["uom"])
		problems.append(problem)
	return matched, problems


@frappe.whitelist(methods=["GET"])
def preview(name: str):
	rec.require_buyer()
	doc = load(name, permission="read")
	source = _source(doc)
	if source.get("invalid"):
		frappe.throw(_("请核对钉钉物流来源"))
	requests, choices, requested = _purchase_rows(doc, source)
	eligible = any(not r.get("reason") for r in requests)
	rows, problems = _match(source, choices or requested) if eligible else ([], [])
	if not choices:
		rows = []
	if rows:
		from overseas_costing.services.material_input_service import resolve_effective_quantity

		approved = approved_goods(source)
		for row in rows:
			cargo = approved.get(row["item_code"])
			if cargo and cargo.get("gross_weight_kg"):
				effective = resolve_effective_quantity(cargo)
				weight = Decimal(str(cargo["gross_weight_kg"]))
				if (
					not effective["blocking"]
					and Decimal(effective["quantity"]) == Decimal(str(row["qty"]))
					and weight.is_finite()
					and weight > 0
				):
					row["weight"] = float(weight)
	can_apply = bool(rows and not problems and doc.stage == "草稿" and not doc.cargo)
	return dict(
		requests=requests,
		rows=rows,
		problems=problems,
		comparing_request=not choices and eligible,
		version=digest([source["snapshot"], rows]) if can_apply else "",
	)


@frappe.whitelist(methods=["POST"])
def apply(name: str, modified: str, version: str):
	doc = load(name, modified)
	result = preview(name)
	if not version or version != result["version"]:
		frappe.throw(_("单据已更新，请刷新后重试"))
	for item in result["rows"]:
		doc.append("cargo", item)
	logistics_orders.reserve(doc)
	save_operation(doc)
	return doc.name


def milestones(source):
	from overseas_costing.services.approval_center_tasks import SHANGHAI, parse_dingtalk_time

	result = {"status": source["status"], "invalid": bool(source.get("invalid"))}
	if result["invalid"]:
		result["status"] = _("待核对")
		return result
	raw = source.get("raw") or {}
	# After a transfer the task can lose its title while the executed step retains it.
	steps = [
		op
		for op in raw.get("operationRecords") or []
		if op.get("type") == "EXECUTE_TASK_NORMAL" and op.get("result") == "AGREE"
	]
	for task in [*(raw.get("tasks") or []), *steps]:
		if not isinstance(task, dict):
			continue
		if (task.get("status") or task.get("task_status")) not in (None, "COMPLETED"):
			continue
		label = task.get("taskGroupName") or task.get("task_group_name") or task.get("showName") or ""
		event = None
		if "仓库验货" in label and "入库确认" in label:
			event = "warehouse"
		elif "审核入库" in label:
			event = "review"
		if not event:
			continue
		when = parse_dingtalk_time(task.get("finishTime") or task.get("finish_time") or task.get("date"))
		if when and str(task.get("result") or task.get("task_result")).upper() == "AGREE":
			result[event] = max(result.get(event, ""), when.astimezone(SHANGHAI).strftime("%Y-%m-%d"))
	return result


@frappe.whitelist(methods=["POST"])
def refresh(name: str):
	"""Catch up the batch header from the local OA mirror without importing or posting anything."""
	doc = load(name, permission="read")
	costs._batch(doc.oa_batch, "write")
	source = _source(doc)
	from overseas_costing.services.logistics_settlement import runtime

	runtime.sync_approval_metadata(
		runtime.Store.frappe(), runtime.FrappeLedger(), doc.oa_batch, source, frappe.session.user
	)
	return milestones(source)
