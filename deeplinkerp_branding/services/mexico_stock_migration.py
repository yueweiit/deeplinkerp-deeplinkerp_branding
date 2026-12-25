"""Build a row-level proposal and post reviewed balances in native ERP stock documents."""

import hashlib
import json
from collections import defaultdict
from decimal import Decimal

import frappe

from .mexico_factory import (
	BRANCHES,
	COMPANY_ROOT,
	MOLDES,
	OLD_LABELS,
	SUFFIX,
	YUEWEI,
	branch_for,
	load_catalog,
)


def amount(value):
	return Decimal(str(value or 0))


def balance_rows():
	return frappe.db.sql(
		"""
		SELECT b.item_code, b.warehouse, w.company, w.warehouse_name, w.parent_warehouse,
			i.item_group, i.item_name, i.custom_mes_bom_product, i.stock_uom, i.disabled, i.has_serial_no, i.has_batch_no,
			b.actual_qty, b.stock_value, b.valuation_rate, b.reserved_qty, b.reserved_qty_for_production,
			b.reserved_qty_for_sub_contract, b.reserved_stock, b.reserved_qty_for_production_plan
		FROM tabBin b JOIN tabWarehouse w ON w.name=b.warehouse JOIN tabItem i ON i.name=b.item_code
		WHERE w.company IN (%s,%s) AND (b.actual_qty <> 0 OR b.stock_value <> 0)
		ORDER BY w.company, b.warehouse, b.item_code
	""",
		(YUEWEI, MOLDES),
		as_dict=True,
	)


def warehouse_index():
	from custom_filters.warehouse_query import warehouse_location_code

	index = {}
	for w in frappe.get_all(
		"Warehouse",
		filters={"company": ["in", list(SUFFIX)], "is_group": 0, "disabled": 0},
		fields=["name", "warehouse_name", "company", "parent_warehouse"],
		limit_page_length=0,
	):
		branch = branch_for(w.parent_warehouse, w.company)
		slot = warehouse_location_code(w.warehouse_name)
		if branch and slot:
			key = (w.company, branch, slot)
			if key in index:
				raise ValueError(f"Duplicate active warehouse location {key}")
			index[key] = w.name
	return index


def holding_warehouse(company, branch):
	return "Saldo " + BRANCHES[branch] + SUFFIX[company]


def open_warehouse_links(codes=(), *, lock_codes=False):
	# Native Bin reservations do not include every unfinished picking instruction.
	if lock_codes and (
		not codes or frappe.db.sql("SELECT @@tx_isolation")[0][0] not in ("REPEATABLE-READ", "SERIALIZABLE")
	):
		raise ValueError("The shared stock transfer requires locking reads for a specific set of items")
	from frappe.query_builder.functions import Coalesce

	def draft(p, i):
		return p.docstatus == 0

	def outstanding(p, i):
		return (p.docstatus == 1) & p.status.notin(["Closed", "Completed"])

	definitions = (
		(
			"Material Request",
			"Material Request Item",
			lambda p, i: (
				i.warehouse,
				i.from_warehouse,
				i.custom_verified_pick_warehouse,
				p.set_from_warehouse,
				p.set_warehouse,
			),
			lambda p, i: draft(p, i)
			| ((p.docstatus == 1) & p.status.notin(["Stopped", "Cancelled"]) & (i.stock_qty > i.ordered_qty)),
		),
		(
			"Sales Order",
			"Sales Order Item",
			lambda p, i: (i.warehouse, p.set_warehouse),
			lambda p, i: draft(p, i)
			| (
				outstanding(p, i)
				& (Coalesce(p.custom_delegated_fulfilment, 0) == 0)
				& (i.qty > i.delivered_qty)
			),
		),
		(
			"Stock Entry",
			"Stock Entry Detail",
			lambda p, i: (i.s_warehouse, i.t_warehouse, p.from_warehouse, p.to_warehouse),
			draft,
		),
		("Delivery Note", "Delivery Note Item", lambda p, i: (i.warehouse, i.target_warehouse), draft),
		(
			"Purchase Order",
			"Purchase Order Item",
			lambda p, i: (i.warehouse, i.from_warehouse),
			lambda p, i: draft(p, i) | (outstanding(p, i) & (i.qty > i.received_qty)),
		),
		(
			"Purchase Receipt",
			"Purchase Receipt Item",
			lambda p, i: (i.warehouse, i.rejected_warehouse, i.from_warehouse),
			draft,
		),
		(
			"Pick List",
			"Pick List Item",
			lambda p, i: (i.warehouse,),
			lambda p, i: draft(p, i) | ((p.docstatus == 1) & p.status.notin(["Completed", "Cancelled"])),
		),
		(
			"Work Order",
			"Work Order Item",
			lambda p, i: (i.source_warehouse, p.wip_warehouse),
			lambda p, i: p.docstatus.isin([0, 1])
			& p.status.notin(["Completed", "Closed", "Stopped", "Cancelled"]),
		),
	)
	links = defaultdict(set)
	item_codes = sorted(set(codes))
	for parent, child, fields, condition in definitions:
		p, i = frappe.qb.DocType(parent), frappe.qb.DocType(child)
		if lock_codes:
			# Lock the indexed SKU ranges (including gaps) and their original headers
			# before checking outstanding work. A new request cannot enter mid-transfer.
			documents = (
				frappe.qb.from_(i)
				.select(i.parent)
				.where(i.item_code.isin(item_codes))
				.orderby(i.item_code, i.name)
				.for_update()
				.run()
			)
			parents = sorted({r[0] for r in documents})
			for start in range(0, len(parents), 500):
				(
					frappe.qb.from_(p)
					.select(p.name)
					.where(p.name.isin(parents[start : start + 500]))
					.orderby(p.name)
					.for_update()
					.run()
				)
		query = (
			frappe.qb.from_(p)
			.join(i)
			.on(i.parent == p.name)
			.select(p.name, i.item_code, *fields(p, i))
			.where(p.company.isin(list(SUFFIX)))
			.where(condition(p, i))
		)
		if item_codes:
			query = query.where(i.item_code.isin(item_codes))
		if lock_codes:
			query = query.for_update()
		rows = query.run()
		for doc, code, *warehouses in rows:
			for wh in set(value for value in warehouses if value):
				links[wh, code].add(doc)
	return links


def preview():
	catalog = load_catalog()
	locations = warehouse_index()
	links = open_warehouse_links()
	result = []
	for row in balance_rows():
		proposal = propose(row, catalog, locations)
		documents = links.get((row.warehouse, row.item_code))
		if documents and proposal["action"] in ("迁移", "联动未结业务"):
			proposal.update(action="联动未结业务", reason="需切换未结单据：" + ", ".join(sorted(documents)))
		result.append(proposal)
	return result


def propose(b, catalog, locations):
	from custom_filters.warehouse_query import warehouse_location_code

	source = b.company
	source_branch = branch_for(b.parent_warehouse, source)
	slot = warehouse_location_code(b.warehouse_name) if source_branch else ""
	assignment = catalog.assign(b.item_code, b.item_group, b.custom_mes_bom_product, b.item_name)
	branch = assignment.category
	if branch == "material" and (source_branch == "iml" or b.warehouse_name == "IML 仓库"):
		branch = "iml"
	target = assignment.company
	result = dict(
		item_code=b.item_code,
		stock_uom=b.stock_uom,
		source_company=source,
		source_warehouse=b.warehouse,
		source_location=slot,
		target_company=target,
		target_branch=BRANCHES.get(branch, ""),
		target_location="",
		target_warehouse="",
		quantity=str(amount(b.actual_qty)),
		stock_value=str(amount(b.stock_value)),
		valuation_rate=str(amount(b.valuation_rate)),
		evidence=assignment.evidence,
		action="保留原账",
		reason="",
	)
	if not target:
		result["reason"] = assignment.evidence
		return result
	if target == source and branch == source_branch:
		result.update(target_warehouse=b.warehouse, target_location=slot, action="原仓保留")
		return result
	location = slot if source_branch == branch else ""
	dst = locations.get((target, branch, location))
	if location and not dst and target == MOLDES:
		dst = location + " " + BRANCHES[branch] + SUFFIX[target]
	dst = dst or holding_warehouse(target, branch)
	result.update(target_warehouse=dst, target_location=location, action="迁移")
	if b.has_serial_no or b.has_batch_no or b.disabled or amount(b.actual_qty) <= 0:
		result.update(action="保留原账", reason="需核对批号、序列号、停用物料或非正余额")
	elif any(
		amount(b.get(field))
		for field in (
			"reserved_qty",
			"reserved_stock",
			"reserved_qty_for_production",
			"reserved_qty_for_sub_contract",
			"reserved_qty_for_production_plan",
		)
	):
		result.update(action="联动未结业务", reason="先承接原预留与订单")
	elif slot and source_branch != branch:
		result.update(action="保留原账", reason="当前实物库位与目标仓别不同，需确认移库库位")
	return result


def fingerprint(rows):
	data = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(data.encode()).hexdigest()


def ensure_warehouse(name, company, parent, group):
	values = frappe.db.get_value(
		"Warehouse", name, ["company", "parent_warehouse", "is_group", "disabled"], as_dict=True
	)
	if values:
		if (
			values.company != company
			or values.parent_warehouse != parent
			or bool(values.is_group) != bool(group)
			or values.disabled
		):
			raise ValueError(f"Warehouse mismatch: {name}")
		return
	label = name.removesuffix(SUFFIX[company])
	doc = frappe.get_doc(
		doctype="Warehouse",
		company=company,
		warehouse_name=label,
		parent_warehouse=parent,
		is_group=int(group),
	)
	doc.insert()
	if doc.name != name:
		raise ValueError(f"Warehouse identity mismatch: {name}")


def setup_moldes_roots():
	for label in BRANCHES.values():
		ensure_warehouse(label + SUFFIX[MOLDES], MOLDES, COMPANY_ROOT[MOLDES], True)


def posting_parent(branch, company):
	for label in (BRANCHES[branch], OLD_LABELS[branch]):
		name = label + SUFFIX[company]
		if frappe.db.exists("Warehouse", {"name": name, "company": company, "disabled": 0, "is_group": 1}):
			return name
	raise ValueError(f"Missing warehouse group {company} / {branch}")


def _stock_state(code, warehouse, posting):
	# Lock the current Bin and independently check the last ledger balance, including
	# future-dated entries. A concurrent posting cannot turn a reviewed delta into a reset.
	row = (
		frappe.db.get_value(
			"Bin",
			{"item_code": code, "warehouse": warehouse},
			[
				"actual_qty",
				"stock_value",
				"reserved_qty",
				"reserved_stock",
				"reserved_qty_for_production",
				"reserved_qty_for_production_plan",
				"reserved_qty_for_sub_contract",
			],
			as_dict=True,
			for_update=True,
		)
		or {}
	)
	qty, value = amount(row.get("actual_qty")), amount(row.get("stock_value"))
	latest = frappe.db.sql(
		"""
		SELECT qty_after_transaction, stock_value, posting_datetime FROM `tabStock Ledger Entry`
		WHERE item_code=%s AND warehouse=%s AND is_cancelled=0
		ORDER BY posting_datetime DESC, creation DESC, name DESC LIMIT 1 FOR UPDATE""",
		(code, warehouse),
	)
	if latest:
		ledger_qty, ledger_value, last_time = latest[0]
		if last_time > posting or qty != amount(ledger_qty) or value != amount(ledger_value):
			raise ValueError(
				f"Current ledger differs from Bin / future movement: {code} {warehouse} Bin={qty}/{value} SLE={ledger_qty}/{ledger_value} at {last_time} posting {posting}"
			)
	elif qty or value:
		raise ValueError(f"No ledger entry: {code} {warehouse}")
	reserved = any(amount(v) for k, v in row.items() if k.startswith("reserved"))
	return qty, value, reserved


def _voucher(name, company, expected, posting):
	items = []
	for (code, warehouse), (qty, value) in sorted(expected.items()):
		items.append(
			dict(
				item_code=code,
				warehouse=warehouse,
				qty=qty,
				valuation_rate=value / qty if qty else 0,
				allow_zero_valuation_rate=int(not value),
			)
		)
	doc = frappe.get_doc(
		doctype="Stock Reconciliation",
		company=company,
		purpose="Stock Reconciliation",
		posting_date=posting.date(),
		posting_time=posting.time(),
		set_posting_time=1,
		items=items,
	)
	doc.insert(set_name=name)
	doc.submit()
	if doc.docstatus != 1:
		raise ValueError(f"Native stock document not submitted: {name}")


def _audit_movements(name, deltas):
	actual = frappe.db.sql(
		"""
		SELECT s.item_code, s.warehouse, s.qty_after_transaction - i.current_qty, s.stock_value_difference
		FROM `tabStock Ledger Entry` s JOIN `tabStock Reconciliation Item` i
		  ON i.parent=s.voucher_no AND i.name=s.voucher_detail_no AND i.item_code=s.item_code AND i.warehouse=s.warehouse
		WHERE s.voucher_type='Stock Reconciliation' AND s.voucher_no=%s AND s.is_cancelled=0
		  AND i.docstatus=1 AND i.qty=s.qty_after_transaction""",
		name,
	)
	observed = {(code, wh): (amount(q), amount(v)) for code, wh, q, v in actual}
	if len(actual) != len(deltas) or observed != deltas:
		differences = [
			(key, deltas.get(key), observed.get(key))
			for key in set(deltas) | set(observed)
			if deltas.get(key) != observed.get(key)
		]
		raise ValueError(f"Stock movements differ for {name}: {differences[:5]}")


def _remaining_stock_covers_issues(row, links):
	"""Allow a reviewed same-shelf shared split only when the source can still issue every open request."""
	if not (
		row.get("preserve_open_issues")
		and row["action"] == "按半数迁移"
		and row["source_company"] == YUEWEI
		and row["target_company"] == MOLDES
		and row.get("source_location")
		and row["source_location"] == row.get("target_location")
	):
		return False
	requests = frappe.db.sql(
		"""
		SELECT p.name, p.docstatus, p.material_request_type, i.stock_uom, i.stock_qty
		FROM `tabMaterial Request Item` i JOIN `tabMaterial Request` p ON p.name=i.parent
		WHERE i.item_code=%s AND p.name IN %s AND p.company=%s AND (p.docstatus=0 OR
			(p.docstatus=1 AND p.status NOT IN ('Stopped','Cancelled') AND i.stock_qty>i.ordered_qty))
		ORDER BY p.name,i.name FOR UPDATE""",
		(row["item_code"], tuple(sorted(links)), YUEWEI),
	)
	if {name for name, *_ in requests} != links:
		return False
	required = Decimal(0)
	for _, status, kind, unit, qty in requests:
		if status != 1 or kind != "Material Issue" or unit != row["stock_uom"] or amount(qty) <= 0:
			return False
		# Reserve the full requested quantity even if the request has been partly issued.
		required += amount(qty)
	kept = amount(row["source_quantity_before"]) - amount(row["quantity"])
	return kept >= required


def post_batch(rows):
	"""Post one previously revalidated company-pair batch in the caller's transaction."""
	from frappe.utils import now_datetime

	if not rows or len(rows) > 40 or any(r["action"] not in ("迁移", "按半数迁移") for r in rows):
		raise ValueError("Invalid proposed stock moves")
	src, dst = rows[0]["source_company"], rows[0]["target_company"]
	if (
		src not in SUFFIX
		or dst not in SUFFIX
		or any((r["source_company"], r["target_company"]) != (src, dst) for r in rows)
	):
		raise ValueError("Mixed or unsupported factory batch")
	native_step = Decimal(1).scaleb(-int(frappe.db.get_default("float_precision") or 2))
	source_before = {}
	source_delta, target_delta = {}, defaultdict(lambda: (Decimal(0), Decimal(0)))
	branches = {label: key for key, label in BRANCHES.items()}
	for row in rows:
		code = row["item_code"]
		source, target = (code, row["source_warehouse"]), (code, row["target_warehouse"])
		qty, value = amount(row["quantity"]), amount(row["stock_value"])
		if qty <= 0 or value < 0 or source in source_delta or source == target:
			raise ValueError(f"Invalid proposal: {source}")
		source_delta[source] = (-qty, -value)
		source_before[source] = (
			amount(row.get("source_quantity_before", qty)),
			amount(row.get("source_value_before", value)),
		)
		q0, v0 = target_delta[target]
		target_delta[target] = (q0 + qty, v0 + value)
	if set(source_delta) & set(target_delta):
		raise ValueError("Overlapping source and target in a single batch")
	key = "MX5-" + fingerprint(rows)[:24]
	names = (key + "-OUT", key + "-IN")
	status = [frappe.db.get_value("Stock Reconciliation", n, "docstatus") for n in names]
	if any(s is not None for s in status):
		if status != [1, 1]:
			raise ValueError(f"Incomplete stock document pair: {key}")
		for name, changes in zip(names, (source_delta, target_delta), strict=False):
			_audit_movements(name, changes)
		return names
	links = open_warehouse_links(
		[r["item_code"] for r in rows], lock_codes=any(r.get("preserve_open_issues") for r in rows)
	)
	for row in rows:
		open_docs = links.get((row["source_warehouse"], row["item_code"]))
		if open_docs and not _remaining_stock_covers_issues(row, open_docs):
			raise ValueError(f"New open document at {row['source_warehouse']} / {row['item_code']}")
		branch = branches[row["target_branch"]]
		parent = posting_parent(branch, dst)
		ensure_warehouse(row["target_warehouse"], dst, parent, False)
	posting = now_datetime().replace(microsecond=0)
	initial = {pair: _stock_state(*pair, posting) for pair in sorted(set(source_delta) | set(target_delta))}
	expected = {}
	for pair, (q, v) in source_delta.items():
		q0, v0 = source_before[pair]
		if initial[pair] != (q0, v0, False) or q0 + q < 0 or v0 + v < 0:
			raise ValueError(f"Source balance or reservation changed: {pair}")
		expected[pair] = (q0 + q, v0 + v)
	for pair, (q, v) in target_delta.items():
		q0, v0, _ = initial[pair]
		expected[pair] = (q0 + q, v0 + v)
	if any(qty != qty.quantize(native_step) for qty, _ in expected.values()) or any(
		qty != qty.quantize(native_step) for qty, _ in source_before.values()
	):
		raise ValueError("Keep the original balances at the existing posting precision")
	for name, company, changes in zip(names, (src, dst), (source_delta, target_delta), strict=False):
		_voucher(name, company, {pair: expected[pair] for pair in changes}, posting)
		_audit_movements(name, changes)
	for pair, state in expected.items():
		if _stock_state(*pair, posting)[:2] != state:
			raise ValueError(f"Post-transfer balance mismatch: {pair}")
	return names


def execute_reviewed(rows):
	"""CLI cutover, using the exported reviewed lines; each pair commits atomically."""
	from deeplinkerp_branding.services.purchase_repost_boundary import initialize

	initialize()
	live = {(r["source_warehouse"], r["item_code"]): r for r in preview()}
	eligible = defaultdict(list)
	for row in rows:
		if row["action"] == "迁移":
			eligible[(row["source_company"], row["target_company"])].append(row)
	for pair in sorted(eligible):
		proposals = sorted(eligible[pair], key=lambda r: (r["source_warehouse"], r["item_code"]))
		for offset in range(0, len(proposals), 32):
			batch = proposals[offset : offset + 32]
			prefix = "MX5-" + fingerprint(batch)[:24]
			try:
				if not frappe.db.exists("Stock Reconciliation", prefix + "-OUT"):
					if any(live.get((r["source_warehouse"], r["item_code"])) != r for r in batch):
						raise ValueError(f"Reviewed row changed before cutover: {prefix}")
				names = post_batch(batch)
				frappe.db.commit()
				print(json.dumps({"documents": names, "rows": len(batch)}, ensure_ascii=False), flush=True)
			except Exception:
				frappe.db.rollback()
				raise
