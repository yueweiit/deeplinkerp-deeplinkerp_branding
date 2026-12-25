(() => {
	"use strict";

	const stockBalance = "Stock Balance";
	const stockLocationColumn = "dlp_stock_location";
	const locationTables = new WeakSet();
	const stockChart = "Stock Value by Item Group";
	const amountDecimals = 2;
	const amountFields = new Set([
		"bal_val",
		"opening_val",
		"in_val",
		"out_val",
		"val_rate",
		"val_rate_alt",
	]);
	// Match the stored stock quantity scale without using the site's calculation precision.
	const stockDigits = new Intl.NumberFormat("en-US", {
		useGrouping: false,
		maximumFractionDigits: 9,
	});
	const convertedDigits = new Intl.NumberFormat("en-US", {
		useGrouping: false,
		maximumSignificantDigits: 15,
	});

	installStockHome();
	installBinList();
	installStockBalance();

	function installStockHome() {
		const widgets = frappe.widget.widget_factory;
		widgets.number_card = class extends widgets.number_card {
			constructor(options) {
				const inStock = onStockHome();
				super(options);
				this.stockDisplay = inStock;
			}

			render_number() {
				if (this.stockDisplay) {
					const text = formatCard(this);
					if (text !== "") this.formatted_number = text;
				}
				return super.render_number();
			}
		};
		widgets.chart = class extends widgets.chart {
			constructor(options) {
				const inStock = onStockHome();
				super(options);
				this.stockDisplay = inStock;
			}

			get_chart_args() {
				const args = super.get_chart_args();
				if (this.stockDisplay && this.chart_doc.name === stockChart) {
					args.tooltipOptions = {
						...args.tooltipOptions,
						formatTooltipY: (value) => formatAmount(value, this.chart_doc.currency),
					};
				}
				return args;
			}
		};
	}

	function installBinList() {
		const settings = (frappe.listview_settings.Bin ||= {});
		const onload = settings.onload;
		settings.onload = function (list) {
			onload?.call(this, list);
			const beforeRender = list.settings.before_render;
			list.settings = {
				...list.settings,
				before_render() {
					beforeRender?.call(this);
					formatBinColumns(list.columns);
				},
			};
		};
	}

	function formatBinColumns(columns) {
		for (const column of columns) {
			const df = column.df;
			if (df?.fieldtype !== "Float") continue;
			const name = df.fieldname;
			const format =
				name.endsWith("_qty") || name === "reserved_stock"
					? formatQuantity
					: name === "stock_value" || name === "valuation_rate"
					? formatAmount
					: null;
			if (!format) continue;
			// Use the raw row: the native list passes an empty string to formatters for zero.
			column.df = {
				...df,
				formatter: (_value, field, _options, row) => format(row[field.fieldname]),
			};
		}
	}

	function installStockBalance() {
		frappe.provide("frappe.query_reports");
		const wrapped = new WeakSet();
		let current;
		const set = (settings) => {
			current = settings;
			if (!settings || wrapped.has(settings)) return;
			if (
				settings.filters?.some(
					(field) =>
						field.fieldname === "warehouse" && field.fieldtype === "MultiSelectList"
				)
			) {
				const nativeOnload = settings.onload;
				settings.onload = async function (report) {
					await nativeOnload?.call(this, report);
					if (report.report_name !== stockBalance) return;
					configureWarehouseFilter(report);
					configureWarehouseResults(report);
				};
			}
			const native = settings.formatter;
			settings.formatter = function (value, row, column, data, defaultFormat, filter) {
				const display =
					frappe.query_report?.report_name === stockBalance
						? (val, row, col, doc) =>
								formatBalanceCell(val, row, col, doc, defaultFormat)
						: defaultFormat;
				return native
					? native.call(this, value, row, column, data, display, filter)
					: display(value, row, column, data);
			};
			wrapped.add(settings);
		};
		set(frappe.query_reports[stockBalance]);
		// Leave the entry undefined until Frappe loads the native report, including its filters and actions.
		Object.defineProperty(frappe.query_reports, stockBalance, {
			configurable: true,
			enumerable: true,
			get: () => current,
			set,
		});
	}

	function configureWarehouseFilter(report) {
		const field = report.get_filter("warehouse", false);
		const choices = new Map();
		const load = (args) =>
			frappe
				.xcall(
					"custom_filters.warehouse_display.stock_balance_warehouses",
					{
						company: report.get_filter_value("company") || "",
						warehouse_type: report.get_filter_value("warehouse_type") || "",
						...args,
					},
					"GET",
					{ silent: !("txt" in args) }
				)
				.then((rows) =>
					rows.map(({ value, label, description }) => {
						const option = {
							value,
							label: frappe.utils.escape_html(label),
							description: frappe.utils.escape_html(description),
						};
						choices.set(value, option);
						return option;
					})
				);

		const updateStatus = field.update_status;
		const renderSelection = () => {
			const values = field.get_value();
			field._selected_values = values.map(
				(value) =>
					choices.get(value) || {
						value,
						label: frappe.utils.escape_html(value),
						description: "",
					}
			);
			if (values.length === 1) field.set_status(field._selected_values[0].label);
			else updateStatus.call(field);
		};
		field.df = {
			...field.df,
			get_data: (txt) =>
				load({ txt }).then((options) => {
					renderSelection();
					return options;
				}),
		};
		const prompt = __("Search by location code");
		field.$filter_input.attr({ placeholder: prompt, "aria-label": prompt });
		field.update_status = function () {
			renderSelection();
			// A saved filter or a link from the tree can be applied before options have loaded.
			const missing = this.get_value().filter((value) => !choices.has(value));
			if (missing.length)
				load({ selected: missing })
					.then(renderSelection)
					.catch(() => {});
		};
		field.update_status();
	}

	function configureWarehouseResults(report) {
		if (locationTables.has(report)) return;
		locationTables.add(report);
		const render = report.render_datatable;
		let pending, displayed;

		report.render_datatable = function (...args) {
			const rows = this.data;
			// Build current native row indexes before the report actions become available.
			const result = render.apply(this, args);
			const grid = this.datatable;
			const gridRows = grid?.datamanager.data;
			const warehouse = grid?.options.columns.find(
				({ fieldname, fieldtype }) => fieldname === "warehouse" && fieldtype === "Link"
			);
			if (
				this.report_name !== stockBalance ||
				!warehouse ||
				!gridRows?.length ||
				gridRows[0] !== rows[0]
			) {
				if (pending) {
					pending = null;
					this.$report.css("visibility", "");
				}
				return result;
			}
			if (displayed?.rows === rows) return showWarehouseColumns(grid, displayed.labels);
			if (pending?.rows === rows) return result;
			const request = { rows, ajax: this.last_ajax };
			pending = request;
			this.$report.css("visibility", "hidden");
			const warehouses = [
				...new Set(gridRows.map(({ warehouse }) => warehouse).filter(Boolean)),
			];
			return frappe
				.xcall(
					"custom_filters.warehouse_display.stock_balance_location_labels",
					{
						warehouses,
					},
					"POST",
					{ silent: true }
				)
				.catch(() => ({}))
				.then((labels) => {
					if (pending !== request) return;
					pending = null;
					this.$report.css("visibility", "");
					if (
						this.report_name !== stockBalance ||
						this.data !== rows ||
						this.last_ajax !== request.ajax
					)
						return;
					displayed = { rows, labels };
					showWarehouseColumns(this.datatable, labels);
				});
		};
	}

	function showWarehouseColumns(grid, labels) {
		const columns = grid.options.columns.slice();
		const index = columns.findIndex(
			({ fieldname, fieldtype }) => fieldname === "warehouse" && fieldtype === "Link"
		);
		if (index < 0) return;
		const warehouse = columns[index];
		columns.splice(
			index,
			1,
			{
				...warehouse,
				width: Math.max(204, warehouse.width || 0),
				format(...args) {
					const [value, , column, data] = args;
					const label = labels[value]?.warehouse;
					if (label == null) return warehouse.format(...args);
					if (!label || !frappe.model.can_read("Warehouse"))
						return frappe.utils.escape_html(label);
					return frappe.form.formatters.Link(value, column, { label }, data);
				},
			},
			{
				id: stockLocationColumn,
				fieldname: stockLocationColumn,
				name: __("库位"),
				fieldtype: "Data",
				editable: false,
				width: 108,
			}
		);
		// Keep the actual report data and save/export columns untouched.
		grid.refresh(
			grid.datamanager.data.map((row) => ({
				...row,
				[stockLocationColumn]: labels[row.warehouse]?.location || "",
			})),
			columns
		);
	}

	function onStockHome() {
		const [view, workspace] = frappe.get_route();
		return view === "Workspaces" && workspace === "Stock";
	}

	function formatCard({ card_doc: card, number }) {
		if (!hasNumber(number)) return "";
		if (card.name === "Total Stock Value") {
			const compact = card.show_full_number
				? ""
				: frappe.utils.shorten_number(number, frappe.sys_defaults.country, 5);
			const [value, unit] = compact.split(" ");
			// Without an abbreviation, the stock card must keep the sign and cents of the source.
			const amount = formatAmount(unit ? value : number, card.currency);
			return unit ? `${amount} ${unit}` : amount;
		}
		if (card.report_name === "Stock Projected Qty" && card.report_field === "projected_qty") {
			return formatQuantity(number);
		}
		return "";
	}

	function formatBalanceCell(value, row, column, data, defaultFormat) {
		if (amountFields.has(column.fieldname)) {
			return defaultFormat(value, row, { ...column, precision: amountDecimals }, data);
		}
		const alternate = column.fieldname === "alt_uom_bal_qty";
		if (column.convertible === "qty" || alternate) {
			const converted = alternate || column.fieldname.endsWith("_alt");
			return frappe.form.formatters._right(
				formatQuantity(value, converted ? convertedDigits : stockDigits)
			);
		}
		return defaultFormat(value, row, column, data);
	}

	function formatAmount(value, currency) {
		if (!hasNumber(value)) return "";
		return currency
			? format_currency(Number(value), currency, amountDecimals)
			: format_number(Number(value), null, amountDecimals);
	}

	function formatQuantity(value, digits = stockDigits) {
		if (!hasNumber(value)) return "";
		const [integer, fraction] = digits.format(value).split(".");
		const format = get_number_format();
		const grouped =
			integer === "-0" && fraction ? "-0" : format_number(Number(integer), format, 0);
		if (!fraction) return grouped;
		const { decimal_str, group_sep } = get_number_format_info(format);
		return grouped + (decimal_str || (group_sep === "." ? "," : ".")) + fraction;
	}

	function hasNumber(value) {
		return value != null && value !== "" && Number.isFinite(Number(value));
	}
})();
