"""Group Project Sales Invoice — Revenue WBS rows from several Sub Projects.

Reported 2026-12-05 on seppl.erpera.io: a Sales Invoice for Group Project
"Maharashtra" (PROJ-0050), pulled from Delivery Notes of two Sub Projects
(MBMC PROJ-0028 and Legacy Waste PROJ-0006), could not be saved:

    Revenue WBS Allocations Row 2: WBS Element WBS-006.8 belongs to project
    PROJ-0006, but this document is for project PROJ-0028.

The header Project is blank on a Group Project invoice (Seppl app rule), so
`_project` fell back to the FIRST line's project and rejected every other
Sub Project's WBS row. Fix: on a Sales Invoice with a Group Project, a WBS
row may belong to any project used on its lines. Every other document keeps
the one-project rule.
"""

from __future__ import annotations

import frappe
from frappe.tests import IntegrationTestCase

from detox_project.detox_project.overrides.revenue_wbs import _projects, _validate_rows


def _doc(doctype, project=None, group=None, line_projects=()):
	return frappe._dict(
		doctype=doctype,
		project=project,
		custom_group_project=group,
		company=None,
		items=[frappe._dict(project=p) for p in line_projects],
	)


class TestProjectsScope(IntegrationTestCase):
	def test_group_project_sales_invoice_allows_every_line_project(self):
		doc = _doc("Sales Invoice", group="PROJ-0050", line_projects=("PROJ-0028", "PROJ-0006", "PROJ-0028"))
		self.assertEqual(_projects(doc), ["PROJ-0028", "PROJ-0006"])

	def test_header_project_still_wins(self):
		doc = _doc("Sales Invoice", project="PROJ-0028", group="PROJ-0050", line_projects=("PROJ-0006",))
		self.assertEqual(_projects(doc), ["PROJ-0028"])

	def test_sales_invoice_without_group_project_unchanged(self):
		doc = _doc("Sales Invoice", line_projects=("PROJ-0028", "PROJ-0006"))
		self.assertEqual(_projects(doc), ["PROJ-0028"])

	def test_other_doctypes_unchanged(self):
		for dt in ("Sales Order", "Delivery Note", "Blanket Order"):
			doc = _doc(dt, group="PROJ-0050", line_projects=("PROJ-0028", "PROJ-0006"))
			self.assertEqual(_projects(doc), ["PROJ-0028"], dt)

	def test_no_projects_anywhere(self):
		self.assertEqual(_projects(_doc("Sales Invoice", group="PROJ-0050")), [])


class TestValidateRowsAcrossSubProjects(IntegrationTestCase):
	"""Runs _validate_rows against real Revenue WBS Elements of two projects."""

	def setUp(self):
		rows = frappe.db.sql(
			"""
			SELECT name, project, company FROM `tabWBS Element`
			WHERE custom_category_type = 'Revenue' AND IFNULL(project, '') != ''
			  AND status != 'Cancelled'
			ORDER BY project, name
			""",
			as_dict=True,
		)
		by_project = {}
		for r in rows:
			by_project.setdefault((r.company, r.project), r)
		pairs = {}
		for (company, _proj), r in by_project.items():
			pairs.setdefault(company, []).append(r)
		self.wbs = next((v[:2] for v in pairs.values() if len(v) >= 2), None)
		if not self.wbs:
			self.skipTest("Needs Revenue WBS Elements on two projects of one company")

	def _allocs(self):
		return [
			frappe._dict(idx=i + 1, wbs_element=w.name, sub_wbs_element=None, category=None)
			for i, w in enumerate(self.wbs)
		]

	def test_group_project_invoice_accepts_both_sub_projects(self):
		a, b = self.wbs
		doc = _doc("Sales Invoice", group="ANY-GROUP", line_projects=(a.project, b.project))
		doc.company = a.company
		_validate_rows(doc, self._allocs(), _projects(doc))  # must not raise

	def test_single_project_invoice_still_blocks_foreign_wbs(self):
		a, b = self.wbs
		doc = _doc("Sales Invoice", project=a.project, line_projects=(a.project,))
		doc.company = a.company
		with self.assertRaises(frappe.ValidationError):
			_validate_rows(doc, self._allocs(), _projects(doc))
