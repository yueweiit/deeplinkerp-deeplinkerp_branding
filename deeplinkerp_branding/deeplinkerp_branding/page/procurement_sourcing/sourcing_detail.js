/* Requisition detail, comparison and awarded native documents. */
function selectedLineCount(picks, currentOnly = false) {
	const keys = new Set(picks.map((p) => p.line.key));
	if (currentOnly)
		for (const { line, offer } of picks) if (!validOffer(offer)) keys.delete(line.key);
	return keys.size;
}

function selectedPicks(doc, offers = doc.offers) {
	const byId = new Map(offers.map((o) => [o.id, o]));
	return doc.lines.flatMap((line) => {
		if (line.splits?.length) {
			if (!line.splits.every((p) => byId.get(p.offer_id)?.line_key === line.key)) return [];
			return line.splits.map((p) => splitPick(line, byId.get(p.offer_id), p.qty));
		}
		const offer = byId.get(line.selected_offer);
		return offer && offer.line_key === line.key ? [{ line, offer }] : [];
	});
}

function detailView(doc) {
	const awaitingApproval = beforeApproval(doc);
	const guided = awaitingApproval;
	if (guided) {
		const commercial = new Set([
			"save_offer",
			"select_offer",
			"submit_selection",
			"decide_selection",
			"reopen_selection",
			"create_draft_orders",
		]);
		doc = { ...doc, actions: doc.actions.filter((action) => !commercial.has(action)) };
	}
	const offers = doc.offers.filter((o) => !o.superseded);
	const visibleOffers = awaitingApproval
		? []
		: offers.concat((doc.inactive_offers || []).map((o) => ({ ...o, inactive: true })));
	const quoted = new Set(offers.filter(validOffer).map((o) => o.line_key)).size;
	const picks = selectedPicks(doc, offers);
	const inline = canCode(doc);
	const start =
		!inline && demandState(doc) === "NotSubmitted"
			? submitDemandButton(doc.actions.find((a) => submitActions.includes(a)))
			: "";
	const subject = requestTitle(doc);
	const count =
		doc.lines.length > 1
			? t(`共 ${number(doc.lines.length)} 行`, `${number(doc.lines.length)} partidas`) +
			  " · " +
			  quantitySummary(doc.lines)
			: "";
	const header = `<div class="src-bar">${backLink(
		doc.ding_stage && doc.ding_stage !== "ready" ? "/history" : ""
	)}<div class="src-actions">${statusTag(doc, quoted, doc.lines.length)}${
		globalThis.DeepLinkProcurementProofs?.button("DLP Sourcing Request", doc.name, true) || ""
	}${start}</div></div>
		<div><h2>${esc(subject)}${count ? " · " + count : ""}</h2>
		${
			doc.title && doc.title !== subject
				? `<div class="src-facts">${esc(doc.title)}</div>`
				: ""
		}<div class="src-facts">
		${
			doc.source_type === "OA"
				? `<span>${t(
						"钉钉审批号",
						"Folio de DingTalk"
				  )}: <span class="src-folio">${originalApproval(doc)}</span></span>`
				: `<span>${esc(sources[doc.source_type] || doc.source_type)}</span>`
		}
		<span>${
			doc.unit
				? "BU · " + esc(doc.unit) + "　" + t("签约公司", "Empresa contratante") + " · "
				: doc.group_request
				? businessUnitLabel + " · "
				: ""
		}${esc(doc.company || t("公司待核", "Empresa por confirmar"))}</span>
		${
			doc.group_request && !doc.unit
				? `<span>${t("需求公司", "Empresa beneficiaria")} · ${esc(
						doc.beneficiary_company
				  )}</span><span>${esc(doc.group_request)}</span>`
				: ""
		}
		${
			doc.actions.includes("set_contracting_company")
				? button(
						"set_contracting_company",
						t("更改签约公司", "Cambiar empresa contratante")
				  )
				: ""
		}
		<span>${t("需要日期", "Fecha requerida")}: ${esc(doc.due_date || "—")}</span></div></div>`;
	if (doc.ding_stage && !inline) {
		return (
			header +
			approvalFlow(doc) +
			sourceEvidence(doc, true) +
			'<div data-message role="status"></div>'
		);
	}
	const canEdit =
		doc.actions.includes("correct_request") && ["Sourcing", "Rejected"].includes(doc.status);
	const canAdd = doc.source_type === "OA" && !doc.lines.some((line) => line.source);
	const corrections =
		canEdit && (canAdd || (!doc.company && !doc.unit))
			? button(
					"correct_request",
					canAdd
						? t("补录采购明细", "Capturar artículos faltantes")
						: t("补全公司", "Asignar empresa")
			  )
			: "";
	const canAssign = canAssignSuppliers(doc);
	const divisible =
		canAssign &&
		doc.lines.some(
			(line) =>
				new Set(
					offers
						.filter((o) => o.line_key === line.key && validOffer(o))
						.map((o) => o.supplier)
				).size > 1
		);
	const assignment = canAssign
		? button(
				"select_offer",
				divisible
					? t("批量选商 / 拆分数量", "Asignar proveedores / dividir cantidades")
					: t("批量选商", "Asignar proveedores"),
				{ key: "assign", primary: true }
		  )
		: "";
	const addOffer =
		doc.lines.length && doc.actions.includes("save_offer")
			? button("save_offer", t("报价", "Cotizar"), { primary: !assignment })
			: "";
	let compare;
	if (!doc.lines.length)
		compare =
			doc.source_type === "OA"
				? sourceEvidence(doc, true)
				: notice(t("尚无采购明细。", "Aún no hay artículos en esta solicitud."));
	else if (!visibleOffers.length) {
		const details = lineTable(
			doc,
			canEdit || doc.actions.includes("correct_material_code"),
			inline
		);
		compare = inline ? details : tradeQuantityView(doc.purchase_type, doc.lines, details);
	} else compare = comparison(doc, visibleOffers);
	const section = `<section><div class="src-bar"><h3>${
		guided && !visibleOffers.length
			? t("采购明细", "Partidas solicitadas")
			: t("供应商报价与比价", "Cotizaciones y comparativa")
	}</h3>
		<div class="src-actions">${corrections}${addOffer}${assignment}</div></div>${
		inline ? codeBar() : ""
	}${compare}
		${
			doc.requires_submitted_quotation && (addOffer || doc.status === "Pending Approval")
				? notice(
						t(
							"选商审批需要已提交的原生供应商报价。",
							"La aprobación requiere cotizaciones de proveedor ya enviadas en ERP."
						)
				  )
				: ""
		}</section>`;
	const evidence = doc.lines.length ? sourceEvidence(doc) : "";
	if (doc.agency && !inline && !guided)
		return (
			header +
			agencyTabs(doc, section, picks) +
			history(doc.audit) +
			'<div data-message role="status"></div>'
		);
	const drawer = doc.source_type === "OA" && header.includes("data-instance=");
	return (
		header +
		serviceFacts(doc) +
		demandPanel(doc) +
		(drawer && evidence ? `<template data-original>${evidence}</template>` : evidence) +
		section +
		(guided && !visibleOffers.length
			? ""
			: decisionSection(doc, picks, !doc.service && visibleOffers.length > 0)) +
		orderLinks(doc) +
		history(doc.audit) +
		'<div data-message role="status"></div>'
	);
}

function trackLink(type, name) {
	return `<a href="${esc(frappe.utils.get_form_link(type, name))}">${esc(name)}</a>`;
}

function nativeLink(type, name) {
	return (
		trackLink(type, name) + (globalThis.DeepLinkProcurementProofs?.button(type, name) || "")
	);
}

function sourceEvidence(doc, open = false) {
	if (doc.source_type === "Manual") return "";
	if (doc.source_type === "Material Request") {
		return `<div class="src-facts">${t("原物料需求", "Solicitud de material de origen")}:
			${nativeLink("Material Request", doc.source_name)}</div>`;
	}
	if (doc.source_type !== "OA") return "";
	const sourceLines = doc.lines
		.filter((line) => line.source)
		.map((line) => ({
			...line.source,
			item_code: line.display_code === null ? null : line.source.item_code,
			item_name: line.source.item_name || (doc.ding_stage ? line.display_name : null),
		}));
	const headings = [
		t("物料名称 / 规格", "Artículo / especificación"),
		t("原数量", "Cantidad original"),
		t("原供应商", "Proveedor de origen"),
		t("原单单价", "Precio en DingTalk"),
	];
	return `<details class="src-box"${open ? " open" : ""}><summary>${t(
		"钉钉原单",
		"Origen en DingTalk"
	)}</summary>
		<div class="src-facts">${t(
			"申请金额（不是供应商报价）",
			"Importe solicitado (no es una cotización)"
		)}:
		${money(doc.requested_amount, doc.currency)}</div>
		${
			sourceLines.length
				? table(
						headings,
						sourceLines.map(
							(line) => `<tr><td>${itemLabel(line)}</td>
			<td>${quantity(line)}</td><td>${esc(
								line.supplier || t("供应商待核", "Proveedor por confirmar")
							)}</td>
			<td>${money(line.rate, line.currency, 9)}</td></tr>`
						)
				  )
				: notice(
						doc.ding_stage
							? t(
									"可在钉钉原单查看申请内容。",
									"Consulta el detalle en la solicitud de DingTalk."
							  )
							: t(
									"没有可直接采用的原单明细。请先核对钉钉原审批，只补录一套已确认的明细。",
									"No hay partidas de origen verificadas. Revisa la aprobación en DingTalk y captura una sola lista confirmada."
							  )
				  )
		}</details>`;
}

function comparison(doc, offers) {
	const groups = new Map(),
		byLine = new Map();
	for (const offer of offers) {
		const k = vendorKey(offer);
		if (!groups.has(k)) groups.set(k, { offer, cells: new Map() });
		const { cells } = groups.get(k);
		if (!cells.has(offer.line_key)) cells.set(offer.line_key, []);
		cells.get(offer.line_key).push(offer);
		if (!byLine.has(offer.line_key)) byLine.set(offer.line_key, []);
		if (validOffer(offer)) byLine.get(offer.line_key).push(offer);
	}
	const columns = Array.from(groups.values());
	const inline = canCode(doc);
	const variants = tradeColumns(doc.purchase_type, doc.lines);
	const headings = [
		doc.service
			? t("服务 / 次数", "Servicio / cantidad")
			: t("物料 / 需求数量", "Artículo / cantidad"),
		...(variants?.headings || []),
		...columns.map(({ offer }) =>
			[
				offer.supplier || t("供应商待核", "Proveedor por confirmar"),
				offer.currency || t("币种待核", "Moneda por confirmar"),
			].join(" · ")
		),
	];
	if (inline) headings.splice(1, 0, t("配码方式", "Asignación"), t("物料编码", "Código"));
	const rows = doc.lines.map((line, i) => {
		const terms = byLine.get(line.key) || [];
		const comparable =
			terms.length > 1 &&
			terms.every((o) => o.unit_extra != null && o.currency === terms[0].currency);
		const lowest = comparable ? Math.min(...terms.map(landedUnit)) : null;
		const cells = columns.map((group) => {
			const cell = group.cells.get(line.key) || [];
			return `<td>${
				cell.length
					? cell.map((o) => offerCell(doc, line, o, lowest)).join("")
					: `<span class="text-muted">${t("未报价", "Sin cotizar")}</span>`
			}</td>`;
		});
		const kind = line.goods_type === "Mould" ? badge(t("模具", "Molde")) : "";
		const requested =
			!line.item_code && line.requested_code
				? `<small>${esc(line.requested_code)}</small>`
				: "";
		return `<tr><th scope="row">${kind}${itemLabel(
			line,
			variants
		)}${requested}<small>${quantity(line)}</small>${
			!inline && doc.actions.includes("correct_material_code") ? recodeButton(line) : ""
		}${correctLine(doc, line)}</th>${inline ? codeCell(line, i) : ""}${
			variants?.cells(i) || ""
		}${cells.join("")}</tr>`;
	});
	const currencies = new Set(offers.map((o) => o.currency).filter(Boolean));
	return (
		table(headings, rows, "src-matrix") +
		(currencies.size > 1
			? notice(
					t(
						"按报价原币显示；未提供换算汇率，不比较不同币种的高低。",
						"Se muestran las monedas originales. Sin tipo de cambio, no se comparan precios entre monedas."
					)
			  )
			: "")
	);
}

function offerCell(doc, line, o, lowest) {
	const part = line.splits?.find((p) => p.offer_id === o.id);
	const selected = Boolean(part) || line.selected_offer === o.id;
	const valid = validOffer(o);
	const landed = valid && o.unit_extra != null ? landedUnit(o) : null;
	const pick = o.inactive
		? badge(t("已失效", "No vigente"), "orange")
		: selected
		? badge(t("已选", "Elegida"), "green")
		: valid && !line.splits?.length && doc.actions.includes("select_offer")
		? button("select_offer", t("选用", "Elegir"), {
				key: line.key,
				offer: o.id,
				extra: `aria-label="${esc(
					t("选用", "Elegir") +
						": " +
						o.supplier +
						" · " +
						(line.item_code || line.item_name) +
						" · " +
						o.currency
				)}"`,
		  })
		: "";
	if (o.monthly) return monthlyFacts(o, pick);
	const subtotal =
		selected && !doc.service
			? `${
					part
						? `<b>${t("分配", "Asignado")} ${quantity({ ...line, qty: part.qty })}</b>`
						: ""
			  }
		<small>${t("未税小计", "Subtotal neto")} · ${money(
					line.qty > 0 ? (part?.qty ?? line.qty) * o.rate : null,
					o.currency
			  )}</small>
		${
			line.selection_reason
				? `<small>${t("选商说明", "Motivo")} · ${esc(line.selection_reason)}</small>`
				: ""
		}`
			: "";
	const details = `
		<small>${
			o.lead_days == null
				? t("交期待核", "Plazo por confirmar")
				: `${number(o.lead_days)} ${t("天", "días")}`
		}</small>
		<small>${
			o.valid_until
				? `${expired(o) ? t("已过期", "Vencida") : t("有效至", "Vigente hasta")} ${esc(
						o.valid_until
				  )}`
				: t("有效期待核", "Vigencia por confirmar")
		}</small>
		<small>${t("单位运杂及关税", "Flete y arancel por unidad")}: ${
		o.unit_extra == null ? t("待核", "Pendientes") : money(o.unit_extra, o.currency, 9)
	}</small>
		<small>${t("到仓估算", "Costo estimado en destino")}: ${
		landed == null ? t("待核", "Pendiente") : money(landed, o.currency, 9)
	}</small>
		${
			o.supplier_quotation && o.quotation_docstatus != null
				? `<small>${nativeLink("Supplier Quotation", o.supplier_quotation)} ·
			${
				[t("草稿", "Borrador"), t("已提交", "Enviada"), t("已取消", "Cancelada")][
					o.quotation_docstatus
				] || "—"
			}</small>`
				: ""
		}
		${o.note ? `<small>${esc(o.note)}</small>` : ""}`;
	const compact = !doc.service && doc.lines.length > 5;
	return `<div class="src-offer"><div><b>${money(o.rate, o.currency, 9)}</b> ${pick}</div>
		${subtotal}${
		lowest !== null && landed === lowest
			? badge(t("同币种最低到仓价", "Menor costo en la misma moneda"), "green")
			: ""
	}
		${
			compact && valid
				? `<details><summary>${t(
						"报价详情",
						"Detalle de la oferta"
				  )}</summary>${details}</details>`
				: details
		}</div>`;
}

function landedUnit(o) {
	return Number((Number(o.rate) + Number(o.unit_extra)).toFixed(9));
}

function decisionSection(doc, picks, compared = false) {
	const editable = ["Sourcing", "Rejected"].includes(doc.status);
	const count = selectedLineCount(picks);
	const current = selectedLineCount(picks, true);
	const variants =
		!compared &&
		tradeColumns(
			doc.purchase_type,
			picks.map((pick) => pick.line)
		);
	const selectedRows = compared
		? []
		: picks.map(
				({ line, offer }, i) => `<tr><td>${itemLabel(line, variants)}</td>${
					variants?.cells(i) || ""
				}<td>${esc(offer.supplier)}</td>
		<td>${quantity(line)}</td><td>${money(offer.rate, offer.currency, 9)}</td>
		<td>${money(line.qty > 0 ? Number(line.qty) * Number(offer.rate) : null, offer.currency)}</td>
		<td>${esc(line.selection_reason || "—")}</td></tr>`
		  );
	const selection = selectedRows.length
		? table(
				[
					doc.service ? serviceTitle() : t("物料", "Artículo"),
					...(variants?.headings || []),
					t("中选供应商", "Proveedor elegido"),
					t("数量", "Cantidad"),
					t("未税单价", "Precio neto"),
					t("未税小计", "Subtotal neto"),
					t("选商说明", "Motivo"),
				],
				selectedRows
		  )
		: "";
	const summary = splitPreview(
		picks,
		(doc.assigned_by_line || picks.some((p) => p.line.allocation_key)) &&
			count === doc.lines.length
	);
	const actions = [];
	const ready =
		doc.lines.length &&
		current === doc.lines.length &&
		(!doc.requires_submitted_quotation ||
			picks.every(({ offer }) => offer.quotation_docstatus === 1));
	if (
		editable &&
		doc.actions.includes("submit_selection") &&
		(!doc.agency || doc.agency.status === "Confirmed")
	)
		actions.push(
			button("submit_selection", t("选商送审", "Enviar selección"), {
				primary: true,
				extra: ready ? "" : "disabled",
			})
		);
	if (doc.status === "Pending Approval" && doc.actions.includes("decide_selection")) {
		actions.push(
			button("decide_selection", t("退回比价", "Devolver a cotización"), { key: "Reject" }),
			button("decide_selection", t("审批通过", "Aprobar selección"), {
				key: "Approve",
				primary: true,
			})
		);
	}
	if (doc.status === "Approved" && doc.actions.includes("create_draft_orders"))
		actions.push(
			button("create_draft_orders", t("生成采购订单草稿", "Generar borradores de compra"), {
				primary: true,
			})
		);
	if (doc.actions.includes("reopen_selection"))
		actions.push(
			button("reopen_selection", t("撤回并重新选价", "Retirar para volver a cotizar"))
		);
	const pending =
		!doc.approval_flow && doc.status === "Pending Approval"
			? notice(
					doc.group_request && !doc.unit
						? t(
								"等待需求公司负责人审批。",
								"Pendiente de autorización por la empresa beneficiaria."
						  )
						: t(
								"等待另一位 ERP 采购经理审批。",
								"Pendiente de aprobación por otra persona con el rol de gerente de compras en ERP."
						  )
			  )
			: "";
	const people = doc.approval_flow
		? ""
		: [
				doc.submitted_by && `${t("提交人", "Envió")}: ${esc(doc.submitted_by)}`,
				doc.decided_by && `${t("审批人", "Revisó")}: ${esc(doc.decided_by)}`,
		  ]
				.filter(Boolean)
				.join(" · ");
	return `<section><div class="src-bar"><h3>${t("选商方案", "Selección de proveedores")}</h3>
		<span class="text-muted">${t("已选行", "Líneas seleccionadas")}: ${editable ? current : count} / ${
		doc.lines.length
	}</span>
		</div>${selection}${summary}${
		people ? `<div class="src-facts">${people}</div>` : ""
	}${pending}<div class="src-actions src-end">${actions.join("")}</div></section>`;
}

function orderLinks(doc) {
	if (!doc.orders.length) return "";
	if (doc.service) return serviceOrders(doc);
	return `<section><h3>${t(
		"关联采购订单",
		"Órdenes de compra vinculadas"
	)}</h3><div class="src-orders">
		${doc.orders
			.map(
				(o) =>
					`<div>${nativeLink("Purchase Order", o.name)} <span class="text-muted">${esc(
						o.supplier
					)} · ${esc(o.currency)}</span> ${
						doc.unit
							? button("ledger_dual", t("采购付款", "Pago de compras"), {
									key: o.name,
							  })
							: ""
					}</div>`
			)
			.join("")}</div></section>`;
}

function history(events) {
	if (!events.length) return "";
	const rows = events
		.slice()
		.reverse()
		.map((event) => {
			const detail = event.details?.reason || event.details?.note || "";
			const action =
				event.details?.decision === "Approve"
					? t("选价通过", "Selección aprobada")
					: event.details?.decision === "Reject"
					? t("退回比价", "Devuelta a cotización")
					: auditLabel(event.action);
			return `<tr><td>${esc(event.at)}</td><td>${esc(event.by)}</td><td>${esc(
				action
			)}</td><td>${esc(detail)}</td></tr>`;
		});
	return `<details class="src-box"><summary>${t("办理记录", "Historial")}</summary>${table(
		[t("时间", "Fecha"), t("操作人", "Responsable"), t("操作", "Acción"), t("说明", "Motivo")],
		rows
	)}</details>`;
}

function auditLabel(action) {
	const labels = {
		trade_payment: t("修改付款条件", "Cambiar condiciones de pago"),
		return_service: t("验收退回", "Servicio devuelto para corrección"),
		create_service: t("发起服务需求", "Solicitud de servicio"),
		service_batch: t("关联成本批次", "Lote de costos vinculado"),
		service_charge: t("更新物流费用关联", "Vínculo del cargo actualizado"),
		service_deposit: t("关联押金凭证", "Póliza de garantía vinculada"),
		submit_demand: t("需求送审", "Solicitud enviada"),
		decide_demand: t("需求审批", "Decisión de solicitud"),
		continue_dingtalk_demand: t("钉钉需求送审", "Solicitud de DingTalk enviada"),
		correct_material_code: t("修改物料编码", "Cambio de código de artículo"),
		create_manual: t("手工发起", "Creación manual"),
		correct_request: t("补全采购资料", "Datos completados"),
		save_offer: t("保存报价", "Cotización guardada"),
		assign_suppliers: t("按行选商", "Proveedores por partida"),
		select_offer: t("选用报价", "Cotización elegida"),
		submit_selection: t("提交选价", "Selección enviada"),
		reassign_award: t("调整选商审批人", "Cambio de responsables de aprobación de proveedor"),
		decide_selection: t("选价审批", "Decisión de selección"),
		create_draft_orders: t("生成草稿", "Borradores generados"),
		reopen_selection: t("撤回选商方案", "Selección retirada"),
		"Demand corrected": t("补全采购资料", "Datos de compra completados"),
		"Source admitted": t("接收需求", "Solicitud recibida"),
		"Source refreshed": t("来源已更新", "Origen actualizado"),
		"Source observed": t("核对来源", "Origen revisado"),
		"Source display updated": t("更新原单资料", "Datos de origen actualizados"),
	};
	return labels[action] || action;
}
