"""Email role holders when Revenue Streams or Expense Heads rows of a Financial Model change.

Revenue Streams (revenue_items) -> role "Sales WBS Element Manager"
Expense Heads (expense_items)   -> role "Expense WBS Manager"
"""

import frappe
from frappe.utils import cint, cstr, flt, fmt_money, get_url

REVENUE_FIELDS = [
	("revenue_head", "Revenue Head"),
	("category", "Category"),
	("custom_total_quantity", "Total Quantity"),
	("custom_rate", "Rate"),
	("annual_base_amount", "Annual Base Amount"),
	("escalation_percent", "Annual Escalation %"),
	("gl_account", "GL Account"),
	("start_year", "Start From Year"),
	("end_year", "End At Year"),
	("remarks", "Remarks"),
]

EXPENSE_FIELDS = [
	("expense_head", "Expense Head"),
	("custom_category", "Category"),
	("custom_section", "Section"),
	("section", "Section (Additional)"),
	("cost_type", "Cost Type"),
	("cost_classification", "P&L Classification"),
	("annual_base_amount", "Annual Base Amount"),
	("escalation_percent", "Annual Escalation %"),
	("gl_account", "GL Account"),
	("wbs_category", "WBS Category"),
	("sub_wbs", "Sub-WBS"),
	("start_year", "Start From Year"),
	("end_year", "End At Year"),
	("is_extra_expense", "Is Extra Expense"),
	("remarks", "Remarks"),
]

NUMERIC = ("custom_total_quantity", "custom_rate", "annual_base_amount", "escalation_percent",
	"start_year", "end_year", "is_extra_expense")
MONEY = ("annual_base_amount", "custom_rate")

TABLES = [
	("revenue_items", REVENUE_FIELDS, "Sales WBS Element Manager", "Revenue Streams"),
	("expense_items", EXPENSE_FIELDS, "Expense WBS Manager", "Expense Heads"),
]


def on_update(doc, method=None):
	# A failed email must never block the save.
	try:
		send_change_notifications(doc)
	except Exception:
		frappe.log_error(f"Financial Model change notification failed: {doc.name}")


def send_change_notifications(doc):
	before = doc.get_doc_before_save()
	for table, fields, role, section in TABLES:
		old_rows = (before.get(table) if before else []) or []
		changes = get_changes(old_rows, doc.get(table) or [], fields)
		if not changes:
			continue
		recipients = get_recipients(role)
		if not recipients:
			continue
		project = cstr(doc.get("custom_project_name") or doc.get("project"))
		frappe.sendmail(
			recipients=recipients,
			subject=f"{section} updated - {doc.name} ({project})",
			message=build_message(doc, section, project, changes),
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)


def show(value, fieldname):
	if fieldname in MONEY:
		return fmt_money(flt(value), 2)
	if fieldname in NUMERIC:
		number = flt(value)
		return cstr(cint(number)) if number == cint(number) else cstr(number)
	return cstr(value)


def get_changes(old_rows, new_rows, fields):
	"""Rows of [row no, head, field or action, old value, new value]."""
	head_field = fields[0][0]
	old_by_name = {row.name: row for row in old_rows}
	changes = []

	for row in new_rows:
		head = cstr(row.get(head_field))
		old = old_by_name.pop(row.name, None)
		if not old:
			changes.append([row.idx, head, "Row added", "", "Amount: " + show(row.annual_base_amount, "annual_base_amount")])
			continue
		for fieldname, label in fields:
			a, b = old.get(fieldname), row.get(fieldname)
			if fieldname in NUMERIC:
				changed = abs(flt(a) - flt(b)) > 0.000001
			else:
				changed = cstr(a).strip() != cstr(b).strip()
			if changed:
				changes.append([row.idx, head, label, show(a, fieldname), show(b, fieldname)])

	for old in old_by_name.values():
		changes.append([old.idx, cstr(old.get(head_field)), "Row removed", "", ""])
	return changes


def get_recipients(role):
	users = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent")
	if not users:
		return []
	return frappe.get_all(
		"User",
		filters=[["name", "in", users], ["enabled", "=", 1], ["name", "not in", ["Administrator", "Guest"]]],
		pluck="name",
	)


def build_message(doc, section, project, changes):
	editor = frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user
	link = f"{get_url()}/app/financial-model/{doc.name}"
	rows = "".join(
		"<tr>" + "".join(f"<td>{frappe.utils.escape_html(cstr(value))}</td>" for value in change) + "</tr>"
		for change in changes
	)
	return (
		"<p>Dear Team,</p>"
		f"<p>The <b>{section}</b> table of Project Budget <b>{doc.name}</b> ({project}) has been updated by {editor}.</p>"
		"<table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;font-size:13px'>"
		"<tr style='background:#f3f3f3'><th>Row</th><th>Head</th><th>Field / Action</th><th>Old Value</th><th>New Value</th></tr>"
		f"{rows}</table>"
		f"<p><a href='{link}'>Open Project Budget {doc.name}</a></p>"
		"<p>This is a system-generated notification from ERPNext.</p>"
	)
