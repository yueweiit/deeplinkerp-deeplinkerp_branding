"""Build the international register from authorized sources. No shipment transitions here."""

import re
from collections import Counter, defaultdict
from datetime import date

import frappe
from frappe.utils import getdate

from . import (
	logistics,
	logistics_dhl,
	logistics_evidence,
	logistics_forwarders,
	logistics_mydhl,
	logistics_packing,
)
from . import procurement_service_costs as costs
from .logistics_history import parse_date
from .logistics_import import source_rows

BATCH_FIELDS = [
	"name",
	"source_corp_id",
	"source_instance_id",
	"source_approval_no",
	"batch_no",
	"waybill_no",
	"business_type",
	"sea_bill_no",
	"container_no",
	"confirm_status",
	"source_created_at",
	"source_approval_status",
	"current_version",
	"commercial_invoice_no",
	"total_gross_weight_kg",
	"project_collection",
	"creation",
]
ITEM_FIELDS = [
	"batch",
	"version",
	"material_code",
	"product_name",
	"product_name_es",
	"spec_model",
	"recipient",
	"quantity",
	"unit",
	"purchase_uom",
	"actual_shipped_qty",
	"actual_shipped_qty_mode",
	"shipped_uom",
	"extra_json",
	"supplier",
	"purchase_order_no",
	"gross_weight_kg",
	"net_weight_kg",
	"volume_m3",
	"chargeable_weight_kg",
]
TRANSIT = {"已交货代", "已装柜", "运输中", "运输暂停", "已到港", "已提货", "清关中", "已放行", "派送中"}
ARRIVED = {"已到厂", "已签收"}
CLOSED = ARRIVED | {"已退回", "已作废", "已终止", "已驳回", "到货未核实"}
INACTIVE_OA = {"TERMINATED": "已终止", "REJECTED": "已驳回"}
HISTORY_MARKER = "historical-purchases"
CHECKED_HISTORY = "historical-purchases-by-guide"
NUMBERS = {
	"gross_kg",
	"boxes",
	"total",
	"days",
	"volume",
	"chargeable_kg",
	"net_kg",
	"qty",
	"unit_price",
	"estimate",
	"oa_freight",
	"freight",
	"insurance",
	"pickup_fee",
	"misc_fee",
	"ocean_fee",
	"extra_fee",
	"tax",
	"customs",
	"ddp_fee",
	"ddp_extra",
	"free_days",
}


def _number(value):
	value = (value or "").strip().upper()
	return value if re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{3,}", value) and re.search(r"\d", value) else ""


def _batch_number(batch):
	# Some imports used the DingTalk approval number as a placeholder.
	for value in (batch.waybill_no, batch.sea_bill_no, batch.container_no):
		if value and value != batch.source_approval_no:
			return value
	return ""


def waybill_version(batch):
	if (
		not batch.source_approval_no
		or not batch.source_instance_id
		or not batch.source_corp_id
		or batch.source_approval_status not in ("RUNNING", "COMPLETED")
	):
		return None
	return logistics_packing._digest(
		batch.name, batch.source_corp_id, batch.source_instance_id, batch.source_approval_no
	)


def checked_history_key(row, version):
	"""A review applies to this guide and cargo only, even for a shared approval."""
	guide = _number(row.get("tracking"))
	if not guide or not row.get("key") or not version:
		return None
	lines = sorted((str(g.get("item") or "").strip().upper(), str(g.get("qty") or "")) for g in row["detail"])
	return logistics_packing._digest(CHECKED_HISTORY, version, row["key"], guide, lines)


def _working_waybills(batches, rows, sources=None):
	"""Read working data by immutable approval identity, never by a potentially shared guide."""
	names = rows.keys() | (sources or {}).keys()
	versions = {name: v for name in names if (v := waybill_version(batches[name]))}
	if not versions or not logistics_packing.available():
		return
	sheets = {}
	for s in frappe.get_all(
		logistics_packing.DOCTYPE,
		filters={"source_type": costs.BATCH, "source_name": ["in", list(versions)]},
		fields=["name", "source_name", "source_row", "source_version", "sheet_data", "modified"],
		limit=0,
	):
		if not s.source_row:
			sheets[s.source_name] = s
		elif s.source_version != versions[s.source_name]:
			continue
		elif s.source_row == CHECKED_HISTORY and sources and s.source_name in sources:
			src = sources[s.source_name]
			src.setdefault("checked_orders", {})[s.name] = frappe.parse_json(s.sheet_data)
			src["history_version"] = s.source_version
		elif s.source_row == HISTORY_MARKER and s.source_name in rows:
			archive = frappe.parse_json(s.sheet_data)
			if not archive["reference_only"]:
				rows[s.source_name]["purchase_archive"] = " / ".join(archive["orders"])
	editable = frappe.has_permission(logistics_packing.SHIPMENT, "write", throw=False) and costs.can_access(
		"write"
	)
	for name, version in versions.items():
		if name not in rows:
			continue
		sheet = sheets.get(name)
		row = rows[name]
		if sheet:
			if sheet.source_version != version:
				row["review"] = True
				continue
			data = frappe.parse_json(sheet.sheet_data)
			if sources and name in sources:
				sources[name]["proof"] = data.get("receipt_check")
			fields = data.get("fields", {})
			if not fields.get("tracking"):
				fields.pop("tracking", None)
			row["working"] = fields
			if not _batch_number(batches[name]) and fields.get("tracking"):
				row["tracking"] = fields["tracking"]
				row["stage"] = "待发货"
		if not row.get("tracking") and batches[name].waybill_no == batches[name].source_approval_no:
			# Keep imports with an approval number in the waybill column under review.
			row["placeholder"] = True
			row["follow"] = True
		if editable:
			row["tracking_ref"] = dict(
				batch=name, revision=logistics_packing._revision(version, sheet, batches[name])
			)


def review(sheet, previous, patch, *, checked=None):
	"""Only a writable source file can carry a decision. Check the other endpoint independently."""
	if not isinstance(patch, dict) or not patch or patch.keys() - {"follow", "link"}:
		raise frappe.ValidationError("Invalid review")
	if "follow" in patch and not isinstance(patch["follow"], bool):
		raise frappe.ValidationError("Invalid follow state")
	if "link" not in patch:
		return {**previous, **patch}
	link = patch["link"]
	if not isinstance(link, str):
		raise frappe.ValidationError("Invalid link")
	decision = {**previous, **patch}
	decision.pop("oa", None)
	if link not in ("", "split"):
		kind, _, name = link.partition(":")
		if kind == "shipment":
			from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import load

			doc = load(name, permission="read")
			target = doc.tracking or doc.containers or doc.bill
		elif kind == "batch" and name and costs.can_access(batch=name):
			doc = frappe.get_doc(costs.BATCH, name)
			target = _batch_number(doc)
			if checked:
				decision["oa"] = _approval_review(doc, checked)
				return decision
			if not target:
				candidate = {name: {}}
				_approval_states({name: doc})
				_working_waybills({name: doc}, candidate)
				target = candidate[name].get("tracking")
		else:
			raise frappe.PermissionError
		if not _number(target) or _number(target) != _number(
			sheet.get("tracking") or sheet.get("containers")
		):
			raise frappe.ValidationError("Tracking number changed")
	return decision


def _approval_review(batch, checked):
	"""Keep the reviewed identity on the working sheet, without copying the approval or its goods."""
	source = checked["source"]
	if (
		not logistics.official_source(source)
		or source.get("invalid")
		or not (source.get("approved") or source.get("status") == "RUNNING")
		or not source.get("approval_no")
		or (source["corp"], source["instance"], source["approval_no"])
		!= (batch.source_corp_id, batch.source_instance_id, batch.source_approval_no)
	):
		raise frappe.ValidationError("Invalid logistics approval")
	return dict(
		number=source["approval_no"],
		snapshot=source["snapshot"],
		tracking=_batch_number(batch) or "",
		basis=checked["basis"],
		shared=checked["shared"],
	)


def _document_code(raw):
	meta = frappe.parse_json(raw or "{}")
	return str(((meta or {}).get("manual_document") or {}).get("slot_code") or "")


def _fees(versions, rows):
	from overseas_costing.services.transport_fee_service import PRIMARY_FREIGHT, fee_is_active

	freight = {item[0] for item in PRIMARY_FREIGHT.values()}
	rules = frappe.get_all(
		"Overseas Cost Allocation Rule",
		filters={"batch": ["in", list(versions)], "version": ["in", list(set(versions.values()))]},
		fields=[
			"batch",
			"version",
			"logical_fee_key",
			"amount_status",
			"amount",
			"currency",
			"is_active",
			"is_enabled",
			"included_in_fee_key",
		],
		limit=0,
	)
	amounts = defaultdict(lambda: defaultdict(list))
	recorded = set()
	for rule in rules:
		if rule.version != versions[rule.batch] or not fee_is_active(rule) or rule.included_in_fee_key:
			continue
		if rule.amount_status not in ("ACTUAL", "ESTIMATED") or rule.amount is None or not rule.currency:
			continue
		if rule.amount > 0:
			recorded.add(rule.batch)
		if rule.logical_fee_key in freight:
			key = "freight" if rule.amount_status == "ACTUAL" else "estimate"
		elif rule.amount_status == "ACTUAL" and rule.logical_fee_key in (
			"import_tax",
			"customs_clearance_fee",
		):
			key = "tax" if rule.logical_fee_key == "import_tax" else "customs"
		else:
			continue
		amounts[rule.batch][key].append(rule)
	# Check the current version only. OA references are not manually submitted vouchers.
	attached = None
	if frappe.has_permission("Overseas Cost Attachment", "read"):
		attached = set()
		for doc in frappe.get_list(
			"Overseas Cost Attachment",
			filters={
				"batch": ["in", list(versions)],
				"version": ["in", list(set(versions.values()))],
				"source_type": "Manual",
			},
			fields=["batch", "version", "parse_result_json"],
			limit=0,
		):
			if versions.get(doc.batch) != doc.version or doc.batch in attached:
				continue
			code = _document_code(doc.parse_result_json)
			if code.startswith("fee_evidence_") or code.partition("_")[2] in (
				"bill",
				"forwarder_bill",
				"clearance_fee",
				"tax_certificate",
			):
				attached.add(doc.batch)
	for row in rows:
		batch = row.get("batch") or row.get("cost_reference")
		if batch in versions:
			row["fee_recorded"] = batch in recorded
			if attached is not None:
				row["has_voucher"] = batch in attached
		for key, entries in amounts.get(batch, {}).items():
			# Scope splits, included fees and multiple currencies belong to the costing workbench.
			if len(entries) == 1:
				row[key] = entries[0].amount
				row[key + "_currency"] = entries[0].currency


def _approval_states(batches, *, receipts=False):
	"""Only select receipt events for batches already visible in the register."""
	from overseas_costing.scripts.import_oa_logistics import resolve_logistics_process_code
	from overseas_costing.services.logistics_settlement import runtime

	if not runtime.installed():
		return
	sources = {}
	# The same approval contains the packing list and attachments. Decode once instead
	# of asking MariaDB to scan each document nine times for separate JSON paths.
	code = resolve_logistics_process_code()
	for row in frappe.db.sql(
		"""
		SELECT m.batch, s.id AS source_id, s.corp, s.instance, s.data, b.source_approval_no
		  FROM oc_ls_batch_map m JOIN oc_ls_source s ON s.id = m.source_id
		  JOIN `tabOverseas Cost Batch` b ON b.name = m.batch
		   AND b.source_corp_id = s.corp AND b.source_instance_id = s.instance
		 WHERE s.kind = 'logistics' AND m.batch IN %(names)s
		""",
		dict(names=list(batches)),
		as_dict=True,
	):
		data = frappe.parse_json(row.pop("data"))
		if (
			not code
			or data.get("process_code") != code
			or not row.source_approval_no
			or data.get("approval_no") != row.source_approval_no
		):
			continue
		row.state = data.get("status")
		result = data.get("approval_result")
		invalid = data.get("invalid") in (1, "1")
		state = "REJECTED" if result == "refuse" else "TERMINATED" if invalid else row.state
		batches[row.batch].source_approval_status = state
		if receipts and state in {"RUNNING", "COMPLETED"} and result not in {"reject", "disagree"}:
			raw = data.get("raw") or {}
			row.update(
				operations=raw.get("operationRecords"),
				tasks=raw.get("tasks"),
				related=data.get("related"),
				receipts=data.get("attachments"),
			)
			sources[row.batch] = logistics_evidence.source(row, row.source_approval_no)
			sources[row.batch]["source_id"] = row.source_id
	return sources


def _add_batches(rows):
	from overseas_costing.services.material_input_service import resolve_effective_quantity
	from overseas_costing.services.ocean_sync import load_snapshots

	# A native shipment and the approval it explicitly references are a single candidate.
	names = frappe.get_list(costs.BATCH, pluck="name", limit=0)
	if not names:
		return
	batches = {
		b.name: b
		for b in frappe.get_all(
			costs.BATCH,
			filters={"name": ["in", names]},
			fields=BATCH_FIELDS,
			limit=0,
		)
	}
	sources = _approval_states(batches, receipts=True)
	snapshots = load_snapshots(list(batches))
	linked = set()
	for row in rows:
		for name in {row.get("oa_link"), row.get("cost_reference")}:
			if name in batches:
				linked.add(name)
		if reference := batches.get(row["cost_reference"]):
			row["cost"] = reference.confirm_status or row.get("cost")
		source = batches.get(row["oa_link"]) or reference
		if source:
			_fill(
				row,
				invoice=source.commercial_invoice_no,
				bill=source.sea_bill_no,
				containers=source.container_no,
				project=source.project_collection,
			)
			row.update(
				oa_status=source.source_approval_status,
				approval_no=source.source_approval_no or row["approval_no"],
				approved_on=str(source.source_created_at or "")[:10],
				scan=snapshots.get(source.name, {}).get("live"),
			)
	extra = {}
	for name, batch in batches.items():
		if name in linked:
			continue
		snapshot = snapshots.get(name, {})
		extra[name] = dict(
			key="batch:" + name,
			name=batch.source_approval_no or batch.batch_no or name,
			batch=name,
			tracking=_batch_number(batch),
			mode=logistics.MODE.get(batch.business_type),
			stage="",
			cost=batch.confirm_status,
			source="钉钉" if batch.source_approval_no else "ERP",
			oa_status=batch.source_approval_status,
			approval_no=batch.source_approval_no,
			created_on=str(batch.source_created_at or batch.creation)[:10],
			project=batch.project_collection,
			gross_kg=batch.total_gross_weight_kg,
			invoice=batch.commercial_invoice_no,
			containers=batch.container_no,
			bill=batch.sea_bill_no,
			scan=snapshot.get("live"),
			status=snapshot.get("status"),
			detail=[],
		)
	_working_waybills(batches, extra, sources)
	versions = {b.name: b.current_version for b in batches.values() if b.current_version}
	if versions:
		_fees(versions, [*rows, *extra.values()])
		items = frappe.get_all(
			"Overseas Cost Item",
			filters={
				"batch": ["in", list(versions)],
				"version": ["in", list(set(versions.values()))],
				"is_excluded": 0,
			},
			fields=ITEM_FIELDS,
			order_by="batch, row_no",
			limit=0,
		)
		totals = defaultdict(Counter)
		suppliers = defaultdict(set)
		for item in items:
			if item.version != versions[item.batch]:
				continue
			if item.supplier:
				suppliers[item.batch].add(item.supplier)
			totals[item.batch].update(
				gross_kg=item.gross_weight_kg or 0,
				net_kg=item.net_weight_kg or 0,
				volume=item.volume_m3 or 0,
				chargeable_kg=item.chargeable_weight_kg or 0,
			)
			if item.batch in extra:
				effective = resolve_effective_quantity(item)
				extra[item.batch]["detail"].append(
					dict(
						item=item.material_code,
						description=item.product_name,
						spanish=item.product_name_es,
						spec=item.spec_model,
						receiver=item.recipient,
						supplier=item.supplier,
						weight=item.gross_weight_kg,
						volume=item.volume_m3,
						qty=effective["quantity"],
						order_ref=item.purchase_order_no,
						unit=effective["uom"],
						origin="cost",
					)
				)
		for row in [*rows, *extra.values()]:
			name = row.get("batch") or row.get("cost_reference")
			if name in totals:
				_fill(row, supplier=" / ".join(sorted(suppliers[name])))
				for k, v in totals[name].items():
					if v and not row.get(k):
						row["cost_kg" if k == "gross_kg" else k] = round(v, 4)
	rows.extend(extra.values())
	return sources


def _corroborated(sheet, row):
	if not sheet["mode"] or row.get("mode") != sheet["mode"]:
		return False
	fields = sheet["fields"]
	when = fields.get("handoff_on") or fields.get("loaded_on") or fields.get("departed_on")
	other = row.get("departed_on") or row.get("handoff_on") or row.get("approved_on") or row.get("created_on")
	if not when or not other or abs((getdate(when) - getdate(other)).days) > 90:
		return False
	codes = {g["code"].strip().upper() for g in sheet["goods"] if g.get("code")}
	items = {str(g["item"]).strip().upper() for g in row["detail"] if g.get("item")}
	if codes and items:
		return codes.issubset(items) or items.issubset(codes)
	return bool(fields.get("invoice") and fields["invoice"] == row.get("invoice"))


def _sheet_goods(sheet):
	return [
		dict(
			item=g.get("code"),
			description=g.get("name"),
			spanish=g.get("spanish"),
			spec=g.get("spec"),
			qty=g.get("qty"),
			unit=g.get("unit"),
			box=g.get("box"),
			receiver=g.get("receiver"),
			order_ref=g.get("order_ref"),
			images=g.get("images", []),
		)
		for g in sheet["goods"]
	]


def _reviewed_target(row, sheet, proof):
	# A changed batch number must be checked again unless it now agrees with this waybill.
	if not row or row.get("approval_no") != proof["number"] or row.get("oa_status") in INACTIVE_OA:
		return None
	if (row.get("tracking") or "") not in (proof["tracking"], sheet["tracking"]):
		return None
	if not proof["shared"]:
		return row
	# A shared approval describes the whole consignment. Never repeat its freight,
	# material quantities, or an ERP shipment on each individual waybill.
	if not row.get("batch"):
		return None
	return dict(
		key=f"excel:{sheet['file_id']}:{sheet['label']}",
		name=row["name"],
		batch=row["batch"],
		source=row["source"],
		approval_no=row["approval_no"],
		oa_status=row["oa_status"],
		shared_approval=True,
		tracking=sheet["tracking"],
		mode=sheet["mode"],
		stage="",
		detail=[],
	)


def _reviewed_guides(rows):
	"""Project only verified physical guide data onto already authorized OA batches.

	Keep the private workbook, links, goods, costs, addresses and comments out of the response.
	Like the full register, ignore an outdated row version or ambiguous mapping.
	"""
	from .logistics_import import REGISTER_FOLDER, _display_rows

	targets = {r["key"]: r for r in rows if r.get("batch") and r.get("approval_no")}
	if not targets or not logistics_packing.available():
		return
	sheets = []
	for name in frappe.get_all(
		"File",
		filters={
			"folder": REGISTER_FOLDER,
			"is_private": 1,
			"is_folder": 0,
			"file_name": ["like", "%.xlsx"],
		},
		pluck="name",
		limit=0,
	):
		file = frappe.get_doc("File", name)
		for sheet in logistics_packing.working_rows(file, _display_rows(file.get_content())):
			sheets.append(
				{**sheet, "file_id": name, "tracking": sheet.get("tracking") or sheet.get("containers")}
			)
	_project_guides(rows, targets, sheets)


def _project_guides(rows, targets, sheets):
	from .logistics_arrival import _company_access

	matches = defaultdict(list)
	expected = Counter(s["decision"].get("link") for s in sheets)
	for sheet, target, _candidates, _review in _sheet_targets(rows, sheets):
		if not target:
			continue
		key = sheet["decision"].get("link") if target.get("shared_approval") else target["key"]
		if key in targets:
			matches[key].append(sheet)
	for key, matched in matches.items():
		row = targets[key]
		if any(
			s["decision"].get("follow")
			or (s["fields"].get("company_hint") and not _company_access(s["fields"]["company_hint"]))
			for s in matched
		):
			row["arrival_restricted"] = True
			continue
		if any(s["decision"].get("oa", {}).get("shared") for s in matched):
			# One approval is not a receiving unit. Only the last actual delivery closes the group.
			row.update(arrival_restricted=True, shared_approval=True)
			row.pop("tracking_ref", None)
			days = [s["fields"].get("delivered_on") for s in matched]
			if len(days) > 1 and len(days) == expected[key] and all(days):
				row["delivered_on"] = max(days)
			else:
				row["review"] = True
			continue
		if len(matched) != 1:
			row["arrival_restricted"] = True
			continue
		sheet = matched[0]
		fields, mode = sheet["fields"], sheet["mode"]
		tracking = fields.get("tracking") or sheet.get("tracking")
		if not tracking:
			continue
		company = fields.get("company_hint")
		state = _node({"excel": sheet, "year": ""})
		if state in ("已签收", "已退回", "已到厂"):
			row["working"] = {**(row.get("working") or {}), "status": state}
		row.update(tracking=tracking, mode=mode, company=company)
		row.pop("tracking_ref", None)
		for field in (
			"forwarder",
			"carrier",
			"boxes",
			"gross_kg",
			"handoff_on",
			"loaded_on",
			"departed_on",
			"arrived_on",
			"cleared_on",
			"picked_on",
			"signed_on",
			"delivered_on",
			"eta",
		):
			if fields.get(field):
				row[field] = fields[field]


def _sheet_targets(rows, sheets):
	by_number, by_source = defaultdict(list), defaultdict(list)
	batches = {}
	for r in rows:
		batch = r.get("batch") or r.get("oa_link")
		if batch:
			batches["batch:" + batch] = r
		if r.get("batch") and r.get("oa_status") in INACTIVE_OA:
			continue
		if ref := _number(r.get("tracking")):
			by_number[ref].append(r)
		if r.get("source_key"):
			by_source[r["source_key"]].append(r)
	counts = Counter(_number(s["tracking"]) for s in sheets)
	source_counts = Counter(s["source_key"] for s in sheets)
	confirmed = Counter(s["decision"].get("link") for s in sheets)
	reserved = {batches[k]["key"] for k in confirmed if k in batches}
	for sheet in sheets:
		ref = _number(sheet["tracking"])
		link = sheet["decision"].get("link")
		proof = sheet["decision"].get("oa")
		candidates = by_number.get(ref, [])
		explicit = by_source.get(sheet["source_key"], [])
		target = None
		if proof:
			target = _reviewed_target(batches.get(link), sheet, proof)
		elif link and link != "split":
			target = next(
				(r for r in candidates if link in (r["key"], "batch:" + str(r.get("oa_link")))), None
			)
		elif not link and len(explicit) == 1 and source_counts[sheet["source_key"]] == 1:
			target = explicit[0]
		elif not link and len(candidates) == counts[ref] == 1 and _corroborated(sheet, candidates[0]):
			target = candidates[0]
		if (
			target
			and not target.get("shared_approval")
			and (
				"excel" in target
				or (link and confirmed[link] > 1)
				or (not link and target["key"] in reserved)
			)
		):
			target = None
		review = link != "split" and bool(candidates or explicit or (link and not proof) or link in batches)
		yield sheet, target, candidates, review


def _join(rows, sheets):
	shared = set()
	for sheet, target, candidates, review in _sheet_targets(rows, sheets):
		link = sheet["decision"].get("link")
		proof = sheet["decision"].get("oa")
		if target and target.get("shared_approval"):
			shared.add(link)
			rows.append(target)
		if not target:
			target = dict(
				key=f"excel:{sheet['file_id']}:{sheet['label']}",
				name=sheet["label"],
				source="Excel",
				tracking=sheet["tracking"],
				mode=sheet["mode"],
				stage="",
				detail=[],
			)
			rows.append(target)
			if review:
				target["review"] = True
				for other in candidates:
					other["review"] = True
		else:
			target["joined"] = True
			target.pop("tracking_ref", None)
			target["differences"] = {
				k: [target[k], v]
				for k, v in sheet["fields"].items()
				if v and target.get(k) and str(target[k]) != str(v) and k not in ("description", "status")
			}
			if proof and target.get("batch"):
				# The workbook records the physical trip, including DDP and last-mile numbers.
				if target.get("tracking") and target["tracking"] != sheet["tracking"]:
					target["differences"]["tracking"] = [target["tracking"], sheet["tracking"]]
				target.update(mode=sheet["mode"], tracking=sheet["tracking"])
				if sheet["fields"].get("gross_kg"):
					target["gross_kg"] = sheet["fields"]["gross_kg"]
				if sheet["goods"]:
					target["detail"] = _sheet_goods(sheet)
					target["sheet_manifest"] = True
			if target.get("cost_kg") and sheet["fields"].get("gross_kg"):
				from frappe.utils import flt

				if target["cost_kg"] != flt(sheet["fields"]["gross_kg"]):
					target["differences"]["cost_kg"] = [target["cost_kg"], sheet["fields"]["gross_kg"]]
		target["year"] = sheet["year"]
		target["working"] = sheet.get("working", {})
		target["follow"] = sheet["decision"].get("follow", False)
		target["split"] = link == "split"
		target["candidates"] = [
			dict(key=c["key"], name=c["name"], mode=c.get("mode"), date=c.get("created_on"))
			for c in candidates
		]
		target["excel"] = {
			k: sheet[k]
			for k in (
				"label",
				"sheet_ref",
				"file_name",
				"tracking",
				"fields",
				"status",
				"goods",
				"images",
				"goods_notes",
				"issues",
				"edited",
				"editor",
			)
		}
		if not target["detail"]:
			target["detail"] = _sheet_goods(sheet)
		for key, value in sheet["fields"].items():
			if (
				key.endswith("_currency")
				and target.get(key.removesuffix("_currency")) is not None
				and target.get(key)
			):
				continue
			if (
				target.get(key) in (None, "")
				or (key in ("gross_kg", "boxes", "free_days", "chargeable_kg") and not target.get(key))
			) and key not in ("status", "number"):
				target[key] = value
		target["company"] = target.get("company") or sheet["fields"].get("company_hint")
		target["images"] = list(
			dict.fromkeys(
				[
					*sheet["images"],
					*(img for g in sheet["goods"] for img in g.get("images", [])),
				]
			)
		)
	if shared:
		rows[:] = [r for r in rows if r["key"] not in shared]


def _apply_working(row):
	"""Project per-trip edits after matching. Never join on a corrected workbook identifier."""
	fields = row.get("working") or {}
	if fields.get("tracking") and _number(fields["tracking"]) != _number(row.get("tracking")):
		# Imported carrier snapshots belong to the source guide, not its correction.
		row.pop("scan", None)
		row.pop("scans", None)
	for key, value in fields.items():
		if key == "status":
			continue  # The ocean snapshot uses row.status, not the manual follow-up state.
		row[key] = value
	if "company_hint" in fields:
		row["company"] = fields["company_hint"]
	if row.get("excel"):
		row["excel"]["tracking"] = row["tracking"]


def _node(row):
	excel = row.get("excel") or {}
	fields = {**excel.get("fields", {}), **(row.get("working") or {})}
	status = fields.get("status")
	text = "\n".join(
		[
			*excel.get("goods_notes", []),
			*(
				fields.get(k, "")
				for k in (
					"memo",
					"pickup_status",
					"factory_note",
					"description",
				)
			),
		]
	)
	stage = row.get("stage")
	dhl = row.get("dhl") or {}
	if row.get("follow"):
		return "待核对"
	if stage == "已作废":
		return stage
	if (receipt := row.get("arrival_record")) and receipt["issue"] != "ok":
		return "待核对"
	if status == "已退回" or ("退回" in text and re.search(r"(?m)^\s*(?:整票)?(?:已退回|退回)\s*$", text)):
		return "已退回"
	if row.get("delivered_on") or stage == "已到厂":
		return "已到厂"
	if row.get("signed_on"):
		return "已签收"
	evidence = row.get("oa_receipt") or {}
	if evidence.get("received") and not evidence.get("problem"):
		return "已签收"
	if evidence.get("problem") in {"guide", "shared", "conflict", "return", "partial", "dates"}:
		return "待核对"
	if status in ARRIVED:
		return status
	if dhl.get("code") == "delivered" and not dhl.get("returned"):
		return "已签收"
	if "已签收" in text and re.search(r"(?m)^\s*(?:整票)?已签收[。！! ]*$", text):
		return "已签收"
	if "已到" in text and re.search(r"(?m)^\s*已到工?厂\s*$", text):
		return "已到厂"
	if status and status != "待确认":
		return status
	if dhl.get("provider") == "MyDHL" and dhl.get("code") == "transit":
		return {
			"WC": "派送中",
			"CR": "已放行",
			"RR": "清关中",
			"UD": "清关中",
			"CD": "清关中",
			"IC": "清关中",
			"OH": "运输暂停",
		}.get(dhl["latest"]["type"], "运输中")
	if row.get("archive") or (excel and row["year"].isdigit() and int(row["year"]) <= 2025):
		return "到货未核实"
	tracking = row.get("forwarder_track") or {}
	if tracking.get("code") == "delivered":
		return "已签收"
	checkpoint = tracking.get("checkpoint")
	if checkpoint == "WAREHOUSE":
		return "待核对"
	if checkpoint == "LAND":
		return "清关中" if "清关中" in tracking["latest"]["text"] else "已到港"
	if checkpoint == "TAKEOFF":
		return "运输中"
	if checkpoint == "WC":
		return "派送中"
	if checkpoint == "CLEARED" and stage != "派送中":
		return "已放行"
	if checkpoint == "TRANSFER" and stage not in ("清关中", "已放行", "派送中") and not row.get("cleared_on"):
		# Departing a transshipment warehouse for the border does not confirm clearance.
		return "运输中"
	if stage in TRANSIT:
		if stage not in ("已交货代", "已装柜", "运输中") or checkpoint not in ("SAIL", "PORT"):
			return stage
	if re.search("已到仓|退回单号|部分签收", text) or fields.get("factory_note"):
		return "待核对"
	if "转运派送中" in text or "派送中" in text:
		return "派送中"
	if re.search("清关已(?:显示)?放行|已放行", text) or row.get("cleared_on"):
		return "已放行"
	if "清关中" in text:
		return "清关中"
	if row.get("picked_on") or "已提货" in text:
		return "已提货"
	if row.get("arrived_on") or "已到港" in text or checkpoint == "PORT":
		return "已到港"
	if row.get("departed_on") or dhl.get("code") == "transit" or checkpoint == "SAIL":
		return "运输中"
	if row.get("loaded_on") or checkpoint == "LOAD":
		return "已装柜"
	if row.get("handoff_on") or checkpoint == "RECEIVED":
		return "已交货代"
	if row.get("oa_status") in INACTIVE_OA:
		return INACTIVE_OA[row["oa_status"]]
	return "待发货" if stage in ("草稿", "待审批", "待发货") or not row.get("tracking") else "待核对"


def _awaiting_approval(row):
	return (
		row.get("international")
		and not (row.get("archive") or row.get("approval_no") or row.get("oa_link"))
		and row.get("stage") in ("草稿", "待审批")
	)


def progress_labels(row):
	stage = row.get("stage")
	approval = row.get("approval")
	if stage in ("待审批", "已作废"):
		approval = stage
	elif row.get("approval_no") and row.get("oa_status"):
		approval = {"RUNNING": "审批中", "COMPLETED": "已通过", **INACTIVE_OA}.get(row["oa_status"], "待核对")
	elif not approval and stage == "草稿" and not row.get("archive"):
		approval = "草稿"
	return dict(approval_progress=approval, node="未进入追踪" if _awaiting_approval(row) else _node(row))


def _fill(row, **values):
	"""A cleared working cell is also an explicit edit."""
	work = row.get("working") or {}
	for key, value in values.items():
		field = "company_hint" if key == "company" else key
		if value not in (None, "") and row.get(key) in (None, "") and field not in work:
			row[key] = value


def purchase_reference(link):
	return link.get("approval_no") and re.search(
		"采购支出|采购订单|gastos de compra", link.get("title") or "", re.I
	)


def purchase_review(row):
	return bool(
		row.get("shared_approval")
		or row.get("split")
		or "tracking" in (row.get("differences") or {})
		or (row.get("oa_receipt") or {}).get("problem") in ("guide", "shared")
	)


def _checked_orders(row, sources):
	# Only project after the workbook has split shared approvals into physical trips.
	src = sources.get(row.get("batch") or row.get("cost_reference"))
	if (
		not src
		or not src.get("checked_orders")
		or row.get("arrival_restricted")
		or src["number"] != row.get("approval_no")
	):
		return
	review = src["checked_orders"].get(checked_history_key(row, src["history_version"]))
	if review:
		row["purchase_checked"] = "partial" if review["partial"] else "confirmed"
		row["purchase_refs"] = " / ".join(review["orders"])


def packing_totals(row, tables):
	"""Use the matching carton total, never a count of SKU lines or the billable volume."""
	from frappe.utils import flt

	weight = flt(row.get("gross_kg") or row.get("cost_kg"))
	if weight <= 0:
		return {}
	totals = []
	for table in tables:
		if table.get("kind") != "packing":
			continue
		refs = defaultdict(list)
		matches = []
		for line in table.get("rows") or []:
			cells = {c.get("name"): c.get("value") for c in line.get("rowValue") or []}
			code = cells.get("物料编码") or cells.get("品目编码Item code")
			if code:
				ref = str(cells.get("对应钉钉采购订单号") or "").strip()
				if re.fullmatch(r"20\d{19}", ref):
					refs[ref].append(str(code).strip().upper())
				continue
			count = flt(cells.get("件数Number of pieces"))
			gross = flt(cells.get("总毛重Gross weight"))
			if count > 0 and count.is_integer() and gross > 0 and abs(gross - weight) <= 0.001:
				volume = flt(cells.get("总体积total capacity"))
				matches.append(dict(boxes=int(count), volume=round(volume, 4) if volume > 0 else None))
		for match in matches:
			totals.append(dict(match, references=dict(refs)))
	return totals[0] if len(totals) == 1 else {}


def source_packing(row, source):
	tables = (t for d in source.get("documents") or [] for t in d.get("tables") or [])
	return packing_totals(row, tables)


def _follow_approvals(rows, sources, today):
	"""Fetch packing lines only for visible, unambiguously linked trips still being followed."""
	wanted = {}
	for row in rows:
		src = sources.get(row.get("batch") or row.get("oa_link") or row.get("cost_reference"))
		if not src or not src.get("source_id") or row.get("approval_no") != src["number"]:
			continue
		if purchase_review(row):
			continue
		wanted[src["source_id"]] = row
	if not wanted:
		return
	from overseas_costing.scripts import import_oa_logistics as oa

	for detail in frappe.db.sql(
		"SELECT id, data FROM oc_ls_source WHERE kind='logistics' AND id IN %(ids)s",
		dict(ids=list(wanted)),
		as_dict=True,
	):
		row = wanted[detail.id]
		source = frappe.parse_json(detail.data)
		fields = source.get("fields") or {}
		project = oa._find_field_value(fields, oa.PROJECT_OWNERSHIP_FIELD_ALIASES)
		if isinstance(project, list):
			project = " / ".join(p for p in project if isinstance(p, str))
		suppliers = ((g.get("raw") or {}).get("供应商Proveedor") for g in source.get("goods") or [])
		links = oa.extract_linked_purchase_approvals(
			dict(formComponentValues=(source.get("raw") or {}).get("formComponentValues") or [])
		)
		refs = dict.fromkeys(p["approval_no"] for p in links if purchase_reference(p))
		packed = source_packing(row, source)
		refs.update(packed.pop("references", {}))
		_fill(row, **packed)
		ship = parse_date(oa._find_field_value(fields, ("实际发货时间", "实际发货日期")))
		region = fields.get("目标地区Países destinatarios") or fields.get("目标地区")
		weight = oa._to_number_or_none(fields.get("重量Peso（KG）"))
		_fill(
			row,
			region=region.strip() if isinstance(region, str) else None,
			declared_kg=weight if isinstance(weight, (int, float)) and weight > 0 else None,
			depart_on=parse_date(oa._find_field_value(fields, oa.LOGISTICS_PRE_DELIVERY_FIELD_ALIASES)),
			departed_on=ship if ship and ship <= str(today) else None,
			eta_port=parse_date(oa._find_field_value(fields, ("预计到港日期",))),
			project=project if isinstance(project, str) else None,
			supplier=" / ".join(
				dict.fromkeys(s.strip() for s in suppliers if isinstance(s, str) and s.strip())
			),
			purchase_refs=" / ".join(refs),
		)
		amount = oa._to_number_or_none(oa._find_field_value(fields, oa.LOGISTICS_FEE_FIELD_ALIASES))
		currency = oa._normalize_currency_code(
			oa._find_field_value(fields, oa.LOGISTICS_CURRENCY_FIELD_ALIASES)
		)
		if currency and isinstance(amount, (int, float)) and amount > 0:
			row.update(oa_freight=amount, oa_freight_currency=currency)


def _pending_cost(row):
	return bool(
		(row.get("batch") or row.get("cost_reference") or row.get("cost_draft"))
		and row.get("cost") != "Confirmed"
		and not row.get("archive")
		and row.get("oa_status") not in INACTIVE_OA
	)


def _closed(row, node):
	if row.get("review") or node not in CLOSED:
		return False
	if row.get("archive") or node not in ARRIVED:
		return True
	# A carrier scan never confirms factory receipt. Don't reopen historic workbook arrivals.
	if node == "已签收" and (row.get("international") or row.get("arrival_revision")):
		return False
	active = row.get("international") or row.get("arrival_record") or not row.get("excel")
	return not (active and _pending_cost(row))


def _follow_fields(rows, sources, today):
	active = [r for r in rows if not r.get("archive") and not _closed(r, _node(r))]
	if sources:
		_follow_approvals(active, sources, today)
	for row in active:
		address = row.get("destination") or ""
		company = re.search(r'(?im)^[ \t"]*NOMBRE DE EMPRESA[ \t]*[:：][ \t]*([^\r\n"]+)', address)
		recipients = dict.fromkeys(
			" ".join(g["receiver"].split()) for g in row.get("detail", []) if g.get("receiver")
		)
		_fill(row, company=company[1].strip() if company else None, receiver=" / ".join(recipients))
		scan = row.get("dhl") or {}
		if scan.get("provider") == "MyDHL" and scan.get("latest"):
			day, place = logistics_mydhl.pickup(scan, today)
			_fill(row, origin=place, boxes=scan.get("pieces"))
			if day:
				_fill(row, handoff_on=day, departed_on=day)
		if (row.get("forwarder_track") or {}).get("latest"):
			_fill(row, **logistics_forwarders.register_fields(row["forwarder_track"], today))


def _prepare(row, today, *, following=False):
	if row.get("purchase_archive") and not purchase_review(row):
		row.setdefault("purchase_refs", row["purchase_archive"])
	row.pop("purchase_archive", None)
	when = row.get("departed_on") or row.get("handoff_on") or row.get("loaded_on")
	row.setdefault("year", str(when or row.get("depart_on") or row.get("created_on") or "—")[:4])
	scans = list((row.get("scans") or {}).values())
	scan = max(scans, key=lambda v: str(v.get("updated", "")), default={})
	live = scan.get("live") or row.get("scan") or {}
	for field, key in (
		("vessel", "vessel"),
		("carrier", "carrier"),
		("port_to", "destination"),
		("arrived_on", "ata"),
		("eta_port", "eta"),
	):
		if not row.get(field) and live.get(key) and field not in (row.get("working") or {}):
			row[field] = live[key]
	if row.get("dhl") and not row.get("eta") and "eta" not in (row.get("working") or {}):
		row["eta"] = (row["dhl"].get("eta") or "")[:10]
	if not row.get("gross_kg"):
		row["gross_kg"] = row.get("cost_kg")
	row.update(progress_labels(row))
	node = row["node"]
	# Closing a line affects its inclusion, not the available year tabs. The rest
	# of the presentation fields are only needed for rows that can be displayed.
	if following and _closed(row, node):
		return
	row["bucket"] = (
		"transit"
		if node in TRANSIT
		else "arrived"
		if node in ARRIVED
		else "returned"
		if node == "已退回"
		else "history"
		if node in CLOSED
		else "pending"
		if node in ("待发货", "未进入追踪")
		else "review"
	)
	row["review"] = row.get("review", False) or row["bucket"] == "review"
	row["date"] = str(when or row.get("depart_on") or row.get("created_on") or "")[:10]
	tracking = row.get("forwarder_track") or row.get("dhl") or {}
	last = tracking.get("latest") or scan.get("latest") or live
	row["place"] = last.get("place") or last.get("city") or ""
	row["latest"] = last.get("text") or last.get("description") or last.get("event") or ""
	if (
		node == "已签收"
		and not row.get("signed_on")
		and last.get("time")
		and tracking.get("code") == "delivered"
	):
		row["signed_on"] = last.get("occurred_on") or last["time"][:10]
	if not _closed(row, node):
		for key in ("delivered_on", "signed_on", "eta", "arrived_on", "eta_port"):
			if row.get(key):
				row.update(arrival_key=key, arrival=row[key])
				break
	at_warehouse = tracking.get("checkpoint") == "WAREHOUSE"
	end = (
		row.get("delivered_on")
		or row.get("signed_on")
		or (today if node in TRANSIT or at_warehouse else None)
	)
	if when and end and getdate(when) <= getdate(end):
		row["days"] = (getdate(end) - getdate(when)).days
	if row["detail"]:
		first = row["detail"][0]
		row["summary"] = " ".join(
			value
			for value in (
				first.get("description") or first.get("spanish") or first.get("item"),
				first.get("spec"),
			)
			if value
		)
		if len(row["detail"]) == 1:
			row["qty"] = first.get("qty")
	if (row.get("mode") or "").startswith("空运"):
		row["air_bill"] = row.get("air_bill") or row.get("bill") or row.get("tracking")
		row["airport_from"] = row.get("airport_from") or row.get("port_from")
		row["airport_to"] = row.get("airport_to") or row.get("port_to")
	if (
		(row.get("mode") or "").endswith("DDP")
		and row.get("ddp_fee") in (None, "")
		and row.get("freight") is not None
	):
		row["ddp_fee"] = row["freight"]
		row["ddp_fee_currency"] = row["freight_currency"]
	row["project"] = row.get("project") or " / ".join(row.get("projects", []))
	row["order"] = (
		" / ".join(row.get("orders", []))
		or row.get("order_ref")
		or " / ".join(dict.fromkeys(g["order_ref"] for g in row["detail"] if g.get("order_ref")))
	)
	row["origin_label"] = " + ".join(
		value
		for value in (
			row.get("source") or "ERP",
			"钉钉" if not row.get("source") and row.get("oa_link") else "",
			"Excel" if row.get("joined") else "",
		)
		if value
	)
	row.pop("source_key", None)


def _matches(row, term):
	return any(
		term in str(v).casefold()
		for v in (
			*(v for v in row.values() if isinstance(v, str)),
			*(value for g in row["detail"] for value in g.values()),
			*(p["number"] for p in row.get("purchases", [])),
			*(o["name"] for p in row.get("purchases", []) for o in p["orders"]),
			*((row.get("excel") or {}).get("fields") or {}).values(),
			*(v for g in (row.get("excel") or {}).get("goods", []) for v in g.values()),
		)
		if v
	)


def _stage(r, stage):
	if stage == "landed":
		return r["node"] in ARRIVED and _pending_cost(r)
	if stage == "review":
		return r["review"]
	if stage == "history":
		return _closed(r, r["node"])
	if stage == "mine":
		return (
			(r.get("mine") and r["stage"] in ("草稿", "待发货"))
			or (r.get("assigned") and r["stage"] == "待审批")
			or bool({"receive", "cost"}.intersection(r.get("flags", [])))
		)
	if stage == "cost":
		return "cost" in r.get("flags", []) or _pending_cost(r)
	if stage == "done":
		return (
			r["bucket"] == "arrived" and r.get("cost") == "Confirmed" and "receive" not in r.get("flags", [])
		)
	if stage == "approval":
		return r["stage"] == "待审批"
	return not stage or r["bucket"] == stage


def combine(
	rows,
	files,
	cost_access,
	*,
	query,
	mode,
	year,
	stage,
	purchase_order,
	company,
	sort,
	date_from,
	date_to,
	inbox="all",
	row_key="",
):
	sources = _add_batches(rows) if cost_access else None
	if cost_access and not files:
		_reviewed_guides(rows)
	sheets = source_rows(files, "", "", "", "", "", "", unified=True)[0] if files else []
	_join(rows, sheets)
	for row in rows:
		_apply_working(row)
	logistics_dhl.show_tracking(rows)
	logistics_forwarders.show_tracking(rows)
	years, found = set(), []
	term = query.strip().casefold()
	today = getdate()
	if sources:
		logistics_evidence.apply(rows, sources, today)
	# Resolve shared approvals and duplicate guides across the entire visible ledger.
	# A drawer only needs packing data and presentation fields for its exact trip.
	if row_key:
		rows = [r for r in rows if r["key"] == row_key]
	_follow_fields(rows, sources, today)
	from . import logistics_arrival

	logistics_arrival.attach(rows, cost_access)
	for row in rows:
		# Keep pending ERP applications in their queues. Preserve explicit legacy approval lookups.
		if inbox == "all" and stage != "approval" and _awaiting_approval(row):
			continue
		_prepare(row, today, following=year == "follow")
		if sources:
			_checked_orders(row, sources)
		years.add(row["year"])
		if year in ("follow", "archive"):
			closed = _closed(row, row["node"])
			if closed != (year == "archive"):
				continue
		elif year and year != row["year"]:
			continue
		# Resolve shipment identities against the full visible ledger before filtering and paging.
		if inbox == "all_requests" and not row.get("international"):
			continue
		if inbox == "requested" and not row.get("requested_by_me"):
			continue
		if inbox == "to_approve" and not (row.get("assigned") and row.get("stage") == "待审批"):
			continue
		if (date_from and row["date"] < date_from) or (
			date_to and (not row["date"] or row["date"] > date_to)
		):
			continue
		if purchase_order and purchase_order not in row.get("orders", []):
			continue
		if (mode and row.get("mode") != mode) or (company and row.get("company") != company):
			continue
		if not _stage(row, stage) or (term and not _matches(row, term)):
			continue
		found.append(row)
	key = sort.lstrip("-") or "date"
	if key in NUMBERS:
		from frappe.utils import flt

		found.sort(key=lambda r: flt(r.get(key)), reverse=sort.startswith("-"))
	elif key == "arrival" or key in logistics_packing.WORK_DATES:
		descending = sort.startswith("-")

		def date_key(row):
			value = parse_date(row.get(key))
			return date.fromisoformat(value) if value else (date.min if descending else date.max)

		found.sort(key=date_key, reverse=descending)
	else:
		found.sort(
			key=lambda r: str(
				r.get(key) or (r.get("purchase_refs") if key == "order" else "") or ""
			).casefold(),
			reverse=not sort or sort.startswith("-"),
		)
	return found, sorted(years, reverse=True)
