"""Compose the local host view from the restored Finder columns and project inspector."""
from pathlib import Path
import json
import re
from local_shell import between

UI = Path(__file__).parent/"ui"


def pdf_view(view):
    source=(view/"ChatFilePreview-DiaAceUx.js").read_text(encoding="utf8")
    canvas=between(source,"var Ry = 524288;","var Jy = 1200;")
    canvas=canvas.replace("cMapPacked: !0,","cMapPacked: !0, isEvalSupported: false,")
    # A citation highlight can arrive before the asynchronous PDF layout is ready.
    canvas=canvas.replace("    }, [r]));\n  let ee =", "    }, [r,g,x]));\n  let ee =")
    canvas=scan_highlight(canvas)
    canvas=canvas.replace("(!e.url && !e.dest)","(e.url || !e.dest)")
    return (UI/"host-pdf.in.js").read_text(encoding="utf8")+"\n"+canvas+"\nexport default qy;"


def scan_highlight(canvas):
    # OCR rectangles use displayed-page fractions, independent of zoom and rotation.
    source="      (O({ idx: e, top: p, height: m, fading: !1 }),"
    rect="""      if (r.box || r.pageOnly) {
        const box=r.box || [0,0,0,0];
        O({idx:e,box:r.box,top:box[1]*s.height,height:(box[3]-box[1])*s.height});
        i.scrollTo({top:n.offsetTop+box[1]*s.height-i.clientHeight*0.35});
        return;
      }
"""
    canvas=canvas.replace(source,rect+source)
    return canvas.replace("top: D.top,", """left: D.box ? (100*D.box[0])+'%' : undefined,
                          width: D.box ? (100*(D.box[2]-D.box[0]))+'%' : undefined,
                          top: D.top,""").replace(
                          "className: `pointer-events-none absolute right-0 left-0",'"data-ocr-box": D.box ? JSON.stringify(D.box) : undefined,\n                        className: `pointer-events-none absolute right-0 left-0')

def media_types(view):
    types=(view/"fileTypes-CPgo7aTH.js").read_text(encoding="utf8")
    return dict(re.findall(r"(?m)^    (\w+): \{ mime: `((?:audio|video)/[^`]+)` \}",types))


def media_view(view):
    preview=(view/"ChatFilePreview-DiaAceUx.js").read_text(encoding="utf8")
    component=between(preview,"function Hb(","\nexport {")
    player=between(component,"(0, Q.jsx)(`div`, {","\n      : (0, Q.jsx)(Fb")
    hook=(view/"useObjectUrl-Cdr543mO.js").read_text(encoding="utf8")
    object_url=between(hook,"function Z(e) {","\nexport {")
    types=(view/"fileTypes-CPgo7aTH.js").read_text(encoding="utf8")
    extension=between(types,"function n(e) {","var r =").replace("function n(","function extension(")
    return ((UI/"host-media.in.js").read_text(encoding="utf8")
            .replace("/* ORIGINAL_TYPES */",json.dumps(media_types(view)))
            .replace("/* ORIGINAL_URL */",object_url)
            .replace("/* ORIGINAL_EXTENSION */",extension)
            .replace("/* ORIGINAL_PLAYER */",player.replace("controls: !0,","controls: !0, onError:failed,")))


def file_icons(view):
    source=(view/"useObjectUrl-Cdr543mO.js").read_text(encoding="utf8")
    imports=('import {t as n} from "./jsx-runtime-DE3RlOCf.js";\n'
             'import {r as a} from "./button-4oBJJClv.js";\n'
             'import {t as p} from "./platform-DfkQbzFd.js";\n')
    terminal=between(source,"var m = [",",\n  h = [")+";"
    return imports+terminal+between(source,"function g(e) {","var N = 1048576,")+"export {m as terminalIcon,D as fileIcon,O as folderIcon,M as FileGlyph};"


def module(view):
    src = (view/"hosts-NtYZOfgg.js").read_text(encoding="utf8")
    toolbar = (view/"FilesToolbarSlot-BK3fIrx2.js").read_text(encoding="utf8")
    columns = "const " + between(src,"rE = (e) => e.ref.kind","function gE(")
    columns=columns.replace("return a.kind === `facet`","return [`facet`,`task`].includes(a.kind)").replace("onClick: n,\n        className: `shrink-0 font-medium","onClick: n, onDoubleClick:r,\n        className: `shrink-0 font-medium")
    inspector = between(toolbar,"function uF({","var pF =") + between(toolbar,"function gF({","function xF(")
    details = between(src,"function gE({","var CE =")+between(src,"function wE({","var NE =")
    files=(view/"useFiles-BPO2LqPY.js").read_text(encoding="utf8")
    types=between(files,"  ze = new Set(","export {").replace("  ze =","const ze =",1)
    menu=between(src,"    B = (e) => {",",\n    pe =").split("=",1)[1]
    original=inspector+columns+details+types+glyphs(src,view)
    template=(UI/"hosts.in.js").read_text(encoding="utf8")
    rank=between(src,"      let e = C.trim().toLowerCase();","    }, [C, j.data")
    controls=(UI/"host-files.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_MENU */",menu).replace("/* ORIGINAL_RANK */",rank)
    return template.replace("/* ORIGINAL_HOSTS */",original+"\n"+controls)


def glyphs(source,view):
    icons=(view/"Icon-DdgLJzVm.js").read_text(encoding="utf8")
    folder=(view/"icons-D9YBJG3z.js").read_text(encoding="utf8")
    def array(text,name):
        return re.search(r"(?ms)^  "+name+r" = (\[.*?^  \]),",text)[1]
    return "const cn="+array(source,"cn")+",un="+array(source,"un")+",je="+array(icons,"g")+",Me="+array(folder,"y")+";"
