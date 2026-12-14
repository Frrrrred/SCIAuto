// Dedicated First-Class Methodology Skills Center (/skills).
// Taxonomy filtering, structured GitHub & Zip archive preflight tables (zero raw JSON.stringify), and 1-click @skill invocation.
import { n as react } from "./sciauto-jsx-runtime.js";
import { AccessibleTabs, WorkspaceHeader } from "../components/tabs.js";
import { renderMarkdownBlocks } from "../components/streaming-markdown.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { SearchLensSvg, GitBranchSvg, SendPromptSvg, BookSvg, EditPenSvg, CitationSealSvg,
  ChartSvg, CodeSvg, TargetSvg, PeerReviewSvg } from "./sciauto-icons.js";
import { EcosystemHubPanel } from "../../ui/ecosystem-manager.js";

const React = react(),
  h = React.createElement;

const SKILL_CATEGORIES = [
  ["all", "全部技能"],
  ["literature", "文献与引文"],
  ["writing", "论文写作与审稿"],
  ["stats", "统计与实验设计"],
  ["figure", "科学绘图与可视化"],
  ["engineering", "代码与可复现"],
];

// Only the packaged catalogue owns these labels. Project entries may shadow the same slugs.
const BUILTIN_LABELS = new Map([
  ["sciauto-academic-writing-deai", ["writing", "论文写作与润色", "润色中英文稿件，核对改写前后的数字和引文。"]],
  ["sciauto-autoresearch-ledger", ["stats", "实验迭代记录", "记录每轮实验的取舍，比较不同随机种子下的结果。"]],
  ["sciauto-claim-release-gate", ["writing", "投稿前证据核查", "逐条核对论点、来源与图表，找出需要重新验证的材料。"]],
  ["sciauto-cli-tool-wrapper", ["engineering", "命令行工具封装", "将常用分析步骤封装为可试运行、可校验输出的命令。"]],
  ["sciauto-dag-orchestration", ["engineering", "研究工作流编排", "按依赖关系安排并行任务，从中断处恢复工作流。"]],
  ["sciauto-idea-mve", ["stats", "选题与最小可行实验", "把研究想法转为可检验的假设，设计低成本的先导实验。"]],
  ["sciauto-karpathy-clean-code", ["engineering", "代码精简与测试", "先用测试明确预期，再做局部修改并检查复杂度。"]],
  ["sciauto-literature-audit", ["literature", "文献检索与引文核查", "检索原始文献，定位支持或反驳论点的段落。"]],
  ["sciauto-office-hours-gate", ["stats", "研究需求澄清", "梳理目标与关键假设，比较可选方案后再决定。"]],
  ["sciauto-rigor-repro", ["engineering", "代码与结果复现", "按仓库说明复现实验，核查分析过程并记录文件校验值。"]],
  ["sciauto-scholar-peer-review", ["writing", "模拟同行评审", "对照公式、代码与引用提出审稿意见，跟踪修改结果。"]],
  ["sciauto-submission-backward-plan", ["writing", "投稿倒排计划", "从截稿日倒推实验、写作和审阅时间，预留修改余量。"]],
]);

function catalogEntry(item, builtin) {
  if (typeof item?.slug !== "string" || !item.slug) throw Error("技能缺少标识");
  const labels = builtin && BUILTIN_LABELS.get(item.slug);
  if (!labels) return { ...item, _cat:classifySkill(item), _packaged:false };
  const [_cat, name, description] = labels;
  return { ...item, _cat, name, description, _packaged:true, originalDescription:item.description };
}

function skillDetails(sk) {
  const raw = typeof sk.body === "string" ? sk.body : "";
  const body = raw.replace(/^\uFEFF?---[ \t]*\r?\n[\s\S]*?\r?\n---[ \t]*(?:\r?\n|$)/, "").trim();
  const wrap = {overflow:"auto", overflowWrap:"anywhere", whiteSpace:"pre-wrap"};
  return h("div", {className:"min-w-0 space-y-1.5"},
    h("code", {className:"text-[11px] text-muted-foreground", style:{overflowWrap:"anywhere"}}, "@skill:"+sk.slug),
    h("div", {"data-skill-readable":sk.slug, tabIndex:0, className:"max-h-48 text-xs leading-relaxed",
      style:wrap, "aria-label":`${sk.name || sk.slug} 的详细说明`},
      sk._packaged && body ? renderMarkdownBlocks(body) : body || sk.description || "暂无详细说明。"),
    raw && h("details", {className:"sciauto-disclosure"},
      h("summary", null, "查看 SKILL.md 原文"),
      h("pre", {className:"sciauto-code-block max-h-48", tabIndex:0, style:wrap}, raw)));
}

function classifySkill(sk = {}) {
  const s = `${sk.slug || ""} ${sk.name || ""} ${sk.description || ""}`.toLowerCase();
  if (/cit|lit|ref|paper|arxiv|pubmed|openalex|zotero|文献|引文/.test(s)) return "literature";
  if (/writ|polish|humaniz|response|reviewer|manuscript|写作|润色|审稿|手稿/.test(s)) return "writing";
  if (/stat|mve|idea|model|protocol|diagnos|统计|实验|假设|建模/.test(s)) return "stats";
  if (/fig|plot|diagram|ppt|image|visual|图|视|幻灯/.test(s)) return "figure";
  if (/code|tdd|git|bench|repro|cli|schema|代码|测试|复现/.test(s)) return "engineering";
  return "stats";
}

function pickSkillGlyph(cat) {
  if (cat === "literature") return CitationSealSvg;
  if (cat === "writing") return EditPenSvg;
  if (cat === "figure") return ChartSvg;
  if (cat === "engineering") return CodeSvg;
  if (cat === "stats") return TargetSvg;
  return PeerReviewSvg;
}

export function StructuredSkillProposalCard({ proposal }) {
  if (!proposal) return null;
  if (proposal.error) {
    return h("p", { role: "alert", className: "rounded-lg px-2.5 py-1.5 sciauto-banner-error" }, proposal.error);
  }
  const files = Array.isArray(proposal.files) ? proposal.files : [];
  const conflicts = Array.isArray(proposal.conflicts) ? proposal.conflicts : [];
  return h(
    "div",
    { className: "space-y-1.5 rounded-xl border p-2.5 text-xs" },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h("strong", { className: "text-foreground" }, `预检通过：${proposal.name || proposal.slug || "待安装技能"}`),
      proposal.commit && h("code", { className: "sciauto-chip font-mono" }, String(proposal.commit).slice(0, 10)),
    ),
    proposal.description && h("p", { className: "text-[11px] text-muted-foreground" }, proposal.description),
    files.length > 0 &&
      h(
        "div",
        { className: "flex flex-wrap gap-1" },
        files.slice(0, 12).map((f, i) => h("code", { key: i, className: "sciauto-chip font-mono text-[10px]" }, typeof f === "string" ? f : f.path || f.name)),
      ),
    conflicts.length > 0 &&
      h(
        "div",
        { role: "alert", className: "rounded-lg px-2 py-1 sciauto-banner-warn" },
        `检测到 ${conflicts.length} 个同名文件冲突：${conflicts.join(", ")}`,
      ),
  );
}

export function StructuredSkillReceiptCard({ receipt }) {
  if (!receipt || typeof receipt !== "object") return null;
  const rows = [
    ["来源地址", receipt.url || receipt.repo || receipt.source || "本地归档包"],
    ["版本指纹", receipt.commit || receipt.sha256 || receipt.version || "-"],
    ["子目录", receipt.directory || receipt.slug || "-"],
    ["安装时间", receipt.installedAt || receipt.updatedAt || "-"],
  ];
  return h(
    "table",
    { className: "sciauto-booktabs-table my-1" },
    h(
      "tbody",
      null,
      rows.map(([k, v]) =>
        h(
          "tr",
          { key: k },
          h("td", { className: "text-muted-foreground" }, k),
          h("td", { className: "font-mono" }, String(v)),
        ),
      ),
    ),
  );
}

const CATALOG_STATUS = { loading: "加载中", failed: "加载失败", denied: "无权限" };

export function useSkillCatalog(pid, request, sessionId = "") {
  const [saved, setSaved] = React.useState(null);
  const [revision, setRevision] = React.useState(0);
  const catalog = saved?.pid === pid ? saved : { status: "loading", items: [] };
  React.useEffect(() => {
    if (!request) return;
    let active = true;
    const previous = catalog.items;
    setSaved({ pid, status: "loading", items: previous });
    Promise.all([
      request("lab-resources", { project: pid, op: "r18-front", args: { action: "builtin-skills", includeBody: true } }),
      pid ? request("lab-catalog", { project: pid }) : { items: [] },
    ]).then(([builtin, local]) => {
      if (!active) return;
      if (!Array.isArray(builtin?.items) || !Array.isArray(local?.items)) throw Error("技能目录响应不完整");
      const bySlug = new Map();
      for (const item of builtin.items) bySlug.set(item?.slug, catalogEntry(item,true));
      for (const item of local.items) bySlug.set(item?.slug, catalogEntry(item,false));
      setSaved({ pid, status: "complete", items: [...bySlug.values()] });
    }).catch(error => {
      if (!active) return;
      const denied = error?.status === 403 || error?.status === 401;
      setSaved({ pid, status: denied ? "denied" : "failed", items: denied ? [] : previous,
        error: error?.message || "加载技能目录失败" });
    });
    return () => { active = false; };
  }, [pid, request, sessionId, revision]);
  const label = catalog.status === "complete" ? catalog.items.length : CATALOG_STATUS[catalog.status];
  return { ...catalog, label, refresh: () => setRevision(n => n + 1) };
}

export function SkillsDirectoryWorkspace(props) {
  const pid = props.project?.id || "";
  const catalog = useSkillCatalog(pid, props.request);
  return h(SkillDirectory, { ...props, catalog, key: pid });
}

export function SkillDirectory({ project, request, writable = true, onInsertSkill, catalog, settingsIcon, onMutated, onManageImports }) {
  const pid = project?.id || "";
  const { items: skills, status, label, refresh } = catalog;
  const embedded = Boolean(settingsIcon);
  const [importsLoaded, setImportsLoaded] = React.useState(false);
  const [category, setCategory] = React.useState("all");
  const [query, setQuery] = React.useState("");
  const [selected, setSelected] = React.useState("");
  const [remove, setRemove] = React.useState(null);
  const [repo, setRepo] = React.useState("");
  const [folder, setFolder] = React.useState("");
  const [proposal, setProposal] = React.useState(null);
  const [errMsg, setErrMsg] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const pending = React.useRef(false);
  const canChange = Boolean(pid && writable && !busy && status === "complete");
  function filterBy(category, query) {
    setCategory(category);
    setQuery(query);
    setSelected("");
    setRemove(null);
  }
  function changed() {
    setProposal(null);
    refresh();
    onMutated?.();
  }
  async function act(name, params) {
    if (!canChange || pending.current) return;
    pending.current = true;
    setBusy(true);
    setErrMsg("");
    setProposal(null);
    try {
      const receipt = await request(name, { project: pid, ...params });
      if (name === "github-skill-preview") setProposal(receipt);
      else changed();
    } catch (error) {
      setErrMsg(error?.message || "技能操作失败");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const q = query.trim().toLowerCase();
  const visible = skills.filter(
    (s) =>
      (category === "all" || s._cat === category) &&
      (!q || [s.slug, s.name, s.description, s.originalDescription].some((v) => String(v || "").toLowerCase().includes(q))),
  );

  const canCite = Boolean(writable && onInsertSkill && status === "complete");
  const quickCite = canCite && q && visible.length === 1;
  function cite(skill) {
    if (canCite) onInsertSkill(`@skill:${skill.slug} `);
  }
  function searchKey(e) {
    if (e.isComposing || e.repeat) return;
    if (e.key === "Escape" && query) { e.preventDefault(); filterBy(category,""); }
    if (e.key === "Enter" && quickCite) { e.preventDefault(); cite(visible[0]); }
  }

  return h(
    "div",
    embedded ? { className: "space-y-3 text-xs" } : { "data-surface": "skills", className: "sciauto-studio-canvas space-y-3 text-xs" },
    !embedded && h(WorkspaceHeader, {
      title:"方法学技能库",
      badge:h("span", {className:"sciauto-chip font-mono"}, status === "complete" ? `${label} 项技能` : label),
    }, h(AccessibleTabs, {
      label:"技能分类", activeId:category, onSelect:id => filterBy(id,query), items:SKILL_CATEGORIES,
    })),

    (errMsg || catalog.error) && h("p", { role: "alert", className: "rounded-lg px-3 py-1.5 sciauto-banner-error" },
      errMsg || catalog.error, catalog.error && h(Button, { size: "sm", onClick: refresh }, "重试")),

    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("div",{ className: "sciauto-search-box min-w-0 flex-1", style:{flexBasis:"12rem"} },
        h(SearchLensSvg, { className: "size-3.5" }),
        h("input", {
          "aria-label": "搜索方法学技能",
          value: query,
          onChange: (e) => filterBy(category,e.target.value),
          onKeyDown: searchKey,
          placeholder: embedded ? "搜索技能…" : "按名称、领域或方法关键词搜索技能…",
        })),
      onManageImports && h(Button,{size:"sm",variant:"outline",onClick:onManageImports,disabled:busy},"导入与管理")),

    onManageImports ? null : embedded ? h(EcosystemHubPanel, {project, request, writable, initialZone:"discover", onMutated:changed})
    : h("details", {
      "data-skill-imports":"true", className:"sciauto-disclosure space-y-2",
      onToggle:e => { if (e.currentTarget.open) setImportsLoaded(true); },
    },
      h("summary", null, "导入与管理技能、插件和 MCP 连接器"),
      importsLoaded && h(EcosystemHubPanel, {project, request, writable, initialZone:"discover", onMutated:changed}),
    ),

    pid && writable &&
      h(
        "details",
        { className: "sciauto-disclosure space-y-2" },
        h(
          "summary",
          { className: "inline-flex items-center gap-1.5" },
          h(GitBranchSvg, { className: "size-3.5 text-muted-foreground" }),
          "从 Git 仓库指定提交导入技能",
        ),
        h(
          "div",
          { className: "mt-2 space-y-2" },
          h(
            "div",
            { className: "sciauto-form-grid" },
            h("input", {
              "aria-label": "Git 技能仓库提交 URL",
              value: repo, disabled: busy,
              placeholder: "仓库提交 URL",
              onChange: (e) => {
                setRepo(e.target.value);
                setProposal(null);
              },
              className: "w-full font-mono text-xs",
            }),
            h("input", {
              "aria-label": "技能所在子目录",
              value: folder, disabled: busy,
              placeholder: "技能子目录",
              onChange: (e) => {
                setFolder(e.target.value);
                setProposal(null);
              },
              className: "w-full font-mono text-xs",
            }),
          ),
          h(
            "div",
            { className: "flex flex-wrap items-center gap-1.5" },
            h(Button, {
              size: "sm", variant: "secondary", disabled: !canChange || !repo.trim(),
              onClick: () => act("github-skill-preview", { url: repo, directory: folder }),
            }, embedded ? "预览差异" : "预览文件清单"),
            proposal?.ticket && !proposal.conflicts?.length && h(Button, {
              size: "sm", variant: "default", disabled: !canChange,
              onClick: () => act("github-skill-install", { url: repo, directory: folder, ticket: proposal.ticket }),
            }, "确认安装"),
          ),
          h(StructuredSkillProposalCard, { proposal }),
        ),
      ),

    status === "loading" && h("p", {role:"status", className:"text-muted-foreground"}, "正在读取技能目录…"),
    status === "complete" && (q || category !== "all") && h("div", {
      className:"flex flex-wrap items-center gap-2 text-muted-foreground",
    }, h("span", {role:"status"}, visible.length ? `找到 ${visible.length} 项技能` : "没有匹配的技能。",
        quickCite && " · 按 Enter 引用"),
      h(Button, {size:"sm", variant:"outline", onClick:() => filterBy("all","")}, "清除筛选")),
    status === "complete" && !skills.length && !q && category === "all" &&
      h("div", {className:"flex flex-wrap items-center gap-2 text-muted-foreground"},
        h("span", {role:"status"}, writable ? "技能目录为空，可以从上方导入技能。" : "技能目录为空。"),
        h(Button, {size:"sm", variant:"outline", onClick:refresh}, "刷新目录")),
    h(
      "div",
      { className: "sciauto-surface-grid", style:selected ? {alignItems:"start"} : undefined },
      visible.map((sk) => {
        const Glyph = embedded ? settingsIcon(sk.slug, sk.name) : pickSkillGlyph(sk._cat);
        const expanded = selected === sk.slug;
        const toggle = () => setSelected(expanded ? "" : sk.slug);
        return h(
          "article",
          { key: sk.slug, "data-builtin-skill": sk.slug, className: "sciauto-rail-card flex flex-col justify-between space-y-2.5" },
          h(
            "button",
            { type:"button", className:"sciauto-skill-summary space-y-1.5", onClick:toggle,
              "aria-expanded":expanded, "aria-label":`${expanded ? "收起" : "查看"}技能 ${sk.name || sk.slug}` },
            h(
              "span",
              { className: "flex items-center gap-2" },
              h("span", { "data-skill-icon": "true", className: "sciauto-icon-badge" }, h(Glyph, { className: "size-3.5" })),
              h("strong", { className: "truncate text-foreground" }, sk.name || sk.slug),
              onManageImports && h(BookSvg,{className:"ml-auto size-3.5 shrink-0 text-muted-foreground","aria-hidden":true}),
            ),
            sk.description && h("span", { className: "line-clamp-2 text-[11px] text-muted-foreground" }, sk.description),
          ),
          h(
            "div",
            { className: "flex flex-wrap items-center gap-1.5 pt-0.5" },
            sk.installReceipt &&
              h(
                "details",
                { className: "sciauto-disclosure w-full",
                  onToggle:e => { if (!e.currentTarget.open && remove === sk) setRemove(null); } },
                h("summary", null, embedded ? "安装来源与卸载" : "安装来源与移除"),
                h(StructuredSkillReceiptCard, { receipt: sk.installReceipt }),
                remove === sk
                  ? h("div", {className:"flex flex-wrap items-center gap-1.5"},
                      h("span", {role:"status"}, `移除「${sk.name || sk.slug}」未修改的安装文件？`),
                      h(Button, {size:"sm", variant:"ghost", onClick:() => setRemove(null)}, "取消"),
                      h(Button, {size:"sm", variant:"destructive", disabled:!canChange, onClick:() => {
                        setRemove(null);
                        act("uninstall-project-skill", {slug:sk.slug, version:sk.installReceipt.commit});
                      }}, "确认移除"))
                  : h(Button, {size:"sm", variant:"outline", disabled:!canChange, onClick:() => setRemove(sk)},
                      "移除未修改的安装文件"),
              ),
            h(
              Button,
              { size: "sm", variant: "secondary", disabled:!canCite,
                onClick: () => cite(sk), className: "rounded-full gap-1" },
              h(SendPromptSvg, { className: "size-3" }),
              "引用",
            ),
            !onManageImports && h(
              Button,
              { size: "sm", variant: "ghost", onClick:toggle, "aria-expanded":expanded, className: "rounded-full gap-1" },
              h(BookSvg, { className: "size-3" }),
              expanded ? "收起" : "详情",
            ),
          ),
          expanded && skillDetails(sk),
        );
      }),
    ),
  );
}
