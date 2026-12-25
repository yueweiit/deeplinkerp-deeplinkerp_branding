// The dispatch indicator is read-only. Never put derived status in the saved form document.
(function (root, factory) {
	const load = (name, path) =>
		root[name] || (typeof require === "function" ? require(path) : null);
	const api = factory(
		root,
		load("DeepLinkERPSalesStatus", "./sales_order_status.js"),
		load("DeepLinkERPDocOverview", "./doc_overview.js")
	);
	if (typeof module === "object" && module.exports) module.exports = api;
	root.DeepLinkERPSalesOverview = api;
	if (root.frappe?.ui?.form) api.install(root);
})(typeof globalThis !== "undefined" ? globalThis : this, function (root, salesStatus, engine) {
	"use strict";
	const { esc, fill, quantity, progressHTML } = engine;
	const translate = (text) => (typeof root.__ === "function" ? root.__(text) : text);
	const defaultMoney = (value, currency) =>
		typeof root.format_currency === "function"
			? root.format_currency(value, currency)
			: `${currency ? `${currency} ` : ""}${(Number(value) || 0).toFixed(2)}`;
	const defaultDate = (value) => root.frappe?.datetime?.str_to_user?.(value) || value;

	// CRM bookkeeping fields only carry information once the CRM has written to them.
	const NOISE = {
		custom_crm_order_id: (value) => !value,
		custom_crm_approval_round: (value) => !Number(value),
		custom_crm_revision: (value) => !Number(value),
		custom_crm_production_started: (value) => !Number(value),
		custom_crm_production_milestone: (value) => !value || value === "NOT_STARTED",
	};
	const noiseFields = (doc) => engine.ruleNoiseFields(doc, NOISE);
	const KEEP_WHEN_ZERO = engine.KEEP_WHEN_ZERO;
	const dispatch = new WeakMap();
	const settledNoiseFields = (doc, controls) =>
		engine.settledNoiseFields(doc, controls, KEEP_WHEN_ZERO);

	function overviewSpec(doc, options = {}) {
		const t = options.translate || translate,
			money = options.money || defaultMoney,
			date = options.date || defaultDate;
		const currency = doc.currency,
			total = Number(doc.rounded_total || doc.grand_total) || 0,
			received = Number(doc.advance_paid) || 0;
		const group = salesStatus.financialGroup(doc.custom_process_status);
		const hint = salesStatus.deliveryHint(doc, options.today, t);
		const submitted = doc.docstatus === 1;
		const progress = salesStatus.progressText?.(doc);
		const delivered =
			doc.dlp_posted_shipment === "full"
				? 100
				: doc.dlp_shipped_qty && doc.dlp_order_qty
				? (100 * doc.dlp_shipped_qty) / doc.dlp_order_qty
				: doc.per_delivered;
		return {
			title: doc.customer_name || doc.customer,
			tags: [
				salesStatus.businessState(doc),
				group
					? {
							label: salesStatus.financialLabel(doc.custom_process_status),
							tone: salesStatus.financialTone(doc.custom_process_status),
					  }
					: null,
			],
			refs: [
				["CRM 单号", esc(doc.custom_crm_order_no)],
				...(doc.dlp_dispatched_at
					? [
							[
								salesStatus.worklistLabel(
									doc.dlp_backfilled ? "补录时间" : "出库时间"
								),
								esc(doc.dlp_dispatched_at + " · " + doc.dlp_dispatch_source),
							],
					  ]
					: []),
				...(progress ? [[salesStatus.worklistLabel("履约进度"), esc(progress)]] : []),
				["下单", esc(doc.transaction_date && date(doc.transaction_date))],
				["客户单号", esc(doc.po_no)],
				[
					"产品",
					esc(
						fill(
							t("{0} 项 · {1} 件"),
							(doc.items || []).length,
							quantity(doc.total_qty)
						)
					),
				],
			],
			metrics: [
				{ label: "订单金额", html: esc(money(total, currency)), tone: "primary" },
				submitted || received
					? { label: "已收预付", html: esc(money(received, currency)) }
					: null,
				submitted
					? {
							label: "待收金额",
							html: esc(money(Math.max(total - received, 0), currency)),
							tone: total - received > 0.005 ? "due" : "",
					  }
					: null,
				{
					label: "交付日期",
					html: `${esc(doc.delivery_date ? date(doc.delivery_date) : "—")}${
						hint
							? `<small class="dlp-sales-due dlp-sales-tone-${hint.tone}">${esc(
									hint.label
							  )}</small>`
							: ""
					}`,
				},
				submitted
					? {
							label: "交付 / 开票",
							html: progressHTML(
								delivered,
								`${esc(t("开票"))} ${engine.percent(doc.per_billed)}`,
								true
							),
					  }
					: null,
			],
			remark: doc.custom_remark,
		};
	}

	const overviewHTML = (doc, options = {}) =>
		engine.cardHTML(overviewSpec(doc, options), options.translate || translate);

	// crm_integration re-inserts its Payment Entry link after the customer section on every refresh;
	// keep it in the overview so it does not land between the header and the items.
	function adoptPaymentLinks(frm) {
		const layout = frm.layout?.wrapper?.[0];
		const card = frm.layout?.page?.children(".dlp-doc-overview");
		if (card?.length && !card.children(".dlp-sales-payment-links").length) {
			root.$('<div class="dlp-doc-overview-links dlp-sales-payment-links" hidden></div>')
				.append(
					root
						.$('<span class="dlp-doc-overview-links-label"></span>')
						.text(translate("收付款"))
				)
				.appendTo(card);
		}
		const move = () => {
			const slot = root.$(layout).find(".dlp-sales-payment-links").first();
			if (!slot.length) return;
			const stray = root
				.$(layout)
				.find(".crm-payment-entry-link-wrapper")
				.filter((_, node) => !slot[0].contains(node));
			if (stray.length) {
				slot.find(".crm-payment-entry-link-wrapper").remove();
				slot.append(stray.last());
				stray.not(stray.last()).remove();
			}
			slot.prop("hidden", !slot.find(".crm-payment-entry-link-wrapper").length);
		};
		move();
		if (
			layout &&
			!frm.dlp_payment_links_observer &&
			typeof root.MutationObserver === "function"
		) {
			frm.dlp_payment_links_observer = new root.MutationObserver((records) => {
				if (
					records.some((record) =>
						[...record.addedNodes, ...record.removedNodes].some((node) =>
							node.classList?.contains("crm-payment-entry-link-wrapper")
						)
					)
				)
					move();
			});
			frm.dlp_payment_links_observer.observe(layout, { childList: true, subtree: true });
		}
	}

	const CONFIG = {
		label: "订单概览",
		card: (doc) => overviewSpec(dispatch.has(doc) ? { ...doc, ...dispatch.get(doc) } : doc),
		noise: NOISE,
		keepSections: ["dlp-sales-order-header", "dlp-sales-items-first"],
		afterRender: adoptPaymentLinks,
		watch: [
			"customer_name",
			"delivery_date",
			"grand_total",
			"rounded_total",
			"advance_paid",
			"custom_crm_order_no",
			"po_no",
			"custom_remark",
		],
	};

	const render = (frm) => engine.render(frm);
	const install = (scope) => {
		engine.register(scope, "Sales Order", CONFIG);
		scope.frappe.ui.form.on("Sales Order", {
			async refresh(frm) {
				scope.DLPDeskFirstLoad?.formReady(frm);
				const doc = frm.doc;
				if (doc.docstatus !== 1 || !doc.name) return;
				const request = (frm.dlp_dispatch_request = (frm.dlp_dispatch_request || 0) + 1);
				let result;
				try {
					result = await scope.frappe.call({
						method: "deeplinkerp_branding.services.compact_sales_service.get_posted_shipment",
						args: { sales_order: doc.name, with_details: 1 },
					});
				} catch (_) {
					// Optional evidence can be restricted; continue the native form refresh.
				}
				if (frm.doc !== doc || request !== frm.dlp_dispatch_request) return;
				dispatch.set(doc, result?.message || null);
				render(frm);
			},
		});
	};

	return {
		overviewSpec,
		overviewHTML,
		noiseFields,
		settledNoiseFields,
		render,
		install,
		NOISE,
		KEEP_WHEN_ZERO,
		CONFIG,
	};
});
