/* global frappe, __ */
(() => {
	const prefix = "deeplinkerp_branding.services.logistics";
	const escape = (s) => frappe.utils.escape_html(String(s ?? ""));
	const text = (s) => escape(__(s));
	const message = (method, args = {}, type = "POST") =>
		frappe
			.call({ method: prefix + method, args, type, freeze: type === "POST" })
			.then((r) => r.message);
	const ref = (frm) => ({ name: frm.doc.name, modified: frm.doc.modified });
	const saved = (frm) => !frm.is_new() && !frm.is_dirty();
	const link = (v, dt) =>
		`<a href="/desk/${frappe.router.slug(dt)}/${encodeURIComponent(
			v
		)}" target="_blank" rel="noopener">${escape(v)}</a>`;
	function chooseOrder(frm) {
		if (!frm.doc.company) return frappe.msgprint(__("请先选择收货公司"));
		frappe.prompt(
			[
				{
					fieldname: "purchase_order",
					fieldtype: "Link",
					options: "Purchase Order",
					reqd: 1,
					label: __("采购订单"),
					get_query: () => ({ filters: { company: frm.doc.company, docstatus: 1 } }),
				},
			],
			async (args) => {
				const order = await message("_orders.available", args, "GET");
				const rows = order.items.filter(
					(r) => !frm.doc.cargo.some((x) => x.po_line === r.po_line)
				);
				if (!rows.length) return frappe.msgprint(__("没有可安排的数量"));
				const d = new frappe.ui.Dialog({
					title: __("选择订单明细"),
					size: "large",
					fields: [
						{
							fieldname: "rows",
							fieldtype: "Table",
							cannot_add_rows: 1,
							cannot_delete_rows: 1,
							in_place_edit: true,
							data: rows.map((r) => ({ ...r, available: r.qty })),
							fields: [
								{
									fieldtype: "Data",
									fieldname: "item_code",
									label: __("物料编码"),
									read_only: 1,
									in_list_view: 1,
								},
								{
									fieldtype: "Data",
									fieldname: "description",
									label: __("货物描述"),
									read_only: 1,
									in_list_view: 1,
								},
								{
									fieldtype: "Float",
									fieldname: "available",
									label: __("可安排数量"),
									read_only: 1,
									in_list_view: 1,
								},
								{
									fieldtype: "Float",
									fieldname: "qty",
									label: __("实发数量"),
									in_list_view: 1,
								},
								{
									fieldtype: "Data",
									fieldname: "uom",
									label: __("发货单位"),
									read_only: 1,
									in_list_view: 1,
								},
							],
						},
					],
					primary_action_label: __("加入本票"),
					primary_action: () => {
						const selected = d.fields_dict.rows.grid.get_selected_children();
						if (
							!selected.length ||
							selected.some((r) => !r.qty || r.qty < 0 || r.qty > r.available)
						)
							return frappe.msgprint(__("请勾选明细并核对可安排数量"));
						for (const row of selected) {
							const item = rows.find((r) => r.po_line === row.po_line);
							frm.add_child("cargo", { ...item, qty: row.qty });
						}
						frm.refresh_field("cargo");
						frm.dirty();
						d.hide();
					},
				});
				d.show();
			},
			__("添加采购订单")
		);
	}
	async function reconcile(frm) {
		if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
		const doc = frm.doc;
		const result = await message("_procurement.preview", { name: doc.name }, "GET");
		const d = new frappe.ui.Dialog({
			title: __("核对采购申请与本票货物"),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "review" }],
		});
		const root = d.fields_dict.review.$wrapper;
		for (const r of result.requests) {
			const row = $("<p>").appendTo(root);
			row.append($("<strong>").text(r.number + "　"));
			for (const po of r.orders)
				row.append(link(po.name, "Purchase Order") + " · " + text(po.status) + "　");
			if (r.reason) row.append($("<span>").text(r.reason));
			const notes = [];
			for (const item of r.materials?.create || [])
				notes.push(
					[
						r.start ? __("按原编码补建物料") : __("已按原编码补建物料"),
						item.code,
						item.name,
						item.spec,
						item.unit,
						item.group,
					].join(" · ")
				);
			for (const kit of r.materials?.kits || [])
				notes.push(
					kit.qty +
						" " +
						__("套") +
						" · " +
						kit.parts
							.map((p) => p.code + " (" + p.part + ") × " + p.qty + " " + p.unit)
							.join(" + ")
				);
			const reasons = {
				missing: __("未匹配到物料编码"),
				model: __("型号待核对"),
				unit: __("单位不一致"),
			};
			for (const part of r.materials?.pending || [])
				notes.push(
					[reasons[part.reason], part.code, part.name, part.model]
						.filter(Boolean)
						.join(" · ")
				);
			if (r.line_count) notes.push(__("原申请行数") + " " + r.line_count);
			for (const note of notes) root.append($("<div>").text(note));
			if (r.request)
				$("<a>")
					.text(__("打开采购需求"))
					.attr("href", "/desk/procurement-sourcing/" + encodeURIComponent(r.request))
					.appendTo(row);
			if (r.start) {
				$('<button class="btn btn-default btn-xs">')
					.text(__("送采购需求审批"))
					.appendTo(row)
					.on("click", () =>
						frappe.confirm(
							[
								...notes.map(escape),
								text("将整张原申请送采购需求审批，选商审批通过后再生成订单。"),
							].join("<br>"),
							async () => {
								const response = await frappe.call({
									method: "deeplinkerp_branding.services.procurement_sourcing_handoff.continue_purchase",
									args: {
										name: r.start,
										source_version: r.version,
										shipment: doc.name,
										material_version: r.materials?.version || "",
									},
									type: "POST",
									freeze: true,
								});
								d.hide();
								frappe.set_route("procurement-sourcing", response.message.name);
							}
						)
					);
			}
		}
		if (!result.requests.length)
			root.append($("<p>").text(__("未找到同公司申请，请核对采购主体、原审批或访问权限")));
		if (result.comparing_request && result.requests.length)
			root.append($("<p>").text(__("尚无可发货订单，先按采购申请核对编码、数量和单位")));
		for (const r of result.rows)
			root.append(
				$("<div>").text(
					[r.purchase_order, r.item_code, r.qty, r.uom, r.weight && r.weight + " kg"]
						.filter(Boolean)
						.join(" · ")
				)
			);
		for (const r of result.problems) {
			const label = result.comparing_request ? __("申请数量") : __("订单可安排数量");
			const expected = r.expected_uom && [label, r.expected_qty, r.expected_uom].join(" ");
			root.append(
				$('<div class="text-warning">').text(
					[r.item, r.qty, r.unit, expected, r.reason].filter(Boolean).join(" · ")
				)
			);
		}
		if (result.version && frm.perm[0].write)
			d.set_primary_action(__("按本票数量带入"), async () => {
				if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
				await message("_procurement.apply", { ...ref(frm), version: result.version });
				d.hide();
				await frm.reload_doc();
			});
		d.show();
	}
	function process(frm) {
		const doc = frm.doc;
		const run = async (action, data = {}) => {
			if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
			await message(".transition", { ...ref(frm), action, ...data });
			await frm.reload_doc();
		};
		const act = (label, action, reason = false) =>
			frm.add_custom_button(__(label), () =>
				reason
					? frappe.prompt(
							[
								{
									fieldname: "reason",
									fieldtype: "Small Text",
									label: __("原因"),
									reqd: 1,
								},
							],
							(data) => run(action, data),
							__(label)
					  )
					: frappe.confirm(__(label) + " · " + escape(doc.name) + "?", () => run(action))
			);
		if (doc.stage === "草稿") {
			act(doc.oa_batch ? "核实钉钉审批" : "提交发货审批", "request");
			if (!doc.oa_batch)
				frm.add_custom_button(__("关联钉钉物流"), () =>
					frappe.prompt(
						[
							{
								fieldname: "batch",
								fieldtype: "Link",
								options: "Overseas Cost Batch",
								label: __("钉钉物流批次"),
								get_query: () => ({ filters: { source_type: "oa_logistics" } }),
								reqd: 1,
							},
							{
								fieldname: "split_reason",
								fieldtype: "Small Text",
								label: __("同一审批拆票时填写原因"),
							},
						],
						async (data) => {
							if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
							await message(".from_oa", {
								...ref(frm),
								company: doc.company,
								...data,
							});
							frm.reload_doc();
						}
					)
				);
		}
		if (
			doc.stage === "待审批" &&
			(doc.approvers || "").split("\n").includes(frappe.session.user)
		) {
			act("通过发货", "approve");
			act("驳回", "reject", true);
		}
		if (["待审批", "待发货"].includes(doc.stage) && doc.owner === frappe.session.user)
			act("撤回", "withdraw");
		if (["草稿", "待审批", "待发货"].includes(doc.stage)) act("作废", "void", true);
		const route = ["待发货", "运输中", "已到港", "清关中", "派送中", "已到厂"];
		const idx = route.indexOf(doc.stage);
		if (idx >= 0)
			for (const stage of route.slice(idx + 1, idx === 0 ? 2 : undefined)) {
				frm.add_custom_button(
					__(stage),
					() => {
						if (stage === "清关中") return run(stage);
						frappe.prompt(
							[
								{
									fieldname: "date",
									fieldtype: "Date",
									label: __("实际日期"),
									reqd: 1,
									default: frappe.datetime.get_today(),
								},
							],
							(d) => run(stage, d),
							__(stage)
						);
					},
					__("更新运输进度")
				);
			}
	}
	async function receive(frm, rows) {
		if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
		const key = crypto.randomUUID();
		const d = new frappe.ui.Dialog({
			title: __("本次收货"),
			size: "extra-large",
			fields: [
				{
					fieldname: "items",
					fieldtype: "Table",
					cannot_add_rows: 1,
					cannot_delete_rows: 1,
					in_place_edit: true,
					data: rows,
					fields: [
						{
							fieldname: "label",
							fieldtype: "Data",
							label: __("货物描述"),
							read_only: 1,
							in_list_view: 1,
							columns: 3,
						},
						{
							fieldname: "method",
							fieldtype: "Data",
							label: __("收货方式"),
							read_only: 1,
							in_list_view: 1,
							columns: 2,
						},
						{
							fieldname: "qty",
							fieldtype: "Float",
							label: __("实收数量"),
							in_list_view: 1,
							columns: 2,
						},
						{
							fieldname: "warehouse",
							fieldtype: "Link",
							options: "Warehouse",
							label: __("仓库"),
							in_list_view: 1,
							columns: 3,
							get_query: () => ({
								filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
							}),
						},
					],
				},
				{ fieldname: "note", fieldtype: "Small Text", label: __("签收说明") },
			],
			primary_action_label: __("核对收货"),
			primary_action: async (values) => {
				const selected = d.fields_dict.items.grid.get_selected_children();
				if (
					!selected.length ||
					selected.some((r) => !r.qty || r.qty < 0 || (r.requires_wh && !r.warehouse))
				)
					return frappe.msgprint(__("请选择明细，入库行需填仓库"));
				const entries = selected.map((r) => ({
					line: r.line,
					qty: r.qty,
					warehouse: r.warehouse,
				}));
				const args = {
					...ref(frm),
					entries: JSON.stringify(entries),
					request_id: key,
					note: values.note || "",
				};
				const preview = await message("_receiving.receive", { ...args, preview: 1 });
				const details = preview.groups.map((g) =>
					[
						g.supplier,
						g.receipt && __("复用入库草稿") + " " + g.receipt,
						...g.items.map((i) => {
							const qty = (i.before == null ? "" : i.before + " → ") + i.qty;
							const wh =
								i.previous_warehouse && i.previous_warehouse !== i.warehouse
									? i.previous_warehouse + " → " + (i.warehouse || "—")
									: i.warehouse;
							return [i.item + " × " + qty, wh].filter(Boolean).join(" · ");
						}),
					]
						.filter(Boolean)
						.map(escape)
						.join(" · ")
				);
				for (const r of selected.filter((s) => !s.purchase))
					details.push(
						escape(r.label) + " × " + escape(r.qty) + " · " + escape(r.method)
					);
				if (preview.groups.some((g) => g.receipt && g.items.some((i) => i.qty < i.before)))
					details.push(text("未收数量保留在订单上，数量为零的行将移出本次草稿。"));
				frappe.confirm(
					details.join("<br>") +
						"<hr>" +
						text("签收立即生效，库存单据保存为草稿，提交后增加库存。"),
					async () => {
						const res = await message("_receiving.receive", {
							...args,
							preview: 0,
							draft_versions: JSON.stringify(preview.draft_versions),
						});
						d.hide();
						await frm.reload_doc();
						if (res.documents.length)
							frappe.show_alert({
								message: __("入库草稿已保存，请打开原单核实提交"),
								indicator: "blue",
							});
					}
				);
			},
		});
		d.show();
	}
	function renderProgress(frm, status) {
		const pending = [];
		const doc = frm.doc;
		const area = frm.fields_dict.receiving.$wrapper;
		let html =
			'<div class="table-responsive"><table class="table table-bordered"><thead><tr>' +
			["货物描述", "收货方式", "实发数量", "实收数量", "已退回数量", "草稿", "剩余待收"]
				.map((k) => "<th>" + text(k) + "</th>")
				.join("") +
			"</tr></thead><tbody>";
		for (const r of doc.cargo) {
			const s = status.rows[r.name];
			if (!s) continue;
			const label = r.item_code || r.description;
			html +=
				"<tr>" +
				[
					label,
					__(r.receive_mode || "待核对"),
					r.qty,
					s.received,
					s.returned,
					s.draft,
					s.remaining,
				]
					.map((k) => "<td>" + escape(k) + "</td>")
					.join("") +
				"</tr>";
			if (
				s.remaining > 0 &&
				(r.receive_mode !== "直接签收" || r.receiver === frappe.session.user)
			)
				pending.push({
					label,
					method: __(r.receive_mode),
					line: r.name,
					qty: s.remaining,
					purchase: !!r.purchase_order,
					requires_wh: r.receive_mode !== "直接签收",
				});
		}
		html += "</tbody></table></div>";
		for (const row of doc.receipts || []) {
			if (row.reference) html += link(row.reference, row.ref_type) + " &nbsp; ";
			else if (!row.reversed_by && row.receiver === frappe.session.user)
				html += `<button data-correct="${escape(
					row.name
				)}" class="btn btn-default btn-xs">${text("更正签收")} · ${escape(
					row.description
				)} × ${escape(row.qty)}</button> `;
		}
		area.html(html);
		area.find("[data-correct]").on("click", (e) =>
			frappe.prompt(
				[{ fieldname: "reason", fieldtype: "Small Text", reqd: 1, label: __("原因") }],
				async (v) => {
					await message("_receiving.correct_signature", {
						...ref(frm),
						receipt: e.currentTarget.dataset.correct,
						...v,
					});
					frm.reload_doc();
				}
			)
		);
		if (doc.stage !== "已到厂" || !pending.length || !frm.perm[0].write) return;
		frm.add_custom_button(__("本次收货"), () => receive(frm, pending));
		if (pending.some((r) => r.purchase) && frappe.model.can_read("Purchase Receipt")) {
			frm.add_custom_button(__("关联已有采购入库"), () =>
				frappe.prompt(
					[
						{
							fieldname: "receipt",
							fieldtype: "Link",
							options: "Purchase Receipt",
							label: __("采购入库单"),
							reqd: 1,
							get_query: () => ({
								filters: {
									company: doc.company,
									docstatus: ["<", 2],
									is_return: 0,
								},
							}),
						},
					],
					async (v) => {
						if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
						const args = { ...ref(frm), receipt: v.receipt };
						const res = await message("_receiving.adopt", args);
						if (res.reused) return frm.reload_doc();
						const list = res.items
							.map((r) =>
								[r.order, r.item, r.qty, r.uom, r.warehouse]
									.map(escape)
									.join(" · ")
							)
							.join("<br>");
						frappe.confirm(
							escape(v.receipt) +
								" · " +
								text(res.submitted ? "已提交" : "草稿") +
								"<br>" +
								list,
							async () => {
								await message("_receiving.adopt", {
									...args,
									preview: 0,
									receipt_modified: res.receipt_modified,
								});
								await frm.reload_doc();
							}
						);
					},
					__("关联已有采购入库")
				)
			);
		}
	}
	async function renderCosts(frm, status) {
		const area = frm.fields_dict.cost_panel.$wrapper;
		if (!status.cost) return area.text(__("无核算权限"));
		const doc = frm.doc;
		const connect = async (batch = "") => {
			if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
			await message("_costs.connect", { ...ref(frm), batch });
			await frm.reload_doc();
		};
		function editor(batch, title) {
			const button = $('<button class="btn btn-default btn-sm ml-2" type="button"></button>')
				.text(__(title))
				.appendTo(area);
			const host = $('<div class="dlp-shipment-cost" hidden></div>').appendTo(area)[0];
			button.attr("aria-expanded", "false");
			frm.closeShipmentCost = () => {
				window.DeepLinkLogistics.pauseCost(host);
				host.hidden = true;
				button.text(__(title)).attr("aria-expanded", "false");
			};
			button.on("click", () => {
				if (!host.hidden) return frm.closeShipmentCost();
				host.hidden = false;
				if (!window.DeepLinkLogistics.mount(host, "cost", batch)) {
					host.hidden = true;
					return;
				}
				button.text(__("收起")).attr("aria-expanded", "true");
			});
		}
		if (!doc.cost_batch) {
			$('<button class="btn btn-default btn-sm"></button>')
				.text(__("关联原成本批次"))
				.appendTo(area)
				.on("click", () =>
					frappe.prompt(
						[
							{
								fieldtype: "Link",
								fieldname: "batch",
								options: "Overseas Cost Batch",
								reqd: 1,
								default: doc.oa_batch || "",
								label: __("成本批次"),
							},
						],
						(v) => connect(v.batch)
					)
				);
			if (!doc.archive && !["草稿", "待发货", "待审批", "已作废"].includes(doc.stage))
				$('<button class="btn btn-primary btn-sm ml-2"></button>')
					.text(__("创建成本草稿"))
					.appendTo(area)
					.on("click", () =>
						frappe.confirm(text("将本票发货明细带入海外成本核算？"), () => connect())
					);
			if (doc.oa_batch) editor(doc.oa_batch, "查看原成本批次");
			return;
		}
		const info = await message("_costs.summary", { name: doc.name }, "GET");
		if (doc.name !== frm.doc.name) return;
		area.html(`<p class="text-muted">${[
			info.number,
			info.version,
			info.status,
			info.confirmation,
			info.writeback,
		]
			.filter(Boolean)
			.map(escape)
			.join(" · ")}</p>
			<button class="btn btn-default btn-sm" data-trial>${text("预览本票分摊")}</button>
			<div data-summary class="mt-3"></div>`);
		editor(info.name, "资料、费用与核算");
		area.find("[data-trial]").on("click", async () => {
			const result = await message("_costs.summary", { name: doc.name, trial: 1 }, "GET");
			const wrap = area.find("[data-summary]").empty();
			if (!result.summary) return wrap.text(result.message || __("待核对"));
			const money = (x) =>
				x == null
					? "–"
					: Number(x).toLocaleString(
							frappe.boot.lang?.startsWith("es") ? "es-MX" : "zh-CN",
							{
								minimumFractionDigits: 2,
								maximumFractionDigits: 6,
							}
					  );
			const table = (head, rows) =>
				'<div class="table-responsive"><table class="table table-bordered"><thead><tr>' +
				head.map((k) => "<th>" + text(k) + "</th>").join("") +
				"</tr></thead><tbody>" +
				rows
					.map(
						(r) =>
							"<tr>" + r.map((c) => "<td>" + escape(c) + "</td>").join("") + "</tr>"
					)
					.join("") +
				"</tbody></table></div>";
			wrap.html(
				table(
					["货物描述", "本票货值", "分摊费用", "直接费用", "综合成本 (CNY)"],
					result.items.map((row) => [
						row.material_code || row.product_name,
						row.shipment_origin?.sample && !row.shipment_origin.order
							? "–"
							: money(row.goods_value_rmb),
						money(row.allocated_fees_rmb),
						money(row.direct_fees_rmb),
						money(row.total_cost_rmb),
					])
				)
			);
			const sampleRows = result.included_fees.flatMap((f) =>
				Object.values(f.sample_allocations || {}).map((s) => [
					f.fee_key,
					__(s.type === "department" ? "承担部门" : "费用项目"),
					s.name,
					s.kg,
					money(s.amount),
				])
			);
			if (sampleRows.length)
				wrap.append(
					table(
						["费用", "费用归属", "名称", "实发毛重 (kg)", "样品运费 (CNY)"],
						sampleRows
					)
				);
			wrap.append(
				$("<strong>").text(
					__("综合成本 (CNY)") + " · " + money(result.summary.total_cost_rmb)
				)
			);
			if (result.fx?.is_estimated)
				wrap.prepend(
					$("<p class='text-warning'>").text(
						[
							__("暂估汇率"),
							result.fx.date_source_label,
							result.fx.calculation_date,
							result.fx.date_warning,
						]
							.filter(Boolean)
							.join(" · ")
					)
				);
			for (const i of result.incomplete_reasons || [])
				wrap.append($('<div class="text-warning">').text(i.message || i.reason_code));
		});
	}
	frappe.ui.form.on("DLP Shipment", {
		setup(frm) {
			frm.set_query("project", "cargo", () => ({ filters: { company: frm.doc.company } }));
			frm.set_query("department", "cargo", () => ({
				filters: { company: frm.doc.company, is_group: 0 },
			}));
		},
		on_hide(frm) {
			frm.closeShipmentCost?.();
		},
		async refresh(frm) {
			frm.closeShipmentCost?.();
			frm.closeShipmentCost = null;
			frm.fields_dict.cost_panel.$wrapper.empty();
			const doc = frm.doc,
				locked = !!(doc.archive || doc.stage === "已作废");
			const draft = (!doc.stage || doc.stage === "草稿") && !locked;
			frm.add_custom_button(__("全部物流"), () => frappe.set_route("logistics"));
			frm.toggle_enable(
				["mode", "gross_kg", "origin", "destination", "ddp_terms", "cargo"],
				draft
			);
			frm.toggle_enable("company", frm.is_new());
			if (locked) frm.disable_save();
			frm.fields_dict.order_tools.$wrapper.empty();
			if (draft && frm.perm[0].write) {
				frm.add_custom_button(__("添加采购订单"), () => chooseOrder(frm));
				$('<button type="button" class="btn btn-default btn-sm">')
					.text(__("添加采购订单"))
					.appendTo(frm.fields_dict.order_tools.$wrapper)
					.on("click", () => chooseOrder(frm));
			}
			if (frm.is_new()) return;
			if (!locked && frm.perm[0].write) process(frm);
			const status = await message(".status", { name: doc.name }, "GET");
			if (frm.doc.name !== doc.name) return;
			if (status.approval)
				frm.dashboard.set_headline_alert(text("钉钉审批") + " · " + text(status.approval));
			if (doc.oa_batch && !locked && status.nodes) {
				if (status.can_reconcile)
					frm.add_custom_button(__("核对关联采购"), () => reconcile(frm));
				if (status.can_sync)
					frm.add_custom_button(__("同步本地审批状态"), async () => {
						if (!saved(frm)) return frappe.msgprint(__("请先保存物流单"));
						await message("_procurement.refresh", { name: doc.name });
						await frm.reload_doc();
					});
				const x = status.nodes;
				const state =
					{ RUNNING: __("进行中"), COMPLETED: __("已完成") }[x.status] || x.status;
				frm.dashboard.add_comment(
					[
						text("钉钉") + " · " + escape(state),
						text("仓库确认") + " · " + escape(x.warehouse || "—"),
						text("入库审核") + " · " + escape(x.review || "—"),
						text("ERP 入库以已提交凭证为准"),
					].join("　"),
					x.invalid ? "red" : "blue",
					true
				);
			}
			if (status.incomplete?.length) {
				const rows = doc.cargo.filter((r) => status.incomplete.includes(r.name));
				frm.dashboard.add_comment(
					text("请补全毛重及费用归属") + " · " + rows.map((r) => r.idx).join(", "),
					"orange",
					true
				);
				if (
					!draft &&
					!locked &&
					frm.perm[0].write &&
					!["待审批", "待发货"].includes(doc.stage)
				) {
					for (const r of rows) {
						const fields = [];
						if (!r.weight)
							fields.push({
								fieldtype: "Float",
								fieldname: "weight",
								label: __("实发毛重 (kg)"),
								reqd: 1,
							});
						if (r.kind === "样品" && !r.project && !r.department) {
							fields.push(
								{
									fieldtype: "Link",
									fieldname: "project",
									options: "Project",
									label: __("费用项目"),
									get_query: () => ({ filters: { company: doc.company } }),
								},
								{
									fieldtype: "Link",
									fieldname: "department",
									options: "Department",
									label: __("承担部门"),
									get_query: () => ({
										filters: { company: doc.company, is_group: 0 },
									}),
								}
							);
						}
						frm.add_custom_button(
							"#" + r.idx + " · " + escape(r.item_code || r.description),
							() =>
								frappe.prompt(
									fields,
									async (v) => {
										if (!saved(frm))
											return frappe.msgprint(__("请先保存物流单"));
										await message(".complete_cost_data", {
											...ref(frm),
											line: r.name,
											...v,
										});
										await frm.reload_doc();
									},
									__("请补全毛重及费用归属")
								),
							__("待补毛重或归属")
						);
					}
				}
			}
			renderProgress(frm, status);
			await renderCosts(frm, status);
		},
	});
	frappe.ui.form.on("DLP Shipment Line", {
		kind(frm, dt, dn) {
			const row = locals[dt][dn];
			if (row.kind === "样品" && !row.purchase_order)
				frappe.model.set_value(dt, dn, "receive_mode", "直接签收");
		},
	});
})();
