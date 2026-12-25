/* global frappe */
(function (root) {
	"use strict";
	const ws = root.DeepLinkERPMaterialRequestWorkspace;
	const { esc, stockText: t, unit, itemName } = ws;
	const qty = (n) =>
		Number(n).toLocaleString(ws.spanish() ? "es-MX" : "zh-CN", { maximumFractionDigits: 9 });
	const rpc = async (method, args) =>
		(
			await frappe.call({
				method: "deeplinkerp_branding.services.material_request_stock." + method,
				args,
				type: "POST",
			})
		).message;
	const modes = {
		pick: t("选作发料库位", "Usar para surtir"),
		move: t("分配未分配库存", "Asignar saldo"),
		count: t("按实盘数调账", "Ajustar al conteo"),
	};
	function options(data, w) {
		if (!w) return [];
		const access = data.access;
		const hasSaldo = data.unassigned && data.stock > 0;
		const actions = [];
		if (access.pick && w.qty > 0 && data.source !== w.name) actions.push("pick");
		if (hasSaldo && access.move && w.warehouse === data.warehouse) actions.push("move");
		if (!hasSaldo && access.count) actions.push("count");
		return actions;
	}
	function stockBody(data) {
		const source = data.slots.find((w) => w.name === data.source);
		const location =
			source?.bin ||
			(data.unassigned ? t("未分配", "Sin asignar") : t("待确认", "Por confirmar"));
		const current = data.stock == null ? "—" : qty(data.stock) + " " + unit(data.unit);
		const title = [data.company, data.ref].join(" · ");
		return `<section class="mr-stock-review">
   <div class="mr-stock-caption">${esc(title)}</div>
   <div class="mr-stock-title"><strong>${esc(data.item)}</strong> ${esc(
			itemName(data.title)
		)}</div>
   <p>${t("待发", "Por surtir")} <b>${esc(qty(data.pending) + " " + unit(data.uom))}</b> · ${esc(
			data.warehouse || ""
		)}</p>
   <div class="mr-stock-current">${t("当前发料库位", "Ubicación actual")}: <b>${esc(location)}</b>
    <span>${t("账面库存", "Existencia ERP")}: <b>${esc(current)}</b></span></div>
   <label>${t("选择实际库位", "Selecciona la ubicación física")}
    <input data-search type="search" class="form-control input-sm" placeholder="${t(
		"搜索库位或仓库，含零库存",
		"Buscar ubicación o almacén, incluso sin existencias"
	)}">
   </label>
   <div class="mr-slot-scroll"><table class="table table-condensed">
    <thead><tr><th>${t("库位", "Ubicación")}</th><th>${t("仓库", "Almacén")}</th><th>${t(
			"库存",
			"Existencia"
		)} (${esc(unit(data.unit))})</th></tr></thead>
    <tbody></tbody>
   </table></div>
   <div class="mr-stock-modes"></div>
   <div data-help role="status"></div>
   <label data-count>${t("该库位实盘总数", "Total contado en esta ubicación")} (${esc(
			unit(data.unit)
		)})
    <input type="number" min="0" step="any" inputmode="decimal" class="form-control input-sm" placeholder="${t(
		"输入实盘总数，不是差额",
		"Captura el total, no la diferencia"
	)}">
    <span data-delta aria-live="polite"></span>
   </label>
   <label data-reason>${t(
		"原因",
		"Motivo"
   )}<input type="text" maxlength="240" class="form-control input-sm"></label>
  </section>`;
	}

	async function open(ref, refresh) {
		const data = await rpc("review", ref);
		const dialog = new frappe.ui.Dialog({
			title: t("核对库位与库存", "Revisar ubicación y existencias"),
			fields: [{ fieldtype: "HTML", fieldname: "review" }],
			size: "large",
		});
		const body = dialog.fields_dict.review.$wrapper.html(stockBody(data));
		const find = (s) => body.find(s);
		const count = find("[data-count] input"),
			reason = find("[data-reason] input");
		const amount = (n) => qty(n) + " " + unit(data.unit);
		let selected =
			data.slots.find((w) => w.name === data.source) || data.slots.find((w) => w.qty > 0);
		let mode = "",
			busy = false;
		function rows() {
			const text = find("[data-search]").val().trim().toLowerCase();
			const matches = data.slots.filter(
				(w) => !text || (w.bin + " " + w.warehouse).toLowerCase().includes(text)
			);
			const first = matches.indexOf(selected);
			if (first > 0 && !text) matches.unshift(...matches.splice(first, 1));
			find("tbody").html(
				matches
					.map(
						(w) => `<tr data-slot="${esc(w.name)}" class="${
							w === selected ? "is-selected" : ""
						}">
    <td><label><input name="mr-stock-slot" type="radio" ${w === selected ? "checked" : ""}>${esc(
							w.bin
						)}</label></td>
    <td>${esc(w.warehouse)}</td><td>${esc(qty(w.qty))}</td></tr>`
					)
					.join("") ||
					'<tr><td colspan="3">' +
						t("没有匹配的实际库位", "Sin ubicaciones coincidentes") +
						"</td></tr>"
			);
		}
		function preview() {
			const valid =
				count.val() !== "" &&
				Number(count.val()) >= 0 &&
				Number.isFinite(Number(count.val())) &&
				count[0].validity.valid;
			const diff = valid && selected ? Number(count.val()) - selected.qty : 0;
			find("[data-delta]").text(
				valid && selected
					? t("调整差额：", "Diferencia: ") + (diff > 0 ? "+" : "") + amount(diff)
					: ""
			);
			dialog
				.get_primary_btn()
				.prop(
					"disabled",
					busy ||
						!mode ||
						(mode === "count" && !diff) ||
						(mode !== "pick" && !reason.val().trim())
				);
		}
		function choose(action) {
			const choices = options(data, selected);
			mode = choices.includes(action) ? action : choices[0] || "";
			count.val("");
			reason.val("");
			find(".mr-stock-modes").html(
				choices
					.map(
						(a) =>
							'<button type="button" class="btn btn-sm btn-default" data-mode="' +
							a +
							'" aria-pressed="' +
							(a === mode) +
							'">' +
							modes[a] +
							"</button>"
					)
					.join("")
			);
			find("[data-count]").toggle(mode === "count");
			find("[data-reason]").toggle(mode === "move" || mode === "count");
			const help =
				mode === "pick"
					? t(
							"只更改本行发料库位，不移动库存。",
							"Solo cambia la ubicación de surtido; no mueve existencias."
					  )
					: mode === "move"
					? t(
							"将本仓未分配余额全部移至所选库位，总量不变。",
							"Traslada todo el saldo sin asignar a esta ubicación. El total no cambia."
					  )
					: mode === "count"
					? t(
							"仅调整所选库位，其他库位不变。需审批时先保存草稿。",
							"Solo cambia esta ubicación. Si requiere aprobación, se guarda un borrador."
					  )
					: !selected
					? t("请核对实物后选择库位。", "Verifica el material y elige una ubicación.")
					: data.unassigned && data.stock > 0
					? t(
							"需先在原仓分配余额，或选择有库存的发料库位。",
							"Asigna el saldo dentro del almacén original o elige una ubicación con existencias."
					  )
					: t(
							"此库位没有可执行的操作，请联系库存负责人。",
							"No hay acciones disponibles. Consulta al responsable del almacén."
					  );
			find("[data-help]").text(
				(selected ? selected.bin + " · " + amount(selected.qty) + "   " : "") + help
			);
			dialog.get_primary_btn().toggle(Boolean(mode));
			preview();
		}
		function confirm() {
			if (busy || !mode || dialog.get_primary_btn().prop("disabled")) return;
			const target = selected;
			const args = {
				...ref,
				modified: data.modified,
				action: mode,
				source: data.source,
				original: String(data.stock ?? ""),
				expected: String(target.qty),
				target: target.name,
				counted: String(count.val()),
				reason: reason.val().trim(),
			};
			const after =
				mode === "move"
					? target.qty + data.stock
					: mode === "count"
					? Number(args.counted)
					: target.qty;
			const change =
				mode === "pick"
					? t("库存不变", "Sin movimiento")
					: amount(target.qty) +
					  " → " +
					  amount(after) +
					  " (" +
					  (after > target.qty ? "+" : "") +
					  amount(after - target.qty) +
					  ")";
			const prompt = [
				modes[mode],
				data.company + " · " + data.item,
				target.name,
				change,
				mode === "move"
					? t("未分配余额将变为 0", "El saldo sin asignar quedará en 0")
					: "",
				args.reason,
			];
			frappe.confirm(prompt.filter(Boolean).map(esc).join("<br>"), async () => {
				if (busy) return;
				busy = true;
				preview();
				try {
					const result = await rpc("apply_review", args);
					dialog.hide();
					const status = result.needs_rate
						? t(
								"待补计价，已保存草稿，库存未变",
								"Falta valorar. Borrador guardado sin cambiar existencias"
						  )
						: result.draft
						? t(
								"待审批或提交，库存未变",
								"Borrador pendiente de aprobación o envío. Existencias sin cambios"
						  )
						: args.action === "pick"
						? t("已确认发料库位，库存未变", "Ubicación confirmada, sin movimiento")
						: t(
								"库存已更新，尚未发料",
								"Existencias actualizadas. No se ha surtido material."
						  );
					if (result.name) {
						const path =
							result.doctype === "Stock Entry"
								? "stock-entry"
								: "stock-reconciliation";
						frappe.msgprint({
							title: t("库存核对", "Revisión de existencias"),
							indicator: result.draft ? "orange" : "green",
							message:
								status +
								' · <a href="/desk/' +
								path +
								"/" +
								encodeURIComponent(result.name) +
								'">' +
								esc(result.name) +
								"</a>",
						});
					} else frappe.show_alert({ indicator: "green", message: status });
					await refresh(ref.request);
				} finally {
					busy = false;
					preview();
				}
			});
		}
		dialog.set_primary_action(t("确认", "Confirmar"), confirm);
		body.on("input", "[data-search]", () => {
			selected = null;
			rows();
			choose();
		})
			.on("click", "tr[data-slot]", (e) => {
				const row = e.currentTarget;
				selected = data.slots.find((w) => w.name === row.dataset.slot);
				find("[data-slot]").removeClass("is-selected");
				root.$(row).addClass("is-selected").find("input").prop("checked", true);
				choose();
			})
			.on("click", "[data-mode]", (e) => choose(e.currentTarget.dataset.mode))
			.on("input", "[data-count] input,[data-reason] input", preview);
		rows();
		choose();
		dialog.show();
	}
	root.dlpReviewStock = open;
	if (typeof module === "object" && module.exports) module.exports = { options, stockBody };
})(globalThis);
