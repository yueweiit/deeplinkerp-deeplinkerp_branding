/* Shared by production and indirect goods; never pass supplier bids to the beneficiary view. */
const companyLabel = (name) => frappe.boot.company_labels?.[name] || name;
function executionLabels() {
	return {
		Local: t("本地采购", "Compra local"),
		BUCN007: t("委托 BUCN007 代采", "Encargo a BUCN007"),
		Self: t("BU 自行采购", "Compra propia de la unidad"),
	};
}

function assignmentLabel(row) {
	if (row.execution === "External") return externalProvider();
	const mode = executionLabels()[row.execution];
	if (!row.assignment) return mode;
	return row.execution === "Local" ? row.assignment : row.assignment + " · " + mode;
}

function productionPurposes() {
	return {
		Order: t("按订单生产", "Producción por pedido"),
		MRO: t("工厂运维", "Mantenimiento y operación de planta"),
	};
}

function goodsLabel(item) {
	return item.purpose ? item.label.split(" · ").at(-1) : item.label;
}

function assignmentOptions(ctx, getForm) {
	const select = (fieldname, label, options, onchange) => ({
		fieldtype: "Select",
		fieldname,
		label,
		options,
		reqd: 1,
		onchange,
	});
	const list = (names) =>
		Object.entries(names).map(([value, label]) => ({ value, label: esc(label) }));
	const units =
		ctx.unit_labels ||
		Object.fromEntries(
			Object.entries(ctx.business_units).map(([key, name]) => [key, key + " · " + name])
		);
	const blank = [{ value: "", label: "" }];
	function set(key, choices, value) {
		const form = getForm();
		form.set_df_property(key, "options", blank.concat(choices));
		if (form.get_value(key) !== value) form.set_value(key, value);
	}
	function buyers(target, preferred) {
		const people = ctx.pools[target] || [];
		set(
			"buyer_user",
			people.map((value) => ({ value, label: ctx.names[value] })),
			people.includes(preferred) ? preferred : people[0] || ""
		);
		const missing = target && !people.length;
		const note = missing
			? t(
					"该执行方未配置有效经办人，请改选执行方或联系管理员。",
					"Esta unidad no tiene comprador. Elige otra o contacta al administrador."
			  )
			: "";
		getForm().fields_dict.buyer_info.$wrapper.html(
			note ? '<div role="status" class="text-warning">' + esc(note) + "</div>" : ""
		);
		getForm().get_primary_btn().prop("disabled", Boolean(missing));
	}
	return { select, list, units, blank, set, buyers };
}

function assignmentFields(ctx, getForm, lookup) {
	const { select, list, units, blank, set, buyers } = assignmentOptions(ctx, getForm);
	const production = stream === "Production",
		trade = stream === "Trade";
	const help = {
		Order: t(
			"为指定订单配套，如随货交付的定制纸箱选「辅料」。",
			"Para un pedido específico. Las cajas personalizadas son materiales auxiliares."
		),
		MRO: t(
			"日常维护和通用补货，如仓库常备纸箱选「包装耗材」。",
			"Para el mantenimiento de la planta y la reposición de insumos. Para cajas de uso general, elige «Consumibles de empaque y embalaje»."
		),
		Trade: t(
			"成品直接转售。有客户订单选按单采购，电商或贸易补货选备货采购。",
			"Productos para reventa. Elige por pedido si ya hay cliente o para inventario si es reposición."
		),
	};
	const choices = ctx.goods_choices[stream];
	let refreshing = false,
		currentPurpose;
	function refresh(manual = false) {
		const form = getForm();
		if (!form || refreshing) return;
		refreshing = true;
		try {
			const unit = form.get_value("business_unit");
			const purpose = production ? form.get_value("purpose") || "" : stream;
			if (currentPurpose !== purpose) {
				currentPurpose = purpose;
				const options = Object.entries(choices)
					.filter(([, row]) => !production || row.purpose === purpose)
					.map(([value, row]) => ({ value, label: esc(goodsLabel(row)) }));
				form.set_df_property("category", "options", blank.concat(options));
				if (production) {
					form.set_df_property(
						"purpose",
						"description",
						help[purpose] ||
							t("先选本次购买用途。", "Elige el destino de esta compra.")
					);
					form.set_df_property("category", "read_only", !purpose);
				}
				form.set_value("category", "");
			}
			const detail = form.get_value("category");
			const category = choices[detail]?.route;
			lookup.suggest();
			const rule =
				unit &&
				[unit, unit.slice(2, 4), "*"]
					.map((scope) =>
						ctx.rules.find((row) => row.category === category && row.scope === scope)
					)
					.find(Boolean);
			const target = (manual && form.get_value("executing_unit")) || rule?.unit || "";
			const eligible = Object.keys(units).filter(
				(key) =>
					ctx.pools[key]?.length ||
					ctx.rules.some(
						(r) => r.unit === key && ["*", unit, unit?.slice(2, 4)].includes(r.scope)
					)
			);
			set(
				"executing_unit",
				eligible.map((value) => ({ value, label: esc(units[value]) })),
				target
			);
			buyers(target, target === rule?.unit ? rule.buyer : null);
			const canDelegate = unit?.startsWith("BUMX") && target === "BUCN007";
			form.set_df_property("commissioned", "hidden", !canDelegate);
			if (canDelegate)
				form.set_df_property(
					"commissioned",
					"description",
					ctx.agency_ready?.includes(unit)
						? t("普通采购无需勾选。", "No marcar para compras ordinarias.")
						: t(
								"仅代采需勾选。内部报价前需配置费率和确认人。",
								"Solo para encargos. Configura la tasa y el responsable antes de cotizar internamente."
						  )
				);
			if (form.get_value("commissioned")) form.set_value("commissioned", 0);
		} finally {
			refreshing = false;
		}
	}
	return {
		refresh,
		fields: [
			select(
				"business_unit",
				t("需求业务单元", "Unidad solicitante"),
				blank.concat(list(units)),
				() => refresh()
			),
			{ fieldtype: "Column Break" },
			select("executing_unit", t("采购执行方", "Unidad compradora"), blank, () =>
				refresh(true)
			),
			{ fieldtype: "Section Break" },
			...(production
				? [
						select(
							"purpose",
							t("采购用途", "Uso de la compra"),
							blank.concat(list(productionPurposes())),
							() => refresh()
						),
						{ fieldtype: "Column Break" },
				  ]
				: []),
			{
				...select(
					"category",
					trade
						? t("采购方式", "Modalidad de compra")
						: t("采购类别", "Categoría de compra"),
					blank,
					() => refresh()
				),
				description: trade ? help.Trade : "",
			},
			{ fieldtype: "Column Break" },
			select("buyer_user", t("采购经办人", "Comprador responsable"), blank),
			{ fieldtype: "HTML", fieldname: "buyer_info" },
			{
				fieldtype: "Check",
				fieldname: "commissioned",
				hidden: 1,
				label: t(
					"委托 BUCN007 代采（内部报价及服务费）",
					"Encargar a BUCN007 (cotización interna y comisión)"
				),
			},
			{ fieldtype: "Column Break" },
		],
	};
}

async function buyerConfigDialog(desk) {
	const config = await groupApi("bu_procurement.buyer_settings", {}, "GET");
	const { rules, pools, goods_choices: goods } = config;
	const tabs = {
		Production: typeLabels.Production,
		Trade: typeLabels.Trade,
		Daily: typeLabels.Daily,
		teams: t("执行方与经办人", "Unidades y compradores"),
	};
	let tab = stream;
	const units =
		config.unit_labels ||
		Object.fromEntries(
			Object.entries(config.units).map(([key, name]) => [key, key + " · " + name])
		);
	const scope = {
		"*": t("全部地区", "Todas las regiones"),
		CN: t("中国", "China"),
		MX: t("墨西哥", "México"),
		...units,
	};
	const names = Object.fromEntries(config.people.map((u) => [u.name, u.full_name || u.name]));
	const dialog = formAction(
		t("采购分配规则", "Reglas de asignación"),
		[{ fieldtype: "HTML", fieldname: "matrix" }],
		t("保存配置", "Guardar cambios"),
		async () => {
			const missing = rules.find((r) => !r.scope || !r.unit);
			if (missing) {
				tab = Object.keys(goods).find((key) => goods[key][missing.category]);
				render();
				focusRule(missing);
				frappe.throw(
					t("请选择适用范围和默认执行方。", "Elige el ámbito y la unidad compradora.")
				);
			}
			await groupApi("bu_procurement.save_rules", {
				rules: JSON.stringify(rules),
				pools: JSON.stringify(pools),
				version: config.version,
			});
			frappe.show_alert({
				message: t("采购分配规则已更新", "Reglas actualizadas"),
				indicator: "green",
			});
			await desk.show();
		},
		"extra-large"
	);
	const panel = dialog.fields_dict.matrix.$wrapper;
	const pick = (key, items, value) =>
		`<select class="form-control input-sm" data-key="${key}" title="${esc(
			items[value]
		)}">${ledgerOptions(items, value)}</select>`;
	const person = (u) => (names[u] || t("已失效", "Inactivo")) + " · " + u;
	const empty = t("未配置", "Sin asignar");
	function focusRule(row) {
		panel
			.find(
				`[data-row="${rules.indexOf(row)}"] [data-key="${row.scope ? "unit" : "scope"}"]`
			)
			.trigger("focus");
	}
	function categoryRows(key, item) {
		const rows = rules.filter((row) => row.category === key);
		const used = new Set(rows.map((row) => row.scope));
		const add =
			used.has("") || used.size === Object.keys(scope).length
				? ""
				: `<button type="button" class="btn btn-xs btn-link text-primary" data-add="${key}" title="${esc(
						goodsLabel(item)
				  )}">+ ${t("新增规则", "Regla")}</button>`;
		const label = `<th scope="rowgroup" rowspan="${
			rows.length || 1
		}"><div class="src-rule-label">${esc(goodsLabel(item))}${add}</div></th>`;
		if (!rows.length)
			return `<tr>${label}<td class="text-muted" colspan="4">${empty}</td></tr>`;
		return rows
			.map((row, i) => {
				const { scope: zone, unit, buyer } = row,
					list = pools[unit] || [];
				const available = Object.fromEntries(
					Object.entries(scope).filter(([s]) => s === zone || !used.has(s))
				);
				if (!zone) available[""] = t("选择范围", "Elige el ámbito");
				const primary = list[0];
				const people = {
					"": primary
						? (names[primary] || person(primary)) +
						  t("（执行方默认）", " (predeterminado)")
						: empty,
					...Object.fromEntries(list.map((u) => [u, person(u)])),
				};
				return `<tr data-row="${rules.indexOf(row)}">${i ? "" : label}
				<td>${pick("scope", available, zone)}</td><td>${pick(
					"unit",
					unit ? units : { "": empty, ...units },
					unit
				)}</td>
				<td>${pick("buyer", people, buyer || "")}</td>
				<td><button type="button" data-remove class="btn btn-sm btn-default">${t(
					"移除",
					"Quitar"
				)}</button></td></tr>`;
			})
			.join("");
	}
	function ruleRows() {
		const items = Object.entries(goods[tab]);
		if (tab !== "Production") return items.map((entry) => categoryRows(...entry)).join("");
		return Object.entries(productionPurposes())
			.map(
				([purpose, label]) =>
					`<tr class="src-rule-group"><th colspan="5">${esc(label)}</th></tr>` +
					items
						.filter(([, item]) => item.purpose === purpose)
						.map((entry) => categoryRows(...entry))
						.join("")
			)
			.join("");
	}
	function teamRows() {
		const people = Object.fromEntries(Object.keys(names).map((u) => [u, person(u)]));
		return Object.entries(units)
			.map(([unit, label]) => {
				const [first, ...others] = pools[unit] || [];
				const members = new Set([...others, ...Object.keys(names)]);
				members.delete(first);
				const checks = [...members].map(
					(u) =>
						`<label class="d-block"><input type="checkbox" value="${esc(u)}" ${
							others.includes(u) ? "checked" : ""
						}> ${esc(person(u))}</label>`
				);
				return `<tr data-unit="${unit}"><th scope="row">${esc(label)}</th>
				<td>${pick(
					"primary",
					{ "": empty, ...(first ? { [first]: person(first) } : {}), ...people },
					first || ""
				)}</td>
				<td>${
					first
						? `<details><summary>${t("其他可选", "Alternativas")} (${
								others.length
						  })</summary>
				<div style="max-height:185px;overflow:auto">${checks.join("")}</div></details>`
						: "—"
				}</td></tr>`;
			})
			.join("");
	}
	function render(scroll = 0) {
		const teams = tab === "teams";
		const cols = teams
			? [
					t("采购执行方", "Unidad compradora"),
					t("默认经办人", "Comprador predeterminado"),
					t("其他可选经办人", "Compradores alternativos"),
			  ]
			: [
					tab === "Trade"
						? t("采购方式", "Modalidad de compra")
						: t("采购类别", "Categoría"),
					t("适用地区或需求 BU", "Región o unidad solicitante"),
					t("默认执行方", "Unidad por defecto"),
					t("默认经办人", "Comprador predeterminado"),
					"",
			  ];
		const help = teams
			? t(
					"先选默认经办人，再勾选其他可选人员。取消授权会暂停该人员未下单的任务。",
					"Elige al responsable y después a sus suplentes. Retirar el permiso suspende sus tareas sin orden."
			  )
			: t(
					"优先匹配需求 BU，其次匹配地区，最后使用全部地区的规则。申请人可改选已授权的执行方和经办人。",
					"Se aplica primero la unidad solicitante, luego la región y al final la regla general. El solicitante puede elegir otra unidad y comprador autorizados."
			  );
		panel.html(`<div class="d-flex flex-wrap gap-2">${Object.entries(tabs)
			.map(
				([key, label]) =>
					`<button type="button" data-tab="${key}" aria-pressed="${
						tab === key
					}" class="btn btn-sm ${
						tab === key ? "btn-primary" : "btn-default"
					}">${label}</button>`
			)
			.join("")}</div>
			<p class="text-muted my-3">${help}</p>
			<div class="src-rule-scroll"><table class="table table-bordered table-sm">
			<thead style="position:sticky;top:0;background:var(--fg-color)"><tr>${cols
				.map((label) => `<th ${label ? "" : 'style="width:78px"'}>${label}</th>`)
				.join("")}</tr></thead>
			<tbody>${teams ? teamRows() : ruleRows()}</tbody></table></div>`);
		if (scroll) panel.find(".src-rule-scroll").scrollTop(scroll);
	}
	panel.on("click", "[data-tab]", function () {
		tab = this.dataset.tab;
		render();
	});
	panel.on("click", "[data-add]", function () {
		const category = this.dataset.add,
			base = rules.find((r) => r.category === category);
		rules.push({ category, scope: base ? "" : "*", unit: base?.unit || "" });
		render(this.closest(".src-rule-scroll").scrollTop);
		focusRule(rules.at(-1));
	});
	panel.on("click", "[data-remove]", function () {
		rules.splice(Number(this.closest("tr").dataset.row), 1);
		render(this.closest(".src-rule-scroll").scrollTop);
	});
	panel.on("change", "[data-row] select", function () {
		const row = rules[this.closest("tr").dataset.row];
		row[this.dataset.key] = this.value;
		if (this.dataset.key === "unit") delete row.buyer;
		render(this.closest(".src-rule-scroll").scrollTop);
	});
	panel.on("change", "[data-unit] select, [data-unit] input", function () {
		const tr = this.closest("tr"),
			unit = tr.dataset.unit;
		const primary = tr.querySelector("select").value;
		const [previous, ...alternates] = pools[unit] || [];
		// A change of default must not revoke the former buyer's open tasks.
		if (names[previous]) alternates.unshift(previous);
		const selected =
			this.tagName === "SELECT"
				? alternates
				: [...tr.querySelectorAll("input:checked")].map((el) => el.value);
		const others = selected.filter((u) => u !== primary);
		if (primary) pools[unit] = [primary, ...others];
		else delete pools[unit];
		rules
			.filter((r) => r.unit === unit && !pools[unit]?.includes(r.buyer))
			.forEach((r) => delete r.buyer);
		if (this.tagName === "SELECT") {
			render(tr.closest(".src-rule-scroll").scrollTop);
		} else tr.querySelector("summary").textContent = t("其他可选", "Alternativas") + " (" + others.length + ")";
	});
	render();
}

function agencyFields(ctx, getForm) {
	const units = Object.entries(ctx.agency_units || {});
	if (!units.length || (ctx.buyer && !ctx.companies.includes(ctx.agency_company))) return [];
	const original = new WeakMap();
	const apply = () => {
		const form = getForm();
		if (!form?.fields_dict.lines?.grid) return;
		const key = form.get_value("agency_unit");
		const company = ctx.agency_units[key]?.company;
		const grid = form.fields_dict.lines.grid;
		form.set_df_property("company", "hidden", !!company);
		form.set_df_property("company", "reqd", !company);
		form.set_df_property("agency_info", "hidden", !company);
		grid.update_docfield_property("beneficiary_company", "read_only", !!company || !ctx.buyer);
		grid.update_docfield_property(
			"beneficiary_company",
			"default",
			company || ctx.employee || ""
		);
		for (const row of grid.get_data()) {
			if (company && !original.has(row)) original.set(row, row.beneficiary_company);
			row.beneficiary_company = company || original.get(row) || ctx.employee || "";
			if (!company) original.delete(row);
		}
		grid.refresh();
	};
	return [
		{
			fieldtype: "Select",
			fieldname: "agency_unit",
			label: t("采购方式 / 需求 BU", "Modalidad / Unidad solicitante"),
			options: [
				{ value: "", label: t("自采", "Compra directa") },
				...units.map(([value, u]) => ({
					value,
					label:
						t("集团代采", "Por encargo") +
						" · " +
						esc(ctx.unit_labels?.[value] || value + " · " + u.label) +
						" · " +
						esc(companyLabel(u.company)),
				})),
			],
			onchange: apply,
		},
		{
			fieldtype: "HTML",
			fieldname: "agency_info",
			hidden: 1,
			options: `<div class="src-facts">${businessUnitLabel} · ${esc(
				companyLabel(ctx.agency_company)
			)}
			<span>${t("承办 BU", "Unidad gestora")} · BUCN007 · ${t(
				"采购物流中心",
				"Compras y logística"
			)}</span></div>`,
		},
	];
}

function agencyHeading(a) {
	return `<div class="src-facts"><b>${t("集团代采", "Compra por encargo")}</b>
		<span>${t("需求 BU", "Unidad solicitante")} · ${esc(a.unit)}</span>
		<span>${t("承办 BU", "Unidad gestora")} · BUCN007 · ${t(
		"采购物流中心",
		"Compras y logística"
	)}</span></div>`;
}

function agencyQuote(q, a) {
	if (!q?.v)
		return (
			agencyHeading(a) +
			notice(t("尚未发出内部报价", "No se ha enviado una cotización interna"))
		);
	const labels = {
		Pending: t("待 BU 确认", "Pendiente de la unidad"),
		Confirmed: t("已确认", "Confirmada"),
		Changed: t("已失效", "Sin vigencia"),
		Returned: t("已退回", "Devuelta"),
	};
	const rows = q.lines.map(
		(r) => `<tr><td>${esc(r.item_code)}</td><td>${number(r.qty)} ${esc(r.uom)}</td>
		<td>${number(r.rate)} ${esc(r.currency)}</td><td>${money(
			r.base / 100,
			r.currency
		)}</td><td>${money(r.tax / 100, r.currency)}</td>
		<td>${number(q.rate / 100)}%</td><td>${money(r.fee / 100, r.currency)}</td><td><b>${money(
			r.total / 100,
			r.currency
		)}</b></td></tr>`
	);
	const totals = Object.entries(q.totals)
		.map(
			([cur, r]) => `<div class="src-facts">
		<span>${t("预计垫付本金", "Anticipo estimado")} · ${money((r.base + r.tax) / 100, cur)}</span>
		<span>${t("服务费", "Comisión")} · ${money(r.fee / 100, cur)}</span>
		<b>${t("预计结算合计", "Total estimado")} · ${money(r.total / 100, cur)}</b></div>`
		)
		.join("");
	return (
		agencyHeading(a) +
		`<div class="src-bar"><h3>${t("内部报价", "Cotización interna")} · v${q.v}</h3>
		${badge(labels[q.status], q.status === "Confirmed" ? "green" : "orange")}</div>` +
		table(
			[
				t("物料", "Artículo"),
				t("数量", "Cantidad"),
				t("未税单价", "Precio neto"),
				t("未税货款", "Importe neto"),
				t("预计税额", "Impuesto estimado"),
				t("费率", "Tasa"),
				t("服务费", "Comisión"),
				t("合计", "Total"),
			],
			rows
		) +
		totals +
		(q.reason ? notice(q.reason) : "")
	);
}

function agencyTabs(doc, section, picks) {
	const q = doc.internal_quote,
		ready = doc.actions.includes("submit_selection");
	const send =
		ready &&
		q &&
		button(
			"agency_send",
			q.v ? t("重新报价", "Volver a cotizar") : t("发起内部报价", "Cotizar internamente"),
			{ primary: doc.agency.status !== "Confirmed" }
		);
	const past = (doc.internal_history || [])
		.map(
			(prev) =>
				`<details><summary>v${prev.v} · ${esc(prev.at)}</summary>${agencyQuote(
					prev,
					doc.agency
				)}</details>`
		)
		.join("");
	const status = doc.orders.length
		? 3
		: ready || (q?.v && doc.agency.status !== "Changed")
		? 2
		: 1;
	const titles = [
		t("需求明细", "Solicitud"),
		t("供应商报价", "Cotizaciones de proveedores"),
		t("内部报价", "Cotización interna"),
		t("履约与结算", "Recepción y liquidación"),
	];
	const orders = doc.unit
		? orderLinks(doc)
		: doc.orders
				.map(
					(o) => `<div class="src-bar">${nativeLink("Purchase Order", o.name)}
		<div class="src-actions">${button(
			"agency_link",
			t("墨西哥订单与入库", "Orden y recepción en México"),
			{ key: o.name }
		)}
		${
			doc.agency_finance
				? button("agency_settle", t("核对代采结算", "Conciliar"), { key: o.name })
				: ""
		}</div></div>`
				)
				.join("");
	const blocks = [
		demandPanel(doc) + lineTable({ ...doc, actions: [] }, false, false),
		section,
		(q ? agencyQuote(q, doc.agency) : "") + (send || "") + past + decisionSection(doc, picks),
		orders ||
			notice(
				t("选商审批通过后生成采购订单草稿", "Genera la orden tras aprobar al proveedor")
			),
	];
	return (
		`<div class="src-actions">${titles
			.map((v, i) => button("agency_tab", v, { key: i, primary: i === status }))
			.join("")}</div>` +
		blocks
			.map(
				(html, i) =>
					`<div data-agency-panel="${i}"${i === status ? "" : " hidden"}>${html}</div>`
			)
			.join("")
	);
}

async function agencyReview(desk, name, revision) {
	const data = await groupApi("procurement_agency.view", { name });
	if (revision !== desk.revision) return;
	desk.doc = { ...data, name };
	desk.reviewRoot.innerHTML =
		backLink() +
		`<h2>${esc(data.ref)} · ${esc(companyLabel(data.beneficiary))}</h2>` +
		noteButton(
			"DLP Sourcing Request",
			name,
			"quote",
			t("报价选商", "Cotización y selección")
		) +
		agencyQuote(data.quote, data) +
		(data.can_confirm
			? `<div class="src-actions src-end">
			${button("agency_return", t("退回议价", "Solicitar ajuste"))}
			${button("agency_confirm", t("接受报价", "Aceptar cotización"), { primary: true })}</div>`
			: "");
}

async function agencyAction(desk, target, act, key) {
	if (act === "agency_tab") {
		desk.root
			.querySelectorAll("[data-agency-panel]")
			.forEach((el) => (el.hidden = el.dataset.agencyPanel !== key));
		desk.root.querySelectorAll('[data-act="agency_tab"]').forEach((b) => {
			b.classList.toggle("btn-primary", b === target);
			b.classList.toggle("btn-default", b !== target);
		});
		return;
	}
	const doc = desk.doc,
		name = doc.name;
	target.disabled = true;
	try {
		if (act === "agency_send") return agencySend(desk, doc);
		if (act === "agency_link") return await agencyOrder(name, key);
		if (act === "agency_settle") return await agencyReconcile(name, key);
		const accept = act === "agency_confirm";
		formAction(
			accept
				? t("接受内部报价", "Aceptar cotización interna")
				: t("退回议价", "Solicitar ajuste"),
			accept
				? [{ fieldtype: "HTML", options: agencyQuote(doc.quote, doc) }]
				: [
						{
							fieldtype: "Small Text",
							fieldname: "reason",
							label: t("退回原因", "Motivo"),
							reqd: 1,
						},
				  ],
			accept ? t("确认", "Confirmar") : t("退回", "Devolver"),
			async (v) => {
				await groupApi("procurement_agency.confirm", {
					name,
					version: doc.quote.v,
					accept: Number(accept),
					reason: v?.reason || "",
				});
				await afterDecision(desk);
			},
			"large"
		);
	} finally {
		target.disabled = false;
	}
}

function agencySend(desk, doc) {
	const q = doc.internal_quote,
		byKey = new Map((q.lines || []).map((l) => [l.key, l]));
	const picks = selectedPicks(doc);
	const rows = picks.map(({ line: l, offer: o }, i) => {
		return `<tr><td>${esc(l.item_code)} · ${esc(l.item_name)}${
			l.allocation_key ? `<small>${esc(o.supplier)} · ${quantity(l)}</small>` : ""
		}</td><td>${money(l.qty * o.rate, o.currency)}</td>
			<td><input type="number" class="form-control" min="0" step="0.01" value="${
				(byKey.get(l.allocation_key || l.key)?.tax || 0) / 100
			}"
			aria-label="${esc(l.item_code)}" data-tax="${i}"></td></tr>`;
	});
	const html = table(
		[
			t("物料", "Artículo"),
			t("折后未税货款", "Neto con descuento"),
			t("预计税额", "Impuesto estimado"),
		],
		rows
	);
	const title = t("内部报价", "Cotización interna");
	const form = formAction(
		title,
		[{ fieldtype: "HTML", fieldname: "items", options: html }],
		t("预览报价", "Vista previa"),
		async () => {
			const taxes = {};
			for (const el of form.$wrapper[0].querySelectorAll("[data-tax]")) {
				if (!el.checkValidity() || !el.value)
					frappe.throw(t("请核对预计税额", "Revisa el impuesto estimado"));
				const line = picks[Number(el.dataset.tax)].line;
				taxes[line.allocation_key || line.key] = Math.round(Number(el.value) * 100);
			}
			const args = { name: doc.name, taxes: JSON.stringify(taxes), version: q.v || 0 };
			const quote = await groupApi("procurement_agency.send", { ...args, preview: 1 });
			formAction(
				title,
				[{ fieldtype: "HTML", options: agencyQuote(quote, doc.agency) }],
				t("发送给需求 BU", "Enviar a la unidad"),
				async () => {
					await groupApi("procurement_agency.send", { ...args, expected: quote.check });
					if (desk.doc === doc) await desk.show();
				},
				"extra-large"
			);
		},
		"large"
	);
}

async function agencyOrder(name, order) {
	const data = await groupApi("agency_fulfilment.options", { name, order });
	if (data.linked.length)
		return frappe.msgprint(
			data.linked.map((id) => nativeLink("Purchase Order", id)).join("<br>")
		);
	if (!data.live)
		return frappe.msgprint(
			t("请先提交对外采购订单", "Envía primero la orden de compra externa")
		);
	const choices = Object.keys(data.choices);
	formAction(
		t("墨西哥收货订单", "Orden para recepción en México"),
		choices.length
			? [
					{
						fieldname: "target",
						fieldtype: "Select",
						options: ["", ...choices],
						reqd: 1,
						label: t("核对已有采购订单", "Verifica la orden existente"),
					},
			  ]
			: [
					{
						fieldtype: "HTML",
						options: notice(
							companyLabel(data.company) +
								" · " +
								t(
									"未匹配到整单。请先排除分单或部分关联，仅为货款创建草稿。",
									"Sin coincidencia completa. Descarta órdenes parciales. El borrador solo incluye mercancía."
								)
						),
					},
			  ],
		choices.length ? t("关联订单", "Vincular orden") : t("创建采购订单草稿", "Crear borrador"),
		async (v) => {
			const result = await groupApi("agency_fulfilment.connect", {
				name,
				order,
				modified: data.modified,
				target: v?.target || "",
				revision: data.choices[v?.target] || "",
			});
			await frappe.set_route("Form", "Purchase Order", result.order);
		}
	);
}

async function agencyReconcile(name, order) {
	const preview = await groupApi("agency_settlement.reconcile", { name, order }),
		x = preview.data;
	const amount = (v) => money(v / 100, x.currency);
	const html =
		table(
			[
				t("供应商实付", "Pago al proveedor"),
				t("已还本金", "Reembolsado"),
				t("净验收金额", "Neto recibido"),
				t("服务费", "Comisión"),
			],
			[
				`<tr>${[x.principal, x.repaid, x.base, x.charge]
					.map((v) => "<td>" + amount(v) + "</td>")
					.join("")}</tr>`,
			]
		) +
		table(
			[
				t("物料", "Artículo"),
				t("已入库", "Recibido"),
				t("计费基数", "Base"),
				t("服务费", "Comisión"),
			],
			x.lines.map(
				(l) => `<tr><td>${esc(l.item_code)}</td><td>${esc(l.received)} ${esc(l.uom)}</td>
				<td>${amount(l.accepted)}</td><td>${amount(l.charge)}</td></tr>`
			)
		) +
		(x.internal.length
			? ""
			: notice(
					t(
						"未关联墨西哥订单，暂不计费",
						"Sin orden vinculada en México, no se cobra comisión"
					)
			  )) +
		[
			...new Set(
				[...x.advances, ...x.repayments, ...x.receipts].map((r) =>
					nativeLink(r.type || "Purchase Receipt", r.name || r.receipt)
				)
			),
		].join(" · ");
	if (preview.current)
		return frappe.msgprint(html + notice(t("已核对，无差额", "Sin cambios pendientes")));
	formAction(
		t("核对代采结算", "Conciliar compra por encargo"),
		[{ fieldtype: "HTML", options: html }],
		t("提交财务复核", "Enviar a revisión financiera"),
		async () => {
			await groupApi("agency_settlement.reconcile", { name, order, stamp: preview.stamp });
			frappe.show_alert(
				t("已提交至运营 → 内部交易", "Enviado a Operaciones → Operaciones internas")
			);
		},
		"large"
	);
}
