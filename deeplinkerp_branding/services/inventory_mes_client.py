"""Read inventory projections through the existing private MES connection."""

from __future__ import annotations

import os

from . import inventory_detail_service as inventory


class MesCatalogUnavailable(Exception):
	pass


def read_projection(resource: str, params: dict | None = None) -> dict | list | None:
	frappe = inventory.frappe
	if frappe is None or not hasattr(frappe, "conf"):
		return None
	url = frappe.conf.get("mes_inventory_catalog_url") or os.getenv("DEEPLINK_MES_INVENTORY_CATALOG_URL")
	if not url:
		return None
	from frappe.utils import get_request_session
	from requests import RequestException

	authorization = frappe.conf.get("mes_push_authorization")
	if not authorization:
		raise MesCatalogUnavailable
	url = url.rstrip("/").rsplit("/", 1)[0] + "/" + resource
	try:
		with get_request_session(max_retries=0) as session:
			response = session.get(
				url,
				params=params,
				timeout=(2, 4),
				headers={"Authorization": authorization},
				allow_redirects=False,
			)
			response.raise_for_status()
			payload = response.json()
	except (RequestException, ValueError):
		raise MesCatalogUnavailable from None
	if (
		not isinstance(payload, dict)
		or not payload.get("success")
		or not isinstance(payload.get("data"), (dict, list))
	):
		raise MesCatalogUnavailable
	return payload["data"]
