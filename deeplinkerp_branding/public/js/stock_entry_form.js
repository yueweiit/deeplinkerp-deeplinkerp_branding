(() => {
	"use strict";

	const shortcuts = [
		["Material Transfer", "arrow-right-left"],
		["Material Receipt", "arrow-down-to-line"],
		["Material Issue", "arrow-up-from-line"],
	];
	const types = new Set(shortcuts.map(([type]) => type));
	const wording = {
		"Material Receipt": ["Receipt", "New receipt", "Receipt date", "Register receipt"],
		"Material Issue": ["Issue", "New issue", "Issue date", "Register issue"],
		"Material Transfer": ["Transfer", "New transfer", "Transfer date", "Register transfer"],
	};
	const t = (key) => __(key, null, "Stock movement");
	const layouts = new WeakMap();
	const itemGrids = new WeakMap();
	const detailPanels = new WeakMap();

	function showMovementNotes(frm, purpose, enabled) {
		const notes = frappe.deeplinkerp.movementNotes;
		const field = frm.get_field("remarks");
		const previous = detailPanels.get(frm);
		if (previous) {
			previous.remove();
			detailPanels.delete(frm);
			field?.$wrapper.removeClass("dlp-entry-native-notes");
		}
		if (
			!notes ||
			!enabled ||
			!wording[purpose] ||
			frm.doc.company !== "YW MOLDES" ||
			Number(frappe.get_doc(":Company", frm.doc.company)?.enable_perpetual_inventory) !== 0
		)
			return;
		const status = field?.get_status();
		const editable = frm.doc.docstatus === 0 && status === "Write";
		const readable = editable || status === "Read" || status === "Write";
		const values = notes.readNotes(readable ? frm.doc.remarks : "");
		const owner = frm.is_new() ? frappe.session.user : frm.doc.owner;
		const panel = $('<div class="dlp-entry-details">');
		const author = $('<div class="small text-muted">').text(
			notes.label("by") + ": " + (notes.recordedBy(owner) || "—")
		);
		panel.append(author);
		const fields = $('<div class="dlp-entry-details-fields">').appendTo(panel);
		for (const key of [...notes.parts, "comment"]) {
			if (!editable && !values[key]) continue;
			const wrapper = $('<label class="control-label">')
				.text(notes.label(key))
				.appendTo(fields);
			if (!editable) {
				$("<div>").text(values[key]).appendTo(wrapper);
				continue;
			}
			const input = $(
				key === "comment" ? '<textarea rows="1">' : '<input type="text" maxlength="140">'
			)
				.addClass("form-control input-sm")
				.attr("data-movement-note", key)
				.val(values[key] || "")
				.appendTo(wrapper);
			input.on("input", () => {
				values[key] = input.val();
				frm.set_value("remarks", notes.writeNotes(values));
			});
		}
		if (readable) field.$wrapper.addClass("dlp-entry-native-notes");
		frm.get_field("items").$wrapper.before(panel);
		detailPanels.set(frm, panel);
	}

	class StockEntryCreationLayout {
		constructor(frm) {
			this.frm = frm;
			this.typeField = frm.get_field("stock_entry_type");
			this.firstSection = this.typeField.section.wrapper;
			this.tab = this.firstSection.parent();
			this.quickTypes = $('<div class="dlp-stock-entry-types" role="group">');
			this.quickTypes.attr("aria-label", __("Stock Entry Type"));
			this.typePicker = $('<div class="dlp-stock-entry-type-picker">');
			this.header = $('<div class="dlp-stock-entry-header">');
			this.advanced = $('<details class="dlp-stock-entry-advanced">').append(
				$("<summary>").text(__("More Information"))
			);
			this.placements = [];
			this.gridHeader = $('<div class="dlp-stock-entry-grid-header">');

			const label = $('<span class="text-muted">').text(__("Stock Entry Type"));
			this.quickTypes.append(label);
			this.buttons = new Map(
				shortcuts.map(([type, icon]) => {
					const button = $('<button type="button" class="btn btn-default btn-sm">')
						.append(
							frappe.utils.icon(icon, "sm"),
							$("<span>").text(t(wording[type][0]))
						)
						.on("click", () => this.selectType(type));
					this.quickTypes.append(button);
					return [type, button];
				})
			);
			this.more = $(
				'<button type="button" class="btn btn-sm btn-default dlp-stock-entry-more">'
			)
				.append(
					$("<span>").text(__("More Movement Types")),
					frappe.utils.icon("chevron-down", "sm")
				)
				.on("click", () => {
					this.openPicker = !this.openPicker;
					this.renderTypes();
					if (this.openPicker) this.typeField.$input?.trigger("focus");
				});
			this.quickTypes.append(this.more);
			this.firstSection.before(this.quickTypes, this.typePicker, this.header);
		}

		refresh() {
			const { frm } = this;
			const type = frm.doc.stock_entry_type;
			if (this.docname !== frm.docname) {
				this.docname = frm.docname;
				this.openPicker = false;
				this.advanced.prop("open", false);
			}
			if (!this.typeHome) this.typeHome = move(this.typeField.$wrapper, this.typePicker);
			this.tab.addClass("dlp-stock-entry-create");
			const compact = !type || types.has(type);
			this.arrangeFields(compact);
			this.header.attr("data-movement", type || "");
			this.loadTypes();
			this.renderTypes();
		}

		arrangeFields(compact) {
			if (this.compact === compact) return;
			this.compact = compact;
			const { frm, tab, header, advanced } = this;
			tab.toggleClass("dlp-stock-entry-compact", compact);
			header.toggle(compact);
			if (!compact) {
				for (const restore of this.placements.splice(0).reverse()) restore();
				advanced.detach();
				frm.layout.refresh_sections();
				return;
			}

			for (const name of [
				"from_warehouse",
				"to_warehouse",
				"company",
				"posting_date",
				"custom_issue_order_number",
			]) {
				const control = frm.get_field(name);
				if (control) this.placements.push(move(control.$wrapper, header));
			}
			const items = frm.get_field("items");
			const grid = items.grid.wrapper;
			if (grid) {
				grid.prepend(this.gridHeader);
				this.placements.push(() => this.gridHeader.detach());
				for (const control of [
					grid.children("label.control-label"),
					frm.get_field("scan_barcode")?.$wrapper,
				]) {
					if (control?.length) this.placements.push(move(control, this.gridHeader));
				}
			}
			items.section.wrapper.after(advanced);
			for (const section of [
				this.firstSection,
				frm.get_field("reference_section").wrapper,
				frm.get_field("bom_info_section").wrapper,
				frm.get_field("section_break_jwgn").wrapper,
			]) {
				this.placements.push(move(section, advanced));
			}
			frm.layout.refresh_sections();
		}

		loadTypes() {
			const args = this.typeField.get_search_args("");
			if (!args) return;
			const key = JSON.stringify(args);
			if (key === this.typeQueryKey) return;
			this.typeQueryKey = key;
			this.available = null;
			frappe
				.xcall("frappe.desk.search.search_link", { ...args, page_length: 100 }, "GET", {
					silent: true,
				})
				.then((results) => {
					if (key !== this.typeQueryKey) return;
					this.available = new Set((results || []).map(({ value }) => value));
					if (this.typeHome) this.renderTypes();
				})
				.catch(() => {
					if (key === this.typeQueryKey) this.typeQueryKey = null;
				});
		}

		renderTypes() {
			const selected = this.frm.doc.stock_entry_type;
			const hasShortcuts = [...types].some((type) => this.available?.has(type));
			const showPicker =
				!hasShortcuts || this.openPicker || Boolean(selected && !types.has(selected));
			this.quickTypes.toggle(hasShortcuts);
			for (const [type, button] of this.buttons) {
				button.toggle(Boolean(this.available?.has(type)));
				button
					.prop("disabled", Boolean(this.selecting))
					.attr("aria-pressed", String(type === selected));
			}
			this.more
				.toggle(!selected || types.has(selected))
				.attr("aria-expanded", String(showPicker));
			this.typePicker.toggle(showPicker);
		}

		async selectType(type) {
			if (type === this.frm.doc.stock_entry_type || this.selecting) return;
			this.selecting = true;
			this.renderTypes();
			try {
				await this.typeField.set_value(type);
				if (this.frm.doc.stock_entry_type === type) this.openPicker = false;
			} finally {
				this.selecting = false;
				if (this.typeHome) this.renderTypes();
			}
		}

		restore() {
			if (!this.typeHome) return;
			this.typeHome();
			this.typeHome = null;
			this.quickTypes.hide();
			this.typePicker.hide();
			this.arrangeFields(false);
			this.tab.removeClass("dlp-stock-entry-create");
		}
	}

	function move(element, destination) {
		// Keep the native control and its event handlers when moving between layouts.
		const anchor = document.createComment("stock-entry-field");
		element.before(anchor).appendTo(destination);
		return () => {
			$(anchor).before(element);
			anchor.remove();
		};
	}

	function setup(frm) {
		if (frm.toolbar) {
			const nativeActions = frm.toolbar.set_page_actions;
			frm.toolbar.set_page_actions = function (status) {
				nativeActions.call(this, status);
				showMovementActions(frm, status);
			};
		}
		const { set_warehouse_in_children: setWarehouses, items_add: addItem } = frm.cscript;
		if (!setWarehouses) return;
		frm.cscript.set_warehouse_in_children = function (rows, field, warehouse) {
			const view = itemGrids.get(frm)?.view;
			// The Desk picker also tracks warehouses that still need a bin.
			const targets = view?.usesLocation(field)
				? rows?.filter((row) => !view.locationPicker.hasSelection(row, field))
				: rows;
			return setWarehouses.call(this, targets, field, warehouse);
		};
		if (addItem)
			frm.cscript.items_add = function (doc, cdt, cdn) {
				const view = itemGrids.get(frm)?.view;
				const row = view?.mode && frappe.get_doc(cdt, cdn);
				const fields = row
					? ["s_warehouse", "t_warehouse"].filter((field) => view.usesLocation(field))
					: [];
				const before = fields.map((field) => row[field] || "");
				const result = addItem.call(this, doc, cdt, cdn);
				// A native header link can contain a legacy bin. Do not silently pick it for new rows.
				fields.forEach((field, index) => {
					row[field] = before[index];
				});
				if (fields.length) view.locationPicker.seedRows([row]);
				return result;
			};
	}

	function showMovementActions(frm, status) {
		const words = wording[frm.doc.stock_entry_type],
			toolbar = frm.toolbar;
		if (!words || !toolbar || frm.doc.docstatus !== 0 || toolbar.has_workflow()) return;
		const button = frm.page.btn_primary;
		if (!["Save", "Submit"].includes(status) || button.hasClass("hide")) return;
		if (![__(status), encodeURIComponent(__(status))].includes(button.attr("data-label")))
			return;
		// Leave native permission checks, keyboard shortcuts, submit confirmation and callbacks intact.
		button.text(t(status === "Save" ? "Save draft" : words[3]));
	}

	function refresh(frm) {
		const type = frm.doc.stock_entry_type;
		const purpose = types.has(type) ? type : frm.doc.purpose;
		const dateLabel = wording[purpose]?.[2] || "Movement date";
		const dateControl = frm.get_field("posting_date");
		if (dateControl) dateControl.set_label(t(dateLabel));
		if (frm.is_new() && frm.page && !frm.doctype_layout) {
			if (wording[type]) frm.page.set_title(t(wording[type][1]));
			else if (
				frm.page.title &&
				Object.values(wording).some((words) => t(words[1]) === frm.page.title)
			)
				frm.toolbar.set_title();
		}
		showMovementActions(frm, frm.toolbar?.current_status);
		const independent = frappe.deeplinkerp.StockEntryItems.independentLocations(frm.doc);
		const canUseShortcuts =
			independent &&
			frm.is_new() &&
			!frm.doctype_layout &&
			!frm.doc.amended_from &&
			frm.get_field("stock_entry_type")?.get_status() === "Write";
		const issue =
			type === "Material Issue" ||
			(type && !types.has(type) && frm.doc.purpose === "Material Issue");
		const items = frm.get_field("items");
		const issueGrid =
			independent &&
			issue &&
			frm.doc.docstatus === 0 &&
			!frm.doctype_layout &&
			items?.get_status() === "Write" &&
			items.grid.allow_on_grid_editing();
		const compact = canUseShortcuts && (!type || (types.has(type) && !issue));
		const ordinaryDraft =
			independent &&
			(types.has(type) || issue) &&
			frm.doc.docstatus === 0 &&
			!frm.doctype_layout &&
			!frm.doc.custom_mes_receipt &&
			!frm.doc.custom_crm_shipment_no &&
			items?.get_status() === "Write" &&
			items.grid.allow_on_grid_editing();
		const mode = ordinaryDraft
			? issueGrid
				? "Material Issue"
				: type
			: compact && !type
			? "new"
			: null;
		let grid = itemGrids.get(frm);
		if (mode && !grid) {
			const view = new frappe.deeplinkerp.StockEntryItems(frm);
			grid = { view };
			itemGrids.set(frm, grid);
			frm._dlp_stock_entry_locations = view.locationPicker;
			frm.get_field("get_stock_and_rate").$wrapper.on(
				"click.dlp-stock-entry",
				"button",
				() => {
					frappe.after_ajax(() => view.reload());
				}
			);
		}
		if (grid) {
			grid.view.setMode(mode);
			grid.doc = frm.doc;
			grid.company = frm.doc.company;
		}
		if (!mode) window.DeepLinkERPStockEntryQuantityLabels?.refresh?.(frm);

		const layout = layouts.get(frm);
		if (!canUseShortcuts) {
			layout?.restore();
		} else {
			const creationLayout = layout || new StockEntryCreationLayout(frm);
			layouts.set(frm, creationLayout);
			creationLayout.refresh();
		}
		grid?.view.locationPicker.syncHeader();
		showMovementNotes(
			frm,
			purpose,
			independent &&
				!frm.doctype_layout &&
				!frm.doc.custom_mes_receipt &&
				!frm.doc.custom_crm_shipment_no
		);
	}

	function updateItems(frm) {
		itemGrids.get(frm)?.view.update();
	}

	async function companyChanged(frm) {
		const grid = itemGrids.get(frm);
		const doc = frm.doc,
			company = doc.company;
		if (detailPanels.has(frm) && company !== "YW MOLDES" && doc.docstatus === 0) {
			const { comment } = frappe.deeplinkerp.movementNotes.readNotes(doc.remarks);
			if (comment !== (doc.remarks || "")) await frm.set_value("remarks", comment);
		}
		if (grid?.doc === doc && grid.company && grid.company !== company) {
			const headers = {},
				updates = [];
			for (const side of frappe.deeplinkerp.StockEntryLocations.sides) {
				if (!grid.view.usesLocation(side.field)) continue;
				if (doc[side.header]) headers[side.header] = "";
				updates.push(clearRowLocation(doc, side.field));
			}
			// The form setter resolves the active document again for each field in a batch.
			if (Object.keys(headers).length)
				updates.push(frappe.model.set_value(doc.doctype, doc.name, headers));
			await Promise.all(updates);
		}
		if (frm.doc === doc && doc.company === company) refresh(frm);
	}

	async function transitChanged(frm) {
		const doc = frm.doc;
		if (
			doc.add_to_transit &&
			!doc.outgoing_stock_entry &&
			itemGrids.get(frm)?.view.mode === "Material Transfer"
		) {
			await clearRowLocation(doc, "t_warehouse");
		}
		if (frm.doc === doc) refresh(frm);
	}

	function clearRowLocation(doc, field) {
		return Promise.all(
			(doc.items || [])
				.filter((row) => row[field])
				.map((row) => frappe.model.set_value(row.doctype, row.name, field, ""))
		);
	}

	frappe.ui.form.on("Stock Entry", {
		setup,
		refresh,
		stock_entry_type: refresh,
		purpose: refresh,
		company: companyChanged,
		from_warehouse: updateItems,
		to_warehouse: updateItems,
		apply_putaway_rule: refresh,
		add_to_transit: transitChanged,
		outgoing_stock_entry: refresh,
		is_return: refresh,
		validate(frm) {
			itemGrids.get(frm)?.view.locationPicker.validate();
		},
	});
	frappe.ui.form.on("Stock Entry Detail", {
		item_code: updateItems,
		item_name: updateItems,
		s_warehouse: updateItems,
		t_warehouse: updateItems,
		qty: updateItems,
		uom: updateItems,
		conversion_factor: updateItems,
		transfer_qty: updateItems,
		items_add: updateItems,
		items_remove: updateItems,
	});
})();
