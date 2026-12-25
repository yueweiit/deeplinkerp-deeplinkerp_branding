/* Native Purchase Order. The ERP order and the status of any imported approval stay separate. */
(function (root) {
	"use strict";
	root.DeepLinkOrderTrack = function (doc, data, t, esc) {
		const { bar, fulfilmentSteps } = root.DeepLinkPurchaseTrack(t, esc);
		const {
			request,
			original,
			review = [],
			receipts = [],
			invoices = [],
			payments = [],
		} = data.journey;
		const service = !!request?.service,
			submitted = doc.docstatus === 1;
		const unlinked = t("未关联", "Sin vínculo");
		const steps = {
			request: request ? { done: true, fact: request.sent } : { state: unlinked },
			review: request
				? {
						done: request.approved,
						fact: request.review,
						state: request.approved ? "" : t("无审批记录", "Sin registro"),
				  }
				: { state: unlinked },
			quote: request
				? { done: !!request.award, fact: request.award || request.selection }
				: { state: unlinked },
			order: {
				active: !submitted,
				done: submitted,
				state: submitted
					? t("已提交", "Confirmada")
					: t("草稿 · 待提交", "Borrador · Por enviar"),
			},
			...(submitted ? fulfilmentSteps([{ receiving: data }], service, 1) : {}),
		};
		if (submitted && ["On Hold", "Closed"].includes(doc.status)) {
			steps.order.state =
				doc.status === "Closed" ? t("已关闭", "Cerrada") : t("已暂停", "En pausa");
			if (steps.receipt && !steps.receipt.done) {
				steps.receipt.active = false;
				if (!data.lines.some((line) => line.received > 0)) steps.receipt.state = "";
			}
		}
		const route = {
			Service: "services",
			Projects: "project-requests",
			Trade: "trade",
			Daily: "nonproduction",
			Production: "sourcing",
		};
		const requisition =
			request &&
			"/desk/procurement-" +
				(route[request.purchase_type] || "sourcing") +
				"/" +
				encodeURIComponent(request.name);
		const toReview = (name) => "/desk/procurement-approvals/" + encodeURIComponent(name);
		const docs = (type, names) =>
			names.map((name) => [frappe.utils.get_form_link(type, name), name]);
		const unitLabel = (code) => data.unit_labels?.[code] || code;
		const links = {
			receipt: docs("Purchase Receipt", receipts),
			unit: review.map((name) => [
				toReview(name),
				unitLabel(data.batches.find((b) => b.name === name)?.unit),
			]),
			draft: docs(
				"Purchase Invoice",
				invoices.map((i) => i.name)
			),
			posting: docs(
				"Purchase Invoice",
				invoices.filter((i) => i.posted).map((i) => i.name)
			),
			payment: docs("Payment Entry", payments),
		};
		if (requisition)
			for (const key of ["request", "review", "quote"])
				links[key] = [[requisition, request.name]];
		const anchor = (href, text) => `<a href="${esc(href)}">${esc(text)}</a>`;
		const node = (key, label) => {
			const items = links[key];
			const title = `<b>${esc(label)}</b>`;
			if (!items?.length) return title;
			if (items.length === 1)
				return `<a class="src-step" href="${esc(items[0][0])}">${title}</a>`;
			return title + `<span>${items.map(([url, id]) => anchor(url, id)).join(" · ")}</span>`;
		};
		const facts = [];
		const units = new Map();
		for (const line of data.lines) {
			const totals = units.get(line.uom) || [0, 0];
			totals[0] += Number(line.received);
			totals[1] += Number(line.qty);
			units.set(line.uom, totals);
		}
		const number = (n) => n.toLocaleString(undefined, { maximumFractionDigits: 6 });
		if (submitted && units.size)
			facts.push(
				(service ? t("已验收", "Aceptado") : t("已入库", "Recibido")) +
					" " +
					[...units]
						.map(
							([unit, [received, qty]]) =>
								number(received) + " / " + number(qty) + " " + esc(unit)
						)
						.join(" · ")
			);
		if (data.unit)
			facts.push(t("承担 BU", "Unidad responsable") + " " + esc(unitLabel(data.unit)));
		if (data.held) facts.push(t("付款前需核对合同", "Revisar contrato antes del pago"));
		if (data.advance > 0 && !data.cashier)
			facts.push(
				t("已预付", "Anticipo") +
					" " +
					esc(doc.party_account_currency || doc.currency) +
					" " +
					number(Number(data.advance))
			);
		if (data.cashier_review)
			facts.push(t("历史定金待财务复核", "Revisar el anticipo con Finanzas"));
		if (data.cashier) {
			const c = data.cashier;
			const money = (value) =>
				esc(c.currency) +
				" " +
				Number(value).toLocaleString(undefined, {
					minimumFractionDigits: 2,
					maximumFractionDigits: 2,
				});
			facts.push(
				`${t("历史定金", "Anticipo previo")} <b>${money(c.amount)}</b> · ${esc(
					c.date
				)} · ${t("出纳记录", "Registro de caja")} ${esc(c.ref)}`
			);
			facts.push(`${t("剩余尾款", "Saldo restante")} <b>${money(c.remaining)}</b>`);
			facts.push(
				c.booked
					? t("定金已入账", "Anticipo contabilizado")
					: t("私户已付，待财务入账", "Pago personal pendiente de registro contable")
			);
		}
		if (review.length) {
			for (const batch of data.batches.filter((b) => review.includes(b.name))) {
				facts.push(
					anchor(
						toReview(batch.name),
						t("审批验收", "Aprobar recepción") +
							" · " +
							unitLabel(batch.unit) +
							" · " +
							batch.receipt
					)
				);
			}
		} else if (
			submitted &&
			steps.receipt?.active &&
			!data.batches.length &&
			!data.batches_partial
		) {
			if (data.needs_unit && data.can_contract) {
				steps.unit.state = t("待补承担 BU", "Falta unidad");
				facts.push(
					`<button type="button" class="btn btn-xs btn-default" data-add-unit>${t(
						"补充承担 BU",
						"Asignar unidad responsable"
					)}</button>`
				);
			} else {
				facts.push(
					t("按承担 BU 逐批审批入库或验收", "Cada unidad aprueba sus lotes recibidos")
				);
			}
		}
		for (const batch of data.batches.filter((b) => b.status === "Unassigned" && b.receipt)) {
			facts.push(
				anchor(
					frappe.utils.get_form_link("Purchase Receipt", batch.receipt),
					t("入库单待补承担 BU", "Falta asignar unidad en la recepción") +
						" · " +
						batch.receipt
				)
			);
		}
		let detail = facts.length
			? `<div class="dpt-status">${facts.map((f) => `<span>${f}</span>`).join("")}</div>`
			: "";
		if (original) {
			const source =
				root.DeepLinkERPPurchaseWorkflow?.approvals([original]) || esc(original.number);
			let status = t("进度待核实", "Estado por verificar");
			if (original.status === "RUNNING")
				status =
					original.tasks
						.map((x) => [x.node, x.person].filter(Boolean).join(" · "))
						.join(" / ") || t("流转中", "En curso");
			else if (original.status === "COMPLETED")
				status =
					original.result === "agree"
						? t("原审批已通过", "Aprobación finalizada")
						: original.result === "refuse"
						? t("原审批已拒绝", "Rechazada")
						: t("原流程已结束", "Finalizada");
			else if (original.status === "TERMINATED") status = t("已撤销", "Cancelada");
			detail += `<div class="dpt-status">${source}<span>${esc(status)}</span>
				${
					original.deposit_note && !data.cashier
						? `<small>${t(
								"原单备注提及订金，金额和归属待财务核实。",
								"El anticipo indicado en las notas requiere verificación contable."
						  )}</small>`
						: ""
				}</div>`;
		}
		return bar("Purchase Order", doc.name, service, steps, node, detail);
	};
})(globalThis);
