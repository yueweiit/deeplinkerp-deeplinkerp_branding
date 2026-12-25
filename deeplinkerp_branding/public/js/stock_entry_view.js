// Compact read-only view for submitted / cancelled Stock Entries.
// Drafts keep the existing editing layout (stock_entry_form.js / stock_entry_items.js).
(() => {
	"use strict";

	const t = (key) => __(key, null, "Stock movement");
	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));
	const views = new WeakMap();
	const GRID_UNITS = 10; // Frappe switches to fixed widths + horizontal scroll above 10.

	class StockEntryReadView {
		constructor(frm) {
			this.frm = frm;
			this.grid = frm.get_field("items").grid;
			const native = this.grid.setup_visible_columns;
			this.grid.setup_visible_columns = () => {
				if (this.active) this.setUpColumns();
				else native.call(this.grid);
			};
			this.summary = $('<div class="dlp-se-view-summary">');
		}

		get rows() {
			return this.frm.doc.items || [];
		}

		readable(field) {
			const df = this.grid.fields_map[field];
			return (
				Boolean(df) &&
				!this.grid.meta.masked_fields?.includes(field) &&
				this.frm.get_perm(df.permlevel || 0, "read")
			);
		}

		// The one value every row shares, or null when rows differ.
		shared(field) {
			const values = new Set(this.rows.map((row) => row[field] || ""));
			return values.size === 1 ? [...values][0] : null;
		}

		varies(field) {
			return this.readable(field) && this.shared(field) === null;
		}

		hasMoney() {
			return this.readable("amount") && this.rows.some((row) => flt(row.amount));
		}

		// "P01R02P INVENTARIO SEMITERMINADO - YWFM" -> code on top, name below, company suffix dropped.
		warehouseCell(value) {
			if (!value) return "";
			const plain = value.replace(/ - [A-Z0-9]{2,8}$/, ""); // ERPNext appends " - <company abbr>"
			const [, code, rest] = plain.match(/^(\S+)\s+(.+)$/) || [null, plain, ""];
			return (
				`<div class="dlp-se-view-item" title="${esc(
					value
				)}"><span class="dlp-se-view-wh">${esc(code)}</span>` +
				(rest ? `<span class="dlp-se-view-name">${esc(rest)}</span>` : "") +
				"</div>"
			);
		}

		quantity(value) {
			const labels = window.DeepLinkERPStockEntryQuantityLabels;
			return labels?.formatExact
				? labels.formatExact(value)
				: format_number(value, null, 3).replace(/\.?0+$/, "");
		}

		setUpColumns() {
			const { grid } = this;
			// Warehouses every row shares move to the summary strip; only differing ones get a column.
			const warehouses = ["s_warehouse", "t_warehouse"].filter((field) =>
				this.varies(field)
			);
			const warehouseWidth = warehouses.length === 1 ? 3 : 2;
			let money = this.hasMoney();
			let itemWidth = GRID_UNITS - 2 - warehouseWidth * warehouses.length - (money ? 2 : 0);
			if (itemWidth < 3) {
				money = false; // the totals section below the table still shows the value
				itemWidth = GRID_UNITS - 2 - warehouseWidth * warehouses.length;
			}
			const column = (fieldname, width, label, formatter) => {
				const df = grid.fields_map[fieldname];
				return df && !df.hidden && this.readable(fieldname)
					? [
							[
								{
									...df,
									label,
									formatter,
									columns: width,
									colsize: width,
									sticky: 0,
									in_list_view: 1,
								},
								width,
							],
					  ]
					: [];
			};
			const visible = [
				...column("item_code", itemWidth, t("Material"), (value, df, options, row) => {
					if (!value) return "";
					const link = frappe.form.formatters.Link(
						value,
						df,
						{ ...options, label: value },
						row
					);
					const name =
						row?.item_name && row.item_name !== value
							? `<span class="dlp-se-view-name" title="${esc(row.item_name)}">${esc(
									row.item_name
							  )}</span>`
							: "";
					return `<div class="dlp-se-view-item">${link}${name}</div>`;
				}),
				...warehouses.flatMap((field) =>
					column(
						field,
						warehouseWidth,
						__(field === "s_warehouse" ? "Source Warehouse" : "Target Warehouse"),
						(value) => this.warehouseCell(value)
					)
				),
				...column(
					"qty",
					2,
					__("Qty"),
					(value, df, options, row) =>
						`<div class="dlp-se-view-qty">${esc(this.quantity(value))}<small>${esc(
							__(row?.uom || row?.stock_uom || "")
						)}</small></div>`
				),
				...(money
					? column("amount", 2, __("Amount"), (value, df, options, row) => {
							if (!flt(value))
								return '<div class="dlp-se-view-money text-muted">—</div>';
							// Format with the original docfield: the column copy carries this formatter.
							const amount = frappe.format(
								value,
								grid.fields_map.amount,
								{ inline: true },
								row
							);
							const rateDf = grid.fields_map.basic_rate;
							const rate =
								rateDf && this.readable("basic_rate") && flt(row?.basic_rate)
									? `<small>@ ${frappe.format(
											row.basic_rate,
											rateDf,
											{ inline: true },
											row
									  )}</small>`
									: "";
							return `<div class="dlp-se-view-money">${amount}${rate}</div>`;
					  })
					: []),
			];
			grid.visible_columns = visible;
			grid.user_defined_columns = visible.map(([df]) => df);
		}

		renderSummary() {
			const parts = [];
			for (const [field, label] of [
				["s_warehouse", "Source Warehouse"],
				["t_warehouse", "Target Warehouse"],
			]) {
				const value = this.readable(field) && this.shared(field);
				if (value)
					parts.push(
						`<span><span class="text-muted">${esc(__(label))}</span> <b>${esc(
							value
						)}</b></span>`
					);
			}
			const lines = this.rows.filter((row) => row.item_code).length;
			parts.push(
				`<span><span class="text-muted">${esc(t("Lines"))}</span> <b>${lines}</b></span>`
			);
			if (this.readable("qty")) {
				const totals = new Map();
				for (const row of this.rows) {
					const unit = row.uom || row.stock_uom;
					if (row.item_code && unit)
						totals.set(unit, (totals.get(unit) || 0) + flt(row.qty));
				}
				const text = [...totals]
					.map(([unit, qty]) => this.quantity(qty) + " " + __(unit))
					.join(" · ");
				if (text)
					parts.push(
						`<span><span class="text-muted">${esc(
							__("Total Quantity")
						)}</span> <b>${esc(text)}</b></span>`
					);
			}
			this.summary.html(parts.join(""));
			const anchor = this.grid.wrapper.find(".form-grid-container");
			if (!this.summary.parent().length || this.summary.next()[0] !== anchor[0])
				this.summary.insertBefore(anchor);
		}

		refresh() {
			const active = this.frm.doc.docstatus !== 0;
			const changed = active !== this.active;
			this.active = active;
			const page = $(this.frm.page.wrapper);
			page.toggleClass("dlp-se-view", active);
			const head = this.frm.get_field("stock_entry_type")?.section?.wrapper;
			head?.toggleClass("dlp-se-view-head", active);
			if (active) {
				this.grid.visible_columns = null;
				this.grid.reset_grid();
				this.renderSummary();
			} else {
				this.summary.detach();
				if (changed) this.grid.reset_grid();
			}
		}
	}

	// custom_filters pins every grid column to a fixed pixel width (per-user saved widths).
	// This view sizes its own columns to fit, so let that controller skip it.
	function letColumnsFit() {
		const resize = window.CustomFiltersGridColumnResize;
		if (!resize || resize.__dlpStockEntryView) return;
		const enhance = resize.enhance_grid;
		resize.enhance_grid = function (formGrid) {
			if (formGrid.closest(".dlp-se-view")) return;
			return enhance.call(this, formGrid);
		};
		resize.__dlpStockEntryView = true;
	}

	frappe.ui.form.on("Stock Entry", {
		refresh(frm) {
			let view = views.get(frm);
			if (!view && frm.doc.docstatus === 0) return;
			letColumnsFit();
			if (!view) views.set(frm, (view = new StockEntryReadView(frm)));
			view.refresh();
		},
	});
})();
