/* One authorized worklist for both Desk routes and the existing contextual dialogs. */
window.DLPLogisticsPayables = function (host, { shipment = "", openPayment, close } = {}) {
	const stylesReady = frappe.require(
		"/assets/deeplinkerp_branding/css/logistics_workspace.css?v=c51412686541&ext=.css"
	);
	const es = frappe.boot.lang?.startsWith("es");
	const t = (zh, sp) => (es ? sp : zh);
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const number = new Intl.NumberFormat(es ? "es-MX" : "zh-CN", {
		minimumFractionDigits: 2,
		maximumFractionDigits: 2,
	});
	const money = (value, unit) =>
		value == null || value === "" ? "" : number.format(value) + " " + (unit || "");
	const modes = {
		direct: t("直接申请", "Captura directa"),
		single: t("单票", "Individual"),
		advance: t("预付", "Anticipo"),
		delivery: t("到付", "Contra entrega"),
		monthly: t("月结", "Mensual"),
	};
	const stages = {
		"付款审批 · 集团复核": "Autorización · Segunda firma",
		分摊确认: "Confirmación de reparto",
		付款审批: "Autorización de pago",
		财务审核: "Revisión financiera",
		出纳登记: "Registro de tesorería",
		付款审批中: "En revisión",
		付款已退回: "Devuelta",
		已付款: "Pagado",
		待更换凭证: "Corregir comprobante",
		需求待审: "Por aprobar",
		待确认报价: "Por cotizar",
		需求已退回: "Devuelta",
		待选商审批: "Propuesta en revisión",
		选商已驳回: "Propuesta rechazada",
		订单草稿: "Borrador",
		待预付: "Anticipo pendiente",
		待验收: "Por aceptar",
		待建应付: "Por facturar",
		待付款: "Por pagar",
		已结清: "Liquidada",
		订单已取消: "Cancelada",
		已转订单: "Orden generada",
	};
	const tabs = {
		pending: t("待结算", "Por liquidar"),
		bills: t("结算进度", "Seguimiento"),
		history: t("钉钉历史核对", "Historial de DingTalk"),
	};
	const call = async (method, args) =>
		(
			await frappe.call({
				method: "deeplinkerp_branding.services.logistics_payables." + method,
				type: ["worklist", "history_files"].includes(method) ? "GET" : "POST",
				args,
			})
		).message;
	const action = (kind, i, label) =>
		`<button type="button" class="btn btn-default btn-xs" data-event="${kind}" data-row="${i}">${esc(
			label
		)}</button>`;
	const hint = (value) => (value ? `<div class="text-muted small">${esc(value)}</div>` : "");
	const button = (kind, i, label) =>
		`<button type="button" class="btn btn-link btn-xs p-0" data-event="${kind}" data-row="${i}">${esc(
			label
		)}</button>`;
	const searchLabel = t("运单号、物流单、账单或收款方", "Guía, envío, factura o proveedor");
	host.innerHTML = `<section class="dlp-freight-payables${close ? " is-dialog" : ""}">
		<div class="freight-toolbar">
			<div data-tabs role="group" aria-label="${t("物流应付", "Pagos de logística")}"></div>
			<select class="form-control input-sm" hidden data-payment-state aria-label="${t(
				"付款状态",
				"Estado del pago"
			)}"></select>
			<input class="form-control input-sm" type="search" placeholder="${searchLabel}" aria-label="${searchLabel}">
			<button type="button" class="btn btn-default btn-sm" data-event="import-payment" hidden>${t(
				"批量导入",
				"Importar guías"
			)}</button>
			<button type="button" class="btn btn-primary btn-sm" data-event="new-payment" hidden>${t(
				"新建付款申请",
				"Solicitar pago"
			)}</button>
		</div>
		<div class="freight-info text-muted">
			<span data-tip></span>
			<span data-count aria-live="polite"></span>
		</div>
		<div data-list>${t("正在读取…", "Cargando…")}</div>
		<div data-summary></div>
	</section>`;
	const find = (key) => host.querySelector(key);
	const selected = new Set();
	let tab = "pending",
		data = {},
		busy = false,
		loading = false;
	const checkedRows = () => [...selected].map((i) => data.pending[i]);
	function summary() {
		const rows = checkedRows();
		const totals = new Map();
		for (const row of rows) {
			if (row.currency && row.amount)
				totals.set(
					row.currency,
					(totals.get(row.currency) || 0) + Math.round(Number(row.amount) * 100)
				);
		}
		const count = new Set(rows.map((r) => r.name)).size;
		const label =
			count > 1
				? t("合并申请付款", "Solicitar pago conjunto")
				: t("发起付款申请", "Solicitar pago");
		find("[data-summary]").innerHTML =
			tab === "bills" || !data.can_create || !rows.length
				? ""
				: `<span class="mr-3">${t("已选", "Selección")} ${count} ${t("票", "envíos")} · ${
						rows.length
				  } ${t("项", "conceptos")} · ${esc(
						[...totals].map(([u, v]) => money(v / 100, u)).join(" / ")
				  )}</span>
			${
				count === 1 && !rows[0].historical && !rows[0].arrived
					? action(
							"register",
							0,
							t("部分预付（服务采购）", "Anticipo parcial de servicio")
					  )
					: ""
			}
			<button type="button" class="btn btn-primary btn-sm ml-2" data-event="apply">${label}</button>`;
	}
	const states = {
		unmatched: t("未见付款记录", "Sin registro de pago"),
		claimed: t("已有付款申请", "Pago solicitado"),
		original: t("未付 · 按原单办理", "Pendiente · Usar solicitud original"),
		cleared: t("未付 · 可申请", "Pendiente · Se puede solicitar"),
		requested: t("已申请", "Solicitado"),
		related: t("付款或报销线索", "Posible pago o reembolso"),
		oa_pending: t("钉钉费用审批中", "Gasto en aprobación en DingTalk"),
		oa_claim: t("钉钉已有费用申请", "Gasto solicitado en DingTalk"),
		recorded: t("出纳已登记", "Registrado en tesorería"),
		registered: t("有付款登记", "Pago registrado"),
		bank: t("有出账线索", "Posible cargo bancario"),
		paid: t("银行已付", "Pago bancario verificado"),
		excluded: t("不参与结算", "No liquidable"),
	};
	function pick(i) {
		const row = data.pending[i];
		if (!data.can_create || !row || row.blocked) return "";
		return `<input type="checkbox" data-pick="${i}" aria-label="${esc(
			[row.tracking || row.batch_no || row.name, row.label, row.currency].join(" · ")
		)}" ${selected.has(i) ? "checked" : ""}>`;
	}
	function pendingGroup(indices) {
		const first = indices[0],
			row = data.pending[first],
			span = indices.length;
		const code = row.tracking || row.batch_no || row.name;
		const guide = row.historical ? button("batch", first, code) : "<b>" + esc(code) + "</b>";
		const shared = `<td rowspan="${span}">${guide}${hint(
			row.tracking && (row.batch_no || row.name)
		)}
			${row.historical ? action("batch", first, supportLabel) : ""}</td>
			<td rowspan="${span}">${esc(row.company || t("主体待核实", "Empresa por verificar"))}${hint(
			row.carrier
		)}</td>`;
		return (
			"<tbody>" +
			indices
				.map((i) => {
					const r = data.pending[i];
					const status = r.historical
						? states[r.state] || states.unmatched
						: r.blocked
						? t("核对原付款来源", "Revisar origen del pago")
						: r.arrived
						? t("已到厂", "Recibido")
						: t("未到厂", "Sin recibir");
					const price = r.actual
						? t("已核价", "Verificado")
						: r.historical && t("预估", "Estimado");
					return `<tr>${i === first ? shared : ""}
				<td class="fee-choice"><label>${pick(i)}<span>${esc(
						(es && concepts[r.label]) || r.label
					)}</span></label>${price ? `<small>${price}</small>` : ""}</td>
				<td class="fee-amount">${esc(money(r.amount, r.currency) || t("待核价", "Por definir"))}
					${hint(
						r.quote &&
							r.quote !== r.amount &&
							t("审批价 ", "Cotización ") + money(r.quote, r.quote_currency)
					)}</td>
				<td>${status}${hint(r.reference)}</td>
				<td>${r.reference ? action("batch", i, t("查看原申请", "Ver solicitud")) : ""}
					${
						data.can_create && !r.blocked
							? action("single", i, t("申请付款", "Solicitar pago"))
							: ""
					}</td></tr>`;
				})
				.join("") +
			"</tbody>"
		);
	}
	function bill(row, i) {
		const items = row.lines
			.map((r) =>
				esc(
					[
						r.tracking || r.name,
						r.company,
						(es && concepts[r.label]) || r.label,
						money(r.amount, row.currency),
					]
						.filter(Boolean)
						.join(" · ")
				)
			)
			.join("<br>");
		const next = [];
		if (row.quote) next.push(action("quote", i, t("按账单送选商审批", "Enviar propuesta")));
		if (row.stage === "待验收")
			next.push(action("accept", i, t("服务验收", "Aceptar servicio")));
		if (row.order) next.push(action("pay", i, t("采购应付", "Cuentas por pagar")));
		if (row.can_link) next.push(action("link-shipment", i, t("关联运单", "Vincular guía")));
		if (row.operation && row.view)
			next.push(
				action(
					"operation",
					i,
					row.stage === "待更换凭证"
						? t("更换凭证", "Sustituir comprobante")
						: t("查看付款申请", "Ver solicitud")
				)
			);
		if (row.can_write_cost)
			next.push(action("cost", i, t("确认并回写成本", "Confirmar costos")));
		return [
			(row.operation
				? esc(row.reference || t("物流付款", "Pago de logística"))
				: button("request", i, row.reference)) +
				hint(row.company) +
				(row.mode === "direct"
					? "<div>" + items + "</div>"
					: `<details><summary>${row.lines.length} ${t(
							"项",
							"conceptos"
					  )}</summary>${items}</details>`),
			esc(row.supplier) +
				hint(
					row.operation && row.mode === "monthly"
						? t("合并付款", "Pago conjunto")
						: modes[row.mode]
				),
			esc(money(row.total, row.currency)) +
				hint(
					Number(row.advance)
						? t("约定预付 ", "Anticipo acordado ") + money(row.advance, row.currency)
						: ""
				),
			(row.order ? button("order", i, row.order) : esc(row.operation)) +
				hint(row.invoice) +
				(row.proof_name ? "<br>" + button("operation", i, row.proof_name) : "") +
				(row.proof_only
					? hint(
							t(
								"本单付款凭证 · 原资料保留",
								"Comprobante del pago · Se conserva el original"
							)
					  )
					: ""),
			"<b>" +
				esc(es ? stages[row.stage] || row.stage : row.stage) +
				"</b>" +
				hint(
					row.paid_advance
						? t("已预付 ", "Anticipo ") + money(row.paid_advance, row.advance_currency)
						: ""
				) +
				hint(
					row.outstanding
						? t("未付 ", "Saldo ") + money(row.outstanding, row.account_currency)
						: ""
				) +
				hint(
					row.mode === "direct"
						? t("待关联运单", "Falta vincular guía")
						: row.written
						? t("已回写成本", "Costos registrados")
						: ""
				),
			next.join(" "),
		];
	}
	const transport = {
		EXPRESS: t("快递", "Mensajería"),
		AIR: t("空运", "Aéreo"),
		SEA: t("海运", "Marítimo"),
	};
	const concepts = {
		运费: "Flete",
		当地配送费: "Entrega local",
		海关查验费: "Inspección aduanera",
		港口杂费: "Gastos portuarios",
		其他物流费: "Otros gastos de logística",
		国际快递费: "Mensajería internacional",
		国际空运费: "Flete aéreo",
		国际海运费: "Flete marítimo",
		进口税费: "Impuestos de importación",
		清关费: "Despacho aduanero",
		目的地配送费: "Entrega local",
		快递附加费: "Recargo de envío",
	};
	const tracking = (r) => r.waybill_no || r.container_no || r.sea_bill_no;
	const date = (value) => esc(value?.slice(0, 10));
	const status = (r) => (r.approved ? t("已通过", "Aprobada") : t("未通过", "Sin aprobación"));
	const supportLabel = t("费用与凭证", "Gastos y soportes");
	const references = (row) => [...(row.references || []), ...(row.related || [])];
	function charges(row, selectable = false) {
		return (row.fees || [])
			.map((f) => {
				const i =
					selectable && ["unmatched", "cleared"].includes(f.state)
						? data.pending.findIndex(
								(r) => r.name === "batch:" + row.name && r.key === f.key
						  )
						: -1;
				const state = states[f.state] || "";
				return `<div class="freight-charge"><span>${pick(i)} ${esc(
					(es && concepts[f.label]) || f.label
				)}
				<small>${f.actual ? t("实际", "Real") : t("预估", "Estimado")}</small></span>
				<strong>${esc(money(f.amount, f.currency))}</strong>
				<span class="freight-state ${
					f.state === "paid" ? "paid" : i >= 0 ? "candidate" : ""
				}">${state} ${esc(f.paid_on)}${hint(f.reference)}</span></div>`;
			})
			.join("");
	}
	function historical(row, i) {
		const code = tracking(row);
		return [
			date(row.source_created_at) + hint(transport[row.transport_mode]),
			button("batch", i, code || row.batch_no) +
				hint(!code && t("核算批次", "Lote de costos")),
			esc(row.subsidiary_code) + hint(row.source_creator_name),
			charges(row, true),
			`<span class="indicator-pill ${row.approved ? "green" : "orange"}">${status(
				row
			)}</span>`,
			esc(row.payees?.join(" / ")) +
				references(row)
					.map((ref, j) => `<div>${button("reference-" + j, i, ref)}</div>`)
					.join(""),
			action("batch", i, supportLabel),
		];
	}
	function sourceCards(row, selectedRef) {
		if (!row.documents?.length) return "";
		const active = row.documents.find((d) => d.number === selectedRef) || row.documents[0];
		return row.documents
			.map((d) => {
				const direct = row.references?.includes(d.number);
				const count = direct
					? data.history.filter((r) => r.references?.includes(d.number)).length
					: 0;
				const amount =
					d.amount == null
						? t("原单金额待核实", "Importe por verificar")
						: Number(d.amount).toLocaleString(es ? "es-MX" : "zh-CN", {
								minimumFractionDigits: 2,
								maximumFractionDigits: 6,
						  }) +
						  " " +
						  (d.currency || "");
				const basis = direct
					? t("按费用关联", "Vínculo por gasto") +
					  (count > 1
							? t(" · 清单内共 ", " · En esta lista ") + count + t(" 票", " envíos")
							: "")
					: t("匹配标识", "Coincidencia") + " · " + d.matches.join(" / ");
				const url = d.url?.startsWith("dingtalk://dingtalkclient/page/link?")
					? '<a href="' +
					  esc(d.url) +
					  '">' +
					  t("钉钉原单 ↗", "Ver en DingTalk ↗") +
					  "</a>"
					: "";
				return `<details class="freight-source" ${d === active ? "open" : ""}>
				<summary>${esc(d.number)} <strong><small>${t("原单总额", "Total")}</small> ${esc(
					amount
				)}</strong></summary>
				<div class="freight-source-head"><b>${
					direct
						? t("付款申请", "Solicitud de pago")
						: t("待核对线索", "Posible vínculo")
				}</b>
					<span class="indicator-pill ${d.approved ? "green" : "orange"}">${
					d.approved ? t("审批通过", "Aprobada") : t("审批中", "En revisión")
				}</span>
					<span>${date(d.date)}</span>${url}</div>
				<div>${esc(d.title)}</div>
				${d.payee ? `<div>${t("收款方", "Beneficiario")} · ${esc(d.payee)}</div>` : ""}
				${hint(basis)}
				${d.memo ? `<div class="freight-memo">${esc(d.memo)}</div>` : ""}
			</details>`;
			})
			.join("");
	}
	function reviewControls(row) {
		if (!row.documents?.length) return "";
		return (row.fees || [])
			.map((f, i) => {
				if (!f.review) return "";
				const undo = f.state === "original" || f.state === "cleared";
				const label = [
					(es && concepts[f.label]) || f.label,
					money(f.amount, f.currency),
				].join(" · ");
				const refs = f.review.references;
				const decision =
					f.review.direct || undo
						? hint(
								undo && !f.reference
									? t("已排除全部线索", "Coincidencias descartadas")
									: t("按原单办理", "Usar solicitud original") +
											" · " +
											(f.reference || refs[0])
						  )
						: `<select class="form-control input-sm" aria-label="${t(
								"核对结果",
								"Resultado"
						  )}">
					<option value="">${t(
						"选择对应原单或排除线索",
						"Selecciona la solicitud o descarta las coincidencias"
					)}</option>
					${refs
						.map(
							(a, j) =>
								`<option value="${j}">${t("按原单办理", "Usar solicitud")} · ${esc(
									a
								)}</option>`
						)
						.join("")}
					<option value="new">${t(
						"以上单据均与本费用无关，可另行申请",
						"Ninguna corresponde al gasto. Permitir nueva solicitud"
					)}</option>
				</select>`;
				const details = undo
					? hint([f.reviewed_by, f.reviewed_on].filter(Boolean).join(" · "))
					: "";
				if (!row.can_review)
					return undo
						? details
						: hint(
								t(
									"仅可查看，请由有权限的经办人核对。",
									"Solo lectura. Solicita la revisión al responsable."
								)
						  );
				return `<div class="freight-review" data-review="${i}">
				${row.fees.length > 1 ? "<b>" + esc(label) + "</b>" : ""}${decision}${details}
				<label><input type="checkbox"> ${
					undo
						? t("撤回本项未付确认", "Retirar verificación de este gasto")
						: t(
								"已核对关联单和银行出账，确认本项未付",
								"Verifiqué las solicitudes y los cargos. Este gasto sigue sin pagar."
						  )
				}</label>
				<button type="button" class="it-btn${undo ? "" : " it-primary"}" disabled>${
					undo
						? t("撤回核对", "Retirar verificación")
						: t("转到待结算", "Pasar a Por liquidar")
				}</button>
				<span role="status"></span></div>`;
			})
			.join("");
	}
	function bindReview(rail, row, complete) {
		const dismiss = rail.querySelector("[data-dismiss]");
		rail.addEventListener("cancel", (e) => {
			if (dismiss.disabled) e.preventDefault();
		});
		for (const box of rail.querySelectorAll("[data-review]")) {
			const fee = row.fees[Number(box.dataset.review)];
			const select = box.querySelector("select");
			const check = box.querySelector("input");
			const submit = box.querySelector("button");
			const message = box.querySelector("[role=status]");
			box.onchange = (event) => {
				if (event.target === select) check.checked = false;
				submit.disabled = !check.checked || select?.value === "";
			};
			submit.onclick = async () => {
				if (dismiss.disabled || submit.disabled || !check.checked) return;
				if (
					rail.querySelector('[data-submit="upload"] [type="submit"]')?.disabled ===
					false
				) {
					message.textContent = t(
						"请先保存左侧费用与凭证。",
						"Guarda primero los gastos y soportes."
					);
					return;
				}
				const action = fee.reviewed_on
					? "undo"
					: select?.value === "new"
					? "new"
					: "original";
				const reference =
					action === "original" ? fee.review.references[select?.value ?? 0] : "";
				submit.disabled = dismiss.disabled = true;
				const dock = rail.querySelector(".it-dock");
				dock.inert = true;
				message.textContent = t("保存中…", "Guardando…");
				try {
					await call("review_history", {
						batch: row.name,
						key: fee.key,
						revision: fee.revision,
						action,
						reference,
						confirmed: 1,
					});
					complete(action, fee);
					rail.close();
				} catch {
					message.textContent = t(
						"未能确认结果，请刷新核对费用、原单和付款记录。",
						"Actualiza y verifica los gastos, las solicitudes y los pagos."
					);
				} finally {
					dismiss.disabled = dock.inert = false;
				}
			};
		}
	}
	async function openHistory(row, selectedRef) {
		if (!row) return;
		const path = "/assets/deeplinkerp_branding/";
		busy = true;
		let result;
		try {
			[result] = await Promise.all([
				call("history_files", {
					batch: row.name,
					panel: 1,
					review: references(row).length ? 1 : 0,
				}),
				frappe.require([
					path + "css/transport_desk.css?v=a26431e13cfc&ext=.css",
					path + "js/transport_desk.js?v=3595c42293dc&ext=.js",
					path + "js/transport_adapter.js?v=cda4b35c793f&ext=.js",
				]),
			]);
		} finally {
			busy = false;
		}
		row = result.review || row;
		const meta = [
			[t("运单号", "Guía"), row.waybill_no],
			[t("柜号", "Contenedor"), row.container_no],
			[t("海运提单号", "Conocimiento de embarque"), row.sea_bill_no],
			[t("运输方式", "Transporte"), transport[row.transport_mode]],
			[t("业务主体", "Empresa"), row.subsidiary_code],
			[t("申请人", "Solicitante"), row.source_creator_name],
			[t("申请日期", "Solicitud"), row.source_created_at?.slice(0, 10)],
			[t("物流审批", "Logística"), status(row)],
			[t("核算批次", "Lote de costos"), row.batch_no],
			[t("收款方", "Beneficiario"), row.payees?.join(" / ")],
			[
				t("关联付款审批", "Solicitud de pago"),
				references(row)
					.filter((ref) => !row.documents?.some((d) => d.number === ref))
					.join(" / "),
			],
		].filter(([, v]) => v);
		// The shared editor already displays these files and updates them after a correction.
		const seen = new Set(
			(result.info?.documents || []).filter((d) => !d.reference && d.url).map((d) => d.url)
		);
		const files = result.files
			.map((f) => {
				const key = f.url || f.name;
				if (seen.has(key)) return "";
				seen.add(key);
				if (!/^\/private\/files\/[^/?#\\]+$/.test(f.url))
					return `<div>${esc(f.name)}${hint(t("仅有附件记录", "Solo registro"))}</div>`;
				return `<a href="${esc(f.url)}" download="${esc(f.name)}">${esc(f.name)}</a>`;
			})
			.join("");
		const content = `<div class="dlp-freight-detail"><h4>${t(
			"付款核对",
			"Verificación de pagos"
		)}</h4>
			${sourceCards(row, selectedRef)}
			<h5>${t("本票费用", "Gastos del envío")}</h5>${
			charges(row) ||
			hint(t("本批次暂无可查看的费用。", "No hay costos disponibles para este lote."))
		}
			${reviewControls(row)}
			<p class="text-muted small">${t(
				"实付以银行回单为准。",
				"Verifica el pago con el comprobante bancario."
			)}</p>
			<h5>${t("物流信息", "Datos del envío")}</h5>
			<dl>${meta.map(([label, v]) => `<div><dt>${label}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
			${
				files
					? `<h5>${t(
							"随单附件",
							"Archivos adjuntos"
					  )}</h5><div data-files>${files}</div>`
					: ""
			}</div>`;
		const view = window.InternationalDesk(
			document.createElement("div"),
			{ submitShipment: window.DLPShipmentSubmit },
			es
		);
		let decision;
		const rail = view.payables(
			{
				...result.row,
				company: row.subsidiary_code,
				tracking: tracking(row) || row.batch_no,
			},
			result.info,
			content,
			async (saved) => {
				if (!decision) return saved && refresh();
				const undo = decision.action === "undo";
				await refresh(undo ? "history" : "pending");
				const index = undo
					? data.history?.findIndex((h) => h.name === row.name)
					: data.pending?.findIndex(
							(p) => p.name === "batch:" + row.name && p.key === decision.fee.key
					  );
				if (index >= 0) {
					const target = find(
						'[data-list] [data-event="batch"][data-row="' + index + '"]'
					);
					target?.focus();
					target?.scrollIntoView({ block: "nearest" });
				}
				frappe.show_alert({
					message: undo
						? t("已撤回核对", "Verificación retirada")
						: t("已转到待结算", "Enviado a Por liquidar"),
					indicator: "green",
				});
			}
		);
		if (rail && row.can_review)
			bindReview(rail, row, (action, fee) => {
				decision = { action, fee };
			});
	}
	function render() {
		const entries = data[tab] || [];
		const pendingCount = new Set(data.pending?.map((r) => r.name)).size;
		find("[data-tabs]").innerHTML = Object.keys(tabs)
			.filter((k) => k !== "history" || (data.history_available && !shipment))
			.map((k) => {
				const count = data[k]?.length ?? "";
				const label =
					k === "pending" && count
						? `${pendingCount} ${t("票", "guías")} · ${count} ${t("项", "gastos")}`
						: count + (es || !count ? "" : k === "history" ? " 票" : " 单");
				return `<button type="button" aria-pressed="${tab === k}" data-tab="${k}">${
					tabs[k]
				} <span>${label}</span></button>`;
			})
			.join("");
		find('[data-event="new-payment"]').hidden = !data.can_create || !!shipment || !!close;
		find('[data-event="import-payment"]').hidden = !data.can_create || !!shipment || !!close;
		find("[data-tip]").textContent = {
			pending: t(
				"按费用勾选。同一账单可分批申请，同一运单的同一费用只可申请一次。",
				"Elige los gastos. Puedes solicitar una factura en varias partes, sin repetir un concepto de la misma guía."
			),
			bills: t(
				"付款申请审批通过后，由出纳登记实付。已走服务采购的账单仍按原订单办理。",
				"Tesorería registra el pago tras la aprobación. Las compras de servicio siguen su orden original."
			),
			history: t(
				"点击蓝色审批号核对原单和银行出账。确认未付后，可按费用转入待结算。",
				"Verifica solicitudes y cargos bancarios desde el folio azul. Pasa solo gastos sin pagar a Por liquidar."
			),
		}[tab];
		const headers = {
			pending: [
				t("运单 / 物流单", "Guía / Envío"),
				t("收货公司 / 承运", "Empresa / Transporte"),
				t("费用项目", "Concepto"),
				t("参考金额", "Referencia"),
				t("进度", "Estado"),
				t("操作", "Acciones"),
			],
			bills: [
				t("账单 / 物流明细", "Referencia / Envíos"),
				t("收款方", "Proveedor"),
				t("金额", "Importe"),
				t("付款申请 / 采购单", "Solicitud / Orden"),
				t("状态", "Estado"),
				t("办理", "Acciones"),
			],
			history: [
				t("申请日期", "Fecha"),
				t("运单 / 柜号", "Guía / Contenedor"),
				t("业务主体 / 申请人", "Empresa / Solicitante"),
				t("费用 / 付款状态", "Gastos / Estado del pago"),
				t("物流审批", "Logística"),
				t("收款方 / 关联单号", "Beneficiario / Folio vinculado"),
				t("操作", "Acciones"),
			],
		}[tab];
		const selector = find("[data-payment-state]");
		selector.hidden = tab !== "history";
		const state = selector.hidden ? "" : selector.value;
		const filter = find("input[type=search]").value.trim().toLowerCase();
		const groups = new Map();
		entries.forEach((r, i) => {
			if (state && !paymentStates(r).has(state)) return;
			if (filter && !JSON.stringify(r).toLowerCase().includes(filter)) return;
			const key = tab === "pending" ? r.name : i;
			if (!groups.has(key)) groups.set(key, []);
			groups.get(key).push(i);
		});
		const rows = [...groups.values()]
			.map((indices) => {
				if (tab === "pending") return pendingGroup(indices);
				const i = indices[0];
				const cells = (tab === "bills" ? bill : historical)(entries[i], i);
				return (
					"<tbody><tr>" +
					cells.map((v) => "<td>" + v + "</td>").join("") +
					"</tr></tbody>"
				);
			})
			.join("");
		find("[data-count]").textContent =
			filter || state
				? `${groups.size} / ${tab === "pending" ? pendingCount : entries.length}`
				: "";
		find("[data-list]").innerHTML = rows
			? `<table class="freight-${tab}"><thead>
			<tr>${headers.map((h) => '<th scope="col">' + h + "</th>").join("")}</tr></thead>${rows}</table>`
			: `<div class="text-muted text-center my-5">${
					filter
						? t("没有匹配的记录", "Sin resultados")
						: tab === "pending"
						? t(
								"暂无待结算费用。新物流审批通过后会显示在这里。",
								"Sin gastos pendientes. Los envíos aprobados aparecerán aquí."
						  )
						: t("暂无记录", "Sin registros")
			  }</div>`;
		summary();
	}
	function paymentStates(r) {
		if (!r.approved) return new Set(["rejected"]);
		const statuses = new Set(
			(r.fees || []).map((f) => f.state).filter((k) => k && k !== "excluded")
		);
		return statuses.size ? statuses : new Set(["excluded"]);
	}
	async function showTab(key, keepFilter = false) {
		if (key === "history" && !data.history) {
			data.history = (await call("worklist", { history: 1 })).history;
		}
		if (key !== tab) selected.clear();
		tab = key;
		if (tab === "history") {
			const selector = find("[data-payment-state]");
			const prior = keepFilter ? selector.value : "";
			const options = [];
			for (const [k, label] of Object.entries({
				...states,
				rejected: t("物流未通过", "Envío sin aprobar"),
			})) {
				const count = data.history.filter((r) => paymentStates(r).has(k)).length;
				if (count)
					options.push(
						`<option value="${k}" ${
							prior === k ? "selected" : ""
						}>${label} · ${count}</option>`
					);
			}
			selector.innerHTML =
				`<option value="">${t("全部付款状态", "Todos los pagos")}</option>` +
				options.join("");
		}
		const input = find("input[type=search]");
		input.placeholder =
			key === "history"
				? t("运单、公司、收款方或审批号", "Guía, empresa, beneficiario o folio")
				: searchLabel;
		if (!keepFilter) input.value = "";
		render();
	}
	async function refresh(next) {
		if (loading || (busy && !next)) return;
		const previous = data[tab] && !next ? tab : null;
		const scroll = find("[data-list]").scrollTop;
		loading = true;
		selected.clear();
		find("[data-list]").innerHTML = t("正在读取…", "Cargando…");
		find("[data-summary]").innerHTML = "";
		find("[data-count]").textContent = "";
		try {
			data = await call("worklist", {
				shipment,
				include_history: close || shipment ? 0 : 1,
			});
			await stylesReady;
			const first = data.pending.length
				? "pending"
				: data.bills.length
				? "bills"
				: !close && !shipment && data.history_available
				? "history"
				: "pending";
			const keep =
				previous &&
				(previous === "history" ? data.history_available : data[previous]?.length);
			await showTab(next || (keep ? previous : first), keep);
			if (keep) find("[data-list]").scrollTop = scroll;
		} catch (error) {
			data = {};
			find("[data-list]").textContent = t(
				"读取失败，请刷新重试。",
				"No se pudo cargar. Actualiza la página."
			);
			find("[data-tabs]").innerHTML = "";
			find("[data-tip]").textContent = "";
			if (close) throw error;
		} finally {
			loading = false;
		}
	}
	async function requestPayment(rows, direct = false, operation = "", importing = false) {
		if (!data.can_create || (!direct && !rows.length) || rows.some((r) => r.blocked))
			return false;
		busy = true;
		try {
			const path = "/assets/deeplinkerp_branding/";
			await frappe.require([
				path + "css/operations.css?v=f3da83eace62&ext=.css",
				path + "js/operations.js?v=caa482fc8c62&ext=.js",
			]);
			const problem = !direct && window.DLPOperations.freightProblem(rows, t);
			if (problem) {
				frappe.msgprint(problem);
				return false;
			}
			const combined = new Set(rows.map((r) => r.name)).size > 1;
			const form = new frappe.ui.Dialog({
				title: operation
					? t("关联运单", "Vincular guía")
					: combined
					? t("物流合并付款", "Pago conjunto de logística")
					: t("物流付款", "Pago de logística"),
				size: "extra-large",
				fields: [{ fieldtype: "HTML", fieldname: "payment" }],
			});
			const container = form.fields_dict.payment.$wrapper[0];
			container.classList.add("dlp-operations");
			const support = window.DLPOperations.support(rows, data.history);
			window.DLPOperations(container, operation ? "mine" : "pay", {
				rows,
				support,
				operation,
				importing,
				cancel: () => form.hide(),
				submitted(id) {
					form.hide();
					frappe.show_alert({
						message:
							(operation
								? t("运单已关联 ", "Guía vinculada ")
								: t("已提交付款申请 ", "Solicitud enviada ")) + id,
						indicator: "green",
					});
					return refresh("bills");
				},
			});
			form.show();
			return true;
		} finally {
			busy = false;
		}
	}
	function register() {
		const rows = checkedRows();
		const many = new Set(rows.map((r) => r.name)).size > 1;
		const units = new Set(rows.map((r) => r.currency).filter(Boolean));
		const arrived = rows.every((r) => r.arrived);
		if (units.size > 1 || new Set(rows.map((r) => r.company)).size > 1 || (many && !arrived))
			return frappe.msgprint(
				t(
					"请按收货公司、币种分开核对。多票月结请先逐票确认到厂。",
					"Separa por empresa y moneda. Para agrupar guías confirma todas las entregas."
				)
			);
		const choices = many ? ["monthly"] : arrived ? ["delivery", "monthly"] : ["advance"];
		const field = (fieldname, fieldtype, label, options, value) => ({
			fieldname,
			fieldtype,
			label,
			options,
			default: value,
			reqd: 1,
		});
		const amountFields = rows.map((r, i) =>
			field(
				"amount_" + i,
				"Currency",
				esc((r.tracking || r.name) + " · " + r.label),
				"currency",
				r.amount
			)
		);
		const form = new frappe.ui.Dialog({
			title: t("核对物流账单", "Verificar factura de logística"),
			size: "large",
			fields: [
				field("company", "Link", t("签约付款公司", "Empresa pagadora"), "Company"),
				field(
					"supplier",
					"Link",
					t("收款方（按合同或账单）", "Proveedor según factura"),
					"Supplier"
				),
				field(
					"reference",
					"Data",
					t("账单号或预付依据编号", "Referencia de factura o anticipo")
				),
				field("acceptor", "Link", t("服务验收人", "Responsable de aceptación"), "User"),
				{ fieldtype: "Column Break" },
				field(
					"mode",
					"Select",
					t("结算方式", "Modalidad"),
					choices.map((value) => ({ label: modes[value], value })),
					choices[0]
				),
				field("currency", "Link", t("币种", "Moneda"), "Currency", [...units][0]),
				field(
					"due_date",
					"Date",
					t("约定服务日期", "Fecha del servicio"),
					undefined,
					frappe.datetime.get_today()
				),
				...(!arrived
					? [
							field(
								"advance",
								"Currency",
								t("约定预付款", "Anticipo acordado"),
								"currency"
							),
					  ]
					: []),
				{
					fieldtype: "Section Break",
					label: t("逐项核对未税金额", "Verifica los importes netos"),
				},
				...amountFields,
				{ fieldtype: "HTML", fieldname: "total" },
				field(
					"checked",
					"Check",
					t(
						"已核对原账单、钉钉付款申请和银行回单，确认未重复申请",
						"Revisé facturas, solicitudes y comprobantes bancarios. No hay duplicados."
					)
				),
			],
			primary_action_label: t("提交结算申请", "Enviar solicitud"),
			async primary_action(v) {
				if (busy) return;
				busy = true;
				form.disable_primary_action();
				try {
					const lines = rows.map((r, i) => ({
						name: r.name,
						key: r.key,
						revision: r.revision,
						amount: String(v["amount_" + i]),
					}));
					const {
						company,
						supplier,
						currency,
						reference,
						mode,
						acceptor,
						due_date,
						checked,
					} = v;
					const contract = await globalThis.DLPPurchaseContracts?.ask();
					if (contract === null) return;
					await call("register", {
						...(contract ? { contract } : {}),
						company,
						supplier,
						currency,
						reference,
						mode,
						acceptor,
						due_date,
						checked,
						lines: JSON.stringify(lines),
						advance: String(v.advance || 0),
					});
					form.hide();
					frappe.show_alert({
						message: t("已提交服务采购审批", "Solicitud de servicio enviada"),
						indicator: "green",
					});
					await refresh("bills");
				} finally {
					busy = false;
					form.enable_primary_action();
				}
			},
		});
		function updateTotal() {
			const sum = amountFields.reduce(
				(acc, f) => acc + Math.round((Number(form.get_value(f.fieldname)) || 0) * 100),
				0
			);
			form.fields_dict.total.$wrapper.text(
				t("合计 ", "Total ") + money(sum / 100, form.get_value("currency"))
			);
		}
		// Frappe applies Link and Currency defaults asynchronously after constructing the dialog.
		form.on_page_show = updateTotal;
		form.$wrapper.on("change input awesomplete-selectcomplete", updateTotal);
		form.show();
	}
	find("[data-payment-state]").onchange = find("input[type=search]").oninput = () => {
		if (!loading && data.pending) {
			selected.clear();
			render();
		}
	};
	host.onchange = (e) => {
		if (e.target.dataset.pick == null) return;
		const i = Number(e.target.dataset.pick);
		if (e.target.checked) selected.add(i);
		else selected.delete(i);
		summary();
	};
	host.onclick = async (event) => {
		const el = event.target.closest("button");
		if (!el || busy || loading) return;
		if (el.dataset.tab) {
			loading = true;
			try {
				await showTab(el.dataset.tab);
			} finally {
				loading = false;
			}
			return;
		}
		const kind = el.dataset.event;
		if (!kind) return;
		if (kind === "new-payment") return requestPayment([], true);
		if (kind === "import-payment") return requestPayment([], true, "", true);
		if (kind === "apply") return requestPayment(checkedRows());
		if (kind === "register") return register();
		const r = data[tab][Number(el.dataset.row)];
		if (!r) return;
		if (kind === "link-shipment" && r.can_link) return requestPayment([], true, r.operation);
		if (kind === "single") return requestPayment([r]);
		if (kind === "quote" || kind === "cost") {
			const message =
				kind === "quote"
					? t("按核对金额送选商审批？", "¿Enviar esta propuesta a aprobación?")
					: t(
							"已核对凭证，按结清账单回写各票实际成本？",
							"¿Confirmas los soportes y el costo real de cada guía?"
					  );
			return frappe.confirm(message, async () => {
				if (busy) return;
				busy = true;
				el.disabled = true;
				try {
					if (kind === "cost")
						await call(
							"write_cost",
							r.operation
								? { operation: r.operation }
								: { invoice: r.invoice, order: r.order }
						);
					else await call("submit_quote", { request: r.request });
					await refresh("bills");
				} finally {
					busy = false;
					el.disabled = false;
				}
			});
		}
		if (kind.startsWith("reference-"))
			return openHistory(r, references(r)[Number(kind.slice(10))]);
		if (kind === "batch")
			return openHistory(
				r.historical ? data.history.find((h) => "batch:" + h.name === r.name) : r,
				r.reference
			);
		close?.();
		if (kind === "operation")
			return frappe.set_route("operations-" + r.view, { freight_operation: r.operation });
		if (kind === "order") return frappe.set_route("Form", "Purchase Order", r.order);
		if (kind === "accept") return frappe.set_route("procurement-services", "order", r.order);
		if (kind === "request") return frappe.set_route("procurement-services", r.request);
		if (kind === "pay") {
			if (openPayment) return openPayment(r.order);
			frappe.route_options = { project_order: r.order };
			return frappe.set_route("purchase-payables");
		}
	};
	return {
		refresh,
		applyFreight() {
			return requestPayment(
				data.pending.filter((r) => r.key === "bill" && r.name === shipment)
			);
		},
	};
};
