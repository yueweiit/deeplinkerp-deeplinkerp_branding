/* Shared work surface for the two sides of demand approval. All persistence stays on the Desk writer. */
function canCode(doc) {
	return (
		doc &&
		!doc.service &&
		(doc.lines.some((l) => l.editing) ||
			(doc.lines.some((l) => l.key && !l.item_code) &&
				(doc.actions.includes("continue_purchase") ||
					(doc.demand_approval &&
						doc.actions.some((a) =>
							["correct_request", "confirm_item"].includes(a)
						)))))
	);
}

function bulkPanel(title) {
	const form = new frappe.ui.Dialog({ title, size: "extra-large", fields: [info("")] });
	const host = form.fields_dict.context.$wrapper[0];
	host.classList.add("dlp-sourcing", "src-bulk");
	form.$wrapper.addClass("src-bulk-modal");
	const find = (s) => host.querySelector(s);
	let busy = false;
	function step(html, label, confirm, back, actions = {}) {
		form.clear_alert();
		host.innerHTML = html;
		host.onchange = host.oninput = host.onpaste = null;
		host.onclick = (e) => {
			const control = e.target.closest("[data-act]");
			if (!busy && control) actions[control.dataset.act]?.(control.dataset.key);
		};
		form.set_secondary_action_label(back ? t("返回", "Volver") : t("取消", "Cancelar"));
		form.set_secondary_action(back || (() => form.hide()));
		form.set_primary_action(label, async () => {
			if (busy) return;
			busy = true;
			form.clear_alert();
			form.disable_primary_action();
			try {
				await confirm();
			} catch (e) {
				form.set_alert(esc(e instanceof Error ? e.message : failed), "warning");
			} finally {
				busy = false;
				form.enable_primary_action();
			}
		}).prop("disabled", false);
	}
	form.show();
	return {
		form,
		host,
		find,
		step,
		enable: (valid) => form.get_primary_btn().prop("disabled", !valid),
	};
}

function bulkSelect(key, label, choices, value = "") {
	return `<select class="form-control input-xs" data-choice="${key}" aria-label="${esc(
		label
	)}">${choices
		.map(
			([id, text]) =>
				`<option value="${esc(id)}"${
					String(id) === String(value) ? " selected" : ""
				}>${esc(text)}</option>`
		)
		.join("")}</select>`;
}

function bulkMaterial(line, i) {
	const { name, code, qty, unit, spec } = quoteMaterial(line);
	return [`${i + 1}.`, code, name, spec, number(qty) + " " + unit].filter(Boolean).join(" · ");
}

function pasteStep(panel, label, hint, text, preview, back) {
	panel.step(
		`<div class="src-bar"><b>${esc(label)}</b></div><textarea rows="8" class="form-control"
		spellcheck="false" aria-label="Excel" placeholder="${esc(hint)}"></textarea><small>${esc(
			hint
		)}</small>`,
		t("预览匹配", "Revisar coincidencias"),
		() => preview(panel.find("textarea").value),
		back
	);
	const input = panel.find("textarea");
	input.value = text;
	input.focus();
}

async function copyInquiry(lines, currency) {
	const content = inquirySheet(lines, currency);
	try {
		await navigator.clipboard.writeText(content);
		frappe.show_alert({ message: t("已复制询价清单", "Lista copiada"), indicator: "green" });
	} catch {
		const dialog = new frappe.ui.Dialog({
			title: t("复制询价清单", "Copiar lista para cotizar"),
			fields: [
				{
					fieldtype: "Small Text",
					fieldname: "sheet",
					label: t("全选后复制", "Selecciona y copia"),
					default: content,
				},
			],
		});
		dialog.show();
		dialog.fields_dict.sheet.$input[0].select();
	}
}

function importPrices(doc, supplier, currency, rows, apply) {
	const panel = bulkPanel(t("粘贴供应商报价", "Pegar cotización"));
	panel.name = doc.name;
	pastePrices(panel, doc.lines, { supplier, rows }, currency, doc.quote_precision, () => {
		if (rows.some((r) => r.changed)) apply(rows);
		panel.form.hide();
	});
}
function pastePrices(panel, lines, col, currency, precision, grid, initial = "") {
	const { step, find, host, enable } = panel;
	let data,
		raw = initial,
		unmatched = false;
	const supplier = col.supplier + " · " + currency;
	const edit = () =>
		pasteStep(
			panel,
			supplier,
			t(
				"按需求顺序粘贴单价列，或粘贴带编码、名称、规格、单位和未税单价的表格。",
				"Pega una columna de precios en orden o una tabla con código, nombre, especificación, unidad y precio sin IVA."
			),
			raw,
			preview,
			grid
		);
	async function preview(text) {
		raw = text;
		data = quoteSheet(text, lines.length, currency, precision);
		const aliases = data.filter((r) => !r.error && r.name && r.spec);
		if (aliases.length) {
			const matches = await groupApi("procurement_sourcing_bulk.find_matches", {
				name: panel.name,
				supplier: col.supplier,
				rows: aliases.map(({ name, spec }) => ({ name, spec })),
			});
			aliases.forEach((r, i) => {
				r.remembered = matches[i];
			});
		}
		priceTargets(lines, data);
		draw();
	}
	function draw() {
		const duplicates = duplicateTargets(data);
		const valid = (r) => r.target != null && !duplicates.has(r.target);
		const ready = data.filter(valid);
		const missing = data.length - ready.length;
		const diff = ready.filter((r) => {
			const old = col.rows[r.target];
			return old.raw && sheetNumber(old.raw, precision) !== r.rate;
		}).length;
		if (!missing) unmatched = false;
		const rows = data.flatMap((r, i) => {
			if (unmatched && valid(r)) return [];
			const options = [
				["", t("不填入", "Omitir")],
				...r.choices.map((j) => [j, bulkMaterial(lines[j], j)]),
			];
			const choice =
				!r.error && r.choices.length
					? bulkSelect(i, t("需求物料", "Artículo"), options, r.target ?? "")
					: "—";
			const source =
				[r.code, r.name, r.spec, r.qty, r.unit].filter(Boolean).join(" · ") ||
				"#" + (r.index + 1);
			const reason = duplicates.has(r.target) ? t("重复报价", "Precio duplicado") : r.reason;
			return [
				`<tr><td>${esc(
					source
				)}</td><td class="src-choice">${choice}</td><td class="src-num">${esc(r.raw)}</td>
				<td><span class="${valid(r) ? "text-success" : "text-warning"}">${esc(reason)}</span></td></tr>`,
			];
		});
		const toggle = missing
			? button(
					"toggle",
					unmatched
						? t("显示全部", "Mostrar todo")
						: t(`只看未匹配 · ${missing}`, `Sin coincidencia · ${missing}`)
			  )
			: "";
		step(
			`<div class="src-bar"><b>${esc(supplier)}</b>${toggle}</div>` +
				table(
					[
						"Excel",
						t("需求物料", "Artículo"),
						t("未税单价", "Precio sin IVA"),
						t("匹配结果", "Resultado"),
					],
					rows
				) +
				`<small>${
					diff
						? t(`将替换 ${diff} 个已有单价`, `Se reemplazarán ${diff} precios`)
						: t("只填入已匹配行", "Solo se aplicarán las coincidencias")
				}</small>`,
			t(`填入 ${ready.length} 行`, `Aplicar ${ready.length} filas`),
			() => {
				for (const r of ready) {
					const cell = col.rows[r.target];
					cell.raw = String(r.rate);
					cell.changed = true;
					cell.alias =
						r.name && r.spec && !r.one && (r.manual || (!r.code && !r.remembered))
							? { name: r.name, spec: r.spec }
							: null;
				}
				grid();
			},
			edit,
			{
				toggle: () => {
					unmatched = !unmatched;
					draw();
				},
			}
		);
		enable(!!ready.length);
		host.onchange = (e) => {
			const r = data[e.target.dataset.choice];
			r.target = e.target.value === "" ? null : Number(e.target.value);
			r.manual = true;
			r.reason = r.target == null ? t("不填入", "Omitir") : t("已指定", "Elegido");
			const scroll = find(".src-scroll").scrollTop;
			draw();
			find(".src-scroll").scrollTop = scroll;
		};
	}
	edit();
}

const searchBox = (label) =>
	`<input type="search" class="form-control" data-search placeholder="${label}" aria-label="${label}">`;
const replacementPicker = () =>
	searchBox(t("搜索新编码或物料名称", "Buscar nuevo código o artículo")) +
	'<div data-choices aria-live="polite"></div>';

function chooseReplacement(find, previous, select, fieldName = "replacement") {
	const input = find("[data-search]"),
		results = find("[data-choices]");
	const lookup = frappe.utils.debounce(async (txt) => {
		try {
			const found = await groupApi(
				"procurement_group_items.search_goods",
				{ txt, goods_type: "Material" },
				"GET"
			);
			if (input.value.trim() !== txt) return;
			const rows = found
				.filter((r) => r.value !== previous)
				.map(
					(r) =>
						`<tr><td><label><input type="radio" name="${fieldName}" value="${esc(
							r.value
						)}"> ${esc(r.value)}</label></td>
				<td>${esc(r.item_name)}</td><td>${esc(r.specification)}</td><td>${esc(r.stock_uom)}</td></tr>`
				);
			results.innerHTML = rows.length
				? table(
						[
							t("物料编码", "Código"),
							t("对应物料", "Artículo en ERP"),
							t("规格", "Especificación"),
							t("单位", "Unidad"),
						],
						rows
				  )
				: notice(t("没有其他可选物料", "Sin otros artículos"));
		} catch {
			if (input.value.trim() === txt) results.innerHTML = notice(failed);
		}
	}, 220);
	input.oninput = () => {
		select("");
		const txt = input.value.trim();
		results.innerHTML = txt ? notice(loading) : "";
		if (txt) lookup(txt);
	};
	results.onchange = (e) => select(e.target.value);
	input.focus();
}

async function materialMatches(refresh) {
	const { form, find, step, enable } = bulkPanel(t("匹配管理", "Coincidencias guardadas"));
	const name = t("申请物料", "Artículo solicitado"),
		spec = t("规格", "Especificación");
	const unit = t("单位", "Unidad"),
		code = t("物料编码", "Código"),
		item = t("对应物料", "Artículo en ERP");
	const edit = t("修改", "Cambiar"),
		remove = t("删除", "Eliminar");
	const service = "procurement_sourcing_bulk.";
	let entries = [],
		query = "";
	async function load() {
		step(notice(loading), t("关闭", "Cerrar"), () => form.hide());
		try {
			entries = await groupApi(service + "list_material_matches", {}, "GET");
			list();
		} catch {
			step(notice(failed), t("重试", "Reintentar"), load);
		}
	}
	function list() {
		const search = t(
			"搜索物料、规格、编码或子公司",
			"Buscar artículo, especificación, código o empresa"
		);
		step(
			searchBox(search) + '<div data-results aria-live="polite"></div>',
			t("关闭", "Cerrar"),
			() => form.hide(),
			null,
			{ replace: (i) => review(entries[i], false), forget: (i) => review(entries[i], true) }
		);
		form.set_secondary_action_label(t("刷新", "Actualizar"));
		form.set_secondary_action(load);
		const input = find("[data-search]");
		input.value = query;
		input.oninput = () => {
			query = input.value;
			const q = sheetKey(query);
			const rows = entries.flatMap((r, i) => {
				const companies = r.companies.join(" · ");
				if (
					![r.item_name, r.specification, r.code, r.label, companies].some((v) =>
						sheetKey(v).includes(q)
					)
				)
					return [];
				const actions = r.editable
					? button("replace", edit, { key: i }) +
					  " " +
					  button("forget", remove, { key: i })
					: t("只读", "Solo lectura");
				return [
					`<tr><td>${esc(r.item_name)}</td><td>${esc(r.specification)}</td><td>${esc(
						r.uom
					)}</td>
					<td><b>${esc(r.code)}</b> ${
						r.disabled
							? badge(t("停用", "Inactivo"))
							: r.conflict
							? badge(t("多个匹配", "Varias opciones"), "orange")
							: ""
					}</td><td>${esc(r.label)}</td>
					<td>${esc(companies)}</td><td class="src-num">${
						r.count
					}</td><td class="src-code">${actions}</td></tr>`,
				];
			});
			find("[data-results]").innerHTML = rows.length
				? table(
						[
							name,
							spec,
							unit,
							code,
							item,
							t("子公司", "Empresa"),
							t("记录数", "Registros"),
							t("操作", "Acciones"),
						],
						rows
				  )
				: notice(
						entries.length
							? t("没有匹配的记录", "Sin resultados")
							: t(
									"暂无记录。在配码预览中勾选「记住匹配」并确认后，记录会出现在这里。",
									"Al confirmar un código con «Recordar coincidencia», lo verás aquí."
							  )
				  );
		};
		input.oninput();
	}
	function review(row, forget) {
		let selected = "";
		const impact = t(
			`共 ${row.count} 条匹配记录，本次${forget ? remove : edit}其中 ${
				row.editable
			} 条。只影响后续自动配码，原单和物料档案保持不变。`,
			`Registros que se van a ${forget ? "eliminar" : "actualizar"} · ${row.editable} de ${
				row.count
			}. Solo afecta a futuras sugerencias. Se conservan las solicitudes y los artículos.`
		);
		const detail = table(
			[name, spec, unit, t("当前编码", "Código actual"), item],
			[
				`<tr>${[row.item_name, row.specification, row.uom, row.code, row.label]
					.map((v) => "<td>" + esc(v) + "</td>")
					.join("")}</tr>`,
			]
		);
		step(
			detail + notice(impact) + (forget ? "" : replacementPicker()),
			forget ? t("确认删除", "Confirmar eliminación") : t("保存修改", "Guardar cambio"),
			async () => {
				if (!forget && !selected) return;
				await groupApi(service + "change_material_match", {
					token: row.token,
					action: forget ? "forget" : "replace",
					new_code: selected || null,
				});
				frappe.show_alert({
					message: forget
						? t("匹配已删除", "Coincidencia eliminada")
						: t("匹配已更新", "Coincidencia actualizada"),
					indicator: "green",
				});
				refresh?.();
				await load();
			},
			list
		);
		if (forget) return;
		enable(false);
		chooseReplacement(find, row.code, (value) => {
			selected = value;
			enable(!!selected);
		});
	}
	await load();
}

function codeBar() {
	return `<div class="src-code-bar" data-coding>
		<span role="status" data-summary>${loading}</span>
		<button type="button" class="btn btn-xs btn-default" data-reload hidden>${t(
			"重试",
			"Reintentar"
		)}</button>
		<div class="src-actions">
		<button type="button" class="btn btn-sm btn-default" data-reset-codes hidden>${t(
			"撤销全部修改",
			"Deshacer cambios"
		)}</button>
		<button type="button" class="btn btn-sm btn-default" data-memory-list title="${t(
			"查看、修改或删除已记住的匹配",
			"Consultar, editar o eliminar coincidencias guardadas"
		)}">${t("匹配管理", "Coincidencias guardadas")}</button>
		<button type="button" class="btn btn-sm btn-default" data-new-all hidden>${t(
			"未匹配行选新建",
			"Marcar sin código como nuevos"
		)}</button>
		<button type="button" class="btn btn-sm btn-primary" data-save-codes disabled>${t(
			"确定并预览",
			"Vista previa"
		)}</button></div>
	</div>`;
}

function reviewCodes(desk, preview, plan, valid) {
	const { doc } = desk,
		{ name, source_version } = doc;
	const send = doc.actions.includes("continue_purchase"),
		fresh = new Set(),
		rows = [];
	const corrected = plan.filter((c) => c?.previous).length;
	const tableRows = plan.flatMap((c, i) => {
		if (!c?.mode) return [];
		const line = doc.lines[i],
			row = preview.lines[i],
			create = c.mode === "new";
		const match = row.matches.find((m) => m.code === c.code);
		const repeat = create && fresh.has(c.code);
		if (create) fresh.add(c.code);
		rows.push(c);
		const action = repeat
			? t("同批共用", "Compartido")
			: create
			? t("新建普通物料", "Nuevo artículo")
			: !c.automatic
			? t("手动选择", "Elegido")
			: match.remembered
			? t("历史匹配", "Por historial")
			: t("自动匹配", "Automático");
		const replace = create && row.matches.some((m) => m.remembered);
		const memory = c.remember
			? `<label class="ml-2"><input type="checkbox" checked data-code-memory="${
					rows.length - 1
			  }"> ${
					replace
						? t("更新已记住的匹配", "Actualizar coincidencias guardadas")
						: t("记住匹配", "Recordar coincidencia")
			  }</label>`
			: "";
		const info = create
			? [c.item_group, row.new_spec].filter(Boolean).join(" · ")
			: [match.name, match.spec].filter(Boolean).join(" · ");
		const related =
			create &&
			(row.matches.find((m) => m.code === row.code) ||
				row.matches.find((m) => m.compatible));
		const impact = row.impact;
		const effect =
			impact && !c.extra_spec
				? [
						!impact.can_remember
							? t("仅本单", "Solo esta partida")
							: impact.count
							? t("同步已保存的匹配", "Actualizar coincidencias guardadas")
							: t("记住新匹配", "Guardar la nueva coincidencia"),
						impact.saved_codes.length &&
							t("已记住的编码", "Código guardado") +
								" " +
								impact.saved_codes.join(", "),
						impact.remaining && t("只读匹配保留", "Se mantienen las de solo lectura"),
				  ]
						.filter(Boolean)
						.join(" · ")
				: "";
		return [
			`<tr><td>${i + 1}</td><td>${itemLabel(line)}</td>
			<td>${action}${memory}${effect ? `<small>${esc(effect)}</small>` : ""}${
				related
					? `<small>${
							row.code ? t("未采用", "Descartado") : t("相近", "Similar")
					  } · ${esc(related.code)}<br>${esc(
							[related.name, related.spec].filter(Boolean).join(" · ")
					  )}</small>`
					: ""
			}</td>
			<td>${c.previous ? `${esc(c.previous)} → ` : ""}<b>${esc(c.code)}</b><small>${esc(
				info
			)}</small></td>
			<td>${c.unit === line.uom ? "" : unitLabel(line) + " → "}${esc(c.unit)}</td></tr>`,
		];
	});
	const skipped = doc.lines.filter((l) => !l.item_code).length - (rows.length - corrected);
	const stats = [
		t(
			`配码 ${rows.length} 行`,
			rows.length === 1 ? "1 partida con código" : `${rows.length} partidas con código`
		),
		t(
			`新建 ${fresh.size} 个物料`,
			fresh.size === 1 ? "1 artículo nuevo" : `${fresh.size} artículos nuevos`
		),
		skipped && t(`跳过 ${skipped} 行`, `${skipped} sin asignar`),
		corrected &&
			t(
				`改码 ${corrected} 行，本单只送审一次`,
				`${corrected} con cambio de código, un solo envío a autorización`
			),
		(doc.offers.length || preview.lines.some((r) => r.impact?.has_quotes)) &&
			t(
				"原报价和选商结果将转入历史",
				"Se archivarán las cotizaciones y la selección anteriores"
			),
	]
		.filter(Boolean)
		.join(" · ");
	const { form, host, step } = bulkPanel(t("配码预览", "Vista previa de códigos"));
	const label = fresh.size
		? send
			? t("确认生成并送审", "Crear y enviar")
			: t("确认生成并重新送审", "Crear y reenviar")
		: send
		? t("确认并送审", "Confirmar y enviar")
		: t("确认并重新送审", "Confirmar y reenviar");
	step(
		`<div class="src-bar"><b>${esc(doc.company)} · ${stats}</b></div>` +
			(rows.length
				? table(
						[
							"#",
							t("申请物料 / 规格", "Artículo / especificación"),
							t("配码方式", "Asignación"),
							t("物料编码 / 明细", "Código / detalle"),
							t("单位", "Unidad"),
						],
						tableRows
				  )
				: ""),
		label,
		async () => {
			if (!valid()) throw Error(t("请重新预览。", "Actualiza la vista previa."));
			for (const toggle of host.querySelectorAll("[data-code-memory]"))
				rows[toggle.dataset.codeMemory].remember = toggle.checked;
			if (send)
				await desk.write(
					"continue_purchase",
					{ name, source_version, codes: rows.length ? rows : null },
					form
				);
			else
				await desk.write(
					"confirm_codes",
					{ name, revision: preview.revision, rows },
					form
				);
		},
		() => form.hide()
	);
}

async function inlineCodes(desk) {
	const { doc, root } = desk,
		{ name, lines } = doc;
	const inputs = [...root.querySelectorAll("input[data-code]")];
	if (!inputs.length) return;
	const bar = root.querySelector("[data-coding]");
	const save = bar.querySelector("[data-save-codes]"),
		retry = bar.querySelector("[data-reload]");
	const summary = bar.querySelector("[data-summary]"),
		reset = bar.querySelector("[data-reset-codes]");
	const all = bar.querySelector("[data-new-all]"),
		modes = [...root.querySelectorAll("select[data-mode]")];
	const revision = doc.demand_approval?.revision || doc.source_version;
	const edits = desk.codeEdits,
		searches = new Map(),
		send = doc.actions.includes("continue_purchase");
	let preview,
		sequence = 0;
	const categories = new Map();
	const recoding = lines.filter((l) => l.item_code && edits.has(l.key));
	function newFields(cell, row, index, create) {
		const fields = cell.querySelector("[data-new-fields]");
		fields.hidden = !create;
		if (!create) return;
		const edit = edits.get(row.key);
		const extra = fields.querySelector("[data-distinct]");
		extra.parentElement.hidden = !row.needs_detail;
		extra.value = edit.extra_spec || "";
		extra.oninput = () => {
			edit.extra_spec = extra.value.trim();
			sequence++;
		};
		if (!categories.has(row.key)) {
			const initial = edit.group ?? preview.default_group;
			const control = frappe.ui.form.make_control({
				parent: fields.querySelector("[data-group]"),
				render_input: true,
				only_input: true,
				df: {
					...link(
						"new_group_" + index,
						t("新物料组", "Grupo del artículo nuevo"),
						"Item Group",
						{ filters: { is_group: 0 } }
					),
					placeholder: t("选择物料组", "Elige un grupo"),
					default: initial,
					change() {
						if (edits.get(row.key)?.generate)
							edits.get(row.key).group = this.get_value();
					},
				},
			});
			if (initial) control.set_input(initial);
			categories.set(row.key, control);
		}
		edit.group = categories.get(row.key).get_value();
	}
	function options(field, matches, extra = []) {
		const list = field.list;
		const items = new Map(
			matches.filter((m) => m.compatible).map((m) => [m.code, [m.name, m.spec, m.unit]])
		);
		for (const m of extra)
			if (!items.has(m.value)) items.set(m.value, [m.item_name, m.stock_uom]);
		list.innerHTML = [...items]
			.map(
				([code, info]) =>
					`<option value="${esc(code)}" label="${esc(
						info.filter(Boolean).join(" · ")
					)}"></option>`
			)
			.join("");
	}
	function render() {
		const plan = codePlan(lines, preview, edits);
		const changes = plan.filter((c) => c?.mode);
		const created = changes.filter((c) => c.mode === "new").length;
		const matched = changes.filter((c) => c.automatic).length,
			manual = changes.length - matched - created;
		const changed = changes.filter((c) => c.previous).length;
		const conflicts = plan.filter((c) => c?.conflict).length;
		let available = 0;
		for (const [index, field] of inputs.entries()) {
			const i = Number(field.dataset.code),
				row = preview.lines[i],
				change = plan[i];
			const cell = field.closest("td"),
				result = cell.querySelector("[data-result]");
			const info = cell.querySelector("[data-info]"),
				mode = modes[index];
			const create = change?.mode === "new";
			if (!change && !lines[i].item_code && row.can_create) available++;
			mode.disabled = false;
			mode.value = create ? "new" : "existing";
			mode.options[1].disabled = !(row.can_create || row.can_override);
			newFields(cell, row, i, create);
			field.disabled = create;
			field.placeholder = create
				? t("预览时生成", "Se genera en la vista previa")
				: t("输入或粘贴", "Escribe o pega");
			field.setAttribute("aria-invalid", String(!!change?.conflict));
			const value = (!create && change?.code) || "";
			if (field.value !== value) field.value = value;
			const search = searches.get(row.key);
			options(field, row.matches, search?.txt === value ? search.found : []);
			const match = row.matches.find((m) => m.code === value);
			const count = row.matches.filter((m) => m.compatible).length;
			let note = "";
			if (create) {
				result.textContent = "";
				if (row.needs_detail)
					note = t(
						"已有同名同规格物料，请补充区别",
						"Ya existe esa especificación. Indica la diferencia."
					);
				else if (row.code && lines[i].item_code !== row.code)
					note = t("未采用", "Descartado") + " · " + row.code;
				change.item_group = edits.get(row.key).group;
			} else if (change?.mode) {
				result.textContent = !change.automatic
					? t("手选", "Elegido")
					: match.remembered
					? t("历史", "Hist.")
					: t("自动", "Auto");
				note = [match.name, match.spec, match.unit].filter(Boolean).join(" · ");
			} else if (change?.conflict) {
				result.textContent = change.match
					? t("单位不符", "Unidad distinta")
					: t("不可用", "No disponible");
				if (row.known && edits.get(row.key)?.generate)
					note = t(
						"集团已有同款，请选择已有编码",
						"Ya existe en el grupo. Elige su código."
					);
			} else if (lines[i].item_code) {
				result.textContent = "";
			} else if (row.kind === "Mould" && doc.actions.includes("confirm_item")) {
				result.innerHTML = `<button type="button" class="btn btn-xs btn-default">${t(
					"模具申请号",
					"Folio de molde"
				)}</button>`;
				result.firstElementChild.onclick = () => confirmCodeDialog(desk, row.key);
			} else if (row.matches.filter((m) => m.remembered).length > 1) {
				result.innerHTML = `<button type="button" class="btn btn-xs btn-default">${t(
					"多个匹配",
					"Varias opciones"
				)}</button>`;
				result.firstElementChild.onclick = () => openChoices(field);
			} else if (row.known && !row.matches.some((m) => m.exact)) {
				result.textContent = row.matches.some((m) => m.same)
					? t("单位不符", "Unidad distinta")
					: t("集团已有", "Ya existe");
			} else {
				result.textContent = "";
				if (count) {
					result.innerHTML = `<button class="btn btn-xs btn-default" type="button" tabindex="-1">${t(
						`候选 ${count}`,
						count === 1 ? "1 opción" : `${count} opciones`
					)}</button>`;
					result.firstElementChild.onclick = () => openChoices(field);
				}
			}
			info.hidden = !note;
			info.textContent = note;
		}
		all.hidden = !available;
		reset.hidden = !edits.size;
		summary.textContent = [
			recoding.length
				? t(
						`改码 ${changed}/${recoding.length} 行`,
						`Cambios de código · ${changed}/${recoding.length}`
				  )
				: t(
						`自动匹配 ${matched}/${inputs.length} 行`,
						inputs.length === 1
							? `${matched}/1 coincidencia automática`
							: `${matched}/${inputs.length} coincidencias automáticas`
				  ),
			recoding.length && matched && t(`自动匹配 ${matched} 行`, `${matched} automáticas`),
			!recoding.length &&
				manual > 0 &&
				t(`手选 ${manual} 行`, manual === 1 ? "1 manual" : `${manual} manuales`),
			inputs.length > changes.length &&
				t(
					`还需选择 ${inputs.length - changes.length} 行`,
					`${inputs.length - changes.length} por elegir`
				),
			created && t(`选新建 ${created} 行`, `${created} por crear`),
			conflicts &&
				t(
					`${conflicts} 行编码有冲突`,
					conflicts === 1 ? "1 código en conflicto" : `${conflicts} códigos en conflicto`
				),
		]
			.filter(Boolean)
			.join(" · ");
		save.disabled = !!conflicts || (!send && !changes.length) || recoding.length !== changed;
		return plan;
	}
	function openChoices(field) {
		field.focus();
		if (field.list.options.length) {
			try {
				field.showPicker?.();
			} catch {
				/* A focused input also supports the keyboard picker. */
			}
		}
	}
	const current = (ticket) => sequence === ticket && desk.doc === doc && root.contains(save);
	async function lookup(ticket, review = false) {
		if (!current(ticket)) return;
		const pasted = lines.flatMap(({ key, item_code }) => {
			const edit = edits.get(key);
			if (!edit) return [];
			return [
				{
					key,
					previous: item_code || undefined,
					code: edit.code,
					generate: review && !!edit.generate,
					extra_spec: edit.extra_spec,
				},
			];
		});
		try {
			const answer =
				ticket === 1 && !edits.size && doc.code_preview
					? doc.code_preview
					: await groupApi("procurement_sourcing_bulk.preview_codes", { name, pasted });
			if (!current(ticket)) return;
			if (
				answer.revision !== revision ||
				lines.length !== answer.lines.length ||
				lines.some((l, i) => answer.lines[i].key !== l.key)
			)
				throw Error(
					t("需求已变更，请重新打开。", "La solicitud cambió. Vuelve a abrirla.")
				);
			preview = answer;
			retry.hidden = true;
			const plan = render();
			if (!review || save.disabled) return;
			const groups = new Map();
			for (const [i, c] of plan.entries()) {
				if (c?.mode !== "new") continue;
				const msg = answer.lines[i].duplicate
					? t(
							"已有该规格，请选择已有编码",
							"La especificación ya existe. Elige su código"
					  )
					: !c.code
					? t(
							"请补充区别于已有物料的规格",
							"Indica la diferencia con el artículo existente"
					  )
					: !c.item_group
					? t("请选择新物料组", "Elige un grupo de artículos")
					: groups.has(c.code) && groups.get(c.code) !== c.item_group
					? t("相同物料请选择同一物料组", "Usa el mismo grupo para artículos iguales")
					: "";
				if (msg) {
					summary.textContent = t(`第 ${i + 1} 行 · `, `Partida ${i + 1} · `) + msg;
					return;
				}
				groups.set(c.code, c.item_group);
			}
			reviewCodes(desk, answer, plan, () => current(ticket));
		} catch (e) {
			if (!current(ticket)) return;
			retry.hidden = false;
			summary.textContent = e instanceof Error ? e.message : failed;
			save.disabled = true;
		}
	}
	const later = frappe.utils.debounce(lookup, 300);
	function refresh(immediate, review = false) {
		save.disabled = true;
		summary.textContent = loading;
		return immediate ? lookup(++sequence, review) : later(++sequence);
	}
	bar.querySelector("[data-memory-list]").onclick = () =>
		materialMatches(() => {
			delete doc.code_preview;
			return refresh(true);
		});
	retry.onclick = () => refresh(true);
	reset.onclick = () => {
		if (!desk.busy) desk.showDetail(doc);
	};
	save.onclick = () => {
		if (!save.disabled && !desk.busy) refresh(true, true);
	};
	all.onclick = () => {
		const plan = codePlan(lines, preview, edits);
		preview.lines.forEach((row, i) => {
			if (!lines[i].item_code && !plan[i] && row.can_create)
				edits.set(row.key, { generate: true });
		});
		sequence++;
		render();
	};
	for (const [index, field] of inputs.entries()) {
		const i = Number(field.dataset.code),
			key = lines[i].key,
			mode = modes[index];
		const list = document.createElement("datalist");
		list.id = route + "-codes-" + i;
		field.closest("td").append(list);
		field.setAttribute("list", list.id);
		mode.onchange = () => {
			const create = mode.value === "new";
			if (create) edits.set(key, { generate: true, prior: edits.get(key) });
			else {
				const prior = edits.get(key)?.prior;
				if (prior || lines[i].item_code) edits.set(key, prior || { code: "" });
				else edits.delete(key);
			}
			sequence++;
			render();
			if (!create) openChoices(field);
		};
		field.onfocus = () => field.select();
		field.onkeydown = (e) => {
			if (e.key === "Enter" && !e.isComposing) {
				e.preventDefault();
				const next = inputs.slice().filter((f) => !f.disabled);
				const target = next[next.indexOf(field) + (e.shiftKey ? -1 : 1)];
				if (target) target.focus();
				else field.blur();
			}
		};
		const suggest = frappe.utils.debounce(async () => {
			const txt = field.value.trim();
			if (
				txt.length < 2 ||
				field !== document.activeElement ||
				field.disabled ||
				preview.lines[i].kind === "Mould"
			)
				return;
			try {
				const found = await groupApi(
					"procurement_group_items.search_goods",
					{ txt, goods_type: "Material" },
					"GET"
				);
				if (
					field.value.trim() === txt &&
					field === document.activeElement &&
					!field.disabled
				) {
					searches.set(key, { txt, found });
					options(field, preview.lines[i].matches, found);
				}
			} catch {
				/* Keep the original eligible catalogue choices. */
			}
		}, 220);
		field.oninput = () => {
			const code = field.value.trim();
			edits.set(key, { code });
			if (
				!code ||
				preview.lines[i].matches.some((m) => sheetKey(m.code) === sheetKey(code))
			) {
				sequence++;
				render();
			} else {
				suggest();
				refresh(false);
			}
		};
		field.onpaste = (e) => {
			const text = e.clipboardData?.getData("text/plain");
			if (!text || !/[\r\n\t]/.test(text)) return;
			e.preventDefault();
			try {
				const rows = codeColumn(text, lines, i);
				for (const row of rows) edits.set(row.key, row);
				if (lines.some((l) => l.item_code && edits.has(l.key) && !recoding.includes(l)))
					return desk.showDetail(doc, edits);
				refresh(true);
			} catch (error) {
				sequence++;
				save.disabled = true;
				retry.hidden = false;
				summary.textContent = error.message;
			}
		};
	}
	await refresh(true);
}
