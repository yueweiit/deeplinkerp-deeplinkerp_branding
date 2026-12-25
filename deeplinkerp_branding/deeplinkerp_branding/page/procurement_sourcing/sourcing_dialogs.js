/* All actions use native controls and the same authenticated command path. */
function openAction(desk, method, key, offerId) {
	const doc = desk.doc;
	const name = doc?.name;
	const dialog = (title, fields, build, label = t("保存", "Guardar"), size) => {
		const exactAmounts = {};
		const form = new frappe.ui.Dialog({
			title,
			fields,
			size,
			primary_action_label: label,
			primary_action(values) {
				form.clear_alert();
				const args = build({ ...values, ...exactAmounts });
				if (typeof args === "string") return form.set_alert(args, "warning");
				return desk.write(method, args, form);
			},
		});
		const context = fields.find((f) => f.fieldname === "context");
		// ControlHTML renders df.options as a template; never put document text in it.
		if (context) form.fields_dict.context.$wrapper.html(context.sourcingHTML);
		for (const key of ["rate", "unit_extra"]) {
			const control = form.fields_dict[key];
			if (!control) continue;
			globalThis.DeepLinkERPPurchasePayments.formatNumericInput(control);
			let entered;
			control.$input
				.on("input", () => {
					entered = control.get_input_value();
					exactAmounts[key] = control.parse(entered);
				})
				.on("focus", () => {
					if (entered !== undefined) control.$input.val(entered);
				})
				.on("blur", () => {
					if (entered !== undefined) control.set_formatted_input(exactAmounts[key]);
				});
		}
		form.show();
		return form;
	};
	const company = () => link("company", t("子公司", "Empresa"), "Company", { reqd: 1 });
	if (method === "create_manual") {
		const operationId = crypto.randomUUID();
		return dialog(
			t("新建采购需求", "Nueva solicitud de compra"),
			[
				{
					fieldtype: "Data",
					fieldname: "title",
					label: t("采购内容", "Concepto de compra"),
					reqd: 1,
				},
				{
					...company(),
					default: desk.filters.company || frappe.defaults.get_user_default("Company"),
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Date",
					fieldname: "due_date",
					label: t("需要日期", "Fecha requerida"),
				},
				link("currency", t("需求币种", "Moneda de la solicitud"), "Currency", {
					filters: { enabled: 1 },
				}),
				{ fieldtype: "Section Break" },
				itemGrid(),
				...(desk.groupContext?.settlement ? window.DLPPurchaseContracts.fields() : []),
			],
			(v) => {
				const lines = demandLines(v.lines);
				return typeof lines === "string"
					? lines
					: {
							operation_id: operationId,
							company: v.company,
							title: v.title,
							due_date: v.due_date,
							currency: v.currency,
							lines,
							...(desk.groupContext?.settlement
								? { contract: window.DLPPurchaseContracts.collect(v) }
								: {}),
					  };
			},
			t("发起需求", "Crear solicitud"),
			"large"
		);
	}
	if (method === "set_trade_payment")
		return dialog(
			t("付款条件", "Condiciones de pago"),
			tradePaymentFields(doc.approval_flow.trade_payment),
			(v) => ({
				name,
				version: doc.trade_payment_version,
				trade_payment: collectTradePayment(v),
			})
		);
	if (method === "set_contracting_company")
		return dialog(
			businessUnitLabel,
			[{ ...company(), label: businessUnitLabel, default: doc.company }],
			(v) => ({ name, company: v.company })
		);
	if (method === "correct_request") {
		const line = doc.lines.find((l) => l.key === key);
		const add = !line && doc.source_type === "OA" && !doc.lines.some((l) => l.source);
		const fields = doc.company || doc.unit ? [] : [company()];
		if (line) {
			fields.push(
				info(`${itemLabel(line)} · ${quantity(line)}`),
				{ ...itemLink(), default: line.item_code, read_only: Number(!!line.can_recode) },
				{ ...unitLink(), default: line.uom }
			);
			if (!(doc.source_type === "OA" && line.source?.qty > 0))
				fields.push({ ...qtyField(), default: line.qty || undefined });
		} else if (add) {
			fields.push(
				info(
					t(
						"原单未提供结构化明细。以下物料将作为采购补录保存。",
						"El origen no contiene partidas estructuradas. Estos artículos se registrarán como captura de compras."
					)
				),
				itemGrid(true)
			);
		}
		if (!fields.length) return;
		return dialog(
			t("补全采购资料", "Completar datos de compra"),
			fields,
			(v) => {
				const args = {
					name,
					...(!doc.company && !doc.unit ? { company: v.company } : {}),
				};
				if (line) {
					if (Object.hasOwn(v, "qty") && !(v.qty > 0))
						return t("请输入实际正数量。", "Indica una cantidad real mayor que cero.");
					args.lines = [
						{
							key: line.key,
							...(!line.can_recode ? { item_code: v.item_code } : {}),
							uom: v.uom,
							...(v.qty == null ? {} : { qty: v.qty }),
						},
					];
				} else if (
					add &&
					(!args.company || v.lines?.some((r) => r.item_code || r.qty || r.uom))
				) {
					args.add_lines = demandLines(v.lines, true);
					if (typeof args.add_lines === "string") return args.add_lines;
				}
				return args;
			},
			t("保存补录", "Guardar datos"),
			add ? "large" : undefined
		);
	}
	if (method === "save_offer") {
		if (key === "monthly" && doc.service) {
			if (!doc.company)
				return frappe.msgprint(
					t(
						"引用服务合同需先确定签约公司。",
						"Para usar el contrato se requiere una empresa contratante."
					)
				);
			return monthlyQuotation(doc, dialog);
		}
		if (key === "native") return nativeQuotationDialog(doc, dialog);
		if (key === "revise") {
			const old = doc.offers.find((o) => o.id === offerId && !o.monthly && validOffer(o));
			if (old) return reviseQuotationDialog(doc, dialog, old);
			return;
		}
		return manualQuotationDialog(doc, dialog);
	}
	if (method === "start_demand_review") {
		const fields =
			doc.source_type === "Manual"
				? [
						{
							fieldtype: "Data",
							fieldname: "title",
							label: t("采购用途", "Uso"),
							default: doc.title || "",
							reqd: 1,
						},
				  ]
				: [];
		const note = fields.length
			? ""
			: notice(
					t(
						"按原物料需求确认待采购数量。",
						"Se confirmarán las cantidades de la solicitud de materiales."
					)
			  );
		const names = previewReviewers(doc);
		return dialog(
			submitDemandLabel,
			[info((names ? notice(names) : "") + note), ...fields],
			(v) => ({ name, title: v.title }),
			submitDemandLabel
		);
	}
	if (method === "continue_purchase") {
		if (doc.can_recheck_dingtalk) {
			const label = t("核对并更新需求", "Verificar y actualizar la requisición");
			return dialog(
				label,
				[
					info(
						t(
							"原单有变化时会重新送审，旧报价保留记录但不再沿用。",
							"Si cambió la solicitud original, se enviará a una nueva autorización. Las cotizaciones anteriores quedarán en el historial."
						)
					),
				],
				() => ({ name, source_version: doc.source_version }),
				label
			);
		}
		const items = table(
			[
				t("物料名称 / 规格", "Artículo / especificación"),
				t("需求数量", "Cantidad solicitada"),
			],
			doc.lines.map(
				(line) =>
					`<tr><td>${itemLabel(line)}</td><td class="src-num">${quantity(
						line
					)}</td></tr>`
			)
		);
		const prompt =
			previewReviewers(doc) || t("审批通过后可报价。", "Podrás cotizar tras la aprobación.");
		const form = dialog(
			submitDemandLabel,
			[
				info(`<div class="dlp-sourcing src-confirm">
			<div>${esc(doc.company)} · ${esc(doc.source_ref?.business_id)}</div><p>${esc(
					prompt
				)}</p>${items}</div>`),
			],
			() => ({ name, source_version: doc.source_version }),
			submitDemandLabel
		);
		if (canCode(doc)) {
			form.set_secondary_action_label(t("填写编码", "Asignar códigos"));
			form.set_secondary_action(() => {
				form.hide();
				return frappe.set_route(route, name);
			});
		}
		return form;
	}
	const reason = (label, required = false) => ({
		fieldtype: "Small Text",
		fieldname: "reason",
		label,
		reqd: Number(required),
	});
	if (method === "select_offer") {
		const offer = doc.offers.find(
			(o) => o.id === offerId && o.line_key === key && validOffer(o)
		);
		if (!offer) return;
		return dialog(
			t("选用供应商报价", "Elegir cotización"),
			[
				info(
					`${itemLabel(doc.lines.find((l) => l.key === key))} · ${esc(
						offer.supplier
					)} · ${money(offer.rate, offer.currency, 9)}`
				),
				reason(t("选商说明（可选）", "Motivo de selección (opcional)")),
			],
			(v) => ({ name, line_key: key, offer_id: offer.id, reason: v.reason }),
			t("选用报价", "Elegir cotización")
		);
	}
	if (method === "submit_selection") {
		const who = previewReviewers(doc, "award");
		const result = doc.unit
			? t(
					"通过后请选择签约公司，按供应商和币种生成草稿。",
					"Tras la aprobación, elige la empresa para generar los borradores por proveedor y moneda."
			  )
			: doc.assigned_by_line || doc.group_request || doc.lines.some((l) => l.splits?.length)
			? t(
					"通过后按供应商和币种自动生成采购订单草稿。",
					"Al aprobar se generarán borradores por proveedor y moneda."
			  )
			: t("通过后由采购员建单。", "Compras generará la orden después de la aprobación.");
		return dialog(
			t("选商送审", "Enviar selección a aprobación"),
			[info((who ? notice(who) : "") + result)],
			() => ({ name }),
			submitDemandLabel
		);
	}
	if (method === "decide_selection" && ["Approve", "Reject"].includes(key)) {
		const reject = key === "Reject";
		const label = reject
			? t("退回比价", "Devolver a cotización")
			: t("审批通过", "Aprobar selección");
		return dialog(
			label,
			[
				info(esc(doc.title || name)),
				reason(
					reject
						? t("退回原因", "Motivo de devolución")
						: t("审批意见（可选）", "Comentario de aprobación (opcional)"),
					reject
				),
			],
			(v) => ({ name, decision: key, reason: v.reason, submission_id: doc.submission_id }),
			label
		);
	}
	if (method === "create_draft_orders") {
		const form = dialog(
			t("生成采购订单草稿", "Generar borradores de compra"),
			[
				info(
					t(
						"按已批准的供应商和币种生成采购订单草稿。",
						"Se generarán borradores de orden por proveedor y moneda según la selección aprobada."
					)
				),
				...(doc.unit
					? [
							info("BU · " + esc(doc.unit)),
							{
								...company(),
								label: t("签约公司", "Empresa contratante"),
								onchange: () => !doc.service && form.set_value("warehouse", ""),
							},
							...(!doc.service
								? [
										link(
											"warehouse",
											t("计划仓库", "Almacén previsto"),
											"Warehouse",
											{
												reqd: 0,
												depends_on: "eval:doc.company",
												description: t(
													"没有默认仓时请选择。这里只做计划，不入库。",
													"Selecciona si no hay uno predeterminado. No registra existencias."
												),
												get_query: () => ({
													filters: {
														company: form.get_value("company"),
														disabled: 0,
														is_group: 0,
													},
												}),
											}
										),
								  ]
								: []),
					  ]
					: []),
			],
			(v) =>
				doc.unit
					? {
							name,
							company: v.company,
							warehouse: v.warehouse || "",
							submission_id: doc.submission_id,
					  }
					: { name },
			t("生成草稿", "Generar borradores")
		);
		return form;
	}
	if (method === "reopen_selection") {
		return dialog(
			t("撤回选商方案", "Retirar selección"),
			[
				info(
					t(
						"原方案保留在记录中。再次下单前需要重新选价并提交审批。",
						"La selección anterior queda en el historial. Deberás volver a elegir y solicitar aprobación antes de generar órdenes."
					)
				),
				reason(t("撤回原因", "Motivo del retiro"), true),
			],
			(v) => ({ name, reason: v.reason }),
			t("撤回方案", "Retirar selección")
		);
	}
}

function reviseQuotationDialog(doc, dialog, old) {
	const line = doc.lines.find((l) => l.key === old.line_key);
	const change = t("修改单价及条款", "Editar precio y condiciones");
	const warning =
		line.selected_offer === old.id || line.splits?.some((p) => p.offer_id === old.id)
			? notice(
					t(
						"改价或修改条款后，需要重新选商。",
						"Si modificas el precio o las condiciones, debes volver a elegir proveedor."
					)
			  )
			: "";
	return dialog(
		change,
		[
			info(
				`${itemLabel(line)} · ${quantity(line)} · ${esc(old.supplier)} · ${money(
					old.rate,
					old.currency,
					9
				)}${warning}`
			),
			{
				fieldtype: "Float",
				fieldname: "rate",
				reqd: 1,
				precision: 9,
				label: t("未税单价", "Precio sin IVA"),
				default: old.rate,
			},
			...offerFields({ expiry: true })
				.slice(1)
				.map((f) => ({ ...f, default: old[f.fieldname] ?? undefined })),
		],
		(v) =>
			offerArgs(
				doc,
				{ ...v, line_key: line.key },
				{
					supplier: old.supplier,
					currency: old.currency,
					rate: v.rate,
					valid_until: v.valid_until || null,
					previous: old.id,
				}
			),
		t("保存修改", "Guardar cambios")
	);
}

function manualQuotationDialog(doc, dialog) {
	const item = lineSelector(doc);
	const automatic = {};
	let form;
	const selectItem = () => {
		if (!form) return;
		const key = form.get_value("line_key");
		const line = doc.lines.find((l) => l.key === key);
		form.fields_dict.line_key.set_description(
			line ? [quantity(line), esc(quoteSpec(line))].filter(Boolean).join(" · ") : ""
		);
		for (const field of ["supplier", "currency"]) {
			const current = form.get_value(field);
			if (current && current !== automatic[field]) continue;
			const value = doc.quote_defaults?.[key]?.[field] || "";
			automatic[field] = value;
			if ((current || "") !== value) form.set_value(field, value);
		}
	};
	form = dialog(
		t("录入供应商报价", "Registrar cotización"),
		[
			...quoteRow(
				{ ...item, onchange: selectItem },
				link("supplier", t("供应商", "Proveedor"), "Supplier", {
					reqd: 1,
					filters: { disabled: 0 },
				}),
				link("currency", t("币种", "Moneda"), "Currency", {
					reqd: 1,
					filters: { enabled: 1 },
				}),
				{
					fieldtype: "Float",
					fieldname: "rate",
					reqd: 1,
					precision: 9,
					label: t("未税单价", "Unitario sin impuestos"),
				}
			),
			...offerFields({ expiry: true }),
		],
		(v) => {
			if (
				doc.offers.some(
					(o) =>
						o.line_key === v.line_key &&
						o.supplier === v.supplier &&
						o.currency === v.currency &&
						validOffer(o)
				)
			)
				return t(
					"已有报价，请从原报价行修改。",
					"Edita la cotización desde su partida original."
				);
			if (!(v.rate > 0))
				return t("报价单价须大于零。", "El precio cotizado debe ser mayor que cero.");
			return offerArgs(doc, v, {
				supplier: v.supplier,
				currency: v.currency,
				rate: v.rate,
				valid_until: v.valid_until || null,
			});
		},
		t("保存报价", "Guardar cotización"),
		"large"
	);
	selectItem();
	return form;
}

function quoteRow(...fields) {
	return [
		{ fieldtype: "Section Break", fieldname: "dlp_quote_main" },
		...fields.flatMap((field, i) => (i ? [{ fieldtype: "Column Break" }, field] : [field])),
	];
}

function quoteSpec(line) {
	if (line.specification) return line.specification;
	return line.display_specification
		? t("钉钉原单规格", "Especificación de DingTalk") + " · " + line.display_specification
		: "";
}

function lineSelector(doc) {
	const lines = doc.demand_approval
		? doc.lines.filter((l) => l.item_code && l.qty && l.uom)
		: doc.lines;
	return {
		fieldtype: "Select",
		fieldname: "line_key",
		reqd: 1,
		label: doc.service ? t("服务名称", "Servicio") : t("物料", "Artículo"),
		default: lines.length === 1 ? lines[0].key : "",
		options: [
			...(lines.length === 1 ? [] : [""]),
			...lines.map((line, i) => {
				const label =
					line.display_name ||
					line.item_name ||
					line.source?.item_name ||
					line.item_code ||
					line.key;
				const spec = quoteSpec(line);
				return {
					value: line.key,
					label: esc(
						[
							`${i + 1}. ${label}`,
							!doc.service && line.item_code !== label && line.item_code,
							spec !== label && spec,
							`${number(line.qty)} ${line.uom || ""}`,
						]
							.filter(Boolean)
							.join(" · ")
					),
				};
			}),
		],
	};
}

function offerFields({ expiry = false, includeLead = true } = {}) {
	return [
		{
			fieldtype: "Section Break",
			label: t("更多报价信息", "Más datos de la cotización"),
			collapsible: 1,
		},
		...(expiry
			? [
					{
						fieldtype: "Date",
						fieldname: "valid_until",
						label: t("有效至", "Vigente hasta"),
					},
			  ]
			: []),
		{
			fieldtype: "Float",
			fieldname: "unit_extra",
			precision: 9,
			label: t(
				"单位运杂及关税（未知留空）",
				"Flete y arancel por unidad (en blanco si se desconoce)"
			),
		},
		...(includeLead
			? [
					{
						fieldtype: "Data",
						fieldname: "lead_days",
						label: t("交期（天）", "Plazo de entrega (días)"),
					},
			  ]
			: []),
		{
			fieldtype: "Small Text",
			fieldname: "note",
			label: t("报价备注", "Nota de la cotización"),
		},
	];
}

function offerArgs(doc, values, nativeTerms) {
	const days = String(values.lead_days ?? "").trim();
	if (days && !/^\d+$/.test(days))
		return t(
			"交期须为非负整数天。",
			"El plazo debe ser un número entero de días, igual o mayor que cero."
		);
	if (values.unit_extra < 0)
		return t("单位附加费用不能为负数。", "El gasto por unidad no puede ser negativo.");
	return {
		name: doc.name,
		line_key: values.line_key,
		...nativeTerms,
		...(doc.modified ? { quote_version: String(doc.modified) } : {}),
		...(doc.demand_approval ? { demand_revision: doc.demand_approval.revision } : {}),
		unit_extra: values.unit_extra ?? null,
		lead_days: days ? Number(days) : null,
		note: values.note,
	};
}

function nativeQuotationDialog(doc, dialog) {
	let quote, form;
	const matches = (line, row) =>
		line &&
		line.item_code === row.item_code &&
		line.uom === row.uom &&
		Number(line.qty) === Number(row.qty);
	const updateRows = () => {
		if (!form) return;
		const line = doc.lines.find((l) => l.key === form.get_value("line_key"));
		const rows = quote?.items.filter((r) => matches(line, r)) || [];
		form.set_df_property("supplier_quotation_item", "options", [
			"",
			...rows.map((r) => ({
				value: r.name,
				label: esc(
					[
						`#${r.idx}`,
						r.item_name !== r.item_code && r.item_name,
						r.item_code,
						r.description &&
							r.description !== r.item_name &&
							globalThis.strip_html(r.description),
						`${number(r.qty)} ${r.uom}`,
						`${number(r.rate, 2)} ${quote.currency}`,
					]
						.filter(Boolean)
						.join(" · ")
				),
			})),
		]);
		form.set_value("supplier_quotation_item", rows.length === 1 ? rows[0].name : "");
		const terms = quote
			? `${esc(quote.supplier)} · ${esc(quote.currency)} · ${t(
					"有效至",
					"Vigente hasta"
			  )}: ${esc(quote.valid_till || "—")}`
			: "";
		form.fields_dict.context.$wrapper.html(
			terms +
				(quote && !rows.length
					? notice(
							t(
								"没有物料、数量和单位均匹配的报价行。",
								"Ninguna partida coincide en artículo, cantidad y unidad."
							)
					  )
					: "")
		);
	};
	const chooseQuote = async () => {
		if (!form) return;
		const selected = form.get_value("supplier_quotation");
		quote = null;
		updateRows();
		if (!selected) return;
		try {
			const data = await frappe.db.get_doc("Supplier Quotation", selected);
			if (form.get_value("supplier_quotation") !== selected) return;
			if (data.docstatus !== 1 || data.company !== doc.company) throw new Error("Quotation");
			quote = data;
			updateRows();
		} catch {
			if (form.get_value("supplier_quotation") === selected)
				form.set_alert(failed, "warning");
		}
	};
	form = dialog(
		t("引用已提交供应商报价", "Usar cotización de proveedor enviada"),
		[
			...quoteRow(
				{ ...lineSelector(doc), onchange: updateRows },
				link(
					"supplier_quotation",
					t("供应商报价单", "Cotización de proveedor"),
					"Supplier Quotation",
					{
						reqd: 1,
						onchange: chooseQuote,
						filters: { company: doc.company, docstatus: 1 },
					}
				),
				{
					fieldtype: "Select",
					fieldname: "supplier_quotation_item",
					reqd: 1,
					options: [""],
					label: t("报价明细", "Partida cotizada"),
				}
			),
			{ fieldtype: "Section Break" },
			info(""),
			...offerFields({ includeLead: false }),
		],
		(v) => {
			const line = doc.lines.find((l) => l.key === v.line_key);
			const row = quote?.items.find(
				(r) => r.name === v.supplier_quotation_item && matches(line, r)
			);
			if (!row || quote.name !== v.supplier_quotation)
				return t(
					"请选择匹配的报价明细。",
					"Elige una partida de cotización que coincida."
				);
			return offerArgs(doc, v, {
				supplier: quote.supplier,
				currency: quote.currency,
				rate: row.rate,
				valid_until: quote.valid_till || null,
				supplier_quotation: quote.name,
				supplier_quotation_item: row.name,
			});
		},
		t("保存报价", "Guardar cotización"),
		"large"
	);
	return form;
}

function link(fieldname, label, options, { filters, ...rest } = {}) {
	return {
		fieldtype: "Link",
		fieldname,
		label,
		options,
		only_select: 1,
		...rest,
		...(filters ? { get_query: () => ({ filters }) } : {}),
	};
}
function info(html) {
	return { fieldtype: "HTML", fieldname: "context", sourcingHTML: html };
}
function itemLink() {
	return link("item_code", t("物料", "Artículo"), "Item", {
		reqd: 1,
		filters: { disabled: 0, is_purchase_item: 1, has_variants: 0 },
	});
}
function unitLink() {
	return link("uom", t("单位", "Unidad"), "UOM", {
		reqd: 1,
		on_make(control) {
			// Same query as a native PO item; Purchase User need not read the UOM master.
			control.get_query = () => ({
				query: "erpnext.controllers.queries.get_item_uom_query",
				filters: {
					item_code:
						control.doc?.item_code || control.layout?.get_value?.("item_code") || "",
				},
			});
		},
	});
}
function qtyField() {
	return {
		fieldtype: "Float",
		fieldname: "qty",
		label: t("需求数量", "Cantidad solicitada"),
		reqd: 1,
		precision: 9,
		formatter: (value) => (value == null || value === "" ? "" : number(value)),
		on_make(control) {
			const nativeFormat = control.format_for_input.bind(control);
			control.format_for_input = (value) =>
				value == null || value === ""
					? ""
					: nativeFormat(value).replace(/([.,])(\d{9})$/, (_, separator, digits) => {
							const fraction = digits.replace(/0+$/, "");
							return fraction ? separator + fraction : "";
					  });
		},
	};
}

const supplementKey = () => "supplement:" + crypto.randomUUID();

function itemGrid(supplemental = false) {
	return {
		fieldtype: "Table",
		fieldname: "lines",
		label: t("需求物料", "Artículos solicitados"),
		in_place_edit: 1,
		data: [supplemental ? { key: supplementKey() } : {}],
		...(supplemental
			? {
					on_add_row(idx) {
						this.data[idx - 1].key = supplementKey();
					},
			  }
			: {}),
		fields: [itemLink(), qtyField(), unitLink()].map((field, i) => ({
			...field,
			in_list_view: 1,
			columns: i === 0 ? 4 : 3,
		})),
	};
}

function demandLines(rows, supplemental = false) {
	if (!rows?.length || rows.some((r) => !r.item_code || !(r.qty > 0) || !r.uom)) {
		return t(
			"请逐行选择物料、单位并填写实际正数量。",
			"Indica artículo, unidad y una cantidad real mayor que cero en cada partida."
		);
	}
	return rows.map((row) => ({
		...(supplemental ? { key: (row.key ||= supplementKey()) } : {}),
		item_code: row.item_code,
		qty: row.qty,
		uom: row.uom,
	}));
}
