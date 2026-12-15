"""Build an offline, self-testing browser replay of a fresh synthetic results inspection.

Run python -B tools/check_research_browser.py NEW.html, then open NEW.html locally.
Add --revisions to exercise correction, page comparison and undo on the synthetic draft.
Requires existing host Python and Typst runtimes, plus a PDF renderer for --revisions.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

if __package__:
    from .check_research_workflow import ROOT, offline
else:
    from check_research_workflow import ROOT, offline


def review(case, revisions=False):
    from workbench import research_engine
    case.create()
    chart = case.accept(case.chart())
    package = case.desk()["package"]
    body = '= Regression\nSlope = 2.\n#image("chart.svg")\n#pagebreak()\n= Supplement'
    if revisions:
        body += "\n#table(columns: 2, [Slope], [2])"
    case.lib.save_draft(case.pid, case.chat, "typ", 1, dict(source=body, package=package))
    args = dict(kind="typ", rev=2, names=["chart.svg"])
    with patch("local_research.engine", side_effect=research_engine.run_with_host_fallback):
        preview = case.release("paper-preview", **args)["preview"]
    pdf = base64.b64decode(preview["pdf"], validate=True)
    case.assertTrue(pdf.startswith(b"%PDF-"))
    case.assertEqual(hashlib.sha256(pdf).hexdigest(), preview["pdfSha256"])
    case.release("paper-apply", **args, reviewId=preview["reviewId"], pdfSha256=preview["pdfSha256"],
                 claimsChecked=True, claimBindings=[0])
    return chart["id"]


def inspect(case, chart):
    from local_backend import Library
    case.lib = Library(case.home / "projects", [])
    listing = case.lib.lab_resources(case.pid, "r18-front", dict(chat=case.chat, action="workflows-list"))
    graph = case.rpc(workflowRevision=case.revision, verifyFiles=True, includeImpact=True, resultsOnly=True)
    impact = graph["impact"]
    claim, = impact["bindings"]
    case.assertTrue(all(set(node)=={"id","tool"} for node in graph["nodes"]))
    case.assertEqual(impact["pendingNodes"], [])
    case.assertFalse(impact["partial"])
    case.assertEqual((claim["figureId"], claim["versionId"], claim["resultId"]),
                     (chart, case.version, case.result["id"]))
    case.assertEqual(claim["inputs"], {"series.csv": hashlib.sha256(case.src.read_bytes()).hexdigest()})
    case.assertEqual((claim["literal"], claim["after"]), ("2", "3"))
    source = case.release("result", resultId=claim["resultId"])
    case.assertEqual(source["result"]["archiveSha256"], case.result["archiveSha256"])
    case.assertEqual(case.checkpoint.read_bytes(), case.original)
    return dict(listing=listing, graph=graph, source=source, chat=case.chat, project=case.pid)


def revision(case, rev, mode):
    from workbench import research_engine
    options = case.release("revision-options",kind="typ",rev=rev)["options"]
    args = dict(kind="typ",rev=rev,mode=mode,indices=[0] if mode=="correct" else [],
                snapshotSha256=options["snapshotSha256"])
    with patch("local_research.engine",side_effect=research_engine.run_with_host_fallback):
        preview = case.release("revision-preview",**args)["preview"]
    case.assertEqual(case.desk()["rev"],rev)
    case.assertEqual(preview["beforePdfSha256"],options["beforePdfSha256"])
    saved = case.release("revision-apply",**args,reviewId=preview["reviewId"],
                         pdfSha256=preview["pdfSha256"],claimsChecked=True)["saved"]
    case.assertEqual(saved["rev"],rev+1)
    return preview


def render_pair(case, preview):
    result = {}
    for side in ("beforePdf","pdf"):
        pdf = preview[side]
        case.assertEqual(hashlib.sha256(base64.b64decode(pdf)).hexdigest(),preview[side+"Sha256"])
        pages = []
        for n in (1,2):
            args = dict(action="render-pdf-pages",pdfBase64=pdf,firstPage=n,dpi=120,maxPages=1)
            reply = case.lib.lab_resources(case.pid,"r18-front",args)
            case.assertEqual((reply["pageCount"],len(reply["pages"])),(2,1))
            pages.extend(reply["pages"])
        result[side] = pages
    return result


def check_revisions(case):
    from local_backend import Library
    old = case.desk()
    updated = revision(case,3,"correct")
    case.assertEqual(case.desk()["source"],old["source"].replace("Slope = 2.","Slope = 3."))
    case.lib = Library(case.home/"projects",[])
    impact = case.rpc(workflowRevision=case.revision,verifyFiles=True,includeImpact=True,resultsOnly=True)["impact"]
    case.assertTrue(impact["bindings"][0]["corrected"])
    case.assertEqual(impact["manuscripts"][0]["numericReview"],dict(unlinked=1,partial=False))
    restored = revision(case,4,"undo")
    case.assertEqual(restored["beforePdf"],updated["pdf"])
    case.assertEqual(case.desk()["source"],old["source"])
    case.assertEqual(case.desk()["package"],old["package"])
    case.assertEqual(case.checkpoint.read_bytes(),case.original)
    return render_pair(case,updated)


def sample_tables(case):
    """Record both actual engines for the two-column regression fixture."""
    def query(keys, temporary=False):
        return case.call("semantic", resultId=case.result["id"], path="means.csv",
                         keys=keys, temporaryIndex=temporary)["table"]
    header = query(None)
    if header["columns"] != ["x", "y"]:
        raise AssertionError("Unexpected sample schema")
    header["canTrack"] = False  # No live RPCs in this static replay.
    tables = dict(header=header, memory={}, temporary={})
    for identity, other in (("x","y"), ("y","x")):
        for fields in ({}, {"group":other}, {"time":other}):
            keys = dict(id=identity, **fields)
            tag = "|".join(keys.get(role,"") for role in ("id","group","time"))
            for mode in ("memory","temporary"):
                table = query(keys, mode=="temporary")
                if table["status"] != "compared" or table["keys"] != keys:
                    raise AssertionError("Sample mapping did not round-trip")
                tables[mode][tag] = table
    return tables


def assets(directory):
    import local_assets
    with patch.dict(os.environ, SCIAUTO_BUILD_CACHE=directory, SCIAUTO_UI_MODE="open",
                    SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR=""):
        folder = local_assets.build() / "assets"
    modules = {}

    def load(name):
        if name not in modules:
            modules[name] = None
            script = (folder / name).read_text("utf8")
            script = re.sub(r"""(['"])\./(sciauto-[\w-]+\.m?js)\1""", dependency, script)
            modules[name] = "data:text/javascript;base64," + base64.b64encode(script.encode()).decode("ascii")

    def dependency(match):
        load(match[2])
        return match[1] + "sciauto/" + match[2] + match[1]

    load("sciauto-open-workspaces-research-results.js")
    styles = ["sciauto-open-shell.css", "sciauto-theme.css"]
    css = "\n".join((folder / name).read_text("utf8") for name in styles)
    return css, json.dumps(dict(imports={"sciauto/"+k:v for k,v in modules.items()}))


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; script-src 'unsafe-inline' data:">
<title>SCIAuto · 科研成果离线复验</title>
<style>__CSS__</style><script type="importmap">__MODULES__</script>
<body style="max-width:920px;margin:auto;padding:16px">
<p>合成项目 · 只读回放 · <output id="status">正在检查…</output></p><main id="research-replay"></main>
<section hidden id="revision" style="margin:24px 0;padding-top:16px;border-top:1px solid #90909060">
<h2 style="font-weight:600">整篇论文的修订对照</h2>
<p style="font-size:13px;margin:8px 0">第 3 版斜率为 2，第 4 版经确认改为 3，第 5 版撤销了这次修改。下方对照第 3 版与第 4 版，可按页查看。</p>
<div id="comparison"></div></section>
<script type="module">
import {n as react,createRoot} from "sciauto/sciauto-jsx-runtime.js";
import {ResearchResults} from "sciauto/sciauto-open-workspaces-research-results.js";
import {PdfComparison} from "sciauto/sciauto-open-workspaces-research-pdf-compare.js";
const receipt=__REPLIES__, {listing,graph,source,chat,project}=receipt;
const status=document.querySelector("#status"),root=document.querySelector("#research-replay");
const ensure=(ok,name)=>{if(!ok)throw Error(name)};
async function request(op,p){
  const a=p.args;
  ensure(op==="lab-resources" && p.op==="r18-front" && project===p.project && a.chat===chat,"会话不符");
  if(a.action==="workflows-list")return listing;
  ensure(a.workflowId===graph.workflowId && a.workflowRevision===graph.workflowRevision,"流程版本不符");
  if(a.action==="workflow-topology" && a.verifyFiles && a.includeImpact && a.resultsOnly)return graph;
  if(a.action==="workflow-recompute-semantic" && a.resultId===source.result.id && a.path==="means.csv"){
    const choices=receipt.tables[a.temporaryIndex?"temporary":"memory"];
    const table=a.keys?choices[["id","group","time"].map(k=>a.keys[k]||"").join("|")]:receipt.tables.header;
    ensure(table,"当前组合无回放数据");
    return {workflowId:graph.workflowId,workflowRevision:graph.workflowRevision,resultId:a.resultId,table};
  }
  ensure(a.action==="workflow-recompute-result" && a.versionId===source.source.versionId &&
    a.resultId===source.result.id && !a.download,"仅回放核验与来源对比");
  return source;
}
async function click(label,area=root){
  for(let frame=0;frame<120;frame++){
    await new Promise(requestAnimationFrame);
    const button=[...area.querySelectorAll("button")].find(b=>!b.disabled && b.textContent.trim()===label);
    if(button){button.click();await new Promise(requestAnimationFrame);return}
  }
  throw Error("未找到 "+label);
}
async function comparePages(pages){
  document.getElementById("revision").hidden=false;
  const panel=document.getElementById("comparison");
  const renderPage=async(side,n)=>({pageCount:2,pages:[pages[side][n-1]]});
  createRoot(panel).render(react().createElement(PdfComparison,{before:"beforePdf",after:"pdf",renderPage}));
  await click("定位变化页",panel);
  for(let frame=0;frame<240;frame++){
    if(panel.innerText.includes("已连续核对至第 2 页"))break;
    await new Promise(requestAnimationFrame);
  }
  ensure(panel.innerText.includes("第 1 页 · 渲染不同") && panel.innerText.includes("渲染一致"),"论文变化页定位异常");
}
async function check(){
  createRoot(root).render(react().createElement(ResearchResults,{project:{id:project},session:{id:chat},
    request,open:id=>{status.textContent="只读回放 · 原流程 "+id}}));
  await click("核对本页成果");
  await click("unrelated.csv");
  ensure(!root.innerText.includes("chart.svg"),"旁支误关联");
  await click("series.csv");
  ensure(root.innerText.includes("main.typ"),"输入未关联到正文");
  await click("展开引用链");
  const trace=root.querySelector('[aria-label="声明引用链"]')?.innerText || "";
  ensure(["series.csv","means.csv","chart.svg","→"].every(x=>trace.includes(x)) &&
    !trace.includes("unrelated.csv"),"声明引用链丢失或混入了无关文件");
  await click("收起引用链");
  await click("按论文查看");
  ensure(root.innerText.includes("1 处数值差异"),"正文差异未提示");
  await click("查看数值来源");
  await click("统一坐标");
  ensure(root.querySelectorAll('svg[aria-label*="统一坐标辅助图"]').length===2,"坐标对照不完整");
  ensure(root.innerText.includes("series.csv") && root.innerText.includes("Python 3."),"执行来源缺失");
  await click("恢复原坐标");
  ensure(root.scrollHeight<=root.clientHeight+1,"来源对比没有完整展开");
  await click("返回科研成果");
  ensure(root.innerText.includes("稿中 2") && root.innerText.includes("采用时 3"),"返回后丢失差异");
  await click("按数据查看");
  ensure([...root.querySelectorAll("button")].some(b=>b.textContent.trim()==="series.csv" &&
    b.getAttribute("aria-pressed")==="true"),"返回后文件筛选丢失");
  if(receipt.revision){
    ensure(root.innerText.includes("1 处候选数字未关联"),"未关联的表格数字缺少提示");
    await comparePages(receipt.revision);
  }
  status.textContent="通过 · 文件引用链、保留原筛选、论文追溯、执行记录和统一坐标"+(receipt.revision?"、修订对照与撤销":"");
}
check().catch(err=>{status.textContent="失败 · "+err.message});
</script></body></html>"""


def build(revisions=False):
    from frontend.tests.test_workflow_publication import Publication
    case = Publication()
    try:
        case.setUp()
        data = inspect(case, review(case,revisions))
        data["tables"] = sample_tables(case)
        if revisions:
            data["revision"] = check_revisions(case)
        replies = json.dumps(data, allow_nan=False).replace("<", r"\u003c")
        with tempfile.TemporaryDirectory() as cache:
            css, modules = assets(cache)
        return PAGE.replace("__CSS__", css).replace("__MODULES__", modules).replace("__REPLIES__", replies)
    finally:
        case.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revisions",action="store_true",help="Include correction, undo and rendered pages")
    options = parser.parse_args()
    path = options.output
    if path.suffix.lower() != ".html" or path.exists() or not path.parent.is_dir():
        parser.error("Choose a new .html file in an existing directory.")
    sys.path[:0] = [str(ROOT), str(ROOT/"frontend"), str(ROOT/"frontend/tests")]
    sys.addaudithook(offline)
    with patch("workbench.runtime_paths._inspect_local_image_id", return_value=None):
        page = build(options.revisions)
    with path.open("x", encoding="utf8") as out:
        out.write(page)
    print("Backend verified. Open the replay and check its displayed result:", path.resolve())


if __name__ == "__main__":
    main()
