function Paper2AgentWorkshopBar({projects, initialProject, request, onUse}) {
  const [open, setOpen] = React.useState(false);
  const [wf, setWf] = React.useState("paper-code-joint");
  const [slug, setSlug] = React.useState("research-solver");
  const [paperPages, setPaperPages] = React.useState("");
  const [paperPath, setPaperPath] = React.useState("paper.md");
  const [codePath, setCodePath] = React.useState("src");
  const [status, setStatus] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [product,setProduct]=React.useState(null);
  const [picked,setPicked]=React.useState("");
  const target=picked||initialProject||projects?.[0]?.id||"";

  const svgIcon = (d) => Q.jsx("svg", { xmlns: "http://www.w3.org/2000/svg", viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.85, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true", className: "size-3.5 shrink-0", children: Q.jsx("path", { d }) });
  async function launchWorkshop() {
    if (busy || !slug.trim()) return;
    const cleanSlug = slug.trim();
    setProduct(null);
    setBusy(true);
    setStatus("正在转换工程材料…");
    try {
      const args={workflow:wf,name:cleanSlug};
      if(wf!=="repo-to-mcp"){args.paper_path=paperPath;if(paperPages.trim())args.paper_pages=paperPages.split(",").map(v=>Number(v.trim()));}
      if(wf!=="paper-to-skill")args.code_path=codePath;
      const result=await request("lab-resources",{project:target,op:"paper2agent",args});
      if(!result.ok)throw Error(result.error||"转换失败");
      setProduct(result);
      setStatus([result.skillPath,result.mcpServerPath,result.paperSource&&("论文范围 "+result.paperSource.coverage+" · 页 "+result.paperSource.selectedPages.join(",")+" · 无文字页 "+(result.paperSource.emptyPages.join(",")||"无")),result.mcpServerPath?"stdio 握手与工具清单已验证":"Skill 已生成",...(result.discoveredTools||[])].filter(Boolean).join(" · "));
    } catch (err) {
      setStatus(err?.message || "启动失败");
    } finally {
      setBusy(false);
    }
  }
  return Q.jsxs("section", {
    "aria-label": "Paper2Agent 转换工坊",
    "data-paper2agent-workshop": "true",
    className: "mx-6 mt-3 shrink-0 rounded-2xl border bg-card/60 px-4 py-2.5 text-xs",
    children: [
      Q.jsxs("div", {
        className: "flex flex-wrap items-center justify-between gap-2",
        children: [
          Q.jsxs("div", {
            className: "flex flex-wrap items-center gap-2",
            children: [
              Q.jsx("strong", { className: "text-sm font-semibold", children: "Paper2Agent 论文与代码转工具工坊" }),
              Q.jsx("span", { className: "rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-600 dark:text-emerald-400", children: "复用 research-sci · stdio MCP 自测" }),
            ],
          }),
          Q.jsxs(u, {
            size: "sm",
            variant: "outline",
            "aria-label": open ? "收起工坊" : "展开 Paper2Agent 工坊",
            title: open ? "收起 Paper2Agent 工坊" : "展开 Paper2Agent 转换工坊",
            className: "h-7 gap-1 rounded-full px-2.5 text-xs",
            onClick: () => setOpen(v => !v),
            children: [svgIcon(open ? "m18 15-6-6-6 6" : "m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"), Q.jsx("span", { children: open ? "收起" : "工坊" })],
          }),
        ],
      }),
      open && Q.jsxs("div", {
        className: "mt-2.5 flex flex-wrap items-center gap-2 border-t pt-2.5",
        children: [
          Q.jsx(StudioSelect,{"aria-label":"转换目标工程",value:target,disabled:busy,onChange:e=>{setPicked(e.target.value);setProduct(null);setStatus("");},
            children:(projects||[]).map(p=>Q.jsx("option",{value:p.id,children:p.title},p.id))}),
          [
            ["paper-code-joint", "联合", "论文 + 代码联合转换", "M12 2 2 7l10 5 10-5-10-5ZM2 17l10 5 10-5M2 12l10 5 10-5"],
            ["paper-to-skill", "Skill", "论文 PDF/MD → Skill", "M4 19.5A2.5 2.5 0 0 1 6.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"],
            ["repo-to-mcp", "MCP", "代码仓 → 已测 stdio MCP", "m16 18 6-6-6-6M8 6l-6 6 6 6"],
          ].map(([id, shortLbl, fullLbl, iconD]) =>
            Q.jsxs(u, {
              key: id,
              size: "sm",
              variant: wf === id ? "secondary" : "ghost",
              "aria-label": fullLbl,
              "aria-pressed": wf === id,
              title: fullLbl,
              disabled: busy,
              className: "h-7 gap-1 rounded-full px-2.5 text-xs",
              onClick: () => setWf(id),
              children: [svgIcon(iconD), Q.jsx("span", { children: shortLbl })],
            })
          ),
          Q.jsx("input", { "aria-label": "转换包名称", value: slug, disabled: busy, onChange: e => setSlug(e.target.value), placeholder: "智能体标识", className: "w-32" }),
          wf !== "repo-to-mcp" && Q.jsx("input", {"aria-label":"PDF 页码（留空表示全文）",value:paperPages,disabled:busy,placeholder:"PDF 页码，如 1,3",onChange:e=>setPaperPages(e.target.value)}),
          wf !== "repo-to-mcp" && Q.jsx("input", { "aria-label": "论文路径", value: paperPath, disabled: busy, onChange: e => setPaperPath(e.target.value), placeholder: "paper.md / main.pdf", className: "w-36" }),
          wf !== "paper-to-skill" && Q.jsx("input", { "aria-label": "代码目录", value: codePath, disabled: busy, onChange: e => setCodePath(e.target.value), placeholder: "src/", className: "w-28" }),
          Q.jsxs(u, {
            size: "sm",
            "aria-label": "在所选工程生成转换产物",
            title: "在所选工程生成转换产物",
            disabled: busy || !target || !slug.trim(),
            className: "h-7 gap-1 rounded-full px-2.5 text-xs",
            onClick: launchWorkshop,
            children: [svgIcon("M6 4l14 8-14 8V4z"), Q.jsx("span", { children: "转换" })],
          }),
          product?.mountOffer && Q.jsx(u,{"aria-label":"挂载到当前工程",disabled:busy,onClick:async()=>{
            setBusy(true);
            try{
              const data=await request("lab-resources",{project:target,op:"paper2agent-mount",args:product.mountOffer});
              setStatus("工程已登记 "+[data.skill,data.connector?.name].filter(Boolean).join(" · ")+(data.connector?"；执行须匹配宿主授权":""));
            }catch(err){setStatus(err.message);}finally{setBusy(false);}
          },children:"挂载到当前工程"}),
          product?.mcpServerPath && Q.jsx("code",{children:product.pythonRuntime}),
          status && Q.jsx("span", { role: "status", className: "text-muted-foreground", children: status }),
        ],
      }),
    ],
  });
}
export function Laboratory(props) {
  return Q.jsxs("div", {
    className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden",
    children: [Q.jsx(Paper2AgentWorkshopBar, { ...props }), Q.jsx(QualityPanel,{...props}), Q.jsx(BaseLaboratory, { ...props })],
  });
}
