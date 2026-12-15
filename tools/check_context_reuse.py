"""Aggregate tool-result repetition in a single offline conversation.

Run without arguments for synthetic data. Never open sessions, invoke tools,
cache responses for reuse, or modify a model request. Bytes are UTF-8 payload
sizes, not tokens or predicted savings. Compare only to the preceding
successful response to the same tool with the same JSON arguments. Menu
comparisons use fresh research or plan turns, without any active connector.
"""
import json

if __package__ in (None, ""):
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.context_reuse import measure


def task_payload(prompt, *, files=(), mode="research"):
    """Hold mode and attachments constant. Simulate the first intent mount without session state."""
    from workbench import research_turn, toolpack_router
    def menu(packs):
        options = {"cacheStable":True, "mode":mode, "toolpacks":packs}
        tools = research_turn.offered(files, options=options)
        schema = json.dumps(tools, ensure_ascii=False)
        return dict(tools=len(tools), schemaBytes=len(schema.encode()),
                    estimatedSchemaTokens=toolpack_router._estimate_text_tokens(schema) if tools else 0)

    baseline = menu([])
    selected = menu(toolpack_router.match_intent_packs(prompt))
    full = menu("all")
    return dict(baseline=baseline, selected=selected, all=full, reportedTokens=None,
                extraBytes=selected["schemaBytes"]-baseline["schemaBytes"],
                deferredBytes=full["schemaBytes"]-selected["schemaBytes"])


def synthetic():
    from hashlib import sha256
    messages = []
    receipt = json.dumps(dict(ok=True, path="series.txt", sourceSha256=sha256(b"sample").hexdigest(),
                              startLine=1, endLine=1, totalLines=1, content="1: sample"))
    tools = [("sciauto_read_file", dict(path="series.txt"), receipt),
             ("sciauto_activate_skill", dict(slug="tables"), "复核表头与单位"),
             ("mcp__fixture__lookup", dict(id="sample"), '{"rows":1}'),
             ("sciauto_call_tool", dict(tool_name="dataset_verify"), '{"ok":true}')]
    for name, args, text in tools:
        for value in (text, text, text + "\n"):
            key = str(len(messages))
            call = dict(type="tool_use", id=key, name=name, input=args)
            result = dict(type="tool_result", tool_use_id=key, content=value)
            messages.extend([dict(role="assistant", content=[call]), dict(role="user", content=[result])])
    return measure(messages) | {"menus":{
        "plain":task_payload("校对说明"),
        "table":task_payload("批量读取", files=[{"name":"series.csv","text":"id,response\n1,2\n"}]),
        "literature":task_payload("综述 引文"),
        "plan":task_payload("综述 引文",mode="plan"),
    }}


if __name__ == "__main__":
    print(json.dumps(synthetic(), indent=2))
