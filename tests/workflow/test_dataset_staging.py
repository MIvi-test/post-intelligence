import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from psycopg import sql

from backend.database import Database
from scripts.stage_demo_archive import stage


class DatasetStagingTests(TestCase):
    def test_conflict_and_copy_failure_preserve_previous_release(self):
        db = Database(schema="pei_stage_" + uuid4().hex)
        self.addCleanup(self.drop_schema, db)
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "v1.zip"
            self.write_archive(archive, "original")
            with patch("scripts.stage_demo_archive.audit", return_value=self.report("original")):
                self.assertEqual(stage(db, archive)["status"], "staged")
                self.assertEqual(stage(db, archive)["status"], "unchanged")
                self.write_archive(archive, "original", value="changed")
                with self.assertRaisesRegex(ValueError, "другой контрольной суммой"):
                    stage(db, archive)

            self.write_archive(archive, "failed")
            with patch("scripts.stage_demo_archive.audit", return_value=self.report("failed")), patch(
                "scripts.stage_demo_archive.rows", side_effect=self.interrupted_copy,
            ):
                with self.assertRaisesRegex(OSError, "COPY interrupted"):
                    stage(db, archive)

            with db.connect() as connection:
                releases = connection.execute("SELECT dataset_id FROM staged_release").fetchall()
                facts = connection.execute("SELECT dataset_id, payload FROM staged_fact").fetchall()
            self.assertEqual(releases, [{"dataset_id": "original"}])
            self.assertEqual(facts, [{"dataset_id": "original", "payload": {"id": "test", "value": "source"}}])

    @staticmethod
    def report(dataset_id):
        # Archive content and FK validation are exercised by audit_demo_archive on v1.
        return {"dataset_id": dataset_id, "schema_version": 1,
                "tables": {"fixture.csv": {"unresolved_references": {}}}}

    @staticmethod
    def write_archive(path, dataset_id, value="source"):
        with ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"dataset_id": dataset_id, "dataset_schema_version": 1}))
            archive.writestr("fixture.csv", f"id,value\ntest,{value}\n")

    @staticmethod
    def interrupted_copy(*_):
        yield {"id": "partial", "value": "first row"}
        raise OSError("COPY interrupted")

    @staticmethod
    def drop_schema(db):
        with db.connect() as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(db.schema)))
