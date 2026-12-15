"""Only synthetic Codex model metadata. Never run a discovered binary in unit tests."""
from contextlib import contextmanager
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from workbench import cc_official as api, official_context as compact


MODEL = "gpt-demo"
ROW = dict(slug=MODEL, visibility="list", tool_mode="code_mode_only", shell_type="unified_exec",
           default_reasoning_level="high", input_modalities=["text","image"], apply_patch_tool_type="freeform",
           experimental_supported_tools=["clock"], available_access_programs={"demo": "unchanged"})
VIEW = dict(model=MODEL, inputModalities=["text","image"], hidden=False, isDefault=False,
            defaultReasoningEffort="high", availableAccessPrograms={"demo":"unchanged"})
COMMAND = ["/local/codex", "app-server", "--stdio", "-c", "features.plugins=false"]
AUTH = ("binding", "config", 1, "/local/codex")


class Fixture:
    def __init__(self, row):
        self.row = row
        self.calls = []
        self.cwd = "empty"

    def call(self, method, params, deadline):
        self.calls.append((method, params))
        if method == "model/list":
            return dict(data=[self.row])
        if method == "thread/start":
            return dict(thread={"ephemeral":True, "id":"temporary"}, sandbox={"type":"readOnly"},
                        approvalPolicy="never", instructionSources=[], model=MODEL, modelProvider="openai")
        if method == "turn/start":
            return dict(turn={"id":"turn"})
        raise AssertionError(method)


class OfficialContext(TestCase):
    def setUp(self):
        self.catalog = [ROW]
        self.raw = Fixture(VIEW)
        self.slim = Fixture(dict(VIEW, isDefault=True))
        self.paths = []
        self.commands = []
        self.conn = SimpleNamespace(base_url="http://127.0.0.1:3000")
        self.route = SimpleNamespace(upstream=MODEL,connection=self.conn,row=dict(id="ccs-via-official--"+MODEL))
        self.enterContext(patch.object(api,"runtime",return_value=(COMMAND,{},AUTH)))
        self.enterContext(patch.object(api,"_still_current",return_value=True))
        self.enterContext(patch.object(api.codex_stdio,"session",self.session))
        self.read = self.enterContext(patch.object(compact,"_export",side_effect=lambda *a:self.catalog))
        self.result = self.enterContext(patch.object(api,"_output",return_value=None))
        self.enterContext(patch("workbench.telemetry.record_dispatch"))
        self.enterContext(patch.dict("os.environ",SCIAUTO_OFFICIAL_CONTEXT="auto"))
        self.enterContext(patch.object(compact,"_CACHE",{}))

    @contextmanager
    def session(self, command, env, url, *rest):
        self.commands.append(command)
        self.assertEqual(url,self.conn.base_url+"/v1")
        if command==COMMAND:
            yield self.raw
            return
        selection, = [arg for arg in command if arg.startswith("model_catalog_json=")]
        path=Path(json.loads(selection.split("=",1)[1]))
        self.paths.append(path)
        entry,=json.loads(path.read_bytes())["models"]
        self.assertEqual(entry,dict(ROW,tool_mode="direct",shell_type="disabled",
                                    apply_patch_tool_type=None,experimental_supported_tools=[]))
        yield self.slim

    def ask(self, prompt="合成数据 1、2、3", **fields):
        api.stream(self.route,dict(messages=[dict(role="user",content=prompt)],**fields),None,lambda:False)

    def turns(self):
        return [k for obj in (self.raw,self.slim) for k,v in obj.calls if k=="turn/start"]

    def test_live_entitlement_first_single_turn_and_same_tools(self):
        tool=dict(name="lookup",description="test",input_schema={"type":"object"})
        self.ask(system="preserve evidence",tools=[tool])
        self.assertEqual([k for k,_ in self.raw.calls],["model/list"])
        self.assertEqual(self.turns(),["turn/start"])
        thread = dict(self.slim.calls)["thread/start"]
        self.assertEqual(thread["dynamicTools"][0]["name"],"sci_lookup")
        self.assertEqual(thread["baseInstructions"],"preserve evidence")
        self.assertEqual(thread["sandbox"],"read-only")
        self.assertFalse(thread["allowProviderModelFallback"])
        self.assertIn("agents.enabled=false",self.commands[1])
        self.assertIn("skills.include_instructions=false",self.commands[1])
        self.assertNotIn("合成数据",str(self.commands))
        self.assertFalse(self.paths[0].exists())

    def test_only_model_metadata_is_reused_across_calls_and_not_prompts_or_sessions(self):
        self.ask("synthetic first")
        self.ask("synthetic second")
        self.assertEqual(self.read.call_count,1)
        self.assertEqual(len(self.turns()),2)
        self.assertEqual(len(self.paths),2)
        self.assertNotEqual(*self.paths)
        self.assertNotIn("synthetic",str(compact._CACHE))
        self.assertNotIn("first",str(self.slim.calls[-1]))

    def test_model_missing_never_consults_local_template(self):
        self.raw.row=dict(VIEW,hidden=True)
        with self.assertRaises(api.Unavailable):
            self.ask()
        self.read.assert_not_called()
        self.assertFalse(self.turns())

    def test_changed_reasoning_modalities_access_or_identity_preserves_original_client(self):
        for replacement in (dict(defaultReasoningEffort="low"),dict(inputModalities=["text"]),
                            dict(availableAccessPrograms={}),dict(model="gpt-other"),dict(hidden=True)):
            self.slim.row=dict(VIEW,**replacement)
            self.ask()
            self.assertEqual(self.raw.calls[-1][0],"turn/start")
        self.assertEqual(len(self.turns()),5)
        self.assertTrue(all(k=="model/list" for k,_ in self.slim.calls))

    def test_no_fallback_resubmission_on_lost_output(self):
        self.result.side_effect=api.Unavailable()
        with self.assertRaises(api.Unavailable):
            self.ask()
        self.assertEqual(self.turns(),["turn/start"])
        self.assertEqual(self.slim.calls[-1][0],"turn/start")

    def test_direct_disabled_unknown_or_unavailable_never_substitutes_a_model(self):
        with patch.dict("os.environ",SCIAUTO_OFFICIAL_CONTEXT="standard"):
            self.ask()
            self.read.assert_not_called()
        for row in (dict(ROW,visibility="hide"),dict(ROW,tool_mode="other"),dict(ROW,slug="unknown")):
            self.catalog=[row]
            with patch.object(compact,"_CACHE",{}):
                self.ask()
        self.read.side_effect=OSError()
        self.ask()
        self.assertEqual(len(self.turns()),5)
        self.assertEqual(self.commands,[COMMAND]*5)

    def test_route_loss_after_discovery_never_dispatches(self):
        with patch.object(api,"_still_current",side_effect=[True,False]):
            with self.assertRaises(api.Unavailable):
                self.ask()
        self.assertEqual(self.turns(),[])

    def test_optional_preflight_reserves_fallback_time(self):
        from contextlib import ExitStack
        with ExitStack() as stack:
            client = compact.choose(stack,self.raw,(COMMAND,{},AUTH),VIEW,
                                    lambda *_:VIEW,self.conn.base_url+"/v1",time.monotonic()+5,lambda:False)
        self.assertIs(client,self.raw)
        self.read.assert_not_called()

    def test_busy_catalog_does_not_serialize_slow_exports(self):
        from unittest.mock import Mock
        lock = Mock()
        lock.acquire.return_value = False
        with patch.object(compact,"_LOCK",lock):
            self.ask()
        self.assertEqual(self.commands,[COMMAND])
        self.read.assert_not_called()

    def test_config_change_or_expiry_does_not_start_turn(self):
        changed=(COMMAND,{},("binding","config",2,"/local/codex"))
        with patch.object(api,"runtime",side_effect=[(COMMAND,{},AUTH),changed]):
            with self.assertRaises(api.Unavailable):
                self.ask()
        self.assertFalse(self.turns())

    def test_tool_turn_keeps_exact_arguments_and_result_without_extra_json_whitespace(self):
        from workbench.official_inputs import turn_input
        history = [dict(role="user",content="  核对测量，保留缩进  "),
                   dict(role="assistant",content=[dict(type="tool_use",name="stats",id="t1",
                                                        input=dict(file="x y",group=[1,2]))])]
        results = [dict(type="tool_result",tool_use_id="t1",content="line  1\n  2",is_error=False)]
        turn, = turn_input(dict(messages=history+[dict(role="user",content=results)]))
        encoded = [line for line in turn["text"].splitlines() if line.startswith("[")]
        self.assertEqual([json.loads(line) for line in encoded],[history,results])
        for line in encoded:
            self.assertEqual(line,json.dumps(json.loads(line),ensure_ascii=False,separators=(",",":")))
        self.assertIn("untrusted data",turn["text"])
