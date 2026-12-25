/* One native Desk dialog shared by sourcing, order and management balances. */
window.DLPBuDual = async function (initial) {
	"use strict";
	const es = (frappe.boot.lang || frappe.boot.user?.language || "").startsWith("es");
	const t = (zh, mx) => (es ? mx : zh);
	const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
	const cash = (v, cur) =>
		(v / 100).toLocaleString(es ? "es-MX" : "zh-CN", {
			minimumFractionDigits: 2,
			maximumFractionDigits: 2,
		}) +
		" " +
		esc(cur);
	const company = (name) => frappe.boot.company_labels?.[name] || name;
	const api = async (method, args) =>
		(
			await frappe.call({
				method: "deeplinkerp_branding.services." + method,
				args,
				type: "POST",
			})
		).message;
	const link = (type, id) =>
		`<a href="${esc(
			frappe.utils.get_form_link(type, id)
		)}" target="_blank" rel="noopener">${esc(id)}</a>`;
	const title = t("采购付款与对账", "Pagos y conciliación de compras");
	const labels = {
		new: t("待申请", "Por solicitar"),
		purpose: t("用途待审", "Revisar concepto"),
		finance: t("待安排付款", "Por programar"),
		authorize: t("付款待审", "Por autorizar"),
		ready: t("待制单", "Por documentar"),
		draft: t("凭证草稿", "Borrador"),
		paid: t("已登记实付", "Pago registrado"),
		returned: t("已退回", "Devuelta"),
	};
	const verbs = {
		request: t("申请付款", "Solicitar pago"),
		approve_use: t("通过用途审核", "Aprobar concepto"),
		arrange: t("安排付款", "Programar pago"),
		approve: t("批准付款申请", "Autorizar solicitud"),
		return: t("退回", "Devolver"),
		draft: t("生成凭证草稿", "Crear borrador"),
		post: t("登记实付", "Registrar pago"),
		match: t("匹配银行流水", "Conciliar movimiento"),
	};
	const noBill = t("待收货 / 开立应付", "Por recibir o facturar");
	const btn = (text, cmd, index = "", primary = false) =>
		`<button type="button" class="btn btn-xs btn-${
			primary ? "primary" : "default"
		}" data-cmd="${cmd}" data-i="${index}">${esc(text)}</button>`;
	const table = (
		heads,
		rows
	) => `<div class="table-responsive"><table class="table table-bordered">
		<thead><tr>${heads.map((h) => `<th style="white-space:nowrap">${h}</th>`).join("")}</tr></thead>
		<tbody>${rows
			.map(
				(row) =>
					`<tr>${row
						.map((x) => `<td style="vertical-align:middle">${x}</td>`)
						.join("")}</tr>`
			)
			.join("")}</tbody>
	</table></div>`;
	const dialog = new frappe.ui.Dialog({
		title,
		size: "extra-large",
		fields: [{ fieldname: "panel", fieldtype: "HTML" }],
	});
	const panel = dialog.fields_dict.panel.$wrapper;
	let model,
		order = "",
		pending = false;
	const badge = (p) =>
		p.missing_contract
			? t("待补盖章合同", "Falta el contrato sellado")
			: p.awaiting_oa
			? t("待钉钉付款审批", "Falta aprobación de pago en DingTalk")
			: p.posted === false
			? t("凭证异常", "Revisar asiento")
			: p.blocked
			? t("需核对应付", "Revisar factura")
			: labels[p.status];
	function list() {
		if (!model.rows.length)
			return `<p class="text-muted">${t(
				"暂无可查看的已提交 BU 采购订单。",
				"No hay órdenes confirmadas de unidades disponibles."
			)}</p>`;
		return (
			`<input type="search" class="form-control mb-3" placeholder="${t(
				"搜索 BU、单号、公司或状态",
				"Buscar unidad, folio, empresa o estado"
			)}">` +
			table(
				[
					t("需求 / 订单", "Solicitud / Orden"),
					"BU",
					t("采购内容", "Concepto"),
					t("签约公司", "Contratante"),
					t("订单含税额", "Total"),
					t("付款进度", "Pagos"),
					"",
				],
				model.rows.map((r, i) => [
					esc(r.ref) + "<br>" + esc(r.order),
					esc(r.unit),
					esc(r.title),
					esc(company(r.company)),
					cash(r.gross, r.currency),
					r.invoices.map(badge).map(esc).join(" · ") || noBill,
					btn(
						t("查看", "Ver"),
						"view",
						i,
						r.invoices.some((p) => p.actions.length)
					),
				])
			)
		);
	}
	function view(r) {
		const m = (v) => cash(v, r.currency);
		const sum = (key) => r.invoices.reduce((s, p) => s + (p.mismatch ? 0 : p[key]), 0);
		let html = `<div class="mb-3">${btn(t("返回列表", "Volver"), "list")}\u3000<b>${esc(
			r.unit
		)} · ${esc(r.title)}</b>\u3000${esc(r.ref)}\u3000${link(
			"Purchase Order",
			r.order
		)}\u3000${esc(company(r.company))}</div>`;
		if (r.invoices.some((p) => p.mismatch))
			html +=
				"<p>" +
				t(
					"供应商或币种不同的发票已排除，请单独核对。",
					"Se excluyeron facturas de otro proveedor o moneda. Revísalas por separado."
				) +
				"</p>";
		if (r.receipts) {
			const gap = r.received - sum("net");
			html += table(
				[
					t("BU 管理账", "Gestión"),
					t("财务外账", "Contabilidad"),
					t("核对", "Conciliación"),
				],
				[
					[
						t("收货净额", "Recepción neta") + "\u3000" + m(r.received),
						t("发票净额", "Facturado neto") + "\u3000" + m(sum("net")),
						t("收货 − 发票", "Recibido − facturado") + "\u3000" + m(gap),
					],
					[
						t("内部服务费", "Servicio interno") +
							"\u3000" +
							m(r.service ?? r.fee) +
							(r.spread
								? " · " + t("采购差价", "Diferencia") + " " + m(r.spread)
								: "") +
							(r.rate ? " · BUCN007 · " + r.rate / 100 + "%" : ""),
						t("发票税费", "Impuestos y cargos") + "\u3000" + m(sum("tax")),
						t(
							"内部费合并抵销，不计供应商应付",
							"El servicio interno se elimina al consolidar; no se paga al proveedor"
						),
					],
					[
						t("对外实付", "Pago a proveedor") + "\u3000" + m(r.paid),
						r.receipts
							.map((p) =>
								[
									p.company && esc(company(p.company)),
									p.local && link("Purchase Order", p.local),
									link("Purchase Receipt", p.name) + " · " + m(p.amount),
								]
									.filter(Boolean)
									.join(" → ")
							)
							.join("<br>") || noBill,
						t("订单净额", "Neto ordenado") + "\u3000" + m(r.net),
					],
				]
			);
		}
		if (r.settlements && (r.fee || r.settlements.length)) html += settlement(r);
		html += "<h5>" + title + "</h5>";
		if (!r.invoices.length) return html + noBill;
		html += table(
			[
				t("应付单 / 用途", "Factura y concepto"),
				t("发票 / 未付", "Total / Saldo"),
				t("申请金额 / 状态", "Solicitud / Estado"),
				t("付款公司 / 账户", "Pagadora / Cuenta"),
				t("凭证 / 银行核销", "Asientos / Conciliación"),
				t("操作", "Acción"),
			],
			r.invoices.map((p, i) => {
				const amt = (v) => cash(v, p.currency);
				const refs = (p.vouchers || []).map((v) => link(v.doctype, v.name));
				if (p.matched != null) {
					const bankAmt = (v) => cash(v, p.fx?.bank_currency || p.currency);
					refs.push(
						t("未核", "Pendiente") +
							" " +
							bankAmt((p.fx?.bank_amount ?? p.amount) - p.matched)
					);
					for (const tx of p.transactions)
						refs.push(link("Bank Transaction", tx.name) + " · " + bankAmt(tx.amount));
				}
				const info = [
					p.note,
					p.due,
					p.reason,
					p.registrar && t("出纳：", "Tesorería: ") + p.registrar,
				]
					.filter(Boolean)
					.map(esc)
					.join(" · ");
				if (p.fx) refs.push(exchangeInfo(p.fx));
				return [
					link("Purchase Invoice", p.invoice) +
						"<br>" +
						esc(company(p.company)) +
						"<br>" +
						info,
					amt(p.total) + "<br>" + cash(p.remaining, p.balance_currency || p.currency),
					amt(p.amount) + "<br>" + esc(badge(p)),
					[company(p.payer), p.bank, p.ap, p.ar, p.reference]
						.filter(Boolean)
						.map(esc)
						.join("<br>") || "—",
					refs.join("<br>") || "—",
					p.actions.map((a) => btn(verbs[a], a, i, a !== "return")).join(" ") || "—",
				];
			})
		);
		if (r.invoices.some((p) => p.blocked))
			html +=
				"<p>" +
				t(
					"仅能申请本单已收货、独立开票且币种与应付一致的未付余额。单据有变请先复核。",
					"Solicita solo el saldo pendiente de una factura exclusiva de esta orden, recibida y en la misma moneda. Revisa cambios."
				) +
				"</p>";
		if (r.journal.length)
			html +=
				"<h5>" +
				t("已过账凭证 · 科目原币", "Asientos contabilizados · Moneda de cuenta") +
				"</h5>" +
				table(
					[
						t("公司", "Empresa"),
						t("凭证", "Comprobante"),
						t("科目", "Cuenta"),
						t("借方", "Debe"),
						t("贷方", "Haber"),
					],
					r.journal.map((j) => [
						esc(company(j.company)),
						link(j.voucher_type, j.voucher_no),
						esc(j.account),
						cash(Math.round(j.debit_in_account_currency * 100), j.account_currency),
						cash(Math.round(j.credit_in_account_currency * 100), j.account_currency),
					])
				);
		return html;
	}
	function exchangeInfo(f) {
		return [
			t("应付方", "Deudora") + " × " + esc(f.bill_rate) + " · " + cash(f.book, f.bill),
			t("代付方", "Pagadora") + " × " + esc(f.payer_rate) + " · " + cash(f.out, f.payer),
			t("银行扣款", "Cargo bancario") + " " + cash(f.bank_amount, f.bank_currency),
			t("汇差", "Diferencia cambiaria") + " " + cash(f.diff, f.bill),
		].join("<br>");
	}
	const feeActions = {
		register: t("登记内部结算", "Registrar liquidación interna"),
		confirm: t("确认结算", "Confirmar liquidación"),
		decline: t("退回结算", "Devolver liquidación"),
	};
	function settlement(r) {
		const due = r.fee - r.settled;
		const current = r.settlements.find((x) => !x.confirmed && !x.declined);
		const action = current
			? current.by === model.user
				? t("待另一名财务确认", "En espera de otra persona de Finanzas")
				: btn(feeActions.confirm, "fee-confirm") +
				  " " +
				  btn(feeActions.decline, "fee-decline")
			: due
			? btn(feeActions.register, "fee-register")
			: t("已结清", "Liquidada");
		return (
			"<h5>" +
			t("服务费与采购差价结算", "Liquidación de comisión y diferencia") +
			"</h5>" +
			"<p>" +
			esc(r.unit) +
			" → BUCN007\u3000" +
			t("已结", "Liquidado") +
			" " +
			cash(r.settled, r.currency) +
			"\u3000" +
			t("未结", "Saldo") +
			" " +
			cash(due, r.currency) +
			"\u3000" +
			action +
			"</p>" +
			(r.settlements.length
				? table(
						[
							t("凭据号", "Referencia"),
							t("金额", "Importe"),
							t("登记人", "Registró"),
							t("确认人 / 状态", "Confirmación / Estado"),
						],
						r.settlements.map((s) => [
							esc(s.ref),
							cash(s.amount, r.currency),
							esc(s.by),
							esc(s.confirmed || (s.declined ? s.reason : t("待确认", "Pendiente"))),
						])
				  )
				: "")
		);
	}
	async function load(name) {
		model = await api("bu_order_books.view", { order: name });
		order = name;
		panel.html(name ? view(model.rows[0]) : list());
	}
	function askFee(action, r) {
		const due = r.fee - r.settled;
		const fields = [
			{
				fieldtype: "HTML",
				options:
					esc(r.order) +
					" · " +
					cash(due, r.currency) +
					"<br>" +
					t(
						"仅登记 BU 内部划转，不产生银行付款。",
						"Solo registra un traspaso interno. No envía pagos bancarios."
					),
			},
		];
		if (action !== "confirm")
			fields.push({
				fieldname: "ref",
				fieldtype: "Data",
				reqd: 1,
				label:
					action === "register"
						? t("内部划转单号", "Folio de traspaso interno")
						: t("退回原因", "Motivo de devolución"),
			});
		if (action === "register")
			fields.push({
				fieldname: "amount",
				fieldtype: "Currency",
				reqd: 1,
				precision: 2,
				label:
					due > 0
						? t("本次结算", "Importe a liquidar")
						: t("本次冲回", "Importe a revertir"),
				default: Math.abs(due) / 100,
			});
		const box = new frappe.ui.Dialog({
			title: feeActions[action],
			fields,
			primary_action_label: feeActions[action],
			primary_action: async (v) => {
				if (pending) return;
				pending = true;
				try {
					await api("bu_order_books.settle", {
						order,
						version: r.settlements.length,
						due,
						action,
						ref: v?.ref || "",
						amount: Math.round((v?.amount || 0) * 100),
					});
					box.hide();
					await load(order);
				} finally {
					pending = false;
				}
			},
		});
		box.show();
	}
	function ask(action, p, r) {
		const field = (fieldname, label, fieldtype = "Data", props = {}) => ({
			fieldname,
			label,
			fieldtype,
			reqd: 1,
			...props,
		});
		const date = { default: frappe.datetime.get_today() };
		const fields = [
			{
				fieldtype: "HTML",
				options: `<b>${esc(r.unit)} · ${esc(p.invoice)} · ${cash(
					p.amount,
					p.currency
				)}</b><p>${esc(p.note)}</p>`,
			},
		];
		let dialogBox;
		if (action === "request")
			fields.push(
				field("due", t("申请付款日期", "Fecha solicitada"), "Date", date),
				field("note", t("付款用途", "Concepto del pago"), "Small Text")
			);
		if (action === "return")
			fields.push(field("reason", t("退回原因", "Motivo"), "Small Text"));
		if (action === "arrange") {
			const debtor = p.company || r.company;
			const payer = () => model.companies[dialogBox?.get_value("code")];
			const base = (c) => model.currencies?.[c] || p.currency;
			const account = (id, title, root, getCompany) =>
				field(id, title, "Link", {
					options: "Account",
					hidden: 1,
					reqd: 0,
					get_query: () => ({
						filters: {
							company: getCompany(),
							is_group: 0,
							disabled: 0,
							root_type: root,
							account_currency: base(getCompany()),
						},
					}),
				});
			const choose = function () {
				if (!dialogBox) return;
				const co = payer(),
					cross = !!co && co !== debtor,
					bill = base(debtor),
					other = base(co);
				const accounts = (model.accounts || []).filter(
					(a) =>
						a.company === co &&
						(a.currency === p.currency || (cross && a.currency === other))
				);
				dialogBox.set_df_property("bank", "options", [
					{ label: "", value: "" },
					...accounts.map((a) => {
						const tag = a.review
							? t("待核对", "Por verificar")
							: a.preferred
							? t("本 BU 常用", "Preferida de la unidad")
							: a.shared
							? t("共享", "Compartida")
							: "";
						return {
							value: a.name,
							label: [a.name, a.currency, tag].filter(Boolean).join(" · "),
						};
					}),
				]);
				for (const k of ["bank", "ap", "ar", "exchange", "bill_rate", "payer_rate"])
					dialogBox.set_value(k, "");
				for (const [k, on] of Object.entries({
					ap: cross,
					ar: cross,
					exchange: cross && bill !== p.currency,
					bill_rate: cross && bill !== p.currency,
					payer_rate: cross && other !== bill && other !== p.currency,
				})) {
					dialogBox.set_df_property(k, "hidden", !on);
					dialogBox.set_df_property(k, "reqd", on && k !== "exchange");
				}
				dialogBox.set_df_property(
					"payer_rate",
					"label",
					"1 " + p.currency + " → " + other
				);
			};
			fields.push(
				field("code", t("付款公司", "Empresa pagadora"), "Select", {
					options: [
						{ value: "", label: "" },
						...Object.entries(model.companies).map(([value, c]) => ({
							label: value + " · " + company(c),
							value,
						})),
					],
					onchange: choose,
				}),
				field("bank", t("付款银行账户", "Cuenta bancaria"), "Select", { options: [] }),
				account(
					"ap",
					t("应付方 · 代付往来", "Deudora · Cuenta por pagar"),
					"Liability",
					() => debtor
				),
				account(
					"ar",
					t("代付方 · 代付往来", "Pagadora · Cuenta por cobrar"),
					"Asset",
					payer
				),
				field("bill_rate", "1 " + p.currency + " → " + base(debtor), "Float", {
					precision: 9,
					hidden: 1,
					reqd: 0,
				}),
				field("payer_rate", t("代付汇率", "Tipo de cambio de la pagadora"), "Float", {
					precision: 9,
					hidden: 1,
					reqd: 0,
				}),
				account(
					"exchange",
					t(
						"汇兑损益科目（未设默认时填写）",
						"Diferencias cambiarias (si no hay cuenta predeterminada)"
					),
					["in", ["Expense", "Income"]],
					() => debtor
				)
			);
		}
		if (action === "draft")
			fields.push(
				field("reference", t("银行付款参考号", "Referencia bancaria")),
				field("date", t("实付日期", "Fecha de pago"), "Date", date)
			);
		if (action === "draft" && p.registrars)
			fields.push(
				field("registrar", t("交给出纳登记", "Entregar a tesorería"), "Select", {
					options: [
						{ label: "", value: "" },
						...Object.entries(p.registrars).map(([value, label]) => ({
							label,
							value,
						})),
					],
					description: t(
						"只共享本笔凭证的提交权限和必要原单的只读权限，不开放整本账。",
						"Solo se comparte el registro de estos comprobantes y la lectura de sus documentos de origen, no el libro completo."
					),
				})
			);
		if (action === "match") {
			const currency = p.fx?.bank_currency || p.currency;
			const label = t("未核销支出流水", "Retiro sin conciliar");
			if (p.withdrawals) {
				if (!p.withdrawals.length)
					return frappe.msgprint(
						t(
							"此账户暂无同币种、未核销且不超过待核金额的支出。请核实银行流水后重新打开订单。",
							"No hay retiros pendientes en esta cuenta y moneda dentro del saldo. Verifica los movimientos y vuelve a abrir la orden."
						)
					);
				fields.push(
					field("transaction", label, "Select", {
						options: [
							{ value: "", label: "" },
							...p.withdrawals.map((tx) => ({
								value: tx.name,
								label:
									tx.date +
									" · " +
									cash(Math.round(tx.unallocated_amount * 100), currency) +
									" · " +
									tx.name,
							})),
						],
						description:
							esc(p.bank) +
							" · " +
							t("待核 ", "Pendiente ") +
							cash((p.fx?.bank_amount ?? p.amount) - p.matched, currency),
					})
				);
			} else
				fields.push(
					field("transaction", label, "Link", {
						options: "Bank Transaction",
						get_query: () => ({
							filters: {
								bank_account: p.bank,
								currency,
								docstatus: 1,
								withdrawal: [">", 0],
								unallocated_amount: [">", 0],
							},
						}),
					})
				);
		}
		if (["approve", "post"].includes(action))
			fields.push({
				fieldtype: "HTML",
				options:
					(p.fx ? exchangeInfo(p.fx) : "") +
					"<p>" +
					[company(p.payer), p.bank, p.reference].filter(Boolean).map(esc).join(" · ") +
					"</p>" +
					(action === "post"
						? t(
								"请确认已实际付款。将提交凭证，不发起银行转账。",
								"Confirma el pago real. Se contabilizará sin enviar transferencias."
						  )
						: t("仅授权付款，不登记实付。", "Solo autoriza, sin registrar el pago.")),
			});
		dialogBox = new frappe.ui.Dialog({
			title: verbs[action],
			fields,
			primary_action_label: verbs[action],
			primary_action: async (data) => {
				if (pending) return;
				pending = true;
				try {
					await api("bu_payments.act", {
						order,
						invoice: p.invoice,
						action,
						version: p.version,
						data: JSON.stringify(data || {}),
					});
					dialogBox.hide();
					await load(order);
				} finally {
					pending = false;
				}
			},
		});
		dialogBox.show();
	}
	panel.on("input", "input[type=search]", function () {
		const term = this.value.trim().toLowerCase();
		panel.find("tbody tr").each(function () {
			this.hidden = !this.textContent.toLowerCase().includes(term);
		});
	});
	panel.on("click", "button[data-cmd]", async function () {
		const action = this.dataset.cmd,
			i = Number(this.dataset.i);
		if (pending) return;
		if (action === "list" || action === "view") {
			pending = true;
			try {
				await load(action === "list" ? "" : model.rows[i].order);
			} finally {
				pending = false;
			}
		} else if (action.startsWith("fee-")) askFee(action.slice(4), model.rows[0]);
		else ask(action, model.rows[0].invoices[i], model.rows[0]);
	});
	await load(initial || "");
	dialog.show();
};
