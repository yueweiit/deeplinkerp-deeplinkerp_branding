(function (root) {
	"use strict";
	const translateText = (text, args = []) =>
		String((globalThis.__ || ((value) => value))(text)).replace(
			/\{(\d+)\}/g,
			(_, i) => args[i] ?? ""
		);
	const native = [
		["posting_date", "入库日期", 94],
		["name", "采购入库单号", 158],
		["supplier_name", "供应商名称", 160],
		["company", "公司", 130],
		["currency", "币种", 60],
		["grand_total", "入库金额", 120],
		["status", "入库状态", 88],
	].map(([fieldname, label, width]) => ({ fieldname, label, width }));
	const columns = [
		...native,
		...[
			["materials", "入库物料", 260],
			["orders", "来源采购订单", 158],
			["quantities", "本次入库", 102],
			["per_billed", "应付进度", 120],
			["invoices", "关联采购应付", 155],
			["payment_state", "付款状态", 130],
			["settled", "已付 / 核销", 128],
			["outstanding", "未付", 128],
			["payment_action", "操作", 185],
		].map(([fieldname, label, width]) => ({ fieldname, label, width })),
	];
	const service = "deeplinkerp_branding.services.purchase_payment_service.get_receipt_list";
	const materials =
			root.DeepLinkERPMaterialList ||
			(typeof module === "object" && module.exports
				? require("./purchase_material_list.js")
				: null),
		lines = materials.store("Purchase Receipt");
	let controller;
	function receiptRows(c) {
		return c.providerScope === "orders" ? c.list.data : c.providerRows;
	}
	function rowExtra(c, doc) {
		if (!c.expandedDetails?.has(doc.name)) return "";
		const escape = (value) =>
				String(value ?? "").replace(
					/[&<>"']/g,
					(char) =>
						({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[
							char
						])
				),
			detail = c.detailCache.get(doc.name);
		const contents = detail?.error
			? escape(detail.error)
			: detail
			? materials.table("receipt", detail.lines)
			: c.detailPending.has(doc.name)
			? escape(translateText("正在读取物料明细…"))
			: escape(translateText("明细已更新，请刷新后重试。"));
		return `<div class="dlp-purchase-expanded" role="region" aria-label="${translateText(
			"入库物料明细"
		)}">${contents}</div>`;
	}
	function prefetch(c) {
		if (!c.allowed.has("items")) return;
		return lines.prefetch(c.root.frappe, receiptRows(c) || []).then((changed) => {
			if (
				changed &&
				controller === c &&
				c.root.frappe.get_route?.()?.[1] === "Purchase Receipt"
			) {
				c.list.render_list();
				c.list.set_rows_as_checked?.();
			}
		});
	}
	function request(c) {
		const args = c.originals.get_args.call(c.list);
		for (const filter of [...(args.filters || []), ...(args.or_filters || [])]) {
			if (Array.isArray(filter) && filter.length >= 4 && filter[0] !== "Purchase Receipt")
				throw new Error(
					translateText(
						"此高级关联筛选请切换“原生筛选 / 批量操作”；当前条件不会被丢弃。"
					)
				);
		}
		return {
			method: service,
			args: {
				filters: JSON.stringify(c.quick),
				native_filters: JSON.stringify(args.filters || []),
				or_filters: JSON.stringify(args.or_filters || []),
				order_by:
					c.list.sort_selector?.get_sql_string() || c.providerOrderBy || args.order_by,
				start: c.page * c.pageSize,
				page_length: c.pageSize,
			},
		};
	}
	function sortBy(c, field) {
		const selector = c.list.sort_selector;
		const [oldField, oldOrder] = (c.providerOrderBy || "").split(" ");
		const order =
			(selector?.sort_by || oldField) === field &&
			(selector?.sort_order || oldOrder) === "asc"
				? "desc"
				: "asc";
		c.setPage(0);
		if (selector) {
			selector.set_value(field, order);
			c.list.on_sort_change(field, order);
		} else {
			c.providerOrderBy = `${field} ${order}`;
			c.refresh();
		}
	}
	function showPredicates(c) {
		for (const field of ["supplier", "status"]) c.controls[field]?.$wrapper?.show();
	}
	function selectionChanged(c) {
		const names = new Set(c.list.get_checked_items?.(true) || []),
			selected = c.providerRows.filter((row) => names.has(row.name));
		c.$receiptBatch
			?.find("[data-receipt-batch] button")
			.prop(
				"disabled",
				!selected.length ||
					selected.some((row) =>
						c.root.DeepLinkERPPurchasePayments?.reversalBlocked(row.reversal)
					)
			);
		c.$receiptBatch
			?.find("[data-receipt-batch] span")
			.text(translateText("已选 {0} 张入库", [selected.length]));
	}
	function scopeChanged(c) {
		clearSelection(c);
		const native = c.providerScope === "orders";
		c.controls?.purchase_type?.$wrapper?.closest(".dlp-po-filter").toggle(!native);
		if (native && c.quick?.purchase_type) {
			delete c.quick.purchase_type;
			c.controls?.purchase_type?.set_value("");
		}
	}
	function clearSelection(c) {
		c.list.clear_checked_items?.();
		c.$receiptBatch?.find("[data-receipt-batch]").toggle(c.providerScope === "all");
		selectionChanged(c);
	}
	async function exportCurrent(c) {
		const { root } = c;
		const args = {
			...request(c).args,
			export_format: "xlsx",
			columns: JSON.stringify(
				c.preferences.columns.filter((field) => field !== "payment_action")
			),
		};
		delete args.start;
		delete args.page_length;
		if (!root.DeepLinkERPPurchaseOrderExport?.downloadWorkbook)
			await root.frappe.require("/assets/deeplinkerp_branding/js/purchase_order_export.js");
		const exporter = root.DeepLinkERPPurchaseOrderExport;
		if (!exporter) throw new Error(translateText("导出组件加载失败，请刷新重试。"));
		exporter.downloadWorkbook(
			root,
			await exporter.fetchNativeWorkbook(root, args, service),
			"采购入库明细"
		);
	}
	const priorDefault = [
		"name",
		"supplier_name",
		"posting_date",
		"status",
		"company",
		"grand_total",
		"orders",
		"payment_state",
		"payment_action",
	];
	const v5Default = [
		"name",
		"orders",
		"supplier_name",
		"posting_date",
		"quantities",
		"grand_total",
		"status",
		"per_billed",
		"invoices",
		"payment_action",
	];
	const withMaterials = (list) =>
		list.includes("materials")
			? list
			: [
					...list.slice(0, list.indexOf("supplier_name") + 1 || 1),
					"materials",
					...list.slice(list.indexOf("supplier_name") + 1 || 1),
			  ];
	const provider = {
		columns,
		defaultColumns: [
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
		],
		preferenceVersion: 6,
		migratePreferences: (value) =>
			!value?.columns?.length ||
			value.version < 4 ||
			(value.version === 4 && value.columns.join() === priorDefault.join()) ||
			(value.version < 6 && value.columns.join() === v5Default.join())
				? { ...value, columns: provider.defaultColumns }
				: value.version < 6
				? { ...value, columns: withMaterials(value.columns) }
				: value,
		virtualFields: [
			"materials",
			"orders",
			"quantities",
			"invoices",
			"payment_state",
			"settled",
			"outstanding",
			"payment_action",
		],
		freezeUntil: "supplier_name",
		sortFields: native.map((c) => c.fieldname),
		sortBy,
		formLink: (doc) => `/desk/purchase-receipt/${encodeURIComponent(doc.name)}`,
		request,
		exportCurrent,
		onQueryError: (c, error) => {
			if (!String(error.message).includes("高级关联筛选")) return false;
			c.setProviderScope("orders", false);
			c.root.frappe.show_alert?.({ message: error.message, indicator: "orange" });
			return true;
		},
		summary: (c, escape) =>
			escape(
				translateText("入库金额：{0} ｜ 余额按关联应付币种；共享整单余额不作入库合计", [
					(c.providerPayload?.totals || [])
						.map(
							(row) =>
								`${Number(row.grand_total).toLocaleString(undefined, {
									minimumFractionDigits: 2,
									maximumFractionDigits: 2,
								})} ${row.currency}`
						)
						.join(" · ") || "—",
				])
			),
		renderValue: (field, doc, format, escape) => {
			if (field === "grand_total")
				return doc.grand_total === null || doc.grand_total === undefined
					? "—"
					: `${escape(
							Number(doc.grand_total).toLocaleString(undefined, {
								minimumFractionDigits: 2,
								maximumFractionDigits: 2,
							})
					  )} ${escape(doc.currency || "")}`.trim();
			if (field === "status")
				return `${escape(
					translateText(
						doc.docstatus === 0
							? "草稿"
							: doc.docstatus === 2
							? "已取消"
							: doc.is_return
							? "退货入库"
							: "已入库"
					)
				)} ${root.DeepLinkERPPurchasePayments?.reversalHTML(doc.reversal) || ""}`;
			if (field === "materials" && !controller?.allowed.has("items")) return "—";
			if (field === "materials")
				return materials.summary("receipt", lines.get(doc), {
					key: doc.name,
					expanded: controller?.expandedDetails?.has(doc.name),
					expandable: Boolean(controller?.allowed.has("items")),
				});
			if (field === "orders")
				return (
					(doc.orders || [])
						.map(
							(name) =>
								`<a href="/desk/purchase-order/${encodeURIComponent(
									name
								)}">${escape(name)}</a>`
						)
						.join(" · ") || "—"
				);
			if (field === "invoices")
				return (
					(doc.invoices || [])
						.map((name) =>
							root.DeepLinkERPPurchaseWorkflow.link("Purchase Invoice", name)
						)
						.join(" · ") || "—"
				);
			if (field === "quantities")
				return (
					(doc.quantities || [])
						.map(({ qty, uom }) =>
							escape(
								root.DeepLinkERPPurchasePayments.formatQuantity(qty) +
									" " +
									(uom || "")
							)
						)
						.join(" · ") || "—"
				);
			if (field === "per_billed")
				return escape(translateText(root.DeepLinkERPPurchaseWorkflow.billingStatus(doc)));
			if (field === "payment_state")
				return `<span title="${escape((doc.warnings || []).join("；"))}">${escape(
					doc.settlement_state || doc.payment_state || "—"
				)}${doc.shared_payable ? translateText(" · 共享整单") : ""}</span>`;
			if (["settled", "outstanding"].includes(field))
				return (
					(doc.balances || [])
						.map(
							(b) =>
								`<span title="${
									doc.shared_payable
										? translateText("共享应付整单余额")
										: translateText("关联应付余额")
								}">${escape(
									Number(b[field]).toLocaleString(undefined, {
										minimumFractionDigits: 2,
										maximumFractionDigits: 2,
									})
								)} ${escape(b.currency)}</span>`
						)
						.join(" · ") || "—"
				);
			if (field === "payment_action") {
				if (root.DeepLinkERPPurchasePayments?.reversalBlocked(doc.reversal))
					return root.DeepLinkERPPurchasePayments.reversalHTML(doc.reversal);
				if (doc.docstatus === 0) {
					const actions = root.DeepLinkERPPurchasePayments;
					return (doc.draft_orders || []).length
						? (doc.draft_orders || [])
								.map(
									(name) =>
										actions?.nativeAction(
											"Purchase Order",
											name,
											"先处理订单草稿"
										) || ""
								)
								.join(" ")
						: actions?.nativeAction("Purchase Receipt", doc.name, "处理入库草稿") ||
								"—";
				}
				const button = (cls, label, target = "") =>
					`<button type="button" class="btn btn-xs btn-default ${cls}" data-name="${escape(
						doc.name
					)}"${target ? ` data-target="${escape(target)}"` : ""}>${escape(
						translateText(label)
					)}</button>`;
				return (
					[
						(doc.draft_invoices || [])
							.map((invoice) =>
								button(
									"dlp-receipt-invoice",
									"继续应付草稿",
									typeof invoice === "string" ? invoice : invoice.name
								)
							)
							.join(" "),
						doc.can_create_invoice
							? button("dlp-receipt-invoice", "创建采购应付")
							: "",
						doc.can_create ? button("dlp-receipt-pay", "付款 / 继续付款") : "",
					]
						.filter(Boolean)
						.join(" ") || `<span title="${escape(doc.reason || "")}">—</span>`
				);
			}
		},
		mountControls: (c) => {
			const $ = c.root.$;
			root.DeepLinkERPPurchaseWorkflow?.mountList(c, "Purchase Receipt");
			const select = $(
				`<select class="form-control input-xs" aria-label="${translateText(
					"入库视图"
				)}"><option value="all">${translateText(
					"关联付款视图"
				)}</option><option value="orders">${translateText(
					"原生筛选 / 批量操作"
				)}</option></select>`
			).appendTo($(`<label>${translateText("视图")} </label>`).appendTo(c.$advancedFilters));
			c.$providerScope = select;
			select.on("change.dlpReceipt", () => c.setProviderScope(select.val()));
			c.$receiptBatch = $(
				`<div class="dlp-purchase-selection-actions"><span data-receipt-batch class="dlp-purchase-batch-group"><span class="dlp-purchase-selected-count"></span><button type="button" class="btn btn-primary btn-sm" disabled>${translateText(
					"合并应付付款"
				)}</button></span></div>`
			).prependTo(c.$toolbar);
			if (c.root.frappe.model?.can_create?.("Purchase Receipt"))
				$(
					`<button type="button" class="btn btn-default btn-sm">${translateText(
						"按物流收货"
					)}</button>`
				)
					.prependTo(c.$receiptBatch)
					.on("click.dlpReceipt", () =>
						root.DeepLinkERPPurchaseWorkflow.openShipmentPicker()
					);
			c.$receiptBatch.find("[data-receipt-batch] button").on("click.dlpReceipt", () => {
				const names = new Set(c.list.get_checked_items?.(true) || []);
				return root.DeepLinkERPPurchasePayments.batchPay(
					"Purchase Receipt",
					c.providerRows
						.filter((row) => names.has(row.name))
						.map((row) => ({ name: row.name }))
				);
			});
			c.list.$result.on("click.dlpReceipt", "[data-provider-sort]", (e) =>
				sortBy(c, e.currentTarget.dataset.providerSort)
			);
			c.setProviderScope("all", false);
		},
		onActivate: showPredicates,
		onPayload: (c) => {
			showPredicates(c);
			selectionChanged(c);
			c.$providerNotice?.remove();
			c.$providerNotice = c.root
				.$('<p class="text-muted dlp-po-provider-notice"></p>')
				.text(
					translateText(
						"入库 → 确认应付 → 部分 / 合并付款。提交付款才计已付；高级关联筛选可切换原生视图。"
					)
				)
				.appendTo(c.$advancedFilters);
		},
	};
	const grid = root.DeepLinkERPCompactList.create({
		doctype: "Purchase Receipt",
		purchaseChrome: true,
		purchaseTypeField: "items",
		backupMigratedPreferences: true,
		preferenceVersion: 4,
		defaultColumns: [
			"name",
			"supplier_name",
			"posting_date",
			"status",
			"company",
			"grand_total",
		],
		migratePreferences: (value) =>
			value?.version === 4
				? value
				: {
						...value,
						columns: [
							"name",
							"supplier_name",
							"posting_date",
							"status",
							"company",
							"grand_total",
						],
				  },
		mainFilterFields: ["search", "company", "purchase_type", "status", "from_date", "to_date"],
		onMount: (c) => {
			controller = c;
			root.DeepLinkERPCompactList.mountRowDetails(c, {
				rows: () => receiptRows(c),
				load: (doc) => lines.load(c.root.frappe, doc),
				canExpand: () => c.allowed.has("items"),
				expandLabel: "展开物料",
				active: () => {
					const route = c.root.frappe.get_route?.() || [];
					return (
						String(route[0]).toLowerCase() === "list" &&
						route[1] === "Purchase Receipt"
					);
				},
			});
		},
		afterRender: prefetch,
		rowExtra,
		renderSequence: (c, doc, sequence) =>
			c.allowed.has("items") && !c.preferences.columns.includes("materials")
				? `<button type="button" class="dlp-purchase-expand" data-name="${grid.escapeHTML(
						doc.name
				  )}" aria-expanded="${Boolean(
						c.expandedDetails?.has(doc.name)
				  )}" aria-label="${translateText("展开 / 收起入库物料明细")}">${
						c.expandedDetails?.has(doc.name) ? "▾" : "▸"
				  }</button>`
				: sequence,
		moneyPrecision: 2,
		dismissInitialOnboarding: true,
		columns: native,
		provider,
		providerSelectable: (doc) => doc.docstatus === 1 && !doc.is_return,
		keepColumnHeader: true,
		onSelectionChange: selectionChanged,
		onPageChange: clearSelection,
		onScopeChange: scopeChanged,
		controllerKey: "dlpReceiptGrid",
		routeClass: "dlp-purchase-receipt-grid-active",
		freezeUntil: "supplier_name",
		dateField: "posting_date",
		numbers: ["grand_total", "settled", "outstanding"],
		dates: ["posting_date"],
		quickFields: ["company", "supplier", "status"],
		searchFields: ["name", "supplier_name"],
		extraFields: ["supplier", "modified"],
		controls: [
			{
				fieldname: "search",
				fieldtype: "Data",
				label: translateText("入库单号 / 供应商名称"),
			},
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: translateText("公司"),
			},
			{
				fieldname: "supplier",
				fieldtype: "Link",
				options: "Supplier",
				label: translateText("供应商"),
			},
			{ fieldname: "status", fieldtype: "Select", label: translateText("入库状态") },
			{
				fieldname: "from_date",
				fieldtype: "Date",
				label: translateText("入库开始日期"),
				permission_field: "posting_date",
			},
			{
				fieldname: "to_date",
				fieldtype: "Date",
				label: translateText("入库结束日期"),
				permission_field: "posting_date",
			},
		],
	});
	root.DeepLinkERPReceiptGrid = grid;
	grid.install(root);
})(globalThis);
