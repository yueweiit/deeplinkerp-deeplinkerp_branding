"""MyDHL Express production queries. No booking, dispatch, receipt or accounting writes."""

import json
import math
import re
import time
from decimal import Decimal, InvalidOperation

import frappe
import requests
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import getdate, now_datetime
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password

from . import logistics_dhl as dhl
from .logistics_history import parse_date

_FIELD = "mydhl_express"
_URL = "https://express.api.dhl.com/mydhlapi"
_RATE_ROLES = ("Logistics Manager", "Logistics User", "System Manager")
_REPORT = "logistics:dhl:express:run"


def _credentials():
	value = get_decrypted_password(*dhl._AUTH, fieldname=_FIELD, raise_exception=False)
	return json.loads(value) if value else None


def access():
	enabled = bool(_credentials())
	return {
		"mydhl": enabled,
		"rating": enabled and bool(set(frappe.get_roles()).intersection(_RATE_ROLES)),
		"declaration": enabled and _can_estimate(),
		"run": frappe.cache.get_value(_REPORT) if frappe.session.user == "Administrator" else None,
	}


@frappe.whitelist(methods=["POST"])
def configure(username: str = "", password: str = "", account: str = "", disable: int = 0):
	frappe.only_for("System Manager")
	if disable:
		remove_encrypted_password(*dhl._AUTH, fieldname=_FIELD)
		return
	username, account = username.strip(), account.strip()
	if (
		not re.fullmatch(r"[!-9;-~]+", username)
		or not re.fullmatch(r"[!-~]+", password)
		or password == "********"
	):
		frappe.throw(_("请填写 MyDHL 正式环境用户名和密码"))
	if not re.fullmatch("[0-9]{9}", account):
		frappe.throw(_("请填写 9 位 DHL 付款账号"))
	if dhl._credential():
		frappe.throw(_("请先停用旧版 DHL Unified 追踪"))
	set_encrypted_password(*dhl._AUTH, json.dumps([username, password, account]), fieldname=_FIELD)


def _request(credentials, *, numbers=None, payload=None, landed=False):
	username, password, _account = credentials
	try:
		options = dict(
			auth=(username, password),
			headers={"Accept": "application/json"},
			allow_redirects=False,
			timeout=(5, 18),
		)
		if numbers:
			params = {"shipmentTrackingNumber": numbers, "trackingView": "all-checkpoints"}
			res = requests.get(_URL + "/tracking", params=params, **options)
		else:
			res = requests.post(_URL + ("/landed-cost" if landed else "/rates"), json=payload, **options)
		if res.status_code != 200:
			return {}, res.status_code
		value = res.json()
		return (value, 200) if isinstance(value, dict) else ({}, 0)
	except (requests.RequestException, ValueError):
		return {}, 0


def _scan(shipment, updated):
	# MyDHL supplies checkpoints in travel order, with local times on both sides of the Pacific.
	events = []
	for event in shipment.get("events") or []:
		code = event.get("typeCode") or ""
		place = " / ".join(s["description"] for s in event.get("serviceArea") or [] if s.get("description"))
		events.append(
			{
				"type": code,
				"time": " ".join(value for value in [event.get("date"), event.get("time")] if value),
				"place": place,
				"text": "Delivered" if code == "OK" else event.get("description") or code,
			}
		)
	if not events:
		return None
	events.reverse()
	latest = events[0]
	pieces = str(shipment.get("numberOfPieces") or "")
	return {
		"provider": "MyDHL",
		"pieces": int(pieces) if re.fullmatch(r"[1-9]\d{0,5}", pieces) else None,
		"number": shipment["shipmentTrackingNumber"],
		"code": "delivered" if latest["type"] == "OK" else "transit",
		"returned": False,
		"latest": latest,
		"history": events[1:],
		"eta": shipment.get("estimatedDeliveryDate") or "",
		"updated": updated,
	}


def pickup(scan, today):
	# A label or an estimated departure is not evidence that DHL collected the parcel.
	events = [scan["latest"], *scan.get("history", [])]
	event = next((e for e in reversed(events) if e.get("type") == "PU"), {})
	day = parse_date((event.get("time") or "")[:10])
	return (day if day and day <= str(today) else None), event.get("place")


def _matches(data, number):
	return [s for s in data.get("shipments") or [] if s.get("shipmentTrackingNumber") == number]


def dispatch_preview(tracking):
	numbers = [n.strip().upper() for n in tracking.splitlines() if n.strip()]
	if (
		not 1 <= len(numbers) <= 10
		or len(set(numbers)) != len(numbers)
		or any(not re.fullmatch(r"(?=.*[0-9])[A-Z0-9-]{10,11}", n) for n in numbers)
	):
		return {"error": "invalid"}
	credentials = _credentials()
	if not credentials:
		return {"error": "disabled"}
	# A draft must not seed live tracking or consume the daily sync marker.
	token = dhl._key("dispatch:" + ",".join(sorted(numbers)))
	if cached := frappe.cache.get_value(token):
		return cached
	data, status = _request(credentials, numbers=numbers)
	if status != 200:
		return {"error": "missing" if status in (400, 404) else "unavailable"}
	today = getdate()
	departures, arrivals = set(), set()
	for number in numbers:
		matches = _matches(data, number)
		if len(matches) != 1:
			return {"error": "ambiguous" if matches else "missing"}
		shipment = matches[0]
		scan = _scan(shipment, None)
		departures.add(pickup(scan, today)[0] if scan else None)
		arrivals.add(parse_date((shipment.get("estimatedDeliveryDate") or "")[:10]))
	# Fill a field only when all guides agree. Never infer a whole shipment from one parcel.
	day = next(iter(departures)) if len(departures) == 1 else None
	eta = next(iter(arrivals)) if len(arrivals) == 1 else None
	conflict = len(departures) > 1 or len(arrivals) > 1
	if day and eta and eta < day:
		eta, conflict = None, True
	result = dict(date=day, handoff_on=day, eta=eta, conflict=conflict)
	if day and eta and not conflict:
		frappe.cache.set_value(token, result, expires_in_sec=120)
	return result


def _track(credentials, numbers, report):
	# A single unknown waybill can suppress the entire batch. Split only rejected batches.
	if report["calls"]:
		time.sleep(1)
	data, status = _request(credentials, numbers=numbers)
	report["calls"] += 1
	if status in (401, 403, 429):
		report["state"] = "limit" if status == 429 else "auth"
		return
	if status in (400, 404) and len(numbers) > 1:
		middle = len(numbers) // 2
		yield from _track(credentials, numbers[:middle], report)
		if report["state"] == "running":
			yield from _track(credentials, numbers[middle:], report)
		return
	for number in numbers:
		matches = _matches(data, number)
		scan = _scan(matches[0], report["time"]) if len(matches) == 1 else None
		error = {400: "invalid", 404: "missing"}.get(status, "unavailable")
		if status == 200 and not scan:
			error = "ambiguous" if len(matches) > 1 else "missing"
		yield number, scan or {"error": error, "updated": report["time"], "number": number}


def _targets(history):
	from .logistics_ledger import register

	day = getdate()
	targets = {}
	for row in register(view="combined", export=1)["rows"]:
		if row.get("stage") == "已作废" or row.get("archive"):
			continue
		if not history and (row["node"] in dhl._CLOSED or row.get("delivered_on") or row.get("signed_on")):
			continue
		for number in dhl._numbers(row, day):
			if number not in targets:
				targets[number] = dhl._key(number)
	return targets


def _store_scan(token, value):
	if value.get("error"):
		# Keep a good scan for this exact guide on a temporary failure.
		prior = frappe.cache.get_value(token)
		if prior and prior.get("latest"):
			value = dict(prior, stale=value["error"])
		frappe.cache.set_value(token, value, expires_in_sec=7 * dhl._DAY)
		return
	delivered = value["code"] == "delivered"
	if delivered:
		frappe.cache.set_value(token + ":done", True, expires_in_sec=91 * dhl._DAY)
	frappe.cache.set_value(token, value, expires_in_sec=(90 if delivered else 7) * dhl._DAY)


def refresh_waybill(row):
	numbers = list(dhl._numbers(row, getdate()))
	if len(numbers) != 1 or len(numbers[0]) not in (10, 11):
		return "manual"
	credentials = _credentials()
	if not credentials:
		return "disabled"
	report = dict(time=str(now_datetime())[:16], calls=0, state="running")
	for number, value in _track(credentials, numbers, report):
		_store_scan(dhl._key(number), value)
		return value.get("error") or "updated"
	return report["state"]


def daily(history=False):
	"""Run in the active web container, including closed ledger rows only on first reconciliation."""
	frappe.only_for("System Manager")
	credentials = _credentials()
	if not credentials:
		return {"state": "disabled"}
	day = str(getdate())
	report = dict(
		day=day,
		time=str(now_datetime())[:16],
		calls=0,
		state="running",
		total=0,
		updated=0,
		delivered=0,
		failed=0,
		skipped=0,
	)
	targets = _targets(history)
	report["total"] = len(targets)
	pending = []
	for number, token in targets.items():
		if frappe.cache.get_value(token + ":attempt") == day or (
			not history and frappe.cache.get_value(token + ":done")
		):
			report["skipped"] += 1
		else:
			pending.append(number)

	def record(number, value):
		token = targets[number]
		frappe.cache.set_value(token + ":attempt", day, expires_in_sec=dhl._DAY)
		_store_scan(token, value)
		if value.get("error"):
			report["failed"] += 1
			return
		report["updated"] += 1
		if value["code"] == "delivered":
			report["delivered"] += 1

	valid = []
	for number in pending:
		if len(number) in (10, 11):
			valid.append(number)
		else:
			record(number, {"number": number, "error": "invalid", "updated": report["time"]})
	for start in range(0, len(valid), 10):
		for number, value in _track(credentials, valid[start : start + 10], report):
			record(number, value)
		if report["state"] != "running":
			break
	else:
		report["state"] = "complete"
	report["time"] = str(now_datetime())[:16]
	frappe.cache.set_value(_REPORT, report, expires_in_sec=7 * dhl._DAY)
	return report


def _positive(value):
	number = float(value)
	if not math.isfinite(number) or number <= 0:
		raise ValueError
	return number


def _rate_body(values, account, *, optional=False):
	try:
		date = getdate(values["date"]) if values["date"] else None
		if not date or date < getdate():
			raise ValueError
		sender, recipient = values["origin"].strip(), values["destination"].strip()
		origin, destination = values["origin_zip"].strip(), values["destination_zip"].strip()
		if not (
			0 < len(sender) <= 45
			and 0 < len(recipient) <= 45
			and re.fullmatch(r"[0-9]{6}", origin)
			and re.fullmatch(r"[0-9]{5}", destination)
		):
			raise ValueError
		packages = []
		for box in values["boxes"]:
			count = int(str(box["count"]))
			if count < 1 or len(packages) + count > 99:
				raise ValueError
			packages.extend(
				[
					{
						"weight": _positive(box["weight"]),
						"dimensions": {k: _positive(box[k]) for k in ("length", "width", "height")},
					}
				]
				* count
			)
		if not packages:
			raise ValueError
		amount = _positive(values["value"])
		currency = values["currency"]
		if currency not in ("USD", "CNY", "MXN"):
			raise ValueError
	except (KeyError, AttributeError, TypeError, ValueError, OverflowError, frappe.ValidationError):
		if optional:
			raise ValueError from None
		frappe.throw(_("请检查城市、邮编、发货日期、申报货值和每箱重量尺寸"))
	return {
		"customerDetails": {
			"shipperDetails": dict(countryCode="CN", cityName=sender, postalCode=origin),
			"receiverDetails": dict(countryCode="MX", cityName=recipient, postalCode=destination),
		},
		"accounts": [dict(typeCode="shipper", number=account)],
		"plannedShippingDateAndTime": f"{date}T13:00:00GMT+08:00",
		"unitOfMeasurement": "metric",
		"isCustomsDeclarable": True,
		"monetaryAmount": [dict(typeCode="declaredValue", value=amount, currency=currency)],
		"returnStandardProductsOnly": True,
		"nextBusinessDay": True,
		"packages": packages,
	}


@frappe.whitelist(methods=["POST"])
def rates(values: str):
	frappe.has_permission("DLP Shipment", "read", throw=True)
	frappe.only_for(_RATE_ROLES)
	credentials = _credentials()
	if not credentials:
		return {"error": "disabled"}
	payload = _rate_body(frappe.parse_json(values), credentials[2])
	return _rates(payload, credentials)


def _rates(payload, credentials):
	data, status = _request(credentials, payload=payload)
	if status != 200:
		if status in (401, 403):
			return {"error": "auth"}
		if status in (400, 404, 422):
			return {"error": "route"}
		return {"error": "limit" if status == 429 else "unavailable"}
	options = []
	for product in data.get("products") or []:
		price = next((p for p in product.get("totalPrice") or [] if p.get("currencyType") == "BILLC"), None)
		if not price or price.get("price") is None:
			continue
		currency = price["priceCurrency"]
		fees = next(
			(
				b.get("breakdown", [])
				for b in product.get("detailedPriceBreakdown") or []
				if b.get("currencyType") == "BILLC" and b.get("priceCurrency", currency) == currency
			),
			[],
		)
		option = dict(
			product=product.get("productCode"),
			name=product.get("productName"),
			amount=price["price"],
			currency=currency,
			weight=(product.get("weight") or {}).get("provided"),
			eta=(product.get("deliveryCapabilities") or {}).get("estimatedDeliveryDateAndTime"),
			fees=[dict(name=f["name"], amount=f["price"]) for f in fees if f.get("price") is not None],
		)
		if option not in options:
			options.append(option)
	return {"options": options} if options else {"error": "route"}


def _can_estimate():
	return bool(
		set(frappe.get_roles()).intersection(_RATE_ROLES)
		or (
			frappe.has_permission("DLP Shipment", "create") and frappe.has_permission("DLP Shipment", "write")
		)
	)


def _destination(data):
	# These are subtotals. DTA/PRV/CNT and the individual service lines are already included.
	(product,) = data["products"]
	(detail,) = [p for p in product["detailedPriceBreakdown"] if p["priceCurrency"] == "MXN"]
	result = {}
	for key, name in (
		("duty", "TOTAL DUTIES"),
		("tax", "TOTAL TAXES"),
		("fees", "TOTAL FEES"),
		("services", "STSCH"),
	):
		(price,) = [Decimal(str(b["price"])) for b in detail["breakdown"] if b.get("name") == name]
		if not price.is_finite() or not 0 <= price < 10**10:
			raise ValueError
		result[key] = price
	result["total"] = sum(result.values())
	return {k: float(v) for k, v in result.items()}


def _declaration(values):
	if (
		not isinstance(values, dict)
		or not 1 <= len(values["goods"]) <= 100
		or not 1 <= len(values["boxes"]) <= 99
	):
		raise ValueError
	currency = values["currency"]
	if currency not in ("USD", "CNY", "MXN"):
		raise ValueError
	items, amount = [], Decimal(0)
	for i, row in enumerate(values["goods"], 1):
		name = row["description"].strip()
		hs = str(row.get("hs") or "").strip()
		country = row["country"].strip().upper()
		qty = _positive(row["quantity"])
		price = _positive(row["unit_price"])
		if not (
			qty.is_integer()
			and qty < 10**9
			and price < 10**9
			and 1 <= len(name) <= 70
			and re.fullmatch("[A-Z]{2}", country)
			and (not hs or re.fullmatch(r"\d{6}(?:\d{2}){0,2}", hs))
		):
			raise ValueError
		item = dict(
			number=i,
			name=name,
			description=name,
			manufacturerCountry=country,
			quantity=int(qty),
			unitPrice=price,
			unitPriceCurrencyCode=currency,
		)
		if hs:
			item["commodityCode"] = hs
		else:
			item["estimatedTariffRateType"] = "derived_rate"
		items.append(item)
		amount += Decimal(str(price)) * int(qty)
	return items, float(amount.quantize(Decimal("0.01")))


def _key(payload, items, included):
	from .logistics_packing import _digest

	return "logistics:landed:" + _digest(payload, items, included, str(getdate()))


def _prepare(values, account):
	items, total = _declaration(values)
	packages = [dict(box, count=1) for box in values["boxes"]]
	rate = _rate_body(dict(values, boxes=packages, value=total), account, optional=True)
	return rate, items, _key(rate, items, values.get("included") is True)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=12, seconds=60)
def landed(values: str):
	frappe.has_permission("DLP Shipment", "read", throw=True)
	if not _can_estimate():
		raise frappe.PermissionError
	credentials = _credentials()
	if not credentials:
		return {"error": "disabled"}
	try:
		values = frappe.parse_json(values)
		rate, items, key = _prepare(values, credentials[2])
	except (
		AttributeError,
		KeyError,
		TypeError,
		ValueError,
		OverflowError,
		InvalidOperation,
		frappe.ValidationError,
	):
		return {"error": "invalid"}
	if cached := frappe.cache.get_value(key):
		return cached
	rates = _rates(rate, credentials)
	if rates.get("error"):
		return rates
	options = [o for o in rates["options"] if o["product"] == "P" and o["currency"] == "CNY"]
	# DHL sometimes returns identical P tariffs with two different ETA dates.
	if len({o["amount"] for o in options}) != 1 or not options[0]["amount"] > 0:
		return {"error": "route"}
	freight = options[0]
	body = {
		k: rate[k]
		for k in ("customerDetails", "accounts", "unitOfMeasurement", "packages", "isCustomsDeclarable")
	}
	body.update(
		currencyCode="MXN",
		isDTPRequested=False,
		getCostBreakdown=True,
		getTariffFormula=True,
		shipmentPurpose="commercial",
		transportationMode="air",
		merchantSelectedCarrierName="DHL",
		items=items,
	)
	if values.get("included") is not True:
		body["charges"] = [dict(typeCode="freight", amount=freight["amount"], currencyCode="CNY")]
	data, status = _request(credentials, payload=body, landed=True)
	if status != 200:
		return {"error": "declaration" if status in (400, 422) else "unavailable", "freight": freight}
	try:
		cost = _destination(data)
	except KeyError, TypeError, ValueError, InvalidOperation:
		return {"error": "incomplete", "freight": freight}
	result = dict(
		freight=freight,
		destination=cost,
		estimated_at=str(now_datetime())[:16],
		derived=any("estimatedTariffRateType" in i for i in items),
	)
	frappe.cache.set_value(key, result, expires_in_sec=3600)
	return result


def shipment_quote(values, cargo, packing, quotes, previous=None):
	"""Store only the server's estimate for this exact manifest. Never accept a posted total."""
	if not values or not any(
		q.get("mode") == "快递" and re.search(r"DHL|敦豪", q.get("carrier") or "", re.I) for q in quotes
	):
		return {}
	try:
		if len(values["goods"]) != len(cargo) or len(values["boxes"]) != len(packing):
			return {}
		customs = {
			k: str(values.get(k) or "")[:45]
			for k in ("origin", "origin_zip", "destination", "destination_zip", "currency", "date")
		}
		customs["included"] = values.get("included") is True
		customs["goods"] = [
			dict(
				description=str(i.get("description") or "")[:70],
				country=str(i.get("country") or "")[:2],
				hs=str(i.get("hs") or "")[:10],
				unit_price=str(i.get("unit_price") or "")[:24],
				quantity=c.qty,
			)
			for i, c in zip(values["goods"], cargo, strict=False)
		]
		customs["boxes"] = [
			dict(weight=b["box_kg"], **{k: str(i.get(k) or "")[:12] for k in ("length", "width", "height")})
			for i, b in zip(values["boxes"], packing, strict=False)
		]
	except KeyError, TypeError, AttributeError:
		return {}
	snapshot = dict(customs=customs)
	if previous and previous.get("customs") == customs and previous.get("landed"):
		snapshot["landed"] = previous["landed"]
	if _can_estimate() and (credentials := _credentials()):
		try:
			_, _, key = _prepare(customs, credentials[2])
		except (
			AttributeError,
			KeyError,
			TypeError,
			ValueError,
			OverflowError,
			InvalidOperation,
			frappe.ValidationError,
		):
			return snapshot
		if estimate := frappe.cache.get_value(key):
			snapshot["landed"] = estimate
	return snapshot
