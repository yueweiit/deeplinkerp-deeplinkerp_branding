/* Group goods, beneficiary approval and verified item numbering use the existing Desk components. */
async function groupApi(path, args = {}, type = "POST") {
	const result = await frappe.call({
		method: "deeplinkerp_branding.services." + path,
		args,
		type,
	});
	if (result.exc || result.message == null) throw new Error(path);
	return result.message;
}

async function oaProxyHistory(start = 0) {
	const data = await groupApi("procurement_oa_review.proxy_history", { start }, "GET");
	const items = data.rows.map(
		(r) => `<tr><td><strong>${esc(r.folio)}</strong><small class="d-block text-muted">${esc(
			String(r.at).slice(0, 19)
		)}</small>
		${
			r.check
				? button("oa_receipt", t("核对回执", "Consultar resultado"), { key: r.check })
				: ""
		}</td><td>${esc(r.text)}</td></tr>`
	);
	const contents = items.length
		? table(
				[
					t("钉钉审批号 / 时间", "Solicitud / Fecha"),
					t("代审批记录", "Historial de suplencias"),
				],
				items
		  )
		: notice(t("暂无代审批记录", "Sin suplencias registradas"));
	const dialog = new frappe.ui.Dialog({
		title: t("代审批记录", "Historial de suplencias"),
		size: "large",
		fields: [{ fieldtype: "HTML", fieldname: "context" }],
		primary_action_label: data.more ? t("下一页", "Siguiente") : t("关闭", "Cerrar"),
		primary_action() {
			dialog.hide();
			if (data.more) return oaProxyHistory(start + 30);
		},
		...(start
			? {
					secondary_action_label: t("上一页", "Anterior"),
					secondary_action() {
						dialog.hide();
						return oaProxyHistory(start - 30);
					},
			  }
			: {}),
	});
	const body = dialog.fields_dict.context.$wrapper;
	body.html(`<div class="dlp-sourcing sl-oa-review">${contents}</div>`);
	body[0].addEventListener("click", async (event) => {
		const check = event.target.closest('[data-act="oa_receipt"]');
		if (!check || check.disabled) return;
		check.disabled = true;
		try {
			const result = await groupApi("procurement_oa_review.check_proxy_receipt", {
				name: check.dataset.key,
			});
			if (result.state === "confirmed") {
				dialog.hide();
				return oaProxyHistory(start);
			}
			dialog.set_alert(
				t(
					"尚未核实代审批回执，请查看钉钉原单，勿重复提交。",
					"Resultado sin verificar. Consulta DingTalk sin volver a enviar."
				),
				"warning"
			);
		} finally {
			check.disabled = false;
		}
	});
	dialog.show();
}

async function oaReview(desk, name) {
	const entry = desk.ledger.find((e) => e.row.name === name && e.task === "ledger_oa");
	if (!entry || desk.busy) return;
	const target = globalThis.DeepLinkERPPurchaseWorkflow?.approvalTarget?.(
		entry.folio,
		entry.row.source_url
	);
	const link = target
		? `<a href="${esc(target.href)}" target="_blank" rel="noopener noreferrer">${t(
				"钉钉原单",
				"Original en DingTalk"
		  )} ↗</a>`
		: "";
	const revision = desk.revision;
	const here = () => revision === desk.revision && frappe.get_route()[0] === route;
	const proxy = entry.row.oa_proxy_for;
	const yes = proxy
		? t("代为同意当前节点", "Aprobar este paso en suplencia")
		: t("同意当前节点", "Aprobar este paso");
	const no = proxy
		? t("代为拒绝本次申请", "Rechazar la solicitud en suplencia")
		: t("拒绝本次申请", "Rechazar la solicitud");
	const stale = t(
		"审批人、节点或原单已变化，请刷新台账核对。",
		"La tarea o solicitud cambió. Actualiza el registro."
	);
	const unsure = t(
		"审批结果待核实，请查看钉钉原单，勿重复提交。",
		"Resultado pendiente. Consulta el original en DingTalk sin volver a enviar."
	);
	let token,
		sent = false,
		closed = false;
	const dialog = new frappe.ui.Dialog({
		title:
			(proxy
				? t("管理员代审批", "Aprobación en suplencia")
				: t("采购审批", "Aprobación de compra")) +
			" · " +
			esc(entry.folio),
		size: "large",
		fields: [
			{ fieldname: "context", fieldtype: "HTML" },
			{
				fieldname: "decision",
				fieldtype: "Select",
				options: ["", yes, no],
				reqd: 1,
				label: t("审批决定", "Decisión"),
			},
			{
				fieldname: "reason",
				fieldtype: "Small Text",
				reqd: proxy ? 1 : 0,
				label: proxy
					? t("代审批原因", "Motivo de la suplencia")
					: t("审批意见（拒绝时必填）", "Comentario (obligatorio al rechazar)"),
			},
		],
		onhide: () => {
			closed = true;
		},
		primary_action_label: proxy
			? t("确认代审批并同步钉钉", "Confirmar suplencia en DingTalk")
			: t("确认并同步钉钉", "Confirmar y sincronizar con DingTalk"),
		async primary_action(values) {
			if (sent || closed || !token || !here() || ![yes, no].includes(values.decision))
				return;
			const reason = (values.reason || "").trim();
			if (proxy && !reason)
				return dialog.set_alert(
					t("请填写代审批原因。", "Indica el motivo de la suplencia."),
					"warning"
				);
			if (proxy && reason.length > 800)
				return dialog.set_alert(
					t("代审批原因最多 800 字。", "El motivo admite hasta 800 caracteres."),
					"warning"
				);
			if (values.decision === no && !reason)
				return dialog.set_alert(
					t("请填写拒绝原因。", "Indica el motivo del rechazo."),
					"warning"
				);
			if (reason.length > 1024)
				return dialog.set_alert(
					t("审批意见最多 1024 字。", "El comentario admite hasta 1024 caracteres."),
					"warning"
				);
			sent = true;
			dialog.get_primary_btn().prop("disabled", true);
			let result;
			try {
				result = await groupApi("procurement_oa_review.decide", {
					name,
					revision: token,
					decision: values.decision === yes ? "agree" : "refuse",
					reason,
				});
			} catch {
				result = { state: "checking" };
			}
			if (result.state === "confirmed") {
				dialog.hide();
				frappe.show_alert({
					message: t(
						"当前节点已处理，钉钉已确认。",
						"DingTalk confirmó la decisión de este paso."
					),
					indicator: "green",
				});
			} else {
				const msg =
					{
						changed: stale,
						rejected: t(
							"钉钉未接受本次审批，请打开原单核对。",
							"DingTalk no aceptó la decisión. Consulta el original."
						),
						unavailable: t(
							"无法核对钉钉节点，未提交。",
							"No se pudo verificar el paso. No se envió la decisión."
						),
					}[result.state] || unsure;
				if (closed) frappe.show_alert({ message: msg, indicator: "orange" });
				else dialog.set_alert(msg, "warning");
			}
			if (here()) await desk.show();
		},
	});
	const body = dialog.fields_dict.context.$wrapper;
	dialog.get_primary_btn().prop("disabled", true);
	body.html(`<div class="src-bar">${loading} ${link}</div>`);
	dialog.show();
	desk.busy = true;
	try {
		const data = await groupApi("procurement_oa_review.get_review", { name }, "GET");
		if (closed || !here()) return;
		const row = data.row;
		if (
			data.state === "changed" ||
			(row &&
				(row.oa_task !== entry.row.oa_task || (row.oa_proxy_for || "") !== (proxy || "")))
		) {
			body.html(`${notice(stale)}${link}`);
			return await desk.show();
		}
		if (data.state !== "ready" || !row || !data.revision) throw new Error("review");
		body.html(`<div class="dlp-sourcing sl-oa-review">
			<div class="src-bar"><strong>${esc(row.company)} · ${money(
			row.requested_amount,
			row.currency
		)}</strong>${link}</div>
			${
				proxy
					? `<div class="src-facts"><strong>${t(
							"原审批人",
							"Responsable original"
					  )} · ${esc(proxy)}</strong>
				${t(
					"钉钉仍显示原审批人，审批意见会注明 Administrator 代审及原因。",
					"DingTalk mantiene al responsable original. El comentario identifica a Administrator y el motivo de la suplencia."
				)}</div>`
					: ""
			}
			<div class="src-facts">${badge(row.oa_node, "orange")} ${esc(row.applicant)} · ${esc(
			String(row.requested_at || "").slice(0, 10)
		)}</div>
			${row.title ? `<p>${esc(row.title)}</p>` : ""}${lineTable({
			...row,
			lines: row.item_preview,
		})}</div>`);
		token = data.revision;
		dialog.get_primary_btn().prop("disabled", false);
	} catch {
		if (!closed)
			body.html(
				notice(
					t(
						"未能核实当前审批节点，请查看钉钉原单。",
						"No se pudo comprobar el paso. Consulta la solicitud en DingTalk."
					)
				) + link
			);
	} finally {
		desk.busy = false;
	}
}

function goodsReview(doc, picks) {
	const groups = [...supplierGroups(picks).values()];
	const totals = new Map();
	const rows = groups.map((g) => {
		totals.set(g.currency, (totals.get(g.currency) || 0) + g.total);
		const rate =
			g.rates.size === 1
				? money([...g.rates][0], g.currency, 9)
				: t("按明细", "Ver detalle");
		const items = [...new Set(g.lines.map((line) => itemParts(line).label))];
		const label =
			items.length === 1
				? items[0]
				: t(`${items[0]} 等 ${items.length} 种`, `${items[0]} y ${items.length - 1} más`);
		return `<tr><td><b>${esc(g.supplier)}</b></td><td>${esc(label)}</td><td>${quantitySummary(
			g.lines
		)}</td>
			<td class="src-num">${rate}</td><td class="src-num"><b>${money(
			g.total,
			g.currency
		)}</b></td></tr>`;
	});
	const complete = selectedLineCount(picks, true) === doc.lines.length;
	const warning = complete
		? ""
		: notice(
				t(
					"有明细未选商或报价已失效，请先核对。",
					"Hay partidas sin proveedor o con ofertas vencidas. Verifica el detalle."
				)
		  );
	if (groups.length > 1 && complete)
		rows.push(`<tr><td colspan="2">${t("合计", "Total")}</td><td>${quantitySummary(
			doc.lines
		)}</td>
		<td colspan="2" class="src-num"><b>${Array.from(totals, ([c, n]) => money(n, c)).join(
			" / "
		)}</b></td></tr>`);
	const summary = rows.length
		? table(
				[
					t("中选供应商", "Proveedor elegido"),
					t("物料", "Artículo"),
					t("SKU / 数量", "SKU / Cantidad"),
					{ text: t("未税单价", "Precio neto"), numeric: true },
					{ text: t("未税合计", "Total neto"), numeric: true },
				],
				rows,
				"src-award"
		  )
		: "";
	const uniform =
		complete &&
		groups.length === 1 &&
		groups[0].rates.size === 1 &&
		doc.offers.length === picks.length &&
		picks.every(
			({ line, offer }) =>
				line.item_code &&
				!line.selection_reason &&
				!offer.note &&
				!offer.supplier_quotation &&
				!offer.valid_until &&
				offer.lead_days == null &&
				offer.unit_extra == null &&
				!offer.monthly
		);
	const detail = uniform
		? approvalDemandLines(doc, picks[0].offer)
		: tradeQuantityView(
				doc.purchase_type,
				doc.lines,
				comparison({ ...doc, actions: [] }, doc.offers),
				false,
				true
		  );
	return `${warning}${summary}<details class="src-award-lines" ${
		!complete || doc.lines.length <= 5 ? "open" : ""
	}>
		<summary>${
			uniform
				? t("采购明细", "Partidas de compra")
				: t("采购明细与比价", "Partidas y comparativa")
		}</summary>
		${detail}</details>`;
}

function groupLines(doc, mode) {
	const picks = mode === "review" ? selectedPicks(doc) : [];
	if (mode === "review" && !doc.service && doc.offers.length) return goodsReview(doc, picks);
	const variants = tradeColumns(doc.purchase_type, doc.lines);
	const goods = doc.service
		? serviceFacts(doc) + lineTable({ ...doc, actions: [] })
		: table(
				[
					t("品类", "Tipo"),
					t("编码", "Código"),
					t("名称", "Artículo"),
					...(variants?.headings || [t("规格", "Especificaciones")]),
					t("数量", "Cantidad"),
					t("单位", "Unidad"),
				],
				doc.lines.map(
					(r, i) => `<tr>
			<td>${r.goods_type === "Mould" ? t("模具", "Molde") : t("物料", "Material")}</td>
			<td>${esc(
				r.item_code ||
					(r.requested_code ? r.requested_code + " · " : "") +
						t("待采购确认", "Por confirmar")
			)}</td>
			<td>${esc(r.item_name || "—")}</td>${
						variants ? variants.cells(i) : `<td>${esc(r.specification || "—")}</td>`
					}
			<td>${number(r.qty)}</td><td>${esc(r.uom)}</td></tr>`
				)
		  );
	const offers =
		mode === "review" && doc.offers.length
			? comparison({ ...doc, actions: [] }, doc.offers)
			: "";
	const chosen = mode === "review" ? decisionSection({ ...doc, actions: [] }, picks) : "";
	return (
		quantityFooter(doc.lines) +
		tradeQuantityView(doc.purchase_type, doc.lines, goods) +
		offers +
		chosen
	);
}

async function groupShow(desk, name, mode, revision, native = false) {
	const doc = native
		? await api("get_request", { name }, "GET")
		: await groupApi("procurement_group.progress", { name, view: mode }, "GET");
	if (revision !== desk.revision) return;
	if (native) doc.can_decide = doc.name === name && doc.actions.includes("decide_selection");
	if (!approvalDesk && requestRoute(doc) !== route)
		return frappe.set_route(requestRoute(doc), name, mode);
	desk.doc = doc;
	if (doc.service?.executing_unit) return showInternalService(desk, doc);
	const decisions = doc.can_decide
		? button("group_decide", t("退回修改", "Devolver"), { key: "Reject" }) +
		  button(
				"group_decide",
				doc.group_request && !doc.unit
					? t("批准报价并生成订单", "Aprobar y generar orden")
					: t("批准报价", "Aprobar cotización"),
				{ key: "Approve", primary: true }
		  )
		: "";
	const proof =
		globalThis.DeepLinkProcurementProofs?.button("DLP Sourcing Request", doc.name, true) || "";
	const status =
		mode === "review" && doc.approval_flow && doc.status === "Pending Approval"
			? ""
			: statusTag({ ...doc, eligible: true });
	desk.reviewRoot.innerHTML = `<div class="src-bar src-review-title">${backLink()}<h2>${esc(
		doc.title
	)}</h2>${status}${proof}
		${decisions ? `<div class="src-actions">${decisions}</div>` : ""}</div>
		<div class="src-facts"><span>${esc(doc.group_request || doc.name)}</span><span>${
		doc.unit ? "BU" : t("需求公司", "Empresa beneficiaria")
	} · ${esc(
		doc.unit || doc.beneficiary_company || doc.company
	)}</span><span>${businessUnitLabel} · ${esc(
		doc.company || t("下单时选择", "Al crear la orden")
	)}</span></div>
		${demandPanel(doc)}${groupLines(doc, mode)}${
		doc.agency ? agencyQuote(doc.internal_quote, doc.agency) : ""
	}${doc.decision?.reason ? notice(doc.decision.reason) : ""}
		${doc.orders.map((o) => `<p>${esc(o.name)} · ${workflowStatus(o.approval_state)}</p>`).join("")}`;
}

function groupAction(desk, act, key) {
	const action = {
		new_goods: newGoodsDialog,
		new_service: serviceDialog,
		history_service: historyDialog,
		service_statement: serviceStatement,
		service_charge: serviceCharges,
		service_batch: serviceBatch,
		service_deposit: serviceDeposit,
		service_work: serviceWork,
		service_reassign: serviceReassign,
		setup_service: enableServices,
		accept_service: acceptService,
		return_service: returnService,
		confirm_item: confirmCodeDialog,
		group_decide: groupDecisionDialog,
		buyer_config: buyerConfigDialog,
		flow_config: () => {
			frappe.route_options = {
				purchase_type: stream === "Trade" ? "Production" : stream,
				company: desk.filters.company || desk.groupContext.employee || "",
			};
			return frappe.set_route("approval-flows");
		},
		group_config: groupConfigDialog,
		group_template: groupTemplateDialog,
		demand_decide: decideDemandDialog,
		demand_revise: reviseDemandDialog,
	}[act];
	if (!action) return false;
	if (act === "confirm_item" && !desk.actions.includes("confirm_item")) return true;
	Promise.resolve(action(desk, key)).catch(() =>
		frappe.show_alert({ message: failed, indicator: "red" })
	);
	return true;
}

async function demandReviewShow(desk, name, revision) {
	const data = await groupApi("procurement_demand_approval.get_review", { name }, "GET");
	if (revision !== desk.revision) return;
	if (!approvalDesk && requestRoute(data) !== route)
		return frappe.set_route(requestRoute(data), name, "demand-review");
	desk.doc = data;
	const actions = data.can_decide_demand
		? button("demand_decide", t("退回需求", "Devolver"), { key: "Returned" }) +
		  button("demand_decide", t("批准需求", "Autorizar requisición"), {
				key: "Approved",
				primary: true,
		  })
		: "";
	desk.reviewRoot.innerHTML = `<div class="src-bar">${backLink()}
		<div class="src-bar">${statusTag(data)}${
		globalThis.DeepLinkProcurementProofs?.button("DLP Sourcing Request", data.name, true) || ""
	}</div>
		${actions ? `<div class="src-actions">${actions}</div>` : ""}</div><h2>${esc(data.title)}</h2>
		<div class="src-facts"><span>${esc(
			data.unit || data.beneficiary_company || data.company
		)}</span><span>${esc(data.due_date || "")}</span>
		${data.source_ref ? originalApproval(data) : ""}</div>${
		data.agency ? agencyHeading(data.agency) : ""
	}${approvalFlow(data)}${approvalDemandLines(data)}
		${data.service?.executing_unit ? "<div data-service-receipts></div>" : ""}`;
	if (data.service?.executing_unit) return serviceReceipts(desk, data);
}

function approvalDemandLines(data, uniformOffer) {
	const variants = tradeColumns(data.purchase_type, data.lines);
	const headings = [
		variants
			? t("物料", "Artículo")
			: data.service
			? t("服务内容", "Servicio")
			: t("物料 / 规格", "Artículo / especificación"),
		...(variants?.headings || []),
		t("数量", "Cantidad"),
	];
	const subcontract = data.mode === "maquila";
	if (subcontract) headings.push(t("单价", "Precio unitario"));
	if (uniformOffer) headings.push({ text: t("未税小计", "Subtotal neto"), numeric: true });
	const rows = data.lines.map((line, index) => {
		const spec =
			line.source_specification && !variants
				? `<small>${t("钉钉原单规格", "Especificación de DingTalk")} · ${esc(
						line.source_specification
				  )}</small>`
				: "";
		const rate = subcontract
			? `<td class="src-num">${
					line.rate == null ? "—" : money(line.rate, data.currency)
			  }</td>`
			: "";
		const amount = uniformOffer
			? `<td class="src-num">${money(
					line.qty * uniformOffer.rate,
					uniformOffer.currency
			  )}</td>`
			: "";
		const kind = uniformOffer && line.goods_type === "Mould" ? badge(t("模具", "Molde")) : "";
		return `<tr><td>${kind}${itemLabel(line, variants)}${spec}</td>${
			variants?.cells(index) || ""
		}<td class="src-num">${quantity(line)}</td>${rate}${amount}</tr>`;
	});
	const totals = uniformOffer ? "" : quantityFooter(data.lines);
	return (
		serviceFacts(data) +
		totals +
		tradeQuantityView(data.purchase_type, data.lines, table(headings, rows))
	);
}

function demandPanel(doc) {
	const approval = doc.demand_approval;
	const progress = approvalFlow(doc);
	if (!approval) return progress;
	const actions = approvalDesk
		? ""
		: [
				approval.can_review ? reviewLink(doc.name) : "",
				doc.can_revise_demand
					? button(
							"demand_revise",
							approval.state === "Returned"
								? t("修改并重新提交", "Corregir y reenviar")
								: t("修改需求", "Modificar requisición")
					  )
					: "",
				doc.can_recheck_dingtalk
					? button(
							"continue_purchase",
							t("核对钉钉原单", "Verificar origen en DingTalk")
					  )
					: "",
		  ].join("");
	const comment =
		approval.reason &&
		!(approvalDesk && approval.state === "Approved" && doc.approval_flow?.review);
	return (
		progress +
		(comment ? notice(approval.reason) : "") +
		(actions ? `<div class="src-actions">${actions}</div>` : "")
	);
}

function afterDecision(desk) {
	return approvalDesk ? desk.show() : frappe.set_route(route);
}

function decideDemandDialog(desk, decision) {
	const doc = desk.doc;
	if (!doc?.can_decide_demand || !["Approved", "Returned"].includes(decision)) return;
	const approved = decision === "Approved";
	const title = approved
		? t("批准需求", "Autorizar requisición")
		: t("退回需求", "Devolver requisición");
	return formAction(
		title,
		[
			{
				fieldtype: "Small Text",
				fieldname: "reason",
				reqd: approved ? 0 : 1,
				label: approved
					? t("审批意见（可选）", "Comentario (opcional)")
					: t("退回原因", "Motivo de devolución"),
			},
		],
		title,
		async (values) => {
			await groupApi("procurement_demand_approval.decide", {
				name: doc.name,
				revision: doc.demand_approval.revision,
				decision,
				reason: values.reason,
			});
			if (desk.doc === doc) return afterDecision(desk);
		}
	);
}

function reviseDemandDialog(desk) {
	const doc = desk.doc;
	if (!doc?.can_revise_demand) return;
	const returnedTrade = doc.approval_flow?.sales_order && demandState(doc) === "Returned";
	const fields =
		doc.source_type === "Manual"
			? [
					{
						fieldtype: "Data",
						fieldname: "title",
						label: t("采购用途", "Uso"),
						reqd: 1,
						default: doc.title,
					},
					{
						fieldtype: "Table",
						fieldname: "lines",
						label: t("申请物料", "Artículos solicitados"),
						cannot_add_rows: 1,
						cannot_delete_rows: returnedTrade ? 0 : 1,
						description: returnedTrade
							? t(
									"可删除无需重提的明细，至少保留一行。",
									"Elimina las partidas que ya no necesitas. Conserva al menos una."
							  )
							: "",
						in_place_edit: 1,
						data: doc.lines.map((line) => ({
							key: line.key,
							item: line.item_name || line.item_code,
							qty: line.qty,
							specification: line.specification,
						})),
						fields: [
							{ fieldtype: "Data", fieldname: "key", hidden: 1 },
							{
								fieldtype: "Data",
								fieldname: "item",
								read_only: 1,
								in_list_view: 1,
								label: t("物料", "Artículo"),
							},
							{ ...qtyField(), in_list_view: 1 },
							{
								fieldtype: "Data",
								fieldname: "specification",
								in_list_view: 1,
								label: t("规格", "Especificaciones"),
							},
						],
					},
			  ]
			: [
					info(
						t(
							"将按当前采购明细重新申请审批。",
							"Se enviarán las partidas actuales a autorización."
						)
					),
			  ];
	const label = t("重新提交需求", "Reenviar requisición");
	return formAction(
		label,
		fields,
		label,
		async (values) => {
			const lines = values.lines?.map(({ key, qty, specification }) => ({
				key,
				qty,
				specification,
			}));
			if (returnedTrade && !lines?.length)
				return frappe.throw(t("请至少保留一行", "Conserva al menos una partida"));
			await groupApi("procurement_demand_approval.resubmit", {
				name: doc.name,
				revision: doc.demand_approval.revision,
				title: values.title,
				lines,
				...(returnedTrade ? { replace_lines: 1 } : {}),
			});
			if (desk.doc === doc) await desk.show();
		},
		"large"
	);
}

function formAction(title, fields, label, save, size) {
	const form = new frappe.ui.Dialog({
		title,
		fields,
		size,
		primary_action_label: label,
		async primary_action(values) {
			form.disable_primary_action();
			try {
				await save(values);
				form.hide();
			} catch {
				form.set_alert(saveFailed, "warning");
			} finally {
				form.enable_primary_action();
			}
		},
	});
	form.show();
	return form;
}

function applyGoodsChoice(row, item, lookup, hintOnly = false) {
	const hint = { type: item.suggested_type, category: item.suggested_category };
	lookup.edits.delete(row.doc);
	if (hintOnly) {
		lookup.selected.set(row.doc, hint);
		return lookup.suggest();
	}
	const prior = lookup.selected.get(row.doc);
	const defaultUnit = !row.doc.uom || (prior?.defaultUnit && row.doc.uom === prior.defaultUnit);
	row.doc.item_code = item.value;
	row.doc.item_name = item.item_name;
	if (defaultUnit) row.doc.uom = item.stock_uom;
	lookup.selected.set(row.doc, {
		...hint,
		item_code: item.value,
		item_name: item.item_name,
		defaultUnit: defaultUnit && item.stock_uom,
	});
	lookup.suggest();
	for (const key of ["item_name", "item_code", "uom"]) row.refresh_field(key);
}

function goodsLookupField(fieldname, label, lookup) {
	const endpoint = "procurement_group_items.search_goods";
	const other = fieldname === "item_name" ? "item_code" : "item_name";
	return {
		fieldtype: "Autocomplete",
		fieldname,
		label,
		ignore_validation: 1,
		get_query: (row) => ({
			query: "deeplinkerp_branding.services." + endpoint,
			params: { goods_type: row?.goods_type || "Material" },
		}),
		on_make(control) {
			control.translate_values = false;
			const input = control.input,
				widget = control.awesomplete;
			const row = control.grid_row || $(input).closest(".grid-row").data("grid_row");
			if (!row) return;
			let keyboardChoice = false;
			const search = control.execute_query_if_exists.bind(control);
			control.execute_query_if_exists = frappe.utils.debounce((term) => {
				if (term.trim() && input.value === term && document.activeElement === input)
					search(term);
			}, 180);
			input.addEventListener("input", () => {
				keyboardChoice = false;
				lookup.edits.set(row.doc, {});
				const selected = lookup.selected.get(row.doc);
				if (
					!selected ||
					input.value === selected[fieldname] ||
					(fieldname === "item_name" && !selected.item_code)
				)
					return;
				lookup.selected.delete(row.doc);
				lookup.suggest();
				if (row.doc[other] === selected[other]) {
					row.doc[other] = "";
					row.refresh_field(other);
				}
				if (selected.defaultUnit && row.doc.uom === selected.defaultUnit) {
					row.doc.uom = "";
					row.refresh_field("uom");
				}
			});
			input.addEventListener(
				"keydown",
				(event) => {
					if (event.key === "ArrowDown" || event.key === "ArrowUp")
						keyboardChoice = true;
					// Enter can finish free text even when the native widget highlights its first suggestion.
					if (event.key === "Enter" && !keyboardChoice && widget.opened) widget.close();
				},
				true
			);
			input.addEventListener("awesomplete-select", (event) => {
				event.preventDefault();
				const item = widget.get_item(event.text.value);
				if (!item) return;
				widget.close();
				applyGoodsChoice(row, item, lookup);
			});
			input.addEventListener("change", () => {
				const txt = input.value.trim(),
					edit = lookup.edits.get(row.doc),
					kind = row.doc.goods_type || "Material";
				if (!txt || !edit || (fieldname === "item_name" && row.doc[other])) return;
				// A pasted code or a unique complete name can also be committed with Tab.
				const task = groupApi(
					endpoint,
					{ txt, goods_type: kind, exact_field: fieldname },
					"GET"
				)
					.then((items) => {
						if (
							items.length !== 1 ||
							lookup.edits.get(row.doc) !== edit ||
							input.value.trim() !== txt ||
							(row.doc.goods_type || "Material") !== kind
						)
							return;
						// An exact code can warn without replacing a manually entered name or unit.
						if (!row.doc[other] || fieldname === "item_code")
							applyGoodsChoice(row, items[0], lookup, !!row.doc[other]);
					})
					.catch(() => {}); // A lookup failure must leave the typed requisition line usable.
				lookup.pending.add(task);
				task.finally(() => lookup.pending.delete(task));
			});
		},
	};
}

function tradeOrderPicker(getForm) {
	let active = false,
		generation = 0,
		orders = [],
		autoTitle = "";
	const label = t("销售订单", "Pedido de venta");
	const amount = t("本次申请", "A solicitar");
	const field = () => getForm().fields_dict.trade_lines.$wrapper;
	const validQty = (line, qty) => Number(qty) > 0 && Number(qty) <= line.available_qty;
	const selected = () => {
		const value = getForm().get_value("sales_order")?.trim().toUpperCase();
		if (!value) return null;
		const matches = orders.filter(
			(o) => o.sales_order.toUpperCase() === value || o.crm_order_no?.toUpperCase() === value
		);
		return matches.length === 1 ? matches[0] : null;
	};
	const missing = () =>
		notice(
			t(
				"未找到可申请的贸易明细。请在 CRM「订单管理 → 更多操作 → ERP同步任务」核对建单结果，再检查可申请数量和查看权限。",
				"No hay partidas disponibles. Revisa la creación en CRM → Pedidos → Más acciones → Sincronización ERP, el saldo y tus permisos."
			)
		);
	function showLines() {
		const form = getForm();
		if (!form || !active) return;
		const order = selected();
		const title = form.get_value("title");
		if (!title || title === autoTitle) {
			autoTitle = order ? typeLabels.Trade + " · " + order.crm_order_no : "";
			form.set_value("title", autoTitle);
		}
		if (!order)
			return field().html(form.get_value("sales_order") || !orders.length ? missing() : "");
		const warehouses = [...new Set(order.lines.map((l) => l.warehouse).filter(Boolean))];
		const warehouse = t("指定仓", "Almacén");
		const unknown = t("待核实", "Por verificar");
		const variants = tradeColumns("Trade", order.lines);
		const rows = order.lines.map((line, i) => {
			const left = line.available_qty;
			const id = esc(line.idx + " · " + line.item_code);
			const spec =
				!variants && line.specification ? `<small>${esc(line.specification)}</small>` : "";
			const location =
				warehouses.length > 1 && line.warehouse
					? `<small>${warehouse} · ${esc(line.warehouse)}</small>`
					: "";
			const suggested = line.suggested_qty;
			return `<tr data-trade-row="${i}">
				<td><input type="checkbox" aria-label="${id}" ${left ? "" : "disabled"}></td>
				<td>${esc(line.idx)}</td><td class="src-line-name">${esc(line.item_name)}${spec}
					<small>${esc(line.item_code)} · ${esc(line.uom)}</small>${location}</td>${variants?.cells(i) || ""}
				<td class="src-num">${number(line.ordered_qty)}</td><td class="src-num">${number(
				line.requested_qty
			)}</td>
				<td class="src-num">${number(left)}</td>
				<td class="src-num">${number(line.available_stock)}</td><td class="src-num">${number(
				line.in_transit_qty
			)}</td>
				<td class="src-num">${
					suggested == null
						? badge(unknown, "orange")
						: `<strong>${number(suggested)}</strong>`
				}</td>
				<td>${
					left
						? `<input type="number" class="form-control text-right" aria-label="${amount} · ${id}"
					min="0" step="any" max="${esc(left)}" value="${esc(suggested ?? "")}" disabled>`
						: badge(t("已申请完", "Sin saldo"))
				}</td></tr>`;
		});
		const headings = [
			"",
			"#",
			variants ? t("物料", "Artículo") : t("物料 / 规格", "Artículo / Especificación"),
			...(variants?.headings || []),
			...[
				t("订单数量", "Pedido"),
				t("已申请", "Solicitado"),
				t("申请上限", "Máximo"),
				t("可用库存", "Disponible"),
				t("在途数量", "En tránsito"),
				t("建议采购", "Compra sugerida"),
				amount,
			].map((text) => ({ text, numeric: true })),
		];
		const panel = field();
		const count = order.lines.filter((l) => l.suggested_qty > 0).length;
		panel.html(`<div class="dlp-sourcing p-0 sl-oa-review">
			<div class="src-bar"><strong>${t("销售订单", "Pedido de venta")} · ${quantitySummary(
			order.lines,
			"ordered_qty"
		)}</strong>
			${warehouses.length === 1 ? `<span>${warehouse} · ${esc(warehouses[0])}</span>` : ""}
			${
				count
					? `<button type="button" class="btn btn-default btn-sm" data-trade-select>${t(
							`勾选建议采购的 ${count} 行`,
							`Marcar ${count} partidas sugeridas`
					  )}</button>`
					: ""
			}</div>
			<small>${t(
				"仅抵扣指定仓的可用库存和已下单未入库数量。勾选后可调整申请数量。",
				"Solo se descuentan existencias y compras pendientes de recibir en el almacén indicado. Marca las partidas para ajustar la cantidad."
			)}</small>
			${
				order.lines.some((l) => l.suggested_qty == null)
					? notice(
							order.partial_dispatch
								? t(
										"CRM 已部分发货，请核对各行剩余需求后填写。",
										"Hay envíos parciales en CRM. Verifica el saldo de cada partida."
								  )
								: t(
										"待核实行缺少指定仓或库存、在途数据，请核实后填写。",
										"Verifica el almacén, las existencias y las compras pendientes de las partidas sin sugerencia."
								  )
					  )
					: ""
			}
			${tradeQuantityView(
				"Trade",
				order.lines,
				table(headings, rows, "src-lines src-trade-lines"),
				true
			)}
			<div class="src-qty-total" data-trade-total aria-live="polite">${t(
				"尚未勾选",
				"Sin selección"
			)}</div></div>`);
		const matrix = bindModelPicker(panel[0]);
		function updateTotal() {
			matrix?.update();
			const selected = [];
			let invalid = 0;
			for (const row of panel[0].querySelectorAll("[data-trade-row]")) {
				const input = row.querySelector('input[type="number"]'),
					line = order.lines[row.dataset.tradeRow];
				if (!input) continue;
				const checked = row.querySelector('input[type="checkbox"]').checked;
				const error = checked && !validQty(line, input.value);
				input.setAttribute?.("aria-invalid", String(error));
				if (error) invalid++;
				if (checked) selected.push({ ...line, qty: input.value });
			}
			const summary = panel[0].querySelector("[data-trade-total]");
			if (summary)
				summary.innerHTML = selected.length
					? t("本次申请", "Esta solicitud") + " · " + quantitySummary(selected)
					: t("尚未勾选", "Sin selección");
			if (summary && invalid)
				summary.innerHTML +=
					" · " +
					badge(t(`请核对 ${invalid} 行数量`, `Revisa ${invalid} cantidades`), "orange");
		}
		panel[0].oninput = (event) => {
			if (!event || event.target.type === "number") updateTotal();
		};
		panel[0].onclick = (event) => {
			if (!event.target.closest("[data-trade-select]")) return;
			for (const row of panel[0].querySelectorAll("[data-trade-row]")) {
				if (!(order.lines[row.dataset.tradeRow].suggested_qty > 0)) continue;
				row.querySelector('input[type="checkbox"]').checked = true;
				row.querySelector('input[type="number"]').disabled = false;
			}
			updateTotal();
		};
		panel[0].onchange = (event) => {
			matrix?.change(event.target);
			const row = event.target.closest("[data-trade-row]");
			if (
				row &&
				event.target.type === "checkbox" &&
				row.querySelector('input[type="number"]')
			)
				row.querySelector('input[type="number"]').disabled = !event.target.checked;
			updateTotal();
		};
	}
	async function refresh(on) {
		if (active === on) return;
		const form = getForm(),
			request = ++generation;
		active = on;
		orders = [];
		form.set_df_property("lines", "hidden", on);
		form.set_df_property("sales_order", "hidden", !on);
		form.set_df_property("sales_order", "reqd", on);
		form.set_df_property("trade_lines", "hidden", !on);
		const picker = form.fields_dict.sales_order;
		picker?.$input?.off("input.trade");
		picker?.set_data([]);
		form.set_value("sales_order", "");
		if (autoTitle && form.get_value("title") === autoTitle) form.set_value("title", "");
		field().html("");
		if (!on) return;
		field().html(notice(t("正在获取可申请的销售订单…", "Consultando pedidos disponibles…")));
		try {
			const data = await groupApi("bu_procurement.trade_orders", {}, "GET");
			if (generation !== request) return;
			orders = data;
			const options = orders.map((o) => ({
				value: o.sales_order,
				label: esc([o.crm_order_no, o.sales_order, o.company].join(" · ")),
			}));
			form.set_df_property("sales_order", "options", options);
			picker?.set_data(options);
			const search = () => {
				const term = picker.$input.val().trim().toLocaleLowerCase();
				if (selected()) return showLines();
				if (autoTitle && form.get_value("title") === autoTitle)
					form.set_value("title", "");
				field().html(
					options.some((o) => o.label.toLocaleLowerCase().includes(term))
						? ""
						: missing()
				);
			};
			if (picker?.$input) {
				picker.$input.on("input.trade", search);
				search();
			} else field().html(orders.length ? "" : missing());
		} catch {
			if (generation === request) field().html(notice(failed));
		}
	}
	function collect() {
		const order = selected(),
			lines = [];
		if (!order) return frappe.throw(t("请选择销售订单", "Elige un pedido de venta"));
		const rows = [...field()[0].querySelectorAll("[data-trade-row]")];
		for (const row of rows.sort(
			(a, b) => Number(a.dataset.tradeRow) - Number(b.dataset.tradeRow)
		)) {
			if (!row.querySelector('input[type="checkbox"]').checked) continue;
			const line = order.lines[row.dataset.tradeRow],
				input = row.querySelector('input[type="number"]'),
				qty = input.value;
			if (!validQty(line, qty)) {
				const { model, color } = tradeAttributes(line);
				const ref = esc([line.item_code, model, color].filter(Boolean).join(" · "));
				input.scrollIntoView?.({ block: "center", inline: "center" });
				input.focus?.();
				return frappe.throw(
					t(
						`第 ${line.idx} 行（${ref}）申请数量须大于 0，最多 ${line.available_qty}`,
						`Partida ${line.idx} (${ref}). Solicita una cantidad mayor que 0 y hasta ${line.available_qty}.`
					)
				);
			}
			lines.push({ key: line.key, qty });
		}
		if (!lines.length)
			return frappe.throw(
				t("请勾选需要采购的贸易明细", "Selecciona las partidas de reventa a comprar")
			);
		return { sales_order: order.sales_order, lines };
	}
	return {
		refresh,
		collect,
		fields: [
			{
				fieldname: "sales_order",
				label,
				fieldtype: "Autocomplete",
				options: [],
				ignore_validation: true,
				placeholder: t("输入 CRM 或 ERP 销售订单号", "Folio de venta CRM o ERP"),
				hidden: 1,
				onchange: showLines,
			},
			{ fieldname: "trade_lines", fieldtype: "HTML", hidden: 1 },
		],
	};
}

function tradePaymentFields(plan) {
	const choice = (fieldname, label, options, value, when) => ({
		fieldtype: "Select",
		fieldname,
		label,
		options: options.map(([value, label]) => ({ value, label })),
		default: value,
		depends_on: when,
	});
	const agreed = "eval:doc.pay_terms && doc.pay_terms!='pending'";
	const credit = "eval:doc.pay_terms=='credit'";
	const dates = [
		["order", t("下单", "Pedido")],
		["shipment", t("出货", "Envío")],
		["receipt", t("入库", "Recepción")],
		["invoice", t("开票", "Facturación")],
	];
	return [
		choice(
			"pay_terms",
			t("付款条件", "Condiciones de pago"),
			[
				["pending", t("待确认", "Por confirmar")],
				["cash", t("无账期", "Sin crédito")],
				["credit", t("有账期", "A crédito")],
			],
			plan?.terms || "pending"
		),
		{ fieldtype: "Column Break", depends_on: agreed },
		choice(
			"pay_mode",
			t("付款安排", "Modalidad"),
			[
				["full", t("全款", "Pago total")],
				["split", t("定金 + 尾款", "Anticipo y saldo")],
			],
			plan?.deposit ? "split" : "full",
			agreed
		),
		{
			fieldtype: "Float",
			fieldname: "pay_deposit",
			precision: 2,
			label: t("定金比例 (%)", "Anticipo (%)"),
			default: plan?.deposit || null,
			depends_on: "eval:doc.pay_terms!='pending' && doc.pay_mode=='split'",
		},
		{ fieldtype: "Column Break", depends_on: agreed },
		choice(
			"pay_due",
			t("全款或尾款支付节点", "Pago total o saldo"),
			[dates[0], ["before_shipment", t("出货前", "Antes del envío")], ...dates.slice(1)],
			plan?.terms === "cash" ? plan.due : "before_shipment",
			"eval:doc.pay_terms=='cash'"
		),
		choice(
			"pay_start",
			t("账期起算节点", "Inicio del crédito"),
			dates,
			plan?.terms === "credit" ? plan.due : "receipt",
			credit
		),
		{
			fieldtype: "Int",
			fieldname: "pay_days",
			label: t("账期天数", "Días de crédito"),
			default: plan?.days || null,
			depends_on: credit,
		},
	];
}

function collectTradePayment(v) {
	const terms = v.pay_terms || "pending";
	if (terms === "pending") return { terms };
	const split = v.pay_mode === "split",
		deposit = split ? Number(v.pay_deposit) : 0;
	if (split && !(deposit > 0 && deposit < 100))
		frappe.throw(
			t(
				"请填写大于 0 且小于 100 的定金比例。",
				"Indica un anticipo mayor a 0 y menor a 100."
			)
		);
	const days = terms === "credit" ? Number(v.pay_days) : 0;
	if (terms === "credit" && !(Number.isInteger(days) && days > 0))
		frappe.throw(t("请填写账期天数。", "Indica los días de crédito."));
	return { terms, deposit, days, due: terms === "credit" ? v.pay_start : v.pay_due };
}

async function newGoodsDialog(desk) {
	const ctx = await groupApi("procurement_group.context", { include_buyers: 1 }, "GET");
	const id = crypto.randomUUID();
	const units = ctx.business_units;
	const options = ctx.companies;
	const beneficiary = {
		fieldname: "beneficiary_company",
		label: t("需求公司", "Empresa beneficiaria"),
		fieldtype: "Select",
		options,
		default: ctx.employee || "",
		reqd: 1,
		read_only: !ctx.buyer,
	};
	const lookup = { selected: new WeakMap(), edits: new WeakMap(), pending: new Set() };
	const kind = {
		fieldname: "goods_type",
		fieldtype: "Select",
		label: t("品类", "Tipo"),
		reqd: 1,
		onchange: () => lookup.suggest?.(),
		options: [
			{ value: "Material", label: t("物料", "Material") },
			{ value: "Mould", label: t("模具", "Molde") },
		],
		default: "Material",
	};
	// A Desk-only requester may enter a new requirement without gaining catalogue search.
	const itemField = (fieldname, label) =>
		ctx.can_request_goods && !ctx.can_create
			? { fieldtype: "Data", fieldname, label }
			: goodsLookupField(fieldname, label, lookup);
	const fields = [
		beneficiary,
		kind,
		itemField("item_name", t("物料名", "Nombre del artículo")),
		itemField("item_code", t("编码", "Código")),
		{ fieldtype: "Data", fieldname: "specification", label: t("规格", "Especificaciones") },
		{ ...qtyField(), label: t("数量", "Cant.") },
		{
			fieldtype: "Autocomplete",
			fieldname: "uom",
			label: t("单位", "Unidad"),
			options: ctx.units,
			reqd: 1,
		},
	];
	let form;
	const routing = units && assignmentFields(ctx, () => form, lookup);
	const trade = units && stream === "Trade" && tradeOrderPicker(() => form);
	form = formAction(
		typeLabels[stream] + " · " + t("新建需求", "Nueva solicitud"),
		[
			...(units ? routing.fields : agencyFields(ctx, () => form)),
			...(units
				? []
				: [
						{
							fieldtype: "Data",
							fieldname: "title",
							label: t("采购内容", "Concepto"),
							reqd: 1,
						},
						{ fieldtype: "Column Break" },
				  ]),
			...(units
				? []
				: [
						{
							fieldtype: "Select",
							fieldname: "company",
							label: businessUnitLabel,
							options: ctx.buyer ? options : [ctx.contracting_company],
							reqd: 1,
							default:
								ctx.contracting_company ||
								frappe.defaults.get_user_default("Company"),
							read_only: !ctx.buyer,
						},
				  ]),
			...(!units ? [{ fieldtype: "Column Break" }] : []),
			{ fieldtype: "Date", fieldname: "due_date", label: t("需要日期", "Fecha requerida") },
			...(units
				? [
						{
							fieldtype: "Data",
							fieldname: "title",
							label: t("采购内容", "Concepto"),
							reqd: 1,
						},
				  ]
				: []),
			...(trade ? [{ fieldtype: "Section Break" }, ...tradePaymentFields()] : []),
			{ fieldtype: "Section Break" },
			...(trade ? trade.fields : []),
			{
				fieldtype: "Table",
				fieldname: "lines",
				label: t("货物明细", "Partidas"),
				in_place_edit: 1,
				description: t(
					"新物料可直接填写名称，编码可留空。",
					"Para un material nuevo, escribe el nombre y deja el código en blanco."
				),
				data: [
					units
						? { goods_type: "Material" }
						: { goods_type: "Material", beneficiary_company: ctx.employee },
				],
				fields: fields.slice(units ? 1 : 0).map((f, i) => ({
					...f,
					in_list_view: 1,
					columns: (units ? [1, 3, 2, 2, 1, 1] : [2, 1, 2, 2, 1, 1, 1])[i],
				})),
			},
			...(ctx.settlement ? window.DLPPurchaseContracts.fields() : []),
		],
		submitDemandLabel,
		async (v) => {
			await Promise.all(lookup.pending);
			v.purchase_type = stream;
			if (trade) {
				v.trade_payment = collectTradePayment(v);
				for (const field of tradePaymentFields())
					if (field.fieldname) delete v[field.fieldname];
			}
			if (units) {
				delete v.trade_lines;
				delete v.sales_order;
				if (v.category === "TradeOrder") Object.assign(v, trade.collect());
				delete v.purpose;
				v.company = "";
				v.rules_version = ctx.rules_version;
				v.execution = v.commissioned
					? "BUCN007"
					: v.executing_unit === v.business_unit
					? "Self"
					: "Local";
				delete v.commissioned;
				delete v.buyer_info;
			} else if (v.agency_unit) {
				v.company = ctx.agency_company;
				if (
					v.lines.some(
						(l) => l.beneficiary_company !== ctx.agency_units[v.agency_unit].company
					)
				)
					return frappe.throw(
						t(
							"需求公司须与需求 BU 一致",
							"La empresa debe corresponder a la unidad solicitante"
						)
					);
			}
			if (ctx.settlement) v.contract = window.DLPPurchaseContracts.collect(v);
			const doc = await groupApi("procurement_group.create", { ...v, operation_id: id });
			await frappe.set_route(route, doc.name, ...(ctx.buyer ? [] : ["mine"]));
		},
		"extra-large"
	);
	let lastHint = "";
	lookup.suggest = () => {
		const chosen = form.get_value("category"),
			rows = form.fields_dict.lines?.grid?.get_data() || [];
		if (trade) trade.refresh(chosen === "TradeOrder");
		const warnings = [];
		if (chosen !== "TradeOrder")
			rows.forEach((row, i) => {
				const hint =
					row.goods_type === "Mould"
						? { type: "Production", category: "Tooling" }
						: lookup.selected.get(row);
				if (!hint?.type) return;
				const detail = ctx.goods_choices?.[hint.type]?.[hint.category];
				if (hint.type === stream && (!detail || !chosen || hint.category === chosen))
					return;
				const label = detail?.label || typeLabels[hint.type];
				if (label) warnings.push({ line: i + 1, label });
			});
		const first = warnings[0];
		const hint =
			warnings.length > 1
				? t(
						`有 ${warnings.length} 行物料与常用用途不同，核对后仍可按当前选择送审。`,
						`El uso de ${warnings.length} partidas difiere del habitual. Puedes enviarlas con la selección actual.`
				  )
				: first
				? t(
						`第 ${first.line} 行常用于「${first.label}」，核对后仍可按当前选择送审。`,
						`La partida ${first.line} suele corresponder a «${first.label}». Puedes enviar la solicitud con la selección actual.`
				  )
				: "";
		if (hint === lastHint) return;
		lastHint = hint;
		if (hint) form.set_alert(esc(hint), "warning");
		else form.clear_alert();
	};
	if (units) routing.refresh();
	form.fields_dict.lines?.grid?.wrapper.on("change", lookup.suggest);
	form.fields_dict.lines?.grid?.wrapper
		.find(".grid-add-row")
		.text(t("新增一行", "Agregar fila"));
}

async function confirmCodeDialog(desk, key) {
	const name = desk.doc.name;
	const info = await groupApi("procurement_group_items.suggest", { name, line_key: key }, "GET");
	const existing = info.ambiguous ? "" : info.matches[0]?.name;
	formAction(
		t("采购确认编码", "Confirmar código de compras"),
		[
			{
				fieldtype: "Select",
				fieldname: "mode",
				reqd: 1,
				label: t("编码来源", "Origen del código"),
				default: info.matches.length ? "existing" : "new",
				options: [
					{ value: "existing", label: t("使用现有物料", "Usar artículo existente") },
					{ value: "new", label: t("确认建档", "Dar de alta el artículo") },
				],
			},
			link("existing_code", t("现有物料", "Artículo existente"), "Item", {
				default: existing,
				depends_on: "eval:doc.mode=='existing'",
			}),
			...(info.can_remember
				? [
						{
							fieldtype: "Check",
							fieldname: "remember",
							default: 1,
							depends_on: "eval:doc.mode=='existing'",
							label: t("记住匹配", "Recordar coincidencia"),
						},
				  ]
				: []),
			{
				fieldtype: "Data",
				fieldname: "proposed",
				label: t("拟用编码", "Código propuesto"),
				default: info.proposed,
				read_only: 1,
				depends_on: "eval:doc.mode=='new'",
			},
			link("item_group", t("物料组", "Grupo de artículos"), "Item Group", {
				depends_on: "eval:doc.mode=='new'",
			}),
			{ fieldtype: "HTML", fieldname: "matches", options: "" },
		],
		t("确认编码", "Confirmar código"),
		async (v) => {
			const doc = await groupApi("procurement_group_items.confirm", {
				name,
				line_key: key,
				mode: v.mode,
				code: v.mode === "new" ? info.proposed : v.existing_code,
				item_group: v.item_group,
				remember: v.remember ? 1 : 0,
			});
			desk.showDetail(doc);
		}
	).fields_dict.matches.$wrapper.html(
		info.matches.length
			? notice(
					t("同名或同编码物料", "Coincidencias") +
						" · " +
						info.matches.map((r) => r.name).join(", ")
			  )
			: ""
	);
}

function groupDecisionDialog(desk, key) {
	const doc = desk.doc;
	const { name, submission_id } = doc;
	const reject = key === "Reject";
	const selected = desk.doc.lines?.[0]?.selected_offer;
	const offer = !reject && desk.doc.offers?.find((o) => o.id === selected && o.monthly);
	const form = formAction(
		reject ? t("退回报价", "Devolver cotización") : t("批准报价", "Autorizar cotización"),
		[
			...(offer
				? [
						info(monthlyFacts(offer, "")),
						{
							fieldtype: "Check",
							fieldname: "confirm_contract",
							label: t(
								"确认合同价、原件版本、服务期、付款条件及可用额度",
								"Confirmo la tarifa, la versión del original, el periodo, las condiciones de pago y el saldo disponible"
							),
							reqd: 1,
						},
				  ]
				: []),
			{
				fieldtype: "Small Text",
				fieldname: "reason",
				label: t("审批意见", "Comentarios"),
				reqd: reject,
			},
		],
		reject
			? t("退回", "Devolver")
			: desk.doc.group_request && !desk.doc.unit
			? t("批准并建单", "Autorizar y generar orden")
			: t("批准", "Aprobar"),
		async (v) => {
			if (!doc.group_request) {
				await api(
					"decide_selection",
					{ name, submission_id, decision: key, reason: v.reason },
					"POST"
				);
				return afterDecision(desk);
			}
			await groupApi("procurement_group.decide", {
				name,
				submission_id,
				decision: key,
				reason: v.reason,
				...(offer ? { confirm_contract: v.confirm_contract } : {}),
			});
			await desk.show();
		}
	);
	if (offer) form.fields_dict.context.$wrapper.html(monthlyFacts(offer, ""));
}

function groupTemplateDialog() {
	return formAction(
		t("钉钉订单模板", "Formato de órdenes en DingTalk"),
		[
			{
				fieldtype: "Data",
				fieldname: "process",
				label: t("已有专用模板流程编码", "Código del formato del grupo"),
			},
			{
				fieldtype: "Check",
				fieldname: "create",
				label: t("创建集团采购订单专用模板", "Crear el formato de órdenes del grupo"),
			},
			link(
				"coordinator",
				t("常用采购与物流经办人", "Responsable habitual de compras y logística"),
				"User"
			),
		],
		t("保存", "Guardar"),
		async (v) => {
			const result = await groupApi("procurement_group_template.configure_template", v);
			if (result.process) frappe.msgprint(esc(result.process));
		}
	);
}

function groupConfigDialog() {
	let form;
	const fetchRoute = async () => {
		const company = form?.get_value("company");
		if (!company) return;
		const r = await groupApi("procurement_group_routes.get_route", { company }, "GET");
		if (form.get_value("company") !== company) return;
		for (const k of ["boss", "finance", "buyer_company", "enabled"])
			await form.set_value(k, r[k] || (k === "buyer_company" ? company : ""));
	};
	form = formAction(
		t("签约公司与钉钉审批", "Empresa contratante y autorizaciones de DingTalk"),
		[
			link("company", t("需求公司", "Empresa beneficiaria"), "Company", {
				reqd: 1,
				onchange: fetchRoute,
			}),
			link("boss", t("默认审批人", "Responsable predeterminado"), "User", { reqd: 1 }),
			link(
				"buyer_company",
				t("默认签约公司", "Empresa contratante predeterminada"),
				"Company",
				{ reqd: 1 }
			),
			{
				fieldtype: "Small Text",
				fieldname: "finance",
				label: t(
					"钉钉订单审批人（每行一个 ERP 账号）",
					"Responsables en DingTalk (un usuario ERP por renglón)"
				),
				reqd: 1,
			},
			{
				fieldtype: "Check",
				fieldname: "enabled",
				label: t("启用该主体", "Habilitar empresa"),
			},
		],
		t("保存", "Guardar"),
		(v) => groupApi("procurement_group_routes.set_route", v)
	);
}

function workflowStatus(status) {
	const values = {
		Queued: t("待发往钉钉", "Por enviar a DingTalk"),
		Pending: t("钉钉审批中", "En autorización en DingTalk"),
		Approved: t("钉钉已批准", "Autorizada en DingTalk"),
		Returned: t("钉钉已退回", "Devuelta por DingTalk"),
		Configuration: t("待检查审批配置", "Revisar configuración"),
		Cancelled: t("已取消", "Cancelada"),
	};
	return values[status] || t("正在核对钉钉原单", "Verificando la orden en DingTalk");
}
