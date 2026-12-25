frappe.pages.logistics.on_page_load = function (wrapper) {
	const esc = (s) => frappe.utils.escape_html(String(s ?? ""));
	const tr = (s) => esc(__(s));
	const imageURL = (id, thumb = false) =>
		"/api/method/deeplinkerp_branding.services.logistics_packing.image?file_id=" +
		encodeURIComponent(id) +
		(thumb ? "&thumbnail=1" : "");
	function thumbnails(ids) {
		if (!ids?.length) return "–";
		return `<button class="ln-thumbnail" type="button" data-photos="${esc(
			JSON.stringify(ids)
		)}" aria-label="${tr("查看图片")}">
			<img src="${esc(imageURL(ids[0], true))}" alt="${tr("图片")}" loading="lazy">
			${ids.length > 1 ? `<span>+${ids.length - 1}</span>` : ""}</button>`;
	}
	function viewImages(ids, src = imageURL, remove = null) {
		if (!ids.length) return;
		const viewer = document.createElement("dialog");
		viewer.className = "ln-photo-viewer";
		viewer.setAttribute("aria-label", __("查看图片"));
		viewer.innerHTML = `<header><b></b><div>${
			remove ? `<button data-remove type="button">${tr("移出此行")}</button>` : ""
		}<button data-close type="button">${tr("关闭")}</button></div></header>
			<img alt="${tr("图片")}">
			<footer ${ids.length < 2 ? "hidden" : ""}><button data-prev type="button">${tr(
			"上一张"
		)}</button><button data-next type="button">${tr("下一张")}</button></footer>`;
		const find = (key) => viewer.querySelector(key);
		let i = 0;
		function move(step) {
			i = (i + step + ids.length) % ids.length;
			find("b").textContent = __("图片") + "  " + (i + 1) + " / " + ids.length;
			find("img").src = src(ids[i]);
		}
		find("[data-close]").onclick = () => viewer.close();
		find("[data-prev]").onclick = () => move(-1);
		find("[data-next]").onclick = () => move(1);
		if (remove)
			find("[data-remove]").onclick = () => {
				viewer.close();
				remove(i);
			};
		viewer.onkeydown = (e) => {
			if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
				e.preventDefault();
				move(e.key === "ArrowLeft" ? -1 : 1);
			}
			e.stopPropagation();
		};
		viewer.onclick = (e) => {
			if (e.target === viewer) viewer.close();
		};
		viewer.onclose = () => viewer.remove();
		document.body.append(viewer);
		move(0);
		viewer.showModal();
	}
	const params = new URL(location.href).searchParams;
	if (params.get("legacy") !== "1") {
		// {% include "deeplinkerp_branding/deeplinkerp_branding/page/logistics/freight.js" %}
		// Ship the renderer and its adapter atomically with the permission-checked Page.
		// {% include "deeplinkerp_branding/public/js/transport_desk.js" %}
		// {% include "deeplinkerp_branding/public/js/transport_adapter.js" %}
		frappe.dom.set_style(
			String.raw`{% include "deeplinkerp_branding/public/css/transport_desk.css" %}`,
			"dlp-transport-desk"
		);
		// An open Desk may still have the workspace from before fee columns.
		const ready = window.DeepLinkLogistics?.installFeeColumns
			? Promise.resolve()
			: frappe.require([
					"/assets/deeplinkerp_branding/js/logistics_workspace.js?v=1988cba0d0b4&ext=.js",
			  ]);
		const loaded = ready.then(() =>
			window.mountInternationalDesk(
				wrapper,
				{ imageURL, viewImages, thumbnails },
				openLogisticsPayables
			)
		);
		wrapper.refresh_logistics = () => loaded.then((desk) => desk.refresh());
		return;
	}
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("物流"),
		single_column: true,
	});
	const canCreate = frappe.model.can_create("DLP Shipment");
	const request = async (method, args = {}, type = "GET") => {
		const r = await frappe.call({
			method: "deeplinkerp_branding.services.logistics" + method,
			args,
			type,
		});
		return r.message;
	};
	const data = page.main[0];
	const $find = (key) => data.querySelector("[data-" + key + "]");
	const modes = ["海运 DDP", "海运", "空运 DDP", "空运", "快递"];
	const stages = [
		"草稿",
		"待审批",
		"待发货",
		"运输中",
		"已到港",
		"清关中",
		"派送中",
		"已到厂",
		"已作废",
	];
	const queues = {
		approval: "待审批",
		missing: "待关联采购",
		source: "钉钉待核对",
		soon: "七天内到厂",
		late: "已逾期",
		receive: "到厂待收",
		exception: "运输异常",
		discrepancy: "收货差异",
		incomplete: "待补毛重或归属",
		cost: "成本待核",
	};
	let start = 0,
		view = "",
		mode = "",
		sequence = 0,
		shown = [],
		templateFields = {},
		order = "";
	const root = document.createElement("div");
	root.className = "dlp-logistics";
	data.appendChild(root);
	const panels = window.DeepLinkLogistics.workspace(wrapper, root);
	wrapper.logisticsPanels = panels;
	root.innerHTML = `
		<div class="ln-top">
			<div class="ln-tabs" role="group">${["", ...modes]
				.map((m) => `<button data-mode="${m}">${tr(m || "全部物流")}</button>`)
				.join("")}</div>
			<div class="ln-actions">
			<button class="btn btn-default btn-sm" data-active hidden>${tr("当前物流")}</button>
			<button class="btn btn-default btn-sm" data-excel hidden></button>
			<button class="btn btn-primary btn-sm" data-worksheet hidden>${tr("编辑本页")}</button>
			<button class="btn btn-default btn-sm" data-history>${tr("历史物流")}</button>
			<a class="btn btn-default btn-sm" href="/api/method/deeplinkerp_branding.services.logistics_import.download_template" download>${tr(
				"下载物流模板"
			)}</a>
			<button class="btn btn-default btn-sm" data-orders hidden>${tr("待安排采购")}</button>
			<button class="btn btn-default btn-sm" data-freight hidden>${tr("样品运费汇总")}</button></div>
		</div>
		<div class="ln-queues"></div>
		<div class="ln-filter">
			<input class="form-control" type="search" data-search placeholder="${tr(
				"搜索运单、物料、项目、审批号或货代"
			)}" aria-label="${tr("搜索物流")}">
			<select class="form-control" data-status aria-label="${tr("物流状态")}"><option value="">${tr(
		"全部状态"
	)}</option>
			${stages.map((s) => `<option value="${s}">${tr(s)}</option>`).join("")}</select>
			<div data-company></div>
			<select class="form-control" data-source hidden aria-label="${tr("全部工作簿")}"></select>
			<select class="form-control" data-year hidden aria-label="${tr("全部年份")}"></select>
			<label>${tr("发货日期")}<input type="date" class="form-control" data-from></label>
			<label>–<input type="date" class="form-control" aria-label="${tr("截止日期")}" data-to></label>
			<button class="btn btn-default btn-sm" data-reset>${tr("重置")}</button>
		</div>
		<div class="ln-info"><strong data-heading></strong><span data-info role="status"></span></div>
		<div class="ln-table" aria-live="polite"></div>
		<div class="ln-pages"><button class="btn btn-default btn-sm" data-prev>${tr("上一页")}</button>
		<span data-range></span><button class="btn btn-default btn-sm" data-next>${tr(
			"下一页"
		)}</button></div>`;
	const company = frappe.ui.form.make_control({
		parent: $find("company"),
		df: {
			fieldtype: "Link",
			options: "Company",
			placeholder: __("收货公司"),
			fieldname: "logistics_company",
			onchange: () => refresh(),
		},
		render_input: true,
		only_input: true,
	});
	const filters = () => ({
		query: $find("search").value,
		mode,
		view,
		source: $find("source").value,
		year: $find("year").value,
		company: company.get_value() || "",
		stage: $find("status").value,
		start,
		date_from: $find("from").value,
		date_to: $find("to").value,
		purchase_order: order,
	});
	const columns = {
		name: "物流单",
		stage: "物流状态",
		mode: "运输方式",
		company: "收货公司",
		plan: "发货计划",
		forwarder: "货代",
		tracking: "运单号 / 柜号",
		departed_on: "发货日期",
		eta: "预计到厂",
		orders: "采购订单",
		projects: "项目或部门",
		receiving: "已收齐行数",
		cost: "成本状态",
	};
	const sourceColumns = {
		goods_count: "货物明细",
		tracking: "运单号 / 柜号",
		status: "跟进状态",
		images: "图片",
		mode: "运输方式",
		project: "项目",
		description: "货物摘要",
		boxes: "箱数",
		gross_kg: "毛重 (kg)",
		forwarder: "货代",
		carrier: "承运商",
		depart_on: "预计发货",
		departed_on: "实际发货",
		eta: "预计到厂",
		delivered_on: "实际到厂",
		memo: "备注",
		total: "运费总额",
		currency: "运费币种",
		ocean_fee: "海运费 (USD)",
		extra_fee: "运杂费 (CNY)",
		invoice: "发票号",
		bill: "提单号",
		label: "工作表 / 行号",
		matches: "同号物流单",
		issues: "核对提示",
	};
	const shipmentImages = (row) => [
		...new Set([...(row.images || []), ...row.goods.flatMap((g) => g.images || [])]),
	];
	let goodsFields = {};
	let packing,
		editing = false;
	const ledger = root.querySelector(".ln-table");
	function detailCell(parent) {
		const child = parent.parentElement.insertRow(parent.sectionRowIndex + 1);
		child.className = "ln-goods-row";
		const cell = child.insertCell();
		cell.colSpan = parent.cells.length;
		return cell;
	}
	async function openGrid(button) {
		if (editing) return;
		const row = shown[button.dataset.pack];
		const native = !!row && !row.fields;
		const controls = [...root.querySelectorAll(".ln-top,.ln-filter,.ln-queues,.ln-pages")];
		const parent = row ? button.closest("tr") : null;
		const expanded = parent?.classList.contains("ln-open");
		const panel = document.createElement("div");
		const horizontal = ledger.scrollLeft;
		const scroller = root.closest(".main-section") || document.scrollingElement;
		const vertical = scroller.scrollTop;
		const finish = async (saved = false) => {
			if (parent && panel.isConnected) {
				panel.closest("tr").remove();
				parent.classList.toggle("ln-open", expanded);
				if (expanded) parent.nextElementSibling.hidden = false;
			} else panel.remove();
			ledger.hidden = false;
			root.classList.remove("ln-editing");
			controls.forEach((el) => (el.inert = false));
			editing = false;
			if (saved) {
				const rowKey = (item) =>
					JSON.stringify([item.sheet_ref?.file || item.file_name, item.label]);
				const openRows = new Set(
					Array.from(
						ledger.querySelectorAll('[data-goods][aria-expanded="true"]'),
						(btn) => rowKey(shown[btn.dataset.goods])
					)
				);
				await refresh(start);
				for (const btn of ledger.querySelectorAll('[data-goods][aria-expanded="false"]')) {
					if (openRows.has(rowKey(shown[btn.dataset.goods]))) toggleGoods(btn);
				}
			}
			ledger.scrollLeft = horizontal;
			scroller.scrollTop = vertical;
			if (button.isConnected) button.focus({ preventScroll: true });
		};
		editing = true;
		controls.forEach((el) => (el.inert = true));
		try {
			const record = native ? await request("_packing.shipment", { name: row.name }) : row;
			await frappe.require([
				"/assets/deeplinkerp_branding/vendor/vtable-1.26.9.min.js",
				"/assets/deeplinkerp_branding/js/logistics_packing.js?v=20261216.9&ext=.js",
			]);
			if (
				!window.VTable?.editors ||
				!window.DeepLinkLogistics.packing ||
				!button.isConnected
			)
				throw Error("Grid unavailable");
			root.classList.add("ln-editing");
			panel.className = "ln-sheet-host";
			if (parent) {
				if (expanded) parent.nextElementSibling.hidden = true;
				parent.classList.add("ln-open");
				detailCell(parent).append(panel);
			} else {
				ledger.before(panel);
				ledger.hidden = true;
			}
			window.DeepLinkLogistics.packing({
				imageURL,
				viewImages,
				panel,
				record,
				rows: shown,
				native,
				packing,
				goodsFields,
				templateFields,
				request,
				finish,
			});
			if (parent) panel.scrollIntoView({ block: "nearest", inline: "nearest" });
		} catch (e) {
			console.error(e);
			await finish();
			frappe.show_alert({ message: __("表格加载失败，请刷新后重试"), indicator: "orange" });
		}
	}
	function cellValue(row, key) {
		if (key === "images") return shipmentImages(row).length || "";
		if (key === "goods_count") return row.goods.length;
		if (key === "departed_on" && row.fields) return row.fields.departed_on;
		return row[key] ?? row.fields?.[key];
	}
	function goodsTable(row) {
		const hasPictures = row.goods.some((g) => g.images?.length);
		const fields = Object.entries(goodsFields).filter(
			([key]) =>
				key !== "number" &&
				(["code", "name", "qty", "unit"].includes(key) || row.goods.some((g) => g[key]))
		);
		return `<div class="ln-goods">
			<div class="ln-goods-scroll"><table>
				<thead><tr><th>#</th>${hasPictures ? `<th>${tr("图片")}</th>` : ""}${fields
			.map(([, label]) => `<th>${tr(label)}</th>`)
			.join("")}</tr></thead>
				<tbody>${row.goods
					.map(
						(g, i) => `<tr>
				<td>${i + 1}</td>${hasPictures ? `<td>${thumbnails(g.images)}</td>` : ""}${fields
							.map(([k]) => {
								let span = 1;
								if ((k === "box" || k === "box_kg") && g.box) {
									if (row.goods[i - 1]?.box === g.box) return "";
									while (row.goods[i + span]?.box === g.box) span++;
								}
								return `<td rowspan="${span}" data-gcol="${k}">${esc(g[k] || "–")}
				${
					k === "name" && g.review
						? ` <span class="indicator-pill orange">${tr("待核对")}</span>`
						: ""
				}</td>`;
							})
							.join("")}
				</tr>`
					)
					.join("")}</tbody></table></div>
			${
				row.goods_notes.length
					? `<div class="ln-goods-notes">${tr("原表附注")} · ${row.goods_notes
							.map(esc)
							.join(" · ")}</div>`
					: ""
			}
		</div>`;
	}
	function toggleGoods(btn) {
		const parent = btn.closest("tr");
		const open = btn.getAttribute("aria-expanded") !== "true";
		btn.setAttribute("aria-expanded", String(open));
		parent.classList.toggle("ln-open", open);
		if (!open) {
			parent.nextElementSibling.remove();
			return;
		}
		const row = shown[btn.dataset.goods];
		const cell = detailCell(parent);
		cell.parentElement.id = btn.getAttribute("aria-controls");
		cell.innerHTML = goodsTable(row);
	}
	const fieldsFor = (result) =>
		Object.entries(view === "excel" ? sourceColumns : columns).filter(
			([k]) => result.cost || k !== "cost"
		);
	const shipmentLink = (name) =>
		`<a class="ln-name" href="/desk/dlp-shipment/${encodeURIComponent(name)}">${esc(
			name
		)}</a>`;
	const canConfigure = frappe.user_roles.includes("System Manager");
	async function trackingSettings() {
		const { enabled, run } = await request("_dhl.settings");
		const states = {
			auth: "密钥无效或 DHL 尚未授权",
			limit: "已达到接口限额",
			complete: "本次查询完成",
			running: "查询中",
		};
		const last = run
			? [
					esc(run.time || run.day),
					tr(states[run.state]),
					esc(
						__("今日已查询 {0} 次，本轮已更新 {1} 票，未查到或失败 {2} 票", [
							run.calls,
							run.updated,
							run.failed,
						])
					),
			  ].join(" · ")
			: "";
		const d = new frappe.ui.Dialog({
			title: __("DHL 追踪设置"),
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "info",
					options: `
					<p><b>${tr(enabled ? "已启用" : "未启用")}</b> · ${tr("每天 08:00（北京时间）")}</p>
					<p>${tr("查询近 90 天的 DHL 运单，同号每天一次，送达后停止。")}</p>
					${last ? `<p class="text-muted">${last}</p>` : ""}
					<a href="https://developer.dhl.com/tracking" rel="noopener noreferrer" target="_blank">${tr(
						"申请 DHL 追踪接口"
					)}</a>
					· <a href="https://developer.dhl.com/user/apps" rel="noopener noreferrer" target="_blank">My Apps</a>`,
				},
				{
					fieldtype: "Password",
					fieldname: "password",
					label: enabled ? __("更换 Consumer Key") : "Consumer Key",
					reqd: 1,
					description: __("仅填写已获 DHL 授权的 Consumer Key。保存后开始首次查询。"),
				},
			],
			primary_action_label: __(enabled ? "更新密钥" : "保存并启用"),
			primary_action: (v) => apply({ password: v.password }),
			...(enabled
				? {
						secondary_action_label: __("停用"),
						secondary_action: () =>
							frappe.confirm(__("停用每日追踪并移除密钥？"), () =>
								apply({ disable: 1 })
							),
				  }
				: {}),
		});
		async function apply(args) {
			await request("_dhl.configure", args, "POST");
			d.hide();
			frappe.show_alert({
				message: __(args.disable ? "已停用 DHL 追踪" : "密钥已保存，稍后刷新查看进度"),
				indicator: "green",
			});
		}
		d.onhide = () => d.fields_dict.password.$input.val("");
		d.show();
	}
	if (canConfigure) page.add_menu_item(__("DHL 追踪设置"), trackingSettings);
	const progressLabel = (scan) => {
		if (scan.error) return scan.error === "missing" ? "暂无轨迹" : "更新失败";
		if (scan.returned) return "退回件";
		return (
			{
				"pre-transit": "待揽收",
				transit: "运输中",
				delivered: "已送达",
				failure: "运输异常",
			}[scan.code] || "状态待更新"
		);
	};
	// The register also uses planned departures for sorting. Only the original actual dates are evidence.
	function ledgerNodes(row) {
		const values = row.fields || row;
		const today = frappe.datetime.get_today();
		const nodes = [
			["delivered_on", "已到厂"],
			["arrived_mx", "已抵达墨西哥"],
			["departed_on", "已发货"],
			["loaded_on", "已装柜"],
			["handoff_on", "已交货代"],
			["booked_on", "已订柜"],
		]
			.filter(([key]) => values[key] && values[key] <= today)
			.map(([key, label]) => ({ time: values[key], label }))
			.sort((a, b) => b.time.localeCompare(a.time));
		const status = row.status || row.stage;
		if (status && status !== "待确认" && status !== nodes[0]?.label)
			nodes.unshift({ label: status });
		return nodes;
	}
	function shipmentProgress(row) {
		const scan = row.dhl;
		const carrier = scan?.latest;
		const values = row.fields || row;
		const ledger = ledgerNodes(row);
		const current = carrier
			? { ...carrier, label: progressLabel(scan) }
			: ledger[0] || { label: "待确认" };
		const done = ["已送达", "已签收", "已到厂"].includes(current.label);
		const exception = ["退回件", "运输异常", "异常", "已退回", "已作废"].includes(
			current.label
		);
		const tone = done ? "is-done" : exception ? "is-alert" : "";
		const dates = carrier
			? scan.code !== "delivered" && !scan.returned && scan.eta
				? [["预计送达", scan.eta.slice(0, 10)]]
				: []
			: [
					[
						values.departed_on ? "实际发货" : "预计发货",
						values.departed_on || values.depart_on,
					],
					[
						values.delivered_on ? "实际到厂" : "预计到厂",
						values.delivered_on || values.eta,
					],
			  ];
		const hint = [
			carrier?.place,
			...dates.filter(([, date]) => date).map(([label, date]) => __(label) + " " + date),
		].filter(Boolean);
		const id = "ln-nodes-" + frappe.utils.get_random(8);
		const bar = `<button type="button" class="ln-track-head ${tone}" aria-expanded="false" aria-controls="${id}" data-progress>
			<span>${tr("物流进度")}</span><b>${carrier ? "DHL · " : ""}${tr(current.label)}</b>
			${hint.length ? `<span class="ln-track-hint">${hint.map(esc).join(" · ")}</span>` : ""}
			<span class="ln-track-action">${tr("查看节点")}</span></button>`;
		const node = (event, active = false) => `<li${active ? ' aria-current="step"' : ""}>
			<strong>${event.label ? tr(event.label) : esc(event.place || event.text)}</strong>
			${active ? `<span>${tr("当前")}</span>` : ""}
			${event.time ? `<time>${esc(event.time.replace("T", " ").slice(0, 16))}</time>` : ""}
			${event.label && event.place ? `<b>${esc(event.place)}</b>` : ""}
			${(event.place || event.label) && event.text ? `<div>${esc(event.text)}</div>` : ""}
		</li>`;
		const source = carrier ? tr("DHL 轨迹") + " · " + tr("当地时间") : tr("物流台账");
		const history = carrier ? scan.history : ledger.slice(1).reverse();
		const earlier = history.map((event) => node(event)).join("");
		let steps = carrier ? node(current, true) + earlier : earlier + node(current, true);
		if (!carrier && !done && !exception && !values.delivered_on) {
			if (
				!values.departed_on &&
				["已交货代", "已装柜", "已订柜", "待发货"].includes(current.label)
			) {
				steps += `<li class="ln-pending">${tr("发货待确认")}</li>`;
			}
			steps += `<li class="ln-pending">${tr("到厂待确认")}</li>`;
		}
		const panel = `<aside hidden id="${id}" class="ln-nodes ${tone}" aria-label="${tr(
			"物流节点"
		)}">
			<div class="ln-node-title"><strong>${tr("物流节点")}</strong>
				<button type="button" data-close-progress aria-label="${tr("关闭")}">${frappe.utils.icon(
			"close",
			"sm"
		)}</button>
			</div>
			<small>${source}</small>
			<ol>${steps}</ol>
			${
				carrier
					? `<small>${tr("更新于")} ${esc(
							scan.updated
					  )} UTC+8<br>Delivered by Deutsche Post DHL Group</small>`
					: scan?.error
					? `<small>DHL · ${tr(progressLabel(scan))}</small>`
					: ""
			}
			${
				carrier && ledger.length
					? `<small>${tr("物流台账")}</small><ol>${ledger
							.map((e) => node(e))
							.join("")}</ol>`
					: ""
			}
		</aside>`;
		return { bar, panel };
	}
	// Only group the preview. Box assignments, purchase references and line photos live on the original rows.
	function summaryTable(row) {
		const grouped = new Map();
		for (const [i, g] of row.goods.entries()) {
			const qty = Number(g.qty);
			const key =
				g.code && !g.review && Number.isFinite(qty) && qty > 0
					? JSON.stringify([g.code, g.name, g.spanish, g.spec, g.unit])
					: i;
			const item = grouped.get(key);
			if (item) item.qty += qty;
			else grouped.set(key, { ...g, qty: typeof key === "number" ? g.qty : qty });
		}
		const es = frappe.boot.lang?.startsWith("es");
		const rows = [...grouped.values()];
		const separate = rows.some((g) => g.spec);
		const fmt = (n) =>
			typeof n === "number" ? n.toLocaleString("en-US", { maximumFractionDigits: 9 }) : n;
		return `<div class="ln-parts"><table><thead><tr><th>${tr("物料编码")}</th><th>${tr(
			"货物名称"
		)}</th>
			${separate ? `<th>${tr("规格型号")}</th>` : ""}<th>${tr("数量")}</th></tr></thead>
			<tbody>${rows
				.map(
					(g) => `<tr><td>${esc(g.code || "–")}</td><td>${esc(
						(es && g.spanish) || g.name || g.spanish || "–"
					)}
				${g.review ? `<small class="text-warning">${tr("待核对")}</small>` : ""}</td>
				${separate ? `<td>${esc(g.spec || "–")}</td>` : ""}<td>${esc(
						[fmt(g.qty) || "–", g.unit].filter(Boolean).join(" ")
					)}</td></tr>`
				)
				.join("")}
			</tbody></table></div>`;
	}
	function showSource(row) {
		const values = row.fields || {};
		const title = [values.carrier || row.carrier || __(row.mode), row.tracking || row.label]
			.filter(Boolean)
			.join(" · ");
		const dialog = new frappe.ui.Dialog({
			title: esc(title),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "record" }],
		});
		dialog.$wrapper.addClass("ln-source-dialog");
		const body = dialog.fields_dict.record.$wrapper;
		const { bar, panel } = shipmentProgress(row);
		body.html(`<div class="ln-record-layout">
			<div class="ln-record">${row.fields ? recordContent(row, bar) : bar}</div>
			${panel}
		</div>`);
		const trigger = body.find("[data-progress]")[0];
		const nodes = body.find(".ln-nodes")[0];
		const close = body.find("[data-close-progress]")[0];
		function setProgress(open) {
			nodes.hidden = !open;
			dialog.$wrapper.toggleClass("ln-with-nodes", open);
			body.find(".ln-record")[0].inert =
				open && getComputedStyle(nodes).position === "fixed";
			trigger.setAttribute("aria-expanded", String(open));
			trigger.querySelector(".ln-track-action").textContent = __(
				open ? "收起节点" : "查看节点"
			);
			(open ? close : trigger).focus({ preventScroll: true });
		}
		trigger.onclick = () => setProgress(nodes.hidden);
		close.onclick = () => setProgress(false);
		dialog.$wrapper[0].addEventListener(
			"keydown",
			(event) => {
				if (event.key === "Escape" && !nodes.hidden) {
					event.stopImmediatePropagation();
					setProgress(false);
				}
			},
			true
		);
		body.on("click", "[data-detail]", function () {
			const showLines = this.dataset.detail === "lines";
			body.find("[data-detail]").attr("aria-pressed", "false");
			this.setAttribute("aria-pressed", "true");
			body.find("[data-parts]").html(showLines ? goodsTable(row) : summaryTable(row));
		});
		body.on("click", "[data-photos]", function () {
			viewImages(JSON.parse(this.dataset.photos));
		});
		dialog.show();
	}
	function recordContent(row, progress) {
		const values = row.fields;
		const labels = {
			...templateFields,
			legacy_freight: "运杂费",
			eta_mx: "预计抵达墨西哥",
			arrived_mx: "实际抵达墨西哥",
		};
		const amount = (k) => {
			const n = Number(values[k]);
			const unit =
				k === "total" ? values.currency : k === "customs" ? values.customs_currency : "";
			return esc(
				[
					Number.isFinite(n)
						? n.toLocaleString("en-US", {
								minimumFractionDigits: 2,
								maximumFractionDigits: 6,
						  })
						: values[k],
					unit,
				]
					.filter(Boolean)
					.join(" ")
			);
		};
		const fees = [
			"total",
			"unit_price",
			"insurance",
			"pickup_fee",
			"misc_fee",
			"customs",
			"ocean_fee",
			"extra_fee",
			"legacy_freight",
			"declared",
		];
		const band = (keys) => {
			const visible = keys.filter(
				(k) => values[k] && !(fees.includes(k) && Number(values[k]) === 0)
			);
			return visible.length
				? `<dl class="ln-record-band">${visible
						.map(
							(k) => `<div><dt>${tr(labels[k])}</dt>
			<dd>${fees.includes(k) ? amount(k) : k === "mode" ? tr(values[k]) : esc(values[k])}</dd></div>`
						)
						.join("")}</dl>`
				: "";
		};
		const meta = [
			values.project && esc(values.project),
			values.boxes && esc(__("{0} 箱", [values.boxes])),
			values.gross_kg && esc(values.gross_kg) + " kg",
			Number(values.total) !== 0 && values.total && amount("total"),
			row.dhl?.latest && row.status && row.status !== "待确认" && tr(row.status),
			...row.matches.map(shipmentLink),
		].filter(Boolean);
		const details = (label, html, open = false) =>
			html
				? `<details class="ln-more"${open ? " open" : ""}><summary>${tr(
						label
				  )}</summary>${html}</details>`
				: "";
		const original = `<div class="ln-record-byline">${esc(row.file_name)} · ${esc(
			row.label
		)}</div>
			<div class="ln-record-scroll" tabindex="0"><table class="table table-bordered">
				<thead><tr>${row.cells.map(([key]) => `<th>${esc(key)}</th>`).join("")}</tr></thead>
				<tbody><tr>${row.cells.map(([, v]) => `<td>${esc(v)}</td>`).join("")}</tr></tbody>
			</table></div>`;
		const freight =
			band([
				"mode",
				"forwarder",
				"handoff_on",
				"depart_on",
				"departed_on",
				"eta_port",
				"eta",
				"delivered_on",
				"eta_mx",
				"arrived_mx",
				"order_ref",
				"company_hint",
				"invoice",
				"bill",
				"seal",
				"container_type",
				"free_days",
				"port_from",
				"customs_agent",
				"booked_on",
				"loaded_on",
			]) + band(fees);
		const photos = shipmentImages(row);
		return `<div class="ln-record-byline">${meta.join(" · ")}${
			photos.length ? thumbnails(photos) : ""
		}</div>
			${
				row.issues.length
					? `<div class="ln-issue">${[...new Set(row.issues)].map(tr).join(" · ")}</div>`
					: ""
			}
			${progress}
			${values.memo ? `<p class="ln-memo">${esc(values.memo)}</p>` : ""}
			${
				row.goods.length
					? `<div class="ln-part-head"><strong>${tr("货物")}</strong>
				<div role="group" aria-label="${tr("货物")}">
				<button type="button" data-detail="summary" aria-pressed="false">${tr("汇总")}</button>
				<button type="button" data-detail="lines" aria-pressed="true">${tr("明细")} · ${
							row.goods.length
					  }</button></div>
			</div><div data-parts>${goodsTable(row)}</div>`
					: band(["description"])
			}
			${details("运输与费用", freight, true)}
			${details(
				"收货地址",
				values.destination ? `<p class="ln-memo">${esc(values.destination)}</p>` : "",
				true
			)}
			${details("查看原表字段", original)}`;
	}
	function fillOptions(key, label, options) {
		const select = $find(key);
		const selected = select.value;
		select.replaceChildren(
			new Option(__(label), ""),
			...options.map(([value, text]) => new Option(text, value))
		);
		select.value = selected;
	}
	if (frappe.model.can_read("Purchase Order")) {
		$find("orders").hidden = false;
		$find("orders").onclick = () => {
			const d = new frappe.ui.Dialog({
				title: __("待安排采购"),
				size: "extra-large",
				fields: [
					{
						fieldname: "since",
						fieldtype: "Date",
						label: __("申请日期起"),
						default: "2026-08-01",
						onchange: () => list(0),
					},
					{ fieldname: "table", fieldtype: "HTML" },
				],
			});
			const list = async (offset) => {
				const args = {
					company: company.get_value() || "",
					since: d.get_value("since") || "",
					start: offset,
				};
				const result = await request("_orders.pending", args);
				const area = d.fields_dict.table.$wrapper;
				const head = [
					"采购订单",
					"收货公司",
					"供应商",
					"发起日期",
					"日期依据",
					"执行地区",
					"国际运输需求",
				];
				area.html(
					'<div class="table-responsive"><table class="table table-bordered"><thead><tr>' +
						head.map((x) => "<th>" + tr(x) + "</th>").join("") +
						"</tr></thead><tbody>" +
						result.rows
							.map(
								(r) =>
									`<tr><td><a href="/desk/purchase-order/${encodeURIComponent(
										r.name
									)}">${esc(r.name)}</a></td>` +
									[
										r.company,
										r.supplier,
										r.initiated,
										__(r.basis),
										r.region || "–",
										__(r.scope),
									]
										.map((v) => "<td>" + esc(v) + "</td>")
										.join("") +
									"</tr>"
							)
							.join("") +
						"</tbody></table></div>"
				);
				for (const [label, n] of [
					["上一页", offset - 50],
					["下一页", offset + 50],
				]) {
					$('<button class="btn btn-default btn-sm mr-2"></button>')
						.text(__(label))
						.prop("disabled", n < 0 || n >= result.total)
						.on("click", () => list(n))
						.appendTo(area);
				}
				$("<span>").text(result.total).appendTo(area);
			};
			d.show();
			list(0);
		};
	}
	$find("freight").onclick = async () => {
		const { company, date_from, date_to } = filters();
		const rows = await request("_costs.sample_freight", { company, date_from, date_to });
		const dialog = new frappe.ui.Dialog({
			title: __("样品运费汇总"),
			size: "extra-large",
			fields: [{ fieldname: "table", fieldtype: "HTML" }],
		});
		const header = [
			"收货公司",
			"发货月份",
			"费用归属",
			"名称",
			"实发毛重 (kg)",
			"样品运费 (CNY)",
			"货物与采购",
		];
		dialog.fields_dict.table.$wrapper.html(
			"<p>" +
				tr("按公司和发货日期汇总当前已确认版本") +
				"</p>" +
				'<div class="table-responsive"><table class="table table-bordered"><thead><tr>' +
				header.map((v) => "<th>" + tr(v) + "</th>").join("") +
				"</tr></thead><tbody>" +
				rows
					.map((r) => {
						const detail = r.details
							.map(
								(x) =>
									`<a href="/desk/dlp-shipment/${encodeURIComponent(
										x.shipment
									)}">${esc(x.shipment)}</a> · ` +
									[x.item, x.fee, x.amount, x.version].map(esc).join(" · ")
							)
							.join("<br>");
						return (
							"<tr>" +
							[
								r.company,
								r.month,
								__(r.kind === "project" ? "费用项目" : "承担部门"),
								r.target,
								r.kg,
								r.amount,
							]
								.map((v) => "<td>" + esc(v) + "</td>")
								.join("") +
							`<td><details><summary>${r.details.length}</summary>${detail}</details></td></tr>`
						);
					})
					.join("") +
				"</tbody></table></div>" +
				(rows.length ? "" : tr("没有已确认的样品运费"))
		);
		dialog.show();
	};
	async function unmatched(offset = 0) {
		const search = $find("search").value;
		const candidates = await request(".candidates", { search, start: offset });
		const d = new frappe.ui.Dialog({
			title: __("待关联成本批次"),
			size: "extra-large",
			fields: [{ fieldname: "table", fieldtype: "HTML" }],
		});
		const table = d.fields_dict.table.$wrapper;
		const head = ["成本批次", "钉钉审批号", "运单号 / 柜号", "提单号", "审批状态"];
		table.html(
			"<p>" +
				tr("按台账搜索词筛选，请核对后从原物流单关联") +
				" · " +
				esc(search || "–") +
				"</p>" +
				'<div class="table-responsive"><table class="table table-bordered"><thead><tr>' +
				head.map((v) => "<th>" + tr(v) + "</th>").join("") +
				"</tr></thead><tbody>" +
				candidates
					.slice(0, 40)
					.map(
						(c) =>
							`<tr><td><button type="button" class="btn btn-link btn-sm" data-batch="${esc(
								c.name
							)}">${esc(c.batch_no || c.name)}</button></td>` +
							[
								c.source_approval_no,
								c.waybill_no || c.container_no,
								c.sea_bill_no,
								c.source_approval_status,
							]
								.map((v) => "<td>" + esc(v || "–") + "</td>")
								.join("") +
							"</tr>"
					)
					.join("") +
				"</tbody></table></div>"
		);
		for (const [label, value, disabled] of [
			["上一页", offset - 40, !offset],
			["下一页", offset + 40, candidates.length < 41],
		]) {
			$('<button class="btn btn-default btn-sm mr-2"></button>')
				.text(__(label))
				.prop("disabled", disabled)
				.on("click", () => {
					d.hide();
					unmatched(value);
				})
				.appendTo(table);
		}
		table.on("click", "[data-batch]", function () {
			d.hide();
			panels.select("cost", this.dataset.batch);
		});
		d.show();
	}
	let costMenu = false;
	function render(result) {
		panels.render(result.cost);
		if (panels.canOpen("cost") && !costMenu) {
			costMenu = true;
			page.add_menu_item(__("待关联成本批次"), () => unmatched());
		}
		const excel = view === "excel";
		const books = result.workbooks || [];
		const fields = fieldsFor(result);
		shown = result.rows;
		templateFields = result.template_fields;
		goodsFields = result.goods_fields;
		packing = {
			enabled: result.packing,
			headers: result.work_fields,
			states: result.work_states,
			dates: result.work_dates,
		};
		const canEdit = excel && shown.some((r) => r.sheet_ref);
		$find("worksheet").hidden = !canEdit;
		$find("worksheet").textContent = __(packing.enabled ? "编辑本页" : "临时编辑本页");
		$find("excel").hidden = !books.length;
		$find("excel").textContent = __("Excel 台账 · {0} 份", [books.length]);
		$find("history").textContent = __(books.length ? "已归档物流" : "历史物流");
		$find("active").hidden = !books.length;
		$find("active").setAttribute("aria-pressed", String(!excel && view !== "history"));
		$find("excel").setAttribute("aria-pressed", String(excel));
		$find("company").hidden = excel;
		fillOptions(
			"status",
			"全部状态",
			(excel ? packing.states : stages).map((s) => [s, __(s)])
		);
		$find("source").hidden = $find("year").hidden = !excel;
		$find("search").placeholder = __(
			excel ? "搜索运单、柜号、发票或货物" : "搜索运单、物料、项目、审批号或货代"
		);
		if (excel) {
			fillOptions(
				"source",
				"全部工作簿",
				books.map((f) => [f.name, f.file_name])
			);
			fillOptions(
				"year",
				"全部年份",
				result.years.map((y) => [y, y])
			);
		}
		root.querySelector(".ln-queues").hidden = excel || view === "history";
		root.querySelector(".ln-queues").innerHTML = Object.keys(queues)
			.filter((k) => !["cost", "source"].includes(k) || result.cost)
			.map(
				(k) =>
					`<button data-view="${k}" aria-pressed="${view === k}">${tr(queues[k])} <b>${
						result.counts[k] || 0
					}</b></button>`
			)
			.join("");
		$find("freight").hidden = !result.cost;
		$find("heading").textContent = excel
			? __(
					canEdit
						? packing.enabled
							? "Excel 台账 · 原表保留"
							: "临时编辑仅支持复制到 Excel，关闭后不保留"
						: "Excel 原表 · 只读"
			  )
			: order ||
			  (view === "history"
					? $find("history").textContent
					: __(queues[view] || mode || "全部物流"));
		$find("info").textContent = __(excel ? "共 {0} 行" : "共 {0} 票", [result.total]);
		const cell = (r, k, index) => {
			const raw = cellValue(r, k);
			const value = esc(Array.isArray(raw) ? raw.join(", ") : raw ?? "");
			const edit = () =>
				`<button type="button" class="ln-pack" data-pack="${index}">${tr(
					"装箱"
				)}</button>`;
			if (k === "images") return thumbnails(shipmentImages(r));
			if (k === "status")
				return `<span class="indicator-pill ${r.edited ? "blue" : "gray"}" title="${esc(
					[r.editor, r.edited].filter(Boolean).join(" · ")
				)}">${tr(r.status)}</span>`;
			if (k === "goods_count") {
				const toggle = r.goods.length
					? `<button type="button" class="ln-goods-toggle" data-goods="${index}" aria-expanded="false" aria-controls="ln-items-${index}" aria-label="${esc(
							r.tracking || r.label
					  )} · ${tr("货物明细")}">${value}</button>`
					: "–";
				return toggle + (r.sheet_ref ? edit() : "");
			}
			if (k === "tracking" && r.dhl)
				return `<button class="ln-source-link ln-track-link" type="button" data-line="${index}">
				${value} <span>${tr(progressLabel(r.dhl))}</span></button>`;
			if (k === "label" || (excel && k === "tracking"))
				return `<button class="ln-source-link" type="button" data-line="${index}" title="${tr(
					"查看原表记录"
				)}">${value || tr("查看原表记录")}</button>`;
			if (k === "matches") return r.matches.map(shipmentLink).join(" · ") || "–";
			if (k === "issues") return r.issues.map(tr).join(" · ") || "–";
			if (k === "mode" && !r.mode) return tr("待核对");
			if (k === "cost" && panels.canOpen("cost") && r.cost_reference)
				return `<button class="ln-open-cost" type="button" data-batch="${esc(
					r.cost_reference
				)}">${r.cost ? tr(r.cost) : tr("待关联")}</button>`;
			if (k === "name") {
				const details = r.detail
					.map((x) =>
						[
							x.order,
							x.item,
							x.qty + " " + x.unit,
							tr("实收数量") + " " + x.received,
							tr("草稿") + " " + x.draft,
						]
							.filter(Boolean)
							.map(esc)
							.join(" · ")
					)
					.join("<br>");
				return (
					shipmentLink(r.name) +
					(packing.enabled &&
					view !== "history" &&
					r.stage !== "已作废" &&
					r.detail.length
						? edit()
						: "") +
					(details
						? `<details><summary>${tr("货物与采购")}</summary>${details}</details>`
						: "")
				);
			}
			if (k === "stage")
				return `<span class="indicator-pill ${
					r.flags.includes("exception")
						? "red"
						: r.stage === "已到厂"
						? "green"
						: r.stage === "运输中"
						? "blue"
						: "gray"
				}">${tr(r.stage)}</span>`;
			if (k === "eta" && r.flags?.includes("late"))
				return `<strong class="text-danger">${value}</strong>`;
			return ["mode", "cost"].includes(k) && value ? tr(r[k]) : value || "–";
		};
		root.querySelector(".ln-table").classList.toggle("ln-grid", excel);
		root.querySelector(".ln-table").innerHTML = result.rows.length
			? `<table>
			<thead><tr>${fields.map(([, title]) => `<th>${tr(title)}</th>`).join("")}</tr></thead>
			<tbody>${result.rows
				.map(
					(row, index) =>
						`<tr>${fields
							.map(
								([k]) =>
									`<td data-col="${k}" title="${esc(cellValue(row, k))}">${cell(
										row,
										k,
										index
									)}</td>`
							)
							.join("")}</tr>`
				)
				.join("")}</tbody></table>`
			: `<div class="ln-empty">${tr(
					excel ? "未找到匹配的原表记录" : "当前条件下没有物流单"
			  )}</div>`;
		$find("range").textContent = result.rows.length
			? start + 1 + " – " + (start + result.rows.length) + " / " + result.total
			: "0";
		$find("prev").disabled = !start;
		$find("next").disabled = start + 50 >= result.total;
	}
	async function refresh(offset = 0) {
		if (editing) return;
		start = offset;
		const id = ++sequence;
		const url = new URL(location.href);
		if (url.pathname.endsWith("/logistics")) {
			if (view === "excel") url.searchParams.set("view", "excel");
			else url.searchParams.delete("view");
			if (url.href !== location.href) history.replaceState(history.state, "", url.href);
		}
		root.querySelectorAll("[data-mode]").forEach((btn) =>
			btn.setAttribute("aria-pressed", String(btn.dataset.mode === mode))
		);
		$find("history").setAttribute("aria-pressed", String(view === "history"));
		$find("info").textContent = __("加载中");
		try {
			const res = await request("_ledger.register", filters());
			if (id === sequence && !editing) render(res);
		} catch (e) {
			console.error(e);
			if (id === sequence) $find("info").textContent = __("加载失败，请重试");
		}
	}
	root.addEventListener("click", (event) => {
		const btn = event.target.closest("button");
		if (!btn || editing) return;
		if (btn.dataset.photos) return viewImages(JSON.parse(btn.dataset.photos));
		if (btn.hasAttribute("data-pack") || btn === $find("worksheet")) return openGrid(btn);
		if (btn.hasAttribute("data-goods")) return toggleGoods(btn);
		if (btn.hasAttribute("data-line")) return showSource(shown[btn.dataset.line]);
		if (btn.hasAttribute("data-mode")) {
			mode = btn.dataset.mode;
			if (!["history", "excel"].includes(view)) view = "";
		} else if (btn.hasAttribute("data-view"))
			view = view === btn.dataset.view ? "" : btn.dataset.view;
		else if (btn === $find("excel") || btn === $find("active") || btn === $find("history")) {
			view =
				btn === $find("excel")
					? "excel"
					: btn === $find("history") && view !== "history"
					? "history"
					: "";
			order = "";
			$find("status").value = "";
			if (view === "excel") company.set_value("");
		} else if (btn.dataset.batch) return panels.select("cost", btn.dataset.batch);
		else if (btn === $find("next")) return refresh(start + 50);
		else if (btn === $find("prev")) return refresh(Math.max(0, start - 50));
		else if (btn === $find("reset")) {
			mode = order = "";
			if (!["history", "excel"].includes(view)) view = "";
			for (const k of ["search", "status", "from", "to", "year", "source"])
				$find(k).value = "";
			company.set_value("");
		} else return;
		refresh();
	});
	$find("search").addEventListener(
		"input",
		frappe.utils.debounce(() => refresh(), 300)
	);
	for (const k of ["status", "from", "to", "year", "source"])
		$find(k).onchange = () => refresh();
	if (canCreate)
		page.set_primary_action(
			__("新建物流"),
			() => {
				const initial = {};
				if (mode) initial.mode = mode;
				if (company.get_value()) initial.company = company.get_value();
				frappe.new_doc("DLP Shipment", initial);
			},
			"add"
		);
	page.add_menu_item(__("刷新"), () => refresh(start));
	page.add_menu_item(__("导出当前筛选"), async () => {
		const res = await request("_ledger.register", { ...filters(), export: 1 });
		const fields = fieldsFor(res);
		const csv = (v) =>
			'"' +
			String(v ?? "")
				.replace(/^([\s]*[=+@-])/, "'$1")
				.replace(/"/g, '""') +
			'"';
		const lines = [
			fields.map(([, label]) => __(label)),
			...res.rows.map((r) => fields.map(([k]) => cellValue(r, k))),
		];
		const a = document.createElement("a");
		a.href = URL.createObjectURL(
			new Blob(["\uFEFF" + lines.map((r) => r.map(csv).join(",")).join("\r\n")], {
				type: "text/csv;charset=utf-8",
			})
		);
		a.download = "logistics.csv";
		a.click();
		setTimeout(() => URL.revokeObjectURL(a.href), 1000);
	});
	if (canCreate)
		page.add_menu_item(__("从钉钉关联"), () =>
			frappe.prompt(
				[
					{
						fieldtype: "Link",
						fieldname: "company",
						options: "Company",
						label: __("收货公司"),
						reqd: 1,
						default: company.get_value(),
					},
					{
						fieldtype: "Link",
						fieldname: "batch",
						options: "Overseas Cost Batch",
						label: __("钉钉物流批次"),
						get_query: () => ({ filters: { source_type: "oa_logistics" } }),
						reqd: 1,
					},
				],
				async (v) =>
					frappe.set_route("Form", "DLP Shipment", await request(".from_oa", v, "POST")),
				__("从钉钉关联")
			)
		);
	if (["System Manager", "Logistics Manager"].some((role) => frappe.user_roles.includes(role))) {
		page.add_menu_item(__("历史台账预览"), () =>
			frappe.prompt(
				[
					{
						fieldtype: "Link",
						fieldname: "company",
						options: "Company",
						label: __("收货公司"),
						reqd: 1,
						default: company.get_value(),
					},
					{
						fieldtype: "Attach",
						fieldname: "url",
						label: __("私有历史台账 XLSX"),
						reqd: 1,
						options: { restrictions: { allowed_file_types: [".xlsx"] } },
					},
				],
				async (v) => {
					const rows = await request("_import.preview", v, "POST");
					const d = new frappe.ui.Dialog({
						title: __("历史台账预览") + " · " + rows.length,
						size: "large",
						fields: [{ fieldtype: "HTML", fieldname: "preview" }],
						primary_action_label: __("将勾选行归档"),
						primary_action: async () => {
							const keys = d.$wrapper
								.find("input[data-pos]:checked")
								.toArray()
								.map((el) => rows[el.dataset.pos].review);
							await request(
								"_import.archive",
								{ ...v, keys: JSON.stringify(keys) },
								"POST"
							);
							d.hide();
							view = "history";
							refresh();
						},
					});
					d.fields_dict.preview.$wrapper.html(`<p>${tr(
						"归档不创建订单、库存或费用，每次最多勾选100行"
					)}</p>
				<table class="table"><tbody>${rows
					.map(
						(r, i) => `<tr><td><input type="checkbox" data-pos="${i}" ${
							r.can_import ? "" : "disabled"
						}></td>
				<td>${esc(r.source_label)}</td><td>${tr(r.mode || "待核对")}</td><td>${esc(
							r.tracking || r.containers
						)}</td>
				<td>${r.issues.map(tr).join(" · ")}</td></tr>`
					)
					.join("")}</tbody></table>`);
					d.show();
				},
				__("历史台账预览")
			)
		);
	}
	wrapper.refresh_logistics = () => {
		if (editing) return;
		if (frappe.route_options?.purchase_order) {
			panels.select("ledger");
			order = frappe.route_options.purchase_order;
			frappe.route_options = null;
			view = mode = "";
			for (const k of ["search", "status", "from", "to"]) $find(k).value = "";
			company.set_value("");
		} else if (
			(frappe.route_options?.view || new URL(location.href).searchParams.get("view")) ===
			"excel"
		) {
			view = "excel";
			order = "";
			if (frappe.route_options?.view) delete frappe.route_options.view;
		}
		return refresh();
	};
};
frappe.pages.logistics.on_page_show = (wrapper) => wrapper.refresh_logistics();
