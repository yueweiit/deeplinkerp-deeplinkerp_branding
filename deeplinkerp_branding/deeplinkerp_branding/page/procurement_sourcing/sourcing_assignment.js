/* Allocation only references valid offers already on this request. */
function canAssignSuppliers(doc) {
	return (
		!doc.service &&
		!doc.ding_stage &&
		!beforeApproval(doc) &&
		(doc.company || doc.unit) &&
		doc.modified &&
		doc.actions.includes("select_offer") &&
		doc.actions.includes("save_offer") &&
		doc.lines.length &&
		doc.lines.every(
			(l) =>
				l.item_code &&
				l.uom &&
				l.qty > 0 &&
				doc.offers.some((o) => o.line_key === l.key && validOffer(o))
		)
	);
}
function vendorKey(offer) {
	return JSON.stringify([offer.supplier, offer.currency]);
}

function supplierGroups(picks) {
	const groups = new Map();
	for (const { line, offer } of picks) {
		const key = vendorKey(offer);
		const group = groups.get(key) || {
			supplier: offer.supplier,
			currency: offer.currency,
			total: 0,
			lines: [],
			rates: new Set(),
		};
		group.total =
			group.total == null || !(line.qty > 0 && offer.rate > 0)
				? null
				: group.total + line.qty * offer.rate;
		group.lines.push(line);
		group.rates.add(offer.rate);
		groups.set(key, group);
	}
	return groups;
}

function splitPreview(picks, showCount) {
	const groups = supplierGroups(picks);
	if (!groups.size) return "";
	const title = showCount
		? t(`预计生成 ${groups.size} 张采购订单`, `Órdenes previstas: ${groups.size}`)
		: t("预计未税合计", "Total neto estimado");
	const split = picks.some((p) => p.line.allocation_key);
	return `<div class="src-facts"><b>${title}</b>${Array.from(groups.values(), (g) => {
		const amount = split
			? quantitySummary(g.lines)
			: g.lines.length + t(" 行", g.lines.length === 1 ? " partida" : " partidas");
		return `<span>${esc(g.supplier)}${showCount ? " · " + amount : ""}: ${money(
			g.total,
			g.currency
		)}</span>`;
	}).join("")}</div>`;
}
function splitPick(line, offer, qty) {
	return { line: { ...line, qty, allocation_key: "split:" + offer.id }, offer };
}

function splitAllocation(row) {
	const picks = [];
	let invalid = false,
		remaining = Number(row.line.qty);
	row.quantities.forEach((value, i) => {
		if (value === "") return;
		const qty = Number(value);
		if (!(qty > 0 && qty < 1e12) || Number(qty.toFixed(9)) !== qty) {
			invalid = true;
			return;
		}
		remaining = Number((remaining - qty).toFixed(9));
		picks.push(splitPick(row.line, row.offers[i], qty));
	});
	const vendors = new Set(picks.map((p) => p.offer.supplier));
	const error = invalid
		? t("请填写正数，最多 9 位小数", "Usa cantidades positivas con hasta 9 decimales")
		: vendors.size !== picks.length
		? t("同一家供应商只选一个报价", "Usa una oferta por proveedor")
		: remaining < 0
		? t("超出 ", "Exceso: ") + number(-remaining)
		: remaining > 0
		? t("待分配 ", "Falta: ") + number(remaining)
		: vendors.size < 2
		? t("请至少分给两家供应商", "Asigna a dos proveedores como mínimo")
		: "";
	return { picks, remaining, error };
}

// Split in the order unit. Largest remainders win, with a rotating tie-break for odd lots.
function ratioQuantities(line, weights, turn) {
	const qty = Number(line.qty),
		scale = 10 ** (line.split_precision ?? 0);
	const units = Math.round(qty * scale);
	if (!Number.isSafeInteger(units) || units / scale !== qty) return null;
	const shares = weights.map((weight) => BigInt(units) * BigInt(weight));
	const counts = shares.map((value) => Number(value / 10000n));
	const left = units - counts.reduce((sum, n) => sum + n, 0);
	const order = counts.map((_, i) => (i + turn) % counts.length);
	order.sort((a, b) => Number((shares[b] % 10000n) - (shares[a] % 10000n)));
	for (const i of order.slice(0, left)) counts[i]++;
	if (counts.includes(0)) return null;
	return { amounts: counts.map((n) => n / scale), rounded: left > 0 };
}

function supplierSheet(doc) {
	const vendors = new Map();
	const header = { vendor: "" };
	const rows = doc.lines.map((line) => {
		const offers = doc.offers.filter((o) => o.line_key === line.key && validOffer(o));
		for (const o of offers) vendors.set(vendorKey(o), o);
		const chosen = offers.find((o) => o.id === line.selected_offer);
		if (chosen && line.use_default_supplier) header.vendor = vendorKey(chosen);
		const quantities = line.splits?.length
			? offers.map((o) => line.splits.find((p) => p.offer_id === o.id)?.qty ?? "")
			: null;
		return { line, offers, quantities, id: line.use_default_supplier ? "" : chosen?.id || "" };
	});
	const current = (row) =>
		row.quantities
			? null
			: row.offers.find((o) => (row.id ? row.id === o.id : vendorKey(o) === header.vendor));
	function payload() {
		const choices = rows.map((row) => {
			if (row.quantities) {
				const { picks, error } = splitAllocation(row);
				if (error) throw Error(row.line.item_code + " · " + error);
				return {
					key: row.line.key,
					selected: true,
					splits: picks.map(({ line, offer }) => ({
						offer_id: offer.id,
						qty: line.qty,
					})),
				};
			}
			const offer = current(row);
			if (!offer)
				throw Error(
					t("请为每行选择有效报价", "Elige una cotización vigente para cada partida")
				);
			return { key: row.line.key, offer_id: offer.id, selected: true, use_default: !row.id };
		});
		return {
			name: doc.name,
			operation: "select",
			currency: (current(rows[0]) || rows[0].offers[0]).currency,
			rows: choices,
			quote_version: String(doc.modified),
			demand_revision: doc.demand_approval?.revision,
		};
	}
	function assign(indices, vendor) {
		const skipped = [];
		for (const index of indices) {
			const row = rows[index];
			const offer = row.offers.find((o) => vendorKey(o) === vendor);
			if (offer && !row.quantities) row.id = offer.id;
			else skipped.push(index);
		}
		return skipped;
	}
	function ratioPlan(indices, percentages, replace = false) {
		const rules = [...percentages].filter(([, p]) => p !== 0);
		const weights = rules.map(([, p]) => Math.round(p * 100));
		if (rules.some(([, p], i) => !(p > 0 && p <= 100) || weights[i] / 100 !== p))
			return {
				error: t(
					"比例最多填两位小数，范围为 0 至 100%。",
					"Usa porcentajes entre 0 y 100 con hasta dos decimales."
				),
			};
		if (
			rules.length < 2 ||
			new Set(rules.map(([key]) => vendors.get(key).supplier)).size !== rules.length
		)
			return {
				error: t(
					"请为至少两家供应商填写比例，每家只选一种币种。",
					"Asigna porcentajes a dos o más proveedores, con una moneda por proveedor."
				),
			};
		const total = weights.reduce((sum, p) => sum + p, 0) / 100;
		if (total !== 100)
			return {
				error: t(
					`当前合计 ${total}%，请调整到 100%。`,
					`Total actual: ${total} %. Ajusta al 100 %.`
				),
			};
		const changes = new Map(),
			skipped = new Map();
		let rounded = 0;
		for (const index of indices) {
			const row = rows[index];
			if (row.quantities && !replace) {
				skipped.set(index, t("已拆分，保留原分配", "Se conserva el reparto anterior"));
				continue;
			}
			const slots = rules.map(([key]) => row.offers.findIndex((o) => vendorKey(o) === key));
			if (slots.includes(-1)) {
				skipped.set(index, t("缺有效报价", "Falta oferta vigente"));
				continue;
			}
			const split = ratioQuantities(row.line, weights, rounded);
			if (!split) {
				skipped.set(
					index,
					t("数量或单位精度不足，无法按此比例拆分", "Cantidad o precisión insuficiente")
				);
				continue;
			}
			const quantities = row.offers.map(() => "");
			slots.forEach((slot, j) => (quantities[slot] = split.amounts[j]));
			changes.set(index, quantities);
			if (split.rounded) rounded++;
		}
		return { changes, skipped, rounded };
	}
	return { rows, header, vendors, current, payload, assign, ratioPlan };
}

function assignSuppliers(desk) {
	const sheet = supplierSheet(desk.doc);
	const { rows, header, current, vendors } = sheet;
	const { form, host, step, find, enable } = bulkPanel(t("选商", "Selección de proveedores"));
	const supplier = t("供应商", "Proveedor");
	const label = t("默认供应商", "Proveedor predeterminado");
	const search = t("搜索编码、物料、型号或颜色", "Buscar código, artículo, modelo o color");
	const all = t("全选当前结果", "Seleccionar resultados");
	const remaining = t("勾选剩余", "Marcar sin asignar");
	const variants = tradeColumns(desk.doc.purchase_type, desk.doc.lines);
	function editor({ line, offers, id, quantities, expanded }, i) {
		if (!quantities) {
			const select = bulkSelect(
				i,
				supplier + " " + (i + 1),
				[
					["", t("跟随默认", "Predeterminado")],
					...offers.map((o) => [
						o.id,
						o.supplier + " · " + money(o.rate, o.currency, 9),
					]),
				],
				id
			);
			const split =
				new Set(offers.map((o) => o.supplier)).size > 1
					? button("divide", t("拆分数量", "Dividir cantidad"), { key: i })
					: "";
			return `<div class="src-assign-choice">${select}${split}</div>`;
		}
		if (rows.length > 1 && !expanded) {
			const allocation = offers
				.map((o, j) =>
					quantities[j]
						? `<div>${esc(o.supplier)} · <b>${number(quantities[j])}</b></div>`
						: ""
				)
				.join("");
			return `<div class="src-assign-choice"><div>${allocation}</div>${button(
				"adjust",
				t("调整", "Ajustar"),
				{ key: i }
			)}</div>`;
		}
		const fields = offers
			.map(
				(o, j) => `<div class="src-share">
			<label for="share-${i}-${j}">${esc(o.supplier)}<small>${money(
					o.rate,
					o.currency,
					9
				)}</small></label>
			<input id="share-${i}-${j}" type="number" min="0" step="any" inputmode="decimal" class="form-control input-xs src-num"
				data-qty-part="${i}:${j}" aria-label="${esc(
					line.item_code + " · " + o.supplier + " · " + o.currency
				)}" placeholder="—" value="${esc(String(quantities[j]))}">
			${button("remainder", t("填剩余", "Completar"), { key: i + ":" + j })}
		</div>`
			)
			.join("");
		return (
			fields +
			`<div class="src-assign-choice"><strong data-balance aria-live="polite"></strong>
			${button("divide", t("改回整行选商", "Un solo proveedor"), { key: i })}</div>`
		);
	}
	const lines = rows.map((row, i) => {
		const { line } = row;
		return `<tr>
		<td><label><input type="checkbox" data-mark="${i}" aria-label="${esc(
			i + 1 + " · " + line.item_code
		)}">${i + 1}</label></td>
		<td>${itemLabel(line, variants)}<small class="text-warning" data-reason></small></td>${
			variants?.cells(i) || ""
		}<td class="src-num">${quantity(line)}</td>
		<td data-editor>${editor(row, i)}</td>
		<td class="src-num" data-total></td></tr>`;
	});
	const grid = table(
		[
			"",
			variants ? t("物料", "Artículo") : t("物料 / 规格", "Artículo / especificación"),
			...(variants?.headings || []),
			{ text: t("数量", "Cantidad"), numeric: true },
			supplier,
			{ text: t("未税小计", "Subtotal neto"), numeric: true },
		],
		lines,
		"src-assign"
	);
	const options = Array.from(vendors, ([id, o]) => [id, o.supplier + " · " + o.currency]);
	const ratioLabel = t("按比例分配", "Repartir por porcentaje");
	const ratioFields = options
		.map(
			([, name], i) => `<label><span title="${esc(name)}">${esc(name)}</span>
		<input type="number" min="0" max="100" step="0.01" inputmode="decimal" class="form-control input-xs src-num"
			data-percent="${i}" value="${options.length === 2 ? 50 : ""}" placeholder="0">%</label>`
		)
		.join("");
	const multiple = new Set([...vendors.values()].map((o) => o.supplier)).size > 1;
	const apply = t("应用到勾选行", "Asignar a marcadas");
	step(
		`<div class="src-assign-head">
			<input type="search" class="form-control input-sm" data-filter placeholder="${search}" aria-label="${search}">
			<label>${label}${bulkSelect(
			"top",
			label,
			[["", t("不设默认", "Sin predeterminado")], ...options],
			header.vendor
		)}</label>
		</div>
		<div class="src-assign-tools">
			<label><input type="checkbox" data-all>${all}</label>
			${button("remaining", remaining)}
			<span data-marked></span>
			${bulkSelect("batch", apply, [["", t("选择供应商", "Elegir proveedor")], ...options])}
			${button("assign", apply)}
			${button("ratio", ratioLabel, { extra: 'aria-expanded="false"' })}
		</div>
		<div class="src-ratio" hidden>
			<div class="src-ratio-fields">${ratioFields}</div>
			<div class="src-assign-tools">
				<label><input type="checkbox" data-replace>${t(
					"重新分配已拆分行",
					"Redistribuir partidas ya divididas"
				)}</label>
				<span data-plan role="status"></span>
				${button("distribute", t("应用比例", "Aplicar reparto"), { primary: true })}
			</div>
		</div>
		<small data-hint role="status"></small>
		${grid}<div data-split aria-live="polite"></div>`,
		t("保存选商方案", "Guardar selección"),
		() => desk.write("save_offers", sheet.payload(), form),
		null,
		{
			remaining: () => {
				if (filter.value) {
					filter.value = "";
					filter.oninput();
				}
				markVisible((i) => !rows[i].quantities && !current(rows[i]));
			},
			assign: () => applyMarked(),
			ratio: () => toggleRatio(),
			distribute: () => applyRatio(),
			adjust: (i) => editRow(i),
			divide: (i) => {
				const row = rows[i];
				row.quantities = row.quantities ? null : row.offers.map(() => "");
				editRow(i);
			},
			remainder: (key) => {
				const [i, j] = key.split(":");
				const row = rows[i];
				const qty = Number(
					(splitAllocation(row).remaining + Number(row.quantities[j])).toFixed(9)
				);
				if (qty <= 0) return;
				row.quantities[j] = qty;
				find(`[data-qty-part="${key}"]`).value = qty;
				updatePrices();
			},
		}
	);
	const boxes = [...host.querySelectorAll("[data-mark]")];
	const allBox = find("[data-all]"),
		batch = find('[data-choice="batch"]');
	const filter = find("[data-filter]"),
		rest = find('[data-act="remaining"]');
	const hints = find("[data-hint]"),
		summary = find("[data-split]");
	const defaultHint = t(
		"按住 Shift 可连续勾选。同一行有两家以上有效报价时可拆分数量，批量操作保留已拆分行。",
		"Usa Mayús para marcar un rango. Con dos o más proveedores puedes dividir la cantidad. La asignación por lote respeta el reparto."
	);
	const terms = rows.map(({ line }, i) => bulkMaterial(line, i).toLocaleLowerCase());
	let visible = boxes.map((_, i) => i),
		anchor = null;
	const marked = () => visible.filter((i) => boxes[i].checked);
	const ratioBox = find(".src-ratio"),
		ratioButton = find('[data-act="ratio"]');
	const reasons = [...host.querySelectorAll("[data-reason]")];
	const percents = [...ratioBox.querySelectorAll("[data-percent]")];
	const replace = find("[data-replace]"),
		distribute = find('[data-act="distribute"]');
	function previewRatio() {
		const percentages = options.map(([key], j) => [
			key,
			percents[j].validity.badInput ? NaN : Number(percents[j].value),
		]);
		const indices = marked();
		const hasSplit = indices.some((i) => rows[i].quantities);
		replace.closest("label").hidden = !hasSplit;
		if (!hasSplit) replace.checked = false;
		const plan = sheet.ratioPlan(indices, percentages, replace.checked);
		const count = plan.changes?.size || 0;
		distribute.disabled = !count;
		reasons.forEach((el, i) => {
			el.textContent = plan.skipped?.get(i) || "";
		});
		find("[data-plan]").textContent =
			plan.error ||
			t(
				`可分配 ${count} 行 · 保留 ${plan.skipped.size} 行`,
				`A repartir: ${count} · Sin cambios: ${plan.skipped.size}`
			);
		hints.textContent = plan.rounded
			? t(
					"不能整除时优先补给小数部分较大的一方，余数相同则轮流补。",
					"Se asignan los sobrantes por mayor residuo. En caso de empate se alternan los proveedores."
			  )
			: t(
					"每行独立分配，比例合计须为 100%。不参与的供应商可留空。",
					"Cada partida se reparte al 100 %. Deja en blanco los proveedores que no participan."
			  );
		return plan;
	}
	function toggleRatio() {
		ratioBox.hidden = !ratioBox.hidden;
		replace.checked = false;
		batch.hidden = !ratioBox.hidden;
		find('[data-act="assign"]').hidden = !ratioBox.hidden;
		ratioButton.textContent = ratioBox.hidden
			? ratioLabel
			: t("收起比例设置", "Ocultar porcentajes");
		ratioButton.setAttribute("aria-expanded", String(!ratioBox.hidden));
		updatePrices();
	}
	function applyRatio() {
		const { changes, skipped } = previewRatio();
		if (!changes?.size) return;
		for (const [i, quantities] of changes) {
			const row = rows[i];
			row.quantities = quantities;
			row.expanded = false;
			boxes[i].closest("tr").querySelector("[data-editor]").innerHTML = editor(row, i);
		}
		markVisible((i) => skipped.has(i));
		toggleRatio();
		hints.textContent = t(
			`已按比例分配 ${changes.size} 行，保留 ${skipped.size} 行。核对后保存选商方案。`,
			`Repartidas: ${changes.size}. Sin cambios: ${skipped.size}. Revisa y guarda la selección.`
		);
		for (const [i, reason] of skipped) reasons[i].textContent = reason;
	}
	function editRow(i) {
		const row = rows[i];
		row.expanded = true;
		const tr = boxes[i].closest("tr"),
			cell = tr.querySelector("[data-editor]");
		cell.innerHTML = editor(row, i);
		boxes[i].checked = false;
		updatePrices();
		cell.querySelector("input,select").focus();
	}
	function updateChecks(message = defaultHint) {
		const count = marked().length;
		allBox.disabled = !visible.length;
		allBox.checked = count > 0 && count === visible.length;
		allBox.indeterminate = count > 0 && count < visible.length;
		find("[data-marked]").textContent = t(
			`已勾选 ${count} / ${visible.length} 行`,
			`Marcadas: ${count} / ${visible.length}`
		);
		find('[data-act="assign"]').disabled = !count || !batch.value;
		hints.textContent = visible.length
			? message
			: t("没有符合条件的明细", "Sin coincidencias");
		ratioButton.disabled = ratioBox.hidden && (!multiple || !count);
		if (!ratioBox.hidden) previewRatio();
		else {
			for (const el of reasons) if (el.textContent) el.textContent = "";
			if (!multiple && count)
				hints.textContent = t(
					"请先为同一行录入两家供应商的有效报价，再按比例分配。",
					"Para repartir, registra ofertas vigentes de dos proveedores en la misma partida."
				);
		}
	}
	function markVisible(checked) {
		for (const i of visible) boxes[i].checked = checked(i);
		anchor = null;
		updateChecks();
	}
	function updatePrices() {
		const picks = [];
		let complete = 0,
			unassigned = 0;
		for (const [i, row] of rows.entries()) {
			const tr = boxes[i].closest("tr"),
				total = tr.querySelector("[data-total]");
			if (row.quantities) {
				const result = splitAllocation(row);
				const balance = tr.querySelector("[data-balance]");
				if (balance) {
					balance.textContent =
						result.error || t("已分配 ", "Asignado: ") + number(row.line.qty);
					balance.className = result.error ? "text-warning" : "text-success";
				}
				for (const [j, btn] of tr.querySelectorAll('[data-act="remainder"]').entries())
					btn.disabled =
						result.remaining === 0 ||
						result.remaining + Number(row.quantities[j]) <= 0;
				total.innerHTML = balance
					? row.offers
							.map(
								(o, j) =>
									`<div>${
										row.quantities[j] > 0
											? money(o.rate * row.quantities[j], o.currency)
											: "—"
									}</div>`
							)
							.join("")
					: result.picks
							.map((p) => money(p.offer.rate * p.line.qty, p.offer.currency))
							.join("<br>");
				if (!result.error) {
					picks.push(...result.picks);
					complete++;
				}
			} else {
				const offer = current(row);
				if (offer) {
					picks.push({ line: row.line, offer });
					complete++;
				} else unassigned++;
				tr.querySelector("select").value = row.id;
				total.textContent = offer ? money(offer.rate * row.line.qty, offer.currency) : "—";
			}
		}
		const count = t(
			`已选商 ${complete} / ${rows.length} 行`,
			`Asignadas: ${complete} / ${rows.length}`
		);
		summary.innerHTML = `<b>${count}</b>` + splitPreview(picks, true);
		rest.disabled = unassigned === 0;
		rest.textContent = remaining + " (" + unassigned + ")";
		enable(ratioBox.hidden && complete === rows.length);
		updateChecks();
	}
	function applyMarked() {
		const indices = marked();
		const skipped = new Set(sheet.assign(indices, batch.value));
		markVisible((i) => skipped.has(i));
		batch.value = "";
		updatePrices();
		if (skipped.size)
			hints.textContent = t(
				`已分配 ${indices.length - skipped.size} 行，仍勾选的 ${
					skipped.size
				} 行已拆分或缺少有效报价，保留原选择。`,
				`Asignadas: ${indices.length - skipped.size}. Las ${
					skipped.size
				} marcadas conservan su selección por reparto previo o por falta de oferta vigente.`
			);
	}
	filter.oninput = () => {
		const words = filter.value.trim().toLocaleLowerCase().split(/\s+/);
		visible = [];
		boxes.forEach((box, i) => {
			const match = words.every((w) => terms[i].includes(w));
			box.closest("tr").hidden = !match;
			box.checked = false;
			if (match) visible.push(i);
		});
		anchor = null;
		updateChecks();
	};
	host.addEventListener("click", ({ target, shiftKey }) => {
		if (target.dataset.mark == null) return;
		const index = Number(target.dataset.mark);
		if (shiftKey && anchor != null) {
			for (const i of visible)
				if (i >= Math.min(anchor, index) && i <= Math.max(anchor, index))
					boxes[i].checked = target.checked;
		}
		anchor = index;
		updateChecks();
	});
	host.oninput = ({ target }) => {
		if (target.dataset.percent != null) {
			if (percents.length === 2) {
				const rest = 100 - Number(target.value);
				percents[1 - Number(target.dataset.percent)].value =
					target.value && rest >= 0 && rest <= 100 ? Number(rest.toFixed(2)) : "";
			}
			return previewRatio();
		}
		if (!target.dataset.qtyPart) return;
		const [i, j] = target.dataset.qtyPart.split(":");
		rows[i].quantities[j] = target.validity.badInput ? NaN : target.value;
		updatePrices();
	};
	host.onchange = ({ target }) => {
		if (target === replace) return previewRatio();
		if (target === allBox) return markVisible(() => target.checked);
		if (target === batch) return updateChecks();
		const index = target.dataset.choice;
		if (index == null) return;
		if (index === "top") header.vendor = target.value;
		else rows[index].id = target.value;
		updatePrices();
	};
	updatePrices();
}
