/* global frappe, __ */
frappe.ui.form.on("Purchase Order", {
	refresh(frm) {
		if (frm.is_new() || !frappe.model.can_read("DLP Shipment")) return;
		const group = __("物流");
		frm.add_custom_button(
			__("关联物流"),
			() => {
				frappe.route_options = { purchase_order: frm.doc.name };
				frappe.set_route("logistics");
			},
			group
		);
		if (frm.doc.docstatus === 2 || !frappe.model.can_create("DLP Shipment")) return;
		frm.add_custom_button(
			__("安排发货"),
			() => {
				frappe.route_options = { arrange: frm.doc.name };
				frappe.set_route("logistics");
			},
			group
		);
	},
});
