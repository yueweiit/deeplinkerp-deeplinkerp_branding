/* Shared list, detail navigation and controls for purchasing pages. */
const es = (frappe.boot.lang || frappe.boot.user?.language || "").startsWith("es");
const t = (zh, mx) => (es ? mx : zh);
const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
const locale = t("zh-CN", "es-MX");
const qty = (n) => Number(n).toLocaleString(locale, { maximumFractionDigits: 6 });
const money = (n, currency) =>
	Number(n).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) +
	" " +
	esc(currency);
const go = (target, name) => "/desk/" + target + "/" + encodeURIComponent(name);
const link = (target, name, text = name) =>
	`<a href="${go(target, name)}">${esc(text)}</a>` +
	(globalThis.DeepLinkProcurementProofs?.button(
		target
			.split("-")
			.map((part) => part[0].toUpperCase() + part.slice(1))
			.join(" "),
		name
	) || "");
const button = (action, name, source = "", primary = false) =>
	`<button type="button" class="btn btn-${
		primary ? "primary" : "default"
	} btn-sm" data-do="${action}" data-source="${esc(source)}">${esc(name)}</button>`;
const draft = t("草稿", "Borrador");
const heading = (title, actions = "") =>
	`<div class="buy-track-head"><h5>${esc(
		title
	)}</h5><div class="actions">${actions}</div></div>`;
const empty = (text) => `<div class="buy-track-empty">${esc(text)}</div>`;
function table(head, rows, numeric = []) {
	const cell = (v, i, tag) =>
		`<${tag}${numeric.includes(i) ? ' class="num"' : ""}>${v}</${tag}>`;
	return `<div class="buy-track-scroll"><table><thead><tr>${head
		.map((h, i) => cell(esc(h), i, "th"))
		.join("")}</tr></thead>
			<tbody>${rows
				.map((row) => "<tr>" + row.map((v, i) => cell(v, i, "td")).join("") + "</tr>")
				.join("")}</tbody></table></div>`;
}
async function api(method, args, type = "GET") {
	const r = await frappe.call({
		method: "deeplinkerp_branding.services." + route.replaceAll("-", "_") + "." + method,
		args,
		type,
	});
	if (r.exc || !r.message) throw new Error(method);
	return r.message;
}
async function save(method, values, dialog) {
	const doc = await api(method, values, "POST");
	dialog?.hide();
	return frappe.set_route("Form", doc.doctype, doc.name);
}
class Desk {
	constructor(wrapper) {
		const page = frappe.ui.make_app_page({
			parent: wrapper,
			title: title,
			single_column: true,
		});
		this.root = document.createElement("section");
		this.root.className = "dlp-buy-track";
		page.main[0].append(this.root);
		this.filters = {};
		this.start = this.generation = 0;
		this.root.addEventListener("submit", (e) => {
			e.preventDefault();
			this.filters = Object.fromEntries(new FormData(e.target));
			this.start = 0;
			this.show();
		});
		this.root.addEventListener("change", (e) => {
			if (e.target.name === "dense") this.root.classList.toggle("dense", e.target.checked);
		});
		this.root.addEventListener("click", async (e) => {
			const b = e.target.closest("button[data-do]");
			if (!b || b.disabled) return;
			b.disabled = true;
			try {
				await this.action(b.dataset.do, b.dataset.source);
			} finally {
				b.disabled = false;
			}
		});
		page.add_inner_button(t("刷新", "Actualizar"), () => this.show());
	}
	async action(action, receipt) {
		if (subcontractActions && action.startsWith("mq-"))
			return subcontractActions.maquilaAction(this, action.slice(3), receipt);
		if (action === "back" && this.tab === "history" && !frappe.get_route()[1]) {
			return frappe.set_route("List", "Purchase Order");
		}
		if (action === "back")
			return frappe.get_route()[1] ? frappe.set_route(route) : this.show();
		if (["next", "prev", "reset"].includes(action)) {
			if (action === "reset") {
				this.filters = {};
				this.start = 0;
			} else this.start = Math.max(0, this.start + (action === "next" ? 30 : -30));
			return this.show();
		}
		return perform.call(this, action, receipt);
	}
	async show() {
		const generation = ++this.generation;
		const name = frappe.get_route()[1];

		this.root.innerHTML = empty(t("正在读取…", "Cargando…"));
		try {
			if (!name && subcontractActions && this.tab === "hourly")
				return await subcontractActions.hourlyPayment(this, generation);
			const purchasing =
				subcontractActions &&
				(subcontractActions.canRequest() ||
					(await subcontractActions.hasAssignment(this)));
			if (generation !== this.generation) return;
			if (!name && purchasing) subcontractActions.syncHistoryTab(this.tab);
			if (!name && purchasing && !this.filters.purchase_order && this.tab !== "lots") {
				return await subcontractActions.showMaquila(this, generation);
			}
			const data = name
				? await api("detail", { order: name })
				: await api("worklist", { ...this.filters, start: this.start });
			if (generation !== this.generation) return;
			this.order = data.order;
			this.data = data;
			this.root.innerHTML =
				(name
					? makeDetail(data)
					: (purchasing ? subcontractActions.tabs("lots", this.lead) : "") +
					  makeList(this, data)) +
				`<div class="buy-track-view"><details><summary class="btn btn-default btn-xs">${t(
					"表格显示",
					"Vista de tabla"
				)}</summary>
					<label><input type="checkbox" name="dense" ${
						this.root.classList.contains("dense") ? "checked" : ""
					}> ${t("紧凑行距", "Filas compactas")}</label></details></div>`;
		} catch (e) {
			if (generation === this.generation)
				this.root.innerHTML =
					empty(t("无法读取采购数据", "No se pudieron consultar los datos de compra.")) +
					button("back", t("返回列表", "Volver"));
		}
	}
}
if (frappe.pages[route]) {
	frappe.pages[route].on_page_load = (wrapper) => {
		wrapper.tracking = new Desk(wrapper);
	};
	frappe.pages[route].on_page_show = (wrapper) => {
		frappe.breadcrumbs.add({ type: "Custom", label: title, route: "/desk/" + route });
		if (!frappe.get_route()[1] && subcontractActions)
			subcontractActions.initialFilters.call(wrapper.tracking);
		return wrapper.tracking.show();
	};
}
