"""Revenue WBS Allocation on Blanket Order / Sales Order / Delivery Note / Sales Invoice.

Ported from the SEPPL Server Scripts "<Doctype> - Revenue WBS Allocation Validate",
"Revenue WBS Rollup", "Sales Order - Revenue WBS Resync (Update Items)",
"WBS Element / Sub WBS Element - Revenue Achievement".

Blanket Order / Sales Order / Sales Invoice follow the purchase rules
(overrides/purchase_wbs.py): item rows hold the WBS and the table must match them.
A blank item WBS is copied from its source row, or else from the source
document's table when that has a single WBS row. A document with no item WBS
raised from an older document with several WBS rows keeps the old table-only
flow. Delivery Note items stay blank: their WBS is a stock dimension.
"""

import frappe
from frappe.utils import flt, fmt_money

from detox_project.detox_project.overrides import purchase_wbs
from detox_project.detox_project.overrides.purchase_wbs import (
	copy_wbs_from_source_rows,
	get_item_wbs_totals,
	rebuild_wbs_allocations,
	validate_item_wbs,
	validate_wbs_allocations,
)

TABLE = "custom_wbs_allocations"
ITEM_WBS_DOCTYPES = ("Blanket Order", "Sales Order", "Sales Invoice")
# Sales Order "Order Type" (custom_order__type_) values on which WBS is not mandatory.
WBS_OPTIONAL_SO_TYPES = ("Proformo Order", "WDP Order")


def _base_amount(doc):
	if doc.doctype == "Blanket Order":
		return flt(doc.get("custom_net_total"))
	return flt(doc.get("net_total"))


def _projects(doc):
	"""Projects a Revenue WBS row on this document may belong to.

	Header Project when set; otherwise the first item's project — one
	project per document, unchanged for every doctype except below.

	Exception — Group Project Sales Invoice (Seppl app, ABP2-I406): the
	header Project is blank by rule and each line carries its own Sub
	Project, so the WBS table holds one WBS per Sub Project. Taking only
	the first line's project rejected the next Sub Project's WBS:
	"WBS Element WBS-006.8 belongs to project PROJ-0006, but this document
	is for project PROJ-0028". On such an invoice a WBS row may belong to
	any project used on its lines. The per-line WBS vs line Project check
	in purchase_wbs.validate_item_wbs still applies to every line.
	"""
	if doc.get("project"):
		return [doc.project]

	line_projects = []
	for it in doc.get("items") or []:
		p = it.get("project")
		if p and p not in line_projects:
			line_projects.append(p)

	if doc.doctype == "Sales Invoice" and doc.get("custom_group_project"):
		return line_projects
	return line_projects[:1]


def _source_of(doc, item):
	"""The document an item was created from, as (doctype, name)."""
	if doc.doctype in ("Sales Invoice", "Delivery Note") and doc.get("is_return") and doc.get("return_against"):
		return doc.doctype, doc.return_against
	if doc.doctype == "Sales Order" and item.get("blanket_order"):
		return "Blanket Order", item.blanket_order
	if doc.doctype == "Sales Invoice":
		if item.get("delivery_note"):
			return "Delivery Note", item.delivery_note
		if item.get("sales_order"):
			return "Sales Order", item.sales_order
	if doc.doctype == "Delivery Note" and item.get("against_sales_order"):
		return "Sales Order", item.against_sales_order
	return None, None


def _copy_from_sources(doc):
	"""Copy the allocation from each source document, in proportion to the value taken from it."""
	src_amount = {}
	for it in doc.get("items") or []:
		sdt, sname = _source_of(doc, it)
		if sname:
			src_amount[(sdt, sname)] = src_amount.get((sdt, sname), 0.0) + flt(it.get("net_amount"))

	merged = {}
	for (sdt, sname), amount in src_amount.items():
		rows = frappe.get_all(
			"Revenue WBS Allocation",
			filters={"parenttype": sdt, "parent": sname},
			fields=["wbs_element", "sub_wbs_element", "category", "allocated_amount"],
			order_by="idx asc",
		)
		if not rows:
			continue
		total_field = "custom_net_total" if sdt == "Blanket Order" else "net_total"
		src_base = flt(frappe.db.get_value(sdt, sname, total_field))
		# Source total 0: copy the rows as they are; _sync_amounts fixes the amounts.
		ratio = amount / src_base if src_base else 1
		for r in rows:
			key = (r.wbs_element or "", r.sub_wbs_element or "", r.category or "")
			if key not in merged:
				merged[key] = {"wbs_element": r.wbs_element, "sub_wbs_element": r.sub_wbs_element, "category": r.category, "allocated_amount": 0.0}
			merged[key]["allocated_amount"] += flt(r.allocated_amount) * ratio

	for row in merged.values():
		row["allocated_amount"] = flt(row["allocated_amount"], 2)
		doc.append(TABLE, row)


def _sync_amounts(allocs, base):
	"""Keep Allocated Amount equal to the Net Total: one row takes it all, several rows re-scale."""
	if not base:
		for row in allocs:
			row.allocated_amount = 0
		return
	if len(allocs) == 1:
		allocs[0].allocated_amount = flt(base, 2)
		return

	assigned = sum(flt(row.get("allocated_amount")) for row in allocs)
	remaining = flt(base - assigned, 2)
	if remaining:
		for row in allocs:
			if not flt(row.get("allocated_amount")):
				row.allocated_amount = remaining
				break

	total_now = sum(flt(row.get("allocated_amount")) for row in allocs)
	if not total_now:
		allocs[0].allocated_amount = flt(base, 2)
		total_now = flt(base, 2)
	if abs(flt(total_now, 2) - flt(base, 2)) > 0.009:
		ratio = base / total_now
		running = 0.0
		for i, row in enumerate(allocs):
			if i == len(allocs) - 1:
				row.allocated_amount = flt(base - running, 2)
			else:
				row.allocated_amount = flt(flt(row.get("allocated_amount")) * ratio, 2)
				running += row.allocated_amount


def _validate_rows(doc, allocs, projects):
	seen = []
	for row in allocs:
		label = f"Revenue WBS Allocations Row {row.idx}: "
		if not row.get("wbs_element"):
			frappe.throw(label + "WBS Element is mandatory.")
		w = frappe.db.get_value(
			"WBS Element", row.wbs_element, ["custom_category_type", "project", "company", "status", "category"], as_dict=1
		)
		if not w:
			frappe.throw(label + f"WBS Element {row.wbs_element} does not exist.")
		if w.custom_category_type != "Revenue":
			frappe.throw(label + f"WBS Element {row.wbs_element} is not a Revenue WBS. Please select a Revenue WBS Element.")
		if w.status == "Cancelled":
			frappe.throw(label + f"WBS Element {row.wbs_element} is Cancelled.")
		if projects and w.project and w.project not in projects:
			frappe.throw(label + f"WBS Element {row.wbs_element} belongs to project {w.project}, but this document is for project {', '.join(projects)}.")
		if doc.get("company") and w.company and w.company != doc.company:
			frappe.throw(label + f"WBS Element {row.wbs_element} belongs to company {w.company}.")

		if row.get("sub_wbs_element"):
			s = frappe.db.get_value("Sub WBS Element", row.sub_wbs_element, ["main_wbs_element", "status"], as_dict=1)
			if not s:
				frappe.throw(label + f"Sub WBS {row.sub_wbs_element} does not exist.")
			if s.main_wbs_element != row.wbs_element:
				frappe.throw(label + f"Sub WBS {row.sub_wbs_element} does not belong to WBS {row.wbs_element}.")
			if s.status == "Cancelled":
				frappe.throw(label + f"Sub WBS {row.sub_wbs_element} is Cancelled.")

		if not row.get("category") and w.category:
			row.category = w.category
		if row.get("category"):
			if frappe.db.get_value("Project Cost Category", row.category, "custom_category_type") == "Expense":
				frappe.throw(label + f"Category {row.category} is an Expense category. Please select a Revenue category.")

		key = (row.get("wbs_element") or "", row.get("sub_wbs_element") or "", row.get("category") or "")
		if key in seen:
			frappe.throw(label + "duplicate allocation for the same WBS / Sub WBS / Category.")
		seen.append(key)


def before_validate(doc, method=None):
	"""Blanket Order / Sales Order / Sales Invoice: fill the item WBS, then the table from the items."""
	copy_wbs_from_source_rows(doc)
	_copy_wbs_from_source_table(doc)
	purchase_wbs.before_validate(doc)


def delivery_note_before_validate(doc, method=None):
	"""Delivery Note: carry the item WBS down from the Sales Order row.

	On a Delivery Note the item WBS is the stock dimension -- it decides
	which WBS the stock is issued from, and the Inventory Dimension
	validates it against that WBS's balance. Leaving it blank sends the
	issue to the unassigned bucket, which is what put the Bhopal RDF
	deliveries outside their WBS (seppl.patches.move_unsh_rdf_sales_cycle_wbs).

	The allocation table is not touched here: a Delivery Note is not in
	ITEM_WBS_DOCTYPES, so validate_allocations keeps filling it from the
	source document as before.
	"""
	copy_wbs_from_source_rows(doc)
	_copy_wbs_from_source_table(doc)


def _copy_wbs_from_source_table(doc):
	"""An item whose source row has no WBS takes it from the source document's
	table, when that table has a single WBS row (older documents kept the WBS
	only in the table)."""
	for item in doc.items:
		if item.custom_wbs_element:
			continue
		source_doctype, source_name = _source_of(doc, item)
		if not source_name:
			continue
		rows = _wbs_table_rows(source_doctype, source_name)
		# Older Sales Orders from a Blanket Order may have no table: use the Blanket Order's.
		if not rows and source_doctype == "Sales Order" and item.get("so_detail"):
			blanket_order = frappe.db.get_value("Sales Order Item", item.so_detail, "blanket_order")
			if blanket_order:
				rows = _wbs_table_rows("Blanket Order", blanket_order)
		# With several rows we can't tell which WBS this item belongs to.
		if len(rows) == 1 and rows[0].wbs_element:
			item.custom_wbs_element = rows[0].wbs_element
			item.custom_sub_wbs_element = rows[0].sub_wbs_element


@frappe.whitelist()
def get_wbs_for_new_form(doc):
	"""A new Sales Order / Sales Invoice / Delivery Note form made from another document:
	the item WBS and the WBS table it gets on save, so the form shows them straight away."""
	doc = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(doc.doctype, "create", throw=True)
	copy_wbs_from_source_rows(doc)
	_copy_wbs_from_source_table(doc)
	if doc.doctype == "Delivery Note":
		# Same as validate_allocations does on save for a Delivery Note.
		doc.set(TABLE, [])
		_copy_from_sources(doc)
		if doc.get(TABLE):
			_sync_amounts(doc.get(TABLE), _base_amount(doc))
	else:
		rebuild_wbs_allocations(doc)
	return {
		"items": [
			{"name": i.name, "wbs": i.custom_wbs_element, "sub_wbs": i.custom_sub_wbs_element}
			for i in doc.items
		],
		"table": [
			{"wbs": r.wbs_element, "sub_wbs": r.sub_wbs_element, "category": r.category, "amount": r.allocated_amount}
			for r in doc.get(TABLE)
		],
	}


def _wbs_table_rows(doctype, name):
	return frappe.get_all(
		"Revenue WBS Allocation",
		filters={"parenttype": doctype, "parent": name},
		fields=["wbs_element", "sub_wbs_element"],
	)


def _uses_item_wbs(doc):
	if doc.doctype not in ITEM_WBS_DOCTYPES:
		return False
	if get_item_wbs_totals(doc):
		return True
	# No item WBS: an older source document still drives the table.
	return not any(_source_of(doc, item)[1] for item in doc.items)


def _is_inter_plant_transfer_doc(doc):
	return bool(doc.get("inter_plant_transfer_v2"))


def _check_has_allocation(doc):
	"""WBS is mandatory on Selling Blanket Order, Sales Order, Delivery Note and Sales Invoice."""
	if doc.get(TABLE):
		return
	if doc.doctype == "Blanket Order" and doc.get("blanket_order_type") != "Selling":
		return
	# WBS is optional on Proformo Order and WDP Order Sales Orders (used for Proforma
	# Invoices); when entered, it is still checked as usual.
	if doc.doctype == "Sales Order" and doc.get("custom_order__type_") in WBS_OPTIONAL_SO_TYPES:
		return
	# Inter Plant Transfer documents carry their own dimensions; WBS is not mandatory.
	if doc.doctype in ("Sales Invoice", "Delivery Note") and _is_inter_plant_transfer_doc(doc):
		return
	if doc.doctype in ITEM_WBS_DOCTYPES:
		message = f"WBS Element is mandatory on {doc.doctype}. Please set the WBS Element on the item rows."
	else:
		message = f"WBS Element is mandatory on {doc.doctype}. Please add at least one row in the WBS Allocations table."
	frappe.throw(message, title="WBS Element Required")


def validate_allocations(doc, method=None):
	"""validate: check the table against the item rows, or for the old flow copy it from the source and sync amounts."""
	base = _base_amount(doc)
	projects = _projects(doc)

	if _uses_item_wbs(doc):
		validate_item_wbs(doc)
		# Filled again: net_amount is final only after ERPNext's own validate.
		if doc.flags.fill_wbs_allocations:
			rebuild_wbs_allocations(doc)
		validate_wbs_allocations(doc)
		_check_has_allocation(doc)
		_validate_rows(doc, doc.get(TABLE), projects)
		return

	if not doc.get(TABLE):
		_copy_from_sources(doc)

	_check_has_allocation(doc)
	allocs = doc.get(TABLE) or []
	if allocs:
		_sync_amounts(allocs, base)
		_validate_rows(doc, allocs, projects)


def before_update_after_submit(doc, method=None):
	# "Update Items" changes the rows without running validate. A Sales Order
	# with no item WBS keeps its table; resync_after_update_items re-scales it.
	if doc.flags.ignore_validate_update_after_submit and get_item_wbs_totals(doc):
		rebuild_wbs_allocations(doc)


def warn_revenue_target(doc, method=None):
	"""before_submit: warn (never block) when the allocation pushes a WBS past its Total Revenue."""
	# Sales Order counts towards Revenue Committed, Sales Invoice towards Actual Revenue.
	field = "custom_revenue_committed" if doc.doctype == "Sales Order" else "custom_revenue_actual"
	what = "Revenue Committed" if doc.doctype == "Sales Order" else "Actual Revenue"

	msgs = []
	for row in doc.get(TABLE) or []:
		amt = flt(row.get("allocated_amount"))
		if amt <= 0:
			continue
		if row.get("wbs_element"):
			wv = frappe.db.get_value("WBS Element", row.wbs_element, ["total_revenue", field], as_dict=1)
			if wv and flt(wv.total_revenue) and flt(wv.get(field)) + amt > flt(wv.total_revenue) + 0.5:
				msgs.append(
					f"WBS {row.wbs_element}: {what} will be {fmt_money(flt(wv.get(field)) + amt, currency='INR')} against Total Revenue {fmt_money(wv.total_revenue, currency='INR')}."
				)
		if row.get("sub_wbs_element"):
			sv = frappe.db.get_value("Sub WBS Element", row.sub_wbs_element, ["custom_total_revenue", field], as_dict=1)
			if sv and flt(sv.custom_total_revenue) and flt(sv.get(field)) + amt > flt(sv.custom_total_revenue) + 0.5:
				msgs.append(
					f"Sub WBS {row.sub_wbs_element}: {what} will be {fmt_money(flt(sv.get(field)) + amt, currency='INR')} against Total Revenue {fmt_money(sv.custom_total_revenue, currency='INR')}."
				)
	if msgs:
		frappe.msgprint(
			"<br>".join(msgs) + "<br><br>The document has been allowed. Increase Total Revenue on the WBS if the target has changed.",
			title="Revenue target exceeded",
			indicator="orange",
		)


def _submitted_total(parenttype, link_field, name):
	return flt(
		frappe.db.sql(
			f"""select ifnull(sum(allocated_amount), 0) from `tabRevenue WBS Allocation`
			where parenttype=%s and docstatus=1 and {link_field}=%s""",
			(parenttype, name),
		)[0][0],
		2,
	)


def rollup(doc, method=None):
	"""on_submit / on_cancel / Update Items: recompute revenue totals on the WBS and Sub WBS from all submitted SO / SI."""
	rows = list(doc.get(TABLE) or [])
	# Update Items can drop a WBS from the table; its totals must still refresh.
	before = doc.get_doc_before_save()
	if before:
		rows += list(before.get(TABLE) or [])
	wbs_set = {row.wbs_element for row in rows if row.get("wbs_element")}
	sub_set = {row.sub_wbs_element for row in rows if row.get("sub_wbs_element")}

	for w in wbs_set:
		so_total = _submitted_total("Sales Order", "wbs_element", w)
		si_total = _submitted_total("Sales Invoice", "wbs_element", w)
		target = flt(frappe.db.get_value("WBS Element", w, "total_revenue"))
		pct = flt(si_total * 100.0 / target, 2) if target else 0
		frappe.db.set_value(
			"WBS Element",
			w,
			{
				"custom_revenue_committed": so_total,
				"custom_revenue_actual": si_total,
				"total_invoiced": si_total,
				"custom_revenue_achievement_pct": pct,
				"custom_revenue_balance": flt(target - si_total, 2),
			},
			update_modified=False,
		)

	for w in sub_set:
		so_total = _submitted_total("Sales Order", "sub_wbs_element", w)
		si_total = _submitted_total("Sales Invoice", "sub_wbs_element", w)
		target = flt(frappe.db.get_value("Sub WBS Element", w, "custom_total_revenue"))
		pct = flt(si_total * 100.0 / target, 2) if target else 0
		frappe.db.set_value(
			"Sub WBS Element",
			w,
			{
				"custom_revenue_committed": so_total,
				"custom_revenue_actual": si_total,
				"custom_revenue_achievement_pct": pct,
				"custom_revenue_balance": flt(target - si_total, 2),
			},
			update_modified=False,
		)


def resync_after_update_items(doc, method=None):
	"""on_update_after_submit (Sales Order "Update Items"): re-scale Allocated Amount to the new Net Total, then roll up."""
	if get_item_wbs_totals(doc):
		rollup(doc)
		return

	allocs = doc.get(TABLE) or []
	if not allocs:
		return
	base = flt(doc.get("net_total"))
	total_now = sum(flt(row.get("allocated_amount")) for row in allocs)
	if abs(flt(total_now, 2) - flt(base, 2)) > 0.009:
		n = len(allocs)
		running = 0.0
		for i, row in enumerate(allocs, start=1):
			if not base:
				v = 0
			elif not total_now:
				v = flt(base, 2) if i == 1 else 0
			elif i == n:
				v = flt(base - running, 2)
			else:
				v = flt(flt(row.get("allocated_amount")) * base / total_now, 2)
			running += flt(v)
			frappe.db.set_value("Revenue WBS Allocation", row.name, "allocated_amount", v, update_modified=False)
			row.allocated_amount = v
	rollup(doc)


def wbs_revenue_achievement(doc, method=None):
	"""WBS Element validate: on a Revenue WBS derive Total Invoiced, Achievement % and Balance from Actual Revenue."""
	if doc.get("custom_category_type") != "Revenue":
		return
	target = flt(doc.get("total_revenue"))
	actual = flt(doc.get("custom_revenue_actual"))
	doc.total_invoiced = actual
	doc.custom_revenue_achievement_pct = flt(actual * 100.0 / target, 2) if target else 0
	doc.custom_revenue_balance = flt(target - actual, 2)


def sub_wbs_revenue_achievement(doc, method=None):
	"""Sub WBS Element validate: on a Revenue Sub WBS derive Achievement % and Balance from Actual Revenue."""
	if doc.get("custom_category_type") != "Revenue":
		return
	target = flt(doc.get("custom_total_revenue"))
	actual = flt(doc.get("custom_revenue_actual"))
	doc.custom_revenue_achievement_pct = flt(actual * 100.0 / target, 2) if target else 0
	doc.custom_revenue_balance = flt(target - actual, 2)
