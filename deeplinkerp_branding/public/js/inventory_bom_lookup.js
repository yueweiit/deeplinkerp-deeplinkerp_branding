(function (root) {
	"use strict";

	const service = "deeplinkerp_branding.services.inventory_bom_lookup.";

	class ProductBomLookup {
		constructor(company) {
			this.company = company;
			this.request = 0;
			this.dialog = new frappe.ui.Dialog({
				title: __("按产品查用料"),
				size: "extra-large",
				fields: [
					{
						fieldname: "product",
						fieldtype: "Autocomplete",
						label: __("产品系列"),
						options: [],
					},
					{ fieldname: "keyword", fieldtype: "Data", label: __("手机型号 / SKU") },
					{ fieldtype: "Column Break" },
					{
						fieldname: "sku",
						fieldtype: "Select",
						label: __("产品 SKU"),
						options: [""],
					},
					{
						fieldname: "printing",
						fieldtype: "Select",
						label: __("是否打印"),
						options: [
							{ value: "", label: __("全部") },
							{ value: "No", label: __("不打印") },
							{ value: "Yes", label: __("打印") },
						],
					},
					{ fieldtype: "Section Break" },
					{
						fieldname: "bom",
						fieldtype: "Select",
						label: __("物料清单版本"),
						options: [""],
						hidden: 1,
					},
					{ fieldtype: "Column Break" },
					{
						fieldname: "bom_view",
						fieldtype: "Select",
						label: __("用料层级"),
						default: "exploded",
						options: [
							{ value: "exploded", label: __("底层物料") },
							{ value: "direct", label: __("直接用料") },
						],
					},
					{ fieldtype: "Section Break" },
					{ fieldname: "result", fieldtype: "HTML" },
				],
				primary_action_label: __("查找 SKU"),
				primary_action: () => this.search(),
			});
			const fields = this.dialog.fields_dict;
			fields.product.df.onchange = () => this.search();
			fields.keyword.$input.on("keydown", (event) => {
				if (event.key !== "Enter") return;
				event.preventDefault();
				this.search();
			});
			fields.sku.df.onchange = fields.printing.df.onchange = () => {
				if (!this.updating) this.readStock();
			};
			fields.bom.df.onchange = fields.bom_view.df.onchange = () => {
				if (!this.updating) this.readStock(this.dialog.get_value("bom"));
			};
			this.dialog.onhide = () => {
				this.request++;
			};
		}

		async open() {
			this.dialog.show();
			await this.search();
		}

		async search() {
			const product = this.dialog.get_value("product") || "";
			const keyword = this.dialog.get_value("keyword") || "";
			const request = ++this.request;
			this.setCatalogLoading(true);
			this.renderMessage(__("正在读取库存…"));
			this.dialog.set_df_property("bom", "hidden", 1);
			try {
				const { message } = await frappe.call({
					method: service + "get_bom_catalog",
					args: { company: this.company, product, keyword },
				});
				if (request !== this.request) return;
				const productField = this.dialog.fields_dict.product;
				root.InventoryDetail.setInventoryProductOptions(
					productField,
					message.products.map((entry) =>
						entry.code ? { value: entry.code, label: entry.product } : entry.product
					)
				);
				const items = message.items;
				const options = items.map((item) => ({
					value: item.name,
					label: escapeText(
						[item.name, item.item_name, item.custom_specifications]
							.filter(Boolean)
							.join(" · ")
					),
				}));
				const matches = items.filter(
					(item) => item.name === keyword || item.custom_sku === keyword
				);
				const selected =
					items.length === 1
						? items[0].name
						: matches.length === 1
						? matches[0].name
						: "";
				await this.replaceOptions("sku", options, selected);
				if (request !== this.request) return;
				if (selected) {
					this.setCatalogLoading(false);
					await this.readStock();
					return;
				}
				this.renderMessage(
					product || keyword
						? items.length
							? __("请选择产品 SKU。")
							: __("没有匹配的产品 SKU。")
						: __("请选择产品系列，或输入手机型号或 SKU。")
				);
				if (message.truncated)
					this.renderMessage(__("请选择产品 SKU，或输入更具体的型号。"));
			} catch (error) {
				if (request === this.request)
					this.renderMessage(error.message || __("库存明细读取失败。"));
			} finally {
				if (request === this.request) this.setCatalogLoading(false);
			}
		}

		setCatalogLoading(loading) {
			this.catalogLoading = loading;
			for (const name of ["sku", "bom", "printing", "bom_view"]) {
				this.dialog.set_df_property(name, "read_only", Number(loading));
			}
		}

		async replaceOptions(name, options, selected = "") {
			this.updating = true;
			try {
				this.dialog.set_df_property(name, "options", ["", ...options]);
				await this.dialog.set_value(name, selected);
			} finally {
				this.updating = false;
			}
		}

		async readStock(bom = "") {
			if (this.catalogLoading) return;
			const itemCode = this.dialog.get_value("sku");
			if (!itemCode) return this.renderMessage(__("请选择产品 SKU。"));
			const request = ++this.request;
			this.renderMessage(__("正在读取库存…"));
			try {
				const { message } = await frappe.call({
					method: service + "get_inventory_bom_stock",
					args: {
						company: this.company,
						item_code: itemCode,
						bom,
						view: this.dialog.get_value("bom_view") || "exploded",
						printing: this.dialog.get_value("printing") || "",
					},
				});
				if (request !== this.request) return;
				const versions = message.version_details.map((version) => ({
					value: version.name,
					label: escapeText(
						[
							version.route ? __(version.route) : "",
							version.reference || version.name,
							version.printing === "Yes"
								? __("打印")
								: version.printing === "No"
								? __("不打印")
								: "",
						]
							.filter(Boolean)
							.join(" · ")
					),
				}));
				await this.replaceOptions("bom", versions, message.bom);
				if (request !== this.request) return;
				this.dialog.set_df_property(
					"bom",
					"label",
					__(message.source === "mes" ? "工艺路线" : "物料清单版本")
				);
				this.dialog.set_df_property("bom", "hidden", message.versions.length < 2 ? 1 : 0);
				this.dialog.set_df_property(
					"bom_view",
					"hidden",
					message.source === "mes" ? 1 : 0
				);
				this.dialog.fields_dict.result.$wrapper.html(renderResult(message));
			} catch (error) {
				if (request === this.request)
					this.renderMessage(error.message || __("库存明细读取失败。"));
			}
		}

		renderMessage(message) {
			this.dialog.fields_dict.result.$wrapper.html(
				`<p role="status">${escapeText(message)}</p>`
			);
		}
	}

	function renderResult(data) {
		const review = data.issues.includes("mes_recipe_review")
			? `<p role="status">${escapeText(__("MES 配方待核对。"))}</p>`
			: "";
		if (!data.versions.length) {
			if (data.issues.includes("mes_unavailable")) {
				return `<p role="status">${escapeText(
					__("暂时无法读取 MES 用料，请稍后重试。")
				)}</p>`;
			}
			return (
				review ||
				`<p role="status">${escapeText(
					data.has_mexico_bom
						? __("所选打印条件没有已确认的 BOM。")
						: __("墨西哥 BOM 待维护")
				)}</p>`
			);
		}
		const fromMes = data.source === "mes";
		if (!data.bom)
			return (
				review +
				`<p role="status">${escapeText(
					__(fromMes ? "请选择是否打印或工艺路线。" : "请选择物料清单版本。")
				)}</p>`
			);
		const version = data.version_details.find((entry) => entry.name === data.bom);
		const route = version?.route;
		const view = fromMes
			? __("MES 路线用料")
			: __(data.view === "direct" ? "直接用料" : "底层物料");
		const heading = `<div class="id-bom-version">
			<strong>${escapeText(version?.reference || data.bom)}</strong>${
			route ? " · " + escapeText(__(route)) : ""
		} · ${escapeText(view)}
			</div>`;
		const warning = data.issues.includes("sub_bom_review")
			? __("子 BOM 待核对，当前显示直接用料。")
			: data.issues.includes("invalid_output_quantity")
			? __("BOM 产出量待维护。")
			: "";
		const note = review + (warning ? `<p role="status">${escapeText(warning)}</p>` : "");
		if (!data.rows.length)
			return heading + note + `<p>${escapeText(__("没有可见的用料记录。"))}</p>`;
		const columns = ["物料编码", "物料名称", "每单位用量", "库存单位", "实时库存", "库位"];
		return (
			heading +
			note +
			`<div class="id-bom-table"><table class="table table-bordered">
			<thead><tr>${columns
				.map((label) => `<th scope="col">${escapeText(__(label))}</th>`)
				.join("")}</tr></thead>
			<tbody>${data.rows.map(renderRow).join("")}</tbody></table></div>`
		);
	}

	function renderRow(row) {
		const quantity =
			row.actual_qty == null
				? row.item_missing
					? __("ERP 无物料档案")
					: row.is_stock_item
					? __("无可见库位")
					: __("非库存物料")
				: root.InventoryDetail.formatQuantity(row.actual_qty, row.stock_uom);
		const locations = row.locations
			.map((slot) =>
				[
					slot.location,
					slot.location &&
						root.InventoryDetail.formatQuantity(slot.actual_qty, row.stock_uom),
				]
					.filter(Boolean)
					.map(escapeText)
					.join(" · ")
			)
			.filter(Boolean)
			.join("<br>");
		const useQty = Number(row.usage_per_unit).toLocaleString(undefined, {
			maximumFractionDigits: 8,
		});
		return `<tr><td>${escapeText(row.item_code)}</td><td>${escapeText(row.item_name)}</td>
			<td>${escapeText(useQty)} ${escapeText(row.usage_uom)}
				</td>
			<td>${escapeText(row.stock_uom)}</td><td>${escapeText(quantity)}</td><td>${locations}</td></tr>`;
	}

	const escapeText = (value) => root.InventoryDetail.escapeHtml(value);
	root.InventoryBomLookup = {
		open: (company) => new ProductBomLookup(company).open(),
		renderResult,
	};
})(globalThis);
