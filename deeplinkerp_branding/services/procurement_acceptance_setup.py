"""One-time assignment. Run inside main-site maintenance after installing the two DocTypes."""

import hashlib
import json

import frappe

from . import operations as op
from .procurement_settlement import ACCEPTANCE, CONTRACT

VACANT = {"BUCN011", "BUCN012"}


def approved_assignments():
	"""Pin the approved user identities without including any PII in a deployment plan."""
	op._allow(frappe.session.user == "Administrator")
	members = op._members()
	approved = {}
	for unit, owner in sorted(op.UNITS.items()):
		users = members["settle-" + unit][owner[0]]
		op._check(
			len(users) == (0 if unit in VACANT else 1), "经办人已变化，请重新核对。", "Cambió la asignación."
		)
		approved[unit] = next(iter(users), "Administrator")
	op._check(
		len(approved) == 21 and {u for u, user in approved.items() if user == "Administrator"} == VACANT
	)
	return approved


def fingerprint():
	return hashlib.sha256(json.dumps(approved_assignments(), sort_keys=True).encode()).hexdigest()


def configure(pin, *, verify=False):
	"""Never add someone to an occupied group, or keep synchronizing on later upgrades."""
	if not pin or fingerprint() != pin:
		frappe.throw(frappe._("The list of BU operators has changed."))
	for dt in (ACCEPTANCE, CONTRACT):
		op._check(frappe.db.exists("DocType", dt) and not frappe.get_meta(dt).permissions)
	approved = approved_assignments()
	for unit, actor in approved.items():
		name = ACCEPTANCE + " " + unit
		if frappe.db.exists("User Group", name):
			current = frappe.get_doc("User Group", name, for_update=not verify)
			op._check(
				[r.user for r in current.user_group_members] == [actor],
				"审批账号与授权不符。",
				"El usuario no coincide.",
			)
		else:
			op._check(not verify)
			doc = frappe.new_doc("User Group")
			doc.append("user_group_members", {"user": actor})
			doc.insert(set_name=name)
			op._check(doc.name == name)
	op._check(fingerprint() == pin)
	return {"assigned": len(approved) - len(VACANT), "admin_only": sorted(VACANT)}
