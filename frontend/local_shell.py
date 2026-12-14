"""Extract the installed X7 navigation and bee content frame from the pinned renderer."""
from pathlib import Path


def between(text, begin, end):
    _, separator, following = text.partition(begin)
    if not separator:
        raise ValueError(f"Missing renderer section: {begin}")
    return begin + following[:following.index(end)]


def sidebar(source):
    x7 = between(source,"function X7(", "function Z7(")
    layout = between(x7,"(0, $.jsxs)(oa,", "        (0, $.jsxs)(ia,")
    team = between(layout,"                    (0, $.jsx)(W, {\n                      children: (0, $.jsxs)(U, {\n                        className: `font-medium`,\n                        onClick: () => e(),",
                   "                    (0, $.jsx)(W, {\n                      children: (0, $.jsxs)(U, {\n                        render:")
    layout = layout.replace(team,"")
    return layout + "        (0,$.jsx)(ea,{'aria-label':'调整侧栏宽度'})]});"


def content_frame(source):
    frame = between(source,"(0, $.jsxs)(`div`, {\n          className: `@container flex h-svh", "                      children: [\n                        n\n")
    return frame + "children: [header]}), children]})]})]});"


def module(view):
    source=(view/"_shell-Nyl8lgju.js").read_text(encoding="utf8")
    host=(view/"DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    icons=(view/"Icon-DdgLJzVm.js").read_text(encoding="utf8")
    template=(Path(__file__).parent/"ui/shell.in.js").read_text(encoding="utf8")
    new_task = between(source,"  $c = [",",\n  el = [").strip()
    machine = "Qt =" + between(host,"  ei = [",",\n  ti = [").strip().removeprefix("ei =")
    project_row = between(source,"function D7(", "function O7(")
    lab="ri =" + between(icons,"  l = [",",\n  u = [").strip().removeprefix("l =")
    host_row=between(source,"    D = (e) =>\n      (0, $.jsx)(\n        W,",",\n    O = (e, t, n = !1)").split("=",1)[1].strip()
    return (template.replace("/* ICONS */","const "+new_task+", "+machine+", "+lab+";").replace("/* ORIGINAL_HOST_ROW */",host_row)
            .replace("/* PROJECT_ROW */",project_row)
            .replace("/* NAVIGATION */",sidebar(source)).replace("/* CONTENT */",content_frame(source)))


def search_module(view):
    search=(view/"HostGlyph-DAHXArQL.js").read_text(encoding="utf8")
    return (search.replace('import { _ as a, v as o } from "./hover-card-D1id9XkS.js";',
                           'const a=()=>"没有找到结果", o=()=>"全部";')
            .replace('import { t as l } from "./Icon-DdgLJzVm.js";',
                     'const l=({icon,className})=>M.jsx(c,{icon,className,strokeWidth:2});'))


def laboratory(view):
    data=(view/"UserMessage-HsfeQJE3.js").read_text(encoding="utf8")
    lab=(view/"lab-D_dTk_NI.js").read_text(encoding="utf8")
    catalog="const "+between(data,"  U = {\n    runtime:", "var Qp = {").strip()
    logos=between(data,"var Qp = {",",\n  J = {")+";"
    card=between(lab,"function ls({ resource:", "var us = ")
    template=(Path(__file__).parent/"ui/lab.in.js").read_text(encoding="utf8")
    details="const "+between(lab,"  Ro = {",",\n  Q = a();").strip()+";"
    return template.replace("/* CATALOG */",catalog+logos+details).replace("/* RESOURCE_CARD */",card)
