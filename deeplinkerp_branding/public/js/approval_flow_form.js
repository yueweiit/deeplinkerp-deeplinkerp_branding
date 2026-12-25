/* global frappe, __ */
if (!frappe.ui.form.dlpApprovalReview) {
	frappe.ui.form.dlpApprovalReview = (frm) => {
		const review = frm.doc.__onload?.approval_review;
		if (!review || frm.doc.docstatus !== 0 || frm.is_new()) return;
		const names = review.names.map((name) => frappe.utils.escape_html(name)).join(", ");
		frm.dashboard.add_comment(
			__("Approvers") + " · " + (names || __("No eligible approver")),
			"blue",
			true
		);
		if (!frm.is_dirty() && !review.can_submit && frm.perm?.[0]?.submit)
			frm.page.clear_primary_action();
	};
	for (const doctype of ["Journal Entry", "Payment Entry", "Stock Reconciliation"]) {
		frappe.ui.form.on(doctype, "refresh", frappe.ui.form.dlpApprovalReview);
	}
}
