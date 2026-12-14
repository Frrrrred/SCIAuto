"""Bind the installed profile forms, combobox and project settings frame to local data."""
from pathlib import Path
import re

from local_shell import between
import local_memory_view
import local_ssh_view

UI = Path(__file__).parent / "ui"
VISUAL_IMPORTS = set("""rolldown-runtime jsx-runtime react-dom FloatingPortal button useScrollLock useId
useAnchoredPopupScrollLock usePositioner select getPseudoElementBounds DirectionContext HugeiconsIcon
AiScanIcon Cancel01Icon Delete02Icon PlusSignIcon Refresh04Icon Search01Icon useBaseUiId dialog
sidebar useRegisterFieldControl useControlled input valueToPercent alert-dialog spinner CompositeList
CSPContext textarea input-group field badge""".split())


def imports(source):
    pattern=r'^import \{[^}]+\} from "\./([^"]+)";'
    return "\n".join(match[0] for match in re.finditer(pattern,source,re.M)
                     if any(match[1].startswith(prefix+"-") for prefix in VISUAL_IMPORTS))


def vocabulary(source,names):
    result=[]
    for name in names.split():
        wrapper=between(source,"\n  "+name+" = (","\n  },")
        alias=re.search(r": ([\w$]+)\(e\);$",wrapper.strip(),re.M)[1]
        literal=re.search(r"(?:^var |^  )"+re.escape(alias)+r" = \([^)]*\) =>\s*(?:\(J\([^\n]+?\), )?(`[^`]*`)",source,re.M)[1]
        result.append(f"const {name}=(e={{}})=>{literal};")
    return "\n".join(result)


def server_form(source):
    form=between(source,"function tQ(","function nQ(").replace("  pending: o = !1,","  pending: o = !1, error,onProbe,")
    form=form.replace("        (0, Q.jsxs)(`div`, {\n          className: `space-y-3`,",
                      "        error && (0,Q.jsx)('p',{role:'alert',className:'text-sm text-destructive',children:error}),\n        (0, Q.jsxs)(`div`, {\n          className: `space-y-3`,")
    form=form.replace("    _ = GZ(e),\n","").replace("l === \x60stdio\x60 ? LI() : aL()",
            'l === "stdio" ? "TOKEN=${TOKEN}" : "Authorization: Bearer ${TOKEN}"')
    start="                      disabled: !y || _.isPending,"
    end="                    }),\n                    (0, Q.jsx)(ZZ, { result: h }),"
    return form.replace(between(form,start,end)+end,
                        '                      disabled:!b || !onProbe || h?.pending,children:h?.pending?"正在探测…":"测试连接",\n'
                        '                      onClick:()=>previewDraft(onProbe,s.trim(),y,g),\n                    }),'
                        'h?.key===JSON.stringify([s.trim(),y]) && Z.createElement("span",{role:"status"},h.message),')


def editor(source):
    form=between(source,"var z$ =","function W$(")
    start="  let { team: r } = Tr(),"
    end="  return (0, Q.jsxs)(k$,"
    form=form.replace(between(form,start,end),'''  const o=R$(), labels=new Map(e.map(item=>[item.slug,item.label]));
  for(const slug of t)if(!labels.has(slug))labels.set(slug,slug);
  const c=[...labels.keys()],l=slug=>labels.get(slug)??slug;
''')
    form=form.replace("  pending: o,\n","  pending: o, error, readOnly,\n")
    form=form.replace("        (0, Q.jsxs)(\x60div\x60, {\n          className: \x60-mx-1",
                      "        error && (0,Q.jsx)('p',{role:'alert',className:'px-1 text-sm text-destructive',children:error}),\n"
                      "        (0, Q.jsxs)(\x60div\x60, {\n          inert:readOnly||o, className: \x60-mx-1")
    return form.replace("disabled: !f || o,","disabled: !f || o || readOnly,").replace(
        '"aria-label": Mn(),\n        onClick:', '"aria-label": Mn(), disabled: !n,\n        onClick:')


def directory(source):
    body=between(source,"function W$(","function G$()")
    layout=body[body.index("  return (0, Q.jsxs)"):].replace("          a,", "          notice,")
    layout=layout.replace("onRemove: () => v(e),","onRemove: y ? () => v(e) : null,")
    layout=layout.replace("          hostId: t,","          hostId: l.data?.skills??[],")
    start="          onSubmit: (e) => {"
    end="          pending: u.isPending || d.isPending,"
    layout=layout.replace(between(layout,start,end)+end,
                          "          onSubmit:save, pending:busy, error, readOnly:!y,")
    start="                  onClick: () => {\n                    let e = _;"
    end="                  children: Mn(),"
    layout=layout.replace(between(layout,start,end), "                  onClick: remove,\n")
    return layout.rstrip().removesuffix("}").replace("g(\x60new\x60)","open(\x60new\x60)").replace("onOpen: () => g(e)","onOpen: () => open(e)")


def transfer_form(source):
    form=between(source,"function x1(","function S1(")
    start=between(form,"  let r =","  return (0, Q.jsxs)")
    form=form.replace(start,'''  const peers=useRead(e.request,"migration-targets",{}), r=peers.data??[];
  const [i,a]=Z.useState(null), o=r.find(peer=>peer.id===i)??r[0];
  const [s,c]=Z.useState(e.title), [history,setHistory]=Z.useState(false);
  const l=useMigration(e,o,s,history,n), u=r.map(peer=>({value:peer.id,label:peer.id}));
''')
    form=form.replace("      r.length === 0","      (peers.error || l.error) && (0,Q.jsx)('p',{role:'alert',children:peers.error || l.error}),\n      r.length === 0")
    form=form.replace("              (0, Q.jsxs)(`div`, {",'''              (0,Q.jsxs)("label",{className:"flex items-center gap-2 text-sm",children:[
                (0,Q.jsx)("input",{type:"checkbox",checked:history,disabled:l.isPending,onChange:event=>setHistory(event.target.checked)}),
                "复制已完成的会话历史"]}),
              (0, Q.jsxs)(`div`, {''')
    action=between(form,"                    onClick: () =>","                    children: [l.isPending")
    return form.replace(action,"                    onClick: l.copy,\n").replace("maxLength: 100","maxLength: 80")


def project_frame(source):
    panel=between(source,"function S1(","function w1(")
    panel=panel.replace(between(panel,"  let [r, i]", "  return (0, Q.jsxs)(yn,"),
                        '  const [r,i]=Z.useState(t),l=y1.find(item=>item.id===r),u="项目设置";\n')
    leaves=between(panel,"              r === \x60info\x60","            ],\n          }),\n        ],")
    panel=panel.replace(leaves,'              r==="info"? (0,Q.jsx)(b1,{project:e,host:e.host}):'
                        'r==="transfer"?(0,Q.jsx)(x1,{project:e,onDone:n}):'
                        '(0,Q.jsx)(r==="memory"?ProjectMemory:r==="instructions"?AgentInstructions:r==="mcp"?Connectors:Subagents,{project:e.id,request:e.request}),\n')
    info=between(source,"function b1(","function x1(")
    info=info.replace("Un(e.creatorName, e.creatorDeleted)","e.ownerLabel")
    date=between(info,"                value: new Date(e.createdAt)","\n                readOnly: !0,")
    info=info.replace(date,'                value: e.createdAt ? new Date(e.createdAt).toLocaleString(document.documentElement.lang, {dateStyle:"medium",timeStyle:"short"}) : "未记录",')
    info=info.replace("n ? S(n) : r ? \x60\x60 : Tp()","n || ''")
    info=info.replace(between(info,"              (n || r) &&","            ],"),"")
    return info+transfer_form(source)+between(source,"function wZ(","function TZ(")+panel


def card(source):
    original=between(source,"function DZ(","function OZ(")
    return original.replace("    onClick: n,", """    onClick: n, role:"group", tabIndex:0,
    onKeyDown: event=>{
      if(event.target===event.currentTarget && ["Enter"," "].includes(event.key)){
        event.preventDefault();n();
      }
    },""")


def module(view):
    source=(view/"DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    parts=[imports(source),between(source,"var Z = e(p(), 1),","var qr ="),
           between(source,"function CZ(","function wZ("),between(source,"function TZ(","function EZ("),
           card(source),between(source,"var KZ =","function XZ("),
           between(source,"var vQ =","function xQ("),between(source,"function xQ(","var z$ ="),
           server_form(source),editor(source),project_frame(source)]
    terms="Hy $y ub xb Mb Ub dx ex PW GW FG KG wG $V HV MH UH dU eU SU NU WU tW fW CW pG TK IK lV bV jV Zz Bz cB yB AB Eq fN GN nP wP pP FP iI hI EI JI LI aL DL gL KP IF mF Kf Nd Wd wf Ff PS sz vz rp mp CS rw mw Ip qp"
    parts.append(between(source,"var qr = [",",\n  Jr = [")+";")
    parts.append("const "+between(source,"  Jr = [","\n  ],").strip()+"\n];")
    parts.append('import {t as cn} from "./Dna01Icon-C1G3vVJv.js";')
    parts.append("const connectorIcon="+between(source,"  $r = [",",\n  ei = [").strip().removeprefix("$r =")+";")
    icons=(view/"useStreamingFile-gnC7c00D.js").read_text(encoding="utf8")
    folder=between(icons,"  fe = [","\n  ],")+"\n  ]"
    parts.append("const projectIcon="+folder.strip().removeprefix("fe =")+";")
    for original,alias in (("ri","memoryUser"),("Zr","memoryFeedback")):
        icon=between(source,"  "+original+" = [","\n  ],").strip().split("=",1)[1]
        parts.append("const "+alias+"="+icon+"\n];")
    parts.extend(['import {t as memoryLink} from "./Link01Icon-DMZyIG_F.js";',local_memory_view.render(source)])
    skill_source=(view/"SkillDetailDialog-DEQmWSTt.js").read_text(encoding="utf8")
    parts.extend([local_ssh_view.form(skill_source),local_ssh_view.directory(source)])
    parts.insert(0,vocabulary(source,terms))
    parts=[part.replace("hint: rF","hint: () => rF()").replace("hint: TF","hint: () => TF()")
           .replace("hint: qF","hint: () => qF()") for part in parts]
    template=(UI/"subagents.in.js").read_text(encoding="utf8")
    return template.replace("/* ORIGINAL_COMPONENTS */","\n".join(parts)).replace("/* ORIGINAL_DIRECTORY */",directory(source))
