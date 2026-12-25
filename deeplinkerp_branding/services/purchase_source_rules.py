"""Confirmed purchase-source mappings and native Item adoption in the caller's transaction."""

from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

import frappe
from frappe import _

from . import purchase_source_contract as contract
from .operating_expense_contract import digest
from .purchase_source_adaptation import OUTSOURCE_SERVICE_CODE, SERVICE_COUNT_UNITS, SERVICE_ITEM_CODE
from .purchase_source_contract import TEMP_SETTLEMENT_SUPPLIER

DOCTYPE = "Purchase Source Mapping Rule"
ADOPTION_FIELD = "custom_purchase_adaptation_json"
SCOPE_FIELDS = ("corp_id", "process_code", "execution_region", "source_organization", "purchase_type")
CONFIG_FIELDS = (
	"company",
	"supplier",
	"item_group",
	"purchase_uom",
	"service_item_code",
	"service_item_name",
)
_managed = ContextVar("purchase_source_rule_write", default=False)


def _service():
	from . import purchase_source_service

	return purchase_source_service


@contextmanager
def managed_rule_write():
	token = _managed.set(True)
	try:
		yield
	finally:
		_managed.reset(token)


def validate_rule_write(doc):
	if not _managed.get():
		frappe.throw(_("采购映射规则请通过来源预览确认入口保存"), frappe.PermissionError)


def read_item(code):
	if not frappe.db.exists("Item", code):
		return None
	return _service()._native("Item", code).as_dict()


def validate_existing_item(spec, item):
	code = spec["item_code"]
	if item.get("disabled") or not item.get("is_purchase_item"):
		raise ValueError(_("物料 {0} 未启用采购").format(code))
	if int(bool(item.get("is_stock_item"))) != int(bool(spec.get("is_stock_item"))):
		raise ValueError(_("物料 {0} 的库存属性与采购用途冲突").format(code))
	owner = item.get("custom_overseas_business_entity")
	if code == OUTSOURCE_SERVICE_CODE and (
		owner or item.get("stock_uom") != spec.get("uom") or item.get("item_group") != spec.get("item_group")
	):
		raise ValueError(_("外包服务编码不是共享非库存服务，请核对物料主档"))
	if owner and owner != spec.get("company"):
		raise ValueError(_("物料 {0} 的业务归属与采购公司冲突").format(code))
	if item.get("stock_uom") != spec.get("uom"):
		conversions = [
			row.get("conversion_factor")
			for row in item.get("uoms") or []
			if row.get("uom") == spec.get("uom")
		]
		if len(conversions) != 1 or conversions[0] is None or Decimal(str(conversions[0])) <= 0:
			raise ValueError(_("物料 {0} 的采购单位缺少明确的正数换算").format(code))


def item_specs(plan):
	result = {}
	for row in plan["items"]:
		spec = {key: row.get(key) for key in ("item_code", "item_name", "item_group", "uom", "is_stock_item")}
		spec["company"] = plan.get("company")
		if not spec["item_code"]:
			raise ValueError(_("原单缺少可靠物料编码，不能自动创建物料"))
		if spec["item_code"] == OUTSOURCE_SERVICE_CODE and (
			spec["is_stock_item"] or contract.oa.normalized(spec["uom"]) not in SERVICE_COUNT_UNITS
		):
			raise ValueError(_("外包服务编码不能用于实物或其他计量单位"))
		previous = result.get(spec["item_code"])
		if previous and previous != spec:
			raise ValueError(_("同一物料 {0} 的名称、单位或属性冲突").format(spec["item_code"]))
		result[spec["item_code"]] = spec
	return list(result.values())


def check_item_creation(spec):
	from .procurement_source_kind import placeholder_item_code

	if placeholder_item_code(spec.get("item_code")):
		raise ValueError(
			_("原单物料编码 {0} 是占位值，缺少可靠物料编码，不能自动创建物料").format(
				spec.get("item_code") or "—"
			)
		)
	service = _service()
	if not all(spec.get(key) for key in ("item_code", "item_name", "item_group", "uom", "company")):
		raise ValueError(
			_("新物料 {0} 的名称、物料组、单位或公司待确认").format(spec.get("item_code") or "—")
		)
	group = service._native("Item Group", spec["item_group"])
	service._native("UOM", spec["uom"])
	if group.get("is_group"):
		raise ValueError(_("自动新增物料必须选择末级物料组"))
	if not frappe.has_permission("Item", "create"):
		frappe.throw(_("没有权限新建采购物料"), frappe.PermissionError)
	service._write_fields(
		"Item",
		{"item_code", "item_name", "item_group", "stock_uom", "is_stock_item", "is_purchase_item"}
		| ({"is_sales_item"} if spec["item_code"] == OUTSOURCE_SERVICE_CODE else set()),
	)


def ensure_items(plan):
	"""Caller owns the source/Item leases and rollback boundary; never commit or update existing Items."""
	specs = item_specs(plan)
	states = [(spec, read_item(spec["item_code"])) for spec in specs]
	for spec, item in states:
		if item:
			validate_existing_item(spec, item)
		else:
			check_item_creation(spec)
	created = []
	for spec, item in states:
		if item:
			continue
		doc = frappe.new_doc("Item")
		doc.item_code, doc.item_name = spec["item_code"], spec["item_name"]
		doc.item_group, doc.stock_uom = spec["item_group"], spec["uom"]
		doc.is_stock_item, doc.is_purchase_item = spec["is_stock_item"], 1
		if spec["item_code"] == OUTSOURCE_SERVICE_CODE:
			doc.is_sales_item = 0
		if doc.meta.has_field("custom_overseas_business_entity"):
			_service()._write_fields("Item", {"custom_overseas_business_entity"})
			doc.custom_overseas_business_entity = (
				None if spec["item_code"] == OUTSOURCE_SERVICE_CODE else spec["company"]
			)
		doc.insert()
		created.append(doc.name)
	return created


def processors(source):
	from overseas_costing.scripts.import_oa_logistics import _flatten_dingtalk_table_row

	from . import purchase_source_adaptation as adaptation

	return adaptation.processor_rows(source.get("processors"), flatten_row=_flatten_dingtalk_table_row)


def rule_for(source):
	from . import purchase_source_adaptation as adaptation

	if not frappe.db.exists("DocType", DOCTYPE):
		return None
	try:
		key = adaptation.scope_key(adaptation.scope(source))
	except ValueError:
		return None
	if not frappe.db.exists(DOCTYPE, key):
		return None
	rule = frappe.get_doc(DOCTYPE, key)
	if not rule.enabled:
		return None
	return {
		field: rule.get(field)
		for field in (*SCOPE_FIELDS, *CONFIG_FIELDS, "scope_key", "enabled", "rule_version")
	}


def candidate_rule(source, values):
	from . import purchase_source_adaptation as adaptation

	if not isinstance(values, dict) or set(values) - set(CONFIG_FIELDS):
		raise ValueError(_("采购映射规则字段无效"))
	scope = adaptation.scope(source)
	key = adaptation.scope_key(scope)
	result = {field: str(values.get(field) or "").strip() for field in CONFIG_FIELDS}
	result["service_item_code"] = result["service_item_code"] or "DLP-SVC-PROCESSING"
	result["service_item_name"] = result["service_item_name"] or "加工服务"
	if any(not result[field] for field in ("company", "supplier", "item_group", "purchase_uom")):
		raise ValueError(_("请明确采购公司、统一结算供应商、物料组和计价单位"))
	for field in ("service_item_code", "service_item_name"):
		if len(result[field]) > 140:
			raise ValueError(_("服务物料编码或名称过长"))
	result.update(scope, scope_key=key, enabled=1)
	return result


def canonical_roles(source, *, suppliers=True):
	"""Resolve exact native IDs/display labels through the existing ACL matcher."""
	result = copy.deepcopy(source)
	roles = [(result, "purchasing_company", "Company")]
	if suppliers:
		roles.extend((row, "supplier", "Supplier") for row in [result, *(result.get("items") or [])])
	for row, key, doctype in roles:
		if not row.get(key):
			continue
		candidate = _service()._role_candidate(row, key, doctype)
		if candidate["status"] == "unique":
			row[key] = candidate["value"]
		elif candidate["status"] == "unreadable":
			frappe.throw(_("没有权限查看采购公司或供应商"), frappe.PermissionError)
		elif candidate["status"] == "ambiguous":
			row[key + "_status"] = "ambiguous"
	return result


def purchasing_subject(source):
	"""Resolve a stated service/business subject, never an inferred beneficiary."""
	subject = source.get(contract.PURCHASING_SUBJECT_FIELD) or {}
	if subject.get("status") != "unique":
		return None
	return _service()._role_candidate(
		{"company": subject["value"], "company_status": "unique"}, "company", "Company"
	)["value"]


def reviewed_subsidiary(source, doc, versions=None):
	"""Reuse only an exact subsidiary assignment previously reviewed for this approval."""
	service = _service()
	company = doc.get(service.BENEFICIARY_FIELD) if doc else None
	approval = source.get("business_id")
	if not (company and approval):
		return None
	if versions is None:
		versions = frappe.get_all(
			"Version",
			filters={
				"ref_doctype": service.DOCTYPE,
				"docname": doc.name,
				"data": ["like", '%"subsidiary_assignment"%'],
			},
			pluck="data",
		)
	for text in versions:
		try:
			data = json.loads(text)
		except (TypeError, ValueError):
			continue
		assignment = data.get("subsidiary_assignment") or {}
		if assignment.get("approval") == approval and any(
			change[0] == service.BENEFICIARY_FIELD and not change[1] and change[2] == company
			for change in data.get("changed", [])
			if len(change) >= 3
		):
			return company
	return None


def _draft_buyer(source, rule, confirmed, doc=None):
	if source.get(contract.PURCHASING_SUBJECT_FIELD):
		company, basis = purchasing_subject(source), "service_subject"
		if confirmed and confirmed != company:
			source["issues"] = [*(source.get("issues") or []), "原审批的服务主体与采购公司不一致，请先核对"]
	elif (
		not confirmed
		and not rule
		and not source.get("purchasing_company")
		and source.get("purchasing_company_status") != "ambiguous"
	):
		company, basis = reviewed_subsidiary(source, doc), "reviewed_subsidiary"
		if not company:
			return rule, None
	else:
		return rule, None
	source.update(purchasing_company=company, purchasing_company_status="unique" if company else "ambiguous")
	# A settlement mapping for another payer cannot follow the approval into this company.
	if rule and rule.get("company") != company:
		rule = None
	return rule, basis if company else None


def _service_purchase_defaults():
	# Reuse the ERP setup's existing group and bilingual unit, never its old company owner.
	legacy = frappe.db.get_value(
		"Item", SERVICE_ITEM_CODE, ("is_stock_item", "item_group", "stock_uom"), as_dict=True
	)
	if (
		legacy
		and not legacy.is_stock_item
		and contract.oa.normalized(legacy.stock_uom) in SERVICE_COUNT_UNITS
	):
		return {"service_group": legacy.item_group, "service_uom": legacy.stock_uom}
	return {}


def _draft_supplier(source, rule):
	service = _service()
	evidence = source.get("approval_supplier")
	if evidence:
		source.update(
			supplier=evidence.get("value"), supplier_status="unique" if evidence.get("value") else "missing"
		)
		for row in source.get("items") or []:
			row.pop("supplier", None)
	declared = {
		value.strip()
		for row in [source, *(source.get("items") or [])]
		if isinstance(value := row.get("supplier"), str) and value.strip()
	}
	settlement = rule.get("supplier") if rule else None
	resolved = {}
	for label in declared:
		candidate = service._role_candidate({"supplier": label}, "supplier", "Supplier")
		if candidate["status"] == "unreadable":
			frappe.throw(_("没有权限查看采购公司或供应商"), frappe.PermissionError)
		name = candidate["value"]
		if name in contract.PENDING_SUPPLIERS:
			name = None
		resolved[name or label.casefold()] = name
	if len(resolved) > 1 or (declared and source.get("supplier_status") == "ambiguous"):
		source["issues"] = [*(source.get("issues") or []), "采购明细供应商不一致，待核对"]
		return rule
	matched = next(iter(resolved.values()), None)
	known_settlement = settlement if settlement not in contract.PENDING_SUPPLIERS else None
	if (declared or source.get("supplier_status") == "ambiguous") and known_settlement and not matched:
		source["issues"] = [*(source.get("issues") or []), "原单供应商与已确认结算供应商待核对"]
		return rule
	supplier = matched or known_settlement or contract.DRAFT_SUPPLIER
	source.update(supplier=supplier, supplier_status="unique")
	for row in source.get("items") or []:
		if row.get("supplier"):
			row["supplier"] = supplier
	if settlement in contract.PENDING_SUPPLIERS:
		return {**rule, "supplier": supplier}
	return rule


def intake_supplier(source):
	"""Use a known, enabled vendor for an unapproved working draft too."""
	evidence = source.get("approval_supplier")
	if evidence:
		label = evidence.get("value") if evidence["status"] == "unique" else None
	else:
		label = source.get("supplier") if source.get("supplier_status") == "unique" else None
	if label:
		match = _service()._role_candidate({"supplier": label}, "supplier", "Supplier")
		if match["value"] and not frappe.db.get_value("Supplier", match["value"], "disabled"):
			return match["value"]
	return contract.DRAFT_SUPPLIER


def ensure_draft_supplier():
	"""Create the reserved draft-only supplier inside the purchase transaction."""
	name = contract.DRAFT_SUPPLIER
	existing = frappe.db.get_value(
		"Supplier",
		name,
		("supplier_name", "disabled", "is_internal_supplier", "on_hold", "hold_type"),
		as_dict=True,
	)
	if existing:
		if (
			existing.supplier_name != name
			or existing.disabled
			or existing.is_internal_supplier
			or not existing.on_hold
			or existing.hold_type != "Payments"
		):
			frappe.throw(_("占位供应商设置已变化，请核对后再建采购草稿"))
		return
	if frappe.db.exists("Supplier", {"supplier_name": name}):
		frappe.throw(_("已存在同名供应商，请核对采购草稿占位记录"))
	group = frappe.db.get_single_value("Buying Settings", "supplier_group") or "All Supplier Groups"
	frappe.get_doc(
		doctype="Supplier",
		supplier_name=name,
		supplier_group=group,
		supplier_type="Company",
		on_hold=1,
		hold_type="Payments",
	).insert(set_name=name)


def preview(source, evidence, *, doc=None, candidate=None, draft_defaults=False):
	"""Pure adaptation + permission-scoped native reads. No cache, receipt, or native validate writes."""
	from . import purchase_source_adaptation as adaptation

	service = _service()
	confirmed_rule = rule_for(source)
	rule = candidate_rule(source, candidate) if candidate is not None else confirmed_rule
	adapted_source = canonical_roles(source, suppliers=False) if draft_defaults else canonical_roles(source)
	confirmed = service._confirmed_company(doc) if doc else None
	if confirmed:
		if adapted_source.get("purchasing_company") and adapted_source["purchasing_company"] != confirmed:
			frappe.throw(_("已确认采购公司与原单采购公司冲突"))
		adapted_source["purchasing_company"] = confirmed
	parse_error = None
	try:
		processing_rows = processors(source)
	except ValueError as error:
		processing_rows, parse_error = [], str(error)
	buyer_basis = None
	policy = {}
	if not draft_defaults and source.get(contract.PURCHASING_SUBJECT_FIELD):
		company = purchasing_subject(source)
		adapted_source.update(
			purchasing_company=company, purchasing_company_status="unique" if company else "ambiguous"
		)
	if draft_defaults:
		rule, buyer_basis = _draft_buyer(adapted_source, rule, confirmed, doc)
		rule = _draft_supplier(adapted_source, rule)
		policy = {"draft_policy": True}
		if processing_rows:
			policy.update(_service_purchase_defaults())
	plan = adaptation.build_plan(adapted_source, rule, processors=processing_rows, **policy)
	if buyer_basis:
		plan["buyer_basis"] = buyer_basis
	if draft_defaults:
		plan["draft_defaults"] = True
	states, new_items = [], []
	problems = list(plan["blocking_reasons"])
	if parse_error:
		problems.append(parse_error)
	for doctype, name in (
		("Company", plan.get("company")),
		("Supplier", plan.get("supplier")),
		("Currency", plan.get("currency")),
		("Item Group", rule.get("item_group") if rule else None),
		("UOM", rule.get("purchase_uom") if rule else None),
	):
		if not name:
			continue
		if (
			draft_defaults
			and doctype == "Supplier"
			and name == contract.DRAFT_SUPPLIER
			and not frappe.db.exists(doctype, name)
		):
			states.append({"doctype": doctype, "name": name, "missing": True})
			continue
		try:
			native = service._native(doctype, name)
			states.append(
				{
					"doctype": doctype,
					"name": native.name,
					"modified": str(native.get("modified") or ""),
					"disabled": native.get("disabled"),
					"is_group": native.get("is_group"),
				}
			)
			if native.get("disabled") or (doctype == "Item Group" and native.get("is_group")):
				problems.append(
					"供应商已停用" if doctype == "Supplier" else f"{doctype} 状态不适用于自动采购"
				)
			if (
				doctype == "Supplier"
				and native.get("is_internal_supplier")
				and native.get("represents_company") == plan.get("company")
			):
				problems.append("采购公司不能作为自己的内部结算供应商")
		except frappe.PermissionError:
			raise
		except (frappe.ValidationError, frappe.DoesNotExistError) as error:
			problems.append(str(error))
	try:
		for spec in item_specs(plan):
			try:
				item = read_item(spec["item_code"])
				if item:
					validate_existing_item(spec, item)
					states.append(
						{
							"doctype": "Item",
							**{
								key: item.get(key)
								for key in (
									"name",
									"disabled",
									"is_purchase_item",
									"is_stock_item",
									"stock_uom",
									"custom_overseas_business_entity",
								)
							},
							"modified": str(item.get("modified") or ""),
							"uoms": [
								{
									"uom": row.get("uom"),
									"conversion_factor": str(row.get("conversion_factor")),
								}
								for row in item.get("uoms") or []
							],
						}
					)
				else:
					check_item_creation(spec)
					new_items.append(spec)
					states.append({"doctype": "Item", "name": spec["item_code"], "missing": True})
			except (
				ValueError,
				frappe.ValidationError,
				frappe.PermissionError,
				frappe.DoesNotExistError,
			) as error:
				problems.append(str(error))
	except ValueError as error:
		problems.append(str(error))
	plan["blocking_reasons"] = list(dict.fromkeys(problems))
	plan["new_items"], plan["rule"] = new_items, rule
	plan["preview_fingerprint"] = digest(
		{
			"source": source.get("version"),
			"evidence": evidence.get("version"),
			"plan": plan,
			"masters": states,
			"confirmed_rule": confirmed_rule,
		}
	)
	return plan


def confirm_rule(source, evidence, values, expected_fingerprint, *, doc=None):
	from .purchase_repost_boundary import acquire

	candidate = candidate_rule(source, values)
	with acquire(("dlp-source-rule:" + candidate["scope_key"][:40],)):
		plan = preview(source, evidence, doc=doc, candidate=values)
		if not expected_fingerprint or plan["preview_fingerprint"] != expected_fingerprint:
			frappe.throw(_("原单、映射或物料状态已变化，请重新预览"))
		if plan["blocking_reasons"]:
			frappe.throw("；".join(plan["blocking_reasons"]))
		key = candidate["scope_key"]
		rule = (
			frappe.get_doc(DOCTYPE, key, for_update=True)
			if frappe.db.exists(DOCTYPE, key)
			else frappe.new_doc(DOCTYPE)
		)
		rule.update(candidate)
		rule.rule_version = digest(candidate)
		rule.confirmed_by, rule.confirmed_on = frappe.session.user, frappe.utils.now_datetime()
		with managed_rule_write():
			rule.save(ignore_permissions=True)
		return {
			"name": rule.name,
			"rule_version": rule.rule_version,
			"scope": {field: candidate[field] for field in SCOPE_FIELDS},
		}
