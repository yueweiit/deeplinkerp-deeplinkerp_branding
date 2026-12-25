(function (root) {
	"use strict";
	const prefix = "deeplinkerp_branding.services.material_request_workspace.";
	const categories = Object.assign(Object.create(null), {
		consumable: "消耗品",
		raw_material: "原料申请",
		semi_finished: "半成品申请",
		unclassified: "未分类",
		consumable_replenishment: "通用补料",
	});
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
		);
	const t = (text, context) => (root.__ || ((x) => x))(text, null, context);
	const lang = () => String(root.frappe?.boot?.lang || root.frappe?.lang || "zh").toLowerCase();
	const spanish = () => lang().startsWith("es");
	const number = (value) =>
		value == null || value === "" || !Number.isFinite(Number(value))
			? "—"
			: Number(value).toLocaleString(
					spanish() ? "es-MX" : lang().startsWith("zh") ? "zh-CN" : "en-US",
					{ maximumFractionDigits: Math.abs(Number(value)) < 0.01 ? 8 : 2 }
			  );
	const date = (value) => (value ? root.frappe?.datetime?.str_to_user?.(value) || value : "—");
	const category = (value) => t(categories[value] || value || "—");
	const call = async (method, args) =>
		(await root.frappe.call({ method: prefix + method, args })).message;
	function localized(pair) {
		if (!pair) return "—";
		return (spanish() ? pair[1] || t(pair[0] || "") : pair[0] || pair[1]) || "—";
	}
	function unit(value) {
		if (!value) return "—";
		const split = value.match(/^([^：:]+)[：:]\s*([^：:]+)$/u);
		return split ? (spanish() ? split[2] : split[1]).trim() : t(value);
	}
	function itemName(value) {
		if (!value) return "—";
		const split = value.match(/^(.+?[\u3400-\u9fff）)])\s+([A-Za-zÁÉÍÓÚÑáéíóúñ].*)$/u);
		return split ? localized([split[1], split[2]]) : t(value);
	}
	const stages = (source) =>
		source?.stages?.length ? [...new Set(source.stages.map(localized))].join(" / ") : "—";
	function linkState(doc, projection) {
		if (projection?.source?.kind === "general") return t("通用补料");
		if (projection?.source?.kind === "production") return t("已关联");
		if (projection?.unavailable) return t("MES 暂不可用");
		return doc.custom_odt || doc.custom_material_request_no ? t("未匹配到 MES 生产订单") : "—";
	}
	function requestTitle(doc, data = {}, allowed) {
		const read = (key) => (!allowed || allowed.has(key)) && doc[key];
		const categoryKey = read("custom_mes_issue_category");
		const kind = data.request_kind;
		const ref = read("custom_material_request_no");
		const source = data.source;
		if (
			kind === "consumable" ||
			(!kind && (categoryKey === "consumable" || categoryKey === "consumable_replenishment"))
		) {
			return [
				t("消耗品补料"),
				read("custom_picking_request_no") ||
					(ref && ref !== doc.name ? ref : data.lines?.[0]?.item_code),
			]
				.filter(Boolean)
				.join(" · ");
		}
		const odt = source?.odt || source?.order_no || read("custom_odt");
		const type = t(
			categories[categoryKey] || read("material_request_type") || "Material Request"
		);
		return odt && odt !== doc.name
			? [odt, type].join(" · ")
			: ref && ref !== doc.name
			? ref
			: type;
	}
	const mesStatuses = {
		submitted: "已提交",
		issued: "已发料",
		partial: "部分已发料",
		partially_issued: "部分已发料",
		approved: "已批准",
		draft: "草稿",
		pending: "待处理",
		cancelled: "已取消",
	};
	const formUrl = (name) => "/desk/material-request/" + encodeURIComponent(name);
	const formLink = (name, text, label) =>
		`<a href="${formUrl(name)}" data-mr-form="${esc(name)}"${
			label ? ' aria-label="' + esc(label) + '" title="' + esc(label) + '"' : ""
		}>${esc(text)}</a>`;
	function orderLink(name, source, fallback) {
		if (source?.kind !== "production") return esc(fallback || "");
		return `<a href="${formUrl(name)}?mes_order=1" data-mr-order="${esc(name)}">${esc(
			source.odt || source.order_no
		)}</a>`;
	}
	function field(label, html) {
		return `<div><dt>${esc(t(label))}</dt><dd>${html}</dd></div>`;
	}
	function table(columns, rows, extraClass = "", afterRow = () => "") {
		const head = columns
			.map(
				([label, , cellClass]) =>
					`<th scope="col"${
						cellClass?.includes("dlp-mr-quantity") ? ' class="dlp-mr-quantity"' : ""
					}>${esc(t(label))}</th>`
			)
			.join("");
		const body = rows
			.map((row) => {
				const cells = columns
					.map(
						([, render, cellClass]) =>
							`<td${cellClass ? ` class="${esc(cellClass)}"` : ""}>${render(
								row
							)}</td>`
					)
					.join("");
				return `<tr>${cells}</tr>${afterRow(row)}`;
			})
			.join("");
		return `<div class="dlp-mr-scroll"><table class="table dlp-mr-table ${extraClass}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
	}
	function orderFacts(order) {
		return (
			field("产品", esc(localized(order.product))) +
			field("产品系列编码", esc(order.product_code || "—")) +
			field("整单计划产量", esc(number(order.planned_qty))) +
			field("产量单位", esc(unit(order.order_unit))) +
			field("计划完成日期", esc(date(order.finish))) +
			field("MES 生产单号", esc(order.order_no || "—"))
		);
	}
	function openOrder(name) {
		const dialog = new root.frappe.ui.Dialog({
			title: t("MES 生产订单"),
			size: "extra-large",
			fields: [{ fieldtype: "HTML", fieldname: "order" }],
		});
		const area = dialog.fields_dict.order.$wrapper;
		area.text(t("正在读取…"));
		dialog.show();
		const load = () =>
			call("get_production_order", { name })
				.then(({ order, requests }) => {
					const columns = [
						[
							"申请类别",
							(r) =>
								r.name
									? formLink(r.name, category(r.category))
									: esc(category(r.category)),
						],
						["MES申请号", (r) => esc(r.ref !== r.name ? r.ref : "—")],
						["生产工序", (r) => esc(stages(r))],
						[
							"状态",
							(r) => esc(t((!r.name && mesStatuses[r.status]) || r.status || "—")),
						],
						["需求日期", (r) => esc(date(r.date))],
					];
					dialog.set_title(
						esc(t("MES 生产订单") + " · " + (order.odt || order.order_no))
					);
					area.html(
						`<dl class="dlp-mr-facts">${field("公司", esc(order.company))}${orderFacts(
							order
						)}</dl><h5>${esc(t("这张生产订单的领料申请"))} (${
							requests.length
						})</h5>${table(columns, requests)}`
					);
					area.find("[data-mr-form]").on("click", (event) => {
						if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)
							return;
						event.preventDefault();
						event.stopPropagation();
						dialog.hide();
						root.frappe.set_route(
							"Form",
							"Material Request",
							event.currentTarget.dataset.mrForm
						);
					});
				})
				.catch(() => {
					area.empty()
						.append(root.$("<span>").text(t("MES 生产订单暂时无法读取，请重试") + " "))
						.append(
							root
								.$('<button type="button" class="btn btn-default btn-xs">')
								.text(t("重试"))
								.on("click", load)
						);
				});
		load();
	}
	function bindOrders(wrapper) {
		wrapper
			.off("click.dlpOrder", "[data-mr-order]")
			.on("click.dlpOrder", "[data-mr-order]", (event) => {
				if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
				event.preventDefault();
				event.stopPropagation();
				openOrder(event.currentTarget.dataset.mrOrder);
			});
	}
	// Open Desk tabs can still receive the previous projection while the application reloads.
	const pickLabels = {
		unlocated: "确认发料库位",
		short: "库位库存不足",
		unit_review: "核对单位换算",
		restricted: "联系库位负责人",
		no_balance: "未查到库位库存",
		unverified: "核实可发数量",
		sufficient: "库存够发",
		done: "已发完",
	};
	const stateOf = (line) =>
		line.pending === 0
			? "done"
			: line.unit_review && line.pick_state === "unverified"
			? "unit_review"
			: line.pick_state || (line.pending != null ? "unverified" : "");
	const stockText = (zh, es) => (spanish() ? es : zh);
	const binText = (line) =>
		line.unassigned ? stockText("未分配", "Sin asignar") : line.display_bin || "—";
	const pickLocation = (line) =>
		line.location
			? esc(line.unassigned ? binText(line) : line.bin_label || line.location)
			: "—";
	function stockHint(line, request, company) {
		const key = stateOf(line);
		const fallback = t(pickLabels[key] || "—");
		if (
			!line.name ||
			!request ||
			!["YW MOLDES", "YUEWEI MX"].includes(company) ||
			!(line.pending > 0) ||
			["restricted", "done", "unit_review", "unverified"].includes(key)
		)
			return (
				'<span class="dlp-mr-pick-state" data-state="' +
				esc(key) +
				'">' +
				esc(fallback) +
				"</span>"
			);
		const alt = line.alternative;
		const [tone, label] = alt
			? ["blue", stockText("其他库位有货", "Otra ubicación")]
			: line.unassigned
			? ["orange", stockText("分配库位", "Asignar ubicación")]
			: key === "sufficient"
			? ["green", stockText("库存够发", "Disponible")]
			: key === "short"
			? ["red", stockText("库存不足", "Stock insuficiente")]
			: ["gray", stockText("核对库存", "Revisar stock")];
		const title = alt
			? [alt.bin, number(alt.qty), unit(alt.uom), alt.parent].join(" · ")
			: stockText("查看库位和实盘调整", "Ver ubicaciones y ajustar conteo");
		return (
			'<button type="button" class="btn btn-xs btn-default mr-stock-action" data-tone="' +
			tone +
			'" title="' +
			esc(title) +
			'" data-stock-request="' +
			esc(request) +
			'" data-stock-line="' +
			esc(line.name) +
			'">' +
			esc(label) +
			"</button>"
		);
	}
	async function reviewStock(event, refresh) {
		event.preventDefault();
		event.stopPropagation();
		const btn = event.currentTarget;
		if (btn.disabled) return;
		btn.disabled = true;
		try {
			if (!root.document.getElementById("mr-issue-css"))
				root.$("<link>", {
					id: "mr-issue-css",
					rel: "stylesheet",
					href: "/assets/deeplinkerp_branding/css/material_request_list.css?v=2",
				}).appendTo("head");
			if (!root.dlpReviewStock)
				await root.frappe.require(
					"/assets/deeplinkerp_branding/js/material_request_stock.js"
				);
			await root.dlpReviewStock(
				{ request: btn.dataset.stockRequest, line_id: btn.dataset.stockLine },
				refresh
			);
		} finally {
			btn.disabled = false;
		}
	}
	const formats = (key, ...values) => t(key).replace(/\{(\d+)\}/g, (_, i) => values[i] ?? "");
	function grouped(lines, mode = "material") {
		const groups = new Map();
		for (const line of lines) {
			const label =
				mode === "bin" ? line.location || "" : line.item_name || line.item_code || "—";
			if (!groups.has(label)) groups.set(label, { key: label, lines: [] });
			groups.get(label).lines.push(line);
		}
		return [...groups.values()];
	}
	function amount(lines, field = "pending") {
		if (!lines.length || lines.some((l) => l[field] == null || !l.uom)) return {};
		const units = new Set(lines.map((l) => l.summary_uom || l.uom));
		if (units.size !== 1) return {};
		return { value: lines.reduce((sum, l) => sum + Number(l[field]), 0), uom: [...units][0] };
	}
	function overview(lines) {
		const parts = grouped(lines);
		const totals = parts.map((g) => amount(g.lines));
		const perPart =
			totals.length &&
			totals.every(
				(a) =>
					a.value != null &&
					a.uom === totals[0].uom &&
					Math.abs(a.value - totals[0].value) < 1e-8
			);
		return {
			parts,
			perPart: perPart ? totals[0] : {},
			bins: new Set(lines.map((l) => l.location).filter(Boolean)).size,
			unlocated: lines.filter((l) => stateOf(l) === "unlocated").length,
		};
	}
	function compareLines(a, b) {
		return (
			String(a.bin_label || a.location || "\uffff").localeCompare(
				String(b.bin_label || b.location || "\uffff"),
				undefined,
				{ numeric: true }
			) ||
			String(a.item_code || "").localeCompare(String(b.item_code || ""), undefined, {
				numeric: true,
			}) ||
			a.idx - b.idx
		);
	}
	const val = (v) => esc(v ?? "—");
	const planColumns = [
		["成品编码", (g) => val(g.article_code || g.sku_code)],
		["型号", (g) => val(g.phone_model)],
		["颜色", (g) => esc(t(g.color || "—"))],
		["部件", (g) => esc(t(g.part || "—"))],
		["生产工序", (g) => esc(t(g.target_process_name || "—"))],
		["计划生产", (g) => val(g.planned_qty), "dlp-mr-quantity"],
		["生产单位", (g) => esc(unit(g.plan_qty_unit))],
	];
	const recipeColumns = [
		["配比 (%)", (m) => val(m.ratio), "dlp-mr-quantity"],
		["单件用量", (m) => val(m.grams), "dlp-mr-quantity"],
		["用量单位", (m) => (m.grams != null ? "g" : "—")],
		["损耗率 (%)", (m) => val(m.loss), "dlp-mr-quantity"],
		["计划用量", (m) => val(m.qty), "dlp-mr-quantity"],
		["需求单位", (m) => esc(unit(m.unit))],
	];
	function fullPlan(plan, query = "", needed = false) {
		const term = query.trim().toLocaleLowerCase();
		const rows = plan.groups.filter(
			(g) =>
				(!needed || Number(g.planned_qty) > 0) &&
				[
					g.sku_code,
					g.article_code,
					g.phone_model,
					g.color,
					g.target_process_name,
					...(g.sources || []).flatMap((s) => [s.article_code, s.phone_model, s.color]),
					...g.materials.flatMap((m) => [m.code, m.name]),
				].some((v) =>
					String(v || "")
						.toLocaleLowerCase()
						.includes(term)
				)
		);
		const cols = [
			...planColumns,
			["订单数量", (g) => val(g.order_qty), "dlp-mr-quantity"],
			["订单单位", (g) => esc(unit(g.order_qty_unit))],
			["可用半成品", (g) => val(g.available_wip_qty), "dlp-mr-quantity"],
			[
				"原料明细",
				(g) =>
					"<details><summary>" +
					esc(t("查看")) +
					"</summary>" +
					table(
						[
							["物料编码", (m) => val(m.code)],
							["物料名称", (m) => esc(itemName(m.name))],
							...recipeColumns,
						],
						g.materials
					) +
					"</details>",
			],
			[
				"成品明细",
				(g) =>
					g.sources?.length
						? "<details><summary>" +
						  esc(t("查看")) +
						  "</summary>" +
						  table(
								[
									["成品编码", (s) => val(s.article_code)],
									["型号", (s) => val(s.phone_model)],
									["颜色", (s) => val(s.color)],
									["订单数量", (s) => val(s.order_qty), "dlp-mr-quantity"],
									[
										"计划生产",
										(s) => val(s.execution_planned_qty),
										"dlp-mr-quantity",
									],
								],
								g.sources
						  ) +
						  "</details>"
						: "—",
			],
		];
		return rows.length ? table(cols, rows) : esc(t("没有匹配的生产明细"));
	}
	function usageDetail(line, data) {
		const uses = line.uses || [],
			plan = data.plan;
		const chunks = [];
		if (uses.length)
			chunks.push(
				table(
					[
						["成品编码", (u) => val(u.article_code)],
						["型号", (u) => val(u.model)],
						["颜色", (u) => esc(t(u.color || "—"))],
						["生产工序", (u) => esc(localized(u.stage))],
						...(uses.some((u) => u.basis)
							? [
									["部件", (u) => esc(t(u.basis?.part || "—"))],
									["计划生产", (u) => val(u.basis?.count), "dlp-mr-quantity"],
									["生产单位", (u) => esc(unit(u.basis?.unit))],
									["配比 (%)", (u) => val(u.basis?.ratio), "dlp-mr-quantity"],
									["单件用量", (u) => val(u.basis?.grams), "dlp-mr-quantity"],
									["用量单位", (u) => (u.basis?.grams != null ? "g" : "—")],
									["损耗率 (%)", (u) => val(u.basis?.loss), "dlp-mr-quantity"],
									[
										"分组计划用量",
										(u) => val(u.basis?.plan_qty),
										"dlp-mr-quantity",
									],
									["需求单位", (u) => esc(unit(u.basis?.plan_unit))],
							  ]
							: []),
						["订单明细数量", (u) => number(u.order_qty), "dlp-mr-quantity"],
						["订单单位", () => esc(unit(data.source?.order_unit))],
						["本次分摊用量", (u) => val(u.issue_qty), "dlp-mr-quantity"],
						["用料单位", (u) => esc(unit(u.uom))],
					],
					uses
				)
			);
		else chunks.push(esc(t("本单未记录该物料的用量依据")));
		const batch =
			plan?.batch || [...new Set(uses.map((u) => u.batch_no).filter(Boolean))].join(" / ");
		if (batch)
			chunks.push(
				'<div class="dlp-mr-origin">' +
					esc(batch) +
					(plan?.revision != null ? " · V" + esc(plan.revision) : "") +
					"</div>"
			);
		if (plan?.groups.length)
			chunks.push(
				"<details data-mr-plan><summary>" +
					esc(t("查看完整生产计划")) +
					"</summary>" +
					'<input type="search" data-mr-plan-query aria-label="' +
					esc(t("查找型号或原料")) +
					'" placeholder="' +
					esc(t("查找型号或原料")) +
					'"> ' +
					'<label><input type="checkbox" data-mr-plan-needed> ' +
					esc(t("只看需生产")) +
					"</label><div data-mr-plan-table></div></details>"
			);
		return chunks.join("");
	}
	function lineTable(lines, data, state) {
		const columns = [
			["物料名称", (l) => esc(itemName(l.item_name))],
			["物料编码", (l) => esc(l.item_code || "—")],
		];
		if (data.request_kind !== "consumable")
			columns.push([
				"用量依据",
				(l) => {
					const open = state.open === l.name;
					const label = open
						? t("收起")
						: t("查看依据", "Material Request picking evidence");
					return `<button class="btn btn-default dlp-mr-use-button" type="button" data-mr-use="${esc(
						l.name
					)}" aria-expanded="${open}"><span aria-hidden="true">${
						open ? "▾" : "▸"
					}</span>${esc(label)}</button>`;
				},
			]);
		columns.push(
			[
				"待领数量",
				(l) => "<strong>" + number(l.pending) + "</strong>",
				"dlp-mr-quantity dlp-mr-quantity-due",
			],
			["单位", (l) => esc(unit(l.uom))],
			["发料仓库", (l) => esc(l.display_warehouse || "—")],
			["库位", (l) => esc(binText(l))],
			["申请数量", (l) => number(l.qty), "dlp-mr-quantity"],
			["已领数量", (l) => number(l.issued), "dlp-mr-quantity"],
			["规格", (l) => esc(l.spec || "—")],
			["库位库存", (l) => number(l.stock), "dlp-mr-quantity"],
			["库存单位", (l) => esc(unit(l.balance_unit))],
			["发料提示", (l) => stockHint(l, l.parent, data.stock_company)]
		);
		if (lines.some((l) => l.other_bins?.length))
			columns.push([
				"其他有库存的库位",
				(l) =>
					l.other_bins?.length
						? "<details><summary>" +
						  esc(formats("{0} 个库位", l.other_bins.length)) +
						  "</summary>" +
						  table(
								[
									["库位", (b) => esc(b.location)],
									["库位库存", (b) => number(b.qty), "dlp-mr-quantity"],
									["库存单位", (b) => esc(unit(b.uom))],
								],
								l.other_bins
						  ) +
						  "</details>"
						: "—",
			]);
		return table(columns, lines, "dlp-mr-pick-lines", (l) =>
			state.open && l.name === state.open
				? '<tr class="dlp-mr-uses"><td colspan="' +
				  columns.length +
				  '">' +
				  usageDetail(l, data) +
				  "</td></tr>"
				: ""
		);
	}
	function groupName(group, mode) {
		if (mode !== "bin") return esc(itemName(group.key));
		const line = group.lines[0];
		return line.location ? pickLocation(line) : esc(t("未显示发料库位"));
	}
	function pickingHTML(data, state) {
		const query = (state.query || "").toLocaleLowerCase();
		const matched = (data.lines || []).filter(
			(l) =>
				!query ||
				[
					l.item_name,
					l.item_code,
					l.location,
					l.bin_label,
					...(l.uses || []).flatMap((u) => [
						u.model,
						t(u.color || ""),
						u.color,
						u.article_code,
					]),
				].some((v) =>
					String(v || "")
						.toLocaleLowerCase()
						.includes(query)
				)
		);
		const mode = state.mode || "material";
		const labels = data.pick_labels || pickLabels;
		const many = (data.lines || []).length > 4;
		const filters = new Map();
		for (const l of matched) filters.set(stateOf(l), (filters.get(stateOf(l)) || 0) + 1);
		const lines = state.filter ? matched.filter((l) => stateOf(l) === state.filter) : matched;
		const toggle = (attr, val, label, active) =>
			'<button type="button" class="btn btn-xs ' +
			(active ? "btn-default is-active" : "btn-link") +
			'" ' +
			attr +
			'="' +
			esc(val) +
			'" aria-pressed="' +
			Boolean(active) +
			'">' +
			esc(label) +
			"</button>";
		const modes = many
			? '<div class="btn-group">' +
			  toggle("data-mr-mode", "material", t("按物料"), mode === "material") +
			  toggle("data-mr-mode", "bin", t("按库位"), mode === "bin") +
			  "</div>"
			: "";
		const chips = [
			toggle("data-mr-state", "", t("全部") + " " + matched.length, !state.filter),
		];
		for (const [key, label] of Object.entries(labels))
			if (filters.has(key) || key === state.filter)
				chips.push(
					toggle(
						"data-mr-state",
						key,
						t(label) + " " + (filters.get(key) || 0),
						state.filter === key
					)
				);
		const toolbar =
			'<div class="dlp-mr-pick-tools">' +
			modes +
			(filters.size > 1 || state.filter
				? '<div class="dlp-mr-pick-filters">' + chips.join("") + "</div>"
				: "") +
			"</div>";
		if (!lines.length)
			return toolbar + '<p class="text-muted">' + esc(t("没有匹配的物料行")) + "</p>";
		if (mode !== "bin" || !many || (query && lines.length <= 4))
			return toolbar + lineTable(lines, data, state);
		const groups = grouped(lines, mode);
		if (mode === "bin") groups.sort((a, b) => compareLines(a.lines[0], b.lines[0]));
		const columns = [
			[
				mode === "bin" ? "发料库位" : "物料名称",
				(g) =>
					'<button class="btn btn-link dlp-mr-drill" type="button" data-mr-group="' +
					esc(g.key) +
					'" aria-expanded="' +
					(state.groupKey === g.key) +
					'"><span aria-hidden="true">' +
					(state.groupKey === g.key ? "▾" : "▸") +
					"</span> " +
					groupName(g, mode) +
					"</button>",
			],
			[
				"物料编码数",
				(g) => number(new Set(g.lines.map((l) => l.item_code).filter(Boolean)).size),
				"dlp-mr-quantity",
			],
			[
				"待发数量",
				(g) => {
					const a = amount(g.lines);
					return a.value == null
						? esc(t("见明细"))
						: "<strong>" + number(a.value) + "</strong>";
				},
				"dlp-mr-quantity",
			],
			["单位", (g) => esc(unit(amount(g.lines).uom))],
		];
		if (mode === "material")
			columns.push([
				"发料库位",
				(g) => {
					const located = g.lines.filter((l) => l.location);
					const count = new Set(located.map((l) => l.location)).size;
					return count === 1
						? pickLocation(located[0])
						: count
						? esc(formats("{0} 个库位", count))
						: "—";
				},
			]);
		const showMissing = mode === "material" && !state.filter && filters.has("unlocated");
		if (showMissing)
			columns.push([
				"需确认库位的行数",
				(g) => number(g.lines.filter((l) => stateOf(l) === "unlocated").length),
				"dlp-mr-quantity",
			]);
		return (
			toolbar +
			table(
				columns,
				groups,
				"dlp-mr-pick-groups" + (showMissing ? " dlp-mr-location-count" : ""),
				(g) =>
					state.groupKey === g.key
						? '<tr class="dlp-mr-pick-detail"><td colspan="' +
						  columns.length +
						  '">' +
						  lineTable(g.lines, data, state) +
						  "</td></tr>"
						: ""
			)
		);
	}
	function bindPicking(host, data, state) {
		const body = host.find("[data-mr-materials]");
		function draw() {
			body.html(pickingHTML(data, state));
			const plan = body.find("[data-mr-plan]");
			if (!plan.length) return;
			const render = () =>
				plan
					.find("[data-mr-plan-table]")
					.html(
						fullPlan(
							data.plan,
							plan.find("[data-mr-plan-query]").val(),
							plan.find("[data-mr-plan-needed]").prop("checked")
						)
					);
			plan.on("toggle", () => {
				if (plan.prop("open")) render();
			}).on("input change", "input", render);
		}
		host.off(".dlpPick")
			.on("input.dlpPick", "[data-mr-line-search]", (event) => {
				state.query = event.currentTarget.value.trim();
				state.groupKey = null;
				state.open = null;
				draw();
			})
			.on("click.dlpPick", "[data-stock-line]", (event) =>
				reviewStock(event, async (name) => {
					if (
						root.cur_frm?.doctype === "Material Request" &&
						root.cur_frm.docname === name
					)
						return root.cur_frm.reload_doc();
					const fresh = await call("get_workspace", { names: [name], detail: true });
					if (fresh[name]) {
						data = fresh[name];
						draw();
					}
				})
			)
			.on(
				"click.dlpPick",
				"[data-mr-mode],[data-mr-state],[data-mr-group],[data-mr-use]",
				(event) => {
					event.preventDefault();
					event.stopPropagation();
					const target = event.currentTarget,
						d = target.dataset;
					let attr;
					if (d.mrMode != null) {
						state.mode = d.mrMode;
						state.groupKey = null;
						state.open = null;
						attr = "data-mr-mode";
					} else if (d.mrState != null) {
						state.filter = d.mrState;
						state.groupKey = null;
						state.open = null;
						attr = "data-mr-state";
					} else if (d.mrGroup != null) {
						state.groupKey = state.groupKey === d.mrGroup ? null : d.mrGroup;
						state.open = null;
						attr = "data-mr-group";
					} else {
						state.open = state.open === d.mrUse ? null : d.mrUse;
						attr = "data-mr-use";
					}
					draw();
					body.find("[" + attr + "]")
						.filter((_, el) => el.getAttribute(attr) === target.getAttribute(attr))
						.trigger("focus");
				}
			);
		draw();
	}
	function pickSearch(value = "") {
		const label = esc(t("筛选本单物料、型号或库位"));
		return (
			'<input type="search" class="form-control input-xs dlp-mr-search" data-mr-line-search maxlength="120" value="' +
			esc(value) +
			'" placeholder="' +
			label +
			'" aria-label="' +
			label +
			'">'
		);
	}
	async function prepareIssueRows(configs) {
		const requests = configs.filter((c) => ["YUEWEI MX", "YW MOLDES"].includes(c.doc.company));
		const allocated = new Map();
		for (let i = 0; i < requests.length; i += 100) {
			const batch = requests.slice(i, i + 100);
			const result = await call("get_workspace", { names: batch.map((c) => c.doc.name) });
			for (const { doc, rows } of batch) {
				if (!result[doc.name]) throw Error(t("物料读取失败，重试"));
				const byId = new Map(result[doc.name].lines.map((l) => [l.name, l]));
				for (const row of rows) {
					const line = byId.get(row.material_request_item);
					row.s_warehouse = line?.location || "";
					if (
						line?.pick_state !== "sufficient" ||
						!row.s_warehouse ||
						!(line.pending > 0) ||
						!(line.conversion_factor > 0)
					) {
						row.qty = 0;
						continue;
					}
					const key = JSON.stringify([row.s_warehouse, line.item_code]);
					const free = Number(line.stock) - (allocated.get(key) || 0);
					const needed = line.pending * line.conversion_factor;
					if (needed > free + 1e-9) {
						row.qty = 0;
						continue;
					}
					const factor = Number(row.conversion_factor) || line.conversion_factor;
					const inSelectedUnit = needed / factor;
					if (
						factor !== line.conversion_factor &&
						!Number.isInteger(Number(inSelectedUnit.toFixed(9)))
					) {
						row.uom = line.uom;
						row.conversion_factor = line.conversion_factor;
					}
					row.remaining_stock_qty = needed;
					row.max_issue_stock_qty = needed;
					row.max_issue_qty = needed / row.conversion_factor;
					row.qty = row.max_issue_qty;
					allocated.set(key, (allocated.get(key) || 0) + needed);
				}
			}
		}
	}
	const api = {
		prepareIssueRows,
		pickLabels,
		stateOf,
		formats,
		overview,
		amount,
		pickLocation,
		pickingHTML,
		bindPicking,
		pickSearch,
		esc,
		t,
		spanish,
		number,
		date,
		category,
		categories,
		unit,
		itemName,
		stages,
		localized,
		linkState,
		requestTitle,
		formLink,
		orderLink,
		field,
		table,
		orderFacts,
		openOrder,
		bindOrders,
		call,
	};
	Object.assign(api, { stockText, stockHint, reviewStock, binText });
	root.DeepLinkERPMaterialRequestWorkspace = api;
	if (typeof module === "object" && module.exports) module.exports = api;
})(globalThis);
