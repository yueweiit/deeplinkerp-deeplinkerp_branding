"""One reviewed management statement per agency PO. Principal mirrors native payments only."""

import frappe
from frappe.utils import today

from . import agency_evidence
from . import business_units as bu
from . import procurement_agency as agency
from . import procurement_sourcing_record as rec
from .operations import SOURCE, _allow, _check, _digest, _string
from .purchase_repost_boundary import procurement_entry


def _id(order):
	return "BU-" + _digest("agency|" + order)[:20]


@frappe.whitelist(methods=["POST"])
def candidates():
	"""Finance needs neither supplier bids nor permission to edit a requisition."""
	from frappe.query_builder import CustomFunction

	scope = bu.access()
	_allow(scope.finance)
	bu._co(agency.CENTER, scope)
	req, link = frappe.qb.DocType(rec.REQUEST), frappe.qb.DocType(rec.ORDER_LINK)
	unit = CustomFunction("JSON_VALUE", ["document", "path"])(req.payload, "$.agency.unit")
	query = (
		frappe.qb.from_(req)
		.join(link)
		.on(link.parent == req.name)
		.select(link.purchase_order, req.name, unit.as_("unit"), req.beneficiary_company)
		.where((req.status == "Ordered") & (req.company == agency.company()) & unit.notnull())
		.orderby(req.creation, order=frappe.qb.desc)
	)
	eligible = {u for u, (co, *_) in agency.UNITS.items() if u.startswith("BUMX") and co in scope.companies}
	rows = [
		r
		for r in query.run(as_dict=True)
		if r.unit in eligible and r.beneficiary_company == agency.destination(r.unit)
	]
	if not rows:
		return []
	names = set(
		frappe.get_list(
			"Purchase Order",
			filters={
				"name": ["in", [r.purchase_order for r in rows]],
				"company": agency.company(),
				"docstatus": 1,
			},
			pluck="name",
			limit=0,
		)
	)
	return [r for r in rows if r.purchase_order in names]


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def reconcile(name: str, order: str, stamp: str = ""):
	scope = bu.access()
	_allow(scope.finance)
	if stamp:
		rec.request_doc(name, lock=True)
	key = _id(order)
	doc = bu._load(key, scope, lock=bool(stamp)) if frappe.db.exists(SOURCE, key) else None
	snapshot = agency_evidence.evidence(name, order)
	payer, co = bu._co(agency.CENTER, scope), bu._co(snapshot["unit"], scope)
	token = _digest(rec.encode([snapshot, doc["version"] if doc else 0]))
	if not stamp:
		return dict(
			stamp=token,
			data=snapshot,
			state=doc and doc["state"],
			current=bool(
				doc
				and (
					snapshot == doc.get("change")
					or (not doc.get("change") and doc["state"] != "returned" and snapshot == doc["agency"])
				)
			),
		)
	_check(
		stamp == token,
		"付款或入库记录有变化，请重新核对",
		"Cambiaron los pagos o las recepciones, revisa de nuevo",
	)
	if not doc:
		_check(
			snapshot["principal"] or snapshot["base"] or snapshot["repaid"],
			"暂无实付或已验收入库记录",
			"Aún no hay pagos ni recepciones",
		)
		doc = dict(
			id=key,
			type="trade",
			kind="agency",
			a=agency.CENTER,
			b=snapshot["unit"],
			payer=payer,
			parts=[bu._part(co)],
			ref=order,
			date=today(),
			cur=snapshot["currency"],
			files=[],
			note=snapshot["ref"],
			state="review",
		)
	else:
		_check(
			doc.get("kind") == "agency"
			and not doc["parts"][0]["pending"]
			and doc["b"] == snapshot["unit"]
			and doc["cur"] == snapshot["currency"]
		)
		if snapshot == doc.get("change") or (
			not doc.get("change") and doc["state"] != "returned" and snapshot == doc["agency"]
		):
			return dict(id=key, version=doc["version"])
	before = doc.get("change") or doc.get("agency")
	if doc["state"] == "posted":
		doc.update(change=snapshot, proposer=scope.user)
	else:
		doc.update(applicant=scope.user, state="review", reason="")
		_apply(doc, snapshot)
	return bu._save(doc, "reconcile", previous=before)


def _apply(doc, data):
	doc["agency"] = data
	doc["parts"][0]["amount"] = data["charge"]
	doc["total"] = data["charge"] + data["principal"]


def require_current(data):
	_check(
		agency_evidence.evidence(data["request"], data["order"]) == data,
		"依据已变化，请重新核对代采",
		"Cambió el soporte. Vuelve a conciliar la compra",
	)


def review(doc, user, action, ref):
	amend = bool(doc.get("change"))
	_allow(user != (doc["proposer"] if amend else doc["applicant"]))
	_check(action in ("accept", "return"))
	data = doc["change"] if amend else doc["agency"]
	before = doc["agency"]
	if action == "accept":
		require_current(data)
		_apply(doc, data)
		doc.update(state="posted", reason="")
	else:
		doc.update(state="posted" if amend else "returned", reason=_string(ref, 200))
	doc.pop("change", None)
	doc.pop("proposer", None)
	return bu._save(doc, action, previous=before, note=doc.get("reason"))


def entries(doc):
	x = doc["agency"]
	part = doc["parts"][0]
	paid = x["repaid"] + part["paid"]
	balance = x["principal"] + x["charge"] - paid
	yield doc["a"], dict(income=x["charge"], ar=balance, bank=paid - x["principal"]), None, part["co"]
	yield doc["b"], dict(expense=x["charge"], ap=balance, inventory=x["base"], bank=-paid), None, doc["payer"]
	yield "group", dict(bank=-x["principal"], inventory=x["base"]), None, part["co"]
