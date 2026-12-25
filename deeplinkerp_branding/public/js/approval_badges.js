/* global frappe */
(() => {
	"use strict";
	if (window.DeepLinkApprovalBadges) return;

	// Each approval source contributes to just one menu link and its module.
	const routes = {
		"logistics?panel=approvals": ["Logistics", "Logistics"],
		"operations-review": ["DLP Operations", "Operations"],
		"procurement-approvals": [
			"Buying",
			"Production",
			"Daily",
			"Trade",
			"Service",
			"Subcontract",
			"Projects",
		],
		"sales-order": ["Selling", "Sales"],
		"journal-entry": ["Finance Center", "Journal Entry"],
		"payment-entry": ["Finance Center", "Payment Entry"],
		"stock-reconciliation": ["Stock", "Stock Reconciliation"],
	};
	const moduleSelector =
		".custom-filters-right-sidebar-item[data-icon-label], " +
		".dlp-mes-navigation__row[data-module-name], .desktop-icon[data-id]";
	const iconSelector =
		":scope > .custom-filters-right-sidebar-item-icon, " +
		":scope > .dlp-mes-navigation__icon, :scope > .icon-container";
	let counts = {};
	const user = frappe.session.user;
	const es = frappe.boot.lang?.startsWith("es");
	const operations = es ? "Operaciones" : "运营";

	function draw(target, count, item = target) {
		if (!target) return;
		if (!count) {
			if (target.hasAttribute("data-dlp-pending")) {
				target.removeAttribute("data-dlp-pending");
				item.removeAttribute("aria-description");
			}
			return;
		}
		const text = count > 99 ? "99+" : String(count);
		if (target.dataset.dlpPending !== text) target.dataset.dlpPending = text;
		const description = es ? "Pendientes de aprobación: " + count : "待审批 " + count + " 张";
		if (item.getAttribute("aria-description") !== description)
			item.setAttribute("aria-description", description);
	}

	function paint() {
		if (user !== frappe.session.user) counts = {};
		const totals = new Map(),
			pages = new Map();
		for (const [page, [module, ...keys]] of Object.entries(routes)) {
			let n = 0;
			for (const key of keys) {
				if (Number.isSafeInteger(counts[key]) && counts[key] > 0) n += counts[key];
			}
			pages.set(page, n);
			totals.set(module, (totals.get(module) || 0) + n);
		}
		for (const item of document.querySelectorAll(moduleSelector)) {
			let name = item.dataset.iconLabel || item.dataset.moduleName || item.dataset.id;
			if (name === operations) name = "DLP Operations";
			if (
				name === "China Finance" &&
				!frappe.boot.desktop_icons?.some(
					(icon) => icon.name === "Finance Center" && !Number(icon.hidden)
				)
			)
				name = "Finance Center";
			draw(item.querySelector(iconSelector), totals.get(name), item);
		}
		for (const link of document.querySelectorAll(
			".body-sidebar-container a.item-anchor[href]"
		)) {
			const url = new URL(link.href, location.href);
			let page = url.pathname.split("/")[2];
			if (page === "logistics") page += "?panel=" + url.searchParams.get("panel");
			draw(
				link,
				url.origin === location.origin &&
					url.pathname.startsWith("/desk/") &&
					pages.get(page)
			);
		}
	}

	// Coalesce a burst of saves. If an action finishes during a read, discard the older result.
	let pending = false,
		dirty = false,
		timer,
		last = 0;
	function schedule() {
		if (pending) {
			dirty = true;
			return;
		}
		clearTimeout(timer);
		timer = setTimeout(refresh, 250);
	}
	async function refresh() {
		if (
			pending ||
			document.hidden ||
			user !== frappe.session.user ||
			navigator.onLine === false
		)
			return;
		pending = true;
		try {
			const result = await frappe.call({
				method: "deeplinkerp_branding.services.approval_badges.counts",
				type: "GET",
				silent: true,
				cache: false,
			});
			if (!dirty) counts = result.message || {};
			last = Date.now();
		} catch {
			counts = {};
		} finally {
			pending = false;
			paint();
			if (dirty) {
				dirty = false;
				schedule();
			}
		}
	}

	function resume() {
		if (!document.hidden && Date.now() - last > 5000) schedule();
	}
	window.DeepLinkApprovalBadges = { paint };
	// Desk fires sidebar_setup just before replacing the menu links, after the route event.
	window.jQuery(document).on("sidebar_setup.dlpApprovals", () => requestAnimationFrame(paint));
	window.jQuery(document).on("ajaxSuccess.dlpApprovals", (_event, _xhr, opts, response) => {
		if (opts.type !== "POST" || response?.exc) return;
		const method = opts.url.split("?")[0].split("/").pop();
		if (
			/\.maquila_requests\.(apply|review)$/.test(method) ||
			/\.(transition|decide|decide_selection|submit_selection|submit|confirm|act|savedocs|cancel|confirm_production_release_batch|reject_sales_order|set_flow)$/.test(
				method
			)
		)
			schedule();
	});
	window.addEventListener("focus", resume);
	document.addEventListener("visibilitychange", resume);
	setInterval(resume, 60000);
	schedule();
})();
