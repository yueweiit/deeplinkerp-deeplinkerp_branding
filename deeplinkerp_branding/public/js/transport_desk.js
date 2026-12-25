/* Shared renderer for Desk and the offline walkthrough. All business writes go through the adapter. */
(() => {
	"use strict";
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
		);
	const round = (n) => Math.round(n * 1e6) / 1e6;
	const qty = (x) => {
		const n = Number(x || 0);
		return Number.isFinite(n)
			? n.toLocaleString("en-US", { maximumFractionDigits: 6 })
			: String(x);
	};
	const money = (x) =>
		Number(x || 0).toLocaleString("en-US", {
			minimumFractionDigits: 2,
			maximumFractionDigits: 2,
		});
	const modes = ["快递", "空运", "海运", "空运 DDP", "海运 DDP"];
	const transit = ["运输中", "已到港", "清关中", "派送中", "已到厂"];
	const translate = {
		物流跟踪: "Seguimiento de envíos",
		全部: "Todos",
		待我处理: "Mis tareas",
		我发起的物流申请: "Mis solicitudes de logística",
		物流审批: "Aprobaciones de logística",
		未进入追踪: "Sin seguimiento aún",
		审批中: "En revisión",
		已通过: "Aprobado",
		钉钉已通过: "Aprobado en DingTalk",
		钉钉待核对: "Revisar en DingTalk",
		待审批: "En revisión",
		待发货: "Por enviar",
		运输中: "En tránsito",
		运输暂停: "En espera",
		待核算: "Por costear",
		已完成: "Finalizados",
		已到港: "En puerto",
		清关中: "En aduana",
		派送中: "En reparto",
		已到厂: "En destino",
		草稿: "Borrador",
		已作废: "Anulado",
		快递: "Mensajería",
		海运: "Marítimo",
		空运: "Aéreo",
		"海运 DDP": "Marítimo DDP",
		"空运 DDP": "Aéreo DDP",
		待收货: "Por recibir",
		待核对: "Por revisar",
		到货未核实: "Sin verificar",
		已交货代: "Con agente",
		已装柜: "Cargado",
		已放行: "Liberado",
		已提货: "Retirado",
		已签收: "Recibido",
		已退回: "Devuelto",
		已终止: "Terminado",
		异常: "Incidencia",
		COMPLETED: "Aprobado",
		RUNNING: "En revisión",
		TERMINATED: "Terminado",
		REJECTED: "Rechazado",
		Confirmed: "Confirmado",
		Pending: "Pendiente",
		国际快递费: "Mensajería internacional",
		快递附加费: "Recargos de envío",
		清关费: "Despacho aduanal",
		进口税费: "Impuestos de importación",
		当地快递费: "Mensajería local",
		当地配送费: "Entrega local",
		国际海运费: "Flete marítimo internacional",
		国际空运费: "Flete aéreo internacional",
		海运费: "Flete marítimo",
		空运费: "Flete aéreo",
		待确认: "Por confirmar",
		未确认: "Sin confirmar",
		已确认: "Confirmado",
		钉钉: "DingTalk",
		签收待匹配: "Recibido sin orden local",
		已驳回: "Rechazado",
		已撤回: "Retirado",
	};
	const events = {
		request: ["提交申请", "Solicitud enviada"],
		approve: ["批准需求和所选报价", "Aprobar solicitud y cotización elegida"],
		reject: ["驳回", "Devuelta"],
		withdraw: ["撤回", "Retirada"],
		dispatch_saved: ["暂存发货资料", "Datos de envío guardados"],
		shipping_updated: ["补充发货资料", "Datos de envío actualizados"],
		waybill_corrected: ["更正运单号", "Guía corregida"],
		void: ["作废", "Anulada"],
	};
	function balance(d) {
		const left = d.cargo.map((r) => Number(r.qty));
		for (const b of d.packing)
			for (const p of b.items) left[p.index] = round(left[p.index] - p.qty);
		return left;
	}
	const queues = new Map([
		["requests", "requested"],
		["approvals", "to_approve"],
	]);
	function ticketView(root, api, es = false) {
		root.classList.add("itd");
		let env = {},
			d,
			screen = "list",
			returnScreen = "list",
			addressDirty = false,
			pendingRoute,
			inbox = "",
			requestScope = api.user === "Administrator" ? "all" : "mine",
			tab = "",
			query = "",
			modeFilter = "",
			sortBy = "",
			scrollX = 0,
			scrollY = 0,
			oldCount = 0,
			flat = false,
			editing = false,
			rows = [],
			total,
			offset = 0,
			search = "",
			bookQuery = "",
			orders = [],
			orderPicker,
			contacts = [],
			recipients = [],
			inactive = false,
			candidates = [],
			address = {},
			editBox = -1,
			box,
			choice,
			comment = "",
			dispatch = {},
			receiving = [],
			step = 0,
			dirty = false,
			busy = false,
			focus = "",
			currentYear = "follow",
			inspecting,
			listTop = 0,
			changed = false,
			manual = {},
			expanded = new Set(),
			orderFilter = "",
			reviewEntries,
			local = [],
			receiptId;
		const t = (zh, spanish) => (es ? spanish : zh);
		const tr = (k) =>
			es
				? translate[k] || k
				: {
						COMPLETED: "已完成",
						RUNNING: "审批中",
						TERMINATED: "已终止",
						REJECTED: "已驳回",
						Confirmed: "已确认",
						Pending: "待处理",
				  }[k] || k;
		const btn = (label, a, id = "", cl = "") =>
			'<button type="button" class="it-btn ' +
			cl +
			'" data-act="' +
			a +
			'" data-id="' +
			esc(id) +
			'">' +
			esc(label) +
			"</button>";
		const primary = (label, a, i = "") => btn(label, a, i, "it-primary");
		const link = (label, a, i = "") => btn(label, a, i, "it-link");
		const hint = (s) => '<span class="it-sub">' + esc(s) + "</span>";
		const tag = (s, color = "") => '<span class="it-tag ' + color + '">' + esc(s) + "</span>";
		const stack = (a, b) => "<b>" + esc(a || "—") + "</b>" + (b ? hint(b) : "");
		const bar = (heading, actions = "", beside = "") =>
			'<div class="it-bar"><h3>' +
			esc(heading) +
			beside +
			'</h3><div class="it-tools">' +
			actions +
			"</div></div>";
		const card = (body, cl = "") =>
			'<section class="it-section ' + cl + '">' + body + "</section>";
		const grid = (...parts) => '<div class="it-grid">' + parts.join("") + "</div>";
		const field = (label, control) =>
			'<label class="it-field"><span>' + esc(label) + "</span>" + control + "</label>";
		const input = (key, val, ph = "", type = "text", attr = "") =>
			'<input class="it-input" type="' +
			type +
			'" data-bind="' +
			key +
			'" aria-label="' +
			esc(ph || key) +
			'" value="' +
			esc(val) +
			'" placeholder="' +
			esc(ph) +
			'" ' +
			attr +
			">";
		const num = (key, v, ph = "") => input(key, v, ph, "number", 'min="0" step="any"');
		const check = (key, on, label = "") =>
			'<label class="it-check"><input type="checkbox" data-bind="' +
			key +
			'" ' +
			(on ? "checked" : "") +
			(label ? ' aria-label="' + esc(label) + '"' : "") +
			"></label>";
		const select = (key, value, options) =>
			'<select class="it-input" data-bind="' +
			key +
			'" aria-label="' +
			esc(key) +
			'">' +
			options
				.map(
					(k) =>
						'<option value="' +
						esc(k) +
						'" ' +
						(k === value ? "selected" : "") +
						">" +
						esc(tr(k) || "—") +
						"</option>"
				)
				.join("") +
			"</select>";
		const table = (heads, body, cls = "") =>
			'<div class="it-table"><table class="' +
			cls +
			'"><thead><tr>' +
			heads.map((h) => "<th>" + esc(h) + "</th>").join("") +
			"</tr></thead><tbody>" +
			body +
			"</tbody></table></div>";
		const row = (cells, cl = "") =>
			'<tr class="' + cl + '">' + cells.map((c) => "<td>" + c + "</td>").join("") + "</tr>";
		const empty = (s) => '<p class="it-empty">' + esc(s) + "</p>";
		const find = (selector) => root.querySelector(selector);
		const date = (key, v, label) => field(label, input(key, v, label, "date"));
		const fail = (msg) => {
			throw Error(msg);
		};
		const identity = (doc = d) => ({ name: doc.name, modified: doc.modified });
		const post = async (method, data) => {
			const result = await api(method, data, "POST");
			if (!method.startsWith("_contacts.")) changed = true;
			return result;
		};
		const labelItem = t("物料 / 采购订单", "Artículo / Orden");
		const labelQty = t("数量", "Cantidad");
		const labelCompany = t("收货公司", "Empresa receptora");
		const sharedLabel = t("物流共用", "Compartida");
		const labelWeight = t("毛重 (kg)", "Peso bruto (kg)");
		const labelBox = t("箱号", "Caja");
		const back = () => link(t("‹ 返回列表", "‹ Volver"), "back");
		const go = (s, replace = false) => {
			const panel =
				s === "book" ? "contacts" : s === "settings" ? "settings" : inbox || "ledger";
			const switching = api.currentPanel && api.currentPanel() !== panel;
			if (screen === "editor" && ["book", "settings"].includes(s))
				orderPicker = find("[data-orders]");
			if (!["book", "settings"].includes(s)) returnScreen = s;
			screen = s;
			paint(s === "editor" && orderPicker);
			if (s === "editor") orderPicker = null;
			api.showPanel?.(panel, replace);
			if (!switching) root.scrollIntoView({ block: "start" });
		};
		function paging(page, hasMore, act) {
			return (
				'<div class="it-footer">' +
				(page ? btn(t("上一页", "Anterior"), act, -1) : "") +
				hint(String(page + 1)) +
				(hasMore ? btn(t("下一页", "Siguiente"), act, 1) : "") +
				"</div>"
			);
		}

		const overview = (panel = inbox) => panel === "requests" && requestScope !== "mine";
		function requestRows(offset = 0, reset) {
			const panel = reset?.panel ?? inbox;
			return api("_desk.home", {
				view: "combined",
				start: offset,
				tab: overview(panel)
					? requestScope === "dispatch"
						? "dispatch"
						: "all_requests"
					: queues.get(panel) || "",
				year: reset?.year ?? currentYear,
				purchase_order: reset?.purchase_order ?? orderFilter,
				...(reset ? {} : { stage: tab, query, mode: modeFilter, sort: sortBy }),
			});
		}
		// Only reuse a complete result within this Desk view. A page of 350 is not a year.
		const recentYears = new Map();
		function recentRows() {
			const result = recentYears.get(currentYear);
			if (!result || Date.now() - result.at > 120000 || query || orderFilter || sortBy)
				return;
			if (!["", "pending", "transit", "arrived", "returned", "review"].includes(tab)) return;
			const subset = result.rows.filter(
				(r) =>
					(!modeFilter || r.mode === modeFilter) &&
					(!tab || (tab === "review" ? r.review : r.bucket === tab))
			);
			return { ...env, rows: subset, total: subset.length };
		}
		async function loadRows(restore = false, reuse = false, reset) {
			if (changed || restore) recentYears.clear();
			const cached = !inbox && reuse && recentRows();
			const next = cached || (await requestRows(0, reset));
			if (reset) {
				inbox = reset.panel;
				currentYear = reset.year;
				orderFilter = reset.purchase_order;
				query = tab = modeFilter = sortBy = "";
				scrollX = listTop = 0;
				flat = false;
			}
			const whole = !inbox && !query && !orderFilter && !sortBy && !tab && !modeFilter;
			if (!cached && whole) {
				recentYears.delete(currentYear);
				if (next.rows.length === next.total)
					recentYears.set(currentYear, { at: Date.now(), rows: next.rows });
				if (recentYears.size > 3) recentYears.delete(recentYears.keys().next().value);
			}
			morePending = null;
			env = next;
			rows = env.rows;
			total = env.total ?? rows.length;
			api.ready?.(env.cost);
			changed = false;
			if (!restore) {
				expanded.clear();
				scrollY = 0;
			} else {
				while (rows.length < oldCount && rows.length < total) {
					const page = await requestRows(rows.length);
					if (!page.rows.length) break;
					rows.push(...page.rows);
				}
			}
		}
		async function home(reuse = false) {
			await loadRows(false, reuse);
			dirty = false;
			go("list");
		}
		function rememberList() {
			const grid = find("[data-register]");
			if (grid) {
				scrollY = grid.scrollTop;
				scrollX = grid.scrollLeft;
			}
			oldCount = rows.length;
		}
		function purchaseInfo(r, review = false) {
			const linked = r.orders || [
				...new Set((r.cargo || []).map((item) => item.purchase_order).filter(Boolean)),
			];
			const refs = r.purchases || [];
			const lines = refs.map((ref) => {
				const po = ref.orders
					.map((order) => order.name)
					.filter((name) => !linked.includes(name));
				const pending = !ref.orders.length && !linked.length;
				const request = ref.request
					? '<a class="it-link" href="/desk/procurement-sourcing/' +
					  encodeURIComponent(ref.request) +
					  '">' +
					  t("打开采购需求", "Ver solicitud") +
					  "</a>"
					: "";
				return (
					'<div class="it-order">' +
					esc(t("钉钉采购支出 ", "Solicitud DingTalk ") + ref.number) +
					(po.length ? hint(t("来源订单 ", "Orden de origen ") + po.join(" · ")) : "") +
					(pending
						? hint(
								t("ERP 订单未生成", "Sin orden ERP") +
									(ref.demand_pending
										? t(" · 需求待审批", " · Solicitud por aprobar")
										: ref.review
										? t(" · 待复核", " · Por revisar")
										: "")
						  )
						: "") +
					request +
					"</div>"
				);
			});
			if (linked.length)
				lines.unshift(
					linked
						.map((name) =>
							review
								? btn(name, "reviewOrder", name, "it-link it-order-link")
								: orderLink(name)
						)
						.join(" · ")
				);
			return lines.join("");
		}

		function recipientInfo(value) {
			if (!value?.trim()) return "";
			// Saved contacts start with name and phone. Older packing sheets use labelled lines.
			const parts = value
				.split(/\r?\n| · /)
				.map((s) => s.trim())
				.filter(Boolean);
			const contact = parts.find((s) => /^(联系人|收件人|contacto?|attn)\s*[:：]/i.test(s));
			const phone = parts.find((s) =>
				/^(联系电话|电话|手机|tel(?:éfono)?\.?|phone)\s*[:：]/i.test(s)
			);
			const street = parts.find((s) =>
				/^(?:.{0,12}地址\d*|direcci[oó]n|address)\s*[:：]/i.test(s)
			);
			const brief = contact
				? [contact, phone].filter(Boolean).map((s) => s.replace(/^[^:：]+[:：]\s*/, ""))
				: parts.slice(0, 3);
			if (contact && street) brief.push(street);
			return (
				'<details class="it-recipient"><summary>' +
				esc(t("收件信息", "Destinatario")) +
				"<span>" +
				esc(brief.join(" · ")) +
				"</span></summary><div>" +
				esc(value) +
				"</div></details>"
			);
		}
		function detailRows(r, i, actions = "") {
			const goods = r.detail || [];
			const origin = goods[0]?.origin;
			const title =
				origin === "oa"
					? t("钉钉物流", "Envío DingTalk")
					: origin === "cost"
					? t("核算物料", "Partidas del lote")
					: t("本票货物", "Artículos del envío");
			const boxed = goods.some((g) => g.box);
			const linked = goods.some((g) => g.demand || g.supplier);
			const assigned = goods.some((g) => g.project || g.department || g.purpose);
			const receiving = goods.some((g) => g.received > 0 || g.draft > 0);
			const ordered = goods.some((g) => g.order_qty > 0);
			const recipient = goods.some((g) => g.company || g.receiver) || r.company;
			const measured = goods.some((g) => g.weight > 0 || g.volume > 0);
			const heading = goods.length ? esc(title + " · " + goods.length) : "";
			const kit =
				goods.length === 2 && goods[0].kit && goods[0].kit === goods[1].kit
					? tag(
							t(
								"两件组成 " + qty(goods[0].kit) + " 套",
								"Componentes de " + qty(goods[0].kit) + " kit(s)"
							)
					  )
					: "";
			return (
				(heading || actions
					? '<div class="it-goods-title">' + heading + kit + actions + "</div>"
					: "") +
				(goods.length
					? table(
							[
								labelItem,
								t("名称 / 规格", "Nombre / Modelo"),
								...(linked
									? [t("供应商 / 采购需求", "Proveedor / Solicitud")]
									: []),
								labelQty,
								...(ordered ? [t("订单已入库 / 订购", "Recibido / Pedido")] : []),
								...(receiving ? [t("已收 / 草稿", "Recibido / Borrador")] : []),
								...(boxed ? [labelBox] : []),
								...(measured ? [t("重量 / 体积", "Peso / Volumen")] : []),
								...(recipient ? [columnName("consignee")] : []),
								...(assigned ? [t("项目 / 用途", "Proyecto / Uso")] : []),
							],
							goods
								.map((g) =>
									row([
										stack(g.item, g.order_ref) +
											(editing && g.order
												? hint(g.order)
												: orderLink(g.order)),
										stack(g.description || g.spec, g.description && g.spec) +
											(g.spanish ? hint(g.spanish) : "") +
											(g.images?.length && i !== undefined
												? api.thumbnail(g.images, i)
												: ""),
										...(linked
											? [
													esc(g.supplier) +
														(g.demand
															? '<a class="it-order-link" href="/desk/procurement-sourcing/' +
															  encodeURIComponent(g.demand) +
															  '">' +
															  esc(
																	distinct(
																		g.demand,
																		g.demand_title
																	)
															  ) +
															  "</a>" +
															  (g.required_on
																	? hint(
																			t(
																				"需求日期 ",
																				"Fecha requerida "
																			) + g.required_on
																	  )
																	: "")
															: ""),
											  ]
											: []),
										esc(
											g.qty == null || g.qty === ""
												? "—"
												: qty(g.qty) + " " + (g.unit || "")
										),
										...(ordered
											? [
													g.order_qty
														? esc(
																qty(g.order_received || 0) +
																	" / " +
																	qty(g.order_qty)
														  )
														: "—",
											  ]
											: []),
										...(receiving
											? [
													esc(
														qty(g.received) +
															" / " +
															qty(g.draft) +
															" " +
															(g.unit || "")
													),
											  ]
											: []),
										...(boxed ? [esc(g.box)] : []),
										...(measured
											? [
													esc(
														distinct(
															g.weight > 0 && qty(g.weight) + " kg",
															g.volume > 0 && qty(g.volume) + " m³"
														)
													),
											  ]
											: []),
										...(recipient
											? [esc(distinct(g.receiver, g.company || r.company))]
											: []),
										...(assigned
											? [esc(distinct(g.project, g.department, g.purpose))]
											: []),
									])
								)
								.join("")
					  )
					: hint(
							t("本票暂无可查看的货品明细", "Sin partidas visibles para este envío")
					  )) +
				recipientInfo(r.destination) +
				(r.matches?.length
					? hint(t("同号待核对：", "Verificar coincidencias: ") + r.matches.join(" / "))
					: "") +
				(r.status && r.scan ? scanView(r.status, r.scan) : "")
			);
		}

		const settingsKey = "dlp.international.columns.v1." + (api.user || "");
		let prefs = {};
		try {
			prefs = JSON.parse(window.localStorage?.getItem(settingsKey) || "{}");
		} catch {
			/* Storage may be unavailable in private browsing. */
		}
		function rememberColumns() {
			try {
				window.localStorage?.setItem(settingsKey, JSON.stringify(prefs));
			} catch {
				/* Keep preferences in memory when browser storage is unavailable. */
			}
		}
		const labels = {
			tracking: ["运单号 / 柜号", "Guía / Contenedor", 244],
			mode: ["方式", "Modo", 88],
			summary: ["货物 / 规格", "Mercancía / Modelo", 245],
			approval_progress: ["审批进度", "Aprobación", es ? 132 : 102],
			node: ["物流进度", "Seguimiento", es ? 136 : 116],
			company: ["收货公司", "Destinatario", 146],
			departure: ["发运日期", "Salida", 138],
			service: ["承运 / 路线", "Transporte / Ruta", 196],
			load: ["装箱 / 重量", "Carga / Peso", 186],
			consignee: ["收件 / 归属", "Destino / Área", 188],
			fare: ["运费 / 来源", "Flete / Fuente", es ? 218 : 182],
			arrival: ["到达日期", "Llegada", es ? 162 : 134],
			boxes: ["箱数", "Cajas", 76],
			gross_kg: ["毛重 kg", "Peso kg", 96],
			handoff_on: ["交货代", "Entrega al agente"],
			departed_on: ["实际发货", "Salida real"],
			eta: ["预计到厂", "Llegada prevista"],
			delivered_on: ["实际到厂", "Llegada real"],
			days: ["运输天数", "Días", 88],
			carrier: ["承运商", "Transportista"],
			forwarder: ["货代", "Agente"],
			order: ["采购订单 / 需求", "Orden / Solicitud", 226],
			supplier: ["供应商", "Proveedor", 190],
			purchase_refs: ["钉钉采购审批", "Compra DingTalk", 207],
			project: ["项目 / 部门", "Proyecto / Área", 158],
			receiver: ["收件人", "Receptor"],
			origin: ["发货地", "Origen", 185],
			destination: ["收货地址", "Destino", 254],
			depart_on: ["预计发货", "Salida prevista"],
			net_kg: ["净重 kg", "Peso neto kg"],
			volume: ["体积 m³", "Volumen m³"],
			bill: ["提单号", "B/L", 174, "sea"],
			vessel: ["船名航次", "Buque / Viaje", 158, "sea"],
			container_type: ["柜型", "Tipo", 90, "sea"],
			booked_on: ["订柜日期", "Reserva", 118, "sea"],
			seal: ["封号", "Sello", 120, "sea"],
			loaded_on: ["装柜日期", "Carga", 118, "sea"],
			port_from: ["起运港", "Puerto de origen", 148, "sea"],
			port_to: ["目的港", "Puerto destino", 148, "sea"],
			eta_port: ["预计到港", "ETA puerto", 118, "sea"],
			arrived_on: ["实际到港", "ATA puerto", 118, "sea"],
			free_days: ["免柜期", "Días libres", 96, "sea"],
			picked_on: ["提柜日期", "Retiro", 118, "sea"],
			customs_agent: ["清关代理", "Agente aduanal", 142, "sea"],
			flight: ["航班", "Vuelo", 110, "air"],
			air_bill: ["航空提单号", "Guía aérea", 152, "air"],
			airport_from: ["起飞机场", "Aeropuerto de salida", 162, "air"],
			airport_to: ["目的机场", "Aeropuerto de destino", 170, "air"],
			chargeable_kg: ["计费重量 kg", "Peso facturable", 130, "air"],
			place: ["当前位置", "Ubicación", 164, "express"],
			latest: ["最新轨迹", "Último evento", 236, "tracking"],
			signed_on: ["签收时间", "Entrega", 132],
			ddp_terms: ["包税包清关范围", "Cobertura DDP", 184, "ddp"],
			ddp_fee: ["包干费用", "Tarifa DDP", 120, "ddp"],
			ddp_extra: ["额外费用", "Extras DDP", 120, "ddp"],
			total: ["台账运费", "Flete registrado", 136],
			currency: ["币种", "Moneda", 82],
			oa_freight: ["钉钉申请运费", "Flete solicitado", 142],
			freight: ["核算实际运费", "Flete real", 138],
			estimate: ["预估运费", "Flete previsto"],
			unit_price: ["单价 CNY/kg", "CNY/kg"],
			insurance: ["保费 CNY", "Seguro CNY"],
			pickup_fee: ["提货费 CNY", "Recogida CNY"],
			customs: ["清关费", "Despacho"],
			tax: ["税费", "Impuestos"],
			misc_fee: ["其他费用 CNY", "Otros CNY"],
			ocean_fee: ["海运费 USD", "Flete USD", 125, "sea"],
			extra_fee: ["运杂费 CNY", "Extras CNY", 125, "sea"],
			legacy_freight: ["原表运杂费", "Flete original", 165, "sea"],
			approval_no: ["钉钉审批号", "Folio DingTalk", 204],
			oa_status: ["钉钉审批", "Estado en DingTalk", 156],
			stage: ["ERP 单据状态", "Estado ERP"],
			purchasing: ["采购状态", "Compra"],
			receiving: ["已收行数", "Recibido"],
			cost: ["核算状态", "Costeo"],
			invoice: ["发票号", "Factura", 154],
			images: ["图片", "Fotos", 80],
			memo: ["备注", "Notas", 220],
			origin_label: ["来源", "Fuente", 168],
			item: ["物料编码", "Código", 138],
			spanish: ["西语名称", "Nombre en español", 180],
			qty: ["数量", "Cantidad", 92],
			unit: ["单位", "Unidad", 80],
			box: ["箱号", "Caja", 95],
		};
		const leading = ["tracking", "mode", "summary", "approval_progress", "node"];
		const pinned = (k) => prefs[k]?.fixed ?? k === "tracking";
		const compact = ["departure", "service", "load", "consignee", "fare"];
		const followColumns = [
			"latest",
			"order",
			"departure",
			"arrival",
			"load",
			"service",
			"consignee",
			"fare",
		];
		const following = () => !inbox && currentYear === "follow";
		const pastArrival = (date) => date < (env.mexico_today || env.today);
		const sku = ["item", "qty", "unit", "box", "spanish"];
		const requestColumns = [
			"name",
			"summary",
			"company",
			"mode",
			"depart_on",
			"approval_progress",
			"node",
			"action",
		];
		const requestLabels = {
			name: ["申请单号", "Solicitud", 178],
			applicant: ["申请人", "Solicitante", 148],
			action: ["操作", "Acción", es ? 138 : 98],
		};
		const columnName = (k) =>
			k === "latest" && following()
				? t("最新轨迹 / 提示", "Último evento / Aviso")
				: t(...(labels[k] || requestLabels[k]));
		const fieldTitle = (k) =>
			labels[k]
				? columnName(k)
				: {
						tax_currency: t("税费币种", "Moneda de impuestos"),
						ddp_fee_currency: t("包干币种", "Moneda DDP"),
						ddp_extra_currency: t("附加费币种", "Moneda extra DDP"),
						company_hint: labelCompany,
						customs_currency: t("清关币种", "Moneda de despacho"),
						status: t("跟进状态", "Estado"),
						number: columnName("tracking"),
						description: t("货物描述", "Descripción"),
						order_ref: t("采购订单号", "Orden de compra"),
						pickup_status: t("提货状态", "Estado de retiro"),
						factory_entry: t("原表到厂日期", "Llegada original"),
						factory_note: t("原表到厂备注", "Nota de llegada"),
						eta_mx: t("预计到墨西哥", "ETA México"),
						arrived_mx: t("实际到墨西哥", "ATA México"),
				  }[k] ||
				  env.editor?.template_fields?.[k] ||
				  k;
		const minWidth = (k) => (k === "tracking" ? 244 : k === "approval_no" ? 204 : 66);
		const width = (k) => Math.max(minWidth(k), prefs[k]?.width || labels[k][2] || 126);
		const recordKey = (r) => r.key || r.name;
		const numeric = new Set([
			"qty",
			"gross_kg",
			"boxes",
			"days",
			"net_kg",
			"volume",
			"total",
			"unit_price",
			"estimate",
			"freight",
			"oa_freight",
			"insurance",
			"pickup_fee",
			"misc_fee",
			"ocean_fee",
			"extra_fee",
			"chargeable_kg",
			"tax",
			"customs",
		]);
		function applicable(k) {
			if (!following() && [...compact, "arrival", "purchase_refs", "oa_freight"].includes(k))
				return false;
			if (sku.includes(k)) return flat;
			const group = labels[k][3];
			if (!modeFilter || !group || (following() && k === "latest")) return true;
			return {
				air: modeFilter.startsWith("空运"),
				sea: modeFilter.startsWith("海运"),
				tracking: modeFilter === "快递" || modeFilter.endsWith("DDP"),
				express: modeFilter === "快递",
				ddp: modeFilter.endsWith("DDP"),
			}[group];
		}
		function visible(k) {
			if (!applicable(k)) return false;
			if (k === "tracking" || sku.includes(k)) return true;
			const group = labels[k][3];
			const choice = prefs[k]?.[modeFilter && group ? "mode" : "show"];
			if (choice != null) return choice;
			if (following()) {
				if (k === "order")
					return rows.some(
						(r) =>
							r.order ||
							r.supplier ||
							r.orders?.length ||
							r.purchases?.length ||
							r.purchase_refs ||
							(env.cost && (r.batch || r.cost_reference))
					);
				if (k === "fare") return rows.some((r) => freightLines(r).length);
				return leading.includes(k) || followColumns.includes(k);
			}
			return !group || !!modeFilter;
		}
		function columnMenu() {
			const options = Object.keys(labels).filter(applicable);
			return (
				'<details class="it-columns"><summary>' +
				t("显示与固定列", "Columnas y fijación") +
				'</summary><div class="it-column-picker"><div class="it-col-head"><span>' +
				t("显示列", "Mostrar") +
				"</span><span>" +
				t("固定", "Fijar") +
				"</span></div>" +
				options
					.map((k) => {
						const name = esc(columnName(k)),
							shown = visible(k);
						return (
							'<div class="it-col-choice"><label><input type="checkbox" data-col="' +
							k +
							'"' +
							(shown ? " checked" : "") +
							(k === "tracking" || sku.includes(k) ? " disabled" : "") +
							">" +
							name +
							'</label><label><input type="checkbox" data-fix="' +
							k +
							'" aria-label="' +
							t("固定 ", "Fijar ") +
							name +
							'"' +
							(shown && pinned(k) ? " checked" : "") +
							"></label></div>"
						);
					})
					.join("") +
				'<div class="it-col-actions">' +
				link(t("取消全部固定", "Desfijar todo"), "unpin") +
				btn(t("恢复默认", "Restablecer"), "resetCols") +
				"</div></div></details>"
			);
		}
		function orderLink(name, label = name) {
			return name
				? '<a class="it-order-link" href="/desk/purchase-order/' +
						encodeURIComponent(name) +
						'">' +
						esc(label) +
						"</a>"
				: "";
		}
		const referenceOnly = (r) =>
			r.shared_approval ||
			r.split ||
			r.differences?.tracking ||
			["guide", "shared"].includes(r.oa_receipt?.problem);
		function historyButton(r, i, compact = false) {
			if (!env.cost || !r.key || !r.approval_no || !(r.batch || r.cost_reference)) return "";
			const refs = r.purchase_refs?.split(" / ") || [];
			const review = referenceOnly(r) && !r.purchase_checked;
			if (!compact) return link(t("采购单", "Compras"), "purchaseHistory", i);
			if (review)
				return link(
					t("待核对 · 查看参考", "Por verificar · Referencia"),
					"purchaseHistory",
					i
				);
			const label =
				r.purchase_checked === "partial"
					? t("部分关联", "Vínculo parcial")
					: t("历史采购单", "Compra histórica");
			if (refs.length)
				return (
					link(refs[0], "purchaseHistory", i) +
					hint(
						distinct(
							label +
								(refs.length > 1
									? t(" · 共 ", " · ") + refs.length + t(" 张", " órdenes")
									: ""),
							r.supplier
						)
					)
				);
			return following()
				? stack(
						r.supplier || t("单号待核", "Folio pendiente"),
						r.supplier && t("单号待核", "Folio pendiente")
				  )
				: link(t("核对采购来源", "Verificar compra"), "purchaseHistory", i);
		}
		async function purchaseHistory(r) {
			const rail = showRail(
				t("采购单", "Órdenes de compra") + " · " + (r.tracking || r.approval_no),
				'<div data-history aria-live="polite">' +
					t("正在读取 ERP 采购原单…", "Buscando compras en ERP…") +
					"</div>",
				"it-purchases"
			);
			const host = rail.querySelector("[data-history]");
			const states = {
				pending: tr("审批中"),
				approved: tr("已通过"),
				rejected: tr("已驳回"),
				terminated: tr("已终止"),
				unknown: t("待核对", "Por verificar"),
			};
			const price = (value, currency, unit = false) =>
				value == null || value === ""
					? "—"
					: esc([currency, unit ? qty(value) : money(value)].filter(Boolean).join(" "));
			function original(o, index) {
				if (o.unavailable)
					return card(
						stack(o.number, t("原单待核对或无查看权限", "Sin acceso o por verificar"))
					);
				const links = o.documents
					.map((d) => orderLink(d.name) + " " + esc(d.status))
					.join(" · ");
				const receipts = [...new Set(o.documents.flatMap((d) => d.receipts))]
					.map(
						(name) =>
							'<a href="/desk/purchase-receipt/' +
							encodeURIComponent(name) +
							'">' +
							esc(name) +
							"</a>"
					)
					.join(" · ");
				const facts = [
					[t("申请人", "Solicitante"), esc(o.applicant || "—")],
					[t("申请日期", "Fecha"), esc(o.date?.slice(0, 10) || "—")],
					[t("ERP 采购订单", "Orden ERP"), links],
					[t("订单关联入库单", "Recepciones de la orden"), receipts],
				];
				return (
					'<details class="it-history"' +
					(index ? "" : " open") +
					"><summary>" +
					"<strong>" +
					esc(o.number) +
					"</strong>" +
					tag(
						t("钉钉 · ", "DingTalk · ") + states[o.state],
						o.state === "approved" ? "green" : "neutral"
					) +
					"<b>" +
					price(o.amount, o.currency) +
					"</b></summary>" +
					'<div class="it-history-meta">' +
					facts
						.map(
							([title, value]) =>
								"<div>" +
								hint(title) +
								(value || t("未见关联", "Sin vínculo visible")) +
								"</div>"
						)
						.join("") +
					"</div>" +
					'<div class="it-dock-actions"><span>' +
					t("原单明细", "Artículos") +
					" · " +
					o.items.length +
					(o.packing_lines
						? t("　装箱单引用 ", " · Empaque ") + o.packing_lines + t(" 行", " líneas")
						: "") +
					"</span>" +
					(o.url
						? '<a class="it-link" href="' +
						  esc(o.url) +
						  '">' +
						  t("钉钉原单", "Original en DingTalk") +
						  " ↗</a>"
						: "") +
					"</div>" +
					(o.missing.length
						? '<p class="it-check">' +
						  t(
								"装箱单中以下编码未在这张采购单找到，请核对",
								"Códigos de empaque no encontrados en esta orden"
						  ) +
						  "　" +
						  esc(o.missing.join("、")) +
						  "</p>"
						: "") +
					table(
						[
							t("物料编码", "Código"),
							t("名称 / 规格", "Artículo / Modelo"),
							t("原单数量", "Cantidad pedida"),
							t("单价", "Precio"),
							t("金额", "Importe"),
						],
						o.items
							.map((g) =>
								row(
									[
										esc(g.item_code || "—") +
											(g.on_shipment
												? hint(t("本票同编码", "Mismo código en el envío"))
												: ""),
										stack(g.item_name, g.specification),
										g.qty == null
											? "—"
											: esc(qty(g.qty) + " " + (g.uom || "")),
										price(g.rate, g.currency || o.currency, true),
										price(g.amount, g.currency || o.currency),
									],
									g.on_shipment ? "it-present" : ""
								)
							)
							.join("")
					) +
					"</details>"
				);
			}
			try {
				const perf = host.ownerDocument?.defaultView?.performance;
				const started = perf?.now();
				const data = await api("_procurement.history", { key: r.key });
				if (!data.orders.length) {
					host.innerHTML = empty(
						t(
							"未找到明确的采购单号，请核对钉钉原单或装箱单。",
							"Sin orden identificada. Revisa DingTalk o la lista de empaque."
						)
					);
					return;
				}
				const note = data.note && t(data.note.zh, data.note.es);
				host.innerHTML =
					(note ? '<p class="it-check">' + esc(note) + "</p>" : "") +
					(data.review
						? '<p class="it-check">' +
						  t(
								"多票共用审批或运单号不一致，以下仅供参考。",
								"Folio compartido o guía distinta. Solo como referencia."
						  ) +
						  "</p>"
						: "") +
					'<div class="it-dock-actions"><b>' +
					(data.recorded
						? t("ERP 历史采购单", "Compras históricas del ERP")
						: t("采购原单", "Solicitudes de compra")) +
					" · " +
					data.orders.length +
					"</b>" +
					tag(t("物流 · ", "Envío · ") + tr(r.node || "—")) +
					"</div>" +
					hint(
						t(
							"旧审批包含采购入库。这里显示原单数量和金额，仅供查阅。",
							"El flujo anterior incluye la recepción. Cantidades e importes originales. Solo lectura."
						)
					) +
					data.orders.map(original).join("");
				if (perf)
					console.info("[Logistics] purchase (ms)", Math.round(perf.now() - started));
			} catch {
				host.innerHTML = empty(
					t(
						"无法读取采购原单，请核对权限或刷新重试。",
						"No se pudo abrir la compra. Revisa el acceso o vuelve a intentar."
					)
				);
			}
		}
		function approvalBadge(r) {
			const value = r.approval_progress;
			if (!value)
				return following() ? hint(t("无审批记录", "Sin aprobación registrada")) : "—";
			const color = ["已通过", "钉钉已通过"].includes(value)
				? "green"
				: ["待审批", "审批中", "已驳回", "待核对", "钉钉待核对"].includes(value)
				? "warm"
				: "neutral";
			return tag(tr(value), color);
		}
		function shippingStatus(r) {
			// An inactive DingTalk record can close the register without a physical movement.
			return ["已终止", "已驳回"].includes(r.node) ? "" : r.node || r.stage;
		}
		function feeStatus(r) {
			if (!r.cost_draft && !r.batch && !r.cost_reference) return "";
			if (r.cost === "Confirmed") return t("已核算", "Costeado");
			if (r.cost_draft || (r.has_voucher === false && r.fee_recorded === false))
				return t("待补费用与凭证", "Faltan gastos y comprobantes");
			if (r.fee_recorded === false) return t("待补费用", "Faltan gastos");
			if (r.has_voucher === false) return t("待补凭证", "Faltan comprobantes");
			return t("待核算", "Por costear");
		}
		const waiting = (r) =>
			r.node === "已签收" && (r.arrival_revision || r.international) && !r.delivered_on;
		function progressHeader(r) {
			return (
				'<span class="it-progress">' +
				columnName("approval_progress") +
				" " +
				approvalBadge(r) +
				"　" +
				columnName("node") +
				" " +
				tag(tr(shippingStatus(r)) || "—") +
				(waiting(r) ? " " + tag(t("待确认到厂", "Falta confirmar llegada"), "warm") : "") +
				(feeStatus(r)
					? "　" + tag(feeStatus(r), r.cost === "Confirmed" ? "green" : "warm")
					: "") +
				"</span>"
			);
		}
		function nodeButton(r, i) {
			if (r.node === "未进入追踪") return tag(tr(r.node), "neutral");
			if (!shippingStatus(r)) return "—";
			const state =
				r.node === "运输暂停"
					? "warm"
					: r.bucket === "arrived"
					? "green"
					: r.bucket === "transit"
					? "blue"
					: ["review", "returned"].includes(r.bucket)
					? "warm"
					: "grey";
			const detail = r.oa_receipt?.shortage
				? t("收货差异", "Diferencia")
				: r.oa_receipt?.problem
				? t("收货待核", "Verificar entrega")
				: r.review && !r.oa_receipt && r.node !== "待核对"
				? t("关联待核", "Revisar vínculo")
				: feeStatus(r) ||
				  (r.oa_receipt?.received
						? r.signed_on || t("钉钉确认", "DingTalk")
						: r.forwarder_track?.error && r.forwarder_track.error !== "pending"
						? t("暂无货代轨迹", "Sin eventos del agente")
						: "");
			const title = waiting(r) ? t("签收 · 待到厂", "Falta recibir") : tr(shippingStatus(r));
			return btn(title, "timeline", i, "it-node " + state) + (detail ? hint(detail) : "");
		}
		const dispatchLabel = (r) =>
			r.stage === "待发货"
				? t("登记发货", "Registrar salida")
				: t("补充资料", "Editar envío");
		const dispatchLink = (r, i) =>
			btn(dispatchLabel(r), "open", i, "it-link it-dispatch-link");
		function guideNote(r, i) {
			if (r.draft_tracking) return hint(t("暂存 · ", "Borrador · ") + r.draft_tracking);
			if (inbox) return hint(r.tracking || r.created_on);
			if (r.can_dispatch && !r.tracking) return dispatchLink(r, i);
			if (!r.approval_no) return hint(r.tracking ? r.name : r.origin_label);
			const approval =
				r.batch || r.oa_link ? link(r.approval_no, "open", i) : esc(r.approval_no);
			return '<span class="it-sub">' + tr("钉钉") + " · " + approval + "</span>";
		}
		function latestCell(r) {
			const receipt = r.oa_receipt;
			if (receipt?.problem)
				return stack(receiptReason(receipt), t("钉钉收货记录", "Recepción en DingTalk"));
			if (receipt?.shortage)
				return stack(
					t("采购入库待核对", "Verificar entrada de compra"),
					[receipt.purchase_note, t("收货差异", "Diferencia")]
						.filter(Boolean)
						.join(" · ")
				);
			const scan = r.forwarder_track || r.dhl;
			const e = scan?.latest;
			if (e) {
				const event = r.forwarder_track
					? t(e.text, e.spanish || e.text)
					: dhlLabels[e.type]
					? t(...dhlLabels[e.type])
					: e.text;
				const when = e.occurred_on || e.time?.replace("T", " ").slice(5, 16);
				if (e.place && event === tr(r.node) && !scan.stale)
					return stack(e.place, [when, scan.provider].filter(Boolean).join(" · "));
				return stack(
					event?.split("\n")[0],
					[
						when,
						e.place || scan.provider,
						scan.stale && t("上次记录", "Último registro"),
					]
						.filter(Boolean)
						.join(" · ")
				);
			}
			if (r.draft_tracking)
				return stack(
					t("单号已暂存", "Guía guardada"),
					t("待确认发货", "Salida pendiente")
				);
			if (r.latest) return stack(r.latest, r.place);
			if (!r.tracking)
				return stack(
					t("待补运单号", "Falta guía"),
					r.depart_on && t("预计发货 ", "Salida prevista ") + r.depart_on
				);
			if (r.loaded_on || r.handoff_on)
				return stack(
					tr(r.loaded_on ? "已装柜" : "已交货代"),
					[r.loaded_on || r.handoff_on, r.forwarder].filter(Boolean).join(" · ")
				);
			return esc(
				scan?.error === "pending"
					? t("等待首次查询", "Primera consulta pendiente")
					: t("暂无承运商轨迹", "Sin eventos del transportista")
			);
		}
		function logisticsValue(r, key) {
			if (key === "status") return r.working?.status ?? r.excel?.fields?.status;
			if (key === "company_hint") return r.company ?? r.company_hint;
			return r[key] ?? r.excel?.fields?.[key];
		}
		const distinct = (...values) => [...new Set(values.filter(Boolean))].join(" · ");
		function freightLines(r) {
			// These are different views of a freight charge, never components to add together.
			const groups = new Map();
			for (const [key, source] of [
				["freight", t("实际", "Real")],
				["total", t("台账", "Registro")],
				["ddp_fee", t("包干", "DDP")],
				["estimate", t("暂估", "Estimado")],
				["oa_freight", t("申请", "Solicitud")],
				["quote_amount", t("报价", "Cotización")],
			]) {
				const value = r[key];
				if (value == null || String(value).trim() === "") continue;
				const currency =
					(key === "total"
						? r.currency
						: key === "quote_amount"
						? r.quote_currency
						: r[key + "_currency"]) || t("币种待核", "Sin moneda");
				const id = qty(value) + " " + (currency === "RMB" ? "CNY" : currency);
				if (key === "ddp_fee" && groups.has(id)) continue;
				if (!groups.has(id))
					groups.set(id, { price: qty(value) + " " + currency, sources: [] });
				groups.get(id).sources.push(source);
			}
			return [...groups.values()].map(
				({ price, sources }) => sources.join("/") + " " + price
			);
		}
		function loadParts(r) {
			const main = distinct(
				r.boxes > 0 && qty(r.boxes) + t(" 箱", " cajas"),
				r.gross_kg > 0 && qty(r.gross_kg) + " kg"
			);
			const note = distinct(
				r.chargeable_kg > 0 && t("计费 ", "Fact. ") + qty(r.chargeable_kg) + " kg",
				r.volume > 0 && qty(r.volume) + " m³",
				r.declared_kg > 0 &&
					![Number(r.gross_kg), Number(r.chargeable_kg)].includes(
						Number(r.declared_kg)
					) &&
					t("申请 ", "Sol. ") + qty(r.declared_kg) + " kg",
				r.net_kg > 0 && t("净 ", "Neto ") + qty(r.net_kg) + " kg"
			);
			return [main, note].filter(Boolean);
		}
		function compactCell(r, k, g) {
			let lines;
			if (k === "fare") {
				lines = freightLines(r);
				if (referenceOnly(r))
					lines.unshift(t("归属待核 · 仅供参考", "Por verificar · Referencia"));
			} else if (k === "departure") {
				const key = ["departed_on", "loaded_on", "handoff_on", "depart_on"].find(
					(name) => r[name]
				);
				const days = r.days != null && r.days !== "" && qty(r.days) + t(" 天", " días");
				lines = key ? [r[key], distinct(columnName(key), days)] : [];
			} else if (k === "load") {
				lines = loadParts(r);
			} else if (k === "service") {
				lines = [
					distinct(r.forwarder, r.carrier),
					distinct(
						r.vessel || r.flight,
						r.airport_to ||
							r.port_to ||
							(r.region && t("目的地 ", "Destino ") + r.region) ||
							(r.origin && t("起运 ", "Origen ") + r.origin)
					),
				];
			} else {
				lines = [
					g?.receiver || r.receiver || r.detail?.[0]?.receiver,
					distinct(
						g?.company || r.companies?.join(" / ") || r.company,
						g?.project || g?.department || r.project
					),
				];
			}
			lines = lines.filter(Boolean);
			if (!lines.length)
				return hint(
					{
						fare: t("待补运费", "Flete pendiente"),
						load: t("待补装箱", "Carga pendiente"),
						departure: t("发运待核", "Salida por verificar"),
						service: t("承运待定", "Por definir"),
						consignee: t("收件待核", "Destino por verificar"),
					}[k]
				);
			return (
				'<div class="it-compact" title="' +
				esc(lines.join(" · ")) +
				'">' +
				stack(lines[0], lines.slice(1).join(" · ")) +
				"</div>"
			);
		}
		function cell(r, i, k, g) {
			if (compact.includes(k)) return compactCell(r, k, g);
			switch (k) {
				case "applicant":
					return esc(r.applicant || "—");
				case "action":
					if (r.can_dispatch) return dispatchLink(r, i);
					if (inbox === "approvals" && env.admin)
						return link(t("代审批", "Suplencia"), "open", i);
					return link(
						inbox === "approvals"
							? t("去审批", "Revisar")
							: r.stage === "草稿" && r.international && r.mine && env.create
							? t("编辑", "Editar")
							: t("查看", "Ver"),
						"open",
						i
					);
				case "name":
				case "tracking": {
					const open = expanded.has(recordKey(r));
					const source = r.shared_approval
						? t("共用钉钉审批", "DingTalk compartido")
						: tr("钉钉");
					const title = r.approval_no
						? [source, tr(r.oa_status), r.approval_no].filter(Boolean).join(" · ")
						: r.tracking || r.name;
					const missing = !r.tracking && !r.excel && r.batch && r.approval_no;
					const guide = inbox
						? link(r.name, "open", i)
						: missing && r.tracking_ref
						? link(t("补运单号", "Añadir guía"), "editOne", i)
						: link(
								missing ? t("暂无单号", "Sin guía") : r.tracking || r.name,
								r.tracking && (r.key || hasCarrierTimeline(r) || r.oa_receipt)
									? "timeline"
									: "open",
								i
						  );
					return (
						'<div class="it-guide"><button type="button" class="it-btn it-link it-expand" data-act="expand" data-id="' +
						i +
						'" aria-expanded="' +
						open +
						'" aria-label="' +
						esc(t("本票货物 ", "Artículos del envío ") + r.name) +
						'">' +
						(open ? "▾" : "▸") +
						'</button><div title="' +
						esc(title) +
						'">' +
						guide +
						guideNote(r, i) +
						"</div></div>"
					);
				}
				case "mode":
					return esc(tr(r.mode) || "—");
				case "approval_progress":
					return approvalBadge(r);
				case "node":
					return nodeButton(r, i);
				case "latest":
					if (following()) return latestCell(r);
					break;
				case "arrival": {
					if (!r.arrival)
						return hint(
							r.bucket === "pending"
								? tr("待发货")
								: r.review
								? t("收货待核", "Entrega por verificar")
								: t("暂无预报", "Sin previsión")
						);
					const estimated = ["eta", "eta_port"].includes(r.arrival_key);
					const late = estimated && pastArrival(r.arrival);
					const label =
						r.arrival_key === "arrived_on" && r.mode?.startsWith("空运")
							? t("实际落地", "Aterrizaje real")
							: columnName(r.arrival_key);
					return stack(r.arrival, label + (late ? t(" · 已过期", " · Vencida") : ""));
				}
				case "summary": {
					const line = g || r.detail?.[0];
					const count = g ? 0 : (r.detail?.length || 0) - 1;
					return (
						'<div class="it-summary">' +
						"<b>" +
						esc(
							line?.description ||
								line?.spanish ||
								line?.item ||
								r.summary ||
								r.description ||
								"—"
						) +
						"</b>" +
						(count > 0 ? "<small>+" + count + "</small>" : "") +
						"</div>" +
						hint(
							[
								line?.spec,
								!g && line?.item,
								!g && line?.qty && qty(line.qty) + " " + (line.unit || ""),
							]
								.filter(Boolean)
								.join(" · ")
						)
					);
				}
				case "order":
					if (g?.order) return orderLink(g.order) + (g.supplier ? hint(g.supplier) : "");
					if (g?.kind === "样品") return hint(t("样品", "Muestra"));
					if (following() && !g && r.orders?.length)
						return (
							orderLink(r.orders[0]) +
							hint(
								distinct(
									r.orders.length > 1 &&
										t("共 ", "Total ") +
											r.orders.length +
											t(" 张", " órdenes"),
									r.supplier
								)
							)
						);
					if (!r.orders?.length && !r.purchases?.length && !r.order && !g?.order_ref)
						return (
							historyButton(r, i, true) ||
							(r.purchase_refs
								? esc(r.purchase_refs)
								: hint(
										r.detail?.length &&
											r.detail.every((line) => line.kind === "样品")
											? t("样品", "Muestra")
											: t("待关联", "Sin vincular")
								  ))
						);
					if (g?.order_ref) return esc(g.order_ref);
					return purchaseInfo(r) || esc(r.order || "—");
				case "supplier":
					return esc(g?.supplier || r.supplier || "—");
				case "project":
					return esc(g?.project || g?.department || g?.purpose || r.project || "—");
				case "company":
					return esc(g?.company || r.companies?.join(" / ") || r.company || "—");
				case "receiver":
					return esc(g?.receiver || r.receiver || r.detail?.[0]?.receiver || "—");
				case "images":
					return r.images?.length ? api.thumbnail(r.images, i) : "—";
				case "purchasing":
					if (r.orders?.length) return t("已关联订单", "Con orden");
					if (r.purchases?.length)
						return r.purchases.some((p) => p.demand_pending)
							? t("需求待审批", "Por aprobar")
							: t("待核对", "Por revisar");
					return "—";
				case "origin_label":
					return esc(r.origin_label?.split(" + ").map(tr).join(" + ") || "—");
				case "approval_no":
					if (r.approval_no && (r.batch || r.oa_link))
						return link(r.approval_no, "open", i);
					break;
				case "oa_status":
				case "cost":
				case "stage":
					return esc(tr(r[k]) || "—");
			}
			const v = g && sku.includes(k) ? g[k] : r[k];
			if (v === undefined || v === null || v === "") return "—";
			const unit = k === "total" ? r.currency : r[k + "_currency"];
			return esc(
				(numeric.has(k) && Number.isFinite(Number(v)) ? qty(v) : v) +
					(unit ? " " + unit : "")
			);
		}
		function excelNote(r, i) {
			const book = r.excel;
			if (!book) return "";
			const fields = book.fields;
			const codes = new Set((r.detail || []).map((g) => g.item?.trim()).filter(Boolean));
			const extras =
				r.joined && !r.sheet_manifest
					? book.goods.filter((g) => !codes.has(g.code?.trim()))
					: [];
			const differences = Object.entries(r.differences || {}).map(
				([key, pair]) =>
					(key === "cost_kg"
						? t("核算毛重 kg", "Peso de costeo")
						: labels[key]
						? columnName(key)
						: key) +
					"  " +
					pair[0] +
					" / Excel " +
					pair[1]
			);
			if (fields.factory_entry)
				differences.push(t("原表到厂日期 ", "Llegada original ") + fields.factory_entry);
			const actions = [];
			if (book.sheet_ref && env.editor?.packing) {
				actions.push(
					btn(t("编辑跟进", "Editar"), "editOne", i),
					btn(t("装箱 / 图片", "Cajas / Fotos"), "packSheet", i)
				);
				if (r.joined) actions.push(btn(t("解除关联", "Separar"), "split", i));
				else if (r.candidates?.length) {
					actions.push(btn(t("核对关联", "Vincular"), "bind", i));
					if (!r.split)
						actions.push(btn(t("保持独立", "Mantener separado"), "split", i));
				}
				if (r.follow || ["arrived", "history", "returned"].includes(r.bucket))
					actions.push(
						btn(
							r.follow
								? t("恢复自动判断", "Clasificación automática")
								: t("调回跟进", "Retomar"),
							"follow",
							i
						)
					);
			}
			return (
				'<section class="it-excel"><div class="it-tools">' +
				"<b>" +
				esc(book.label) +
				"</b>" +
				actions.join("") +
				"</div>" +
				(r.sheet_manifest
					? hint(
							t(
								"货品按本票台账展示，钉钉原单见「审批与费用」。",
								"Artículos de esta guía. Consulta DingTalk en Aprobación y costos."
							)
					  )
					: "") +
				(differences.length ? hint(differences.join(" · ")) : "") +
				(extras.length
					? '<div class="it-extras">' +
					  esc(
							t(
								"仅 Excel 记录，不计入收货或分摊",
								"Solo Excel, sin recepción ni distribución"
							)
					  ) +
					  " · " +
					  esc(
							extras
								.map((g) =>
									[g.code, g.name, g.spec, g.qty, g.unit]
										.filter(Boolean)
										.join(" ")
								)
								.join(" / ")
					  ) +
					  "</div>"
					: "") +
				"<details><summary>" +
				t("查看 Excel 资料", "Datos de Excel") +
				"</summary>" +
				hint(book.file_name) +
				hint([...(book.issues || []), ...(book.goods_notes || [])].join(" · ")) +
				'<div class="it-values">' +
				Object.entries(fields)
					.filter(([k, v]) => v && k !== "description")
					.map(
						([k, v]) =>
							"<div><small>" + esc(fieldTitle(k)) + "</small>" + esc(v) + "</div>"
					)
					.join("") +
				"</div>" +
				(fields.description ? hint(fields.description) : "") +
				(r.joined && !r.sheet_manifest
					? table(
							[labelItem, t("名称 / 规格", "Nombre / Modelo"), labelQty],
							book.goods
								.map((g) =>
									row([
										esc(g.code),
										esc([g.name, g.spec].filter(Boolean).join(" ")),
										esc([g.qty, g.unit].filter(Boolean).join(" ")),
									])
								)
								.join("")
					  )
					: "") +
				"</details></section>"
			);
		}
		function extraRows(r, i) {
			if (inbox) return '<div class="it-unfold">' + detailRows(r, i) + "</div>";
			const actions =
				purchaseInfo(r) +
				'<div class="it-tools">' +
				(r.can_dispatch ? dispatchLink(r, i) : "") +
				(r.arrival_revision ? link(confirmLabel(), "arrival", i) : "") +
				(r.tracking_ref && !r.excel && r.tracking
					? link(t("修改运单号", "Editar guía"), "editOne", i)
					: "") +
				historyButton(r, i) +
				(r.cost_reference || r.batch
					? link(t("审批与费用", "Aprobación y costos"), "open", i)
					: "") +
				(!r.source && r.detail?.some((g) => g.order) && env.editor?.packing
					? link(t("装箱明细", "Empaque"), "packNative", i)
					: "") +
				link(t("物流轨迹", "Seguimiento"), "timeline", i) +
				"</div>";
			return (
				'<div class="it-unfold">' +
				detailRows(r, i, actions) +
				logisticsInfo(r) +
				excelNote(r, i) +
				"</div>"
			);
		}
		const lineHeight = 54;
		let columns,
			widths,
			frozenCount,
			gridObserver,
			windowStart,
			windowEnd,
			morePending,
			sizes = [];
		function layoutGrid() {
			const first = following() ? followColumns : [];
			columns = inbox
				? requestColumns
				: [...new Set([...leading, ...sku, ...first, ...Object.keys(labels)])]
						.filter(visible)
						.sort((a, b) => Number(pinned(b)) - Number(pinned(a)));
			if (overview()) columns = [columns[0], "applicant", ...columns.slice(1)];
			frozenCount = inbox ? 1 : columns.filter(pinned).length;
			widths = columns.map((k) =>
				inbox ? (labels[k] || requestLabels[k])[2] || 126 : width(k)
			);
			sizes = rows.map((r) => (flat ? Math.max(1, r.detail?.length || 0) : 1) * lineHeight);
		}
		function position(j) {
			return j < frozenCount
				? ' class="it-pin" style="left:var(--freeze-' + j + ',auto)"'
				: "";
		}
		function registerLine(r, i) {
			const details = flat && r.detail?.length ? r.detail : [null];
			const group = details.length;
			let html = details
				.map(
					(g, n) =>
						'<tr class="it-data" data-row="' +
						i +
						'">' +
						columns
							.map((k, j) => {
								const merged =
									group > 1 &&
									![
										...sku,
										"summary",
										"receiver",
										"order",
										"company",
										"consignee",
										"supplier",
										"project",
									].includes(k);
								if (merged && n) return "";
								const head =
									position(j) + (merged ? ' rowspan="' + group + '"' : "");
								const text = cell(r, i, k, g);
								const raw =
									g && sku.includes(k)
										? g[k]
										: k === "summary" && g
										? [g.description, g.spec].filter(Boolean).join(" ")
										: k === "order"
										? distinct(
												r.order,
												r.purchase_refs,
												g?.supplier || r.supplier
										  )
										: r[k];
								return (
									"<td" +
									head +
									'><div class="it-value' +
									(numeric.has(k) ? " it-num" : "") +
									'" title="' +
									esc(
										["mode", "approval_progress", "node", "stage"].includes(k)
											? tr(raw)
											: raw ?? ""
									) +
									'">' +
									text +
									"</div></td>"
								);
							})
							.join("") +
						"</tr>"
				)
				.join("");
			if (expanded.has(recordKey(r)))
				html +=
					'<tr class="it-extra" data-extra="' +
					i +
					'"><td colspan="' +
					columns.length +
					'">' +
					extraRows(r, i) +
					"</td></tr>";
			return html;
		}
		function sliceGrid(top, height, force) {
			let first = 0,
				before = 0,
				last,
				fill = 0;
			while (first < rows.length && before + sizes[first] < top - 480)
				before += sizes[first++];
			last = first;
			while (last < rows.length && before + fill < top + height + 540) fill += sizes[last++];
			if (!force && windowStart === first && windowEnd === last) return;
			windowStart = first;
			windowEnd = last;
			const space = (h) =>
				h > 0
					? '<tr aria-hidden="true"><td colspan="' +
					  columns.length +
					  '" style="height:' +
					  h +
					  'px"></td></tr>'
					: "";
			return (
				space(before) +
				rows
					.slice(first, last)
					.map((r, i) => registerLine(r, first + i))
					.join("") +
				space(sizes.slice(last).reduce((a, b) => a + b, 0))
			);
		}
		function registerTable() {
			layoutGrid();
			return (
				'<div class="it-scroll" data-register tabindex="0"><table class="it-register" style="width:' +
				widths.reduce((a, b) => a + b, 0) +
				'px;min-width:100%"><colgroup>' +
				widths.map((w) => '<col style="width:' + w + 'px">').join("") +
				"</colgroup><thead><tr>" +
				columns
					.map(
						(k, j) =>
							"<th" +
							position(j) +
							">" +
							(sku.includes(k) ||
							compact.includes(k) ||
							["images", "purchasing", "action"].includes(k)
								? esc(columnName(k))
								: btn(
										columnName(k) +
											(sortBy === k ? " ↑" : sortBy === "-" + k ? " ↓" : ""),
										"sort",
										k,
										"it-head"
								  )) +
							(inbox ? "" : '<i class="it-grip" data-grip="' + j + '"></i>') +
							"</th>"
					)
					.join("") +
				"</tr></thead><tbody>" +
				sliceGrid(scrollY, 800, true) +
				"</tbody></table></div><div data-more></div>"
			);
		}
		function attachScroll() {
			const grid = find("[data-register]");
			if (!grid) return;
			grid.style.setProperty(
				"--room",
				Math.max(235, window.innerHeight - grid.getBoundingClientRect().top - 24) + "px"
			);
			function placePins() {
				const room = grid.clientWidth;
				grid.style.setProperty("--pane", room - 2 + "px");
				let left = 0;
				for (let j = 0; j < frozenCount; j++) {
					// Keep part of the scrollable area reachable on a narrow screen.
					const fits = left + widths[j] <= room - 128;
					grid.style.setProperty("--freeze-" + j, fits ? left + "px" : "auto");
					left += widths[j];
				}
			}
			placePins();
			if (window.ResizeObserver) {
				gridObserver = new window.ResizeObserver(placePins);
				gridObserver.observe(grid);
			}
			const tbody = grid.querySelector("tbody");
			const measure = () => {
				for (const extra of tbody.querySelectorAll("[data-extra]")) {
					const i = +extra.dataset.extra;
					sizes[i] =
						(flat ? Math.max(1, rows[i].detail?.length || 0) : 1) * lineHeight +
						extra.offsetHeight;
				}
			};
			measure();
			grid.scrollLeft = scrollX;
			grid.scrollTop = scrollY;
			const redraw = (force) => {
				measure();
				const section = sliceGrid(grid.scrollTop, grid.clientHeight, force);
				if (section !== undefined) {
					tbody.innerHTML = section;
					measure();
				}
			};
			grid.onscroll = () => {
				const y = grid.scrollTop;
				scrollX = grid.scrollLeft;
				if (scrollY !== y) redraw(false);
				scrollY = y;
				if (
					rows.length < total &&
					!morePending &&
					y + grid.clientHeight > grid.scrollHeight - 950
				) {
					const list = rows;
					morePending = list;
					const msg = find("[data-more]");
					msg.textContent = t("正在读取更多…", "Cargando…");
					requestRows(rows.length)
						.then((page) => {
							if (rows !== list || !grid.isConnected) return;
							total = page.total;
							rows.push(...page.rows);
							sizes.push(
								...page.rows.map(
									(r) =>
										(flat ? Math.max(1, r.detail?.length || 0) : 1) *
										lineHeight
								)
							);
							redraw(true);
							msg.textContent = "";
						})
						.catch(() => {
							msg.innerHTML = btn(t("重试加载", "Reintentar"), "more");
						})
						.finally(() => {
							if (morePending === list) morePending = null;
						});
				}
			};
			grid.onpointerdown = (event) => {
				if (event.target.dataset.grip == null) return;
				const i = +event.target.dataset.grip,
					key = columns[i],
					x = event.clientX,
					base = width(key);
				const handle = event.target;
				handle.setPointerCapture(event.pointerId);
				event.preventDefault();
				handle.onpointermove = (e) => {
					const w = Math.max(minWidth(key), Math.min(480, base + e.clientX - x));
					prefs[key] = { ...prefs[key], width: w };
					widths[i] = w;
					grid.querySelectorAll("col")[i].style.width = w + "px";
					grid.querySelector("table").style.width =
						widths.reduce((a, b) => a + b, 0) + "px";
					if (i < frozenCount) placePins();
				};
				handle.onlostpointercapture = () => {
					handle.onpointermove = null;
					rememberColumns();
				};
			};
		}
		function listHeader() {
			const payables = env.payables
				? btn(t("物流应付", "Pagos de logística"), "freightBills")
				: "";
			if (inbox === "approvals")
				return bar(
					tr("物流审批"),
					(env.admin
						? btn(
								t("查看全部申请", "Ver todas las solicitudes"),
								"requestScope",
								"all"
						  )
						: "") + payables
				);
			if (inbox === "requests") {
				const create = env.create
					? primary(t("＋ 新建物流申请", "＋ Nueva solicitud de logística"), "new")
					: "";
				if (!env.admin && !env.dispatch_queue) return bar(tr("我发起的物流申请"), create);
				const scope = (id, label) =>
					btn(label, "requestScope", id, requestScope === id ? "it-active" : "");
				return (
					bar(t("物流申请", "Solicitudes de logística"), create) +
					'<nav class="it-tabs">' +
					(env.admin ? scope("all", t("全部申请", "Todas las solicitudes")) : "") +
					scope("mine", t("我发起的", "Mis solicitudes")) +
					(env.dispatch_queue
						? scope("dispatch", t("发货登记", "Registro de envíos"))
						: "") +
					"</nav>"
				);
			}
			const years = [
				["follow", t("跟进中", "En seguimiento")],
				["archive", t("已归档", "Archivados")],
				["", t("全部年份", "Todos los años")],
				...(env.years || []).map((y) => [y, y]),
			];
			return (
				bar(
					tr("物流跟踪"),
					payables +
						(env.review_fees
							? btn(t("费用待核对", "Revisar gastos"), "expenseReview")
							: "") +
						(env.cost ? btn(t("物料成本趋势", "Evolución de costo"), "trend") : "") +
						(env.settings?.rating
							? btn(t("DHL 运费试算", "Cotizar DHL"), "rates")
							: "") +
						btn(t("地址簿", "Direcciones"), "book") +
						(env.cost && api.canOpen?.("compare")
							? btn(t("空运海运成本对比", "Comparar aéreo y marítimo"), "compare")
							: "") +
						(env.admin ? btn(t("设置", "Ajustes"), "settings") : "")
				) +
				'<nav class="it-tabs it-years">' +
				years
					.map(([key, name]) =>
						btn(name, "year", key, key === currentYear ? "it-active" : "")
					)
					.join("") +
				"</nav>"
			);
		}
		function list() {
			const choose = (key, selected, opts) =>
				'<select class="it-input" data-filter="' +
				key +
				'" aria-label="' +
				esc(key === "mode" ? t("运输方式", "Transporte") : t("物流状态", "Estado")) +
				'">' +
				opts
					.map(
						([value, title]) =>
							'<option value="' +
							value +
							'"' +
							(value === selected ? " selected" : "") +
							">" +
							esc(title) +
							"</option>"
					)
					.join("") +
				"</select>";
			const states = [
				["", t("全部状态", "Todos los estados")],
				["pending", tr("待发货")],
				["transit", t("在途", "En tránsito")],
				["arrived", t("已到厂 / 已签收", "En destino / Recibido")],
				["returned", tr("已退回")],
				["review", t("待核对", "Por revisar")],
				["history", t("历史", "Historial")],
				["mine", tr("待我处理")],
				...(inbox ? [["approval", tr("待审批")]] : []),
				...(env.cost
					? [
							["landed", t("到货待核算", "Recibidos por costear")],
							["cost", tr("待核算")],
							["done", tr("已完成")],
					  ]
					: []),
			];
			const editable = rows.some((r) => (r.excel ? r.excel.sheet_ref : r.tracking_ref));
			const ledgerTools = inbox
				? ""
				: btn(
						flat ? t("按票合并", "Por envío") : t("按物料平铺", "Por artículo"),
						"flat",
						"",
						flat ? "it-selected" : ""
				  ) +
				  columnMenu() +
				  (editable ? btn(t("编辑台账", "Editar registro"), "editSheet") : "");
			return (
				listHeader() +
				'<div class="it-bar it-query it-filters">' +
				input(
					"query",
					query,
					overview()
						? t(
								"申请人、申请单号、采购订单、物料、公司",
								"Solicitante, solicitud, orden, artículo o empresa"
						  )
						: t(
								"申请单号、运单号、采购订单、物料、公司",
								"Solicitud, guía, orden, artículo o empresa"
						  ),
					"search"
				) +
				btn(t("搜索", "Buscar"), "search") +
				choose("mode", modeFilter, [
					["", t("全部方式", "Todos los modos")],
					...["海运 DDP", "海运", "空运 DDP", "空运", "快递"].map((m) => [m, tr(m)]),
				]) +
				(inbox ? "" : choose("stage", tab, states)) +
				(query || orderFilter || tab || modeFilter
					? link(t("重置", "Limpiar"), "clear")
					: "") +
				'<span class="it-count">' +
				total +
				t(" 条", total === 1 ? " registro" : " registros") +
				"</span>" +
				ledgerTools +
				'</div><div data-work class="ln-sheet-host" hidden></div>' +
				(rows.length
					? registerTable()
					: empty(
							!query && !modeFilter && inbox === "approvals"
								? t(
										"暂无待你审批的物流申请",
										"No tienes solicitudes de logística por aprobar"
								  )
								: !query &&
								  !modeFilter &&
								  overview() &&
								  requestScope === "dispatch"
								? t(
										"暂无可登记或补充资料的物流单",
										"No hay envíos por registrar o actualizar"
								  )
								: !query && !modeFilter && overview()
								? t("暂无物流申请", "No hay solicitudes de logística")
								: !query && !modeFilter && inbox === "requests"
								? t(
										"你还没有发起物流申请",
										"Aún no has creado solicitudes de logística"
								  )
								: t("没有符合条件的物流单", "No hay envíos que coincidan")
					  ))
			);
		}
		async function editRegister(action, index, drawer) {
			const r = drawer?.row || rows[index];
			const single = action === "editOne" || action === "editLogistics";
			if (screen === "inspection" && api.safe && !api.safe()) return;
			const ledgerRow = (x) => {
				const sheet = x.excel || { sheet_ref: x.tracking_ref };
				const fields = Object.fromEntries(
					env.editor.work_fields.map((k) => [k, logisticsValue(x, k)])
				);
				const status = env.editor.work_states.includes(x.node)
					? x.node
					: fields.status || sheet.status;
				const item = x.detail?.[0];
				const summary =
					x.summary ||
					item?.description ||
					item?.spanish ||
					item?.item ||
					x.description ||
					sheet.fields?.description;
				const count = x.detail?.length > 1 ? x.detail.length + t(" 项", " partidas") : "";
				const goods = [count, summary].filter(Boolean).join(" · ");
				const context =
					[x.approval_no, goods].filter(Boolean).join("\n") || x.tracking || x.name;
				const showContext = () =>
					showRail(
						x.approval_no
							? fieldTitle("approval_no") + " " + x.approval_no
							: x.tracking || x.name || labelItem,
						(!x.detail?.length && summary ? "<p>" + esc(summary) + "</p>" : "") +
							detailRows(x),
						"it-goods-preview"
					);
				return {
					...sheet,
					fields,
					tracking: x.tracking ?? sheet.tracking ?? "",
					status,
					context,
					showContext,
				};
			};
			const native = action === "packNative";
			const record = native
				? await api("_packing.shipment", { name: r.name })
				: action === "packSheet"
				? r.excel
				: null;
			const panel = find("[data-work]");
			if (screen === "list") rememberList();
			editing = true;
			const finish = async (saved) => {
				editing = false;
				if (saved) {
					changed = true;
					try {
						await loadRows(true);
						if (screen === "ticket" && d?.name === r.name) return open(r.name);
						if (screen === "inspection") {
							inspecting = rows.find((row) => recordKey(row) === recordKey(r));
							if (!inspecting) return go("list");
						}
					} catch {
						api.toast(t("保存成功，请刷新列表", "Guardado. Actualiza la lista"));
					}
				}
				paint();
			};
			try {
				if (action === "editDates") return editDates(drawer, finish);
				if (drawer || (action === "editOne" && !r.excel && r.tracking_ref))
					return editWaybill(r, finish, drawer);
				panel.hidden = false;
				for (const item of root.querySelectorAll(".it-years,.it-filters,.itd > .it-bar"))
					item.inert = true;
				find("[data-register]").hidden = true;
				await api.edit({
					panel,
					record,
					native,
					finish,
					config: {
						...env.editor,
						template_fields: Object.fromEntries(
							env.editor.work_fields.map((k) => [k, fieldTitle(k)])
						),
						work_fields: env.editor.work_fields.filter((k) => {
							const type = labels[k.replace(/_currency$/, "")]?.[3];
							const mode = single ? "" : modeFilter;
							if (!type || !mode) return true;
							return {
								sea: mode.startsWith("海运"),
								air: mode.startsWith("空运"),
								express: mode === "快递",
								ddp: mode.endsWith("DDP"),
							}[type];
						}),
					},
					rows: record ? [] : (single ? [r] : rows).map(ledgerRow),
				});
			} catch (error) {
				await finish(false);
				throw error;
			}
		}
		function correctionForm(title, summary, body, submitLabel = t("保存", "Guardar")) {
			const rail = showRail(
				title,
				'<form><div class="it-guide-info">' +
					summary +
					"</div>" +
					body +
					'<div class="it-warning" role="alert"></div><div class="it-tools">' +
					'<button type="button" class="it-btn">' +
					t("取消", "Cancelar") +
					"</button>" +
					'<button type="submit" class="it-btn it-primary">' +
					submitLabel +
					"</button></div></form>",
				"it-waybill-modal"
			);
			const cancel = rail.querySelector('form [type="button"]');
			const save = rail.querySelector('[type="submit"]'),
				dismiss = rail.querySelector("[data-dismiss]");
			const warning = rail.querySelector(".it-warning");
			rail.oncancel = (e) => {
				if (save.disabled) e.preventDefault();
			};
			rail.onclose = () => {
				rail.remove();
				editing = false;
			};
			cancel.onclick = () => rail.close();
			const lock = (value) => {
				save.disabled = cancel.disabled = dismiss.disabled = value;
			};
			return { rail, save, warning, lock };
		}
		function editDates(drawer, finish) {
			const { row: r, ticket } = drawer;
			const keys = [...dateFields, "booked_on", "loaded_on", "eta_port"].filter(
				(k) => k in ticket.dispatch
			);
			const original = (key) => ticket.dispatch[key] || "";
			const { rail, save, warning, lock } = correctionForm(
				t("编辑日期", "Editar fechas"),
				stack(ticket.name, ticket.tracking || ticket.containers || ticket.bill),
				keys.map((k) => date("ship." + k, original(k), dispatchDateLabel(k))).join("") +
					dateHistory(ticket)
			);
			const inputs = keys.map((k) => rail.querySelector('[data-bind="ship.' + k + '"]'));
			rail.querySelector("form").onsubmit = (e) => {
				e.preventDefault();
				if (save.disabled) return;
				const fields = {};
				keys.forEach((k, i) => {
					if (inputs[i].value !== original(k)) fields[k] = inputs[i].value;
				});
				if (!Object.keys(fields).length) return rail.close();
				if (fields.date === "") {
					warning.textContent = missingDeparture();
					return inputs[0].focus();
				}
				return run(async () => {
					lock(true);
					inputs.forEach((el) => (el.disabled = true));
					try {
						await post("_request.save_dispatch", {
							name: ticket.name,
							modified: ticket.modified,
							fields,
						});
					} catch (error) {
						lock(false);
						inputs.forEach((el) => (el.disabled = false));
						warning.textContent =
							error.message ||
							t("请核对日期后重试", "Revisa las fechas e inténtalo de nuevo");
						return;
					}
					drawer.close();
					await finish(true);
					rail.close();
					const index = rows.findIndex((item) => item.key === r.key);
					const text = t("发货日期已更新", "Fechas del envío actualizadas");
					if (index >= 0)
						progressPanel(rows[index], index, false, null, { text, success: true });
					else api.toast(text);
				});
			};
		}
		function editWaybill(r, finish, drawer) {
			const multiple = r.waybill_revision && r.tracking.includes("\n");
			const title = r.tracking
				? t("修改运单号", "Editar guía")
				: t("补运单号", "Añadir guía");
			const label = columnName("tracking");
			const express = r.mode === "快递" && env.settings?.mydhl;
			const ddp = ["海运 DDP", "空运 DDP"].includes(r.mode);
			const choose = !r.waybill_revision && !r.carrier && !r.forwarder && (express || ddp);
			const providers = express
				? { DHL: "DHL" }
				: {
						大墨仓: "大墨仓",
						...(r.mode === "海运 DDP" ? { 唐朝物流: "唐朝物流" } : {}),
				  };
			const { rail, save, warning, lock } = correctionForm(
				title,
				stack(
					r.summary || tr(r.mode),
					[
						r.waybill_revision && r.name,
						tr(r.mode),
						r.carrier || r.forwarder,
						r.approval_no,
						r.excel?.label,
					]
						.filter(Boolean)
						.join(" · ")
				),
				"<label>" +
					label +
					(multiple
						? '<textarea class="it-input" rows="4" autofocus>' +
						  esc(r.tracking) +
						  "</textarea>"
						: '<input class="it-input" maxlength="140" autocomplete="off" autofocus placeholder="' +
						  t("输入或粘贴单号", "Escribe o pega la guía") +
						  '" value="' +
						  esc(r.tracking || "") +
						  '">') +
					"</label>" +
					(choose
						? field(
								express ? t("承运商", "Transportista") : t("货代", "Agente"),
								choices(
									"provider",
									{
										"": t("请选择", "Seleccionar"),
										...providers,
										manual: t("其他 · 手工跟进", "Otro · Seguimiento manual"),
									},
									""
								)
						  )
						: "") +
					hint(
						t(
							"保存后自动查询已接入的承运商轨迹",
							"Al guardar se consulta el seguimiento de los transportistas conectados"
						)
					)
			);
			const input = rail.querySelector(multiple ? "textarea" : "input");
			const provider = choose && rail.querySelector('[name="provider"]');
			rail.querySelector("form").onsubmit = (e) => {
				e.preventDefault();
				if (save.disabled) return;
				const tracking = input.value.trim();
				if (!tracking) {
					warning.textContent = t(
						"请填写运单号或柜号",
						"Indica una guía o un contenedor"
					);
					return input.focus();
				}
				if (tracking === r.tracking) return rail.close();
				if (provider && !provider.value) {
					warning.textContent = t(
						"请确认本票的承运商或货代",
						"Confirma el transportista o agente"
					);
					return provider.focus();
				}
				return run(async () => {
					warning.textContent = "";
					lock(true);
					input.disabled = true;
					const fields = { tracking };
					if (provider) {
						provider.disabled = true;
						if (provider.value !== "manual")
							fields[express ? "carrier" : "forwarder"] = provider.value;
					}
					try {
						if (r.waybill_revision) {
							await post("_request.save_dispatch", {
								name: r.name,
								modified: r.waybill_revision,
								previous_tracking: r.tracking,
								fields,
							});
						} else {
							const changes = [
								{ ref: r.excel?.sheet_ref || r.tracking_ref, fields },
							];
							await post("_packing.save", { changes: JSON.stringify(changes) });
						}
					} catch (error) {
						lock(false);
						input.disabled = false;
						if (provider) provider.disabled = false;
						warning.textContent =
							error.message ||
							t("请核对单号后重试", "Revisa la guía e inténtalo de nuevo");
						return input.focus();
					}
					drawer?.close();
					save.textContent = t("查询轨迹中…", "Consultando…");
					const result = await api(
						"_desk.refresh_waybill",
						{ key: r.key, tracking },
						"POST"
					).catch(() => ({ state: "unavailable" }));
					const notice =
						{
							updated: t(
								"运单号和物流轨迹已更新",
								"Guía y seguimiento actualizados"
							),
							manual: t(
								"运单号已保存，本票暂不支持自动查询",
								"Guía guardada. Esta guía requiere seguimiento manual"
							),
							missing: t(
								"运单号已保存，承运商暂无轨迹",
								"Guía guardada. Aún no hay eventos del transportista"
							),
							changed: t(
								"运单号已发生变化，请核对最新记录",
								"La guía cambió. Revisa el registro actual"
							),
						}[result?.state] ||
						t(
							"运单号已保存，本次未能更新轨迹",
							"Guía guardada. No se pudo actualizar el seguimiento"
						);
					await finish(true);
					rail.close();
					const index = rows.findIndex(
						(item) => item.key === r.key && item.tracking === tracking
					);
					const fresh = index >= 0 ? rows[index] : result?.row;
					if (drawer && fresh)
						progressPanel(fresh, index, false, null, {
							text: notice,
							success: result?.state === "updated",
						});
					else api.toast(notice);
				});
			};
			input.select();
		}
		async function decide(r, action) {
			let decision;
			if (action === "bind") {
				const selected = await api.pick(
					r.candidates.map((c) =>
						[c.name, tr(c.mode), c.date].filter(Boolean).join(" · ")
					)
				);
				if (selected < 0) return;
				decision = { link: r.candidates[selected].key };
			} else if (action === "follow") decision = { follow: !r.follow };
			else decision = { link: "split" };
			rememberList();
			await post("_packing.save", {
				changes: JSON.stringify([{ ref: r.excel.sheet_ref, decision }]),
			});
			await loadRows(true);
			paint();
			api.toast(t("台账已更新", "Registro actualizado"));
		}
		function hasCarrierTimeline(r) {
			return Boolean(
				r.forwarder_track ||
					r.dhl?.provider === "MyDHL" ||
					r.dhl_tracks ||
					(env.settings?.mydhl && /DHL/i.test(r.carrier || ""))
			);
		}
		const confirmLabel = () => t("确认到厂", "Confirmar llegada");
		const issues = {
			ok: t("正常", "Completo"),
			short: t("少箱 / 部分到货", "Entrega parcial"),
			damaged: t("破损", "Daños"),
			other: t("其他差异", "Otra diferencia"),
		};
		const imageTypes = "image/jpeg,image/png,image/webp,image/gif";
		const proofPreview = (file) =>
			imageTypes.split(",").includes(file?.type) ? URL.createObjectURL(file) : "";
		const choices = (name, options, selected, label) =>
			'<select name="' +
			name +
			'" class="it-input"' +
			(label ? ' aria-label="' + esc(label) + '"' : "") +
			">" +
			Object.entries(options)
				.map(
					([key, label]) =>
						'<option value="' +
						key +
						'"' +
						(key === selected ? " selected" : "") +
						">" +
						esc(label) +
						"</option>"
				)
				.join("") +
			"</select>";
		const submitLabel = (label) =>
			'<button type="submit" class="it-btn it-primary">' + esc(label) + "</button>";
		function arrivalForm(r, start) {
			const day = env.mexico_today || env.today;
			return (
				'<details class="it-receive"' +
				(start ? " open" : "") +
				"><summary>" +
				confirmLabel() +
				'</summary><form data-submit="confirm"><div class="it-receive-fields">' +
				field(
					t("实际到厂 · 墨西哥", "Llegada · México"),
					'<input class="it-input" type="date" name="received" required max="' +
						esc(day) +
						'" value="' +
						esc(day) +
						'">'
				) +
				field(
					t("实收箱数", "Cajas recibidas"),
					'<input class="it-input" type="number" name="boxes" min="1" max="999999" step="1" required placeholder="' +
						esc(r.boxes ? t("应收 ", "Previstas ") + qty(r.boxes) : "") +
						'">'
				) +
				field(t("收货情况", "Estado"), choices("issue", issues)) +
				"</div>" +
				field(
					t("备注", "Notas"),
					'<input class="it-input" name="note" maxlength="600" placeholder="' +
						t("有差异请说明原因", "Describe cualquier diferencia") +
						'">'
				) +
				field(
					t("收货照片（选填）", "Foto de entrega (opcional)"),
					'<input class="it-file" type="file" name="photo" accept="' + imageTypes + '">'
				) +
				'<div class="it-dock-actions">' +
				hint(
					t("仅登记到厂，入库另行办理", "La entrada al inventario se registra aparte")
				) +
				submitLabel(t("保存收货记录", "Guardar recepción")) +
				"</div></form></details>"
			);
		}
		function arrivals(r, events) {
			return [...events]
				.reverse()
				.map((e) => {
					const url =
						"/api/method/deeplinkerp_branding.services.logistics_arrival.proof?key=" +
						encodeURIComponent(r.key) +
						"&photo=" +
						encodeURIComponent(e.photo);
					return (
						'<div class="it-received">' +
						tag(
							e.issue === "ok" ? tr("已到厂") : issues[e.issue],
							e.issue === "ok" ? "green" : "warm"
						) +
						"<div>" +
						stack(
							[e.date, qty(e.boxes) + t(" 箱", " cajas"), e.receiver].join(" · "),
							e.note
						) +
						"</div>" +
						(e.photo
							? '<button class="it-photo" type="button" data-photo="' +
							  esc(url) +
							  '"><img src="' +
							  esc(url) +
							  '" alt="' +
							  t("收货照片", "Foto de entrega") +
							  '"></button>'
							: "") +
						"</div>"
					);
				})
				.join("");
		}
		function proofSlots(info, form) {
			const fees = info.fee_slots
				? Object.fromEntries(
						Object.entries(info.fee_slots).map(([key, label]) => [key, tr(label)])
				  )
				: {
						bill: t("运费账单", "Flete"),
						clearance_fee: t("清关费凭证", "Despacho aduanal"),
						tax_certificate: t("完税凭证", "Impuestos"),
				  };
			for (const [key, fee] of Object.entries(info.estimates?.values || {})) {
				if (fee.label) fees[key] = fee.label;
			}
			for (const input of form?.querySelectorAll("[data-local-name]") || []) {
				fees[input.dataset.localName] = input.value.trim() || t("其他费用", "Otro gasto");
			}
			// A shipment can have several vouchers with the same local charge name.
			if (form) {
				let index = 0;
				for (const key of Object.keys(fees)) {
					const fee = info.estimates?.values?.[key];
					if (!fee?.label && !key.startsWith("other_custom:")) continue;
					const currency = form.elements["currency-" + key]?.value || fee?.currency;
					fees[key] = [++index, currency, fees[key]].filter(Boolean).join(" · ");
				}
			}
			if (info.sea) fees.deposit = t("保证金", "Garantía");
			return {
				...fees,
				commercial_invoice: t("商业发票", "Factura comercial"),
				other: t("其他资料", "Otros documentos"),
			};
		}
		const currencies = { RMB: "RMB", MXN: "MXN", USD: "USD" };
		const uploadIcon =
			'<svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 15V3m-5 5 5-5 5 5M4 15v5h16v-5"/></svg>';
		function chargeField(key, label, fee) {
			if (key === "deposit")
				return hint(t("仅留凭证，不计成本", "Solo respaldo, sin costo"));
			if (key === "commercial_invoice") return hint(t("货值依据", "Valor de mercancía"));
			if (key === "other") return hint(t("补充附件", "Anexos"));
			if (!fee) return hint(t("请在详情核对", "Ver detalles"));
			if (!fee.editable) {
				const states = {
					ACTUAL: t("实际", "Real"),
					INCLUDED: t("已包含", "Incluido"),
					NOT_INCURRED: t("未发生", "No incurrido"),
					ESTIMATED: t("暂估", "Estimado"),
				};
				return (
					'<span class="it-charge-locked">' +
					esc(
						[
							fee.amount !== "" && fee.amount != null
								? fee.currency + " " + qty(fee.amount)
								: "",
							states[fee.status] || t("只读", "Solo lectura"),
						]
							.filter(Boolean)
							.join(" · ")
					) +
					"</span>"
				);
			}
			return (
				'<div class="it-charge">' +
				choices(
					"currency-" + key,
					currencies,
					fee.currency,
					label + t("币种", " · Moneda")
				) +
				'<input type="number" class="it-input" inputmode="decimal" min="0" max="999999999999.999999" step="0.000001" data-charge="' +
				key +
				'" aria-label="' +
				esc(label + t("金额", " · Importe")) +
				'" placeholder="' +
				(fee.reference
					? esc(t("预估 ", "Estimado ") + fee.reference)
					: t("填金额", "Importe")) +
				'" value="' +
				esc(fee.amount) +
				'"' +
				(fee.draft || (fee.amount !== "" && fee.amount != null) ? " required" : "") +
				"></div>"
			);
		}
		function proofFile(doc, preview = "") {
			const name = esc(doc.file_name);
			const title = esc([doc.source_doc_no, doc.file_name].filter(Boolean).join(" · "));
			if (doc.reference)
				return (
					'<span title="' +
					title +
					'">' +
					t("钉钉参考 · ", "Referencia DingTalk · ") +
					name +
					"</span>"
				);
			const url = /^\/private\/files\/[^/\\?#]+\.(?:jpe?g|png|webp|gif|pdf)$/i.test(doc.url)
				? doc.url
				: "";
			if (!preview && !url) return '<span title="' + title + '">' + name + "</span>";
			if (/\.pdf$/i.test(url))
				return (
					'<a class="it-link it-proof-file" target="_blank" rel="noopener" href="' +
					esc(url) +
					'">' +
					name +
					"</a>"
				);
			const src = esc(preview || url);
			return (
				'<button type="button" class="it-link it-proof-file" data-photo="' +
				src +
				'" title="' +
				t("点击放大", "Ampliar imagen") +
				'"><img loading="lazy" src="' +
				src +
				'" alt=""><span>' +
				name +
				"</span></button>"
			);
		}
		function savedProof(doc, upload) {
			const file = proofFile(doc);
			if (!upload || !doc.proof_revision || doc.reference) return file;
			const id = esc(doc.name),
				name = esc(doc.file_name);
			const replace = t("替换", "Reemplazar"),
				remove = t("删除", "Eliminar");
			return (
				'<div class="it-saved-proof">' +
				file +
				'<label class="it-pick">' +
				replace +
				'<input type="file" name="replacement" data-replace="' +
				id +
				'" accept="' +
				imageTypes +
				',application/pdf" aria-label="' +
				replace +
				" " +
				name +
				'"></label>' +
				'<button type="button" class="it-btn it-link" data-delete-proof="' +
				id +
				'" aria-label="' +
				remove +
				" " +
				name +
				'">' +
				remove +
				"</button></div>"
			);
		}
		function proofLine(key, label, fee, files, upload, notes = [], approvals = []) {
			const choose = files.some((doc) => !doc.reference)
				? t("继续添加", "Añadir más")
				: t("选择文件", "Elegir archivos");
			const heading = fee?.draft
				? '<div class="it-local-name"><input class="it-input" data-local-name="' +
				  key +
				  '" maxlength="140" required pattern=".*\\S.*" placeholder="' +
				  t("如仓储费", "Ej. almacenaje") +
				  '" aria-label="' +
				  t("其他费用名称", "Concepto del otro gasto") +
				  '"><button type="button" class="it-btn it-link" data-drop-local="' +
				  key +
				  '" aria-label="' +
				  t("移除本行", "Quitar fila") +
				  '">×</button></div>'
				: "<b>" + esc(label) + "</b>";
			return (
				'<div class="it-proof-line">' +
				heading +
				(upload
					? chargeField(key, label, fee) +
					  '<label class="it-pick">' +
					  uploadIcon +
					  choose +
					  '<input type="file" name="evidence" data-proof="' +
					  key +
					  '" multiple accept="' +
					  imageTypes +
					  ',application/pdf" aria-label="' +
					  esc(choose + " · " + label) +
					  '"></label>'
					: "") +
				'<div class="it-proof-strip">' +
				notes.map((text) => "<span>" + esc(text) + "</span>").join("") +
				Array.from(
					approvals,
					([number, url]) =>
						'<a class="it-link" href="' +
						esc(url) +
						'" title="' +
						esc(number) +
						'">' +
						t("查看审批", "Ver solicitud") +
						"</a>"
				).join("") +
				files.map((doc) => savedProof(doc, upload)).join("") +
				"</div>" +
				(upload ? '<div data-queue="' + esc(key) + '" aria-live="polite"></div>' : "") +
				"</div>"
			);
		}
		function expenseDocs(info) {
			const docs = info.documents || [];
			const payments = (info.payment_proofs || [])
				.map(
					(p, i) =>
						'<div class="it-dock-actions"><span>' +
						(p.returned
							? t("待更换凭证", "Corregir comprobante")
							: p.proof_only
							? t(
									"本单付款凭证 · 原资料保留",
									"Comprobante del pago · Se conserva el original"
							  )
							: t("付款凭证", "Comprobante de pago")) +
						" · " +
						esc(p.operation) +
						"</span>" +
						'<button type="button" class="it-btn it-link" data-payment-proof="' +
						i +
						'">' +
						esc(p.file) +
						" ↗</button></div>"
				)
				.join("");
			if (!info.upload && !docs.length && !info.fee_links?.length && !payments) return "";
			const slots = proofSlots(info);
			const supported = new Set(Object.keys(slots));
			for (const item of info.fee_links || []) {
				if (!Object.hasOwn(slots, item.slot))
					slots[item.slot] =
						item.slot === "destination_delivery"
							? t("当地配送费", "Entrega local")
							: t("其他费用", "Otro gasto");
			}
			const rows = Object.entries(slots)
				.map(([key, label]) => {
					const files = docs.filter(
						(doc) => (Object.hasOwn(slots, doc.slot) ? doc.slot : "other") === key
					);
					const fee = info.estimates?.values?.[key];
					const notes =
						window.DeepLinkLogistics?.feeNotes?.(info.fee_links, key, fee, t) || [];
					if (
						!info.upload &&
						fee &&
						!notes.length &&
						["INCLUDED", "NOT_INCURRED"].includes(fee.status)
					)
						notes.push(
							fee.status === "INCLUDED"
								? t("已包含", "Incluido")
								: t("未发生", "No incurrido")
						);
					if (!info.upload && !files.length && !notes.length) return "";
					const add =
						info.upload &&
						info.estimates?.can_add_local &&
						key === (info.sea ? "deposit" : "commercial_invoice")
							? '<div class="it-local-add">' +
							  link(t("＋ 添加其他费用", "＋ Agregar gasto"), "add-local") +
							  hint(
									t(
										"已包含的费用请勿重复填报",
										"No dupliques cargos ya incluidos"
									)
							  ) +
							  "</div>"
							: "";
					const approvals = window.DeepLinkLogistics?.feeApprovals?.(
						info.fee_links,
						key
					);
					return (
						add +
						proofLine(
							key,
							label,
							fee,
							files,
							info.upload && supported.has(key),
							notes,
							approvals
						)
					);
				})
				.join("");
			const title =
				'<div class="it-dock-actions"><h4>' +
				t("费用与凭证", "Gastos y comprobantes") +
				"</h4>" +
				(info.same_guide
					? hint(t("核对运单号后可填", "Verifica la guía para editar"))
					: info.upload
					? hint(t("PDF 或图片 · 可多选", "PDF o imágenes · Selección múltiple"))
					: "") +
				"</div>";
			const comparison = info.comparison;
			const estimate = info.landed
				? hint(
						t("DHL 目的地试算 ", "Estimación DHL en destino ") +
							"MXN " +
							money(info.landed.destination.total) +
							(comparison
								? (comparison.actual
										? t(" · 实际 ", " · Real ")
										: t(" · 暂估 ", " · Provisional ")) +
								  money(comparison.amount) +
								  t(" · 较试算 ", " · Diferencia ") +
								  (comparison.difference > 0 ? "+" : "") +
								  money(comparison.difference)
								: t(" · 待核对清关费和税费", " · Revisa despacho e impuestos"))
				  )
				: "";
			return (
				'<section class="it-dock-docs">' +
				title +
				payments +
				estimate +
				(info.upload
					? '<form data-submit="upload">' +
					  rows +
					  '<div class="it-dock-actions">' +
					  hint(
							t(
								"金额按暂估保存，待财务核对",
								"Importes estimados hasta la revisión de Finanzas"
							)
					  ) +
					  '<button type="submit" class="it-btn it-primary" disabled>' +
					  t("保存", "Guardar") +
					  "</button></div></form>"
					: '<div class="it-proof-read">' + rows + "</div>") +
				"</section>"
			);
		}
		function facts(r) {
			return (
				'<div class="it-facts">' +
				[
					[labelCompany, r.company || t("待核实", "Por verificar")],
					[
						t("发运", "Envío"),
						[tr(r.mode), r.carrier || r.forwarder].filter(Boolean).join(" · "),
					],
					[t("装箱", "Carga"), loadParts(r).join(" · ")],
					r.delivered_on
						? [t("实际到厂", "Llegada real"), r.delivered_on]
						: r.signed_on
						? [t("签收", "Entrega"), r.signed_on]
						: [t("预计到厂", "Llegada estimada"), r.eta],
				]
					.filter(([, value]) => value)
					.map(
						([name, value]) => "<div>" + hint(name) + "<b>" + esc(value) + "</b></div>"
					)
					.join("") +
				"</div>"
			);
		}
		function progressPanel(r, index, start = false, payable = null, notice = null) {
			if (!r) return;
			const scans = timeline(r);
			const fromList = !payable && screen === "list";
			const details =
				fromList && index >= 0
					? btn(r.can_dispatch ? dispatchLabel(r) : t("详情", "Detalles"), "details")
					: "";
			const editable =
				!payable &&
				r.tracking &&
				(r.waybill_revision || r.excel?.sheet_ref || r.tracking_ref);
			const datesEditable = !payable && r.can_dispatch && r.stage !== "待发货";
			const rail = showRail(
				r.tracking || r.name,
				'<div class="it-split"><section class="it-dock"><div class="it-dock-actions">' +
					progressHeader(r) +
					(payable ? "" : historyButton(r, index)) +
					details +
					"</div>" +
					facts(r) +
					'<div class="it-dock-actions">' +
					(r.approval_no
						? hint(t("审批号 ", "Folio ") + r.approval_no)
						: r.international
						? hint(r.name)
						: "") +
					'<span data-order></span></div><div class="it-dock-result" role="status"></div>' +
					"<div data-arrivals>" +
					arrivals(r, r.arrival_record ? [r.arrival_record] : []) +
					"</div>" +
					(r.arrival_conflict
						? hint(
								t(
									"运单信息已变更，请复核原收货记录",
									"Cambió la guía. Revisa la recepción."
								)
						  )
						: "") +
					(!payable && r.arrival_revision ? arrivalForm(r, start) : "") +
					'<div data-docs></div><div class="it-dock-goods">' +
					detailRows(
						r,
						index,
						!payable && env.cost && r.detail?.length
							? link(t("成本趋势", "Evolución del costo"), "trend")
							: ""
					) +
					"</div>" +
					'</section><section class="it-route">' +
					(payable?.content || "") +
					'<div class="it-dock-actions">' +
					(hasCarrierTimeline(r)
						? "<h4>" + t("物流轨迹", "Seguimiento") + "</h4>"
						: "") +
					(!r.forwarder_track &&
					env.settings?.rating &&
					/DHL/i.test(r.carrier || r.dhl?.provider || "")
						? btn(t("运费试算", "Cotizar"), "price")
						: "") +
					"</div>" +
					scans +
					(r.scan ? scanView(r.status || "", r.scan) : "") +
					(r.excel ? hint((r.excel.goods_notes || []).join(" · ")) : "") +
					(scans.includes("it-dhl-scans")
						? '<div class="it-dhl-controls">' +
						  btn(t("最早在前", "Más antiguos primero"), "chronological") +
						  btn(t("紧凑显示", "Compacto"), "compact") +
						  "</div>"
						: "") +
					"</section></div>",
				"it-dhl-rail it-shipment-rail",
				(editable ? link(t("编辑运单号", "Editar guía"), "editWaybill") : "") +
					(datesEditable ? link(t("编辑日期", "Editar fechas"), "editDates") : "")
			);
			const get = (selector) => rail.querySelector(selector);
			const message = get(".it-dock-result");
			let info = {},
				saved = false,
				busy = false;
			const notify = (value, error = false) => {
				message.textContent = value;
				message.classList.toggle("is-error", error);
			};
			if (notice) notify(notice.text, !notice.success);
			const refresh = () => {
				get("[data-arrivals]").innerHTML = arrivals(r, info.events || []);
				get("[data-docs]").innerHTML = expenseDocs(info);
				if (info.dingtalk)
					get("[data-order]").innerHTML =
						'<a class="it-link" href="' +
						esc(info.dingtalk) +
						'">' +
						t("钉钉审批原单", "Original en DingTalk") +
						" ↗</a>";
			};
			const hasPanel =
				!!payable ||
				(r.key &&
					(r.arrival_record ||
						(env.cost && (r.batch || r.cost_reference || r.cost_draft))));
			if (hasPanel)
				get("[data-docs]").innerHTML = hint(
					t("正在读取随单资料…", "Cargando documentos…")
				);
			const pending = hasPanel
				? (payable ? Promise.resolve(payable.info) : api("_arrival.panel", { key: r.key }))
						.then((data) => {
							info = data;
							refresh();
							if (info.same_guide) {
								notify(
									t(
										"此运单号已有成本批次。请先编辑运单号，或核对后关联已有批次。",
										"Esta guía ya tiene un lote. Corrige la guía o vincula el lote existente."
									),
									true
								);
								get("[data-docs]").inert = true;
							}
							if (payable && !info.upload)
								notify(
									info.shared
										? t(
												"多票共用审批，不能按单票补传。整单凭证请随付款申请上传。",
												"Varias guías comparten la aprobación. Adjunta el comprobante global en la solicitud de pago."
										  )
										: t(
												"当前批次只读，无法补传。",
												"Este lote es de solo lectura."
										  )
								);
						})
						.catch(() => {
							get("[data-docs]").innerHTML = "";
							notify(
								t(
									"资料读取失败，请重新打开运单",
									"No se pudieron leer los archivos. Vuelve a abrir la guía."
								),
								true
							);
						})
				: Promise.resolve();
			const close = rail.onclose;
			rail.onclose = () => {
				replaceQueue([]);
				close();
				if (payable) return payable.done(saved);
				if (
					saved &&
					!fromList &&
					screen === "inspection" &&
					inspecting === r &&
					r.batch &&
					find("[data-cost]")
				)
					api.cost(find("[data-cost]"), r.batch, r);
				else if (saved && !fromList && screen === "ticket" && d?.name === r.name)
					run(() => open(r.name));
				else if (saved && screen === "list")
					run(async () => {
						rememberList();
						await loadRows(true);
						if (screen === "list") paint();
					});
			};
			rail.addEventListener("cancel", (e) => {
				if (busy) e.preventDefault();
			});
			let queue = [];
			function replaceQueue(next) {
				for (const item of queue) {
					if (item.preview && !next.some((q) => q.preview === item.preview))
						URL.revokeObjectURL(item.preview);
				}
				queue = next;
			}
			function edits(form) {
				const changes = {};
				for (const input of form.querySelectorAll("[data-charge]")) {
					const key = input.dataset.charge,
						fee = info.estimates.values[key];
					const currency = form.elements["currency-" + key].value;
					if (fee && input.value === "" && input.defaultValue === "") continue;
					if (fee && input.value === input.defaultValue && currency === fee.currency)
						continue;
					changes[key] = { amount: input.value, currency };
					if (key.startsWith("other_custom:"))
						changes[key].label = fee
							? fee.label
							: form.querySelector('[data-local-name="' + key + '"]').value.trim();
				}
				return changes;
			}
			function updateSave(form) {
				const submit = form.querySelector('[type="submit"]');
				submit.disabled = busy || (!queue.length && !Object.keys(edits(form)).length);
				submit.textContent =
					t("保存", "Guardar") +
					(queue.length ? " · " + queue.length + t(" 份附件", " archivos") : "");
			}
			function renderQueue() {
				const form = get('[data-submit="upload"]');
				const slots = proofSlots(info, form);
				updateSave(form);
				const rows = new Map();
				queue.forEach(({ file, slot, error, preview }, i) => {
					const status = error
						? "<small>" + esc(error) + "</small>"
						: '<span class="it-unsaved">' + t("待保存", "Sin guardar") + "</span>";
					rows.set(
						slot,
						(rows.get(slot) || "") +
							'<div class="it-queued"><div>' +
							proofFile({ file_name: file.name }, preview) +
							status +
							"</div>" +
							choices("slot-" + i, slots, slot, file.name) +
							'<button type="button" class="it-btn it-link" data-remove="' +
							i +
							'">' +
							t("移除", "Quitar") +
							"</button></div>"
					);
				});
				for (const slot of Object.keys(slots)) {
					const list = form.querySelector('[data-queue="' + slot + '"]');
					if (list) list.innerHTML = rows.get(slot) || "";
				}
			}
			rail.addEventListener("input", ({ target }) => {
				if (target.form?.dataset.submit === "confirm") target.form.dataset.edited = "1";
				if (target.dataset.charge) updateSave(target.form);
				if (target.dataset.localName) renderQueue();
			});
			rail.addEventListener("change", (e) => {
				const input = e.target;
				if (input.name === "issue")
					input.form.elements.note.required = input.value !== "ok";
				if (input.name?.startsWith("currency-")) renderQueue();
				if (input.name?.startsWith("slot-")) {
					queue[Number(input.name.slice(5))].slot = input.value;
					return renderQueue();
				}
				if (input.name === "replacement") {
					const file = input.files[0];
					input.value = "";
					if (file) confirmProof(input.dataset.replace, file);
					return;
				}
				if (input.name !== "evidence") return;
				for (const file of input.files) {
					if (
						queue.some(
							(q) =>
								q.file.name === file.name &&
								q.file.size === file.size &&
								q.file.lastModified === file.lastModified
						)
					)
						continue;
					const preview = proofPreview(file);
					queue.push({ file, slot: input.dataset.proof, preview });
				}
				input.value = "";
				renderQueue();
			});
			async function saveExpenses(submit, changes) {
				const failed = [],
					total = queue.length;
				if (info.draft) {
					const batch = await post("_costs.connect", {
						name: r.name,
						modified: info.draft,
					});
					saved = true;
					recentYears.clear();
					delete r.waybill_revision;
					get('[data-act="editWaybill"]')?.remove();
					const current = await api("_arrival.panel", { key: r.key });
					if (current.batch !== batch || !current.upload || !current.estimates?.revision)
						throw Error(
							t(
								"费用资料已更新，请重新打开运单",
								"Vuelve a abrir la guía para actualizar los gastos"
							)
						);
					info = current;
					r.cost_reference = batch;
					r.cost_draft = false;
					r.has_voucher = r.fee_recorded = false;
				}
				if (Object.keys(changes).length) {
					const body = new FormData();
					body.set("key", r.key);
					body.set("revision", info.upload);
					body.set("fee_revision", info.estimates.revision);
					body.set("amounts", JSON.stringify(changes));
					info.estimates = await api.submitShipment("save_estimates", body);
					r.fee_recorded = Object.values(info.estimates.values).some(
						(f) => Number(f.amount) > 0
					);
					changed = saved = true;
					recentYears.clear();
				}
				for (const [index, item] of queue.entries()) {
					submit.textContent = t("上传中 ", "Subiendo ") + (index + 1) + " / " + total;
					const body = new FormData();
					body.set("key", r.key);
					body.set("revision", info.upload);
					body.set("slot", item.slot);
					body.set("evidence", item.file);
					try {
						const doc = await api.submitShipment("upload", body);
						(info.documents ||= []).unshift(doc);
						if (!["commercial_invoice", "other", "deposit"].includes(item.slot))
							r.has_voucher = true;
						changed = saved = true;
						recentYears.clear();
					} catch (err) {
						failed.push({ ...item, error: err.message });
					}
				}
				replaceQueue(failed);
				get(".it-progress").outerHTML = progressHeader(r);
				get("[data-docs]").innerHTML = expenseDocs(info);
				renderQueue();
				const amountsSaved = Object.keys(changes).length
					? t("暂估金额已保存", "Estimaciones guardadas")
					: "";
				const progress = total
					? t("已上传 ", "Subidos ") + (total - failed.length) + " / " + total
					: "";
				notify(
					[amountsSaved, progress].filter(Boolean).join(" · ") +
						(failed.length
							? t("，请核对下方未成功的文件", ". Revisa los archivos pendientes.")
							: ""),
					!!failed.length
				);
			}
			rail.addEventListener("submit", async (e) => {
				e.preventDefault();
				if (busy) return;
				const form = e.target,
					uploading = form.dataset.submit === "upload";
				const changes = uploading ? edits(form) : {};
				if (uploading && (!info.upload || !(queue.length || Object.keys(changes).length)))
					return;
				const body = uploading ? null : new FormData(form);
				if (
					!uploading &&
					r.boxes &&
					body.get("issue") === "ok" &&
					+body.get("boxes") !== +r.boxes
				) {
					return notify(
						t(
							"箱数不符，请选择差异类型并备注",
							"Las cajas no coinciden. Indica la diferencia y agrega una nota."
						),
						true
					);
				}
				busy = true;
				const submit = form.querySelector('[type="submit"]');
				submit.disabled = get("[data-dismiss]").disabled = true;
				notify(t("保存中…", "Guardando…"));
				try {
					await pending;
					if (uploading) {
						form.querySelectorAll("input, select, button").forEach(
							(el) => (el.disabled = true)
						);
						try {
							return await saveExpenses(submit, changes);
						} finally {
							form.querySelectorAll("input, select, button").forEach(
								(el) => (el.disabled = false)
							);
						}
					}
					if (
						info.same_guide &&
						!(await api.confirm(
							t(
								"此单号已有成本批次，到厂登记后不能直接改号。已核实运单号无误？",
								"Esta guía ya tiene un lote y no podrá editarse tras la recepción. ¿Verificaste la guía?"
							)
						))
					) {
						return notify(t("请先核对运单号", "Revisa la guía"));
					}
					body.set("key", r.key);
					body.set("revision", r.arrival_revision);
					const event = await api.submitShipment("confirm", body);
					changed = saved = true;
					recentYears.clear();
					(info.events ||= []).push(event);
					r.arrival_record = event;
					if (info.draft && event.modified) info.draft = event.modified;
					if (r.waybill_revision) {
						delete r.waybill_revision;
						get('[data-act="editWaybill"]')?.remove();
					}
					delete r.arrival_revision;
					if (datesEditable && event.issue === "ok") {
						r.can_dispatch = false;
						get('[data-act="editDates"]')?.remove();
					}
					get(".it-receive").remove();
					if (event.issue === "ok") r.delivered_on = event.date;
					r.node = event.issue === "ok" ? "已到厂" : "待核对";
					get(".it-progress").outerHTML = progressHeader(r);
					get(".it-facts").outerHTML = facts(r);
					get("[data-arrivals]").innerHTML = arrivals(r, info.events);
					notify(
						event.issue === "ok"
							? t("到厂已登记", "Llegada registrada")
							: t(
									"差异已登记，保留跟进",
									"Diferencia registrada. Sigue en revisión."
							  )
					);
					if (screen === "inspection") {
						const header = find(".it-ticket-head");
						header.querySelector(".it-progress").outerHTML = progressHeader(r);
						header.querySelector('[data-act="arrival"]')?.remove();
						header.querySelector(".it-facts").outerHTML = facts(r);
					}
				} catch (err) {
					notify(err.message, true);
				} finally {
					busy = false;
					get("[data-dismiss]").disabled = false;
					if (uploading) updateSave(get('[data-submit="upload"]'));
					else submit.disabled = false;
					message.scrollIntoView({ block: "nearest" });
				}
			});
			function readyToCorrect() {
				if (!rail.open || busy) return false;
				if (screen === "ticket" && dirty) {
					notify(t("请先保存发货资料", "Guarda primero los datos del envío"), true);
					return false;
				}
				if (
					queue.length ||
					get('[data-submit="upload"] [type="submit"]')?.disabled === false ||
					get('[data-submit="confirm"]')?.dataset.edited
				) {
					notify(
						t(
							"请先保存或取消未完成的费用、凭证或收货登记",
							"Guarda o cancela los cambios de gastos, archivos o recepción"
						),
						true
					);
					message.scrollIntoView({ block: "nearest" });
					return false;
				}
				return true;
			}
			function confirmProof(id, file) {
				const doc = info.documents?.find((item) => item.name === id && !item.reference);
				if (!doc?.proof_revision || !info.upload || !readyToCorrect()) return;
				const preview = proofPreview(file);
				const line = (label, name, src) =>
					'<div class="it-proof-compare"><b>' +
					label +
					"</b>" +
					(src ? '<img src="' + esc(src) + '" alt="">' : "") +
					"<span>" +
					esc(name) +
					"</span></div>";
				const title = file
					? t("替换凭证", "Reemplazar comprobante")
					: t("删除凭证", "Eliminar comprobante");
				const {
					rail: modal,
					save,
					warning,
					lock,
				} = correctionForm(
					title,
					stack(r.tracking || r.name, doc.source_doc_no) +
						line(
							t("原文件", "Actual"),
							doc.file_name,
							/\.pdf$/i.test(doc.url) ? "" : doc.url
						) +
						(file ? line(t("新文件", "Nuevo"), file.name, preview) : ""),
					"<p>" +
						t(
							"物流跟踪和物流应付会同步更新，费用金额不变。原文件删除后无法恢复。",
							"Se actualizarán el seguimiento y los pagos sin cambiar el importe. No podrás recuperar el archivo original."
						) +
						"</p>",
					file ? t("确认替换", "Reemplazar") : t("确认删除", "Eliminar")
				);
				if (!file) save.classList.add("it-delete-confirm");
				if (preview)
					modal.addEventListener("close", () => URL.revokeObjectURL(preview), {
						once: true,
					});
				modal.querySelector("form").onsubmit = async (event) => {
					event.preventDefault();
					if (busy || !rail.open) return;
					const body = new FormData();
					body.set("key", r.key);
					body.set("revision", info.upload);
					body.set("attachment", doc.name);
					body.set("proof_revision", doc.proof_revision);
					body.set("action", file ? "replace" : "remove");
					if (file) body.set("evidence", file);
					busy = true;
					lock(true);
					try {
						info = await api.submitShipment("correct_proof", body);
					} catch (error) {
						warning.textContent = error.message;
						return;
					} finally {
						busy = false;
						lock(false);
					}
					saved = changed = true;
					recentYears.clear();
					r.has_voucher = info.documents.some(
						(d) =>
							!d.reference &&
							!["commercial_invoice", "other", "deposit"].includes(d.slot)
					);
					get(".it-progress").outerHTML = progressHeader(r);
					refresh();
					modal.close();
					notify(
						file
							? t("凭证已替换", "Comprobante reemplazado")
							: t("凭证已删除", "Comprobante eliminado")
					);
					message.scrollIntoView({ block: "nearest" });
				};
			}
			rail.addEventListener("click", (e) => {
				const b = e.target.closest("button");
				if (!b || busy) return;
				if (b.dataset.paymentProof !== undefined) {
					if (
						queue.length ||
						get('[data-submit="upload"] [type="submit"]')?.disabled === false
					)
						return notify(
							t("请先保存运单修改", "Guarda primero los cambios del envío"),
							true
						);
					const p = info.payment_proofs[b.dataset.paymentProof];
					rail.close();
					return frappe.set_route("operations-" + p.view, {
						freight_operation: p.operation,
					});
				}
				if (b.dataset.deleteProof) return confirmProof(b.dataset.deleteProof);
				if (b.dataset.act === "add-local" && info.estimates?.can_add_local) {
					const key = "other_custom:" + crypto.randomUUID().replace(/-/g, "");
					const add = b.closest(".it-local-add");
					add.insertAdjacentHTML(
						"beforebegin",
						proofLine(
							key,
							t("其他费用", "Otro gasto"),
							{ editable: true, draft: true, currency: "MXN", amount: "" },
							[],
							true
						)
					);
					add.previousElementSibling.querySelector("[data-local-name]").focus();
					return renderQueue();
				}
				if (b.dataset.dropLocal) {
					replaceQueue(queue.filter((item) => item.slot !== b.dataset.dropLocal));
					b.closest(".it-proof-line").remove();
					return renderQueue();
				}
				if (b.dataset.remove !== undefined) {
					replaceQueue(queue.filter((_, i) => i !== Number(b.dataset.remove)));
					return renderQueue();
				}
				if (b.dataset.photos) return api.photos(JSON.parse(b.dataset.photos));
				if (b.dataset.photo && payable)
					return window.open(b.dataset.photo, "_blank", "noopener");
				if (b.dataset.photo) return api.photos([b.dataset.photo], (url) => url);
				const action = b.dataset.act;
				if (
					(action === "editWaybill" && editable) ||
					(action === "editDates" && datesEditable)
				) {
					if (!readyToCorrect()) return;
					return run(async () => {
						// The list may include estimates supplied by the carrier. Edit only the saved ERP dates.
						let ticket;
						if (action === "editDates") {
							try {
								ticket = await api("_desk.detail", { name: r.name });
							} catch (error) {
								return notify(
									error.message ||
										t("请重新打开运单", "Vuelve a abrir el envío"),
									true
								);
							}
							if (!readyToCorrect()) return;
							if (
								!ticket.can_dispatch ||
								!ticket.dispatch ||
								ticket.stage === "待发货"
							)
								return notify(
									t(
										"发货资料已变更，请刷新列表",
										"Los datos cambiaron. Actualiza la lista"
									),
									true
								);
						}
						return editRegister(action, index, {
							row: r,
							ticket,
							close() {
								saved = false;
								rail.close();
							},
						});
					});
				}
				if (action === "purchaseHistory") return purchaseHistory(r);
				if (action === "details") {
					rail.close();
					return run(() => act("open", String(index)));
				}
				if (action === "price") return ratePanel(r);
				if (action === "trend") return trendPanel(r);
				if (action === "chronological" || action === "compact") {
					b.setAttribute("aria-pressed", String(rail.classList.toggle("is-" + action)));
					if (action === "chronological") get(".it-route").scrollTop = 0;
				}
			});
			return rail;
		}
		function priceChart(points) {
			const min = Math.min(...points.map((p) => p.price)),
				max = Math.max(...points.map((p) => p.price));
			const pad = (max - min || max) * 0.15;
			const x = (i) => (points.length === 1 ? 334 : 84 + (i * 508) / (points.length - 1));
			const y = (price) => 169 - ((price - min + pad) * 146) / (max - min + 2 * pad);
			const series = [true, false]
				.map((final) => {
					const selected = points
						.map((p, i) => ({ ...p, x: x(i), y: y(p.price) }))
						.filter((p) => p.confirmed === final);
					if (!selected.length) return "";
					return (
						'<g class="' +
						(final ? "it-final" : "it-trial") +
						'"><polyline points="' +
						selected.map((p) => p.x + "," + p.y).join(" ") +
						'"/>' +
						selected
							.map(
								(p) =>
									'<circle tabindex="0" r="4" cx="' +
									p.x +
									'" cy="' +
									p.y +
									'"><title>' +
									esc(
										[p.date, p.batch, qty(p.price) + " RMB/" + p.unit].join(
											" · "
										)
									) +
									"</title></circle>"
							)
							.join("") +
						"</g>"
					);
				})
				.join("");
			return (
				'<svg viewBox="0 0 620 210" role="img" aria-label="' +
				t("各批次综合单价", "Costo por lote") +
				'">' +
				(max === min ? [min] : [max, (max + min) / 2, min])
					.map(
						(p) =>
							'<path d="M78 ' +
							y(p) +
							' H604"/><text x="69" y="' +
							(y(p) + 4) +
							'" text-anchor="end">' +
							qty(round(p)) +
							"</text>"
					)
					.join("") +
				series +
				'<text x="78" y="198">' +
				esc(points[0].date) +
				"</text>" +
				(points.length > 1
					? '<text x="600" y="198" text-anchor="end">' +
					  esc(points.at(-1).date) +
					  "</text>"
					: "") +
				"</svg>"
			);
		}
		function reviewExpenses() {
			const rail = showRail(
				t("费用待核对", "Revisar gastos"),
				'<div class="it-dock-actions"><span data-sync></span>' +
					link(t("刷新", "Actualizar"), "reload") +
					'</div><nav class="it-tabs"></nav><div data-expenses aria-live="polite"></div>',
				"it-expenses"
			);
			const tabs = rail.querySelector("nav"),
				host = rail.querySelector("[data-expenses]");
			const groups = {
				review: t("待关联", "Por vincular"),
				pending: tr("审批中"),
				proof: t("待补凭证", "Faltan comprobantes"),
			};
			const categories = {
				"": t("按原单识别费用", "Identificar por solicitud"),
				bill: t("国际运费", "Flete internacional"),
				tax_certificate: tr("进口税费"),
				clearance_fee: tr("清关费"),
				destination_delivery: tr("当地配送费"),
				express_surcharge: tr("快递附加费"),
				卸柜操作费: t("卸柜操作费", "Descarga"),
				仓储费: t("仓储费", "Almacenaje"),
				滞箱费: t("滞箱费", "Demoras"),
				deposit: t("保证金 · 仅留档", "Garantía · Solo archivo"),
			};
			function reason(key) {
				if (["check_shipment", "unknown_number"].includes(key))
					return t("未找到唯一运单", "No hay una guía única");
				if (
					[
						"amount_conflict",
						"check_existing",
						"document_in_use",
						"settlement_in_use",
					].includes(key)
				)
					return t(
						"已有金额或凭证，需排除重复",
						"Revisa importes o documentos ya registrados"
					);
				if (["protected", "not_writable", "changed_fee"].includes(key))
					return t("费用已确认或批次不可编辑", "Gasto confirmado o lote bloqueado");
				if (key === "check_ddp")
					return t("DDP 税费需核对报价", "Verifica los impuestos incluidos en DDP");
				if (key === "check_breakdown")
					return t(
						"核对费用类型，合并款需先拆分",
						"Verifica el concepto y separa los pagos mixtos"
					);
				if (key === "company_mismatch")
					return t("费用承担公司待核对", "Verifica la empresa responsable");
				if (key === "duplicate_guide") return t("运单号重复", "Guía duplicada");
				if (key === "missing_guide_proof")
					return t("缺本票凭证", "Falta comprobante por guía");
				if (key === "changed_document") return t("凭证有变动", "Comprobante modificado");
				if (key === "check_amount")
					return t("明细与申请金额不符", "El desglose no cuadra");
				if (key === "mode_mismatch")
					return t("运输方式不符", "Modo de transporte distinto");
				return t(
					"请核对原单、费用及凭证",
					"Verifica la solicitud, los gastos y sus comprobantes"
				);
			}
			let group = "review",
				entries = [],
				saving = false;
			const args = (e) => ({ number: e.number, stamp: e.stamp });
			function guideList(e) {
				if (!e.pooled) return "";
				const list = e.guides || [];
				if (!list.length) return hint(reason(e.reason || "check_breakdown"));
				const issues = list.filter(
					(g) =>
						g.mixed_cargo ||
						(g.allocation_cents && !g.linked_pending) ||
						["review", "failed"].includes(g.status)
				).length;
				return (
					"<details><summary>" +
					esc(
						t("DHL 进口清关", "Despacho de importación DHL") +
							" · " +
							list.length +
							t(" 条明细", " partidas") +
							(issues ? " · " + issues + " " + tr("待核对") : "")
					) +
					"</summary>" +
					table(
						[t("运单号", "Guía"), labelCompany, "MXN", t("核对结果", "Resultado")],
						list
							.map((g) => {
								const shares = Object.entries(g.allocation_cents || {});
								const companies =
									shares.length > 1
										? shares
												.map(
													([name, cents]) =>
														esc(name) + " · " + money(cents / 100)
												)
												.join("<br>")
										: esc(g.company || t("待分摊", "Por distribuir"));
								const state = g.linked_pending
									? tag(
											t(
												"已关联 · 通过后暂估",
												"Vinculado · Estimar al aprobar"
											),
											"good"
									  ) +
									  (g.mixed_cargo
											? " " +
											  tag(
													t("合寄待核实", "Verificar envío conjunto"),
													"warm"
											  )
											: "")
									: shares.length
									? tag(
											shares.length > 1
												? t(
														"已分摊 · 暂估待核对",
														"Distribuido · Revisar estimación"
												  )
												: t("暂估待核对", "Revisar estimación"),
											"warm"
									  )
									: g.reason
									? tag(reason(g.reason), "warm")
									: g.status === "pending"
									? tr("审批中")
									: tag(t("已关联", "Vinculado"), "good");
								return row([esc(g.guide), companies, money(g.amount), state]);
							})
							.join("")
					) +
					"</details>"
				);
			}
			function entry(e, i) {
				const state =
					group === "pending"
						? t("通过后在每日同步中处理", "Se procesa tras la aprobación")
						: group === "proof"
						? t("已关联，仅缺凭证", "Ya vinculado. Faltan comprobantes")
						: reason(e.reason);
				const docs = e.documents
					.map((d, j) => {
						if (!d.available)
							return hint(d.name + t(" · 请在钉钉查看", " · Consultar en DingTalk"));
						const href =
							"/api/method/deeplinkerp_branding.services.logistics_gastos.proof?" +
							new URLSearchParams({ ...args(e), index: j });
						return (
							"<details><summary>" +
							esc(d.name) +
							"</summary><template>" +
							(/\.pdf$/i.test(d.name)
								? '<object type="application/pdf" data="' +
								  esc(href) +
								  '"></object>'
								: '<img loading="lazy" alt="' +
								  esc(d.name) +
								  '" src="' +
								  esc(href) +
								  '">') +
							'</template><a href="' +
							esc(href) +
							'" download>' +
							t("下载原件", "Descargar archivo") +
							"</a></details>"
						);
					})
					.join("");
				return (
					'<article data-index="' +
					i +
					'"><div class="it-dock-actions">' +
					stack(e.number, state) +
					'<a href="' +
					esc(e.url) +
					'">' +
					t("钉钉原单", "Original en DingTalk") +
					" ↗</a></div>" +
					e.parts
						.map(
							(p) =>
								'<div class="it-exp-line"><div>' +
								stack(p.company, p.note) +
								"</div><strong>" +
								esc(e.currency + " " + p.amount) +
								"</strong></div>"
						)
						.join("") +
					guideList(e) +
					'<div class="it-proofs">' +
					(docs || hint(t("暂无可用凭证", "Sin comprobantes disponibles"))) +
					"</div>" +
					(group !== "review" || e.pooled
						? ""
						: e.parts.length !== 1
						? hint(t("多行合并款请先核对分摊", "Revisa el desglose antes de asignar"))
						: '<form class="it-trend-query"><input type="search" required class="it-input" name="query" placeholder="' +
						  t(
								"输入运单号、柜号、审批号或物料",
								"Guía, contenedor, folio o artículo"
						  ) +
						  '">' +
						  submitLabel(t("查找物流单", "Buscar envío")) +
						  "</form><div data-results></div>") +
					"</article>"
				);
			}
			// Avoid fetching every private proof in a consolidated statement when opening the queue.
			host.addEventListener(
				"toggle",
				({ target }) => {
					if (!target.open) return;
					const preview = target.querySelector(":scope > template");
					if (preview) preview.replaceWith(preview.content);
				},
				true
			);
			function draw() {
				tabs.innerHTML = Object.entries(groups)
					.map(([k, label]) =>
						btn(
							label + " " + entries.filter((e) => e.status === k).length,
							"group",
							k,
							group === k ? "it-active" : ""
						)
					)
					.join("");
				host.innerHTML =
					entries.map((e, i) => (e.status === group ? entry(e, i) : "")).join("") ||
					empty(
						group === "review"
							? t(
									"暂无需要手动关联的已通过费用",
									"No hay gastos aprobados por vincular"
							  )
							: t("暂无记录", "Sin registros")
					);
			}
			async function load() {
				const reload = rail.querySelector('[data-act="reload"]');
				reload.disabled = true;
				tabs.innerHTML = "";
				host.textContent = t("正在核对钉钉原单…", "Consultando DingTalk…");
				try {
					const result = await api("_gastos.review_queue");
					entries = result.rows;
					rail.querySelector("[data-sync]").textContent = result.synced
						? t("上次同步 ", "Última sincronización ") + result.synced.slice(0, 16)
						: t("等待首次同步", "Sin sincronizar");
					draw();
				} catch {
					host.textContent = t(
						"读取失败，请刷新重试",
						"No se pudo consultar. Actualiza la lista."
					);
				} finally {
					reload.disabled = false;
				}
			}
			rail.onsubmit = async (ev) => {
				ev.preventDefault();
				const form = ev.target,
					article = form.closest("article"),
					e = entries[article.dataset.index];
				const result = article.querySelector("[data-results]"),
					submit = form.querySelector("button");
				const query = form.elements.query.value.trim();
				if (!query || saving) return;
				submit.disabled = true;
				result.textContent = t("查询中…", "Buscando…");
				try {
					const options = await api("_gastos.shipments", { ...args(e), query });
					article.options = options;
					result.innerHTML = options.length
						? options
								.map(
									(o, j) =>
										'<label class="it-target"><input type="radio" name="target-' +
										article.dataset.index +
										'" value="' +
										j +
										'"><span>' +
										stack(
											[o.guide, tr(o.mode), o.company]
												.filter(Boolean)
												.join(" · "),
											[
												o.date,
												o.approval !== o.guide && o.approval,
												o.summary,
											]
												.filter(Boolean)
												.join(" · ")
										) +
										"</span></label>"
								)
								.join("") +
						  '<div class="it-dock-actions">' +
						  choices("category", categories, "", t("费用类型", "Concepto")) +
						  primary(t("确认关联", "Confirmar vínculo"), "associate") +
						  "</div>" +
						  hint(
								t(
									"金额只作暂估，凭证待财务核对。保证金仅留档。",
									"Importe estimado, pendiente de revisión. Garantías solo en archivo."
								)
						  ) +
						  '<div role="alert"></div>'
						: hint(
								t(
									"未找到可编辑的同类物流单，请核对单号、公司和运输方式",
									"Sin envíos editables. Verifica la guía, empresa y modo."
								)
						  );
				} catch {
					result.textContent = t("查询失败，请刷新", "Error al buscar. Actualiza.");
				} finally {
					submit.disabled = false;
				}
			};
			rail.oncancel = (ev) => {
				if (saving) ev.preventDefault();
			};
			rail.onclick = async (ev) => {
				const b = ev.target.closest("[data-act]");
				if (!b || saving) return;
				if (b.dataset.act === "reload") return load();
				if (b.dataset.act === "group") {
					group = b.dataset.id;
					return draw();
				}
				if (b.dataset.act !== "associate") return;
				const article = b.closest("article"),
					e = entries[article.dataset.index];
				const choice = article.querySelector("input:checked"),
					msg = article.querySelector('[role="alert"]');
				if (!choice) {
					msg.textContent = t("请选择一票物流单", "Selecciona un envío");
					return;
				}
				const { key, identity } = article.options[choice.value];
				const category = article.querySelector("select").value;
				saving = b.disabled = rail.querySelector("[data-dismiss]").disabled = true;
				try {
					const result = await post("_gastos.associate", {
						...args(e),
						key,
						identity,
						category,
					});
					if (result.status === "review") {
						msg.textContent = reason(result.reason);
						return;
					}
					entries.splice(entries.indexOf(e), 1);
					recentYears.clear();
					draw();
					host.insertAdjacentHTML(
						"afterbegin",
						'<p role="status">' +
							esc(
								e.number +
									" · " +
									(result.status === "deposit"
										? t("保证金已留档", "Garantía archivada")
										: result.status === "matched"
										? t("已关联原费用，未重复计费", "Vinculado sin duplicar")
										: t("已关联，按暂估保存", "Vinculado como estimación"))
							) +
							"</p>"
					);
				} catch {
					msg.textContent = t(
						"请刷新核对原单和关联结果",
						"Actualiza y verifica la solicitud y el vínculo."
					);
				} finally {
					saving = b.disabled = rail.querySelector("[data-dismiss]").disabled = false;
				}
			};
			load();
		}
		function trendPanel(r) {
			const codes = [...new Set((r?.detail || []).map((g) => g.item).filter(Boolean))];
			const rail = showRail(
				t("物料成本趋势", "Evolución del costo por artículo"),
				'<form class="it-trend-query"><input class="it-input" name="code" list="it-codes" required maxlength="140" value="' +
					esc(codes[0]) +
					'" placeholder="' +
					t("输入完整物料编码", "Código del artículo") +
					'" aria-label="' +
					t("物料编码", "Artículo") +
					'"><datalist id="it-codes">' +
					codes.map((code) => '<option value="' + esc(code) + '"></option>').join("") +
					"</datalist>" +
					submitLabel(t("查询", "Buscar")) +
					'</form><div class="it-legend"><span>' +
					t("已确认", "Confirmado") +
					'</span><label><input type="checkbox" checked> ' +
					t("显示试算", "Incluir estimaciones") +
					'</label></div><div data-series aria-live="polite"></div>',
				"it-trend-rail"
			);
			const form = rail.querySelector("form"),
				showTrial = rail.querySelector('[type="checkbox"]');
			const host = rail.querySelector("[data-series]");
			let data = [],
				requested = 0,
				code = "";
			function draw() {
				const visible = data.filter((p) => p.confirmed || showTrial.checked);
				const units = [...new Set(visible.map((p) => p.unit))];
				host.innerHTML =
					units
						.map((unit) => {
							const list = visible.filter((p) => p.unit === unit);
							return (
								"<section><h4>" +
								esc(code + " · RMB / " + unit) +
								"</h4>" +
								(list.length > 1
									? priceChart(list)
									: hint(
											t(
												"仅一个批次，暂无可比趋势",
												"Solo un lote. Sin tendencia comparable."
											)
									  )) +
								table(
									[
										t("批次日期", "Fecha"),
										t("批次 / 运单", "Lote / Guía"),
										labelQty,
										t("综合单价", "Costo unitario"),
										t("状态", "Estado"),
									],
									[...list]
										.reverse()
										.map((p) =>
											row([
												esc(p.date),
												stack(p.batch, p.guide),
												qty(p.qty),
												"<b>" + qty(p.price) + "</b>",
												p.confirmed
													? tag(t("已确认", "Confirmado"), "green")
													: tag(t("试算", "Estimado"), "warm"),
											])
										)
										.join("")
								) +
								"</section>"
							);
						})
						.join("") ||
					empty(t("暂无可比较的核算结果", "No hay resultados comparables"));
				host.innerHTML += hint(
					t(
						"按批次日期排列，同批同单位按发货量加权。已修改待重算的批次不计入。",
						"Por fecha del lote, ponderado por cantidad enviada y unidad. Se excluyen lotes pendientes de recálculo."
					)
				);
			}
			form.onsubmit = async (e) => {
				e.preventDefault();
				const item = form.elements.code.value.trim(),
					id = ++requested;
				if (!item) return;
				host.textContent = t("正在查询…", "Consultando…");
				try {
					const result = await api("_arrival.trend", { item });
					if (id !== requested) return;
					code = item;
					data = result;
					draw();
				} catch {
					if (id === requested)
						host.textContent = t(
							"查询失败，请重试",
							"No se pudo consultar. Intenta de nuevo."
						);
				}
			};
			showTrial.onchange = draw;
			if (codes.length) form.requestSubmit();
			else form.elements.code.focus();
		}
		function nextShipDay() {
			const ship = new Date(env.today + "T00:00:00Z");
			do {
				ship.setUTCDate(ship.getUTCDate() + 1);
			} while (ship.getUTCDay() === 0 || ship.getUTCDay() === 6);
			return ship.toISOString().slice(0, 10);
		}
		function ratePanel(r) {
			const boxKeys = ["count", "weight", "length", "width", "height"];
			const labels = [
				t("箱数", "Cajas"),
				"kg",
				t("长", "Largo"),
				t("宽", "Ancho"),
				t("高", "Alto"),
			];
			const control = (k, v, attrs = "") =>
				'<input class="it-input" name="' +
				k +
				'" required value="' +
				esc(v) +
				'" ' +
				attrs +
				">";
			const pack = () =>
				'<div class="it-dhl-pack">' +
				boxKeys
					.map((k, j) =>
						control(
							k,
							j ? "" : 1,
							'type="number" aria-label="' +
								labels[j] +
								'" ' +
								(j ? 'min="0.001" step="any"' : 'min="1" step="1" max="99"')
						)
					)
					.join("") +
				'<button class="it-btn" type="button" data-drop aria-label="' +
				t("删除", "Eliminar") +
				'">×</button></div>';
			const rail = showRail(
				t("DHL 运费试算", "Cotizador DHL"),
				(r
					? hint(
							[
								r.tracking,
								r.boxes && r.boxes + t(" 箱", " cajas"),
								r.gross_kg && r.gross_kg + " kg",
							]
								.filter(Boolean)
								.join(" · ")
					  )
					: "") +
					'<form class="it-dhl-rates"><div class="it-dhl-address">' +
					field(
						t("中国 · 发货城市", "China · Origen"),
						control("origin", "GUANGZHOU", 'maxlength="45"')
					) +
					field(
						t("邮编", "C.P."),
						control("origin_zip", "510000", 'pattern="[0-9]{6}" inputmode="numeric"')
					) +
					field(
						t("墨西哥 · 收货城市", "México · Destino"),
						control("destination", "TIZAYUCA", 'maxlength="45"')
					) +
					field(
						t("邮编", "C.P."),
						control(
							"destination_zip",
							"43804",
							'pattern="[0-9]{5}" inputmode="numeric"'
						)
					) +
					"</div>" +
					hint(
						t(
							"默认广州至 Tizayuca，请核对本票地址。",
							"Verifica las ciudades y códigos postales."
						)
					) +
					'<div class="it-dhl-value">' +
					field(
						t("发货日", "Fecha de envío"),
						control("date", nextShipDay(), 'type="date" min="' + esc(env.today) + '"')
					) +
					field(
						t("申报总货值", "Valor declarado"),
						control("value", "", 'type="number" step="0.01" min="0.01"')
					) +
					field(
						t("币种", "Moneda"),
						'<select class="it-input" name="currency"><option>USD</option><option>CNY</option><option>MXN</option></select>'
					) +
					"</div><strong>" +
					t("每箱实重与尺寸（kg / cm）", "Peso y dimensiones por caja (kg / cm)") +
					"</strong>" +
					'<div class="it-dhl-pack">' +
					labels.map((l) => "<span>" + l + "</span>").join("") +
					"</div>" +
					"<div data-packs>" +
					pack() +
					'</div><div class="it-bar"><button class="it-btn" type="button" data-more>' +
					t("＋ 添加箱型", "＋ Agregar cajas") +
					"</button><span data-totals></span></div>" +
					'<button type="submit" class="it-btn it-primary">' +
					t("查询预估运费", "Consultar tarifa") +
					"</button></form>" +
					'<div role="status" data-prices></div>' +
					hint(
						t(
							"仅供发货前试算，最终费用以账单为准。",
							"Tarifa estimada. El cobro final depende de la factura."
						)
					),
				"it-rate-rail"
			);
			const form = rail.querySelector("form"),
				area = form.querySelector("[data-packs]");
			const prices = rail.querySelector("[data-prices]");
			const groups = () =>
				Array.from(area.children, (line) =>
					Object.fromEntries(
						boxKeys.map((k) => [k, line.querySelector('[name="' + k + '"]').value])
					)
				);
			function refreshQuote() {
				prices.replaceChildren();
				const boxes = groups();
				const count = boxes.reduce((a, x) => a + Number(x.count), 0);
				const kg = boxes.reduce((a, x) => a + x.count * x.weight, 0);
				form.querySelector("[data-totals]").textContent =
					count + t(" 箱 · ", " cajas · ") + qty(kg) + " kg";
				area.querySelector("[data-drop]").disabled = boxes.length === 1;
			}
			form.oninput = refreshQuote;
			form.querySelector("[data-more]").onclick = () => {
				area.insertAdjacentHTML("beforeend", pack());
				refreshQuote();
				area.lastElementChild.querySelector("input").select();
			};
			area.onclick = (e) => {
				const button = e.target.closest("[data-drop]");
				if (button && area.children.length > 1) {
					button.parentNode.remove();
					refreshQuote();
				}
			};
			refreshQuote();
			form.onsubmit = async (e) => {
				e.preventDefault();
				const data = Object.fromEntries(new FormData(form));
				for (const key of boxKeys) delete data[key];
				data.boxes = groups();
				const fields = form.querySelectorAll("input,select,button");
				fields.forEach((el) => (el.disabled = true));
				const errors = {
					route: t(
						"此路线或日期暂无报价，请核对邮编、发货日和包装。",
						"Verifica códigos postales, fecha y cajas."
					),
					auth: t("请管理员核对 MyDHL 正式账号", "Verifica la cuenta de MyDHL"),
					disabled: t("尚未配置 MyDHL", "MyDHL no está configurado"),
					limit: t("查询次数已达上限", "Límite de consultas alcanzado"),
					unavailable: t(
						"暂时无法获取报价，请稍后重试",
						"No se pudo consultar la tarifa. Inténtalo más tarde."
					),
				};
				prices.textContent = t("正在查询 DHL…", "Consultando DHL…");
				try {
					const result = await api(
						"_mydhl.rates",
						{ values: JSON.stringify(data) },
						"POST"
					);
					if (!result?.options?.length) {
						prices.textContent = errors[result?.error] || errors.unavailable;
						return;
					}
					const fee = {
						"DEMAND SURCHARGE": t("需求附加费", "Recargo por demanda"),
						"FUEL SURCHARGE": t("燃油附加费", "Combustible"),
					};
					prices.innerHTML = result.options
						.map((p) =>
							card(
								bar(
									p.name,
									"<strong>" +
										esc(p.currency) +
										" " +
										money(p.amount) +
										"</strong>"
								) +
									hint(
										[
											p.eta &&
												t("预计送达 ", "Entrega ") + p.eta.slice(0, 10),
											p.weight &&
												t("返回重量 ", "Peso DHL ") +
													qty(p.weight) +
													" kg",
										]
											.filter(Boolean)
											.join(" · ")
									) +
									p.fees
										.map(
											(f) =>
												'<div class="it-dhl-fee"><span>' +
												esc(
													f.name === p.name
														? t("基本运费", "Tarifa base")
														: fee[f.name] || f.name
												) +
												"</span>" +
												money(f.amount) +
												"</div>"
										)
										.join("")
							)
						)
						.join("");
					prices.scrollIntoView({ block: "nearest" });
				} catch {
					prices.textContent = errors.unavailable;
				} finally {
					fields.forEach((el) => (el.disabled = false));
					area.querySelector("[data-drop]").disabled = area.children.length === 1;
				}
			};
		}
		function showRail(title, body, variant = "", beside = "") {
			const overlay = document.createElement("dialog");
			overlay.className = "itd it-rail " + variant;
			overlay.setAttribute("aria-label", title);
			overlay.innerHTML =
				bar(
					title,
					'<button type="button" class="it-btn" data-dismiss aria-label="' +
						t("关闭", "Cerrar") +
						'">×</button>',
					beside
				) + body;
			overlay.querySelector("[data-dismiss]").onclick = () => overlay.close();
			overlay.addEventListener("click", (e) => {
				if (
					e.target === overlay &&
					e.clientX < overlay.getBoundingClientRect().left &&
					!overlay.querySelector("[data-dismiss]").disabled
				)
					overlay.close();
			});
			overlay.onclose = () => overlay.remove();
			document.body.append(overlay);
			overlay.showModal();
			return overlay;
		}
		function syncOrderCompany() {
			// Only a new, untouched header follows the first PO. Saved drafts keep their routing.
			if (d.name || d.companyChosen) return;
			const first = d.cargo.find((r) => r.purchase_order);
			if (first && d.defaultOrder !== first.purchase_order)
				setReceiver(first.delivery_company);
			d.defaultOrder = first?.purchase_order;
		}
		function addOrder(o) {
			for (const item of o.items) {
				if (!d.cargo.some((r) => r.po_line === item.po_line))
					d.cargo.push({
						...item,
						supplier: o.supplier,
						delivery_company: item.delivery_company || o.company || d.company,
						project: "",
					});
			}
			syncOrderCompany();
			dirty = true;
		}
		function quantityNote(r, showOrder = true) {
			const parts = [];
			if (showOrder && r.ordered != null)
				parts.push(t("ERP 订单量 ", "Pedido ERP ") + qty(r.ordered));
			const { pending, ready, shipped } = r.committed || {};
			if (pending) parts.push(t("申请占用 ", "En aprobación ") + qty(pending));
			if (ready) parts.push(t("待发货 ", "Por enviar ") + qty(ready));
			if (shipped) parts.push(t("已发占用 ", "Enviados sin entrada ") + qty(shipped));
			if (r.received_qty) parts.push(t("已入库 ", "Recibidos ") + qty(r.received_qty));
			return parts.join(" · ");
		}
		function afterShipment(r) {
			if (!r.purchase_order || r.available == null) return "—";
			if (!(r.qty > 0)) return hint(t("请填数量", "Indica la cantidad"));
			const left = round(r.available - r.qty);
			return left < 0
				? tag(t("超出 ", "Excede ") + qty(-left), "red")
				: "<b>" + esc(qty(left)) + "</b>";
		}
		function previewOrder(o, review = false) {
			const lines = [...o.items, ...(o.unavailable || [])].sort((a, b) => a.idx - b.idx);
			const selected = new Map(d.cargo.map((r) => [r.po_line, r.qty]));
			const amounts = [
				t("ERP 订单量", "Pedido ERP"),
				review ? t("本票数量", "En este envío") : t("可发数量", "Disponible"),
				review ? t("本票货值", "Valor del envío") : t("本票已选", "En este envío"),
			];
			const panel = document.createElement("dialog");
			const title = t("采购订单", "Orden de compra") + " · " + o.name;
			panel.className = review ? "it-order-drawer it-review-order" : "it-order-drawer";
			panel.setAttribute("aria-label", title);
			panel.innerHTML =
				"<section>" +
				bar(
					title,
					(review ? orderLink(o.name, t("打开采购订单", "Abrir orden de compra")) : "") +
						'<form method="dialog"><button class="it-btn" autofocus>' +
						t("关闭", "Cerrar") +
						"</button></form>"
				) +
				stack(o.supplier, [o.company, o.transaction_date].filter(Boolean).join(" · ")) +
				(review
					? bar(t("本票关联物料", "Artículos de este envío"), goodsTotal(lines))
					: "") +
				table(
					[t("物料 / 规格", "Artículo / Especificación"), ...amounts],
					lines
						.map((r) => {
							const count = (v) =>
								v == null || v === "" ? "—" : esc(qty(v)) + " " + esc(r.uom);
							const note = !review && quantityNote(r, false);
							const values = review
								? [count(r.ordered), count(r.qty), cargoValue(r)]
								: [
										count(r.ordered),
										count(r.available) + (note ? hint(note) : ""),
										count(selected.get(r.po_line)),
								  ];
							return row(
								[
									stack(
										r.description || r.item_code,
										[r.item_code, r.spec].filter(Boolean).join(" · ")
									),
									...values.map(
										(v, i) =>
											'<span class="it-small-only">' +
											hint(amounts[i]) +
											"</span>" +
											v
									),
								],
								review || r.available ? "" : "it-unavailable"
							);
						})
						.join("")
				) +
				"</section>";
			panel.onclick = (event) => {
				if (event.target === panel || event.target.closest("a")) panel.close();
			};
			panel.onclose = () => panel.remove();
			root.append(panel);
			panel.showModal();
		}
		async function look() {
			const picker = find("[data-orders]");
			const res = await api("_request.available", { search, start: offset });
			orders = res.orders;
			picker.innerHTML = card(
				bar(
					t("选择采购订单", "Seleccionar órdenes"),
					link(t("完成选择", "Listo"), "close")
				) +
					hint(
						t(
							"仅列出 2026 年 8 月起有可发实物的采购单，已排除本地采购、委外和服务。",
							"Órdenes con artículos por enviar desde agosto de 2026. Se excluyen compras locales, maquila y servicios."
						)
					) +
					'<div class="it-tools">' +
					input("search", search, t("单号或供应商", "Orden o proveedor"), "search") +
					btn(t("搜索", "Buscar"), "poSearch") +
					"</div>" +
					(orders.length
						? orders
								.map(
									(o, i) =>
										'<div class="it-line">' +
										check(
											"po." + i,
											false,
											t("选择 ", "Seleccionar ") + o.name
										) +
										link(o.name, "previewOrder", i) +
										hint(
											o.supplier +
												" · " +
												o.company +
												" · " +
												(o.items.length === 1
													? t("可发 ", "Disponible ") +
													  qty(o.items[0].available) +
													  " " +
													  o.items[0].uom
													: o.items.length +
													  t(" 项可发", " partidas disponibles"))
										) +
										(o.docstatus ? "" : tag(tr("草稿"), "warm")) +
										"</div>"
								)
								.join("")
						: empty(
								t(
									"本页没有可发货物",
									"No hay artículos disponibles en esta página"
								)
						  )) +
					paging(offset / 30, res.more, "poPage")
			);
			const selected = new Set(d.cargo.map((r) => r.po_line));
			picker.querySelectorAll('[data-act="previewOrder"]').forEach((button, i) => {
				button.setAttribute("aria-haspopup", "dialog");
				const { items } = orders[i];
				const count = items.filter((r) => selected.has(r.po_line)).length;
				const checkbox = picker.querySelector('[data-bind="po.' + i + '"]');
				checkbox.checked = count === items.length;
				checkbox.indeterminate = count > 0 && !checkbox.checked;
			});
		}
		function goodsValue(r) {
			if (r.purchase_rate == null || !r.purchase_currency || !(r.qty > 0)) return null;
			return Math.round(round(Number(r.purchase_rate) * Number(r.qty) * 100));
		}
		function cargoValue(r) {
			const value = goodsValue(r);
			return value == null
				? "—"
				: stack(
						r.purchase_currency + " " + money(value / 100),
						t("单价 ", "Precio ") + qty(r.purchase_rate) + " / " + r.uom
				  );
		}
		function purchaseTotals(items) {
			const totals = new Map();
			let pending = 0;
			for (const r of items) {
				if (!r.purchase_order) continue;
				const value = goodsValue(r);
				if (value == null) pending++;
				else
					totals.set(
						r.purchase_currency,
						(totals.get(r.purchase_currency) || 0) + value
					);
			}
			return { totals, pending };
		}
		function goodsTotal(items = d.cargo) {
			const { totals, pending } = purchaseTotals(items);
			const parts = [...totals].map(
				([currency, cents]) => currency + " " + money(cents / 100)
			);
			if (pending) parts.push(pending + t(" 行未计价", " sin precio disponible"));
			return parts.length
				? hint(t("本票采购货值：", "Valor de compra: ") + parts.join(" · "))
				: "";
		}
		function cargo() {
			return card(
				bar(
					t("本票货物", "Artículos de este envío"),
					btn(t("＋ 样品", "＋ Muestra"), "sample") +
						primary(t("＋ 选择采购订单", "＋ Elegir órdenes"), "orders")
				) +
					"<div data-orders></div>" +
					(!d.cargo.length
						? empty(
								t(
									"可多选订单，默认带出全部可发数量，再剔除本票不寄的货物。",
									"Elige varias órdenes y retira las partidas que no se envían."
								)
						  )
						: table(
								[
									labelItem,
									t("当前可发", "Disponible"),
									t("本票数量", "A enviar"),
									t("本票后可发", "Saldo tras envío"),
									labelCompany,
									t("本票货值", "Valor del envío"),
									"",
								],
								d.cargo
									.map((r, i) => {
										const key = "cargo." + i + ".";
										return row([
											r.purchase_order
												? stack(
														r.item_code + " · " + r.description,
														[r.spec, r.purchase_order, r.supplier]
															.filter(Boolean)
															.join(" · ")
												  )
												: input(
														key + "description",
														r.description,
														t("样品名", "Muestra")
												  ) +
												  input(
														key + "receiver",
														r.receiver,
														t("签收人账号", "Usuario receptor")
												  ),
											r.available == null
												? "—"
												: stack(qty(r.available), quantityNote(r)),
											num(key + "qty", r.qty, labelQty) +
												(r.purchase_order
													? hint(r.uom)
													: input(
															key + "uom",
															r.uom,
															t("单位", "Unidad")
													  )),
											'<div data-remaining="' +
												i +
												'">' +
												afterShipment(r) +
												"</div>",
											select(
												key + "delivery_company",
												r.delivery_company,
												env.companies
											),
											'<div data-value="' +
												i +
												'">' +
												cargoValue(r) +
												"</div>",
											link(t("剔除", "Quitar"), "remove", i),
										]);
									})
									.join("")
						  )) +
					"<div data-goods-total>" +
					goodsTotal() +
					"</div>"
			);
		}

		function initBox(i = -1) {
			editBox = i;
			const old = d.packing[i],
				left = balance(d);
			for (const p of old?.items || []) left[p.index] = round(left[p.index] + p.qty);
			let n = 1;
			while (d.packing.some((b) => b.box === String(n).padStart(2, "0"))) n++;
			box = {
				box: old?.box || String(n).padStart(2, "0"),
				box_kg: old?.box_kg ?? "",
				items: left.map((v, k) => {
					const p = old?.items.find((a) => a.index === k);
					return {
						max: v,
						on: old ? !!p : v > 0,
						qty: p?.qty ?? v,
						kg: old?.items.length === 1 ? "" : p?.kg ?? "",
						index: k,
					};
				}),
			};
		}
		function addBox() {
			const items = box.items.filter((p) => p.on && p.max > 0);
			const label = box.box.trim();
			if (
				!label ||
				d.packing.some(
					(b, i) => i !== editBox && b.box.toLowerCase() === label.toLowerCase()
				)
			)
				fail(t("请填写唯一的箱号", "Usa un número de caja único"));
			if (!(box.box_kg > 0) || !items.length)
				fail(t("请填毛重并勾选货物", "Indica el peso y elige artículos"));
			if (items.some((p) => !(p.qty > 0) || p.qty > p.max))
				fail(
					t("本箱数量需大于 0 且不能超过可装量", "Verifica las cantidades disponibles")
				);

			const sum = round(items.reduce((s, p) => s + Number(p.kg || 0), 0));
			if (
				items.some((p) => p.kg !== "" && !(p.kg > 0)) ||
				(items.some((p) => p.kg === "") ? sum >= box.box_kg : sum !== Number(box.box_kg))
			)
				fail(
					t("请核对分项重量和箱重", "Verifica el peso por partida y el total de la caja")
				);
			d.packing.splice(editBox < 0 ? d.packing.length : editBox, editBox < 0 ? 0 : 1, {
				box: label,
				box_kg: Number(box.box_kg),
				items: items.map((p) => ({
					index: p.index,
					qty: Number(p.qty),
					kg: p.kg === "" ? null : Number(p.kg),
				})),
			});
			dirty = true;
			initBox();
			paint();
		}
		function packEditor() {
			const pending = box.items.filter((p) => p.max > 0);
			if (!pending.length) return "";
			const controls = grid(
				field(labelBox, input("box.box", box.box, labelBox)) +
					field(labelWeight, num("box.box_kg", box.box_kg, labelWeight))
			);
			return card(
				bar(
					editBox < 0 ? t("装下一箱", "Preparar caja") : t("修改本箱", "Editar caja"),
					link(t("全选", "Todos"), "checkAll") +
						link(t("清空选择", "Ninguno"), "checkNone")
				) +
					controls +
					table(
						[
							"",
							labelItem,
							t("剩余可装", "Disponible"),
							t("本箱数量", "En esta caja"),
							t("分项 kg（混箱需补齐）", "Kg por partida para cajas mixtas"),
						],
						pending
							.map((p) => {
								const k = "part." + p.index + ".",
									r = d.cargo[p.index];
								return row([
									check(k + "on", p.on),
									stack(r.item_code || r.description, r.purchase_order),
									esc(qty(p.max) + " " + r.uom),
									num(k + "qty", p.qty, labelQty),
									num(k + "kg", p.kg, t("选填", "Opcional")),
								]);
							})
							.join("")
					) +
					'<div class="it-footer">' +
					(editBox >= 0 ? btn(t("取消修改", "Cancelar"), "resetBox") : "") +
					primary(
						editBox < 0
							? t("装入此箱", "Agregar caja")
							: t("更新此箱", "Actualizar caja"),
						"pack"
					) +
					"</div>"
			);
		}
		function manifest(edit = false) {
			const totalKg = grossKg(),
				unpacked = balance(d).filter((x) => x !== 0).length;
			const body = d.packing
				.map((b, i) =>
					b.items
						.map((p, j) => {
							const r = d.cargo[p.index];
							const merged = (s, key) =>
								j
									? ""
									: '<td rowspan="' +
									  b.items.length +
									  '" class="it-merged it-' +
									  key +
									  '">' +
									  s +
									  "</td>";
							return (
								'<tr class="' +
								(!j ? "it-first" : "") +
								'">' +
								merged(
									'<span class="it-small-only">' +
										labelBox +
										" </span><b>" +
										esc(b.box) +
										"</b>",
									"box"
								) +
								'<td class="it-po">' +
								stack(
									r.purchase_order || t("样品", "Muestra"),
									r.supplier || r.receiver
								) +
								(screen === "ticket" && r.available != null
									? '<span class="it-order-balance">' +
									  esc(
											t("当前可发 ", "Disponible ") +
												qty(r.available) +
												" " +
												r.uom
									  ) +
									  hint(quantityNote(r)) +
									  "</span>"
									: "") +
								'</td><td class="it-goods">' +
								stack(
									r.item_code || r.description,
									[
										r.item_code ? r.description : "",
										r.spec,
										r.project || r.department,
										r.purpose,
									]
										.filter(Boolean)
										.join(" · ")
								) +
								'</td><td class="it-company">' +
								esc(r.delivery_company || d.company) +
								'</td><td class="it-qty">' +
								esc(qty(p.qty) + " " + r.uom) +
								"</td>" +
								merged(
									"<b>" +
										esc(qty(b.box_kg)) +
										'</b><span class="it-small-only"> kg</span>',
									"kg"
								) +
								(edit
									? merged(
											link(t("修改", "Editar"), "editBox", i) +
												link(t("拆箱", "Deshacer"), "removeBox", i),
											"options"
									  )
									: "") +
								"</tr>"
							);
						})
						.join("")
				)
				.join("");
			return card(
				bar(
					t("装箱单", "Lista de empaque") + (d.name ? " · " + d.name : ""),
					tag(
						d.packing.length + t(" 箱", " cajas") + " · " + qty(totalKg) + " kg",
						"green"
					) +
						(unpacked
							? tag(unpacked + t(" 项未装完", " partidas pendientes"), "warm")
							: body
							? btn(t("打印 / PDF", "Imprimir / PDF"), "print") +
							  (d.export && !dirty
									? btn(t("导出 Excel", "Descargar Excel"), "xlsx")
									: "")
							: "")
				) +
					(body
						? goodsTotal() +
						  '<div class="' +
						  (screen === "ticket" ? "it-print-route" : "") +
						  '">' +
						  hint([d.origin, d.destination].filter(Boolean).join(" → ")) +
						  "</div>" +
						  table(
								[
									labelBox,
									t("采购订单", "Orden"),
									t("物料", "Artículo"),
									labelCompany,
									labelQty,
									labelWeight,
									...(edit ? [""] : []),
								],
								body,
								"it-manifest"
						  )
						: empty(
								t(
									"勾选多种物料可混装，修改本箱数量可拆箱。",
									"Combina artículos o reparte una partida entre varias cajas."
								)
						  )),
				"it-print"
			);
		}
		const freshQuote = () => ({
			carrier: "",
			mode: "快递",
			basis: "shipment",
			rate: "",
			extra: "0",
			weight: "",
			days: "",
			currency: "CNY",
			included: "",
		});
		const grossKg = () => round(d.packing.reduce((s, b) => s + Number(b.box_kg), 0));
		const chargeWeight = (q) =>
			q.weight === "" || q.weight == null ? grossKg() : Number(q.weight);
		const validPrice = (n) =>
			n !== "" &&
			n != null &&
			Number(n) >= 0 &&
			Number(n) < 1e12 &&
			Math.round(Number(n) * 100) / 100 === Number(n);
		function bidCents(q, edit) {
			if (!edit) return validPrice(q.amount) ? Math.round(q.amount * 100) : null;
			const units = q.basis === "kg" ? chargeWeight(q) : 1;
			if (
				!(
					units > 0 &&
					units < 1e12 &&
					round(units) === units &&
					validPrice(q.rate) &&
					q.rate > 0 &&
					validPrice(q.extra || 0)
				)
			)
				return null;
			const micros = BigInt(Math.round(units * 1e6));
			const base = (BigInt(Math.round(q.rate * 100)) * micros + 500000n) / 1000000n;
			const cents = Number(base) + Math.round((q.extra || 0) * 100);
			return cents > 0 && cents < 1e14 ? cents : null;
		}
		function splitValid() {
			const codes = d.splits.map((r) => r.bu);
			return (
				new Set(codes).size === codes.length &&
				d.splits.every((r) => r.bu && r.pct > 0 && validPrice(r.pct)) &&
				d.splits.reduce((sum, r) => sum + Math.round(r.pct * 100), 0) === 10000
			);
		}
		function bidSummary(i, prices) {
			const q = d.quotes[i],
				amount = prices[i];
			if (amount == null) return hint(t("待补价", "Falta precio"));
			const group = prices.filter(
				(p, j) => p != null && q.currency === d.quotes[j].currency
			);
			const diff = amount - Math.min(...group);
			return stack(
				q.currency + " " + money(amount / 100),
				group.length < 2
					? ""
					: diff
					? t("比最低高 ", "Diferencia +") + money(diff / 100)
					: t("同币最低", "Menor precio")
			);
		}
		function quoteNote(edit) {
			const label =
				d.quotes.length > 1
					? t("推荐理由", "Justificación")
					: t("单一报价原因", "Motivo de oferta única");
			return edit
				? field(
						label,
						input(
							"d.recommendation",
							d.recommendation,
							d.quotes.length > 1
								? t("说明价格、时效或服务上的取舍", "Precio, plazo o servicio")
								: t("请说明为什么只有一家报价", "Justifica la oferta única"),
							"text",
							'maxlength="500"'
						)
				  )
				: d.recommendation
				? hint(label + " · " + d.recommendation)
				: "";
		}
		// Round cumulative shares, so a quote's last cent is counted exactly once.
		function allocatedCents(cents, weights) {
			const total = weights.reduce((sum, w) => sum + BigInt(w), 0n);
			let prefix = 0n,
				previous = 0;
			return weights.map((w) => {
				prefix += BigInt(w);
				const due = Number((BigInt(cents) * prefix + total / 2n) / total);
				const share = due - previous;
				previous = due;
				return share;
			});
		}
		function splitView(edit, picked, prices, refresh = false) {
			const q = d.quotes[picked];
			const cents = prices[picked];
			const valid = splitValid();
			const shares =
				valid && cents != null
					? allocatedCents(
							cents,
							d.splits.map((r) => Math.round(r.pct * 100))
					  )
					: null;
			let pct = 0;
			const labels = env.unit_labels || {};
			const rows = d.splits
				.map((r, i) => {
					pct += Math.round((Number(r.pct) || 0) * 100);
					const value = shares ? esc(q.currency + " " + money(shares[i] / 100)) : "—";
					if (refresh) {
						const amount = find(`[data-share="${i}"]`);
						if (amount) amount.innerHTML = value;
						return "";
					}
					const key = "splits." + i + ".";
					const opts = edit
						? Object.entries(labels)
								.map(
									([code, label]) =>
										`<option value="${esc(code)}" ${
											code === r.bu ? "selected" : ""
										}>${esc(label)}</option>`
								)
								.join("")
						: "";
					return row([
						edit
							? `<select class="it-input" data-bind="${key}bu" aria-label="BU ${
									i + 1
							  }">
						<option value="">${t("请选择承担 BU", "Elige la BU")}</option>${opts}</select>`
							: esc(labels[r.bu] || r.bu),
						edit ? num(key + "pct", r.pct, "%") : esc(qty(r.pct) + "%"),
						`<b data-share="${i}">${value}</b>`,
						...(edit
							? [
									d.splits.length > 1
										? link(t("删除", "Quitar"), "dropSplit", i)
										: "",
							  ]
							: []),
					]);
				})
				.join("");
			const summary = !valid
				? tag(
						t(
							"请选择不同的 BU，比例合计须为 100%",
							"Elige BU distintas y asigna el 100 %"
						) +
							" · " +
							qty(pct / 100) +
							"%",
						"warm"
				  )
				: !q || cents == null
				? hint(t("待选择有效报价", "Elige una oferta válida"))
				: tag(
						[
							d.choice != null
								? t("已批准", "Aprobada")
								: edit || choice == null
								? t("推荐", "Recomendada")
								: t("当前选定", "Selección"),
							q.carrier,
							tr(q.mode),
							q.currency + " " + money(cents / 100),
						]
							.filter(Boolean)
							.join(" · "),
						"green"
				  );
			if (refresh) {
				const target = find("[data-split-summary]");
				if (target) target.innerHTML = summary;
				return;
			}
			return card(
				bar(
					t("费用分摊", "Reparto del flete"),
					`<span data-split-summary>${summary}</span>` +
						(edit ? btn(t("＋ 增加 BU", "＋ Agregar BU"), "addSplit") : "")
				) +
					table(
						[
							t("业务单元 · 负责人", "BU · Responsable"),
							t("分摊比例 %", "Porcentaje %"),
							t("运费分摊", "Flete asignado"),
							...(edit ? [""] : []),
						],
						rows,
						"it-splits"
					)
			);
		}
		const unitFormat = new Intl.NumberFormat("en-US", {
			minimumFractionDigits: 4,
			maximumFractionDigits: 4,
		});
		function unitPrices(r, q, cents) {
			const priced = r.purchase_order && r.purchase_currency && Number(r.purchase_rate) > 0;
			const purchase = priced
				? r.purchase_currency + " " + unitFormat.format(r.purchase_rate)
				: "";
			if (cents == null || !(r.qty > 0) || !q.currency) {
				return { purchase, freight: t("待补资料", "Faltan datos"), total: "—" };
			}
			const part = cents / (100 * r.qty);
			const freight = q.currency + " " + unitFormat.format(part);
			const total = !r.purchase_order
				? t("样品", "Muestra")
				: !priced
				? t("待核价", "Sin precio")
				: q.currency !== r.purchase_currency
				? t("币种不同", "Monedas distintas")
				: q.currency + " " + unitFormat.format(Number(r.purchase_rate) + part);
			return { purchase, freight, total };
		}
		function itemQuotes(prices, picked) {
			const weights = d.cargo.map((r) => Math.round(r.weight * 1e6));
			if (
				weights.some((w) => !Number.isSafeInteger(w) || w <= 0) ||
				weights.reduce((sum, w) => sum + w, 0) !== Math.round(grossKg() * 1e6)
			) {
				return hint(
					t(
						"请核对各物料毛重与装箱总重，再试算单价",
						"Verifica los pesos por artículo y el peso bruto total para calcular los precios."
					)
				);
			}
			const shares = prices.map((cents) =>
				cents == null ? [] : allocatedCents(cents, weights)
			);
			const heads = d.quotes.map((q, i) =>
				[
					picked === i ? "✓" : "",
					q.carrier,
					tr(q.mode),
					q.currency,
					prices[i] == null ? "" : money(prices[i] / 100),
				]
					.filter(Boolean)
					.join(" ")
			);
			const rows = d.cargo
				.map((r, j) => {
					const units = d.quotes.map((q, i) => unitPrices(r, q, shares[i][j]));
					return row([
						stack(r.item_code || r.description, r.purchase_order),
						stack(qty(r.qty) + " " + (r.uom || ""), qty(r.weight) + " kg"),
						esc(units[0].purchase || "—"),
						...units.map((u) =>
							stack(u.total, t("单件运费 ", "Flete unitario ") + u.freight)
						),
					]);
				})
				.join("");
			return (
				bar(
					t("含运费单价", "Precio con flete"),
					hint(t("按本票各物料毛重占比分摊", "Flete prorrateado por peso bruto"))
				) +
				table(
					[
						t("物料 / 采购单", "Artículo / Orden"),
						t("本票数量 / 毛重", "Cantidad / Peso bruto"),
						t("采购单价", "Precio de compra"),
						...heads,
					],
					rows,
					"it-unit-costs"
				)
			);
		}
		function offerRow(q, i, edit, choose, picked, prices, days, single) {
			const key = "quotes." + i + ".";
			const fastest = days.length > 1 && q.days > 0 && Number(q.days) === Math.min(...days);
			const perKg = q.basis === "kg";
			const recommended = t("推荐", "Recomendada");
			const proof = q.attachment?.startsWith("/private/files/")
				? `<a href="${esc(q.attachment)}" target="_blank" rel="noopener">${t(
						"凭证",
						"Ver"
				  )}</a>`
				: "";
			const action = edit
				? btn(
						i === d.recommended ? "✓ " + recommended : t("设为推荐", "Recomendar"),
						"recommend",
						i,
						i === d.recommended ? "it-primary" : ""
				  )
				: choose
				? btn(
						choice === i ? t("✓ 已选", "✓ Elegida") : t("选择", "Elegir"),
						"choose",
						i,
						choice === i ? "it-primary" : ""
				  )
				: d.choice === i
				? tag(t("已批准", "Aprobada"), "green")
				: "";
			const unit = perKg ? t("按公斤", "Por kg") : t("整票", "Por envío");
			const basis = edit
				? `<select class="it-input" data-bind="${key}basis" aria-label="${t(
						"计价",
						"Tarifa"
				  )}">
				<option value="shipment">${t("整票", "Por envío")}</option>
				<option value="kg" ${perKg ? "selected" : ""}>${t("按公斤", "Por kg")}</option></select>`
				: esc(unit);
			const weight = perKg
				? edit
					? num(key + "weight", q.weight, String(grossKg()))
					: hint(qty(q.billed_kg) + " kg")
				: "";
			const unitCost = single && unitPrices(single, q, prices[i]);
			return row(
				[
					action + (!edit && d.recommended === i ? tag(recommended) : ""),
					edit
						? input(key + "carrier", q.carrier, t("承运商", "Transportista")) +
						  select(key + "mode", q.mode, modes)
						: stack(q.carrier, tr(q.mode)),
					edit
						? select(key + "currency", q.currency, ["CNY", "USD", "MXN", "EUR"])
						: esc(q.currency),
					basis + weight,
					edit
						? num(key + "rate", q.rate, t("报价", "Tarifa"))
						: money(q.rate ?? q.amount) + (perKg ? " / kg" : ""),
					edit ? num(key + "extra", q.extra, "0") : money(q.extra),
					`<span data-bid="${i}">${bidSummary(i, prices)}</span>`,
					...(single
						? [
								stack(
									unitCost.freight,
									t("本票 ", "Envío ") +
										qty(single.qty) +
										" " +
										(single.uom || "")
								),
								stack(
									unitCost.total,
									unitCost.purchase && t("采购 ", "Compra ") + unitCost.purchase
								),
						  ]
						: []),
					edit
						? num(key + "days", q.days, t("选填", "Opcional"))
						: esc(q.days || "—") + (fastest ? tag(t("最快", "Más rápido")) : ""),
					edit
						? input(
								key + "included",
								q.included,
								t("含税 / 清关", "Impuestos / Aduana")
						  )
						: esc(q.included || "—"),
					proof +
						(edit
							? link(t("上传", "Subir"), "proof", i) +
							  (d.quotes.length > 1
									? link(t("删除", "Quitar"), "removeQuote", i)
									: "")
							: ""),
				],
				picked === i ? "it-chosen" : ""
			);
		}
		function quoteWarnings(picked, prices) {
			const notices = [];
			const carriers = new Set(d.quotes.map((q) => q.carrier?.trim().toLowerCase()));
			// Older single quotes have no recommendation. Preview the cost without choosing for the reviewer.
			const index = picked ?? (d.quotes.length === 1 ? 0 : null);
			const currency = d.quotes[index]?.currency;
			if (currency && d.cargo.every((r) => r.purchase_order)) {
				const { totals, pending } = purchaseTotals(d.cargo);
				const value = totals.get(currency),
					freight = prices[index];
				if (!pending && totals.size === 1 && value > 0 && freight > value) {
					notices.push(
						tag(
							t("运费超过货值", "El flete supera el valor de la mercancía") +
								" · " +
								currency +
								" " +
								money(freight / 100) +
								" > " +
								money(value / 100) +
								t(" · 高出 ", " · Exceso: ") +
								money((freight - value) / 100),
							"red"
						)
					);
				}
			}
			if (carriers.size === 1)
				notices.push(tag(t("仅一家报价", "Solo cotizó un proveedor"), "warm"));
			return notices.length
				? '<div class="it-tools it-quote-warnings" role="status">' +
						notices.join("") +
						"</div>"
				: "";
		}
		let estimateTimer,
			estimateVersion = 0,
			declarationBase;
		const dhlOffer = (doc = d) =>
			doc.quotes?.some((q) => q.mode === "快递" && /DHL|敦豪/i.test(q.carrier));
		const basis = (doc = d) =>
			JSON.stringify([
				doc.company,
				doc.origin,
				doc.destination,
				doc.depart_on,
				doc.cargo.map((r) => [r.po_line, r.item_code, r.description, r.qty]),
				doc.packing,
			]);
		function startDeclaration() {
			const origin = d.origin || "",
				destination = d.destination || "";
			const zip = (text, n) => text.match(new RegExp("\\b\\d{" + n + "}\\b"))?.[0] || "";
			d.customs = {
				origin: /东莞|Dongguan/i.test(origin)
					? "DONGGUAN"
					: /广州|Guangzhou/i.test(origin)
					? "GUANGZHOU"
					: "",
				origin_zip: zip(origin, 6),
				destination: /Tizayuca/i.test(destination) ? "TIZAYUCA" : "",
				destination_zip: zip(destination, 5),
				currency: "USD",
				date: d.depart_on > env.today ? d.depart_on : nextShipDay(),
				goods: d.cargo.map((r) => ({
					country: "CN",
					quantity: Number(r.qty),
					description: "",
					hs: "",
					unit_price: "",
				})),
				boxes: d.packing.map((b) => ({
					weight: b.box_kg,
					length: "",
					width: "",
					height: "",
				})),
			};
			declarationBase = basis();
			dirty = true;
			paint();
		}
		function landedResult(z) {
			if (!z || z.error)
				return hint(
					z?.error === "declaration" || z?.error === "invalid"
						? t(
								"请核对英文品名、税号、邮编及发货日",
								"Verifica la descripción en inglés, fracción, C.P. y fecha"
						  )
						: t(
								"暂无完整报价，请核对申报资料后重试",
								"Cotización incompleta. Revisa los datos y vuelve a consultar."
						  )
				);
			const f = z.freight,
				c = z.destination;
			const metrics = [
				[
					t("快递费", "Flete"),
					"CNY " + money(f.amount),
					f.weight && qty(f.weight) + " kg",
				],
				[
					t("进口税费", "Impuestos"),
					"MXN " + money(c.duty + c.tax),
					t("含关税 ", "Arancel ") + money(c.duty),
				],
				[t("服务及其他费用", "Servicios y otros"), "MXN " + money(c.services + c.fees)],
				[
					t("目的地费用合计", "Total en destino"),
					"MXN " + money(c.total),
					t("不含国际运费", "Sin flete internacional"),
				],
			];
			const cards = grid(
				...metrics.map(
					([title, value, subtitle]) =>
						"<div>" + hint(title) + stack(value, subtitle) + "</div>"
				)
			);
			const weights = d.cargo.map((r) => Math.round(r.weight * 1e6));
			let units = "";
			if (d.cargo.length === 1) weights[0] = 1;
			if (
				weights.length &&
				weights.every((w) => Number.isSafeInteger(w) && w > 0) &&
				(weights.length === 1 ||
					weights.reduce((a, b) => a + b, 0) === Math.round(grossKg() * 1e6))
			) {
				const ship = allocatedCents(Math.round(f.amount * 100), weights);
				const dest = allocatedCents(Math.round(c.total * 100), weights);
				units = table(
					[
						labelItem,
						t("单件运费", "Flete unitario"),
						t("含运费单价", "Precio con flete"),
						t("单件目的地费用", "Gasto en destino por unidad"),
					],
					d.cargo
						.map((r, i) => {
							const u = unitPrices(r, f, ship[i]);
							return row([
								esc(r.item_code || r.description),
								esc(u.freight),
								esc(u.total),
								"MXN " + unitFormat.format(dest[i] / (100 * r.qty)),
							]);
						})
						.join(""),
					"it-unit-costs"
				);
			}
			const note = [
				z.estimated_at,
				z.derived && t("部分税率由 DHL 估算", "Fracción estimada por DHL"),
				t(
					"按毛重分摊，仅供参考。代理及现场费用另核。",
					"Prorrateo por peso bruto. Verifica aparte los cargos del agente y servicios locales."
				),
			];
			return (
				cards +
				units +
				hint(note.filter(Boolean).join(" · ")) +
				"<details><summary>" +
				t("快递费明细", "Desglose del flete") +
				"</summary>" +
				f.fees
					.map(
						(x) =>
							'<div class="it-dhl-fee"><span>' +
							esc(x.name) +
							"</span>CNY " +
							money(x.amount) +
							"</div>"
					)
					.join("") +
				"</details>"
			);
		}
		function declaration(edit) {
			if (!dhlOffer() || (!edit && !d.landed) || (edit && !env.settings?.declaration))
				return "";
			const label = t("DHL 运费与进口费用试算", "Cotización DHL e importación");
			if (edit && declarationBase !== basis()) {
				delete d.customs;
				delete d.landed;
			}
			const c = d.customs;
			if (!c) return edit ? btn(label, "declare") : "";
			let fields = "";
			if (edit) {
				const place = (k, title) => field(title, input("customs." + k, c[k], title));
				fields =
					grid(
						place("origin", t("中国 · 发货城市", "Origen en China")),
						place("origin_zip", t("邮编", "C.P. origen")),
						place("destination", t("墨西哥 · 收货城市", "Destino en México")),
						place("destination_zip", t("邮编", "C.P. destino")),
						date("customs.date", c.date, t("询价发货日", "Fecha de envío")),
						field(
							t("申报币种", "Moneda declarada"),
							select("customs.currency", c.currency, ["USD", "CNY", "MXN"])
						)
					) +
					table(
						[
							labelItem,
							labelQty,
							t("英文申报品名", "Descripción en inglés"),
							t("原产国", "Origen"),
							t("申报单价", "Valor unitario"),
							t("HS 编码", "Fracción arancelaria"),
						],
						c.goods
							.map((r, i) => {
								const k = "declared." + i + ".";
								return row([
									esc(d.cargo[i].item_code || d.cargo[i].description),
									qty(r.quantity),
									input(
										k + "description",
										r.description,
										t("按报关资料填写", "Según factura"),
										"text",
										'maxlength="70"'
									),
									input(k + "country", r.country, "CN", "text", 'maxlength="2"'),
									num(k + "unit_price", r.unit_price, c.currency),
									input(
										k + "hs",
										r.hs,
										t("选填", "Opcional"),
										"text",
										'maxlength="10"'
									),
								]);
							})
							.join("")
					) +
					table(
						[
							labelBox,
							"kg",
							t("长 cm", "Largo cm"),
							t("宽 cm", "Ancho cm"),
							t("高 cm", "Alto cm"),
						],
						c.boxes
							.map((b, i) =>
								row([
									esc(d.packing[i].box),
									qty(b.weight),
									...["length", "width", "height"].map((k) =>
										num("dims." + i + "." + k, b[k], "cm")
									),
								])
							)
							.join("")
					) +
					'<label class="it-check"><input type="checkbox" data-bind="customs.included" ' +
					(c.included ? "checked" : "") +
					">" +
					t("申报货值已含运费", "El valor declarado ya incluye flete") +
					"</label>";
			}
			return card(
				bar(
					label,
					edit
						? btn(t("重新试算", "Cotizar de nuevo"), "reprice") +
								link(t("移除试算", "Quitar"), "clearDeclaration")
						: tag(t("试算 · 不计入应付", "Estimación · Sin pago"), "blue")
				) +
					hint(
						[
							c.origin,
							c.destination,
							c.date,
							c.currency,
							c.included && t("已含运费", "Flete incluido"),
						]
							.filter(Boolean)
							.join(" · ")
					) +
					fields +
					'<div data-landed role="status">' +
					(d.landed ? landedResult(d.landed) : "") +
					"</div>"
			);
		}
		function priceDeclaration(delay = 700) {
			const area = find("[data-landed]"),
				c = d.customs;
			const seq = ++estimateVersion;
			clearTimeout(estimateTimer);
			delete d.landed;
			if (!area || !c) return;
			if (
				!c.origin ||
				!c.destination ||
				!/^\d{6}$/.test(c.origin_zip) ||
				!/^\d{5}$/.test(c.destination_zip) ||
				!c.date ||
				c.date < env.today ||
				!c.goods.length ||
				!c.boxes.length ||
				c.goods.some(
					(r) =>
						!r.description.trim() ||
						!(r.unit_price > 0) ||
						!/^[a-z]{2}$/i.test(r.country) ||
						!Number.isInteger(r.quantity) ||
						(r.hs && !/^\d{6}(?:\d{2}){0,2}$/.test(r.hs))
				) ||
				c.boxes.some((b) => !(b.weight > 0 && b.width > 0 && b.height > 0 && b.length > 0))
			) {
				area.textContent = t(
					"请补全发货日、地址、申报资料和每箱尺寸",
					"Completa fecha, ruta, declaración y dimensiones"
				);
				return;
			}
			area.textContent = t("正在查询 DHL…", "Consultando DHL…");
			estimateTimer = setTimeout(async () => {
				if (area !== find("[data-landed]")) return;
				const result = await api(
					"_mydhl.landed",
					{ values: JSON.stringify(c) },
					"POST"
				).catch(() => null);
				if (seq !== estimateVersion || area !== find("[data-landed]") || d.customs !== c)
					return;
				if (result && !result.error) d.landed = result;
				area.innerHTML = landedResult(result);
			}, delay);
		}
		function quotes(edit = false) {
			const choose = d.review && d.stage === "待审批";
			const picked = d.choice ?? (choose ? choice : null) ?? d.recommended;
			const prices = d.quotes.map((q) => bidCents(q, edit));
			const days = d.quotes.map((q) => Number(q.days)).filter((n) => n > 0);
			const review = !edit && choose && inbox === "approvals";
			const single = review && d.cargo.length === 1 && d.cargo[0];
			const rows = d.quotes
				.map((q, i) => offerRow(q, i, edit, choose, picked, prices, days, single))
				.join("");
			const title = edit
				? t("运输方案与报价", "Opciones y cotizaciones")
				: t("报价对比", "Comparativa de ofertas");
			const warnings = review ? quoteWarnings(picked, prices) : "";
			const tools = edit
				? primary(t("＋ 添加报价", "＋ Añadir oferta"), "addQuote")
				: single
				? hint(
						t(
							"单件运费 = 合计 ÷ 本票数量　·　含运费单价 = 采购单价 + 单件运费",
							"Flete unitario = total ÷ cantidad del envío · Precio con flete = compra + flete unitario"
						)
				  )
				: "";
			return (
				card(
					warnings +
						bar(title + " · " + d.quotes.length, tools) +
						(edit
							? hint(
									t(
										"按公斤计价时，计费重量留空默认用装箱毛重 ",
										"Por kg: si no se indica otro peso, se usa el peso bruto de "
									) +
										qty(grossKg()) +
										" kg"
							  )
							: "") +
						table(
							[
								edit ? t("推荐", "Sugerencia") : t("选定", "Selección"),
								t("承运商 / 方式", "Transportista / Medio"),
								t("币种", "Moneda"),
								t("计价 / kg", "Base / kg"),
								t("报价", "Tarifa"),
								t("附加费", "Extras"),
								t("合计", "Total"),
								...(single
									? [
											t("单件运费", "Flete unitario"),
											t("含运费单价", "Precio con flete"),
									  ]
									: []),
								t("参考天数", "Días"),
								t("已含费用", "Incluye"),
								t("附件", "Adjunto"),
							],
							rows,
							single ? "it-offers it-unit-offers" : "it-offers"
						) +
						quoteNote(edit) +
						(review && d.cargo.length > 1 && rows ? itemQuotes(prices, picked) : "")
				) +
				"<div data-declaration>" +
				declaration(edit) +
				"</div>" +
				(d.splits?.length ? splitView(edit, picked, prices) : "")
			);
		}
		function updateBids() {
			const prices = d.quotes.map((q) => bidCents(q, true));
			prices.forEach((_, i) => {
				const cell = find(`[data-bid="${i}"]`);
				if (cell) cell.innerHTML = bidSummary(i, prices);
			});
			splitView(true, d.recommended, prices, true);
		}
		function canChangeCompany() {
			return !d.name || d.can_change_company;
		}
		const companyAddresses = () => recipients.filter((r) => r.company === d.company);
		function setReceiver(company) {
			d.company = company;
			if (d.destinationFor) return;
			const entries = companyAddresses();
			const preferred = entries.find((r) => r.is_shipping_address);
			// Several contacts can share one factory. Never guess between distinct sites.
			const location = [
				"address_line1",
				"address_line2",
				"city",
				"state",
				"country",
				"pincode",
			];
			const oneSite = entries.every((r) =>
				location.every((k) => (r[k] || "") === (entries[0][k] || ""))
			);
			d.destination = preferred?.snapshot || (oneSite ? entries[0]?.snapshot : "") || "";
		}
		function chooseContact(side, entry) {
			d[side] = entry.snapshot;
			if (side === "destination") d.destinationFor = d.company;
			dirty = true;
		}
		function receiverField() {
			const label = t("收件人 / 电话 / 详细地址", "Destinatario / Teléfono / Dirección");
			const entries = companyAddresses();
			const title = t("选择公司地址", "Elegir dirección de la empresa");
			const menu = entries.length
				? '<select class="it-btn" style="field-sizing:content;max-width:100%" ' +
				  `data-bind="recipient" aria-label="${title}"><option disabled selected value="">${title} · ${
						entries.length
				  }</option>${entries
						.map(
							(r) =>
								`<option value="${esc(r.name)}">${esc(
									[
										r.address_title,
										r.address_line1,
										r.address_line2,
										r.city,
										r.pincode,
									]
										.filter(Boolean)
										.join(" · ")
								)}</option>`
						)
						.join("")}</select>`
				: "";
			const verify =
				d.destinationFor && d.destinationFor !== d.company
					? hint(
							t(
								"收货公司已更改，请核对保留的收件地址",
								"Cambió la empresa. Revisa la dirección conservada."
							)
					  )
					: "";
			return (
				'<div class="it-field"><span>' +
				label +
				"</span>" +
				'<textarea class="it-input" data-bind="d.destination" aria-label="' +
				label +
				'">' +
				esc(d.destination) +
				'</textarea><div class="it-tools">' +
				menu +
				link(t("从地址簿选择", "Ver direcciones"), "book", "destination") +
				"</div>" +
				verify +
				"</div>"
			);
		}
		function addresses() {
			return card(
				bar(t("收寄件信息", "Origen y destino")) +
					grid(
						field(
							t("收货 / 提货公司", "Empresa que recibe o recoge"),
							canChangeCompany()
								? select("d.company", d.company, env.companies)
								: esc(d.company)
						) +
							field(
								t("摘要", "Resumen"),
								input("d.plan", d.plan, t("如：模具及包装", "Ej. Moldes y cajas"))
							) +
							date(
								"d.depart_on",
								d.depart_on,
								t("计划发货日期", "Fecha prevista de salida")
							)
					) +
					grid(
						field(
							t("寄件人 / 起运地址", "Remitente / Origen"),
							input("d.origin", d.origin, t("寄件地址", "Origen")) +
								link(t("从地址簿选择", "Ver direcciones"), "book", "origin")
						) + receiverField()
					) +
					field(
						t("运输用途及注意事项", "Motivo e instrucciones"),
						input("d.remarks", d.remarks, t("选填", "Opcional"))
					)
			);
		}

		function editor() {
			const labels = [
				t("选择货物", "Artículos"),
				t("装箱单", "Empaque"),
				t("报价与送审", "Cotizar y enviar"),
			];
			return (
				bar(
					d.name || t("物流申请", "Nueva solicitud de logística"),
					back() +
						(d.name ? progressHeader(d) : "") +
						btn(t("存草稿", "Guardar borrador"), "save")
				) +
				'<nav class="it-tabs">' +
				labels
					.map((v, i) =>
						btn(i + 1 + " · " + v, "step", i, step === i ? "it-active" : "")
					)
					.join("") +
				"</nav>" +
				(d.decision ? tag(d.decision, "warm") : "") +
				proxyHistory() +
				(step === 0
					? addresses() + cargo()
					: step === 1
					? manifest(true) + packEditor()
					: quotes(true) + manifest()) +
				'<div class="it-footer">' +
				(step ? btn(t("上一步", "Atrás"), "step", step - 1) : "") +
				(step < 2
					? primary(labels[step + 1] + " →", "step", step + 1)
					: primary(t("提交审批", "Enviar a aprobación"), "submit")) +
				"</div>"
			);
		}
		function contactActions(r, i) {
			let actions =
				!r.disabled && r.can_edit ? btn(t("编辑", "Editar"), "editAddress", i) : "";
			if (focus && !r.disabled) return actions + btn(t("使用", "Usar"), "pick", i);
			if (address || !r.can_manage) return actions;
			actions += r.disabled
				? btn(t("恢复", "Reactivar"), "restore", i)
				: btn(t("停用", "Desactivar"), "disable", i);
			if (r.can_delete && !focus) actions += btn(t("删除", "Eliminar"), "delete", i);
			return actions;
		}
		function book() {
			const editing = Boolean(address?.name);
			const fields = {
				address_title: t("联系人", "Contacto"),
				phone: t("电话", "Teléfono"),
				country: t("国家（英文）", "País (en inglés)"),
				city: t("城市", "Ciudad"),
				state: t("州 / 省", "Estado"),
				pincode: t("邮编", "Código postal"),
				email_id: "Email",
				address_line1: t("详细地址", "Dirección"),
				address_line2: t("地址补充（选填）", "Interior o referencias"),
			};
			return (
				bar(
					t("收寄件地址簿", "Libreta de direcciones"),
					link(t("‹ 返回", "‹ Volver"), "closeBook") +
						(env.review && env.create
							? btn(t("核对历史地址", "Revisar anteriores"), "suggest")
							: "") +
						(env.create
							? primary(t("＋ 新建地址", "＋ Nueva dirección"), "address")
							: "")
				) +
				(address
					? card(
							bar(
								editing
									? t("编辑地址", "Editar dirección")
									: t("新建地址", "Nueva dirección")
							) +
								grid(
									field(
										t("可见范围", "Visibilidad"),
										editing && !env.admin
											? esc(address.company)
											: select("addr.company", address.company, [
													"",
													sharedLabel,
													...env.companies,
											  ])
									) +
										Object.entries(fields)
											.map(([key, label]) =>
												field(
													label,
													input("addr." + key, address[key], label)
												)
											)
											.join("")
								) +
								hint(
									editing
										? t(
												"修改地址簿不会更新已保存的物流单。",
												"Los envíos guardados conservan su dirección."
										  )
										: t(
												"共用地址可供各公司物流人员选择，提货公司在物流申请中指定。",
												"La empresa que recoge se elige en la solicitud, no en la dirección."
										  )
								) +
								(address.raw ? hint(address.raw) : "") +
								'<div class="it-footer">' +
								btn(t("取消", "Cancelar"), "cancelAddress") +
								primary(
									focus
										? t("保存并使用", "Guardar y usar")
										: editing
										? t("保存修改", "Guardar cambios")
										: t("确认保存", "Guardar"),
									"storeAddress"
								) +
								"</div>"
					  )
					: "") +
				(env.create && !address
					? '<nav class="it-tabs">' +
					  btn(
							t("使用中", "Activas"),
							"bookTab",
							"active",
							inactive ? "" : "it-active"
					  ) +
					  btn(
							t("已停用", "Inactivas"),
							"bookTab",
							"inactive",
							inactive ? "it-active" : ""
					  ) +
					  "</nav>"
					: "") +
				'<div class="it-tools">' +
				input(
					"bookQuery",
					bookQuery,
					t("姓名、电话或地址", "Contacto, teléfono o dirección"),
					"search"
				) +
				btn(t("查找", "Buscar"), "bookSearch") +
				"</div>" +
				(candidates.length
					? card(
							bar(t("待核对，不会自动导入", "Verificar antes de guardar")) +
								candidates
									.map(
										(r, i) =>
											'<div class="it-line">' +
											hint(r.raw) +
											link(t("核对", "Revisar"), "candidate", i) +
											"</div>"
									)
									.join("")
					  )
					: "") +
				(contacts.length
					? contacts
							.map(
								(r, i) =>
									'<div class="it-line it-address">' +
									"<div>" +
									stack(
										r.address_title + "  " + r.phone,
										[
											r.company || sharedLabel,
											r.address_line1,
											r.address_line2,
											r.city,
											r.state,
											r.pincode,
											r.country,
										]
											.filter(Boolean)
											.join(" · ")
									) +
									'</div><div class="it-tools">' +
									contactActions(r, i) +
									"</div></div>"
							)
							.join("")
					: empty(t("暂无匹配地址", "Sin resultados")))
			);
		}
		function scanView(status, scan) {
			const last = scan?.latest || scan || {};
			return (
				'<div class="it-line">' +
				stack(
					status,
					[
						last.date || last.timestamp || last.time || last.updated_at,
						last.location?.address?.addressLocality || last.city || last.place,
						last.description || last.event || last.text || last.status,
						last.eta,
					]
						.filter((x) => typeof x === "string")
						.join(" · ")
				) +
				"</div>"
			);
		}
		const dhlLabels = {
			PU: ["已揽收", "Recolectado"],
			SA: ["已收件", "Recibido por DHL"],
			PL: ["分拣处理", "Procesado"],
			AF: ["到达分拣中心", "Llegada al centro de clasificación"],
			DF: ["离开转运站", "Salida de la estación"],
			TR: ["运输中", "En tránsito"],
			AR: ["到达派送站", "Llegada a la estación de entrega"],
			WC: ["派送中", "En reparto"],
			CR: ["清关完成", "Despacho aduanero completo"],
			RR: ["清关进度更新", "Actualización de aduana"],
			UD: ["清关动态", "Evento aduanal"],
			CD: ["清关动态", "Evento aduanal"],
			IC: ["办理清关", "En proceso de despacho aduanero"],
			SM: ["等待下一班转运", "En espera del próximo traslado"],
			AD: ["已安排派送", "Entrega programada"],
			PY: ["DHL 已收到货件费用", "DHL recibió el pago de cargos del envío"],
			OH: ["运输暂停", translate.运输暂停],
			RD: ["拒收", "Entrega rechazada"],
			ND: ["未能派送", "Intento de entrega fallido"],
			CC: ["待自提", "Listo para recoger"],
			OK: ["已签收", "Entregado"],
		};
		function carrierTimeline(scan, sea, air) {
			const title = sea ? scan.provider : "MyDHL Express";
			const dmc = sea && title === "大墨仓";
			const names = sea ? {} : dhlLabels;
			const missing = sea
				? {
						mismatch: t(
							"货代返回的单号不一致，已保留台账记录。",
							"La guía recibida no coincide. Se mantiene el registro."
						),
						pending: t("等待首次查询", "Pendiente de la primera consulta"),
						missing: t(
							"货代未返回该运单的轨迹",
							"El agente no devolvió eventos para esta guía"
						),
						ambiguous: t(
							"货代返回多票同号记录，需核对",
							"Hay varias coincidencias para esta guía"
						),
						unavailable: t(
							"本次查询未取得轨迹，保留台账记录。请核对运单号。",
							"Sin respuesta del agente. Se mantiene el registro. Verifica la guía."
						),
				  }
				: {
						invalid: t("运单号格式不符，请核对面单", "Formato de guía no válido"),
						missing: t("DHL 未找到这票运单，请核对号码", "DHL no encontró esta guía"),
						ambiguous: t(
							"DHL 返回多票同号记录，需核对",
							"Hay varias coincidencias para la guía"
						),
						unavailable: t("DHL 本次查询失败", "No se pudo consultar DHL"),
				  };
			if (!scan?.latest)
				return card(
					bar(title) +
						hint(
							missing[scan?.error] ||
								t("暂无承运商轨迹", "Sin eventos del transportista")
						)
				);
			const rows = [scan.latest, ...(scan.history || [])];
			const label = (e) =>
				sea
					? t(e.text, e.spanish || e.text)
					: names[e.type]
					? t(...names[e.type])
					: e.text;
			const stamp = (e) => (e.time || "").replace("T", " ");
			const recorded = dmc
				? t("货代录入时间", "Registro del agente")
				: t("货代记录时间", "Hora reportada por el agente");
			const done = scan.code === "delivered";
			const eta = scan.eta?.slice(0, 10);
			const late = !done && eta && pastArrival(eta);
			const route =
				sea && air
					? [
							[t("入仓", "Recibo"), ["RECEIVED"]],
							[t("起飞", "Salida"), ["TAKEOFF"]],
							[t("落地", "Arribo"), ["LAND"]],
							[t("海外仓", "Almacén"), ["WAREHOUSE"]],
							[t("派送", "Reparto"), ["WC"]],
							[t("签收", "Entrega"), ["OK"]],
					  ]
					: sea
					? [
							[t("入仓", "Recibo"), ["RECEIVED"]],
							[t("装柜", "Carga"), ["LOAD"]],
							[t("离港", "Salida"), ["SAIL"]],
							[t("到港", "Arribo"), ["PORT"]],
							...(dmc
								? [
										[t("转运", "Traslado"), ["TRANSFER"]],
										[t("放行", "Aduana"), ["CLEARED"]],
								  ]
								: []),
							...(!dmc || rows.some((e) => e.type === "WC")
								? [[t("派送", "Reparto"), ["WC"]]]
								: []),
							[t("签收", "Entrega"), ["OK"]],
					  ]
					: [
							[t("揽收", "Recogida"), ["SA", "PU"]],
							[
								t("运输", "Tránsito"),
								["AF", "DF", "PL", "TR", "AR", "RR", "CR", "UD", "CD", "IC", "SM"],
							],
							[t("派送", "Reparto"), ["WC"]],
							[t("签收", "Entrega"), ["OK"]],
					  ];
			const checkpoints = route.map(([, codes]) => rows.find((e) => codes.includes(e.type)));
			const current = checkpoints.findLastIndex(Boolean);
			return (
				'<section class="it-dhl' +
				(done ? " is-done" : "") +
				'">' +
				"<header><span>" +
				esc(title) +
				"</span>" +
				(done
					? ""
					: late
					? tag(t("超过预计送达日", "Fecha estimada vencida"), "warm")
					: "") +
				"</header>" +
				"<h3>" +
				esc(dmc ? label(rows[0]).split("\n")[0] : label(rows[0])) +
				"</h3><p>" +
				esc([dmc ? recorded : rows[0].place, stamp(rows[0])].filter(Boolean).join(" · ")) +
				"</p>" +
				(!done && eta
					? hint(
							(late
								? t("原预计送达 ", "Estimación anterior ")
								: t("预计送达 ", "Entrega estimada ")) + eta
					  )
					: "") +
				'<ol class="it-dhl-route">' +
				route
					.map(([name], k) => {
						const point = checkpoints[k];
						return (
							'<li class="' +
							(point ? "seen" : "") +
							(k === current ? " current" : "") +
							'">' +
							"<i></i><b>" +
							name +
							"</b><time>" +
							(point ? esc((point.occurred_on || stamp(point)).slice(5, 10)) : "—") +
							"</time></li>"
						);
					})
					.join("") +
				"</ol>" +
				(scan.stale
					? '<p class="it-dhl-note">' +
					  t("更新失败，保留上次轨迹", "Se muestra la última consulta exitosa") +
					  "</p>"
					: "") +
				'<div class="it-dhl-meta"><b>' +
				t("全部节点", "Eventos") +
				" · " +
				rows.length +
				"</b>" +
				"<span>" +
				(sea ? recorded : t("各站当地时间", "Hora local de cada estación")) +
				"</span></div>" +
				'<ol class="it-dhl-scans">' +
				rows
					.map((e, i) => {
						const time = stamp(e);
						const [heading, ...lines] = dmc ? label(e).split("\n") : [label(e)];
						return (
							"<li><time>" +
							esc(time.slice(0, 10)) +
							"<strong>" +
							esc(time.slice(11, 19)) +
							"</strong></time>" +
							"<i></i><div><b>" +
							esc(heading) +
							"</b>" +
							(i === 0 ? "<em>" + t("最新", "Último") + "</em>" : "") +
							lines.map((line) => "<small>" + esc(line) + "</small>").join("") +
							(e.place ? "<span>" + esc(e.place) + "</span>" : "") +
							(names[e.type] && e.text && e.type !== "OK"
								? "<small>" + esc(e.text) + "</small>"
								: "") +
							"</div></li>"
						);
					})
					.join("") +
				"</ol>" +
				hint(
					(scan.updated
						? t("更新于 ", "Actualizado ") + scan.updated + " UTC+8 · "
						: "") + (sea ? title : "DHL Express")
				) +
				"</section>"
			);
		}
		function receiptReason(e) {
			return {
				guide: t("运单号重复或与审批不符", "Guía duplicada o distinta"),
				shared: t("多票共用审批，需逐票确认", "Varias guías, verificar por separado"),
				manual: t("保留人工跟进设置", "Se mantiene el estado manual"),
				warehouse: t("仓库已审批，待确认实际收货", "Falta confirmar la entrega física"),
				unverified: t("待核实签收凭证", "Revisar comprobante de entrega"),
				partial: t("部分到货或数量有差异", "Entrega parcial o con diferencias"),
				conflict: t("收货记录不一致", "Hay registros contradictorios"),
				dates: t("签收日期冲突", "Fechas de entrega contradictorias"),
				return: t("有退回记录，需核实去向", "Hay una devolución, verificar destino"),
			}[e.problem];
		}
		function receiptEvidence(d) {
			const e = d.oa_receipt;
			if (!e) return "";
			const reason = receiptReason(e);
			const note = e.proof
				? t("凭证已匹配运单", "Guía verificada con comprobante")
				: e.received
				? t("审批留言确认收货", "Entrega confirmada en comentarios")
				: "";
			const details = [
				reason,
				note &&
					[
						note,
						e.guide || d.tracking,
						e.date || t("签收日未注明", "Sin fecha de entrega"),
					]
						.filter(Boolean)
						.join(" · "),
				e.shortage &&
					[
						e.purchase_note,
						t(
							"收货差异，采购入库待核对",
							"Diferencia en recepción, verificar entrada de compra"
						),
						e.code_check && t("物料编码待核", "Revisar código de material"),
					]
						.filter(Boolean)
						.join(" · "),
				e.warehouse && t("仓库验货确认 ", "Verificación de almacén ") + e.warehouse,
				e.review && t("入库审核通过 ", "Revisión de recepción aprobada ") + e.review,
			].filter(Boolean);
			return card(
				bar(
					t("钉钉收货记录", "Recepción en DingTalk"),
					tag(
						reason || e.shortage
							? t("待核对", "Por revisar")
							: t("已签收", "Entregado"),
						reason || e.shortage ? "warm" : "green"
					)
				) + details.map(hint).join("")
			);
		}
		const originalReviewers = (people) =>
			t("原审批人 ", "Responsable original · ") +
			people.map((p) => p.name || p.user).join(" / ");
		const proxyAction = (action) =>
			action === "approve"
				? t("代为批准", "Aprobar en suplencia")
				: t("代为退回", "Devolver en suplencia");
		function historyEntry(e) {
			const proxy = e.proxy_for?.length;
			const label = proxy
				? proxyAction(e.action)
				: events[e.action]
				? t(...events[e.action])
				: tr(e.action);
			const info = [
				e.actor,
				proxy && originalReviewers(e.proxy_for),
				e.previous_tracking && e.previous_tracking + " → " + e.tracking,
				e.note,
				e.qty,
			].filter(Boolean);
			for (const [key, [before, after]] of Object.entries(e.date_changes || {}))
				info.push(columnName(key) + " " + (before || "—") + " → " + (after || "—"));
			return (
				'<div class="it-line">' + stack(label, info.join(" · ")) + hint(e.at) + "</div>"
			);
		}
		function dateHistory(ticket) {
			const corrections = (ticket.history || []).filter((e) => e.date_changes);
			return corrections.length
				? '<details class="it-shipping-info"><summary>' +
						t("日期修改记录", "Historial de fechas") +
						" · " +
						corrections.length +
						"</summary>" +
						corrections.reverse().map(historyEntry).join("") +
						"</details>"
				: "";
		}
		function proxyHistory() {
			const entries = (d.history || []).filter((e) => e.proxy_for?.length);
			return entries.length
				? '<details class="it-shipping-info"><summary>' +
						t("代审批记录", "Historial de suplencias") +
						" · " +
						entries.length +
						"</summary>" +
						entries.reverse().map(historyEntry).join("") +
						"</details>"
				: "";
		}
		function timeline(d) {
			return receiptEvidence(d) + transportEvents(d);
		}
		function transportEvents(d) {
			const scans = Object.entries(d.scans || {});
			const eventsFromSource = [
				[t("已交货代", "Entregado al agente"), d.handoff_on],
				[t("已装柜", "Cargado"), d.loaded_on],
				[tr("已到港"), d.arrived_on],
				[tr("已放行"), d.cleared_on],
				[tr("已提货"), d.picked_on],
				[tr("已签收"), d.signed_on],
				[t("实际发货", "Salida real"), d.departed_on],
				[t("实际到厂", "Llegada real"), d.delivered_on],
				[
					t("钉钉 · 仓库验货确认", "DingTalk · Recepción verificada"),
					d.milestones?.warehouse,
				],
				[t("钉钉 · 审核入库", "DingTalk · Recepción aprobada"), d.milestones?.review],
			]
				.filter(([, date]) => date)
				.sort((a, b) => String(b[1]).localeCompare(String(a[1])));
			if (hasCarrierTimeline(d)) {
				const sea = d.forwarder_track;
				const tracks = sea
					? { [d.tracking]: sea }
					: d.dhl_tracks || { [d.tracking]: d.dhl };
				return (
					Object.entries(tracks)
						.map(
							([ref, scan]) =>
								(!sea && d.dhl_tracks ? bar(ref) : "") +
								carrierTimeline(scan, Boolean(sea), d.mode === "空运 DDP")
						)
						.join("") +
					(eventsFromSource.length
						? '<details class="it-source-events"' +
						  (sea && !sea.latest ? " open" : "") +
						  "><summary>" +
						  t("台账与审批节点", "Registro y aprobaciones") +
						  "</summary>" +
						  eventsFromSource
								.map(([name, date]) => scanView(name, { date }))
								.join("") +
						  "</details>"
						: "")
				);
			}
			const courier =
				d.dhl && !scans.length
					? [d.dhl.latest, ...(d.dhl.history || [])].filter(Boolean)
					: [];
			const connected = d.mode?.startsWith("海运")
				? env.settings?.sea
				: /DHL/i.test(d.carrier) && env.settings?.dhl;
			return card(
				bar(
					t("物流轨迹", "Seguimiento"),
					tag(
						d.stage === "已到厂"
							? t("到厂停查", "Consulta detenida")
							: connected
							? t("每日更新", "Actualización diaria")
							: t("手工跟进", "Seguimiento manual")
					)
				) +
					(d.tracking || d.bill || d.containers
						? hint(
								[
									d.carrier,
									d.tracking,
									d.bill,
									d.containers,
									d.eta ? t("预计到厂 ", "Llegada estimada ") + d.eta : "",
								]
									.filter(Boolean)
									.join(" · ")
						  )
						: "") +
					(shippingStatus(d) ? stack(tr(shippingStatus(d)), d.exception) : "") +
					courier.map((scan) => scanView(scan.text, { ...scan, text: "" })).join("") +
					eventsFromSource.map(([name, date]) => scanView(name, { date })).join("") +
					(!scans.length && !courier.length && !d.scan
						? hint(t("暂无承运商轨迹", "Sin eventos del transportista"))
						: "") +
					scans
						.map(([ref, s]) => scanView(ref + " · " + s.status, s.live || s))
						.join("") +
					[...(d.history || [])].reverse().map(historyEntry).join("")
			);
		}
		const dateFields = ["date", "handoff_on", "eta"];
		const missingDeparture = () => t("请填写实际发货日期", "Indica la fecha real de salida");
		const dispatchDateLabel = (k) =>
			k === "date"
				? t("实际发货日期 *", "Fecha real de salida *")
				: k === "handoff_on"
				? t("交货代日期", "Entrega al agente")
				: columnName(k);
		let lookup, suggested, manualDates;
		const dhlForm = () =>
			env.settings?.mydhl &&
			d?.can_dispatch &&
			d.stage === "待发货" &&
			d.mode === "快递" &&
			/\bDHL\b/i.test(dispatch.carrier || "");
		function dispatchHint() {
			if (!dhlForm())
				return hint(
					t(
						"拿到单号可先暂存。交运后核对实际发货日期并确认。",
						"Guarda la guía y confirma la fecha real al entregar el envío."
					)
				);
			const message =
				lookup?.message ||
				t(
					"填入 DHL 运单号后自动查询取件和预计送达日期。仅有面单可先暂存。",
					"Al ingresar la guía DHL se consultan la recolección y la entrega estimada. Puedes guardar el borrador."
				);
			return (
				hint(message) +
				(lookup?.done ? link(t("重新查询", "Volver a consultar"), "retryDHL") : "")
			);
		}
		function updateHint() {
			const line = find("[data-dispatch-hint]");
			if (line) line.innerHTML = dispatchHint();
		}
		function suggestDate(key, value) {
			dispatch[key] = value;
			const el = find('[data-bind="ship.' + key + '"]');
			if (el) el.value = value;
			if (value) suggested.add(key);
			else suggested.delete(key);
		}
		function queueDHL(changedGuide = false) {
			if (lookup?.timer) window.clearTimeout(lookup.timer);
			lookup = null;
			if (changedGuide) for (const k of suggested) suggestDate(k, "");
			const tracking = dispatch.tracking?.trim();
			if (dhlForm() && tracking) {
				const numbers = tracking
					.split(/\r?\n/)
					.map((s) => s.trim().toUpperCase())
					.filter(Boolean);
				const valid =
					numbers.length <= 10 &&
					new Set(numbers).size === numbers.length &&
					numbers.every((n) => /^(?=.*[0-9])[A-Z0-9-]{10,11}$/.test(n));
				if (valid) {
					const job = (lookup = {
						ticket: d,
						tracking,
						message: t("正在查询 DHL…", "Consultando DHL…"),
					});
					job.timer = window.setTimeout(() => queryDHL(job), 450);
				} else
					lookup = {
						message: t(
							"自动查询支持 1–10 个不同的 DHL 运单号，每行一个，长度 10 或 11 位。",
							"Indica de 1 a 10 guías DHL distintas de 10 u 11 caracteres, una por línea."
						),
					};
			}
			updateHint();
		}
		function queryDHL(job) {
			if (job !== lookup || job.ticket !== d || screen !== "ticket") return;
			if (job.timer) window.clearTimeout(job.timer);
			job.timer = null;
			job.done = false;
			job.message = t("正在查询 DHL…", "Consultando DHL…");
			updateHint();
			job.pending = api(
				"_request.dispatch_dates",
				{ ...identity(), tracking: job.tracking },
				"POST"
			)
				.catch(() => null)
				.then((result) => {
					if (job !== lookup || job.ticket !== d || screen !== "ticket") return;
					job.done = true;
					if (!result || result.error) {
						job.message =
							result?.error === "ambiguous"
								? t(
										"DHL 返回多票记录，请核对单号。",
										"DHL encontró varias guías. Verifica el número."
								  )
								: result?.error === "missing"
								? t(
										"DHL 暂无记录，请核对单号或先暂存。",
										"DHL aún no tiene datos. Verifica la guía o guarda el borrador."
								  )
								: result?.error === "carrier"
								? t(
										"请先暂存新的承运商，再查询 DHL。",
										"Guarda el cambio de transportista antes de consultar DHL."
								  )
								: t(
										"DHL 暂时无法查询，可手填日期或先暂存。",
										"DHL no está disponible. Indica las fechas o guarda el borrador."
								  );
					} else {
						for (const k of dateFields) {
							if (
								result[k] &&
								!manualDates.has(k) &&
								(!dispatch[k] || suggested.has(k))
							)
								suggestDate(k, result[k]);
						}
						job.message = [
							result.date
								? t("DHL 取件 ", "Recolección DHL ") + result.date
								: !result.conflict &&
								  t(
										"DHL 暂无取件记录，可先暂存",
										"Sin recolección DHL. Puedes guardar el borrador"
								  ),
							result.eta
								? t("预计送达 ", "Entrega estimada ") + result.eta
								: !result.conflict &&
								  t("暂无预计送达日期", "Sin entrega estimada"),
							result.conflict &&
								t(
									"日期不一致，请核对后补填",
									"Las fechas difieren. Revísalas y completa los campos"
								),
							dateFields.some((k) => result[k] && dispatch[k] !== result[k]) &&
								t("保留了手填日期", "Se conservaron las fechas manuales"),
						]
							.filter(Boolean)
							.join(" · ");
					}
					updateHint();
				});
			return job.pending;
		}
		function dispatchView() {
			const q = d.quotes[d.choice],
				pending = d.stage === "待发货";
			const sea = d.mode.startsWith("海运"),
				air = d.mode.startsWith("空运"),
				ddp = d.mode.endsWith("DDP");
			const entry = (k, title = columnName(k), type = "text") => {
				const value = dispatch[k] ?? "";
				const locked =
					!pending &&
					d.dispatch[k] &&
					["tracking", "bill", "containers", "forwarder", "carrier"].includes(k);
				const attrs = locked ? "readonly" : type === "number" ? 'min="0" step="any"' : "";
				const multi = k === "containers" || (k === "tracking" && d.mode === "快递");
				return field(
					title,
					multi
						? '<textarea rows="1" class="it-input" data-bind="ship.' +
								k +
								'" ' +
								attrs +
								' placeholder="' +
								t("每行一个", "Uno por línea") +
								'">' +
								esc(value) +
								"</textarea>"
						: input("ship." + k, value, title, type, attrs)
				);
			};
			const numbers =
				entry(
					"tracking",
					ddp
						? t("货代单号 / 运单号", "Guía del agente")
						: d.mode === "快递"
						? t("运单号 *", "Guía *")
						: t("运单号", "Guía")
				) +
				(sea || air ? entry("bill", columnName(air ? "air_bill" : "bill")) : "") +
				(sea ? entry("containers", t("柜号", "Contenedores")) : "");
			const route = sea
				? entry("booked_on", columnName("booked_on"), "date") +
				  entry("loaded_on", columnName("loaded_on"), "date") +
				  entry("container_type") +
				  entry("seal") +
				  entry("vessel") +
				  entry("port_from") +
				  entry("port_to") +
				  entry("free_days", t("免柜期（天）", "Días libres"), "number")
				: air
				? entry("flight") +
				  entry("port_from", columnName("airport_from")) +
				  entry("port_to", columnName("airport_to"))
				: "";
			const requirement =
				d.mode === "海运"
					? t("提单号、柜号至少填一项。", "Indica el B/L o el contenedor. ")
					: sea || air
					? t("以上单号至少填一项。", "Indica al menos una referencia. ")
					: "";
			return card(
				bar(
					dispatchLabel(d),
					tag(
						tr(q.mode) +
							" · " +
							q.carrier +
							" · " +
							money(q.amount) +
							" " +
							q.currency,
						"neutral"
					)
				) +
					(pending
						? '<div class="it-tools">' +
						  (requirement ? hint(requirement) : "") +
						  '<div class="it-tools" role="status" data-dispatch-hint>' +
						  dispatchHint() +
						  "</div></div>"
						: "") +
					grid(
						numbers,
						...dateFields.map((k) => entry(k, dispatchDateLabel(k), "date"))
					) +
					grid(
						entry("carrier"),
						entry("forwarder"),
						entry("chargeable_kg", columnName("chargeable_kg"), "number"),
						entry("invoice", t("商业发票号", "Factura comercial"))
					) +
					(route
						? grid(
								route,
								entry("eta_port", columnName("eta_port"), "date"),
								entry("customs_agent")
						  )
						: "") +
					grid(entry("memo", t("发货备注", "Nota de envío"))) +
					(pending ? "" : dateHistory(d)) +
					(pending && d.own
						? "<details><summary>" +
						  t("调整预估运费", "Ajustar flete previsto") +
						  "</summary>" +
						  grid(
								entry(
									"estimate",
									columnName("estimate") + " " + q.currency,
									"number"
								),
								note(
									t("运费有差异时必填原因", "Explica cualquier cambio de precio")
								)
						  ) +
						  "</details>"
						: "") +
					'<div class="it-footer">' +
					(pending
						? hint(
								t("发货前核对装箱重量和采购货值", "Revisa pesos y valor de compra")
						  ) +
						  btn(t("暂存资料", "Guardar borrador"), "saveDispatch") +
						  primary(t("确认已发货", "Confirmar salida"), "transition", "运输中")
						: primary(t("保存资料", "Guardar datos"), "saveDispatch")) +
					"</div>",
				"it-dispatch"
			);
		}
		const note = (ph) => field(t("备注", "Observaciones"), input("comment", comment, ph));
		function controls() {
			if (!d.write) return "";
			if (d.review) {
				const proxy = d.proxy_for?.length;
				return card(
					(proxy
						? bar(
								t("管理员代审批", "Aprobación en suplencia"),
								tag(originalReviewers(d.proxy_for), "warm")
						  ) +
						  field(
								t("代审批原因 *", "Motivo de la suplencia *"),
								input(
									"comment",
									comment,
									t(
										"请说明代审批原因，退回时一并写明修改要求",
										"Indica el motivo y, si devuelves la solicitud, qué debe corregirse"
									),
									"text",
									"required"
								)
						  )
						: note(t("退回时必填原因", "Motivo obligatorio para devolver"))) +
						'<div class="it-footer">' +
						btn(
							proxy ? proxyAction("reject") : t("退回修改", "Devolver"),
							"transition",
							"reject"
						) +
						primary(
							proxy ? proxyAction("approve") : t(...events.approve),
							"transition",
							"approve"
						) +
						"</div>"
				);
			}
			if (d.stage === "待发货" && d.can_dispatch) return dispatchView();
			if (transit.includes(d.stage) && d.stage !== "已到厂")
				return (
					(d.can_dispatch ? dispatchView() : "") +
					card(
						bar(t("登记运输进度", "Registrar avance")) +
							grid(
								field(
									t("新节点", "Etapa"),
									select(
										"manual.stage",
										manual.stage,
										transit.slice(transit.indexOf(d.stage) + 1)
									)
								) +
									date("manual.date", manual.date, t("实际日期", "Fecha real")) +
									note(t("节点说明", "Detalles"))
							) +
							primary(t("确认更新", "Actualizar"), "transition", manual.stage)
					)
				);
			return "";
		}

		function receipt() {
			if (d.stage !== "已到厂") return "";
			return card(
				bar(
					t("海外签收与入库", "Recepción en destino"),
					d.write
						? (api.receipt
								? btn(t("关联已有入库", "Vincular recepción"), "adopt")
								: "") + btn(t("上传凭证", "Subir evidencia"), "evidence")
						: ""
				) +
					table(
						[
							labelItem,
							labelCompany,
							t("已收 / 草稿 / 待收", "Recibido / Borrador / Pendiente"),
							t("本次实收", "Recibir"),
							t("入库仓 / 库位", "Almacén / Ubicación"),
						],
						d.cargo
							.map((r, i) => {
								const v = d.progress[r.name],
									s = receiving[i],
									can = v.remaining > 0 && d.write;
								const where =
									r.receive_mode === "直接签收"
										? esc(r.receiver)
										: s.pending
										? link(
												t("匹配当地订单", "Vincular orden local"),
												"match",
												i
										  ) + link(t("仅签收", "Registrar sin entrada"), "sign", i)
										: '<input class="it-input" list="it-loc-' +
										  i +
										  '" data-bind="receive.' +
										  i +
										  '.warehouse" placeholder="' +
										  t("库位短码", "Ubicación") +
										  '" value="' +
										  esc(s.warehouse) +
										  '"><datalist id="it-loc-' +
										  i +
										  '">' +
										  s.places
												.map(
													(p) =>
														'<option value="' + esc(p) + '"></option>'
												)
												.join("") +
										  "</datalist>";
								return row([
									stack(
										r.item_code || r.description,
										r.local_order || r.purchase_order
									),
									esc(r.delivery_company),
									esc(
										[v.received, v.draft, v.remaining].map(qty).join(" / ") +
											" " +
											r.uom
									),
									can ? num("receive." + i + ".qty", s.qty) : "—",
									can ? where : "—",
								]);
							})
							.join("")
					) +
					(local || "") +
					(d.write && receiving.some((r) => r.remaining > 0)
						? note(t("少收、破损等异常", "Faltantes, daños u otras incidencias")) +
						  primary(t("预览本次收货", "Revisar recepción"), "preview")
						: "") +
					(d.receipts || [])
						.map(
							(r) =>
								'<div class="it-line">' +
								stack(r.description + " · " + qty(r.qty), r.signature) +
								(r.reference
									? link(r.reference, "receiptDoc", r.reference)
									: hint(r.receiver)) +
								"</div>"
						)
						.join("") +
					"<div data-preview></div>"
			);
		}
		function costHost() {
			return api.canOpen?.("cost")
				? "<div data-cost></div>"
				: hint(t("无核算权限", "Sin acceso a costos"));
		}
		function logisticsInfo(r) {
			const fields = [
				...new Set([
					...(env.editor?.work_fields || []),
					"invoice",
					"supplier",
					"origin",
					"port_from",
					"port_to",
					"flight",
					"vessel",
					"handoff_on",
					"loaded_on",
					"depart_on",
					"departed_on",
					"eta_port",
					"arrived_on",
					"eta",
					"delivered_on",
					"signed_on",
					"net_kg",
					"chargeable_kg",
					"volume",
				]),
			];
			const info = [
				[t("摘要", "Resumen"), r.plan],
				[t("用途", "Uso"), r.purpose],
				[t("柜号", "Contenedor"), r.containers],
				[t("目标地区", "Región de destino"), r.region],
				[t("申请重量 kg", "Peso solicitado kg"), r.declared_kg],
				[t("报价时效（天）", "Plazo cotizado (días)"), r.quote_days],
				[
					referenceOnly(r)
						? t("运费参考 · 归属待核", "Flete por verificar")
						: columnName("fare"),
					freightLines(r).join(" · "),
				],
				...fields
					.filter(
						(k) =>
							![
								"status",
								"total",
								"currency",
								"ddp_fee",
								"ddp_fee_currency",
							].includes(k)
					)
					.map((k) => [fieldTitle(k), logisticsValue(r, k)]),
			].filter(([, value]) => ![undefined, null, ""].includes(value));
			if (!info.length) return "";
			return (
				'<details class="it-shipping-info"><summary>' +
				t("物流信息", "Datos del envío") +
				'</summary><div class="it-values">' +
				info
					.map(
						([title, value]) =>
							"<div><small>" + esc(title) + "</small>" + esc(value) + "</div>"
					)
					.join("") +
				"</div></details>"
			);
		}
		function inspection() {
			const r = inspecting;
			const idx = rows.findIndex((row) => recordKey(row) === recordKey(r));
			const editable = idx >= 0 && (r.excel?.sheet_ref || r.tracking_ref);
			const resume =
				r.batch &&
				r.source === "钉钉" &&
				!r.shared_approval &&
				!["TERMINATED", "REJECTED"].includes(r.oa_status) &&
				env.create;
			const actions =
				back() +
				(env.cost && r.detail?.length
					? btn(t("成本趋势", "Evolución de costo"), "trend")
					: "") +
				(r.review && !r.source && r.stage === "待审批"
					? primary(t("办理审批", "Revisar solicitud"), "nativeReview", r.name)
					: "") +
				(editable ? btn(t("编辑物流信息", "Editar envío"), "editLogistics", idx) : "") +
				(resume ? btn(t("核对后接办", "Revisar y continuar"), "resume", r.batch) : "") +
				(idx >= 0
					? btn(
							t("轨迹与资料", "Seguimiento y archivos"),
							"timeline",
							idx,
							r.arrival_revision ? "" : "it-primary"
					  )
					: "") +
				(r.arrival_revision && idx >= 0 ? primary(confirmLabel(), "arrival", idx) : "");
			const title = r.tracking || (r.approval_no ? t("暂无运单号", "Sin guía") : r.name);
			return (
				'<header class="it-ticket-head"><div class="it-ticket-top"><div class="it-waybill"><h3>' +
				esc(
					[title, !r.approval_no && r.name !== title && r.name, r.carrier]
						.filter(Boolean)
						.join(" · ")
				) +
				"</h3>" +
				progressHeader(r) +
				'</div><div class="it-tools">' +
				actions +
				"</div></div>" +
				'<div class="it-ticket-meta">' +
				facts(r) +
				(r.approval_no
					? "<div>" + hint(fieldTitle("approval_no")) + esc(r.approval_no) + "</div>"
					: "") +
				logisticsInfo(r) +
				"</div></header>" +
				'<div data-work class="ln-sheet-host" hidden></div><div data-register class="it-inspection">' +
				'<div class="it-ticket-refs">' +
				purchaseInfo(r) +
				"</div>" +
				(r.remarks ? hint(r.remarks) : "") +
				(r.excel ? hint(r.excel.label + " · " + tr(r.node)) : "") +
				(r.shared_approval
					? hint(
							t(
								"多票共用此审批。以下为整份审批的货品和费用。",
								"Varias guías comparten esta aprobación. Los artículos y costos corresponden al conjunto."
							)
					  )
					: "") +
				(r.batch && api.canOpen?.("cost")
					? costHost()
					: card(detailRows(r) + (r.batch ? costHost() : timeline(r)))) +
				(r.attachments?.length
					? card(
							bar(t("随单资料", "Archivos del envío")) +
								r.attachments.map((f) => hint(f.file_name)).join("")
					  )
					: "") +
				"</div>"
			);
		}
		function inspect(r) {
			inspecting = r;
			d = null;
			dirty = false;
			go("inspection");
		}
		function costing() {
			if (d.cost_batch) return costHost();
			if (!transit.includes(d.stage) || !(d.cost_batch || d.can_cost)) return "";
			return card(
				bar(
					t("运费与成本分摊", "Flete y distribución"),
					d.estimate
						? hint(
								t("预估运费 ", "Estimado ") +
									money(d.estimate) +
									" " +
									d.quotes[d.choice].currency
						  )
						: ""
				) +
					(d.incomplete?.length
						? d.incomplete
								.map((line) => {
									const r = d.cargo.find((c) => c.name === line);
									return (
										'<div class="it-line">' +
										stack(r.item_code || r.description, r.delivery_company) +
										btn(
											t("补分重或归属", "Completar peso o área"),
											"complete",
											line
										) +
										"</div>"
									);
								})
								.join("")
						: btn(t("核对并建立费用草稿", "Preparar costos"), "cost"))
			);
		}
		function ticket() {
			const index = rows.findIndex((r) => !r.source && r.name === d.name);
			const preview = overview() && !d.own && !d.can_dispatch;
			const showTimeline =
				!preview &&
				!d.review &&
				d.node !== "未进入追踪" &&
				!(d.cost_batch && api.canOpen?.("cost"));
			const ticketActions =
				preview || index < 0
					? ""
					: btn(t("轨迹与资料", "Seguimiento y archivos"), "timeline", index) +
					  (rows[index].arrival_revision
							? primary(confirmLabel(), "arrival", index)
							: "");
			const undo =
				d.own && ["待审批", "待发货"].includes(d.stage) && d.write
					? btn(t("撤回修改", "Retirar"), "transition", "withdraw")
					: "";
			const head =
				back() +
				bar(
					d.name,
					progressHeader(d) +
						ticketActions +
						(!preview &&
						env.payables &&
						d.approval === "已通过" &&
						!d.archive &&
						d.stage !== "已作废"
							? btn(t("物流应付", "Pagos de logística"), "freightBills", d.name)
							: "") +
						undo
				) +
				grid(
					'<div class="it-route-info">' +
						hint(t("发货摘要", "Resumen")) +
						stack(
							d.plan || d.company,
							[rows[index]?.applicant || d.owner, d.depart_on]
								.filter(Boolean)
								.join(" · ")
						) +
						"</div>",
					'<div class="it-route-info">' +
						hint(t("寄件人 / 起运地址", "Remitente / Origen")) +
						esc(d.origin || "—") +
						"</div>",
					'<div class="it-route-info">' +
						hint(t("收件人 / 送达地址", "Destinatario / Destino")) +
						esc(d.destination || "—") +
						"</div>"
				) +
				(d.remarks ? hint(d.remarks) : "");
			return (
				head +
				purchaseInfo(d, inbox === "approvals") +
				(showTimeline ? "" : proxyHistory()) +
				(preview
					? (index >= 0 && balance(d).some((qty) => qty > 0)
							? detailRows(rows[index], index)
							: "") +
					  manifest() +
					  quotes()
					: d.review
					? quotes() + controls() + manifest()
					: controls() +
					  receipt() +
					  costing() +
					  (showTimeline ? timeline(d) : "") +
					  "<details " +
					  (!transit.includes(d.stage) ? "open" : "") +
					  "><summary>" +
					  t("装箱与报价", "Empaque y ofertas") +
					  "</summary>" +
					  manifest() +
					  quotes() +
					  "</details>") +
				(d.attachments || [])
					.map((r) =>
						r.file_url.startsWith("/private/files/")
							? '<a class="it-btn" href="' +
							  esc(r.file_url) +
							  '" target="_blank" rel="noopener">' +
							  esc(r.file_name) +
							  "</a>"
							: ""
					)
					.join("")
			);
		}
		function settings() {
			const sea = env.settings.forwarder_run;
			return (
				bar(t("国际物流设置", "Configuración"), back()) +
				card(
					bar(
						t("集团统一审批", "Aprobación del grupo"),
						btn(t("设置审批人", "Configurar"), "approval")
					) +
						hint(
							t(
								"申请人不能自审。审批时同时决定运输方式和承运商。",
								"No se permite la autoaprobación. La decisión incluye medio y transportista."
							)
						)
				) +
				card(
					bar(t("在途跟踪 · 每日一次", "Seguimiento diario en tránsito")) +
						["dhl", ...(env.settings.ocean ? ["sea"] : [])]
							.map(
								(k) =>
									'<div class="it-line">' +
									stack(
										k === "sea"
											? "Traqo"
											: "MyDHL Express · 08:00 " +
													t("北京时间", "hora de China"),
										env.settings[k]
											? t("已配置", "Configurado")
											: t("未配置", "Sin configurar")
									) +
									btn(t("配置", "Configurar"), "configure", k) +
									"</div>"
							)
							.join("") +
						(env.settings.run
							? hint(
									t("上次查询 ", "Última consulta ") +
										env.settings.run.time +
										" · " +
										env.settings.run.updated +
										t(" 票更新，", " actualizadas, ") +
										env.settings.run.failed +
										t(" 票待核对", " por revisar") +
										" · " +
										env.settings.run.state
							  )
							: "") +
						(sea
							? '<div class="it-line">' +
							  stack(
									t(
										"海运 / 空运 DDP · 货代查件",
										"DDP marítimo y aéreo · Agentes"
									) +
										" · 08:00 " +
										t("北京时间", "hora de China"),
									sea.time +
										t(" · 唐朝物流 / 大墨仓 · ", " · Tang / DMC · ") +
										sea.updated +
										t(" 票更新，", " actualizadas, ") +
										sea.failed +
										t(" 票待核对，", " por revisar, ") +
										sea.skipped +
										t(" 票跳过", " omitidas")
							  ) +
							  "</div>"
							: "")
				)
			);
		}
		function paint(picker) {
			gridObserver?.disconnect();
			if (find("[data-cost]")) api.pause?.(find("[data-cost]"));
			root.innerHTML =
				'<div role="alert" class="it-warning"></div>' +
				{
					list,
					editor,
					book,
					ticket,
					inspection,
					settings,
				}[screen]();
			api.pageTitle?.querySelector(".it-ticket-back")?.remove();
			if (picker) find("[data-orders]")?.replaceWith(picker);
			if (screen === "editor" && find("[data-landed]") && !d.landed) priceDeclaration();
			if (screen === "ticket" && api.pageTitle) {
				const button = find('[data-act="back"]');
				button.className = "btn btn-default btn-sm it-ticket-back";
				button.addEventListener("click", () => run(() => act("back")));
				api.pageTitle.prepend(button);
			}
			if (screen === "list") {
				attachScroll();
			} else if (screen === "inspection" || screen === "ticket") {
				const base = d || inspecting;
				const linked = rows.find((row) => !row.source && row.name === base.name);
				const r = linked?.excel ? { ...base, ...linked, stage: linked.node } : base;
				const host = find("[data-cost]");
				if (host) {
					host.shipmentTimeline = () =>
						timeline({ ...r, stage: r.node || r.stage }) +
						(r.destination ? hint(r.destination) : "") +
						(r.scan ? scanView(r.status, r.scan) : "");
					api.cost(host, d ? d.cost_batch : r.batch, r);
				}
			}
		}
		async function draft() {
			try {
				await readAddresses();
			} catch {
				recipients = [];
				api.toast(
					t(
						"未能读取地址簿，可手动填写收件地址",
						"No se pudo cargar la libreta. Escribe la dirección."
					)
				);
			}
			if (d.name) d.destinationFor = d.destination && d.company;
			else setReceiver(d.company);
			d.quotes = d.quotes.map((q) =>
				q.basis ? q : { ...freshQuote(), ...q, rate: q.amount }
			);
			d.recommended ??= 0;
			d.splits ??= [{ bu: "", pct: "100" }];
			declarationBase = basis();
			step = 0;
			dirty = false;
			initBox();
			go("editor");
		}
		async function create(arrange = "") {
			d = {
				company: env.companies.includes(env.default) ? env.default : env.companies[0],
				depart_on: env.today,
				origin: "",
				destination: "",
				cargo: [],
				packing: [],
				quotes: [freshQuote()],
				own: true,
				write: true,
			};
			if (arrange) {
				const result = await api("_request.available", { search: arrange });
				const po = result.orders.find((o) => o.name === arrange);
				if (!po) fail(t("此订单没有可安排数量", "Sin cantidad disponible"));
				addOrder(po);
			}
			await draft();
			if (arrange) dirty = true;
		}
		async function open(name) {
			const data = await api("_desk.detail", { name });
			const linked = rows.find((r) => !r.source && r.name === name);
			if (linked?.excel || linked?.oa_receipt) data.node = linked.node;
			if (linked?.oa_receipt) {
				data.oa_receipt = linked.oa_receipt;
				data.signed_on = linked.signed_on;
			}
			if (!data.international) {
				return inspect({
					...data,
					approval_progress: linked?.oa_status
						? linked.approval_progress
						: data.approval_progress,
					batch: data.cost_batch || data.oa_batch,
					detail: data.goods?.length
						? data.goods
						: data.cargo.map((r) => ({
								item: r.item_code || r.description,
								order: r.purchase_order,
								company: r.delivery_company,
								qty: r.qty,
								unit: r.uom,
								box: r.box,
						  })),
				});
			}
			inspecting = null;
			d = data;
			if (overview() && !d.own && !d.can_dispatch) {
				d.review = false;
				dirty = false;
				return go("ticket");
			}
			if (d.stage === "草稿" && d.own && d.write) {
				if (!d.quotes.length) d.quotes.push(freshQuote());
				return draft();
			}
			choice = d.review ? d.recommended ?? null : null;
			comment = "";
			local = "";
			dirty = false;
			dispatch = { ...d.dispatch };
			suggested = new Set(dispatch.dhl_fields);
			delete dispatch.dhl_fields;
			manualDates = new Set();
			lookup = null;
			manual = { stage: transit[transit.indexOf(d.stage) + 1], date: env.today };
			receiving = d.cargo.map((r) => {
				const remaining = d.progress[r.name].remaining,
					pending =
						r.source_company &&
						r.source_company !== r.delivery_company &&
						!r.local_line;
				return {
					remaining,
					pending,
					qty: pending ? 0 : remaining,
					places: [],
					warehouse: "",
					line: r.name,
				};
			});
			if (d.stage === "已到厂" && d.write) {
				const cache = new Map();
				await Promise.all(
					d.cargo.map(async (r, i) => {
						const s = receiving[i];
						if (!s.remaining || s.pending || r.receive_mode === "直接签收") return;
						if (!cache.has(r.delivery_company))
							cache.set(
								r.delivery_company,
								api("_desk.options", { name, line: r.name })
							);
						s.places = await cache.get(r.delivery_company);
					})
				);
			}
			go("ticket");
			if (dhlForm() && dispatch.tracking) queueDHL();
		}
		function changeStep(n) {
			if (
				n > 0 &&
				(!d.cargo.length ||
					d.cargo.some((r) => !(r.qty > 0) || Number(r.qty) > Number(r.available)))
			)
				fail(t("请先核对要寄的物料和数量", "Verifica artículos y cantidades"));
			if (n >= 2 && balance(d).some((x) => x !== 0))
				fail(t("还有未装完的货物，请先装入箱中", "Aún hay artículos sin empacar"));
			step = n;
			if (n === 1) initBox();
			go("editor");
		}

		async function save(submit = false) {
			if (submit && (!d.origin?.trim() || !d.destination?.trim() || !d.depart_on))
				fail(
					t(
						"请补齐收寄地址和计划发货日",
						"Completa el origen, el destino y la fecha prevista de salida"
					)
				);
			if (submit) {
				const bad = d.quotes.findIndex(
					(q) =>
						!q.carrier?.trim() ||
						bidCents(q, true) == null ||
						(q.days &&
							!(Number.isInteger(Number(q.days)) && q.days > 0 && q.days <= 3650))
				);
				if (bad >= 0)
					fail(
						t(
							"请核对报价、承运商、计费重量和天数：第 ",
							"Verifica tarifa, empresa, peso y días: oferta "
						) +
							(bad + 1)
					);
				if (d.quotes.length === 1 && !d.recommendation?.trim())
					fail(t("请说明为什么只有一家报价", "Justifica la oferta única"));
				if (!splitValid())
					fail(
						t(
							"请选择不同的 BU，比例合计须为 100%",
							"Elige BU distintas y asigna el 100 %"
						)
					);
			}
			const name = await saveDraft(d, declarationBase);
			const saved = await api("_desk.detail", { name });
			d.name = name;
			d.modified = saved.modified;
			if (saved.cargo) d.cargo = saved.cargo;
			if (saved.customs) {
				d.customs = saved.customs;
				d.landed = saved.landed;
				declarationBase = basis();
			}
			d.can_change_company = saved.can_change_company;
			d.export = saved.export;
			d.node = saved.node;
			d.approval_progress = saved.approval_progress;
			dirty = step === 1 && Boolean(box.pending);
			if (submit) {
				await post(".transition", { ...identity(), action: "request" });
				return open(name);
			}
			paint();
			api.toast(t("草稿已保存", "Borrador guardado") + " · " + name);
		}
		function saveDraft(doc, base) {
			const fields = [
				"plan",
				"company",
				"origin",
				"destination",
				"depart_on",
				"cargo",
				"packing",
				"quotes",
				"recommended",
				"recommendation",
				"splits",
				"remarks",
			];
			const payload = Object.fromEntries(fields.map((k) => [k, doc[k]]));
			if (doc.customs && dhlOffer(doc) && base === basis(doc)) payload.customs = doc.customs;
			return post("_request.save", { payload, ...(doc.name ? identity(doc) : {}) });
		}
		// The three Desk tabs share one renderer. Keep unfinished applications in
		// this page only, including the open PO picker and the box being packed.
		const editors = new Map();
		const editorKey = () => inbox || "ledger";
		function editorFor(key) {
			if (key !== editorKey()) return editors.get(key);
			if (returnScreen === "editor")
				return {
					d,
					dirty,
					step,
					box,
					editBox,
					declarationBase,
					recipients,
					search,
					orders,
					offset,
					listTop,
					picker: orderPicker || find("[data-orders]"),
				};
		}
		async function confirmClose(editor) {
			if (!editor?.dirty) return true;
			const choice = await api.closeDraft();
			if (choice === "discard") return true;
			if (choice !== "save") return false;
			// Only confirmed boxes belong to the manifest saved by the draft API.
			if (editor.step === 1 && editor.box.pending) {
				api.toast(
					t(
						"当前箱还未保存，请先点击「装入此箱」或「更新此箱」。",
						"La caja actual no se guardó. Pulsa Agregar caja o Actualizar caja primero."
					)
				);
				return false;
			}
			try {
				const name = await saveDraft(editor.d, editor.declarationBase);
				editor.d.name = name;
				editor.dirty = false;
				if (editor.d === d) dirty = false;
				api.toast(t("草稿已保存", "Borrador guardado") + " · " + name);
				return true;
			} catch (err) {
				api.toast(
					err?.message ||
						t(
							"草稿未保存，已保留申请页签",
							"No se guardó el borrador. La pestaña sigue abierta."
						)
				);
				return false;
			}
		}
		const tabLifecycle = {
			isDirty: ([, key = "ledger"]) => Boolean(editorFor(key)?.dirty),
			beforeClose([, key = "ledger"]) {
				const editor = editorFor(key);
				if (!editor) return true;
				if (busy) return false;
				return editor.dirty ? run(() => confirmClose(editor)) : true;
			},
			closed([, key = "ledger"]) {
				if (editors.delete(key) || key !== editorKey() || returnScreen !== "editor")
					return;
				dirty = false;
				d = null;
				orderPicker = null;
				focus = "";
				returnScreen = "list";
				if (screen === "editor") screen = "list";
				paint();
			},
		};
		function remove(i) {
			if (d.packing.some((b) => b.items.some((p) => p.index === i)))
				fail(
					t(
						"请先拆开包含此行的箱子",
						"Primero desarma las cajas que contienen esta partida"
					)
				);
			for (const b of d.packing) for (const p of b.items) if (p.index > i) p.index--;
			d.cargo.splice(i, 1);
			syncOrderCompany();
			dirty = true;
		}
		async function preview() {
			reviewEntries = receiving
				.filter((s) => s.qty > 0)
				.map(({ line, qty, warehouse }) => ({ line, qty: Number(qty), warehouse }));
			if (!reviewEntries.length)
				fail(t("请填写本次实收数量", "Indica la cantidad recibida"));
			const data = {
				...identity(),
				request_id: crypto.randomUUID(),
				entries: JSON.stringify(reviewEntries),
				note: comment,
			};
			const r = await post("_receiving.receive", { ...data, preview: 1 });
			receiptId = { ...data, draft_versions: JSON.stringify(r.draft_versions), preview: 0 };

			find("[data-preview]").innerHTML = card(
				bar(
					t(
						"确认实收 · 只生成草稿，不入账",
						"Revisión · Solamente borradores, sin contabilizar"
					)
				) +
					r.groups
						.map(
							(g) =>
								stack(g.supplier, g.receipt) +
								table(
									[
										labelItem,
										t("原草稿", "Anterior"),
										labelQty,
										t("库位", "Ubicación"),
									],
									g.items
										.map((i) =>
											row([
												esc(i.item),
												esc(i.before ?? "—"),
												esc(i.qty),
												esc(i.warehouse),
											])
										)
										.join("")
								)
						)
						.join("") +
					primary(t("确认本次收货", "Confirmar recepción"), "receive")
			);
		}
		async function act(a, id, photos) {
			const i = Number(id);
			switch (a) {
				case "declare":
					return startDeclaration();
				case "reprice":
					return priceDeclaration(0);
				case "clearDeclaration":
					delete d.customs;
					delete d.landed;
					dirty = true;
					return paint();
				case "freightBills":
					return openLogisticsPayables(id || "", (batch) =>
						wrapper.logisticsPanels.select("cost", batch)
					);
				case "expenseReview":
					return reviewExpenses();
				case "purchaseHistory":
					return purchaseHistory(rows[i]);
				case "back":
					if (find("[data-cost]") && api.safe && !api.safe()) return;
					if (screen === "settings") return go(returnScreen);
					if (screen === "editor") {
						if (!(await confirmClose(editorFor(editorKey())))) return;
					} else if (
						dirty &&
						!(await api.confirm(t("放弃未保存的修改？", "¿Descartar los cambios?")))
					)
						return;
					dirty = false;
					if (changed) await loadRows(true);
					go("list");
					window.scrollTo?.({ top: listTop, behavior: "instant" });
					return;
				case "requestScope":
					if ((id === "all" && !env.admin) || (id === "dispatch" && !env.dispatch_queue))
						return;
					requestScope = id;
					if (inbox !== "requests") return navigate({ panel: "requests" });
					query = orderFilter = modeFilter = tab = sortBy = "";
					scrollX = 0;
					return home();
				case "year": {
					const switching = currentYear !== id;
					currentYear = id;
					query = orderFilter = modeFilter = tab = sortBy = "";
					scrollX = 0;
					return home(switching);
				}
				case "clear":
					query = orderFilter = modeFilter = tab = sortBy = "";
					return home(true);
				case "search":
					if (query && currentYear === "follow") currentYear = "";
					return home();
				case "sort":
					sortBy = sortBy === id ? "-" + id : sortBy === "-" + id ? "" : id;
					return home();
				case "more":
					find("[data-register]").onscroll();
					return;
				case "unpin":
					for (const k of Object.keys(labels))
						if (pinned(k)) prefs[k] = { ...prefs[k], fixed: false };
					rememberColumns();
					scrollX = 0;
					break;
				case "resetCols":
					prefs = {};
					rememberColumns();
					scrollX = 0;
					break;
				case "flat":
					flat = !flat;
					scrollY = 0;
					expanded.clear();
					break;
				case "expand": {
					rememberList();
					const key = recordKey(rows[i]);
					if (expanded.has(key)) expanded.delete(key);
					else expanded.add(key);
					break;
				}
				case "open":
					rememberList();
					listTop = window.scrollY || 0;
					return rows[i].source ? inspect(rows[i]) : open(rows[i].name);
				case "nativeReview":
					return api.native("DLP Shipment", id);
				case "new":
					rememberList();
					listTop = window.scrollY || 0;
					return create();
				case "trend":
					return trendPanel(screen === "inspection" ? inspecting : null);
				case "arrival":
				case "timeline":
					return progressPanel(rows[i], i, a === "arrival");
				case "rates":
					return ratePanel();
				case "photos":
					return api.photos(photos ? JSON.parse(photos) : rows[i].images);
				case "editSheet":
				case "editLogistics":
				case "packSheet":
				case "packNative":
				case "editOne":
					return editRegister(a, i);
				case "split":
				case "bind":
				case "follow":
					return decide(rows[i], a);
				case "orders":
					search = "";
					offset = 0;
					return look();
				case "previewOrder":
					return previewOrder(orders[i]);
				case "reviewOrder": {
					const items = d.cargo.filter((r) => r.purchase_order === id);
					return previewOrder(
						{
							name: id,
							supplier: items[0]?.supplier,
							company: items[0]?.source_company,
							items,
						},
						true
					);
				}
				case "poPage":
					offset += 30 * i;
					return look();
				case "poSearch":
					offset = 0;
					return look();
				case "close":
					break;
				case "remove":
					remove(i);
					break;
				case "sample":
					d.cargo.push({
						delivery_company: d.company,
						description: "",
						uom: "Nos",
						qty: 1,
					});
					dirty = true;
					break;
				case "step":
					return changeStep(i);
				case "pack":
					return addBox();
				case "editBox":
					initBox(i);
					break;
				case "removeBox":
					d.packing.splice(i, 1);
					dirty = true;
					initBox();
					break;
				case "resetBox":
					initBox();
					break;
				case "checkAll":
				case "checkNone":
					box.items.forEach((p) => (p.on = a === "checkAll"));
					box.pending = dirty = true;
					break;
				case "print":
					return api.print(find(".it-print"));
				case "xlsx":
					return api.download(identity());
				case "save":
					return save();
				case "submit":
					return save(true);
				case "addQuote":
					if (d.quotes.length >= 50)
						fail(t("每票最多 50 份报价", "Máximo 50 ofertas por envío"));
					d.quotes.push({ ...freshQuote(), currency: d.quotes[d.recommended].currency });
					dirty = true;
					break;
				case "recommend":
					d.recommended = i;
					dirty = true;
					break;
				case "addSplit":
					if (d.splits.length >= Object.keys(env.unit_labels || {}).length)
						fail(t("没有更多可选 BU", "No hay más BU disponibles"));
					d.splits.push({ bu: "", pct: "" });
					dirty = true;
					break;
				case "dropSplit":
					if (d.splits.length > 1) d.splits.splice(i, 1);
					dirty = true;
					break;
				case "removeQuote":
					if (d.quotes.length <= 1) return;
					d.quotes.splice(i, 1);
					if (d.recommended === i) d.recommended = 0;
					else if (d.recommended > i) d.recommended--;
					dirty = true;
					break;
				case "proof":
				case "evidence": {
					if (!d.name) await save();
					const url = await api.upload(d.name);
					if (a === "proof") {
						d.quotes[i].attachment = url;
						dirty = true;
						return save();
					}
					const refreshed = await api("_desk.detail", { name: d.name });
					d.attachments = refreshed.attachments;
					paint();
					return;
				}
				case "book":
					return showBook(id);
				case "bookTab":
					candidates = [];
					await loadBook(id === "inactive");
					break;
				case "bookSearch":
					await loadBook(inactive);
					break;
				case "disable":
				case "restore":
				case "delete":
					await changeAddressStatus(contacts[i], a);
					break;
				case "closeBook":
					if (await leaveBook()) go(returnScreen);
					return;
				case "pick":
					if (contacts[i].disabled || !(await leaveBook())) return;
					chooseContact(focus, contacts[i]);
					return go("editor");
				case "suggest":
					candidates = await api("_contacts.suggestions", {});
					break;
				case "cancelAddress":
					address = null;
					addressDirty = false;
					break;
				case "editAddress":
				case "candidate":
				case "address":
					if (!(await leaveBook())) return;
					if (a === "editAddress") {
						const row = contacts[i];
						if (!row.can_edit) return;
						address = { ...row, company: row.company || sharedLabel };
					} else {
						address = {
							company: focus
								? d.company
								: env.companies.includes(env.default)
								? env.default
								: "",
							...(a === "candidate" ? candidates[i] : {}),
						};
					}
					return go("book");
				case "storeAddress": {
					if (!address.company)
						fail(
							t(
								"请选择可见范围：物流共用或指定公司",
								"Selecciona la visibilidad: compartida o por empresa"
							)
						);
					const { name: original, modified, ...entry } = address;
					if (entry.company === sharedLabel) {
						entry.shared = true;
						entry.company = "";
					}
					if (
						original &&
						entry.company !== contacts.find((r) => r.name === original)?.company
					) {
						const prompt = entry.shared
							? t(
									"改为共用后，各公司的物流人员都可以选择这个地址。确定修改？",
									"Todas las empresas podrán usar esta dirección. ¿Compartirla?"
							  )
							: t(
									"仅以下公司可使用此地址，确定修改？",
									"¿Limitar la dirección a esta empresa?"
							  ) +
							  " " +
							  esc(entry.company);
						if (!(await api.confirm(prompt))) return;
					}
					const name = original
						? await post("_contacts.update", { name: original, modified, entry })
						: await post("_contacts.create", { entry });
					api.toast(
						original
							? t("地址已更新", "Dirección actualizada")
							: t("地址已保存", "Dirección guardada")
					);
					addressDirty = false;
					candidates = candidates.filter((r) => r.raw !== address.raw);
					address = null;
					bookQuery = "";
					paint();
					await loadBook(false);
					const idx = contacts.findIndex((c) => c.name === name);
					if (idx !== -1 && focus) return act("pick", String(idx));
					break;
				}
				case "choose":
					choice = i;
					break;
				case "retryDHL":
					if (lookup?.done) queryDHL(lookup);
					return;
				case "saveDispatch": {
					const pending = d.stage === "待发货";
					if (!pending && !dispatch.date) fail(missingDeparture());
					const fields = suggested.size
						? { ...dispatch, dhl_fields: [...suggested] }
						: { ...dispatch };
					await post("_request.save_dispatch", { ...identity(), fields });
					api.toast(
						pending
							? t("已暂存，仍为待发货", "Guardado. Salida pendiente")
							: t("发货资料已更新", "Datos de envío actualizados")
					);
					return open(d.name);
				}
				case "transition": {
					if (id === "已到厂") {
						const index = rows.findIndex((r) => !r.source && r.name === d.name);
						if (rows[index]?.arrival_revision)
							return progressPanel(rows[index], index, true);
					}
					if (id === "approve" && choice == null)
						fail(t("请先选择一个方案", "Elige una opción"));
					const proxy = d.proxy_for?.length && ["approve", "reject"].includes(id);
					if (proxy && !comment.trim()) {
						find('[data-bind="comment"]')?.focus();
						fail(t("请填写代审批原因", "Indica el motivo de la suplencia"));
					}
					if (id === "reject" && !comment.trim())
						fail(t("请填写退回原因", "Indica el motivo"));
					const guide =
						dispatch.tracking?.trim() ||
						dispatch.bill?.trim() ||
						dispatch.containers?.trim();
					if (id === "运输中") {
						if (
							d.mode === "海运" &&
							!(dispatch.bill?.trim() || dispatch.containers?.trim())
						)
							fail(t("请填写提单号或柜号", "Indica el B/L o el contenedor"));
						if (!guide) fail(t("请填写运单号", "Indica la guía"));
						if (lookup && !lookup.done && (lookup.timer || lookup.pending)) {
							const job = lookup;
							await (job.pending || queryDHL(job));
							if (job !== lookup) return;
						}
						if (!dispatch.date) fail(missingDeparture());
					} else if (
						dirty &&
						d.can_dispatch &&
						!(await api.confirm(
							t(
								"发货资料尚未保存，放弃修改并继续？",
								"Hay cambios sin guardar. ¿Descartarlos y continuar?"
							)
						))
					)
						return;
					const confirmText =
						id === "运输中"
							? [
									t("确认这票货物已经发出？", "¿Confirmas la salida del envío?"),
									d.name,
									guide,
									dispatch.date,
									d.quotes[d.choice].currency + " " + money(dispatch.estimate),
							  ]
									.map(esc)
									.join("<br>")
							: proxy
							? [
									proxyAction(id) + " · " + d.name,
									originalReviewers(d.proxy_for),
									t(
										"将以 Administrator 身份记录本次操作及原因。",
										"Se guardarán la decisión y el motivo a nombre de Administrator."
									),
									comment.trim(),
							  ]
									.map(esc)
									.join("<br>")
							: t("确认执行：", "¿Confirmar? ") +
							  (events[id] ? t(...events[id]) : tr(id));
					const q = id === "approve" && d.quotes[choice];
					const selected = q
						? "<br>" +
						  esc(
								[q.carrier, tr(q.mode), q.currency + " " + money(q.amount)].join(
									" · "
								)
						  )
						: "";
					if (!(await api.confirm(confirmText + selected))) return;
					const options =
						id === "运输中" ? dispatch : id === "approve" ? { choice } : {};
					await post(".transition", {
						...identity(),
						action: id,
						options,
						reason: proxy ? comment.trim() : comment,
						date: id === "运输中" ? dispatch.date : manual.date,
					});
					const name = d.name;
					await open(name);
					if (
						id === "approve" &&
						d?.name === name &&
						d.approval === "已通过" &&
						d.can_request_freight
					) {
						frappe.confirm(
							t(
								"报价已通过。现在申请运费付款吗？暂不申请的费用可在「物流应付」中勾选月结。",
								"Cotización aprobada. ¿Solicitar el pago ahora? Puedes agruparlo después en Pagos de logística."
							),
							() =>
								openLogisticsPayables(
									name,
									(batch) => wrapper.logisticsPanels.select("cost", batch),
									true
								),
							null,
							t("发起付款申请", "Solicitar pago"),
							t("暂不申请", "Ahora no")
						);
					}
					return;
				}
				case "preview":
					return preview();
				case "adopt": {
					const value = await api.receipt();
					if (!value) return;
					const args = { ...identity(), receipt: value.receipt };
					const info = await post("_receiving.adopt", { ...args, preview: 1 });
					if (info.reused) return open(d.name);
					const preview = info.items
						.map((r) =>
							[r.order, r.item, r.qty, r.uom, r.warehouse].map(esc).join(" · ")
						)
						.join("<br>");
					if (
						!(await api.confirm(
							t(
								"关联此入库单，不重复入账？",
								"¿Vincular sin contabilizar de nuevo?"
							) +
								"<br>" +
								preview
						))
					)
						return;
					await post("_receiving.adopt", {
						...args,
						preview: 0,
						receipt_modified: info.receipt_modified,
					});
					return open(d.name);
				}
				case "receive": {
					const result = await post("_receiving.receive", receiptId);
					api.toast(t("已登记 ", "Registrado ") + result.documents.join(", "));
					return open(d.name);
				}
				case "match": {
					const r = d.cargo[i];
					const options = await api("_desk.options", {
						name: d.name,
						line: r.name,
						kind: "po",
					});
					if (!options.length)
						fail(
							t(
								"暂无可用的同公司、同物料、同单位订单",
								"No hay una orden local compatible"
							)
						);
					const pos = await api.pick(
						options.map((o) => o.purchase_order + " · " + o.idx)
					);
					if (pos < 0) return;
					await post("_receiving.match_order", {
						...identity(),
						line: r.name,
						purchase_order: options[pos].purchase_order,
						po_line: options[pos].po_line,
					});
					return open(d.name);
				}
				case "sign":
					await post("_receiving.sign_pending", {
						...identity(),
						line: d.cargo[i].name,
						qty: receiving[i].qty,
						note: comment,
					});
					return open(d.name);
				case "receiptDoc":
					return api.native("Purchase Receipt", id);
				case "complete": {
					const values = await api.mass(d.cargo.find((r) => r.name === id));
					if (!values) return;
					await post(".complete_cost_data", { ...identity(), line: id, ...values });
					return open(d.name);
				}
				case "cost": {
					if (d && !d.cost_batch) {
						if (
							!(await api.confirm(
								t("核对并关联本票的费用草稿？", "¿Vincular el borrador de costos?")
							))
						)
							return;
						d.cost_batch = await post("_costs.connect", {
							...identity(),
							batch: d.oa_batch || "",
						});
					}
					return open(d.name);
				}
				case "resume": {
					const n = await api.pick(env.companies);
					if (n < 0) return;
					if (
						!(await api.confirm(
							t("核对收货公司并接办此单？", "¿Crear o abrir este envío?")
						))
					)
						return;
					return open(await post(".from_oa", { batch: id, company: env.companies[n] }));
				}
				case "settings":
					go("settings");
					return;
				case "approval":
					return api.approval();
				case "configure":
					await api.configure(id);
					await loadRows(true);
					break;
				case "compare":
					return api.showPanel("compare");
			}
			paint();
		}
		async function run(fn) {
			if (busy) return;
			busy = true;
			root.setAttribute("aria-busy", "true");
			const msg = find(".it-warning");
			if (msg) msg.textContent = "";
			try {
				return await fn();
			} catch (err) {
				const alert = find(".it-warning");
				if (alert) {
					alert.textContent =
						err?.message || t("未完成操作，请核对提示", "No se completó la operación");
					alert.scrollIntoView({ block: "nearest" });
				} else api.toast(err.message);
			} finally {
				busy = false;
				root.removeAttribute("aria-busy");
				if (pendingRoute) {
					const next = pendingRoute;
					pendingRoute = null;
					await refresh(next);
				}
			}
		}
		root.addEventListener("click", (event) => {
			const b = event.target.closest("[data-act]");
			if (b && !b.closest("[data-cost]") && !editing)
				run(() => act(b.dataset.act, b.dataset.id, b.dataset.photos));
		});
		root.addEventListener("change", (event) => {
			const el = event.target;
			if (screen !== "list" || editing || busy) return;
			if (el.dataset.col || el.dataset.fix) {
				const k = el.dataset.col || el.dataset.fix;
				const field = modeFilter && labels[k][3] ? "mode" : "show";
				const choice = (prefs[k] = { ...prefs[k] });
				if (el.dataset.fix) {
					choice.fixed = el.checked;
					if (el.checked) choice[field] = true;
				} else {
					choice[field] = el.checked;
					if (!el.checked) choice.fixed = false;
				}
				rememberColumns();
				rememberList();
				if (el.dataset.fix) scrollX = 0;
				const top = find(".it-column-picker").scrollTop;
				paint();
				find(".it-columns").open = true;
				find(".it-column-picker").scrollTop = top;
				find(el.dataset.fix ? '[data-fix="' + k + '"]' : '[data-col="' + k + '"]')?.focus({
					preventScroll: true,
				});
			} else if (el.dataset.filter) {
				if (el.dataset.filter === "mode") modeFilter = el.value;
				else {
					tab = el.value;
					if (
						currentYear === "follow" &&
						!["", "pending", "transit", "review"].includes(tab)
					)
						currentYear = "";
					if (
						currentYear === "archive" &&
						["pending", "transit", "review"].includes(tab)
					)
						currentYear = "";
				}
				scrollX = 0;
				run(() => home(true));
			}
		});
		root.addEventListener("keydown", (event) => {
			if (
				editing ||
				event.key !== "Enter" ||
				event.target.type !== "search" ||
				event.target.closest("[data-cost]")
			)
				return;
			run(() =>
				act(screen === "list" ? "search" : screen === "book" ? "bookSearch" : "poSearch")
			);
		});

		root.addEventListener("input", (event) => {
			const el = event.target,
				key = el.dataset.bind;
			if (!key || el.closest("[data-cost]")) return;
			const v = el.type === "checkbox" ? el.checked : el.value;
			if (key === "query") {
				query = v;
				return;
			}
			if (key === "search") {
				search = v;
				return;
			}
			if (key === "bookQuery") {
				bookQuery = v;
				return;
			}
			if (key === "comment") comment = v;
			if (key === "recipient") {
				const entry = companyAddresses().find((r) => r.name === v);
				if (!entry) return;
				chooseContact("destination", entry);
				return paint();
			}
			if (key === "d.destination") d.destinationFor = v.trim() && d.company;
			if (key === "d.company") {
				if (!canChangeCompany() || v === d.company) return;
				for (const line of d.cargo) {
					if (line.delivery_company && line.delivery_company !== d.company) continue;
					line.delivery_company = v;
					line.project = "";
					line.department = "";
				}
				setReceiver(v);
				d.companyChosen = true;
				dirty = true;
				return paint();
			}
			if (key.startsWith("cargo.") && key.endsWith(".delivery_company")) {
				const line = d.cargo[key.split(".")[1]];
				if (line.delivery_company !== v) line.project = "";
				line.delivery_company = v;
				dirty = true;
				return paint();
			}
			if (key.startsWith("po.")) {
				const o = orders[Number(key.split(".")[1])];
				if (v) addOrder(o);
				else {
					const packed = d.packing.some((b) =>
						b.items.some((p) => d.cargo[p.index].purchase_order === o.name)
					);
					if (packed) {
						el.checked = true;
						api.toast(t("请先拆箱", "Desarma la caja primero"));
						return;
					}
					for (let j = d.cargo.length - 1; j >= 0; j--)
						if (d.cargo[j].purchase_order === o.name) remove(j);
				}
				return paint(find("[data-orders]"));
			}
			if (key !== "comment") {
				const [group, k, name] = key.split(".");
				const base = {
					d,
					customs: d?.customs,
					declared: d?.customs?.goods,
					dims: d?.customs?.boxes,
					addr: address,
					cargo: d?.cargo,
					quotes: d?.quotes,
					splits: d?.splits,
					part: box?.items,
					box,
					ship: dispatch,
					receive: receiving,
					manual,
				}[group];
				if (!base) return;
				if (name) base[k][name] = v;
				else base[k] = v;
			}
			if (screen === "editor" || key.startsWith("ship.")) dirty = true;
			if (key.startsWith("box.") || key.startsWith("part.")) box.pending = true;
			if (/^(customs|declared|dims)\./.test(key)) return priceDeclaration();
			if (/^quotes\.\d+\.(carrier|mode)$/.test(key)) {
				const area = find("[data-declaration]");
				if (area && Boolean(area.innerHTML) !== dhlOffer()) {
					area.innerHTML = declaration(true);
					if (find("[data-landed]") && !d.landed) priceDeclaration();
				}
			}
			if (key === "ship.tracking" || key === "ship.carrier") queueDHL(true);
			if (key.startsWith("ship.") && dateFields.includes(key.slice(5))) {
				suggested.delete(key.slice(5));
				manualDates.add(key.slice(5));
			}
			if (key.startsWith("quotes.") && key.endsWith(".basis")) return paint();
			if (key.startsWith("quotes.") || key.startsWith("splits.")) updateBids();
			if (key.startsWith("cargo.") && key.endsWith(".qty")) {
				const i = key.split(".")[1];
				const cell = find('[data-value="' + i + '"]');
				const left = find('[data-remaining="' + i + '"]');
				const total = find("[data-goods-total]");
				if (cell) cell.innerHTML = cargoValue(d.cargo[i]);
				if (left) left.innerHTML = afterShipment(d.cargo[i]);
				if (total) total.innerHTML = goodsTotal();
			}
			if (key.startsWith("addr.")) addressDirty = true;
			if (key === "manual.stage") paint();
			if (find("[data-preview]")) find("[data-preview]").replaceChildren();
		});
		async function changeAddressStatus(row, action) {
			const [question, done] = {
				disable: [
					t(
						"停用后，寄件时将无法选择此地址。可在「已停用」中恢复。确认停用？",
						"¿Desactivar esta dirección? Podrás reactivarla en «Inactivas»."
					),
					t("地址已停用", "Dirección desactivada"),
				],
				restore: [
					t(
						"恢复后，寄件时可再次选择此地址。确认恢复？",
						"¿Reactivar esta dirección para futuros envíos?"
					),
					t("地址已恢复", "Dirección reactivada"),
				],
				delete: [
					t(
						"确认删除这条地址？历史物流单不变。暂时不用请选「停用」。",
						"¿Eliminar esta dirección? Los envíos guardados no cambian. Si es temporal, elige «Desactivar»."
					),
					t("地址已删除", "Dirección eliminada"),
				],
			}[action];
			const scope =
				row.company ||
				t("物流共用 · 影响所有公司", "Compartida · Afecta a todas las empresas");
			const prompt = [question, scope, row.snapshot].map(esc).join("<br>");
			if (!(await api.confirm(prompt))) return;
			await post("_contacts.change_status", {
				name: row.name,
				modified: row.modified,
				action,
			});
			api.toast(done);
			await loadBook(inactive);
		}
		async function readAddresses(search = "", disabled = false) {
			const entries = await api("_contacts.book", { search, disabled: Number(disabled) });
			if (!search && !disabled) recipients = entries.filter((r) => r.company && !r.disabled);
			return entries;
		}
		async function loadBook(disabled) {
			contacts = await readAddresses(bookQuery, disabled);
			inactive = disabled;
		}
		async function showBook(target, replace) {
			if (target) bookQuery = "";
			await loadBook(target ? false : inactive);
			focus = target;
			address = null;
			candidates = [];
			go("book", replace);
		}
		async function leaveBook() {
			if (!addressDirty) return true;
			if (
				!(await api.confirm(
					t("放弃未保存的地址？", "¿Descartar la dirección sin guardar?")
				))
			)
				return false;
			addressDirty = false;
			return true;
		}
		function refresh(opts = {}) {
			if (busy) {
				pendingRoute = opts;
				return;
			}
			return run(() => navigate(opts));
		}
		async function navigate({
			panel = "ledger",
			replace,
			arrange,
			ticket,
			purchase_order,
			toList,
		}) {
			recentYears.clear();
			if (editing) {
				api.toast(t("请先保存或退出台账编辑", "Guarda o cierra la edición del registro"));
				return api.showPanel?.(inbox || "ledger", true);
			}
			const target = arrange || ticket || purchase_order;
			if (target && !(ticket && queues.has(panel))) panel = arrange ? "requests" : "ledger";
			const nextInbox = queues.has(panel) ? panel : "";
			const switching = (panel === "ledger" || nextInbox) && inbox !== nextInbox;
			if (
				(target || switching || toList || ["contacts", "settings"].includes(panel)) &&
				find("[data-cost]") &&
				api.safe &&
				!api.safe()
			)
				return;
			if (toList && screen === "editor") return;
			if (toList && (dirty || ["ticket", "inspection"].includes(screen))) return act("back");
			const previous = editorKey();
			const leaving = switching && editorFor(previous);
			const resume = switching && editors.get(panel);
			if (
				(target || switching) &&
				(addressDirty || (dirty && !leaving) || (target && resume?.dirty))
			) {
				api.toast(
					t(
						"请先保存或退出当前编辑，再打开其他单据",
						"Guarda o cierra la edición antes de abrir otro documento"
					)
				);
				return api.showPanel(screen === "book" ? "contacts" : inbox || "ledger", true);
			}
			if (target || switching || !env.rows || (screen === "list" && changed)) {
				await loadRows(false, false, {
					panel: nextInbox,
					year: nextInbox || purchase_order || api.excelLink ? "" : "follow",
					purchase_order: purchase_order || "",
				});
				if (leaving) {
					editors.set(previous, leaving);
					d = null;
					orderPicker = null;
					dirty = false;
				}
				if (resume && !target) {
					editors.delete(panel);
					({
						d,
						dirty,
						step,
						box,
						editBox,
						declarationBase,
						recipients,
						search,
						orders,
						offset,
						listTop,
					} = resume);
					screen = returnScreen = "editor";
					paint(resume.picker);
					return api.showPanel(panel, replace);
				}
				editors.delete(panel);
				screen = returnScreen = "list";
				paint();
				if (arrange) return create(arrange);
				if (ticket) return open(ticket);
			} else if (toList) {
				return home();
			}
			if (["cost", "compare"].includes(panel) && api.canOpen?.(panel))
				return api.showPanel(panel, replace);
			if (screen === "book" && panel !== "contacts" && !(await leaveBook()))
				return api.showPanel("contacts", true);
			if (panel === "contacts") {
				if (screen === "book") return api.showPanel(panel, replace);
				return showBook(returnScreen === "editor" ? "destination" : "", replace);
			}
			if (panel === "settings" && env.admin) return go("settings", replace);
			if (screen !== returnScreen) return go(returnScreen, replace);
			api.showPanel?.(inbox || "ledger", replace);
		}
		return {
			refresh,
			tabLifecycle,
			payables(row, info, content, done) {
				return progressPanel(row, 0, false, { info, content, done });
			},
			async shipmentTimeline(batch) {
				const r = await api("_desk.batch_tracking", { batch });
				if (!r?.stage) return "";
				return timeline(r) + (r.destination ? hint(r.destination) : "");
			},
			language: (value) => {
				es = value;
				paint();
			},
			current: () => ({
				screen,
				dirty: dirty || addressDirty || [...editors.values()].some((e) => e.dirty),
			}),
		};
	}
	window.InternationalDesk = ticketView;
})();
