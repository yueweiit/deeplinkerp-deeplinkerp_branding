"""Apply confirmed spreadsheet rows to the same private requisition and native quotation drafts."""

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import now

from . import procurement_demand_approval as demand
from . import procurement_group_items as goods
from . import procurement_source_kind as kinds
from . import procurement_sourcing as api
from . import procurement_sourcing_read as read
from . import procurement_sourcing_record as rec
from . import procurement_sourcing_terms as terms
from .operations import _check
from .purchase_repost_boundary import procurement_entry
from .purchase_source_service import _native


def _normal(value):
	return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _match_id(doc, supplier, row):
	name = terms.plain(row.get("name"), required=True, limit=8000)
	spec = terms.plain(row.get("spec"), required=True, limit=8000)
	# The spreadsheet, unrelated lines and actual supplier wording never enter the purchasing payload.
	return hashlib.sha256(
		rec.encode(
			[
				doc.company,
				demand.subject(doc) or json.loads(doc.payload).get("unit"),
				supplier,
				_normal(name),
				_normal(spec),
			]
		).encode()
	).hexdigest()


@frappe.whitelist(methods=["POST"])
def find_matches(name: str, supplier: str, rows: list | str):
	doc, state = rec.load_request(name)
	projected = read.detail(doc, state)
	if "save_offer" not in projected["actions"] or not (doc.company or state.get("unit")):
		terms.denied()
	supplier = terms.plain(supplier, required=True)
	vendor = _native("Supplier", supplier)
	scope = read._Scope({doc.company})
	if vendor.disabled or vendor.name != supplier or not scope.allowed("Supplier", supplier):
		terms.denied()
	asked = [_match_id(doc, supplier, row) for row in terms.rows(rows)]
	# Return only codes already disclosed on this demand. History is scoped by service company too.
	usable = {
		(l["item_code"], l["uom"]) for l in projected["lines"] if l["item_code"] and l["qty"] and l["uom"]
	}
	history = frappe.get_all(
		rec.REQUEST,
		filters={"company": doc.company, "payload": ["like", '%"supplier_matches":%']},
		fields=["company", "group_request", "beneficiary_company", "source_type", "source_name", "payload"],
	)
	latest = {}
	wanted = set(asked)
	for record in scope.visible(history):
		if demand.subject(record) != demand.subject(doc):
			continue
		matches = json.loads(record.payload).get("supplier_matches", {})
		for key in matches.keys() & wanted:
			if key not in latest or latest[key]["at"] < matches[key]["at"]:
				latest[key] = matches[key]
	return [m["code"] if (m := latest.get(k)) and (m["code"], m["uom"]) in usable else None for k in asked]


def _split_offers(doc, state, line, values, active):
	offers, parts = [], []
	item = terms.item_terms(line)
	whole = frappe.get_cached_value("UOM", line["uom"], "must_be_whole_number")
	stock_whole = frappe.get_cached_value("UOM", item["stock_uom"], "must_be_whole_number")
	for part in terms.rows(values):
		if part.keys() != {"offer_id", "qty"}:
			terms.fail("Invalid sourcing rows.")
		offer_id = terms.plain(part["offer_id"], required=True)
		if offer_id not in active:
			terms.fail("The quotation changed. Refresh before replacing this price.")
		qty = terms.number(part["qty"], "qty", positive=True)
		stock_qty = Decimal(str(qty)) * Decimal(str(item["conversion_factor"]))
		_check(
			not ((whole and not qty.is_integer()) or (stock_whole and stock_qty % 1)),
			"该单位要求分配整数数量",
			"La unidad requiere cantidades enteras",
		)
		offers.append(api.checked_offer(doc, state, line, offer_id))
		parts.append({"offer_id": offer_id, "qty": qty})
	_check(
		len({o["supplier"] for o in offers}) == len(parts) >= 2,
		"拆分数量请选择至少两家不同的供应商",
		"Elige al menos dos proveedores distintos",
	)
	_check(
		sum(Decimal(str(p["qty"])) for p in parts) == Decimal(str(line["qty"])),
		"各供应商分配数量之和须等于本行采购数量",
		"La suma debe coincidir con la cantidad de compra de la línea",
	)
	return offers, parts


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def save_offers(
	name: str,
	currency: str,
	rows: list | str,
	demand_revision: str | None = None,
	selection_version: str | None = None,
	default_supplier: str | None = None,
	quote_version: str | None = None,
	valid_until: str | None = None,
	price_source: str | None = None,
	operation: str | None = None,
):
	doc, state = api._working(name, price_only=operation == "quote")
	projected = read.detail(doc, state)
	if not (doc.company or state.get("unit")) or "save_offer" not in projected["actions"]:
		terms.denied()
	assign = selection_version is not None
	matrix = quote_version is not None
	if matrix and (assign or str(doc.modified) != quote_version):
		terms.fail("The quotation changed. Refresh before replacing this price.")
	if price_source and not matrix:
		terms.denied()
	if matrix and demand_revision != (projected["demand_approval"] or {}).get("revision"):
		terms.fail("The demand has changed. Open its current revision before quoting.")
	# Already open, older forms omit operation. New forms never mix a price write with an award.
	if operation is not None and (not matrix or operation not in ("quote", "select")):
		terms.fail("Invalid sourcing rows.")
	if assign:
		if state.get("service") or str(doc.modified) != selection_version:
			terms.fail("The quotation changed. Refresh before replacing this price.")
		default_supplier = terms.plain(default_supplier)
	lines = {line["key"]: line for line in state["lines"]}
	inactive = {o["id"] for o in projected["inactive_offers"]}
	active = {o["id"] for o in projected["offers"]}
	references = {}
	seen, changes, replaced, confirmed = set(), [], [], {}
	choices, splits, inherited = {}, {}, []
	currencies, suppliers = set(), set()
	for row in terms.rows(rows):
		key = terms.plain(row.get("key"), required=True)
		line = lines.get(key)
		if not line or not line["item_code"] or not line["uom"] or not line["qty"]:
			terms.fail("Confirm the material, quantity and unit before quoting.")
		pick = assign or (matrix and row.get("selected") is True)
		if "splits" in row:
			if (
				operation != "select"
				or not pick
				or key in choices
				or row.keys() != {"key", "selected", "splits"}
				or state.get("service")
				or doc.get("ding_stage")
				or "select_offer" not in projected["actions"]
			):
				terms.fail("Invalid sourcing rows.")
			choices[key], splits[key] = _split_offers(doc, state, line, row["splits"], active)
			continue
		if operation == "quote" and (pick or row.get("offer_id")):
			terms.fail("Invalid sourcing rows.")
		if operation == "select" and (
			not pick or not row.get("offer_id") or row.keys() - {"key", "offer_id", "selected", "use_default"}
		):
			terms.fail("Invalid sourcing rows.")
		if pick and key in choices:
			terms.fail("Select only one supplier per line.")
		if matrix and row.get("offer_id"):
			# Selecting an existing cell never rewrites its price, terms or provenance.
			offer_id = terms.plain(row["offer_id"], required=True)
			if not pick or offer_id not in active:
				terms.fail("The quotation changed. Refresh before replacing this price.")
			choices[key] = [api.checked_offer(doc, state, line, offer_id)]
			if operation == "select" and row.get("use_default") is True:
				inherited.append(offer_id)
			continue
		unit = (terms.plain(row.get("currency")) or currency) if assign or matrix else currency
		if unit not in currencies and _native("Currency", unit).name != unit:
			terms.fail("Choose the currency from the list.")
		currencies.add(unit)
		specific = terms.plain(row.get("supplier"))
		expires = row.get("valid_until", valid_until) if matrix else valid_until
		values = terms.offer_terms(
			specific or (default_supplier if assign else None),
			unit,
			row.get("rate"),
			valid_until=None if assign else expires,
		)
		source = terms.plain(row.get("price_source") or price_source) if matrix else None
		if source:
			from .supplier_quote import reference_prices

			if source not in references:
				references[source] = reference_prices(projected, source, lock=True)
			reference = references[source]
			price = reference["prices"].get(key)
			if (
				not price
				or price["rate"] != values["rate"]
				or any(reference[k] != values[k] for k in ("supplier", "currency", "valid_until"))
			):
				terms.fail("The native supplier quotation does not match the selected terms.")
			values.update(
				price_source=reference["name"],
				price_source_item=price["item"],
				price_source_version=reference["version"],
			)
		if round(values["rate"], projected["quote_precision"]) != values["rate"]:
			terms.fail("The unit price exceeds the precision of the supplier quotation.")
		supplier = values["supplier"]
		cell = (key, supplier, unit if matrix else None)
		if cell in seen or (supplier not in suppliers and _native("Supplier", supplier).name != supplier):
			terms.fail("Use one price per material line and supplier.")
		suppliers.add(supplier)
		seen.add(cell)
		if matrix and any(
			not old.get("superseded")
			and old["id"] not in inactive
			and (old["line_key"], old["supplier"], old["currency"]) == (key, supplier, unit)
			for old in state["offers"]
		):
			# This is an entry form. Existing conditions must be revised explicitly on the demand.
			terms.fail("The quotation changed. Refresh before replacing this price.")
		offer, old_ids = api._record_offer(
			doc,
			state,
			key,
			demand_revision,
			values,
			batch=True,
			expected_id=row.get("previous"),
			inactive=inactive,
		)
		if old_ids is not None:
			changes.append(offer)
			replaced.extend(old_ids)
		if pick:
			choices[key] = [offer]
		if assign:
			if not specific:
				inherited.append(offer["id"])
			continue
		if row.get("remember") is True:
			match = _match_id(doc, supplier, row)
			if match in confirmed and confirmed[match]["code"] != line["item_code"]:
				terms.fail(
					"One supplier description cannot identify two item codes. Clear the conflicting match."
				)
			confirmed[match] = {"code": line["item_code"], "uom": line["uom"]}
	if choices:
		complete = choices.keys() == lines.keys()
		if (assign or operation == "select") and not complete:
			terms.fail("Select an offer for every line.")
		selected = [offer for key in lines for offer in choices.get(key, [])]
		ids = [o["id"] for o in selected]
		plan = {"ids": ids, "default_ids": inherited} if complete and not state.get("service") else None
		changed = bool(plan and plan != state.get("supplier_plan"))
		for key, group in choices.items():
			offer = group[0]
			line = lines[key]
			reason = line.get("selection_reason") if line["selected_offer"] == offer["id"] else None
			changed |= api._choose(doc, state, line, offer, reason, splits.get(key))
		if changes or changed:
			if plan:
				state["supplier_plan"] = plan
			recorded = selected + [o for o in changes if o["id"] not in ids]
			rec.persist_user_terms(
				doc,
				state,
				"assign_suppliers",
				offers=recorded,
				selected=ids,
				replaces=replaced,
				**({"splits": splits} if splits else {}),
			)
		return read.detail(doc, state)
	memories = state.get("supplier_matches", {})
	updates = {
		k: v for k, v in confirmed.items() if any(memories.get(k, {}).get(f) != x for f, x in v.items())
	}
	if changes or updates:
		if updates:
			state.setdefault("supplier_matches", {}).update(
				{k: dict(v, at=now(), by=frappe.session.user) for k, v in updates.items()}
			)
		rec.persist_user_terms(
			doc, state, "save_offer", offers=changes, replaces=replaced, matches=list(updates)
		)
	return read.detail(doc, state)


PIECES = {_normal(unit) for unit in terms.SERVICE_COUNT_UNITS} | {"pzs"}


def _kind(line):
	if line.get("goods_type") == "Mould":
		return "Mould"
	code = (line.get("source") or {}).get("item_code") or ""
	if re.search(r"模具|\bmolde[s]?\b|\bmou?lds?\b", line.get("item_name") or "", re.I) or re.match(
		r"^M[A-Z]{2}\d", code, re.I
	):
		return "Mould"
	return "Material"


def _unit(value, conversions=None):
	# Preserve the original OA unit separately, and show any ERP spelling change before confirmation.
	piece = _normal(value) in PIECES
	if conversions:
		for unit in conversions:
			if _normal(unit) == _normal(value):
				return unit
		equivalent = [
			u for u, factor in conversions.items() if piece and _normal(u) in PIECES and factor == 1
		]
		return equivalent[0] if len(equivalent) == 1 else None
	return frappe.db.exists("UOM", {"name": value, "enabled": 1}) or (
		frappe.db.exists("UOM", {"name": "个：pieza", "enabled": 1}) if piece else None
	)


def _compact(value):
	return "".join(_normal(value).split())


def _identity(line):
	return _compact(line["item_name"]), _compact(line["specification"])


def _compact_name(item):
	from pypika import CustomFunction

	replace = CustomFunction("REPLACE", ["field", "search", "value"])
	return replace(replace(item.item_name, " ", ""), "　", "")


def _item_spec(row):
	# Item.description is the fallback field used by apply_code for long or legacy specifications.
	spec = row.get("custom_specifications")
	if not spec and row.get("description") and _compact(row.description) != _compact(row.item_name):
		spec = row.description
	return spec or ""


def _group_identities(lines):
	"""Only an existence check may cross Item permission boundaries. Never expose restricted codes."""
	item = frappe.qb.DocType("Item")
	names = {
		_compact(l["item_name"])
		for l in lines
		if l["item_name"] and not l["item_code"] and _kind(l) == "Material"
	}
	if not names:
		return set()
	fields = [item.item_name, item.description]
	spec = frappe.get_meta("Item").has_field("custom_specifications")
	if spec:
		fields.append(item.custom_specifications)
	compact_name = _compact_name(item)
	# One global master holds all subsidiaries. Sub-company defaults do not make an item unique.
	rows = frappe.qb.from_(item).select(*fields).where(compact_name.isin(sorted(names))).run(as_dict=True)
	return {(_compact(r.item_name), _compact(_item_spec(r))) for r in rows}


# A catalogue line may combine the material, model and colour in the name or split them across fields.
_COLOURS = {
	"negro": "黑色",
	"blanco": "白色",
	"rojo": "红色",
	"rosa": "粉色",
	"azul": "蓝色",
	"azulmarino": "藏蓝色",
	"verde": "绿色",
	"amarillo": "黄色",
}
# Confirmed for this silicone case family only. Do not merge these shades in other catalogues.
_CASE_GROUP = "nfl4030"
_CASE_COLOURS = {"蓝色": "藏蓝色", "浅粉色": "粉色", "酒红色": "红色"}


def _variant(name, spec, group=""):
	name, spec = _compact(name), _compact(spec)
	if not name:
		return None
	joined = name + ("-" + spec if spec else "")
	case = re.fullmatch(
		r"(硅胶耳机保护套|硅胶耳机壳|耳机壳保护套|apple)?-?(airpods(?:pro)?\d+(?:/(?:pro)?\d+)*)-*(.*)",
		joined,
	)
	if case and (case[1] not in (None, "apple") or "fundadesiliconaparaairpods" in _compact(group)):
		# Keep Pro, generation ranges and thickness distinct. Headphones and accessories are not cases.
		colour = case[3]
		if "/" in colour:
			zh, es = colour.split("/", 1)
			if _COLOURS.get(es) == zh:
				colour = zh
		return ("case", case[2], _COLOURS.get(colour, colour))
	# Keep the delimiter to avoid confusing model 12 + 3 with model 1 + 23.
	joined = re.sub(r"(?<=\d)×(?=\d)", "x", joined)
	head, sep, tail = joined.rpartition("-")
	return ("material", head, _COLOURS.get(tail, tail)) if sep else None


def _material_key(line):
	# Only learn fully described, uncoded goods. A mould number belongs to a specific application.
	name, spec, unit = (_normal(line.get(field)) for field in ("item_name", "specification", "uom"))
	if (
		_kind(line) != "Material"
		or not unit
		or kinds.placeholder_item_code(name)
		or kinds.placeholder_item_code(spec)
		or not kinds.placeholder_item_code((line.get("source") or {}).get("item_code"))
	):
		return None
	return hashlib.sha256(rec.encode([name, spec, "pcs" if unit in PIECES else unit]).encode()).hexdigest()


def remember_material(state, line):
	if identity := _material_key(line):
		state.setdefault("material_matches", []).append(
			{
				"identity": identity,
				"code": line["item_code"],
				"key": line["key"],
				"by": frappe.session.user,
				"item_name": line["item_name"],
				"specification": line["specification"],
				"uom": line["uom"],
			}
		)


def _managed_matches(identities=None):
	"""Project catalogue mappings only. Keep the backing requisitions and operators private."""
	rec.require_buyer()
	marker = (
		f'%"{next(iter(identities))}"%' if identities and len(identities) == 1 else '%"material_matches":%'
	)
	docs = frappe.get_all(
		rec.REQUEST,
		filters={"payload": ["like", marker]},
		fields=[
			"name",
			"company",
			"beneficiary_company",
			"group_request",
			"source_type",
			"source_name",
			"eligible",
			"payload",
		],
		order_by="name",
	)
	scope = read._Scope({doc.company for doc in docs if doc.company})
	if not {"item_name", "item_code", "description", "uom"} <= scope.fields(read.PO + " Item", read.PO):
		terms.denied()
	visible = [(doc, json.loads(doc.payload)) for doc in scope.visible(docs)]
	codes = {
		m["code"]
		for _, state in visible
		for m in state.get("material_matches", [])
		if scope.allowed("Item", m["code"])
	}
	items = read._documents("Item", codes)
	groups = {}
	write, manager = rec.can_write(), rec.is_manager() or frappe.session.user == "Administrator"
	for doc, state in visible:
		can_change = write and (manager or not doc.eligible or rec.can_quote(doc, state))
		lines = {line["key"]: line for line in state["lines"]}
		for index, entry in enumerate(state.get("material_matches", [])):
			if identities and entry["identity"] not in identities:
				continue
			item = items.get(entry["code"])
			# Older entries refer to the line. Never relabel them from a revised specification.
			line = entry if "item_name" in entry else lines.get(entry["key"])
			if (
				not item
				or not line
				or _material_key(line) != entry["identity"]
				or not scope.allowed("UOM", line["uom"])
			):
				continue
			group = groups.setdefault(
				(entry["identity"], entry["code"]),
				{
					"item_name": line["item_name"],
					"specification": line["specification"],
					"uom": line["uom"],
					"code": entry["code"],
					"label": item.item_name if "item_name" in scope.fields("Item") else None,
					"count": 0,
					"companies": set(),
					"refs": [],
					"disabled": bool(item.disabled or not item.is_purchase_item),
				},
			)
			group["count"] += 1
			group["companies"].add(demand.subject(doc))
			if can_change and (manager or entry.get("by") == frappe.session.user):
				group["refs"].append((doc.name, index, entry))
	choices = defaultdict(set)
	for (identity, code), group in groups.items():
		if not group["disabled"]:
			choices[identity].add(code)
	for (identity, _), group in groups.items():
		group["conflict"] = len(choices[identity]) > 1
		refs = group.pop("refs")
		group["companies"] = sorted(value for value in group["companies"] if value)
		group["editable"] = len(refs)
		group["token"] = hashlib.sha256(rec.encode(refs).encode()).hexdigest() if refs else None
		yield identity, group, refs


@frappe.whitelist(methods=["GET"])
def list_material_matches():
	return [group for _, group, _ in _managed_matches()]


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def change_material_match(token: str, action: str, new_code: str | None = None):
	token = terms.plain(token, required=True)
	if not rec.can_write() or action not in ("replace", "forget"):
		terms.denied()
	match = next(((g, refs) for _, g, refs in _managed_matches() if g["token"] == token), None)
	if not match:
		terms.denied()
	group, refs = match
	code = None
	if action == "replace":
		code = terms.plain(new_code, required=True)
		_replacement_unit(group, refs, code)
	_update_matches(refs, code)
	return {"changed": len(refs)}


def _replacement_unit(group, refs, code):
	if code == group["code"]:
		terms.fail("Choose a different material code.")
	# Resolve with the same permissions, goods type and unit conversion rules as filling a line.
	units = {group["uom"], *(entry.get("uom", group["uom"]) for _, _, entry in refs)}
	lines = [dict(group, key=unit, uom=unit, item_code=None) for unit in units]
	catalogue = _catalogue(lines, {unit: code for unit in units})
	resolved = {}
	for unit in units:
		candidate = next((m for m in catalogue[unit] if m["code"] == code and m["compatible"]), None)
		if not candidate:
			terms.fail("Choose an available matching material and unit.")
		goods.validate_goods({"item_code": code, "uom": candidate["unit"], "goods_type": "Material"})
		resolved[unit] = candidate["unit"]
	return resolved[group["uom"]]


def _update_matches(refs, code, current=None, current_state=None):
	by_request = defaultdict(dict)
	for name, index, entry in refs:
		by_request[name][index] = entry
	for name, changes in by_request.items():
		if name == current:
			state = current_state
		else:
			doc = rec.request_doc(name, lock=True)
			if not rec.visible(doc):
				terms.denied()
			state = json.loads(doc.payload)
		entries = state.get("material_matches", [])
		if any(i >= len(entries) or entries[i] != old for i, old in changes.items()):
			terms.fail("The matching material changed. Review the suggested code again.")
		for index in sorted(changes, reverse=True):
			if code is None:
				entries.pop(index)
			else:
				entries[index] = dict(
					entries[index], code=code, updated_by=frappe.session.user, updated_at=now()
				)
		if not entries:
			state.pop("material_matches", None)
		if name == current:
			continue  # Save this request once, with its corrected line and approval revision.
		previous = next(iter(changes.values()))
		rec.persist(
			doc,
			state,
			"manage_material_match",
			previous=previous["code"],
			replacement=code,
			identity=previous["identity"],
			keys=[m["key"] for m in changes.values()],
		)


def _corrections(doc, state, view, requested):
	"""Read one permission-filtered memory snapshot for every line being replaced."""
	previous = {
		terms.plain(r.get("key"), required=True): terms.plain(r["previous"], required=True)
		for r in requested
		if r.get("previous")
	}
	if not previous:
		return {}
	visible = {line["key"]: line for line in view["lines"]}
	for key, code in previous.items():
		if not visible.get(key, {}).get("can_recode"):
			terms.denied()
		if visible[key]["item_code"] != code:
			terms.fail("The purchase demand has changed. Open it again before confirming items.")
	identities = {l["key"]: _material_key(l) for l in state["lines"] if l["key"] in previous}
	wanted = set(identities.values()) - {None}
	memory = defaultdict(list)
	if wanted:
		for identity, group, refs in _managed_matches(wanted):
			memory[identity].append((group, refs))
	result = {}
	for key, identity in identities.items():
		refs, remaining, separate = [], False, set()
		for group, records in memory[identity]:
			if group["code"] == previous[key]:
				refs.extend(records)
				remaining = group["count"] > len(records)
			else:
				# The manager may have corrected this line's memory separately from the order.
				for ref in records:
					if ref[0] == doc.name and ref[2]["key"] == key:
						refs.append(ref)
						separate.add(group["code"])
		version = [doc.name, str(doc.modified), view["demand_approval"]["revision"], key, previous[key], refs]
		result[key] = (
			refs,
			{
				"can_remember": bool(identity),
				"count": len(refs),
				"remaining": remaining,
				"saved_codes": sorted(separate),
				"has_quotes": any(not o.get("superseded") for o in state["offers"]),
				"token": hashlib.sha256(rec.encode(version).encode()).hexdigest(),
			},
		)
	return result


@frappe.whitelist(methods=["GET"])
def preview_material_correction(name: str, line_key: str, revision: str, previous: str):
	doc, state = rec.load_request(name, quote=True)
	rec.require_write_scope(doc, state)
	view = read.detail(doc, state)
	impact = _corrections(
		doc, state, view, [{"key": line_key, "previous": terms.plain(previous, required=True)}]
	)
	if view["demand_approval"]["revision"] != revision:
		terms.fail("The purchase demand has changed. Open it again before confirming items.")
	return impact[line_key][1]


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def correct_material_code(name: str, line_key: str, revision: str, previous: str, new_code: str, token: str):
	# Already-open Desk pages send a single replacement without the batch preview fields.
	row = dict(
		key=line_key,
		previous=terms.plain(previous, required=True),
		code=new_code,
		token=token,
		mode="existing",
		confirmed=True,
	)
	return _confirm_codes(name, [row], revision, single=True)


def _material_history(lines):
	# Shared catalogue only. Keep company, requester, prices and other requisition data private.
	keys = {l["key"]: k for l in lines if not l["item_code"] and (k := _material_key(l))}
	if not keys:
		return {}
	history = defaultdict(set)
	for identity, code in frappe.db.sql(
		"""
		SELECT DISTINCT m.fingerprint, m.item_code
		FROM `tabDLP Sourcing Request` r
		JOIN JSON_TABLE(r.payload, '$.material_matches[*]' COLUMNS (
			fingerprint CHAR(64) PATH '$.identity', item_code VARCHAR(140) PATH '$.code'
		)) m ON m.fingerprint IN %(keys)s
		WHERE r.payload LIKE %(marker)s
	""",
		{"keys": tuple(set(keys.values())), "marker": '%"material_matches":%'},
	):
		history[identity].add(code)
	return {key: history[k] for key, k in keys.items()}


def material_defaults(line):
	"""Use the same history and catalogue checks in single-line confirmation."""
	history = _material_history([line])
	if not history:
		return None
	if not history[line["key"]]:
		return []
	matches = _catalogue([line], {}, history=history)[line["key"]]
	return [m["code"] for m in matches if m.get("remembered")]


def _match_code(line, matches, known):
	previous = [m["code"] for m in matches if m.get("remembered")]
	if previous:
		return previous[0] if len(previous) == 1 else None
	original = (line.get("source") or {}).get("item_code")
	request = None if kinds.placeholder_item_code(original) else _normal(original)
	exact = [m for m in matches if m["exact"] and (not request or _normal(m["code"]) == request)]
	if len(exact) == 1 and (request or line["specification"] or len(matches) == 1):
		return exact[0]["code"]
	if exact or known or request or not line["specification"]:
		return None
	qualified = [m["code"] for m in matches if m.get("variant") and m["compatible"]]
	if not qualified:
		qualified = [m["code"] for m in matches if m.get("case_shade") and m["compatible"]]
	return qualified[0] if len(qualified) == 1 else None


def _keywords(line):
	# Model and noun fragments are hints only. No fuzzy hit is considered an exact identity.
	name, spec = _identity(line)
	words = re.findall(r"[\u3400-\u9fff]{2,}|[a-z]{3,}", name)
	model = re.match("airpods|[a-z]{3,}", spec)
	return {w[:4] if not w.isascii() else w[:10] for w in words[:2] + ([model[0]] if model else [])}


def _related_items(lines, fields):
	from pypika import Criterion

	terms = {word for line in lines for word in _keywords(line)}
	if not terms:
		return []
	item = frappe.qb.DocType("Item")
	return (
		goods._catalogue_query("Material", fields)
		.where(Criterion.any([_compact_name(item).like("%" + word + "%") for word in sorted(terms)[:36]]))
		.orderby(item.name)
		.limit(400)
		.run(as_dict=True)
	)


def _similarity(line, row, words):
	name, spec = _identity(line)
	candidate = _compact(row.item_name) + _compact(row.get("custom_specifications"))
	hits = sum(w in candidate for w in words)
	if not hits:
		return 0
	model = re.match(r"[a-z]+[0-9][a-z0-9/.-]*", spec)
	# Prefer the item itself over an accessory that only mentions the model in its description.
	return (
		hits * 2
		+ 4 * bool(model and model[0] in candidate)
		+ 3 * candidate.startswith(name[:4])
		+ int(name in candidate)
	)


def _catalogue(lines, pasted, *, suggest=False, history=None):
	history = history or {}
	result = defaultdict(list)
	fields = ["name", "item_name", "stock_uom", "description", "item_group"]
	if frappe.get_meta("Item").has_field("custom_specifications"):
		fields.append("custom_specifications")
	item = frappe.qb.DocType("Item")
	for kind in ("Material", "Mould"):
		requested = [line for line in lines if _kind(line) == kind and not line["item_code"]]
		if not requested:
			continue
		names = {l["item_name"] for l in requested if l["item_name"]}
		codes = {pasted.get(l["key"]) or (l.get("source") or {}).get("item_code") for l in requested}
		for line in requested:
			codes.update(history.get(line["key"], ()))
		condition = item.name.isin([v for v in codes if v] or [""]) | _compact_name(item).isin(
			[_compact(n) for n in names] or [""]
		)
		items = goods._catalogue_query(kind, fields).where(condition).orderby(item.name).run(as_dict=True)
		variants = {}
		if suggest and kind == "Material":
			extra = _related_items(requested, fields)
			items = list({r.name: r for r in [*items, *extra]}.values())
			# Truncated search results cannot establish uniqueness.
			if len(extra) < 400:
				variants = {r.name: _variant(r.item_name, _item_spec(r), r.item_group) for r in items}
		if not items:
			continue
		conversions = {r.name: {r.stock_uom: 1} for r in items}
		for u in frappe.get_all(
			"UOM Conversion Detail",
			filters={"parenttype": "Item", "parent": ["in", list(conversions)]},
			fields=["parent", "uom", "conversion_factor"],
		):
			if u.conversion_factor:
				conversions[u.parent][u.uom] = u.conversion_factor
		for line in requested:
			key = line["key"]
			original = (line.get("source") or {}).get("item_code")
			previous = history.get(key, ())
			direct = {_normal(pasted.get(key)), _normal(original)}
			words = _keywords(line) if suggest and kind == "Material" else set()
			variant = _variant(line["item_name"], line["specification"]) if variants else None
			related = []
			for row in items:
				if kind == "Mould" and row.name != original:
					continue
				spec = row.get("custom_specifications") or ""
				same = (_compact(row.item_name), _compact(_item_spec(row))) == _identity(line)
				other = variants.get(row.name)
				equivalent = bool(variant and variant[-1] and variant == other)
				priority = same or equivalent or row.name in previous or _normal(row.name) in direct
				close = False
				if variant and variant[0] == "case" and other and other[:2] == variant[:2]:
					close = (
						_normal(row.item_group).split(" ", 1)[0] == _CASE_GROUP
						and _CASE_COLOURS.get(variant[2]) == other[2]
					)
					priority = priority or close
					rank = 1
				elif not priority and variant and variant[0] == "case":
					continue
				else:
					rank = 0 if priority else _similarity(line, row, words)
				if not priority and not rank and _normal(row.item_name) != _normal(line["item_name"]):
					continue
				unit = _unit(line["uom"], conversions[row.name])
				match = {
					"code": row.name,
					"name": row.item_name,
					"spec": spec,
					"unit": unit or row.stock_uom,
					"compatible": bool(unit),
					"same": same,
					"exact": bool(unit and same),
				}
				if unit and row.name in previous:
					match["remembered"] = True
				if equivalent:
					match["variant"] = True
				elif close:
					match["case_shade"] = True
				if priority:
					result[key].append(match)
				else:
					related.append((rank, match))
			result[key].extend(m for _, m in sorted(related, key=lambda pair: -pair[0])[:12])
	return result


@frappe.whitelist(methods=["POST"])
def preview_codes(name: str, pasted: list | str | None = None):
	rows = terms.rows(pasted or [], empty=True)
	if any(r.get("previous") for r in rows):
		doc, state = rec.load_request(name, quote=True)
		rec.require_write_scope(doc, state)
		view = read.detail(doc, state)
		changes = _corrections(doc, state, view, rows)
		return code_preview(view, rows, changes)
	return code_preview(api.get_request(name), rows)


def _creation_rule(line, matches, known):
	"""An inferred match needs an explicit override. Identical master data needs a distinct spec."""
	if (
		_kind(line) != "Material"
		or not line["item_name"]
		or line["item_code"]
		or not line["uom"]
		or not kinds.placeholder_item_code((line.get("source") or {}).get("item_code"))
	):
		return None
	exact = _identity(line) in known
	suggestions = sorted(
		(m["code"], bool(m.get("remembered")))
		for m in matches
		if m["same"] or m.get("variant") or m.get("case_shade") or m.get("remembered")
	)
	if exact and not any(m["same"] for m in matches):
		return None  # No access to the matching master, or it is disabled.
	if not suggestions:
		return ""
	return hashlib.sha256(rec.encode([line["key"], _identity(line), exact, suggestions]).encode()).hexdigest()


def _new_material(line, row):
	extra = terms.plain(row.get("extra_spec"))
	if not extra:
		return line
	spec = " / ".join(value for value in (line["specification"], extra) if value)
	return dict(line, specification=terms.plain(spec, required=True))


def code_preview(view, pasted=None, changes=None):
	changes = changes or {}
	if not changes and not {"confirm_item", "correct_request", "continue_purchase"}.intersection(
		view["actions"]
	):
		terms.denied()
	choices = {terms.plain(r.get("key"), required=True): r for r in pasted or []}
	entries = {key: terms.plain(r["code"], required=True) for key, r in choices.items() if r.get("code")}
	lines = [
		dict(l, item_code=None)
		if l["key"] in changes
		else dict(l, specification=l.get("display_specification") or l["specification"])
		for l in view["lines"]
	]
	history = _material_history(lines)
	catalogue = _catalogue(lines, entries, suggest=True, history=history)
	known = _group_identities(lines)
	result, units, new_lines = [], {}, {}
	for line in lines:
		key = line["key"]
		matches = catalogue[key]
		registered = _identity(line) in known
		code = line["item_code"] or _match_code(line, matches, registered)
		rule = _creation_rule(line, matches, known)
		unit = None
		if rule is not None:
			if line["uom"] not in units:
				units[line["uom"]] = _unit(line["uom"])
			unit = units[line["uom"]]
		row = {
			"key": key,
			"code": code,
			"matches": matches,
			"unit": unit,
			"can_create": bool(unit and not rule),
			"can_remember": key in history,
			"kind": _kind(line),
			"known": registered or bool(rule),
			"needs_detail": registered,
			"can_override": bool(unit and rule),
		}
		if key in changes:
			row["impact"] = changes[key][1]
		choice = choices.get(key, {})
		if unit and choice.get("generate") is True:
			target = _new_material(line, choice)
			if not registered or target is not line:
				new_lines[key] = target
				if rule:
					row["override"] = rule
		result.append(row)
	generate = any(r["unit"] for r in result)
	groups = (
		frappe.get_list(
			"Item Group", filters={"is_group": 0, "name": ["like", "FL %"]}, pluck="name", limit_page_length=2
		)
		if generate and frappe.has_permission("Item Group", "read", throw=False)
		else []
	)
	first = goods._next_number() if generate else None
	planned = {}
	if any(r.get("extra_spec") for r in choices.values()):
		known.update(_group_identities(new_lines.values()))
	for row in result:
		if row["key"] not in new_lines:
			continue
		target = new_lines[row["key"]]
		identity = _identity(target)
		if identity in known:
			row["duplicate"] = True
			continue
		if first + len(planned) > 999999 and identity not in planned:
			terms.fail("The six-digit FL series is exhausted.")
		code, unit = planned.setdefault(identity, (f"FL{first + len(planned):06d}", row["unit"]))
		if unit != row["unit"]:
			terms.fail("Check the purchase unit before confirming the item.")
		row.update(proposed=code, new_spec=target["specification"])
	return {
		"lines": result,
		"next_number": first,
		"default_group": groups[0] if len(groups) == 1 else None,
		"revision": (view["demand_approval"] or {}).get("revision") or view["source_version"],
	}


def apply_codes(doc, state, rows, *, corrections=None, single=False):
	"""Resolve first-time assignments and corrections together under the same request lock."""
	requested = terms.rows(rows) if corrections is None else rows
	corrections = corrections or {}
	selected = {terms.plain(r.get("key"), required=True): r for r in requested}
	lines = [line for line in state["lines"] if line["key"] in selected]
	if len(lines) != len(requested):
		terms.fail("Choose each unconfirmed demand line once.")
	specs = read._source_specs([(doc, state)], read._Scope({doc.company})).get(doc.name, {})
	codes, targets = {}, {}
	for line in lines:
		key = line["key"]
		row = selected[key]
		codes[key] = terms.plain(row.get("code"), required=True)
		if key in corrections:
			if row.get("token") != corrections[key][1]["token"] or row.get("automatic"):
				terms.fail("The matching material changed. Review the suggested code again.")
			if line["item_code"] == codes[key]:
				terms.fail("Choose a different material code.")
			line["item_code"] = None  # Include this line in the same catalogue query as new assignments.
		elif line["item_code"] or row.get("previous"):
			terms.fail("Choose each unconfirmed demand line once.")
		else:
			line["specification"] = line["specification"] or specs.get(key)
		if not single and row.get("spec") != (line["specification"] or ""):
			terms.fail("Check the current specification before confirming the item.")
		line["goods_type"] = _kind(line)
		if row.get("mode") == "new":
			targets[key] = _new_material(line, row)
	check_group = bool(targets) or any(r.get("automatic") is True for r in requested)
	history = _material_history(lines) if check_group else {}
	catalogue = _catalogue(lines, codes, suggest=check_group, history=history)
	known = _group_identities(lines) if check_group else set()
	if any(r.get("extra_spec") for r in requested):
		known.update(_group_identities(targets.values()))
	changes, created, memories, replace_history = [], {}, {}, {}
	for line in lines:
		key = line["key"]
		row, code, matches = selected[key], codes[key], catalogue[key]
		mode = row.get("mode")
		if mode == "new":
			rule = _creation_rule(line, matches, known)
			target = targets[key]
			identity = _identity(target)
			if rule is None or identity in known or (row.get("override") or "") != rule:
				terms.fail("The matching material changed. Review the suggested code again.")
			group = _native("Item Group", terms.plain(row.get("item_group"), required=True))
			if group.is_group:
				terms.fail("Choose a leaf item group for new materials.")
			line["specification"] = target["specification"]
			unit = _unit(line["uom"])
			if identity in created:
				if (code, unit, group.name) != created[identity]:
					terms.fail("Use the same code for identical new materials.")
				mode = "existing"
			created[identity] = code, unit, group.name
		elif mode == "existing":
			match = next((m for m in matches if m["code"] == code and m["compatible"]), None)
			if row.get("automatic") is True:
				if code != _match_code(line, matches, _identity(line) in known):
					terms.fail("The matching material changed. Review the suggested code again.")
			elif not match or (not match["exact"] and row.get("confirmed") is not True):
				terms.fail("Choose an available matching material and unit.")
			unit = match["unit"]
		else:
			terms.fail("Use an existing code or explicitly confirm a new ordinary material.")
		if not unit or (not single and unit != row.get("unit")):
			terms.fail("Check the purchase unit before confirming the item.")
		line["uom"] = unit
		goods.apply_code(line, mode, code, row.get("item_group"))
		change = {"key": key, "item_code": code, "uom": unit, "mode": mode}
		if key in corrections:
			change["previous"] = row["previous"]
		if row.get("mode") == "new":
			change.update(item_group=group.name, specification=line["specification"])
		changes.append(change)
		manual = row.get("mode") == "existing" and row.get("automatic") is not True
		remember = key in corrections or (
			(manual or row.get("override")) and row.get("remember", True) is True
		)
		if remember and (identity := _material_key(line)):
			saved, refs, _ = memories.setdefault(identity, (line, [], change))
			if saved["item_code"] != code:
				terms.fail("Use the same code for identical new materials.")
			if row.get("extra_spec"):
				continue  # A more specific identity must not change what the old specification means.
			if key in corrections:
				refs.extend(corrections[key][0])
			elif row.get("mode") == "new" and history.get(key):
				replace_history[identity] = {m["code"] for m in matches if m.get("remembered")}
	kinds.require_goods(state["lines"])
	if replace_history:
		for identity, group, refs in _managed_matches(set(replace_history)):
			if group["code"] in replace_history[identity]:
				memories[identity][1].extend(refs)
	for line, refs, change in memories.values():
		if refs:
			if any(m.get("uom", line["uom"]) != line["uom"] for _, _, m in refs):
				_replacement_unit(dict(line, code=None), refs, line["item_code"])
			_update_matches(refs, line["item_code"], doc.name, state)
			change["updated_matches"] = len({(doc_name, i) for doc_name, i, _ in refs})
		else:
			remember_material(state, line)
	return changes


@frappe.whitelist(methods=["POST"])
@procurement_entry
@rec.atomic
def confirm_codes(name: str, rows: list | str, revision: str):
	return _confirm_codes(name, terms.rows(rows), revision)


def _confirm_codes(name, rows, revision, *, single=False):
	recode = any(r.get("previous") for r in rows)
	doc, state = rec.load_request(name, write=True, quote=recode)
	view = read.detail(doc, state)
	corrections = _corrections(doc, state, view, rows)
	assign = len(corrections) < len(rows)
	if (
		state.get("service")
		or doc.orders
		or doc.source_type == read.MR
		or not state.get(demand.KEY)
		or revision != state[demand.KEY]["revision"]
		or (
			assign
			and (
				doc.status not in ("Sourcing", "Rejected")
				or not {"confirm_item", "correct_request"}.intersection(view["actions"])
			)
		)
	):
		terms.fail("The purchase demand has changed. Open it again before confirming items.")
	rec.assert_current(doc, state)
	changes = apply_codes(doc, state, rows, corrections=corrections, single=single)
	demand.refresh_review(doc, state)
	state["participants"] = sorted({*state["participants"], frappe.session.user})
	action = "correct_material_code" if recode else "confirm_item"
	updated = sum(c.get("updated_matches", 0) for c in changes)
	rec.persist_user_terms(
		doc, state, action, changes=changes, updated_matches=updated, demand=state[demand.KEY]
	)
	return read.detail(doc, state)
