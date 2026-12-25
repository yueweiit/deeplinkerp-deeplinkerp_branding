// Rearrange sections, not fields: native validation, dependencies, and saving remain active.
(() => {
	"use strict";
	const columns = [
		["item_code", 2],
		["item_name", 2],
		["custom_specifications", 1],
		["qty", 1],
		["uom", 1],
		["rate", 1],
		["amount", 2],
	];
	frappe.ui.form.on("Sales Order", {
		setup(frm) {
			frm.$wrapper.on("refresh-fields.dlpSalesFirstPaint", () => {
				const name = frm.doc.name;
				if (!window.DLPDeskFirstLoad?.isPending(frappe.get_route())) return;
				requestAnimationFrame(() => {
					const route = frappe.get_route();
					if (
						window.cur_frm !== frm ||
						route[2] !== name ||
						frm.doc.name !== name ||
						!window.DLPDeskFirstLoad?.isPending(route) ||
						!window.DeepLinkERPSalesOverview
					)
						return;
					arrange(frm);
					window.DeepLinkERPSalesOverview.render(frm);
					window.DLPDeskFirstLoad.formReady(frm);
				});
			});
		},
		before_load(frm) {
			const grid = frm.fields_dict.items?.grid;
			if (!grid || frm.doctype_layout) return;
			// User-configured columns take precedence in the native grid.
			grid.editable_fields = columns.map(([fieldname]) => ({ fieldname }));
			if (!frappe.get_user_settings(frm.doctype, "GridView")?.[grid.doctype]?.length) {
				const widths = new Map(columns);
				for (const df of frappe.meta.get_docfields(grid.doctype, frm.docname)) {
					if (widths.has(df.fieldname)) df.columns = widths.get(df.fieldname);
				}
			}
			// On a cached form, rows can already exist for this document before before_load.
			// Reset header and rows together, once per load, never while editing a line.
			if (grid.wrapper) grid.reset_grid();
		},
		refresh(frm) {
			arrange(frm);
			if (frm.layout?.page?.length) {
				frappe
					.require("/assets/deeplinkerp_branding/js/sales_review.js")
					.then(() => window.DLPSalesReview?.mount(frm));
			}
		},
	});
	function arrange(frm) {
		const header = frm.fields_dict.customer_section,
			items = frm.fields_dict.items?.section;
		if (
			frm.doctype_layout ||
			!header ||
			!items ||
			header === items ||
			header.wrapper.parent()[0] !== items.wrapper.parent()[0]
		)
			return;
		if (!items.wrapper.hasClass("dlp-sales-items-first")) {
			$(frm.wrapper).addClass("dlp-sales-native-order");
			items.wrapper.addClass("dlp-sales-items-first").insertAfter(header.wrapper);
			// Keep every control inside its original column, section and tab. Never show a hidden field.
			if (!header.df.collapsible && !header.df.hide_label) {
				header.wrapper.addClass("dlp-sales-order-header");
				const toggle = $(
					'<button type="button" class="btn btn-default btn-xs dlp-sales-header-more" aria-expanded="false"></button>'
				)
					.text(__("更多订单资料"))
					.prependTo(header.body);
				toggle.on("click", () => {
					const expanded = toggle.attr("aria-expanded") !== "true";
					toggle
						.attr("aria-expanded", String(expanded))
						.text(expanded ? __("收起订单资料") : __("更多订单资料"));
					header.wrapper.toggleClass("dlp-sales-header-expanded", expanded);
				});
			}
		}
		if (frm.dlp_sales_layout_doc !== frm.doc.name) {
			frm.dlp_sales_layout_doc = frm.doc.name;
			header.wrapper.removeClass("dlp-sales-header-expanded");
			header.body
				.find(".dlp-sales-header-more")
				.attr("aria-expanded", "false")
				.text(__("更多订单资料"));
		}
		// Grid builds its label once; changing DocField.label after render doesn't refresh it.
		frm.fields_dict.items.grid.wrapper
			?.children("label.control-label")
			.text(__("订单产品明细"));
		const logistics = frm.fields_dict.sec_warehouse;
		if (logistics?.df.label === "Items" && logistics.head) {
			logistics.head
				.contents()
				.filter((_, node) => node.nodeType === 3)
				.first()
				.replaceWith(document.createTextNode(__("发货设置") + " "));
		}
	}
})();
