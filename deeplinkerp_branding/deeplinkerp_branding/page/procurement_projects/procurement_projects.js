(() => {
	"use strict";
	frappe.dom.set_style(
		`{% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/procurement_subcontract.css" %}`
	);
	const route = "procurement-projects";
	const subcontractActions = null;
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/tracking.js" %}
	const title = t("设备工程与研发", "Equipos, obras e I+D");
	const kinds = {
		Equipment: t("设备", "Equipo"),
		Mould: t("模具", "Molde"),
		Construction: t("工程", "Obra"),
		License: t("长期许可", "Licencia de largo plazo"),
		Trial: t("研发试模", "Prueba de molde"),
		Sample: t("研发样品", "Muestra"),
		Materials: t("研发材料", "Material de I+D"),
		Testing: t("研发检测", "Pruebas de I+D"),
		External: t("研发外部服务", "Servicio externo de I+D"),
	};
	const decisions = { Expense: t("费用化", "Gasto"), Capitalize: t("资本化", "Capitalización") };
	const steps = {
		custom_equipment_delivery: t("交货", "Entrega"),
		custom_equipment_installation: t("安装", "Instalación"),
		custom_equipment_trial: t("试运行", "Prueba de operación"),
	};
	const key = "custom_project_treatment";
	const fields = {
		company: t("公司", "Empresa"),
		product: t("产品 / SKU", "Producto / SKU"),
		project: t("项目", "Proyecto"),
		kind: t("类型", "Tipo"),
		search: t("订单号 / 供应商", "Orden / Proveedor"),
	};
	const orderTitle = t("采购订单", "Orden de compra"),
		treatment = t("财务处理", "Criterio contable");
	const hold = t("质保金", "Retención"),
		expiry = t("质保到期日", "Vencimiento de garantía");
	const acceptance = t("验收", "Recepción"),
		stage = t("里程碑", "Hito"),
		use = t("关联采购草稿", "Vincular borrador");
	const options = (labels) => Object.entries(labels).map(([value, label]) => ({ value, label }));
	const total = (r) => money(r.grand_total, r.currency);
	const source = (target, r) => link(target, r.name) + (r.docstatus === 0 ? " · " + draft : "");
	const projectButton = (name) => (name ? button("project", name, name) : "");
	function progress(o) {
		if (!o.docstatus) return draft;
		if (o.status === "Completed") return t("已验收并开票", "Recibida y facturada");
		if (["Closed", "Cancelled", "On Hold"].includes(o.status)) return esc(__(o.status));
		if (o.next_step) return steps[o.next_step];
		if (!o[key]) return t("财务确认", "Decisión contable");
		return esc(__(o.status));
	}
	function makeList(state, data) {
		const actions = data.create
			? button("new", t("新建采购订单", "Nueva orden")) + button("assign", use, "", true)
			: "";
		const filters = Object.entries(fields)
			.map(([name, label]) => {
				const value = state.filters[name] || "";
				const input =
					name === "kind"
						? `<select name="kind" class="form-control input-sm"><option value="">${t(
								"全部",
								"Todos"
						  )}</option>${options(kinds)
								.map(
									(o) =>
										`<option value="${o.value}" ${
											o.value === value ? "selected" : ""
										}>${o.label}</option>`
								)
								.join("")}</select>`
						: `<input class="form-control input-sm" name="${name}" type="search" value="${esc(
								value
						  )}">`;
				return `<label><span>${label}</span>${input}</label>`;
			})
			.join("");
		const rows = data.rows.map((o) => [
			link(route, o.name),
			esc(kinds[o.custom_project_purchase]),
			esc(o.company),
			esc(o.custom_project_product),
			projectButton(o.project),
			esc(o.supplier),
			total(o),
			progress(o),
			esc(decisions[o[key]]),
		]);
		const summary = rows.length
			? table(
					[
						orderTitle,
						fields.kind,
						fields.company,
						fields.product,
						fields.project,
						t("供应商", "Proveedor"),
						t("订单金额", "Importe"),
						t("进度", "Estado"),
						treatment,
					],
					rows,
					[6]
			  ) +
			  heading(
					t("当前显示", "Mostrando") +
						" " +
						(state.start + 1) +
						"–" +
						(state.start + rows.length),
					(state.start ? button("prev", t("上一页", "Anterior")) : "") +
						(data.more ? button("next", t("下一页", "Siguiente")) : "")
			  )
			: empty(t("没有符合条件的采购订单", "No se encontraron órdenes."));
		const requests = `<a href="/desk/procurement-project-requests" class="btn btn-default btn-sm">${t(
			"采购需求",
			"Solicitudes de compra"
		)}</a>`;
		return (
			heading(title, requests + actions) +
			`<form class="buy-track-filters">${filters}
			<button class="btn btn-default btn-sm">${t("查询", "Buscar")}</button>${button(
				"reset",
				t("重置", "Restablecer")
			)}</form>` +
			(data.missing_asset_setup
				? `<div class="alert alert-warning" role="status">${t(
						"固定资产资料不完整。请先配置固定资产物料、资产类别、本公司科目和存放位置。费用类采购可正常办理。",
						"Falta configurar activos fijos. Revisa el artículo, la categoría, las cuentas de la empresa y la ubicación. Las compras de gasto siguen disponibles."
				  )}</div>`
				: "") +
			summary +
			ledgerTable(data.ledger)
		);
	}
	function ledgerTable(ledger) {
		if (!ledger) return "";
		const { project, accounts, currency, company } = ledger;
		return (
			heading(
				t("项目总账", "Libro mayor del proyecto") + " · " + company + " · " + project,
				link("project", project)
			) +
			(accounts.length
				? table(
						[
							t("会计科目", "Cuenta"),
							t("借方", "Debe"),
							t("贷方", "Haber"),
							t("借方净额", "Saldo deudor"),
						],
						accounts.map((a) => [
							esc(a.account),
							money(a.debit, currency),
							money(a.credit, currency),
							money(a.debit - a.credit, currency),
						]),
						[1, 2, 3]
				  )
				: empty(t("项目暂无过账", "El proyecto no tiene movimientos.")))
		);
	}
	function makeDetail({ order: o, lines, receipts, invoices, payments, assets, can }) {
		const kind = o.custom_project_purchase;
		const milestones = kind === "Construction";
		const retention = invoices.some((i) => Number(i.custom_warranty_retention) > 0);
		const actions = [
			button("back", t("返回列表", "Volver")),
			globalThis.DeepLinkProcurementProofs?.button("Purchase Order", o.name, true),
			can.step && button("step", steps[o.next_step]),
			can.finance && button("finance", t("财务确认", "Decisión contable")),
			can.accept &&
				lines.some((l) => l.received < l.qty) &&
				button("accept", acceptance, "", true),
			frappe.boot.page_info?.["purchase-payables"] &&
				button("payables", t("采购应付", "Cuentas por pagar")),
		]
			.filter(Boolean)
			.join("");
		const facts = [
			[orderTitle, `<a href="${go("purchase-order", o.name)}">${esc(o.name)}</a>`],
			[fields.company, esc(o.company)],
			[t("供应商", "Proveedor"), esc(o.supplier)],
			[fields.product, esc(o.custom_project_product)],
			[fields.project, projectButton(o.project)],
			[treatment, esc(decisions[o[key]])],
			[t("订单金额", "Importe"), total(o)],
		];
		if (o.advance_open != null)
			facts.push(
				[t("累计预付", "Anticipo total"), money(o.advance_paid, o.advance_currency)],
				[
					t("未抵扣预付", "Anticipo sin aplicar"),
					money(o.advance_open, o.advance_currency),
				]
			);
		if (o.custom_retention_percent)
			facts.push(
				[hold, qty(o.custom_retention_percent) + "%"],
				[expiry, esc(o.custom_retention_expiry)]
			);
		if (["Equipment", "Mould"].includes(kind))
			for (const [k, label] of Object.entries(steps)) facts.push([label, esc(o[k])]);
		let body =
			heading(kinds[kind] + " · " + progress(o), actions) +
			`<div class="buy-track-facts">${facts
				.map(([k, v]) => `<div><span>${k}</span>${v}</div>`)
				.join("")}</div>` +
			table(
				[
					t("编码", "Código"),
					t("名称", "Concepto"),
					t("订购", "Cantidad"),
					t("已验收", "Recibido"),
					t("单位", "Unidad"),
					t("单价", "Precio unitario"),
				],
				lines.map((l) => [
					esc(l.item_code),
					esc(l.item_name),
					qty(l.qty),
					qty(l.received),
					esc(l.uom),
					money(l.rate, o.currency),
				]),
				[2, 3, 5]
			);
		if (receipts.length) {
			const controls = receipts.map((r) => {
				if (r.docstatus !== 1 || r.is_return) return "";
				const bill =
					can.invoice && r.per_billed < 100
						? button("invoice", t("办理应付", "Facturar"), r.name)
						: "";
				const card =
					can.asset &&
					lines.some((l) => l.fixed) &&
					!assets.some((a) => a.purchase_receipt === r.name)
						? button("asset", t("建立资产卡", "Crear activo"), r.name)
						: "";
				return bill + card;
			});
			const active = controls.some(Boolean);
			body +=
				heading(t("验收记录", "Recepciones")) +
				table(
					[
						acceptance,
						...(milestones ? [stage] : []),
						t("日期", "Fecha"),
						t("金额", "Importe"),
						...(active ? [t("操作", "Acciones")] : []),
					],
					receipts.map((r, i) => [
						source("purchase-receipt", r),
						...(milestones ? [esc(r.custom_project_milestone)] : []),
						esc(r.posting_date),
						total(r),
						...(active ? [controls[i]] : []),
					]),
					[milestones ? 3 : 2]
				);
		}
		if (invoices.length)
			body +=
				heading(t("采购应付", "Cuentas por pagar")) +
				table(
					[
						t("应付单", "Factura"),
						t("发票金额", "Importe"),
						...(retention ? [hold, expiry] : []),
						t("未付余额", "Saldo pendiente"),
					],
					invoices.map((i) => [
						source("purchase-invoice", i),
						total(i),
						...(retention
							? [
									money(i.custom_warranty_retention, i.currency),
									esc(i.custom_retention_expiry),
							  ]
							: []),
						i.docstatus
							? money(i.outstanding_amount, i.party_account_currency || i.currency)
							: "",
					]),
					retention ? [1, 2, 4] : [1, 2]
				);
		if (payments.length)
			body +=
				heading(t("付款记录", "Pagos")) +
				`<div class="buy-track-docs">${payments
					.map((p) => source("payment-entry", p))
					.join("")}</div>`;
		if (assets.length)
			body +=
				heading(t("资产卡片", "Activos")) +
				table(
					[
						t("资产编号", "Activo"),
						t("编码", "Código"),
						t("存放位置", "Ubicación"),
						acceptance,
					],
					assets.map((a) => [
						source("asset", a),
						esc(a.item_code),
						esc(a.location),
						link("purchase-receipt", a.purchase_receipt),
					])
				);
		return body;
	}
	function dialog(title, fields, fn) {
		const d = new frappe.ui.Dialog({
			title,
			fields,
			primary_action_label: t("确认", "Confirmar"),
			async primary_action(values) {
				d.disable_primary_action();
				try {
					await fn(values);
					d.hide();
				} finally {
					d.enable_primary_action();
				}
			},
		});
		d.show();
	}
	function perform(action, ref) {
		const o = this.order;
		if (action === "project") {
			this.filters = { company: o?.company || this.filters.company || "", project: ref };
			this.start = 0;
			return o ? frappe.set_route(route) : this.show();
		}
		if (action === "new")
			return frappe.new_doc("Purchase Order", {
				custom_project_purchase: this.filters.kind || "Equipment",
			});
		if (action === "assign")
			return dialog(
				use,
				[
					{
						fieldname: "order",
						fieldtype: "Link",
						options: "Purchase Order",
						label: orderTitle,
						reqd: 1,
						get_query: () => ({ filters: { docstatus: 0 } }),
					},
					{
						fieldname: "kind",
						fieldtype: "Select",
						options: options(kinds),
						label: fields.kind,
						reqd: 1,
					},
					{
						fieldname: "project",
						fieldtype: "Link",
						options: "Project",
						label: fields.project,
					},
					{ fieldname: "product", fieldtype: "Data", label: fields.product },
					{
						fieldname: "percent",
						fieldtype: "Percent",
						label: hold + " (%)",
						depends_on: "eval:doc.kind=='Construction'",
					},
					{
						fieldname: "due",
						fieldtype: "Date",
						label: expiry,
						depends_on: "eval:doc.kind=='Construction' && doc.percent>0",
					},
				],
				(values) => save("assign", values)
			);
		if (action === "payables")
			return frappe.set_route("purchase-payables", { project_order: o.name });
		if (action === "invoice" || action === "asset")
			return save("settle", { receipt: ref, action });
		if (action === "finance" || action === "step") {
			const decision = action === "finance",
				step = decision ? key : o.next_step;
			const label = decision ? treatment : steps[step];
			return dialog(
				label,
				[
					{
						fieldname: "value",
						label,
						reqd: 1,
						...(decision
							? { fieldtype: "Select", options: ["", ...options(decisions)] }
							: { fieldtype: "Date", default: frappe.datetime.get_today() }),
					},
					{
						fieldname: "note",
						fieldtype: "Small Text",
						label: t("说明", "Observaciones"),
						reqd: 1,
					},
				],
				async (values) => {
					await api("confirm", { order: o.name, step, ...values }, "POST");
					await this.show();
				}
			);
		}
		if (action === "accept") {
			const lines = this.data.lines.filter((l) => l.received < l.qty);
			return dialog(
				acceptance,
				[
					{
						fieldname: "line",
						fieldtype: "Select",
						label: t("订单明细", "Partida"),
						reqd: 1,
						options: lines.map((l) => ({
							value: l.name,
							label:
								l.item_code +
								" · " +
								l.item_name +
								" · " +
								qty(l.qty - l.received) +
								" " +
								l.uom,
						})),
					},
					{
						fieldname: "qty",
						fieldtype: "Float",
						label: t("本次验收数量", "Cantidad recibida"),
						reqd: 1,
					},
					...(o.custom_project_purchase === "Construction"
						? [{ fieldname: "milestone", fieldtype: "Data", label: stage, reqd: 1 }]
						: []),
					...(lines.some((l) => l.fixed)
						? [
								{
									fieldname: "location",
									fieldtype: "Link",
									options: "Location",
									label: t("存放位置", "Ubicación"),
									reqd: 1,
								},
						  ]
						: []),
					{
						fieldname: "report",
						fieldtype: "Small Text",
						label: t("验收记录", "Resultado de recepción"),
						reqd: 1,
					},
				],
				(values) => save("accept", { order: o.name, ...values })
			);
		}
	}
})();
