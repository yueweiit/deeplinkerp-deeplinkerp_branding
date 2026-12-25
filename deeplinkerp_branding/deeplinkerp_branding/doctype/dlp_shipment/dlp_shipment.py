"""One shipment is one release decision, independent of tracking number changes."""

from contextvars import ContextVar

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from deeplinkerp_branding.services import logistics_orders as orders
from deeplinkerp_branding.services.procurement_group_routes import scope_allows

editing = ContextVar("shipment_operation", default=None)
CONTROL = (
	"transport_data",
	"stage",
	"approval",
	"approvers",
	"decided_by",
	"decision",
	"approval_no",
	"archive",
	"source_label",
	"source_key",
	"oa_batch",
	"oa_root",
	"cost_batch",
	"requested_at",
)
STAGES = ("草稿", "待审批", "待发货", "运输中", "已到港", "清关中", "派送中", "已到厂")
CARGO = (
	"delivery_company",
	"source_company",
	"name",
	"kind",
	"purchase_order",
	"po_line",
	"item_code",
	"description",
	"qty",
	"uom",
	"weight",
	"volume",
	"receive_mode",
	"receiver",
	"purpose",
	"project",
	"department",
)
EVIDENCE = (
	"name",
	"request_key",
	"line_id",
	"ref_type",
	"ref_row",
	"reference",
	"method",
	"qty",
	"received_at",
	"receiver",
	"signature",
	"reversed_by",
	"description",
)


def permission_query_conditions(user=None):
	from deeplinkerp_branding.services.operating_expenses import _companies

	if (user or frappe.session.user) == "Administrator":
		return ""
	companies = _companies(user)
	if not companies:
		return "1=0"
	values = ", ".join(frappe.db.escape(c) for c in companies)
	return f"""`tabDLP Shipment`.company IN ({values}) AND NOT EXISTS (
		SELECT 1 FROM `tabDLP Shipment Line` AS sl WHERE sl.parent=`tabDLP Shipment`.name
		AND (NULLIF(sl.delivery_company,'') NOT IN ({values})
		OR NULLIF(sl.source_company,'') NOT IN ({values})))"""


def has_permission(doc, user=None, ptype=None):
	if doc.is_new() and not doc.get("company"):
		return True
	return all(scope_allows(c, user) for c in companies_for(doc))


def companies_for(doc):
	return {doc.company} | {
		c for r in doc.get("cargo") or [] for c in (r.delivery_company, r.source_company) if c
	}


def snapshot(rows, fields):
	return [
		[
			str(row.get(k) or "") if k not in {"qty", "weight", "volume"} else float(row.get(k) or 0)
			for k in fields
		]
		for row in rows
	]


def can_change_company(doc):
	"""Only the applicant may change the receiver on a returned, unlinked ERP draft."""
	return bool(
		doc.stage == "草稿"
		and doc.approval == "已驳回"
		and doc.owner == frappe.session.user
		and doc.transport_data
		and not (
			doc.docstatus or doc.archive or doc.cost_batch or doc.oa_root or doc.oa_batch or doc.receipts
		)
	)


def save_operation(doc):
	token = editing.set(doc)
	try:
		return doc.save()
	finally:
		editing.reset(token)


def load(name, modified=None, *, permission="write"):
	doc = frappe.get_doc("DLP Shipment", name, for_update=permission != "read")
	doc.check_permission(permission)
	if not scope_allows(doc.company):
		frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
	if modified is not None and str(doc.modified) != str(modified):
		frappe.throw(_("单据已更新，请刷新后重试"))
	return doc


class DLPShipment(Document):
	def validate(self):
		if not scope_allows(self.company):
			frappe.throw(_("无权访问此收货公司"), frappe.PermissionError)
		old = self.get_doc_before_save()
		if old and self.company != old.company:
			if editing.get() is not self or self.stage != old.stage or not can_change_company(old):
				frappe.throw(_("仅申请人可以修改已退回物流申请的收货公司"), frappe.PermissionError)
		if editing.get() is not self:
			if (
				self.transport_data
				or (old and old.transport_data)
				or any(
					r.delivery_company or r.source_company or r.local_order or r.local_line
					for r in self.cargo
				)
			):
				frappe.throw(_("请从物流跟踪办理本票"), frappe.PermissionError)
			if not old:
				for key in CONTROL:
					self.set(key, "草稿" if key == "stage" else None)
				self.set("receipts", [])
			elif any(str(self.get(k) or "") != str(old.get(k) or "") for k in CONTROL) or snapshot(
				self.receipts, EVIDENCE
			) != snapshot(old.receipts, EVIDENCE):
				frappe.throw(_("请使用物流操作更新状态和凭证"), frappe.PermissionError)
			if self.archive or self.stage == "已作废":
				frappe.throw(_("归档或作废单据只读"))
		if old and (old.stage != "草稿" or old.cost_batch or old.receipts):
			# Only a server action can complete missing freight inputs after dispatch.
			fields = (
				[k for k in CARGO if k not in ("weight", "department", "project")]
				if (editing.get() is self and not old.cost_batch)
				else CARGO
			)
			deciding = editing.get() is self and old.stage == "待审批" and self.stage == "待发货"
			if snapshot(self.cargo, fields) != snapshot(old.cargo, fields) or any(
				(self.get(k) or "") != (old.get(k) or "")
				for k in ("mode", "gross_kg", "origin", "destination", "ddp_terms")
				if not (deciding and k in ("mode", "ddp_terms"))
			):
				frappe.throw(_("请先撤回审批或核对关联单据后再调整发货明细"))
		if self.archive:
			return
		if self.stage not in (*STAGES, "已作废"):
			frappe.throw(_("物流状态无效"))
		if not old or old.stage == "草稿":
			orders.check_cargo(self, strict=self.stage in ("待审批", "待发货"))
		if self.stage in ("待审批", "待发货", "运输中") and (not old or self.stage != old.stage):
			orders.reserve(self)
		dates = []
		today = getdate()
		for field in ("departed_on", "arrived_on", "cleared_on", "picked_on", "delivered_on"):
			if not self.get(field):
				continue
			day = getdate(self.get(field))
			if not day:
				frappe.throw(_("请使用年-月-日格式"))
			# Dispatch may be entered in advance. Later milestones still record actual events.
			if day > today and not (field == "departed_on" and self.transport_data):
				frappe.throw(_("实际日期不能晚于今天"))
			dates.append(day)
		if dates != sorted(dates):
			frappe.throw(_("请核对实际运输日期的先后顺序"))

	def on_trash(self):
		if (
			self.stage != "草稿"
			or self.receipts
			or self.oa_root
			or self.source_key
			or self.cost_batch
			or self.approval
			or self.archive
		):
			frappe.throw(_("仅可删除没有关联业务的空闲草稿"))
