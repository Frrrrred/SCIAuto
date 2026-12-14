"""Open the clean edition in the guest installation of ego and capture the restored workbench."""
import runpy
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import sys
import time
from uuid import uuid4
from urllib.parse import urlsplit

def start_browser(executable):
    from contextlib import ExitStack
    helper=runpy.run_path(str(Path(__file__).with_name("local_office_process.py")))
    with ExitStack() as stack:
        job=helper["new_job"](stack)
        process=helper["launch"](stack,job,[str(executable),"--no-first-run","--no-default-browser-check","about:blank"],executable.parent)
        return process,stack.pop_all().close


def visit(root,edition,library,receipts):
    ego=root/"ego"
    cli=next(ego.glob("*/ego-browser.exe"))

    tool=root/"test/local_edition.py"
    cmd=[sys.executable,"-I","-B",str(tool),"--root",str(edition),"launch","--library",str(library),
         "--worker-release",str(library.parent/"worker-offline"),"--no-browser","--managed"]
    smoke = runpy.run_path(str(Path(__file__).with_name("http_smoke.py")))
    private_desktop = smoke["private_desktop"]
    _, close_browser = start_browser(ego/"ego.exe")
    try:
        with private_desktop(cmd) as (desktop, url):
            try:
                if urlsplit(url).hostname!="127.0.0.1" or not urlsplit(url).fragment:
                    raise RuntimeError("Guest desktop launch failed")
                end=time.monotonic()+45
                while time.monotonic()<end:
                    check=subprocess.run([str(cli),"skill"],capture_output=True,timeout=15)
                    if check.returncode==0 and b"end of guide" in (check.stdout+check.stderr):
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError("Guest ego CLI did not become ready")
                script="""
const t=await taskSpace(SPACE_PARAM), p=t.page('p1');
await p.cdp("Page.addScriptToEvaluateOnNewDocument",{source:
  "window.localErrors=[];addEventListener('error',e=>window.localErrors.push({error:String(e.message||e.target?.tagName||'resource'),asset:e.filename?new URL(e.filename,location.href).pathname:null}),true);const orig=window.fetch;window.fetch=async(...args)=>{const r=await orig(...args);const u=new URL(r.url,location.href);if(!r.ok&&u.origin===location.origin&&u.pathname.startsWith('/local/')){window.localErrors.push({route:u.pathname,status:r.status});}return r;};"});
async function capture(path){
  await p.waitForLoadState("domcontentloaded");
  try { return await p.screenshot({path}); }
  catch(error){
    if(!String(error).includes("Page.captureScreenshot"))throw error;
    await p.waitForFunction(()=>document.readyState!=="loading",undefined,{timeout:10000});
    return await p.screenshot({path});
  }
}
await p.goto(URL_PARAM);
try{
  await p.waitForFunction(()=>document.body.innerText.includes("New counts"),undefined,{timeout:25000});
}catch(error){
  const diag=await p.evaluate(()=>({page:location.pathname,ready:document.readyState,body:document.body.innerText.slice(0,140),errors:window.localErrors?.slice(0,4),
    assets:performance.getEntriesByType("resource").filter(r=>r.responseStatus>=400).slice(0,4).map(r=>[new URL(r.name).pathname,r.responseStatus])}));
  throw Error("Guest workbench startup: "+JSON.stringify(diag));
}
const title=await p.title();
if(title!=='SCIAuto')throw Error('Unexpected workbench title');
await capture(SCREEN_PARAM);
const route="/project/"+PROJECT_ID;
await p.goto(new URL(route,URL_PARAM).href);
await p.waitForSelector('button[aria-label="新建会话"]',{timeout:18000});
if(await p.evaluate(()=>location.pathname)!==route)throw Error('Project route differs');
const errors=await p.evaluate(()=>window.localErrors);
await capture(PROJECT_SCREEN);
const histories=[];
for (const item of HISTORY_PARAM) {
  await p.goto(new URL(route+"/chat/"+item.id,URL_PARAM).href);
  await p.waitForSelector("article[data-role=assistant][data-state=committed]");
  const snapshot=()=>p.evaluate(()=>({
    path:location.pathname,
    rows:Array.from(document.querySelectorAll("article[data-role]"),node=>({
      role:node.getAttribute("data-role"),content:node.innerText.trim()
    }))
  }));
  const before=await snapshot();
  await p.reload();
  await p.waitForSelector("article[data-role=assistant][data-state=committed]");
  const after=await snapshot();
  if(before.path!==route+"/chat/"+item.id || JSON.stringify(before)!==JSON.stringify(after)
      || before.rows.length!==item.rows.length
      || !before.rows.every((r,i)=>r.role===item.rows[i].role && r.content.includes(item.rows[i].content))) {
    throw Error("Reopened chat does not match the persisted guest history");
  }
  histories.push({id:item.id,before,after});
}
await capture(HISTORY_SCREEN);
await (await import('node:fs/promises')).writeFile(ROW_PARAM,JSON.stringify({title,route,errors,histories},(_,value)=>typeof value==="string"?value.replaceAll(FRAGMENT_PARAM,"[REDACTED]"):value));
await t.finish({keep:['p1']});
"""
                with TemporaryDirectory(dir=library.parent) as tmp:
                    fixture=json.loads((receipts/"http.json").read_text(encoding="utf-8-sig"))
                    history=fixture["chats"]
                    script=script.replace("PROJECT_ID",json.dumps(fixture["project"]))
                    if len(history)!=2:
                        raise ValueError("Expected two independent guest histories")
                    pairs=[{"id":ident,"rows":rows} for ident,rows in history.items()]
                    script=script.replace("HISTORY_PARAM",json.dumps(pairs))
                    history_image=Path(tmp)/"history.png"
                    script=script.replace("HISTORY_SCREEN",json.dumps(str(history_image)))
                    raw=Path(tmp)/"view.json"
                    screen=Path(tmp)/"workbench.png"
                    fragment=urlsplit(url).fragment
                    script=script.replace("FRAGMENT_PARAM",json.dumps(fragment))
                    script=script.replace("URL_PARAM",json.dumps(url)).replace("SCREEN_PARAM",json.dumps(str(screen))).replace("ROW_PARAM",json.dumps(str(raw)))
                    project_screen=Path(tmp)/"project.png"
                    script=script.replace("PROJECT_SCREEN",json.dumps(str(project_screen)))
                    script=script.replace("SPACE_PARAM",json.dumps("SCIAuto guest "+uuid4().hex[:12]))
                    result=subprocess.run([str(cli),"nodejs"],input=script.encode(),capture_output=True,timeout=180)
                    if result.returncode or not raw.exists():
                        text=smoke["redact"]((result.stdout+result.stderr).decode("utf8",errors="replace"), secret=fragment)
                        raise RuntimeError("Guest ego UI: "+text[:650])
                    row=smoke["public_value"](json.loads(raw.read_bytes()),secret=fragment)
                    expected=json.loads((receipts/"http.json").read_text(encoding="utf-8-sig"))["project"]
                    if row["title"]!="SCIAuto" or row["route"]!="/project/"+expected or screen.read_bytes()[:8]!=b"\x89PNG\r\n\x1a\n":
                        raise ValueError("Guest ego project route or screenshot differs")
                    shutil.copyfile(screen,receipts/"guest-workbench.png")
                    shutil.copyfile(project_screen,receipts/"guest-project.png")
                    shutil.copyfile(history_image,receipts/"guest-history.png")
                    return row
            finally:
                desktop.stdin.close()
                try:
                    desktop.wait(20)
                except subprocess.TimeoutExpired:
                    desktop.kill()
                    desktop.wait()
    finally:
        close_browser()

if __name__=="__main__":
    print(json.dumps(visit(*(Path(v) for v in sys.argv[1:])),ensure_ascii=True))
