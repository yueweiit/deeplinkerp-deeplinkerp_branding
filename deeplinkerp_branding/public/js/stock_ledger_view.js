// Stock Ledger report (物料凭证): a simple view and columns sized to their content.
// Simple view hides columns that are empty in every row, moves values shared by every row
// into a summary line, and folds rarely used filters behind "More filters".
// Both views size every column to its longest text. Export is unaffected: it runs on the server.
(() => {
	const REPORT = "Stock Ledger";
	const STORE_KEY = "dlp_stock_ledger_full_view";
	const t = (key) => __(key, null, "Stock movement");
	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

	const PRIMARY_FILTERS = new Set([
		"company",
		"from_date",
		"to_date",
		"warehouse",
		"item_code",
		"voucher_no",
	]);
	const ALWAYS_SHOWN = new Set(["item_code", "qty_after_transaction"]);
	// Cost and item detail columns: only in "Show all columns".
	const FULL_ONLY = new Set([
		"item_group",
		"description",
		"incoming_rate",
		"valuation_rate",
		"in_out_rate",
		"stock_value",
	]);
	// Simple view order; columns not listed keep their place after these.
	const SIMPLE_ORDER = [
		"date",
		"item_code",
		"item_name",
		"warehouse",
		"in_qty",
		"out_qty",
		"qty_after_transaction",
		"stock_uom",
		"stock_value_difference",
	];
	// Shown once in the summary line when every row has the same value.
	const SHARED_FIELDS = [
		"date",
		"warehouse",
		"item_group",
		"stock_uom",
		"brand",
		"project",
		"batch_no",
	];
	const SHARED_HIDDEN = new Set([...SHARED_FIELDS, "voucher_type", "voucher_no", "company"]);
	const ABBR = / - [A-Z0-9]{2,8}$/;
	const MIN_WIDTH = 56;
	const MAX_WIDTH = 420;
	const SAMPLE_ROWS = 400;

	const QueryReport = frappe.views && frappe.views.QueryReport;
	if (!QueryReport || QueryReport.prototype.__dlp_stock_ledger_view) return;
	QueryReport.prototype.__dlp_stock_ledger_view = true;

	const isFull = () => localStorage.getItem(STORE_KEY) === "1";
	const isEmpty = (value) => value == null || value === "" || value === 0;

	function sameValue(rows, field) {
		if (rows.length < 2) return undefined;
		const first = rows[0][field];
		if (isEmpty(first)) return undefined;
		return rows.every((row) => row[field] === first) ? first : undefined;
	}

	function shortDateTime(value) {
		if (!value) return "";
		const text = frappe.datetime.str_to_user(String(value).split(".")[0]);
		return text.replace(/(\d{1,2}:\d{2}):\d{2}$/, "$1");
	}

	// ---- column sizing ----
	// Canvas text width ranks the candidates quickly; the widest few are then measured in a
	// hidden cell styled like the real table (tabular digits and letter spacing included).
	const CANDIDATES = 4;
	let canvas;

	const scratch = document.createElement("div");
	function plainText(html) {
		if (html == null) return "";
		if (typeof html !== "string" || html.indexOf("<") === -1) return String(html);
		scratch.innerHTML = html;
		return scratch.textContent;
	}

	// Nested like the real table: some styles (tabular digits) only apply inside .dt-scrollable.
	// Attached to <body>: on first load the report area is still hidden and would measure 0.
	function makeProbe(header) {
		const content = `<div class="dt-cell__content" style="display:inline-block;width:auto;max-width:none;white-space:nowrap;overflow:visible"></div>`;
		const inner = header
			? `<div class="dt-header"><div class="dt-row dt-row-header"><div class="dt-cell dt-cell--header" style="width:auto">${content}</div></div></div>`
			: `<div class="dt-scrollable" style="width:auto;height:auto;overflow:visible"><div class="dt-row"><div class="dt-cell" style="width:auto">${content}</div></div></div>`;
		const $probe = $(
			`<div class="datatable" style="position:absolute;visibility:hidden;left:-9999px;top:0;width:auto">${inner}</div>`
		).appendTo(document.body);
		const el = $probe.find(".dt-cell__content")[0];
		const style = getComputedStyle(el);
		canvas = canvas || document.createElement("canvas");
		const ctx = canvas.getContext("2d");
		const font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
		return {
			rough: (text) => {
				ctx.font = font;
				return ctx.measureText(text).width;
			},
			exact: (html) => {
				el.innerHTML = html == null ? "" : html;
				return el.getBoundingClientRect().width;
			},
			remove: () => $probe.remove(),
		};
	}

	function formatted(column, row) {
		try {
			return column.format(row[column.fieldname], [], column, row);
		} catch (e) {
			return esc(row[column.fieldname]);
		}
	}

	function fitWidths(report, columns, rows) {
		const cell = makeProbe(false);
		const head = makeProbe(true);
		const sample = rows.length > SAMPLE_ROWS ? rows.slice(0, SAMPLE_ROWS) : rows;
		try {
			columns.forEach((column) => {
				const seen = new Map();
				sample.forEach((row) => {
					const html = formatted(column, row);
					const key = typeof html === "string" ? html : String(html);
					if (!seen.has(key)) seen.set(key, cell.rough(plainText(html)));
				});
				const widestCells = [...seen.entries()]
					.sort((a, b) => b[1] - a[1])
					.slice(0, CANDIDATES);
				let widest = head.exact(esc(column.name || column.label || "")) + 12;
				widestCells.forEach(([html]) => (widest = Math.max(widest, cell.exact(html) + 4)));
				column.width = Math.ceil(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, widest)));
			});
		} finally {
			cell.remove();
			head.remove();
		}

		// Leftover space goes to the text columns so the table spans the page.
		const available = report.$report.width() || report.page.main.width() || 0;
		const room = available - 60 - columns.reduce((sum, c) => sum + c.width, 0);
		const textColumns = columns.filter(
			(c) => !["Float", "Int", "Currency", "Percent"].includes(c.fieldtype)
		);
		if (room > 0 && textColumns.length) {
			const extra = Math.floor(room / textColumns.length);
			textColumns.forEach((c) => (c.width += extra));
		}
	}

	// ---- simple view ----
	// The item link already reads "code: name" when the site shows titles in links.
	function itemLinkShowsName(columns, rows) {
		const item = columns.find((c) => c.fieldname === "item_code");
		const row = rows.find((r) => r.item_code && r.item_name && r.item_name !== r.item_code);
		if (!item || !row) return false;
		try {
			return plainText(item.format(row.item_code, [], item, row)).includes(row.item_name);
		} catch (e) {
			return false;
		}
	}

	function simpleColumns(columns, rows) {
		const nameInLink = itemLinkShowsName(columns, rows);
		const rank = (c) => {
			const i = SIMPLE_ORDER.indexOf(c.fieldname);
			return i === -1 ? SIMPLE_ORDER.length : i;
		};
		return columns
			.filter((column) => {
				const field = column.fieldname;
				if (ALWAYS_SHOWN.has(field)) return true;
				if (FULL_ONLY.has(field)) return false;
				if (field === "item_name" && nameInLink) return false;
				if (rows.length && rows.every((row) => isEmpty(row[field]))) return false;
				if (SHARED_HIDDEN.has(field) && sameValue(rows, field) !== undefined) return false;
				return true;
			})
			.sort((a, b) => rank(a) - rank(b));
	}

	function withoutAbbr(column) {
		if (column.fieldname !== "warehouse") return column;
		const format = column.format;
		return Object.assign(column, {
			format: (...args) => {
				const html = format(...args);
				return typeof html === "string"
					? html.replace(/ - [A-Z0-9]{2,8}(<\/a>|$)/, "$1")
					: html;
			},
		});
	}

	function renderSummary(report, rows, full) {
		report.page.main.find(".dlp-sl-summary").remove();
		const parts = [];
		if (!full) {
			const voucherNo = sameValue(rows, "voucher_no");
			if (voucherNo) {
				const voucherType = rows[0].voucher_type;
				const link = voucherType
					? frappe.utils.get_form_link(voucherType, voucherNo)
					: null;
				const label = esc(voucherNo);
				parts.push(`<span><span class="text-muted">${esc(
					__(voucherType || "Voucher No")
				)}</span>
					<b>${link ? `<a href="${link}">${label}</a>` : label}</b></span>`);
			}
			SHARED_FIELDS.forEach((field) => {
				const value = sameValue(rows, field);
				if (value === undefined) return;
				const column = report.columns.find((c) => c.fieldname === field);
				let text = field === "date" ? shortDateTime(value) : String(value);
				if (field === "warehouse") text = text.replace(ABBR, "");
				else if (field === "stock_uom") text = __(text);
				parts.push(`<span><span class="text-muted">${esc(
					column ? column.label : __(field)
				)}</span>
					<b title="${esc(value)}">${esc(text)}</b></span>`);
			});
		}
		if (rows.length)
			parts.push(
				`<span><span class="text-muted">${esc(t("Lines"))}</span> <b>${
					rows.length
				}</b></span>`
			);
		const toggle = full ? t("Simple view") : t("Show all columns");
		$(`<div class="dlp-sl-summary">${parts.join("")}
			<button class="btn btn-xs btn-default dlp-sl-toggle">${esc(toggle)}</button></div>`)
			.insertBefore(report.$report)
			.on("click", ".dlp-sl-toggle", () => {
				localStorage.setItem(STORE_KEY, full ? "0" : "1");
				report.render_datatable();
			});
	}

	// ---- filters ----
	function hasValue(filter) {
		const value = filter.get_value();
		if (Array.isArray(value) ? !value.length : isEmpty(value)) return false;
		return String(value) !== String(filter.df.default == null ? "" : filter.df.default);
	}

	function foldFilters(report, active) {
		const form = report.page && report.page.page_form;
		if (!form) return;
		form.find(".dlp-sl-more").remove();
		form.find(".dlp-sl-secondary").removeClass("dlp-sl-secondary dlp-sl-set");
		form.removeClass("dlp-sl-folded dlp-sl-open");
		if (!active || !report.filters) return;

		let folded = 0;
		report.filters.forEach((filter) => {
			if (PRIMARY_FILTERS.has(filter.df.fieldname) || !filter.$wrapper) return;
			filter.$wrapper
				.addClass("dlp-sl-secondary")
				.toggleClass("dlp-sl-set", hasValue(filter));
			if (!hasValue(filter)) folded++;
		});
		if (!folded) return;
		form.addClass("dlp-sl-folded");
		$(
			`<div class="form-group dlp-sl-more"><button class="btn btn-xs btn-default">${esc(
				t("More filters")
			)} (${folded})</button></div>`
		)
			.appendTo(form)
			.on("click", "button", () => form.toggleClass("dlp-sl-open"));
	}

	// ---- hooks ----
	// All query reports share one page, so undo our additions before it shows another report.
	function reset(report) {
		if (!report.page) return;
		report.page.main.find(".dlp-sl-summary").remove();
		report.page.main.removeClass("dlp-sl-simple");
		foldFilters(report, false);
		report.__dlp_stock_ledger = false;
	}

	// Runs when the page loads a report (also a different one).
	const setupFilters = QueryReport.prototype.setup_filters;
	QueryReport.prototype.setup_filters = function (...args) {
		if (this.__dlp_stock_ledger) reset(this);
		return setupFilters.apply(this, args);
	};

	// Runs on every rerun: drop the old summary; new results draw it again.
	const refresh = QueryReport.prototype.refresh;
	QueryReport.prototype.refresh = function (...args) {
		if (this.__dlp_stock_ledger) this.page.main.find(".dlp-sl-summary").remove();
		return refresh.apply(this, args);
	};

	const renderDatatable = QueryReport.prototype.render_datatable;
	QueryReport.prototype.render_datatable = function (...args) {
		const mine = this.report_name === REPORT;
		if (!mine) {
			if (this.__dlp_stock_ledger) reset(this);
			return renderDatatable.apply(this, args);
		}

		const full = isFull();
		const rows = (this.data || []).filter((row) => row && !row.is_total_row);
		const visible = (this.columns || [])
			.filter((c) => !c.hidden)
			.map((c) => Object.assign({}, c));
		const columns = full ? visible : simpleColumns(visible, rows).map(withoutAbbr);
		this.$report.show(); // the original shows it too; showing first gives the real width
		fitWidths(this, columns, rows);

		// Widths change with the data, so build the table afresh each time.
		if (this.datatable) {
			this.datatable = null;
			this.$report.empty();
		}
		const saved = this.columns;
		const hidden = saved.filter((c) => c.hidden);
		this.columns = columns.concat(hidden);
		this.__dlp_stock_ledger = true;
		try {
			return renderDatatable.apply(this, args);
		} finally {
			this.columns = saved;
			this.page.main.toggleClass("dlp-sl-simple", !full);
			renderSummary(this, rows, full);
			foldFilters(this, !full);
		}
	};
})();
