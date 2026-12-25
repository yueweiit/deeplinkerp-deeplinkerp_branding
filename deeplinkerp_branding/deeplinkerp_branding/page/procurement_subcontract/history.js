/* History: keep the original text alongside the attributes explicitly named in it. */
const fold = (value) =>
	String(value || "")
		.normalize("NFD")
		.replace(/[\u0300-\u036f]/g, "")
		.toUpperCase()
		.trim();
const productPatterns = [
	[/\bSUPER\s*CAPITAN\b|超级队长/, t("超级队长", "Super Capitán")],
	[/\bFANTASY\b|骑士(?!\s*2)/, t("骑士", "Fantasy")],
	[/\bTITANIO\b|骑士\s*2\.0/, t("骑士 2.0", "Titanio")],
	[/\bBLINDAJE\b|圣殿/, t("圣殿", "Blindaje")],
	[/\bWAVESHELL\b|薇武士/, t("薇武士", "Waveshell")],
	[/\bALTERNA\b|幻甲/, t("幻甲", "Alterna")],
	[/\bRAINBOW\b|亮甲/, t("亮甲", "Rainbow")],
];
const processPatterns = [
	[/\bINYECCION\b|注塑/, t("注塑", "Inyección")],
	[/\bPINT(?:AD[OA]S?|URA)\b|喷油/, t("喷油", "Pintura")],
	[/\bENSAMBL(?:E|AJE)\b|组装/, t("组装", "Ensamble")],
	[/\bEMPAQU(?:E|ETADO)\b|打包/, t("包装", "Empaque")],
	[/\bTENIDO\b|染色/, t("染色", "Teñido")],
	[/\bIMPRESION\b|打印/, t("打印", "Impresión")],
];
const unique = (values) => Array.from(new Set(values.filter(Boolean)));
const productByPrefix = {
	SP: t("超级队长", "Super Capitán"),
	FAN: t("骑士", "Fantasy"),
	TN: t("骑士 2.0", "Titanio"),
	BD: t("圣殿", "Blindaje"),
	WV: t("薇武士", "Waveshell"),
	AT: t("幻甲", "Alterna"),
	RB: t("亮甲 2.0", "Rainbow 2.0"),
};
const odtKey = (code) => code.replace(/^([A-Z]+)0+(?=\d)/, "$1");
const odtPrefix = (code) => code.replace(/\d+$/, "");
const reviewProduct = t("产品待核对", "Revisar producto");
const typed = (patterns, text) =>
	patterns.filter(([re]) => re.test(text)).map(([, label]) => label);
function historyLine(o, line) {
	const text = fold(line.description);
	const odts = line.odts || [];
	const prefixes = unique(odts.map(odtPrefix));
	const names = typed(productPatterns, text);
	const byCode = productByPrefix[prefixes[0]];
	const mismatch =
		prefixes.length > 1 ||
		names.length > 1 ||
		(prefixes.length === 1 && !byCode) ||
		(byCode &&
			names.length &&
			!names.some((name) => byCode === name || byCode === name + " 2.0"));
	const products = mismatch ? [reviewProduct] : byCode ? [byCode] : names;
	const processes = typed(processPatterns, text);
	const material = unique(text.match(/\b(?:PC|TPU|ABS|PP|PET)\b/g) || []).join("/");
	const vendor = (line.pds || o.supplier || "").trim();
	const keywords = fold(
		[
			o.name,
			o.company,
			o.supplier,
			vendor,
			line.odt,
			line.description,
			...products,
			...processes,
			material,
		].join(" ")
	);
	return { ...line, odts, vendor, products, processes, material, keywords };
}

function filterHistory(orders, f) {
	const query = fold(f.search);
	return orders.flatMap((o) => {
		if (
			(f.company && o.company !== f.company) ||
			(f.from && o.transaction_date < f.from) ||
			(f.to && o.transaction_date > f.to)
		)
			return [];
		const lines = o.lines.filter(
			(l) =>
				(!query ||
					l.keywords.includes(query) ||
					l.odts.some((code) => odtKey(code) === odtKey(query))) &&
				(!f.product || l.products.includes(f.product)) &&
				(!f.process || l.processes.includes(f.process)) &&
				(!f.vendor || fold(l.vendor) === f.vendor)
		);
		return lines.length ? [{ ...o, lines }] : [];
	});
}

const historyLabel = {
	company: t("公司", "Empresa"),
	vendor: t("加工商", "Proveedor"),
	product: t("产品", "Producto"),
	process: t("工序", "Proceso"),
	from: t("开始日期", "Desde"),
	to: t("结束日期", "Hasta"),
	detail: t("加工明细", "Detalle"),
	material: t("材质", "Material"),
	order: t("采购单", "OC"),
};
const compactText = (value) =>
	`<span class="mq-clip" title="${esc(value)}">${esc(value || "—")}</span>`;
const totalOf = (lines, field) => lines.reduce((sum, l) => sum + l[field], 0);
function odtCell(lines, index) {
	const codes = unique(lines.flatMap((l) => l.odts));
	const raw = unique(lines.map((l) => l.odt)).join(" / ");
	const summary = codes.length > 1 ? codes[0] + " +" + (codes.length - 1) : codes[0] || raw;
	const tooltip = codes.length > 1 ? codes.join(", ") : raw;
	return `<button type="button" class="mq-clip mq-open mq-odt" data-line="${index}" title="${esc(
		tooltip || historyLabel.detail
	)}">${esc(summary || t("详情", "Ver"))}</button>`;
}
const rateText = (n) =>
	Number(n).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 6 });
function historyList(groups, canCreate) {
	const labels = historyLabel;
	const currencies = unique(groups.map((o) => o.currency));
	const unit = currencies.length === 1 ? " · " + currencies[0] : "";
	const rows = groups.map((o, index) => {
		const joins = (key) => unique(o.lines.flatMap((l) => l[key])).join(" / ");
		const first = o.lines[0];
		const single = o.lines.length === 1;
		const detail = single ? first.description : o.lines.length + t(" 行明细", " partidas");
		const vendor = o.lines.every((l) => fold(l.vendor) === fold(first.vendor)) && first.vendor;
		const use = canCreate && vendor ? button("mq-copyVendor", t("沿用", "Usar"), vendor) : "";
		const mixed = unique(o.lines.flatMap((l) => l.odts.map(odtPrefix))).length > 1;
		const product =
			mixed || o.lines.some((l) => l.products.includes(reviewProduct))
				? `<span class="mq-review mq-clip" title="${reviewProduct}">${reviewProduct}</span>`
				: compactText(joins("products"));
		const more = `<button type="button" class="mq-clip mq-open" data-line="${index}" title="${esc(
			detail
		)}">${esc(detail || t("详情", "Ver"))}</button>`;
		const suffix = unit ? "" : " " + o.currency;
		const order =
			`<button type="button" class="mq-open mq-order" data-order="${esc(o.name)}">${esc(
				o.name
			)}</button>` +
			(globalThis.DeepLinkProcurementProofs?.button("Purchase Order", o.name) || "");
		return [
			esc(o.transaction_date),
			order,
			compactText(o.company),
			compactText(joins("vendor")),
			odtCell(o.lines, index),
			product,
			compactText(joins("processes")),
			compactText(joins("material")),
			qty(totalOf(o.lines, "qty")) + (first.hourly ? " h" : ""),
			single ? compactText(rateText(first.rate) + suffix) : "—",
			compactText(price(totalOf(o.lines, "amount")) + suffix),
			more,
			use,
		];
	});
	return table(
		[
			t("日期", "Fecha"),
			labels.order,
			labels.company,
			labels.vendor,
			"ODT",
			labels.product,
			labels.process,
			labels.material,
			t("数量", "Cant."),
			t("单价", "Precio"),
			t("金额", "Total") + unit,
			t("加工物料", "Pieza"),
			"",
		],
		rows,
		[8, 9, 10]
	);
}

function showHistoryDetail(o) {
	const { vendor, product, process, material } = historyLabel;
	const columns = [
		vendor,
		"ODT",
		product,
		process,
		material,
		t("加工物料", "Pieza"),
		t("数量", "Cant."),
		t("单价", "Precio"),
		t("金额", "Total"),
	];
	const rows = o.lines.map((l) => [
		esc(l.vendor),
		`<span title="${esc(l.odt)}">${esc(l.odts.join(", ") || l.odt || "—")}</span>`,
		esc(l.products.join(" / ") || "—"),
		esc(l.processes.join(" / ") || "—"),
		esc(l.material || "—"),
		esc(l.description),
		qty(l.qty) + (l.hourly ? " h" : ""),
		rateText(l.rate),
		price(l.amount),
	]);
	const facts = [
		o.transaction_date,
		o.company,
		o.docstatus ? t("已提交", "Enviada") : draft,
	].join(" · ");
	const total =
		t("加工费合计", "Total de maquila") +
		" · " +
		money(totalOf(o.lines, "amount"), o.currency);
	const dialog = new frappe.ui.Dialog({
		title: esc(o.name),
		size: "extra-large",
		fields: [
			{
				fieldtype: "HTML",
				fieldname: "detail",
				options: `<div class="dlp-buy-track dense mq-original">${heading(
					facts,
					total
				)}${table(columns, rows, [6, 7, 8])}</div>`,
			},
		],
		primary_action_label:
			!o.docstatus && frappe.model.can_write("Purchase Order")
				? t("编辑原单", "Editar orden")
				: t("查看原单", "Ver orden"),
		primary_action() {
			dialog.hide();
			return globalThis.DeepLinkERPPurchaseWorkflow.openOrderEditor(o.name);
		},
	});
	dialog.show();
}

function historyControls(orders) {
	const lines = orders.flatMap((o) => o.lines);
	function select(key, values) {
		const options = unique(values)
			.sort((a, b) => a.localeCompare(b, locale))
			.map((x) => `<option value="${esc(x)}">${esc(x)}</option>`)
			.join("");
		const label = historyLabel[key];
		return `<select name="${key}" class="form-control input-sm" aria-label="${label}">
				<option value="">${label}</option>${options}</select>`;
	}
	const dates = ["from", "to"]
		.map(
			(key) => `<input type="date" name="${key}" class="form-control input-sm"
			aria-label="${historyLabel[key]}" title="${historyLabel[key]}">`
		)
		.join("");
	const hint = t("单号 / ODT / 加工明细", "OC / ODT / Detalle");
	return `<div class="mq-bar mq-filters">
			<select class="form-control input-sm" name="group" aria-label="${t("显示方式", "Vista")}">
				<option value="lines">${historyLabel.detail}</option><option value="orders">${t(
		"按采购单",
		"Por OC"
	)}</option>
			</select>
			<input class="form-control input-sm" name="search" type="search" placeholder="${hint}" aria-label="${hint}">
			${select(
				"company",
				orders.map((o) => o.company)
			)}
			${select(
				"vendor",
				lines.map((l) => fold(l.vendor))
			)}
			${select(
				"product",
				lines.flatMap((l) => l.products)
			)}
			${select(
				"process",
				lines.flatMap((l) => l.processes)
			)}
			${dates}
			<button class="btn btn-default btn-sm" type="button" data-clear>${t("清空", "Limpiar")}</button>
		</div>`;
}

function showHistory(desk, data) {
	const root = desk.root;
	const canCreate = frappe.model.can_create("Purchase Order");
	const orders = data.map((o) => ({ ...o, lines: o.lines.map((l) => historyLine(o, l)) }));
	root.innerHTML =
		tabs("history") +
		historyControls(orders) +
		`<div class="mq-bar mq-totals"><span class="text-muted" aria-live="polite"></span>
				${desk.form ? button("mq-resume", t("继续填写", "Continuar")) : ""}
				${
					canCreate ? button("mq-new", titleNew, "", true) : ""
				}</div><div class="mq-list mq-history"></div>`;
	const controls = root.querySelector(".mq-filters");
	const list = root.querySelector(".mq-history");
	const count = root.querySelector(".mq-totals span");
	const fields = Array.from(controls.querySelectorAll("[name]"));
	let groups;
	function render() {
		const filters = Object.fromEntries(fields.map((el) => [el.name, el.value]));
		const matches = filterHistory(orders, filters);
		const lineCount = matches.reduce((sum, o) => sum + o.lines.length, 0);
		list.classList.toggle(
			"mq-no-material",
			!matches.some((o) => o.lines.some((l) => l.material))
		);
		groups =
			filters.group === "orders"
				? matches
				: matches.flatMap((o) => o.lines.map((line) => ({ ...o, lines: [line] })));
		count.textContent =
			matches.length +
			t(" 张采购单", " OC") +
			" · " +
			lineCount +
			t(" 行明细", lineCount === 1 ? " partida" : " partidas");
		list.innerHTML = groups.length
			? historyList(groups, canCreate)
			: empty(t("未找到匹配的委外记录", "Sin coincidencias"));
	}
	list.onclick = (e) => {
		const item = e.target.closest("button[data-order], button[data-line]");
		if (!item) return;
		const { order, line } = item.dataset;
		showHistoryDetail(order ? orders.find((o) => o.name === order) : groups[line]);
	};
	for (const field of fields) {
		if (field.type === "search") field.oninput = render;
		else field.onchange = render;
	}
	controls.querySelector("[data-clear]").onclick = () => {
		for (const el of fields) if (el.name !== "group") el.value = "";
		render();
	};
	render();
}
