(function (root) {
	const engine =
		typeof module === "object" && module.exports
			? require("./compact_list.js")
			: root.DeepLinkERPCompactList;
	const unified =
		typeof module === "object" && module.exports
			? require("./unified_purchase_list.js")
			: root.DeepLinkERPUnifiedPurchase;
	const materials =
		typeof module === "object" && module.exports
			? require("./purchase_material_list.js")
			: root.DeepLinkERPMaterialList;
	const local = (...args) => unified.local?.(...args) || args[0];
	const COLUMNS = [
		["transaction_date", "订单日期", 96],
		["name", "采购订单号", 166],
		["oa_number", "钉钉审批号", 186],
		["supplier_name", "供应商名称", 150],
		["status", "订单状态", 104],
		["order_items", "采购内容", 260],
		["oa_warning", "待核对事项", 154],
		["schedule_date", "需求日期", 96],
		["company", "公司", 90],
		["currency", "币种", 56],
		["grand_total", "订单金额", 140],
		["advance_paid", "已预付", 140],
		["advance_payment_status", "预付款状态", 94],
		["order_settled", "已付 / 核销", 140],
		["order_unpaid", "订单未付", 140],
		["per_received", "已收货%", 70],
		["per_billed", "应付进度", 96],
		["project", "项目", 96],
		["owner", "创建人", 86],
		["receipt_action", "操作", 84],
		["payment_progress", "付款进度", 128],
		["receipt_progress", "收货进度", 112],
	].map(([fieldname, label, width]) => ({ fieldname, label, width }));
	const provider = unified.configure(COLUMNS);
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
		);
	const t = (value, args = []) =>
		String((root.__ || ((text) => text))(value)).replace(
			/\{(\d+)\}/g,
			(_, i) => args[i] ?? ""
		);
	const numeric = (value) =>
		value == null ||
		value === "" ||
		typeof value === "boolean" ||
		!Number.isFinite(Number(value))
			? "—"
			: Number(value).toLocaleString(undefined, {
					minimumFractionDigits: 2,
					maximumFractionDigits: 2,
			  });
	const itemFields = new Set([
		"warehouse",
		"item_code",
		"item_name",
		"qty",
		"uom",
		"rate",
		"amount",
		"received_qty",
	]);
	const payments = (c) =>
		c?.root?.DeepLinkERPPurchasePayments || root.DeepLinkERPPurchasePayments;
	const isOA = (c) => c.providerScope === "oa";
	const detailKey = (doc) =>
		doc.row_key ||
		(doc.row_type === "oa_request" ? "OA Purchase Request::" + doc.name : doc.name);
	const detailRevision = (doc) =>
		JSON.stringify([
			doc.modified || doc.order_progress?.modified,
			doc.source_version,
			doc.can_view_source_items,
		]);
	const canExpand = (c, doc) =>
		doc.row_type === "oa_request"
			? Boolean(
					doc.intake_stage &&
						doc.company_visibility !== "hidden" &&
						doc.can_view_source_items
			  )
			: !isOA(c) &&
			  doc.row_type === "purchase_order" &&
			  doc.order_progress?.state !== "restricted" &&
			  (Boolean(doc.order_review) ||
					(doc.order_progress?.item_fields || []).some((field) =>
						itemFields.has(field)
					));
	const selecting = (c) => Boolean(c.purchaseBatchMode && !isOA(c));
	function cancelPending(c) {
		payments(c)?.cancelCrossborderForList?.(c);
	}
	function startRequest(c) {
		cancelPending(c);
		clearSelection(c);
		const sources = (c.providerRows || [])
			.filter((doc) => doc.row_type === "oa_request")
			.map(detailKey);
		const wasOpen = sources.some((key) => c.expandedDetails?.has(key));
		c.invalidateRowDetails?.(sources);
		if (wasOpen) {
			c.list.render_list();
			c.list.set_rows_as_checked?.();
		}
	}
	function pageChanged(c) {
		clearSelection(c);
		if (engineRoute(c) && c.list.$result?.[0]?.getBoundingClientRect?.().top < 0)
			c.root.frappe.utils?.scroll_page_to_top?.();
	}
	function orderLayout(c, active) {
		if (!c) return;
		if (active !== undefined) c._setPurchaseSelectionActive?.(active);
		if (active === false) cancelPending(c);
		engine.bindLedgerHeader?.(c, active !== false && engineRoute(c), true);
	}
	function columns(c) {
		const selected = c.preferences.columns
			.map((field) => provider.columns.find((col) => col.fieldname === field))
			.filter(Boolean);
		const visible = selected.filter((col) => !itemFields.has(col.fieldname));
		const frozenThrough = visible.findIndex(
			(col) =>
				col.fieldname ===
				(visible[0]?.fieldname === "order_items" ? "order_items" : "supplier_name")
		);
		let left = selecting(c) ? 36 : 0;
		return visible.map((col, index) => {
			const nativeWidth =
				engine.columnWidth?.(col, c.preferences.density, "Purchase Order") ?? col.width;
			const minWidth =
				visible[0]?.fieldname === "order_items"
					? {
							order_items: 270,
							transaction_date: 110,
							grand_total: 120,
							status: 190,
							receipt_action: 158,
					  }[col.fieldname] || 0
					: 0;
			const width = isOA(c)
				? Math.max(nativeWidth, { status: 124, receipt_action: 108 }[col.fieldname] || 0)
				: Math.max(nativeWidth, minWidth);
			const value = { ...col, width, left, frozen: index <= frozenThrough };
			left += width;
			return value;
		});
	}
	function cell(tag, field, value, span = 1, width = null, extra = "") {
		const col =
			typeof width === "object" ? width : { width, frozen: field === "_select", left: 0 };
		const classes = [
			col.frozen ? "dlp-purchase-frozen" : "",
			field === "name" ? "list-subject" : "",
			field === "_select" ? "select-like" : "",
		]
			.filter(Boolean)
			.join(" ");
		return `<${tag} data-fieldname="${field}"${span > 1 ? ` rowspan="${span}"` : ""}${
			classes ? ` class="${classes}"` : ""
		}${
			col.width
				? ` style="width:${col.width}px;min-width:${col.width}px;max-width:${col.width}px;--dlp-purchase-left:${col.left}px"`
				: ""
		}${extra}>${value}</${tag}>`;
	}
	function header(c) {
		const check = selecting(c)
			? cell(
					"th",
					"_select",
					`<input class="list-header-checkbox list-check-all" type="checkbox" title="${esc(
						c.translate("选择当前页全部订单")
					)}">`,
					1,
					36
			  )
			: "";
		const labels = {
			order_items: local("采购内容 / 订单号", "Compra / Pedido"),
			company: local("公司 / 采购类型", "Empresa / Tipo"),
			status: local("当前状态", "Estado actual"),
		};
		const [sort, dir] = (c.providerOrderBy || "transaction_date desc").split(" ");
		const caption = (col) =>
			((!isOA(c) && labels[col.fieldname]) || c.translate(col.label)) +
			(sort === col.fieldname ? (dir === "desc" ? " ↓" : " ↑") : "");
		return `<thead><tr class="list-header-subject dlp-po-grid-header">${check}${columns(c)
			.map((col) =>
				cell(
					"th",
					col.fieldname,
					esc(caption(col)),
					1,
					col,
					provider.sortFields.includes(col.fieldname)
						? ` data-provider-sort="${col.fieldname}"`
						: ""
				)
			)
			.join("")}</tr></thead>`;
	}
	function openContent(doc, content) {
		const source = doc.row_type === "oa_request",
			edit = source ? doc.can_edit_source : doc.docstatus === 0;
		const action = esc(t(source ? (edit ? "编辑" : "查看") : "打开采购订单"));
		const value = content && content !== "—" ? content : action;
		const attr = `class="dlp-po-open-content" title="${action}"`;
		return source
			? `<button type="button" ${attr} data-purchase-source="${esc(
					doc.oa_name || doc.name
			  )}">${value}</button>`
			: `<a ${attr} href="${esc(unified.formLink(doc))}${edit ? "#items" : ""}"${
					edit ? ` data-dlp-edit-order="${esc(doc.name)}"` : ""
			  }>${value}</a>`;
	}
	const subline = (text) =>
		text ? '<small class="dlp-order-sub">' + esc(text) + "</small>" : "";
	const reviewName = (doc) =>
		unified.reviews?.[doc.order_review] && local(...unified.reviews[doc.order_review]);
	function draftStatus(doc) {
		const label = reviewName(doc);
		if (!label || doc.docstatus !== 0 || doc.order_progress?.state === "restricted") return "";
		const stage =
			doc.approval_stage === "approved"
				? local("钉钉已通过", "Aprobado en DingTalk")
				: doc.approval_stage === "running"
				? local("审批中", "En aprobación")
				: doc.memo_number
				? local("备注引用", "Solo referencia")
				: "";
		return (
			'<span class="dlp-order-stage" data-review="' +
			esc(doc.order_review) +
			'">' +
			esc(label) +
			"</span>" +
			subline([local("草稿", "Borrador"), stage].filter(Boolean).join(" · "))
		);
	}
	function reviewAction(c, doc) {
		if (c.preferences.columns[0] !== "order_items" || !reviewName(doc) || !canExpand(c, doc))
			return "";
		const key = detailKey(doc),
			expanded = Boolean(c.expandedDetails?.has(key));
		const label = expanded
			? local("收起", "Cerrar")
			: doc.order_review === "approval"
			? local("查审批", "Ver aprobación")
			: local("核资料", "Revisar");
		return `<button type="button" class="btn btn-xs btn-default dlp-purchase-expand dlp-order-check" data-name="${esc(
			key
		)}" aria-expanded="${expanded}">${esc(label)}</button>`;
	}
	function rowActions(c, doc) {
		if (doc.row_type === "oa_request") {
			const action = doc.can_edit_source ? "编辑" : "查看";
			return `<button type="button" class="btn btn-xs btn-default" data-purchase-source="${esc(
				doc.oa_name || doc.name
			)}">${esc(t(action))}</button>`;
		}
		// Keep the native row click and Enter shortcut after hiding the number column.
		const view = `<span class="list-subject"><a class="btn btn-xs btn-default" href="${esc(
			unified.formLink(doc)
		)}" data-name="${esc(doc.name)}">${esc(t("查看"))}</a></span>`;
		const actions = payments(c);
		const blocked = actions?.reversalBlocked(doc.reversal);
		const related = blocked
			? ""
			: doc.order_progress?.state === "restricted"
			? `<span class="text-warning">${esc(t("关联进度受限，请核对权限"))}</span>`
			: ["internal", "logistics"]
					.map(
						(tab, i) =>
							`<button type="button" class="btn btn-xs btn-default dlp-crossborder-open" data-crossborder-order="${esc(
								doc.name
							)}" data-crossborder-tab="${tab}">${esc(
								t(i ? "物流证据" : "内部关联")
							)}</button>`
					)
					.join("");
		const processing =
			doc.receipt_eligibility?.subcontract &&
			root.frappe.model.can_read?.("Subcontracting Order");
		const project = doc.receipt_eligibility?.project_order
			? `<a class="btn btn-xs btn-default" href="/desk/procurement-projects/${encodeURIComponent(
					doc.name
			  )}">${esc(t("设备工程与研发"))}</a>`
			: "";
		const items =
			view +
			(project ||
				(processing
					? `<a class="btn btn-xs btn-default" href="/desk/procurement-subcontract?purchase_order=${encodeURIComponent(
							doc.name
					  )}">${esc(t("委外加工"))}</a>`
					: blocked
					? ""
					: actions?.orderReceiptAction(doc) || "")) +
			related;
		const label = esc(t("操作"));
		return (
			reviewAction(c, doc) +
			`<details class="dlp-po-row-more" name="dlp-purchase-order-actions"><summary class="btn btn-xs btn-default" aria-label="${label}" title="${label}">…</summary><span class="dlp-po-row-more-menu">${items}</span></details>`
		);
	}
	function orderValue(c, doc, field) {
		if (field === "name") {
			if (doc.row_type === "oa_request")
				return `<button type="button" class="btn btn-link btn-xs" data-purchase-source="${esc(
					doc.oa_name || doc.name
				)}">${esc(t("采购草稿"))}</button>`;
			return `<a title="${esc(doc.name)}" href="${esc(
				unified.formLink(doc)
			)}" data-name="${esc(doc.name)}">${esc(doc.name)}</a>`;
		}
		if (field === "oa_number")
			return (
				(doc.oa_references?.length &&
					root.DeepLinkERPPurchaseWorkflow?.approvals(doc.oa_references)) ||
				esc(doc.oa_number || "—")
			);
		if (field === "order_items") {
			if (doc.row_type !== "oa_request")
				return root.DeepLinkERPPurchaseWorkflow?.itemSummary(doc.order_progress) || "—";
			const items = (doc.oa_items || []).join(" · ");
			return items ? `<span title="${esc(items)}">${esc(items)}</span>` : "—";
		}
		if (field === "company" && doc.oa_company_from_approval)
			return `<span title="${esc(t("来源：审批服务主体"))}">${esc(doc.company)}</span>`;
		if (field === "supplier_name") {
			if (doc.supplier_pending)
				return doc.approval_supplier_name
					? `<span title="${esc(t("审批中的供应商"))}">${esc(
							doc.approval_supplier_name
					  )}</span> <small class="text-muted">${esc(t("供应商待确认"))}</small>`
					: esc(t("供应商待确认"));
			return doc.supplier
				? `<a title="${esc(doc.supplier_name)}" href="/desk/supplier/${encodeURIComponent(
						doc.supplier
				  )}">${esc(doc.supplier_name || "—")}</a>`
				: esc(doc.supplier_name || t("供应商待确认"));
		}
		if (field === "oa_warning") {
			const warning = [
				doc.oa_warning,
				...(doc.role_context?.role_warnings || []),
				...(doc.order_progress?.progress_warnings || []),
			].filter(Boolean);
			return warning.length
				? `<span class="text-warning" title="${esc(warning.join("；"))}">${esc(
						t(warning[0])
				  )}</span>`
				: "—";
		}
		if (field === "per_billed")
			return doc.docstatus === 1 && doc.per_billed != null
				? `${numeric(doc.per_billed)}%`
				: "—";
		if (field === "status") {
			if (doc.row_type === "purchase_order") {
				const subject = doc.role_context?.approval_company;
				const mismatch =
					subject && doc.company && subject !== doc.company
						? ` <span class="text-warning" title="${esc(
								t("审批服务主体：{0}", [subject])
						  )}">${esc(t("公司不符"))}</span>`
						: "";
				return `${
					draftStatus(doc) ||
					c.list.get_indicator_html?.(doc, Boolean(c.list.workflow_state_fieldname)) ||
					esc(c.translate(doc.status || "—"))
				} ${payments(c)?.reversalHTML(doc.reversal) || ""}${mismatch}`;
			}
			const status =
				doc.intake_stage === "running"
					? "审批中"
					: doc.intake_stage === "pending"
					? "待补资料"
					: doc.status || "采购草稿";
			return `<span title="${esc(t(doc.oa_warning || status))}">${esc(t(status))}</span>`;
		}
		if (field === "receipt_action") return rowActions(c, doc);
		return (
			provider.renderValue(field, doc, {}, esc) ??
			grid.renderValue(field, doc, {
				allowed: c.allowed,
				translate: c.translate,
				number: (value, field) => grid.formatNumber(c.root, value, field),
				date: (value) => c.root.frappe.datetime?.str_to_user?.(value) || value,
			})
		);
	}
	function orderFacts(c, doc) {
		if (doc.row_type !== "purchase_order" || doc.order_progress?.state === "restricted")
			return "";
		const fact = (label, value) =>
			value ? "<span><b>" + esc(label) + "</b> " + value + "</span>" : "";
		const money = (amount, currency) =>
			amount == null ? "" : esc(numeric(amount) + " " + (currency || ""));
		const parts = [
			fact(local("供应商", "Proveedor"), orderValue(c, doc, "supplier_name")),
			fact(local("经办人", "Comprador"), esc(doc.order_buyer)),
			doc.memo_number
				? fact(local("备注引用，未关联", "Referencia sin vincular"), esc(doc.memo_number))
				: fact(local("钉钉审批号", "Folio de DingTalk"), orderValue(c, doc, "oa_number")),
			fact(local("申请金额", "Solicitado"), money(doc.requested_amount, doc.oa_currency)),
			fact(
				local("出纳记录", "Tesorería"),
				doc.cashier_evidence_status === "recorded"
					? money(doc.cashier_paid_amount, doc.cashier_currency)
					: doc.cashier_evidence_status === "unknown"
					? local("未匹配，不代表未付", "Sin coincidencia; no implica falta de pago")
					: ""
			),
			fact(
				local("入库草稿", "Recepción en borrador"),
				doc.receipt_drafts
					?.map(
						(id) =>
							`<a href="/desk/purchase-receipt/${encodeURIComponent(id)}">${esc(
								id
							)}</a>`
					)
					.join(" · ")
			),
		];
		if (
			doc.role_context?.approval_company &&
			doc.company &&
			doc.role_context.approval_company !== doc.company
		)
			parts.push(
				fact(
					local("审批主体", "Empresa de la aprobación"),
					esc(doc.role_context.approval_company)
				)
			);
		if (doc.cashier_evidence_status === "recorded" && !doc.cashier_reconciliation_verified)
			parts.push(
				local(
					"出纳记录不代表 ERP 已入账，请勿重复付款。",
					"Verifica el registro en el ERP antes de pagar. Evita pagos duplicados."
				)
			);
		if (doc.receipt_drafts?.length)
			parts.push(
				local(
					"先核对已有草稿，请勿重复入库。",
					"Revisa el borrador para no duplicar la recepción."
				)
			);
		return '<div class="dlp-order-facts">' + parts.join("") + "</div>";
	}
	function expandedItems(c, doc) {
		const source = doc.row_type === "oa_request",
			detail = source ? c.detailCache?.get(detailKey(doc)) : doc.order_progress;
		if (!detail) return `<span role="status">${esc(c.translate("正在读取采购明细…"))}</span>`;
		if (detail.error)
			return `<span role="alert">${esc(c.translate("明细读取失败，请重试。"))}</span>`;
		if (!source && materials) return materials.table("order", visibleLines(doc), engine);
		const definitions = source
			? [
					["item_code", "物料编码"],
					["item_name", "物料名称"],
					["specification", "规格 / 说明"],
					["qty", "数量"],
					["uom", "单位"],
			  ]
			: [
					["item_code", "物料编码"],
					["item_name", "物料名称"],
					["warehouse", "仓库"],
					["qty", "数量"],
					["uom", "单位"],
					["rate", "单价"],
					["amount", "金额"],
					["received_qty", "已收数量"],
			  ].filter(([key]) => detail.item_fields?.includes(key));
		const items = source
			? detail.items
			: detail.item_fields?.includes("name")
			? detail.items?.filter((item) => item.name)
			: [];
		const notice =
			source && detail.notice
				? ' <span role="status">' + esc(detail.notice) + "</span>"
				: "";
		if (!items?.length)
			return esc((source && detail.description) || c.translate("暂无可读物料明细")) + notice;
		return (
			engine.detailTable({
				columns: definitions,
				items,
				escape: esc,
				translate: c.translate,
				wrapperClass: "dlp-purchase-detail-scroll",
				tableClass: "dlp-purchase-detail-table",
				columnClass: (field) =>
					["qty", "rate", "amount", "received_qty"].includes(field)
						? "dlp-po-number"
						: "",
				format: (field, item) =>
					source
						? esc(item[field] === 0 ? 0 : item[field] || "—")
						: ["qty", "rate", "amount", "received_qty"].includes(field)
						? numeric(item[field])
						: esc(item[field] ?? "—"),
			}) + notice
		);
	}
	function visibleLines(doc) {
		const progress = doc.order_progress,
			fields = new Set(progress?.item_fields || []);
		if (progress?.state === "restricted" || !fields.has("name")) return [];
		const items = (progress.items || []).map((item) =>
			Object.fromEntries(Object.entries(item).filter(([key]) => fields.has(key)))
		);
		return materials.orderLines(
			{ items, item_fields: progress.item_fields },
			doc.docstatus === 1
		);
	}
	function row(c, doc) {
		const cols = columns(c),
			key = detailKey(doc),
			expanded = c.expandedDetails?.has(key),
			native = doc.row_type === "purchase_order" && !isOA(c);
		const check = selecting(c)
			? cell(
					"td",
					"_select",
					native
						? `<input type="checkbox" class="list-row-checkbox" data-doctype="Purchase Order" data-name="${esc(
								doc.name
						  )}">`
						: "",
					1,
					36
			  )
			: "";
		const arrow = canExpand(c, doc)
			? `<button type="button" class="dlp-purchase-expand" data-name="${esc(
					key
			  )}" aria-expanded="${Boolean(expanded)}" aria-label="${esc(
					c.translate(expanded ? "收起物料明细" : "展开物料明细")
			  )}">${expanded ? "▾" : "▸"}</button>`
			: "";
		const controlField = cols.find((col) => col.fieldname === "order_items") || cols[0];
		const cells = cols.map((col) => {
			let value = orderValue(c, doc, col.fieldname);
			if (
				native &&
				col.fieldname === "company" &&
				!c.preferences.columns.includes("purchase_type_label")
			)
				value += subline(doc.purchase_type_label);
			if (
				native &&
				col.fieldname === "grand_total" &&
				doc.grand_total != null &&
				c.preferences.columns[0] === "order_items"
			)
				value = esc(numeric(doc.grand_total)) + subline(doc.currency);
			if (col === controlField) {
				const main = col.fieldname === "order_items";
				const number =
					main && !c.preferences.columns.includes("name")
						? subline(native ? doc.name : doc.oa_number)
						: "";
				const content = main
					? openContent(
							doc,
							'<span class="dlp-order-title">' + value + "</span>" + number
					  )
					: value + openContent(doc, "");
				value =
					main && native && materials
						? materials.summary(
								"order",
								{ lines: visibleLines(doc) },
								{ key, expanded, expandable: canExpand(c, doc), content }
						  )
						: `<span class="dlp-po-content-cell">${arrow}${content}</span>`;
			}
			return cell(
				"td",
				col.fieldname,
				value,
				1,
				col,
				` title="${esc(
					typeof doc[col.fieldname] === "object" ? "" : doc[col.fieldname] ?? ""
				)}"`
			);
		});
		const extra =
			expanded && canExpand(c, doc)
				? `<tr class="dlp-purchase-expanded"><td colspan="${
						cols.length + Number(selecting(c))
				  }">${orderFacts(c, doc)}${expandedItems(c, doc)}</td></tr>`
				: "";
		return `<tbody class="list-row-container dlp-purchase-order-body" data-dlp-detail-name="${esc(
			key
		)}" data-order-name="${esc(doc.name)}" tabindex="0"><tr class="${
			native ? "level list-row " : ""
		}dlp-po-grid-row" data-order-name="${esc(doc.name)}">${check}${cells.join(
			""
		)}</tr>${extra}</tbody>`;
	}
	async function readSourceItems(c, doc) {
		const { message } = await c.root.frappe.call({
			method: "deeplinkerp_branding.services.purchase_source_service.get_purchase_source_detail",
			args: { name: doc.oa_name || doc.name, items_only: 1 },
			type: "GET",
			silent: true,
		});
		if (
			!message ||
			(doc.source_version && doc.source_version !== message.header?.source_version)
		)
			throw new Error(t("明细已更新，请刷新列表后查看。"));
		return message;
	}
	function table(c, rows) {
		return `<div class="list-row-container dlp-purchase-table-wrap"><table class="dlp-purchase-table">${header(
			c
		)}${rows
			.map((doc) => row(c, doc))
			.join("")}</table><div class="checkbox-actions" style="display:none"></div></div>`;
	}
	function selectionChanged(c) {
		if (!c.getSelectedPurchaseOrders) return;
		const selected = c.getSelectedPurchaseOrders(),
			names = new Set(selected.map((row) => row.name));
		const blocked = c.providerRows.filter(
			(row) =>
				row.row_type === "purchase_order" &&
				names.has(row.name) &&
				!row.receipt_eligibility?.allowed
		);
		const mode = selecting(c);
		c.$purchaseActions
			?.find('[data-purchase-action="batch"]')
			.attr("aria-pressed", String(mode))
			.text(
				c.translate(
					mode
						? "退出多选"
						: c.root.frappe.model?.can_create?.("Purchase Receipt")
						? "批量收货"
						: "批量选择"
				)
			);
		c.$purchaseActions?.find("[data-purchase-batch-only]").toggle(mode);
		c.$purchaseActions
			?.find(".dlp-purchase-selected-count")
			.text(c.translate(t("已选 {0} 张订单", [selected.length])));
		c.$purchaseActions
			?.find('[data-purchase-action="receipt"]')
			.prop("disabled", !selected.length || blocked.length > 0);
		const reasons = blocked.map(
			(doc) => `${doc.name}：${doc.receipt_eligibility?.reason || t("收货资格未知，请刷新")}`
		);
		c.$purchaseActions
			?.find(".dlp-purchase-action-notice")
			.text(
				blocked.length
					? `${reasons.slice(0, 3).join("；")}${
							blocked.length > 3
								? t("；另有 {0} 张不可入库", [blocked.length - 3])
								: ""
					  }`
					: selected.length > 1
					? c.translate("默认逐单入库，可选择合并。")
					: ""
			)
			.attr("title", reasons.join("；"));
	}
	function clearSelection(c) {
		c.list.clear_checked_items?.();
		c.list.$checkbox_cursor = null;
		selectionChanged(c);
	}
	function scopeChanged(c) {
		c.$purchaseActions?.toggle(!isOA(c));
	}
	function mount(c) {
		root.DeepLinkERPPurchaseWorkflow?.mountList(c, "Purchase Order");
		// The workflow mounts after the provider, so put its navigation above the order scopes.
		c.$procurementTabs?.prev?.(".dlp-order-ledger")?.insertAfter?.(c.$procurementTabs);
		c.list.$result?.on?.("click.dlpPurchaseEditor", "a[data-dlp-edit-order]", (event) => {
			if (
				event.metaKey ||
				event.ctrlKey ||
				event.shiftKey ||
				event.altKey ||
				event.button > 0
			)
				return;
			const workflow =
				c.root.DeepLinkERPPurchaseWorkflow || root.DeepLinkERPPurchaseWorkflow;
			if (!workflow?.openOrderEditor) return;
			event.preventDefault();
			event.stopPropagation();
			workflow.openOrderEditor(event.currentTarget.dataset.dlpEditOrder);
		});
		const result = c.list.$result?.[0];
		let listening = false;
		// Set page rows before native forwarding/on_row_checked rewrites the sole header.
		const selectPage = (event) => {
			if (
				!selecting(c) ||
				!event.target?.matches?.(
					".dlp-purchase-table .list-header-subject .list-check-all"
				)
			)
				return;
			c.list.$result.find(".list-row-checkbox").prop("checked", event.target.checked);
		};
		c._setPurchaseSelectionActive = (active) => {
			if (!result?.addEventListener || listening === active) return;
			result[active ? "addEventListener" : "removeEventListener"](
				"change",
				selectPage,
				true
			);
			listening = active;
		};
		c._setPurchaseSelectionActive(true);
		// Stable whole-order selection projection for the later batch-operation task.
		c.getSelectedPurchaseOrders = () => {
			if (!selecting(c)) return [];
			const names = new Set(
				(c.list.get_checked_items?.(true) || []).map((doc) =>
					typeof doc === "string" ? doc : doc.name
				)
			);
			return c.providerRows
				.filter((doc) => doc.row_type === "purchase_order" && names.has(doc.name))
				.map((doc) => ({ name: doc.name, modified: doc.modified }));
		};
		c.runPurchaseAction = async (action) => {
			if (action !== "receipt") return;
			const selected = c.getSelectedPurchaseOrders();
			if (!selected.length) return;
			const blocked = selected
				.map((value) =>
					c.providerRows.find(
						(row) => row.row_type === "purchase_order" && row.name === value.name
					)
				)
				.filter(
					(doc) =>
						!doc?.receipt_eligibility?.allowed ||
						payments(c)?.reversalBlocked(doc.reversal)
				);
			if (blocked.length) {
				c.root.frappe.msgprint?.({
					title: c.translate("无法入库"),
					message: blocked
						.map(
							(doc) =>
								`${esc(doc?.name)}：${esc(
									doc?.receipt_eligibility?.reason || "收货资格已变化，请刷新"
								)}`
						)
						.join("<br>"),
				});
				return;
			}
			if (selected.length > 1) {
				if (action === "receipt")
					return payments(c).batchDocumentDrawer(
						"Purchase Order",
						selected,
						"Purchase Receipt"
					);
				return;
			}
			return payments(c).documentDrawer(
				"Purchase Order",
				selected[0].name,
				"Purchase Receipt"
			);
		};
		// Crossborder drawer saves call this public hook before the shared page refresh.
		c.invalidatePurchaseDetails = (names) => {
			c.requestId++;
			c.list.last_args = null;
			const targets = names == null ? null : new Set(Array.isArray(names) ? names : [names]);
			c.invalidateRowDetails(
				targets
					? c.providerRows.filter((doc) => targets.has(doc.name)).map(detailKey)
					: null
			);
			for (const doc of c.providerRows)
				if (
					doc.row_type === "purchase_order" &&
					(!targets || targets.has(doc.name)) &&
					doc.order_progress
				) {
					delete doc.order_progress.items;
					delete doc.order_progress.item_fields;
				}
			c.list.render_list();
			c.list.set_rows_as_checked?.();
		};
		const status = c.controls?.status;
		if (status?.set_options) {
			const options = Array.isArray(status.df.options)
				? status.df.options
				: String(status.df.options || "").split("\n");
			const values = new Set(options.map((option) => option?.value ?? option));
			status.df.options = [
				...options,
				...["待补资料", "审批中"]
					.filter((value) => !values.has(value))
					.map((value) => ({ value, label: t(value) })),
			];
			status.set_options();
		}
		const shipment = c.root.frappe.model?.can_create?.("Purchase Receipt")
			? `<button type="button" class="btn btn-default btn-sm" data-purchase-action="shipment">${esc(
					t("按物流收货")
			  )}</button>`
			: "";
		c.$purchaseActions = c.root
			.$(
				`<div class="dlp-purchase-selection-actions">${shipment}<button type="button" class="btn btn-default btn-sm" data-purchase-action="batch"></button><span data-purchase-batch-only class="dlp-purchase-selected-count" aria-live="polite"></span><button type="button" data-purchase-batch-only class="btn btn-primary btn-sm" data-purchase-action="receipt" disabled>${t(
					"入库"
				)}</button><span data-purchase-batch-only class="text-muted dlp-purchase-action-notice" aria-live="polite"></span></div>`
			)
			.prependTo(c.$toolbar);
		c.$purchaseActions.on("click.dlpPurchaseAction", "[data-purchase-action]", (event) => {
			const action = event.currentTarget.dataset.purchaseAction;
			if (action === "batch") return c.setPurchaseBatchMode(!selecting(c));
			if (action === "shipment")
				return root.DeepLinkERPPurchaseWorkflow?.openShipmentPicker();
			return c.runPurchaseAction(action);
		});
		scopeChanged(c);
		selectionChanged(c);
	}
	const onPayload = provider.onPayload;
	provider.onPayload = (c) => {
		onPayload?.(c);
		selectionChanged(c);
	};
	const grid = engine.create({
		doctype: "Purchase Order",
		purchaseChrome: true,
		requiredColumn: "receipt_action",
		purchaseTypeField: provider.orderScopes ? null : "name",
		mainFilterFields: ["search", "company", "purchase_type", "status"],
		onMount: (c) => {
			c.setPurchaseBatchMode = (enabled) => {
				c.purchaseBatchMode = enabled && !isOA(c);
				clearSelection(c);
				c.list.render_list();
				selectionChanged(c);
			};
			engine.mountRowDetails(c, {
				rows: () => c.providerRows,
				load: (doc) =>
					doc.row_type === "oa_request" ? readSourceItems(c, doc) : doc.order_progress,
				keyOf: detailKey,
				revision: detailRevision,
				canExpand: (doc) => canExpand(c, doc),
				canExpandAll: (doc) => doc.row_type === "purchase_order",
				expandLabel: "展开订单明细",
				active: () => engineRoute(c),
			});
			if (!c.rowDetailKey)
				c.toggleRowDetails = c.expandAllRowDetails = () =>
					c.root.frappe.msgprint({
						message: t("采购列表已更新，请刷新页面后查看明细。"),
						primary_action: {
							label: t("刷新"),
							action: () => c.root.location.reload(),
						},
					});
		},
		dismissInitialOnboarding: true,
		keepColumnHeader: true,
		columns: COLUMNS,
		defaultColumns: provider.defaultColumns,
		provider,
		providerSelectable: (doc) => doc.row_type === "purchase_order",
		computedFields: ["receipt_action", "order_settled", "order_unpaid"],
		moneyPrecision: 2,
		onRequestStart: startRequest,
		onPageChange: pageChanged,
		onScopeChange: scopeChanged,
		onSelectionChange: selectionChanged,
		mountControls: mount,
		renderHeader: (c) => `<table class="dlp-purchase-table">${header(c)}</table>`,
		renderRow: row,
		renderTable: table,
		afterRender: (c) => {
			selectionChanged(c);
			orderLayout(c);
		},
		onRouteChange: orderLayout,
		controllerKey: "dlpPurchaseOrderGrid",
		routeClass: "dlp-purchase-order-grid-active",
		freezeUntil: "supplier_name",
		moneySummary: true,
		numbers: ["grand_total", "advance_paid", "per_received", "per_billed"],
		dates: ["transaction_date", "schedule_date"],
		quickFields: ["company", "status", "advance_payment_status"],
		searchFields: ["name", "supplier_name", "project"],
		extraFields: ["supplier", "party_account_currency", "docstatus"],
		optionLabels: {
			progress_phase: {
				supplier_unpaid: "供应商未付",
				internal_unsettled: "内部待结算",
				factory_pending: "工厂待入库",
			},
		},
		controls: [
			{ fieldname: "search", fieldtype: "Data", label: t("订单 / 审批 / 供应商 / 物料") },
			{
				fieldname: "from_date",
				fieldtype: "Date",
				label: t("订单开始日期"),
				permission_field: "transaction_date",
			},
			{
				fieldname: "to_date",
				fieldtype: "Date",
				label: t("订单结束日期"),
				permission_field: "transaction_date",
			},
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: t("采购付款公司"),
			},
			{ fieldname: "status", fieldtype: "Select", label: t("订单状态") },
			{
				fieldname: "beneficiary_company",
				fieldtype: "Link",
				options: "Company",
				label: t("最终归属公司"),
				permission_field: "company",
			},
			{
				fieldname: "progress_phase",
				fieldtype: "Select",
				label: t("进度阶段"),
				permission_field: "name",
				options: "\nsupplier_unpaid\ninternal_unsettled\nfactory_pending",
				emptyLabel: t("全部进度"),
			},
			{
				fieldname: "review_only",
				fieldtype: "Check",
				label: t("待核对"),
				permission_field: "name",
			},
		],
	});
	function engineRoute(c) {
		const route = c.root.frappe.get_route?.() || [];
		return String(route[0]).toLowerCase() === "list" && route[1] === "Purchase Order";
	}
	if (typeof module === "object" && module.exports) module.exports = grid;
	root.DeepLinkERPPurchaseOrderGrid = grid;
	grid.install(root);
})(typeof globalThis !== "undefined" ? globalThis : this);
