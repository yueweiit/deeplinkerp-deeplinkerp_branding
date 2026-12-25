/* global frappe, $, __ */
frappe.pages["mes-bom-register"].on_page_load = function (wrapper) {
	const es = /^es/i.test(frappe.boot.lang || frappe.lang || "");
	const t = (zh, mx) => (es ? mx : zh);
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: t("物料清单", "Lista de materiales"),
		single_column: true,
	});
	const root = $('<div class="product-bom-desk">').appendTo(page.main);
	const state = { query: "", skuQuery: "", skuRoute: "", view: "list", route: "", step: null };
	let data,
		request = 0;
	const opNames = {
		"注塑 TPU": "Inyección de TPU",
		"注塑 ABS 部件前盖": "Inyección de tapa delantera de ABS",
		"注塑 ABS 部件后盖": "Inyección de tapa trasera de ABS",
		"注塑 ABS 部件夹子-上盖": "Inyección de tapa superior del clip de ABS",
		"注塑 ABS 部件夹子-下盖": "Inyección de tapa inferior del clip de ABS",
		"注塑 ABS 部件夹子-扣子": "Inyección de broche del clip de ABS",
		"注塑 ABS 部件夹子-支架": "Inyección de soporte del clip de ABS",
		"注塑共用 ABS 支架": "Inyección de soporte común de ABS",
		"注塑 PC 垫圈": "Inyección de aro de PC",
		注塑TPU垫圈: "Inyección de aro de TPU",
		注塑PP垫圈: "Inyección de aro de PP",
		"注塑 PC 部件（每套 2 件）": "Inyección de piezas de PC (2 por juego)",
		"PC 片打印（每套打印 1 件）": "Impresión de lámina de PC (1 por juego)",
		"组装和打包（透明 PC、打印 PC 各 1 件）":
			"Ensamble y empaque (1 pieza de PC transparente y 1 impresa)",
	};
	const unit = (v) =>
		({ pieza: t("件", "pza"), hoja: t("张", "hoja"), rollo: t("卷", "rollo") }[v] || v || "—");
	const name = (p) => (es ? p.es || p.zh : p.zh || p.es) || p.product;
	const opName = (s) => (es ? s.es || opNames[s.zh] || __(s.zh) : s.zh);
	const norm = (v) =>
		String(v || "")
			.normalize("NFD")
			.replace(/[\u0300-\u036f]/g, "")
			.toLowerCase()
			.trim();
	const match = (q, fields) => !q || fields.some((v) => norm(v).includes(norm(q)));
	const el = (tag, text, cls) =>
		$(document.createElement(tag))
			.text(text ?? "")
			.addClass(cls || "");
	const bar = (parent) => el("div", "", "pb-bar").appendTo(parent);
	const btn = (label, run, cls = "btn btn-default btn-sm") =>
		el("button", label, cls).attr("type", "button").on("click", run);
	const select = (parent, label, options, value, run) => {
		const field = el("label", "", "pb-field").appendTo(parent);
		el("span", label, "text-muted").appendTo(field);
		const input = el("select", "", "form-control input-sm").appendTo(field);
		options.forEach(([id, text]) => el("option", text).val(id).appendTo(input));
		return input.val(value).on("change", () => run(input.val()));
	};
	function search(parent, key, label, draw) {
		const input = $('<input type="search" class="form-control input-sm pb-search">')
			.attr({ "aria-label": label, placeholder: label })
			.val(state[key])
			.appendTo(parent);
		input.on("input", () => {
			state[key] = input.val();
			draw();
		});
	}
	function table(parent, headers, rows, empty, numeric = [], openRow) {
		const tbl = el("table", "", "table table-hover").appendTo(
			el("div", "", "pb-table").appendTo(parent)
		);
		const head = el("tr").appendTo(el("thead").appendTo(tbl));
		headers.forEach((h, i) =>
			el("th", h)
				.attr("scope", "col")
				.toggleClass("text-right", numeric.includes(i))
				.appendTo(head)
		);
		const body = el("tbody").appendTo(tbl);
		rows.forEach((cells, index) => {
			const row = el("tr").appendTo(body);
			if (openRow)
				row.addClass("pb-open").on("click", (e) => {
					if (!$(e.target).closest("button").length) openRow(index);
				});
			cells.forEach((v, i) =>
				el("td")
					.toggleClass("text-right", numeric.includes(i))
					.appendTo(row)
					.append(v?.jquery ? v : document.createTextNode(v ?? "—"))
			);
		});
		if (!rows.length)
			el("td", empty, "text-muted pb-empty")
				.attr("colspan", headers.length)
				.appendTo(el("tr").appendTo(body));
	}
	function routeLabel(r) {
		if (!es) return r.name || r.code;
		const translated = r.name && __(r.name);
		if (translated && translated !== r.name) return translated;
		const bilingual = (r.name || "").match(/(?:Ruta |RAINBOW )[^\u3400-\u9fff]+/i);
		if (bilingual) return bilingual[0].trim();
		const suffix = r.code.replace(/-V\d+$/, "");
		for (const [key, label] of [
			["TWO-IN-ONE", "Dos en uno"],
			["DYED-PRINT", "TPU teñido con impresión"],
			["CLEAR-STANDARD", "Transparente · estándar"],
			["DYED-STANDARD", "Teñido · estándar"],
			["NBB4030-PRINT", "TPU transparente con impresión"],
			["NBC4030-PRINT", "TPU transparente con impresión"],
			["ALTERNA", "Impresión en PC"],
			["DYE-NO-UV", "Teñido sin impresión UV"],
			["DYE-UV", "Teñido con impresión UV"],
			["PCX2", "Impresión en PC × 2"],
			["PRINT", "Impresión"],
			["STANDARD", "Estándar"],
		])
			if (suffix.endsWith("-" + key)) return label;
		return r.name || r.code;
	}
	function catalog() {
		state.view = "list";
		root.empty();
		el("h3", t("产品列表", "Productos")).appendTo(root);
		const tools = bar(root),
			results = el("div").appendTo(root);
		function draw() {
			const list = data.products.filter((p) => match(state.query, [p.product, p.zh, p.es]));
			results.empty();
			table(
				results,
				[
					t("产品名称", "Producto"),
					t("产品编码", "Código de producto"),
					t("已发布 BOM", "Listas publicadas"),
					t("工艺路线", "Rutas"),
				],
				list.map((p) => [
					btn(name(p), () => load(p.product), "pb-link"),
					p.product,
					p.bills,
					p.routes,
				]),
				t("没有匹配的产品", "No se encontraron productos"),
				[2, 3],
				(i) => load(list[i].product)
			);
			el("small", t("产品数：", "Productos: ") + list.length, "text-muted").appendTo(
				results
			);
		}
		search(
			tools,
			"query",
			t("搜索产品名称或编码", "Buscar nombre o código de producto"),
			draw
		);
		draw();
	}
	function detail() {
		root.empty();
		btn(t("‹ 产品列表", "‹ Productos"), () => load(), "pb-link pb-back").appendTo(root);
		const title = bar(root);
		el("h3", name(data.product)).appendTo(title);
		el("span", data.product.product, "text-muted").appendTo(title);
		const skuView = state.view === "skus",
			skuLabel = t("适用 SKU", "SKU aplicables") + " (" + data.members.length + ")";
		btn(
			skuView ? t("返回用料与工艺", "Volver a materiales y ruta") : skuLabel,
			() => {
				state.view = skuView ? "detail" : "skus";
				state.skuRoute = state.skuQuery = "";
				detail();
				if (!skuView) root.find("input[type=search]").trigger("focus");
			},
			"btn btn-default btn-sm pb-action"
		).appendTo(title);
		const strip = bar(root).addClass("pb-bom");
		const choices = data.bills.map((b) => [
			b.id,
			[b.spec, b.route && routeLabel({ name: b.route_name, code: b.route }), b.version]
				.filter(Boolean)
				.join(" · "),
		]);
		const counts = new Map();
		for (const [, label] of choices) counts.set(label, (counts.get(label) || 0) + 1);
		choices.forEach((pair, i) => {
			if (counts.get(pair[1]) > 1) pair[1] += " · " + data.bills[i].code;
		});
		if (choices.length > 1)
			select(strip, "BOM", choices, data.bill, (b) =>
				load(data.product.product, b, "", "", state.view)
			);
		else el("strong", choices[0][1]).appendTo(strip);
		el(
			"small",
			data.bills.find((b) => b.id === data.bill).code +
				" · " +
				t("MES 已发布", "Publicada en MES"),
			"text-muted"
		).appendTo(strip);
		if (skuView) skuList();
		else routePanel();
	}
	function skuList() {
		el("h4", t("适用 SKU", "SKU aplicables")).appendTo(root);
		const tools = bar(root),
			results = el("div").appendTo(root);
		const labels = new Map(data.route_options.map((r) => [r.code, routeLabel(r)]));
		function draw() {
			const rows = data.members.filter(
				(m) =>
					(!state.skuRoute || m.routes.includes(state.skuRoute)) &&
					match(state.skuQuery, [m.code, m.model, m.color, m.color_es])
			);
			results.empty();
			table(
				results,
				[
					"SKU",
					t("手机型号", "Modelo de teléfono"),
					t("颜色", "Color"),
					t("工艺路线", "Rutas"),
				],
				rows.map((m) => [
					btn(
						m.code,
						() =>
							load(
								data.product.product,
								data.bill,
								m.code,
								state.skuRoute || state.route
							),
						"pb-link"
					),
					m.model || "—",
					(es ? m.color_es || m.color : m.color || m.color_es) || "—",
					m.routes.map((r) => labels.get(r)).join(" / "),
				]),
				t("没有匹配的 SKU", "No se encontraron SKU")
			);
		}
		search(tools, "skuQuery", t("搜索 SKU、型号或颜色", "Buscar SKU, modelo o color"), draw);
		if (labels.size > 1)
			select(
				tools,
				t("工艺路线", "Ruta"),
				[["", t("全部路线", "Todas las rutas")], ...labels],
				state.skuRoute,
				(r) => {
					state.skuRoute = r;
					draw();
				}
			);
		draw();
	}
	function routePanel() {
		const r = data.routes.find((x) => x.code === state.route);
		if (data.article) {
			const line = bar(root);
			el("strong", "SKU · " + data.article).appendTo(line);
			btn(
				t("取消限定", "Quitar selección"),
				() => load(data.product.product, data.bill, "", state.route),
				"pb-link"
			).appendTo(line);
		}
		const routes = bar(root);
		el("h4", t("工艺路线", "Ruta de fabricación")).appendTo(routes);
		for (const opt of data.routes) {
			if (data.routes.length === 1)
				el("span", routeLabel(opt), "text-muted").attr("title", opt.code).appendTo(routes);
			else
				btn(routeLabel(opt), () => {
					state.route = opt.code;
					state.step = null;
					detail();
				})
					.attr({
						title: opt.code,
						"aria-pressed": String(opt.code === state.route),
					})
					.appendTo(routes);
		}
		const ops = bar(root).attr({
			role: "group",
			"aria-label": t("按工序筛选物料", "Filtrar materiales por operación"),
		});
		const results = el("section").attr("aria-live", "polite").appendTo(root);
		const buttons = new Map();
		const add = (id, label) =>
			buttons.set(
				id,
				btn(label, () => {
					state.step = id;
					draw();
				})
					.attr("aria-pressed", String(id === state.step))
					.appendTo(ops)
			);
		add(null, t("全部工序", "Todas las operaciones"));
		r.steps.forEach((s, i) => add(s.id, String(i + 1).padStart(2, "0") + "  " + opName(s)));
		const unassigned = t("未标注工序", "Sin operación asignada");
		if (r.rows.some((row) => !row.step)) add("", unassigned);
		function draw() {
			buttons.forEach((button, id) =>
				button.attr("aria-pressed", String(id === state.step))
			);
			const rows = r.rows.filter((row) => state.step === null || row.step === state.step);
			const names = new Map(r.steps.map((s) => [s.id, opName(s)]));
			const bases = new Set(rows.map((row) => row.base_qty + " " + unit(row.base_unit)));
			results.empty();
			const heading = bar(results);
			el(
				"h4",
				t("物料清单", "Lista de materiales") +
					(state.step === null ? "" : " · " + (names.get(state.step) || unassigned))
			).appendTo(heading);
			if (bases.size === 1)
				el(
					"small",
					t("生产基数：", "Producción base: ") + [...bases][0],
					"text-muted"
				).appendTo(heading);
			const cols = [
				t("物料编码", "Código de material"),
				t("物料名称", "Material"),
				t("用量", "Cantidad"),
				t("单位", "Unidad"),
			];
			if (bases.size > 1) cols.push(t("生产基数", "Producción base"));
			cols.push(t("工序", "Operación"));
			table(
				results,
				cols,
				rows.map((row) => [
					row.code,
					row.name || "—",
					row.low === row.high ? row.low : row.low + "–" + row.high,
					unit(row.unit),
					...(bases.size > 1 ? [row.base_qty + " " + unit(row.base_unit)] : []),
					names.get(row.step) || unassigned,
				]),
				t("没有已记录的用料", "No hay materiales registrados"),
				[2]
			);
			if (r.unknown)
				el(
					"small",
					t(
						"有 SKU 的用料尚未确认，未计入用量。",
						"Hay SKU con materiales sin confirmar; no se incluyen en las cantidades."
					),
					"text-muted"
				).appendTo(results);
		}
		draw();
	}
	async function load(product = "", bill = "", article = "", route = "", view = "detail") {
		const token = ++request;
		root.empty().text(t("正在加载…", "Cargando…"));
		try {
			const reply = await frappe.call({
				type: "GET",
				method: "deeplinkerp_branding.services.mes_bom_register.browse",
				args: { product, bill, article },
			});
			if (token !== request) return;
			data = reply.message;
			if (data.native_list && !product) return frappe.set_route("List", "BOM");
			if (data.native_list || data.unavailable || data.pending_refresh) {
				root.text(
					data.pending_refresh
						? t("正在等待更新 MES 清单。", "Pendiente de actualización desde MES.")
						: t("当前无法查看该清单。", "Esta lista no está disponible.")
				);
				if (product)
					btn(t("返回产品列表", "Volver a productos"), () => load()).appendTo(root);
				return;
			}
			if (!product) return catalog();
			Object.assign(state, {
				view,
				route: data.routes.some((r) => r.code === route) ? route : data.routes[0].code,
				step: null,
				skuQuery: "",
				skuRoute: "",
			});
			detail();
		} catch {
			if (token !== request) return;
			root.text(t("未能加载物料清单。 ", "No se pudo cargar la lista de materiales. "));
			btn(t("重试", "Reintentar"), () => load(product, bill, article, route, view)).appendTo(
				root
			);
		}
	}
	wrapper.open_product_bom = (product) => load(product || "");
	if (frappe.session.user === "Administrator")
		page.add_menu_item(t("从 MES 更新清单", "Actualizar listas desde MES"), async () => {
			await frappe.call({
				method: "deeplinkerp_branding.services.mes_bom_batch.refresh",
				freeze: true,
			});
			await load(state.view === "list" ? "" : data?.product?.product);
		});
};

frappe.pages["mes-bom-register"].on_page_show = function (wrapper) {
	const product = frappe.route_options?.bom_product;
	if (product) delete frappe.route_options.bom_product;
	wrapper.open_product_bom(product);
};
