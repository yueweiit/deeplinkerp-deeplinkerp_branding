(() => {
	"use strict";
	const route = "procurement-subcontract";
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/tracking.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/maquila.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/history.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/application.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_subcontract/distribution.js" %}
	const subcontractActions = {
		maquilaAction,
		hourlyPayment,
		canRequest,
		hasAssignment,
		syncHistoryTab,
		showMaquila,
		tabs,
		initialFilters,
	};
	const title = t("委外加工", "Maquila");
	const columns = {
		company: t("公司", "Empresa"),
		supplier: t("供应商", "Proveedor"),
		purchase_order: t("采购订单", "Orden de compra"),
		odt: "ODT",
		article: t("成品 SKU", "SKU final"),
		batch: t("加工批次", "Lote de maquila"),
		sku: t("工序产出 SKU", "SKU de salida"),
		planned: t("委外数量", "Cantidad"),
		accepted: t("合格", "Aceptadas"),
		rejected: t("不良", "Rechazadas"),
		loss: t("损耗", "Merma"),
		rework: t("在外返工", "En retrabajo"),
		available: t("在外（含返工）", "Con proveedor (incl. retrabajo)"),
		operation: t("工序", "Operación"),
		fee: t("加工费", "Maquila"),
		basis: t("计费依据", "Base de cobro"),
		name: t("委外单", "Orden de maquila"),
	};
	const bases = {
		Accepted: t("按合格数量", "Unidades aceptadas"),
		Processed: t("按加工总数（含不良、损耗）", "Total procesado con rechazos y merma"),
	};
	function makeList(state, data) {
		const keys = ["company", "supplier", "purchase_order", "odt", "article", "batch"];
		const controls = keys
			.map(
				(key) =>
					`<label><span>${esc(
						columns[key]
					)}</span><input class="form-control input-sm" type="search" name="${key}" value="${esc(
						state.filters[key]
					)}"></label>`
			)
			.join("");
		const filters = `<form class="buy-track-filters">${controls}<button class="btn btn-default btn-sm">${t(
			"查询",
			"Buscar"
		)}</button>${button("reset", t("重置", "Restablecer"))}</form>`;
		const actions =
			(data.can.stages
				? button(
						"stages",
						t("从 MES 生成工序 BOM", "Generar BOM desde MES"),
						"",
						data.missing_bom
				  )
				: "") +
			hourlyButton(state) +
			(data.can.purchase && canRequest()
				? button("mq-new", t("新增加工采购", "Nueva solicitud"))
				: "") +
			(!data.missing_bom && data.can.prepare
				? button("prepare", t("安排委外", "Asignar lote"), "", true)
				: "");
		const header =
			heading(t("委外批次", "Lotes de maquila"), actions) +
			(data.missing_bom
				? `<div class="alert alert-warning" role="status">${t(
						"暂无生效的工序 BOM。请按 MES 领料单选择工序，生成并启用后再安排委外。",
						"No hay una BOM de operación activa. Selecciona la operación de la solicitud de MES y activa la BOM antes de asignar el lote."
				  )}</div>`
				: "");
		if (!data.rows.length)
			return (
				header +
				filters +
				empty(t("没有符合条件的委外批次", "No hay lotes con estos filtros."))
			);
		const fields = [
			"name",
			"odt",
			"article",
			"operation",
			"batch",
			"supplier",
			"planned",
			"accepted",
			"rejected",
			"loss",
			"rework",
			"available",
			"fee",
			"company",
			"purchase_order",
		];
		const rows = data.rows.map((r) =>
			fields.map((key) => {
				if (key === "name")
					return link(route, r.name) + (r.docstatus ? "" : " · " + draft);
				if (key === "purchase_order") return link("purchase-order", r.purchase_order);
				if (key === "fee") return money(r.fee, r.currency);
				return typeof r[key] === "number" ? qty(r[key]) : esc(r[key]);
			})
		);
		return (
			header +
			filters +
			table(
				fields.map((k) => columns[k]),
				rows,
				[6, 7, 8, 9, 10, 11, 12]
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
		);
	}
	function settlement(row, can) {
		const document = (ref, target) =>
			link(target, ref.name) + (ref.docstatus ? "" : " · " + draft);
		if (row.returned) return [t("退货", "Devolución"), ""];
		if (row.service)
			return [
				document(row.service, "purchase-receipt"),
				row.invoice
					? document(row.invoice, "purchase-invoice")
					: row.service.docstatus && can.invoice
					? button("invoice", t("建应付", "Crear factura"), row.name)
					: "",
			];
		if (row.billable <= 0) return ["", ""];
		return [
			(can.service && row.billable > 0
				? button("service", t("确认加工费", "Registrar servicio"), row.name)
				: "") +
				(can.return && row.remaining > 0
					? button("return", t("退货", "Devolver"), row.name)
					: ""),
			"",
		];
	}
	function makeDetail({ order: r, stock, receipts, movements, drafts = [], can }) {
		const active = r.docstatus === 1 && !["Closed", "Cancelled", "On Hold"].includes(r.status);
		const actions = [
			button("back", t("返回列表", "Volver")),
			active &&
				can.send &&
				stock.some((i) => i.sent - i.returned < i.required) &&
				button("send", t("发料", "Enviar material")),
			active &&
				can.recall &&
				r.available > r.rework &&
				button("recall", t("退料", "Recuperar material")),
			!drafts.some((d) => !d.is_return) &&
				active &&
				can.receive &&
				r.available > 0 &&
				button("receive", t("委外收货", "Recibir"), "", true),
		]
			.filter(Boolean)
			.join("");
		const facts = [
			[
				columns.name,
				link("subcontracting-order", r.name) + (r.docstatus ? "" : " · " + draft),
			],
			[columns.company, esc(r.company)],
			[columns.supplier, esc(r.supplier)],
			[columns.purchase_order, link("purchase-order", r.purchase_order)],
			["ODT", link("material-request", r.request, r.odt)],
			[columns.article, esc(r.article)],
			[columns.sku, esc(r.sku)],
			[t("工序 BOM", "BOM de operación"), link("bom", r.bom)],
			[t("MES 路线 / BOM", "Ruta / BOM de MES"), esc(r.route)],
			[columns.basis, esc(bases[r.basis])],
			[t("计费数量", "Unidades facturables"), qty(r.billable)],
			[columns.fee, money(r.fee, r.currency)],
			...(r.stock_value == null
				? []
				: [
						[
							t("入库成本（含加工费）", "Costo de entrada con maquila"),
							money(r.stock_value, r.currency),
						],
				  ]),
		];
		const flow = ["planned", "accepted", "rejected", "loss", "rework", "available"];
		const overview =
			`<div class="buy-track-facts">${facts
				.map(([k, v]) => `<div><span>${esc(k)}</span>${v}</div>`)
				.join("")}</div>` +
			table(
				flow.map((k) => columns[k]),
				[flow.map((k) => qty(r[k]))],
				[0, 1, 2, 3, 4, 5]
			);
		const stockList = table(
			[
				t("物料编码", "Material"),
				t("单位", "Unidad"),
				t("计划发料", "Previsto"),
				t("发出", "Enviado"),
				t("退料", "Devuelto"),
				t("消耗", "Consumido"),
				t("在外余额", "Con proveedor"),
			],
			stock.map((i) => [
				esc(i.sku),
				esc(i.uom),
				qty(i.required),
				qty(i.sent),
				qty(i.returned),
				qty(i.used),
				qty(i.outside),
			]),
			[2, 3, 4, 5, 6]
		);
		const docs = movements
			.map((i) =>
				link(
					"stock-entry",
					i.name,
					(i.is_return ? t("退料", "Devolución") : t("发料", "Envío")) +
						" " +
						i.name +
						(i.docstatus ? "" : " · " + draft)
				)
			)
			.join("");
		const open = drafts
			.map((d) =>
				link(
					"subcontracting-receipt",
					d.name,
					(d.is_return
						? t("退货草稿", "Borrador de devolución")
						: t("收货草稿", "Borrador de recepción")) +
						" " +
						d.name
				)
			)
			.join("");
		const rework = receipts.some((i) => i.rework || i.finished);
		const received = receipts.length
			? table(
					[
						t("收货单", "Recepción"),
						columns.accepted,
						columns.rejected,
						columns.loss,
						...(rework
							? [t("新增返工", "A retrabajo"), t("返工收回", "Retrabajadas")]
							: []),
						columns.fee,
						t("加工费验收", "Recepción de servicio"),
						t("采购应付", "Factura"),
					],
					receipts.map((i) => [
						link("subcontracting-receipt", i.name),
						qty(i.qty),
						qty(i.rejected),
						qty(i.loss),
						...(rework ? [qty(i.rework), qty(i.finished)] : []),
						money(i.fee, r.currency),
						...settlement(i, can),
					]),
					rework ? [1, 2, 3, 4, 5, 6] : [1, 2, 3, 4]
			  )
			: empty(t("暂无收货记录", "Aún no hay recepciones."));
		return (
			heading([r.batch, r.operation].join(" · "), actions) +
			overview +
			heading(t("供应商仓", "Almacén del proveedor") + " · " + r.supplier_warehouse) +
			stockList +
			`<div class="buy-track-docs">${docs}</div>` +
			heading(t("收货与结算", "Recepciones y facturas"), open) +
			received
		);
	}
	const field = (key, label, type = "Data", opts = {}) => ({
		fieldname: key,
		label,
		fieldtype: type,
		...opts,
	});
	function requestField(state, onchange) {
		return field(
			"request",
			t("MES 领料单（可搜 ODT）", "Solicitud de MES (buscar por ODT)"),
			"Link",
			{
				options: "Material Request",
				reqd: 1,
				only_select: 1,
				onchange,
				get_query: () => ({
					query: "deeplinkerp_branding.services.procurement_subcontract.production_requests",
					filters: state.filters.company ? { company: state.filters.company } : {},
				}),
			}
		);
	}
	function stageTable(data) {
		const rows = data.lines.map((r) => [
			esc(r.code),
			esc(r.label),
			data.stage.inferred.includes(r.code) ? t("前道部件", "Operación anterior") : "MES",
			qty(r.qty) + " " + esc(r.unit),
			r.state === "ok"
				? qty(Number(r.converted) * Number(data.output)) + " " + esc(r.stock_uom)
				: r.state === "unit"
				? t("缺换算", "Falta conversión") + " · " + esc(r.unit) + " → " + esc(r.stock_uom)
				: r.state === "self"
				? t("与产出相同", "Igual a la salida")
				: t("无可用库存物料", "Artículo de inventario no disponible"),
		]);
		const facts = [
			data.stage.company,
			t("产出", "Salida") + " " + data.sku,
			...(data.issues.length
				? []
				: [t("计料基数", "Lote base") + " " + qty(data.output) + " " + data.parent_unit]),
		];
		const note = data.issues.includes("parent")
			? t("ERP 无可用的产出物料", "Artículo de salida no disponible en ERP") +
			  " · " +
			  esc(data.sku)
			: data.issues.includes("output_unit")
			? t("产出单位无法换算", "Falta la conversión de la unidad de salida") +
			  " · " +
			  esc(data.parent_unit)
			: data.issues.includes("precision")
			? t("用量超出可保存的精度。", "La cantidad excede la precisión admitida.")
			: data.issues.length
			? t(
					"请补齐以下物料或单位换算后再启用。",
					"Completa los artículos o las conversiones antes de activar la BOM."
			  )
			: Number(data.output) > 1
			? t(
					"计料基数用于换算，可按实际件数分批发料。",
					"La base sirve para calcular el consumo. Puedes enviar lotes menores."
			  )
			: "";
		const status = data.bom
			? link("bom", data.bom)
			: !data.can_enable && !data.issues.length
			? t(
					"请有 BOM 提交和物料编辑权限的人员启用。",
					"Se requieren permisos para confirmar la BOM y editar el artículo."
			  )
			: data.can_enable
			? t(
					"仅为此产出 SKU 启用委外。",
					"Solo se habilitará la maquila para este SKU de salida."
			  )
			: "";
		return (
			'<div class="dlp-buy-track">' +
			heading(facts.join(" · "), status) +
			table(
				[
					"SKU",
					t("物料", "Material"),
					t("来源", "Origen"),
					t("每件用量", "Por pieza"),
					t("每批用量", "Por lote"),
				],
				rows,
				[3, 4]
			) +
			(note ? '<div class="text-muted">' + note + "</div>" : "") +
			"</div>"
		);
	}
	function stageDialog(state) {
		let data,
			preview,
			ref,
			version = 0;
		const activate = t("生成并启用", "Generar y activar");
		const newPO = t("新建委外采购订单", "Nueva orden de compra");
		const dialog = new frappe.ui.Dialog({
			title: t("从 MES 生成工序 BOM", "Generar BOM de operación desde MES"),
			size: "large",
			fields: [
				requestField(state, () => load(true)),
				field("article", columns.article, "Autocomplete", {
					options: [],
					reqd: 1,
					onchange: () => load(false),
				}),
				field("step", columns.operation, "Select", {
					options: [],
					reqd: 1,
					onchange: read,
				}),
				field("result", "", "HTML"),
			],
			primary_action_label: activate,
			async primary_action() {
				if (
					!preview ||
					!ref ||
					ref.article !== dialog.get_value("article") ||
					ref.request !== dialog.get_value("request") ||
					data?.steps[dialog.get_value("step")]?.step !== ref.step
				)
					return;
				if (preview.bom) {
					if (!state.data.can.purchase) return;
					const { sku, bom, stage, currency } = preview;
					dialog.hide();
					return frappe.new_doc(
						"Purchase Order",
						{ is_subcontracted: 1, company: stage.company, currency },
						(doc) => {
							// Start the processing fee in factory currency. A supplier price list can be chosen on the order.
							Object.assign(doc, {
								currency,
								conversion_rate: 1,
								buying_price_list: "",
								price_list_currency: currency,
								plc_conversion_rate: 1,
							});
							const row = doc.items?.[0] || frappe.model.add_child(doc, "items");
							Object.assign(row, { fg_item: sku, bom });
						}
					);
				}
				if (!preview.can_enable) return;
				const current = version;
				const saved = await api(
					"enable_stage",
					{ ...ref, preview: preview.preview },
					"POST"
				);
				state.show();
				if (current === version) render({ ...preview, bom: saved.name });
			},
		});
		const result = dialog.fields_dict.result.$wrapper;
		function reset(text = "") {
			preview = null;
			dialog.disable_primary_action();
			result.text(text);
			return ++version;
		}
		function render(next) {
			preview = next;
			result.html(stageTable(preview));
			dialog.get_primary_btn().text(next.bom ? newPO : activate);
			if (next.bom ? state.data.can.purchase : next.can_enable)
				dialog.enable_primary_action();
			else dialog.disable_primary_action();
		}
		async function load(first) {
			const request = dialog.get_value("request");
			const article = first ? "" : dialog.get_value("article");
			if (
				(first && request && data?.request === request) ||
				(!first && !article && !data) ||
				(!first && data && article === data.article && data.request === request)
			)
				return;
			data = null;
			dialog.set_df_property("step", "options", []);
			dialog.set_value("step", "");
			if (first) {
				dialog.fields_dict.article.set_data([]);
				dialog.set_value("article", "");
			}
			const current = reset();
			if (!request || (!first && !article)) return;
			result.text(t("正在读取领料单…", "Consultando solicitud…"));
			let next;
			try {
				next = await api("stage_options", { request, article });
			} finally {
				if (current === version && !next)
					result.text(t("未能读取领料单。", "No se pudo consultar la solicitud."));
			}
			if (version !== current) return;
			data = { ...next, request };
			dialog.fields_dict.article.set_data(data.articles);
			dialog.set_value("article", data.article);
			const opts = data.steps.map((r, i) => ({
				value: String(i),
				label: r.operation + " · " + r.route + " · " + r.step,
			}));
			dialog.set_df_property("step", "options", [{ value: "", label: "" }, ...opts]);
			result.text(
				[
					data.company,
					data.odt,
					qty(data.articles.length) + " SKU",
					opts.length
						? ""
						: t(
								"该 SKU 没有已发布的工艺路线。",
								"Este SKU no tiene una ruta publicada."
						  ),
				]
					.filter(Boolean)
					.join(" · ")
			);
		}
		async function read() {
			if (!data) return;
			const item = data.steps[dialog.get_value("step")];
			const current = reset();
			if (!item) return;
			ref = {
				request: data.request,
				article: data.article,
				source: item.source,
				step: item.step,
			};
			result.text(t("正在读取 MES…", "Consultando MES…"));
			try {
				const next = await api("stage_preview", ref);
				if (current === version) render(next);
			} finally {
				if (current === version && !preview)
					result.text(
						t("无法生成，请检查工序和版本。", "Revisa la operación y la versión.")
					);
			}
		}
		dialog.show();
		reset();
	}
	async function autoLot(purchase_order) {
		const data = await mq("issue.batches", { purchase_order });
		if (data.manual) return lotDialog({ filters: { purchase_order } }, true);
		if (!data.lines.length)
			return frappe.msgprint(
				t(
					"没有可安排的明细，请查看已建批次或核对领料单与销售出库状态。",
					"Sin partidas disponibles. Revisa los lotes, la solicitud de MES y las entregas."
				)
			);
		const rows = data.lines;
		const current = () => rows[Number(dialog.get_value("line"))];
		let generation = 0,
			ready = null;
		const dialog = new frappe.ui.Dialog({
			title: esc(purchase_order + " · " + data.company),
			size: "large",
			fields: [
				field(
					"line",
					t("订单明细 · 型号 · 领料单", "Partida · Modelo · Solicitud"),
					"Select",
					{
						reqd: 1,
						default: "0",
						options: rows.map((o, i) => ({
							value: String(i),
							label: [
								o.odt,
								o.label,
								o.process[lang],
								o.request,
								qty(o.available),
							].join(" · "),
						})),
						onchange() {
							dialog.set_value("qty", current().available);
							refresh();
						},
					}
				),
				field("qty", columns.planned, "Int", {
					default: rows[0].available,
					reqd: 1,
					onchange: () => refresh(),
				}),
				field("batch", columns.batch, "Data", { reqd: 1 }),
				field("basis", columns.basis, "Select", {
					reqd: 1,
					options: [
						{ value: "", label: "" },
						...Object.keys(bases).map((value) => ({ value, label: bases[value] })),
					],
				}),
				field("pick", "", "HTML"),
			],
			primary_action_label: t("创建委外草稿", "Crear borrador"),
			async primary_action(v) {
				const row = current();
				if (!ready || row !== ready.row || Number(v.qty) !== ready.size) return refresh();
				const { detail, step, source, request, article, bom } = row;
				dialog.disable_primary_action();
				try {
					await save(
						"prepare",
						{
							purchase_order,
							detail,
							step,
							source,
							request,
							article,
							bom,
							qty: v.qty,
							warehouse: "",
							basis: v.basis,
							batch: v.batch,
							locations: JSON.stringify(ready.locations),
						},
						dialog
					);
				} catch (err) {
					await refresh();
					throw err;
				}
			},
		});
		async function refresh() {
			const token = ++generation,
				row = current(),
				size = Number(dialog.get_value("qty"));
			const target = dialog.fields_dict.pick.$wrapper;
			ready = null;
			dialog.disable_primary_action();
			if (!(Number.isInteger(size) && size > 0 && size <= row.available))
				return target.text(
					t("可安排数量：", "Cantidad disponible: ") + qty(row.available)
				);
			target.text(t("正在核对库存…", "Consultando existencias…"));
			const items = await mq("issue.preview", {
				purchase_order,
				detail: row.detail,
				qty: size,
			});
			if (token !== generation) return;
			const enough = items.length && items.every((i) => i.enough);
			target.html(
				'<div class="dlp-buy-track">' +
					heading(row.article + " → " + row.sku + " · " + row.bom) +
					table(
						[
							t("物料", "Material"),
							t("发料库位", "Ubicación de salida"),
							t("可用", "Disponible"),
							t("理论用量", "Teórico"),
							t("本次发料", "A enviar"),
							t("单位", "Unidad"),
						],
						items.map((i) => [
							esc(i.code),
							esc(i.warehouse || "—"),
							qty(i.available),
							qty(i.exact),
							'<b class="' +
								(i.enough ? "" : "text-danger") +
								'">' +
								qty(i.posted) +
								"</b>",
							esc(i.unit),
						]),
						[2, 3, 4]
					) +
					(enough
						? ""
						: '<p class="text-danger">' +
						  t(
								"单库位库存不足，请减少数量或先调拨。",
								"Existencias insuficientes en una ubicación. Reduce el lote o transfiere existencias."
						  ) +
						  "</p>") +
					"</div>"
			);
			if (enough) {
				ready = {
					row,
					size,
					locations: Object.fromEntries(items.map((i) => [i.code, i.warehouse])),
				};
				dialog.enable_primary_action();
			}
		}
		dialog.show();
		await refresh();
	}
	function lotDialog(state, manual = false) {
		if (!manual && state.filters.purchase_order) return autoLot(state.filters.purchase_order);
		const base = new frappe.ui.Dialog({
			title: t("安排委外", "Asignar lote"),
			fields: [
				field("purchase_order", columns.purchase_order, "Link", {
					options: "Purchase Order",
					reqd: 1,
					default: state.filters.purchase_order,
					get_query: () => ({
						filters: {
							docstatus: 1,
							is_subcontracted: 1,
							is_old_subcontracting_flow: 0,
							...(state.filters.company ? { company: state.filters.company } : {}),
						},
					}),
				}),
				...(manual ? [requestField(state)] : []),
			],
			primary_action_label: t("读取工序", "Consultar operaciones"),
			async primary_action(values) {
				if (!manual) {
					base.hide();
					return autoLot(values.purchase_order);
				}
				let data = await api("options", values);
				const first = data.lines[0];
				if (
					first?.article &&
					data.article !== first.article &&
					data.articles.includes(first.article)
				)
					data = await api("options", { ...values, article: first.article });
				base.hide();
				assign(values, data);
			},
		});
		base.show();
	}
	function assign(ref, data) {
		if (!data.lines.length)
			return frappe.msgprint(t("该订单已全部安排。", "La orden ya está asignada."));
		const choices = (rows, label) =>
			rows.map((row, i) => ({ value: String(i), label: label(row) }));
		const selection = () => data.lines[Number(dialog.get_value("line"))] || data.lines[0];
		const dialog = new frappe.ui.Dialog({
			title: esc(data.company + " · " + data.odt),
			fields: [
				field("line", columns.sku, "Select", {
					options: choices(data.lines, (r) => r.sku + " · " + qty(r.available)),
					reqd: 1,
					default: "0",
					onchange: () => {
						dialog.set_value("qty", selection().available);
						if (
							selection().article &&
							data.articles.includes(selection().article) &&
							selection().article !== data.article
						)
							dialog.set_value("article", selection().article);
						else setSteps();
					},
				}),
				field("article", columns.article, "Select", {
					options: data.articles,
					default: data.article,
					reqd: 1,
					async onchange() {
						const article = dialog.get_value("article");
						if (article === data.article && !dialog.loadingRoutes) return;
						dialog.loadingRoutes = true;
						dialog.disable_primary_action();
						const next = await api("options", { ...ref, article });
						if (dialog.get_value("article") !== next.article) return;
						data = next;
						setSteps();
					},
				}),
				field("step", columns.operation, "Select", {
					reqd: 1,
					options: [],
					formatter: (value, df) =>
						esc(
							df.options.find((option) => option.value === String(value))?.label ||
								""
						),
				}),
				field("bom", t("工序 BOM", "BOM de operación"), "Link", {
					options: "BOM",
					reqd: 1,
					get_query: () => ({
						filters: {
							company: data.company,
							item: selection().sku,
							is_active: 1,
							docstatus: 1,
						},
					}),
				}),
				field("warehouse", t("发料仓", "Almacén de origen"), "Link", {
					options: "Warehouse",
					reqd: 1,
					get_query: () => ({
						filters: { company: data.company, is_group: 0, disabled: 0 },
					}),
				}),
				field("batch", columns.batch, "Data", { reqd: 1 }),
				field("qty", columns.planned, "Float", {
					reqd: 1,
					default: data.lines[0].available,
				}),
				field("basis", columns.basis, "Select", {
					reqd: 1,
					options: [
						{ value: "", label: "" },
						...Object.keys(bases).map((value) => ({ value, label: bases[value] })),
					],
				}),
			],
			primary_action_label: t("创建委外草稿", "Crear borrador"),
			primary_action(values) {
				const { step, line, ...rest } = values;
				const item = step === "" ? null : data.steps[Number(step)];
				if (dialog.loadingRoutes || !item) return;
				return save(
					"prepare",
					{
						...ref,
						...rest,
						detail: data.lines[Number(line)].name,
						source: item.source,
						step: item.step,
					},
					dialog
				);
			},
		});
		function setSteps() {
			dialog.loadingRoutes = false;
			const opts = choices(
				data.steps,
				(r) => r.operation + " · " + r.route + " · " + r.step
			);
			dialog.set_df_property("step", "options", [{ value: "", label: "" }, ...opts]);
			const row = selection();
			const found = data.steps.findIndex(
				(s) => s.source === row.source && s.step === row.step && s.article === row.article
			);
			dialog.set_value("step", found === -1 ? "" : String(found));
			dialog.set_value("bom", found === -1 ? "" : row.bom);
			for (const key of ["bom", "step"])
				dialog.set_df_property(key, "read_only", row.bom ? 1 : 0);
			const missing = row.bom && found === -1;
			dialog.set_df_property(
				"step",
				"description",
				missing
					? t(
							"订单工序与当前路线不符，请核对成品 SKU 和工序 BOM。",
							"La operación de la orden no coincide con la ruta. Verifica el SKU final y la BOM."
					  )
					: opts.length
					? ""
					: t("该 SKU 没有已发布的工艺路线。", "Este SKU no tiene una ruta publicada.")
			);
			if (opts.length && !missing) dialog.enable_primary_action();
			else dialog.disable_primary_action();
		}
		dialog.show();
		setSteps();
	}
	function receive(order) {
		const dialog = new frappe.ui.Dialog({
			title: esc(t("委外收货", "Recibir maquila") + " · " + order.batch),
			fields: [
				field("accepted", columns.accepted, "Float", {
					reqd: 1,
					description: t("可收数量", "Disponible") + " " + qty(order.available),
				}),
				field("rejected", columns.rejected, "Float", { default: 0 }),
				field("rejected_warehouse", t("不良品仓", "Almacén de rechazos"), "Link", {
					options: "Warehouse",
					depends_on: "eval:doc.rejected>0",
					mandatory_depends_on: "eval:doc.rejected>0",
					get_query: () => ({
						filters: { company: order.company, is_group: 0, disabled: 0 },
					}),
				}),
				field("loss", columns.loss, "Float", { default: 0 }),
				field("rework", t("新增留厂返工", "Nuevas unidades en retrabajo"), "Float", {
					default: 0,
				}),
				...(order.rework
					? [
							field(
								"finished",
								t("本次收货中已返工数量", "De lo recibido, unidades retrabajadas"),
								"Float",
								{
									default: 0,
									description: columns.rework + " " + qty(order.rework),
								}
							),
					  ]
					: []),
				field("fee", columns.fee, "HTML"),
			],
			primary_action_label: t("创建收货草稿", "Crear borrador"),
			primary_action: (values) =>
				save("draft", { order: order.name, action: "receive", ...values }, dialog),
		});
		dialog.show();
		const refresh = () => {
			const n = (k) => Number(dialog.get_value(k) || 0);
			const billable =
				n("accepted") + (order.basis === "Processed" ? n("loss") + n("rejected") : 0);
			dialog.fields_dict.fee.$wrapper.html(
				esc(bases[order.basis]) +
					" · " +
					qty(billable) +
					" × " +
					qty(order.rate) +
					" = <b>" +
					money(billable * order.rate, order.currency) +
					"</b>"
			);
		};
		dialog.$wrapper.on("change", refresh);
		refresh();
	}
	function perform(action, receipt) {
		if (action === "stages") return stageDialog(this);
		if (action === "prepare") return lotDialog(this);
		if (action === "receive") return receive(this.order);
		return save("draft", { order: this.order.name, action, receipt });
	}
	function initialFilters() {
		globalThis.DeepLinkERPCompactList?.create({ pageRoute: route }).dismissAutomaticOnboarding(
			this,
			globalThis
		);
		const params = new URLSearchParams(location.search);
		const options = frappe.route_options || {};
		const history = params.get("view") === "history" || options.view === "history";
		const po = params.get("purchase_order") || options.purchase_order;
		if (history) delete options.view;
		if (po) delete options.purchase_order;
		if (history && canRequest()) {
			this.tab = "history";
			this.filters = {};
		} else if (po) {
			this.tab = "lots";
			this.filters = { purchase_order: po };
		} else return;
		this.start = 0;
	}
})();
