// Native Desk tabs own their drafts. All amounts sent to the server are integer cents.
window.DLPBusinessUnits = function (root, section) {
	"use strict";
	root.classList.add("dlp-bu");
	root.dataset.buCustom = "1";
	const user = frappe.session.user;
	const es = (frappe.boot.lang || frappe.lang || "").startsWith("es");
	const t = (zh, spanish) => (es ? spanish : zh);
	const call = async (method, args = {}) =>
		(
			await frappe.call({
				type: "POST",
				method: "deeplinkerp_branding.services." + method,
				args,
			})
		).message;
	const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
	const money = (n) =>
		(n / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
	const cents = (v) => Math.round(Number(v) * 100);
	const value = (n) => (n ? (n / 100).toFixed(2) : "");
	const button = (action, label, key = "", style = "") =>
		`<button type="button" class="${style}" data-do="${action}" data-key="${esc(key)}">${esc(
			label
		)}</button>`;
	const select = (k, v, list, optional = false) =>
		`<select name="${k}" aria-label="${k}" ${optional ? "" : "required"}>${Object.entries(list)
			.map(
				([id, name]) =>
					`<option value="${esc(id)}" ${id === v ? "selected" : ""}>${esc(
						name
					)}</option>`
			)
			.join("")}</select>`;
	const input = (k, v = "", type = "text", extra = "") =>
		`<input aria-label="${k}" name="${k}" type="${type}" value="${esc(v)}" required ${extra}>`;
	const amount = (k, n) =>
		input(k, value(n), "number", 'min="0.01" max="999999999.99" step="0.01"');
	const label = (name, body) => `<label>${name}${body}</label>`;
	const tag = (text, style = "") => `<span class="bu-tag ${style}">${esc(text)}</span>`;
	const hint = (text) => `<div class="tiny">${esc(text)}</div>`;
	const num = (v) => `<td class="num">${money(v)}</td>`;
	const tr = (cells) => "<tr>" + cells.map((c) => `<td>${c}</td>`).join("") + "</tr>";
	const grid = (heads, body) =>
		`<div class="grid"><table><thead><tr>${heads
			.map(
				(h) => `<th class="${h.startsWith("#") ? "num" : ""}">${h.replace(/^#/, "")}</th>`
			)
			.join("")}</tr></thead><tbody>${
			body ||
			`<tr><td class="bu-empty" colspan="${heads.length}">${t(
				"暂无记录",
				"Sin registros"
			)}</td></tr>`
		}</tbody></table></div>`;
	const kinds = {
		service: t("加工服务", "Servicio"),
		share: t("费用分摊", "Prorrateo"),
		advance: t("代垫款", "Pago por cuenta de otra unidad"),
		goods: t("货物转让", "Transferencia de bienes"),
	};
	const categories = {
		other: t("一般费用", "Otros gastos"),
		water: t("水费", "Agua"),
		power: t("电费", "Electricidad"),
		utilities: t("水电费", "Agua y luz"),
		rent: t("房租", "Renta"),
	};
	const cur = { MXN: "MXN", CNY: "CNY", USD: "USD" };
	const isDirectory = ["units", "entities"].includes(section);
	const isTrade = section === "trade";
	const isAllocation = section === "allocation";
	const isBook = section === "books";
	const choose = t("请选择", "Selecciona");
	const save = t("保存", "Guardar");
	const cancel = t("取消", "Cancelar");
	const proof = t("凭证", "Comprobante");
	const sumLabel = t("金额", "Importe");
	const company = t("子公司", "Empresa");
	const note = t("事项说明", "Concepto");
	const total = t("总金额", "Total");
	const ref = t("原单号", "Referencia");
	let cfg,
		ledger,
		docs = [],
		page = 0,
		currency = "MXN",
		balances = {},
		busy = false,
		editing = null,
		active = "",
		filter = "";
	const co = (c) => cfg.labels[cfg.companies[c]] || c;
	const bu = (k) => (cfg.units[k] ? k + " · " + cfg.units[k].label : k);
	const unitOption = (k) => cfg.unit_labels?.[k] || bu(k);
	const unitOptions = (only = "") =>
		Object.fromEntries([
			["", choose],
			...Object.entries(cfg.units)
				.filter(([, u]) => !only || u.co === only)
				.map(([k]) => [k, unitOption(k)]),
		]);
	const parties = () =>
		Object.fromEntries([["", choose], ...cfg.authorized.map((c) => [c, co(c)])]);
	const pick = () =>
		select(
			"filter",
			filter,
			{
				"": t("全部子公司", "Todas las empresas"),
				...Object.fromEntries(Object.keys(cfg.companies).map((c) => [c, co(c)])),
			},
			true
		);
	const bar = (heading, actions) =>
		`<div class="pair"><h2>${heading}</h2><div class="actions">${actions}</div></div>`;
	if (section === "bu-stock") {
		let stock;
		const refresh = () =>
			run(async () => {
				if (!stock) {
					await frappe.require("/assets/deeplinkerp_branding/js/bu_stock.js");
					stock = window.DLPBuStock({
						root,
						user,
						t,
						call,
						esc,
						button,
						select,
						grid,
						tag,
						hint,
						bar,
						run,
						money,
						cur,
					});
				}
				await stock.refresh();
			});
		refresh();
		return { refresh };
	}
	const action = t("操作", "Acción");
	const agencyTitle = t("代采服务配置", "Configuración de compras por encargo");
	const agencyLabel = t("集团代采", "Compra por encargo");
	const feeLabel = t("服务费", "Comisión");
	function configureAgency() {
		let dialog;
		const opts = Object.entries(cfg.units)
			.filter(([k]) => k.startsWith("BUMX"))
			.map(([k]) => ({ value: k, label: esc(unitOption(k)) }));
		const update = () => {
			if (!dialog) return;
			const rule = cfg.agency[dialog.get_value("unit")];
			dialog.set_values({
				rate: rule ? rule.rate / 100 : "",
				signer: rule?.signer || "",
				starts: rule?.starts || frappe.datetime.get_today(),
				enabled: rule ? Number(rule.enabled) : 1,
			});
		};
		dialog = new frappe.ui.Dialog({
			title: agencyTitle,
			fields: [
				...(cfg.center_ready === false
					? [
							{
								fieldtype: "HTML",
								options:
									'<div class="alert alert-warning">' +
									t(
										"墨西哥收货前，请在供应商档案中确认有且仅有一个启用的内部供应商代表广州凌翔电子产品有限公司。",
										"Antes de recibir en México, verifica que haya un único proveedor interno activo que represente a Guangzhou Lingxiang (GZLX)."
									) +
									' <a href="/desk/supplier">' +
									t("查看供应商", "Ver proveedores") +
									"</a></div>",
							},
					  ]
					: []),
				{
					fieldname: "unit",
					fieldtype: "Select",
					options: [{ value: "", label: choose }, ...opts],
					label: t("需求 BU", "Unidad solicitante"),
					reqd: 1,
					onchange: update,
				},
				{
					fieldname: "rate",
					fieldtype: "Float",
					precision: 2,
					label: t("服务费率 (%)", "Comisión (%)"),
					description: t(
						"按折后未税货款计算，不含物流和关税",
						"Sobre el importe neto sin impuestos, flete ni aranceles"
					),
				},
				{
					fieldname: "signer",
					fieldtype: "Link",
					options: "User",
					label: t("报价确认人", "Responsable de confirmar"),
					get_query: () => ({ filters: { enabled: 1, user_type: "System User" } }),
				},
				{ fieldname: "starts", fieldtype: "Date", label: t("生效日期", "Vigente desde") },
				{
					fieldname: "enabled",
					fieldtype: "Check",
					label: t("启用", "Activa"),
					default: 1,
				},
			],
			primary_action_label: save,
			primary_action: async (v) => {
				cfg = await call("bu_directory.set_agency", {
					unit: v.unit,
					rate: String(v.rate || 0),
					signer: v.signer || "",
					enabled: Number(v.enabled || 0),
					starts: v.starts || "",
					version: cfg.version,
				});
				dialog.hide();
				render();
				frappe.show_alert(t("配置已保存", "Configuración guardada"));
			},
		});
		dialog.show();
	}
	const assignWarehouses = t("分配仓库", "Asignar almacenes");
	function configureWarehouses(unit) {
		const choices = Object.entries(cfg.warehouse_options);
		const current = cfg.units[unit].warehouses;
		const kinds = {
			material: t("物料", "Materiales"),
			semi_finished: t("半成品", "Semielaborados"),
			finished_goods: t("成品", "Productos terminados"),
			mold: t("模具", "Moldes"),
		};
		const fields = [
			{
				fieldtype: "HTML",
				options: hint(
					t(
						"只影响库存明细筛选，不转移库存、不授予权限。",
						"Solo filtra las existencias. No mueve inventario ni concede permisos."
					)
				),
			},
		];
		let group;
		choices.forEach(([name, { company, category }], i) => {
			if (group !== company) {
				fields.push({
					fieldtype: "Section Break",
					label: esc(cfg.labels[company] || company),
				});
				group = company;
			}
			fields.push({
				fieldtype: "Check",
				fieldname: "wh_" + i,
				label: esc(name),
				default: Number(Boolean(current[name])),
			});
			if (!category)
				fields.push({
					fieldtype: "Select",
					fieldname: "kind_" + i,
					label: t("明细分类", "Tipo de inventario"),
					depends_on: "eval:doc.wh_" + i,
					mandatory_depends_on: "eval:doc.wh_" + i,
					options: [
						{ value: "", label: choose },
						...Object.entries(kinds).map(([value, label]) => ({ value, label })),
					],
					default: current[name] || "",
				});
		});
		const version = cfg.version;
		const dialog = new frappe.ui.Dialog({
			title: assignWarehouses + " · " + unit,
			fields,
			primary_action_label: save,
			primary_action: async (v) => {
				const warehouses = {};
				choices.forEach(([name, { category }], i) => {
					if (Number(v["wh_" + i])) {
						const kind = category || v["kind_" + i];
						if (!kind)
							frappe.throw(
								t("请先选择明细分类", "Selecciona el tipo de inventario")
							);
						warehouses[name] = kind;
					} else if (current[name]) warehouses[name] = "";
				});
				cfg = await call("bu_directory.set_stock_warehouses", {
					unit,
					warehouses: JSON.stringify(warehouses),
					version,
				});
				dialog.hide();
				render();
				frappe.show_alert(t("仓库配置已保存", "Almacenes asignados"));
			},
		});
		dialog.show();
	}
	function directory() {
		const units = section === "units";
		const canViewAccounts = (key) => frappe.boot.group_finance?.account_units?.includes(key);
		const rows = Object.entries(units ? cfg.units : cfg.companies).filter(
			([k, v]) => units || !filter || k === filter
		);
		const heads = units
			? [
					t("编码", "Código"),
					t("业务单元", "Unidad de negocio"),
					t("负责人", "Responsable"),
					action,
			  ]
			: [
					t("公司编码", "Código"),
					t("显示简称", "Nombre corto"),
					t("ERP 公司档案", "Razón social en ERP"),
					t("发货仓对照", "Referencia de salida"),
					t("仓库", "Almacenes"),
					action,
			  ];
		return (
			bar(
				esc(frappe.boot.operations_pages["operations-" + section].title) +
					" · " +
					rows.length,
				units ? "" : pick()
			) +
			grid(
				heads,
				rows
					.map(([k, v]) => {
						if (units)
							return tr([
								esc(k),
								`<b>${
									canViewAccounts(k)
										? button("unit-accounts", v.label, k, "link")
										: esc(v.label)
								}</b>`,
								esc(v.owner || "—"),
								(canViewAccounts(k)
									? button(
											"unit-accounts",
											t("查看账户", "Ver cuentas"),
											k,
											"link"
									  )
									: "") +
									(cfg.warehouse_options
										? button(
												"assign-warehouses",
												assignWarehouses +
													" (" +
													Object.keys(v.warehouses).length +
													")",
												k,
												"link"
										  )
										: "") +
									(k === "BUCN007" && cfg.edit
										? button("configure-agency", agencyTitle, "", "link")
										: ""),
							]);
						const ref = cfg.shipping?.[k];
						const dispatch = ref?.code
							? `<b>${esc(ref.code)}</b> · ${esc(ref.name)}${hint(ref.use)}`
							: esc(ref?.use || "—");
						const warehouseLink = button(
							"warehouses",
							t("查看仓库", "Ver almacenes"),
							k,
							"link"
						);
						return tr([
							esc(k),
							active === k
								? input("alias", co(k), "text", `maxlength="${cfg.label_limit}"`)
								: `<b>${esc(co(k))}</b>`,
							esc(v),
							dispatch,
							warehouseLink,
							!cfg.edit
								? "—"
								: active === k
								? button("rename", save, k, "primary") + button("toggle", cancel)
								: button("toggle", t("修改简称", "Editar"), k, "link"),
						]);
					})
					.join("")
			) +
			hint(
				units
					? t(
							"业务单元用于管理核算。签约公司与付款公司按业务选择。",
							"La unidad identifica la gestión interna. Elige la contratante y la pagadora en cada operación."
					  )
					: t(
							"简称不改变会计缩写。发货仓对照仅供查阅，不影响实际库存。",
							"El nombre corto no cambia la abreviatura contable. La referencia de salida no modifica las existencias."
					  )
			)
		);
	}

	const upload = (files, key) => `<div class="bu-files">${button("attach", "+ " + proof, key)}
		${files.map((f, j) => button("detach", f.name + " ×", key + ":" + j, "link")).join("")}</div>`;
	function fileLinks(d, row) {
		return `<div class="bu-files">${(row.files || [])
			.map((f) => button("download", f.name, f.id, "link"))
			.join("")}
			${(row.proofs || [])
				.map((n) =>
					isBook
						? button("proof", d.oa.proofs[n].name, n, "link")
						: hint(t("原单附件：", "Anexo: ") + d.oa.proofs[n].name)
				)
				.join("")}</div>`;
	}
	function attach(target) {
		new frappe.ui.FileUploader({
			make_attachments_public: false,
			allow_toggle_private: false,
			allow_multiple: false,
			restrictions: {
				allowed_file_types: [".pdf", ".jpg", ".jpeg", ".png"],
				max_file_size: 5 * 1024 * 1024,
			},
			on_success(file) {
				if (!file.is_private)
					return frappe.msgprint(t("请上传私密文件", "Usa archivos privados"));
				if (!target.files.some((f) => f.id === file.name))
					target.files.push({ id: file.name, name: file.file_name });
				render();
			},
		});
	}
	function fileURL(f, type = "application/octet-stream") {
		return URL.createObjectURL(
			new Blob([Uint8Array.from(atob(f.content), (c) => c.charCodeAt(0))], { type })
		);
	}
	async function download(id) {
		const f = await call("business_units.attachment", { name: active, file_id: id });
		const a = document.createElement("a");
		a.href = fileURL(f);
		a.download = f.name;
		a.click();
		setTimeout(() => URL.revokeObjectURL(a.href), 10000);
	}
	const row = () => ({ kind: "other", note: "", unit: "", files: [], proofs: [], amount: 0 });
	const draft = () => ({
		type: section,
		by_unit: true,
		payer: "",
		a: "",
		b: "",
		note: "",
		date: frappe.datetime.get_today(),
		cur: "MXN",
		kind: "service",
		ref: "",
		files: [],
		q: 1,
		p: 0,
		total: 0,
		payment: "",
		rows: [row()],
	});
	const totalOf = (entries) => entries.reduce((sum, r) => sum + r.amount, 0);

	function splitTable(d) {
		const lines = d.rows
			.map((r, i) => {
				const original = d.oa?.rows[r.idx];

				const options = unitOptions(!d.by_unit && original ? original.co || "?" : "");
				const info = original
					? hint(r.idx + 1 + " · " + original.entity + " · " + money(original.amount))
					: "";

				const refs = (d.oa?.proofs || [])
					.map(
						(p, n) =>
							`<label class="bu-check" title="${esc(
								p.name
							)}"><input type="checkbox" name="proofs" value="${n}" ${
								r.proofs.includes(n) ? "checked" : ""
							}>${t("原单", "Anexo")} ${n + 1}</label>`
					)
					.join("");
				return `<tr data-row="${i}"><td>${i + 1}</td><td>${info}${input(
					"note",
					r.note,
					"text",
					'maxlength="500"'
				)}</td>
				<td>${select("kind", r.kind, categories)}</td><td>${select("unit", r.unit, options)}${
					d.by_unit && !original ? select("co", r.co || "", parties()) : ""
				}</td>
				<td>${amount("amount", r.amount)}</td><td>${upload(r.files, i)}<div class="line">${refs}</div>
				${r.kind === "other" ? "" : hint(t("免逐行凭证", "Opcional"))}</td>
				<td>${button("split", t("拆分", "Dividir"), i, "link")}
				${
					d.rows.length > 1 &&
					(!original || d.rows.filter((x) => x.idx === r.idx).length > 1)
						? button("remove", "×", i)
						: ""
				}</td></tr>`;
			})
			.join("");
		return `<div class="bu-split">${grid(
			[
				"№",
				note,
				t("费用类型", "Categoría"),
				t("承担 BU", "Unidad de cargo"),
				sumLabel + " · " + esc(d.cur),
				proof,
				action,
			],
			lines
		)}</div>`;
	}
	function preview(d) {
		if (isTrade) return `<b>${total}\u3000${money(d.q * d.p)} ${d.cur}</b>`;
		const diff = d.total - totalOf(d.rows);
		const groups = {};
		for (const r of d.rows) {
			const c = d.by_unit ? r.co : cfg.units[r.unit]?.co;
			if (c) groups[c] = (groups[c] || 0) + r.amount;
		}
		const self = d.by_unit ? d.payer : cfg.units[d.a]?.co;
		const splits = d.oa?.rows
			.map((r, i) =>
				totalOf(d.rows.filter((p) => p.idx === i)) !== r.amount ? i + 1 : null
			)
			.filter(Boolean);
		return `<div class="line"><b>${t("已分配", "Distribuido")} ${money(
			totalOf(d.rows)
		)} / ${money(d.total)} ${d.cur}</b>
			${tag(t("差额 ", "Diferencia ") + money(diff), diff ? "warn" : "good")}
			${
				splits?.length
					? tag(t("原行金额不符：", "Revisa las filas: ") + splits.join(", "), "warn")
					: ""
			}</div>
			<div class="line">${Object.entries(groups)
				.map(([c, v]) =>
					tag(
						co(c) +
							" · " +
							money(v) +
							" · " +
							(!self
								? "—"
								: self === c
								? t("自担", "Propio")
								: t("公司间往来", "Intercompañía"))
					)
				)
				.join("")}</div>`;
	}
	function editor(d) {
		const orig = d.oa;
		const locked = d.id || orig;
		const sourceError =
			orig && (!orig.approved || (orig.declared != null && orig.declared !== orig.total));
		const refInput = input(
			"ref",
			d.ref,
			"text",
			'maxlength="100" ' + (locked ? "readonly" : "")
		);
		const title = isTrade
			? t("发起内部交易", "Nueva operación interna")
			: t("新建费用分摊", "Nuevo prorrateo");
		return `<form class="stack" data-form="submit">${bar(title, button("close", cancel))}
			${
				isAllocation
					? `<div class="line">${label(ref, refInput)}${
							!d.id || orig
								? button(
										"lookup",
										t("读取钉钉 Gastos", "Consultar Gastos en DingTalk")
								  )
								: ""
					  }
			${
				orig
					? tag(
							orig.approved
								? t("已审批", "Aprobado")
								: t("未审批完成", "Aprobación pendiente"),
							orig.approved ? "good" : "warn"
					  )
					: hint(
							t(
								"输入钉钉审批号读取明细，或填写 ERP 费用单号手动分摊。",
								"Importa un folio de DingTalk o captura una referencia de gasto del ERP."
							)
					  )
			}</div>`
					: ""
			}
			<div class="bu-fields">
			${isTrade ? label(ref, refInput) : ""}
			${label(t("业务日期", "Fecha"), input("date", d.date, "date"))}
			${label(
				isTrade ? t("提供方 BU", "Unidad emisora") : t("付款方 BU", "Unidad pagadora"),
				select("a", d.a, unitOptions())
			)}
			${
				!isTrade && d.by_unit
					? label(
							t("实际付款公司", "Pagadora real"),
							select("payer", d.payer, parties())
					  )
					: ""
			}
			${isTrade ? label(t("承担方 BU", "Unidad receptora"), select("b", d.b, unitOptions())) : ""}
			${label(
				t("币种", "Moneda"),
				orig ? input("cur", d.cur, "text", "readonly") : select("cur", d.cur, cur)
			)}
			${
				isTrade
					? label(t("交易类型", "Tipo de operación"), select("kind", d.kind, kinds)) +
					  label(t("数量", "Cantidad"), input("q", d.q, "number", 'min="1" step="1"')) +
					  label(t("单价", "Precio unitario"), amount("p", d.p)) +
					  (d.kind === "goods"
							? label(t("单位成本", "Costo unitario"), amount("cost", d.cost))
							: "")
					: label(
							total,
							orig
								? input("total", value(d.total), "number", "readonly")
								: amount("total", d.total)
					  ) +
					  label(
							t("已付款凭据号", "Referencia del pago realizado"),
							input("payment", d.payment)
					  )
			}
			${label(note, input("note", d.note, "text", 'maxlength="500"'))}</div>
			<div class="line">${t("整单附件", "Anexos generales")} ${upload(d.files, "doc")}
			${hint(
				t(
					"私密 PDF、JPG、PNG，每份 ≤ 5 MB",
					"Archivos privados PDF, JPG, PNG de hasta 5 MB"
				)
			)}</div>
			${
				isAllocation
					? `<div class="stack">
				${orig?.proofs.map((p, n) => hint(n + 1 + " · " + p.name)).join("") || ""}
				${bar(
					t("承担明细", "Detalle por unidad"),
					orig ? "" : button("add", t("+ 增加一行", "+ Agregar partida"))
				)}
				${splitTable(d)}
				${hint(
					t(
						"一般费用逐行附凭证；水电、房租可只附整单账单。",
						"Adjunta comprobantes por partida. Agua, luz y renta admiten un solo recibo general."
					)
				)}
			</div>`
					: ""
			}
			<div class="stack bu-preview">${preview(d)}</div>
			${
				sourceError
					? tag(
							t(
								"原单未通过或总额不一致，仅供核对",
								"Solo consulta: aprobación pendiente o importes distintos"
							),
							"warn"
					  )
					: ""
			}
			<div class="bu-end"><button class="primary" ${sourceError ? "disabled" : ""}>${t(
			"提交确认",
			"Enviar a confirmación"
		)}</button></div></form>`;
	}

	function agencyDetail(x) {
		const link = (kind, id) =>
			`<a href="${esc(frappe.utils.get_form_link(kind, id))}">${esc(id)}</a>`;
		const receipts = x.receipts
			.map((r) =>
				tr([link("Purchase Receipt", r.receipt), esc(r.item), esc(r.qty + " " + r.uom)])
			)
			.join("");
		const funds = [...x.advances, ...x.repayments]
			.map((r) =>
				tr([link(r.type, r.name), link("Purchase Order", r.order), money(r.amount)])
			)
			.join("");
		return (
			`<div class="line"><a href="/desk/procurement-sourcing/${esc(x.request)}">${esc(
				x.ref
			)}</a>
			${link("Purchase Order", x.order)} ${x.internal.map((k) => link("Purchase Order", k)).join(" ")}
			${x.invoices.map((r) => link("Purchase Invoice", r.name)).join(" ")} · ${esc(x.currency)} · v${
				x.version
			}</div>` +
			grid(
				[
					t("实付本金", "Anticipo pagado"),
					t("已还本金", "Reembolsado"),
					t("本金余额", "Saldo del anticipo"),
					t("验收未税金额", "Recibido neto"),
					t("费率", "Tasa"),
					feeLabel,
				],
				tr([
					money(x.principal),
					money(x.repaid),
					money(x.principal - x.repaid),
					money(x.base),
					x.rate / 100 + "%",
					money(x.charge),
				])
			) +
			grid(
				[
					t("物料", "Artículo"),
					t("订单数量", "Pedido"),
					t("净入库", "Recibido neto"),
					t("未税单价", "Precio neto"),
					feeLabel,
				],
				x.lines
					.map((r) =>
						tr([
							esc(r.item_code),
							esc(r.qty),
							esc(r.received),
							esc(r.rate),
							money(r.charge),
						])
					)
					.join("")
			) +
			(receipts
				? grid(
						[t("验收单", "Recepción"), t("物料", "Artículo"), t("数量", "Cantidad")],
						receipts
				  )
				: "") +
			(funds ? grid([proof, t("采购订单", "Orden de compra"), sumLabel], funds) : "") +
			hint(
				t(
					"本金按原生付款凭证核对，此处只结算服务费。",
					"El anticipo se concilia con pagos de ERP. Aquí solo se liquida la comisión."
				)
			)
		);
	}
	const due = (d) =>
		d.parts.reduce((sum, p) => sum + p.amount - p.paid, 0) +
		(d.agency ? d.agency.principal - d.agency.repaid : 0);
	const reconcileLabel = t("核对代采", "Conciliar compras por encargo");
	async function reconcileAgency() {
		const rows = await call("agency_settlement.candidates");
		if (!rows.length)
			return frappe.msgprint(
				t(
					"没有可核对的已提交代采订单",
					"No hay órdenes por encargo enviadas para conciliar"
				)
			);
		const picker = new frappe.ui.Dialog({
			title: reconcileLabel,
			fields: [
				{
					fieldname: "order",
					fieldtype: "Select",
					reqd: 1,
					label: t("对外采购订单", "Orden externa"),
					options: [
						{ value: "", label: choose },
						...rows.map((r) => ({
							value: r.purchase_order,
							label: esc(r.purchase_order + " · " + unitOption(r.unit)),
						})),
					],
				},
			],
			primary_action_label: t("查看明细", "Ver detalle"),
			primary_action: async ({ order }) => {
				const args = { order, name: rows.find((r) => r.purchase_order === order).name };
				const result = await call("agency_settlement.reconcile", args);
				picker.hide();
				const html = agencyDetail(result.data);
				const preview = new frappe.ui.Dialog({
					title: reconcileLabel,
					size: "extra-large",
					fields: [
						{ fieldtype: "HTML", options: '<div class="dlp-bu">' + html + "</div>" },
					],
					primary_action_label: result.current
						? t("已核对，关闭", "Sin cambios, cerrar")
						: t("提交财务复核", "Enviar a revisión financiera"),
					primary_action: async () => {
						if (!result.current) {
							const record = await call("agency_settlement.reconcile", {
								...args,
								stamp: result.stamp,
							});
							active = record.id;
							page = 0;
							filter = "";
							await load();
							frappe.show_alert(t("已提交复核", "Enviado a revisión"));
						}
						preview.hide();
					},
				});
				preview.show();
			},
		});
		picker.show();
	}
	const stockTypes = {
		opening: t("期初库存", "Saldo inicial"),
		in: t("BU 入库", "Entrada de inventario"),
		out: t("其他出库", "Otra salida"),
		sale: t("销售出库", "Salida por venta"),
		transfer: t("交接退回", "Devolución interna"),
	};
	const status = (d) =>
		d.type === "bu_stock"
			? tag(d.original ? t("冲回", "Reversión") : t("已过账", "Registrado"))
			: d.return_pending
			? tag(t("退回待确认", "Devolución pendiente"), "warn")
			: d.reversed_by
			? tag(
					due(d) ? t("待退款", "Reembolso pendiente") : t("已冲回", "Revertido"),
					due(d) ? "warn" : ""
			  )
			: d.state === "review" || d.change
			? tag(t("待确认", "Por confirmar"), "warn")
			: d.state === "returned"
			? tag(t("已退回", "Devuelto"), "warn")
			: !due(d) && (!d.agency || d.agency.principal === d.agency.repaid)
			? tag(t("已结清", "Liquidado"), "good")
			: d.parts.some((p) => p.pending)
			? tag(t("待收款确认", "Por recibir"), "warn")
			: d.parts.some((p) => p.request)
			? tag(t("还款申请中", "Pago en trámite"), "warn")
			: d.parts.some((p) => p.paid && !p.local)
			? tag(t("部分结算", "Parcial"))
			: tag(t("待结算", "Pendiente"));
	function stockDetail(d) {
		const title = stockTypes[d.kind] || kinds[d.kind];
		const sign = d.original ? -1 : 1;
		const lines = d.stock_lines.map(
			(l) => `<tr><td>${esc(l.item)}</td><td class="bu-word">${esc(l.label)}
			${hint([l.warehouse, l.to_warehouse].filter(Boolean).join(" → "))}${hint(
				[l.voucher, l.arrival].filter(Boolean).join(" → ")
			)}</td>
			<td class="num">${esc(l.qty)} ${esc(l.uom)}</td><td class="num">${esc(l.price || "—")}</td>
			${num(sign * l.amount)}${num(sign * l.cost)}</tr>`
		);
		const sales = ["sale", "goods", "transfer"].includes(d.kind);
		return (
			hint(
				[title, d.original || d.reversed_by || d.return_pending, d.reason]
					.filter(Boolean)
					.join(" · ")
			) +
			grid(
				[
					t("编码", "Código"),
					t("物料", "Artículo"),
					"#" + t("数量", "Cantidad"),
					"#" + t("单价", "Precio unitario"),
					"#" + sumLabel,
					"#" + t("成本", "Costo"),
				],
				lines.join("")
			) +
			hint(
				(d.original
					? t("整单冲回 · ", "Reversión total · ")
					: d.reversed_by
					? t("原单 · ", "Original · ")
					: "") +
					total +
					" " +
					money(sign * d.total) +
					" " +
					d.cur +
					(sales
						? " · " +
						  t("发出方毛利", "Margen del emisor") +
						  " " +
						  money(sign * (d.total - d.cost_total))
						: "")
			)
		);
	}
	const payrollKinds = {
		salary: t("工资", "Nómina"),
		social: t("社保", "Seguridad social"),
		housing: t("公积金", "Fondo de vivienda"),
	};
	const tradeKind = (d) =>
		d.service_request ? t("BU 内部服务", "Servicio interno entre unidades") : kinds[d.kind];
	function detail(d, focus) {
		const mine = (d.proposer || d.applicant) === user;
		const payroll = d.category === "wage" && d.parts.some((p) => p.unit);
		const flows = d.parts
			.map((p) => {
				const remaining = p.amount - p.paid;
				const same = d.payer === p.co;
				const key = p.unit || p.co;
				const f = p.pending;
				let controls = "";
				if (p.local)
					controls = tag(
						p.unit
							? t("付款 BU 自担", "Cargo de la unidad pagadora")
							: t("本公司自担", "Cargo propio")
					);
				else if (p.request)
					controls = tag(t("还款申请中", "Pago en trámite")) + hint(p.request);
				else if (f)
					controls =
						`<b>${esc(f.ref)} · ${money(f.amount)} ${d.cur}</b>` +
						(isBook || f.by === user
							? hint(t("等待收款方确认", "En espera de la contraparte"))
							: button("receive", t("确认收款", "Confirmar cobro"), key, "primary") +
							  button("decline", t("退回", "Devolver"), key));
				else if (remaining && !isBook && !d.change && !d.return_pending)
					controls = `<form class="line" data-form="register" data-key="${esc(key)}">
				${label(
					p.unit
						? t("结算凭据号", "Referencia de liquidación")
						: same
						? t("内部划转单号", "Folio interno")
						: t("付款凭据号", "Referencia de pago"),
					input("ref")
				)}
				${label(
					sumLabel,
					input(
						"amount",
						value(Math.abs(remaining)),
						"number",
						'step="0.01" min="0.01" max="' + value(Math.abs(remaining)) + '"'
					)
				)}
				<button class="primary">${
					p.unit
						? t("登记结算", "Registrar liquidación")
						: remaining < 0
						? t("登记退款", "Registrar devolución")
						: same
						? t("确认内部划转", "Confirmar traspaso")
						: t("登记付款", "Registrar pago")
				}</button></form>`;
				const direction = remaining < 0 ? [d.payer, p.co] : [p.co, d.payer];
				const units = remaining < 0 ? [d.a, d.b] : [p.unit || d.b, d.a];
				const parties = p.local
					? p.unit
						? bu(p.unit)
						: co(p.co)
					: (d.internal_only || p.unit ? units.map(bu) : direction.map(co)).join(" → ");
				return `<div class="stack bu-settle">${bar(
					esc(parties),
					remaining < 0
						? t("待退款 ", "Por devolver ") + money(-remaining) + " " + d.cur
						: esc(t("未结", "Saldo")) +
								" " +
								money(remaining) +
								" / " +
								money(p.amount) +
								" " +
								d.cur
				)}
				${p.flows
					.map((f) =>
						hint(
							(f.request ? f.request + " · " : "") +
								f.confirmed_date +
								" · " +
								f.ref +
								" · " +
								money(f.amount) +
								" · " +
								f.by +
								" → " +
								f.confirmed
						)
					)
					.join("")}
				<div class="line">${controls}</div></div>`;
			})
			.join("");
		const split = d.type === "allocation";
		const decisions = isBook
			? ""
			: (d.state === "review" || d.change) && (!mine || d.can_review_service)
			? button("return", t("退回", "Devolver")) +
			  button("accept", t("确认交易", "Confirmar operación"), "", "primary")
			: d.state === "returned" && mine && !d.agency && !d.service_request
			? button("correct", t("修改重提", "Corregir y reenviar"), "", "primary")
			: "";
		return `<div class="stack bu-detail">${bar(
			esc(d.ref) + " · " + esc(d.note),
			status(d) + decisions
		)}
			${isTrade && d.service_request ? '<div data-service-receipt class="tiny"></div>' : ""}
			${hint(
				[
					d.date,
					d.applicant,
					bu(d.a),
					split ? (d.payment !== d.ref ? d.payment : "") : d.a !== d.b ? bu(d.b) : "",
					d.stock_lines ? "" : d.reason,
				]
					.filter(Boolean)
					.join(" · ")
			)}
			${fileLinks(d, d)}
			${
				d.stock_lines
					? stockDetail(d)
					: d.agency
					? agencyDetail(d.agency) +
					  (d.change && !isBook
							? "<b>" +
							  t("本次待核对", "Cambio por revisar") +
							  "</b>" +
							  agencyDetail(d.change)
							: "")
					: payroll
					? grid(
							[
								t("费用承担 BU", "Unidad responsable"),
								"#" + sumLabel,
								"#" + t("应付余额", "Saldo por pagar"),
							],
							d.parts
								.map(
									(p, i) =>
										`<tr class="${i === focus ? "bu-focus" : ""}"><td>${esc(
											bu(p.unit)
										)}</td>${num(p.amount)}${num(p.amount - p.paid)}</tr>`
								)
								.join("")
					  )
					: split
					? grid(
							["№", note, company, "BU", "#" + sumLabel, proof],
							d.rows
								.map(
									(r, i) =>
										`<tr class="${i === focus ? "bu-focus" : ""}"><td>${
											r.idx + 1
										}</td><td class="bu-word">${esc(r.note)}${hint(
											categories[r.kind]
										)}
				${d.oa ? hint(d.oa.rows[r.idx].entity + " · " + money(d.oa.rows[r.idx].amount)) : ""}</td>
				<td>${esc(co(r.co))}</td><td>${esc(cfg.units[r.unit].label)}</td>${num(r.amount)}
				<td>${fileLinks(d, r)}</td></tr>`
								)
								.join("")
					  )
					: hint(
							tradeKind(d) +
								" · " +
								d.q +
								" × " +
								money(d.p) +
								" = " +
								money(d.total) +
								" " +
								d.cur +
								(d.cost
									? " · " + t("成本", "Costo") + " " + money(d.cost * d.q)
									: "")
					  )
			}
			${
				isBook && d.parts.length
					? bar(
							t("内部结算", "Liquidaciones internas"),
							esc(total) + " " + money(d.total) + " " + d.cur
					  )
					: ""
			}
			${
				d.state === "posted"
					? (d.agency
							? "<b>" + t("服务费结算", "Liquidación de comisión") + "</b>"
							: "") + flows
					: ""
			}
			<details><summary>${t("操作记录", "Historial")}</summary>${d.history
			.map((h) =>
				hint(
					[
						h.time.slice(0, 16),
						h.by,
						events[h.action],
						h.unit,
						h.request,
						h.note,
						h.ref,
						h.amount ? money(h.amount) : "",
					]
						.filter(Boolean)
						.join(" · ")
				)
			)
			.join("")}</details></div>`;
	}
	const events = {
		...stockTypes,
		reverse: t("冲回", "Reversión"),
		credit_transfer: t("发起退回", "Solicitar devolución"),
		reserve: t("申请还款", "Solicitud de pago"),
		release: t("解除占用", "Liberación"),
		paid: t("出纳核销", "Liquidación en tesorería"),
		credit_accept: t("退回确认", "Aceptar devolución"),
		credit_reject: t("拒绝退回", "Rechazar devolución"),
		credit_cancel: t("撤回退货", "Cancelar devolución"),
		reconcile: t("代采核对", "Conciliación de compras"),
		submit: t("提交", "Envío"),
		resubmit: t("重提", "Reenvío"),
		return: t("退回", "Devuelto"),
		accept: t("确认", "Confirmación"),
		register: t("登记", "Registro"),
		receive: t("收款", "Cobro"),
		decline: t("未收款", "Cobro rechazado"),
	};
	function list() {
		const target = linkedTrade();
		if (target) {
			const trade = docs.find((d) => d.id === target && d.service_request);
			return (
				bar(
					t("内部服务复核", "Revisión de servicio interno"),
					button("all-trades", t("全部内部交易", "Todas las operaciones")) +
						button("refresh", t("刷新", "Actualizar"))
				) +
				(trade ? detail(trade) : hint(t("未找到对应交易", "No se encontró la operación")))
			);
		}
		const settle = section === "settle";
		const rows = docs.filter(
			(d) =>
				(settle ? d.state === "posted" : d.type === section) &&
				(!filter || d.payer === filter || d.parts.some((p) => p.co === filter))
		);
		const body = rows
			.map((d) => {
				const open = d.id === active;
				const desc =
					d.type === "trade"
						? bu(d.b)
						: d.parts.map((p) => (p.unit ? bu(p.unit) : co(p.co))).join(" · ");
				const fee = d.kind === "purchase";
				const cells = `<td>${button(
					fee ? "fee" : "toggle",
					(fee ? "" : open ? "▾ " : "▸ ") + d.ref,
					d.id,
					d.stock_lines ? "link bu-ref" : "link"
				)}</td><td>${esc(d.date)}</td>
				<td>${esc(
					d.category === "wage"
						? payrollKinds[d.nature || "salary"]
						: fee
						? t("代采服务费", "Comisión de compra")
						: d.agency
						? agencyLabel
						: d.kind
						? tradeKind(d)
						: t("费用分摊", "Prorrateo")
				)}</td><td class="bu-word">${esc(d.note)}</td>
				<td>${esc(bu(d.a))}</td><td class="bu-word">${esc(desc)}</td><td>${d.cur}</td>${num(d.total)}
				${d.state === "posted" ? num(due(d)) : "<td class='num'>—</td>"}<td>${status(d)}</td>`;
				return `<tr>${cells}</tr>${
					open ? `<tr><td colspan="10">${detail(d)}</td></tr>` : ""
				}`;
			})
			.join("");
		return (
			bar(
				esc(frappe.boot.operations_pages["operations-" + section].title),
				(isTrade ? "" : pick()) +
					button("refresh", t("刷新", "Actualizar")) +
					(isTrade && cfg.units.BUCN007
						? button("reconcile-agency", reconcileLabel)
						: "") +
					(settle
						? ""
						: button(
								"new",
								isTrade
									? t("+ 内部交易", "+ Operación")
									: t("+ 费用分摊", "+ Prorrateo"),
								"",
								"primary"
						  ))
			) +
			grid(
				[
					ref,
					t("日期", "Fecha"),
					t("类型", "Tipo"),
					note,
					t("提供 / 付款方", "Emisor / pagador"),
					t("承担方", "Receptor"),
					t("币种", "Moneda"),
					"#" + total,
					"#" + t("未结", "Saldo"),
					t("状态", "Estado"),
				],
				body
			) +
			(page || docs.length === 50
				? bar(
						String(page + 1),
						(page ? button("prev", t("上一页", "Anterior")) : "") +
							(docs.length === 50 ? button("next", t("下一页", "Siguiente")) : "")
				  )
				: "")
		);
	}
	function render() {
		const parent = frappe.boot.group_finance;
		const back = parent?.tools?.includes("operations-" + section)
			? button(
					"accounting",
					"‹ " + parent.title + " / " + t("会计管理", "Contabilidad"),
					"",
					"link"
			  )
			: "";
		root.innerHTML = `<div class="body">${back}${
			isDirectory
				? directory()
				: isBook
				? ledger.view(cfg, balances, currency, filter)
				: editing
				? editor(editing)
				: list()
		}
			${
				!isDirectory && !isBook
					? hint(
							t(
								"管理台账：需授权人员复核，不发起银行付款，不改总账或库存。",
								"Registro interno: requiere revisión autorizada. No transfiere fondos ni modifica la contabilidad o el inventario."
							)
					  )
					: ""
			}</div>`;
	}
	function linkedTrade() {
		const [route, id] = frappe.get_route?.() || [];
		return isTrade && route === "operations-trade" && /^BU-[a-f0-9]{20}$/.test(id) ? id : "";
	}
	async function viewService() {
		const d = docs.find((row) => row.id === active);
		if (!isTrade || !d?.service_request) return;
		const panel = root.querySelector("[data-service-receipt]");
		if (!panel) return;
		try {
			const rows = await call("service_notices.receipts", {
				name: d.service_request,
				trade: d.id,
				version: d.version,
			});
			const row = rows.filter((r) => r.stage === "serviceFinance").at(-1);
			if (!row) return;
			const status = {
				Sent: t("钉钉已受理", "Aceptado por DingTalk"),
				Queued: t("待回执", "Sin acuse"),
				Skipped: t("未发送，请核对绑定", "Sin envío. Revisa la vinculación"),
				Failed: t("发送未确认", "Envío sin confirmar"),
			};
			panel.textContent = [
				t("无极通知", "Avisos de Wuji"),
				row.person || t("待指定", "Sin asignar"),
				status[row.status] || t("未发送", "Sin enviar"),
				row.viewed ? t("已查看", "Visto en ERP") : t("未查看", "Sin ver"),
				row.result === "returned"
					? t("已退回", "Devuelto")
					: row.result
					? t("已处理", "Atendido")
					: t("待处理", "Pendiente"),
			].join(" · ");
		} catch {
			panel.textContent = t("通知记录暂不可用", "Avisos no disponibles");
		}
	}
	async function load() {
		const accounting = isBook || section === "settle";
		if (accounting) {
			root.textContent = t("读取中…", "Cargando…");
			docs = [];
			balances = {};
			ledger?.reset();
		}
		cfg = await call(
			"bu_directory.directory",
			accounting || section === "units" ? { section } : {}
		);
		if (!isDirectory && !cfg.finance) {
			root.textContent = t("无财务权限", "Sin acceso financiero");
			return;
		}
		if (isBook) {
			if (!ledger) {
				await frappe.require(
					"/assets/deeplinkerp_branding/js/bu_ledger.js?v=261225eur&ext=.js"
				);
				ledger = window.DLPBuLedger({
					root,
					t,
					call,
					esc,
					money,
					button,
					select,
					tag,
					hint,
					grid,
					bar,
					co,
					bu,
					kinds: { ...kinds, ...stockTypes, ...payrollKinds },
					detail,
					render,
					fileURL,
					load,
				});
			}
			const linked = frappe.boot.group_finance?.tools?.includes("operations-books");
			const cash =
				linked &&
				frappe
					.call({ method: "budget.api.group_finance.unit_cash", type: "GET" })
					.then((r) => r.message[currency] || {})
					.catch(() => null);
			[balances, cfg.journalCash] = await Promise.all([
				call("bu_ledger.balances", { cur: currency }),
				cash,
			]);
			ledger.reset();
		} else if (!isDirectory) {
			const target = linkedTrade();
			docs = await call("business_units.records", {
				page,
				section,
				company: filter,
				...(target ? { service_trade: target } : {}),
			});
			if (target) {
				active = target;
				page = 0;
			}
		}
		render();
		await viewService();
	}
	async function run(fn) {
		if (busy) return;
		busy = true;
		root.inert = true;
		try {
			await fn();
		} catch (e) {
			if (isBook || section === "settle") {
				root.innerHTML = button(
					"refresh",
					t("读取失败，重新加载", "No se pudo cargar. Reintentar")
				);
			}
			if (!e?._server_messages && !e?.responseJSON?._server_messages)
				frappe.msgprint(
					t("操作未确认，请刷新核对。", "Acción sin confirmar. Actualiza y verifica.")
				);
		} finally {
			busy = false;
			root.inert = false;
		}
	}
	function update(el) {
		const key = el.name;
		const tr = el.closest("[data-row]");
		const r = tr ? editing.rows[Number(tr.dataset.row)] : editing;
		if (key === "proofs")
			r.proofs = [...tr.querySelectorAll('[name="proofs"]:checked')].map((x) =>
				Number(x.value)
			);
		else if (key === "q") r.q = Number(el.value);
		else if (el.type === "number") r[key] = cents(el.value);
		else r[key] = el.value;
		if (key === "a" && r.a && !editing.oa && !editing.id)
			editing.cur = r.a.startsWith("BUMX") ? "MXN" : "CNY";
		if (el.tagName === "SELECT") render();
		else root.querySelector(".bu-preview").innerHTML = preview(editing);
	}
	root.addEventListener("input", ({ target }) => {
		if (editing && target.name && target.tagName !== "SELECT") update(target);
	});
	root.addEventListener("change", ({ target }) => {
		if (target.name === "filter") {
			filter = target.value;
			active = "";
			page = 0;
			ledger?.reset();
			isDirectory || isBook ? render() : run(load);
		} else if (target.name === "currency") {
			currency = target.value;
			run(load);
		} else if (editing && target.tagName === "SELECT") update(target);
	});
	async function act(action, key, params = {}) {
		const doc = docs.find((r) => r.id === active);
		const party = key && doc.parts.some((p) => p.unit === key) ? { unit: key } : { co: key };
		await call("business_units.act", {
			name: active,
			version: doc.version,
			action,
			...party,
			...params,
		});
		await load();
	}
	async function submit() {
		const send = (r) => ({ ...r, files: r.files.map((f) => f.id) });
		const d = editing;
		const result = await call("business_units.submit", {
			data: { ...send(d), oa: !!d.oa, stamp: d.oa?.stamp, rows: d.rows.map(send) },
		});
		active = result.id;
		editing = null;
		page = 0;
		filter = "";
		await load();
	}
	const confirm = (message, fn) => frappe.confirm(message, () => run(fn));
	root.addEventListener("submit", (e) => {
		e.preventDefault();
		if (isBook) return;
		if (e.target.dataset.form === "submit") {
			confirm(
				t("提交并交由另一位授权人员核对？", "¿Enviar para revisión independiente?"),
				submit
			);
			return;
		}
		const f = new FormData(e.target);
		const params = { ref: f.get("ref"), amount: cents(f.get("amount")) };
		confirm(t("确认登记这笔结算？", "¿Registrar esta liquidación?"), () =>
			act("register", e.target.dataset.key, params)
		);
	});
	async function lookup() {
		const d = editing;
		const oa = await call("bu_gastos.lookup", { number: d.ref.trim() });
		d.oa = oa;
		d.cur = oa.cur;
		d.total = oa.total;
		d.note = d.note || "Gastos · " + d.ref;
		d.rows = oa.rows.map((r, idx) => {
			const choices = d.by_unit ? [] : Object.keys(unitOptions(r.co || "?")).filter(Boolean);
			return {
				...row(),
				idx,
				co: r.co,
				note: r.note,
				amount: r.amount,
				unit: choices.length === 1 ? choices[0] : "",
			};
		});
		render();
	}
	function click(action, key) {
		if (action === "all-trades") {
			active = "";
			return frappe.set_route("operations-trade");
		}
		if (action === "accounting") return frappe.set_route("group-finance");
		if (isBook) return run(() => ledger.click(action, key));
		const d = editing;
		const target = (k) => (k === "doc" ? d : d.rows[Number(k)]);
		switch (action) {
			case "fee":
				return run(async () => {
					await frappe.require("/assets/deeplinkerp_branding/js/bu_dual.js");
					return window.DLPBuDual(key);
				});
			case "toggle":
				active = active === key ? "" : key;
				render();
				return viewService();
			case "unit-accounts":
				if (!frappe.boot.group_finance?.account_units?.includes(key)) return;
				window.DLPGroupFocus = { unit: key };
				return frappe.set_route("group-finance");
			case "assign-warehouses":
				return configureWarehouses(key);
			case "configure-agency":
				return configureAgency();
			case "reconcile-agency":
				return reconcileAgency();
			case "warehouses":
				frappe.route_options = { company: cfg.companies[key] };
				return frappe.set_route("List", "Warehouse");
			case "rename":
				return run(async () => {
					cfg = await call("bu_directory.rename_label", {
						code: key,
						label: root.querySelector("[name=alias]").value,
						version: cfg.version,
					});
					frappe.refresh_company_labels(cfg.labels);
					active = "";
					render();
				});
			case "refresh":
				return run(load);
			case "next":
				page++;
				return run(load);
			case "prev":
				page--;
				return run(load);
			case "new":
				editing = draft();
				break;
			case "close":
				return frappe.confirm(t("放弃本次编辑？", "¿Descartar los cambios?"), () => {
					editing = null;
					render();
				});
			case "correct":
				editing = structuredClone(docs.find((r) => r.id === active));
				editing.rows ||= [];
				break;
			case "lookup":
				return confirm(
					t("按原单重新加载承担明细？", "¿Volver a cargar las partidas originales?"),
					lookup
				);
			case "add":
				d.rows.push(row());
				break;
			case "remove":
				d.rows.splice(Number(key), 1);
				break;
			case "split": {
				const r = target(key),
					next = Math.floor(r.amount / 2);
				r.amount -= next;
				d.rows.splice(Number(key) + 1, 0, {
					...structuredClone(r),
					amount: next,
					unit: "",
				});
				break;
			}
			case "download":
				return run(() => download(key));
			case "attach":
				return attach(target(key));
			case "detach": {
				const [k, j] = key.split(":");
				target(k).files.splice(Number(j), 1);
				break;
			}
			case "return":
			case "decline":
				return frappe.prompt(
					{
						fieldname: "ref",
						fieldtype: "Data",
						label: t("退回原因", "Motivo"),
						reqd: 1,
					},
					({ ref }) => run(() => act(action, key, { ref }))
				);
			case "receive":
			case "accept":
				return confirm(
					t("确认核对无误？", "¿Confirmas que los datos son correctos?"),
					() => act(action, key)
				);
			default:
				return;
		}
		render();
	}
	root.addEventListener("click", (e) => {
		const button = e.target.closest("[data-do]");
		if (button && !busy) click(button.dataset.do, button.dataset.key);
	});
	const refresh = () => {
		if (!editing) return run(load);
	};
	refresh();
	return { refresh };
};
