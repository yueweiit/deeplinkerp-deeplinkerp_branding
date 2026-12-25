// Each Desk tab owns its working copy. Only explicit saves create a private server draft.
window.DLPOperations = function (root, section, linked) {
	"use strict";
	const call = async (method, args = {}) =>
		(
			await frappe.call({
				method: "deeplinkerp_branding.services.operations." + method,
				type: "POST",
				args,
			})
		).message;
	const icons = {
		wallet: "M20 8V5a1 1 0 0 0-1-1H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1H5a2 2 0 0 1-2-2 M21 12h-5a2 2 0 0 0 0 4h5",
		wage: "M2 8h20L12 3 2 8Zm3 3v7m5-7v7m4-7v7m5-7v7M2 21h20",
		pay: "M3 4h18v16H3z M3 9h18M6 15h4",
		claim: "M5 3l3 2 4-2 4 2 3-2v18l-3-2-4 2-4-2-3 2z M9 10h6M9 14h4",
		mine: "M5 3h11l4 4v14H5z M15 3v5h5M9 12h7M9 16h5",
		review: "M9 4H5v17h14V4h-4M9 2h6v4H9zM8 13l3 3 5-6",
		desk: "M3 17h13m-4 4 4-4-4-4M21 7H8m4 4L8 7l4-4",
		check: "m5 12 5 5L20 7",
		plus: "M12 5v14M5 12h14",
		x: "m6 6 12 12M18 6 6 18",
		lang: "M2 5h12m-6-3v3m4 0c-1 6-4 9-9 12m2-8 6 6m1 6 5-13 5 13m-8-5h6",
		file: "M21 12 12 21a6 6 0 0 1-9-9L13 2a4 4 0 0 1 6 6L9 18a2 2 0 0 1-3-3l9-9",
		paste: "M8 5H4v16h12v-3M8 2h8v5H8zM12 10h9v11h-9zM16 5h3v2",
		arrow: "M4 12h16m-6-6 6 6-6 6",
		back: "M20 12H4m6-6-6 6 6 6",
		info: "M12 8v.2M12 12v4M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0",
	};
	const icon = (k) =>
		`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[k]}"/></svg>`;

	const state = {
		es: (frappe.boot.lang || frappe.lang || "").startsWith("es"),
		page: section,
		section,
		docs: [],
		selected: null,
	};
	let config,
		companies,
		units,
		periods = [],
		access = [],
		allowedBU = [],
		offset = 0,
		allRequests = false,
		next = null,
		groups = {},
		chosen = "",
		busy = false;
	let correcting = null,
		payBank = "",
		paidOn = "",
		token = "",
		epoch = 0;
	const newToken = () =>
		Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) =>
			v.toString(16).padStart(2, "0")
		).join("");
	let notice = "",
		preview = null,
		paste = "",
		imported = null,
		returning = null,
		reason = "",
		paymentRef = "";
	const tr = (zh, es) => (state.es ? es : zh);
	const unit = (bu) => units[bu][state.es ? 2 : 1];
	const unitName = (bu) => bu + " · " + unit(bu);
	const unitOption = (bu) => config.unit_labels?.[bu] || unitName(bu);
	const money = (n) =>
		(n / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
	const total = (arr, key = "sum") => arr.reduce((a, x) => a + x[key], 0);
	const esc = (s) =>
		String(s ?? "").replace(
			/[&<>"']/g,
			(c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
		);
	const badge = (text, color = "") => `<span class="dot ${color}">${text}</span>`;
	const btn = (id, label, cls = "", props = "") =>
		`<button type="button" class="cursor-interaction ${cls}" data-a="${id}" ${props}>${label}</button>`;
	const opt = (opts, val) =>
		opts
			.map(
				([k, v]) =>
					`<option value="${esc(k)}"${
						String(val) === String(k) ? " selected" : ""
					}>${esc(v)}</option>`
			)
			.join("");
	const select = (label, key, opts, val, cls = "") =>
		`<label class="${cls}">${label}<select class="cursor-interaction" data-k="${key}">${opt(
			opts,
			val
		)}</select></label>`;
	const field = (label, key, val, type = "text", cls = "") =>
		`<label class="${cls}">${label}<input data-k="${key}" type="${type}" value="${esc(
			val
		)}" maxlength="70"></label>`;
	const tiny = (x) => `<div class="tiny">${x}</div>`;
	const meta = (label, text) => `<div class="cell">${tiny(label)}<strong>${text}</strong></div>`;
	const info = (s, i = "info") => `<div class="info">${icon(i)}<div>${s}</div></div>`;
	const grid = (heads, rows, cls = "") =>
		`<div class="grid"><table class="${cls}"><thead><tr>${heads
			.map(
				(x) =>
					`<th class="${
						x.startsWith("#") ? "num" : x.startsWith("!") ? "check" : ""
					}">${x.replace(/^[#!]/, "")}</th>`
			)
			.join("")}</tr></thead><tbody>${rows}</tbody></table></div>`;
	function bar(amount, cur, desc, actions) {
		return `<div class="pair bar"><div aria-live="polite"><div class="line"><strong class="total">${cur} ${money(
			amount
		)}</strong></div>${tiny(desc)}</div><div class="actions">${actions}</div></div>`;
	}

	const nameOf = (co) => esc(companies[co] || co || "—");
	const currency = (co) => (co === "HK001" ? "USD" : co?.startsWith("MX") ? "MXN" : "CNY");
	const today = () => config.today;
	// Use company access for the local preview only. Never expand a payroll grant.
	const wagePreviewOnly = () => config.admin && !config.grants.payroll.length;
	const codes = () => (wagePreviewOnly() ? access : config.grants.payroll);
	const wageRegion = () => periods[state.w.i][0];
	const allocationCompanies = () =>
		config.can_manage_requests ? access : config.grants["allocation-owner"] || [];
	const wageUnits = () =>
		wagePreviewOnly()
			? allowedBU.filter(
					(id) => units[id][0].startsWith(wageRegion()) && access.includes(units[id][0])
			  )
			: config.payroll_units[wageRegion()];
	const wageOptions = (choices, bu) =>
		(bu && !wageUnits().includes(bu)
			? `<option selected disabled>${esc(bu)} · ${tr(
					"请重新选择",
					"Vuelve a elegir"
			  )}</option>`
			: "") + opt(choices, bu);
	const invalidUnit = (row, bu) =>
		tr(
			`第 ${row} 行 · 本发薪地区不可选择 ${bu}，请核对承担 BU`,
			`Fila ${row} · Revisa la unidad. ${bu} no está disponible en esta región.`
		);
	const salary = (d) => d.type === "wage" && (d.nature || "salary") === "salary";
	const sharedBill = (d) =>
		d.category === "daily" && d.lines?.some((r) => [2, 5, 12, 13].includes(r[0]));
	const payerLabel = (d) =>
		d.type === "wage" || sharedBill(d) ? unitName(d.bu) : unitOption(d.bu);
	function ownerHint(co) {
		const people = config.allocation_owners?.[co] || [];
		return people.length
			? tiny(tr("人事填报人 · ", "Responsable de RR. HH. · ") + esc(people.join(" / ")))
			: "";
	}
	const banks = (co, cur = currency(co)) =>
		config.banks.filter((b) => b.co === co && b.cur === cur);
	const coOpts = (reg) =>
		(state.section === "wage" ? codes() : access)
			.filter((c) => c !== "HK001" && c.startsWith(reg))
			.map((k) => [k, companies[k]]);
	function unitAccounts(rows, unit) {
		const choices = [];
		for (const row of rows) {
			if (!row.preferred) {
				choices.push({ ...row, rank: 0 });
				continue;
			}
			const preferred = row.preferred.includes(unit);
			if (row.designated && !preferred) continue;
			if (!config.can_manage_requests && (row.review || (!row.shared && !preferred)))
				continue;
			const rank = row.review ? 4 : preferred ? (row.shared ? 0 : 1) : row.shared ? 2 : 3;
			const tag = [
				tr("本 BU 常用 · 共享", "Preferida de la unidad · Compartida"),
				tr("本 BU 指定", "Asignada a la unidad"),
				tr("共享", "Compartida"),
				tr("其他 BU", "Otra unidad"),
				tr("待核对", "Por verificar"),
			][rank];
			const kind = row.personal ? tr("私户代付 · ", "Pago por cuenta personal · ") : "";
			choices.push({ ...row, rank, label: kind + row.label + " · " + tag });
		}
		return choices.sort((a, b) => a.rank - b.rank);
	}
	const ordinary = (d) =>
		d.type === "pay" && ["daily", "other"].includes(d.category) && !d.hours && !d.freight;
	const paymentAccounts = (d) => [
		...unitAccounts(
			banks(d.payer, d.cur).filter(
				(b) => !(b.personal || b.masked) || (ordinary(d) && section !== "desk")
			),
			fixedUnit(d) || d.bu
		),
		...(d.freight || d.hours
			? (config.cash_accounts || []).filter((a) => a.co === d.payer && a.cur === d.cur)
			: []),
	];
	const isPersonal = (d) =>
		ordinary(d) && paymentAccounts(d).some((a) => a.key === d.bank && a.personal);
	const personalHint = () =>
		tr(
			"私户代付 · 登记时须上传付款回单，发票选填。不自动写入个人日记账。",
			"Pago por cuenta personal · Al registrar el pago se requiere el comprobante. La factura es opcional. No se registra en el diario personal."
		);
	function ordinaryPayers(d) {
		const choices = coOpts("");
		if (
			ordinary(d) &&
			access.includes("HK001") &&
			unitAccounts(
				config.banks.filter((a) => a.co === "HK001"),
				d.bu
			).length
		)
			choices.push(["HK001", companies.HK001]);
		return payerChoices(d, choices);
	}
	function currenciesFor(d) {
		return ["CNY", "MXN", "USD", "EUR"]
			.filter(
				(cur) =>
					cur === currency(d.payer) ||
					cur === "USD" ||
					paymentAccounts({ ...d, cur }).length
			)
			.map((cur) => [cur, cur]);
	}
	function payerChoices(d, choices) {
		const unit = fixedUnit(d) || d.bu;
		return choices
			.map(([co, name]) => {
				const first =
					unitAccounts(banks(co, d.cur), unit)[0] ||
					(ordinary(d) &&
						unitAccounts(
							config.banks.filter((b) => b.co === co && b.designated),
							unit
						)[0]);
				const tag =
					first?.preferred && first.rank < 2
						? tr(" · 本 BU 指定", " · Asignada a la unidad")
						: "";
				return [co, name + tag, first?.rank ?? 5];
			})
			.sort((a, b) => a[2] - b[2]);
	}
	const bankOpts = (d) => {
		const list =
			ordinary(d) && section !== "desk"
				? unitAccounts(
						config.banks.filter((b) => b.co === d.payer),
						d.bu
				  ).map((b) => [b.key, b.cur + " · " + b.label])
				: paymentAccounts(d).map((x) => [x.key, x.label]);
		if (d.payer === "HK001")
			return [["", tr("选择付款账户", "Selecciona la cuenta")], ...list];
		const label =
			section === "desk"
				? tr("选择付款账户", "Selecciona la cuenta")
				: tr("由出纳选择", "Elige tesorería");
		return [["", label], ...list];
	};
	const periodLabel = (p) =>
		({
			week: tr("周薪", "Semanal"),
			half: tr("半月薪", "Quincenal"),
			month: tr("月薪", "Mensual"),
		}[p.cycle] +
		" · " +
		p.start +
		" – " +
		p.end);
	const periodName = (i) => periodLabel(periods[i][4]);
	function buildPeriods(previous) {
		periods = [];
		const current = new Date(today() + "T00:00:00Z"),
			day = 86400000;
		const iso = (d) => d.toISOString().slice(0, 10),
			year = current.getUTCFullYear(),
			month = current.getUTCMonth();
		const start = new Date(+current - ((current.getUTCDay() + 6) % 7) * day);
		function add(region, cycle, a, b) {
			const x = iso(a),
				y = iso(b);
			periods.push([region, cycle, null, x + " – " + y, { cycle, start: x, end: y }]);
		}
		if (codes().some((c) => c.startsWith("MX"))) {
			for (let i = -6; i <= 60; i++)
				add(
					"MX",
					"week",
					new Date(+start - i * 7 * day),
					new Date(+start + (6 - i * 7) * day)
				);
			for (let i = -2; i <= 14; i++) {
				const date = (d) => new Date(Date.UTC(year, month - i, d));
				add("MX", "half", date(16), new Date(Date.UTC(year, month - i + 1, 0)));
				add("MX", "half", date(1), date(15));
			}
		}
		if (codes().some((c) => c.startsWith("CN"))) {
			for (let i = -2; i <= 18; i++)
				add(
					"CN",
					"month",
					new Date(Date.UTC(year, month - i, 1)),
					new Date(Date.UTC(year, month - i + 1, 0))
				);
		}
		if (!previous) return currentPeriod(periods[0][1]);
		const { region, cycle, start: first, end } = previous;
		const i = periods.findIndex((p) => p[1] === cycle && p[4].start === first);
		if (i >= 0) return i;
		return (
			periods.push([
				region,
				cycle,
				null,
				first + " – " + end,
				{ cycle, start: first, end },
			]) - 1
		);
	}
	function currentPeriod(type) {
		let i = periods.findIndex((p) => p[1] === type && p[4].end < today());
		return i < 0 ? 0 : i;
	}
	function startWage(i) {
		const region = periods[i][0];
		const choices = codes()
			.filter((c) => c.startsWith(region))
			.map((c) => [c, companies[c]]);
		return {
			i,
			...periods[i][4],
			type: "wage",
			category: "wage",
			nature: "salary",
			region,
			attachments: [],
			date: today(),
			payer: payerChoices({ category: "wage", region }, choices)[0]?.[0],
			bank: "",
			people: [],
			rows: [],
		};
	}
	function expense(type, category = "daily") {
		if (category === "settlement")
			return { type, category, date: today(), settlements: [], dues: [] };
		const assigned = category === "daily" ? allocationCompanies() : [];
		const home = ["BUCN001", "BUMX006"].find((id) => assigned.includes(units[id]?.[0]));
		const bu =
				home ||
				allowedBU.find((id) => assigned.includes(units[id][0])) ||
				allowedBU.find((id) => access.includes(units[id][0])) ||
				allowedBU[0],
			payer = assigned.includes(units[bu]?.[0]) ? units[bu][0] : assigned[0] || access[0];
		return {
			type,
			category,
			attachments: [],
			splits: [],
			orders: [],
			party: "company",
			purpose: "",
			month: today().slice(0, 7),
			nature: category === "supplier" ? "advance" : category === "other" ? "deposit" : "",
			bu,
			entity: payer,
			payer,
			bank: "",
			date: today(),
			cur: currency(payer),
			payee: "",
			basis: "",
			...(category === "daily" ? { defaultFee: "", matrix: [{ bu, cells: [null] }] } : {}),
			lines: [[category === "daily" ? "" : type === "pay" ? 0 : 3, today(), "", 0]],
			file: "",
			proof: "",
			invoice: true,
		};
	}
	function freightDraft(rows = [], files = []) {
		const cur = rows.find((r) => r.currency)?.currency || "";
		const candidates = paymentCompanies(cur);
		const receivers = new Set(rows.map((r) => r.company));
		const entity =
			(receivers.size === 1 && access.find((k) => receivers.has(config.companies[k]))) ||
			(access.length === 1 ? access[0] : "");
		const payer = candidates.length === 1 ? candidates[0][0] : "";
		const d = {
			...expense("pay", "freight"),
			bu: "",
			entity,
			payer,
			cur: cur || currency(payer),
			invoice: false,
		};
		if (!rows.length) {
			d.freight = { mode: "direct", lines: [{ key: "" }] };
			d.lines = [[10, today(), "", 0]];
		} else {
			d.freight = {
				currency: cur,
				lines: rows,
				historical: rows.some((r) => r.historical),
				files,
			};
			d.lines = rows.map((r) => [
				10,
				today(),
				[r.tracking || sourceName(r), r.label].filter(Boolean).join(" · ").slice(0, 100),
				Math.round(Number(r.amount || 0) * 100),
			]);
		}
		return d;
	}
	function paymentCompanies(cur) {
		return coOpts("").filter(
			([co]) => !cur || currency(co) === cur || cur === "USD" || banks(co, cur).length
		);
	}
	const txt = (...pairs) => pairs.map((pair) => tr(...pair));
	const num = (n) => `<td class="num">${n}</td>`;
	const blank = (x) => `<div class="empty">${x}</div>`;
	const wageRows = (d) => d.parts.flatMap((p) => p.amounts || []);
	function issued(bu) {
		const p = state.w;
		return (
			bu &&
			(config.issued || []).some(
				(d) =>
					d.id !== correcting &&
					(d.nature || "salary") === state.w.nature &&
					d.cycle === p.cycle &&
					d.start === p.start &&
					d.units.includes(bu)
			)
		);
	}
	function check(v, checked, label, disabled = false) {
		return `<input type="checkbox" class="cursor-interaction" data-check="${v}" aria-label="${label}" ${
			checked ? "checked" : ""
		} ${disabled ? "disabled" : ""}>`;
	}
	function startPage() {
		const w = state.w,
			[reg, cycle] = periods[w.i];
		const set = periods.map((p, i) => [i, p[3]]).filter(([i]) => periods[i][1] === cycle);
		const mode = [
			["week", "墨西哥 · 周薪", "México · Semanal"],
			["half", "墨西哥 · 半月薪", "México · Quincenal"],
			["month", "中国 · 月薪", "China · Mensual"],
		]
			.filter(([c]) => periods.some((p) => p[1] === c))
			.map(([c, ...label]) => [currentPeriod(c), ...label]);
		const tabs = mode
			.map(([i, zh, es]) =>
				btn("cycle:" + i, tr(zh, es), "", `aria-pressed="${periods[i][1] === cycle}"`)
			)
			.join("");
		const fields = `<div class="fields payfields">
			${readField(tr("付款BU", "Unidad pagadora"), unitName(fixedUnit(w)))}
			${natureField(w, ["salary", "social", "housing"])}
			${select(tr("工资期间", "Periodo de nómina"), "period", set, w.i)}
			${select(tr("付款公司", "Empresa pagadora"), "payer", payerChoices(w, coOpts(reg)), w.payer)}
			${select(tr("付款账户", "Cuenta de pago") + " · " + currency(reg), "bank", bankOpts(w), w.bank)}
			${field(tr("计划付款日", "Fecha de pago"), "date", w.date, "date")}
		</div>`;
		const files = wagePreviewOnly() ? "" : evidence(w);
		const entry =
			correcting && findDoc()?.people
				? ""
				: `<div class="tabs">${btn(
						"entry:summary",
						tr("按 BU 汇总", "Por unidad"),
						"",
						`aria-pressed="${!w.people}"`
				  )}
			${btn(
				"entry:people",
				tr("按员工明细", "Por empleado"),
				"",
				`aria-pressed="${!!w.people}"`
			)}</div>`;
		const notes = `<div class="fields op-sheet">
			<label>${tr(
				"知识库链接",
				"Enlace a la hoja"
			)}<input type="url" data-k="sheet_url" placeholder="https://…" maxlength="2048" value="${esc(
			w.sheet_url
		)}"></label>
			<label>${tr(
				"备注（选填）",
				"Nota (opcional)"
			)}<textarea rows="1" data-k="payroll_note" maxlength="500">${esc(
			w.payroll_note
		)}</textarea></label></div>`;
		return [
			categoryTabs("wage") +
				`<div class="stack"><div class="pair"><div class="tabs">${tabs}</div>${entry}</div>${fields}${ownerHint(
					w.payer
				)}</div>` +
				wageEditor(w) +
				notes +
				files,
			wageFooter(),
		];
	}
	const selectedWages = () => state.w.rows.filter((r) => !r.skip && !issued(r.bu));
	function difference(delta) {
		if (!delta) return badge(tr("已分完", "Completo"), "green");
		const label = delta > 0 ? tr("待分 ", "Falta ") : tr("超分 ", "Exceso ");
		return badge(label + money(Math.abs(delta)), delta > 0 ? "orange" : "red");
	}
	function summarize(groups) {
		const result = new Map();
		for (const splits of groups)
			for (const { bu, sum } of splits) {
				if (!bu || !sum) continue;
				const entry = result.get(bu) || { bu, sum: 0, count: 0 };
				entry.sum += sum;
				entry.count++;
				result.set(bu, entry);
			}
		return [...result.values()];
	}
	function employeeProblem(people) {
		const seen = new Set(),
			valid = wageUnits();
		if (!people.length || people.length > 2000)
			return tr("请填写 1 至 2000 名员工", "Indica entre 1 y 2000 empleados");
		for (const [i, p] of people.entries()) {
			const row = tr(`第 ${i + 1} 行 · `, `Fila ${i + 1} · `);
			if (
				!p.id.trim() ||
				!p.name.trim() ||
				p.id.length > 40 ||
				p.name.length > 100 ||
				!p.sum
			)
				return row + tr("请核对工号、姓名和金额", "Verifica número, nombre e importe");
			const id = p.id.trim().toUpperCase();
			if (seen.has(id))
				return (
					row +
					tr(
						"工号重复，请在同一员工下增加 BU",
						"Empleado repetido. Añade otra unidad en la misma fila"
					)
				);
			seen.add(id);
			const invalid = p.splits.find((s) => s.bu && !valid.includes(s.bu));
			if (invalid) return invalidUnit(i + 1, invalid.bu);
			if (
				!p.splits.length ||
				new Set(p.splits.map((s) => s.bu)).size !== p.splits.length ||
				p.splits.some((s) => !s.bu || !s.sum)
			)
				return (
					row +
					tr(
						"请核对承担 BU 和金额，同一人不能重复选 BU",
						"Revisa los importes y no repitas unidades para el mismo empleado"
					)
				);
			if (p.splits.some((s) => issued(s.bu)))
				return row + tr("该 BU 本期已申请", "La unidad ya tiene solicitud del periodo");
			if (p.sum !== total(p.splits))
				return (
					row + id + tr(" 分摊与金额不符", " · El reparto no coincide con el importe")
				);
		}
	}
	const wageAmountLabel = () =>
		salary(state.w)
			? tr("实发金额", "Neto a pagar")
			: natureNames()[state.w.nature] + tr("金额", "");
	const personBalance = (p) =>
		p.sum ? difference(p.sum - total(p.splits)) : tiny(tr("待填金额", "Falta el importe"));
	function peopleTable(w) {
		const choices = unitChoices(wageUnits());
		const headers = txt(["工号", "N.º empleado"], ["姓名", "Nombre"]).concat(
			"#" + wageAmountLabel(),
			tr("承担 BU", "Unidad responsable"),
			"#" + tr("承担金额", "Importe"),
			tr("分摊进度", "Reparto"),
			""
		);
		const rows = w.people
			.map((p, i) => {
				const cells = p.splits
					.map(
						(s, j) => `<div class="op-person-split">
				<select data-person-bu="${i}:${j}" aria-label="BU ${i + 1} · ${j + 1}">${wageOptions(
							choices,
							s.bu
						)}</select>
				${amountInput("person-part", i + ":" + j, s.sum)}
				${btn(
					"person-minus:" + i + ":" + j,
					icon("x"),
					"quiet",
					`aria-label="${tr("移除 BU", "Quitar unidad")}" ${
						p.splits.length === 1 ? "disabled" : ""
					}`
				)}
			</div>`
					)
					.join("");
				const person = (key, limit, label) =>
					`<input type="text" maxlength="${limit}" data-person="${i}:${key}" value="${esc(
						p[key]
					)}" aria-label="${label} ${i + 1}">`;
				return `<tr><td>${person("id", 40, headers[0])}</td><td>${person(
					"name",
					100,
					headers[1]
				)}</td>
				<td>${amountInput("person-sum", i, p.sum)}</td><td colspan="2">${cells}
				${
					p.splits.some((s) => issued(s.bu))
						? badge(tr("本期已申请", "Ya solicitada"), "orange")
						: ""
				}</td>
				<td><div data-owed="${i}">${personBalance(p)}</div>
				${btn("person-plus:" + i, "＋ BU", "link")}</td>
				<td>${btn(
					"wage-drop:" + i,
					icon("x"),
					"quiet",
					`aria-label="${tr("删除员工", "Eliminar empleado")} ${i + 1}"`
				)}</td></tr>`;
			})
			.join("");
		return `<div class="stack"><div class="pair"><h2>${tr(
			"员工明细",
			"Detalle por empleado"
		)}</h2><div class="line">
			${btn("paste", icon("paste") + tr("导入 Excel / 粘贴", "Importar Excel / Pegar"))}
			${btn("wage-line", icon("plus") + tr("增加员工", "Agregar empleado"))}</div></div>
			${
				rows
					? grid(headers, rows, "op-people")
					: blank(
							tr(
								"从 Excel 导入工资表，或逐人填写金额和承担 BU。",
								"Importa la nómina de Excel o agrega empleados y sus unidades."
							)
					  )
			}
			<div class="op-bu-summary" data-wage-summary>${peopleSummary(w)}</div></div>`;
	}
	function peopleSummary(w) {
		return summarize(w.people.map((p) => p.splits))
			.map((s) => `<span>${esc(unit(s.bu))} <b>${money(s.sum)}</b></span>`)
			.join("");
	}
	function syncUnitPicker() {
		const n = root.querySelectorAll("[data-add-bu]:checked").length;
		const ok = root.querySelector('[data-a="add-units"]');
		ok.disabled = !n;
		ok.textContent = tr("加入所选 BU", "Agregar selección") + (n ? ` (${n})` : "");
	}
	function wagePicker(w) {
		const add = wageUnits().filter((b) => !issued(b) && !w.rows.some((r) => r.bu === b));
		if (!add.length) return tiny(tr("本期无可新增 BU", "No quedan unidades disponibles"));
		const title = tr("选择承担 BU", "Seleccionar unidades");
		return (
			btn("pick-units", icon("plus") + title, "primary", 'aria-haspopup="dialog"') +
			`<dialog class="op-unit-picker" aria-label="${title}">
				<div class="pair"><h2>${title}</h2>${tiny(
				wageRegion() === "CN"
					? tr("中国 · 月薪", "China · Mensual")
					: tr("墨西哥", "México")
			)}</div>
				<div class="op-unit-list">${add
					.map(
						(b) => `<label title="${esc(unitOption(b))}">
					<input type="checkbox" data-add-bu="${b}"><span>${esc(unit(b))}</span><small>${b}</small>
				</label>`
					)
					.join("")}</div>
				<div class="actions">${btn("cancel-units", tr("取消", "Cancelar"), "quiet")}
					${btn("add-units", tr("加入所选 BU", "Agregar selección"), "primary", "disabled")}</div>
			</dialog>`
		);
	}
	function wageEditor(w) {
		if (w.people) return peopleTable(w);
		const choices = unitChoices(wageUnits());
		const free = w.rows.filter((r) => !issued(r.bu));
		const headers = [
			"!" +
				check(
					"all",
					!!free.length && free.every((r) => !r.skip),
					tr("全选", "Todas"),
					!free.length
				),
			...txt(
				["费用承担 BU", "Unidad responsable"],
				["人数（选填）", "Personas (opcional)"],
				["金额", "Importe"],
				["", ""]
			),
		];
		const lines = w.rows
			.map((r, i) => {
				const locked = issued(r.bu);
				return `<tr><td class="check">${check(
					i,
					!locked && !r.skip,
					r.bu || tr("选择行 ", "Seleccionar fila ") + (i + 1),
					locked
				)}</td>
				<td><select data-wbu="${i}" aria-label="BU ${i + 1}">${wageOptions(choices, r.bu)}</select>
				${locked ? badge(tr("已申请", "Ya solicitada")) : ""}</td>
				<td><input type="number" data-wcount="${i}" min="1" max="999999" value="${
					r.count || ""
				}" aria-label="${tr("人数", "Personas")} ${i + 1}"></td>
				<td>${amountInput("wsum", i, r.sum)}</td>
				<td>${btn(
					"wage-drop:" + i,
					icon("x"),
					"quiet",
					`aria-label="${tr("删除行 ", "Eliminar fila ")}${i + 1}"`
				)}</td></tr>`;
			})
			.join("");
		return `<div class="stack"><div class="pair"><h2>${natureNames()[w.nature]}</h2>
			<div class="line">${btn("paste", icon("paste") + tr("从 Excel 粘贴", "Pegar desde Excel"))}
			${wagePicker(w)}</div></div>
			${lines ? grid(headers, lines, "op-wages") : ""}</div>`;
	}
	function wageFooter() {
		const w = state.w,
			rows = w.people || selectedWages().filter((r) => r.bu);
		const detail = w.people
			? wageAmountLabel() +
			  " · " +
			  new Set(rows.map((p) => p.id.trim().toUpperCase()).filter(Boolean)).size +
			  tr(" 人", " personas")
			: tr("已选 ", "Selección ") +
			  rows.length +
			  " BU" +
			  (rows.every((r) => r.count)
					? " · " + total(rows, "count") + tr(" 人", " personas")
					: "");
		return bar(
			total(rows),
			currency(w.payer),
			detail,
			btn(
				"preview",
				(wagePreviewOnly()
					? tr("预览", "Vista previa")
					: tr("核对并提交", "Revisar y enviar")) + icon("arrow"),
				"primary",
				rows.length && w.date ? "" : "disabled"
			)
		);
	}
	let wageFile = null;
	async function importSheet(file, sheet = "") {
		if (file) {
			if (!/\.xlsx$/i.test(file.name) || file.size > 5 * 1024 * 1024)
				return fail(
					tr("请选择 5 MB 以内的 .xlsx 文件。", "Elige un .xlsx de hasta 5 MB.")
				);
			wageFile = { filename: file.name, workbook: await readWorkbook(file) };
		}
		imported = null;
		paste = "";
		wageFile.sheet = sheet;
		render();
		const result = await call("wage_sheet", { workbook: wageFile.workbook, sheet });
		Object.assign(wageFile, { sheets: result.sheets, sheet: result.sheet });
		paste = result.text;
		render();
		if (paste.trim()) verifyPaste();
	}
	const personHeader = () => [
		tr("工号", "N.º empleado"),
		tr("姓名", "Nombre"),
		wageAmountLabel(),
		tr("承担 BU", "Unidad responsable"),
		tr("承担金额", "Importe"),
	];
	function personImport() {
		const sheet = wageFile?.sheets;
		const headers = personHeader();
		const sample = headers.join("\t") + "\n001\tAna\t8000\t" + wageUnits()[0] + "\t8000";
		const label = tr("从 Excel 粘贴", "Pegar desde Excel");
		const upload = wagePreviewOnly()
			? ""
			: `<label class="op-upload">${icon("file")}${
					esc(wageFile?.filename) || tr("导入 Excel", "Importar Excel")
			  }
			<input type="file" accept=".xlsx" data-wage-file aria-label="Excel"></label>`;
		const body = `<div class="stack"><div class="pair"><h2>${periodName(
			state.w.i
		)}</h2><div class="actions">
			${
				wagePreviewOnly()
					? ""
					: btn("wage-template", tr("下载模板", "Descargar plantilla"), "link")
			}${upload}</div></div>
			${
				sheet?.length > 1
					? select(
							tr("工作表", "Hoja"),
							"wage-sheet",
							[
								["", tr("请选择工作表", "Elige una hoja")],
								...sheet.map((s) => [s, s]),
							],
							wageFile.sheet
					  )
					: ""
			}
			<strong>${headers.join("　")}</strong>
			${tiny(
				tr(
					"每行一个承担 BU。只由一个 BU 承担时可省略最后一列。跨 BU 请重复工号、姓名和同一总额，最后一列填各自承担金额。",
					"Una unidad por fila. Para varias unidades repite número, nombre e importe total. En la última columna indica la parte de cada unidad. Con una sola unidad puedes omitirla."
				)
			)}
			<label>${label}<textarea data-k="paste" spellcheck="false" rows="7" placeholder="${esc(
			sample
		)}">${esc(paste)}</textarea></label>
			<div class="pair">${btn("fill", tr("带入本期草稿", "Usar borrador"), "link")}${tiny(
			tr("确认导入后替换本期员工明细", "Al confirmar se reemplazan las filas del borrador")
		)}</div>
			<details><summary>${tr("业务单元编码", "Códigos de unidad")}</summary>${tiny(
			esc(wageUnits().map(unitOption).join(" / "))
		)}</details>
			${
				imported
					? itemDetail({
							people: imported,
							cur: currency(wageRegion()),
							nature: state.w.nature,
					  })
					: ""
			}</div>`;
		return [
			body,
			bar(
				total(imported || []),
				currency(wageRegion()),
				(imported?.length || 0) + tr(" 人", " personas"),
				btn("cancel-paste", tr("取消", "Cancelar")) +
					btn(
						imported ? "apply" : "verify",
						imported ? tr("确认导入", "Importar") : tr("校验明细", "Validar"),
						"primary"
					)
			),
		];
	}
	function parsePeople() {
		const people = new Map();
		const lines = paste.split(/\r?\n/).filter((l) => l.trim());
		if (
			lines.length &&
			!cents(lines[0].split("\t")[2]) &&
			/^(工号|员工编号|N\.?º? empleado|ID|Número de empleado)$/i.test(
				lines[0].split("\t")[0].trim()
			)
		)
			lines.shift();
		if (lines.length > 5000) return fail(tr("每次最多 5000 行明细", "Máximo 5000 filas"));
		for (const [i, line] of lines.entries()) {
			const cells = line.split("\t").map((v) => v.trim());
			const [code, name, raw, unitCode, part] = cells;
			const id = code.toUpperCase(),
				sum = cents(raw),
				bu = unitCode?.toUpperCase();
			const p = people.get(id) || { id, name, sum, splits: [] };
			if (cells.length < 4 || cells.length > 5 || p.name !== name || p.sum !== sum)
				return fail(
					tr(
						`第 ${i + 1} 行请核对列顺序，同一工号的姓名、总额须一致`,
						`Fila ${i + 1}. Verifica las columnas, el nombre y el total por empleado`
					)
				);
			p.splits.push({ bu, sum: part ? cents(part) : sum });
			people.set(id, p);
		}
		const rows = [...people.values()],
			problem = employeeProblem(rows);
		if (problem) return fail(problem);
		imported = rows;
		render();
	}
	const wageText = (rows) =>
		rows.map((r) => [r.bu, r.count || "", (r.sum / 100).toFixed(2)].join("\t")).join("\n");
	function pastePage() {
		if (state.w.people) return personImport();
		const list = wageUnits().map(unitOption).join(" / ");
		const msg = tr(
			"从 Excel 粘贴 BU 编码、金额两列。也可在中间加一列人数。",
			"Pega dos columnas de Excel, código de BU e importe. Puedes incluir el número de personas entre ellas."
		);
		return [
			`<div class="stack"><h2>${periodName(
				state.w.i
			)}</h2><label>${msg}<textarea data-k="paste" rows="6" placeholder="${
				wageUnits()[0] || "BU"
			}    12,000.00">${esc(paste)}</textarea></label><div class="pair">${btn(
				"fill",
				tr("带入本期草稿", "Usar borrador"),
				"link"
			)}<span class="subdued">${tr(
				"确认后替换本期草稿",
				"Sustituye el borrador de este periodo"
			)}</span></div><details><summary class="cursor-interaction">${tr(
				"业务单元编码",
				"Códigos de unidad"
			)}</summary><div class="subdued">${esc(list)}</div></details>${
				imported
					? info(
							tr("校验通过 · ", "Válido · ") +
								imported.length +
								tr(" 个业务单元", " unidades"),
							"check"
					  )
					: ""
			}</div>`,
			bar(
				total(imported || []),
				currency(wageRegion()),
				tr("待导入金额", "Importe a importar"),
				btn("cancel-paste", tr("取消", "Cancelar")) +
					btn(
						imported ? "apply" : "verify",
						imported ? tr("确认导入", "Importar") : tr("校验汇总", "Validar"),
						"primary"
					)
			),
		];
	}
	function cents(raw) {
		const s = String(raw).trim();
		if (!/^(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,2})?$/.test(s)) return 0;
		return Math.round(Number(s.replaceAll(",", "")) * 100);
	}
	function verifyPaste() {
		if (state.w.people) return parsePeople();
		const rows = [],
			seen = new Set();
		let width;
		for (const s of paste.split(/\r?\n/).filter((r) => r.trim())) {
			const cols = s.includes("\t")
				? s.split("\t").map((x) => x.trim())
				: s.trim().split(/\s+/);
			// Existing exports may still begin with a company code. Never use it for allocation.
			if (cols.length === 4 && /^(CN|MX)\d{3}$/i.test(cols[0])) cols.shift();
			width ??= cols.length;
			if (cols.length !== width)
				return fail(
					tr(
						"每行列数应一致，请核对 BU 和金额",
						"Revisa las columnas y el importe de cada fila"
					)
				);
			if (!rows.length && /^(BU( 编码)?|业务单元|承担 BU|Código de BU)$/i.test(cols[0])) {
				if (
					![2, 3].includes(width) ||
					!/(金额|总额|工资|社保|公积金|importe|monto|total|amount)/i.test(
						cols.at(-1)
					) ||
					(width === 3 && !/(人数|personas|empleados|headcount)/i.test(cols[1]))
				)
					return fail(
						tr(
							"表头顺序应为 BU、金额，或 BU、人数、金额",
							"Usa BU e importe, o BU, personas e importe"
						)
					);
				continue;
			}
			if (cols.length === 2) cols.splice(1, 0, "");
			const [id, n, v] = cols,
				bu = id.toUpperCase(),
				sum = cents(v);
			if (bu && !wageUnits().includes(bu)) return fail(invalidUnit(rows.length + 1, bu));
			if (
				cols.length !== 3 ||
				!bu ||
				(n && !/^[1-9]\d{0,5}$/.test(n)) ||
				!sum ||
				seen.has(bu) ||
				issued(bu)
			)
				return fail(
					tr(
						`第 ${rows.length + 1} 行请核对 BU 编码、人数和金额，每个 BU 仅一行。`,
						`Fila ${
							rows.length + 1
						}. Verifica unidad, personas e importe. No repitas unidades.`
					)
				);
			seen.add(bu);
			rows.push({ bu, count: n ? Number(n) : null, sum });
		}
		if (!rows.length) return fail(tr("请粘贴 BU 和金额", "Pega la unidad y el importe"));
		imported = rows;
		render();
	}
	function categories() {
		return txt(
			["维修保养", "Mantenimiento"],
			["办公用品", "Papelería"],
			["水电费", "Servicios"],
			["市内交通", "Transporte"],
			["差旅住宿", "Hospedaje"],
			["租金", "Alquiler"],
			["软件服务", "Software"],
			["市场推广", "Publicidad"],
			["车辆费用", "Vehículos"],
			["其他支出", "Otros"],
			["物流费用", "Logística"],
			["法律服务", "Servicios legales"],
			["水费", "Agua"],
			["电费", "Electricidad"],
			["计时委外", "Servicio por hora"]
		);
	}
	const lineSum = (d) => d.lines.reduce((s, v) => s + v[3], 0);
	const categoryNames = () => ({
		supplier: tr("供应商付款", "Proveedores"),
		freight: tr("物流付款", "Logística"),
		daily: tr("日常费用", "Gastos diarios"),
		wage: tr("工资社保公积金", "Nómina, seguridad social y vivienda"),
		other: tr("其他付款", "Otros pagos"),
		settlement: tr("BU 应付", "Saldos por pagar de BU"),
	});
	const flowNames = () => ({
		split: tr("分摊确认", "Confirmación de reparto"),
		payment: tr("付款审批", "Autorización de pago"),
		finance: tr("财务审核", "Revisión financiera"),
		cashier: tr("出纳登记", "Registro de tesorería"),
		paid: tr("已登记", "Registrado"),
		back: tr("已退回", "Devuelta"),
	});
	const natureNames = () => ({
		salary: tr("工资", "Nómina"),
		social: tr("社保", "Seguridad social"),
		housing: tr("公积金", "Fondo de vivienda"),
		advance: tr("预付款", "Anticipo"),
		progress: tr("进度款", "Pago parcial"),
		final: tr("尾款", "Liquidación"),
		monthly: tr("月结款", "Pago mensual"),
		deposit: tr("保证金 / 押金", "Depósito"),
		refund: tr("客户退款", "Reembolso a cliente"),
		government: tr("政府规费", "Derechos"),
		other: tr("其他款项", "Otros"),
		hourly: categories()[14],
	});
	const requestLabel = (d) =>
		d.nature === "hourly" ? natureNames().hourly : categoryNames()[d.category];
	const unitChoices = (ids = allowedBU) => [
		["", tr("选择 BU", "Elige unidad")],
		...ids.map((b) => [b, unitOption(b)]),
	];
	const categoryTabs = (active) =>
		linked || correcting
			? ""
			: !access.length
			? `<h2>${categoryNames().settlement}</h2>`
			: `<div class="op-types">${Object.entries(categoryNames())
					.filter(([k]) => k !== "settlement" || config.grants.settlement?.length)
					.map(([k, v]) =>
						btn("category:" + k, v, "quiet", `aria-pressed="${k === active}"`)
					)
					.join("")}</div>`;
	const fixedUnit = (d) => {
		const reg = d.entity?.slice(0, 2) || d.region;
		if (d.category === "wage") return reg === "CN" ? "BUCN001" : "BUMX006";
		return d.orders?.find((x) => x.bu)?.bu;
	};
	const natureField = (d, keys) =>
		select(
			tr("款项类型", "Tipo de pago"),
			"nature",
			keys.map((k) => [k, natureNames()[k]]),
			d.nature
		);
	const readField = (label, value) =>
		`<label>${label}<input readonly value="${esc(value)}"></label>`;
	function evidence(d) {
		const summary = d.type === "wage" && !d.people;
		const existing = (d.invoices || []).map((r) => esc(r.file)).join(" · ");
		const files = (d.attachments || [])
			.map(
				(r, i) =>
					`<span class="file">${esc(r.file)}${btn("unbill:" + i, "×", "quiet")}</span>`
			)
			.join("");
		return `<div class="stack"><div class="line files">
			${
				!d.file && d.freight?.historical && d.freight.files?.length
					? `<select data-support aria-label="${tr("随单凭证", "Soporte del envío")}">
				${opt([["", tr("选用随单凭证", "Usar soporte del envío")], ...d.freight.files], "")}</select>`
					: ""
			}
			${
				d.file
					? `<span class="file">${icon("file")} ${esc(d.file)}${btn(
							"detach",
							icon("x"),
							"quiet"
					  )}</span>`
					: btn("attach", icon("file") + tr("上传凭证", "Adjuntar comprobante"))
			}
			${
				salary(d) ? "" : btn("bill", icon("file") + tr("上传发票", "Adjuntar factura"))
			} ${existing} ${files}</div>
			${tiny(
				isPersonal(d)
					? personalHint()
					: summary
					? salary(d)
						? tr(
								"申请时附链接或上传凭证，登记付款前需补齐工资凭证。",
								"Incluye un enlace o comprobante. El comprobante se requiere al registrar el pago."
						  )
						: tr(
								"申请时附链接或上传附件，公户登记付款前需补齐发票。",
								"Incluye un enlace o archivo. La factura se requiere al registrar el pago empresarial."
						  )
					: salary(d)
					? tr(
							"工资只需上传凭证，无需发票。",
							"Adjunta el comprobante de nómina. No se requiere factura."
					  )
					: tr(
							"公户付款最迟在出纳登记时上传发票。凭证与发票分别上传。",
							"Para cuentas empresariales, adjunta la factura a más tardar en tesorería. El comprobante se adjunta por separado."
					  )
			)}</div>`;
	}
	let orderRows = [],
		orderNext = null,
		orderOffset = 0,
		search = "",
		drafts = {};
	const supplierDrafts = [];
	const orderLimit = (d, item) =>
		d.nature === "advance" && item.trade ? item.trade.available : item.available;
	function rememberSupplier(d) {
		if (d && (d.orders?.length || d.purpose || d.bank || d.file || d.attachments?.length)) {
			supplierDrafts.push({ draft: d, search });
		}
	}
	function selectOrder(d, item) {
		const sum = item.trade
			? d.nature === "advance"
				? item.trade.suggested
				: 0
			: item.available;
		d.orders.push({ ...item, originalUnit: item.unit, sum });
	}
	async function fetchOrders(offset = 0) {
		const result = (
			await frappe.call({
				method: "deeplinkerp_branding.services.operation_orders.choices",
				type: "POST",
				args: { search, offset, operation: correcting || "" },
			})
		).message;
		orderRows = result.items;
		orderOffset = offset;
		orderNext = result.next;
		render();
	}
	function syncOrders(d) {
		const first = d.orders[0];
		d.payee = first?.supplier || "";
		if (first) {
			const co = access.find((k) => config.companies[k] === first.company);
			if (d.entity !== co || d.cur !== first.cur) {
				d.entity = co;
				d.payer = co;
				d.bank = "";
			}
			d.cur = first.cur;
			const unit = fixedUnit(d);
			if (unit && unit !== d.bu) {
				d.bu = unit;
				d.bank = "";
			}
		}
		d.lines = d.orders.map((row) => [9, d.date, row.name, row.sum]);
	}
	function purchase(d) {
		const first = d.orders[0];
		const shown = [
			...d.orders,
			...orderRows.filter((x) => !d.orders.some((o) => o.name === x.name)),
		];
		const rows = shown
			.map((item, i) => {
				const n = d.orders.indexOf(item);
				const mismatch =
					first &&
					(first.supplier !== item.supplier ||
						first.cur !== item.cur ||
						first.company !== item.company ||
						(item.bu && fixedUnit(d) && item.bu !== fixedUnit(d)));
				const advance = d.nature === "advance" && item.trade;
				const available = orderLimit(d, item);
				const off = item.blocked || !available || mismatch;
				const owner = item.originalUnit || (n < 0 && item.unit);
				return `<tr><td><input type="checkbox" data-order="${i}" aria-label="${esc(
					item.name
				)}" ${n >= 0 ? "checked" : off ? "disabled" : ""}></td>
				<td>${esc(item.name)}${tiny(esc(item.supplier_name || item.supplier))}${
					item.trade ? tiny(esc(item.trade.label)) : ""
				}</td>
				<td class="word">${esc(item.blocked || item.item)}${tiny(esc(item.company))}</td>
				<td>${
					owner
						? esc(config.unit_labels?.[owner] || owner)
						: n < 0
						? "—"
						: `<select aria-label="BU" data-owner="${n}">${opt(
								unitChoices(),
								item.unit
						  )}</select>`
				}</td>
				${num(item.total ? money(item.total) + tiny(item.cur) : "—")}${num(money(item.paid || 0))}${num(
					money(item.pending || 0)
				)}
				${num(
					money(available || 0) +
						(advance?.suggested
							? tiny(tr("建议本次付 ", "Sugerido ") + money(advance.suggested))
							: "")
				)}<td>${n < 0 ? "" : amountInput("order-sum", n, item.sum)}</td></tr>`;
			})
			.join("");
		d.shown = shown;
		return `<div class="stack"><div class="pair"><h2>${tr(
			"采购订单",
			"Órdenes de compra"
		)}</h2><div class="line op-search">
			${
				supplierDrafts.length && !correcting
					? btn(
							"supplier-restore",
							tr("切换草稿", "Cambiar borrador") + " (" + supplierDrafts.length + ")"
					  )
					: ""
			}
			<input type="search" data-k="lookup" placeholder="${tr(
				"订单、供应商、物料、BU",
				"Orden, proveedor, artículo o BU"
			)}" value="${esc(search)}">
			${btn("lookup", tr("搜索", "Buscar"))}${
			orderOffset ? btn("orderprev", tr("上一页", "Anterior")) : ""
		}
			${orderNext != null ? btn("ordernext", tr("下一页", "Siguiente")) : ""}</div></div>
			${
				rows
					? grid(
							txt(
								["!", "!"],
								["订单 / 供应商", "Orden / Proveedor"],
								["物料 / 公司", "Artículo / Empresa"],
								["需求 BU", "Unidad"],
								["#订单金额", "#Total"],
								["#已付", "#Pagado"],
								["#申请中", "#En curso"],
								["#可申请", "#Disponible"],
								["本次申请", "Solicitado"]
							),
							rows,
							"op-orders"
					  )
					: blank(
							tr(
								"没有符合条件的已提交采购订单",
								"No hay órdenes confirmadas para esta búsqueda"
							)
					  )
			}
			${tiny(
				tr(
					"同一采购公司、供应商和币种的订单可合并付款。",
					"Agrupa órdenes de la misma empresa, proveedor y moneda."
				)
			)}</div>`;
	}
	const amountInput = (
		key,
		i,
		sum,
		label = tr("金额", "Importe") + " " + (typeof i === "number" ? i + 1 : i)
	) =>
		`<input type="number" min="0" step="0.01" aria-label="${esc(
			label
		)}" data-${key}="${i}" value="${sum ? (sum / 100).toFixed(2) : ""}">`;
	function orderShares(d) {
		const groups = new Map();
		for (const o of d.orders) {
			const x = groups.get(o.unit) || { bu: o.unit, sum: 0, fee: 0, spread: 0 };
			x.sum += o.sum;
			const scale = (v, n) => Math.sign(v) * Math.round((Math.abs(v) * n) / o.total);
			for (const key of ["fee", "spread"])
				x[key] +=
					scale(o[key], o.paid + o.pending + o.sum) - scale(o[key], o.paid + o.pending);
			groups.set(o.unit, x);
		}
		return [...groups.values()].map((r) => ({ ...r, total: r.sum + r.fee + r.spread }));
	}
	function freightShares(d) {
		if (!d.freight?.lines.some((r) => r.splits?.length)) return null;
		const totals = new Map();
		d.freight.lines.forEach((line, i) => {
			const splits = line.splits?.length ? line.splits : [{ bu: d.bu, pct: 100 }];
			let cumulative = 0,
				previous = 0;
			for (const { bu, pct } of splits) {
				cumulative += Math.round(Number(pct) * 100);
				const target = Number(
					(BigInt(d.lines[i][3] || 0) * BigInt(cumulative) + 5000n) / 10000n
				);
				totals.set(bu, (totals.get(bu) || 0) + target - previous);
				previous = target;
			}
		});
		return [...totals].filter(([, sum]) => sum).map(([bu, sum]) => ({ bu, sum }));
	}
	function distribution(d) {
		if (d.category === "supplier")
			return `<div data-estimate>${
				d.orders.length ? shareSummary({ ...d, shares: orderShares(d) }) : ""
			}</div>`;
		const shares = freightShares(d);
		if (shares)
			return (
				tiny(
					tr(
						"按每票批准比例分摊本次金额，未指定比例的历史单由付款 BU 承担。",
						"Según los porcentajes aprobados por envío. Sin reparto histórico, paga la BU solicitante."
					)
				) + `<div data-freight-shares>${shareSummary({ ...d, shares })}</div>`
			);
		const manual = d.shared;
		const options = manual
			? d.splits
					.map(
						(s, i) => `<tr><td><select data-unit="${i}" aria-label="BU">${opt(
							unitChoices(),
							s.bu
						)}</select></td>
			<td>${amountInput("split", i, s.sum)}</td><td>${btn("drop:" + i, icon("x"), "quiet")}</td></tr>`
					)
					.join("")
			: "";
		return `<div class="stack"><div class="pair"><div class="line"><h2>${tr(
			"费用分摊",
			"Reparto"
		)}</h2>
			<label class="line"><input type="checkbox" data-share="1" ${manual ? "checked" : ""}>${tr(
			"按 BU 分摊",
			"Repartir por unidad"
		)}</label></div>
			${manual ? btn("split", icon("plus") + tr("增加 BU", "Agregar unidad")) : ""}</div>
			${sharedBill(d) ? ownerHint(d.entity) : ""}
			${
				manual
					? grid(
							txt(
								["承担 BU", "Unidad responsable"],
								["承担金额", "Importe"],
								["", ""]
							),
							options,
							"op-splits"
					  )
					: ""
			}
			<span class="tiny" data-balance>${splitHint(d)}</span></div>`;
	}
	const splitHint = (d) =>
		d.shared
			? tr("分摊合计 ", "Distribuido ") +
			  money(total(d.splits)) +
			  " · " +
			  tr("未分摊 ", "Restante ") +
			  money(lineSum(d) - total(d.splits))
			: tr("付款 BU 自行承担", "A cargo de la unidad pagadora");
	const feeName = (label) =>
		label === "freight"
			? tr("运费", "Flete")
			: state.es
			? {
					运费: "Flete",
					清关费: "Despacho aduanero",
					进口税费: "Impuestos de importación",
					国际海运费: "Flete marítimo",
					国际快递费: "Mensajería internacional",
					国际空运费: "Flete aéreo",
					目的地配送费: "Entrega local",
					当地配送费: "Entrega local",
					当地快递费: "Mensajería local",
					快递附加费: "Recargo de envío",
					海关查验费: "Inspección aduanera",
					港口杂费: "Gastos portuarios",
					其他物流费: "Otros gastos de logística",
			  }[label] || label
			: label;
	const feeChoice = () => [
		["", tr("选择费用", "Elige concepto")],
		...Object.entries(config.freight_types || {}).map(([k, v]) => [k, feeName(v)]),
	];
	const freightID = (r) => JSON.stringify([r.name, r.key]);
	const shipmentCount = (rows) => new Set(rows.map((r) => r.name)).size;
	const postingCompanyLabel = (rows) =>
		shipmentCount(rows) > 1
			? tr("账单入账公司", "Empresa que registra la factura")
			: tr("费用归属公司", "Empresa que registra el gasto");
	const waybill = (h) => h.waybill_no || h.container_no || h.sea_bill_no || h.batch_no;
	const sourceName = (r) => r.batch_no || (r.historical ? "" : r.name);
	const sourceCell = (r) =>
		`<strong class="op-waybill">${esc(r.tracking || sourceName(r))}</strong>${
			r.tracking && sourceName(r)
				? tiny(
						(r.batch_no ? tr("核算批次 ", "Lote ") : tr("物流单 ", "Envío ")) +
							esc(sourceName(r))
				  )
				: ""
		}`;
	function freightGrid(heads, rows, cls = "", sources = []) {
		// The first two columns belong to the shipment. Keep every input's original line index.
		const spans = [];
		let first = 0;
		sources.forEach((r, i) => {
			if (
				!r.name ||
				r.name !== sources[first].name ||
				r.statement_method !== sources[first].statement_method
			)
				first = i;
			spans[i] = 0;
			spans[first]++;
		});
		const body = rows
			.map(
				(cells, j) =>
					`<tr>${cells
						.map((value, i) => {
							if (i < 2 && spans[j] === 0) return "";
							const span = i < 2 && spans[j] > 1 ? ` rowspan="${spans[j]}"` : "";
							const label = heads[i].replace(/^[#!]/, "");
							return `<td${span} class="${
								heads[i].startsWith("#") ? "num" : heads[i] === "!" ? "check" : ""
							}" data-label="${esc(label)}">${value}</td>`;
						})
						.join("")}</tr>`
			)
			.join("");
		return grid(heads, body, "op-freight" + cls);
	}
	let picker = null;
	const importLabel = () => tr("批量导入", "Importar guías");
	function openStatement(d) {
		const separate = !picker;
		if (!picker)
			picker = {
				chosen: new Map(
					d.freight.lines.filter((r) => r.name).map((r) => [freightID(r), r])
				),
				all: { history: [] },
			};
		const original = picker.link;
		const fee = original?.freight.lines[0].key || "clearance_fee";
		picker.statement = {
			separate,
			fee,
			currency: original?.cur || d?.freight?.currency || "MXN",
			paste: "",
			sheet: "",
			filter: "all",
		};
	}
	async function readWorkbook(file) {
		return new Promise((resolve, reject) => {
			const reader = new FileReader();
			reader.onload = () => resolve(reader.result.split(",")[1]);
			reader.onerror = reject;
			reader.readAsDataURL(file);
		});
	}
	async function matchStatement(file) {
		const s = picker.statement;
		s.result = null;
		if (file) {
			if (!/\.xlsx$/i.test(file.name) || file.size > 5 * 1024 * 1024)
				return fail(
					tr("请选择 5 MB 以内的 .xlsx 文件。", "Elige un archivo .xlsx de hasta 5 MB.")
				);
			s.filename = file.name;
			s.sheet = s.paste = "";
			s.workbook = await readWorkbook(file);
		}
		if (!s.workbook && !s.paste.trim())
			return fail(tr("请先粘贴运单号和金额。", "Pega las guías y los importes."));
		const { fee, currency, paste, workbook, sheet } = s;
		s.loading = true;
		render();
		try {
			const { message } = await frappe.call({
				method: "deeplinkerp_branding.services.logistics_payables.preview_statement",
				type: "POST",
				args: { fee, currency, paste, workbook: workbook || "", sheet },
			});
			s.result = message;
			s.sheet = message.sheet || "";
			s.sheets = message.sheets;
			s.filter = "all";
			for (const r of message.rows) {
				if (r.status === "ready" && picker.chosen.has(freightID(r.charge)))
					r.status = "chosen";
				r.selected = r.status === "ready";
			}
		} catch (error) {
			s.workbook = s.filename = "";
			s.loading = false;
			render();
			if (!error?._server_messages && !error?.responseJSON?._server_messages)
				fail(
					tr(
						"账单预览失败，请检查文件或重新粘贴。",
						"No se pudo revisar la factura. Verifica el archivo o vuelve a pegar las filas."
					)
				);
			return;
		}
		s.loading = false;
		render();
	}
	function statementPanel() {
		const s = picker.statement,
			original = picker.link;
		const fees = feeChoice()
			.slice(1)
			.filter(([key]) => !original || original.freight.lines.some((r) => r.key === key));
		const head = `<div class="pair"><h2>${tr(
			"批量导入运单费用",
			"Importar gastos por guía"
		)}</h2><div class="actions">
			${s.result ? btn("statement-reset", tr("重新导入", "Volver a importar")) : ""}
			${btn("statement-close", tr("返回", "Volver"))}</div></div>
			<div class="op-import-fields">${select(tr("费用项目", "Concepto"), "statement-fee", fees, s.fee)}
			${
				original
					? readField(tr("币种", "Moneda"), s.currency)
					: select(
							tr("币种", "Moneda"),
							"statement-currency",
							["MXN", "CNY", "USD"].map((c) => [c, c]),
							s.currency
					  )
			}
			${
				s.sheets
					? select(
							tr("工作表", "Hoja"),
							"statement-sheet",
							s.sheets.map((n) => [n, n]),
							s.sheet
					  )
					: ""
			}</div>`;
		const pasteLabel = tr("粘贴运单号和金额", "Pegar guías e importes");
		const paste = `<div class="op-import-source"><div class="stack">
			<h2>${tr("导入 Excel", "Archivo de Excel")}</h2>
			${tiny(tr("读取 GUIA 和 CANTIDAD DE PAGO 两列。", "Se leen GUIA y CANTIDAD DE PAGO."))}
			<label class="op-upload">${icon("file")}${tr("选择 .xlsx 文件", "Elegir archivo .xlsx")}
				<input type="file" accept=".xlsx" data-statement-file aria-label="Excel"></label></div>
			<div class="stack"><h2>${pasteLabel}</h2>
			${tiny(tr("从 Excel 复制两列，每行一票。", "Copia dos columnas, una guía por fila."))}
			<textarea data-k="statement-paste" aria-label="${pasteLabel}" rows="9" spellcheck="false" placeholder="${tr(
			"运单号",
			"Guía"
		)}&#9;${tr("金额", "Importe")}&#10;0012345678&#9;1250.00&#10;0098765432&#9;980.50">${esc(
			s.paste
		)}</textarea></div></div>
			<div class="pair">${tiny(
				tr(
					"每次最多 100 行。预览不会生成申请或登记付款。",
					"Máximo 100 filas. La vista previa no crea solicitudes ni registra pagos."
				)
			)}
			${btn(
				"statement-preview",
				tr("匹配并预览", "Revisar coincidencias"),
				"primary",
				s.paste.trim() ? "" : "disabled"
			)}</div>`;
		return `<div class="stack op-picker op-statement">${head}${
			s.loading
				? info(tr("正在匹配运单…", "Buscando guías…"))
				: s.result
				? statementResults(s)
				: paste
		}</div>`;
	}
	function statementResults(s) {
		const rows = s.result.rows;
		const labels = {
			all: tr("全部", "Todas"),
			ready: tr("可带入", "Disponibles"),
			missing: tr("未匹配", "Sin coincidencia"),
			waiting: tr("物流审批中", "En aprobación"),
			requested: tr("已申请", "Ya solicitadas"),
			paid: tr("已登记付款", "Pago registrado"),
			ledger: tr("仅有物流台账", "Solo en seguimiento"),
			updated: tr("运单号已更正，待核对", "Guía corregida por verificar"),
			oa_pending: tr("钉钉费用审批中", "Gasto en aprobación en DingTalk"),
			oa_claim: tr("钉钉已有费用申请", "Gasto solicitado en DingTalk"),
			duplicate: tr("表内重复", "Duplicadas"),
			ambiguous: tr("多条运单", "Varias coincidencias"),
			review: tr("费用或付款待核对", "Revisar gasto o pago"),
			invalid: tr("缺运单号或金额无效", "Guía o importe no válido"),
			currency: tr("币种不符", "Moneda distinta"),
			amount: tr("核价不符", "Importe distinto"),
			chosen: tr("已选入", "Ya seleccionada"),
		};
		const shown = rows.filter((r) => s.filter === "all" || s.filter === r.status);
		const filters = Object.entries(labels)
			.map(([key, label]) => {
				const count =
					key === "all" ? rows.length : rows.filter((r) => r.status === key).length;
				return count
					? btn(
							"statement-filter:" + key,
							label + " " + count,
							"",
							`aria-pressed="${s.filter === key}"`
					  )
					: "";
			})
			.join("");
		const sum = rows.reduce((n, r) => n + (r.cents || 0), 0),
			declared = s.result.declared;
		const mismatch = declared != null && sum !== declared;
		const shared =
			rows[0]?.reference &&
			rows.every((r) => r.reference === rows[0].reference && r.status.startsWith("oa_"))
				? rows[0].reference
				: "";
		const tracking = {
			waiting: labels.waiting,
			ledger: tr("台账未关联物流审批", "Sin autorización vinculada"),
			conflict: tr("运单关联有冲突", "Vínculo de guía en conflicto"),
			updated: tr("运单号已更正", "Guía corregida"),
			matched: tr("已关联物流审批", "Autorización vinculada"),
		};
		const heads = [
			"!",
			...txt(
				["行", "Fila"],
				["运单号", "Guía"],
				["收货公司", "Empresa receptora"],
				["原表付款方式", "Método en Excel"],
				["#金额", "#Importe"],
				["物流跟踪", "Seguimiento"],
				["付款申请", "Solicitud de pago"]
			),
		];
		const cells = shown.map((r) => [
			r.status === "ready"
				? `<input type="checkbox" data-statement-row="${r.row}" aria-label="${esc(
						r.guide
				  )}" ${r.selected ? "checked" : ""}>`
				: "",
			r.row,
			esc(r.guide || "—"),
			esc(r.company || "—") + (r.hint ? tiny(tr("原表 ", "Excel ") + esc(r.hint)) : ""),
			esc(r.method || "—"),
			r.cents ? money(r.cents) : esc(r.raw || "—"),
			(tracking[r.tracking_state] || (r.charge ? tr("已匹配", "Identificada") : "—")) +
				(r.original ? tiny(tr("关联单号 ", "Guía relacionada ") + esc(r.original)) : "") +
				(r.logistics_ref ? tiny(esc(r.logistics_ref)) : ""),
			badge(
				labels[r.status],
				r.status === "ready"
					? "green"
					: ["requested", "paid", "chosen"].includes(r.status)
					? "blue"
					: "orange"
			) +
				(!shared && (r.reference || r.expected)
					? tiny(esc(r.reference || r.expected))
					: ""),
		]);
		return `<div class="pair"><div class="line">${s.filename ? tiny(esc(s.filename)) : ""}
			<strong>${tr("明细合计", "Total de filas")} ${s.currency} ${money(sum)}</strong></div>
			<div data-statement-use>${statementUse(s)}</div></div>
			${
				mismatch
					? info(
							tr(
								"原表总额与明细不符，请核对。原表总额 ",
								"El total de la hoja difiere. Total de la hoja "
							) + money(declared)
					  )
					: ""
			}
			${
				shared
					? info(
							tr(
								"全部运单已在钉钉费用申请 ",
								"Todas las guías figuran en la solicitud de DingTalk "
							) +
								esc(shared) +
								tr(" 中，请核对原单。", ". Revisa la solicitud original.")
					  )
					: ""
			}
			<div class="tabs">${filters}</div>${freightGrid(heads, cells)}
			${tiny(
				tr(
					"可分批申请。下次导入同一账单时，已申请的运单费用会自动跳过。",
					"Puedes enviar por partes. Al volver a importar la factura se omiten los gastos ya solicitados por guía."
				)
			)}`;
	}
	function statementUse(s) {
		const rows = s.result.rows.filter((r) => r.selected);
		const rest = s.result.rows.length - rows.length;
		return (
			(rest
				? `<span class="text-muted">${tr("本批未选 ", "Sin seleccionar ")}${rest}${tr(
						" 票",
						" guías"
				  )}</span> `
				: "") +
			btn(
				"statement-use",
				tr("带入 ", "Incluir ") +
					rows.length +
					tr(" 票", " guías") +
					" · " +
					s.currency +
					" " +
					money(total(rows, "cents")),
				"primary",
				rows.length ? "" : "disabled"
			)
		);
	}
	function useStatement(d) {
		const s = picker.statement,
			result = s.result;
		const rows = result.rows
			.filter((r) => r.selected && r.status === "ready")
			.map((r) => ({
				...r.charge,
				allocated: (r.cents / 100).toFixed(2),
				statement_method: r.method,
				imported: true,
			}));
		if (!rows.length) return;
		const problem = window.DLPOperations.freightProblem(
			[...picker.chosen.values(), ...rows],
			tr
		);
		if (problem) return fail(problem);
		if (!picker.link && !paymentCompanies(s.currency).length)
			return fail(
				tr("没有可用该币种付款的授权公司", "No hay empresa autorizada para esta moneda")
			);
		const complete = result.rows.every(
			(r) => r.cents && r.status !== "duplicate" && r.status !== "invalid"
		);
		const statementTotal = complete ? total(result.rows, "cents") : 0;
		for (const row of rows) {
			if (statementTotal && (result.declared == null || result.declared === statementTotal))
				row.statement_cents = statementTotal;
			picker.chosen.set(freightID(row), row);
		}
		const files = new Map((picker.all.history || []).map((h) => [h.name, h]));
		for (const h of result.history || []) files.set(h.name, { ...files.get(h.name), ...h });
		picker.all.history = [...files.values()];
		delete picker.statement;
		if (s.separate) {
			applyFreight(d);
			if (
				!picker &&
				rows.length === result.rows.length &&
				rows.length > 1 &&
				result.declared != null &&
				!d.billTotal
			)
				state[state.section].billTotal = (result.declared / 100).toFixed(2);
		}
	}
	async function chooseFreight(d, source = "", link = false) {
		const fresh = !picker;
		if (fresh)
			picker = {
				link: link ? d : null,
				chosen: new Map(
					d.freight.lines.filter((r) => r.name).map((r) => [freightID(r), r])
				),
				search: "",
			};
		picker.source = source;
		picker.loading = true;
		render();
		try {
			if (fresh || source) {
				const response = (
					await frappe.call({
						method: "deeplinkerp_branding.services.logistics_payables.worklist",
						type: "GET",
						args: { for_payment: 1, include_history: 1, shipment: source },
					})
				).message;
				if (!response.can_create) {
					picker = null;
					render();
					return fail(
						tr("没有物流付款申请权限", "Sin permiso para solicitar pagos de logística")
					);
				}
				if (fresh) picker.all = response;
				else {
					picker.detail = response;
					const selected = picker.all.history?.find((h) => "batch:" + h.name === source);
					if (selected) selected.support = response.history?.[0]?.support || [];
				}
			}
			const original = picker.link;
			picker.rows = (source ? picker.detail : picker.all).pending.filter((r) => {
				if (r.blocked || !original) return !r.blocked;
				const index = original.freight.lines.findIndex((f) => f.key === (r.slot || r.key));
				return (
					index >= 0 &&
					(!r.currency || r.currency === original.cur) &&
					(!r.actual ||
						(cents(Number(r.amount)) > 0 &&
							cents(Number(r.amount)) <= original.lines[index][3]))
				);
			});
			picker.loading = false;
		} catch (e) {
			picker = null;
			render();
			return fail(
				tr(
					"运单费用读取失败，请重新选择。",
					"No se pudieron cargar los gastos. Intenta de nuevo."
				)
			);
		}
		render();
	}
	function freightResults() {
		const q = picker.search.trim().toLowerCase();
		const sources = [];
		const rows = picker.rows
			.map((r, i) => {
				if (
					q &&
					![r.tracking, sourceName(r), feeName(r.label), r.company, r.currency]
						.join(" ")
						.toLowerCase()
						.includes(q)
				)
					return "";
				const missing = picker.link
					? tr("无预估", "Sin estimación")
					: tr("待填写", "Por capturar");
				const amount =
					r.amount == null || r.amount === ""
						? missing
						: money(Math.round(Number(r.amount) * 100));
				sources.push(r);
				return [
					sourceCell(r),
					esc(r.company || "—"),
					`<label class="line"><input type="checkbox" data-charge="${i}" ${
						picker.chosen.has(freightID(r)) ? "checked" : ""
					}
				aria-label="${esc([r.tracking || sourceName(r), feeName(r.label)].join(" "))}">${esc(
						feeName(r.label)
					)}</label>`,
					amount + " " + esc(r.currency),
				];
			})
			.filter(Boolean);
		return rows.length
			? freightGrid(
					txt(
						["运单号 / 柜号", "Guía / Contenedor"],
						["收货公司", "Empresa receptora"],
						["费用项目", "Concepto"],
						["#参考金额", "#Referencia"]
					),
					rows,
					"",
					sources
			  )
			: blank(
					picker.link
						? tr(
								"没有可关联的费用。可按运单查找尚未预估的项目。",
								"No hay gastos para vincular. Busca por guía los conceptos sin estimación."
						  )
						: tr(
								"没有可申请的费用。可按运单查找未填金额的项目。",
								"No hay gastos disponibles. Elige una guía para ver conceptos sin importe."
						  )
			  );
	}
	function freightPicker() {
		if (picker.statement) return statementPanel();
		const d = picker.link;
		const title = d
			? tr("关联运单", "Vincular guía")
			: tr("选择运单费用", "Elegir gastos de envío");
		if (picker.loading) return info(tr("正在读取运单费用…", "Cargando gastos de envío…"));
		const sources = (picker.all.history || [])
			.filter((h) => h.approved)
			.map((h) => [
				"batch:" + h.name,
				[waybill(h), h.subsidiary_code, h.batch_no !== waybill(h) && h.batch_no]
					.filter(Boolean)
					.join(" · "),
			]);
		const required = d
			? d.freight.lines.map(
					(r, i) => feeName(r.label) + " " + money(d.lines[i][3]) + " " + d.cur
			  )
			: [];
		return `<div class="stack op-picker"><div class="pair"><h2>${
			d ? esc(d.payee) : title
		}</h2><div class="actions">
			${btn("freight-import", importLabel())}${btn("close-pick", tr("取消", "Cancelar"))}
			${btn("use-pick", pickLabel(), "primary", pickReady() ? "" : "disabled")}</div></div>
			${
				d
					? `<div class="line"><strong>${esc(required.join(" · "))}</strong>${tiny(
							esc(d.basis) + " · " + esc(d.id)
					  )}</div>
				${info(
					tr(
						"勾选运单，逐票填写金额。每个项目合计须与原申请一致，关联后保留原付款和审批进度。",
						"Elige las guías y reparte el importe por concepto. Se conservan el pago y las autorizaciones."
					)
				)}`
					: ""
			}
			<div class="line">${
				sources.length
					? select(
							d
								? tr("按运单查找", "Buscar por guía")
								: tr("按运单补填费用", "Capturar gastos por guía"),
							"shipment",
							[
								["", tr("全部待结算费用", "Todos los gastos pendientes")],
								...sources,
							],
							picker.source
					  )
					: ""
			}
			<label>${tr("搜索", "Buscar")}<input type="search" data-k="charge-search" value="${esc(
			picker.search
		)}"
				placeholder="${tr(
					"运单号、物流单号、公司或费用",
					"Guía, envío, empresa o concepto"
				)}"></label></div>
			<div data-charges>${freightResults()}</div>
			<div data-chosen class="${d ? "stack" : "line files"}">${chosenCharges()}</div>
			${tiny(
				d
					? tr(
							"未录金额时可按运单查找。核对运单号、公司和批次后确认，已关联费用不能重复申请。",
							"Si falta el importe, busca por guía. Verifica guía, empresa y lote. El gasto quedará reservado."
					  )
					: tr(
							"可按运单补填清关费。同一收款方、同一币种的多票费用可合并付款。",
							"Elige una guía para capturar gastos. Agrupa pagos del mismo beneficiario y moneda."
					  )
			)}</div>`;
	}
	function pickLabel() {
		if (!picker.link) return tr("确定选择", "Confirmar") + " · " + picker.chosen.size;
		const count = shipmentCount([...picker.chosen.values()]);
		return (
			tr("确认关联", "Vincular") +
			" · " +
			count +
			tr(" 票", count === 1 ? " guía" : " guías")
		);
	}
	function allocation() {
		const d = picker.link,
			rows = [...picker.chosen.values()];
		const fees = new Map(
			d.freight.lines.map((r, i) => [
				r.key,
				{ label: feeName(r.label), sum: 0, target: d.lines[i][3], count: 0 },
			])
		);
		for (const r of rows) fees.get(r.slot || r.key).count++;
		const lines = rows.map((r) => {
			const fee = fees.get(r.slot || r.key);
			const value = r.actual
				? Number(r.amount)
				: r.allocated ?? (fee.count === 1 ? (fee.target / 100).toFixed(2) : "");
			const amount = cents(value);
			if (!amount) fee.incomplete = true;
			fee.sum += amount;
			return { r, value, amount };
		});
		const groups = [...fees.values()];
		return { groups, lines, ready: groups.every((g) => !g.incomplete && g.sum === g.target) };
	}
	function amountDifference(delta) {
		if (!delta) return badge(tr("已对平", "Cuadrado"), "green");
		return badge(
			(delta > 0 ? tr("待分配 ", "Por asignar ") : tr("超出 ", "Excedente ")) +
				money(Math.abs(delta)),
			"orange"
		);
	}
	function allocationSummary(groups) {
		return groups
			.map(({ label, target, sum, incomplete }) => {
				return `<div class="line"><strong>${esc(label)}</strong>${tr(
					"已分配",
					"Asignado"
				)} ${money(sum)} / ${money(target)} ${esc(picker.link.cur)}
				${
					incomplete && target === sum
						? badge(tr("请补齐每票金额", "Faltan importes por guía"), "orange")
						: amountDifference(target - sum)
				}</div>`;
			})
			.join("");
	}
	function pickReady() {
		return picker.link ? allocation().ready : picker.chosen.size > 0;
	}
	async function linkShipment(d) {
		const split = allocation();
		if (!split.ready) return;
		const lines = split.lines.map(({ r, amount }) => ({
			name: r.name,
			key: r.key,
			revision: r.revision,
			unpriced: r.amount == null,
			allocated_cents: amount,
			...(r.statement_method ? { statement_method: r.statement_method } : {}),
		}));
		await frappe.call({
			method: "deeplinkerp_branding.services.logistics_payables.link_shipment",
			type: "POST",
			args: { operation: d.id, version: d.version, lines: JSON.stringify(lines) },
		});
		picker = null;
		if (linked) return linked.submitted(d.id);
		notice = tr("运单已关联", "Guía vinculada");
		await load(d.id);
	}
	function chosenCharges() {
		if (picker.link && picker.chosen.size) {
			const { groups, lines } = allocation();
			const heads = txt(
				["运单号 / 柜号", "Guía / Contenedor"],
				["收货公司", "Empresa receptora"],
				["费用项目", "Concepto"],
				["#分配金额", "#Importe asignado"]
			);
			heads[3] += " (" + esc(picker.link.cur) + ")";
			const rows = lines.map(({ r, value, amount }, i) => {
				const label = esc([r.tracking || sourceName(r), feeName(r.label)].join(" "));
				const input = r.actual
					? money(amount) + tiny(tr("已核价", "Verificado"))
					: `<input data-allocation="${i}" aria-label="${label}" type="number" step="0.01" min="0.01" placeholder="0.00" value="${esc(
							value
					  )}">`;
				return [
					sourceCell(r),
					esc(r.company || "—"),
					esc(feeName(r.label)),
					input,
					btn(
						"unpick:" + i,
						icon("x"),
						"quiet",
						`aria-label="${tr("移除", "Quitar")} ${label}"`
					),
				];
			});
			return `<div data-allocation-summary aria-live="polite">${allocationSummary(
				groups
			)}</div>${freightGrid(
				[...heads, ""],
				rows,
				"",
				lines.map((l) => l.r)
			)}`;
		}
		return [...picker.chosen.values()]
			.map((r, i) =>
				btn(
					"unpick:" + i,
					esc(
						[r.tracking || sourceName(r), feeName(r.label)].filter(Boolean).join(" · ")
					) + icon("x"),
					"quiet"
				)
			)
			.join("");
	}
	function applyFreight(d) {
		const rows = [...picker.chosen.values()];
		const problem = window.DLPOperations.freightProblem(rows, tr);
		if (problem) return fail(problem);
		const old = d.freight.lines;
		const next = freightDraft(rows);
		const full = Math.max(0, ...rows.map((r) => r.statement_cents || 0));
		if (full) next.freight.statement_cents = full;
		if (!paymentCompanies(next.freight.currency).length)
			return fail(
				tr("没有可用该币种付款的授权公司", "No hay empresa autorizada para esta moneda")
			);
		next.lines = rows.map((r, i) => {
			const prior = old.findIndex(
				(o) => freightID(o) === freightID(r) && o.revision === r.revision
			);
			if (prior < 0 && r.allocated != null) next.lines[i][3] = cents(r.allocated);
			return prior < 0 ? next.lines[i] : d.lines[prior];
		});
		next.freight.files = window.DLPOperations.support(rows, picker.all.history);
		if (d.freight.mode === "direct") drafts.direct = structuredClone(d);
		const source = next.freight.files.find(([id]) => id === d.freight.support);
		if (source) next.freight.support = source[0];
		if (d.cur === next.cur && d.payer) Object.assign(next, { payer: d.payer, bank: d.bank });
		const combined = shipmentCount(rows) > 1;
		state[state.section] = {
			...d,
			freight: next.freight,
			lines: next.lines,
			entity: d.entity || next.entity,
			billTotal: combined && d.cur === next.cur ? d.billTotal : "",
			payer: next.payer,
			bank: next.bank,
			cur: next.cur,
			file: d.freight.support && !source ? "" : d.file,
		};
		picker = null;
	}
	const byAccount = (d) => d.freight?.lines.some((r) => r.imported);
	const methodLabel = (method) =>
		({
			EFECTIVO: tr("现金", "Efectivo"),
			TRANSFERENCIA: tr("转账", "Transferencia"),
		}[method?.toUpperCase()] ||
		method ||
		tr("未注明", "Sin método"));
	const actualOptions = (d) => [
		["", tr("选择付款账户", "Elige una cuenta")],
		...paymentAccounts(d).map((a) => [a.key, a.label]),
	];
	const methodGroups = (d) => [...new Set(d.freight.lines.map((r) => r.statement_method || ""))];
	function accountSummary(d) {
		const accounts = paymentAccounts(d),
			groups = new Map();
		d.freight.lines.forEach((r, i) => {
			const key = r.account || "";
			if (!groups.has(key)) groups.set(key, { sum: 0, count: 0 });
			const group = groups.get(key);
			group.sum += d.lines[i][3];
			group.count++;
		});
		return `<div class="line op-account-summary"><strong>${tr("付款申请", "Solicitudes")} · ${
			groups.size - Number(groups.has(""))
		}</strong>
			${[...groups]
				.map(([key, g]) =>
					badge(
						esc(
							accounts.find((a) => a.key === key)?.label ||
								tr("待选账户", "Sin cuenta")
						) +
							" · " +
							g.count +
							tr(" 行", " filas") +
							" · " +
							d.cur +
							" " +
							money(g.sum),
						key ? "blue" : "orange"
					)
				)
				.join("")}</div>`;
	}
	function statementAccounts(d) {
		const groups = methodGroups(d);
		const controls = groups
			.map((method, i) => {
				const rows = d.freight.lines.filter((r) => (r.statement_method || "") === method);
				const keys = new Set(rows.map((r) => r.account || ""));
				const choices = actualOptions(d);
				if (keys.size > 1) choices[0][1] = tr("多个账户", "Varias cuentas");
				const name =
					groups.length === 1 && !method
						? tr("全部运单", "Todas las guías")
						: methodLabel(method);
				return select(
					name + " · " + rows.length + tr(" 行", " filas"),
					"group-bank-" + i,
					choices,
					keys.size === 1 ? rows[0].account : ""
				);
			})
			.join("");
		return `<div class="stack op-statement-banks">
			<div class="line"><h2>${tr("批量指定付款账户", "Asignar cuentas de pago")}</h2>${tiny(
			tr(
				"按实际账户分别生成申请，可逐行调整。",
				"Se crea una solicitud por cuenta. Puedes ajustar cada fila."
			)
		)}</div>
			${
				!d.payer
					? tiny(tr("请先选择付款公司。", "Elige la empresa pagadora."))
					: !paymentAccounts(d).length
					? info(
							tr(
								"该公司没有此币种的可用账户，请核对账户和权限。",
								"No hay cuentas disponibles para esta moneda. Revisa las cuentas y los permisos."
							)
					  )
					: `<div class="fields">${controls}</div>`
			}
			<div data-account-summary aria-live="polite">${accountSummary(d)}</div></div>`;
	}
	function freightPage(d) {
		const f = d.freight,
			direct = f.mode === "direct";
		const combined = shipmentCount(f.lines) > 1;
		const prefix = categoryTabs("freight");
		if (direct && !config.freight_types)
			return [
				prefix +
					info(
						tr("没有物流付款申请权限", "Sin permiso para solicitar pagos de logística")
					),
				"",
			];
		if (picker) return [prefix + freightPicker(), ""];
		const choose = tr("请选择公司", "Elige empresa");
		const payers = [
			["", choose],
			...payerChoices(d, paymentCompanies(direct ? "" : f.currency)),
		];
		const currencies = ["CNY", "MXN", "USD"].filter(
			(c) => !d.payer || paymentCompanies(c).some(([k]) => k === d.payer)
		);
		const fixed = correcting || linked?.rows.length;
		const switcher = fixed
			? ""
			: `<div class="tabs">
			${btn("freight-direct", tr("直接填费用", "Captura directa"), "", `aria-pressed="${direct}"`)}
			${btn(
				"freight-pick",
				tr("选择运单费用", "Elegir gastos de envío"),
				"",
				`aria-pressed="${!direct}"`
			)}
			${btn("freight-import", importLabel())}</div>`;
		const add = direct
			? btn("freight-add", icon("plus") + tr("增加费用", "Agregar concepto"))
			: fixed
			? ""
			: btn("freight-pick", tr("调整选择", "Cambiar selección"));
		const charges = `<div class="stack"><div class="pair"><h2>${
			combined
				? tr("按运单分配", "Distribución por guía")
				: tr("物流费用", "Gastos de logística")
		}</h2>${add}</div>
			${
				f.statement_cents
					? tiny(
							tr("导入合计 ", "Total importado ") +
								esc(d.cur) +
								" " +
								money(f.statement_cents)
					  )
					: ""
			}
			${
				combined
					? `<div class="line">${field(
							tr("本批申请总额（选填）", "Total de este lote (opcional)") +
								" · " +
								esc(d.cur),
							"billTotal",
							d.billTotal
					  )}
				<div data-invoice-balance aria-live="polite">${invoiceBalance(d)}</div></div>`
					: ""
			}
			${byAccount(d) ? statementAccounts(d) : ""}${freightLines(d, true)}</div>`;
		const parties = `<div class="stack"><h2>${tr(
			"收款信息",
			"Beneficiario"
		)}</h2><div class="fields">
			${field(tr("收款单位", "Nombre del beneficiario"), "payee", d.payee)}
			${field(tr("收款银行账号（选填）", "Cuenta bancaria (opcional)"), "receive", d.receive)}
			${field(tr("物流账单号或付款通知单号", "Folio de factura o aviso de cobro"), "basis", d.basis)}
		</div></div>`;
		const form = `<div class="stack"><div class="line"><h2>${tr(
			"付款信息",
			"Datos de pago"
		)}</h2>${tiny(
			combined
				? tr(
						"付款公司统一付款，物流成本按每票运单的收货公司分别核算。",
						"Una sola empresa paga. Cada guía registra su costo en la empresa receptora."
				  )
				: tr(
						"费用归属公司负责记账，付款公司负责转账。",
						"La empresa del gasto lo registra. La empresa pagadora hace la transferencia."
				  )
		)}</div><div class="fields">
			${select(tr("付款 BU", "Unidad pagadora"), "bu", unitChoices(), d.bu)}
			${select(postingCompanyLabel(f.lines), "entity", [["", choose], ...coOpts("")], d.entity)}
			${field(tr("计划付款日", "Fecha prevista de pago"), "date", d.date, "date")}
			${select(tr("付款公司", "Empresa que paga"), "payer", payers, d.payer)}
			${byAccount(d) ? "" : select(tr("付款账户", "Cuenta de pago"), "bank", bankOpts(d), d.bank)}
			${
				!direct && f.currency
					? readField(tr("付款币种", "Moneda de pago"), d.cur)
					: select(
							tr("付款币种", "Moneda de pago"),
							"cur",
							currencies.map((v) => [v, v]),
							d.cur
					  )
			}
		</div></div>`;
		const check = `<label class="line op-verify"><input type="checkbox" data-verified="1" ${
			f.checked ? "checked" : ""
		}>
			${tr(
				"已核对账单、付款申请和银行流水，确认本次费用未付且未重复申请。",
				"Revisé la factura, las solicitudes y los movimientos bancarios. Confirmo que el pago está pendiente y no está duplicado."
			)}</label>`;
		return [
			prefix +
				switcher +
				(byAccount(d) ? form + charges + parties : charges + parties + form) +
				distribution(d) +
				evidence(d) +
				check,
			bar(
				lineSum(d),
				d.cur,
				d.payee
					? tr("付给 ", "Pago a ") + esc(d.payee)
					: tr("申请合计", "Total solicitado"),
				btn("preview", tr("核对并提交", "Revisar y enviar") + icon("arrow"), "primary")
			),
		];
	}
	function invoiceBalance(d) {
		if (!d.billTotal?.trim())
			return tiny(
				tr(
					"填写后自动核对各票合计",
					"Captura el total para compararlo con la suma de las guías"
				)
			);
		const target = cents(d.billTotal);
		if (!target) return badge(tr("请输入有效金额", "Importe no válido"), "orange");
		return amountDifference(target - lineSum(d));
	}
	function freightLines(d, edit = false) {
		const direct = d.freight.mode === "direct";
		const heads = txt(
			["费用项目", "Concepto"],
			["费用日期", "Fecha del gasto"],
			direct ? ["备注（选填）", "Nota (opcional)"] : ["#参考金额", "#Referencia"],
			["#申请金额", "#Importe solicitado"]
		);
		heads[3] += " (" + d.cur + ")";
		if (!direct)
			heads.unshift(
				...txt(["运单号 / 柜号", "Guía / Contenedor"], ["收货公司", "Empresa receptora"])
			);
		if (byAccount(d)) heads.push(tr("付款账户", "Cuenta de pago"));
		if (direct && edit) heads.push("");
		const rows = d.lines.map(([, date, memo, amt], i) => {
			const r = d.freight.lines[i],
				label = feeName(r.label || config.freight_types?.[r.key]);
			const item =
				direct && edit
					? `<select data-fee="${i}" aria-label="${tr("费用项目", "Concepto")} ${
							i + 1
					  }">${opt(feeChoice(), r.key)}</select>`
					: esc(label);
			const day = edit
				? `<input type="date" data-l="${i}:1" value="${esc(date)}" aria-label="${tr(
						"费用日期",
						"Fecha del gasto"
				  )} ${i + 1}">`
				: esc(date);
			const ref = r.amount ?? r.estimate;
			const estimate =
				!ref || Number(ref) === 0
					? "—"
					: money(Math.round(Number(ref) * 100)) +
					  " " +
					  esc(d.cur) +
					  tiny(r.actual ? tr("已核价", "Verificado") : tr("预估", "Estimado"));
			const note = memo === r.label ? "" : memo;
			const desc = direct
				? edit
					? `<input data-l="${i}:2" maxlength="90" value="${esc(note)}" aria-label="${tr(
							"备注",
							"Nota"
					  )} ${i + 1}">`
					: esc(note)
				: estimate;
			const sum =
				edit && !r.actual
					? `<input data-l="${i}:3" type="number" step="0.01" min="0.01" placeholder="0.00"
				aria-label="${tr("申请金额", "Importe")} ${i + 1}" value="${amt ? (amt / 100).toFixed(2) : ""}">`
					: money(amt);
			const cells = [item, day, desc, sum];
			if (!direct)
				cells.unshift(
					sourceCell(r) +
						(r.statement_method
							? tiny(tr("原表 ", "Excel ") + esc(r.statement_method))
							: ""),
					esc(r.company || "—")
				);
			else if (edit)
				cells.push(
					btn(
						"remove:" + i,
						icon("x"),
						"quiet",
						`aria-label="${tr("删除行", "Quitar fila")} ${i + 1}" ${
							d.lines.length === 1 ? "disabled" : ""
						}`
					)
				);
			if (byAccount(d))
				cells.push(
					edit
						? `<select data-k="line-bank-${i}" aria-label="${tr(
								"付款账户",
								"Cuenta"
						  )} ${i + 1}" ${d.payer ? "" : "disabled"}>${opt(
								actualOptions(d),
								r.account
						  )}</select>`
						: esc(paymentAccounts(d).find((a) => a.key === r.account)?.label)
				);
			return cells;
		});
		return freightGrid(heads, rows, direct ? " op-direct" : "", direct ? [] : d.freight.lines);
	}
	const dueKinds = () => ({
		open: tr("待申请", "Por solicitar"),
		pending: tr("申请中", "En trámite"),
		paid: tr("已核销", "Liquidado"),
	});
	const canCombine = (a, b) =>
		["bu", "to", "cur", "company", "account"].every((k) => a[k] === b[k]);
	const dueBanks = (d, r) =>
		unitAccounts(
			d.funding.filter(
				(b) =>
					b.cur === r.cur &&
					b.key !== r.account &&
					(access.length ? access.includes(b.co) : b.co === units[r.bu][0])
			),
			r.bu
		);
	async function loadDues(d) {
		const grants = config.grants.settlement;
		const { rows, banks } = await call("payables", { with_accounts: 1 });
		if (config.grants.settlement !== grants) return;
		d.funding = banks;
		d.filter = correcting ? "open" : d.filter || "open";
		d.unitFilter = correcting ? d.bu : grants.length === 1 ? grants[0] : d.unitFilter || "";
		d.dues = rows
			.filter((r) => grants.includes(r.bu))
			.map((r) =>
				correcting && r.request === correcting && r.state === "pending"
					? { ...r, state: "open", request: "" }
					: r
			);
		const chosen = (d.settlements || []).map((old) =>
			d.dues.find(
				(r) =>
					r.bu === old.bu &&
					r.source === old.source &&
					r.state === "open" &&
					r.sum === old.sum &&
					canCombine(r, old)
			)
		);
		d.settlements = chosen.every(Boolean) ? chosen : [];
		if (
			!d.settlements.length ||
			!dueBanks(d, d.settlements[0]).some((b) => b.key === d.bank && b.co === d.payer)
		)
			d.payer = d.bank = "";
	}
	function dueForm(d) {
		const row = d.settlements[0],
			accounts = dueBanks(d, row);
		const payers = [...new Set(accounts.map((b) => b.co))].map((c) => [c, companies[c]]);
		const choices = accounts.filter((b) => b.co === d.payer).map((b) => [b.key, b.label]);
		return (
			`<h2>${tr("还款信息", "Datos del pago")}</h2><div class="fields">
			${select(
				tr("付款公司", "Empresa pagadora"),
				"payer",
				[["", tr("选择公司", "Elige empresa")], ...payers],
				d.payer
			)}
			${select(
				tr("付款账户", "Cuenta de pago"),
				"bank",
				[["", tr("选择付款账户", "Elige la cuenta")], ...choices],
				d.bank
			)}
			${field(tr("计划付款日", "Fecha prevista"), "date", d.date, "date")}
			${readField(tr("收款 BU", "Unidad receptora"), unitName(row.to))}
			${readField(tr("收款公司", "Empresa receptora"), companies[row.company])}
			${readField(tr("收款账户 · 原代付账户", "Cuenta receptora original"), row.account_label)}
		</div>` +
			(accounts.length
				? ""
				: info(
						tr(
							"没有其他已授权的同币种付款账户。",
							"No tienes otra cuenta autorizada en esta moneda."
						)
				  ))
		);
	}
	const dueLabel = (r) =>
		r.expense_types?.length
			? r.expense_types.map((i) => categories()[i]).join(" / ")
			: natureNames()[r.nature];
	function duePage(d) {
		const kinds = dueKinds(),
			grants = config.grants.settlement;
		const pick = d.filter === "open",
			closed = d.filter === "paid",
			first = d.settlements[0];
		const scope =
			grants.length === 1 || correcting
				? readField(tr("承担 BU", "Unidad deudora"), unitName(d.unitFilter))
				: select(
						tr("承担 BU", "Unidad deudora"),
						"unitFilter",
						[["", tr("全部 BU", "Todas")], ...unitChoices(grants).slice(1)],
						d.unitFilter
				  );
		const filters = `<div class="line" style="align-items:end">${scope}${
			correcting
				? ""
				: select(tr("状态", "Estado"), "filter", Object.entries(kinds), d.filter)
		}
			${btn("dues-refresh", tr("刷新", "Actualizar"))}</div>`;
		const rows = d.dues
			.map((r, i) => {
				if (r.state !== d.filter || (d.unitFilter && d.unitFilter !== r.bu)) return "";
				const choose = `<td class="check"><input type="checkbox" aria-label="${esc(
					r.bu + " " + r.original
				)}" data-due="${i}" ${d.settlements.includes(r) ? "checked" : ""}></td>`;
				const stage = r.ready ? tr("待出纳登记", "En tesorería") : kinds[r.state];
				const status =
					badge(stage, closed ? "green" : "blue") +
					(r.can_open
						? btn("repayment:" + r.request, esc(r.request), "link")
						: tiny(esc(r.request)));
				return `<tr>${pick ? choose : ""}<td>${esc(unitName(r.bu))}</td><td>${dueLabel(
					r
				)}${tiny(esc(r.period))}</td>
				<td>${esc(r.original)}</td><td>${esc(unitName(r.to))}${tiny(esc(r.account_label))}</td>
				<td class="num">${esc(r.cur)} ${money(closed ? r.amount : r.sum)}</td>${
					pick ? "" : `<td>${status}</td>`
				}</tr>`;
			})
			.join("");
		const table = rows
			? grid(
					[
						...(pick ? ["!"] : []),
						tr("承担 BU", "Unidad deudora"),
						tr("款项 / 期间", "Concepto / periodo"),
						tr("原申请单", "Solicitud original"),
						tr("收款 BU / 账户", "Unidad / Cuenta receptora"),
						closed ? tr("#已核销金额", "#Liquidado") : tr("#应付余额", "#Saldo"),
						...(pick ? [] : [tr("还款申请", "Solicitud de pago")]),
					],
					rows
			  )
			: info(
					pick
						? tr("暂无待申请的 BU 应付。", "No hay saldos de BU por solicitar.")
						: tr("暂无记录", "Sin registros")
			  );
		return [
			categoryTabs("settlement") + filters + table + (first ? dueForm(d) : ""),
			first
				? bar(
						total(d.settlements),
						first.cur,
						tr("已选 ", "Selección · ") +
							d.settlements.length +
							" · " +
							esc(first.bu) +
							" → " +
							esc(first.to),
						btn(
							"preview",
							tr("核对并提交", "Revisar y enviar") + icon("arrow"),
							"primary"
						)
				  )
				: "",
		];
	}
	function changeDue(d, el) {
		const { k, due } = el.dataset;
		notice = "";
		if (due !== undefined) {
			const row = d.dues[Number(due)];
			if (el.checked && d.settlements.length >= 100) {
				el.checked = false;
				return fail(tr("每次最多申请 100 笔", "Máximo 100 saldos por solicitud"));
			}
			if (el.checked && d.settlements.length && !canCombine(row, d.settlements[0])) {
				el.checked = false;
				return fail(
					tr(
						"请按承担 BU、收款 BU、收款账户和币种分开申请",
						"Separa las solicitudes por unidad, cuenta receptora y moneda"
					)
				);
			}
			d.settlements = el.checked
				? [...d.settlements, row]
				: d.settlements.filter((r) => r !== row);
		} else if (["unitFilter", "filter", "payer", "bank", "date"].includes(k)) {
			d[k] = el.value;
			if (k === "payer") d.bank = "";
			if (k === "filter" || k === "unitFilter") d.settlements = [];
		}
		if (!d.settlements.length) d.bank = d.payer = "";
		render();
	}
	function previewDue(d) {
		const row = d.settlements[0];
		const bank = row && dueBanks(d, row).find((b) => b.co === d.payer && b.key === d.bank);
		if (!bank || !d.date)
			return fail(
				tr("请选择付款公司、付款账户和付款日", "Elige empresa, cuenta y fecha de pago")
			);
		preview = structuredClone({
			type: "pay",
			category: d.category,
			flow: "payment",
			payer: d.payer,
			date: d.date,
			cur: row.cur,
			bu: row.bu,
			payee: row.to,
			bank: bank.key,
			bank_label: bank.label,
			settlements: d.settlements,
			parts: [{ co: d.payer, sum: total(d.settlements), status: "pending" }],
		});
		preview.conversion = estimateCny(preview);
		state.page = "confirm";
		render();
	}
	function dueInfo(d, view) {
		const first = d.settlements[0],
			next =
				d.responsible?.[
					d.first_payment_by && d.flow === "payment" ? "countersign" : d.flow
				];
		const rows = d.settlements
			.map((r) => {
				const invoices =
					!r.invoice_count && r.nature === "salary"
						? tr("工资免发票", "Nómina sin factura")
						: r.can_read_invoice && view !== "confirm"
						? Array.from({ length: r.invoice_count }, (_, i) =>
								btn(
									"original:" + r.original + ":" + i,
									tr("发票 ", "Factura ") + (i + 1),
									"link"
								)
						  ).join(" ")
						: tr("已关联 ", "Vinculadas · ") + r.invoice_count;
				return `<tr><td>${dueLabel(r)}</td><td>${esc(r.period)}</td><td>${esc(
					r.original
				)}</td>
				<td>${invoices}</td><td class="num">${esc(r.cur)} ${money(r.sum)}</td></tr>`;
			})
			.join("");
		return (
			(d.reason ? info(esc(d.reason)) : "") +
			conversionInfo(d) +
			(next ? tiny(flowNames()[d.flow] + " · " + esc(next.join(" / "))) : "") +
			`<div class="fields">${meta(tr("付款 BU", "Unidad pagadora"), esc(unitName(d.bu)))}
			${meta(tr("付款公司", "Empresa pagadora"), nameOf(d.payer))}${meta(
				tr("付款账户", "Cuenta de pago"),
				esc(d.bank_label)
			)}
			${meta(tr("收款 BU", "Unidad receptora"), esc(unitName(first.to)))}${meta(
				tr("收款公司", "Empresa receptora"),
				nameOf(first.company)
			)}
			${meta(tr("收款账户", "Cuenta receptora"), esc(first.account_label))}
			${meta(tr("计划付款日", "Fecha prevista"), esc(d.date))}${
				d.ref
					? meta(
							tr("实付日 / 参考号", "Fecha / Referencia"),
							esc(d.paid_on + " · " + d.ref)
					  )
					: ""
			}
			${
				d.file || d.receipt_linked
					? meta(
							tr("银行回单", "Comprobante bancario"),
							d.file
								? btn("proof", esc(d.file), "link")
								: tr("已关联回单", "Comprobante vinculado")
					  )
					: ""
			}</div>` +
			grid(
				txt(
					["款项", "Concepto"],
					["期间", "Periodo"],
					["原申请单", "Solicitud original"],
					["原单发票", "Facturas originales"],
					["#还款金额", "#Importe"]
				),
				rows
			)
		);
	}
	const dailyOptions = () =>
		categories()
			.map((name, j) => [j, name])
			.filter(([j]) => j !== 10 && j !== 14);
	const dailyName = (cat) => categories()[cat] || tr("选择费用类型", "Elige el tipo de gasto");
	const receiveBankLabel = (d) =>
		d.type === "claim"
			? tr("原收款方开户行", "Banco del beneficiario original")
			: tr("开户行", "Banco del beneficiario");
	let recent = null,
		savedDrafts = null;
	function payeeList() {
		if (!recent) return "";
		if (!recent.length)
			return tiny(
				tr(
					"本付款公司和币种暂无常用收款方，首次手填后提交即可。",
					"No hay beneficiarios para esta empresa y moneda. Registra el primero al enviar."
				)
			);
		return `<div class="op-options">${recent
			.map((r, i) =>
				btn(
					"use-payee:" + i,
					`<strong>${esc(r.payee)}</strong><span>${esc(
						r.receive_bank
					)}</span><span>•••• ${esc(r.receive.slice(-4))}</span>`,
					"quiet"
				)
			)
			.join("")}</div>`;
	}
	function dailyFields(d) {
		const unitsInScope = allowedBU.filter((b) => access.includes(units[b][0]));
		return `<div class="fields op-daily">
			${select(tr("付款 BU", "Unidad pagadora"), "bu", unitChoices(unitsInScope), d.bu)}
			${select(tr("付款公司", "Empresa pagadora"), "payer", ordinaryPayers(d), d.payer)}
			${select(tr("付款账户", "Cuenta de pago"), "bank", bankOpts(d), d.bank)}
			${field(tr("付款日期", "Fecha de pago"), "date", d.date, "date")}
			${select(tr("币种", "Moneda"), "cur", currenciesFor(d), d.cur)}
			<div class="op-beneficiary">${field(tr("收款方", "Beneficiario"), "payee", d.payee)}
				${btn(
					"recent-payees",
					recent ? tr("收起", "Cerrar") : tr("常用收款方", "Frecuentes"),
					"link"
				)}</div>
			${field(receiveBankLabel(d) + tr("（选填）", " (opcional)"), "receive_bank", d.receive_bank)}
			${field(tr("收款账号", "Cuenta del beneficiario"), "receive", d.receive)}
			${select(
				tr("费用类型（选填）", "Tipo de gasto (opcional)"),
				"defaultFee",
				[["", tr("按明细选择", "Por concepto")], ...dailyOptions()],
				d.defaultFee
			)}
			${
				d.type === "claim"
					? readField(tr("垫付员工", "Empleado"), d.staff || config.full_name) +
					  field(tr("员工收款账户", "Cuenta del empleado"), "staff_bank", d.staff_bank)
					: ""
			}
		</div>${payeeList()}`;
	}
	const effectiveCell = (d, r, i) =>
		d.matrix.length === 1 && r.cells[i] == null ? d.lines[i][3] : r.cells[i] || 0;
	function lineSplits(d) {
		return d.lines.map((_, i) =>
			d.matrix.map((r) => ({ bu: r.bu, sum: effectiveCell(d, r, i) })).filter((s) => s.sum)
		);
	}
	function balanceRow(d) {
		const amounts = d.lines.map(
			(line, i) => line[3] - d.matrix.reduce((n, r) => n + effectiveCell(d, r, i), 0)
		);
		const over = amounts.reduce((n, a) => n + Math.min(a, 0), 0),
			remaining = amounts.reduce((n, a) => n + Math.max(a, 0), 0);
		return (
			`<td>${tr("分摊进度", "Reparto")}</td>` +
			amounts
				.map((a, i) => {
					const blanks = d.matrix.filter((r) => r.cells[i] == null).length;
					if (d.matrix.some((r) => Number.isNaN(r.cells[i])))
						return num(badge(tr("金额无效", "Importe inválido"), "red"));
					if (!d.lines[i][3]) return num(tiny(tr("待填金额", "Falta el importe")));
					return num(
						(blanks && a > 0
							? btn("even:" + i, tr("均分余款", "Repartir resto"), "link")
							: "") + difference(a)
					);
				})
				.join("") +
			num(
				d.lines.every((r) => r[3]) && !d.matrix.some((r) => r.cells.some(Number.isNaN))
					? (over ? difference(over) : "") +
							(remaining || !over ? difference(remaining) : "")
					: ""
			)
		);
	}
	function expenseMatrix(d) {
		const headers = d.lines.map(
			([cat, date, memo], i) => `<div class="op-matrix-field">
			<select data-l="${i}:0" aria-label="${tr("费用类型", "Tipo de gasto")} ${i + 1}">${opt(
				[["", dailyName("")], ...dailyOptions()],
				cat
			)}</select>
			${btn(
				"remove:" + i,
				icon("x"),
				"quiet",
				`aria-label="${tr("移除费用", "Quitar gasto")} ${i + 1}" ${
					d.lines.length === 1 ? "disabled" : ""
				}`
			)}</div>
			<details><summary>${esc(memo) || tr("日期与说明", "Fecha y descripción")}</summary>
			<input data-l="${i}:1" aria-label="${tr("发生日期", "Fecha")}" type="date" value="${esc(date)}">
			<input data-l="${i}:2" maxlength="100" aria-label="${tr(
				"事项说明",
				"Descripción"
			)}" placeholder="${tr("事项说明", "Descripción")}" value="${esc(memo)}"></details>`
		);
		const main = `<tr><td>${tr("费用金额", "Importe")} · ${d.cur}</td>${d.lines
			.map((r, i) => num(amountInput("l", i + ":3", r[3])))
			.join("")}
			<td class="num" data-matrix-total>${money(
				lineSum(d)
			)}</td></tr><tr data-matrix-balance>${balanceRow(d)}</tr>`;
		const rows = d.matrix
			.map(
				(r, j) => `<tr><td><div class="op-matrix-field">
			<select data-matrix-bu="${j}" aria-label="BU ${j + 1}">${opt(unitChoices(), r.bu)}</select>
			${btn(
				"unit-minus:" + j,
				icon("x"),
				"quiet",
				`aria-label="${tr("移除 BU", "Quitar unidad")} ${j + 1}" ${
					d.matrix.length === 1 ? "disabled" : ""
				}`
			)}</div></td>
			${d.lines
				.map(([cat], i) =>
					num(`<input type="text" inputmode="decimal" data-cell="${j}:${i}" aria-label="${esc(
						r.bu
					)} ${dailyName(cat)} ${i + 1}"
				aria-invalid="${Number.isNaN(r.cells[i])}" placeholder="${
						d.matrix.length === 1 ? money(d.lines[i][3]) : "0.00"
					}" value="${
						!Number.isFinite(r.cells[i]) ? "" : (r.cells[i] / 100).toFixed(2)
					}">`)
				)
				.join("")}
			<td class="num" data-row-total="${j}">${money(
					d.lines.reduce((sum, _, i) => sum + effectiveCell(d, r, i), 0)
				)}</td></tr>`
			)
			.join("");
		const tools =
			btn("matrix-paste", icon("paste") + tr("从 Excel 粘贴", "Pegar desde Excel")) +
			btn(
				"unit-plus",
				icon("plus") + tr("承担 BU", "Unidad responsable"),
				"",
				d.matrix.length >= allowedBU.length ? "disabled" : ""
			) +
			btn(
				"add",
				icon("plus") + tr("费用", "Gasto"),
				"",
				d.lines.length >= 100 ? "disabled" : ""
			);
		return `<div class="stack"><div class="pair"><div class="line"><h2>${tr(
			"费用分摊",
			"Reparto"
		)}</h2>
			${field(
				tr("费用所属月", "Mes del gasto"),
				"month",
				d.month,
				"month"
			)}</div><div class="actions">${tools}</div></div>
			${sharedBill(d) ? ownerHint(d.entity) : ""}
			${grid(
				[tr("承担 BU", "Unidad responsable"), ...headers, "#" + tr("合计", "Total")],
				main + rows,
				"op-matrix"
			)}</div>`;
	}
	function updateMatrix(d) {
		const balance = root.querySelector("[data-matrix-balance]");
		if (!balance) return;
		balance.innerHTML = balanceRow(d);
		root.querySelector("[data-matrix-total]").textContent = money(lineSum(d));
		d.matrix.forEach((r, j) => {
			root.querySelector(`[data-row-total="${j}"]`).textContent = money(
				d.lines.reduce((sum, _, i) => sum + effectiveCell(d, r, i), 0)
			);
		});
		if (d.matrix.length === 1)
			d.lines.forEach(
				(r, i) => (root.querySelector(`[data-cell="0:${i}"]`).placeholder = money(r[3]))
			);
	}
	function evenRemainder(d, i) {
		const free = d.matrix.filter((r) => r.cells[i] == null);
		const delta = d.lines[i][3] - d.matrix.reduce((n, r) => n + (r.cells[i] || 0), 0);
		if (delta > 0)
			free.forEach(
				(r, k) =>
					(r.cells[i] =
						Math.floor(delta / free.length) + (k < delta % free.length ? 1 : 0))
			);
	}
	function matrixPaste(d) {
		const label = ["BU", ...d.lines.map((r) => dailyName(r[0]))].join("　");
		return [
			`<div class="stack"><h2>${tr("粘贴分摊金额", "Pegar importes")}</h2>
			<label>${label}<textarea data-k="paste" rows="9" spellcheck="false" placeholder="${esc(
				d.bu + "\t" + d.lines.map((r) => r[3] / 100).join("\t")
			)}">${esc(paste)}</textarea></label>
			${tiny(
				tr(
					"按上方列顺序粘贴，每行一个 BU。确认后替换当前分摊，可继续补齐。",
					"Usa el orden indicado y una fila por unidad. Se sustituirá el reparto actual. Puedes completarlo después."
				)
			)}
			</div>`,
			bar(
				lineSum(d),
				d.cur,
				label,
				btn("cancel-paste", tr("取消", "Cancelar")) +
					btn("matrix-use", tr("确认带入", "Aplicar"), "primary")
			),
		];
	}
	const zeroOrCents = (v) =>
		!v.trim() ? null : /^0(?:\.0{1,2})?$/.test(v.trim()) ? 0 : cents(v) || NaN;
	function pasteMatrix(d) {
		const rows = [],
			seen = new Set();
		for (const line of paste.split(/\r?\n/).filter((s) => s.trim())) {
			const [code, ...cols] = line.split("\t").map((v) => v.trim()),
				bu = code.toUpperCase();
			if (!rows.length && ["BU", "承担 BU", "Unidad responsable"].includes(code)) {
				if (
					cols.length !== d.lines.length ||
					cols.some((v, i) => v !== categories()[d.lines[i][0]])
				)
					return fail(
						tr(
							"表头和费用列不一致，请核对顺序",
							"Los encabezados no coinciden con los conceptos"
						)
					);
				continue;
			}
			const cells = cols.map(zeroOrCents);
			if (
				seen.has(bu) ||
				!allowedBU.includes(bu) ||
				cells.length !== d.lines.length ||
				cells.some(Number.isNaN)
			)
				return fail(
					tr(
						`第 ${rows.length + 1} 行请核对 BU 编码和金额列`,
						`Fila ${rows.length + 1}. Revisa la unidad y los importes`
					)
				);
			rows.push({ bu, cells });
			seen.add(bu);
		}
		if (!rows.length) return fail(tr("请先粘贴分摊金额", "Pega el reparto"));
		d.matrix = rows;
		paste = "";
		state.page = state.section;
		render();
	}
	function hourlyLines(d, edit = false) {
		const heads = txt(
			["服务日期", "Fecha"],
			["服务内容", "Servicio"],
			["#工时", "#Horas"],
			["#时薪", "#Tarifa/h"],
			["#金额", "#Importe"]
		);
		if (edit) heads.push("");
		const rows = d.lines
			.map(([, day, work, sum], i) => {
				const [duration, rate] = d.hours[i];
				const input = (type, j, value) =>
					`<input type="${type}" aria-label="${heads[j - 1]} ${
						i + 1
					}" data-l="${i}:${j}" maxlength="100" value="${esc(value)}">`;
				return `<tr><td>${edit ? input("date", 1, day) : esc(day)}</td><td class="word">${
					edit ? input("text", 2, work) : esc(work)
				}</td>
				${num(
					edit
						? amountInput("l", i + ":4", duration, tr("工时", "Horas") + " " + (i + 1))
						: money(duration)
				)}
				${num(
					edit
						? amountInput("l", i + ":5", rate, tr("时薪", "Tarifa/h") + " " + (i + 1))
						: money(rate)
				)}
				${num(`<span data-hour-total="${i}">${money(sum)}</span>`)}
				${
					edit
						? `<td>${btn(
								"remove:" + i,
								icon("x"),
								"quiet",
								d.lines.length === 1 ? "disabled" : ""
						  )}</td>`
						: ""
				}</tr>`;
			})
			.join("");
		return grid(heads, rows);
	}
	function hourlyPage(d) {
		const placeholder = [["", tr("请选择", "Selecciona")]];
		const accounts = paymentAccounts(d);
		const choices = [
			["", tr("手动填写", "Captura manual")],
			...accounts.map((b) => [b.key, b.label]),
		];
		const form = `<div class="fields">
			${select(
				tr("付款 BU", "Unidad pagadora"),
				"bu",
				unitChoices(allowedBU.filter((b) => access.includes(units[b][0]))),
				d.bu
			)}
			${select(
				tr("付款公司", "Empresa pagadora"),
				"payer",
				placeholder.concat(payerChoices(d, coOpts(""))),
				d.payer
			)}
			${select(
				tr("币种", "Moneda"),
				"cur",
				["MXN", "CNY", "USD"].map((c) => [c, c]),
				d.cur
			)}
			${accounts.length ? select(tr("付款账户", "Cuenta de pago"), "bank", choices, d.bank) : ""}
			${
				d.bank
					? ""
					: field(
							accounts.length
								? tr(
										"开户行及尾号或现金账户名",
										"Banco y terminación o nombre de caja"
								  )
								: tr(
										"付款账户（开户行及尾号或现金账户名）",
										"Cuenta de pago (banco y terminación o caja)"
								  ),
							"requested_account",
							d.requested_account
					  )
			}
			${field(tr("计划付款日", "Fecha de pago"), "date", d.date, "date")}
			${field(tr("费用所属月", "Mes del servicio"), "month", d.month, "month")}
			${readField(tr("代收人（发起人）", "Cobra el solicitante"), d.payee)}
			${field(tr("本人收款账号或领取方式", "Cuenta personal o forma de cobro"), "receive", d.receive)}
			</div>`;
		const head = `<div class="pair"><h2>${tr("计时明细", "Detalle de horas")}</h2>
			${btn(
				"add",
				icon("plus") + tr("增加一行", "Agregar fila"),
				"",
				d.lines.length >= 100 ? "disabled" : ""
			)}</div>`;
		return [
			form + head + hourlyLines(d, true) + distribution(d) + evidence(d),
			bar(
				lineSum(d),
				d.cur,
				tr("代收人 · ", "Cobra · ") + esc(d.payee),
				btn("preview", tr("核对并提交", "Revisar y enviar") + icon("arrow"), "primary")
			),
		];
	}
	function expensePage() {
		const d = state[state.section],
			supplier = d.category === "supplier",
			other = d.category === "other";
		if (d.hours) return hourlyPage(d);
		if (d.freight) return freightPage(d);
		if (d.category === "settlement") return duePage(d);
		const locked = fixedUnit(d);
		if (locked) d.bu = locked;
		const regional = d.entity?.slice(0, 2) || "";
		const entities = coOpts("");
		const form = d.matrix
			? dailyFields(d)
			: `<div class="fields">
			${
				locked
					? readField(tr("付款BU", "Unidad pagadora"), payerLabel(d))
					: select(tr("付款BU", "Unidad pagadora"), "bu", unitChoices(), d.bu)
			}
			${
				supplier
					? readField(
							tr("采购公司", "Empresa compradora"),
							d.orders.length ? companies[d.entity] : ""
					  )
					: select(tr("费用入账公司", "Empresa contable"), "entity", entities, d.entity)
			}
			${field(tr("计划付款日", "Fecha de pago"), "date", d.date, "date")}
			${select(
				tr("付款公司", "Empresa pagadora"),
				"payer",
				ordinary(d) ? ordinaryPayers(d) : payerChoices(d, paymentCompanies(d.cur)),
				d.payer
			)}
			${select(tr("付款账户", "Cuenta de pago"), "bank", bankOpts(d), d.bank)}
			${
				supplier
					? readField(tr("币种", "Moneda"), d.cur)
					: select(
							tr("币种", "Moneda"),
							"cur",
							ordinary(d)
								? currenciesFor(d)
								: (regional === "MX" ? ["MXN", "USD"] : ["CNY"]).map((v) => [
										v,
										v,
								  ]),
							d.cur
					  )
			}
			${
				supplier
					? readField(tr("供应商", "Proveedor"), d.orders[0]?.supplier_name || d.payee)
					: field(tr("对外收款方", "Beneficiario externo"), "payee", d.payee)
			}
			${
				supplier
					? natureField(d, ["advance", "progress", "final", "monthly"])
					: field(
							tr("收款账户 / 缴费户号", "Cuenta o número de servicio"),
							"receive",
							d.receive
					  )
			}
			${
				supplier
					? field(tr("供应商收款账户", "Cuenta del proveedor"), "receive", d.receive)
					: field(tr("账单 / 关联合同号", "Factura / Contrato"), "basis", d.basis)
			}
			${
				other
					? natureField(d, ["deposit", "refund", "government", "other"]) +
					  select(
							tr("收款方类型", "Beneficiario"),
							"party",
							[
								["company", tr("单位", "Empresa")],
								["person", tr("个人", "Persona")],
								["government", tr("政府机构", "Gobierno")],
							],
							d.party
					  ) +
					  (d.nature === "deposit"
							? field(
									tr("预计退回日", "Devolución prevista"),
									"refund",
									d.refund,
									"date"
							  )
							: "")
					: ""
			}
			${
				d.type === "claim"
					? readField(tr("垫付员工", "Empleado"), d.staff || config.full_name) +
					  field(tr("员工收款账户", "Cuenta del empleado"), "staff_bank", d.staff_bank)
					: ""
			}
		</div>`;
		const mode = correcting
			? ""
			: `<div class="tabs">${["pay", "claim"]
					.map((k) =>
						btn(
							"mode:" + k,
							k === "pay"
								? isPersonal(d)
									? tr("私户代付", "Pago por cuenta personal")
									: tr("公司直付", "Pago directo")
								: tr("员工垫付报销", "Reembolso al empleado"),
							"",
							`aria-pressed="${d.type === k}"`
						)
					)
					.join("")}</div>`;
		const lines = supplier
			? field(tr("付款用途", "Motivo del pago"), "purpose", d.purpose)
			: other
			? `<div class="fields">${field(
					tr("申请金额", "Importe"),
					"otherSum",
					d.lines[0][3] ? (d.lines[0][3] / 100).toFixed(2) : "",
					"number"
			  )}
				${field(tr("付款事由", "Motivo"), "purpose", d.purpose, "text", "wide")}</div>`
			: expenseMatrix(d);
		return [
			categoryTabs(d.category) +
				mode +
				(supplier ? purchase(d) : "") +
				form +
				lines +
				(d.matrix ? "" : distribution(d)) +
				evidence(d),
			bar(
				lineSum(d),
				d.cur,
				d.type === "claim"
					? tr("报销给 ", "Reembolso a ") + esc(config.full_name)
					: tr("付给 ", "Pago a ") + esc(d.payee),
				btn("preview", tr("核对并提交", "Revisar y enviar") + icon("arrow"), "primary")
			),
		];
	}
	function itemDetail(d) {
		const wage = !!d.people;
		if (!wage && !d.line_splits) return "";
		const heads = wage
			? txt(["工号", "N.º empleado"], ["姓名", "Nombre"])
			: txt(["费用类型", "Tipo"], ["日期", "Fecha"], ["事项说明", "Descripción"]);
		const amount = d.restricted
			? tr("本次承担", "Parte asignada")
			: salary(d)
			? tr("实发金额", "Neto a pagar")
			: tr("金额", "Importe");
		const rows = (d.people || d.lines)
			.map((r, i) => {
				const cells = wage
					? [r.id, r.name]
					: [categories()[r[0]], r[1], r[2] === categories()[r[0]] ? "" : r[2]];
				const pieces = (wage ? r.splits : d.line_splits[i])
					.map(
						(s) =>
							`<div class="op-portion"><span>${esc(unitName(s.bu))}</span><b>${money(
								s.sum
							)}</b></div>`
					)
					.join("");
				return `<tr>${cells.map((c) => `<td class="word">${esc(c)}</td>`).join("")}${num(
					money(wage ? r.sum : r[3])
				)}<td>${pieces}</td></tr>`;
			})
			.join("");
		return `<div class="stack"><h2>${
			wage
				? tr("员工明细", "Detalle por empleado") +
				  " · " +
				  d.people.length +
				  tr(" 人", " personas")
				: tr("费用明细", "Detalle de gastos")
		}</h2>
			${grid(
				[
					...heads,
					"#" + amount + " · " + d.cur,
					tr("承担 BU / 金额", "Unidad responsable / Importe"),
				],
				rows,
				"op-details"
			)}</div>`;
	}
	function shareSummary(d, view) {
		const purchase = d.category === "supplier",
			split = view === "review" && d.flow === "split";
		const count = d.type === "wage" && d.shares.some((r) => r.count);
		const headers = [
			d.type === "wage"
				? tr("费用承担 BU", "Unidad responsable")
				: tr("承担 BU", "Unidad responsable"),
			...(purchase
				? txt(
						["#采购本金", "#Principal"],
						["#采购差价", "#Diferencia"],
						["#服务费", "#Servicio"]
				  )
				: []),
			...(count ? ["#" + tr("人数", "Personas")] : []),
			"#" + tr("承担合计", "Importe"),
			tr("分摊确认", "Confirmación"),
		];
		const rows = d.shares
			.map((r) => {
				const who = d.responsible?.[r.bu]?.join(" / ");
				const action =
					split && r.status === "pending"
						? btn("return:" + r.bu, tr("退回", "Devolver")) +
						  " " +
						  btn("approve:" + r.bu, tr("确认本份", "Confirmar"), "primary")
						: r.status === "approved"
						? badge(tr("已确认", "Confirmado"), "green")
						: esc(who || "—");
				return `<tr><td>${r.bu ? esc(unitOption(r.bu)) : "—"}</td>${
					purchase ? num(money(r.sum)) + num(money(r.spread)) + num(money(r.fee)) : ""
				}
				${count ? num(r.count || "—") : ""}${num(money(r.total ?? r.sum))}<td>${action}</td></tr>`;
			})
			.join("");
		const termLines = (d.orders || []).flatMap((o) =>
			(o.terms || []).map((r) =>
				tiny(
					esc(
						o.name +
							" · " +
							r.item +
							" · (" +
							r.inside +
							" − " +
							r.actual +
							") × " +
							r.qty
					)
				)
			)
		);
		const internal = d.shares
			.filter((x) => x.bu !== d.bu)
			.reduce((sum, x) => sum + (x.total ?? x.sum), 0);
		return `<div class="stack"><div class="pair"><h2>${tr("分摊明细", "Reparto")}</h2>${tiny(
			tr("付款BU", "Unidad pagadora") + " · " + (d.bu ? esc(payerLabel(d)) : "—")
		)}</div>
			${grid(headers, rows)}
			${
				internal
					? tiny(
							tr("应付给付款BU ", "Por pagar a la unidad pagadora ") +
								d.cur +
								" " +
								money(internal)
					  )
					: ""
			}
			${
				termLines.length
					? tiny(
							tr(
								"内部单价减采购单价，按本次付款比例估算差价。服务费另计，最终按验收核算。",
								"Diferencia estimada según este pago. Servicio por separado. El cálculo final se basa en lo recibido."
							)
					  ) + termLines.join("")
					: ""
			}</div>`;
	}
	function invoicePanel(d, view) {
		const files = d.attached
			? tr("已上传", "Adjunta")
			: (d.invoices || [])
					.map((f, i) =>
						view === "confirm"
							? esc(f.file)
							: btn("download:" + i, esc(f.file), "link")
					)
					.join(" · ");
		if (d.personal_advance) return `<div class="stack">${tiny(personalHint())}${files}</div>`;
		if ((salary(d) || d.proof_return) && !files) return "";
		const add =
			!d.proof_return &&
			!salary(d) &&
			view !== "confirm" &&
			(config.can_manage_requests || !filterParts(d, "paid").length)
				? btn("bill", icon("file") + tr("上传发票", "Adjuntar factura"))
				: "";
		return `<div class="stack"><div class="line"><h2>${tr(
			"发票",
			"Facturas"
		)}</h2> ${files} ${add}</div>
			${
				!files
					? tiny(
							tr(
								"公户付款最迟在出纳登记时上传发票。",
								"Adjunta la factura de la cuenta empresarial antes de completar el registro."
							)
					  )
					: ""
			}</div>`;
	}
	function estimateCny(d) {
		const rule = config.amount_policy;
		if (!rule) return null;
		const rate = rule.rates[d.cur];
		if (!rate)
			return {
				missing: true,
				required: d.cur === "EUR" && d.payer === "HK001",
				name: rule.name,
			};
		const [whole, decimals = ""] = String(rate.rate).split(".");
		const divisor = 10n ** BigInt(decimals.length);
		const cny = Number(
			(BigInt(Math.max(d.freight?.statement_cents || 0, total(d.parts))) *
				BigInt(whole + decimals) +
				divisor / 2n) /
				divisor
		);
		return {
			...rate,
			cny,
			threshold: rule.threshold,
			name: rule.name,
			required: cny > rule.threshold,
		};
	}
	function conversionInfo(d) {
		if (d.direct_approval)
			return info(
				tr(
					"本人发起 · 本 BU 分摊确认、付款审批及大额复核自动通过，仍需财务审核和出纳登记。",
					"Solicitud propia · Reparto, autorización y segunda firma automáticos. Se mantienen Finanzas y Tesorería."
				)
			);
		const row = d.conversion;
		if (!row) return "";
		if (row.missing && row.required)
			return info(
				tr("缺少欧元兑人民币采购汇率 · ", "Sin tipo de compra EUR/CNY · ") +
					(row.confirmed
						? tr("集团复核已通过", "Segunda firma registrada")
						: tr("须集团复核", "Requiere segunda firma")) +
					" · " +
					esc(row.name)
			);
		if (row.missing)
			return info(tr("缺少兑人民币的采购汇率", "Falta el tipo de cambio de compra a CNY"));
		const amount =
			d.cur === "CNY"
				? ""
				: `${d.cur} × ${esc(row.rate)} (${esc(row.date)}) · CNY ${money(row.cny)}`;
		if (!row.required) return amount ? tiny(amount) : "";
		const label = row.confirmed
			? tr("集团复核已通过", "Segunda firma registrada")
			: d.first_payment_by
			? tr("集团复核", "Segunda firma")
			: tr("付款审批后由以下人员复核", "Segunda firma tras la autorización");
		const signer = row.confirmed
			? row.confirmed_by || row.name
			: d.responsible?.countersign?.join(" / ") || row.name;
		return info(
			[amount, `> CNY ${money(row.threshold)}`, label + " · " + esc(signer)]
				.filter(Boolean)
				.join("　")
		);
	}
	function paymentInfo(d, view) {
		if (d.settlements) return dueInfo(d, view);
		if (d.restricted) {
			const context =
				d.type === "wage" || d.nature === "hourly"
					? `<div class="group">
				${meta(tr("款项类型", "Tipo de pago"), natureNames()[d.nature])}
				${
					d.type === "wage"
						? meta(tr("工资期间", "Periodo de nómina"), periodLabel(d))
						: meta(tr("费用所属月", "Mes del servicio"), esc(d.period))
				}</div>`
					: "";
			return context + itemDetail(d) + shareSummary(d, view) + invoicePanel(d, view);
		}
		const logistics = d.category === "freight" && d.freight;
		const items = [
			...((logistics || d.category === "daily" || d.type === "wage") && d.bu
				? [[tr("付款 BU", "Unidad pagadora"), esc(unitOption(d.bu))]]
				: []),
			...(logistics ? [[postingCompanyLabel(d.freight.lines), nameOf(d.entity)]] : []),
			[tr("付款公司", "Empresa pagadora"), nameOf(d.payer)],
			[
				tr("私户付款回单", "Comprobante de pago personal"),
				d.receipt_file ? btn("download:-2", esc(d.receipt_file), "link") : "",
			],
			[
				tr("申请人填写的付款账户", "Cuenta indicada por el solicitante"),
				esc(d.requested_account),
			],
			[
				tr("付款账户", "Cuenta de pago"),
				byAccount(d) || (d.requested_account && !d.bank_label)
					? ""
					: esc(d.bank_label) ||
					  (view === "review" ? "—" : tr("由出纳选择", "Elige tesorería")),
			],
			[
				tr("审批依据金额", "Importe para autorización"),
				d.freight?.statement_cents
					? esc(d.cur) +
					  " " +
					  money(d.freight.statement_cents) +
					  (d.freight.statement_count
							? " · " + d.freight.statement_count + tr(" 张申请", " solicitudes")
							: "")
					: "",
			],
			[tr("计划付款日", "Fecha de pago"), esc(d.date)],
			...(logistics
				? [
						[tr("收款单位", "Nombre del beneficiario"), esc(d.payee)],
						[tr("收款银行账号", "Cuenta bancaria"), esc(d.receive)],
				  ]
				: d.category === "daily"
				? [
						[
							d.hours
								? tr("代收人（发起人）", "Cobra el solicitante")
								: d.type === "claim"
								? tr("原收款方", "Beneficiario original")
								: tr("收款方", "Beneficiario"),
							esc(d.payee),
						],
						[receiveBankLabel(d), esc(d.receive_bank)],
						[tr("收款账号", "Cuenta del beneficiario"), esc(d.receive)],
						[tr("垫付员工", "Empleado"), d.type === "claim" ? esc(d.staff) : ""],
				  ]
				: [
						[
							categoryNames()[d.category],
							esc(natureNames()[d.nature] || d.payee || d.basis),
						],
						[tr("原收款方", "Beneficiario original"), esc(d.payee)],
						[tr("收款账户 / 缴费户号", "Cuenta o servicio"), esc(d.receive)],
						d.type === "wage"
							? [tr("工资期间", "Periodo de nómina"), esc(periodLabel(d))]
							: [
									tr("实际收款方", "Beneficiario del pago"),
									esc(d.type === "claim" ? d.staff : d.payee),
							  ],
				  ]),
			[
				tr("知识库链接", "Enlace"),
				d.sheet_url
					? `<a class="link" target="_blank" rel="noopener noreferrer" href="${esc(
							d.sheet_url
					  )}">${tr("查看原表", "Ver hoja")} ↗</a>`
					: "",
			],
			[tr("备注", "Nota"), esc(d.payroll_note)],
			[
				tr("工资凭证", "Comprobante de nómina"),
				salary(d) &&
				(d.sheet_url || d.needs_wage_proof) &&
				!d.file &&
				["desk", "mine"].includes(view) &&
				d.flow !== "paid"
					? btn(
							"wage-proof",
							tr("补传工资凭证", "Adjuntar comprobante de nómina"),
							"link"
					  )
					: "",
			],
			[tr("员工收款账户", "Cuenta del empleado"), esc(d.staff_bank)],
			[
				logistics
					? tr("物流账单号或付款通知单号", "Folio de factura o aviso de cobro")
					: tr("关联单号", "Referencia"),
				d.type === "wage" ? "" : esc(d.basis),
			],
			[tr("费用所属月", "Mes"), esc(d.period)],
			[tr("预计退回日", "Devolución prevista"), esc(d.refund)],
			[tr("付款用途", "Motivo"), esc(d.purpose)],
			[
				tr("凭证", "Comprobante"),
				d.file && !d.proof_return
					? view === "confirm"
						? esc(d.file)
						: btn("proof", esc(d.file), "link") +
						  (d.freight?.proof_only
								? tiny(
										tr(
											"仅用于本笔付款，原物流资料保留。",
											"Solo para este pago. Se conserva el soporte del envío."
										)
								  )
								: "")
					: "",
			],
		];
		const detail = d.hours
			? hourlyLines(d)
			: logistics
			? freightLines(d)
			: d.people || d.line_splits
			? itemDetail(d)
			: d.lines
			? grid(
					txt(
						["费用类型", "Tipo"],
						["日期", "Fecha"],
						["事项说明", "Descripción"],
						["#金额", "#Importe"]
					),
					d.lines
						.map(
							([cat, date, memo, sum]) => `<tr><td>${
								["other", "supplier"].includes(d.category)
									? categoryNames()[d.category]
									: categories()[cat]
							}</td><td>${esc(date)}</td>
				<td class="word">${esc(memo)}</td>${num(money(sum))}</tr>`
						)
						.join("")
			  )
			: "";
		const next =
			d.responsible?.[d.flow === "payment" && d.first_payment_by ? "countersign" : d.flow];
		return (
			(d.reason && !d.proof_return ? info(esc(d.reason)) : "") +
			(byAccount(d) ? accountSummary(d) : "") +
			conversionInfo(d) +
			(next ? tiny(flowNames()[d.flow] + " · " + esc(next.join(" / "))) : "") +
			`<div class="group">${items
				.filter((r) => r[1])
				.map(([k, v]) => meta(k, v))
				.join("")}</div>` +
			(logistics && d.freight.can_link && view === "mine"
				? `<div class="line">${btn(
						"link-shipment",
						tr("关联运单", "Vincular guía")
				  )}${tiny(
						tr("关联后可核算物流成本", "Vincula la guía para registrar el costo")
				  )}</div>`
				: "") +
			detail +
			shareSummary(d, view) +
			invoicePanel(d, view)
		);
	}
	function makePreview() {
		const wage = state.section === "wage",
			d = wage ? state.w : state[state.section];
		if (d.category === "settlement") return previewDue(d);
		let selected;
		if (wage && d.people) {
			const problem = employeeProblem(d.people);
			if (problem) return fail(problem);
			selected = summarize(d.people.map((p) => p.splits));
		} else if (wage) selected = selectedWages();
		if (d.matrix) {
			d.entity = units[d.bu]?.[0];
			if (!access.includes(d.entity))
				return fail(
					tr("请选择有权限的付款 BU", "Selecciona una unidad pagadora autorizada")
				);
			if (d.lines.some((r) => r[0] === ""))
				return fail(tr("请为每项费用选择费用类型", "Elige el tipo de cada gasto"));
			if (
				d.matrix.some((r) => !r.bu || r.cells.some(Number.isNaN)) ||
				new Set(d.matrix.map((r) => r.bu)).size !== d.matrix.length
			)
				return fail(
					tr(
						"请核对承担 BU 和金额，同一 BU 只填一行",
						"Revisa los importes. Usa una fila por unidad"
					)
				);
			d.line_splits = lineSplits(d);
			const invalid = d.lines.findIndex(
				(line, i) => !line[3] || total(d.line_splits[i]) !== line[3]
			);
			if (invalid >= 0)
				return fail(
					tr("请核对金额和分摊 · ", "Verifica importe y reparto · ") +
						categories()[d.lines[invalid][0]] +
						" (" +
						(invalid + 1) +
						")"
				);
		}
		if (wage) {
			d.region = wageRegion();
			d.bu = fixedUnit(d);
			if (d.sheet_url?.trim() && !/^https:\/\/[^\s\\]+$/i.test(d.sheet_url.trim()))
				return fail(tr("请填写完整的 HTTPS 知识库链接", "Usa un enlace HTTPS completo"));
			const invalid = selected.findIndex((r) => r.bu && !wageUnits().includes(r.bu));
			if (invalid >= 0) return fail(invalidUnit(invalid + 1, selected[invalid].bu));
			if (
				selected.some(
					(r) =>
						!r.bu ||
						(r.count != null &&
							(!Number.isInteger(r.count) || r.count < 1 || r.count > 999999)) ||
						!r.sum
				) ||
				new Set(selected.map((r) => r.bu)).size !== selected.length
			)
				return fail(
					tr(
						"请按 BU 填写金额，每个 BU 一行，人数可留空",
						"Indica el importe por unidad. El número de personas es opcional"
					)
				);
		} else {
			if (d.hours) {
				if (!d.bank && !d.requested_account?.trim())
					return fail(tr("请填写付款账户", "Indica la cuenta de pago"));
				if (d.hours.some(([h, r]) => !h || !r))
					return fail(
						tr(
							"请填写工时和时薪，最多两位小数",
							"Indica horas y tarifa con hasta dos decimales"
						)
					);
			}
			if (d.category === "supplier") {
				syncOrders(d);
				if (
					!d.orders.length ||
					d.orders.some((r) => !r.unit || r.sum <= 0 || r.sum > orderLimit(d, r))
				)
					return fail(
						tr(
							"请选择采购订单，核对承担 BU 和可申请余额",
							"Elige órdenes y verifica la unidad y el saldo"
						)
					);
			}
			if (d.category === "other") d.lines[0] = [9, d.date, d.purpose, d.lines[0][3]];
			if (["supplier", "other"].includes(d.category) && !d.purpose?.trim())
				return fail(tr("请填写付款用途", "Indica el motivo"));
			if (d.freight) {
				const keys = d.freight.lines.map((r) => r.key);
				if (!keys.length || keys.some((k) => !k) || d.lines.some((r) => !r[1] || !r[3]))
					return fail(
						tr(
							"请选择费用项目，填写费用日期和申请金额",
							"Completa el concepto, la fecha y el importe"
						)
					);
				if (d.freight.mode === "direct" && new Set(keys).size !== keys.length)
					return fail(
						tr("相同费用项目请合并金额", "Agrupa los importes del mismo concepto")
					);
				if (!d.payee.trim() || !d.basis.trim())
					return fail(
						tr(
							"请填写收款单位和物流账单号或付款通知单号",
							"Indica el beneficiario y el folio de factura o aviso de cobro"
						)
					);
				if (d.billTotal?.trim() && cents(d.billTotal) !== lineSum(d))
					return fail(
						tr(
							"各票合计与本批申请总额不符，请核对金额",
							"La suma por guía no coincide con el total de este lote"
						)
					);
				if (!d.bu || !d.entity || !d.payer)
					return fail(
						tr(
							"请选择付款 BU、入账公司和付款公司",
							"Indica la unidad, la empresa contable y la empresa pagadora"
						)
					);
				if (
					byAccount(d) &&
					d.freight.lines.some(
						(r) => !paymentAccounts(d).some((a) => a.key === r.account)
					)
				)
					return fail(
						tr("请为每票指定实际付款账户", "Asigna una cuenta de pago a cada guía")
					);
				if (
					byAccount(d) &&
					new Set(d.freight.lines.map((r) => r.account)).size > 1 &&
					d.freight.support
				)
					return fail(
						tr(
							"跨账户付款请上传整张账单或发票。",
							"Adjunta el comprobante o la factura completa para varias cuentas."
						)
					);
				if (!d.freight.checked)
					return fail(
						tr(
							"请核对并确认费用未付、未重复申请",
							"Confirma que el pago está pendiente y no está duplicado"
						)
					);
			} else if (
				!d.bu ||
				!d.entity ||
				!d.payee.trim() ||
				d.lines.some((r) => !r[1] || (!d.matrix && !r[2]?.trim()) || !r[3])
			)
				return fail(
					tr(
						"请补齐付款BU、收款方和付款明细",
						"Completa la unidad pagadora, el beneficiario y los conceptos"
					)
				);
			if (["daily", "other"].includes(d.category) && !d.receive?.trim())
				return fail(tr("请填写收款账户或缴费户号", "Indica la cuenta o servicio"));
			if (d.type === "claim" && !d.staff_bank?.trim())
				return fail(tr("请填写员工收款账户", "Indica la cuenta del empleado"));
			if (
				!d.matrix &&
				d.shared &&
				!freightShares(d) &&
				(d.splits.some((r) => !r.bu || !r.sum) ||
					new Set(d.splits.map((r) => r.bu)).size !== d.splits.length ||
					total(d.splits) !== lineSum(d))
			)
				return fail(tr("请核对承担 BU 与分摊合计", "Verifica las unidades y el reparto"));
		}
		if (d.category === "daily" && !d.month)
			return fail(tr("请选择费用所属月", "Indica el mes del gasto"));
		if (!d.payer || !d.date) return fail(tr("请选择付款公司和日期", "Elige empresa y fecha"));
		if (d.payer === "HK001" && !paymentAccounts(d).some((a) => a.key === d.bank))
			return fail(
				tr(
					"请选择本 BU 的香港美元或欧元账户",
					"Selecciona la cuenta de Hong Kong en USD o EUR de la unidad"
				)
			);
		if (
			!(wage && wagePreviewOnly()) &&
			!d.file &&
			!d.invoices?.length &&
			(salary(d) || !d.attachments?.length)
		) {
			if (!wage || d.people)
				return fail(
					salary(d)
						? tr("请上传工资凭证", "Adjunta el comprobante de nómina")
						: tr("请上传凭证或发票", "Adjunta un comprobante o factura")
				);
			if (!d.sheet_url?.trim())
				return fail(
					tr("请填写知识库链接或上传附件", "Incluye el enlace o adjunta un archivo")
				);
		}
		const parts = wage ? selected : [{ co: d.entity, sum: lineSum(d) }];
		if (!parts.length) return fail(tr("没有可申请的明细", "No hay partidas"));
		const shares = wage
			? parts
			: d.matrix
			? summarize(d.line_splits)
			: d.category === "supplier"
			? orderShares(d)
			: freightShares(d) || (d.shared ? d.splits : [{ bu: d.bu, sum: lineSum(d) }]);
		preview = structuredClone({
			...d,
			flow: "split",
			cur: d.cur || currency(d.payer),
			parts: parts.map((p) => ({ ...p, status: "pending" })),
			shares,
			staff: d.staff || config.full_name,
			period: d.month,
			invoices: [...(d.invoices || []), ...(d.attachments || [])],
			reason: "",
		});
		if (wage) preview.sheet_url = d.sheet_url?.trim();
		if (d.matrix) {
			preview.lines = preview.lines.map(([cat, day, memo, sum]) => [
				cat,
				day,
				memo.trim() || categories()[cat],
				sum,
			]);
			preview.basis = correcting ? d.basis : "";
		}
		preview.conversion = estimateCny(preview);
		delete preview.first_payment_by;
		preview.personal_advance = isPersonal(d);
		preview.direct_approval =
			!!config.direct_payment &&
			ordinary(d) &&
			d.payer === "CN006" &&
			d.bu === "BUMX008" &&
			["MX007", "CN006"].includes(d.entity) &&
			shares.every((p) => p.bu === d.bu);
		if (preview.direct_approval) preview.flow = "finance";
		delete preview.responsible;
		preview.bank_label = paymentAccounts(d).find((b) => b.key === d.bank)?.label;
		state.page = "confirm";
		render();
	}
	const names = () => ({
		wage: tr("工资申请", "Nómina"),
		pay: tr("付款申请", "Solicitud de pago"),
		claim: tr("费用报销", "Reembolso"),
		mine: tr("我的申请", "Mis solicitudes"),
		review: tr("运营审批", "Aprobaciones"),
		desk: tr("付款登记", "Pagos"),
	});
	const filterParts = (d, s) => d.parts.filter((r) => r.status === s);
	const payout = (d) => filterParts(d, "approved");
	function progress(d) {
		if (d.proof_return)
			return {
				auth: badge(tr("待更换凭证", "Corregir comprobante"), "orange"),
				payment: badge(tr("未付款", "Sin pago")),
			};
		if (d.missing_contracts?.length)
			return {
				auth: badge(tr("待补盖章合同", "Falta el contrato sellado"), "orange"),
				payment: tiny(esc(d.missing_contracts.join(" · "))),
			};
		if (d.flow) {
			const count =
				d.flow === "split" && !d.restricted
					? " " +
					  d.shares.filter((p) => p.status === "approved").length +
					  "/" +
					  d.shares.length
					: "";
			const stage =
				d.flow === "payment" && d.first_payment_by
					? tr("付款审批 · 集团复核", "Autorización · Segunda firma")
					: flowNames()[d.flow];
			return {
				auth: badge(stage + count, d.flow === "paid" ? "green" : "blue"),
				payment:
					d.flow === "paid"
						? badge(tr("已付款", "Pagado"), "green")
						: badge(tr("未付款", "Sin pago")),
			};
		}
		const ok = d.parts.filter((p) => p.status === "approved" || p.status === "paid").length;
		const paid = filterParts(d, "paid").length,
			back = filterParts(d, "back").length;
		const auth =
			ok === d.parts.length
				? badge(tr("已通过", "Aprobada"), "green")
				: back
				? badge(
						back === d.parts.length
							? tr("已退回", "Devuelta")
							: tr("部分退回", "Devuelta parcial"),
						"red"
				  )
				: badge(tr("审批中", "En revisión"), "orange");
		const payment =
			paid === d.parts.length
				? badge(tr("已付款", "Pagado"), "green")
				: paid
				? badge(tr("部分付款", "Pago parcial"), "blue")
				: ok === d.parts.length
				? badge(tr("待付款", "Por pagar"), "blue")
				: badge(tr("未付款", "Sin pago"));
		return { auth, payment };
	}
	const heading = (d) =>
		d.type === "wage"
			? periodLabel(d)
			: d.restricted
			? requestLabel(d) + " · " + esc(d.bu)
			: esc(d.payee);
	function workflow(d, confirm) {
		const done = filterParts(d, "paid").length === d.parts.length;
		let current = d.flow
			? ["split", "payment", "finance", "cashier", "paid"].indexOf(d.flow)
			: confirm
			? 0
			: done
			? 3
			: payout(d).length === d.parts.length
			? 2
			: 1;
		const labels = d.flow
			? Object.values(flowNames()).slice(0, 4)
			: txt(
					["申请提交", "Solicitud"],
					["运营审批", "Aprobación"],
					["付款登记", "Registro"],
					["已付款", "Pagado"]
			  );
		if (d.settlements) {
			labels.shift();
			current--;
		}
		if (d.proof_return) current = 2;
		return `<div class="steps">${labels
			.map(
				(x, i) =>
					`${i ? "<b></b>" : ""}<div class="${
						i < current || done ? "ok" : i === current ? "now" : "weak"
					}"><i>${i < current || done ? icon("check") : i + 1}</i>${x}</div>`
			)
			.join("")}</div>`;
	}
	function requestList(section) {
		const docs = state.docs.filter(
			(d) =>
				section === "mine" ||
				filterParts(d, section === "review" ? "pending" : "approved").length
		);
		const namesByType = names(),
			mine = section === "mine";
		const headers = txt(
			["申请单", "Folio"],
			["申请内容", "Concepto"],
			["付款公司", "Pagadora"],
			[
				mine ? "#申请金额" : section === "review" ? "#待审批" : "#待付款",
				mine ? "#Importe" : section === "review" ? "#Por aprobar" : "#Por pagar",
			],
			["审批", "Revisión"],
			["付款", "Pago"]
		);
		const rows = docs
			.map((d) => {
				const parts = mine
					? d.parts
					: filterParts(d, section === "review" ? "pending" : "approved");
				const { auth, payment } = progress(d);
				return `<tr><td>${btn("open:" + d.id, d.id, "link")}${tiny(
					(requestLabel(d) || namesByType[d.type]) + " · " + esc(d.applicant_name)
				)}</td><td class="word">${heading(d)}${tiny(
					d.type === "wage"
						? natureNames()[d.nature || "salary"] +
								" · " +
								(d.shares || wageRows(d)).length +
								" BU"
						: nameOf(d.parts[0].co)
				)}</td><td>${nameOf(d.payer)}</td>${num(
					"<strong>" + money(total(parts)) + "</strong>" + tiny(d.cur)
				)}<td>${auth}</td><td>${payment}</td></tr>`;
			})
			.join("");
		const msg =
			section === "mine"
				? tr("暂无申请", "Sin solicitudes")
				: section === "review"
				? tr("没有待审批的申请", "Sin solicitudes pendientes")
				: tr("没有待付款的申请", "No hay pagos pendientes");
		const controls =
			btn("prev", tr("上一页", "Anterior"), "", "" + (offset ? "" : "disabled")) +
			btn("next", tr("下一页", "Siguiente"), "", next === null ? "disabled" : "");
		const tools =
			mine && config.can_manage_requests
				? '<div class="op-types">' +
				  btn(
						"scope:mine",
						tr("我的申请", "Mis solicitudes"),
						allRequests ? "" : "primary"
				  ) +
				  btn(
						"scope:all",
						tr("全部申请", "Todas las solicitudes"),
						allRequests ? "primary" : ""
				  ) +
				  "</div>"
				: !mine
				? '<div class="actions">' +
				  btn("dual", tr("采购付款与对账", "Pagos y conciliación de compras")) +
				  "</div>"
				: "";
		return [
			tools + (rows ? grid(headers, rows) : blank(msg)),
			next !== null || offset ? '<div class="actions">' + controls + "</div>" : "",
		];
	}
	function reviewTools(r, view) {
		const { status, co } = r;
		if (status === "pending" && view === "review")
			return (
				btn("approve:" + co, tr("通过", "Aprobar"), "link") +
				btn("return:" + co, tr("退回", "Devolver"), "quiet")
			);
		if (status === "back" && view === "mine")
			return btn("fix:" + co, tr("修正重提", "Corregir"), "link");
		if (status === "pending") return badge(tr("待审批", "En revisión"), "orange");
		if (status === "back") return badge(tr("已退回", "Devuelta"), "red");
		return status === "approved"
			? badge(tr("待付款", "Por pagar"), "blue")
			: badge(tr("已付款", "Pagado"), "green");
	}
	// Legacy requests have one review action per part, even if it covers several units.
	function legacyWages(d, view) {
		return grid(
			txt(
				["费用承担 BU", "Unidad responsable"],
				["#人数", "#Personas"],
				["#金额", "#Importe"],
				["办理情况", "Estado"]
			),
			d.parts
				.map(
					(p) => `<tr><td>${
						p.amounts.map((r) => esc(unitOption(r.bu))).join("<br>") || "—"
					}</td>
				${num(p.count)}${num(money(p.sum))}<td>${reviewTools(p, view)}${
						p.note ? tiny(esc(p.note)) : ""
					}</td></tr>`
				)
				.join("")
		);
	}
	function requestInfo(d, view) {
		const wage = d.type === "wage",
			confirm = view === "confirm";
		const top = `<div class="group">
 ${meta(tr("付款公司", "Empresa pagadora"), nameOf(d.payer))}
 ${meta(
		tr("付款账户", "Cuenta"),
		esc(d.bank_label) || (view === "review" ? "—" : tr("出纳选择", "Tesorería"))
 )}
 ${meta(tr("计划付款日", "Fecha de pago"), d.date)}
 ${meta(
		wage
			? tr("工资期间", "Periodo")
			: d.type === "pay"
			? tr("收款方", "Beneficiario")
			: tr("垫付员工", "Empleado"),
		heading(d)
 )}
 </div>`;
		if (wage) return top + legacyWages(d, view);
		const note = confirm
			? info(
					tr(
						"审批通过后，由出纳登记付款。",
						"Tras la aprobación, tesorería registra el pago."
					)
			  )
			: "";
		const part = d.parts[0];
		const detail = grid(
			txt(
				["费用类别", "Categoría"],
				["发生日期", "Fecha"],
				["事项说明", "Descripción"],
				["#金额", "#Importe"]
			),
			d.lines
				.map(
					([cat, date, memo, amount]) =>
						`<tr><td>${categories()[cat]}</td><td>${date}</td><td class="word">${esc(
							memo
						)}</td>${num(money(amount))}</tr>`
				)
				.join("")
		);
		return (
			top +
			`<div class="group">${meta(
				tr("费用归属", "Empresa y unidad"),
				nameOf(part.co) + " / " + unit(d.bu)
			)}
 ${meta(tr("关联单号 / 项目", "Referencia"), esc(d.basis) || "—")}
 ${meta(
		d.invoice ? tr("发票", "Factura") : tr("其他凭证", "Otro comprobante"),
		confirm ? esc(d.file) : btn("proof", esc(d.file), "link")
 )}</div>` +
			detail +
			note +
			(part.note ? info(esc(part.note)) : "") +
			(part.ref ? info(tr("付款参考号：", "Referencia: ") + esc(part.ref), "check") : "")
		);
	}
	const findDoc = () => state.docs.find((d) => d.id === state.selected);
	function detailPage(confirm = false) {
		const d = confirm ? preview : findDoc(),
			view = confirm ? "confirm" : state.section;
		const stats = progress(d);
		const role = {
			mine: tr("申请人", "Solicitante"),
			desk: tr("出纳", "Tesorería"),
			review: tr("审批人", "Responsable"),
		};
		const label = `<div class="pair"><div class="line"><h2>${names()[d.type]} ${
			d.id || ""
		}</h2>${confirm ? "" : stats.auth + stats.payment}</div>${
			confirm ? "" : btn("list", tr("返回列表", "Volver"))
		}</div>`;
		const tool = confirm ? null : actionForm(d, view);
		const excluded =
			confirm && d.type === "wage" && !d.people ? d.rows.length - d.shares.length : 0;
		const body =
			label +
			(excluded
				? info(
						tr(
							`有 ${excluded} 个 BU 未选中或已申请。提交后，未选行不会保留在草稿箱。`,
							`${excluded} unidades excluidas o ya solicitadas. No se guardarán en borradores al enviar.`
						)
				  )
				: "") +
			(confirm ? "" : tiny(tr("申请人：", "Solicitante: ") + esc(d.applicant_name))) +
			workflow(d, confirm) +
			(d.proof_return ? tool.body : "") +
			(d.flow ? paymentInfo(d, view) : requestInfo(d, view) + invoicePanel(d, view)) +
			audit(d);
		if (confirm)
			return [
				body,
				bar(
					total(d.parts),
					d.cur,
					tr("本次申请", "Total solicitado"),
					btn("edit", tr("返回修改", "Editar")) +
						(d.type === "wage" && wagePreviewOnly()
							? ""
							: btn("send", tr("确认提交", "Enviar solicitud"), "primary"))
				),
			];
		return [body + (d.proof_return ? "" : tool.body), tool.footer];
	}
	function audit(d) {
		if (!d.history) return "";
		const texts = {
			...flowNames(),
			countersign: tr("集团复核", "Segunda firma"),
			invoice: tr("补传发票", "Factura adjunta"),
			wage_proof: tr("补传工资凭证", "Comprobante de nómina adjunto"),
			submitted: tr("提交", "Envío"),
			approved: tr("通过", "Aprobación"),
			back: tr("退回", "Devolución"),
			proof_returned: tr("财务退回换凭证", "Finanzas solicitó otro comprobante"),
			proof_resubmitted: tr("已更换凭证并重提", "Comprobante sustituido y reenviado"),
			corrected: tr("重提", "Corrección"),
			annotated: tr("修改付款备注", "Nota de pago editada"),
			paid: tr("已登记", "Registrado"),
			shipment_linked: tr("关联运单", "Guía vinculada"),
			costed: tr("已回写成本", "Costos registrados"),
		};
		const items = d.history
			.map((e) =>
				tiny(
					esc(e.time.slice(0, 16)) +
						" · " +
						(texts[e.action] || esc(e.action)) +
						(e.bu ? " · " + esc(e.bu) : "") +
						" · " +
						esc(e.by) +
						(e.note ? " · " + esc(e.note) : "") +
						(e.old_proof
							? btn(
									"previous-proof:" + e.old_proof,
									tr("查看原凭证", "Ver comprobante anterior"),
									"link"
							  )
							: "")
				)
			)
			.join("");
		return (
			(d.ref && !d.settlements
				? info(
						esc(d.paid_on) +
							" · " +
							tr("付款参考号：", "Referencia: ") +
							esc(d.ref) +
							(d.purchase_voucher
								? " · " + tr("收付款单", "Pago") + " " + esc(d.purchase_voucher)
								: ""),
						"check"
				  )
				: "") +
			(d.payment_note ? info(esc(d.payment_note)) : "") +
			"<details><summary>" +
			tr("办理记录", "Historial") +
			"</summary>" +
			items +
			"</details>"
		);
	}
	function actionForm(d, view) {
		let body = "",
			actions = "";
		const wait = filterParts(d, "pending"),
			back = filterParts(d, "back");
		if (returning) {
			const part = d.parts.find((p) => p.co === returning);
			body = "<h2>" + (d.flow ? flowNames()[d.flow] : nameOf(part.co)) + "</h2>";
			if (view === "review" || view === "desk") {
				if (returning === "proof")
					body += info(
						tr(
							"仅退回凭证。申请人更换后直接交回财务审核，已通过的审批保留。",
							"Solo se cambia el comprobante. Se conservan las autorizaciones y vuelve a Finanzas."
						)
					);
				body += field(tr("退回原因", "Motivo de devolución"), "reason", reason);
				actions =
					btn("cancel", tr("取消", "Cancelar")) +
					btn("back", tr("确认退回", "Confirmar devolución"), "primary");
			} else {
				body += info(esc(part.note));
				body +=
					"<label>" +
					tr(
						"业务单元编码、人数、实发金额（每行一个业务单元）",
						"Unidad, personas e importe neto por fila"
					) +
					'<textarea data-k="paste" rows="4">' +
					esc(paste) +
					"</textarea></label>";
				actions =
					btn("cancel", tr("取消", "Cancelar")) +
					btn("resend", tr("重新提交", "Reenviar"), "primary");
			}
		} else if (view === "review" && d.flow === "split") {
			body = "";
		} else if (d.flow && view === "review") {
			const ok =
				d.flow === "payment" && d.first_payment_by
					? tr("复核通过", "Autorizar como grupo")
					: tr("通过", "Aprobar");
			const proof = d.flow === "finance" && d.freight && d.file;
			actions =
				btn(
					"return:all",
					proof ? tr("退回整单", "Devolver solicitud") : tr("退回", "Devolver")
				) +
				(proof
					? btn("return:proof", tr("退回换凭证", "Solicitar otro comprobante"))
					: "") +
				btn("approve:all", ok, "primary");
		} else if (view === "review" && wait.length) {
			if (d.type !== "wage") actions = btn("return:" + wait[0].co, tr("退回", "Devolver"));
			actions += btn(
				"approve:all",
				wait.length > 1 ? tr("全部通过", "Aprobar todo") : tr("审批通过", "Aprobar"),
				"primary"
			);
		} else if (view === "mine" && d.proof_return) {
			body =
				info(tr("财务退回原因", "Motivo de Finanzas") + " · " + esc(d.reason)) +
				`<div class="stack"><div class="pair"><div class="line"><h2>${tr(
					"待更换的凭证",
					"Comprobante por sustituir"
				)}</h2>
				${btn("proof", esc(d.file), "link")}</div>
				<label class="op-upload">${icon("file")}${
					d.replacement
						? esc(d.replacement.name)
						: tr("选择新凭证", "Elegir otro comprobante")
				}
				<input type="file" data-replacement accept=".jpg,.jpeg,.png,.pdf"></label></div>
				${tiny(
					tr(
						"支持 JPG、PNG 或 PDF，最大 5 MB。原凭证保留在办理记录中，金额和分摊不变。",
						"JPG, PNG o PDF de hasta 5 MB. Se conserva el original en el historial, sin cambiar el importe ni el reparto."
					)
				)}</div>`;
			actions = btn(
				"resubmit-proof",
				tr("重新提交财务审核", "Reenviar a Finanzas"),
				"primary",
				d.replacement ? "" : "disabled"
			);
		} else if (
			view === "mine" &&
			config.can_manage_requests &&
			filterParts(d, "paid").length
		) {
			actions = btn("annotate", tr("编辑付款备注", "Editar nota de pago"));
		} else if (view === "mine" && config.can_manage_requests && d.flow) {
			actions = btn(
				"fix:" + d.parts[0].co,
				tr("编辑并重提", "Editar y reenviar"),
				"primary"
			);
		} else if (view === "mine" && back.length && (d.flow || d.type !== "wage")) {
			actions = btn("fix:" + back[0].co, tr("修改重提", "Corregir y reenviar"), "primary");
		} else if (view === "desk") {
			body =
				'<div class="fields">' +
				(d.bank
					? ""
					: select(tr("付款账户", "Cuenta de pago"), "payBank", bankOpts(d), payBank)) +
				field(tr("银行付款参考号", "Referencia bancaria"), "ref", paymentRef) +
				field(tr("实际付款日", "Fecha real de pago"), "paidOn", paidOn, "date") +
				(d.personal_advance || d.settlements || d.orders?.some((row) => row.trade_order)
					? btn(
							"receipt",
							icon("file") +
								esc(
									d.receipt?.file ||
										tr("上传银行回单", "Adjuntar comprobante bancario")
								)
					  )
					: "") +
				"</div>" +
				info(
					tr(
						"请在实际付款后登记。登记不会发起转账。",
						"Registra después de pagar. El registro no realiza una transferencia."
					)
				);
			const ready = d.personal_advance
				? d.receipt?.id
				: salary(d) && (d.sheet_url || d.needs_wage_proof)
				? d.file
				: d.settlements || d.invoices?.length || (salary(d) && d.file);
			actions =
				(d.flow ? btn("return:all", tr("退回", "Devolver")) : "") +
				btn(
					"paid",
					tr("登记已付款", "Registrar pago"),
					"primary",
					ready ? "" : "disabled"
				);
		}
		return {
			body,
			footer: bar(
				total(d.parts),
				d.cur,
				view === "review"
					? tr("本人授权范围", "Mi ámbito")
					: tr("申请总计", "Total solicitado"),
				actions
			),
		};
	}
	function accessPage() {
		const roles = {
			finance: tr("财务审核", "Revisión financiera"),
			"salary-finance": tr("工资社保财务审核", "Revisión financiera de nómina"),
			approval: tr("分摊确认 · 付款和报销", "Confirmar el reparto de pagos y reembolsos"),
			payment: tr("付款审批 · 付款和报销", "Autorizar pagos y reembolsos"),
			"salary-payment": tr("付款审批 · 工资社保", "Autorizar pagos de nómina"),
			"allocation-owner": tr(
				"人事填报 · 工资社保、房租水电",
				"Captura de RR. HH. · nómina, seguridad social, renta y servicios"
			),
			"salary-approval": tr("分摊确认 · 工资社保", "Confirmar reparto de nómina"),
			cashier: tr("付款登记", "Registrar pagos"),
			"bank-match": tr(
				"采购银行流水核销（需付款登记）",
				"Conciliar pagos de compras (requiere registrar pagos)"
			),
			"pay-BUCN006": tr(
				"BUCN006 · 指定外币账户选户",
				"BUCN006 · Cuentas en divisas asignadas"
			),
			"pay-BUCN007": tr(
				"BUCN007 · 指定外币账户选户",
				"BUCN007 · Cuentas en divisas asignadas"
			),
			"direct-BUMX008": tr(
				"BUMX008 · 集团复核人本人申请直送财务",
				"BUMX008 · Envío directo a Finanzas del responsable de segunda firma"
			),
			"salary-cashier": tr("工资代发登记", "Registrar nómina"),
		};
		const selector = select(
			tr("授权公司", "Empresa"),
			"chosen",
			access.map((k) => [k, k + " · " + companies[k]]),
			chosen
		);
		const lines = Object.entries(groups)
			.map(
				([key, g]) =>
					"<tr><td>" +
					(key.startsWith("settle-")
						? tr("BU 应付经办人", "Gestión de saldos por pagar") +
						  " · " +
						  esc(unitOption(key.slice(7)))
						: roles[key]) +
					'</td><td class="word">' +
					((g.labels || g.users).map(esc).join("、") || "—") +
					"</td><td>" +
					btn(
						"group:" + key,
						g.exists ? tr("管理人员", "Administrar") : tr("指定人员", "Asignar"),
						"link"
					) +
					"</td></tr>"
			)
			.join("");
		return [
			'<div class="line">' +
				selector +
				(config.can_configure
					? btn("rules", tr("审批流配置", "Flujos de aprobación"))
					: "") +
				"</div>" +
				grid(
					txt(
						["权限", "Acceso"],
						["已授权人员", "Usuarios activos"],
						["操作", "Acción"]
					),
					lines
				) +
				info(
					tr(
						"BU 应付按承担 BU 指定经办人。人事填报、审批和出纳登记分别授权。仅 Administrator 可自审和办理全部节点。",
						"Asigna a los responsables de saldos por unidad. La captura, aprobación y tesorería requieren permisos separados. Solo Administrator puede autoaprobar y gestionar todas las etapas."
					)
				),
			"",
		];
	}
	function manage(key) {
		if (groups[key].exists) return frappe.set_route("Form", "User Group", groups[key].name);
		const co = chosen;
		frappe.prompt(
			[
				{
					fieldname: "user",
					label: tr("人员", "Usuario"),
					fieldtype: "Link",
					options: "User",
					reqd: 1,
					get_query: () => ({ filters: { enabled: 1, user_type: "System User" } }),
				},
			],
			({ user }) =>
				run(async () => {
					await call("create_group", { co, action: key, user });
					await load();
				}),
			tr("指定人员 · ", "Asignar · ") +
				(key.startsWith("settle-") ? esc(unitOption(key.slice(7))) : nameOf(co)),
			tr("确认授权", "Autorizar")
		);
	}
	function draftMenu() {
		if (!savedDrafts) return "";
		if (!savedDrafts.length)
			return tiny(tr("暂无已保存的草稿", "No hay borradores guardados"));
		return `<div class="op-options">${savedDrafts
			.map((r) =>
				btn(
					"resume:" + r.id,
					`<strong>${
						r.type === "wage"
							? natureNames()[r.nature]
							: esc(r.payee) || names()[r.type]
					}</strong>
			<span>${esc(r.start || r.date)} · ${esc(companies[r.payer])}</span><span>${esc(
						r.modified
					)}</span>`,
					"quiet"
				)
			)
			.join("")}</div>`;
	}
	async function resumeDraft(category, key) {
		const { id, version, form } = await call("drafts", { category, key });
		const wage = category === "wage",
			i = wage ? buildPeriods(form) : null;
		const next = wage ? startWage(i) : expense(form.type);
		if (wage && !form.people) delete next.people;
		Object.assign(next, form, { draft_id: id, draft_version: version });
		if (next.bank && !paymentAccounts(next).some((a) => a.key === next.bank)) {
			next.bank = "";
			notice = tr("原付款账户已不可用，请重新选择", "Vuelve a elegir la cuenta de pago");
		}
		state[wage ? "w" : state.section] = next;
		recent = savedDrafts = null;
		render();
	}
	function render() {
		if (picker?.link) {
			root.innerHTML = `<div class="body">${freightPicker()}</div><div class="feedback red" role="alert"></div>`;
			return;
		}
		const p = state.page,
			draft = ["wage", "pay", "claim"].includes(p);
		const form = p === "wage" ? state.w : state[p];
		const canSave =
			draft &&
			!linked &&
			!correcting &&
			!token &&
			(p === "wage" ? !wagePreviewOnly() : form?.matrix);
		const title =
			p === "confirm"
				? tr("核对申请", "Revisar solicitud")
				: p === "pay" && state.pay?.hours
				? tr("计时委外", "Servicio por hora")
				: p === "paste"
				? state.section === "wage"
					? tr("导入工资明细", "Importar nómina")
					: tr("粘贴分摊金额", "Pegar importes")
				: p === "access"
				? tr("运营授权", "Accesos")
				: names()[section];
		const [body, footer] =
			p === "access"
				? accessPage()
				: p === "wage"
				? startPage()
				: p === "paste"
				? state.section === "wage"
					? pastePage()
					: matrixPaste(state[state.section])
				: p === "confirm"
				? detailPage(true)
				: p === "detail"
				? detailPage()
				: draft
				? expensePage()
				: requestList(p);
		root.lang = state.es ? "es" : "zh-CN";
		root.innerHTML =
			'<div class="top"><h1>' +
			title +
			"</h1>" +
			(state.section === "wage" && wagePreviewOnly()
				? badge(
						tr(
							"管理员预览 · 正式申请由人事提交",
							"Vista previa de administración · Envía RR. HH."
						)
				  )
				: draft && (state[p]?.category !== "settlement" || state[p].settlements?.length)
				? badge(tr("草稿", "Borrador"))
				: "") +
			'<span class="grow"></span>' +
			(canSave
				? (form.draft_id ? btn("new-form", tr("新建", "Nueva")) : "") +
				  btn(
						"draft-list",
						savedDrafts
							? tr("收起草稿", "Cerrar borradores")
							: tr("草稿箱", "Borradores")
				  ) +
				  btn("save-draft", tr("保存草稿", "Guardar borrador"))
				: "") +
			(linked
				? ""
				: p === section && !draft
				? btn("refresh", tr("刷新", "Actualizar"))
				: btn("nav:mine", tr("我的申请", "Mis solicitudes"))) +
			'</div><div role="status" class="feedback green">' +
			esc(notice) +
			'</div><div class="body">' +
			(canSave ? draftMenu() : "") +
			body +
			'</div><div class="feedback red" role="alert"></div>' +
			footer;
		const all = root.querySelector('[data-check="all"]');
		if (all) all.indeterminate = !all.checked && !!selectedWages().length;
	}
	function fail(message) {
		const area = root.querySelector("[role=alert]");
		if (area) {
			area.textContent = message;
			area.scrollIntoView({ block: "nearest" });
		} else frappe.msgprint(esc(message));
	}
	async function run(fn) {
		if (busy) return;
		busy = true;
		root.inert = true;
		try {
			await fn();
		} catch (e) {
			if (!e?._server_messages && !e?.responseJSON?._server_messages) {
				console.error("Operations: request failed", e?.status || e?.name);
				fail(
					tr(
						"操作未确认，请刷新我的申请核对。",
						"Acción sin confirmar. Actualiza Mis solicitudes para verificar."
					)
				);
			}
		} finally {
			busy = false;
			root.inert = false;
		}
	}
	function nav(target) {
		if (target === section) return load();
		frappe.set_route("operations-" + target);
	}
	function openDoc(id) {
		state.selected = id;
		state.page = "detail";
		returning = null;
		paymentRef = "";
		payBank = "";
		paidOn = today();
		render();
	}
	async function load(selectedOperation = "") {
		const number = ++epoch;
		const fromWage = section === "pay" && frappe.route_options?.payment_category;
		const fromOrder = fromWage === "supplier" && frappe.route_options?.purchase_order;
		const fromNature =
			fromOrder && frappe.route_options?.payment_nature === "final" ? "final" : "advance";
		if (fromOrder && (correcting || token)) {
			frappe.msgprint(
				tr(
					"请先处理当前修改或核对上次提交结果。",
					"Termina la corrección o verifica el envío anterior."
				)
			);
			return;
		}
		const operation =
			selectedOperation ||
			linked?.operation ||
			(["mine", "review", "desk"].includes(section) &&
				frappe.route_options?.freight_operation);
		if (operation && frappe.route_options?.freight_operation === operation)
			delete frappe.route_options.freight_operation;
		const c = await call(
			"options",
			["pay", "mine", "desk"].includes(section)
				? { freight: 1 }
				: section === "wage"
				? { payroll: 1 }
				: {}
		);
		if (number !== epoch) return;
		if (
			section === "wage" &&
			config &&
			(config.admin !== c.admin ||
				config.grants.payroll.join() !== c.grants.payroll.join() ||
				access.join() !== c.access.join())
		) {
			state.w = null;
			state.docs = [];
		}
		if (
			config &&
			(config.grants.settlement?.join() !== c.grants.settlement?.join() ||
				access.join() !== c.access.join())
		) {
			delete drafts.settlement;
			if (state.pay?.category === "settlement") {
				state.pay = c.grants.settlement?.length
					? { type: "pay", category: "settlement", date: c.today }
					: null;
				preview = null;
				correcting = null;
				root.innerHTML = "";
			}
		}
		config = c;
		recent = savedDrafts = null;
		access = c.access;
		companies = Object.fromEntries(
			Object.entries(c.companies).map(([code, name]) => [
				code,
				frappe.boot?.company_labels?.[name] || name,
			])
		);
		units = c.units;
		allowedBU = Object.keys(units);
		const duesOnly =
			!access.length &&
			c.grants.settlement?.length &&
			!linked &&
			["pay", "mine"].includes(section);
		if (
			(!access.length && !duesOnly) ||
			(!allowedBU.length && ["pay", "claim"].includes(section)) ||
			(section === "wage" && !codes().length)
		) {
			root.innerHTML =
				'<div class="body">' +
				info(
					section === "wage" && access.length
						? tr(
								"请在运营授权中指定人事填报人。",
								"Asigna al responsable de RR. HH. en Accesos."
						  )
						: tr(
								"请在运营授权中配置公司和人员。",
								"Configura las empresas y los usuarios en Accesos."
						  )
				) +
				(config.admin
					? "<div>" + btn("nav:access", tr("运营授权", "Accesos"), "primary") + "</div>"
					: "") +
				"</div>";
			return;
		}
		if (section === "access") {
			chosen = chosen || access[0];
			groups = await call("groups", { co: chosen });
		} else if (section === "wage") {
			const i = buildPeriods(state.w);
			if (state.w) state.w.i = i;
			else state.w = startWage(i);
		} else if (["pay", "claim"].includes(section)) {
			if (linked?.hourly) {
				state.pay ??= {
					...expense("pay", "hourly"),
					category: "daily",
					nature: "hourly",
					bu: "",
					entity: "",
					payer: "",
					payee: c.full_name,
					cur: "MXN",
					lines: [[14, today(), "", 0]],
					hours: [[0, 0]],
				};
			} else if (
				linked &&
				!paymentCompanies(linked.rows.find((r) => r.currency)?.currency).length
			) {
				root.innerHTML = info(
					tr(
						"当前没有可用该币种付款的授权公司。",
						"No hay empresa autorizada para esta moneda."
					)
				);
				return;
			}
			if (
				!linked &&
				["supplier", "daily", "other", "freight", "settlement"].includes(fromWage)
			) {
				delete frappe.route_options.payment_category;
				if (state.pay) drafts[state.pay.category] = state.pay;
				if (fromOrder) {
					rememberSupplier(drafts.supplier);
					drafts.supplier = { ...expense("pay", "supplier"), nature: fromNature };
					search = String(fromOrder);
					delete frappe.route_options.purchase_order;
					delete frappe.route_options.payment_nature;
				}
				if (
					(fromWage !== "freight" || c.freight_types) &&
					(fromWage !== "settlement" || c.grants.settlement?.length)
				)
					state.pay =
						drafts[fromWage] ||
						(fromWage === "freight" ? freightDraft() : expense("pay", fromWage));
			}
			if (duesOnly && state.pay?.category !== "settlement")
				state.pay = expense("pay", "settlement");
			state[section] ??= linked
				? freightDraft(linked.rows, linked.support)
				: expense(
						section,
						section === "pay" && !allocationCompanies().length ? "supplier" : "daily"
				  );
			if (state[section].category === "supplier" && c.purchase) {
				await fetchOrders();
				if (number !== epoch) return;
				if (fromOrder && !linked) {
					const item = orderRows.find((o) => o.name === fromOrder);
					if (
						item &&
						!item.blocked &&
						orderLimit(state.pay, item) > 0 &&
						!state.pay.orders.length
					) {
						selectOrder(state.pay, item);
						syncOrders(state.pay);
					}
				}
			}
			if (state[section].category === "settlement") {
				await loadDues(state[section]);
				if (number !== epoch) return;
			}
		} else {
			allRequests = section === "mine" && c.can_manage_requests && allRequests;
			const list = await call("requests", {
				view: section,
				offset,
				...(allRequests ? { all_requests: 1 } : {}),
				...(operation ? { operation } : {}),
			});
			if (number !== epoch) return;
			state.docs = list.items;
			next = list.next;
		}
		state.section = section;
		state.page = section;
		state.selected = null;
		returning = null;
		correcting = null;
		picker = null;
		preview = null;
		if (linked?.operation) {
			const original = state.docs[0];
			if (!original?.freight?.can_link) {
				root.innerHTML = info(
					tr(
						"申请已关联或没有关联权限，请刷新。",
						"La guía ya está vinculada o no tienes permiso. Actualiza la página."
					)
				);
				return;
			}
			return chooseFreight(original, "", true);
		}
		if (operation) return openDoc(operation);
		if (linked?.importing && c.freight_types && !state.pay.freight.lines.some((r) => r.name))
			openStatement(state.pay);
		render();
	}
	function dataFor(d) {
		const {
			type,
			cur,
			bank,
			payer,
			date,
			bu,
			payee,
			basis,
			proof,
			lines,
			start,
			cycle,
			category,
			nature,
			region,
			receive,
			party,
			refund,
			period,
			staff_bank,
			purpose,
		} = d;
		if (d.settlements)
			return {
				type,
				cur,
				bank,
				payer,
				date,
				bu,
				category,
				settlements: d.settlements.map(({ source, sum }) => ({ source, sum })),
			};
		const common = {
			type,
			cur,
			bank: byAccount(d) ? "" : bank,
			payer,
			date,
			bu,
			category,
			nature,
			proof,
			region,
			receive,
			party,
			refund,
			period,
			staff_bank,
			purpose,
			...(d.draft_id ? { draft_id: d.draft_id, draft_version: d.draft_version } : {}),
			remove_proof: !!correcting && !d.file,
			invoices: (d.attachments || []).map((r) => r.id),
		};
		return type === "wage"
			? {
					...common,
					start,
					cycle,
					sheet_url: d.sheet_url,
					payroll_note: d.payroll_note,
					...(d.people
						? { people: d.people }
						: {
								rows: d.shares.map(({ bu, count, sum }) => ({
									bu,
									count: count ?? null,
									sum,
								})),
						  }),
			  }
			: d.matrix
			? { ...common, payee, receive_bank: d.receive_bank, lines, line_splits: d.line_splits }
			: {
					...common,
					basis,
					entity: d.entity,
					payee,
					lines:
						d.freight?.mode === "direct"
							? lines.map((r, i) => [
									10,
									r[1],
									r[2].trim() || d.freight.lines[i].label,
									r[3],
							  ])
							: lines,
					...(d.hours
						? { hours: d.hours, requested_account: d.bank ? "" : d.requested_account }
						: {}),
					shares: d.shares.map(({ bu, sum }) => ({ bu, sum })),
					orders: d.orders?.map(({ name, unit, revision, sum }) => ({
						name,
						unit,
						revision,
						sum,
					})),
					...(d.freight
						? {
								freight: {
									mode: d.freight.mode,
									checked: d.freight.checked,
									support: d.freight.support,
									bill_cents: d.billTotal?.trim()
										? cents(d.billTotal)
										: undefined,
									statement_cents: d.freight.statement_cents,
									...(byAccount(d)
										? { accounts: d.freight.lines.map((r) => r.account) }
										: {}),
									lines: d.freight.lines.map(
										({
											name,
											key,
											revision,
											amount,
											estimate,
											statement_method,
										}) => ({
											name,
											key,
											revision,
											...(statement_method ? { statement_method } : {}),
											unpriced:
												d.freight.historical &&
												amount == null &&
												estimate == null,
										})
									),
								},
						  }
						: {}),
			  };
	}
	async function submitPreview() {
		if (preview.type === "wage" && wagePreviewOnly()) return;
		if (correcting) return mutation("correct", dataFor(preview));
		token ||= newToken();
		const previewCategory = preview.category,
			previewUnit = preview.bu;
		const result = await call("submit", { data: dataFor(preview), token }).catch((error) => {
			// Allow another draft save after a rejected validation. Keep the same key on a lost response.
			if (
				error?.exc_type === "ValidationError" ||
				error?.responseJSON?.exc_type === "ValidationError"
			)
				token = "";
			throw error;
		});
		token = "";
		preview = null;
		const receipt = result.ids?.join(" · ") || result.id;
		recent = savedDrafts = null;
		if (linked) return linked.submitted(receipt);
		if (section === "wage") state.w = startWage(state.w.i);
		else {
			delete drafts[previewCategory];
			if (previewCategory === "freight") {
				delete drafts.direct;
				delete drafts.byWaybill;
			}
			state[section] =
				previewCategory === "freight" ? freightDraft() : expense(section, previewCategory);
			if (previewCategory === "settlement") {
				Object.assign(state[section], {
					dues: [],
					settlements: [],
					filter: "pending",
					unitFilter: previewUnit,
				});
				frappe.route_options = { freight_operation: result.id };
			}
		}
		state.page = section;
		render();
		frappe.show_alert({ indicator: "green", message: tr("已提交 ", "Enviada ") + receipt });
		return nav("mine");
	}
	async function submitReplacement(doc) {
		if (!doc.proof_return || !doc.replacement) return;
		// Send the bytes with the versioned decision. Choosing a file must not create an orphan.
		const body = new FormData();
		body.set("name", doc.id);
		body.set("version", doc.version);
		body.set("action", "resubmit_proof");
		body.set("data", "{}");
		body.set("evidence", doc.replacement);
		const res = await fetch("/api/method/deeplinkerp_branding.services.operations.decide", {
			method: "POST",
			headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
			body,
		});
		const result = await res.json();
		if (!res.ok || result.message?.id !== doc.id) {
			const last = JSON.parse(result._server_messages || "[]").at(-1);
			return fail(
				(typeof last === "string" ? JSON.parse(last) : last)?.message ||
					tr("未确认更新，请刷新核对凭证。", "Actualiza y verifica el comprobante.")
			);
		}
		notice = tr(
			"凭证已更换，已交回财务审核",
			"Comprobante actualizado y reenviado a Finanzas"
		);
		return load(doc.id);
	}
	async function mutation(action, data) {
		const d = findDoc();
		await call("decide", { name: d.id, version: d.version, action, data });
		notice = tr("已更新 ", "Actualizada ") + d.id;
		state.section = section;
		offset = 0;
		await load();
	}
	function decide(k, co) {
		const d = findDoc();
		if (k === "fix") {
			if (d.flow && d.type === "wage") {
				const i = buildPeriods(d);
				correcting = d.id;
				state.section = state.page = "wage";
				state.w = {
					...startWage(i),
					...structuredClone(d),
					i,
					people: structuredClone(d.people),
					rows: wageRows(d).map(({ bu, count, sum }) => ({ bu, count, sum })),
				};
				render();
				return;
			}
			if (d.settlements) {
				correcting = d.id;
				state.section = state.page = "pay";
				state.pay = {
					...expense("pay", "settlement"),
					bu: d.bu,
					bank: d.bank,
					payer: d.payer,
					date: d.date,
					settlements: d.settlements,
				};
				return loadDues(state.pay).then(render);
			}
			if (d.type !== "wage") {
				correcting = d.id;
				state.section = d.type;
				state.page = d.type;
				state[d.type] = {
					...expense(d.type, d.category),
					...structuredClone(d),
					entity: d.parts[0].co,
					month: d.period,
					shared: d.category !== "supplier" && d.shares?.some((p) => p.bu !== d.bu),
					splits: (d.shares || []).map(({ bu, sum }) => ({ bu, sum })),
				};
				if (d.hours) delete state[d.type].matrix;
				else if (d.category === "daily") {
					const revised = state[d.type],
						shares = d.shares || [{ bu: d.bu, sum: lineSum(d) }];
					revised.month = d.period || d.date.slice(0, 7);
					revised.matrix = shares.map((s) => ({
						bu: s.bu,
						cells: d.lines.map((r, i) =>
							d.line_splits
								? d.line_splits[i].find((x) => x.bu === s.bu)?.sum ?? 0
								: d.lines.length === 1
								? s.sum
								: shares.length === 1
								? r[3]
								: null
						),
					}));
					if (!d.line_splits && shares.length > 1 && d.lines.length > 1)
						notice = tr(
							"原单仅有 BU 合计，请按费用重新分摊",
							"La solicitud solo tenía totales. Reparte cada concepto."
						);
				}
				if (d.category === "supplier") return fetchOrders();
				render();
				return;
			}
			returning = co;
			paste = wageText(d.parts.find((p) => p.co === co).amounts);
		} else if (k === "resend") {
			const rows = [],
				seen = new Set();
			for (const line of paste.trim().split(/\r?\n/)) {
				const vals = line.trim().split(/\s+/),
					[bu, n, raw] = vals;
				if (
					vals.length !== 3 ||
					seen.has(bu) ||
					!allowedBU.includes(bu) ||
					!codes().includes(returning) ||
					!cents(raw) ||
					!/^[1-9]\d{0,5}$/.test(n)
				)
					return fail(
						tr("请核对业务单元、人数和金额", "Verifica unidad, personas e importe")
					);
				seen.add(bu);
				rows.push({ bu, count: Number(n), sum: cents(raw) });
			}
			return mutation("correct", { rows, co: returning });
		} else if (k === "return") {
			returning = co;
			reason = "";
		} else if (k === "cancel") {
			returning = null;
		} else if (k === "back") {
			if (!reason.trim())
				return fail(tr("请填写退回原因", "Indica el motivo de la devolución"));
			if (returning === "proof") return mutation("return_proof", { note: reason });
			return mutation("back", { co: returning, bu: returning, note: reason });
		} else if (k === "approve" || k === "paid") {
			if (k === "paid" && (!paymentRef.trim() || !paidOn || !(d.bank || payBank)))
				return fail(
					tr("请填写账户、付款日期和参考号", "Indica cuenta, fecha y referencia")
				);
			const amount =
				d.flow === "split"
					? d.shares.find((r) => r.bu === co).total
					: total(
							k === "paid"
								? d.parts
								: d.parts.filter(
										(p) =>
											p.status === "pending" && (co === "all" || p.co === co)
								  )
					  );
			const data =
				k === "paid"
					? {
							ref: paymentRef,
							paid_on: paidOn,
							bank: payBank,
							amount,
							...(d.receipt ? { receipt: d.receipt.id } : {}),
					  }
					: { co, bu: co };
			return frappe.confirm(
				(k === "paid"
					? tr("确认已实际支付并登记？", "¿Ya se pagó y deseas registrarlo?")
					: tr("确认审批通过？", "¿Confirmas la aprobación?")) +
					" " +
					d.cur +
					" " +
					money(amount),
				() => run(() => mutation(k === "paid" ? "paid" : "approved", data))
			);
		}
		render();
		if (k === "return") root.querySelector('[data-k="reason"]')?.focus();
	}
	async function download(index = -1, original = "", revision = 0) {
		const data = await call("proof", {
			name: state.selected,
			view: section,
			index,
			...(original ? { original } : {}),
			...(revision ? { revision } : {}),
		});
		saveFile(data);
	}
	function saveFile(data) {
		const a = document.createElement("a");
		const buffer = Uint8Array.from(atob(data.content), (s) => s.charCodeAt(0));
		a.href = URL.createObjectURL(new Blob([buffer], { type: "application/octet-stream" }));
		a.download = data.name;
		a.click();
		setTimeout(() => URL.revokeObjectURL(a.href), 30000);
	}
	function cycle(i) {
		if (i === state.w.i) return;
		const change = () => {
			const prev = state.w;
			state.w = startWage(i);
			state.w.nature = prev.nature;
			if (!prev.people) delete state.w.people;
			if (prev.draft_id)
				Object.assign(state.w, {
					draft_id: prev.draft_id,
					draft_version: prev.draft_version,
				});
			if (correcting)
				Object.assign(state.w, {
					attachments: prev.attachments,
					file: prev.file,
					proof: prev.proof,
					invoices: prev.invoices,
				});
			render();
		};
		if (
			state.w.people?.length ||
			state.w.rows.length ||
			state.w.sheet_url ||
			state.w.payroll_note ||
			state.w.file ||
			state.w.attachments.length
		)
			return frappe.confirm(
				tr(
					"切换期间会清空当前填写的明细、链接与备注，继续吗？",
					"Cambiar de periodo borra las filas, el enlace y la nota. ¿Continuar?"
				),
				change,
				render
			);
		change();
	}
	async function click(action) {
		const [k, arg, sub] = action.split(":"),
			d = state.section === "wage" ? state.w : state[state.section],
			w = state.w;
		notice = "";
		switch (k) {
			case "save-draft": {
				if (d.matrix?.some((r) => r.cells.some(Number.isNaN)))
					return fail(
						tr("请先修正无效的分摊金额", "Corrige los importes inválidos del reparto")
					);
				const result = await call("save_draft", {
					form: d,
					key: d.draft_id || "",
					version: d.draft_version || 0,
				});
				d.draft_id = result.id;
				d.draft_version = result.version;
				savedDrafts = null;
				notice = tr(
					"草稿已保存，可从草稿箱继续填写",
					"Borrador guardado. Continúa desde Borradores"
				);
				break;
			}
			case "draft-list":
				recent = null;
				savedDrafts = savedDrafts ? null : await call("drafts", { category: d.category });
				break;
			case "resume":
			case "new-form": {
				const changeForm = () => {
					if (k === "resume") return resumeDraft(d.category, arg);
					if (d.type === "wage") state.w = startWage(d.i);
					else state[state.section] = expense(d.type);
					recent = savedDrafts = null;
					render();
				};
				if (
					d.draft_id ||
					d.payee ||
					d.receive ||
					d.file ||
					d.attachments?.length ||
					d.sheet_url ||
					d.payroll_note ||
					d.people?.length ||
					d.rows?.length ||
					d.lines?.some((r) => r[2] || r[3])
				)
					return frappe.confirm(
						tr(
							"未保存的内容将被替换，继续吗？",
							"Se sustituirán los cambios sin guardar. ¿Continuar?"
						),
						() => run(changeForm)
					);
				return changeForm();
			}
			case "recent-payees":
				savedDrafts = null;
				recent = recent
					? null
					: await call("recent_payees", { payer: d.payer, cur: d.cur });
				break;
			case "use-payee":
				Object.assign(d, recent[Number(arg)], { from_history: true });
				recent = null;
				break;
			case "supplier-restore": {
				if (!supplierDrafts.length || correcting || token || d.category !== "supplier")
					return;
				const saved = supplierDrafts.shift();
				rememberSupplier(d);
				state[section] = drafts.supplier = saved.draft;
				search = saved.search;
				return fetchOrders();
			}
			case "category":
				recent = savedDrafts = null;
				picker = null;
				if (arg === "wage")
					return codes().length
						? nav("wage")
						: fail(
								tr(
									"请在运营授权中指定人事填报人。",
									"Asigna al responsable de RR. HH. en Accesos."
								)
						  );
				if (
					section === "wage" ||
					(["freight", "settlement"].includes(arg) && section !== "pay")
				) {
					frappe.route_options = { payment_category: arg };
					return nav("pay");
				}
				if (arg === "freight" && !config.freight_types)
					return fail(
						tr("没有物流付款申请权限", "Sin permiso para solicitar pagos de logística")
					);
				drafts[d.category] = d;
				state[state.section] =
					drafts[arg] || (arg === "freight" ? freightDraft() : expense(d.type, arg));
				if (arg === "settlement") return loadDues(state.pay).then(render);
				if (arg === "supplier" && config.purchase) return fetchOrders();
				break;
			case "link-shipment":
				return chooseFreight(findDoc(), "", true);
			case "freight-import":
				openStatement(d);
				break;
			case "statement-preview":
				return matchStatement();
			case "statement-reset":
				Object.assign(picker.statement, {
					sheet: "",
					sheets: null,
					result: null,
					workbook: "",
					filename: "",
				});
				break;
			case "statement-close":
				if (picker.statement.separate) picker = null;
				else delete picker.statement;
				break;
			case "statement-filter":
				picker.statement.filter = arg;
				break;
			case "statement-use":
				useStatement(d);
				break;
			case "freight-pick":
				if (d.freight.mode === "direct" && drafts.byWaybill) {
					drafts.direct = d;
					state[state.section] = drafts.byWaybill;
					break;
				}
				return chooseFreight(d);
			case "unpick":
				picker.chosen.delete([...picker.chosen.keys()][Number(arg)]);
				break;
			case "close-pick":
				picker = null;
				if (linked?.operation) return linked.cancel();
				break;
			case "use-pick":
				if (picker.link) return linkShipment(picker.link);
				applyFreight(d);
				if (picker) return;
				break;
			case "freight-direct":
				if (d.freight.mode !== "direct") {
					drafts.byWaybill = d;
					state[state.section] = drafts.direct || freightDraft();
				}
				break;
			case "freight-add":
				d.freight.lines.push({ key: "" });
				d.lines.push([10, d.lines.at(-1)[1], "", 0]);
				d.freight.checked = false;
				break;
			case "mode":
				d.type = arg;
				if (d.bank && !paymentAccounts(d).some((b) => b.key === d.bank)) d.bank = "";
				if (!ordinary(d) && d.payer === "HK001") {
					d.payer = d.entity;
					d.cur = currency(d.payer);
					d.bank = "";
				}
				break;
			case "lookup":
				return config.purchase
					? fetchOrders()
					: fail(tr("没有采购订单读取权限", "Sin acceso a las órdenes"));
			case "ordernext":
				return fetchOrders(orderNext);
			case "orderprev":
				return fetchOrders(Math.max(0, orderOffset - 25));
			case "drop":
				d.splits.splice(Number(arg), 1);
				break;
			case "entry": {
				if (!!w.people === (arg === "people")) return;
				const changeMode = () => {
					w.rows = [];
					if (arg === "people") w.people = [];
					else delete w.people;
					render();
				};
				if ((w.people || w.rows).length)
					return frappe.confirm(
						tr(
							"切换填报方式会清空当前明细，继续吗？",
							"Al cambiar se borrarán las filas actuales. ¿Continuar?"
						),
						changeMode
					);
				return changeMode();
			}
			case "pick-units": {
				const picker = root.querySelector(".op-unit-picker");
				for (const el of picker.querySelectorAll(":checked")) el.checked = false;
				syncUnitPicker();
				return picker.showModal();
			}
			case "cancel-units":
				return root.querySelector(".op-unit-picker").close();
			case "add-units": {
				const choices = root.querySelectorAll("[data-add-bu]:checked");
				if (!choices.length) return fail(tr("请先选择承担 BU", "Selecciona las unidades"));
				for (const el of choices)
					w.rows.push({ bu: el.dataset.addBu, count: null, sum: 0 });
				break;
			}
			case "wage-line":
				w.people.push({
					id: "",
					name: "",
					sum: 0,
					splits: [{ bu: wageUnits().length === 1 ? wageUnits()[0] : "", sum: 0 }],
				});
				break;
			case "person-plus": {
				const p = w.people[Number(arg)];
				const remaining = Math.max(0, p.sum - total(p.splits));
				if (p.splits.length === 1 && p.splits[0].sum === p.sum) p.splits[0].sum = 0;
				p.splits.push({ bu: "", sum: remaining });
				break;
			}
			case "person-minus": {
				const p = w.people[Number(arg)];
				if (p.splits.length > 1) p.splits.splice(Number(sub), 1);
				if (p.splits.length === 1) p.splits[0].sum = p.sum;
				break;
			}
			case "wage-drop":
				(w.people || w.rows).splice(Number(arg), 1);
				break;
			case "unit-plus":
				d.matrix.push({ bu: "", cells: d.lines.map(() => null) });
				break;
			case "unit-minus":
				if (d.matrix.length > 1) d.matrix.splice(Number(arg), 1);
				break;
			case "even":
				evenRemainder(d, Number(arg));
				break;
			case "matrix-use":
				return pasteMatrix(d);
			case "split":
				d.splits.push({ bu: "", sum: Math.max(0, lineSum(d) - total(d.splits)) });
				break;
			case "unbill":
				d.attachments.splice(Number(arg), 1);
				break;
			case "download":
				return download(Number(arg));
			case "annotate":
				return frappe.prompt(
					[
						{
							fieldname: "note",
							fieldtype: "Small Text",
							label: tr("付款备注", "Nota de pago"),
							default: findDoc().payment_note || "",
						},
					],
					({ note }) => run(() => mutation("annotate", { note: note || "" })),
					tr("编辑付款备注", "Editar nota de pago")
				);
			case "scope":
				allRequests = arg === "all";
				offset = 0;
				return load();
			case "refresh":
			case "next":
			case "prev":
				offset = k === "next" ? next : k === "prev" ? Math.max(0, offset - 100) : 0;
				return load();
			case "proof":
				return download();
			case "previous-proof":
				return download(-1, "", Number(arg));
			case "resubmit-proof":
				return submitReplacement(findDoc());
			case "original":
				return download(Number(action.split(":")[2]), arg);
			case "dues-refresh":
				if (!correcting) return load();
				return call("options").then((options) => {
					if (!options.grants.settlement?.includes(d.bu)) return load();
					config = options;
					access = options.access;
					return loadDues(d).then(render);
				});
			case "repayment":
				frappe.route_options = { freight_operation: arg };
				return nav("mine");
			case "group":
				return manage(arg);
			case "nav":
				return nav(arg);
			case "rules":
				return frappe.set_route("approval-flows", {
					lane: "Operations",
					company: config.companies[chosen],
				});
			case "dual":
				return frappe
					.require("/assets/deeplinkerp_branding/js/bu_dual.js?v=d6c391b0d19e&ext=.js")
					.then(() => window.DLPBuDual());
			case "cycle":
				return cycle(Number(arg));
			case "wage-template":
				return call("wage_template").then(saveFile);
			case "matrix-paste":
			case "paste":
				wageFile = null;
				state.page = "paste";
				paste = "";
				imported = null;
				break;
			case "cancel-paste":
				wageFile = imported = null;
				paste = "";
				state.page = state.section;
				break;
			case "fill":
				paste = w.people
					? [
							personHeader(),
							...w.people.flatMap((p) =>
								p.splits.map((s) => [
									p.id,
									p.name,
									(p.sum / 100).toFixed(2),
									s.bu,
									(s.sum / 100).toFixed(2),
								])
							),
					  ]
							.map((row) => row.join("\t"))
							.join("\n")
					: wageText(w.rows);
				imported = null;
				break;
			case "verify":
				return verifyPaste();
			case "apply":
				if (!imported) return;
				if (w.people) w.people = imported;
				else w.rows = imported;
				wageFile = null;
				imported = null;
				paste = "";
				state.page = "wage";
				notice =
					tr("已导入 ", "Se importaron ") +
					(w.people ? w.people.length + tr(" 人", " personas") : w.rows.length + " BU");
				break;
			case "preview":
				return makePreview();
			case "edit":
				state.page = state.section;
				preview = null;
				break;
			case "send":
				return submitPreview();
			case "add":
				if (d.hours) {
					d.hours.push([0, 0]);
					d.lines.push([14, d.lines.at(-1)[1], "", 0]);
					break;
				}
				d.lines.push([
					d.defaultFee !== "" ? Number(d.defaultFee) : "",
					d.lines.at(-1)[1],
					"",
					0,
				]);
				for (const row of d.matrix) row.cells.push(null);
				break;
			case "remove":
				if (d.lines.length > 1) {
					d.lines.splice(Number(arg), 1);
					d.hours?.splice(Number(arg), 1);
					for (const row of d.matrix || []) row.cells.splice(Number(arg), 1);
					if (d.freight) {
						d.freight.lines.splice(Number(arg), 1);
						d.freight.checked = false;
					}
				}
				break;
			case "receipt":
			case "wage-proof":
			case "bill":
			case "attach": {
				const target = state.page === "detail" ? findDoc() : null;
				const excel =
					k === "wage-proof" || (k === "attach" && (d.matrix || d.type === "wage"));
				return new frappe.ui.FileUploader({
					make_attachments_public: false,
					allow_toggle_private: false,
					allow_multiple: false,
					restrictions: {
						allowed_file_types: [
							".pdf",
							".jpg",
							".jpeg",
							".png",
							...(excel ? [".xlsx", ".xls"] : []),
						],
						max_file_size: 5 * 1024 * 1024,
					},
					on_success: (file) => {
						if (!file.is_private)
							return fail(tr("请使用私密文件", "Usa un archivo privado"));
						if (k === "wage-proof")
							return run(async () => {
								const result = await call("decide", {
									name: target.id,
									version: target.version,
									action: "wage_proof",
									data: { view: section, file: file.name },
								});
								target.version = result.version;
								target.file = file.file_name;
								render();
							});
						if (k === "receipt") {
							target.receipt = { id: file.name, file: file.file_name };
							return render();
						}
						if (k === "bill") {
							if (target)
								return run(async () => {
									const result = await call("decide", {
										name: target.id,
										version: target.version,
										action: "invoice",
										data: { view: section, file: file.name },
									});
									target.version = result.version;
									if (target.restricted) target.attached = true;
									else
										(target.invoices ??= []).push({
											file: file.file_name,
											stage: target.flow,
										});
									notice = tr("发票已上传", "Factura adjunta");
									render();
								});
							(d.attachments ??= []).push({ file: file.file_name, id: file.name });
							return render();
						}
						d.file = file.file_name;
						d.proof = file.name;
						render();
					},
				});
			}
			case "detach":
				d.file = "";
				d.proof = "";
				if (d.freight) delete d.freight.support;
				break;
			case "open":
				return openDoc(arg, state.section);

			case "list":
				return nav(state.section);
			default:
				return decide(k, arg);
		}
		render();
	}
	root.addEventListener("keydown", (e) => {
		if (e.key === "Enter" && e.target.dataset.k === "lookup" && !e.isComposing)
			run(() => click("lookup"));
	});
	root.addEventListener("click", (e) => {
		const b = e.target.closest("button[data-a]");
		if (!b || b.disabled) return;
		run(() => click(b.dataset.a));
	});
	function recheck(d) {
		if (!d?.freight?.checked) return;
		d.freight.checked = false;
		const check = root.querySelector("[data-verified]");
		if (check) check.checked = false;
	}
	root.addEventListener("paste", (e) => {
		const data = e.target.dataset,
			text = e.clipboardData?.getData("text/plain");
		if (!text || !/[\t\n\r]/.test(text)) return;
		if (
			data.person !== undefined ||
			data.personSum !== undefined ||
			data.personPart !== undefined ||
			data.wsum !== undefined
		) {
			e.preventDefault();
			paste = text;
			imported = wageFile = null;
			state.page = "paste";
			render();
			return verifyPaste();
		}
		if (data.cell === undefined) return;
		e.preventDefault();
		const d = state[state.section],
			[row, col] = data.cell.split(":").map(Number);
		const block = text
			.replace(/\r?\n$/, "")
			.split(/\r?\n/)
			.map((s) => s.split("\t").map(zeroOrCents));
		if (
			row + block.length > d.matrix.length ||
			block.some((r) => r.some(Number.isNaN) || col + r.length > d.lines.length)
		)
			return fail(
				tr(
					"请核对金额区域，带 BU 编码请用「从 Excel 粘贴」",
					"Revisa el rango. Con códigos de unidad usa Pegar desde Excel."
				)
			);
		block.forEach((r, i) => d.matrix[row + i].cells.splice(col, r.length, ...r));
		render();
	});
	root.addEventListener("input", (e) => {
		const el = e.target,
			{ l, k } = el.dataset,
			d = state.section === "wage" ? state.w : state[state.section];
		if (el.tagName === "SELECT" || el.type === "checkbox") return;
		if (k === "statement-paste") {
			picker.statement.paste = el.value;
			picker.statement.workbook = "";
			root.querySelector('[data-a="statement-preview"]').disabled = !el.value.trim();
			return;
		}
		if (el.dataset.allocation !== undefined) {
			[...picker.chosen.values()][Number(el.dataset.allocation)].allocated = el.value;
			const { groups, ready } = allocation();
			root.querySelector("[data-allocation-summary]").innerHTML = allocationSummary(groups);
			root.querySelector('[data-a="use-pick"]').disabled = !ready;
			return;
		}
		if (k === "charge-search") {
			picker.search = el.value;
			root.querySelector("[data-charges]").innerHTML = freightResults();
			return;
		}
		if (l || k) recheck(d);
		if (k === "billTotal") {
			d.billTotal = el.value;
			root.querySelector("[data-invoice-balance]").innerHTML = invoiceBalance(d);
			return;
		}
		const { person, personPart, personSum, cell } = el.dataset;
		if (cell !== undefined) {
			const [j, i] = cell.split(":").map(Number);
			const value = zeroOrCents(el.value);
			el.setAttribute?.("aria-invalid", String(Number.isNaN(value)));
			d.matrix[j].cells[i] = value;
			return updateMatrix(d);
		}
		if (person !== undefined || personPart !== undefined || personSum !== undefined) {
			const [i, column] = (person ?? personPart ?? personSum).split(":");
			const p = d.people[i];
			if (person !== undefined) p[column] = el.value;
			else if (personPart !== undefined) p.splits[column].sum = cents(el.value);
			else {
				p.sum = cents(el.value);
				if (p.splits.length === 1) {
					p.splits[0].sum = p.sum;
					const linked = root.querySelector(`[data-person-part="${i}:0"]`);
					if (linked) linked.value = p.sum ? (p.sum / 100).toFixed(2) : "";
				}
			}
			const status = root.querySelector(`[data-owed="${i}"]`);
			if (status) status.innerHTML = personBalance(p);
			root.querySelector("[data-wage-summary]").innerHTML = peopleSummary(d);
			root.querySelector(".bar").outerHTML = wageFooter();
			return;
		}
		if (el.dataset.wcount !== undefined || el.dataset.wsum !== undefined) {
			if (el.dataset.wcount !== undefined)
				d.rows[Number(el.dataset.wcount)].count = el.value ? Number(el.value) : null;
			else d.rows[Number(el.dataset.wsum)].sum = cents(el.value);
			root.querySelector(".bar").outerHTML = wageFooter();
			return;
		}
		if (k === "lookup") {
			search = el.value;
			return;
		}
		if (
			k === "otherSum" ||
			el.dataset.split !== undefined ||
			el.dataset.orderSum !== undefined
		) {
			if (k === "otherSum") d.lines[0][3] = cents(el.value);
			else if (el.dataset.split !== undefined)
				d.splits[Number(el.dataset.split)].sum = cents(el.value);
			else {
				d.orders[Number(el.dataset.orderSum)].sum = cents(el.value);
				syncOrders(d);
				root.querySelector("[data-estimate]").innerHTML = shareSummary({
					...d,
					shares: orderShares(d),
				});
			}
			root.querySelector(".total").textContent = d.cur + " " + money(lineSum(d));
			const label = root.querySelector("[data-balance]");
			if (label) label.textContent = splitHint(d);
			return;
		}
		if (k === "paste") {
			paste = el.value;
			if (imported) {
				imported = null;
				const caret = el.selectionStart;
				render();
				const input = root.querySelector("textarea");
				input.focus();
				input.setSelectionRange(caret, caret);
			}
		} else if (k === "ref") paymentRef = el.value;
		else if (k === "paidOn") paidOn = el.value;
		else if (k === "reason") reason = el.value;
		else if (l) {
			const [i, j] = l.split(":").map(Number);
			if (d.hours && j >= 4) {
				d.hours[i][j - 4] = cents(el.value);
				const [duration, rate] = d.hours[i];
				d.lines[i][3] = Math.round((duration * rate) / 100);
				root.querySelector(`[data-hour-total="${i}"]`).textContent = money(d.lines[i][3]);
			} else d.lines[i][j] = j === 3 ? cents(el.value) : el.value;
			if (d.matrix && j === 3) updateMatrix(d);
			const invoice = root.querySelector("[data-invoice-balance]");
			if (invoice) invoice.innerHTML = invoiceBalance(d);
			const panel = root.querySelector("[data-freight-shares]");
			if (panel) panel.innerHTML = shareSummary({ ...d, shares: freightShares(d) });
			const accounts = root.querySelector("[data-account-summary]");
			if (accounts) accounts.innerHTML = accountSummary(d);
			root.querySelector(".total").textContent = d.cur + " " + money(lineSum(d));
			const balance = root.querySelector("[data-balance]");
			if (balance) balance.textContent = splitHint(d);
		} else if (k) {
			if (k === "payee" && d.from_history && d.payee !== el.value) {
				for (const name of ["receive", "receive_bank"]) {
					d[name] = "";
					const field = root.querySelector(`[data-k="${name}"]`);
					if (field) field.value = "";
				}
				delete d.from_history;
			}
			d[k] = el.value;
			if (k === "payee" && d.freight)
				root.querySelector(".bar .tiny").textContent = el.value
					? tr("付给 ", "Pago a ") + el.value
					: tr("申请合计", "Total solicitado");
			else if (k === "payee" && d.type !== "claim")
				root.querySelector(".bar .tiny").textContent =
					(d.type === "pay"
						? tr("付给收款方", "Pago al beneficiario")
						: tr("退还员工垫付款", "Reembolso al empleado")) +
					" · " +
					el.value;
			if (k === "date" && state.page === "wage")
				root.querySelector('[data-a="preview"]').disabled =
					!d.date || !(d.people || selectedWages()).length;
		}
	});
	function change(el) {
		if (el.dataset.addBu) return syncUnitPicker();
		if (el.dataset.replacement !== undefined) {
			const file = el.files?.[0];
			if (!file) return;
			const doc = findDoc();
			doc.replacement = null;
			if (
				!/\.(jpe?g|png|pdf)$/i.test(file.name) ||
				!file.size ||
				file.size > 5 * 1024 * 1024
			) {
				render();
				return fail(
					tr(
						"请选择 5 MB 以内的 JPG、PNG 或 PDF。",
						"Elige un JPG, PNG o PDF de hasta 5 MB."
					)
				);
			}
			doc.replacement = file;
			return render();
		}
		const { check, l, k } = el.dataset,
			v = el.value,
			w = state.w,
			d = state.section === "wage" ? w : state[state.section];
		const previousPayer = d?.payer,
			previousCurrency = d?.cur;
		if (d?.category === "settlement" && state.page === "pay") return changeDue(d, el);
		if (el.dataset.wageFile !== undefined) {
			if (el.files?.length) return run(() => importSheet(el.files[0]));
			return;
		}
		if (k === "wage-sheet") {
			if (v) return run(() => importSheet(null, v));
			wageFile.sheet = paste = "";
			imported = null;
			return render();
		}
		if (el.dataset.personBu !== undefined) {
			const [i, j] = el.dataset.personBu.split(":");
			w.people[i].splits[j].bu = v;
			render();
			return root
				.querySelector(`[data-person-bu="${i}:${j}"]`)
				?.focus?.({ preventScroll: true });
		}
		if (el.dataset.matrixBu !== undefined) {
			d.matrix[el.dataset.matrixBu].bu = v;
			render();
			return root
				.querySelector(`[data-matrix-bu="${el.dataset.matrixBu}"]`)
				?.focus?.({ preventScroll: true });
		}
		if (el.dataset.statementFile !== undefined) {
			if (el.files?.length) return run(() => matchStatement(el.files[0]));
			return;
		}
		if (el.dataset.statementRow !== undefined) {
			const s = picker.statement;
			s.result.rows.find((r) => r.row === Number(el.dataset.statementRow)).selected =
				el.checked;
			root.querySelector("[data-statement-use]").innerHTML = statementUse(s);
			return;
		}
		if (k?.startsWith("statement-")) {
			if (k === "statement-paste") return;
			const s = picker.statement;
			s[k.slice(10)] = v;
			if (s.result || s.workbook) return run(() => matchStatement());
			return;
		}
		if (k === "shipment") {
			picker.search = "";
			return run(() => chooseFreight(d, v));
		}
		if (el.dataset.charge !== undefined) {
			const row = picker.rows[Number(el.dataset.charge)];
			if (el.checked) {
				const chosen = [...picker.chosen.values()];
				const problem = window.DLPOperations.freightProblem([...chosen, row], tr);
				if (problem) {
					el.checked = false;
					return fail(problem);
				}
				picker.chosen.set(freightID(row), { ...row });
			} else picker.chosen.delete(freightID(row));
			const ok = root.querySelector('[data-a="use-pick"]');
			ok.textContent = pickLabel();
			ok.disabled = !pickReady();
			root.querySelector("[data-chosen]").innerHTML = chosenCharges();
			const alert = root.querySelector("[role=alert]");
			if (alert) alert.textContent = "";
			return;
		}
		if (el.tagName === "SELECT") recheck(d);
		if (el.dataset.fee !== undefined) {
			const i = Number(el.dataset.fee);
			if (d.lines[i][2] === d.freight.lines[i].label) d.lines[i][2] = "";
			d.freight.lines[i] = { key: v, label: config.freight_types[v] };
			return;
		}
		if (el.dataset.wbu !== undefined) {
			const row = w.rows[Number(el.dataset.wbu)];
			row.bu = v;
			row.skip = false;
			return render();
		}
		if (el.dataset.wsum !== undefined || el.dataset.wcount !== undefined) return;
		if (el.dataset.share) {
			d.shared = el.checked;
			if (d.shared && !d.splits.length) d.splits.push({ bu: "", sum: lineSum(d) });
			return render();
		}
		if (el.dataset.unit !== undefined) {
			d.splits[Number(el.dataset.unit)].bu = v;
			return;
		}
		if (el.dataset.order !== undefined) {
			const item = d.shown[Number(el.dataset.order)];
			if (el.checked) selectOrder(d, item);
			else d.orders = d.orders.filter((o) => o.name !== item.name);
			syncOrders(d);
			return render();
		}
		if (el.dataset.owner !== undefined) {
			d.orders[Number(el.dataset.owner)].unit = v;
			return render();
		}
		if (el.dataset.orderSum !== undefined) return;
		if (el.dataset.support !== undefined && d.freight?.historical) {
			const choice = d.freight.files?.find(([id]) => id === v);
			if (choice) {
				d.file = choice[1];
				d.freight.support = choice[0];
			}
			return render();
		}
		if (el.dataset.verified) {
			d.freight.checked = el.checked;
			return;
		}
		if (k === "chosen") {
			chosen = v;
			return run(load);
		}
		if (k === "payBank") {
			payBank = v;
			return;
		}
		if (check) {
			for (const [index, row] of w.rows.entries())
				if ((check === "all" || Number(check) === index) && !issued(row.bu))
					row.skip = !el.checked;
		} else if (el.tagName !== "SELECT") return;
		else if (l) {
			const [i] = l.split(":");
			d.lines[i][0] = v === "" ? "" : Number(v);
			if (d.matrix && d.defaultFee !== "" && d.defaultFee !== v) d.defaultFee = "";
		} else if (k === "period") return cycle(Number(v));
		else if (d.matrix && k === "defaultFee") {
			if (v !== "")
				for (const line of d.lines) {
					if (line[0] === "" || String(line[0]) === d.defaultFee || d.lines.length === 1)
						line[0] = Number(v);
				}
			d.defaultFee = v;
		} else if (k === "bu") {
			if (v !== d.bu) {
				d.bank = "";
				if (d.freight) for (const row of d.freight.lines) delete row.account;
			}
			if (d.hours) d.entity = units[v]?.[0] || "";
			if (d.matrix) {
				if (
					d.matrix.length === 1 &&
					d.matrix[0].bu === d.bu &&
					d.matrix[0].cells.every((c) => c == null)
				)
					d.matrix[0].bu = v;
				d.entity = units[v]?.[0] || "";
				if (d.entity && currency(d.entity) !== currency(d.payer)) {
					d.payer = d.entity;
					d.cur = currency(d.payer);
				}
				if (d.entity) {
					const first = payerChoices({ ...d, bu: v }, coOpts(""))[0];
					const active = unitAccounts(banks(d.payer, d.cur), v)[0];
					if (first && first[2] < 2 && first[2] < (active?.rank ?? 5))
						d.payer = first[0];
					if (!unitAccounts(banks(d.payer, d.cur), v).length && d.cur !== "USD")
						d.cur = currency(d.payer);
				}
			}
			d.bu = v;
			if (d.payer === "HK001" && !ordinaryPayers(d).some(([co]) => co === d.payer)) {
				d.payer = units[v]?.[0] || "";
				d.cur = currency(d.payer);
			}
		} else if (d.hours && (k === "payer" || k === "cur")) {
			d[k] = v;
			if (k === "payer" && v) d.cur = currency(v);
			d.bank = d.requested_account = "";
		} else if ((d.matrix || ordinary(d)) && k === "payer") {
			d.payer = v;
			if (!unitAccounts(banks(v, d.cur), d.bu).length) d.cur = currency(v);
			d.bank = "";
		} else if (k?.startsWith("group-bank-")) {
			const method = methodGroups(d)[Number(k.slice(11))];
			for (const row of d.freight.lines)
				if ((row.statement_method || "") === method) row.account = v;
		} else if (k?.startsWith("line-bank-")) d.freight.lines[Number(k.slice(10))].account = v;
		else if (d.freight && k === "entity") d.entity = v;
		else if (d.freight && k === "payer") {
			d.payer = v;
			d.bank = "";
			for (const row of d.freight.lines) delete row.account;
			if (
				(d.freight.mode === "direct" || !d.freight.currency) &&
				v &&
				!paymentCompanies(d.cur).some(([co]) => co === v)
			)
				d.cur = currency(v);
		} else if (k === "entity") {
			d.entity = v;
			d.region = v.slice(0, 2);
			d.payer = v;
			d.cur = currency(v);
			d.bank = "";
		} else if (k === "bank") {
			d.bank = v;
			if (v && ordinary(d))
				d.cur = config.banks.find((b) => b.key === v && b.co === d.payer)?.cur || d.cur;
			if (v && d.hours) d.requested_account = "";
		} else if (k === "invoice") d.invoice = v === "1";
		else if (k === "nature" && d.type === "wage") {
			d.nature = v;
			if (salary(d)) d.attachments = [];
		} else {
			d[k] = v;
			d.bank = "";
		}
		if (d?.matrix && (previousPayer !== d.payer || previousCurrency !== d.cur)) {
			recent = null;
			if (d.from_history) {
				d.receive = d.receive_bank = "";
				delete d.from_history;
			}
		}
		render();
	}
	root.addEventListener("change", (e) => {
		notice = "";
		change(e.target);
	});
	function refresh() {
		if (
			config &&
			state.page !== section &&
			!frappe.route_options?.freight_operation &&
			!frappe.route_options?.payment_category
		) {
			if (
				!preview?.settlements &&
				!findDoc()?.settlements &&
				!(state.page === "detail" && findDoc()?.freight)
			)
				return;
			if (state.page === "detail") {
				root.innerHTML = "";
				return run(load);
			}
		}
		return run(load);
	}
	root.innerHTML = '<div class="loading">' + tr("正在加载…", "Cargando…") + "</div>";
	refresh();
	return { refresh };
};

window.DLPOperations.freightProblem = (rows, tr) => {
	if (!rows.length || rows.some((r) => r.blocked))
		return tr("请选择可申请的费用。", "Elige gastos disponibles.");
	if (new Set(rows.map((r) => r.name)).size > 1 && rows.some((r) => !r.company?.trim()))
		return tr(
			"请核实每票的收货公司后再合并。",
			"Verifica la empresa receptora de cada guía antes de agrupar."
		);
	if (rows.length > 100 || new Set(rows.map((r) => r.currency).filter(Boolean)).size > 1)
		return tr(
			"请按币种分开申请，每次最多 100 项。",
			"Separa por moneda, con hasta 100 conceptos."
		);
};
window.DLPOperations.support = (rows, history) => {
	const names = new Set(rows.map((r) => r.name));
	return (history || [])
		.filter((h) => names.has("batch:" + h.name))
		.flatMap((h) =>
			(h.support || []).map((f) => [
				f.id,
				(h.waybill_no || h.container_no || h.sea_bill_no || h.batch_no) + " · " + f.label,
			])
		);
};
