/* Also expanded after a line-comment include by the logistics Desk page. */
window.DLPShipmentSubmit = async function (action, body) {
	const t = (zh, sp) => (frappe.boot.lang?.startsWith("es") ? sp : zh);
	const res = await fetch(
		"/api/method/deeplinkerp_branding.services.logistics_arrival." + action,
		{
			method: "POST",
			headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
			body,
		}
	);
	const result = await res.json().catch(() => ({}));
	if (res.ok && result.message) return result.message;
	let message =
		res.status === 413
			? t("文件过大", "Archivo demasiado grande")
			: t(
					"未能保存，请刷新核对状态",
					"No se pudo guardar. Actualiza para verificar el estado."
			  );
	if (result._server_messages) {
		const last = JSON.parse(result._server_messages).at(-1);
		message = (typeof last === "string" ? JSON.parse(last) : last)?.message || message;
	}
	throw Error(message);
};

window.mountInternationalDesk = function (wrapper, images = {}, openPayables) {
	const es = frappe.boot.lang?.startsWith("es");
	const t = (cn, sp) => (es ? sp : cn);
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: t("物流", "Logística"),
		single_column: true,
	});
	const root = document.createElement("div");
	page.main[0].append(root);
	const panels = window.DeepLinkLogistics;
	const navigation = panels.workspace(wrapper, root, (panel) =>
		view.refresh({
			panel,
			toList:
				panel === navigation.current() &&
				["ledger", "requests", "approvals"].includes(panel),
		})
	);
	wrapper.logisticsPanels = navigation;
	const editorAssets = [
		"/assets/deeplinkerp_branding/vendor/vtable-1.26.9.min.js?v=1.26.9&ext=.js",
		"/assets/deeplinkerp_branding/js/logistics_packing.js?v=20261216.9&ext=.js",
	];
	let editorRequested = false;
	// Let the browser cache the two static files after the list paints. Execute only on edit.
	function prefetchEditor() {
		if (editorRequested || hidden || root.hidden || window.navigator?.connection?.saveData)
			return;
		if (!root.querySelector('[data-act="editSheet"]')) return;
		editorRequested = true;
		for (const href of editorAssets) {
			const link = document.createElement("link");
			link.rel = "prefetch";
			link.as = "script";
			link.href = href;
			document.head.append(link);
		}
	}
	const ask = (fields, label) =>
		new Promise((resolve) => {
			const dialog = frappe.prompt(fields, resolve, label);
			dialog.$wrapper.one("hidden.bs.modal", () => resolve(null));
		});
	const fromBoot = Boolean(frappe.boot.dlp_initial_logistics);
	const { started, request: pending } = panels.takeOpening?.() || {};
	let initial = frappe.boot.dlp_initial_logistics || pending;
	delete frappe.boot.dlp_initial_logistics;
	const request = async (method, args, type = "GET") => {
		if (initial) {
			const raw = initial;
			initial = null;
			if (
				method === "_desk.home" &&
				type === "GET" &&
				args.view === "combined" &&
				args.year === "follow" &&
				!args.start &&
				!args.tab &&
				!args.purchase_order &&
				!args.query &&
				!args.stage &&
				!args.mode &&
				!args.sort
			) {
				let page;
				if (fromBoot) {
					try {
						page = JSON.parse(raw);
					} catch {
						/* Fall back to the same endpoint. */
					}
				} else page = await raw;
				if (page && page.user === frappe.session?.user && Array.isArray(page.rows))
					return page;
			}
		}
		const path = method.startsWith("overseas_costing.")
			? method
			: "deeplinkerp_branding.services.logistics" + method;
		const r = await frappe.call({ method: path, args, type });
		return r.message;
	};
	const api = Object.assign(request, {
		user: frappe.session?.user,
		excelLink: new URL(location.href).searchParams.get("view") === "excel",
		photos: images.viewImages,
		openPayables:
			openPayables &&
			((shipment, apply = false) =>
				openPayables(shipment, (batch) => navigation.select("cost", batch), apply)),
		submitShipment: window.DLPShipmentSubmit,
		thumbnail: (ids, index) =>
			images
				.thumbnails(ids)
				.replace("data-photos=", 'data-act="photos" data-id="' + index + '" data-photos='),
		async edit({ panel, record, native, rows, config, finish }) {
			editorRequested = true;
			await frappe.require(editorAssets);
			panels.packing({
				panel,
				record,
				rows,
				native,
				request,
				finish,
				...images,
				templateFields: config.template_fields,
				goodsFields: config.goods_fields,
				packing: {
					enabled: config.packing,
					headers: config.work_fields,
					states: config.work_states,
					dates: config.work_dates,
				},
			});
		},
		native: (dt, name) => frappe.set_route("Form", dt, name),
		approval: () => {
			frappe.route_options = { lane: "Logistics" };
			frappe.set_route("approval-flows");
		},
		confirm: (msg) =>
			new Promise((resolve) =>
				frappe.confirm(
					msg,
					() => resolve(true),
					() => resolve(false)
				)
			),
		closeDraft: () =>
			new Promise((resolve) => {
				let choice = "cancel";
				const dialog = new frappe.ui.Dialog({
					title: t("关闭物流申请", "Cerrar solicitud de logística"),
					fields: [
						{
							fieldtype: "HTML",
							options: t(
								"物流申请还有未保存的修改，要保存为草稿吗？",
								"Hay cambios sin guardar en la solicitud. ¿Quieres guardarlos como borrador?"
							),
						},
					],
					primary_action_label: t("保存草稿并关闭", "Guardar borrador y cerrar"),
					primary_action() {
						choice = "save";
						dialog.hide();
					},
					secondary_action_label: t("取消", "Cancelar"),
					secondary_action() {
						dialog.hide();
					},
					onhide() {
						resolve(choice);
					},
				});
				dialog.add_custom_action(
					t("不保存并关闭", "Cerrar sin guardar"),
					() => {
						choice = "discard";
						dialog.hide();
					},
					"text-danger"
				);
				dialog.show();
			}),
		toast: (message) => frappe.show_alert({ message, indicator: "blue" }),
		print: () => {
			document.body.classList.add("it-printing");
			window.addEventListener(
				"afterprint",
				() => document.body.classList.remove("it-printing"),
				{
					once: true,
				}
			);
			window.print();
		},
		receipt: () =>
			ask(
				[
					{
						fieldname: "receipt",
						fieldtype: "Link",
						options: "Purchase Receipt",
						label: t("采购入库单", "Recepción de compra"),
						reqd: 1,
					},
				],
				t("关联已有入库", "Vincular recepción")
			),
		download: (args) => {
			const url = "/api/method/deeplinkerp_branding.services.logistics_packing.download?";
			window.location.assign(url + new URLSearchParams(args));
		},
		pick: async (labels) => {
			const opts = labels.map((s, i) => i + 1 + ". " + s);
			const result = await ask(
				[
					{
						fieldtype: "Select",
						fieldname: "selected",
						label: t("选择", "Elegir"),
						options: opts,
						reqd: 1,
					},
				],
				t("核对关联", "Revisar vínculo")
			);
			return opts.indexOf(result?.selected);
		},
		mass: (row) =>
			ask(
				[
					...(!row.weight
						? [
								{
									fieldtype: "Float",
									label: t("本行毛重 (kg)", "Peso bruto de la partida (kg)"),
									fieldname: "weight",
									reqd: 1,
								},
						  ]
						: []),
					...(row.kind === "样品" && !row.department && !row.project
						? [
								{
									fieldtype: "Link",
									options: "Department",
									fieldname: "department",
									label: t("部门", "Departamento"),
								},
								{
									fieldtype: "Link",
									options: "Project",
									fieldname: "project",
									label: t("项目", "Proyecto"),
								},
						  ]
						: []),
				],
				row.item_code || row.description
			),
		configure: async (k) => {
			const express = k === "dhl";
			const v = await ask(
				[
					...(express
						? [
								{
									fieldtype: "Data",
									fieldname: "username",
									label: t("MyDHL 正式用户名", "Usuario de producción MyDHL"),
									reqd: 1,
								},
								{
									fieldtype: "Data",
									fieldname: "account",
									label: t("DHL 付款账号（9 位）", "Cuenta DHL (9 dígitos)"),
									reqd: 1,
								},
						  ]
						: []),
					{
						fieldtype: "Password",
						label: express
							? t("MyDHL 正式密码", "Contraseña de producción")
							: "Traqo API key",
						fieldname: "password",
						reqd: 1,
					},
				],
				t("跟踪配置", "Configurar rastreo")
			);
			if (!v) return;
			const answer = await request(
				express ? "_mydhl.configure" : "overseas_costing.api.ocean.configure",
				v,
				"POST"
			);
			if (answer?.error) frappe.msgprint(frappe.utils.escape_html(answer.error));
		},
		upload: (name) =>
			new Promise((resolve, reject) => {
				const uploader = new frappe.ui.FileUploader({
					doctype: "DLP Shipment",
					docname: name,
					allow_multiple: false,
					is_private: 1,
					allow_toggle_private: false,
					make_attachments_public: false,
					on_success: (file) =>
						file.is_private
							? resolve(file.file_url)
							: reject(Error(t("请上传私有附件", "El archivo debe ser privado"))),
				});
				uploader.dialog?.$wrapper.one("hidden.bs.modal", () =>
					reject(Error(t("已关闭上传", "Carga cerrada")))
				);
			}),
		safe: () => {
			if (panels.safe()) return true;
			frappe.msgprint(t("请先保存本票费用修改", "Guarda los costos antes de salir"));
			return false;
		},
		cost: (host, batch) => {
			host.dataset.batch = batch;
			if (!panels.mount(host, "cost", batch))
				host.textContent = t("无核算权限", "Sin acceso a costos");
		},
		pause: panels.pauseCost,
		ready(cost) {
			navigation.render(cost);
			if (!editorRequested) window.requestIdleCallback?.(prefetchEditor);
			if (
				(fromBoot || started != null) &&
				!window.performance?.getEntriesByName("dlp-logistics-visible").length
			) {
				window.requestAnimationFrame?.(() =>
					window.requestAnimationFrame(() => {
						if (!root.isConnected || !root.querySelector("[data-register]")) return;
						const perf = window.performance;
						const entry = perf.getEntriesByType("navigation")[0];
						perf.mark("dlp-logistics-visible");
						if (!fromBoot) {
							console.info(
								"[Logistics] menu / grid (ms)",
								Math.round(perf.now() - started)
							);
							return;
						}
						// Browser time to the first painted register, without identifiers or business data.
						const lastScript = Math.max(
							0,
							...perf
								.getEntriesByType("resource")
								.filter(
									(r) =>
										r.responseEnd <= entry?.domInteractive &&
										/^(script|link)$/.test(r.initiatorType)
								)
								.map((r) => r.responseEnd)
						);
						console.info(
							"[Logistics] HTML / grid (ms)",
							Math.round(entry?.responseEnd || 0),
							Math.round(perf.now()),
							"request / first byte / interactive",
							Math.round(entry?.requestStart || 0),
							Math.round(entry?.responseStart || 0),
							Math.round(entry?.domInteractive || 0),
							"last resource",
							Math.round(lastScript)
						);
					})
				);
			}
		},
		pageTitle: wrapper.querySelector?.(".page-head .page-title"),
		currentPanel: navigation.current,
		canOpen: navigation.canOpen,
		showPanel(panel, replace) {
			const host = root.querySelector("[data-cost]");
			const wasPaused = root.hidden;
			if (host && ["cost", "compare"].includes(panel)) panels.pauseCost(host);
			navigation.select(panel, undefined, replace);
			if (host && !root.hidden && (replace || wasPaused))
				panels.mount(host, "cost", host.dataset.batch);
		},
	});
	const view = window.InternationalDesk(root, api, es);
	// Desk can close a background tab even while this Frappe Page is hidden.
	Object.assign(panels.tabs, view.tabLifecycle);
	const costPanel = root.parentNode?.querySelector?.(":scope > .dlp-logistics-cost");
	if (costPanel) costPanel.shipmentTimeline = view.shipmentTimeline;
	let hidden = false;
	$(wrapper).on("hide", () => {
		hidden = true;
		const host = root.querySelector("[data-cost]");
		if (host) panels.pauseCost(host);
	});
	window.addEventListener("beforeunload", (event) => {
		if (!view.current().dirty && panels.safe()) return;
		event.preventDefault();
		event.returnValue = "";
	});
	return {
		refresh() {
			const options = {
				...Object.fromEntries(new URL(location.href).searchParams),
				...frappe.route_options,
			};
			for (const k of ["arrange", "purchase_order", "ticket", "panel"])
				if (frappe.route_options) delete frappe.route_options[k];
			// Only a bare return to the workspace resumes its last panel. Tabs have an explicit target.
			const resume = hidden && !options.panel && !history.state?.logistics;
			hidden = false;
			return view.refresh({
				...options,
				panel: resume ? navigation.current() : options.panel || "ledger",
				replace: true,
			});
		},
	};
};
