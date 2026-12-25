(function (root) {
	"use strict";
	const ws =
		typeof module === "object" && module.exports
			? require("./material_request_workspace.js")
			: root.DeepLinkERPMaterialRequestWorkspace;
	const { t, esc, field, number, unit } = ws;
	function requestCategory(doc, allowed, translate = t) {
		return translate(
			(allowed.has("custom_mes_issue_category") &&
				ws.categories[doc.custom_mes_issue_category]) ||
				(allowed.has("material_request_type") && doc.material_request_type) ||
				"—"
		);
	}
	function summaryHTML(doc, allowed, translate = t) {
		const pairs = [
			["custom_odt", "ODT", doc.custom_odt],
			[
				"custom_mes_issue_category",
				"申请类别",
				ws.categories[doc.custom_mes_issue_category] &&
					translate(ws.categories[doc.custom_mes_issue_category]),
			],
			[
				"custom_material_request_no",
				"MES申请号",
				doc.custom_material_request_no !== doc.name && doc.custom_material_request_no,
			],
		];
		if (
			!ws.categories[doc.custom_mes_issue_category] ||
			!allowed.has("custom_mes_issue_category")
		)
			pairs.push([
				"material_request_type",
				"申请类别",
				doc.material_request_type && translate(doc.material_request_type),
			]);
		const fields = pairs
			.filter(([key, , value]) => allowed.has(key) && value)
			.map(([, label, value]) => field(label, esc(value)))
			.join("");
		return fields ? `<dl class="dlp-mr-facts">${fields}</dl>` : "";
	}
	function setRequestTitle(frm, title) {
		if (!frm.page || !frm.doc.name || frm.doc.__islocal) return;
		const crumb = frm.page.$title_area?.find(".title-text-form");
		if (crumb?.length) {
			crumb.text(title).attr("title", title);
			const sidebar = frm.page.wrapper.find(
				".sidebar-meta-details .form-details.form-title-text"
			);
			sidebar.attr("data-copy", title).attr("title", title).find("span.bold").text(title);
		} else frm.page.set_title?.(esc(title), null, false, title);
		frm.page.set_title_sub?.("");
		const route = root.frappe.get_route?.();
		if (
			!route ||
			(route[0] === "Form" && route[1] === "Material Request" && route[2] === frm.doc.name)
		)
			root.frappe.utils.set_title(title);
		root.CustomFiltersDeskTabs?.set_form_title?.("Material Request", frm.doc.name, title);
	}
	function consumableHistory(wrapper, doc, current) {
		const section = wrapper.find("[data-mr-consumption]");
		async function load() {
			section.text(t("正在读取…"));
			try {
				const history = await ws.call("get_consumable_usage", { name: doc.name });
				if (!current()) return;
				const rows = history.rows || [];
				if (!history.verified) {
					section.text(t("请确认对应的 MES 补料记录"));
					return;
				}
				if (rows.length) {
					section.html(
						ws.table(
							[
								[
									"ODT",
									(r) =>
										r.erp
											? ws.orderLink(r.erp, { ...r, kind: "production" })
											: esc(r.odt || r.order_no || "—"),
								],
								["物料编码", () => esc(history.material_code)],
								["实际消耗数量", (r) => number(r.qty)],
								["单位", (r) => esc(unit(r.unit))],
								[
									"最近消耗时间",
									(r) =>
										esc(
											new Date(r.last_used).toLocaleString(
												ws.spanish()
													? "es-MX"
													: root.frappe.boot?.lang || "zh-CN"
											)
										),
								],
							],
							rows
						)
					);
					ws.bindOrders(section);
				} else
					section.text(
						t(
							history.unverified
								? "请确认消耗记录的所属公司"
								: "暂无已记录的 ODT 实耗"
						)
					);
				if (rows.length && history.unverified)
					section.append(
						root.$("<p class='text-muted'>").text(t("请确认消耗记录的所属公司"))
					);
			} catch (_) {
				if (current())
					section
						.empty()
						.append(
							root
								.$("<button type='button' class='btn btn-default btn-xs'>")
								.text(t("读取消耗记录失败，重试"))
								.on("click", load)
						);
			}
		}
		load();
	}
	function refresh(frm) {
		const layout = frm.layout?.wrapper;
		if (!layout?.length) return;
		let wrapper = frm.dlpMaterialRequestSummary;
		if (!wrapper)
			wrapper = frm.dlpMaterialRequestSummary = root
				.$('<section class="dlp-mr-workspace">')
				.prependTo(layout);
		const doc = frm.doc,
			version = (frm._mrRenderVersion || 0) + 1;
		frm._mrRenderVersion = version;
		const allowed = new Set(
			frm.meta.fields
				.filter(
					(df) =>
						!df.is_virtual &&
						root.frappe.perm.has_perm("Material Request", df.permlevel || 0, "read")
				)
				.map((df) => df.fieldname)
		);
		const initialTitle = ws.requestTitle(doc, {}, allowed);
		setRequestTitle(frm, initialTitle);
		wrapper.off(".dlpMR").off(".dlpOrder");
		const current = () => frm._mrRenderVersion === version && frm.doc.name === doc.name;
		const showOriginal = () => {
			layout.removeClass("dlp-mr-work-visible");
			wrapper.html(summaryHTML(doc, allowed));
		};
		if (
			doc.docstatus !== 1 ||
			!(
				doc.custom_material_request_no ||
				doc.custom_odt ||
				[
					"Material Issue",
					"Material Transfer for Manufacture",
					"Injection Molding Issuance",
				].includes(doc.material_request_type)
			)
		)
			return showOriginal();
		layout.addClass("dlp-mr-work-visible");
		const ready = root.DeepLinkERPMaterialRequestGrid?.takePicking?.(doc.name);
		if (!ready)
			wrapper.html(
				`<div class="dlp-mr-facts text-muted" role="status">${esc(t("正在读取…"))}</div>`
			);
		return (
			ready
				? Promise.resolve(ready)
				: ws.call("get_workspace", { names: [doc.name], detail: true })
		)
			.then((result) => {
				if (!current()) return;
				if (!result?.[doc.name]) return showOriginal();
				const data = result[doc.name];
				const requestedState = new URLSearchParams(root.location.search).get("pick_state");
				const state = {
					mode: "material",
					query: "",
					filter: Object.hasOwn(data.pick_labels || ws.pickLabels, requestedState)
						? requestedState
						: "",
				};
				const src = data.source;
				const consumable = data.request_kind === "consumable";
				const title = ws.requestTitle(doc, data, allowed);
				setRequestTitle(frm, title);
				const first = data.lines[0] || {};
				const facts = consumable
					? data.lines.length === 1
						? [
								field("物料名称", esc(ws.itemName(first.item_name))),
								field("物料编码", esc(first.item_code || "—")),
								field("需求数量", number(first.qty)),
								field("已发料数量", number(first.issued)),
								field("待发数量", number(first.pending)),
								field("单位", esc(unit(first.uom))),
						  ]
						: [
								field(
									"物料编码数",
									number(
										new Set(data.lines.map((l) => l.item_code).filter(Boolean))
											.size
									)
								),
						  ]
					: [
							field(
								"ODT",
								ws.orderLink(
									doc.name,
									src,
									allowed.has("custom_odt") ? doc.custom_odt : ""
								) || "—"
							),
							field("产品", esc(ws.localized(src?.product))),
							field("申请类别", esc(requestCategory(doc, allowed))),
					  ];
				const siblingLabel = (r) => r.custom_picking_request_no || t("未分配");
				const siblings = data.siblings || [];
				const requestSelect =
					siblings.length > 1
						? '<select class="form-control input-xs" data-mr-sibling aria-label="' +
						  esc(t("需求单号")) +
						  '">' +
						  siblings
								.map(
									(r) =>
										'<option value="' +
										esc(r.name) +
										'"' +
										(r.name === doc.name ? " selected" : "") +
										">" +
										esc(siblingLabel(r)) +
										"</option>"
								)
								.join("") +
						  "</select>"
						: esc(
								(allowed.has("custom_picking_request_no") &&
									doc.custom_picking_request_no) ||
									t("未分配")
						  );
				facts.unshift(field("需求单号", requestSelect));
				if (allowed.has("schedule_date"))
					facts.push(field("需求日期", esc(ws.date(doc.schedule_date))));
				const refs =
					(consumable ? "" : field("生产单关联", esc(ws.linkState(doc, data)))) +
					(allowed.has("custom_material_request_no") &&
					doc.custom_material_request_no !== doc.name
						? field("MES申请号", esc(doc.custom_material_request_no || "—"))
						: "") +
					(allowed.has("company") ? field("公司", esc(doc.company || "—")) : "") +
					(consumable ? "" : field("生产工序", esc(ws.stages(src))));
				wrapper.html(`<dl class="dlp-mr-facts">${facts.join("")}</dl>
    <div class="dlp-mr-section-title"><h5>${esc(t("领料清单"))}</h5>${
					data.lines.length > 1 ? ws.pickSearch() : ""
				}</div>
    <div data-mr-materials></div>${
		consumable
			? '<div class="dlp-mr-section-title"><h5>' +
			  esc(t("该物料的 ODT 实耗记录")) +
			  "</h5></div><div data-mr-consumption></div>"
			: ""
	}<details class="dlp-mr-refs"><summary>${esc(
					t("单据编号与来源")
				)}</summary><dl class="dlp-mr-facts">${refs}</dl><button type="button" class="btn btn-default btn-xs" data-mr-native aria-expanded="false">${esc(
					t("查看原始字段")
				)}</button></details>`);
				ws.bindOrders(wrapper);
				wrapper.on("change.dlpMR", "[data-mr-sibling]", (e) =>
					root.frappe.set_route("Form", "Material Request", e.currentTarget.value)
				);
				wrapper.on("click.dlpMR", "[data-mr-native]", (event) => {
					const show = layout.hasClass("dlp-mr-work-visible");
					layout.toggleClass("dlp-mr-work-visible", !show);
					root.$(event.currentTarget)
						.attr("aria-expanded", String(show))
						.text(t(show ? "收起原始字段" : "查看原始字段"));
				});
				ws.bindPicking(wrapper, data, state);
				if (consumable) consumableHistory(wrapper, doc, current);
				if (
					new URLSearchParams(root.location.search).get("mes_order") === "1" &&
					src?.kind === "production" &&
					frm._mrOpenedOrder !== doc.name
				) {
					frm._mrOpenedOrder = doc.name;
					ws.openOrder(doc.name);
				}
			})
			.catch(() => {
				if (!current()) return;
				showOriginal();
				wrapper.append(
					root
						.$('<button class="btn btn-default btn-xs" type="button">')
						.text(t("物料读取失败，重试"))
						.on("click", () => refresh(frm))
				);
			});
	}
	if (root.frappe?.ui?.form?.on && !root.DeepLinkERPMaterialRequestSummary) {
		root.DeepLinkERPMaterialRequestSummary = { refresh };
		// Frappe reuses the previous form and waits for other refresh handlers to finish.
		root.$(root.document).on("form-refresh.dlpMR", (_, frm) => {
			if (frm.doctype === "Material Request") refresh(frm);
		});
	}
	if (typeof module === "object" && module.exports)
		module.exports = { summaryHTML, refresh, materialsHTML: ws.pickingHTML };
})(globalThis);
