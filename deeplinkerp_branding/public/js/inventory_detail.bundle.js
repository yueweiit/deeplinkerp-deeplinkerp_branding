(function (globalThis) {
	"use strict";

	const DEFAULT_PAGE_LENGTH = 200;
	const MIN_PAGE_LENGTH = 1;
	const MAX_PAGE_LENGTH = 2500;
	const BOM_USAGE_LABELS = {
		used: "已用于 BOM",
		unused: "未用于 BOM",
		"": "",
	};
	const BOM_USAGE_SCOPE = "all_companies";
	const CHOICE_SCOPE = [
		"business_unit",
		"company",
		"warehouse",
		"stock_stage",
		"quick_lookup",
		"all_companies",
		"item_group",
		"product_code",
		"product_name",
		"only_frequent",
	];
	const COLOR_CATEGORIES = new Set(["semi_finished", "finished_goods"]);
	const FLAT_CATEGORIES = new Set([...COLOR_CATEGORIES, "mold"]);
	function positiveStockView(company, category) {
		return (
			["YUEWEI MX", "YW MOLDES"].includes(company) &&
			(category === "material" || category === "semi_finished")
		);
	}
	function usesQuickLookup(page, company = page.company) {
		return Boolean(page.config?.quickLookup) && ["YUEWEI MX", "YW MOLDES"].includes(company);
	}

	function positiveStockFilter(page, company) {
		return usesQuickLookup(page, company) || positiveStockView(company, page.config?.category);
	}

	const ITEM_QUICK_ENTRY_FIELDS = [
		"item_name",
		"custom_specifications",
		"custom_sku",
		"custom_dpci",
		"custom_item_classification",
		"custom_external_code",
		"custom_original_identifier_alias",
		"custom_short_name",
		"custom_item_short_name",
		"custom_mnemonic_code",
	];
	const COUNT_UOM_TOKENS = [
		"个",
		"件",
		"套",
		"卷",
		"包",
		"张",
		"片",
		"支",
		"条",
		"台",
		"pieza",
		"conjunto",
		"rollo",
		"paquete",
		"hoja",
		"ramo",
		"barra",
		"unidad",
	];
	const COMPLEX_PURPOSE_MESSAGE =
		"该类型需要在标准物料移动表单中补充工单、BOM、批次、序列号或物料角色等字段。";

	function __(message, replacements) {
		const translate = globalThis.__ || globalThis.frappe?._;
		if (typeof translate === "function") return translate(message, replacements);
		return message.replace(/\{(\d+)\}/g, (match, index) => replacements?.[index] ?? match);
	}

	function inventoryItemQuickFields(meta, standardFields) {
		const fields = new Map(standardFields.map((field) => [field.fieldname, field]));
		for (const field of meta.fields) {
			if (
				ITEM_QUICK_ENTRY_FIELDS.includes(field.fieldname) &&
				!fields.has(field.fieldname) &&
				!field.hidden &&
				!field.read_only &&
				!field.is_virtual &&
				!field.permlevel &&
				field.fieldtype !== "Table"
			) {
				fields.set(field.fieldname, field);
			}
		}
		const take = (keys) =>
			keys.flatMap((key) => {
				const field = fields.get(key);
				fields.delete(key);
				return field ? [field] : [];
			});
		const basic = take([
			"naming_series",
			"item_code",
			"item_name",
			"item_group",
			"stock_uom",
			"custom_specifications",
			"custom_sku",
		]);
		const properties = take(["is_stock_item", "is_fixed_asset"]);
		const identifiers = take(
			ITEM_QUICK_ENTRY_FIELDS.filter((key) => {
				const field = fields.get(key);
				return field && !field.reqd && !field.mandatory_depends_on;
			})
		).map((field) =>
			field.fieldname === "custom_item_short_name"
				? { ...field, label: __("MES 物料简称") }
				: field
		);
		return [
			...quickItemSection("basic", __("Basic Item Details"), [...basic, ...fields.values()]),
			...quickItemSection("properties", __("Item Properties"), properties),
			...quickItemSection("identifiers", __("Other Identifiers"), identifiers, true),
		];
	}

	function quickItemSection(key, label, fields, collapsible = false) {
		if (!fields.length) return [];
		const name = `inventory_item_${key}`;
		const column = { fieldtype: "Column Break", fieldname: `${name}_column` };
		return [
			{
				fieldtype: "Section Break",
				fieldname: name,
				label,
				collapsible: Number(collapsible),
			},
			...fields.filter((_, index) => index % 2 === 0),
			...(fields.length > 1
				? [column, ...fields.filter((_, index) => index % 2 === 1)]
				: []),
		];
	}

	function openInventoryItemQuickEntry() {
		if (!globalThis.frappe?.model?.can_create?.("Item")) return;
		if (frappe.create_routes?.Item) return frappe.new_doc("Item");
		const Base = frappe.ui?.form?.ItemQuickEntryForm || frappe.ui?.form?.QuickEntryForm;
		if (!Base) return frappe.new_doc("Item");
		class InventoryItemQuickEntryForm extends Base {
			set_meta_and_mandatory_fields() {
				super.set_meta_and_mandatory_fields();
				this.docfields = inventoryItemQuickFields(this.meta, this.docfields);
			}

			render_dialog() {
				this.size = "large";
				super.render_dialog();
				this.$wrapper?.addClass("dlp-item-quick-entry");
				this.sections_dict?.inventory_item_identifiers?.collapse(true);
			}
		}
		frappe.quick_entry = new InventoryItemQuickEntryForm("Item");
		return frappe.quick_entry.setup();
	}

	function scopeCompany(page) {
		const fields = page.fields;
		if (!fields?.business_unit) return fields?.company?.get_value?.() || "";
		return fields.business_unit.get_value() === page.unit &&
			fields.warehouse.get_value() === page.warehouse
			? page.company
			: "";
	}

	function setOptions(field, options, value) {
		field.df.options =
			options.length && value ? options : [{ value: "", label: "" }, ...options];
		field.set_options(value);
		return field.set_model_value(value);
	}

	async function resetWarehouseFilters(page) {
		for (const key of [
			"item_group",
			"product_name",
			"model",
			"stock_stage",
			"warehouse_location",
		]) {
			if (page.fields[key]) await page.fields[key].set_value("");
		}
	}

	async function loadUnits(page) {
		const category = page.config.category;
		const initial = globalThis.DLPDeskFirstLoad?.takeStockRead?.(category);
		const { message } = await (initial ||
			frappe.call({
				method: "deeplinkerp_branding.services.inventory_page_defaults.get_defaults",
				args: { category, include_page: page.units ? 0 : 1 },
			}));
		if (!message?.units) throw new Error(__("库存明细读取失败。"));
		const keep = Boolean(
			page.company && message.units[page.unit]?.warehouses[page.warehouse] === page.company
		);
		if (page.units && !keep) {
			page.resetSelection();
			page.savedLocation = "";
			page.start = 0;
			await resetWarehouseFilters(page);
		}
		page.units = message.units;
		if (!keep) {
			page.unit = message.business_unit;
			page.warehouse = message.warehouse;
			page.company = page.units[page.unit]?.warehouses[page.warehouse] || "";
			if (page.company !== message.company) throw new Error(__("库存明细读取失败。"));
		}
		await setOptions(
			page.fields.business_unit,
			Object.entries(page.units).map(([value, row]) => ({ value, label: row.label })),
			page.unit
		);
		await applyWarehouse(page);
		if (!keep && page.fields.only_frequent)
			await page.fields.only_frequent.set_value(Number(message.only_frequent));
		return message.initial_page;
	}

	function applyWarehouse(page) {
		const options = Object.keys(page.units[page.unit]?.warehouses || {}).map((value) => ({
			value,
			label: value,
		}));
		return setOptions(page.fields.warehouse, options, page.warehouse);
	}

	function missingUnit(page) {
		return Object.keys(page.units || {}).length
			? __("请选择业务单元。")
			: __("本分类暂无可用仓库。");
	}

	function matchesInitialPage(initial, args) {
		if (
			!initial?.payload ||
			args.start ||
			args.progress_selections ||
			initial.payload.page_length !== args.page_length ||
			initial.payload.start !== 0
		)
			return false;
		const keys = Object.keys(args.filters);
		return (
			keys.length === Object.keys(initial.filters).length &&
			keys.every((key) => initial.filters[key] === args.filters[key])
		);
	}

	function setInventoryProductOptions(field, options) {
		if (field.awesomplete) {
			field.awesomplete.item = (item) => {
				const li = document.createElement("li");
				li.setAttribute("aria-selected", "false");
				const strong = document.createElement("strong");
				strong.textContent = item.label || item.value;
				li.append(strong);
				return li;
			};
		}
		field.set_data(options);
	}

	function restrictInventoryChoice(field) {
		field.doc ||= {};
		field.validate = (value) =>
			!value || field.get_data().some((entry) => entry.value === value)
				? value
				: field.get_model_value() || "";
	}

	function bindInventoryChoiceSearch(page, field) {
		if (!field.$input?.on) return;
		let request = 0;
		let timer;
		field.$input.on("focus input", () => {
			const id = ++request;
			clearTimeout(timer);
			const scope = page.choiceScope();
			if (!scope.company || page.companyChangePending) return;
			const input = field.$input.val();
			const current = field.get_model_value();
			const kept = field.get_data().filter((entry) => entry.value === current);
			setInventoryProductOptions(field, kept);
			timer = setTimeout(async () => {
				try {
					const options = await page.searchChoices(
						field.df.fieldname,
						scope,
						input === field.format_for_input(current) ? "" : input
					);
					if (
						request !== id ||
						!field.$input.is(":focus") ||
						field.$input.val() !== input ||
						JSON.stringify(scope) !== JSON.stringify(page.choiceScope())
					)
						return;
					setInventoryProductOptions(field, [
						...options,
						...kept.filter(
							(entry) => !options.some((option) => option.value === entry.value)
						),
					]);
				} catch {
					// Frappe reports the request error. Do not substitute out-of-scope choices.
				}
			}, 240);
		});
	}

	function escapeHtml(value) {
		return String(value ?? "").replace(
			/[&<>"']/g,
			(character) =>
				({
					"&": "&amp;",
					"<": "&lt;",
					">": "&gt;",
					'"': "&quot;",
					"'": "&#39;",
				}[character])
		);
	}

	function isCountUom(stockUom) {
		const normalized = String(stockUom || "")
			.trim()
			.toLowerCase();
		return COUNT_UOM_TOKENS.some((token) => normalized.includes(token));
	}

	function formatQuantity(value, stockUom) {
		if (value === null || value === undefined || value === "") return "—";
		const number = Number(value || 0);
		const integerCount = isCountUom(stockUom) && Math.abs(number - Math.round(number)) <= 1e-9;
		const precision = integerCount ? 0 : 2;
		if (typeof globalThis.frappe?.format === "function") {
			return escapeHtml(
				frappe.format(
					number,
					{ fieldtype: "Float", precision },
					{
						only_value: true,
						always_show_decimals: !integerCount,
					}
				)
			);
		}
		return number.toLocaleString(undefined, {
			minimumFractionDigits: integerCount ? 0 : 2,
			maximumFractionDigits: integerCount ? 0 : 2,
		});
	}

	function normalizePageLength(value) {
		const parsed = Number(value);
		if (!Number.isInteger(parsed) || parsed < MIN_PAGE_LENGTH || parsed > MAX_PAGE_LENGTH) {
			throw new Error(
				__("每页行数必须是 {0} 到 {1} 的整数。", [MIN_PAGE_LENGTH, MAX_PAGE_LENGTH])
			);
		}
		return parsed;
	}

	function rowspanAttribute(size) {
		return size > 1 ? ` rowspan="${Number(size)}"` : "";
	}

	function selectionKey(group) {
		return encodeURIComponent(
			JSON.stringify([String(group.item_code || ""), String(group.warehouse || "")])
		);
	}

	const reversalBlocked = (value) =>
		Boolean(value && (value.stage !== "completed" || value.refresh_failed));
	function reversalHTML(value) {
		if (!value) return "";
		const labels = {
			waiting_inventory: "待库存重算",
			recalculating: "重算中",
			verifying: "校验中",
			completed: "冲销完成",
			failed: "失败待处理",
		};
		return `<span class="text-warning" role="status">${escapeHtml(
			__(labels[value.stage] || "冲销进度待核对")
		)}</span>`;
	}

	function selectableInventoryGroup(group, operationCompany = "") {
		return (
			!group.location_pending &&
			Boolean(String(group.warehouse || "").trim()) &&
			(!operationCompany || group.company === operationCompany)
		);
	}

	function selectionInput(group, selectedKeys, operationCompany = "") {
		const key = selectionKey(group);
		const selectable = selectableInventoryGroup(group, operationCompany);
		const checked = selectable && selectedKeys?.has(key) ? " checked" : "";
		const reason = group.warehouse
			? __("该仓库不属于操作公司，请切换操作公司后办理物料移动。")
			: __("无仓库占位行不可移动");
		const disabled = selectable ? "" : ` disabled title="${escapeHtml(reason)}"`;
		return `<input type="checkbox" data-selection-key="${escapeHtml(key)}"
			aria-label="${escapeHtml(__("选择 {0}", [group.item_code]))}"${checked}${disabled}>`;
	}

	function selectionCell(group, size, selectedKeys, operationCompany = "") {
		return `<td class="id-select"${rowspanAttribute(size)}>${selectionInput(
			group,
			selectedKeys,
			operationCompany
		)}</td>`;
	}

	function updateCurrentPageSelection(groups, selected, checked, operationCompany = "") {
		const next = new Map(selected || []);
		(groups || [])
			.filter((group) => selectableInventoryGroup(group, operationCompany))
			.forEach((group) => {
				const key = selectionKey(group);
				if (checked) {
					next.set(key, {
						item_code: group.item_code,
						...(group.item_name ? { item_name: group.item_name } : {}),
						source_warehouse: group.warehouse,
						...(group.reversal ? { reversal: group.reversal } : {}),
					});
				} else {
					next.delete(key);
				}
			});
		return next;
	}

	function bomUsageCell(group, rowspan) {
		const status = group.bom_usage_status;
		if (status === "") return `<td${rowspan}></td>`;
		if (!Object.hasOwn(BOM_USAGE_LABELS, status)) return `<td${rowspan}>—</td>`;
		const statusClass = status === "used" ? "is-balanced" : "is-difference";
		return `<td${rowspan}><span class="id-status ${statusClass}">${escapeHtml(
			__(BOM_USAGE_LABELS[status])
		)}</span></td>`;
	}

	function renderMaterialRows(groups, selectedKeys = new Set()) {
		if (!Array.isArray(groups) || !groups.length) {
			return `<tr class="id-empty"><td colspan="13">${escapeHtml(
				__("没有符合条件的库存库位记录。")
			)}</td></tr>`;
		}
		return groups
			.map((group) => {
				const locations =
					Array.isArray(group.locations) && group.locations.length
						? group.locations
						: [{ original_location: "", location_qty: 0 }];
				const rowspan = rowspanAttribute(locations.length);
				const itemCode = escapeHtml(group.item_code);
				const sharedBefore = [
					selectionCell(group, locations.length, selectedKeys),
					`<td class="id-code"${rowspan}><a href="#" data-item-code="${itemCode}">${itemCode}</a></td>`,
					`<td class="id-name"${rowspan}>${escapeHtml(group.item_name)}</td>`,
					`<td${rowspan}>${escapeHtml(group.warehouse || "—")} ${reversalHTML(
						group.reversal
					)}</td>`,
				].join("");
				const sharedAfter = [
					`<td class="id-quantity id-total"${rowspan}>${formatQuantity(
						group.total_qty,
						group.stock_uom
					)}</td>`,
					bomUsageCell(group, rowspan),
					`<td${rowspan}>${escapeHtml(group.stock_uom)}</td>`,
					`<td${rowspan}>${escapeHtml(group.item_group)}</td>`,
					`<td${rowspan}>${escapeHtml(group.dpci)}</td>`,
					`<td${rowspan}>${escapeHtml(group.external_code)}</td>`,
					`<td${rowspan}>${escapeHtml(group.original_identifier_alias)}</td>`,
				].join("");
				return locations
					.map((location, index) => {
						const before = index === 0 ? sharedBefore : "";
						const after = index === 0 ? sharedAfter : "";
						return (
							`<tr>${before}<td>${escapeHtml(location.original_location)}</td>` +
							`<td class="id-quantity">${formatQuantity(
								location.location_qty,
								group.stock_uom
							)}</td>${after}</tr>`
						);
					})
					.join("");
			})
			.join("");
	}

	function renderCategorizedRows(
		groups,
		selectedKeys = new Set(),
		category = "material",
		scope = {}
	) {
		const showColor = COLOR_CATEGORIES.has(category);
		if (!Array.isArray(groups) || !groups.length) {
			return `<tr class="id-empty"><td colspan="${showColor ? 10 : 9}">${escapeHtml(
				__("没有符合条件的库存记录。")
			)}</td></tr>`;
		}
		return groups
			.map((group) => {
				const itemCode = escapeHtml(group.item_code);
				const quantityClass = Number(group.actual_qty || 0) < 0 ? " id-negative" : "";
				const itemGroupCell = `<td>${escapeHtml(
					group.display_item_group || group.item_group
				)}</td>`;
				const cells = [
					selectionCell(
						group,
						1,
						selectedKeys,
						scope.allCompanies ? scope.operationCompany : ""
					),
					`<td class="id-code"><a href="#" data-item-code="${itemCode}">${itemCode}</a></td>`,
					`<td class="id-name">${escapeHtml(group.item_name)}</td>`,
					...(showColor
						? [`<td>${escapeHtml(group.color || "—")}</td>`, itemGroupCell]
						: []),
					`<td>${escapeHtml(
						group.display_warehouse || group.warehouse || "—"
					)} ${reversalHTML(group.reversal)}</td>`,
					`<td>${escapeHtml(group.warehouse_location || "—")}</td>`,
					`<td class="id-quantity${quantityClass}">${formatQuantity(
						group.actual_qty,
						group.stock_uom
					)}</td>`,
					bomUsageCell(group, ""),
					`<td>${escapeHtml(group.stock_uom)}</td>`,
					...(!showColor ? [itemGroupCell] : []),
				].join("");
				return `<tr>${cells}</tr>`;
			})
			.join("");
	}

	function renderFlatStockRows(groups, selectedKeys, category, scope) {
		if (!groups.length)
			return `<tr class="id-empty"><td colspan="7">${escapeHtml(
				__("没有符合条件的库存记录。")
			)}</td></tr>`;
		return groups
			.map((group) => {
				const code = escapeHtml(group.item_code);
				const product = group.display_item_group || group.item_group;
				const model = group.item_name;
				const color = COLOR_CATEGORIES.has(category) ? group.color : "";
				const compact = [product, model, color]
					.filter(Boolean)
					.map(escapeHtml)
					.join(" · ");
				const warehouse = group.display_warehouse || group.warehouse || "—";
				const location = group.warehouse_location || "—";
				const editable = group.can_edit_location && !reversalBlocked(group.reversal);
				const locationContent = editable
					? `<button type="button" class="id-location-edit" data-edit-location="${escapeHtml(
							selectionKey(group)
					  )}"
					aria-label="${escapeHtml(
						__("编辑 {0} 的库位", [group.item_code]) + (location ? ` ${location}` : "")
					)}"
					title="${escapeHtml(__("编辑库位"))}">${escapeHtml(location)}</button>`
					: escapeHtml(location);
				const selection = scope.showSelection
					? selectionInput(
							group,
							selectedKeys,
							scope.allCompanies ? scope.operationCompany : ""
					  )
					: "";
				return `<tr>
				<td class="id-code"><div class="id-stock-code">${selection}<a href="#" data-item-code="${code}">${code}</a></div>
					${
						group.mes_output_code
							? `<small class="text-muted d-block">MES: ${escapeHtml(
									group.mes_output_code
							  )}</small>`
							: ""
					}
					<span class="id-stock-compact">${compact}</span></td>
				<td class="id-stock-field">${escapeHtml(product)}</td><td class="id-stock-field">${escapeHtml(
					model
				)}</td>
				<td class="id-stock-field">${escapeHtml(color)}</td>
				<td class="id-warehouse">${escapeHtml(warehouse)}</td>
				<td${editable ? ' class="id-location-cell"' : ""}>${locationContent}</td>
				<td class="id-quantity${group.actual_qty < 0 ? " id-negative" : ""}">${formatQuantity(
					group.actual_qty,
					group.stock_uom
				)}</td>
			</tr>`;
			})
			.join("");
	}

	function downloadBase64File(result) {
		const bytes = atob(result.content_base64 || "");
		const data = new Uint8Array(bytes.length);
		for (let index = 0; index < bytes.length; index += 1)
			data[index] = bytes.charCodeAt(index);
		const url = URL.createObjectURL(new Blob([data], { type: result.mime_type }));
		const anchor = document.createElement("a");
		anchor.href = url;
		anchor.download = result.file_name || "inventory-detail.xlsx";
		document.body.appendChild(anchor);
		anchor.click();
		anchor.remove();
		URL.revokeObjectURL(url);
	}

	function materialTable() {
		return `<table class="id-material-table" aria-label="${escapeHtml(__("物料库存明细表"))}">
      <colgroup>
        <col class="id-col-select"><col class="id-col-code"><col class="id-col-name"><col class="id-col-warehouse">
        <col class="id-col-location"><col class="id-col-quantity"><col class="id-col-quantity">
        <col class="id-col-bom-status"><col class="id-col-uom"><col class="id-col-group"><col class="id-col-code-extra">
        <col class="id-col-code-extra"><col class="id-col-alias">
      </colgroup>
      <thead><tr>
        <th class="id-select"><input type="checkbox" data-select-current-page aria-label="${escapeHtml(
			__("全选当前页")
		)}"></th>
        <th>${escapeHtml(__("正式物料编码"))}</th><th>${escapeHtml(
			__("物料名称（双语）")
		)}</th><th>${escapeHtml(__("仓库"))}</th><th>${escapeHtml(__("原始库位"))}</th>
        <th>${escapeHtml(__("库位数量"))}</th><th>${escapeHtml(__("总库存"))}</th><th>${escapeHtml(
			__("BOM 用料状态")
		)}</th><th>${escapeHtml(__("库存单位"))}</th><th>${escapeHtml(__("物料组"))}</th>
        <th>DPCI</th><th>${escapeHtml(__("外部编码"))}</th><th>${escapeHtml(
			__("原始标识/别名")
		)}</th>
      </tr></thead><tbody></tbody>
    </table>`;
	}

	function categorizedTable(title, category) {
		const showColor = COLOR_CATEGORIES.has(category);
		return `<table class="id-categorized-table${
			showColor ? " has-color" : ""
		}" aria-label="${escapeHtml(__("{0}表", [title]))}">
      <colgroup>
        <col class="id-col-select"><col class="id-col-code"><col class="id-col-name">${
			showColor ? '<col class="id-col-color"><col class="id-col-group">' : ""
		}<col class="id-col-warehouse">
        <col class="id-col-erp-location">
        <col class="id-col-quantity"><col class="id-col-bom-status">
        <col class="id-col-uom">${!showColor ? '<col class="id-col-group">' : ""}
      </colgroup>
      <thead><tr>
        <th class="id-select"><input type="checkbox" data-select-current-page aria-label="${escapeHtml(
			__("全选当前页")
		)}"></th>
        <th>${escapeHtml(__("正式物料编码"))}</th><th>${escapeHtml(__("物料名称（双语）"))}</th>${
			showColor
				? `<th>${escapeHtml(__("颜色"))}</th><th>${escapeHtml(__("物料组"))}</th>`
				: ""
		}<th>${escapeHtml(__("仓库"))}</th><th>${escapeHtml(__("库位"))}</th>
        <th>${escapeHtml(__("实时库存"))}</th><th>${escapeHtml(__("BOM 用料状态"))}</th>
        <th>${escapeHtml(__("库存单位"))}</th>${
			!showColor ? `<th>${escapeHtml(__("物料组"))}</th>` : ""
		}
      </tr></thead><tbody></tbody>
    </table>`;
	}

	function flatStockTable(title, showSelection) {
		const checkbox = showSelection
			? `<input type="checkbox" data-select-current-page aria-label="${escapeHtml(
					__("全选当前页")
			  )}">`
			: "";
		return `<table class="id-flat-stock" aria-label="${escapeHtml(__("{0}表", [title]))}">
			<colgroup><col class="id-stock-sku"><col class="id-stock-field id-stock-product">
				<col class="id-stock-field id-stock-model"><col class="id-stock-field id-stock-color">
				<col class="id-stock-warehouse"><col class="id-stock-location"><col class="id-stock-quantity"></colgroup>
			<thead><tr><th scope="col"><div class="id-stock-code">${checkbox}SKU</div></th>
				<th scope="col" class="id-stock-field">${escapeHtml(__("产品"))}</th>
				<th scope="col" class="id-stock-field">${escapeHtml(__("型号"))}</th>
				<th scope="col" class="id-stock-field">${escapeHtml(__("颜色"))}</th>
				<th scope="col">${escapeHtml(__("仓库"))}</th>
				<th scope="col">${escapeHtml(__("库位"))}</th>
				<th scope="col" class="id-quantity">${escapeHtml(__("数量"))}</th>
			</tr></thead><tbody></tbody></table>`;
	}

	class InventoryDetailPage {
		constructor(wrapper, config) {
			this.wrapper = wrapper;
			this.config = { ...config, title: __(config.title) };
			this.isMaterial = false; // All four Desk pages display live Bin stock.
			this.allCompanies = !config.quickLookup;
			this.start = 0;
			this.pageLength = DEFAULT_PAGE_LENGTH;
			this.requestId = 0;
			this.selected = new Map();
			this.currentGroups = [];
			this.canCreateStockEntry = false;
			this.canCreateReceipt = false;
			this.canExportInventory = false;
			this.page = frappe.ui.make_app_page({
				parent: wrapper,
				title: this.config.title,
				single_column: true,
			});
			this.makeFilters();
			this.renderShell();
			this.bindEvents();
			this.initializeDefaultCompany();
		}

		async initializeDefaultCompany() {
			if (!this.fields.business_unit) {
				this.company = (
					await frappe.call({
						method: "deeplinkerp_branding.services.inventory_page_defaults.get_defaults",
						args: { category: this.config.category },
					})
				).message.company;
				await this.fields.company.set_value(this.company);
				if (this.company) await this.refresh();
				return;
			}
			if (this.suppressFilterChanges || this.companyChangePending) return;
			this.suppressFilterChanges = true;
			if (this.units) {
				this.currentGroups = [];
				this.lastPayload = null;
				this.effectiveCompany = "";
				this.canExportInventory = this.canCreateStockEntry = this.canCreateReceipt = false;
				this.$exportButton?.prop?.("disabled", true);
				this.renderRows();
			}
			const unlock = this.lockDefaultControls();
			try {
				const initial = await loadUnits(this);
				this.suppressFilterChanges = false;
				unlock();
				if (this.reversalActive === false) return;
				if (this.company) await this.refresh(false, initial);
				else this.$root.find(".id-summary").text(missingUnit(this));
			} catch (error) {
				this.$root.find(".id-summary").text(error.message || __("库存明细读取失败。"));
			} finally {
				this.suppressFilterChanges = false;
				unlock();
			}
		}

		lockDefaultControls() {
			const fields = [
				this.fields.business_unit,
				this.fields.warehouse,
				this.fields.only_frequent,
			].filter(Boolean);
			const lock = (busy) =>
				fields.forEach((field) => {
					field.$wrapper?.prop?.("inert", busy);
					field.$input?.prop?.("disabled", busy);
				});
			lock(true);
			let released = false;
			return () => {
				if (released) return;
				released = true;
				lock(false);
				if (this.fields.business_unit) {
					this.fields.business_unit.$input?.prop?.(
						"disabled",
						!Object.keys(this.units || {}).length
					);
					this.fields.warehouse.$input?.prop?.("disabled", !this.unit);
				}
			};
		}

		makeFilters() {
			const resetAndRefresh = () => {
				if (!this.suppressFilterChanges) this.refresh(true);
			};
			const bar = this.page.page_form?.addClass("id-inventory-filters");
			const main = bar && $('<div class="id-filter-main">').appendTo(bar);
			const actions = bar && $('<div class="id-filter-actions">').appendTo(bar);
			const advanced = bar && $("<details class='id-filter-more'>").appendTo(bar);
			if (advanced) $("<summary>").text(__("更多筛选")).appendTo(advanced);
			const more = advanced && $('<div class="id-filter-extra">').appendTo(advanced);
			const add = (df, parent) => {
				const control = this.page.add_field(df, parent);
				if (bar && df.fieldtype !== "Check") {
					control.$input.attr("aria-label", df.label);
					if (df.fieldtype === "Select") {
						control.$wrapper
							.children("select, .select-icon, .placeholder")
							.wrapAll('<div class="position-relative"></div>');
						control.toggle_placeholder();
					}
					$('<span class="id-filter-label" aria-hidden="true">')
						.text(df.label)
						.prependTo(control.$wrapper);
				}
				this.fields[df.fieldname] = control;
				return control;
			};
			const material = this.config.category === "material";
			const addChoice = (fieldname, label, change, remote) => {
				const field = add(
					{ fieldname, label, fieldtype: "Autocomplete", options: [], change },
					main
				);
				restrictInventoryChoice(field);
				if (remote) bindInventoryChoiceSearch(this, field);
			};
			this.company = "";
			this.fields = {};
			add(
				{ fieldname: "keyword", label: __("搜索库存"), fieldtype: "Data" },
				main
			).$input?.attr?.("placeholder", __("编码/名称/规格"));
			addChoice(
				material ? "product_name" : "item_group",
				__("产品"),
				() => this.changeProduct(),
				material
			);
			addChoice("model", __("型号"), resetAndRefresh, true);
			if (COLOR_CATEGORIES.has(this.config.category) && !this.allCompanies) {
				const options =
					this.config.category === "semi_finished"
						? [
								{ value: "", label: __("注塑件 · 黑 TPU / 白 PC") },
								{ value: "paint", label: __("喷油 PC") },
								{ value: "components", label: __("ABS 及配件") },
						  ]
						: [{ value: "", label: __("组装成品") }];
				options.push({ value: "review", label: __("待核编码") });
				add(
					{
						fieldname: "stock_stage",
						label: __("库存分类"),
						fieldtype: "Select",
						options,
						change: () => this.changeProduct(),
					},
					main
				).$wrapper?.hide?.();
			}
			if (this.config.quickLookup) {
				add(
					{
						fieldname: "business_unit",
						label: __("业务单元"),
						fieldtype: "Select",
						options: [],
						change: () => this.changeCompany(),
					},
					main
				);
				add(
					{
						fieldname: "warehouse",
						label: __("仓库"),
						fieldtype: "Select",
						options: [],
						change: () => this.changeCompany(),
					},
					main
				);
			} else {
				add(
					{
						fieldname: "company",
						label: __("操作公司"),
						fieldtype: "Link",
						options: "Company",
						description: __("库存显示所有可访问公司，物料移动按操作公司办理。"),
						change: () => this.changeCompany(),
					},
					main
				);
				add(
					{
						fieldname: "warehouse",
						label: __("仓库"),
						fieldtype: "Link",
						options: "Warehouse",
						get_query: () => ({
							filters: this.allCompanies ? {} : { company: this.company },
						}),
						change: resetAndRefresh,
					},
					main
				);
			}
			if (this.isMaterial) {
				add(
					{
						fieldname: "original_location",
						label: __("原始库位"),
						fieldtype: "Data",
					},
					more
				);
			} else {
				add(
					{ fieldname: "warehouse_location", label: __("库位"), fieldtype: "Data" },
					main
				);
			}
			add(
				{
					fieldname: "item_name",
					label: __("物料名称"),
					fieldtype: "Data",
				},
				more
			);
			add(
				{
					fieldname: "specifications",
					label: __("规格/颜色"),
					fieldtype: "Data",
				},
				more
			);
			if (material) {
				add(
					{
						fieldname: "only_frequent",
						label: __("只看常用物料"),
						fieldtype: "Check",
						default: 0,
						change: resetAndRefresh,
					},
					actions
				);
				restrictInventoryChoice(
					add(
						{
							fieldname: "item_group",
							label: __("物料组"),
							fieldtype: "Autocomplete",
							options: [],
							change: resetAndRefresh,
						},
						more
					)
				);
			}
			if (!this.isMaterial) {
				add(
					{
						fieldname: "only_with_stock",
						label: __("只看有库存"),
						fieldtype: "Check",
						default: 0,
						change: resetAndRefresh,
					},
					actions
				);
			}
			add(
				{
					fieldname: "bom_usage_status",
					label: __("BOM 用料状态"),
					fieldtype: "Select",
					options: [
						{ value: "", label: __("全部") },
						{ value: "used", label: __("已用于 BOM") },
						{ value: "unused", label: __("未用于 BOM") },
					],
					change: resetAndRefresh,
				},
				more
			);
			add({
				fieldname: "page_length",
				label: __("每页行数"),
				fieldtype: "Int",
				default: DEFAULT_PAGE_LENGTH,
				description: `${MIN_PAGE_LENGTH}–${MAX_PAGE_LENGTH}`,
				change: () => {
					try {
						this.pageLength = normalizePageLength(this.fields.page_length.get_value());
						resetAndRefresh();
					} catch (error) {
						frappe.msgprint(error.message);
					}
				},
			});
			this.page.set_primary_action(__("筛选"), () => this.refresh(true), "filter");
			this.page.add_inner_button(__("清除筛选"), () => this.clearFilters());
			this.$exportButton = this.page.add_inner_button(__("导出 Excel"), () =>
				this.exportExcel()
			);
			this.$exportButton?.prop?.("disabled", true);
		}

		choiceScope(productMembership = false) {
			const filters = this.filters();
			const optional = this.config.category === "material" ? ["item_group"] : [];
			if (!this.fields.business_unit) optional.push("warehouse");
			// Complementary stock filters can narrow the results, not the product/model relation.
			return Object.fromEntries(
				CHOICE_SCOPE.filter(
					(key) => key in filters && !(productMembership && optional.includes(key))
				).map((key) => [key, filters[key]])
			);
		}

		async searchChoices(field, filters, txt, value = "") {
			const { message } = await frappe.call({
				method: "deeplinkerp_branding.services.inventory_detail_service.search_inventory_filter_options",
				type: "GET",
				args: { category: this.config.category, field, filters, txt, value },
			});
			return message;
		}

		async changeProduct() {
			if (this.suppressFilterChanges || this.companyChangePending) return;
			++this.requestId;
			const field = this.fields.model;
			const model = field.get_model_value?.();
			const scope = this.choiceScope(true);
			setInventoryProductOptions(
				field,
				field.get_data().filter((entry) => entry.value === model)
			);
			this.modelCheck = model ? this.searchChoices("model", scope, "", model) : null;
			const pending = this.modelCheck;
			if (pending) {
				try {
					const matches = await pending;
					if (this.modelCheck !== pending) return;
					if (
						!matches.length &&
						field.get_model_value() === model &&
						JSON.stringify(this.choiceScope(true)) === JSON.stringify(scope)
					) {
						field.doc.model = "";
						field.set_input("");
					}
				} catch {
					// An unavailable search is not proof that the model does not belong to the product.
				} finally {
					if (this.modelCheck === pending) this.modelCheck = null;
				}
			}
			return this.refresh(true);
		}

		async changeCompany() {
			if (this.suppressFilterChanges || this.companyChangePending) return;
			const unit = this.fields.business_unit;
			const code = unit?.get_value();
			const warehouses = this.units?.[code]?.warehouses;
			const warehouse =
				code !== this.unit
					? Object.keys(warehouses || {})[0]
					: this.fields.warehouse?.get_value();
			const nextCompany = unit
				? warehouses?.[warehouse]
				: this.fields.company.get_value() || "";
			const previousCompany = this.company || "";
			if (
				nextCompany === previousCompany &&
				(!unit || (code === this.unit && warehouse === this.warehouse))
			)
				return;
			this.companyTouched = true;
			if (!nextCompany) {
				if (unit) {
					await unit.set_model_value(this.unit);
					await this.fields.warehouse.set_model_value(this.warehouse);
					return;
				}
				await this.fields.company.set_value(previousCompany);
				frappe.msgprint(
					this.fields.business_unit
						? missingUnit(this)
						: __("请先选择公司或设置默认公司。")
				);
				return;
			}
			const interruptedRefresh = Boolean(this.loading);
			let changedCompany = false;
			this.companyChangePending = true;
			const unlock = unit ? this.lockDefaultControls() : () => {};
			++this.requestId; // Invalidate responses from the company being left.
			this.suppressFilterChanges = true;
			const restore = () =>
				unit
					? Promise.all([
							unit.set_model_value(this.unit),
							this.fields.warehouse.set_model_value(this.warehouse),
					  ])
					: this.fields.company.set_value(this.company || "");
			const restored = restore();
			this.updateSelectionUi();
			const decision = this.selected.size
				? new Promise((resolve) => {
						const confirmation = frappe.confirm(
							unit
								? __("切换业务单元或仓库将清空已选物料，是否继续？")
								: __("切换公司将清空已选物料，是否继续？"),
							() => resolve(true),
							() => resolve(false)
						);
						confirmation?.$wrapper?.on("hidden.bs.modal", () => {
							// Resolve dismissal after the primary/secondary action callbacks.
							queueMicrotask(() => resolve(false));
						});
				  })
				: Promise.resolve(true);
			try {
				await restored;
				if (await decision) {
					changedCompany = true;
					this.modelCheck = null;
					this.resetSelection();
					this.company = nextCompany;
					this.selectionCompany = nextCompany;
					this.effectiveCompany = "";
					if (this.config?.quickLookup) {
						this.lastPayload = null;
						this.savedLocation = "";
						this.currentGroups = [];
						this.renderRows();
					}
					this.canCreateStockEntry = false;
					this.canCreateReceipt = false;
					this.canExportInventory = false;
					this.$exportButton?.prop?.("disabled", true);
					if (unit) {
						this.unit = code;
						this.warehouse = warehouse;
						await applyWarehouse(this);
						if (this.fields.only_frequent) {
							await this.fields.only_frequent.set_value(
								Number(usesQuickLookup(this) && !warehouse.includes("IML"))
							);
						}
					}
					if (!this.allCompanies) {
						if (!unit) await this.fields.warehouse?.set_value("");
						await resetWarehouseFilters(this);
					}
				}
			} catch (error) {
				this.$root.find(".id-summary").text(error.message || __("库存明细读取失败。"));
			} finally {
				// A second edit while confirming must not switch the scope again.
				await restore();
				this.companyChangePending = false;
				this.suppressFilterChanges = false;
				this.loading = false;
				unlock();
				this.$root?.removeClass("is-loading");
				this.updateSelectionUi();
			}
			if (changedCompany || interruptedRefresh) return this.refresh(changedCompany);
		}

		renderShell() {
			const canCreateItem = Boolean(globalThis.frappe?.model?.can_create?.("Item"));
			const canCreateStockEntry = Boolean(
				globalThis.frappe?.model?.can_create?.("Stock Entry")
			);
			const flat = FLAT_CATEGORIES.has(this.config.category);
			this.$root = $(
				`<section class="inventory-detail" aria-label="${escapeHtml(this.config.title)}">
          <div class="id-actions">
			<div class="id-quick-actions">
			  ${
					this.config.quickLookup && this.config.category === "material"
						? `<button type="button" hidden class="btn btn-default btn-sm" data-inventory-action="bom-lookup">${escapeHtml(
								__("按产品查用料")
						  )}</button>`
						: ""
				}
			  ${
					flat
						? `<button type="button" hidden class="btn btn-default btn-sm" data-inventory-action="view-location">${escapeHtml(
								__("查看库位库存")
						  )}</button>`
						: ""
				}
			  ${
					canCreateItem
						? `<button type="button" class="btn btn-default btn-sm" data-inventory-action="new-item">${escapeHtml(
								__("新建物料")
						  )}</button>`
						: ""
				}
			  ${
					canCreateStockEntry
						? `<button type="button" class="btn btn-default btn-sm" data-inventory-action="receipt" disabled aria-disabled="true">${escapeHtml(
								__("库存入库")
						  )}</button>`
						: ""
				}
			</div>
			<div class="id-selection-actions">
			  <button type="button" class="btn btn-default btn-sm" data-inventory-action="selected">${escapeHtml(
					__("已选物料 ({0})", [0])
				)}</button>
			  <button type="button" class="btn btn-default btn-sm" data-inventory-action="movement" disabled aria-disabled="true">${escapeHtml(
					__("物料移动 ({0})", [0])
				)}</button>
			</div>
          </div>
          <div class="id-summary" role="status">${escapeHtml(__("正在读取库存…"))}</div>
          <div class="id-table-wrap">${
				flat
					? flatStockTable(this.config.title, canCreateStockEntry)
					: this.isMaterial
					? materialTable()
					: categorizedTable(this.config.title, this.config.category)
			}</div>
          <div class="id-pager">
            <button type="button" class="btn btn-default btn-sm" data-page-action="previous">${escapeHtml(
				__("上一页")
			)}</button>
            <span class="id-page-label">${escapeHtml(__("第 {0} 页", [1]))}</span>
            <button type="button" class="btn btn-default btn-sm" data-page-action="next">${escapeHtml(
				__("下一页")
			)}</button>
          </div>
        </section>`
			);
			$(this.page.body).children(":not(.page-form)").remove();
			$(this.page.body).append(this.$root);
			this.fields.page_length?.$wrapper?.prependTo(this.$root.find(".id-pager"));
			this.$movementButton = this.$root.find('[data-inventory-action="movement"]');
			this.$selectedButton = this.$root.find('[data-inventory-action="selected"]');
			this.$stockReceiptButton = this.$root.find('[data-inventory-action="receipt"]');
			this.updateMovementButton();
		}

		bindEvents() {
			if (this.config?.quickLookup) {
				this.$root.on("click", "[data-edit-location]", (event) => {
					this.openLocationEditor($(event.currentTarget).attr("data-edit-location"));
				});
				this.$root.on("click", '[data-inventory-action="view-location"]', () =>
					this.filterSavedLocation()
				);
				this.$root.on("click", '[data-inventory-action="bom-lookup"]', () => {
					if (this.lastPayload?.can_lookup_bom && !this.loading)
						globalThis.InventoryBomLookup.open(this.effectiveCompany);
				});
			}
			this.$root.on(
				"click",
				'[data-inventory-action="new-item"]',
				openInventoryItemQuickEntry
			);
			this.$root.on("click", '[data-inventory-action="receipt"]', () => {
				if (!this.canOpenStockReceipt()) return;
				frappe.new_doc("Stock Entry", {
					company: this.effectiveCompany,
					stock_entry_type: "Material Receipt",
					purpose: "Material Receipt",
				});
			});
			this.$root.on("click", '[data-inventory-action="selected"]', () =>
				this.openSelectionDialog()
			);
			this.$root.on("click", '[data-inventory-action="movement"]', () =>
				this.openMovementDialog()
			);
			this.$root.on("click", "[data-item-code]", (event) => {
				event.preventDefault();
				frappe.set_route("Form", "Item", $(event.currentTarget).attr("data-item-code"));
			});
			this.$root.on("change", "[data-selection-key]", (event) => {
				if (this.loading || this.companyChangePending || !this.effectiveCompany) return;
				const key = $(event.currentTarget).attr("data-selection-key");
				const group = this.currentGroups.find((row) => selectionKey(row) === key);
				if (
					!group ||
					!selectableInventoryGroup(
						group,
						this.allCompanies ? this.effectiveCompany : ""
					)
				)
					return;
				if (event.currentTarget.checked) {
					this.selected.set(key, {
						item_code: group.item_code,
						item_name: group.item_name || "",
						source_warehouse: group.warehouse,
						...(group.reversal ? { reversal: group.reversal } : {}),
					});
				} else {
					this.selected.delete(key);
				}
				this.updateSelectionUi();
			});
			this.$root.on("change", "[data-select-current-page]", (event) => {
				if (this.loading || this.companyChangePending || !this.effectiveCompany) return;
				this.selected = updateCurrentPageSelection(
					this.currentGroups,
					this.selected,
					event.currentTarget.checked,
					this.allCompanies ? this.effectiveCompany : ""
				);
				this.renderRows();
			});
			this.$root.on("click", "[data-page-action]", (event) => {
				const action = $(event.currentTarget).attr("data-page-action");
				if (action === "previous" && this.start > 0) {
					this.start = Math.max(0, this.start - this.pageLength);
					this.refresh();
				}
				if (action === "next" && this.lastPayload?.has_next) {
					this.start += this.pageLength;
					this.refresh();
				}
			});
			[
				"keyword",
				"item_name",
				"specifications",
				"original_location",
				"warehouse_location",
			].forEach((fieldname) => {
				this.fields[fieldname]?.$input?.on("keydown", (event) => {
					if (event.key === "Enter") this.refresh(true);
				});
			});
		}

		filters() {
			const filters = Object.fromEntries(
				Object.entries(this.fields)
					.filter(([key]) => key !== "page_length")
					.map(([key, field]) => [
						key,
						["product_name", "model", "item_group"].includes(key) &&
						field.get_model_value
							? field.get_model_value()
							: field.get_value(),
					])
					.filter(
						([, value]) =>
							value !== null && value !== undefined && String(value).trim() !== ""
					)
			);
			if (!Number(filters.only_frequent)) delete filters.only_frequent;
			if (this.allCompanies && !filters.only_frequent) filters.all_companies = 1;
			if (this.fields.business_unit) filters.company = scopeCompany(this);
			if (usesQuickLookup(this, filters.company)) {
				filters.quick_lookup = 1;
				filters.bom_usage_scope = "company";
				if (this.hasProductOptions && filters.item_group) {
					filters.product_code = filters.item_group;
					delete filters.item_group;
				}
			}
			if (filters.company !== "YW MOLDES") delete filters.stock_stage;
			if (Number(filters.only_with_stock) && positiveStockFilter(this, filters.company)) {
				filters.positive_qty_only = 1;
			}
			return filters;
		}

		resetSelection() {
			this.selected.clear();
			const $selectionInputs = this.$root?.find(
				"[data-selection-key], [data-select-current-page]"
			);
			if ($selectionInputs?.length) {
				$selectionInputs.prop("checked", false);
				$selectionInputs.prop("indeterminate", false);
			}
			this.updateSelectionUi();
		}

		updateSelectionUi() {
			this.$selectedButton?.text(__("已选物料 ({0})", [this.selected.size]));
			const selectableKeys = this.currentGroups
				.filter((group) =>
					selectableInventoryGroup(group, this.allCompanies ? this.effectiveCompany : "")
				)
				.map(selectionKey);
			const selectedCount = selectableKeys.filter((key) => this.selected.has(key)).length;
			const header = this.$root?.find("[data-select-current-page]");
			if (header?.length) {
				header.prop(
					"disabled",
					Boolean(this.loading || this.companyChangePending) ||
						selectableKeys.length === 0 ||
						!this.effectiveCompany ||
						this.effectiveCompany !== this.company ||
						this.effectiveCompany !== this.selectionCompany ||
						this.effectiveCompany !== scopeCompany(this)
				);
				header.prop(
					"checked",
					selectableKeys.length > 0 && selectedCount === selectableKeys.length
				);
				header.prop(
					"indeterminate",
					selectedCount > 0 && selectedCount < selectableKeys.length
				);
			}
			this.updateMovementButton();
		}

		updateMovementButton() {
			this.updateStockReceiptButton?.();
			if (!this.$movementButton?.length) return;
			const label = __("物料移动 ({0})", [this.selected.size]);
			const pending = [...this.selected.values()].some((row) =>
				reversalBlocked(row.reversal)
			);
			const reason = pending
				? __("采购冲销未完成，物料移动暂缓办理。")
				: this.movementDisabledReason || "";
			const disabled =
				!this.canCreateStockEntry ||
				this.selected.size === 0 ||
				pending ||
				Boolean(this.loading || this.companyChangePending) ||
				Boolean(
					this.fields &&
						(!this.effectiveCompany ||
							this.effectiveCompany !== this.company ||
							this.effectiveCompany !== this.selectionCompany ||
							this.effectiveCompany !== scopeCompany(this))
				);
			this.$movementButton.text(label);
			this.$movementButton.prop("disabled", disabled);
			this.$movementButton.attr("aria-disabled", disabled ? "true" : "false");
			this.$movementButton.attr("title", reason);
		}

		canOpenStockReceipt() {
			return Boolean(
				globalThis.frappe?.model?.can_create?.("Stock Entry") &&
					this.canCreateReceipt &&
					!this.loading &&
					!this.companyChangePending &&
					this.effectiveCompany &&
					this.effectiveCompany === this.company &&
					this.effectiveCompany === scopeCompany(this)
			);
		}

		updateStockReceiptButton() {
			if (!this.$stockReceiptButton?.length) return;
			const disabled = !this.canOpenStockReceipt();
			this.$stockReceiptButton.prop("disabled", disabled);
			this.$stockReceiptButton.attr("aria-disabled", disabled ? "true" : "false");
		}

		renderRows() {
			const keys = new Set(this.selected.keys());
			let html;
			if (FLAT_CATEGORIES.has(this.config.category)) {
				html = renderFlatStockRows(this.currentGroups, keys, this.config.category, {
					allCompanies: this.allCompanies,
					operationCompany: this.effectiveCompany,
					showSelection: this.canCreateStockEntry,
				});
				this.$root
					.find('[data-inventory-action="view-location"]')
					.prop("hidden", !this.savedLocation);
			} else if (this.isMaterial) {
				html = renderMaterialRows(this.currentGroups, keys);
			} else {
				html = renderCategorizedRows(this.currentGroups, keys, this.config.category, {
					allCompanies: this.allCompanies,
					operationCompany: this.effectiveCompany,
				});
			}
			this.$root.find("tbody").html(html);
			this.updateSelectionUi();
			this.updateTableViewport?.();
		}

		openLocationEditor(key) {
			const row = this.currentGroups.find((group) => selectionKey(group) === key);
			const company = this.effectiveCompany;
			const category = this.config.category;
			if (
				!row?.can_edit_location ||
				reversalBlocked(row.reversal) ||
				!company ||
				this.loading ||
				this.companyChangePending
			)
				return;
			const dialog = new frappe.ui.Dialog({
				title: __("编辑库位"),
				fields: [
					{
						fieldname: "sku",
						fieldtype: "Data",
						label: "SKU",
						default: row.item_code,
						read_only: 1,
					},
					{ fieldtype: "Column Break" },
					{
						fieldname: "quantity",
						fieldtype: "Data",
						label: __("数量"),
						default: formatQuantity(row.actual_qty, row.stock_uom),
						read_only: 1,
					},
					{ fieldtype: "Section Break" },
					{
						fieldname: "warehouse",
						fieldtype: "Link",
						options: "Warehouse",
						label: __("库位"),
						reqd: 1,
						default: row.warehouse_location ? row.warehouse : "",
						description: row.actual_qty === 0 ? __("后续入库默认使用所选库位。") : "",
						get_query: () => ({
							query: "deeplinkerp_branding.services.inventory_quick_lookup.warehouse_query",
							filters: { category, company, storage_only: 1 },
						}),
					},
				],
				primary_action_label: __("保存"),
				primary_action: ({ warehouse }) => {
					if (this.effectiveCompany !== company || this.companyChangePending) return;
					return frappe
						.call({
							method: "deeplinkerp_branding.services.inventory_location_edit.save_inventory_location",
							type: "POST",
							btn: dialog.get_primary_btn(),
							freeze: true,
							args: {
								company,
								category,
								item_code: row.item_code,
								source_warehouse: row.warehouse || "",
								target_warehouse: warehouse,
								expected_qty: row.actual_qty,
							},
						})
						.then(({ message }) => {
							if (!message?.warehouse) return;
							dialog.hide();
							if (this.effectiveCompany !== company) return;
							this.selected.delete(key);
							this.savedLocation = message;
							frappe.show_alert({ message: __("库位已保存"), indicator: "green" });
							return this.refresh();
						});
				},
			});
			dialog.show();
		}

		async filterSavedLocation() {
			if (!this.savedLocation || this.loading || this.companyChangePending) return;
			this.suppressFilterChanges = true;
			try {
				await this.fields.warehouse.set_value(this.savedLocation.display_warehouse);
				await this.fields.warehouse_location.set_value(
					this.savedLocation.warehouse_location
				);
			} finally {
				this.suppressFilterChanges = false;
			}
			return this.refresh(true);
		}

		syncReversalLifecycle(active) {
			if (this.reversalActive === active) return;
			const returning = this.reversalActive === false;
			this.reversalActive = active;
			if (active) {
				if (returning && this.fields?.business_unit) this.initializeDefaultCompany();
				this.reversalHandler = (event) => {
					if (
						!this.reversalActive ||
						![...this.currentGroups, ...this.selected.values()].some(
							(row) => row.reversal?.operation_id === event?.operation_id
						)
					)
						return;
					return this.refresh(); // event is a hint; only the fresh ACL response clears a block
				};
				frappe.realtime?.on("purchase_reversal_progress", this.reversalHandler);
				this.scheduleReversalRefresh();
			} else {
				frappe.realtime?.off("purchase_reversal_progress", this.reversalHandler);
				clearTimeout(this.reversalTimer);
				this.reversalTimer = null;
				this.reversalHandler = null;
				this.modelCheck = null;
				++this.requestId; // a departing page cannot apply an old in-flight response
				this.loading = false;
			}
		}

		scheduleReversalRefresh() {
			clearTimeout(this.reversalTimer);
			this.reversalTimer = null;
			if (
				this.reversalActive &&
				[...this.currentGroups, ...this.selected.values()].some((row) =>
					reversalBlocked(row.reversal)
				)
			) {
				this.reversalTimer = setTimeout(() => this.refresh(), 5000);
			}
		}

		async refresh(resetStart = false, initial) {
			if (this.companyChangePending || this.suppressFilterChanges || this.modelCheck) return;
			if ((scopeCompany(this) || "") !== (this.company || "")) {
				return this.changeCompany();
			}
			if (!this.company) {
				this.$root
					.find(".id-summary")
					.text(
						this.fields.business_unit
							? missingUnit(this)
							: __("请先选择公司或设置默认公司。")
					);
				return;
			}
			if (resetStart) this.start = 0;
			try {
				this.pageLength = normalizePageLength(this.fields.page_length.get_value());
			} catch (error) {
				frappe.msgprint(error.message);
				return;
			}
			const requestId = ++this.requestId;
			const requestedCompany = this.company;
			this.fields.stock_stage?.$wrapper?.toggle?.(requestedCompany === "YW MOLDES");
			this.fields.only_frequent?.$wrapper?.toggle(usesQuickLookup(this, requestedCompany));
			this.loading = true;
			this.canCreateStockEntry = false;
			this.canCreateReceipt = false;
			this.canExportInventory = false;
			this.$exportButton?.prop?.("disabled", true);
			this.updateMovementButton();
			this.$root.addClass("is-loading");
			this.$root
				.find("[data-selection-key], [data-select-current-page]")
				.prop("disabled", true);
			this.$root.find(".id-summary").text(__("正在读取库存…"));
			try {
				const method =
					"deeplinkerp_branding.services.inventory_detail_service.get_inventory_detail_page";
				const args = {
					category: this.config.category,
					filters: this.filters(),
					start: this.start,
					page_length: this.pageLength,
				};
				const pending = [...this.selected.values()].filter((row) =>
					reversalBlocked(row.reversal)
				);
				if (pending.length)
					args.progress_selections = JSON.stringify(
						pending.map((row) => ({
							item_code: row.item_code,
							source_warehouse: row.source_warehouse,
						}))
					);
				const payload = matchesInitialPage(initial, args)
					? initial.payload
					: (await frappe.call({ method, args })).message || {};
				if (requestId !== this.requestId) return;
				if (payload.company && payload.company !== requestedCompany) {
					throw new Error(__("公司信息已变化，请重新选择公司后读取库存。"));
				}
				if (
					this.allCompanies &&
					(payload.inventory_scope !== "accessible_companies" ||
						(payload.groups || []).some((group) => group.warehouse && !group.company))
				) {
					throw new Error(__("跨公司库存范围读取失败，请刷新页面后重试。"));
				}
				const bomScope = usesQuickLookup(this, requestedCompany)
					? "company"
					: BOM_USAGE_SCOPE;
				if (
					payload.bom_usage_scope !== bomScope ||
					(payload.groups || []).some(
						(group) => !Object.hasOwn(BOM_USAGE_LABELS, group.bom_usage_status)
					)
				) {
					throw new Error(__("BOM 用料状态读取失败，请刷新页面后重试。"));
				}
				this.lastPayload = payload;
				this.currentGroups = payload.groups || [];
				if (this.config?.quickLookup) {
					this.$root
						.find('[data-inventory-action="bom-lookup"]')
						.prop("hidden", !payload.can_lookup_bom);
				}

				for (const group of this.currentGroups) {
					const selected = this.selected.get(selectionKey(group));
					if (selected) selected.reversal = group.reversal;
				}
				for (const group of payload.selected_reversals || []) {
					const selected = this.selected.get(selectionKey(group));
					if (selected && Object.hasOwn(group, "reversal"))
						selected.reversal = group.reversal;
				}
				this.effectiveCompany = payload.company || "";
				this.selectionCompany = this.effectiveCompany;
				this.canCreateStockEntry =
					Boolean(payload.can_create_stock_entry) &&
					Boolean(this.effectiveCompany) &&
					this.effectiveCompany === requestedCompany;
				this.canCreateReceipt = this.canCreateStockEntry;
				this.canExportInventory =
					Boolean(payload.can_export_inventory) &&
					this.effectiveCompany === requestedCompany;
				this.$exportButton?.prop?.("disabled", !this.canExportInventory);
				this.movementDisabledReason = payload.movement_disabled_reason || "";
				if (
					this.setItemGroupOptions(
						payload.item_group_options || [],
						payload.product_options
					)
				) {
					this.suppressFilterChanges = true;
					try {
						await this.fields.item_group.set_value("");
					} finally {
						this.suppressFilterChanges = false;
					}
					return this.refresh(true);
				}
				this.renderRows();
				if (!this.currentGroups.length && this.fields.only_with_stock?.get_value()) {
					this.$root
						.find(".id-empty td")
						.append(
							`<span class="id-empty-hint">${escapeHtml(
								__("当前只看有库存；取消勾选可查看零库存物料。")
							)}</span>`
						);
				}
				const summary =
					payload.warning ||
					(this.allCompanies
						? __("ERP 实时库存（所有可访问公司） · {0} 个物料仓库组 · 当前 {1} 条", [
								Number(payload.total_count || 0),
								Number(payload.page_count || 0),
						  ])
						: __("ERP 实时库存 · {0} 个物料仓库组 · 当前 {1} 条", [
								Number(payload.total_count || 0),
								Number(payload.page_count || 0),
						  ]));
				this.$root.find(".id-summary").text(summary);
				this.renderPager(payload);
			} catch (error) {
				if (requestId !== this.requestId) return;
				this.canCreateStockEntry = false;
				this.canCreateReceipt = false;
				this.canExportInventory = false;
				this.$exportButton?.prop?.("disabled", true);
				if (
					![...this.currentGroups, ...this.selected.values()].some((row) =>
						reversalBlocked(row.reversal)
					)
				)
					this.currentGroups = [];
				this.renderRows();
				this.$root.find(".id-summary").text(error.message || __("库存明细读取失败。"));
			} finally {
				if (requestId === this.requestId) {
					this.loading = false;
					this.$root.removeClass("is-loading");
					this.updateSelectionUi();
					this.scheduleReversalRefresh();
				}
			}
		}

		renderPager(payload) {
			const page = Math.floor(Number(payload.start || 0) / this.pageLength) + 1;
			const pages = Math.max(
				1,
				Math.ceil(Number(payload.total_count || 0) / this.pageLength)
			);
			this.$root.find(".id-page-label").text(__("第 {0} / {1} 页", [page, pages]));
			this.$root
				.find('[data-page-action="previous"]')
				.prop("disabled", !payload.has_previous);
			this.$root.find('[data-page-action="next"]').prop("disabled", !payload.has_next);
		}

		setItemGroupOptions(options, products) {
			const field = this.fields.item_group;
			const input = field.$input.val();
			const current = this.hasProductOptions
				? field.get_data?.().find((entry) => entry.value === field.get_model_value?.())
				: null;
			this.hasProductOptions = Array.isArray(products);
			const selection = products?.find((entry) => entry.value === current?.value);
			const clearSelection = Boolean(current && this.hasProductOptions && !selection);
			field.df.options = products || [...new Set(options.map(String).filter(Boolean))];
			setInventoryProductOptions(field, field.df.options);
			if (!clearSelection) field.$input.val(selection?.label || input);
			return clearSelection;
		}

		async clearFilters() {
			if (this.companyChangePending) return;
			this.modelCheck = null;
			this.suppressFilterChanges = true;
			try {
				for (const [key, field] of Object.entries(this.fields)) {
					if (
						key === "company" ||
						key === "business_unit" ||
						(key === "warehouse" && this.fields.business_unit)
					)
						continue;
					const value =
						key === "page_length"
							? DEFAULT_PAGE_LENGTH
							: field.df?.fieldtype === "Check" || key === "only_with_stock"
							? 0
							: "";
					await field.set_value(value);
				}
				this.pageLength = DEFAULT_PAGE_LENGTH;
			} finally {
				this.suppressFilterChanges = false;
			}
			await this.refresh(true);
		}

		async exportExcel() {
			if (!scopeCompany(this)) {
				frappe.msgprint(
					this.fields.business_unit
						? missingUnit(this)
						: __("请先选择公司或设置默认公司。")
				);
				return;
			}
			if (this.loading || this.companyChangePending || this.modelCheck) return;
			if (!this.canExportInventory) {
				frappe.msgprint(__("没有导出库存明细的权限。"));
				return;
			}
			const method =
				"deeplinkerp_branding.services.inventory_detail_service.export_categorized_inventory_detail";
			const args = { category: this.config.category, filters: this.filters() };
			const response = await frappe.call({
				method,
				args,
				freeze: true,
				freeze_message: __("正在生成 Excel…"),
			});
			const file = response.message || {};
			if (this.allCompanies && file.inventory_scope !== "accessible_companies") {
				frappe.msgprint(__("跨公司库存范围读取失败，请刷新页面后重试。"));
				return;
			}
			const bomScope = usesQuickLookup(this) ? "company" : BOM_USAGE_SCOPE;
			if (file.bom_usage_scope !== bomScope) {
				frappe.msgprint(__("BOM 用料状态读取失败，请刷新页面后重试。"));
				return;
			}
			downloadBase64File(file);
		}

		canMoveSelection() {
			return (
				!this.loading &&
				!this.companyChangePending &&
				this.canCreateStockEntry &&
				this.selected.size > 0 &&
				Boolean(this.effectiveCompany) &&
				this.effectiveCompany === this.company &&
				this.effectiveCompany === this.selectionCompany &&
				this.effectiveCompany === scopeCompany(this)
			);
		}

		openSelectionDialog() {
			const dialog = new frappe.ui.Dialog({
				title: __("已选物料"),
				fields: [{ fieldname: "selections", fieldtype: "HTML" }],
				primary_action_label: __("清空已选"),
				primary_action: () => {
					this.resetSelection();
					this.renderRows();
					render();
				},
			});
			const wrapper = dialog.fields_dict.selections.$wrapper;
			const render = () =>
				wrapper.html(
					this.selected.size
						? `<table class="table table-bordered"><thead><tr><th>${escapeHtml(
								__("物料编码")
						  )}</th><th>${escapeHtml(__("物料名称"))}</th><th>${escapeHtml(
								__("来源仓库")
						  )}</th><th></th></tr></thead><tbody>${[...this.selected.entries()]
								.map(
									([key, row]) =>
										`<tr><td>${escapeHtml(row.item_code)}</td><td>${escapeHtml(
											row.item_name || ""
										)}</td><td>${escapeHtml(
											row.source_warehouse
										)}</td><td><button type="button" class="btn btn-default btn-xs" data-remove-selection="${escapeHtml(
											key
										)}">${escapeHtml(__("移除"))}</button></td></tr>`
								)
								.join("")}</tbody></table>`
						: `<div class="text-muted">${escapeHtml(__("暂无已选物料"))}</div>`
				);
			wrapper.on("click", "[data-remove-selection]", (event) => {
				this.selected.delete($(event.currentTarget).attr("data-remove-selection"));
				this.renderRows();
				render();
			});
			render();
			dialog.show();
		}

		async openMovementDialog() {
			if (!this.canMoveSelection()) return;
			const company = this.effectiveCompany;
			const requestId = this.requestId;
			const selections = JSON.stringify([...this.selected.values()]);
			let response;
			try {
				response = await frappe.call({
					method: "deeplinkerp_branding.services.inventory_detail_service.get_inventory_movement_context",
					args: { company, selections },
					freeze: true,
					freeze_message: __("正在重新核对实时库存…"),
				});
			} catch (error) {
				if (requestId !== this.requestId) return;
				this.canCreateStockEntry = false;
				this.movementDisabledReason =
					error.message || __("实时库存核对失败，请刷新库存后重试。");
				this.updateMovementButton();
				frappe.msgprint(this.movementDisabledReason);
				return;
			}
			if (
				requestId !== this.requestId ||
				!this.canMoveSelection() ||
				selections !== JSON.stringify([...this.selected.values()])
			)
				return;
			const context = response.message || {};
			const typePurposes = new Map(
				(context.stock_entry_types || []).map((row) => [row.name, row.purpose])
			);
			const dialog = new frappe.ui.Dialog({
				title: __("物料移动（{0} 项）", [context.items?.length || 0]),
				size: "extra-large",
				fields: [
					{
						fieldname: "stock_entry_type",
						label: __("移动类型"),
						fieldtype: "Link",
						options: "Stock Entry Type",
						reqd: 1,
						get_query: () => ({
							filters: {
								purpose: [
									"not in",
									[
										"Receive from Customer",
										"Return Raw Material to Customer",
										"Subcontracting Delivery",
										"Subcontracting Return",
									],
								],
							},
						}),
						change: () => this.updateMovementPurpose(dialog, typePurposes),
					},
					{
						fieldname: "target_warehouse",
						label: __("统一目标仓库"),
						fieldtype: "Link",
						options: "Warehouse",
						hidden: 1,
						get_query: () => ({ filters: { company, is_group: 0 } }),
					},
					{ fieldname: "movement_notice", fieldtype: "HTML" },
					{
						fieldname: "items",
						label: __("移动物料"),
						fieldtype: "Table",
						cannot_add_rows: true,
						cannot_delete_rows: true,
						in_place_edit: true,
						data: (context.items || []).map((row) => ({
							...row,
							qty: Number(row.actual_qty || 0) > 0 ? 1 : 0,
						})),
						fields: [
							{
								fieldname: "item_code",
								label: __("物料"),
								fieldtype: "Link",
								options: "Item",
								in_list_view: 1,
								read_only: 1,
								columns: 2,
							},
							{
								fieldname: "item_name",
								label: __("名称"),
								fieldtype: "Data",
								in_list_view: 1,
								read_only: 1,
								columns: 2,
							},
							{
								fieldname: "source_warehouse",
								label: __("来源仓库"),
								fieldtype: "Link",
								options: "Warehouse",
								in_list_view: 1,
								read_only: 1,
								columns: 2,
							},
							{
								fieldname: "actual_qty",
								label: __("实时可用量"),
								fieldtype: "Float",
								in_list_view: 1,
								read_only: 1,
								columns: 2,
							},
							{
								fieldname: "qty",
								label: __("移动数量"),
								fieldtype: "Float",
								in_list_view: 1,
								reqd: 1,
								columns: 2,
							},
							{
								fieldname: "stock_uom",
								label: __("单位"),
								fieldtype: "Link",
								options: "UOM",
								in_list_view: 1,
								read_only: 1,
								columns: 1,
							},
						],
					},
				],
				primary_action_label: __("打开未保存物料移动单"),
				primary_action: (values) =>
					this.prepareMovement(dialog, values, company, requestId, selections),
			});
			dialog.show();
		}

		updateMovementPurpose(dialog, typePurposes) {
			const stockEntryType = dialog.get_value("stock_entry_type");
			const purpose = typePurposes.get(stockEntryType) || "";
			const requiresTarget = ["Material Receipt", "Material Transfer"].includes(purpose);
			dialog.set_df_property("target_warehouse", "hidden", !requiresTarget);
			dialog.set_df_property("target_warehouse", "reqd", requiresTarget);
			const isComplex =
				purpose &&
				!["Material Receipt", "Material Issue", "Material Transfer"].includes(purpose);
			dialog.fields_dict.movement_notice.$wrapper.html(
				isComplex
					? `<div class="alert alert-warning">${escapeHtml(
							__(COMPLEX_PURPOSE_MESSAGE)
					  )}</div>`
					: ""
			);
		}

		async prepareMovement(
			dialog,
			values,
			company,
			requestId = this.requestId,
			selections = JSON.stringify([...this.selected.values()])
		) {
			const isCurrent = () =>
				this.canMoveSelection() &&
				company === this.effectiveCompany &&
				requestId === this.requestId &&
				selections === JSON.stringify([...this.selected.values()]);
			if (!isCurrent()) {
				frappe.msgprint(__("库存列表或已选物料已变化，请重新打开物料移动。"));
				return;
			}
			const rows = (values.items || []).map((row) => ({
				item_code: row.item_code,
				source_warehouse: row.source_warehouse,
				qty: Number(row.qty),
			}));
			if (rows.some((row) => !Number.isFinite(row.qty) || row.qty <= 0)) {
				frappe.msgprint(__("每个物料的移动数量都必须大于零。"));
				return;
			}
			const response = await frappe.call({
				method: "deeplinkerp_branding.services.inventory_detail_service.prepare_inventory_stock_entry",
				args: {
					company,
					stock_entry_type: values.stock_entry_type,
					target_warehouse: values.target_warehouse || "",
					items: JSON.stringify(rows),
				},
				freeze: true,
				freeze_message: __("正在准备标准物料移动单…"),
			});
			if (!isCurrent()) return;
			const result = response.message || {};
			dialog.hide();
			if (result.requires_completion && result.completion_message) {
				frappe.show_alert({ message: result.completion_message, indicator: "orange" }, 8);
			}
			this.openUnsavedStockEntry(result.stock_entry || {});
		}

		openUnsavedStockEntry(document) {
			frappe.model.sync(document);
			frappe.set_route("Form", "Stock Entry", document.name);
		}
	}

	function bootstrap(wrapper, config) {
		const route = frappe.get_route?.()[0] || config.route;
		const page = new InventoryDetailPage(wrapper, { ...config, quickLookup: true });
		if (route) {
			const sync = () => page.syncReversalLifecycle(frappe.get_route?.()[0] === route);
			frappe.router?.on("change", sync);
			sync();
		}
		return page;
	}

	const api = {
		DEFAULT_PAGE_LENGTH,
		MIN_PAGE_LENGTH,
		MAX_PAGE_LENGTH,
		escapeHtml,
		formatQuantity,
		normalizePageLength,
		renderMaterialRows,
		renderCategorizedRows,
		renderFlatStockRows,
		flatStockTable,
		setInventoryProductOptions,
		selectionKey,
		updateCurrentPageSelection,
		inventoryItemQuickFields,
		openInventoryItemQuickEntry,
		InventoryDetailPage,
		bootstrap,
	};
	globalThis.InventoryDetail = api;
	if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : window);
