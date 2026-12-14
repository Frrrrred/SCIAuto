"""Extract the installed noVNC engine and original host viewer without vendor services."""
from local_shell import between


def module(view):
    src=(view/"xtermTheme-GNgX-ok5.js").read_text(encoding="utf8")
    engine=between(src,"function Qt(e) {","var G = s(),")
    viewer=between(src,"function Mc({","var Nc = Object.defineProperty,")
    viewer=viewer.replace("e.replace(/^http/, `ws`)","e").replace("a()));","a(r)));")
    # Clipboard transfer remains an explicit action in the private desktop.
    start=viewer.index("        r.addEventListener(`clipboard`")
    end=viewer.index("      return (",start)
    viewer=viewer[:start-2]+");\n"+viewer[end:]
    viewer=viewer.replace("        window.addEventListener(`paste`, c, !0),","").replace("window.removeEventListener(`paste`, c, !0),","")
    return ('import {n as react,t as jsx} from "./jsx-runtime-DE3RlOCf.js";\n'
            'import {r as c,t as l} from "./button-4oBJJClv.js";\n'
            'const A=react(),G=jsx(),oe=()=>"桌面连接已断开",_e=()=>"重新连接",kc=()=>G.jsx("p",{role:"status",children:"正在连接远端桌面…"});\n'
            +engine+viewer+"\nexport {Mc as Viewer};")
