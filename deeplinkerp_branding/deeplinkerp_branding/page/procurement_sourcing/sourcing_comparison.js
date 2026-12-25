/* Compare original applications with visible ERP progress. No workflow actions on this page. */
function archiveStatus(row) {
	if (row.status === "TERMINATED" || row.status === "CANCELED") return "withdrawn";
	if (row.result === "refuse") return "refused";
	if (row.status === "COMPLETED" && row.result === "agree") return "approved";
	return row.status === "RUNNING" ? "running" : "other";
}

function archiveLabels() {
	return {
		running: t("审批中", "En curso"),
		approved: t("已通过", "Aprobada"),
		refused: t("已拒绝", "Rechazada"),
		withdrawn: t("已撤销", "Retirada"),
		other: t("其他", "Otro"),
	};
}

async function comparisonShow(desk, revision) {
	const data = await groupApi("procurement_ledger.comparison", {}, "GET");
	if (revision !== desk.revision) return;
	const statuses = archiveLabels();
	const lanes = {
		"": t("全部", "Todas"),
		Production: typeLabels.Production,
		Daily: typeLabels.Daily,
		Projects: typeLabels.Projects,
	};
	if (data.rows.some((r) => r.purchase_type === "Other")) lanes.Other = t("其他", "Otras");
	const rows = data.rows.map((row) => ({
		...row,
		phase: archiveStatus(row),
		month: row.requested_at.slice(0, 7),
		terms: [
			row.title,
			row.source_ref?.business_id,
			row.applicant,
			row.original_category,
			row.order,
			...row.item_preview.flatMap((i) => [i.item_name, i.item_code, i.specification]),
		]
			.join(" ")
			.toLocaleLowerCase(),
	}));
	const options = (key) =>
		Object.fromEntries(
			[...new Set(rows.map((r) => r[key]).filter(Boolean))]
				.sort()
				.map((k) => [k, key === "original_category" ? categoryLabel(k) : k])
		);
	const select = (key, label, values) =>
		`<select class="form-control" data-compare="${key}" aria-label="${label}">${ledgerOptions(
			{ "": label, ...values },
			""
		)}</select>`;
	const query = t("单号、物料或申请人", "Folio, artículo o solicitante");
	const filters = {
		month: "",
		company: "",
		phase: "",
		original_category: "",
		search: "",
		lane: stream,
	};
	desk.root.innerHTML = `<div class="sl-desk sl-compare">
		<header>${backLink()}<strong>${t(
		"钉钉采购归档 · 只读",
		"Archivo de compras de DingTalk · Solo lectura"
	)}</strong>
		<span>${esc(data.start)} – ${esc(data.end)}</span></header>
		${
			data.partial
				? notice(
						t(
							"部分记录暂时无法读取，汇总不完整。",
							"Faltan registros. Los totales son parciales."
						)
				  ) + button("retry", t("重试", "Reintentar"))
				: ""
		}
		<div class="sl-filters"><label class="sl-search"><input class="form-control" type="search" data-compare="search" placeholder="${query}" aria-label="${query}"></label>
		${select("company", t("全部子公司", "Todas las empresas"), options("company"))}
		${select("month", t("全部月份", "Todos los meses"), options("month"))}
		${select("phase", t("钉钉状态", "Estado en DingTalk"), statuses)}
		${select(
			"original_category",
			t("钉钉原分类", "Categoría en DingTalk"),
			options("original_category")
		)}</div>
		<div data-lanes></div><div data-results aria-live="polite"></div></div>`;
	const summary = desk.root.querySelector("[data-lanes]");
	const results = desk.root.querySelector("[data-results]");
	const draw = () => {
		const match = rows.filter(
			(r) =>
				["company", "month", "phase", "original_category"].every(
					(k) => !filters[k] || r[k] === filters[k]
				) && r.terms.includes(filters.search.trim().toLocaleLowerCase())
		);
		summary.innerHTML = Object.entries(lanes)
			.map(
				([
					k,
					label,
				]) => `<button class="btn btn-sm btn-default" data-lane="${k}" aria-pressed="${
					filters.lane === k
				}">
			${label} <strong>${match.filter((r) => !k || r.purchase_type === k).length}</strong></button>`
			)
			.join("");
		const visible = match.filter((r) => !filters.lane || r.purchase_type === filters.lane);
		if (!visible.length) {
			results.innerHTML = notice(
				t("没有符合条件的归档记录。", "Sin registros para esta vista.")
			);
			return;
		}
		const totals = new Map();
		let missing = 0;
		for (const r of visible) {
			if (!["running", "approved"].includes(r.phase)) continue;
			if (
				r.requested_amount == null ||
				r.requested_amount === "" ||
				!r.currency ||
				!Number.isFinite(+r.requested_amount)
			) {
				missing++;
				continue;
			}
			totals.set(
				r.currency,
				(totals.get(r.currency) || 0) +
					Math.round((Number(r.requested_amount) + Number.EPSILON) * 100)
			);
		}
		const amounts = Array.from(
			totals,
			([currency, cents]) => number(cents / 100, 2) + " " + esc(currency)
		).join(" · ");
		const linked = visible.filter((r) => r.erp || r.order).length;
		const headings = [
			t("申请日期", "Fecha"),
			businessUnitLabel,
			t("申请人", "Solicitante"),
			t("采购内容", "Concepto"),
			t("钉钉原分类", "Categoría original"),
			t("现归属", "Clasificación actual"),
			t("申请金额", "Importe solicitado"),
			t("钉钉状态", "DingTalk"),
			t("ERP 进度", "Estado en ERP"),
			t("钉钉审批号", "Folio de DingTalk"),
		];
		const stages = ledgerStages();
		const records = visible.map((r, i) => {
			const status = r.order
				? r.order
				: r.erp
				? stages[nextStep(r.erp)[0]][0]
				: data.partial
				? "—"
				: t("仅归档", "Solo archivo");
			const first = r.item_preview[0];
			const subject =
				first?.item_name || r.title || first?.item_code || r.source_ref?.business_id;
			const cost =
				r.requested_amount == null || r.requested_amount === ""
					? "—"
					: number(r.requested_amount, 2) + " " + esc(r.currency || "");
			return `<tr><td>${esc(r.requested_at)}</td><td>${esc(r.company)}</td><td>${esc(
				r.applicant
			)}</td>
				<td><button class="sl-topic" data-record="${i}" title="${esc(subject)}">${esc(
				subject
			)}</button></td>
				<td title="${esc(r.original_category)}">${esc(categoryLabel(r.original_category))}</td><td>${
				lanes[r.purchase_type] || "—"
			}</td>
				<td>${cost}</td><td>${statuses[r.phase]}</td><td>${esc(status)}</td><td>${originalApproval(
				r
			)}</td></tr>`;
		});
		results.innerHTML =
			`<div class="src-facts">${t(
				"ERP 台账或订单",
				"En registro u orden de ERP"
			)} ${linked} / ${visible.length}
			· ${t("审批中及已通过的申请金额", "Importe solicitado en curso y aprobado")} ${amounts || "—"}
			${
				missing
					? t(
							"（缺金额或币种 " + missing + " 张）",
							"(" + missing + " sin importe o moneda)"
					  )
					: ""
			}</div>` + table(headings, records, "sl-comparison-table");
		results
			.querySelectorAll?.("[data-record]")
			.forEach((el) =>
				el.addEventListener("click", () => archiveDetail(visible[el.dataset.record]))
			);
	};
	summary.addEventListener("click", (event) => {
		const btn = event.target.closest("[data-lane]");
		if (btn) {
			filters.lane = btn.dataset.lane;
			draw();
		}
	});
	desk.root.querySelectorAll("[data-compare]").forEach((el) =>
		el.addEventListener(el.type === "search" ? "input" : "change", () => {
			filters[el.dataset.compare] = el.value;
			draw();
		})
	);
	draw();
}

function archiveDetail(row) {
	const headings = [
		t("编码", "Código"),
		t("物料", "Artículo"),
		t("规格", "Especificaciones"),
		{ text: t("数量", "Cantidad"), numeric: true },
		t("单位", "Unidad"),
	];
	const lines = row.item_preview.map(
		(i) => `<tr><td>${esc(i.item_code)}</td><td>${esc(i.item_name)}</td>
		<td>${esc(i.specification)}</td><td class="src-num">${number(i.qty)}</td><td>${esc(
			i.uom
		)}</td></tr>`
	);
	const content = `<div class="dlp-sourcing"><div class="src-facts">${originalApproval(
		row
	)} · ${esc(row.company)} · ${esc(row.original_category)}</div>
		<p>${esc(row.title)}</p>${lines.length ? table(headings, lines, "src-lines") : ""}</div>`;
	const form = new frappe.ui.Dialog({
		title: t("钉钉归档明细", "Detalle de DingTalk"),
		size: "large",
		fields: [{ fieldtype: "HTML", fieldname: "preview", options: content }],
	});
	form.show();
}
