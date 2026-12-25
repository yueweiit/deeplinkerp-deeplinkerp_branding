window.DLPBuStock = function (helpers) {
	"use strict";
	const { root, user, t, call, esc, button, select, grid, tag, hint, bar, run, money, cur } =
		helpers;
	root.classList.add("bu-stock");
	const kinds = {
		opening: t("分配期初", "Asignar saldo inicial"),
		in: t("关联入库", "Vincular entrada"),
		relocate: t("关联移库", "Vincular traslado"),
		out: t("其他出库", "Otra salida"),
		sale: t("销售出库", "Salida por venta"),
		transfer: t("发起交接", "Nuevo traspaso"),
	};
	const prices = {
		opening: t("单位成本", "Costo unitario"),
		in: t("单位成本", "Costo unitario"),
		transfer: t("内部单价", "Precio interno"),
		sale: t("销售单价", "Precio de venta"),
	};
	const costLabel = t("出库成本", "Costo de salida"),
		amountLabel = t("金额", "Importe"),
		gross = t("毛利", "Margen");
	const reverseLabel = (m) =>
		m.kind === "transfer"
			? t("申请退回", "Solicitar devolución")
			: m.kind === "sale"
			? t("销售退货", "Devolver venta")
			: t("冲回", "Revertir");
	const valued = (k) => k === "transfer" || k === "sale";
	const avg = (v, q) =>
		Number(q)
			? (v / 100 / q).toLocaleString("en-US", {
					maximumFractionDigits: 6,
					minimumFractionDigits: 2,
			  })
			: "—";
	const statuses = {
		pending: t("待接收", "Por recibir"),
		posted: t("已过账", "Registrado"),
		cancelled: t("已撤回", "Cancelado"),
		rejected: t("已拒收", "Rechazado"),
	};
	const code = t("物料编码", "Código"),
		name = t("物料名称", "Artículo"),
		uom = t("单位", "Unidad");
	const available = t("可用", "Disponible"),
		qty = t("数量", "Cantidad"),
		note = t("单号 / 备注", "Referencia / nota");
	const wh = t("实物仓库 / 库位", "Almacén / Ubicación"),
		physical = t("仓内实物", "Físico"),
		free = t("未分配", "Sin asignar");
	const modes = {
		keep: t("只转货权，实物不动", "Solo titularidad, sin traslado"),
		move: t("一张调拨单", "Un traslado de almacén"),
		ship: t("分别出库、入库", "Salida y entrada separadas"),
	};
	const arrival = t("收货入库单号", "Folio de entrada"),
		issue = t("出库单号", "Folio de salida");
	const costAction = t("补成本", "Completar costo"),
		openingCost = t("待补成本", "Costo pendiente");
	const voucherLabel = (kind, mode, reverse = false) => {
		if (kind === "opening") return "";
		if (["transfer", "relocate"].includes(kind))
			return mode === "keep"
				? ""
				: mode === "ship"
				? issue
				: t("调拨单号", "Folio de traslado");
		return (kind === "in") !== reverse ? arrival : issue;
	};
	const tabs = {
		balances: t("库存余额", "Existencias"),
		pending: t("待交接", "Pendientes"),
		history: t("出入流水", "Movimientos"),
	};
	const action = t("操作", "Acción"),
		grant = t("库存授权", "Accesos"),
		cancel = t("取消", "Cancelar");
	const api = (key, args) => call("bu_stock." + key, args);
	const tr = (row) => "<tr>" + row.map((v) => "<td>" + v + "</td>").join("") + "</tr>";
	const num = (v) => `<td class="num">${esc(v)}</td>`;
	const unitName = (k) => k + " · " + cfg.units[k];
	const unitOption = (k) => cfg.unit_labels?.[k] || unitName(k);
	const options = (keys) => Object.fromEntries(keys.map((k) => [k, unitOption(k)]));
	const canPost = () => cfg.mine.includes(cfg.unit);
	let cfg,
		draft,
		view = "balances",
		page = 0,
		filter = "",
		hits = [],
		compact = false;
	async function refresh(unit = cfg?.unit || "", next = page) {
		if (draft) return;
		cfg = await api("view", { unit, page: next });
		page = next;
		render();
	}
	let counts = [],
		reason = "";
	const countLabel = t("盘点改数", "Corregir conteo"),
		why = t("盘点原因", "Motivo del conteo");
	const countable = (r) => cfg.can_count && r.opening && r.actual != null;
	function countInfo(r) {
		if (r.count === "") return "—";
		const delta = Number((Number(r.count) - Number(r.qty)).toFixed(6));
		return (
			(delta > 0 ? "+" : "") +
			delta +
			hint(physical + " → " + Number((Number(r.actual) + delta).toFixed(6)))
		);
	}
	function countForm() {
		return (
			bar(countLabel + " · " + esc(unitName(cfg.unit)), button("back", cancel)) +
			hint(
				t(
					"可从 Excel 粘贴「物料编码＋数量」两列自动匹配，或从选中行按顺序粘贴一列数量。核对后一次保存，最多 100 行。",
					"Pega dos columnas de Excel (código y cantidad) para identificar artículos o solo cantidades en orden. Revisa y guarda hasta 100 cambios."
				)
			) +
			hint(
				t(
					"填写本 BU 在该库位的实盘总数，不是差额。空白不改，填 0 清零。差额同步至仓库，其他 BU 的货权不变。",
					"Captura el total contado de esta unidad, no la diferencia. En blanco: sin cambio. Cero: saldo cero. Se ajusta el almacén sin afectar a otras unidades."
				)
			) +
			`<form data-count class="stack">${grid(
				[
					code,
					name,
					wh,
					uom,
					"#" + physical,
					"#" + t("原货权", "Saldo anterior"),
					"#" + t("本 BU 实盘", "Conteo BU"),
					"#" + t("差额", "Diferencia"),
				],
				counts
					.map(
						(r, i) => `<tr><td>${esc(r.item)}</td>
			<td class="bu-word">${esc(r.label)}</td><td class="bu-word">${esc(r.warehouse)}</td><td>${esc(
							r.uom
						)}</td>
			${num(r.actual)}${num(r.qty)}<td class="num"><input name="count" type="number" aria-label="${esc(
							r.item
						)}" min="0"
				step="0.000001" data-i="${i}" value="${esc(r.count)}" placeholder="${esc(r.qty)}"></td>
			<td class="num" data-delta="${i}">${countInfo(r)}</td></tr>`
					)
					.join("")
			)}
			<div class="line"><label class="grow">${why}<input name="reason" value="${esc(
				reason
			)}" required maxlength="200"></label>
			<button type="submit" class="primary">${t(
				"核对并保存",
				"Revisar y guardar"
			)}</button></div></form>`
		);
	}
	function pasteCounts(text, start) {
		const lines = text
			.replace(/\r/g, "")
			.replace(/\n$/, "")
			.split("\n")
			.map((l) => l.split("\t").map((s) => s.trim()));
		if (lines[0]?.length === 2 && ["编码", "物料编码", "Código"].includes(lines[0][0]))
			lines.shift();
		if (!lines.length || lines.length > 100)
			return frappe.msgprint(
				t("行数超出盘点表，请核对编码", "Revisa el número de filas y los códigos")
			);
		const cols = lines[0].length,
			updates = new Map();
		for (const [i, fields] of lines.entries()) {
			const value = fields.at(-1);
			if (cols === 2 && fields.length === 2 && !value) continue;
			const indexes =
				cols === 1
					? [start + i]
					: counts.flatMap((r, j) =>
							r.item.toUpperCase() === fields[0].toUpperCase() ? [j] : []
					  );
			const index = indexes[0];
			if (
				cols > 2 ||
				fields.length !== cols ||
				indexes.length !== 1 ||
				!counts[index] ||
				updates.has(index) ||
				(value && !/^\d{1,10}(?:\.\d{1,6})?$/.test(value))
			) {
				return frappe.msgprint(
					t(
						"未粘贴，请检查行数、重复编码、库位或数量。行：",
						"Revisa filas, duplicados, ubicación y cantidad. Fila: "
					) +
						(i + 1)
				);
			}
			updates.set(index, value);
		}
		for (const [i, value] of updates) counts[i].count = value;
		render();
	}
	function saveCounts() {
		const rows = counts.filter((r) => r.count !== "" && Number(r.count) !== Number(r.qty));
		if (!rows.length || !reason.trim())
			return frappe.msgprint(t("请核对变动行并填写原因", "Revisa los cambios y el motivo"));
		const changes = rows.map((r) =>
			esc(r.item + " · " + r.warehouse + " · " + r.qty + " → " + r.count + " " + r.uom)
		);
		frappe.confirm(
			t("确认同步调整仓库实物与 BU 货权？", "¿Ajustar existencias físicas y saldo BU?") +
				"<br>" +
				changes.join("<br>"),
			() =>
				run(async () => {
					await api("recount", {
						unit: cfg.unit,
						reason,
						rows: rows.map((r) => ({
							item: r.item,
							warehouse: r.warehouse,
							qty: r.count,
							actual: r.actual,
							version: r.version,
						})),
					});
					view = "balances";
					frappe.show_alert({
						indicator: "green",
						message: t("盘点已保存", "Conteo guardado"),
					});
					await refresh(cfg.unit, 0);
				})
		);
	}
	function balances() {
		const rows = cfg.balances.filter((r) =>
			(r.item + " " + r.label + " " + r.warehouse)
				.toLowerCase()
				.includes(filter.trim().toLowerCase())
		);
		return grid(
			[
				code,
				name,
				wh,
				uom,
				"#" + physical,
				"#" + free,
				"#" + t("本 BU 货权", "Saldo BU"),
				"#" + t("交接占用", "En traspaso"),
				"#" + available,
				t("币种", "Moneda"),
				"#" + prices.in,
				"#" + t("存货金额", "Valor"),
			],
			rows
				.map(
					(r) => `<tr><td><b>${esc(r.item)}</b></td><td class="bu-word">${esc(
						r.label
					)}</td>
				<td class="bu-word">${esc(r.warehouse)}</td><td>${esc(r.uom)}</td>${num(r.actual ?? "—")}
				<td class="num">${
					Number(r.unassigned) < 0
						? tag(t("待核对 ", "Revisar ") + r.unassigned, "warn")
						: esc(r.unassigned ?? "—")
				}</td>
				${num(r.qty)}<td class="num">${esc(r.held)}${
						Number(r.departed) ? hint(t("已发运 ", "Enviado ") + r.departed) : ""
					}</td>
				${num(r.available)}<td>${esc(r.cur)}</td>
				${
					r.pending_cost
						? `<td>${tag(openingCost, "warn")}</td><td>${
								canPost()
									? button("cost", costAction, cfg.balances.indexOf(r), "link")
									: "—"
						  }</td>`
						: num(r.cur ? avg(r.value, r.qty) : "—") +
						  num(r.cur ? money(r.value) : "—")
				}</tr>`
				)
				.join("")
		);
	}
	function buttons(m) {
		if (m.state === "posted" && !m.original && m.cur) {
			if (m.reversed_by) return tag(t("已冲回", "Revertido"));
			if (m.return_pending) return tag(t("退回待确认", "Devolución pendiente"), "warn");
			if (canPost() && (m.target || m.unit) === cfg.unit)
				return button("reverse", reverseLabel(m), m.id, "link");
		}
		if (m.state !== "pending" || !canPost()) return "";
		if (m.unit === cfg.unit) return button("cancel", t("撤回", "Cancelar"), m.id);
		if (m.applicant === user) return hint(t("需他人确认", "Requiere a otra persona"));
		return (
			button("reject", t("拒收", "Rechazar"), m.id, "link") +
			button("accept", t("确认接收", "Recibir"), m.id, "primary")
		);
	}
	function movements() {
		const rows = cfg[view].map((m) => {
			const incoming = m.target === cfg.unit;
			const type = m.original
				? m.kind === "transfer"
					? t("交接退回", "Devolución interna")
					: reverseLabel(m) + " · " + kinds[m.kind]
				: m.target
				? incoming
					? t("调入", "Traspaso de entrada")
					: t("调出", "Traspaso de salida")
				: kinds[m.kind];
			const peer = m.target ? unitName(incoming ? m.unit : m.target) : "—";
			const last = m.history.at(-1);
			const lines = m.lines.map((l) => {
				const sign = m.original ? -1 : 1;
				const value =
					l.amount == null
						? ""
						: (l.price ? " × " + l.price : "") +
						  " · " +
						  money(sign * l.amount) +
						  " " +
						  m.cur;
				const cost =
					valued(m.kind) && l.cost != null
						? " · " +
						  costLabel +
						  " " +
						  money(sign * l.cost) +
						  " · " +
						  gross +
						  " " +
						  money(sign * (l.amount - l.cost))
						: "";
				return `<div>${esc(l.item)} · ${esc(l.label)}${hint(
					l.qty + " " + l.uom + value + cost
				)}
					${hint([l.warehouse, l.to_warehouse].filter(Boolean).join(" → "))}</div>`;
			});
			return tr([
				esc(last.time.slice(0, 16)) + `<div class="bu-word">${hint(m.id)}</div>`,
				esc(type) + hint(peer),
				lines.join(""),
				`<div class="bu-word">${esc(m.ref || "—")}${
					m.original ? hint(m.original + " · " + m.reason) : ""
				}
					${m.target || m.kind === "relocate" ? hint(modes[m.mode]) : ""}${hint(
					[m.voucher, m.arrival].filter(Boolean).join(" → ")
				)}
					${m.history
						.filter((h) => h.action === "count")
						.map((h) =>
							hint(
								h.item +
									" · " +
									h.previous_qty +
									" → " +
									h.qty +
									" · " +
									h.voucher +
									" · " +
									h.reason +
									" · " +
									h.by
							)
						)
						.join("")}</div>`,
				`<div class="bu-word">${esc(m.applicant)}${
					last.by !== m.applicant ? hint("→ " + last.by) : ""
				}</div>`,
				tag(
					statuses[m.state],
					m.state === "pending" ? "warn" : m.state === "posted" ? "good" : ""
				),
				`<div class="bu-stock-controls">${buttons(m)}</div>`,
			]);
		});
		const pager =
			view === "history" && (page || cfg.more)
				? bar(
						String(page + 1),
						(page ? button("prev", t("上一页", "Anterior")) : "") +
							(cfg.more ? button("next", t("下一页", "Siguiente")) : "")
				  )
				: "";
		return (
			grid(
				[
					t("更新时间", "Último cambio"),
					t("类型 / 往来 BU", "Tipo / Contraparte"),
					t("物料与数量", "Artículos y cantidades"),
					note,
					t("经办人", "Responsable"),
					t("状态", "Estado"),
					action,
				],
				rows.join("")
			) + pager
		);
	}
	function list() {
		const nav = Object.entries(tabs)
			.map(
				([key, v]) =>
					`<button type="button" data-do="tab" data-key="${key}" aria-pressed="${
						view === key
					}">${v}${key === "pending" ? " · " + cfg.pending.length : ""}</button>`
			)
			.join("");
		const actions = canPost()
			? Object.entries(kinds)
					.map(([key, v]) => button("new", v, key, key === "transfer" ? "primary" : ""))
					.join("")
			: "";
		const empty = !cfg.balances.length && view === "balances";
		return `<div class="pair"><div class="line"><b>BU</b>${select(
			"unit",
			cfg.unit,
			options(cfg.visible)
		)}
			${cfg.admin ? button("access", grant, "", "link") : ""}</div><div class="actions">
			${cfg.balances.some(countable) ? button("count", countLabel) : ""}${actions}</div></div>
			<div class="pair"><div class="tabs">${nav}</div><div class="actions">
			${
				view === "balances"
					? `<input name="filter" value="${esc(filter)}" placeholder="${t(
							"搜索编码或物料名",
							"Buscar código o artículo"
					  )}">`
					: ""
			}
			${button("refresh", t("刷新", "Actualizar"))}</div></div>
			<div data-results>${view === "balances" ? balances() : movements()}</div>
			${
				empty
					? hint(
							canPost()
								? t(
										"暂无货权。先核实仓库实物，再分配期初。",
										"Sin saldo. Confirma las existencias físicas antes de asignar el saldo inicial."
								  )
								: t(
										"仅查看。请先授权该 BU 的库存经办人。",
										"Solo consulta. Asigna un responsable a esta unidad."
								  )
					  )
					: ""
			}`;
	}
	function accessPanel() {
		return (
			bar(
				esc(unitOption(cfg.unit)),
				button("back", t("返回", "Volver")) +
					button("grant", t("添加经办人", "Autorizar usuario"), "", "primary")
			) +
			grid(
				[t("已授权账号", "Usuarios autorizados"), action],
				cfg.users
					.map((u) =>
						tr([esc(u), button("revoke", t("取消授权", "Revocar"), u, "link")])
					)
					.join("")
			) +
			hint(
				t(
					"仅限当前 BU 的库存操作。授权不包含公司库存和财务权限。",
					"Solo para el inventario de esta unidad. No concede acceso a empresas ni a finanzas."
				)
			)
		);
	}
	function preview(r) {
		if (!r.qty || (prices[draft.kind] && !r.price)) return "—";
		if (draft.kind === "opening" && !Number(r.price)) return tag(openingCost, "warn");
		const cost = Number(r.available) ? Math.round((r.free_value * r.qty) / r.available) : 0;
		const amount = !prices[draft.kind]
			? cost
			: Math.round((r.qty * r.price + Number.EPSILON) * 100);
		if (Number(r.qty) > Number(r.available))
			return tag(t("可用不足", "Saldo insuficiente"), "warn");
		return (
			money(amount) +
			(valued(draft.kind)
				? hint(costLabel + " " + money(cost) + " · " + gross + " " + money(amount - cost))
				: "")
		);
	}
	function editor() {
		const dest = draft.kind === "transfer";
		const relocate = draft.kind === "relocate";
		const label = voucherLabel(draft.kind, draft.mode);
		const proof = (key, text) =>
			`<label>${text} *<input name="${key}" maxlength="140" value="${esc(
				draft[key]
			)}"></label>`;
		const choices = dest ? modes : { move: modes.move, ship: modes.ship };
		const price = prices[draft.kind],
			sale = draft.kind === "sale";
		const units = options(Object.keys(cfg.units).filter((k) => k !== cfg.unit));
		const rows = draft.rows.map(
			(r, i) => `<tr><td><b>${esc(r.item)}</b></td><td class="bu-word">${esc(r.label)}</td>
			<td class="bu-word">${esc(r.warehouse)}</td><td>${esc(r.uom)}</td>
			${num(r.available)}<td class="num"><input name="qty" aria-label="${esc(
				qty + " " + r.item
			)}" data-i="${i}" type="number"
				step="0.000001" min="0.000001" max="${esc(r.available)}" required value="${esc(r.qty)}"></td>
			${
				price
					? `<td class="num"><input name="price" aria-label="${esc(
							price + " " + r.item
					  )}" data-i="${i}" type="number"
				step="0.000001" min="${draft.kind === "opening" ? 0 : 0.000001}" required value="${esc(
							r.price
					  )}"></td>`
					: ""
			}
			<td class="num" data-preview="${i}">${preview(r)}</td>
			<td>${button("remove", t("移除", "Quitar"), i, "link")}</td></tr>`
		);
		const msg = dest
			? draft.mode === "ship"
				? t(
						"先关联已提交的出库单，对方确认时关联入库单。",
						"Vincula la salida registrada. El receptor vincula la entrada."
				  )
				: t(
						"接收方确认后，双方货权和内部往来同时过账。",
						"La recepción registra la titularidad y los saldos entre unidades."
				  )
			: sale
			? t(
					"先在仓库发货。填写唯一销售发货单号，并关联对应的出库单。",
					"Registra la salida en almacén y vincúlala a un folio de venta único."
			  )
			: draft.kind === "opening"
			? t(
					"仅分配已有实物，不新增入库。成本可暂填 0，首次动用前请补齐。",
					"Asigna existencias sin duplicar entradas. Completa los costos en cero antes de operar."
			  )
			: relocate
			? t(
					"按仓库单转移货权所在库位，不记收入或费用。",
					"Cambia la ubicación según el comprobante, sin generar ingresos ni gastos."
			  )
			: t(
					"请按已提交的仓库单填写本次数量，使用库存单位。",
					"Usa la cantidad registrada en el comprobante, en unidades de inventario."
			  );
		return (
			bar(kinds[draft.kind] + " · " + esc(unitName(cfg.unit)), button("discard", cancel)) +
			`<div class="line">${
				dest
					? `<label>${t("接收 BU", "Unidad receptora")}${select("dest", draft.target, {
							"": t("请选择", "Selecciona"),
							...units,
					  })}</label>`
					: ""
			}
			${
				dest || relocate
					? `<label>${t("实物处理", "Movimiento físico")}${select(
							"mode",
							draft.mode,
							choices
					  )}</label>`
					: ""
			}
			<label>${t("币种", "Moneda")}${select("cur", draft.cur, cur)}</label>
			${label ? proof("voucher", label) : ""}${
				relocate && draft.mode === "ship" ? proof("arrival", arrival) : ""
			}
			<label class="grow">${
				sale ? t("销售发货单号 *", "Folio de envío *") : note
			}<input name="ref" maxlength="140" value="${esc(draft.ref)}"></label></div>
			<form data-search class="line"><input class="grow" required maxlength="140" name="lookup" placeholder="${t(
				"输入物料编码或名称",
				"Código o nombre del artículo"
			)}">
			${button(
				"lookup",
				t("查找物料", "Buscar artículo")
			)}</form><div class="stack" data-hits hidden></div>
			<form data-entry class="stack">${grid(
				[
					code,
					name,
					wh,
					uom,
					"#" + (["opening", "in"].includes(draft.kind) ? free : available),
					"#" + qty,
					...(price ? ["#" + price] : []),
					"#" + t("预计", "Estimado") + " · " + amountLabel,
					action,
				],
				rows.join("")
			)}
			<div class="pair">${hint(msg)}<button class="primary" type="submit" ${
				rows.length ? "" : "disabled"
			}>${kinds[draft.kind]}</button></div></form>`
		);
	}
	function render() {
		root.innerHTML = `<div class="body">${
			draft
				? editor()
				: view === "count"
				? countForm()
				: view === "access"
				? accessPanel()
				: list()
		}
			<div class="pair">${hint(
				t(
					"盘点改数会同步仓库实物。其他操作只关联仓库单，登记货权和管理账。",
					"El conteo ajusta las existencias. Los demás movimientos vinculan comprobantes y actualizan los saldos de gestión."
				)
			)}
			<div class="bu-density">${button(
				"density",
				compact ? t("标准行高", "Filas normales") : t("紧凑行高", "Filas compactas")
			)}</div></div></div>`;
	}
	async function search() {
		const query = root.querySelector("[name=lookup]").value.trim();
		if (!query) return;
		hits = await api("search", { unit: cfg.unit, query });
		const result = root.querySelector("[data-hits]");
		result.hidden = false;
		result.innerHTML =
			hits
				.map((h, i) =>
					button("add", h.name + " · " + h.item_name + " · " + h.stock_uom, i, "link")
				)
				.join("") || hint(t("没有匹配的库存物料", "No hay artículos coincidentes"));
	}
	let choices = [];
	async function add(index) {
		const h = hits[index];
		if (draft.rows.length >= 100 || draft.rows.some((r) => r.item === h.name))
			return frappe.msgprint(
				t("请勿重复添加，每单最多 100 行。", "No repitas artículos. Máximo 100 partidas.")
			);
		const inbound = ["opening", "in"].includes(draft.kind);
		const mine = cfg.balances.filter((r) => r.item === h.name);
		const slots = inbound
			? await api("positions", { unit: cfg.unit, item: h.name })
			: mine.filter((s) => Number(s.available) > 0);
		choices = slots
			.map((s) => ({ h, s, stock: mine.find((m) => m.warehouse === s.warehouse), inbound }))
			.filter((o) => draft.kind !== "opening" || !o.stock);
		if (!choices.length)
			return frappe.msgprint(
				inbound
					? t(
							"无可分配实物或该库位已登记期初。请先核对仓库库存。",
							"Sin saldo asignable o ya existe apertura. Verifica el almacén."
					  )
					: t("该 BU 无可用货权", "La unidad no tiene saldo disponible")
			);
		root.querySelector("[data-hits]").innerHTML = choices
			.map(({ s }, i) =>
				button(
					"slot",
					s.warehouse +
						" · " +
						(inbound ? free + " " + s.unassigned : available + " " + s.available) +
						" " +
						h.stock_uom,
					i,
					"link"
				)
			)
			.join("");
	}
	function choose(index) {
		const { h, s, stock, inbound } = choices[index];
		if (stock?.pending_cost)
			return frappe.msgprint(
				t("请先在库存余额中补成本", "Completa el costo en Existencias")
			);
		if (stock?.cur && !draft.rows.length) draft.cur = stock.cur;
		if (stock?.cur && stock.cur !== draft.cur)
			return frappe.msgprint(
				t("币种不一致，请分单录入", "Usa documentos separados para cada moneda")
			);
		draft.rows.push({
			item: h.name,
			label: h.item_name,
			uom: h.stock_uom,
			warehouse: s.warehouse,
			available: inbound ? s.unassigned : s.available,
			free_value: stock?.free_value || 0,
			qty: "",
			price: "",
		});
		render();
		root.querySelector(`[name=qty][data-i="${draft.rows.length - 1}"]`).focus();
	}
	async function change(user, enabled) {
		await api("authorize", { unit: cfg.unit, user, enabled, version: cfg.version });
		await refresh();
	}
	function submit() {
		if (draft.kind === "transfer" && !draft.target)
			return frappe.msgprint(t("请选择接收 BU", "Selecciona la unidad receptora"));
		const { kind, rows, target, ref, token, cur, mode, voucher, arrival: receipt } = draft;
		const label = voucherLabel(kind, mode);
		if (
			(label && !voucher.trim()) ||
			(kind === "relocate" && mode === "ship" && !receipt.trim())
		)
			return frappe.msgprint(
				t("请填写已提交的仓库单号", "Indica el comprobante de almacén registrado")
			);
		if (kind === "sale" && !ref.trim())
			return frappe.msgprint(t("请填写销售发货单号", "Indica el folio del envío"));
		const to = target ? " → " + unitName(target) : "";
		const summary = rows
			.map((r) =>
				esc(
					r.item +
						" · " +
						r.warehouse +
						" · " +
						r.qty +
						" " +
						r.uom +
						(r.price ? " × " + r.price + " " + cur : "")
				)
			)
			.join("<br>");
		frappe.confirm(
			esc(
				[kinds[kind], unitName(cfg.unit) + to, ref, voucher, receipt]
					.filter(Boolean)
					.join(" · ")
			) +
				"<br>" +
				summary,
			() =>
				run(async () => {
					await api("submit", {
						kind,
						unit: cfg.unit,
						cur,
						mode,
						voucher,
						arrival: receipt,
						rows: rows.map(({ item, warehouse, qty, price }) => ({
							item,
							warehouse,
							qty,
							price,
						})),
						target,
						ref,
						token,
					});
					draft = null;
					filter = "";
					view = target ? "pending" : "balances";
					frappe.show_alert({
						indicator: "green",
						message: target
							? t("等待对方接收", "Pendiente de recepción")
							: statuses.posted,
					});
					await refresh(cfg.unit, 0);
				})
		);
	}
	function click(key, id) {
		switch (key) {
			case "density":
				compact = root.classList.toggle("bu-compact");
				break;
			case "refresh":
				return run(() => refresh());
			case "tab":
				view = id;
				break;
			case "back":
				view = "balances";
				break;
			case "access":
				view = "access";
				break;
			case "count":
				counts = cfg.balances
					.filter(countable)
					.sort(
						(a, b) =>
							a.item.localeCompare(b.item) || a.warehouse.localeCompare(b.warehouse)
					)
					.map((r) => ({ ...r, count: "" }));
				reason = t("期初复盘", "Segundo conteo inicial");
				view = "count";
				break;
			case "grant":
				return frappe.prompt(
					{
						label: t("经办人", "Responsable"),
						fieldtype: "Link",
						options: "User",
						fieldname: "user",
						reqd: 1,
						get_query: () => ({ filters: { enabled: 1, user_type: "System User" } }),
					},
					({ user }) => run(() => change(user, 1)),
					grant + " · " + esc(cfg.unit),
					t("授权", "Autorizar")
				);
			case "revoke":
				return frappe.confirm(
					esc(cfg.unit + " · " + id) +
						"<br>" +
						t("取消库存授权？", "¿Revocar el acceso?"),
					() => run(() => change(id, 0))
				);
			case "new":
				draft = {
					kind: id,
					ref: "",
					target: "",
					mode: id === "relocate" ? "move" : "keep",
					voucher: "",
					arrival: "",
					cur: cfg.unit.startsWith("BUMX") ? "MXN" : "CNY",
					rows: [],
					token: crypto.randomUUID().replaceAll("-", ""),
				};
				break;
			case "add":
				return run(() => add(Number(id)));
			case "slot":
				return choose(Number(id));
			case "lookup":
				return run(search);
			case "remove":
				draft.rows.splice(Number(id), 1);
				break;
			case "discard":
				if (draft.rows.length || draft.ref)
					return frappe.confirm(t("放弃本次编辑？", "¿Descartar los cambios?"), () => {
						draft = null;
						render();
					});
				draft = null;
				break;
			case "prev":
			case "next":
				return run(() => refresh(cfg.unit, page + (key === "next" ? 1 : -1)));
			case "cost": {
				const row = cfg.balances[Number(id)];
				return frappe.prompt(
					{
						fieldtype: "Data",
						fieldname: "price",
						label: prices.in + " · " + row.cur,
						reqd: 1,
					},
					({ price }) =>
						run(async () => {
							await api("complete_cost", {
								unit: cfg.unit,
								name: row.pending_cost,
								item: row.item,
								price,
							});
							await refresh();
						}),
					esc(row.item + " · " + row.warehouse),
					costAction
				);
			}
			case "reverse": {
				const m = cfg.history.find((r) => r.id === id);
				const msg = m.target
					? t("整单退回，需原发出方确认", "Devolución total sujeta a recepción")
					: t("整单冲回库存及管理账", "Reversión completa de inventario y gestión");
				const fields = [
					{
						fieldtype: "Data",
						fieldname: "reason",
						reqd: 1,
						label: t("原因", "Motivo"),
					},
				];
				const label = voucherLabel(m.kind, m.mode, true);
				if (label)
					fields.push({ fieldtype: "Data", fieldname: "voucher", reqd: 1, label });
				if (m.kind === "relocate" && m.mode === "ship")
					fields.push({
						fieldtype: "Data",
						fieldname: "arrival",
						reqd: 1,
						label: arrival,
					});
				return frappe.prompt(
					fields,
					(values) =>
						run(async () => {
							await api("reverse", {
								unit: cfg.unit,
								name: id,
								version: m.version,
								...values,
							});
							view = m.target ? "pending" : "history";
							await refresh(cfg.unit, 0);
						}),
					esc(msg + " · " + (m.ref || id)),
					reverseLabel(m)
				);
			}
			case "accept":
			case "reject":
			case "cancel": {
				const m = cfg[view].find((r) => r.id === id);
				const msg = {
					accept: t(
						"确认实收并同时更新双方库存和管理账？",
						"¿Confirmar la recepción y registrar inventario y saldos de ambas unidades?"
					),
					cancel: t("撤回交接？", "¿Cancelar el traspaso?"),
					reject: t("拒收这笔交接？", "¿Rechazar el traspaso?"),
				};
				const decide = (receipt = "") =>
					frappe.confirm(
						msg[key] +
							"<br>" +
							esc(
								[m.unit + " → " + m.target, m.voucher, receipt]
									.filter(Boolean)
									.join(" · ")
							) +
							"<br>" +
							m.lines
								.map((l) =>
									esc(
										l.item +
											" · " +
											l.qty +
											" " +
											l.uom +
											" × " +
											l.price +
											" " +
											m.cur
									)
								)
								.join("<br>"),
						() =>
							run(async () => {
								await api("decide", {
									unit: cfg.unit,
									name: id,
									action: key,
									arrival: receipt,
								});
								view = "history";
								await refresh(cfg.unit, 0);
							})
					);
				if (key === "accept" && m.mode === "ship")
					return frappe.prompt(
						{ fieldtype: "Data", fieldname: "arrival", reqd: 1, label: arrival },
						({ arrival }) => decide(arrival),
						t("关联实收", "Vincular recepción"),
						t("核对", "Revisar")
					);
				return decide();
			}
			default:
				return;
		}
		render();
	}
	root.addEventListener("click", (e) => {
		const el = e.target.closest("[data-do]");
		if (el) click(el.dataset.do, el.dataset.key);
	});
	root.addEventListener("paste", (e) => {
		if (e.target.name !== "count") return;
		const text = e.clipboardData.getData("text/plain");
		if (!/[\t\n\r]/.test(text)) return;
		e.preventDefault();
		pasteCounts(text, Number(e.target.dataset.i));
	});
	root.addEventListener("submit", (e) => {
		e.preventDefault();
		if (e.target.matches("[data-search]")) run(search);
		else if (e.target.matches("[data-count]")) saveCounts();
		else submit();
	});
	root.addEventListener("input", ({ target: el }) => {
		if (el.name === "reason") reason = el.value;
		if (el.name === "count") {
			const r = counts[Number(el.dataset.i)];
			r.count = el.value;
			root.querySelector(`[data-delta="${el.dataset.i}"]`).innerHTML = countInfo(r);
		}
		if (el.name === "qty" || el.name === "price") {
			const row = draft.rows[Number(el.dataset.i)];
			row[el.name] = el.value;
			root.querySelector(`[data-preview="${el.dataset.i}"]`).innerHTML = preview(row);
		}
		if (el.name === "cur") draft.cur = el.value;
		if (["ref", "voucher", "arrival"].includes(el.name)) draft[el.name] = el.value;
		if (el.name === "filter") {
			filter = el.value;
			root.querySelector("[data-results]").innerHTML = balances();
		}
	});
	root.addEventListener("change", ({ target: el }) => {
		if (el.name === "dest") draft.target = el.value;
		if (el.name === "mode") {
			draft.mode = el.value;
			draft.voucher = draft.arrival = "";
			render();
		}
		if (el.name === "unit") {
			filter = "";
			if (view === "history") view = "balances";
			run(() =>
				refresh(el.value, 0).catch((e) => {
					el.value = cfg.unit;
					throw e;
				})
			);
		}
	});
	return { refresh };
};
