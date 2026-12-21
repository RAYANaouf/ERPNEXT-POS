import re
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe

from pos_ar.pos_ar.report.articles_manquants_au_magasin import (
	articles_manquants_au_magasin as report,
)


class TestArticlesManquantsAuMagasin(unittest.TestCase):
	"""Run the report SQL against isolated data without touching the site's stock."""

	def setUp(self):
		self.db = sqlite3.connect(":memory:")
		self.addCleanup(self.db.close)
		self.db.row_factory = sqlite3.Row
		self.db.executescript("""
			CREATE TABLE `tabItem` (
				name TEXT PRIMARY KEY, item_code TEXT, item_group TEXT,
				disabled INTEGER, is_stock_item INTEGER, has_variants INTEGER
			);
			CREATE TABLE `tabBin` (item_code TEXT, warehouse TEXT, actual_qty REAL);
			CREATE TABLE `tabItem Group` (name TEXT, lft INTEGER, rgt INTEGER);
			INSERT INTO `tabItem Group` VALUES ('Verres', 1, 4), ('Enfant', 2, 3), ('Autre', 5, 6);
			CREATE TABLE `tabSales Invoice` (name TEXT PRIMARY KEY, docstatus INTEGER, is_return INTEGER);
			CREATE TABLE `tabSales Invoice Item` (parent TEXT, item_code TEXT, warehouse TEXT, qty REAL);
			CREATE TABLE `tabPOS Invoice` (
				name TEXT PRIMARY KEY, docstatus INTEGER, is_return INTEGER, consolidated_invoice TEXT
			);
			CREATE TABLE `tabPOS Invoice Item` (parent TEXT, item_code TEXT, warehouse TEXT, qty REAL);
		""")
		self.docs = {
			("Warehouse", name): SimpleNamespace(
				disabled=0, is_group=0, company="Optilens", check_permission=Mock()
			)
			for name in ("Magasin", "Source")
		}
		self.docs[("Item Group", "Verres")] = SimpleNamespace(lft=1, rgt=4, check_permission=Mock())
		self.fake_frappe = SimpleNamespace(
			_dict=frappe._dict,
			db=SimpleNamespace(sql=self.run_sql),
			get_doc=lambda doctype, name: self.docs[(doctype, name)],
			throw=Mock(side_effect=frappe.ValidationError),
		)
		for patcher in (
			patch.object(report, "frappe", self.fake_frappe),
			patch.object(report, "_", lambda message: message),
			patch.object(report, "get_match_cond", return_value=""),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

	def run_sql(self, query, params, as_dict=False):
		query = re.sub(r"%\((\w+)\)s", r":\1", query)
		return [dict(row) for row in self.db.execute(query, params).fetchall()]

	def add_item(self, code, store_qty=None, source_qty=5, source="Source", **fields):
		self.db.execute(
			"INSERT INTO `tabItem` VALUES (?, ?, ?, ?, ?, ?)",
			(code, code, fields.get("group", "Verres"), fields.get("disabled", 0),
			 fields.get("is_stock_item", 1), fields.get("has_variants", 0)),
		)
		self.db.execute("INSERT INTO `tabBin` VALUES (?, ?, ?)", (code, source, source_qty))
		if store_qty is not None:
			self.db.execute("INSERT INTO `tabBin` VALUES (?, 'Magasin', ?)", (code, store_qty))

	def run_report(self, **filters):
		return report.execute({"store_warehouse": "Magasin", "source_warehouse": "Source", **filters})

	def add_sale(self, code, warehouse="Magasin", docstatus=1, is_return=0, qty=1, pos=False,
		consolidated_invoice=None):
		doctype = "POS Invoice" if pos else "Sales Invoice"
		name = f"SALE-{self.db.execute(f'SELECT COUNT(*) FROM `tab{doctype}`').fetchone()[0]}"
		if pos:
			self.db.execute(
				"INSERT INTO `tabPOS Invoice` VALUES (?, ?, ?, ?)",
				(name, docstatus, is_return, consolidated_invoice),
			)
		else:
			self.db.execute("INSERT INTO `tabSales Invoice` VALUES (?, ?, ?)", (name, docstatus, is_return))
		self.db.execute(f"INSERT INTO `tab{doctype} Item` VALUES (?, ?, ?, ?)", (name, code, warehouse, qty))

	def test_zero_stock_and_never_stocked_are_both_included(self):
		self.add_item("JAMAIS-EU", source_qty=12)
		self.add_item("ZERO", store_qty=0, source_qty=8)
		_, rows = self.run_report()
		self.assertEqual(rows, [
			{"item_code": "JAMAIS-EU", "store_qty": 0, "source_qty": 12, "sales_status": "Jamais vendu"},
			{"item_code": "ZERO", "store_qty": 0, "source_qty": 8, "sales_status": "Jamais vendu"},
		])

	def test_nonpositive_store_stock_and_positive_source_stock(self):
		for code, store_qty, source_qty in (
			("POSITIF", 1, 5), ("PETIT-POSITIF", 0.001, 5),
			("NEGATIF", -1, 5), ("PETIT-NEGATIF", -0.001, 5),
			("SOURCE-ZERO", 0, 0), ("SOURCE-NEGATIVE", 0, -2), ("OK", 0, 0.001),
		):
			self.add_item(code, store_qty=store_qty, source_qty=source_qty)
		self.assertEqual(self.run_report()[1], [
			{"item_code": "NEGATIF", "store_qty": -1, "source_qty": 5, "sales_status": "Jamais vendu"},
			{"item_code": "OK", "store_qty": 0, "source_qty": 0.001, "sales_status": "Jamais vendu"},
			{"item_code": "PETIT-NEGATIF", "store_qty": -0.001, "source_qty": 5, "sales_status": "Jamais vendu"},
		])

	def test_other_warehouses_are_excluded(self):
		self.add_item("AILLEURS", source="Non sélectionné", source_qty=100)
		self.add_item("CHOISI", source_qty=3)
		self.db.execute("INSERT INTO `tabBin` VALUES ('CHOISI', 'Non sélectionné', 100)")
		self.assertEqual(self.run_report()[1], [
			{"item_code": "CHOISI", "store_qty": 0, "source_qty": 3, "sales_status": "Jamais vendu"}
		])

	def test_disabled_services_and_templates_are_excluded(self):
		self.add_item("DESACTIVE", disabled=1)
		self.add_item("SERVICE", is_stock_item=0)
		self.add_item("MODELE", has_variants=1)
		self.assertEqual(self.run_report()[1], [])

	def test_group_includes_children_and_code_search_uses_code(self):
		self.add_item("VERRE-001", group="Enfant")
		self.add_item("VERRE-002", group="Autre")
		self.add_item("DIFFERENT")
		self.assertEqual(
			[r["item_code"] for r in self.run_report(item_group="Verres", item_code="VERRE")[1]],
			["VERRE-001"],
		)

	def test_all_matching_items_are_returned_without_a_100_item_limit(self):
		for index in range(125):
			self.add_item(f"ARTICLE-{index:03d}")
		self.assertEqual(len(self.run_report()[1]), 125)

	def test_only_code_quantities_and_sales_status_are_exposed(self):
		columns, _ = self.run_report()
		self.assertEqual(
			[col["fieldname"] for col in columns], ["item_code", "store_qty", "source_qty", "sales_status"]
		)
		self.assertEqual(columns[0]["fieldtype"], "Data")

	def test_invalid_warehouse_choices_are_rejected(self):
		for filters in ({"store_warehouse": ""}, {"source_warehouse": "Magasin"}):
			with self.subTest(filters=filters), self.assertRaises(frappe.ValidationError):
				self.run_report(**filters)
		for field, value in (("disabled", 1), ("is_group", 1)):
			warehouse = self.docs[("Warehouse", "Source")]
			previous = getattr(warehouse, field)
			setattr(warehouse, field, value)
			with self.subTest(field=field), self.assertRaises(frappe.ValidationError):
				self.run_report()
			setattr(warehouse, field, previous)

	def test_authorized_warehouses_can_belong_to_different_companies(self):
		self.docs[("Warehouse", "Source")].company = "Autre société"
		self.add_item("AUTRE-SOCIETE", source_qty=4)
		self.assertEqual(
			self.run_report()[1], [
				{"item_code": "AUTRE-SOCIETE", "store_qty": 0, "source_qty": 4, "sales_status": "Jamais vendu"}
			]
		)

	def test_sales_status_is_based_on_submitted_sales_in_the_selected_store(self):
		self.add_item("DEJA-VENDU", store_qty=-2)
		self.add_item("JAMAIS-VENDU")
		self.add_item("AUTRE-MAGASIN")
		self.add_sale("DEJA-VENDU")
		self.add_sale("AUTRE-MAGASIN", warehouse="Source")
		rows = {row["item_code"]: row for row in self.run_report()[1]}
		self.assertEqual(rows["DEJA-VENDU"]["sales_status"], "Déjà vendu")
		self.assertEqual(rows["DEJA-VENDU"]["store_qty"], -2)
		self.assertEqual(rows["JAMAIS-VENDU"]["sales_status"], "Jamais vendu")
		self.assertEqual(rows["AUTRE-MAGASIN"]["sales_status"], "Jamais vendu")

	def test_pos_sales_count_before_and_after_consolidation_without_duplicate_rows(self):
		for code in ("POS-OUVERT", "POS-CONSOLIDE", "DEUX-SOURCES"):
			self.add_item(code)
			self.add_sale(code, pos=True, consolidated_invoice=None if code == "POS-OUVERT" else "MERGE")
		self.add_sale("DEUX-SOURCES")
		rows = self.run_report()[1]
		self.assertEqual(len(rows), 3)
		self.assertTrue(all(row["sales_status"] == "Déjà vendu" for row in rows))

	def test_drafts_cancellations_returns_and_nonpositive_sale_lines_do_not_count(self):
		for pos in (False, True):
			for label, fields in (
				("BROUILLON", {"docstatus": 0}), ("ANNULE", {"docstatus": 2}),
				("RETOUR", {"is_return": 1}), ("QTY-ZERO", {"qty": 0}),
				("QTY-NEGATIVE", {"qty": -1}), ("AUTRE", {"warehouse": "Source"}),
			):
				code = f"{pos}-{label}"
				self.add_item(code)
				self.add_sale(code, pos=pos, **fields)
		self.assertTrue(all(row["sales_status"] == "Jamais vendu" for row in self.run_report()[1]))

	def test_a_return_does_not_erase_the_fact_that_the_item_was_previously_sold(self):
		self.add_item("VENDU-PUIS-RETOURNE")
		self.add_sale("VENDU-PUIS-RETOURNE")
		self.add_sale("VENDU-PUIS-RETOURNE", is_return=1, qty=-1)
		self.assertEqual(self.run_report()[1][0]["sales_status"], "Déjà vendu")

	def test_warehouse_and_item_permissions_are_respected(self):
		self.docs[("Warehouse", "Source")].check_permission.side_effect = frappe.PermissionError
		with self.assertRaises(frappe.PermissionError):
			self.run_report()
		self.docs[("Warehouse", "Source")].check_permission.side_effect = None
		self.add_item("CACHE")
		self.add_item("VISIBLE")
		report.get_match_cond.return_value = " AND `tabItem`.item_code != 'CACHE'"
		self.assertEqual([r["item_code"] for r in self.run_report()[1]], ["VISIBLE"])
		for name in ("Magasin", "Source"):
			self.docs[("Warehouse", name)].check_permission.assert_called_with("read")


if __name__ == "__main__":
	unittest.main()
