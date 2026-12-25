// Read-only: the server attributes each signed amount to its original posting.
window.DLPBuLedger = function (ui) {
	"use strict";
	const {
		root,
		t,
		call,
		esc,
		money,
		button,
		select,
		tag,
		hint,
		grid,
		bar,
		co,
		bu,
		kinds,
		detail,
		render,
		fileURL,
		load,
	} = ui;
	const group = t("抵销后合计", "Consolidado");
	const columns = {
		income: t("收入", "Ingresos"),
		expense: t("费用", "Gastos"),
		profit: t("利润", "Resultado"),
		inventory: t("存货变化", "Inventario Δ"),
		ar: t("应收", "Por cobrar"),
		ap: t("应付", "Por pagar"),
		bank: t("资金变化", "Fondos Δ"),
		inner: t("内部划转", "Traspasos"),
	};
	const title = (unit, field) => (unit === "group" ? group : bu(unit)) + " · " + columns[field];
	const link = (action, label, key) => button(action, label, key, "link");
	let cell, selected, doc, cur, sums;
	function reset() {
		cell = selected = doc = null;
	}
	function view(cfg, balances, currency, company = "") {
		cur = currency;
		sums = balances;
		const related = (u) => u.companies || [u.co];
		const units = Object.keys(cfg.units).filter(
			(k) => !company || related(cfg.units[k]).includes(company)
		);
		const choices = Object.fromEntries(Object.keys(cfg.companies).map((k) => [k, co(k)]));
		const cash = cfg.journalCash;
		const cashCell = (unit) => {
			if (!cash) return "";
			const value =
				unit === "group" && Object.keys(cash).length
					? Object.values(cash).reduce((sum, n) => sum + n, 0)
					: cash[unit];
			return `<td class="num">${
				value == null ? "—" : link("cash", money(value), unit)
			}</td>`;
		};
		const line = (unit) => {
			const c = cfg.units[unit];
			const cells = Object.keys(columns)
				.map((field) => {
					const amount = balances[unit]?.[field] || 0;
					const key = unit + ":" + field;
					const active = cell?.key === key;
					const label = title(unit, field) + " · " + money(amount) + " " + cur;
					return `<td class="num ${
						active ? "bu-focus" : ""
					}"><button type="button" class="bu-money ${amount ? "" : "bu-zero"}"
					data-do="trace" data-key="${key}" aria-label="${esc(label)}" aria-pressed="${active}">${money(
						amount
					)}</button></td>`;
				})
				.join("");
			return `<tr><td><b>${esc(c ? c.label : group)}</b></td><td>${
				c ? esc(unit) : "—"
			}</td><td>${
				c
					? related(c)
							.map((k) => esc(co(k)))
							.join("<br>")
					: ""
			}</td>${cashCell(unit)}${cells}</tr>`;
		};
		const heads = [
			t("业务单元", "Unidad"),
			t("编码", "Código"),
			t("关联公司", "Empresas vinculadas"),
			...Object.values(columns).map((h) => "#" + h),
		];
		if (cash) heads.splice(3, 0, "#" + t("账户余额", "Saldo en cuentas"));
		return (
			bar(
				t("业务单元余额", "Saldos por unidad"),
				select(
					"filter",
					company,
					{ "": t("全部关联公司", "Todas las empresas"), ...choices },
					true
				) +
					select("currency", cur, { MXN: "MXN", CNY: "CNY", USD: "USD", EUR: "EUR" }) +
					button("dual", t("采购付款与对账", "Pagos y conciliación de compras")) +
					button("refresh", t("刷新", "Actualizar"))
			) +
			grid(heads, (company ? units : [...units, "group"]).map(line).join("")) +
			(cash
				? hint(
						t(
							"账户余额仅含已归属资金。点金额看集团财务明细，不重复计入利润。",
							"Saldo asignado. Pulsa el importe para ver el detalle. No se suma al resultado."
						)
				  )
				: cash === null
				? hint(t("账户余额读取失败，请刷新。", "No se pudo cargar el saldo. Actualiza."))
				: "") +
			hint(
				company
					? t(
							"按关联公司筛选 BU，金额为该 BU 全部余额。",
							"La empresa filtra las BU, no sus saldos."
					  )
					: t(
							"点击金额查看来源。集团合计已抵销内部往来，外部费用只计一次。",
							"Selecciona un importe para ver el origen. El consolidado elimina las partidas internas sin duplicar gastos externos."
					  )
			) +
			(cell ? panel() : "")
		);
	}

	function panel() {
		const { unit, field, rows, count, total, page, more } = cell;
		const next = more ? button("trace-next", t("下一页", "Siguiente")) : "";
		const prev = page ? button("trace-prev", t("上一页", "Anterior")) : "";
		const header = bar(
			esc(title(unit, field)) + "　" + money(total) + " " + cur,
			tag(count + t(" 条", " partidas")) +
				prev +
				next +
				button("trace-close", t("返回余额", "Volver a saldos"))
		);
		const list = rows
			.map((r, i) => {
				const kind =
					r.kind === "purchase"
						? t("BU 采购", "Compra de unidad")
						: r.kind === "agency"
						? t("集团代采", "Compra por encargo")
						: kinds[r.kind] || t("费用分摊", "Prorrateo");
				const party = r.unit ? bu(r.unit) : co(r.co);
				return `<tr class="${selected === i ? "bu-focus" : ""}"><td>${esc(r.date)}</td>
				<td>${link("source", r.ref, i)}${r.oa ? hint(t("钉钉", "DingTalk") + " · Gastos") : ""}</td>
				<td>${esc(kind)}</td><td>${esc(party)}</td><td class="bu-word">${esc(r.note)}</td>
				<td class="num">${money(r.amount)}</td><td>${link(
					"source",
					t("查看明细", "Ver detalle"),
					i
				)}</td></tr>`;
			})
			.join("");
		const heads = [
			t("日期", "Fecha"),
			t("原单号", "Referencia"),
			t("类型", "Tipo"),
			t("相关方", "Parte"),
			t("事项说明", "Concepto"),
			"#" + columns[field] + " · " + cur,
			t("操作", "Acción"),
		];
		return `<section class="stack bu-trace" tabindex="-1">${header}${grid(heads, list)}
			${doc ? documentView() : ""}</section>`;
	}

	function documentView() {
		const source = doc.oa
			? `<div class="stack bu-origin">
			${bar(
				esc(t("钉钉原单", "Original de DingTalk") + " · " + doc.ref),
				button("original", t("查看钉钉原单", "Ver original de DingTalk"))
			)}
			<div class="line" data-origin-links></div>
			<details class="bu-snapshot"><summary>${t(
				"入账时的原单明细",
				"Partidas originales al contabilizar"
			)} · ${money(doc.oa.total)} ${doc.cur}</summary>
			${grid(
				["№", t("承担主体", "Empresa"), t("事项说明", "Concepto"), "#" + doc.cur],
				doc.oa.rows
					.map(
						(r, i) => `<tr><td>${i + 1}</td><td>${esc(
							r.entity
						)}</td><td class="bu-word">${esc(r.note)}</td>
					<td class="num">${money(r.amount)}</td></tr>`
					)
					.join("")
			)}</details></div>`
			: "";
		return `<section class="stack bu-view" tabindex="-1">${source}${detail(
			doc,
			cell.rows[selected].line
		)}</section>`;
	}

	async function original() {
		const links = root.querySelector("[data-origin-links]");
		links.textContent = "";
		root.querySelector(".bu-snapshot").open = true;
		const urls = await call("bu_ledger.original", { name: doc.id });
		links.innerHTML = `<a href="${esc(urls.desktop)}">${t(
			"钉钉客户端",
			"Aplicación DingTalk"
		)}</a>
			<a target="_blank" rel="noopener noreferrer" href="${esc(urls.mobile)}">${t(
			"网页版",
			"Versión web"
		)}</a>
			${hint(t("原单权限由钉钉校验。", "DingTalk verifica el acceso al original."))}`;
	}

	function reveal(selector) {
		requestAnimationFrame(() => {
			const el = root.querySelector(selector);
			el?.focus({ preventScroll: true });
			el?.scrollIntoView({ block: "nearest" });
		});
	}

	async function trace(key, page) {
		const [unit, field] = key.split(":");
		const data = await call("bu_ledger.breakdown", { cur, unit, field, page });
		if ((sums[unit]?.[field] || 0) !== data.total) {
			await load();
			frappe.msgprint(
				t(
					"余额已更新，请重新选择金额。",
					"Se actualizaron los saldos. Selecciona de nuevo el importe."
				)
			);
			return;
		}
		cell = { ...data, unit, field, key };
		doc = selected = null;
		render();
		reveal(".bu-trace");
		if (data.count === 1 && data.rows.length) await show(0, false);
	}

	async function dual(order = "") {
		await frappe.require("/assets/deeplinkerp_branding/js/bu_dual.js");
		return window.DLPBuDual(order);
	}

	async function show(index, focus = true) {
		const row = cell.rows[index];
		if (row.kind === "purchase") return focus ? dual(row.id) : undefined;
		doc = await call("bu_ledger.detail", { name: row.id, version: row.version });
		selected = index;
		render();
		reveal(focus ? ".bu-view" : ".bu-trace");
	}

	async function click(action, key) {
		switch (action) {
			case "cash":
				window.DLPGroupFocus = { unit: key, currency: cur };
				return frappe.set_route("group-finance");
			case "dual":
				return dual();
			case "refresh":
				return load();
			case "trace":
				return trace(key, 0);
			case "trace-next":
				return trace(cell.key, cell.page + 1);
			case "trace-prev":
				return trace(cell.key, cell.page - 1);
			case "trace-close":
				reveal(`.bu-money[data-key="${cell.key}"]`);
				reset();
				render();
				break;
			case "source":
				return show(Number(key));
			case "original":
				return original();
			case "download":
				return preview(
					await call("business_units.attachment", { name: doc.id, file_id: key })
				);
			case "proof":
				return preview(
					await call("bu_ledger.proof", { name: doc.id, index: Number(key) })
				);
		}
	}

	function preview(f) {
		const ext = f.name.toLowerCase().split(".").pop();
		const mime = {
			pdf: "application/pdf",
			jpg: "image/jpeg",
			jpeg: "image/jpeg",
			png: "image/png",
		}[ext];
		const url = fileURL(f, mime);
		const box = document.createElement("dialog");
		box.className = "bu-proof";
		const body = !mime
			? hint(t("请下载后查看此格式。", "Descarga el archivo para abrirlo."))
			: ext === "pdf"
			? `<iframe src="${url}" title="PDF"></iframe>`
			: `<img src="${url}" alt="${esc(f.name)}">`;
		box.innerHTML =
			bar(
				esc(f.name),
				`<a href="${url}" download="${esc(f.name)}">${t("下载", "Descargar")}</a>
			<button type="button" autofocus>${t("关闭", "Cerrar")}</button>`
			) + body;
		box.querySelector("button").onclick = () => box.close();
		box.addEventListener(
			"close",
			() => {
				URL.revokeObjectURL(url);
				box.remove();
			},
			{ once: true }
		);
		root.append(box);
		box.showModal();
	}
	return { view, reset, click };
};
