"""Restore the session trigger, message actions and expandable tool card from the installed renderer."""
from pathlib import Path
from local_shell import between

UI = Path(__file__).parent / "ui"

def diff_body(view):
    source=(view/"shared-9G8RN5F2.js").read_text(encoding="utf8")
    body=between(source,"function j({ lines:","function M({ command:")
    return ('import {t as jsx} from "./jsx-runtime-DE3RlOCf.js";\n'
            'import {r as i} from "./button-4oBJJClv.js";\nconst T=jsx();\n'+body+"export {j as DiffBody};")

def terminal_body(view):
    source = (view / "shared-9G8RN5F2.js").read_text(encoding="utf8")
    glyphs = (view / "useUploadLimit-BlaGZGRF.js").read_text(encoding="utf8")
    checkmark = between(glyphs, "var ce = [", ",\n  d = ").replace("var ce =", "const d =")
    return "".join([
        between(source, "import { r as e, t }", "import { t as l }"),
        between(source, "import { t as u }", "import { T as d }"),
        between(source, "import { t as p }", "var m = t("),
        checkmark, ';\nconst f=()=>"复制";\n',
        between(source, "var m = t(", "function D({"),
        between(source, "function O({", "function k({"),
        between(source, "function M({", "export { A as a,"),
        "export {M as TerminalBody};",
    ])


def actions(view):
    source = (view/"ChatMessages-CS59uNKM.js").read_text(encoding="utf8")
    icons = between(source, "var be = [", ",\n  Se = ") + ";"
    rows = between(source, "function $({ tooltip:", "var Qu =")
    rows = rows.replace("navigator.clipboard.writeText(e), n(!0), setTimeout(() => n(!1), 1500)",
                        "navigator.clipboard.writeText(e).then(() => {n(!0);setTimeout(() => n(!1),1500);}).catch(() => n(!1))")
    rows = rows.replace("let o = (0, Z.jsx)(Yu,", "let o = t && (0, Z.jsx)(Yu,")
    parts = (view/"ChatMessageParts-C4Kv3y4O.js").read_text(encoding="utf8")
    card = between(parts, "function J({\n  icon:", "function fc(")
    return (UI/"message-actions.in.js").read_text(encoding="utf8") + icons + rows + card.replace("x(", "classes(") + "\nexport {Zu as Actions,J as ToolCard};"


def menu(view):
    source = (view/"ChatInput-nk-r-61G.js").read_text(encoding="utf8")
    start = source.index("(0, O.jsxs)(Pn,", source.index("onBrowse: () => kt(!0)"))
    trigger = between(source[start:], "(0, O.jsx)(On,", ",\n                  (0, O.jsxs)(Nn,")
    trigger = trigger.replace("type: `button`,","type: `button`, disabled, 'aria-label':'会话选项',")
    trigger = trigger.replace("h-7.5 ", "h-7 ", 1)
    trigger = trigger.replace("(0, O.jsx)(`span`, { children: `·` }),", "(rn || on) && (0, O.jsx)(`span`, { children: `·` }),")
    return (UI/"session-menu.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_TRIGGER */",trigger)

def permission_card(view):
    source=(view/"_conversationId-B4kSP3iE.js").read_text(encoding="utf8")
    card=between(source,"function Hl({ request: e,", "var Ul =")
    markup=card[card.index("return (0, $.jsxs)"):].rsplit("\n}",1)[0]
    for old,new in [('l ?? e.title ?? yr({ toolName: e.toolName })','e.title'),
                    ('li({ name: d })','d'),('Qr({ count: t })','t+" 个待批准"'),
                    ('bi()','"10 分钟未处理将自动拒绝"'),('Vr()','"拒绝"'),('Ar()','"允许"')]:
        markup=markup.replace(old,new)
    return (UI/"tool-permissions.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_PERMISSION_CARD */",markup)


def preview_tabs(view):
    source = (view/"ChatFilePreview-DiaAceUx.js").read_text(encoding="utf8")
    primitives = between(source,"import {\n  A as _,","import { n as H }")
    menu = between(source,"import {\n  C as At,",'import { t as qt }')
    imports = ('import {n as react,t as jsx} from "./jsx-runtime-DE3RlOCf.js";\n'
               'import {_ as oe} from "./useScrollLock-DSFUxJx4.js";\n'
               'import {t as se} from "./useId-CmIbtChu.js";\n'
               'import {t as U,t as ge} from "./HugeiconsIcon-DCG0XTol.js";\n'
               'import {t as ye} from "./Cancel01Icon-BeNMMUFU.js";\n')
    icons = between(source,"var Zt = [",",\n  en = [") + ";"
    controls = between(source,"function D_(e)", "function Y_(e) {")
    imports += ('import {i as ce,n as le,t as ue} from "./tooltip-uef2cZUf.js";\n'
                'import {t as q} from "./Loading03Icon-BcN5iSGp.js";\n')
    skill = (view/"SkillDetailDialog-DEQmWSTt.js").read_text(encoding="utf8")
    reorder = between(skill,"function pR(","var J = (e) => [`terminals`, e];")
    reorder = reorder.replace('n = `y`)','n = `y`, onError)').replace("q.use","Z.use")
    controls += reorder.replace(".catch(Wt)",".catch(onError)").replace("setData(fR,",'setData("application/x-sciauto-reorder",')
    labels = 'const Z=react(),Q=jsx(),En=()=>"关闭",Ln=()=>"关闭其他",Jn=()=>"关闭右侧",ar=()=>"全部关闭";'
    return imports + primitives + menu + icons + labels + controls + "\nexport {q_ as FileTabs,J_ as TabAction,K_ as TabSeparator,H_ as tabActionsClass,pR as useTabOrder,A_ as HostMenu,j_ as HostTrigger,M_ as HostPopup,N_ as HostItem,R_ as OverflowTitle};"
