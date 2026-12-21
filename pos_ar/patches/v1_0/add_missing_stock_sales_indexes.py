import frappe


def execute():
	"""Look up previous sales by article and store without scanning other stores."""
	for doctype in ("Sales Invoice Item", "POS Invoice Item"):
		frappe.db.add_index(doctype, ["item_code", "warehouse"], "item_warehouse_sales_status")
