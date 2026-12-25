/* global frappe, __, VTable, $ */
window.DeepLinkLogistics.packing = function ({
	record,
	rows,
	native,
	packing,
	goodsFields,
	templateFields,
	request,
	panel,
	imageURL,
	viewImages,
	finish,
}) {
	const cargo = !!record,
		readOnly = cargo && !record.sheet_ref;
	const preview = !packing.enabled;
	const context = !cargo && rows.some((r) => r.context);
	const hasGuides = !cargo && rows.some((r) => r.sheet_ref?.batch);
	const dates = cargo ? {} : packing.dates || {};
	const es = frappe.boot.lang?.startsWith("es");
	const warning = "临时编辑仅支持复制到 Excel，关闭后不保留";
	const esc = (v) => frappe.utils.escape_html(String(v ?? "")),
		tr = (v) => esc(__(v));
	const header = { ...templateFields, tracking: "运单号 / 柜号", status: "跟进状态" };
	const keys = cargo
		? [
				"box",
				"box_kg",
				"code",
				"name",
				"spec",
				"qty",
				"unit",
				"order_ref",
				"spanish",
				"receiver",
				"project",
				"department",
				"weight",
				"memo",
		  ]
		: ["tracking", ...packing.headers];
	const widths = {
		status: 116,
		box: 96,
		box_kg: 130,
		tracking: 172,
		name: 150,
		spec: 178,
		qty: 95,
		unit: 80,
		order_ref: 158,
		memo: 240,
		spanish: 180,
		destination: 240,
	};
	const fields = keys.map((k) => ({
		field: k,
		title: __((cargo ? goodsFields : header)[k] || k),
		width: widths[k] || 145,
	}));
	const dateKeys = keys.filter((k) => Object.hasOwn(dates, k));
	// These are calendar days. UTC conversion would shift midnight in China or Mexico.
	function dateValue(value) {
		if (value instanceof Date) return value;
		const s = String(value ?? "").trim();
		if (/^\d{5}$/.test(s) && +s > 35000 && +s < 60000)
			return new Date(1899, 11, 30 + Number(s));
		let parts;
		if (/^20\d{6}$/.test(s)) parts = [s.slice(0, 4), s.slice(4, 6), s.slice(6)];
		else if (/^20\d\d[-/.]\d{1,2}[-/.]\d{1,2}$/.test(s)) parts = s.split(/[-/.]/);
		else if (/^\d{1,2}[-/.]\d{1,2}$/.test(s)) {
			const [a, b] = s.split(/[-/.]/);
			parts = [dates.departed_on.slice(0, 4), es ? b : a, es ? a : b];
		} else if (es && /^\d{1,2}\/\d{1,2}\/20\d\d$/.test(s)) parts = s.split("/").reverse();
		else return null;
		const [year, month, day] = parts.map(Number);
		const d = new Date(year, month - 1, day);
		return d.getFullYear() === year && d.getMonth() === month - 1 && d.getDate() === day
			? d
			: null;
	}
	function dateText(value) {
		if (!(value instanceof Date)) return String(value ?? "").trim();
		const two = (n) => String(n).padStart(2, "0");
		return `${value.getFullYear()}-${two(value.getMonth() + 1)}-${two(value.getDate())}`;
	}
	// Check the final row once, including when both actual dates are pasted together.
	function checkDates(row, change, report = message) {
		const fail = (k, reason) => {
			const label = (es ? "Fila " + row : "第 " + row + " 行") + " · " + __(header[k] || k);
			report(label + " · " + reason);
			return false;
		};
		for (const k of dateKeys) {
			if (!change[k]) continue;
			const date = dateValue(change[k]);
			if (!date)
				return fail(k, es ? "Fecha inválida (AAAA-MM-DD)" : "日期无效，请填写 YYYY-MM-DD");
			change[k] = dateText(date);
			if (dates[k] && change[k] > dates[k])
				return fail(k, es ? "La fecha real no puede ser futura" : "实际日期不能晚于今天");
		}
		if ("departed_on" in change || "delivered_on" in change) {
			const { departed_on, delivered_on } = { ...idAt(row), ...change };
			if (departed_on && delivered_on && departed_on > delivered_on)
				return fail(
					"delivered_on" in change ? "delivered_on" : "departed_on",
					es
						? "La llegada no puede ser anterior a la salida"
						: "实际到厂不能早于实际发货"
				);
		}
		return true;
	}
	function addressLines(value) {
		return String(value ?? "")
			.replace(/^[\s"]+|[\s"]+$/g, "")
			.split(/[\r\n]+/)
			.map((s) => s.trim())
			.filter(Boolean);
	}
	function ledgerValue(key, value) {
		if (key !== "destination")
			return typeof value === "string" ? value.replace(/[\r\n]+/g, " ") : value;
		const lines = addressLines(value);
		return (
			lines
				.map((line) =>
					line.replace(
						/^(?:nombre de (?:la )?empresa|direcci[oó]n|墨西哥工厂地址\d*|收货地址)\s*[:：]\s*/i,
						""
					)
				)
				.filter(Boolean)
				.join(" · ") || lines.join(" ")
		);
	}
	const allRows = cargo
		? record.goods
		: rows.map((r) => ({
				...r.fields,
				images: r.images || [],
				tracking: r.tracking || "",
				context: r.context,
				status: r.status,
		  }));
	let lines = allRows.map((r, i) => ({ ...r, id: i })),
		counter = lines.length;
	const selected = new Set();
	let table,
		view,
		dirty = false,
		busy = false,
		closed = false,
		truncated = false;
	const undo = [];
	const el = (k) => panel.querySelector('[data-key="' + k + '"]');
	const btn = (k, t) =>
		`<button type="button" class="btn btn-default btn-sm" data-key="${k}">${tr(t)}</button>`;
	const original = record?.fields || {};
	panel.innerHTML = `<div class="ln-sheet">
  ${
		preview || record?.repack
			? `<div class="ln-sheet-warning">${tr(
					preview ? warning : "原物流单的物料已变化，请核对后重新装箱"
			  )}</div>`
			: ""
  }
  <div class="ln-sheet-status"><span><b>${
		cargo ? tr("装箱明细") + " · " + esc(record.tracking || record.label) : tr("编辑本页")
  }</b> · ${
		cargo
			? tr(native ? "采购及数量沿用原物流单，仅编辑装箱" : "原表") +
			  " · " +
			  tr("箱数") +
			  " " +
			  esc(original.boxes || "–") +
			  " · " +
			  tr("毛重 (kg)") +
			  " " +
			  esc(original.gross_kg || "–")
			: hasGuides
			? frappe.boot.lang?.startsWith("es")
				? "Doble clic para editar. Las celdas grises son de solo lectura. Los cambios se guardan en el ERP, no en DingTalk."
				: "双击编辑，灰色格只读。修改保存在 ERP，不回写钉钉。"
			: tr("每行对应一票。只更新跟进信息，保留 Excel 原文。")
	}</span><strong data-key="totals"></strong></div>
  <div class="ln-sheet-actions" data-key="actions"><div>
   ${
		cargo && !readOnly
			? `<span data-key="count"></span>${btn("pack", "装入同一箱")}${btn(
					"unpack",
					"拆至新箱"
			  )}${btn("weigh", "修改箱重")}${
					native ? "" : btn("add", "添加行") + btn("delete", "删除选中行")
			  }`
			: ""
   }
   ${readOnly ? "" : btn("undo", "撤销")}
  </div><div>
  ${
		cargo
			? `<label><input type="checkbox" checked data-key="merged">${tr(
					"合并同箱单元格"
			  )}</label>
  <select class="form-control input-sm" data-key="sort" aria-label="${tr(
		"箱内排序"
  )}"><option value="">${tr("原始顺序")}</option><option value="qty">${tr(
					"箱内数量从高到低"
			  )}</option><option value="code">${tr("箱内按编码排列")}</option></select>`
			: ""
  }
  <select class="form-control input-sm" data-key="size" aria-label="${tr(
		"行高"
  )}"><option value="42">${tr("标准")}</option><option value="34">${tr(
		"紧凑"
	)}</option><option value="54">${tr("宽松")}</option></select>
  ${
		!readOnly && !preview
			? btn("add-photo", "添加图片") +
			  `<input data-key="picker" type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden>`
			: ""
  }${!readOnly ? btn("paste", "粘贴数据") : ""}${btn("copy", "复制到 Excel")}
  ${!readOnly && !preview ? btn("save", "保存") : ""}${btn("exit", readOnly ? "收起" : "退出编辑")}
  </div></div>
  <form data-key="tools" class="ln-sheet-tools" hidden></form>
  <div data-key="grid" class="ln-sheet-grid"></div>
  <div class="ln-sheet-status"><span>${tr(
		readOnly
			? "只读"
			: native
			? "勾选行装箱，也可粘贴图片、箱号和整箱毛重。"
			: preview
			? "双击编辑，选中起始格后粘贴。Tab 换列。"
			: "选中单元格粘贴表格或图片，双击编辑，Ctrl / ⌘ + S 保存。"
  )} ${
		dateKeys.length
			? es
				? "Doble clic para el calendario. Ctrl / ⌘ + ; para hoy."
				: "双击日期选日历，Ctrl / ⌘ + ; 填今天。"
			: ""
	} ${
		es
			? "Usa la rueda sobre el encabezado para desplazarte a los lados."
			: "在表头滚动鼠标滚轮可左右移动。"
	}</span>
  <strong data-key="note" role="status"></strong></div>
 </div>`;
	const note = (msg) => {
		el("note").textContent = msg;
	};
	const message = (msg) => frappe.show_alert({ message: __(msg), indicator: "orange" });
	const editable = (r, k) => {
		if (readOnly || native) return false;
		if (cargo) return !["box", "box_kg"].includes(k);
		const ref = rows[r.id].sheet_ref;
		return !!ref && (k !== "images" || !ref.batch);
	};
	const firstField = native || (!cargo && rows[0]?.sheet_ref?.batch) ? 0 : cargo ? 2 : 1;
	const idAt = (i) => view[i - 1];
	const boxOf = (r) => (r.box || "").trim();
	const numeric = (v) => Number(String(v || "0").replace(",", "."));
	const kilos = (n) =>
		Number(n.toFixed(6)).toLocaleString(undefined, {
			maximumFractionDigits: 6,
			minimumFractionDigits: 1,
		});
	const blank = () => ({ id: counter++ });
	const uploads = new Map();
	const photoColumn = cargo && !readOnly ? 2 : 1;
	const offset = photoColumn + 1 + Number(context);
	let nextPhoto = 0;
	const photoURL = (id, thumb = false) => uploads.get(id)?.url || imageURL(id, thumb);
	function canAttach(row) {
		return row && !readOnly && !preview && (cargo || editable(row, "images"));
	}
	function addImages(row, files) {
		if (!files.length) return;
		if (!canAttach(row)) return message("请先选中可编辑的行");
		if (files.some((f) => !/^image\/(png|jpeg|webp|gif)$/i.test(f.type)))
			return message("请选择有效的 PNG、JPEG、WebP 或 GIF 图片");
		table.completeEditCell();
		remember();
		const ids = files.map((file) => {
			const id = "upload-" + ++nextPhoto;
			uploads.set(id, { file, url: URL.createObjectURL(file) });
			return id;
		});
		row.images = [...(row.images || []), ...ids];
		draw();
		table.selectCell(photoColumn, view.indexOf(row) + 1);
		note(__("第 {0} 行共 {1} 张图片，保存后上传", [view.indexOf(row) + 1, row.images.length]));
	}
	function openPhotos(r) {
		if (!r?.images?.length) return;
		viewImages(
			r.images,
			photoURL,
			canAttach(r)
				? (index) => {
						remember();
						r.images = r.images.filter((_, i) => i !== index);
						draw();
						table.selectCell(photoColumn, view.indexOf(r) + 1);
				  }
				: null
		);
	}
	if (el("add-photo")) {
		const picker = el("picker");
		el("add-photo").onclick = () => {
			const row = view[range()?.y ?? 0];
			if (!canAttach(row)) return message("请先选中可编辑的行");
			picker.value = "";
			picker.onchange = () => addImages(row, Array.from(picker.files));
			picker.click();
		};
	}
	async function submit(changes) {
		const pending = new Set();
		for (const change of changes)
			for (const row of [change, ...(change.goods || [])]) {
				for (const id of row.images || []) if (uploads.has(id)) pending.add(id);
			}
		const payload = JSON.stringify(changes);
		if (!pending.size) return request("_packing.save", { changes: payload }, "POST");
		const body = new FormData();
		body.append("changes", payload);
		for (const id of pending) body.append(id, uploads.get(id).file);
		const res = await fetch(
			"/api/method/deeplinkerp_branding.services.logistics_packing.save",
			{
				method: "POST",
				headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
				body,
			}
		);
		const result = await res.json().catch(() => ({}));
		if (!res.ok || result.message !== changes.length) {
			let reason = __(
				res.status === 413 ? "图片过大，请分批保存" : "保存失败，请核对图片和表格后重试"
			);
			if (result._server_messages) {
				const last = JSON.parse(result._server_messages).at(-1);
				reason = (typeof last === "string" ? JSON.parse(last) : last)?.message || reason;
			}
			throw new Error(reason);
		}
		return result.message;
	}
	function stats() {
		if (cargo) {
			const weights = new Map(),
				used = new Set();
			let pending = 0;
			for (const r of lines) {
				if (!boxOf(r)) {
					pending++;
					continue;
				}
				const kg = numeric(r.box_kg);
				if (kg > 0) weights.set(boxOf(r), kg);
				used.add(boxOf(r));
			}
			const total = [...weights.values()].reduce((a, b) => a + b, 0);
			el("totals").textContent = __("已装 {0} 箱 · {1} 行物料 · {2} kg · {3} 行待装箱", [
				used.size,
				lines.length,
				kilos(total),
				pending,
			]);
			if (!readOnly) {
				el("count").textContent = __("已选 {0} 行", [selected.size]);
				const picked = new Set(lines.filter((r) => selected.has(r.id)).map(boxOf));
				el("pack").disabled = el("unpack").disabled = !selected.size;
				el("weigh").disabled = picked.size !== 1 || picked.has("");
				if (!native) el("delete").disabled = !selected.size;
			}
		} else el("totals").textContent = __("共 {0} 行", [lines.length]);
		if (!readOnly) el("undo").disabled = !undo.length;
		note(
			dirty
				? __(preview ? warning : "有未保存的修改")
				: record?.edited
				? record.editor + " · " + record.edited.split(".")[0]
				: readOnly
				? __("只读")
				: ""
		);
	}
	function remember() {
		undo.push(lines.map((r) => ({ ...r })));
		if (undo.length > 20) {
			undo.shift();
			truncated = true;
		}
		dirty = true;
	}
	function revert() {
		if (!undo.length) return;
		lines = undo.pop();
		selected.clear();
		dirty = truncated || !!undo.length;
		draw(true);
	}
	const textEditor = new VTable.editors.InputEditor();
	const stateEditor = new VTable.editors.ListEditor({
		values: packing.states.map((s) => __(s)),
	});
	class AddressEditor extends VTable.editors.TextAreaEditor {
		adjustPosition(rect) {
			const width = Math.min(410, this.container.clientWidth - 4);
			const height = Math.min(160, this.container.clientHeight - 4);
			super.adjustPosition({
				width,
				height,
				left: Math.min(rect.left, this.container.clientWidth - width - 2),
				top: Math.min(rect.top, this.container.clientHeight - height - 2),
			});
			this.element.className = "ln-address-editor";
			this.element.setAttribute("aria-label", __(header.destination));
		}
	}
	let invalidDate = false;
	class LedgerDateEditor extends VTable.editors.InputEditor {
		onStart(ctx) {
			super.onStart({ ...ctx, value: dateText(ctx.value) });
			const field = fields[ctx.col - offset];
			this.element.setAttribute("aria-label", field.title);
			this.element.style.textAlign = "right";
			this.element.placeholder = "YYYY-MM-DD";
			this.element.select();
			if (ctx.table.editorManager.beginTriggerEditCellMode !== "doubleclick") return;
			const initial = dateValue(ctx.value);
			const today = dateValue(dates.departed_on);
			const popup = document.createElement("div");
			this.popup = popup;
			popup.style.cssText = "position:fixed;z-index:1100";
			popup.addEventListener("mousedown", (e) => e.preventDefault());
			document.body.append(popup);
			const picker = $(popup)
				.datepicker({
					inline: true,
					language: es ? "es" : "zh",
					dateFormat: "yyyy-mm-dd",
					startDate: initial || today,
					todayButton: today,
					clearButton: true,
					minDate: new Date(2000, 0, 1),
					maxDate: dateValue(dates[field.field]) || new Date(2099, 11, 31),
					keyboardNav: false,
					toggleSelected: false,
				})
				.data("datepicker");
			this.picker = picker;
			if (initial) picker.selectDate(initial);
			picker.opts.onSelect = (value) => {
				this.setValue(value);
				queueMicrotask(() => {
					if (this.picker === picker) ctx.endEdit();
				});
			};
			const rect = this.element.getBoundingClientRect();
			const top =
				rect.bottom + popup.offsetHeight + 4 < window.innerHeight
					? rect.bottom + 4
					: rect.top - popup.offsetHeight - 4;
			popup.style.top = Math.max(0, top) + "px";
			popup.style.left =
				Math.max(0, Math.min(rect.left, window.innerWidth - popup.offsetWidth - 6)) + "px";
			this.element.oninput = () => this.closePicker();
		}
		getValue() {
			const value = super.getValue().trim();
			return dateValue(value) || value;
		}
		validateValue(value, _previous, { col, row }) {
			invalidDate = !checkDates(row, { [fields[col - offset].field]: value }, note);
			if (invalidDate) {
				this.element?.setAttribute("aria-invalid", "true");
				this.element?.select();
			}
			return !invalidDate;
		}
		isEditorElement(target) {
			return super.isEditorElement(target) || this.popup?.contains(target);
		}
		closePicker() {
			this.picker?.destroy();
			this.popup?.remove();
			this.popup = this.picker = null;
		}
		onEnd() {
			if (invalidDate) stats();
			invalidDate = false;
			this.closePicker();
			super.onEnd();
		}
	}
	const editors = { status: stateEditor, destination: new AddressEditor() };
	for (const k of dateKeys) editors[k] = new LedgerDateEditor();
	const rawStatus = (value) => packing.states.find((s) => __(s) === value) || value;
	// VTable handles the body, Shift+wheel and trackpads. A plain wheel over the
	// header or bottom rail should move columns without also moving the rows.
	el("grid").addEventListener(
		"wheel",
		(e) => {
			if (
				e.target.tagName !== "CANVAS" ||
				!e.deltaY ||
				e.deltaX ||
				e.shiftKey ||
				e.ctrlKey ||
				e.metaKey
			)
				return;
			const { width, height } = table.getDrawRange();
			if (e.offsetY >= table.getFrozenRowsHeight() && e.offsetY < height) return;
			if (table.getAllColsWidth() <= width) return;
			e.preventDefault();
			e.stopPropagation();
			const step = e.deltaMode === 1 ? 36 : e.deltaMode === 2 ? width : 1;
			table.scrollLeft += e.deltaY * step;
		},
		{ capture: true, passive: false }
	);

	function gridRecords() {
		return view.map((r, i) => ({
			...r,
			...Object.fromEntries(dateKeys.map((k) => [k, dateValue(r[k]) || r[k] || ""])),
			idx: i + 1,
			picture: r.images?.length ? photoURL(r.images[0], true) : "–",
			pick: selected.has(r.id),
			status: r.status ? __(r.status) : "",
			box: boxOf(r) || __("待装箱"),
		}));
	}
	function draw(refreshRecords = false) {
		if (closed) return;
		const top = table?.scrollTop || 0,
			left = table?.scrollLeft || 0;
		// Keep the focused grid alive during rapid paste, fill and undo.
		if (refreshRecords && !cargo) {
			view = lines;
			table.setRecords(gridRecords());
			table.scrollLeft = left;
			table.scrollTop = top;
			stats();
			return;
		}
		if (table) table.release();
		const size = +el("size").value;
		const groups = new Map();
		for (const r of lines) {
			const k = boxOf(r);
			if (!groups.has(k)) groups.set(k, groups.size);
		}
		const sort = el("sort")?.value;
		view = cargo
			? lines
					.slice()
					.sort(
						(a, b) =>
							groups.get(boxOf(a)) - groups.get(boxOf(b)) ||
							(sort === "qty"
								? numeric(b.qty) - numeric(a.qty)
								: sort === "code"
								? String(a.code || "").localeCompare(String(b.code || ""))
								: a.id - b.id)
					)
			: lines;
		const merge =
			!!el("merged")?.checked &&
			((_a, _b, { source, target }) => {
				const a = idAt(source.row),
					b = idAt(target.row);
				return !!a && !!b && !!boxOf(a) && boxOf(a) === boxOf(b);
			});
		const center = { textAlign: "center" };
		const cols = [
			{ field: "idx", title: "#", width: 44, style: { ...center, color: "#64748b" } },
		];
		if (cargo && !readOnly)
			cols.unshift({
				field: "pick",
				title: __("选"),
				width: 45,
				cellType: "checkbox",
				style: center,
			});
		cols.push({
			field: "picture",
			title: __("图片"),
			width: 72,
			cellType: ({ row }) => (idAt(row)?.images?.length ? "image" : "text"),
			keepAspectRatio: true,
			clickToPreview: false,
			style: { ...center, padding: [3, 5], color: "#8494a7", bgColor: "#f8fafc" },
		});
		if (context)
			cols.push({
				field: "context",
				width: Math.min(330, Math.max(248, Math.floor(el("grid").clientWidth * 0.28))),
				title: frappe.boot.lang?.startsWith("es")
					? "Folio / Mercancía · Ver detalle"
					: "审批号 / 货物 · 点击查看明细",
				style: {
					color: "#155aa6",
					bgColor: "#f5f8fc",
					cursor: "pointer",
					fontSize: 13,
					lineHeight: size < 42 ? 16 : 18,
					autoWrapText: true,
					lineClamp: size > 42 ? 3 : 2,
				},
			});
		for (const f of fields) {
			const k = f.field;
			const isBox = ["box", "box_kg"].includes(k);
			cols.push({
				...f,
				fieldFormat: Object.hasOwn(dates, k)
					? (r) => dateText(r[k])
					: context || k === "destination"
					? (r) => ledgerValue(k, r[k])
					: undefined,
				mergeCell: isBox && merge,
				editor: ({ row }) =>
					idAt(row) && editable(idAt(row), k) ? editors[k] || textEditor : undefined,
				style: isBox
					? { ...center, bgColor: "#eff5ff", color: "#184588", fontWeight: 600 }
					: {
							textAlign:
								Object.hasOwn(dates, k) || ["qty", "weight", "total"].includes(k)
									? "right"
									: "left",
							bgColor: ({ row }) => {
								if (!cargo && idAt(row) && !editable(idAt(row), k))
									return "#f5f6f8";
								return k === "tracking" ? "#e5f2ff" : "#fff";
							},
					  },
			});
		}
		const space =
			window.innerHeight -
			Math.max(260, Math.min(446, el("grid").getBoundingClientRect().top + 76));
		el("grid").style.height =
			Math.min(Math.max(190, space), Math.max(3, view.length) * size + 62) + "px";
		table = new VTable.ListTable(el("grid"), {
			records: gridRecords(),
			columns: cols,
			enableLineBreak: context,
			defaultRowHeight: size,
			defaultHeaderRowHeight: 44,
			frozenColCount: el("grid").clientWidth < (context ? 840 : 600) ? 1 : offset + 1,
			keyboardOptions: {
				moveFocusCellOnTab: true,
				moveFocusCellOnEnter: !cargo,
				editCellOnEnter: true,
				copySelected: false,
				pasteValueToCell: false,
			},
			editCellTrigger: ["doubleclick", "keydown"],
			theme: VTable.themes.DEFAULT.extends({
				scrollStyle: {
					horizontalVisible: "always",
					hoverOn: false,
					barToSide: true,
					width: 10,
					scrollRailColor: "#e9eef4",
					scrollSliderColor: "#8297ae",
					scrollSliderCornerRadius: 5,
				},
				defaultStyle: {
					fontFamily: "PingFang SC,Microsoft YaHei,sans-serif",
					fontSize: 14,
					padding: [0, 10],
					color: "#1b304a",
					borderColor: "#dce4ee",
					borderLineWidth: 1,
				},
				headerStyle: {
					textAlign: "center",
					bgColor: "#edf2f8",
					color: "#2e425f",
					fontWeight: 600,
					fontSize: 14,
					borderColor: "#dce4ee",
				},
				bodyStyle: {
					bgColor: "#fff",
					hover: { cellBgColor: "#eaf3ff", inlineRowBgColor: "#f7faff" },
				},
				frameStyle: { borderLineWidth: 0 },
				selectionStyle: {
					cellBgColor: "rgba(22,103,224,.09)",
					cellBorderColor: "#1b66df",
					cellBorderLineWidth: 2,
				},
			}),
		});
		if (top) table.scrollTop = top;
		if (left) table.scrollLeft = left;
		// The floating cell editor stays at its old coordinates when the canvas scrolls.
		table.on("scroll", () => table.completeEditCell());
		table.on("checkbox_state_change", ({ row, checked }) => {
			if (!idAt(row)) return;
			if (checked) selected.add(idAt(row).id);
			else selected.delete(idAt(row).id);
			stats();
		});
		table.on("change_cell_value", ({ col, row, changedValue }) => {
			const k = fields[col - offset]?.field,
				r = idAt(row);
			if (!k || !r || !editable(r, k)) return;
			const v =
				k === "status"
					? rawStatus(changedValue)
					: Object.hasOwn(dates, k)
					? dateText(changedValue)
					: String(changedValue ?? "").trim();
			const previous = String(r[k] ?? "");
			if (k === "destination" && previous.replace(/\r\n?/g, "\n").trim() === v) return;
			if (previous !== v) {
				remember();
				r[k] = v;
				stats();
			}
		});
		table.on("mouseenter_cell", ({ col, row }) => {
			if (fields[col - offset]?.field !== "destination" || !idAt(row)?.destination) return;
			table.showTooltip(col, row, {
				className: "ln-address-preview",
				content: addressLines(idAt(row).destination).join("\n"),
				referencePosition: {
					placement: "bottom",
					rect: table.getCellRangeRelativeRect({ col, row }),
				},
				appearDelay: 240,
				style: { maxWidth: 410 },
			});
		});
		table.on("click_cell", ({ col, row }) => {
			if (col === photoColumn) openPhotos(idAt(row));
			if (context && col === offset - 1) rows[idAt(row)?.id]?.showContext?.();
		});
		table.on("dblclick_cell", ({ row, col }) => {
			const r = idAt(row);
			if (
				cargo &&
				!readOnly &&
				r &&
				boxOf(r) &&
				["box", "box_kg"].includes(fields[col - offset]?.field)
			)
				pack("weigh", boxOf(r));
		});
		stats();
	}

	// Keep short actions on the same page, with the current grid selection intact.
	function openTools(title, submit, apply) {
		const form = el("tools");
		el("grid").inert = true;
		el("actions").hidden = true;
		form.hidden = false;
		form.innerHTML = `<strong>${tr(title)}</strong><div data-key="fields"></div>
			<div>${btn("cancel", apply ? "取消" : "关闭")}${
			apply
				? `<button class="btn btn-primary btn-sm" type="submit">${tr(submit)}</button>`
				: ""
		}</div>`;
		el("cancel").onclick = closeTools;
		form.onsubmit = (e) => {
			e.preventDefault();
			apply?.();
		};
		form.onkeydown = (e) => {
			if (e.key === "Escape") {
				e.preventDefault();
				closeTools();
			}
		};
		return el("fields");
	}
	function closeTools() {
		const form = el("tools");
		form.hidden = true;
		form.replaceChildren();
		form.onsubmit = null;
		el("grid").inert = false;
		el("actions").hidden = false;
	}
	function confirmInline(title, apply) {
		openTools(title, "确认", () => {
			closeTools();
			apply();
		});
		el("cancel").focus({ preventScroll: true });
	}
	function pack(action, box) {
		const chosen = lines.filter((r) => selected.has(r.id));
		const source = new Set(chosen.map(boxOf).filter(Boolean));
		const current = new Map(lines.filter(boxOf).map((r) => [boxOf(r), r.box_kg]));
		let n = 1;
		while (current.has(String(n).padStart(2, "0"))) n++;
		const next = String(n).padStart(2, "0");
		const weigh = action === "weigh";
		const root = openTools(
			{ pack: "装入同一箱", unpack: "拆至新箱", weigh: "修改箱重" }[action],
			"确认",
			() => {
				if (!dest || dest.length > 64 || (action === "unpack" && current.has(dest)))
					return message("请填写新箱号");
				const inputs = [...root.querySelectorAll("input[type=number]")];
				if (!inputs.length || inputs.some((input) => !input.reportValidity())) return;
				const updates = new Map(affected.map((id, i) => [id, inputs[i].value]));
				remember();
				for (const r of lines) {
					if (!weigh && selected.has(r.id)) r.box = dest;
					if (updates.has(boxOf(r))) r.box_kg = updates.get(boxOf(r));
				}
				selected.clear();
				closeTools();
				draw();
			}
		);
		root.innerHTML = `<div class="ln-pack-fields">
   ${
		!weigh
			? `<label>${tr(
					"目标箱号"
			  )}<input class="form-control" maxlength="64" data-target-box></label><div class="ln-pack-choices"></div>`
			: ""
   }
   <p class="text-muted">${tr(
		weigh ? "整箱重量只计算一次" : "填写重新装箱后的实际毛重，空箱会从本票移除。"
   )}</p>
   <div data-weights></div></div>`;
		let dest = box || (weigh ? [...source][0] : next);
		let affected = [];
		function weightFields() {
			affected = [dest];
			if (!weigh)
				for (const id of source)
					if (id !== dest && lines.some((r) => boxOf(r) === id && !selected.has(r.id)))
						affected.push(id);
			root.querySelector("[data-weights]").innerHTML = affected
				.map(
					(id) =>
						`<label>${tr("箱号")} ${esc(
							id
						)} · kg<input type="number" step="0.000001" min="0.000001" required class="form-control" value="${
							weigh ? esc(current.get(id)) : ""
						}"></label>`
				)
				.join("");
		}
		if (!weigh) {
			const input = root.querySelector("[data-target-box]");
			input.value = dest;
			input.oninput = () => {
				dest = input.value.trim();
				weightFields();
			};
			if (action === "pack")
				for (const id of [...current.keys(), next]) {
					const c = document.createElement("button");
					c.className = "btn btn-xs btn-default";
					c.type = "button";
					c.textContent = id === next ? __("新箱") + " " + id : id;
					c.onclick = () => {
						input.value = id;
						input.oninput();
					};
					root.querySelector(".ln-pack-choices").appendChild(c);
				}
		}
		weightFields();
		root.querySelector("input[type=number]").focus({ preventScroll: true });
	}
	function range() {
		const pos = table.getSelectedCellRanges().at(-1);

		if (!pos) return null;
		return {
			x: Math.max(0, Math.min(pos.start.col, pos.end.col) - offset),
			y: Math.max(0, Math.min(pos.start.row, pos.end.row) - 1),
			endX: Math.max(pos.start.col, pos.end.col) - offset,
			endY: Math.max(pos.start.row, pos.end.row) - 1,
		};
	}
	const quote = (value) => {
		const s = String(value ?? "").replace(/^(\s*[=+@-])/, "'$1");
		return /[\t\r\n"]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
	};
	function tsv(area) {
		const which = area ? fields.slice(area.x, area.endX + 1) : fields;
		const data = area ? view.slice(area.y, area.endY + 1) : view;
		const seen = new Set();
		const hasBoxes = cargo && view.some(boxOf);
		const result = area ? [] : [which.map((f) => f.title)];
		for (const r of data) {
			result.push(
				which.map((f) => {
					if (f.field === "box_kg" && seen.has(boxOf(r))) return "";
					if (f.field === "box" && hasBoxes && !boxOf(r)) return __("待装箱");
					return f.field === "status" ? __(r.status) : r[f.field];
				})
			);
			seen.add(boxOf(r));
		}
		return result.map((row) => row.map(quote).join("\t")).join("\r\n");
	}
	function paste(text, area) {
		if (context && area?.endX < 0) return message("请先选中可编辑的单元格");
		const raw = text.replace(/\r?\n$/, "");
		if (!raw) return false;
		// A leading empty Excel cell must not shift the values after it one column left.
		const data = frappe.utils.csv_to_array("#\t" + raw, "\t");
		data[0].shift();
		return applyCells(data, area);
	}
	function applyCells(data, area) {
		if (data.length > 2001) return message("粘贴范围超出表格，请检查起始格和列数");
		const headerIndex = data[0].map((s) =>
			fields.findIndex(
				(f) => f.title === s.trim() || (cargo ? goodsFields : header)[f.field] === s.trim()
			)
		);
		const named =
			data.length > 1 &&
			headerIndex.every((i) => i >= 0) &&
			new Set(headerIndex).size === headerIndex.length;
		if (named) data.shift();
		const x = area?.x ?? firstField,
			y = area?.y ?? 0;
		if (
			data.some((row) => row.length > (named ? headerIndex.length : fields.length - x)) ||
			y + data.length > (cargo && !native ? 2000 : view.length)
		)
			return message("粘贴范围超出表格，请检查起始格和列数");
		const patch = [];
		let lastBox = "";
		for (const [i, values] of data.entries()) {
			const r = view[i + y] || blank();
			if (!cargo && !rows[r.id].sheet_ref) return message("选区包含只读行");
			const change = {};
			for (const [j, v] of values.entries()) {
				const k = fields[named ? headerIndex[j] : x + j].field;
				const value = v.trim();
				if (native && k !== "box" && k !== "box_kg") {
					if (String(r[k] ?? "") !== value)
						return message("只可粘贴箱号和整箱毛重，请核对物料顺序");
					continue;
				}
				change[k] = k === "status" ? rawStatus(value) : value;
			}
			if (!checkDates(y + i + 1, change)) return false;
			if ("box" in change) {
				if (["待装箱", __("待装箱")].includes(change.box)) change.box = "";
				else if (!change.box && lastBox && "box_kg" in change) change.box = lastBox;
				lastBox = change.box;
				if (!("box_kg" in change) && change.box !== boxOf(r)) change.box_kg = "";
			}
			patch.push([r, change]);
		}
		// Merged Excel cells are empty after the first row. Validate the whole paste before
		// updating any material, and store one consistent weight for the entire carton.
		const edits = new Map(patch);
		const weights = new Map();
		for (const [r, change] of patch) {
			const box = change.box ?? boxOf(r),
				kg = change.box_kg;
			if (!kg) continue;
			if (!box || !(numeric(kg) > 0 && Number.isFinite(numeric(kg))))
				return message("请核对箱号及毛重");
			if (weights.has(box) && numeric(kg) !== numeric(weights.get(box)))
				return message("同箱毛重不一致，请先核对");
			weights.set(box, kg);
		}
		const existing = new Map(lines.filter((r) => r.box_kg).map((r) => [boxOf(r), r.box_kg]));
		const next = [...lines, ...patch.slice(Math.max(0, view.length - y)).map(([r]) => r)].map(
			(r) => {
				const change = edits.get(r);
				const row = change ? { ...r, ...change } : { ...r };
				const box = boxOf(row);
				if (box) row.box_kg = weights.get(box) || existing.get(box) || "";
				return row;
			}
		);
		if (table.editorManager?.editingEditor instanceof LedgerDateEditor) table.cancelEditCell();
		remember();
		lines = next;
		draw(true);
		const startRow = view.findIndex((r) => r.id === patch[0][0].id) + 1;
		table.selectCell((named ? headerIndex[0] : x) + offset, startRow);
		note(
			__(preview ? "已粘贴 {0} 行，请复制到 Excel 留存" : "已粘贴 {0} 行，请核对后保存", [
				patch.length,
			])
		);
		return true;
	}
	function clipboardTools(copy) {
		const area = range();
		const root = openTools(
			copy ? "全选并复制" : "从选中单元格开始粘贴",
			"粘贴",
			copy
				? null
				: () => {
						if (paste(input.value, area)) closeTools();
				  }
		);
		const input = document.createElement("textarea");
		input.className = "form-control";
		input.rows = 3;
		input.setAttribute("aria-label", __(copy ? "全选并复制" : "粘贴数据"));
		root.append(input);
		if (copy) {
			input.value = tsv();
			input.readOnly = true;
		}
		input.focus({ preventScroll: true });
		if (copy) input.select();
	}
	function handle(e) {
		if (closed || !table || busy || !panel.getClientRects().length) return;
		if (!panel.contains(e.target) && e.target !== document.body) return;
		const inPaste =
			e.type === "paste" &&
			e.target.matches?.("textarea:not([readonly])") &&
			!el("tools").hidden;
		if (!el("tools").hidden && !inPaste) return;
		const modifier = e.ctrlKey || e.metaKey;
		const key = e.key?.toLowerCase();
		if (e.type === "keydown" && modifier && key === "s" && !readOnly) {
			e.preventDefault();
			e.stopImmediatePropagation();
			save();
			return;
		}
		if (e.type === "paste" && !readOnly && !preview) {
			const files = Array.from(e.clipboardData.files).filter((f) =>
				f.type.startsWith("image/")
			);
			const tabular =
				/[\r\n\t]/.test(e.clipboardData.getData("text/plain")) ||
				/<table\b/i.test(e.clipboardData.getData("text/html"));
			if (files.length && !tabular) {
				e.preventDefault();
				e.stopImmediatePropagation();
				if (inPaste) closeTools();
				addImages(view[range()?.y ?? 0], files);
				return;
			}
		}
		const todayKey =
			e.type === "keydown" && modifier && (key === ";" || key === "；") && dates.departed_on;
		const editor = table.editorManager?.editingEditor;
		if (editor instanceof LedgerDateEditor) {
			// Tab starts editing immediately. Keep a pasted rectangle out of the single-line input.
			const text = e.type === "paste" && e.clipboardData.getData("text/plain");
			if (todayKey || (text && /[\t\r\n]/.test(text.replace(/\r?\n$/, "")))) {
				e.preventDefault();
				e.stopImmediatePropagation();
				if (todayKey) {
					editor.setValue(todayKey);
					table.completeEditCell();
				} else paste(text, range());
				return;
			}
		}
		// VTable focuses an invisible input on selection, even outside edit mode.
		if (
			e.target.matches?.("textarea,input:not([readonly]),select,[contenteditable=true]") &&
			!(el("grid").contains(e.target) && getComputedStyle(e.target).opacity === "0")
		)
			return;
		const area = range();
		if (
			e.type === "keydown" &&
			area?.endY >= 0 &&
			area.endX >= 0 &&
			!readOnly &&
			dateKeys.length
		) {
			const clear = !modifier && (key === "backspace" || key === "delete");
			const fill = modifier && key === "d" && area.endY > area.y;
			const columns = fields.slice(area.x, area.endX + 1);
			if (
				(todayKey || clear || fill) &&
				columns.every((f) => Object.hasOwn(dates, f.field))
			) {
				e.preventDefault();
				e.stopImmediatePropagation();
				const values = columns.map((f) =>
					fill ? view[area.y][f.field] || "" : todayKey || ""
				);
				applyCells(Array(area.endY - area.y + 1).fill(values), area);
				return;
			}
		}
		if (
			context &&
			e.type === "keydown" &&
			key === "enter" &&
			area?.endX === -1 &&
			area.endY >= 0
		) {
			e.preventDefault();
			e.stopImmediatePropagation();
			rows[view[area.y]?.id]?.showContext?.();
			return;
		}
		if (e.type === "copy" && area && area.endX >= 0) {
			e.preventDefault();
			e.stopImmediatePropagation();
			e.clipboardData.setData("text/plain", tsv(area));
		}
		if (e.type === "paste" && !readOnly) {
			e.preventDefault();
			e.stopImmediatePropagation();
			paste(e.clipboardData.getData("text/plain"), area);
		}
		if (e.type === "keydown" && modifier && key === "z" && !readOnly) {
			e.preventDefault();
			e.stopImmediatePropagation();
			revert();
		}
	}

	async function save(repack = false) {
		if (busy || readOnly || !table) return;
		if (preview) return message(warning);
		table.completeEditCell();
		if (invalidDate) return;
		await new Promise((resolve) => setTimeout(resolve, 0));
		if (!dirty || busy) {
			if (!dirty) note(__("没有可保存的改动"));
			return;
		}
		const changes = [];
		if (cargo) {
			const goods = view.map((r) => ({
				...Object.fromEntries(
					(native ? ["line", "box", "box_kg"] : keys).map((k) => [k, r[k] ?? ""])
				),
				images: r.images || [],
			}));
			if (record.repack && !repack)
				return confirmInline("确认用此次装箱替换原来的分箱记录？", () => save(true));
			changes.push({ ref: record.sheet_ref, goods, repack });
		} else {
			for (const r of lines) {
				const previous = allRows[r.id],
					ref = rows[r.id].sheet_ref;
				if (!ref) continue;
				const patch = Object.fromEntries(
					keys
						.filter((k) => (r[k] ?? "") !== (previous[k] ?? ""))
						.map((k) => [k, r[k] ?? ""])
				);
				if (Object.keys(patch).length || r.images !== previous.images)
					changes.push({ ref, fields: patch, ...(!ref.batch && { images: r.images }) });
			}
		}
		if (!changes.length) {
			return close(false);
		}
		busy = true;

		panel.inert = true;
		try {
			try {
				await submit(changes);
			} catch (error) {
				note(error?.message || __("保存失败，请核对图片和表格后重试"));
				return;
			}

			frappe.show_alert({
				message: __("已保存 {0} 票", [changes.length]),
				indicator: "green",
			});
			await close(true);
		} finally {
			panel.inert = false;
			busy = false;
		}
	}
	if (!readOnly) {
		el("undo").onclick = revert;
		if (cargo) for (const k of ["pack", "unpack", "weigh"]) el(k).onclick = () => pack(k);
		el("paste").onclick = () => clipboardTools(false);
		if (!native && cargo) {
			el("add").onclick = () => {
				remember();
				const r = blank();
				lines.push(r);
				draw();
				table.selectCell(offset + 2, view.indexOf(r) + 1);
			};
			el("delete").onclick = () => {
				if (selected.size >= lines.length) return message("请至少保留一行货物");
				remember();
				lines = lines.filter((r) => !selected.has(r.id));
				selected.clear();
				draw();
			};
		}
	}
	el("copy").onclick = async () => {
		table.completeEditCell();
		try {
			await navigator.clipboard.writeText(tsv());
			note(__("已复制，可粘贴至 Excel"));
		} catch {
			clipboardTools(true);
		}
	};
	for (const k of ["size", "merged", "sort"]) if (el(k)) el(k).onchange = () => draw();
	const events = ["paste", "copy", "keydown"];
	const leave = (e) => {
		if (dirty) {
			e.preventDefault();
			e.returnValue = "";
		}
	};
	async function close(saved) {
		closed = true;
		for (const event of events) window.removeEventListener(event, handle, true);
		window.removeEventListener("beforeunload", leave);
		// VTable 1.26 schedules prepareEdit 10 ms after selection, even after a quick Tab → save.
		await new Promise((resolve) => setTimeout(resolve, 16));
		table.release();
		for (const upload of uploads.values()) URL.revokeObjectURL(upload.url);
		return finish(saved);
	}
	el("exit").onclick = async () => {
		table.completeEditCell();
		await new Promise((resolve) => setTimeout(resolve, 0));
		if (dirty)
			return confirmInline(
				preview ? "关闭后临时修改会丢失，已复制到 Excel？" : "放弃尚未保存的修改？",
				() => close(false)
			);
		close(false);
	};
	if (el("save")) el("save").onclick = () => save();
	draw();
	if (view.length && !readOnly) table.selectCell(offset + firstField, 1);
	for (const event of events) window.addEventListener(event, handle, true);
	window.addEventListener("beforeunload", leave);
};
