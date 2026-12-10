const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const { createDom, El } = require("./fixtures/stock-view-dom.js");

const source = fs.readFileSync(path.join(__dirname, "../deeplinkerp_branding/public/js/stock_entry_view.js"), "utf8");

function harness() {
	const dom = createDom();
	const handlers = {};
	const enhanced = [];
	const resize = { enhance_grid(formGrid) { enhanced.push(formGrid); } };
	const frappe = {
		ui: { form: { on(doctype, events) { handlers[doctype] = events; } } },
		utils: { escape_html: (value) => String(value).replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;") },
		form: { formatters: { Link: (value) => `<a href="/desk/item/${value}">${value}</a>` } },
		format: (value) => `$ ${Number(value).toFixed(2)}`,
	};
	const context = vm.createContext({ frappe, __: (text) => text, $: dom.$, window: { CustomFiltersGridColumnResize: resize },
		flt: (value) => parseFloat(value) || 0, format_number: (value, _format, precision) => Number(value).toFixed(precision) });
	vm.runInContext(source, context);
	return { dom, refresh: handlers["Stock Entry"].refresh, resize, enhanced };
}

const docfield = (fieldname, fieldtype) => ({ fieldname, fieldtype, label: fieldname, permlevel: 0 });

function form(h, { docstatus = 1, items }) {
	const page = new El(["page-wrapper"]);
	const gridWrapper = new El(["grid-field"]);
	const container = new El(["form-grid-container"]);
	const head = new El(["form-section"]);
	h.dom.body.append(page);
	page.append(head);
	page.append(gridWrapper);
	gridWrapper.append(container);
	const nativeSetup = function () { this.visible_columns = "native"; this.native = (this.native || 0) + 1; };
	const grid = {
		fields_map: Object.fromEntries([["item_code", "Link"], ["item_name", "Data"], ["s_warehouse", "Link"], ["t_warehouse", "Link"],
			["qty", "Float"], ["amount", "Currency"], ["basic_rate", "Currency"]].map(([f, t]) => [f, docfield(f, t)])),
		meta: { masked_fields: [] },
		wrapper: h.dom.wrap([gridWrapper]),
		setup_visible_columns: nativeSetup,
		reset_grid() { this.setup_visible_columns(); },
	};
	const frm = {
		doc: { docstatus, items },
		page: { wrapper: page },
		get_perm: () => true,
		get_field: (field) => (field === "items" ? { grid }
			: field === "stock_entry_type" ? { section: { wrapper: h.dom.wrap([head]) } } : null),
	};
	return { frm, grid, page, head, container, gridWrapper, nativeSetup };
}

const row = (item, extra = {}) => ({ item_code: item, item_name: `${item} name`, qty: 10, uom: "Nos", amount: 0, basic_rate: 0, ...extra });
// Arrays built inside the vm context fail deepStrictEqual against this realm's arrays.
const columns = (grid) => Array.from(grid.visible_columns, ([df, width]) => [df.fieldname, width]);
const summary = (f) => f.gridWrapper.children.find((el) => el.classes.has("dlp-se-view-summary"));

test("drafts keep the native editing grid", () => {
	const h = harness();
	const f = form(h, { docstatus: 0, items: [row("A")] });
	h.refresh(f.frm);
	assert.equal(f.grid.setup_visible_columns, f.nativeSetup);
	assert.ok(!f.page.classes.has("dlp-se-view"));
	assert.equal(summary(f), undefined);
});

test("a submitted issue shows item, quantity and amount within 10 grid units; the shared warehouse moves to the summary", () => {
	const h = harness();
	const items = [
		row("A", { s_warehouse: "WH-1 Main - YW", qty: 60, uom: "pieza" }),
		row("B", { s_warehouse: "WH-1 Main - YW", qty: 40, uom: "pieza", amount: 50, basic_rate: 1.25 }),
		row("C", { s_warehouse: "WH-1 Main - YW", qty: 5, uom: "caja" }),
	];
	const f = form(h, { items });
	h.refresh(f.frm);
	assert.deepEqual(columns(f.grid), [["item_code", 6], ["qty", 2], ["amount", 2]]);
	assert.ok(f.page.classes.has("dlp-se-view"));
	assert.ok(f.head.classes.has("dlp-se-view-head"));
	const text = summary(f).innerHTML;
	assert.match(text, /Source Warehouse<\/span> <b>WH-1 Main - YW</);
	assert.match(text, /Lines<\/span> <b>3</);
	assert.match(text, /100 pieza · 5 caja/);
	assert.equal(f.gridWrapper.children.indexOf(summary(f)) + 1, f.gridWrapper.children.indexOf(f.container),
		"summary sits right above the table");
});

test("item cells show the item name below the code; amount cells show the rate or a dash", () => {
	const h = harness();
	const items = [row("A", { s_warehouse: "W - YW", amount: 50, basic_rate: 1.25 }), row("B", { s_warehouse: "W - YW" })];
	const f = form(h, { items });
	h.refresh(f.frm);
	const [item, , amount] = f.grid.visible_columns.map(([df]) => df);
	assert.match(item.formatter("A", item, {}, items[0]), /<a href="\/desk\/item\/A">A<\/a><span class="dlp-se-view-name" title="A name">A name<\/span>/);
	assert.match(amount.formatter(50, amount, {}, items[0]), /\$ 50\.00<small>@ \$ 1\.25<\/small>/);
	assert.match(amount.formatter(0, amount, {}, items[1]), /—/);
});

test("when both warehouses differ, amount gives way so the material column stays readable", () => {
	const h = harness();
	const items = [
		row("A", { s_warehouse: "S1 Stores - YW", t_warehouse: "T1 Line - YW", amount: 10 }),
		row("B", { s_warehouse: "S2 Stores - YW", t_warehouse: "T2 Line - YW", amount: 20 }),
	];
	const f = form(h, { items });
	h.refresh(f.frm);
	assert.deepEqual(columns(f.grid), [["item_code", 4], ["s_warehouse", 2], ["t_warehouse", 2], ["qty", 2]]);
	const warehouse = f.grid.visible_columns[1][0];
	const cell = warehouse.formatter("S1 Stores - YW");
	assert.match(cell, /<span class="dlp-se-view-wh">S1<\/span><span class="dlp-se-view-name">Stores<\/span>/);
	assert.doesNotMatch(cell.replace(/title="[^"]*"/, ""), /- YW/);
});

test("returning to a draft (amend flow) restores the native grid and removes the summary", () => {
	const h = harness();
	const f = form(h, { items: [row("A", { s_warehouse: "W - YW" }), row("B", { s_warehouse: "W - YW" })] });
	h.refresh(f.frm);
	f.frm.doc.docstatus = 0;
	h.refresh(f.frm);
	assert.equal(f.grid.visible_columns, "native");
	assert.ok(!f.page.classes.has("dlp-se-view"));
	assert.equal(summary(f), undefined);
});

test("saved per-user column widths are skipped only inside this view", () => {
	const h = harness();
	const f = form(h, { items: [row("A")] });
	h.refresh(f.frm);
	const inside = new El(["form-grid"]);
	f.container.append(inside);
	const elsewhere = new El(["form-grid"]);
	h.dom.body.append(elsewhere);
	h.resize.enhance_grid(inside);
	h.resize.enhance_grid(elsewhere);
	assert.deepEqual(h.enhanced, [elsewhere]);
});
