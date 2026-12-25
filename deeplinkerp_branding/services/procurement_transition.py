"""DingTalk production purchasing: a read-only ledger projection and a bounded handoff."""

import re
from collections import defaultdict

import frappe

from . import procurement_sourcing_intake as intake
from . import procurement_sourcing_queue as queue
from . import procurement_sourcing_read as read


def _links(references):
	links = queue.order_links(list(references))
	keys = defaultdict(set)
	for name, ref in references.items():
		for key in (name, ref.get("business_id"), ref.get("process_instance_id")):
			if key:
				keys[key].add(name)
	if not keys:
		return links
	# Some manually entered shipment drafts reference the approval only in their terms.
	fields = ["name", "terms"]
	filters = [["terms", "is", "set"]]
	legacy = "custom_latingo_source_instance_id"
	if frappe.get_meta(read.PO).has_field(legacy):
		fields.append(legacy)
		filters.append([legacy, "in", list(keys)])
	for order in frappe.get_all(read.PO, or_filters=filters, fields=fields, limit=0):
		tokens = re.findall(r"[a-zA-Z0-9_-]+", order.terms or "")
		for token in [order.get(legacy), *tokens]:
			for name in keys.get(token, ()):
				links.setdefault(name, set()).add(order.name)
	return links


def merge_ledger(data, *, pending_only=False, identities=None):
	try:
		_merge(data, pending_only, identities)
	except Exception:
		frappe.log_error(title="Production purchasing: approval ledger unavailable")
		data["dingtalk_unavailable"] = True
		# Do not offer an unverified second workflow when the archive is unavailable.
		data["rows"] = [r for r in data["rows"] if not r.get("ding_stage")]


def _merge(data, pending_only=False, identities=None):
	scope = read._Scope(None)
	unreadable = []
	pairs = queue.recent_pairs(
		None,
		None,
		scope,
		unreadable,
		lane="Production",
		pending_only=pending_only,
		**({"identities": identities} if identities is not None else {}),
	)
	if pending_only:
		# The inbox has no native ledger rows to join against. Exclude ERP handoffs explicitly.
		adopted = queue.adopted_sources([d.source_name for d, _ in pairs if d.oa_reviewable])
		pairs = [(d, s) for d, s in pairs if d.oa_reviewable and d.source_name not in adopted]
		if not pairs:
			data["dingtalk_partial"] = bool(unreadable)
			return
	visible = {d.name for d in scope.visible([d for d, _ in pairs])}
	pairs = [(d, s) for d, s in pairs if d.name in visible]
	prices = read._Prices(scope, [s for _, s in pairs])
	links = _links({d.source_name: s["source_ref"] for d, s in pairs})
	for doc, _ in pairs:
		if doc.linked_order:
			links.setdefault(doc.source_name, set()).add(doc.linked_order)
	orders = read._documents(read.PO, {n for names in links.values() for n in names})
	finance = frappe.has_permission("Payment Entry", "read")
	native = [r for r in data["rows"] if not r.get("ding_stage")]
	index = {r["source_name"]: r for r in native if r["source_type"] == "OA"}
	running = {}
	for doc, state in pairs:
		view = prices.project(doc, state)
		if not view:
			continue
		row = index.get(doc.source_name)
		if not row:
			row = dict(
				view.summary,
				mirror_only=True,
				all_items=view.all_items,
				item_preview=read._item_preview(view, "", limit=None),
				actions=[],
				applicant=doc.applicant if view.all_items else None,
				originator=doc.originator if view.all_items else None,
			)
			for item, line in zip(row["item_preview"], view.lines, strict=True):
				item["source"] = {k: (line.get("source") or {}).get(k) for k in ("rate", "currency")}
			native.append(row)
		row.update(
			oa_status=doc.archive_status,
			oa_result=doc.archive_result,
			requested_at=doc.requested_at,
			historical=str(doc.application_day or "") < intake.HANDOFF_START,
		)
		if not (view.all_items and row.get("all_items")):
			continue
		if (
			finance
			and not row["historical"]
			and doc.archive_status == "COMPLETED"
			and doc.archive_result == "agree"
		):
			row["cashier_review"] = "recorded" if doc.cashier_status == "recorded" else "unknown"
		names = links.get(doc.source_name, set())
		if names:
			row["has_order"] = True
			allowed = [orders[n] for n in sorted(names) if n in orders and orders[n].company == doc.company]
			row["purchase_orders"] = [o.name for o in allowed]
			if identities is not None:
				row["orders_partial"] = len(allowed) != len(names)
			if len(allowed) == len(names) and {"docstatus", "status", "per_received"} <= scope.fields(
				read.PO
			):
				active = [o for o in allowed if o.docstatus != 2]
				if not active:
					row["oa_step"] = "cancelled"
				elif any(o.docstatus == 0 for o in active):
					row["oa_step"] = "draft"
				elif all(o.status in ("Closed", "Completed") or (o.per_received or 0) >= 100 for o in active):
					row["oa_step"] = "completed"
		elif (
			row.get("mirror_only")
			and not row["historical"]
			and doc.get("oa_reviewable")
			and row.get("source_url")
			and row.get("item_preview")
			and (state.get("requested_amount") is None or row.get("requested_amount") is not None)
		):
			running[doc.name] = row, state["source_ref"]
	data["rows"] = native
	data["dingtalk_partial"] |= bool(unreadable)
	if running and identities is None:
		from . import procurement_oa_review

		try:
			procurement_oa_review.annotate(running)
		except Exception as exc:
			# A missing task feed should not hide the authorized ledger or the original links.
			from psycopg.errors import ConnectionTimeout

			frappe.logger("procurement").error(
				"DingTalk procurement tasks unavailable: %s", type(exc).__name__
			)
			data["review_unavailable"] = True
			if isinstance(exc, ConnectionTimeout):
				data["oa_task_timeout"] = True
