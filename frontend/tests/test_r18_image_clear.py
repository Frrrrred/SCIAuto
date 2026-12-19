"""Synthetic personal image settings. Never consult an installed hub or credential store."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from frontend.tests import _paths  # noqa: F401
from image_slot_test_support import isolated_slots
from local_backend import Library
import local_images as images
import local_image_secrets as settings
from workbench.project import Busy


class ConfirmClear(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(isolated_slots(home))
        self.enterContext(patch.dict(os.environ, SCIAUTO_IMAGES_API_KEY="", SCIAUTO_BLIND_VAULT_DIR=str(home/"blind")))
        self.enterContext(patch("sciauto.image_credentials.revision", return_value=None))
        self.enterContext(patch.object(images, "_resolve_provider_hub", return_value=None))
        self.lib = Library(home/"synthetic", [])
        self.lib.personal_id()
        self.path = self.lib.personal_path / ".sciauto" / "project.sqlite3"

    def call(self, operation, **fields):
        return images.configure_provider(self.lib, operation, fields)

    def save(self, marker):
        return self.call("save", baseUrl="https://images.example", model="lab", apiKey=marker)

    def test_review_is_read_only_and_an_opaque_one_use_guard(self):
        self.save("mock-secret-a")
        before = settings.saved(self.lib)
        with patch.object(settings.slots, "read", side_effect=AssertionError("vault read")):
            review = self.call("prepare-clear")
        self.assertEqual(set(review), {"source", "clearVersion"})
        self.assertEqual(review["source"], "saved")
        self.assertEqual(settings.saved(self.lib), before)
        self.assertNotIn(before["slot_ref"], json.dumps(review))
        self.assertNotIn("mock-secret", json.dumps(review))
        self.assertEqual(self.call("clear", expectedVersion=review["clearVersion"])["source"], "none")
        with self.assertRaises(Busy):
            self.call("clear", expectedVersion=review["clearVersion"])
        with self.assertRaises(Busy):
            self.call("prepare-clear")

    def test_same_endpoint_changed_or_invalid_confirmation_never_clears_new_key(self):
        self.save("synthetic-old")
        marker = self.call("prepare-clear")["clearVersion"]
        self.save("synthetic-new")
        current = settings.saved(self.lib)
        for value in (marker, None, "", [], "unrecognized"):
            with self.subTest(value=value), self.assertRaises((Busy, ValueError)):
                self.call("clear", expectedVersion=value)
            self.assertEqual(settings.saved(self.lib), current)
        with self.assertRaises(ValueError):
            self.call("clear", unknown=True)
        self.assertEqual(self.call("clear")["source"], "none")  # older UI

    def test_legacy_key_only_change_between_review_and_confirmation(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE image_provider_config(id INTEGER PRIMARY KEY,base_url TEXT,model TEXT,api_key TEXT)")
            db.execute("INSERT INTO image_provider_config VALUES(1,'https://images.example','lab','legacy-old')")
        review = self.call("prepare-clear")
        self.assertEqual(review["source"], "migration")
        self.assertNotIn("legacy-old", json.dumps(review))
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("UPDATE image_provider_config SET api_key='legacy-new'")
        with self.assertRaises(Busy):
            self.call("clear", expectedVersion=review["clearVersion"])
        self.assertTrue(self.call("status")["migrationRequired"])
        again = self.call("prepare-clear")["clearVersion"]
        self.assertEqual(self.call("clear", expectedVersion=again)["source"], "none")

    def test_expired_confirmation_preserves_current_record(self):
        self.save("synthetic-a")
        marker = self.call("prepare-clear")["clearVersion"]
        with patch.object(settings, "monotonic", return_value=float("inf")), self.assertRaises(Busy):
            self.call("clear", expectedVersion=marker)
        self.assertEqual(self.call("status")["source"], "saved")

    def test_failed_slot_cleanup_can_be_reviewed_and_retried(self):
        self.save("synthetic-orphan")
        marker = self.call("prepare-clear")["clearVersion"]
        with patch.object(settings.slots, "remove", side_effect=OSError("synthetic unavailable")):
            with self.assertRaises(ValueError):
                self.call("clear", expectedVersion=marker)
        with patch.dict(os.environ, SCIAUTO_IMAGES_API_KEY="synthetic-env"):
            status = self.call("status")
            self.assertTrue(status["cleanupPending"])
            self.assertEqual(status["source"], "env")
            retry = self.call("prepare-clear")
            self.assertEqual(retry["source"], "cleanup")
            result = self.call("clear", expectedVersion=retry["clearVersion"])
            self.assertFalse(result["cleanupPending"])
            self.assertEqual(result["source"], "env")
