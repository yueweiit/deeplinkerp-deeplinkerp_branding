// CRM puts labelled attributes in the specification. A slash may also be part of a model.
const variantKeys = new Map([
	["marca", "brand"],
	["brand", "brand"],
	["品牌", "brand"],
	["modelo", "model"],
	["model", "model"],
	["型号", "model"],
	["color", "color"],
	["colour", "color"],
	["颜色", "color"],
]);

function tradeAttributes(line) {
	const spec =
		line.display_specification || line.specification || line.source_specification || "";
	const attrs = {},
		extra = [];
	for (const part of spec.split(/[/|,，;；\n](?=\s*\p{L}[\p{L} ]{0,30}[:：])/u)) {
		const pair = part.trim().match(/^(\p{L}+)\s*[:：]\s*([^]+)$/u);
		const key = pair && variantKeys.get(pair[1].toLowerCase());
		if (key && !attrs[key]) attrs[key] = pair[2].trim();
		else if (part.trim()) extra.push(part.trim());
	}
	return Object.keys(attrs).length ? { ...attrs, extra: extra.join(" / ") } : { extra: spec };
}

function tradeColumns(kind, lines) {
	if (kind !== "Trade") return null;
	const values = lines.map(tradeAttributes);
	if (!values.some((row) => row.brand || row.model || row.color)) return null;
	const columns = [
		["brand", t("品牌", "Marca")],
		["model", t("型号", "Modelo")],
		["color", t("颜色", "Color")],
	];
	if (values.some((row) => row.extra))
		columns.push(["extra", t("其他规格", "Otras especificaciones")]);
	return {
		headings: columns.map(([, label]) => label),
		cells: (index) =>
			columns
				.map(
					([key]) =>
						`<td class="src-variant-${key}">${esc(values[index][key] || "—")}</td>`
				)
				.join(""),
	};
}

// This is a display projection. Never collapse multiple order lines into one editable quantity.
function modelGrid(lines, picking) {
	if (!lines?.length) return null;
	const item = (line) => line.display_name || line.item_name;
	const name = item(lines[0]),
		{ uom, warehouse } = lines[0];
	if (!name || !uom) return null;
	const models = new Map(),
		colors = new Map();
	for (const [index, line] of lines.entries()) {
		if (item(line) !== name || line.uom !== uom || line.warehouse !== warehouse) return null;
		const { brand, model, color, extra } = tradeAttributes(line);
		if (!brand || !model || !color || extra) return null;
		const key = JSON.stringify([brand, model]);
		if (!models.has(key)) models.set(key, { model, brand, cells: new Map(), sum: 0 });
		const row = models.get(key);
		if (row.cells.has(color)) return null;
		const qty = picking ? 0 : Number(line.qty);
		if (!picking && !(Number.isFinite(qty) && qty > 0)) return null;
		row.cells.set(color, { line, index, qty });
		row.sum += qty;
		colors.set(color, (colors.get(color) || 0) + qty);
	}
	// Avoid building a large, mostly empty table for unrelated variants.
	if (models.size * colors.size > Math.max(4096, lines.length * 4)) return null;
	return { name, uom, rows: [...models.values()], colors };
}

// The optional colour marks are visual hints. The original CRM label remains the key.
function tradeSwatch(label) {
	const color = {
		negro: "#242629",
		black: "#242629",
		黑色: "#242629",
		blanco: "#fff",
		white: "#fff",
		白色: "#fff",
		lila: "#c2a4df",
		rosa: "#efa8bd",
		pink: "#efa8bd",
		粉色: "#efa8bd",
		burdeos: "#832746",
		azul: "#4276c9",
		blue: "#4276c9",
		蓝色: "#4276c9",
		rojo: "#da4848",
		red: "#da4848",
		红色: "#da4848",
		verde: "#438965",
		green: "#438965",
		绿色: "#438965",
		gris: "#969ba0",
		gray: "#969ba0",
		灰色: "#969ba0",
	}[label.toLowerCase()];
	return typeof color === "string"
		? `<i aria-hidden="true" style="background-color:${color}"></i>`
		: "";
}

let tradeViewSequence = 0;
function tradeQuantityView(kind, lines, detail, picking = false, compare = false) {
	const grid = kind === "Trade" && modelGrid(lines, picking);
	if (!grid) return detail;
	const { rows, colors, name, uom } = grid;
	const group = `src-view-${route}-${++tradeViewSequence}`;
	const option = (mode, text) => `<label class="btn btn-sm">
		<input class="sr-only" type="radio" name="${group}" data-qty-view="${mode}" ${
		mode === (compare ? "sku" : "models") ? "checked" : ""
	}>${text}</label>`;
	const toggle = (scope, label) =>
		picking
			? `<input type="checkbox" data-model-toggle="${scope}" aria-label="${esc(label)}">`
			: "";
	const labels = [...colors.keys()];
	const cell = (value, column) => {
		if (!value) return '<td class="text-muted">—</td>';
		const { line, index, qty } = value;
		const code = "display_code" in line ? line.display_code : line.item_code;
		const title = code ? ` title="${esc(code)}"` : "";
		if (!picking) return `<td${title}>${number(qty)}</td>`;
		if (!(line.available_qty > 0))
			return `<td class="text-muted">${t("已申请完", "Sin saldo")}</td>`;
		return `<td><span data-model-slot="${index}" data-column="${column}"${title}></span>
			<small>${t("上限", "Máx.")} ${number(line.available_qty)}</small></td>`;
	};
	const body = rows
		.map(
			({ model, brand, cells, sum }) => `<tr>
		<th scope="row">${toggle("row", model)}<span>${esc(model)}<small>${esc(brand)}</small></span></th>
		${labels.map((c, i) => cell(cells.get(c), i)).join("")}<td data-model-total>${number(
				sum
			)}</td></tr>`
		)
		.join("");
	const summary = t(
		`${rows.length} 个型号 · ${colors.size} 种颜色`,
		`${rows.length} modelos · ${colors.size} colores`
	);
	return `<div class="src-qty-views">
		<div class="src-bar"><div class="src-tabs" role="group" aria-label="${t(
			"明细视图",
			"Vista de partidas"
		)}">
			${option("models", t("按型号", "Por modelo"))}${option(
		"sku",
		compare ? t("按 SKU 比价", "Comparar por SKU") : t("SKU 明细", "Por SKU")
	)}</div>
			<span class="src-facts">${esc(name)} · ${summary} · ${esc(uom)}</span></div>
		<div class="src-scroll src-model-grid"><table class="src-table">
			<thead><tr><th scope="col">${toggle("all", t("全选型号", "Todos los modelos"))}${t(
		"型号 / 品牌",
		"Modelo / Marca"
	)}</th>
			${labels
				.map(
					(color, i) =>
						`<th scope="col">${toggle(i, color)}${tradeSwatch(color)}${esc(
							color
						)}</th>`
				)
				.join("")}
			<th scope="col">${t("小计", "Subtotal")}</th></tr></thead><tbody>${body}</tbody>
			<tfoot><tr><th scope="row">${picking ? t("本次申请", "A solicitar") : t("合计", "Total")}</th>
			${[...colors.values()].map((sum) => `<td>${number(sum)}</td>`).join("")}
			<td>${number(rows.reduce((sum, r) => sum + r.sum, 0))}</td></tr></tfoot></table></div>
		<div class="src-qty-skus">${detail}</div></div>`;
}

// Move the same inputs when changing views. The original line key, quantity limit and selection stay together.
function bindModelPicker(host) {
	const grid = host.querySelector(".src-model-grid");
	if (!grid?.querySelectorAll) return;
	const rows = [...host.querySelectorAll("[data-trade-row]")];
	const entries = [...grid.querySelectorAll("[data-model-slot]")].map((slot) => {
		const i = slot.dataset.modelSlot,
			row = rows[i];
		const box = row.querySelector('input[type="checkbox"]'),
			input = row.querySelector('input[type="number"]');
		return {
			i,
			slot,
			row,
			box,
			input,
			boxCell: box.parentElement,
			inputCell: input.parentElement,
			total: slot.closest("tr").querySelector("[data-model-total]"),
			column: Number(slot.dataset.column),
		};
	});
	const groups = new Map(
		[...grid.querySelectorAll("[data-model-toggle]")].map((box) => [box, []])
	);
	const head = [...grid.querySelectorAll("thead [data-model-toggle]")];
	for (const entry of entries) {
		groups.get(head[0]).push(entry);
		groups.get(head[entry.column + 1]).push(entry);
		groups.get(entry.total.parentElement.querySelector("[data-model-toggle]")).push(entry);
	}
	for (const [box, members] of groups) box.disabled = !members.length;
	function place(models) {
		for (const { i, slot, row, box, input, boxCell, inputCell } of entries) {
			delete (models ? row : slot).dataset.tradeRow;
			(models ? slot : row).dataset.tradeRow = i;
			(models ? slot : boxCell).append(box);
			(models ? slot : inputCell).append(input);
		}
	}
	place(true);
	const foot = [...grid.querySelectorAll("tfoot td")];
	return {
		change(target) {
			if (target.dataset.qtyView) place(target.dataset.qtyView === "models");
			for (const { box, input } of groups.get(target) || []) {
				box.checked = target.checked;
				input.disabled = !box.checked;
			}
		},
		update() {
			const sums = new Map();
			for (const { box, input, total, column } of entries) {
				const qty = box.checked && input.valueAsNumber > 0 ? input.valueAsNumber : 0;
				for (const cell of [total, foot[column], foot.at(-1)])
					sums.set(cell, (sums.get(cell) || 0) + qty);
			}
			for (const [cell, qty] of sums) cell.textContent = number(qty);
			for (const [box, members] of groups) {
				const count = members.filter((item) => item.box.checked).length;
				box.checked = count > 0 && count === members.length;
				box.indeterminate = count > 0 && count < members.length;
			}
		},
	};
}
