"""Dedicated host management and dispatch of the optional Harness runtime."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch, Mock

from sciauto import messages
from sciauto.contracts import DomainError
from workbench import provider_hub, host_pair, models, wire

FORM = dict(name="Harness", protocol="deepseek_harness", baseUrl="https://api.deepseek.com/v1",
            models=[{"slug":"deepseek-v4-flash"}],apiKey="dedicated-synthetic-only",inFailoverQueue=True)


class Channel(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hub = provider_hub.ProviderHub(cc_home=self.root/"no-cc", credentials_dir=self.root/"credentials")

    def test_missing_driver_and_url_blocked_before_any_external_call(self):
        with patch.object(provider_hub,"_http_json_get") as get:
            for url in ("https://example.invalid/v1","http://127.0.0.1:3080"):
                with self.assertRaises(DomainError):
                    self.hub.probe_provider(dict(FORM,baseUrl=url))
            with patch("workbench.dsh_channel.available",return_value=False):
                for action in (self.hub.probe_provider,self.hub.save_provider):
                    with self.assertRaisesRegex(DomainError,"dsh"):
                        action(FORM)
            get.assert_not_called()

    def test_pair_restricts_management_to_its_own_protocol(self):
        direct=self.hub.save_provider(dict(FORM,protocol="openai_compatible"))["provider"]
        from workbench.dsh_channel import manage
        with patch("workbench.dsh_channel.available",return_value=True):
            for op in ("delete","toggle","save","probe"):
                with self.assertRaises(DomainError):
                    manage(self.hub,op,dict(FORM,id=direct["id"]))
            self.assertTrue(self.hub.owns_model("hub-"+direct["id"]+"--deepseek-v4-flash"))

    def test_text_through_paired_gateway_and_driver(self):
        from workbench import dsh_client
        from workbench.dsh_channel import manage
        self.enterContext(patch("workbench.dsh_channel.available",return_value=True))
        pid=manage(self.hub,"save",FORM)["provider"]["id"]
        host,endpoint=models.start_gateway(provider_hub=self.hub)
        self.addCleanup(host.server_close)
        self.addCleanup(host.shutdown)
        srv=self.enterContext(host_pair.managed_pair_server(endpoint,self.root/"pair",provider_hub=self.hub))
        Thread(target=srv.serve_forever,args=(.02,),daemon=True).start()
        self.addCleanup(srv.shutdown)
        client=host_pair.HostPair(self.root/"pair",host="127.0.0.1")
        container,endpoint=models.start_gateway(host_pair=client)
        self.addCleanup(container.server_close)
        self.addCleanup(container.shutdown)
        manager=models.Manager()
        chosen=next(m for m in manager.catalogue(endpoint).items if m.id=="hub-"+pid+"--deepseek-v4-flash")
        chunks=[]
        with patch.object(dsh_client,"_command",return_value=["synthetic"]), \
                patch.object(dsh_client,"_run",return_value="cohort mean 3") as driver, manager.connect(endpoint) as owner:
            reason,_=wire.streaming(owner,models.message_body(chosen,[{"role":"user","content":"measure"}]),
                chosen,lambda w:w(),messages.Round(),lambda i,t:chunks.append(t),lambda:None,usage={})
        self.assertEqual((reason,"".join(chunks)),("end_turn","cohort mean 3"))
        driver.assert_called_once()
        self.assertEqual(driver.call_args.args[2:4],("deepseek-v4-flash",FORM["apiKey"]))
        self.assertIn("measure",driver.call_args.args[4])

    def test_no_tool_or_image_downgrade(self):
        from workbench.dsh_channel import infer
        with patch("workbench.dsh_channel.available",return_value=True), patch("workbench.dsh_client.stream") as run:
            for block in ("image","tool_result"):
                with self.assertRaisesRegex(ValueError,"纯文本"):
                    infer("deepseek-v4-pro","fake",{"messages":[{"role":"user","content":[{"type":block}]}]},Mock(),lambda:False)
            run.assert_not_called()

    def test_no_fallback_into_another_account(self):
        from workbench.services.turn_orchestrator import select_admitted_failover_models
        catalog = Mock(items=[Mock(id="agy-gemini--demo",display_name="demo")])
        self.assertEqual(select_admitted_failover_models("hub-scidsh-"+"1"*32+"--deepseek-v4-pro",catalog),[])

    def test_paired_lifecycle_and_no_cross_provider_fallback(self):
        with patch("workbench.dsh_channel.available",return_value=True), host_pair.managed_pair_server(
                None,self.root/"pair",provider_hub=self.hub) as srv:
            Thread(target=srv.serve_forever,args=(.02,),daemon=True).start()
            try:
                client=host_pair.HostPair(self.root/"pair",host="127.0.0.1")
                res=client.host_providers_action("dsh_save",FORM)
                self.assertNotIn(FORM["apiKey"],str(res))
                pid=res["provider"]["id"]
                self.assertTrue(pid.startswith("scidsh-"))
                self.assertFalse(res["provider"]["inFailoverQueue"])
                self.hub.save_provider(dict(FORM,name="Other",protocol="openai_compatible"))
                mid="hub-"+pid+"--deepseek-v4-flash"
                self.assertEqual(len(self.hub._resolve_provider_candidates(mid)),1)
                with patch("workbench.dsh_channel.infer") as infer:
                    self.hub.stream_messages({"model":mid,"messages":[{"role":"user","content":"hi"}]},Mock())
                    infer.assert_called_once()
                client.host_providers_action("dsh_toggle",dict(id=pid,enabled=False))
                self.assertFalse(self.hub.owns_model(mid))
                self.assertEqual(client.host_providers_action("dsh_delete",dict(id=pid))["deleted"],pid)
            finally:
                srv.shutdown()
