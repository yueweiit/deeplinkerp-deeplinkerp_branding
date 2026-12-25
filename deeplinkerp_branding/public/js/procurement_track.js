/* One nine-stage timeline for the procurement desks and native purchase documents. */
(function (root) {
	"use strict";
	if (root.DeepLinkPurchaseTrack) return;
	root.frappe?.dom?.set_style?.(`.src-flow {
	container-type: inline-size; color: var(--text-color); padding: 12px 16px;
	border: var(--dlp-cell-rule, 1px solid var(--border-color)); border-radius: var(--border-radius); background: var(--card-bg);
}
.src-flow ol { display: grid; grid-template-columns: repeat(9, minmax(0, 1fr)); padding: 0; margin: 0; list-style: none; }
.src-flow li { min-width: 0; margin: 0; color: var(--text-muted); line-height: 1.45; overflow-wrap: anywhere; }
.src-flow li > div { display: flex; align-items: center; gap: 7px; min-height: 22px; }
.src-flow li:not(:last-child) > div::after {
	content: ""; height: 1px; background: var(--dark-border-color); flex: 1; margin-right: 8px;
}
.src-flow li > div span {
	display: grid; place-items: center; width: 21px; height: 21px; flex: none; border-radius: 50%;
	font-size: var(--text-xs); font-weight: 600; background: var(--control-bg);
}
.src-flow li b { font-size: var(--text-base); font-weight: 550; text-wrap: balance; }
.src-flow li .src-step { padding:0; background:transparent; border:0; line-height:inherit; color:var(--blue-600); cursor:pointer; }
.src-flow li .src-step:is(:hover,:focus-visible) { text-decoration:underline; text-underline-offset:3px; }
.src-flow li > :is(strong,span,time) { display: block; margin: 3px 6px 0 28px; font-size: var(--text-sm); }
.src-flow li > time { font-size: var(--text-xs); font-variant-numeric: tabular-nums; color: var(--text-muted); }
.src-flow .is-done { color: var(--text-color); }
.src-flow .is-done > div span { color: var(--green-700); background: var(--green-100); }
.src-flow .is-active { color: var(--text-color); --flow-color: var(--blue-600); }
.src-flow .is-returned { color: var(--text-color); --flow-color: var(--red-600); }
.src-flow :is(.is-active,.is-returned) > div span { color: white; background: var(--flow-color); }
.src-flow li strong { color: var(--flow-color, var(--text-color)); font-weight: 550; }
.src-flow li:is(.is-active,.is-returned) b { color: var(--flow-color); }
.src-flow > .src-batch-row { border-top: 1px solid var(--border-color); margin-top: 10px; padding-bottom: 0; }
.src-flow > p { color: var(--text-color); font-size: var(--text-sm); margin: 10px 0 0; overflow-wrap: anywhere; }
@container (min-width: 1024px) {
	.src-flow li { position: relative; text-align: center; }
	.src-flow li > div { flex-direction: column; }
	.src-flow li > :is(strong,span,time) { margin-inline: 3px; }
	.src-flow li:not(:last-child) > div::after {
		position: absolute; top: 10px; left: calc(50% + 16px); width: calc(100% - 32px);
	}
	.src-flow li.is-done > div::after { background: var(--green-500); }
}
@container (width < 1024px) {
	.src-flow ol { grid-template-columns: repeat(3, minmax(0, 1fr)); row-gap: 14px; }
	.src-flow li:nth-child(3n) > div::after { display: none; }
}
@container (width < 540px) {
	.src-flow ol { grid-template-columns: minmax(0,1fr); row-gap: 0; }
	.src-flow li { position: relative; display: flex; align-items: center; flex-wrap: wrap; gap: 0 8px; }
	.src-flow li:not(:last-child) { padding-bottom: 10px; }
	.src-flow li:not(:last-child) > div::after {
		display: block; position: absolute; top: 23px; bottom: 1px; left: 10px; height: auto; width: 1px;
	}
	.src-flow li > :is(strong,span,time) { margin: 0; }
	.src-flow li > time { flex-basis: 100%; margin-left: 28px; }
}

.src-flow dlp-flow-comments { display:flex; gap:8px; justify-content:space-between; align-items:center; margin-bottom:12px; font-size:var(--text-sm); font-weight:550; }
.src-flow .dpt-marker { position:relative; flex:none; }
.src-flow .dpt-count { position:absolute; z-index:1; width:max-content; top:-7px; left:15px; display:grid; place-items:center;
	border:2px solid var(--card-bg); border-radius:20px; min-width:20px; height:20px; padding:0 4px;
	font-size:11px; font-weight:600; line-height:1; background:var(--blue-600); color:#fff; cursor:pointer; }
.src-flow .dpt-count:is(:hover,:focus-visible) { background:var(--blue-800); }
@container (width < 1024px) {
	.src-flow .dpt-marker:has(.dpt-count) { margin-right:24px; }
}
.src-flow .dpt-comment { display:inline-flex; gap:5px; align-items:center; font-size:var(--text-sm); padding:4px 8px; color:var(--text-color); background:var(--control-bg); border:0; border-radius:6px; }
.src-flow .dpt-comment small:empty { display:none; }
.src-flow .dpt-comment small { font-size:inherit; font-variant-numeric:tabular-nums; }
.src-flow .dpt-comment:is(:hover,:focus-visible), .src-flow .dpt-comment.has-messages { color:var(--blue-600); background:var(--blue-50); }
.src-flow .dpt-comment svg { width:14px; height:14px; }
.dpt-order { margin:var(--margin-sm) 0; min-width:0; }
.dpt-order .dpt-status { display:flex; align-items:center; flex-wrap:wrap; gap:6px 16px; padding-top:10px; margin-top:10px; border-top:1px solid var(--border-color); font-size:var(--text-sm); }
.dpt-order .dpt-status + .dpt-status { padding-top:2px; margin-top:4px; border:0; }
.dpt-order .dpt-status a { color:var(--blue-600); }
.dpt-order .dpt-status small { color:var(--text-muted); font-size:var(--text-sm); }
.dpt-order .dpt-status .dlp-po-ref { display:inline-flex; gap:6px; align-items:center; }
`);
	root.DeepLinkPurchaseTrack = (t, esc) => {
		const labels = (service) => [
			["request", t("采购需求", "Solicitud de compra")],
			["review", t("需求审批", "Aprobación de solicitud")],
			["quote", t("报价选商", "Cotización y selección")],
			["order", t("采购订单", "Orden de compra")],
			[
				"receipt",
				service ? t("服务验收", "Aceptación del servicio") : t("入库／验收", "Recepción"),
			],
			["unit", t("BU 负责人审批", "Aprobación de la unidad")],
			["draft", t("自动生成应付草稿", "Borrador automático de factura")],
			["posting", t("财务确认入账", "Registro contable")],
			["payment", t("付款", "Pago")],
		];
		function flowEvent(fact, role = "") {
			const stamp = fact?.at ? String(fact.at).slice(0, 16).replace("T", " ") : "";
			return (
				(fact?.name ? `<span>${role}${esc(fact.name)}</span>` : "") +
				(stamp ? `<time>${esc(stamp)}</time>` : "")
			);
		}

		function batchState(status) {
			return {
				Pending: t("待审批", "Pendiente"),
				Returned: t("已退回", "Devuelta"),
				Approved: t("已通过", "Aprobada"),
				Unlinked: t("待关联物流入库", "Vincular recepción logística"),
				Unassigned: t("待补承担 BU", "Falta unidad"),
				Reconcile: t("待财务核对", "En revisión"),
			}[status];
		}

		function fulfilmentSteps(orders, service, orderCount) {
			const facts = orders.map((o) => o.receiving);
			if (facts.some((f) => f.docstatus === 0 || f.docstatus === 2)) {
				const draft =
					orders.length === orderCount && facts.every((f) => f.docstatus === 0);
				return {
					order: {
						active: draft,
						state: draft
							? t("草稿 · 待提交", "Borrador · Por enviar")
							: t("请查看各订单", "Consulta cada orden"),
					},
				};
			}
			const batches = facts.flatMap((f) => f.batches);
			const lines = facts.flatMap((f) => f.lines);
			const steps = {};
			// A carrier signature or an advance is not a receipt. A settled batch may still be a partial delivery.
			const quantities = orders.length === orderCount && facts.every((f) => f.lines.length);
			const received = quantities && lines.every((l) => Number(l.received) >= Number(l.qty));
			const partial = lines.some((l) => l.received > 0);
			if (quantities)
				steps.receipt = {
					done: received,
					state: received
						? service
							? t("已验收", "Aceptado")
							: t("已入库", "Recibido")
						: partial
						? service
							? t("部分验收", "Aceptación parcial")
							: t("部分入库", "Recepción parcial")
						: service
						? t("待验收", "Por aceptar")
						: t("待入库", "Por recibir"),
				};
			const covered = received && facts.every((f) => f.batches.length && !f.batches_partial);
			const approved = batches.filter((b) => b.status === "Approved");
			const invoices = approved.filter((b) => b.invoice);
			const posted = invoices.filter((b) => b.posted);
			const settled = posted.filter((b) => b.balance === 0);
			function batchProgress(rows, label) {
				const done = covered && rows.length === batches.length;
				const count = t(
					`${rows.length} 批`,
					`${rows.length} lote${rows.length === 1 ? "" : "s"}`
				);
				return { done, state: !rows.length ? "" : done ? label : `${label} · ${count}` };
			}
			steps.unit = batchProgress(approved, batchState("Approved"));
			steps.draft = batchProgress(invoices, t("已生成", "Generado"));
			steps.posting = batchProgress(posted, t("已入账", "Registrada"));
			steps.payment = batchProgress(settled, t("已结清", "Liquidada"));
			const pending = ["Returned", "Unlinked", "Unassigned", "Pending"].find((s) =>
				batches.some((b) => b.status === s)
			);
			const due = posted.some((b) => b.balance > 0);
			if (pending)
				steps.unit = {
					active: true,
					returned: pending === "Returned",
					state: batchState(pending),
				};
			else if (
				batches.some((b) => b.status === "Reconcile") ||
				posted.some((b) => b.balance < 0)
			)
				steps.posting = { active: true, state: batchState("Reconcile") };
			else if (invoices.length > posted.length)
				steps.posting = { active: true, state: t("待入账", "Por registrar") };
			else if (due)
				steps.payment = {
					active: true,
					state: facts.some((f) => f.held && f.batches.some((b) => b.balance > 0))
						? t("待补合同资料", "Falta el contrato")
						: t("待付", "Por pagar"),
				};
			else if (
				steps.receipt &&
				!received &&
				!facts.some((f) => ["Closed", "On Hold"].includes(f.order_status))
			)
				steps.receipt.active = true;
			return steps;
		}

		function button(kind, name, step, label, service = false) {
			const title = t("流程评论", "Comentarios del proceso");
			return `<button type="button" class="dpt-comment" data-discuss="${esc(
				kind
			)}" data-source="${esc(name)}"
				data-service="${service ? 1 : 0}" title="${esc(title)}" aria-label="${esc(
				title
			)}" aria-haspopup="dialog">
				<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.35" aria-hidden="true"><path d="M3 2.5h10a1.5 1.5 0 0 1 1.5 1.5v6a1.5 1.5 0 0 1-1.5 1.5H7l-4.5 2.3v-2.4a1.5 1.5 0 0 1-1-1.4V4A1.5 1.5 0 0 1 3 2.5Z"/><path d="M5 6h6M5 8.5h4"/></svg>
				${title}<small></small></button>`;
		}

		function bar(kindName, name, service, steps, node, detail = "") {
			const progress = labels(service).map(([key, label], i) => {
				const { active, returned, done, state, extra, fact } = steps[key] || {};
				const kind = active
					? returned
						? "returned"
						: "active"
					: done
					? "done"
					: "future";
				const icon = done ? "✓" : active && returned ? "!" : i + 1;
				return `<li class="is-${kind}"${
					active ? ' aria-current="step"' : ""
				} data-step="${key}" data-caption="${esc(label)}">
					<div><span class="dpt-marker">${icon}</span>${node(key, label, steps[key])}</div>
					${state ? `<strong>${esc(state)}</strong>` : ""}${flowEvent(fact)}${extra || ""}</li>`;
			});
			const header = name
				? `<dlp-flow-comments>${t("采购进度", "Progreso de compra")}
				${button(kindName, name, null, null, service)}</dlp-flow-comments>`
				: "";
			return `<section class="src-flow" aria-label="${t(
				"审批进度",
				"Seguimiento de aprobación"
			)}">${header}<ol>${progress.join("")}</ol>
				${detail}</section>`;
		}

		return { bar, labels, button, batchState, fulfilmentSteps, flowEvent };
	};
	// Mounted in native forms and in the sourcing desk. Never request a count per step.
	function update(flow, data) {
		const main = flow.querySelector("button[data-discuss]");
		if (!main || !data?.counts) return;
		const total = Object.values(data.counts).reduce((sum, n) => sum + n, 0);
		main.querySelector("small").textContent = total || "";
		main.classList.toggle("has-messages", !!total);
		const nodes = [...flow.querySelectorAll("ol > li[data-step]")];
		const current = nodes.findIndex((li) => li.dataset.step === data.current);
		nodes.forEach((li, i) => {
			const marker = li.querySelector(".dpt-marker"),
				step = li.dataset.step;
			const count = data.counts[step];
			const reached = current >= 0 ? i <= current : li.classList.contains("is-done");
			marker.querySelector(".dpt-count")?.remove();
			if (!reached || !count) return;
			const badge = document.createElement("button");
			badge.type = "button";
			badge.className = "dpt-count";
			badge.dataset.history = step;
			badge.setAttribute("aria-haspopup", "dialog");
			badge.title =
				main.getAttribute("aria-label") + " · " + li.dataset.caption + " · " + count;
			badge.setAttribute("aria-label", badge.title);
			badge.textContent = count;
			marker.append(badge);
		});
	}
	if (root.customElements && !root.customElements.get("dlp-flow-comments")) {
		root.customElements.define(
			"dlp-flow-comments",
			class extends HTMLElement {
				connectedCallback() {
					const token = (this.token = {});
					queueMicrotask(async () => {
						const flow = this.closest(".src-flow");
						if (!this.isConnected || token !== this.token || !flow) return;
						const { discuss: kind, source: name } =
							this.querySelector("button").dataset;
						try {
							const res = await root.frappe.call({
								method: "deeplinkerp_branding.services.procurement_discussion.discussion",
								type: "GET",
								args: { kind, name, view: "summary" },
								quiet: true,
							});
							if (this.isConnected && this.token === token)
								update(flow, res.message);
						} catch {
							/* Keep the drawer available for a fresh, permission-checked read. */
						}
					});
				}
				refresh(data) {
					this.token = null;
					update(this.closest(".src-flow"), data);
				}
			}
		);
	}
	root.document?.addEventListener?.("click", async (event) => {
		const badge = event.target.closest?.("button[data-history]");
		const target = badge
			? badge.closest(".src-flow")?.querySelector("button[data-discuss]")
			: event.target.closest?.("button[data-discuss]");
		if (!target || target.disabled) return;
		const { discuss, source, service } = target.dataset;
		target.disabled = true;
		try {
			await root.frappe.require(
				"/assets/deeplinkerp_branding/js/procurement_discussion.js?v=261224c1&ext=.js"
			);
			await root.DeepLinkProcurementDiscussion(
				discuss,
				source,
				badge?.dataset.history,
				service === "1",
				!!badge
			);
		} finally {
			target.disabled = false;
		}
	});
})(globalThis);
