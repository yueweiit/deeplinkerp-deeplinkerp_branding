/* The list and its material totals share the same permission-scoped source rows. */
function shortageGroups(rows) {
	const groups = new Map();
	for (const row of rows) {
		const key = JSON.stringify([row.company, row.item_code, row.uom, row.purchase]);
		if (!groups.has(key)) groups.set(key, []);
		groups.get(key).push(row);
	}
	return [...groups.values()];
}

function shortageProduct(row) {
	const pair = row.product;
	return (
		(Array.isArray(pair) ? pair[es ? 1 : 0] || pair[0] || pair[1] : pair) ||
		row.product_code ||
		""
	);
}

function shortageLocations(rows) {
	const assigned = new Set(rows.map((row) => row.location));
	const balances = new Map();
	for (const row of rows)
		for (const bin of row.other_bins || [])
			if (!assigned.has(bin.location)) balances.set(bin.location, bin);
	return [...balances.values()];
}

function shortageUnit(unit) {
	const parts = (unit || "").split("：");
	return parts.length === 2 ? parts[es ? 1 : 0].trim() : unit;
}

function shortageIssue(code) {
	return (
		{
			no_balance: t("无库位余额记录", "Sin registro de saldo"),
			unlocated: t("缺少发料库位", "Sin ubicación de salida"),
			unit_review: t("单位不一致", "Unidades incompatibles"),
			restricted: t("无库位权限", "Sin acceso a la ubicación"),
		}[code] || t("库存信息不完整", "Datos de inventario incompletos")
	);
}

function shortageTable(groups, mode, writable) {
	const summary = mode === "summary",
		issues = mode === "issues";
	const check = writable && !issues;
	const box = (key, label) =>
		`<input type="checkbox" data-pick="${key}" aria-label="${esc(label)}">`;
	const columns = [
		...(check ? [""] : []),
		t("子公司", "Empresa"),
		t("物料编码", "Código"),
		t("物料名称", "Artículo"),
		t("单位", "Unidad"),
		t("需求量", "Demanda"),
		...(!issues
			? [t("可用库存", "Disponible"), t("已申请", "Solicitado"), t("缺料数量", "Faltante")]
			: [t("原因", "Motivo")]),
		...(summary ? [t("来源行", "Partidas")] : ["ODT", t("产品", "Producto")]),
		...(!summary ? [t("发料库位", "Ubicación")] : []),
		t("其他库位", "Otras ubicaciones"),
		summary ? t("最早需要日期", "Primera fecha") : t("需要日期", "Fecha requerida"),
		...(!summary ? [t("物料需求单", "Solicitud")] : []),
	];
	const content = groups.map((rows, i) => {
		const r = rows[0],
			bins = shortageLocations(rows);
		const total = (key) => number(rows.reduce((sum, line) => sum + line[key], 0));
		const more = (label) =>
			`<button class="src-short-link" data-more="${i}">${esc(label)}</button>`;
		const ref = r.odt || r.material_request;
		return `<tr>
			${check ? `<td>${box(i, r.item_code + " · " + (summary ? r.company : ref))}</td>` : ""}
			<td class="src-short-code">${esc(r.company)}</td>
			<td class="src-short-code">${esc(r.item_code)}</td><td class="src-short-name">${esc(r.item_name)}
				${r.purchase ? `<small>${t("采购申请未下单", "Pendiente de ordenar")}</small>` : ""}</td>
			<td>${esc(shortageUnit(r.uom))}</td><td class="src-num">${total("pending")}</td>
			${
				issues
					? `<td>${shortageIssue(r.issue)}</td>`
					: `<td class="src-num">${r.purchase ? "—" : total("available")}</td>
				<td class="src-num">${total("reserved")}</td><td class="src-num"><strong>${total(
							"qty"
					  )}</strong></td>`
			}
			${
				summary
					? `<td>${more(number(rows.length))}</td>`
					: `<td>${esc(r.odt)}</td><td>${esc(shortageProduct(r))}</td>`
			}
			${summary ? "" : `<td title="${esc(r.location)}">${esc(r.bin || r.location)}</td>`}
			<td>${bins.length ? more(t(`${bins.length} 个库位`, `${bins.length} ubic.`)) : ""}</td>
			<td class="src-date">${esc(r.due_date)}</td>
			${summary ? "" : `<td>${nativeLink("Material Request", r.material_request)}</td>`}</tr>`;
	});
	return content.length
		? table(columns, content, "src-short-table")
		: notice(
				issues
					? t("没有库存信息异常的物料。", "No hay incidencias de inventario.")
					: t("没有符合条件的缺料明细。", "No hay faltantes con estos filtros.")
		  );
}

function shortageReview(rows, submit) {
	const title = submit ? submitDemandLabel : t("需求与库存", "Demanda y existencias");
	const sources = new Set(rows.map((row) => row.material_request)).size;
	const bins = shortageLocations(rows);
	const items = table(
		[
			t("子公司", "Empresa"),
			"ODT",
			t("物料需求单", "Solicitud"),
			t("物料", "Artículo"),
			t("发料库位", "Ubicación"),
			t("缺料数量", "Faltante"),
		],
		rows.map(
			(r) =>
				`<tr><td>${esc(r.company)}</td><td>${esc(r.odt)}</td><td>${nativeLink(
					"Material Request",
					r.material_request
				)}</td>
			<td>${esc(r.item_code)} · ${esc(r.item_name)}</td><td>${esc(r.bin || r.location)}</td>
			<td class="src-num">${r.qty ? quantity(r) : shortageIssue(r.issue)}</td></tr>`
		)
	);
	const details =
		!submit && bins.length
			? table(
					[t("其他库位", "Otras ubicaciones"), t("现存数量", "Existencias")],
					bins.map(
						(b) =>
							`<tr><td>${esc(b.location)}</td><td class="src-num">${quantity(
								b
							)}</td></tr>`
					)
			  )
			: "";
	const count = rows.filter((r) => r.other_bins?.length).length;
	const elsewhere =
		submit && count
			? notice(
					t(
						`其中 ${count} 行在本公司其他库位有库存，未抵扣本次缺料。`,
						`${count} partidas tienen existencias en otras ubicaciones de la empresa. No se descontaron del faltante.`
					)
			  )
			: "";
	const note = submit
		? t(
				`已选 ${rows.length} 行，按原单送审 ${sources} 张。`,
				`${rows.length} partidas en ${sources} solicitudes para aprobación.`
		  )
		: "";
	const form = submit
		? formAction(title, [info("")], title, submit, "large")
		: new frappe.ui.Dialog({ title, fields: [info("")], size: "large" });
	form.fields_dict.context.$wrapper.html(
		`<div class="dlp-sourcing src-confirm">${note}${elsewhere}${items}${details}</div>`
	);
	if (!submit) form.show();
	return form;
}

async function shortageShow(desk, revision) {
	const data = await api("list_shortages", {}, "GET");
	if (revision !== desk.revision) return;
	const state = (desk.shortageFilters ||= {
		mode: "detail",
		company: desk.filters.company,
		product: "",
		material: "",
		order: "",
	});
	const selector = (key, caption, values) => {
		const options = [...new Set(values.filter(Boolean))].sort();
		if (!options.includes(state[key])) state[key] = "";
		return `<select class="form-control" data-filter="${key}" aria-label="${caption}"><option value="">${caption}</option>
			${options
				.map(
					(x) =>
						`<option value="${esc(x)}"${x === state[key] ? " selected" : ""}>${esc(
							x
						)}</option>`
				)
				.join("")}</select>`;
	};
	const input = (key, hint) =>
		`<input type="search" class="form-control" value="${esc(
			state[key]
		)}" data-filter="${key}" placeholder="${hint}" aria-label="${hint}">`;
	const modes = [
		["detail", t("缺料明细", "Detalle")],
		["summary", t("按物料汇总", "Por artículo")],
		["issues", t("库存信息异常", "Incidencias")],
	];
	desk.root.innerHTML = `${backLink()}<h2>${t("缺料清单", "Faltantes")}</h2>
		<div class="src-shortages"><div class="src-filters">
			${selector(
				"company",
				t("全部子公司", "Todas las empresas"),
				data.rows.map((r) => r.company)
			)}
			${selector("product", t("全部产品", "Todos los productos"), data.rows.map(shortageProduct))}
			${input("material", t("物料编码或名称", "Código o artículo"))}${input(
		"order",
		t("ODT 或物料需求单", "ODT o solicitud")
	)}
			<button class="btn btn-default btn-sm" data-reset>${t("重置", "Restablecer")}</button>
			${button("retry", t("刷新", "Actualizar"))}
		</div>
		<div class="src-bar"><div class="src-tabs">${modes
			.map(
				([key, label]) => `<button class="btn btn-sm" data-mode="${key}">${label}</button>`
			)
			.join("")}</div>
			<div class="src-actions"><span data-total></span>${
				data.can_submit
					? `<button class="btn btn-primary btn-sm" data-submit disabled>${submitDemandLabel}</button>`
					: ""
			}</div>
		</div><div data-short-rows></div></div>`;
	const el = desk.root.querySelector(".src-shortages");
	const list = el.querySelector("[data-short-rows]"),
		send = el.querySelector("[data-submit]");
	const selected = new Set();
	let groups = [];
	function update() {
		const visible = groups.flat();
		const count = visible.filter((r) => selected.has(r)).length;
		list.querySelectorAll("[data-pick]").forEach((box) => {
			const all = box.dataset.pick === "all";
			const rows = all ? visible : groups[Number(box.dataset.pick)];
			const n = all ? count : rows.filter((r) => selected.has(r)).length;
			box.checked = n > 0 && n === rows.length;
			box.indeterminate = n > 0 && n < rows.length;
		});
		const n = number(groups.length);
		el.querySelector("[data-total]").textContent = t(`共 ${n} 行`, `${n} filas`);
		if (send) {
			send.hidden = state.mode === "issues";
			send.disabled = !count;
			send.textContent = submitDemandLabel + (count ? ` (${count})` : "");
		}
	}
	function render() {
		const matches = (value, ...fields) =>
			fields.join(" ").toLowerCase().includes(value.trim().toLowerCase());
		const found = data.rows.filter(
			(r) =>
				(!state.company || r.company === state.company) &&
				(!state.product || shortageProduct(r) === state.product) &&
				matches(state.material, r.item_code, r.item_name) &&
				matches(state.order, r.odt, r.material_request)
		);
		const issues = found.filter((r) => !r.qty),
			valid = found.filter((r) => r.qty);
		el.querySelectorAll("[data-mode]").forEach((b) => {
			b.setAttribute("aria-pressed", String(state.mode === b.dataset.mode));
			if (b.dataset.mode === "issues") b.textContent = modes[2][1] + ` (${issues.length})`;
		});
		groups =
			state.mode === "summary"
				? shortageGroups(valid)
				: (state.mode === "issues" ? issues : valid).map((r) => [r]);
		list.innerHTML = shortageTable(groups, state.mode, data.can_submit);
		const first = list.querySelector("tbody tr");
		if (first?.cells)
			for (const cell of first.cells) {
				if (cell.classList.contains("src-num"))
					list.querySelector("thead tr").cells[cell.cellIndex].classList.add("src-num");
			}
		if (data.can_submit && groups.length && state.mode !== "issues") {
			const all = document.createElement("input");
			all.type = "checkbox";
			all.setAttribute("data-pick", "all");
			all.setAttribute("aria-label", t("全选筛选结果", "Seleccionar todos los resultados"));
			list.querySelector("thead th").append(all);
		}
		update();
	}
	el.querySelectorAll("[data-filter]").forEach((field) =>
		field.addEventListener("input", () => {
			state[field.dataset.filter] = field.value;
			selected.clear();
			render();
		})
	);
	el.addEventListener("change", (e) => {
		const box = e.target.closest("[data-pick]");
		if (!box) return;
		const rows = box.dataset.pick === "all" ? groups.flat() : groups[Number(box.dataset.pick)];
		for (const row of rows) box.checked ? selected.add(row) : selected.delete(row);
		update();
	});
	el.addEventListener("click", (e) => {
		const b = e.target.closest("button");
		if (!b) return;
		if (b.hasAttribute("data-reset")) {
			for (const field of el.querySelectorAll("[data-filter]"))
				state[field.dataset.filter] = field.value = "";
			selected.clear();
			render();
		} else if (b.dataset.mode) {
			state.mode = b.dataset.mode;
			render();
		} else if (b.dataset.more != null) shortageReview(groups[Number(b.dataset.more)]);
		else if (b === send && selected.size) {
			const rows = [...selected];
			shortageReview(rows, async () => {
				if (desk.revision !== revision) throw new Error("Stale list");
				const lines = rows.map(({ material_request, key, version }) => ({
					material_request,
					key,
					version,
				}));
				const contract = await globalThis.DLPPurchaseContracts?.ask();
				if (contract === null) return;
				const result = await api(
					"submit_shortages",
					{ lines, ...(contract ? { contract } : {}) },
					"POST"
				);
				frappe.show_alert({
					indicator: "green",
					message: t(
						`已送审 ${result.requests.length} 张`,
						`Se enviaron ${result.requests.length} solicitudes a aprobación`
					),
				});
				if (desk.revision === revision) await desk.show();
			});
		}
	});
	render();
}
