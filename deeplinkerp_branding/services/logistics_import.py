"""Review the register by company. Every write re-reads its private source."""

from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import frappe
from frappe import _

from deeplinkerp_branding.deeplinkerp_branding.doctype.dlp_shipment.dlp_shipment import save_operation

from .logistics_history import TEMPLATE_SHEET, read_register
from .logistics_packing import working_rows
from .procurement_group_routes import scope_allows

REGISTER_FOLDER = "Home/物流历史台账"
REVIEW_ROLES = ("System Manager", "Logistics Manager")


@frappe.whitelist(methods=["GET"])
def download_template():
	frappe.has_permission("DLP Shipment", "read", throw=True)
	path = Path(frappe.get_app_path("deeplinkerp_branding", "deeplinkerp_branding", "page", "logistics"))
	frappe.response.update(
		filename="物流台账统一模板.xlsx",
		type="binary",
		filecontent=(path / "logistics_template.xlsx").read_bytes(),
	)


def source_files():
	if not set(REVIEW_ROLES).intersection(frappe.get_roles()):
		return []
	return frappe.get_list(
		"File",
		filters={"folder": REGISTER_FOLDER, "is_private": 1, "is_folder": 0, "file_name": ["like", "%.xlsx"]},
		fields=["name", "file_name"],
		order_by="file_name",
		limit=0,
	)


def _parse(content, *, show_cells=False):
	try:
		rows = list(read_register(content, show_cells=show_cells))
	except ValueError as exc:
		frappe.throw(_("请核对台账表头、单号和明细") + " · " + frappe.utils.escape_html(str(exc)))
	if not rows:
		frappe.throw(_("未识别历史台账表头"))
	return rows


@lru_cache(maxsize=2)
def _display_rows(content):
	# Share just the immutable workbook parse across site workers. Check File access
	# and overlay saved edits on every read. Writes still re-parse their private source.
	key = "logistics:register:v1:" + sha256(content).hexdigest()
	rows = frappe.cache.get_value(key, expires=True)
	if rows is None:
		rows = _parse(content, show_cells=True)
		# The digest changes on every edit. Retain the parse across an idle night.
		frappe.cache.set_value(key, rows, expires_in_sec=24 * 60 * 60)
	return rows


def source_rows(files, source, year, mode, query, date_from, date_to, stage="", *, unified=False):
	# 同号只能作为核对线索，不代替归档或确认收货公司。
	shipments = defaultdict(list)
	docs = (
		[]
		if unified
		else frappe.get_list("DLP Shipment", fields=["name", "company", "tracking", "containers"], limit=0)
	)
	for doc in docs:
		if scope_allows(doc.company):
			for identifier in {doc.tracking, doc.containers}:
				if identifier:
					shipments[identifier].append(doc.name)
	rows, years = [], set()
	term = query.strip().casefold()
	for item in files:
		if source and source != item.name:
			continue
		file = frappe.get_doc("File", item.name)
		file.check_permission("read")
		for r in working_rows(file, _display_rows(file.get_content())):
			fields = r["fields"]
			status = fields.get("status") or "待确认"
			if stage and status != stage:
				continue
			departed = fields.get("departed_on") or fields.get("depart_on")
			sheet_year = (
				r["sheet"][:4]
				if r["sheet"] != TEMPLATE_SHEET
				else (departed or r.get("handoff_on") or r.get("booked_on") or r.get("eta") or "—")[:4]
			)
			years.add(sheet_year)
			if (year and year != sheet_year) or (mode and mode != r["mode"]):
				continue
			if (date_from and (not departed or departed < date_from)) or (
				date_to and (not departed or departed > date_to)
			):
				continue
			tracking = r.get("tracking") or r.get("containers")
			matches = [] if "缺单号" in r["issues"] else shipments.get(tracking, [])
			label = r["label"]
			if term and not any(
				term in str(v).casefold()
				for v in (
					label,
					status,
					*matches,
					*fields.values(),
					*(value for _, value in r["cells"]),
					*(v for g in r["goods"] for v in g.values()),
				)
			):
				continue
			rows.append(
				dict(
					**(
						{
							"file_id": item.name,
							"source_key": r["source_key"],
							"decision": r["decision"],
							"working": r["working"],
						}
						if unified
						else {}
					),
					label=label,
					sheet_ref=r["sheet_ref"],
					edited=r["edited"],
					editor=r["editor"],
					status=status,
					file_name=item.file_name,
					cells=r["cells"],
					fields=r["fields"],
					goods=r["goods"],
					images=r["images"],
					goods_notes=r["goods_notes"],
					year=sheet_year,
					mode=r["mode"],
					tracking=tracking,
					matches=matches,
					issues=r["issues"],
					forwarder=fields.get("forwarder"),
					departed_on=departed,
					eta=r["fields"].get("eta"),
					description=(
						r["goods"][0].get("name") or r["goods"][0].get("code") or r["goods"][0].get("spanish")
					)
					if r["goods"]
					else "",
					row=r["row"],
				)
			)
	rows.sort(key=lambda r: (r["year"], r["departed_on"] or "", r["row"]), reverse=True)
	return rows, sorted(years, reverse=True)


def _rows(url, company):
	frappe.only_for(REVIEW_ROLES)
	if not scope_allows(company):
		frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
	file = frappe.get_doc("File", {"file_url": url, "is_private": 1})
	file.check_permission("read")
	if not file.file_name.lower().endswith(".xlsx"):
		frappe.throw(_("请选择历史台账 XLSX 文件"))
	rows = _parse(file.get_content())
	existing = frappe.get_all(
		"DLP Shipment", fields=["source_key", "tracking", "containers", "invoice", "name", "company"]
	)
	sources = {d.source_key: d for d in existing if d.source_key}
	seen = set()
	for row in rows:
		company_hint = row.pop("company_hint", "")
		if company_hint and company_hint != company:
			row["issues"].append("收货公司不一致")
		key = row["source_key"]
		identifier = row.get("tracking") or row.get("containers")
		if key in sources:
			row["issues"].append("已归档")
		elif identifier and identifier not in ("无", "-"):
			if identifier in seen or any(
				identifier in (d.tracking, d.containers) for d in existing if d.company == company
			):
				row["issues"].append("已有同号物流")
			seen.add(identifier)
		row["source_label"] = f"{file.file_name} · {row['sheet']} · {row['row']}"
		row["can_import"] = not any(
			s in row["issues"]
			for s in (
				"已归档",
				"已有同号物流",
				"运输方式待核",
				"缺单号",
				"承运商与运输方式冲突",
				"日期倒置",
				"日期格式待核",
				"数量或重量待核",
				"收货公司不一致",
				"货物数量或单位待核",
			)
		)
	return rows


@frappe.whitelist(methods=["POST"])
def preview(url: str, company: str):
	return [
		{
			k: r.get(k)
			for k in ("review", "source_label", "mode", "tracking", "containers", "issues", "can_import")
		}
		for r in _rows(url, company)
	]


@frappe.whitelist(methods=["POST"])
def archive(url: str, company: str, keys: str):
	selection = frappe.parse_json(keys)
	if (
		not isinstance(selection, list)
		or not 1 <= len(selection) <= 100
		or len(set(selection)) != len(selection)
	):
		frappe.throw(_("每次勾选一至一百条记录"))
	rows = [r for r in _rows(url, company) if r["review"] in selection]
	if len(rows) != len(selection) or any(not r["can_import"] for r in rows):
		frappe.throw(_("来源变化或有重复记录，请重新预览"))
	result = []
	for r in rows:
		doc = frappe.new_doc("DLP Shipment")
		doc.update(
			{k: v for k, v in r.items() if k not in ("row", "sheet", "issues", "can_import", "review")}
		)
		doc.update(dict(company=company, archive=1, stage="历史归档", exception=" · ".join(r["issues"])))
		save_operation(doc)
		result.append(doc.name)
	return result
