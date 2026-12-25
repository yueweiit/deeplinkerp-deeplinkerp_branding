/* Excel clipboard interchange. Matching never changes the quotation grid until the preview is applied. */
function quoteMaterial(line) {
	return {
		code: line.item_code || "",
		name: line.display_name || line.item_name || line.source?.item_name || "",
		spec: line.display_specification || line.specification || "",
		unit: line.uom || "",
		qty: line.qty,
	};
}

function sheetText(value) {
	const cell = String(value ?? "")
		.replace(/[\t\r\n]+/g, " ")
		.trim();
	return /^[=+\-@]/.test(cell) ? "'" + cell : cell;
}

function inquirySheet(lines, currency) {
	const header = [
		t("物料编码", "Código"),
		t("物料名称", "Artículo"),
		t("规格", "Especificación"),
		t("数量", "Cantidad"),
		t("单位", "Unidad"),
		t("未税单价", "Precio sin IVA") + " (" + currency + ")",
	];
	const data = lines.map((line) => {
		const { code, name, spec, qty, unit } = quoteMaterial(line);
		return [code, name, spec, qty, unit, ""];
	});
	return [header, ...data].map((row) => row.map(sheetText).join("\t")).join("\n");
}

function sheetKey(value) {
	return String(value || "")
		.normalize("NFKC")
		.trim()
		.replace(/\s+/g, " ")
		.toLowerCase();
}

function sheetNumber(value, precision = 9) {
	const raw = String(value ?? "").trim();
	if (!/^(?:\d+|[1-9]\d{0,2}(?:,\d{3})+)(?:\.\d+)?$/.test(raw) || /^\d+,\d+$/.test(raw))
		return null;
	const valueText = raw.replaceAll(",", "");
	const n = Number(valueText);
	if (
		(valueText.split(".")[1] || "").replace(/0+$/, "").length > precision ||
		n <= 0 ||
		n >= 1e12
	)
		return null;
	const minimal = valueText
		.replace(/^0+(?=\d)/, "")
		.replace(/(\.\d*?)0+$/, "$1")
		.replace(/\.$/, "");
	return n
		.toFixed(precision)
		.replace(/(\.\d*?)0+$/, "$1")
		.replace(/\.$/, "") === minimal
		? n
		: null;
}

function sheetRows(text) {
	// Excel quotes multi-line cells and escapes literal double quotes by doubling them.
	const data = [[]];
	const input = text.replace(/\r\n?/g, "\n").replace(/\n$/, "");
	let cell = "",
		quoted = false;
	for (let i = 0; i < input.length; i++) {
		const c = input[i];
		if (quoted && c === '"') {
			if (input[i + 1] === '"') {
				cell += '"';
				i++;
			} else quoted = false;
		} else if (!quoted && c === '"' && !cell) quoted = true;
		else if (!quoted && (c === "\t" || c === "\n")) {
			data.at(-1).push(cell.trim());
			cell = "";
			if (c === "\n") data.push([]);
		} else cell += c;
	}
	if (quoted) throw Error(t("单元格引号不完整", "Faltan comillas de cierre"));
	data.at(-1).push(cell.trim());
	return data;
}

function codeColumn(text, lines, start = 0) {
	lines = lines.slice(start);
	const rows = sheetRows(text);
	if (/^(物料编码|编码|c[oó]digo|sku|item code)$/i.test(rows[0][0])) rows.shift();
	if (!rows.length || rows.length > lines.length || rows.some((r) => r.length !== 1))
		throw Error(
			t(
				"按需求顺序粘贴一列编码，空行保留。",
				"Pega una columna en orden. Conserva las filas vacías."
			)
		);
	return rows.flatMap(([code], i) => {
		const line = lines[i];
		if (!code) return [];
		if (line.item_code && !line.can_recode && sheetKey(code) !== sheetKey(line.item_code))
			throw Error(
				t(
					`第 ${start + i + 1} 行已有编码，粘贴内容不一致。`,
					`El código no coincide con la partida ${start + i + 1}.`
				)
			);
		return line.item_code && sheetKey(code) === sheetKey(line.item_code)
			? []
			: [{ key: line.key, code }];
	});
}

// The server proposes FL numbers only for explicitly requested rows at preview time.
function codePlan(lines, preview, edits) {
	return lines.map((line, i) => {
		const { key } = line,
			{ spec } = quoteMaterial(line);
		const row = preview.lines[i],
			edit = edits.get(key);
		if (line.item_code && !(line.can_recode && edit)) return null;
		const base = { key, spec: line.item_code ? line.specification || "" : spec };
		if (line.item_code)
			Object.assign(base, { previous: line.item_code, token: row.impact?.token });
		if (edit?.generate) {
			if (!row.can_create && !row.can_override) return { conflict: true };
			return {
				...base,
				mode: "new",
				code: row.proposed || "",
				unit: row.unit,
				override: row.override,
				item_group: edit.group,
				extra_spec: edit.extra_spec || "",
				remember:
					!line.item_code && row.can_override && !edit.extra_spec && !!row.can_remember,
			};
		}
		const value = edit ? edit.code : row.code;
		if (!value || (line.item_code && sheetKey(line.item_code) === sheetKey(value)))
			return null;
		const match = row.matches.find((m) => sheetKey(m.code) === sheetKey(value));
		if (!match?.compatible) return { code: value, conflict: true, match };
		return {
			...base,
			mode: "existing",
			code: match.code,
			unit: match.unit,
			automatic: !edit,
			confirmed: !!edit && !match.exact,
			remember: !line.item_code && !!edit && !!row.can_remember,
		};
	});
}

function quoteSheet(text, count, currency, precision) {
	const rows = sheetRows(text);
	const headers = rows[0].map((v) =>
		sheetKey(v)
			.normalize("NFD")
			.replace(/[\u0300-\u036f\s_]/g, "")
	);
	const fields = {
		code: /^(物料编码|物料代码|编码|sku|codigo(?:dearticulo)?|itemcode)$/,
		name: /^(物料名称|名称|物料名|nombre|articulo|descripcion|itemname)$/,
		spec: /^(规格|规格型号|型号|especificacion|modelo|specification)$/,
		unit: /^(单位|unidad|udm|uom)$/,
		qty: /^(数量|需求数量|需求量|cantidad|qty)$/,
		currency: /^(币种|moneda|currency)$/,
		price: /^(单价|未税单价|不含税单价|preciounitario|precio|preciosiniva|unitariosinimpuestos|rate|unitprice)(?:\([a-z]{3}\))?$/,
	};
	const index = {};
	for (const [k, re] of Object.entries(fields)) {
		const hits = headers.flatMap((s, i) => (re.test(s) ? [i] : []));
		if (hits.length > 1)
			throw Error(
				t(
					"表头重复，请只保留一列未税单价及各物料字段。",
					"Elimina las columnas duplicadas."
				)
			);
		if (hits.length) index[k] = hits[0];
	}
	const labelled = !!Object.keys(index).length;
	if (headers.some((v) => /含税|coniva|ivaincluido/.test(v) && !v.includes("不含税")))
		throw Error(t("请粘贴未税单价。", "Usa precios sin IVA."));
	if (labelled) rows.shift();
	const one = (!labelled || headers.length === 1) && rows.every((r) => r.length === 1);
	if (!rows.length || !text.trim()) throw Error(t("请粘贴数据行", "Pega los datos"));
	if (labelled && (index.price == null || (!one && index.code == null && index.name == null)))
		throw Error(
			t("请包含物料编码或名称和未税单价。", "Incluye código o nombre y precio sin IVA.")
		);
	if (
		labelled &&
		rows.some(
			(r) =>
				r.some(Boolean) &&
				(r.length > headers.length || r.length <= index.price || (!one && r.length === 1))
		)
	)
		throw Error(
			t(
				"数据列与表头不符，请检查编码和单价列。",
				"Revisa los encabezados, códigos y precios."
			)
		);
	if (!one && !labelled && rows.some((r) => r.some(Boolean) && r.length !== 2))
		throw Error(
			t(
				"多列请带表头。无表头可贴编码和单价两列。",
				"Incluye encabezados o pega solo código y precio."
			)
		);
	if (one && rows.length !== count)
		throw Error(
			t(
				`单价列需按原顺序包含 ${count} 行，部分报价请附编码。`,
				`Se requieren ${count} filas en orden. Para cotizaciones parciales incluye el código.`
			)
		);
	const headerCurrency = headers[index.price]?.match(/\(([a-z]{3})\)$/)?.[1];
	const data = [];
	rows.forEach((r, i) => {
		if (!r.some(Boolean)) return;
		const read = (k) => r[index[k]] || "";
		const raw = one ? r[0] : labelled ? read("price") : r[1];
		const rate = sheetNumber(raw, precision);
		const error = [headerCurrency, read("currency")].some(
			(c) => c && sheetKey(c) !== sheetKey(currency)
		)
			? t("币种不符", "Otra moneda")
			: rate
			? ""
			: /^\d+,\d+$/.test(raw)
			? t("请使用小数点，去掉千位逗号", "Usa punto decimal y omite la coma de miles")
			: sheetNumber(raw)
			? t(`单价最多 ${precision} 位小数`, `Máximo ${precision} decimales`)
			: t("单价无效", "Precio inválido");
		data.push({
			index: i,
			one,
			code: !one && !labelled ? r[0] : read("code"),
			name: read("name"),
			spec: read("spec"),
			unit: read("unit"),
			qty: read("qty"),
			raw,
			rate,
			error,
		});
	});
	if (!data.length) throw Error(t("请粘贴数据行", "Pega los datos"));
	return data;
}

function priceTargets(lines, data) {
	const items = lines.map(quoteMaterial);
	for (const r of data) {
		const eq = (a, b) => sheetKey(a) === sheetKey(b) || sheetKey(a) === sheetKey(sheetText(b));
		const ids = items.flatMap((l, i) => (l.code && l.unit && l.qty > 0 ? [i] : []));
		const code = ids.filter((i) => r.code && eq(r.code, items[i].code));
		const name = ids.filter((i) => r.name && eq(r.name, items[i].name));
		const remembered = ids.filter((i) => r.remembered && eq(r.remembered, items[i].code));
		const base = r.one
			? ids.filter((i) => i === r.index)
			: code.length
			? code
			: remembered.length
			? remembered
			: r.code
			? []
			: name;
		const compatible = (i) =>
			(!r.unit || eq(r.unit, items[i].unit)) &&
			(!r.qty || sheetNumber(r.qty) === items[i].qty);
		const exact = base.filter(
			(i) =>
				compatible(i) &&
				(r.one ||
					remembered.includes(i) ||
					((!r.name || eq(r.name, items[i].name)) &&
						((r.code && !r.spec) || eq(r.spec, items[i].spec))))
		);
		r.choices = (r.one || code.length ? base : ids).filter(compatible);
		r.target = !r.error && exact.length === 1 ? exact[0] : null;
		r.reason =
			r.error ||
			(!r.choices.length
				? t("数量、单位或编码不符", "Verifica cantidad, unidad o código")
				: exact.length > 1
				? t("请选择对应行", "Elige una partida")
				: !exact.length
				? t("未匹配", "Sin coincidencia")
				: r.one
				? t("按原顺序", "Por orden")
				: code.length
				? t("编码匹配", "Por código")
				: remembered.length
				? t("已记住", "Guardado")
				: t("名称与规格", "Nombre y especificación"));
	}
	return data;
}

function duplicateTargets(rows) {
	const seen = new Set(),
		dup = new Set();
	for (const row of rows)
		if (row.target != null) {
			if (seen.has(row.target)) dup.add(row.target);
			seen.add(row.target);
		}
	return dup;
}
