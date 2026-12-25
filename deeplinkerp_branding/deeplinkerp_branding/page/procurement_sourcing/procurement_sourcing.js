/* global frappe */
for (const route of [
	"procurement-sourcing",
	"procurement-approvals",
	"procurement-nonproduction",
	"procurement-trade",
	"procurement-project-requests",
	"procurement-quotations",
	"procurement-services",
	"procurement-service-quotes",
]) {
	if (!frappe.pages[route]) continue;
	// {% include "deeplinkerp_branding/public/js/procurement_track.js" %}
	// Frappe's standard Page loader expands these includes alongside the page-scoped CSS.
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_views.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_variants.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_detail.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_dialogs.js" %}

	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_group.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_agency.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_services.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_shortages.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_paste.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_bulk.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_assignment.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_ledger.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_approvals.js" %}
	// {% include "deeplinkerp_branding/deeplinkerp_branding/page/procurement_sourcing/sourcing_comparison.js" %}
	const quoteAlias =
		route === "procurement-quotations" || route === "procurement-service-quotes";
	const approvalDesk = route === "procurement-approvals";
	const serviceDesk = route === "procurement-service-quotes" || route === "procurement-services";
	const baseRoute = serviceDesk ? "procurement-services" : "procurement-sourcing";
	const routes = {
		Production: "procurement-sourcing",
		Daily: "procurement-nonproduction",
		Trade: "procurement-trade",
		Projects: "procurement-project-requests",
		Service: "procurement-services",
	};
	const stream =
		Object.keys(routes).find((key) => routes[key] === route) ||
		(serviceDesk ? "Service" : "Production");
	const projectDesk = stream === "Projects";
	function requestRoute(doc) {
		if (doc.service || doc.ding_stage === "service") return routes.Service;
		if (doc.ding_stage && doc.ding_stage !== "ready")
			return serviceDesk ? routes.Production : route;
		return routes[doc.purchase_type] || (serviceDesk ? routes.Production : route);
	}
	const service = "deeplinkerp_branding.services.procurement_sourcing.";
	const es = /^es(?:[-_]|$)/i.test(frappe.boot.lang || frappe.lang || "");
	const t = (zh, mx) => (es ? mx : zh);
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const {
		bar: progressBar,
		button: noteButton,
		batchState,
		fulfilmentSteps,
		flowEvent,
	} = globalThis.DeepLinkPurchaseTrack(t, esc);
	const typeLabels = {
		Production: t("生产性采购", "Compras para producción"),
		Daily: t("非生产性采购", "Compras no productivas"),
		Trade: t("贸易采购", "Compras para reventa"),
		Projects: t("设备工程与研发", "Equipos, obras e I+D"),
		Service: t("服务采购", "Compra de servicios"),
	};
	function categoryLabel(value) {
		const text = String(value || "").trim();
		const match = text.match(/^([\u3400-\u9fff/、（）]+)\s*([A-Za-zÁÉÍÓÚÑáéíóúñ].*)$/u);
		return match ? match[es ? 2 : 1].trim() : text;
	}
	const title = approvalDesk
		? t("采购审批", "Aprobaciones de compra")
		: projectDesk
		? t("设备工程与研发需求", "Solicitudes de equipos, obras e I+D")
		: typeLabels[stream];
	const businessUnitLabel = t("签约公司", "Empresa contratante");
	const submitDemandLabel = t("送审", "Enviar");
	const progressLabel = t("审批进度", "Seguimiento de aprobación");
	const quoteActionLabel = t("报价", "Cotizar");
	const submitActions = ["continue_purchase", "start_demand_review"];
	const pageSize = 30;
	const sources = {
		OA: t("钉钉采购支出", "Gasto de compra de DingTalk"),
		Manual: t("自主发起", "Solicitud manual"),
		"Material Request": t("缺料需求", "Faltante de material"),
	};
	const loading = t("正在读取…", "Cargando…");
	const failed = t("未能读取数据。", "No se pudieron cargar los datos.");
	const saveFailed = t(
		"未能确认保存结果，请刷新核对。",
		"No se pudo confirmar el cambio. Actualiza para verificarlo."
	);

	async function api(method, args, type) {
		const result = await frappe.call({ method: service + method, args, type });
		if (result.exc || !result.message) throw new Error(method);
		return result.message;
	}

	class SourcingDesk {
		constructor(wrapper) {
			const page = frappe.ui.make_app_page({ parent: wrapper, title, single_column: true });
			this.root = document.createElement("section");
			this.root.className = "dlp-sourcing";
			this.root.lang = es ? "es-MX" : "zh-CN";
			page.main[0].append(this.root);
			this.filters = ledgerFilters();
			this.archive = { search: "", company: "", kind: serviceDesk ? "service" : "lane" };
			this.start = this.revision = 0;
			this.root.addEventListener("click", (event) => {
				const target = event.target.closest("button[data-act]");
				if (target && !target.disabled && !this.busy) this.act(target);
			});
		}

		get reviewRoot() {
			return approvalDesk ? this.root.querySelector("[data-review-detail]") : this.root;
		}

		async show() {
			const [, path, view] = frappe.get_route();
			const limited =
				frappe.session?.user !== "Administrator" &&
				Array.isArray(frappe.user_roles) &&
				!frappe.user_roles.some((r) => ["Purchase User", "Purchase Manager"].includes(r));
			if (quoteAlias) {
				// Keep bookmarks and previously sent links working on the same request.
				const mode = view || (limited && path ? "review" : "");
				return frappe.set_route(
					baseRoute,
					path || "quotes",
					...(mode && mode !== "quote" ? [mode] : [])
				);
			}
			const revision = ++this.revision;
			this.doc = null;
			this.actions = [];
			this.tab = !view ? path : null;
			this.root.innerHTML = backLink() + notice(loading);
			try {
				if (approvalDesk) {
					if (path && this.reviewPath !== path) {
						this.reviewed = false;
						this.reviewName = path;
						this.filters = { ...this.filters, search: path, stage: "", category: "" };
						this.chosen?.clear();
					}
					this.reviewPath = path;
					return await showApprovals(this, revision);
				}
				if (serviceDesk && path === "order" && view) {
					const doc = await groupApi(
						"procurement_services.acceptance_detail",
						{ order: view },
						"GET"
					);
					if (revision !== this.revision) return;
					this.doc = doc;
					this.root.innerHTML =
						backLink() + "<h2>" + esc(doc.title) + "</h2>" + serviceOrders(doc);
					return;
				}
				if (serviceDesk && path === "batch" && view)
					return await batchServices(this, revision, view);
				if (this.tab === "shortages" && !serviceDesk)
					return stream === "Production"
						? await shortageShow(this, revision)
						: frappe.set_route(routes.Production, "shortages");
				if (this.tab === "comparison" && !serviceDesk)
					return await comparisonShow(this, revision);
				if (this.tab === "history") {
					this.start = 0;
					return await archiveShow(this);
				}
				if (this.tab === "accept" && serviceDesk) {
					this.start = 0;
					this.root.innerHTML = backLink() + "<div data-results></div>";
					return await myAcceptances(this);
				}
				if (
					!path ||
					["mine", "approvals", "review", "orders", "quotes"].includes(this.tab)
				)
					return await ledgerShow(this, revision, path);
				if (view === "demand-review") return await demandReviewShow(this, path, revision);
				if (view === "internal") return await agencyReview(this, path, revision);
				if (serviceDesk && view === "service")
					return await groupShow(this, path, view, revision);
				if (view === "mine" || view === "review" || limited)
					return await groupShow(
						this,
						path,
						view === "review" ? "review" : "mine",
						revision
					);
				const doc = await api(
					"get_request",
					{ name: path, with_codes: !serviceDesk },
					"GET"
				);
				if (revision === this.revision) this.showDetail(doc);
			} catch {
				if (revision === this.revision)
					this.root.innerHTML =
						backLink() +
						(approvalDesk && this.reviewed
							? button("review_tab", t("待我审批", "Por aprobar"), {
									key: "pending",
							  })
							: "") +
						retryRead();
			}
		}

		showDetail(doc, edits) {
			if (requestRoute(doc) !== route) return frappe.set_route(requestRoute(doc), doc.name);
			this.doc = doc;
			this.codeEdits = edits || new Map();
			this.actions = doc.can_recheck_dingtalk
				? [...doc.actions, "continue_purchase"]
				: doc.actions || [];
			const draft = edits?.size
				? {
						...doc,
						lines: doc.lines.map((line) =>
							line.can_recode && edits.has(line.key)
								? { ...line, editing: true }
								: line
						),
				  }
				: doc;
			this.root.innerHTML = detailView(draft);
			if (draft.lines.some((l) => l.editing)) {
				for (const b of this.root.querySelectorAll("button[data-act]")) {
					if (
						this.actions.includes(b.dataset.act) &&
						b.dataset.act !== "correct_material_code"
					)
						b.disabled = true;
				}
			}
			if (canCode(draft)) return inlineCodes(this);
		}

		async quote(doc, owner = this) {
			const revision = this.revision;
			const path = "/assets/deeplinkerp_branding/";
			await frappe.require([
				path + "css/supplier_quote.css?v=261225q3&ext=.css",
				path + "js/supplier_quote.js?v=261225q3&ext=.js",
			]);
			if (
				revision !== this.revision ||
				frappe.get_route()[0] !== route ||
				(owner === this ? this.doc !== doc : this.queueTarget !== owner.target)
			)
				return;
			if (!globalThis.DeepLinkSupplierQuote?.edit)
				return frappe.msgprint(
					t(
						"报价表未加载，请刷新页面。",
						"No se cargó la cotización. Actualiza la página."
					)
				);
			this.root.innerHTML =
				'<div class="sq-head"></div><div data-message role="status"></div>';
			globalThis.DeepLinkSupplierQuote.edit(this.root.firstElementChild, doc, {
				back: () => (owner === this ? this.showDetail(doc, this.codeEdits) : this.show()),
				detail: () =>
					owner === this
						? this.showDetail(doc, this.codeEdits)
						: frappe.set_route(route, doc.name),
				save: (args) => owner.write("save_offers", args),
				extra: (key, id) => openAction(owner, "save_offer", key, id),
				copyInquiry,
				importPrices,
			});
			frappe.utils.scroll_page_to_top();
		}

		async expand(target) {
			const row = target.closest("tr");
			const open = target.getAttribute("aria-expanded") === "true";
			for (const toggle of row.querySelectorAll("[aria-expanded]")) {
				toggle.setAttribute("aria-expanded", String(!open));
				if (toggle.hasAttribute("data-lines"))
					toggle.textContent = open ? t("明细", "Detalle") : t("收起", "Ocultar");
			}
			if (open) {
				row.nextElementSibling.remove();
				return;
			}
			const extra = row.parentElement.insertRow(row.sectionRowIndex + 1);
			extra.className = "src-expanded";
			const cell = extra.insertCell();
			cell.colSpan = row.cells.length;
			cell.className = "src-preview";
			const summary = this.ledger?.find(
				(entry) => entry.row.name === target.dataset.key
			)?.row;
			if (summary?.mirror_only) {
				cell.innerHTML = lineTable({ ...summary, lines: summary.item_preview });
				return;
			}
			cell.innerHTML = notice(loading);
			try {
				const doc = await api("get_request", { name: target.dataset.key }, "GET");
				if (this.root.contains(cell))
					cell.innerHTML =
						approvalFlow({ ...doc, actions: [], previewOnly: true }) +
						lineTable(doc) +
						quantityFooter(doc.lines);
			} catch {
				if (this.root.contains(cell)) cell.innerHTML = notice(failed);
			}
		}

		async openFromQueue(target) {
			const revision = this.revision;
			const { act, key } = target.dataset;
			this.queueTarget = target;
			target.disabled = true;
			try {
				const doc = await api("get_request", { name: key }, "GET");
				if (
					this.queueTarget !== target ||
					revision !== this.revision ||
					frappe.get_route()[0] !== route
				)
					return;
				const expected = act === "save_offer" ? "Approved" : "NotSubmitted";
				if (demandState(doc) !== expected || !doc.actions.includes(act))
					return frappe.set_route(route, doc.name);
				// A dialog opened from the queue owns its document. Cancel leaves the queue intact.
				const selected = {
					doc,
					target,
					write: (method, args, form) => {
						if (
							revision === this.revision &&
							frappe.get_route()[0] === route &&
							this.queueTarget === target
						)
							return this.write(method, args, form, doc);
					},
				};
				if (act === "save_offer") return this.quote(doc, selected);
				return openAction(selected, act);
			} catch {
				if (revision === this.revision)
					frappe.show_alert({ message: failed, indicator: "red" });
			} finally {
				target.disabled = false;
			}
		}

		act(target) {
			const { act, key } = target.dataset;
			if (act === "retry") return this.show();
			if (act === "track_open") return openTrackNode(target, this.doc);
			if (
				act === "trade_payable" &&
				this.doc?.orders?.some((o) => o.name === key && o.receiving?.trade_payable)
			) {
				frappe.route_options = { project_order: key };
				return frappe.set_route("purchase-payables");
			}
			if (act === "review_tab" && !!this.reviewed !== (key === "reviewed")) {
				this.reviewed = key === "reviewed";
				[this.filters, this.otherFilters] = [
					this.otherFilters || ledgerFilters(),
					this.filters,
				];
				[this.reviewName, this.otherReviewName] = [this.otherReviewName, this.reviewName];
				this.reviewSize?.disconnect();
				return this.show();
			}
			if (act === "review_tab") return;
			if (act === "receipt_return" || act === "receipt_approve")
				return decideReceipt(this, act);
			if (act === "review_batch") return reviewBatch(this);
			if (act === "review_pick") return showDecision(this, key);
			if (act.startsWith("agency_")) return agencyAction(this, target, act, key);
			if (act.startsWith("ledger_")) return ledgerAction(this, act, key);
			if (groupAction(this, act, key)) return;
			if (act === "expand" || act === "flow") return this.expand(target);
			if (!this.doc && key && (act === "save_offer" || submitActions.includes(act)))
				return this.openFromQueue(target);
			if (act === "prev" || act === "next") {
				const size = this.tab === "accept" ? pageSize : this.filters.size;
				if (this.tab === "history") frappe.utils.scroll_page_to_top();
				this.start = Math.max(0, this.start + (act === "next" ? size : -size));
				return this.tab === "accept" ? myAcceptances(this) : archiveList(this);
			}
			if (!this.actions.includes(act)) return;
			if (act === "save_offer" && !key) return this.quote(this.doc);
			if (
				act === "select_offer" &&
				key === "assign" &&
				!target.dataset.offer &&
				canAssignSuppliers(this.doc)
			)
				return assignSuppliers(this);
			if (act === "correct_material_code") {
				if (!this.doc.lines.some((l) => l.key === key && l.can_recode)) return;
				if (!this.codeEdits.delete(key)) this.codeEdits.set(key, { code: "" });
				return this.showDetail(this.doc, this.codeEdits);
			}
			return openAction(this, act, key, target.dataset.offer);
		}

		async write(method, args, dialog, selected = null) {
			const actions = selected ? selected.actions : this.actions;
			const request = selected || this.doc;
			const allowed =
				method === "confirm_codes"
					? canCode(request) || actions.includes("correct_material_code")
					: actions.includes(method === "save_offers" ? "save_offer" : method);
			if (this.busy || !allowed || (args.name && args.name !== request?.name)) return;
			const revision = this.revision;
			this.busy = true;
			this.root.setAttribute("aria-busy", "true");
			dialog?.disable_primary_action();
			try {
				const special = {
					set_contracting_company: "procurement_group.set_contracting_company",
					set_trade_payment: "procurement_group.set_trade_payment",
					save_offers: "procurement_sourcing_bulk.save_offers",
					confirm_codes: "procurement_sourcing_bulk.confirm_codes",
					continue_purchase: "procurement_sourcing_handoff.continue_purchase",
					start_demand_review: "procurement_demand_approval.start_review",
				};
				const doc = special[method]
					? await groupApi(special[method], args)
					: await api(method, args, "POST");
				dialog?.hide();
				if (revision !== this.revision || frappe.get_route()[0] !== route) return;
				if (frappe.get_route()[1] !== doc.name) return frappe.set_route(route, doc.name);
				if (method === "start_demand_review") return this.show();
				if (method === "decide_selection" && !doc.lines) return frappe.set_route(route);
				const corrected = method === "confirm_codes" && args.rows.some((r) => r.previous);
				this.showDetail(doc);
				if (corrected)
					frappe.show_alert({
						message: t(
							"编码已修改，需求已重新送审",
							"Código actualizado. Solicitud reenviada."
						),
						indicator: "green",
					});
			} catch {
				if (dialog) dialog.set_alert(saveFailed, "warning");
				else if (revision === this.revision) {
					this.root.querySelector("[data-message]").innerHTML =
						notice(saveFailed) + button("retry", t("刷新", "Actualizar"));
				}
			} finally {
				this.busy = false;
				this.root.removeAttribute("aria-busy");
				dialog?.enable_primary_action();
			}
		}
	}

	frappe.pages[route].on_page_load = (wrapper) => {
		wrapper.sourcing = new SourcingDesk(wrapper);
	};
	frappe.pages[route].on_page_show = (wrapper) => wrapper.sourcing.show();
}
