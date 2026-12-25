const NEW_ITEM_SECTIONS = [
	[
		"Basic Item Details",
		[
			"naming_series",
			"item_code",
			"item_name",
			"item_group",
			"stock_uom",
			"custom_specifications",
			"custom_sku",
		],
	],
	[
		"Item Properties",
		["is_stock_item", "is_fixed_asset", "allow_alternative_item", "has_variants"],
	],
	[
		"Other Identifiers",
		[
			"custom_dpci",
			"custom_item_classification",
			"custom_external_code",
			"custom_original_identifier_alias",
			"custom_short_name",
			"custom_item_short_name",
			"custom_mnemonic_code",
		],
		true,
	],
	[
		"Purchase and Overseas Cost",
		[
			"custom_overseas_batch_no",
			"custom_overseas_cost_version",
			"custom_overseas_business_entity",
			"custom_overseas_supplier",
			"custom_overseas_original_unit_price",
			"custom_overseas_comprehensive_unit_price",
		],
		true,
	],
];

function arrangeNewItemFields(frm) {
	const state = frm.__dlp_new_item_layout;
	if (!frm.is_new()) {
		if (!state) return;
		for (const [anchor, control] of state.positions) anchor.replaceWith(control);
		state.panel.remove();
		state.body.classList.remove("dlp-item-create-body");
		delete frm.__dlp_new_item_layout;
		frm.layout.refresh_sections();
		return;
	}
	if (state) return;
	const first = frm.fields_dict.item_code;
	const body = first?.section?.body?.[0];
	if (!body) return;

	const dom = body.ownerDocument;
	const panel = dom.createElement("div");
	panel.className = "dlp-item-create";
	const positions = [];
	const conditionalColumns = new Set(
		(frm.layout.fields_list || [])
			.filter(({ df }) => df?.fieldtype === "Column Break" && (df.hidden || df.depends_on))
			.map(({ df }) => df.fieldname)
	);
	for (const [label, keys, fold] of NEW_ITEM_SECTIONS) {
		const fields = keys
			.map((key) => frm.fields_dict[key])
			.filter((field) => {
				const control = field?.$wrapper?.[0];
				if (
					!control ||
					field.tab !== first.tab ||
					field.section?.df?.hidden ||
					field.section?.df?.depends_on ||
					field.section?.df?.collapsible
				)
					return false;
				const column = control.closest(".form-column");
				return (
					!column?.classList.contains("hide-control") &&
					!conditionalColumns.has(column?.dataset.fieldname)
				);
			});
		if (!fields.length) continue;
		const collapsible = fold && !fields.some(({ df }) => df.reqd || df.mandatory_depends_on);
		const group = dom.createElement(collapsible ? "details" : "section");
		const heading = dom.createElement(collapsible ? "summary" : "h3");
		heading.textContent = __(label);
		group.append(heading);
		const grid = dom.createElement("div");
		grid.className = "dlp-item-create-grid";
		for (const field of fields) {
			const control = field.$wrapper[0];
			const anchor = dom.createComment("Item field position");
			control.before(anchor);
			grid.append(control);
			positions.push([anchor, control]);
		}
		group.append(grid);
		panel.append(group);
	}
	body.classList.add("dlp-item-create-body");
	body.prepend(panel);
	frm.__dlp_new_item_layout = { panel, body, positions };
	frm.layout.refresh_sections();
}

frappe.ui.form.on("Item", {
	refresh(frm) {
		arrangeNewItemFields(frm);
		const product = frm.doc.custom_mes_bom_product;
		if (product && frappe.boot.page_info?.["mes-bom-register"]) {
			frm.add_custom_button(__("Bill of Materials"), () => {
				frappe.route_options = { bom_product: product };
				frappe.set_route("mes-bom-register");
			});
		}
		const control = frm.fields_dict.end_of_life;
		const source = control?.df.description;
		if (!source || !control.df.show_description_on_click) return;
		// Frappe's InfoCard inserts the description without translating it.
		const translated = __(source, null, frm.doctype);
		control.$wrapper.find(".info-card .sidebar-card-description").each((_, element) => {
			for (const node of element.childNodes) {
				if (node.nodeType === 3 && node.textContent.trim() === source.trim()) {
					node.textContent = translated;
				}
			}
		});
	},
});
