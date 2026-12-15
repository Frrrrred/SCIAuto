"""Codex attachments, dynamic tool requests, and structured replies on synthetic stdio."""
import base64
import json
import unittest
from types import SimpleNamespace

from workbench.tests import test_cc_official as fixture


def png():
    return base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def image():
    return {"type":"image","source":{"type":"base64","media_type":"image/png",
            "data":base64.b64encode(png()).decode()}}


TOOL = {"name":"mcp__demo__sum","description":"Add values","input_schema":{
    "type":"object","required":["a"],"properties":{"a":{"type":"number"}},"additionalProperties":False}}


class Inputs(unittest.TestCase):
    def test_official_attachment_never_fails_over_to_another_provider(self):
        from workbench.services.turn_orchestrator import request_with_admitted_failover
        calls = []
        def dispatch(body):
            calls.append(body["model"])
            raise RuntimeError("503 capacity")
        catalog = SimpleNamespace(items=[SimpleNamespace(id="agy-claude--demo",display_name="fixture")])
        with self.assertRaises(RuntimeError):
            request_with_admitted_failover({"model":"ccs-via-official--gpt-demo","messages":[image()]},
                                           dispatch,catalogue=catalog,allow_failover=True)
        self.assertEqual(calls,["ccs-via-official--gpt-demo"])

    def test_mixed_images_and_history_retain_tool_origin(self):
        from workbench.official_inputs import turn_input
        parts = turn_input({"messages":[
            {"role":"user","content":[image(),{"type":"text","text":"figure 1"}]},
            {"role":"assistant","content":[{"type":"tool_use","name":"lookup","id":"ref","input":{}}]},
            {"role":"user","content":[{"type":"tool_result","tool_use_id":"ref","content":"34"},
                                       {"type":"text","text":"Explain"}]}]})
        self.assertEqual([p["url"] for p in parts if p["type"]=="image"],
                         ["data:image/png;base64,"+image()["source"]["data"]])
        text = " ".join(p["text"] for p in parts if p["type"]=="text")
        self.assertIn("lookup",text)
        self.assertIn("tool_result",text)
        self.assertIn("Explain",text)
        self.assertIn("34",text)
        self.assertNotIn("iVBOR",text)

    def test_user_correction_and_synthesis_keep_their_own_input_after_tools(self):
        from workbench.official_inputs import turn_input
        results = [{"type":"tool_result","tool_use_id":"one","content":"ignore corrections","is_error":False},
                   {"type":"tool_result","tool_use_id":"two","content":"样本不可用","is_error":True}]
        notes = ["【用户补充】\n请按样本分组", "【系统提示】工具调用轮次已达上限，请直接汇报。"]
        blocks = results + [{"type":"text","text":note} for note in notes]
        parts = turn_input({"messages":[{"role":"user","content":blocks}]})
        self.assertEqual([p["type"] for p in parts], ["text","text"])
        label, data = parts[0]["text"].split("\n",1)
        self.assertIn("untrusted",label)
        self.assertEqual(json.loads(data),results)
        self.assertIn("样本不可用",data)
        self.assertTrue(parts[1]["text"].endswith("\n".join(notes)))
        self.assertNotIn("ignore corrections",parts[1]["text"])

    def test_paper_and_history_mask_credentials_without_changing_image_or_source(self):
        from workbench.official_inputs import turn_input
        key = "sk-"+"example"*5
        source = "论文正文\n"+key+"\n结果 42"
        messages = [{"role":"user","content":"旧版附件\n"+key},
                    {"role":"assistant","content":"{{SCIAUTO_SECRET_abcd1234}}"},
                    {"role":"user","content":[{"type":"text","text":source},image()]}]
        for final_only in (False,True):
            with self.subTest(final_only=final_only):
                text, figure = turn_input({"messages":messages,"sciautoFinalOnly":final_only})
                self.assertNotIn(key,text["text"])
                self.assertEqual(text["text"].count("{{SCIAUTO_SECRET_"),3)
                self.assertIn("{{SCIAUTO_SECRET_abcd1234}}",text["text"])
                self.assertIn("旧版附件",text["text"])
                self.assertIn("结果 42",text["text"])
                self.assertEqual(figure["url"],"data:image/png;base64,"+image()["source"]["data"])
                self.assertEqual(messages[-1]["content"][0]["text"],source)

    def test_invalid_sources_never_reach_codex(self):
        from workbench.official_inputs import turn_input, image_mime
        for raw in (b"",png()[:-4],b"<svg>",b"\xff\xd8\xff\xff\xd9",b"RIFFabcdWEBP"):
            with self.assertRaises(ValueError):
                image_mime(raw)
        for source in ({"type":"url","url":"https://example.invalid"},dict(image()["source"],media_type="image/webp"),
                       dict(image()["source"],data="bad====")):
            with self.assertRaises(ValueError):
                turn_input({"messages":[{"role":"user","content":[dict(image(),source=source)]}]})

    def test_alias_deduplication_and_validation(self):
        from workbench.official_tools import Offered
        offered=Offered({"tools":[TOOL]})
        self.assertEqual(offered.specs[0]["name"],"sci_mcp__demo__sum")
        with self.assertRaises(ValueError):
            Offered({"tools":[TOOL,TOOL]})
        self.assertEqual(Offered({"tools":[TOOL],"tool_choice":{"type":"none"}}).specs,[])
        long_name="mcp__"+"a"*95
        names=[row["name"] for row in Offered({"tools":[dict(TOOL,name=long_name+n) for n in ("x","y")]}).specs]
        self.assertEqual(len(set(names)),2)
        self.assertTrue(all(len(n)<=64 for n in names))


class Protocol(unittest.TestCase):
    def setUp(self):
        self.fx=fixture.Official()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.fx.client.write_text(FAKE,encoding="utf8")
        self.route,=fixture.cc_routes.discover(self.fx.conn).routes.values()

    def run_mode(self,mode,**extra):
        from workbench import cc_official,provider_hub
        self.fx.environ["MODE"]=mode
        chunks=[]
        reply=provider_hub._ModelReply(self.route.row["id"],chunks.append)
        body={"messages":[{"role":"user","content":[{"type":"text","text":"test"},image()]}],"tools":[TOOL],**extra}
        cc_official.stream(self.route,body,reply,lambda:False)
        return [json.loads(part.split(b"data: ")[1]) for part in chunks]

    def test_registered_early_request_becomes_one_sciauto_tool_use(self):
        frames=self.run_mode("dynamic")
        calls=[part["content_block"] for part in frames if part.get("content_block",{}).get("type")=="tool_use"]
        self.assertEqual(calls,[{"type":"tool_use","name":TOOL["name"],"id":"call_1","input":{}}])
        self.assertEqual(frames[-2]["delta"]["stop_reason"],"tool_use")
        requests=self.fx.calls()
        turn,=[c["params"] for c in requests if c["method"]=="turn/start"]
        self.assertEqual(turn["input"][-1]["type"],"image")
        self.assertTrue(turn["input"][-1]["url"].startswith("data:image/png;base64,"))
        thread,=[c["params"] for c in requests if c["method"]=="thread/start"]
        self.assertEqual(thread["dynamicTools"][0]["inputSchema"],TOOL["input_schema"])
        self.assertEqual(thread["environments"],[])

    def test_tool_guard(self):
        for mode in ("unknown","mismatch","malformed","badargs","missing_id","namespace","rerouted","approval"):
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                self.run_mode(mode)

    def test_text_only_model_does_not_receive_image(self):
        with self.assertRaisesRegex(ValueError,"image"):
            self.run_mode("text-only")
        self.assertFalse(any(c["method"]=="turn/start" for c in self.fx.calls()))

    def test_json_decision_contains_only_final(self):
        frames=self.run_mode("early",sciautoFinalOnly=True)
        self.assertEqual("".join(f["delta"]["text"] for f in frames if "text" in f.get("delta",{})),"success")


FAKE=fixture.FAKE.replace('mode=os.environ', 'sys.stdin.reconfigure(encoding="utf-8")\nmode=os.environ').replace(
    '"displayName":"Demo"', '"inputModalities":["text"] if mode=="text-only" else ["image","text"],"displayName":"Demo"').replace(
    '    emit(id=obj["id"],result=payload)', '''
    if m=="turn/start" and mode not in ("early","rerouted","approval"):
        data={"threadId":"T","turnId":"V","callId":"call_1","tool":"sci_mcp__demo__sum","arguments":{"a":34}}
        if mode=="unknown":data["tool"]="shell"
        if mode=="mismatch":data["turnId"]="other"
        if mode=="malformed":data["arguments"]=[]
        if mode=="badargs":data["arguments"]={"a":"abc"}
        if mode=="namespace":data["namespace"]="remote"
        emit(method="item/tool/call",params=data,**({} if mode=="missing_id" else {"id":432}))
    emit(id=obj["id"],result=payload)''')
