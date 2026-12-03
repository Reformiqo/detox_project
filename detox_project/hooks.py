app_name = "detox_project"
app_title = "Detox Project"
app_publisher = "erpera"
app_description = "detox"
app_email = "info@erpera.io"
app_license = "mit"

required_apps = ["frappe", "erpnext"]

app_version = "2.0.0"

# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------
fixtures = [
	# `Blanket Order-currency` is excluded: ERPNext v16 ships `currency` as a
	# standard Blanket Order field, so re-exporting the legacy custom field of
	# the same name makes fixture sync abort on migrate.
	{
		"dt": "Custom Field",
		"filters": [["module", "=", "Detox Project"], ["name", "!=", "Blanket Order-currency"]],
	},
	{"dt": "Property Setter", "filters": [["module", "=", "Detox Project"]]},
	# ABP2-I515 — replicate SEPPL's Project Budget Plan linked-doctype config
	# (Financial Model / WBS Element / Sub WBS Element / WBS Allocation) to
	# DGEPL. These Client Scripts (UI glue: FM show/hide, Sub-WBS post-rename
	# redirect + Refresh Spent button) were site-created on SEPPL (module NULL)
	# and never travelled on deploy; tagged Detox Project so they ship.
	# NOTE: the WBS / Sub-WBS *naming* is handled by app-code autoname/
	# after_insert in the controllers (PR #4 server_script_to_app), so we do
	# NOT ship the legacy UI naming Server Scripts — setup.py disables the
	# non-idempotent legacy v1 instead (disable_legacy_wbs_naming_scripts).
	{"dt": "Client Script", "filters": [["module", "=", "Detox Project"]]},
	# {"dt": "Workflow", "filters": [["name", "in", ["Project Approval Workflow", "Financial Model Approval Workflow"]]]},
	# {"dt": "Notification", "filters": [["module", "=", "Detox Project"]]},
	# # ABP2-I419 Phase 5 — ship the Production Day Summary print format.
	# {"dt": "Print Format", "filters": [["module", "=", "Detox Project"]]},
]

# --------------------------------------------------------------------------
# DocType JS
# --------------------------------------------------------------------------
doctype_js = {
	"Project": "public/js/project_custom.js",
	"Material Request": ["public/js/wbs_allocation_sync.js", "public/js/material_request_custom.js"],
	"Purchase Order": ["public/js/wbs_allocation_sync.js", "public/js/purchase_order_custom.js"],
	"Purchase Invoice": ["public/js/wbs_allocation_sync.js", "public/js/purchase_invoice_custom.js"],
	"Purchase Receipt": ["public/js/wbs_allocation_sync.js", "public/js/purchase_receipt_custom.js"],
	"Sales Order": ["public/js/sales_order_custom.js", "public/js/revenue_wbs_allocation.js", "public/js/wbs_allocation_sync.js"],
	"Sales Invoice": ["public/js/revenue_wbs_allocation.js", "public/js/wbs_allocation_sync.js"],
	"Delivery Note": ["public/js/revenue_wbs_allocation.js", "public/js/wbs_allocation_sync.js"],
	"Blanket Order": ["public/js/revenue_wbs_allocation.js", "public/js/wbs_allocation_sync.js"],
	"Financial Model": "public/js/financial_model.js",
	"Quotation": "public/js/quotation_custom.js",
	# ABP2-I419 Phase 1 — Production Plan No-BOM mode client logic.
	"Production Plan": "public/js/production_plan_custom.js",
	# ABP2-I419 Phase 3 — Stock Entry Manufacture client logic.
	"Stock Entry": "public/js/stock_entry_manufacture.js",
	# ABP2-I483 — cascade WO header CC + Project to required_items rows
	# BEFORE Frappe's client-side check_mandatory blocks the save.
	"Work Order": "public/js/work_order_cascade.js",
}

# --------------------------------------------------------------------------
# App Include JS — Tender Management integration (loaded globally)
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# Accounting Dimensions — add section to these additional doctypes
# --------------------------------------------------------------------------
accounting_dimension_doctypes = [
	"Material Request",
	"Blanket Order",
]

app_include_js = [
	"/assets/detox_project/js/tender_management.js",
	"/assets/detox_project/js/accounting_dimensions_uncollapse.js",
]

# --------------------------------------------------------------------------
# Document Events
# --------------------------------------------------------------------------
doc_events = {
	"Project": {
		"validate": "detox_project.detox_project.api.validate_project",
		"on_update": "detox_project.detox_project.api.on_project_update",
	},
	# WBS header (custom_wbs_allocations) is rebuilt from the item rows —
	# see overrides/purchase_wbs.py. Runs before the budget checks.
	"Material Request": {
		"before_validate": "detox_project.detox_project.overrides.purchase_wbs.before_validate",
		"validate": [
			"detox_project.detox_project.overrides.purchase_wbs.validate",
			"detox_project.detox_project.api.validate_material_request_budget",
		],
		# Also fires on status changes (Stop, Issued, ...), which skip on_submit / on_cancel.
		"on_change": "detox_project.detox_project.api.refresh_wbs_on_change",
	},
	"Purchase Order": {
		"before_validate": "detox_project.detox_project.overrides.purchase_wbs.before_validate",
		"validate": [
			"detox_project.detox_project.overrides.purchase_wbs.validate",
			"detox_project.detox_project.api.validate_po_budget",
		],
		"before_update_after_submit": "detox_project.detox_project.overrides.purchase_wbs.before_update_after_submit",
		# Also fires on Close / Reopen and Update Items, which skip on_submit / on_cancel.
		"on_change": "detox_project.detox_project.api.refresh_wbs_on_change",
	},
	"Purchase Invoice": {
		"before_validate": "detox_project.detox_project.overrides.purchase_wbs.before_validate",
		"validate": "detox_project.detox_project.overrides.purchase_wbs.validate",
		"on_submit": "detox_project.detox_project.api.on_pi_submit",
		# ABP2-I439 — cancelling a PI must decrement WBS budget_spent.
		"on_cancel": "detox_project.detox_project.api.on_pi_submit",
	},
	"Purchase Receipt": {
		"before_validate": "detox_project.detox_project.overrides.purchase_wbs.before_validate",
		"validate": "detox_project.detox_project.overrides.purchase_wbs.validate",
		"on_submit": "detox_project.detox_project.api.on_pr_submit",
		"on_cancel": "detox_project.detox_project.api.on_pr_submit",
	},
	# Revenue WBS Allocation (overrides/revenue_wbs.py). Runs after
	# detox_waste_management's hooks, so Blanket Order custom_net_total is set.
	"Sales Order": {
		"before_validate": "detox_project.detox_project.overrides.revenue_wbs.before_validate",
		"validate": "detox_project.detox_project.overrides.revenue_wbs.validate_allocations",
		"before_submit": "detox_project.detox_project.overrides.revenue_wbs.warn_revenue_target",
		"on_submit": "detox_project.detox_project.overrides.revenue_wbs.rollup",
		"on_cancel": "detox_project.detox_project.overrides.revenue_wbs.rollup",
		"before_update_after_submit": "detox_project.detox_project.overrides.revenue_wbs.before_update_after_submit",
		"on_update_after_submit": "detox_project.detox_project.overrides.revenue_wbs.resync_after_update_items",
	},
	"Blanket Order": {
		"before_validate": "detox_project.detox_project.overrides.revenue_wbs.before_validate",
		"validate": "detox_project.detox_project.overrides.revenue_wbs.validate_allocations",
	},
	"WBS Element": {
		"validate": "detox_project.detox_project.overrides.revenue_wbs.wbs_revenue_achievement",
	},
	"Sub WBS Element": {
		"validate": "detox_project.detox_project.overrides.revenue_wbs.sub_wbs_revenue_achievement",
	},
	# Project Budget: totals on Budget, change emails on Financial Model.
	"Budget": {
		"validate": "detox_project.detox_project.overrides.budget.validate",
	},
	"Financial Model": {
		"on_update": "detox_project.detox_project.overrides.financial_model_notification.on_update",
	},
	"Tender Management": {
		"on_update": "detox_project.events.tender.on_update",
		"before_cancel": "detox_project.events.tender.before_cancel",
	},
	# ABP2-I419 Phase 4 — Subcontracting Flow A (v16 native).
	"Subcontracting Order": {
		"validate": "detox_project.detox_project.overrides.subcontracting.validate_subcontracting_doc",
	},
	"Subcontracting Receipt": {
		"validate": [
			"detox_project.detox_project.overrides.subcontracting.validate_subcontracting_doc",
			"detox_project.detox_project.overrides.subcontracting.validate_supplied_vs_consumed",
		],
	},
	# ABP2-I419 Phase 6 — Cylinder Deposit Ledger auto-create on DN / SI submit.
	"Delivery Note": {
		"before_validate": "detox_project.detox_project.overrides.revenue_wbs.delivery_note_before_validate",
		"validate": "detox_project.detox_project.overrides.revenue_wbs.validate_allocations",
		"on_submit": "detox_project.detox_project.doctype.cylinder_deposit_ledger.cylinder_deposit_ledger.auto_create_deposit_entries",
	},
	"Sales Invoice": {
		"before_validate": "detox_project.detox_project.overrides.revenue_wbs.before_validate",
		"validate": "detox_project.detox_project.overrides.revenue_wbs.validate_allocations",
		"before_submit": "detox_project.detox_project.overrides.revenue_wbs.warn_revenue_target",
		"on_submit": [
			"detox_project.detox_project.doctype.cylinder_deposit_ledger.cylinder_deposit_ledger.auto_create_deposit_entries",
			"detox_project.detox_project.overrides.revenue_wbs.rollup",
		],
		"on_cancel": "detox_project.detox_project.overrides.revenue_wbs.rollup",
	},
	# ABP2-I419 Phase 2 — CC + Project mandatory + cascade across the
	# manufacturing chain. Single shared guard in
	# detox_project.detox_project.overrides.cc_project_guard.
	"Production Plan": {
		"validate": [
			"detox_project.detox_project.overrides.cc_project_guard.validate_production_plan",
			# CR-01 — planned_date >= posting_date (block), past-date warn.
			"detox_project.detox_project.change_set.cr01_production_plan_date.validate_production_plan_dates",
			# ABP2-I782 — Qty x rate = Amount (no FG-qty multiplication) +
			# Manual UOM conversion-factor recompute, server-side safety net
			# for the client script (covers CR-02 bulk-grid / API inserts).
			"detox_project.detox_project.change_set.abp2_i782_fixlist.recompute_operation_amounts",
		],
		"on_submit": "detox_project.detox_project.overrides.cc_project_guard.cascade_pp_to_work_orders",
		# Table 2 (custom_operations) is fully allow_on_submit, and Frappe
		# skips `validate` on an update-after-submit — so re-apply the
		# CC/Project row guard AND the Amount recompute here (ABP2-I782 —
		# "Multiply By" is gone, but Amount still needs recomputing after a
		# post-submit Qty/Standard Rate/Manual UOM edit, same reasoning
		# f927e62 used for the CC/Project guard).
		"before_update_after_submit": [
			"detox_project.detox_project.overrides.cc_project_guard.validate_production_plan_operations_after_submit",
			"detox_project.detox_project.change_set.abp2_i782_fixlist.recompute_operation_amounts",
		],
		# CR-01 — post-submit date revision: role gate, reason mandatory, stamp + timeline, sync draft links.
		"on_update_after_submit": "detox_project.detox_project.change_set.cr01_production_plan_date.on_update_after_submit_dates",
	},
	"Work Order": {
		# ABP2-I483 reopen (Sahil 2026-07-01): when a WO is created via
		# Production Plan → Create → Work Order, ERPNext inserts it with
		# ignore_mandatory/ignore_validate flags. Neither our validate
		# hook nor PP.on_submit fires (PP is Draft). Inherit CC + Project
		# from the parent PP on before_insert so the fresh WO has them.
		"before_insert": "detox_project.detox_project.overrides.cc_project_guard.inherit_wo_from_production_plan",
		"validate": "detox_project.detox_project.overrides.cc_project_guard.validate_work_order",
	},
	"Stock Entry": {
		"before_save": [
			"detox_project.detox_project.overrides.cc_project_guard.inherit_se_from_work_order",
			# Sahil 2026-06-17 — pull CC + Project from the linked Production
			# Plan onto the SE header + every item row, so ERPNext never falls
			# back to Company.default_cost_center.
			"detox_project.detox_project.overrides.stock_entry_manufacture.inherit_se_from_production_plan",
			# CR-06 — cascade header cost_center into item + additional-cost rows (CL-16).
			"detox_project.detox_project.change_set.cr050607_stock_entry.before_save",
		],
		"validate": [
			# Same Production-Plan inheritance runs on validate too — covers
			# the case where the SE is being saved after the user manually
			# changes production_plan on the form.
			"detox_project.detox_project.overrides.stock_entry_manufacture.inherit_se_from_production_plan",
			"detox_project.detox_project.overrides.cc_project_guard.validate_stock_entry",
			# ABP2-I419 Phase 3 — Mfg-flow validations + rollup.
			"detox_project.detox_project.overrides.stock_entry_manufacture.validate_stock_entry_manufacture",
			# ABP2-I782 — UOM-conversion safety net: re-asserts the native
			# `conversion_factor` field on Items rows (NOT basic_rate — see
			# abp2_i782_fixlist.py) whose `uom` was changed in the grid after
			# the initial fetch, and converts Service Items
			# (custom_service_items) rate/amount. Runs after the DB-only
			# 'CS1 Service Item Reroute' Before-Validate script (so it also
			# catches auto-rerouted rows). See abp2_i782_fixlist.py docstrings.
			"detox_project.detox_project.change_set.abp2_i782_fixlist.recompute_item_conversion_factors",
			"detox_project.detox_project.change_set.abp2_i782_fixlist.recompute_service_item_rates",
			# CR-03 — downtime capture: reason reqd when downtime>0, time order, shift cap, net>=0.
			"detox_project.detox_project.change_set.cr03_downtime.validate_downtime",
			# CR-04 / CL-11 — default Manufacture source warehouse to the transfer WIP.
			"detox_project.detox_project.change_set.cr04_material_transfer.default_wip_source_warehouse",
			# CR-05/06/07 — CVAL-11/12/13/14/15 + amount recompute. MUST run last
			# (header cost_center is set by the inherit hooks first, then cascaded, then checked).
			"detox_project.detox_project.change_set.cr050607_stock_entry.validate",
		],
		"before_submit": [
			# CR-04 — transfer coverage (CVAL-08) + over-consumption control (CVAL-09).
			"detox_project.detox_project.change_set.cr04_material_transfer.before_submit",
			# CR-05 — CVAL-10: block submit when Additional Costs have no FG target row.
			"detox_project.detox_project.change_set.cr050607_stock_entry.before_submit",
		],
		"on_submit": [
			"detox_project.detox_project.overrides.stock_entry_manufacture.rollup_total_produced_on_submit",
			# CR-04 / CL-12 — transferred/consumed rollup onto Table-2 operation rows.
			"detox_project.detox_project.change_set.cr04_material_transfer.rollup_transferred_consumed_on_submit",
		],
		"on_cancel": [
			"detox_project.detox_project.overrides.stock_entry_manufacture.rollup_total_produced_on_cancel",
			"detox_project.detox_project.change_set.cr04_material_transfer.rollup_transferred_consumed_on_cancel",
		],
		# CR-06 — CVAL-12 timeline audit when Allow Multiple Cost Centers is toggled.
		"on_update": "detox_project.detox_project.change_set.cr050607_stock_entry.on_update",
	},
}

# --------------------------------------------------------------------------
# Scheduled Tasks
# --------------------------------------------------------------------------
scheduler_events = {
	"daily": [
		"detox_project.detox_project.api.send_budget_alerts",
		# ABP2-I419 Phase 5 — overdue Production Plan alert.
		"detox_project.setup.overdue_production_plan_alert",
	],
}

# --------------------------------------------------------------------------
# After Install / Migrate
# --------------------------------------------------------------------------
after_install = "detox_project.setup.after_install"
after_migrate = "detox_project.setup.after_migrate"
