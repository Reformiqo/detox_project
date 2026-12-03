"""Disable the Project Budget site scripts that are now app code, and add the
roles the Financial Model change emails go to. Records are kept so they can be
re-enabled if needed.

PI / PO WBS Allocations follow the items -> overrides/purchase_wbs.py + public/js/wbs_allocation_sync.js
PI extra rows without WBS                -> overrides/purchase_wbs.py (is_extra_charge_row)
Financial Model change emails            -> overrides/financial_model_notification.py
Budget total (v16 Budget has no accounts table, so the old script always showed 0) -> overrides/budget.py
"""

import frappe

CLIENT_SCRIPTS = (
	"Purchase Invoice - WBS Allocation Live Fill",
	"Purchase Order - WBS Allocation Sync from Items",
	"Total Budget Amount in Budget Module V2",
)

SERVER_SCRIPTS = (
	"Purchase Invoice - Keep Extra Rows Without WBS",
	"Financial Model - Revenue & Expense Change Notification",
)

ROLES = ("Sales WBS Element Manager", "Expense WBS Manager")


def execute():
	for name in CLIENT_SCRIPTS:
		if frappe.db.exists("Client Script", name):
			frappe.db.set_value("Client Script", name, "enabled", 0)

	for name in SERVER_SCRIPTS:
		if frappe.db.exists("Server Script", name):
			frappe.db.set_value("Server Script", name, "disabled", 1)

	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)

	frappe.clear_cache()
