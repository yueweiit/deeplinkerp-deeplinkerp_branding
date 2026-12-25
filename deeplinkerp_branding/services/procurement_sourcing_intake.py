"""Project archived purchasing facts into sourcing. A budget is never an offer."""

from datetime import UTC, date
from decimal import Decimal

from . import procurement_source_kind as kinds
from . import purchase_source_contract as contract
from .operating_expense_contract import digest

HANDOFF_START = "2026-11-01"


def production_approval(source):
	return (
		str(source.get("apply_date") or "") >= HANDOFF_START
		and kinds.goods_lane(source) == "Production"
		and contract.approval_stage(source) == "pending"
		and not source.get("is_reimbursement")
		and source.get("sourcing_kind") == "goods"
	)


def handoff_stage(source, lines, services=(), *, shipment=False):
	"""Classify the original form, never an ERP correction, inferred price or budget."""
	if not contract.approval_stage(source):
		return None
	if shipment:
		if (
			str(source.get("apply_date") or "") < "2026-08-01"
			or contract.oa.normalized(source.get("region"))
			not in {"中国china", "中国 china", "中国", "china"}
			or source.get("is_reimbursement")
		):
			return "history"
	elif not production_approval(source) and kinds.application_day(source) < HANDOFF_START:
		return "history"
	kind = source.get("sourcing_kind")
	if kind != "goods":
		return kind if kind in ("service", "subcontract") else "unclassified"
	if source.get("sourcing_tables_uncertain") or source.get("ambiguous_purchase_tables"):
		return "unclassified"
	line_kinds = {kinds.line_kind(line, services) for line in lines}
	if "goods" in line_kinds and len(line_kinds) > 1:
		return "mixed"
	if line_kinds == {"subcontract"}:
		return "subcontract"
	if line_kinds and "goods" not in line_kinds:
		return "service"
	if not lines:
		return "unclassified"
	# A verified shipment may reference a priced historical request. It still needs
	# independent ERP approval and a submitted quotation before ordering.
	if shipment and line_kinds == {"goods"}:
		return "ready"
	if production_approval(source) and line_kinds == {"goods"}:
		return "ready"
	if all(line["rate"] is not None and Decimal(str(line["rate"])) == 0 for line in lines):
		return "ready"
	if any(
		kinds.placeholder_item_code(line.get("item_code")) and not line.get("code_ambiguous")
		for line in lines
	):
		return "ready"
	return "history"


def recorded_lines(source, processors=()):
	"""Only explicit line prices count, including zero. Do not derive prices from totals."""
	if source.get("ambiguous_purchase_tables"):
		return []  # Both tables remain on the original approval. Never add two alternatives together.
	goods = source.get("items") or []
	terms = source.get("sourcing_line_terms") or []
	evidence = source.get("approval_supplier") or {}
	vendor = None
	# Aggregated evidence can originate from just one item. Never spread that
	# supplier across its unlabelled siblings.
	if not any(row.get("supplier") for row in [*goods, *terms]) and evidence.get("status") == "unique":
		vendor = evidence.get("value")
	result = []
	for n, original in enumerate(goods, 1):
		row = dict(original)
		if n <= len(terms):
			row.update(terms[n - 1])
		result.append(_line(row, f"goods:{n}", vendor, source.get("currency")))
	for n, row in enumerate(processors, 1):
		service = dict(
			row, item_code="DLP-SVC-PROCESSING", item_name=row.get("processing_materials") or "加工服务"
		)
		result.append(
			_line(service, f"service:{n}", row.get("processor_name") or vendor, source.get("currency"))
		)
	return result


def _line(row, key, vendor, currency):
	raw_currency = (
		row.get("currency") if row.get("currency") is not None or row.get("currency_ambiguous") else currency
	)
	rate = None if row.get("rate_invalid") else contract.oa.exact_amount(row.get("rate"))
	return {
		"key": key,
		"item_code": row.get("item_code"),
		"item_name": row.get("item_name"),
		"specification": row.get("specification"),
		"qty": row.get("qty"),
		"uom": row.get("uom"),
		"rate": rate if rate is not None and Decimal(rate) >= 0 else None,
		"supplier": None if row.get("supplier_ambiguous") else row.get("supplier") or vendor,
		"currency": None
		if row.get("currency_ambiguous")
		else contract.oa.CURRENCIES.get(
			contract.oa.normalized(raw_currency), raw_currency if isinstance(raw_currency, str) else None
		),
	}


def line_terms(extracted):
	"""Handle old Spanish variants without changing existing order binding fingerprints."""
	terms = []
	for raw in extracted:
		if raw.get("_purchase_text_source"):
			# The legacy prose parser may assign numbers by position. Never quote or order those guesses.
			terms.append({"rate": None, "qty": None, "supplier": None, "currency": None})
			continue
		columns = set(raw.get("_oa_goods_columns") or raw)
		cells = {
			" ".join(str(k).lower().split()): v
			for k, v in raw.items()
			if k in columns and v is not None and v != ""
		}
		row = {"rate": None, "supplier": None, "currency": None}
		for field, labels in (
			(
				"rate",
				(
					"单价precio",
					"单价precio unitario",
					"单价",
					"采购单价",
					"precio unitario",
					"precio",
					"unit price",
					"unit_price",
					"cotización unitaria",
				),
			),
			("supplier", ("供应商", "供应商proveedor", "供应商supplier", "proveedor", "supplier")),
			("currency", ("币种moneda", "币种", "采购币种", "moneda", "currency", "purchase_currency")),
		):
			values = {str(cells[label]).strip() for label in labels if label in cells}
			if values:
				row[field] = next(iter(values)) if len(values) == 1 else None
				if len(values) != 1:
					row["rate_invalid" if field == "rate" else field + "_ambiguous"] = True
		terms.append(row)
	return terms


_EXTRA_CELLS = {
	"item_code": ("código", "sku", "item code", "código de material", "código del artículo"),
	"item_name": (
		"nombre del artículo",
		"nombre de artículo",
		"nombre del material",
		"nombre del producto",
		"artículo",
		"producto",
	),
	"specification": ("especificación", "especificaciones", "modelo"),
	"uom": ("unidad de medida",),
	"amount": ("金额合计", "monto total", "importe total", "total", "subtotal", "importe de la partida"),
	"rate": ("precio", "precio unitario", "unit price", "cotización unitaria"),
	"currency": ("moneda",),
	"supplier": ("proveedor",),
}
_CELL_KEYS = {
	field: tuple(kinds._key(a) for a in (*aliases, *_EXTRA_CELLS.get(field, ())))
	for field, aliases in contract.ITEM_ALIASES.items()
}


def _goods_cells(cells):
	from .purchase_source_adaptation import _label_matches

	labels = [
		(kinds._key(k), str(v).strip())
		for k, v in cells.items()
		if not k.startswith("_") and v is not None and str(v).strip()
	]
	result = {}
	for field, aliases in _CELL_KEYS.items():
		values = {v for k, v in labels if any(_label_matches(k, alias) for alias in aliases)}
		if len(values) == 1:
			(value,) = values
			result[field] = contract.oa.exact_amount(value) if field in ("qty", "rate", "amount") else value
			if result[field] is None:
				result[field + "_invalid"] = value
		elif values:
			result[field + "_ambiguous"] = sorted(values)
	return result


def form_tables(fields):
	"""Use the same recursive, bilingual detail-table projection for the queue and all subsequent writes."""
	from overseas_costing.scripts.import_oa_logistics import _flatten_dingtalk_table_row

	from .purchase_source_adaptation import _rows_value, processor_rows

	tables, uncertain = {}, False
	for field in fields:
		name = kinds._key(kinds.field_name(field))
		kind = next((k for k, names in kinds.TABLE_LABELS.items() if kinds._starts(name, names)), None)
		if not kind or not field.get("value"):
			continue
		try:
			rows = _rows_value(field["value"])
			if not isinstance(rows, list):
				raise ValueError
			if not rows:
				continue
			parsed = []
			for raw in rows:
				flat = _flatten_dingtalk_table_row({"rowValue": raw} if isinstance(raw, list) else raw)
				if kind == "goods":
					values = _goods_cells(flat)
				else:
					(values,) = processor_rows(
						[{k: str(v) for k, v in flat.items() if not k.startswith("_")}]
					)
				if not any(
					v is not None
					for k, v in values.items()
					if k not in ("source_row_key", "source_row_index")
				):
					if any(not k.startswith("_") for k in flat):
						uncertain = True
					continue
				parsed.append(values)
			if parsed:
				if kind in tables:
					uncertain = True  # Never concatenate alternative populated tables silently.
				tables.setdefault(kind, []).extend(parsed)
		except (TypeError, ValueError):
			uncertain = True
	return {"sourcing_tables": tables, "sourcing_tables_uncertain": uncertain}


def original_goods_cells(source, lines):
	tables = source.get("sourcing_tables") or {}
	raw = (source.get("original_fields") or {}).get("items")
	if not tables and raw and not source.get("ambiguous_purchase_tables"):
		tables = form_tables([{"name": "需求明细", "value": raw}])["sourcing_tables"]
	if not tables:
		return lines
	goods = [r for r in lines if r["key"].startswith("goods:")]
	if "goods" in tables:
		goods = recorded_lines({**source, "items": tables["goods"], "sourcing_line_terms": []})
		for row, cells in zip(goods, tables["goods"], strict=False):
			row["code_ambiguous"] = bool(cells.get("item_code_ambiguous"))
	services = [r for r in lines if r["key"].startswith("service:")]
	if "processors" in tables:
		services = recorded_lines({**source, "items": [], "sourcing_line_terms": []}, tables["processors"])
	return goods + services


def _source_facts(doc, source):
	from . import purchase_source_rules as rules
	from . import purchase_source_service as service

	if source.get(contract.PURCHASING_SUBJECT_FIELD):
		company = rules.purchasing_subject(source)
	elif source.get("purchasing_company_status") in ("unique", "ambiguous"):
		company = service._role_candidate(source, "purchasing_company", "Company")["value"]
	else:
		company = service._confirmed_company(doc) or rules.reviewed_subsidiary(source, doc)
	try:
		processors = rules.processors(source) if source.get("processors") else []
		lines = recorded_lines(source, processors)
	except ValueError:
		lines = []  # A malformed service table cannot be omitted from an otherwise orderable request.
	due = source.get("schedule_date")
	try:
		due = date.fromisoformat(str(due)[:10]).isoformat()
	except ValueError:
		due = None
	unresolved = (
		[source.get("items"), source.get("sourcing_line_terms"), source.get("processors")]
		if not lines
		else None
	)
	version = digest([source.get("oa_identity"), source.get("eligible"), unresolved, company, due, lines])
	return company, due, lines, version


def route_cached(doc, source):
	from . import procurement_sourcing as sourcing
	from .purchase_source_service import SOURCE_ID_FIELD

	# Verified DingTalk workflows have their own live queue and keep their ERP mirror for fulfillment.
	if doc.get(SOURCE_ID_FIELD):
		return None

	agreed = contract.intake_stage(source) == "pending"
	if not agreed:
		# This only closes an existing demand; refused applications are not imported.
		return sourcing.upsert_source(doc.name, None, source["version"], [], eligible=False)
	company, due, lines, version = _source_facts(doc, source)
	identity = source.get("oa_identity") or {}
	return sourcing.upsert_source(
		doc.name,
		company,
		version,
		lines,
		source_ref={"business_id": source.get("business_id"), **identity},
		requested_amount=source.get("requested_amount"),
		currency=source.get("currency"),
		due_date=due,
	)


def assert_current(source_name, source_version):
	"""A withdrawal or a newer item/price must win, even between scheduled imports."""
	import frappe

	from . import purchase_source_service as service

	doc = frappe.get_doc(service.DOCTYPE, source_name)
	source, _ = service._fresh_source(doc, cashier=[])
	if (
		contract.intake_stage(source) != "pending"
		or doc.get("purchase_order")
		or service._has_other_purchase_order(doc)
	):
		frappe.throw(frappe._("原采购申请已失效或已关联订单，请刷新采购需求。"))
	if _source_facts(doc, source)[-1] != source_version:
		frappe.throw(frappe._("原采购明细已更新，请同步后重新选商审批。"))


def install():
	"""Install just this feature on an existing site; no voucher writes or full migration."""
	import frappe

	from ..procurement_navigation import ensure_procurement_navigation

	for kind, name in (
		("doctype", "dlp_sourcing_order"),
		("doctype", "dlp_sourcing_quote"),
		("doctype", "dlp_sourcing_request"),
		("page", "procurement_sourcing"),
	):
		frappe.reload_doc("deeplinkerp_branding", kind, name, force=True)
	return {
		"request": bool(frappe.db.exists("DocType", "DLP Sourcing Request")),
		"page": bool(frappe.db.exists("Page", "procurement-sourcing")),
		"navigation": ensure_procurement_navigation(),
	}


def enroll_cached(start_after="", limit=30):
	"""Re-read one small batch of archived applications, without writing any OA or PO."""
	from datetime import datetime, timezone

	import frappe

	from . import purchase_source_service as service
	from .operating_expenses import _oa_connection

	if frappe.session.user != "Administrator":
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	rows = frappe.get_all(
		service.DOCTYPE,
		filters={
			"name": [">", start_after],
			service.SOURCE_ID_FIELD: ["is", "set"],
			"purchase_order": ["is", "not set"],
			"source_invalid": 0,
			"apply_date": [">=", contract.HISTORICAL_DRAFT_START],
		},
		fields=["name", service.SOURCE_FIELD],
		order_by="name asc",
		limit=min(max(int(limit), 1), 50),
	)
	candidates = {}
	for row in rows:
		source = service._json(row.get(service.SOURCE_FIELD))
		if contract.intake_stage(source) == "pending":
			identity = source["oa_identity"]
			key = (identity["corp_id"], identity["process_instance_id"])
			if key in candidates:
				raise ValueError("Duplicate archived OA identity")
			candidates[key] = (row.name, source)
	processed = 0
	if candidates:
		fresh, _ = service.oa.read_page(
			_oa_connection()._connection,
			len(candidates),
			datetime.now(UTC).isoformat(),
			identities=list(candidates),
			process_codes=contract.PROCESS_CODES,
			ongoing=True,
		)
		current = {}
		for raw in fresh:
			occurrences = contract._field_occurrences(raw)
			if contract.in_scope(raw, occurrences=occurrences, ongoing=True):
				current[(raw["corp_id"], raw["process_instance_id"])] = service._normalize(
					raw, occurrences=occurrences
				)
		for key, (name, cached) in candidates.items():
			doc = frappe.get_doc(service.DOCTYPE, name, for_update=True)
			if doc.get("purchase_order") or service._has_other_purchase_order(doc):
				continue
			if service._json(doc.get(service.SOURCE_FIELD)).get("version") != cached.get("version"):
				continue  # The regular intake processed a more recent version while the archive was read.
			source = current.get(key) or {**cached, "eligible": False}
			processed += int(bool(route_cached(doc, source)) and contract.intake_stage(source) == "pending")
	return {"processed": processed, "next": rows[-1].name if rows else None}
