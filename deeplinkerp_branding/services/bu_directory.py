"""Directory codes are for display. Native Company names and accounting abbreviations never change."""

import re

import frappe

from .operations import (
	COMPANIES,
	FINANCE,
	SOURCE,
	UNITS,
	_allow,
	_check,
	_open,
	_persist,
	_scope,
	_string,
	_text,
)

EXTRA = {
	"MX008": "ZHENGHONG MX",
	"CN007": "佛山凌锐模具有限公司",
	"CN008": "广州凌翔电子产品有限公司西安分公司",
	"CN009": "汉美源科技（佛山）有限公司",
}
ENTITIES = {**COMPANIES, **EXTRA}
# The reporting directory isn't a grant to submit expenses or transfer inventory.
FINANCE_UNITS = {**UNITS, "BUCN013": ("CN001", "电商4组", "E-commerce 4")}


# The directory uses the same short name in both columns for these three units.
_CHOICE_NAMES = {
	"BUMX008": ("墨西哥 POD", "POD MX (México)"),
	"BUMX009": ("墨西哥人力资源", "Recursos Humanos (HR MX)"),
	"BUCN003": ("悦为智能YWZN", "Tecnología inteligente de Yuewei"),
}


def unit_name(code):
	return " / ".join(_CHOICE_NAMES.get(code, FINANCE_UNITS[code][1:]))


def finance_units(reg):
	owners = reg.get("group_finance", {}).get("owners", {})
	return {
		code: dict(
			co=primary,
			label=unit_name(code),
			owner=reg["owners"].get(code) or owners.get(code, ""),
			companies=["CN006", primary] if code == "BUMX008" else [primary],
		)
		for code, (primary, *_) in FINANCE_UNITS.items()
	}


LABEL_LIMIT = 80
# Use the directory's 公司名称 column verbatim; unlisted entries already match their ERP names.
DEFAULTS = {
	"CN001": "柠檬树NMS",
	"CN002": "拉丁购LDG",
	"CN003": "广州凌翔GZLX",
	"CN004": "东莞星铭XM",
	"CN005": "悦为智能YWZN",
	"CN006": "意印派科技",
	"MX001": "YUEWEI S.A. DE C.V.",
	"MX002": "YW MOLDES S.A. DE C.V.",
	"MX003": "LEMOS ELECTRONICS TRADING S.A DE C.V.",
	"MX004": "UV IMPRESIÓN Y DISEÑO S.A. DE C.V",
	"MX005": "LATINGO S.A. DE C.V.",
	"MX006": "AMIGOMART S.A. DE C.V.",
	"MX007": "IMPRISHOW TECNOLOGY S.A. DE C.V.",
	"HK001": "LING XIANG HONGKONG LIMITED香港凌翔",
}
REGISTRY = "BU-00000000000000000000"
FIELDS = ["name", "source_system", "source_version", "source_json"]


def _registry(lock=False):
	row = frappe.db.get_value(SOURCE, REGISTRY, FIELDS, as_dict=True, for_update=lock)
	if row:
		return _open(row)
	return dict(
		id=REGISTRY,
		version=0,
		type="directory",
		aliases={},
		owners={},
		applicant=frappe.session.user,
		payer="MX001",
		parts=[],
	)


def _labels(reg, names):
	labels = {name: reg["aliases"].get(code, DEFAULTS.get(code, name)) for code, name in ENTITIES.items()}
	return {name: labels.get(name, abbr or name) for name, abbr in names.items()}


def _companies():
	return {c.name: c.abbr for c in frappe.get_list("Company", fields=["name", "abbr"], limit_page_length=0)}


def company_labels():
	return _labels(_registry(), _companies())


def unit_caption(code, reg):
	"""Display only: a directory name is not a user assignment."""
	owners = reg["owners"] if code in UNITS else reg.get("group_finance", {}).get("owners", {})
	owner = owners.get(code, "")
	owner = re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z])", " ", owner.strip())
	return " · ".join(value for value in (unit_name(code), owner) if value)


def unit_labels(reg, units=UNITS):
	return {code: f"{code} · {unit_caption(code, reg)}" for code in units}


def import_owners(owners, *, version=None, shipping=None):
	# Administrative directory import only. Do not infer user grants or stock warehouses.
	_allow(frappe.session.user == "Administrator")
	_check(set(owners) == set(UNITS))
	reg = _registry(True)
	clean = {k: _string(v) for k, v in owners.items()}
	refs = dict(reg.get("shipping", {}))
	for company, row in (shipping or {}).items():
		_check(company in ENTITIES and len(row) == 4)
		code, name, zh, es = row
		code = _string(code, optional=True)
		name = _string(name, optional=True)
		_check(bool(code) == bool(name))
		refs[company] = dict(code=code, name=name, zh=_string(zh), es=_string(es))
	codes = [r["code"].casefold() for r in refs.values() if r["code"]]
	_check(len(codes) == len(set(codes)))
	if clean == reg["owners"] and refs == reg.get("shipping", {}):
		return reg["version"]
	_check(version == reg["version"] or (version is None and not reg["owners"]))
	changed = [k for k, v in clean.items() if reg["owners"].get(k) != v]
	reg.update(owners=clean, shipping=refs)
	return _persist(
		reg, "owners", "bu:directory", "directory", "", units=changed, shipping=list(shipping or {})
	)


def access():
	s = _scope()
	s.finance = s.admin or bool(set(frappe.get_roles()) & FINANCE)
	return s


@frappe.whitelist(methods=["POST"])
def set_agency(unit: str, rate: str, signer: str, starts: str, enabled: int, version: int):
	from .operations import _date
	from .procurement_agency import CENTER, destination, percent, valid_signer

	s = access()
	from .bu_procurement import active

	_allow(s.admin and unit in UNITS and unit.startswith("BUMX") and CENTER in UNITS)
	reg = _registry(True)
	_check(reg["version"] == version, "配置已更新，请刷新", "Actualiza la configuración")
	rules = reg.setdefault("agency", {})
	if enabled:
		_check(active(signer), "请选择有效的独立确认账号", "Selecciona un revisor independiente activo")
		rules[unit] = dict(rate=percent(rate), signer=signer, starts=_date(starts).isoformat(), enabled=True)
	else:
		_check(unit in rules)
		rules[unit]["enabled"] = False
	_persist(reg, "agency", "bu:directory", "directory", "", unit=unit, rule=rules[unit])
	return directory("units")


def _warehouse_choices(companies):
	from .inventory_page_defaults import warehouse_options

	return warehouse_options(companies) if frappe.has_permission("Warehouse", "read") else {}


@frappe.whitelist(methods=["POST"])
def set_stock_warehouses(unit: str, warehouses: dict | str, version: int):
	"""Narrow inventory filters only. Do not change Company, Warehouse or stock_users."""
	from .inventory_detail_service import CATEGORY_DEFINITIONS

	_allow(access().admin and unit in UNITS)
	choices = _warehouse_choices(_companies())
	selection = frappe.parse_json(warehouses)
	_check(isinstance(selection, dict))
	for name, category in selection.items():
		_allow(name in choices)
		_check(
			category == ""
			or (
				isinstance(category, str)
				and category in CATEGORY_DEFINITIONS
				and choices[name]["category"] in ("", category)
			)
		)
	reg = _registry(True)
	_check(reg["version"] == version, "配置已更新，请刷新", "Actualiza la configuración")
	links = reg.setdefault("stock_warehouses", {})
	old = links.get(unit, {})
	# Only explicit unchecks remove links. The visible choices may change while editing.
	new = dict(old)
	for name, category in selection.items():
		if category:
			new[name] = category
		else:
			_check(name in old)
			del new[name]
	if new != old:
		if new:
			links[unit] = new
		else:
			links.pop(unit)
		_persist(reg, "stock_warehouses", "bu:directory", "directory", "", unit=unit, warehouses=new)
	return directory("units")


@frappe.whitelist(methods=["POST"])
def directory(section: str = ""):
	from .agency_fulfilment import suppliers_for_center

	s = access()
	reg = _registry()
	labels = _labels(reg, _companies())
	companies = {c: n for c, n in ENTITIES.items() if n in labels}
	reporting = section in ("books", "settle")
	if reporting:
		_allow(s.finance and s.companies)
		units = finance_units(reg)
		for unit in units.values():
			unit["companies"] = [c for c in unit["companies"] if c in companies]
	else:
		units = {
			k: dict(co=co, label=unit_name(k), owner=reg["owners"].get(k, ""))
			for k, (co, *_) in UNITS.items()
		}
	stock = {}
	if section == "units" and s.admin:
		options = _warehouse_choices(labels)
		stock["warehouse_options"] = options
		for code, row in units.items():
			row["warehouses"] = {
				name: kind
				for name, kind in reg.get("stock_warehouses", {}).get(code, {}).items()
				if name in options
			}
	shipping = {
		k: dict(code=r["code"], name=r["name"], use=_text(r["zh"], r["es"]))
		for k, r in reg.get("shipping", {}).items()
		if k in companies
	}
	return dict(
		labels=labels,
		authorized=list(companies if reporting else s.companies),
		label_limit=LABEL_LIMIT,
		companies=companies,
		shipping=shipping,
		center_ready=(
			len(suppliers_for_center()) == 1
			if s.admin and "BUCN007" in units and frappe.has_permission("Supplier", "read")
			else None
		),
		units=units,
		unit_labels=unit_labels(reg, units),
		version=reg["version"],
		edit=s.admin,
		finance=s.finance,
		**stock,
		agency={
			k: v for k, v in reg.get("agency", {}).items() if k in units and s.admin and "BUCN007" in units
		},
	)


@frappe.whitelist(methods=["POST"])
def rename_label(code: str, label: str, version: int):
	_allow(access().admin and ENTITIES.get(code) in _companies())
	reg = _registry(True)
	_check(reg["version"] == version, "简称有变动，请刷新", "Actualiza los nombres cortos")
	label = _string(label, LABEL_LIMIT)
	_check(bool(re.fullmatch(r"[\w\u4e00-\u9fff][\w\u4e00-\u9fff .&()（）/-]*", label)))
	names = dict(frappe.get_all("Company", fields=["name", "abbr"], as_list=True))
	others = _labels(reg, names)
	others.pop(ENTITIES[code], None)
	_check(
		label.casefold() not in {x.casefold() for x in [*others, *others.values()]},
		"与其他公司重名",
		"Nombre duplicado",
	)
	reg["aliases"][code] = label
	_persist(reg, "alias", "bu:directory", "directory", "", code=code, label=label)
	return directory()
