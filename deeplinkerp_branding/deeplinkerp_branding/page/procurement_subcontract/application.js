/* application */
const blankLine = () => ({ odt: "", step: "", work: "", qty: "", rate: "", allocations: [] });
const opt = (key, label, value) =>
	`<option value="${esc(key)}"${key === value ? " selected" : ""}>${esc(label)}</option>`;
const amount = (r) => flt(Number(r.qty || 0) * Number(r.rate || 0), 2);
const amountSum = (rows) => rows.reduce((s, r) => s + amount(r), 0);
const job = (d, r) => d.catalog.orders.find((o) => o.odt === r.odt && !o.issue);
const family = (o) =>
	(o.odt
		.trim()
		.toUpperCase()
		.match(/^[A-Z]+/)?.[0] || o.odt) +
	":" +
	o.product;
function allowedOrders(d, current) {
	const anchor = d.form.lines.find((r) => r !== current && r.odt);
	const first = anchor && job(d, anchor);
	return d.catalog.orders.filter((o) => !o.issue && (!first || family(o) === family(first)));
}
const operation = (o, r) => o?.steps.find((s) => s.step === r.step);
function newApplication() {
	return {
		lines: [blankLine()],
		stock: false,
		id: crypto.randomUUID(),
		contact: { phone: "", files: [] },
		fields: {
			production: "production",
			expense: "service",
			category: "outsourcing",
			region: "MX",
			currency: "MXN",
			requested: frappe.datetime.get_today(),
			pds: "piece",
			piece_type: "",
			beneficiary: "",
		},
	};
}
function mqField(data, key, kind = "text", choices = optionsByField[key]) {
	const value = data[key] ?? "",
		label = captions[key],
		optional = key === "budget" || key === "used";
	const attrs = `class="form-control input-sm" aria-label="${label}" name="${key}" ${
		optional ? "" : "required"
	}`;
	let control;
	const prompt =
		key === "beneficiary"
			? t("按 ODT 带出", "Según la ODT")
			: key === "piece_type"
			? t("按工序带出", "Según proceso")
			: t("请选择", "Elegir");
	if (choices)
		control = `<select ${attrs}>${opt("", prompt, value)}${Object.entries(choices)
			.map(([id, text]) => opt(id, text, value))
			.join("")}</select>`;
	else if (kind === "textarea")
		control = `<textarea ${attrs} maxlength="2000" rows="2">${esc(value)}</textarea>`;
	else
		control = `<input ${attrs} type="${kind}" value="${esc(value)}" ${
			kind === "number"
				? 'min="0" step="0.01"'
				: kind === "date"
				? ""
				: `maxlength="${key === "phone" ? 60 : 300}"`
		}>`;
	return `<label class="mq-${key}"><span>${label}${
		optional ? "" : '<i aria-hidden="true">*</i>'
	}</span>${control}</label>`;
}
function header(f) {
	return `<div class="mq-top mq-fields" data-header>
			<h3>${titleNew}</h3>
			<div class="mq-path"><span title="${captions.expense}">${optionsByField.expense[f.expense]}</span>
				${frappe.utils.icon("chevron-right", "xs")}<span title="${captions.category}">${
		optionsByField.category[f.category]
	}</span></div>
			<span class="mq-user">${captions.applicant} <b>${esc(frappe.session.user)}</b></span>
			${mqField(f, "requested", "date")}</div>`;
}
function lineControls(form, withoutOrder = false) {
	const f = form.fields;
	const rates = Object.entries(optionsByField.pds)
		.map(
			([key, label]) =>
				`<label><input type="radio" name="pds" value="${key}" ${
					f.pds === key ? "checked" : ""
				}>${label}</label>`
		)
		.join("");
	const mode = (action, label, active) =>
		`<button data-do="mq-${action}" type="button" aria-pressed="${active}">${label}</button>`;
	return `<div class="mq-line-head mq-fields" data-header>
			<h4>${frappe.utils.icon("layers", "md")}${t("加工明细", "Partidas")}</h4>
			<div class="mq-switch" role="radiogroup" aria-label="${captions.pds}"><span>${
		captions.pds
	}</span>${rates}</div>
			${
				f.pds === "piece"
					? mqField(f, "piece_type") +
					  `<div class="mq-modes" role="group" aria-label="${t(
							"发料方式",
							"Envío de material"
					  )}">
					${mode("fee", t("仅报加工费", "Solo servicio"), !form.stock)}
					${mode("stock", t("需发料", "Con envío"), form.stock)}</div>`
					: `<div class="mq-modes mq-odt" role="group" aria-label="ODT">
					${mode("edit", t("关联 ODT", "Con ODT"), !withoutOrder)}
					${mode("hourly", t("无 ODT", "Sin ODT"), withoutOrder)}</div>`
			}
		</div>`;
}
function changeRate(d, value) {
	const f = d.form;
	if (value !== f.fields.pds) {
		f.stock = false;
		f.fields.piece_type = "";
		for (const line of f.lines) Object.assign(line, { qty: "", rate: "", allocations: [] });
	}
	f.fields.pds = value;
	if (value === "piece") suggestPiece(d);
	if (d.tab === "hourly") return d.action("mq-edit");
	openSheet(d);
	d.root.querySelector("[name=pds]:checked").focus();
}
function termsFields(d) {
	const f = d.form.fields;
	const companies = Object.fromEntries(d.catalog.beneficiaries.map((c) => [c, c]));
	return `<section class="mq-section"><h4>${frappe.utils.icon("truck", "md")}${t(
		"执行与交付",
		"Entrega"
	)}</h4>
			<div class="mq-fields mq-grid" data-header>
				${mqField(f, "beneficiary", "text", companies)}${mqField(f, "region")}${mqField(f, "production")}
				${mqField(f, "available")}${mqField(f, "delivery", "date")}</div></section>
			<section class="mq-section"><h4>${frappe.utils.icon("credit-card", "md")}${t(
		"付款与说明",
		"Pago"
	)}</h4>
			<div class="mq-fields mq-grid" data-header>
				${mqField(f, "payment")}${mqField(f, "pay_date", "date")}${mqField(f, "currency")}
				${mqField(f, "budget", "number")}${mqField(f, "used", "number")}
				${mqField(f, "requirements", "textarea")}</div></section>`;
}
const responsible = (d) =>
	d.catalog.payees?.[job(d, d.form.lines.find((r) => r.odt) || {})?.product];
const ownerNotice = t(
	"请由已绑定的产品负责人本人提交。",
	"Debe enviar la solicitud el responsable registrado."
);
function vendorFields(d) {
	const contact = d.form.contact;
	const files = contact.files
		.map(
			(file, j) =>
				`<span class="mq-file">${esc(file.file_name)} ${button(
					"mq-unlink",
					t("移除", "Quitar"),
					j
				)}</span>`
		)
		.join("");
	return `<section class="mq-section mq-vendor" data-vendor="owner">
			<h4>${frappe.utils.icon("user", "md")}${t(
		"产品负责人统一收款",
		"Pago al responsable del producto"
	)}</h4>
			<div class="mq-fields mq-grid">
			<b>${esc(
				responsible(d) ||
					(d.form.lines.some((r) => r.odt)
						? ownerNotice
						: t("按 ODT 带出", "Según la ODT"))
			)}</b>
			${mqField(contact, "phone", "tel")}
			<div class="mq-proofs">${button(
				"mq-upload",
				t("上传关键凭证", "Subir comprobantes")
			)} ${files}</div></div></section>`;
}
async function uploadProof(d) {
	const f = d.form,
		contact = f.contact;
	await frappe.require("file_uploader.bundle.js");
	new frappe.ui.FileUploader({
		allow_multiple: true,
		make_attachments_public: false,
		allow_toggle_private: false,
		allow_toggle_optimize: false,
		disable_file_browser: true,
		allow_web_link: false,
		allow_google_drive: false,
		on_success(file) {
			if (!file.is_private || !file.name || f !== d.form) return;
			if (!contact.files.some((v) => v.name === file.name)) contact.files.push(file);
			const vendors = d.root.querySelector(".mq-contacts");
			if (vendors) vendors.innerHTML = vendorFields(d);
		},
	});
}
function submission(d) {
	const f = d.form;
	return {
		...f.fields,
		phone: f.contact.phone,
		files: f.contact.files.map((file) => file.name),
	};
}
function lineHTML(d, r, i) {
	const o = job(d, r),
		a = d.form.fields,
		hourly = a.pds === "hour";
	const steps = (o?.steps || []).map((s) => opt(s.step, s[lang], r.step)).join("");
	const label = t("按型号分工", "Repartir por modelo");
	const number = (k, label, step) =>
		`<input type="number" name="${k}" min="${step}" step="${step}" placeholder="${
			step === 1 ? "0" : "0.00"
		}" class="form-control input-sm" aria-label="${label}" value="${esc(r[k])}" required>`;
	const action = (key, label, icon) =>
		`<button type="button" data-do="mq-${key}" data-source="${i}" title="${label}" aria-label="${label}">${frappe.utils.icon(
			icon,
			"sm"
		)}</button>`;
	const orders = allowedOrders(d, r)
		.map((s) => opt(s.odt, s.odt, r.odt))
		.join("");
	const count = new Set(r.allocations.map((p) => p.worker)).size;
	return [
		`<select name="odt" aria-label="ODT" class="form-control input-sm" required>${opt(
			"",
			t("选择 ODT", "Elegir ODT"),
			r.odt
		)}${orders}</select>`,
		o
			? tagLine(o[lang], o.sales.join(", "))
			: `<span class="text-muted">${t("自动带出", "Automático")}</span>`,
		`<select name="step" aria-label="${
			columns.operation
		}" class="form-control input-sm" required ${o ? "" : "disabled"}>${opt(
			"",
			t("选工序", "Proceso"),
			r.step
		)}${steps}</select>`,
		`<input name="work" class="form-control input-sm" aria-label="${
			captions.work
		}" placeholder="—" maxlength="240" value="${esc(r.work)}" required>`,
		hourly
			? "—"
			: `<button type="button" class="mq-assign" data-do="mq-distribute" data-source="${i}" ${
					o ? "" : "disabled"
			  } title="${label}">${
					count ? qty(count) + t(" 人 · 修改", " pers. · Editar") : label
			  }</button>`,
		hourly ? number("qty", quantityLabel(a), 0.01) : `<b>${qty(r.qty || 0)}</b>`,
		number("rate", rateLabel(a), 0.01),
		`<span data-amount>${price(amount(r))}</span>`,
		action("duplicate", t("复制行", "Duplicar fila"), "copy") +
			action("remove", t("删除行", "Eliminar fila"), "trash-2"),
	];
}
function context(d, i) {
	d.active = i;
	const row = d.form.lines[i],
		o = job(d, row),
		step = operation(o, row);
	const el = d.root.querySelector(".mq-context");
	const first = d.form.lines.find((l) => l.odt);
	const product = first && job(d, first);
	const hint = product && t("限同产品 ODT：", "Solo ODT de ") + product[lang];
	let text = [hint, o?.company, ...(o?.crm || []), step?.material].filter(Boolean);
	const last = d.comparables?.find(
		(l) =>
			o &&
			step &&
			l.currency === d.form.fields.currency &&
			l.pds === d.form.fields.pds &&
			o.company === l.company &&
			o.product === l.product &&
			responsible(d) === l.payee &&
			step.operation === l.process.operation &&
			step.step === l.step &&
			step.material === l.process.material
	);
	el.innerHTML =
		esc(text.join(" · ")) +
		(last
			? " " +
			  button(
					"mq-price",
					t("沿用上次单价 ", "Usar precio anterior ") + price(last.rate),
					last.rate
			  )
			: "");
}
function reviewSheet(d, total) {
	const f = d.form,
		info = f.fields;
	const lines = f.lines.map((row) => ({
		...job(d, row),
		...row,
		process: operation(job(d, row), row),
	}));
	d.root.innerHTML =
		heading(
			t("核对申请", "Revisar solicitud") +
				" · " +
				(f.stock ? t("需发料", "Con envío") : t("报加工费", "Solo servicio")),
			total
		) +
		summary({ ...info, phone: f.contact.phone, payee: responsible(d) }, frappe.session.user) +
		tagLine(lines[0].company, f.contact.files.map((v) => v.file_name).join(" · ")) +
		details(lines, info) +
		heading(
			t("ERP 采购经理审批", "Aprobación de Compras en ERP"),
			button("mq-edit", t("返回修改", "Editar")) +
				button("mq-send", t("提交审批", "Enviar"), "", true)
		);
}
async function openSheet(d) {
	const f = d.form;
	if (!f) {
		d.tab = "requests";
		return d.show();
	}
	const g = d.generation;
	if (!d.catalog) {
		const [data, previous] = await Promise.all([mq("catalog.choices"), mq("requests.queue")]);
		if (g !== d.generation) return;
		d.catalog = data;
		d.comparables = previous.rows
			.filter((r) => r.status === "Ordered" && r.progress?.docstatus === 1)
			.flatMap((r) =>
				r.lines.map((line) => ({
					...line,
					payee: r.application?.payee,
					currency: r.application?.currency || "MXN",
					pds: r.application?.pds || "piece",
				}))
			);
	}
	const root = d.root,
		a = f.fields;
	const total = () => money(amountSum(f.lines), a.currency);
	if (d.tab === "review") return reviewSheet(d, total());
	const heads = [
		"ODT",
		t("产品 / 销售订单", "Producto / Pedido"),
		t("工序", "Proceso"),
		t("加工物料", "Material"),
		t("型号分工", "Reparto"),
		quantityLabel(a),
		a.pds === "hour" ? t("时薪", "Tarifa/h") : t("加工单价", "P. unitario"),
		t("金额", "Importe"),
		"",
	];
	const lines = table(
		heads,
		f.lines.map((r, i) => lineHTML(d, r, i)),
		[5, 6, 7]
	);
	root.innerHTML = `<div class="mq-form">
			${header(a)}${lineControls(f)}
			<div class="mq-items">${lines}
				<div class="mq-line-foot">
					<button type="button" data-do="mq-add">${frappe.utils.icon("plus", "sm")}${t(
		"添加明细",
		"Agregar fila"
	)}</button>
					<div class="mq-context"></div>
					<span>${t("合计", "Total")}</span><strong data-total>${total()}</strong>
				</div>
			</div>
			<div class="mq-contacts">${vendorFields(d)}</div>${termsFields(d)}
			<div class="mq-actions">${button("mq-pause", t("暂存返回", "Guardar y volver"))}
				${button("mq-review", t("核对申请", "Revisar solicitud"), "", true)}</div>
		</div>`;
	const form = root.querySelector(".mq-form");
	const index = (e) => e.target.closest("tbody tr")?.sectionRowIndex;
	form.onfocusin = (e) => {
		if (index(e) != null) context(d, index(e));
	};
	form.oninput = (e) => {
		const { name, value } = e.target,
			i = index(e),
			r = f.lines[i];
		const vendor = e.target.closest("[data-vendor]")?.dataset.vendor;
		if (vendor) {
			f.contact[name] = value;
			return;
		}
		if (!r) {
			if (name && !e.target.matches("select,[type=radio]")) a[name] = value;
			return;
		}
		if (!["qty", "rate", "work"].includes(name)) return;
		r[name] = value;
		e.target.closest("tr").querySelector("[data-amount]").textContent = price(amount(r));
		form.querySelector("[data-total]").innerHTML = total();
		context(d, i);
	};
	form.onchange = (e) => {
		const { name, value } = e.target,
			i = index(e),
			r = f.lines[i];
		if (e.target.closest("[data-header]") && e.target.matches("select,[type=radio]")) {
			if (name === "pds") return changeRate(d, value);
			if (name === "currency" && value !== a.currency) {
				if (f.stock && value !== "MXN") {
					e.target.value = a.currency;
					return frappe.msgprint(mxnNotice);
				}
				for (const line of f.lines) line.rate = "";
				a.budget = a.used = "";
			}
			if (name === "beneficiary") f.customCompany = Boolean(value);
			if (name === "payment" && value === "cash" && !a.pay_date) a.pay_date = a.requested;
			a[name] = value;
			openSheet(d);
			return;
		}
		if (!r || !["odt", "step"].includes(name)) return;
		r[name] = value;
		const o = job(d, r);
		if (name === "odt") {
			r.step = "";
			r.allocations = [];
			if (!f.customCompany)
				a.beneficiary =
					o?.company || job(d, f.lines.find((l) => l.odt) || {})?.company || "";
		}
		const step = operation(o, r);
		r.work = step ? [step.material || step[lang], o[lang]].filter(Boolean).join(" · ") : "";
		if (a.pds === "piece") suggestPiece(d);
		if (!r.allocations.length) r.qty = "";
		r.rate = "";
		d.active = i;
		openSheet(d);
		const next = name === "odt" ? (o ? "step" : "odt") : a.pds === "piece" ? "rate" : "qty";
		root.querySelectorAll("tbody tr")[i].querySelector(`[name=${next}]`).focus();
	};
	context(d, Math.min(d.active || 0, f.lines.length - 1));
}
function suggestPiece(d) {
	const types = unique(d.form.lines.map((r) => operation(job(d, r), r)?.piece_type));
	if (types.length === 1) d.form.fields.piece_type = types[0];
}
const mxnNotice = t("需发料时请用工厂本币 MXN。", "Para enviar materiales, usa MXN.");
async function sheetAction(d, action, i, tab) {
	const f = d.form;
	if (action === "distribute") return distribute(d, i);
	if (action === "upload") return uploadProof(d);
	if (action === "pause") return tab("requests");
	if (action === "send") {
		const contract = await globalThis.DLPPurchaseContracts?.ask();
		if (contract === null) return;
		const names = await mq(
			"requests.apply",
			{
				...(contract ? { contract } : {}),
				lines: JSON.stringify(f.lines),
				fields: JSON.stringify(submission(d)),
				with_stock: Number(f.stock),
				operation_id: f.id,
			},
			"POST"
		);
		d.form = d.catalog = null;
		frappe.show_alert({
			message: t("已提交 ", "Enviado: ") + names.length,
			indicator: "green",
		});
		return tab("requests");
	}
	if (action === "review") {
		for (const field of d.root.querySelectorAll(".mq-fields [required]"))
			if (!field.reportValidity()) return;
		for (const [j, row] of f.lines.entries()) {
			const tr = d.root.querySelectorAll("tbody tr")[j];
			for (const field of tr.querySelectorAll("input,select")) {
				if (!field.reportValidity()) return;
			}
		}
		if (f.fields.pds === "piece") {
			const j = f.lines.findIndex((row) => !row.allocations.length);
			if (j !== -1) return distribute(d, j);
			if (!validDistribution(d)) return;
		}
		if (!responsible(d)) return frappe.msgprint(ownerNotice);
		const group = f.fields.piece_type;
		if (
			group &&
			f.lines.some((r) => {
				const type = operation(job(d, r), r).piece_type;
				return type && type !== group;
			})
		)
			return frappe.msgprint(
				t("请按计件分类分开申请。", "Separa las solicitudes por tipo de maquila.")
			);
		return tab("review");
	}
	if (action === "price") f.lines[d.active].rate = i.toFixed(2);
	if (action === "stock" && f.fields.currency !== "MXN") return frappe.msgprint(mxnNotice);
	if (action === "stock" || action === "fee") {
		if (f.stock !== (action === "stock") && f.lines.some((l) => l.allocations.length))
			return frappe.confirm(
				t(
					"切换发料方式会清空型号分工，继续吗？",
					"El cambio borra el reparto. ¿Continuar?"
				),
				() => {
					for (const line of f.lines) Object.assign(line, { qty: "", allocations: [] });
					f.stock = action === "stock";
					openSheet(d);
				}
			);
		f.stock = action === "stock";
	}
	if (action === "add") {
		d.active = f.lines.length;
		f.lines.push(blankLine());
	}
	if (action === "duplicate") {
		d.active = i + 1;
		f.lines.splice(i + 1, 0, { ...f.lines[i], qty: "", allocations: [] });
	}
	if (action === "remove") {
		f.lines.splice(i, 1);
		if (!f.lines.length) f.lines.push(blankLine());
	}
	return openSheet(d);
}
