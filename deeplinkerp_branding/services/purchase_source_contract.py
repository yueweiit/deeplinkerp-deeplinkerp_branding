"""Purchase applications are source evidence, never orders or actual payments."""
from __future__ import annotations

try:
    from frappe import _
except ImportError:
    def _(message):
        return message


import copy
import json
import re
from decimal import Decimal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from . import operating_oa_source as oa
from .operating_expense_contract import digest

TEMP_SETTLEMENT_SUPPLIER = "墨西哥加工费待核对"
DRAFT_SUPPLIER = "供应商待确认"
PENDING_SUPPLIERS = frozenset({TEMP_SETTLEMENT_SUPPLIER, DRAFT_SUPPLIER})
HISTORICAL_DRAFT_START = "2026-07-01"
SOURCE_OUT_OF_SCOPE = "关联钉钉采购原单不存在或已移出中国/墨西哥2026范围，请先核对"
REMOVED_FROM_REGION = "钉钉采购原单已移出中国/墨西哥2026范围，请先核对"
PURCHASING_SUBJECT_FIELD = "approval_purchasing_subject"
SERVICE_SUBJECT_FIELD = "service_subject"
_BUSINESS_SUBJECT_FIELD = "business_subject"
_SUBSIDIARY_ALIASES = {
    "yw moldes mx": "YW MOLDES",
    "yw moldes mx模具": "YW MOLDES",
    "uv impresion mx": "UV IMPRESION",
    "uv impresion mx彩印": "UV IMPRESION",
    "yuewei mx核心制造": "YUEWEI MX",
    "yw fabricación mx 核心制造": "YUEWEI MX",
    "lemos mx供应链开发及管理": "LEMOS MX",
    "yw centro mx 共享中心 yuewei grupo": "LATINGO MX",
    "yuewei grupo": "LATINGO MX",
    "拉丁购": oa.COMPANY_BRIDGES["拉丁购"],
    "latíngo拉丁购": oa.COMPANY_BRIDGES["拉丁购"],
    "广州凌翔": "广州凌翔电子产品有限公司",
    "guangzhou lingxiang广州凌翔": "广州凌翔电子产品有限公司",
    "凌翔": "广州凌翔电子产品有限公司",
    "星铭": "东莞市星铭贸易有限公司",
    "dongguan xingming东莞星铭": "东莞市星铭贸易有限公司",
    "yuewei intelligent yw tech_ai悦为智能 yw tech_ai": oa.COMPANY_BRIDGES["悦为智能 YW Tech_Ai"],
    "柠檬树": "深圳柠檬树电子有限公司",
}
PROCESS_CODES = ("PROC-BFDF6F09-4551-43B3-8C55-537AA74A241B", "PROC-6E11B527-2F82-439C-817D-C868DE086C97",
                 "PROC-E69FCD3E-E374-4C54-9D8F-6E1F55AD741F", "PROC-525D584D-ED10-4B8B-9C7A-9D67257BF6EE",
                 "PROC-98934E07-96ED-491C-8650-DFE8C3B707BF", "PROC-CA023EF7-CE63-4A0B-B4BB-66482C0E9972")
EXECUTION_REGIONS = frozenset({"中国", "中国china", "中国 china", "china", "墨西哥", "墨西哥mexico",
                              "墨西哥méxico", "墨西哥 mexico", "墨西哥 méxico", "mexico", "méxico"})
ALIASES = {
    "region": ("执行地区",), "currency": ("币种",), "payee": ("收款人",),
    "requested_amount": ("金额importe", "金额"), "items": ("需求明细",),
    "processors": ("加工商明细",), "detail_total": ("明细汇总金额",),
    "description": ("规格明细需求说明", "其他采购说明"),
    "schedule_date": ("交付日期",), "department": ("申请部门/组织", "申请部门", "所属BU"),
    "purchasing_company": ("采购公司", "采购主体", "付款公司", "Purchasing company"),
    "supplier": ("供应商", "Supplier"),
    "beneficiary_company": ("归属子公司", "所属子公司", "子公司", "受益公司", "最终用户公司", "业务主体",
                            "Empresa beneficiaria", "Empresa filial", "Subsidiaria", "Entidad comercial"),
    SERVICE_SUBJECT_FIELD: ("服务主体", "服务主体Cliente"),
    "project": ("项目归属", "归属项目", "项目Proyecto", "项目", "Proyecto", "Project"), "order_no": ("订单Pedido",),
    "payments": ("付款信息",), "payment_date": ("付款日期",),
    "payment_terms": ("付款条件",), "attachments": ("关键凭证",),
}
_FIELD_ALIASES = tuple((key, tuple(re.sub(r"\s+", "", alias).casefold() for alias in aliases))
                       for key, aliases in ALIASES.items())
ITEM_ALIASES = {
    "item_code": ("item_code", "material_code", "物品编码", "物料编码", "编码"),
    "item_name": ("item_name", "product_name", "物品名称", "物料名称", "名称"),
    "qty": ("qty", "quantity", "数量", "cantidad"), "uom": ("uom", "unit", "单位", "unidad"),
    "amount": ("amount", "goods_value", "金额", "总金额", "importe", "monto"),
    "rate": ("rate", "unit_price", "单价", "采购单价"),
    "currency": ("currency", "purchase_currency", "采购币种", "币种"),
    "supplier": ("supplier", "供应商"),
    "specification": ("specification", "spec_model", "规格", "description", "说明"),
}


def dingtalk_approval_url(instance_id: str | None, *, identity: dict | None) -> str | None:
    """Open the archived OA instance in DingTalk's desktop approval viewer."""
    if not isinstance(identity, dict) or identity.get("process_instance_id") != instance_id:
        return None
    corp_id = identity.get("corp_id")
    if not isinstance(instance_id, str) or not re.fullmatch(r"[A-Za-z0-9_+/=-]{1,180}", instance_id):
        return None
    if not isinstance(corp_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", corp_id):
        return None
    context = urlencode({"from": "oflow", "op": "true", "corpid": corp_id})
    detail = urlencode({"procInstId": instance_id})
    return f"https://aflow.dingtalk.com/dingtalk/web/query/pchomepage.htm?{context}#/plainapproval?{detail}"


def attachment_path(value):
    if not isinstance(value,str) or not re.fullmatch(r"/api/integrations/erp/purchase-expenses/(attachments|payment-vouchers)/[1-9][0-9]{0,18}",value):
        raise ValueError(_("采购附件路径无效"))
    return value


def _field_occurrences(row):
    components = row.get("form_component_values") or []
    if isinstance(components, str):
        components = json.loads(components, parse_float=Decimal)
    result = {}
    for component in components if isinstance(components, list) else []:
        if not isinstance(component, dict):
            continue
        name = re.sub(r"\s+", "", str(component.get("name") or component.get("label") or "")).casefold()
        for key, aliases in _FIELD_ALIASES:
            match = name in aliases if key == SERVICE_SUBJECT_FIELD else any(name.startswith(alias) for alias in aliases)
            if match:
                value = component.get("value")
                if key in ("purchasing_company", "supplier", SERVICE_SUBJECT_FIELD) and not _populated([value]):
                    break  # newly recognized blank controls are not new source facts
                result.setdefault(key, []).append(value)
                if key == "beneficiary_company" and name.startswith("业务主体") and _populated([value]):
                    result.setdefault(_BUSINESS_SUBJECT_FIELD, []).append(value)
                break
    return result


def _populated(values):
    # Conditional form branches can repeat a label with an inactive null control.
    # Zero, false and malformed structures are not blank evidence.
    return [value for value in values if value is not None and not (isinstance(value, str) and not value.strip())]


def fields(row, *, occurrences=None):
    result = {}
    for key, values in (_field_occurrences(row) if occurrences is None else occurrences).items():
        if key == _BUSINESS_SUBJECT_FIELD:
            continue
        if len(values) == 1:
            result[key] = values[0]
        elif key == "region":
            # Do not relax the execution-region scope, even for equal values.
            result[key] = None
        elif key == "currency":
            result[key] = values
        else:
            populated = _populated(values)
            # Multiple populated amounts may be installments; never sum or pick.
            result[key] = populated[0] if len(populated) == 1 else None
    return result


def _currency(row, *, occurrences=None):
    values = _populated((_field_occurrences(row) if occurrences is None else occurrences).get("currency", []))
    currencies = [oa.CURRENCIES.get(oa.normalized(item)) for item in values]
    return currencies[0] if currencies and all(item and item == currencies[0] for item in currencies) else None


def in_scope(row, *, occurrences=None, ongoing=False):
    try:
        created = oa.timestamp(row.get("create_time"))
        return (row.get("process_code") in PROCESS_CODES and oa.START <= created and (ongoing or created < oa.END)
                and oa.normalized(fields(row, occurrences=occurrences).get("region")) in EXECUTION_REGIONS)
    except (ValueError, TypeError):
        return False


def _value(row, aliases):
    matches = [v for k, v in row.items() if any(
        str(k).casefold()==a.casefold() if a.isascii() else str(k).casefold().startswith(a.casefold())
        for a in aliases)]
    return matches[0] if len(matches) == 1 else None


def item_rows(value, parser=None):
    # Runtime supplies the existing OA table parser; pure normalized fixtures need no Frappe.
    if parser:
        values = parser(value)
    else:
        values = json.loads(value, parse_float=Decimal) if isinstance(value, str) and value else value
    rows = []
    for raw in values if isinstance(values, list) else []:
        if not isinstance(raw, dict):
            continue
        item = {k: _value(raw, aliases) for k, aliases in ITEM_ALIASES.items()}
        raw_rate = item.get("rate")
        for key in ("qty", "amount", "rate"):
            item[key] = oa.exact_amount(item[key])
        if raw_rate is not None and str(raw_rate).strip() and item["rate"] is None:
            item["rate_invalid"] = True
        # Do not change old bound fingerprints merely by introducing empty facts.
        for key in ("rate", "currency", "supplier"):
            if not _populated([item[key]]):
                item.pop(key)
        rows.append(item)
    return rows


def _role_value(occurrences, key):
    values = _populated(occurrences.get(key, []))
    if not values:
        return None, "missing"
    if len(values) != 1 or not isinstance(values[0], str):
        return None, "ambiguous"
    return values[0].strip(), "unique"


def normalize(row, parser=None, *, detail_rows=None, occurrences=None, ongoing=False):
    occurrences = _field_occurrences(row) if occurrences is None else occurrences
    form = fields(row, occurrences=occurrences)
    beneficiary, beneficiary_status = _role_value(occurrences, "beneficiary_company")
    project, project_status = _role_value(occurrences, "project")
    buyer, buyer_status = _role_value(occurrences, "purchasing_company")
    supplier, supplier_status = _role_value(occurrences, "supplier")
    items = item_rows(form.get("items") if detail_rows is None else detail_rows, parser)
    total = (str(sum((Decimal(item["amount"]) for item in items), Decimal(0)))
             if items and all(item["amount"] is not None for item in items) else oa.exact_amount(form.get("detail_total")))
    requested = oa.exact_amount(form.get("requested_amount"))
    issues = []
    if total is not None and requested is not None and Decimal(total) != Decimal(requested):
        issues.append("采购明细与申请金额不一致，请核对原单")
    if not items:
        issues.append("采购明细待完善")
    identity = {k: row.get(k) for k in ("corp_id", "process_instance_id")}
    if not all(identity.values()):
        raise ValueError(_("采购来源身份缺失"))
    result = {"source_id": oa.application_id(row), "oa_identity": identity,
        "process_code": row.get("process_code"), "business_id": row.get("business_id"),
        "business_count": row.get("business_count", 1), "corp_id": row.get("corp_id"),
        "instance_count": row.get("instance_count", 1),
        "process_instance_id": row.get("process_instance_id"),
        "apply_date": oa.timestamp(row["create_time"]).astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat(),
        "originator_user_id": row.get("originator_user_id"), "originator_user_name": row.get("originator_user_name"),
        "eligible": bool(in_scope(row, occurrences=occurrences, ongoing=ongoing) and row.get("status") == "COMPLETED" and row.get("result") == "agree" and not row.get("deleted_at")),
        "status": row.get("status"), "result": row.get("result"), "deleted_at": str(row.get("deleted_at") or ""),
        "currency": _currency(row, occurrences=occurrences), "region": form.get("region"),
        "payee": form.get("payee"), "requested_amount": requested, "detail_total_amount": total,
        "items": items, "processors": form.get("processors"), "description": form.get("description"),
        "schedule_date": form.get("schedule_date"), "department": form.get("department"),
        "beneficiary_company": beneficiary, "beneficiary_company_status": beneficiary_status,
        "project": project, "project_status": project_status, "order_no": form.get("order_no"),
        "attachments": form.get("attachments"), "issues": issues,
        "updated_at": str(row.get("updated_at") or row["create_time"]),
        "original_fields": copy.deepcopy({key: values[0] if len(values) == 1 else values
                                          for key, values in occurrences.items()
                                          if key not in (SERVICE_SUBJECT_FIELD, _BUSINESS_SUBJECT_FIELD)})}
    for key, value, status in (("purchasing_company", buyer, buyer_status), ("supplier", supplier, supplier_status)):
        if key in occurrences:
            result.update({key: value, key + "_status": status})
    # Approval evidence can change independently of product facts.
    result["version"] = digest(result)
    service_subject = occurrences.get(SERVICE_SUBJECT_FIELD, [])
    business_subject = occurrences.get(_BUSINESS_SUBJECT_FIELD, [])
    if service_subject or business_subject:
        subject, status = _subject_subsidiary([*service_subject, *business_subject], None, "missing")
        result[PURCHASING_SUBJECT_FIELD] = {"value": subject, "status": status}
    if service_subject:
        result["original_fields"][SERVICE_SUBJECT_FIELD] = copy.deepcopy(
            service_subject[0] if len(service_subject) == 1 else service_subject
        )
    if service_subject or business_subject:
        company, status = _subject_subsidiary(service_subject, beneficiary, beneficiary_status)
        result.update(beneficiary_company=company, beneficiary_company_status=status)
        # Keep existing order binding checks stable. Review tokens include this evidence separately.
        if service_subject or (company, status) != (beneficiary, beneficiary_status):
            result["subsidiary_subject_version"] = digest([service_subject, company, status])
    return result


def _subject_subsidiary(values, beneficiary, status):
    if status == "ambiguous" or any(not isinstance(value, str) for value in values):
        return None, "ambiguous"
    subjects = [*values, beneficiary] if beneficiary else values
    companies = []
    for subject in subjects:
        # DingTalk stores Company/Department; only the first segment identifies the subsidiary.
        prefix = " ".join(re.split(r"[/／]", subject, maxsplit=1)[0].split())
        companies.append(_SUBSIDIARY_ALIASES.get(oa.normalized(prefix), prefix))
    company = companies[0]
    if not company or any(oa.normalized(other) != oa.normalized(company) for other in companies[1:]):
        return None, "ambiguous"
    return company, "unique"


def payment_evidence(item, cashier):
    candidates = [p for p in cashier if p.get("source_type") == "purchase" and oa.matches(item, p)
                  and (p.get("corp_id") or not p.get("process_instance_id") or item.get("instance_count",1)==1)]
    proof = candidates[0] if len(candidates) == 1 else None
    verified = bool(proof and proof.get("payment_evidence_status") == "recorded" and
                    not proof.get("source_conflict") and not proof.get("currency_conflict") and
                    item.get("currency") and proof.get("currency") == item["currency"])
    paid = oa.exact_amount(proof.get("paid_amount")) if verified else None
    issues = []
    if len(candidates) > 1:
        issues.append("出纳来源身份重复，付款待核对")
    if proof and not verified:
        issues.append("出纳付款证据或币种待核对")
    if paid is not None and Decimal(paid) < 0:
        paid = None; issues.append("出纳付款金额无效")
    result = {"source_type": "purchase", "oa_identity": item["oa_identity"],
        "cashier_source_id": proof.get("source_id") if proof else None, "currency": item.get("currency"),
        "paid_amount": paid, "payment_evidence_status": "recorded" if paid is not None else "unknown",
        "payments": copy.deepcopy(proof.get("payments") or []) if verified else [],
        "attachments": copy.deepcopy(proof.get("attachments") or []) if verified else [], "issues": issues}
    result["version"] = digest(result)
    return result


def intake_stage(source):
    if str(source.get("apply_date") or "") < HISTORICAL_DRAFT_START:
        return None
    return approval_stage(source)


def approval_stage(source):
    if source.get("deleted_at"):
        return None
    if source.get("out_of_scope") or {SOURCE_OUT_OF_SCOPE, REMOVED_FROM_REGION}.intersection(source.get("issues") or ()):
        return None
    if source.get("eligible") is True and source.get("status") == "COMPLETED" and source.get("result") == "agree":
        return "pending"
    if source.get("status") == "RUNNING" and source.get("result") in (None, "", "agree"):
        return "running"
    return None


def working_order_fields(payload):
    """Keep blanks and exact input. Native links and amounts are checked when a PO is created."""
    if not isinstance(payload, dict) or "header" not in payload or set(payload) - {"header", "items", "item_edits"}:
        raise ValueError(_("采购草稿格式无效"))
    def fields(row, allowed):
        if not isinstance(row, dict) or row.keys() - allowed:
            raise ValueError(_("采购草稿格式无效"))
        for key, value in row.items():
            if not isinstance(value, str) or len(value) > (2000 if key in ("correction_reason", "description") else 140):
                raise ValueError(_("采购草稿格式无效"))
        return {key: value.strip() for key, value in row.items()}

    header = fields(payload["header"], {"company", "supplier", "currency", "schedule_date", "correction_reason"})
    result = {"header": header}
    row_fields = {"item_code", "qty", "uom", "rate", "description"}
    if "items" in payload:
        rows = payload["items"]
        if not isinstance(rows, list) or len(rows) > 500 or "item_edits" in payload:
            raise ValueError(_("采购草稿最多可保存 500 行"))
        result["items"] = [fields(row, row_fields) for row in rows]
    if "item_edits" in payload:
        edits = payload["item_edits"]
        if not isinstance(edits, dict) or len(edits) > 500 or any(not isinstance(k, str) or not k or len(k) > 320 for k in edits):
            raise ValueError(_("采购草稿格式无效"))
        result["item_edits"] = {k: fields(v, row_fields) for k, v in edits.items() if v}
    return result


def purchase_rate(value, *, invalid=False):
    """A missing quote defaults to zero. A malformed quote never does."""
    if invalid:
        return None
    if value is None or (isinstance(value, str) and not value.strip()):
        return "0"
    return oa.exact_amount(value)


def validate_selection(source, currency, items, correction_reason=""):
    """Validate human choices and keep the original approval amounts separate."""
    if not isinstance(items, list) or not 1 <= len(items) <= 500:
        raise ValueError(_("请明确填写采购物料明细"))
    if not currency or (source.get("currency") != currency and not str(correction_reason or "").strip()):
        raise ValueError(_("币种与来源不符，请填写核对说明"))
    result = []
    original = source.get("items") or []
    for index, raw in enumerate(items):
        if not isinstance(raw, dict) or not all(str(raw.get(k) or "").strip() for k in ("item_code", "uom")):
            raise ValueError(_("请填写物料编码和单位"))
        before = original[index] if index < len(original) else {}
        quote = raw.get("rate")
        if quote is None or isinstance(quote, str) and not quote.strip():
            if before.get("item_code") != raw["item_code"] and original:
                raise ValueError(_("请明确填写更换物料后的单价"))
            if before.get("rate_invalid"):
                raise ValueError(_("数量必须大于零，单价必须明确且不小于零"))
            quote = before.get("rate")
        qty, rate = oa.exact_amount(raw.get("qty")), purchase_rate(quote)
        if qty is None or Decimal(qty) <= 0 or rate is None or Decimal(rate) < 0:
            raise ValueError(_("数量必须大于零，单价必须明确且不小于零"))
        result.append({"item_code":str(raw["item_code"]).strip(), "uom":str(raw["uom"]).strip(), "qty":qty, "rate":rate})
    unchanged = len(original) == len(result) and all(
        old.get("item_code") == new["item_code"] and old.get("uom") == new["uom"] and old.get("qty") is not None
        and Decimal(old["qty"]) == Decimal(new["qty"]) and (
            (old.get("amount") is not None and Decimal(old["amount"]) == Decimal(new["qty"]) * Decimal(new["rate"]))
            or (old.get("amount") is None and old.get("rate") is None and not old.get("rate_invalid")
                and not old.get("amount_invalid") and Decimal(new["rate"]) == 0))
        for old, new in zip(original, result))
    if (not unchanged or source.get("issues")) and not str(correction_reason or "").strip():
        raise ValueError(_("采购明细待完善或与来源不符，请填写核对说明"))
    return result
