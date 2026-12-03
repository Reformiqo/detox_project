import frappe
from frappe import _
from frappe.utils import flt, fmt_money


def validate(doc, method=None):
	"""Total Budget Amount = the budget amount; warn when it exceeds the Project Revenue."""
	doc.custom_total_budget_amount = flt(doc.budget_amount)

	revenue = flt(doc.get("custom_project_revenue"))
	if revenue and doc.custom_total_budget_amount > revenue:
		currency = frappe.get_cached_value("Company", doc.company, "default_currency")
		frappe.msgprint(
			_("Total Budget Amount exceeds Project Revenue by {0}.").format(
				fmt_money(doc.custom_total_budget_amount - revenue, currency=currency)
			),
			title=_("Budget exceeds Revenue"),
			indicator="orange",
		)
