// Dedicated First-Class Agents & Multi-Agent Collaboration Workspace (/agents).
// Combines Subagent Profiles, Manual Task Delegation (/local/delegate), Live Swimlane Steer/Stop/Transcript, and Rule Governance.
import { n as react, ErrorBoundary } from "./sciauto-jsx-runtime.js";
import { AccessibleTabs, WorkspaceHeader } from "../components/tabs.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { LiveAgentsCard } from "./sciauto-context-rail-ext.js";
import { AgentKnotSvg, SendPromptSvg, LayersSvg, SparklesSvg } from "./sciauto-icons.js";
import { makeIntent } from "../api/rpc-client.js";
import { ThreeLayerInstructionsPanel } from "../workspaces/settings-suite.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

export function AgentsCollaborationWorkspace({
  project,
  session,
  railSnap,
  writable = true,
  request,
  onInsertPrompt,
  onMutated,
  onRefreshSession,
  onOpenSession,
  onManageRules,
  delegationDrafts,
}) {
  const pid = project?.id || "";
  const cid = session?.id || "";
  const draftKey = JSON.stringify([pid,cid]);
  // This workbench owns transient drafts. Store only the recipient identity and retry token.
  const saved = delegationDrafts?.get(draftKey);
  const [subTab, setSubTab] = React.useState("agents"); // "agents" | "rules"
  const [selectedProfile, setSelectedProfile] = React.useState(saved?.profile || null);
  const [objective, setObjective] = React.useState(saved?.objective || "");
  const [busy, setBusy] = React.useState(false);
  const [banner, setBanner] = React.useState(null);

  const agentsData = railSnap?.agents || {};
  const customItems = Array.isArray(agentsData?.customAgents?.items) ? agentsData.customAgents.items : [];
  const builtinProfiles = Array.isArray(agentsData?.builtinProfiles) ? agentsData.builtinProfiles : [];

  const allProfiles = React.useMemo(() => [
    ...customItems.filter(p => p.valid !== false && p.filename && p.version).map(p => ({
      id:p.filename, name:p.name, label:`${p.name}（自定义专家）`, version:p.version, description:p.description,
    })),
    ...builtinProfiles.filter(p => p.name).map(p => ({
      id:"builtin:" + p.name, name:p.name, label:`${p.label || p.name}（内置专家）`, description:p.description,
    })),
  ], [customItems, builtinProfiles]);
  const selected = selectedProfile
    ? allProfiles.find(p => p.id === selectedProfile.id && p.version === selectedProfile.version)
    : allProfiles[0];
  const direct = Boolean(cid && selected?.version);
  const pending = React.useRef(saved?.pending || null);
  const sending = React.useRef(false);
  const objectiveField=React.useRef(null);

  function pickProfile(id,focus=false) {
    const profile=allProfiles.find(p=>p.id===id);
    if (!profile || sending.current || !writable) return;
    setSelectedProfile(profile);
    remember(objective,profile);
    if (banner?.tone==="error") setBanner(null);
    if (focus) {
      objectiveField.current?.focus?.({preventScroll:true});
      objectiveField.current?.scrollIntoView?.({block:"nearest"});
    }
  }

  function remember(value, profile) {
    if (!delegationDrafts) return;
    if (!value.trim()) return delegationDrafts.delete(draftKey);
    const recipient = {id:profile?.id,version:profile?.version};
    delegationDrafts.set(draftKey,{objective:value,profile:recipient,pending:pending.current});
  }

  function editObjective(value) {
    // Keep the initial recipient stable if a rail refresh replaces or reorders the profiles.
    if (value.trim() && !selectedProfile) setSelectedProfile(selected);
    remember(value,selectedProfile || selected);
    setObjective(value);
    if (banner?.tone === "error") setBanner(null);
  }

  async function submitDirectDelegation(e) {
    e?.preventDefault?.();
    if (!pid || !selected || !writable || !objective.trim() || sending.current) return;
    if (!direct) {
      if (!onInsertPrompt) return;
      onInsertPrompt(`请委派专家智能体「${selected.name}」执行以下子任务：${objective.trim()}`);
      delegationDrafts?.delete(draftKey);
      setObjective("");
      return;
    }
    const payload = {project:pid, chat:cid, profile:selected.id, version:selected.version, objective:objective.trim()};
    const signature = JSON.stringify(payload);
    if (pending.current?.signature !== signature) pending.current = {signature, intent:makeIntent()};
    remember(objective,selected);
    const submitted = delegationDrafts?.get(draftKey);
    sending.current = true;
    setBusy(true);
    setBanner(null);
    try {
      const child = await request("delegate", {...payload, intent:pending.current.intent});
      if (child?.project !== pid || !child.id) throw Error("未收到子会话确认，请重试");
      if (submitted && delegationDrafts.get(draftKey) === submitted) delegationDrafts.delete(draftKey);
      pending.current = null;
      setObjective("");
      setBanner({tone:"ok", text:`已为「${selected.name}」创建子会话，打开后可继续任务。`, child:child.id});
      onMutated?.();
      onRefreshSession?.();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "委派子智能体任务失败" });
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return h(
    "div",
    { "data-surface": "agents", className: "sciauto-studio-canvas space-y-3 text-xs" },
    h(WorkspaceHeader, {
      title: "智能体",
      badge: h("span", {className:"sciauto-chip font-mono"}, `${allProfiles.length} 位可用专家`),
    }, onManageRules ? h(Button,{size:"sm",variant:"outline",disabled:busy,onClick:onManageRules},
      h(LayersSvg,{className:"size-3.5"}),"管理规则") : h(AccessibleTabs, {
      label: "智能体工作区视图", activeId: subTab, onSelect: setSubTab,
      items: [["agents", "专家与任务", AgentKnotSvg], ["rules", "全局与项目规则", LayersSvg]],
    })),

    banner &&
      h(
        "p",
        {
          role: banner.tone === "error" ? "alert" : "status",
          className: `rounded-lg px-3 py-1.5 ${banner.tone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}`,
        },
        banner.text,
        banner.child && onOpenSession && h(Button, {
          size:"sm", variant:"outline", className:"ml-2", onClick:() => onOpenSession(pid, banner.child),
        }, "打开子会话"),
      ),

    !onManageRules && subTab === "rules"
      ? h(ThreeLayerInstructionsPanel, { project, session, request, writable, onMutated })
      : h(
          "div",
          { className: "space-y-3" },
          pid &&
            (allProfiles.length > 0 || selectedProfile) &&
            h(
              "form",
              { onSubmit: submitDirectDelegation, "data-direct-delegate-form": "true", className: "sciauto-rail-card space-y-2" },
              h(
                "div",
                { className: "flex items-center gap-2" },
                h(SparklesSvg, { className: "size-3.5 text-muted-foreground" }),
                h("strong", { className: "text-foreground" }, direct ? "委派专项研究子任务" : "请专家协助审阅"),
              ),
              h(
                "div",
                { className: "flex flex-wrap items-center gap-2" },
                h(
                  StudioSelect,
                  {
                    "aria-label": "选择委派专家角色",
                    value: selected?.id || "",
                    disabled: busy || !writable || !allProfiles.length,
                    onChange: e=>pickProfile(e.target.value),
                    className: "text-xs",
                  },
                  allProfiles.map((p) => h("option", { key: p.id, value: p.id }, p.label)),
                ),
                h("input", {
                  "aria-label": "委派子任务目标说明",
                  ref: objectiveField,
                  value: objective,
                  disabled: busy || !writable,
                  onChange: (e) => editObjective(e.target.value),
                  placeholder: "任务目标，例如核对表 2 的置信区间",
                  className: "min-w-0 flex-1 text-xs", style:{flexBasis:"12rem"},
                }),
                h(
                  Button,
                  {
                    type: "submit",
                    size: "sm",
                    variant: "default",
                    disabled: busy || !writable || !selected || !objective.trim() || (!direct && !onInsertPrompt),
                    className: "rounded-full gap-1",
                  },
                  h(SendPromptSvg, { className: "size-3" }),
                  busy ? "委派中…" : direct ? (banner?.tone === "error" ? "重新委派" : "立即委派") : "填入对话",
                ),
              ),
              !selected && h("p", {role:"status", className:"text-muted-foreground"},
                "原专家已更新或移除，请重新选择专家。任务目标已保留。"),
              selected?.description && h("p", {className:"text-muted-foreground"}, selected.description),
              !writable
                ? h("p", {className:"text-muted-foreground"}, "当前项目只读，无法委派任务。")
                : selected && !direct && h("p", {className:"text-muted-foreground"}, "任务会填入对话草稿，确认内容后再发送。"),
            ),
          h(
            ErrorBoundary,
            { fallbackTitle: "智能体协作面板加载异常" },
            h(LiveAgentsCard, {
              agents: agentsData,
              project,
              session,
              request,
              writable,
              onPickProfile:writable && pid ? id=>pickProfile(id,true) : undefined,
              pickingDisabled:busy,
              onMutated,
            }),
          ),
        ),
  );
}
