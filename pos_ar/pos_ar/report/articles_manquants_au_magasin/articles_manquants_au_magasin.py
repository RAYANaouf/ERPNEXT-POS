import frappe
from frappe import _
from frappe.desk.reportview import get_match_cond


def execute(filters=None):
	filters = frappe._dict(filters or {})
	validate_warehouses(filters)
	return get_columns(), get_data(filters)


def validate_warehouses(filters):
	if not filters.store_warehouse or not filters.source_warehouse:
		frappe.throw(_("Choisissez le magasin à vérifier et l'entrepôt où chercher."))
	if filters.store_warehouse == filters.source_warehouse:
		frappe.throw(_("Le magasin et l'entrepôt où chercher doivent être différents."))

	for name in (filters.store_warehouse, filters.source_warehouse):
		warehouse = frappe.get_doc("Warehouse", name)
		warehouse.check_permission("read")
		if warehouse.disabled or warehouse.is_group:
			frappe.throw(_("Choisissez un entrepôt actif qui n'est pas un groupe : {0}.").format(name))


def get_columns():
	return [
		{
			"fieldname": "item_code",
			"label": _("Code article"),
			"fieldtype": "Data",
			"width": 300,
		},
		{
			"fieldname": "store_qty",
			"label": _("Stock magasin choisi"),
			"fieldtype": "Float",
			"width": 200,
		},
		{
			"fieldname": "source_qty",
			"label": _("Stock entrepôt choisi"),
			"fieldtype": "Float",
			"width": 200,
		},
		{
			"fieldname": "sales_status",
			"label": _("Statut de vente"),
			"fieldtype": "Data",
			"width": 180,
		},
	]


def get_data(filters):
	conditions = get_match_cond("Item")
	params = {
		"store_warehouse": filters.store_warehouse,
		"source_warehouse": filters.source_warehouse,
		"sold_status": _("Déjà vendu"),
		"never_sold_status": _("Jamais vendu"),
	}

	if filters.item_group:
		group = frappe.get_doc("Item Group", filters.item_group)
		group.check_permission("read")
		params.update(group_lft=group.lft, group_rgt=group.rgt)
		conditions += """
			AND `tabItem`.item_group IN (
				SELECT name FROM `tabItem Group`
				WHERE lft >= %(group_lft)s AND rgt <= %(group_rgt)s
			)
		"""

	if filters.item_code:
		params["item_code"] = "%" + filters.item_code + "%"
		conditions += " AND `tabItem`.item_code LIKE %(item_code)s"

	# A missing Bin in the store counts as zero; only the selected source is used.
	return frappe.db.sql(
		f"""
		SELECT
			`tabItem`.item_code,
			COALESCE(store.actual_qty, 0) AS store_qty,
			source.actual_qty AS source_qty,
			CASE WHEN EXISTS (
				SELECT 1
				FROM `tabSales Invoice Item` sold
				INNER JOIN `tabSales Invoice` invoice ON invoice.name = sold.parent
				WHERE sold.item_code = `tabItem`.name
					AND sold.warehouse = %(store_warehouse)s
					AND sold.qty > 0
					AND invoice.docstatus = 1 AND invoice.is_return = 0
			) OR EXISTS (
				SELECT 1
				FROM `tabPOS Invoice Item` sold
				INNER JOIN `tabPOS Invoice` invoice ON invoice.name = sold.parent
				WHERE sold.item_code = `tabItem`.name
					AND sold.warehouse = %(store_warehouse)s
					AND sold.qty > 0
					AND invoice.docstatus = 1 AND invoice.is_return = 0
			) THEN %(sold_status)s ELSE %(never_sold_status)s END AS sales_status
		FROM `tabBin` source
		INNER JOIN `tabItem` ON `tabItem`.name = source.item_code
		LEFT JOIN `tabBin` store
			ON store.item_code = source.item_code
			AND store.warehouse = %(store_warehouse)s
		WHERE source.warehouse = %(source_warehouse)s
			AND source.actual_qty > 0
			AND COALESCE(store.actual_qty, 0) <= 0
			AND `tabItem`.disabled = 0
			AND `tabItem`.is_stock_item = 1
			AND `tabItem`.has_variants = 0
			{conditions}
		ORDER BY `tabItem`.item_code
		""",
		params,
		as_dict=True,
	)
