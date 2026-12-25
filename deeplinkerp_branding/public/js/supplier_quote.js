/* The same requisition, comparison and approval from the Supplier Quotation entry point. */
(function (root) {
	"use strict";
	const service = "deeplinkerp_branding.services.";
	const t = (zh, es) => (/^es/i.test(frappe.boot.lang || frappe.lang) ? es : zh);
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const daily = t("日常报价", "Cotización general");
	const request = t("按需求报价", "Por requisición");
	const po = t("采购订单", "Orden de compra");
	const routes = {
		Production: "procurement-sourcing",
		Daily: "procurement-nonproduction",
		Trade: "procurement-trade",
		Projects: "procurement-project-requests",
		Service: "procurement-services",
	};
	const number = new Intl.NumberFormat("en-US", {
		minimumFractionDigits: 2,
		maximumFractionDigits: 2,
	}).format;
	const rateFormat = new Intl.NumberFormat("en-US", {
		minimumFractionDigits: 2,
		maximumFractionDigits: 9,
	}).format;
	const get = async (method, args) =>
		(await frappe.call({ method: service + method, type: "GET", args })).message;
	const button = (key, label, kind = "default") =>
		`<button type="button" class="btn btn-sm btn-${kind}" data-sq="${key}">${label}</button>`;
	const fact = (k, v) => (v ? `<span><small>${k}</small>${esc(v)}</span>` : "");
	const title = (row) => [row.folio || row.name, row.title].filter(Boolean).join(" · ");
	function sourceLink(row, label = title(row)) {
		return `<a href="/desk/${routes[row.purchase_type]}/${encodeURIComponent(row.name)}">${esc(
			label
		)}</a>`;
	}
	function facts(row, units) {
		return `<div class="sq-facts">
			${fact(t("需求 BU", "BU solicitante"), units[row.unit] || row.unit)}
			${fact(t("采购 BU", "BU de compras"), units[row.buying_unit] || row.buying_unit)}
			${fact(t("采购经办人", "Comprador"), (row.buyers || []).filter(Boolean).join(" · "))}
			${fact(t("签约公司", "Empresa contratante"), row.company)}
			${fact(t("需要日期", "Fecha requerida"), row.due_date)}</div>`;
	}

	function link(parent, options, filters, onchange, label) {
		const field = frappe.ui.form.make_control({
			parent,
			render_input: true,
			df: {
				fieldtype: "Link",
				fieldname: options.toLowerCase().replaceAll(" ", "_"),
				label,
				options,
				only_select: 1,
				get_query: () => ({ filters }),
				onchange() {
					this.last_value = this.get_input_value();
					return onchange();
				},
			},
			only_input: true,
		});
		const input = parent.querySelector("input");
		input.setAttribute("aria-label", label);
		input.placeholder = label;
		return field;
	}

	function priceSheet(panel, doc, options) {
		const { info = doc, units = {}, back } = options;
		const { lines } = doc;
		const columns = [];
		const priceLabel = t("未税单价", "Precio sin IVA");
		const gaps = lines.map((line) =>
			[
				!line.item_code && t("物料编码", "código"),
				!line.qty && t("数量", "cantidad"),
				!line.uom && t("单位", "unidad"),
			]
				.filter(Boolean)
				.join(t("、", ", "))
		);
		const incomplete = gaps.filter(Boolean).length;
		const complete = doc.actions.some((a) => ["correct_request", "confirm_item"].includes(a));
		const multi = lines.length > 1;
		const supplier = t("供应商", "Proveedor"),
			currency = t("币种", "Moneda");
		const amount = t("未税金额", "Importe sin IVA"),
			until = t("有效至", "Vigente hasta");
		const item = (line) => line.display_name || line.item_name || line.item_code;
		const spec = (line) =>
			[line.item_code, line.display_specification || line.specification]
				.filter(Boolean)
				.join(" · ");
		const search = t("筛选物料、编码或型号", "Filtrar artículo, código o modelo");
		const uniform = t("统一未税单价", "Precio único sin IVA");
		const precision = Math.min(doc.quote_precision ?? 9, 9);
		const qty = (line) => [line.qty, line.uom].filter(Boolean).join(" ");
		const heading = multi
			? t(`采购需求 · ${lines.length} 行`, `Requisición · ${lines.length} partidas`)
			: item(lines[0]);
		const ref =
			info.folio ||
			doc.source_ref?.business_id ||
			(info.purchase_type === "Trade" && info.title) ||
			doc.name;
		const backLabel = options.afterSave
			? t("返回列表", "Volver a la lista")
			: options.save
			? t("返回需求", "Volver a la requisición")
			: t("换需求", "Cambiar requisición");
		const head = (cells, kind) =>
			`<div class="sq-labels ${kind}">${cells
				.map((c) => `<span>${c}</span>`)
				.join("")}</div>`;
		panel.innerHTML = `<div class="sq-bar">${button("back", "‹ " + backLabel)}${sourceLink(
			info,
			ref
		)}</div>
			<div class="sq-title"><b>${esc(heading)}</b>${
			multi
				? ""
				: `<span>${esc(spec(lines[0]))}</span><strong>${esc(qty(lines[0]))}</strong>`
		}</div>
			${facts(info, units)}
			<div class="sq-bar sq-tools"><b>${t("供应商报价", "Cotizaciones")} · <span data-size></span></b>
				${button("refs", t("引用已有报价", "Usar cotización"))}
				${button("add", t("＋ 添加供应商", "＋ Agregar proveedor"), "primary")}</div>
			<div class="sq-bar sq-options" hidden>
				<div data-reference></div>
				${
					options.extra && doc.company && frappe.model.can_read("Supplier Quotation")
						? button("native", t("关联已提交的原单", "Vincular documento enviado"))
						: ""
				}
			</div>
			${
				incomplete
					? `<div class="sq-bar">${t(
							`${incomplete} 行资料不全，其余行可先报价。`,
							`Partidas incompletas: ${incomplete}. Puedes cotizar las demás.`
					  )}
				${sourceLink(
					info,
					complete
						? t("去采购需求补全", "Completar requisición")
						: t("查看采购需求", "Ver requisición")
				)}</div>`
					: ""
			}
			${
				multi
					? '<div class="sq-bar sq-tabs"></div>'
					: head([supplier, currency, priceLabel, amount, ""], "sq-single")
			}
			<div data-rows></div>
			<div class="sq-bar sq-settings"><span data-guide></span>
				${button("dates", t("设置有效期", "Definir vigencia"))}
				${options.extra ? button("terms", t("含交期及运杂费", "Con plazo y flete")) : ""}
				${
					options.extra &&
					doc.service &&
					doc.company &&
					frappe.model.can_read("Contract")
						? button("monthly", t("引用服务合同", "Usar contrato de servicios"))
						: ""
				}
				${
					options.copyInquiry && !doc.service
						? button("inquiry", t("复制询价清单", "Copiar lista para cotizar"))
						: ""
				}</div>
			<div class="sq-bar sq-total"><span data-count></span><span role="status"></span>
				<label hidden><input type="checkbox" data-remember> ${t(
					"记住本次匹配",
					"Recordar coincidencias"
				)}</label>
				${multi ? '<strong class="sq-subtotal"></strong>' : ""}
				${button("save", t("保存报价", "Guardar cotizaciones"), "primary")}</div>`;
		const find = (s) => panel.querySelector(s);
		const action = (key) => find(`[data-sq="${key}"]`);
		const save = action("save"),
			footer = find(".sq-total");
		const defaults = Object.values(doc.quote_defaults || {});
		const initial = (key) =>
			defaults.length &&
			defaults.every((d) => d[key] === defaults[0][key]) &&
			defaults[0][key];
		const initialCurrency = initial("currency") || doc.currency || "";
		const filled = (col) => col.cells.some((cell) => !cell.old && cell.input.value);
		const added = (col, i) => col.cells[i].input.value && !col.cells[i].old;
		const editable = (cell) => !cell.input.readOnly && !cell.input.disabled;
		let saving = false;
		let active;
		function focus(col) {
			active = col;
			if (!multi) return;
			for (const c of columns) {
				c.header.hidden = c !== col;
				c.tab.setAttribute("aria-pressed", String(c === col));
			}
			update();
		}
		function addColumn(saved) {
			const header = document.createElement("div");
			header.className = "sq-column";
			const col = { header, saved, source: null, batch: new Set() };
			const removeButton = saved
				? ""
				: `<button type="button" data-remove aria-label="${t(
						"移除供应商",
						"Quitar proveedor"
				  )}">×</button>`;
			const fields = `<div class="sq-inputs" ${
				saved ? "hidden" : ""
			}><div data-vendor></div><div data-currency></div></div>
				<div data-copied ${saved ? "" : "hidden"}>${
				saved ? esc(saved.supplier + " · " + saved.currency) : ""
			}</div>`;
			const date = `<label class="sq-expiry">${until}<input type="date" class="form-control" aria-label="${until}"></label>`;
			const cell = (
				i
			) => `<input class="form-control text-right" data-rate="${i}" type="number" min="0" step="any" inputmode="decimal" placeholder="—">
				<div class="sq-amount"></div>`;
			header.innerHTML =
				(multi
					? `<div class="sq-editor">${fields}${date}
				${
					options.importPrices && !doc.service
						? button("paste", t("粘贴报价表", "Pegar tabla"))
						: ""
				}${removeButton}</div>
				<div class="sq-fill">
					<input class="form-control" type="search" data-price-filter placeholder="${search}" aria-label="${search}">
					<small data-visible role="status"></small>
					<div class="sq-fill-actions">
						${button("undo", t("撤销上次填充", "Deshacer último llenado"), "link")}
						<label>${uniform}<input class="form-control text-right" type="number" data-fill-rate inputmode="decimal" min="0" step="any" placeholder="0.00"></label>
						${button("fill", "", "primary")}
					</div>
				</div>
				${head(
					[
						t("物料 / 规格", "Artículo / Especificación"),
						t("需求数量", "Cantidad"),
						priceLabel,
						amount,
					],
					"sq-line"
				)}
				${lines
					.map(
						(line, i) => `<div class="sq-line sq-cell">
					<div><b>${i + 1}. ${esc(item(line))}</b><small>${esc(spec(line))}</small>
					${gaps[i] ? `<small class="text-warning">${t("缺", "Falta ")}${gaps[i]}</small>` : ""}</div>
					<span>${esc(qty(line))}</span>${cell(i)}</div>`
					)
					.join("")}`
					: `<div class="sq-single sq-cell">${fields}${cell(
							0
					  )}${removeButton}${date}</div>`) +
				`<div class="sq-review" hidden>${t(
					"供应商或币种已换",
					"Cambió el proveedor o la moneda"
				)}
					${button("keep", t("确认沿用单价", "Conservar precios"))}</div>`;
			find("[data-rows]").append(header);
			const at = (s) => header.querySelector(s);
			col.review = at(".sq-review");
			col.review.querySelector("button").onclick = () => {
				col.bound = null;
				update();
			};
			col.until = at("input[type=date]");
			if (multi) {
				col.tab = document.createElement("button");
				col.tab.type = "button";
				col.tab.onclick = () => focus(col);
				find(".sq-tabs").append(col.tab);
			}
			col.cells = Array.from(header.querySelectorAll(".sq-cell"), (td, i) => {
				const old = saved?.byLine.get(lines[i].key);
				const input = td.querySelector("[data-rate]");
				if (old) {
					input.readOnly = true;
					input.value = old.rate;
					if (options.extra && !old.monthly) {
						const edit = document.createElement("button");
						edit.type = "button";
						edit.className = "btn btn-xs btn-default sq-edit";
						edit.textContent = t("修改", "Editar");
						edit.onclick = () => openTerms("revise", old.id);
						const group = document.createElement("div");
						group.className = "sq-rate-edit";
						input.replaceWith(group);
						group.append(input, edit);
					}
				} else if (gaps[i]) input.disabled = true;
				input.onpaste = (event) => paste(event, col, i);
				input.oninput = () => {
					col.batch.delete(input);
					update();
				};
				return { td, input, old, index: i, amount: td.querySelector(".sq-amount") };
			});
			col.visible = col.cells;
			col.until.disabled = col.cells.every((cell, i) => cell.old || gaps[i]);
			col.until.closest("label").hidden = col.until.disabled;
			col.import = at('[data-sq="paste"]');
			if (multi) bindFill(col, at);
			if (col.import)
				col.import.onclick = () => {
					const cells = col.visible;
					const rows = cells.map((cell) => ({ raw: cell.input.value }));
					options.importPrices(
						{ ...doc, lines: cells.map((c) => lines[c.index]) },
						col.name,
						col.unit,
						rows,
						(results) => {
							if (results.some((r, i) => r.changed && !editable(cells[i])))
								return frappe.msgprint(
									t(
										"请跳过已保存或资料不全的行。",
										"Omite las partidas guardadas o incompletas."
									)
								);
							results.forEach((r, i) => {
								if (!r.changed) return;
								const cell = cells[i];
								col.batch.delete(cell.input);
								cell.input.value = r.raw;
								cell.alias = r.alias;
								cell.vendor = col.name;
							});
							update();
						}
					);
				};
			columns.push(col);
			active ||= col;
			col.supplier = () => col.source?.supplier || saved?.supplier || col.vendor.get_value();
			col.currency = () => col.source?.currency || saved?.currency || col.money.get_value();
			if (!saved) {
				col.vendor = link(
					at("[data-vendor]"),
					"Supplier",
					{ disabled: 0 },
					update,
					supplier
				);
				col.money = link(
					at("[data-currency]"),
					"Currency",
					{ enabled: 1 },
					update,
					t("币种", "Moneda")
				);
				col.money.set_value(columns.at(-2)?.currency() || initialCurrency);
				at("[data-remove]").onclick = () => {
					if (filled(col))
						frappe.confirm(
							t(
								"移除供应商会清空其未保存的单价，继续吗？",
								"Se perderán los precios sin guardar de este proveedor. ¿Continuar?"
							),
							() => remove(col)
						);
					else remove(col);
				};
			}
			if (multi) header.hidden = col !== active;
			return col;
		}
		function bindFill(col, at) {
			const filter = at("[data-price-filter]"),
				price = at("[data-fill-rate]");
			const fill = at('[data-sq="fill"]'),
				undo = at('[data-sq="undo"]');
			const scope = at("[data-visible]"),
				actions = at(".sq-fill-actions");
			const first = col.cells.find(editable);
			if (first)
				first.input.placeholder = t("可粘贴 Excel 单价列", "Pegar columna de Excel");
			filter.oninput = () => {
				const q = filter.value.trim().toLowerCase();
				col.visible = col.cells.filter(({ td, index }) => {
					const line = lines[index];
					td.hidden = ![item(line), spec(line)].join(" ").toLowerCase().includes(q);
					return !td.hidden;
				});
				col.refreshFill();
			};
			const blanks = () =>
				col.visible.filter(
					(c) => editable(c) && !c.input.value && !c.input.validity.badInput
				);
			col.refreshFill = () => {
				actions.hidden = !!col.source || col.until.disabled;
				scope.textContent = filter.value
					? t(
							`显示 ${col.visible.length} / ${lines.length} 行`,
							`Visibles: ${col.visible.length} / ${lines.length}`
					  )
					: "";
				const count = blanks().length;
				fill.textContent = count
					? t(`填入空白 · ${count} 行`, `Llenar vacíos · ${count}`)
					: t("无空白行", "Sin vacíos");
				fill.disabled = !count || !col.review.hidden || loading;
				undo.hidden = !col.batch.size;
				if (col.import)
					col.import.disabled = !col.name || !col.unit || !col.visible.some(editable);
			};
			price.oninput = () => price.setCustomValidity("");
			price.onpaste = (event) => paste(event, col);
			price.onkeydown = (e) => {
				if (e.key !== "Enter" || e.isComposing) return;
				e.preventDefault();
				fill.click();
			};
			fill.onclick = () => {
				if (fill.disabled) return;
				const n = price.valueAsNumber;
				if (!(n > 0 && n < 1e12) || Number(n.toFixed(precision)) !== n) {
					price.setCustomValidity(
						t(
							`请输入正数单价，最多 ${precision} 位小数。`,
							`Ingresa un precio positivo con hasta ${precision} decimales.`
						)
					);
					price.reportValidity();
					return;
				}
				col.batch.clear();
				for (const cell of blanks()) {
					cell.input.value = price.value;
					col.batch.add(cell.input);
				}
				price.value = "";
				update();
			};
			undo.onclick = () => {
				for (const input of col.batch) input.value = "";
				col.batch.clear();
				update();
			};
		}
		function remove(col) {
			col.header.remove();
			col.tab?.remove();
			columns.splice(columns.indexOf(col), 1);
			if (!columns.length) addColumn();
			focus(active === col ? columns[0] : active);
			update();
		}
		function applySource(col, quote) {
			col.source = quote;
			const banner = col.header.querySelector("[data-copied]");
			banner.hidden = !quote && !col.saved;
			col.until.closest("label").hidden = !!quote;
			col.header.querySelector(".sq-inputs").hidden = !!quote || !!col.saved;
			if (quote) {
				banner.innerHTML = `<b>${esc(quote.supplier)} · ${esc(quote.currency)}</b>
					<a href="/desk/supplier-quotation/${encodeURIComponent(quote.name)}">${esc(quote.name)}</a>
					${fact(t("有效至", "Vigente hasta"), quote.valid_until)}
					${button("reset", t("取消引用", "Quitar referencia"))}`;
				banner.querySelector("button").onclick = () => applySource(col, null);
			} else if (col.saved)
				banner.textContent = col.saved.supplier + " · " + col.saved.currency;
			col.cells.forEach(({ input, old }, i) => {
				if (old || gaps[i]) return;
				const price = quote?.prices[lines[i].key];
				input.value = price?.rate || "";
				input.readOnly = !!quote;
				input.disabled = !!quote && !price;
			});
			update();
		}
		const references = find(".sq-options");
		const reference = link(
			find("[data-reference]"),
			"Supplier Quotation",
			{ docstatus: 1, ...(doc.company ? { company: doc.company } : {}) },
			copy,
			t("引用日常报价", "Usar cotización general")
		);
		action("refs").onclick = () => {
			references.hidden = !references.hidden;
			if (!references.hidden) references.querySelector("input").focus();
		};
		let loading = false;
		async function copy() {
			const quotation = reference.get_value();
			if (!quotation || loading) return;
			loading = true;
			update();
			try {
				const quote = await get("supplier_quote.reference", { name: doc.name, quotation });
				if (quotation !== reference.get_value() || !save.isConnected) return;
				const existing = columns.find(
					(c) => c.name === quote.supplier && c.unit === quote.currency
				);
				if (existing && (filled(existing) || existing.source))
					return frappe.msgprint(
						t(
							"此供应商已有未保存报价。",
							"Este proveedor ya tiene precios sin guardar."
						)
					);
				if (
					!lines.some(
						(line, i) => !existing?.cells[i].old && !gaps[i] && quote.prices[line.key]
					)
				)
					return frappe.msgprint(
						t(
							"没有可引用的空行，请核对物料、规格、单位和数量。",
							"No hay precios para copiar. Revisa artículo, especificación, unidad y cantidad."
						)
					);
				const col =
					existing ||
					columns.find((c) => !c.saved && !c.name && !filled(c)) ||
					addColumn();
				applySource(col, quote);
				focus(col);
				references.hidden = true;
			} finally {
				loading = false;
				reference.set_value("");
				update();
			}
		}
		function paste(event, col, start) {
			const text = event.clipboardData
				.getData("text/plain")
				.replace(/\r\n?/g, "\n")
				.replace(/\n$/, "");
			if (!/[\t\n]/.test(text)) return;
			event.preventDefault();
			const changes = [];
			if (text.includes("\t"))
				return frappe.msgprint(
					t("请只粘贴一列单价。", "Pega una sola columna de precios.")
				);
			if (start == null)
				return frappe.msgprint(
					t(
						"整列单价请粘贴到第一行物料的未税单价格。",
						"Pega la columna en el precio de la primera partida."
					)
				);
			const offset = multi ? col.visible.indexOf(col.cells[start]) : columns.indexOf(col);
			for (const [r, row] of text.split("\n").entries()) {
				const price = row.trim();
				if (!price) continue;
				const cell = multi ? col.visible[offset + r] : columns[offset + r]?.cells[0];
				if (!cell || !editable(cell) || !/^\d+(\.\d+)?$/.test(price) || Number(price) <= 0)
					return frappe.msgprint(
						t(
							"请按表格顺序粘贴正数单价，跳过缺资料或已有报价的格子。",
							"Pega precios positivos en orden y omite las celdas bloqueadas."
						)
					);
				changes.push([cell.input, price]);
			}
			for (const [input, value] of changes) {
				col.batch.delete(input);
				input.value = value;
			}
			update();
		}
		function update() {
			let count = 0,
				error = "",
				matches = 0;
			const seen = new Set(),
				guide = [];
			for (const [j, col] of columns.entries()) {
				col.total = col.count = 0;
				col.unit = col.currency();
				col.name = col.supplier();
				const key = JSON.stringify([col.name, col.unit]);
				if (!filled(col) || col.source || col.saved) col.bound = null;
				else if (col.name && col.unit) col.bound ||= key;
				col.review.hidden = !col.bound || col.bound === key;
				if (!col.review.hidden)
					error = t(
						"请核对变更后的单价",
						"Revisa los precios al cambiar de proveedor o moneda"
					);
				if (col.name && col.unit) {
					if (seen.has(key))
						error = t("供应商和币种不能重复", "No repitas el proveedor y la moneda");
					seen.add(key);
				} else if (filled(col))
					error ||= t(
						`请补齐第 ${j + 1} 家的供应商和币种`,
						`Completa proveedor y moneda: ${j + 1}`
					);
			}
			lines.forEach((line, i) => {
				const low = new Map();
				for (const col of columns) {
					const { input } = col.cells[i];
					const rate = input.valueAsNumber;
					if (input.validity.badInput || (input.value && !(rate > 0)))
						error ||= t("单价须大于零", "El precio debe ser positivo");
					if (!(rate > 0) || !col.unit || !col.name || !col.review.hidden) continue;
					const range = low.get(col.unit) || { n: 0, min: Infinity, max: 0 };
					range.n++;
					range.max = Math.max(range.max, rate);
					range.min = Math.min(range.min, rate);
					low.set(col.unit, range);
				}
				if (!multi)
					for (const [unit, range] of low) {
						if (range.n > 1)
							guide.push(
								`${unit} · ${t("最低单价", "Precio mínimo")} ${rateFormat(
									range.min
								)} · ${t("差价", "Diferencia")} ${rateFormat(
									range.max - range.min
								)}`
							);
					}
				for (const [j, col] of columns.entries()) {
					const { td, input, amount, old } = col.cells[i];
					const price = input.valueAsNumber;
					const active =
						price > 0 && !!col.unit && !!col.name && !gaps[i] && col.review.hidden;
					const range = low.get(col.unit);
					const cents =
						price > 0 ? Math.round((price * line.qty + Number.EPSILON) * 100) : 0;
					const label = `${col.name || j + 1} · ${i + 1}`;
					input.setAttribute("aria-label", `${priceLabel} · ${label}`);
					td.classList.toggle("sq-low", !!active && range.n > 1 && price === range.min);
					amount.textContent =
						price > 0 ? `${col.unit || ""} ${number(cents / 100)}` : "—";
					if (old?.valid_until) amount.textContent += " · " + old.valid_until;
					if (added(col, i)) count++;
					if (price > 0) col.count++;
					if (col.cells[i].alias && col.cells[i].vendor === col.name && added(col, i))
						matches++;
					col.total += cents;
				}
			});
			if (multi)
				for (const [j, col] of columns.entries()) {
					col.refreshFill();
					col.tab.textContent = [
						col.name || supplier + " " + (j + 1),
						col.unit,
						`${col.count}/${lines.length}`,
					]
						.filter(Boolean)
						.join(" · ");
					col.tab.setAttribute("aria-pressed", String(col === active));
				}
			if (multi)
				find(".sq-subtotal").textContent = active.count
					? `${t("当前供应商未税小计", "Subtotal del proveedor sin IVA")}\u3000${
							active.unit
					  } ${number(active.total / 100)}`
					: "";
			find("[data-guide]").textContent =
				guide.join("\u3000") ||
				(multi && columns.length > 1
					? t("绿色为同币种最低单价", "En verde, el menor precio por moneda")
					: "");
			find("[data-size]").textContent = columns.length;
			find("[data-count]").textContent = t(
				`新增 ${count} 个报价 · 保存后另行选商`,
				`Precios nuevos: ${count} · La selección se realiza después de guardar`
			);
			find("[data-remember]").parentElement.hidden = !matches;
			footer.querySelector('[role="status"]').textContent = error;
			save.disabled = !!error || saving || loading || !count;
		}
		const leave = (next) =>
			columns.some(filled)
				? frappe.confirm(
						t(
							"放弃未保存的报价并返回？",
							"¿Volver y descartar los precios sin guardar?"
						),
						next
				  )
				: next();
		action("back").onclick = () => leave(back);
		if (options.detail) {
			for (const anchor of panel.querySelectorAll(".sq-bar a"))
				anchor.onclick = (event) => {
					event.preventDefault();
					leave(options.detail);
				};
		}
		action("dates").onclick = () => {
			const open = find("[data-rows]").classList.toggle("sq-dates");
			action("dates").textContent = open
				? t("收起有效期", "Ocultar vigencia")
				: t("设置有效期", "Definir vigencia");
		};
		if (action("inquiry"))
			action("inquiry").onclick = () => options.copyInquiry(lines, active.unit);
		function openTerms(key, id) {
			if (columns.some(filled))
				return frappe.msgprint(
					t(
						"请先保存或清空已填的价格。",
						"Primero guarda o borra los precios capturados."
					)
				);
			return options.extra(key, id);
		}
		for (const key of ["terms", "native", "monthly"]) {
			if (!action(key)) continue;
			action(key).onclick = () => openTerms(key);
		}
		action("add").onclick = () => {
			const col = addColumn();
			focus(col);
			update();
			col.header.querySelector("[data-vendor] input").focus();
		};
		const saved = new Map();
		for (const offer of doc.offers) {
			const { supplier, currency } = offer,
				key = JSON.stringify([supplier, currency]);
			if (!saved.has(key)) saved.set(key, { supplier, currency, byLine: new Map() });
			saved.get(key).byLine.set(offer.line_key, offer);
		}
		for (const group of saved.values()) addColumn(group);
		if (!columns.length) {
			const col = addColumn();
			if (initial("supplier")) col.vendor.set_value(initial("supplier"));
		}
		update();
		save.onclick = async () => {
			update();
			if (save.disabled) return;
			const rows = [];
			for (const col of columns) {
				const { name: supplier, unit: currency, source } = col;
				col.cells.forEach(({ input, alias, vendor }, i) => {
					if (!added(col, i)) return;
					const key = lines[i].key;
					const previous = doc.inactive_offers.find(
						(o) =>
							o.line_key === key &&
							o.supplier === supplier &&
							o.currency === currency
					)?.id;
					rows.push({
						key,
						supplier,
						currency,
						rate: input.value,
						previous,
						...(alias && vendor === supplier && find("[data-remember]").checked
							? { ...alias, remember: true }
							: {}),
						price_source: source?.name,
						valid_until: source ? source.valid_until : col.until.value || null,
					});
				});
			}
			panel.inert = saving = save.disabled = true;
			try {
				const args = {
					name: doc.name,
					operation: "quote",
					currency: rows[0].currency,
					rows,
					demand_revision: doc.demand_approval?.revision,
					quote_version: String(doc.modified),
				};
				if (options.save) return await options.save(args);
				const result = await frappe.call({
					method: service + "procurement_sourcing_bulk.save_offers",
					freeze: true,
					args,
				});
				if (result.message?.name !== doc.name || !save.isConnected) return;
				frappe.show_alert({
					message: t("已保存到采购需求", "Guardado en la requisición"),
					indicator: "green",
				});
				if (options.afterSave) return options.afterSave(result.message);
				panel.innerHTML = `<div class="sq-bar">${sourceLink(info)}${button(
					"next",
					t("继续报价", "Seguir cotizando")
				)}</div>`;
				find('[data-sq="next"]').onclick = back;
				frappe.set_route(routes[doc.purchase_type], doc.name);
			} finally {
				panel.inert = saving = false;
				if (save.isConnected) update();
			}
		};
	}

	async function worklist(list) {
		const main = list.page.main[0];
		let panel = main.querySelector(".sq-worklist");
		// A native list refresh can run while a buyer is typing prices.
		if (panel?.querySelector('[data-sq="save"]')) return;
		if (!panel) {
			panel = document.createElement("section");
			panel.className = "sq-head sq-worklist";
			panel.dataset.tab = "pending";
			main.prepend(panel);
		}
		const filters = JSON.stringify(list.get_filters_for_args());
		if (filters !== "[]" && filters !== list.sqFilters) panel.dataset.tab = "native";
		list.sqFilters = filters;
		const current = () => panel.isConnected && !panel.querySelector('[data-sq="save"]');
		if (!panel.hasChildNodes()) panel.textContent = t("加载中…", "Cargando…");
		try {
			const data = await get("supplier_quote.choices", { worklist: 1 });
			if (!current()) return;
			if (!data.worklist) {
				main.classList.remove("sq-active");
				panel.remove();
				return;
			}
			pick(panel, current, data, list, panel.querySelector('input[type="search"]')?.value);
		} catch {
			if (!current()) return;
			panel.innerHTML = button(
				"retry",
				t("需求读取失败，重试", "Error al cargar las requisiciones. Reintentar")
			);
			panel.firstElementChild.onclick = () => worklist(list);
		}
	}

	function pick(panel, current, { requests, units }, board, query) {
		if (!board && !requests.length) {
			panel.textContent = t(
				"暂无分配给你的可报价需求。",
				"No tienes requisiciones disponibles para cotizar."
			);
			return;
		}
		const search = t("物料、单号、供应商或 BU", "Artículo, folio, proveedor o BU");
		const quoted = requests.filter((row) => row.quoted).length;
		const tabs =
			button("pending", t("待报价", "Por cotizar") + " · " + (requests.length - quoted)) +
			button("quoted", t("已报价", "Cotizadas") + " · " + quoted) +
			button("native", t("报价单列表", "Documentos"));
		panel.innerHTML = `<div class="sq-bar sq-nav">${
			board ? tabs : `<b>${t("选择采购需求", "Elegir requisición")} · ${requests.length}</b>`
		}
			<input type="search" class="form-control" aria-label="${search}" placeholder="${search}"></div>
			<div class="sq-list"></div>`;
		const list = panel.lastElementChild,
			input = panel.querySelector("input");
		const nav = panel.firstElementChild;
		input.value = query || "";
		for (const tab of nav.querySelectorAll("button"))
			tab.onclick = () => {
				panel.dataset.tab = tab.dataset.sq;
				show();
			};
		function show() {
			list.oninput = null;
			nav.hidden = false;
			const tab = panel.dataset.tab;
			if (board) {
				const native = tab === "native";
				for (const b of nav.querySelectorAll("button"))
					b.setAttribute("aria-pressed", String(b.dataset.sq === tab));
				panel.parentElement.classList.toggle("sq-active", !native);
				list.hidden = input.hidden = native;
				if (native) return board.set_result_height();
			}
			const q = input.value.trim().toLowerCase();
			const rows = requests
				.map((row, i) => {
					if (board && row.quoted !== (tab === "quoted")) return "";
					const owner = units[row.unit] || row.unit || row.company;
					const buyer = [units[row.buying_unit] || row.buying_unit, ...row.buyers]
						.filter(Boolean)
						.join(" · ");
					const items = row.item_preview || [];
					const hit = items.find((l) =>
						[l.item_name, l.item_code, l.specification]
							.join(" ")
							.toLowerCase()
							.includes(q)
					);
					const suppliers = (row.suppliers || []).join(" · ");
					if (
						!hit &&
						q &&
						![title(row), row.name, row.company, owner, buyer, suppliers]
							.join(" ")
							.toLowerCase()
							.includes(q)
					)
						return "";
					const item = hit || items[0];
					const ref =
						row.folio || (row.title !== item?.item_name && row.title) || row.name;
					const missing = row.missing_count
						? `<small>${t(
								`${row.missing_count} 行待补`,
								`Faltan ${row.missing_count}`
						  )}</small>`
						: "";
					const label = row.quoted
						? t("查看报价", "Ver precios")
						: board && !row.can_quote
						? t("待补资料", "Faltan datos")
						: row.quoted_count
						? t("继续报价", "Continuar")
						: t("报价", "Cotizar");
					return `<button class="sq-row" type="button" data-index="${i}">
					<span title="${esc(title(row))}"><b>${esc(item?.item_name || item?.item_code || row.title)}</b>
						<small>${esc(
							[ref, item?.item_code, item?.specification].filter(Boolean).join(" · ")
						)}</small></span>
					<span><b>${esc(owner)}</b><small title="${esc(suppliers || buyer)}">${esc(
						suppliers || buyer
					)}</small></span>
					<span>${esc(row.due_date || "—")}</span><span>${row.quoted_count || 0} / ${
						row.line_count
					}${missing}</span>
					<span class="sq-action">${label} ›</span></button>`;
				})
				.join("");
			const empty = q
				? t("没有匹配的需求", "Sin resultados")
				: tab === "quoted"
				? t("暂无已报价需求", "No hay requisiciones cotizadas")
				: t("暂无待报价需求", "No hay requisiciones por cotizar");
			list.innerHTML = rows
				? `<div class="sq-row sq-labels"><span>${t(
						"物料 / 需求",
						"Artículo / Requisición"
				  )}</span>
				<span>${t("BU / 公司", "BU / Empresa")}</span><span>${t("需要日期", "Fecha requerida")}</span>
				<span>${t("已报价行", "Cotizadas")}</span><span>${t("操作", "Acción")}</span></div>` + rows
				: `<div class="text-muted sq-empty">${empty}</div>`;
		}
		input.oninput = show;
		show();
		let loading = false;
		list.onclick = async (event) => {
			const item = event.target.closest("button.sq-row[data-index]");
			if (!item || loading) return;
			const row = requests[item.dataset.index];
			if (board && !row.can_quote)
				return frappe.set_route(routes[row.purchase_type], row.name);
			loading = true;
			try {
				const doc = await get("procurement_sourcing.get_request", { name: row.name });
				if (!current() || !item.isConnected || list.hidden) return;
				if (doc.name !== row.name || !doc.actions.includes("save_offer"))
					return frappe.msgprint(
						t(
							"需求已变更，请刷新后重选。",
							"La requisición cambió. Actualiza y vuelve a elegir."
						)
					);
				nav.hidden = true;
				priceSheet(list, doc, {
					info: row,
					units,
					back: show,
					afterSave:
						board &&
						((saved) => {
							panel.dataset.tab = saved.coverage === "full" ? "quoted" : "pending";
							list.replaceChildren();
							board.last_args = null;
							return board.refresh();
						}),
				});
				frappe.utils.scroll_page_to_top?.();
			} finally {
				loading = false;
			}
		};
	}

	function linked(container, { requests, units, orders }) {
		container.innerHTML =
			requests
				.map(
					(row) =>
						`<div>${
							row.reference ? t("引用单价", "Precios de referencia") + " · " : ""
						}${sourceLink(row)}${facts(row, units)}</div>`
				)
				.join("") +
			(orders.length
				? `<div class="sq-bar"><b>${po}</b>${orders
						.map(
							(o) =>
								`<a href="/desk/purchase-order/${encodeURIComponent(
									o.name
								)}">${esc(o.name)} · ${
									[
										t("草稿", "Borrador"),
										t("已提交", "Enviada"),
										t("已取消", "Cancelada"),
									][o.docstatus]
								}</a>`
						)
						.join("")}</div>`
				: `<span class="text-muted">${t(
						"选商审批后生成的采购订单会显示在这里。",
						"Aquí aparecerán las órdenes creadas tras aprobar la selección."
				  )}</span>`);
	}

	root.DeepLinkSupplierQuote = (frm) => {
		const doc = frm.doc;
		if (frm.sqView?.doc === doc && frm.is_new()) {
			frm.sqView.refresh();
			return;
		}
		frm.sqView?.remove();
		const header = document.createElement("div");
		header.className = "sq-head";
		frm.body.before(header);
		const empty =
			frm.is_new() &&
			!doc.amended_from &&
			!doc.supplier &&
			!doc.items?.some((row) => row.item_code) &&
			frappe.model.can_create("Purchase Order");
		let demand = empty;
		let full =
			!!doc.amended_from ||
			!doc.naming_series ||
			!!(doc.taxes?.length || doc.discount_amount || doc.pricing_rules?.length);
		const choose = empty
			? button("demand", request) +
			  button("daily", daily) +
			  `<span class="text-muted" data-daily-hint>${t(
					"提交后，可在「按需求报价」中引用单价。",
					"Al enviar, podrás usar los precios en «Por requisición»."
			  )}</span>`
			: `<b>${t("供应商报价", "Cotización de proveedor")}</b>`;
		header.innerHTML = `<div class="sq-bar sq-nav">${choose}${button("full", "")}</div>
			<div class="sq-context"></div>`;
		const panel = header.lastElementChild;
		const control = (key) => header.querySelector(`[data-sq="${key}"]`);
		const current = () => frm.doc === doc && header.isConnected;
		function refresh() {
			frm.$wrapper.toggleClass("sq-demand", demand);
			frm.body.toggleClass("sq-simple", !demand && !full);
			if (demand) frm.disable_save();
			else if (frm.sqView.disabled) frm.enable_save();
			frm.sqView.disabled = demand;
			if (!demand && !full) {
				frm.layout.tabs[0]?.tab_link.find(".nav-link:not(.active)").tab("show");
				const section = frm.fields_dict.currency_and_price_list;
				if (section?.is_collapsed()) section.collapse(false);
			}
			if (empty) {
				control("demand").setAttribute("aria-pressed", String(demand));
				control("daily").setAttribute("aria-pressed", String(!demand));
				header.querySelector("[data-daily-hint]").hidden = demand;
				panel.hidden = !demand;
			}
			control("full").hidden = demand;
			control("full").textContent = full
				? t("精简表单", "Vista básica")
				: t("更多字段", "Más campos");
		}
		frm.sqView = {
			doc,
			refresh,
			remove() {
				header.remove();
				frm.body.removeClass("sq-simple");
				frm.$wrapper.removeClass("sq-demand");
				if (this.disabled) frm.enable_save();
			},
		};
		control("full").onclick = () => {
			full = !full;
			refresh();
		};
		function load() {
			panel.textContent = t("加载中…", "Cargando…");
			const task = empty
				? get("supplier_quote.choices").then(
						(data) => current() && pick(panel, current, data)
				  )
				: get("supplier_quote.links", { name: doc.name }).then((data) => {
						if (!current()) return;
						linked(panel, data);
						if (data.requests.some((row) => !row.reference))
							frm.remove_custom_button(__("Purchase Order"), __("Create"));
				  });
			task.catch(() => {
				if (!current()) return;
				panel.innerHTML = button(
					"retry",
					t("加载失败，重试", "Error al cargar. Reintentar")
				);
				control("retry").onclick = load;
			});
		}
		if (empty) {
			control("demand").onclick = () => {
				demand = true;
				refresh();
				if (!panel.hasChildNodes()) load();
			};
			control("daily").onclick = () => {
				demand = false;
				refresh();
			};
		}
		refresh();
		if (demand || !frm.is_new()) load();
	};
	root.DeepLinkSupplierQuote.edit = priceSheet;
	root.DeepLinkSupplierQuote.worklist = worklist;
})(globalThis);
