// WBS Allocations table on purchase and sales forms. Server side:
// overrides/purchase_wbs.py and overrides/revenue_wbs.py.
// - A new item takes the WBS of the first table row; the user changes it by hand.
// - Allocated Amount follows the amount of the items on that WBS.

// Loaded by every form below; bind the handlers only on the first load.
if (!window.wbs_allocation_sync_bound) {
window.wbs_allocation_sync_bound = true;

const WBS_SALES_DOCTYPES = ["Blanket Order", "Sales Order", "Sales Invoice"];
const WBS_DOCTYPES = ["Material Request", "Purchase Order", "Purchase Receipt", "Purchase Invoice"].concat(WBS_SALES_DOCTYPES);
// The WBS Allocations table of these doctypes holds exactly the item WBS (same as the server on save).
const WBS_MIRROR_DOCTYPES = ["Purchase Order", "Purchase Invoice"];

// Opened from a WBS / Sub WBS Element (Create button or dashboard "+"). Returns the hand-off.
window.wbs_apply_handoff = function (frm) {
	if (!frm.is_new()) return null;
	const h = window.__detox_mr_wbs_handoff;
	window.__detox_mr_wbs_handoff = null;
	if (!h || !h.wbs) return null;

	const row = frm.add_child("custom_wbs_allocations");
	// set_value, not a plain assign: WBS Budget / WBS Spent fetch from the WBS.
	frappe.model.set_value(row.doctype, row.name, "wbs_element", h.wbs).then(() => {
		if (h.sub_wbs) frappe.model.set_value(row.doctype, row.name, "sub_wbs_element", h.sub_wbs);
	});
	frm.refresh_field("custom_wbs_allocations");
	// Sales Invoice adds its first item row after onload.
	setTimeout(() => frappe.after_ajax(() => wbs_copy_single_to_first_item(frm)), 500);
	return h;
};

function wbs_copy_first_row_to_item(frm, item) {
	if (frm.doc.docstatus !== 0 || item.custom_wbs_element) return;
	const row = (frm.doc.custom_wbs_allocations || []).find((r) => r.wbs_element);
	if (!row) return;

	item.custom_wbs_element = row.wbs_element;
	item.custom_sub_wbs_element = row.sub_wbs_element || "";
	frm.refresh_field("items");
	wbs_sync_amounts(frm);
}

// The first table row reaches an item row that is already on the form.
function wbs_copy_single_to_first_item(frm) {
	if (frm.doc.docstatus !== 0) return;
	const rows = (frm.doc.custom_wbs_allocations || []).filter((r) => r.wbs_element);
	const item = (frm.doc.items || [])[0];
	if (rows.length !== 1 || !item) return;

	if (!item.custom_wbs_element) {
		item.custom_wbs_element = rows[0].wbs_element;
		item.custom_sub_wbs_element = rows[0].sub_wbs_element || "";
	} else if (item.custom_wbs_element === rows[0].wbs_element && !item.custom_sub_wbs_element) {
		item.custom_sub_wbs_element = rows[0].sub_wbs_element || "";
	}
	frm.refresh_field("items");
	wbs_sync_amounts(frm);
}

// Same amounts as get_item_amount in overrides/purchase_wbs.py.
function wbs_item_amount(frm, item) {
	// Material Request Item carries the amount the row is worth, already rounded
	// to the last paisa, and that is what the server adds up on save. Working it
	// out again here as qty x rate would leave this total a paisa away from the
	// server's over enough rows, and the save would then be refused for a
	// difference nobody entered.
	if (frm.doctype === "Material Request") {
		return flt(item.amount);
	}
	// Blanket Order Item has no amount field, so there it has to be qty x rate.
	if (frm.doctype === "Blanket Order") {
		return flt(item.qty) * flt(item.rate);
	}
	return flt(item.base_net_amount);
}

// A row with no item goes to 0; the server then blocks it on save.
// mirror: on Purchase Order / Invoice also add and remove rows to match the items.
function wbs_sync_amounts(frm, mirror) {
	if (frm.doc.docstatus !== 0) return;
	const items = frm.doc.items || [];
	const has_item_wbs = items.some((i) => i.custom_wbs_element);
	// A sales document with no item WBS keeps the old flow (revenue_wbs_allocation.js).
	if (WBS_SALES_DOCTYPES.includes(frm.doctype) && !has_item_wbs) return;

	const totals = {};
	items.forEach((item) => {
		const key = (item.custom_wbs_element || "") + "||" + (item.custom_sub_wbs_element || "");
		totals[key] = (totals[key] || 0) + wbs_item_amount(frm, item);
	});

	if (mirror && WBS_MIRROR_DOCTYPES.includes(frm.doctype)) {
		// No item WBS yet (e.g. a WBS just handed over from the WBS Element): leave the table.
		if (has_item_wbs) wbs_mirror_rows(frm, totals);
		return;
	}

	(frm.doc.custom_wbs_allocations || []).forEach((row) => {
		if (!row.wbs_element) return;
		const amount = flt(totals[row.wbs_element + "||" + (row.sub_wbs_element || "")], 2);
		if (row.allocated_amount == null || flt(row.allocated_amount, 2) !== amount) {
			frappe.model.set_value(row.doctype, row.name, "allocated_amount", amount);
		}
	});
}

// One row per item (WBS, Sub WBS). Items without a WBS (Purchase Invoice freight rows) are left out.
function wbs_mirror_rows(frm, totals) {
	const seen = {};
	let changed = false;

	(frm.doc.custom_wbs_allocations || []).slice().forEach((row) => {
		const key = (row.wbs_element || "") + "||" + (row.sub_wbs_element || "");
		if (!row.wbs_element || !(key in totals) || seen[key]) {
			frappe.model.clear_doc(row.doctype, row.name);
			changed = true;
			return;
		}
		seen[key] = true;
		if (flt(row.allocated_amount, 2) !== flt(totals[key], 2)) {
			row.allocated_amount = flt(totals[key], 2);
			changed = true;
		}
	});

	Object.keys(totals).forEach((key) => {
		const [wbs, sub_wbs] = key.split("||");
		if (!wbs || seen[key]) return;
		const row = frm.add_child("custom_wbs_allocations", {
			wbs_element: wbs,
			sub_wbs_element: sub_wbs,
			allocated_amount: flt(totals[key], 2),
		});
		wbs_fill_budget(frm, row);
		changed = true;
	});

	if (changed) {
		frm.refresh_field("custom_wbs_allocations");
		frm.dirty();
	}
}

// Budget figures of a new row; the server fetches them again on save.
function wbs_fill_budget(frm, row) {
	frappe.db.get_value("WBS Element", row.wbs_element,
		["budget_amount", "budget_spent", "budget_utilization_pct", "wbs_type"]).then((r) => {
		const d = (r && r.message) || {};
		row.wbs_budget = d.budget_amount;
		row.wbs_spent = d.budget_spent;
		row.wbs_utilization = d.budget_utilization_pct;
		row.wbs_type = d.wbs_type;
		frm.refresh_field("custom_wbs_allocations");
	});
	if (!row.sub_wbs_element) return;
	frappe.db.get_value("Sub WBS Element", row.sub_wbs_element, "budget_amount").then((r) => {
		row.custom_sub_wbs_budget = ((r && r.message) || {}).budget_amount;
		frm.refresh_field("custom_wbs_allocations");
	});
}

// ERPNext recalculates the amounts in its own handlers for the same event, and
// picking an item fetches the rate from the server without firing a rate event.
function wbs_sync_amounts_delayed(frm) {
	setTimeout(() => frappe.after_ajax(() => wbs_sync_amounts(frm, true)), 300);
}

// A new Sales Order / Sales Invoice / Delivery Note made from a Blanket Order or Sales Order:
// show the item WBS and the WBS table it gets on save (overrides/revenue_wbs.py).
function wbs_fill_new_sales_form(frm) {
	if (!frm.is_new() || frm.wbs_filled) return;
	const is_dn = frm.doctype === "Delivery Note";
	if (frm.doctype !== "Sales Order" && frm.doctype !== "Sales Invoice" && !is_dn) return;
	const items = frm.doc.items || [];
	const from_source = items.some((i) => i.blanket_order || i.so_detail || i.sales_order || i.against_sales_order);
	// Items may already carry the WBS from the source row (e.g. Sales Invoice from a
	// Delivery Note); the table still needs filling. The server only fills blank item WBS.
	if (!from_source || (frm.doc.custom_wbs_allocations || []).length) return;
	frm.wbs_filled = true;

	frappe.call({
		method: "detox_project.detox_project.overrides.revenue_wbs.get_wbs_for_new_form",
		args: { doc: frm.doc },
	}).then((r) => {
		const data = r.message;
		if (!data || !data.table.length) return;

		data.items.forEach((d) => {
			const item = locals[frm.doctype + " Item"][d.name];
			if (!item) return;
			item.custom_wbs_element = d.wbs;
			item.custom_sub_wbs_element = d.sub_wbs || "";
		});
		frm.refresh_field("items");

		frm.clear_table("custom_wbs_allocations");
		data.table.forEach((d) => {
			// Category set first: it is fetched from the WBS only when empty, so the source's category stays.
			const row = frm.add_child("custom_wbs_allocations", { allocated_amount: d.amount, category: d.category || "" });
			// set_value, not a plain assign: the WBS figures fetch from the WBS.
			frappe.model.set_value(row.doctype, row.name, "wbs_element", d.wbs).then(() => {
				if (d.sub_wbs) frappe.model.set_value(row.doctype, row.name, "sub_wbs_element", d.sub_wbs);
			});
		});
		frm.refresh_field("custom_wbs_allocations");
		// The item amounts may still be computing when the form opens.
		// Delivery Note amounts come from the Sales Order split (revenue_wbs_allocation.js keeps them in sync).
		if (!is_dn) wbs_sync_amounts_delayed(frm);
	});
}

// The purchase forms call wbs_apply_handoff from their own scripts.
WBS_SALES_DOCTYPES.concat("Delivery Note").forEach((doctype) => {
	frappe.ui.form.on(doctype, {
		onload(frm) { wbs_apply_handoff(frm); },
		// A stuck onload handler from another script stops the ones after it.
		refresh(frm) {
			wbs_apply_handoff(frm);
			wbs_fill_new_sales_form(frm);
		},
	});
});

WBS_DOCTYPES.forEach((doctype) => {
	// Header discounts and exchange rate change the amounts too.
	frappe.ui.form.on(doctype, {
		validate(frm) { wbs_sync_amounts(frm, true); },
		// Items mapped by "Get Items From" arrive with their WBS but the table is not filled yet.
		refresh(frm) {
			if (WBS_MIRROR_DOCTYPES.includes(frm.doctype) && (frm.is_new() || frm.is_dirty())) {
				wbs_sync_amounts_delayed(frm);
			}
		},
	});

	frappe.ui.form.on(doctype + " Item", {
		items_add(frm, cdt, cdn) { wbs_copy_first_row_to_item(frm, locals[cdt][cdn]); },
		items_remove: wbs_sync_amounts_delayed,
		item_code: wbs_sync_amounts_delayed,
		qty: wbs_sync_amounts_delayed,
		rate: wbs_sync_amounts_delayed,
		amount: wbs_sync_amounts_delayed,
		custom_wbs_element: wbs_sync_amounts_delayed,
		custom_sub_wbs_element: wbs_sync_amounts_delayed,
	});
});

// Child table handlers are global, so they also fire on other forms that use these tables.
["WBS Allocation", "Revenue WBS Allocation"].forEach((child_doctype) => {
	frappe.ui.form.on(child_doctype, {
		wbs_element(frm) {
			if (WBS_DOCTYPES.includes(frm.doctype)) wbs_copy_single_to_first_item(frm);
			if (WBS_DOCTYPES.includes(frm.doctype)) wbs_sync_amounts(frm);
		},
		sub_wbs_element(frm) {
			if (WBS_DOCTYPES.includes(frm.doctype)) wbs_copy_single_to_first_item(frm);
			if (WBS_DOCTYPES.includes(frm.doctype)) wbs_sync_amounts(frm);
		},
		custom_wbs_allocations_remove(frm) {
			if (WBS_DOCTYPES.includes(frm.doctype)) wbs_copy_single_to_first_item(frm);
		},
	});
});
}
