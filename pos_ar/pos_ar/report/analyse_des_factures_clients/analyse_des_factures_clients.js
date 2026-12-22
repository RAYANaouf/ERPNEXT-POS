frappe.query_reports["Analyse des factures clients"] = {
	filters: [
		{
			fieldname: "tree_type",
			label: __("Tree Type"),
			fieldtype: "Select",
			options: ["Customer Group", "Customer", "Item Group", "Item", "Territory", "Project"],
			default: "Customer",
			reqd: 1,
		},
		{
			fieldname: "value_quantity",
			label: __("Value Or Qty"),
			fieldtype: "Select",
			options: [
				{ value: "Value", label: __("Value") },
				{ value: "Quantity", label: __("Quantity") },
			],
			default: "Value",
			reqd: 1,
		},
		{
			fieldname: "from_datetime",
			label: __("Date et heure de début"),
			fieldtype: "Datetime",
			default: frappe.datetime.get_today() + " 00:00:00",
			reqd: 1,
		},
		{
			fieldname: "to_datetime",
			label: __("Date et heure de fin"),
			fieldtype: "Datetime",
			default: frappe.datetime.get_today() + " 23:59:00",
			reqd: 1,
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "range",
			label: __("Regrouper par"),
			fieldtype: "Select",
			options: [
				{ value: "Minutely", label: __("Minute") },
				{ value: "Hourly", label: __("Heure") },
				{ value: "Daily", label: __("Jour") },
				{ value: "Weekly", label: __("Weekly") },
				{ value: "Monthly", label: __("Monthly") },
				{ value: "Quarterly", label: __("Quarterly") },
				{ value: "Yearly", label: __("Yearly") },
			],
			default: "Minutely",
			reqd: 1,
		},
		{
			fieldname: "curves",
			label: __("Curves"),
			fieldtype: "Select",
			options: [
				{ value: "all", label: __("All") },
				{ value: "non-zeros", label: __("Non-Zeros") },
				{ value: "total", label: __("Total Only") },
			],
			default: "all",
			reqd: 1,
		},
		{
			fieldname: "show_aggregate_value_from_subsidiary_companies",
			label: __("Show Aggregate Value from Subsidiary Companies"),
			fieldtype: "Check",
		},
	],
	get_datatable_options(options) {
		return Object.assign(options, {
			checkboxColumn: true,
			events: {
				onCheckRow(data) {
					if (!data) return;
					const tree_type = frappe.query_report.get_filter_value("tree_type");
					const link = $(data[2].html).find("[data-doctype]").addBack("[data-doctype]").first();
					if (link.attr("data-doctype") !== tree_type) return;
					const row_name = data[2].content;
					const raw_data = frappe.query_report.chart.data;
					const datasets = raw_data.datasets;
					const found = datasets.findIndex((entry) => entry.name === row_name);
					if (found >= 0) {
						datasets.splice(found, 1);
					} else {
						const start = { Customer: 4, Item: 5 }[tree_type] || 3;
						datasets.push({
							name: row_name,
							values: data.slice(start, data.length - 1).map((column) => column.content),
						});
					}
					const new_data = { labels: raw_data.labels, datasets };
					frappe.query_report.render_chart(
						Object.assign({}, frappe.query_report.chart_options, { data: new_data })
					);
					frappe.query_report.raw_chart_data = new_data;
				},
			},
		});
	},
};
