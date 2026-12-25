"""Read-only proof of a specific original. An approved expense is not proof of payment."""

import hashlib
import json
import re
from pathlib import Path

import frappe

from . import operating_expenses as expenses
from . import operating_oa_http as http
from . import operating_oa_source as oa
from . import procurement_sourcing_terms as terms
from . import purchase_source_contract as purchase

UNAVAILABLE = "No accessible approved DingTalk contract original was found."
CHANGED = "The selected original or its approval changed. Check the contract again."
UNASSIGNED = "Assign the legal company on the source before using its contract price."
# Reviewed originals in otherwise unassigned expense forms. This never changes finance access or postings.
PARTIES = json.loads(Path(__file__).with_name("contract_parties.json").read_text(encoding="utf-8"))
MAX_SIZE = 20 * 1024 * 1024


def _read_archive(folio):
	# Use the same corporate allow-list and primary database as the existing approval readers.
	_, corps = http.configuration()
	with expenses._oa_connection()._connection() as conn, conn.cursor() as cursor:
		cursor.execute("SET TRANSACTION READ ONLY")
		cursor.execute(
			"""
			SELECT corp_id, process_instance_id, process_code, business_id, status, result, finish_time
			FROM costing_read.approval_instances_v2
			WHERE business_id = %s AND corp_id = ANY(%s) AND deleted_at IS NULL LIMIT 2
		""",
			(folio, list(corps)),
		)
		rows = cursor.fetchall()
		if len(rows) != 1:
			terms.fail(UNAVAILABLE)
		row = rows[0]
		if row["status"] != "COMPLETED" or row["result"] != "agree" or not row["finish_time"]:
			terms.fail(UNAVAILABLE)
		cursor.execute(
			"""
			SELECT * FROM costing_read.attachment_archives_v2
			WHERE corp_id = %s AND process_instance_id = %s AND process_code = %s
			AND retired_at IS NULL AND content_quality = 'original' AND archive_status = 'archived'
		""",
			(row["corp_id"], row["process_instance_id"], row["process_code"]),
		)
		return row, cursor.fetchall()


def _scope(row, company, currency):
	"""Do not infer the legal entity from a department, attachment name or the buyer."""
	sid = oa.application_id(row)
	if row["process_code"] in purchase.PROCESS_CODES:
		from .procurement_services import _references
		from .procurement_sourcing_queue import HISTORY_PREFIX

		refs, _ = _references(company, name=HISTORY_PREFIX + sid[3:])
		if not any(r["folio"] == row["business_id"] and r["currency"] == currency for r in refs):
			terms.fail(UNAVAILABLE)
		return True, None

	if not frappe.db.exists(expenses.SOURCE, sid):
		terms.fail(UNAVAILABLE)
	doc = expenses._source(sid)
	raw = json.loads(doc.source_json)
	if (
		doc.source_system != "dingtalk-oa"
		or doc.approval_state != "eligible"
		or doc.currency != currency
		or (doc.company and doc.company != company)
		or raw.get("approval_no") != row["business_id"]
		or oa.application_id(raw["oa_identity"]) != sid
	):
		terms.fail(UNAVAILABLE)
	# Only a finance reader with access to the persisted attachment can inspect its live revision.
	return bool(doc.company), {a["source_id"]: a.get("version") for a in raw.get("attachments", [])}


def _originals(folio, company, currency):
	if not isinstance(folio, str) or not re.fullmatch(r"[0-9]{10,40}", folio):
		terms.fail(UNAVAILABLE)
	row, files = _read_archive(folio)
	mapped, visible = _scope(row, company, currency)
	party = PARTIES.get(folio)
	if party and (party["company"] != company or not frappe.db.exists("Company", company)):
		terms.fail(UNAVAILABLE)
	url = purchase.dingtalk_approval_url(row["process_instance_id"], identity=row)
	if not url:
		terms.fail(UNAVAILABLE)
	options = {}
	for file in files:
		name = file.get("file_name") or ""
		if not re.search(r"(合同|协议|contrato|convenio|contract|agreement).*\.pdf$", name, re.I):
			continue
		try:
			sha, size = oa.archive_integrity(file)
		except ValueError:
			continue
		if party and sha not in party["originals"]:
			continue
		if not 0 < size <= MAX_SIZE:
			continue
		# OA HTTP serializes byte counts as strings. The database driver returns integers.
		# Match only those two representations of the same authenticated manifest.
		records = oa.archive_attachments(row, [dict(file, actual_size=str(size))])
		if not records:
			continue
		record = records[0]
		version = record["version"]
		if visible is not None:
			legacy = oa.archive_attachments(row, [dict(file, actual_size=size)])[0]
			if visible.get(record["source_id"]) not in (version, legacy["version"]):
				continue
		origin = file.get("attachment_origin")
		if origin in ("form", "comment"):
			# A signed copy may be in a later comment. Keep that distinction in the award snapshot.
			options[version] = ({"filename": name, "version": version, "sha256": sha, "origin": origin}, file)
	if not options:
		terms.fail(UNAVAILABLE)
	return mapped or bool(party), url, options


def preview(folio, company, currency):
	mapped, url, options = _originals(folio, company, currency)
	party = PARTIES.get(folio) or {}
	return {
		"mapped": mapped,
		"company": company if mapped else None,
		"url": url,
		"party_role": party.get("role"),
		"party_page": party.get("page"),
		"files": [
			{"version": k, "filename": v["filename"], "origin": v["origin"]}
			for k, (v, _) in sorted(options.items())
		],
	}


def _content(manifest):
	from overseas_costing.services.import_service import _get_minio_archive_client

	return _get_minio_archive_client().download(manifest)[0]


def verify(folio, company, currency, version, *, read_content=False):
	if not isinstance(version, str):
		terms.fail(CHANGED)
	mapped, url, options = _originals(folio, company, currency)
	if not mapped:
		terms.fail(UNASSIGNED)
	if version not in options:
		terms.fail(CHANGED)
	proof, manifest = options[version]
	if read_content:
		content = _content(manifest)
		if (
			not content.startswith(b"%PDF-")
			or len(content) != int(manifest["actual_size"])
			or hashlib.sha256(content).hexdigest() != proof["sha256"]
		):
			terms.fail(CHANGED)
	return {**proof, "url": url}


@frappe.whitelist(methods=["GET"])
def originals(name: str, folio: str):
	from . import procurement_demand_approval as demand
	from . import procurement_sourcing_record as rec

	doc, state = rec.load_request(name)
	if not state.get("service") or not rec.can_write() or not frappe.has_permission("Contract", "read"):
		terms.denied()
	rec.require_write_scope(doc, state)
	demand.require_approved(doc, state)
	return preview(folio, doc.company, doc.currency)
