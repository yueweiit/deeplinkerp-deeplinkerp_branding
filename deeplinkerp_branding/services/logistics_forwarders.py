"""Read-only DDP tracking for the daily task and saved guide corrections."""

import json
import re
from datetime import datetime

import frappe
import requests
from frappe.utils import getdate, now_datetime

from . import logistics_dhl as dhl
from . import site_cache

_TANG = "唐朝物流"
_DMC = "大墨仓"
_URL = "https://wl.tclogx.com/index/Index/trajectoryOrderDetail"
_DMC_URL = "https://dmcgyl.nextsls.com/tracking/app"
_REPORT = "logistics:dhl:sea-ddp:run"


def last_run():
	return frappe.cache.get_value(_REPORT) if frappe.session.user == "Administrator" else None


def _identity(row):
	mode = row.get("mode")
	if mode not in ("海运 DDP", "空运 DDP"):
		return
	provider = (row.get("forwarder") or row.get("carrier") or "").strip()
	number = (row.get("tracking") or "").strip().upper()
	if mode == "海运 DDP" and provider == _TANG and re.fullmatch(r"TCS?[0-9]{10,16}", number):
		return provider, number
	if provider == _DMC and re.fullmatch(r"MXT[0-9]{6}", number):
		return provider, number


def _key(provider, number):
	# Reuse the persistent carrier cache with a separate hash domain.
	return dhl._key(f"sea-ddp:{provider}:{number}")


def show_tracking(rows):
	"""Only attach scans to already visible, unambiguous single-waybill rows."""
	for row in rows:
		if identity := _identity(row):
			provider, number = identity
			row["forwarder_track"] = frappe.cache.get_value(_key(*identity)) or dict(
				provider=provider, number=number, error="pending"
			)


def _event_type(text):
	# Origin export release is not destination customs clearance.
	if re.match(
		r"^(?:货物|货件|整票|收件人|客户)?已(?:于\d{1,2}/\d{1,2}号?)?签收(?:$|[，。!！])", text
	) and not re.search("部分|异常|拒收|未签收|退回", text):
		return "OK"
	if re.match(r"^(?:货物)?(?:正在)?派送中", text):
		return "WC"
	if text.startswith("货物清关已放行"):
		return "CLEARED"
	if text.startswith("货物已换装卡车并出发"):
		return "TRANSFER"
	if text.startswith(("海外仓已上架", "清关放行，已到仓")):
		return "WAREHOUSE"
	if text.startswith("已起飞"):
		return "TAKEOFF"
	if text.startswith("已落地"):
		return "LAND"
	if text.startswith("到港时间") or re.match(r"^(?:货物|船舶)?已(?:抵达目的港|到港)", text):
		return "PORT"
	if re.match(r"^(?:货物|船舶)?已?(?:离港|开船)", text):
		return "SAIL"
	if re.match(r"^(?:货物)?已装柜", text):
		return "LOAD"
	if "已收入" in text or "已入仓" in text or "集散中心 已收货" in text:
		return "RECEIVED"
	return "INFO"


def _occurred_on(text, stamp):
	"""DMC may post a scan days later. Only use explicit actual dates from the first line."""
	match = re.match(
		r"^(?:开船时间|到港时间|卸船时间|货物已装柜|货物已换装卡车并出发关口清关|货物清关已放行|"
		r"货物已提柜到美国监管仓等待换装卡车|货物已到达墨西哥海外仓等待清点货物|货物已清点完成)"
		r"[：:]\s*(\d{1,2})/(\d{1,2})(?!\d)",
		text,
	) or re.match(r"^货物已于(\d{1,2})/(\d{1,2})号?签收", text)
	if match:
		month, day = (int(value) for value in match.groups())
		try:
			when = stamp.date().replace(
				year=stamp.year - int(stamp.month == 1 and month == 12), month=month, day=day
			)
		except ValueError:
			return
		if when <= stamp.date():
			return str(when)


def register_fields(scan, today):
	"""Project the cached itinerary. Cargo acceptance, departure and port arrival are different events."""
	fields = {}
	for event in [scan["latest"], *scan.get("history", [])]:
		text = event.get("text") or ""
		stamp = (event.get("time") or "")[:10]
		day = event.get("occurred_on") or stamp
		if not stamp or not day or day > str(today):
			continue
		kind = event.get("type")
		if kind == "RECEIVED":
			fields["handoff_on"] = day
			if match := re.match(r"(.{1,36}(?:集散中心|仓))\s*已(?:收入|收货|入仓)", text):
				fields["origin"] = match[1]
		elif kind == "LOAD":
			fields.setdefault("loaded_on", day)
			for label, key in (("预配船期", "vessel"), ("起运港", "port_from"), ("目的港", "port_to")):
				if match := re.search(label + r"[：:][ \t]*([^\n\r，,]+)", text):
					fields.setdefault(key, match[1].strip())
		elif kind in ("SAIL", "TAKEOFF"):
			fields.setdefault("departed_on", day)
		elif kind in ("PORT", "LAND"):
			fields.setdefault("arrived_on", day)
		elif text.startswith("货物已提柜到美国监管仓") and event.get("occurred_on"):
			fields.setdefault("picked_on", day)
		# Updates come newest first. The planned vessel ETA is a port date, never a factory ETA.
		if match := re.search(r"(?:预计到港时间|\bETA)[：:]\s*(\d{1,2})/(\d{1,2})(?![\d/])", text):
			month, expected = (int(value) for value in match.groups())
			try:
				recorded = getdate(stamp)
				year = recorded.year + int(recorded.month >= 10 and month <= 3)
				eta = recorded.replace(year=year, month=month, day=expected)
			except ValueError:
				continue
			if eta >= recorded:
				fields.setdefault("eta_port", str(eta))
	return fields


def _parse_dmc(payload, number):
	if not isinstance(payload, dict) or payload.get("status") != 1:
		# This endpoint also returns status 0 for a temporary lookup failure.
		return {"error": "unavailable"}
	data = payload.get("data")
	shipment = data.get("shipment") if isinstance(data, dict) else None
	if not isinstance(shipment, dict):
		return {"error": "unavailable"}
	if shipment.get("shipment_id") != number:
		return {"error": "mismatch"}
	return _events(shipment.get("traces"), "info")


def _parse(payload, number):
	if not isinstance(payload, dict) or payload.get("code") != 0 or not isinstance(payload.get("data"), list):
		return {"error": "unavailable"}
	matches = [x for x in payload["data"] if isinstance(x, dict) and x.get("waybill_no") == number]
	if len(matches) != 1:
		return {"error": "ambiguous" if matches else "missing"}
	return _events(matches[0].get("trajectory"), "msg")


def _events(trajectory, field):
	if not isinstance(trajectory, list):
		return {"error": "unavailable"}
	events = []
	for event in trajectory:
		if not isinstance(event, dict):
			continue
		try:
			stamp = datetime.strptime(str(event.get("time")), "%Y-%m-%d %H:%M:%S")
		except ValueError:
			continue
		msg = event.get(field)
		if not isinstance(msg, str) or not msg.strip():
			continue
		text = msg.strip()[:1200]
		item = dict(time=str(stamp), text=text)
		if field == "info":
			if actual := _occurred_on(text, stamp):
				item["occurred_on"] = actual
		else:
			# Tang concatenates Chinese and Spanish without a separator.
			zh, *es = re.split(r"(?<=[\u3400-\u9fff])\s*(?=[A-Z][a-z])", text, maxsplit=1)
			item.update(text=zh, spanish=es[0] if es else "")
		item["type"] = _event_type(item["text"])
		events.append(item)
	if not events:
		return {"error": "missing"}
	events.sort(key=lambda e: e["time"], reverse=True)
	# A text-only update after sailing must not reset the shipment to "loaded".
	checkpoint = next((e["type"] for e in events if e["type"] not in ("INFO", "OK")), "")
	return dict(
		latest=events[0],
		history=events[1:],
		checkpoint=checkpoint,
		code="delivered" if events[0]["type"] == "OK" else "transit",
	)


def _track(provider, number):
	try:
		if provider == _DMC:
			response = requests.get(
				_DMC_URL,
				params={"inajax": 1, "tracking_number": number},
				headers={
					"Accept": "application/json",
					"X-Requested-With": "XMLHttpRequest",
					"Referer": _DMC_URL,
				},
				timeout=(5, 14),
				allow_redirects=False,
			)
			if response.status_code == 200:
				# DMC sends UTF-8 JSON as text/html without declaring a charset.
				return _parse_dmc(json.loads(response.content), number)
			return {"error": "unavailable"}
		response = requests.post(
			_URL, data={"order_number[]": [number]}, timeout=(5, 14), allow_redirects=False
		)
		if response.status_code == 200:
			return _parse(response.json(), number)
	except (requests.RequestException, ValueError):
		pass
	return {"error": "unavailable"}


def refresh_waybill(provider, number):
	key = _key(provider, number)
	value = dict(_track(provider, number), provider=provider, number=number, updated=str(now_datetime())[:16])
	error = value.get("error")
	if error:
		prior = frappe.cache.get_value(key) or {}
		if prior.get("latest"):
			value = dict(prior, stale=error)
	frappe.cache.set_value(key, value, expires_in_sec=365 * dhl._DAY)
	return error or "updated"


def daily():
	"""Use the same current, permission-scoped register and local day as MyDHL."""
	from .logistics_ledger import register
	from .logistics_merge import CLOSED, INACTIVE_OA

	frappe.only_for("System Manager")
	day = str(getdate())
	report = dict(day=day, state="complete", total=0, calls=0, updated=0, failed=0, skipped=0)
	targets = set()
	for row in register(view="combined", year="follow", export=1)["rows"]:
		if row.get("archive") or row.get("stage") in CLOSED or row.get("node") in CLOSED:
			continue
		if row.get("delivered_on") or row.get("signed_on") or row.get("oa_status") in INACTIVE_OA:
			continue
		if identity := _identity(row):
			targets.add(identity)
	report["total"] = len(targets)
	for provider, number in sorted(targets):
		key = _key(provider, number)
		prior = frappe.cache.get_value(key) or {}
		attempt = f"{key}:attempt:{day}"
		if prior.get("code") == "delivered" or not site_cache.write(
			frappe.cache, attempt, 1, nx=True, ex=dhl._DAY
		):
			report["skipped"] += 1
			continue
		report["calls"] += 1
		state = refresh_waybill(provider, number)
		report["updated" if state == "updated" else "failed"] += 1
	report["time"] = str(now_datetime())[:16]
	frappe.cache.set_value(_REPORT, report, expires_in_sec=7 * dhl._DAY)
	return report
