/* maquila */
const canRequest = () =>
	frappe.session?.user === "Administrator" ||
	(frappe.user_roles || frappe.boot.user?.roles || []).some((r) =>
		["Purchase Manager", "Purchase User"].includes(r)
	);
const mq = async (method, args = {}, type = "GET") => {
	const r = await frappe.call({
		method: "deeplinkerp_branding.services.maquila_" + method,
		args,
		type,
	});
	if (r.exc || !r.message) throw new Error(method);
	return r.message;
};
async function hasAssignment(d) {
	if (d.lead === undefined) d.lead = (await mq("leads.assigned")).assigned;
	return d.lead;
}
const labels = {
	Pending: t("待审批", "Por aprobar"),
	Approved: t("已批准", "Aprobada"),
	Rejected: t("已退回", "Devuelta"),
	Ordered: t("已建单", "Con orden"),
};
const titleNew = t("新增加工采购", "Nueva solicitud");
const hourlyTitle = t("计时付款（无 ODT）", "Pago por hora sin ODT");
const hourlyButton = (d) =>
	button(
		"mq-hourly",
		d.hourlyHost ? t("继续计时付款（无 ODT）", "Continuar pago sin ODT") : hourlyTitle
	);
async function hourlyPayment(d, g) {
	const editing = d.hourlyOrigin === "edit";
	d.root.innerHTML = `<div class="mq-form">
			<div class="mq-top">
				<h3>${hourlyTitle}</h3>
				<div class="mq-path">${t(
					"发起人代收 · 直接申请付款，不建采购订单",
					"Cobra el solicitante · Pago directo sin orden de compra"
				)}</div>
				${button("mq-hourly-back", t("返回列表", "Volver a la lista"))}
			</div>${editing ? lineControls(d.form, true) : ""}</div>`;
	if (editing)
		d.root.querySelector(".mq-switch").onchange = (e) => changeRate(d, e.target.value);
	if (d.hourlyHost) return d.root.append(d.hourlyHost);
	const host = document.createElement("div");
	host.className = "dlp-operations";
	host.innerHTML = empty(t("正在读取付款申请…", "Cargando solicitud de pago…"));
	d.root.append(host);
	const path = "/assets/deeplinkerp_branding/";
	await frappe.require([
		path + "css/operations.css?v=017f79c6f039&ext=.css",
		path + "js/operations.js?v=138ca5d644aa&ext=.js",
	]);
	if (g !== d.generation) return;
	if (!window.DLPOperations) {
		host.innerHTML = empty(
			t(
				"付款申请加载失败，请重新加载页面。",
				"No se pudo cargar la solicitud. Recarga la página."
			)
		);
		return;
	}
	window.DLPOperations(host, "pay", {
		hourly: true,
		submitted(id) {
			d.hourlyHost = null;
			frappe.show_alert({
				message:
					t(
						"已提交付款申请，可在「我的申请」查看 ",
						"Pago enviado. Consulta Mis solicitudes "
					) + esc(id),
				indicator: "green",
			});
			if (d.tab === "hourly") return d.action("mq-hourly-back");
		},
	});
	d.hourlyHost = host;
}
const lang = es ? "es" : "zh";
const price = (n) =>
	Number(n).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const issueLabels = {
	hold: t("销售单暂停", "Pedido en pausa"),
	factory: t("工厂不一致", "Planta distinta"),
	product: t("产品不一致", "Producto distinto"),
	route: t("暂无已发布路线", "Sin ruta publicada"),
	link: t("销售单待核对", "Revisar pedido"),
	conflict: t("同号工单有差异", "ODT con datos distintos"),
};
function tabs(selected, own = false) {
	return (
		'<nav class="mq-tabs">' +
		Object.entries({
			requests: t("加工申请", "Solicitudes"),
			history: t("历史采购", "Historial"),
			issues: t("ODT 待核对", "Revisar ODT"),
			lots: t("委外批次", "Lotes"),
		})
			.filter(([k]) => !own || ["requests", "lots"].includes(k))
			.map(
				([k, v]) =>
					`<button type="button" data-do="mq-tab" data-source="${k}" aria-pressed="${
						selected === k
					}">${v}</button>`
			)
			.join("") +
		"</nav>"
	);
}
const tagLine = (v, small = "") =>
	`<div>${esc(v)}</div><small class="text-muted">${esc(small)}</small>`;
const captions = {
	requested: t("申请日期", "Fecha de solicitud"),
	production: t("生产 / 非生产", "Producción"),
	expense: t("采购支出类型", "Tipo de compra"),
	category: t("服务类采购分类", "Tipo de servicio"),
	beneficiary: t("服务主体", "Empresa beneficiaria"),
	region: t("执行地区", "Región de ejecución"),
	pds: t("PDS 分类", "Clasificación PDS"),
	piece_type: t("计件外包分类", "Tipo por pieza"),
	available: t("仓库是否有库存", "¿Hay existencias?"),
	delivery: t("交付日期", "Entrega"),
	payment: t("付款条件", "Condiciones de pago"),
	pay_date: t("付款日期", "Fecha de pago"),
	currency: t("币种", "Moneda"),
	budget: t("本月预算", "Presupuesto mensual"),
	used: t("本月已用", "Gasto del mes"),
	requirements: t("规格及需求说明", "Especificaciones y requisitos"),
	phone: t("联系电话", "Teléfono"),
	payee: t("收款人", "Beneficiario del pago"),
	work: t("加工物料", "Material a procesar"),
	files: t("关键凭证", "Comprobantes"),
	applicant: t("申请人", "Solicitante"),
};
const optionsByField = {
	production: { production: t("生产", "Producción"), other: t("非生产", "No producción") },
	expense: { service: t("服务类采购", "Compra de servicios") },
	category: { outsourcing: t("外包服务", "Maquila") },
	region: { MX: t("墨西哥", "México"), CN: t("中国", "China") },
	pds: { piece: t("计件外包", "Por pieza"), hour: t("计时外包", "Por hora") },
	piece_type: {
		paint: t("喷油外包", "Pintura"),
		assembly: t("组装外包", "Ensamble"),
		injection: t("注塑外包", "Inyección"),
	},
	available: { yes: t("有库存", "Sí"), no: t("没库存", "No") },
	payment: {
		cash: t("付现", "Contado"),
		transfer: t("银行转账", "Transferencia bancaria"),
		installments: t("分期付款", "Pago a plazos"),
		monthly: t("月结付款", "Pago mensual"),
	},
	currency: {
		MXN: t("比索 MXN", "Peso MXN"),
		USD: t("美元 USD", "Dólar USD"),
		CNY: t("人民币 CNY", "Yuan CNY"),
	},
};
const quantityLabel = (a) => (a.pds === "hour" ? t("工时", "Horas") : t("数量（件）", "Piezas"));
const rateLabel = (a) =>
	a.pds === "hour" ? t("时薪", "Tarifa por hora") : t("加工单价", "Precio unitario");
const proofLinks = (files) =>
	(files || [])
		.map(
			(id, i) =>
				`<a href="/api/method/deeplinkerp_branding.services.procurement_proofs.download?file_id=${encodeURIComponent(
					id
				)}" target="_blank" rel="noopener">${captions.files} ${i + 1}</a>`
		)
		.join(" · ");
function summary(info, owner) {
	if (!info?.pds) return "";
	const facts = { ...info, applicant: owner };
	return (
		'<div class="mq-facts">' +
		Object.entries(captions)
			.map(([key, label]) => {
				const value = facts[key];
				if (key === "files" || value == null || value === "") return "";
				return `<div class="mq-${key}"><small>${label}</small><div>${esc(
					optionsByField[key]?.[value] ?? value
				)}</div></div>`;
			})
			.join("") +
		"</div>" +
		proofLinks(info.files)
	);
}
const details = (lines, a = {}) =>
	table(
		[
			"ODT",
			t("产品 / 销售订单", "Producto / Pedido"),
			t("工序 / 材质", "Proceso / Material"),
			quantityLabel(a),
			rateLabel(a),
			t("金额", "Importe"),
		],
		lines.map((r) => [
			esc(r.odt),
			tagLine(r[lang], r.sales.join(", ")),
			tagLine(r.process[lang], r.work || r.process.material),
			qty(r.qty),
			price(r.rate),
			price(amount(r)),
		]),
		[3, 4, 5]
	) + distributionSummary(lines, a);
const decisionSheet = (r) =>
	'<div class="dlp-buy-track mq-decision">' +
	heading(r.company + " · " + r.supplier, money(r.amount, r.application?.currency || "MXN")) +
	tagLine(
		r.with_stock ? t("需发料", "Con envío de material") : t("仅报加工费", "Solo servicio")
	) +
	summary(r.application, r.owner) +
	details(r.lines, r.application) +
	tagLine(r.application?.pds ? "" : r.owner, r.reason || r.reviewer) +
	"</div>";
frappe.renderMaquilaReview = (root, row, show) => {
	root.innerHTML =
		decisionSheet(row) + '<div class="src-actions">' + rowActions(row, false) + "</div>";
	const review = { requests: [row], show };
	for (const b of root.querySelectorAll("button[data-do]")) {
		b.onclick = () => maquilaAction(review, b.dataset.do.slice(3), row.name);
	}
};
function rowActions(r, can) {
	const cmd = (name, label, primary = false) => button("mq-" + name, label, r.name, primary);
	if (r.can_review)
		return cmd("approve", t("通过", "Aprobar"), true) + cmd("return", t("退回", "Devolver"));
	if (r.status === "Approved" && can) return cmd("order", t("建采购草稿", "Crear OC"), true);
	const p = r.progress;
	if (!p) return esc(r.reason);
	let out = link("purchase-order", r.purchase_order);
	if (!p.docstatus) return out + " · " + draft;
	if (r.with_stock)
		return (
			out +
			" " +
			cmd("lot", t("查看批次", "Ver lotes")) +
			(frappe.model.can_create("Subcontracting Order")
				? " " + cmd("plan", t("安排委外", "Asignar lote"))
				: "")
		);
	for (const pr of p.receipts)
		out += " " + link("purchase-receipt", pr.name) + (pr.docstatus ? "" : " · " + draft);
	for (const pi of p.invoices)
		out += " " + link("purchase-invoice", pi.name) + (pi.docstatus ? "" : " · " + draft);
	if (!p.receipts.length && frappe.model.can_create("Purchase Receipt"))
		out += " " + cmd("receive", t("验收加工费", "Recibir servicio"));
	if (
		p.receipts.length === 1 &&
		p.receipts[0].docstatus &&
		!p.invoices.length &&
		frappe.model.can_create("Purchase Invoice")
	)
		out += " " + cmd("invoice", t("建应付", "Crear factura"));
	return '<div class="mq-links">' + out + "</div>";
}
function requestsList(data, canOrder) {
	return table(
		[
			t("申请 / 日期", "Solicitud / Fecha"),
			t("工厂 / 收款人", "Planta / Beneficiario"),
			t("产品 / ODT", "Producto / ODT"),
			t("金额", "Importe"),
			t("状态", "Estado"),
			t("操作 / 单据", "Acciones / Documentos"),
		],
		data.rows.map((r) => [
			button("mq-view", r.name, r.name) + tagLine("", String(r.creation).slice(0, 10)),
			tagLine(r.company, r.application?.payee || r.supplier),
			tagLine(r.lines[0][lang] + " · " + r.lines.length, tags(r.lines)),
			money(r.amount, r.application?.currency || "MXN"),
			tagLine(
				labels[r.status],
				r.with_stock ? t("需发料", "Con envío") : t("报加工费", "Solo servicio")
			),
			rowActions(r, canOrder && data.can_create),
		]),
		[3]
	);
}
const tags = (lines) => Array.from(new Set(lines.map((r) => r.odt))).join(", ");
function syncHistoryTab(tab) {
	const params = new URLSearchParams(location.search);
	const active = tab === "history";
	if (active === (params.get("view") === "history")) return;
	if (active) params.set("view", "history");
	else params.delete("view");
	history.replaceState(
		history.state,
		"",
		location.pathname + (params.size ? "?" + params : "") + (location.hash || "")
	);
}
async function showMaquila(desk, g) {
	const tab = desk.tab || "requests",
		root = desk.root;
	if (tab === "edit" || tab === "review") return openSheet(desk);
	const data = await mq(
		{ history: "catalog.history", requests: "requests.queue", issues: "catalog.choices" }[tab]
	);
	if (g !== desk.generation) return;
	desk.requests = data.rows || [];
	if (tab === "history") return showHistory(desk, data);
	root.innerHTML =
		tabs(tab, data.own_only) +
		`<div class="mq-bar"><input class="form-control input-sm" type="search" placeholder="${t(
			"ODT / 人员 / 产品",
			"ODT / Persona / Producto"
		)}"><span class="text-muted"></span>
			${hourlyButton(desk)}${
			desk.form ? button("mq-resume", t("继续加工采购", "Continuar compra")) : ""
		}${
			data.can_create === false ? "" : button("mq-new", titleNew, "", true)
		}</div><div class="mq-list"></div>`;
	const search = root.querySelector("input");
	const render = () => {
		const match = (r) =>
			JSON.stringify(r).toLowerCase().includes(search.value.trim().toLowerCase());
		let rows, html;
		if (tab === "issues") {
			rows = data.orders.filter((r) => r.issue && match(r));
			html = table(
				["ODT", t("工厂", "Planta"), t("产品", "Producto"), t("原因", "Motivo")],
				rows.map((r) => [
					esc(r.odt),
					esc(r.company),
					esc(r[lang]),
					esc(issueLabels[r.issue]),
				])
			);
		} else {
			rows = data.rows.filter(match);
			html = requestsList({ ...data, rows }, !data.own_only);
		}
		root.querySelector(".mq-bar span").textContent = rows.length + " " + t("条", "registros");
		root.querySelector(".mq-list").innerHTML = rows.length
			? html
			: empty(t("暂无记录", "Sin registros"));
	};
	search.oninput = render;
	render();
}
async function maquilaAction(d, action, key) {
	const r = d.requests?.find((o) => o.name === key);
	const tab = (k) => {
		d.tab = k;
		d.filters = {};
		d.start = 0;
		return d.show();
	};
	const post = (method, args) => mq(method, args, "POST");
	const goDoc = async (method, args) => {
		const doc = await post("orders." + method, args);
		return frappe.set_route("Form", doc.doctype, doc.name);
	};
	const decide = async (decision, reason = "") => {
		await post("requests.review", { name: key, decision, reason });
		return tab("requests");
	};
	switch (action) {
		case "hourly":
			if (d.tab === "hourly") return;
			d.hourlyOrigin = d.tab;
			d.tab = "hourly";
			return d.show();
		case "hourly-back":
			d.tab = d.hourlyOrigin === "edit" ? "requests" : d.hourlyOrigin;
			return d.show();
		case "tab":
			return tab(key);
		case "resume":
		case "edit":
			return tab("edit");
		case "new":
		case "copyVendor":
			d.form = newApplication();
			d.active = 0;
			d.catalog = null;
			return tab("edit");
		case "unlink": {
			d.form.contact.files.splice(Number(key), 1);
			return openSheet(d);
		}
		case "view":
			return frappe.msgprint({ title: esc(key), wide: true, message: decisionSheet(r) });
		case "approve":
			return frappe.confirm(
				decisionSheet(r) + t("确认批准以上明细？", "¿Aprobar estas partidas?"),
				() => decide("Approved")
			);
		case "return":
			return frappe.prompt(
				[
					{
						fieldtype: "Small Text",
						fieldname: "reason",
						label: t("退回原因", "Motivo"),
						reqd: 1,
					},
				],
				(v) => decide("Rejected", v.reason),
				t("退回申请", "Devolver solicitud")
			);
		case "order":
			if (r.with_stock)
				return stockSettings(d, r, (settings) =>
					goDoc("order", { name: key, settings: JSON.stringify(settings) })
				);
			return goDoc("order", { name: key });
		case "receive":
		case "invoice":
			return goDoc("settle", {
				purchase_order: r.purchase_order,
				receipt: action === "invoice" ? r.progress.receipts[0].name : "",
			});
		case "lot":
			d.filters = { purchase_order: r.purchase_order };
			d.tab = "lots";
			return d.show();
		case "plan":
			return autoLot(r.purchase_order);
		default:
			return sheetAction(d, action, Number(key), tab);
	}
}
async function stockSettings(d, r, save) {
	const rows = await mq("issue.models", { name: r.name });
	const missing = rows.findIndex((row) => !row.length);
	if (missing !== -1)
		return frappe.msgprint(
			esc(r.lines[missing].odt) +
				" · " +
				t(
					"未匹配到已提交的 MES 领料单和有效工序 BOM，请核对型号及路线。",
					"No hay solicitud de MES y BOM activas para este modelo y operación. Revisa la ruta."
				)
		);
	const fields = ["outside", "destination"].map((fieldname, i) => ({
		fieldname,
		fieldtype: "Link",
		options: "Warehouse",
		reqd: 1,
		label: i ? t("收货仓", "Almacén de entrada") : t("供应商仓", "Almacén de maquila"),
		get_query: () => ({ filters: { company: r.company, is_group: 0, disabled: 0 } }),
	}));
	r.lines.forEach((l, i) => {
		const options = Array.from(
			new Map(
				rows[i].map((o) => [
					o.bom,
					{
						value: o.bom,
						label: [o.label, o.article, o.bom].join(" · "),
					},
				])
			).values()
		);
		const single = options.length === 1;
		fields.push({
			fieldname: "bom_" + i,
			fieldtype: "Select",
			reqd: 1,
			label: esc([l.odt, l.process[lang], t("型号", "Modelo")].join(" · ")),
			options: single
				? options
				: [{ value: "", label: t("选择型号", "Elige el modelo") }, ...options],
			default: single ? options[0].value : "",
		});
	});
	frappe.prompt(
		fields,
		(v) =>
			save({
				outside: v.outside,
				destination: v.destination,
				boms: r.lines.map((_, i) => v["bom_" + i]),
			}),
		t("发料准备", "Preparar envío"),
		t("建采购草稿", "Crear OC")
	);
}
