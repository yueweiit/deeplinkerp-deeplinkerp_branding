"""DHL Unified pull. Carrier scans never update ERP shipment, receipt or workbook fields."""

import hashlib
import re
import time
from datetime import date

import frappe
import requests
from frappe import _
from frappe.utils import getdate, now_datetime, today
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password

_AUTH = ("Page", "logistics")
_FIELD = "dhl_consumer_key"
_REPORT = "logistics:dhl:run"
_DAY = 86400
_LIMIT = 250
_CLOSED = {"已签收", "已到厂", "已退回", "已作废"}
_URL = "https://api-eu.dhl.com/track/shipments"


def _credential():
	return get_decrypted_password(*_AUTH, fieldname=_FIELD, raise_exception=False)


@frappe.whitelist(methods=["GET"])
def settings():
	frappe.only_for("System Manager")
	return {"enabled": bool(_credential()), "run": frappe.cache.get_value(_REPORT)}


@frappe.whitelist(methods=["POST"])
def configure(password: str = "", disable: int = 0):
	frappe.only_for("System Manager")
	if disable:
		remove_encrypted_password(*_AUTH, fieldname=_FIELD)
		return
	from . import logistics_mydhl

	if logistics_mydhl._credentials():
		frappe.throw(_("已使用 MyDHL，请在物流设置中管理"))
	key = password.strip()
	if not key or not key.isascii() or not key.isprintable() or " " in key or key == "********":
		frappe.throw(_("请填写 DHL Consumer Key"))
	set_encrypted_password(*_AUTH, key, fieldname=_FIELD)
	schedule()


def schedule():
	if _credential():
		frappe.enqueue(
			sync,
			queue="long",
			timeout=4800,
			enqueue_after_commit=True,
			job_id="dlp-dhl-tracking",
			deduplicate=True,
		)


def _number(row, day):
	fields = row.get("fields", row)
	if not re.search(r"\bDHL\b", fields.get("carrier") or "", re.I):
		return
	number = str(row.get("waybill", row.get("tracking")) or "").strip().upper()
	when = (
		fields.get("departed_on")
		or fields.get("handoff_on")
		or fields.get("depart_on")
		or row.get("created_on")
	)
	if when and 0 <= (day - getdate(when)).days <= 90 and re.fullmatch(r"(?=.*\d)[A-Z0-9-]{8,35}", number):
		return number


def _key(number):
	return "logistics:dhl:" + hashlib.sha256(number.encode()).hexdigest()


def _numbers(row, day):
	for value in (row.get("waybill") or row.get("tracking") or "").splitlines():
		if number := _number(dict(row, waybill=value), day):
			yield number


def show_tracking(rows):
	"""Enrich only rows already filtered by the caller's company or workbook permissions."""
	day = getdate()
	for row in rows:
		tracks = {n: frappe.cache.get_value(_key(n)) for n in _numbers(row, day)}
		if len(tracks) == 1:
			if scan := next(iter(tracks.values())):
				row["dhl"] = scan
		elif any(tracks.values()):
			# One delivered waybill must not close a multi-waybill shipment.
			row["dhl_tracks"] = tracks


def _pending():
	from .logistics_ledger import register

	day = getdate()
	numbers = {}
	for view in ("", "excel"):
		for row in register(view=view, export=1)["rows"]:
			if row.get("international") and row["stage"] not in ("运输中", "已到港", "清关中", "派送中"):
				continue
			if row.get("stage", row.get("status")) in _CLOSED or row.get("fields", {}).get("delivered_on"):
				continue
			for number in _numbers(row, day):
				numbers[number] = _key(number)
	return numbers


def _event(event):
	address = (event.get("location") or {}).get("address") or {}
	return {
		"time": event.get("timestamp") or "",
		"place": ", ".join(
			value for value in [address.get("addressLocality"), address.get("countryCode")] if value
		),
		"text": event.get("description") or event.get("status") or "",
	}


def _read(number, key):
	try:
		response = requests.get(
			_URL,
			params={"trackingNumber": number},
			headers={"DHL-API-Key": key, "Accept": "application/json"},
			timeout=(4, 10),
			allow_redirects=False,
		)
		if response.status_code != 200:
			return None, response.status_code
		# DHL may also return a reference match, or several shipments for a reused number.
		matches = [s for s in response.json()["shipments"] if s.get("id") == number]
		if len(matches) != 1:
			return None, 404
		shipment = matches[0]
		status = shipment["status"]
		scans = [_event(e) for e in shipment.get("events") or []]
		latest = _event(status)
		return {
			"code": status.get("statusCode") or "unknown",
			"returned": bool(shipment.get("returnFlag")),
			"latest": latest,
			"history": [e for e in scans if e != latest][:12],
			"eta": shipment.get("estimatedTimeOfDelivery") or "",
			"updated": str(now_datetime())[:16],
		}, 200
	except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
		return None, 0


def _store(token, scan):
	ttl = 7 * _DAY
	if scan["code"] == "delivered":
		# Retain only a skip marker after the carrier's delivery-data window.
		frappe.cache.set_value(token + ":done", True, expires_in_sec=91 * _DAY)
		try:
			delivered = date.fromisoformat(scan["latest"]["time"][:10])
			ttl = min(29, 29 - (getdate() - delivered).days) * _DAY
		except ValueError:
			ttl = _DAY
	if ttl > 0:
		frappe.cache.set_value(token, scan, expires_in_sec=ttl)
	else:
		frappe.cache.delete_value(token)


def sync():
	"""One paced pass per day, shared by the first configuration and the scheduled job."""
	key = _credential()
	if not key:
		return
	day = today()
	prior = frappe.cache.get_value(_REPORT) or {}
	used = prior.get("calls", 0) if prior.get("day") == day else 0
	report = dict(day=day, calls=used, updated=0, failed=0, state="running")
	numbers = _pending()
	for number, token in numbers.items():
		if frappe.cache.get_value(token + ":done") or frappe.cache.get_value(token + ":attempt") == day:
			continue
		if report["calls"] >= _LIMIT:
			report["state"] = "limit"
			break
		if report["calls"]:
			time.sleep(5.1)
		scan, status = _read(number, key)
		report["calls"] += 1
		if status in (401, 403, 429):
			report["state"] = "limit" if status == 429 else "auth"
			break
		frappe.cache.set_value(token + ":attempt", day, expires_in_sec=_DAY)
		if scan:
			_store(token, scan)
			report["updated"] += 1
		else:
			report["failed"] += 1
			if not frappe.cache.get_value(token):
				frappe.cache.set_value(
					token, {"error": "missing" if status == 404 else "unavailable"}, expires_in_sec=_DAY
				)
		frappe.cache.set_value(_REPORT, report, expires_in_sec=7 * _DAY)
	else:
		report["state"] = "complete"
	report["time"] = str(now_datetime())[:16]
	frappe.cache.set_value(_REPORT, report, expires_in_sec=7 * _DAY)
	from .logistics_tracking import collect_express

	collect_express()
