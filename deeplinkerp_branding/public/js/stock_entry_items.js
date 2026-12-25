(() => {
	"use strict";

	const previewField = "dlp_stock_after_move";
	const sourceWarehouseField = "dlp_issue_source_warehouse";
	const targetWarehouseField = "dlp_target_warehouse";
	const specField = "dlp_movement_specification";
	const LocationPicker = frappe.deeplinkerp.StockEntryLocations;
	const displayFields = [
		"item_code",
		"item_name",
		specField,
		"s_warehouse",
		"t_warehouse",
		sourceWarehouseField,
		targetWarehouseField,
		"actual_qty",
		"qty",
		previewField,
	];
	const columnsByType = {
		"Material Transfer": [
			"Stock at Source",
			"Transfer Quantity",
			"Estimated Stock at Destination",
		],
		"Material Receipt": [
			"Stock Before Receipt",
			"Receipt Quantity",
			"Estimated Stock after Receipt",
		],
		"Material Issue": ["Stock at Source", "Issue Quantity", "Estimated Stock after Issue"],
	};
	const quantity = (value) => window.DeepLinkERPStockEntryQuantityLabels.format(value);
	const fullQuantity = (value) => window.DeepLinkERPStockEntryQuantityLabels.formatExact(value);
	const t = (key) => __(key, null, "Stock movement");
	const escape = (value) => frappe.utils.escape_html(value || "");
	const itemLocation = (item, warehouse) => JSON.stringify([item, warehouse]);
	const small = (value) =>
		value ? '<small class="dlp-stock-entry-secondary">' + escape(value) + "</small>" : "";
	const status = (key) =>
		'<span class="dlp-stock-entry-balance-status">' + escape(t(key)) + "</span>";

	class StockEntryItems {
		constructor(frm) {
			this.frm = frm;
			const items = frm.get_field("items");
			this.grid = items.grid;
			this.locationPicker = new LocationPicker(this, items.$wrapper[0]);
			this.read = frappe.utils.debounce(() => this.render(), 100);
			this.configuredRows = new WeakSet();
			items.$wrapper[0].addEventListener(
				"paste",
				(event) => this.markLegacyIssuePaste(event),
				true
			);
			const setupColumns = this.grid.setup_visible_columns;
			this.grid.setup_visible_columns = () => {
				if (this.mode) this.setUpCompactColumns();
				else setupColumns.call(this.grid);
			};
			this.total = $('<div class="dlp-stock-entry-total">').append(
				$("<span>").text(__("Movement Total")),
				$('<strong class="dlp-stock-entry-total-values">')
			);
			$(frm.wrapper).on("grid-row-render.dlp-stock-entry", (event, row) => {
				if (row.grid === this.grid && this.mode) {
					this.preparePasteColumns(row);
					this.update();
				}
			});
		}

		setMode(mode) {
			if (this.mode !== mode) {
				this.mode = mode;
				this.stock = null;
				this.stockState = null;
				this.queryKey = null;
				if (this.grid.wrapper) {
					this.grid.wrapper.toggleClass("dlp-stock-entry-issue-items", this.isIssue);
					this.grid.wrapper.toggleClass("dlp-mv-items", Boolean(columnsByType[mode]));
					this.grid.wrapper.toggleClass("dlp-receipt-items", this.isReceipt);
					if (mode) this.total.insertBefore(this.grid.wrapper.find(".grid-footer"));
					else this.total.detach();
					this.grid.reset_grid();
					window.DeepLinkERPGridInsert?.label_append?.(this.grid);
				}
			}
			this.update();
		}

		get isIssue() {
			return this.mode === "Material Issue";
		}

		get isReceipt() {
			return this.mode === "Material Receipt";
		}

		static independentLocations(doc) {
			return (
				!doc.add_to_transit &&
				!doc.outgoing_stock_entry &&
				!doc.apply_putaway_rule &&
				!doc.is_return &&
				!doc.subcontracting_inward_order
			);
		}

		usesLocation(field) {
			return (
				StockEntryItems.independentLocations(this.frm.doc) &&
				Boolean(columnsByType[this.mode]) &&
				(field === "s_warehouse"
					? this.mode !== "Material Receipt"
					: field === "t_warehouse" && !this.isIssue)
			);
		}

		reads(...fields) {
			return fields.every((key) => {
				const df = this.grid.fields_map[key];
				return (
					df &&
					!this.grid.meta.masked_fields?.includes(key) &&
					this.frm.get_perm(df.permlevel || 0, "read")
				);
			});
		}

		setUpCompactColumns() {
			const { grid } = this;
			if (grid.visible_columns?.length) return;
			const labels = columnsByType[this.mode];
			const productWidth = this.isIssue ? 2 : labels ? 3 : 4;
			const display = [
				[
					"item_code",
					productWidth,
					__("Item code", null, "Stock movement"),
					(value, df, options, row) =>
						value
							? frappe.form.formatters.Link(
									value,
									df,
									{ ...options, label: value },
									row
							  )
							: "",
				],
				[
					"item_name",
					labels ? 3 : 4,
					__("Material", null, "Stock movement"),
					(value, df, options, row) => escape(value || this.itemDetails(row)?.item_name),
				],
				[
					"qty",
					labels ? 2 : 3,
					labels ? __(labels[1]) : __("Qty"),
					(value, df, options, row) =>
						frappe.form.formatters._right(
							this.isReceipt ? fullQuantity(value) : quantity(value),
							options
						),
				],
				["uom", 1, __("Unit", null, "Stock movement"), (value) => escape(__(value || ""))],
			];
			if (labels && !grid.meta.masked_fields?.includes("actual_qty")) {
				display.splice(2, 0, [
					"actual_qty",
					2,
					__(labels[0]),
					(value, df, options, row) => this.balanceCell(row, false),
				]);
			}
			for (const side of [...LocationPicker.sides].reverse()) {
				if (this.usesLocation(side.field))
					display.splice(2, 0, [
						side.field,
						2,
						t(side.location),
						(value, df, options, row) =>
							this.locationPicker.cell(row, side, "location"),
					]);
			}
			const visible = display.flatMap(([name, width, label, formatter]) => {
				const df = grid.fields_map[name];
				return df && !df.hidden && this.reads(name)
					? [
							[
								{
									...df,
									label,
									formatter,
									columns: width,
									colsize: width,
									sticky: 0,
								},
								width,
							],
					  ]
					: [];
			});
			for (const side of LocationPicker.sides) {
				const column = visible.findIndex(([df]) => df.fieldname === side.field);
				if (column !== -1)
					visible.splice(column, 0, [
						{
							fieldname: side.index ? targetWarehouseField : sourceWarehouseField,
							fieldtype: "Data",
							label: t(side.warehouse),
							read_only: 1,
							reqd: 1,
							columns: 2,
							colsize: 2,
							formatter: (value, df, options, row) =>
								this.locationPicker.cell(row, side, "warehouse"),
						},
						2,
					]);
			}
			const nameColumn = visible.findIndex(([df]) => df.fieldname === "item_name");
			if (nameColumn !== -1 && labels)
				visible.splice(nameColumn + 1, 0, [
					{
						fieldname: specField,
						fieldtype: "Data",
						label: __("Specification / color", null, "Stock movement"),
						read_only: 1,
						columns: 2,
						colsize: 2,
						formatter: (v, df, opts, row) =>
							escape(this.itemDetails(row)?.custom_specifications),
					},
					2,
				]);
			if (labels && visible.some(([df]) => df.fieldname === "actual_qty")) {
				visible.push([
					{
						fieldname: previewField,
						fieldtype: "Data",
						label: __(labels[2]),
						read_only: 1,
						columns: 2,
						colsize: 2,
						formatter: (value, df, options, row) => this.balanceCell(row, true),
					},
					2,
				]);
			}
			grid.visible_columns = visible;
			grid.user_defined_columns = visible.map(([df]) => df);
		}

		preparePasteColumns(row) {
			if (this.configuredRows.has(row)) return;
			this.configuredRows.add(row);
			const nativeColumns = row.get_visible_columns.bind(row);
			row.get_visible_columns = (blacklist = []) => {
				if (!this.mode) return nativeColumns(blacklist);
				return this.grid.user_defined_columns.filter(
					({ fieldname, read_only }) =>
						!read_only &&
						!blacklist.includes(fieldname) &&
						!(this.legacyPaste && this.usesLocation(fieldname))
				);
			};
		}

		markLegacyIssuePaste(event) {
			if (!columnsByType[this.mode] || event.target.dataset.fieldname !== "item_code")
				return;
			// Preserve existing two-column SKU / quantity sheets without changing the grid order.
			const data = frappe.utils.get_clipboard_data(event);
			if (!data) return;
			const rows = frappe.utils.csv_to_array(data, "\t");
			if (
				rows[0]?.length !== 2 ||
				rows.some((row) => row.length > 2) ||
				this.grid.control.get_field(rows[0][0])
			)
				return;
			const decimal = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i;
			if (
				rows.some(
					([, value]) =>
						value?.trim() && !decimal.test(strip_number_groups(value.trim()))
				)
			) {
				event.preventDefault();
				event.stopImmediatePropagation();
				frappe.show_alert({
					message: __(
						"Paste item code and quantity, or add a source location column before quantity."
					),
					indicator: "orange",
				});
				return;
			}
			this.legacyPaste = true;
			queueMicrotask(() => {
				this.legacyPaste = false;
			});
		}

		update() {
			if (this.mode) this.read();
		}

		reload() {
			this.queryKey = null;
			this.update();
		}

		async render() {
			if (!this.mode) return;
			const doc = this.frm.doc;
			this.locationPicker.seedRows(doc.items);
			const rows = this.grid.grid_rows.filter((row) => row?.doc);
			const itemCodes = this.reads("item_code")
				? [...new Set(rows.map((row) => row.doc.item_code).filter(Boolean))].sort()
				: [];
			const warehouses = [
				...new Set(rows.flatMap(({ doc: row }) => this.locations(row)).filter(Boolean)),
			].sort();
			const key = JSON.stringify([this.frm.docname, doc.company, itemCodes, warehouses]);
			for (const field of [
				"actual_qty",
				previewField,
				sourceWarehouseField,
				targetWarehouseField,
				specField,
			]) {
				this.grid.header_search?.search_columns?.[field]
					?.find("input")
					.prop("disabled", true)
					.addClass("invisible");
			}
			this.renderTotals();
			if (key === this.queryKey) {
				this.renderBalances(rows);
				return;
			}

			this.queryKey = key;
			this.stock = null;
			const canQuery =
				doc.company &&
				(itemCodes.length || warehouses.length) &&
				frappe.boot.versions?.custom_filters;
			this.stockState = canQuery ? "loading" : "unavailable";
			this.renderBalances(rows);
			if (!canQuery) return;

			try {
				const snapshot = await frappe.xcall(
					"custom_filters.warehouse_query.stock_entry_line_preview",
					{
						company: doc.company,
						item_codes: itemCodes,
						warehouses,
						stock_entry: this.frm.is_new() ? undefined : doc.name,
					},
					"POST",
					{ silent: true }
				);
				if (this.frm.docname !== doc.name || this.queryKey !== key) return;
				this.stock = {
					items: new Map((snapshot?.items || []).map((item) => [item.name, item])),
					warehouses: new Set(snapshot?.warehouses || []),
					locations: new Map(Object.entries(snapshot?.locations || {})),
					balances: new Map(
						(snapshot?.balances || []).map((bin) => [
							itemLocation(bin.item_code, bin.warehouse),
							bin.actual_qty == null ? NaN : Number(bin.actual_qty),
						])
					),
					zeroItems: new Set(snapshot?.zero_scope?.items || []),
					zeroWarehouses: new Set(snapshot?.zero_scope?.warehouses || []),
				};
				this.stockState = "ready";
				this.renderBalances(this.grid.grid_rows.filter((row) => row?.doc));
			} catch {
				if (this.frm.docname !== doc.name || this.queryKey !== key) return;
				this.stockState = "unavailable";
				this.renderBalances(this.grid.grid_rows.filter((row) => row?.doc));
			}
		}

		renderBalances(rows) {
			const canForecast =
				StockEntryItems.independentLocations(this.frm.doc) &&
				this.reads(
					"item_code",
					"qty",
					"uom",
					"stock_uom",
					"conversion_factor",
					"transfer_qty",
					"actual_qty"
				) &&
				(this.isIssue || this.reads("t_warehouse")) &&
				(this.mode === "Material Receipt" || this.reads("s_warehouse"));
			const changes = new Map();
			for (const row of canForecast ? this.frm.doc.items || [] : []) {
				const qty = flt(
					flt(row.qty) * flt(row.conversion_factor),
					precision("transfer_qty", row)
				);
				const [from, to] = this.locations(row);
				if (!row.item_code || !qty) continue;
				for (const [warehouse, delta] of [
					[from, -qty],
					[to, qty],
				]) {
					if (!warehouse) continue;
					const key = itemLocation(row.item_code, warehouse);
					changes.set(key, (changes.get(key) || 0) + delta);
				}
			}
			this.changes = canForecast ? changes : null;
			for (const row of rows) {
				for (const field of displayFields) {
					const col = row.columns[field];
					if (col)
						col.static_area.html(frappe.format(row.doc[field], col.df, null, row.doc));
				}
			}
		}

		renderTotals() {
			const output = this.total.find("strong");
			if (!this.reads("qty", "uom", "item_code")) {
				output.text("—");
				return;
			}
			const totals = new Map();
			for (const row of this.frm.doc.items || []) {
				if (row.item_code && !row.uom && !this.reads("stock_uom")) {
					output.text("—");
					return;
				}
				const unit = row.uom || row.stock_uom;
				if (!row.item_code || !unit) continue;
				const total = totals.get(unit) || { qty: 0, digits: 0 };
				total.qty += flt(row.qty);
				total.digits = Math.max(total.digits, precision("qty", row));
				totals.set(unit, total);
			}
			const format = this.isReceipt ? fullQuantity : quantity;
			const text = [...totals].map(
				([unit, total]) => format(flt(total.qty, total.digits)) + " " + __(unit)
			);
			output.text(text.join(" · ") || "—");
		}

		sideLabels(row, side) {
			return row && this.stock?.locations.get(this.locations(row)[side]);
		}

		balanceCell(row, forecast) {
			if (!this.reads("item_code", "actual_qty", "stock_uom") || !row?.item_code) return "";
			const [from, to] = this.locations(row);
			const target =
				this.mode === "Material Receipt" ||
				(forecast && this.mode === "Material Transfer");
			const warehouse = target ? to : from;
			const key = itemLocation(row.item_code, warehouse);
			const allowed = this.stock?.warehouses.has(warehouse) && this.itemDetails(row);
			const message = (label) => (this.isReceipt ? status(label) : "—");
			if (!warehouse)
				return message(
					this.reads("t_warehouse") &&
						this.locationPicker.hasSelection(row, "t_warehouse")
						? "Select destination location"
						: "Select destination warehouse"
				);
			if (this.stockState === "loading") return message("Checking stock");
			if (!this.stock) return message("Cannot read stock");
			if (!allowed || (forecast && !this.changes)) return message("Stock not accessible");
			const safeZero =
				this.stock.zeroItems.has(row.item_code) &&
				this.stock.zeroWarehouses.has(warehouse);
			const before = this.stock.balances.get(key) ?? (safeZero ? 0 : NaN);
			if (!Number.isFinite(before)) return message("Stock not accessible");
			// Bin quantities use nine decimal places in the stock ledger database.
			const value = forecast ? flt(before + (this.changes.get(key) || 0), 9) : before;
			const current =
				forecast && this.mode === "Material Transfer"
					? small(__("Current Stock {0}", [quantity(before)]))
					: "";
			return this.formatQuantity(value, row.stock_uom, { inline: true }) + current;
		}

		locations(row) {
			return [
				this.usesLocation("s_warehouse") && this.reads("s_warehouse") && row.s_warehouse,
				this.usesLocation("t_warehouse") && this.reads("t_warehouse") && row.t_warehouse,
			];
		}

		itemDetails(row) {
			return this.reads("item_code") ? this.stock?.items.get(row?.item_code) : undefined;
		}

		formatQuantity(value, unit, options) {
			const text = this.isReceipt ? fullQuantity(value) : quantity(value);
			const unitLabel = text && unit ? " <small>" + escape(__(unit)) + "</small>" : "";
			return frappe.form.formatters._right(text + unitLabel, options);
		}
	}

	frappe.provide("frappe.deeplinkerp");
	frappe.deeplinkerp.StockEntryItems = StockEntryItems;
})();
