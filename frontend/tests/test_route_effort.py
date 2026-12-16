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
