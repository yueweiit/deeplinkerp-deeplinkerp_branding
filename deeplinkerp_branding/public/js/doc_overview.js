// Read-only summary card and layout clean-up for business documents; it never saves, fetches or changes field properties.
(function (root, factory) {
	const status =
		root.DeepLinkERPSalesStatus ||
		(typeof require === "function" ? require("./sales_order_status.js") : null);
	const api = factory(root, status);
	if (typeof module === "object" && module.exports) module.exports = api;
	root.DeepLinkERPDocOverview = api;
	// Desk evaluates app assets once, but guard against a second copy registering duplicate handlers.
	if (root.frappe?.ui?.form && !root.__dlpDocOverviewInstalled) {
		root.__dlpDocOverviewInstalled = true;
		api.install(root);
	}
})(typeof globalThis !== "undefined" ? globalThis : this, function (root, salesStatus) {
	"use strict";
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(char) =>
				({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char])
		);
	const translate = (text) => (typeof root.__ === "function" ? root.__(text) : text);
	const defaultMoney = (value, currency) =>
		typeof root.format_currency === "function"
			? root.format_currency(value, currency)
			: `${currency ? `${currency} ` : ""}${(Number(value) || 0).toFixed(2)}`;
	const defaultDate = (value) => root.frappe?.datetime?.str_to_user?.(value) || value;
	const percent = (value) => `${Math.round(Math.min(Math.max(Number(value) || 0, 0), 100))}%`;
	const quantity = (value) =>
		(Number(value) || 0).toLocaleString(undefined, { maximumFractionDigits: 3 });
	const fill = (text, ...args) =>
		args.reduce((out, arg, index) => out.replace(`{${index}}`, arg), text);
	const unique = (values) => [...new Set(values.filter(Boolean))];
	const route = (doctype) => `/desk/${doctype.toLowerCase().replace(/ /g, "-")}/`;
	const docLink = (doctype, name) =>
		`<a href="${esc(route(doctype) + encodeURIComponent(name))}">${esc(name)}</a>`;

	// After submission values no longer change, so zero amounts and unticked boxes only repeat defaults.
	const KEEP_WHEN_ZERO = new Set([
		"grand_total",
		"rounded_total",
		"total",
		"net_total",
		"total_qty",
		"advance_paid",
		"custom_china_settled_amount",
		"paid_amount",
		"received_amount",
	]);
	const NUMERIC = new Set(["Currency", "Float", "Int", "Percent"]);
	function settledNoiseFields(doc, controls, keep = KEEP_WHEN_ZERO) {
		if (doc.docstatus === 0) return [];
		return controls
			.filter(
				({ fieldname, fieldtype, status }) =>
					status === "Read" &&
					!keep.has(fieldname) &&
					(NUMERIC.has(fieldtype) || fieldtype === "Check") &&
					!Number(doc[fieldname])
			)
			.map((control) => control.fieldname);
	}

	// A rule is `true` for machine bookkeeping that is never read by people, or a predicate on the field value.
	function ruleNoiseFields(doc, rules = {}) {
		return Object.keys(rules).filter(
			(field) => rules[field] === true || rules[field](doc[field], doc)
		);
	}

	function pill(state, t = translate) {
		return state?.label
			? `<span class="dlp-sales-state dlp-sales-tone-${esc(state.tone || "muted")}">${esc(
					t(state.label)
			  )}</span>`
			: "";
	}

	function progressHTML(value, note = "", precise = false) {
		const amount = Math.min(Math.max(Number(value) || 0, 0), 100);
		const label = !precise
			? percent(value)
			: amount > 0 && amount < 0.01
			? "&lt;0.01%"
			: amount > 99.99 && amount < 100
			? "&gt;99.99%"
			: Number(amount.toFixed(2)) + "%";
		return `<span class="dlp-doc-overview-progress" style="--dlp-progress:${amount}%"></span>${label}${note ? `<small>${note}</small>` : ""}`;
	}

	// refs and metric values are HTML; callers escape text with `esc` or build it with `docLink`.
	function cardHTML(spec, t = translate) {
		const refs = (spec.refs || [])
			.filter((ref) => ref && ref[1])
			.map(([label, html]) => `<span>${esc(t(label))} <b>${html}</b></span>`)
			.join("");
		const metrics = (spec.metrics || [])
			.filter(Boolean)
			.map(
				({ label, html, tone }) =>
					`<div class="dlp-doc-overview-metric${
						tone ? ` dlp-doc-overview-${tone}` : ""
					}"><span>${esc(t(label))}</span><strong>${html}</strong></div>`
			)
			.join("");
		const links = (spec.links?.items || [])
			.map(
				(item) =>
					`<a class="dlp-doc-overview-chip" href="${esc(item.href)}">${esc(item.label)}${
						item.note ? `<small>${esc(item.note)}</small>` : ""
					}</a>`
			)
			.join("");
		const remark = String(spec.remark || "").trim();
		return (
			`<div class="dlp-doc-overview-head"><div class="dlp-doc-overview-title"><h3 title="${esc(
				spec.title
			)}">${esc(spec.title || "—")}</h3>${(spec.tags || [])
				.map((tag) => pill(tag, t))
				.join("")}</div><div class="dlp-doc-overview-refs">${refs}</div></div>` +
			`<div class="dlp-doc-overview-metrics">${metrics}</div>` +
			(links
				? `<div class="dlp-doc-overview-links"><span class="dlp-doc-overview-links-label">${esc(
						t(spec.links.label)
				  )}</span>${links}</div>`
				: "") +
			(remark
				? `<p class="dlp-doc-overview-remark"><span>${esc(t("备注"))}</span>${esc(
						remark
				  )}</p>`
				: "")
		);
	}

	const DOC_STATES = {
		"Delivery Note": {
			Draft: ["草稿", "muted"],
			"To Bill": ["待开票", "warning"],
			Completed: ["已完成", "success"],
			"Return Issued": ["已退货", "danger"],
			Cancelled: ["已取消", "danger"],
			Closed: ["已关闭", "muted"],
		},
		"Sales Invoice": {
			Draft: ["草稿", "muted"],
			Unpaid: ["未收款", "warning"],
			"Partly Paid": ["部分收款", "info"],
			Paid: ["已收款", "success"],
			Overdue: ["已逾期", "danger"],
			Return: ["退货", "danger"],
			"Credit Note Issued": ["已开红字", "muted"],
			Cancelled: ["已取消", "danger"],
			"Internal Transfer": ["内部转账", "muted"],
		},
	};
	function docState(doctype, doc) {
		const status = String(doc.status || "").replace(/ and Discounted$/, "");
		const [label, tone] = DOC_STATES[doctype]?.[status] || [doc.status, "muted"];
		return { label, tone };
	}

	function context(options = {}) {
		return {
			t: options.translate || translate,
			money: options.money || defaultMoney,
			date: options.date || defaultDate,
			today: options.today || salesStatus?.today?.(),
		};
	}
	const total = (doc) => Number(doc.rounded_total || doc.grand_total) || 0;
	const itemsRef = (doc, t) => [
		"产品",
		esc(fill(t("{0} 项 · {1} 件"), (doc.items || []).length, quantity(doc.total_qty))),
	];
	const linksRef = (label, doctype, names) => [
		label,
		names.map((name) => docLink(doctype, name)).join(" · "),
	];

	const READINESS = {
		"Pending Release": { label: "待放行", tone: "warning" },
		"Ready to Deliver": { label: "可发货", tone: "info" },
		Delivered: { label: "已发货", tone: "success" },
	};
	function deliveryNoteCard(doc, options) {
		const { t, money, date } = context(options);
		const submitted = doc.docstatus === 1,
			settlement = Boolean(doc.custom_china_settlement_mode);
		const pending = Number(doc.custom_china_pending_settlement_amount) || 0;
		return {
			title: doc.customer_name || doc.customer,
			tags: [
				doc.is_return ? { label: "退货单", tone: "danger" } : null,
				docState("Delivery Note", doc),
				READINESS[doc.custom_delivery_readiness_status] || null,
			],
			refs: [
				["出库日期", esc(doc.posting_date && date(doc.posting_date))],
				linksRef(
					"销售订单",
					"Sales Order",
					unique((doc.items || []).map((item) => item.against_sales_order))
				),
				["客户单号", esc(doc.po_no)],
				["物流单号", esc(doc.lr_no)],
				["承运商", esc(doc.transporter_name)],
				["CRM 出货单", esc(doc.custom_crm_shipment_no)],
				["MES 请求号", esc(doc.custom_mes_delivery_request_no)],
				itemsRef(doc, t),
			],
			metrics: [
				{ label: "出库金额", html: esc(money(total(doc), doc.currency)), tone: "primary" },
				{
					label: "出库仓库",
					html: esc(
						unique([
							doc.set_warehouse,
							...(doc.items || []).map((item) => item.warehouse),
						]).join(" · ") || "—"
					),
				},
				submitted ? { label: "开票进度", html: progressHTML(doc.per_billed) } : null,
				settlement
					? {
							label: "已结算",
							html: esc(money(doc.custom_china_settled_amount, doc.currency)),
					  }
					: null,
				settlement
					? {
							label: "待结算",
							html: esc(money(pending, doc.currency)),
							tone: pending > 0.005 ? "due" : "",
					  }
					: null,
			],
			remark: doc.instructions,
		};
	}

	function salesInvoiceCard(doc, options) {
		const { t, money, date, today } = context(options);
		const submitted = doc.docstatus === 1,
			outstanding = Number(doc.outstanding_amount) || 0;
		const hint =
			submitted && outstanding > 0.005 && doc.due_date && salesStatus?.dateHint
				? salesStatus.dateHint(doc.due_date, today, t)
				: null;
		const items = doc.items || [];
		return {
			title: doc.customer_name || doc.customer,
			tags: [
				doc.is_return ? { label: "退货单", tone: "danger" } : null,
				docState("Sales Invoice", doc),
			],
			refs: [
				["开票日期", esc(doc.posting_date && date(doc.posting_date))],
				linksRef("销售订单", "Sales Order", unique(items.map((item) => item.sales_order))),
				linksRef(
					"出库单",
					"Delivery Note",
					unique(items.map((item) => item.delivery_note))
				),
				["客户单号", esc(doc.po_no)],
				[
					"销售结算单",
					doc.custom_china_sales_settlement
						? docLink("China Sales Settlement", doc.custom_china_sales_settlement)
						: "",
				],
				itemsRef(doc, t),
			],
			metrics: [
				{ label: "发票金额", html: esc(money(total(doc), doc.currency)), tone: "primary" },
				submitted
					? {
							label: "已收款",
							html: esc(money(Math.max(total(doc) - outstanding, 0), doc.currency)),
					  }
					: null,
				submitted
					? {
							label: "待收款",
							html: esc(money(outstanding, doc.currency)),
							tone: outstanding > 0.005 ? "due" : "",
					  }
					: null,
				{
					label: "收款到期",
					html: `${esc(doc.due_date ? date(doc.due_date) : "—")}${
						hint
							? `<small class="dlp-sales-due dlp-sales-tone-${hint.tone}">${esc(
									hint.label
							  )}</small>`
							: ""
					}`,
				},
			],
			remark: doc.remarks && doc.remarks !== "No Remarks" ? doc.remarks : "",
		};
	}

	function paymentDirection(doc) {
		if (doc.payment_type === "Internal Transfer") return { label: "内部转账", tone: "muted" };
		const supplier = doc.party_type === "Supplier",
			receive = doc.payment_type === "Receive";
		if (supplier)
			return receive
				? { label: "供应商退款", tone: "warning" }
				: { label: "付款", tone: "warning" };
		return receive
			? { label: "收款", tone: "success" }
			: { label: "退款给客户", tone: "warning" };
	}

	function paymentEntryCard(doc, options) {
		const { money, date } = context(options);
		const receive = doc.payment_type === "Receive",
			internal = doc.payment_type === "Internal Transfer";
		const amount = receive ? doc.received_amount : doc.paid_amount;
		const currency = receive ? doc.paid_to_account_currency : doc.paid_from_account_currency;
		const partyCurrency = doc.party_account_currency || currency;
		const unallocated = Number(doc.unallocated_amount) || 0;
		const references = (doc.references || []).filter(
			(row) => row.reference_doctype && row.reference_name
		);
		const state =
			[
				{ label: "草稿", tone: "muted" },
				{ label: "已提交", tone: "success" },
				{ label: "已取消", tone: "danger" },
			][doc.docstatus] || null;
		return {
			title: internal
				? `${doc.paid_from || "—"} → ${doc.paid_to || "—"}`
				: doc.party_name || doc.party,
			tags: [paymentDirection(doc), state],
			refs: [
				["记账日期", esc(doc.posting_date && date(doc.posting_date))],
				["支付方式", esc(doc.mode_of_payment)],
				["业务单号", esc(doc.reference_no)],
				["业务日期", esc(doc.reference_date && date(doc.reference_date))],
				["凭证字号", esc(doc.custom_china_voucher_number)],
			],
			metrics: [
				{
					label: receive ? "收款金额" : "付款金额",
					html: esc(money(amount, currency)),
					tone: "primary",
				},
				{
					label: internal ? "转出账户" : receive ? "收款账户" : "付款账户",
					html: esc((receive ? doc.paid_to : doc.paid_from) || "—"),
				},
				internal
					? { label: "转入账户", html: esc(doc.paid_to || "—") }
					: {
							label: "已核销",
							html: esc(money(doc.total_allocated_amount, partyCurrency)),
					  },
				internal
					? null
					: {
							label: "未核销",
							html: esc(money(unallocated, partyCurrency)),
							tone: doc.docstatus === 1 && unallocated > 0.005 ? "due" : "",
					  },
			],
			links: {
				label: "核销单据",
				items: references.map((row) => ({
					label: row.reference_name,
					note: money(row.allocated_amount, partyCurrency),
					href: route(row.reference_doctype) + encodeURIComponent(row.reference_name),
				})),
			},
		};
	}

	const CONFIGS = {
		"Delivery Note": {
			label: "出库概览",
			card: deliveryNoteCard,
			noise: Object.fromEntries(
				[
					"custom_crm_event_id",
					"custom_crm_source_organization",
					"custom_crm_batch_no",
					"custom_crm_historical_replay",
					"custom_crm_source_fingerprint",
					"custom_crm_stock_supplement",
					"custom_crm_valuation_policy",
					"custom_crm_repost_ids",
					"custom_crm_shipment_no",
					"custom_mes_delivery_request_no",
				].map((field) => [field, true])
			),
			watch: [
				"customer_name",
				"posting_date",
				"grand_total",
				"rounded_total",
				"lr_no",
				"transporter_name",
				"instructions",
				"set_warehouse",
			],
		},
		"Sales Invoice": {
			label: "发票概览",
			card: salesInvoiceCard,
			watch: [
				"customer_name",
				"posting_date",
				"due_date",
				"grand_total",
				"rounded_total",
				"po_no",
			],
		},
		"Payment Entry": {
			label: "收付款概览",
			card: paymentEntryCard,
			watch: [
				"party",
				"party_name",
				"payment_type",
				"paid_amount",
				"received_amount",
				"paid_from",
				"paid_to",
				"mode_of_payment",
				"reference_no",
				"reference_date",
				"unallocated_amount",
				"total_allocated_amount",
			],
		},
		// The procurement business view already summarizes these; only the native form behind "查看原单" is tidied.
		"Purchase Order": {
			noise: Object.fromEntries(
				[
					"custom_overseas_cost_payload_json",
					"custom_overseas_cost_result_hash",
					"custom_overseas_business_key",
					"custom_overseas_cost_version",
					"custom_latingo_source_fingerprint",
					"custom_latingo_source_instance_id",
				].map((field) => [field, true])
			),
		},
		"Purchase Receipt": {},
		"Purchase Invoice": {},
	};

	const controlsOf = (frm) =>
		Object.values(frm.fields_dict || {}).map((control) => ({
			fieldname: control.df?.fieldname,
			fieldtype: control.df?.fieldtype,
			status: control.disp_status,
		}));
	function noiseFor(config, doc, controls) {
		return new Set([
			...ruleNoiseFields(doc, config.noise),
			...settledNoiseFields(doc, controls, config.keepWhenZero || KEEP_WHEN_ZERO),
		]);
	}

	function hideNoise(frm, noise, keepSections = []) {
		for (const [fieldname, control] of Object.entries(frm.fields_dict || {}))
			control.$wrapper?.toggleClass?.("dlp-doc-noise", noise.has(fieldname));
		// Frappe only collapses sections whose controls it hid itself.
		for (const section of frm.layout?.sections || []) {
			const wrapper = section.wrapper;
			if (!wrapper?.find || keepSections.some((name) => wrapper.hasClass(name))) continue;
			wrapper.toggleClass(
				"dlp-doc-noise-section",
				!wrapper.find(".frappe-control:not(.hide-control):not(.dlp-doc-noise)").length
			);
		}
	}

	function mountCard(frm, html, label) {
		const page = frm.layout?.page;
		if (!page?.length) return null;
		let card = page.children(".dlp-doc-overview");
		if (html == null || frm.doc.__islocal || frm.doctype_layout) {
			card.remove();
			return null;
		}
		if (!card.length)
			card = root
				.$(
					'<section class="dlp-doc-overview"><div class="dlp-doc-overview-body"></div></section>'
				)
				.attr("aria-label", translate(label))
				.prependTo(page);
		card.children(".dlp-doc-overview-body").html(html);
		return card;
	}

	function render(frm) {
		const config = CONFIGS[frm.doctype];
		if (!config) return;
		root.$(frm.wrapper).addClass("dlp-dense-form");
		if (config.card) mountCard(frm, cardHTML(config.card(frm.doc)), config.label);
		hideNoise(frm, noiseFor(config, frm.doc, controlsOf(frm)), config.keepSections);
		config.afterRender?.(frm);
	}

	function register(scope, doctype, config) {
		CONFIGS[doctype] = config;
		const handlers = { refresh: render, after_save: render };
		for (const field of config.watch || []) handlers[field] = render;
		scope.frappe.ui.form.on(doctype, handlers);
	}

	function install(scope) {
		for (const doctype of Object.keys(CONFIGS)) register(scope, doctype, CONFIGS[doctype]);
	}

	return {
		esc,
		fill,
		quantity,
		percent,
		docLink,
		pill,
		progressHTML,
		cardHTML,
		docState,
		paymentDirection,
		deliveryNoteCard,
		salesInvoiceCard,
		paymentEntryCard,
		settledNoiseFields,
		ruleNoiseFields,
		noiseFor,
		controlsOf,
		hideNoise,
		mountCard,
		render,
		register,
		install,
		CONFIGS,
		KEEP_WHEN_ZERO,
	};
});
