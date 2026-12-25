// Select only the reviewed node. A later step of the same application must be selected afresh.
function approvalKey(row) {
	return JSON.stringify([row.mode, row.name, row.revision, row.oa_task, row.oa_proxy_for]);
}

function approvalSelection(desk, rows) {
	const chosen = desk.chosen;
	desk.visibleApprovals = rows;
	const all = desk.root.querySelector("[data-select-visible]");
	const n = rows.filter((r) => chosen.has(r.key)).length;
	all.disabled = !rows.length;
	all.checked = n > 0 && n === rows.length;
	all.indeterminate = n > 0 && n < rows.length;
	desk.root.querySelector("[data-review-batch]").hidden = !chosen.size;
	const submit = desk.root.querySelector('[data-act="review_batch"]');
	submit.disabled = !chosen.size;
	submit.textContent = t("核对所选", "Revisar") + " (" + chosen.size + ")";
	const hidden = chosen.size - n;
	desk.root.querySelector("[data-review-hidden]").textContent = hidden
		? t("含筛选外 " + hidden + " 张", "Incluye " + hidden + " fuera del filtro")
		: "";
}

function bindApprovalSelection(desk) {
	desk.chosen = new Set(desk.inbox.filter((r) => desk.chosen?.has(r.key)).map((r) => r.key));
	const list = desk.root.querySelector("[data-review-list]");
	list.onchange = (e) => {
		const key = e.target.dataset.reviewCheck;
		if (!key) return;
		if (e.target.checked) desk.chosen.add(key);
		else desk.chosen.delete(key);
		approvalSelection(desk, desk.visibleApprovals);
	};
	desk.root.querySelector("[data-select-visible]").onchange = (e) => {
		for (const row of desk.visibleApprovals) {
			if (e.target.checked) desk.chosen.add(row.key);
			else desk.chosen.delete(row.key);
		}
		for (const el of list.querySelectorAll("[data-review-check]"))
			el.checked = e.target.checked;
		approvalSelection(desk, desk.visibleApprovals);
	};
	desk.root.querySelector("[data-review-clear]").onclick = () => {
		desk.chosen.clear();
		for (const el of list.querySelectorAll("[data-review-check]")) el.checked = false;
		approvalSelection(desk, desk.visibleApprovals);
	};
}

// Each operation below uses the original action and its own transaction and version check.
async function prepareApproval(row) {
	const { name, mode, revision } = row;
	if (mode === "ledger_oa") {
		const data = await groupApi("procurement_oa_review.get_review", { name }, "GET");
		if (
			!revision ||
			data.row?.source_version !== revision ||
			data.state !== "ready" ||
			!data.revision ||
			data.row?.oa_task !== row.oa_task ||
			(data.row.oa_proxy_for || "") !== (row.oa_proxy_for || "")
		)
			return;
		return {
			facts:
				esc([row.oa_node, row.oa_proxy_for].filter(Boolean).join(" · ")) +
				" " +
				money(data.row.requested_amount, data.row.currency) +
				lineTable({
					source_type: "OA",
					ding_stage: "comparison",
					lines: data.row.item_preview,
				}),
			send: (reason) =>
				groupApi("procurement_oa_review.decide", {
					name,
					revision: data.revision,
					decision: "agree",
					reason,
				}),
		};
	}
	if (revision == null) return;
	if (mode === "acceptance") {
		const doc = await groupApi("procurement_acceptance.review", { name }, "GET");
		if (doc.name !== name || doc.revision !== revision) return;
		return {
			facts: receiptFacts(doc),
			send: () =>
				groupApi("procurement_acceptance.decide", { name, revision, action: "approve" }),
		};
	}
	if (mode === "demand-review") {
		const doc = await groupApi("procurement_demand_approval.get_review", { name }, "GET");
		if (
			!doc.can_decide_demand ||
			doc.name !== name ||
			doc.demand_approval?.revision !== revision
		)
			return;
		return {
			facts: approvalDemandLines(doc),
			send: () =>
				groupApi("procurement_demand_approval.decide", {
					name,
					revision,
					decision: "Approved",
				}),
		};
	}
	if (mode === "maquila") {
		const { rows } = await groupApi("maquila_requests.queue", { review: name }, "GET");
		const item = rows.find((r) => r.name === name && r.can_review);
		if (item?.modified !== revision) return;
		return {
			facts: esc(item.supplier) + " · " + money(item.amount, item.application?.currency),
			send: () =>
				groupApi("maquila_requests.review", { name, revision, decision: "Approved" }),
		};
	}
	if (mode === "internal") {
		const data = await groupApi("procurement_agency.view", { name });
		if (!data.can_confirm || data.quote.v !== revision) return;
		return {
			facts: agencyQuote(data.quote, data),
			send: () =>
				groupApi("procurement_agency.confirm", { name, version: revision, accept: 1 }),
		};
	}
	if (mode === "review" || mode === "selection") {
		const native = mode === "selection";
		const doc = native
			? await api("get_request", { name }, "GET")
			: await groupApi("procurement_group.progress", { name, view: "review" }, "GET");
		if (
			doc.name !== name ||
			doc.submission_id !== revision ||
			!(native ? doc.actions.includes("decide_selection") : doc.can_decide)
		)
			return;
		const chosen = selectedPicks(doc);
		if (!chosen.length || selectedLineCount(chosen) !== doc.lines.length) return;
		const monthly = chosen.find((c) => c.offer.monthly)?.offer;
		const args = { name, submission_id: revision, decision: "Approve" };
		const checks = [];
		if (row.creates_orders)
			checks.push(t("批准后生成采购订单草稿", "Generar borradores de órdenes al aprobar"));
		if (monthly)
			checks.push(
				t(
					"已核对合同价、原件版本、服务期、付款条件及可用额度",
					"Verifiqué tarifa, versión, periodo, condiciones y saldo"
				)
			);
		const facts =
			doc.service || monthly
				? decisionSection({ ...doc, actions: [] }, chosen) +
				  (monthly ? monthlyFacts(monthly, "") : "")
				: goodsReview(doc, chosen);
		return {
			special: checks.join(" · "),
			facts,
			send: () =>
				!doc.group_request
					? api("decide_selection", args, "POST")
					: groupApi("procurement_group.decide", {
							...args,
							...(monthly ? { confirm_contract: 1 } : {}),
					  }),
		};
	}
}

async function reviewBatch(desk) {
	const rows = desk.inbox.filter((row) => desk.chosen.has(row.key));
	if (!rows.length || desk.busy) return;
	const hasProxy = rows.some((row) => row.oa_proxy_for);
	let closed = false,
		sent = false;
	const dialog = new frappe.ui.Dialog({
		title: t("核对采购审批", "Revisar aprobaciones"),
		size: "large",
		fields: [
			...(hasProxy
				? [
						{
							fieldtype: "Small Text",
							fieldname: "reason",
							label: t("统一代审原因", "Motivo común de la suplencia"),
						},
				  ]
				: []),
			{ fieldtype: "HTML", fieldname: "context" },
		],
		onhide() {
			closed = true;
		},
		primary_action_label: t("通过所选", "Aprobar selección"),
		async primary_action(values) {
			if (sent || closed || !ready) return;
			const pending = [];
			for (const [i, item] of entries.entries()) {
				if (!item || !field("include", i).checked) continue;
				const row = rows[i];
				const reason = row.oa_proxy_for
					? field("reason", i).value.trim() || (values.reason || "").trim()
					: "";
				if (row.oa_proxy_for && (!reason || reason.length > 800))
					return dialog.set_alert(
						esc(row.folio) +
							" · " +
							t(
								"请填写代审原因，最多 800 字。",
								"Indica el motivo, hasta 800 caracteres."
							),
						"warning"
					);
				if (item.special && !field("confirm", i).checked)
					return dialog.set_alert(
						esc(row.folio) +
							" · " +
							t(
								"请确认特殊事项或取消勾选。",
								"Confirma la condición o desmarca la solicitud."
							),
						"warning"
					);
				pending.push({ row, item, reason });
			}
			if (!pending.length)
				return dialog.set_alert(
					t("请选择要通过的单据。", "Selecciona una solicitud."),
					"warning"
				);
			sent = true;
			lock(true);
			desk.busy = true;
			const included = new Set(pending.map((p) => p.row));
			const results = rows.flatMap((r, i) =>
				included.has(r) ? [] : [[r, entries[i] ? "removed" : "unavailable"]]
			);
			for (const row of rows) desk.chosen.delete(row.key);
			try {
				for (const { row, item, reason } of pending) {
					let status;
					try {
						const data = await item.send(reason);
						status =
							row.mode === "ledger_oa"
								? data.state
								: data?.status === "Reconcile"
								? "reconcile"
								: "confirmed";
					} catch {
						status = "checking";
					}
					results.push([row, status]);
				}
			} finally {
				desk.busy = false;
				dialog.hide();
			}
			desk.batchResults = results;
			if (frappe.get_route()[0] === route) await desk.show();
		},
	});
	const body = dialog.fields_dict.context.$wrapper;
	const field = (k, i) => body[0].querySelector("[data-" + k + '="' + i + '"]');
	const lock = (flag) => dialog.get_primary_btn().prop("disabled", flag);
	const entries = [];
	let ready = false;
	body.html(notice(loading));
	dialog.show();
	lock(true);
	for (const row of rows) {
		if (closed) return;
		try {
			entries.push(await prepareApproval(row));
		} catch {
			entries.push(null);
		}
	}
	if (closed) return;
	body.html(
		`<div class="dlp-sourcing src-batch">${rows
			.map((row, i) => {
				const item = entries[i];
				return `<div class="src-batch-row"><label><input type="checkbox" data-include="${i}" ${
					item ? "checked" : "disabled"
				}>
			<b>${esc(row.folio)}</b> · ${esc(row.stage)} · ${esc(row.who)}</label><div>${esc(row.title)}</div>
			${
				item
					? item.facts || ""
					: notice(
							t(
								"无法核对当前节点，请刷新后单独处理。",
								"No se pudo verificar el paso. Actualiza y revisa por separado."
							)
					  )
			}
			${
				item?.special
					? `<label><input type="checkbox" data-confirm="${i}"> ${esc(
							item.special
					  )}</label>`
					: ""
			}
			${
				item && row.oa_proxy_for
					? `<input data-reason="${i}" class="form-control input-sm" maxlength="800" placeholder="${t(
							"单独填写可覆盖统一代审原因",
							"Motivo individual (opcional)"
					  )}">`
					: ""
			}</div>`;
			})
			.join("")}</div>`
	);
	ready = entries.some(Boolean);
	lock(!ready);
}

function batchSummary(desk) {
	if (!desk.batchResults) return "";
	const results = desk.batchResults;
	desk.batchResults = null;
	const failed = results.filter(([, s]) => s !== "confirmed");
	const labels = {
		reconcile: t("请财务核对已有应付或差额", "Revisar facturas o diferencias"),
		removed: t("已移出", "Excluida"),
		changed: t("节点已变化", "Paso modificado"),
		rejected: t("钉钉未接受", "DingTalk rechazó la operación"),
		unavailable: t("未提交", "No enviada"),
	};
	return `<div role="status" class="src-facts"><b>${t("已通过", "Aprobadas")} ${
		results.length - failed.length
	} / ${results.length}</b>
		${failed
			.map(
				([r, s]) =>
					`<span>${esc(r.folio)} · ${
						labels[s] ||
						t(
							"待核实，请查看原单，勿重复提交",
							"Por verificar. Consulta el original y no reenvíes."
						)
					}</span>`
			)
			.join("")}</div>`;
}

function receiptFacts(doc) {
	const lines = doc.lines.map(
		(l) => `<tr><td>${esc(l.item_name)}<small class="d-block">${esc(l.item_code)}</small></td>
		<td class="src-num">${esc(l.qty)} ${esc(l.uom)}</td><td class="src-num">${money(
			l.amount,
			doc.currency
		)}</td></tr>`
	);
	return (
		`<div class="src-facts"><b>${esc(doc.unit)}</b><span>${esc(doc.date)}</span>${
			doc.buyer
				? `<span>${t("采购 BU", "Unidad de compras")} · ${esc(doc.buyer)}</span>`
				: ""
		}
		<b>${money(doc.total, doc.currency)}</b></div>${doc.report ? `<p>${esc(doc.report)}</p>` : ""}` +
		table(
			[
				t("物料 / 服务", "Artículo / Servicio"),
				t("本批验收", "Aceptado"),
				t("未税金额", "Importe neto"),
			],
			lines
		)
	);
}

async function acceptanceDetail(desk, row, revision) {
	const doc = await groupApi("procurement_acceptance.review", { name: row.name }, "GET");
	if (desk.revision !== revision) return;
	if (doc.revision !== row.revision) return (desk.reviewRoot.innerHTML = retryRead());
	desk.doc = doc;
	desk.reviewRoot.innerHTML = `<div class="src-bar">${badge(
		row.stage,
		"orange"
	)}<div class="src-actions">
		${button("receipt_return", t("退回", "Devolver"))}${button(
		"receipt_approve",
		t("通过验收", "Aprobar recepción"),
		{ primary: true }
	)}
		</div></div><h2>${esc(doc.supplier)}</h2><div>${esc(doc.order)} · ${esc(doc.receipt)}</div>
		${procurementTrack(
			{ ...row, ...doc, batch_status: "Pending" },
			{
				order: { done: true },
				receipt: { done: true, state: t("本批已验收", "Lote recibido") },
				unit: { active: true, state: t("待审批", "Pendiente") },
			}
		)}${receiptFacts(doc)}`;
}

function decideReceipt(desk, act) {
	const { name, revision } = desk.doc,
		back = act === "receipt_return";
	formAction(
		back
			? t("退回验收", "Devolver recepción")
			: t("通过后生成本批应付草稿", "Generar borrador de factura de esta recepción"),
		back
			? [
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: t("退回原因", "Motivo"),
						reqd: 1,
					},
			  ]
			: [],
		t("确认", "Confirmar"),
		async (values) => {
			const result = await groupApi("procurement_acceptance.decide", {
				name,
				revision,
				action: back ? "return" : "approve",
				reason: values.reason || "",
			});
			if (result.status === "Reconcile")
				frappe.msgprint(
					t(
						"请财务核对已有应付或跨公司差额。",
						"Revisa las facturas o diferencias entre empresas."
					)
				);
			await desk.show();
		}
	);
}

function fulfilmentDetails(orders, service, link = nativeLink) {
	return orders
		.map((o) => {
			const f = o.receiving;
			const received = f.lines
				.map(
					(l) =>
						`<span>${esc(l.item_code)} · ${
							service ? t("已验收", "Aceptado") : t("已入库", "Recibido")
						} ${esc(l.received)} / ${esc(l.qty)} ${esc(l.uom)}</span>`
				)
				.join("");
			return `<div class="src-batch-row"><strong>${link("Purchase Order", o.name)} · ${esc(
				o.supplier
			)}</strong>
		${
			f.trade_payable
				? button("trade_payable", t("采购应付", "Cuentas por pagar"), { key: o.name })
				: ""
		}
		${f.held ? badge(t("待补合同资料", "Falta el contrato"), "orange") : ""}
		${f.shipments
			.map(
				(s) =>
					`<span>${t("物流", "Logística")} · ${esc(s.tracking || s.name)} · ${esc(
						s.stage
					)}</span>`
			)
			.join("")}
		${
			f.lines.length > 10
				? `<details><summary>${quantitySummary(f.lines)} · ${t(
						"已入库",
						"Recibido"
				  )} ${quantitySummary(f.lines, "received")}</summary>${received}</details>`
				: received
		}
		${f.batches
			.map(
				(b) => `<span>${link("Purchase Receipt", b.receipt)} · ${esc(b.unit)} · ${esc(
					batchState(b.status)
				)} ${esc(b.reason || "")}
			${b.invoice ? link("Purchase Invoice", b.invoice) + " · " + invoiceProgress(b) : ""}</span>`
			)
			.join("")}
		${
			f.advance
				? `<span>${t("订单预付", "Anticipo")} · ${money(f.advance, o.currency)}</span>`
				: ""
		}</div>`;
		})
		.join("");
}

function invoiceProgress(batch) {
	if (!batch.posted) return t("应付草稿", "Borrador");
	if (batch.balance == null) return t("已入账", "Registrada");
	if (batch.balance === 0) return t("已结清", "Liquidada");
	if (batch.balance < 0) return batchState("Reconcile");
	return t("待付", "Por pagar") + " " + money(batch.balance, batch.currency);
}
