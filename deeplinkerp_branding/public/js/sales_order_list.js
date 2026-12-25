(function (root, factory) {
	const load = (name, file) =>
		root[name] || (typeof require === "function" ? require(file) : null);
	const api = factory(
		root,
		load("DeepLinkERPCompactList", "./compact_list.js"),
		load("DeepLinkERPSalesStatus", "./sales_order_status.js")
	);
	if (typeof module === "object" && module.exports) module.exports = api;
	root.DeepLinkERPSalesWorkspace = api;
	if (root.frappe?.listview_settings) api.install(root);
})(typeof globalThis !== "undefined" ? globalThis : this, function (root, engine, salesStatus) {
	"use strict";
	const API = "deeplinkerp_branding.services.compact_sales_service.";
	const labelFor = salesStatus.worklistLabel || ((text) => root.__?.(text) || text);
	const {
		financialGroups,
		financialLabels,
		financialGroup,
		financialLabel,
		statusLabels,
		orderStatusLabels,
	} = salesStatus;
	const COLUMNS = [
		["name", "CRM / ERP 订单号", 229],
		["customer_name", "客户", 165],
		["custom_process_status", "财务审核状态", 145],
		["dlp_product", "产品", 170],
		["dlp_producer", "生产公司", 140],
		["dlp_quantity", "数量", 105],
		["grand_total", "ERP 订单金额", 145],
		["delivery_date", "预计交付日期", 150],
		["transaction_date", "订单日期", 105],
		["title", "ERP 标题", 170],
		["contact_display", "联系人", 160],
		["contact_email", "联系人邮箱", 200],
		["contact_mobile", "联系电话", 140],
		["customer", "ERP 客户编码", 150],
		["dlp_sales_person", "业务负责人", 155],
		["custom_odt", "ODT", 130],
		["custom_remark", "销售备注", 230],
		["company", "公司", 180],
		["currency", "币种", 70],
		["status", "交付状态", 145],
		["advance_paid", "ERP 预付款汇总", 150],
		["owner", "ERP 创建人", 190],
		["creation", "创建时间", 165],
		["modified_by", "ERP 更新人", 190],
		["modified", "更新时间", 165],
		["per_delivered", "已交付", 85],
		["per_billed", "已开票", 85],
		["project", "项目", 130],
		["dlp_dispatched_at", labelFor("出库时间"), 168],
		["dlp_business_state", "业务状态", 151],
		["dlp_receipts", "关联收款记录", 290],
		["dlp_sync", "财务确认 / 同步", 200],
		["dlp_last_confirmation", "最近确认人 / 时间", 235],
		["dlp_actions", "操作", 110],
	].map(([fieldname, label, width]) => ({ fieldname, label, width }));
	const presets = {
		main: [
			"name",
			"customer_name",
			"dlp_product",
			"dlp_producer",
			"delivery_date",
			"dlp_dispatched_at",
			"grand_total",
			"dlp_business_state",
			"dlp_actions",
		],
		middle: [
			"name",
			"title",
			"contact_display",
			"dlp_sales_person",
			"customer",
			"transaction_date",
			"delivery_date",
			"custom_remark",
			"dlp_actions",
		],
		tail: [
			"name",
			"custom_odt",
			"status",
			"per_delivered",
			"owner",
			"creation",
			"modified_by",
			"modified",
			"dlp_actions",
		],
		finance: [
			"name",
			"customer_name",
			"advance_paid",
			"custom_process_status",
			"grand_total",
			"dlp_receipts",
			"dlp_last_confirmation",
			"dlp_actions",
		],
	};
	const itemColumns = [
		["idx", "序号"],
		["item_code", "品目编码"],
		["item_name", "品项名"],
		["custom_specifications", "颜色"],
		["qty", "数量"],
		["uom", "单位"],
		["rate", "单价"],
		["amount", "金额"],
		["custom_item_tax_amount", "IVA 增值税"],
		["delivery_date", "交付日期"],
		["custom_product", "产品系列"],
		["warehouse", "仓库"],
	];
	const primaryItemFields = new Set([
		"idx",
		"item_code",
		"item_name",
		"custom_specifications",
		"qty",
		"uom",
		"rate",
		"amount",
	]);
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])
		);
	const t = (value, args = []) =>
		String((root.__ || ((text) => text))(value)).replace(
			/\{(\d+)\}/g,
			(_, i) => args[i] ?? ""
		);
	const money = (value, currency) =>
		value === undefined || value === null
			? "—"
			: `${Number(value).toLocaleString(undefined, {
					minimumFractionDigits: 2,
					maximumFractionDigits: 2,
			  })} ${esc(currency || "")}`;
	const prepayment = (header) =>
		header.party_account_currency &&
		header.advance_paid !== "" &&
		Number.isFinite(Number(header.advance_paid))
			? money(header.advance_paid, header.party_account_currency)
			: "—";
	const call = async (method, args) =>
		(await root.frappe.call({ method: API + method, args })).message;
	function itemTable(detail, full = true) {
		const permitted = new Set(detail.item_fields || []),
			currency = detail.header.currency;
		const columns = itemColumns.filter(([field]) => permitted.has(field));
		if (!columns.length) return `<p>${esc(t("无权查看产品明细"))}</p>`;
		return engine.detailTable({
			columns,
			items: detail.items,
			escape: esc,
			translate: t,
			wrapperClass: "dlp-sales-items-scroll",
			tableClass: `dlp-sales-items ${full ? "" : "dlp-sales-items-overview"}`,
			textFields: ["item_name", "custom_specifications", "warehouse"],
			textClass: "dlp-sales-item-text",
			columnClass: (field) =>
				[
					primaryItemFields.has(field) ? "" : "dlp-sales-extra-item",
					["idx", "qty", "rate", "custom_item_tax_amount", "amount"].includes(field)
						? "dlp-sales-item-number"
						: "",
				]
					.filter(Boolean)
					.join(" "),
			format: (field, item) =>
				["rate", "custom_item_tax_amount", "amount"].includes(field)
					? money(item[field], currency)
					: field === "qty"
					? esc(item[field] ?? "—")
					: undefined,
		});
	}
	const inlineItemFields = [
		"idx",
		"item_code",
		"item_name",
		"custom_specifications",
		"qty",
		"rate",
		"amount",
		"custom_item_tax_amount",
		"delivery_date",
	];
	const itemLabels = Object.fromEntries(itemColumns);
	const quantity = (value) =>
		Number(value).toLocaleString(undefined, { maximumFractionDigits: 3 });
	// Optional columns appear only when they carry information beyond the order header.
	function inlineItemTable(detail) {
		const permitted = new Set(detail.item_fields || []),
			items = detail.items || [],
			header = detail.header || {},
			currency = header.currency;
		const informative = {
			custom_item_tax_amount: items.some((item) => Number(item.custom_item_tax_amount)),
			delivery_date: items.some(
				(item) => item.delivery_date && item.delivery_date !== header.delivery_date
			),
		};
		const fields = inlineItemFields.filter(
			(field) => permitted.has(field) && informative[field] !== false
		);
		if (!fields.length) return `<p>${esc(t("无权查看产品明细"))}</p>`;
		const units = new Set(items.map((item) => item.uom).filter(Boolean));
		const numeric = new Set(["idx", "qty", "rate", "amount", "custom_item_tax_amount"]);
		const cell = (field, item) => {
			if (["rate", "amount", "custom_item_tax_amount"].includes(field))
				return money(item[field], currency);
			if (field === "qty")
				return item.qty == null
					? "—"
					: `${esc(quantity(item.qty))}${
							permitted.has("uom") && item.uom
								? ` <span class="dlp-sales-uom">${esc(item.uom)}</span>`
								: ""
					  }`;
			if (["item_name", "custom_specifications"].includes(field))
				return `<span class="dlp-sales-item-text">${esc(item[field] ?? "—")}</span>`;
			return esc(item[field] ?? "—");
		};
		const total = (field) => items.reduce((sum, item) => sum + (Number(item[field]) || 0), 0);
		const labelAt = fields.findIndex((field) => !numeric.has(field));
		const footer = fields
			.map((field, index) => {
				if (field === "qty")
					return `<td class="dlp-sales-item-number">${esc(quantity(total("qty")))}${
						permitted.has("uom") && units.size === 1
							? ` <span class="dlp-sales-uom">${esc([...units][0])}</span>`
							: ""
					}</td>`;
				if (["amount", "custom_item_tax_amount"].includes(field))
					return `<td class="dlp-sales-item-number">${money(
						total(field),
						currency
					)}</td>`;
				return `<td>${
					index === labelAt ? esc(t("合计 · {0} 项", [items.length])) : ""
				}</td>`;
			})
			.join("");
		return `<div class="dlp-sales-items-scroll"><table class="table dlp-sales-items dlp-sales-items-inline"><thead><tr>${fields
			.map(
				(field) =>
					`<th data-fieldname="${field}"${
						numeric.has(field) ? ' class="dlp-sales-item-number"' : ""
					}>${esc(t(itemLabels[field] || field))}</th>`
			)
			.join(
				""
			)}</tr></thead><tbody>${items.map((item) => `<tr>${fields.map((field) => `<td data-fieldname="${field}" title="${esc(item[field] ?? "")}"${numeric.has(field) ? ' class="dlp-sales-item-number"' : ""}>${cell(field, item)}</td>`).join("")}</tr>`).join("")}</tbody>${items.length > 1 ? `<tfoot><tr>${footer}</tr></tfoot>` : ""}</table></div>`;
	}
	function detailsHTML(detail) {
		const header = { ...detail.header };
		const progress = salesStatus.progressText?.(header);
		if (progress) header.dlp_progress = progress;
		const fields = [
			["custom_crm_order_no", "CRM 订单号"],
			["name", "ERP 订单号"],
			["customer_name", "客户"],
			["customer", "ERP 客户编码"],
			["title", "ERP 标题"],
			["contact_display", "联系人"],
			["contact_email", "联系人邮箱"],
			["contact_mobile", "联系电话"],
			["transaction_date", "订单日期"],
			["delivery_date", "预计交付日期"],
			["dlp_progress", labelFor("履约进度")],
			["dlp_dispatched_at", labelFor(header.dlp_backfilled ? "补录时间" : "出库时间")],
			["dlp_dispatch_source", labelFor("出库来源")],
			["company", "公司"],
			["custom_process_status", "ERP 业务状态"],
			["grand_total", "ERP 订单金额"],
			["advance_paid", "ERP 预付款汇总"],
			["custom_odt", "ODT"],
			["custom_remark", "销售备注"],
			["owner", "ERP 创建人"],
			["creation", "创建时间"],
			["modified_by", "ERP 更新人"],
			["modified", "更新时间"],
		].filter(([field]) => Object.hasOwn(header, field));
		const addIcon = root.frappe?.utils?.icon?.("add", "sm") || "";
		const paymentButton = detail.can_create_payment_entry
			? `<button type="button" class="btn btn-primary btn-sm dlp-sales-payment-new">${addIcon}${esc(
					t("新增收款")
			  )}</button>`
			: "";
		return `<div class="dlp-sales-detail-layout"><section><h4>${esc(
			t("订单基本信息")
		)}</h4><dl>${fields.map(([field, label]) => `<dt>${esc(t(label))}</dt><dd data-sales-field="${esc(field)}">${field === "custom_process_status" ? esc(t(salesStatus.businessState(header).label)) : field === "advance_paid" ? prepayment(header) : field === "grand_total" ? money(header[field], header.currency) : esc(header[field] || "—")}</dd>`).join("")}</dl>${Object.hasOwn(header, "advance_paid") ? `<p class="text-muted">${esc(t("预付款为 ERP 订单汇总；草稿收款不代表已到账，未录入的收款请向财务核对。"))}</p>` : ""}<p class="text-muted">${esc(t("显示 ERP 已同步字段；负责人来自销售团队，创建人是 ERP 账户。"))}</p><a class="btn btn-default btn-sm" href="/desk/sales-order/${encodeURIComponent(header.name)}">${esc(t(detail.can_edit ? "打开原生订单编辑" : "打开原生订单"))}</a></section><section><div class="dlp-sales-detail-heading"><h4>${esc(t("订单产品明细"))}</h4><button class="btn btn-default btn-sm dlp-sales-all-items" aria-expanded="false">${esc(t("显示全部明细字段"))}</button></div>${itemTable(detail, false)}<div class="dlp-sales-receipts"><div class="dlp-sales-detail-heading"><h4>${esc(t("收款与预付"))}</h4>${paymentButton}</div><div class="dlp-sales-receipts-body" role="status">${esc(t("正在读取关联收款记录…"))}</div><p class="dlp-sales-receipt-notice text-success" role="status"></p><div class="dlp-sales-receipt-editor" hidden></div>${header.grand_total === 0 ? `<p class="text-warning">${esc(t("订单金额为 0，请先核实销售价格后再分配预付款。"))}</p>` : ""}</div><h4>${esc(t("订单附件"))}</h4>${
			(detail.attachments || [])
				.filter((file) => /^\/(private\/)?files\//.test(file.file_url))
				.map(
					(file) =>
						`<p><a target="_blank" rel="noopener" href="${esc(file.file_url)}">${esc(
							file.file_name
						)}</a></p>`
				)
				.join("") || `<p class="text-muted">${esc(t("没有可见附件"))}</p>`
		}<p class="text-muted">${esc(t("预计交付日期沿用 ERP 交期；CRM 未同步的源字段不作推断。"))}</p></section></div>`;
	}
	function receiptsHTML(review, actions = {}) {
		if (!Array.isArray(review?.receipts))
			return esc(t("收款记录不可用，请打开原生订单核对。"));
		const records = review.receipts
			.map(
				(payment) =>
					`<div class="dlp-sales-receipt"><a href="/desk/payment-entry/${esc(
						encodeURIComponent(payment.name)
					)}">${esc(payment.name)}</a><span>${esc(
						t(
							payment.docstatus === 1
								? "已提交"
								: payment.docstatus === 2
								? "已取消"
								: "草稿"
						)
					)} · ${esc(payment.posting_date || "")}</span><strong>${money(
						payment.allocated_amount,
						payment.currency
					)}</strong>${
						payment.docstatus === 0 && actions[payment.name]?.can_submit
							? `<button type="button" class="btn btn-primary btn-xs dlp-sales-receipt-submit" data-name="${esc(
									payment.name
							  )}">${esc(t("提交收款"))}</button>`
							: ""
					}${
						payment.docstatus === 0
							? `<button type="button" class="btn btn-default btn-xs dlp-sales-receipt-edit" data-name="${esc(
									payment.name
							  )}">${esc(t("继续编辑草稿"))}</button>`
							: ""
					}</div>`
			)
			.join("");
		const warning = review.association_error
			? "收款与订单关联异常，请财务核对。"
			: review.receipts_complete === false
			? "部分收款记录不可见，请财务核对。"
			: "";
		return (
			(records || `<p class="text-muted">${esc(t("暂无关联收款记录"))}</p>`) +
			(warning ? `<p class="text-warning">${esc(t(warning))}</p>` : "")
		);
	}
	const receiptReads = new WeakMap();
	async function loadDetailReceipts(dialog, name) {
		const generation = (receiptReads.get(dialog) || 0) + 1;
		receiptReads.set(dialog, generation);
		const body = dialog.$wrapper.find(".dlp-sales-receipts-body");
		try {
			const [response, actions] = await Promise.all([
				root.frappe.call({
					method: "crm_integration.crm_integration.finance_release.get_finance_release_review",
					args: { sales_orders: [name] },
				}),
				root.frappe
					.call({
						method: "deeplinkerp_branding.services.sales_receipt_service.get_receipt_actions",
						args: { sales_order: name },
						silent: true,
					})
					.then((result) => result.message)
					.catch(() => ({})),
			]);
			if (receiptReads.get(dialog) === generation)
				body.html(receiptsHTML(response.message?.orders?.[0], actions || {}));
		} catch (_) {
			if (receiptReads.get(dialog) === generation)
				body.text(t("收款记录读取失败，请打开原生订单核对。"));
		}
	}
	async function openSalesOrderPaymentEntry(dialog, name, button) {
		button.prop("disabled", true);
		try {
			const response = await root.frappe.call({
				method: API + "make_sales_order_payment_entry",
				args: { sales_order: name },
			});
			const [payment] = root.frappe.model.sync(response.message);
			if (!payment) throw new Error(t("Missing mapped payment entry"));
			dialog.hide();
			root.frappe.set_route("Form", payment.doctype, payment.name);
		} catch (_) {
			dialog.$wrapper
				.find(".dlp-sales-receipts-body")
				.text(t("无法新建收款，请检查订单状态和收款权限。"));
			button.prop("disabled", false);
		}
	}
	function systemHold(doc) {
		return (
			doc.docstatus === 1 &&
			doc.status === "On Hold" &&
			Number(doc.custom_delegated_fulfilment) === 1 &&
			[0, "0", false].includes(doc.custom_factory_residual)
		);
	}
	function renderValue(field, doc, formatters) {
		const tr = formatters.translate || t;
		if (field === "advance_paid") return prepayment(doc);
		if (field === "name") return esc(doc.custom_crm_order_no || doc.name);
		if (field === "dlp_dispatched_at")
			return doc.dlp_dispatched_at
				? `<time title="${esc(doc.dlp_dispatch_source)} · ${esc(doc.dlp_dispatched_at)}">${
						doc.dlp_backfilled
							? esc(labelFor("补录")) + " " + esc(doc.dlp_dispatched_at.slice(0, 10))
							: esc(doc.dlp_dispatched_at)
				  }</time>`
				: "—";
		if (field === "dlp_business_state") {
			const { label, tone } = salesStatus.businessState(doc);
			const progress = salesStatus.progressText?.(doc);
			const title = progress ? ` title="${esc(progress)}"` : "";
			return (
				`<span class="dlp-sales-state dlp-sales-tone-${tone}"${title}>${esc(
					tr(label)
				)}</span>` + (root.DLPSalesReview?.summary(doc.dlp_review_notice) || "")
			);
		}
		if (field === "delivery_date") {
			const hint = salesStatus.deliveryHint(doc, undefined, tr);
			if (!hint) return undefined;
			const date = formatters.date ? formatters.date(doc.delivery_date) : doc.delivery_date;
			return `${esc(date)}<small class="dlp-sales-due dlp-sales-tone-${
				hint.tone
			}" title="${esc(hint.label)}">${esc(hint.short)}</small>`;
		}
		if (field === "custom_process_status") {
			if (doc.status === "On Hold" && !systemHold(doc))
				return (
					`<span class="dlp-sales-state dlp-sales-tone-warning">${esc(
						tr("已暂停")
					)}</span>` + (root.DLPSalesReview?.summary(doc.dlp_review_notice) || "")
				);
			return (
				`<span class="dlp-sales-state dlp-sales-financial-${
					financialGroup(doc[field]) || "unknown"
				}">${esc(tr(financialLabel(doc[field])))}</span>` +
				(root.DLPSalesReview?.summary(doc.dlp_review_notice) || "")
			);
		}
		if (field === "status")
			return `<span class="dlp-sales-state">${esc(
				tr(orderStatusLabels[doc[field]] || doc[field] || "—")
			)}</span>`;
		if (field === "dlp_producer") return esc(doc.dlp_producers?.join(" / ") || "—");
		if (field === "dlp_product")
			return (
				esc(doc.dlp_product || "—") +
				(doc.dlp_item_count > 1
					? `<small> · ${doc.dlp_item_count} ${esc(tr("项"))}</small>`
					: "")
			);
		if (field === "dlp_quantity")
			return doc.dlp_quantity == null ? "—" : esc(doc.dlp_quantity);
		if (field === "dlp_actions")
			return `<button type="button" class="btn btn-default btn-xs dlp-sales-detail" data-name="${esc(
				doc.name
			)}">${esc(tr("收款与预付"))}</button>`;
		if (field === "dlp_receipts") {
			const finance = doc.dlp_finance;
			if (!finance) return esc(tr("正在核验收款记录…"));
			if (finance.receipts_read_failed) return esc(tr("收款记录读取失败，请刷新重试。"));
			if (!Array.isArray(finance.receipts))
				return esc(tr("收款记录暂不可用，请打开原生订单核对。"));
			const records = finance.receipts
				.map(
					(payment) =>
						`${esc(payment.name)} · ${esc(
							tr(
								payment.docstatus === 1
									? "已提交"
									: payment.docstatus === 2
									? "已取消"
									: "草稿"
							)
						)}<br>${money(payment.allocated_amount, payment.currency)}`
				)
				.join("<br>");
			const warning = finance.association_error
				? "收款与订单关联异常，请联系财务核对。"
				: finance.receipts_complete === false
				? "部分收款记录受权限限制，请联系财务核对。"
				: "";
			return (
				records +
					(warning
						? `${records ? "<br>" : ""}<small class="text-warning">${esc(
								tr(warning)
						  )}</small>`
						: "") || esc(tr("未找到可见的关联收款记录"))
			);
		}
		if (field === "dlp_sync") {
			const finance = doc.dlp_finance;
			if (!finance) return esc(tr("正在核验订单…"));
			if (finance.can_release === true && finance.sync_error?.code === "ZERO_ORDER_TOTAL")
				return esc(tr("待人工确认允许生产"));
			return esc(
				tr(
					(finance.reason_code === "ZERO_ORDER_TOTAL" && finance.reason) ||
						syncWarning(doc) ||
						"—"
				)
			);
		}
		if (field === "dlp_last_confirmation") {
			const audit = doc.dlp_finance?.last_confirmation,
				warning = syncWarning(doc);
			return `${audit ? `${esc(audit.user)}<br>${esc(audit.creation)}` : "—"}${
				warning ? `<br><small class="text-warning">${esc(tr(warning))}</small>` : ""
			}`;
		}
	}
	function syncWarning(doc) {
		if (
			(doc.dlp_finance?.process_status || doc.custom_process_status) ===
			"Deposit Confirmation Processing"
		)
			return "CRM/MES 同步中";
		if (doc.dlp_finance?.sync_error?.message) return doc.dlp_finance.sync_error.message;
		return doc.dlp_finance?.sync_status === "Failed" ||
			doc.dlp_finance?.last_confirmation?.status === "Failed"
			? "CRM/MES 同步失败"
			: "";
	}
	function scopeFor(worklist) {
		const pending = new Set(worklist.pending);
		const groups = { complete: [], pending: [], archived: [], inactive: [] };
		for (const [name, row] of Object.entries(worklist.dispatch)) {
			if (["test", "historical"].includes(row.dlp_review) && !pending.has(name)) {
				groups[row.dlp_review === "test" ? "archived" : "complete"].push(name);
				groups.inactive.push(name);
				continue;
			}
			if (row.dlp_posted_shipment !== "full") continue;
			if (row.dlp_settlement === "complete") groups.complete.push(name);
			if (row.dlp_settlement === "pending") groups.pending.push(name);
			if (row.dlp_settlement !== "unknown") groups.inactive.push(name);
		}
		return { pending, groups, dispatch: worklist.dispatch };
	}
	function updateScope(controller, worklist) {
		const scope = (controller.salesScope = worklist ? scopeFor(worklist) : null);
		const badge = controller.$salesViewbar?.find(".dlp-sales-badge");
		badge?.text(scope?.pending.size || "");
		const notices = {
			pending: "待付款表示系统尚无足额结清记录。",
			archived: "测试单仅从进行中移出，不影响库存和原始凭证。",
		};
		const notice = !scope
			? "出库进度暂时无法核对，请刷新重试。"
			: notices[controller.salesView];
		if (controller.salesView !== "finance" || !scope)
			controller.$salesNotice?.text(notice ? labelFor(notice) : "");
	}
	function transformQuery(args, controller) {
		const { salesScope: scope, salesView: view } = controller;
		if (view === "active") {
			args.filters.push(
				["Sales Order", "docstatus", "!=", 2],
				["Sales Order", "status", "not in", ["Closed", "Cancelled", "Completed"]]
			);
			if (scope?.groups.inactive.length)
				args.filters.push(["Sales Order", "name", "not in", scope.groups.inactive]);
		} else if (["pending", "complete", "archived"].includes(view)) {
			args.filters.push(["Sales Order", "name", "in", scope?.groups[view] || []]);
		} else if (view === "finance" && controller.salesScope !== undefined) {
			args.filters.push(["Sales Order", "name", "in", [...(scope?.pending || [])]]);
		}
		if (
			controller.salesView === "finance" &&
			["approved", "rejected"].includes(controller.quick.financial_status) &&
			controller.allowed.has("custom_process_status")
		)
			switchView(controller, "all");
		if (controller.salesView === "mine" && controller.allowed.has("owner"))
			args.filters.push(["Sales Order", "owner", "=", root.frappe.session.user]);
		if (controller.allowed.has("custom_factory_parent"))
			args.filters.push(["Sales Order", "custom_factory_parent", "is", "not set"]);
		else if (
			controller.list?.meta?.fields?.some(
				(field) => field.fieldname === "custom_factory_parent"
			)
		)
			args.filters.push(["Sales Order", "name", "in", []]);
		if (controller.salesView === "finance") {
			if (!controller.allowed.has("custom_process_status")) {
				args.filters.push(["Sales Order", "name", "in", []]);
				controller.$salesNotice?.text(t("无权查看财务审核状态，请联系管理员。"));
			} else {
				args.filters.push(
					["Sales Order", "custom_process_status", "in", financialGroups.pending],
					["Sales Order", "docstatus", "=", 1]
				);
				args.filters.push([
					"Sales Order",
					"status",
					"not in",
					["Closed", "Cancelled", "Stopped"],
				]);
			}
		}
		if (
			controller.quick.financial_status &&
			financialGroups[controller.quick.financial_status]
		) {
			args.filters.push(
				controller.allowed.has("custom_process_status")
					? [
							"Sales Order",
							"custom_process_status",
							"in",
							financialGroups[controller.quick.financial_status],
					  ]
					: ["Sales Order", "name", "in", []]
			);
		}
		if (controller.quick.product)
			args.filters.push([
				"Sales Order",
				"name",
				"in",
				controller.productScope?.code === controller.quick.product
					? controller.productScope.names
					: [],
			]);
		return args;
	}
	function switchView(controller, view) {
		const wasFinance = controller.salesView === "finance";
		controller.salesView = view;
		if (wasFinance !== (view === "finance")) {
			controller.useColumnScope?.(
				view === "finance" ? "finance" : null,
				view === "finance" ? presets.finance : presets.main
			);
			controller.list.$frappe_list?.toggleClass("dlp-sales-finance", view === "finance");
			syncPreset(controller);
		}
		controller.$salesViewbar?.find("[data-sales-view]").attr("aria-pressed", "false");
		controller.$salesViewbar?.find(`[data-sales-view="${view}"]`).attr("aria-pressed", "true");
		controller.list.clear_checked_items?.();
		controller.salesExpanded?.clear();
		invalidateReleaseSelection(controller);
		controller.setPage?.(0);
		controller.$salesNotice?.text(
			view === "finance" ? t("收款记录未录入不代表未收款；定金由财务按线下约定判断。") : ""
		);
	}
	function invalidateExpandedDetails(controller) {
		engine.invalidateExpandedDetails(controller.salesExpanded, controller.list.data);
	}
	async function onRows(controller) {
		if (!salesListActive(controller)) return;
		invalidateExpandedDetails(controller);
		const names = controller.list.data.map((row) => row.name),
			generation = controller.requestId;
		try {
			const details = await call("get_sales_display_details", { sales_orders: names });
			if (generation !== controller.requestId || !salesListActive(controller)) return;
			controller.list.data.forEach((row) =>
				Object.assign(
					row,
					details[row.name] || {},
					controller.salesScope?.dispatch[row.name] || {}
				)
			);
			if (
				controller.salesView === "finance" ||
				controller.preferences?.columns.some((field) =>
					["dlp_receipts", "dlp_sync", "dlp_last_confirmation"].includes(field)
				)
			) {
				const finance = [];
				for (let start = 0; start < names.length; start += 100) {
					const response = await root.frappe.call({
						method: "crm_integration.crm_integration.finance_release.get_finance_release_review",
						args: { sales_orders: names.slice(start, start + 100) },
					});
					if (generation !== controller.requestId || !salesListActive(controller))
						return;
					finance.push(...response.message.orders);
				}
				controller.list.data.forEach((row) => {
					row.dlp_finance = finance.find((item) => item.name === row.name);
				});
			}
			controller.list.render_list();
			controller.list.set_rows_as_checked?.();
			controller.list.on_row_checked?.();
		} catch (_) {
			if (generation !== controller.requestId || !salesListActive(controller)) return;
			controller.list.data.forEach((row) => {
				row.dlp_finance = { receipts_read_failed: true };
			});
			controller.list.render_list?.();
			controller.list.set_rows_as_checked?.();
			controller.$salesNotice?.text(t("补充信息读取失败；请刷新重试或打开原生订单核对。"));
		}
	}
	function migratePreferences(value, allowed) {
		if (
			Array.isArray(value?.columns) &&
			(value.version || 0) < 6 &&
			allowed.has("dlp_producer") &&
			value.columns.includes("dlp_product") &&
			!value.columns.includes("dlp_producer")
		) {
			const columns = [...value.columns];
			columns.splice(columns.indexOf("dlp_product") + 1, 0, "dlp_producer");
			value = { ...value, columns };
		}
		if (
			value?.version === 4 &&
			Array.isArray(value.columns) &&
			value.columns.join("|") ===
				presets.finance.filter((field) => allowed.has(field)).join("|")
		)
			return { ...value, columns: presets.main };
		if (
			value?.version < 7 &&
			allowed.has("dlp_dispatched_at") &&
			value.columns?.includes("delivery_date") &&
			!value.columns.includes("dlp_dispatched_at")
		) {
			const columns = [...value.columns];
			columns.splice(columns.indexOf("delivery_date") + 1, 0, "dlp_dispatched_at");
			value = { ...value, columns };
		}
		if (!Array.isArray(value?.columns) || value.version >= 4) return value;
		const columns =
			value.version === 3
				? [...value.columns]
				: value.columns.filter((field) => field !== "status");
		if (
			value.version !== 3 &&
			allowed.has("custom_process_status") &&
			!columns.includes("custom_process_status")
		)
			columns.splice(
				Math.max(columns.indexOf("customer_name") + 1, 1),
				0,
				"custom_process_status"
			);
		if (
			allowed.has("advance_paid") &&
			allowed.has("party_account_currency") &&
			!columns.includes("advance_paid")
		) {
			const anchor = columns.includes("customer_name") ? "customer_name" : "name";
			columns.splice(Math.max(columns.indexOf(anchor) + 1, 1), 0, "advance_paid");
		}
		return { ...value, columns };
	}
	function syncPreset(controller) {
		if (!controller.$salesPreset?.val) return;
		const selected = controller.preferences.columns.join("|");
		const allowed = controller.displayAllowed || controller.allowed;
		const match = Object.entries(presets).find(
			([, fields]) => fields.filter((f) => allowed.has(f)).join("|") === selected
		);
		controller.$salesPreset.val(match?.[0] || "custom");
	}
	function onColumnsChange(controller) {
		syncPreset(controller);
		if (
			!salesListActive(controller) ||
			!controller.preferences.columns.some((field) =>
				["dlp_receipts", "dlp_sync", "dlp_last_confirmation"].includes(field)
			) ||
			!controller.list.data.some((row) => !row.dlp_finance)
		)
			return;
		const key = JSON.stringify([
			controller.requestId,
			controller.list.data.map((row) => [row.name, row.modified]),
		]);
		if (controller.salesColumnRead?.key === key) return controller.salesColumnRead.promise;
		const read = { key, promise: null };
		read.promise = onRows(controller).finally(() => {
			if (controller.salesColumnRead === read) controller.salesColumnRead = null;
		});
		controller.salesColumnRead = read;
		return read.promise;
	}
	function salesListActive(controller) {
		const route = controller.root.frappe.get_route?.() || [];
		return (
			controller.salesRouteActive !== false &&
			route[0] === "List" &&
			route[1] === "Sales Order" &&
			(!route[2] || route[2] === "List")
		);
	}
	function releaseSelectionKey(controller) {
		return JSON.stringify([
			controller.requestId,
			(controller.list.get_checked_items?.() || []).map((row) =>
				typeof row === "string"
					? row
					: [row.name, row.modified, row.status, row.custom_process_status]
			),
		]);
	}
	function invalidateReleaseSelection(controller, label = t("正在刷新订单，请稍候…")) {
		controller.salesReleaseKey = null;
		controller.salesReleaseVersion = (controller.salesReleaseVersion || 0) + 1;
		controller.salesReleaseNames = [];
		controller.salesRejectName = null;
		controller.$salesViewbar?.find(".dlp-sales-selected").text(label);
		controller.$salesViewbar
			?.find(".dlp-sales-release")
			.text(t("允许生产（{0}单）", [0]))
			.prop("disabled", true);
		controller.$salesViewbar?.find(".dlp-sales-reject").prop("disabled", true);
	}
	function releaseSelectionCurrent(controller, version, key = controller.salesReleaseKey) {
		return (
			salesListActive(controller) &&
			controller.salesReleaseVersion === version &&
			key === controller.salesReleaseKey &&
			key === releaseSelectionKey(controller)
		);
	}
	function updateReleaseSelection(controller, force = false) {
		if (!controller?.$salesViewbar) return Promise.resolve();
		if (controller.allowed && !controller.allowed.has("custom_process_status")) {
			invalidateReleaseSelection(controller, t("无权查看财务审核状态，请联系管理员。"));
			return Promise.resolve();
		}
		if (!salesListActive(controller)) {
			invalidateReleaseSelection(controller, t("未选择订单"));
			return Promise.resolve();
		}
		const selected = controller.list.get_checked_items?.() || [];
		const held = new Set(
			controller.list.data.filter((row) => row.status === "On Hold").map((row) => row.name)
		);
		const names = [
			...new Set(
				selected
					.filter((row) => row.status !== "On Hold")
					.map((row) => (typeof row === "string" ? row : row.name))
					.filter((name) => name && !held.has(name))
			),
		];
		if (
			controller.productPending ||
			(controller.quick?.product &&
				(!controller.productScope ||
					controller.productScope.code !== controller.quick.product ||
					names.some((name) => !controller.productScope.names.includes(name))))
		) {
			invalidateReleaseSelection(controller);
			return Promise.resolve();
		}
		const key = releaseSelectionKey(controller);
		if (!force && controller.salesReleaseKey === key)
			return controller.salesReleasePromise || Promise.resolve();
		controller.salesReleaseKey = key;
		const version = (controller.salesReleaseVersion =
			(controller.salesReleaseVersion || 0) + 1);
		controller.salesReleaseNames = [];
		controller.salesRejectName = null;
		const bar = controller.$salesViewbar;
		const paint = (label, eligible = [], rejectName = null) => {
			controller.salesReleaseNames = eligible;
			controller.salesRejectName = rejectName;
			bar.find(".dlp-sales-selected").text(label);
			bar.find(".dlp-sales-release")
				.text(t("允许生产（{0}单）", [eligible.length]))
				.prop("disabled", !eligible.length || Boolean(controller.salesRejectBusy));
			bar.find(".dlp-sales-reject").prop(
				"disabled",
				!rejectName || Boolean(controller.salesRejectBusy)
			);
		};
		paint(
			!names.length
				? t("未选择订单")
				: names.length > 100
				? t("已选择：{0}；每次最多核验 100 单", [names.length])
				: t("已选择：{0}；正在核验…", [names.length])
		);
		if (!names.length || names.length > 100) return Promise.resolve();
		const current = () => releaseSelectionCurrent(controller, version, key);
		const promise = (async () => {
			try {
				const response = await controller.root.frappe.call({
					method: "crm_integration.crm_integration.finance_release.get_finance_release_review",
					args: { sales_orders: names },
				});
				if (!current()) return;
				const rows = response.message?.orders || [];
				const permitted = new Set(
					rows.filter((row) => row.can_release === true).map((row) => row.name)
				);
				const eligible = names.filter((name) => permitted.has(name));
				const single =
					names.length === 1 ? rows.find((row) => row.name === names[0]) : null;
				const rejectName = single?.can_reject === true ? names[0] : null;
				const summary = t("已选择：{0} · 可放行：{1} · 不可放行：{2}", [
					names.length,
					eligible.length,
					names.length - eligible.length,
				]);
				const blocked = single && !single.can_release;
				if (blocked && single.reason_code === "ORDER_TOTAL_READ_REQUIRED")
					return paint(summary + " · " + t("无权查看订单金额"), eligible, rejectName);
				if (blocked && single.reason && !single.reject_reason)
					return paint(summary + " · " + t(single.reason), eligible, rejectName);
				const rejectionReason = single && !rejectName && single.reject_reason;
				paint(
					rejectionReason
						? `${summary} · ${t("不可驳回：{0}", [rejectionReason])}`
						: summary,
					eligible,
					rejectName
				);
			} catch (_) {
				if (current()) paint(t("财务操作资格核验失败，请重新选择或刷新后重试。"));
			}
		})();
		controller.salesReleasePromise = promise;
		return promise;
	}
	async function rejectSelectedOrder(controller) {
		if (controller.salesRejectBusy) return;
		const pending = updateReleaseSelection(controller, true),
			version = controller.salesReleaseVersion;
		await pending;
		if (!releaseSelectionCurrent(controller, version)) return;
		const name = controller.salesRejectName;
		if (!name) return;
		root.frappe.confirm(`${esc(t("确认驳回此销售订单？"))} ${esc(name)}`, async () => {
			if (
				!releaseSelectionCurrent(controller, version) ||
				controller.salesRejectName !== name ||
				controller.salesRejectBusy
			)
				return;
			controller.salesRejectBusy = true;
			controller.$salesViewbar.find(".dlp-sales-reject").prop("disabled", true);
			try {
				const response = await root.frappe.call({
					method: "crm_integration.crm_integration.sales_order.reject_sales_order",
					args: { sales_order_name: name },
					freeze: true,
					freeze_message: t("正在驳回销售订单..."),
				});
				if (response.message?.status !== "success")
					throw new Error("Reject was not confirmed");
				controller.list.clear_checked_items?.();
			} catch (_) {
				root.frappe.msgprint(t("驳回未完成，请核对 ERP 订单和 CRM 状态后重试。"));
			} finally {
				controller.salesRejectBusy = false;
				invalidateReleaseSelection(controller);
				controller.refresh();
			}
		});
	}
	function mountControls(controller) {
		controller.salesView = "active";
		controller.salesExpanded = new Map();
		const bulkAction = controller.list.call_for_selected_items;
		if (bulkAction)
			controller.list.call_for_selected_items = function (method, ...args) {
				// Finance checkboxes approve production; they must not close or reopen the selected orders.
				if (
					controller.salesView === "finance" &&
					method ===
						"erpnext.selling.doctype.sales_order.sales_order.close_or_unclose_sales_orders"
				)
					return root.frappe.msgprint(t("请打开销售订单处理关闭或重开。"));
				return bulkAction.call(this, method, ...args);
			};
		const refresh = controller.list.refresh;
		const exportCurrent = controller.exportCurrent;
		controller.exportCurrent = async function (...args) {
			const request = controller.productRequest,
				filters = JSON.stringify(controller.quick);
			if (controller.worklistPending) await controller.worklistPending;
			if (controller.productPending) await controller.productPending;
			if (
				request !== controller.productRequest ||
				filters !== JSON.stringify(controller.quick)
			)
				throw new Error(t("筛选已改变，请重新导出。"));
			if (
				controller.quick.product &&
				controller.productScope?.code !== controller.quick.product
			)
				throw new Error(t("筛选更新失败，请重试。"));
			return exportCurrent.apply(this, args);
		};
		controller.list.refresh = async function (...args) {
			const code = controller.quick.product;
			const token = (controller.productRequest = Symbol());
			let worklist;
			try {
				worklist = await (controller.worklistPending = call("get_sales_worklist", {}));
			} catch (_) {
				worklist = null;
			}
			if (token !== controller.productRequest) return;
			controller.worklistPending = null;
			updateScope(controller, worklist);
			this.last_args = null;
			const hadProduct = controller.productPending || controller.productScope;
			controller.productPending = null;
			controller.productScope = null;
			if (code || hadProduct) {
				controller.list.clear_checked_items?.();
				invalidateReleaseSelection(controller);
			}
			if (code) {
				try {
					const names = await (controller.productPending = call("orders_with_product", {
						item_code: code,
					}));
					if (token !== controller.productRequest || code !== controller.quick.product)
						return;
					controller.productScope = { code, names };
				} catch (error) {
					if (token !== controller.productRequest) return;
					await refresh.apply(this, args);
					throw error;
				} finally {
					if (token === controller.productRequest) controller.productPending = null;
				}
			}
			return refresh.apply(this, args);
		};
		if (!root.$ || !controller.$toolbar) return;
		dismissAutomaticOnboarding(controller);
		const views = [
			["active", "进行中"],
			["finance", "待我处理"],
			["pending", "已出库待付款"],
			["complete", "已完成"],
			["all", "全部订单"],
			["mine", "我的订单"],
			["archived", "测试归档"],
		];
		const bar = root
			.$(
				`<div class="dlp-sales-viewbar"><div class="dlp-sales-tabs">${views
					.map(
						([value, label]) =>
							`<button class="btn btn-default btn-sm" type="button" data-sales-view="${value}" aria-pressed="${
								value === controller.salesView
							}">${esc(labelFor(label))}${
								value === "finance" ? '<span class="dlp-sales-badge"></span>' : ""
							}</button>`
					)
					.join(
						""
					)}</div><div class="dlp-sales-release-action"><span class="dlp-sales-selected" role="status">${esc(
					t("未选择订单")
				)}</span><button type="button" class="btn btn-primary dlp-sales-release" disabled>${esc(
					t("允许生产（{0}单）", [0])
				)}</button><button type="button" class="btn btn-default dlp-sales-reject" disabled>${esc(
					t("驳回")
				)}</button></div></div>`
			)
			.prependTo(controller.$toolbar);
		controller.$salesViewbar = bar;
		root.frappe.require?.("/assets/deeplinkerp_branding/js/sales_review.js")?.then(() => {
			root.DLPSalesReview?.inbox(controller);
			if (salesListActive(controller) && controller.list.data?.length)
				controller.list.render_list();
		});
		if (root.frappe.get_route?.()[3] === "finance-review") switchView(controller, "finance");
		controller.$salesNotice = root
			.$('<p class="dlp-sales-notice text-muted" role="status"></p>')
			.insertAfter(controller.$toolbar);
		const updateSelection = () => updateReleaseSelection(controller);
		controller.updateSalesSelection = updateSelection;
		bar.find(".dlp-sales-release").on("click", async () => {
			const pending = updateReleaseSelection(controller, true),
				version = controller.salesReleaseVersion;
			await pending;
			if (!releaseSelectionCurrent(controller, version)) return;
			const names = [...controller.salesReleaseNames];
			if (!names.length) return;
			if (!root.CRMFinanceRelease)
				await root.frappe.require("/assets/crm_integration/js/finance_release.js");
			if (!releaseSelectionCurrent(controller, version)) return;
			root.CRMFinanceRelease.open(names, () => {
				controller.list.clear_checked_items?.();
				updateSelection();
				controller.refresh();
			});
		});
		bar.find(".dlp-sales-reject").on("click", () => rejectSelectedOrder(controller));
		bar.find("[data-sales-view]").on("click", async (event) => {
			switchView(controller, event.currentTarget.dataset.salesView);
			if (controller.salesView === "finance" && controller.clearQuickFilters)
				return controller.clearQuickFilters();
			controller.refresh();
		});
		const select = root
			.$(
				`<select class="form-control input-xs dlp-sales-preset" aria-label="${esc(
					t("字段分组")
				)}">${[
					["main", "主要字段"],
					["middle", "订单资料"],
					["tail", "来源与进度"],
					["finance", "收款与预付"],
				]
					.map(([value, label]) => `<option value="${value}">${esc(t(label))}</option>`)
					.join("")}<option value="custom" disabled>${esc(
					t("列设置")
				)}</option></select>`
			)
			.appendTo(controller.$toolbar);
		controller.$salesPreset = select;
		syncPreset(controller);
		select.on("change", (event) => controller.setColumns(presets[event.target.value]));
		controller.list.$result?.on(
			"click.dlpSalesDetails",
			".dlp-sales-detail,.dlp-sales-expand",
			async (event) => {
				event.preventDefault();
				event.stopPropagation();
				const button = root.$(event.currentTarget),
					name = button.attr("data-name");
				if (button.hasClass("dlp-sales-expand") && controller.salesExpanded.has(name)) {
					controller.salesExpanded.delete(name);
					controller.list.render_list();
					controller.list.set_rows_as_checked?.();
					return;
				}
				button.prop("disabled", true);
				try {
					const detail = await call("get_sales_order_details", { sales_order: name });
					if (button.hasClass("dlp-sales-expand")) {
						controller.salesExpanded.set(name, detail);
						controller.list.render_list();
						controller.list.set_rows_as_checked?.();
					} else {
						const dialog = new root.frappe.ui.Dialog({
							title: t("{0} · {1}", [t("订单详情"), name]),
							size: "extra-large",
							fields: [
								{
									fieldname: "details",
									fieldtype: "HTML",
									options: detailsHTML(detail),
								},
							],
						});
						dialog.$wrapper.addClass("dlp-sales-detail-dialog");
						dialog.show();
						dialog.$wrapper.find(".dlp-sales-all-items").on("click", (e) => {
							const expanded =
								e.currentTarget.getAttribute("aria-expanded") !== "true";
							e.currentTarget.setAttribute("aria-expanded", String(expanded));
							e.currentTarget.textContent = t(
								expanded ? "收起额外字段" : "显示全部明细字段"
							);
							dialog.$wrapper
								.find(".dlp-sales-items")
								.toggleClass("dlp-sales-items-overview", !expanded);
						});
						loadDetailReceipts(dialog, name);
						let receiptEditor;
						const openReceipt = async (payment, submit = false) => {
							if (!root.DeepLinkERPSalesReceipts)
								await root.frappe.require(
									"/assets/deeplinkerp_branding/js/sales_receipt_form.js"
								);
							receiptEditor ||= root.DeepLinkERPSalesReceipts.mount({
								dialog,
								salesOrder: name,
								onSaved: async (doc) => {
									await loadDetailReceipts(dialog, name);
									if (doc.docstatus === 1) {
										const latest = await call("get_sales_order_details", {
											sales_order: name,
										});
										dialog.$wrapper
											.find('[data-sales-field="advance_paid"]')
											.html(prepayment(latest.header));
									}
									await controller.refresh();
								},
								openAdvanced: async (paymentName) => {
									if (paymentName) {
										dialog.hide();
										root.frappe.set_route(
											"Form",
											"Payment Entry",
											paymentName
										);
									} else
										await openSalesOrderPaymentEntry(
											dialog,
											name,
											dialog.$wrapper.find(".dlp-sales-payment-new")
										);
								},
							});
							if ((await receiptEditor.open(payment)) && submit)
								await receiptEditor.submit();
						};
						dialog.$wrapper
							.find(".dlp-sales-payment-new")
							.on("click", () => openReceipt());
						dialog.$wrapper.on(
							"click.dlpSalesReceiptEdit",
							".dlp-sales-receipt-edit",
							(event) => openReceipt(event.currentTarget.dataset.name)
						);
						dialog.$wrapper.on(
							"click.dlpSalesReceiptSubmit",
							".dlp-sales-receipt-submit",
							(event) => openReceipt(event.currentTarget.dataset.name, true)
						);
					}
				} finally {
					button.prop("disabled", false);
				}
			}
		);
		mountScrollTop(controller, true);
		mountHorizontalScroll(controller, true);
	}
	function mountHorizontalScroll(controller, active) {
		if (!controller) return;
		if (!active) return controller.stopSalesHorizontalScroll?.();
		if (controller.updateSalesHorizontalScroll)
			return controller.updateSalesHorizontalScroll();
		const host = controller.root,
			viewport = controller.list.$result?.parent?.(".result-container")?.[0];
		if (
			!viewport?.getBoundingClientRect ||
			!viewport.querySelectorAll ||
			!host.document?.createElement ||
			!host.addEventListener
		)
			return;
		const scroller = controller.list.page.wrapper?.[0]?.closest?.(".main-section");
		let bar = controller.salesHorizontalScroll;
		if (!bar) {
			bar = controller.salesHorizontalScroll = host.document.createElement("div");
			bar.className = "dlp-sales-horizontal-scroll";
			bar.hidden = true;
			bar.setAttribute("tabindex", "0");
			bar.setAttribute("role", "region");
			bar.setAttribute("aria-label", t("横向滚动订单表格"));
			const spacer = host.document.createElement("div");
			spacer.setAttribute("aria-hidden", "true");
			bar.appendChild(spacer);
			host.document.body.appendChild(bar);
		}
		let target,
			frame,
			observed = [];
		const fromTarget = () => {
			if (bar.scrollLeft !== target.scrollLeft) bar.scrollLeft = target.scrollLeft;
		};
		const fromBar = () => {
			if (target && target.scrollLeft !== bar.scrollLeft) target.scrollLeft = bar.scrollLeft;
		};
		const schedule = () => {
			if (frame === undefined)
				frame = host.requestAnimationFrame
					? host.requestAnimationFrame(measure)
					: (measure(), undefined);
		};
		const observer = host.ResizeObserver ? new host.ResizeObserver(schedule) : null;
		function measure() {
			frame = undefined;
			const rect = viewport.getBoundingClientRect(),
				pageRect = scroller?.getBoundingClientRect();
			const left = Math.max(0, rect.left + (viewport.clientLeft || 0)),
				right = Math.min(host.innerWidth, left + viewport.clientWidth);
			const top = Math.max(0, rect.top, pageRect?.top || 0),
				bottom = Math.min(
					host.innerHeight,
					rect.bottom,
					pageRect?.bottom ?? host.innerHeight
				);
			const details = [...viewport.querySelectorAll(".dlp-sales-items-scroll")];
			let selected = viewport,
				greatestArea = 0;
			for (const detail of details) {
				const box = detail.getBoundingClientRect();
				const area =
					Math.max(0, Math.min(right, box.right) - Math.max(left, box.left)) *
					Math.max(0, Math.min(bottom, box.bottom) - Math.max(top, box.top));
				if (area > greatestArea) {
					selected = detail;
					greatestArea = area;
				}
			}
			if (target !== selected) {
				target?.removeEventListener("scroll", fromTarget);
				target = selected;
				target.addEventListener("scroll", fromTarget, { passive: true });
			}
			const width = Math.max(0, right - left),
				overflow = Math.max(0, target.scrollWidth - target.clientWidth);
			bar.style.left = `${left}px`;
			bar.style.width = `${width}px`;
			bar.firstElementChild.style.width = `${width + overflow}px`;
			bar.hidden =
				!salesListActive(controller) ||
				host.document.body.classList?.contains("modal-open") ||
				width <= 0 ||
				overflow <= 0;
			bar.scrollLeft = target.scrollLeft;
			const nodes = [
				...new Set(
					[
						viewport,
						scroller,
						viewport.firstElementChild,
						...details,
						...details.map((detail) => detail.firstElementChild),
					].filter(Boolean)
				),
			];
			if (
				observer &&
				(nodes.length !== observed.length ||
					nodes.some((node, index) => node !== observed[index]))
			) {
				observer.disconnect();
				nodes.forEach((node) => observer.observe(node));
				observed = nodes;
			}
		}
		const modalObserver = host.MutationObserver ? new host.MutationObserver(schedule) : null;
		modalObserver?.observe(host.document.body, {
			attributes: true,
			attributeFilter: ["class"],
		});
		bar.addEventListener("scroll", fromBar, { passive: true });
		host.addEventListener("scroll", schedule, { passive: true, capture: true });
		host.addEventListener("resize", schedule);
		scroller?.addEventListener("scroll", schedule, { passive: true });
		controller.updateSalesHorizontalScroll = schedule;
		controller.stopSalesHorizontalScroll = () => {
			bar.hidden = true;
			target?.removeEventListener("scroll", fromTarget);
			bar.removeEventListener("scroll", fromBar);
			host.removeEventListener("scroll", schedule, true);
			host.removeEventListener("resize", schedule);
			scroller?.removeEventListener("scroll", schedule);
			observer?.disconnect();
			modalObserver?.disconnect();
			if (frame !== undefined) host.cancelAnimationFrame?.(frame);
			controller.updateSalesHorizontalScroll = null;
			controller.stopSalesHorizontalScroll = null;
		};
		schedule();
	}
	function mountScrollTop(controller, active) {
		if (!controller) return;
		if (!active) return controller.stopSalesScrollTop?.();
		if (controller.updateSalesScrollTop) return controller.updateSalesScrollTop();
		const host = controller.root,
			scroller = controller.list.page.wrapper?.[0]?.closest?.(".main-section");
		if (!host.document?.createElement) return;
		const scrollOwner = () =>
			scroller && scroller.scrollHeight > scroller.clientHeight
				? scroller
				: host.document.scrollingElement || host.document.documentElement;
		let button = controller.salesScrollTopButton;
		if (!button) {
			button = controller.salesScrollTopButton = host.document.createElement("button");
			button.type = "button";
			button.className = "btn btn-default dlp-sales-scroll-top";
			button.textContent = t("回到顶部");
			button.setAttribute("aria-label", t("回到顶部"));
			host.document.body.appendChild(button);
			button.addEventListener("click", () => {
				if (!salesListActive(controller)) return;
				scrollOwner()?.scrollTo({
					top: 0,
					behavior: host.matchMedia?.("(prefers-reduced-motion: reduce)").matches
						? "auto"
						: "smooth",
				});
			});
		}
		const update = () => {
			button.hidden = !salesListActive(controller) || (scrollOwner()?.scrollTop || 0) <= 300;
		};
		controller.updateSalesScrollTop = update;
		controller.stopSalesScrollTop = () => {
			button.hidden = true;
			scroller?.removeEventListener("scroll", update);
			host.removeEventListener("scroll", update);
			controller.updateSalesScrollTop = null;
			controller.stopSalesScrollTop = null;
		};
		scroller?.addEventListener("scroll", update, { passive: true });
		host.addEventListener("scroll", update, { passive: true });
		update();
	}
	function dismissAutomaticOnboarding(controller) {
		return grid.dismissAutomaticOnboarding(controller, root);
	}
	const grid = engine.create({
		doctype: "Sales Order",
		controllerKey: "dlpSalesOrderGrid",
		routeClass: "dlp-sales-order-grid-active",
		columns: COLUMNS,
		freezeUntil: "name",
		hideSequence: true,
		selectionTrack: "var(--dlp-sales-selection, 0px)",
		selectionEnabled: (controller) => controller.salesView === "finance",
		nativeRowSelectable: (doc) => doc.status !== "On Hold",
		defaultColumns: presets.main,
		preferenceVersion: 7,
		migratePreferences,
		keepColumnHeader: true,
		onSelectionChange: updateReleaseSelection,
		purchaseChrome: true,
		mainFilterFields: ["search"],
		computedFields: [
			"dlp_dispatched_at",
			"dlp_producer",
			"dlp_product",
			"dlp_quantity",
			"dlp_sales_person",
			"dlp_receipts",
			"dlp_sync",
			"dlp_last_confirmation",
			"dlp_business_state",
			"dlp_actions",
		],
		extraFields: [
			"customer",
			"custom_crm_order_no",
			"party_account_currency",
			"custom_delegated_fulfilment",
			"custom_factory_residual",
		],
		numbers: ["grand_total", "advance_paid", "per_delivered", "per_billed"],
		dates: ["transaction_date", "delivery_date"],
		moneySummary: true,
		quickFields: ["company", "customer"],
		searchFields: ["name", "custom_crm_order_no", "customer_name", "custom_odt"],
		optionLabels: {
			financial_status: financialLabels,
			custom_process_status: statusLabels,
			status: orderStatusLabels,
		},
		controls: [
			{ fieldname: "search", fieldtype: "Data", label: t("订单号 / 客户 / ODT") },
			{ fieldname: "customer", fieldtype: "Link", options: "Customer", label: t("客户") },
			{
				fieldname: "financial_status",
				permission_field: "custom_process_status",
				fieldtype: "Select",
				label: t("财务审核状态"),
				emptyLabel: t("全部审核状态"),
				options: "\npending\napproved\nrejected",
			},
			{
				fieldname: "from_date",
				permission_field: "transaction_date",
				fieldtype: "Date",
				label: t("开始日期"),
			},
			{
				fieldname: "to_date",
				permission_field: "transaction_date",
				fieldtype: "Date",
				label: t("结束日期"),
			},
			{
				fieldname: "product",
				permission_field: "items",
				fieldtype: "Link",
				options: "Item",
				label: t("品目编码"),
			},
			{ fieldname: "company", fieldtype: "Link", options: "Company", label: t("公司") },
		],
		exportOptions: (args) => ({
			columnTransforms: Object.fromEntries(
				args.fields.flatMap((field, index) =>
					field === "custom_process_status"
						? [
								[
									index + 2,
									{
										header: t("财务审核状态"),
										value: (value) => t(financialLabel(value)),
									},
								],
						  ]
						: []
				)
			),
		}),
		searchConflictMessage: "现有 OR 筛选已保留；清除后可使用订单 / 客户搜索。",
		transformQuery,
		onRows,
		onColumnsChange,
		mountControls,
		renderValue,
		onRequestStart: invalidateReleaseSelection,
		onRouteChange: (controller, active) => {
			if (controller) controller.salesRouteActive = active;
			mountScrollTop(controller, active);
			mountHorizontalScroll(controller, active);
			if (!active && controller) {
				invalidateReleaseSelection(controller, t("未选择订单"));
				controller.stopInitialOnboarding?.();
			} else controller?.updateSalesSelection?.();
		},
		renderLink: (controller, doc, value) => {
			const pending = controller.salesScope?.pending.has(doc.name);
			const marker = pending
				? `<span class="dlp-sales-flag" title="${esc(labelFor("待我处理"))}"><i></i>${esc(
						labelFor("待处理")
				  )}</span>`
				: "";
			const open = controller.salesExpanded?.has(doc.name) || false;
			return `<button class="dlp-sales-expand" type="button" data-name="${esc(
				doc.name
			)}" aria-expanded="${open}" aria-label="${esc(
				t(open ? "收起产品明细" : "展开产品明细")
			)}">${open ? "⌄" : "›"}</button><a class="dlp-sales-name" href="${esc(
				controller.list.get_form_link(doc)
			)}" data-name="${esc(doc.name)}">${value}</a>${marker}`;
		},

		rowExtra: (controller, doc) => {
			const detail = controller.salesExpanded?.get(doc.name);
			if (!detail) return "";
			const progress = salesStatus.progressText?.(detail.header || doc) || "";
			const heading = [t("订单产品明细"), progress].filter(Boolean).join(" · ");
			return `<section class="dlp-sales-expanded"><strong>${esc(
				heading
			)}</strong>${inlineItemTable(detail)}</section>`;
		},
		afterRender: (controller) => {
			controller.updateSalesSelection?.();
			mountScrollTop(controller, salesListActive(controller));
			mountHorizontalScroll(controller, salesListActive(controller));
		},
	});
	return {
		...grid,
		COLUMNS,
		presets,
		itemTable,
		inlineItemTable,
		detailsHTML,
		receiptsHTML,
		loadDetailReceipts,
		transformQuery,
		financialLabel,
		statusLabels,
		orderStatusLabels,
		updateReleaseSelection,
		rejectSelectedOrder,
		invalidateExpandedDetails,
		dismissAutomaticOnboarding,
	};
});
