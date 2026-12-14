"""Extract the installed editor runtime, node schema, keyboard panel and context controls."""
from pathlib import Path
from local_shell import between

UI = Path(__file__).parent / "ui"


def protocol(view):
    api = (view / "api-D7kQW_Ut.js").read_text(encoding="utf8")
    refs = "const " + between(api, "Ve = /@", "function rt(")
    trigger = between(api, "var ct = /(?:", "function ut(")
    return refs + trigger + "\nexport { Ve as he, He as v, Ue as te, We as ne, Ge as u, lt as ee, qe as re, Je as ye, Ye as ve, Xe as pe, Ze as ie, $e as ae };"


def editor(view):
    source = (view / "ChatInput-nk-r-61G.js").read_text(encoding="utf8")
    runtime = between(source, "function k(e) {\n  this.content = e;", "function OI(")
    # React can run the placeholder effect after the editor has torn down its extensions.
    placeholder_lookup = "let e = g?.extensionManager.extensions.find("
    if runtime.count(placeholder_lookup) != 1:
        raise ValueError("Expected one placeholder effect in the renderer editor")
    runtime = runtime.replace(placeholder_lookup, "let e = g?.extensionManager?.extensions.find(")
    # Give external draft appends a selection-preserving path through the original editor API.
    start=runtime.index("      setText(e) {")
    end=runtime.index("      insertMention(e)",start)
    original=runtime[start:end]
    if original.count(".setTextSelection(0)")!=1:raise ValueError("Unrecognized editor selection contract")
    runtime=runtime[:start]+original.replace("setText(e)","setText(e, preserveSelection = false)").replace(
        "let t = d.current;","let t = d.current; const selection = t?.state.selection;").replace(
        ".setTextSelection(0)",".setTextSelection(preserveSelection && selection ? {from:selection.anchor,to:selection.head} : 0)")+runtime[end:]
    marker="      applyPick(e) {"
    if runtime.count(marker)!=1:raise ValueError("Unrecognized editor picker")
    runtime=runtime.replace(marker,"      applyMentionToken(text) { const t=d.current,range=p.current; if(t&&range)t.chain().focus().deleteRange(range).insertContent({type:'text',text:text+' '}).run(); },\n"+marker)
    icons = (view / "Icon-DdgLJzVm.js").read_text(encoding="utf8")
    task = "const et=" + between(icons,"  a = [",",\n  o = [").strip().removeprefix("a =") + ";"
    runtime = runtime.replace("mI(jt(String(e.attrs.value)))", "pI(fileIcon)")
    runtime = runtime.replace("pI(ct(yt(String(e.attrs.slug))))", "pI(skillIcon)").replace("a = dt(n, r)", "a = resourceIcon")
    panel = between(source,"function kI({ sections:", "var AI = ")
    return (UI / "editor.in.js").read_text(encoding="utf8").replace("/* TASK_ICON */",task).replace(
        "/* ORIGINAL_EDITOR */",runtime + panel)


def context(view):
    chat = (view / "chat-CKT6hMyg.js").read_text(encoding="utf8")
    editor = (view / "ChatInput-nk-r-61G.js").read_text(encoding="utf8")
    folder_icon = between(chat,"var Qt = [",",\n  $t = ") + ";"
    strip = between(editor,"function hx(","var gx = ")
    chip = between(editor,"var gx = ",",\n  _x = ") + ";"
    code = between(chat,"var wy = g(", "function Py(").replace("wt(e.id, { kind: `explicit`, enabled: r })","{data:e.projects}")
    return (UI/"editor-context.in.js").read_text(encoding="utf8").replace("/* CONTEXT */",folder_icon+strip+chip+"const Xe=gx;\n"+code)


def modules(view):
    return {"sciauto-mention-text.js":protocol(view), "sciauto-editor.js":editor(view),
            "sciauto-home-menus.js":menus(view), "sciauto-model-icon.js":model_icon(view),
            "sciauto-editor-context.js":context(view), "sciauto-home.js":(UI/"home.js").read_text(encoding="utf8"),
            "sciauto-member-picker.js":(UI/"member-picker.js").read_text(encoding="utf8")}


def menus(view):
    source=(view/"ChatInput-nk-r-61G.js").read_text(encoding="utf8")
    code=between(source,"function LI({","var RI =")+between(source,"function VI({","var GI = ").replace("an(e.updatedAt)","e.projectTitle")
    return (UI/"home-menus.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_MENUS */",code)


def model_icon(view):
    import re
    source=(view/"ModelIcon-PEf8b2Xu.js").read_text(encoding="utf8")
    code = source.replace(
        'import { Sr as t, xr as n } from "./api-D7kQW_Ut.js";',
        'const t=()=>false,n=id=>["auto-lite","auto","auto-max"].includes(id);',
    ).replace("clawsgo", "sciauto")
    sciauto_vec = (
        'var ei = ['
        '["polygon",{points:"12,2.5 20.2,7.25 20.2,16.75 12,21.5 3.8,16.75 3.8,7.25",stroke:"currentColor",strokeWidth:"1.6",fill:"none",key:"0"}],'
        '["path",{d:"M16.2 7.2C12.2 5.8 7.5 7.5 7.9 10.4C8.2 13 15.8 11 16.1 13.6C16.5 16.5 11.8 18.2 7.8 16.8",stroke:"currentColor",strokeWidth:"2",strokeLinecap:"round",fill:"none",key:"1"}],'
        '["circle",{cx:"12",cy:"12",r:"1.8",fill:"currentColor",key:"2"}'
        ']];'
    )
    code, n_rep = re.subn(r"var ei = \[\s*\[[\s\S]*?\],\s*\];", sciauto_vec, code, count=1)
    if n_rep != 1:
        raise ValueError("Expected legacy model icon vector ei in ModelIcon")
    code = code.replace(
        "function ti({ modelId: e, className: r, vendorless: i = !1 }) {",
        'function ti({ modelId: rawModelId, className: r, vendorless: i = !1 }) {\n  let e = typeof rawModelId === "string" ? rawModelId.replace(/^(?:agy-(?:gemini|claude)|codex-oauth|ccs-[a-z0-9-]+)--/, "") : rawModelId;',
    )
    return code

def handoff(view,chat):
    icons=(view/"toolMeta-CS6cf7cM.js").read_text(encoding="utf8")
    hosts=(view/"DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    git="const P="+between(icons,"  E = [",",\n  D = [").strip().removeprefix("E =")+";"
    ssh="const we="+between(hosts,"  ei = [",",\n  ti = [").strip().removeprefix("ei =")+";"
    component=between(chat,"function Cy({","var wy = ")
    desktop=between(component,"      !ct &&","      (0, K.jsx)(D,")
    return git+ssh+component.replace(desktop,"").replace("      (0, K.jsx)(xe, { open: c, onOpenChange: l }),","")
