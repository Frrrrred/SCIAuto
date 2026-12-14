"""The personal database can outlive several versions of the desktop app."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library
import local_connectors
import local_downloads
import local_host_desktop
import local_subagents


class PersonalStorageCompatibility(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.lib.personal_id()

    def extend(self, table, schema=None):
        with self.lib.profile_scope(None) as (project, _), project.transaction(write=True) as db:
            if schema:
                db.execute(schema)
            db.execute(f"ALTER TABLE {table} ADD COLUMN extra TEXT NOT NULL DEFAULT 'new'")
            db.execute(f"UPDATE {table} SET extra='previous'")

    def assert_preserved(self, table):
        with self.lib.profile_scope(None) as (project, _), project.transaction() as db:
            self.assertEqual(["previous"], [r[0] for r in db.execute(f"SELECT extra FROM {table}")])

    def test_update_singletons_keeps_unrecognized_columns(self):
        appearance = self.lib.set_appearance("light", None)
        folder = local_downloads.update(self.lib, self.root, None)
        initial = local_host_desktop.preferences(self.lib)
        prefs = local_host_desktop.set_preference(self.lib, "notifications", not initial["notifications"], None)
        for table, update in [
            ("appearance", lambda: self.lib.set_appearance("system", appearance["version"])),
            ("download_destination", lambda: local_downloads.update(self.lib, None, folder["version"])),
            ("desktop_preferences", lambda: local_host_desktop.set_preference(
                self.lib, "notifications", not prefs["notifications"], prefs["version"])),
        ]:
            with self.subTest(table=table):
                self.extend(table)
                update()
                self.assert_preserved(table)

    def test_add_connector_and_subagent_with_extra_columns(self):
        self.extend("mcp_connectors", local_connectors.SCHEMA)
        self.extend("subagent_profiles", local_subagents.SCHEMA)
        with self.subTest(table="mcp_connectors"):
            config = dict(type="stdio", command="fixture", args=["offline"])
            entry = self.lib.put_connector(None, None, dict(name="fixture", config=config))
            self.assertEqual([entry], Library(self.root, []).connectors(None)["items"])
        with self.subTest(table="subagent_profiles"):
            fields = dict(name="helper", description="Example", prompt="Check units", skills=[], mcpServers=[])
            agent = self.lib.save_subagent(None, None, None, fields)
            self.assertEqual([agent], Library(self.root, []).subagents(None)["items"])
