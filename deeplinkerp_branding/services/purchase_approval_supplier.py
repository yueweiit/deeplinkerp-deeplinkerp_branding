"""Identify the named vendor without treating a payee or approver as the supplier."""
from __future__ import annotations

import re
import unicodedata

_LABEL = re.compile(r"(?:(?:供应商(?:名称|名字)?|供货商(?:名称)?)(?:(?:nombredel)?proveedora?|supplier(?:name)?)?|supplier(?:name)?|(?:nombredel)?proveedora?)", re.I)
_ASSIGNMENT = re.compile(
    r"(?:^|[\n。；;，,]|\b(?:el|nuestro)\s+)(?:(?:实际|本次|最终|本次选定的)?(?:供应商|供货商)(?:名称)?\s*(?:[:：=]|是|为)"
    r"|(?:nombre del proveedor|proveedor(?:a)?|supplier(?: name)?)\s*(?:[:：=]|\bes\s+|\bis\s+))"
    r"\s*([^\n。；;，,\[【!?？]+)", re.I)
_SELECTED = re.compile(r"(?:供应商|供货商)[^\n。；;]{0,16}?(?:本次选择了|最终选定了)\s*([^\n。；;，,\[【!?？]+)")
_NARRATIVE = re.compile(r"(?:账户|账号|银行|收款|待确认|未确定|已沟通|发票|报价|需要|更换|不是|不再|尚未|没有|\b(?:pendiente|por confirmar|banco|cuenta|clabe|rfc|cotizaci[oó]n|anterior|propuesto|posible|no|el que|de \d+|se requiere|pago)\b)", re.I)
_UNNAMED = {"无", "无名", "暂无", "不详", "供应商", "加工商", "供应商待确认", "墨西哥加工费待核对", "n/a", "na", "no aplica", "s/n", "por definir", "tbd", "unknown", "sin nombre"}


def payee_organization(value):
    """Only return a legal name, never bank details. It is a clue, not a supplier assignment."""
    if not isinstance(value, str):
        return None
    holder = re.search(r"(?:账[户号]名称|账户名|户名|beneficiario|titular)\s*[:：]\s*([^\n\r;；]+)", value, re.I)
    field = (holder[1] if holder else value).strip()
    name = re.match(r"^([\u3400-\u9fff（）()·A-Za-z0-9]{3,60}?(?:有限公司|有限责任公司|股份公司))(?=\s|[，,;；。]|账号|账户|银行|开户|$)", field)
    if not name:
        name = re.match(r"^([A-Za-zÁÉÍÓÚÜÑáéíóúüñ&.,\s-]{2,75}?\bS\.?\s*(?:A\.?|de\s+R\.?\s*L\.?)\s+de\s+C\.?\s*V\.?)(?=\s|[;,]|$)", field, re.I)
    return _name(name[1].strip()) if name else None


def _name(value):
    if not isinstance(value, str):
        return None
    value = value.strip().strip('“”"').strip()
    if (not 2 <= len(value) <= 140 or not any(c.isalpha() for c in value)
            or value.casefold() in _UNNAMED or _NARRATIVE.search(value)
            or re.search(r"[\n\r<>@|/；;:=：？?]|\d[\s-]*(?:\d[\s-]*){6}|\s(?:o|or)\s|或者|还是|、", value, re.I)):
        return None
    return " ".join(value.split())


def _one(values, basis):
    names = {}
    for raw in values:
        if not raw or isinstance(raw, str) and not raw.strip():
            continue
        name = _name(raw)
        if not name:
            return {"basis": basis, "status": "ambiguous"}
        names[unicodedata.normalize("NFKC", name).casefold()] = name
    if len(names) == 1:
        return {"basis": basis, "status": "unique", "value": next(iter(names.values()))}
    if names:
        return {"basis": basis, "status": "ambiguous"}
    return None


def _comment_names(remarks):
    for raw in remarks:
        if not isinstance(raw, str):
            continue
        if re.search(r"[?？¿]|是否|是不是|如果|假如|\b(?:si|acaso|posiblemente|quiz[aá]s|maybe|if)\b", raw, re.I):
            continue
        for pattern in (_ASSIGNMENT, _SELECTED):
            for match in pattern.finditer(raw):
                # The archive appends mentions and sometimes a second sentence without punctuation.
                value = re.split(r"\s+(?:ya\s+se|para\s+esta|que\s+nos)\b", match[1], maxsplit=1, flags=re.I)[0].strip().rstrip(".")
                name = _name(value)
                if name and not re.search(r"\b(?:es|son|ser[aá]|est[aá]|entrega|d[ií]as)\b", name, re.I):
                    yield name
                else:
                    # Do not silently drop a conflicting or indecipherable declaration.
                    yield {"ambiguous": True}


def evidence(components, items, remarks, *, original_lines=None):
    declared = [c.get("value") for c in components if isinstance(c, dict)
                and _LABEL.fullmatch("".join(str(c.get("name") or c.get("label") or "").split()))]
    declared.extend(value for row in original_lines or () for key, value in row.items()
                    if _LABEL.fullmatch("".join(str(key).split())))
    if original_lines is None:
        declared.extend(row.get("supplier") for row in items)
    for field in components:
        if isinstance(field, dict) and re.search(r"说明|备注|descripci[oó]n|observaciones|remarks", str(field.get("name") or field.get("label") or ""), re.I):
            declared.extend(_comment_names([field.get("value")]))
    form, comment = _one(declared, "form"), _one(_comment_names(remarks), "comment")
    if form and comment:
        if (form.get("status") != "unique" or comment.get("status") != "unique"
                or form["value"].casefold() != comment["value"].casefold()):
            return {"basis": "form_and_comment", "status": "ambiguous"}
    return form or comment
