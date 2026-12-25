"""Stage conversations on the source record. A discussion file is never a settlement proof."""

import hashlib
import json
import re
from collections import Counter
from urllib.parse import quote

import frappe
from frappe.utils.password import decrypt, encrypt
from pypdf.errors import PdfReadError

from . import procurement_acceptance as acc
from . import procurement_group_routes as routes
from . import procurement_ledger as ledger
from . import procurement_proofs as proofs
from . import procurement_sourcing_record as rec
from . import purchase_payment_service as payments
from . import purchase_source_service as sources
from .procurement_settlement import ACCEPTANCE, PI, PO, PR
from .procurement_sourcing_terms import denied, plain

PE = "Payment Entry"
MAQUILA = "DLP Maquila Request"
STAGES = ("request", "review", "quote", "order", "receipt", "unit", "draft", "posting", "payment")
PREFIX = "Procurement/v1/"
LABELS = dict(
	zip(
		STAGES,
		(
			"采购需求",
			"需求审批",
			"报价选商",
			"采购订单",
			"入库／验收",
			"BU 负责人审批",
			"应付草稿",
			"财务确认入账",
			"付款",
		),
		strict=True,
	)
)


def _oa_reader(name):
	# Procurement may expose the whole mirrored requisition to the reviewer without native OA CRUD.
	if routes.buyer() and frappe.conf.get("purchase_source_sync_enabled"):
		from . import procurement_transition as transition

		sid = frappe.db.get_value(sources.DOCTYPE, name, sources.SOURCE_ID_FIELD)
		if sid:
			data = dict(rows=[], dingtalk_partial=False)
			transition.merge_ledger(data, identities=[sid])
			if any(
				r.get("all_items")
				and r.get("source_name") == name
				and ledger.worklist.mirror_identity(r["name"]) == sid
				for r in data["rows"]
			):
				return frappe.get_doc(sources.DOCTYPE, name)
	denied()


def _reader(kind, name):
	"""Check the same projection that allows this person to open the original."""
	if kind == rec.REQUEST:
		doc = rec.request_doc(name)
		state = json.loads(doc.payload)
		if (
			frappe.session.user == "Administrator"
			or ledger.demand.employee_owner(doc)
			or ledger.agency.assigned(doc, state)
		):
			return doc
		try:
			with payments._quiet_link_errors():
				proofs._request_access(name)  # False means read-only, sufficient for discussion.
		except frappe.PermissionError:
			if not next(ledger._signed_requests(name), None):
				denied()
		return doc
	if kind == ACCEPTANCE:
		item = frappe.get_doc(kind, name)
		if not acc.enabled() or item.status == "Relinked":
			denied()
		if item.unit in acc._review_units():
			if item.status == "Pending" or next(ledger._signed_receipts(name), None):
				return item
		# The same batch is visible to a PO reader with receipt access in order_facts.
		for dt, key in ((PO, item.purchase_order), (PR, item.receipt)):
			proofs._access(dt, key)
		return item
	if kind == sources.DOCTYPE:
		try:
			with payments._quiet_link_errors():
				return sources._source(name)
		except frappe.PermissionError:
			return _oa_reader(name)
	if kind == MAQUILA:
		from . import maquila_requests

		if (
			frappe.session.user != "Administrator"
			and not next(ledger._signed_maquila(name), None)
			and not any(r.name == name for r in maquila_requests.queue(review=name)["rows"])
		):
			proofs._access(kind, name)
		return frappe.get_doc(kind, name)
	if kind not in (PO, PR, PI, PE, "Supplier Quotation", "Material Request"):
		denied()
	proofs._access(kind, name)
	doc = frappe.get_doc(kind, name)
	if kind == "Material Request" and doc.material_request_type != "Purchase":
		denied()
	return doc


def _anchor(kind, name):
	user = frappe.session.user
	if user in (None, "Guest") or not frappe.db.exists(
		"User", {"name": user, "enabled": 1, "user_type": "System User"}
	):
		denied()
	kind, name = plain(kind, required=True), plain(name, required=True)
	if kind == sources.DOCTYPE and name.startswith(
		(ledger.worklist.LIVE_PREFIX, ledger.worklist.HISTORY_PREFIX)
	):
		name = frappe.db.get_value(
			kind, {sources.SOURCE_ID_FIELD: ledger.worklist.mirror_identity(name)}, "name"
		)
		if not name:
			denied()
	return _reader(kind, name)


def _related(kind, name):
	if name:
		with payments._quiet_link_errors():
			try:
				return _reader(kind, name)
			except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError):
				pass


def _order_names(doc):
	"""None means incomplete visibility, never equivalent to a new, unlinked draft."""
	if doc.doctype == PO:
		return {doc.name}
	if doc.doctype == rec.REQUEST:
		return {row.purchase_order for row in doc.orders}
	if doc.doctype in (ACCEPTANCE, MAQUILA, sources.DOCTYPE):
		return {doc.get("purchase_order")}
	if doc.doctype in (PI, PR):
		if not payments.can_read_fields(doc.doctype + " Item", {"purchase_order"}, doc.doctype):
			return None
		signing = {}
		if doc.doctype == PR and doc.docstatus == 1:
			for ref in acc.bu_delivery.cross_rows(receipts=[doc.name]):
				if signing.setdefault(ref.name, ref.purchase_order) != ref.purchase_order:
					return None
		return {signing.get(row.name, row.purchase_order) for row in doc.items}
	if doc.doctype == PE:
		if not payments.can_read_fields(
			"Payment Entry Reference", {"reference_doctype", "reference_name"}, PE
		):
			return None
		names = set()
		for row in doc.references:
			if row.reference_doctype == PO:
				names.add(row.reference_name)
			elif row.reference_doctype == PI:
				invoice = _related(PI, row.reference_name)
				if not invoice or (linked := _order_names(invoice)) is None:
					return None
				names.update(linked)
		return names
	return set()


def _origin(order):
	link = frappe.db.get_value(rec.ORDER_LINK, {"purchase_order": order}, "parent")
	if link:
		return _related(rec.REQUEST, link)
	return _related(MAQUILA, frappe.db.get_value(MAQUILA, {"purchase_order": order}, "name"))


def _fulfilment(orders):
	"""Use the same priority as fulfilmentSteps: an open batch precedes the remaining delivery."""
	facts = [row["receiving"] for row in orders]
	if any(f.get("batches_partial") for f in facts):
		return
	batches = [b for f in facts for b in f["batches"]]
	if any(b.status in ("Pending", "Returned", "Unlinked", "Unassigned") for b in batches):
		return "unit"
	if any(b.status == "Reconcile" or (b.get("balance") or 0) < 0 for b in batches):
		return "posting"
	if any(b.status != "Approved" or not b.invoice for b in batches):
		return  # A hidden invoice is not evidence of an earlier step.
	if any(not b.posted for b in batches):
		return "posting"
	if any((b.get("balance") or 0) > 0 for b in batches):
		return "payment"
	if any(b.get("balance") is None for b in batches) or not all(f["lines"] for f in facts):
		return
	if not frappe.has_permission(PR, "read") and frappe.db.exists(
		ACCEPTANCE, {"purchase_order": ["in", [r["name"] for r in orders]], "status": ["!=", "Relinked"]}
	):
		return
	if any(line["received"] < line["qty"] for f in facts for line in f["lines"]):
		return "receipt"


def _request_stage(request):
	state = json.loads(request.payload)
	review = (state.get(ledger.demand.KEY) or {}).get("state")
	if review in (ledger.demand.PENDING, ledger.demand.RETURNED):
		return "review"
	if ledger.demand.needs_review(request, state):
		return "request"
	if request.status == "Approved":
		return "order"
	if request.status in ("Sourcing", "Pending Approval", "Rejected"):
		return "quote"


def _current(doc, requests, ids, linked):
	if doc.docstatus == 2 or (doc.doctype in (PI, PR) and doc.get("is_return")):
		return
	if doc.doctype == ACCEPTANCE:
		# A reviewer may see only their own batch, not the order or its siblings.
		if doc.status in ("Pending", "Returned", "Unassigned", "Unlinked"):
			return "unit"
		return
	if ids:
		if len(linked) != len(ids):
			return
		facts = [row["receiving"] for row in linked]
		if all(f["docstatus"] == 0 for f in facts):
			return "order"
		if any(f["docstatus"] != 1 for f in facts):
			return
		step = _fulfilment(linked)
		if step == "receipt" and any(f.get("order_status") in (None, "Closed", "On Hold") for f in facts):
			return
		return step
	if requests:
		if len(requests) == 1 and requests[0]:
			return _request_stage(requests[0])
		return
	if doc.doctype == MAQUILA:
		return {"Pending": "review", "Rejected": "review", "Approved": "order"}.get(doc.status)
	if doc.doctype == sources.DOCTYPE:
		source = sources._json(doc.get(sources.SOURCE_FIELD))
		state = _oa_state(source.get("oa_identity") or {}, source.get("business_id"))
		if state and (state["active"] or state["result"] == "refuse" or state["status"] == "TERMINATED"):
			return "review"
	if doc.docstatus == 0:
		return {
			"Supplier Quotation": "quote",
			"Material Request": "request",
			PR: "receipt",
			PI: "posting",
			PE: "payment",
		}.get(doc.doctype)


def _revision(doc, requests, linked, step, *, lock):
	# Compare the actual approval round, not just its label. Lock drivers in workflow order before upload.
	drivers = {doc.doctype: {doc.name}}
	if doc.doctype != ACCEPTANCE:
		if linked:
			drivers[PO] = {row["name"] for row in linked}
			for row in linked:
				for batch in row["receiving"]["batches"]:
					drivers.setdefault(ACCEPTANCE, set()).add(batch.name)
					if batch.invoice:
						drivers.setdefault(PI, set()).add(batch.invoice)
		elif requests:
			drivers[rec.REQUEST] = {r.name for r in requests}
	values = [doc.doctype, doc.name, step]
	extra = {PO: ["status", "per_received"], ACCEPTANCE: ["revision"], PI: ["outstanding_amount"]}
	for dt in sorted(drivers, key=lambda dt: {PR: 1, PO: 2, ACCEPTANCE: 3, PI: 4, PE: 5}.get(dt, 0)):
		rows = frappe.db.get_values(
			dt,
			{"name": ["in", sorted(drivers[dt])]},
			["name", "modified", "docstatus", *extra.get(dt, [])],
			order_by="name",
			for_update=lock,
		)
		if len(rows) != len(drivers[dt]):
			return
		values.append((dt, rows))
	return hashlib.sha256(rec.encode(values).encode()).hexdigest()


def _context(doc, view):
	# Follow actual child links, never a supplier, a matching amount or a number in free text.
	refs = {(doc.doctype, doc.name)}

	def add_request(request):
		refs.add((request.doctype, request.name))
		if request.doctype == rec.REQUEST:
			if request.source_type in rec.NATIVE and request.source_name:
				refs.add((rec.NATIVE[request.source_type], request.source_name))
			refs.update(
				("Supplier Quotation", q.supplier_quotation) for q in request.quotes if q.supplier_quotation
			)

	orders = _order_names(doc)
	complete = orders is not None
	orders = orders or set()
	requests = []
	if doc.doctype == rec.REQUEST:
		add_request(doc)
		requests.append(doc)
	elif doc.doctype in ("Supplier Quotation", "Material Request", sources.DOCTYPE):
		if doc.doctype == "Supplier Quotation":
			keys = frappe.get_all(
				"DLP Sourcing Quote",
				filters={"supplier_quotation": doc.name, "parenttype": rec.REQUEST},
				pluck="parent",
			)
		else:
			keys = frappe.get_all(
				rec.REQUEST,
				filters={
					"source_type": "OA" if doc.doctype == sources.DOCTYPE else doc.doctype,
					"source_name": doc.name,
				},
				pluck="name",
			)
		for key in set(keys):
			request = _related(rec.REQUEST, key)
			requests.append(request)
			if request:
				add_request(request)
				orders.update(_order_names(request))
	orders -= {None, ""}
	linked = ledger._linked_orders(orders)["orders"]
	for row in linked:
		name, facts = row["name"], row["receiving"]
		refs.add((PO, name))
		if source := _origin(name):
			add_request(source)
		refs.update((ACCEPTANCE, batch.name) for batch in facts["batches"])
		refs.update((PR, batch.receipt) for batch in facts["batches"] if batch.receipt)
		refs.update((PR, key) for key in facts["receipts"])
		refs.update((PI, inv["name"]) for inv in facts["invoices"])
		refs.update((PE, key) for key in facts["payments"])
	current = revision = None
	if view and complete and all(requests) and len(requests) <= 1:
		current = _current(doc, requests, orders, linked)
		if current and view in ("panel", "post"):
			revision = _revision(doc, requests, linked, current, lock=view == "post")
			if not revision:
				current = None
	return refs, current, revision


def _payload(comment):
	# Comment has site-wide readers. Bind the protected body and file IDs to one source and author.
	if not (comment.subject or "").startswith(PREFIX) or comment.comment_type != "Comment":
		denied()
	data = json.loads(decrypt(comment.subject[len(PREFIX) :]))
	if (
		data.get("ref") != [comment.reference_doctype, comment.reference_name, comment.owner, comment.name]
		or data.get("step") not in STAGES
	):
		denied()
	return data


def _serialize(comment):
	data = _payload(comment)
	return dict(
		id=comment.name,
		step=data["step"],
		kind=comment.reference_doctype,
		name=comment.reference_name,
		by=frappe.utils.get_fullname(comment.owner),
		at=str(comment.creation),
		files=data["files"],
		text=data["text"],
	)


@frappe.whitelist(methods=["GET"])
def discussion(kind: str, name: str, view: str = ""):
	doc = _anchor(kind, name)
	refs, current, revision = _context(doc, view)
	rows = frappe.get_all(
		"Comment",
		filters={
			"comment_type": "Comment",
			"subject": ["like", PREFIX + "%"],
			"reference_doctype": ["in", list({dt for dt, _ in refs})],
			"reference_name": ["in", list({key for _, key in refs})],
		},
		fields=[
			"name",
			"subject",
			"owner",
			"comment_type",
			"creation",
			"reference_doctype",
			"reference_name",
		],
		order_by="creation desc",
		limit=0,
	)
	# A link is not a grant. Recheck the same scope as for downloads, once per non-empty document.
	visible = {(doc.doctype, doc.name)}
	for ref in ({(row.reference_doctype, row.reference_name) for row in rows} & refs) - visible:
		if _related(*ref):
			visible.add(ref)
	rows = [row for row in rows if (row.reference_doctype, row.reference_name) in visible]
	if view == "summary":
		return dict(current=current, counts=dict(Counter(_payload(row)["step"] for row in rows)))
	entries = [_serialize(row) for row in rows]
	if view == "panel":
		return dict(current=current, entries=entries, revision=revision)
	return entries  # Older clients still read a flat list.


@frappe.whitelist(methods=["POST"])
def post(kind: str, name: str, step: str, text: str = "", revision: str = ""):
	doc = _anchor(kind, name)
	_, current, expected = _context(doc, "post")
	if step not in STAGES or step != current or not revision or revision != expected:
		message = (
			"Solo se puede comentar en la etapa actual. Actualiza el documento."
			if (frappe.local.lang or "").startswith("es")
			else "只能在当前节点评论，请刷新单据确认进度。"
		)
		frappe.throw(message, frappe.PermissionError)
	body = plain(text, limit=6000) or ""
	uploads = frappe.request.files.getlist("files")
	if not body and not uploads:
		frappe.throw(frappe._("Add a comment or attach a file."))
	files = []
	# Attaching to Comment would inherit Website Manager read access. Use private, owner-only
	# Files, referenced by ID exclusively through the protected message.
	for upload in uploads:
		content = upload.read()
		filename = (upload.filename or "").replace("\\", "/").split("/")[-1]
		if not content or not filename or any(ord(ch) < 32 for ch in filename):
			frappe.throw(frappe._("Invalid attachment."))
		try:
			file = frappe.get_doc(
				dict(doctype="File", file_name=filename, content=content, is_private=1)
			).insert(ignore_permissions=True)
		except PdfReadError:
			frappe.throw(frappe._("Invalid PDF file."))
		files.append(dict(id=file.name, name=file.file_name))
	key = frappe.generate_hash(length=16)
	payload = dict(ref=[doc.doctype, doc.name, frappe.session.user, key], step=step, files=files, text=body)
	comment = frappe.get_doc(
		dict(
			doctype="Comment",
			comment_type="Comment",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			subject=PREFIX + encrypt(json.dumps(payload, ensure_ascii=False)),
			comment_by=frappe.utils.get_fullname(),
			comment_email=frappe.session.user,
			content="采购流程 · " + LABELS[step] + " · 评论与附件",
		)
	).insert(ignore_permissions=True, set_name=key)
	return _serialize(comment)


def _preview(content):
	for magic, mime in (
		(b"\x89PNG\r\n\x1a\n", "image/png"),
		(b"\xff\xd8\xff", "image/jpeg"),
		(b"GIF89a", "image/gif"),
		(b"GIF87a", "image/gif"),
	):
		if content.startswith(magic):
			return mime
	if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
		return "image/webp"


@frappe.whitelist(methods=["GET"])
def download(note: str, file_id: str):
	comment = frappe.get_doc("Comment", plain(note, required=True))
	_anchor(comment.reference_doctype, comment.reference_name)
	if not any(f["id"] == file_id for f in _payload(comment)["files"]):
		denied()
	file = frappe.get_doc("File", plain(file_id, required=True))
	if (
		not file.is_private
		or file.is_folder
		or file.attached_to_doctype
		or file.attached_to_name
		or file.is_remote_file
		or comment.owner != file.owner
	):
		denied()
	content = file.get_content(encodings=())
	mime = _preview(content)
	disposition = "inline" if mime else "attachment"
	frappe.local.response.update(
		type="download",
		filename=file.file_name,
		filecontent=content,
		content_type=mime or "application/octet-stream",
		display_content_as=disposition,
	)
	frappe.local.response_headers["Content-Disposition"] = (
		f"{disposition}; filename*=UTF-8''{quote(file.file_name, safe='')}"
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	frappe.local.response_headers["X-Content-Type-Options"] = "nosniff"


def _oa_state(ref, number):
	from . import procurement_oa_review as oa

	instance = ref.get("process_instance_id")
	if not instance or not ref.get("corp_id") or not number:
		return
	try:
		state = oa._batch(ref["corp_id"], [ref]).get(instance)
	except Exception:
		frappe.logger().warning("OA status unavailable for purchase %s", number)
		return
	if state and state["number"] == number:
		return state


def _original(order):
	"""A verified historic hyperlink is a pointer only. It never binds a PO or creates a decision."""
	if not order.terms or not payments.can_read_fields(PO, {"terms"}):
		return
	links = re.findall(
		r'href=["\x27](?:https://deeplinkerp\.com)?/desk/oa-purchase-request/([\w-]+)["\x27][^>]*>\s*(\d+)\s*</a>',
		order.terms,
		re.I,
	)
	if len(set(links)) != 1:
		return
	key, number = links[0]
	if not (doc := _related(sources.DOCTYPE, key)):
		return
	source = sources._json(doc.get(sources.SOURCE_FIELD))
	ref = source.get("oa_identity") or {}
	instance = ref.get("process_instance_id")
	if (
		not instance
		or not ref.get("corp_id")
		or source.get("business_id") != number
		or sources.contract.oa.application_id(ref) != doc.get(sources.SOURCE_ID_FIELD)
	):
		return
	result = dict(
		number=number,
		approval_url=sources.contract.dingtalk_approval_url(instance, identity=ref),
		deposit_note=bool(re.search("订金|定金|预付", frappe.utils.strip_html(order.terms))),
	)
	if state := _oa_state(ref, number):
		result.update(
			status=state["status"],
			result=state["result"],
			tasks=[
				dict(
					node=t["node_name"],
					person=frappe.db.get_value(
						"User", {"dingtalk_user_id": t["user_id"], "enabled": 1}, "full_name"
					)
					if t["user_id"]
					else None,
				)
				for t in state["active"]
			],
		)
	return result


def order_journey(order, facts):
	"""Separate ERP events, native documents and external status. Only pending BU tasks are actionable."""
	if not routes.scope_allows(order.company):
		return
	result = {}
	if source := _origin(order.name):
		if source.doctype == rec.REQUEST:
			state = json.loads(source.payload)
			flow = ledger.demand.progress(source, state)
			result["request"] = dict(
				name=source.name,
				purchase_type=ledger.worklist.request_type(source, state),
				service=bool(state.get("service")),
				approved=(state.get(ledger.demand.KEY) or {}).get("state") == "Approved",
				**{k: flow[k] for k in ("sent", "review", "selection", "award")},
			)
		else:
			result["maquila"] = source.name
	else:
		result["original"] = _original(order)
	if order.docstatus == 1:
		docs = dict(batches=facts["batches"])
		ledger._trace_documents(order, docs)
		docs.pop("batches")
		result.update(docs)
		units = acc._review_units()
		result["review"] = [b.name for b in facts["batches"] if b.status == "Pending" and b.unit in units]
	return result
