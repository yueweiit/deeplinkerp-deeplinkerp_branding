/* global frappe, __ */
(() => {
	"use strict";
	const panels = { cost: "overseas-cost-workbench", compare: "air-sea-cost-comparison" };
	const titles = {
		ledger: "物流跟踪",
		requests: "物流申请",
		approvals: "物流审批",
		contacts: "收寄件地址簿",
		cost: "综合成本核算",
		compare: "空运海运成本对比",
		settings: "物流设置",
	};

	// Desk tab identities are not Frappe routes. Keep existing links and one live workspace.
	let activeWorkspace;
	const tabs = {
		current() {
			if (!activeWorkspace) return [];
			const key = activeWorkspace.current();
			return key === "ledger" ? ["logistics"] : ["logistics", key];
		},
		title: ([, key = "ledger"]) => __(titles[key]),
		canRestore([, key]) {
			if (!frappe.boot.page_info?.logistics) return false;
			if (!key || ["contacts", "requests", "approvals"].includes(key)) return true;
			if (key === "settings") return frappe.session.user === "Administrator";
			return Object.hasOwn(panels, key) && Boolean(frappe.boot.page_info[panels[key]]);
		},
		link: ([, key]) => "/desk/logistics" + (key ? "?panel=" + key : ""),
		open([, key = "ledger"]) {
			if (
				activeWorkspace &&
				frappe.get_route()[0] === "logistics" &&
				!window.DLPDeskFirstLoad?.pending()
			)
				return activeWorkspace.open(key);
			return frappe.set_route("logistics", { panel: key });
		},
	};

	// Older module icons encoded the query as part of the Desk page name.
	// Repair the current history entry before Frappe resolves the initial route.
	const legacyPanel = /^\/desk\/logistics%3Fpanel%3D([a-z]+)$/i.exec(location.pathname)?.[1];
	if (legacyPanel && Object.hasOwn(titles, legacyPanel)) {
		const url = new URL(location.href);
		url.pathname = "/desk/logistics";
		url.searchParams.set("panel", legacyPanel);
		history.replaceState(history.state, "", url.href);
	}

	// When entering from another Desk module, Frappe may still be loading the
	// Page definition. Start the same read once, only for this actual navigation.
	let opening;
	frappe.router?.on?.("change", () => {
		opening = null;
		if (
			frappe.get_route()?.[0] !== "logistics" ||
			frappe.pages?.logistics ||
			!frappe.boot.page_info?.logistics ||
			frappe.boot.dlp_initial_logistics ||
			location.search ||
			Object.keys(frappe.route_options || {}).length ||
			!frappe.session?.user ||
			window.navigator?.onLine === false
		)
			return;
		const started = window.performance?.now();
		const request = Promise.resolve(
			frappe.call({
				method: "deeplinkerp_branding.services.logistics_desk.home",
				type: "GET",
				args: { view: "combined", year: "follow" },
			})
		).then((r) => r.message);
		// The user may navigate away before the Page can consume the promise.
		request.catch(() => {});
		opening = { started, request };
	});
	function takeOpening() {
		const pending = opening;
		opening = null;
		return pending;
	}

	let badgesLoading = false;
	function decorateModules() {
		if (!window.frappe?.boot || !document.body) return;
		// Remove the solid tile while retaining the original glyph, including its negative space.
		if (!document.getElementById("dlp-white-mark")) {
			const defs = document.createElementNS("http://www.w3.org/2000/svg", "svg");
			defs.setAttribute("width", "0");
			defs.setAttribute("height", "0");
			defs.setAttribute("aria-hidden", "true");
			defs.style.position = "absolute";
			defs.innerHTML = `<defs><filter id="dlp-white-mark" color-interpolation-filters="sRGB">
				<feColorMatrix values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  3.4 0 0 0 -0.65"/>
			</filter></defs>`;
			document.body.append(defs);
		}
		const finance = frappe.boot.desktop_icons?.some(
			(i) => i.name === "Finance Center" && !Number(i.hidden)
		)
			? "Finance Center"
			: "China Finance";
		for (const [name, key, label] of [
			[
				"Logistics",
				"logistics",
				frappe.boot.lang === "zh" || frappe.boot.lang?.startsWith("zh-")
					? "物流"
					: __("Logistics"),
			],
			[finance, "finance", __("Finance")],
			["Deeplinkerp Settings", null, __("Settings")],
		]) {
			const header = document.querySelector(".body-sidebar .sidebar-header");
			if (header && frappe.app?.sidebar?.sidebar_title === name) {
				const title = header.querySelector(".header-title");
				const subtitle = header.querySelector(".header-subtitle");
				if (title && title.textContent.trim() !== label) title.textContent = label;
				if (key === "logistics" && subtitle?.textContent.trim() === "Deeplinkerp Branding")
					subtitle.textContent = "DeepLinkERP";
				const logo = header.querySelector(".header-logo img");
				const path = "/assets/deeplinkerp_branding/images/" + key + ".svg?v=20261214";
				if (key && logo && logo.getAttribute("src") !== path) logo.src = path;
			}
			const selector = [
				'.custom-filters-right-sidebar-item[data-icon-label="' + name + '"]',
				'.dlp-mes-navigation__row[data-module-name="' + name + '"]',
				'.desktop-icon[data-id="' + name + '"]',
			].join(",");
			for (const item of document.querySelectorAll(selector)) {
				const caption = item.querySelector(
					".custom-filters-right-sidebar-item-label,.dlp-mes-navigation__label,.icon-title"
				);
				if (caption && caption.textContent.trim() !== label) caption.textContent = label;
				for (const attr of ["title", "data-original-title", "aria-label"]) {
					if (item.hasAttribute(attr) && item.getAttribute(attr) !== label)
						item.setAttribute(attr, label);
				}
				if (!key) continue;
				for (const visual of item.querySelectorAll(
					":scope > .custom-filters-right-sidebar-item-icon,:scope > .dlp-mes-navigation__icon,:scope > .icon-container"
				)) {
					if (visual.querySelector(".dlp-module-mark")) continue;
					const img = document.createElement("img");
					img.className = "dlp-module-mark";
					img.alt = "";
					img.src = "/assets/deeplinkerp_branding/images/" + key + ".svg?v=20261214";
					visual.replaceChildren(img);
				}
			}
		}
		if (window.DeepLinkApprovalBadges) window.DeepLinkApprovalBadges.paint();
		else if (
			!badgesLoading &&
			frappe.session?.user &&
			frappe.session.user !== "Guest" &&
			frappe.require
		) {
			badgesLoading = true;
			frappe.require("/assets/deeplinkerp_branding/js/approval_badges.js?v=1&ext=.js");
		}
	}

	// Use the authorized Frappe Page definitions without creating another Desk page.
	const factories = { cost: "createOverseasCostPanel", compare: "createAirSeaComparisonPanel" };
	const assets = new Map();
	function preparePanel(key) {
		const factory = factories[key];
		if (frappe[factory]) return Promise.resolve();
		if (!assets.has(key)) {
			const request = (async () => {
				let page = frappe.boot.dlp_logistics_panel;
				if (page?.name !== panels[key]) {
					const response = await frappe.call({
						method: "deeplinkerp_branding.services.logistics_ledger.panel_assets",
						cache: true,
						args: { name: panels[key] },
						type: "GET",
						silent: true,
					});
					page = response.message;
				}
				if (!page?.script) throw new Error(__("请刷新页面后重试。"));
				if (!frappe[factory]) {
					frappe.dom.eval(page.script);
					frappe.dom.set_style(page.style, "dlp-logistics-" + key + "-style");
				}
				if (!frappe[factory]) throw new Error(__("请刷新页面后重试。"));
			})().finally(() => assets.delete(key));
			assets.set(key, request);
		}
		return assets.get(key);
	}

	async function loadPanel(key, host, ready, retryLoad) {
		const status = document.createElement("div");
		status.className = "dlp-logistics-status";
		status.setAttribute("role", "status");
		status.textContent = __("加载中");
		host.replaceChildren(status);
		let placeholder = status;
		try {
			await preparePanel(key);
			// Switching panels or selecting another shipment replaces this loading indicator.
			if (status.parentNode !== host) return;
			placeholder = document.createElement("div");
			host.replaceChildren(placeholder);
			ready(frappe[factories[key]](placeholder));
		} catch (error) {
			if (placeholder.parentNode !== host) return;
			status.textContent = __("请刷新页面后重试。");
			const retry = document.createElement("button");
			retry.type = "button";
			retry.className = "btn btn-default btn-sm ml-2";
			retry.textContent = __("重试");
			retry.onclick = retryLoad;
			status.append(retry);
			host.replaceChildren(status);
			console.error(error);
		}
	}

	// The approval and the invoice are evidence of a charge, not separate amounts to add.
	function feeApprovals(links, slot) {
		const approvals = new Map();
		for (const item of links || []) {
			if (
				item.slot === slot &&
				item.kind === "approval" &&
				item.url?.startsWith("dingtalk://dingtalkclient/page/link?url=")
			) {
				approvals.set(item.number, item.url);
			}
		}
		return approvals;
	}

	function feeNotes(links, slot, fee, t) {
		const status = fee?.amount_status || fee?.status;
		const value = Number(fee?.applied_amount ?? fee?.amount);
		const pending =
			["clearance_fee", "tax_certificate"].includes(slot) &&
			(status === "MISSING" || (status === "ESTIMATED" && !value));
		const notes = pending
			? [t("待核对 · 未确认是否另收", "Por revisar · Cargo sin confirmar")]
			: [];
		const groups = new Map();
		for (const item of links || []) {
			if (item.slot !== slot) continue;
			const key = item.currency + " " + Number(item.amount).toFixed(2);
			if (!groups.has(key)) groups.set(key, []);
			groups.get(key).push(item);
		}
		for (const [amount, items] of groups) {
			const sources = new Set();
			for (const i of items) {
				if (i.kind === "bill") {
					sources.add(
						[
							t("货代账单", "Factura de flete"),
							i.file,
							i.sheet,
							i.row && t("第 " + i.row + " 行", "Fila " + i.row),
						]
							.filter(Boolean)
							.join(" · ")
					);
				} else if (i.kind === "erp") {
					sources.add(
						"ERP " +
							i.number +
							" · " +
							({
								back: t("已退回", "Devuelto"),
								pending: t("审批中", "En revisión"),
								approved: t("已通过", "Aprobado"),
								paid: t("已付款", "Pagado"),
							}[i.state] || t("待核对", "Por revisar"))
					);
				} else {
					sources.add(
						t("钉钉 ", "DingTalk ") +
							i.number +
							" · " +
							(i.pending ? t("审批中", "En revisión") : t("已通过", "Aprobado"))
					);
				}
			}
			const item = items[0];
			const sameCurrency =
				(fee?.currency === "CNY" ? "RMB" : fee?.currency) === item.currency;
			const diff = Math.round(Number(item.amount) * 100) - Math.round(value * 100);
			const comparable =
				sameCurrency && value > 0 && ["ACTUAL", "ESTIMATED"].includes(status);
			const several =
				items.filter((i) => i.kind !== "bill").length > 1 ||
				items.filter((i) => i.kind === "bill").length > 1;
			const check =
				status === "INCLUDED"
					? t("已包含 · 不另计", "Incluido · Sin cargo adicional")
					: status === "NOT_INCURRED"
					? t("未发生 · 不计费", "No incurrido · Sin cargo")
					: several
					? t("多条记录 · 待核对", "Varias partidas · Por revisar")
					: comparable && diff === 0 && groups.size === 1
					? t("与当前金额一致", "Importe coincidente")
					: t("待核对", "Por revisar") +
					  (comparable && diff
							? t(" · 与当前差额 ", " · Diferencia ") +
							  (diff > 0 ? "+" : "") +
							  (diff / 100).toFixed(2)
							: "");
			notes.push([amount, check, ...sources].join(" · "));
		}
		return notes;
	}

	// Keep the native workbench's fee editor, lease, evidence review and private preview.
	function installFeeColumns(view) {
		if (!view.renderMaterialFeeTable) return;
		const t = (zh, es) =>
			/^es/i.test(frappe.boot.lang || frappe.boot.user?.language || "") ? es : zh;
		const api = "deeplinkerp_branding.services.logistics_costs.";
		const fetch = view.fetchMaterialFeeSnapshot.bind(view);
		const render = view.renderMaterialFeeTable.bind(view);
		let context = {},
			uploads = Promise.resolve();
		view.fetchMaterialFeeSnapshot = async (batch, version, state, force) => {
			if (version || force) {
				if (context.batch !== batch || (version && context.version !== version))
					context = {};
				return fetch(batch, version, state, force);
			}
			const result = await view.call(api + "open_workspace", {
				batch_name: batch,
				page: state.page,
				page_length: state.pageLength,
			});
			if (view.detailState.batchName === batch)
				context = {
					batch,
					version: result.batch?.current_version,
					links: result.fee_links,
					verify: result.can_verify_fees,
					write: result.can_add_document,
					refs: result.fee_intake?.references || [],
				};
			return result;
		};

		function addColumn(table) {
			const head = table.tHead.rows[0];
			const label = document.createElement("th");
			label.textContent = t("凭证 ", "Doc. ") + (head.cells.length - 4);
			label.className = "dlp-proof-cell";
			head.insertBefore(label, head.lastElementChild);
			for (const row of table.tBodies[0].rows) {
				if (row.cells.length === 1) row.cells[0].colSpan++;
				else row.insertCell(row.cells.length - 1).className = "dlp-proof-cell";
			}
		}
		function proof(cell, doc) {
			const link = document.createElement("button");
			link.type = "button";
			link.title = link.textContent = doc.file_name || doc.attachment;
			link.dataset.action = "mf-preview-evidence";
			link.dataset.fileUrl = doc.file_url || "";
			link.dataset.fileName = link.title;
			const state = document.createElement("small");
			state.textContent = doc.reference
				? t("钉钉参考", "Referencia DingTalk")
				: doc.validation_status === "VALID"
				? t("已核对", "Validado")
				: doc.validation_status === "INVALID"
				? t("无效", "No válido")
				: t("待核对", "Por validar");
			cell.append(link, state);
		}
		view.renderMaterialFeeTable = (fees) => {
			const fragment = document.createElement("template");
			fragment.innerHTML = render(fees);
			const table = fragment.content.querySelector(".ocw-mf-fee-table");
			if (!table) return fragment.innerHTML;
			table.tHead.rows[0].cells[3].textContent = t("凭证状态", "Comprobantes");
			const candidates = new Map(
				(view.materialFeeState.fees?.evidence_candidates || []).map((file) => [
					file.attachment,
					file,
				])
			);
			const byKey = new Map(fees.map((f) => [f.logical_fee_key, f]));
			for (const row of table.tBodies[0].rows) {
				const action = row.querySelector('[data-action="mf-link-evidence"]');
				const key =
					action?.dataset.feeKey ||
					row.querySelector("[data-mf-fee-status]")?.dataset.feeKey;
				const fee = byKey.get(key);
				if (!fee) continue;
				const status = row.querySelector("[data-mf-fee-status]");
				if (status && !context.verify) {
					status.querySelector('[value="ACTUAL"]').disabled = true;
					if (status.value === "ACTUAL") {
						status.disabled = true;
						row.querySelectorAll("[data-mf-fee-input]").forEach(
							(input) => (input.disabled = true)
						);
					}
				}
				if (
					String(fee.amount_revision || "").startsWith("oa:") &&
					fee.amount_status === "ESTIMATED"
				) {
					const note = document.createElement("small");
					note.className = "dlp-oa-estimate";
					note.textContent = t(
						"钉钉暂估 · 待财务核对",
						"Estimado de DingTalk · Por validar"
					);
					row.cells[0].append(note);
				}
				const docs = new Map();
				const slot =
					{
						customs_clearance_fee: "clearance_fee",
						import_tax: "tax_certificate",
						international_sea_freight: "bill",
						international_air_freight: "bill",
						international_express_fee: "bill",
					}[key] || key;
				if (!view.materialFeeState.settlementData?.historical) {
					for (const text of feeNotes(context.links, slot, fee, t)) {
						const note = document.createElement("small");
						note.className = "dlp-oa-estimate";
						note.textContent = text;
						row.cells[0].append(note);
					}
					for (const [number, url] of feeApprovals(context.links, slot)) {
						const link = document.createElement("a");
						link.href = url;
						link.title = number;
						link.textContent = t("查看审批", "Ver solicitud");
						row.cells[0].append(" ", link);
					}
				}
				for (const doc of fee.evidence || []) {
					if (doc.attachment && doc.validation_status !== "UNLINKED")
						docs.set(doc.attachment, { ...candidates.get(doc.attachment), ...doc });
				}
				for (const ref of context.refs || []) {
					const file = candidates.get(ref.attachment);
					if (ref.key === key && !docs.has(ref.attachment) && file && !file.audit_only)
						docs.set(ref.attachment, { ...file, reference: true });
				}
				let i = 4;
				for (const file of docs.values()) {
					if (i === row.cells.length - 1) addColumn(table);
					proof(row.cells[i++], file);
				}
				if (
					!context.write ||
					view.detailState.readOnly ||
					view.detailState.readonly ||
					view.materialFeeState.settlementData?.historical ||
					Number(fee.is_final) ||
					!status
				)
					continue;
				const button = document.createElement("button");
				button.type = "button";
				button.className = "dlp-proof-upload";
				button.dataset.pickProof = key;
				const label =
					{
						freight_invoice: t("上传运费账单", "Subir factura de flete"),
						customs_declaration: t("上传清关费凭证", "Subir despacho"),
						tax_certificate: t("上传完税凭证", "Subir comprobante fiscal"),
					}[fee.required_evidence_role] || t("上传凭证", "Subir comprobante");
				button.textContent = label;
				button.title = label + " · " + row.cells[0].querySelector("strong").textContent;
				row.cells[3].querySelector("span").after(button);
				if (!docs.size) row.cells[3].querySelector("small")?.remove();
				action.textContent = t("关联与核对", "Vincular y validar");
			}
			return fragment.innerHTML;
		};
		view.$root.on("click", "[data-pick-proof]", async ({ currentTarget: button }) => {
			const key = button.dataset.pickProof;
			const batch = view.getDetailBatch(),
				version = view.detailState.versionName;
			const fee = view.findMaterialFee(key);
			if (!fee || batch.current_version !== version) return;
			try {
				if (!(await view.ensureEditSession())) return;
				const token = view.detailState.editToken;
				const type = view.detectManualDocumentLogisticsType(batch);
				const slot = {
					code: "fee_evidence_" + key,
					label: fee.expense_category || key,
					attachmentType: "Other",
				};
				new frappe.ui.FileUploader({
					allow_multiple: true,
					allow_toggle_private: false,
					make_attachments_public: false,
					on_success(file) {
						uploads = uploads
							.then(async () => {
								if (
									view.detailState.batchName !== batch.name ||
									token !== view.detailState.editToken
								)
									throw new Error(
										t(
											"请回到原批次核对上传资料",
											"Vuelve al lote para revisar el archivo"
										)
									);
								const result = await view.registerManualDocumentAttachment(
									batch,
									null,
									type,
									slot,
									file
								);
								if (!result?.attachment?.name) return;
								await view.call(api + "add_fee_document", {
									batch: batch.name,
									version,
									key,
									attachment: result.attachment.name,
									edit_token: token,
									expected_modified: view.detailState.expectedModified,
								});
								if (view.detailState.batchName === batch.name)
									await view.refreshMaterialFeeData();
							})
							.catch((error) => view.showError(error));
					},
				});
			} catch (error) {
				view.showError(error);
			}
		});
	}

	// One workbench instance owns edits, freshness checks and the active batch in both views.
	let cost;
	let activeCostHost;
	function canSwitchBatch(batch) {
		if (!batch || batch === cost?.detailState.batchName || !cost?.hasPendingBatchChanges())
			return true;
		frappe.msgprint(__("请先回到海外成本核算，保存当前批次的修改后再切换。"));
		return false;
	}
	function pauseCost(host) {
		if (activeCostHost !== host) return;
		activeCostHost = null;
		if (!cost) {
			host.replaceChildren();
			return;
		}
		cost.hideLogisticsPanel();
		// Detach before Frappe clears a form field, preserving the workbench's event handlers.
		cost.wrapper.remove();
	}
	function showCost(host, batch) {
		if (activeCostHost && activeCostHost !== host) pauseCost(activeCostHost);
		activeCostHost = host;
		if (!cost) {
			loadPanel(
				"cost",
				host,
				(instance) => {
					cost = instance;
					installFeeColumns(cost);
					cost.showLogisticsPanel(batch);
				},
				() => showCost(host, batch)
			);
			return;
		}
		if (cost.wrapper.parentNode !== host) host.replaceChildren(cost.wrapper);
		cost.showLogisticsPanel(batch);
	}

	// DLP Shipment loads this entry point from the cached DocType script.
	function mount(host, panel, batch) {
		if (panel !== "cost" || !frappe.boot.page_info?.[panels.cost] || !canSwitchBatch(batch))
			return false;
		host.classList.add("dlp-logistics-cost");
		showCost(host, batch);
		return true;
	}

	function workspace(wrapper, ledger, navigate) {
		const nav = document.createElement("div");
		nav.className = "dlp-logistics-switch";
		nav.setAttribute("role", "group");
		nav.setAttribute("aria-label", __("物流"));
		nav.hidden = true;
		if (!navigate) ledger.before(nav);
		const views = { ledger };
		const buttons = {};
		const labels = { ledger: "物流台账", cost: "海外成本核算", compare: "空运海运成本对比" };
		let allowed = false;
		let selected = "ledger";
		let warmupScheduled = false;
		const positions = {};
		let comparison;
		function showComparison() {
			if (comparison) {
				comparison.show();
				return;
			}
			loadPanel(
				"compare",
				views.compare,
				(instance) => {
					comparison = instance;
				},
				showComparison
			);
		}
		function pauseSelected() {
			if (selected === "cost") pauseCost(views.cost);
			if (selected === "compare") {
				if (comparison) comparison.hide();
				else views.compare.replaceChildren();
			}
		}
		const canOpen = (key) =>
			key === "ledger" ||
			Boolean(allowed && Object.hasOwn(panels, key) && frappe.boot.page_info?.[panels[key]]);
		function select(key, batch, replace = false) {
			if (
				!canOpen(key) &&
				!(navigate && ["contacts", "settings", "requests", "approvals"].includes(key))
			)
				key = "ledger";
			const host = views[key] || ledger;
			const changeBatch = batch && batch !== cost?.detailState.batchName;
			if (key === "cost" && !canSwitchBatch(batch)) return;
			const changed = selected !== key;
			if (changed) {
				positions[selected] = window.scrollY;
				pauseSelected();
			}
			selected = key;
			for (const [name, section] of Object.entries(views)) {
				section.hidden = section !== host;
				buttons[name].setAttribute("aria-pressed", String(name === key));
			}
			if (key === "cost" && (activeCostHost !== host || batch)) showCost(host, batch);
			if (
				key === "compare" &&
				(changed || !host.firstChild || comparison?.active === false)
			) {
				showComparison();
			}
			if (changed || changeBatch) {
				window.scrollTo({
					top: changeBatch ? 0 : positions[key] || 0,
					behavior: "instant",
				});
			}
			const current = new URL(location.href);
			if (!current.pathname.endsWith("/logistics")) return;
			if (key === "ledger") current.searchParams.delete("panel");
			else current.searchParams.set("panel", key);
			if (navigate) {
				for (const arg of ["ticket", "arrange", "purchase_order"])
					current.searchParams.delete(arg);
				const method =
					replace || current.href === location.href ? "replaceState" : "pushState";
				history[method]({ ...history.state, logistics: key }, "", current.href);
			} else if (current.href !== location.href)
				history.replaceState(history.state, "", current.href);
			markActive();
			activeWorkspace = controller;
			window.CustomFiltersDeskTabs?.on_route_change();
		}
		function entry(anchor) {
			if (!anchor || !anchor.href) return;
			const url = new URL(anchor.href);
			if (url.origin === location.origin && url.pathname === "/desk/logistics")
				return url.searchParams.get("panel") || "ledger";
		}
		function markActive() {
			if (frappe.get_route()?.[0] !== "logistics") return;
			// Cached Desk pages can retain the previous module's sidebar.
			const sidebar = frappe.app?.sidebar;
			const title = frappe.boot.workspace_sidebar_item?.logistics?.label;
			if (title && sidebar && sidebar.sidebar_title !== title) sidebar.setup(title);
			for (const a of document.querySelectorAll(".body-sidebar-container a.item-anchor")) {
				const key = entry(a);
				if (!key) continue;
				const item = a.closest(".standard-sidebar-item");
				if (!item) continue;
				const caption = a.querySelector(".sidebar-item-label");
				if (
					!navigate &&
					key === "cost" &&
					caption &&
					caption.textContent.trim() !== __(labels.cost)
				)
					caption.textContent = __(labels.cost);
				item.classList.toggle("active-sidebar", key === selected);
				item.dataset.logisticsSelected = String(key === selected);
				if (key === selected) a.setAttribute("aria-current", "page");
				else a.removeAttribute("aria-current");
			}
		}
		for (const [key, label] of Object.entries(labels)) {
			if (key !== "ledger") {
				const host = document.createElement("div");
				host.hidden = true;
				host.className = "dlp-logistics-" + key;
				ledger.after(host);
				views[key] = host;
			}
			const button = document.createElement("button");
			button.type = "button";
			button.dataset.panel = key;
			button.textContent = __(label);
			button.addEventListener("click", () => select(key));
			nav.append(button);
			buttons[key] = button;
		}
		document.addEventListener(
			"click",
			(event) => {
				if (
					!wrapper.isConnected ||
					frappe.get_route()?.[0] !== "logistics" ||
					event.button ||
					event.metaKey ||
					event.ctrlKey ||
					event.shiftKey ||
					event.altKey
				)
					return;
				const key = entry(event.target.closest(".body-sidebar-container a.item-anchor"));
				if (!key || (!navigate && !canOpen(key))) return;
				event.preventDefault();
				event.stopPropagation();
				controller.open(key);
				if (window.innerWidth < 768) frappe.app.sidebar?.close?.();
			},
			true
		);
		$(wrapper).on("hide", () => {
			if (activeWorkspace === controller) activeWorkspace = null;
			pauseSelected();
			document
				.querySelectorAll("[data-logistics-selected]")
				.forEach((r) => r.removeAttribute("data-logistics-selected"));
		});
		const controller = {
			open: (key) => (navigate ? navigate(key) : select(key)),
			select,
			markActive,
			canOpen,
			current: () => selected,
			render(granted) {
				allowed = Boolean(granted);
				if (navigate) return;
				for (const key of Object.keys(views)) buttons[key].hidden = !canOpen(key);
				nav.hidden = !canOpen("cost") && !canOpen("compare");
				if (frappe.get_route()?.[0] === "logistics") {
					const panel =
						frappe.route_options?.panel ||
						new URL(location.href).searchParams.get("panel");
					if (frappe.route_options?.panel) delete frappe.route_options.panel;
					select(panel || "ledger");
					if (!warmupScheduled && !nav.hidden && selected === "ledger") {
						warmupScheduled = true;
						const warmup = async () => {
							for (const key of Object.keys(panels)) {
								if (
									frappe.get_route()?.[0] !== "logistics" ||
									selected !== "ledger" ||
									window.navigator?.connection?.saveData ||
									document.hidden
								)
									return;
								if (canOpen(key)) await preparePanel(key).catch(() => {}); // Retry visibly when opened.
							}
						};
						if (window.requestIdleCallback)
							window.requestIdleCallback(warmup, { timeout: 1500 });
						else window.setTimeout(warmup, 250);
					}
				}
			},
		};
		// The server checked both the Page and cost permissions for this direct link.
		const panel = new URL(location.href).searchParams.get("panel");
		if (
			!navigate &&
			frappe.boot.dlp_logistics_panel?.name &&
			frappe.boot.dlp_logistics_panel.name === panels[panel]
		) {
			controller.render(true);
		}
		return controller;
	}

	window.DeepLinkLogistics = {
		mount,
		pauseCost,
		workspace,
		decorateModules,
		tabs,
		installFeeColumns,
		takeOpening,
		feeNotes,
		feeApprovals,
		safe: () => !cost?.hasPendingBatchChanges?.(),
	};
})();
