from datetime import timedelta

import frappe
from frappe import _
from frappe.desk.reportview import get_match_cond
from frappe.utils import get_datetime

from erpnext.selling.report.sales_analytics.sales_analytics import Analytics


DOC_TYPE = "Sales Invoice"
TREE_TYPES = ("Customer", "Customer Group", "Item", "Item Group", "Territory", "Project")
RANGES = ("Minutely", "Hourly", "Daily", "Weekly", "Monthly", "Quarterly", "Yearly")


def execute(filters=None):
	return DatetimeSalesAnalytics(filters).run()


class DatetimeSalesAnalytics(Analytics):
	def __init__(self, filters=None):
		filters = frappe._dict(filters or {})
		# Also override stale links or saved filters from the earlier multi-document report.
		filters.doc_type = DOC_TYPE
		for key, default, choices in (
			("tree_type", "Customer", TREE_TYPES),
			("range", "Minutely", RANGES),
			("value_quantity", "Value", ("Value", "Quantity")),
			("curves", "all", ("all", "non-zeros", "total")),
		):
			filters[key] = filters.get(key) or default
			if filters[key] not in choices:
				frappe.throw(_("Choix non valide pour {0}.").format(key))

		if not filters.company or not isinstance(filters.company, str):
			frappe.throw(_("Choisissez une société."))
		if not filters.from_datetime or not filters.to_datetime:
			frappe.throw(_("Choisissez les dates et heures de début et de fin."))

		try:
			start = get_datetime(filters.from_datetime)
			end = get_datetime(filters.to_datetime)
			if not start or not end or start.tzinfo or end.tzinfo:
				raise ValueError
		except (TypeError, ValueError, OverflowError):
			frappe.throw(_("Les dates et heures saisies ne sont pas valides."))

		# This report works at minute precision, including the whole final minute.
		self.start = start.replace(second=0, microsecond=0)
		last_minute = end.replace(second=0, microsecond=0)
		if self.start > last_minute:
			frappe.throw(_("La fin de la période doit être après son début."))
		self.end_exclusive = last_minute + timedelta(minutes=1)
		filters.from_date = self.start.date()
		filters.to_date = last_minute.date()
		frappe.get_doc("Company", filters.company).check_permission("read")
		if not frappe.has_permission(filters.doc_type, "report"):
			frappe.throw(_("Vous n'avez pas accès à ce type de document."), frappe.PermissionError)
		super().__init__(filters)

	def run(self):
		result = list(super().run())
		basis = _("Factures clients (Sales Invoice) : date et heure de comptabilisation.")
		result[2] = basis + " " + _("La minute de fin est incluse entièrement.")
		return tuple(result)

	def get_data(self):
		self.entries = self.get_entries()
		self.entity_names = {row.entity: row.entity_name or row.entity for row in self.entries}
		if self.filters.tree_type in ("Customer Group", "Item Group", "Territory"):
			self.get_groups()
			self.get_rows_by_group()
		else:
			self.get_rows()

	def get_columns(self):
		super().get_columns()
		if self.filters.range in ("Minutely", "Hourly") and self.filters.from_date != self.filters.to_date:
			for column in self.columns:
				if column["fieldtype"] == "Float" and column["fieldname"] != "total":
					column["width"] = 170

	def get_entries(self):
		doc_type = DOC_TYPE
		parent = f"`tab{doc_type}`"
		item = f"`tab{doc_type} Item`"
		tree_type = self.filters.tree_type
		is_item = tree_type in ("Item", "Item Group")
		is_value = self.filters.value_quantity == "Value"
		join = ""
		extra_condition = ""
		stock_uom = "NULL"

		if is_item:
			join = f"INNER JOIN {item} ON {item}.parent = {parent}.name AND {item}.parenttype = %(doc_type)s"
			entity = f"{item}." + ("item_code" if tree_type == "Item" else "item_group")
			entity_name = f"{item}.item_name" if tree_type == "Item" else "NULL"
			qty_field = "stock_qty" if tree_type == "Item" else "qty"
			value = f"{item}." + ("base_net_amount" if is_value else qty_field)
			stock_uom = f"{item}.stock_uom"
		else:
			entity_field = {
				"Customer": "customer", "Customer Group": "customer_group", "Territory": "territory",
				"Project": "project",
			}[tree_type]
			entity = f"{parent}.{entity_field}"
			entity_name = f"{parent}.customer_name" if tree_type == "Customer" else "NULL"
			value = f"{parent}." + ("base_net_total" if is_value else "total_qty")
			if tree_type == "Project":
				extra_condition += f" AND COALESCE({entity}, '') != ''"

		extra_condition += f" AND {parent}.is_opening = 'No'"
		timestamp = f"TIMESTAMP({parent}.posting_date, COALESCE({parent}.posting_time, '00:00:00'))"
		date_condition = f" AND {parent}.posting_date BETWEEN %(from_date)s AND %(to_date)s"

		return frappe.db.sql(
			f"""
			SELECT {entity} AS entity, {entity_name} AS entity_name,
				{stock_uom} AS stock_uom, {value} AS value_field,
				{timestamp} AS `{self.date_field}`
			FROM {parent}
			{join}
			WHERE {parent}.docstatus = 1
				AND {parent}.company IN %(companies)s
				AND {timestamp} >= %(start)s AND {timestamp} < %(end)s
				{date_condition} {extra_condition} {get_match_cond(doc_type)}
			ORDER BY {entity}
			""",
			{
				"doc_type": doc_type, "companies": self.filters.company,
				"start": self.start, "end": self.end_exclusive,
				"from_date": self.filters.from_date, "to_date": self.filters.to_date,
			},
			as_dict=True,
		)

	def get_period_date_ranges(self):
		if self.filters.range not in ("Minutely", "Hourly", "Daily"):
			return super().get_period_date_ranges()

		if self.filters.range == "Minutely":
			current = self.start
			step = timedelta(minutes=1)
		elif self.filters.range == "Hourly":
			current = self.start.replace(minute=0)
			step = timedelta(hours=1)
		else:
			current = self.start.replace(hour=0, minute=0)
			step = timedelta(days=1)
		max_columns = 1440 if self.filters.range == "Minutely" else 240
		self.periodic_daterange = []
		while current < self.end_exclusive:
			if len(self.periodic_daterange) >= max_columns:
				if self.filters.range == "Minutely":
					frappe.throw(_("Pour afficher chaque minute, choisissez une période de 24 heures maximum, ou regroupez par heure."))
				frappe.throw(_("La période dépasse 240 colonnes. Réduisez-la ou choisissez un regroupement plus large."))
			self.periodic_daterange.append(current)
			current += step

	def get_period(self, posting_date):
		if self.filters.range in ("Minutely", "Hourly"):
			# Keep the minute visible instead of repeating a date that truncates chart labels.
			time_format = "%H:%M" if self.filters.range == "Minutely" else "%H:00"
			if self.filters.from_date != self.filters.to_date:
				time_format = "%d/%m/%Y " + time_format
			return posting_date.strftime(time_format)
		if self.filters.range == "Daily":
			return posting_date.strftime("%d/%m/%Y")
		return super().get_period(posting_date)
