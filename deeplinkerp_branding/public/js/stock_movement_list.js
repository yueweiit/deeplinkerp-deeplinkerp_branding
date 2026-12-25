(() => {
	"use strict";
	const t = (s) => __(s, null, "Stock movement");
	const types = { in: "Material Receipt", out: "Material Issue", move: "Material Transfer" };
	const statuses = ["Draft", "Posted", "Cancelled"];
	const api = "deeplinkerp_branding.services.stock_movement_workspace.";
	const model = "Stock Entry";
	const labels = {
		type: "Movement type",
		item_code: "Item code",
		item_name: "Material",
		spec: "Specification / color",
		qty: "Quantity",
		uom: "Unit",
		source: "Source warehouse",
		source_bin: "Source location",
		target: "Destination warehouse",
		target_bin: "Destination location",
		status: "Status",
		date: "Movement time",
		number: "Document number",
		action: "Action",
	};
	const statusTabs = [
		["", "All movements"],
		["0", "To process"],
		["1", "Posted movements"],
		["2", "Cancelled movements"],
	];
	const numeral = new Intl.NumberFormat(frappe.boot.lang?.replace("_", "-") || undefined, {
		maximumFractionDigits: 9,
	});
	const blank = "—";
	const notes = {
		by: ["制单人", "Registró"],
		handler: ["现场经办人", "Responsable"],
		reason: ["用途", "Motivo"],
		odt: ["ODT", "ODT"],
		destination: ["物料去向", "Destino del material"],
		comment: ["备注", "Observaciones"],
		linked: ["关联 ODT", "ODT vinculada"],
	};
	const label = (key) => notes[key][/^es/i.test(frappe.boot.lang) ? 1 : 0];
	const parts = ["handler", "reason", "odt", "destination"];
	// Both views load with Stock Entry metadata. Keep free text and native order references intact.
	const marker = "[ERP · Movimiento]\n";
	function readNotes(value = "") {
		const text = (value || "").replace(/\r\n/g, "\n");
		if (!text.startsWith(marker)) return { comment: text };
		const [block, ...rest] = text.slice(marker.length).split("\n\n");
		const values = { comment: rest.join("\n\n") };
		for (const line of block.split("\n")) {
			const index = line.indexOf(": ");
			const key = parts.find((k) => notes[k].includes(line.slice(0, index)));
			if (index < 1 || !key || key in values) return { comment: text };
			values[key] = line.slice(index + 2);
		}
		return values;
	}
	function writeNotes(values) {
		const lines = [];
		for (const key of parts) {
			const value = values[key]?.replace(/[\r\n]+/g, " ").trim();
			if (value) lines.push(label(key) + ": " + value);
		}
		const comment = values.comment || "";
		if (!lines.length) return comment;
		return marker + lines.join("\n") + (comment ? "\n\n" + comment : "");
	}
	frappe.deeplinkerp ||= {};
	const recordedBy = (owner) => owner && (frappe.boot.user_info?.[owner]?.fullname || owner);
	frappe.deeplinkerp.movementNotes = { label, parts, readNotes, writeNotes, recordedBy };

	function movementInfo(detail) {
		const box = elem("div", undefined, "dlp-mv-bar mb-2");
		const values = readNotes(detail.remarks);
		const refs = detail.references || {};
		const add = (title, value) => {
			if (!value) return;
			const row = elem("span", undefined, "mr-3");
			row.style.whiteSpace = "pre-wrap";
			row.style.overflowWrap = "anywhere";
			row.append(elem("span", title + ": ", "text-muted"), elem("span", value));
			box.append(row);
		};
		add(label("by"), recordedBy(detail.recorded_by));
		for (const key of parts) {
			if (key === "odt") {
				add(label("linked"), refs.orders?.join(", "));
				if (!refs.orders?.includes(values.odt)) add("ODT", values.odt);
				add(t("Issue order"), refs.issue_order);
				add(t("Sales order"), refs.sales);
			} else add(label(key), values[key]);
		}
		add(label("comment"), values.comment);
		box.hidden = !box.childElementCount;
		return box;
	}
	const elem = (tag, text, cls) => {
		const node = document.createElement(tag);
		if (text !== undefined) node.textContent = text;
		if (cls) node.className = cls;
		return node;
	};
	const button = (label, click, style = "btn-default") => {
		const b = elem("button", t(label), "btn btn-sm " + style);
		b.type = "button";
		b.addEventListener("click", click);
		return b;
	};
	const option = (value, label) => new Option(t(label), value);
	function openEntry(name) {
		return frappe.set_route("Form", model, name);
	}
	function newEntry(key, company) {
		// The native controller validates the selected type, warehouses and posting on save.
		return frappe.new_doc(model, {
			stock_entry_type: types[key],
			purpose: types[key],
			...(company ? { company } : {}),
		});
	}
	function columns(rows, mode, detail = false) {
		if (mode === "lines" && !detail)
			return [
				"type",
				"date",
				"item_code",
				"item_name",
				"spec",
				"qty",
				"uom",
				"source",
				"target",
				"status",
				"number",
				"action",
			];
		const keys = detail
			? ["item_code", "item_name"]
			: ["type", "date", "item_code", "item_name"];
		if (detail && rows.some((r) => r.spec)) keys.push("spec");
		keys.push("qty", "uom");
		if (!detail) keys.push("source", "target");
		else
			for (const side of ["source", "target"]) {
				if (rows.some((r) => r[side] || r[side + "_bin"])) keys.push(side, side + "_bin");
			}
		return detail ? keys : [...keys, "status", "number", "action"];
	}
	function movementTime(doc) {
		if (!doc.posting_date) return blank;
		const date = frappe.datetime.str_to_user(doc.posting_date);
		const time = /^(\d{1,2}):(\d{2})(?::|$)/.exec(doc.posting_time || "");
		return time ? date + " " + time[1].padStart(2, "0") + ":" + time[2] : date;
	}
	function table(keys) {
		const tbl = elem("table", undefined, "dlp-mv-table"),
			tr = tbl.createTHead().insertRow();
		for (const k of keys) {
			const th = elem("th", t(labels[k]));
			th.scope = "col";
			th.dataset.column = k;
			tr.append(th);
		}
		tbl.createTBody();
		return tbl;
	}
	function totals(rows) {
		const sums = new Map();
		for (const r of rows) {
			// A hidden unit or quantity is not a valid basis for a total.
			if (!r.uom || r.qty == null || !Number.isFinite(Number(r.qty))) return [];
			sums.set(r.uom, (sums.get(r.uom) || 0) + Number(r.qty));
		}
		return [...sums.entries()];
	}
	function stack(cell, values, truncate, pair = false) {
		const limit = truncate ? 3 : values.length;
		const shown = values.slice(0, limit);
		for (const value of shown) {
			const line = elem("div", value || blank, pair ? "dlp-mv-summary-item" : "");
			if (pair && value) line.title = value;
			cell.append(line);
		}
		if (!shown.length) cell.textContent = blank;
		if (values.length > limit && (!pair || cell.dataset.column === "item_name"))
			cell.append(elem("small", "+" + (values.length - limit), "text-muted"));
	}
	function drawCells(tr, keys, doc, action, full) {
		const sums = totals(doc.rows);
		for (const key of keys) {
			const td = tr.insertCell();
			td.dataset.column = key;
			if (key === "action") {
				action(td);
				continue;
			}
			if (key === "status") {
				td.append(
					elem(
						"span",
						t(statuses[doc.docstatus]),
						"indicator-pill no-indicator-dot " +
							(["orange", "green", "gray"][doc.docstatus] || "gray")
					)
				);
				continue;
			}
			if (key === "type") {
				td.textContent = __(doc.type || "") || blank;
				continue;
			}
			if (key === "date") {
				td.textContent = movementTime(doc);
				continue;
			}
			if (key === "number") {
				const link = elem("a", doc.name, "dlp-mv-document");
				link.href = frappe.router.make_url([frappe.router.slug(model), doc.name]);
				link.addEventListener("click", (event) => {
					if (!(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) {
						event.preventDefault();
						openEntry(doc.name);
					}
				});
				td.append(link);
				continue;
			}
			if ((key === "qty" || key === "uom") && full) {
				stack(
					td,
					sums.map(([u, q]) => (key === "qty" ? numeral.format(q) : __(u))),
					false
				);
				continue;
			}
			const values = doc.rows.map((r) =>
				key === "qty" && r.qty != null
					? numeral.format(r.qty)
					: key === "uom" && r.uom
					? __(r.uom)
					: r[key]
			);
			const pair = full && (key === "item_code" || key === "item_name");
			stack(
				td,
				pair ? values : [...new Set(values.filter((v) => v != null && v !== ""))],
				true,
				pair
			);
		}
	}

	class MovementWorkspace {
		constructor(list) {
			this.list = list;
			this.state = { mode: "lines", status: "", start: 0, page_length: 25 };
			this.host = elem("section", undefined, "dlp-mv-workspace");
			this.tabs = new Map();
			this.modes = new Map();
			this.inputs = {};
			this.seq = 0;
			this.detailSeq = 0;
			list.page.set_title(t("Stock movements"));
			list.page.main[0].append(this.host);
			list.page.wrapper.addClass("dlp-mv-page");
			list.page.clear_primary_action();
			this.controls();
			this.scroll = elem("div", undefined, "dlp-mv-scroll");
			this.scroll.tabIndex = 0;
			this.scroll.setAttribute("aria-label", t("Stock movements"));
			this.footer = elem("div", undefined, "dlp-mv-footer");
			this.live = elem("span");
			this.live.setAttribute("role", "status");
			this.previous = button("Previous", () =>
				this.update(
					{ start: Math.max(0, this.state.start - this.state.page_length) },
					false
				)
			);
			this.next = button("Next", () =>
				this.update({ start: this.state.start + this.state.page_length }, false)
			);
			this.footer.append(this.live, this.previous, this.next);
			this.host.append(this.scroll, this.footer);
		}

		controls() {
			const commands = elem("div", undefined, "dlp-mv-bar");
			if (this.list.can_create) {
				for (const [k, label] of [
					["in", "New receipt"],
					["out", "New issue"],
					["move", "New transfer"],
				]) {
					commands.append(button(label, () => newEntry(k, this.state.company)));
				}
				commands.append(button("Other types", () => frappe.new_doc(model), "btn-link"));
			}
			const views = elem("div", undefined, "dlp-mv-bar"),
				tabs = elem("div", undefined, "dlp-mv-tabs");
			for (const [v, label] of statusTabs) {
				const b = button(label, () => this.update({ status: v }));
				tabs.append(b);
				this.tabs.set(v, b);
			}
			const modes = elem("div", undefined, "dlp-mv-tabs");
			for (const [v, label] of [
				["lines", "Movement details"],
				["docs", "By document"],
			]) {
				const b = button(label, () => this.update({ mode: v }));
				modes.append(b);
				this.modes.set(v, b);
			}
			views.append(modes, tabs);
			const filters = elem("div", undefined, "dlp-mv-filters"),
				more = elem("div", undefined, "dlp-mv-filters");
			const search = this.field(filters, "search", "Search", "search");
			search.placeholder = t("Item, model, document or location");
			this.link(filters, "warehouse", "Warehouse", "Warehouse");
			this.field(filters, "kind", "Movement type", [
				["", "All types"],
				["in", "Receipts"],
				["out", "Issues"],
				["move", "Transfers"],
				["other", "Other"],
			]);
			const advanced = button("More filters", () => {
				more.hidden = !more.hidden;
				advanced.setAttribute("aria-expanded", String(!more.hidden));
			});
			advanced.setAttribute("aria-expanded", "false");
			more.hidden = true;
			filters.append(
				advanced,
				button("Clear filters", () => this.clear(), "btn-link")
			);
			this.field(more, "start_date", "Movement date from", "date");
			this.field(more, "end_date", "Movement date to", "date");
			this.field(more, "origin", "Document origin", [
				["", "All origins"],
				["direct", "Warehouse entry"],
				["request", "Material request"],
				["mes", "MES receipt"],
				["other", "Other"],
			]);
			this.link(more, "company", "Company", "Company");
			this.host.append(commands, views, filters, more);
		}

		field(parent, key, label, config) {
			const box = elem("label", undefined, "dlp-mv-field"),
				select = Array.isArray(config);
			const input = elem(select ? "select" : "input", undefined, "form-control input-xs");
			if (select) for (const [v, s] of config) input.add(option(v, s));
			else input.type = config;
			input.dataset.field = key;
			input.addEventListener(config === "search" ? "input" : "change", () => {
				this.state[key] = input.value.trim();
				if (config === "search") {
					clearTimeout(this.timer);
					this.timer = setTimeout(() => this.update({}), 260);
				} else this.update({});
			});
			box.append(elem("span", t(label)), input);
			parent.append(box);
			this.inputs[key] = input;
			return input;
		}

		link(parent, key, label, dt) {
			const slot = elem("div", undefined, "dlp-mv-field");
			parent.append(slot);
			const control = frappe.ui.form.make_control({
				parent: $(slot),
				render_input: true,
				df: {
					fieldtype: "Link",
					options: dt,
					fieldname: key,
					label: t(label),
					only_select: 1,
					get_query: () =>
						key === "warehouse" && this.state.company
							? { filters: { company: this.state.company } }
							: {},
					change: () => {
						if (this.clearing) return;
						this.update({ [key]: control.get_value() || "" });
					},
				},
			});
			this.inputs[key] = control;
		}

		async clear() {
			this.clearing = true;
			try {
				for (const [key, field] of Object.entries(this.inputs)) {
					if (field.set_value) await field.set_value("");
					else field.value = "";
					this.state[key] = "";
				}
			} finally {
				this.clearing = false;
			}
			return this.update({ status: "" });
		}

		update(patch, reset = true) {
			Object.assign(this.state, patch);
			if (reset) this.state.start = 0;
			return this.refresh();
		}

		async refresh() {
			clearTimeout(this.timer);
			const loading = window.DLPDeskFirstLoad;
			if ((loading?.canRefresh || loading?.ownsPage)?.(this.list.parent) === false) return;
			const token = ++this.seq;
			++this.detailSeq;
			this.open = null;
			const { start_date: from, end_date: to } = this.state;
			this.inputs.end_date.setAttribute(
				"aria-invalid",
				String(Boolean(from && to && from > to))
			);
			if (from && to && from > to) {
				this.message("End date must not precede start date");
				return;
			}
			this.host.setAttribute("aria-busy", "true");
			const load = window.DLPDeskFirstLoad?.track(model, () => this.refresh());
			try {
				const { message: page } = await frappe.call({
					method: api + "get_page",
					args: { ...this.state },
					silent: true,
				});
				if (token !== this.seq) return;
				if (!page.records.length && this.state.start && this.state.start >= page.total)
					return this.update(
						{
							start: Math.max(
								0,
								Math.floor((page.total - 1) / this.state.page_length) *
									this.state.page_length
							),
						},
						false
					);
				this.render(page);
				load?.ready();
			} catch (error) {
				if (token !== this.seq) return;
				this.message("Cannot load movements. Refresh to retry.");
				load?.fail(error);
			} finally {
				if (token === this.seq) this.host.setAttribute("aria-busy", "false");
			}
		}

		message(label) {
			this.scroll.replaceChildren(elem("p", t(label), "dlp-mv-message"));
			this.live.textContent = "";
			this.previous.disabled = this.next.disabled = true;
			this.host.setAttribute("aria-busy", "false");
		}

		render({ records, counts, total }) {
			for (const [v, label] of statusTabs) {
				const b = this.tabs.get(v),
					n = v ? counts[v] || 0 : Object.values(counts).reduce((s, x) => s + x, 0);
				b.textContent = t(label) + " · " + numeral.format(n);
				b.setAttribute("aria-pressed", String(this.state.status === v));
			}
			for (const [v, b] of this.modes)
				b.setAttribute("aria-pressed", String(this.state.mode === v));
			const keys = columns(
					records.flatMap((d) => d.rows),
					this.state.mode
				),
				tbl = table(keys);
			for (const doc of records) {
				const tr = tbl.tBodies[0].insertRow();
				drawCells(
					tr,
					keys,
					doc,
					(cell) => {
						const b = button(
							"Details",
							() => this.expand(tr, b, doc, keys.length),
							"btn-default dlp-mv-detail"
						);
						b.setAttribute("aria-expanded", "false");
						cell.append(b);
						if (doc.docstatus === 0)
							cell.append(button("Process", () => openEntry(doc.name), "btn-link"));
					},
					this.state.mode === "docs"
				);
			}
			this.scroll.replaceChildren(
				records.length ? tbl : elem("p", t("No matching movements"), "dlp-mv-message")
			);
			this.previous.disabled = !this.state.start;
			this.next.disabled = this.state.start + records.length >= total;
			this.live.textContent =
				(total
					? this.state.start + 1 + "–" + (this.state.start + records.length) + " / "
					: "") +
				total +
				" " +
				t(this.state.mode === "docs" ? "documents" : "item lines") +
				(this.state.mode === "docs" && (this.state.search || this.state.warehouse)
					? " · " + t("Quantities are document totals")
					: "");
		}

		async expand(tr, b, doc, span) {
			const same = this.open?.button === b,
				seq = ++this.detailSeq;
			if (this.open) {
				this.open.row.remove();
				this.open.button.setAttribute("aria-expanded", "false");
				this.open.button.textContent = t("Details");
				this.open = null;
			}
			if (same) return;
			const row = tr.parentElement.insertRow(tr.sectionRowIndex + 1),
				cell = row.insertCell();
			cell.colSpan = span;
			cell.className = "dlp-mv-expanded";
			cell.textContent = t("Loading");
			b.setAttribute("aria-expanded", "true");
			b.textContent = t("Collapse");
			this.open = { button: b, row };
			try {
				const detail = await frappe.xcall(api + "get_detail", { name: doc.name }, "GET", {
					silent: true,
				});
				if (this.detailSeq !== seq) return;
				const header = elem("div", undefined, "dlp-mv-bar");
				header.append(
					elem("strong", t("Item lines") + " · " + detail.name),
					button("Open document", () => openEntry(detail.name))
				);
				const keys = columns(detail.rows, "lines", true),
					tbl = table(keys);
				for (const r of detail.rows) {
					const line = tbl.tBodies[0].insertRow();
					if (this.state.mode === "lines" && r.idx === doc.rows[0].idx)
						line.classList.add("dlp-mv-hit");
					drawCells(line, keys, { rows: [r] });
				}
				cell.replaceChildren(header, movementInfo(detail), tbl);
				this.references(cell, detail, seq);
			} catch {
				if (this.detailSeq === seq)
					cell.textContent = t("Cannot load movements. Refresh to retry.");
			}
		}

		references(cell, doc, seq) {
			const r = doc.references,
				details = elem("details");
			details.append(elem("summary", t("Linked documents")));
			for (const [k, label] of [
				["requests", "Material request"],
				["work", "Work order"],
				["mes", "MES receipt number"],
			]) {
				const v = Array.isArray(r[k]) ? r[k].join(", ") : r[k];
				if (v) details.append(elem("div", t(label) + ": " + v));
			}
			if (r.mes_receipt) {
				const state = elem("div");
				details.append(state);
				const set = (v) => {
					state.textContent = t("MES callback") + ": " + t(v);
				};
				set(doc.docstatus === 0 ? "Awaiting submission" : "Loading");
				if (doc.docstatus !== 0)
					details.addEventListener("toggle", async () => {
						if (!details.open || details.dataset.loaded) return;
						details.dataset.loaded = "1";
						try {
							const data = await frappe.xcall(
								"mes_integration.mes_integration.stock_entry.get_mes_receipt_callback_statuses",
								{ stock_entry_names: [doc.name] },
								"POST",
								{ silent: true }
							);
							if (seq === this.detailSeq) set(data?.[doc.name] || "No Record");
						} catch {
							delete details.dataset.loaded;
							if (seq === this.detailSeq) set("Unavailable");
						}
					});
			}
			if (details.children.length > 1) cell.append(details);
		}
	}

	// Keep native saved filters, exports and integration-specific views accessible.
	// The previous list controller is mounted only in standard mode, never underneath this workspace.
	const settings = frappe.listview_settings[model] || (frappe.listview_settings[model] = {});
	const original = settings.onload,
		nativeKey = "dlp-stock-movement-standard";
	const hasRouteFilters = () =>
		Object.keys(frappe.route_options || {}).length > 0 || Boolean(location.search);
	function returnToWorkspace() {
		sessionStorage.removeItem(nativeKey);
		location.assign(frappe.router.make_url([frappe.router.slug(model)]));
	}
	function useStandardList(list) {
		const result = original?.call(settings, list);
		if (list.view_name !== "List") return result;
		list.page.add_inner_button(t("Stock movements"), returnToWorkspace);
		const before = list.before_refresh;
		let first = true;
		list.before_refresh = function () {
			if (window.DLPDeskFirstLoad?.ownsPage(list.parent) === false) return;
			if (!first && !hasRouteFilters() && !sessionStorage.getItem(nativeKey))
				return returnToWorkspace();
			first = false;
			return before.call(this);
		};
		window.DLPDeskFirstLoad?.watchNativeList(list);
		return result;
	}
	settings.onload = function (list) {
		// The delivery menu has its own native ListView, not the all-movements workspace.
		if (
			window.CustomFiltersMenuTabs?.get(frappe.get_route())?.filters.purpose ===
			"Subcontracting Delivery"
		) {
			return original?.call(settings, list);
		}
		if (list.view_name !== "List" || sessionStorage.getItem(nativeKey) || hasRouteFilters()) {
			return useStandardList(list);
		}
		const ws = new MovementWorkspace(list);
		const before = list.before_refresh,
			refresh = list.refresh;
		list.before_refresh = function () {
			if (window.DLPDeskFirstLoad?.ownsPage(list.parent) === false) return;
			// A link from another document may open an already cached ListView with filters.
			if (hasRouteFilters()) {
				ws.host.remove();
				list.page.wrapper.removeClass("dlp-mv-page");
				list.refresh = refresh;
				list.before_refresh = before;
				list.set_primary_action();
				useStandardList(list);
				return list.before_refresh();
			}
			return before.call(list);
		};
		list.refresh = () => ws.refresh();
		list.page.add_menu_item(t("Standard list"), () => {
			sessionStorage.setItem(nativeKey, "1");
			location.reload();
		});
	};
})();
