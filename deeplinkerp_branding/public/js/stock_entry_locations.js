(() => {
	"use strict";

	const t = (key, args) => __(key, args, "Stock movement");
	const escape = (value) => frappe.utils.escape_html(value);
	const sides = [
		{
			field: "s_warehouse",
			header: "from_warehouse",
			query: "source",
			index: 0,
			warehouse: "Source warehouse",
			location: "Source location",
			default: "Default issue warehouse",
			pickWarehouse: "Select source warehouse",
			pickLocation: "Select source location",
			missingWarehouse: "Row {0}: select the issue warehouse.",
			missingLocation: "Row {0}: select the issue location.",
		},
		{
			field: "t_warehouse",
			header: "to_warehouse",
			query: "target",
			index: 1,
			warehouse: "Destination warehouse",
			location: "Destination location",
			default: "Default receipt warehouse",
			pickWarehouse: "Select destination warehouse",
			pickLocation: "Select destination location",
			missingWarehouse: "Row {0}: select the receipt warehouse.",
			missingLocation: "Row {0}: select the receipt location.",
		},
	];

	class StockEntryLocations {
		constructor(view, wrapper) {
			this.view = view;
			this.frm = view.frm;
			this.headers = new Map();
			this.dropdown = new frappe.deeplinkerp.StockEntryLocationDropdown();
			const pick = (event) => {
				const cell = event.target.closest(".dlp-mv-location-choice");
				const trigger = cell?.matches("[data-dlp-location-field]")
					? cell
					: cell?.querySelector("[data-dlp-location-field]");
				const row = trigger && $(trigger.closest(".grid-row")).data("grid_row")?.doc;
				if (!row) return;
				const side = sides.find(({ field }) => field === trigger.dataset.dlpLocationField);
				event.preventDefault();
				event.stopPropagation();
				this.choose(cell, side, row, trigger.dataset.kind);
			};
			wrapper.addEventListener("click", pick, true);
			wrapper.addEventListener(
				"keydown",
				(event) => {
					if (
						(event.key === "ArrowDown" &&
							event.target.matches("[data-dlp-location-field]")) ||
						(["Enter", " "].includes(event.key) &&
							event.target.matches('input[data-kind="location"]'))
					)
						pick(event);
				},
				true
			);
			wrapper.addEventListener("paste", (event) => this.pasteSingleLocation(event), true);
		}

		syncHeader() {
			const state = this.context();
			for (const side of sides) {
				const control = this.frm.get_field(side.header);
				if (!control?.$wrapper) continue;
				const enabled =
					this.canChoose(side) &&
					control.get_status() === "Write" &&
					!this.frm.meta?.masked_fields?.includes(side.header);
				control.$wrapper.toggleClass("dlp-native-default-hidden", enabled);
				let header = this.headers.get(side);
				if (!enabled) {
					header?.detach();
					continue;
				}
				if (!header) {
					const choice = $(
						'<button type="button" class="form-control dlp-stock-entry-default-choice">'
					).append($("<span>"), frappe.utils.icon("chevron-down", "xs"));
					choice
						.on("click", () => this.choose(choice[0], side))
						.on("keydown", (event) => {
							if (event.key !== "ArrowDown") return;
							event.preventDefault();
							this.choose(choice[0], side);
						});
					const clearLabel = t("Clear default warehouse");
					const clear = $(
						'<button type="button" class="btn btn-default dlp-stock-entry-default-clear">'
					)
						.text("×")
						.attr({ title: clearLabel, "aria-label": clearLabel });
					clear.on("click", () => {
						if (!this.canChoose(side)) return;
						void this.setDefault(side, null);
						choice[0].focus();
					});
					header = $('<div class="dlp-stock-entry-default">').append(
						$('<span class="control-label">').text(t(side.default)),
						$('<div class="dlp-stock-entry-default-field">').append(choice, clear)
					);
					this.headers.set(side, header);
				}
				if (header[0].nextElementSibling !== control.$wrapper[0])
					header.insertBefore(control.$wrapper);
				this.renderHeader(side, state);
				this.loadLegacyDefault(side, state);
			}
		}

		canChoose({ field }) {
			const df = this.view.grid.fields_map[field];
			return (
				this.view.usesLocation(field) &&
				this.view.reads(field) &&
				!df.read_only &&
				this.frm.get_perm(df.permlevel || 0, "write") &&
				this.view.grid.is_editable() &&
				!this.frm.save_disabled
			);
		}

		hasSelection(row, field) {
			return Boolean(row[field] || this.pending(row, field));
		}

		seedRows(rows = []) {
			const state = this.context();
			for (const side of sides) {
				const group = state.defaults.get(side.field);
				if (!group || !this.canChoose(side)) continue;
				for (const row of rows) {
					if (this.hasSelection(row, side.field)) continue;
					if (group.direct) row[side.field] = group.direct;
					else this.setPending(row, side.field, group.warehouse);
				}
			}
		}

		validate() {
			this.seedRows(this.frm.doc.items);
			for (const row of this.frm.doc.items || []) {
				if (!row.item_code) continue;
				for (const side of sides) {
					if (
						!this.view.usesLocation(side.field) ||
						!this.view.reads(side.field) ||
						row[side.field]
					)
						continue;
					const message = this.pending(row, side.field)
						? side.missingLocation
						: side.missingWarehouse;
					frappe.throw(t(message, [row.idx]));
				}
			}
		}

		cell(row, side, kind) {
			if (!row) return "";
			const { field } = side;
			const known = this.label(row, side);
			const unlocated = known && !known.location;
			const fixed = unlocated && row[field] === known.warehouse;
			const value =
				kind === "warehouse"
					? known?.warehouse || this.pending(row, field)
					: unlocated
					? t("No separate location")
					: known?.location;
			if (!this.canChoose(side)) return escape(value || "—");
			const prompt = t(kind === "warehouse" ? side.pickWarehouse : side.pickLocation);
			const label = escape(value || prompt);
			const attrs =
				' data-dlp-location-field="' +
				field +
				'" data-kind="' +
				kind +
				'" title="' +
				label +
				'"';
			const icon = frappe.utils.icon("chevron-down", "xs");
			if (kind === "location") {
				// A text input lets the native Grid accept multi-row clipboard data from this column.
				const action = fixed ? "" : ' role="button" aria-haspopup="listbox"' + attrs;
				return (
					'<span class="dlp-mv-location-choice"><input type="text" readonly data-dlp-bin="' +
					field +
					'" data-fieldname="' +
					field +
					'" aria-label="' +
					label +
					'" value="' +
					label +
					'"' +
					action +
					">" +
					(fixed ? "" : icon) +
					"</span>"
				);
			}
			return (
				'<button type="button" class="dlp-mv-location-choice" aria-haspopup="listbox"' +
				attrs +
				">" +
				"<span>" +
				label +
				"</span>" +
				icon +
				"</button>"
			);
		}

		async pasteSingleLocation(event) {
			const field = event.target.dataset.dlpBin;
			if (!field) return;
			const value = frappe.utils.get_clipboard_data(event)?.trim();
			if (!value || /[\t\r\n]/.test(value)) return;
			const row = $(event.target.closest(".grid-row")).data("grid_row")?.doc;
			const side = sides.find((side) => side.field === field);
			if (!row || !this.canChoose(side)) return;
			event.preventDefault();
			event.stopPropagation();
			const state = this.context();
			const requests = state.pasteRequests.get(row) || new Map();
			const ticket = {};
			requests.set(field, ticket);
			state.pasteRequests.set(row, requests);
			const previous = row[field],
				pending = this.pending(row, field);
			const active = () =>
				this.context() === state &&
				requests.get(field) === ticket &&
				this.canChoose(side) &&
				state.doc.items?.includes(row) &&
				row[field] === previous &&
				this.pending(row, field) === pending;
			try {
				const options = (await this.getOptions(side, state)) || {};
				if (!active()) return;
				if (!Object.hasOwn(options, value)) {
					alert(side.pickLocation);
					return;
				}
				await this.setRow(row, side, options[value], value, options);
			} catch {
				if (active()) alert("Cannot load warehouses", "red");
			}
		}

		choose(anchor, side, row, kind = "warehouse") {
			const state = this.context();
			if (!anchor || !this.canChoose(side)) return;
			if (!state.company) {
				alert("Select company first");
				return;
			}
			const leaf = row?.[side.field],
				item = row?.item_code;
			const pending = row && this.pending(row, side.field);
			if (kind === "location" && !leaf && !pending) {
				const picker = anchor
					.closest(".grid-row")
					?.querySelector(
						`[data-dlp-location-field="${side.field}"][data-kind="warehouse"]`
					);
				return this.choose(picker, side, row);
			}
			const active = () =>
				this.context() === state &&
				this.canChoose(side) &&
				(!row ||
					(state.doc.items?.includes(row) &&
						row.item_code === item &&
						row[side.field] === leaf &&
						this.pending(row, side.field) === pending));
			const location = kind === "location";
			let options, groups, current;
			return this.dropdown.open(anchor, {
				label: t(location ? side.location : row ? side.warehouse : side.default),
				placeholder: t(location ? side.pickLocation : side.pickWarehouse),
				fieldname: location ? side.field : `${side.header}_search`,
				active,
				load: async () => {
					options =
						(await this.getOptions(side, state, location ? row : undefined)) || {};
					if (!active()) return [];
					groups = groupLocations(options);
					current = options[leaf]?.warehouse || pending;
					if (!groups.size) alert("No available warehouses");
					else if (location && !groups.has(current)) alert(side.pickWarehouse);
					return location
						? groups.get(current)?.locations || []
						: [...groups.keys()].map((value) => ({ value, label: value }));
				},
				select: (value) => {
					if (row) state.pasteRequests.get(row)?.delete(side.field);
					if (location)
						return this.setRow(row, side, groups.get(current), value, options);
					const group = groups.get(value);
					if (!row) return this.setDefault(side, group);
					if (value !== current)
						return this.setRow(row, side, group, group.direct, options);
				},
			});
		}

		async setDefault(side, group) {
			const state = this.context();
			state.defaults.set(side.field, group);
			this.renderHeader(side, state);
			if (!group) return;
			if (group.direct)
				state.labels.set(group.direct, { warehouse: group.warehouse, location: "" });
			const rows = (state.doc.items || []).filter(
				(row) => !this.hasSelection(row, side.field)
			);
			await Promise.all(rows.map((row) => this.setRow(row, side, group, group.direct)));
		}

		async setRow(row, side, group, leaf, options = {}) {
			const state = this.context();
			const { field } = side;
			if (leaf && options[leaf]) state.labels.set(leaf, options[leaf]);
			this.setPending(row, field, leaf ? null : group.warehouse);
			if (leaf || row[field])
				await frappe.model.set_value(row.doctype, row.name, field, leaf || "");
			this.view.update();
		}

		context() {
			const { doc } = this.frm;
			const { mode } = this.view;
			if (
				this.state?.doc !== doc ||
				this.state.company !== doc.company ||
				this.state.mode !== mode
			) {
				this.state = {
					doc,
					company: doc.company,
					mode,
					defaults: new Map(),
					pending: new WeakMap(),
					labels: new Map(),
					legacy: new Set(),
					pasteRequests: new WeakMap(),
				};
			}
			return this.state;
		}

		pending(row, field) {
			const pending = this.context().pending.get(row);
			if (row[field]) pending?.delete(field);
			return pending?.get(field);
		}

		setPending(row, field, value) {
			const pending = this.context().pending;
			if (!pending.has(row)) pending.set(row, new Map());
			if (value) pending.get(row).set(field, value);
			else pending.get(row).delete(field);
		}

		label(row, side) {
			const leaf = row[side.field];
			return (
				leaf && (this.view.sideLabels(row, side.index) || this.context().labels.get(leaf))
			);
		}

		renderHeader(side, state) {
			const name = state.defaults.get(side.field)?.warehouse;
			const label = name || t(side.pickWarehouse);
			const header = this.headers.get(side);
			const choice = header?.find(".dlp-stock-entry-default-choice");
			choice?.find("span").text(label);
			choice
				?.attr({
					"aria-label": t(side.default) + ": " + label,
					"aria-haspopup": "listbox",
				})
				.toggleClass("text-muted", !name);
			header?.find(".dlp-stock-entry-default-clear").prop("hidden", !name);
		}

		async loadLegacyDefault(side, state) {
			const leaf = state.doc[side.header];
			if (!leaf || state.defaults.has(side.field) || state.legacy.has(side.field)) return;
			state.legacy.add(side.field);
			try {
				const options = await this.getOptions(side, state);
				const group = groupLocations(options).get(options[leaf]?.warehouse);
				if (
					group &&
					this.context() === state &&
					this.canChoose(side) &&
					!state.defaults.has(side.field)
				) {
					await this.setDefault(side, group);
				}
			} catch {
				/* The optional default stays empty if the saved position is unavailable. */
			}
		}

		getOptions(side, state, row) {
			return frappe.xcall(
				"custom_filters.warehouse_query.stock_entry_location_options",
				{
					company: state.company,
					side: side.query,
					stock_entry: this.frm.is_new() ? undefined : state.doc.name,
					item_code:
						row && side.index === 0 && this.view.reads("item_code")
							? row.item_code
							: undefined,
				},
				"GET",
				{ silent: true }
			);
		}
	}

	function alert(message, indicator = "orange") {
		frappe.show_alert({ message: t(message), indicator });
	}

	function groupLocations(options) {
		const groups = new Map();
		for (const [value, { warehouse, location, quantity }] of Object.entries(options || {})) {
			if (!groups.has(warehouse)) groups.set(warehouse, { warehouse, locations: [] });
			const group = groups.get(warehouse);
			if (location) group.locations.push({ value, label: location, quantity });
			else group.direct = value;
		}
		for (const group of groups.values()) {
			const direct = group.direct;
			if (direct && direct !== group.warehouse) {
				// An unlocated balance is a posting leaf, not a default for its sibling racks.
				if (group.locations.length) delete group.direct;
				group.locations.push({
					value: direct,
					label: t("No separate location"),
					quantity: options[direct].quantity,
				});
			}
			const unique = new Set(),
				repeated = new Set();
			for (const { label } of group.locations) {
				if (unique.has(label)) repeated.add(label);
				unique.add(label);
			}
			for (const choice of group.locations) {
				if (repeated.has(choice.label)) choice.label = choice.value;
				if (choice.quantity != null)
					choice.label += " · " + __("Actual Qty") + ": " + choice.quantity;
			}
		}
		return new Map([...groups].sort(([a], [b]) => a.localeCompare(b)));
	}

	frappe.provide("frappe.deeplinkerp");
	frappe.deeplinkerp.StockEntryLocations = StockEntryLocations;
	StockEntryLocations.sides = sides;
})();
