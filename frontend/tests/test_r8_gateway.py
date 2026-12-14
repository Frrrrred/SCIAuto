"""R8 gateway behavioral tests under CC Switch unified routing: canonical model matching, reviewer selection, and bare-relay 403 block."""
import pathlib as _sciauto_pathlib
import sys as _sciauto_sys

_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import REPO_ROOT as _REPO_PATH  # noqa: E402

from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import MagicMock, patch

ROOT = _REPO_PATH
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sciauto import route_policy
from sciauto.catalog import PublishedModel
from sciauto.messages import canonical_model, models_match
from workbench import models, telemetry, wire


def _post_gateway(endpoint, body_obj):
    with models.Manager().connect(endpoint) as owner, socket.create_connection(("127.0.0.1", owner.port), timeout=10) as sock:
        owner.check_peer(sock.getsockname()[1])
        sock.sendall(wire.packet_for(owner.port, body_obj, owner=owner)[0])
        chunks = []
        while True:
            part = sock.recv(8192)
            if not part:
                break
            chunks.append(part)
    joined = b"".join(chunks)
    head, _, payload = joined.partition(b"\r\n\r\n")
    status = int(head.splitlines()[0].split()[1])
    return status, payload


class TestR8MultiHostGateway(unittest.TestCase):
    def setUp(self):
        telemetry.reset_all()
        route_policy.register_ccswitch_models(())

    def test_canonical_model_supports_ccswitch_codex_and_agy_prefixes(self):
        self.assertEqual(canonical_model("ccs-claude-openai--gpt-6.1-sol"), "gpt-6.1-sol")
        self.assertEqual(canonical_model("ccs-claude-a6api--claude-opus-5-5[1m]"), "claude-opus-5-5")
        self.assertTrue(models_match("gpt-6.1-sol-20260901", "ccs-claude-openai--gpt-6.1-sol"))
        self.assertTrue(models_match("gemini-4-carbon-high", "agy-gemini--gemini-4-carbon-high"))

    def test_recommend_reviewer_model_locks_to_carbon_high_and_rejects_unverified_a6api(self):
        cat_with_carbon = models.Catalogue(
            endpoint=models.Endpoint(str(Path(sys.executable).resolve()), "a" * 64, 12345),
            process=(1, 1),
            items=(
                PublishedModel("ccs-claude--claude-opus-5-5", "Claude Opus 5.5", "1M"),
                PublishedModel("ccs-claude-openai--gpt-6.1-sol", "GPT-6.1 Sol", "272K"),
                PublishedModel("agy-gemini--gemini-4-carbon-high", "Gemini 4 Carbon High", "1M"),
                PublishedModel("ccs-claude-a6api--claude-sonnet", "Unverified A6API Relay", "200K"),
            ),
        )
        self.assertEqual(models.recommend_reviewer_model(cat_with_carbon), "agy-gemini--gemini-4-carbon-high")

        cat_only_unverified_a6 = models.Catalogue(
            endpoint=cat_with_carbon.endpoint,
            process=(1, 1),
            items=(PublishedModel("ccs-claude-a6api--claude-opus", "Unverified A6API Paid", "200K"),),
        )
        self.assertIsNone(models.recommend_reviewer_model(cat_only_unverified_a6))
        self.assertIsNone(models.recommend_model(cat_only_unverified_a6))

    def test_display_name_only_unverified_a6api_relay_is_filtered_and_blocked_403(self):
        fake_cc = models.Endpoint(str(Path(sys.executable).resolve()), "c" * 64, 15999)
        fake_items = [
            PublishedModel("ccs-custom--clean-model", "GPT-6 Luna (Non-Relay)", "200K"),
            PublishedModel("ccs-custom--stealth-paid", "Claude Opus (A6API Paid Relay)", "200K"),
        ]
        mgr_cm = MagicMock()
        mgr_cm.__enter__.return_value = MagicMock()
        mgr_cm.__exit__.return_value = False
        srv, ep = models.start_gateway(cc_resolver=lambda: fake_cc, route_authority=lambda *_: True)
        try:
            with patch("workbench.models.WindowsManager", return_value=mgr_cm), patch(
                "workbench.models.fetch_catalog", return_value=fake_items
            ):
                st_m, _raw_m = _post_gateway(ep, {"model": "ccs-custom--stealth-paid", "messages": [{"role": "user", "content": "hi"}]})
                self.assertEqual(st_m, 403)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
