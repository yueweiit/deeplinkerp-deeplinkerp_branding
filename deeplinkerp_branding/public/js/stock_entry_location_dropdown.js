(() => {
	"use strict";

	const t = (key) => __(key, null, "Stock movement");

	class StockEntryLocationDropdown {
		open(anchor, { label, placeholder, fieldname, active, load, select }) {
			this.session?.close();
			const editor = document.createElement("div");
			editor.className = "dlp-mv-location-editor";
			// Frappe refreshes the display HTML after item details arrive. Keep the input in the same
			// column but outside that HTML so a background refresh cannot close or clear the search.
			const display = anchor.closest(".static-area");
			const column = display?.parentElement;
			(display || anchor).before(editor);
			if (column) column.classList.add("dlp-mv-location-editing");
			else anchor.hidden = true;
			const control = frappe.ui.form.make_control({
				parent: editor,
				only_input: true,
				render_input: true,
				df: { fieldtype: "Autocomplete", fieldname, label, max_items: 16 },
			});
			const { input, awesomplete } = control;
			input.setAttribute("aria-label", label);
			input.setAttribute("aria-autocomplete", "list");
			input.setAttribute("aria-controls", awesomplete.ul.id);
			input.placeholder = t("Loading");
			input.setAttribute("aria-busy", "true");

			// Move only the suggestions outside the horizontally scrolling grid.
			const menu = document.createElement("div");
			menu.className = "awesomplete dlp-mv-location-menu";
			menu.append(awesomplete.ul);
			document.body.append(menu);
			awesomplete.item = (option, _query, index) => {
				const li = document.createElement("li");
				li.id = `${awesomplete.ul.id}_item_${index}`;
				li.setAttribute("role", "option");
				li.setAttribute("aria-selected", "false");
				li.textContent = option.label;
				return li;
			};

			const events = new AbortController();
			const { signal } = events;
			const current = () => this.session === session && editor.isConnected && active();
			const observer = new MutationObserver(() => {
				if (!current()) close();
			});
			let choices;
			const focusTrigger = () => {
				(display ? display.querySelector("[data-dlp-location-field]") : anchor)?.focus({
					preventScroll: true,
				});
			};
			const close = (restoreFocus = false) => {
				if (signal.aborted) return;
				events.abort();
				observer.disconnect();
				this.session = null;
				awesomplete.destroy();
				menu.remove();
				$(editor).remove();
				if (column) column.classList.remove("dlp-mv-location-editing");
				else anchor.hidden = false;
				if (restoreFocus) focusTrigger();
			};
			const session = (this.session = { close });
			observer.observe(document.body, { childList: true, subtree: true });

			const grid = input.closest(".grid-field");
			const openedAt = performance.now();
			let tabbing = false;
			input.addEventListener(
				"blur",
				(event) => {
					// Grid Add Row schedules focus on the item field after the row is visible.
					const item = event.relatedTarget?.matches('input[data-fieldname="item_code"]');
					if (
						!tabbing &&
						item &&
						grid?.contains(event.relatedTarget) &&
						performance.now() - openedAt < 180
					) {
						queueMicrotask(() => {
							if (current()) input.focus({ preventScroll: true });
						});
					} else close();
				},
				{ signal }
			);
			document.addEventListener(
				"pointerdown",
				(event) => {
					if (!editor.contains(event.target) && !menu.contains(event.target)) close();
				},
				{ capture: true, signal }
			);
			input.addEventListener(
				"keydown",
				(event) => {
					if (event.isComposing) event.stopImmediatePropagation();
					if (event.key === "Tab") tabbing = true;
				},
				{ capture: true, signal }
			);
			editor.addEventListener("click", (event) => event.stopPropagation(), { signal });
			// Search text is not a grid clipboard import. The inactive location cells still support it.
			editor.addEventListener("paste", (event) => event.stopPropagation(), { signal });
			editor.addEventListener(
				"keydown",
				(event) => {
					if (
						!["Enter", "Escape", "ArrowUp", "ArrowDown"].includes(event.key) ||
						event.isComposing
					)
						return;
					event.preventDefault();
					event.stopPropagation();
					if (event.key === "Escape") close(true);
				},
				{ signal }
			);
			input.addEventListener(
				"awesomplete-select",
				async (event) => {
					event.preventDefault();
					event.originalEvent?.stopPropagation();
					const value = event.text.value;
					if (!current() || !choices?.has(value)) return;
					close(true);
					try {
						await select(value);
					} catch {
						frappe.show_alert({
							message: t("Could not set warehouse or location"),
							indicator: "red",
						});
					}
					if (!this.session && document.activeElement === document.body) focusTrigger();
				},
				{ signal }
			);
			const reposition = (event) => {
				if (!current()) {
					close();
					return;
				}
				if (!(event.target instanceof Node && menu.contains(event.target)))
					positionMenu(menu, input);
			};
			input.addEventListener("awesomplete-open", reposition, { signal });
			window.addEventListener("scroll", reposition, { capture: true, signal });
			window.addEventListener("resize", reposition, { signal });
			input.focus({ preventScroll: true });

			return load()
				.then((options) => {
					if (!current()) return;
					choices = new Set(options.map(({ value }) => value));
					input.removeAttribute("aria-busy");
					input.placeholder = placeholder;
					control.set_data(options);
					if (!options.length) close(true);
				})
				.catch(() => {
					if (!current()) return;
					close(true);
					frappe.show_alert({ message: t("Cannot load warehouses"), indicator: "red" });
				});
		}
	}

	function positionMenu(menu, input) {
		const box = input.getBoundingClientRect();
		const viewport = document.documentElement;
		const grid = input.closest(".form-grid-container")?.getBoundingClientRect();
		const right = Math.min(viewport.clientWidth, grid?.right ?? Infinity);
		const left = Math.max(0, grid?.left ?? 0);
		const bottom = Math.min(viewport.clientHeight, grid?.bottom ?? Infinity);
		const top = Math.max(0, grid?.top ?? 0);
		const list = menu.firstElementChild;
		menu.style.visibility =
			box.right <= left ||
			box.left >= right ||
			box.bottom <= top ||
			box.top >= bottom ||
			!box.width
				? "hidden"
				: "visible";
		if (list.hidden) return;
		const margin = 8;
		const width = Math.min(Math.max(box.width, 260), viewport.clientWidth - 2 * margin);
		menu.style.width = `${width}px`;
		const below = viewport.clientHeight - (box.bottom + margin);
		const above = box.top - margin;
		const flip = below < Math.min(250, list.scrollHeight) && above > below;
		const height = Math.min(300, Math.max(0, flip ? above : below));
		menu.style.left = `${Math.max(
			margin,
			Math.min(Math.max(box.left, left), viewport.clientWidth - width - margin)
		)}px`;
		menu.style.top = `${flip ? box.top : box.bottom}px`;
		list.style.top = flip ? "auto" : "0";
		list.style.bottom = flip ? "0" : "auto";
		list.style.maxHeight = `${height}px`;
	}

	frappe.provide("frappe.deeplinkerp");
	frappe.deeplinkerp.StockEntryLocationDropdown = StockEntryLocationDropdown;
})();
