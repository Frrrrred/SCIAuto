"""Build the installed image and agent views with local data bindings."""
from pathlib import Path
import hashlib
import json
import re

from local_shell import between

UI = Path(__file__).parent / "ui"


def thumbnails(home):
    checksums = json.loads((UI / "thumbnail-checksums.json").read_bytes())
    matched = {}
    media = home / "offline-media" / "image-templates"
    if not media.exists():
        return "export const thumbnail=()=>undefined;", {}
    for image in media.glob("*.webp"):
        if image.is_symlink() or not image.is_file():
            continue
        data = image.read_bytes()
        fingerprint = hashlib.sha256((image.stem + "\0" + hashlib.sha256(data).hexdigest()).encode()).hexdigest()
        if fingerprint in checksums:
            matched[fingerprint] = image.stem, data
    if set(matched) != set(checksums):
        raise ValueError("SCIAUTO_RENDERER_DIR 需要完整的 1.1.5 offline-media/image-templates，或请使用已构建的 SCIAUTO_DIST_DIR")
    files, ids = {}, []
    for fingerprint in checksums:
        key, data = matched[fingerprint]
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key) or key in ids:
            raise ValueError("Invalid image-template identifier")
        path = "image-templates/" + key + ".webp"
        files[path] = data
        ids.append(key)
    module = ("const ids=new Set(" + json.dumps(ids) + ");\n"
              'export const thumbnail=id=>ids.has(id)?"/image-templates/"+id+".webp":undefined;')
    return module, files


def image_library(view):
    source = (view / "ImageTemplateLibrary-BxXQAC6N.js").read_text(encoding="utf8")
    source = source.replace('import { n as N, t as P } from "./templateThumb-FjgQg2q4.js";',
                            'import {thumbnail as P} from "./sciauto-thumbnails.js";\nconst N=()=>"图像模板";')
    return source.replace('src: P(t.id),', 'src: P(t.id), hidden: !P(t.id),')


def images(view):
    source = (view / "images-DQ93h7Pe.js").read_text(encoding="utf8")
    empty = between(source, "var Ph = [", "function Rh(")
    empty = empty.replace("ids: Ph", "ids: Ph.filter(Ae)").replace("ids: Fh", "ids: Fh.filter(Ae)")
    dialog = between(source, "function _h(", "var vh = ")
    return (UI / "images.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_EMPTY */", empty).replace(
        "/* ORIGINAL_TEMPLATE_DIALOG */", dialog)


def vectors(view):
    source=(view/"images-DQ93h7Pe.js").read_text(encoding="utf8")
    original=between(source,"function Jh(","\n}\n")+"\n}"
    layout=original[original.index("  return (0, X.jsxs)(X.Fragment"):original.rfind("\n}")]
    layout=layout.replace("                          onChange: i,","                          onChange:i,readOnly:!write,")
    layout=layout.replace("          children: [\n            (0, X.jsxs)(`div`, {",
                          "          children: [typeof addon==='function'?addon(f||saving):addon,error && el('p',{role:'alert'},error),\n            (0, X.jsxs)(`div`, {",1)
    return (UI/"vectors.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_EDITOR_WINDOW */",layout)


def instructions(view):
    source = (view / "DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    parts = [between(source, "function CZ(", "function wZ("), between(source, "function TZ(", "function EZ("),
             between(source, "function kZ(", "var jZ =")]
    panel = between(source, "function zZ()", "var BZ =")
    layout = between(panel, "  return (0, Q.jsxs)(`div`, {", "      !t && !r")
    toolbar = between(layout, "          (0, Q.jsx)(LZ, {", "        ],\n      }),")
    layout = layout.replace(toolbar, '          !project&&h(HostMigration,{request,editor,disabled:!writable||!state.data}), (0,Q.jsx)(AZ,{file:l,className:"ml-auto"}),\n')
    return ((UI/"agent-instructions.in.js").read_text(encoding="utf8")
            .replace("/* ORIGINAL_COMPONENTS */", "\n".join(parts))
              .replace("/* ORIGINAL_PANEL */", layout.replace("Tw()", 'chat?"只用于当前会话。格式冲突时优先采用本栏内容；清空后继承工程和主机设置。":project?"当前工程的长期指令":Tw()') + "      h(Notice,{state,editor}), h(kZ,{file:l,canWrite:writable&&state.data?.canWrite!==false,placeholder:Iw()})]});"))


def agent(view):
    source = (view / "DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    icons = (view / "UserMessage-HsfeQJE3.js").read_text(encoding="utf8")
    slices = [between(source, "var qr = [", ",\n  Jr = ["),
              "const " + between(source, "  $r = [", ",\n  ei = [").strip(),
              "const " + between(source, "  ti = [", ",\n  ni = [").strip()]
    skill = between(icons, "  O = [", "\n  ],") + "\n  ]"
    slices.append("const Zt =" + skill.strip().removeprefix("O ="))
    frame = between(source, "var K$ = [", "var Y$ = ")
    leaves = between(frame, "                    n === `instructions`", "\n                  ],")
    frame = frame.replace(leaves, "                    (0,Q.jsx)(Panel,{section:n,model:i,close:()=>t(false)}),")
    title = between(source, "function wZ(", "function TZ(")
    return (UI / "agent.in.js").read_text(encoding="utf8").replace(
        "/* ORIGINAL_AGENT */", ";\n".join(slices) + ";\n" + title + frame)

def gallery(view):
    source=(view/"images-DQ93h7Pe.js").read_text(encoding="utf8")
    detail=between(between(source,"function Nh(","var Ph = ["),"  return (0, X.jsx)(Pe,","                        e.conversationId &&")
    detail=detail.replace("src: at(e),","src: e.url,").replace("alt: e.prompt,","alt: e.prompt,onLoad:measure,")
    detail=detail.replace("(0, X.jsx)(`a`, {\n                    href: e.url,\n                    target: `_blank`,\n                    rel: `noopener noreferrer`,","(0, X.jsx)(`div`, {")
    end="],}),notice && (0,X.jsx)('p',{role:'status',children:notice}),],}),footer,],}),],}),}),});"
    return (UI/"gallery.js").read_text(encoding="utf8").replace("/* ORIGINAL_DETAIL */",detail+end)
