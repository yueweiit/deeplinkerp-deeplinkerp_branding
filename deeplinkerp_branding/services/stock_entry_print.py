"""Registered Stock Entry extension: receipt rates and issue print references."""

import re
import unicodedata
from typing import Literal
from urllib.parse import quote

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.translate import print_language
from frappe.utils import escape_html
from frappe.utils.print_format import download_pdf as native_download_pdf
from frappe.utils.response import as_pdf

ORDER_FIELD = "custom_issue_order_number"


class StockIssuePrint:
	def set_basic_rate(self, reset_outgoing_rate=True, raise_error_if_no_rate=True):
		if self.purpose == "Material Receipt":
			from .stock_entry_valuation import prepare_receipt_rates

			prepare_receipt_rates(self)
		return super().set_basic_rate(reset_outgoing_rate, raise_error_if_no_rate)

	def before_print(self, settings=None):
		super().before_print(settings)
		if order_number := _order_number(self):
			title = _("Material Issue Printout") + " · " + escape_html(order_number)
			self.print_heading = title
			self.select_print_heading = title
			self.sub_heading = self.name

	def get_title(self):
		if self.flags.in_print and _order_number(self):
			return _file_basename(self)
		return super().get_title()


def install_issue_order_field():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(
		{
			"Stock Entry": [
				{
					"fieldname": ORDER_FIELD,
					"fieldtype": "Data",
					"label": "Issue Order Number",
					"insert_after": "stock_entry_type",
					"depends_on": "eval:doc.purpose === 'Material Issue'",
					"length": 100,
					"print_hide": 1,
					"allow_on_submit": 1,
					"read_only_depends_on": "eval:doc.docstatus == 1 && doc.custom_mes_status == 'Pushed'",
					"no_copy": 1,
				}
			]
		},
		update=True,
	)


@frappe.whitelist(allow_guest=True)
def download_pdf(
	doctype: str,
	name: str,
	format: str | None = None,
	doc: str | dict | Document | None = None,
	no_letterhead: bool | int | str = 0,
	language: str | None = None,
	letterhead: str | None = None,
	pdf_generator: Literal["wkhtmltopdf", "chrome"] | None = None,
):
	if doctype == "Stock Entry":
		doc = frappe.get_doc(doctype, name)
	native_download_pdf(
		doctype,
		name,
		format=format,
		doc=doc,
		no_letterhead=no_letterhead,
		language=language,
		letterhead=letterhead,
		pdf_generator=pdf_generator,
	)
	if doctype == "Stock Entry" and _order_number(doc):
		return _named_pdf(doc, language)


def _order_number(doc):
	if doc.purpose == "Material Issue":
		return (doc.get(ORDER_FIELD) or "").strip() or doc.get("custom_sales_order")
	return ""


def _file_basename(doc):
	order = re.sub(r"[^\w.-]+", "-", _order_number(doc)).strip(".-_")[:100]
	return "_".join(part for part in (_("Stock Issue"), order, doc.name) if part)


def _named_pdf(doc, language=None):
	with print_language(language):
		name = _file_basename(doc) + ".pdf"
	response = as_pdf()
	ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lstrip("_")
	response.headers.set("Content-Disposition", "inline", filename=ascii_name)
	response.headers["Content-Disposition"] += f"; filename*=UTF-8''{quote(name, safe='')}"
	return response
