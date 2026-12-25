/* Services and reference-only DingTalk history on the purchasing desk. */
const servicesPath = "/desk/procurement-services";
function serviceTitle() {
	return t("服务采购需求", "Solicitudes de servicios");
}
const externalProvider = () => t("外部服务商", "Proveedor externo");
const serviceExecution = () => t("服务执行方", "Quién presta el servicio");
const requestingUnit = () => t("需求 BU", "Unidad solicitante");

function serviceFacts(doc) {
	const details = doc.service;
	if (!details) return "";
	const facts = [
		[requestingUnit(), details.request_unit || (details.executing_unit && doc.unit)],
		[
			serviceExecution(),
			details.executing_unit
				? details.executing_unit + " · " + details.executor_name
				: details.request_unit
				? externalProvider()
				: doc.unit && (doc.assignment || doc.approval_flow?.assignment),
		],
		[t("报价确认人", "Confirma la cotización"), details.confirmer_name],
		[serviceTitle(), details.category_names?.[es ? 1 : 0]],
		[t("部门", "Área"), details.department],
		[t("关联业务", "Referencia"), details.reference],
		[t("海外成本批次", "Lote de costos"), details.cost_batch],
		[t("物流方向", "Operación"), details.direction && directionLabel(details.direction)],
		[
			t("税费预算", "Presupuesto de impuestos"),
			details.tax_budget == null ? null : money(details.tax_budget, doc.currency),
		],
		[t("验收人", "Responsable de aceptación"), details.acceptor],
		[
			t("申请预算", "Presupuesto"),
			details.budget == null ? null : money(details.budget, doc.currency),
		],
		[t("原采购公司", "Empresa compradora de origen"), details.history?.company],
		[t("佐证资料", "Referencia del comprobante"), details.evidence],
	];
	const origin = details.history?.folio
		? originalApproval({
				source_ref: { business_id: details.history.folio },
				source_url: details.history.url,
		  })
		: "";
	return `<div class="src-facts">${facts
		.filter(([, v]) => v)
		.map(([k, v]) => `<span>${k} · ${esc(v)}</span>`)
		.join("")}${
		origin ? `<span>${t("参考审批号", "Referencia de DingTalk")} · ${origin}</span>` : ""
	}</div>`;
}

function serviceAction(stage) {
	return {
		internal: { key: "quote", label: t("接单并报价", "Tomar y cotizar") },
		confirmBU: { key: "confirm", label: t("确认报价", "Confirmar cotización") },
		working: { key: "deliver", label: t("提交结果", "Entregar resultado") },
		receive: { key: "accept", label: t("确认验收", "Aceptar servicio") },
	}[stage];
}

function serviceAmount(work, currency) {
	return work.amount === 0
		? t("免费", "Sin costo") + " · " + money(0, currency)
		: money(work.amount / 100, currency);
}

function internalServiceFlow(doc) {
	const work = doc.service_work,
		stages = ledgerStages();
	if (!work && demandState(doc) === "Approved")
		return badge(t("需求已批准", "Solicitud aprobada"), "green");
	const current = work?.stage || (demandState(doc) === "Returned" ? "returned" : "demand");
	const steps = [
		["demand", t("需求审批", "Aprobación")],
		["internal", t("内部报价", "Cotización interna")],
		["confirmBU", t("需求 BU 确认", "Confirmación de la unidad")],
		["working", t("执行", "Ejecución")],
		["receive", t("验收", "Aceptación")],
		...(work?.amount === 0 ? [] : [["serviceFinance", t("财务复核", "Revisión financiera")]]),
		["completed", t("完成", "Fin")],
	];
	const step = steps.findIndex(([key]) => key === current);
	const flow = steps
		.map(([, label], i) =>
			i === step
				? badge(...stages[current])
				: '<span class="text-muted">' + (i < step ? "✓ " : "") + label + "</span>"
		)
		.join(" › ");
	return '<div class="src-facts">' + (step < 0 ? badge(...stages.returned) : flow) + "</div>";
}

function showInternalService(desk, doc) {
	const work = doc.service_work;
	const action = work?.can_act && serviceAction(work.stage);
	const controls = doc.can_reassign
		? button("service_reassign", t("更新负责人并重审", "Actualizar responsables"), {
				primary: true,
		  })
		: action
		? (["confirm", "accept"].includes(action.key)
				? button("service_work", t("退回", "Devolver"), { key: "return" })
				: "") + button("service_work", action.label, { key: action.key, primary: true })
		: "";
	const facts = work
		? [
				[t("当前负责人", "Responsable actual"), work.assigned],
				[
					t("内部服务总价", "Total del servicio"),
					work.amount != null && serviceAmount(work, doc.currency),
				],
				[t("报价说明", "Detalle de cotización"), work.quote_note],
				[t("退回原因", "Motivo de devolución"), work.reason],
				[t("执行结果", "Resultado"), work.result],
				[t("验收意见", "Observaciones"), work.report],
				[t("内部交易", "Transacción interna"), work.trade],
				[t("原交易已退回", "Transacción anterior devuelta"), work.returned_trade],
		  ]
				.filter(([, value]) => value)
				.map(
					([label, value]) =>
						'<div class="src-facts"><span>' +
						label +
						" · <strong>" +
						esc(value) +
						"</strong></span></div>"
				)
				.join("")
		: "";
	desk.reviewRoot.innerHTML =
		'<div class="src-bar">' +
		backLink() +
		'<div class="src-actions">' +
		controls +
		"</div></div>" +
		"<h2>" +
		esc(doc.title) +
		"</h2><small>" +
		esc(doc.group_request) +
		" · " +
		esc(doc.due_date) +
		"</small>" +
		demandPanel(doc) +
		facts +
		"<div data-service-receipts></div>" +
		approvalDemandLines(doc);
	return serviceReceipts(desk, doc);
}

async function serviceReceipts(desk, doc) {
	const panel = desk.reviewRoot.querySelector?.("[data-service-receipts]");
	if (!panel) return;
	const revision = doc.service_work?.revision || doc.demand_approval?.revision;
	const status = {
		Sent: t("钉钉已受理", "Aceptado por DingTalk"),
		Skipped: t("未发送，请核对绑定", "Sin envío. Revisa la vinculación"),
		Failed: t("发送未确认", "Envío sin confirmar"),
		Queued: t("待回执", "Sin acuse"),
		Unsent: t("未发送", "Sin enviar"),
	};
	const result = {
		done: t("已处理", "Atendido"),
		closed: t("已结束", "Cerrado"),
		returned: t("已退回", "Devuelto"),
	};
	const stages = {
		demand: t("需求审批", "Aprobación"),
		revise: t("修改需求", "Corrección"),
		internal: t("内部报价", "Cotización"),
		confirmBU: t("确认报价", "Confirmación"),
		working: t("提交结果", "Entrega"),
		receive: t("验收", "Aceptación"),
		serviceFinance: t("财务复核", "Revisión financiera"),
	};
	const time = (value) => (value ? " · " + esc(String(value).slice(0, 16)) : "");
	try {
		const rows = await groupApi("service_notices.receipts", { name: doc.name, revision });
		if (!rows.length) return;
		const desc = (r) => [
			stages[r.stage],
			r.person || t("待指定", "Sin asignar"),
			status[r.status],
			r.viewed ? t("已查看", "Visto en ERP") : t("未查看", "Sin ver"),
			result[r.result] || t("待处理", "Pendiente"),
		];
		const entry = (r) => {
			const [stage, person, delivery, viewed, action] = desc(r).map((v) => esc(v));
			const reminder = r.reminder
				? "<span>" +
				  esc(t("合并提醒", "Recordatorio") + " · " + status[r.reminder]) +
				  "</span>"
				: "";
			return (
				'<section class="src-notice"><strong>' +
				stage +
				" · " +
				person +
				"</strong>" +
				'<div class="src-facts"><span>' +
				delivery +
				time(r.sent) +
				"</span>" +
				reminder +
				"<span>" +
				viewed +
				time(r.viewed) +
				"</span><span>" +
				action +
				time(r.finished) +
				"</span></div></section>"
			);
		};
		const summary = desc(rows.at(-1)).join(" · ");
		panel.innerHTML =
			"<details><summary>" +
			esc(t("无极通知", "Avisos de Wuji") + " · " + summary) +
			"</summary>" +
			rows.slice().reverse().map(entry).join("") +
			"</details>";
	} catch {
		panel.textContent = t(
			"通知记录暂不可用，仍可办理。",
			"Avisos no disponibles. Puedes continuar."
		);
	}
}

async function serviceReassign(desk) {
	const doc = desk.doc;
	if (!doc?.can_reassign) return;
	const ctx = await groupApi("procurement_group.context", { include_service_owners: 1 }, "GET");
	if (doc !== desk.doc) return;
	const owners = ctx.service_owners || {};
	const executor = owners[doc.service.executing_unit],
		signer = owners[doc.unit];
	if (!executor || !signer)
		return frappe.throw(
			t("请先补齐 BU 负责人。", "Primero asigna a los responsables de las unidades.")
		);
	formAction(
		t("更新负责人", "Actualizar responsables"),
		[
			{
				fieldtype: "HTML",
				options:
					esc(executor + " → " + signer) +
					"<p>" +
					t(
						"原报价作废，重新送审。",
						"La cotización anterior quedará sin efecto. Se reiniciará la aprobación."
					) +
					"</p>",
			},
			{
				fieldtype: "Link",
				fieldname: "acceptor",
				options: "User",
				reqd: 1,
				label: t("验收负责人", "Responsable de aceptación"),
				default: doc.service.acceptor,
				get_query: () => ({ filters: { enabled: 1, user_type: "System User" } }),
			},
		],
		t("重新送审", "Reenviar"),
		async (values) => {
			await groupApi("procurement_internal_service.reassign", {
				name: doc.name,
				version: ctx.service_version,
				revision: doc.service_work?.revision || doc.demand_approval.revision,
				acceptor: values.acceptor,
			});
			if (doc === desk.doc)
				await frappe
					.set_route("procurement-services", doc.name, "mine")
					.then(() => desk.show());
		}
	);
}

function serviceWork(desk, key) {
	const doc = desk.doc,
		work = doc.service_work;
	const active = serviceAction(work?.stage);
	if (
		!work?.can_act ||
		!active ||
		!(active.key === key || (key === "return" && ["confirm", "accept"].includes(active.key)))
	)
		return;
	const title = key === "return" ? t("退回", "Devolver") : active.label;
	const fields = [];
	if (key === "quote")
		fields.push({
			fieldname: "amount",
			fieldtype: "Data",
			reqd: 1,
			label: t("内部服务总价", "Total del servicio") + " · " + doc.currency,
			description: t(
				"按整单报价，免费请填 0。",
				"Cotiza el servicio completo. Escribe 0 si es gratuito."
			),
		});
	else
		fields.push({
			fieldtype: "HTML",
			options: "<strong>" + esc(serviceAmount(work, doc.currency)) + "</strong>",
		});
	const labels = {
		quote: t("报价说明", "Detalle de cotización"),
		deliver: t("执行结果或交付位置", "Resultado o ubicación de la entrega"),
		return: t("退回原因", "Motivo de devolución"),
		accept: t("验收意见", "Observaciones"),
	};
	if (labels[key])
		fields.push({
			fieldtype: "Small Text",
			fieldname: "note",
			label: labels[key],
			reqd: ["deliver", "return"].includes(key),
		});
	if (key === "accept")
		fields.push({
			fieldtype: "HTML",
			options: work.amount
				? t(
						"验收后生成待财务复核的内部交易，不发起付款。",
						"Se creará una transacción interna para revisión financiera, sin generar un pago."
				  )
				: t("免费服务，验收后不记账。", "Servicio gratuito, sin registro contable."),
		});
	formAction(title, fields, title, async (values) => {
		await groupApi("procurement_internal_service.act", {
			name: doc.name,
			revision: work.revision,
			action: key,
			amount: key === "quote" ? values.amount : "",
			note: values.note || "",
		});
		if (desk.doc === doc) await desk.show();
	});
}

async function serviceDialog(desk, template, historicalCompany) {
	const revision = desk.revision;
	const ctx = await groupApi("procurement_group.context", { include_service_owners: 1 }, "GET");
	if (revision !== desk.revision) return;
	const { select, list, units, blank, set } = assignmentOptions(ctx, () => form);
	const owners = ctx.service_owners || {};
	const external = (condition) =>
		"eval:doc.execution=='External'" + (condition ? " && (" + condition.slice(5) + ")" : "");
	const contractFields = ctx.settlement
		? window.DLPPurchaseContracts.fields().map((field) => ({
				...field,
				depends_on: external(field.depends_on),
				...(field.mandatory_depends_on
					? { mandatory_depends_on: external(field.mandatory_depends_on) }
					: {}),
		  }))
		: [];
	const filter = desk.filters.company;
	const defaultCompany = ctx.companies.includes(filter)
		? filter
		: ctx.employee || frappe.defaults.get_user_default("Company");
	const operation = crypto.randomUUID();
	const logisticsCondition = "eval:['freight','storage','customs'].includes(doc.category)";
	const referenceLabel = () => {
		if (!form) return;
		const category = form.get_value("category");
		form.set_df_property(
			"reference",
			"label",
			{
				maintenance: t("关联设备", "Equipo"),
				freight: t("运单号", "Guía"),
				customs: t("报关单号", "Pedimento"),
				technical: t("项目 / 产品", "Proyecto / producto"),
				testing: t("项目 / 产品", "Proyecto / producto"),
			}[category] || t("关联业务", "Referencia")
		);
	};
	let form;
	function showOwners() {
		if (!form) return;
		const local = form.get_value("execution") === "Local",
			unit = form.get_value("business_unit");
		const target = form.get_value("executing_unit"),
			signer = owners[unit],
			executor = owners[target];
		const missing = local && ((unit && !signer) || (target && !executor));
		const note = missing
			? t(
					"所选 BU 缺少唯一有效负责人，请先核对配置。",
					"Falta un responsable único y activo. Revisa las unidades seleccionadas."
			  )
			: local && target
			? t("接单报价", "Cotiza") +
			  " · " +
			  executor +
			  " → " +
			  t("确认报价", "Confirma") +
			  " · " +
			  signer
			: "";
		form.fields_dict.service_info.$wrapper.html(
			note
				? '<div role="status" class="' +
						(missing ? "text-warning" : "text-muted") +
						'">' +
						esc(note) +
						"</div>"
				: ""
		);
		form.get_primary_btn().prop("disabled", Boolean(missing));
	}
	function refreshRoute() {
		if (!form) return;
		const mode = form.get_value("execution"),
			unit = form.get_value("business_unit");
		const internal = mode === "Local";
		for (const key of ["company", "beneficiary_company", "executing_unit"]) {
			const show = ["company", "beneficiary_company"].includes(key)
				? mode === "External"
				: internal;
			form.set_df_property(key, "reqd", show);
			form.set_df_property(key, "hidden", !show);
		}
		set(
			"executing_unit",
			internal && unit ? list(units).filter((o) => o.value !== unit) : [],
			""
		);
		if (ctx.settlement) form.set_df_property("has_contract", "reqd", mode === "External");
		showOwners();
	}
	form = formAction(
		t("新建服务需求", "Solicitar servicio"),
		[
			...(template
				? [
						info(
							`<div>${t("参考钉钉审批", "Referencia de DingTalk")} · ${esc(
								template.folio
							)} · ${esc(template.date)}</div>`
						),
				  ]
				: []),
			{
				...select(
					"business_unit",
					requestingUnit(),
					blank.concat(list(units)),
					refreshRoute
				),
				default: units[filter] ? filter : "",
			},
			{ fieldtype: "Column Break" },
			{
				...select(
					"execution",
					serviceExecution(),
					blank.concat(
						list({
							External: externalProvider(),
							Local: t("其他 BU 执行", "Otra unidad de negocio"),
						})
					),
					refreshRoute
				),
				default: template ? "External" : "",
				read_only: !!template,
			},
			{ fieldtype: "Section Break" },
			select("executing_unit", t("执行 BU", "Unidad ejecutora"), blank, showOwners),
			{
				fieldtype: "Select",
				fieldname: "beneficiary_company",
				label: t("需求公司", "Empresa solicitante"),
				options: ctx.buyer ? ["", ...ctx.companies] : ctx.companies,
				default: template ? "" : defaultCompany,
				reqd: 1,
				read_only: !ctx.buyer,
			},
			{ fieldtype: "Column Break" },
			{ fieldtype: "HTML", fieldname: "service_info" },
			{
				fieldtype: "Select",
				fieldname: "company",
				label: businessUnitLabel,
				options: ctx.buyer ? ["", ...ctx.companies] : [ctx.contracting_company],
				default: ctx.buyer ? historicalCompany || defaultCompany : ctx.contracting_company,
				reqd: 1,
				read_only: !ctx.buyer || !!template,
			},
			{ fieldtype: "Section Break" },
			{ fieldtype: "Data", fieldname: "department", label: t("部门", "Área"), reqd: 1 },
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Date",
				fieldname: "due_date",
				label: t("期望完成日期", "Fecha requerida"),
				reqd: 1,
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Select",
				fieldname: "category",
				label: t("服务类别", "Categoría"),
				reqd: 1,
				options: [
					{ value: "", label: "" },
					...Object.entries(ctx.service_categories).map(([value, pair]) => ({
						value,
						label: pair[es ? 1 : 0],
					})),
				],
				onchange: referenceLabel,
			},
			{
				fieldtype: "Data",
				fieldname: "title",
				label: t("服务名称", "Servicio"),
				reqd: 1,
				default: template?.title?.slice(0, 140),
			},
			{ fieldtype: "Column Break" },
			{ fieldtype: "Data", fieldname: "reference", label: t("关联业务", "Referencia") },
			{
				fieldtype: "Link",
				fieldname: "acceptor",
				options: "User",
				label: t("验收负责人", "Responsable de aceptación"),
				reqd: 1,
				get_query: () => ({ filters: { enabled: 1, user_type: "System User" } }),
			},
			...(ctx.can_cost
				? [
						{ fieldtype: "Section Break", depends_on: logisticsCondition },
						{
							fieldtype: "Select",
							fieldname: "direction",
							label: t("物流方向", "Operación"),
							depends_on: logisticsCondition,
							options: [
								{ value: "", label: "" },
								...["import", "export"].map((value) => ({
									value,
									label: directionLabel(value),
								})),
							],
						},
						{ fieldtype: "Column Break" },
						{
							fieldtype: "Link",
							fieldname: "cost_batch",
							label: t("海外成本批次", "Lote de costos"),
							options: "Overseas Cost Batch",
							depends_on: logisticsCondition,
						},
						{ fieldtype: "Column Break" },
						{
							fieldtype: "Currency",
							fieldname: "tax_budget",
							options: "currency",
							label: t("税费预算", "Presupuesto de impuestos"),
							depends_on: logisticsCondition,
						},
				  ]
				: []),
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Small Text",
				fieldname: "specification",
				label: t("服务内容与验收要求", "Descripción y criterios de aceptación"),
				reqd: 1,
				default: template?.description,
			},
			{
				fieldtype: "Data",
				fieldname: "evidence",
				label: t("佐证资料编号或位置", "Folio o ubicación del comprobante"),
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Float",
				fieldname: "qty",
				label: t("数量 / 工时 / 期数", "Cantidad, horas o periodos"),
				default: 1,
				reqd: 1,
			},
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Link",
				fieldname: "currency",
				options: "Currency",
				label: t("币种", "Moneda"),
				reqd: 1,
			},
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Currency",
				fieldname: "budget",
				options: "currency",
				label: t("预计总额", "Presupuesto total"),
			},
			...contractFields,
		],
		submitDemandLabel,
		async (values) => {
			const contract =
				ctx.settlement && values.execution === "External"
					? window.DLPPurchaseContracts.collect(values)
					: undefined;
			const {
				business_unit,
				execution,
				executing_unit,
				company,
				beneficiary_company,
				title,
				due_date,
				currency,
				...line
			} = values;
			for (const k of [
				"service_info",
				"buyer_user",
				"has_contract",
				"framework",
				"original",
			])
				delete line[k];
			const route = { business_unit, execution, company: "" };
			if (execution === "External") {
				route.company = company;
				line.beneficiary_company = beneficiary_company;
			} else {
				Object.assign(route, { executing_unit, rules_version: ctx.service_version });
			}
			if (
				!["freight", "storage", "customs"].includes(line.category) ||
				!(line.direction || line.cost_batch || line.tax_budget)
			) {
				for (const key of ["direction", "cost_batch", "tax_budget"]) delete line[key];
			}
			if (template)
				Object.assign(line, {
					history_name: template.name,
					history_line: template.line,
					history_version: template.version,
				});
			const doc = await groupApi("procurement_group.create", {
				...route,
				title,
				due_date,
				currency,
				purchase_type: "Service",
				lines: [line],
				operation_id: operation,
				...(contract ? { contract } : {}),
			});
			await frappe.set_route(
				"procurement-services",
				doc.name,
				...(ctx.buyer && execution === "External" ? [] : ["mine"])
			);
		},
		"large"
	);
	refreshRoute();
	if (template)
		form.fields_dict.context.$wrapper.html(
			`${t("参考钉钉审批", "Referencia de DingTalk")} · ${esc(template.folio)} · ${esc(
				template.date
			)}`
		);
	return form;
}

function historyDialog(desk) {
	const ctx = desk.groupContext;
	let query = 0;
	const form = formAction(
		t("参考钉钉历史", "Consultar historial de DingTalk"),
		[
			{
				fieldtype: "Select",
				fieldname: "company",
				label: t("原采购公司", "Empresa compradora de origen"),
				options: ctx.companies,
				default: ctx.companies.includes(desk.filters.company)
					? desk.filters.company
					: ctx.employee || frappe.defaults.get_user_default("Company"),
				reqd: 1,
			},
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Data",
				fieldname: "search",
				label: t("服务名称、供应商或审批号", "Servicio, proveedor o folio"),
			},
			{ fieldtype: "Section Break" },
			info(""),
		],
		t("查询", "Buscar"),
		() => {},
		"extra-large"
	);
	const host = form.fields_dict.context.$wrapper[0];
	host.classList.add("dlp-sourcing");
	async function load(start) {
		const token = ++query;
		const company = form.get_value("company"),
			search = form.get_value("search");
		if (!company) {
			host.innerHTML = "";
			return;
		}
		host.innerHTML = notice(loading);
		try {
			const data = await groupApi(
				"procurement_services.references",
				{ company, search, start },
				"GET"
			);
			if (query !== token) return;
			const rows = data.rows.map(
				(r, i) => `<tr>
				<td>${esc(r.title)}<small>${esc(r.description)}</small></td><td>${esc(r.supplier)}</td><td>${esc(
					r.date
				)}</td>
				<td class="src-num">${r.amount == null ? "" : money(r.amount, r.currency)}</td>
				<td>${button("copy_service", t("带入内容", "Usar descripción"), { key: i })}</td>
				<td>${originalApproval({ source_ref: { business_id: r.folio }, source_url: r.url })}</td></tr>`
			);
			host.innerHTML =
				notice(
					t(
						"只带入服务名称和内容。本次预算、供应商与报价另行确认。",
						"Solo se copian el nombre y la descripción. Confirma presupuesto, proveedor y precio de nuevo."
					)
				) +
				(data.incomplete
					? notice(
							t("部分历史记录无法读取。", "Algunos registros no están disponibles.")
					  )
					: "") +
				(rows.length
					? table(
							[
								t("服务内容", "Servicio"),
								t("原供应商", "Proveedor"),
								t("申请日期", "Fecha"),
								t("原单申请总额", "Total solicitado"),
								"",
								t("审批号", "Folio"),
							],
							rows
					  )
					: notice(t("没有符合条件的历史记录。", "Sin registros anteriores."))) +
				(start ? button("earlier", t("上一页", "Anterior")) : "") +
				(data.has_more ? button("later", t("下一页", "Siguiente")) : "");
			host.onclick = async (e) => {
				const action = e.target.closest("[data-act]")?.dataset;
				if (!action || query !== token) return;
				if (action.act === "copy_service") {
					form.hide();
					try {
						await serviceDialog(desk, data.rows[Number(action.key)], company);
					} catch {
						frappe.show_alert({ message: failed, indicator: "red" });
					}
				} else load(start + (action.act === "later" ? 15 : -15));
			};
		} catch {
			if (query === token)
				host.innerHTML = notice(
					t(
						"暂时无法获取钉钉历史。可以手工新建服务需求。",
						"El historial no está disponible. Puedes crear la solicitud manualmente."
					)
				);
		}
	}
	form.set_primary_action(t("查询", "Buscar"), () => load(0));
	form.fields_dict.company.df.onchange = () => load(0);
	load(0);
}

function serviceOrders(doc) {
	return doc.orders
		.map((order) => {
			const receipts = (order.receipts || [])
				.map(
					(r) =>
						(r.service_month
							? esc(servicePeriod(order, r.service_month)) + " · "
							: "") +
						nativeLink("Purchase Receipt", r.name) +
						(r.docstatus === 0 ? t("（草稿）", " (borrador)") : "")
				)
				.join(" · ");
			return `<section>${
				order.feedback
					? notice(t("退回原因", "Motivo de devolución") + " · " + esc(order.feedback))
					: ""
			}<div class="src-bar"><h3>${t("服务订单与验收", "Orden y aceptación")}</h3>
		<div class="src-actions">
		${
			order.statement
				? button("service_statement", t("供应商对账", "Estado de cuenta"), {
						key: order.name,
				  })
				: ""
		}
		${
			order.can_deposit
				? button("service_deposit", t("关联押金凭证", "Vincular depósito en garantía"), {
						key: order.name,
				  })
				: ""
		}
		${
			order.can_link_batch
				? button(
						"service_batch",
						order.cost_batch
							? t("更改成本批次", "Cambiar lote")
							: t("关联成本批次", "Vincular lote de costos"),
						{ key: order.name }
				  )
				: ""
		}
		${
			order.cost_batch && order.statement
				? button("service_charge", t("物流结算", "Liquidación logística"), {
						key: order.name,
				  })
				: ""
		}
		${acceptanceActions(order)}</div></div>
		${
			order.cost_batch && !doc.service.cost_batch
				? notice(directionLabel(order.cost_direction) + " · " + order.cost_batch)
				: ""
		}
		${table(
			[
				t("服务订单", "Orden"),
				t("供应商", "Proveedor"),
				t("订单金额", "Importe"),
				t("次数", "Cantidad"),
				t("已验收", "Aceptada"),
				t("剩余", "Pendiente"),
				t("验收记录", "Comprobantes"),
			],
			[
				`<tr><td>${nativeLink("Purchase Order", order.name)}${
					order.docstatus === 0 ? badge(t("草稿", "Borrador")) : ""
				}</td><td>${esc(order.supplier)}</td>
		<td>${order.expected == null ? "" : money(order.expected, order.currency)}</td><td>${number(
					order.ordered
				)}</td><td>${number(order.accepted)}</td>
		<td>${number(order.remaining)}</td><td>${receipts}</td></tr>`,
			]
		)}${serviceBalances(order)}</section>`;
		})
		.join("");
}

function acceptService(desk, name) {
	const current = desk.doc;
	const order = current.orders.find((o) => o.name === name && o.can_accept);
	if (!order) return;
	const id = crypto.randomUUID();
	const acceptance = formAction(
		t("服务验收", "Aceptar servicio"),
		[
			...(order.acceptance ? [info(notice(order.acceptance))] : []),
			...(order.open_months
				? [
						{
							fieldtype: "Select",
							fieldname: "service_month",
							label: t("服务期", "Periodo del servicio"),
							options: [
								"",
								...order.open_months.map((m) =>
									order.periods?.[m]
										? { label: servicePeriod(order, m), value: m }
										: m
								),
							],
							reqd: 1,
						},
				  ]
				: [
						{
							fieldtype: "Float",
							fieldname: "quantity",
							label: t("本次验收数量", "Cantidad aceptada"),
							default: order.remaining,
							reqd: 1,
						},
				  ]),
			{
				fieldtype: "Small Text",
				fieldname: "report",
				label: t("验收结果与凭证编号", "Resultado y referencia del comprobante"),
				reqd: 1,
			},
		],
		t("确认验收", "Confirmar aceptación"),
		async (values) => {
			const receipt = await groupApi("procurement_services.accept", {
				order: name,
				...values,
				...(order.open_months
					? { quantity: order.units?.[values.service_month] || 1 }
					: {}),
				operation_id: id,
			});
			frappe.show_alert({
				message:
					(receipt.docstatus === 1
						? t("已验收", "Aceptado")
						: t("已存草稿", "Borrador guardado")) +
					" · " +
					esc(receipt.name),
				indicator: "green",
			});
			if (current === desk.doc) await desk.show();
		}
	);
	if (order.acceptance) acceptance.fields_dict.context.$wrapper.html(notice(order.acceptance));
}

function enableServices(desk) {
	frappe.confirm(
		t(
			"启用后将使用一个共用非库存项目记录服务采购。",
			"Se usará un único artículo sin inventario para la compra de servicios."
		),
		async () => {
			await groupApi("procurement_services.setup_catalogue");
			await desk.show();
		}
	);
}

function acceptanceActions(order) {
	if (!order.can_accept)
		return order.open_months?.length === 0 && order.remaining && order.docstatus === 1
			? notice(t("暂无可验收期间", "Sin periodos disponibles para aceptar"))
			: "";
	return `<div class="src-actions">${button("return_service", t("退回", "Devolver"), {
		key: order.name,
	})}
		${button("accept_service", t("服务验收", "Aceptar servicio"), {
			key: order.name,
			primary: true,
		})}</div>`;
}

async function myAcceptances(desk) {
	const rev = ++desk.revision;
	const host = desk.root.querySelector("[data-results]");
	host.innerHTML = notice(loading);
	try {
		const data = await groupApi(
			"procurement_services.acceptance_queue",
			{ start: desk.start, page_length: pageSize },
			"GET"
		);
		if (rev !== desk.revision) return;
		desk.doc = { orders: data.rows };
		const rows = data.rows.map((order) => {
			const drafts = order.receipts
				.filter((r) => r.docstatus === 0)
				.map((r) => nativeLink("Purchase Receipt", r.name));
			return `<tr><td>${nativeLink("Purchase Order", order.name)}</td>
				<td>${esc(order.title)}<small>${esc(order.reference)}</small><small>${esc(
				order.description?.replace(order.title + " · ", "")
			)}</small></td>
				<td>${esc(order.company)}</td><td>${number(order.accepted)}</td><td>${number(order.remaining)}</td>
				<td>${esc(order.feedback)}</td><td>${
				drafts.length
					? t("草稿", "Borrador") + " · " + drafts.join(" · ")
					: acceptanceActions(order)
			}</td></tr>`;
		});
		host.innerHTML =
			(rows.length
				? table(
						[
							t("服务订单", "Orden"),
							t("服务内容", "Servicio"),
							t("子公司", "Empresa"),
							t("已验收", "Aceptada"),
							t("剩余", "Pendiente"),
							t("退回原因", "Motivo de devolución"),
							t("操作", "Acción"),
						],
						rows
				  )
				: notice(t("没有待验收的服务。", "Sin servicios por aceptar."))) +
			pagination(desk.start, data.has_more);
	} catch {
		if (rev === desk.revision) host.innerHTML = retryRead();
	}
}

function returnService(desk, name) {
	const current = desk.doc;
	if (!current.orders.some((o) => o.name === name && o.can_accept)) return;
	const id = crypto.randomUUID();
	formAction(
		t("退回服务", "Devolver servicio"),
		[
			{
				fieldtype: "Small Text",
				fieldname: "reason",
				label: t("退回原因", "Motivo de devolución"),
				reqd: 1,
			},
		],
		t("确认退回", "Confirmar devolución"),
		async (values) => {
			await groupApi("procurement_services.return_service", {
				order: name,
				...values,
				operation_id: id,
			});
			if (current === desk.doc) await desk.show();
		}
	);
}

function serviceBalances(order) {
	const advance = order.advance_paid
		? notice(
				t("订单预付", "Anticipo de la orden") +
					" · " +
					money(order.advance_paid, order.advance_currency || order.currency)
		  )
		: "";
	const extras = [
		order.agreed_advance != null &&
			t("约定预付", "Anticipo acordado") +
				" · " +
				money(order.agreed_advance, order.currency),
		order.advance_open != null &&
			t("已抵扣", "Aplicado") +
				" · " +
				money(order.advance_paid - order.advance_open, order.advance_currency),
		order.advance_open != null &&
			t("剩余预付", "Anticipo disponible") +
				" · " +
				money(order.advance_open, order.advance_currency),
	]
		.filter(Boolean)
		.join("　");
	const records = (order.deposits || []).map(
		(d) => `<tr><td>${nativeLink("Journal Entry", d.voucher)}</td><td>${esc(d.date)}</td>
		<td>${esc(d.account)}</td><td>${money(Math.max(d.amount, 0), order.currency)}</td><td>${money(
			Math.max(-d.amount, 0),
			order.currency
		)}</td></tr>`
	);
	const header =
		advance +
		(extras ? notice(extras) : "") +
		(records.length
			? table(
					[
						t("押金凭证", "Póliza de garantía"),
						t("日期", "Fecha"),
						t("科目", "Cuenta"),
						t("支付", "Pago"),
						t("退回", "Devolución"),
					],
					records
			  )
			: "");
	if (!order.invoices?.length) return header;
	const rows = order.invoices.map((inv) => {
		const label =
			inv.docstatus === 0
				? t("草稿", "Borrador")
				: inv.docstatus === 2
				? t("已取消", "Cancelado")
				: inv.is_return
				? t("退货", "Devolución")
				: inv.shared
				? t("共享应付整单", "Factura compartida completa")
				: t("已确认", "Confirmada");
		return `<tr><td>${nativeLink("Purchase Invoice", inv.name)}</td>${
			order.open_months
				? `<td>${esc(servicePeriod(order, inv.service_month) || "")}</td>`
				: ""
		}<td>${label}</td>${["total", "settled", "outstanding"]
			.map(
				(key) =>
					`<td class="src-num">${
						inv[key] == null ? "" : money(inv[key], inv.currency)
					}</td>`
			)
			.join("")}</tr>`;
	});
	return (
		header +
		table(
			[
				t("采购应付", "Factura de compra"),
				...(order.open_months ? [t("服务期", "Periodo del servicio")] : []),
				t("状态", "Estado"),
				t("应付金额", "Total"),
				t("已付 / 核销", "Pagado / aplicado"),
				t("未付", "Pendiente"),
			],
			rows
		)
	);
}

function servicePeriod(order, month) {
	const dates = order.periods?.[month];
	if (!dates) return month;
	const range = dates[0] === dates[1] ? dates[0] : dates.join(" – ");
	return order.units?.[month]
		? month +
				" · " +
				range +
				" · " +
				number(order.units[month]) +
				" " +
				basisLabel(order.basis)
		: range;
}

function fileLabel(file) {
	const origin =
		file.origin === "comment"
			? t("评论补件", "Adjunto en comentario")
			: t("审批正文", "Formulario");
	return origin + " · " + file.filename + " · " + file.version.slice(0, 8);
}

function basisLabel(basis) {
	return (
		{
			visit: t("次", "visitas"),
			hour: t("工时", "horas"),
			quantity: t("数量", "unidades"),
			milestone: t("里程碑", "hitos"),
		}[basis] || t("期", "periodo")
	);
}

function monthlyQuotation(doc, dialog) {
	const line = doc.lines[0];
	const caption = t("引用服务合同", "Usar contrato de servicios");
	const details = t(
		"每期单独验收，金额不含税。付款次数与验收期数可不同。",
		"Importes sin impuestos. Cada periodo se acepta por separado, independientemente de los pagos."
	);
	const heading = `<b>${esc(doc.title)} · ${t("需求数量", "Cantidad solicitada")} ${number(
		line.qty
	)} · ${esc(doc.currency)}</b> · ${details}`;
	let form,
		lookup = 0,
		current;
	function reset() {
		if (!form) return;
		lookup++;
		current = null;
		form.set_value("verified", 0);
		form.set_value("original", "");
		form.set_df_property("original", "options", [""]);
		form.fields_dict.context.$wrapper.html(heading);
	}
	async function originals() {
		reset();
		const seq = lookup;
		const folio = (form.get_value("folio") || "").trim();
		if (!/^\d{10,40}$/.test(folio))
			return form.set_alert(
				t("请填写钉钉审批号", "Escribe el folio de DingTalk"),
				"warning"
			);
		form.fields_dict.context.$wrapper.html(notice(loading));
		try {
			const data = await groupApi(
				"procurement_service_evidence.originals",
				{ name: doc.name, folio },
				"GET"
			);
			if (seq !== lookup) return;
			const link = originalApproval({
				source_ref: { business_id: folio },
				source_url: data.url,
			});
			const party =
				data.party_role === "乙方承租人"
					? t("乙方（承租人）", "Parte B (arrendataria)")
					: t("甲方", "Parte A");
			const page = data.party_page
				? " · " +
				  party +
				  " · " +
				  t("第 " + data.party_page + " 页", "Página " + data.party_page)
				: "";
			const warning = data.mapped
				? notice(businessUnitLabel + " · " + (data.company || doc.company) + page)
				: notice(
						t(
							"请先在来源单据确认签约公司。",
							"Confirma la empresa contratante en el documento de origen."
						)
				  );
			form.fields_dict.context.$wrapper.html(heading + " · " + link + warning);
			form.set_df_property("original", "options", [
				{ value: "", label: "" },
				...data.files.map((file) => ({
					label: fileLabel(file),
					value: file.version,
				})),
			]);
			current = { folio, ...data };
		} catch {
			if (seq === lookup)
				form.fields_dict.context.$wrapper.html(
					notice(
						t(
							"未找到可读取的已批合同原件。",
							"No hay originales aprobados disponibles para consultar."
						)
					)
				);
		}
	}
	form = dialog(
		caption,
		[
			info(heading),
			{ fieldtype: "Section Break" },
			link("supplier", t("供应商", "Proveedor"), "Supplier", {
				reqd: 1,
				filters: { disabled: 0 },
				onchange: () => {
					if (form?.get_value("contract")) form.set_value("contract", "");
				},
			}),
			link("contract", t("已签署合同", "Contrato firmado"), "Contract", {
				reqd: 1,
				get_query: () => ({
					filters: {
						party_type: "Supplier",
						party_name: form?.get_value("supplier") || "",
						docstatus: 1,
						is_signed: 1,
					},
				}),
			}),
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Data",
				fieldname: "folio",
				label: t("合同钉钉审批号", "Folio del contrato en DingTalk"),
				reqd: 1,
				onchange: reset,
			},
			{
				fieldtype: "Button",
				fieldname: "find_originals",
				label: t("查找合同原件", "Buscar originales"),
				click: originals,
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Select",
				fieldname: "original",
				label: t("合同原件及版本", "Original y versión"),
				reqd: 1,
				options: [""],
				onchange: () => form?.set_value("verified", 0),
			},
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Data",
				fieldname: "line",
				label: t("合同明细行号", "Partida del contrato"),
				reqd: 1,
				default: "1",
			},
			{
				fieldtype: "Select",
				fieldname: "basis",
				label: t("计费方式", "Método de cobro"),
				reqd: 1,
				options: [
					{ value: "calendar", label: t("自然月", "Mes calendario") },
					{
						value: "anniversary",
						label: t("按合同起始日", "Desde el día de inicio del contrato"),
					},
					...["visit", "hour", "quantity", "milestone"].map((value) => ({
						value,
						label: basisLabel(value),
					})),
				],
				default: "calendar",
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Data",
				fieldname: "first_month",
				depends_on: "eval:doc.basis=='calendar'||doc.basis=='anniversary'",
				label: t("首个服务月", "Primer mes del servicio"),
				placeholder: t("YYYY-MM", "AAAA-MM"),
			},
			{
				fieldtype: "Int",
				fieldname: "interval",
				depends_on: "eval:doc.basis=='calendar'||doc.basis=='anniversary'",
				label: t("每期月数", "Meses por periodo"),
				default: 1,
			},
			{
				fieldtype: "Table",
				fieldname: "schedule",
				depends_on: "eval:doc.basis!='calendar'&&doc.basis!='anniversary'",
				label: t("验收计划", "Plan de aceptación"),
				data: [],
				in_place_edit: 1,
				description: t(
					"同一单价每期一行。不同单价的里程碑分别引用合同明细。",
					"Una fila por periodo a la misma tarifa. Usa partidas distintas para hitos con precios diferentes."
				),
				fields: [
					["reference", "Data", t("凭证 / 阶段", "Folio o hito")],
					["start", "Date", t("开始", "Inicio")],
					["end", "Date", t("结束", "Fin")],
					["qty", "Float", t("数量", "Cantidad")],
				].map(([fieldname, fieldtype, label]) => ({
					fieldname,
					fieldtype,
					label,
					in_list_view: 1,
					reqd: 1,
				})),
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Float",
				fieldname: "rate",
				precision: 9,
				label: t("未税单价", "Tarifa sin impuestos"),
				reqd: 1,
			},
			{
				fieldtype: "Float",
				fieldname: "advance",
				label: t("本单约定预付款", "Anticipo acordado por orden"),
				default: 0,
			},
			{ fieldtype: "Column Break" },
			{
				fieldtype: "Float",
				fieldname: "cap",
				precision: 2,
				label: t("合同总额度", "Tope del contrato"),
				reqd: 1,
			},
			{
				fieldtype: "Float",
				fieldname: "prior",
				precision: 2,
				label: t("转入前已占用额度", "Importe comprometido antes del ERP"),
				default: 0,
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Small Text",
				fieldname: "acceptance",
				label: t("验收条件", "Criterios de aceptación"),
				default: line.specification,
				reqd: 1,
			},
			{
				fieldtype: "Small Text",
				fieldname: "payment_terms",
				label: t("合同付款条件", "Condiciones de pago"),
				reqd: 1,
			},
			{ fieldtype: "Section Break" },
			{
				fieldtype: "Check",
				fieldname: "verified",
				label: t(
					"已核对合同原件中的签约公司、供应商、价格、付款条件和已用额度",
					"Verifiqué en el contrato original la empresa contratante, el proveedor, el precio, las condiciones de pago y el importe comprometido"
				),
				reqd: 1,
			},
		],
		(values) => {
			const {
				rate,
				supplier,
				contract,
				folio,
				line: part,
				first_month,
				cap,
				prior,
				verified,
				original,
				basis,
				interval,
				payment_terms,
			} = values;
			if (
				!current?.mapped ||
				current.folio !== folio ||
				!current.files.some((f) => f.version === original)
			) {
				return t(
					"请选择本次审批的合同原件并核对签约公司。",
					"Selecciona el contrato original de este folio y verifica la empresa contratante."
				);
			}
			const fixed = ["calendar", "anniversary"].includes(basis);
			if (
				!verified ||
				!(rate > 0) ||
				!(cap > 0) ||
				prior < 0 ||
				(fixed ? !first_month || !(interval > 0) : !values.schedule?.length) ||
				!payment_terms?.trim()
			)
				return t("请核实合同原件和金额", "Verifica el original y los importes");
			return offerArgs(
				doc,
				{ line_key: line.key },
				{
					supplier,
					currency: doc.currency,
					rate,
					monthly: {
						contract,
						folio,
						line: part,
						cap,
						prior: prior ?? 0,
						verified,
						original,
						basis,
						payment_terms,
						acceptance: values.acceptance,
						advance: values.advance,
						...(fixed
							? { first_month, interval }
							: {
									schedule: values.schedule.map(
										({ reference, start, end, qty }) => ({
											reference,
											start,
											end,
											qty,
										})
									),
							  }),
					},
				}
			);
		},
		t("保存合同价", "Guardar tarifa"),
		"large"
	);
	return form;
}

function monthlyFacts(offer, pick) {
	const m = offer.monthly;
	const contract = frappe.model.can_read("Contract")
		? nativeLink("Contract", m.contract)
		: esc(m.contract);
	const quantity =
		m.units && Object.keys(m.units).length
			? Object.values(m.units).reduce((a, v) => a + v, 0)
			: m.months.length;
	return `<div class="src-offer"><b>${money(offer.rate, offer.currency)} / ${basisLabel(
		m.basis
	)}</b> ${pick}
		<small>${contract} · ${t("合同明细", "Partida")} ${esc(m.line)} · ${esc(offer.supplier)}</small>
		<small>${t("钉钉审批号", "Folio de DingTalk")} · ${originalApproval({
		source_ref: { business_id: m.folio },
		source_url: m.original?.url,
	})}</small>
		${m.original ? `<small>${esc(fileLabel(m.original))}</small>` : ""}
		<small>${t("有效期", "Vigencia")} · ${esc(m.start)} – ${esc(m.end)}</small>
		<small>${t("服务期", "Periodo")} · ${esc(m.periods?.[m.months[0]]?.[0] || m.months[0])} – ${esc(
		m.periods?.[m.months.at(-1)]?.[1] || m.months.at(-1)
	)}</small>
		${
			m.interval || !m.units
				? `<small>${t("每期月数", "Meses por periodo")} · ${number(
						m.interval || 1
				  )} · ${number(m.months.length)} ${t("期", "periodos")}</small>`
				: m.months.map((key) => `<small>${esc(servicePeriod(m, key))}</small>`).join("")
		}
		${
			m.acceptance
				? `<small>${t("验收条件", "Criterios de aceptación")} · ${esc(
						m.acceptance
				  )}</small>`
				: ""
		}
		${
			m.advance != null
				? `<small>${t("约定预付款", "Anticipo acordado")} · ${money(
						m.advance,
						offer.currency
				  )} · ${t("未税余款", "Resto antes de impuestos")} · ${money(
						quantity * offer.rate - m.advance,
						offer.currency
				  )}</small>`
				: ""
		}
		<small>${t("本次金额", "Importe")} · ${money(quantity * offer.rate, offer.currency)}</small>
		<small>${t("合同付款条件", "Condiciones de pago")} · ${esc(m.payment_terms)}</small>
		<small>${t("合同总额度", "Tope")} · ${money(m.cap, offer.currency)}</small>
		<small>${t("转入前已占用", "Comprometido antes del ERP")} · ${money(
		m.prior,
		offer.currency
	)}</small>
		${
			m.remaining_after == null
				? ""
				: `<small>${t("本次下单后可用额度", "Saldo tras esta orden")} · ${money(
						m.remaining_after,
						offer.currency
				  )}</small>`
		}
		<small>${t("核对人", "Verificado por")} · ${esc(m.verified_by)}</small></div>`;
}

function directionLabel(value) {
	return value === "import"
		? t("原料进口", "Importación de materiales")
		: t("成品出口", "Exportación de productos terminados");
}

function serviceBatch(desk, order) {
	const current = desk.doc;
	const po = current.orders.find((r) => r.name === order && r.can_link_batch);
	if (!po) return;
	formAction(
		t("关联成本批次", "Vincular lote de costos"),
		[
			link("batch", t("海外成本批次", "Lote de costos"), "Overseas Cost Batch", {
				reqd: 1,
				default: po.cost_batch,
			}),
			{
				fieldtype: "Select",
				fieldname: "direction",
				label: t("物流方向", "Operación"),
				reqd: 1,
				default: po.cost_direction,
				options: [
					{ value: "", label: "" },
					...["import", "export"].map((value) => ({
						value,
						label: directionLabel(value),
					})),
				],
			},
		],
		t("关联", "Vincular"),
		async ({ batch, direction }) => {
			await groupApi("procurement_service_costs.link_batch", {
				order,
				batch,
				direction,
				previous: po.cost_batch,
			});
			if (current === desk.doc) await desk.show();
		}
	);
}

function serviceDeposit(desk, order) {
	const current = desk.doc;
	formAction(
		t("关联押金凭证", "Vincular garantía"),
		[
			link(
				"voucher",
				t("已提交的押金支付或退回凭证", "Póliza registrada de depósito o devolución"),
				"Journal Entry",
				{ reqd: 1, filters: { company: current.company, docstatus: 1 } }
			),
		],
		t("关联", "Vincular"),
		async ({ voucher }) => {
			await groupApi("procurement_service_statement.attach_deposit", { order, voucher });
			if (current === desk.doc) await desk.show();
		}
	);
}

async function serviceStatement(desk, order) {
	const current = desk.doc;
	const data = await groupApi("procurement_service_statement.statement", { order }, "GET");
	if (current !== desk.doc) return;
	const labels = {
		accepted_net: t("验收未税额", "Aceptado sin impuestos"),
		invoiced: t("已开票", "Facturado"),
		credit: t("红字应付", "Notas de crédito"),
		advance: t("累计预付", "Anticipos"),
		applied: t("预付抵扣", "Anticipos aplicados"),
		unapplied: t("未抵扣", "Sin aplicar"),
		paid: t("付款（含预付）", "Pagos con anticipos"),
		refunds: t("退款", "Reembolsos"),
		outstanding: t("应付余额", "Saldo por pagar"),
		deposit: t("押金支付", "Garantías pagadas"),
		returned: t("押金退回", "Garantías devueltas"),
	};
	const summary = table(
		[t("币种", "Moneda"), ...Object.values(labels)],
		data.totals.map(
			(row) =>
				`<tr><td>${esc(row.currency)}</td>${Object.keys(labels)
					.map((k) => `<td class="src-num">${number(row[k] || 0, 2)}</td>`)
					.join("")}</tr>`
		)
	);
	const ledger = table(
		[
			t("单据", "Documento"),
			t("服务订单", "Orden"),
			t("验收数量", "Cantidad aceptada"),
			t("金额", "Importe"),
			t("应付余额", "Saldo por pagar"),
		],
		data.lines.map(
			(r) => `<tr><td>${nativeLink(r.doctype, r.name)}</td><td>${(r.orders || [])
				.map((n) => nativeLink("Purchase Order", n))
				.join(" · ")}</td>
			<td>${r.accepted == null ? "" : number(r.accepted) + " / " + number(r.qty)}</td><td>${money(
				r.accepted_net ?? r.total,
				r.currency
			)}</td>
			<td>${r.outstanding == null ? "" : money(r.outstanding, r.currency)}</td></tr>`
		)
	);
	const transfers = table(
		[
			t("日期", "Fecha"),
			t("收付款", "Movimiento"),
			t("核销单据", "Documento"),
			t("收付金额", "Importe"),
			t("账户", "Cuenta"),
			t("银行流水", "Movimiento bancario"),
			t("日记账", "Diario"),
		],
		data.transfers.map(
			(row) => `<tr><td>${esc(row.date)}</td><td>${nativeLink(
				"Payment Entry",
				row.name
			)}</td>
			<td>${nativeLink(row.doctype, row.target)}</td><td>${
				row.refund ? t("退款", "Reembolso") : t("付款", "Pago")
			} · ${money(row.amount, row.currency)}</td>
			<td>${esc(row.bank)}</td><td>${row.bank_records
				.map((n) => nativeLink("Bank Transaction", n))
				.join(" · ")}</td>
			<td>${row.journal_records
				.map((n) => nativeLink("CN Cash Journal Entry", n))
				.join(" · ")}</td></tr>`
		)
	);
	const shared = data.shared.length
		? notice(t("共享单据单独列示，未计入合计", "Documentos compartidos excluidos del total")) +
		  data.shared.map((n) => nativeLink("Purchase Invoice", n)).join(" · ")
		: "";
	const form = new frappe.ui.Dialog({
		title: t("服务供应商对账", "Estado de cuenta de servicios"),
		fields: [info("")],
		size: "extra-large",
	});
	form.fields_dict.context.$wrapper.html(`<div class="dlp-sourcing"><h3>${esc(
		data.company
	)} · ${esc(data.supplier)}</h3>${summary}
		<h3>${t("已提交单据", "Documentos registrados")}</h3>${ledger}${shared}
		<h3>${t("收付款明细", "Detalle de movimientos")}</h3>${transfers}</div>`);
	form.show();
}

async function serviceCharges(desk, order) {
	const current = desk.doc;
	const data = await groupApi("procurement_service_costs.charges", { order }, "GET");
	if (current !== desk.doc) return;
	const form = new frappe.ui.Dialog({
		title: t("物流结算", "Liquidación logística"),
		fields: [info("")],
		size: "extra-large",
	});
	const host = form.fields_dict.context.$wrapper;
	const rows = data.rows.map((r, i) => {
		const fee = r.matches.find((f) => f.rule === r.selected);
		const options = r.matches
			.map(
				(f) =>
					`<option value="${esc(f.rule)}" ${
						f.rule === r.selected ? "selected" : ""
					}>${esc(f.label + " · " + f.rule)}</option>`
			)
			.join("");
		return `<tr><td>${nativeLink("Purchase Invoice", r.invoice)}<small>${esc(
			r.line
		)}</small></td>
			${["net", "tax", "gross"]
				.map((k) => `<td>${r[k] == null ? "" : money(r[k], r.currency)}</td>`)
				.join("")}
			<td>${
				r.selected && !fee
					? notice(
							t("原费用已变化，请重新关联", "El cargo cambió. Vuelva a vincularlo.")
					  )
					: ""
			}
			<select class="form-control" data-fee="${i}" ${
			data.can_bind ? "" : "disabled"
		}><option value=""></option>${options}</select></td>
			<td>${fee ? money(fee.allocated_cny, "CNY") : ""}</td>
			<td>${
				data.can_bind
					? `<button class="btn btn-default btn-sm" data-bind="${i}">${t(
							"保存关联",
							"Guardar vínculo"
					  )}</button>`
					: ""
			}</td></tr>`;
	});
	host.html(`<div class="dlp-sourcing"><div class="src-facts">${directionLabel(data.direction)} ·
		<a target="_blank" rel="noopener" href="/desk/overseas-cost-workbench?screen=detail&tab=items&batch=${encodeURIComponent(
			data.batch
		)}">${esc(data.batch)}</a>
		· ${t("税费预算", "Impuestos previstos")} ${
		data.tax_budget == null ? "" : money(data.tax_budget, data.currency)
	}</div>
		${notice(
			t(
				"仅列出批次中币种、未税金额一致且已分摊的实际费用。清空选择后保存可解除关联。",
				"Solo cargos reales distribuidos con la misma moneda e importe neto. Deja la selección vacía y guarda para desvincular."
			)
		)}
		${table(
			[
				t("采购应付", "Factura"),
				t("未税金额", "Neto"),
				t("实际税费", "Impuestos y cargos"),
				t("价税合计", "Total"),
				t("海外成本费用", "Cargo del lote"),
				t("分摊合计", "Total distribuido"),
				"",
			],
			rows
		)}</div>`);
	host[0].onclick = async (e) => {
		const btn = e.target.closest("[data-bind]");
		if (!btn || btn.disabled || current !== desk.doc) return;
		const i = btn.dataset.bind,
			row = data.rows[i];
		const rule = host[0].querySelector(`[data-fee="${i}"]`).value;
		if ((row.selected || "") === rule) return;
		btn.disabled = true;
		try {
			await groupApi("procurement_service_costs.bind_charge", {
				order,
				line: row.line,
				rule,
				previous: row.selected,
			});
			form.hide();
			await serviceCharges(desk, order);
		} catch {
			form.set_alert(saveFailed, "warning");
		} finally {
			btn.disabled = false;
		}
	};
	form.show();
}

async function batchServices(desk, revision, batch) {
	const rows = await groupApi("procurement_service_costs.batch_orders", { batch }, "GET");
	if (revision !== desk.revision) return;
	desk.root.innerHTML =
		`<div class="src-bar"><a href="/desk/overseas-cost-workbench?screen=detail&tab=items&batch=${encodeURIComponent(
			batch
		)}">‹ ${esc(batch)}</a></div>` +
		(rows.length
			? table(
					[t("服务需求", "Solicitud"), t("订单", "Orden"), t("应付", "Factura")],
					rows.map(
						(r) => `<tr><td>${
							r.request
								? `<a href="${servicesPath}/${encodeURIComponent(
										r.request
								  )}">${esc(r.request)}</a>`
								: ""
						}</td>
			<td>${nativeLink("Purchase Order", r.order)}</td><td>${r.invoices
							.map((n) => nativeLink("Purchase Invoice", n))
							.join(" · ")}</td></tr>`
					)
			  )
			: notice(
					t(
						"本批次暂无可查看的服务订单。",
						"No hay órdenes de servicio visibles para este lote."
					)
			  ));
}
