const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
require("../deeplinkerp_branding/public/js/purchase_workflow.js");
const modulePath = path.join(
	__dirname,
	"../deeplinkerp_branding/public/js/purchase_order_list.js"
);
const grid = fs.existsSync(modulePath) ? require(modulePath) : {};
function production(name) {
	assert.equal(typeof grid[name], "function", `${name} must be available`);
	return grid[name];
}
const fields = [
	"transaction_date",
	"supplier",
	"supplier_name",
	"status",
	"schedule_date",
	"company",
	"currency",
	"grand_total",
	"advance_paid",
	"party_account_currency",
	"advance_payment_status",
	"per_received",
	"per_billed",
	"project",
];
const permitted = new Set(["name", "owner", "docstatus", ...fields]);

test("all query consumers use the same native, quick, and OR filters without mutating saved filters", () => {
	const native = {
		doctype: "Purchase Order",
		fields: ["name"],
		filters: [["Purchase Order", "project", "=", "P1"]],
		or_filters: [],
		order_by: "transaction_date desc",
		start: 100,
		page_length: 100,
	};
	const snapshot = JSON.stringify(native);
	const args = production("buildQuery")(
		native,
		{
			search: "供应商",
			from_date: "2026-01-01",
			to_date: "2026-01-31",
			company: "Company A",
			status: "Draft",
			advance_payment_status: "Initiated",
		},
		permitted
	);
	const requests = production("buildRequests")(
		args,
		["name", "advance_paid", "grand_total"],
		permitted
	);
	for (const request of [requests.count, requests.summary, requests.export]) {
		assert.deepEqual(request.filters, args.filters);
		assert.deepEqual(request.or_filters, args.or_filters);
	}
	assert.ok(args.filters.some((f) => f[1] === "transaction_date" && f[2] === ">="));
	assert.ok(args.or_filters.some((f) => f[1] === "name" && f[3] === "%供应商%"));
	assert.ok(args.or_filters.some((f) => f[1] === "supplier_name"));
	assert.equal(JSON.stringify(native), snapshot);
});

test("existing OR filters remain consistent and conflicting quick search is refused", () => {
	const native = {
		filters: [],
		or_filters: [["Purchase Order", "owner", "=", "buyer@example.com"]],
		fields: ["name"],
	};
	const query = production("buildQuery")(native, {}, permitted);
	const requests = production("buildRequests")(query, ["name"], permitted);
	for (const args of [requests.count, requests.summary, requests.export])
		assert.deepEqual(args.or_filters, native.or_filters);
	assert.throws(
		() => production("buildQuery")(native, { search: "different buyer" }, permitted),
		/OR filters/
	);
});

test("purchase header defaults to compact order columns with collapsed material details", () => {
	const { list, env } = bareList();
	const c = production("mount")(list, env);
	const header = list.get_header_html();
	for (const label of [
		"采购内容 / 订单号",
		"公司 / 采购类型",
		"订单日期",
		"订单金额",
		"当前状态",
		"操作",
	])
		assert.ok(header.includes(label), label);
	assert.doesNotMatch(header, /采购订单号|物料编码|物料名称|已入库数量/);
	assert.match(header, /<thead>/);
	assert.doesNotMatch(header, /list-check-all|_sequence|>#[<]/);
	assert.match(header, /<tr[^>]*><th data-fieldname="order_items"[^>]*--dlp-purchase-left:0px/);
	assert.match(header, /<th data-fieldname="receipt_action"[^>]*>操作<\/th><\/tr>/);
	c.setPurchaseBatchMode(true);
	assert.equal((list.get_header_html().match(/list-check-all/g) || []).length, 1);
});
test("purchase main column chooser omits material fields that belong only to expanded details", () => {
	const { list, env } = bareList(),
		c = production("mount")(list, env);
	const chooser = c.$columnsMenu?.value || c.$toolbar?.value || "";
	assert.ok(c.providerColumns || c.providerAllowed, "provider mounted");
	const provider =
		require("../deeplinkerp_branding/public/js/unified_purchase_list.js").configure(
			grid.COLUMNS
		);
	assert.equal(
		provider.columns.some((col) =>
			[
				"item_code",
				"item_name",
				"warehouse",
				"qty",
				"uom",
				"rate",
				"amount",
				"received_qty",
			].includes(col.fieldname)
		),
		false
	);
	assert.doesNotMatch(chooser, /data-column="(?:item_code|qty)"/);
});

test("native header rendering and custom rows share one removable header lifecycle", () => {
	const { list, env } = bareList();
	let fragments = [];
	list.$result = {
		append(html) {
			fragments.push(html);
		},
		find(selector) {
			if (selector === ".list-row-container")
				return {
					remove() {
						fragments = fragments.filter(
							(html) => !html.includes("list-row-container")
						);
					},
				};
			if (selector === ".dlp-custom-list-header")
				return {
					remove() {
						fragments = fragments.filter(
							(html) => !html.includes("dlp-custom-list-header")
						);
					},
				};
			if (selector === ".dlp-custom-table-surface")
				return {
					length: fragments.filter((html) => html.includes("dlp-custom-table-surface"))
						.length,
				};
			return {
				show() {},
				hide() {},
				find() {
					return {
						prop() {
							return this;
						},
					};
				},
			};
		},
	};
	list.render_header = function () {
		this.$result.append(this.get_header_html());
	};
	production("mount")(list, env);
	list.render_header();
	list.render_header(true);
	assert.equal((fragments.join("").match(/<thead>/g) || []).length, 1, "before first rows");
	for (const step of ["initial", "refresh", "page", "back"]) {
		list.render_header(true);
		list.render_list();
		list.render_header();
		list.render_header(true);
		assert.equal((fragments.join("").match(/<thead>/g) || []).length, 1, step);
	}
});

test("export includes visible columns in order and account currency, without any page limit", () => {
	const requests = production("buildRequests")(
		{
			doctype: "Purchase Order",
			filters: [],
			or_filters: [],
			start: 500,
			page_length: 500,
			order_by: "name asc",
		},
		["supplier_name", "advance_paid", "name"],
		permitted
	);
	assert.deepEqual(requests.export.fields, [
		"supplier_name",
		"advance_paid",
		"party_account_currency",
		"name",
	]);
	assert.equal(requests.export.start, 0);
	assert.equal(requests.export.file_format_type, "Excel");
	assert.equal("page_length" in requests.export, false);
	assert.equal("limit_page_length" in requests.export, false);
	assert.equal(requests.count.limit, 0);
	assert.equal(requests.summary.group_by, "currency");
	assert.equal(requests.summary.aggregate_function, "sum");
	assert.equal(requests.summary.aggregate_on_field, "grand_total");
	assert.equal(requests.summary.limit_page_length, 0);
});

test("child-table filters retain native order grouping for both export and the summary read", () => {
	const query = {
		fields: ["name"],
		filters: [["Purchase Order Item", "item_code", "=", "ITEM-A"]],
		or_filters: [],
		group_by: "`tabPurchase Order`.`name`",
		order_by: "name asc",
		start: 100,
		page_length: 100,
	};
	const requests = production("buildRequests")(query, ["name", "grand_total"], permitted);
	assert.equal(requests.export.group_by, query.group_by);
	assert.equal(requests.summary.group_by, query.group_by);
	assert.deepEqual(requests.summary.filters, query.filters);
	assert.deepEqual(requests.summary.or_filters, query.or_filters);
	assert.deepEqual(requests.summary.fields, [
		"name",
		"currency",
		"grand_total",
		"party_account_currency",
		"advance_paid",
	]);
	assert.equal(requests.summary.limit_page_length, 0);
	assert.equal("aggregate_function" in requests.summary, false);
});

test("child-filter currency totals count each order once including zero values", () => {
	const totals = production("currencyTotals")([
		{ name: "PO-1", currency: "USD", grand_total: 120 },
		{ name: "PO-1", currency: "USD", grand_total: 120 },
		{ name: "PO-2", currency: "USD", grand_total: 0 },
		{ name: "PO-3", currency: "MXN", grand_total: "500.5" },
		{ name: "PO-4", currency: "USD", grand_total: 80 },
	]);
	assert.deepEqual(totals, [
		{ currency: "USD", _aggregate_column: 200 },
		{ currency: "MXN", _aggregate_column: 500.5 },
	]);
});

test("the unified summary and bounded rows use the same native child-filter request", async () => {
	const { list, env } = bareList();
	const requests = [];
	env.frappe.call = async (request) => {
		requests.push(request);
		return unifiedPayload(
			[
				{ name: "PO-1", currency: "USD", grand_total: 150 },
				{ name: "PO-2", currency: "USD", grand_total: 50 },
			],
			{ totals: { orders: [{ currency: "USD", amount: 200 }], oa: [] } }
		);
	};
	list.group_by = "`tabPurchase Order`.`name`";
	list.filters = [["Purchase Order Item", "item_code", "=", "ITEM-A"]];
	useNativeRefreshFlow(list, env);
	const controller = production("mount")(list, env);
	await controller.refresh();
	assert.deepEqual(controller.providerPayload.totals.orders, [{ currency: "USD", amount: 200 }]);
	assert.deepEqual(
		list.data.map((doc) => doc.name),
		["PO-1", "PO-2"]
	);
	assert.equal(controller.total, 2);
	assert.equal(requests.length, 1);
	assert.deepEqual(JSON.parse(requests[0].args.native_filters), list.filters);
});

test("missing and forbidden metadata fields are omitted from query and export", () => {
	const meta = {
		fields: fields.map((fieldname) => ({
			fieldname,
			permlevel: fieldname === "advance_paid" ? 1 : 0,
		})),
	};
	meta.fields.find((df) => df.fieldname === "project").is_virtual = 1;
	const allowed = production("allowedFields")(meta, (level) => level === 0, [
		"name",
		"owner",
		"docstatus",
	]);
	assert.equal(allowed.has("advance_paid"), false);
	assert.equal(allowed.has("project"), false);
	assert.equal(allowed.has("unknown_field"), false);
	const query = production("buildQuery")(
		{ doctype: "Purchase Order", fields: ["name", "advance_paid", "unknown_field"] },
		{ advance_payment_status: "Initiated" },
		allowed
	);
	assert.deepEqual(query.fields, ["name"]);
	assert.deepEqual(
		production("buildRequests")(query, ["name", "advance_paid"], allowed).export.fields,
		["name"]
	);
	allowed.delete("grand_total");
	assert.equal(production("buildRequests")(query, ["name"], allowed).summary, null);
});

test("preferences are isolated by site and user and sanitize unknown or duplicate columns", () => {
	const key = production("preferenceKey");
	assert.notEqual(key("site-a", "buyer-a"), key("site-b", "buyer-a"));
	assert.notEqual(key("site-a", "buyer-a"), key("site-a", "buyer-b"));
	assert.match(key("site-a", "buyer-a"), /Purchase%20Order/);
	const allowed = new Set([...permitted, "receipt_action"]);
	const prefs = production("normalizePreferences")(
		{
			density: "untrusted",
			columns: ["supplier_name", "name", "name", "secret", "advance_paid"],
		},
		allowed
	);
	assert.equal(prefs.density, "tight");
	assert.deepEqual(prefs.columns, ["supplier_name", "name", "advance_paid", "receipt_action"]);
	assert.deepEqual(production("normalizePreferences")({ columns: [] }, allowed).columns, [
		"receipt_action",
	]);
});

test("cells distinguish zero and missing values, escape labels, and render percentages numerically", () => {
	const cell = production("renderValue");
	for (const field of ["grand_total", "advance_paid"]) {
		assert.ok(
			grid.COLUMNS.find((column) => column.fieldname === field).width >= 140,
			`${field} must fit two-decimal amounts including their currency suffix`
		);
	}
	const configured = {
		frappe: { boot: { sysdefaults: { currency_precision: "3", float_precision: "8" } } },
	};
	assert.equal(production("formatNumber")(configured, 1.23456, "grand_total"), "1.23");
	assert.equal(production("formatNumber")(configured, 0, "advance_paid"), "0.00");
	assert.equal(production("formatNumber")({}, 1.23456, "grand_total"), "1.23");
	assert.equal(cell("grand_total", { grand_total: 0, currency: "USD" }), "0.00 USD");
	for (const [value, expected] of [
		[1.23456789, "1.23"],
		[-1.239, "-1.24"],
		[9.995, "10.00"],
	]) {
		assert.equal(
			cell("grand_total", { grand_total: value, currency: "USD" }),
			`${expected} USD`
		);
	}
	assert.equal(cell("grand_total", {}), "—");
	assert.equal(cell("per_received", { per_received: 0 }), "0%");
	assert.equal(cell("per_billed", { per_billed: 82.5 }), "82.5%");
	assert.equal(
		cell("supplier_name", { supplier_name: '<img src=x onerror="x">' }),
		"&lt;img src=x onerror=&quot;x&quot;&gt;"
	);
	assert.equal(
		cell("advance_paid", {
			advance_paid: 100,
			currency: "MXN",
			party_account_currency: "USD",
		}),
		"100.00 USD"
	);
	assert.equal(cell("advance_paid", { advance_paid: 0, currency: "MXN" }), "0.00");
	const padded = { number: (value) => value.toFixed(2) };
	for (const [field, doc, expected] of [
		["grand_total", { grand_total: 0, currency: "CNY" }, "0.00 CNY"],
		[
			"advance_paid",
			{ advance_paid: "0.000", currency: "MXN", party_account_currency: "USD" },
			"0.00 USD",
		],
		["per_received", { per_received: 0 }, "0%"],
		["per_billed", { per_billed: "0.00" }, "0%"],
	])
		assert.equal(cell(field, doc, padded), expected);
	assert.equal(cell("grand_total", { grand_total: 1, currency: "CNY" }, padded), "1.00 CNY");
});

function bareList() {
	let nativeLoads = 0;
	let nativeRefreshes = 0;
	const list = {
		doctype: "Purchase Order",
		view_name: "List",
		view: "List",
		meta: { fields: fields.map((fieldname) => ({ fieldname, permlevel: 0 })) },
		fields: [["name", "Purchase Order"]],
		data: [],
		start: 0,
		page_length: 20,
		get_args() {
			return {
				doctype: this.doctype,
				filters: this.filters || [],
				or_filters: this.or_filters || [],
				fields: this.fields.map((f) => f[0]),
				start: this.start,
				page_length: this.page_length,
				order_by: "name asc",
				group_by: this.group_by || null,
			};
		},
		get_call_args() {
			return { method: "frappe.desk.reportview.get", args: this.get_args() };
		},
		no_change(args) {
			const serialized = JSON.stringify(args);
			if (this.last_args === serialized) return true;
			this.last_args = serialized;
			return false;
		},
		prepare_data(response) {
			this.data = this.start ? this.data.concat(response.message) : response.message;
		},
		reset_defaults() {
			this.page_length += this.start;
			this.start = 0;
		},
		refresh() {
			nativeRefreshes++;
			return Promise.resolve();
		},
		get_indicator_html(doc) {
			return `native:${doc.docstatus}`;
		},
		get_form_link(doc) {
			return `/desk/purchase-order/${encodeURIComponent(doc.name)}`;
		},
		get_header_html() {
			return "native header";
		},
		get_list_row_html() {
			return "native row";
		},
		render_list() {},
		render_header() {},
		render_count() {},
		toggle_result_area() {},
		on_filter_change() {},
		settings: {
			onload() {
				nativeLoads++;
			},
			refresh() {},
			get_indicator() {
				return ["Draft", "red"];
			},
			bulk_handler: () => "bulk",
		},
	};
	const env = {
		frappe: {
			listview_settings: { "Purchase Order": list.settings },
			get_route: () => ["List", "Purchase Order", "List"],
			model: { std_fields_list: ["name", "owner", "docstatus"] },
			perm: { has_perm: () => true },
			session: { user: "buyer-a" },
			boot: { sitename: "site-a" },
			router: { on() {} },
		},
	};
	return { list, env, nativeLoads: () => nativeLoads, nativeRefreshes: () => nativeRefreshes };
}

function dispatch(list) {
	const call = list.get_call_args();
	assert.equal(list.no_change(call), false, "native BaseList gates dispatch with no_change");
	return call;
}

function unifiedPayload(rows, extra = {}) {
	return {
		message: {
			rows: rows.map((doc) => ({ ...doc, row_type: "purchase_order" })),
			total_count: rows.length,
			totals: { orders: [], oa: [] },
			...extra,
		},
	};
}

test("installation chains native settings and only mounts a native Purchase Order list once", () => {
	const { list, env, nativeLoads } = bareList();
	const indicator = list.settings.get_indicator;
	const bulk = list.settings.bulk_handler;
	production("install")(env);
	env.frappe.listview_settings["Purchase Order"].onload(list);
	const first = list.dlpPurchaseOrderGrid;
	env.frappe.listview_settings["Purchase Order"].onload(list);
	assert.equal(list.dlpPurchaseOrderGrid, first);
	assert.equal(nativeLoads(), 2);
	assert.equal(list.settings.get_indicator, indicator);
	assert.equal(list.settings.bulk_handler, bulk);
	assert.equal(list.page_length, 100);
	for (const other of [
		{ ...list, dlpPurchaseOrderGrid: undefined, doctype: "Sales Order" },
		{ ...list, dlpPurchaseOrderGrid: undefined, view_name: "Report" },
		{ ...list, dlpPurchaseOrderGrid: undefined, view_name: "Calendar" },
	]) {
		assert.equal(production("mount")(other, env), null);
	}
});

test("installed route callbacks are safe before a Purchase Order controller mounts", () => {
	const { list, env } = bareList(),
		routes = [],
		cancelled = [];
	let clears = 0;
	list.clear_checked_items = () => clears++;
	env.frappe.views = { list_view: { "Purchase Order": {}, "List/Purchase Order/List": list } };
	env.frappe.get_list_view = (doctype) => env.frappe.views.list_view[`List/${doctype}/List`];
	env.frappe.router.on = (_, callback) => routes.push(callback);
	env.DeepLinkERPPurchasePayments = {
		cancelCrossborderForList: (owner) => cancelled.push(owner),
	};
	production("install")(env);
	assert.equal(routes.length, 1);
	for (const route of [
		["List", "Purchase Order", "List"],
		["Form", "Supplier", "S-1"],
	]) {
		env.frappe.get_route = () => route;
		assert.doesNotThrow(() => routes[0]());
		assert.equal(
			list.dlpPurchaseOrderGrid,
			undefined,
			"route change cannot mount a native list before its onload initializes selection DOM"
		);
		assert.equal(clears, 0, "initial route change must not enter native selection mutation");
	}
	env.cur_list = list;
	assert.doesNotThrow(() => routes[0](), "an unmounted cached list is safe on route exit");
	assert.deepEqual(cancelled, [], "no unmounted drawer owner is forwarded");
	env.frappe.get_route = () => ["List", "Purchase Order", "List"];
	env.frappe.listview_settings["Purchase Order"].onload(list);
	assert.ok(list.dlpPurchaseOrderGrid, "native onload remains the owner of first mounting");
});

test("page responses replace rows, retain offset after native reset, and reset to zero on filter changes", () => {
	const { list, env } = bareList();
	const controller = production("mount")(list, env);
	list.data = [{ name: "PO-1" }];
	controller.setPage(1);
	const request = dispatch(list);
	const response = unifiedPayload([{ name: "PO-101" }]);
	request.callback(response);
	list.prepare_data(response);
	list.reset_defaults();
	assert.deepEqual(list.data, response.message.rows);
	assert.equal(list.start, 100);
	assert.equal(list.page_length, 100);
	list.filters = [["Purchase Order", "company", "=", "Company B"]];
	assert.equal(list.get_args().start, 0);
	assert.equal(controller.page, 0);
});

test("a stale native response cannot overwrite a newer query page", () => {
	const { list, env } = bareList();
	const controller = production("mount")(list, env);
	const oldRequest = dispatch(list);
	controller.quick.search = "new";
	const newRequest = dispatch(list);
	const newer = unifiedPayload([{ name: "new" }]);
	newRequest.callback(newer);
	list.prepare_data(newer);
	const older = unifiedPayload([{ name: "old" }]);
	oldRequest.callback(older);
	list.prepare_data(older);
	assert.deepEqual(list.data, newer.message.rows);
});

test("a repeated native no-change check does not invalidate the pending response", () => {
	const { list, env } = bareList();
	production("mount")(list, env);
	const pending = dispatch(list);
	// BaseList obtains args before its no_change guard, even when it will make no request.
	assert.equal(list.no_change(list.get_call_args()), true);
	const response = unifiedPayload([{ name: "PO-1" }]);
	pending.callback(response);
	list.prepare_data(response);
	assert.deepEqual(list.data, response.message.rows);
});

test("first-load settlement follows the rendered request and can attach to a throttled retry", async () => {
	const { list, env, nativeRefreshes } = bareList();
	const tickets = [];
	env.DLPDeskFirstLoad = {
		track(name, retry) {
			assert.equal(name, "Purchase Order");
			const entry = { retry, readyCount: 0, error: null };
			tickets.push(entry);
			return {
				ready: () => entry.readyCount++,
				fail: (error) => {
					entry.error = error;
				},
			};
		},
	};
	const controller = production("mount")(list, env);
	const first = dispatch(list);
	controller.quick.search = "new";
	const second = dispatch(list);
	const old = unifiedPayload([{ name: "OLD" }]);
	first.callback(old);
	list.prepare_data(old);
	list.reset_defaults();
	assert.equal(tickets[0].readyCount, 0);
	assert.equal(
		list.no_change(list.get_call_args()),
		true,
		"the second visit shares the existing request"
	);
	const empty = unifiedPayload([]);
	second.callback(empty);
	list.prepare_data(empty);
	list.reset_defaults();
	assert.equal(tickets[1].readyCount, 0);
	assert.equal(tickets[2].readyCount, 1, "an accepted empty response is ready");
	await tickets[2].retry();
	assert.equal(list.last_args, null);
	assert.equal(nativeRefreshes(), 1);
});

test("the native duplicate gate does not reuse a response that was discarded while filters changed", () => {
	const { list, env } = bareList();
	const controller = production("mount")(list, env);
	const initial = controller.quick.search;
	const first = dispatch(list);
	controller.quick.search = "other filter";
	const response = unifiedPayload([{ name: "stale" }]);
	first.callback(response);
	list.prepare_data(response);
	list.reset_defaults();
	assert.deepEqual(list.data, []);
	controller.quick.search = initial;
	dispatch(list);
});

test("changing page before its throttled request rejects an earlier page response", () => {
	const { list, env } = bareList();
	const controller = production("mount")(list, env);
	const pending = dispatch(list);
	controller.setPage(1);
	const response = unifiedPayload([{ name: "PO-1" }]);
	pending.callback(response);
	list.prepare_data(response);
	assert.deepEqual(list.data, []);
});

test("two actually dispatched requests with identical filters reject the older response", () => {
	const { list, env } = bareList();
	production("mount")(list, env);
	const oldRequest = dispatch(list);
	list.last_args = null; // Native forced refresh dispatches even though the query is identical.
	const newRequest = dispatch(list);
	assert.deepEqual(oldRequest.args, newRequest.args);
	const newer = unifiedPayload([{ name: "current" }]);
	newRequest.callback(newer);
	list.prepare_data(newer);
	const older = unifiedPayload([{ name: "outdated" }]);
	oldRequest.callback(older);
	list.prepare_data(older);
	assert.deepEqual(list.data, newer.message.rows);
});

function nativeDebounce(func, wait) {
	let timeout;
	const debounced = function (...args) {
		clearTimeout(timeout);
		timeout = setTimeout(() => {
			timeout = null;
			func.apply(this, args);
		}, wait);
	};
	debounced.cancel = () => {
		if (!timeout) return false;
		clearTimeout(timeout);
		timeout = null;
		return true;
	};
	return debounced;
}

function realtimeList() {
	const fixture = bareList();
	const { list, env } = fixture;
	let unsubscribes = 0;
	list.pending_document_refreshes = [];
	list.filter_area = { is_being_edited: () => false };
	list.avoid_realtime_update = function () {
		return this.filter_area.is_being_edited() || this.disable_list_update;
	};
	list.disable_realtime_updates = () => {
		unsubscribes++;
	};
	// Native incremental updates bypass prepare_data and append matching names into the page.
	list.process_document_refreshes = function () {
		this.data.push(...this.pending_document_refreshes.map(({ name }) => ({ name })));
		this.pending_document_refreshes = [];
	};
	env.cur_list = list;
	env.frappe.utils = { debounce: nativeDebounce };
	list.debounced_refresh = nativeDebounce(list.process_document_refreshes.bind(list), 2000);
	return { ...fixture, unsubscribes: () => unsubscribes };
}

function useNativeRefreshFlow(list, env) {
	list.refresh = async function () {
		const call = this.get_call_args();
		if (this.no_change(call)) return;
		const response = await env.frappe.call(call);
		call.callback(response);
		this.prepare_data(response);
		this.reset_defaults();
		await this.render_count();
	};
}

test("realtime updates reload the bounded second page and its filtered count and totals", async () => {
	const { list, env } = realtimeList();
	const calls = [];
	const page = Array.from({ length: 20 }, (_, index) => ({ name: `PO-${21 + index}` }));
	env.frappe.call = async (call) => {
		calls.push(call);
		return unifiedPayload(page, {
			total_count: 61,
			totals: { orders: [{ currency: "USD", amount: 620 }], oa: [] },
		});
	};
	useNativeRefreshFlow(list, env);
	const controller = production("mount")(list, env);
	controller.quick.company = "A";
	list.get_args(); // Establish the query before navigating to page 2.
	controller.pageSize = 20;
	controller.setPage(1);
	list.data = page.map((row) => ({ ...row }));
	list.pending_document_refreshes = [{ name: "PO-NEW" }];
	await list.process_document_refreshes();
	assert.deepEqual(
		list.data.map((row) => row.name),
		page.map((row) => row.name)
	);
	assert.equal(list.data.length, 20);
	assert.equal(controller.page, 1);
	assert.equal(calls[0].args.start, 20);
	assert.equal(calls[0].args.page_length, 20);
	assert.equal(calls.length, 1);
	assert.match(calls[0].method, /get_unified_purchase_list$/);
	assert.equal(JSON.parse(calls[0].args.filters).company, "A");
	assert.equal(controller.total, 61);
	assert.deepEqual(controller.providerPayload.totals.orders, [{ currency: "USD", amount: 620 }]);
	assert.deepEqual(list.pending_document_refreshes, []);
});

test("a payment refresh replaces progress and page materials when the order timestamp is unchanged", async () => {
	const { list, env } = realtimeList(),
		order = { name: "PO-1", modified: "unchanged-order" };
	const progress = {
		modified: order.modified,
		settled: 3000,
		order_unpaid: 7000,
		item_fields: ["name", "item_code", "qty"],
		items: [{ name: "POI-1", item_code: "material", qty: 4 }],
	};
	env.frappe.call = async () => unifiedPayload([{ ...order, order_progress: progress }]);
	useNativeRefreshFlow(list, env);
	production("mount")(list, env);
	list.data = [{ ...order, order_progress: { settled: 1000, items: [{ name: "OLD-ITEM" }] } }];
	list.pending_document_refreshes = [{ name: order.name }];
	await list.process_document_refreshes();
	assert.equal(list.data[0].order_progress.settled, 3000);
	assert.equal(list.data[0].order_progress.items, progress.items);
	await list.dlpPurchaseOrderGrid.toggleRowDetails("PO-1");
	assert.match(list.get_list_row_html(list.data[0]), /material/);
	assert.doesNotMatch(list.get_list_row_html(list.data[0]), /OLD-ITEM/);
});

test("a realtime refresh after a filter change cannot accept the old query response", async () => {
	const { list, env } = realtimeList();
	const reads = [];
	env.frappe.call = (call) => new Promise((resolve) => reads.push({ call, resolve }));
	useNativeRefreshFlow(list, env);
	const controller = production("mount")(list, env);
	const older = controller.refresh();
	controller.quick.company = "B";
	list.pending_document_refreshes = [{ name: "changed" }];
	const newer = list.process_document_refreshes();
	assert.equal(reads.length, 2);
	reads[1].resolve(unifiedPayload([{ name: "company B" }]));
	await newer;
	reads[0].resolve(unifiedPayload([{ name: "old query" }]));
	await older;
	assert.deepEqual(
		list.data.map((doc) => doc.name),
		["company B"]
	);
});

test("pending realtime updates honor selection, editing and bulk guards", () => {
	for (const guard of ["selection", "editing", "bulk"]) {
		const { list, env, nativeRefreshes } = realtimeList();
		production("mount")(list, env);
		list.data = [{ name: "existing" }];
		list.pending_document_refreshes = [{ name: "new" }];
		if (guard === "selection") list.$checks = [{ name: "existing" }];
		if (guard === "editing") list.filter_area.is_being_edited = () => true;
		if (guard === "bulk") list.disable_list_update = true;
		list.process_document_refreshes();
		assert.deepEqual(list.data, [{ name: "existing" }], guard);
		assert.equal(nativeRefreshes(), 0, guard);
		assert.equal(list.pending_document_refreshes.length, 1, guard);
	}
});

test("pending realtime updates off the native PO route are cleared and unsubscribe", () => {
	for (const route of [
		["Form", "Purchase Order", "PO-1"],
		["List", "Purchase Order", "Report"],
		["List", "Sales Order", "List"],
	]) {
		const { list, env, nativeRefreshes, unsubscribes } = realtimeList();
		production("mount")(list, env);
		env.frappe.get_route = () => route;
		list.pending_document_refreshes = [{ name: "new" }];
		list.process_document_refreshes();
		assert.deepEqual(list.data, []);
		assert.deepEqual(list.pending_document_refreshes, []);
		assert.equal(nativeRefreshes(), 0);
		assert.equal(unsubscribes(), 1);
	}
});

test("the rebound realtime debounce cancels old pending work and keeps native 2s/15s delays", (context) => {
	context.mock.timers.enable({ apis: ["setTimeout"] });
	for (const delay of [2000, 15000]) {
		const { list, env, nativeRefreshes } = realtimeList();
		list.is_large_table = delay === 15000;
		list.pending_document_refreshes = [{ name: "new" }];
		list.debounced_refresh(); // Constructor's bound native function must not fire after mounting.
		production("mount")(list, env);
		const rebound = list.debounced_refresh;
		production("mount")(list, env);
		assert.equal(list.debounced_refresh, rebound);
		list.debounced_refresh();
		context.mock.timers.tick(delay - 1);
		assert.equal(nativeRefreshes(), 0);
		assert.deepEqual(list.data, []);
		context.mock.timers.tick(1);
		assert.equal(nativeRefreshes(), 1);
		assert.deepEqual(list.data, []);
	}
});

test("old totals cannot replace the totals of the current filtered query", async () => {
	const { list, env } = bareList();
	const pending = [];
	env.frappe.call = (args) => new Promise((resolve) => pending.push({ args, resolve }));
	useNativeRefreshFlow(list, env);
	const controller = production("mount")(list, env);
	const before = controller.refresh();
	list.dlpPurchaseOrderGrid.quick.company = "Company B";
	const after = controller.refresh();
	pending[1].resolve(
		unifiedPayload([{ name: "current" }], {
			total_count: 3,
			totals: { orders: [{ currency: "USD", amount: 400 }], oa: [] },
		})
	);
	await after;
	pending[0].resolve(
		unifiedPayload([{ name: "old" }], {
			total_count: 30,
			totals: { orders: [{ currency: "USD", amount: 9000 }], oa: [] },
		})
	);
	await before;
	assert.equal(list.total_count, 3);
	assert.deepEqual(controller.providerPayload.totals.orders, [{ currency: "USD", amount: 400 }]);
	assert.equal(JSON.parse(pending[1].args.args.filters).company, "Company B");
});

test("the cached list activates on return and removes its body class on forms or other views", () => {
	const { list, env } = bareList();
	const classes = new Set();
	const listeners = [];
	let route = ["List", "Purchase Order", "List"];
	env.document = {
		body: {
			classList: {
				toggle(name, enabled) {
					if (enabled) classes.add(name);
					else classes.delete(name);
				},
			},
		},
	};
	env.frappe.get_route = () => route;
	env.frappe.router.on = (event, callback) => listeners.push(callback);
	env.cur_list = list;
	production("install")(env);
	production("install")(env);
	env.frappe.listview_settings["Purchase Order"].onload(list);
	const controller = list.dlpPurchaseOrderGrid;
	assert.ok(classes.has("dlp-purchase-order-grid-active"));
	for (const next of [
		["Form", "Purchase Order", "PO-1"],
		["List", "Purchase Order", "Report"],
		["List", "Sales Order", "List"],
	]) {
		route = next;
		listeners[0]();
		assert.equal(classes.has("dlp-purchase-order-grid-active"), false);
	}
	route = ["List", "Purchase Order", "List"];
	listeners[0]();
	assert.equal(classes.has("dlp-purchase-order-grid-active"), true);
	assert.equal(list.dlpPurchaseOrderGrid, controller);
	assert.equal(listeners.length, 1);
});

test("native OR filters and quick search remain separate predicates in the unified request", () => {
	const { list, env } = bareList();
	const notices = [];
	env.frappe.show_alert = (notice) => notices.push(notice);
	const controller = production("mount")(list, env);
	controller.quick.search = "buyer";
	list.or_filters = [["Purchase Order", "owner", "=", "other buyer"]];
	const args = list.get_args();
	assert.deepEqual(JSON.parse(args.native_or_filters), list.or_filters);
	assert.equal(JSON.parse(args.filters).search, "buyer");
	assert.equal(controller.quick.search, "buyer");
	assert.equal(notices.length, 0);
});

test("rendered rows retain native selection hooks, native indicator, and escaped order and supplier links", () => {
	const { list, env } = bareList();
	env.__ = (label) =>
		({ "Partially Paid": "部分已付", "Supplier <A>": "must not translate business name" }[
			label
		] || label);
	env.frappe.boot.sysdefaults = { currency_precision: "2", float_precision: "8" };
	env.format_number = (value, _format, precision) => {
		assert.equal(
			precision,
			2,
			"list display must override native global precision without changing data"
		);
		return value.toFixed(precision);
	};
	const controller = production("mount")(list, env);
	controller.setPurchaseBatchMode(true);
	controller.setColumns([
		"name",
		"supplier_name",
		"grand_total",
		"advance_paid",
		"advance_payment_status",
		"status",
	]);
	const doc = {
		name: 'PO/"1',
		row_type: "purchase_order",
		supplier: "SUP/1",
		supplier_name: "Supplier <A>",
		grand_total: 123.456789,
		currency: "MXN",
		advance_paid: 5.6789,
		party_account_currency: "CNY",
		advance_payment_status: "Partially Paid",
		docstatus: 2,
		_idx: 0,
	};
	const html = list.get_list_row_html(doc);
	assert.match(html, /list-row-container/);
	assert.match(html, /list-row-checkbox/);
	const rowClasses = html.match(/class="([^"]*\bdlp-po-grid-row\b[^"]*)"/)[1].split(/\s+/);
	assert.ok(rowClasses.includes("level"), "native drag selection delegates to .level.list-row");
	assert.ok(rowClasses.includes("list-row"));
	assert.match(html, /data-name="PO\/&quot;1"/);
	assert.match(html, /native:2/);
	assert.match(html, /purchase-order\/PO%2F%221/);
	assert.match(html, /supplier\/SUP%2F1/);
	assert.match(html, /Supplier &lt;A&gt;/);
	assert.match(html, />123\.46 MXN<\/td>/);
	assert.match(html, />5\.68 CNY<\/td>/);
	assert.equal(
		doc.grand_total,
		123.456789,
		"display rounding must not alter source amounts or export values"
	);
	assert.match(html, />部分已付<\/td>/);
	assert.equal(
		doc.advance_payment_status,
		"Partially Paid",
		"display translation must not alter the query/export field value"
	);
});

test("purchase order union enables native order selection while source rows only open the completion drawer", () => {
	const { list, env } = bareList();
	const controller = production("mount")(list, env);
	controller.setProviderScope("all", false);
	const call = dispatch(list);
	const po = { name: "PO-1", row_type: "purchase_order", docstatus: 0 };
	const oa = { name: "OA-1", oa_number: "2026-申请", row_type: "oa_request" };
	const response = { message: { rows: [oa, po], total_count: 2 } };
	call.callback(response);
	list.prepare_data(response);
	assert.deepEqual(list.data, [po]);
	controller.setPurchaseBatchMode(true);
	assert.match(list.get_header_html(), /list-check-all/);
	const sourceHTML = list.get_list_row_html(oa);
	assert.match(sourceHTML, /2026-申请/);
	assert.match(sourceHTML, /<button[^>]*data-purchase-source="OA-1"[^>]*>查看<\/button>/);
	assert.doesNotMatch(sourceHTML, /dlp-po-row-more-menu/);
	assert.doesNotMatch(
		sourceHTML,
		/list-row-checkbox|purchase-order\/OA-1|data-doctype="Purchase Order"/
	);
	assert.match(list.get_list_row_html(po), /list-row-checkbox/);
});

test("the default purchase list opens both approved and running intake in place without procurement source tabs", () => {
	const { list, env } = bareList();
	const c = production("mount")(list, env);
	const request = dispatch(list);
	assert.equal(JSON.parse(request.args.filters).scope, "desk");
	assert.equal(c.$purchaseTabs, undefined);
	const source = {
		name: "OA-2",
		row_type: "oa_request",
		intake_stage: "pending",
		source_eligible: true,
		can_edit_source: true,
		company: "YW MOLDES",
		oa_company_from_approval: true,
		oa_items: ["MAT-A <ABS> 2000 KG"],
	};
	const approved = list.get_list_row_html(source);
	assert.match(approved, /MAT-A &lt;ABS&gt; 2000 KG/);
	assert.match(approved, /YW MOLDES/);
	assert.match(approved, /data-purchase-source="OA-2"[^>]*>编辑/);
	const running = list.get_list_row_html({
		...source,
		intake_stage: "running",
		source_eligible: false,
		can_edit_source: false,
	});
	assert.match(running, /审批中/);
	assert.doesNotMatch(running, />编辑<|list-row-checkbox/);
});

test("source content opens the ERP editor while its adjacent arrow reads all lines only on demand", async () => {
	const { controller: c, list, env, payload, click } = mountedPurchase();
	const reads = [];
	let resolve;
	env.frappe.call = ({ method, args, type }) => {
		assert.match(method, /get_purchase_source_detail$/);
		assert.equal(type, "GET");
		assert.equal(args.items_only, 1);
		reads.push(args.name);
		return new Promise((ok) => {
			resolve = (detail) => ok({ message: detail });
		});
	};
	const source = {
		name: "OA<&",
		row_key: "OA Purchase Request::OA<&",
		row_type: "oa_request",
		intake_stage: "running",
		can_view_source_items: true,
		can_edit_source: true,
		source_version: "v1",
		oa_items: ["ABS · …"],
		oa_references: [
			{ number: "APPROVAL-42", approval_url: "https://aflow.dingtalk.com/approval" },
		],
	};
	payload(source);
	const collapsed = list.get_list_row_html(source);
	assert.match(
		collapsed,
		/data-fieldname="order_items"[^>]*><span[^>]*><button[^>]*dlp-purchase-expand/
	);
	assert.match(
		collapsed,
		/<button[^>]*dlp-po-open-content[^>]*data-purchase-source="OA&lt;&amp;"[^>]*>.*ABS/
	);
	assert.doesNotMatch(collapsed, /_select|_sequence|list-row-checkbox/);
	await c.expandAllRowDetails();
	assert.deepEqual(reads, [], "bulk expansion must not fetch every approval");
	const wait = click(source.row_key);
	assert.match(list.get_list_row_html(source), /正在读取采购明细/);
	resolve({
		header: { source_version: "v1" },
		items: Array.from({ length: 4 }, (_, i) => ({
			item_code: "ABS",
			specification: "A<&" + i,
			qty: i,
			uom: "kg",
		})),
	});
	await wait;
	const opened = list.get_list_row_html(source);
	assert.match(opened, /A&lt;&amp;3/);
	assert.match(opened, /title="0"[^>]*>0</);
	assert.match(opened, /aria-expanded="true"/);
	assert.deepEqual(reads, [source.name]);
	await click(source.row_key);
	assert.doesNotMatch(list.get_list_row_html(source), /dlp-purchase-expanded/);
	source.source_version = "v2";
	c.reconcileRowDetails();
	const fresh = click(source.row_key);
	resolve({ header: { source_version: "v2" }, items: [{ item_name: "New line", qty: 4 }] });
	await fresh;
	assert.match(list.get_list_row_html(source), /New line/);
	assert.doesNotMatch(list.get_list_row_html(source), /A&lt;&amp;3/);
	assert.doesNotMatch(
		list.get_list_row_html({ ...source, can_view_source_items: false }),
		/class="dlp-purchase-expand"/
	);
	c.providerRows.push({
		name: source.name,
		row_key: "Purchase Order::OA<&",
		row_type: "purchase_order",
	});
	c.reconcileRowDetails();
	assert.equal(c.detailRows.size, 2);
	list.$result.value = ""; // Capture only the next DOM render of this append-only test surface.
	list.last_args = null;
	dispatch(list); // Do not deliver a successful response.
	assert.match(list.$result.value, /aria-expanded="false"/);
	assert.doesNotMatch(list.$result.value, /New line|aria-expanded="true"/);
	assert.doesNotMatch(
		list.get_list_row_html({ ...source, company_visibility: "hidden" }),
		/dlp-purchase-expand/
	);
});

test("draft shortcut hands normal clicks to the editor and keeps modified clicks native", () => {
	const { env, handlers } = mountedPurchase();
	const opened = [],
		event = {
			currentTarget: { dataset: { dlpEditOrder: "PO/A" } },
			preventDefault() {},
			stopPropagation() {},
		};
	env.DeepLinkERPPurchaseWorkflow = { openOrderEditor: (name) => opened.push(name) };
	const click = handlers.get("a[data-dlp-edit-order]");
	click({ ...event, ctrlKey: true });
	assert.deepEqual(opened, []);
	click(event);
	assert.deepEqual(opened, ["PO/A"]);
});

test("order review labels and safe evidence are bilingual, permission-aware and remain drafts", () => {
	const { list, env } = bareList(),
		c = production("mount")(list, env);
	const before = globalThis.frappe;
	try {
		for (const lang of ["es-MX", "zh"]) {
			globalThis.frappe = { ...before, boot: { lang }, model: {} };
			const es = lang === "es-MX",
				doc = {
					name: "PO-1",
					row_type: "purchase_order",
					docstatus: 0,
					order_review: "receipt",
					approval_stage: "approved",
					receipt_drafts: ["PR/1"],
					order_progress: { item_fields: [], items: [] },
				};
			c.expandedDetails = new Set([doc.name]);
			const render = () => list.get_list_row_html(doc);
			assert.match(render(), es ? /Borrador · Aprobado en DingTalk/ : /草稿 · 钉钉已通过/);
			assert.match(render(), /purchase-receipt\/PR%2F1/);
			assert.match(render(), es ? /no duplicar la recepción/ : /请勿重复入库/);
			Object.assign(doc, {
				order_review: "recorded",
				receipt_drafts: [],
				cashier_evidence_status: "recorded",
				cashier_paid_amount: 15,
				cashier_currency: "MXN",
			});
			assert.match(render(), es ? /pagos duplicados/ : /请勿重复付款/);
			doc.order_progress.state = "restricted";
			assert.doesNotMatch(
				render(),
				/dlp-order-stage|dlp-order-facts|dlp-order-check|15.00 MXN/
			);
		}
	} finally {
		if (before === undefined) delete globalThis.frappe;
		else globalThis.frappe = before;
	}
});

test("draft content links directly to native items, even when the buyer hides the content column", () => {
	const { list, env } = bareList(),
		c = production("mount")(list, env);
	const doc = {
		name: "PO/A",
		row_type: "purchase_order",
		docstatus: 0,
		order_progress: {
			item_fields: ["name", "item_name"],
			items: [{ name: "I", item_name: "Window Box" }],
		},
	};
	const rendered = () => list.get_list_row_html(doc);
	assert.match(rendered(), /href="\/desk\/purchase-order\/PO%2FA#items"[^>]*>.*Window Box/);
	c.setColumns(["oa_number", "supplier_name"]);
	assert.match(rendered(), /dlp-purchase-expand[^>]*>/);
	assert.match(rendered(), /href="\/desk\/purchase-order\/PO%2FA#items"/);
	doc.docstatus = 1;
	assert.doesNotMatch(rendered(), /#items/);
	c.setPurchaseBatchMode(true);
	assert.match(rendered(), /list-row-checkbox/);
	c.setPurchaseBatchMode(false);
	assert.doesNotMatch(rendered(), /_select|_sequence/);
});

test("purchase selection leaves its column headers visible and preserves native bulk actions", () => {
	const { list, env } = bareList();
	let nativeSelections = 0,
		shown = 0,
		hidden = 0,
		selectAll;
	list.on_row_checked = () => nativeSelections++;
	production("mount")(list, env);
	list.data = [
		{ name: "PO-1", row_type: "purchase_order" },
		{ name: "PO-2", row_type: "purchase_order" },
	];
	list.$checks = [{ name: "PO-1" }];
	const input = {
		prop(key, value) {
			if (key === "indeterminate") selectAll = value;
			return this;
		},
	};
	list.$list_head_subject = {
		show() {
			shown++;
		},
		find() {
			return input;
		},
	};
	list.$checkbox_actions = {
		hide() {
			hidden++;
		},
	};
	list.on_row_checked();
	assert.equal(nativeSelections, 1);
	assert.equal(shown, 1);
	assert.equal(hidden, 1);
	assert.equal(selectAll, true);
});

function selectionList() {
	const { list, env } = bareList();
	const rows = new Map();
	list.data = [
		{ name: "PO-1", row_type: "purchase_order" },
		{ name: "PO-2", row_type: "purchase_order" },
	];
	list.$result = {
		find(selector) {
			if (selector === ".list-row-container")
				return {
					remove() {
						rows.clear();
					},
				};
			if (selector === ".dlp-custom-list-header") return { remove() {} };
			if (selector === ".list-header-subject")
				return {
					show() {},
					find() {
						return {
							prop() {
								return this;
							},
						};
					},
				};
			if (selector === ".checkbox-actions") return { hide() {} };
			if (selector === ".list-row-checkbox:checked")
				return [...rows.values()].filter((row) => row.checked);
			const name = selector.match(/data-name='([^']+)'/)?.[1];
			return {
				prop(property, value) {
					const row = rows.get(name);
					if (row) row[property] = value;
				},
			};
		},
		append(html) {
			for (const match of html.matchAll(/list-row-checkbox"[^>]*data-name="([^"]+)"/g))
				rows.set(match[1], { name: match[1], checked: false });
		},
	};
	// These dependencies follow ListView.set_rows_as_checked/on_row_checked's live DOM contract.
	list.on_row_checked = function () {
		this.$checks = this.$result.find(".list-row-checkbox:checked");
		this.actionsVisible = this.$checks.length > 0;
	};
	list.set_rows_as_checked = function () {
		if (!this.$checks || !this.$checks.length) return;
		for (const check of this.$checks)
			this.$result
				.find(`.list-row-checkbox[data-name='${check.name}']`)
				.prop("checked", true);
		this.on_row_checked();
	};
	const controller = production("mount")(list, env);
	controller.providerRows = list.data;
	controller.setPurchaseBatchMode(true);
	return { list, env, rows };
}

test("native selection survives replacement rendering until the native restoration step", () => {
	const { list, rows } = selectionList();
	const oldSelection = [{ name: "PO-2", checked: true }];
	list.$checks = oldSelection;
	list.render_list();
	assert.equal(
		list.$checks,
		oldSelection,
		"render_list must leave the old checked elements for native restoration"
	);
	assert.equal(rows.get("PO-2").checked, false);
	list.set_rows_as_checked();
	assert.equal(rows.get("PO-2").checked, true);
	assert.deepEqual(
		list.$checks.map((check) => check.name),
		["PO-2"]
	);
	assert.equal(list.actionsVisible, true);
});

test("saving visible columns restores selected rows and resets empty selection actions", () => {
	const { list, rows } = selectionList();
	list.$checks = [{ name: "PO-2", checked: true }];
	const controller = list.dlpPurchaseOrderGrid;
	assert.equal(typeof controller.setColumns, "function");
	controller.setColumns(["name", "supplier_name"]);
	assert.deepEqual(controller.preferences.columns, ["name", "supplier_name", "receipt_action"]);
	assert.equal(rows.get("PO-2").checked, true);
	assert.deepEqual(
		list.$checks.map((check) => check.name),
		["PO-2"]
	);
	assert.equal(list.actionsVisible, true);
	list.$checks = [];
	controller.setColumns(["name"]);
	assert.equal(rows.get("PO-2").checked, false);
	assert.equal(list.actionsVisible, false);
});

test("clearing quick filters resets all controls and page with one adapter refresh", async () => {
	const { list, env, nativeRefreshes } = bareList();
	const controller = production("mount")(list, env);
	controller.quick = {
		search: "supplier",
		from_date: "2026-01-01",
		to_date: "2026-02-01",
		company: "A",
		status: "Draft",
		advance_payment_status: "Initiated",
	};
	controller.setPage(3);
	const values = { ...controller.quick };
	controller.controls = Object.fromEntries(
		Object.keys(values).map((field) => [
			field,
			{
				async set_value(value) {
					values[field] = value;
					if (!controller.resetting) await controller.refresh();
				},
			},
		])
	);
	assert.equal(typeof controller.clearQuickFilters, "function");
	await controller.clearQuickFilters();
	assert.deepEqual(controller.quick, {});
	assert.ok(Object.values(values).every((value) => value === ""));
	assert.equal(controller.page, 0);
	assert.equal(controller.resetting, false);
	assert.equal(nativeRefreshes(), 1);
});

test("mounted native clear button stays in quick filters and clears native and quick conditions in both scopes once", async () => {
	const { list, env } = bareList(),
		handlers = new Map(),
		attrs = new Map();
	let nativeClears = 0;
	class Surface {
		constructor() {
			this.length = 1;
		}
		find(selector) {
			return selector === ".page-form .filter-x-button" ? button : new Surface();
		}
		first() {
			return this;
		}
		appendTo(parent) {
			this.parent = parent;
			return this;
		}
		prependTo() {
			return this;
		}
		insertBefore() {
			return this;
		}
		insertAfter() {
			return this;
		}
		addClass() {
			return this;
		}
		removeClass() {
			return this;
		}
		toggleClass() {
			return this;
		}
		toggle() {
			return this;
		}
		show() {
			return this;
		}
		hide() {
			return this;
		}
		remove() {
			return this;
		}
		append() {
			return this;
		}
		html() {
			return this;
		}
		text(value) {
			this.label = value;
			return this;
		}
		val() {
			return this;
		}
		prop() {
			return this;
		}
		each() {
			return this;
		}
		attr(name, value) {
			if (this === button) attrs.set(name, value);
			return this;
		}
		off(event) {
			if (this === button) {
				if (event === "click") handlers.clear();
				else handlers.delete(event);
			}
			return this;
		}
		on(event, handler) {
			if (this === button) handlers.set(event, handler);
			return this;
		}
	}
	const button = new Surface();
	handlers.set("click.native", () => {
		nativeClears++;
		list.filters = [];
	});
	list.filter_area = {
		async clear() {
			nativeClears++;
			list.filters = [];
		},
	};
	env.$ = () => new Surface();
	env.document = { body: { classList: { toggle() {} } } };
	env.frappe.model.can_export = () => false;
	env.frappe.ui = {
		form: { make_control: () => ({ set_value: async () => {}, get_value: () => "" }) },
	};
	list.$frappe_list = new Surface();
	list.$result = new Surface();
	list.$paging_area = new Surface();
	list.page = { wrapper: new Surface() };
	const controller = production("mount")(list, env);
	assert.equal(button.parent, controller.$filters);
	assert.equal(button.label, "清空筛选");
	assert.equal(attrs.get("aria-label"), "清空筛选");
	production("mount")(list, env);
	assert.equal(
		handlers.size,
		1,
		"one owned handler clears both layers, even after cached mounting"
	);
	for (const scope of ["all", "orders"]) {
		controller.setProviderScope(scope, false);
		controller.quick = { search: "supplier", source: "OA" };
		controller.setPage(2);
		list.filters = [["Purchase Order", "company", "=", "A"]];
		await Promise.all([...handlers.values()].map((handler) => handler()));
		assert.deepEqual(list.filters, []);
		assert.deepEqual(controller.quick, {});
		assert.equal(controller.page, 0);
	}
	assert.equal(nativeClears, 2);
	assert.equal(handlers.size, 1);
});

function appliedFilterList() {
	const { list, env } = bareList();
	class Surface {
		constructor() {
			this.length = 1;
		}
		find() {
			return new Surface();
		}
		first() {
			return this;
		}
		appendTo() {
			return this;
		}
		prependTo() {
			return this;
		}
		insertBefore() {
			return this;
		}
		insertAfter() {
			return this;
		}
		addClass() {
			return this;
		}
		removeClass() {
			return this;
		}
		toggleClass() {
			return this;
		}
		toggle() {
			return this;
		}
		show() {
			return this;
		}
		hide() {
			return this;
		}
		remove() {
			return this;
		}
		append() {
			return this;
		}
		text() {
			return this;
		}
		html(value) {
			this.content = value;
			return this;
		}
		val() {
			return this;
		}
		prop() {
			return this;
		}
		each() {
			return this;
		}
		attr() {
			return this;
		}
		off() {
			return this;
		}
		on() {
			return this;
		}
	}
	env.$ = () => new Surface();
	env.document = { body: { classList: { toggle() {} } } };
	env.__ = (value) => ({ Closed: "已结账", Company: "公司", Status: "状态" }[value] || value);
	env.frappe.model.can_export = () => false;
	env.frappe.ui = {
		form: {
			make_control: ({ df }) => ({
				df,
				$wrapper: new Surface(),
				$input: new Surface(),
				get_value() {
					return this.value;
				},
				async set_value(value) {
					this.value = value;
					df.change?.();
				},
			}),
		},
	};
	const control = (field, type, value) => ({
		df: { fieldname: field, fieldtype: type },
		value,
		$wrapper: new Surface(),
		$input: new Surface(),
		get_value() {
			return this.value;
		},
		async set_value(value) {
			this.value = value;
			list.on_filter_change();
		},
	});
	list.page = {
		wrapper: new Surface(),
		fields_dict: {
			company: control("company", "Link", "YUEWEI MX"),
			status: control("status", "Select", "Closed"),
		},
	};
	list.$frappe_list = new Surface();
	list.$result = new Surface();
	list.$paging_area = new Surface();
	list.meta.fields.find((df) => df.fieldname === "company").label = "Company";
	list.meta.fields.find((df) => df.fieldname === "status").label = "Status";
	let clearCalls = 0;
	const group = {
		filters: [],
		get_filters() {
			return this.filters.map((f) => f.get_value());
		},
		clear_filters() {
			this.filters = [];
		},
		update_filter_button() {},
		hide_popover() {},
	};
	list.filter_area = {
		trigger_refresh: true,
		filter_list: group,
		get_standard_filters() {
			return Object.entries(list.page.fields_dict)
				.filter(([, c]) => c.get_value())
				.map(([field, c]) => [list.doctype, field, "=", c.get_value()]);
		},
		get() {
			return [...group.get_filters(), ...this.get_standard_filters()];
		},
		async clear() {
			clearCalls++;
			group.clear_filters();
			for (const c of Object.values(list.page.fields_dict)) await c.set_value("");
		},
	};
	list.get_args = function () {
		return {
			doctype: this.doctype,
			filters: this.filter_area.get(),
			or_filters: [],
			fields: ["name"],
			order_by: "transaction_date desc",
		};
	};
	const c = production("mount")(list, env);
	const add = (tuple) => group.filters.push({ get_value: () => tuple, remove() {}, field: {} });
	return { list, c, env, add, clearCalls: () => clearCalls };
}

test("company and status reuse native controls and shared OA filters instead of conflicting duplicate controls", () => {
	const { list, c } = appliedFilterList();
	for (const field of ["company", "status"])
		assert.equal(c.controls[field], list.page.fields_dict[field]);
	c.setProviderScope("oa", false);
	const args = list.get_call_args().args;
	assert.equal(JSON.parse(args.filters).company, "YUEWEI MX");
	assert.equal(JSON.parse(args.filters).status, "Closed");
	assert.deepEqual(
		JSON.parse(args.native_filters),
		[],
		"shared standard fields must not hide unlinked OA sources"
	);
});

test("applied tags show translated native state and quick criteria with exact removable identities", () => {
	const { c, add } = appliedFilterList();
	c.quick.search = "<订单>";
	add(["Purchase Order Item", "item_code", "=", "ITEM-A"]);
	const tags = c.getAppliedFilters();
	assert.equal(tags.length, 4);
	assert.equal(tags.find((t) => t.field === "status").value, "已结账");
	assert.equal(tags.find((t) => t.kind === "quick").field, "search");
	assert.deepEqual(tags.find((t) => t.field === "item_code").filter, [
		"Purchase Order Item",
		"item_code",
		"=",
		"ITEM-A",
	]);
});

test("removing a tag deletes only its exact condition and resets paging once", async () => {
	const { list, c, add } = appliedFilterList();
	add(["Purchase Order Item", "item_code", "=", "ITEM-A"]);
	add(["Purchase Order Item", "item_code", "!=", "ITEM-B"]);
	c.setPage(3);
	let refreshes = 0;
	c.refresh = async () => refreshes++;
	const item = c.getAppliedFilters().find((t) => t.field === "item_code" && t.filter[2] === "=");
	await c.removeAppliedFilter(item);
	assert.deepEqual(list.filter_area.get(), [
		["Purchase Order Item", "item_code", "!=", "ITEM-B"],
		["Purchase Order", "company", "=", "YUEWEI MX"],
		["Purchase Order", "status", "=", "Closed"],
	]);
	assert.equal(c.page, 0);
	assert.equal(refreshes, 1);
	assert.equal(list.filter_area.trigger_refresh, true);
	await c.removeAppliedFilter(c.getAppliedFilters().find((t) => t.field === "status"));
	assert.equal(c.controls.status.get_value(), "");
	assert.equal(c.controls.company.get_value(), "YUEWEI MX");
});

test("stale tags do not remove a new condition and clear-all clears native and quick once", async () => {
	const { list, c, clearCalls } = appliedFilterList();
	c.quick.search = "first";
	const stale = c.getAppliedFilters().find((t) => t.kind === "quick");
	c.quick.search = "second";
	await c.removeAppliedFilter(stale);
	assert.equal(c.quick.search, "second");
	let refreshes = 0;
	c.refresh = async () => refreshes++;
	await c.clearQuickFilters();
	assert.deepEqual(list.filter_area.get(), []);
	assert.deepEqual(c.quick, {});
	assert.equal(clearCalls(), 1);
	assert.equal(refreshes, 1);
});

test("failed filter mutation restores flags and does not drop unrelated native criteria", async () => {
	const { list, c } = appliedFilterList();
	const tag = c.getAppliedFilters().find((t) => t.field === "status");
	list.page.fields_dict.status.set_value = async () => {
		throw new Error("control failed");
	};
	await assert.rejects(c.removeAppliedFilter(tag), /control failed/);
	assert.equal(c.resetting, false);
	assert.equal(list.filter_area.trigger_refresh, true);
	assert.equal(list.page.fields_dict.company.get_value(), "YUEWEI MX");
});

test("native delayed refresh is cancelled on filter batches and cannot reset the next page", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout"] });
	for (const action of ["remove", "clear"]) {
		const { list, c } = appliedFilterList();
		let timer,
			refreshes = 0;
		const debounce = () => {
			clearTimeout(timer);
			timer = setTimeout(() => {
				c.setPage(0);
				c.refresh();
			}, 300);
		};
		debounce.cancel = () => clearTimeout(timer);
		list.filter_area.debounced_refresh_list_view = debounce;
		c.refresh = async () => refreshes++;
		for (const control of Object.values(list.page.fields_dict))
			control.set_value = async (value) => {
				control.value = value;
				debounce();
			};
		debounce();
		if (action === "remove")
			await c.removeAppliedFilter(
				c.getAppliedFilters().find((tag) => tag.field === "status")
			);
		else await c.clearQuickFilters();
		assert.equal(refreshes, 1, action);
		c.setPage(1);
		t.mock.timers.tick(350);
		assert.equal(refreshes, 1, `${action}: no second request`);
		assert.equal(c.page, 1, `${action}: no late page reset`);
	}
});

test("filter buttons are reset and repeated removal is blocked until the request settles", async () => {
	const { list, c, add } = appliedFilterList();
	add(["Purchase Order Item", "item_code", "=", "ITEM-A"]);
	let count = 1,
		empty = false,
		resolve;
	list.filter_area.filter_list.update_filter_button = () => {
		count = list.filter_area.filter_list.filters.length;
	};
	list.filter_area.filter_list.toggle_empty_filters = (value) => {
		empty = value;
	};
	c.refresh = () =>
		new Promise((done) => {
			resolve = done;
		});
	const clearing = c.clearQuickFilters();
	await new Promise((done) => setImmediate(done));
	assert.equal(count, 0);
	assert.equal(empty, true);
	assert.equal(c.filterMutationBusy, true);
	list.page.fields_dict.company.value = "B";
	await c.removeAppliedFilter(c.getAppliedFilters().find((t) => t.field === "company"));
	assert.equal(list.page.fields_dict.company.value, "B");
	resolve();
	await clearing;
	assert.equal(c.filterMutationBusy, false);
});

test("native throttled refresh keeps the removal lock until its own dispatched request finishes", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 10000 });
	for (const failure of [null, "network", "render"]) {
		const { list, c, env } = appliedFilterList(),
			calls = [];
		list.load_lib = Promise.resolve(); // Native ListView installs this with its refresh throttle.
		env.frappe.call = (call) =>
			new Promise((resolve, reject) =>
				calls.push({
					call,
					resolve,
					reject(error) {
						call.error?.(error);
						reject(error);
					},
				})
			);
		useNativeRefreshFlow(list, env);
		const rawRefresh = list.refresh;
		let pipelineError;
		list.refresh = require("./fixtures/frappe-native-throttle")(function () {
			return rawRefresh.call(this).catch((error) => {
				pipelineError = error;
			});
		}, 1000);
		const priming = c.refresh();
		calls[0].resolve(unifiedPayload([]));
		await priming;
		const removal = c.removeAppliedFilter(
			c.getAppliedFilters().find((tag) => tag.field === "company")
		);
		const result = removal.then(
			() => null,
			(error) => error
		);
		await new Promise((done) => setImmediate(done));
		assert.equal(
			c.filterMutationBusy,
			true,
			"old resolved promise must not unlock the queued mutation"
		);
		await c.removeAppliedFilter(c.getAppliedFilters().find((tag) => tag.field === "status"));
		assert.equal(list.page.fields_dict.status.value, "Closed");
		assert.equal(calls.length, 1);
		t.mock.timers.tick(1000);
		assert.equal(calls.length, 2);
		assert.equal(c.filterMutationBusy, true);
		assert.deepEqual(JSON.parse(calls[1].call.args.filters), {
			scope: "desk",
			status: "Closed",
		});
		if (failure === "render")
			c.reconcileRowDetails = () => {
				throw new Error("render pipeline failed");
			};
		if (failure === "network") calls[1].reject(new Error("network failed"));
		else calls[1].resolve(unifiedPayload([]));
		await new Promise((done) => setImmediate(done));
		assert.equal(
			c.filterMutationBusy,
			false,
			`${failure || "success"} must release the dispatched mutation`
		);
		const error = await result;
		if (failure) {
			assert.match(error.message, new RegExp(`${failure}.*failed`));
			assert.equal(pipelineError, error);
		} else assert.equal(error, null);
		assert.equal(c.filterMutationBusy, false);
		assert.equal(c.resetting, false);
	}
});

test("a user filter change during a pending refresh is not cancelled at completion", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout"] });
	const { list, c } = appliedFilterList();
	let timer,
		resolve,
		refreshes = 0;
	const debounce = () => {
		clearTimeout(timer);
		timer = setTimeout(() => {
			c.setPage(0);
			refreshes++;
		}, 300);
	};
	debounce.cancel = () => clearTimeout(timer);
	list.filter_area.debounced_refresh_list_view = debounce;
	c.refresh = () =>
		new Promise((done) => {
			resolve = done;
		});
	const removal = c.removeAppliedFilter(
		c.getAppliedFilters().find((tag) => tag.field === "status")
	);
	await new Promise((done) => setImmediate(done));
	list.page.fields_dict.company.value = "B";
	debounce();
	resolve();
	await removal;
	t.mock.timers.tick(350);
	assert.equal(refreshes, 1);
});

test("partially failed clear refreshes actual remaining filters before reporting the failure", async () => {
	const { list, c } = appliedFilterList();
	c.setPage(3);
	c.quick.search = "old";
	let shown,
		refreshes = 0;
	list.page.fields_dict.status.set_value = async () => {
		throw new Error("status failed");
	};
	c.refresh = async () => {
		refreshes++;
		shown = list.filter_area.get();
	};
	await assert.rejects(c.clearQuickFilters(), /status failed/);
	assert.deepEqual(shown, [["Purchase Order", "status", "=", "Closed"]]);
	assert.equal(c.page, 0);
	assert.equal(refreshes, 1);
	assert.equal(c.filterMutationBusy, false);
});

function savedFilterPage() {
	const groups = [];
	const collection = (matches) => ({
		length: matches.length,
		attr(name, value) {
			if (name === "data-label")
				matches.forEach((group) => {
					group.identity = value;
				});
			return this;
		},
		find(selector) {
			assert.equal(selector, "button");
			return {
				contents() {
					return {
						first() {
							return matches[0] ? [matches[0].label] : [];
						},
					};
				},
			};
		},
	});
	const toolbar = {
		find(selector) {
			const identity = selector.match(/data-label="([^"]+)"/)?.[1];
			return collection(groups.filter((group) => group.identity === identity));
		},
	};
	// Native Page stores encoded group labels; ListFilter later looks up the English key.
	const page = {
		inner_toolbar: toolbar,
		get_inner_group_button(label) {
			return toolbar.find(`.inner-group-button[data-label="${encodeURIComponent(label)}"]`);
		},
		get_or_add_inner_group_button(label) {
			let result = this.get_inner_group_button(label);
			if (!result.length) {
				groups.push({
					identity: encodeURIComponent(label),
					label: { textContent: label },
					dropdown: [],
				});
				result = this.get_inner_group_button(label);
			}
			return result;
		},
	};
	return {
		page,
		groups,
		nativeUpdate(label) {
			toolbar
				.find('.inner-group-button[data-label="Saved%20Filters"]')
				.find("button")
				.contents()
				.first()[0].textContent = label;
		},
	};
}

test("localized native saved-filter group keeps its button and handlers when clear updates the label", async () => {
	const { list, env } = bareList();
	const { page, groups, nativeUpdate } = savedFilterPage();
	const translated = "已保存的筛选器";
	env.__ = (label) => (label === "Saved Filters" ? translated : label);
	page.get_or_add_inner_group_button(translated);
	const saved = groups[0];
	const nativeAction = () => "existing saved filter";
	saved.dropdown.push(nativeAction);
	list.page = page;
	const controller = production("mount")(list, env);
	assert.doesNotThrow(() => nativeUpdate("Saved Filters"));
	await controller.clearQuickFilters();
	assert.equal(saved.label.textContent.trim(), translated);
	assert.equal(saved.dropdown[0], nativeAction);
	assert.equal(groups.length, 1);
});

test("PO page saved-filter group creation and lookup are localized, idempotent and leave other groups alone", () => {
	const { list, env } = bareList();
	const { page, groups } = savedFilterPage();
	const translated = "已保存的筛选器";
	env.__ = (label) => (label === "Saved Filters" ? translated : label);
	list.page = page;
	production("mount")(list, env);
	const create = page.get_or_add_inner_group_button;
	page.get_or_add_inner_group_button(translated);
	const saved = groups[0];
	assert.equal(saved.identity, "Saved%20Filters");
	assert.equal(saved.label.textContent.trim(), translated);
	assert.equal(page.get_inner_group_button(translated).length, 1);
	assert.equal(page.get_inner_group_button("Saved Filters").length, 1);
	page.get_or_add_inner_group_button(translated);
	production("mount")(list, env);
	assert.equal(page.get_or_add_inner_group_button, create);
	assert.equal(groups.length, 1);
	page.get_or_add_inner_group_button("工作流");
	assert.equal(groups[1].identity, encodeURIComponent("工作流"));
	assert.equal(groups[1].label.textContent, "工作流");
});

test("Excel adapter is loaded only on export and receives the full unified filter request", async () => {
	const { list, env } = bareList();
	const loaded = [],
		exports = [];
	env.frappe.model.can_export = () => true;
	env.frappe.require = async (asset) => {
		loaded.push(asset);
		env.DeepLinkERPPurchaseOrderExport = {
			async fetchNativeWorkbook(root, args, method) {
				assert.match(method, /export_unified_purchase_list$/);
				exports.push(args);
				return new Uint8Array();
			},
			downloadWorkbook() {},
		};
	};
	const controller = production("mount")(list, env);
	assert.equal(loaded.length, 0);
	controller.quick.company = "A";
	controller.setColumns(["advance_paid"]);
	assert.ok(!controller.preferences.columns.includes("name"));
	controller.setPage(3);
	assert.equal(typeof controller.exportCurrent, "function");
	await controller.exportCurrent();
	await controller.exportCurrent();
	assert.equal(loaded.length, 1);
	assert.ok(loaded[0].includes("purchase_order_export.js"));
	assert.equal(
		new URL(loaded[0], "http://erp.localhost").search,
		"",
		"Frappe AssetManager requires the extension before adding its own version suffix"
	);
	assert.equal(exports[0].start, undefined);
	assert.equal("page_length" in exports[0], false);
	assert.ok(JSON.parse(exports[0].columns).includes("party_account_currency"));
	assert.ok(JSON.parse(exports[0].columns).includes("order_context"));
	assert.deepEqual(JSON.parse(exports[0].filters), { scope: "desk", company: "A" });
	env.frappe.model.can_export = () => false;
	await assert.rejects(() => controller.exportCurrent(), /权限/);
	assert.equal(exports.length, 2);
});

test("all real Purchase Order scopes use one unified provider while virtual groups never enter native DB fields", () => {
	const { list, env } = bareList(),
		controller = production("mount")(list, env);
	for (const scope of ["all", "orders", "oa"]) {
		controller.setProviderScope(scope, false);
		const call = list.get_call_args();
		assert.match(call.method, /unified_purchase_service\.get_unified_purchase_list$/);
		assert.equal(JSON.parse(call.args.filters).scope, scope === "orders" ? "desk" : scope);
		const header = list.get_header_html();
		for (const label of ["采购内容", scope === "oa" ? "订单状态" : "当前状态", "操作"])
			assert.ok(header.includes(label), label);
		assert.doesNotMatch(header, /采购订单号/);
		for (const group of [
			"project_context",
			"external_payment",
			"internal_settlement",
			"receipt_logistics",
			"receipt_action",
		])
			assert.equal(
				list.fields.some((field) => field[0] === group),
				false,
				group
			);
		assert.doesNotMatch(
			header,
			/data-provider-sort="(?:project_context|external_payment|internal_settlement|receipt_logistics|receipt_action)"/
		);
	}
});

test("purchase provider hides the number once without replacing other saved columns or writing a backup", () => {
	const { list, env } = bareList();
	const saved = {
			density: "standard",
			version: 5,
			columns: ["supplier_name", "name", "advance_paid", "status"],
		},
		writes = new Map();
	const unifiedKey = `${grid.preferenceKey("site-a", "buyer-a")}:unified`;
	env.localStorage = {
		getItem: (key) => writes.get(key) ?? (key === unifiedKey ? JSON.stringify(saved) : null),
		setItem: (key, value) => writes.set(key, value),
	};
	const controller = production("mount")(list, env);
	controller.setProviderScope("orders", false);
	assert.equal(controller.preferences.density, "standard");
	assert.deepEqual(controller.preferences.columns, [
		"supplier_name",
		"advance_paid",
		"status",
		"receipt_action",
	]);
	assert.ok([...writes.keys()].every((key) => !key.includes(":backup:")));
	controller.setColumns(["name", "status"]);
	assert.deepEqual(controller.preferences.columns, ["name", "status", "receipt_action"]);
	assert.deepEqual(JSON.parse(writes.get(unifiedKey)).columns, [
		"name",
		"status",
		"receipt_action",
	]);
});

test("changing the default DingTalk column only moves the old preset, never a buyer's chosen order", () => {
	const provider =
		require("../deeplinkerp_branding/public/js/unified_purchase_list.js").configure(
			grid.COLUMNS
		);
	const saved = {
		version: 6,
		density: "tight",
		columns: [
			"oa_number",
			"supplier_name",
			"order_items",
			"transaction_date",
			"status",
			"company",
			"grand_total",
			"receipt_progress",
			"per_billed",
			"receipt_action",
		],
	};
	const migrated = provider.migratePreferences(saved);
	const v7 = [...saved.columns.slice(1), "oa_number"];
	assert.deepEqual(migrated.columns, [
		"order_items",
		"company",
		"transaction_date",
		"grand_total",
		"status",
		"receipt_action",
	]);
	const v8 = [
		"supplier_name",
		"order_items",
		"purchase_type_label",
		"order_buyer",
		...v7.slice(2),
	];
	assert.deepEqual(
		provider.migratePreferences({ version: 8, columns: v8 }).columns,
		migrated.columns
	);
	assert.deepEqual(
		provider.migratePreferences({ version: 8, columns: v8.slice(1) }).columns,
		v8.slice(1)
	);
	assert.deepEqual(
		provider.migratePreferences({ version: 7, columns: v7 }).columns,
		migrated.columns
	);
	for (const columns of [
		["name", "oa_number", "order_items"],
		["oa_number", "supplier_name"],
		["company", "receipt_action"],
	]) {
		const custom = { ...saved, columns };
		assert.deepEqual(provider.migratePreferences(custom), custom);
	}
	assert.deepEqual(provider.migratePreferences({ ...saved, version: 7 }).columns, saved.columns);
});

test("a unified page payload supplies material progress directly without an expansion read", async () => {
	const { list, env } = bareList(),
		calls = [];
	env.frappe.call = async (request) => {
		calls.push(request);
		return { message: {} };
	};
	env.cur_list = list;
	const controller = production("mount")(list, env);
	controller.setProviderScope("all", false);
	const call = dispatch(list),
		doc = {
			name: "PO-1",
			row_type: "purchase_order",
			modified: "v1",
			_idx: 2,
			order_progress: {
				modified: "v1",
				item_fields: ["name", "item_code"],
				items: [{ name: "I", item_code: "M" }],
				external: { state: "exact", settled: 1, order_unpaid: 2, currency: "CNY" },
			},
		};
	const response = { message: { rows: [doc], total_count: 1 } };
	call.callback(response);
	list.prepare_data(response);
	await new Promise((resolve) => setImmediate(resolve));
	assert.equal(calls.length, 0);
	assert.equal(controller.providerRows[0].order_progress.external.settled, 1);
	const html = list.get_list_row_html(doc);
	assert.match(html, /dlp-purchase-expand/);
	assert.match(html, /aria-expanded="false"/);
});

test("restricted related progress retains independently authorized native order actions and gates only crossborder entries", () => {
	const context = { frappe: { model: { can_create: () => true } } },
		previous = globalThis.DeepLinkERPPurchasePayments;
	require("node:vm").runInNewContext(
		fs.readFileSync(
			path.join(__dirname, "../deeplinkerp_branding/public/js/purchase_payments.js"),
			"utf8"
		),
		context
	);
	globalThis.DeepLinkERPPurchasePayments = context.DeepLinkERPPurchasePayments;
	try {
		const { list, env } = bareList();
		production("mount")(list, env);
		for (const docstatus of [0, 1]) {
			const doc = {
				name: "PO-1",
				row_type: "purchase_order",
				docstatus,
				status: docstatus ? "To Receive and Bill" : "Draft",
				per_received: 0,
				receipt_eligibility: { allowed: docstatus === 1, reason: "" },
				order_progress: { state: "restricted" },
			};
			const native = context.DeepLinkERPPurchasePayments.orderReceiptAction(doc),
				html = list.get_list_row_html(doc);
			const disclosure = html.match(
				/<details class="dlp-po-row-more"[\s\S]*?<\/details>/
			)?.[0];
			assert.ok(disclosure);
			assert.equal((html.match(/<summary\b/g) || []).length, 1);
			assert.match(
				disclosure,
				/class="list-subject"><a [^>]*href="\/desk\/purchase-order\/PO-1" data-name="PO-1">查看<\/a>/
			);
			assert.ok(native);
			assert.ok(
				disclosure.includes(native),
				"related-read denial cannot replace existing native action authority"
			);
			assert.doesNotMatch(html, /dlp-crossborder-open/);
		}
		context.frappe.model.can_create = () => false;
		assert.doesNotMatch(
			list.get_list_row_html({
				name: "PO-1",
				row_type: "purchase_order",
				docstatus: 1,
				per_received: 0,
				order_progress: { state: "restricted" },
			}),
			/dlp-order-pay|dlp-order-receipt|dlp-crossborder-open/
		);
	} finally {
		if (previous === undefined) delete globalThis.DeepLinkERPPurchasePayments;
		else globalThis.DeepLinkERPPurchasePayments = previous;
	}
});

test("orders grow with the page and paging returns to the first row", () => {
	const css = fs.readFileSync(
		path.join(__dirname, "../deeplinkerp_branding/public/css/purchase_order_list.css"),
		"utf8"
	);
	assert.match(
		css,
		/body\.dlp-purchase-order-grid-active \.frappe-list\.dlp-po-grid > \.result-container\s*\{[^}]*max-height:\s*none;[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*hidden;/
	);
	const { list, env } = bareList();
	const controller = production("mount")(list, env);
	let top = 0;
	env.frappe.utils = {
		scroll_page_to_top() {
			top++;
		},
	};
	list.$result = [{ getBoundingClientRect: () => ({ top: -700 }) }];
	controller.setPage(1);
	assert.equal(top, 1);
	env.frappe.get_route = () => ["procurement-nonproduction"];
	controller.setPage(0);
	assert.equal(top, 1, "a late response must not scroll a different page");
});

test("purchase table CSS preserves table layout and sticky scrolling with accessible expansion", () => {
	const css = fs.readFileSync(
		path.join(__dirname, "../deeplinkerp_branding/public/css/purchase_order_list.css"),
		"utf8"
	);
	assert.match(
		css,
		/body\.dlp-purchase-order-grid-active \.dlp-purchase-table[^{}]*\.dlp-po-grid-row[^{}]*\{[^}]*display:\s*table-row/
	);
	assert.match(
		css,
		/body\.dlp-purchase-order-grid-active \.dlp-purchase-table\s*\{[^}]*border-collapse:\s*separate/
	);
	assert.match(
		css,
		/body\.dlp-purchase-order-grid-active \.dlp-purchase-table th\s*\{[^}]*position:\s*sticky/
	);
	assert.match(
		css,
		/\.dlp-purchase-table \.dlp-purchase-frozen\s*\{[^}]*left:\s*var\(--dlp-purchase-left\)/
	);
	assert.match(css, /\.dlp-purchase-expand\s*\{/);
	assert.match(
		css,
		/body\.dlp-purchase-order-grid-active \.result-container\s*\{[^}]*scroll-padding-top:/
	);
	const details = css.match(/\.dlp-purchase-detail-table\s*\{([^}]*)\}/)?.[1];
	assert.match(
		details,
		/width:\s*calc\(var\(--dlp-purchase-detail-width[^;]+-\s*2px\)/,
		"nested tables fill the measured scroller content width without counting its borders"
	);
	assert.doesNotMatch(details, /(?:^|;)\s*width:\s*100%/);
	assert.doesNotMatch(details, /900px/);
	const scroll = css.match(/\.dlp-purchase-detail-scroll\s*\{([^}]*)\}/)?.[1];
	assert.match(scroll, /width:\s*var\(--dlp-purchase-detail-width/);
	assert.doesNotMatch(scroll, /(?:width|max-width):\s*100%/);
	const cells = css.match(/\.dlp-purchase-detail-table :is\(td,th\)\s*\{([^}]*)\}/)?.[1];
	assert.match(cells, /white-space:\s*normal/);
	assert.match(cells, /overflow-wrap:\s*anywhere/);
	assert.doesNotMatch(cells, /ellipsis|overflow:\s*hidden/);
	assert.doesNotMatch(
		cells,
		/display:\s*(?:block|-webkit-box)/,
		"table cells retain their native layout"
	);
	const text = css.match(/\.dlp-purchase-detail-text\s*\{([^}]*)\}/)?.[1];
	assert.match(text, /-webkit-line-clamp:\s*3/);
	assert.match(text, /-webkit-box-orient:\s*vertical/);
	assert.match(text, /overflow:\s*hidden/);
	for (const [field, width] of [
		["item_name", 260],
		["warehouse", 200],
		["uom", 110],
		["item_code", 180],
	])
		assert.ok(
			css.includes(
				`.dlp-purchase-detail-table [data-fieldname="${field}"] { min-width:${width}px;`
			),
			`${field} has a readable minimum width`
		);
	assert.match(
		css,
		/\.dlp-purchase-detail-table \[data-fieldname="item_code"\]\s*\{[^}]*white-space:\s*nowrap/
	);
	assert.match(
		css,
		/\.dlp-purchase-detail-table \.dlp-po-number\s*\{[^}]*text-align:\s*right[^}]*white-space:\s*nowrap/
	);
	assert.match(css, /\.dlp-purchase-expanded\s*\{[^}]*contain:\s*inline-size/);
});

function mountedPurchase(beforeMount) {
	const fixture = bareList(),
		{ list, env } = fixture,
		handlers = new Map(),
		controls = [],
		calls = [],
		changes = [];
	const captures = new Set(),
		clickCaptures = new Set(),
		clicks = [],
		resultNode = {
			addEventListener(type, handler, capture) {
				assert.equal(capture, true);
				(type === "click" ? clickCaptures : captures).add(handler);
			},
			removeEventListener(type, handler, capture) {
				assert.equal(capture, true);
				(type === "click" ? clickCaptures : captures).delete(handler);
			},
			dispatchChange(target) {
				const event = { target, currentTarget: target };
				for (const handler of captures) handler(event);
				for (const { selector, handler } of changes)
					if (target.matches(selector)) handler(event);
			},
			dispatchClick(target, documentCapture = () => {}) {
				const event = {
					target,
					currentTarget: target,
					stopped: false,
					defaultPrevented: false,
					stopPropagation() {
						this.stopped = true;
					},
					preventDefault() {
						this.defaultPrevented = true;
					},
				};
				documentCapture(event);
				if (!event.stopped) for (const handler of clickCaptures) handler(event);
				if (!event.stopped)
					for (const { selector, handler } of clicks)
						if (target.closest(selector)) handler(event);
				const summary = target.closest("summary");
				if (summary && !event.defaultPrevented)
					summary.details.open = !summary.details.open;
				return event;
			},
		};
	class Surface {
		constructor() {
			this.length = 1;
			this.value = "";
		}
		find(selector) {
			const surface = new Surface();
			surface.selector = selector;
			return surface;
		}
		first() {
			return this;
		}
		parent() {
			return this;
		}
		appendTo() {
			return this;
		}
		prependTo() {
			return this;
		}
		insertBefore() {
			return this;
		}
		insertAfter() {
			return this;
		}
		addClass() {
			return this;
		}
		removeClass() {
			return this;
		}
		toggleClass() {
			return this;
		}
		toggle() {
			return this;
		}
		show() {
			return this;
		}
		hide() {
			return this;
		}
		remove() {
			return this;
		}
		append(value) {
			this.value += value;
			return this;
		}
		html(value) {
			this.value = value;
			return this;
		}
		text(value) {
			if (value === undefined) return this.value;
			this.value = value;
			return this;
		}
		val() {
			return this;
		}
		prop() {
			return this;
		}
		each() {
			return this;
		}
		attr(name, value) {
			if (value !== undefined) return this;
			return this.attributes?.[name];
		}
		off() {
			return this;
		}
		on(events, selector, handler) {
			if (typeof selector === "function" && this.selector === ".dlp-po-density")
				handlers.set(".dlp-po-density", selector);
			if (typeof selector === "string") {
				handlers.set(selector, handler);
				if (this === list.$result && events.startsWith("change"))
					changes.push({ selector, handler });
				if (this === list.$result && events.startsWith("click"))
					clicks.push({ selector, handler });
			}
			return this;
		}
	}
	env.$ = (target) => (target instanceof Surface ? target : new Surface());
	env.document = { body: { classList: { toggle() {} } } };
	env.cur_list = list;
	env.frappe.model.can_export = () => false;
	env.frappe.ui = {
		form: {
			make_control({ df }) {
				controls.push(df);
				let value;
				return {
					df,
					$wrapper: new Surface(),
					$input: new Surface(),
					get_value: () => value,
					async set_value(next) {
						value = next;
						await df.change();
					},
				};
			},
		},
	};
	env.frappe.call = (request) =>
		new Promise((resolve, reject) => {
			calls.push({ request, resolve, reject });
			if (!request.args.include_items) resolve({ message: {} });
		});
	list.$frappe_list = new Surface();
	list.$result = new Surface();
	list.$result[0] = resultNode;
	list.$paging_area = new Surface();
	list.page = { wrapper: new Surface() };
	beforeMount?.({ list, env });
	const controller = production("mount")(list, env);
	function payload(doc) {
		const call = dispatch(list),
			response = { message: { rows: [doc], total_count: 1 } };
		call.callback(response);
		list.prepare_data(response);
	}
	function click(name) {
		const target = new Surface();
		target.attributes = { "data-name": name };
		return handlers.get(".dlp-purchase-expand")({
			currentTarget: target,
			preventDefault() {},
			stopPropagation() {},
		});
	}
	return {
		...fixture,
		controller,
		calls,
		controls,
		handlers,
		payload,
		click,
		resultNode,
		captures,
		clickCaptures,
	};
}
test("purchase table uses the shared density widths with complete permitted company text and unchanged column order", async () => {
	const { controller: c, list, handlers, calls, nativeRefreshes } = mountedPurchase(),
		company = "拉丁购国际电子商务（东莞）有限公司<&";
	list.$result.append = (html) => {
		list.$result.value = html;
		return list.$result;
	};
	c.setColumns([
		"status",
		"name",
		"company",
		"receipt_action",
		"grand_total",
		"transaction_date",
	]);
	const doc = {
			name: "PO",
			row_type: "purchase_order",
			company,
			grand_total: 123,
			currency: "CNY",
			order_progress: {
				item_fields: ["name", "item_code"],
				items: [{ name: "I", item_code: "ITEM" }],
			},
		},
		tight = list.get_list_row_html(doc);
	assert.match(tight, /data-fieldname="company"[^>]*width:180px/);
	assert.match(tight, /有限公司&lt;&amp;/);
	assert.match(tight, /data-fieldname="receipt_action"[^>]*width:84px/);
	assert.match(tight, /data-fieldname="grand_total"[^>]*width:140px/);
	assert.deepEqual(c.preferences.columns, [
		"status",
		"name",
		"company",
		"receipt_action",
		"grand_total",
		"transaction_date",
	]);
	c.setPage(2);
	c.providerRows = list.data = [doc];
	await c.toggleRowDetails(doc.name);
	c.quick.company = "C";
	c.providerOrderBy = "name asc";
	list.$checks = [{ name: "PO" }];
	let restored = 0;
	c.originals.set_rows_as_checked = () => restored++;
	const change = handlers.get(".dlp-po-density");
	change({ target: { value: "standard" } });
	const standard = list.$result.value;
	assert.match(standard, /data-fieldname="company"[^>]*width:180px/);
	assert.match(standard, /data-fieldname="receipt_action"[^>]*width:84px/);
	assert.match(standard, /data-fieldname="status"[^>]*width:104px/);
	change({ target: { value: "tight" } });
	assert.match(list.$result.value, /data-fieldname="receipt_action"[^>]*width:84px/);
	assert.match(list.$result.value, /data-fieldname="status"[^>]*width:88px/);
	assert.equal(restored, 2);
	assert.deepEqual(list.$checks, [{ name: "PO" }]);
	assert.ok(c.expandedDetails.has("PO"));
	assert.ok(c.detailCache.has("PO"));
	assert.equal(c.page, 2);
	assert.deepEqual(c.quick, { company: "C" });
	assert.equal(c.providerOrderBy, "name asc");
	assert.equal(calls.length, 0);
	assert.equal(nativeRefreshes(), 0);
	const denied = mountedPurchase(({ list, env }) => {
		list.meta.fields.find((df) => df.fieldname === "company").permlevel = 1;
		env.frappe.perm.has_perm = (_dt, level) => level === 0;
	});
	denied.controller.setColumns(["name", "company"]);
	assert.doesNotMatch(
		denied.list.get_list_row_html({ ...doc, company: "PRIVATE-COMPANY" }),
		/PRIVATE-COMPANY|data-fieldname="company"/
	);
	for (const available of [true, false]) {
		const shared = require("../deeplinkerp_branding/public/js/compact_list.js");
		let config;
		const host = {
			DeepLinkERPCompactList: {
				...shared,
				columnWidth: available ? shared.columnWidth : undefined,
				create(value) {
					config = value;
					return shared.create(value);
				},
			},
			DeepLinkERPUnifiedPurchase: require("../deeplinkerp_branding/public/js/unified_purchase_list.js"),
		};
		require("node:vm").runInNewContext(fs.readFileSync(modulePath, "utf8"), {
			globalThis: host,
		});
		const html = config.renderRow(
			{
				preferences: { columns: ["company"], density: "tight" },
				providerScope: "orders",
				root: { frappe: {} },
				list: {},
				allowed: new Set(["company"]),
				translate: (value) => value,
			},
			doc
		);
		assert.match(
			html,
			new RegExp(`data-fieldname="company"[^>]*width:${available ? 180 : 90}px`)
		);
	}
});
test("order page expansion uses projected permitted details only and toolbar never becomes a selection action", async () => {
	const { controller: c, list, calls, handlers } = mountedPurchase();
	const unrendered = ["idx", "description"].map((field) => ({
		name: `PO-${field}`,
		row_type: "purchase_order",
		order_progress: {
			item_fields: ["name", field],
			items: [{ name: "I", [field]: "unrendered" }],
		},
	}));
	c.providerRows = [
		{
			name: "PO-A",
			row_type: "purchase_order",
			order_progress: {
				item_fields: ["name", "item_code"],
				items: [{ name: "I", item_code: "M" }],
			},
		},
		{ name: "OA", row_type: "oa_request" },
		{ name: "DENIED", row_type: "purchase_order", order_progress: { state: "restricted" } },
		...unrendered,
	];
	c.reconcileRowDetails();
	c.afterRowDetailsRender();
	assert.ok(handlers.has('[data-row-details="expand"]'));
	assert.ok(handlers.has('[data-row-details="collapse"]'));
	await c.expandAllRowDetails();
	assert.deepEqual([...c.expandedDetails], ["PO-A"]);
	assert.equal(calls.length, 0);
	assert.doesNotMatch(list.get_list_row_html(c.providerRows[2]), /dlp-purchase-expand/);
	let visible, disabled;
	c.$rowDetailControls.toggle = (value) => (visible = value);
	c.$rowDetailControls.find = (selector) => ({
		prop: (_, value) => {
			if (selector === '[data-row-details="expand"]') disabled = value;
		},
	});
	for (const doc of unrendered) {
		c.providerRows = [doc];
		c.reconcileRowDetails();
		c.afterRowDetailsRender();
		await c.expandAllRowDetails();
		assert.equal(c.expandedDetails.size, 0, `${doc.name} has no rendered detail field`);
		assert.doesNotMatch(list.get_list_row_html(doc), /dlp-purchase-expand/);
		assert.equal(visible, false);
		assert.equal(disabled, true);
	}
	c.setProviderScope("oa", false);
	await c.expandAllRowDetails();
	assert.equal(c.expandedDetails.size, 0);
});

test("summary bubbling opens its disclosure without native row navigation and keeps ordinary clicks and captured buttons intact", () => {
	let navigation = 0,
		buttons = 0;
	const { list, env, resultNode, clickCaptures } = mountedPurchase(({ list }) => {
		// Native setup_list_click is registered before the compact adapter: summary
		// has no checkbox/anchor exceptions and would navigate without capture guard.
		list.$result.on("click", ".list-row", (event) => {
			navigation++;
			event.preventDefault();
		});
	});
	const details = { open: false },
		row = {},
		summary = {
			details,
			closest: (selector) =>
				selector === "details" ? details : selector === ".dlp-po-grid-row" ? row : null,
		};
	const summaryLabel = {
		closest: (selector) =>
			selector === "summary" ? summary : selector === ".list-row" ? row : null,
	};
	const clicked = resultNode.dispatchClick(summaryLabel);
	assert.equal(navigation, 0);
	assert.equal(details.open, true);
	assert.equal(clicked.defaultPrevented, false);
	resultNode.dispatchClick(summaryLabel);
	assert.equal(details.open, false);
	const ordinary = { closest: (selector) => (selector === ".list-row" ? row : null) };
	resultNode.dispatchClick(ordinary);
	assert.equal(navigation, 1);
	resultNode.dispatchClick(ordinary, (event) => {
		buttons++;
		event.stopPropagation();
	});
	assert.equal(buttons, 1);
	assert.equal(
		navigation,
		1,
		"existing document-capture action runs before and independently of row guards"
	);
	assert.equal(clickCaptures.size, 1);
	production("mount")(list, env);
	assert.equal(clickCaptures.size, 1, "cached mount installs one guard");
	const routes = [];
	env.cur_list = list;
	env.frappe.router.on = (_, callback) => routes.push(callback);
	production("install")(env);
	env.frappe.get_route = () => ["Form", "Purchase Order", "PO"];
	routes.forEach((callback) => callback());
	assert.equal(clickCaptures.size, 0);
	env.frappe.get_route = () => ["List", "Purchase Order", "List"];
	routes.forEach((callback) => callback());
	assert.equal(clickCaptures.size, 1);
});

test("one header checkbox selects current-page orders before the native forwarding and header rewrite", () => {
	const header = {
		checked: false,
		indeterminate: false,
		matches: (selector) =>
			selector.includes(".list-check-all") || selector === "input[type=checkbox]",
	};
	const rows = [
		{ name: "PO-1", checked: false },
		{ name: "PO-2", checked: false },
	];
	const {
		controller: c,
		list,
		env,
		resultNode,
		captures,
	} = mountedPurchase(({ list, env }) => {
		list.get_checked_items = (names) =>
			rows
				.filter((row) => row.checked)
				.map((row) => (names ? row.name : { name: row.name }));
		const empty = {
			prop() {
				return this;
			},
			trigger() {
				return this;
			},
		};
		const headerSurface = {
				show() {},
				find() {
					return {
						prop(key, value) {
							header[key] = value;
							return this;
						},
					};
				},
			},
			actions = { hide() {} };
		const originalFind = list.$result.find.bind(list.$result);
		list.$result.find = (selector) =>
			selector === ".checkbox-actions .list-check-all"
				? empty
				: selector === ".list-header-subject"
				? headerSurface
				: selector === ".checkbox-actions"
				? actions
				: selector === ".list-row-checkbox"
				? {
						prop(key, value) {
							rows.forEach((row) => (row[key] = value));
							return this;
						},
				  }
				: originalFind(selector);
		list.$list_head_subject = headerSurface;
		list.$checkbox_actions = actions;
		list.on_row_checked = () => {
			list.$checks = rows.filter((row) => row.checked);
			if (!list.$checks.length) header.checked = false;
		};
		const originalDollar = env.$;
		env.$ = (target) =>
			target === header
				? {
						is: (selector) => selector === ".list-header-subject .list-check-all",
						prop: (key) => header[key],
						attr() {},
				  }
				: originalDollar(target);
		// Registered before purchase mount, as in native setup_check_events:
		// forwarding to the absent hidden checkbox still rewrites header state.
		list.$result.on("change", "input[type=checkbox]", (e) => {
			const $target = env.$(e.currentTarget);
			if ($target.is(".list-header-subject .list-check-all")) {
				const $check = list.$result.find(".checkbox-actions .list-check-all");
				$check.prop("checked", $target.prop("checked"));
				$check.trigger("change");
			}
			list.on_row_checked();
		});
	});
	c.providerRows = list.data = rows.map((row) => ({
		name: row.name,
		row_type: "purchase_order",
	}));
	c.setPurchaseBatchMode(true);
	for (const [before, clicked, expected] of [
		[[false, false], true, ["PO-1", "PO-2"]],
		[[true, true], false, []],
		[[true, false], true, ["PO-1", "PO-2"]],
		[[true, false], false, []],
	]) {
		rows.forEach((row, index) => (row.checked = before[index]));
		list.on_row_checked();
		assert.equal(header.indeterminate, before[0] !== before[1]);
		header.checked = clicked;
		resultNode.dispatchChange(header);
		assert.deepEqual(
			c.getSelectedPurchaseOrders().map((doc) => doc.name),
			expected
		);
		assert.equal(header.checked, clicked);
		assert.equal(header.indeterminate, false);
	}
	assert.equal(captures.size, 1, "one capture listener belongs to this result element");
	const routes = [];
	env.frappe.router.on = (_, callback) => routes.push(callback);
	production("install")(env);
	env.frappe.get_route = () => ["Form", "Purchase Order", "PO-1"];
	routes[0]();
	assert.equal(captures.size, 0, "route exit removes the scoped listener");
	list.render_list();
	assert.equal(captures.size, 0, "an inactive render cannot reattach the listener");
	env.frappe.get_route = () => ["List", "Purchase Order", "List"];
	routes[0]();
	routes[0]();
	assert.equal(captures.size, 1, "cached-list reentry attaches once");
});

test("order rows collapse by default and expand permission-filtered materials without extra requests or rowspans", async () => {
	const { list, env } = bareList();
	const c = production("mount")(list, env);
	const doc = {
		name: "PO-1",
		row_type: "purchase_order",
		docstatus: 1,
		supplier_name: "S",
		grand_total: 100,
		currency: "CNY",
		oa_references: [{ name: "OA-1", number: "审批-1" }],
		order_progress: {
			settled: null,
			item_fields: [
				"name",
				"item_code",
				"item_name",
				"warehouse",
				"qty",
				"uom",
				"rate",
				"amount",
				"received_qty",
			],
			items: [
				{
					name: "POI-A",
					item_code: "SAME",
					item_name: "材料",
					warehouse: "W1",
					qty: 2,
					uom: "kg",
					rate: 3,
					amount: 6,
					received_qty: 0,
				},
				{ name: "POI-B", item_code: "SAME", warehouse: "W2", qty: 4, received_qty: null },
			],
		},
	};
	c.providerRows = [doc];
	const collapsed = list.get_list_row_html(doc);
	assert.doesNotMatch(collapsed, /POI-A|rowspan|dlp-purchase-expanded/);
	assert.match(collapsed, /data-fieldname="order_items"[^>]*>.*材料/);
	assert.match(collapsed, /aria-expanded="false"/);
	await c.toggleRowDetails(doc.name);
	const html = list.get_list_row_html(doc);
	assert.doesNotMatch(html, /list-row-checkbox|_sequence/);
	assert.doesNotMatch(html, /rowspan/);
	assert.match(html, /W1/);
	assert.match(html, /W2/);
	assert.match(html, /审批-1/);
	assert.match(html, /0\.00/);
	assert.match(html, /dlp-purchase-expanded/);
	await c.toggleRowDetails(doc.name);
	assert.doesNotMatch(list.get_list_row_html(doc), /dlp-purchase-expanded/);
	doc.order_progress.item_fields = ["name", "item_code"];
	await c.toggleRowDetails(doc.name);
	assert.doesNotMatch(list.get_list_row_html(doc), /W1|材料/);
	assert.equal(doc.order_progress.items[0].rate, 3);
});

test("purchase detail invalidation cancels earlier page data after a source write without changing PO.modified", () => {
	const { controller: c, payload, list } = mountedPurchase();
	const doc = {
		name: "PO-1",
		row_type: "purchase_order",
		modified: "v1",
		order_progress: {
			item_fields: ["name", "item_name"],
			items: [{ name: "I-1", item_name: "BEFORE WRITE" }],
		},
	};
	payload(doc);
	list.last_args = null;
	const pending = dispatch(list);
	c.invalidatePurchaseDetails(["PO-1"]);
	assert.doesNotMatch(list.get_list_row_html(doc), /BEFORE WRITE/);
	const response = {
		message: {
			rows: [
				{
					...doc,
					order_progress: {
						item_fields: ["name", "item_name"],
						items: [{ name: "I-1", item_name: "STALE WRITE" }],
					},
				},
			],
			total_count: 1,
		},
	};
	pending.callback(response);
	list.prepare_data(response);
	assert.doesNotMatch(list.get_list_row_html(c.providerRows[0]), /STALE WRITE/);
});

test("whole-order selection clears with page and filters and opens the native batch drawer", async () => {
	const { controller: c, list, env, handlers, payload } = mountedPurchase();
	const checked = new Set(),
		calls = [];
	c.originals.get_checked_items = (names) =>
		[...checked].map((name) => (names ? name : { name }));
	list.clear_checked_items = () => {
		checked.clear();
		list.$checks = [];
	};
	env.DeepLinkERPPurchasePayments = {
		reversalBlocked: (value) => Boolean(value && value.stage !== "completed"),
		orderReceiptAction: () => "dlp-order-pay dlp-order-receipt",
		pay: (...args) => calls.push(["pay", ...args]),
		documentDrawer: (...args) => calls.push(["receipt", ...args]),
		batchDocumentDrawer: (...args) => calls.push(["batch-receipt", ...args]),
		batchPay: (...args) => calls.push(["batch-pay", ...args]),
	};
	assert.equal(c.providerScope, "orders");
	c.setPurchaseBatchMode(true);
	payload({
		name: "PO-1",
		row_type: "purchase_order",
		modified: "v1",
		receipt_eligibility: { allowed: true, reason: "" },
		order_progress: { items: [{ name: "I1" }, { name: "I2" }] },
	});
	checked.add("PO-1");
	checked.add("OA-UNRELATED");
	list.on_row_checked();
	assert.deepEqual(c.getSelectedPurchaseOrders(), [{ name: "PO-1", modified: "v1" }]);
	await c.runPurchaseAction("receipt");
	await c.runPurchaseAction("payment");
	assert.deepEqual(calls, [["receipt", "Purchase Order", "PO-1", "Purchase Receipt"]]);
	c.providerRows[0].reversal = { stage: "failed" };
	await c.runPurchaseAction("receipt");
	await c.runPurchaseAction("payment");
	assert.equal(
		calls.length,
		1,
		"pending selection cannot start dependent batch or single actions"
	);
	c.setPage(1);
	assert.equal(checked.size, 0);
	checked.add("PO-1");
	c.quick.company = "OTHER";
	list.get_args();
	assert.equal(checked.size, 0);
	checked.add("PO-1");
	const old = dispatch(list);
	assert.equal(handlers.has("[data-purchase-scope]"), false);
	c.setProviderScope("oa", false);
	assert.equal(checked.size, 0);
	const response = {
		message: { rows: [{ name: "PO-OLD", row_type: "purchase_order" }], total_count: 1 },
	};
	old.callback(response);
	list.prepare_data(response);
	assert.deepEqual(c.providerRows, []);
	payload({ name: "OA-1", row_type: "oa_request" });
	assert.equal(c.getSelectedPurchaseOrders().length, 0);
	assert.doesNotMatch(list.get_header_html(), /list-check-all/);
	c.setProviderScope("orders", false);
	c.providerRows = list.data = [
		{
			name: "PO-1",
			row_type: "purchase_order",
			receipt_eligibility: { allowed: true, reason: "" },
		},
		{
			name: "PO-2",
			row_type: "purchase_order",
			receipt_eligibility: { allowed: true, reason: "" },
		},
	];
	checked.add("PO-1");
	checked.add("PO-2");
	env.frappe.msgprint = (options) => calls.push(["notice", options.message]);
	await c.runPurchaseAction("receipt");
	await c.runPurchaseAction("payment");
	assert.deepEqual(calls.slice(1), [
		[
			"batch-receipt",
			"Purchase Order",
			[
				{ name: "PO-1", modified: undefined },
				{ name: "PO-2", modified: undefined },
			],
			"Purchase Receipt",
		],
	]);
	c.providerRows[1].receipt_eligibility = { allowed: false, reason: "订单已关闭" };
	await c.runPurchaseAction("receipt");
	assert.equal(calls.length, 3);
	assert.match(calls[2][1], /PO-2.*订单已关闭/);
	checked.add("PO-1");
	dispatch(list);
	assert.equal(checked.size, 0, "refresh clears selection");
});

test("main filters use native authorized company links, translated progress values and one reset", async () => {
	const { controller: c, controls, list } = mountedPurchase();
	assert.equal(
		controls.find((df) => df.fieldname === "search").label,
		"订单 / 审批 / 供应商 / 物料"
	);
	assert.equal(controls.find((df) => df.fieldname === "company").label, "采购付款公司");
	const beneficiary = controls.find((df) => df.fieldname === "beneficiary_company");
	assert.equal(beneficiary.fieldtype, "Link");
	assert.equal(beneficiary.options, "Company");
	assert.deepEqual(controls.find((df) => df.fieldname === "progress_phase").options, [
		{ value: "", label: "全部进度" },
		{ value: "supplier_unpaid", label: "供应商未付" },
		{ value: "internal_unsettled", label: "内部待结算" },
		{ value: "factory_pending", label: "工厂待入库" },
	]);
	assert.equal(controls.find((df) => df.fieldname === "review_only").fieldtype, "Check");
	c.setPage(2);
	await c.controls.beneficiary_company.set_value("FACTORY");
	assert.equal(c.page, 0);
	assert.equal(JSON.parse(list.get_args().filters).beneficiary_company, "FACTORY");
	await c.controls.review_only.set_value(1);
	assert.equal(JSON.parse(list.get_args().filters).review_only, true);
});

test("native refresh filter sort and route cancellation notify only the optional owned crossborder drawer", () => {
	const { list, env } = bareList(),
		cancelled = [],
		routes = [];
	env.DeepLinkERPPurchasePayments = { cancelCrossborderForList: (c) => cancelled.push(c) };
	env.cur_list = list;
	env.frappe.router.on = (_, callback) => routes.push(callback);
	production("install")(env);
	const c = production("mount")(list, env);
	for (const change of [
		() => {},
		() => {
			c.quick.company = "OTHER";
		},
		() => {
			c.providerOrderBy = "name asc";
		},
	]) {
		change();
		list.last_args = null;
		dispatch(list);
		assert.equal(cancelled.at(-1), c);
	}
	const before = cancelled.length;
	env.frappe.get_route = () => ["Form", "Purchase Order", "PO"];
	routes[0]();
	assert.ok(cancelled.length > before, "route exit cancels the owner");
	assert.ok(cancelled.every((owner) => owner === c));
	delete env.DeepLinkERPPurchasePayments;
	env.frappe.get_route = () => ["List", "Purchase Order", "List"];
	list.last_args = null;
	assert.doesNotThrow(
		() => dispatch(list),
		"cached list remains usable before optional resource loads"
	);
});

test("native list departure discards late details and restores collapsed cached DOM, selection and one viewport observer on reentry", async () => {
	const { controller: c, list, env } = mountedPurchase(),
		routes = [];
	let resolve,
		reads = 0,
		observers = 0;
	const frames = [],
		widths = new Map(),
		viewport = { clientWidth: 1000 },
		checked = new Set(["PO"]);
	env.requestAnimationFrame = (callback) => {
		frames.push(callback);
		return frames.length;
	};
	env.getComputedStyle = () => ({ paddingLeft: "0", paddingRight: "0" });
	env.addEventListener = () => {};
	env.ResizeObserver = class {
		constructor() {
			observers++;
		}
		observe() {}
	};
	list.$result[0].style = { setProperty: (key, value) => widths.set(key, value) };
	list.$result.parent = () => ({ 0: viewport });
	const render = list.render_list;
	list.render_list = function () {
		this.$result.value = "";
		return render.call(this);
	};
	c.originals.get_checked_items = (names) =>
		[...checked].map((name) => (names ? name : { name }));
	const shared = require("../deeplinkerp_branding/public/js/compact_list.js");
	c.providerRows = [
		{
			name: "PO",
			row_type: "purchase_order",
			modified: "v1",
			order_progress: {
				item_fields: ["name", "item_code"],
				items: [{ name: "I", item_code: "M" }],
			},
		},
	];
	list.data = c.providerRows;
	shared.mountRowDetails(c, {
		rows: () => c.providerRows,
		load: () => {
			reads++;
			return new Promise((done) => (resolve = done));
		},
		active: () =>
			env.frappe.get_route()[0] === "List" && env.frappe.get_route()[1] === "Purchase Order",
	});
	const receiptList = { doctype: "Purchase Receipt", view_name: "List" };
	env.frappe.views = {
		list_view: {
			"Purchase Order": {},
			"List/Purchase Order/List": list,
			"Purchase Receipt": {},
			"List/Purchase Receipt/List": receiptList,
		},
	};
	env.frappe.get_list_view = (doctype) => env.frappe.views.list_view[`List/${doctype}/List`];
	env.cur_list = list;
	env.frappe.router.on = (_, callback) => routes.push(callback);
	production("install")(env);
	const pending = c.toggleRowDetails("PO");
	frames.shift()();
	assert.match(list.$result.value, /dlp-purchase-expanded/);
	assert.equal(widths.get("--dlp-purchase-detail-width"), "972px");
	env.cur_list = receiptList;
	env.frappe.get_route = () => ["List", "Purchase Receipt", "List"];
	routes.forEach((callback) => callback());
	assert.equal(
		c.expandedDetails.size,
		0,
		"route-keyed native cache must resolve the owner after cur_list changes"
	);
	viewport.clientWidth = 620;
	env.cur_list = list;
	env.frappe.get_route = () => ["List", "Purchase Order", "List"];
	routes.forEach((callback) => callback());
	assert.doesNotMatch(
		list.$result.value,
		/dlp-purchase-expanded/,
		"cancelled expansion must not remain in the cached list DOM"
	);
	assert.match(list.$result.value, /aria-expanded="false"/);
	frames.shift()();
	assert.equal(widths.get("--dlp-purchase-detail-width"), "592px");
	assert.equal(observers, 1);
	assert.equal(reads, 1);
	assert.deepEqual(list.get_checked_items(true), ["PO"]);
	resolve({ header: { modified: "v1" }, items: [{ item_code: "OLD" }] });
	await pending;
	assert.equal(c.detailCache.has("PO"), false);
	assert.equal(c.expandedDetails.has("PO"), false);
	const loaded = c.toggleRowDetails("PO");
	resolve({ header: { modified: "v1" }, items: [{ item_code: "CURRENT" }] });
	await loaded;
	while (frames.length) frames.shift()();
	assert.equal(c.detailCache.size, 1);
	assert.equal(reads, 2);
	assert.match(list.$result.value, /dlp-purchase-expanded/);
	env.cur_list = receiptList;
	env.frappe.get_route = () => ["List", "Purchase Receipt", "List"];
	routes.forEach((callback) => callback());
	env.cur_list = list;
	env.frappe.get_route = () => ["List", "Purchase Order", "List"];
	routes.forEach((callback) => callback());
	while (frames.length) frames.shift()();
	assert.doesNotMatch(list.$result.value, /dlp-purchase-expanded/);
	assert.equal(c.detailCache.size, 1);
	assert.equal(reads, 2);
	assert.equal(observers, 1);
	assert.deepEqual(list.get_checked_items(true), ["PO"]);
});
