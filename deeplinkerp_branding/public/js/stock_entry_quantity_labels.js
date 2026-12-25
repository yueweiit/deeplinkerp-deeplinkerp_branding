(function (globalThis) {
	"use strict";

	const MATERIAL_RECEIPT = "Material Receipt";
	const quantityFields = ["qty", "transfer_qty", "actual_qty", "transferred_qty"];
	const displayDigits = new Intl.NumberFormat("en-US", {
		useGrouping: false,
		maximumFractionDigits: 2,
	});
	const inputDigits = new Intl.NumberFormat("en-US", {
		useGrouping: false,
		maximumFractionDigits: 9,
	});

	function formatStockQuantity(
		value,
		numberFormat = get_number_format(),
		digits = displayDigits
	) {
		if (value == null || value === "" || !Number.isFinite(Number(value))) return "";
		const [whole, fraction] = digits.format(value).split(".");
		const integer =
			whole === "-0" && fraction ? "-0" : format_number(Number(whole), numberFormat, 0);
		if (!fraction) return integer;
		const { decimal_str, group_sep } = get_number_format_info(numberFormat);
		const separator = decimal_str || (group_sep === "." ? "," : ".");
		return integer + separator + fraction;
	}

	function formatQuantityField(value, df, options) {
		return frappe.form.formatters._right(formatStockQuantity(value), options);
	}

	function setUpQuantityDisplay(frm) {
		// The child metadata is specific to Stock Entry. Keep Float parsing and precision intact.
		const grid = frm?.fields_dict?.items?.grid;
		for (const fieldname of quantityFields) {
			patchQuantityField(frappe.meta?.get_docfield("Stock Entry Detail", fieldname));
			patchQuantityField(grid?.fields_map?.[fieldname]);
		}
	}

	function patchQuantityField(field) {
		if (field?.fieldtype !== "Float" || field.formatter === formatQuantityField) return;
		const onMake = field.on_make;
		field.formatter = formatQuantityField;
		field.on_make = (control) => {
			onMake?.(control);
			const nativeFormat = control.format_for_input;
			control.format_for_input = (value) => {
				const format = control.get_number_format() || get_number_format();
				return get_number_format_info(format).decimal_str
					? formatStockQuantity(value, format, inputDigits)
					: nativeFormat.call(control, value);
			};
		};
	}

	function refreshStockEntryQuantityLabels(frm, mesReceipt) {
		const grid = frm?.fields_dict?.items?.grid;
		if (!grid?.docfields || !frm.doc) return;
		setUpQuantityDisplay(frm);

		if (!frm._dlp_stock_entry_quantity_labels) {
			const qty = grid.docfields.find((field) => field.fieldname === "qty");
			const transferQty = grid.docfields.find((field) => field.fieldname === "transfer_qty");
			const actualQty = grid.docfields.find((field) => field.fieldname === "actual_qty");
			if (!qty || !transferQty || !actualQty) return;
			frm._dlp_stock_entry_quantity_labels = {
				qty: qty.label,
				transfer_qty: transferQty.label,
				actual_qty: actualQty.label,
				mes_receipt_type: "",
			};
		}

		const labels = frm._dlp_stock_entry_quantity_labels;
		if (mesReceipt === true) labels.mes_receipt_type = frm.doc.stock_entry_type || "";
		else if (mesReceipt === false) labels.mes_receipt_type = "";
		const isReceipt =
			frm.doc.purpose === MATERIAL_RECEIPT ||
			(!frm.doc.purpose && frm.doc.stock_entry_type === MATERIAL_RECEIPT) ||
			Boolean(
				labels.mes_receipt_type && labels.mes_receipt_type === frm.doc.stock_entry_type
			);

		if (frm.doc.docstatus === 0 && grid.wrapper?.hasClass("dlp-mv-items")) return;

		grid.update_docfield_property(
			"qty",
			"label",
			isReceipt ? __("Receipt Quantity") : labels.qty
		);
		grid.update_docfield_property(
			"transfer_qty",
			"label",
			isReceipt ? __("入库数量（库存单位）") : labels.transfer_qty
		);
		grid.update_docfield_property(
			"actual_qty",
			"label",
			isReceipt ? __("Stock Before Receipt") : labels.actual_qty
		);
	}

	async function applyReceiptLocation(frm, cdt, cdn) {
		const company = frm.doc.company;
		const item = locals[cdt]?.[cdn]?.item_code;
		const needsLocation = () => {
			const row = locals[cdt]?.[cdn];
			return (
				row?.item_code === item &&
				!row.t_warehouse &&
				!frm._dlp_stock_entry_locations?.hasSelection(row, "t_warehouse") &&
				frm.doc.company === company &&
				frm.doc.purpose === MATERIAL_RECEIPT &&
				!frm.doc.to_warehouse &&
				!frm.doc.docstatus
			);
		};
		if (
			!item ||
			!["YUEWEI MX", "YW MOLDES"].includes(company) ||
			!needsLocation() ||
			!frappe.model.can_create("Stock Entry")
		)
			return;
		const { message: warehouse } = await frappe.call({
			method: "deeplinkerp_branding.services.inventory_location_edit.get_receipt_default_location",
			type: "GET",
			args: { company, item_code: item },
		});
		if (warehouse && needsLocation())
			return frappe.model.set_value(cdt, cdn, "t_warehouse", warehouse);
	}

	globalThis.DeepLinkERPStockEntryQuantityLabels = {
		refresh: refreshStockEntryQuantityLabels,
		format: formatStockQuantity,
		formatExact: (value) => formatStockQuantity(value, get_number_format(), inputDigits),
	};
	frappe.ui.form.on("Stock Entry", {
		setup: setUpQuantityDisplay,
		onload: refreshStockEntryQuantityLabels,
		refresh: refreshStockEntryQuantityLabels,
		stock_entry_type: refreshStockEntryQuantityLabels,
		purpose: refreshStockEntryQuantityLabels,
	});
	frappe.ui.form.on("Stock Entry Detail", { item_code: applyReceiptLocation });
})(typeof globalThis !== "undefined" ? globalThis : window);
