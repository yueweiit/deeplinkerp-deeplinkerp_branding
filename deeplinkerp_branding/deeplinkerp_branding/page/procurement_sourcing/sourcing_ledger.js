/* The ledger and inbox share the same records, filters and per-document actions. */
function ledgerFilters() {
	return {
		todo: false,
		mine: false,
		stage: "",
		company: "",
		search: "",
		source_type: "",
		category: "",
		oa: "",
		from: "",
		to: "",
		offset: 0,
		size: pageSize,
		sort: "day",
		desc: true,
	};
}

function ledgerStages() {
	return {
		running: [t("审批中", "En aprobación"), "orange"],
		historical: [t("历史归档", "Archivada"), "gray"],
		withdrawn: [t("已撤销", "Retirada"), "gray"],
		refused: [t("已拒绝", "Rechazada"), "red"],
		draft: [t("订单草稿", "Borrador de orden"), "blue"],
		completeInfo: [t("待完善", "Faltan datos"), "orange"],
		completed: [t("已完成", "Completada"), "green"],
		cancelled: [t("订单已取消", "Orden cancelada"), "gray"],
		internal: [t("待内部报价", "Falta cotización interna"), "blue"],
		...(serviceDesk || approvalDesk
			? {
					working: [t("执行中", "En ejecución"), "blue"],
					serviceFinance: [t("待财务复核", "En revisión financiera"), "orange"],
			  }
			: {}),
		confirmBU: [t("待 BU 确认", "Pendiente de la unidad"), "orange"],
		confirmedBU: [t("BU 已确认", "Confirmada por la unidad"), "green"],
		negotiate: [t("报价已退回", "Cotización devuelta"), "red"],
		submit: [t("待送审", "Por enviar"), "gray"],
		demand: [t("待审批", "En aprobación"), "orange"],
		returned: [t("已退回", "Devuelta"), "red"],
		code: [t("待补物料", "Falta artículo"), "orange"],
		quote: [t("待报价", "Por cotizar"), "blue"],
		compare: [t("待选商", "Por seleccionar"), "blue"],
		award: [t("选商待审", "Selección por aprobar"), "orange"],
		order: [t("待下单", "Por ordenar"), "green"],
		ordered: [t("已转订单", "Con orden"), "gray"],
		receive: [serviceDesk ? t("待验收", "Por aceptar") : t("待入库", "Por recibir"), "purple"],
		done: [serviceDesk ? t("已验收", "Aceptada") : t("已入库", "Recibida"), "gray"],
	};
}

function nextStep(row) {
	const can = (key) => row.actions?.includes(key);
	const demand = demandState(row);
	if (row.mirror_only || row.oa_status) {
		const oa = oaPhase(row);
		if (row.has_order && (row.mirror_only || row.status !== "Ordered"))
			return [row.oa_step || "ordered"];
		if (oa === "withdrawn" || oa === "refused") return [oa];
		if (row.mirror_only && row.oa_task && !row.historical && oa === "running")
			return [
				"demand",
				row.oa_proxy_for ? t("代审批", "Suplencia") : t("审批", "Revisar"),
				"ledger_oa",
			];
		if (row.mirror_only)
			return [row.historical ? "historical" : oa === "running" ? "running" : "completeInfo"];
		if (
			row.transition &&
			row.status === "Sourcing" &&
			demand === "Approved" &&
			!row.quoted_count
		) {
			if (row.transition !== "quote")
				return ["completeInfo", can("correct_request") && t("核对资料", "Revisar")];
			return [
				"quote",
				can("save_offer")
					? quoteActionLabel
					: can("correct_request") && t("补物料", "Completar"),
				row.quote_entry,
			];
		}
	}
	if (row.status === "Ordered") {
		if (row.can_accept) return ["receive", t("验收", "Aceptar"), "accept"];
		if (row.receivable?.length) return ["receive", t("确认入库", "Recibir"), "receipt"];
		return [row.fulfilment || "ordered"];
	}
	if (demand === "Pending")
		return ["demand", row.can_review_demand && t("审批", "Revisar"), "demand-review"];
	if (demand === "Returned") return ["returned", row.can_revise && t("补充资料", "Corregir")];
	if (row.service_work) {
		const { stage, can_act } = row.service_work;
		return [stage, can_act && serviceAction(stage)?.label, "service"];
	}
	if (demand === "NotSubmitted")
		return ["submit", row.submission_entry && submitDemandLabel, row.submission_entry];
	if (row.status === "Pending Approval") {
		const review = row.can_review_selection || can("decide_selection");
		return ["award", review && t("审批", "Revisar"), row.can_review_selection ? "review" : ""];
	}
	if (row.status === "Approved")
		return ["order", can("create_draft_orders") && t("生成订单", "Generar orden")];
	if (row.agency?.status === "Pending")
		return [
			"confirmBU",
			row.can_confirm_agency && t("确认报价", "Confirmar cotización"),
			"internal",
		];
	if (row.agency?.status === "Returned")
		return ["negotiate", can("select_offer") && t("重新报价", "Volver a cotizar")];
	if (row.agency?.status === "Confirmed")
		return ["confirmedBU", can("submit_selection") && t("选商送审", "Enviar selección")];
	if (row.agency && can("submit_selection") && row.agency.status !== "Confirmed")
		return ["internal", t("内部报价", "Cotización interna")];
	if (row.status === "Rejected")
		return [
			"returned",
			(can("select_offer") || can("save_offer")) && t("重新比价", "Revisar ofertas"),
		];
	if (row.needs_codes) return ["code", t("填写编码", "Asignar códigos")];
	if (can("confirm_item") || (!can("save_offer") && can("correct_request")))
		return ["code", t("补充资料", "Completar")];
	if (row.coverage === "full" || (row.line_count && row.line_count === row.quoted_count))
		return [
			"compare",
			(can("select_offer") || can("submit_selection")) && t("比价选商", "Comparar"),
		];
	return ["quote", can("save_offer") && quoteActionLabel, row.quote_entry];
}

function oaPhase(row) {
	return archiveStatus({ status: row.oa_status, result: row.oa_result });
}

function ledgerParty(ctx, code) {
	return (
		ctx.unit_labels?.[code] ||
		(ctx.business_units?.[code] ? code + " · " + ctx.business_units[code] : code)
	);
}

function ledgerEntry(row, ctx) {
	const [stage, action, task] = nextStep(row);
	const folio =
		row.source_type === "OA"
			? row.source_ref?.business_id || ""
			: row.group_request || row.source_name || row.assigned_order || row.name;
	const items = row.item_preview || [];
	const subject = serviceDesk ? row.title || requestTitle(row) : requestTitle(row);
	const company = row.unit || row.beneficiary_company || row.company || "";
	const day = String(row.requested_at || "").slice(0, 10);
	const person = row.applicant || "";
	const party = ledgerParty(ctx, company);
	const search = [
		party,
		row.company,
		row.name,
		assignmentLabel(row),
		row.oa_proxy_for,
		...(row.reviewers || []),
		...(row.buyers || []),
		row.group_request,
		row.source_name,
		row.source_ref?.oa_code,
		folio,
		row.title,
		person,
		row.assigned_order,
		...(row.purchase_orders || []),
		row.service?.reference,
		row.service?.department,
		row.service?.acceptor,
		...items.flatMap((line) => [
			line.item_code,
			line.requested_code,
			line.item_name,
			line.specification,
		]),
	]
		.join(" ")
		.toLocaleLowerCase();
	return {
		row,
		stage,
		action,
		task,
		folio,
		subject,
		company,
		party,
		day,
		person,
		search,
		budget: row.requested_amount,
	};
}

function approvalStages() {
	return {
		acceptance: t("BU 入库验收", "Recepción por unidad"),
		"demand-review": t("需求审批", "Requisición"),
		ledger_oa: t("钉钉审批", "DingTalk"),
		review: t("选商审批", "Selección"),
		internal: t("BU 报价确认", "Cotización interna"),
		service: t("内部服务报价确认", "Cotización de servicio interno"),
		maquila: t("加工审批", "Maquila"),
	};
}

function signatureLabel(event) {
	const label = event.proxy
		? t("钉钉代审批", "Suplencia en DingTalk")
		: approvalStages()[event.mode];
	return label + " · " + (event.approved ? t("已通过", "Aprobada") : t("已退回", "Devuelta"));
}

async function showApprovals(desk, revision) {
	const reviewed = !!desk.reviewed;
	const data = await groupApi(
		reviewed ? "procurement_ledger.reviewed" : "procurement_ledger.approvals",
		{},
		"GET"
	);
	if (desk.revision !== revision) return;
	const categories = { ...typeLabels, Subcontract: t("委外加工", "Maquila") };
	const stages = approvalStages();
	const tab = (
		key,
		label,
		current
	) => `<button type="button" class="btn btn-sm" data-act="review_tab" data-key="${key}"
		aria-pressed="${current}">${label}${
		current ? ' <span class="src-count" data-review-count></span>' : ""
	}</button>`;
	const f = desk.filters;
	desk.inbox = data.rows.map((row) => {
		const filterStage = row.mode === "selection" ? "review" : row.mode;
		const lane = categories[row.purchase_type],
			stage = row.oa_proxy_for
				? t("钉钉代审批", "Suplencia en DingTalk")
				: stages[filterStage];
		const who = [row.applicant, row.unit || companyLabel(row.company)]
			.filter(Boolean)
			.join(" · ");
		const search = [
			row.name,
			row.title,
			row.folio,
			lane,
			stage,
			who,
			row.company,
			row.oa_proxy_for,
			...(row.trail || []).map(signatureLabel),
			...(row.item_preview || []).map((line) => line.item_name),
		]
			.join(" ")
			.toLocaleLowerCase();
		return { ...row, key: approvalKey(row), lane, stage, filterStage, who, search };
	});
	desk.root.innerHTML = `<div class="src-review-tools">
		<div class="src-tabs" role="group">${tab("pending", t("待我审批", "Por aprobar"), !reviewed)}
			${tab("reviewed", t("我已审批", "Mis revisiones"), reviewed)}</div>
		<input class="form-control input-sm" type="search" data-review-search value="${esc(f.search)}"
			placeholder="${t(
				"搜索单号、申请人、BU 或需求",
				"Buscar folio, solicitante, unidad o concepto"
			)}" aria-label="${t("搜索待审批", "Buscar solicitudes")}">
		<select class="form-control input-sm" data-review-kind aria-label="${t(
			"采购类型",
			"Tipo de compra"
		)}">${ledgerOptions(
		{ "": t("全部类型", "Todos los tipos"), ...categories },
		f.category
	)}</select>
		<select class="form-control input-sm" data-review-stage aria-label="${t(
			"审批环节",
			"Etapa"
		)}">${ledgerOptions(
		{ "": t("全部环节", "Todas las etapas"), ...stages },
		f.stage
	)}</select>
		${button("retry", t("刷新", "Actualizar"))}</div>
		${
			data.review_unavailable
				? notice(
						t(
							"部分来源暂时无法核对，请稍后刷新。",
							"No se pudieron verificar todos los orígenes. Actualiza más tarde."
						)
				  )
				: ""
		}
		${reviewed ? "" : batchSummary(desk)}
		<div class="src-reviews">
			<div class="src-review-queue">
				${
					reviewed
						? ""
						: `<div class="src-bar src-review-select">
					<label><input type="checkbox" data-select-visible aria-label="${t(
						"全选当前结果",
						"Seleccionar todos los resultados visibles"
					)}">
						${t("全选", "Todas")}</label>
					<div class="src-actions" data-review-batch hidden>
						<button type="button" data-review-clear class="btn btn-sm btn-default">${t(
							"清空",
							"Limpiar"
						)}</button>
						${button("review_batch", "", { primary: true, extra: 'aria-haspopup="dialog"' })}
					</div>
					<span data-review-hidden role="status"></span>
				</div>`
				}
				<div data-review-list></div>
			</div>
			<div data-review-detail></div>
		</div>`;
	for (const [field, key] of [
		["search", "search"],
		["kind", "category"],
		["stage", "stage"],
	]) {
		desk.root
			.querySelector("[data-review-" + field + "]")
			.addEventListener(field === "search" ? "input" : "change", (e) => {
				f[key] = e.target.value;
				return showDecision(desk, desk.doc?.name);
			});
	}
	if (!reviewed) bindApprovalSelection(desk);
	if (typeof ResizeObserver !== "undefined") {
		const panel = desk.root.querySelector(".src-reviews");
		desk.reviewSize?.disconnect();
		desk.reviewSize = new ResizeObserver(() => {
			if (panel.getClientRects().length)
				panel.style.setProperty(
					"--review-top",
					Math.ceil(panel.getBoundingClientRect().top) + "px"
				);
		});
		desk.reviewSize.observe(desk.root);
		desk.reviewSize.observe(document.documentElement);
	}
	return showDecision(desk, desk.reviewName);
}

async function showDecision(desk, name) {
	const { search, category, stage } = desk.filters;
	const term = search.trim().toLocaleLowerCase();
	const rows = desk.inbox.filter(
		(r) =>
			(!category || r.purchase_type === category) &&
			(!stage || r.filterStage === stage || r.trail?.some((e) => e.mode === stage)) &&
			r.search.includes(term)
	);
	const selected = rows.find((r) => r.name === name) || rows[0];
	const list = desk.root.querySelector("[data-review-list]");
	desk.root.querySelector("[data-review-count]").textContent =
		rows.length === desk.inbox.length ? rows.length : rows.length + " / " + desk.inbox.length;
	if (!desk.reviewed)
		approvalSelection(
			desk,
			rows.filter((r) => r.mode !== "service")
		);
	list.innerHTML =
		rows
			.map((row) => {
				const signed = row.trail?.filter((e) => !stage || e.mode === stage).at(-1);
				return `<div class="src-choice">${
					desk.reviewed || row.mode === "service"
						? ""
						: `<input type="checkbox" data-review-check="${esc(
								row.key
						  )}" aria-label="${esc(row.folio)}" ${
								desk.chosen.has(row.key) ? "checked" : ""
						  }>`
				}
		<button type="button" data-act="review_pick" data-key="${esc(row.name)}" aria-pressed="${
					row === selected
				}">
		<span><b>${esc(row.lane)}</b> ${
					signed
						? badge(signatureLabel(signed), signed.approved ? "green" : "orange")
						: badge(row.stage, "orange")
				}</span>
		<strong>${esc(row.title || row.item_preview?.[0]?.item_name || row.folio)}</strong>
		<small>${esc(row.who)}</small>
		<small>${esc(row.folio)} · ${esc(
					String(signed?.at || row.requested_at || "").slice(0, 10)
				)}</small></button></div>`;
			})
			.join("") ||
		notice(
			desk.inbox.length
				? t("没有符合条件的申请", "Sin coincidencias")
				: desk.reviewed
				? t("暂无已审批记录", "Sin revisiones realizadas")
				: t("暂无待审批的采购需求", "Sin solicitudes por aprobar")
		);
	const root = desk.reviewRoot;
	if (selected && selected.name === desk.doc?.name) return;
	const revision = ++desk.revision;
	desk.doc = null;
	desk.reviewName = selected?.name;
	root.innerHTML = selected ? notice(loading) : "";
	if (!selected) return;
	root.scrollTop = 0;
	try {
		if (desk.reviewed) return await showSigned(desk, selected, revision);
		switch (selected.mode) {
			case "demand-review":
				return await demandReviewShow(desk, selected.name, revision);
			case "review":
			case "selection":
				return await groupShow(
					desk,
					selected.name,
					"review",
					revision,
					selected.mode === "selection"
				);
			case "ledger_oa": {
				desk.doc = selected;
				desk.ledger = [{ row: selected, task: selected.mode, folio: selected.folio }];
				const proxy = selected.oa_proxy_for;
				const label = proxy ? t("代审批", "Revisar en suplencia") : t("审批", "Revisar");
				root.innerHTML = `<div class="src-bar">${badge(selected.oa_node, "orange")}
					<div class="src-actions">${button("ledger_oa", label, {
						key: selected.name,
						primary: true,
						extra: 'aria-haspopup="dialog"',
					})}</div></div>
					<h2>${esc(selected.title || selected.folio)}</h2>
					<div class="src-facts"><span>${esc(selected.folio)}</span><span>${esc(selected.who)}</span>
					${proxy ? `<strong>${t("原审批人", "Responsable original")} · ${esc(proxy)}</strong>` : ""}
					<strong>${money(selected.requested_amount, selected.currency)}</strong></div>
					${procurementTrack(selected, {
						request: { done: true },
						review: { active: true, state: selected.oa_node || selected.stage },
					})}
					${lineTable({ source_type: "OA", ding_stage: "comparison", lines: selected.item_preview })}`;
				return;
			}
			case "acceptance":
				return await acceptanceDetail(desk, selected, revision);
			case "internal":
				return await agencyReview(desk, selected.name, revision);
			case "service":
				return await groupShow(desk, selected.name, "service", revision);
			case "maquila":
				return await subcontractReview(desk, selected.name, revision);
		}
	} catch {
		if (revision === desk.revision) root.innerHTML = retryRead();
	}
}

async function showSigned(desk, row, revision) {
	const data = await groupApi(
		"procurement_ledger.reviewed",
		{ mode: row.mode, name: row.name },
		"GET"
	);
	if (revision !== desk.revision) return;
	const doc = (desk.doc = { ...row, ...data, actions: [] });
	const latest = doc.trail.at(-1);
	let progress, lines;
	if (doc.batch_status) {
		progress = procurementTrack(doc, {
			order: { done: true },
			receipt: { done: true },
			unit: {
				done: doc.batch_status === "Approved",
				returned: doc.batch_status === "Returned",
				active: doc.batch_status === "Returned" || doc.batch_status === "Pending",
				state: batchState(doc.batch_status),
			},
		});
		lines = receiptFacts(doc);
	} else if (doc.approval_flow) {
		progress = approvalFlow(doc);
		lines = approvalDemandLines(doc);
	} else {
		const phase = doc.oa_status && oaPhase(doc);
		const running = phase === "running",
			returned =
				phase === "refused" || phase === "withdrawn" || (!phase && !latest.approved);
		const ordered = !!doc.orders?.length;
		if (ordered) doc.status = "Ordered";
		progress = procurementTrack(doc, {
			request: { done: true },
			review: {
				active: running || returned,
				returned,
				done: phase ? phase === "approved" : latest.approved,
				state: phase ? archiveLabels()[phase] : returned ? ledgerStages().returned[0] : "",
			},
			order: {
				done: ordered,
				active: !ordered && !running && !returned && row.mode === "maquila",
			},
		});
		lines =
			doc.mode === "ledger_oa"
				? lineTable({
						source_type: "OA",
						ding_stage: "comparison",
						lines: doc.item_preview || [],
				  })
				: approvalDemandLines(doc);
		if (doc.reason) lines = notice(doc.reason) + lines;
	}
	desk.reviewRoot.innerHTML = `<div class="src-facts">${doc.trail
		.map(
			(e) =>
				`<span>${badge(signatureLabel(e), e.approved ? "green" : "orange")}${
					e.mode === "service" ? " · " + serviceAmount(e, doc.currency) : ""
				} · ${esc(String(e.at).slice(0, 16).replace("T", " "))}</span>`
		)
		.join("")}</div>
		<h2>${esc(doc.title || doc.folio)}</h2><div class="src-facts"><span>${esc(row.who)}</span>
		<span>${esc(row.folio)}</span>${
		doc.source_ref ? originalApproval(doc) : ""
	}</div>${progress}${lines}`;
}

async function subcontractReview(desk, name, revision) {
	const page = "procurement-subcontract";
	if (!frappe.renderMaquilaReview) {
		await frappe.views.pageview.with_page(page, () => {
			const doc = window.locals.Page[page];
			frappe.dom.eval(doc.__script || doc.script);
			frappe.dom.set_style(doc.style || "");
		});
	}
	if (revision !== desk.revision) return;
	const { rows } = await groupApi("maquila_requests.queue", { review: name }, "GET");
	if (revision !== desk.revision) return;
	if (!rows[0]?.can_review || rows[0].name !== name) {
		desk.reviewRoot.innerHTML =
			notice(t("这张申请已不在待办中。", "Esta solicitud ya no está pendiente.")) +
			button("retry", t("刷新", "Actualizar"));
		return;
	}
	desk.doc = rows[0];
	frappe.renderMaquilaReview(desk.reviewRoot, desk.doc, () => desk.show());
	desk.reviewRoot.insertAdjacentHTML?.(
		"afterbegin",
		noteButton("DLP Maquila Request", name, "review", t("需求审批", "Aprobación de solicitud"))
	);
}

async function ledgerShow(desk, revision, preset) {
	const readLedger = () => groupApi("procurement_ledger.ledger", { stream }, "GET");
	let data = await readLedger();
	if (desk.revision !== revision) return;
	if (preset) {
		desk.filters = {
			...ledgerFilters(),
			...{
				mine: { mine: true },
				approvals: { stage: "demand", todo: true },
				review: { stage: "award" },
				quotes: { stage: "quotations" },
				orders: { stage: "orders" },
			}[preset],
		};
	}
	const render = (recovering) => {
		desk.groupContext = data.context;
		desk.actions = data.context.buyer && data.context.can_create ? ["create_manual"] : [];
		desk.ledger = data.rows.map((row) => ledgerEntry(row, data.context));
		desk.partial =
			data.dingtalk_unavailable || data.dingtalk_partial || data.review_unavailable;
		desk.recoveringTasks = recovering;
		ledgerRender(desk);
	};
	const retry = stream === "Production" && data.oa_task_timeout === true;
	render(retry);
	globalThis.DLPDeskFirstLoad?.warmPurchasing?.();
	if (retry) {
		// Keep the partial list usable. Only repeat this GET, never a decision or a receipt.
		const latest = await readLedger().catch(() => null);
		if (revision !== desk.revision || frappe.get_route()[0] !== route) return;
		if (latest && !latest.dingtalk_unavailable) data = latest;
		render(false);
	}
}

function ledgerOptions(items, value) {
	return Object.entries(items)
		.map(
			([key, label]) =>
				`<option value="${esc(key)}"${key === value ? " selected" : ""}>${esc(
					label
				)}</option>`
		)
		.join("");
}

function ledgerScopes() {
	return {
		quotations: {
			label: t("报价与选商", "Cotizaciones y selección"),
			matches: (r) =>
				[
					"quote",
					"compare",
					"award",
					"order",
					"code",
					"internal",
					"confirmBU",
					"confirmedBU",
					"negotiate",
				].includes(r.stage) || r.row.status === "Rejected",
		},
		orders: {
			label: t("全部已转订单", "Todas con orden"),
			matches: (r) => r.row.status === "Ordered" || r.row.has_order,
		},
	};
}

function filterLedgerStage(desk, rows, stages) {
	const selected = desk.filters.stage;
	const counts = new Map();
	for (const { stage } of rows) counts.set(stage, (counts.get(stage) || 0) + 1);
	const options = { "": t("全部状态", "Todos los estados") };
	const label = (name, count) => (desk.partial ? name : name + " (" + number(count) + ")");
	for (const [key, [name]] of Object.entries(stages)) {
		if (counts.has(key) || selected === key) options[key] = label(name, counts.get(key) || 0);
	}
	const scope = ledgerScopes()[selected];
	const records = !selected
		? rows
		: rows.filter(scope ? scope.matches : (r) => r.stage === selected);
	if (scope) options[selected] = label(scope.label, records.length);
	desk.root.querySelector('[data-ledger="stage"]').innerHTML = ledgerOptions(options, selected);
	return records;
}

function archiveLabel() {
	return serviceDesk
		? t("钉钉服务归档", "Archivo de servicios de DingTalk")
		: t("钉钉采购归档", "Archivo de compras de DingTalk");
}

function archiveLink(ctx) {
	if (stream === "Production" || stream === "Trade") return "";
	return ctx.buyer ? `<a href="/desk/${route}/history">${archiveLabel()}</a>` : "";
}

function ledgerTools(ctx, rows) {
	const goods = !serviceDesk;
	const more = [
		...Object.entries(ledgerScopes())
			.filter(([, scope]) => rows.some(scope.matches))
			.map(([key, scope]) => button("ledger_scope", scope.label, { key })),
		goods && ctx.buyer && button("ledger_matches", t("匹配管理", "Coincidencias guardadas")),
		ctx.admin &&
			stream === "Production" &&
			button("ledger_proxy_history", t("代审批记录", "Historial de suplencias")),
		archiveLink(ctx),
		serviceDesk &&
			ctx.buyer &&
			ctx.can_create &&
			ctx.service_configured &&
			button("history_service", t("参考钉钉历史", "Consultar historial de DingTalk")),
		serviceDesk &&
			ctx.can_receive &&
			`<a href="${servicesPath}/accept">${t("我的验收", "Mis aceptaciones")}</a>`,
		ctx.buyer &&
			frappe.model.can_read("Supplier Quotation") &&
			`<a href="/desk/supplier-quotation">${t(
				"供应商报价单",
				"Cotizaciones de proveedores"
			)}</a>`,
		ctx.admin &&
			button(
				"group_config",
				t("签约公司与钉钉审批", "Empresa y autorizaciones de DingTalk")
			),
		ctx.admin && button("group_template", t("钉钉订单模板", "Formato de DingTalk")),
		button("retry", t("刷新", "Actualizar")),
	].filter(Boolean);
	const create =
		!projectDesk &&
		(goods
			? ctx.can_request_goods ?? ctx.can_create
			: ctx.can_create && ctx.service_configured)
			? button(
					goods ? "new_goods" : "new_service",
					goods
						? t("新建需求", "Nueva solicitud")
						: t("新建服务需求", "Solicitar servicio"),
					{ primary: true }
			  )
			: serviceDesk && ctx.admin && !ctx.service_configured
			? button("setup_service", t("启用服务采购", "Habilitar servicios"), { primary: true })
			: "";
	return `<div class="sl-tools">
		${
			ctx.admin && goods && !projectDesk
				? button("buyer_config", t("采购分配规则", "Reglas de asignación"))
				: ""
		}
		${ctx.admin ? button("flow_config", t("审批流", "Flujo de aprobación")) : ""}
		${
			projectDesk
				? `<a class="btn btn-default btn-sm" href="/desk/procurement-projects">${t(
						"设备工程与研发",
						"Equipos, obras e I+D"
				  )}</a>`
				: ""
		}
		${
			goods && stream !== "Trade" && ctx.buyer
				? `<a class="btn btn-default btn-sm" href="/desk/${route}/comparison">${t(
						"近两月归档",
						"Archivo de 2 meses"
				  )}</a>`
				: ""
		}
		${
			stream === "Production" && ctx.buyer && frappe.model.can_read("Material Request")
				? `<a class="btn btn-default btn-sm" href="/desk/${route}/shortages">${t(
						"缺料清单",
						"Faltantes"
				  )}</a>`
				: ""
		}
		${
			goods && (ctx.buyer || ctx.reviewer)
				? button("ledger_dual", t("采购付款与对账", "Pagos y conciliación"))
				: ""
		}${create}<details class="sl-more"><summary class="btn btn-sm btn-default" aria-label="${t(
		"更多",
		"Más"
	)}">•••</summary><div>${more.join("")}</div></details></div>`;
}

function ledgerRender(desk) {
	const f = desk.filters,
		ctx = desk.groupContext;
	const companies = [
		...new Set(
			[...(ctx.companies || []), ...desk.ledger.map((r) => r.company), f.company].filter(
				Boolean
			)
		),
	].sort();
	const count = desk.ledger.filter((r) => r.action).length;
	const tab = (key, label, active) =>
		`<button data-act="ledger_tab" data-key="${key}" aria-pressed="${active}">${label}</button>`;
	const query = serviceDesk
		? t("服务、单号、申请人或审批人", "Servicio, folio, solicitante o responsable")
		: t(
				"物料、编码、单号、申请人或审批人",
				"Artículo, código, folio, solicitante o responsable"
		  );
	const select = (field, label, options) =>
		`<select class="form-control" aria-label="${label}" data-ledger="${field}">${ledgerOptions(
			{ "": label, ...options },
			f[field]
		)}</select>`;
	const more = f.source_type || f.category || f.oa;
	const categories = [
		...new Set(
			desk.ledger
				.map((e) => e.row.category)
				.concat(f.category)
				.filter(Boolean)
		),
	];
	const filters = !serviceDesk
		? `<details class="sl-more sl-extra"><summary class="btn btn-sm ${
				more ? "btn-primary" : "btn-default"
		  }" aria-label="${t("更多筛选", "Más filtros")}">${t("筛选", "Filtros")}</summary>
		<div>${select("source_type", t("全部来源", "Todos los orígenes"), sources)}
		${
			stream === "Production" && ctx.buyer
				? select("oa", t("钉钉审批状态", "Estado en DingTalk"), archiveLabels())
				: ""
		}
		${
			categories.length
				? select(
						"category",
						t("全部类别", "Todas las categorías"),
						Object.fromEntries(categories.map((c) => [c, categoryLabel(c)]))
				  )
				: ""
		}</div></details>`
		: "";
	const dates =
		f.from || f.to ? (f.from || "…") + " – " + (f.to || "…") : t("申请日期", "Fecha");
	const problem = desk.recoveringTasks
		? notice(
				t(
					"正在重新读取钉钉审批节点，待办暂不完整。",
					"Actualizando las tareas de DingTalk. La lista de pendientes está incompleta."
				)
		  )
		: desk.partial
		? notice(
				t(
					"部分来源暂时无法读取，列表与待办数量可能不完整。",
					"Algunos orígenes no están disponibles. La lista y el total pueden estar incompletos."
				)
		  ) + button("retry", t("重试", "Reintentar"))
		: "";
	desk.root.innerHTML = `<div class="sl-desk">
		<header><nav>${tab("all", t("采购台账", "Registro de compras"), !f.todo)}
			${tab(
				"todo",
				t("我的待办", "Mis pendientes") +
					` <span class="src-count">${desk.partial ? "—" : number(count)}</span>`,
				f.todo
			)}</nav>${ledgerTools(ctx, desk.ledger)}</header>
		<div class="sl-filters"><label class="sl-search">${
			frappe.utils.icon?.("search", "sm") || ""
		}<input class="form-control" type="search" value="${esc(
		f.search
	)}" placeholder="${query}" aria-label="${query}"></label>
			${select(
				"company",
				t("全部 BU / 公司", "Todas las unidades y empresas"),
				Object.fromEntries(companies.map((c) => [c, ledgerParty(ctx, c)]))
			)}
			${select("stage", t("全部状态", "Todos los estados"), {})}
			${button("ledger_dates", dates)}${filters}
			<label class="sl-mine"><input type="checkbox" data-ledger="mine" ${f.mine ? "checked" : ""}>${t(
		"我发起的",
		"Mis solicitudes"
	)}</label>
			${button("ledger_reset", t("重置", "Restablecer"))}
		</div>
		${problem}${
		ctx.rehearsal
			? notice(
					t("隔离测试 · 不发送钉钉订单。", "Pruebas · No se envían pedidos a DingTalk.")
			  )
			: ""
	}
		${
			serviceDesk && !ctx.service_configured
				? notice(
						t(
							"请由 Administrator 启用共用非库存服务项目。",
							"Solicita a Administrator que habilite el servicio sin inventario."
						)
				  )
				: ""
		}
		<div data-results aria-live="polite"></div></div>`;
	const search = desk.root.querySelector("[type=search]");
	search.addEventListener("input", () => {
		f.search = search.value;
		f.offset = 0;
		ledgerGrid(desk);
	});
	desk.root.querySelectorAll("[data-ledger]").forEach((el) =>
		el.addEventListener("change", () => {
			f[el.dataset.ledger] = el.type === "checkbox" ? el.checked : el.value;
			f.offset = 0;
			if (el.closest("details")) ledgerRender(desk);
			else ledgerGrid(desk);
		})
	);
	desk.root.querySelectorAll(".sl-more").forEach((menu) => {
		menu.addEventListener("focusout", (e) => {
			if (!menu.contains(e.relatedTarget)) menu.open = false;
		});
		menu.addEventListener("keydown", (e) => {
			if (e.key === "Escape") menu.open = false;
		});
		menu.addEventListener("click", (e) => {
			if (e.target.closest("a,button")) menu.open = false;
		});
	});
	ledgerGrid(desk);
}

function ledgerGrid(desk) {
	const f = desk.filters,
		stages = ledgerStages();
	const q = f.search.trim().toLocaleLowerCase();
	const matching = desk.ledger.filter(
		(r) =>
			(!f.todo || r.action) &&
			(!f.mine || r.row.mine) &&
			(!f.oa || (r.row.oa_status && oaPhase(r.row) === f.oa)) &&
			(!f.company ||
				r.company === f.company ||
				(serviceDesk && [r.row.company, r.row.beneficiary_company].includes(f.company))) &&
			(!q || r.search.includes(q)) &&
			(!f.from || (r.day && r.day >= f.from)) &&
			(!f.to || (r.day && r.day <= f.to)) &&
			(!f.source_type || r.row.source_type === f.source_type) &&
			(!f.category || r.row.category === f.category)
	);
	const records = filterLedgerStage(desk, matching, stages);
	const value = (r) => (f.sort === "stage" ? stages[r.stage][0] : r[f.sort]);
	records.sort((a, b) => {
		const x = value(a),
			y = value(b);
		if (x == null || y == null || x === "" || y === "")
			return Number(x == null || x === "") - Number(y == null || y === "");
		const diff =
			f.sort === "budget"
				? (a.row.currency || "").localeCompare(b.row.currency || "") ||
				  Number(x) - Number(y)
				: String(x).localeCompare(String(y), es ? "es-MX" : "zh-CN", { numeric: true });
		return f.desc ? -diff : diff;
	});
	const total = records.length;
	f.offset = Math.min(f.offset, Math.max(0, Math.floor((total - 1) / f.size) * f.size));
	const visible = records.slice(f.offset, f.offset + f.size);
	const oaOnly = desk.ledger.length && desk.ledger.every((r) => r.row.source_type === "OA");
	const columns = {
		subject: serviceDesk ? t("服务名称", "Servicio") : t("物料名称", "Artículo"),
		company: t("BU / 公司", "Unidad / Empresa"),
		person: t("申请人", "Solicitante"),
		day: t("申请日期", "Fecha"),
		budget: t("预算", "Presupuesto"),
		stage: t("当前状态", "Estado"),
		work: t("操作", "Acción"),
		folio: oaOnly ? t("钉钉审批号", "Folio de DingTalk") : t("需求单号", "Solicitud"),
	};
	const heads = Object.entries(columns).map(([key, label]) =>
		key === "work"
			? `<th class="sl-work">${label}</th>`
			: `<th class="sl-${key}"${
					f.sort === key ? ` aria-sort="${f.desc ? "descending" : "ascending"}"` : ""
			  }>
		<button data-act="ledger_sort" data-key="${key}">${label}${
					key === f.sort ? (f.desc ? " ↓" : " ↑") : ""
			  }</button></th>`
	);
	const body = visible.map((entry) => ledgerRow(entry, stages, q)).join("");
	const empty = `<tr><td colspan="8" class="sl-empty">${
		desk.partial
			? t("未能完整读取记录", "Datos incompletos")
			: f.todo
			? t("没有符合条件的待办", "No hay pendientes con estos filtros")
			: t("没有符合条件的采购记录", "No hay compras con estos filtros")
	}</td></tr>`;
	const pageBtn = (act, label, disabled) =>
		button(act, label, { extra: disabled ? "disabled" : "" });
	const paged = total > f.size,
		last = f.offset + f.size >= total;
	const range = `${total ? f.offset + 1 : 0}–${f.offset + visible.length} / ${total}`;
	const summary = desk.partial
		? t("数据不完整", "Datos incompletos")
		: t(
				"已显示全部 " + number(total) + " 条",
				total === 1
					? "Se muestra el único registro"
					: "Se muestran los " + number(total) + " registros"
		  );
	desk.root.querySelector('[data-act="ledger_reset"]').hidden = !(
		q ||
		f.company ||
		f.stage ||
		f.from ||
		f.to ||
		f.mine ||
		f.source_type ||
		f.category ||
		f.oa
	);
	desk.root.querySelector("[data-results]").innerHTML = `<div class="sl-frame"><table>
		<thead><tr>${heads.join("")}</tr></thead><tbody>${body || empty}</tbody></table></div>
		<div class="sl-pages"><span${!paged && total && !desk.partial ? " hidden" : ""}>${
		es ? number(total) + " registros" : "共 " + number(total) + " 条"
	}</span>
		${pageSizeSelect(f.size)}
		<span>${paged || !total ? range : summary}</span>
		${
			paged
				? pageBtn("ledger_prev", t("上一页", "Anterior"), !f.offset) +
				  pageBtn("ledger_next", t("下一页", "Siguiente"), last)
				: ""
		}
		${last && !f.todo ? archiveLink(desk.groupContext) : ""}</div>`;
	bindPageSize(desk, total);
}

function pageSizeSelect(value) {
	const size = Object.fromEntries(
		[10, 30, 50, 100].map((n) => [n, t(n + " 条 / 页", n + " por pág.")])
	);
	return `<select class="form-control w-auto" data-sl-size aria-label="${t(
		"每页条数",
		"Filas por página"
	)}">${ledgerOptions(size, String(value))}</select>`;
}

function bindPageSize(desk, total) {
	desk.root.querySelector("[data-sl-size]").addEventListener("change", (event) => {
		const size = Number(event.target.value);
		if (desk.tab === "history" || total > Math.min(size, desk.filters.size))
			frappe.utils.scroll_page_to_top();
		desk.filters.size = size;
		desk.filters.offset = 0;
		if (desk.tab === "history") {
			desk.start = 0;
			return archiveList(desk);
		}
		ledgerGrid(desk);
	});
}

function ledgerProgress(row, stage, label, href) {
	const names =
		([
			"quote",
			"compare",
			"code",
			"completeInfo",
			"internal",
			"negotiate",
			"confirmedBU",
			"order",
		].includes(stage) || row.status === "Rejected"
			? row.buyers
			: row.reviewers) || [];
	const who = row.service_work
		? row.service_work.assigned
		: names.length
		? names[0] + (names.length > 1 ? " +" + (names.length - 1) : "")
		: stage === "award" && !row.group_request
		? t("采购经理", "Gerencia de compras")
		: "";
	const text = badge(...label) + (who ? `<small>${esc(who)}</small>` : "");
	if (row.mode === "accept" || row.mirror_only) return text;
	const title = esc([progressLabel, ...names].join(" · "));
	const attrs = `class="sl-progress" title="${title}" aria-label="${esc(label[0])} · ${title}"`;
	return row.mode
		? `<a href="${esc(href)}" ${attrs}>${text}</a>`
		: `<button type="button" data-act="flow" data-key="${esc(
				row.name
		  )}" aria-expanded="false" ${attrs}>${text}</button>`;
}

function orderRefs(row) {
	return (row.purchase_orders || [])
		.map(
			(name) =>
				`<a class="d-block" href="/desk/purchase-order/${encodeURIComponent(name)}">${esc(
					name
				)}</a>`
		)
		.join("");
}

function oaNote(row) {
	if (!row.oa_status) return "";
	if (row.oa_checking)
		return `<small class="d-block text-warning">${t(
			"核对钉钉结果",
			"Verificar en DingTalk"
		)}</small>`;
	if (row.oa_proxy_for)
		return `<small class="d-block text-muted" title="${esc(row.oa_node)}">${esc(
			row.oa_proxy_for
		)}</small>`;
	if (row.oa_node) return `<small class="d-block text-muted">${esc(row.oa_node)}</small>`;
	const phase = oaPhase(row);
	const review =
		row.status === "Sourcing" &&
		!row.quoted_count &&
		{
			items: t("物料编码待核", "Revisar códigos"),
			amount: t("申请与明细金额不符", "Importes distintos"),
			precision: t("原单精度超出订单限制", "Decimales no admitidos en la orden"),
			check: t("核对数量、单价和金额", "Revisar cantidades e importes"),
		}[row.transition];
	const payment =
		row.cashier_review === "recorded"
			? t("有出纳记录，先核对", "Verificar pago registrado")
			: row.cashier_review === "unknown"
			? t("付款待核", "Pago por verificar")
			: "";
	return (
		`<small class="d-block text-muted">${t("钉钉", "DingTalk")} · ${
			archiveLabels()[phase]
		}</small>` +
		(review ? `<small class="d-block">${review}</small>` : "") +
		(payment ? `<small class="d-block text-warning">${payment}</small>` : "")
	);
}

function expandArrow(row, subject) {
	return button("expand", "›", {
		key: row.name,
		extra: `data-chevron aria-expanded="false" aria-label="${esc(
			t("展开明细", "Ver partidas") + " " + subject
		)}"`,
	});
}

function mirrorActions(row, target, stage, task, action) {
	const lines = row.item_preview?.length
		? button("expand", t("明细", "Detalle"), {
				key: row.name,
				extra: 'data-lines aria-expanded="false"',
		  })
		: "";
	if (task === "ledger_oa")
		return `<div class="sl-oa-actions">${lines}${button(task, action, {
			key: row.name,
			primary: true,
			extra: 'aria-haspopup="dialog"',
		})}</div>`;
	if (!target || stage !== "running")
		return lines || button("ledger_archive", t("查看", "Ver"), { key: row.name });
	const hint = t(
		"在钉钉打开原流程，由当前节点的审批人处理",
		"Abre la solicitud en DingTalk. Solo puede resolverla el responsable del paso actual."
	);
	const label =
		row.oa_node || row.oa_checking
			? t("查看钉钉", "Ver en DingTalk")
			: t("去钉钉审批", "Revisar en DingTalk");
	const approval = `<a class="sl-ding-review" href="${esc(
		target.href
	)}" target="_blank" rel="noopener noreferrer" title="${esc(hint)}">${label} ↗</a>`;
	return `<div class="sl-oa-actions">${lines}${approval}</div>`;
}

function ledgerRow(entry, stages, query) {
	const { row, stage, action, task, folio, party: company, person, day, budget } = entry;
	const base = "/desk/" + route + "/",
		path = base + encodeURIComponent(row.name);
	const accept = base + "order/" + encodeURIComponent(row.assigned_order || "");
	const href = row.mode === "accept" ? accept : path + (row.mode ? "/" + row.mode : "");
	const link =
		action && task === "accept"
			? accept
			: action && ["review", "demand-review", "internal"].includes(task)
			? path + "/" + task
			: href;
	let control = `<a class="btn btn-sm btn-default" href="${esc(link)}">${
		action || t("查看", "Ver")
	}</a>`;
	if (action && (submitActions.includes(task) || task === "save_offer"))
		control = button(task, action, { key: row.name });
	if (task === "receipt") control = button("ledger_receipt", action, { key: row.name });
	const lines = row.item_preview || [];
	const original =
		row.mirror_only &&
		globalThis.DeepLinkERPPurchaseWorkflow?.approvalTarget?.(folio, row.source_url);
	if (row.mirror_only) control = mirrorActions(row, original, stage, task, action);
	if (row.can_contract)
		control += button("ledger_contract", t("合同", "Contrato"), { key: row.name });
	const first =
		(query &&
			!serviceDesk &&
			lines.find((l) =>
				[l.item_name, l.item_code, l.requested_code, l.specification]
					.join(" ")
					.toLocaleLowerCase()
					.includes(query)
			)) ||
		lines[0];
	const subject = serviceDesk
		? entry.subject
		: first?.item_name || first?.item_code || first?.requested_code || entry.subject;
	const showNumber = String(folio || "—").replace(
		/^(PR-|DLP-SR-)([a-f0-9]{5})[a-f0-9]{13,}([a-f0-9]{4})$/i,
		"$1$2…$3"
	);
	const assigned = row.mine ? t("我", "Yo") : person;
	const cost = budget == null ? "—" : number(budget, 2) + " " + esc(row.currency || "");
	const total = row.line_count || lines.length;
	const lineInfo = serviceDesk
		? row.service?.reference
		: [
				first?.item_code !== subject && first?.item_code,
				first?.qty != null && number(first.qty) + " " + (first.uom || ""),
				total > 1 && t("共 " + total + " 行", total + " partidas"),
		  ]
				.filter(Boolean)
				.join(" · ");
	const note =
		row.source_type === "OA" && row.source_priced_count > 0 && stage === "quote"
			? t("原单有价，待核报价", "Con precio de origen, por validar")
			: "";
	const expand = !row.mode && lines.length ? expandArrow(row, subject) : "";
	const titleText = esc([subject, first?.specification, note].filter(Boolean).join(" · "));
	const caption = `<strong>${esc(subject)}</strong>${
		row.coverage === "partial"
			? `<small>${t("部分待报价", "Cotización parcial")} · ${number(
					row.quoted_count
			  )}/${number(row.line_count)}</small>`
			: ""
	}${lineInfo ? `<small>${esc(lineInfo)}</small>` : ""}`;
	let topic = `<a href="${esc(href)}" title="${titleText}">${caption}</a>`;
	if (row.mirror_only) {
		const target =
			original && task !== "ledger_oa"
				? `class="sl-topic dlp-po-approval" ${original.attrs}`
				: `class="sl-topic" data-act="${task || "ledger_archive"}" data-key="${esc(
						row.name
				  )}" aria-haspopup="dialog"`;
		topic = `<button type="button" ${target} title="${titleText}">${caption}</button>`;
	}
	return `<tr><td class="sl-subject"><div>${expand}<div>${topic}${orderRefs(
		row
	)}<small class="sl-mobile">${esc(company)}${
		row.execution ? " · " + esc(assignmentLabel(row)) : ""
	} · ${esc(assigned || "—")} · ${cost}</small>
			<small class="sl-mobile sl-number">${esc(showNumber)}</small></div></div></td>
		<td class="sl-company">${esc(company || "—")}${
		row.execution
			? `<small class="d-block text-muted">${esc(assignmentLabel(row))}</small>`
			: ""
	}</td><td class="sl-person" title="${esc(person)}">${esc(assigned || "—")}</td>
		<td class="sl-day" title="${esc(row.requested_at)}">${esc(
		day || "—"
	)}</td><td class="sl-budget">${cost}</td>
		<td class="sl-stage">${ledgerProgress(row, stage, stages[stage], href)}${oaNote(
		row
	)}</td><td class="sl-work">${control}</td>
		<td class="sl-folio">${
			original && task === "ledger_oa"
				? `<a href="${esc(original.href)}" target="_blank" rel="noopener noreferrer">${esc(
						folio
				  )} ↗</a>`
				: row.source_type === "OA"
				? originalApproval(row)
				: `<a href="${esc(href)}" title="${esc(folio)}">${esc(showNumber)}</a>`
		}</td></tr>`;
}

function ledgerAction(desk, act, key) {
	const f = desk.filters;
	switch (act) {
		case "ledger_contract":
			return window.DLPPurchaseContracts.contract("OA Purchase Request", key, () =>
				desk.show()
			);
		case "ledger_oa":
			return oaReview(desk, key);
		case "ledger_proxy_history":
			return oaProxyHistory();
		case "ledger_archive":
			return archiveDetail(desk.ledger.find((entry) => entry.row.name === key).row);
		case "ledger_matches":
			return materialMatches();
		case "ledger_dual":
			return frappe
				.require("/assets/deeplinkerp_branding/js/bu_dual.js")
				.then(() => window.DLPBuDual(key || ""));
		case "ledger_scope":
			f.stage = key;
			f.offset = 0;
			break;
		case "ledger_tab":
			f.todo = key === "todo";
			f.offset = 0;
			return ledgerRender(desk);
		case "ledger_reset":
			desk.filters = { ...ledgerFilters(), todo: f.todo, size: f.size };
			return ledgerRender(desk);
		case "ledger_next":
		case "ledger_prev":
			f.offset = Math.max(0, f.offset + (act === "ledger_next" ? f.size : -f.size));
			frappe.utils.scroll_page_to_top();
			break;
		case "ledger_sort":
			f.desc = f.sort === key ? !f.desc : key === "day";
			f.sort = key;
			f.offset = 0;
			break;
		case "ledger_dates": {
			const form = new frappe.ui.Dialog({
				title: t("申请日期", "Fecha de solicitud"),
				fields: [
					{
						fieldname: "from",
						fieldtype: "Date",
						label: t("开始日期", "Desde"),
						default: f.from,
					},
					{
						fieldname: "to",
						fieldtype: "Date",
						label: t("结束日期", "Hasta"),
						default: f.to,
					},
				],
				primary_action_label: t("确定", "Aplicar"),
				primary_action: ({ from = "", to = "" }) => {
					if (from && to && from > to)
						return form.set_alert(
							t(
								"结束日期不能早于开始日期。",
								"La fecha final debe ser posterior o igual a la inicial."
							),
							"warning"
						);
					Object.assign(f, { from, to, offset: 0 });
					form.hide();
					ledgerRender(desk);
				},
			});
			return form.show();
		}
		case "ledger_receipt": {
			const orders = desk.ledger.find((r) => r.row.name === key)?.row.receivable || [];
			if (!orders.length) return;
			const open = (order) =>
				globalThis.DeepLinkERPPurchasePayments.documentDrawer(
					"Purchase Order",
					order,
					"Purchase Receipt"
				);
			if (orders.length === 1) return open(orders[0]);
			const form = new frappe.ui.Dialog({
				title: t("选择采购订单", "Elegir orden de compra"),
				fields: [
					{
						fieldname: "order",
						fieldtype: "Select",
						options: ["", ...orders],
						reqd: 1,
						label: t("采购订单", "Orden de compra"),
					},
				],
				primary_action_label: t("登记收货", "Recibir"),
				primary_action: ({ order }) => {
					form.hide();
					open(order);
				},
			});
			return form.show();
		}
	}
	ledgerGrid(desk);
}

function archiveShow(desk) {
	const f = desk.archive;
	const types = {
		lane: typeLabels[stream],
		history: t("全部归档", "Todo el archivo"),
		subcontract: t("委外加工", "Maquila"),
		mixed: t("货物与服务 · 待拆分", "Bienes y servicios · por separar"),
		unclassified: t("未分类", "Sin clasificar"),
	};
	desk.root.innerHTML = `${backLink()}<h2>${archiveLabel()}</h2><div class="src-filters">
		<label>${t(
			"搜索",
			"Buscar"
		)}<input class="form-control" type="search" maxlength="140" value="${esc(
		f.search
	)}"></label>
		<div data-company></div>
		${
			serviceDesk
				? ""
				: `<label>${t(
						"归档类型",
						"Tipo de archivo"
				  )}<select class="form-control" data-archive-kind>${ledgerOptions(
						types,
						f.kind
				  )}</select></label>`
		}
	</div><div data-results></div>`;
	const filter = (key, value) => {
		if (desk.tab !== "history" || f[key] === value) return;
		f[key] = value;
		desk.start = 0;
		archiveList(desk);
	};
	const input = desk.root.querySelector("[type=search]");
	input.addEventListener(
		"input",
		frappe.utils.debounce(() => {
			if (desk.root.contains(input)) filter("search", input.value.trim());
		}, 250)
	);
	if (!serviceDesk)
		desk.root
			.querySelector("[data-archive-kind]")
			.addEventListener("change", (e) => filter("kind", e.target.value));
	const company = frappe.ui.form.make_control({
		parent: desk.root.querySelector("[data-company]"),
		render_input: true,
		df: {
			fieldtype: "Link",
			options: "Company",
			fieldname: "company",
			only_select: 1,
			label: t("子公司", "Empresa"),
			placeholder: t("全部子公司", "Todas las empresas"),
		},
	});
	company.set_value(f.company);
	company.df.onchange = () => filter("company", company.get_value() || "");
	return archiveList(desk);
}

async function archiveList(desk) {
	const rev = ++desk.revision;
	const results = desk.root.querySelector("[data-results]");
	results.innerHTML = notice(loading);
	const { kind, company, search } = desk.archive;
	try {
		const data = await api(
			"list_requests",
			{
				desk_stage: kind === "lane" ? "history" : kind,
				purchase_type: kind === "lane" ? stream : undefined,
				company,
				search,
				start: desk.start,
				page_length: desk.filters.size,
			},
			"GET"
		);
		if (rev !== desk.revision) return;
		const issue = data.dingtalk_unavailable || data.dingtalk_partial;
		const rows = data.rows.map(
			(d) => `<tr><td>${expandArrow(d, requestTitle(d))}${previewItems(
				d,
				"/desk/" + route + "/" + encodeURIComponent(d.name)
			)}</td>
			<td>${esc(d.company)}</td><td>${esc(d.requested_at)}</td><td>${statusTag(
				d
			)}</td><td>${originalApproval(d)}</td></tr>`
		);
		const heads = [
			serviceDesk
				? t("服务内容", "Servicio")
				: t("物料名称 / 需求数量", "Artículo / cantidad"),
			t("子公司", "Empresa"),
			t("发起时间", "Fecha"),
			t("状态", "Estado"),
			t("钉钉审批号", "Folio de DingTalk"),
		];
		results.innerHTML =
			(issue
				? notice(t("钉钉归档未完整读取。", "Archivo de DingTalk incompleto.")) +
				  button("retry", t("重试", "Reintentar"))
				: "") +
			(rows.length
				? table(heads, rows, "src-history")
				: issue
				? ""
				: notice(t("没有符合条件的归档记录。", "Sin registros para esta vista."))) +
			pagination(desk.start, data.has_more, desk.filters.size);
		bindPageSize(desk);
	} catch {
		if (rev === desk.revision) results.innerHTML = retryRead();
	}
}
