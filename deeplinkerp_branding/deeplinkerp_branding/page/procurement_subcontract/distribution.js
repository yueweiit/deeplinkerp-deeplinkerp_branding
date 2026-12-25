/* Piecework is part of the request. People are not ERP suppliers. */
const crew = {
	NHA4030: [
		"Veronica Santillan López",
		"Migdalia Hernández Alvarado",
		"Ivonne Rodriguez",
		"Araceli Santillan López",
		"Anneth Michelle Campos",
		"Calderon Amanda Martinez García",
	],
	NFA4020: ["ERICKA MONTERRUBIO", "ERICKA MORA PAZ"],
	NBD4030: ["GUADALUPE GARCIA", "RAFAEL AGUILAR"],
};
const workerLabel = t("加工人员", "Persona");
const modelLabel = t("型号", "Modelo");
const orderQty = t("订单数量", "Pedido");
const assignedLabel = t("本次分配", "Asignar");
const remainingLabel = t("剩余", "Saldo");
const allocationKey = (p) => p.article || p.model;
const sumPieces = (parts) => parts.reduce((n, p) => n + Number(p.qty || 0), 0);

function distributionSummary(lines, info) {
	const totals = new Map(),
		entries = [];
	for (const row of lines)
		for (const part of row.allocations || []) {
			const total = totals.get(part.worker) || { n: 0, cents: 0 };
			const cents = Math.round(Number(row.rate) * 100) * part.qty;
			total.n += part.qty;
			total.cents += cents;
			totals.set(part.worker, total);
			entries.push([
				esc(row.odt),
				esc(row.process[lang]),
				tagLine(part.label, part.article || part.model),
				qty(part.ordered),
				esc(part.worker),
				qty(part.qty),
				price(row.rate),
				price(cents / 100),
			]);
		}
	if (!entries.length) return "";
	return (
		heading(t("人员分工", "Reparto por persona")) +
		table(
			[workerLabel, t("件数", "Piezas"), t("金额", "Importe")],
			[...totals].map(([name, r]) => [
				esc(name),
				qty(r.n),
				money(r.cents / 100, info.currency),
			]),
			[1, 2]
		) +
		`<details class="mq-breakdown"><summary>${t("查看型号明细", "Ver modelos")} · ${
			entries.length
		}</summary>${table(
			[
				"ODT",
				columns.operation,
				modelLabel,
				orderQty,
				workerLabel,
				assignedLabel,
				rateLabel(info),
				t("金额", "Importe"),
			],
			entries,
			[3, 5, 6, 7]
		)}</details>`
	);
}
function limits(d, line) {
	const rows = d.form.lines.filter(
		(r) => r !== line && line.odt === r.odt && line.step === r.step
	);
	const others = rows.flatMap((r) => r.allocations);
	return (d.form.models?.get(line.odt) || []).flatMap((m) => {
		const used =
			(m.used[line.step] || 0) + sumPieces(others.filter((p) => p.model === m.model));
		const limit = m.open - used;
		if (!d.form.stock) return [{ ...m, used, limit }];
		return Object.entries(m.articles).map(([article, n]) => {
			const skuUsed =
				(m.sku_used[article]?.[line.step] || 0) +
				sumPieces(others.filter((p) => p.article === article));
			return {
				...m,
				article,
				ordered: m.sku_ordered[article],
				open: n,
				used: skuUsed,
				limit: n - skuUsed,
				modelLimit: limit,
			};
		});
	});
}
function balance(m, groups) {
	const available = Math.max(0, m.limit) - sumPieces(m.parts);
	if (!m.article) return available;
	const modelTotal = groups.reduce(
		(n, g) => (g.model === m.model ? n + sumPieces(g.parts) : n),
		0
	);
	return Math.min(available, Math.max(0, m.modelLimit) - modelTotal);
}
function validDistribution(d) {
	for (const line of d.form.lines) {
		const groups = limits(d, line).map((m) => ({
			...m,
			parts: line.allocations.filter((p) => allocationKey(p) === allocationKey(m)),
		}));
		for (const m of groups) {
			if (balance(m, groups) < 0) {
				frappe.msgprint(
					esc(line.odt + " · " + m.label) +
						t(" 超出剩余数量，请核对分工。", ": revisa el saldo del reparto.")
				);
				return false;
			}
		}
	}
	return true;
}
async function distribute(d, index) {
	const f = d.form,
		line = f.lines[index],
		order = job(d, line);
	if (!order) return;
	const data = await mq("allocation.models", { odt: order.odt });
	if (d.form !== f || line !== f.lines[index] || line.odt !== order.odt || d.tab !== "edit")
		return;
	if (!data.length)
		return frappe.msgprint(
			t("没有找到此 ODT 的订单型号。", "La ODT no tiene modelos registrados.")
		);
	(f.models ??= new Map()).set(line.odt, data);
	const groups = limits(d, line).map((m) => {
		const parts = line.allocations
			.filter((p) => allocationKey(p) === allocationKey(m))
			.map((p) => ({ ...p }));
		return { ...m, parts: parts.length ? parts : [{}] };
	});
	const workers = unique([
		...(crew[order.product] || []),
		...f.lines.flatMap((l) => l.allocations.map((p) => p.worker)),
	]);
	const dialog = new frappe.ui.Dialog({
		title: esc(
			line.odt +
				" · " +
				order[lang] +
				" · " +
				(operation(order, line)?.[lang] || t("型号分工", "Reparto"))
		),
		size: "extra-large",
		fields: [field("reparto", "", "HTML")],
		primary_action_label: t("确认分工", "Confirmar reparto"),
		primary_action: confirm,
	});
	const root = dialog.fields_dict.reparto.$wrapper[0];
	const get = (s) => root.querySelector(s);
	const ids = "crew-" + crypto.randomUUID();
	dialog.$wrapper.one("hidden.bs.modal", () => {
		root.oninput = root.onclick = null;
		root.replaceChildren();
	});

	const worker = (
		v = "",
		placeholder = workerLabel
	) => `<input class="form-control" list="${ids}" data-worker
			aria-label="${workerLabel}" autocomplete="off" placeholder="${placeholder}" maxlength="120" value="${esc(
		v
	)}">`;
	const count = (
		v = "",
		placeholder = "0"
	) => `<input class="form-control" data-count aria-label="${assignedLabel}"
			type="number" min="1" step="1" placeholder="${placeholder}" value="${esc(v)}">`;
	const btn = (key, label) =>
		`<button type="button" class="btn btn-default btn-sm" data-act="${key}">${label}</button>`;
	const all = t("全选可见型号", "Seleccionar visibles");
	const clear = t("清除", "Limpiar");
	root.innerHTML = `<div class="mq-distribution">
			<datalist id="${ids}">${workers.map((w) => opt(w, w)).join("")}</datalist>
			<div class="mq-bulk">
				<input type="search" class="form-control" placeholder="${t(
					"搜索型号",
					"Buscar modelo"
				)}" aria-label="${modelLabel}">
				<span data-selected></span>
				${worker("", t("选择或输入姓名", "Elegir o escribir nombre"))}
				${count("", t("每行件数", "Pzas. por fila"))}
				${btn("set", t("批量填写", "Aplicar"))}
				${btn("rest", t("填入剩余", "Completar saldo"))}
				${btn("clear", clear)}
			</div>
			<div class="mq-models"><table>
				<thead><tr><th><input type="checkbox" aria-label="${all}" data-all></th>
				<th>${modelLabel}</th><th>${orderQty}</th><th>${t("已出库", "Entregado")}</th>
				<th>${t("已登记", "Asignado")}</th><th>${workerLabel}</th><th>${assignedLabel}</th>
				<th>${remainingLabel}</th><th></th></tr></thead>
				<tbody></tbody></table></div>
			<div class="mq-totals">${
				line.step
					? ""
					: `<span class="text-muted">${t(
							"选择工序后核对已登记件数",
							"Elige un proceso para consultar lo asignado"
					  )}</span>`
			}<span data-hint role="alert"></span><strong data-counts></strong></div>
		</div>`;
	const checked = () => [
		...root.querySelectorAll("tbody tr:not([hidden]) [data-check]:checked"),
	];
	const find = (p) => groups[p.closest("tr").dataset.index];
	const part = (p) => find(p).parts[p.closest("[data-part]").dataset.part];
	const warn = (msg) => (get("[data-hint]").textContent = msg);

	function refresh() {
		const visible = root.querySelectorAll(
			"tbody tr:not([hidden]) [data-check]:enabled"
		).length;
		const n = checked().length;
		get("[data-selected]").textContent = t("已选 ", "Selección: ") + n;
		get("[data-all]").checked = !!n && n === visible;
		get("[data-all]").indeterminate = !!n && n !== visible;
		let people = new Set(),
			total = 0;
		for (const tr of root.querySelectorAll("tbody tr")) {
			const m = find(tr),
				n = sumPieces(m.parts);
			const left = tr.querySelector("[data-left]");
			const available = balance(m, groups);
			left.textContent = qty(available);
			tr.classList.toggle("over", available < 0);
			tr.classList.toggle("picked", !!m.checked);
			total += n;
			for (const p of m.parts) if (p.worker && p.qty) people.add(p.worker.trim());
		}
		get("[data-counts]").textContent =
			people.size +
			t(" 人 · ", people.size === 1 ? " persona · " : " personas · ") +
			qty(total) +
			t(" 件", " pzas.");
	}

	function render() {
		get("tbody").innerHTML = groups
			.map((m, i) => {
				const list = (fn) =>
					m.parts.map((p, j) => `<div data-part="${j}">${fn(p, j)}</div>`).join("");
				const add = t("再分给一人", "Agregar persona");
				const remove = t("移除分工", "Quitar persona");
				return `<tr data-index="${i}">
					<td><input type="checkbox" data-check aria-label="${esc(m.label)}" ${m.checked ? "checked" : ""} ${
					m.limit <= 0 || m.modelLimit <= 0 ? "disabled" : ""
				}></td>
					<td>${tagLine(m.label, allocationKey(m))}</td><td>${qty(m.ordered)}</td>
					<td>${qty(m.ordered - m.open)}</td><td>${qty(m.used)}</td>
					<td>${list((p) => worker(p.worker))}</td><td>${list((p) => count(p.qty))}</td>
					<td data-left></td>
					<td>${list(
						(p, j) =>
							`<button type="button" title="${j ? remove : add}" aria-label="${
								j ? remove : add
							}" data-act="${j ? "remove" : "add"}">${j ? "−" : "+"}</button>`
					)}</td></tr>`;
			})
			.join("");
		filter();
	}
	function filter() {
		const term = get("[type=search]").value.trim().toLowerCase();
		for (const tr of root.querySelectorAll("tbody tr")) {
			const m = find(tr);
			tr.hidden = ![m.label, m.model, m.article].join(" ").toLowerCase().includes(term);
			if (tr.hidden) tr.querySelector("[data-check]").checked = m.checked = false;
		}
		refresh();
	}
	root.oninput = (e) => {
		const el = e.target;
		warn("");
		if (el.type === "search") return filter();
		if (el.hasAttribute("data-all")) {
			for (const box of root.querySelectorAll("tbody tr:not([hidden]) [data-check]:enabled"))
				find(box).checked = box.checked = el.checked;
		} else if (el.hasAttribute("data-check")) find(el).checked = el.checked;
		else if (el.closest("[data-part]")) {
			if (el.hasAttribute("data-worker")) part(el).worker = el.value;
			else part(el).qty = el.value;
		}
		refresh();
	};
	root.onclick = (e) => {
		const el = e.target.closest("[data-act]");
		if (!el) return;
		const action = el.dataset.act;
		if (action === "add" || action === "remove") {
			const m = find(el);
			if (action === "add") m.parts.push({});
			else m.parts.splice(m.parts.indexOf(part(el)), 1);
			render();
			get(
				`tr[data-index="${groups.indexOf(m)}"] [data-part]:last-child [data-worker]`
			)?.focus();
			return;
		}
		const targets = checked().map(find);
		if (!targets.length) return warn(t("请先勾选型号。", "Selecciona modelos."));
		const name = get(".mq-bulk [data-worker]").value.trim();
		const n = get(".mq-bulk [data-count]").value;
		if (action === "set" && !name && !n)
			return warn(t("请输入人员或件数。", "Indica nombre o cantidad."));
		if (action === "set" && n && !(Number.isInteger(+n) && +n > 0))
			return warn(t("请输入正整数。", "Usa piezas enteras positivas."));
		for (const m of targets) {
			if (action === "clear") m.parts = [{}];
			else {
				const p = m.parts[0];
				if (name) p.worker = name;
				if (action === "rest")
					p.qty = Math.max(0, balance(m, groups) + Number(p.qty || 0)) || "";
				else if (n) p.qty = n;
			}
		}
		warn("");
		render();
	};

	function confirm() {
		const next = [];
		for (const m of groups) {
			let error = "";
			for (const p of m.parts) {
				const name = p.worker?.trim();
				if (!name && !p.qty) continue;
				if (!name || !(Number.isInteger(+p.qty) && +p.qty > 0)) {
					error = t(
						"请填写人员和正整数件数。",
						"Indica una persona y piezas enteras positivas."
					);
					break;
				}
				next.push({
					model: m.model,
					article: m.article,
					label: m.label,
					ordered: m.ordered,
					worker: name,
					qty: +p.qty,
				});
			}
			if (balance(m, groups) < 0) error = t("超出剩余件数。", "Se excede el saldo.");
			if (error) {
				get("[type=search]").value = "";
				filter();
				get(`tr[data-index="${groups.indexOf(m)}"]`).scrollIntoView({ block: "center" });
				return warn(m.label + " · " + error);
			}
		}
		line.allocations = next;
		line.qty = sumPieces(next) || "";
		d.active = index;
		dialog.hide();
		openSheet(d);
	}
	render();
	dialog.show();
}
