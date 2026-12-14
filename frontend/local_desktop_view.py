"""Restore the terminal, completion tones and original static interface translations."""
from pathlib import Path
import json
import re
from local_shell import between

UI=Path(__file__).parent/"ui"
LOCALES=("en","zh-TW","ja","ko","de","es","fr","pt-BR","ru")
ASSETS=("ChatSettings-*","DesktopDownloadProgramDialog-*","UserMessage-*","_shell-*",
        "hosts-*","chat-*","ChatInput-*","lab-*","FilesToolbarSlot-*","images-*","xtermTheme-*","common_*")
VALUES=re.compile(r"(?:\bvar |^  )([\w$]+) = \(\) =>\s*`([^`$\\]*)`",re.M)
BRANCH=re.compile(r"=== `([\w-]+)`\s*\? ([\w$]+)\(\w+\)")
CHOICE=re.compile(r"let [\w$]+ = [\w$]+\.locale \?\? [\w$]+\(\);\s*return ([^;]{1,1600});")


def _unify_brand(text):
    return re.sub(r"(?:SCIAuto|ClawsGO)\s+Science", "SCIAuto", text, flags=re.I)


def labels(source):
    values={k: _unify_brand(v) for k, v in VALUES.findall(source)}
    for body in CHOICE.findall(source):
        default=re.search(r": ([\w$]+)\(\w+\)$",body)
        if not default or default[1] not in values:continue
        branches={key:values.get(name) for key,name in BRANCH.findall(body)}
        if all(branches.get(key) for key in LOCALES):
            yield values[default[1]], [branches[key] for key in LOCALES]


def general(source):
    rows=between(source,"function $({ title:","function tM()")
    rows=rows.replace("  items: e,\n  defaultValue","  label, items: e,\n  defaultValue",1)
    rows=rows.replace("className: `${i} shrink-0`,",'className: `${i} shrink-0`, "aria-label":label,')
    values=dict(VALUES.findall(source))
    names="wn Ei Li gm Dm Ym oh rr Fn Kn _h Xh Oh zh sg vg kg Bg Zg c_ y_ Uy eb db bv jv Hv xy My".split()
    captions={}
    for name in names:
        block=between(source,"  "+name+" = (e = {}","\n  },")
        symbol=re.search(r": ([\w$]+)\(e\);\s*$",block)[1]
        branches=dict(BRANCH.findall(block))
        captions[name]=[values[symbol],*[values[branches[key]] for key in LOCALES]]
    return ((UI/"general.in.js").read_text(encoding="utf8")
            .replace("/* ROWS */",rows).replace("/* CAPTIONS */",json.dumps(captions,ensure_ascii=False)))


def modules(view,generated):
    catalog={}
    for pattern in ASSETS:
        for path in sorted(view.glob(pattern+".js")):
            catalog.update(labels(path.read_text(encoding="utf8")))
    prefs=(view/"ChatSettings-yhCdRTsc.js").read_text(encoding="utf8")
    term=(view/"xtermTheme-GNgX-ok5.js").read_text(encoding="utf8")
    xterm=between(term,"var Nc = Object.defineProperty,",",\n  Ag = 1e3;")+";\n"+between(term,"var Lg = (e) => {","export {")
    catalog.update(json.loads((UI/"desktop-labels.json").read_bytes()))
    used=set(re.findall(r"""["'`]([^"'`\n\\]{1,220})["'`]""","\n".join(generated.values())))
    used.update(("任务完成","任务失败","浏览器已拦截通知权限，请在浏览器设置中允许后再开启","语言"))
    dictionary=json.dumps({key:value for key,value in catalog.items() if key in used},
                          ensure_ascii=False,separators=(",",":"))
    return {"sciauto-general.js":general(prefs),"sciauto-i18n.js":(UI/"i18n.in.js").read_text(encoding="utf8").replace("/* DICTIONARY */",dictionary),
            "sciauto-tones.js":between(prefs,"var Vj = 0.9,","var Gj = ")+"\nexport {Wj as play};",
            "sciauto-xterm.js":xterm+"export {Eg as Terminal,kg as FitAddon,Rg as bindTheme};"}


# Restrict substitutions to literal presentation slots. Runtime data, routing keys,
# values saved to disk and user-authored strings never enter the translator.
SLOTS=re.compile(r"""(?P<head>(?:children|placeholder|title|hint|label|sub|alt|["']aria-label["'])\s*:\s*|=>\s*|\},\s*|,null,\s*)(?P<q>["'`])(?P<label>[^"'`\\\n$]{1,130})(?P=q)""")


def localize(code):
    def replace(match):
        label=match["label"]
        if not re.search("[\u3400-\u9fff]",label):return match[0]
        literal=match["q"]+label+match["q"]
        return match["head"]+"globalThis.sciautoText("+literal+")"
    return SLOTS.sub(replace,code)

