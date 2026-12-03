import tempfile
import unittest
from pathlib import Path

from dota2.access import (
    admin_chat_ids, approve_user, authorized_chat_ids, get_user,
    is_admin, is_authorized, normalize_phone, register_contact,
)


class AccessControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "auth.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_phone_normalization(self):
        self.assertEqual(normalize_phone("+7 (909) 656-65-45"), "+79096566545")
        self.assertEqual(normalize_phone("8 909 656 65 45"), "+79096566545")
        self.assertEqual(normalize_phone("bad"), "")

    def test_bootstrap_admin_requires_matching_phone(self):
        state, user = register_contact(
            100, 100, "+79096566545", "Owner",
            "+79096566545", self.db_path,
        )
        self.assertEqual(state, "ADMIN_BOOTSTRAPPED")
        self.assertEqual(user["role"], "admin")
        self.assertTrue(is_admin("100", self.db_path))
        self.assertEqual(admin_chat_ids(self.db_path), ["100"])

    def test_other_user_requires_admin_approval(self):
        register_contact(100, 100, "+79096566545", "Owner", "+79096566545", self.db_path)
        state, user = register_contact(
            200, 200, "+79990001122", "Applicant",
            "+79096566545", self.db_path,
        )
        self.assertEqual(state, "PENDING")
        self.assertEqual(user["status"], "pending")
        self.assertFalse(is_authorized("200", self.db_path))
        self.assertTrue(approve_user(200, 100, self.db_path))
        self.assertTrue(is_authorized("200", self.db_path))
        self.assertFalse(is_admin("200", self.db_path))
        self.assertEqual(set(authorized_chat_ids(self.db_path)), {"100", "200"})

    def test_admin_phone_mismatch_does_not_grant_admin(self):
        state, _ = register_contact(
            200, 200, "+79990001122", "Applicant",
            "+79096566545", self.db_path,
        )
        self.assertEqual(state, "PENDING")
        self.assertFalse(is_admin("200", self.db_path))

    def test_approved_status_is_sticky(self):
        register_contact(100, 100, "+79096566545", "Owner", "+79096566545", self.db_path)
        register_contact(200, 200, "+79990001122", "Applicant", "+79096566545", self.db_path)
        approve_user(200, 100, self.db_path)
        state, _ = register_contact(
            200, 200, "+79990001122", "Applicant",
            "+79096566545", self.db_path,
        )
        self.assertEqual(state, "ALREADY_APPROVED")


if __name__ == "__main__":
    unittest.main()
