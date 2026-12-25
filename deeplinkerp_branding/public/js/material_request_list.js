(function (root) {
	const translateText = (text, args = []) =>
		String((globalThis.__ || ((value) => value))(text)).replace(
			/\{(\d+)\}/g,
			(_, i) => args[i] ?? ""
		);
	const engine =
		typeof module === "object" && module.exports
			? require("./compact_list.js")
			: root.DeepLinkERPCompactList;
	const ws =
		typeof module === "object" && module.exports
			? require("./material_request_workspace.js")
			: root.DeepLinkERPMaterialRequestWorkspace;
	const categories = ws.categories;
	const spanishLabels = {
		全部申请: "Todas las solicitudes",
		按订单领料: "Por orden",
		消耗品补料: "Consumibles",
		物料明细: "Por material",
		只看需核对: "Solo por revisar",
		全部子公司: "Todas las empresas",
		全部仓库: "Todos los almacenes",
		"搜索 ODT、单号、产品、物料或型号": "Buscar ODT, folio, producto, material o modelo",
		需求单号: "Solicitud",
		产品: "Producto",
		申请类别: "Tipo de solicitud",
		子公司: "Empresa",
		发料仓库: "Almacén de salida",
		需求日期: "Fecha requerida",
		物料行数: "Partidas",
		申请单数: "Solicitudes",
		需核对: "Por revisar",
		发料进度: "Surtido",
		全部进度: "Todos los avances",
		待发料: "Pendiente",
		部分已发: "Parcial",
		已发完: "Surtido",
		操作: "Acción",
		选单: "Elegir",
		核对: "Revisar",
		记录: "Historial",
		发料: "Surtir",
		只看待核对: "Solo por revisar",
		显示全部: "Ver todo",
		多仓库: "Varios almacenes",
		查看领料: "Ver solicitud",
		申请: "Solicitado",
		已发: "Surtido",
		待发: "Pendiente",
		库存: "Existencia",
		缺口: "Faltante",
		查看: "Ver",
		展开: "Desplegar",
		收起: "Contraer",
		申请日期: "Fecha de solicitud",
		清空筛选: "Limpiar filtros",
		全部: "Todos",
		库位: "Ubicación",
		排序: "Ordenar",
		全部状态: "Todos los estados",
		物料名称: "Material",
		物料编码: "Código",
		单位: "Unidad",
		查看明细: "Ver detalle",
		更多筛选: "Más filtros",
	};
	const tr = (key) =>
		ws.spanish() && Object.hasOwn(spanishLabels, key) ? spanishLabels[key] : ws.t(key);
	const progressLabels = { pending: "待发料", partial: "部分已发", issued: "已发完" };
	const pendingView = "mes_pending";
	const issuedView = "mes_issued";
	const viewIds = [pendingView, issuedView, "all"];
	const issueTypes = [
		"Material Issue",
		"Material Transfer for Manufacture",
		"Injection Molding Issuance",
	];
	const legacyTypes = [
		"Purchase",
		"Material Transfer",
		"Material Issue",
		"Manufacture",
		"Subcontracting",
		"Customer Provided",
		"Material Transfer for Manufacture",
		"Injection Molding Issuance",
	];
	const categoryLabels = Object.assign(
		Object.create(null),
		categories,
		Object.fromEntries(legacyTypes.map((type) => [`legacy:${type}`, type]))
	);
	const pendingFields = ["name", "docstatus", "material_request_type", "status", "per_ordered"];
	const canShowPending = (controller) =>
		pendingFields.every((field) => controller.allowed.has(field));
	const escape = (value) =>
		String(value ?? "").replace(
			/[&<>"']/g,
			(char) =>
				({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char])
		);
	function viewQuery(args, controller) {
		const filters = [...(args.filters || [])];
		if (controller.mrKind)
			filters.push([
				"Material Request",
				"name",
				"in",
				controller.mrKindNames?.length ? controller.mrKindNames : [""],
			]);
		if (controller.mrKeyword)
			filters.push([
				"Material Request",
				"name",
				"in",
				controller.mrMatches?.length ? controller.mrMatches : [""],
			]);
		const category = controller.quick.custom_mes_issue_category;
		if (
			category?.startsWith("legacy:") &&
			legacyTypes.includes(category.slice(7)) &&
			controller.allowed.has("custom_mes_issue_category") &&
			controller.allowed.has("material_request_type")
		) {
			filters.push(
				["Material Request", "custom_mes_issue_category", "is", "not set"],
				["Material Request", "material_request_type", "=", category.slice(7)]
			);
		} else if (category && controller.allowed.has("custom_mes_issue_category")) {
			filters.push(["Material Request", "custom_mes_issue_category", "=", category]);
		}
		if (controller.allowed.has("schedule_date")) {
			if (controller.quick.need_from_date)
				filters.push([
					"Material Request",
					"schedule_date",
					">=",
					controller.quick.need_from_date,
				]);
			if (controller.quick.need_to_date)
				filters.push([
					"Material Request",
					"schedule_date",
					"<=",
					controller.quick.need_to_date,
				]);
		}
		if (controller.mrView === "all") return { ...args, filters };
		// The MES create path assigns this prefix. It also covers older rows whose source field is blank.
		const issueFilters = [
			["Material Request", "name", "like", "MAT-MR-MES-%"],
			["Material Request", "docstatus", "=", 1],
			["Material Request", "material_request_type", "in", issueTypes],
		];
		return {
			...args,
			filters: [
				...filters,
				...issueFilters,
				...(controller.mrView === issuedView
					? [["Material Request", "per_ordered", ">=", 100]]
					: [
							["Material Request", "status", "not in", ["Stopped", "Cancelled"]],
							["Material Request", "per_ordered", "<", 100],
					  ]),
			],
		};
	}
	function renderViewCounts(controller) {
		controller.$mrViews?.find("[data-mr-count]").each(function () {
			const count = controller.mrCounts?.[this.dataset.mrCount];
			controller.root
				.$(this)
				.text(typeof count === "number" ? count.toLocaleString() : count ?? "…");
		});
	}
	function refreshViewCounts(controller) {
		const frappe = controller.root.frappe;
		if (!frappe.call || !controller.originals?.get_args) return;
		let base;
		try {
			base = grid.buildQuery(
				controller.originals.get_args.call(controller.list),
				controller.quick,
				controller.allowed
			);
		} catch (_) {
			return;
		}
		const version = ++controller.mrCountVersion;
		controller.mrCounts = { [pendingView]: null, [issuedView]: null, all: null };
		if (!canShowPending(controller))
			controller.mrCounts[pendingView] = controller.mrCounts[issuedView] = "—";
		renderViewCounts(controller);
		for (const view of viewIds) {
			if (view === controller.mrView || (view !== "all" && !canShowPending(controller)))
				continue;
			const query = viewQuery(base, { ...controller, mrView: view });
			const args = grid.buildRequests(query, [], controller.allowed).count;
			Promise.resolve()
				.then(() =>
					frappe.call({ method: "frappe.desk.reportview.get_count", args, silent: true })
				)
				.then((response) => {
					if (version !== controller.mrCountVersion) return;
					controller.mrCounts[view] = Number(response.message || 0);
					renderViewCounts(controller);
				})
				.catch(() => {
					if (version !== controller.mrCountVersion) return;
					controller.mrCounts[view] = "—";
					renderViewCounts(controller);
				});
		}
	}
	function acceptCurrentCount(controller) {
		if (!controller.mrCounts) return;
		controller.mrCounts[controller.mrView] = controller.total;
		renderViewCounts(controller);
	}
	function setView(controller, view) {
		if (
			!viewIds.includes(view) ||
			(view !== "all" && !canShowPending(controller)) ||
			view === controller.mrView
		)
			return;
		controller.list.clear_checked_items?.();
		markView(controller, view);
		controller.setPage(0);
		return controller.refresh();
	}
	function markView(controller, view) {
		controller.mrView = view;
		controller.$mrViews?.find("[data-mr-view]").each(function () {
			const selected = this.dataset.mrView === view;
			controller.root
				.$(this)
				.attr("aria-pressed", String(selected))
				.toggleClass("btn-primary", selected)
				.toggleClass("btn-default", !selected);
		});
	}
	function mountViews(controller) {
		if (!controller.$filters) return;
		const $ = controller.root.$;
		const label = (text) => escape(tr(text));
		controller.$mrViews =
			$(`<div class="dlp-mr-view-strip"><div class="btn-group btn-group-sm dlp-mr-views" role="group" aria-label="${label(
				"物料需求视图"
			)}">
   ${[
		[pendingView, "待发料"],
		[issuedView, "已发完"],
		["all", "全部"],
   ]
		.map(
			([view, text]) =>
				`<button type="button" class="btn btn-sm ${
					controller.mrView === view ? "btn-primary" : "btn-default"
				}" data-mr-view="${view}" aria-pressed="${controller.mrView === view}" ${
					view !== "all" && !canShowPending(controller) ? "disabled" : ""
				}>${label(
					text
				)} <span class="dlp-mr-view-count" data-mr-count="${view}">…</span></button>`
		)
		.join("")}
  </div></div>`).insertBefore(controller.$filters);
		controller.$mrViews.on("click.dlpMRViews", "[data-mr-view]", (event) =>
			setView(controller, event.currentTarget.dataset.mrView)
		);
		if (controller.root.document) {
			if (!controller.root.document.getElementById("mr-issue-css"))
				$("<link>", {
					id: "mr-issue-css",
					rel: "stylesheet",
					href: "/assets/deeplinkerp_branding/css/material_request_list.css?v=2",
				}).appendTo("head");
			mountKind(controller);
			controller.list.page.wrapper
				.find(".page-form > .filter-section, .frappe-list > .filter-section")
				.appendTo(controller.$filters);
			const filters = $(
				'<details class="dlp-mr-filter-fold"><summary class="btn btn-default btn-sm"></summary></details>'
			).appendTo(controller.$mrViews);
			filters.find("summary").text(tr("更多筛选"));
			controller.$filters
				.addClass("mr-extra")
				.find(".dlp-po-clear-filters")
				.appendTo(controller.$filters);
			filters.on("toggle", () => controller.$filters.toggle(filters.prop("open")));
			controller.$filters.hide();
		}
		renderViewCounts(controller);
	}
	function mountKind(c) {
		const $ = c.root.$;
		const top = $('<div class="mr-grid-top"></div>').insertBefore(c.$mrViews);
		const tabs = $('<div role="tablist"></div>')
			.attr("aria-label", tr("需求类型"))
			.appendTo(top);
		const panel = c.list.$result.attr("id") || "dlp-mr-section-results";
		c.list.$result.attr({ id: panel, role: "tabpanel" });
		c.list.$frappe_list.addClass("mr-issue-grid");
		c.mrKind = "";
		c.pageSize = 12;
		c.$paging.find(".dlp-po-page-size").prepend('<option value="12">12</option>').val(12);
		c.setProviderScope("all", false);
		restoreColumnWidths(c);
		for (const [key, label] of [
			["", "全部申请"],
			["order", "按订单领料"],
			["consumable", "消耗品补料"],
			["lines", "物料明细"],
		]) {
			$("<button type='button' role='tab'></button>")
				.attr({
					"data-mr-kind": key,
					id: "dlp-mr-kind-" + (key || "all"),
					"aria-controls": panel,
				})
				.text(tr(label))
				.appendTo(tabs);
		}
		const check = $('<label class="mr-attention"><input type="checkbox"> </label>')
			.append(document.createTextNode(tr("只看需核对")))
			.appendTo(top);
		check.find("input").on("change", (e) => {
			c.mrReview = e.target.checked;
			c.setPage(0);
			c.refresh();
		});
		c.$toolbar.appendTo(top);
		function selectTab() {
			tabs.find("[data-mr-kind]").each(function () {
				const selected = this.dataset.mrKind === c.mrKind;
				$(this).attr({ "aria-selected": String(selected), tabindex: selected ? 0 : -1 });
				if (selected) c.list.$result.attr("aria-labelledby", this.id);
			});
		}
		selectTab();
		function setKind(kind) {
			c.mrKind = kind;
			c.providerRows = [];
			c.providerPayload = null;
			c.setPage(0);
			selectTab();
		}
		const beforeRefresh = c.list.before_refresh.bind(c.list);
		c.list.before_refresh = async (...args) => {
			if (
				(Object.keys(c.root.frappe.route_options || {}).length ||
					c.root.location?.search) &&
				c.list.parse_filters_from_route_options().length
			) {
				setKind("");
				markView(c, "all");
				c.list.clear_checked_items?.();
				c.resetAdvancedFilters?.();
				if (Object.keys(c.quick).length) {
					c.resetting = true;
					try {
						await c.resetQuickInputs();
					} finally {
						c.resetting = false;
					}
				}
			}
			return beforeRefresh(...args);
		};
		tabs.on("click", "[data-mr-kind]", (event) => {
			const kind = event.currentTarget.dataset.mrKind;
			if (kind === c.mrKind) return;
			setKind(kind);
			c.list.clear_checked_items?.();
			c.list.data = [];
			c.list.render_list();
			c.refresh();
		}).on("keydown", "[data-mr-kind]", (event) => {
			const options = tabs.find("[data-mr-kind]").get(),
				pos = options.indexOf(event.currentTarget);
			const next = {
				Home: 0,
				End: options.length - 1,
				ArrowLeft: (pos + options.length - 1) % options.length,
				ArrowRight: (pos + 1) % options.length,
			}[event.key];
			if (next == null) return;
			event.preventDefault();
			options[next].focus();
			options[next].click();
		});
		const term = tr("搜索 ODT、单号、产品、物料或型号");
		const input = $(
			'<input type="search" maxlength="120" class="form-control input-xs dlp-mr-search">'
		)
			.attr({ placeholder: term, "aria-label": term })
			.appendTo(c.$mrViews);
		let timer;
		input.on("input", () => {
			clearTimeout(timer);
			timer = setTimeout(() => {
				c.mrKeyword = String(input.val()).trim();
				c.setPage(0);
				c.refresh();
			}, 250);
		});
		c.$filters
			.find('[data-fieldname="company"].dlp-po-filter')
			.appendTo(c.$mrViews)
			.find("input")
			.attr("placeholder", tr("全部子公司"));
		function select(text, field, host) {
			return $('<select class="form-control input-xs"></select>')
				.attr("aria-label", tr(text))
				.append($("<option>").val("").text(tr(text)))
				.appendTo(host)
				.on("change", (e) => {
					c[field] = e.target.value;
					c.setPage(0);
					c.refresh();
				});
		}
		c.$mrWarehouse = select("全部仓库", "mrWarehouse", c.$mrViews);
		const stage = select("全部进度", "mrStage", c.$filters);
		for (const [key, label] of Object.entries(progressLabels))
			stage.append($("<option>").val(key).text(tr(label)));
		c.resetAdvancedFilters = () => {
			clearTimeout(timer);
			input.val("");
			check.find("input").prop("checked", false);
			c.$mrWarehouse.val("");
			stage.val("");
			c.mrReview = false;
			c.mrKeyword = c.mrWarehouse = c.mrStage = "";
		};
	}
	const minColumnWidth = 64,
		maxColumnWidth = 800;
	const clampWidth = (value) =>
		Math.max(minColumnWidth, Math.min(maxColumnWidth, Math.round(value)));
	const widthColumns = (c) => (c.providerScope === "all" ? reportColumns : columns);
	function widthStorageKey(controller) {
		const frappe = controller.root.frappe;
		return `${grid.preferenceKey(
			frappe.boot?.sitename || controller.root.location?.host,
			frappe.session?.user
		)}:${controller.providerScope === "all" ? "issue-grid:" : ""}widths`;
	}
	function restoreColumnWidths(controller) {
		let saved;
		try {
			saved = JSON.parse(
				controller.root.localStorage?.getItem(widthStorageKey(controller)) || "null"
			);
		} catch (_) {
			return;
		}
		if (!saved || typeof saved !== "object" || Array.isArray(saved)) return;
		for (const col of widthColumns(controller)) {
			const width = saved[col.fieldname];
			if (
				!(
					controller.providerAllowed ||
					controller.displayAllowed ||
					controller.allowed
				).has(col.fieldname) ||
				!Number.isFinite(width)
			)
				continue;
			// Earlier versions saved every default along with the user's resized columns.
			if (
				saved.version !== 2 &&
				(width === col.width ||
					(col.fieldname === "mr_availability" && [107, 165].includes(width)))
			)
				continue;
			col.width = clampWidth(width);
			col.manualWidth = true;
		}
	}
	function saveColumnWidths(controller) {
		const saved = Object.fromEntries(
			widthColumns(controller)
				.filter((col) => col.manualWidth)
				.map((col) => [col.fieldname, col.width])
		);
		try {
			controller.root.localStorage?.setItem(
				widthStorageKey(controller),
				JSON.stringify({ ...saved, version: 2 })
			);
		} catch (_) {
			/* Widths remain usable when browser storage is unavailable. */
		}
	}
	function pickingTracks(visible) {
		const growth = {
			company: 1,
			category: 1,
			warehouse: 2,
			folio: 1,
			odt: 1,
			material: 3,
			code: 1,
			products: 2,
			materials: 3,
			batches: 2,
			mr_product: 2,
			mr_item_name: 3,
			mr_item_code: 1,
			mr_location: 2,
			mr_process: 2,
		};
		const weights = visible.map((col) =>
			col.frozen || col.manualWidth ? 0 : growth[col.fieldname] || 0
		);
		if (!weights.some(Boolean)) {
			const stretch = visible.findLastIndex((col) => !col.frozen && !col.manualWidth);
			if (stretch >= 0) weights[stretch] = 1;
		}
		const totalWeight = weights.reduce((sum, w) => sum + w, 0);
		const minimum = visible.reduce((sum, col) => sum + col.width, 36);
		return visible.map((col, i) =>
			weights[i]
				? `calc(${col.width}px + max(0px, 100cqw - ${minimum}px) * ${
						weights[i] / totalWeight
				  })`
				: `${col.width}px`
		);
	}
	function previewColumnWidth(controller, field) {
		const host = controller.list.$result?.[0];
		if (!host?.querySelectorAll) return;
		const visible = controller.preferences.columns
			.map((name) => columns.find((col) => col.fieldname === name))
			.filter(Boolean);
		const tracks = controller.columnTemplate();
		for (const node of host.querySelectorAll(".dlp-po-grid-header, .dlp-po-grid-row"))
			node.style.setProperty("--dlp-po-columns", tracks);
		const resized = widthColumns(controller).find((col) => col.fieldname === field);
		for (const node of host.querySelectorAll(`.dlp-po-grid-cell[data-fieldname="${field}"]`))
			node.style.width = `${resized.width}px`;
		for (const node of host.querySelectorAll(`[data-mr-resize="${field}"]`))
			node.setAttribute("aria-valuenow", String(resized.width));
		const frozenEnd = visible.findIndex((col) => col.fieldname === "custom_odt");
		let left = 36;
		for (const col of visible.slice(0, frozenEnd + 1)) {
			for (const node of host.querySelectorAll(
				`.dlp-po-frozen[data-fieldname="${col.fieldname}"]`
			))
				node.style.setProperty("--dlp-po-left", `${left}px`);
			left += col.width;
		}
	}
	function mountColumnResize(controller) {
		restoreColumnWidths(controller);
		const { root, list } = controller;
		if (!root.document?.addEventListener || !list.$result?.on) return;
		const change = (field, width) => {
			const col = widthColumns(controller).find((entry) => entry.fieldname === field);
			if (!col || col.width === width) return false;
			col.width = width;
			col.manualWidth = true;
			previewColumnWidth(controller, field);
			return true;
		};
		const finish = (focusField) => {
			saveColumnWidths(controller);
			repaint(controller);
			if (focusField) list.$result.find(`[data-mr-resize="${focusField}"]`)[0]?.focus?.();
		};
		list.$result.on("click.dlpMRResize", "[data-mr-resize]", (event) => {
			event.preventDefault();
			event.stopPropagation();
		});
		list.$result.on("focusin.dlpMRResize", "[data-mr-resize]", (event) => {
			const handle = event.currentTarget;
			handle.setAttribute(
				"aria-valuenow",
				String(Math.round(handle.parentElement.getBoundingClientRect().width))
			);
		});
		list.$result.on("keydown.dlpMRResize", "[data-mr-resize]", (event) => {
			if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
			event.preventDefault();
			event.stopPropagation();
			const field = event.currentTarget.dataset.mrResize;
			const col = widthColumns(controller).find((entry) => entry.fieldname === field);
			const width =
				event.currentTarget.parentElement?.getBoundingClientRect().width || col?.width;
			if (
				col &&
				change(
					field,
					clampWidth(
						width + (event.key === "ArrowRight" ? 1 : -1) * (event.shiftKey ? 20 : 10)
					)
				)
			)
				finish(field);
		});
		list.$result.on("pointerdown.dlpMRResize", "[data-mr-resize]", (event) => {
			if (event.button !== 0) return;
			const field = event.currentTarget.dataset.mrResize;
			const col = widthColumns(controller).find((entry) => entry.fieldname === field);
			if (!col) return;
			event.preventDefault();
			event.stopPropagation();
			const startX = event.originalEvent?.clientX ?? event.clientX;
			const startWidth =
					event.currentTarget.parentElement?.getBoundingClientRect().width || col.width,
				pointerId = event.originalEvent?.pointerId ?? event.pointerId;
			let changed = false;
			const move = (next) => {
				if (next.pointerId !== pointerId) return;
				changed = change(field, clampWidth(startWidth + next.clientX - startX)) || changed;
			};
			const stop = (next) => {
				if (next.pointerId !== pointerId) return;
				root.document.removeEventListener("pointermove", move);
				root.document.removeEventListener("pointerup", stop);
				root.document.removeEventListener("pointercancel", stop);
				if (changed) finish();
			};
			root.document.addEventListener("pointermove", move);
			root.document.addEventListener("pointerup", stop);
			root.document.addEventListener("pointercancel", stop);
		});
	}
	function headerResizeHandle(controller, col) {
		const label = escape(
			`${controller.translate(col.label)}：${controller.translate("拖动或按方向键调整列宽")}`
		);
		return `<span class="dlp-mr-resize" data-mr-resize="${escape(
			col.fieldname
		)}" role="separator" tabindex="0" aria-orientation="vertical" aria-label="${label}" aria-valuemin="${minColumnWidth}" aria-valuemax="${maxColumnWidth}" aria-valuenow="${
			col.width
		}" title="${label}"></span>`;
	}
	const lineFields = [
		"mr_availability",
		"mr_process",
		"mr_item_code",
		"mr_item_name",
		"mr_pending",
		"mr_unit",
		"mr_location",
		"mr_requested",
		"mr_issued",
	];
	const computedFields = [...lineFields, "mr_product", "mr_link_state", "mr_spec"];
	const columns = [
		["custom_odt", "ODT", 94],
		["mr_item_name", "物料名称", 156],
		["mr_item_code", "物料编码", 124],
		["mr_pending", "待发数量", ws.spanish() ? 136 : 88],
		["mr_unit", "单位", 66],
		["mr_location", "发料库位", 180],
		["mr_product", "产品", 112],
		["mr_process", "生产工序", 156],
		["schedule_date", "需求日期", 112],
		["status", "状态", 104],
		["mr_link_state", "生产单关联", 134],
		["custom_mes_issue_category", "申请类别", 118],
		["mr_availability", "发料提示", ws.spanish() ? 235 : 174],
		["mr_requested", "需求数量", 94],
		["mr_issued", "已发料数量", 94],
		["company", "公司", 140],
		["custom_material_request_no", "MES申请号", 240],
		["transaction_date", "申请日期", 112],
		["set_from_warehouse", "来源仓库", 190],
		["per_ordered", "已发料/履行%", 112],
		["owner", "创建人", 128],
		["custom_picking_request_no", "需求单号", 162],
		["mr_spec", "规格", 132],
		["department", "申请部门", 128],
	].map(([fieldname, label, width]) => ({ fieldname, label, width }));
	const defaultColumns = [
		"custom_odt",
		"mr_product",
		"mr_item_name",
		"mr_pending",
		"mr_unit",
		"mr_location",
		"mr_availability",
	];
	const consumableColumns = [
		"custom_picking_request_no",
		"mr_item_code",
		"mr_item_name",
		"mr_spec",
		"department",
		"mr_pending",
		"mr_unit",
		"status",
		"mr_availability",
	];
	const es = ws.spanish();
	const reportColumns = [
		["folio", "需求单号", 154],
		["odt", "ODT", 90],
		["products", "产品", 96],
		["category", "申请类别", es ? 150 : 100],
		["company", "子公司", 120],
		["requests", "申请单数", es ? 106 : 90],
		["code", "物料编码", 132],
		["material", "物料名称", 148],
		["warehouse", "发料仓库", es ? 178 : 112],
		["schedule_date", "需求日期", es ? 158 : 124],
		["line_count", "物料行数", es ? 90 : 88],
		["review", "需核对", es ? 102 : 78],
		["progress", "发料进度", es ? 108 : 90],
		["bin", "库位", es ? 112 : 90],
		["uom", "单位", es ? 78 : 68],
		["qty", "申请", es ? 100 : 75],
		["issued", "已发", es ? 80 : 75],
		["pending", "待发", es ? 94 : 75],
		["stock", "库存", es ? 100 : 85],
		["shortfall", "缺口", es ? 94 : 76],
		["action", "操作", es ? 105 : 82],
		["materials", "待领物料", 210],
		["batches", "生产批次号", 190],
		["transaction_date", "申请日期", es ? 154 : 118],
		["owner", "创建人", 150],
		["department", "申请部门", 145],
		["custom_material_request_no", "MES申请号", 206],
	].map(([fieldname, label, width]) => ({ fieldname, label: tr(label), width }));
	const modes = {
		forms: "folio odt products category company warehouse schedule_date line_count review progress action",
		order: "odt products company requests warehouse schedule_date line_count review progress action",
		consumable:
			"folio code material category company warehouse schedule_date line_count review progress action",
		lines: "folio odt code material warehouse bin uom qty issued pending stock shortfall action",
	};
	const optionalColumns = [
		"materials",
		"batches",
		"transaction_date",
		"owner",
		"department",
		"custom_material_request_no",
	];
	function showColumn(c, field) {
		return (
			c.providerScope !== "all" ||
			modes[c.mrKind || "forms"].split(" ").includes(field) ||
			optionalColumns.includes(field)
		);
	}
	const unique = (values) => [...new Set(values.filter(Boolean))];
	function warehouseName(raw) {
		if (!raw) return "—";
		const name = raw
			.replace(/\s+-\s+[^-]+$/, "")
			.replace(/^Saldo\s+/i, "")
			.trim();
		const match = name.match(/^(.+?)\s+([\u3400-\u9fff][^\n]*)$/u);
		if (!match) return name;
		if (!ws.spanish() && match[2] === "仓")
			return match[1].replace(/^Almacén\s+/i, "") + " 仓";
		return match[ws.spanish() ? 1 : 2];
	}
	function docNo(doc) {
		return doc.custom_picking_request_no || doc.custom_material_request_no || doc.name;
	}
	const issueType = (d) =>
		tr(categories[d.custom_mes_issue_category] || d.material_request_type || "—");
	const titled = (label, title = label) =>
		'<span title="' + escape(title) + '">' + escape(label || "—") + "</span>";
	const reviewLine = (l) =>
		l.pending > 0 && (l.unassigned || !["done", "sufficient"].includes(ws.stateOf(l)));
	const hint = (line, doc) =>
		ws.stockHint?.(line, doc.name, doc.company) ??
		escape(tr(ws.pickLabels[ws.stateOf(line)] || "—"));
	function lineValue(key, line) {
		if (!line) return "—";
		if (key === "code") return titled(line.item_code);
		if (key === "material") return titled(ws.itemName(line.item_name), line.item_name);
		if (key === "warehouse")
			return titled(warehouseName(line.display_warehouse), line.display_warehouse);
		if (key === "bin") return titled(ws.binText?.(line) || line.display_bin);
		if (key === "uom") return escape(ws.unit(line.uom));
		if (key === "stock") {
			const unit =
				line.balance_unit && line.balance_unit !== line.uom
					? " " + ws.unit(line.balance_unit)
					: "";
			return escape(ws.number(line.stock) + unit);
		}
		if (key === "shortfall") {
			if (line.shortfall > 0)
				return '<strong class="mr-check">' + ws.number(line.shortfall) + "</strong>";
			if (reviewLine(line) && ws.stateOf(line) !== "sufficient")
				return (
					'<span class="mr-check" title="' +
					escape(tr(ws.pickLabels[ws.stateOf(line)])) +
					'">' +
					escape(tr("需核对")) +
					"</span>"
				);
			return "—";
		}
		return ws.number(line[key]);
	}
	function toggleCell(row, text, label, mode = "expand", cls = "") {
		return (
			'<button class="mr-cell-btn ' +
			cls +
			'" type="button" data-issue-toggle="' +
			mode +
			'" data-row="' +
			row._idx +
			'" aria-label="' +
			escape(label) +
			'" aria-expanded="' +
			Boolean(row.open) +
			'">' +
			escape(text) +
			"</button>"
		);
	}
	function expandArrow(c, row) {
		if (!row || c.mrKind === "lines") return "";
		return toggleCell(
			row,
			row.open ? "⌄" : "›",
			tr(row.open ? "收起" : "展开") + " " + docNo(row.docs[0]),
			"expand",
			"mr-arrow"
		);
	}
	function issueCell(key, row) {
		const doc = row.docs[0],
			multi = row.requests > 1,
			lines = row.docs.flatMap((d) => d.lines);
		const ref = docNo(doc),
			odt = doc.custom_odt;
		const list = (values) => {
			const items = unique(values);
			return titled(
				items[0] ? items[0] + (items.length > 1 ? " +" + (items.length - 1) : "") : "—",
				items.join(" / ")
			);
		};
		if (key === "folio")
			return '<strong class="mr-id">' + ws.formLink(doc.name, ref, ref) + "</strong>";
		if (key === "odt") {
			if (!odt) return "—";
			const link = multi
				? toggleCell(row, odt, odt, "expand", "mr-id")
				: row.layout === "order"
				? ws.formLink(doc.name, odt)
				: ws.orderLink(doc.name, { kind: doc.source_kind, odt }, odt);
			return '<strong class="mr-odt">' + link + "</strong>";
		}
		if (key === "products")
			return list(row.docs.map((d) => d.product && ws.localized(d.product)));
		if (key === "category") return titled(issueType(doc));
		if (key === "materials") return list(lines.map((l) => ws.itemName(l.item_name)));
		if (key === "batches") return list(row.docs.flatMap((d) => d.batches));
		if (key === "company") return titled(row.company);
		if (key === "warehouse")
			return titled(
				row.warehouses.length > 1 ? tr("多仓库") : warehouseName(row.warehouses[0]),
				row.warehouses.join(" / ")
			);
		if (key === "schedule_date" || key === "transaction_date")
			return list(row.docs.map((d) => ws.date(d[key])));
		if (key === "requests") return ws.number(row.requests);
		if (key === "line_count")
			return toggleCell(
				row,
				ws.number(row.line_count),
				ref + " " + tr("物料行数") + " " + row.line_count
			);
		if (key === "review")
			return row.review
				? toggleCell(
						row,
						ws.number(row.review),
						ref + " " + tr("需核对") + " " + row.review,
						"review",
						"mr-check"
				  )
				: '<span class="mr-good">0</span>';
		if (key === "progress")
			return (
				'<span class="mr-state" data-progress="' +
				escape(row.progress) +
				'">' +
				escape(tr(progressLabels[row.progress] || doc.status || "—")) +
				"</span>"
			);
		if (key === "action") {
			if (row.layout === "lines" && lines[0]?.pending > 0 && ws.stockHint)
				return hint(lines[0], doc);
			if (multi)
				return toggleCell(
					row,
					tr(row.open ? "收起" : "选单"),
					tr("选单") + " " + odt,
					"expand",
					"mr-link"
				);
			const label = tr(
				row.layout === "lines" || !row.progress
					? "查看"
					: row.progress === "issued"
					? "记录"
					: row.review
					? "核对"
					: "发料"
			);
			return (
				'<span class="mr-link">' +
				ws.formLink(doc.name, label, ref + " " + label) +
				"</span>"
			);
		}
		if (optionalColumns.includes(key)) return list(row.docs.map((d) => d[key]));
		if (
			key === "code" &&
			row.layout === "consumable" &&
			lines.length === 1 &&
			lines[0].item_code
		)
			return ws.formLink(doc.name, lines[0].item_code);
		if (lines.length > 1 && ["code", "material"].includes(key)) {
			const values = unique(
				lines.map((l) => (key === "code" ? l.item_code : ws.itemName(l.item_name)))
			);
			return toggleCell(
				row,
				(values[0] || "—") + (values.length > 1 ? " +" + (values.length - 1) : ""),
				values.join(" / ")
			);
		}
		return lineValue(key, lines[0]);
	}
	const orderProvider = {
		columns: reportColumns,
		virtualFields: reportColumns
			.map((c) => c.fieldname)
			.filter(
				(f) =>
					![
						"company",
						"schedule_date",
						"owner",
						"custom_material_request_no",
						"transaction_date",
						"department",
					].includes(f)
			),
		defaultColumns: reportColumns
			.map((c) => c.fieldname)
			.filter((f) => !optionalColumns.includes(f)),
		preferenceVersion: 72,
		migratePreferences: (p) => (p?.version === 72 ? p : { ...p, columns: undefined }),
		summary: () => "",
		emptyLabel: "没有符合条件的需求单",
		request(c, native) {
			const args = viewQuery(grid.buildQuery(native, c.quick, c.allowed), {
				...c,
				mrKind: "",
				mrView: "all",
				mrKeyword: "",
			});
			return {
				method: "deeplinkerp_branding.services.material_request_workspace.get_issue_page",
				args: {
					filters: args.filters,
					or_filters: args.or_filters,
					order_by: c.mrSort ? "schedule_date " + c.mrSort + ", name" : args.order_by,
					view: c.mrView,
					layout: c.mrKind || "forms",
					search: c.mrKeyword || "",
					warehouse: c.mrWarehouse || "",
					stage: c.mrStage || "",
					review_only: Number(Boolean(c.mrReview)),
					with_batches: Number(c.preferences.columns.includes("batches")),
				},
			};
		},
		onPayload(c) {
			const data = c.providerPayload;
			const keep = c.reviewedDoc;
			c.reviewedDoc = null;
			for (const row of c.providerRows) {
				row.layout = c.mrKind;
				if (keep && row.layout !== "lines" && row.docs.some((d) => d.name === keep)) {
					row.open = true;
					row.chosen = keep;
				}
			}
			c.mrCounts = data.counts || {};
			renderViewCounts(c);
			if (c.$mrWarehouse) {
				c.$mrWarehouse.find("option:not(:first)").remove();
				for (const raw of unique([...(data.warehouses || []), c.mrWarehouse])) {
					c.$mrWarehouse.append(
						c.root
							.$("<option>")
							.val(raw)
							.text(warehouseName(raw) + " · " + raw.split(" - ").pop())
							.attr("title", raw)
					);
				}
				c.$mrWarehouse.val(c.mrWarehouse || "");
			}
			if (data.unavailable)
				c.root.frappe.show_alert({ message: tr("MES 暂不可用"), indicator: "orange" });
		},
		renderValue: issueCell,
		async exportCurrent(c) {
			const { start, page_length, ...args } = c.list.get_args();
			if (!c.root.DeepLinkERPPurchaseOrderExport?.downloadWorkbook)
				await c.root.frappe.require(
					"/assets/deeplinkerp_branding/js/purchase_order_export.js"
				);
			const exporter = c.root.DeepLinkERPPurchaseOrderExport;
			const workbook = await exporter.fetchNativeWorkbook(
				c.root,
				{
					...args,
					columns: c.preferences.columns.filter(
						(field) => field !== "action" && showColumn(c, field)
					),
				},
				"deeplinkerp_branding.services.material_request_export.export_issue_page"
			);
			exporter.downloadWorkbook(c.root, workbook, c.translate("Material Request"));
		},
	};
	function migrateColumns(value) {
		if (!value || !Array.isArray(value.columns)) return value;
		const old = value.columns.filter((key) => key !== "name");
		if (!old.length) return { ...value, columns: undefined };
		if (
			value.version < 7 &&
			old.includes("custom_picking_request_no") &&
			old.includes("mr_spec")
		) {
			if (!old.includes("mr_item_code"))
				old.splice(old.indexOf("custom_picking_request_no") + 1, 0, "mr_item_code");
			if (value.version < 6 && !old.includes("mr_availability")) old.push("mr_availability");
		}
		if (value.version >= 4) return { ...value, columns: old };
		const former = columns.slice(0, 12).map((col) => col.fieldname);
		const inherited = [
			"transaction_date",
			"company",
			"set_from_warehouse",
			"per_ordered",
			"custom_material_request_no",
		];
		if (value.version === 3) {
			const expected = [...defaultColumns, ...inherited];
			return old.length === expected.length && expected.every((key) => old.includes(key))
				? { ...value, columns: defaultColumns }
				: value;
		}
		if (value.version === 2 && !former.every((key) => old.includes(key))) return value;
		const extras = old.filter(
			(key) => !former.includes(key) && (value.version || key !== "owner")
		);
		return {
			...value,
			columns:
				extras.length === inherited.length &&
				inherited.every((key) => extras.includes(key))
					? defaultColumns
					: [...new Set([...defaultColumns, ...extras])],
		};
	}
	function repaint(c) {
		c.list.render_list();
		c.list.set_rows_as_checked?.();
		for (const d of c.list.data || []) {
			if (!d._mrOpen || !d._mrDetail) continue;
			const area = c.list.$result
				.find("[data-mr-inline]")
				.filter((_, el) => el.dataset.mrInline === d.name);
			if (area.length) ws.bindPicking(area, d._mrDetail, d._mrState);
		}
	}
	function loadRows(c, response) {
		const docs = c.list.data || [];
		const page = response?.message?.picking,
			term = c.mrKeyword || "";
		for (const doc of docs) {
			const context = page?.requests[doc.name];
			if (!context) {
				doc._mrError = true;
				continue;
			}
			const all = c.root.frappe.utils.dict(page.keys, context.lines),
				hits = c.mrLineMatches?.[doc.name];
			doc._mr = { ...context, lines: all, pick_labels: page.labels || ws.pickLabels };
			const matches =
				term &&
				all.filter(
					(l) =>
						hits?.ids?.includes(l.name) ||
						hits?.indexes?.includes(l.idx) ||
						[l.item_code, l.item_name, l.location, l.bin_label].some((v) =>
							String(v || "")
								.toLocaleLowerCase()
								.includes(term.toLocaleLowerCase())
						)
				);
			doc._mrLines = matches.length ? matches : all;
			doc._mrSummary = ws.overview(doc._mrLines);
			doc._mrTerm = matches.length ? term : "";
		}
	}
	const routeClass = "dlp-material-request-grid-active";
	function onRouteChange(c, active) {
		// The router changes before Desk hides the current list on a cold form load.
		const page = c?.list.page?.wrapper;
		if (active || !page?.[0] || page[0] !== c.root.frappe.container?.page) return;
		const classes = c.root.document.body.classList,
			routes = c.root.__dlpActiveGridRoutes;
		// Shared grid styling also follows the set of visible lists in Desk.
		const visible = (show) => {
			classes.toggle(routeClass, show);
			if (!routes) return;
			if (show) routes.add(routeClass);
			else routes.delete(routeClass);
			classes.toggle("dlp-grid-active", routes.size > 0);
		};
		visible(true);
		page.off("hide.dlpMRLayout").one("hide.dlpMRLayout", () => visible(false));
	}
	// Keep the list on screen until this exact request can paint its picking rows.
	let opening;
	async function openPicking(c, event) {
		if (event.button > 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)
			return;
		event.preventDefault();
		event.stopPropagation();
		const link = event.currentTarget,
			name = link.dataset.mrForm,
			route = root.frappe.get_route();
		if (opening?.name === name && opening.route === route) return;
		const pending = (opening = { name, route, kind: c.mrKind });
		const current = () =>
			opening === pending && root.frappe.get_route() === route && c.mrKind === pending.kind;
		const hint = root
			.$('<span role="status" class="text-muted"> …</span>')
			.attr("aria-label", ws.t("正在读取…"))
			.appendTo(link);
		try {
			pending.result = await ws.call("get_workspace", { names: [name], detail: true });
			if (!current()) return;
			if (!pending.result?.[name]) throw Error();
			await root.frappe.set_route("Form", "Material Request", name);
			// Desk can finish routing before the first form-refresh. Bind to that visit only.
			const target = root.frappe.get_route();
			if (target[0] === "Form" && target[1] === "Material Request" && target[2] === name)
				pending.target = target;
		} catch (_) {
			if (current())
				root.frappe.show_alert({ message: ws.t("物料读取失败，重试"), indicator: "red" });
		} finally {
			hint.remove();
			if (opening === pending && !pending.target) opening = null;
		}
	}
	const detailFields = [
		"code",
		"material",
		"warehouse",
		"bin",
		"uom",
		"qty",
		"issued",
		"pending",
		"stock",
		"shortfall",
	];
	function inlineRows(c, row) {
		if (!row.open) return "";
		const doc = row.docs.find((d) => d.name === row.chosen) || row.docs[0];
		const nav =
			row.docs.length < 2
				? ""
				: "<nav>" +
				  row.docs
						.map(
							(d, i) =>
								'<button type="button" class="mr-cell-btn" data-issue-doc="' +
								i +
								'" aria-pressed="' +
								(d === doc) +
								'">' +
								escape(
									docNo(d) + " · " + issueType(d) + " (" + d.lines.length + ")"
								) +
								"</button>"
						)
						.join("") +
				  "</nav>";
		const review = doc.lines.filter(reviewLine);
		const filter = review.length
			? '<button type="button" class="mr-cell-btn mr-link" data-issue-focus aria-pressed="' +
			  Boolean(row.onlyReview) +
			  '">' +
			  escape(
					tr(row.onlyReview ? "显示全部" : "只看待核对") +
						" " +
						(row.onlyReview ? doc.lines.length : review.length)
			  ) +
			  "</button>"
			: "";
		const lines = row.onlyReview && review.length ? review : doc.lines;
		const headers = detailFields
			.map(
				(key) =>
					'<th scope="col">' +
					escape(reportColumns.find((col) => col.fieldname === key).label) +
					"</th>"
			)
			.join("");
		const body = lines
			.map(
				(line) =>
					"<tr>" +
					detailFields.map((key) => "<td>" + lineValue(key, line) + "</td>").join("") +
					"<td>" +
					hint(line, doc) +
					"</td></tr>"
			)
			.join("");
		return (
			'<section class="mr-issue-detail" data-issue-index="' +
			row._idx +
			'">' +
			nav +
			'<div class="mr-detail-caption"><strong>' +
			escape(docNo(doc) + " · " + issueType(doc)) +
			"</strong><span>" +
			escape([doc.company, ws.date(doc.schedule_date)].filter(Boolean).join(" / ")) +
			"</span>" +
			filter +
			'<span class="mr-link">' +
			ws.formLink(doc.name, tr(doc.progress === "issued" ? "记录" : "查看领料")) +
			"</span></div>" +
			"<table><thead><tr>" +
			headers +
			'<th scope="col">' +
			escape(tr("发料提示")) +
			"</th></tr></thead><tbody>" +
			body +
			"</tbody></table></section>"
		);
	}
	function changeDetail(c, event) {
		event.preventDefault();
		event.stopPropagation();
		const el = event.currentTarget,
			{ row: index, issueToggle: mode, issueDoc: pos } = el.dataset;
		const row = c.providerRows[index ?? el.closest("[data-issue-index]").dataset.issueIndex];
		if (!row) return;
		if (mode) {
			for (const other of c.providerRows) if (other !== row) other.open = false;
			row.open = !row.open || (mode === "review" && !row.onlyReview);
			row.onlyReview = mode === "review";
			const target = row.onlyReview
				? row.docs.find((d) => d.lines.some(reviewLine))
				: row.docs.find((d) => d.name === row.focus) ||
				  row.docs.find((d) => d.progress === "pending" || d.progress === "partial");
			row.chosen = (target || row.docs[0]).name;
		} else if (pos != null) {
			row.chosen = row.docs[pos].name;
			row.onlyReview = false;
		} else row.onlyReview = !row.onlyReview;
		c.list.render_list();
		const selector = mode
			? '[data-row="' + row._idx + '"][data-issue-toggle="' + mode + '"]'
			: pos != null
			? '[data-issue-doc="' + pos + '"]'
			: "[data-issue-focus]";
		c.list.$result.find(selector)[0]?.focus({ preventScroll: true });
	}
	function issueHeader(c, col) {
		const sort =
			col.fieldname === "schedule_date"
				? '<button type="button" class="mr-cell-btn" data-issue-sort aria-label="' +
				  escape(tr("排序")) +
				  '">' +
				  (c.mrSort === "asc" ? "↑" : c.mrSort === "desc" ? "↓" : "⇅") +
				  "</button>"
				: "";
		return sort + headerResizeHandle(c, col);
	}
	function bindWorkspace(c) {
		const result = c.list.$result;
		if (!result?.off) return;
		ws.bindOrders(result);
		result
			.off(".dlpMRPick")
			.on("click.dlpMRPick", "[data-mr-form]", (event) => openPicking(c, event))
			.on("click.dlpMRPick", "[data-stock-line]", (e) =>
				ws.reviewStock(e, (name) => {
					c.reviewedDoc = name;
					return c.refresh();
				})
			)
			.on(
				"click.dlpMRPick",
				"[data-issue-toggle],[data-issue-doc],[data-issue-focus]",
				(e) => changeDetail(c, e)
			)
			.on("click.dlpMRPick", "[data-issue-sort]", (event) => {
				event.preventDefault();
				event.stopPropagation();
				c.mrSort = c.mrSort === "asc" ? "desc" : "asc";
				c.setPage(0);
				c.refresh();
			})
			.on("click.dlpMRPick", "[data-mr-lines]", async (event) => {
				event.preventDefault();
				event.stopPropagation();
				const doc = c.list.data.find(
					(row) => row.name === event.currentTarget.dataset.mrLines
				);
				if (!doc) return;
				const nextFilter = event.currentTarget.dataset.mrViewState;
				doc._mrState ||= { mode: "material", query: doc._mrTerm };
				const switching = nextFilter != null && nextFilter !== doc._mrState.filter;
				doc._mrOpen = switching || !doc._mrOpen;
				if (nextFilter != null) {
					doc._mrState.filter = nextFilter;
					doc._mrState.groupKey = null;
				}
				const current = () => c.list.data.includes(doc);
				repaint(c);
				if (doc._mrOpen && !doc._mrDetail && !doc._mrLoading) {
					doc._mrLoading = true;
					try {
						const values = await ws.call("get_workspace", {
							names: [doc.name],
							detail: true,
						});
						if (!values[doc.name]) throw Error();
						doc._mrDetail = values[doc.name];
						doc._mrDetailError = false;
					} catch (_) {
						doc._mrDetailError = true;
					} finally {
						doc._mrLoading = false;
						if (current()) repaint(c);
					}
				}
				if (current())
					result
						.find("[data-mr-lines]")
						.filter(
							(_, el) =>
								el.dataset.mrLines === doc.name &&
								el.dataset.mrViewState === nextFilter
						)
						.first()
						.trigger("focus");
			})
			.on("click.dlpMRPick", "[data-mr-retry]", (event) => {
				event.stopPropagation();
				c.refresh();
			});
	}
	function rowExtra(c, doc) {
		if (c.providerScope === "all") return inlineRows(c, doc);
		if (doc._mrError)
			return (
				'<button class="btn btn-link btn-xs" data-mr-retry>' +
				escape(c.translate("物料读取失败，重试")) +
				"</button>"
			);
		if (!doc._mrOpen) return "";
		const content = doc._mrDetail
			? ws.pickSearch(doc._mrState.query) + "<div data-mr-materials></div>"
			: doc._mrDetailError
			? '<button type="button" class="btn btn-link" data-mr-retry>' +
			  escape(c.translate("物料读取失败，重试")) +
			  "</button>"
			: escape(c.translate("正在读取…"));
		return (
			'<section class="dlp-mr-inline" data-mr-inline="' +
			escape(doc.name) +
			'">' +
			content +
			"</section>"
		);
	}
	function workValue(field, doc, fmt) {
		const source = doc._mr?.source,
			list = doc._mrLines || [],
			first = list[0],
			sum = doc._mrSummary;
		if (field === "custom_odt") {
			const odt =
				!fmt.allowed || fmt.allowed.has("custom_odt")
					? ws.orderLink(doc.name, source, doc.custom_odt)
					: "";
			if (odt || !doc.name) return odt;
			return (
				'<span class="list-subject">' +
				ws.formLink(doc.name, "—", tr("查看明细")) +
				"</span>"
			);
		}
		if (field === "mr_product") return escape(ws.localized(source?.product));
		if (field === "mr_link_state") return escape(ws.linkState(doc, doc._mr));
		if (field === "custom_picking_request_no")
			return ws.formLink(doc.name, doc.custom_picking_request_no || "—");
		if (field === "mr_spec")
			return escape(
				[...new Set(list.map((l) => l.spec).filter(Boolean))].join(" / ") || "—"
			);
		if (!lineFields.includes(field)) return;
		if (!first) return "—";
		const detailButton = (label, filter) =>
			'<button type="button" class="btn btn-link dlp-mr-drill" data-mr-lines="' +
			escape(doc.name) +
			'" ' +
			(filter ? 'data-mr-view-state="' + escape(filter) + '" ' : "") +
			'aria-expanded="' +
			Boolean(doc._mrOpen && (!filter || doc._mrState?.filter === filter)) +
			'">' +
			escape(label) +
			"</button>";
		if (field === "mr_item_name") {
			const name = ws.itemName(first.item_name);
			return detailButton(
				sum.parts.length > 1 ? ws.formats("{0} 等 {1} 类", name, sum.parts.length) : name
			);
		}
		if (field === "mr_item_code") {
			const codes = [...new Set(list.map((l) => l.item_code).filter(Boolean))];
			if (!codes.length) return "—";
			if (list.length === 1) return ws.formLink(doc.name, codes[0]);
			return detailButton(
				codes.length === 1 ? codes[0] : codes[0] + " +" + (codes.length - 1)
			);
		}
		if (field === "mr_location") {
			if (sum.bins === 1) {
				const line = list.find((l) => l.location);
				return (
					'<span title="' +
					escape(line.location) +
					'">' +
					ws.pickLocation(line) +
					"</span>"
				);
			}
			return sum.bins ? escape(ws.formats("{0} 个库位", sum.bins)) : ws.pickLocation(first);
		}
		if (field === "mr_availability") {
			const counts = new Map();
			for (const line of list) {
				const s = ws.stateOf(line);
				counts.set(s, (counts.get(s) || 0) + 1);
			}
			const present = Object.entries(doc._mr.pick_labels || {}).filter(([key]) =>
				counts.has(key)
			);
			const issues = present.filter(([key]) => key !== "sufficient" && key !== "done");
			const hints = (issues.length ? issues : present).map(([key, hint]) => {
				const label = ws.t(hint),
					count = counts.get(key);
				const text =
					list.length === 1
						? label
						: ws.formats(
								count === 1 ? "{0}（1 行）" : "{0}（{1} 行）",
								label,
								ws.number(count)
						  );
				return detailButton(text, key);
			});
			return hints.length ? '<div class="dlp-mr-hints">' + hints.join("") + "</div>" : "—";
		}
		if (field === "mr_process")
			return escape(ws.stages({ stages: list.flatMap((l) => l.stages || []) }));
		if (field === "mr_unit")
			return escape(ws.unit(list.length === 1 ? first.uom : sum.perPart.uom));
		const metric = { mr_requested: "qty", mr_issued: "issued", mr_pending: "pending" }[field];
		if (!metric) return;
		if (list.length === 1) return ws.number(first[metric]);
		if (sum.parts.length === 1) return ws.number(ws.amount(list, metric).value);
		return metric === "pending" && sum.perPart.value != null
			? escape(ws.formats("每类 {0}", ws.number(sum.perPart.value)))
			: detailButton(ws.t("见明细"));
	}
	async function exportCurrent(controller, args, fields) {
		const { root } = controller;
		if (!root.DeepLinkERPPurchaseOrderExport?.downloadWorkbook)
			await root.frappe.require("/assets/deeplinkerp_branding/js/purchase_order_export.js");
		const exporter = root.DeepLinkERPPurchaseOrderExport;
		const request = {
			columns: fields,
			filters: args.filters,
			or_filters: args.or_filters,
			order_by: args.order_by,
			group_by: args.group_by,
		};
		const workbook = await exporter.fetchNativeWorkbook(
			root,
			request,
			"deeplinkerp_branding.services.material_request_export.export_rows"
		);
		exporter.downloadWorkbook(root, workbook, controller.translate("Material Request"));
	}
	const grid = engine.create({
		exportCurrent,
		provider: orderProvider,
		doctype: "Material Request",
		columns,
		defaultColumns,
		computedFields,
		lineFields,
		columnTracks: pickingTracks,
		preferenceVersion: 7,
		migratePreferences: migrateColumns,
		controllerKey: "dlpMaterialRequestGrid",
		onColumnsChange: (c) => {
			if (c.preferences.columns.includes("batches")) return c.refresh();
		},
		routeClass,
		onRouteChange,
		freezeUntil: "custom_odt",
		numbers: [
			"line_count",
			"review",
			"requests",
			"qty",
			"issued",
			"pending",
			"stock",
			"shortfall",
			"per_ordered",
			"mr_pending",
			"mr_requested",
			"mr_issued",
		],
		dates: ["transaction_date", "schedule_date"],
		quickFields: ["custom_odt", "status", "company"],
		searchFields: ["name", "custom_material_request_no"],
		extraFields: ["name", "material_request_type", "modified"],
		onMount: (c) => {
			c.list.method =
				"deeplinkerp_branding.services.material_request_workspace.get_list_page";
			c.mrView = canShowPending(c) ? pendingView : "all";
			c.mrCounts = { [pendingView]: null, [issuedView]: null, all: null };
			c.mrCountVersion = 0;
			mountColumnResize(c);
			bindWorkspace(c);
		},
		onRequestStart: (c) => {
			c.mrCountVersion++;
			c.mrCounts = { [pendingView]: null, [issuedView]: null, all: null };
			renderViewCounts(c);
		},
		onRows: (c, response) => {
			loadRows(c, response);
			refreshViewCounts(c);
		},
		onCount: acceptCurrentCount,
		mountControls: mountViews,
		transformQuery: viewQuery,
		headerCellExtra: issueHeader,
		hideSequence: true,
		pageCheckbox: expandArrow,
		visibleColumns: showColumn,
		rowExtra,
		controls: [
			{ fieldname: "custom_odt", fieldtype: "Data", label: translateText("ODT") },
			{
				fieldname: "custom_mes_issue_category",
				fieldtype: "Select",
				label: translateText("申请类别"),
				options: `\nconsumable\nraw_material\nsemi_finished\nunclassified\n${legacyTypes
					.map((type) => `legacy:${type}`)
					.join("\n")}`,
			},
			{ fieldname: "status", fieldtype: "Select", label: translateText("状态") },
			{
				fieldname: "company",
				fieldtype: "Link",
				options: "Company",
				label: translateText("公司"),
			},
			{
				fieldname: "from_date",
				fieldtype: "Date",
				label: translateText("申请日期起"),
				permission_field: "transaction_date",
			},
			{
				fieldname: "to_date",
				fieldtype: "Date",
				label: translateText("申请日期止"),
				permission_field: "transaction_date",
			},
			{
				fieldname: "need_from_date",
				fieldtype: "Date",
				label: translateText("需求日期起"),
				permission_field: "schedule_date",
			},
			{
				fieldname: "need_to_date",
				fieldtype: "Date",
				label: translateText("需求日期止"),
				permission_field: "schedule_date",
			},
		],
		optionalFields: ["custom_odt", "custom_mes_issue_category", "custom_material_request_no"],
		legacyDisplayFields: ["custom_odt", "custom_mes_issue_category"],
		optionLabels: { custom_mes_issue_category: categoryLabels },
		renderValue(field, doc, formatters, escape) {
			if (field !== "custom_mes_issue_category") return workValue(field, doc, formatters);
			if (field === "custom_mes_issue_category")
				return escape(
					(!formatters.allowed || formatters.allowed.has(field)
						? (formatters.translate || ((x) => x))(
								categories[doc.custom_mes_issue_category] || ""
						  )
						: "") ||
						(formatters.allowed && !formatters.allowed.has("material_request_type")
							? ""
							: (formatters.translate || ((x) => x))(
									doc.material_request_type || ""
							  ))
				);
		},
	});
	grid.categories = categories;
	grid.takePicking = (name) => {
		if (!opening?.result || opening.name !== name) return;
		if (opening.target && opening.target !== root.frappe.get_route()) return;
		const result = opening.result;
		opening = null;
		return result;
	};
	if (typeof module === "object" && module.exports) module.exports = grid;
	root.DeepLinkERPMaterialRequestGrid = grid;
	grid.install(root);
})(typeof globalThis !== "undefined" ? globalThis : this);
