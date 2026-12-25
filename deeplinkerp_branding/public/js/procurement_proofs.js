/* One private uploader for saved purchasing documents. Payment drafts keep their staged uploader. */
(function (root) {
	"use strict";
	if (root.DeepLinkProcurementProofs) return;
	const service = "deeplinkerp_branding.services.procurement_proofs.";
	const t = (zh, es) => ((root.frappe.boot?.lang || "").startsWith("es") ? es : zh);
	const esc = (value) => root.frappe.utils.escape_html(String(value ?? ""));
	const labels = {
		"DLP Sourcing Request": ["采购需求", "Requisición"],
		"Material Request": ["物料需求", "Solicitud de materiales"],
		"Supplier Quotation": ["采购报价", "Cotización"],
		Contract: ["合同", "Contrato"],
		"Purchase Order": ["采购订单", "Orden de compra"],
		"Purchase Receipt": ["入库与验收", "Recepción"],
		"Purchase Invoice": ["采购应付", "Factura de compra"],
		"Payment Entry": ["付款", "Pago"],
		"Subcontracting Order": ["委外加工", "Maquila"],
		"Subcontracting Receipt": ["委外收货", "Recepción de maquila"],
		"Stock Entry": ["物料移动", "Movimiento"],
		Asset: ["资产", "Activo"],
		Project: ["项目", "Proyecto"],
	};

	function button(kind, name, full = false) {
		if (!Object.hasOwn(labels, kind) || !name) return "";
		const title = esc(t("凭证", "Comprobantes") + " · " + t(...labels[kind]) + " " + name);
		const text = full ? t("凭证", "Comprobantes") : root.frappe.utils.icon("paperclip", "sm");
		return `<button type="button" class="btn btn-xs ${
			full ? "btn-default" : "btn-link"
		} dlp-proof" data-proof="${esc(kind)}" data-ref="${esc(
			name
		)}" aria-label="${title}" title="${title}">${text}</button>`;
	}

	async function open(kind, name) {
		const list = async () =>
			(
				await frappe.call({
					method: service + "list_files",
					type: "GET",
					args: { kind, name },
				})
			).message;
		const initial = await list();
		const dialog = new frappe.ui.Dialog({
			title: t("凭证", "Comprobantes") + " · " + t(...labels[kind]),
			fields: [{ fieldtype: "HTML", fieldname: "proofs" }],
		});
		const holder = dialog.fields_dict.proofs.$wrapper;
		function render(data) {
			const rows = data.files.map((f) => {
				const href =
					"/api/method/" + service + "download?file_id=" + encodeURIComponent(f.name);
				return `<tr><td style="overflow-wrap:anywhere"><a href="${href}" target="_blank" rel="noopener">${esc(
					f.file_name
				)}</a></td>
					<td>${esc(f.owner)}</td><td>${esc(frappe.datetime.str_to_user(f.creation))}</td></tr>`;
			});
			holder.html(
				`<p><b>${esc(name)}</b> · ${t("私密附件", "Archivos privados")}</p>` +
					(rows.length
						? `<div class="table-responsive"><table class="table"><thead><tr><th>${t(
								"文件",
								"Archivo"
						  )}</th><th>${t("上传人", "Usuario")}</th>
				<th>${t("上传时间", "Fecha")}</th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`
						: `<p class="text-muted">${t("暂无凭证", "Sin comprobantes")}</p>`)
			);
		}
		render(initial);
		if (initial.can_upload)
			dialog.set_primary_action(t("上传凭证", "Subir comprobantes"), async () => {
				await frappe.require("file_uploader.bundle.js");
				let revision = 0;
				new frappe.ui.FileUploader({
					method: service + "upload",
					fieldname: JSON.stringify([kind, name]),
					allow_multiple: true,
					make_attachments_public: false,
					allow_toggle_private: false,
					allow_toggle_optimize: false,
					disable_file_browser: true,
					allow_web_link: false,
					allow_google_drive: false,
					async on_success() {
						const current = ++revision,
							data = await list();
						if (current === revision) render(data);
					},
				});
			});
		dialog.show();
	}
	root.DeepLinkProcurementProofs = { button, open };
	// Use the same contract controls for requests, subcontracting, linked logistics and POs.
	const api = async (method, args = {}, type = "GET", area = "procurement_contracts") =>
		(
			await frappe.call({
				method: "deeplinkerp_branding.services." + area + "." + method,
				args,
				type,
			})
		).message;
	const choose = (fieldname, label, opts, def = "") => ({
		fieldname,
		label,
		fieldtype: "Select",
		default: def,
		options: [{ label: "", value: "" }, ...opts.map(([value, label]) => ({ value, label }))],
	});
	const unitText = (data, code) => data.unit_labels?.[code] || code;
	const unitOptions = (data) => data.units.map((code) => [code, esc(unitText(data, code))]);
	const fileField = (fieldname, label) => ({
		fieldname,
		label,
		fieldtype: "Attach",
		options: {
			restrictions: { allowed_file_types: [".pdf", "image/*"] },
			make_attachments_public: false,
			allow_toggle_private: false,
			disable_file_browser: true,
			allow_web_link: false,
			allow_google_drive: false,
			allow_toggle_optimize: false,
		},
		description: t("请上传私密 PDF 或图片", "Adjunta un PDF o imagen privada"),
	});
	function fields(data = {}, po = false) {
		const yes = "eval:doc.has_contract=='Yes'";
		const manual = yes + " && !doc.framework";
		const original = !data.original;
		const opts = data.options || [];
		return [
			{ fieldtype: "Section Break", label: t("采购合同", "Contrato de compra") },
			{
				...choose(
					"has_contract",
					t("是否有合同", "¿Hay contrato?"),
					[
						["Yes", t("有合同", "Con contrato")],
						["No", t("无合同", "Sin contrato")],
					],
					data.choice
				),
				reqd: 1,
				read_only: Number(!!data.choice),
			},
			...(po && data.units?.length
				? [
						{
							...choose(
								"settlement_unit",
								t("承担 BU", "Unidad responsable"),
								unitOptions(data),
								data.unit
							),
							read_only: Number(!!data.unit),
							description: data.unit
								? esc(unitText(data, data.unit))
								: t(
										"请选择实际承担这笔采购成本的 BU。",
										"Elige la unidad que asume el costo de la compra."
								  ),
						},
				  ]
				: []),
			...(po
				? [
						{
							...choose(
								"framework",
								t("匹配的盖章框架合同", "Contratos marco firmados"),
								opts.map((r) => [r.name, r.name + " · " + r.end]),
								opts.some((r) => r.name === data.framework)
									? data.framework
									: opts.length === 1
									? opts[0].name
									: ""
							),
							depends_on: yes,
							description: opts.length
								? t(
										"请核对供应商、签约公司、币种和额度",
										"Verifica proveedor, empresa, moneda e importe"
								  )
								: t(
										"未找到有效框架合同，可单独上传盖章件",
										"Sin contrato marco vigente. Adjunta el contrato sellado."
								  ),
						},
						{
							...choose("file_id", t("盖章附件", "Archivo sellado"), []),
							depends_on: yes + " && doc.framework",
							mandatory_depends_on: yes + " && doc.framework",
						},
						{
							fieldtype: "Currency",
							fieldname: "cap",
							label: t("框架合同总额度", "Límite total") + " · " + data.basis[2],
							depends_on: yes + " && doc.framework",
							mandatory_depends_on: yes + " && doc.framework",
						},
				  ]
				: frappe.model.can_read("Contract")
				? [
						{
							fieldname: "framework",
							fieldtype: "Link",
							options: "Contract",
							label: t("关联已盖章合同", "Contrato firmado existente"),
							depends_on: yes,
							get_query: () => ({
								filters: { docstatus: 1, is_signed: 1, party_type: "Supplier" },
							}),
						},
				  ]
				: []),
			...(original
				? [
						{
							...fileField("original", t("合同原件", "Original del contrato")),
							depends_on: manual,
							mandatory_depends_on: manual,
						},
				  ]
				: []),
			...(po
				? [
						{
							...fileField(
								"stamp",
								t("采购盖章合同", "Contrato sellado por Compras")
							),
							depends_on: manual,
							mandatory_depends_on: manual,
						},
						{
							fieldtype: "Check",
							fieldname: "confirmed",
							label: t(
								"已核对盖章件，确认适用于本订单",
								"Revisé el contrato firmado y corresponde a esta orden"
							),
							depends_on: yes,
							mandatory_depends_on: yes,
						},
				  ]
				: []),
		];
	}
	function collect(v) {
		const request = { choice: v.has_contract };
		if (request.choice === "Yes") {
			if (v.framework)
				Object.assign(request, { framework: v.framework, file_id: v.file_id, cap: v.cap });
			else Object.assign(request, { original: v.original, stamp: v.stamp });
			request.confirmed = v.confirmed;
		}
		for (const key of [
			"has_contract",
			"original",
			"stamp",
			"framework",
			"file_id",
			"cap",
			"confirmed",
		])
			delete v[key];
		return request;
	}
	async function ask() {
		if (!(await api("settings")).active) return;
		return new Promise((resolve) => {
			const form = new frappe.ui.Dialog({
				title: t("核对合同", "Revisar contrato"),
				fields: fields(),
				primary_action_label: t("继续", "Continuar"),
				primary_action(v) {
					resolve(collect(v));
					form.hide();
				},
				onhide: () => resolve(null),
			});
			form.show();
		});
	}
	async function contract(kind, name, refresh) {
		const data = await api("details", { kind, name }),
			po = kind === "Purchase Order";
		const link = (key) =>
			data[key]
				? `<p><a href="/api/method/deeplinkerp_branding.services.procurement_contracts.download?${new URLSearchParams(
						{ kind, name, part: key }
				  )}">${esc(data[key])}</a></p>`
				: "";
		const f = fields(data, po);
		const form = new frappe.ui.Dialog({
			title: t("采购合同", "Contrato de compra") + " · " + esc(name),
			fields: [{ fieldtype: "HTML", fieldname: "summary" }, ...f],
			primary_action_label: t("确认保存", "Confirmar"),
			async primary_action(v) {
				form.disable_primary_action();
				try {
					const values = { ...collect(v), unit: v.settlement_unit, basis: data.basis };
					await api(
						"save",
						{ kind, name, revision: data.revision, version: data.version, values },
						"POST"
					);
					form.hide();
					frappe.show_alert({
						indicator: "green",
						message: t("已保存合同资料", "Contrato guardado"),
					});
					await refresh?.();
				} finally {
					form.enable_primary_action();
				}
			},
		});
		// Keep the original decimal text for the order version check on save.
		const basis = po ? [...data.basis] : [];
		if (po)
			basis[3] = Number(basis[3]).toLocaleString(t("zh-CN", "es-MX"), {
				minimumFractionDigits: 2,
				maximumFractionDigits: 9,
			});
		form.fields_dict.summary.$wrapper.html(
			(po ? `<p>${esc(basis.join(" · "))}</p>` : "") +
				link("original") +
				link("stamp") +
				(data.blocked
					? `<p class="text-warning">${t(
							"付款前请完成合同核对。可先办理审批和财务审核。",
							"Completa el contrato antes de pagar. Las autorizaciones pueden continuar."
					  )}</p>`
					: "")
		);
		if (po) {
			const setFiles = () => {
				const r = data.options.find((x) => x.name === form.get_value("framework"));
				form.set_df_property(
					"file_id",
					"options",
					(r?.files || []).map((x) => ({ value: x.name, label: x.file_name }))
				);
				form.set_value("file_id", r?.files.length === 1 ? r.files[0].name : "");
				form.set_value(
					"cap",
					r?.cap || (r && data.framework === r.name ? data.cap : null)
				);
				form.set_df_property(
					"cap",
					"description",
					r ? t("其他订单已用 ", "Usado por otras órdenes ") + r.used : ""
				);
				form.set_value("confirmed", 0);
			};
			form.fields_dict.framework.df.onchange = setFiles;
			setFiles();
		} else if (data.choice) form.disable_primary_action();
		form.show();
	}
	const trackPath = "/assets/deeplinkerp_branding/js/procurement_";
	const trackScript = (file) =>
		trackPath +
		file +
		".js?v=" +
		(file === "order_track" ? "261225u1" : "261224c1") +
		"&ext=.js";
	async function showDiscussion(kind, name, step) {
		await frappe.require([trackScript("track"), trackScript("discussion")]);
		return root.DeepLinkProcurementDiscussion(kind, name, step);
	}
	root.DeepLinkProcurementProofs.discuss = showDiscussion;
	async function renderTrack(frm, doc, data, editContract) {
		await frappe.require([trackScript("track"), trackScript("order_track")]);
		if (frm.doc !== doc || frm.dlpOrderTrack !== data) return;
		const panel = root
			.$('<div class="dpt-order"></div>')
			.html(root.DeepLinkOrderTrack(doc, data, t, esc));
		// The compact layout can remove and remount the panel, clearing jQuery handlers.
		panel[0].querySelector("[data-add-unit]")?.addEventListener("click", editContract);
		const wrapper = frm.layout.wrapper;
		// The compact form and the acceptance endpoint load independently.
		const place = () => {
			const heading = wrapper.children(".dlp-purchase-flow").find(".dlp-flow-heading");
			if (heading.length) panel.insertAfter(heading);
			else wrapper.prepend(panel);
		};
		place();
		frm.dlpTrackObserver = new MutationObserver(() => {
			if (frm.doc === doc && frm.dlpOrderTrack === data && !wrapper[0].contains(panel[0]))
				place();
			else if (
				panel.parent()[0] === wrapper[0] &&
				wrapper.children(".dlp-purchase-flow").length
			)
				place();
		});
		frm.dlpTrackObserver.observe(wrapper[0], { childList: true });
	}
	async function overview(frm) {
		if (frm.doc.doctype === "Purchase Order") {
			frm.dlpTrackObserver?.disconnect();
			frm.dlpOrderTrack = null;
			frm.layout?.wrapper?.find(".dpt-order").remove();
		}
		if (frm.is_new() || frm.doc.docstatus === 2) return;
		const { doctype: kind, name, docstatus, modified } = frm.doc;
		const data = await api("overview", { kind, name }, "GET", "procurement_acceptance");
		if (!data || frm.doc.name !== name || frm.doc.modified !== modified) return;
		const refresh = () => frm.reload_doc();
		const editContract = () => contract(kind, name, refresh);
		if (data.journey) {
			frm.dlpOrderTrack = data;
			renderTrack(frm, frm.doc, data, editContract).catch((err) =>
				console.error("Purchase order progress", err)
			);
		}
		if (data.can_contract)
			frm.add_custom_button(t("采购合同", "Contrato de compra"), editContract);
		if (!data.batches.length && !data.lines?.length) return;
		const status = {
			Pending: t("待 BU 审批", "Pendiente de unidad"),
			Returned: t("已退回", "Devuelta"),
			Approved: t("已通过", "Aprobada"),
			Unlinked: t("待关联物流入库", "Vincular recepción logística"),
			Unassigned: t("待补承担 BU", "Falta unidad"),
			Reconcile: t("待财务核对", "Conciliar con Finanzas"),
		};
		function resubmit(b) {
			frappe.prompt(
				[
					{
						...choose(
							"unit",
							t("承担 BU", "Unidad responsable"),
							unitOptions(data),
							b.unit
						),
						reqd: 1,
					},
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: t("重提说明", "Motivo"),
						reqd: 1,
					},
				],
				async (v) => {
					await api(
						"decide",
						{ name: b.name, revision: b.revision, action: "resubmit", ...v },
						"POST",
						"procurement_acceptance"
					);
					await refresh();
				},
				t("重提本批验收", "Reenviar esta recepción"),
				t("重新送审", "Enviar a revisión")
			);
		}
		const jump = (dt, id) =>
			`<a href="${esc(frappe.utils.get_form_link(dt, id))}">${esc(id)}</a>`;
		const lines = (data.lines || [])
			.map(
				(i) =>
					`<span>${esc(i.item_code)} · ${esc(i.received)} / ${esc(i.qty)} ${esc(
						i.uom
					)}</span>`
			)
			.join("　");
		const rows = data.batches
			.map(
				(b, i) => `<p>${jump("Purchase Receipt", b.receipt)} · ${esc(
					b.purchase_order
				)} · ${esc(unitText(data, b.unit) || "—")} · ${esc(status[b.status])}
			${b.unassigned ? t("请配置 BU 验收人", "Asigna un responsable de recepción") : ""}
			${
				b.invoice
					? jump("Purchase Invoice", b.invoice) +
					  " · " +
					  (b.posted ? t("已入账", "Registrada") : t("应付草稿", "Borrador"))
					: ""
			}
			${esc(b.reason || "")} ${
					b.edit
						? `<button class="btn btn-xs btn-default" data-resubmit="${i}">${t(
								"补充并重提",
								"Corregir y reenviar"
						  )}</button>`
						: ""
				}</p>`
			)
			.join("");
		frm.add_custom_button(t("收货与应付", "Recepción y factura"), () => {
			const dialog = new frappe.ui.Dialog({
				title: t("收货与应付", "Recepción y factura"),
				fields: [{ fieldtype: "HTML", fieldname: "batch" }],
			});
			dialog.fields_dict.batch.$wrapper
				.html(`<p>${lines}</p>${rows}`)
				.on("click", "[data-resubmit]", (e) => {
					dialog.hide();
					resubmit(data.batches[Number(e.currentTarget.dataset.resubmit)]);
				});
			dialog.show();
		});
		if (data.can_refresh && !docstatus)
			frm.add_custom_button(t("重新核对预付", "Recalcular anticipo"), async () => {
				if (frm.is_dirty())
					return frappe.msgprint(t("请先保存更改。", "Guarda los cambios."));
				await api(
					"refresh_advances",
					{ invoice: name, modified },
					"POST",
					"procurement_invoice"
				);
				await refresh();
			});
	}
	root.DLPPurchaseContracts = { fields, collect, ask, contract, overview };
	if (root.frappe?.ui?.form?.on)
		for (const type of ["Purchase Order", "Purchase Receipt", "Purchase Invoice"]) {
			frappe.ui.form.on(type, {
				refresh(frm) {
					return overview(frm);
				},
			});
		}

	// Load the shared sheet only on quotation pages.
	function loadQuotation() {
		const path = "/assets/deeplinkerp_branding/";
		return frappe.require([
			path + "css/supplier_quote.css?v=261225q3&ext=.css",
			path + "js/supplier_quote.js?v=261225q3&ext=.js",
		]);
	}
	const views = root.frappe?.listview_settings;
	if (views) {
		// ERPNext assigns its settings when it loads the DocType metadata.
		const configure = function (view) {
			if (!view) return view;
			const refresh = view.refresh;
			view.refresh = async function (list) {
				refresh?.call(this, list);
				if (
					list.view_name !== "List" ||
					!list.can_create ||
					!frappe.model.can_create("Purchase Order")
				)
					return;
				await loadQuotation();
				await root.DeepLinkSupplierQuote.worklist(list);
			};
			return view;
		};
		let current = configure(views["Supplier Quotation"]);
		Object.defineProperty(views, "Supplier Quotation", {
			configurable: true,
			enumerable: true,
			get: () => current,
			set(view) {
				current = configure(view);
			},
		});
	}
	root.frappe?.ui?.form?.on?.("Supplier Quotation", {
		async refresh(frm) {
			const doc = frm.doc;
			await loadQuotation();
			if (doc === frm.doc) root.DeepLinkSupplierQuote?.(frm);
		},
		validate(frm) {
			if (frm.$wrapper.hasClass("sq-demand")) frappe.validated = false;
		},
	});
	// Keep the same file list when the user opens the original ERP document.
	for (const kind of Object.keys(labels)) {
		if (kind === "DLP Sourcing Request") continue;
		root.frappe?.ui?.form?.on?.(kind, {
			refresh(frm) {
				if (frm.is_new()) return;
				if (kind === "Payment Entry" && frm.doc.party_type !== "Supplier") return;
				if (kind === "Material Request" && frm.doc.material_request_type !== "Purchase")
					return;
				if (
					kind === "Stock Entry" &&
					!frm.doc.subcontracting_order &&
					frm.doc.purpose !== "Send to Subcontractor"
				)
					return;
				frm.add_custom_button(t("凭证", "Comprobantes"), () => open(kind, frm.doc.name));
				const step = {
					"Purchase Receipt": "receipt",
					"Purchase Invoice": frm.doc.docstatus === 1 ? "posting" : "draft",
					"Payment Entry": "payment",
					"Material Request": "request",
					"Supplier Quotation": "quote",
				}[kind];
				if (step)
					frm.add_custom_button(t("流程评论", "Comentarios del proceso"), () =>
						showDiscussion(kind, frm.doc.name, step)
					);
			},
		});
	}
	// Native voucher → authorized BU projection; never load the full purchasing record here.
	for (const kind of [
		"Purchase Order",
		"Purchase Receipt",
		"Purchase Invoice",
		"Payment Entry",
		"Journal Entry",
		"Bank Transaction",
	]) {
		root.frappe?.ui?.form?.on?.(kind, {
			async refresh(frm) {
				if (
					frm.is_new() ||
					frm.doc.docstatus !== 1 ||
					(kind === "Payment Entry" && frm.doc.party_type !== "Supplier")
				)
					return;
				const name = frm.doc.name;
				const { message } = await root.frappe.call({
					method: "deeplinkerp_branding.services.bu_order_books.related",
					type: "POST",
					args: { kind, name, summary: 1 },
				});
				if (frm.doc.name !== name) return;
				if (message?.lines) {
					const label = t(
						"含跨公司收货（已收 / 订购）",
						"Recepción entre empresas (recibido / pedido)"
					);
					const lines = message.lines.map((r) =>
						esc(r.item + " · " + r.received + " / " + r.ordered + " " + r.uom)
					);
					frm.dashboard.add_comment(
						"<b>" + label + "</b>　" + lines.join("　"),
						"blue",
						true
					);
				}
				const orders = message?.orders || message || [];
				for (const order of orders)
					frm.add_custom_button(
						t("BU 对账", "Conciliación BU") +
							(orders.length > 1 ? " · " + esc(order) : ""),
						async () => {
							await root.frappe.require(
								"/assets/deeplinkerp_branding/js/bu_dual.js"
							);
							return root.DLPBuDual(order);
						}
					);
			},
		});
	}
	document.addEventListener(
		"click",
		(event) => {
			const el = event.target.closest?.("button.dlp-proof");
			if (!el) return;
			event.preventDefault();
			event.stopPropagation();
			open(el.dataset.proof, el.dataset.ref);
		},
		true
	);
})(globalThis);
