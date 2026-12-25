(function (root) {
	"use strict";
	const t = (text, args = []) =>
		String((root.__ || ((value) => value))(text)).replace(
			/\{(\d+)\}/g,
			(_, i) => args[i] ?? ""
		);
	const esc = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
		);
	const finite = (value) =>
		value !== null &&
		value !== "" &&
		typeof value !== "boolean" &&
		Number.isFinite(Number(value));
	const money = (value) =>
		finite(value)
			? Number(value).toLocaleString(undefined, {
					minimumFractionDigits: 2,
					maximumFractionDigits: 2,
			  })
			: "—";
	const quantity = (value) =>
		finite(value)
			? Number(value).toLocaleString(undefined, { maximumFractionDigits: 3 })
			: "—";
	const EPSILON = 1e-9;
	const METHOD = "deeplinkerp_branding.services.purchase_material_lines.get_material_lines";
	const SERVED = {
		"Purchase Order": "order",
		"Purchase Receipt": "receipt",
		"Purchase Invoice": "invoice",
	};
	const HEAD = [
		["item_code", "物料编码", "text"],
		["item_name", "物料名称", "text"],
		["qty", "", "qty"],
		["uom", "单位", "text"],
	];
	const MONEY = [
		["rate", "单价", "money"],
		["amount", "金额", "money"],
	];
	// Same material columns everywhere; each list's own progress sits right after the quantity so it stays in view.
	const KINDS = {
		order: {
			qty: "订购数量",
			label: "采购物料",
			progress: [
				["received_qty", "已入库", "qty"],
				["pending_qty", "待入库", "pending"],
			],
			refs: [["warehouse", "仓库", "text"]],
		},
		receipt: {
			qty: "本次入库",
			label: "入库物料",
			progress: [
				["order_pending", "订单待入库", "pending"],
				["payable_pending", "应付", "payable"],
			],
			refs: [
				["purchase_order", "来源订单", "order"],
				["order_qty", "订单数量", "qty"],
				["order_received", "累计入库", "qty"],
				["warehouse", "仓库", "text"],
			],
		},
		invoice: {
			qty: "应付数量",
			label: "应付物料",
			progress: [
				["receipt_qty", "入库数量", "qty"],
				["qty_gap", "与入库差异", "gap"],
			],
			refs: [
				["purchase_order", "来源订单", "order"],
				["purchase_receipt", "来源入库", "receipt"],
			],
		},
	};
	const chip = (tone, label, title = "") =>
		`<span class="dlp-chip dlp-tone-${tone}"${title ? ` title="${esc(title)}"` : ""}>${esc(
			label
		)}</span>`;
	const link = (route, name) =>
		name ? `<a href="/desk/${route}/${encodeURIComponent(name)}">${esc(name)}</a>` : "—";

	function orderLines(progress, submitted) {
		const fields = new Set(progress?.item_fields || []);
		return (progress?.items || [])
			.filter((item) => item && (!fields.has("name") || item.name))
			.map((item) => {
				const line = { ...item };
				if (submitted && finite(item.qty) && finite(item.received_qty))
					line.pending_qty = Math.max(Number(item.qty) - Number(item.received_qty), 0);
				return line;
			});
	}

	function columns(kind, lines) {
		const spec = KINDS[kind];
		// Invoice lines without a receipt carry no gap; keep the column so 未关联入库 is still said per line.
		const present = (key) =>
			(kind === "invoice" && key === "qty_gap") ||
			lines.some((line) => Object.hasOwn(line, key));
		return [...HEAD, ...spec.progress, ...MONEY, ...spec.refs]
			.filter(([key]) => present(key))
			.map(([key, label, type]) => [key, key === "qty" ? spec.qty : label, type]);
	}

	function value(type, key, line) {
		const raw = line[key];
		if (type === "qty") return quantity(raw);
		if (type === "money") return money(raw);
		if (type === "order") return link("purchase-order", raw);
		if (type === "receipt") return link("purchase-receipt", raw);
		if (type === "pending")
			return !finite(raw)
				? "—"
				: Number(raw) > EPSILON
				? chip("warning", quantity(raw))
				: chip("success", t("已入齐"));
		if (type === "payable")
			return !finite(raw)
				? "—"
				: Number(raw) > EPSILON
				? chip("warning", t("待应付 {0}", [money(raw)]))
				: chip("success", t("已应付"));
		if (type === "gap")
			return !finite(raw)
				? chip("muted", t("未关联入库"))
				: Math.abs(Number(raw)) > EPSILON
				? chip(
						"danger",
						`${Number(raw) > 0 ? "+" : ""}${quantity(raw)}`,
						t("应付数量与入库数量不一致")
				  )
				: chip("success", t("一致"));
		return esc(raw ?? "—");
	}

	function table(kind, lines, engine = root.DeepLinkERPCompactList) {
		if (!lines?.length) return `<span class="text-muted">${esc(t("暂无可读物料明细"))}</span>`;
		const cols = columns(kind, lines),
			types = new Map(cols.map(([key, , type]) => [key, type]));
		const numeric = (key) => ["qty", "money"].includes(types.get(key));
		return engine.detailTable({
			columns: cols.map(([key, label]) => [key, label]),
			items: lines,
			escape: esc,
			translate: t,
			wrapperClass: "dlp-purchase-detail-scroll",
			tableClass: "dlp-purchase-detail-table dlp-material-table",
			columnClass: (key) => (numeric(key) ? "dlp-po-number" : ""),
			format: (key, line) => value(types.get(key), key, line),
		});
	}

	function status(kind, lines) {
		if (kind === "order") {
			const pending = lines.filter(
				(line) => finite(line.pending_qty) && line.pending_qty > EPSILON
			).length;
			if (!lines.some((line) => finite(line.pending_qty))) return "";
			return pending
				? chip("warning", t("待入库 {0} 项", [pending]))
				: chip("success", t("已入齐"));
		}
		if (kind === "receipt") {
			if (!lines.some((line) => finite(line.order_pending))) return "";
			const pending = lines.filter((line) => line.order_pending > EPSILON).length;
			return pending
				? chip("warning", t("订单还差 {0} 项", [pending]), t("来源订单仍有未入库数量"))
				: chip("success", t("订单已入齐"));
		}
		const linked = lines.filter((line) => finite(line.qty_gap));
		if (!linked.length) return chip("muted", t("未关联入库"));
		const gaps = linked.filter((line) => Math.abs(line.qty_gap) > EPSILON).length;
		return gaps
			? chip("danger", t("与入库不符 {0} 项", [gaps]))
			: linked.length < lines.length
			? chip("muted", t("部分关联入库"))
			: chip("success", t("与入库一致"));
	}

	function names(lines) {
		const values = [
			...new Set(lines.map((line) => line.item_name || line.item_code).filter(Boolean)),
		];
		if (!values.length) return "";
		const text =
			values.length > 2
				? t("{0} 等 {1} 项", [values.slice(0, 2).join(" · "), values.length])
				: values.join(" · ");
		return `<span class="dlp-material-names" title="${esc(values.join(" · "))}">${esc(
			text
		)}</span>`;
	}

	function arrow(key, expanded, label) {
		return `<button type="button" class="dlp-purchase-expand" data-name="${esc(
			key
		)}" aria-expanded="${Boolean(expanded)}" aria-label="${esc(
			t(expanded ? "收起{0}" : "展开{0}", [t(label)])
		)}">${expanded ? "▾" : "▸"}</button>`;
	}

	// One cell shape for all procurement lists: toggle, item names, then the list's own progress chip.
	function summary(kind, entry, { key, expanded = false, expandable = true, content } = {}) {
		const toggle = expandable ? arrow(key, expanded, KINDS[kind].label) : "";
		if (entry === undefined)
			return `<span class="dlp-material-summary">${toggle}<span class="text-muted">${esc(
				t("读取中…")
			)}</span></span>`;
		if (!entry || entry.error || entry.restricted)
			return `<span class="dlp-material-summary">${toggle}<span class="text-muted">—</span></span>`;
		const text = content ?? names(entry.lines);
		return `<span class="dlp-material-summary">${toggle}${
			text || '<span class="text-muted">—</span>'
		}${status(kind, entry.lines)}</span>`;
	}

	function store(doctype) {
		const cache = new Map(),
			pending = new Map();
		const current = (row) => {
			const inline = doctype === "Purchase Receipt" && row.receipt_materials;
			if (inline && inline.modified === row.modified) return inline;
			const entry = cache.get(row.name);
			return entry?.modified === String(row.modified || "") ? entry : undefined;
		};
		return {
			kind: SERVED[doctype],
			get(row) {
				return row && current(row);
			},
			// Fetch only rows whose lines are missing or stale; resolves true when anything new arrived.
			async prefetch(frappe, rows) {
				const wanted = (rows || [])
					.filter((row) => row?.name && !current(row) && !pending.has(row.name))
					.slice(0, 100);
				if (!wanted.length)
					return Promise.all([
						...new Set(
							(rows || []).map((row) => pending.get(row?.name)).filter(Boolean)
						),
					]).then(() => false);
				const request = Promise.resolve(
					frappe.call({
						method: METHOD,
						type: "GET",
						args: { doctype, names: JSON.stringify(wanted.map((row) => row.name)) },
						silent: true,
					})
				)
					.then(
						({ message }) => {
							for (const row of wanted) {
								const lines = message?.documents?.[row.name];
								cache.set(row.name, {
									modified: String(row.modified || ""),
									restricted: Boolean(message?.restricted),
									lines: lines || [],
									error: !message?.restricted && !lines ? "unreadable" : null,
								});
							}
							return true;
						},
						(error) => {
							for (const row of wanted)
								cache.set(row.name, {
									modified: String(row.modified || ""),
									lines: [],
									error: error?.message || "failed",
								});
							return true;
						}
					)
					.finally(() => {
						for (const row of wanted) pending.delete(row.name);
					});
				for (const row of wanted) pending.set(row.name, request);
				return request;
			},
			async load(frappe, row) {
				await this.prefetch(frappe, [row]);
				const entry = this.get(row);
				if (!entry || entry.error) throw new Error(t("物料明细读取失败，请重试。"));
				return entry;
			},
			clear() {
				cache.clear();
			},
		};
	}

	const api = { KINDS, orderLines, columns, table, status, summary, store };
	root.DeepLinkERPMaterialList = api;
	if (typeof module === "object" && module.exports) module.exports = api;
})(globalThis);
