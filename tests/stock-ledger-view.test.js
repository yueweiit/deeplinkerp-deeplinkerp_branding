const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const { createDom, El } = require("./fixtures/stock-view-dom.js");

const source = fs.readFileSync(path.join(__dirname, "../deeplinkerp_branding/public/js/stock_ledger_view.js"), "utf8");
const STORE_KEY = "dlp_stock_ledger_full_view";

function harness() {
	const dom = createDom();
	const renders = [];
	// Stand-in for frappe.views.QueryReport: the parts the view wraps.
	class QueryReport {
		render_datatable() {
			const columns = this.columns.filter((column) => !column.hidden);
			renders.push({ report: this.report_name, columns });
			this.datatable = { columns };
		}
		setup_filters() { this.setups = (this.setups || 0) + 1; }
		refresh() { this.refreshes = (this.refreshes || 0) + 1; }
	}
	const frappe = {
		views: { QueryReport },
		utils: {
			escape_html: (value) => String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"),
			get_form_link: (doctype, name) => `/desk/${doctype.toLowerCase().replace(/ /g, "-")}/${name}`,
		},
		datetime: { str_to_user: (value) => value },
	};
	const context = vm.createContext({ frappe, __: (text) => text, $: dom.$, document: dom.document,
		getComputedStyle: dom.getComputedStyle, localStorage: dom.localStorage });
	vm.runInContext(source, context);
	return { dom, renders, QueryReport, localStorage: dom.localStorage };
}

function column(fieldname, label, fieldtype, extra = {}) {
	return {
		fieldname, id: fieldname, label, name: label, fieldtype, ...extra,
		format: (value, _row, _column, data) => fieldname === "item_code"
			? `<a href="/desk/item/${value}">${value}: ${data.item_name}</a>`
			: value == null ? "" : String(value),
	};
}

function ledgerColumns() {
	return [
		column("date", "Date", "Datetime"),
		column("item_code", "Item", "Link"),
		column("item_name", "Item Name", "Data"),
		column("stock_uom", "Stock UOM", "Link"),
		column("in_qty", "In Qty", "Float"),
		column("out_qty", "Out Qty", "Float"),
		column("qty_after_transaction", "Balance Qty", "Float"),
		column("warehouse", "Warehouse", "Link"),
		column("item_group", "Item Group", "Link"),
		column("brand", "Brand", "Link"),
		column("valuation_rate", "Valuation Rate", "Currency"),
		column("stock_value_difference", "Value Change", "Currency"),
		column("voucher_type", "Voucher Type", "Data"),
		column("voucher_no", "Voucher #", "Dynamic Link"),
		column("serial_no", "Serial No", "Link", { hidden: 1 }),
		column("company", "Company", "Link"),
	];
}

function issueRows() {
	const shared = { date: "2026-12-10 07:42:09.067938", in_qty: 0, item_group: "NBA1010 Rainbow", brand: null,
		voucher_type: "Stock Entry", voucher_no: "MAT-STE-1", serial_no: null, company: "YUEWEI MX" };
	return [
		{ ...shared, item_code: "NBA1010118231", item_name: "HR X5c 4G", stock_uom: "个", out_qty: -60, qty_after_transaction: 136,
			warehouse: "P01R02P INVENTARIO - YWFM", valuation_rate: 1, stock_value_difference: 0 },
		{ ...shared, item_code: "NBA1020118231", item_name: "HR X5c 4G", stock_uom: "件", out_qty: -50, qty_after_transaction: 0,
			warehouse: "P01R03P INVENTARIO - YWFM", valuation_rate: 0, stock_value_difference: -50 },
		{ ...shared, item_code: "NBA1010118131", item_name: "HR X7d 4G", stock_uom: "个", out_qty: -50, qty_after_transaction: 10,
			warehouse: "P01R02P INVENTARIO - YWFM", valuation_rate: 0, stock_value_difference: 0 },
	];
}

// A report on the shared query-report page: filters form, then the report area.
function report(h, { name = "Stock Ledger", rows = issueRows(), columns = ledgerColumns(), filters = [] } = {}) {
	const r = new h.QueryReport();
	const main = new El(["layout-main-section"]);
	const form = new El(["page-form"]);
	const area = new El(["report-wrapper"]);
	h.dom.body.append(main);
	main.append(form);
	main.append(area);
	main.layoutWidth = 1300;
	area.layoutWidth = 1200;
	Object.assign(r, { report_name: name, columns, data: rows,
		page: { main: h.dom.wrap([main]), page_form: h.dom.wrap([form]) }, $report: h.dom.wrap([area]) });
	r.filters = filters.map(([fieldname, value, fallback]) => {
		const wrapper = new El(["frappe-control"]);
		form.append(wrapper);
		return { df: { fieldname, default: fallback }, get_value: () => value, $wrapper: h.dom.wrap([wrapper]) };
	});
	return { r, main, form, area };
}

const summaryOf = (main) => main.descendants().find((el) => el.classes.has("dlp-sl-summary"));
const fields = (render) => render.columns.map((c) => c.fieldname);

test("simple view keeps the movement columns and shows shared values once in the summary", () => {
	const h = harness();
	const { r, main } = report(h);
	const original = r.columns;
	r.render_datatable();
	assert.deepEqual(fields(h.renders[0]),
		["item_code", "warehouse", "out_qty", "qty_after_transaction", "stock_uom", "stock_value_difference"]);
	const summary = summaryOf(main).innerHTML;
	assert.match(summary, /href="\/desk\/stock-entry\/MAT-STE-1"/);
	assert.match(summary, /2026-12-10 07:42</);
	assert.match(summary, /Lines<\/span> <b>3</);
	assert.match(summary, /Show all columns/);
	assert.equal(r.columns, original, "the report keeps its own column list");
	assert.ok(original.every((c) => c.width === undefined), "original columns are not modified");
});

test("warehouse cells drop the company suffix in the simple view", () => {
	const h = harness();
	const { r } = report(h);
	r.render_datatable();
	const warehouse = h.renders[0].columns.find((c) => c.fieldname === "warehouse");
	const row = issueRows()[0];
	assert.equal(warehouse.format(row.warehouse, [], warehouse, row), "P01R02P INVENTARIO");
});

test("show all columns keeps every visible column; the toggle switches back and is remembered", () => {
	const h = harness();
	h.localStorage.setItem(STORE_KEY, "1");
	const { r, main } = report(h);
	r.render_datatable();
	assert.deepEqual(fields(h.renders[0]),
		ledgerColumns().filter((c) => !c.hidden).map((c) => c.fieldname));
	assert.match(summaryOf(main).innerHTML, /Simple view/);
	summaryOf(main).handlers.click();
	assert.equal(h.localStorage.getItem(STORE_KEY), "0");
	assert.equal(h.renders.length, 2);
	assert.equal(fields(h.renders[1]).includes("item_group"), false);
});

test("column widths fit the longest text even while the page is still hidden on first load", () => {
	const h = harness();
	const { r, main } = report(h);
	main.hidden = true; // first load: nothing on the report page is laid out yet
	const long = "X".repeat(80);
	r.data = issueRows().map((row, index) => (index === 1 ? { ...row, warehouse: long } : row));
	r.render_datatable();
	const width = (name) => h.renders[0].columns.find((c) => c.fieldname === name).width;
	const longestItem = "NBA1010118231: HR X5c 4G".length;
	assert.equal(width("item_code"), longestItem * 8 + 10 + 4);
	assert.equal(width("out_qty"), "Out Qty".length * 8 + 10 + 12, "header wider than the numbers");
	assert.equal(width("warehouse"), 420, "very long text is capped");
	assert.ok(h.dom.body.descendants().every((el) => !el.classes.has("datatable")), "measuring cells are removed");
});

test("spare width goes to the text columns so the table spans the report area", () => {
	const h = harness();
	const { r, area } = report(h);
	r.render_datatable();
	const total = h.renders[0].columns.reduce((sum, c) => sum + c.width, 0);
	assert.ok(total <= area.layoutWidth - 60 && total > area.layoutWidth - 60 - 3);
});

test("rarely used filters fold behind More filters; filters with a value stay visible", () => {
	const h = harness();
	const { r, form } = report(h, { filters: [
		["company", "YUEWEI MX"], ["voucher_no", "MAT-STE-1"], ["item_group", ""], ["brand", "ACME"],
		["valuation_field_type", "Currency", "Currency"], ["warehouse", []],
	] });
	r.render_datatable();
	assert.ok(form.classes.has("dlp-sl-folded"));
	const wrappers = Object.fromEntries(r.filters.map((f) => [f.df.fieldname, f.$wrapper[0].classes]));
	assert.ok(wrappers.item_group.has("dlp-sl-secondary") && !wrappers.item_group.has("dlp-sl-set"));
	assert.ok(wrappers.brand.has("dlp-sl-set"));
	assert.ok(!wrappers.warehouse.has("dlp-sl-secondary"), "primary filters never fold");
	const more = form.children.find((el) => el.classes.has("dlp-sl-more"));
	assert.match(more.innerHTML, /More filters \(2\)/);
	more.handlers.click();
	assert.ok(form.classes.has("dlp-sl-open"));
});

test("opening another report on the shared page leaves no summary, folding or column changes behind", () => {
	const h = harness();
	const { r, main, form } = report(h, { filters: [["item_group", ""]] });
	r.render_datatable();
	r.report_name = "Stock Balance";
	r.setup_filters();
	assert.equal(r.setups, 1);
	assert.equal(summaryOf(main), undefined);
	assert.ok(!form.classes.has("dlp-sl-folded"));
	assert.ok(form.children.every((el) => !el.classes.has("dlp-sl-more") && !el.classes.has("dlp-sl-secondary")));
	const plain = [{ fieldname: "item", width: 123 }, { fieldname: "qty", width: 80 }];
	r.columns = plain;
	r.render_datatable();
	assert.deepEqual(h.renders[1].columns, plain);
	assert.equal(summaryOf(main), undefined);
});

test("a rerun drops the old summary until the new results draw it again", () => {
	const h = harness();
	const { r, main } = report(h);
	r.render_datatable();
	r.refresh();
	assert.equal(r.refreshes, 1);
	assert.equal(summaryOf(main), undefined);
	r.render_datatable();
	assert.ok(summaryOf(main));
});

test("other reports are passed through untouched", () => {
	const h = harness();
	const columns = [{ fieldname: "account", width: 200 }];
	const { r, main } = report(h, { name: "General Ledger", columns });
	r.render_datatable();
	assert.equal(h.renders[0].columns[0], columns[0]);
	assert.equal(columns[0].width, 200);
	assert.equal(summaryOf(main), undefined);
});
