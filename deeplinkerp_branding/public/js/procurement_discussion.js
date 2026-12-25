/* A single draft per open dialog. Files never leave the browser until the user sends. */
(function (root) {
	"use strict";
	if (root.DeepLinkProcurementDiscussion) return;
	const api = "deeplinkerp_branding.services.procurement_discussion.";
	const t = (zh, es) => (/^es/i.test(frappe.boot.lang || frappe.lang || "") ? es : zh);
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const image = (file) => /\.(?:png|jpe?g|gif|webp)$/i.test(file.name);
	const url = (file, note) =>
		"/api/method/" + api + "download?" + new URLSearchParams({ note, file_id: file.id });
	frappe.dom.set_style(`
	.dpt-drawer.modal { padding:0 !important; }
	.dpt-drawer.modal .modal-dialog { width:min(480px,100%); max-width:100%; margin:0 0 0 auto; }
	.dpt-drawer.modal .modal-content { display:flex; flex-direction:column; height:100dvh; max-height:100dvh; border-radius:0; }
	.dpt-drawer.modal .modal-body { flex:1; min-height:0; max-height:none; overflow:auto; padding:16px 20px; }
	.dpt-drawer.modal .modal-body > div:first-child { height:100%; }
	.dpt-drawer .modal-footer, .dpt-drawer .modal-header { flex:none; }
	.dpt-panel { display:flex; flex-direction:column; height:100%; gap:12px; }
	.dpt-panel [hidden] { display:none !important; }
	.dpt-panel [data-entries] { flex:1; min-height:72px; overflow:auto; overflow-wrap:anywhere; }
	.dpt-panel [data-filters], .dpt-panel [data-compose] { flex:none; }
	.dpt-panel [data-filters] { justify-content:space-between; padding-bottom:12px; border-bottom:1px solid var(--border-color); }
	.dpt-panel [data-compose], .dpt-panel [data-readonly] { border-top:1px solid var(--border-color); padding-top:12px; }
	.dpt-panel [data-destination] { display:block; padding-bottom:8px; overflow-wrap:anywhere; font-weight:550; }
	.dpt-panel [data-selected] { max-height:15dvh; overflow:auto; }
	.dpt-panel [data-picker] { margin-top:8px; }
	.dpt-panel [data-readonly] { justify-content:space-between; }
	.dpt-panel article { padding:12px 0; border-bottom:1px solid var(--border-color); }
	.dpt-panel article:first-child { padding-top:0; }
	.dpt-panel article p { white-space:pre-wrap; margin:6px 0 0; }
	.dpt-panel article time { margin-left:auto; color:var(--text-muted); font-size:var(--text-xs); }
	.dpt-panel .dpt-row { display:flex; flex-wrap:wrap; gap:6px 10px; align-items:center; }
	.dpt-panel select.form-control { width:auto; max-width:100%; }
	.dpt-panel textarea.form-control { height:auto; min-height:82px; resize:vertical; }
	.dpt-panel .dpt-file { display:inline-flex; align-items:center; gap:5px; padding:5px 8px; border-radius:6px; margin:6px 6px 0 0; background:var(--control-bg); overflow-wrap:anywhere; max-width:100%; color:var(--text-color); }
	.dpt-panel img { width:58px; height:44px; object-fit:contain; border-radius:4px; }
	.dpt-panel .dpt-hint { font-size:var(--text-sm); color:var(--text-muted); }
	.dpt-panel .dpt-empty { padding:16px 0; text-align:center; color:var(--text-muted); }
	`);
	root.DeepLinkProcurementDiscussion = async function (
		kind,
		name,
		initial,
		service = false,
		fromBadge = false
	) {
		const steps = new Map(root.DeepLinkPurchaseTrack(t, esc).labels(service));
		const dialog = new frappe.ui.Dialog({
			title: t("流程评论", "Comentarios del proceso"),
			fields: [],
			primary_action_label: t("发送", "Enviar"),
			primary_action: send,
		});
		dialog.$wrapper.addClass("dpt-drawer");
		dialog.footer.addClass("hide");
		const panel = dialog.body;
		panel.innerHTML = `<section class="dpt-panel">
			<div class="dpt-row" data-filters hidden><select class="form-control" data-stage aria-label="${t(
				"查看节点",
				"Ver etapa"
			)}"></select>
			<label class="dpt-row" style="margin:0"><input type="checkbox" data-all>${t(
				"全部节点",
				"Todas las etapas"
			)}</label></div>
			<div data-entries aria-live="polite">${t("正在加载…", "Cargando…")}</div>
			<div class="dpt-row" data-readonly hidden>
				<span class="dpt-hint">${t("历史评论 · 仅查看", "Historial de solo lectura")}</span>
				<button class="btn btn-default btn-sm" type="button" data-back>${t(
					"返回当前节点",
					"Volver a la etapa actual"
				)}</button></div>
			<div data-compose hidden><span data-destination></span>
				<textarea class="form-control" rows="3" maxlength="6000" aria-label="${t("评论", "Comentario")}"
				placeholder="${t(
					"写下评论，或直接粘贴截图…",
					"Escribe un comentario o pega una captura…"
				)}"></textarea>
				<div data-selected></div>
				<input type="file" multiple hidden>
				<button type="button" data-picker class="btn btn-default btn-sm">${frappe.utils.icon(
					"paperclip",
					"sm"
				)} ${t("添加图片或附件", "Adjuntar imágenes o archivos")}</button>
				<div class="text-danger" role="alert" hidden></div></div></section>`;
		const find = (s) => panel.querySelector(s);
		const picker = find("[type=file]"),
			body = find("textarea"),
			stage = find("[data-stage]"),
			all = find("[data-all]");
		const history = find("[data-entries]"),
			selected = find("[data-selected]"),
			error = find('[role="alert"]');
		const pending = [];
		let messages = [],
			sending = false,
			current = null,
			revision = null,
			stale = false;
		const onCurrent = () => !!current && stage.value === current && !all.checked;
		const canSend = () => onCurrent() && !stale;
		function refresh(view) {
			const counts = {};
			for (const row of messages) counts[row.step] = (counts[row.step] || 0) + 1;
			for (const header of document.querySelectorAll("dlp-flow-comments")) {
				const main = header.querySelector("button");
				if (main?.dataset.discuss === kind && main.dataset.source === name)
					header.refresh?.({ counts, current });
			}
			const options = [];
			for (const [key, label] of steps) {
				if (key === current || counts[key]) {
					const suffix = key === current ? t(" · 当前", " · Actual") : "";
					options.push(
						new Option(
							label + suffix + (counts[key] ? " (" + counts[key] + ")" : ""),
							key
						)
					);
				}
				if (key === current) break;
			}
			stage.replaceChildren(...options);
			find("[data-filters]").hidden = !current && !options.length;
			stage.value = view || current || "";
			all.checked = !stage.value;
			render();
		}
		function render() {
			const rows = messages.filter((c) => all.checked || c.step === stage.value);
			stage.disabled = all.checked;
			find("[data-picker]").hidden = stale;
			find("[data-compose]").hidden = !onCurrent();
			find("[data-readonly]").hidden = onCurrent();
			find("[data-back]").hidden = !current;
			dialog.footer.toggleClass("hide", !canSend());
			find("[data-destination]").textContent = current
				? t("发送到", "Enviar a") + " · " + steps.get(current) + " · " + name
				: "";
			history.innerHTML =
				rows
					.map(
						(c) => `<article>
				<div class="dpt-row"><b>${esc(c.by)}</b><span class="dpt-hint">${esc(steps.get(c.step))} · ${esc(
							c.name
						)}</span>
					<time>${esc(frappe.datetime.str_to_user(c.at))}</time></div>
				${c.text ? `<p>${esc(c.text)}</p>` : ""}
				${c.files
					.map(
						(f) => `<a class="dpt-file" href="${esc(
							url(f, c.id)
						)}" target="_blank" rel="noopener noreferrer">
					${
						image(f)
							? `<img loading="lazy" src="${esc(url(f, c.id))}" alt="">`
							: frappe.utils.icon("paperclip", "sm")
					}${esc(f.name)}</a>`
					)
					.join("")}
				</article>`
					)
					.join("") ||
				`<div class="dpt-empty">${t(
					"暂无评论或附件",
					"Sin comentarios ni archivos"
				)}</div>`;
			history.scrollTop = 0;
		}
		function pick(files) {
			if (sending || !canSend()) return;
			for (const file of files)
				pending.push({ file, preview: image(file) ? URL.createObjectURL(file) : "" });
			selected.innerHTML = pending
				.map(
					({ file, preview }, i) => `<span class="dpt-file">
				${preview ? `<img src="${esc(preview)}" alt="">` : ""}${esc(file.name)}
				<button type="button" class="btn btn-xs btn-default" data-remove="${i}" aria-label="${t(
						"移除",
						"Quitar"
					)} ${esc(file.name)}">×</button></span>`
				)
				.join("");
		}
		function release(items) {
			for (const item of items) if (item.preview) URL.revokeObjectURL(item.preview);
		}
		stage.onchange = all.onchange = () => {
			if (!stage.value) stage.selectedIndex = 0;
			render();
		};
		find("[data-back]").onclick = () => {
			stage.value = current;
			all.checked = false;
			render();
			body.focus();
		};
		find("[data-picker]").onclick = () => picker.click();
		picker.onchange = () => {
			pick(picker.files);
			picker.value = "";
		};
		selected.onclick = (e) => {
			const button = e.target.closest("[data-remove]");
			if (button && !sending && canSend()) {
				release(pending.splice(Number(button.dataset.remove), 1));
				pick([]);
			}
		};
		body.onpaste = (e) => {
			if (e.clipboardData?.files.length) {
				if (!e.clipboardData.getData("text/plain")) e.preventDefault();
				pick(e.clipboardData.files);
			}
		};
		dialog.$wrapper.one("hidden.bs.modal", () => release(pending.splice(0)));
		function busy(flag) {
			sending = flag;
			for (const el of panel.querySelectorAll("button, input, textarea, select"))
				el.disabled = flag;
			stage.disabled = flag || all.checked;
			dialog.get_primary_btn().prop("disabled", flag || stale);
		}
		async function send() {
			if (sending || !canSend()) return;
			if (!body.value.trim() && !pending.length) {
				error.hidden = false;
				error.textContent = t(
					"请填写评论或添加附件。",
					"Escribe un comentario o agrega un archivo."
				);
				return;
			}
			const data = new FormData();
			for (const [k, v] of Object.entries({
				kind,
				name,
				step: current,
				revision,
				text: body.value,
			}))
				data.append(k, v);
			for (const item of pending) data.append("files", item.file);
			error.hidden = true;
			busy(true);
			try {
				const res = await fetch("/api/method/" + api + "post", {
					method: "POST",
					headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
					body: data,
				});
				const row = res.ok && (await res.json()).message;
				if (!row?.id) {
					error.hidden = false;
					stale = res.status === 403;
					if (stale) {
						body.readOnly = true;
						render();
					}
					error.textContent = stale
						? t(
								"节点或权限已变更，未发送。请复制草稿后刷新单据。",
								"Cambió la etapa o el permiso. No se envió. Copia el borrador y actualiza el documento."
						  )
						: res.status === 413
						? t(
								"附件过大，请减少文件或压缩后再发送。",
								"Reduce el tamaño de los archivos."
						  )
						: t(
								"发送未成功，请核对附件和单据权限。",
								"No se pudo enviar. Revisa los archivos y tus permisos."
						  );
					return;
				}
				messages.unshift(row);
				body.value = "";
				release(pending.splice(0));
				selected.innerHTML = "";
				refresh(current);
			} catch {
				error.hidden = false;
				error.textContent = t(
					"无法确认发送结果，请重新打开评论核对。",
					"No se pudo confirmar el envío. Vuelve a abrir los comentarios para verificar."
				);
			} finally {
				busy(false);
			}
		}
		busy(true);
		dialog.show();
		try {
			const data = (
				await frappe.call({
					method: api + "discussion",
					type: "GET",
					args: { kind, name, view: "panel" },
				})
			).message;
			messages = Array.isArray(data) ? data : data.entries;
			revision = data.revision;
			current = revision && steps.has(data.current) ? data.current : null;
			refresh(fromBadge ? initial : current);
			busy(false);
		} catch {
			history.textContent = t(
				"评论加载失败，请重新打开。",
				"No se pudieron cargar los comentarios. Vuelve a abrir el panel."
			);
		}
	};
})(globalThis);
