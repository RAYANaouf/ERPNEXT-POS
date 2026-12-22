import re
import sqlite3
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe

from erpnext.selling.report.sales_analytics import sales_analytics as base
from pos_ar.pos_ar.report.analyse_des_factures_clients import (
	analyse_des_factures_clients as report,
)


class TestDatetimeSalesAnalytics(unittest.TestCase):
	"""Exercise time boundaries and totals using isolated invoices, never real sales."""

	def setUp(self):
		self.db = sqlite3.connect(":memory:")
		self.addCleanup(self.db.close)
		self.db.row_factory = sqlite3.Row
		self.db.create_function("TIMESTAMP", 2, lambda day, time: day + " " + time)
		for doctype in ("Sales Invoice", "Sales Order", "Delivery Note"):
			self.db.execute(f"""CREATE TABLE `tab{doctype}` (
				name TEXT, company TEXT, docstatus INT, posting_date TEXT, posting_time TEXT,
				transaction_date TEXT, creation TEXT, customer TEXT, customer_name TEXT,
				customer_group TEXT, territory TEXT, project TEXT, order_type TEXT,
				base_net_total REAL, total_qty REAL, is_opening TEXT
			)""")
			self.db.execute(f"""CREATE TABLE `tab{doctype} Item` (
				parent TEXT, parenttype TEXT, item_code TEXT, item_name TEXT, item_group TEXT,
				stock_uom TEXT, base_net_amount REAL, stock_qty REAL, qty REAL
			)""")
		for doctype, parent_field in (
			("Customer Group", "parent_customer_group"),
			("Item Group", "parent_item_group"),
			("Territory", "parent_territory"),
		):
			self.db.execute(f"CREATE TABLE `tab{doctype}` (name TEXT, lft INT, rgt INT, {parent_field} TEXT)")
			self.db.execute(f"INSERT INTO `tab{doctype}` VALUES ('Racine', 1, 4, ''), ('Groupe', 2, 3, 'Racine')")
		self.company_doc = SimpleNamespace(check_permission=Mock())
		self.fake_frappe = SimpleNamespace(
			_dict=frappe._dict, db=SimpleNamespace(sql=self.run_sql),
			get_doc=Mock(return_value=self.company_doc), has_permission=Mock(return_value=True),
			PermissionError=frappe.PermissionError, throw=self.throw,
		)
		for patcher in (
			patch.object(report, "frappe", self.fake_frappe),
			patch.object(base, "frappe", self.fake_frappe),
			patch.object(report, "_", lambda value: value),
			patch.object(base, "_", lambda value: value),
			patch.object(report, "get_match_cond", return_value=""),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

	@staticmethod
	def throw(message, exception=frappe.ValidationError):
		raise exception(message)

	def run_sql(self, query, params=None, as_dict=False):
		bindings = {}
		for key, value in (params or {}).items():
			if isinstance(value, (list, tuple)):
				query = query.replace(f"%({key})s", "(" + ",".join(f":{key}_{i}" for i in range(len(value))) + ")")
				bindings.update({f"{key}_{i}": item for i, item in enumerate(value)})
			else:
				bindings[key] = value.isoformat(sep=" ") if isinstance(value, datetime) else str(value)
		query = re.sub(r"%\((\w+)\)s", r":\1", query)
		rows = [frappe._dict(dict(row)) for row in self.db.execute(query, bindings)]
		for row in rows:
			for field in ("posting_date", "creation"):
				if row.get(field):
					row[field] = datetime.fromisoformat(row[field])
		return rows

	def add_sale(self, time, doctype="Sales Invoice", date="2026-12-20", **overrides):
		values = dict(
			name=str(self.db.total_changes), company="Société", docstatus=1, posting_date=date,
			posting_time=time, transaction_date=date, creation=f"{date} {time}", customer="Client",
			customer_name="Nom client", customer_group="Groupe", territory="Groupe", project="Projet",
			order_type="Sales", base_net_total=10, total_qty=2, is_opening="No",
		)
		values.update(overrides)
		self.db.execute(
			f"INSERT INTO `tab{doctype}` ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
			tuple(values.values()),
		)
		self.db.execute(f"INSERT INTO `tab{doctype} Item` VALUES (?, ?, 'Article', 'Nom article', 'Groupe', 'Unité', ?, 6, 2)",
			(values["name"], doctype, values["base_net_total"]))

	def run_report(self, **filters):
		return report.execute({
			"company": "Société", "doc_type": "Sales Invoice",
			"range": "Hourly",
			"from_datetime": "2026-12-20 08:30", "to_datetime": "2026-12-20 17:45",
			**filters,
		})

	def test_both_boundary_minutes_are_included_but_adjacent_minutes_are_not(self):
		for time in ("08:29:59.999999", "08:30:00", "08:30:59.999999", "17:45:59.999999", "17:46:00"):
			self.add_sale(time)
		columns, rows, message, chart, *_ = self.run_report()
		self.assertEqual(rows[0]["total"], 30)
		self.assertEqual(sum(chart["data"]["datasets"][0]["values"]), 30)
		self.assertIn("minute de fin", message)
		self.assertEqual(len(columns), 13)  # customer, name, ten hours, total

	def test_minute_columns_and_chart_separate_sales_within_the_same_hour(self):
		self.add_sale("08:30:00", base_net_total=7)
		self.add_sale("08:30:59.999999", base_net_total=3)
		self.add_sale("08:31:00", base_net_total=20)
		self.add_sale("08:33:59.999999", base_net_total=30)
		self.add_sale("08:34:00", base_net_total=100)
		columns, rows, _, chart, *_ = self.run_report(range="Minutely", to_datetime="2026-12-20 08:33")
		self.assertEqual([column["label"] for column in columns[2:-1]], ["08:30", "08:31", "08:32", "08:33"])
		self.assertEqual([rows[0][column["fieldname"]] for column in columns[2:-1]], [10, 20, 0, 30])
		self.assertEqual(chart["data"]["labels"], ["08:30", "08:31", "08:32", "08:33"])
		self.assertEqual(chart["data"]["datasets"][0]["values"], [10, 20, 0, 30])
		self.assertEqual(rows[0]["total"], 60)

	def test_minute_mode_supports_a_whole_day_and_preserves_distinct_dates(self):
		self.add_sale("00:00:59.999999", base_net_total=2)
		self.add_sale("23:59:59.999999", base_net_total=5)
		columns, rows, _, chart, *_ = self.run_report(
			range="Minutely", from_datetime="2026-12-20 00:00", to_datetime="2026-12-20 23:59",
		)
		self.assertEqual(len(chart["data"]["labels"]), 1440)
		self.assertEqual(chart["data"]["labels"][0], "00:00")
		self.assertEqual(chart["data"]["labels"][-1], "23:59")
		self.assertEqual(rows[0]["total"], 7)
		self.add_sale("00:00:00", date="2026-12-21", base_net_total=11)
		columns, rows, _, chart, *_ = self.run_report(
			range="Minutely", from_datetime="2026-12-20 23:59", to_datetime="2026-12-21 00:00",
		)
		self.assertEqual(chart["data"]["labels"], ["20/12/2026 23:59", "21/12/2026 00:00"])
		self.assertEqual(chart["data"]["datasets"][0]["values"], [5, 11])
		self.assertEqual(len({column["fieldname"] for column in columns}), len(columns))

	def test_default_uses_minutes_and_long_minute_windows_have_a_clear_limit(self):
		self.add_sale("08:31:00")
		result = self.run_report(range=None, to_datetime="2026-12-20 08:32")
		self.assertEqual(result[3]["data"]["labels"], ["08:30", "08:31", "08:32"])
		with self.assertRaisesRegex(frappe.ValidationError, "24 heures"):
			self.run_report(range="Minutely", from_datetime="2026-12-20 00:00", to_datetime="2026-12-21 00:00")

	def test_one_minute_and_cross_midnight_windows(self):
		for time in ("08:30:00", "08:30:59.999999", "08:31:00"):
			self.add_sale(time)
		self.assertEqual(self.run_report(to_datetime="2026-12-20 08:30")[1][0]["total"], 20)
		self.add_sale("23:58:59")
		self.add_sale("23:59:59")
		self.add_sale("00:00:59.999999", date="2026-12-21")
		self.add_sale("00:01:00", date="2026-12-21")
		result = self.run_report(from_datetime="2026-12-20 23:59", to_datetime="2026-12-21 00:00")
		self.assertEqual(result[1][0]["total"], 20)
		self.assertEqual(result[3]["data"]["labels"], ["20/12/2026 23:00", "21/12/2026 00:00"])

	def test_submitted_sales_company_openings_and_returns(self):
		self.add_sale("10:00:00")
		self.add_sale("10:00:00", base_net_total=-3)
		self.add_sale("10:00:00", company="Autre")
		self.add_sale("10:00:00", docstatus=0)
		self.add_sale("10:00:00", docstatus=2)
		self.add_sale("10:00:00", is_opening="Yes")
		for period in ("Minutely", "Hourly", "Daily", "Weekly", "Monthly", "Quarterly"):
			with self.subTest(period=period):
				self.assertEqual(self.run_report(range=period)[1][0]["total"], 7)

	def test_all_groupings_and_stock_vs_transaction_quantities(self):
		self.add_sale("10:00:00")
		for tree in report.TREE_TYPES:
			with self.subTest(tree=tree):
				filters = {"tree_type": tree}
				result = self.run_report(**filters)
				self.assertEqual(result[1][0]["total"], 10)
		self.assertEqual(self.run_report(tree_type="Item", value_quantity="Quantity")[1][0]["total"], 6)
		self.assertEqual(self.run_report(tree_type="Item Group", value_quantity="Quantity")[1][0]["total"], 2)
		self.assertEqual(self.run_report(value_quantity="Quantity")[1][0]["total"], 2)

	def test_invoices_use_posting_time_instead_of_creation(self):
		self.add_sale("10:00:00", creation="2025-01-01 01:00:00")
		self.add_sale("01:00:00", creation="2026-12-20 10:00:00")
		self.assertEqual(self.run_report()[1][0]["total"], 10)

	def test_only_invoices_even_with_stale_order_or_delivery_filters(self):
		self.add_sale("10:00:00")
		self.add_sale("10:00:00", doctype="Sales Order", base_net_total=1000)
		self.add_sale("10:00:00", doctype="Delivery Note", base_net_total=100)
		for stale_type in (None, "Sales Invoice", "Sales Order", "Delivery Note"):
			with self.subTest(stale_type=stale_type):
				result = self.run_report(doc_type=stale_type)
				self.assertEqual(result[1][0]["total"], 10)
				self.assertIn("Factures clients (Sales Invoice)", result[2])

	def test_permissions_are_applied(self):
		self.add_sale("10:00:00", customer="Visible")
		self.add_sale("10:00:00", customer="Masqué")
		report.get_match_cond.return_value = " AND `tabSales Invoice`.customer = 'Visible'"
		self.assertEqual(len(self.run_report()[1]), 1)
		self.company_doc.check_permission.assert_called_with("read")
		self.fake_frappe.has_permission.return_value = False
		with self.assertRaises(frappe.PermissionError):
			self.run_report()

	def test_invalid_windows_and_choices_are_rejected(self):
		for filters in (
			{"from_datetime": ""}, {"to_datetime": "invalid"},
			{"to_datetime": "2026-12-20 08:29"},
			{"tree_type": "Supplier"}, {"range": "unsupported"},
			{"from_datetime": "2026-01-01 00:00"},
			{"company": ["Société"]}, {"tree_type": "Order Type"},
		):
			with self.subTest(filters=filters), self.assertRaises(frappe.ValidationError):
				self.run_report(**filters)


if __name__ == "__main__":
	unittest.main()
