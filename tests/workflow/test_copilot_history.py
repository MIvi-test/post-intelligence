from decimal import Decimal
from types import SimpleNamespace

import unittest

from backend.database import Database
from demo.copilot_history import CopilotHistory
from demo.energy_web import REQUEST_ACTOR


class Web:
    def __init__(self, db):
        self.database = db
        self.ids = ["office-a", "office-b"]

    def _require(self, permission):
        assert permission == "energy.read"

    def _scoped_offices(self, permission):
        return [{"id": office_id} for office_id in self.ids]


def actor(name):
    return SimpleNamespace(username=name, role="manager", office_id=None, region_id=None,
                           permissions={"energy.read", "operations.read"})


class CopilotHistoryTest(unittest.TestCase):
  def test_history_persists_and_is_scoped_to_user_and_current_access(self):
      db = Database().temporary()
      try:
          web = Web(db)
          first = CopilotHistory(web)
          token = REQUEST_ACTOR.set(actor("alice"))
          try:
              identity = first.identity()
              first.save({"question": "расход"}, {"value": Decimal("1.25")}, expected_identity=identity)
              assert CopilotHistory(web).list()["entries"][0]["answer"]["value"] == "1.25"
              web.ids = ["office-a"]
              assert first.list()["entries"] == []
              with self.assertRaises(PermissionError):
                  first.save({"question": "расход"}, {}, expected_identity=identity)
              web.ids = ["office-a", "office-b"]
              other = REQUEST_ACTOR.set(actor("bob"))
              try:
                  assert first.list()["entries"] == []
                  first.clear()
              finally:
                  REQUEST_ACTOR.reset(other)
              assert len(first.list()["entries"]) == 1
              first.clear()
              assert first.list()["entries"] == []
          finally:
              REQUEST_ACTOR.reset(token)
      finally:
          db.drop()

if __name__ == "__main__":
    unittest.main()
