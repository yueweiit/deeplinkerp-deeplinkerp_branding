(function (root) {
	"use strict";
	const t = (text) => (root.__ || ((value) => value))(text);
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
		);
	const types = {
		"Purchase Order": ["采购订单", "purchase-order", "purchase-order/view/list"],
		"Purchase Receipt": ["采购入库", "purchase-receipt", "purchase-receipt/view/list"],
		"Purchase Invoice": ["采购应付", "purchase-invoice", "purchase-payables"],
	};
	const service = "deeplinkerp_branding.services.purchase_workflow.";
	const label = (key) => esc(t(key));
	const link = (type, name) =>
		`<a href="/desk/${types[type][1]}/${encodeURIComponent(name)}">${esc(name)}</a>`;
	const quantity = (value) => root.DeepLinkERPPurchasePayments.formatQuantity(value);
	const money = (value, currency) =>
		root.DeepLinkERPPurchasePayments.formatMoney(value, currency);
	const isPart = (value, percent) =>
		value != null && Number.isFinite(Number(value)) && Number(value) >= percent;
	let requestedEditor = null,
		openingOrder = null;
	function openOrderEditor(name) {
		if (!name) return;
		requestedEditor = name;
		return root.frappe.set_route("Form", "Purchase Order", name);
	}

	const originalText = (zh, es) =>
		/^es/i.test(root.frappe?.boot?.lang || root.frappe?.lang || "") ? es : zh;
	function purchaseArchive(data) {
		const tr = originalText;
		const state = {
			approved: tr("已通过", "Aprobada"),
			rejected: tr("已拒绝", "Rechazada"),
			pending: tr("审批中", "En aprobación"),
			terminated: tr("已终止", "Finalizada"),
		}[data.state];
		const facts = [
			[tr("审批状态", "Estado"), state],
			[tr("公司", "Empresa"), data.company],
			[tr("发起人", "Solicitante"), data.originator_user_name],
			[tr("申请日期", "Fecha de solicitud"), data.apply_date],
			[tr("需要日期", "Fecha requerida"), data.schedule_date],
			[
				tr("申请金额", "Importe solicitado"),
				[data.requested_amount, data.currency].filter((v) => v != null).join(" "),
			],
		];
		const files = (data.filenames || []).map((name) => `<li>${esc(name)}</li>`).join("");
		const headers = [
			tr("物料编码", "Código"),
			tr("物料名称", "Artículo"),
			tr("规格", "Especificación"),
			tr("数量", "Cantidad"),
			tr("单位", "Unidad"),
			tr("单价", "Precio"),
			tr("金额", "Importe"),
		];
		return `<div class="approval-center-detail"><dl class="approval-center-detail-summary">
   ${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v || "—")}</dd></div>`).join("")}</dl>
   <section><h4>${tr(
		"采购说明",
		"Descripción"
   )}</h4><div class="approval-center-field-value">${esc(data.description)}</div></section>
   <div class="approval-center-table-wrap"><table class="table approval-center-lines"><thead><tr>${headers
		.map((h) => `<th>${h}</th>`)
		.join("")}</tr></thead>
   <tbody>${data.items
		.map(
			(r) =>
				`<tr>${[r.item_code, r.item_name, r.specification, r.qty, r.uom, r.rate, r.amount]
					.map((v) => `<td>${esc(v)}</td>`)
					.join("")}</tr>`
		)
		.join("")}</tbody></table></div>
   ${
		files
			? `<section><h4>${tr(
					"原单附件",
					"Archivos del original"
			  )}</h4><ul>${files}</ul></section>`
			: ""
   }
   ${
		data.updated_at
			? `<small class="text-muted">${tr("来源更新时间", "Actualización del origen")} · ${esc(
					data.updated_at
			  )}</small>`
			: ""
   }</div>`;
	}

	async function showOriginal(button) {
		const { corp, instance, number } = button.dataset;
		const { frappe } = root,
			tr = originalText;
		const fallback = button
			.closest(".src-folio")
			?.closest(".dlp-sourcing")
			?.querySelector("template[data-original]");
		let closed = false;
		const drawer = new frappe.ui.Dialog({
			title: tr("钉钉原单", "Original de DingTalk") + " · " + esc(number),
			size: "extra-large",
			fields: [{ fieldtype: "HTML", fieldname: "detail" }],
			onhide: () => {
				closed = true;
			},
		});
		drawer.$wrapper.addClass("dlp-oa-drawer");
		const body = drawer.fields_dict.detail.$wrapper.addClass("approval-center");
		body.text(tr("正在读取原单…", "Cargando el original…"));
		drawer.show();
		function archive(data) {
			body.empty();
			if (!data && !fallback) {
				body.text(
					tr(
						"原单暂不可用或无查看权限。",
						"El original no está disponible o no tienes acceso."
					)
				);
				return;
			}
			body.append(
				`<p class="text-muted">${tr(
					"采购归档 · 仅显示有权查看的原单内容",
					"Archivo de compras · Solo se muestra la información autorizada"
				)}</p>`
			);
			if (data) body.append(purchaseArchive(data));
			else {
				body.addClass("dlp-sourcing").append(fallback.content.cloneNode(true));
				body.find("details").prop("open", true).children("summary").hide();
			}
		}
		try {
			const { message } = await frappe.call({
				method: service + "get_original_approval",
				type: "GET",
				args: { corp_id: corp, process_instance_id: instance, number },
			});
			if (closed) return;
			if (!message?.approval) return archive(message?.archive);
			await frappe.require([
				"/assets/overseas_costing/js/dingtalk_approval_display.js",
				"/assets/overseas_costing/js/approval_center_view.js",
			]);
			if (closed) return;
			const data = message.approval;
			body.html(
				frappe.ApprovalCenterView.detail(
					{ ...data, dingtalk: null },
					{ time_zone: frappe.boot.time_zone?.system }
				)
			);
			frappe.DingTalkApprovalDisplay.bindErrors(body);
			body.on("click", "[data-image]", (e) =>
				frappe.DingTalkApprovalDisplay.preview(
					data.images[Number(e.currentTarget.dataset.image)],
					"overseas_costing.api.approval_center.get_image"
				)
			);
		} catch {
			if (!closed) archive();
		}
	}

	root.document?.addEventListener?.(
		"click",
		(event) => {
			const button = event.target.closest?.("button.dlp-po-approval[data-instance]");
			if (!button) return;
			event.preventDefault();
			event.stopPropagation();
			showOriginal(button);
		},
		true
	);

	function approvalTarget(number, approvalURL) {
		if (!number || !approvalURL) return null;
		try {
			const url = new URL(approvalURL);
			const route = "#/plainapproval?";
			const orgs = url.searchParams.getAll("corpid");
			const instances = new URLSearchParams(url.hash.slice(route.length)).getAll(
				"procInstId"
			);
			if (
				url.origin === "https://aflow.dingtalk.com" &&
				!url.username &&
				!url.password &&
				url.pathname === "/dingtalk/web/query/pchomepage.htm" &&
				url.searchParams.get("from") === "oflow" &&
				url.searchParams.get("op") === "true" &&
				orgs.length === 1 &&
				/^[A-Za-z0-9_-]{1,180}$/.test(orgs[0]) &&
				url.hash.startsWith(route) &&
				instances.length === 1 &&
				/^[A-Za-z0-9_+/=-]{1,180}$/.test(instances[0])
			) {
				return {
					href: url.href,
					attrs: `data-corp="${esc(orgs[0])}" data-instance="${esc(
						instances[0]
					)}" data-number="${esc(number)}" aria-haspopup="dialog"`,
				};
			}
		} catch {
			/* A historical record can have no verified instance. */
		}
		return null;
	}

	function approvals(refs = [], actionLabel = originalText("钉钉原单", "Original de DingTalk")) {
		return (
			refs
				.map((ref) => {
					const number = esc(ref.number);
					if (!number) return "";
					const folio = `<span class="dlp-po-folio select-like" title="${number}">${number}</span>`;
					const target = approvalTarget(ref.number, ref.approval_url);
					return target
						? `<span class="dlp-po-ref">${folio}<button type="button" class="dlp-po-approval" ${
								target.attrs
						  } aria-label="${esc(actionLabel)} ${number}">${esc(
								actionLabel
						  )}</button></span>`
						: folio;
				})
				.filter(Boolean)
				.join(" · ") || "—"
		);
	}

	function itemSummary(progress) {
		if (!progress || progress.state === "restricted") return "—";
		const visible = new Set(progress.item_fields || []),
			items = new Map();
		for (const row of progress.items || []) {
			const name = visible.has("item_name") && row.item_name;
			const code = visible.has("item_code") && row.item_code;
			if (name || code) items.set(code || name, name || items.get(code) || code);
		}
		const values = [...new Set(items.values())];
		if (!values.length) return "—";
		const extra = values.length > 2 ? ` +${values.length - 2}` : "";
		return `<span title="${esc(values.join(" · "))}">${esc(
			values.slice(0, 2).join(" · ")
		)}${extra}</span>`;
	}

	function billingStatus(doc) {
		if (doc.docstatus === 0) return "草稿";
		if (doc.docstatus === 2) return "已取消";
		if (doc.is_return) return "退货";
		if (doc.per_billed == null) return "应付进度不可见";
		if (isPart(doc.per_billed, 100)) return "已全额建应付";
		if (doc.per_billed > 0) return "部分已建应付";
		return doc.draft_invoices?.length ? "应付草稿" : "待建应付";
	}

	function navigation(current, host = root) {
		const pageInfo = host.frappe.boot?.page_info || {};
		const canOpen = (route) => Object.hasOwn(pageInfo, route);
		const tab = (key, text, route = key) =>
			`<a href="/desk/${route}"${
				key === current ? ' class="active" aria-current="page"' : ""
			}>${label(text)}</a>`;
		const records = "purchase-payment-records";
		if (!Object.hasOwn(types, current) && current !== records) return "";
		const canRead = (type) => host.frappe.model.can_read?.(type);
		const payments = canRead("Payment Entry");
		const links = Object.entries(types)
			.filter(
				([type, [, , route]]) =>
					type === current ||
					(canRead(type) &&
						(type !== "Purchase Invoice" || (payments && canOpen(route))))
			)
			.map(([type, [text, , route]]) => tab(type, text, route));
		if (current === records || (payments && canOpen(records)))
			links.push(tab(records, "采购付款记录"));
		return `<nav class="dlp-procurement-tabs" aria-label="${label("采购流程")}">${links.join(
			""
		)}</nav>`;
	}

	function mountList(c, type) {
		c.$procurementTabs?.remove();
		c.$procurementTabs = c.root.$(navigation(type, c.root)).insertBefore(c.$filters);
	}

	// Historical carry-overs already exclude one shipment. These notes are never a reservation.
	function carryOverNote(doc) {
		if (!doc.terms?.includes("历史采购补录") || doc.items.length !== 1) return "";
		const text = doc.terms.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
		const match = text.match(
			/([^\s，。]+) 原申请 ([\d,]+) 个，[^。]+。(\d{4}-\d{2}-\d{2}) 已发 ([\d,]+) 个，运单 ([\w-]+)，已从本草稿扣除。本单数量 ([\d,]+) 个/
		);
		if (!match || match[1] !== doc.items[0].item_code) return "";
		const [, , original, date, sent, waybill, remaining] = match;
		const num = (v) => Number(v.replaceAll(",", ""));
		if (num(original) - num(sent) !== num(remaining)) return "";
		const tr = originalText;
		const ref = text.match(/钉钉采购申请 (\d{15,30})/)?.[1];
		const vendor = text.match(/原单简称([^，。]{1,80})/)?.[1];
		const info = [
			ref && `${tr("原申请", "Solicitud")} ${ref}`,
			vendor && `${tr("原单简称", "Alias original")} ${vendor}`,
			`${tr("运单", "Guía")} ${waybill}`,
		].filter(Boolean);
		return `<div class="dlp-po-carried"><div><strong>${tr(
			"历史补录",
			"Pedido histórico"
		)}</strong>
    <span>${tr("原采购量", "Cantidad original")} <b>${original}</b></span>
    <span>${date} ${tr("已发且已扣", "ya descontado")} <b>${sent}</b></span>
    <span>${tr("补录时剩余", "Saldo inicial")} <b>${remaining}</b></span></div>
    <small>${esc(info.join(" · "))}</small></div>`;
	}

	function orderLayout(frm, box) {
		const { doc, layout } = frm;
		const tr = originalText;
		const button = box.find(".dlp-po-mode");
		let full = Boolean(
			doc.is_subcontracted || root.location.hash || frm.dlpFullOrder === doc.name
		);
		const charges = Boolean(
			doc.taxes?.length ||
				doc.taxes_and_charges ||
				doc.tax_category ||
				doc.shipping_rule ||
				doc.incoterm ||
				doc.total_taxes_and_charges ||
				doc.discount_amount ||
				doc.additional_discount_percentage
		);
		const apply = (open) => {
			layout.page
				.toggleClass("dlp-po-compact", open && !full)
				.toggleClass("dlp-po-no-charges", !charges)
				.toggleClass("dlp-po-no-advance", !doc.advance_paid)
				.toggleClass(
					"dlp-po-plain-total",
					!charges && doc.grand_total === doc.total && !doc.rounding_adjustment
				)
				.toggleClass(
					"dlp-po-no-warehouse",
					!doc.set_warehouse && !doc.set_from_warehouse && !doc.is_subcontracted
				);
			box.toggleClass("dlp-po-editing", open && !full);
			button
				.prop("hidden", !open)
				.attr("aria-pressed", String(full))
				.text(
					full ? tr("精简表单", "Vista sencilla") : tr("完整表单", "Formulario completo")
				);
		};
		button.on("click", () => {
			full = !full;
			frm.dlpFullOrder = full ? doc.name : null;
			apply(true);
		});
		return apply;
	}

	function businessView(doc, type) {
		const order = type === "Purchase Order";
		const title = order
			? "订购物料与服务"
			: type === "Purchase Receipt"
			? "入库明细"
			: "应付明细";
		const relatedTitle = originalText("关联单据", "Documentos relacionados");
		return root.$(`<section class="dlp-purchase-flow">${navigation(type)}
   <div class="dlp-flow-heading"><div class="dlp-flow-facts">${facts(doc, type)}
    <span class="dlp-flow-reference"></span></div>
   ${
		order
			? '<button type="button" class="btn btn-default btn-sm dlp-po-mode" hidden></button>'
			: ""
   }
   <button type="button" class="btn btn-default btn-sm dlp-flow-toggle" aria-expanded="false">${label(
		"查看原单"
   )}</button>
   <div class="dlp-flow-actions"></div></div>
   ${order ? carryOverNote(doc) : ""}
   <div class="dlp-flow-business"><div class="dlp-flow-progress" aria-busy="true">${metrics(
		doc,
		type
   )}</div>
   <h4>${label(title)}</h4>${lines(doc, type)}
   <div class="dlp-flow-links" aria-busy="true"><h4>${esc(
		relatedTitle
   )}</h4><div class="dlp-flow-documents"></div></div></div></section>`);
	}

	function showOpeningOrder(doc, placeholder) {
		if (!Array.isArray(doc.items) || root.location.hash) return;
		const box = businessView(doc, "Purchase Order").insertBefore(placeholder);
		openingOrder = { doc, box };
		const toggle = box.find(".dlp-flow-toggle");
		if (doc.docstatus === 0) toggle.text(originalText("编辑订单", "Editar pedido"));
		toggle.on("click.dlpOpening", () => {
			requestedEditor = doc.name;
			toggle
				.prop("disabled", true)
				.text(originalText("正在打开表单…", "Abriendo formulario…"));
		});
		return () => {
			if (openingOrder?.box !== box) return;
			openingOrder = null;
			box.remove();
			if (requestedEditor === doc.name) requestedEditor = null;
		};
	}

	async function mountForm(frm, reversal) {
		const type = frm.doctype,
			doc = frm.doc;
		if (!types[type]) return;
		const layout = frm.layout,
			name = doc.name;
		if (type === "Purchase Order")
			frm.fields_dict?.items?.wrapper?.setAttribute?.("data-grid-sizing", "responsive");
		const generation = (frm.dlpWorkflowGeneration = (frm.dlpWorkflowGeneration || 0) + 1);
		layout.wrapper.children(".dlp-purchase-flow").remove();
		layout.page.removeClass("dlp-purchase-native-hidden");
		layout.page.removeClass(
			"dlp-po-compact dlp-po-no-charges dlp-po-no-advance dlp-po-plain-total dlp-po-no-warehouse"
		);
		if (frm.is_new() || !Array.isArray(doc.items)) {
			root.DLPDeskFirstLoad?.formReady?.(frm);
			return;
		}
		const current = () =>
			frm.dlpWorkflowGeneration === generation &&
			frm.doc.name === name &&
			root.cur_frm === frm;
		const order = type === "Purchase Order",
			draft = order && doc.docstatus === 0;
		const pending =
			draft && (doc.supplier_name === "供应商待确认" || doc.supplier === "供应商待确认");
		if (order) frm.page.set_title(name);
		// Hand off the same button and table, including an edit requested during loading.
		const initial = openingOrder?.doc === doc && !frm.is_dirty() ? openingOrder.box : null;
		if (initial) openingOrder = null;
		const box = (initial || businessView(doc, type)).insertBefore(layout.page);
		const toggle = box.find(".dlp-flow-toggle");
		if (initial) toggle.off(".dlpOpening").prop("disabled", false);
		const setMode = order && orderLayout(frm, box);
		const showNative = (open) => {
			layout.page.toggleClass("dlp-purchase-native-hidden", !open);
			if (setMode) setMode(open);
			box.find(".dlp-flow-business").prop("hidden", open);
			box.find(".dlp-flow-actions").prop("hidden", open);
			toggle
				.attr("aria-expanded", String(open))
				.text(
					!open && draft
						? originalText("编辑订单", "Editar pedido")
						: t(open ? "返回业务明细" : "查看原单")
				);
			frm.dlpWorkflowNative = open ? name : null;
		};
		const editRequested = type === "Purchase Order" && requestedEditor === name;
		if (editRequested) {
			requestedEditor = null;
			layout.wrapper.closest(".page-container").one("hide", () => {
				frm.dlpWorkflowNative = null;
			});
		}
		showNative(
			pending ||
				frm.is_dirty() ||
				frm.dlpWorkflowNative === name ||
				Boolean(root.location.hash) ||
				editRequested
		);
		root.DLPDeskFirstLoad?.formReady?.(frm);
		toggle.on("click", () => {
			const open = toggle.attr("aria-expanded") !== "true";
			if (!open && frm.is_dirty()) {
				root.frappe.show_alert({
					message: t("请先保存原单，再办理后续操作"),
					indicator: "orange",
				});
				return;
			}
			showNative(open);
		});
		try {
			const { message: chain } = await root.frappe.call({
				method: service + "get_document_flow",
				type: "GET",
				args: { doctype: type, name },
				silent: true,
			});
			if (!current()) return;
			renderFlow(box, doc, type, chain);
			const checked = await reversal;
			if (current()) renderActions(box, doc, type, chain, checked);
		} catch {
			if (!current()) return;
			box.find(".dlp-flow-progress")
				.html(metrics(doc, type, null))
				.attr("aria-busy", "false");
			box.find(".dlp-flow-reference").text("");
			box.find(".dlp-flow-links")
				.text(t("关联进度不可见，请核对权限或刷新"))
				.attr("aria-busy", "false");
		}
	}

	function facts(doc, type) {
		return [
			doc.supplier_name || doc.supplier,
			doc.transaction_date || doc.posting_date,
			doc.company,
			doc.currency,
			type === "Purchase Invoice" && doc.bill_no
				? `${t("供应商发票号")} ${doc.bill_no}`
				: "",
			type === "Purchase Invoice" && doc.due_date ? `${t("到期日")} ${doc.due_date}` : "",
		]
			.map((value, index) =>
				value
					? `<span${index === 0 ? ' class="dlp-flow-supplier"' : ""}>${esc(
							value
					  )}</span>`
					: ""
			)
			.join("");
	}

	function lines(doc, type) {
		const order = type === "Purchase Order",
			receipt = type === "Purchase Receipt";
		const formatAmount = (value) => money(value, doc.currency);
		const cols = [
			["item_code", "物料编码"],
			["item_name", "物料名称"],
			["uom", "单位"],
			[
				"qty",
				order ? "订购数量" : receipt ? "本次入库" : "本次计费数量",
				(item) => esc(quantity(item.qty)),
			],
			...(order && doc.docstatus === 1
				? [
						[
							"received_qty",
							"已入库数量",
							(item) =>
								doc.docstatus === 1 ? esc(quantity(item.received_qty)) : "—",
						],
						[
							"received_qty",
							"待收货数量",
							(item) =>
								doc.docstatus === 1 &&
								item.received_qty != null &&
								item.qty != null
									? esc(quantity(Math.max(0, item.qty - item.received_qty)))
									: "—",
						],
				  ]
				: receipt
				? [["warehouse", "收料仓"]]
				: []),
			["rate", "单价", (item) => formatAmount(item.rate)],
			["amount", "金额", (item) => formatAmount(item.amount)],
		].filter(([field]) => doc.items.some((item) => Object.hasOwn(item, field)));
		if (!cols.length) return "";
		return `<div class="dlp-flow-table"><table class="table"><thead><tr>${cols
			.map(([, text]) => `<th scope="col">${label(text)}</th>`)
			.join("")}</tr></thead>
   <tbody>${doc.items
		.map(
			(item) =>
				`<tr>${cols
					.map(
						([field, , format]) =>
							`<td class="${format ? "text-right" : ""}">${
								format ? format(item) : esc(item[field] || "—")
							}</td>`
					)
					.join("")}</tr>`
		)
		.join("")}</tbody></table></div>`;
	}

	function metrics(doc, type, chain) {
		const order = type === "Purchase Order",
			receipt = type === "Purchase Receipt";
		const metric = (key, value) =>
			`<div><span>${label(key)}</span><strong>${value}</strong></div>`;
		const formatBalances = (field) =>
			(chain?.balances || []).map((row) => money(row[field], row.currency)).join(" · ") ||
			"—";
		const progress = chain?.order_progress?.find((row) => row.name === doc.name);
		const orderQuantities = (field) =>
			(progress?.units || [])
				.map((row) => `${esc(quantity(row[field]))} ${esc(row.uom)}`)
				.join(" · ") || "—";
		const serviceOrder = chain?.receipt_eligibility?.service;
		if (order && doc.docstatus === 0)
			return (
				metric("订单金额", money(doc.grand_total, doc.currency)) +
				metric("物料行数", doc.items.length) +
				(doc.schedule_date ? metric("需求日期", esc(doc.schedule_date)) : "")
			);
		const stats = order
			? [
					["订单金额", money(doc.grand_total, doc.currency)],
					[
						serviceOrder ? "已验收" : "已入库",
						doc.docstatus === 1 ? orderQuantities("received") : "—",
					],
					[
						serviceOrder ? "待验收" : "待收货",
						doc.docstatus === 1 ? orderQuantities("pending") : "—",
					],
			  ]
			: receipt
			? [
					["本次入库金额", money(doc.grand_total, doc.currency)],
					[
						"应付进度",
						label(billingStatus({ ...doc, draft_invoices: chain?.draft_invoices })),
					],
					[
						chain?.shared_payable || chain?.invoices?.some((row) => row.shared)
							? "共享应付整单余额"
							: "未付余额",
						formatBalances("outstanding"),
					],
			  ]
			: [
					["应付原币金额", money(doc.grand_total, doc.currency)],
					["已付 / 核销", money(chain?.balance?.settled, chain?.balance?.currency)],
					["未付余额", money(chain?.balance?.outstanding, chain?.balance?.currency)],
			  ];
		const pending = chain === null ? "—" : "…";
		return stats
			.map(([key, value], index) => metric(key, index && !chain ? pending : value))
			.join("");
	}

	function renderFlow(box, doc, type, chain) {
		const order = type === "Purchase Order",
			receipt = type === "Purchase Receipt";
		const actions = root.DeepLinkERPPurchasePayments;
		const serviceOrder = chain.receipt_eligibility?.service;
		const related = (key, html) =>
			html ? `<div><span>${label(key)}</span> ${html}</div>` : "";
		const linked = (key, type, names) =>
			related(key, (names || []).map((name) => link(type, name)).join(" · "));
		box.find(".dlp-flow-progress").html(metrics(doc, type, chain)).attr("aria-busy", "false");
		if (chain.supplier_pending) box.find(".dlp-flow-supplier").text(t("供应商待确认"));
		if (
			order &&
			doc.docstatus === 0 &&
			(chain.supplier_pending ||
				doc.supplier_name === "供应商待确认" ||
				doc.supplier === "供应商待确认")
		) {
			root.cur_frm.layout.message?.children(".form-message.blue").each(function () {
				if (this.textContent.trim() === t("Submit this document to confirm")) {
					this.textContent = originalText(
						"请先核对并选择签约供应商，再保存、提交订单。",
						"Confirma el proveedor antes de guardar y enviar el pedido."
					);
					this.classList.replace("blue", "yellow");
				}
			});
		}
		const shipment = chain.shipment_reference;
		box.find(".dlp-flow-reference").html(
			order && chain.approvals?.some((ref) => ref.number)
				? `<span class="dlp-flow-ref-label">${label("钉钉审批号")}</span> ${approvals(
						chain.approvals
				  )}`
				: shipment
				? `${label("物流批次")} ${esc(shipment)}`
				: ""
		);
		box.find(".dlp-flow-links")
			.attr("aria-busy", "false")
			.find(".dlp-flow-documents")
			.html(
				`${!order ? linked("来源采购订单", "Purchase Order", chain.orders) : ""}${
					!receipt
						? linked(
								serviceOrder ? "关联服务验收" : "关联采购入库",
								"Purchase Receipt",
								chain.receipts
						  )
						: ""
				}${
					order || receipt
						? linked(
								"关联采购应付",
								"Purchase Invoice",
								chain.invoices?.map((row) => row.name)
						  )
						: ""
				}${
					(order || receipt) && root.frappe.model.can_read("Payment Entry")
						? `<div><button type="button" class="btn btn-link btn-sm dlp-flow-records">${label(
								"采购付款记录"
						  )}</button></div>`
						: ""
				}${
					(chain.warnings || []).length
						? `<details><summary>${label("查看核对提示")}</summary><ul>${chain.warnings
								.map((w) => `<li>${label(w)}</li>`)
								.join("")}</ul></details>`
						: ""
				}`
			);
		box.find(".dlp-flow-records").on("click", () => actions.recordsRoute(chain));
	}

	function renderActions(box, doc, type, chain, reversal) {
		const order = type === "Purchase Order",
			receipt = type === "Purchase Receipt";
		const actions = root.DeepLinkERPPurchasePayments;
		if (actions.reversalBlocked(reversal) || actions.reversalBlocked(chain.reversal)) return;
		const serviceOrder = chain.receipt_eligibility?.service;
		const controls =
			order && (serviceOrder || chain.receipt_eligibility?.allowed)
				? actions.orderReceiptAction({
						...doc,
						receipt_eligibility: chain.receipt_eligibility,
				  })
				: receipt
				? (chain.draft_invoices || [])
						.map((row) => invoiceButton(doc.name, row.name))
						.join(" ") +
				  (chain.can_create_invoice ? invoiceButton(doc.name) : "") +
				  (chain.can_create
						? ` <button type="button" class="btn btn-default btn-sm dlp-receipt-pay" data-name="${esc(
								doc.name
						  )}">${label("付款 / 继续付款")}</button>`
						: "")
				: "";
		box.find(".dlp-flow-actions").html(controls);
	}

	function invoiceButton(name, draft) {
		return `<button type="button" class="btn btn-primary btn-sm dlp-receipt-invoice" data-name="${esc(
			name
		)}" data-target="${esc(draft)}">${label(
			draft ? "继续应付草稿" : "创建采购应付"
		)}</button>`;
	}

	function plannedQuantities(materials, selected) {
		const planned = {};
		for (const line of materials?.state === "ok" ? materials.lines : [])
			for (const row of line.allocations)
				if (selected.has(row.order))
					planned[row.line] = (planned[row.line] || 0) + Number(row.qty);
		return Object.keys(planned).length ? planned : null;
	}

	function materialsHTML(materials, selected) {
		if (!materials || materials.state === "unavailable") return "";
		const note = (text) => `<p class="text-muted">${label(text)}</p>`;
		if (materials.state === "restricted")
			return note("当前账号不能查看物流物料清单；可按订单号手动选单");
		if (materials.state === "not_found") return note("没有找到该编号的物流批次物料清单");
		if (materials.state !== "ok") return note("物流物料清单暂时读取失败；可按订单号手动选单");
		const batch = materials.batch;
		const chip = (tone, text) => `<span class="dlp-chip dlp-tone-${tone}">${esc(text)}</span>`;
		const state = (line) => {
			const used = line.allocations
				.filter((row) => selected.has(row.order))
				.reduce((sum, row) => sum + Number(row.qty), 0);
			const tags = [
				!line.allocations.length
					? chip("danger", t("无待入库订单"))
					: used + 1e-9 < line.shipped_qty
					? chip("warning", `${t("未匹配")} ${quantity(line.shipped_qty - used)}`)
					: chip("success", t("已匹配")),
			];
			if (line.unit_mismatch) tags.push(chip("warning", t("单位不同，请核对")));
			if (line.candidate_orders > 1) tags.push(chip("muted", t("多张订单可匹配")));
			return tags.join(" ");
		};
		const orders = (line) =>
			line.allocations
				.map(
					(row) =>
						`${link("Purchase Order", row.order)} × ${esc(quantity(row.qty))} ${esc(
							row.uom || ""
						)}`
				)
				.join("<br>") || "—";
		const facts = [
			["物流批次", batch.batch_no || batch.name],
			["运单号", batch.waybill_no],
			["柜号", batch.container_no],
		]
			.filter(([, value]) => value)
			.map(([key, value]) => `${label(key)} ${esc(value)}`)
			.join(" · ");
		return `<h4>${label("本票物料清单")}</h4><p class="text-muted">${facts}</p>${
			materials.lines.length
				? `<div class="dlp-flow-table"><table class="table"><thead><tr>${[
						"物料编码",
						"物料名称",
						"本次运输",
						"匹配订单",
						"状态",
				  ]
						.map((key) => `<th scope="col">${label(key)}</th>`)
						.join("")}</tr></thead><tbody>${materials.lines
						.map(
							(line) =>
								`<tr><td>${esc(line.material_code)}</td><td>${esc(
									line.item_name
								)}</td><td>${esc(quantity(line.shipped_qty))} ${esc(
									line.unit
								)}</td><td>${orders(line)}</td><td>${state(line)}</td></tr>`
						)
						.join("")}</tbody></table></div>`
				: note("该批次没有物料行")
		}${materials.truncated ? note("物料行过多，只显示前 500 行") : ""}`;
	}

	function openShipmentPicker() {
		const actions = root.DeepLinkERPPurchasePayments;
		const drawer = actions.createDrawer("按物流收货", true);
		if (!drawer) return;
		const selected = new Map();
		let matches = [],
			boundReference = "",
			materials = null;
		actions.drawerBody(
			drawer,
			`<div class="dlp-shipment-controls">
   <label>${label(
		"运单号 / 批次号 / 审批号"
   )}<input class="form-control" data-shipment-reference maxlength="140"></label>
   <button type="button" class="btn btn-default" data-shipment-search="reference">${label(
		"查关联订单"
   )}</button>
   <label>${label(
		"追加采购订单"
   )}<input class="form-control" data-order-search maxlength="140"></label>
   <button type="button" class="btn btn-default" data-shipment-search="order_search">${label(
		"查订单"
   )}</button>
   </div><div class="dlp-shipment-materials"></div><div class="dlp-shipment-results"></div><p class="dlp-shipment-notice text-muted" role="status"></p>`
		);
		const status = drawer.panel.find(".dlp-shipment-notice");
		const next = root
			.$(`<button type="button" class="btn btn-primary">${label("核对本次收货")}</button>`)
			.appendTo(drawer.panel.find("footer"));
		const show = () => {
			const rows = [
				...new Map(
					[...selected.values(), ...matches].map((row) => [row.name, row])
				).values(),
			];
			drawer.panel.find(".dlp-shipment-results").html(
				rows.length
					? `<div class="dlp-flow-table"><table class="table"><thead><tr><th></th>${[
							"采购订单号",
							"供应商",
							"公司",
							"已收货%",
							"状态",
					  ]
							.map((key) => `<th scope="col">${label(key)}</th>`)
							.join("")}
    </tr></thead><tbody>${rows
		.map(
			(row) => `<tr><td><input type="checkbox" data-shipment-order="${esc(
				row.name
			)}" aria-label="${esc(row.name)}"${selected.has(row.name) ? " checked" : ""}${
				row.eligible ? "" : " disabled"
			}></td>
     <td>${esc(row.name)}</td><td>${esc(row.supplier_name || row.supplier)}</td><td>${esc(
				row.company
			)}</td>
     <td>${esc(quantity(row.per_received))}%</td><td>${label(
				row.eligible ? "待收货" : row.reason
			)}</td></tr>`
		)
		.join("")}</tbody></table></div>`
					: ""
			);
			drawer.panel.find(".dlp-shipment-materials").html(materialsHTML(materials, selected));
			next.prop("disabled", drawer.busy || !selected.size);
		};
		const referenceInput = drawer.panel.find("[data-shipment-reference]");
		function bindReference() {
			const reference = referenceInput.val().trim();
			if (reference !== boundReference) {
				boundReference = reference;
				selected.clear();
				matches = [];
				materials = null;
				status.text("");
				show();
			}
			return reference;
		}
		referenceInput.on("input.dlpShipment", bindReference);
		drawer.panel.on("change.dlpShipment", "[data-shipment-order]", (event) => {
			const name = event.target.dataset.shipmentOrder;
			if (event.target.checked) {
				if (selected.size >= 100) {
					event.target.checked = false;
					drawer.error(new Error(t("每次最多选择 100 张采购订单")));
					return;
				}
				const row = matches.find((item) => item.name === name);
				if (row?.eligible) selected.set(name, row);
			} else selected.delete(name);
			show();
		});
		drawer.panel.on("click.dlpShipment", "[data-shipment-search]", async (event) => {
			if (drawer.busy) return;
			const reference = bindReference();
			const field = event.currentTarget.dataset.shipmentSearch;
			if (!reference) {
				drawer.error(new Error(t("请填写本次收货的物流编号")));
				return;
			}
			const value =
				field === "reference"
					? reference
					: drawer.panel.find("[data-order-search]").val().trim();
			if (!value) {
				drawer.error(new Error(t("请输入物流编号或采购订单号")));
				return;
			}
			drawer.error(new Error(" "));
			status.text("");
			drawer.setBusy(true);
			try {
				const shipped =
					field === "reference"
						? Promise.resolve(
								root.frappe.call({
									method: "deeplinkerp_branding.services.shipment_materials.get_shipment_materials",
									type: "GET",
									args: { reference },
									silent: true,
								})
						  ).then(
								({ message }) => message,
								(error) => ({ state: "error", message: error?.message })
						  )
						: null;
				const { message } = await root.frappe.call({
					method: service + "find_receiving_orders",
					type: "GET",
					args: { [field]: value },
					silent: true,
				});
				const listed = shipped ? await shipped : materials;
				if (!drawer.alive() || reference !== boundReference) return;
				materials = listed;
				matches = [
					...new Map(
						[...(message.orders || []), ...((shipped && materials?.orders) || [])].map(
							(row) => [row.name, row]
						)
					).values(),
				];
				for (const row of matches)
					if (selected.has(row.name)) {
						if (row.eligible) selected.set(row.name, row);
						else selected.delete(row.name);
					}
				// Orders the material list matched are the likely receipt; the user can still untick or add orders.
				if (shipped)
					for (const row of materials?.orders || [])
						if (row.eligible && selected.size < 100) selected.set(row.name, row);
				if (!matches.length)
					status.text(
						t(
							field === "reference"
								? "没有找到已关联订单，可以按订单号追加"
								: "没有符合条件的订单"
						)
					);
				else if (message.has_more) status.text(t("只显示前 100 张，请缩小查询范围"));
			} catch (error) {
				if (drawer.alive()) drawer.error(error);
			} finally {
				if (drawer.alive()) {
					drawer.setBusy(false);
					show();
				}
			}
		});
		next.on("click", () => {
			const reference = bindReference();
			if (!selected.size || drawer.busy) return;
			if (!reference) {
				drawer.error(new Error(t("请填写本次收货的物流编号")));
				return;
			}
			drawer.close(true);
			const planned = plannedQuantities(materials, selected);
			return actions.batchDocumentDrawer(
				"Purchase Order",
				[...selected.values()].map(({ name, modified }) => ({ name, modified })),
				"Purchase Receipt",
				planned ? { reference, quantities: planned } : { reference }
			);
		});
		show();
	}

	root.DeepLinkERPPurchaseWorkflow = {
		navigation,
		approvals,
		approvalTarget,
		billingStatus,
		itemSummary,
		mountList,
		mountForm,
		showOpeningOrder,
		openOrderEditor,
		openShipmentPicker,
		link,
		plannedQuantities,
		materialsHTML,
	};
})(globalThis);
