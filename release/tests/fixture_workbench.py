"""Start the installed workbench with a local scripted model for release recovery drills."""
import json
import os
from pathlib import Path
import sys

from frontend import local_server
from workbench import dag_executor, models, research_mcp_server
import local_relay

state=Path("/data/projects/.release-drill")
state.mkdir(exist_ok=True)
model="agy-gemini--gemini-4-carbon-high"


def crash_when_armed(name, code):
    marker=state/("arm-"+name)
    if marker.exists():
        marker.rename(state/("observed-"+name))
        os._exit(code)


def model_response(exe, alias, prompt, schema, cancelled, effort="high"):
    marker=state/"first-read-request"
    with (state/"requests.jsonl").open("a") as f:
        f.write(json.dumps({"model":alias,"bytes":len(prompt.encode())})+"\n")
    if not marker.exists():
        marker.touch()
        return alias,"",[{"name":"sciauto_read_file","input":{"path":"metric.json"}}],32,16,""
    return alias,"Continued the saved calibration. Inspect metric.json before releasing the conclusion.",[],32,20,""


if __name__=="__main__":
    from workbench.services import async_jobs
    def verify_metric(root,args):
        raw=(root/"metric.json").read_bytes()
        import hashlib
        checksum = hashlib.sha256(raw).hexdigest()
        with (state/"metric-executions.jsonl").open("a", encoding="utf8") as log:
            log.write(json.dumps({"sha256": checksum}) + "\n")
        return {"ok":True,"sha256":checksum,"metric":json.loads(raw)["value"]}
    async_jobs.register_runner("release_check_metric",verify_metric)
    archive = Path("/doi-source.json")
    if archive.is_file():
        work = json.loads(archive.read_text(encoding="utf8"))["message"]
        dispatch = research_mcp_server.dispatch_research_mcp_tool

        def offline_response(url, raw=False):
            if url.startswith("https://api.crossref.org/works?"):
                return {"message": {"items": [work], "total-results": 1}}
            raise OSError("Source unavailable in the offline release drill")

        def offline_search(name, arguments=None, **options):
            if name == "paper_search":
                arguments = dict(arguments or {}, sources=["crossref", "openalex"])
                options["fetch_fn"] = offline_response
            return dispatch(name, arguments, **options)

        research_mcp_server.dispatch_research_mcp_tool = offline_search
    gateway,endpoint=models.start_gateway(agy_finder=lambda:"fixture",agy_runner=model_response,
        agy_catalogue=lambda exe:([(model,"Offline fixture","Fixture · 4,096 tokens")],True),
        native_authority=lambda host,exe,mid:exe=="fixture",codex_finder=lambda:None,cc_resolver=lambda:None)
    models.ensure_agy_gateway=lambda:endpoint
    save=dag_executor.save_workflow_state
    def persist(path, workflow):
        if "measure" in workflow.get("done",[]):
            crash_when_armed("dag",74)
        return save(path,workflow)
    dag_executor.save_workflow_state=persist
    wake=local_relay.wake
    def notify(*args):
        crash_when_armed("window",73)
        return wake(*args)
    local_relay.wake=notify
    try:local_server.main()
    finally:
        gateway.shutdown()
        gateway.server_close()
