"""The researcher's selected effort must survive each protocol boundary."""
import json
import unittest
from unittest.mock import patch

from sciauto import catalog, messages
from workbench import cc_official, host_pair, model_catalog, models, provider_hub, turns, wire
from workbench.tests import test_cc_official as official_fixture
from workbench.tests.test_cc_published_channels import AggregationFixture


UPSTREAM = "ccs-lab/gpt-6.2-sol"
ROUTE = "ccs-via-responses--" + UPSTREAM


def configured(model, level):
    req = models.message_body(model, [{"role":"user", "content":"Check the paired effect."}])
    return turns.configure(req, {"mode":"quick", "effort":level})


def exchange(endpoint, model, level):
    with models.Manager().connect(endpoint) as owner:
        return wire.streaming(owner, configured(model, level), model, lambda send:send(),
            messages.Round(), lambda i,t:None, lambda:None, usage={})[0]


class ProtocolEffort(unittest.TestCase):
    def test_new_unbound_conversation_has_no_explicit_effort(self):
        for model_id in (None, ""):
            with self.subTest(model_id=model_id):
                caps = models.effort_capabilities(model_id)
                self.assertEqual(caps["defaults"], {"mode": "quick", "effort": "default"})
                self.assertFalse(caps["supportsEffort"])
                self.assertEqual(caps["effortLevels"], [])
                with self.assertRaises(models.ChoiceError):
                    turns.validate(model_id, {"mode": "quick", "effort": "high"})

    def test_save_uses_selected_catalogue_before_acknowledging_new_tier(self):
        import sqlite3
        from contextlib import closing
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        db.execute("CREATE TABLE chats(id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO chats VALUES ('c')")
        route = catalog.PublishedModel("ccs-lab--future", "Research", protocol="messages", effort_levels=("low",))
        low = dict(mode="research", effort="low")
        self.assertEqual(turns.validate(route.id, low), low)
        turns.save(db, "c", route.id, low, published=route)
        for replacement in (dict(effort="high", mode="research"), dict(effort="other",mode="research")):
            with self.assertRaises(models.ChoiceError):
                turns.save(db, "c", route.id, replacement, published=route)
        self.assertEqual(turns.settings(db, "c", route.id), low)
        with self.assertRaises(models.ChoiceError):
            turns.save(db, "c", "ccs-other--future", low, published=route)

    def test_new_direct_model_declares_levels_and_rejects_stale_choices(self):
        from tempfile import TemporaryDirectory
        root = self.enterContext(TemporaryDirectory())
        hub = provider_hub.ProviderHub(credentials_dir=root)
        form = dict(id="sample", name="sample", protocol="openai_responses", baseUrl="http://127.0.0.1:17601")
        doc = [{"slug":"orbit", "supported_reasoning_levels":[{"effort":"low"}, {"effort":"private"}]}]
        with patch.object(provider_hub, "_probe_listing", return_value=("openai_responses", doc)):
            result = hub.probe_provider(form)
        hub.save_provider(dict(form, models=result["models"]))
        rows = hub.catalog_rows()
        model, = catalog.parse_catalog(json.dumps({"data": rows}).encode())
        self.assertEqual(models.effort_capabilities(model.id, model)["effortLevels"], ["low"])
        self.assertNotIn("private", str(rows))
        from unittest.mock import Mock
        client = Mock()
        with patch.object(provider_hub, "_open_streaming_post") as post:
            hub.stream_messages(configured(model, "high"), client)
            post.assert_not_called()
            self.assertIn("推理档位", b"".join(c.args[0] for c in client.sendall.call_args_list).decode())

    def test_independent_chat_and_responses_map_explicit_levels_only(self):
        for protocol in ("openai_compatible", "openai_responses"):
            for level in ("low", "high", "default"):
                with self.subTest(protocol=protocol, level=level):
                    model = catalog.PublishedModel("hub-demo--gpt-6.2-sol", "Lab")
                    _, payload = provider_hub._inference_request(
                        "https://example.invalid/v1", protocol, "gpt-6.2-sol", configured(model, level))
                    if protocol == "openai_responses":
                        self.assertNotIn("reasoning_effort", payload)
                        used = payload.get("reasoning", {}).get("effort")
                    else:
                        self.assertNotIn("reasoning", payload)
                        used = payload.get("reasoning_effort")
                    self.assertEqual(used, None if level == "default" else level)
                    self.assertNotIn("output_config", payload)
                    self.assertNotIn("thinking", payload)

    def test_deepseek_tool_call_cannot_silently_drop_explicit_effort(self):
        model = catalog.PublishedModel("hub-demo--deepseek-reasoner", "Demo")
        body = configured(model, "high")
        body["tools"] = [turns.TOOL]
        with self.assertRaisesRegex(ValueError, "推理"):
            provider_hub._inference_request("https://api.deepseek.com/v1", "openai_compatible", "deepseek-reasoner", body)

    def test_unsupported_protocol_and_malformed_level_fail_closed(self):
        model = catalog.PublishedModel("hub-demo--gpt-6.2-sol", "Lab")
        for protocol, level in (("gemini","high"), ("ollama","low"), ("openai_compatible", "max"),
                                ("openai_responses", "custom"), ("openai_responses", {"effort":"low"})):
            with self.subTest(protocol=protocol), self.assertRaises(ValueError):
                provider_hub._inference_request("https://example.invalid", protocol, "lab", configured(model, level))

    def test_model_identity_keeps_channel_and_namespace_separate(self):
        other = "ccs-via-responses--ccs-other/gpt-6.2-sol"
        self.assertEqual(model_catalog.normalize_model_identity(ROUTE), messages.canonical_model(ROUTE))
        self.assertTrue(model_catalog.models_equivalent(ROUTE, other))
        self.assertEqual(models.upstream(catalog.PublishedModel(ROUTE, "Lab")), UPSTREAM)
        for token in (ROUTE, UPSTREAM):
            self.assertTrue(model_catalog._matches_preferred_token(ROUTE, token, allow_downgrade=True))
            self.assertFalse(model_catalog._matches_preferred_token(other, token, allow_downgrade=True))


class WireEffort(AggregationFixture):
    def test_paired_projection_tracks_declared_levels_for_any_model_name(self):
        self.proxy.catalogues["codex"] = {"models":[{"slug":"ccs-lab/future", "supported_reasoning_levels":[
            {"effort":"low"}, {"effort":"high"}, {"effort":"hello-private"}]}]}
        model = next(m for m in self.choices() if "future" in m.id)
        rows = host_pair._rows([model], ["*"])
        restored, = catalog.parse_catalog(json.dumps({"data":rows}).encode())
        caps = models.effort_capabilities(restored.id, restored)
        self.assertEqual(caps["effortLevels"], ["low", "high"])
        self.assertTrue(caps["supportsEffort"])
        self.assertNotIn("hello-private", str(rows))
        self.assertEqual(caps["defaults"]["effort"], "default")
        self.assertTrue(turns.validate(model.id, {"mode":"research", "effort":"low"}))
        self.assertEqual(exchange(self.endpoint, model, "low"), "end_turn")
        self.assertEqual(self.proxy.sent[-1][1]["reasoning"], {"effort":"low"})
        with self.assertRaises(ValueError):
            exchange(self.endpoint, model, "medium")
        self.assertEqual(len(self.proxy.sent), 1)

    def test_cc_switch_chat_and_responses_preserve_selected_route(self):
        for kind in ("responses","chat"):
            self.proxy.catalogues["codex"] = {"models":[{"slug":UPSTREAM,"wire_api":kind}]}
            model = next(m for m in self.choices() if UPSTREAM in m.id)
            for level in ("low","high","default"):
                with self.subTest(kind=kind,level=level):
                    self.assertEqual(exchange(self.endpoint, model, level), "end_turn")
                    payload = self.proxy.sent[-1][1]
                    self.assertEqual(payload["model"], UPSTREAM)
                    value = payload.get("reasoning",{}).get("effort") if kind=="responses" else payload.get("reasoning_effort")
                    self.assertEqual(value, None if level=="default" else level)
            self.assertEqual(models.default_turn_options(model.id)["effort"], "default")
            self.assertNotIn("output_config", models.message_body(model, []))
        self.assertEqual(len(self.proxy.sent), 6)

    def test_model_declaration_overrides_legacy_prefixes(self):
        for declaration in ([], "low", [{"effort":"novel"}]):
            self.proxy.catalogues["codex"] = {"models":[{"slug":UPSTREAM,"supportedReasoningEfforts":declaration}]}
            model = next(m for m in self.choices() if UPSTREAM in m.id)
            caps = models.effort_capabilities(model.id,model)
            self.assertFalse(caps["supportsEffort"])
            self.assertTrue(caps["effortReason"])
            with self.assertRaises(ValueError):
                exchange(self.endpoint,model,"high")
        self.assertFalse(self.proxy.sent)


class OfficialEffort(unittest.TestCase):
    def test_official_turn_start_honours_live_catalog(self):
        fixture = official_fixture.Official("test_default_without_members_streams_through_gateway")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        declared = [{"model":"gpt-demo", "supportedReasoningEfforts":[{"reasoningEffort":"low"}, {"reasoningEffort":"high"}]}]
        with patch.object(cc_official, "_rows", return_value=declared):
            model, = fixture.choices()
            self.assertEqual(models.effort_capabilities(model.id,model)["effortLevels"], ["low","high"])
            for level in ("low", "high", "default"):
                self.assertEqual(exchange(fixture.endpoint,model,level), "end_turn")
            declared[0]["supportedReasoningEfforts"] = [{"reasoningEffort":"low"}]
            with self.assertRaises(ValueError):
                exchange(fixture.endpoint, model, "high")
        sent = [m["params"] for m in fixture.calls() if m["method"]=="turn/start"]
        self.assertEqual([r.get("effort") for r in sent], ["low","high",None])
        self.assertTrue(all(r["model"]=="gpt-demo" for r in sent))
        self.assertFalse(fixture.proxy.sent)
