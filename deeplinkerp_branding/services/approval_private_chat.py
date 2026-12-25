"""Private delivery for committed Desk approvals. Never route to group or fixed recipients."""

import hashlib
import re
from dataclasses import dataclass

import frappe

CONFIG = "无极私聊"
LOG = "Draft Notification Log"
PRIVATE = "DingTalk Private Chat"


@dataclass(frozen=True)
class Notice:
	user: str | None
	phase: str
	labels: tuple[str, str]
	route: str
	reason: str = ""
	details: tuple[str, str] = ("", "")
	link: tuple[str, str] = ("查看原单", "Ver en ERP")


def plain(value):
	"""Untrusted labels/remarks are text, never DingTalk links, images or mentions."""
	return re.sub(r"[\\`*_{}\[\]()<>!#@|~:]", " ", " ".join(str(value or "").split())[:180]).strip()


def message(name, notice, language):
	es = (language or "").lower().startswith("es")
	title = f"{notice.labels[es]} · {plain(name)}"
	lines = ["### " + title, notice.details[es]]
	if notice.reason:
		lines.append(("Motivo: " if es else "原因：") + plain(notice.reason))
	lines.append(f"[{notice.link[es]}](https://deeplinkerp.com/desk/{notice.route})")
	return title, "\n\n".join(value for value in lines if value)


def receipt_ok(result):
	return bool(result.get("processQueryKey")) and not any(
		result.get(key) for key in ("invalidStaffIdList", "flowControlledStaffIdList", "filteredStaffIdList")
	)


def _recipient(dt, cfg, user):
	if not user or user in ("Administrator", "Guest"):
		return
	receivers = dt.get_dingtalk_receivers(CONFIG, receiver_users=[user], _config=cfg)
	if len(receivers) != 1:
		return
	row = receivers[0]
	if row.get("ambiguous") or not row.get("enabled") or row.get("user") != user:
		return
	if frappe.db.exists(
		"User",
		{
			"name": user,
			"enabled": 1,
			"user_type": "System User",
			"dingtalk_user_id": row["user_id"],
			"custom_dingtalk_identity_verified": 1,
		},
	):
		return row


def _reserve(doctype, name, revision, notice):
	# The log's primary key arbitrates concurrent hooks. Never retry an uncertain send.
	return _reserve_many(doctype, [(name, revision)], notice).get(name)


def _reserve_many(doctype, members, notice):
	reserved = {}
	try:
		for name, revision in members:
			code = _log_key(doctype, name, revision, notice)
			if frappe.db.exists(LOG, code):
				frappe.db.rollback()
				return {}
			frappe.get_doc(
				{
					"doctype": LOG,
					"reference_doctype": doctype,
					"reference_name": name,
					"user": notice.user,
					"delivery_channel": PRIVATE,
					"notification_channel": PRIVATE,
					"notification_period": "approval:"
					+ (
						"sales-proof"
						if str(revision).startswith("proof:") and notice.phase == "sales-review"
						else notice.phase
					),
					"dingtalk_config": CONFIG,
					"reason": notice.labels[0],
					"status": "Queued",
					"dingtalk_status": "Pending",
				}
			).insert(ignore_permissions=True, set_name=code)
			reserved[name] = code
		frappe.db.commit()
		return reserved
	except frappe.DuplicateEntryError:
		frappe.db.rollback()
		return {}


def _log_key(doctype, name, revision, notice):
	key = "\0".join([doctype, name, str(revision), notice.phase, notice.user or ""])
	return "ERP-WJ-" + hashlib.sha256(key.encode()).hexdigest()


def _deliver(doctype, name, revision, notice):
	code = _reserve(doctype, name, revision, notice)
	if not code:
		return
	return _send(name, notice, [code])


def deliver_digest(doctype, title, members, notice):
	"""One private request, one receipt per participating document. CLI only."""
	codes = _reserve_many(doctype, members, notice)
	if codes:
		return _send(title, notice, codes.values())


def _send(name, notice, codes):
	from draft_notifications import dingtalk_robot as dt

	status, problem = "Skipped", "No uniquely verified recipient"
	try:
		cfg = dt.get_dingtalk_config(CONFIG)
		if not cfg or cfg.robot_type == "Group Webhook" or cfg.recipients:
			status, problem = "Failed", "Private robot unavailable or has fixed recipients"
		elif person := _recipient(dt, cfg, notice.user):
			title, body = message(name, notice, person.get("language"))
			result = dt.send_private_chat_message(CONFIG, [person["user_id"]], body, title, _config=cfg)
			if receipt_ok(result):
				status, problem = "Sent", None
			else:
				status, problem = "Failed", "Private message acceptance not confirmed"
	except Exception as exc:
		# No API response, personal data or payroll fields in error logs.
		status, problem = "Failed", type(exc).__name__
	for code in codes:
		frappe.db.set_value(
			LOG,
			code,
			{
				"status": status,
				"dingtalk_status": "Sent" if status == "Sent" else "Failed",
				"dingtalk_error": problem,
			},
		)
	# Persist the external delivery result before attempting the next recipient.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	return status


def deliver(doctype, name, revision, notices):
	"""Run only after response; each recipient has an independent receipt."""
	for notice in notices:
		try:
			_deliver(doctype, name, revision, notice)
		except Exception as exc:
			frappe.db.rollback()
			frappe.logger().error("Approval delivery failed: %s %s", doctype, type(exc).__name__)
