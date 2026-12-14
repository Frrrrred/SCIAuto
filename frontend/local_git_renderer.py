"""Recover the installed Git branch header, commit graph and file-tree layout."""
import re
from pathlib import Path
from local_shell import between


def icon(source, name, alias):
    match=re.search(r"(?m)^(?:  |var )"+name+r" = (\[\n[\s\S]*?^  \])[,;]",source)
    if not match:raise ValueError("Missing renderer icon "+name)
    return "const "+alias+"="+match[1]+";\n"


_HOVER_CARD_SHIM = """import {r as _interop} from "./rolldown-runtime-hePW80VL.js";
import {n as _reactMod} from "./jsx-runtime-DE3RlOCf.js";
import {o as _renderBase, r as _cn} from "./button-4oBJJClv.js";
const _R = _interop(_reactMod(), 1);
const _HoverCtx = _R.createContext(null);
const Vm=({base})=>"基准 "+base, qu=({count})=>"超前 "+count, id=({count})=>"落后 "+count;
function Ce({children}){
  const [open, setOpen] = _R.useState(false);
  return K.jsx(_HoverCtx.Provider, {value: {open, setOpen}, children: K.jsx("div", {"data-slot": "hover-card", className: "relative flex min-w-0 flex-1 items-center", onMouseEnter: ()=>setOpen(true), onMouseLeave: ()=>setOpen(false), onFocus: ()=>setOpen(true), onBlur: ()=>setOpen(false), children})});
}
function xe(props){
  const {children, ...rest} = props;
  return _renderBase("div", {...rest, children}, {props: [{"data-slot": "hover-card-trigger", children}]});
}
function ve({className, children, side, sideOffset, align, alignOffset, ...rest}){
  const ctx = _R.useContext(_HoverCtx);
  if (!ctx?.open) return null;
  return K.jsx("div", {"data-slot": "hover-card-content", className: _cn("absolute top-full left-0 z-50 mt-1.5 w-72 rounded-3xl bg-popover p-4 text-sm text-popover-foreground shadow-lg ring-1 ring-foreground/5 outline-hidden dark:ring-foreground/10", className), ...rest, children});
}"""


def module(view):
    source=(view/"SkillDetailDialog-DEQmWSTt.js").read_text("utf8")
    tool=(view/"toolMeta-CS6cf7cM.js").read_text("utf8")
    host=(view/"useHostStatus-CFvyEw55.js").read_text("utf8")
    header=Path(__file__).with_name("ui").joinpath("git-original.in.js").read_text("utf8")
    header=header.replace('import {n as ve,r as xe,t as Ce} from "./hover-card-D1id9XkS.js";', _HOVER_CARD_SHIM)
    pieces=[header,
            icon(source,"Vn","Vn"),icon(tool,"E","Ae"),icon(host,"f","ft"),
            between(source,"var hz = ","var kz = "),between(source,"var Nz = ","var Iz = "),
            between(source,"function qz(","function Jz("),between(source,"function Jz(","function Yz(")]
    return "\n".join(pieces)+"\nexport {xz as graph, Pz as CommitLine, qz as BranchTitle, Jz as tree};"
