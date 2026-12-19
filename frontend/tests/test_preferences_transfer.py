"""Only synthetic disposable profiles. No desktop installation, account or live server."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library
from local_desktop_api import bind_desktop_routes
from local_trial import preview_routes
from workbench.project import Busy


def packet(**values):
    return dict(format="sciauto.preferences", schemaVersion=1, values=values)


class PreferencesTransfer(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "test-profiles"
        self.lib = Library(self.root, [])

    def test_route_is_explicit_and_unavailable_to_isolated_trials(self):
        routes = {}
        bind_desktop_routes(routes, self.lib)
        action, fields = routes["/local/import-preferences"]
        self.assertEqual(fields, ("transfer", "version"))
        self.assertEqual(action(packet(sound="bell"), None)["sound"], "bell")
        for path in ("/local/lab-resources", "/local/release-info", "/local/models", "/local/draft-models"):
            routes[path] = (lambda *args: {}, ())
        self.assertNotIn("/local/import-preferences", preview_routes(routes))

    def test_selected_values_persist_together_and_never_change_authorizations(self):
        first = self.lib.set_preference("autoHandoff", True, None)
        before = self.lib.set_preference("locale", "fr", first["version"])
        incoming = packet(sound="chord", notifications=True)
        result = self.lib.import_preferences(incoming, before["version"])
        self.assertEqual(set(result), {"locale", "sound", "notifications", "version"})
        self.assertNotEqual(result["version"], before["version"])
        reopened = Library(self.root, []).preferences()
        self.assertEqual(reopened, before | incoming["values"] | dict(version=result["version"]))
        self.assertEqual(result, self.lib.import_preferences(incoming, result["version"]))

    def test_stale_import_cannot_overwrite_a_concurrent_edit(self):
        before = self.lib.preferences()
        current = self.lib.set_preference("locale", "de", before["version"])
        with self.assertRaises(Busy):
            self.lib.import_preferences(packet(locale="fr", notifications=True), before["version"])
        self.assertEqual(current, self.lib.preferences())

    def test_old_future_unknown_and_mixed_unsafe_fields_never_create_or_partially_write(self):
        before = self.lib.preferences()
        valid = packet(sound="off")
        for payload in (None, [], {}, packet(), valid | {"account": "secret"},
                        valid | {"format": "other"}, valid | {"schemaVersion": True},
                        valid | {"schemaVersion": 0}, valid | {"schemaVersion": 2},
                        valid | {"values": ["locale"]}, packet(sound="off", locale=None),
                        packet(locale="zh-CN", notifications=1), packet(notifications="true"),
                        packet(sound="unknown"), packet(locale="en", autoHandoff=True),
                        packet(sound="bell", hardWatermarkPct=90), packet(folder="private"),
                        packet(locale="fr", token="secret")):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.lib.import_preferences(payload, None)
            self.assertEqual(before, self.lib.preferences())
        self.assertFalse(self.lib.personal_path.exists())
