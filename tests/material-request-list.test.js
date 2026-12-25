const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const base = "../deeplinkerp_branding/public/js/";
const mr = fs.existsSync(require("node:path").join(__dirname, base, "material_request_list.js"))
	? require(base + "material_request_list.js")
	: {};
const workspaceScript = fs.readFileSync(
	require("node:path").join(__dirname, base, "material_request_workspace.js"),
	"utf8"
);
test("section loading can always finish after Frappe resolves its jQuery request", async () => {
	const data = { order: ["first"], consumable: [] };
	const jqXHR = {
		then(resolve) {
			resolve({ message: data });
			return this;
		},
	};
	const context = {
		frappe: {
			call() {
				return jqXHR;
			},
		},
	};
	require("node:vm").runInNewContext(workspaceScript, context);
	let finished = false;
	const result = await context.DeepLinkERPMaterialRequestWorkspace.call(
		"request_kinds",
		{}
	).finally(() => {
		finished = true;
	});
	assert.equal(result, data);
	assert.equal(finished, true);
});
test("desktop places ODT, material name, code, pending quantity, unit and source in independent columns", () => {
	assert.deepEqual(
		mr.COLUMNS.slice(0, 6).map((c) => c.fieldname),
		["custom_odt", "mr_item_name", "mr_item_code", "mr_pending", "mr_unit", "mr_location"]
	);
	assert.ok(!mr.COLUMNS.some((c) => c.fieldname === "name"));
	const allowed = new Set(["name", ...mr.COLUMNS.map((c) => c.fieldname)]);
	assert.deepEqual(
		mr.normalizePreferences({ version: 4, columns: ["name", "mr_unit"] }, allowed).columns,
		["mr_unit"]
	);
	for (const version of [2, 3, 4])
		assert.deepEqual(
			mr.normalizePreferences({ version, columns: ["name"] }, allowed).columns,
			mr.normalizePreferences(null, allowed).columns
		);
});
test("existing consumable layouts gain a code next to the request number without losing user choices", () => {
	const allowed = new Set(mr.COLUMNS.map((c) => c.fieldname));
	const old = [
		"custom_picking_request_no",
		"mr_item_name",
		"mr_spec",
		"mr_pending",
		"mr_unit",
		"status",
		"mr_availability",
	];
	const updated = mr.normalizePreferences(
		{ version: 6, columns: old, density: "standard" },
		allowed
	);
	assert.deepEqual(updated.columns, [old[0], "mr_item_code", ...old.slice(1)]);
	assert.equal(updated.density, "standard");
	assert.deepEqual(mr.normalizePreferences({ version: 5, columns: old.slice(0, -1) }, allowed), {
		...updated,
		density: "tight",
	});
	assert.deepEqual(mr.normalizePreferences({ ...updated, columns: old }, allowed).columns, old);
});
test("consumables show actual codes, not a count of bins, and open details for a mixed request", () => {
	const code = (...items) =>
		mr.renderValue(
			"mr_item_code",
			{ name: "MR1", _mrLines: items.map((item_code) => ({ item_code })) },
			{}
		);
	assert.match(code("FL003352"), /data-mr-form="MR1"[^>]*>FL003352</);
	assert.match(code("FL003352", "FL003352"), /data-mr-lines="MR1"[^>]*>FL003352</);
	assert.match(code("ABC<", "ABC<", "XYZ"), />ABC&lt; \+1</);
	assert.equal(code(""), "—");
});
test("material request rows grow with the page and wide columns can scroll sideways", () => {
	const css = fs.readFileSync(
		require.resolve("../deeplinkerp_branding/public/css/purchase_order_list.css"),
		"utf8"
	);
	const grid = css.match(
		/body\.dlp-material-request-grid-active \.dlp-po-grid \.result-container\s*\{([^}]*)\}/
	)?.[1];
	assert.ok(grid);
	assert.match(grid, /max-height:\s*none\b/);
	assert.match(grid, /overflow-x:\s*auto\b/);
	assert.match(grid, /overflow-y:\s*hidden\b/);
	assert.match(grid, /scrollbar-gutter:\s*auto\b/);
});
test("grouped ODT columns share available width while keeping their minimum widths", () => {
	const env = {
		frappe: {
			model: { std_fields_list: ["name"] },
			perm: { has_perm: () => true },
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: { fields: [] },
		fields: [],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
	};
	const controller = mr.mount(list, env);
	controller.setProviderScope("all", false);
	controller.mrKind = "order";
	const grid = controller.columnTemplate();
	assert.match(grid, /^36px\s+calc\(90px/);
	assert.match(grid, /calc\(96px \+ max\(0px, 100cqw/);
	assert.match(grid, /calc\(112px \+ max\(0px, 100cqw/);
	controller.preferences.columns = ["odt", "progress"];
	assert.match(
		controller.columnTemplate(),
		/calc\(90px \+ max\(0px, 100cqw - 216px\) \* 1\) 90px/
	);
});
function issueGrid(lang = "zh") {
	const vm = require("node:vm");
	const context = {
		frappe: { boot: { lang } },
		DeepLinkERPCompactList: require(base + "compact_list.js"),
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(
		fs.readFileSync(
			require("node:path").join(__dirname, base, "material_request_list.js"),
			"utf8"
		),
		context
	);
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "owner"] },
			perm: { has_perm: () => true },
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: [
				"custom_odt",
				"company",
				"schedule_date",
				"custom_mes_issue_category",
				"status",
				"per_ordered",
				"material_request_type",
			].map((fieldname) => ({ fieldname })),
		},
		fields: [],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
	};
	const c = context.DeepLinkERPMaterialRequestGrid.mount(list, env);
	c.setProviderScope("all", false);
	const doc = {
		name: "MR-1",
		custom_picking_request_no: "MR20261210-01",
		kind: "order",
		source_kind: "production",
		custom_odt: "BD0025",
		product: ["圣殿", "Titanio"],
		custom_mes_issue_category: "raw_material",
		lines: [
			{
				item_name: "<X>",
				item_code: "TEST",
				pick_state: "short",
				stock: 20,
				pending: 27,
				shortfall: 7,
			},
		],
	};
	const row = {
		docs: [doc],
		name: doc.name,
		_idx: 0,
		progress: "pending",
		line_count: 1,
		review: 1,
		requests: 1,
		warehouses: ["Almacén general de materiales 综合物料仓 - MOLD"],
		company: "YW MOLDES",
	};
	return { list, c, doc, row };
}
test("issue grid keeps ODT bold and type before company, without dropping the full request reference", () => {
	const { list, c, row } = issueGrid();
	const header = list.get_header_html();
	assert.ok(
		header.includes("申请类别") && header.indexOf("申请类别") < header.indexOf("子公司")
	);
	const html = list.get_list_row_html(row);
	assert.match(html, /mr-odt"><a [^>]+>BD0025/);
	assert.match(html, /MR20261210-01/);
	assert.match(html, /综合物料仓<\/span>/);
	assert.match(html, /data-issue-toggle="review"/);
	row.warehouses = ["Almacén IML 仓 - YWFM"];
	assert.match(list.get_list_row_html(row), /IML 仓<\/span>/);
	c.mrKind = "lines";
	c.mrKeyword = "ABC";
	c.mrReview = true;
	c.mrWarehouse = "STORE";
	const args = list.get_args();
	assert.equal(args.layout, "lines");
	assert.equal(args.warehouse, "STORE");
	assert.equal(args.review_only, 1);
	assert.equal(args.search, "ABC");
	const flat = list.get_list_row_html(row);
	assert.match(flat, /&lt;X&gt;/);
	assert.match(flat, /mr-check">7</);
	assert.doesNotMatch(flat, /data-issue-toggle=/);
});
test("unassigned stock is actionable even when sufficient; another bin stays a suggestion", () => {
	const { list, c, doc, row } = issueGrid();
	Object.assign(doc, { company: row.company });
	Object.assign(doc.lines[0], {
		name: "L1",
		unassigned: true,
		pick_state: "sufficient",
		stock: 100,
		shortfall: 0,
	});
	row.open = true;
	row.onlyReview = true;
	const html = list.get_list_row_html(row);
	assert.match(html, /未分配/);
	assert.match(html, /data-stock-request="MR-1" data-stock-line="L1">分配库位/);
	doc.lines[0].alternative = { bin: "P17<test>", qty: 13, uom: "件", parent: "Semi" };
	c.mrKind = "lines";
	row.layout = "lines";
	row.open = false;
	const flat = list.get_list_row_html(row);
	assert.match(flat, /其他库位有货/);
	assert.match(flat, /P17&lt;test&gt;/);
	assert.doesNotMatch(flat, /P17<test>/);
});
test("stock review loads a plain JS path and lets Frappe append the version", async () => {
	const context = {
		document: { getElementById: () => true },
		frappe: {
			require(path) {
				assert.equal(path, "/assets/deeplinkerp_branding/js/material_request_stock.js");
				context.dlpReviewStock = ({ request, line_id }) => {
					context.actual = [request, line_id];
				};
			},
		},
	};
	require("node:vm").runInNewContext(workspaceScript, context);
	const button = { dataset: { stockRequest: "MR-1", stockLine: "L1" } };
	await context.DeepLinkERPMaterialRequestWorkspace.reviewStock({
		currentTarget: button,
		preventDefault() {},
		stopPropagation() {},
	});
	assert.deepEqual(context.actual, ["MR-1", "L1"]);
	assert.equal(button.disabled, false);
});
test("Spanish picking detail identifies the request row and skips closed or restricted lines", () => {
	const context = { frappe: { boot: { lang: "es-MX" } } };
	require("node:vm").runInNewContext(workspaceScript, context);
	const ws = context.DeepLinkERPMaterialRequestWorkspace;
	const line = { parent: "A", name: "B", pending: 10, stock: 1, pick_state: "short" };
	const render = () => ws.pickingHTML({ stock_company: "YW MOLDES", lines: [line] }, {});
	assert.match(render(), /data-stock-line="B">Stock insuficiente/);
	line.pick_state = "restricted";
	assert.doesNotMatch(render(), /data-stock-line/);
	line.pending = 0;
	line.pick_state = "sufficient";
	assert.doesNotMatch(render(), /data-stock-line/);
});
test("multiple requests for an ODT keep both references and switch the detail without posting", () => {
	const { list, c, doc, row } = issueGrid();
	c.mrKind = "order";
	const second = {
		...doc,
		name: "MR-2",
		custom_picking_request_no: "SECOND",
		lines: [{ item_code: "SECOND-CODE", pending: 4, pick_state: "unit_review" }],
	};
	Object.assign(row, { docs: [doc, second], requests: 2, open: true, chosen: second.name });
	const html = list.get_list_row_html(row);
	assert.match(html, /data-issue-doc="0" aria-pressed="false">MR20261210-01/);
	assert.match(html, /data-issue-doc="1" aria-pressed="true">SECOND/);
	assert.match(html, /SECOND-CODE/);
	assert.doesNotMatch(html, /href="[^"]*MR-1"/);
	assert.match(html, /href="[^"]*MR-2"/);
});
test("es-MX localizes grid, action and warehouse independently of Chinese inventory labels", () => {
	const { list, row } = issueGrid("es-MX");
	assert.match(list.get_header_html(), /Tipo de solicitud/);
	const html = list.get_list_row_html(row);
	assert.match(html, /Revisar/);
	assert.match(html, /Almacén general de materiales<\/span>/);
	assert.match(html, /Titanio/);
});
test("MR categories use only explicit source and otherwise translated original type", () => {
	assert.equal(typeof mr.renderValue, "function");
	assert.equal(
		mr.renderValue("custom_mes_issue_category", { custom_mes_issue_category: "raw_material" }),
		"原料申请"
	);
	assert.equal(
		mr.renderValue(
			"custom_mes_issue_category",
			{
				custom_mes_issue_category: "unknown",
				material_request_type: "Material Issue",
				custom_odt: "ODT",
			},
			{ translate: (x) => (x === "Material Issue" ? "发料" : x) }
		),
		"发料"
	);
	assert.equal(mr.renderValue("custom_odt", {}), "");
});
test("picking titles use ODT and consumable references while links retain the native route", () => {
	const ws = require(base + "material_request_workspace.js");
	const doc = {
		name: "MAT-MR-MES-internal",
		custom_odt: "BD0025",
		custom_mes_issue_category: "semi_finished",
	};
	assert.equal(ws.requestTitle(doc), "BD0025 · 半成品申请");
	assert.equal(ws.requestTitle(doc, {}, new Set()), "Material Request");
	assert.equal(
		ws.requestTitle({ name: doc.name, custom_material_request_no: doc.name }),
		"Material Request"
	);
	assert.equal(
		ws.requestTitle({
			...doc,
			custom_odt: "",
			custom_material_request_no: "FL003384-20261015",
			custom_mes_issue_category: "consumable",
		}),
		"消耗品补料 · FL003384-20261015"
	);
	const link = ws.formLink(doc.name, "半成品申请");
	assert.match(link, /href="\/desk\/material-request\/MAT-MR-MES-internal"/);
	assert.match(link, />半成品申请<\/a>/);
});
test("MR query count and export share filters without quantity or money summary", () => {
	assert.equal(typeof mr.buildQuery, "function");
	const allowed = new Set([
		"name",
		"owner",
		"custom_odt",
		"custom_mes_issue_category",
		"custom_material_request_no",
	]);
	const q = mr.buildQuery(
		{ fields: ["name", "missing"], filters: [], or_filters: [] },
		{ custom_odt: "ODT-1", custom_mes_issue_category: "consumable", search: "MES-1" },
		allowed
	);
	const requests = mr.buildRequests(q, ["name", "owner"], allowed);
	assert.equal(requests.summary, null);
	assert.deepEqual(requests.export.filters, requests.count.filters);
	assert.deepEqual(requests.export.or_filters, requests.count.or_filters);
	assert.deepEqual(q.fields, ["name"]);
	assert.equal(q.or_filters.length, 2);
	assert.equal(requests.export.doctype, "Material Request");
});
test("MR default hides creator while a user can add it back after preference migration", () => {
	const allowed = new Set(mr.COLUMNS.map((column) => column.fieldname));
	assert.equal(mr.normalizePreferences(null, allowed).columns.includes("owner"), false);
	assert.equal(
		mr
			.normalizePreferences({ columns: ["name", "owner", "status"] }, allowed)
			.columns.includes("owner"),
		false
	);
	assert.equal(
		mr
			.normalizePreferences({ version: 1, columns: ["name", "owner", "status"] }, allowed)
			.columns.includes("owner"),
		true
	);
});
test("MES pending view includes historical prefix rows while keeping native and quick filters", () => {
	const nativeFilter = ["Material Request", "company", "=", "YUEWEI MX"];
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "owner", "docstatus"] },
			perm: { has_perm: () => true },
			boot: {},
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: [
				...mr.COLUMNS.map((c) => ({ fieldname: c.fieldname })),
				{ fieldname: "material_request_type" },
				{ fieldname: "custom_request_source" },
			],
		},
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return {
				fields: this.fields,
				filters: [nativeFilter],
				or_filters: [],
				order_by: "transaction_date desc",
			};
		},
		render_header() {},
		get_form_link() {
			return "/desk/material-request/MR";
		},
		get_indicator_html() {
			return "";
		},
	};
	const controller = mr.mount(list, env);
	assert.equal(controller.mrView, "mes_pending");
	controller.quick.custom_odt = "ODT-1";
	controller.quick.search = "MES-1";
	const pending = list.get_args();
	assert.deepEqual(pending.filters, [
		nativeFilter,
		["Material Request", "custom_odt", "=", "ODT-1"],
		["Material Request", "name", "like", "MAT-MR-MES-%"],
		["Material Request", "docstatus", "=", 1],
		[
			"Material Request",
			"material_request_type",
			"in",
			["Material Issue", "Material Transfer for Manufacture", "Injection Molding Issuance"],
		],
		["Material Request", "status", "not in", ["Stopped", "Cancelled"]],
		["Material Request", "per_ordered", "<", 100],
	]);
	assert.deepEqual(pending.or_filters, [
		["Material Request", "name", "like", "%MES-1%"],
		["Material Request", "custom_material_request_no", "like", "%MES-1%"],
	]);
	const requests = mr.buildRequests(pending, ["name", "status"], controller.allowed);
	assert.deepEqual(requests.count.filters, requests.export.filters);
	assert.deepEqual(requests.count.or_filters, requests.export.or_filters);
	controller.mrView = "all";
	const all = list.get_args();
	assert.deepEqual(all.filters, [
		nativeFilter,
		["Material Request", "custom_odt", "=", "ODT-1"],
	]);
	assert.deepEqual(all.or_filters, pending.or_filters);
});
test("issued view means a submitted MES issue request with 100% issue progress", () => {
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "docstatus"] },
			perm: { has_perm: () => true },
			boot: {},
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: mr.COLUMNS.map((c) => ({ fieldname: c.fieldname })).concat([
				{ fieldname: "material_request_type" },
			]),
		},
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
		get_form_link() {
			return "/desk/material-request/MR";
		},
		get_indicator_html() {
			return "";
		},
	};
	const controller = mr.mount(list, env);
	controller.mrView = "mes_issued";
	assert.deepEqual(list.get_args().filters, [
		["Material Request", "name", "like", "MAT-MR-MES-%"],
		["Material Request", "docstatus", "=", 1],
		[
			"Material Request",
			"material_request_type",
			"in",
			["Material Issue", "Material Transfer for Manufacture", "Injection Molding Issuance"],
		],
		["Material Request", "per_ordered", ">=", 100],
	]);
});
test("status and both date ranges filter the list, count and export in either view", () => {
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "docstatus"] },
			perm: { has_perm: () => true },
			boot: {},
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: mr.COLUMNS.map((c) => ({ fieldname: c.fieldname })).concat([
				{ fieldname: "material_request_type" },
				{ fieldname: "custom_request_source" },
			]),
		},
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
		get_form_link() {
			return "/desk/material-request/MR";
		},
		get_indicator_html() {
			return "";
		},
	};
	const controller = mr.mount(list, env);
	Object.assign(controller.quick, {
		status: "Pending",
		from_date: "2026-10-01",
		to_date: "2026-10-31",
		need_from_date: "2026-10-02",
		need_to_date: "2026-11-01",
	});
	for (const view of ["mes_pending", "all"]) {
		controller.mrView = view;
		const args = list.get_args();
		for (const filter of [
			["Material Request", "transaction_date", ">=", "2026-10-01"],
			["Material Request", "transaction_date", "<=", "2026-10-31"],
			["Material Request", "schedule_date", ">=", "2026-10-02"],
			["Material Request", "schedule_date", "<=", "2026-11-01"],
			["Material Request", "status", "=", "Pending"],
		])
			assert.deepEqual(
				args.filters.find((row) => row[1] === filter[1] && row[2] === filter[2]),
				filter
			);
		const requests = mr.buildRequests(args, ["name", "status"], controller.allowed);
		assert.deepEqual(requests.count.filters, requests.export.filters);
	}
});
test("category filter finds labeled requests and historical rows through their displayed purpose", () => {
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "docstatus"] },
			perm: { has_perm: () => true },
			boot: {},
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: mr.COLUMNS.map((c) => ({ fieldname: c.fieldname })).concat([
				{ fieldname: "material_request_type" },
				{ fieldname: "custom_request_source" },
			]),
		},
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
		get_form_link() {
			return "/desk/material-request/MR";
		},
		get_indicator_html() {
			return "";
		},
	};
	const controller = mr.mount(list, env);
	controller.mrView = "all";
	controller.quick.custom_mes_issue_category = "raw_material";
	assert.deepEqual(list.get_args().filters, [
		["Material Request", "custom_mes_issue_category", "=", "raw_material"],
	]);
	controller.quick.custom_mes_issue_category = "legacy:Material Issue";
	assert.deepEqual(list.get_args().filters, [
		["Material Request", "custom_mes_issue_category", "is", "not set"],
		["Material Request", "material_request_type", "=", "Material Issue"],
	]);
});
test("MES pending view falls back to the established MES name prefix when source metadata is absent", () => {
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "docstatus"] },
			perm: { has_perm: () => true },
			boot: {},
			get_route: () => ["List", "Material Request", "List"],
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: mr.COLUMNS.map((c) => ({ fieldname: c.fieldname })).concat([
				{ fieldname: "material_request_type" },
			]),
		},
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
		get_form_link() {
			return "/desk/material-request/MR";
		},
		get_indicator_html() {
			return "";
		},
	};
	const controller = mr.mount(list, env);
	assert.equal(controller.mrView, "mes_pending");
	assert.deepEqual(list.get_args().filters[0], [
		"Material Request",
		"name",
		"like",
		"MAT-MR-MES-%",
	]);
});
test("view buttons switch scope, clear selection and return to the first page", () => {
	const vm = require("node:vm");
	const source = fs.readFileSync(
		require("node:path").join(__dirname, base, "material_request_list.js"),
		"utf8"
	);
	let config,
		markup,
		click,
		cleared = 0,
		page,
		refreshed = 0;
	const button = { dataset: { mrView: "all" } };
	const $ = (value) =>
		value === button
			? {
					attr() {
						return this;
					},
					toggleClass() {
						return this;
					},
			  }
			: {
					insertBefore() {
						markup = value;
						return this;
					},
					on(event, selector, handler) {
						click = handler;
						return this;
					},
					find(selector) {
						return {
							each(handler) {
								if (selector === "[data-mr-view]") handler.call(button);
							},
						};
					},
			  };
	const context = {
		$,
		DeepLinkERPCompactList: {
			create(value) {
				config = value;
				return { escapeHTML: (value) => String(value), install() {} };
			},
		},
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(source, context);
	const controller = {
		$filters: {},
		root: context,
		translate: (value) => value,
		allowed: new Set(["name", "docstatus", "material_request_type", "status", "per_ordered"]),
		mrView: "mes_pending",
		list: {
			clear_checked_items() {
				cleared++;
			},
		},
		setPage(value) {
			page = value;
		},
		refresh() {
			refreshed++;
		},
	};
	config.mountControls(controller);
	assert.match(markup, /待发料/);
	assert.match(markup, /已发完/);
	assert.match(markup, /全部/);
	assert.match(markup, /dlp-mr-view-strip/);
	click({ currentTarget: button });
	assert.equal(controller.mrView, "all");
	assert.equal(cleared, 1);
	assert.equal(page, 0);
	assert.equal(refreshed, 1);
});
test("three view counts retain native and quick filters and ignore stale responses", async () => {
	const vm = require("node:vm");
	const source = fs.readFileSync(
		require("node:path").join(__dirname, base, "material_request_list.js"),
		"utf8"
	);
	const shared = require(base + "compact_list.js");
	let config;
	const context = {
		DeepLinkERPCompactList: {
			...shared,
			create(value) {
				config = value;
				return { ...shared.create(value), install() {} };
			},
		},
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(source, context);
	const calls = [],
		shown = {};
	const spans = ["mes_pending", "mes_issued", "all"].map((mrCount) => ({
		dataset: { mrCount },
	}));
	const native = ["Material Request", "company", "=", "YUEWEI MX"];
	const c = {
		mrView: "mes_pending",
		mrCountVersion: 0,
		mrCounts: { mes_pending: null, mes_issued: null, all: null },
		quick: { search: "A" },
		allowed: new Set([
			"name",
			"docstatus",
			"material_request_type",
			"status",
			"per_ordered",
			"custom_material_request_no",
		]),
		list: {},
		originals: {
			get_args() {
				return { fields: ["name"], filters: [native], or_filters: [] };
			},
		},
		root: {
			frappe: {
				call: (request) => new Promise((resolve) => calls.push({ ...request, resolve })),
			},
			$: (span) => ({ text: (value) => (shown[span.dataset.mrCount] = value) }),
		},
		$mrViews: {
			find: () => ({ each: (callback) => spans.forEach((span) => callback.call(span)) }),
		},
	};
	config.onRows(c);
	await Promise.resolve();
	assert.equal(calls.length, 2);
	assert.deepEqual(calls[0].args.filters[0], native);
	assert.deepEqual(calls[0].args.or_filters, calls[1].args.or_filters);
	assert.ok(calls[0].args.filters.some((row) => row[1] === "per_ordered" && row[2] === ">="));
	assert.equal(
		calls[1].args.filters.some((row) => row[1] === "per_ordered"),
		false
	);
	c.total = 7;
	config.onCount(c);
	assert.equal(shown.mes_pending, "7");
	c.quick.search = "B";
	config.onRequestStart(c);
	config.onRows(c);
	await Promise.resolve();
	calls[0].resolve({ message: 90 });
	calls[1].resolve({ message: 90 });
	await new Promise(setImmediate);
	assert.equal(c.mrCounts.mes_issued, null);
	calls[2].resolve({ message: 5 });
	calls[3].resolve({ message: 9 });
	await new Promise(setImmediate);
	assert.equal(shown.mes_issued, "5");
	assert.equal(shown.all, "9");
	c.root.frappe.call = () => {
		throw new Error("temporary count failure");
	};
	assert.doesNotThrow(() => config.onRows(c));
	await new Promise(setImmediate);
	assert.equal(shown.mes_issued, "—");
	assert.equal(shown.all, "—");
});
test("material request column widths restore, resize, persist and keep keyboard focus", () => {
	const vm = require("node:vm");
	const source = fs.readFileSync(
		require("node:path").join(__dirname, base, "material_request_list.js"),
		"utf8"
	);
	let config,
		renders = 0,
		focuses = 0;
	const events = {},
		documentEvents = {},
		storage = new Map([
			["mr-key:widths", JSON.stringify({ custom_material_request_no: 350 })],
		]);
	const result = {
		0: { querySelectorAll: () => [] },
		on(name, selector, handler) {
			events[name] = handler;
			return this;
		},
		find: () => ({
			0: {
				focus() {
					focuses++;
				},
			},
		}),
	};
	const context = {
		DeepLinkERPCompactList: {
			create(value) {
				config = value;
				return { preferenceKey: () => "mr-key", install() {} };
			},
			mountRowDetails() {},
		},
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(source, context);
	const controller = {
		root: {
			frappe: {},
			document: {
				addEventListener: (name, fn) => (documentEvents[name] = fn),
				removeEventListener: (name) => delete documentEvents[name],
			},
			localStorage: {
				getItem: (key) => storage.get(key),
				setItem: (key, value) => storage.set(key, value),
			},
		},
		list: {
			$result: result,
			data: [],
			render_list() {
				renders++;
			},
			set_rows_as_checked() {},
		},
		columnTemplate: () => "36px 40px 430px",
		allowed: new Set(config.columns.map((col) => col.fieldname)),
		preferences: { columns: ["name", "custom_material_request_no"] },
		translate: (value) => value,
	};
	config.onMount(controller);
	const column = config.columns.find((col) => col.fieldname === "custom_material_request_no");
	assert.equal(column.width, 350);
	assert.match(config.headerCellExtra(controller, column), /role="separator"/);
	const stop = () => {};
	events["pointerdown.dlpMRResize"]({
		button: 0,
		currentTarget: { dataset: { mrResize: column.fieldname } },
		clientX: 100,
		pointerId: 1,
		preventDefault: stop,
		stopPropagation: stop,
	});
	documentEvents.pointermove({ pointerId: 1, clientX: 180 });
	documentEvents.pointerup({ pointerId: 1 });
	assert.equal(column.width, 430);
	assert.equal(renders, 1);
	assert.equal(JSON.parse(storage.get("mr-key:widths")).custom_material_request_no, 430);
	events["keydown.dlpMRResize"]({
		key: "ArrowRight",
		shiftKey: true,
		currentTarget: { dataset: { mrResize: column.fieldname } },
		preventDefault: stop,
		stopPropagation: stop,
	});
	assert.equal(column.width, 450);
	assert.equal(focuses, 1);
});
test("native list response renders warehouse rows and search matches without a second request", () => {
	const vm = require("node:vm");
	const source = fs.readFileSync(
		require("node:path").join(__dirname, base, "material_request_list.js"),
		"utf8"
	);
	let config;
	const lines = Array.from({ length: 6 }, (_, idx) => ({
		name: "ROW-" + idx,
		idx: idx + 1,
		item_code: "A" + idx,
		item_name: "Part <" + idx + ">",
		pending: idx + 0.2500001,
		location: "WH-" + idx,
		uom: "kg",
	}));
	const context = {
		frappe: {
			utils: {
				dict: (keys, values) =>
					values.map((row) => Object.fromEntries(keys.map((key, i) => [key, row[i]]))),
			},
		},
		DeepLinkERPCompactList: {
			create(value) {
				config = value;
				return { install() {} };
			},
		},
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(source, context);
	const doc = { name: "MR" };
	const controller = {
		list: { data: [doc] },
		root: context,
		translate: (x) => x,
		mrKeyword: "phone alias",
		mrLineMatches: { MR: { ids: ["ROW-4"], indexes: [] } },
	};
	const keys = Object.keys(lines[0]);
	config.onRows(controller, {
		message: {
			picking: {
				keys,
				requests: {
					MR: { source: null, lines: lines.map((line) => keys.map((key) => line[key])) },
				},
			},
		},
	});
	assert.deepEqual(
		Array.from(doc._mrLines, (l) => l.name),
		["ROW-4"]
	);
	assert.equal(config.renderValue("mr_pending", doc, {}, String), "4.25");
	assert.equal(config.renderValue("mr_unit", doc, {}, String), "kg");
	assert.match(config.renderValue("mr_item_name", doc, {}, String), /Part &lt;4&gt;/);
	assert.match(config.renderValue("mr_item_code", doc, {}, String), />A4</);
	assert.match(config.renderValue("mr_location", doc, {}, String), /WH-4/);
	assert.equal(config.continuationRows, undefined);
	assert.equal(config.rowExtra(controller, doc), "");
	assert.match(config.renderValue("mr_item_name", doc, {}, String), /data-mr-lines="MR"/);
	assert.equal(context.DeepLinkERPMaterialRequestWorkspace.number(0.0004), "0.0004");
	assert.equal(context.DeepLinkERPMaterialRequestWorkspace.number(1.2500001), "1.25");
});
test("detail splits stock and request units and shows model consumption against its own material line", () => {
	const form = require(base + "material_request_form.js");
	const data = {
		source: { order_unit: "pcs" },
		pick_labels: { unit_review: "核对单位换算" },
		lines: [
			{
				name: "line",
				qty: 25,
				pending: 23,
				issued: 2,
				stock: 92,
				uom: "kg",
				balance_unit: "pcs",
				pick_state: "unit_review",
				location: "WH",
				uses: [{ model: "IP <17>", issue_qty: 1.47058824, uom: "kg" }],
			},
		],
	};
	const html = form.materialsHTML(data, { page: 0, query: "ip <17>", open: "line" });
	for (const label of [
		"申请数量",
		"已领数量",
		"待领数量",
		"单位",
		"发料仓库",
		"库位",
		"库位库存",
		"库存单位",
		"发料提示",
		"型号",
		"本次分摊用量",
	])
		assert.match(
			html,
			new RegExp('<th scope="col"(?: class="dlp-mr-quantity")?>' + label + "</th>")
		);
	assert.match(html, /IP &lt;17&gt;/);
	assert.match(html, /<td class="dlp-mr-quantity">1.47058824<\/td>/);
	assert.match(html, /核对单位换算/);
	assert.match(form.materialsHTML(data, { page: 0, query: "not matched" }), /没有匹配的物料行/);
});
test("picking evidence reveals only the selected material; nothing on the first screen implies consumption", () => {
	const ws = require(base + "material_request_workspace.js");
	const data = {
		lines: [
			{
				name: "one",
				item_code: "ABS",
				uses: [{ model: "MODEL <A>", issue_qty: "0.000062" }],
			},
			{ name: "two", item_code: "ABS", uses: [{ model: "OTHER-MODEL", issue_qty: "15" }] },
		],
		plan: {
			batch: "PB-A",
			revision: 0,
			groups: [
				{
					article_code: "SKU-A",
					phone_model: "MODEL <A>",
					planned_qty: 0,
					materials: [{ code: "ABS", qty: "0.000062", unit: "kg" }],
				},
				{
					article_code: "SKU-B",
					phone_model: "OTHER-MODEL",
					materials: [{ code: "TPU", qty: 15, unit: "kg" }],
				},
			],
		},
	};
	const closed = ws.pickingHTML(data, {});
	assert.doesNotMatch(closed, /MODEL|生产工序|PB-A|为什么/);
	assert.match(
		closed,
		/物料编码<\/th><th scope="col">用量依据<\/th><th scope="col" class="dlp-mr-quantity">待领数量/
	);
	assert.match(
		closed,
		/class="btn btn-default dlp-mr-use-button"[^>]+data-mr-use="one" aria-expanded="false"><span[^>]*>[^<]*<\/span>查看依据<\/button>/
	);
	assert.doesNotMatch(
		ws.pickingHTML({ ...data, request_kind: "consumable" }, {}),
		/data-mr-use=/
	);
	const open = ws.pickingHTML(data, { open: "one" });
	assert.match(open, /data-mr-use="one" aria-expanded="true"/);
	assert.match(open, /MODEL &lt;A&gt;/);
	assert.match(open, /0\.000062/);
	assert.match(open, /PB-A · V0/);
	assert.doesNotMatch(open, /OTHER-MODEL|为什么|整包应领/);
	assert.match(open, /查看完整生产计划/);
});
test("the list links each picking problem to just the matching material lines", () => {
	const vm = require("node:vm");
	let config;
	const context = {
		DeepLinkERPCompactList: {
			create(value) {
				config = value;
				return { install() {} };
			},
		},
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(
		fs.readFileSync(
			require("node:path").join(__dirname, base, "material_request_list.js"),
			"utf8"
		),
		context
	);
	const labels = {
		unlocated: "确认发料库位",
		short: "库位库存不足",
		unit_review: "核对单位换算",
		done: "已发完",
	};
	const lines = ["unlocated", "short", "short", "unit_review", "short"].map((pick_state, i) => ({
		item_code: "SKU-" + i,
		pick_state,
		pending: i === 4 ? 0 : 2,
	}));
	const data = { pick_labels: labels, lines },
		doc = { name: "MR", _mr: data, _mrLines: lines };
	const hints = config.renderValue("mr_availability", doc, {}, String);
	assert.match(hints, /确认发料库位（1 行）/);
	assert.match(hints, /库位库存不足（2 行）/);
	assert.match(hints, /核对单位换算（1 行）/);
	assert.doesNotMatch(hints, /已发完/);
	const ws = context.DeepLinkERPMaterialRequestWorkspace;
	const filtered = ws.pickingHTML(data, { filter: "short", query: "SKU" });
	assert.match(filtered, /SKU-1/);
	assert.match(filtered, /SKU-2/);
	assert.doesNotMatch(filtered, /SKU-[034]/);
	assert.equal(ws.pickLocation(lines[0]), "—");
});
test("preferences are isolated by doctype while preserving the PO key", () => {
	assert.equal(typeof mr.preferenceKey, "function");
	const po = require(base + "purchase_order_list.js");
	assert.notEqual(mr.preferenceKey("site", "user"), po.preferenceKey("site", "user"));
});
test("readonly form summary escapes values and respects field permissions", () => {
	const p = require("node:path").join(__dirname, base, "material_request_form.js");
	const form = fs.existsSync(p) ? require(p) : {};
	assert.equal(typeof form.summaryHTML, "function");
	const doc = {
		custom_odt: "<script>",
		custom_mes_issue_category: "raw_material",
		custom_material_request_no: "MES<&",
	};
	const html = form.summaryHTML(doc, new Set(Object.keys(doc)));
	assert.match(html, /&lt;script&gt;/);
	assert.match(html, /原料申请/);
	assert.match(html, /MES&lt;&amp;/);
	assert.doesNotMatch(form.summaryHTML(doc, new Set()), /script|MES|原料申请/);
});
test("shared engine installs MR once while chaining MES callbacks and preserving native actions", async () => {
	let loads = 0,
		refreshes = 0,
		count = 0;
	const indicator = () => ["Draft", "red"],
		bulk = () => {};
	const settings = {
		onload() {
			loads++;
		},
		refresh() {
			refreshes++;
		},
		get_indicator: indicator,
		bulk_handler: bulk,
	};
	const classes = new Set(),
		listeners = [];
	let route = ["List", "Material Request", "List"];
	const env = {
		frappe: {
			listview_settings: { "Material Request": settings },
			get_route: () => route,
			router: {
				on(e, cb) {
					listeners.push(cb);
				},
			},
			model: { std_fields_list: ["name", "owner"] },
			perm: { has_perm: () => true },
			boot: {},
			call: async (call) => {
				count++;
				assert.match(call.method, /get_count$/);
				return { message: 10 };
			},
		},
		document: {
			body: {
				classList: {
					toggle(c, on) {
						on ? classes.add(c) : classes.delete(c);
					},
				},
			},
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: {
			fields: mr.COLUMNS.map((c) => ({ fieldname: c.fieldname })).concat([
				{ fieldname: "material_request_type" },
			]),
		},
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return { filters: [], or_filters: [], fields: this.fields, order_by: "name asc" };
		},
		render_header() {},
		refresh() {},
		get_form_link(doc) {
			return "/desk/material-request/" + doc.name;
		},
		get_indicator_html() {
			return "native";
		},
	};
	env.cur_list = list;
	mr.install(env);
	mr.install(env);
	settings.onload(list);
	settings.refresh(list);
	assert.equal(loads, 1);
	assert.equal(refreshes, 1);
	assert.equal(settings.get_indicator, indicator);
	assert.equal(settings.bulk_handler, bulk);
	assert.equal(listeners.length, 1);
	const controller = list.dlpMaterialRequestGrid;
	controller.quick.custom_odt = "ODT";
	list.get_args();
	controller.setPage(3);
	controller.quick.custom_odt = "ODT-2";
	assert.equal(list.get_args().start, 0);
	await list.render_count();
	assert.equal(count, 1);
	assert.deepEqual(controller.summary, []);
	route = ["Form", "Material Request", "MR-1"];
	listeners[0]();
	assert.equal(classes.has("dlp-material-request-grid-active"), false);
	let hide;
	const page = {};
	list.page = {
		wrapper: {
			0: page,
			off() {
				return this;
			},
			one(event, fn) {
				assert.equal(event, "hide.dlpMRLayout");
				hide = fn;
			},
		},
	};
	env.frappe.container = { page };
	env.__dlpActiveGridRoutes = new Set();
	route = ["List", "Material Request", "List"];
	listeners[0]();
	route = ["Form", "Material Request", "MR-2"];
	listeners[0]();
	assert.equal(
		classes.has("dlp-material-request-grid-active"),
		true,
		"list is still visible during getdoc"
	);
	assert.equal(classes.has("dlp-grid-active"), true, "keep the shared grid header and filters");
	assert.equal(env.__dlpActiveGridRoutes.has("dlp-material-request-grid-active"), true);
	hide();
	env.frappe.container.page = {};
	assert.equal(
		classes.has("dlp-material-request-grid-active"),
		false,
		"release layout on Desk hide"
	);
	assert.equal(classes.has("dlp-grid-active"), false);
	env.frappe.container.page = page;
	listeners[0]();
	env.__dlpActiveGridRoutes.add("dlp-sales-order-grid-active");
	hide();
	env.frappe.container.page = {};
	assert.equal(
		classes.has("dlp-grid-active"),
		true,
		"another visible list still owns shared styling"
	);
	listeners[0]();
	assert.equal(
		classes.has("dlp-material-request-grid-active"),
		false,
		"cached form already visible"
	);
});
test("form refresh mounts one readonly first-content summary and never dirties the document", () => {
	const vm = require("node:vm");
	const source = fs.readFileSync(
		require("node:path").join(__dirname, base, "material_request_form.js"),
		"utf8"
	);
	let mounts = 0,
		installs = 0,
		html = "",
		handler;
	const layout = {
		length: 1,
		removeClass() {
			return this;
		},
	};
	const wrapper = {
		prependTo(target) {
			assert.equal(target, layout);
			mounts++;
			return this;
		},
		off() {
			return this;
		},
		html(value) {
			html = value;
			return this;
		},
	};
	const document = {
		on(event, fn) {
			assert.equal(event, "form-refresh.dlpMR");
			installs++;
			handler = fn;
		},
	};
	const context = {
		document,
		$: (target) => (target === document ? document : wrapper),
		frappe: { ui: { form: { on() {} } }, perm: { has_perm: (doctype, level) => level === 0 } },
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(source, context);
	vm.runInNewContext(source, context);
	const doc = {
		custom_odt: "ODT<1",
		custom_mes_issue_category: "semi_finished",
		custom_material_request_no: "secret",
		__unsaved: 0,
	};
	const frm = {
		doc,
		meta: {
			fields: [
				{ fieldname: "custom_odt" },
				{ fieldname: "custom_mes_issue_category" },
				{ fieldname: "custom_material_request_no", permlevel: 1 },
			],
		},
		layout: { wrapper: layout },
		set_value() {
			throw Error("summary must never write");
		},
		dirty() {
			throw Error("summary must never dirty");
		},
		save() {
			throw Error("summary must never save");
		},
	};
	handler(null, { ...frm, doctype: "Purchase Order" });
	assert.equal(mounts, 0);
	frm.doctype = "Material Request";
	handler(null, frm);
	handler(null, frm);
	assert.equal(mounts, 1);
	assert.equal(installs, 1);
	assert.equal(doc.__unsaved, 0);
	assert.match(html, /ODT&lt;1/);
	assert.match(html, /半成品申请/);
	assert.doesNotMatch(html, /secret/);
});
test("ODT waits on the list, then renders only the latest request without a loading form or a second fetch", async () => {
	const vm = require("node:vm"),
		calls = [],
		routes = [],
		alerts = [],
		paints = [];
	let config,
		click,
		route = ["List", "Material Request", "List"],
		hints = 0,
		rows = "";
	const result = {
		off() {
			return this;
		},
		on(event, selector, fn) {
			if (selector === "[data-mr-form]") click = fn;
			return this;
		},
	};
	const wrapper = {
		off() {
			return this;
		},
		on() {
			return this;
		},
		html(value) {
			paints.push(value);
		},
		find: () => ({
			html(value) {
				rows = value;
			},
			find: () => ({ length: 0 }),
		}),
	};
	const context = {
		location: { search: "" },
		URLSearchParams,
		DeepLinkERPCompactList: {
			create(v) {
				config = v;
				return { install() {} };
			},
		},
		$: () => ({
			attr() {
				return this;
			},
			appendTo() {
				hints++;
				return this;
			},
			remove() {
				hints--;
			},
		}),
		frappe: {
			get_route: () => route,
			perm: { has_perm: () => true },
			show_alert: (notice) => alerts.push(notice),
			call: ({ args }) => new Promise((resolve) => calls.push({ args, resolve })),
			set_route(...next) {
				routes.push(next);
				route = next;
				return context.module.exports.refresh({
					doc: { name: next[2], custom_odt: "ODT", docstatus: 1 },
					meta: { fields: [] },
					layout: { wrapper: { length: 1, addClass() {} } },
					dlpMaterialRequestSummary: wrapper,
				});
			},
		},
	};
	vm.runInNewContext(workspaceScript, context);
	vm.runInNewContext(
		fs.readFileSync(
			require("node:path").join(__dirname, base, "material_request_list.js"),
			"utf8"
		),
		context
	);
	const c = { root: context, mrKind: "order", allowed: new Set(), list: { $result: result } };
	config.onMount(c);
	context.module = { exports: {} };
	context.require = () => context.DeepLinkERPMaterialRequestWorkspace;
	vm.runInNewContext(
		fs.readFileSync(
			require("node:path").join(__dirname, base, "material_request_form.js"),
			"utf8"
		),
		context
	);
	const link = (name) => ({
		currentTarget: { dataset: { mrForm: name } },
		preventDefault() {},
		stopPropagation() {},
	});
	await click({
		...link("A"),
		metaKey: true,
		preventDefault: () => assert.fail("keep native link"),
	});
	const a = click(link("A"));
	await click(link("A"));
	const b = click(link("B"));
	assert.equal(calls.length, 2);
	assert.equal(hints, 2);
	assert.equal(routes.length, 0);
	assert.equal(calls[1].args.names[0], "B");
	assert.equal(calls[1].args.detail, true);
	calls[1].resolve({ message: { B: { lines: [{ item_code: "ITEM-B" }] } } });
	await b;
	calls[0].resolve({ message: { A: { lines: [{ item_code: "ITEM-A" }] } } });
	await a;
	assert.deepEqual(routes, [["Form", "Material Request", "B"]]);
	assert.equal(calls.length, 2);
	assert.equal(paints.length, 1);
	assert.match(paints[0], /领料清单/);
	assert.match(rows, /ITEM-B/);
	assert.equal(context.DeepLinkERPMaterialRequestGrid.takePicking("B"), undefined);
	route = ["List", "Material Request", "List"];
	const failed = click(link("C"));
	calls[2].resolve({ message: {} });
	await failed;
	assert.equal(alerts.length, 1);
	const retry = click(link("C"));
	route = ["List", "Stock Entry"];
	calls[3].resolve({ message: { C: { lines: [] } } });
	await retry;
	assert.equal(routes.length, 1);
	assert.equal(hints, 0);
	context.frappe.set_route = (...next) => {
		route = next;
	};
	route = ["List", "Material Request", "List"];
	const delayed = click(link("D"));
	calls[4].resolve({ message: { D: { lines: [] } } });
	await delayed;
	const grid = context.DeepLinkERPMaterialRequestGrid;
	assert.equal(grid.takePicking("B"), undefined);
	assert.deepEqual(grid.takePicking("D"), { D: { lines: [] } });
	route = ["List", "Material Request", "List"];
	const abandoned = click(link("D"));
	calls[5].resolve({ message: { D: { lines: [] } } });
	await abandoned;
	route = ["Form", "Material Request", "D"];
	assert.equal(grid.takePicking("D"), undefined);
});
test("switching ODT hides old picking rows and native tabs until the current request resolves", async () => {
	const vm = require("node:vm"),
		calls = {};
	let visible = false,
		html = "OLD-ODT",
		rows = "",
		retry;
	const layout = {
		length: 1,
		addClass() {
			visible = true;
		},
		removeClass() {
			visible = false;
		},
	};
	const wrapper = {
		off() {
			return this;
		},
		on() {
			return this;
		},
		html(v) {
			html = v;
			rows = "";
		},
		find() {
			return {
				html(v) {
					rows = v;
				},
				find() {
					return { length: 0 };
				},
			};
		},
	};
	const context = {
		location: { search: "" },
		URLSearchParams,
		frappe: {
			perm: { has_perm: () => true },
			call: ({ args }) =>
				new Promise((resolve) => {
					calls[args.names[0]] = resolve;
				}).then((message) => ({ message })),
		},
	};
	vm.runInNewContext(workspaceScript, context);
	context.module = { exports: {} };
	context.require = () => context.DeepLinkERPMaterialRequestWorkspace;
	vm.runInNewContext(
		fs.readFileSync(
			require("node:path").join(__dirname, base, "material_request_form.js"),
			"utf8"
		),
		context
	);
	const frm = {
		meta: { fields: [{ fieldname: "custom_odt" }] },
		layout: { wrapper: layout },
		dlpMaterialRequestSummary: wrapper,
	};
	const open = (name) => {
		frm.doc = { name, custom_odt: name, docstatus: 1 };
		return context.module.exports.refresh(frm);
	};
	const a = open("A");
	assert.equal(visible, true);
	assert.match(html, /role="status"/);
	assert.doesNotMatch(html, /OLD-ODT/);
	const b = open("B");
	calls.B({ B: { lines: [{ item_code: "ITEM-B" }] } });
	await b;
	assert.match(html, /领料清单/);
	assert.match(rows, /ITEM-B/);
	calls.A({});
	await a;
	assert.equal(visible, true);
	assert.match(rows, /ITEM-B/);
	const c = open("C");
	assert.equal(rows, "");
	calls.C({});
	await c;
	assert.equal(visible, false);
	assert.doesNotMatch(html, /role="status"/);
	context.$ = () => ({
		text(value) {
			this.label = value;
			return this;
		},
		on(event, fn) {
			retry = fn;
			return this;
		},
	});
	wrapper.append = (button) => {
		html += button.label;
	};
	const d = open("D");
	calls.D(Promise.reject(new Error("offline")));
	await d;
	assert.equal(visible, false);
	assert.match(html, /物料读取失败，重试/);
	const again = retry();
	calls.D({ D: { lines: [{ item_code: "ITEM-D" }] } });
	await again;
	assert.equal(visible, true);
	assert.match(rows, /ITEM-D/);
});
test("missing optional metadata cannot become invalid MR query or export fields", () => {
	const allowed = mr.allowedFields({ fields: [{ fieldname: "status" }] }, () => true, [
		"name",
		"owner",
	]);
	const q = mr.buildQuery(
		{ fields: ["`tabMaterial Request`.`name`", "custom_odt"], filters: [], or_filters: [] },
		{ custom_odt: "absent", custom_mes_issue_category: "absent", search: "id" },
		allowed
	);
	assert.deepEqual(q.fields, ["`tabMaterial Request`.`name`"]);
	assert.deepEqual(q.filters, []);
	assert.deepEqual(q.or_filters, [["Material Request", "name", "like", "%id%"]]);
	assert.deepEqual(mr.buildRequests(q, ["custom_odt", "name"], allowed).export.fields, ["name"]);
});
test("legacy list retains blank ODT and category fallback as display-only columns", () => {
	const notices = [];
	const env = {
		frappe: {
			model: { std_fields_list: ["name", "owner"] },
			perm: { has_perm: () => true },
			boot: {},
			get_route: () => ["List", "Material Request", "List"],
			show_alert: (notice) => notices.push(notice),
		},
	};
	const list = {
		doctype: "Material Request",
		view_name: "List",
		meta: { fields: [{ fieldname: "material_request_type" }] },
		fields: [["name", "Material Request"]],
		data: [],
		get_args() {
			return { fields: this.fields, filters: [], or_filters: [] };
		},
		render_header() {},
		get_form_link() {
			return "/desk/material-request/MR";
		},
		get_indicator_html() {
			return "";
		},
	};
	const controller = mr.mount(list, env);
	assert.deepEqual(controller.preferences.columns.slice(0, 2), ["custom_odt", "mr_product"]);
	const header = list.get_header_html();
	assert.doesNotMatch(
		header,
		/data-sort-by="custom_odt"|data-sort-by="custom_mes_issue_category"/
	);
	assert.doesNotMatch(header, /data-sort-by="name"|ERP申请号/);
	const html = list.get_list_row_html({
		name: "MR",
		material_request_type: "Material Issue",
		custom_odt: "must not expose",
	});
	assert.match(html, /data-fieldname="custom_odt"/);
	assert.equal(
		mr.renderValue("custom_mes_issue_category", { material_request_type: "Material Issue" }),
		"Material Issue"
	);
	assert.doesNotMatch(html, /must not expose/);
	assert.deepEqual(list.get_args().fields, [
		["name", "Material Request"],
		["owner", "Material Request"],
		["material_request_type", "Material Request"],
	]);
	assert.doesNotMatch(html, />MR</);
	assert.match(html, /<span class="list-subject"><a href="\/desk\/material-request\/MR"/);
	mr.mount(list, env);
	assert.equal(notices.length, 1);
});
test("legacy stored sorting cannot query missing display-only fields", () => {
	const allowed = new Set(["name", "owner"]);
	for (const order_by of [
		"custom_odt asc",
		"`tabMaterial Request`.`custom_mes_issue_category` desc",
	]) {
		const q = mr.buildQuery(
			{ fields: ["name"], filters: [], or_filters: [], order_by },
			{},
			allowed
		);
		assert.equal(q.order_by, "name desc");
		assert.equal(mr.buildRequests(q, ["name"], allowed).export.order_by, "name desc");
	}
	const q = mr.buildQuery(
		{ fields: ["name"], filters: [], or_filters: [], order_by: "custom_odt asc, name asc" },
		{},
		allowed
	);
	assert.equal(q.order_by, "name asc");
	const installed = mr.buildQuery(
		{ fields: ["name"], filters: [], or_filters: [], order_by: "custom_odt asc" },
		{},
		new Set(["name", "custom_odt"])
	);
	assert.equal(installed.order_by, "custom_odt asc");
});
test("inherited category keys fall back to the original type in list and form", () => {
	const form = require(base + "material_request_form.js");
	for (const custom_mes_issue_category of ["constructor", "__proto__", "toString"]) {
		const doc = { custom_mes_issue_category, material_request_type: "Material Issue" };
		const translate = (x) => (x === "Material Issue" ? "发料" : x);
		assert.equal(mr.renderValue("custom_mes_issue_category", doc, { translate }), "发料");
		const html = form.summaryHTML(doc, new Set(Object.keys(doc)), translate);
		assert.match(html, />发料<\/dd>/);
		assert.doesNotMatch(html, /function|Object/);
	}
});
test("Spanish desktop keeps warehouse labels, stage snapshots and material quantities separate", () => {
	const vm = require("node:vm");
	const es = {
		物料编码: "Código del material",
		物料名称: "Nombre del material",
		需求数量: "Cantidad solicitada",
		已领数量: "Cantidad surtida",
		待领数量: "Cantidad por surtir",
		单位: "Unidad",
		库位: "Ubicación de surtido",
		生产工序: "Proceso de producción",
		"注塑 ABS 部件前盖": "Inyección de tapa delantera de ABS",
		查看依据: "Ver base",
		"查看依据:Material Request picking evidence": "Ver cálculo",
	};
	const context = {
		frappe: { boot: { lang: "es" } },
		__: (text, _, scope) => es[`${text}:${scope}`] || es[text] || text,
		module: { exports: {} },
	};
	vm.runInNewContext(workspaceScript, context);
	const workspace = context.module.exports;
	context.require = () => workspace;
	vm.runInNewContext(
		fs.readFileSync(
			require("node:path").join(__dirname, base, "material_request_form.js"),
			"utf8"
		),
		context
	);
	const data = {
		lines: [
			{
				name: "1",
				item_code: "ABS-10",
				item_name: "ABS原料 MATERIAL ABS",
				qty: 1.2500001,
				pending: 1.2500001,
				issued: 0,
				uom: "个：pieza",
				location: "AG10A01",
				display_bin: "AG10A01",
				uses: [{ stage: ["注塑 ABS 部件前盖", null] }],
			},
		],
	};
	const html = context.module.exports.materialsHTML(data, { query: "", page: 0 });
	for (const label of [
		"Nombre del material",
		"Cantidad por surtir",
		"Unidad",
		"Ubicación de surtido",
	])
		assert.ok(
			html.includes(
				'<th scope="col"' +
					(label === "Cantidad por surtir" ? ' class="dlp-mr-quantity"' : "") +
					">" +
					label +
					"</th>"
			)
		);
	for (const value of ["MATERIAL ABS", "pieza", "AG10A01", "1.25"])
		assert.ok(html.includes(">" + value + "<"));
	assert.match(html, /Ver cálculo<\/button>/);
	assert.doesNotMatch(html, /Ver base/);
	assert.doesNotMatch(html, /Proceso de producción/);
	assert.match(
		context.module.exports.materialsHTML(data, { open: "1" }),
		/Inyección de tapa delantera de ABS/
	);
	assert.doesNotMatch(html, /1\.2500001|注塑 ABS|ABS原料/);
});
test("BD0025 separates component totals, physical lines and unlocated SKUs", () => {
	const ws = require(base + "material_request_workspace.js");
	const lines = [];
	for (const [k, l] of ["TPU", "Front", "Rear"].entries())
		for (let i = 0; i < 30; i++) {
			const located = k !== 1;
			lines.push({
				name: l + i,
				idx: lines.length + 1,
				item_code: l + "-SKU-" + i,
				item_name: l,
				pending: i === 29 ? 830 : 100,
				uom: i % 2 ? "件：pieza" : "个：pieza",
				summary_uom: "件：pieza",
				pick_state: located ? "sufficient" : "unlocated",
				bin_label: located ? "P17R21P" : null,
				location: located ? "P17R21P 库位" : null,
				uses: [{ model: "Test " + i }],
			});
		}
	for (const part of ["clip A", "clip B", "clip C", "clip D"])
		lines.push({
			name: part,
			item_code: part,
			item_name: part,
			pending: 3730,
			uom: "件：pieza",
			summary_uom: "件：pieza",
			pick_state: "sufficient",
			location: "CLIP",
		});
	const summary = ws.overview(lines);
	assert.equal(summary.parts.length, 7);
	assert.equal(summary.perPart.value, 3730);
	const view = ws.pickingHTML({ lines }, {});
	assert.equal((view.match(/data-mr-group=/g) || []).length, 0);
	assert.match(view, /Front-SKU-29/);
	assert.doesNotMatch(view, /26,110/);
	const drill = ws.pickingHTML({ lines }, { filter: "unlocated", groupKey: "Front" });
	assert.match(drill, /Front-SKU-29/);
	assert.doesNotMatch(drill, /TPU-SKU-/);
	const byBin = ws.pickingHTML({ lines }, { mode: "bin", groupKey: "CLIP" });
	assert.match(byBin, /clip A/);
	assert.doesNotMatch(byBin, /Front-SKU-/);
	assert.equal(
		ws.amount([
			{ pending: 1, uom: "kg" },
			{ pending: 2, uom: "pcs" },
		]).value,
		undefined
	);
});
test("issue defaults respect whole packs, shared stock, unlocated codes and server remaining quantities", async () => {
	const vm = require("node:vm"),
		sample = {
			item_code: "A",
			name: "r",
			uom: "pieza",
			conversion_factor: 1,
			location: "BIN",
			stock: 20,
			pick_state: "sufficient",
		};
	const db = {
		one: { lines: [{ ...sample, pending: 11 }] },
		two: { lines: [{ ...sample, pending: 14 }] },
		three: { lines: [{ ...sample, pending: 3, location: null, pick_state: "unlocated" }] },
	};
	const context = { frappe: { call: async () => ({ message: db }) } };
	vm.runInNewContext(workspaceScript, context);
	const configs = Object.keys(db).map((name) => ({
		doc: { company: "YUEWEI MX", name },
		rows: [
			{
				material_request_item: "r",
				qty: 9,
				conversion_factor: 10,
				uom: "paquete",
				s_warehouse: "OLD",
			},
		],
	}));
	await context.DeepLinkERPMaterialRequestWorkspace.prepareIssueRows(configs);
	assert.deepEqual(
		configs.map((c) => [c.rows[0].qty, c.rows[0].s_warehouse]),
		[
			[11, "BIN"],
			[0, "BIN"],
			[0, ""],
		]
	);
	assert.equal(configs[0].rows[0].uom, "pieza");
});
