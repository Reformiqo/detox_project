"""ABP2-I891 — two things stopped a Material Request being saved.

Reported 21 Dec 2026 with a screenshot from each site.

seppl.erpera.io, a new Service Material Request:

    WBS WBS-043.2 / Sub WBS -: Allocated Amount 679666.84 does not match the
    item amount 679666.85. Correct the amount, or clear the WBS Allocations
    table to fill it from the items.

One paisa, and nobody had typed either number. The screen worked the total out
as qty x rate added up and rounded once; the server added up the amounts
already rounded on each row. Over enough rows those two land a paisa apart, and
the save was refused for a difference that was only rounding. Both sides now
read the row's own amount, and a gap no wider than the last paisa is closed
against the item rows instead of being thrown at.

dgepl.erpera.io, amending MAT-MAT-2026-00066:

    AttributeError: 'MaterialRequest' object has no attribute
    'price_list_currency'

This app gives Material Request `currency`, `conversion_rate` and its own
`price_list`, and that is enough to put the document on ERPNext's pricing path
(`set_price_list_currency`, reached from BuyingController.set_missing_values).
That path fills `price_list_currency` from `buying_price_list`, which this site
leaves empty, and then reads it back to settle the currency. The field was
never added, so the read raised instead of answering None. It is added now,
hidden and read only, the way `conversion_rate` already was.
"""

from __future__ import annotations

from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

import detox_project.detox_project.overrides.purchase_wbs as purchase_wbs
from detox_project.detox_project.overrides.purchase_wbs import (
	ROUNDING_ALLOWANCE,
	get_item_amount,
	validate_wbs_allocations,
)

WBS = "WBS-043.2"


class _Request:
	"""A Material Request carrying one WBS, as validate_wbs_allocations reads it.

	Not a frappe._dict: the code says `doc.items`, and on a _dict that is the
	dictionary's own method rather than the item rows.
	"""

	doctype = "Material Request"

	def __init__(self, item_amounts, allocated):
		self.items = [
			frappe._dict(custom_wbs_element=WBS, custom_sub_wbs_element=None, amount=amount, idx=i)
			for i, amount in enumerate(item_amounts, 1)
		]
		self.custom_wbs_allocations = [
			frappe._dict(wbs_element=WBS, sub_wbs_element=None, allocated_amount=allocated, idx=1)
		]

	def get(self, key, default=None):
		return getattr(self, key, default)


def _request(item_amounts, allocated):
	return _Request(item_amounts, allocated)


class TestARoundingGapIsClosedNotRefused(IntegrationTestCase):
	def test_the_reported_paisa_short_saves(self):
		"""The screenshot: allocated 679666.84, items 679666.85."""
		doc = _request([679666.85], 679666.84)
		validate_wbs_allocations(doc)
		self.assertEqual(doc.custom_wbs_allocations[0].allocated_amount, 679666.85)

	def test_a_paisa_over_saves_too(self):
		doc = _request([679666.85], 679666.86)
		validate_wbs_allocations(doc)
		self.assertEqual(doc.custom_wbs_allocations[0].allocated_amount, 679666.85)

	def test_the_row_is_moved_to_the_items_not_the_other_way(self):
		"""The item rows are the answer; the allocation follows them."""
		doc = _request([100.00, 200.01], 300.00)
		validate_wbs_allocations(doc)
		self.assertEqual(doc.custom_wbs_allocations[0].allocated_amount, 300.01)
		self.assertEqual([i.amount for i in doc.items], [100.00, 200.01])

	def test_a_difference_wider_than_a_paisa_is_still_refused(self):
		doc = _request([679666.85], 679665.85)
		with self.assertRaises(frappe.ValidationError):
			validate_wbs_allocations(doc)

	def test_two_paisa_is_already_too_wide(self):
		doc = _request([100.00], 100.02)
		with self.assertRaises(frappe.ValidationError):
			validate_wbs_allocations(doc)

	def test_an_exact_match_is_left_alone(self):
		doc = _request([100.00, 200.00], 300.00)
		validate_wbs_allocations(doc)
		self.assertEqual(doc.custom_wbs_allocations[0].allocated_amount, 300.00)

	def test_the_allowance_is_one_paisa(self):
		self.assertEqual(ROUNDING_ALLOWANCE, 0.01)


class TestTheScreenAddsUpWhatTheServerAddsUp(IntegrationTestCase):
	"""The gap came from the two sides pricing a row differently, so pin both."""

	def test_the_server_takes_the_rows_own_amount(self):
		doc = frappe._dict(doctype="Material Request")
		item = frappe._dict(amount=679666.85, qty=3.333, rate=203925.0)
		self.assertEqual(get_item_amount(doc, item), 679666.85)

	def test_the_screen_takes_the_rows_own_amount_too(self):
		source = Path(purchase_wbs.__file__).parents[2].joinpath(
			"public", "js", "wbs_allocation_sync.js"
		).read_text()
		body = source.split("function wbs_item_amount", 1)[1].split("\n}", 1)[0]
		material_request = body.split('"Material Request"', 1)[1].split("}", 1)[0]
		self.assertIn("item.amount", material_request)
		self.assertNotIn("item.rate", material_request)

	def test_blanket_order_still_multiplies_because_it_has_no_amount(self):
		doc = frappe._dict(doctype="Blanket Order")
		item = frappe._dict(qty=4.0, rate=25.0)
		self.assertEqual(get_item_amount(doc, item), 100.0)


class TestAMaterialRequestWithNoBuyingPriceList(IntegrationTestCase):
	"""The DGEPL crash: ERPNext reads price_list_currency back off the document."""

	def test_the_field_is_on_the_doctype(self):
		meta = frappe.get_meta("Material Request")
		self.assertIsNotNone(
			meta.get_field("price_list_currency"),
			"Material Request has currency, so ERPNext's pricing path runs and "
			"reads price_list_currency back; the field has to be there.",
		)
		self.assertIsNotNone(meta.get_field("plc_conversion_rate"))

	def test_it_is_derived_not_typed(self):
		meta = frappe.get_meta("Material Request")
		for fieldname in ("price_list_currency", "plc_conversion_rate"):
			field = meta.get_field(fieldname)
			self.assertTrue(field.hidden, fieldname)
			self.assertTrue(field.read_only, fieldname)

	def test_settling_the_currency_no_longer_raises(self):
		doc = frappe.new_doc("Material Request")
		doc.company = frappe.db.get_value("Company", {}, "name")
		doc.material_request_type = "Purchase"
		doc.transaction_date = frappe.utils.nowdate()
		doc.currency = None
		doc.buying_price_list = None
		doc.set_price_list_currency("Buying")
