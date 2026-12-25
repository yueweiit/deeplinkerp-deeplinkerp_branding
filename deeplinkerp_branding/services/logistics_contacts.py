"""Use linked ERP addresses and reviewed register candidates. Never update historical labels."""

import re
from collections import Counter

import frappe
from frappe import _

from .logistics_import import source_files, source_rows
from .procurement_group_routes import scope_allows

ADDRESS_FIELDS = (
	"address_title",
	"phone",
	"address_line1",
	"address_line2",
	"city",
	"state",
	"country",
	"pincode",
	"email_id",
)


@frappe.whitelist(methods=["GET"])
def book(search: str = "", disabled: int = 0):
	return _addresses(search, int(bool(disabled)))


def _addresses(search="", disabled=None):
	frappe.has_permission("DLP Shipment", "read", throw=True)
	filters = {"address_type": "Shipping"}
	if disabled is not None:
		filters["disabled"] = disabled
	names = frappe.get_list("Address", filters=filters, pluck="name", limit=0)
	links = (
		frappe.get_all(
			"Dynamic Link",
			filters={"parenttype": "Address", "parent": ["in", names]},
			fields=["parent", "link_doctype", "link_name"],
		)
		if names
		else []
	)
	# Only an explicit link to this address book denotes a shared logistics address.
	private = [link for link in links if link.link_doctype == "Company"]
	allowed = {c for c in {link.link_name for link in private} if scope_allows(c)}
	company = {link.parent: link.link_name for link in private if link.link_name in allowed}
	other = {link.parent for link in links if (link.link_doctype, link.link_name) != ("Page", "logistics")}
	company.update({link.parent: "" for link in links if link.parent not in other})
	if not company:
		return []
	rows = frappe.get_list(
		"Address",
		filters={"name": ["in", list(company)]},
		fields=["name", "modified", "disabled", "is_primary_address", "is_shipping_address", *ADDRESS_FIELDS],
		limit=0,
		order_by="modified desc",
	)
	counts = Counter(link.parent for link in links)
	maintainer = frappe.has_permission("DLP Shipment", "create")
	term = search.strip().casefold()
	result = []
	for r in rows:
		r.company = company[r.name]
		if term and not any(term in (r.get(k) or "").casefold() for k in ("company", *ADDRESS_FIELDS)):
			continue
		# Addresses linked to other business documents stay in the native address manager.
		r.can_edit = bool(
			maintainer
			and counts[r.name] == 1
			and frappe.has_permission("Address", "write", doc=r.name, throw=False)
		)
		r.can_manage = r.can_edit and not (r.is_primary_address or r.is_shipping_address)
		if r.disabled and not r.can_manage:
			continue
		r.can_delete = bool(
			r.can_manage and frappe.has_permission("Address", "delete", doc=r.name, throw=False)
		)
		# The shipment stores this exact label, not an Address link.
		r.snapshot = " · ".join(r[k] for k in ADDRESS_FIELDS if r[k])
		result.append(r)
	return result


@frappe.whitelist(methods=["POST"])
def create(entry: dict | str):
	return _save(entry)


@frappe.whitelist(methods=["POST"])
def update(name: str, modified: str, entry: dict | str):
	if not name or not modified:
		frappe.throw(_("单据已更新，请刷新后重试"))
	return _save(entry, name, modified)


@frappe.whitelist(methods=["POST"])
def change_status(name: str, modified: str, action: str):
	if action not in ("disable", "restore", "delete"):
		frappe.throw(_("Invalid action"))
	rows = _addresses()
	current, doc = _locked_contact(rows, name, modified)
	if not current.can_manage or (action == "delete" and not current.can_delete):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if action == "delete":
		doc.check_permission("delete")
		if any(
			frappe.db.exists("DLP Shipment", {field: current.snapshot}) for field in ("origin", "destination")
		):
			frappe.throw(_("物流单已使用此地址，请停用而非删除"))
		doc.delete()
	else:
		if bool(doc.disabled) != (action == "restore"):
			frappe.throw(_("单据已更新，请刷新后重试"))
		if action == "restore" and any(
			not r.disabled and r.company == current.company and r.snapshot == current.snapshot for r in rows
		):
			frappe.throw(_("Duplicate Entry"), frappe.DuplicateEntryError)
		doc.disabled = int(action == "disable")
		doc.save()
	return name


def _locked_contact(rows, name, modified):
	current = next((row for row in rows if row.name == name and row.can_edit), None)
	if not current:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	doc = frappe.get_doc("Address", name, for_update=True)
	doc.check_permission("write")
	if str(doc.modified) != modified:
		frappe.throw(_("单据已更新，请刷新后重试"))
	return current, doc


def _save(entry, name=None, modified=None):
	entry = frappe.parse_json(entry)
	frappe.has_permission("DLP Shipment", "create", throw=True)
	company = str(entry.get("company") or "").strip()
	if not company and entry.get("shared") is not True:
		frappe.throw(_("请选择公司或共用地址"))
	if company and not scope_allows(company):
		frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
	rows = _addresses()
	if name:
		current, doc = _locked_contact(rows, name, modified)
		if doc.disabled or (company != current.company and frappe.session.user != "Administrator"):
			frappe.throw(_("Not permitted"), frappe.PermissionError)
	else:
		doc = frappe.new_doc("Address")
		doc.address_type = "Shipping"

	values = {k: str(entry.get(k, doc.get(k) if name else "") or "").strip() for k in ADDRESS_FIELDS}
	if not all(values[k] for k in ("address_title", "address_line1", "city", "country", "phone")):
		frappe.throw(_("请填写联系人、电话、国家、城市和详细地址"))
	for row in rows:
		if row.company == company and all((row.get(k) or "") == v for k, v in values.items()):
			if row.disabled:
				frappe.throw(_("此地址已停用，请在「已停用」中恢复"))
			if name and name != row.name:
				frappe.throw(_("Duplicate Entry"), frappe.DuplicateEntryError)
			return row.name
	doc.update(values)
	link = {"link_doctype": "Company" if company else "Page", "link_name": company or "logistics"}
	if not name:
		doc.append("links", link)
	elif current.company != company:
		doc.links[0].update(link)
		doc.is_your_company_address = int(bool(company))
	return doc.save().name


def parse_destination(raw):
	result = {"raw": raw}
	for line in raw.splitlines():
		for field, label in (
			("address_title", r"联系人|收件人|contact(?:o| person)?|attn|name"),
			("address_line1", r"收货地址|地址|DHL网点地址|address|direcci[oó]n"),
			("phone", r"电话|联系电话|手机|tel(?:[eé]fono)?\.?|phone|cel"),
			("city", r"城市|city|ciudad"),
			("country", r"国家|country|pa[ií]s"),
			("state", r"州|estado|state"),
			("pincode", r"邮编|cp|c\.p\.|zip|postal code"),
		):
			m = re.match(rf"\s*(?:{label})\s*[:：]\s*(.+)", line, re.I)
			if m:
				result[field] = m.group(1).strip()
	email = re.search(r"[\w.+-]+@[\w.-]+\.\w+", raw)
	if email:
		result["email_id"] = email[0]
	return result


def _address_key(value):
	from unicodedata import normalize

	return "".join(c for c in normalize("NFKD", value or "").casefold() if c.isalnum())


def _remaining_addresses(rows, saved):
	existing = set()
	for address in saved:
		street = _address_key(address.address_line1).removeprefix("dhlexpress")
		if street and address.phone and address.address_title:
			existing.add((_address_key(address.address_title), _address_key(address.phone), street))
	results = {}
	for row in rows:
		raw = (row["fields"].get("destination") or "").strip()
		if not raw:
			continue
		data = parse_destination(raw)
		contact = _address_key(data.get("address_title")), _address_key(data.get("phone"))
		key = _address_key(raw)
		if any(contact == (name, phone) and street in key for name, phone, street in existing):
			continue
		results.setdefault(key, data)
	return list(results.values())


@frappe.whitelist(methods=["GET"])
def suggestions(year: str = "2026"):
	frappe.has_permission("DLP Shipment", "create", throw=True)
	rows, _years = source_rows(source_files(), "", year, "", "", "", "")
	return _remaining_addresses(rows, _addresses())
