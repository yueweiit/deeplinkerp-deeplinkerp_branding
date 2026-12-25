/* Keep shipment drill-down and the purchase-payables shortcut scoped to their page. */
const openLogisticsPayables = async function (shipment = "", openBatch, apply = false) {
	await frappe.require("/assets/deeplinkerp_branding/js/logistics_payables.js");
	const title = frappe.boot.lang?.startsWith("es") ? "Pagos de logística" : "物流应付";
	const dialog = new frappe.ui.Dialog({
		title: title + (shipment ? " · " + shipment : ""),
		size: "extra-large",
		fields: [{ fieldtype: "HTML", fieldname: "register" }],
	});
	const host = dialog.fields_dict.register.$wrapper[0];
	const list = window.DLPLogisticsPayables(host, {
		shipment,
		openBatch,
		close: () => dialog.hide(),
		openPayment: wrapper.dlpLoad && ((order) => wrapper.dlpLoad({ project_order: order })),
	});
	if (apply) {
		await list.refresh();
		if (!(await list.applyFreight())) dialog.show();
		return;
	}
	dialog.show();
	return list.refresh().catch(() => dialog.hide());
};
