"""Reviewer policy, image configuration and observable dispatches under CC Switch unified routing."""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from sciauto.catalog import PublishedModel
from workbench import models, parallel_subagents, telemetry
import local_images


class DynamicRoutes(unittest.TestCase):
    def test_reviewer_follows_available_quality_pool_and_named_withdrawal(self):
        opus = "ccs-claude--claude-opus-5-5"
        gem = models.DEFAULT_REVIEWER_MODEL_ID

        def catalogue(ids):
            return models.Catalogue(None, (), tuple(PublishedModel(i, i) for i in ids))

        for role in ("stats-reviewer", "literature-reviewer", "figure-reviewer", "repro-reviewer", "manuscript-reviewer"):
            self.assertEqual(parallel_subagents.select_subagent_model(role, opus, catalogue([opus, gem])), gem)
            self.assertEqual(parallel_subagents.select_subagent_model(role, opus, catalogue([opus])), opus)
            with self.assertRaises(PermissionError):
                parallel_subagents.select_subagent_model(role, opus, catalogue([opus]), requested_model=gem)
            with self.assertRaises(PermissionError):
                parallel_subagents.select_subagent_model(role, opus, catalogue(["ccs-gemini--gemini-4-neon-low"]))

    def test_observed_dispatch_pool_follows_adapter(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        telemetry.record_dispatch("cc_switch", "ccs-claude-openai--gpt-6.2-sol")
        telemetry.record_dispatch("antigravity", "open-science")
        telemetry.record_gateway_round(host="antigravity", model="open-science", input_tokens=7, output_tokens=2)
        snap = telemetry.quota_ledger_snapshot()
        self.assertEqual(snap["pools"]["cc_switch"]["dispatchAttempts"], 1)
        self.assertEqual(snap["pools"]["cc_switch"]["rounds"], 0)
        self.assertEqual(snap["pools"]["agy_other"]["usedTokens"], 9)
        self.assertEqual(snap["pools"]["agy_gemini"]["usedTokens"], 0)
        self.assertEqual(snap["a6apiCount"], 0)

    def test_image_status_and_send_recheck_identity(self):
        manager = SimpleNamespace(image_route_authority=lambda origin, model, kind, rev: rev == "first" and kind == "vault")
        lib = SimpleNamespace(manager=manager)
        conn = MagicMock()
        with patch.dict(local_images.os.environ, {"SCIAUTO_IMAGES_API_KEY": ""}), patch.object(
            local_images, "_saved_provider", return_value=None
        ), patch("sciauto.image_credentials.revision", return_value="first") as revision, patch.object(
            local_images.local_openai_images, "read", return_value="fixture-key"
        ) as key, patch.object(local_images.local_openai_images, "connection", return_value=conn):
            status = local_images.provider_status(lib)["providerStatus"]
            self.assertEqual((status["source"], status["dispatchStatus"]), ("vault", "admitted"))
            key.assert_not_called()

            def rotate(send):
                revision.return_value = "second"
                send()

            with self.assertRaises(PermissionError):
                local_images.request_image(manager, None, {"model": local_images.MODEL, "prompt": "fixture", "n": 1}, rotate, library=lib)
            conn.request.assert_not_called()
            self.assertEqual(local_images.provider_status(lib)["providerStatus"]["dispatchStatus"], "unverified")
