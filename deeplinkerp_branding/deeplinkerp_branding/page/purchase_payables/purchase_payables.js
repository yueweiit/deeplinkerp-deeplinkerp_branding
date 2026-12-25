(function (root) {
	"use strict";
	const translateText = (text, args = []) =>
		String((globalThis.__ || ((value) => value))(text)).replace(
			/\{(\d+)\}/g,
			(_, i) => args[i] ?? ""
		);
	const route = "purchase-payables",
		t = root.__ || ((text) => text);
	const columns = [
		["posting_date", "业务日期", 114],
		["name", "单据编号", 195],
		["bill_no", "供应商发票号", 145],
		["due_date", "到期日", 110],
		["supplier", "供应商", 160],
		["purchase_type", "采购类型", 130],
		["materials", "物料", 230],
		["company", "公司", 150],
		["grand_total", "应付原币金额", 160],
		["total", "应付金额", 150],
		["settled", "已付 / 核销", 150],
		["outstanding", "未付余额", 150],
		["status", "单据状态", 150],
		["orders", "来源采购订单", 170],
		["receipts", "关联采购入库", 170],
		["stage", "付款状态", 146],
		["order_total", "订单金额", 142],
		["advance_paid", "累计预付款", 150],
		["advance_open", "未核销预付款", 150],
	].map(([fieldname, label, width]) => ({ fieldname, label, width }));
	const esc = root.DeepLinkERPCompactList.create({
		doctype: "Purchase Invoice",
		columns,
	}).escapeHTML;
	const money = (value, currency) =>
		value == null
			? "—"
			: `${esc(
					Number(value).toLocaleString(undefined, {
						minimumFractionDigits: 2,
						maximumFractionDigits: 2,
					})
			  )} ${esc(currency || "")}`;
	const materials = root.DeepLinkERPMaterialList,
		stores = Object.fromEntries(
			["Purchase Order", "Purchase Receipt", "Purchase Invoice"].map((type) => [
				type,
				materials.store(type),
			])
		),
		link = (type, name) => root.DeepLinkERPPurchaseWorkflow.link(type, name);
	const api = (root.DeepLinkERPPurchasePayables = { controller: null });
	root.frappe.pages[route].on_page_load = (wrapper) => {
		// {% include "deeplinkerp_branding/deeplinkerp_branding/page/logistics/freight.js" %}
		const page = root.frappe.ui.make_app_page({
			parent: wrapper,
			title: t("采购应付"),
			single_column: true,
		});
		const actions = root.DeepLinkERPPurchasePayments;
		const tr = (zh, es) => (root.frappe.boot?.lang?.startsWith("es") ? es : zh);
		const tradeInfo = (row) => {
			const fields = [
				[tr("已付", "Pagado"), row.order_paid],
				[tr("申请中", "En trámite"), row.order_pending],
				[tr("可预付", "Disponible"), row.order_available],
				[tr("建议本次付", "Pago sugerido"), row.order_suggested],
			];
			return (
				`<div style="white-space:normal">${esc(row.trade_label)}</div>` +
				fields
					.filter(([, value]) => value > 0)
					.map(([label, value]) => `<div>${label} · ${money(value, row.currency)}</div>`)
					.join("")
			);
		};
		const method = "deeplinkerp_branding.services.procurement_payables.worklist";
		const selected = new Set();
		const key = (row) => JSON.stringify([row.doctype, row.name, row.action]);
		let controller,
			scope = "todo";
		const picked = (c) => c.providerRows.filter((row) => row.action && selected.has(key(row)));
		const orderOnly = new Set(["order_total", "advance_paid", "advance_open"]);
		function visibleColumn(c, field) {
			return (
				scope !== "todo" ||
				!orderOnly.has(field) ||
				!c.providerRows?.length ||
				c.providerRows.some((row) => row.doctype === "Purchase Order")
			);
		}
		function updateSelection(c) {
			const count = picked(c).length;
			const eligible = c.providerRows.filter((row) => row.action).length;
			c.list.$result
				.find("[data-pay-all]")
				.prop("checked", !!eligible && count === eligible)
				.prop("indeterminate", count > 0 && count < eligible)
				.prop("disabled", !eligible);
			c.$batch
				.prop("disabled", !count)
				.text(count ? translateText("批量办理（{0}）", [count]) : t("批量办理"));
		}
		function processGroups(rows) {
			const groups = new Map();
			for (const row of rows) {
				const group = JSON.stringify([
					row.action,
					row.company,
					row.supplier,
					row.action === "advance" ? row.advance_currency : row.currency,
					row.doctype,
				]);
				if (!groups.has(group)) groups.set(group, []);
				groups.get(group).push(row);
			}
			function open(batch) {
				const row = batch[0],
					sources = batch.map(({ name, modified }) => ({ name, modified }));
				if (row.action === "edit") return actions.openNative("Purchase Invoice", row.name);
				if (row.action === "invoice")
					return actions.batchDocumentDrawer(row.doctype, sources, "Purchase Invoice", {
						worklist: true,
					});
				return actions.batchPay(row.doctype, sources, true, batch);
			}
			const batches = [];
			for (const group of groups.values()) {
				const size = group[0].action === "edit" ? 1 : 100;
				for (let start = 0; start < group.length; start += size)
					batches.push(group.slice(start, start + size));
			}
			if (!batches.length) return;
			if (batches.length === 1) return open(batches[0]);
			const dialog = new root.frappe.ui.Dialog({
				title: t("分组办理"),
				size: "large",
				fields: [{ fieldtype: "HTML", fieldname: "groups" }],
			});
			dialog.fields_dict.groups.$wrapper
				.html(
					batches
						.map((batch, i) => {
							const row = batch[0];
							return `<section class="dlp-payable-group"><div><strong>${esc(
								t(row.stage)
							)} · ${esc(row.supplier)}</strong>
					<div>${esc(row.company)} · ${esc(
								row.action === "advance" ? row.advance_currency : row.currency
							)} · ${batch.length} ${esc(t("张"))}</div>
					<small>${batch.map((r) => esc(r.name)).join(" · ")}</small></div>
					<button type="button" class="btn btn-default btn-sm" data-group="${i}">${esc(
								t("办理")
							)}</button></section>`;
						})
						.join("")
				)
				.on("click", "[data-group]", (e) => {
					dialog.hide();
					open(batches[Number(e.currentTarget.dataset.group)]);
				});
			dialog.show();
		}
		const provider = {
			columns,
			defaultColumns: [
				"name",
				"stage",
				"supplier",
				"purchase_type",
				"outstanding",
				"total",
				"settled",
				"order_total",
				"advance_open",
				"advance_paid",
				"company",
				"orders",
				"receipts",
				"materials",
			],
			preferenceVersion: 8,
			migratePreferences: (value) => {
				const previous =
					value?.columns?.filter(
						(k) => k !== "action" && columns.some((col) => col.fieldname === k)
					) || [];
				const oldDefaults = [
					"name,stage,supplier,outstanding,total,settled,order_total,advance_open,advance_paid,company,orders,receipts,materials",
					"name,supplier,posting_date,company,total,settled,outstanding,status,action",
					"name,bill_no,supplier,receipts,orders,due_date,grand_total,outstanding,status,action",
					"name,supplier,materials,posting_date,grand_total,outstanding,status,receipts,orders,due_date,bill_no,action",
					"name,stage,supplier,order_total,advance_paid,outstanding,company,orders,receipts,materials",
				];
				if (
					!previous.length ||
					value.version < 4 ||
					oldDefaults.includes(value.columns.join())
				) {
					return { ...value, columns: provider.defaultColumns };
				}
				if (value.version < 7 && !previous.includes("stage")) {
					previous.splice(previous.indexOf("name") + 1, 0, "stage");
				}
				return { ...value, columns: previous };
			},
			freezeUntil: "name",
			sortFields: [
				"posting_date",
				"name",
				"supplier",
				"company",
				"due_date",
				"stage",
				"status",
			],
			summary: (c) =>
				(c.providerPayload?.totals || [])
					.map((row) =>
						Object.entries({
							order_total: "已提交订单金额",
							advance_paid: "累计预付款",
							advance_open: "未核销预付款",
							total: "应付金额",
							settled: "已付 / 核销",
							outstanding: "未付余额",
						})
							.filter(([k]) => row[k] != null)
							.map(([k, label]) => `${esc(t(label))} ${money(row[k], row.currency)}`)
							.join(" · ")
					)
					.join(" ｜ "),
			request: (c) => ({
				method,
				args: {
					...c.quick,
					scope,
					order_by: c.providerOrderBy,
					start: c.page * c.pageSize,
					page_length: c.pageSize,
				},
			}),
			exportCurrent: async (c) => {
				const args = {
					...provider.request(c).args,
					export_format: "xlsx",
					columns: JSON.stringify([
						"stage",
						...c.preferences.columns.filter(
							(field) =>
								field !== "action" && field !== "stage" && visibleColumn(c, field)
						),
					]),
				};
				delete args.start;
				delete args.page_length;
				if (!c.root.DeepLinkERPPurchaseOrderExport?.downloadWorkbook)
					await c.root.frappe.require(
						"/assets/deeplinkerp_branding/js/purchase_order_export.js"
					);
				const exporter = c.root.DeepLinkERPPurchaseOrderExport;
				if (!exporter) throw new Error(translateText("导出组件加载失败，请刷新。"));
				exporter.downloadWorkbook(
					c.root,
					await exporter.fetchNativeWorkbook(c.root, args, method),
					"采购应付"
				);
			},
			renderValue: (field, doc) => {
				if (field === "purchase_type") return esc(doc.purchase_type || "");
				if (field === "name")
					return (
						link(doc.doctype, doc.name) +
						(root.DeepLinkProcurementProofs?.discuss
							? ` <button type="button" class="btn btn-link btn-xs p-0" data-ap-comments="${esc(
									key(doc)
							  )}"
						aria-label="${tr("流程评论与附件", "Comentarios y archivos")}" title="${tr(
									"流程评论与附件",
									"Comentarios y archivos"
							  )}">${tr("评论", "Comentar")}</button>`
							: "") +
						(doc.trade_label
							? `<div><button class="btn btn-link btn-xs p-0" type="button" data-trade-records="${esc(
									doc.name
							  )}">${tr("付款记录与凭证", "Pagos y comprobantes")}</button></div>`
							: "")
					);
				if (field === "order_total" && doc.cashier) {
					const c = doc.cashier;
					return (
						money(doc.order_total, doc.currency) +
						`<div class="text-muted">${tr("历史定金", "Anticipo previo")} ${money(
							c.amount,
							c.currency
						)}</div>
						<div>${tr("剩余尾款", "Saldo restante")} ${money(c.remaining, c.currency)}</div>
						<small>${
							c.booked
								? tr("定金已入账", "Contabilizado")
								: tr("私户待入账", "Por contabilizar")
						}</small>`
					);
				}
				if (field === "order_total" && doc.trade_label)
					return money(doc.order_total, doc.currency) + tradeInfo(doc);
				if (field === "order_total" || ["advance_paid", "advance_open"].includes(field))
					return money(
						doc[field],
						field.startsWith("advance_") ? doc.advance_currency : doc.currency
					);
				if (field === "materials")
					return materials.summary(
						stores[doc.doctype].kind,
						stores[doc.doctype].get(doc),
						{
							key: doc.name,
							expanded: controller?.expandedDetails?.has(doc.name),
						}
					);
				if (field === "grand_total") return money(doc.grand_total, doc.invoice_currency);
				if (field === "total") return money(doc.total, doc.currency);
				if (field === "settled") return money(doc.settled, doc.currency);
				if (field === "outstanding")
					return (
						money(doc.outstanding, doc.currency) +
						(doc.payable_now != null && doc.payable_now < doc.outstanding
							? `<div>${tr("抵扣定金后", "Tras anticipo")} ${money(
									doc.payable_now,
									doc.currency
							  )}</div>`
							: "")
					);
				if (field === "status")
					return `<div>${esc(
						t(
							doc.docstatus === 0
								? "草稿"
								: doc.docstatus === 2
								? "已取消"
								: doc.is_return
								? "退货应付"
								: doc.status
						)
					)}${
						doc.shared
							? `<div class="text-warning" title="${esc(
									t("共享 / 混合应付整单")
							  )}">${esc(t("共享 / 混合"))}</div>`
							: ""
					}</div>`;
				if (field === "orders" || field === "receipts")
					return (
						(doc[field] || [])
							.map((name) =>
								link(
									field === "orders" ? "Purchase Order" : "Purchase Receipt",
									name
								)
							)
							.join(" · ") || "—"
					);
			},
			mountControls: (c) => {
				root.DeepLinkERPPurchaseWorkflow.mountList(c, "Purchase Invoice");
				c.$scope = root
					.$('<div class="dlp-payable-scopes" role="group"></div>')
					.insertAfter(c.$procurementTabs);
				for (const [value, label] of [
					["todo", "待办理"],
					["all", "全部"],
				]) {
					root.$('<button type="button" class="btn btn-sm"></button>')
						.attr("data-scope", value)
						.text(t(label))
						.appendTo(c.$scope)
						.on("click", () => {
							if (scope !== value) {
								scope = value;
								selected.clear();
								c.setPage(0);
								c.refresh();
							}
						});
				}
				c.$batch = root
					.$(
						'<button type="button" class="btn btn-default btn-sm dlp-ap-batch" disabled></button>'
					)
					.prependTo(c.$toolbar)
					.on("click.dlpPayable", () => processGroups(picked(c)));
				c.list.$result.on("click.dlpPayable", "[data-trade-records]", (event) => {
					const row = c.providerRows.find(
						(r) => r.trade_label && r.name === event.currentTarget.dataset.tradeRecords
					);
					if (row) actions.recordsRoute({ source_doctype: row.doctype, name: row.name });
				});
				c.list.$result.on("click.dlpPayable", "[data-ap-comments]", (event) => {
					const row = c.providerRows.find(
						(r) => key(r) === event.currentTarget.dataset.apComments
					);
					if (!row) return;
					const step =
						row.doctype === "Purchase Receipt"
							? "receipt"
							: row.doctype === "Purchase Invoice" && Number(row.docstatus) === 0
							? "draft"
							: "payment";
					root.DeepLinkProcurementProofs.discuss(row.doctype, row.name, step);
				});
				c.list.$result.on("click.dlpPayable", "[data-trade-advance]", (event) => {
					const row = c.providerRows.find(
						(r) =>
							(r.request_advance || r.invoice_order) &&
							r.name === event.currentTarget.dataset.tradeAdvance
					);
					if (!row) return;
					root.frappe.route_options = {
						payment_category: "supplier",
						purchase_order: row.invoice_order || row.name,
						payment_nature: row.invoice_order ? "final" : "advance",
					};
					root.frappe.set_route("operations-pay");
				});
				c.list.$result.on("click.dlpPayable", "[data-ap-action]", (event) => {
					const id = event.currentTarget.dataset.apAction;
					const row = c.providerRows.find((row) => row.action && key(row) === id);
					if (row) processGroups([row]);
				});
				c.list.$result
					.on("change.dlpPayable", "[data-pay-row]", (event) => {
						const box = event.currentTarget;
						if (box.checked) selected.add(box.dataset.payRow);
						else selected.delete(box.dataset.payRow);
						updateSelection(c);
					})
					.on("change.dlpPayable", "[data-pay-all]", (event) => {
						const check = event.currentTarget.checked;
						for (const row of c.providerRows.filter((r) => r.action)) {
							if (check) selected.add(key(row));
							else selected.delete(key(row));
						}
						c.list.$result.find("[data-pay-row]:enabled").prop("checked", check);
						updateSelection(c);
					});
			},
			onPayload: (c) => {
				const eligible = new Set(c.providerRows.filter((r) => r.action).map(key));
				for (const id of selected) if (!eligible.has(id)) selected.delete(id);
				c.$scope.find("button").each((_, btn) => {
					const value = btn.dataset.scope;
					btn.setAttribute("aria-pressed", String(value === scope));
					btn.textContent = `${t(value === "todo" ? "待办理" : "全部")} ${
						c.providerPayload.counts?.[value] ?? ""
					}`;
				});
				updateSelection(c);
			},
		};
		const grid = root.DeepLinkERPCompactList.create({
			doctype: "Purchase Invoice",
			purchaseChrome: true,
			defaultSort: "posting_date desc",
			hideSequence: true,
			visibleColumns: (c, field) => field !== "stage" && visibleColumn(c, field),
			actionColumn: {
				fieldname: "stage",
				label: "付款状态",
				width: 146,
				render: (row) => {
					const label = esc(t(row.stage));
					if (row.request_advance || row.invoice_order)
						return `<div><button type="button" class="btn btn-default btn-xs dlp-ap-row-action"
						data-trade-advance="${esc(row.name)}">${
							row.invoice_order
								? tr("申请付款", "Solicitar pago")
								: tr("申请预付款", "Pedir anticipo")
						}</button>
						${
							row.stamp_missing
								? `<div class="text-warning">${tr(
										"出款前补盖章合同",
										"Falta el contrato sellado"
								  )}</div>`
								: ""
						}</div>`;
					if (!row.action) return `<span class="dlp-ap-readonly-status">${label}</span>`;
					return `<button type="button" class="btn btn-default btn-xs dlp-ap-row-action" data-ap-action="${esc(
						key(row)
					)}">${label}</button>`;
				},
			},
			pageCheckbox: (c, doc) =>
				doc
					? `<input type="checkbox" data-pay-row="${esc(key(doc))}" aria-label="${esc(
							t("选择单据") + " " + doc.name
					  )}" ${doc.action ? "" : "disabled"} ${
							selected.has(key(doc)) ? "checked" : ""
					  }>`
					: `<input type="checkbox" data-pay-all aria-label="${esc(
							t("选择本页可办理单据")
					  )}">`,
			defaultColumns: provider.defaultColumns,
			preferenceVersion: provider.preferenceVersion,
			migratePreferences: provider.migratePreferences,
			purchaseTypeField: "items",
			mainFilterFields: ["search", "company", "purchase_type", "from_date", "to_date"],
			pageRoute: route,
			dismissInitialOnboarding: true,
			onMount: (c) => {
				controller = c;
				root.DeepLinkERPCompactList.mountRowDetails(c, {
					rows: () => c.providerRows,
					load: (doc) => stores[doc.doctype].load(c.root.frappe, doc),
					expandLabel: "展开物料",
					active: () => (c.root.frappe.get_route?.() || [])[0] === route,
				});
			},
			afterRender: (c) => {
				if (c.preferences.columns.includes("materials")) {
					Promise.all(
						Object.entries(stores).map(([type, store]) =>
							store.prefetch(
								c.root.frappe,
								c.providerRows.filter((r) => r.doctype === type)
							)
						)
					).then((changes) => {
						if (
							changes.some(Boolean) &&
							(c.root.frappe.get_route?.() || [])[0] === route
						)
							c.list.render_list();
					});
				}
				updateSelection(c);
			},
			rowExtra: (c, doc) => {
				if (!c.expandedDetails?.has(doc.name)) return "";
				const detail = c.detailCache.get(doc.name);
				const contents = detail?.error
					? esc(detail.error)
					: detail
					? materials.table(stores[doc.doctype].kind, detail.lines)
					: esc(t("正在读取物料明细…"));
				return `<div class="dlp-purchase-expanded" role="region" aria-label="${esc(
					t("应付物料明细")
				)}">${contents}</div>`;
			},
			routeClass: "dlp-purchase-payable-grid-active",
			columns,
			provider,
			renderLink: (_c, _doc, value) => value,
			emptyLabel: translateText("没有符合条件的采购记录"),
			pageFieldMap: {
				total: "grand_total",
				settled: "outstanding_amount",
				outstanding: "outstanding_amount",
				orders: "items",
				receipts: "items",
				purchase_type: "items",
				materials: "items",
				from_date: "posting_date",
				to_date: "posting_date",
			},
			dates: ["posting_date", "due_date"],
			numbers: [
				"grand_total",
				"total",
				"settled",
				"outstanding",
				"order_total",
				"advance_paid",
				"advance_open",
			],
			controls: [
				["search", "Data", null, "单据编号 / 发票号 / 供应商"],
				["company", "Link", "Company", "公司"],
				["supplier", "Link", "Supplier", "供应商"],
				["from_date", "Date", null, "业务开始日期"],
				["to_date", "Date", null, "业务结束日期"],
			].map(([fieldname, fieldtype, options, label]) => ({
				fieldname,
				fieldtype,
				options,
				label,
				permission_field: ["from_date", "to_date"].includes(fieldname)
					? "posting_date"
					: fieldname,
			})),
		});
		const ready = root.frappe.model
			.with_doctype("Purchase Invoice")
			.then(() => (api.controller = grid.mountPage(page, root)));
		wrapper.dlpLoad = async (opts = root.frappe.route_options) => {
			const c = await ready;
			if (opts?.project_order) {
				scope = "all";
				selected.clear();
				c.setPage(0);
				await Promise.all(
					Object.keys(c.controls)
						.filter((k) => c.quick[k] || k === "search")
						.map((k) =>
							c.controls[k].set_value(k === "search" ? opts.project_order : "")
						)
				);
				c.quick = { search: opts.project_order };
				if (root.frappe.route_options === opts) root.frappe.route_options = null;
			}
			return c.refresh();
		};
		ready.catch(() =>
			page.main.append(
				`<p class="text-danger">${esc(t("应付元数据读取失败，请刷新或核对权限。"))}</p>`
			)
		);
		page.set_secondary_action(t("刷新"), () => wrapper.dlpLoad());
		if (
			root.frappe.session?.user === "Administrator" ||
			root.frappe.user_roles?.some((role) =>
				[
					"Purchase User",
					"Purchase Manager",
					"Accounts User",
					"Accounts Manager",
					"China Finance Manager",
					"China Finance User",
				].includes(role)
			)
		)
			page.add_inner_button(
				root.frappe.boot.lang?.startsWith("es") ? "Pagos de logística" : "物流应付",
				() => openLogisticsPayables()
			);
	};
	root.frappe.pages[route].on_page_show = (wrapper) => wrapper.dlpLoad?.();
})(globalThis);
