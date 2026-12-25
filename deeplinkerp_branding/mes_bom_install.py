import frappe

PAGE = "mes-bom-register"
LABEL = "Bill of Materials"


def install_register():
	"""Set up the source documents on a new site."""
	for dt in ("mes_bom_source_draft", "mes_bom_registration"):
		frappe.reload_doc("deeplinkerp_branding", "doctype", dt, force=True)
	install_product_view()


def install_product_view():
	if not frappe.db.exists("Workspace Sidebar", "Manufacturing") or not frappe.db.exists(
		"Workspace", "Manufacturing"
	):
		return
	frappe.reload_doc("deeplinkerp_branding", "page", "mes_bom_register", force=True)
	sidebar = frappe.get_doc("Workspace Sidebar", "Manufacturing")
	workspace = frappe.get_doc("Workspace", "Manufacturing")
	targets = {("DocType", "BOM"), ("Page", PAGE)}
	in_import = frappe.flags.in_import
	try:
		frappe.flags.in_import = True
		side_links = [r for r in sidebar.items if (r.link_type, r.link_to) in targets]
		if not side_links:
			side_links = [sidebar.append("items", {"type": "Link", "icon": "list"})]
		first, *extra = side_links
		if (first.link_type, first.link_to, first.label) != ("Page", PAGE, LABEL) or extra:
			first.update(dict(link_type="Page", link_to=PAGE, label=LABEL))
			for row in extra:
				sidebar.remove(row)
			sidebar.save()
		# Keep the manufacturing card's link. The old subcontracting card duplicate
		# is removed here only, not in the separate Subcontracting workspace.
		card = None
		primary = False
		changed = False
		for row in list(workspace.links):
			if row.type == "Card Break":
				card = row
			elif (row.link_type, row.link_to) in targets:
				if card and (card.label == "Subcontracting" or primary):
					workspace.remove(row)
					card.link_count -= 1
					changed = True
				else:
					primary = True
					if (row.link_type, row.link_to, row.label) != ("Page", PAGE, LABEL):
						row.update(dict(link_type="Page", link_to=PAGE, label=LABEL))
						changed = True
		if changed:
			workspace.save()
	finally:
		frappe.flags.in_import = in_import
	frappe.clear_document_cache("Page", PAGE)
	frappe.cache.delete_key("bootinfo")
	frappe.cache.delete_key("has_role:Page")


def maintain_product_view():
	if frappe.db.exists("DocType", "MES BOM Source Draft") and frappe.db.exists(
		"MES BOM Source Draft", {"company": "YUEWEI MX", "current_source": 1}
	):
		install_product_view()
		ensure_item_product_field()


def ensure_item_product_field():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_field

	# The product is stable across MES releases. No single route or native SKU BOM
	# represents a product. Keep this separate from Item.default_bom.
	create_custom_field(
		"Item",
		dict(
			fieldname="custom_mes_bom_product",
			label="Product",
			fieldtype="Data",
			read_only=1,
			no_copy=1,
			insert_after="default_bom",
			depends_on="eval:doc.custom_mes_bom_product",
		),
	)
