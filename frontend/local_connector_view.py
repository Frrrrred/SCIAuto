"""Restore the MCP register, search and expandable cards from the installed renderer."""
from local_shell import between
from local_subagent_view import UI, vocabulary


def card(source):
    original=between(source,"function nQ(","function rQ(")
    summary=between(original,"    summary:","            a &&")
    address=between(original,"        (0, Q.jsx)(`div`, {\n          className: `mt-0.5", "    children: [\n      (0, Q.jsx)($Z")
    actions=original.split("      (0, Q.jsx)($Z, { pending: c.isPending, result: a }),\n",1)[1]
    actions=actions.replace("disabled: c.isPending,\n            onClick: d,\n            children: c.isPending ? uj() : $A(),",
                            'disabled:probe.busy || !canProbe,onClick:probe.run,title:"读取已登记的本机 MCP 工具目录",children:probe.busy?"正在读取…":"测试连接",')
    actions=actions.replace("onClick: () => n(t.name),","disabled:!n,onClick: () => n(t),")
    return ('function EntryCard({entry:t,onRemove:n,request,project,canProbe}){const [r,i]=Z.useState(false),l=t.config,u=summaryOf(l),probe=useProbe(request,project,t);\n'
            'return (0,Q.jsxs)(XZ,{expanded:r,onToggle:()=>{i(!r);if(!r && !probe.loaded && canProbe)probe.run();},\n'+summary+'          ],\n        }),\n'+
            address+'    children: [\n      (0,Q.jsx)("p",{role:"status",className:"text-xs text-muted-foreground",children:probe.message}),\n'
            +'project && probe.tools.includes("sciauto_column_summary") && el(ReadOnlyCall,{key:t.version,request,project,row:t}),\n'+actions)


def module(view):
    source=(view/"DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    layout=between(source,"function iQ(","function aQ()")
    layout=between(layout,"  return (0, Q.jsxs)(`div`, {","      t &&")
    layout=layout.replace("onClick: () => h(!0)","onClick: () => start(y)").replace("nQ,","EntryCard,")
    layout=layout.replace("{ target: e, entry: t, onRemove: _ }","{entry:t,request,project,canProbe:state.data?.canProbe,onRemove:v?select:null}")
    layout=layout.replace("rQ(l.error)","l.error").replace("          i,","          notice,")
    parts=[between(source,"function DZ(","function OZ("),between(source,"function XZ(","function ZZ("),
           between(source,"function TZ(","function EZ("),between(source,"function eQ(","function tQ("),
           vocabulary(source,"jA bA WM NM dM SM HA oR _R"),card(source)]
    return (UI/"connectors.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_PARTS */","\n".join(parts)).replace(
        "/* ORIGINAL_DIRECTORY */",layout)
