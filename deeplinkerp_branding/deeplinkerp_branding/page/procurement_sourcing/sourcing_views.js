/* Shared display and the requisition queue; included by the standard Page. */
function button(act, label, { key, offer, primary = false, extra = "" } = {}) {
	return `<button type="button" class="btn btn-${primary ? "primary" : "default"} btn-sm"
		data-act="${act}"${key == null ? "" : ` data-key="${esc(key)}"`}${
		offer == null ? "" : ` data-offer="${esc(offer)}"`
	} ${extra}>${esc(label)}</button>`;
}

function notice(text) {
	return `<p class="src-notice" role="status">${esc(text)}</p>`;
}
function retryRead() {
	return notice(failed) + button("retry", t("重试", "Reintentar"));
}
function backLink(suffix = "") {
	if (approvalDesk) return "";
	return `<a class="src-back" href="/desk/${route}${suffix}">‹ ${
		suffix ? t("返回归档", "Volver al archivo") : t("返回采购台账", "Volver al registro")
	}</a>`;
}

function number(value, fixedDecimals, maxDecimals = fixedDecimals ?? 9) {
	if (value == null || value === "" || !Number.isFinite(Number(value))) return "—";
	return Number(value).toLocaleString(es ? "es-MX" : "zh-CN", {
		minimumFractionDigits: fixedDecimals ?? 0,
		maximumFractionDigits: maxDecimals,
	});
}

function quantitySummary(lines, field = "qty") {
	if (!lines?.length) return "";
	const units = new Map(),
		codes = new Set();
	let missing = false;
	for (const line of lines) {
		if (line.item_code) codes.add(line.item_code);
		const value = line[field],
			unit = line.uom;
		if (value == null || value === "" || !Number.isFinite(Number(value)) || !unit) {
			missing = true;
			continue;
		}
		units.set(unit, (units.get(unit) || 0) + Number(value));
	}
	const parts = [...units].map(([unit, value]) => number(value) + " " + esc(unit));
	if (missing) parts.push(t("有数量或单位待核", "Hay cantidades o unidades por verificar"));
	const sku = codes.size
		? t(`${number(codes.size)} 个 SKU`, `${number(codes.size)} SKU`) + " · "
		: "";
	return sku + t("合计 ", "Total ") + parts.join(" / ");
}

function quantityFooter(lines) {
	return lines?.length > 1 ? `<div class="src-qty-total">${quantitySummary(lines)}</div>` : "";
}

function money(rate, currency, maxDecimals = 2) {
	const amount = number(rate, 2, maxDecimals);
	return `${amount === "—" ? t("金额待核", "Importe pendiente") : amount} ${esc(
		currency || t("币种待核", "moneda por confirmar")
	)}`;
}

function table(headings, rows, cls = "") {
	return `<div class="src-scroll"><table class="src-table ${cls}"><thead><tr>${headings
		.map(
			(label) =>
				`<th scope="col"${label?.numeric ? ' class="src-num"' : ""}>${esc(
					label?.text ?? label
				)}</th>`
		)
		.join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function badge(text, color = "gray") {
	return `<span class="indicator-pill ${color}">${esc(text)}</span>`;
}

function demandState(doc) {
	return doc.ding_stage === "ready"
		? "NotSubmitted"
		: doc.demand_approval?.state || doc.demand_state;
}

function beforeApproval(doc) {
	const state = demandState(doc);
	return Boolean(state && state !== "Approved");
}

function submitDemandButton(action, key) {
	if (!submitActions.includes(action)) return "";
	return button(action, submitDemandLabel, { key, primary: !key });
}

function statusTag(doc, quoted = doc.quoted_count, total = doc.line_count) {
	const dingStages = {
		history: t("已归档", "Archivada"),
		subcontract: t("委外加工", "Maquila"),
		mixed: t("货物与服务 · 待拆分", "Bienes y servicios · por separar"),
		service: t("其他服务 / 费用", "Servicios y gastos"),
		unclassified: t("类别待核", "Tipo por confirmar"),
	};
	if (dingStages[doc.ding_stage]) return badge(dingStages[doc.ding_stage]);
	const state = demandState(doc);
	if (state === "NotSubmitted") return badge(...ledgerStages().submit);
	if (state === "Pending") return badge(...ledgerStages().demand);
	if (state === "Returned") return badge(t("需求已退回", "Requisición devuelta"), "orange");
	if (!doc.eligible && doc.status !== "Ordered")
		return badge(t("来源已失效", "Origen no vigente"), "orange");
	if (doc.agency && ["Sourcing", "Rejected"].includes(doc.status)) {
		const [stage] = nextStep(doc);
		if (["internal", "confirmBU", "negotiate", "confirmedBU"].includes(stage))
			return badge(...ledgerStages()[stage]);
	}
	switch (doc.status) {
		case "Sourcing":
			if (total == null || quoted == null) return badge(t("询价中", "En cotización"));
			if (!Number(total)) return badge(t("待补明细", "Sin partidas"), "orange");
			if (!Number(quoted)) {
				const label =
					doc.source_type === "OA" && doc.source_priced_count > 0
						? t("原单有价，待核报价", "Con precio de origen, por validar")
						: t("待报价", "Por cotizar");
				return badge(label, "orange");
			}
			return Number(quoted) < Number(total)
				? badge(t("部分待报价", "Cotización parcial"), "orange")
				: badge(t("待选供应商", "Por seleccionar"), "blue");
		case "Pending Approval":
			return badge(...ledgerStages().award);
		case "Approved":
			return badge(t("待建订单", "Por generar orden"), "green");
		case "Rejected":
			return badge(t("已退回比价", "Devuelta a cotización"), "orange");
		case "Ordered":
			return badge(t("已转订单", "Con orden"), "green");
		default:
			return badge(doc.status);
	}
}

function previewReviewers(doc, stage = "demand") {
	const reviewers = stage === "award" ? doc.award_preview : doc.approval_flow?.reviewers;
	const names = reviewers?.filter(Boolean).join(es ? ", " : "、");
	if (stage === "award" && doc.unit && !doc.service && reviewers?.length > 1) {
		return t("审批人（任一人通过即可）", "Aprobación (basta una persona)") + " · " + names;
	}
	return names ? t("预计可审", "Podrán aprobar") + " · " + names : "";
}

function trackNodes(doc) {
	const orders = doc.orders || [],
		facts = orders.map((o) => o.receiving).filter(Boolean);
	const batches = facts.flatMap((f) => f.batches);
	const invoices = [
		...facts.flatMap((f) => f.invoices || []),
		...batches.map((b) => ({ name: b.invoice, posted: b.posted })),
	];
	const refs = {
		request: [
			"Material Request",
			doc.source_type === "Material Request" ? [doc.source_name] : [],
		],
		quote: ["Supplier Quotation", doc.quotations || []],
		order: ["Purchase Order", [...orders.map((o) => o.name), doc.order_link && doc.order]],
		receipt: [
			"Purchase Receipt",
			[
				...facts.flatMap((f) => f.receipts || []),
				...batches.map((b) => b.receipt),
				doc.receipt_link && doc.receipt,
			],
		],
		draft: ["Purchase Invoice", invoices.map((i) => i.name)],
		posting: ["Purchase Invoice", invoices.filter((i) => i.posted).map((i) => i.name)],
		payment: ["Payment Entry", facts.flatMap((f) => f.payments || [])],
	};
	return (key, label, step) => {
		const [kind, refsForKey] = refs[key] || ["", []];
		const ids = [...new Set(refsForKey.filter(Boolean))];
		const title = `<b>${label}</b>`;
		if (ids.length === 1 && !(key === "quote" && doc.internal_quote?.v))
			return `<a class="src-step" href="${esc(
				frappe.utils.get_form_link(kind, ids[0])
			)}" title="${esc(ids[0])}">${title}</a>`;
		let html = ids.map((id) => `<div>${trackLink(kind, id)}</div>`).join("");
		if (key === "unit")
			html = batches
				.map(
					(b) =>
						`<div>${trackLink("Purchase Receipt", b.receipt)} · ${esc(b.unit)} · ${esc(
							batchState(b.status)
						)} ${esc(b.reason)}</div>`
				)
				.join("");
		const personal =
			approvalDesk &&
			((key === "request" &&
				(doc.source_url || doc.lines || doc.item_preview) &&
				!doc.batch_status) ||
				(key === "review" &&
					(doc.approval_flow?.review ||
						step?.active ||
						doc.oa_status ||
						(doc.trail?.length && !doc.batch_status))) ||
				(key === "quote" &&
					(doc.internal_quote?.v ||
						doc.offers?.length ||
						doc.approval_flow?.selection ||
						doc.approval_flow?.award)) ||
				((key === "receipt" || key === "unit") && doc.receipt));
		if (!personal && !html) return title;
		return (
			`<button type="button" class="src-step" data-act="track_open" data-key="${key}" aria-haspopup="dialog">${title}</button>` +
			`<template>${html}</template>`
		);
	};
}

function openTrackNode(target, doc) {
	const key = target.dataset.key,
		flow = doc?.approval_flow || {};
	let content = target.nextElementSibling.innerHTML;
	if (doc && (!content || key === "quote")) {
		const source = doc.source_ref
			? originalApproval(doc)
			: doc.source_url && doc.folio
			? originalApproval({ ...doc, source_ref: { business_id: doc.folio } })
			: "";
		const heading = `<div>${esc(doc.title || doc.folio || doc.name)} ${source}</div>`;
		if (key === "request")
			content =
				heading +
				(doc.item_preview
					? lineTable({
							source_type: "OA",
							ding_stage: "comparison",
							lines: doc.item_preview,
					  })
					: approvalDemandLines(doc));
		if (key === "review")
			content =
				heading +
				flowEvent(flow.sent, t("提交人", "Solicitante") + " · ") +
				flowEvent(flow.review, t("审批人", "Responsable") + " · ") +
				(doc.demand_approval?.reason ? notice(doc.demand_approval.reason) : "") +
				(doc.trail
					?.filter((e) => ["demand-review", "ledger_oa", "maquila"].includes(e.mode))
					.map((e) => `<div>${esc(signatureLabel(e))} · ${esc(e.at)}</div>`)
					.join("") || "") +
				(flow.reviewers?.length ? notice(flow.reviewers.join(" / ")) : "") +
				(doc.oa_node ? notice(doc.oa_node) : "");
		if (key === "quote")
			content =
				heading +
				flowEvent(flow.selection) +
				flowEvent(flow.award) +
				content +
				[...(doc.internal_history || []), doc.internal_quote]
					.filter((q) => q?.v)
					.map((q) => agencyQuote(q, doc.agency || doc))
					.join("") +
				(doc.offers?.length ? comparison({ ...doc, actions: [] }, doc.offers) : "");
		if (key === "unit" || key === "receipt")
			content =
				`<div>${esc(doc.receipt)} · ${esc(
					batchState(doc.batch_status || "Pending")
				)}</div>` + receiptFacts(doc);
	}
	if (!content) return;
	const dialog = new frappe.ui.Dialog({
		title: target.textContent,
		size: "large",
		fields: [{ fieldtype: "HTML", fieldname: "context" }],
	});
	dialog.fields_dict.context.$wrapper.html(
		`<div class="dlp-sourcing src-node-docs">${content}</div>`
	);
	dialog.show();
}

function procurementTrack(doc, steps, detail = "") {
	const service = doc.service || doc.purchase_type === "Service";
	const orders = (doc.orders || [])
		.filter((o) => o.receiving)
		.map((o) =>
			doc.previewOnly ? { ...o, receiving: { ...o.receiving, trade_payable: false } } : o
		);
	if (doc.status === "Ordered" && orders.length) {
		Object.assign(
			steps,
			fulfilmentSteps(
				orders,
				service,
				doc.orders_partial ? null : doc.order_count ?? doc.orders.length
			)
		);
	}
	const kind = doc.batch_status
		? "DLP Purchase Acceptance"
		: doc.mode === "maquila"
		? "DLP Maquila Request"
		: doc.mode === "ledger_oa" || /^OA-(REQ|HISTORY)-/.test(doc.name)
		? "OA Purchase Request"
		: "DLP Sourcing Request";
	return progressBar(
		kind,
		doc.name,
		service,
		steps,
		trackNodes(doc),
		fulfilmentDetails(orders, service, doc.trail ? trackLink : nativeLink) + detail
	);
}

function commercialFacts(doc, flow) {
	const edit = doc.actions?.includes("set_trade_payment");
	const label = flow.payment_label || (edit ? t("待确认", "Por confirmar") : "");
	const contract = flow.contract;
	const url =
		"/api/method/deeplinkerp_branding.services.procurement_contracts.download?kind=Demand&part=original&name=" +
		encodeURIComponent(doc.name);
	const file = contract?.filename;
	const facts = [];
	if (label)
		facts.push(`<span>${t("付款条件", "Condiciones de pago")} · <b>${esc(label)}</b>
		${edit ? button("set_trade_payment", t("修改", "Editar")) : ""}</span>`);
	if (file)
		facts.push(`<span>${t("合同原件", "Contrato original")} ·
		<a href="${esc(url)}&amp;preview=1" target="_blank" rel="noopener">${esc(file)}</a>
		<a href="${esc(url)}" download>${t("下载", "Descargar")}</a></span>`);
	else if (contract?.choice === "No") facts.push(`<span>${t("无合同", "Sin contrato")}</span>`);
	return facts.length ? `<div class="src-commercial">${facts.join("")}</div>` : "";
}

function approvalFlow(doc) {
	if (doc.service?.executing_unit) return internalServiceFlow(doc);
	const flow = doc.approval_flow;
	if (!flow || (doc.ding_stage && doc.ding_stage !== "ready")) return "";
	const demand = demandState(doc);
	const [stage] = nextStep(doc);
	const returned = stage === "returned";
	const award = stage === "award";
	const ordered = doc.status === "Ordered";
	const current =
		stage === "submit"
			? "request"
			: stage === "demand" || demand === "Returned"
			? "review"
			: ordered || stage === "order"
			? "order"
			: "quote";
	const buyers = (flow.buyers || []).filter(Boolean).join(es ? ", " : "、");
	const mode = assignmentLabel(flow);
	const names = (flow.reviewers || []).filter(Boolean).join(es ? ", " : "、");
	const states = ledgerStages();
	const steps = {
		request: { done: flow.sent && current !== "request", fact: flow.sent },
		review: { done: flow.review && demand === "Approved", fact: flow.review },
		quote: {
			done: flow.award && current === "order",
			fact: flow.selection,
			extra: flowEvent(flow.award, t("选商审批", "Aprobación de proveedor") + " · "),
		},
		order: { done: ordered, state: ordered ? states.ordered[0] : "" },
	};
	if (!ordered)
		Object.assign(steps[current], { active: true, returned, state: states[stage][0] });
	let note = "";
	if (doc.demand_approval?.incomplete)
		note = t(
			"请先补全采购用途、物料、数量和单位。",
			"Completa el uso, el artículo, la cantidad y la unidad."
		);
	else if (stage === "submit") note = previewReviewers(doc);
	else if (demand === "Pending" || award) {
		if (names)
			note =
				(flow.reviewers.length > 1
					? t("审批人（任一人）", "Puede aprobar cualquiera")
					: t("审批人", "Responsable")) +
				" · " +
				names;
		else if (award && !doc.group_request)
			note = t(
				"采购经理审批 · 未指定个人",
				"Gerencia de compras · Sin asignación individual"
			);
	}
	const facts = [];
	if (mode) facts.push(esc(mode));
	if (buyers && buyers !== flow.selection?.name)
		facts.push(t("经办人", "Compras") + " · " + esc(buyers));
	if (flow.sales_order) {
		const crm =
			flow.crm_order_no && !doc.title?.includes(flow.crm_order_no)
				? esc(flow.crm_order_no) + " · "
				: "";
		facts.push(
			t("销售订单", "Pedido de venta") +
				" · " +
				crm +
				(doc.trail ? trackLink : nativeLink)("Sales Order", flow.sales_order)
		);
	}
	if (note) facts.push(esc(note));
	return procurementTrack(
		doc,
		steps,
		commercialFacts(doc, flow) +
			(facts.length
				? `<div class="src-facts">${facts
						.map((value) => `<span>${value}</span>`)
						.join("")}</div>`
				: "")
	);
}

function reviewLink(name) {
	return `<a class="btn btn-sm btn-primary" href="/desk/${route}/${encodeURIComponent(
		name
	)}/demand-review">${t("审批", "Revisar")}</a>`;
}

function originalApproval(doc) {
	const number = doc.source_ref?.business_id;
	if (!number) return t("审批号待核", "Folio por confirmar");
	return (
		globalThis.DeepLinkERPPurchaseWorkflow?.approvals(
			[{ number, approval_url: doc.source_url }],
			t("钉钉原单", "Original de DingTalk")
		) || esc(number)
	);
}

function requestTitle(doc) {
	return (
		doc.item_preview?.[0]?.item_name ||
		doc.lines?.[0]?.display_name ||
		doc.first_item_name ||
		doc.title ||
		(doc.source_type === "Material Request" && doc.source_name) ||
		title
	);
}

function previewItems(row, href) {
	const items = row.item_preview || [];
	if (!items.length) return `<a href="${esc(href)}">${esc(requestTitle(row))}</a>`;
	const lines = items.map((line) => {
		const label =
			line.item_name ||
			line.item_code ||
			line.specification ||
			t("未填写物料名", "Sin nombre de artículo");
		const extra = [line.item_code, line.specification || line.source_specification]
			.filter((value) => value && value !== label)
			.join(" · ");
		return `<span class="src-item"><span><strong>${esc(label)}</strong>${
			extra ? `<small title="${esc(extra)}">${esc(extra)}</small>` : ""
		}</span>
			<span class="src-num">${quantity(line)}</span></span>`;
	});
	const total =
		row.line_count > items.length
			? `<small>${t(
					`共 ${number(row.line_count)} 行`,
					`${number(row.line_count)} partidas en total`
			  )}</small>`
			: "";
	return `<a class="src-items" href="${esc(href)}">${lines.join("")}${total}</a>`;
}

function pagination(start, more, archiveSize) {
	const controls =
		start || more
			? `
		${button("prev", t("上一页", "Anterior"), { extra: start ? "" : "disabled" })}
		<span>${number(start / (archiveSize || pageSize) + 1)}</span>
		${button("next", t("下一页", "Siguiente"), { extra: more ? "" : "disabled" })}`
			: "";
	if (!archiveSize && !controls) return "";
	return `<div class="src-pagination">${
		archiveSize ? pageSizeSelect(archiveSize) : ""
	}${controls}</div>`;
}

function itemParts(line) {
	const code =
		line.goods_type === "Service"
			? null
			: "display_code" in line
			? line.display_code
			: line.item_code;
	const spec = line.display_specification || line.specification;
	const label =
		line.display_name ||
		line.item_name ||
		line.source?.item_name ||
		code ||
		spec ||
		t("未填写物料名", "Sin nombre de artículo");
	const details =
		line.goods_type === "Service" && spec?.startsWith(label + " · ")
			? spec.slice(label.length + 3)
			: spec;
	const record =
		line.origin === "Supplement"
			? `<small>${t("采购补录", "Captura de compras")}: ${esc(line.recorded_by)} · ${esc(
					line.recorded_at
			  )}</small>`
			: "";
	return {
		label,
		code: code !== label ? code : "",
		details: details !== label ? details : "",
		record,
	};
}

function itemLabel(line, variants = null) {
	const { label, code, details, record } = itemParts(line);
	return `<b>${esc(label)}</b>
		${code ? `<small>${esc(code)}</small>` : ""}
		${details && !variants ? `<small>${esc(details)}</small>` : ""}${record}`;
}

function unitLabel(line) {
	return esc(line.uom || t("单位待核", "unidad por confirmar"));
}
function quantity(line) {
	return `${number(line.qty)} ${unitLabel(line)}`;
}
function expired(offer) {
	return Boolean(offer.valid_until && offer.valid_until < frappe.datetime.get_today());
}
function validOffer(offer) {
	return Boolean(
		!offer.inactive &&
			!offer.superseded &&
			offer.supplier &&
			offer.currency &&
			Number(offer.rate) > 0 &&
			!expired(offer)
	);
}

function recodeButton(line) {
	return line.can_recode
		? " " +
				button(
					"correct_material_code",
					line.editing ? t("撤销", "Deshacer") : t("改码", "Cambiar código"),
					{ key: line.key }
				)
		: "";
}

function codeCell(line, index) {
	if (line.item_code && !line.editing)
		return `<td></td><td class="src-line-code">${esc(line.item_code)}${recodeButton(
			line
		)}</td>`;
	const label = t(`第 ${index + 1} 行物料编码`, `Código de la partida ${index + 1}`);
	return `<td class="src-code-mode"><select class="form-control" data-mode="${index}" disabled
		aria-label="${t(`第 ${index + 1} 行配码方式`, `Asignación de la partida ${index + 1}`)}">
		<option value="existing">${t("选择编码", "Elegir código")}</option>
		<option value="new">${t("新建普通物料", "Nuevo artículo")}</option>
		</select></td><td class="src-line-code src-code-cell">
		${
			line.editing
				? `<div data-recode-row><span>${esc(line.item_code)}</span>${recodeButton(
						line
				  )}</div>`
				: ""
		}<div>
		<input class="form-control" data-code="${index}" aria-label="${label}" autocomplete="off" spellcheck="false"
			placeholder="${t("输入或粘贴", "Escribe o pega")}" maxlength="140" disabled>
		<span data-result></span></div><small data-info hidden></small>
		<section data-new-fields hidden>
			<label hidden>${t(
				"补充规格",
				"Especificación adicional"
			)}<input type="text" class="form-control" data-distinct maxlength="140"
				placeholder="${t("例如厚度 2 mm", "Ej. espesor de 2 mm")}"></label>
			<span>${t("新物料组", "Grupo del artículo nuevo")}</span><div data-group></div>
		</section></td>`;
}

function correctLine(doc, line) {
	if (!line.item_code && canCode(doc) && line.qty && line.uom) return "";
	if (doc.actions.includes("confirm_item") && !line.item_code)
		return button("confirm_item", t("确认编码", "Confirmar código"), { key: line.key });
	return ["Sourcing", "Rejected"].includes(doc.status) && doc.actions.includes("correct_request")
		? button(
				"correct_request",
				line.can_recode
					? doc.source_type === "OA" && line.source?.qty > 0
						? t("单位", "Unidad")
						: t("数量 / 单位", "Cantidad / unidad")
					: t("编辑", "Editar"),
				{ key: line.key }
		  )
		: "";
}

function lineTable(doc, editable = false, inline = false) {
	const fromOA = doc.source_type === "OA";
	const showQuotes = !doc.ding_stage && !beforeApproval(doc);
	const parts = doc.lines.map(itemParts);
	const variants = tradeColumns(doc.purchase_type, doc.lines);
	const withCode = inline || (!doc.service && parts.some((item) => item.code));
	const withSpec = parts.some((item) => item.details);
	const headings = [doc.service ? t("服务内容", "Servicio") : t("物料名称", "Artículo")];
	if (inline) headings.push(t("配码方式", "Asignación"));
	if (withCode) headings.push(t("物料编码", "Código"));
	if (variants) headings.push(...variants.headings);
	else if (withSpec)
		headings.push(doc.service ? t("服务说明", "Descripción") : t("规格", "Especificación"));
	headings.push(
		{ text: t("需求数量", "Cantidad solicitada"), numeric: true },
		t("单位", "Unidad")
	);
	if (fromOA) headings.push({ text: t("原单单价", "Precio en DingTalk"), numeric: true });
	if (showQuotes) headings.push({ text: t("有效报价", "Cotizaciones vigentes"), numeric: true });
	return table(
		headings,
		doc.lines.map((line, index) => {
			const { label, code, details, record } = parts[index];
			const action = editable ? correctLine(doc, line) : "";
			let quotes = "";
			if (showQuotes) {
				const suppliers = new Set(
					doc.offers
						.filter((o) => o.line_key === line.key && validOffer(o))
						.map((o) => o.supplier)
				);
				quotes = `<td class="src-num">${
					suppliers.size
						? number(suppliers.size)
						: badge(t("待报价", "Por cotizar"), "orange")
				}</td>`;
			}
			return `<tr><td class="src-line-name">${esc(label)}${record}${action}</td>
			${
				inline
					? codeCell(line, index)
					: withCode
					? `<td class="src-line-code">${esc(code)}${
							editable ? recodeButton(line) : ""
					  }</td>`
					: ""
			}
			${
				variants
					? variants.cells(index)
					: withSpec
					? `<td class="src-line-spec">${esc(details)}</td>`
					: ""
			}
			<td class="src-num">${number(line.qty)}</td><td>${unitLabel(line)}</td>
			${
				fromOA
					? `<td class="src-num">${
							line.source ? money(line.source.rate, line.source.currency, 9) : "—"
					  }</td>`
					: ""
			}${quotes}</tr>`;
		}),
		"src-lines"
	);
}
