import re
import unittest
from pathlib import Path

from deeplinkerp_branding import hooks


def selector_specificity(selector):
	"""Count the selectors used here, including native :not ID and pseudo-element rules."""
	return (
		len(re.findall(r"#[\w-]+", selector)),
		len(re.findall(r"\.[\w-]+|\[[^]]+\]", selector)) + selector.count(":first-child"),
		len(re.findall(r"(?:^|\s)body(?=[.\[:]|$)|::[\w-]+", selector)),
	)


def table_style_rules():
	css = (
		Path(__file__).resolve().parents[1] / "deeplinkerp_branding/public/css/purchase_order_list.css"
	).read_text()
	css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
	css = re.sub(r":is\([^)]*\)", ".dlp-purchase-order-grid-active", css)
	return [
		(selector.strip(), rule)
		for selectors, rule in re.findall(r"([^{}]+)\{([^}]+)\}", css)
		for selector in selectors.split(",")
	]


class PurchaseOrderAssetsTest(unittest.TestCase):
	def test_ci_runs_navigation_and_purchase_order_regressions(self):
		workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text()
		self.assertIn("node --test tests/*.test.js", workflow)
		for suite in (
			"tests.test_interface_mode",
			"tests.test_boot_branding",
			"tests.test_interface_mode_metadata",
			"tests.test_purchase_order_assets",
		):
			self.assertIn(suite, workflow)

	def test_shared_business_date_adapter_reuses_native_lists_without_replacing_compact_adapters(self):
		self.assertEqual(
			getattr(hooks, "doctype_list_js", {}),
			{
				"Stock Entry": "public/js/stock_movement_list.js",
				"Purchase Order": "public/js/purchase_order_list.js",
				"Material Request": "public/js/material_request_list.js",
				"Purchase Receipt": "public/js/purchase_receipt_list.js",
				"Sales Order": "public/js/sales_order_list.js",
				**{
					doctype: "public/js/compact_list.js"
					for doctype in (
						"Request for Quotation",
						"Supplier Quotation",
						"Quotation",
						"Purchase Invoice",
						"Payment Entry",
						"Sales Invoice",
						"Delivery Note",
						"POS Invoice",
						"POS Opening Entry",
						"POS Closing Entry",
						"OA Purchase Request",
					)
				},
			},
		)

	def versioned_asset_index(self, filename):
		extension = filename.rsplit(".", 1)[1]
		assets = hooks.app_include_js if extension == "js" else hooks.app_include_css
		path = f"/assets/deeplinkerp_branding/{extension}/{filename}"
		matches = [i for i, url in enumerate(assets) if url.partition("?")[0] == path]
		self.assertEqual(len(matches), 1, path)
		self.assertRegex(assets[matches[0]], r"\?v=[\w.-]+$")
		return matches[0]

	def test_unified_adapter_loads_after_cache_busted_shared_engine(self):
		engine = self.versioned_asset_index("compact_list.js")
		payments = self.versioned_asset_index("purchase_payments.js")
		flow = self.versioned_asset_index("purchase_workflow.js")
		source = self.versioned_asset_index("purchase_source.js")
		adapter = self.versioned_asset_index("unified_purchase_list.js")
		self.assertLess(engine, payments)
		self.assertLess(payments, flow)
		self.assertLess(flow, adapter)
		self.assertLess(payments, source)
		self.assertLess(source, adapter)

	def test_crossborder_drawer_reuses_the_loaded_payment_shell_once(self):
		payments = self.versioned_asset_index("purchase_payments.js")
		crossborder = self.versioned_asset_index("crossborder_procurement.js")
		self.assertLess(payments, crossborder)
		self.assertLess(crossborder, self.versioned_asset_index("unified_purchase_list.js"))
		self.versioned_asset_index("purchase_payments.css")
		self.assertNotIn("crossborder_procurement", str(getattr(hooks, "web_include_js", None)))

	def test_desk_loads_compact_styles_without_changing_website_assets(self):
		styles = hooks.app_include_css
		if isinstance(styles, str):
			styles = [styles]
		self.assertTrue(any("deeplinkerp_navigation.css" in style for style in styles))
		self.assertEqual(len([style for style in styles if "purchase_order_list.css" in style]), 1)
		self.assertNotIn("purchase_order_list", str(hooks.web_include_css))

	def test_procurement_keeps_readable_sidebar_and_refreshes_styles(self):
		css = (
			Path(__file__).resolve().parents[1] / "deeplinkerp_branding/public/css/purchase_order_list.css"
		).read_text()
		self.assertNotRegex(
			css, r"body\.dlp-purchase-order-grid-active:not\(\.dlp-mes-navigation-enabled\) \.body-sidebar"
		)
		asset = next(style for style in hooks.app_include_css if "/purchase_order_list.css" in style)
		self.assertRegex(asset, r"/purchase_order_list\.css\?v=\d+\.\d+\.\d+$")

	def test_purchase_source_identity_stays_one_line_in_the_physical_table(self):
		css = (
			Path(__file__).resolve().parents[1] / "deeplinkerp_branding/public/css/purchase_order_list.css"
		).read_text()
		selector = r'body\.dlp-purchase-order-grid-active \.dlp-purchase-table \[data-fieldname="name"\] button\[data-purchase-source\]'
		rule = re.search(selector + r"\s*\{([^}]+)\}", css)
		self.assertIsNotNone(rule, "The physical OA identity overrides the native fixed button height")
		for property_name, value in (
			("display", "block"),
			("height", "auto"),
			("white-space", "nowrap"),
			("overflow", "hidden"),
			("text-overflow", "ellipsis"),
			("text-align", "left"),
			("max-width", "100%"),
		):
			self.assertRegex(rule.group(1), re.escape(property_name) + r":\s*" + re.escape(value) + r"\s*;")

	def test_header_and_rows_use_one_fixed_layout_table(self):
		css = (
			Path(__file__).parents[1] / "deeplinkerp_branding/public/css/purchase_order_list.css"
		).read_text()
		self.assertRegex(css, r"\.dlp-purchase-table\s*\{[^}]*table-layout:\s*fixed;[^}]*min-width:\s*100%")
		self.assertRegex(
			css,
			r"\.dlp-purchase-table \.dlp-po-grid-row,\s*body\.dlp-purchase-order-grid-active \.dlp-purchase-table \.dlp-po-grid-header\s*\{[^}]*display:\s*table-row;",
		)
		self.assertRegex(
			css, r"\.dlp-purchase-table td\s*\{[^}]*display:\s*table-cell;[^}]*var\(--dlp-po-cell-padding"
		)
		self.assertNotRegex(css, r"\.dlp-purchase-table [^{]+\{[^}]*justify-content:\s*space-between")

	def test_business_compact_density_and_company_wrapping_preserve_standard_and_detail_clamps(self):
		css = (
			Path(__file__).resolve().parents[1] / "deeplinkerp_branding/public/css/purchase_order_list.css"
		).read_text()
		compact = re.search(r"body:is\([^)]*\) \.dlp-po-grid:not\(\.dlp-po-standard\)\s*\{([^}]+)\}", css)
		self.assertIsNotNone(compact)
		self.assertRegex(compact.group(1), r"font-size:\s*12px;")
		self.assertRegex(compact.group(1), r"--dlp-po-cell-padding:\s*3px 5px;")
		self.assertRegex(css, r"\.dlp-po-grid\.dlp-po-standard\s*\{[^}]*--dlp-po-row-height:\s*40px")
		self.assertRegex(css, r"\.dlp-po-grid\s*\{[^}]*--dlp-po-row-height:\s*36px")
		company = next(
			(
				rule
				for selector, rule in table_style_rules()
				if selector.endswith('.dlp-po-grid-row [data-fieldname="company"]')
			),
			None,
		)
		self.assertIsNotNone(company)
		for property_name, value in (
			("white-space", "normal"),
			("overflow", "visible"),
			("text-overflow", "clip"),
			("overflow-wrap", "anywhere"),
		):
			self.assertRegex(company, re.escape(property_name) + r":\s*" + value + r";")
		self.assertRegex(css, r"\.dlp-purchase-detail-text\s*\{[^}]*-webkit-line-clamp:\s*3;")

	def test_order_header_tracks_scroll_above_both_frozen_columns(self):
		css = (
			Path(__file__).parents[1] / "deeplinkerp_branding/public/css/purchase_order_list.css"
		).read_text()
		self.assertRegex(
			css,
			r"\.dlp-purchase-table > thead\s*\{[^}]*z-index:\s*5;[^}]*translateY\(var\(--dlp-order-header-offset, 0px\)\)",
		)
		self.assertRegex(
			css, r"\.dlp-purchase-table th\s*\{[^}]*position:\s*sticky;\s*top:\s*0;\s*z-index:\s*5;"
		)
		self.assertRegex(css, r"\.dlp-purchase-table \.dlp-purchase-frozen\s*\{[^}]*z-index:\s*2;")
		self.assertRegex(css, r"\.dlp-purchase-table th\.dlp-purchase-frozen\s*\{[^}]*z-index:\s*6;")

	def test_clear_button_and_sales_viewport_styles_remain_scoped_and_mobile_freezing_is_cancelled(self):
		root = Path(__file__).parents[1] / "deeplinkerp_branding/public"
		css = (root / "css/purchase_order_list.css").read_text()
		self.assertRegex(css, r"body\.dlp-purchase-order-grid-active-readonly \.filter-section,")
		self.assertIn("dlp-po-clear-filters", (root / "js/compact_list.js").read_text())
		mobile = css[css.index("@media (max-width: 768px)") :]
		self.assertRegex(mobile, r"\.dlp-po-frozen\s*\{\s*position:\s*static;")
		self.assertRegex(mobile, r"td\.dlp-purchase-frozen\s*\{\s*position:\s*static;")
		self.assertRegex(mobile, r"th\.dlp-purchase-frozen\s*\{\s*left:\s*auto;")
		sales = (root / "css/sales_order_list.css").read_text()
		self.assertNotIn("--dlp-sales-result-max-height", sales)
		self.assertRegex(
			sales,
			r"body\.dlp-sales-order-grid-active \.dlp-po-grid \.result-container\s*\{[^}]*max-height:\s*none;[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*hidden",
		)

	def test_page_scroll_handles_orders_and_inventory_with_horizontal_scrolling_for_wide_tables(self):
		root = Path(__file__).parents[1] / "deeplinkerp_branding/public/css"
		orders = (root / "purchase_order_list.css").read_text()
		self.assertRegex(
			orders,
			r"body\.dlp-purchase-order-grid-active \.frappe-list\.dlp-po-grid > \.result-container\s*\{[^}]*max-height:\s*none;[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*hidden;",
		)
		inventory = (root / "inventory_detail.bundle.css").read_text()
		self.assertRegex(inventory, r"\.inventory-detail \.id-table-wrap\s*\{[^}]*overflow-x:\s*auto;")
		self.assertNotRegex(inventory, r"\.id-table-wrap\s*\{[^}]*overflow-y:\s*(scroll|auto)")

	def test_mouse_scrollbar_selectors_outrank_the_native_form_builder_guard(self):
		sales = (
			Path(__file__).parents[1] / "deeplinkerp_branding/public/css/sales_order_list.css"
		).read_text()
		for name in ("dlp-sales-horizontal-scroll", "dlp-sales-items-scroll"):
			selector = f".{name}:not(#page-form-builder *)::-webkit-scrollbar"
			self.assertGreater(
				selector_specificity(selector),
				selector_specificity(":not(#page-form-builder *)::-webkit-scrollbar"),
			)
			self.assertRegex(sales, re.escape(selector) + r"[^{}]*\{height:12px")
			self.assertIn(selector + "-thumb", sales)
			self.assertIn(selector + "-track", sales)

	def test_dark_scrollbar_colours_are_scoped_to_the_active_theme(self):
		root = Path(__file__).parents[1] / "deeplinkerp_branding/public/css"
		sales = (root / "sales_order_list.css").read_text()
		self.assertRegex(
			sales,
			r"\[data-theme=dark\] body\.dlp-sales-order-grid-active[^{]*\{[^}]*--dlp-table-scrollbar-track:#[\da-f]+;--dlp-table-scrollbar-thumb:#[\da-f]+",
		)
		self.assertIn("var(--dlp-table-scrollbar-thumb", sales)
		self.assertIn("var(--dlp-table-scrollbar-track", sales)
		shared = (root / "purchase_order_list.css").read_text()
		for part in ("thumb", "track"):
			self.assertIn(f"--dlp-table-scrollbar-{part}: var(--scrollbar-{part}-color)", shared)
