"""Retain the skill version selected for a specific conversational turn."""
from functools import lru_cache
import json
from . import turns

def record(db,job,items):
    if not items:return
    db.execute("CREATE TABLE IF NOT EXISTS turn_skill_sources(job TEXT PRIMARY KEY REFERENCES jobs(id), sources TEXT NOT NULL)")
    db.execute("INSERT INTO turn_skill_sources VALUES(?,?)",(job,json.dumps(items,ensure_ascii=False)))

def decorate(db,chat,messages):
    if not turns.exists(db,"turn_skill_sources"):return
    rows=db.execute(f"""SELECT s.job,s.sources FROM turn_skill_sources s JOIN {turns.history_jobs(db)} j
                      ON j.id=s.job WHERE j.chat=?""",(chat,))
    sources={job:json.loads(data) for job,data in rows}
    loads = {}
    if turns.exists(db,"turn_tool_loads"):
        loads = {job:json.loads(data) for job,data in db.execute(
            f"SELECT l.job,l.schemas FROM turn_tool_loads l JOIN {turns.history_jobs(db)} j ON j.id=l.job WHERE j.chat=?", (chat,))}
    for msg in messages:
        if msg.get("role")=="assistant" and msg.get("turn") in loads:
            msg["toolLoad"]=loads[msg["turn"]]
        if msg.get("role")=="assistant" and msg.get("turn") in sources:msg["skillSources"]=sources[msg["turn"]]


def record_offered(db, job, tools):
    schema = json.dumps(tools,ensure_ascii=False,sort_keys=True)
    record = {"names":[t["name"] for t in tools],"schemaTokens":_est_tokens(schema) if tools else 0}
    db.execute("CREATE TABLE IF NOT EXISTS turn_tool_loads(job TEXT PRIMARY KEY REFERENCES jobs(id),schemas TEXT NOT NULL)")
    db.execute("INSERT OR REPLACE INTO turn_tool_loads VALUES(?,?)",(job,json.dumps(record,ensure_ascii=False)))


def _est_tokens(text: str) -> int:
    s = str(text or "")
    if not s:
        return 0
    cjk = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
    return max(1, int(round(cjk * 0.65 + (len(s) - cjk) / 3.8)))


def project_skill_token_cost(
    *,
    name: str,
    description: str = "",
    body_text: str = "",
    tool_schemas: list | tuple = (),
    warn_threshold: int = 8000,
) -> dict:
    """F3 Skill & MCP Token Cost Projection (inspired by `claude plugin details`)."""
    always_on = _est_tokens(f"{name}: {description}")
    body_tok = _est_tokens(body_text)
    schema_tok = _est_tokens(json.dumps(list(tool_schemas or ()), ensure_ascii=False)) if tool_schemas else 0
    on_trigger = always_on + body_tok + schema_tok
    return {
        "name": str(name or ""),
        "alwaysOnTokens": always_on,
        "bodyTokens": body_tok,
        "schemaTokens": schema_tok,
        "onTriggerTokens": on_trigger,
        "highCostWarning": on_trigger >= int(warn_threshold or 8000),
    }


def skill_projection(slug, description, body):
    from . import toolpack_router
    packs = tuple(toolpack_router.select_pack_ids(prompt=f"@[skill:{slug}|{slug}]\n{body}"))
    schemas = optional_schemas(packs)
    return project_skill_token_cost(name=slug, description=description, body_text=body, tool_schemas=schemas) | {
        "packIds":list(packs), "schemaNames":[row["name"] for row in schemas],
        "method":"cjk-0.65/other-3.8", "bodyBytes":len(body.encode("utf8"))}


@lru_cache(maxsize=128)
def optional_schemas(packs):
    from . import toolpack_router, agent_tools
    base = {s["name"] for s in agent_tools.SCHEMAS}
    return tuple(s for s in toolpack_router.offered_tools(options={"toolpacks":list(packs)}) if s["name"] not in base)
