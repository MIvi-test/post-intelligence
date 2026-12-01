import base64
from unittest import TestCase

from backend.database import Database
from demo.portfolio_import import FIELDS, import_measures, preview, read_file


def upload(data):
    return {"name": "measures.csv", "content_base64": base64.b64encode(data.encode()).decode()}


class Cursor:
    def __init__(self, rows): self.rows = rows
    def fetchall(self): return self.rows


class Connection:
    def __init__(self, rows=()): self.rows = rows
    def execute(self, *_): return Cursor(self.rows)


class PortfolioImportTest(TestCase):
    def test_preview_repeat_and_conflict(self):
        file = upload(",".join(FIELDS) + "\nA,123,Лампы,electricity,100,30\n")
        offices = [{"code": "123", "id": "office", "resources": ["electricity"]}]
        payload = {"file": file, "mapping": dict(zip(FIELDS, FIELDS))}
        self.assertEqual(preview(Connection(), "u", offices, payload)["rows"][0]["state"], "new")
        existing = {"external_id": "A", "office_id": "office", "title": "Лампы", "resource": "electricity", "capex_rub": "100.00", "annual_net_savings_rub": "30.00"}
        self.assertEqual(preview(Connection([existing]), "u", offices, payload)["rows"][0]["state"], "unchanged")
        existing["title"] = "Другая мера"
        self.assertFalse(preview(Connection([existing]), "u", offices, payload)["ready"])

    def test_gross_opex_and_legacy_provenance(self):
        offices = [{"code": "123", "id": "office", "resources": ["electricity"]}]
        fields = ("external_id", "office_code", "title", "resource", "capex_rub", "annual_gross_savings_rub", "annual_incremental_opex_rub", "annual_net_savings_rub")
        payload = {"file": upload(",".join(fields) + "\nA,123,Лампы,electricity,100,50,20,30\n"),
                   "mapping": dict(zip(fields, fields)), "source_id": "batch-1"}
        row = preview(Connection(), "u", offices, payload)["rows"][0]
        self.assertEqual(row["values"]["annual_net_savings_rub"], "30.00")
        self.assertEqual(row["values"]["estimation_method"], "gross_minus_opex")
        payload["file"] = upload(",".join(fields) + "\nA,123,Лампы,electricity,100,50,20,29\n")
        self.assertIn("annual_net_savings_rub", preview(Connection(), "u", offices, payload)["rows"][0]["errors"])
        legacy = {"file": upload(",".join(FIELDS) + "\nA,123,Лампы,electricity,100,30\n"), "mapping": dict(zip(FIELDS, FIELDS))}
        values = preview(Connection(), "u", offices, legacy)["rows"][0]["values"]
        self.assertEqual(values["annual_net_savings_rub"], "30.00")
        self.assertEqual(values["estimation_method"], "legacy_net_only")
        self.assertIsNone(values["annual_gross_savings_rub"])
        self.assertIsNone(values["annual_incremental_opex_rub"])

    def test_duplicates_and_office_scope(self):
        row = "A,123,Лампы,electricity,100,30\n"
        result = preview(Connection(), "u", [], {"file": upload(",".join(FIELDS) + "\n" + row * 2), "mapping": dict(zip(FIELDS, FIELDS))})
        self.assertFalse(result["ready"])
        self.assertIn("office_code", result["rows"][0]["errors"])
        self.assertIn("external_id", result["rows"][1]["errors"])

    def test_invalid_xlsx_is_a_validation_error(self):
        with self.assertRaises(ValueError):
            read_file({"name": "bad.xlsx", "content_base64": base64.b64encode(b"bad").decode()})

    def test_confirm_repeat_and_conflict_in_database(self):
        database = Database().temporary()
        self.addCleanup(database.drop)
        with database.connect() as connection:
            connection.execute("""CREATE TABLE portfolio_measure (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                owner text NOT NULL, office_id text NOT NULL, title text NOT NULL, resource text NOT NULL,
                capex_rub numeric(14,2) NOT NULL, annual_net_savings_rub numeric(14,2) NOT NULL)""")
        offices = [{"code": "123", "id": "office", "resources": ["electricity"]}]
        payload = {"file": upload(",".join(FIELDS) + "\nA,123,Лампы,electricity,100,30\n"), "mapping": dict(zip(FIELDS, FIELDS))}
        self.assertEqual(import_measures(database, "user", offices, payload, True)["imported"], 1)
        self.assertEqual(import_measures(database, "user", offices, payload, True)["imported"], 0)
        fields = ("external_id", "office_code", "title", "resource", "capex_rub", "annual_gross_savings_rub", "annual_incremental_opex_rub")
        new_payload = {"file": upload(",".join(fields) + "\nB,123,Новая,electricity,100,50,20\n"),
                       "mapping": dict(zip(fields, fields)), "source_id": "batch-1"}
        self.assertEqual(import_measures(database, "user", offices, new_payload, True)["imported"], 1)
        self.assertEqual(import_measures(database, "user", offices, new_payload, True)["imported"], 0)
        with database.connect() as connection:
            rows = connection.execute("SELECT annual_net_savings_rub, annual_gross_savings_rub, annual_incremental_opex_rub, estimation_method, source_id FROM portfolio_measure ORDER BY id").fetchall()
        self.assertEqual(str(rows[0]["annual_net_savings_rub"]), "30.00")
        self.assertIsNone(rows[0]["annual_gross_savings_rub"])
        self.assertEqual(rows[0]["estimation_method"], "legacy_net_only")
        self.assertEqual(str(rows[1]["annual_net_savings_rub"]), "30.00")
        self.assertEqual(str(rows[1]["annual_incremental_opex_rub"]), "20.00")
        self.assertEqual(rows[1]["source_id"], "batch-1")
        payload["file"] = upload(",".join(FIELDS) + "\nA,123,Другая,electricity,100,30\n")
        self.assertEqual(import_measures(database, "user", offices, payload)["rows"][0]["state"], "conflict")
        with self.assertRaises(ValueError): import_measures(database, "user", offices, payload, True)
        with database.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) AS n FROM portfolio_measure").fetchone()["n"], 2)
