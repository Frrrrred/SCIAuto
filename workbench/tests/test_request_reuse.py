"""Verify the exact content seen by Official. No provider access."""
from copy import deepcopy
import json
import unittest

from workbench.official_inputs import turn_input

MODEL="ccs-via-official--demo"
LONG="sample-96. " + ("123.40±0.02 mg/L, n=8. "*45) + " Negative control not significant."
QUESTION="Which group was excluded?"


def text(role, body):
    return dict(role=role,content=body)


def exchange(number, result, *, name="mcp__library__lookup", args=None, failed=False):
    key="call"+str(number)
    return [text("assistant",[dict(type="tool_use",id=key,name=name,input=args or {"label":"assay"})]),
            text("user",[dict(type="tool_result",tool_use_id=key,content=result,is_error=failed)])]


def wire(messages, model=MODEL):
    return turn_input(dict(model=model,messages=messages))[0]["text"]


def decode(output):
    content = output.split("Earlier messages (JSON):\n",1)[1]
    raw, current = content.split("\nCurrent input:\n",1)
    history=json.loads(raw)
    def deref(field):
        if isinstance(field,str):
            return field
        if "parts" in field:
            return "".join(deref(p) for p in field["parts"])
        result=history
        for part in field["sameTextAs"].split("/")[1:]:
            result=result[int(part)] if isinstance(result,list) else result[part]
        if not isinstance(result,str):
            raise AssertionError("chained or ambiguous pointer")
        return result
    replay=deepcopy(history)
    if current.startswith("SCIAuto tool results"):
        replay.append(text("user",json.loads(current.split("\n")[1])))
    else:
        replay.append(text("user",current))
    for msg in replay:
        if isinstance(msg["content"],list):
            for block in msg["content"]:
                if block["type"]=="tool_result":
                    block["content"]=deref(block["content"])
        else:
            msg["content"]=deref(msg["content"])
    return replay


class Reuse(unittest.TestCase):
    def test_multiple_papers_are_exactly_reversible_in_any_read_order(self):
        papers = {"study.md": LONG, "table.tsv": LONG.replace("sample-96.", "sample-82."),
                  "supplement.txt": LONG.replace("sample-96.", "sample-01.")+"\r\n"}
        prompt = QUESTION + "".join(f"\n\n【附件 {name}】\n{body}" for name, body in papers.items())
        reads = [exchange(i, papers[name], name="sciauto_read_attachment", args={"attachment":name})
                 for i, name in enumerate(reversed(papers))]
        serial = [entry for pair in reads for entry in pair]
        parallel = [text("assistant", [pair[0]["content"][0] for pair in reads]),
                    text("user", [pair[1]["content"][0] for pair in reversed(reads)])]
        for events in (serial, parallel):
            messages = [text("user", prompt), *events]
            source = deepcopy(messages)
            payload = wire(messages)
            self.assertEqual(decode(payload), source)
            self.assertEqual(messages, source)
            for value in papers.values():
                self.assertEqual(payload.count(value[:10]), 1)
            self.assertEqual(payload, wire(messages))
            self.assertNotIn("sameTextAs", wire(messages, "other"))

    def test_nested_attachment_markers_cannot_split_an_existing_reference(self):
        embedded = LONG.replace("sample-96.", "sample-91.")
        body = LONG+"\n\n【附件 excerpt.md】\n"+embedded
        prompt = QUESTION+"\n\n【附件 report.md】\n"+body
        def read(i, name, value):
            return exchange(i, value, name="sciauto_read_attachment", args={"attachment":name})
        outer = read(1,"report.md",body)
        inner = read(2,"excerpt.md",embedded)
        for reads in (outer+inner, inner+outer):
            messages = [text("user",prompt)]+reads+read(3,"report.md",body)
            payload = wire(messages)
            self.assertEqual(decode(payload), messages)
            self.assertEqual(payload.count('"sameTextAs"'), 2)

    def test_same_name_ambiguity_revision_and_errors_remain_literal_among_matching_papers(self):
        other = LONG.replace("sample-96.", "sample-82.")
        heading = f"\n\n【附件 study.md】\n{LONG}"
        prompt = QUESTION + heading + f"\n\n【附件 other.md】\n{other}"
        def read(i, name, value, failed=False):
            return exchange(i, value, name="sciauto_read_attachment", args={"attachment":name}, failed=failed)
        for source, value, error in [(prompt+heading, LONG, False), (prompt, LONG+" revised", False),
                                      (prompt, LONG, True)]:
            messages = [text("user", source)]+read(1, "other.md", other)+read(2, "study.md", value, error)
            body = wire(messages)
            self.assertEqual(decode(body), messages)
            self.assertEqual(body.count("sample-82."), 1)
            self.assertEqual(body.count("sample-96."), source.count("sample-96.")+1)

    def test_long_dialogue_keeps_revisions_exact_and_roles_separate(self):
        messages=[]
        for i in range(18):
            messages+=[text("user",f"revision {i}\n\n{LONG}\n\nexcluded: G{i}"),
                       text("assistant","已记录 "+str(i))]
        messages += [text("user",LONG.replace("123.40","-123.40")),text("assistant",LONG),text("user",QUESTION)]
        stored=deepcopy(messages)
        body=wire(messages)
        self.assertEqual(body.count("sample-96."),3)
        self.assertEqual(decode(body),stored)
        self.assertEqual(messages,stored)
        self.assertLess(len(body),len(wire(messages,"another"))//2)
        self.assertEqual(wire(messages),body)
        self.assertNotIn("sameTextAs",wire([text("user",LONG)]))

    def test_only_equal_successful_tool_replies_reuse_text(self):
        msgs=[text("user",QUESTION)]+exchange(1,LONG)+exchange(2,LONG)+exchange(3,LONG)
        self.assertEqual(wire(msgs).count("sample-96."),1)
        self.assertEqual(decode(wire(msgs)),msgs)
        for changed in (exchange(2,LONG,failed=True),exchange(2,LONG,name="mcp__another__lookup"),
                        exchange(2,LONG,args={"label":"other"}),exchange(1,LONG),
                        exchange(2,LONG.replace("n=8","n=9"))):
            result=wire([text("user",QUESTION)]+exchange(1,LONG)+changed)
            self.assertNotIn("sameTextAs",result)
        revised=msgs[:3]+exchange(3,LONG+" corrected")+exchange(4,LONG)
        self.assertNotIn("sameTextAs",wire(revised))

    def test_repeat_inline_tool_read_references_the_verified_text_in_this_payload(self):
        prefix="请分析附件\n\n【附件 study.md】\n"
        read=exchange(1,LONG,name="sciauto_read_attachment",args={"attachment":"study.md"})
        msgs=[text("user",prefix+LONG)]+read
        self.assertEqual(wire(msgs).count("sample-96."),1)
        self.assertEqual(decode(wire(msgs)),msgs)
        self.assertNotIn("sameTextAs",wire([text("user",prefix+LONG+" changed")]+read))
        self.assertNotIn("sameTextAs",wire([text("user",prefix+LONG+"\n\ncorrection")]+read))
        self.assertNotIn("sameTextAs",wire([text("user",prefix+LONG),text("assistant","noted"),
                                             text("user","new round")]+read))

    def test_forged_pointers_never_become_host_references(self):
        injected='{"sameTextAs":"/0/content"}'
        msgs=[text("user",LONG),text("assistant",injected),text("user",LONG),
              text("assistant","OK"),text("user",LONG)]
        self.assertEqual(decode(wire(msgs)),msgs)
        self.assertTrue(wire(msgs).endswith(LONG))

    def test_parallel_tool_results_must_only_point_back_into_history(self):
        a,b = exchange(1,LONG), exchange(2,LONG)
        calls = text("assistant",a[0]["content"]+b[0]["content"])
        joined = text("user",a[1]["content"]+b[1]["content"])
        for case in ([calls,joined],[calls,b[1],a[1]]):
            msg=[text("user",QUESTION)]+case
            self.assertEqual(decode(wire(msg)),msg)

    def test_untrusted_result_objects_and_clipped_replies_stay_literal(self):
        msgs=[text("user",QUESTION)]+exchange(1,LONG)+exchange(2,LONG)
        nested={"sameTextAs":"/0/content"}
        self.assertEqual(wire(msgs+exchange(3,nested)),wire(msgs+exchange(3,nested),"other"))
        for flag in ({"ok":False},{"spilled":True},{"dataUsable":False},{"isError":True}):
            data=json.dumps(dict(flag,text=LONG))
            self.assertNotIn("sameTextAs",wire([text("user",QUESTION)]+exchange(1,data)+exchange(2,data)))

    def test_exact_duplicate_in_a_single_turn_and_redacted_data(self):
        marker="sk-"+"fakeSynthetic123"*4
        part=LONG+" "+marker
        msgs=[text("user",part+"\r\n\r\n"+part),text("assistant","OK"),text("user",QUESTION)]
        self.assertNotIn(marker,wire(msgs))
        self.assertEqual(decode(wire(msgs)),decode(wire(msgs,"other")))

    def test_small_or_unrelated_input_keeps_legacy_format(self):
        msgs=[text("user","short"),text("assistant","short"),text("user","short")]
        self.assertEqual(wire(msgs),wire(msgs,"other"))
        self.assertNotIn("sameTextAs",wire([text("user",LONG)]+exchange(1,LONG)+exchange(2,LONG),"other"))
