import hashlib
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone

from backend.database import Database
from demo.access import AccountConflict, AuthStore, DEMO_PASSWORD, DEMO_ROLES, InvalidCredentials


class AuthStoreTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        self.database = Database().temporary()
        self.addCleanup(self.database.drop)

    def open_store(self):
        return closing(AuthStore(self.database, clock=lambda: self.now, session_seconds=60))

    def test_public_bootstrap_is_one_time_and_local_demo_is_rejected(self):
        with closing(AuthStore(self.database, public=True)) as store:
            with self.assertRaisesRegex(ValueError, "PEI_BOOTSTRAP_ADMIN_PASSWORD"):
                store.initialize_public(None)
            password = "separate-stand-account"
            store.initialize_public(password)
            store.initialize_public("another-long-password")
            self.assertEqual(store.lookup(store.login("admin", password)).role, "admin")
            with self.assertRaises(InvalidCredentials):
                store.login("admin", "another-long-password")
        with self.open_store() as store:
            store.seed_demo()
        with closing(AuthStore(self.database, public=True)) as store:
            with self.assertRaisesRegex(ValueError, "демо-учётные записи"):
                store.initialize_public(None)

    def test_demo_seed_is_explicit_and_keeps_scopes(self):
        with self.open_store() as store:
            with self.assertRaises(InvalidCredentials):
                store.login("employee", DEMO_PASSWORD)
            self.assertEqual(store.seed_demo("A", "R01"), 5)
            self.assertEqual(store.seed_demo("B", "R02"), 0)
            roles = {name: store.lookup(store.login(name, DEMO_PASSWORD)) for name in DEMO_ROLES}
            employee = roles["employee"]
            self.assertTrue(employee.can("energy.import", office_id="A", region_id="R01"))
            self.assertFalse(employee.can("energy.import", office_id="B", region_id="R01"))
            self.assertFalse(employee.can("energy.approve", office_id="A", region_id="R01"))
            self.assertTrue(roles["office_manager"].can("energy.approve", office_id="A", region_id="R01"))
            self.assertTrue(roles["operations"].can("operations.verify", office_id="B", region_id="R01"))
            self.assertFalse(roles["operations"].can("operations.verify", office_id="B", region_id="R02"))
            self.assertTrue(roles["regional_manager"].can("registry.create", office_id="B", region_id="R01"))
            self.assertFalse(roles["regional_manager"].can("registry.relocate", office_id="B", region_id="R01"))
            self.assertTrue(roles["admin"].can("access.manage"))
            self.assertTrue(roles["admin"].can("operations.create", office_id="B", region_id="R02"))
            self.assertFalse(employee.can("operations.create", office_id="A", region_id="R01"))
            self.assertFalse(roles["admin"].can("energy.approve", office_id="A", region_id="R01"))

    def test_persisted_sessions_expire_and_logout_revokes_only_the_given_token(self):
        with self.open_store() as store:
            with self.assertRaises(ValueError):
                store.create_user("office-user", "private-demo-password", "employee", region_id="R01")
            store.create_user("office-user", "private-demo-password", "employee", office_id="A")
            with self.assertRaises(AccountConflict):
                store.create_user("office-user", "different-password", "employee", office_id="B")
            with self.assertRaises(InvalidCredentials):
                store.login("office-user", "different-password")
            first = store.login("office-user", "private-demo-password")
            second = store.login("office-user", "private-demo-password")
            self.assertNotEqual(first, second)
            stored = [row["token_digest"] for row in store.db.execute("SELECT token_digest FROM access_session")]
            self.assertIn(hashlib.sha256(first.encode("ascii")).digest(), stored)
            self.assertNotIn(first, stored)

        with self.open_store() as store:
            self.assertEqual(store.lookup(first).office_id, "A")
            store.logout(first)
            self.assertIsNone(store.lookup(first))
            self.assertEqual(store.lookup(second).username, "office-user")
            self.now += timedelta(seconds=60)
            self.assertIsNone(store.lookup(second))
