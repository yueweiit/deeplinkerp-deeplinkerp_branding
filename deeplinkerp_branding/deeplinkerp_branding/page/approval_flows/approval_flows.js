/* global frappe */
frappe.pages["approval-flows"].on_page_load = (wrapper) => {
	const es = /^es(?:[-_]|$)/i.test(frappe.boot.lang || frappe.lang || "");
	const t = (zh, mx) => (es ? mx : zh);
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const title = t("审批流配置", "Flujos de aprobación");
	const page = frappe.ui.make_app_page({ parent: wrapper, title, single_column: true });
	const root = page.main[0];
	const find = (selector) => root.querySelector(selector);
	const api = async (method, args = {}, type = "GET") => {
		const res = await frappe.call({
			method: "deeplinkerp_branding.services." + method,
			type,
			args,
		});
		if (res.exc || !res.message) throw new Error(method);
		return res.message;
	};
	const tabs = {
		Buying: t("采购", "Compras"),
		Sales: t("销售", "Ventas"),
		Finance: t("财务", "Contabilidad"),
		Payment: t("付款", "Pagos"),
		Operations: t("付款申请", "Solicitudes de pago"),
		Inventory: t("库存调整", "Ajustes de inventario"),
		Logistics: t("物流", "Logística"),
	};
	const types = {
		Production: t("生产性采购", "Compras para producción"),
		Daily: t("非生产性采购", "Compras no productivas"),
		Projects: t("设备工程与研发", "Equipos, obras e I+D"),
		Service: t("服务采购", "Compra de servicios"),
	};
	const steps = {
		split: t("分摊确认", "Confirmación de reparto"),
		payment: t("付款审批", "Autorización de pago"),
		finance: t("财务审核", "Revisión financiera"),
		cashier: t("出纳登记", "Registro de tesorería"),
	};
	const nodes = {
		Operations: Object.keys(steps),
		Buying: [
			t("提交需求", "Solicitud"),
			"demand",
			"quote",
			"award",
			t("采购订单", "Orden de compra"),
		],
		Sales: [t("提交销售订单", "Pedido enviado"), "approve", t("投产放行", "Liberación")],
		Finance: [
			t("记账凭证草稿", "Póliza en borrador"),
			"approve",
			t("记账", "Contabilización"),
		],
		Payment: [
			t("对外付款草稿", "Pago en borrador"),
			"approve",
			t("付款过账", "Contabilización"),
		],
		Logistics: [t("物流单", "Embarque"), "approve", t("允许发货", "Autorizar envío")],
		Inventory: [
			t("调账草稿", "Ajuste en borrador"),
			"approve",
			t("更新库存", "Actualizar existencias"),
		],
	};
	const namesByTab = {
		Sales: t("财务放行", "Autorización financiera"),
		Finance: t("凭证审核", "Revisión de póliza"),
		Payment: t("付款审核", "Autorización de pago"),
		Inventory: t("调账审核", "Revisión del ajuste"),
		Logistics: t("发货审批", "Autorizar envío"),
	};
	const policy = {
		Operations: t(
			"按承担 BU 分别确认，再由付款 BU 审批整单。财务和出纳按付款公司。人选来自运营授权，工资社保单独设置。",
			"Cada unidad confirma su parte y la pagadora autoriza el total. Finanzas y tesorería corresponden a la empresa pagadora. Los accesos de nómina son independientes."
		),
		Sales: t(
			"仅列出有投产放行权限的人员。收款记录仅供参考。",
			"Se requiere permiso para autorizar la producción. Los cobros son informativos."
		),
		Finance: t(
			"审核人须有记账凭证提交权限。",
			"Se requiere permiso para enviar pólizas contables."
		),
		Payment: t(
			"仅适用于对外付款。收款和内部转账沿用原流程。",
			"Solo aplica a pagos a terceros. Los cobros y las transferencias internas no cambian."
		),
		Logistics: t(
			"仅用于 ERP 新发运。选择独立审批人后可送审。",
			"Solo envíos nuevos de ERP. Selecciona un aprobador independiente."
		),
		Inventory: t(
			"仅适用于库存调账单。日常出入库、移库沿用原流程。",
			"Solo aplica a conciliaciones de inventario. No afecta entradas, salidas ni traslados."
		),
	};
	const ledgerOptions = (items, value) =>
		Object.entries(items)
			.map(
				([k, v]) =>
					`<option value="${esc(k)}"${k === value ? " selected" : ""}>${esc(v)}</option>`
			)
			.join("");
	let limitRule;
	let data,
		current,
		stages,
		revision = 0,
		tab = "Buying",
		picks = {},
		edited = false,
		saving = false;
	root.innerHTML = `<div class="src-routing">
		<div data-tabs>${Object.entries(tabs)
			.map(([key, label]) => `<button type="button" data-tab="${key}">${label}</button>`)
			.join("")}</div>
		<div class="sr-scope">
			<label><span data-company-label></span><select class="form-control" data-company></select></label>
			<label data-ops hidden>${t("申请类型", "Solicitud")}<select class="form-control" data-kind>
				<option value="Operations">${t(
					"付款与报销（含物流）",
					"Pagos y reembolsos, incluida logística"
				)}</option>
				<option value="Payroll">${t("工资社保", "Nómina y seguridad social")}</option>
			</select></label>
			<label data-ops hidden>BU<select class="form-control" data-unit></select></label>
			<label data-type>${t(
				"采购类型",
				"Tipo de compra"
			)}<select class="form-control" data-lane>${ledgerOptions(types)}</select></label>
		</div>
		<div data-editor></div>
		<div data-limit hidden></div>
		<div data-footer hidden><div class="sr-note"><div data-policy></div><div role="status" data-warning></div></div><span class="text-muted" role="status" data-result></span><button class="btn btn-sm btn-primary" type="button" data-save disabled>${t(
			"保存",
			"Guardar"
		)}</button></div>
	</div>`;
	const company = find("[data-company]"),
		lane = find("[data-lane]"),
		editor = find("[data-editor]");
	const unit = find("[data-unit]"),
		kind = find("[data-kind]");
	const scope = () => ({
		company: company.value,
		purchase_type:
			tab === "Buying"
				? lane.value
				: tab === "Operations"
				? kind.value + (unit.value ? ":" + unit.value : "")
				: tab,
	});
	const label = (id) => data.people.find((p) => p.name === id)?.full_name || id;
	const names = (list) => list.map(label).join(es ? ", " : "、");
	const visual = () => {
		const steps = tab === "Operations" ? Object.keys(stages) : nodes[tab];
		return `<ol class="sr-steps">${steps
			.map((step, i) => {
				const title = `<span>${i + 1}</span> ${stages[step] || step}`;
				if (!stages[step]) return `<li>${title}</li>`;
				let who =
					picks[step] === null
						? t("默认规则", "Regla predeterminada")
						: names(picks[step]) ||
						  (step === "quote"
								? t("选择经办人", "Elige compradores")
								: t("选择审批人", "Elige responsables"));
				if (tab === "Operations" && picks[step] === null) {
					who = names(data.defaults[step] || []) || t("未指定", "Sin asignar");
				}
				const branch =
					step === "payment" && limitRule?.reviewer
						? `<small>${esc(limitSummary())}</small>`
						: "";
				return `<li><button type="button" aria-pressed="${
					step === current
				}" data-step="${step}">${title}<small title="${esc(who)}">${esc(
					who
				)}</small>${branch}</button></li>`;
			})
			.join("")}</ol>`;
	};
	function update() {
		find("[data-result]").textContent = "";
		find("[data-steps]").innerHTML = visual();
		edited = Object.keys(stages).some(
			(k) => JSON.stringify(picks[k]) !== JSON.stringify(data[k] || null)
		);
		company.disabled = lane.disabled = unit.disabled = kind.disabled = edited || saving;
		if (find("[data-edit-limit]")) find("[data-edit-limit]").disabled = edited || saving;
		for (const btn of root.querySelectorAll("[data-tab]")) btn.disabled = edited || saving;
		find("[data-reset]").hidden = !edited;
		const buyers = picks.quote || [],
			award = picks.award || data.defaults.award || [];
		const conflict = buyers.length === 1 && award.length === 1 && buyers[0] === award[0];
		const limited = buyers.length && buyers.every((user) => data.quote_limits?.[user]);
		find("[data-warning]").textContent = conflict
			? picks.award
				? t(
						"经办人和选商审批人只有同一人，请另选一人。",
						"La única persona asignada no puede aprobar su propia selección. Elige a otra persona."
				  )
				: t(
						"该经办人也是集团采购默认审批人，集团采购需另选审批人。",
						"El comprador también autoriza compras del grupo. Asigna otro autorizador."
				  )
			: limited
			? t(
					"所选人员均有集团采购送审限制，请查看经办人列表。",
					"Todos los compradores seleccionados tienen restricciones para enviar compras del grupo. Revisa la lista."
			  )
			: "";
		find("[data-save]").disabled =
			saving || !edited || Object.values(picks).some((v) => v !== null && !v.length);
	}
	function limitSummary() {
		const name =
			limitRule.people.find((p) => p.name === limitRule.reviewer)?.full_name ||
			limitRule.reviewer;
		return `> ¥${(limitRule.threshold / 100).toLocaleString("en-US")} → ${name}`;
	}
	function renderLimit() {
		const panel = find("[data-limit]");
		panel.hidden = tab !== "Operations";
		if (panel.hidden) return;
		const rule = limitRule;
		panel.innerHTML = `<div class="sr-default" style="margin-top:16px">
			<div class="d-flex flex-wrap align-items-center justify-content-between">
				<strong>${t("集团付款复核", "Segunda autorización del grupo")} · ${esc(
			rule.reviewer ? limitSummary() : t("未设置", "Sin definir")
		)}</strong>
				<button type="button" class="btn btn-default btn-xs" data-edit-limit>${t(
					"修改规则",
					"Editar regla"
				)}</button>
			</div>
			<div class="sr-note">${t(
				"按整单对外付款金额判断。提交日按 ERP 最新有效采购汇率折算人民币。超过门槛须先通过付款审批，再由集团复核人单独通过。适用所有公司、物流、报销和工资社保。",
				"Se convierte el total externo a CNY con el tipo de compra vigente al envío. Por encima del límite, la autorización de pago requiere la segunda firma del grupo. Aplica a todas las empresas, logística, reembolsos y nómina."
			)}</div>
		</div>`;
		find("[data-edit-limit]").onclick = () => {
			const labels = Object.fromEntries(
				rule.people.map((p) => [p.name, (p.full_name || p.name) + " · " + p.name])
			);
			const modal = new frappe.ui.Dialog({
				title: t("集团付款复核", "Segunda autorización del grupo"),
				fields: [
					{
						fieldtype: "Currency",
						fieldname: "amount",
						label: t("整单超过（CNY）", "Total superior a (CNY)"),
						reqd: 1,
						options: "CNY",
						precision: 2,
						default: rule.threshold / 100,
					},
					{
						fieldtype: "Select",
						fieldname: "person",
						label: t("集团复核人", "Responsable del grupo"),
						reqd: 1,
						options: rule.people.map((p) => ({
							value: p.name,
							label: labels[p.name],
						})),
						default: rule.reviewer || "",
					},
					{
						fieldtype: "HTML",
						options: `<p class="text-muted">${t(
							"适用于各公司新提交及退回重提的申请。复核人须有所有运营公司访问权限。",
							"Para solicitudes nuevas y reenviadas. Requiere acceso a todas las empresas de Operaciones."
						)}</p>`,
					},
				],
				primary_action_label: t("保存集团规则", "Guardar regla del grupo"),
				async primary_action(v) {
					const threshold = Math.round(Number(v.amount) * 100);
					if (!Number.isSafeInteger(threshold) || threshold <= 0)
						return frappe.msgprint(t("请填写有效金额", "Indica un importe válido"));
					modal.disable_primary_action();
					try {
						const saved = await api(
							"operation_approval.set_amount_policy",
							{ threshold, reviewer: v.person, version: rule.version },
							"POST"
						);
						limitRule = { ...rule, ...saved };
						modal.hide();
						renderLimit();
						if (data && tab === "Operations") update();
					} finally {
						modal.enable_primary_action();
					}
				},
			});
			modal.show();
		};
	}
	function buyerLimit(id) {
		const award = picks.award || data.defaults.award;
		if (award?.length === 1 && award[0] === id)
			return picks.award
				? t(
						"唯一选商审批人，不能自审",
						"Único autorizador. No puede aprobar su propia selección"
				  )
				: t(
						"集团采购默认审批人，不能自审",
						"Autorizador del grupo. No puede aprobar su propia selección"
				  );
		return {
			binding: t(
				"集团送审需核实钉钉绑定",
				"Para enviar al grupo, verifica el vínculo con DingTalk"
			),
			company: t("无默认采购公司权限", "Sin acceso a la empresa de compras predeterminada"),
			finance: t(
				"集团订单财务审批人，不能送审",
				"Autoriza el pago del grupo. No puede enviar la selección"
			),
		}[data.quote_limits?.[id]];
	}
	function options() {
		const query = find("[data-search]").value.trim().toLowerCase();
		const available = data.eligible
			? data.people.filter((p) => data.eligible[current].includes(p.name))
			: current === "quote"
			? data.people.filter((p) => data.buyers.includes(p.name))
			: data.people;
		const people = available.filter((p) =>
			(p.full_name + " " + p.name).toLowerCase().includes(query)
		);
		find("[data-people]").innerHTML =
			people
				.map(
					(p) => `<label>
			<input type="checkbox" data-user="${esc(p.name)}" ${
						picks[current].includes(p.name) ? "checked" : ""
					}>
			<span>${esc(p.full_name || p.name)}${
						current === "quote" && buyerLimit(p.name)
							? `<small class="sr-limit">${esc(buyerLimit(p.name))}</small>`
							: ""
					}</span><small>${esc(p.name)}</small></label>`
				)
				.join("") ||
			`<span class="text-muted">${
				available.length
					? t("没有匹配的用户", "Sin coincidencias")
					: t(
							"本公司没有具备相应权限的人员",
							"No hay usuarios con los permisos necesarios para esta empresa"
					  )
			}</span>`;
	}
	function details() {
		const selected = picks[current];
		const standard = esc(names(data.defaults[current] || []));
		const noBoss = t("未配置默认审批人", "Sin responsable predeterminado");
		const handling = current === "quote";
		const hint =
			tab === "Operations"
				? standard ||
				  `<a href="/desk/operations-access">${t(
						"在运营授权指定人员",
						"Configurar accesos de Operaciones"
				  )}</a>`
				: handling
				? t(
						"由本公司有采购权限的人员报价、比价和选商。",
						"El personal de compras autorizado para esta empresa puede cotizar, comparar y elegir proveedores."
				  )
				: current === "approve"
				? t(
						"沿用现有角色权限。指定审批人后，仅名单中具备原权限的人员可以审核。",
						"Se conservan los permisos actuales. Si asignas responsables, solo ellos podrán aprobar con sus permisos vigentes."
				  )
				: current === "award"
				? t("集团采购", "Compra de grupo") +
				  " · " +
				  (standard || noBoss) +
				  "　" +
				  t("普通采购 · 采购经理", "Compra individual · Gerencia de compras")
				: standard || noBoss;
		const defaults = t("默认规则", "Regla predeterminada");
		const custom = handling
			? t("指定经办人", "Asignar compradores")
			: t("指定审批人", "Elegir responsables");
		editor.innerHTML = `<div data-steps></div><div class="sr-head">
			<strong>${stages[current]}</strong>
			<select data-mode aria-label="${stages[current]}" class="form-control">${ledgerOptions(
			{ standard: defaults, custom },
			selected === null ? "standard" : "custom"
		)}</select>
			<button type="button" class="btn btn-xs btn-default" data-reset>${t(
				"放弃修改",
				"Descartar cambios"
			)}</button>
		</div>${
			selected === null
				? `<div class="sr-default">${hint}</div>`
				: `<div class="sr-box">${
						handling
							? `<p class="sr-note">${t(
									"仅名单内的采购员可以报价、选商和送审。参与选商的人不能审批本单。",
									"Solo los compradores asignados pueden cotizar, elegir proveedor y enviar a autorización. Quien participe en la selección no puede aprobarla."
							  )}</p>`
							: ""
				  }<div data-picked></div>
			<input type="search" class="form-control" data-search aria-label="${custom}" placeholder="${t(
						"搜索姓名或邮箱",
						"Buscar por nombre o correo"
				  )}">
			<div data-people></div></div>`
		}`;
		if (selected !== null) {
			find("[data-search]").oninput = options;
			options();
			showSelected();
		}
		update();
	}
	function showSelected() {
		find("[data-picked]").innerHTML =
			picks[current]
				.map(
					(id) =>
						`<button type="button" class="btn btn-xs btn-default" data-remove="${esc(
							id
						)}" title="${esc(id)}">${esc(label(id))} ×</button>`
				)
				.join("") ||
			`<span class="text-muted">${t(
				"至少选择一人",
				"Selecciona al menos una persona"
			)}</span>`;
	}

	function reset() {
		picks = Object.fromEntries(
			Object.keys(stages).map((k) => [k, data[k] ? [...data[k]] : null])
		);
		details();
	}
	async function loadRules() {
		const group = "__group_logistics__";
		const option = company.querySelector('option[value="' + group + '"]');
		if (tab === "Logistics" && !option) {
			company.add(new Option(t("集团统一审批", "Autorización del grupo"), group), 1);
			company.value = group;
		} else if (tab !== "Logistics" && option) {
			if (company.value === group) company.value = "";
			option.remove();
		}
		const request = ++revision;
		data = null;
		find("[data-limit]").hidden = true;
		if (tab === "Operations") {
			const policy = await api("operation_approval.amount_policy");
			if (request !== revision) return;
			limitRule = policy;
			renderLimit();
		}
		for (const item of company.options) {
			item.hidden = !!(
				tab === "Operations" &&
				item.value &&
				!limitRule.companies.includes(item.value)
			);
		}
		if (tab === "Operations" && !limitRule.companies.includes(company.value)) {
			company.value =
				limitRule.companies.find((c) => [...company.options].some((o) => o.value === c)) ||
				"";
			unit.value = "";
		}
		find("[data-footer]").hidden = true;
		find("[data-company-label]").textContent =
			tab === "Buying"
				? t("需求公司", "Empresa beneficiaria")
				: t("单据公司", "Empresa del documento");
		find("[data-type]").hidden = tab !== "Buying";
		find("[data-company-label]").parentElement.parentElement.style.gridTemplateColumns =
			tab === "Operations" ? "repeat(auto-fit,minmax(min(100%,220px),1fr))" : "";
		root.querySelectorAll("[data-ops]").forEach((el) => (el.hidden = tab !== "Operations"));
		for (const btn of root.querySelectorAll("[data-tab]"))
			btn.setAttribute("aria-pressed", String(btn.dataset.tab === tab));
		stages =
			tab === "Operations"
				? unit.value
					? { split: steps.split, payment: steps.payment }
					: steps
				: tab === "Buying"
				? {
						demand: t("需求审批", "Autorizar solicitud"),
						quote: t("报价选商", "Cotizar y elegir"),
						award: t("选商审批", "Autorizar selección"),
				  }
				: { approve: namesByTab[tab] };
		current = Object.keys(stages)[0];
		editor.textContent = company.value
			? t("加载中…", "Cargando…")
			: t("选择子公司以查看审批节点。", "Elige una empresa para ver las etapas.");
		if (!company.value) return;
		try {
			const result = await api("procurement_group_routes.get_flow", scope());
			if (request !== revision) return;
			data = result;
			if (tab === "Operations") {
				const units = Object.fromEntries(
					Object.entries(data.units).map(([k, v]) => [k, k + " · " + v])
				);
				unit.innerHTML = ledgerOptions(
					{ "": t("公司默认", "Por empresa"), ...units },
					unit.value
				);
			}
			const action = ["Finance", "Payment", "Inventory"].includes(tab)
				? t(
						"指定后，经办人先存草稿，由审批人审核并提交过账。",
						"Al asignar, el autor guarda el borrador y el responsable lo revisa y lo envía para contabilizar."
				  )
				: "";
			find("[data-policy]").textContent =
				tab === "Buying"
					? t(
							"报价经办人变更后立即生效。审批节点任一人通过即可，已送审的保留原审批人。",
							"Los cambios de comprador son inmediatos. Basta una aprobación por etapa. Se conservan los responsables de las autorizaciones en curso."
					  )
					: [
							policy[tab],
							action,
							t(
								"同一节点任一人通过即可。已送审的节点保留原名单。",
								"Basta una aprobación por etapa. Las etapas en curso conservan sus responsables."
							),
					  ]
							.filter(Boolean)
							.join(" ");
			find("[data-footer]").hidden = false;
			reset();
		} catch {
			if (request === revision)
				editor.innerHTML = `<button type="button" class="btn btn-default btn-sm" data-reload>${t(
					"重新加载",
					"Reintentar"
				)}</button>`;
		}
	}
	find("[data-save]").onclick = async () => {
		if (
			!data ||
			saving ||
			!edited ||
			Object.values(picks).some((v) => v !== null && !v.length)
		)
			return;
		saving = true;
		update();
		editor.inert = true;
		try {
			const reviewers = Object.fromEntries(
				Object.entries(picks).map(([k, v]) => [k, v || []])
			);
			const result = await api(
				"procurement_group_routes.set_flow",
				{ ...scope(), reviewers: JSON.stringify(reviewers), version: data.version || "" },
				"POST"
			);
			data = {
				...result,
				eligible: data.eligible,
				units: data.units,
				people: data.people,
				buyers: data.buyers,
				quote_limits: data.quote_limits,
				defaults: data.defaults,
			};
			reset();
		} finally {
			saving = false;
			editor.inert = false;
			update();
			if (!edited) find("[data-result]").textContent = t("已保存", "Guardado");
		}
	};
	find("[data-tabs]").onclick = (e) => {
		if (e.target.dataset.tab && !edited && !saving && tab !== e.target.dataset.tab) {
			unit.value = "";
			tab = e.target.dataset.tab;
			loadRules();
		}
	};
	company.onchange = () => {
		unit.value = "";
		loadRules();
	};
	kind.onchange = unit.onchange = lane.onchange = loadRules;
	editor.onclick = (event) => {
		const button = event.target.closest("button");
		if (!button) return;
		if (button.hasAttribute("data-reload")) return loadRules();
		if (button.hasAttribute("data-reset")) return reset();
		if (button.dataset.step) {
			current = button.dataset.step;
			details();
		} else if (button.dataset.remove) {
			picks[current] = picks[current].filter((id) => id !== button.dataset.remove);
			showSelected();
			options();
			update();
		}
	};
	editor.onchange = ({ target }) => {
		if (target.hasAttribute("data-mode")) {
			picks[current] = target.value === "standard" ? null : [...(data[current] || [])];
			details();
		} else if (target.dataset.user) {
			const id = target.dataset.user;
			if (target.checked) picks[current].push(id);
			else picks[current] = picks[current].filter((value) => value !== id);
			showSelected();
			update();
		}
	};
	wrapper.openFlows = async () => {
		const opts = frappe.route_options || {};
		frappe.route_options = null;
		if (edited || saving) return;
		const request = ++revision;
		const companies = await api("approval_flows.companies");
		if (request !== revision) return;
		const previous = company.value;
		if (["Logistics", "Operations"].includes(opts.lane)) tab = opts.lane;
		if (opts.company && opts.company !== previous) unit.value = "";
		company.innerHTML =
			`<option value="">${t("选择子公司", "Selecciona una empresa")}</option>` +
			ledgerOptions(
				Object.fromEntries(companies.map((c) => [c, c])),
				opts.company || previous
			);
		if (Object.hasOwn(types, opts.purchase_type)) {
			tab = "Buying";
			lane.value = opts.purchase_type;
		}
		await loadRules();
	};
};
frappe.pages["approval-flows"].on_page_show = (wrapper) => wrapper.openFlows();
