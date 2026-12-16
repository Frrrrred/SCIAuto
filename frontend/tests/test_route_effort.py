import unittest
from types import SimpleNamespace
from unittest.mock import patch

import local_backend
import local_models
from workbench import models


def catalog(**properties):
    row = SimpleNamespace(id="fixture--orbit", display_name="Orbit", window_label="", **properties)
    return SimpleNamespace(
        endpoint=SimpleNamespace(image="fixture", digest="pin", port=99),
        process="local", items=(row,),
    )


class RouteEffort(unittest.TestCase):
    def test_desktop_can_reopen_a_declared_effort_and_reject_a_stale_one(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from workbench.jobs import Jobs

        root = Path(self.enterContext(TemporaryDirectory()))
        lib = local_backend.Library(root, [], models.Endpoint(str(root/"test.exe"), "b"*64, 15721))
        project = lib.create("合成观测")["id"]
        lib.manager = Mock()
        low = dict(mode="research", effort="low")
        for prefix in ("hub-", "ccs-"):
            with self.subTest(prefix=prefix), patch.object(Jobs, "_request") as provider:
                scope = (project, lib.new_chat(project)["id"])
                model = models.PublishedModel(prefix+"lab--orbit", "Lab", protocol="messages", effort_levels=("low",))
                lib.manager.catalogue.return_value = models.Catalogue(lib.endpoint, (45,3), (model,))
                version = lib.models(*scope)["version"]
                lib.choose(*scope, version, model.id)
                lib.set_options(*scope, version, model.id, low)
                self.assertEqual(lib.conversation(*scope)["options"], low)
                with self.assertRaises(models.ChoiceError):
                    lib.set_options(*scope, version, model.id, dict(low, effort="high"))
                updated = models.PublishedModel(model.id, "Lab", protocol="messages", effort_levels=())
                lib.manager.catalogue.return_value = models.Catalogue(lib.endpoint, (45,3), (updated,))
                current = lib.models(*scope)["version"]
                with self.assertRaises(models.ChoiceError):
                    lib.send_turn(*scope, current, model.id, "d"*32, "合成任务", low, [])
                provider.assert_not_called()

    def test_catalogue_revision_rejects_replaced_protocol_or_effort_contract(self):
        previous = catalog(protocol="openai_responses", effort_levels=("low", "high"))
        revision = local_models.version(previous)
        for change in (dict(protocol="messages", effort_levels=("low", "high")),
                       dict(protocol="openai_responses", effort_levels=("low",)),
                       dict(protocol="openai_responses", effort_levels=())):
            with self.subTest(change=change), self.assertRaises(models.RoutingChanged):
                local_models.published(catalog(**change), revision, "fixture--orbit")
        self.assertEqual(local_models.version(catalog()), local_models.version(catalog(protocol="", effort_levels=None)))

    def test_published_capabilities_survive_draft_and_bound_catalogues(self):
        source = catalog(protocol="openai_responses", effort_levels=("low",))
        library = SimpleNamespace(manager=SimpleNamespace(catalogue=lambda _: source), endpoint=source.endpoint)
        row, = source.items
        recommendations = {k: {"model": row.id} for k in ("balanced", "final_review")}
        spec = dict(defaults={"mode": "quick", "effort": "default"}, supportsEffort=True,
                    effortLevels=["low"], effortReason="Only low")
        with patch.object(models, "effort_capabilities", return_value=spec, create=True) as resolve, \
             patch.object(models, "routing_recommendations", return_value=recommendations):
            for draft in (True, False):
                result = local_backend.Library._routing_catalogue(library, None, draft=draft)
                self.assertEqual(result["capabilities"], {row.id: spec})
                if draft:
                    self.assertEqual(result["items"][0]["effortLevels"], ["low"])
            self.assertEqual(resolve.call_count, 2)
            resolve.assert_called_with(row.id, row)
