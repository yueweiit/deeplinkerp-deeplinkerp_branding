// The order and the release drawer own the decision. This panel never submits an order.
(function (root) {
	"use strict";
	const es = () => /^es/i.test(root.frappe?.boot?.lang || root.frappe?.lang || "");
	const t = (zh, mx) => (es() ? mx : zh);
	const states = {
		pending: ["待财务放行", "Pendiente de autorización"],
		sync: ["CRM/MES 同步中", "Sincronizando con CRM/MES"],
		released: ["已放行", "Autorizado"],
		rejected: ["已驳回", "Rechazado"],
		closed: ["已关闭或取消", "Cerrado o cancelado"],
		other: ["已转交", "Reasignado"],
		paused: ["已暂停", "En pausa"],
	};
	const escape = (value) => root.frappe.utils.escape_html(String(value ?? ""));
	const dateTime = (value) =>
		value ? root.frappe.datetime?.str_to_user?.(value) || String(value).slice(0, 16) : "";
	const problem = (row) => ["Queued", "Failed", "Skipped", "Unsent"].includes(row.delivery);

	function delivery(row) {
		if (row.delivery === "Sent") return t("钉钉已受理", "Aceptado por DingTalk");
		if (row.delivery === "Unsent") return t("发送失败", "Envío fallido");
		if (row.delivery === "Queued") return t("发送待确认", "Envío sin confirmar");
		if (problem(row)) return t("发送异常", "Error de envío");
		return t("未发送", "Sin enviar");
	}

	function summary(row) {
		if (row && needsProof(row))
			return (
				'<small class="dlp-review-label">' +
				t("待补凭证", "Falta comprobante") +
				" · " +
				escape(row.proof_due) +
				"</small>"
			);
		if (!row || row.state !== "pending") return "";
		let label = row.viewed ? t("已查看", "Visto") : delivery(row);
		if (row.follow) label = t("跟进", "Seguimiento") + " " + row.follow;
		if (problem(row)) label = delivery(row);
		return `<small class="dlp-review-label${problem(row) ? " text-danger" : ""}">${escape(
			label
		)}</small>`;
	}

	const amount = (value, unit) =>
		value == null
			? "—"
			: Number(value).toLocaleString(es() ? "es-MX" : "zh-CN", {
					minimumFractionDigits: 2,
					maximumFractionDigits: 2,
			  }) +
			  " " +
			  (unit || "");
	const needsProof = (row) => row.state === "released" && row.proof_due && !row.filed;
	const method = "deeplinkerp_branding.services.sales_review.";
	const mobile = () => root.matchMedia("(max-width: 720px)").matches;
	function compact(panel, row, doc) {
		const { $ } = root,
			data = row.details,
			items = doc.items || [];
		const view = $("<div class='dlp-brief'>").prependTo(panel);
		const line = (parent, tag, value) =>
			$("<" + tag + ">")
				.text(value)
				.appendTo(parent);
		const top = $("<div class='dlp-brief-id'>").appendTo(view);
		line(top, "span", doc.name);
		line(
			top,
			"b",
			needsProof(row) ? t("待补凭证", "Falta comprobante") : t(...states[row.state])
		);
		line(view, "h3", data.customer_name || doc.customer_name || doc.customer);
		line(view, "small", [data.company, data.custom_crm_order_no].filter(Boolean).join(" · "));
		const total = $("<div class='dlp-brief-total'>").appendTo(view);
		line(total, "small", t("订单金额", "Total del pedido"));
		line(total, "strong", amount(data.grand_total, data.currency));
		const payments = data.receipts || [];
		const submitted = payments.filter(
			(r) => r.docstatus === 1 && r.payment_type === "Receive"
		);
		const detail = $("<details>").appendTo(view);
		const money = $("<summary>").appendTo(detail);
		line(money, "span", t("已关联收款", "Cobros vinculados"));
		const currencies = new Set(submitted.map((r) => r.currency));
		line(
			money,
			"b",
			!submitted.length
				? t("未见已提交记录", "Sin cobros visibles")
				: currencies.size === 1
				? amount(
						submitted.reduce((n, r) => n + Number(r.allocated_amount), 0),
						submitted[0].currency
				  )
				: submitted.length + t(" 笔", " registros")
		);
		for (const p of payments) {
			const link = $("<a>")
				.attr("href", "/desk/payment-entry/" + encodeURIComponent(p.name))
				.appendTo(detail);
			link.text(
				[
					p.name,
					p.posting_date,
					root.__(p.payment_type),
					amount(p.allocated_amount, p.currency),
					t(
						...(p.docstatus === 1
							? ["已提交", "Registrado"]
							: p.docstatus === 2
							? ["已取消", "Cancelado"]
							: ["草稿", "Borrador"])
					),
				].join(" · ")
			);
		}
		line(detail, "small", t("仅供核对，放行不代表收款。", "Autorizar no registra un pago."));
		if (data.association_error || data.receipts_complete === false) {
			line(
				view,
				"small",
				t("关联收款可能不完整，请核实。", "Los cobros visibles pueden estar incompletos.")
			).addClass("dlp-brief-warn");
		}
		if (items.length) {
			const products = $("<details>").appendTo(view);
			const heading = $("<summary>").appendTo(products);
			line(heading, "span", t("商品明细", "Productos"));
			line(
				heading,
				"b",
				items.length + t(" 项", items.length === 1 ? " partida" : " partidas")
			);
			for (const item of items) {
				const product = $("<div class='dlp-brief-item'>").appendTo(products);
				line(product, "span", item.item_name || item.item_code);
				line(product, "b", [item.qty, item.uom].filter((x) => x != null).join(" "));
			}
		}
		const log = $("<details>").appendTo(view);
		line(log, "summary", t("通知与处理记录", "Actividad del pedido"));
		panel.children().not(view).not(".dlp-review-actions").appendTo(log);
		if (row.follow && row.state === "pending") {
			line(
				view,
				"small",
				(row.reason === "proof"
					? t("待凭证", "Falta el comprobante")
					: t("等待到账", "En espera de pago")) +
					" · " +
					row.follow
			);
		}
		if (row.filed)
			line(
				view,
				"small",
				t("已补凭证", "Comprobante adjunto") + " · " + dateTime(row.filed)
			);
		if (row.attachment)
			line(view, "a", t("查看凭证", "Ver comprobante")).attr(
				"href",
				"/desk/file/" + encodeURIComponent(row.attachment)
			);
		if (data.fulfillment_route === "DIRECT") {
			line(
				view,
				"small",
				t(
					"无需生产，发货前仍需核销尾款。",
					"Sin producción. Verifica el saldo antes de enviar."
				)
			);
		}
		if (row.can_release && row.can_upload) {
			const label = $("<label class='dlp-proof-choice'>").appendTo(view);
			const tick = $("<input type='checkbox'>").appendTo(label);
			line(label, "span", t("先放行，后补凭证", "Adjuntar comprobante después"));
			const date = $("<label class='dlp-proof-date' hidden>").appendTo(view);
			line(date, "span", t("补交日期", "Fecha del comprobante pendiente"));
			const next = new Date(row.today + "T00:00:00Z");
			do {
				next.setUTCDate(next.getUTCDate() + 1);
			} while ([0, 6].includes(next.getUTCDay()));
			const value = next.toISOString().slice(0, 10);
			$("<input type='date' class='form-control' required>")
				.val(value)
				.attr("min", new Date(Date.parse(row.today) + 86400000).toISOString().slice(0, 10))
				.appendTo(date);
			tick.on("change", () => date.prop("hidden", !tick.prop("checked")));
		}
		const full = $("<button type='button' class='dlp-brief-full'>")
			.text(t("查看完整订单", "Ver pedido completo"))
			.appendTo(view);
		full.on("click", () => {
			const show = panel.toggleClass("dlp-expanded").hasClass("dlp-expanded");
			full.text(
				show
					? t("收起完整订单", "Ocultar pedido completo")
					: t("查看完整订单", "Ver pedido completo")
			);
		});
		panel.addClass("dlp-compact");
		panel.find(".dlp-review-follow").text(t("暂缓", "Posponer"));
		panel.find(".dlp-review-open").text(t("放行", "Autorizar"));
	}

	function confirmRelease(panel, row, refresh, active) {
		const { $, frappe } = root;
		const date = panel.find(".dlp-proof-date input")[0];
		const later = panel.find(".dlp-proof-choice input").is(":checked");
		if (later && !date.reportValidity()) return;
		const nav = panel.find(".dlp-review-actions").hide();
		panel.find(".dlp-review-date").remove();
		const box = $("<div class='dlp-brief-confirm'>").appendTo(panel);
		const data = row.details;
		$("<strong>")
			.text(
				(data.fulfillment_route === "DIRECT"
					? t("确认财务放行？", "¿Autorizar este pedido?")
					: t("确认放行生产？", "¿Autorizar la producción?")) +
					" · " +
					amount(data.grand_total, data.currency)
			)
			.appendTo(box);
		const due = later ? date.value : "";
		$("<p>")
			.text(
				(due ? t("待补凭证至 ", "Comprobante pendiente hasta el ") + due + ". " : "") +
					t("本操作不会登记收款。", "Esta acción no registra un pago.")
			)
			.appendTo(box);
		const fields = panel.find(".dlp-brief input").prop("disabled", true);
		$("<button type='button' class='btn btn-default'>")
			.text(t("取消", "Cancelar"))
			.on("click", () => {
				box.remove();
				nav.show();
				fields.prop("disabled", false);
			})
			.appendTo(box);
		const yes = $("<button type='button' class='btn btn-primary'>")
			.text(t("确认放行", "Confirmar"))
			.appendTo(box);
		yes.on("click", async () => {
			if (!active() || yes.prop("disabled")) return;
			box.find("button").prop("disabled", true);
			try {
				const response = await frappe.call(
					due
						? {
								method: method + "authorize_later",
								type: "POST",
								args: { sales_order: data.name, follow: due },
						  }
						: {
								method: "crm_integration.crm_integration.finance_release.confirm_production_release_batch",
								type: "POST",
								args: { sales_orders: [data.name] },
						  }
				);
				const result = response.message?.orders?.[0];
				if (result?.name !== data.name || result.state !== "processing")
					throw Error("release");
				if (active()) await refresh();
			} catch (_) {
				if (!active()) return;
				box.empty().text(
					t(
						"放行未确认，请重新核验，不要重复提交。",
						"Autorización sin confirmar. Verifica antes de volver a enviar."
					)
				);
				$("<button type='button' class='btn btn-default'>")
					.text(t("重新核验", "Verificar"))
					.on("click", () => refresh())
					.appendTo(box);
			}
		});
		yes.trigger("focus");
	}

	async function inbox(controller) {
		const { $, frappe } = root;
		const bar = controller.$salesViewbar;
		const routed = () => frappe.get_route?.()[3] === "finance-review";
		let generation = 0;
		async function update() {
			const key = ++generation;
			bar.siblings(".dlp-review-inbox").remove();
			if (frappe.get_route?.()[1] !== "Sales Order" || frappe.get_route()[0] !== "List")
				return;
			const { message } = await frappe.call({
				method: "deeplinkerp_branding.services.sales_reminders.inbox",
				type: "POST",
			});
			if (generation !== key || !message || !bar[0].isConnected) return;
			const tasks = $("<details class='dlp-review-inbox'>")
				.insertBefore(bar)
				.prop("open", routed());
			$("<summary>")
				.text(t("我的财务待办", "Mis pendientes") + " · " + message.length)
				.appendTo(tasks);
			for (const item of message) {
				const link = $("<a>")
					.attr("href", "/desk/sales-order/" + encodeURIComponent(item.name))
					.appendTo(tasks);
				$("<b>")
					.text(item.customer || item.name)
					.appendTo(link);
				$("<span>").text(amount(item.amount, item.currency)).appendTo(link);
				$("<small>")
					.text(
						item.name +
							" · " +
							(item.proof_due
								? t("待补凭证", "Falta comprobante") + " " + item.proof_due
								: item.follow
								? t("跟进", "Seguimiento") + " " + item.follow
								: t("待放行", "Por autorizar"))
					)
					.appendTo(link);
			}
		}
		frappe.router?.on("change", () => {
			if (bar[0].isConnected) update();
		});
		await update();
	}

	function render(panel, row) {
		const { $ } = root;
		panel.empty().removeClass("dlp-compact dlp-expanded");
		const body = $("<div>").appendTo(panel);
		$("<strong>")
			.text(t("财务核对", "Revisión financiera") + " · " + row.reviewer)
			.appendTo(body);
		const status = $("<div class='dlp-review-status'>").appendTo(body);
		const record = (label, value, danger) =>
			$("<span>")
				.text([label, value].filter(Boolean).join(" · "))
				.toggleClass("text-danger", !!danger)
				.appendTo(status);
		record(delivery(row), dateTime(row.notified), problem(row));
		record(
			row.viewed ? t("本人已查看", "Visto en ERP") : t("未查看", "Sin abrir"),
			dateTime(row.viewed)
		).addClass("dlp-view-time");
		if (states[row.state]) record(t(...states[row.state]), "");
		if (row.state === "pending" && row.follow) {
			record(
				row.reason === "proof"
					? t("缺少凭证", "Falta el comprobante")
					: t("等待到账", "En espera de pago"),
				row.follow,
				row.follow < row.today
			);
		}
		if (row.audit && row.state === "released" && row.audit.status === "Success") {
			record(row.audit.user, dateTime(row.audit.creation));
		}
		if (row.can_release) {
			const nav = $("<div class='dlp-review-actions'>").appendTo(panel);
			if (row.can_follow)
				$("<button type='button' class='btn btn-default dlp-review-follow'>")
					.text(t("设置跟进", "Programar seguimiento"))
					.appendTo(nav);
			$("<button type='button' class='btn btn-primary dlp-review-open'>")
				.text(t("核对与放行", "Revisar y autorizar"))
				.appendTo(nav);
		}
	}

	function follow(panel, row, save) {
		const { $ } = root;
		if (panel.find("form.dlp-review-date").length) return;
		const form = $("<form class='dlp-review-date'>").appendTo(panel);
		const field = (label, input) => {
			$("<label>").text(label).append(input).appendTo(form);
			return input;
		};
		const reason = field(t("原因", "Motivo"), $("<select class='form-control'>"));
		$("<option value='payment'>").text(t("等待到账", "En espera de pago")).appendTo(reason);
		$("<option value='proof'>").text(t("缺少凭证", "Falta el comprobante")).appendTo(reason);
		reason.val(row.reason || "payment");
		const date = field(
			t("下次跟进", "Próxima revisión"),
			$("<input type='date' required class='form-control'>")
		);
		const next = new Date(row.today + "T00:00:00Z");
		next.setUTCDate(next.getUTCDate() + 1);
		date.attr("min", next.toISOString().slice(0, 10)).val(
			row.follow > row.today ? row.follow : ""
		);
		$("<button type='button' class='btn btn-default'>")
			.text(t("取消", "Cancelar"))
			.on("click", () => form.remove())
			.appendTo(form);
		const button = $("<button type='submit' class='btn btn-primary'>")
			.text(t("保存", "Guardar"))
			.appendTo(form);
		form.on("submit", async (event) => {
			event.preventDefault();
			if (button.prop("disabled")) return;
			button.prop("disabled", true);
			try {
				await save({ action: "follow", follow: date.val(), reason: reason.val() });
			} finally {
				button.prop("disabled", false);
			}
		});
		reason.trigger("focus");
	}

	async function mount(frm) {
		const { $, frappe } = root;
		const page = frm.layout?.page,
			doc = frm.doc,
			name = doc.name;
		frm.reviewViewport?.abort();
		frm.reviewVisibility?.abort();
		frm.reviewObserver?.disconnect();
		clearTimeout(frm.reviewTimer);
		page?.children(".dlp-review").remove();
		if (!page?.length || !doc.docstatus) return;
		const panel = $("<section class='dlp-review' aria-live='polite' hidden>").prependTo(page);
		const active = () =>
			frm.doc === doc &&
			root.cur_frm === frm &&
			panel[0].isConnected &&
			frappe.get_route()[2] === name;
		const viewport = (frm.reviewViewport = new AbortController());
		root.matchMedia("(max-width: 720px)").addEventListener(
			"change",
			() => {
				if (active() && !panel.find(".dlp-brief-confirm, .dlp-review-date").length)
					mount(frm);
			},
			{ signal: viewport.signal }
		);
		let row,
			checks = 0;
		async function read(args = {}) {
			const response = await frappe.call({
				method: "deeplinkerp_branding.services.sales_review.inspect_order",
				type: "POST",
				args: { sales_order: name, ...args },
			});
			if (!active()) return;
			if (args.action === "open") {
				if (response.message?.viewed)
					panel
						.find(".dlp-view-time")
						.text(
							t("本人已查看", "Visto en ERP") +
								" · " +
								dateTime(response.message.viewed)
						);
				return;
			}
			row = response.message;
			if (!row) return panel.remove();
			render(panel.prop("hidden", false), row);
			if (mobile() && row.details && states[row.state]) compact(panel, row, doc);
			if (needsProof(row)) {
				const section = $("<div class='dlp-review-actions'>").appendTo(panel);
				$("<span>")
					.text(
						t("已放行，待补凭证", "Autorizado · Falta comprobante") +
							" · " +
							row.proof_due
					)
					.appendTo(section);
				if (row.can_upload)
					$("<button type='button' class='btn btn-primary'>")
						.text(t("补交凭证", "Adjuntar comprobante"))
						.appendTo(section)
						.on("click", () => {
							new frappe.ui.FileUploader({
								doctype: "Sales Order",
								docname: name,
								frm,
								allow_multiple: false,
								make_attachments_public: false,
								allow_toggle_private: false,
								disable_file_browser: true,
								allow_web_link: false,
								allow_google_drive: false,
								allow_take_photo: true,
								method: method + "submit_proof",
								restrictions: {
									allowed_file_types: [".jpg", ".jpeg", ".png", ".webp", ".pdf"],
								},
								on_success() {
									if (active()) frm.reload_doc();
								},
							});
						});
			}
			if (row.state === "sync" && checks++ < 12) {
				frm.reviewTimer = setTimeout(() => {
					if (active()) read();
				}, 5000);
			}
			if (row.state === "pending" && row.audit?.status === "Failed") {
				$("<small class='text-danger'>")
					.text(
						t(
							"上次同步失败，请核实后再试。",
							"Falló la sincronización. Verifica antes de reintentar."
						)
					)
					.prependTo(panel);
			}
		}
		panel.on("click", ".dlp-review-follow", () => follow(panel, row, read));
		panel.on("click", ".dlp-review-open", async () => {
			if (panel.hasClass("dlp-compact") && mobile()) {
				return confirmRelease(panel, row, () => frm.reload_doc(), active);
			}
			if (!root.CRMFinanceRelease)
				await frappe.require("/assets/crm_integration/js/finance_release.js");
			if (active())
				root.CRMFinanceRelease.open([name], () => {
					if (active()) frm.reload_doc();
				});
		});
		await read();
		if (!active() || !row?.can_follow || row.viewed) return;
		const signal = (frm.reviewVisibility = new AbortController());
		let visible = false;
		function markVisible() {
			if (signal.signal.aborted || (active() && (root.document.hidden || !visible))) return;
			signal.abort();
			observer.disconnect();
			if (active()) read({ action: "open" });
		}
		const observer = (frm.reviewObserver = new IntersectionObserver(([entry]) => {
			visible = entry.isIntersecting;
			markVisible();
		}));
		root.document.addEventListener("visibilitychange", markVisible, { signal: signal.signal });
		observer.observe(panel[0]);
	}
	root.DLPSalesReview = { mount, summary, inbox };
})(globalThis);
