"""Bridge native shipment rows to the existing overseas workbench and its versions."""

import json
from decimal import Decimal

import frappe
from frappe import _

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load, save_operation

from . import procurement_service_costs as costs
from .logistics import MODE, missing_cost_lines
from .logistics_orders import check_packing_weight


@frappe.whitelist(methods=["POST"])
def add_fee_document(
	batch: str, version: str, key: str, attachment: str, edit_token: str, expected_modified: str
):
	"""Append one private, manually registered document to the current fee, without changing the amount."""
	from overseas_costing.services import fee_service as fees
	from overseas_costing.services.effective_source_values import batch_source_context

	batch = costs._batch(batch)
	ctx = batch_source_context(batch, version, lock=True)
	batch = costs._batch(batch, "write")
	fees._assert_write_context(batch, version, edit_token, expected_modified)
	b = frappe.db.get_value(costs.BATCH, batch, ["current_version", "transport_mode"], as_dict=True)
	if b.current_version != version or _shared_approval(batch):
		frappe.throw(_("请核对批次及凭证归属"))
	row = frappe.get_doc("Overseas Cost Attachment", attachment)
	row.check_permission("read")
	if (
		row.batch != batch
		or row.version != version
		or row.source_type != "Manual"
		or not frappe.db.exists(
			"File",
			dict(
				is_private=1,
				file_url=row.file_url,
				attached_to_doctype=row.doctype,
				attached_to_name=row.name,
			),
		)
	):
		frappe.throw(_("请选择本批次的私有附件"))
	rows = fees.compose_fee_worklist_rows(
		fees._query_rules(batch, version), b.transport_mode, source_context=ctx
	)
	found = [r for r in rows if r.get("logical_fee_key") == key and fees.fee_is_active(r)]
	if len(found) != 1 or found[0].get("is_final"):
		frappe.throw(_("请核对费用来源"))
	rule = fees.materialize_fee_rule(batch, version, key)
	return fees.link_pending_document(
		rule, row.as_dict(), found[0].get("required_evidence_role") or "expense_invoice"
	)


def _shared_approval(batch):
	from . import logistics_packing as packing

	return packing.available() and bool(
		frappe.db.sql(
			"""select name from `tabDLP Packing Sheet`
		   where source_type='File' and json_value(sheet_data, '$.decision.link')=%s
		   and json_value(sheet_data, '$.decision.oa.shared') in ('1', 'true') limit 1""",
			("batch:" + batch,),
		)
	)


def accepts_fee_import(batch, version, bundle):
	"""Only open, unshared batches whose original logistics source is still current."""
	from overseas_costing.services.edit_session_service import lock_is_active

	from .logistics import official_source

	header, source, ctx = bundle["batch"], bundle.get("source") or {}, bundle["context"]
	# An ERP-created batch has no approval. Only its own explicitly typed manual files are eligible.
	manual = (
		header.get("source_type") == "manual"
		and not source
		and not any(
			header.get(field) for field in ("source_corp_id", "source_instance_id", "source_approval_no")
		)
	)
	if (
		ctx.get("invalid")
		or ctx.get("root_kind") != "logistics"
		or bundle.get("binding")
		or header.get("current_version") != version
		or header.get("confirm_status") != "Pending"
		or (bundle.get("version") or {}).get("status") != "Active"
		or header.get("is_locked")
		or header.get("status") in ("Confirmed", "Written Back")
		or _shared_approval(batch)
	):
		return False
	if not manual and (
		not official_source(source)
		or not ctx.get("available")
		or source.get("snapshot") != ctx.get("source_snapshot")
		or not source.get("snapshot")
		or ctx.get("root_source_id") != source.get("id")
		or source.get("deleted_at")
		or not (source.get("approved") or source.get("status") == "RUNNING")
		or (source.get("corp"), source.get("instance"), source.get("approval_no"))
		!= (header.get("source_corp_id"), header.get("source_instance_id"), header.get("source_approval_no"))
	):
		return False
	return not lock_is_active(header)


def prepare_fees(batch, version, *, dry_run=False, bundle=None):
	"""Fill gaps only. Caller owns the transaction, including the source and batch locks."""
	from overseas_costing.scripts import import_oa_logistics as importer
	from overseas_costing.services import effective_logistics_source as sources
	from overseas_costing.services import fee_service as fees
	from overseas_costing.services import oa_fee_backfill_service as oa
	from overseas_costing.services.logistics_settlement.fee_policy import is_final

	result = dict(created=0, linked=0, references=[])
	if not version or not costs.can_access("write", batch):
		return result
	if bundle is None:
		bundle = sources.current_source_bundle(batch, version, lock=not dry_run)
	if not bundle or not accepts_fee_import(batch, version, bundle):
		return result
	header, source, ctx = bundle["batch"], bundle.get("source") or {}, bundle["context"]
	manual = not source
	mode = header.get("transport_mode")
	if not fees.resolve_transport_mode(mode):
		return result
	rules = fees._query_rules(batch, version)
	# A payment allocation can cover several logical charges. Do not add its quote a second time.
	if not manual and not (ctx.get("freight") or {}).get("selected") and not any(is_final(r) for r in rules):
		fields = dict(form_fields=source.get("fields") or {}, transport_mode=mode)
		saved = {fees.map_historical_fee_key(r, mode) for r in rules}
		missing = [
			r
			for r in importer.extract_logistics_fees_from_approval(fields)
			if r["logical_fee_key"] not in saved and float(r["amount"]) > 0
		]
		if missing:
			if dry_run:
				result["created"] = len(missing)
				result["estimates"] = {r["logical_fee_key"]: r for r in missing}
			else:
				update = oa.backfill_missing_oa_fees(batch, version, bundle=bundle, include_zero=False)
				if not update["ok"]:
					frappe.throw(update["message"] or _("请核对费用来源"))
				result["created"] = update["created_count"]
	if frappe.has_permission("Overseas Cost Attachment", "read"):
		for key, row, role in oa.pending_documents(batch, version, mode, None if manual else bundle):
			# A rate notice supports an estimate, but cannot certify a bill or replace a default zero.
			if key == "express_surcharge" and row.source_type == "OA":
				result["references"].append(dict(key=key, attachment=row.name))
				continue
			if dry_run:
				result["linked"] += 1
				continue
			rule = fees.materialize_fee_rule(batch, version, key)
			link = fees.link_pending_document(rule, row, role)
			result["linked"] += int(link["action"] == "created")
	return result


def receiving_slots(mode):
	"""Use the workbench's ordered fee templates and preserve the original receipt slot names."""
	from overseas_costing.services import fee_service as fees

	if not fees.resolve_transport_mode(mode):
		return {}
	aliases = {
		fees.primary_freight_definition(mode)["logical_fee_key"]: "bill",
		"customs_clearance_fee": "clearance_fee",
		"import_tax": "tax_certificate",
	}
	slots = {}
	for row in fees.build_default_fee_templates(mode):
		key = row["logical_fee_key"]
		slots[key] = (aliases.get(key, key), row["expense_category"])
	return slots


def receiving_fees(batch, version, *, lock=False):
	"""Read the current cost rows without persisting estimates or default zeroes."""
	from overseas_costing.services import edit_session_service
	from overseas_costing.services import fee_service as fees
	from overseas_costing.services.effective_logistics_source import current_source_bundle
	from overseas_costing.services.logistics_settlement.fee_policy import is_final

	from .logistics_packing import _digest

	bundle = current_source_bundle(batch, version, lock=lock)
	if not bundle:
		return {}, {}
	header, ctx = bundle["batch"], bundle["context"]
	mode = header.get("transport_mode")
	if (
		header.get("current_version") != version
		or not fees.resolve_transport_mode(mode)
		or ctx.get("invalid")
		or (bundle.get("source") and not ctx.get("available"))
		or _shared_approval(batch)
	):
		return {}, {}
	writable = (
		header.get("confirm_status") == "Pending"
		and (bundle.get("version") or {}).get("status") == "Active"
		and header.get("status") not in ("Confirmed", "Written Back")
		and not header.get("is_locked")
		and not edit_session_service.lock_is_active(header)
		and not (ctx.get("root_kind") == "expense" and not ctx.get("separate_adoption"))
	)
	slots = receiving_slots(mode)
	rules = fees._query_rules(batch, version)
	rows = fees.compose_fee_worklist_rows(rules, mode, source_context=ctx)
	# Show a new OA quote before the first cost workspace visit, without writing on a GET.
	intake = prepare_fees(batch, version, dry_run=True, bundle=bundle) if writable else {}
	quotes = intake.get("estimates", {})
	values, editable = {}, {}
	for fee in rows:
		key = fee["logical_fee_key"]
		if not fees.fee_is_active(fee) or fee.get("duplicate_rule_names"):
			continue
		if fees.is_other_fee_key(key):
			slot = key
		elif key in slots:
			slot = slots[key][0]
		else:
			continue
		quote = quotes.get(key)
		status = "ESTIMATED" if quote else fee["amount_status"]
		if (
			writable
			and status in ("ESTIMATED", "MISSING")
			and not is_final(fee)
			and not fee.get("source_binding_id")
		):
			editable[slot] = fee
		source = quote or fee
		values[slot] = dict(
			amount=source.get("applied_amount", source.get("amount"))
			if status in ("ESTIMATED", "ACTUAL")
			else "",
			currency=source.get("currency") or "RMB",
			status=status,
			editable=slot in editable,
		)
		if key not in slots:
			values[slot]["label"] = fee["expense_category"]
	# The drawer uses the same custom fee rows for all supported transport modes.
	revision = _digest(batch, version, header["modified"], ctx.get("fingerprint"), values, editable, writable)
	return dict(
		revision=revision, values=values, can_add_local=writable, references=intake.get("references", [])
	), editable


def save_receiving_fees(batch, version, revision, amounts, *, origin="", verified=False, included=None):
	"""Use one short lease and one request transaction for all edited amounts."""
	from overseas_costing.services import edit_session_service as sessions
	from overseas_costing.services import fee_service as fees

	view, editable = receiving_fees(batch, version, lock=True)
	costs._batch(batch, "write")
	if verified:
		fees.require_fee_verifier()
		if not origin or amounts.keys() - editable.keys():
			frappe.throw(_("只能核实本批次已有的费用项目。"))
	if not revision or view.get("revision") != revision:
		frappe.throw(_("费用已变更或正在核对，请重新打开运单"))
	if included and (
		verified
		or not origin
		or included.keys() - editable.keys()
		or included.keys() & amounts.keys()
		or set(included.values()) - amounts.keys()
	):
		frappe.throw(_("费用已变更或正在核对，请重新打开运单"))
	new_keys = amounts.keys() - editable.keys()
	if new_keys:
		# Retired, locked or source-managed rows must never be recreated as new local charges.
		if not view.get("can_add_local") or any(
			key != key.strip() or not key.startswith("other_custom:") or not fees.is_other_fee_key(key)
			for key in new_keys
		):
			frappe.throw(_("费用已变更或正在核对，请重新打开运单"))
		rules = fees._query_rules(batch, version)
		if any(r.logical_fee_key in new_keys for r in rules):
			frappe.throw(_("费用已变更或正在核对，请重新打开运单"))
		priority = max([100, *(int(r.priority_no or 0) for r in rules)])
		for key in amounts:
			if key in new_keys:
				priority += 1
				editable[key] = dict(logical_fee_key=key, priority_no=priority)
	lease = sessions.acquire_edit_session(batch)
	if not lease["ok"]:
		frappe.throw(lease["message"])
	token, modified = lease["edit_token"], lease["modified"]
	try:
		for slot, change in amounts.items():
			payload = dict(
				editable[slot],
				amount=change["amount"],
				currency=change["currency"],
				amount_status="ACTUAL" if verified else "ESTIMATED",
			)
			if "label" in change:
				payload["expense_category"] = change["label"]
			if included and slot in included.values():
				payload.update(allocation_basis="goods_value", basis_field="goods_value")
			if origin:
				previous = payload.get("remark") if verified else None
				payload["remark"] = "\n".join(value for value in (previous, origin) if value)
			result = fees.save_fee(batch, version, payload, token, str(modified), commit=False)
			modified = result["batch_modified"]
		# Save covered components under the same lease as the combined amount.
		for slot, combined in (included or {}).items():
			reason = origin + " · 已包含于" + amounts[combined]["label"]
			payload = dict(
				editable[slot],
				amount=0,
				amount_status="INCLUDED",
				included_in_fee_key=combined,
				remark=reason,
				status_change_reason=reason,
			)
			result = fees.save_fee(batch, version, payload, token, str(modified), commit=False)
			modified = result["batch_modified"]
	finally:
		sessions.release_edit_session(batch, token)
	return receiving_fees(batch, version)[0]


@frappe.whitelist(methods=["POST"])
def open_workspace(batch_name: str, page: int = 1, page_length: int = 200):
	"""Open the current version in one round trip. Ordinary GETs remain read-only."""
	from overseas_costing.api import material_fee_workspace as workspace
	from overseas_costing.services.fee_service import can_verify_fees

	from . import logistics_fee_links

	batch = costs._batch(batch_name)
	version = frappe.db.get_value(costs.BATCH, batch, "current_version")
	changes = prepare_fees(batch, version)
	# Release settlement locks before the native snapshot builder starts its own transaction.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	read = workspace.refresh_snapshot if changes["created"] or changes["linked"] else workspace.get_snapshot
	snapshot = read(batch, version, page, page_length)
	return {
		**snapshot,
		"can_verify_fees": can_verify_fees(),
		"fee_intake": changes,
		"fee_links": logistics_fee_links.visible(batch=batch),
		"can_add_document": costs.can_access("write", batch)
		and not _shared_approval(batch)
		and frappe.has_permission("Overseas Cost Attachment", "create")
		and frappe.has_permission("File", "create"),
	}


@frappe.whitelist(methods=["POST"])
def connect(name: str, modified: str, batch: str = ""):
	doc = load(name, modified, permission="read")
	if not costs.can_access("write") or not frappe.has_permission("DLP Shipment", "read", doc=doc):
		frappe.throw(_("无核算权限"), frappe.PermissionError)
	frappe.db.get_value(doc.doctype, name, "name", for_update=True)
	doc.reload()
	if doc.cost_batch:
		return costs._batch(doc.cost_batch)
	if str(doc.modified) != modified or doc.stage == "已作废":
		frappe.throw(_("单据已更新，请刷新后重试"))
	missing = missing_cost_lines(doc)
	if missing:
		frappe.throw(
			_("请补全毛重及费用归属") + " · " + ", ".join(str(r.idx) for r in doc.cargo if r.name in missing)
		)
	if not doc.archive:
		check_packing_weight(doc)
	if batch:
		batch = costs._batch(batch, "write")
		existing = frappe.get_doc(costs.BATCH, batch)
		if existing.business_type and MODE.get(existing.business_type) != doc.mode:
			frappe.throw(_("请先核对货运方式"))
		if doc.oa_batch and existing.source_instance_id and batch != doc.oa_batch:
			frappe.throw(_("钉钉来源不一致"))
		if frappe.db.exists("DLP Shipment", {"cost_batch": batch}):
			frappe.throw(_("此成本批次已有物流单，请核对拆票范围"))
		if not doc.archive:
			if doc.stage in ("草稿", "待审批", "待发货"):
				frappe.throw(_("实际发货后才能关联成本批次"))
			_match_cargo(doc, existing)
	else:
		if doc.archive or doc.stage not in ("运输中", "已到港", "清关中", "派送中", "已到厂"):
			frappe.throw(_("实际发货后才能创建成本草稿"))
		if doc.oa_batch and not frappe.db.exists("DLP Shipment", {"cost_batch": doc.oa_batch}):
			frappe.throw(_("请优先核对已有钉钉成本批次"))
		for field in ("tracking", "containers", "bill"):
			key = {"tracking": "waybill_no", "containers": "container_no", "bill": "sea_bill_no"}[field]
			if doc.get(field) and frappe.db.exists(costs.BATCH, {key: doc.get(field)}):
				frappe.throw(_("已有相同单号的成本批次，请核对后关联"))
		batch = _new_batch(doc)
	doc.cost_batch = batch
	# Cost officers can only bind this server-validated field, not edit shipment quantities.
	doc.flags.ignore_permissions = True
	save_operation(doc)
	return batch


def _origin(doc, line):
	return dict(
		shipment=doc.name,
		line=line.name,
		company=line.delivery_company or doc.company,
		order=line.purchase_order,
		order_line=line.po_line,
		sample=line.kind == "样品",
		project=line.project,
		department=line.department,
	)


def _same_quantity(item, line, approved, kits):
	from overseas_costing.services.material_input_service import resolve_effective_quantity
	from overseas_costing.services.shipment_cost_service import object_json

	from .procurement_sourcing_bulk import _unit

	if approved is None:
		return item.shipped_uom == line.uom and item.actual_shipped_qty == line.qty
	measurement = resolve_effective_quantity(item)
	if measurement["blocking"] or Decimal(measurement["quantity"]) != Decimal(str(line.qty)):
		return False
	unit = measurement["uom"]
	if measurement["is_default"]:
		# An empty actual quantity on an OA draft is usable only with current line evidence.
		raw = approved.get(line.item_code)
		if (
			not raw
			or item.actual_shipped_qty_mode != "DEFAULT_PURCHASE"
			or item.stable_line_key != raw["stable_line_key"]
			or item.actual_shipped_qty not in (0, None, line.qty)
		):
			return False
		ref = (object_json(item.extra_json).get("initial_logistics_source") or {}).get("source_ref")
		current = resolve_effective_quantity(raw)
		if (
			ref != raw["extra_json"]["initial_logistics_source"]["source_ref"]
			or current["blocking"]
			or Decimal(current["quantity"]) != Decimal(measurement["quantity"])
			or not _unit(current["uom"], {unit: 1})
		):
			return False
	return bool(
		_unit(unit, {line.uom: 1})
		or (unit == "套" and kits.get(line.purchase_order, {}).get(line.item_code) == (line.uom, line.qty))
	)


def _match_cargo(doc, batch):
	"""Require one exact, non-overlapping match per active cost line."""
	from overseas_costing.services.access_control import require_doctype_permission
	from overseas_costing.services.edit_session_service import lock_is_active
	from overseas_costing.services.shipment_freight import origin

	require_doctype_permission("Overseas Cost Item", "write")
	if lock_is_active(batch.as_dict()):
		frappe.throw(_("成本批次正在编辑，请结束编辑后重新关联"))

	items = frappe.get_all(
		"Overseas Cost Item",
		filters={"batch": batch.name, "version": batch.current_version, "is_excluded": 0},
		fields=[
			"name",
			"stable_line_key",
			"material_code",
			"product_name",
			"purchase_order_no",
			"gross_weight_kg",
			"quantity",
			"unit",
			"purchase_uom",
			"actual_shipped_qty_mode",
			"actual_shipped_qty",
			"shipped_uom",
			"extra_json",
		],
	)
	if len(items) != len(doc.cargo):
		frappe.throw(_("请核对本票和成本批次的明细范围"))
	approved, kits = None, {}
	if doc.oa_batch == batch.name:
		from . import logistics_procurement as bridge

		bridge.logistics.review_source(doc)
		approved = bridge.approved_goods(bridge._source(doc))
		if any("套" in (i.shipped_uom, i.purchase_uom, i.unit) for i in items):
			kits = bridge.confirmed_cargo_units(doc)
	updates = []
	matched = set()
	for line in doc.cargo:
		candidates = [
			i
			for i in items
			if (i.material_code or "").strip() == (line.item_code or "")
			and (line.item_code or (line.description and i.product_name == line.description))
			and (not i.purchase_order_no or i.purchase_order_no == line.purchase_order)
			and _same_quantity(i, line, approved, kits)
			and (i.gross_weight_kg or 0) == (line.weight or 0)
		]
		if len(candidates) != 1 or candidates[0].name in matched:
			frappe.throw(_("请核对订单、物料、单位、实发量及毛重"))
		item = candidates[0]
		matched.add(item.name)
		if origin(item) == _origin(doc, line):
			continue
		if (
			origin(item)
			or batch.is_locked
			or batch.status not in ("Draft", "Dirty", "Imported")
			or batch.confirm_status not in ("Pending", None, "")
		):
			frappe.throw(_("请先在核算工作台创建可调整的草稿版本"))
		meta = json.loads(item.extra_json or "{}")
		meta["dlp_shipment"] = _origin(doc, line)
		updates.append((item.name, json.dumps(meta, ensure_ascii=False)))
	if updates:
		for item, value in updates:
			frappe.db.set_value("Overseas Cost Item", item, "extra_json", value)
		frappe.db.set_value(costs.BATCH, batch.name, "status", "Dirty")


def _material_lot(doc):
	"""Use the shipment's primary reference, not its internal document key."""
	for value in (doc.tracking, doc.bill, doc.containers):
		if value and value.strip():
			return value.strip().splitlines()[0].strip()
	frappe.throw(_("请填写运单号、提单号或柜号"))


def _new_batch(doc):
	from overseas_costing.services.access_control import require_doctype_permission
	from overseas_costing.services.batch_service import create_batch
	from overseas_costing.services.calculate_service import _build_new_item_values

	require_doctype_permission(costs.BATCH, "create")
	require_doctype_permission("Overseas Cost Item", "create")
	mode = next(k for k, v in MODE.items() if v == doc.mode)
	lot = _material_lot(doc)
	result = create_batch(
		dict(
			batch_no=lot,
			transport_mode=mode.split("_")[0],
			business_type=mode,
			waybill_no=lot if (doc.tracking or "").strip() else "",
			container_no=(doc.containers or "").split("\n")[0][:140],
			sea_bill_no=doc.bill,
			commercial_invoice_no=doc.invoice,
			import_remark=doc.name,
		),
		commit=False,
	)
	if not result.get("ok"):
		frappe.throw(result["message"])
	batch, version = result["batch_name"], result["version_name"]
	for line in doc.cargo:
		payload = dict(
			material_code=line.item_code,
			product_name=(line.description or line.item_code or "")[:140],
			unit=line.uom,
			shipped_uom=line.uom,
			actual_shipped_qty=line.qty,
			gross_weight_kg=line.weight,
			volume_m3=line.volume,
			project_collection=line.project,
			source_doc_no=doc.name,
			waybill_no=lot,
		)
		meta = {"dlp_shipment": _origin(doc, line)}
		if line.purchase_order:
			po = frappe.get_doc("Purchase Order", line.purchase_order)
			po.check_permission("read")
			from .purchase_payment_service import _require_fields

			_require_fields("Purchase Order", {"items", "supplier", "currency"})
			_require_fields("Purchase Order Item", {"rate", "qty", "uom"}, "Purchase Order")
			i = next(i for i in po.items if i.name == line.po_line)
			payload.update(
				quantity=i.qty,
				unit_price=i.rate,
				purchase_currency=po.currency,
				purchase_uom=i.uom,
				unit_price_uom=i.uom,
				supplier=po.supplier,
			)
			if po.currency in ("RMB", "CNY") and i.rate:
				amount = Decimal(str(i.rate)) * Decimal(str(line.qty))
				meta["shipment_valuation"] = dict(
					amount_rmb=str(amount),
					currency="RMB",
					quantity=line.qty,
					uom=line.uom,
					method="ERP_ORDER",
					status="automatic",
				)
		values = _build_new_item_values(batch, version, payload, line.idx)
		values.update(
			extra_json=json.dumps(meta, ensure_ascii=False),
			subsidiary_code=line.delivery_company or doc.company,
			purchase_order_no=line.purchase_order,
			manual_override_reason=doc.name,
		)
		# Retain the original unit price. A foreign amount must not become CNY before FX review.
		values["goods_value"] = float(amount) if "shipment_valuation" in meta else None
		# Only the server may supply shipment evidence. Both create rights were checked above.
		frappe.get_doc(values).insert(ignore_permissions=True)
	frappe.db.set_value(costs.BATCH, batch, {"item_count": len(doc.cargo), "status": "Dirty"})
	return batch


@frappe.whitelist(methods=["GET"])
def summary(name: str, trial: int = 0):
	doc = load(name, permission="read")
	batch = costs._batch(doc.cost_batch)
	src = frappe.get_doc(costs.BATCH, batch)
	result = dict(
		name=batch,
		number=src.batch_no,
		version=src.current_version,
		status=src.status,
		confirmation=src.confirm_status,
		writeback=src.writeback_status,
	)
	if int(trial):
		from overseas_costing.services.cost_preview_service import preview_comprehensive_cost

		if src.confirm_status == "Confirmed":
			snapshot = json.loads(
				frappe.db.get_value("Overseas Cost Version", src.current_version, "summary_snapshot_json")
				or "{}"
			)
			data = snapshot.get("comprehensive_cost") or {"message": _("请在工作台查看历史版本")}
			fx = snapshot.get("fx_resolution") or {}
		else:
			data = preview_comprehensive_cost(batch, src.current_version)
			fx = data.get("fx_resolution") or {}
		result["fx"] = {
			k: fx.get(k) for k in ("calculation_date", "date_source_label", "date_warning", "is_estimated")
		}
		result.update(
			{k: data.get(k) for k in ("message", "summary", "items", "included_fees", "incomplete_reasons")}
		)
	return result


def _sample_totals(rows):
	"""A line can bear multiple fees. Count its gross weight only once per shipment."""
	groups = {}
	for doc, version, snapshot in rows:
		month = str(doc.departed_on)[:7]
		basis = snapshot.get("comprehensive_cost") or {}
		items = {
			item["stable_line_key"]: item for item in basis.get("items", []) if item.get("stable_line_key")
		}
		for fee in basis.get("included_fees", []):
			for key, part in (fee.get("sample_allocations") or {}).items():
				identity = doc.company, month, part["type"], part["name"]
				row = groups.setdefault(
					identity,
					dict(
						company=doc.company,
						month=month,
						kind=part["type"],
						target=part["name"],
						weights={},
						amount=Decimal(0),
						details=[],
					),
				)
				row["weights"][doc.name, key] = Decimal(part["kg"])
				row["amount"] += Decimal(part["amount"])
				item = items.get(key, {})
				row["details"].append(
					dict(
						shipment=doc.name,
						version=version,
						fee=fee.get("fee_key"),
						item=item.get("material_code") or item.get("product_name") or key,
						amount=part["amount"],
						line=(item.get("shipment_origin") or {}).get("line"),
					)
				)
	for row in groups.values():
		row["kg"] = str(sum(row.pop("weights").values()))
		row["amount"] = str(row["amount"])
	return list(groups.values())


@frappe.whitelist(methods=["GET"])
def sample_freight(company: str = "", date_from: str = "", date_to: str = ""):
	from .procurement_group_routes import scope_allows

	if not costs.can_access():
		frappe.throw(_("无核算权限"), frappe.PermissionError)
	filters = {
		"archive": 0,
		"cost_batch": ["is", "set"],
		"departed_on": ["between", [date_from or "1900-01-01", date_to or "2999-12-31"]],
	}
	if company:
		filters["company"] = company
	docs = frappe.get_list(
		"DLP Shipment",
		filters=filters,
		fields=["name", "company", "departed_on", "cost_batch"],
		order_by="departed_on desc",
		limit=0,
	)
	allowed = {c for c in {doc.company for doc in docs} if scope_allows(c)}
	by_batch = {doc.cost_batch: doc for doc in docs if doc.company in allowed}
	if not by_batch:
		return []
	batches = frappe.get_list(
		costs.BATCH,
		filters={"name": ["in", list(by_batch)], "confirm_status": "Confirmed"},
		fields=["name", "current_version"],
		limit=0,
	)
	current = {x.current_version: x.name for x in batches if x.current_version}
	if not current:
		return []
	versions = frappe.get_list(
		"Overseas Cost Version",
		filters={"name": ["in", list(current)], "status": "Confirmed"},
		fields=["name", "batch", "summary_snapshot_json"],
		limit=0,
	)
	return _sample_totals(
		(by_batch[row.batch], row.name, json.loads(row.summary_snapshot_json or "{}"))
		for row in versions
		if current.get(row.name) == row.batch
	)
