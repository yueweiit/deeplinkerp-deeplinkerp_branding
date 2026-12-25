// Operations pages use native Desk routing, breadcrumbs and independent tabs.
(() => {
	if (!window.frappe?.standard_pages) return;
	// Handle old bookmarks before Desk can restore a cached copy of the chat page.
	if (!frappe.boot?.page_info?.["ai-chat"]) {
		frappe.standard_pages["ai-chat"] = () => frappe.show_not_found("ai-chat");
	}
	// Desk can take a document name for a module on a deep link. Keep the authorized sidebar.
	function activateSidebar(route, preferred) {
		const sidebar = frappe.app?.sidebar;
		if (!sidebar || frappe.get_route()?.[0] !== route) return;
		const bar =
			preferred ||
			Object.values(frappe.boot.workspace_sidebar_item || {}).find((s) =>
				s.items?.some((i) => i.link_type === "Page" && i.link_to === route)
			);
		if (bar?.label && sidebar.sidebar_title !== bar.label) sidebar.setup(bar.label);
		if (bar) sidebar.set_active_workspace_item();
	}
	// Independent Desk tabs with the same authorized Page definition and assets as goods.
	const source = "procurement-sourcing",
		trade = "procurement-trade",
		approvals = "procurement-approvals";
	const pages = frappe.boot?.page_info;
	const sidebars = frappe.boot?.workspace_sidebar_item;
	// Desk filters Page links by role, but leaves URL links (including the address book) intact.
	if (pages && !pages.logistics && sidebars?.logistics) {
		const sidebar = sidebars.logistics;
		sidebar.items = sidebar.items.filter(
			(item) => item.link_to !== "logistics" && !/^\/desk\/logistics(?:\?|$)/.test(item.url)
		);
		if (!sidebar.items.some((item) => item.type === "Link")) {
			delete sidebars.logistics;
			frappe.boot.desktop_icons = (frappe.boot.desktop_icons || []).filter(
				(icon) => icon.name !== "Logistics" && icon.link_to !== "Logistics"
			);
		}
	}
	const buying = sidebars?.buying?.items;
	const spanish = frappe.boot?.lang?.startsWith("es");
	if (pages?.[source])
		for (const [route, label] of [
			[trade, spanish ? "Compras para reventa" : "贸易采购"],
			[approvals, spanish ? "Aprobaciones de compra" : "采购审批"],
		]) {
			pages[route] = { ...pages[source], title: label };
			frappe.standard_pages[route] = () => {
				const page = frappe.container.add_page(route);
				page.page_name = route;
				$(page).on("show", () => {
					frappe.breadcrumbs.add({
						type: "Custom",
						label,
						route: frappe.get_route_str(),
					});
					activateSidebar(route);
					if (page.sourcing) return page.on_page_show(page);
					return frappe.views.pageview.with_page(source, () => {
						if (page.sourcing || frappe.get_route()[0] !== route) return;
						const doc = window.locals.Page[source];
						if (!page.on_page_load) frappe.dom.eval(doc.__script || doc.script);
						frappe.dom.set_style(doc.style || "");
						page.on_page_load(page);
						page.on_page_show(page);
					});
				});
			};
		}
	function sidebarSection(label, icon) {
		return {
			type: "Section Break",
			label,
			icon,
			indent: 1,
			collapsible: 1,
			keep_closed: 1,
			child: 0,
		};
	}
	function groupCatalog(items, selling) {
		// Desk translates both Setup and Settings before boot. Use the native section and link targets.
		const start = items.findIndex(
			(row) => row.type === "Section Break" && row.icon === "database"
		);
		if (start < 0) return items;
		const text = (zh, es) => (spanish ? es : zh);
		const targetSettings = selling ? "Selling Settings" : "Buying Settings";
		const general = items.find(
			(row) =>
				row.link_type === "DocType" &&
				row.link_to === targetSettings &&
				!row.child &&
				!row.filters &&
				!row.route_options &&
				!row.url &&
				!row.tab
		);
		const parties = [],
			products = [],
			team = [],
			settings = [];
		const label = selling
			? text("销售参数", "Parámetros de venta")
			: text("采购参数", "Parámetros de compra");
		if (general) settings.push({ ...general, child: 1, icon: "", label });
		const partyLinks = selling
			? ["Customer", "Customer Group", "Address", "Contact", "Territory"]
			: ["Supplier", "Supplier Group", "Address", "Contact", "Supplier Scorecard"];
		const result = items.slice(0, start);
		// Selling already groups prices separately. Keep its authorized children in their original order.
		const pricing = selling
			? result.findIndex((row) => row.type === "Section Break" && row.icon === "stock")
			: -1;
		if (pricing >= 0) {
			let end = pricing + 1;
			while (result[end]?.child) products.push(result[end++]);
			result.splice(pricing, end - pricing);
		}
		let end = start + 1;
		while (items[end]?.child) {
			const row = items[end++];
			const target = row.link_type === "DocType" && row.link_to;
			if (partyLinks.includes(target)) parties.push(row);
			else if (
				selling &&
				["Sales Person", "Sales Partner", "Campaign", "UTM Source"].includes(target)
			)
				team.push(row);
			else if (["Item", "Price List", "Product Bundle"].includes(target)) products.push(row);
			else settings.push(row);
		}
		const partyLabel = selling
			? text("客户管理", "Clientes")
			: text("供应商管理", "Proveedores");
		const settingsLabel = selling
			? text("销售设置", "Ajustes de venta")
			: text("采购设置", "Ajustes de compra");
		if (parties.length) result.push(sidebarSection(partyLabel, "book-user"), ...parties);
		if (products.length)
			result.push(
				sidebarSection(text("物料与价格", "Artículos y precios"), "package"),
				...products
			);
		if (team.length)
			result.push(
				sidebarSection(text("团队与推广", "Equipo y promoción"), "users"),
				...team
			);
		result.push(...items.slice(end));
		if (settings.length) result.push(sidebarSection(settingsLabel, "settings"), ...settings);
		return result.filter((row) => row !== general);
	}
	// Group Desk's permission-filtered links. Leave custom views and other workspaces alone.
	if (buying) {
		const subcontract = "procurement-subcontract";
		const routes = new Set([
			source,
			trade,
			"procurement-nonproduction",
			"procurement-services",
			subcontract,
			"procurement-projects",
		]);
		const links = buying.filter(
			(row) =>
				row.link_type === "Page" &&
				routes.has(row.link_to) &&
				!row.child &&
				!row.filters &&
				!row.route_options &&
				!row.url &&
				!row.tab
		);
		if (links.length) {
			const children = links.map((row) => ({ ...row, child: 1, icon: "" }));
			const index = children.findIndex((row) => row.link_to === source);
			if (index >= 0 && pages?.[trade] && !buying.some((row) => row.link_to === trade)) {
				children.splice(index + 1, 0, {
					type: "Link",
					link_type: "Page",
					link_to: trade,
					label: pages[trade].title,
					child: 1,
				});
			}
			const group = sidebarSection(
				spanish ? "Solicitudes de compra" : "采购需求",
				"clipboard-list"
			);
			const position = buying.indexOf(links[0]);
			const items = buying.filter((row) => !links.includes(row));
			if (pages?.[approvals] && !items.some((i) => i.link_to === approvals)) {
				children.push({
					type: "Link",
					link_type: "Page",
					link_to: approvals,
					label: pages[approvals].title,
					icon: "square-check",
					child: 0,
				});
			}
			items.splice(position, 0, group, ...children);
			sidebars.buying.items = items;
			// Desk matches only the page name. The other workspace links to its history view.
			if (
				children.some((row) => row.link_to === subcontract) &&
				sidebars.subcontracting?.items?.some(
					(row) => row.link_to === subcontract && row.route_options
				)
			) {
				frappe.router?.on("change", () => {
					if (frappe.get_route()?.[0] !== subcontract) return;
					const history =
						frappe.route_options?.view === "history" ||
						new URLSearchParams(window.location.search).get("view") === "history";
					activateSidebar(
						subcontract,
						history ? sidebars.subcontracting : sidebars.buying
					);
				});
			}
		}
		sidebars.buying.items = groupCatalog(sidebars.buying.items, false);
	}
	if (sidebars?.selling?.items)
		sidebars.selling.items = groupCatalog(sidebars.selling.items, true);
	for (const [route, meta] of Object.entries(frappe.boot?.operations_pages || {})) {
		frappe.standard_pages[route] = () => {
			const page = frappe.container.add_page(route);
			page.page_name = route;
			const desk = frappe.ui.make_app_page({
				parent: page,
				single_column: true,
				title: meta.title,
			});
			const host = $("<div>")
				.addClass(meta.freight ? "py-3" : "dlp-operations")
				.appendTo(desk.main)
				.get(0);
			let mounted;
			$(page).on("show", () => {
				frappe.breadcrumbs.add({ type: "Custom", label: meta.title, route });
				activateSidebar(route);
				// Keep the request ID through DingTalk login, then use the normal permission-checked detail view.
				const [current, operation] = frappe.get_route?.() || [];
				if (
					current === route &&
					["operations-mine", "operations-review"].includes(route) &&
					/^OP-[a-f0-9]{20}$/.test(operation)
				) {
					frappe.route_options = {
						...frappe.route_options,
						freight_operation: operation,
					};
				}
				if (mounted) return mounted.refresh();
				const path = "/assets/deeplinkerp_branding/";
				if (meta.freight) {
					return frappe.require(
						path + "js/logistics_payables.js?v=90b47a2b882a&ext=.js",
						() => {
							if (mounted) return;
							mounted = window.DLPLogisticsPayables(host);
							desk.set_secondary_action(__("Refresh"), () => mounted.refresh());
							mounted.refresh();
						}
					);
				}
				const files = [path + "css/operations.css?v=017f79c6f039&ext=.css"];
				if (meta.bu)
					files.push(
						path + "css/business_units.css",
						path + "js/business_units.js?v=7a1925fb4141&ext=.js"
					);
				else files.push(path + "js/operations.js?v=f3da83eace62&ext=.js");
				frappe.require(files, () => {
					const mount = meta.bu ? window.DLPBusinessUnits : window.DLPOperations;
					if (!mounted) mounted = mount(host, route.slice(11));
				});
			});
		};
	}
})();

(() => {
	"use strict";
	const $ = window.jQuery;
	const frappe = window.frappe;
	if (!frappe?.request || !$?.ajaxTransport || frappe.request.dlpReleaseGuard) return;
	frappe.request.dlpReleaseGuard = true;

	// Desk also calls msgprint recursively for each serialized server message.
	// Leave batch ordering, exception priority and interactive dialogs to Frappe.
	const print = frappe.msgprint;
	frappe.msgprint = function (msg, title, minimizable, reRoute) {
		if (typeof msg === "string" && msg.startsWith("{")) msg = JSON.parse(msg);
		const data = $.isPlainObject(msg) ? msg : { message: msg, title };
		if (
			msg &&
			!data.alert &&
			!data.toast &&
			!data.as_list &&
			!data.as_table &&
			!data.primary_action &&
			!data.secondary_action &&
			!data.re_route &&
			!reRoute &&
			!data.is_minimizable &&
			!minimizable &&
			emptyNotice(data.message)
		) {
			if (data.raise_exception || data.indicator === "red") {
				msg = { ...data, message: __("Something went wrong"), indicator: "red" };
			} else if (
				(!data.indicator || data.indicator === "blue") &&
				(!data.title ||
					data.title === "Message" ||
					data.title === __("Message", null, "Default title of the message dialog"))
			) {
				return;
			}
		}
		return print.call(this, msg, title, minimizable, reRoute);
	};
	if (window.msgprint === print) window.msgprint = frappe.msgprint;

	function emptyNotice(text) {
		return (
			text == null ||
			(typeof text === "string" &&
				!text.replace(/[\s\u200b]|&nbsp;|&#160;|<\/?(?:br|p|div|span)\s*\/?>/gi, ""))
		);
	}

	const reads = new Set([
		"frappe.client.get_list",
		"frappe.client.get_count",
		"frappe.client.get_value",
		"frappe.desk.reportview.get",
		"frappe.desk.reportview.get_count",
		"frappe.desk.desk_page.getpage",
		"frappe.desk.form.load.getdoctype",
	]);
	const delays = [650, 1800];
	let notice,
		noticeLevel = 0,
		dismiss;

	// Leave serialization, request IDs, CSRF, deferred callbacks and cleanup with Desk.
	$.ajaxTransport("+json", (options) => {
		if (
			!options.async ||
			options.crossDomain ||
			!options.headers ||
			!("X-Frappe-CSRF-Token" in options.headers)
		)
			return;
		const url = new URL(options.url, location.href);
		const method = url.pathname.match(/^\/api\/(?:v1\/)?method\/([\w.]+)$/)?.[1];
		if (!method || url.origin !== location.origin) return;

		const safe =
			reads.has(method) &&
			["GET", "POST"].includes(options.type) &&
			!options.headers["X-Frappe-CMD"] &&
			!url.searchParams.has("cmd") &&
			!new URLSearchParams(options.data).has("cmd");
		let timer,
			current,
			stopped = false,
			attempt = 0;

		return {
			send(headers, complete) {
				function send() {
					current = $.ajax({
						url: options.url,
						type: options.type,
						data: options.data,
						contentType: options.contentType,
						dataType: "text",
						headers,
						xhrFields: options.xhrFields,
						processData: false,
						cache: true,
						global: false,
					}).always((result, status, response) => {
						if (stopped) return;
						const xhr =
							typeof response?.getAllResponseHeaders === "function"
								? response
								: result;
						const finish = () =>
							complete(
								xhr.status,
								xhr.statusText,
								{ text: xhr.responseText },
								xhr.getAllResponseHeaders()
							);
						if (!temporary(xhr)) return finish();

						const retryAfter = xhr.getResponseHeader("Retry-After");
						if (safe && attempt < delays.length && !retryAfter) {
							inform(1);
							timer = setTimeout(send, delays[attempt++] + Math.random() * 200);
							return;
						}
						inform(safe ? 2 : 3);
						completeOutage(xhr, finish);
					});
				}
				send();
			},
			abort() {
				stopped = true;
				clearTimeout(timer);
				current?.abort();
			},
		};
	});

	function temporary(xhr) {
		if (![502, 503, 504].includes(xhr.status)) return false;
		if (!xhr.getResponseHeader("Content-Type")?.includes("json")) return true;
		try {
			const data = JSON.parse(xhr.responseText);
			return (
				data.exc_type === "SessionStopped" ||
				!(
					data.exc_type ||
					data.exc ||
					data.exception ||
					data._server_messages ||
					data.message
				)
			);
		} catch {
			return false;
		}
	}

	// Frappe's synchronous 502/504 handlers otherwise append a modal for every call.
	function completeOutage(xhr, finish) {
		const original = frappe.msgprint;
		const generic = xhr.status === 502 ? __("Internal Server Error") : __("Request Timed Out");
		frappe.msgprint = function (message, ...args) {
			if (
				message === generic ||
				(xhr.status === 503 &&
					Array.isArray(message) &&
					message.length === 1 &&
					String(message[0]).includes("系统更新中"))
			)
				return;
			return original.call(this, message, ...args);
		};
		try {
			finish();
		} finally {
			frappe.msgprint = original;
		}
	}

	function inform(level) {
		if (!notice?.isConnected) {
			notice = document.createElement("div");
			notice.setAttribute("role", "status");
			notice.className = "alert alert-warning";
			notice.style.cssText =
				"position:fixed;top:12px;left:50%;transform:translateX(-50%);" +
				"z-index:1100;max-width:95vw;width:max-content;pointer-events:none";
			document.body.appendChild(notice);
			noticeLevel = 0;
		}
		if (level <= noticeLevel) return;
		noticeLevel = level;
		const lang = (frappe.boot?.lang || document.documentElement.lang || "en").split("-")[0];
		const messages = {
			zh: [
				"服务暂时不可用，正在重试查询。请保留当前页面。",
				"查询暂未完成，请稍后重试。无需刷新页面。",
				"未能确认操作结果，请先核对单据，勿重复提交。",
			],
			es: [
				"Servicio no disponible. Reintentando la consulta. No cierres la página.",
				"No se completó la consulta. Intenta más tarde sin recargar la página.",
				"No se pudo confirmar la operación. Verifica el documento antes de volver a enviarlo.",
			],
			en: [
				"Service temporarily unavailable. Retrying the query. Keep this page open.",
				"Query could not complete. Try again later without refreshing.",
				"Result unconfirmed. Check the document before submitting again.",
			],
		};
		notice.textContent = (messages[lang] || messages.en)[level - 1];
		clearTimeout(dismiss);
		dismiss = setTimeout(() => notice.remove(), level === 1 ? 3500 : 15000);
	}
})();

(() => {
	"use strict";

	const frappe = window.frappe;
	const router = frappe?.router;
	if (!router || window.DLPDeskFirstLoad) return;

	const targets = {
		"sales-order": { doctype: "Sales Order", label: "Sales Order", area: "sales", form: true },
		"purchase-order": {
			doctype: "Purchase Order",
			label: "采购订单",
			area: "purchase",
			form: true,
		},
		"purchase-receipt": {
			doctype: "Purchase Receipt",
			label: "采购入库",
			area: "purchase",
			form: true,
		},
		"purchase-invoice": {
			doctype: "Purchase Invoice",
			label: "采购应付",
			area: "purchase",
			form: true,
			formOnly: true,
		},
		"purchase-payables": {
			doctype: "Purchase Invoice",
			label: "采购应付",
			area: "purchase",
			page: true,
		},
		"stock-entry": {
			doctype: "Stock Entry",
			label: "Stock movements",
			context: "Stock movement",
			area: "stock",
		},
		"material-request": {
			doctype: "Material Request",
			label: "Material Request",
			area: "stock",
		},
	};
	const pageRoute = "purchase-payables";
	const pendingMetadata = new Map();
	const documentReads = new Map();
	const managedPages = new WeakSet();
	const filterJobs = new WeakMap();
	const nativeRoute = router.route;
	const nativeParse = router.parse;
	const readRouteOptions = router.set_route_options_from_url;
	const nativeSetRoute = router.set_route;
	const slowHintMs = 1800;
	const retryAfterMs = 18000;
	const superseded = Symbol("superseded desk route");
	let pending, latest, parsing, view;

	function getTarget(path) {
		const match = /^([a-z-]+)(\/view\/list)?\/?$/.exec(path);
		if (!match || !Object.hasOwn(targets, match[1])) return;
		const [, slug, list] = match;
		const target = targets[slug];
		if (target.formOnly) return;
		if (
			target.page
				? !list && frappe.boot.page_info?.[slug] && canRead(target)
				: router.routes[slug]?.doctype === target.doctype
		)
			return slug;
	}

	function canRead(target) {
		return frappe.boot.user?.can_read?.includes(target.doctype);
	}

	// Use Desk's resolved route. A view factory or a registered client page does not need a Page record.
	function canOpenRoute([name, detail, child]) {
		const { page_info: pages, allowed_reports: reports, workspaces } = frappe.boot;
		if (!name || !pages || !frappe.standard_pages || name === window.page_name) return true;
		if (name === "query-report" && detail && reports) return Object.hasOwn(reports, detail);
		if (name === "Workspaces" && detail && workspaces?.pages) {
			return workspaces.pages.some(
				(page) => page.name === (detail === "private" ? child : detail)
			);
		}
		if (detail && ["List", "Form", "Tree"].includes(name) && frappe.boot.user?.can_read) {
			return canRead({ doctype: detail });
		}
		if (detail && frappe.views[frappe.utils.to_title_case(name) + "Factory"]) return true;
		return Object.hasOwn(pages, name) || Object.hasOwn(frappe.standard_pages, name);
	}

	function matches(slug, route = frappe.get_route() || [], name) {
		const target = targets[slug];
		if (name) return route[0] === "Form" && route[1] === target.doctype && route[2] === name;
		return target.page
			? route[0] === slug
			: route[0] === "List" &&
					route[1] === target.doctype &&
					(!route[2] || route[2] === "List");
	}

	function metadata(key, start) {
		if (!pendingMetadata.has(key)) {
			const request = start();
			const promise = Promise.resolve(request).finally(() => {
				if (pendingMetadata.get(key)?.promise === promise) pendingMetadata.delete(key);
			});
			pendingMetadata.set(key, { request, promise });
		}
		return pendingMetadata.get(key).promise;
	}

	function doctypeMetadata(doctype) {
		return metadata(doctype, () => frappe.model.with_doctype(doctype));
	}

	function pageDefinition(pageRoute) {
		if (window.locals?.Page?.[pageRoute]?.script || frappe.standard_pages?.[pageRoute]) return;
		if (Number(frappe.boot.developer_mode) !== 1 && window.localStorage["_page:" + pageRoute])
			return;
		// Use PageView's endpoint without its full-screen freeze. frappe.call syncs the returned Page document.
		return metadata(pageRoute, () =>
			frappe.call({
				method: "frappe.desk.desk_page.getpage",
				type: "GET",
				args: { name: pageRoute },
				silent: true,
				callback(response) {
					if (!response.docs?._dynamic_page) {
						try {
							window.localStorage["_page:" + pageRoute] = JSON.stringify(
								response.docs
							);
						} catch (_) {
							/* The in-memory Page is enough for this session. */
						}
					}
				},
			})
		);
	}

	function dependencies(slug) {
		const meta = doctypeMetadata(targets[slug].doctype);
		return slug === pageRoute ? Promise.all([meta, pageMetadata(pageRoute)]) : meta;
	}

	// frappe.require resolves even on 404. A failed URL must remain retryable without
	// reloading the whole Desk or running the other scripts in the group twice.
	function routeAsset(url) {
		return new Promise((resolve, reject) => {
			const style = url.split("?")[0].endsWith(".css");
			const node = document.createElement(style ? "link" : "script");
			// Chrome can queue dynamic scripts behind long-lived polling on HTTP/1.1.
			// This group blocks rendering the selected view; keep native execution order.
			node.fetchPriority = "high";
			if (style) {
				node.rel = "stylesheet";
				node.href = url;
			} else {
				node.async = false;
				node.src = url;
			}
			node.onload = () => {
				remaining.delete(url);
				resolve();
			};
			node.onerror = () => {
				node.remove();
				reject(new Error("Cannot load " + url));
			};
			document.head.append(node);
		});
	}
	const groups = frappe.boot.dlp_route_assets || [];
	const afterLedger = frappe.boot.dlp_after_ledger || [];
	const remaining = new Set([...groups.flatMap(([, urls]) => urls), ...afterLedger]);
	const pendingLedgerAssets = () => afterLedger.filter((url) => remaining.has(url));
	if (afterLedger.length) {
		// Give the register the first frame. An immediate switch joins the same requests below.
		window.$(document).on("app_ready.dlpAfterLedger", () => {
			const load = () => Promise.allSettled(loadFiles(pendingLedgerAssets()));
			if (window.requestIdleCallback) window.requestIdleCallback(load, { timeout: 750 });
			else setTimeout(load, 0);
		});
	}
	const workspacePages = new Map([
		["stock", "inventory-location-detail"],
		["buying", "purchase-order"],
		["selling", "sales-order"],
	]);

	function moduleFiles(entry) {
		return groups
			.find(([routes]) => routes.includes(entry))?.[1]
			.filter((url) => remaining.has(url));
	}

	const stockPages = new Map([
		["inventory-location-detail", "material"],
		["semi-finished-inventory-detail", "semi_finished"],
		["finished-goods-inventory-detail", "finished_goods"],
		["mold-inventory-detail", "mold"],
	]);

	// A real first navigation only. The initial query does not depend on the page scripts.
	function startStockRead(entry, load) {
		const category = stockPages.get(entry);
		if (
			!category ||
			frappe.pages?.[entry] ||
			!frappe.boot.page_info?.[entry] ||
			!canRead({ doctype: "Bin" }) ||
			window.navigator.onLine === false
		)
			return;
		const request = Promise.resolve(
			frappe.call({
				method: "deeplinkerp_branding.services.inventory_page_defaults.get_defaults",
				args: { category, company: "", include_page: 1 },
			})
		);
		// A superseded page has no consumer. The current page still receives the rejection.
		request.catch(() => {});
		load.stock = { category, request };
	}

	function takeStockRead(category) {
		if (!latest?.stock || latest.stock.category !== category) return;
		const { request } = latest.stock;
		delete latest.stock;
		return request;
	}

	function loadFiles(files) {
		return files.map((url) => metadata(url, () => routeAsset(url)));
	}

	function pageMetadata(name) {
		return Promise.all([doctypeMetadata("Page"), pageDefinition(name)]);
	}

	// Prepare only the current workspace's common module or an actual menu target.
	// No filters, balances, orders or stock rows are requested until navigation.
	function warmModule(entry) {
		const connection = window.navigator.connection;
		if (
			window.navigator.onLine === false ||
			connection?.saveData ||
			(connection?.effectiveType && connection.effectiveType !== "4g")
		)
			return;
		const files = moduleFiles(entry);
		if (!files?.length) return;
		const page = frappe.boot.page_info?.[entry];
		const doctype = router.routes?.[entry]?.doctype;
		if (!page && !(doctype && canRead({ doctype }))) return;
		Promise.all([...loadFiles(files), page && pageMetadata(entry)]).catch(() => {});
	}

	function orderDocument(load) {
		const doctype = targets[load.slug].doctype,
			name = load.formName;
		if (frappe.get_doc(doctype, name) && frappe.model.get_docinfo(doctype, name)) return;
		const key = JSON.stringify([doctype, name]);
		if (!documentReads.has(key)) {
			// The same native GET supplies the document, field permissions and docinfo.
			// Join it across retries. Never let a duplicate GET overwrite an open draft.
			const read = Promise.resolve(
				frappe.call({
					method: "frappe.desk.form.load.getdoc",
					type: "GET",
					args: { doctype, name },
					silent: true,
				})
			)
				.then(() => {
					if (
						!frappe.get_doc(doctype, name) ||
						!frappe.model.get_docinfo(doctype, name)
					) {
						throw Object.assign(new Error("Document not found"), { status: 404 });
					}
				})
				.finally(() => documentReads.delete(key));
			documentReads.set(key, read);
		}
		return documentReads.get(key);
	}

	// Share script and metadata requests between pointer, keyboard and navigation.
	function warmLink(event) {
		if (
			!frappe.boot?.setup_complete ||
			window.navigator.onLine === false ||
			window.navigator.connection?.saveData
		)
			return;
		const link = event.target.closest?.("a[href]");
		if (
			!link ||
			(event.relatedTarget?.nodeType && link.contains(event.relatedTarget)) ||
			link.origin !== window.location.origin
		)
			return;
		if (!link.pathname.startsWith("/desk/")) return;
		const path = link.pathname.slice(6);
		warmModule(path.split("/")[0]);
		const slug = getTarget(path);
		if (slug && ["purchase", "sales"].includes(targets[slug].area) && canRead(targets[slug]))
			dependencies(slug)?.catch(() => {});
	}
	document.addEventListener?.("pointerover", warmLink, { passive: true });
	document.addEventListener?.("focusin", warmLink);

	// Only fetch definitions that the next permitted purchase screen already needs.
	function warmPurchasing() {
		const route = frappe.get_route()?.[0];
		const current = frappe.get_route_str();
		const ledger = [
			"procurement-sourcing",
			"procurement-nonproduction",
			"procurement-trade",
			"procurement-services",
			"procurement-project-requests",
		].includes(route);
		const run = window.requestIdleCallback?.bind(window) || ((fn) => setTimeout(fn, 350));
		run(() => {
			const connection = window.navigator.connection;
			if (
				pending ||
				current !== frappe.get_route_str() ||
				window.navigator.onLine === false ||
				connection?.saveData ||
				(connection?.effectiveType && connection.effectiveType !== "4g")
			)
				return;
			for (const slug of ["purchase-order", pageRoute]) {
				const target = targets[slug];
				if (!canRead(target) || matches(slug)) continue;
				if (
					target.page
						? !frappe.boot.page_info?.[slug]
						: router.routes[slug]?.doctype !== target.doctype
				)
					continue;
				dependencies(slug)?.catch(() => {});
			}
			if (!ledger && frappe.boot.page_info?.["procurement-sourcing"]) {
				pageMetadata("procurement-sourcing").catch(() => {});
			}
		});
	}

	function prefetch(slug) {
		const next = Object.values(targets).find(
			(target) =>
				target.area === targets[slug].area &&
				canRead(target) &&
				!window.locals?.DocType?.[target.doctype] &&
				!pendingMetadata.has(target.doctype)
		);
		if (!next) return;
		window.requestIdleCallback?.(() => {
			const connection = window.navigator.connection;
			if (
				pending ||
				!matches(slug) ||
				window.navigator.onLine === false ||
				connection?.saveData ||
				(connection?.effectiveType && connection.effectiveType !== "4g") ||
				frappe.request?.ajax_count ||
				window.locals?.DocType?.[next.doctype] ||
				pendingMetadata.has(next.doctype)
			)
				return;
			// Only warm metadata and its list script. Never call a business list in the background.
			doctypeMetadata(next.doctype).catch(() => {});
		});
	}

	// Workspace metadata may finish after the user has already opened a detail view.
	// Starting the hidden editor also starts every number card, chart and list.
	const workspace = frappe.views?.Workspace?.prototype;
	if (workspace?.prepare_editorjs && workspace.show) {
		const { prepare_editorjs, show } = workspace;
		const deferred = new WeakMap();
		workspace.prepare_editorjs = function (...args) {
			const entry = router.get_sub_path_string().split("/")[0];
			if (
				this.is_read_only &&
				this._page &&
				entry &&
				entry !== "private" &&
				entry !== "workspaces" &&
				frappe.workspaces &&
				!frappe.workspaces[entry]
			) {
				deferred.set(this, this._page);
				return;
			}
			deferred.delete(this);
			return prepare_editorjs.apply(this, args);
		};
		workspace.show = function (...args) {
			const waiting = deferred.get(this);
			const result = show.apply(this, args);
			// Desk skips rendering when returning to its last workspace. Only resume
			// that page, never an editor discarded by a different workspace.
			if (waiting && deferred.delete(this) && waiting === this._page)
				this.prepare_editorjs();
			return result;
		};
	}

	function makeView(container) {
		const section = document.createElement("section");
		section.className = "dlp-desk-first-load";
		section.setAttribute("aria-labelledby", "dlp-first-load-title");
		section.innerHTML = `
			<h1 id="dlp-first-load-title"></h1>
			<div class="dlp-first-load-placeholder" aria-hidden="true">
				<div class="dlp-first-load-filters"><i></i><i></i><i></i></div>
				<div class="dlp-first-load-table"><i></i><i></i><i></i><i></i><i></i><i></i></div>
			</div>
			<p role="status"></p>
			<button type="button" class="btn btn-default btn-sm" hidden></button>`;
		const retryButton = section.querySelector("button");
		retryButton.textContent = __("重试");
		retryButton.addEventListener("click", retry);
		container.append(section);
		return {
			section,
			retryButton,
			title: section.querySelector("h1"),
			message: section.querySelector("p"),
			placeholder: section.querySelector(".dlp-first-load-placeholder"),
		};
	}

	function stopTimers(load) {
		clearTimeout(load.slow);
		clearTimeout(load.deadline);
	}

	function updateView(message, failed = false) {
		view.message.textContent = __(message);
		view.placeholder.hidden = failed || Boolean(pending?.removeOrder);
		view.retryButton.hidden = !failed;
	}

	function fail(load, error) {
		if (pending !== load) return;
		stopTimers(load);
		load.removeOrder?.();
		delete load.removeOrder;
		const message =
			window.navigator.onLine === false
				? "网络已断开，恢复连接后重试。"
				: error?.status === 403
				? "没有权限打开此页面。"
				: error?.status === 404
				? "找不到这张单据。"
				: "页面加载失败，可以重试。";
		updateView(message, true);
	}

	function initialOrder(load, data) {
		if (!data || load.slug !== "purchase-order" || !load.formName) return;
		const type = targets[load.slug].doctype;
		if (frappe.get_doc(type, load.formName)) return;
		try {
			const response = JSON.parse(data);
			const doc = response.docs?.[0],
				info = response.docinfo;
			if (
				doc?.doctype !== type ||
				doc.name !== load.formName ||
				info?.doctype !== type ||
				info.name !== doc.name
			)
				return;
			frappe.model.sync(response);
			if (response._link_titles)
				Object.assign((frappe._link_titles ||= {}), response._link_titles);
			if (response.__messages) Object.assign(frappe._messages, response.__messages);
			load.removeOrder = window.DeepLinkERPPurchaseWorkflow?.showOpeningOrder?.(
				doc,
				view.placeholder
			);
			if (load.removeOrder)
				view.title.textContent += " · " + doc.name + " · " + __(doc.status);
		} catch (error) {
			console.warn("Opening the native purchase order form", error);
		}
	}

	function start(load, data) {
		const container = frappe.container.container;
		const target = targets[load.slug];
		view ||= makeView(container);
		container.classList.add("dlp-first-load-active");
		view.section.hidden = false;
		view.title.textContent = __(target.label, null, target.context);
		initialOrder(load, data);
		updateView(load.removeOrder ? "" : "正在加载页面…");
		stopTimers(load);
		load.slow = setTimeout(() => {
			if (pending === load && !load.removeOrder) updateView("加载时间较长，请稍候…");
		}, slowHintMs);
		load.deadline = setTimeout(() => fail(load), retryAfterMs);
	}

	function close() {
		if (!pending) return;
		stopTimers(pending);
		pending.removeOrder?.();
		pending = null;
		view.section.hidden = true;
		frappe.container.container.classList.remove("dlp-first-load-active");
	}

	function retry() {
		const load = pending;
		if (!load || window.navigator.onLine === false) return;
		if (load.retryData) {
			load.ticket = null;
			start(load);
			// Frappe may return the previous Promise when throttling. Only the
			// dispatched request's ticket may report a retry's result.
			try {
				Promise.resolve(load.retryData()).catch(() => {});
			} catch (error) {
				fail(load, error);
			}
			return;
		}
		// Never remove a cached document form: another tab may hold an unsaved draft.
		const page = !load.formName && load.mounted;
		if (page && frappe.pages?.[page.label] === page) {
			// If initialization stalled before dispatch, remount only this list
			// or Page. A full reload would affect drafts in other Desk tabs.
			delete frappe.pages[page.label];
			const lists = frappe.views?.list_view;
			if (lists?.[page.label]?.parent === page) delete lists[page.label];
			page.remove();
		}
		for (const key of load.slug === pageRoute
			? ["Page", "Purchase Invoice", pageRoute]
			: [targets[load.slug].doctype]) {
			const stale = pendingMetadata.get(key);
			pendingMetadata.delete(key);
			stale?.request?.abort?.();
		}
		frappe.route_options = load.options && { ...load.options };
		router.route();
	}

	function track(name, retryData) {
		const load = pending;
		if (
			!load?.mounted ||
			load.formName ||
			name !== (targets[load.slug].page ? load.slug : targets[load.slug].doctype)
		)
			return;
		const ticket = (load.ticket = {
			ready() {
				if (
					pending !== load ||
					load.ticket !== ticket ||
					!matches(load.slug) ||
					frappe.container.page !== load.mounted
				)
					return;
				close();
				prefetch(load.slug);
				if (targets[load.slug].area === "purchase") warmPurchasing();
			},
			fail(error) {
				if (load.ticket === ticket) fail(load, error);
			},
		});
		load.retryData = retryData;
		return ticket;
	}

	function formReady(frm) {
		const load = pending;
		if (
			!load?.formName ||
			load.formName !== frm.doc.name ||
			targets[load.slug].doctype !== frm.doctype ||
			frappe.container.page !== frm.wrapper ||
			!matches(load.slug, undefined, load.formName)
		)
			return;
		close();
	}

	function ownsPage(page) {
		if (latest?.isolated)
			return Boolean(page && latest.host === page && frappe.container.page === page);
		return !managedPages.has(page) || frappe.container.page === page;
	}

	function canRefresh(page) {
		return ownsPage(page) && !(latest?.host === page && latest?.awaitingFilters);
	}

	function applyListFilters(list, original, args) {
		if (!ownsPage(list.parent)) return;
		const visit = latest;
		const previous = filterJobs.get(list);
		if (!visit?.awaitingFilters && !previous) return original.apply(list, args);
		// Link controls ignore a second assignment during async validation.
		// Queue visits sharing this ListView; intermediate visits never apply.
		const apply = () => {
			if (latest === visit && ownsPage(list.parent)) return original.apply(list, args);
		};
		const job = (
			previous ? previous.catch(() => {}).then(apply) : Promise.resolve().then(apply)
		).finally(() => {
			if (filterJobs.get(list) !== job) return;
			filterJobs.delete(list);
			if (latest === visit) visit.awaitingFilters = false;
		});
		filterJobs.set(list, job);
		return job;
	}

	function watchNativeList(list) {
		const getCall = list.get_call_args,
			noChange = list.no_change;
		const prepare = list.prepare_data,
			reset = list.reset_defaults;
		const calls = new WeakMap(),
			responses = new WeakMap();
		let dispatched, rendering;

		list.get_call_args = function (...args) {
			const call = getCall.apply(this, args);
			const request = { key: JSON.stringify([call.method, call.args]) };
			calls.set(call, request);
			const { callback, error, always } = call;
			const failRequest = (reason) => {
				request.error = reason || new Error("List request failed");
				request.load?.fail(request.error);
			};
			call.callback = (response) => {
				responses.set(response, request);
				return callback?.(response);
			};
			call.error = (...args) => {
				failRequest(args[0]);
				return error?.(...args);
			};
			call.always = (response) => {
				if (!response || response.exc || response.session_expired) failRequest(response);
				return always?.(response);
			};
			return call;
		};
		list.no_change = function (call) {
			const request = calls.get(call);
			if (request && dispatched?.key === request.key && dispatched.discarded)
				this.last_args = null;
			const unchanged = noChange.call(this, call);
			if (!unchanged) dispatched = request;
			if (request && dispatched?.key === request.key) {
				const load = track(list.doctype, () => {
					list.last_args = null;
					return list.refresh();
				});
				if (load && dispatched.error) load.fail(dispatched.error);
				else if (load && dispatched.complete) load.ready();
				else if (load) dispatched.load = load;
			}
			return unchanged;
		};
		list.prepare_data = function (response) {
			const request = responses.get(response);
			const current = JSON.stringify([this.method, this.get_args()]);
			rendering =
				request === dispatched &&
				request?.key === current &&
				canRefresh(this.parent) &&
				!request.error
					? request
					: null;
			if (request && !rendering) request.discarded = true;
			if (!request || rendering) return prepare.call(this, response);
		};
		list.reset_defaults = function (...args) {
			const result = reset.apply(this, args);
			if (rendering) {
				rendering.complete = true;
				rendering.load?.ready();
			}
			return result;
		};
	}

	// Native ListView owns filtering and persistence. Calls already queued by a
	// hidden view must not consume the new route's options or persist its filters.
	const listPrototype = frappe.views?.ListView?.prototype;
	// Desk normally reads list settings only after loading the full DocType.
	// The native reader needs just the DocType name. Hand the settings to this
	// first ListView once, keeping filters and the business query in Desk.
	const readSettings = listPrototype?.get_list_view_settings;
	async function prepareListSettings(load) {
		const target = targets[load.slug];
		if (
			!readSettings ||
			load.formName ||
			target.page ||
			!canRead(target) ||
			frappe.pages?.[`List/${target.doctype}/List`]
		)
			return;
		load.listSettings = await readSettings.call({ doctype: target.doctype });
	}
	if (readSettings)
		listPrototype.get_list_view_settings = function (...args) {
			const load = latest;
			if (
				!load?.listSettings ||
				this.parent !== frappe.container.page ||
				this.doctype !== targets[load.slug].doctype ||
				!matches(load.slug)
			) {
				return readSettings.apply(this, args);
			}
			this.list_view_settings = load.listSettings;
			delete load.listSettings;
			return Promise.resolve(this.list_view_settings);
		};

	const beforeRefresh = listPrototype?.before_refresh;
	if (beforeRefresh)
		listPrototype.before_refresh = function (...args) {
			return applyListFilters(this, beforeRefresh, args);
		};
	for (const name of [
		"refresh",
		"before_render",
		"update_url_with_filters",
		"setup_realtime_updates",
	]) {
		const original = listPrototype?.[name];
		if (!original) continue;
		listPrototype[name] = function (...args) {
			if (canRefresh(this.parent)) return original.apply(this, args);
			if (name === "refresh") return Promise.resolve();
		};
	}

	if (nativeSetRoute) {
		router.set_route = function (...args) {
			const previous = latest,
				options = frappe.route_options;
			if (!previous?.isolated || !options || options !== previous.exposedOptions) {
				return nativeSetRoute.apply(this, args);
			}
			frappe.route_options = null;
			try {
				return nativeSetRoute.apply(this, args);
			} finally {
				if (latest === previous && !frappe.route_options) frappe.route_options = options;
			}
		};
	}

	router.route = function (...args) {
		if (!frappe.app || !frappe.container?.container || !frappe.boot.setup_complete)
			return nativeRoute.apply(this, args);
		const path = router.get_sub_path_string();
		const [kind, ...parts] = path.split("/");
		const form =
			Object.hasOwn(targets, kind) &&
			targets[kind].form &&
			parts[0] &&
			parts[0] !== "view" &&
			!parts[0].startsWith("new-") &&
			router.routes[kind]?.doctype === targets[kind].doctype;
		const slug = form ? kind : getTarget(path);
		const entry = kind || frappe.boot.home_page;
		const files = moduleFiles(entry);
		const deferred = entry === "logistics" ? [] : pendingLedgerAssets();
		if (workspacePages.has(entry)) warmModule(workspacePages.get(entry));
		// Sibling procurement pages share assets, but each has its own Page definition.
		// Resolve it before route change so PageView need not freeze an outgoing, unstyled grid.
		const needsPage =
			files?.length ||
			pendingMetadata.has(entry) ||
			entry?.startsWith("procurement-") ||
			matches("purchase-order");
		const page = !slug && needsPage && frappe.boot.page_info?.[entry] ? entry : null;
		const isolated = Boolean(
			slug ||
				deferred.length ||
				files?.length ||
				page ||
				pending ||
				managedPages.has(frappe.container.page)
		);
		const options = frappe.route_options;
		const load = {
			slug,
			isolated,
			files,
			page,
			deferred,
			formName: form
				? parts.map(router.decode_component || decodeURIComponent).join("/")
				: null,
			options:
				options && (options !== latest?.exposedOptions || !isolated)
					? { ...options }
					: null,
		};
		latest = load;
		startStockRead(entry, load);
		if (isolated) frappe.route_options = null;
		const initial = frappe.boot.dlp_initial_order;
		delete frappe.boot.dlp_initial_order;
		if (slug) {
			stopTimers(pending || load);
			pending?.removeOrder?.();
			pending = load;
			start(load, initial);
			frappe.utils?.scroll_page_to_top?.();
		} else close();

		// Frappe enters parse before the first await in Router.route.
		const previous = parsing;
		let result;
		try {
			parsing = load;
			result = nativeRoute.apply(this, args);
		} finally {
			parsing = previous;
		}
		return Promise.resolve(result).catch((error) => {
			if (error === superseded) return;
			if (!slug && load.loading) {
				if (latest !== load) return;
				frappe.msgprint({
					message: __("页面加载失败，可以重试。"),
					primary_action: {
						label: __("重试"),
						action() {
							frappe.hide_msgprint();
							if (latest !== load) return;
							frappe.route_options = load.options;
							return router.route();
						},
					},
				});
				return;
			}
			if (!slug) throw error;
			fail(load, error);
		});
	};

	router.parse = async function (...args) {
		const load = parsing;
		if (load?.isolated && readRouteOptions) {
			frappe.route_options = load.options;
			// Consume native URL and Cmd/Ctrl-open handoff options now; don't
			// leave the shared one-shot handoff for a later route to pick up.
			readRouteOptions.call(this);
			load.options = frappe.route_options;
			frappe.route_options = null;
		}
		if (load?.deferred.length) {
			// Some DocType scripts capture their helpers while metadata is evaluated.
			load.loading = true;
			await Promise.all(loadFiles(load.deferred));
			load.loading = false;
			if (latest !== load) throw superseded;
		}
		if (load?.slug || load?.page || load?.files?.length) {
			load.loading = true;
			if (window.navigator.onLine === false) throw new Error("Desk is offline");
			await Promise.all([
				load.slug && dependencies(load.slug),
				load.slug && prepareListSettings(load),
				load.formName && orderDocument(load),
				load.page && pageMetadata(load.page),
				...loadFiles(load.files || []),
			]);
			load.loading = false;
			if (latest !== load) throw superseded;
		}
		if (load?.isolated) frappe.route_options = load.options;
		const previous = this.set_route_options_from_url;
		let parsed;
		try {
			if (load?.isolated && readRouteOptions) this.set_route_options_from_url = () => {};
			parsed = nativeParse.apply(this, args);
		} finally {
			if (load?.isolated && readRouteOptions) this.set_route_options_from_url = previous;
		}
		if (load) load.exposedOptions = frappe.route_options;
		const route = await parsed;
		if (load && latest !== load && (load.isolated || latest?.isolated)) throw superseded;
		if (load && !canOpenRoute(route)) {
			// Stop before PageView and the router's change event. Keep the outgoing form mounted.
			const tabs = window.CustomFiltersDeskTabs;
			const previous = tabs?.active_url;
			frappe.route_options = null;
			tabs?.clear_navigation_lock();
			window.history.replaceState(null, "", previous || "/desk/desktop");
			this.current_sub_path = this.get_sub_path_string();
			frappe.show_alert({ message: __("没有权限打开此页面。"), indicator: "orange" }, 3);
			if (previous) throw superseded;
			return ["desktop"];
		}
		return route;
	};

	window.$(document).on("page-change.dlpFirstLoad", () => {
		const load = latest;
		const page = frappe.container.page;
		const route = frappe.get_route();
		if (pending?.formName && matches(pending.slug, route, pending.formName)) {
			if (page?.querySelector?.(".message-page")) {
				close();
				return;
			}
			if (page?.label === targets[pending.slug].doctype) pending.host = page;
			return;
		}
		if (
			!load ||
			!page ||
			!route ||
			page.label !== (targets[load.slug]?.page ? load.slug : route.join("/"))
		)
			return;
		load.host = page;
		if (pending === load && matches(load.slug)) {
			if (!load.mounted && !targets[load.slug].page) load.awaitingFilters = true;
			load.mounted = page;
			managedPages.add(page);
		}
	});
	router.on("change", () => {
		if (pending && !matches(pending.slug, undefined, pending.formName)) close();
	});
	window.addEventListener("offline", () => {
		if (pending) fail(pending);
	});
	window.DLPDeskFirstLoad = {
		warmPurchasing,
		takeStockRead,
		canOpenRoute,
		track,
		formReady,
		ownsPage,
		canRefresh,
		watchNativeList,
		pending: () => Boolean(pending),
		isPending: (route) => Boolean(pending && matches(pending.slug, route, pending.formName)),
	};
})();

// Company master list: directory by default, historical IDs remain addressable.
(() => {
	const companies = frappe.boot?.company_directory;
	const proto = frappe.views?.ListView?.prototype;
	if (!Array.isArray(companies) || !proto?.setup_view || proto.dlpDirectory) return;
	const setup = proto.setup_view;
	proto.dlpDirectory = true;
	proto.setup_view = function (...args) {
		const result = setup.apply(this, args);
		if (this.doctype !== "Company" || this.view !== "List" || this._dlpCompanyList)
			return result;
		this._dlpCompanyList = true;
		let all = false;
		const getFilters = this.get_filters_for_args;
		const searchParams = this.get_search_params;
		// Keep implicit scope out of URL and saved filters. A user-entered name filter still applies.
		let url = false;
		this.get_search_params = function (...params) {
			url = true;
			try {
				return searchParams.apply(this, params);
			} finally {
				url = false;
			}
		};
		this.get_filters_for_args = function (...params) {
			const filters = getFilters.apply(this, params);
			if (url || all) return filters;
			return [
				...filters,
				["Company", "name", "in", companies.length ? companies.slice() : [""]],
			];
		};
		const es = String(frappe.boot.lang || frappe.lang).startsWith("es");
		const caption = () =>
			all
				? es
					? "Solo activas"
					: "只看在用子公司"
				: es
				? "Incluir históricas"
				: "含历史公司";
		const button = this.page.add_inner_button(caption(), () => {
			all = !all;
			button.text(caption());
			this.start = 0;
			this.refresh();
		});
		return result;
	};
})();

// Use the options on this exact control: buyers, destinations and ledger filters have different scopes.
(() => {
	const frappe = window.frappe;
	if (!frappe?.boot || !window.document?.addEventListener) return;
	const key = (frappe.dlp_search_key = (text) =>
		text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replace(/\s+/g, ""));
	const viewport = window.visualViewport;

	let active;
	function start(event) {
		const select = event.target;
		if (event.type === "pointerdown" && event.pointerType === "touch") return;
		if (
			select.tagName !== "SELECT" ||
			select.multiple ||
			select.matches(":disabled") ||
			event.defaultPrevented ||
			event.ctrlKey ||
			event.metaKey
		)
			return;
		const keyboard = event.type === "keydown";
		if (
			keyboard
				? !["Enter", " ", "ArrowDown", "ArrowUp"].includes(event.key) &&
				  event.key.length !== 1
				: event.button !== 0 || event.shiftKey
		)
			return;
		const options = [...select.options].filter(
			(o) => !o.hidden && !o.matches(":disabled") && !o.parentElement.hidden
		);
		// A historical ledger may have companies only until its first BU request.
		const mixed =
			select.dataset.ledger === "company" &&
			/BU|unidades/i.test(select.getAttribute("aria-label"));
		if (
			!mixed &&
			!options.some(
				(o) => /^BU(?:CN|MX)\d{3}$/.test(o.value) && o.label.includes(o.value + " · ")
			)
		)
			return;
		event.preventDefault();
		event.stopPropagation();
		if (active?.select === select) return;
		active?.close();
		open(select, options, keyboard && event.key.length === 1 ? event.key.trim() : "", mixed);
	}
	document.addEventListener("pointerdown", start, true);
	document.addEventListener("click", start, true);
	document.addEventListener("keydown", start, true);

	function open(select, options, initial, mixed) {
		const es = String(frappe.boot.lang || frappe.lang).startsWith("es");
		const title = mixed
			? es
				? "Código, nombre, responsable o empresa"
				: "编码、名称、负责人或公司"
			: es
			? "Código, nombre o responsable"
			: "编码、中文名、西语名或负责人";
		const box = document.createElement("div");
		box.className = "dlp-bu-search";
		box.popover = "auto";
		box.innerHTML =
			'<input class="form-control" type="search" role="combobox" autocomplete="off" ' +
			'aria-autocomplete="list" aria-expanded="true" aria-controls="dlp-bu-options">' +
			'<div role="listbox" id="dlp-bu-options"></div><div role="status" hidden></div>';
		const [input, list, empty] = box.children;
		input.placeholder = title;
		input.setAttribute("aria-label", title);
		list.setAttribute("aria-label", "BU");
		empty.textContent = es ? "Sin coincidencias" : "没有匹配项";
		input.value = initial;
		let matches, index;
		active = { select, close };
		(select.closest(".modal, dialog") || document.body).append(box);
		position(select, box);
		if (box.showPopover) box.showPopover();
		else input.onblur = () => close(false);
		render();
		input.focus({ preventScroll: true });

		input.oninput = render;
		input.onkeydown = (event) => {
			event.stopPropagation();
			if (event.isComposing || event.keyCode === 229) return;
			if (event.key === "Tab") return close();
			if (!["ArrowUp", "ArrowDown", "Enter", "Escape"].includes(event.key)) return;
			event.preventDefault();
			if (event.key === "Escape") return close();
			if (!matches.length) return;
			if (event.key === "Enter") return choose(index);
			highlight(
				(index + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length
			);
		};
		list.onmousedown = (e) => e.preventDefault();
		list.onclick = (e) => {
			const item = e.target.closest('[role="option"]');
			if (item) choose(Number(item.dataset.index));
		};
		box.onbeforetoggle = (e) => {
			if (e.newState === "closed") close(false);
		};
		window.addEventListener("resize", reposition);
		viewport?.addEventListener("resize", reposition);
		viewport?.addEventListener("scroll", reposition);
		document.addEventListener("scroll", reposition, true);

		function render() {
			const query = key(input.value);
			matches = options.filter((o) => key(o.label).includes(query));
			list.replaceChildren(
				...matches.map((o, i) => {
					const item = document.createElement("div");
					item.id = "dlp-bu-hit-" + i;
					item.dataset.index = i;
					item.setAttribute("role", "option");
					item.setAttribute("aria-selected", String(o.selected));
					item.textContent = o.label;
					return item;
				})
			);
			empty.hidden = !!matches.length;
			input.removeAttribute("aria-activedescendant");
			if (matches.length)
				highlight(
					query
						? 0
						: Math.max(
								0,
								matches.findIndex((o) => o.selected)
						  )
				);
		}

		function highlight(i) {
			list.children[index]?.classList.remove("current");
			index = i;
			const item = list.children[index];
			item.classList.add("current");
			input.setAttribute("aria-activedescendant", item.id);
			item.scrollIntoView({ block: "nearest" });
		}

		function choose(i) {
			const option = matches[i];
			close();
			if (
				!select.isConnected ||
				select.matches(":disabled") ||
				!select.contains(option) ||
				option.hidden ||
				option.parentElement.hidden ||
				option.matches(":disabled") ||
				option.selected
			)
				return;
			option.selected = true;
			select.dispatchEvent(new Event("input", { bubbles: true }));
			select.dispatchEvent(new Event("change", { bubbles: true }));
		}

		function reposition(event) {
			if (event.target instanceof Node && box.contains(event.target)) return;
			if (!select.getClientRects().length) return close(false);
			position(select, box);
		}

		function close(restore = true) {
			active = null;
			input.onblur = null;
			window.removeEventListener("resize", reposition);
			viewport?.removeEventListener("resize", reposition);
			viewport?.removeEventListener("scroll", reposition);
			document.removeEventListener("scroll", reposition, true);
			box.onbeforetoggle = null;
			box.remove();
			if (restore) select.focus({ preventScroll: true });
		}
	}

	function position(select, box) {
		const r = select.getBoundingClientRect();
		const top = viewport?.offsetTop || 0,
			left = viewport?.offsetLeft || 0;
		const bottom = top + (viewport?.height || innerHeight);
		const width = viewport?.width || innerWidth;
		const w = Math.min(width - 20, Math.max(r.width, 470));
		const above = bottom - r.bottom < 290 && r.top - top > bottom - r.bottom;
		const edge = Math.max(top + 10, Math.min(bottom - 10, above ? r.top - 4 : r.bottom + 4));
		box.style.width = w + "px";
		box.style.left = Math.max(left + 10, Math.min(r.left, left + width - w - 10)) + "px";
		box.style.top = above ? "auto" : edge + "px";
		box.style.bottom = above ? innerHeight - edge + "px" : "auto";
		box.style.maxHeight = Math.min(360, (above ? edge - top : bottom - edge) - 10) + "px";
	}
})();

// Only translate the display side of Company links. Keep native queries, filters and IDs.
(() => {
	const labels = frappe.boot?.company_labels;
	if (!labels) return;
	const known = (value) => Object.hasOwn(labels, value);
	function install() {
		const link = frappe.ui?.form?.ControlLink?.prototype;
		if (!link || link.dlpCompanyLabels) return;
		link.dlpCompanyLabels = true;
		const { set_link_title, get_search_args, merge_duplicates } = link;
		link.set_link_title = function (value) {
			if (this.get_options() !== "Company" || !known(value)) {
				return set_link_title.apply(this, arguments);
			}
			this.title_value_map ||= {};
			this.label = labels[value];
			this.translate_and_set_input_value(this.label, value);
			return Promise.resolve();
		};
		link.get_search_args = function (text) {
			const args = get_search_args.apply(this, arguments);
			if (args?.doctype !== "Company" || !text || known(text)) return args;
			const term = text.trim().toLocaleLowerCase();
			const matches = Object.keys(labels).filter((k) =>
				labels[k].toLocaleLowerCase().includes(term)
			);
			const match = matches.find((k) => labels[k].toLocaleLowerCase() === term);
			if (match || matches.length === 1) args.txt = match || matches[0];
			else if (matches.length > 1 && !args.query && !args.filters?.name) {
				args.txt = "";
				args.filters = { ...args.filters, name: ["in", matches] };
			}
			return args;
		};
		link.merge_duplicates = function (results) {
			const items = merge_duplicates.apply(this, arguments);
			if (this.get_options() !== "Company") return items;
			return items.map((item) =>
				known(item.value) ? { ...item, label: labels[item.value] } : item
			);
		};
	}
	function options(root) {
		if (root.nodeType !== 1) return;
		const items = root.matches("option")
			? [root]
			: root.querySelectorAll("select option, datalist option");
		for (const opt of items) {
			const id = opt.value;
			if (!known(id) || opt.closest("[data-bu-custom]")) continue;
			if (opt.text.trim() !== id && !opt.hasAttribute("data-company-short")) continue;
			if (opt.closest("datalist")) {
				opt.label = labels[id];
			} else if (opt.text !== labels[id]) {
				opt.value = id;
				opt.dataset.companyShort = "1";
				opt.text = labels[id];
			}
		}
	}
	install();
	$(function () {
		install();
		options(document.body);
		// Keep the full bilingual choice readable in narrow BU columns, including dynamic forms.
		$(document).on("mouseenter focusin change", "select", function () {
			const text = this.selectedOptions[0]?.text || "";
			if (this.title && this.title !== this.dataset.buHint) return;
			if (/^BU(?:CN|MX)\d{3} · /.test(text)) {
				this.title = this.dataset.buHint = text;
			} else if (this.dataset.buHint) {
				this.removeAttribute("title");
				delete this.dataset.buHint;
			}
		});
		new MutationObserver((changes) => {
			for (const change of changes) {
				for (const node of change.addedNodes) options(node);
			}
		}).observe(document.body, { childList: true, subtree: true });
	});
	frappe.refresh_company_labels = (values) => {
		Object.assign(labels, values);
		options(document.body);
	};
})();
