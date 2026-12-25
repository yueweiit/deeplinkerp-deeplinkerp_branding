"""Supply fresh request state to site-free tests; never override a real site."""

import frappe
import pytest


@pytest.fixture(autouse=True)
def isolated_request(monkeypatch):
	if getattr(frappe.local, "site", None):
		return
	for key in ("conf", "flags", "form_dict", "response"):
		monkeypatch.setattr(frappe.local, key, frappe._dict(), raising=False)
	monkeypatch.setattr(frappe.local, "message_log", [], raising=False)
	monkeypatch.setattr(frappe.local, "lang", "en", raising=False)
