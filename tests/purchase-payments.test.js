const test = require("node:test");
const assert = require("node:assert/strict");
const engine = require("../deeplinkerp_branding/public/js/compact_list.js");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
function financePageConfiguration(file, route, lang = "zh") {
	let config;
	const page = { main: { append() {} }, set_secondary_action() {} };
	const host = {
		DeepLinkERPCompactList: {
			...engine,
			create: (value) => {
				if (value.pageRoute) config = value;
				return engine.create(value);
			},
		},
		frappe: {
			pages: { [route]: {} },
			ui: { make_app_page: () => page },
			model: { with_doctype: () => new Promise(() => {}) },
		},
		DeepLinkERPPurchasePayments: {},
	};
	host.frappe.boot = { lang };
	if (lang.startsWith("es")) {
		const dictionary = new Map(
			fs
				.readFileSync(
					path.join(__dirname, "../deeplinkerp_branding/translations/es.csv"),
					"utf8"
				)
				.split(/\r?\n/)
				.map((line) => line.split(","))
		);
		host.__ = (label) => dictionary.get(label) || label;
	}
	vm.runInNewContext(
		fs.readFileSync(
			path.join(__dirname, "../deeplinkerp_branding/public/js/purchase_material_list.js"),
			"utf8"
		),
		{ globalThis: host }
	);
	vm.runInNewContext(fs.readFileSync(path.join(__dirname, file), "utf8"), { globalThis: host });
	if (route === "purchase-payment-records") host.DeepLinkERPPurchasePayments.recordsPage({});
	else host.frappe.pages[route].on_page_load({});
	return config;
}
test("first-page receipt materials render and expand without another request", async () => {
	const materials = require("../deeplinkerp_branding/public/js/purchase_material_list.js");
	const store = materials.store("Purchase Receipt");
	const row = {
		name: "PR",
		modified: "v1",
		receipt_materials: { modified: "v1", lines: [{ item_code: "A" }] },
	};
	const rpc = {
		call() {
			assert.fail("receipt detail was already present");
		},
	};
	assert.equal(store.get(row).lines[0].item_code, "A");
	assert.equal(await store.prefetch(rpc, [row]), false);
	assert.equal((await store.load(rpc, row)).lines[0].item_code, "A");
	assert.equal(materials.store("Purchase Invoice").get(row), undefined);
});

test("only missing or changed receipt lines go through the original reader", async () => {
	const store = require("../deeplinkerp_branding/public/js/purchase_material_list.js").store(
		"Purchase Receipt"
	);
	const row = {
		name: "PR",
		modified: "v2",
		receipt_materials: { modified: "v1", lines: [{ item_code: "old" }] },
	};
	const requests = [];
	const rpc = {
		call({ args }) {
			requests.push(JSON.parse(args.names));
			return { message: { documents: { PR: [{ item_code: "new" }] } } };
		},
	};
	await store.prefetch(rpc, [
		{ name: "current", modified: "v1", receipt_materials: { modified: "v1", lines: [] } },
		row,
		{ name: "missing" },
	]);
	assert.deepEqual(requests, [["PR", "missing"]]);
	assert.equal(store.get(row).lines[0].item_code, "new");
	assert.equal(store.get({ name: "missing" }).error, "unreadable");
});

test("order procurement actions expose receipt only using server eligibility", () => {
	global.frappe = { model: { can_create: () => true, can_read: () => true } };
	require("../deeplinkerp_branding/public/js/purchase_payments.js");
	const actions = global.DeepLinkERPPurchasePayments.orderReceiptAction;
	const doc = {
		name: "PO",
		docstatus: 1,
		status: "To Receive and Bill",
		per_received: 0,
		per_billed: 0,
		receipt_eligibility: { allowed: true, reason: "" },
	};
	assert.match(actions(doc), /dlp-order-receipt/);
	assert.doesNotMatch(actions(doc), /dlp-order-pay|dlp-order-invoice/);
	assert.doesNotMatch(
		actions({ ...doc, receipt_eligibility: { allowed: false, reason: "已关闭" } }),
		/dlp-order-receipt/
	);
});
test("compact default columns hide optional fields while retaining user choices", () => {
	const grid = engine.create({
		doctype: "Sales Order",
		columns: ["name", "customer_name", "company", "owner"].map((fieldname) => ({ fieldname })),
		defaultColumns: ["name", "customer_name"],
	});
	const allowed = new Set(["name", "customer_name", "company"]);
	assert.deepEqual(grid.normalizePreferences(null, allowed).columns, ["name", "customer_name"]);
	assert.deepEqual(
		grid.normalizePreferences({ columns: ["name", "company", "owner"] }, allowed).columns,
		["name", "company"]
	);
});
test("receipt dates use posting_date and inaccessible fields cannot enter native requests", () => {
	const grid = engine.create({
		doctype: "Purchase Receipt",
		columns: [],
		dateField: "posting_date",
		quickFields: ["company"],
	});
	const query = grid.buildQuery(
		{ filters: [], fields: ["name", "grand_total"] },
		{ from_date: "2026-10-01", to_date: "2026-10-03", company: "Denied" },
		new Set(["name", "posting_date"])
	);
	assert.deepEqual(query.fields, ["name"]);
	assert.deepEqual(query.filters, [
		["Purchase Receipt", "posting_date", ">=", "2026-10-01"],
		["Purchase Receipt", "posting_date", "<=", "2026-10-03"],
	]);
});
test("archived approval opens evidence only, even if ERP actions are present in the payload", () => {
	const file = "../deeplinkerp_branding/public/js/purchase_payments.js";
	const row = {
		record_scope: "review",
		number: "A<23",
		name: 'OA"1',
		orders: ["PO1"],
		state: "待核实",
		reason: "疑似重复凭证",
		can_edit: true,
		allowed_actions: ["submit"],
		payee: "<script>",
	};
	const zh = financePageConfiguration(file, "purchase-payment-records").provider;
	const es = financePageConfiguration(file, "purchase-payment-records", "es-MX").provider;
	assert.match(zh.renderValue("action", row), /data-payment-evidence="OA&quot;1".*查看凭证/);
	assert.doesNotMatch(zh.renderValue("action", row), /dlp-payment-preview|提交/);
	assert.match(es.renderValue("state", row), /Por verificar.*Posible comprobante duplicado/);
	const paid = {
		...row,
		record_scope: "history",
		state: "历史已付",
		reason: "钉钉出纳凭证已核对",
	};
	assert.match(es.renderValue("state", paid), /Comprobante de caja de DingTalk verificado/);
	assert.doesNotMatch(zh.renderValue("action", paid), /dlp-payment-preview|提交/);
	assert.match(es.renderValue("action", row), /Ver comprobante/);
	assert.match(es.renderLink(null, row), /A&lt;23/);
	assert.equal(es.renderValue("amount", row), "—");
	assert.equal(es.renderValue("supplier", row), "&lt;script&gt;");
	assert.equal(es.renderLink(null, { name: "PE", record_scope: "erp" }), undefined);
});
test("direct payment records link renders authorized receipts without loading the purchase source page", () => {
	const root = { frappe: { boot: {} }, DeepLinkERPCompactList: engine };
	vm.runInNewContext(
		fs.readFileSync(
			path.join(__dirname, "../deeplinkerp_branding/public/js/purchase_payments.js"),
			"utf8"
		),
		{ globalThis: root }
	);
	const file = {
		attachment_id: "abc/2",
		version: "v3",
		downloadable: true,
		filename: "<receipt>",
	};
	const data = { name: "OA-1", source: {}, cashier: { attachments: [file] } };
	const html = root.DeepLinkERPPurchasePayments.attachmentHTML(data);
	assert.match(
		html,
		/download_source_attachment\?name=OA-1&amp;attachment_id=abc%2F2&amp;version=v3/
	);
	assert.match(html, /&lt;receipt&gt;/);
	data.cashier.payment_evidence_status = "hidden";
	assert.doesNotMatch(
		root.DeepLinkERPPurchasePayments.attachmentHTML(data),
		/receipt|download_source_attachment/
	);
});
test("scope and page offsets are independent, history totals and refunds remain separated", () => {
	const p = financePageConfiguration(
		"../deeplinkerp_branding/public/js/purchase_payments.js",
		"purchase-payment-records"
	).provider;
	const c = { providerOrderBy: "posting_date desc", page: 1, pageSize: 50 };
	assert.equal(p.request(c).args.record_scope, "all");
	c.recordScope = "history";
	assert.equal(p.request(c).args.record_scope, "history");
	assert.equal(p.request(c).args.start, 50);
	assert.match(
		p.summary({
			providerPayload: {
				record_scope: "all",
				totals: [
					{ payment_type: "History", currency: "CNY", amount: 30 },
					{ payment_type: "Receive", currency: "MXN", amount: 10 },
				],
			},
		}),
		/历史已付 30.00 CNY.*退款 10.00 MXN/
	);
});
test("payment record main view keeps compact bank payment columns and existing reference/voucher detail columns available", () => {
	const config = financePageConfiguration(
		"../deeplinkerp_branding/public/js/purchase_payments.js",
		"purchase-payment-records"
	);
	assert.equal(config.purchaseChrome, true);
	assert.ok(config.provider.defaultColumns.includes("amount"));
	assert.ok(!config.provider.defaultColumns.includes("references"));
	for (const field of ["references", "vouchers", "sync_issues"])
		assert.ok(config.provider.columns.some((col) => col.fieldname === field));
	assert.deepEqual(Array.from(config.mainFilterFields), [
		"search",
		"company",
		"purchase_type",
		"status",
		"from_date",
		"to_date",
	]);
	assert.equal(config.purchaseTypeField, "references");
	const request = config.provider.request({
		providerOrderBy: "posting_date desc",
		quick: { purchase_type: "Service" },
		page: 0,
		pageSize: 20,
	});
	assert.equal(request.args.purchase_type, "Service");
});
test("payment rows distinguish payments and refunds, translating non-posted statuses and escaping warnings", () => {
	const file = "../deeplinkerp_branding/public/js/purchase_payments.js";
	const zh = financePageConfiguration(file, "purchase-payment-records").provider;
	const es = financePageConfiguration(file, "purchase-payment-records", "es-MX").provider;
	const row = {
		payment_type: "Receive",
		state: "已取消 · 未计已付",
		amount: 120,
		currency: "MXN",
		warnings: ["<bad>"],
	};
	assert.equal(zh.renderValue("payment_type", row), "退款");
	assert.equal(es.renderValue("payment_type", row), "Reembolso");
	assert.equal(es.renderValue("payment_type", { payment_type: "Pay" }), "Pago");
	assert.match(es.renderValue("state", row), /Cancelado.*aria-label="&lt;bad&gt;"/);
	assert.match(es.renderValue("state", { state: "草稿 · 未计已付" }), /Borrador/);
	assert.equal(es.renderValue("amount", row), "120.00 MXN");
	assert.match(
		es.renderValue("action", { name: "PE-1", can_edit: true }),
		/dlp-payment-preview.*PE-1.*Editar borrador/
	);
});
test("purchase ledgers group only visible default fields without changing export or custom columns", () => {
	const receipt = [
		"name",
		"supplier_name",
		"materials",
		"posting_date",
		"grand_total",
		"status",
		"orders",
		"per_billed",
		"invoices",
		"payment_action",
	];
	const payable = financePageConfiguration(
		"../deeplinkerp_branding/deeplinkerp_branding/page/purchase_payables/purchase_payables.js",
		"purchase-payables"
	).provider.defaultColumns;
	const payment = financePageConfiguration(
		"../deeplinkerp_branding/public/js/purchase_payments.js",
		"purchase-payment-records"
	).provider.defaultColumns;
	for (const [kind, defaults] of [
		["receipt", receipt],
		["payable", payable],
		["payment", payment],
	]) {
		const visible = defaults.filter((k) => !["stage", "invoices", "advance_open"].includes(k));
		const cols = visible.map((fieldname) => ({ fieldname, width: 100 }));
		const before = JSON.stringify(cols);
		const grouped = engine.ledgerColumns(kind, cols, defaults);
		assert.equal(grouped.length, kind === "payable" ? 6 : 7);
		assert.deepEqual(
			grouped[0].parts.map((k) => k.fieldname),
			[kind === "receipt" ? "materials" : "supplier", "name"]
		);
		assert.deepEqual(
			grouped.flatMap((k) => k.parts.map((p) => p.fieldname)).sort(),
			[...visible].sort()
		);
		assert.equal(JSON.stringify(cols), before);
		const reordered = [...cols].reverse();
		assert.equal(engine.ledgerColumns(kind, reordered, defaults), null);
		assert.equal(engine.ledgerColumns(null, cols, defaults), null);
	}
});

test("payable main amounts use authoritative account currency totals and paid balance with full filtered summary", () => {
	const config = financePageConfiguration(
		"../deeplinkerp_branding/deeplinkerp_branding/page/purchase_payables/purchase_payables.js",
		"purchase-payables"
	);
	assert.equal(config.purchaseChrome, true);
	assert.equal(config.purchaseTypeField, "items");
	assert.equal(
		config.controls.some((control) => control.fieldname === "purchase_type"),
		false
	);
	assert.equal(
		config.provider.request({ quick: { purchase_type: "Trade" }, page: 0, pageSize: 20 }).args
			.purchase_type,
		"Trade"
	);
	for (const field of [
		"stage",
		"purchase_type",
		"order_total",
		"advance_paid",
		"outstanding",
		"receipts",
		"orders",
	])
		assert.ok(config.provider.defaultColumns.includes(field));
	for (const field of ["grand_total", "bill_no", "due_date", "total", "settled"])
		assert.ok(config.provider.columns.some((col) => col.fieldname === field));
	const selection = config.provider.request({
		quick: { purchase_type: "Service" },
		page: 0,
		pageSize: 20,
	});
	assert.equal(selection.args.purchase_type, "Service");
	assert.equal(selection.method, "deeplinkerp_branding.services.procurement_payables.worklist");
	const doc = {
		grand_total: 100,
		invoice_currency: "USD",
		total: 600,
		settled: 450,
		outstanding: 150,
		currency: "CNY",
	};
	assert.equal(config.provider.renderValue("total", doc), "600.00 CNY");
	assert.equal(config.provider.renderValue("settled", doc), "450.00 CNY");
	assert.match(
		config.provider.summary({
			providerPayload: {
				totals: [{ currency: "CNY", total: 1200, settled: 900, outstanding: 300 }],
			},
		}),
		/1,200\.00 CNY/
	);
	assert.equal(config.provider.renderValue("settled", { ...doc, settled: null }), "—");
	const draft = { grand_total: 100, invoice_currency: "USD", docstatus: 0 };
	assert.equal(
		config.provider.renderValue("total", draft),
		"—",
		"unknown account totals cannot switch to invoice currency under the same heading"
	);
	assert.equal(config.provider.renderValue("grand_total", draft), "100.00 USD");
});
test("trade advance routes via supplier requests without enrolling orders in native batch payment", () => {
	const route = "purchase-payables";
	const page = financePageConfiguration(
		"../deeplinkerp_branding/deeplinkerp_branding/page/purchase_payables/purchase_payables.js",
		route
	);
	const order = {
		name: "PO-1",
		stage: "订单预付",
		request_advance: true,
		trade_label: "<30%> + 70%",
		stamp_missing: true,
		currency: "MXN",
		order_total: 100,
		order_suggested: 30,
		order_available: 100,
	};
	assert.match(page.actionColumn.render(order), /data-trade-advance="PO-1"[^]*出款前补盖章合同/);
	assert.doesNotMatch(page.actionColumn.render(order), /data-ap-action/);
	assert.match(page.provider.renderValue("order_total", order), /&lt;30%&gt;[^]*30.00 MXN/);
	assert.match(
		page.actionColumn.render({ name: "PI", invoice_order: "PO-1", stage: "待付款" }),
		/申请付款/
	);
});
test("finance pages keep density and subsequent custom columns after default layout upgrades", () => {
	for (const [file, route] of [
		["../deeplinkerp_branding/public/js/purchase_payments.js", "purchase-payment-records"],
		[
			"../deeplinkerp_branding/deeplinkerp_branding/page/purchase_payables/purchase_payables.js",
			"purchase-payables",
		],
	]) {
		const config = financePageConfiguration(file, route),
			grid = engine.create(config),
			allowed = new Set(config.columns.map((col) => col.fieldname));
		const previous = { density: "standard", columns: ["name", "company"], version: 3 };
		const next = grid.normalizePreferences(previous, allowed, config.provider.columns);
		if (route === "purchase-payment-records")
			assert.equal(config.backupMigratedPreferences, true);
		assert.equal(next.version, route === "purchase-payables" ? 8 : 4);
		assert.equal(next.density, "standard");
		assert.deepEqual(next.columns, Array.from(config.provider.defaultColumns));
		assert.deepEqual(
			grid.normalizePreferences(
				{ ...next, columns: ["name", "company"] },
				allowed,
				config.provider.columns
			).columns,
			["name", "company"]
		);
	}
});
test("payables reserve the first column for payment status and only actionable documents have a button", () => {
	const config = financePageConfiguration(
		"../deeplinkerp_branding/deeplinkerp_branding/page/purchase_payables/purchase_payables.js",
		"purchase-payables"
	);
	const col = config.actionColumn;
	assert.equal(col.fieldname, "stage");
	assert.equal(col.label, "付款状态");
	assert.equal(config.visibleColumns({}, "stage"), false);
	const row = { doctype: "Purchase Invoice", name: "PI-4", stage: "待付款", action: "pay" };
	assert.match(col.render(row), /<button[^>]+data-ap-action=.*PI-4.*>待付款<\/button>/);
	assert.doesNotMatch(col.render({ ...row, stage: "已付清", action: null }), /<button/);
	assert.match(col.render({ ...row, stage: "已付清", action: null }), /已付清/);
});

test("payable export freezes all authorized filters and selected columns before lazy loading and removes page bounds", async () => {
	const config = financePageConfiguration(
		"../deeplinkerp_branding/deeplinkerp_branding/page/purchase_payables/purchase_payables.js",
		"purchase-payables"
	);
	assert.equal(typeof config.provider.exportCurrent, "function");
	let resolve, exported;
	const c = {
		quick: { company: "C", search: "PI" },
		providerOrderBy: "name asc",
		page: 3,
		pageSize: 100,
		preferences: { columns: ["name", "total", "settled", "outstanding", "action"] },
		root: { frappe: { require: () => new Promise((done) => (resolve = done)) } },
	};
	const loading = config.provider.exportCurrent(c);
	c.quick.search = "changed";
	c.preferences.columns = ["name"];
	c.root.DeepLinkERPPurchaseOrderExport = {
		downloadWorkbook() {},
		fetchNativeWorkbook: async (_root, args, method) => {
			exported = { args, method };
			return new Uint8Array();
		},
	};
	resolve();
	await loading;
	assert.equal(exported.args.company, "C");
	assert.equal(exported.args.search, "PI");
	assert.deepEqual(JSON.parse(exported.args.columns), [
		"stage",
		"name",
		"total",
		"settled",
		"outstanding",
	]);
	assert.equal(exported.args.start, undefined);
	assert.equal(exported.args.page_length, undefined);
	assert.equal(exported.args.export_format, "xlsx");
	assert.match(exported.method, /procurement_payables\.worklist$/);
	assert.equal(exported.args.order_by, "name asc");
	assert.ok(config.provider.sortFields.includes("posting_date"));
});

function reviewCase(lang = "zh") {
	const dictionary = new Map(
		fs
			.readFileSync(
				path.join(__dirname, "../deeplinkerp_branding/translations/es.csv"),
				"utf8"
			)
			.split(/\r?\n/)
			.map((line) => line.split(","))
	);
	const host = {
		frappe: { boot: { lang } },
		__: (text) => (lang === "es" ? dictionary.get(text) || text : text),
	};
	vm.runInNewContext(
		fs.readFileSync(
			path.join(__dirname, "../deeplinkerp_branding/public/js/purchase_payments.js"),
			"utf8"
		),
		host
	);
	const row = {
		company: "MX",
		order: "PO-1",
		supplier: "<img onerror=1>",
		name: "OA",
		version: "v1",
		amount: "9.50",
		currency: "MXN",
		bound: true,
		payee: "Shop",
		images: [{ id: "key", payment: true }],
		review: {
			checked: true,
			included: true,
			date: "2026-09-01",
			images: ["key"],
			amount: "9.50",
		},
	};
	return { api: host.DeepLinkERPPurchasePayments, row };
}
for (const lang of ["zh", "es-MX"])
	test(
		"direct review is visible without action column, preserves scope and escapes IDs " + lang,
		() => {
			const p = financePageConfiguration(
				"../deeplinkerp_branding/public/js/purchase_payments.js",
				"purchase-payment-records",
				lang
			).provider;
			const row = {
				name: 'OA"1',
				number: "A<23",
				record_scope: "review",
				can_review: true,
				review_region: "MX",
				limited_review: true,
				supplier: "<Seller>",
				requested: 10,
				currency: "MXN",
				orders: ["PO-1"],
			};
			assert.match(
				p.renderLink(null, row),
				lang === "zh" ? /核对 · 墨西哥/ : /Verificar · México/
			);
			assert.match(p.renderLink(null, row), /A&lt;23/);
			assert.match(p.renderValue("action", row), /data-payment-evidence="OA&quot;1"/);
			assert.doesNotMatch(p.renderValue("references", row), /href=/);
			assert.equal(p.renderValue("supplier", row), "&lt;Seller&gt;");
			assert.match(
				p.renderValue("amount", row),
				lang === "zh" ? /申请金额/ : /Importe solicitado/
			);
			const c = {
				providerOrderBy: "posting_date desc",
				page: 0,
				pageSize: 50,
				recordScope: "review",
				reviewRegion: "CN",
			};
			assert.equal(p.request(c).args.review_region, "CN");
			c.recordScope = "all";
			assert.equal(p.request(c).args.review_region, "all");
		}
	);
test("cashier batch contains only checked eligible rows and no executable payment parameters", () => {
	const { api, row } = reviewCase();
	const invalid = [
		{ ...row, bound: false },
		{ ...row, images: [] },
		...[{ included: false }, { amount: "8.50" }, { date: "" }, { images: [] }].map((data) => ({
			...row,
			review: { ...row.review, ...data },
		})),
	];
	const items = api.batchItems([row, ...invalid]);
	assert.equal(items.length, 1);
	assert.equal(items[0].name, "OA");
	assert.equal(items[0].amount, "9.50");
	assert.equal(items[0].images[0], "key");
	assert.ok(!("payment_entries" in items[0]));
});
for (const lang of ["zh", "es"])
	test("cashier view and verified evidence " + lang, () => {
		const { row, api } = reviewCase(lang);
		const markup = api.reviewPanel(row, row.review);
		assert.match(markup, /purchase-order\/PO-1/);
		assert.doesNotMatch(markup, /<img onerror/);
		assert.ok(markup.includes(lang === "es" ? "Fecha real de pago" : "实际付款日期"));
		const scoped = api.reviewPanel(
			{
				...row,
				order_preview: {
					date: "2026-09-01",
					lines: [
						{
							item_code: "SKU-1",
							item_name: "<script>bad</script>",
							qty: 4,
							uom: "pz",
							amount: 9.5,
						},
					],
				},
			},
			row.review
		);
		assert.match(scoped, /PO-1.*2026-09-01/);
		assert.match(scoped, /SKU-1/);
		assert.match(scoped, /4 pz/);
		assert.match(scoped, /9.50 MXN/);
		assert.ok(scoped.includes(lang === "es" ? "Fecha del pedido" : "订单日期"));
		assert.doesNotMatch(scoped, /href=|<script>|<img onerror/);
		assert.match(scoped, /data-proof="0"/);
		assert.match(scoped, /data-include/);
		const confirmed = api.historyHTML({
			...row,
			orders: [row.order],
			confirmed_by: "Treasury",
			receipt_images: ["img-key"],
		});
		assert.match(confirmed, /data-receipt="img-key"/);
		assert.match(confirmed, /Treasury/);
		assert.ok(confirmed.includes(lang === "es" ? "Verificado por" : "核对人"));
	});
