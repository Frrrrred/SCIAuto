"""An unknown provider is identified by its published CC Switch route, never a vendor list."""
import json
from unittest.mock import patch

from workbench import cc_routes, cc_switch_client as cc
from workbench.tests.test_cc_published_channels import AggregationFixture


class GenericCatalogue(AggregationFixture):
    def only(self, app):
        self.apps = {app:self.apps[app]}
        self.save()

    def test_unfamiliar_cloud_and_local_models_use_the_announced_protocol_once(self):
        self.only("codex")
        self.proxy.catalogues["codex"] = {"data":[
            {"id":"ccs-nimbus/team/vision:7b","wireApi":"Responses","displayName":"Lab vision"},
            {"slug":"ccs-campus/@new-lab/local+v2","wire_api":"chat-completions"},
            {"slug":"ccs-desk/local:latest","wire_api":"Chat.Completions"},
            {"id":"ccs-other/old","supportedInApi":False},
            {"id":"ccs-private/hidden","visibility":"Hidden"},
            {"id":"future","wireApi":"unknown-service"},
            {"id":"ambiguous","wireApi":"responses","wire_api":"chat"}]}
        items=self.choices()
        expected={"/v1/responses":["ccs-nimbus/team/vision:7b"],
                  "/v1/chat/completions":["ccs-campus/@new-lab/local+v2","ccs-desk/local:latest"]}
        self.assertEqual(len(items),3)
        self.assertIn("Lab vision",items[0].display_name)
        for m in items:
            path, body, _ = self.send(m)
            expected[path].remove(body["model"])
        self.assertFalse(any(expected.values()))
        self.assertEqual(len(self.proxy.sent),3)
        state=self.hub.gateway_status()
        self.assertEqual([r["id"] for r in state["localProxyModels"]],[m.id for m in items])
        self.assertIn("协议",str(state["localProxyIssues"]))
        self.assertNotIn("unknown-service",json.dumps(state))

    def test_messages_hidden_and_wrong_protocol_never_dispatched(self):
        self.only("claude")
        self.proxy.catalogues["claude"]={"data":[
            {"id":"ccs-claude-lab--org/custom-7","wire_api":"messages"},
            {"id":"private","visibility":"hidden"},
            {"id":"off","supported_in_api":False},
            {"id":"wrong","wire_api":"responses"}]}
        chosen,=self.choices()
        self.assertEqual(self.send(chosen)[1]["model"],"ccs-claude-lab--org/custom-7")

    def test_antigravity_chat_variants_keep_their_own_prefix(self):
        self.only("agy")
        self.proxy.catalogues["agy"]={"models":[]}
        self.proxy.catalogues["agy-chat"]={"data":[
            {"id":"ccs-nebula--lab/alpha","wire_api":"chat_completions"},
            {"id":"forbidden","wireApi":"responses"}]}
        chosen,=self.choices()
        path, body, _=self.send(chosen)
        self.assertEqual((path,body["model"]),("/agy/v1/chat/completions","ccs-nebula--lab/alpha"))

    def test_long_routed_id_and_same_label_preserve_exact_upstream(self):
        self.only("codex")
        long_id="ccs-new/"+"x"*504
        self.proxy.catalogues["codex"]={"models":[{"slug":s,"display_name":"Twin"} for s in (long_id,"ccs-two/a")]}
        choices=self.choices()
        self.assertEqual(len(choices),2)
        self.assertTrue(all(len(m.id)<=512 for m in choices))
        self.assertEqual(self.send(choices[0])[1]["model"],long_id)
        self.assertEqual(self.send(choices[1])[1]["model"],"ccs-two/a")

    def test_same_name_rebound_to_another_account_needs_reselection(self):
        self.only("codex")
        stack=self.apps["codex"]["stack"]
        stack.update(members=["private-A","private-B"],keys={"orbit":"private-A","sky":"private-B"})
        self.save()
        selected,=self.choices()
        stack["members"].reverse()
        self.save()
        self.assertEqual(self.choices()[0].route_sha256,selected.route_sha256)
        stack["members"].append("private-C")
        stack["keys"]["lab"]="private-C"
        self.save()
        self.assertEqual(self.choices()[0].route_sha256,selected.route_sha256)
        stack["keys"]={"sky":"private-A","orbit":"private-B"}
        self.save()
        with self.assertRaises((ValueError,PermissionError)):
            self.send(selected)
        self.assertFalse(self.proxy.sent)
        fresh,=self.choices()
        self.assertNotEqual(fresh.route_sha256,selected.route_sha256)
        self.assertNotIn("private-",json.dumps(self.hub.gateway_status()))
        self.assertEqual(self.send(fresh)[1]["model"],"ccs-orbit/Lab-B/next:free")

    def test_official_default_accepts_new_member_alias_only_with_published_binding(self):
        from workbench import cc_official
        self.only("codex")
        raw="ccs-Lab.Cloud/org/deploy+7"
        self.proxy.catalogues["codex"]={"models":[{"slug":raw},{"slug":"ccs-Unknown.Cloud/old"},{"slug":"plain"}]}
        self.apps["codex"]["stack"].update(members=["private-A"],keys={"Lab.Cloud":"private-A"})
        conn=cc._connection_for_app("codex",self.proxy.server_port,self.apps["codex"])
        from dataclasses import replace
        with patch.object(cc_official,"discover",return_value=("ready",())):
            live=cc_routes.discover(replace(conn,official_home=self.home))
        self.assertEqual([r.upstream for r in live.routes.values()],[raw])
        detached=cc_routes.discover(cc.CCSwitchConnection("127.0.0.1",self.proxy.server_port,app_type="codex"))
        self.assertFalse(detached.routes)

    def test_codex_cursor_and_camel_case_metadata(self):
        conn=cc.CCSwitchConnection("127.0.0.1",12345,app_type="codex",stack_enabled=True)
        pages=[{"models":[{"slug":"first","visibility":"hide"}],"nextCursor":"a+b/3"},
               {"models":[{"slug":"research","contextWindow":131072}],"nextCursor":None}]
        with patch.object(cc,"_http_get_models_page",side_effect=[json.dumps(p).encode() for p in pages]) as get:
            cat=cc_routes.discover(conn)
        self.assertEqual([r.upstream for r in cat.routes.values()],["research"])
        self.assertIn("131072",cat.rows[0]["description"])
        self.assertEqual(get.call_args.args[1],"/v1/models?cursor=a%2Bb%2F3")
