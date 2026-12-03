"""Disable the Project Budget site scripts that are now app code, and add the
roles the Financial Model change emails go to. Records are kept so they can be
re-enabled if needed.

PI / PO WBS Allocations follow the items -> overrides/purchase_wbs.py + public/js/wbs_allocation_sync.js
PI extra rows without WBS                -> overrides/purchase_wbs.py (is_extra_charge_row)
Financial Model change emails            -> overrides/financial_model_notification.py
Budget total: not replaced. v16 Budget has no accounts table, so the script
  reset Total Budget Amount (set by Project Budget Plan) to 0 on every open.

Also called from setup.after_migrate: detox_customization ships "Total Budget
Amount in Budget Module V2" as an enabled fixture, re-imported on every migrate.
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
	changed = False
	for name in CLIENT_SCRIPTS:
		if frappe.db.get_value("Client Script", name, "enabled"):
			frappe.db.set_value("Client Script", name, "enabled", 0)
			changed = True

	for name in SERVER_SCRIPTS:
		if frappe.db.exists("Server Script", name) and not frappe.db.get_value("Server Script", name, "disabled"):
			frappe.db.set_value("Server Script", name, "disabled", 1)
			changed = True

	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)

	if changed:
		frappe.clear_cache()
