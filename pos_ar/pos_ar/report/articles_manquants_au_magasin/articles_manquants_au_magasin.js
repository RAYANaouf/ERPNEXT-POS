frappe.query_reports["Articles manquants au magasin"] = {
	filters: [
		{
			fieldname: "store_warehouse",
			label: __("Magasin à vérifier"),
			fieldtype: "Link",
			options: "Warehouse",
			reqd: 1,
			get_query() {
				const filters = { disabled: 0, is_group: 0 };
				const source = frappe.query_report.get_filter_value("source_warehouse");
				if (source) filters.name = ["!=", source];
				return { filters };
			},
		},
		{
			fieldname: "source_warehouse",
			label: __("Entrepôt où chercher"),
			fieldtype: "Link",
			options: "Warehouse",
			reqd: 1,
			get_query() {
				const filters = { disabled: 0, is_group: 0 };
				const store = frappe.query_report.get_filter_value("store_warehouse");
				if (store) filters.name = ["!=", store];
				return { filters };
			},
		},
		{
			fieldname: "item_group",
			label: __("Groupe d'articles"),
			fieldtype: "Link",
			options: "Item Group",
		},
		{
			fieldname: "item_code",
			label: __("Code article"),
			fieldtype: "Data",
		},
	],
};
