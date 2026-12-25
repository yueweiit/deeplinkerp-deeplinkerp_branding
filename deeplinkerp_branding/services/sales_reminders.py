"""Run on the active web release under the recipient's real permission scope."""

from datetime import date, datetime, time
from urllib.parse import quote

import frappe

from . import approval_private_chat as chat
from . import sales_review as review


def queue(user, release):
	names = frappe.get_list(
		review.ORDER,
		filters={"docstatus": 1, "custom_process_status": release.PENDING},
		pluck="name",
		order_by="creation asc",
		limit_page_length=0,
	)
	deferred = review.deferred_names(user)
	if deferred:
		names.extend(
			frappe.get_list(
				review.ORDER,
				filters={
					"docstatus": 1,
					"name": ["in", deferred],
					"custom_process_status": ["in", list(release.RELEASED_STATES)],
				},
				pluck="name",
				limit_page_length=0,
			)
		)
	return names, review.history(names, user)


def task(name, record, user, release):
	try:
		doc = release.read_order(name)
		if doc.owner == user or doc.get("custom_factory_parent"):
			return
		state = review.processing(doc, release, user)
		if state == "released" and review.needs_proof(record):
			return dict(release.review_order(doc), proof_due=record["proof_due"])
		if state == "pending":
			row = release.review_order(doc)
			if row.get("can_release"):
				return row
	except (frappe.DoesNotExistError, frappe.PermissionError, frappe.ValidationError):
		return


@frappe.whitelist(methods=["POST"])
def inbox():
	from crm_integration.crm_integration import finance_release as release

	user = review.reviewer()
	if not user or frappe.session.user != user or not release.has_release_permission():
		return
	names, records = queue(user, release)
	result = []
	for name in names:
		record = records.get(name, {})
		if row := task(name, record, user, release):
			result.append(
				dict(
					name=name,
					customer=row.get("customer_name"),
					proof_due=row.get("proof_due"),
					amount=row.get("grand_total"),
					currency=row.get("currency"),
					follow=record.get("follow"),
				)
			)
	return result


def run(dry_run=True):
	from crm_integration.crm_integration import finance_release as release
	from draft_notifications.draft_notifications import draft_notification as rules

	user = review.reviewer()
	if not user or not frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"}):
		return {"inactive": True}
	if user in rules.get_fixed_users(review.LEGACY):
		return {"legacy_active": True}
	previous = frappe.session.user
	try:
		frappe.set_user(user)
		if not release.has_release_permission():
			return {"inactive": True}
		names, records = queue(user, release)
		now = datetime.now(review.ZONE)
		orders, members = [], []
		for name in names:
			record = records.get(name, {})
			if not review.needs_proof(record) and not due(record, now):
				continue
			row = task(name, record, user, release)
			if not row:
				continue
			if row.get("proof_due"):
				record = dict(
					record,
					follow=row["proof_due"],
					scheduled=record["requested"],
					notified=record.get("proof_notified"),
				)
			if key := due(record, now):
				orders.append(row)
				members.append((name, "proof:" + record["attempt"] + key if row.get("proof_due") else key))
		report = {"pending": len(names), "due": len(members), "messages": int(bool(members))}
		if members and not dry_run:
			notice = compose(user, orders)
			title = orders[0]["name"] if len(orders) == 1 else str(len(orders))
			report["result"] = chat.deliver_digest(review.ORDER, title, members, notice)
		return report
	finally:
		frappe.set_user(previous)


def due(row, now):
	"""At most one initial and one next-workday reminder. Reopen only on an explicit follow-up."""
	if now.weekday() >= 5 or not time(8) <= now.time() < time(18):
		return
	if row.get("follow"):
		if now.date() < date.fromisoformat(row["follow"]) or now.time() < time(9, 30):
			return
		if not row.get("notified") or row["notified"] < row["scheduled"]:
			return "follow:" + row["follow"]
		return
	if row.get("delivery") in {"Failed", "Queued", "Skipped"}:
		return
	if not row.get("first"):
		if row.get("delivery") == "Unsent" and now.time() < time(9, 30):
			return
		return "initial"
	if row["count"] == 1 and now.time() >= time(9, 30) and review.local_date(row["first"]) < now.date():
		return "next-workday"


def compose(user, rows):
	zh = "请核对收款，确认是否允许生产；未到账或缺少凭证时，请设置跟进日期。"
	es = (
		"Verifica el pago y decide si autorizas la producción. Si falta el pago o el comprobante, "
		"programa la fecha de seguimiento."
	)
	proofs = sum(bool(row.get("proof_due")) for row in rows)
	title = ("销售订单待财务放行", "Revisión financiera pendiente")
	if proofs:
		title = ("销售订单待办", "Pendientes de ventas")
		zh = f"已放行待补凭证：{proofs}。请打开对应订单上传凭证，无需再次放行。"
		es = f"Adjunta el comprobante a {proofs} pedido(s) ya autorizado(s). No vuelvas a autorizarlos."
		if proofs < len(rows):
			zh += f" 另有 {len(rows) - proofs} 单待核对收款并决定放行。"
			es += f" Verifica el pago y decide si autorizas los otros {len(rows) - proofs}."
	if len(rows) == 1:
		row = rows[0]
		route = "sales-order/" + quote(row["name"], safe="")
		references = " · ".join(
			chat.plain(value)
			for value in (row.get("company"), row.get("customer_name"), row.get("custom_crm_order_no"))
			if value
		)
		if row.get("grand_total") is not None and row.get("currency"):
			references += f" · {chat.plain(row['currency'])} {row['grand_total']:,.2f}"
		link = ("核对订单", "Revisar pedido")
	else:
		route = "sales-order/view/list/finance-review"
		references = " · ".join(chat.plain(r["name"]) for r in rows[:3]) + (" …" if len(rows) > 3 else "")
		link = ("查看我的待办", "Ver mis pendientes")
	return chat.Notice(
		user,
		review.PHASE,
		title,
		route,
		details=(f"{references}\n\n{zh}", f"{references}\n\n{es}"),
		link=link,
	)
