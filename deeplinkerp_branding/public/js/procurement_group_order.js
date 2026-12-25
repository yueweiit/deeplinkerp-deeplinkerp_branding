/* global frappe, __ */
frappe.ui.form.on("Purchase Order", {
	setup(frm) {
		frm.set_query("fg_item", "items", () => {
			const { company, is_subcontracted, is_old_subcontracting_flow } = frm.doc;
			if (
				is_subcontracted &&
				!is_old_subcontracting_flow &&
				["YUEWEI MX", "YW MOLDES"].includes(company)
			)
				return {
					query: "deeplinkerp_branding.services.procurement_subcontract.subcontract_outputs",
					filters: { company },
				};
			return {
				filters: { is_stock_item: 1, is_sub_contracted_item: 1, default_bom: ["!=", ""] },
			};
		});
	},
	async refresh(frm) {
		if (frm.is_new()) return;
		const name = frm.doc.name;
		const response = await frappe.call({
			method: "deeplinkerp_branding.services.procurement_group_dispatch.order_status",
			args: { order: name },
			type: "GET",
		});
		const info = response.message;
		if (!info?.linked || frm.doc.name !== name) return;
		const labels = {
			Queued: "Pending dispatch to DingTalk",
			Sending: "Sending to DingTalk",
			Uncertain: "Verifying DingTalk instance",
			Configuration: "DingTalk configuration required",
			Review: "Verifying DingTalk instance",
			Pending: "In DingTalk approval",
			Approved: "Financial approval granted",
			Returned: "Returned by DingTalk",
			Cancelled: "Cancelled",
		};
		const escape = (value) => frappe.utils.escape_html(String(value || ""));
		const status = escape(__(labels[info.approval_state] || "Verifying DingTalk instance"));
		const detail = [
			status,
			__("Beneficiary company") + " · " + escape(info.beneficiary),
			__("Business unit") + " · " + escape(info.purchasing_company),
			__("Buyer") + " · " + escape(info.buyer),
			info.coordinator && __("Logistics coordinator") + " · " + escape(info.coordinator),
			info.note && escape(__(info.note)),
		]
			.filter(Boolean)
			.join("　");
		frm.dashboard.set_headline(detail);
		if (info.url)
			frm.add_custom_button(__("Open DingTalk order"), () =>
				window.open(info.url, "_blank", "noopener")
			);
		if (info.can_retry)
			frm.add_custom_button(__("Resubmit DingTalk order"), () =>
				frappe.confirm(
					__("Submit the same approved order terms as a new DingTalk revision?"),
					async () => {
						await frappe.call({
							method: "deeplinkerp_branding.services.procurement_group_dispatch.resubmit",
							args: { order: name, revision: info.revision },
							type: "POST",
						});
						frm.reload_doc();
					}
				)
			);
	},
});
