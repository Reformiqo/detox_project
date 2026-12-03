import frappe
from frappe import _


def after_install():
	create_custom_fields()
	create_project_types()
	setup_workflows()
	setup_notifications()
	frappe.msgprint(_("Detox Project module installed successfully!"))


def after_migrate():
	create_custom_fields()
	create_project_types()
	patch_fm_wbs_fields_to_link()
	fix_budget_notification()
	cleanup_old_wbs_fields()
	create_fm_property_setters()
	setup_fm_workflow()
	unlock_orphaned_fm_child_rows()
	heal_duplicate_wbs_allocations()  # ABP2-I455
	heal_wbs_budget_spent()  # ABP2-I439
	setup_production_plan_no_bom()  # ABP2-I419 Phase 1
	setup_phase2_cc_project_enforcement()  # ABP2-I419 Phase 2
	setup_phase3_stock_entry_manufacture()  # ABP2-I419 Phase 3
	setup_phase4_subcontracting()  # ABP2-I419 Phase 4
	setup_phase5_print_format()  # ABP2-I419 Phase 5
	setup_phase6_cylinder_deposit()  # ABP2-I419 Phase 6
	setup_phase7_process_table()  # ABP2-I419 Phase 7
	heal_legacy_se_cost_center_scripts()  # ABP2-I419 Image #27
	# ABP2 SE Cost Center refactor (Sahil 2026-06-26) — drop the legacy
	# Stock Entry-custom_cost_center CF + clean up the field_order PS so
	# only the standard `cost_center` field renders post-ERPNext 16.25.
	drop_se_custom_cost_center_field()
	heal_stock_entry_cost_center_field_order()
	disable_legacy_wbs_naming_scripts()  # ABP2-I515
	# Project Budget site scripts replaced by app code; a fixture can re-enable one.
	from detox_project.patches import disable_project_budget_site_scripts
	disable_project_budget_site_scripts.execute()
	# DETOX Production Change-Set 01 — code-first CF/PS/CS (not in shared fixtures).
	from detox_project.detox_project.change_set.cr01_production_plan_date import (
		setup_cr01_production_plan_date,
	)
	setup_cr01_production_plan_date()  # CR-01 — Production Plan date correction
	from detox_project.detox_project.change_set.cr03_downtime import install_cr03_downtime
	install_cr03_downtime()  # CR-03 — Stock Entry downtime capture custom fields
	# CR-05/06/07 — MUST run after setup_phase3 (base custom_qty/custom_rate exist
	# to insert_after) and after setup_phase5_print_format (enhanced Production Day
	# Summary supersedes the base template).
	from detox_project.detox_project.change_set.cr050607_stock_entry import install as install_cr050607
	install_cr050607()  # CR-05/06/07 — additional-costs & cost-centre hardening
	from detox_project.detox_project.change_set.cr02_bulk_grid import install as install_cr02_bulk_grid
	install_cr02_bulk_grid()  # CR-02 — allow_bulk_edit + XLSX grid up/download
	from detox_project.detox_project.change_set.cr04_material_transfer import (
		install as install_cr04_material_transfer,
	)
	install_cr04_material_transfer()  # CR-04 — Material Transfer for Manufacture CFs
	from detox_project.detox_project.change_set.abp2_i782_fixlist import install as install_abp2_i782
	install_abp2_i782()  # ABP2-I782 — Multiply By removal, PO field hiding, UOM conversion, budget display


FM_CHILD_TABLES = (
	"FM Revenue Item",
	"FM Expense Item",
	"FM Extra Expense Item",
	"FM Project Cost Item",
	"FM Year Projection",
	"FM Loan Schedule",
	"FM Depreciation Schedule",
	"FM Budget Plan Link",
)


def unlock_orphaned_fm_child_rows():
	"""ABP2-I184 layer 5: reset child rows whose parent is back in Draft.

	Pattern: a Financial Model gets submitted (children docstatus=1),
	then cancelled (children → 2), then the parent's docstatus is hand-
	rewound to 0 to allow further editing — but the children remain at
	docstatus=2, which Frappe treats as cancelled and locks read-only,
	so users see a fully-Approved-state form they cannot edit even when
	the workflow allow_edit gate is open.

	This sweep finds parents with docstatus=0 whose children sit at
	docstatus=2 and resets the children to draft, then bumps parent +
	workflow modified timestamps so the desk frontend reloads cleanly.
	Runs every after_migrate; idempotent.
	"""
	affected_parents = set()
	for child_dt in FM_CHILD_TABLES:
		try:
			rows = frappe.db.sql(
				"SELECT DISTINCT parent FROM `tab" + child_dt + "` "
				"WHERE docstatus=2 AND parenttype='Financial Model'",
				as_dict=True,
			)
		except Exception:
			# child doctype absent on a fresh install — skip
			continue
		for r in rows:
			affected_parents.add(r.parent)

	if not affected_parents:
		return

	parents_to_unlock = [
		p for p in affected_parents
		if frappe.db.get_value("Financial Model", p, "docstatus") == 0
	]
	if not parents_to_unlock:
		return

	for parent in parents_to_unlock:
		for child_dt in FM_CHILD_TABLES:
			try:
				frappe.db.sql(
					"UPDATE `tab" + child_dt + "` SET docstatus=0 "
					"WHERE parent=%s AND parenttype='Financial Model' "
					"AND docstatus=2",
					(parent,),
				)
			except Exception:
				continue
		frappe.db.sql(
			"UPDATE `tabFinancial Model` SET modified=NOW() WHERE name=%s",
			(parent,),
		)

	frappe.db.sql(
		"UPDATE `tabWorkflow` SET modified=NOW() "
		"WHERE name='Financial Model Approval Workflow'"
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Financial Model")
	frappe.clear_cache(doctype="Workflow")
	print(
		"[detox_project] unlocked %d FM(s) with orphan-cancelled child rows: %s"
		% (len(parents_to_unlock), parents_to_unlock)
	)


def create_custom_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	custom_fields = {
		# ═══════════════════════════════════════════════════════════════════
		# PROJECT — Classification, Budget, Revenue, Approval, Tender
		# ═══════════════════════════════════════════════════════════════════
		"Project": [
			# --- Project Identity (NEW) ---
			dict(
				fieldname="custom_project_identity_section",
				fieldtype="Section Break",
				label="Project Identity",
				insert_after="project_type",
				collapsible=0,
			),
			dict(
				fieldname="custom_project_definition",
				fieldtype="Small Text",
				label="Project Definition",
				insert_after="custom_project_identity_section",
				description="High-level summary of project objectives and deliverables",
			),
			dict(
				fieldname="custom_project_code",
				fieldtype="Data",
				label="Project Code",
				insert_after="custom_project_definition",
				unique=1,
				description="Short unique code (e.g., DGEPL-EPC-001)",
			),
			dict(
				fieldname="custom_column_break_identity",
				fieldtype="Column Break",
				insert_after="custom_project_code",
			),
			dict(
				fieldname="custom_project_year",
				fieldtype="Data",
				label="Project Year",
				insert_after="custom_column_break_identity",
			),
			dict(
				fieldname="custom_project_profile",
				fieldtype="Select",
				label="Project Profile",
				options="\nStandard\nHigh Priority\nStrategic\nInternal\nLegacy Waste\nFresh Waste\nCBG\nWaste Water\nLab Testing",
				insert_after="custom_project_year",
			),
			dict(
				fieldname="custom_person_responsible",
				fieldtype="Link",
				label="Person Responsible",
				options="Employee",
				insert_after="custom_project_profile",
			),
			dict(
				fieldname="custom_business_place",
				fieldtype="Link",
				label="Business Place",
				options="Address",
				insert_after="custom_person_responsible",
				description="Business place for taxation purpose",
			),
			# --- Classification ---
			dict(
				fieldname="custom_project_classification_section",
				fieldtype="Section Break",
				label="Project Classification",
				insert_after="project_type",
				collapsible=1,
			),
			dict(
				fieldname="custom_project_classification",
				fieldtype="Select",
				label="Classification",
				options="\nInternal\nExternal\nJoint Venture",
				insert_after="custom_project_classification_section",
			),
			dict(
				fieldname="custom_financial_model",
				fieldtype="Link",
				label="Financial Model",
				options="Financial Model",
				insert_after="custom_project_classification",
			),
			dict(
				fieldname="custom_financial_model_status",
				fieldtype="Select",
				label="Financial Model Status",
				options="\nPending\nApproved\nRejected\nCancelled",
				insert_after="custom_financial_model",
				read_only=1,
			),
			dict(
				fieldname="custom_column_break_class",
				fieldtype="Column Break",
				insert_after="custom_financial_model_status",
			),
			dict(
				fieldname="custom_loi_reference",
				fieldtype="Data",
				label="LOI Reference",
				insert_after="custom_column_break_class",
				description="Letter of Intent reference (required for SEPPL)",
			),
			dict(
				fieldname="custom_loi_date",
				fieldtype="Date",
				label="LOI Date",
				insert_after="custom_loi_reference",
			),
			dict(
				fieldname="custom_project_site",
				fieldtype="Data",
				label="Project Site",
				insert_after="custom_column_break_class",
			),
			dict(
				fieldname="custom_project_approver",
				fieldtype="Link",
				label="Project Approver",
				options="User",
				insert_after="custom_project_site",
			),
			# --- Budget Summary ---
			dict(
				fieldname="custom_budget_section",
				fieldtype="Section Break",
				label="Budget Summary",
				insert_after="custom_project_approver",
			),
			dict(
				fieldname="custom_material_budget",
				fieldtype="Currency",
				label="Material Budget",
				insert_after="custom_budget_section",
				read_only=1,
			),
			dict(
				fieldname="custom_service_budget",
				fieldtype="Currency",
				label="Service Budget",
				insert_after="custom_material_budget",
				read_only=1,
			),
			dict(
				fieldname="custom_total_budget",
				fieldtype="Currency",
				label="Total Budget",
				insert_after="custom_service_budget",
				read_only=1,
				bold=1,
			),
			dict(
				fieldname="custom_column_break_budget",
				fieldtype="Column Break",
				insert_after="custom_total_budget",
			),
			dict(
				fieldname="custom_material_spent",
				fieldtype="Currency",
				label="Material Spent",
				insert_after="custom_column_break_budget",
				read_only=1,
			),
			dict(
				fieldname="custom_service_spent",
				fieldtype="Currency",
				label="Service Spent",
				insert_after="custom_material_spent",
				read_only=1,
			),
			dict(
				fieldname="custom_total_spent",
				fieldtype="Currency",
				label="Total Spent",
				insert_after="custom_service_spent",
				read_only=1,
				bold=1,
			),
			dict(
				fieldname="custom_column_break_budget2",
				fieldtype="Column Break",
				insert_after="custom_total_spent",
			),
			dict(
				fieldname="custom_budget_utilization_pct",
				fieldtype="Percent",
				label="Budget Utilization %",
				insert_after="custom_column_break_budget2",
				read_only=1,
				bold=1,
			),
			dict(
				fieldname="custom_budget_remaining",
				fieldtype="Currency",
				label="Budget Remaining",
				insert_after="custom_budget_utilization_pct",
				read_only=1,
			),
			# --- Revenue Tracking ---
			dict(
				fieldname="custom_revenue_section",
				fieldtype="Section Break",
				label="Revenue Tracking",
				insert_after="custom_budget_remaining",
				collapsible=1,
			),
			dict(
				fieldname="custom_total_revenue",
				fieldtype="Currency",
				label="Total Revenue",
				insert_after="custom_revenue_section",
			),
			dict(
				fieldname="custom_total_invoiced",
				fieldtype="Currency",
				label="Total Invoiced",
				insert_after="custom_total_revenue",
				read_only=1,
			),
			dict(
				fieldname="custom_column_break_revenue",
				fieldtype="Column Break",
				insert_after="custom_total_invoiced",
			),
			dict(
				fieldname="custom_total_collected",
				fieldtype="Currency",
				label="Total Collected",
				insert_after="custom_column_break_revenue",
				read_only=1,
			),
			dict(
				fieldname="custom_outstanding_amount",
				fieldtype="Currency",
				label="Outstanding Amount",
				insert_after="custom_total_collected",
				read_only=1,
			),
			# --- Carbon Credits ---
			dict(
				fieldname="custom_carbon_section",
				fieldtype="Section Break",
				label="Carbon Credits",
				insert_after="custom_outstanding_amount",
				collapsible=1,
			),
			dict(
				fieldname="custom_carbon_credits_earned",
				fieldtype="Float",
				label="Carbon Credits Earned",
				insert_after="custom_carbon_section",
			),
			dict(
				fieldname="custom_carbon_credits_value",
				fieldtype="Currency",
				label="Carbon Credits Value",
				insert_after="custom_carbon_credits_earned",
			),
			# --- Tender Details (with proper Link to Tender Management) ---
			dict(
				fieldname="custom_tender_section",
				fieldtype="Section Break",
				label="Tender Details",
				insert_after="custom_carbon_credits_value",
				collapsible=1,
			),
			dict(
				fieldname="custom_tender_management",
				fieldtype="Link",
				label="Tender",
				options="Tender Management",
				insert_after="custom_tender_section",
				read_only=1,
				bold=1,
				in_standard_filter=1,
			),
			dict(
				fieldname="custom_tender_number",
				fieldtype="Data",
				label="Tender Number",
				insert_after="custom_tender_management",
				read_only=1,
			),
			dict(
				fieldname="custom_tender_type",
				fieldtype="Data",
				label="Tender Type",
				insert_after="custom_tender_number",
				read_only=1,
			),
			dict(
				fieldname="custom_tender_site_address",
				fieldtype="Small Text",
				label="Site Address (Tender)",
				insert_after="custom_tender_type",
				read_only=1,
			),
			dict(
				fieldname="custom_column_break_tender",
				fieldtype="Column Break",
				insert_after="custom_tender_site_address",
			),
			dict(
				fieldname="custom_tender_award_date",
				fieldtype="Date",
				label="Award Date",
				insert_after="custom_column_break_tender",
				read_only=1,
			),
			dict(
				fieldname="custom_estimated_project_cost_tender",
				fieldtype="Currency",
				label="Estimated Cost (Tender)",
				insert_after="custom_tender_award_date",
				read_only=1,
			),
			dict(
				fieldname="custom_capital_cost_tender",
				fieldtype="Currency",
				label="Capital Cost",
				insert_after="custom_estimated_project_cost_tender",
				read_only=1,
			),
			dict(
				fieldname="custom_o_and_m_cost_tender",
				fieldtype="Currency",
				label="O&M Cost",
				insert_after="custom_capital_cost_tender",
				read_only=1,
			),
			dict(
				fieldname="custom_emd_amount",
				fieldtype="Currency",
				label="EMD Amount",
				insert_after="custom_o_and_m_cost_tender",
				read_only=1,
			),
			dict(
				fieldname="custom_performance_security_amt",
				fieldtype="Currency",
				label="Performance Security",
				insert_after="custom_emd_amount",
				read_only=1,
			),
			dict(
				fieldname="custom_project_duration_months",
				fieldtype="Int",
				label="Project Duration (Months)",
				insert_after="custom_performance_security_amt",
			),
			dict(
				fieldname="custom_o_and_m_period_months",
				fieldtype="Int",
				label="O&M Period (Months)",
				insert_after="custom_project_duration_months",
			),
			# Backward compatibility — keep old fields
			dict(
				fieldname="custom_tender",
				fieldtype="Data",
				label="Tender Ref (Legacy)",
				insert_after="custom_o_and_m_period_months",
				hidden=1,
				read_only=1,
			),
			dict(
				fieldname="custom_tender_name",
				fieldtype="Data",
				label="Tender Name (Legacy)",
				insert_after="custom_tender",
				hidden=1,
				read_only=1,
			),
			dict(
				fieldname="custom_client_name",
				fieldtype="Data",
				label="Client Name",
				insert_after="custom_tender_name",
				hidden=1,
				read_only=1,
			),
			dict(
				fieldname="custom_tender_value",
				fieldtype="Currency",
				label="Tender Value (Legacy)",
				insert_after="custom_client_name",
				hidden=1,
				read_only=1,
			),
			# --- Cancellation ---
			dict(
				fieldname="custom_cancellation_section",
				fieldtype="Section Break",
				label="Cancellation Details",
				insert_after="custom_tender_value",
				collapsible=1,
				depends_on="eval:doc.status=='Cancelled'",
			),
			dict(
				fieldname="custom_cancellation_reason",
				fieldtype="Small Text",
				label="Cancellation Reason",
				insert_after="custom_cancellation_section",
			),
			dict(
				fieldname="custom_cancelled_by",
				fieldtype="Link",
				label="Cancelled By",
				options="User",
				insert_after="custom_cancellation_reason",
				read_only=1,
			),
			dict(
				fieldname="custom_cancellation_date",
				fieldtype="Date",
				label="Cancellation Date",
				insert_after="custom_cancelled_by",
				read_only=1,
			),
			dict(
				fieldname="custom_cancelled_date",
				fieldtype="Date",
				label="Cancelled Date",
				insert_after="custom_cancellation_date",
				read_only=1,
			),
		],
		# ═══════════════════════════════════════════════════════════════════
		# FM EXPENSE ITEM — Category for OPEX WBS linking
		# ═══════════════════════════════════════════════════════════════════
		"FM Expense Item": [
			dict(fieldname="custom_category", fieldtype="Link",
				label="Category", options="Project Cost Category",
				insert_after="expense_head", in_list_view=1),
		],
		# ═══════════════════════════════════════════════════════════════════
		# FINANCIAL MODEL — OPEX Working Capital
		# ═══════════════════════════════════════════════════════════════════
		"Financial Model": [
			dict(fieldname="custom_opex_wc_section", fieldtype="Section Break",
				label="OPEX Working Capital", insert_after="total_extra_expenses"),
			dict(fieldname="custom_opex_working_capital", fieldtype="Currency",
				label="OPEX Working Capital Amount", insert_after="custom_opex_wc_section"),
			dict(fieldname="custom_opex_interest_rate_wc", fieldtype="Percent",
				label="Interest Rate - Working Capital % (OPEX)",
				insert_after="custom_opex_working_capital", default="12"),
			dict(fieldname="custom_column_break_opex_wc", fieldtype="Column Break",
				insert_after="custom_opex_interest_rate_wc"),
			dict(fieldname="custom_opex_interest_on_wc_annual", fieldtype="Currency",
				label="Interest on WC - Annual (OPEX)",
				insert_after="custom_column_break_opex_wc", read_only=1,
				description="WC Amount x WC Interest Rate. Fixed each year."),
			dict(fieldname="custom_opex_moratorium_years", fieldtype="Float",
				label="Moratorium Period (Years) (OPEX)",
				insert_after="custom_opex_interest_on_wc_annual",
				description="No repayment during this period. Decimal allowed (e.g. 0.5 = 6 months)"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# MATERIAL REQUEST — WBS Allocations
		# ═══════════════════════════════════════════════════════════════════
		"Material Request": [
			dict(fieldname="custom_financial_model", fieldtype="Link",
				label="Financial Model", options="Financial Model",
				insert_after="schedule_date", in_standard_filter=1,
				module="Detox Project"),
			dict(fieldname="custom_wbs_allocations_section", fieldtype="Section Break",
				label="WBS Allocations", insert_after="custom_financial_model"),
			# no_copy: a mapped document fills it from its own items (overrides/purchase_wbs.py).
			# read_only=0 is explicit because update only overwrites the keys passed here.
			dict(fieldname="custom_wbs_allocations", fieldtype="Table",
				label="WBS Allocations", options="WBS Allocation", read_only=0, no_copy=1,
				insert_after="custom_wbs_allocations_section"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# BLANKET ORDER — Financial Model
		# ═══════════════════════════════════════════════════════════════════
		"Blanket Order": [
			dict(fieldname="custom_financial_model", fieldtype="Link",
				label="Financial Model", options="Financial Model",
				insert_after="naming_series", in_standard_filter=1,
				module="Detox Project"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# BLANKET ORDER ITEM / SALES ORDER ITEM — Per-item Revenue WBS
		# no_copy: mapping must not put a Revenue WBS on Delivery Note or Purchase
		# Order rows; overrides/purchase_wbs.py copies it to the next sales document.
		# ═══════════════════════════════════════════════════════════════════
		"Blanket Order Item": [
			dict(fieldname="custom_wbs_element", fieldtype="Link",
				label="WBS Element", options="WBS Element", insert_after="rate", no_copy=1),
			dict(fieldname="custom_sub_wbs_element", fieldtype="Link",
				label="Sub WBS Element", options="Sub WBS Element",
				insert_after="custom_wbs_element", no_copy=1),
		],
		"Sales Order Item": [
			dict(fieldname="custom_wbs_element", fieldtype="Link",
				label="WBS Element", options="WBS Element", insert_after="project", no_copy=1),
			dict(fieldname="custom_sub_wbs_element", fieldtype="Link",
				label="Sub WBS Element", options="Sub WBS Element",
				insert_after="custom_wbs_element", no_copy=1),
		],
		# ═══════════════════════════════════════════════════════════════════
		# MATERIAL REQUEST ITEM — Per-item WBS assignment
		# ═══════════════════════════════════════════════════════════════════
		"Material Request Item": [
			dict(fieldname="custom_wbs_element", fieldtype="Link",
				label="WBS Element", options="WBS Element", insert_after="project"),
			dict(fieldname="custom_sub_wbs_element", fieldtype="Link",
				label="Sub WBS Element", options="Sub WBS Element",
				insert_after="custom_wbs_element"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# PURCHASE ORDER — WBS Allocations
		# ═══════════════════════════════════════════════════════════════════
		"Purchase Order": [
			dict(fieldname="custom_wbs_allocations_section", fieldtype="Section Break",
				label="WBS Allocations", insert_after="project"),
			# no_copy: a mapped document fills it from its own items (overrides/purchase_wbs.py).
			# read_only=0 is explicit because update only overwrites the keys passed here.
			dict(fieldname="custom_wbs_allocations", fieldtype="Table",
				label="WBS Allocations", options="WBS Allocation", read_only=0, no_copy=1,
				insert_after="custom_wbs_allocations_section"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# PURCHASE ORDER ITEM — Per-item WBS assignment
		# ═══════════════════════════════════════════════════════════════════
		"Purchase Order Item": [
			dict(fieldname="custom_wbs_element", fieldtype="Link",
				label="WBS Element", options="WBS Element", insert_after="project"),
			dict(fieldname="custom_sub_wbs_element", fieldtype="Link",
				label="Sub WBS Element", options="Sub WBS Element",
				insert_after="custom_wbs_element"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# PURCHASE INVOICE — WBS Allocations
		# ═══════════════════════════════════════════════════════════════════
		"Purchase Invoice": [
			dict(fieldname="custom_wbs_allocations_section", fieldtype="Section Break",
				label="WBS Allocations", insert_after="project"),
			# no_copy: a mapped document fills it from its own items (overrides/purchase_wbs.py).
			# read_only=0 is explicit because update only overwrites the keys passed here.
			dict(fieldname="custom_wbs_allocations", fieldtype="Table",
				label="WBS Allocations", options="WBS Allocation", read_only=0, no_copy=1,
				insert_after="custom_wbs_allocations_section"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# PURCHASE INVOICE ITEM — Per-item WBS assignment
		# ═══════════════════════════════════════════════════════════════════
		"Purchase Invoice Item": [
			dict(fieldname="custom_wbs_element", fieldtype="Link",
				label="WBS Element", options="WBS Element", insert_after="project"),
			dict(fieldname="custom_sub_wbs_element", fieldtype="Link",
				label="Sub WBS Element", options="Sub WBS Element",
				insert_after="custom_wbs_element"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# PURCHASE RECEIPT — WBS Allocations
		# ═══════════════════════════════════════════════════════════════════
		"Purchase Receipt": [
			dict(fieldname="custom_wbs_allocations_section", fieldtype="Section Break",
				label="WBS Allocations", insert_after="project"),
			# no_copy: a mapped document fills it from its own items (overrides/purchase_wbs.py).
			# read_only=0 is explicit because update only overwrites the keys passed here.
			dict(fieldname="custom_wbs_allocations", fieldtype="Table",
				label="WBS Allocations", options="WBS Allocation", read_only=0, no_copy=1,
				insert_after="custom_wbs_allocations_section"),
		],
		# ═══════════════════════════════════════════════════════════════════
		# ZWR12 REPORT PREREQ — Quality Inspection remarks
		# ═══════════════════════════════════════════════════════════════════
		"Quality Inspection": [
			dict(fieldname="custom_remarks_chemist", fieldtype="Small Text",
				label="Remarks (Chemist)", insert_after="custom_analysis_summary",
				description="Chemist's quick-check observations (e.g. Cl-1.54%). Shown in Gate Pass ZWR12 report."),
			dict(fieldname="custom_remarks_crm", fieldtype="Small Text",
				label="Remarks (CRM)", insert_after="custom_remarks_chemist",
				description="CRM action on the QC result (e.g. 'No Activity Required.')."),
		],
		# ═══════════════════════════════════════════════════════════════════
		# ZWR12 REPORT PREREQ — Gate Pass document review + QI status denormal
		# ═══════════════════════════════════════════════════════════════════
		"Gate Pass": [
			dict(fieldname="custom_document_review", fieldtype="Select",
				label="Document Review",
				options="\nPending\nAccepted\nRejected",
				insert_after="term_card",
				default="Pending"),
			dict(fieldname="custom_qi_status", fieldtype="Data",
				label="QI Status",
				insert_after="quality_review",
				read_only=1,
				description="Latest QC decision (Accepted/Rejected/Pending). Denormalised from Quality Inspection."),
		],
		# ═══════════════════════════════════════════════════════════════════
		# ZWR12 REPORT PREREQ — Customer PCB ID
		# ═══════════════════════════════════════════════════════════════════
		"Customer": [
			dict(fieldname="custom_pcb_id", fieldtype="Data",
				label="PCB ID", insert_after="customer_name",
				description="Pollution Control Board ID for this customer. Appears in Gate Pass ZWR12 report."),
		],
	}

	# ═══════════════════════════════════════════════════════════════════
	# TENDER MANAGEMENT — Conditional (only if doctype exists)
	# ═══════════════════════════════════════════════════════════════════
	if frappe.db.exists("DocType", "Tender Management"):
		custom_fields["Tender Management"] = [
			dict(
				fieldname="custom_linked_project",
				fieldtype="Link",
				label="Linked Project",
				options="Project",
				insert_after="status",
				read_only=1,
			),
			dict(
				fieldname="custom_project_status",
				fieldtype="Data",
				label="Project Status",
				insert_after="custom_linked_project",
				read_only=1,
			),
		]

	create_custom_fields(custom_fields, update=True)


def create_project_types():
	"""Create standard Project Types for Detox Group."""
	project_types = ["EPC", "O&M", "EPC + O&M", "Internal CAPEX", "Investment"]
	for pt in project_types:
		if not frappe.db.exists("Project Type", pt):
			frappe.get_doc(
				{
					"doctype": "Project Type",
					"project_type": pt,
				}
			).insert(ignore_permissions=True)


def setup_workflows():
	"""Create Project Approval Workflow."""
	if frappe.db.exists("Workflow", "Project Approval Workflow"):
		return

	try:
		workflow = frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": "Project Approval Workflow",
				"document_type": "Project",
				"is_active": 1,
				"send_email_alert": 1,
				"states": [
					{"state": "Draft", "style": "Warning", "doc_status": "0", "allow_edit": "Projects User"},
					{
						"state": "Pending Approval",
						"style": "Primary",
						"doc_status": "0",
						"allow_edit": "Projects Manager",
					},
					{
						"state": "Approved",
						"style": "Success",
						"doc_status": "0",
						"allow_edit": "Projects Manager",
					},
					{
						"state": "Rejected",
						"style": "Danger",
						"doc_status": "0",
						"allow_edit": "Projects Manager",
					},
				],
				"transitions": [
					{
						"state": "Draft",
						"action": "Submit for Approval",
						"next_state": "Pending Approval",
						"allowed": "Projects User",
					},
					{
						"state": "Pending Approval",
						"action": "Approve",
						"next_state": "Approved",
						"allowed": "Projects Manager",
					},
					{
						"state": "Pending Approval",
						"action": "Reject",
						"next_state": "Rejected",
						"allowed": "Projects Manager",
					},
					{
						"state": "Rejected",
						"action": "Resubmit",
						"next_state": "Pending Approval",
						"allowed": "Projects User",
					},
				],
			}
		)
		workflow.insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Workflow Setup Error")


def setup_notifications():
	"""Create Budget Threshold Alert notification."""
	if frappe.db.exists("Notification", "Budget Threshold Alert"):
		return

	try:
		notification = frappe.get_doc(
			{
				"doctype": "Notification",
				"name": "Budget Threshold Alert",
				"subject": "Budget Alert: {{ doc.wbs_name }} at {{ doc.budget_utilization_pct }}% utilization",
				"document_type": "WBS Element",
				"event": "Value Change",
				"value_changed": "budget_utilization_pct",
				"condition": "(doc.budget_utilization_pct or 0) >= 80",
				"channel": "Email",
				"message": """<p>WBS Element <b>{{ doc.wbs_name }}</b> ({{ doc.name }}) has reached
<b>{{ doc.budget_utilization_pct }}%</b> budget utilization.</p>
<p>Budget: {{ frappe.format_value(doc.total_budget, {'fieldtype': 'Currency'}) }}<br>
Spent: {{ frappe.format_value(doc.total_spent, {'fieldtype': 'Currency'}) }}</p>
<p>Please review and take necessary action.</p>""",
				"module": "Detox Project",
				"enabled": 1,
			}
		)
		notification.append("recipients", {"receiver_by_role": "Projects Manager"})
		notification.insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Notification Setup Error")


def patch_fm_wbs_fields_to_link():
	"""Convert budgeting_tool's Financial Model child-table WBS fields from Data to Link.

	Uses Property Setters so we don't need to modify budgeting_tool source code.
	Runs on every migrate — Property Setters are idempotent.
	"""
	if not frappe.db.exists("DocType", "Financial Model"):
		return

	# Find all child tables of Financial Model
	meta = frappe.get_meta("Financial Model")
	child_tables = [df.options for df in meta.fields if df.fieldtype == "Table" and df.options]

	field_map = {
		"wbs_category": ("Link", "WBS Element"),
		"sub_wbs": ("Link", "Sub WBS Element"),
	}

	for child_dt in child_tables:
		child_meta = frappe.get_meta(child_dt)
		for fieldname, (new_fieldtype, new_options) in field_map.items():
			if not child_meta.has_field(fieldname):
				continue

			# Create or update Property Setter for fieldtype
			_set_property(child_dt, fieldname, "fieldtype", new_fieldtype)
			# Create or update Property Setter for options (Link target)
			_set_property(child_dt, fieldname, "options", new_options)


def _set_property(doctype, fieldname, prop, value):
	"""Create or update a single Property Setter."""
	ps_name = f"{doctype}-{fieldname}-{prop}"
	if frappe.db.exists("Property Setter", ps_name):
		frappe.db.set_value("Property Setter", ps_name, "value", value)
	else:
		frappe.get_doc(
			{
				"doctype": "Property Setter",
				"name": ps_name,
				"doctype_or_field": "DocField",
				"doc_type": doctype,
				"field_name": fieldname,
				"property": prop,
				"value": value,
				"property_type": "Data",
				"module": "Detox Project",
			}
		).insert(ignore_permissions=True)


def heal_duplicate_wbs_allocations():
	"""ABP2-I455 (Sahil 2026-06-15) — collapse duplicate WBS Allocation
	rows on existing MR / PO / PI / PR docs.

	Frappe's get_mapped_doc auto-copy (frappe/model/mapper.py:102-118)
	appends rows from every source doc when "Get Items From" is used
	to merge multiple MRs into one PO. Pre-fix, duplicates persisted on
	submitted docs. This heal runs once per after_migrate, deletes
	duplicate rows by (parent, wbs_element, sub_wbs_element) keeping
	the lowest-idx row, then re-indexes the surviving rows. Idempotent
	— second run finds zero duplicates and exits silently.

	Submitted docs ARE modified (direct SQL bypassing docstatus guards)
	because the row layout in this child table doesn't affect GL
	entries — `_update_wbs_spent` reads from PO Item / PI Item rows
	directly, not from custom_wbs_allocations. Cleaning the noise out
	is safe.
	"""
	if not frappe.db.exists("DocType", "WBS Allocation"):
		return

	# Find every (parenttype, parent, wbs_element, sub_wbs_element) combo
	# with more than one row. The MIN(name) is the keeper; the others die.
	dups = frappe.db.sql(
		"""
		SELECT parenttype, parent,
		       COALESCE(wbs_element, '') AS wbs,
		       COALESCE(sub_wbs_element, '') AS sub_wbs,
		       MIN(name)  AS keep_name,
		       COUNT(*)   AS n,
		       GROUP_CONCAT(name) AS all_names
		FROM `tabWBS Allocation`
		WHERE parenttype IN ('Material Request','Purchase Order',
		                     'Purchase Invoice','Purchase Receipt')
		GROUP BY parenttype, parent,
		         COALESCE(wbs_element,''), COALESCE(sub_wbs_element,'')
		HAVING COUNT(*) > 1
		""",
		as_dict=True,
	)

	if not dups:
		print("detox_project: heal_duplicate_wbs_allocations — nothing to do.")
		return

	parents_touched = set()
	total_deleted = 0
	for d in dups:
		all_names = d["all_names"].split(",")
		victims = [n for n in all_names if n != d["keep_name"]]
		if not victims:
			continue
		placeholders = ",".join(["%s"] * len(victims))
		frappe.db.sql(
			f"DELETE FROM `tabWBS Allocation` WHERE name IN ({placeholders})",
			tuple(victims),
		)
		total_deleted += len(victims)
		parents_touched.add((d["parenttype"], d["parent"]))

	# Re-index surviving rows on every touched parent so the grid is tidy.
	for parenttype, parent in parents_touched:
		rows = frappe.db.sql(
			"""SELECT name FROM `tabWBS Allocation`
			   WHERE parenttype=%s AND parent=%s
			   ORDER BY idx, name""",
			(parenttype, parent),
		)
		for new_idx, (row_name,) in enumerate(rows, start=1):
			frappe.db.set_value(
				"WBS Allocation", row_name, "idx", new_idx,
				update_modified=False,
			)

	frappe.db.commit()
	print(
		f"detox_project: heal_duplicate_wbs_allocations — deleted {total_deleted} "
		f"duplicate row(s) across {len(parents_touched)} parent doc(s)."
	)


def heal_wbs_budget_spent():
	"""ABP2-I439 (Sahil 2026-06-10) — re-stamp budget_spent + budget_
	utilization_pct on every WBS Element + Sub WBS Element that has
	any submitted PO or PI allocation.

	Two reasons:
	  • The old refresh_spent_amounts summed Purchase Orders only.
	    Direct PIs (no parent PO) never moved budget_spent — Sahil's
	    'PO/PI created but budget is not getting utilized' complaint.
	  • Even on the WBS rows where the old formula was right, the
	    stored budget_spent may carry stale numbers from before the
	    ABP2-I455 dedup heal (when duplicate WBS Allocations
	    inflated the sum).

	The fix itself lives in WBS Element / Sub WBS Element's
	refresh_spent_amounts (now sums PO + PI minus PI→PO double-count).
	This heal calls that method on every WBS row that has any
	WBS Allocation row in the WBS Allocation table.

	Idempotent — second run produces the same numbers.
	"""
	if not frappe.db.exists("DocType", "WBS Element"):
		return

	# Find WBS Elements touched by any WBS Allocation (PO or PI).
	wbs_names = [r[0] for r in frappe.db.sql(
		"""SELECT DISTINCT wbs_element
		   FROM `tabWBS Allocation`
		   WHERE parenttype IN ('Purchase Order', 'Purchase Invoice')
		     AND wbs_element IS NOT NULL
		     AND wbs_element != ''"""
	)]
	healed_wbs = 0
	for n in wbs_names:
		try:
			frappe.get_doc("WBS Element", n).refresh_spent_amounts()
			healed_wbs += 1
		except Exception:
			frappe.log_error(
				frappe.get_traceback(),
				f"ABP2-I439 heal WBS Element {n}",
			)

	sub_wbs_names = [r[0] for r in frappe.db.sql(
		"""SELECT DISTINCT sub_wbs_element
		   FROM `tabWBS Allocation`
		   WHERE parenttype IN ('Purchase Order', 'Purchase Invoice')
		     AND sub_wbs_element IS NOT NULL
		     AND sub_wbs_element != ''"""
	)]
	healed_sub = 0
	for n in sub_wbs_names:
		try:
			frappe.get_doc("Sub WBS Element", n).refresh_spent_amounts()
			healed_sub += 1
		except Exception:
			frappe.log_error(
				frappe.get_traceback(),
				f"ABP2-I439 heal Sub WBS Element {n}",
			)

	print(
		f"detox_project: heal_wbs_budget_spent — refreshed "
		f"{healed_wbs} WBS Element(s) + {healed_sub} Sub WBS Element(s)."
	)


def fix_budget_notification():
	"""Fix Budget Threshold Alert notification to use renamed field names."""
	if not frappe.db.exists("Notification", "Budget Threshold Alert"):
		return

	old_fields = {
		"overall_utilization_pct": "budget_utilization_pct",
		"total_budget": "budget_amount",
		"total_spent": "budget_spent",
	}

	n = frappe.get_doc("Notification", "Budget Threshold Alert")
	changed = False

	for old, new in old_fields.items():
		if old in (n.condition or ""):
			n.condition = n.condition.replace(old, new)
			changed = True
		if old in (n.subject or ""):
			n.subject = n.subject.replace(old, new)
			changed = True
		if old in (n.message or ""):
			n.message = n.message.replace(old, new)
			changed = True
		if n.value_changed == old:
			n.value_changed = new
			changed = True

	if changed:
		n.flags.ignore_permissions = True
		n.save()
		frappe.db.commit()


def cleanup_old_wbs_fields():
	"""Remove old single WBS Element/Sub WBS Element custom fields from MR/PO/PI/PR.

	These were replaced by the WBS Allocations child table.
	"""
	old_fields = [
		# MR
		("Material Request", "custom_wbs_section"),
		("Material Request", "custom_wbs_element"),
		("Material Request", "custom_sub_wbs_element"),
		("Material Request", "custom_request_type"),
		("Material Request", "custom_column_break_wbs_mr"),
		("Material Request", "custom_project_approver"),
		("Material Request", "custom_project_site"),
		# MR Item — KEEP: custom_wbs_element, custom_sub_wbs_element (needed for item-level WBS)
		# PO
		("Purchase Order", "custom_wbs_section"),
		("Purchase Order", "custom_wbs_element"),
		("Purchase Order", "custom_sub_wbs_element"),
		("Purchase Order", "custom_po_type"),
		# PO Item — KEEP: custom_wbs_element, custom_sub_wbs_element (needed for item-level WBS)
		# PI
		("Purchase Invoice", "custom_wbs_section"),
		("Purchase Invoice", "custom_wbs_element"),
		("Purchase Invoice", "custom_sub_wbs_element"),
		# PR
		("Purchase Receipt", "custom_wbs_section"),
		("Purchase Receipt", "custom_wbs_element"),
		("Purchase Receipt", "custom_sub_wbs_element"),
	]

	for dt, fieldname in old_fields:
		cf_name = f"{dt}-{fieldname}"
		if frappe.db.exists("Custom Field", cf_name):
			frappe.delete_doc("Custom Field", cf_name, force=True)

	frappe.db.commit()


def create_fm_property_setters():
	"""Create Property Setters for Financial Model customizations."""
	if not frappe.db.exists("DocType", "Financial Model"):
		return

	# ── Rename Working Capital to CAPEX Working Capital ──
	_set_property("Financial Model", "working_capital_amount", "label",
		"CAPEX Working Capital Amount")

	# ── Make equity_percent and loan_percent editable ──
	_set_property("Financial Model", "equity_percent", "read_only", "0")
	_set_property("Financial Model", "loan_percent", "read_only", "0")

	# ── Display "(in Cr)" description on Currency/summary fields ──
	cr_fields = [
		"total_project_cost", "total_balance_amount", "equity_amount",
		"loan_amount", "working_capital_amount", "total_annual_revenue",
		"total_annual_expenses", "total_extra_expenses", "gross_profit",
		"ebitda", "ebit", "pbt", "pat", "npv", "terminal_value",
	]
	for fieldname in cr_fields:
		_set_property("Financial Model", fieldname, "description", "(in Cr)")

	# ── Add CBG, INC, COMPOST to FM Expense Item.section options ──
	_set_property("FM Expense Item", "section", "options",
		"\nBiomining\nProcessing\nSharding - RDF\nOther\nCBG\nINC\nCOMPOST")

	frappe.db.commit()


def setup_fm_workflow():
	"""Create 4-level approval workflow for Financial Model."""
	# ── Create Roles ──
	for role_name in ("FM Maker", "FM Checker", "FM Approver", "FM HOD"):
		if not frappe.db.exists("Role", role_name):
			frappe.get_doc({
				"doctype": "Role",
				"role_name": role_name,
				"desk_access": 1,
			}).insert(ignore_permissions=True)

	# ── Create Workflow States ──
	state_styles = {
		"Pending Review": "Primary",
		"Pending Approval": "Info",
		"Pending HOD Approval": "Warning",
	}
	for state_name, style in state_styles.items():
		if not frappe.db.exists("Workflow State", state_name):
			frappe.get_doc({
				"doctype": "Workflow State",
				"workflow_state_name": state_name,
				"style": style,
			}).insert(ignore_permissions=True)

	# ── Create Workflow Action Masters ──
	for action_name in ("Submit for Review", "Approve Review", "Send Back",
						"Final Approve"):
		if not frappe.db.exists("Workflow Action Master", action_name):
			frappe.get_doc({
				"doctype": "Workflow Action Master",
				"workflow_action_name": action_name,
			}).insert(ignore_permissions=True)

	# ── Create Workflow ──
	wf_name = "Financial Model Approval Workflow"
	if frappe.db.exists("Workflow", wf_name):
		return

	try:
		workflow = frappe.get_doc({
			"doctype": "Workflow",
			"workflow_name": wf_name,
			"document_type": "Financial Model",
			"is_active": 1,
			"send_email_alert": 1,
			"states": [
				{"state": "Draft", "style": "Warning", "doc_status": "0",
					"allow_edit": "FM Maker"},
				{"state": "Pending Review", "style": "Primary", "doc_status": "0",
					"allow_edit": "FM Checker"},
				{"state": "Pending Approval", "style": "Info", "doc_status": "0",
					"allow_edit": "FM Approver"},
				{"state": "Pending HOD Approval", "style": "Warning", "doc_status": "0",
					"allow_edit": "FM HOD"},
				{"state": "Approved", "style": "Success", "doc_status": "1",
					"allow_edit": "FM HOD"},
				{"state": "Rejected", "style": "Danger", "doc_status": "0",
					"allow_edit": "FM Maker"},
			],
			"transitions": [
				{"state": "Draft", "action": "Submit for Review",
					"next_state": "Pending Review", "allowed": "FM Maker"},
				{"state": "Pending Review", "action": "Approve Review",
					"next_state": "Pending Approval", "allowed": "FM Checker"},
				{"state": "Pending Review", "action": "Send Back",
					"next_state": "Draft", "allowed": "FM Checker"},
				{"state": "Pending Approval", "action": "Approve",
					"next_state": "Pending HOD Approval", "allowed": "FM Approver"},
				{"state": "Pending Approval", "action": "Reject",
					"next_state": "Draft", "allowed": "FM Approver"},
				{"state": "Pending HOD Approval", "action": "Final Approve",
					"next_state": "Approved", "allowed": "FM HOD"},
				{"state": "Pending HOD Approval", "action": "Reject",
					"next_state": "Draft", "allowed": "FM HOD"},
			],
		})
		workflow.insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(frappe.get_traceback(), "FM Workflow Setup Error")


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 1 — Production Plan No-BOM customizations
# ---------------------------------------------------------------------------
def setup_production_plan_no_bom():
	"""Phase 1 of ABP2-I419 (Sahil 2026-06-15, Out of BRD).

	Adds to Production Plan:
	  - Custom Field `custom_no_bom` (Check) — toggles No-BOM mode.
	  - Custom Field `custom_cost_center` (Link → Cost Center) on header.
	  - Custom Field `custom_fg_items` (Table → Detox Production Plan FG)
	    — Table 1, finished goods to manufacture.
	  - Custom Field `custom_operations` (Table → Detox Production Plan
	    Operation) — Table 2, operations + RM/service rows.
	  - Property Setter making `project` mandatory.

	The two child DocTypes (`Detox Production Plan FG`,
	`Detox Production Plan Operation`) ship as source files under
	detox_project/doctype/ and reload via `bench migrate`.

	Subsequent phases (CC + Project mandatory everywhere, Stock Entry
	Manufacture customizations, subcontracting, reports, deposits) are
	tracked separately and not delivered here.

	Idempotent.
	"""
	if not frappe.db.exists("DocType", "Production Plan"):
		return

	fields = [
		{
			"fieldname": "custom_no_bom",
			"label": "No BOM",
			"fieldtype": "Check",
			"insert_after": "company",
			"default": "0",
			"description": (
				"When checked, hides the standard BOM / Sales Order / "
				"Material Request sections and uses the custom Finished "
				"Goods + Operations tables instead."
			),
			"module": "Detox Project",
		},
		{
			"fieldname": "custom_cost_center",
			"label": "Cost Center",
			"fieldtype": "Link",
			"options": "Cost Center",
			"insert_after": "custom_no_bom",
			"reqd": 0,
			"description": (
				"Header-level Cost Center; cascades to Work Orders and "
				"Stock Entries created from this plan."
			),
			"module": "Detox Project",
		},
		# Sahil Image #16 — Project field next to Cost Center. Proxy
		# for the native `project` field (which lives in the Filters
		# section further down and is awkward to surface there).
		# Client Script keeps both in sync; saving sets doc.project so
		# the Phase 2 validate + native reqd are satisfied.
		{
			"fieldname": "custom_project_col_break",
			"label": "",
			"fieldtype": "Column Break",
			"insert_after": "custom_cost_center",
			"module": "Detox Project",
		},
		{
			"fieldname": "custom_project",
			"label": "Project",
			"fieldtype": "Link",
			"options": "Project",
			"insert_after": "custom_project_col_break",
			"mandatory_depends_on": "eval:doc.custom_no_bom",
			"description": "Project for this plan. Synced to the native Project field on save.",
			"module": "Detox Project",
		},
		{
			"fieldname": "custom_no_bom_section",
			"label": "Finished Goods (No-BOM)",
			"fieldtype": "Section Break",
			"insert_after": "custom_project",
			"depends_on": "eval:doc.custom_no_bom",
			"module": "Detox Project",
		},
		{
			"fieldname": "custom_fg_items",
			"label": "Finished Goods",
			"fieldtype": "Table",
			"options": "Detox Production Plan FG",
			"insert_after": "custom_no_bom_section",
			"depends_on": "eval:doc.custom_no_bom",
			"description": "Table 1 — Finished goods to manufacture in this plan.",
			"module": "Detox Project",
		},
		{
			"fieldname": "custom_operations_section",
			"label": "Operations & Materials/Services (No-BOM)",
			"fieldtype": "Section Break",
			"insert_after": "custom_fg_items",
			"depends_on": "eval:doc.custom_no_bom",
			"module": "Detox Project",
		},
		{
			"fieldname": "custom_operations",
			"label": "Operations & Materials",
			"fieldtype": "Table",
			"options": "Detox Production Plan Operation",
			"insert_after": "custom_operations_section",
			"depends_on": "eval:doc.custom_no_bom",
			# Rows may be added / removed on a SUBMITTED plan. Frappe's
			# parent-side check is row-count only, so this is what lifts
			# "Not allowed to change Operations & Materials ... from 7 to 8".
			"allow_on_submit": 1,
			"description": (
				"Table 2 — Flat per-row operations with materials / "
				"services. Marking a row is_subcontracted converts it "
				"into a job-work step driven from the plan."
			),
			"module": "Detox Project",
		},
	]

	created_or_updated = 0
	for spec in fields:
		name = f"Production Plan-{spec['fieldname']}"
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			dirty = False
			for k, v in spec.items():
				if (cf.get(k) or "") != (v or ""):
					cf.set(k, v)
					dirty = True
			if dirty:
				cf.save(ignore_permissions=True)
				created_or_updated += 1
			continue
		cf = frappe.get_doc({
			"doctype": "Custom Field",
			"dt": "Production Plan",
			**spec,
		})
		cf.insert(ignore_permissions=True)
		created_or_updated += 1

	# Property Setters:
	#   - project   reqd=1 (mandatory everywhere — FR-22)
	#   - po_items  reqd=0 (the native "Assembly Items" table is reqd=1
	#                       in v16; relax it so No-BOM mode plans can
	#                       save with `custom_fg_items` instead. Phase 2
	#                       adds a validate hook enforcing 'one of
	#                       po_items OR custom_fg_items must be filled'.)
	property_setters = [
		("Production Plan-project-reqd", "project", "reqd", "Check", "1"),
		("Production Plan-po_items-reqd", "po_items", "reqd", "Check", "0"),
		# Sahil Image #14 — native Production Plan.project depends_on is
		# 'eval: doc.get_items_from == "Sales Order"', so the field stays
		# hidden in No-BOM mode and the user can't satisfy the reqd=1 we
		# set above. Widen the gate to also show when custom_no_bom = 1.
		("Production Plan-project-depends_on", "project", "depends_on", "Code",
		 'eval: doc.get_items_from == "Sales Order" || doc.custom_no_bom'),
		# Mirror the same widening for `customer` — symmetric with project.
		("Production Plan-customer-depends_on", "customer", "depends_on", "Code",
		 'eval: doc.get_items_from == "Sales Order" || doc.custom_no_bom'),
		# The PARENT 'Filters' section break also gates on
		# `eval: doc.get_items_from`, which is empty in No-BOM mode →
		# the whole section is hidden, taking project/customer/warehouse
		# down with it (Sahil Image #15). Widen the section's gate too.
		("Production Plan-filters-depends_on", "filters", "depends_on", "Code",
		 "eval: doc.get_items_from || doc.custom_no_bom"),
	]
	for ps_name, field, prop, ptype, value in property_setters:
		if frappe.db.exists("Property Setter", ps_name):
			ps = frappe.get_doc("Property Setter", ps_name)
			if ps.value != value:
				ps.value = value
				ps.save(ignore_permissions=True)
			continue
		frappe.get_doc({
			"doctype": "Property Setter",
			"name": ps_name,
			"doctype_or_field": "DocField",
			"doc_type": "Production Plan",
			"field_name": field,
			"property": prop,
			"property_type": ptype,
			"value": value,
			"module": "Detox Project",
		}).insert(ignore_permissions=True)

	frappe.clear_cache(doctype="Production Plan")
	print(
		f"detox_project: setup_production_plan_no_bom — "
		f"{created_or_updated} Custom Field(s) upserted."
	)


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 2 — CC + Project mandatory across the manufacturing
# document chain (FR-22..25, VAL-01..02, VAL-06..07, VAL-17)
# ---------------------------------------------------------------------------
def setup_phase2_cc_project_enforcement():
	"""Adds the gaps detox_waste_management's enforcement skipped:

	  - Stock Entry header.cost_center (Custom Field; the standard SE
	    has none).
	  - Work Order.custom_cost_center (Custom Field, header CC).
	  - Work Order Item.cost_center + .project (Custom Fields).
	  - Property Setter: Work Order.project reqd=1.
	  - Property Setter: Purchase Order Item.cost_center reqd=1 + project reqd=1.
	  - Property Setter: Purchase Receipt Item.cost_center reqd=1 + project reqd=1.

	The validate hook + cascade hook in
	detox_project.detox_project.overrides.cc_project_guard wire to
	these via hooks.py.

	Idempotent.
	"""
	custom_fields = [
		# ABP2 SE Cost Center refactor (Sahil 2026-06-26) — ERPNext 16.25
		# now ships a standard `cost_center` field on the Stock Entry
		# header (we were on 16.6 locally when the original CF was added,
		# so the duplicate wasn't visible to us; prod was already on 16.25
		# and showed BOTH Cost Centers).
		#
		# Resolution: drop the detox_project `custom_cost_center` CF on
		# Stock Entry entirely; use the standard `cost_center` field as
		# the canonical one. The Stock Entry-specific Custom Field is
		# now removed from this spec list; heal_drop_se_custom_cost_center
		# (below) deletes the existing CF on benches that had it.
		#
		# Cascade callers (gate_pass, cc_project_guard, stock_entry_
		# manufacture) now write to `cost_center` instead of
		# `custom_cost_center`.
		#
		# Work Order, Production Plan, Subcontracting Order keep their
		# `custom_cost_center` CF because those doctypes have no
		# standard cost_center header field.
		#
		# Work Order header — CC (no native field on Work Order).
		{
			"dt": "Work Order",
			"fieldname": "custom_cost_center",
			"label": "Cost Center",
			"fieldtype": "Link",
			"options": "Cost Center",
			"insert_after": "project",
			"reqd": 1,
			"description": (
				"Header Cost Center. Cascaded from the Production Plan on "
				"submit (L05); stamped onto generated Stock Entries (L06)."
			),
		},
		# Work Order Item — CC + Project (no native fields on Work Order Item).
		{
			"dt": "Work Order Item",
			"fieldname": "cost_center",
			"label": "Cost Center",
			"fieldtype": "Link",
			"options": "Cost Center",
			"insert_after": "item_name",
			"reqd": 1,
		},
		{
			"dt": "Work Order Item",
			"fieldname": "project",
			"label": "Project",
			"fieldtype": "Link",
			"options": "Project",
			"insert_after": "cost_center",
			"reqd": 1,
		},
	]
	created = 0
	for spec in custom_fields:
		dt = spec["dt"]
		if not frappe.db.exists("DocType", dt):
			continue
		name = f"{dt}-{spec['fieldname']}"
		spec = {**spec, "module": "Detox Project"}
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			dirty = False
			for k, v in spec.items():
				if k == "dt":
					continue
				if (cf.get(k) or "") != (v or ""):
					cf.set(k, v)
					dirty = True
			if dirty:
				cf.save(ignore_permissions=True)
				created += 1
			continue
		frappe.get_doc({"doctype": "Custom Field", **spec}).insert(ignore_permissions=True)
		created += 1

	# Property Setters — bring everything to reqd=1 across the chain.
	property_setters = [
		# Work Order
		("Work Order-project-reqd", "Work Order", "project", "reqd", "Check", "1"),
		# Purchase Order Item — make item-level CC + Project mandatory (FR-22, VAL-17).
		("Purchase Order Item-cost_center-reqd", "Purchase Order Item", "cost_center", "reqd", "Check", "1"),
		("Purchase Order Item-project-reqd", "Purchase Order Item", "project", "reqd", "Check", "1"),
		# Purchase Receipt Item — same.
		("Purchase Receipt Item-cost_center-reqd", "Purchase Receipt Item", "cost_center", "reqd", "Check", "1"),
		("Purchase Receipt Item-project-reqd", "Purchase Receipt Item", "project", "reqd", "Check", "1"),
	]
	for ps_name, dt, field, prop, ptype, value in property_setters:
		if not frappe.db.exists("DocType", dt):
			continue
		if frappe.db.exists("Property Setter", ps_name):
			ps = frappe.get_doc("Property Setter", ps_name)
			if ps.value != value:
				ps.value = value
				ps.save(ignore_permissions=True)
			continue
		frappe.get_doc({
			"doctype": "Property Setter",
			"name": ps_name,
			"doctype_or_field": "DocField",
			"doc_type": dt,
			"field_name": field,
			"property": prop,
			"property_type": ptype,
			"value": value,
			"module": "Detox Project",
		}).insert(ignore_permissions=True)

	for dt in ("Stock Entry", "Work Order", "Work Order Item",
	           "Purchase Order Item", "Purchase Receipt Item"):
		try:
			frappe.clear_cache(doctype=dt)
		except Exception:
			pass

	print(
		f"detox_project: setup_phase2_cc_project_enforcement — "
		f"{created} Custom Field(s) upserted."
	)


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 3 — Stock Entry Manufacture customizations
# (FR-07..14, L08..L12, VAL-08..14)
# ---------------------------------------------------------------------------
def setup_phase3_stock_entry_manufacture():
	"""Custom Fields + Property Setters for the Stock Entry Manufacture
	flow. Adds:

	  Stock Entry header:
	    - custom_process_selection (Select, options populated client-side
	      from the linked plan's Table 2 operation names).
	    - custom_production_time (Float, mandatory on Mfg SEs).
	    - custom_time_uom (Select Hours / Minutes, default Hours).

	  Stock Entry Detail (per source row):
	    - custom_purchase_order (Link → Purchase Order).
	    - custom_purchase_order_item (Link → Purchase Order Item).
	    - additional_cost (Currency, holds the fetched PO rate from
	      L12 for variance reporting).

	  Property Setters: source-row item, uom, basic_rate, expense_account
	  read-only on Stock Entry Detail. (qty stays editable — L09.)

	Idempotent.
	"""
	custom_fields = [
		# --- Stock Entry header ---
		{
			"dt": "Stock Entry",
			"fieldname": "custom_process_section",
			"label": "Manufacturing Process",
			"fieldtype": "Section Break",
			# Sahil Image #19 — surface Process + Production Plan directly
			# beneath Posting Time so the user sees the plan linkage where
			# they expect it. (Was previously buried under custom_cost_center.)
			"insert_after": "posting_time",
			"depends_on": (
				"eval:[\"Manufacture\",\"Material Transfer for Manufacture\","
				"\"Repack\"].includes(doc.stock_entry_type)"
			),
		},
		# Sahil Image #19 — Stock Entry has no native production_plan
		# Link; add it as the first field in the new section so the user
		# can pick which plan this SE is recording production against.
		# The Phase 3 client script reads frm.doc.production_plan to
		# populate the Process dropdown's options from the plan's Table 2.
		{
			"dt": "Stock Entry",
			"fieldname": "production_plan",
			"label": "Production Plan",
			"fieldtype": "Link",
			"options": "Production Plan",
			"insert_after": "custom_process_section",
			"description": (
				"Source Production Plan. Set automatically when the SE is "
				"created via 'Create > Stock Entry' on a submitted plan."
			),
		},
		{
			"dt": "Stock Entry",
			"fieldname": "custom_process_selection",
			"label": "Process",
			"fieldtype": "Select",
			"insert_after": "production_plan",
			"options": "",
			"description": (
				"Operation from the linked Production Plan. Picking one "
				"clears the source rows and re-fetches them from the plan."
			),
		},
		{
			"dt": "Stock Entry",
			"fieldname": "custom_time_column",
			"label": "",
			"fieldtype": "Column Break",
			"insert_after": "custom_process_selection",
		},
		{
			"dt": "Stock Entry",
			"fieldname": "custom_production_time",
			"label": "Production Time",
			"fieldtype": "Float",
			"insert_after": "custom_time_column",
		},
		{
			"dt": "Stock Entry",
			"fieldname": "custom_time_uom",
			"label": "Time UOM",
			"fieldtype": "Select",
			"options": "Hours\nMinutes",
			"default": "Hours",
			"insert_after": "custom_production_time",
		},
		# Sahil Image #33 — explicit Start + End time on the
		# Manufacturing Process section. When both are set the client
		# script computes the duration in minutes and stamps
		# custom_production_time + sets custom_time_uom = Minutes.
		{
			"dt": "Stock Entry",
			"fieldname": "custom_start_time",
			"label": "Start Time",
			"fieldtype": "Datetime",
			"insert_after": "custom_time_uom",
			"description": "When this batch started.",
		},
		{
			"dt": "Stock Entry",
			"fieldname": "custom_end_time",
			"label": "End Time",
			"fieldtype": "Datetime",
			"insert_after": "custom_start_time",
			"description": (
				"When this batch ended. Production Time is auto-computed "
				"from (End − Start) in minutes."
			),
		},
		# ABP2-I419 reopen item #3 (Raj 2026-06-19) — capture Downtime
		# at the Stock Entry level. Float in the same UOM as Production
		# Time (custom_time_uom). Inherits the Manufacturing Process
		# section's depends_on so it only renders on MFG-flow SE types
		# (Manufacture / Material Transfer for Manufacture / Repack).
		{
			"dt": "Stock Entry",
			"fieldname": "custom_downtime",
			"label": "Downtime",
			"fieldtype": "Float",
			"insert_after": "custom_end_time",
			"non_negative": 1,
			"default": "0",
			"description": (
				"Downtime during this batch in the same UOM as Production "
				"Time. Does not affect (End − Start) computation; recorded "
				"for production-efficiency reporting."
			),
		},
		# --- Stock Entry Detail (per row) — FR-11 / VAL-10 / L12 ---
		{
			"dt": "Stock Entry Detail",
			"fieldname": "custom_purchase_order",
			"label": "Purchase Order",
			"fieldtype": "Link",
			"options": "Purchase Order",
			"insert_after": "item_code",
			"in_list_view": 1,
			"columns": 2,
			"description": (
				"Advance PO this consumed material was procured against; "
				"basis for the Production Cost Comparison report."
			),
		},
		{
			"dt": "Stock Entry Detail",
			"fieldname": "custom_purchase_order_item",
			"label": "PO Item",
			"fieldtype": "Link",
			"options": "Purchase Order Item",
			"insert_after": "custom_purchase_order",
			"in_list_view": 1,
			"columns": 2,
			"description": "Specific PO line — used to fetch the actual procured rate.",
		},
		# Budget Category — mirrors Detox Production Plan Operation.
		# budget_category so the plan's budget tagging survives onto the
		# Stock Entry rows it generates.
		{
			"dt": "Stock Entry Detail",
			"fieldname": "custom_budget_category",
			"label": "Budget Category",
			"fieldtype": "Link",
			"options": "Project Cost Category",
			"insert_after": "project",
			"description": (
				"Budget line this consumption is booked against. Carried "
				"over from the source Production Plan row."
			),
		},
		# ABP2-I419 reopen item #7 (Raj 2026-06-19) — Additional Cost
		# section needs separate Qty + Rate columns. The native child
		# (Landed Cost Taxes and Charges) only stores Amount; the user
		# wanted to capture how that amount was derived. Auto-compute
		# amount = qty * rate via client script when both are set; the
		# Amount cell stays editable for cases where qty/rate aren't
		# known and the user only has the rolled-up cost.
		{
			"dt": "Landed Cost Taxes and Charges",
			"fieldname": "custom_qty",
			"label": "Qty",
			"fieldtype": "Float",
			"insert_after": "expense_account",
			"in_list_view": 1,
			"columns": 1,
			"non_negative": 1,
			"description": "Quantity for this additional cost line. Amount auto-computes as Qty × Rate when both are set.",
		},
		{
			"dt": "Landed Cost Taxes and Charges",
			"fieldname": "custom_rate",
			"label": "Rate",
			"fieldtype": "Currency",
			"insert_after": "custom_qty",
			"in_list_view": 1,
			"columns": 1,
			"options": "currency",
			"description": "Unit rate for this additional cost line. Amount = Qty × Rate.",
		},
	]
	created = 0
	for spec in custom_fields:
		dt = spec["dt"]
		if not frappe.db.exists("DocType", dt):
			continue
		name = f"{dt}-{spec['fieldname']}"
		spec = {**spec, "module": "Detox Project"}
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			dirty = False
			for k, v in spec.items():
				if k == "dt":
					continue
				if (cf.get(k) or "") != (v or ""):
					cf.set(k, v)
					dirty = True
			if dirty:
				cf.save(ignore_permissions=True)
				created += 1
			continue
		frappe.get_doc({"doctype": "Custom Field", **spec}).insert(ignore_permissions=True)
		created += 1

	# Property Setters — L09 source-row locking.
	# We set read_only=1 on item_code, uom, basic_rate, expense_account
	# only when the row is a SOURCE row (s_warehouse set) — the read-only
	# nuance is enforced by the Client Script (toggle_grid_row_read_only);
	# the Property Setter sets these as read-only by default to match the
	# intent. Users who need to edit a target row's basic_rate must use the
	# native ERPNext path which the client script doesn't lock.
	# For Phase 3 we keep this conservative: only the basic_rate gets a
	# Property Setter (the most cost-impactful field). Per-row dynamic
	# locking lives in the Client Script.
	property_setters = []
	for ps_name, dt, field, prop, ptype, value in property_setters:
		if not frappe.db.exists("DocType", dt):
			continue
		if frappe.db.exists("Property Setter", ps_name):
			ps = frappe.get_doc("Property Setter", ps_name)
			if ps.value != value:
				ps.value = value
				ps.save(ignore_permissions=True)
			continue
		frappe.get_doc({
			"doctype": "Property Setter",
			"name": ps_name,
			"doctype_or_field": "DocField",
			"doc_type": dt,
			"field_name": field,
			"property": prop,
			"property_type": ptype,
			"value": value,
			"module": "Detox Project",
		}).insert(ignore_permissions=True)

	for dt in ("Stock Entry", "Stock Entry Detail"):
		try:
			frappe.clear_cache(doctype=dt)
		except Exception:
			pass

	print(
		f"detox_project: setup_phase3_stock_entry_manufacture — "
		f"{created} Custom Field(s) upserted."
	)


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 4 — Subcontracting Flow A (v16 native)
# (FR-15..21, FR-32, VAL-04, VAL-15..16)
# ---------------------------------------------------------------------------
def setup_phase4_subcontracting():
	"""Custom Fields for CC + Project on Subcontracting Order / Receipt
	(v16 native doctypes lack these). Subcontract field gating on
	Detox Production Plan Operation is already wired in Phase 1 via
	mandatory_depends_on on the child DocType JSON.

	Idempotent. Skips silently when the v16 subcontracting doctypes
	aren't present (pre-v16 benches use Flow B instead).
	"""
	specs = []
	for dt in ("Subcontracting Order", "Subcontracting Receipt"):
		if not frappe.db.exists("DocType", dt):
			continue
		specs.extend([
			{
				"dt": dt,
				"fieldname": "custom_cost_center",
				"label": "Cost Center",
				"fieldtype": "Link",
				"options": "Cost Center",
				"insert_after": "project" if frappe.get_meta(dt).get_field("project") else "supplier",
				"reqd": 1,
				"description": "Header Cost Center (FR-22).",
			},
		])
		# Make project mandatory if it exists natively.
		if frappe.get_meta(dt).get_field("project"):
			ps_name = f"{dt}-project-reqd"
			if frappe.db.exists("Property Setter", ps_name):
				ps = frappe.get_doc("Property Setter", ps_name)
				if ps.value != "1":
					ps.value = "1"
					ps.save(ignore_permissions=True)
			else:
				frappe.get_doc({
					"doctype": "Property Setter",
					"name": ps_name,
					"doctype_or_field": "DocField",
					"doc_type": dt,
					"field_name": "project",
					"property": "reqd",
					"property_type": "Check",
					"value": "1",
					"module": "Detox Project",
				}).insert(ignore_permissions=True)

	created = 0
	for spec in specs:
		dt = spec["dt"]
		name = f"{dt}-{spec['fieldname']}"
		spec = {**spec, "module": "Detox Project"}
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			dirty = False
			for k, v in spec.items():
				if k == "dt":
					continue
				if (cf.get(k) or "") != (v or ""):
					cf.set(k, v); dirty = True
			if dirty:
				cf.save(ignore_permissions=True); created += 1
			continue
		frappe.get_doc({"doctype": "Custom Field", **spec}).insert(ignore_permissions=True)
		created += 1

	for dt in ("Subcontracting Order", "Subcontracting Receipt"):
		try:
			frappe.clear_cache(doctype=dt)
		except Exception:
			pass

	print(
		f"detox_project: setup_phase4_subcontracting — "
		f"{created} Custom Field(s) upserted."
	)


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 5 — Reports + Print Format + Scheduler
# (FR-26..27, FR-34..35, RPT-01..02)
# ---------------------------------------------------------------------------
def setup_phase5_print_format():
	"""Upsert the Production Day Summary print format (FR-35).
	Jinja-only — no Python. Bound to Stock Entry."""
	name = "Production Day Summary"
	if not frappe.db.exists("DocType", "Stock Entry"):
		return
	html = _production_day_summary_html()
	if frappe.db.exists("Print Format", name):
		pf = frappe.get_doc("Print Format", name)
		dirty = False
		fields = {
			"doc_type": "Stock Entry",
			"module": "Detox Project",
			"html": html,
			"standard": "Yes",
			"custom_format": 1,
			"print_format_type": "Jinja",
		}
		for k, v in fields.items():
			if pf.get(k) != v:
				pf.set(k, v); dirty = True
		if dirty:
			pf.save(ignore_permissions=True)
		return
	frappe.get_doc({
		"doctype": "Print Format",
		"name": name,
		"doc_type": "Stock Entry",
		"module": "Detox Project",
		"html": html,
		"standard": "Yes",
		"custom_format": 1,
		"print_format_type": "Jinja",
	}).insert(ignore_permissions=True)
	print(f"detox_project: setup_phase5_print_format — '{name}' upserted.")


def _production_day_summary_html() -> str:
	return """<div style="font-family:Helvetica,Arial,sans-serif;">
<h2 style="margin:0">Production Day Summary</h2>
<p style="margin:0 0 10px 0;color:#666">{{ doc.name }} &mdash; {{ doc.posting_date }} {{ doc.posting_time or '' }}</p>

<table style="width:100%;border-collapse:collapse;margin-bottom:15px">
  <tr>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>Production Plan</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.production_plan or '-' }}</td>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>Process</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.get("custom_process_selection") or '-' }}</td>
  </tr>
  <tr>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>Cost Center</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.cost_center or '-' }}</td>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>Project</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.project or '-' }}</td>
  </tr>
  <tr>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>Production Time</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.get("custom_production_time") or '-' }} {{ doc.get("custom_time_uom") or '' }}</td>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>From Warehouse</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.from_warehouse or '-' }}</td>
  </tr>
  <tr>
    <td style="padding:4px 8px;border:1px solid #ddd"><b>Downtime</b></td><td style="padding:4px 8px;border:1px solid #ddd">{{ doc.get("custom_downtime") or '-' }} {{ doc.get("custom_time_uom") or '' }}</td>
    <td style="padding:4px 8px;border:1px solid #ddd"></td><td style="padding:4px 8px;border:1px solid #ddd"></td>
  </tr>
</table>

<h3 style="margin:10px 0">Materials Consumed</h3>
<table style="width:100%;border-collapse:collapse">
  <thead style="background:#f5f5f5">
    <tr>
      <th style="padding:4px 8px;border:1px solid #ddd;text-align:left">Item</th>
      <th style="padding:4px 8px;border:1px solid #ddd;text-align:right">Qty</th>
      <th style="padding:4px 8px;border:1px solid #ddd">UOM</th>
      <th style="padding:4px 8px;border:1px solid #ddd;text-align:right">Rate</th>
      <th style="padding:4px 8px;border:1px solid #ddd;text-align:right">Amount</th>
      <th style="padding:4px 8px;border:1px solid #ddd">PO</th>
    </tr>
  </thead>
  <tbody>
  {% for r in doc.items %}
    {% if r.s_warehouse %}
    <tr>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.item_code }} &mdash; {{ r.item_name }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd;text-align:right">{{ "{:.2f}".format(r.qty or 0) }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.uom }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd;text-align:right">{{ "{:.2f}".format(r.basic_rate or 0) }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd;text-align:right">{{ "{:.2f}".format(r.amount or 0) }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.get("custom_purchase_order") or '-' }}</td>
    </tr>
    {% endif %}
  {% endfor %}
  </tbody>
</table>

<h3 style="margin:10px 0">Finished Goods Produced</h3>
<table style="width:100%;border-collapse:collapse">
  <thead style="background:#f5f5f5">
    <tr>
      <th style="padding:4px 8px;border:1px solid #ddd;text-align:left">Item</th>
      <th style="padding:4px 8px;border:1px solid #ddd;text-align:right">Qty</th>
      <th style="padding:4px 8px;border:1px solid #ddd">UOM</th>
      <th style="padding:4px 8px;border:1px solid #ddd">Warehouse</th>
      <th style="padding:4px 8px;border:1px solid #ddd">Serial / Batch</th>
    </tr>
  </thead>
  <tbody>
  {% for r in doc.items %}
    {% if r.t_warehouse and not r.s_warehouse %}
    <tr>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.item_code }} &mdash; {{ r.item_name }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd;text-align:right">{{ "{:.2f}".format(r.qty or 0) }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.uom }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.t_warehouse }}</td>
      <td style="padding:4px 8px;border:1px solid #ddd">{{ r.serial_no or r.batch_no or '-' }}</td>
    </tr>
    {% endif %}
  {% endfor %}
  </tbody>
</table>

<table style="width:100%;margin-top:30px">
  <tr>
    <td style="width:33%;text-align:center;border-top:1px solid #999;padding-top:5px">Operator</td>
    <td style="width:33%;text-align:center;border-top:1px solid #999;padding-top:5px">QC</td>
    <td style="width:33%;text-align:center;border-top:1px solid #999;padding-top:5px">Supervisor</td>
  </tr>
</table>
</div>"""


# ---------------------------------------------------------------------------
# Overdue Production Plan alert — scheduler (FR-34, L18)
# ---------------------------------------------------------------------------
def overdue_production_plan_alert():
	"""Daily scheduled job: find submitted Production Plans whose
	custom_fg_items.planned_date has passed with no linked Manufacture
	Stock Entry, and notify the Production Manager role."""
	import datetime
	today_date = frappe.utils.today()

	# Plans with at least one FG row whose planned_date < today and no
	# Manufacture SE submitted against the plan in the last day. In v16
	# Stock Entry links Production Plan via its Work Order.
	rows = frappe.db.sql(
		"""
		SELECT pp.name AS plan_name, fg.item_code, fg.qty_to_manufacture,
		       fg.planned_date,
		       DATEDIFF(%(today)s, fg.planned_date) AS days_overdue
		FROM `tabProduction Plan` pp
		INNER JOIN `tabDetox Production Plan FG` fg ON fg.parent = pp.name
		          AND fg.parenttype = 'Production Plan'
		WHERE pp.docstatus = 1
		  AND pp.custom_no_bom = 1
		  AND fg.planned_date < %(today)s
		  AND COALESCE(fg.custom_total_produced, 0) < fg.qty_to_manufacture
		  AND NOT EXISTS (
		      SELECT 1 FROM `tabStock Entry` se
		      INNER JOIN `tabWork Order` wo ON wo.name = se.work_order
		      WHERE wo.production_plan = pp.name
		        AND se.docstatus = 1
		        AND se.stock_entry_type = 'Manufacture'
		        AND se.modified >= DATE_SUB(%(today)s, INTERVAL 1 DAY)
		  )
		ORDER BY pp.name, fg.idx
		""",
		{"today": today_date}, as_dict=True,
	)
	if not rows:
		return

	# Email + system notification to anyone with the Manufacturing Manager role.
	users = [u.parent for u in frappe.get_all(
		"Has Role", filters={"role": "Manufacturing Manager"},
		fields=["parent"]) if u.parent != "Administrator"]

	by_plan: dict[str, list] = {}
	for r in rows:
		by_plan.setdefault(r.plan_name, []).append(r)

	html_rows = []
	for plan, fgs in by_plan.items():
		for r in fgs:
			pending = float(r.qty_to_manufacture) - 0
			html_rows.append(
				f"<tr><td>{plan}</td><td>{r.item_code}</td>"
				f"<td>{r.qty_to_manufacture}</td>"
				f"<td>{r.planned_date}</td>"
				f"<td>{r.days_overdue}</td></tr>"
			)
	body = (
		"<h3>Overdue Production Plans</h3>"
		"<table border='1' cellpadding='4' style='border-collapse:collapse'>"
		"<tr><th>Plan</th><th>Item</th><th>Qty</th><th>Planned Date</th><th>Days Overdue</th></tr>"
		+ "".join(html_rows) + "</table>"
	)
	if users:
		try:
			frappe.sendmail(
				recipients=users,
				subject=f"[Detox] {len(by_plan)} Production Plan(s) overdue",
				message=body,
			)
		except Exception:
			frappe.log_error(
				frappe.get_traceback(),
				"detox_project: overdue_production_plan_alert email failed",
			)
	# Always log a system notification for desk users.
	for u in users:
		frappe.get_doc({
			"doctype": "Notification Log",
			"subject": f"{len(by_plan)} Production Plan(s) overdue",
			"email_content": body,
			"for_user": u,
			"type": "Alert",
		}).insert(ignore_permissions=True)


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 6 — Cylinder Deposit Ledger (optional, FR-33, L21, RPT-09)
# ---------------------------------------------------------------------------
def setup_phase6_cylinder_deposit():
	"""Adds Item-master flags that opt an Item into the cylinder
	deposit flow:
	  - Item.custom_is_cylinder (Check) — mark this Item as a deposit-
	    bearing cylinder.
	  - Item.custom_deposit_amount (Currency) — refundable deposit
	    captured on DN/SI submit.

	Cylinder Deposit Ledger DocType ships as source files under
	detox_project/doctype/cylinder_deposit_ledger/ and reloads on
	migrate.
	"""
	if not frappe.db.exists("DocType", "Item"):
		return
	specs = [
		{
			"dt": "Item",
			"fieldname": "custom_cylinder_section",
			"label": "Cylinder Deposit",
			"fieldtype": "Section Break",
			"insert_after": "stock_uom",
			"collapsible": 1,
		},
		{
			"dt": "Item",
			"fieldname": "custom_is_cylinder",
			"label": "Is Cylinder",
			"fieldtype": "Check",
			"insert_after": "custom_cylinder_section",
			"default": "0",
			"description": (
				"Marks this Item as a refundable-deposit cylinder. On "
				"DN/SI submit a Cylinder Deposit Ledger entry is created "
				"per serial."
			),
		},
		{
			"dt": "Item",
			"fieldname": "custom_deposit_amount",
			"label": "Deposit Amount",
			"fieldtype": "Currency",
			"insert_after": "custom_is_cylinder",
			"depends_on": "eval:doc.custom_is_cylinder",
			"description": (
				"Refundable deposit per serial. Used by the "
				"auto_create_deposit_entries hook."
			),
		},
	]
	created = 0
	for spec in specs:
		dt = spec["dt"]
		name = f"{dt}-{spec['fieldname']}"
		spec = {**spec, "module": "Detox Project"}
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			dirty = False
			for k, v in spec.items():
				if k == "dt":
					continue
				if (cf.get(k) or "") != (v or ""):
					cf.set(k, v); dirty = True
			if dirty:
				cf.save(ignore_permissions=True); created += 1
			continue
		frappe.get_doc({"doctype": "Custom Field", **spec}).insert(ignore_permissions=True)
		created += 1

	frappe.clear_cache(doctype="Item")
	print(
		f"detox_project: setup_phase6_cylinder_deposit — "
		f"{created} Custom Field(s) upserted on Item."
	)


# ---------------------------------------------------------------------------
# ABP2-I419 Phase 7 — Process (Operation + Workstation) header table
# and per-Operation Raw Material grouping (Sahil 2026-06-17)
# ---------------------------------------------------------------------------
def setup_phase7_process_table():
	"""Adds:
	  - Custom Field Production Plan.custom_processes (Table → Detox
	    Production Plan Process) inserted BEFORE the materials section.
	  - Custom Field Production Plan.custom_operations_view (HTML) AFTER
	    the materials table — renders the materials grouped per Operation
	    (the visual 'separate tables per operation' layout from Sahil's
	    screenshot).

	Source-file child DocType `Detox Production Plan Process` ships in
	doctype/detox_production_plan_process/. Idempotent.
	"""
	if not frappe.db.exists("DocType", "Production Plan"):
		return
	if not frappe.db.exists("DocType", "Detox Production Plan Process"):
		# Source file not yet reloaded — bail; bench migrate will pick it up.
		return

	specs = [
		{
			"dt": "Production Plan",
			"fieldname": "custom_processes_section",
			"label": "Process (Operation + Workstation)",
			"fieldtype": "Section Break",
			"insert_after": "custom_fg_items",
			"depends_on": "eval:doc.custom_no_bom",
		},
		{
			"dt": "Production Plan",
			"fieldname": "custom_processes",
			"label": "Processes",
			"fieldtype": "Table",
			"options": "Detox Production Plan Process",
			"insert_after": "custom_processes_section",
			"depends_on": "eval:doc.custom_no_bom",
			"description": (
				"Process / Operation header — Operation + Workstation. "
				"The Operations & Materials table below groups rows under "
				"each Operation defined here (Sahil 2026-06-17)."
			),
		},
		{
			"dt": "Production Plan",
			"fieldname": "custom_operations_view",
			"label": "Operations Breakdown",
			"fieldtype": "HTML",
			"insert_after": "custom_operations",
			"depends_on": "eval:doc.custom_no_bom",
			# Empty by design. Frappe runs the HTML field's `options`
			# through its microtemplate engine on every form refresh; a
			# non-empty options string with apostrophes / ampersands /
			# special chars produces 'Error in Template' parse errors
			# (Sahil Image #11 — microtemplate.js:90:12). The client
			# script renders everything into this field's $wrapper.
			"options": "",
		},
	]
	created = 0
	for spec in specs:
		name = f"Production Plan-{spec['fieldname']}"
		spec = {**spec, "module": "Detox Project"}
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			dirty = False
			for k, v in spec.items():
				if k == "dt":
					continue
				if (cf.get(k) or "") != (v or ""):
					cf.set(k, v); dirty = True
			if dirty:
				cf.save(ignore_permissions=True); created += 1
			continue
		frappe.get_doc({"doctype": "Custom Field", **spec}).insert(ignore_permissions=True)
		created += 1

	frappe.clear_cache(doctype="Production Plan")
	print(
		f"detox_project: setup_phase7_process_table — "
		f"{created} Custom Field(s) upserted."
	)


# ---------------------------------------------------------------------------
# ABP2 SE Cost Center refactor (Sahil 2026-06-26) — reverse the previous
# legacy-script patcher: ERPNext 16.25+ has a real `cost_center` field
# on Stock Entry header, so legacy Client Scripts that reference it work
# correctly out of the box. This function now (a) reverts any prior
# `custom_cost_center` substitution back to `cost_center` and (b) is
# kept for idempotent self-healing on benches that already ran the
# previous (now-incorrect) version of this patcher.
# ---------------------------------------------------------------------------
def heal_legacy_se_cost_center_scripts():
	"""Patch DB-resident Client Scripts that the OLD heal previously
	rewrote `cost_center` → `custom_cost_center` on. Now that the
	standard `cost_center` field is back on Stock Entry (ERPNext 16.25+),
	revert the substitution so legacy scripts that expected
	`cost_center` work again.

	ERPNext-version-aware: if the standard `cost_center` field doesn't
	exist on this bench (e.g. local on 16.6), DO NOT revert — leaving
	the scripts referencing `custom_cost_center` is harmless (the
	field also doesn't exist, but `frm.set_value("custom_cost_center", …)`
	is a silent no-op vs `set_value("cost_center", …)` which throws
	"Field cost_center not found" on legacy benches).

	Idempotent — re-runs are no-ops once the patterns are gone.
	"""
	import re

	if not frappe.db.exists("DocType", "Client Script"):
		return

	se_meta = frappe.get_meta("Stock Entry", cached=False)
	if not se_meta.has_field("cost_center"):
		# Standard field absent (e.g. local on ERPNext 16.6). Don't
		# revert — would create the "Field cost_center not found" form
		# error the user reported 2026-06-26.
		return

	# Reverse patterns — turn the OLD heal's substitutions back to
	# `cost_center`. We DO NOT touch arbitrary `custom_cost_center`
	# references that legitimately exist for other doctypes; we only
	# target the specific patterns this app previously installed.
	reverse_patterns = [
		(re.compile(r"set_value\(\s*(['\"])custom_cost_center\1"),
		 "set_value(\"cost_center\""),
		(re.compile(r"set_query\(\s*(['\"])custom_cost_center\1"),
		 "set_query(\"cost_center\""),
		(re.compile(r"frm\.doc\.custom_cost_center\b"),
		 "frm.doc.cost_center"),
	]

	targets = frappe.get_all(
		"Client Script",
		filters={"dt": "Stock Entry", "enabled": 1},
		fields=["name", "script"],
	)
	patched = 0
	for cs in targets:
		original = cs.script or ""
		new = original
		for pat, repl in reverse_patterns:
			new = pat.sub(repl, new)
		if new == original:
			continue
		frappe.db.set_value(
			"Client Script", cs.name, "script", new, update_modified=False,
		)
		patched += 1
	if patched:
		frappe.clear_cache(doctype="Stock Entry")
	print(
		f"detox_project: heal_legacy_se_cost_center_scripts — "
		f"reverted {patched} script(s) back to cost_center."
	)


def disable_legacy_wbs_naming_scripts():
	"""ABP2-I515 — WBS / Sub-WBS naming is now handled by app code
	(`WBSElement.autoname/after_insert`, `SubWBSElement.autoname/after_insert`;
	PR #4 server_script_to_app). The legacy UI Server Script `Sub WBS Naming
	Series` renames on After Insert WITHOUT the idempotent
	`name.startswith(base)` guard the app code has — so if it is still enabled
	on a site (e.g. DGEPL, which never retired it), it fires *after* the
	app-code rename and increments the number a second time, producing wrong /
	duplicate Sub-WBS names.

	Disable that legacy Server Script (and its paired Client Script) wherever
	they exist, so app code is the single naming authority. Idempotent —
	re-runs are no-ops once they are disabled.
	"""
	name = "Sub WBS Naming Series"
	changed = []
	if frappe.db.exists("Server Script", name):
		if not frappe.db.get_value("Server Script", name, "disabled"):
			frappe.db.set_value("Server Script", name, "disabled", 1, update_modified=False)
			changed.append("server")
	# The paired Client Script (a post-rename redirect) is superseded by
	# `sub wbs naming series v2`; the fixture ships it disabled, but disable it
	# here too so a site that only migrates code (not fixtures) is consistent.
	if frappe.db.exists("Client Script", name):
		if frappe.db.get_value("Client Script", name, "enabled"):
			frappe.db.set_value("Client Script", name, "enabled", 0, update_modified=False)
			changed.append("client")
	if changed:
		frappe.db.commit()
		print(f"detox_project: disable_legacy_wbs_naming_scripts — disabled {', '.join(changed)}.")


# ─── ABP2 SE Cost Center duplicate diagnosis (Sahil 2026-06-26) ────────
#
# Prod SEPPL Stock Entry form shows TWO "Cost Center" fields side-by-side
# on the Accounting Dimensions tab — the local bench shows only one
# (the detox_project `custom_cost_center` Custom Field). The user
# confirmed via the Custom Field list that NO other `cost_center` CF
# exists on Stock Entry. So the duplicate comes from elsewhere — the
# standard ERPNext schema, an Accounting Dimension targeting Stock Entry,
# a Property Setter that adds a field via field_order injection, or
# another installed app's setup.
#
# Run this on the prod tenant to gather the evidence:
#
#   bench --site seppl.erpera.io execute \
#       detox_project.setup.diagnose_stock_entry_cost_center
#
# Then paste the JSON back so we can decide whether to hide the standard
# field via a Property Setter, drop our Custom Field, or do something
# else.

@frappe.whitelist()
def diagnose_stock_entry_cost_center():
	"""Dump every place 'cost_center' / 'Cost Center' can come from on
	the Stock Entry header. Read-only — never mutates anything."""
	import json as _json

	report: dict = {"site": frappe.local.site}

	# 1. All Custom Fields on Stock Entry that mention cost_center in
	#    fieldname OR label.
	cfs = frappe.get_all(
		"Custom Field",
		filters={"dt": "Stock Entry"},
		fields=["name", "fieldname", "label", "fieldtype",
		        "insert_after", "module", "reqd", "hidden",
		        "depends_on", "mandatory_depends_on"],
	)
	report["custom_fields_with_cost_center"] = [
		c for c in cfs
		if ("cost_center" in (c.get("fieldname") or "").lower()
		    or "cost center" in (c.get("label") or "").lower())
	]

	# 2. Stock Entry meta — every header field whose fieldname or label
	#    mentions cost_center. Tells us if the field is STANDARD (parent
	#    = 'Stock Entry' DocField, not a Custom Field) or a Customize
	#    Form injection.
	meta = frappe.get_meta("Stock Entry", cached=False)
	report["meta_fields_with_cost_center"] = [
		{
			"fieldname": df.fieldname, "label": df.label,
			"fieldtype": df.fieldtype, "idx": df.idx,
			"reqd": df.reqd, "hidden": df.hidden,
			"options": df.options, "owner": df.owner,
			"parent": df.parent,
		}
		for df in meta.fields
		if ("cost_center" in (df.fieldname or "").lower()
		    or "cost center" in (df.label or "").lower())
	]

	# 3. Property Setters touching cost_center on Stock Entry.
	report["property_setters_on_cost_center"] = frappe.get_all(
		"Property Setter",
		filters={
			"doc_type": "Stock Entry",
			"field_name": ("like", "%cost_center%"),
		},
		fields=["name", "field_name", "property", "value", "module"],
	)

	# 4. The field_order Property Setter (the layout list). Shows every
	#    fieldname listed in the form's order — including any injected
	#    ones not in the meta DocField list.
	fo_ps = frappe.db.get_value(
		"Property Setter",
		{"doc_type": "Stock Entry", "property": "field_order"},
		"value",
	)
	if fo_ps:
		try:
			order = _json.loads(fo_ps)
			report["field_order_cost_center_entries"] = [
				fn for fn in order if "cost_center" in (fn or "").lower()
			]
		except Exception:
			report["field_order_raw_first_500"] = (fo_ps or "")[:500]

	# 5. Any Accounting Dimension that has Stock Entry as a target. ERPNext's
	#    Accounting Dimensions feature adds a Custom Field on every doctype
	#    in its `document_type` table — if 'Stock Entry' is there, the
	#    auto-created field is the second one Sahil sees.
	if frappe.db.exists("DocType", "Accounting Dimension"):
		# AD is parent, AD Detail is child carrying document_type targets.
		ads = frappe.db.sql(
			"""SELECT ad.name, ad.label, ad.fieldname, ad.disabled
			   FROM `tabAccounting Dimension` ad
			   WHERE ad.label LIKE '%Cost Center%'
			      OR ad.fieldname = 'cost_center'""",
			as_dict=True,
		)
		report["accounting_dimensions_named_cost_center"] = ads
		# Also walk Accounting Dimension Detail for any AD targeting
		# Stock Entry.
		try:
			adds = frappe.db.sql(
				"""SELECT add_.parent, add_.document_type
				   FROM `tabAccounting Dimension Detail` add_
				   WHERE add_.document_type = 'Stock Entry'""",
				as_dict=True,
			)
			report["accounting_dimension_targets_stock_entry"] = adds
		except Exception:
			pass

	# 6. Apps that have detox_waste_management's
	#    enforce_project_cost_center_mandatory PS pattern. Per ABP2-I466
	#    notes this is what makes detox_waste_management force reqd=1 on
	#    Stock Entry Detail.cost_center — should NOT affect the header.
	report["installed_apps"] = frappe.get_installed_apps()

	return report


# ─── ABP2 SE Cost Center duplicate heal (Sahil 2026-06-26) ─────────────
#
# Prod SEPPL Stock Entry shows TWO Cost Center fields. Diagnosis
# (diagnose_stock_entry_cost_center above) revealed the
# `Stock Entry-main-field_order` Property Setter lists `cost_center`
# right after `project` — but our actual field is `custom_cost_center`.
# On prod some upstream app provides a `cost_center` header field and
# it renders in that slot AS WELL AS our `custom_cost_center` (which
# falls back to its `insert_after = "project"` declaration). Result:
# two side-by-side Cost Center fields.
#
# Fix: in the field_order PS, REPLACE 'cost_center' with
# 'custom_cost_center' so the layout reserves the slot for our field
# and the upstream `cost_center` becomes orphaned (gets pushed to the
# bottom or doesn't render at all). Idempotent — re-running with
# already-fixed field_order is a no-op.
#
# Wired into after_migrate via heal_stock_entry_cost_center_field_order
# below.

def heal_stock_entry_cost_center_field_order():
	"""SE refactor (Sahil 2026-06-26) — REVERSE direction with
	ERPNext-version-aware insert.

	Previously this function inserted `custom_cost_center` into the
	field_order PS in place of the orphan `cost_center`. Now that
	ERPNext 16.25+ ships the standard `cost_center` field on Stock
	Entry, the right slot is `cost_center` and `custom_cost_center`
	is what we need to DROP from the field_order.

	Defensive on local benches running ERPNext < 16.25 (where the
	standard field doesn't exist yet): if `cost_center` isn't a real
	field in the meta, DON'T insert it into the field_order — Frappe
	throws "Field cost_center not found" on form load when the PS
	references a non-existent fieldname. Just drop `custom_cost_center`
	and leave the slot empty in that case.

	Idempotent: re-running on an already-clean field_order is a no-op.
	"""
	import json as _json
	fo_ps_name = frappe.db.get_value(
		"Property Setter",
		{"doc_type": "Stock Entry", "property": "field_order"},
		"name",
	)
	if not fo_ps_name:
		return
	fo_doc = frappe.get_doc("Property Setter", fo_ps_name)
	try:
		order = _json.loads(fo_doc.value or "[]")
	except Exception:
		return
	if not isinstance(order, list):
		return

	# Check the live meta to know whether the standard `cost_center`
	# field actually exists on this bench's Stock Entry. We have to
	# bypass the cache because we may have just rewritten the meta in
	# an earlier setup step.
	se_meta = frappe.get_meta("Stock Entry", cached=False)
	standard_field_exists = se_meta.has_field("cost_center")

	had_custom = "custom_cost_center" in order
	had_standard_in_order = "cost_center" in order

	# Decide what target should be in the slot.
	target = "cost_center" if standard_field_exists else None

	# Already-clean check.
	if not had_custom:
		# custom gone — but the standard may have been put back at a
		# different idx and we don't need to do anything.
		# Also drop any orphan `cost_center` if the standard field
		# doesn't actually exist.
		if had_standard_in_order and not standard_field_exists:
			cleaned = [fn for fn in order if fn != "cost_center"]
		else:
			return
	else:
		# Drop every occurrence of the custom field.
		cleaned = [fn for fn in order if fn != "custom_cost_center"]

	# If standard field exists and isn't in the order, insert it where
	# `custom_cost_center` used to be (or after `project` as fallback).
	if target and target not in cleaned:
		try:
			c_idx = order.index("custom_cost_center") if had_custom else None
		except ValueError:
			c_idx = None
		if c_idx is None:
			try:
				p_idx = cleaned.index("project")
				cleaned.insert(p_idx + 1, target)
			except ValueError:
				cleaned.append(target)
		else:
			before = order[:c_idx]
			cleaned_anchor = sum(1 for fn in before if fn != "custom_cost_center")
			cleaned.insert(cleaned_anchor, target)

	# If the standard field does NOT exist on this bench AND was already
	# in the order (from a prior heal run on a different version), drop
	# it — otherwise Frappe throws "Field cost_center not found" on form
	# render.
	if not standard_field_exists:
		cleaned = [fn for fn in cleaned if fn != "cost_center"]

	if cleaned != order:
		fo_doc.value = _json.dumps(cleaned)
		fo_doc.save(ignore_permissions=True)
		frappe.clear_cache(doctype="Stock Entry")
		print(
			f"detox_project: heal_stock_entry_cost_center_field_order "
			f"— rewrote field_order (custom_cost_center dropped: {had_custom}, "
			f"cost_center {'inserted' if target and target in cleaned else 'dropped (no meta field)'})."
		)


# ABP2 SE Cost Center refactor (Sahil 2026-06-26) — delete the
# `custom_cost_center` Custom Field on Stock Entry (we no longer ship
# it; the standard cost_center field from ERPNext 16.25+ is canonical).
# Idempotent. Safe on benches that never had the field.
def drop_se_custom_cost_center_field():
	"""Remove the Stock Entry-custom_cost_center Custom Field. The
	standard `cost_center` field on Stock Entry is now canonical."""
	cf_name = "Stock Entry-custom_cost_center"
	if not frappe.db.exists("Custom Field", cf_name):
		return
	frappe.delete_doc(
		"Custom Field", cf_name,
		force=True, ignore_permissions=True, delete_permanently=True,
	)
	frappe.clear_cache(doctype="Stock Entry")
	print(
		"detox_project: drop_se_custom_cost_center_field — deleted "
		"Stock Entry-custom_cost_center Custom Field."
	)
