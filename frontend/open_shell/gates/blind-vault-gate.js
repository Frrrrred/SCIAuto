// Critical Node ③ Gate: Encrypted Holdout Test-Set Blind Vault (Visual Shield Tile + Collapsible Seal Drawer).
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { LockVaultSvg, UnlockVaultSvg, PlusSvg, CloseXSvg } from "./sciauto-icons.js";
import { ProjectPathPickerField } from "../components/member-picker-field.js";

const React = react(),
  h = React.createElement;

function VaultShieldEmblem({ sealed = false }) {
  return h(
    "span",
    { "data-vault-emblem": "true", className: "sciauto-radial-wrap", style: { width: "36px", height: "36px" }, "aria-hidden": "true" },
    h(
      "svg",
      { xmlns: "http://www.w3.org/2000/svg", viewBox: "0 0 36 36", fill: "none", className: "size-full" },
      sealed && h("circle", { cx: 18, cy: 18, r: 16, fill: "var(--accent-emerald)", fillOpacity: 0.14, className: "sciauto-node-pulse" }),
      h("path", {
        d: "M18 4l11 4.2v8.3c0 7.2-4.7 12.6-11 15.2C11.7 29.1 7 23.7 7 16.5V8.2L18 4Z",
        fill: sealed ? "var(--starter-sage-bg)" : "var(--muted)",
        stroke: sealed ? "var(--accent-emerald)" : "var(--border)",
        strokeWidth: 1.6,
      }),
      h("rect", {
        x: 13.5,
        y: 16.5,
        width: 9,
        height: 7,
        rx: 1.8,
        stroke: sealed ? "var(--accent-emerald)" : "var(--muted-foreground)",
        strokeWidth: 1.5,
      }),
      h("path", {
        d: sealed ? "M15.2 16.5v-2.2a2.8 2.8 0 0 1 5.6 0v2.2" : "M15.2 16.5v-2.2a2.8 2.8 0 0 1 5.1-1.2",
        stroke: sealed ? "var(--accent-emerald)" : "var(--muted-foreground)",
        strokeWidth: 1.5,
        strokeLinecap: "round",
      }),
    ),
  );
}

export function BlindVaultCard({ project, spotlight = false, request, writable, onVaultChanged }) {
  const [vault, setVault] = React.useState({ lockedPaths: [], locks: [], auditTrail: [], candidateFiles: [] });
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  const [sealPath, setSealPath] = React.useState("");
  const [sealReason, setSealReason] = React.useState("统计方案与主模型冻结前盲法封存");
  const [unsealingPath, setUnsealingPath] = React.useState("");
  const [approvedBy, setApprovedBy] = React.useState("");
  const [unsealReason, setUnsealReason] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState("");
  const [err, setErr] = React.useState("");

  const loadVault = React.useCallback(async () => {
    if (!project?.id || !request) return;
    try {
      const res = await request("lab-resources", {
        project: project.id,
        op: "r18-front",
        args: { action: "blind-vault", vaultOp: "status" },
      });
      if (res?.ok) {
        setVault(res);
        onVaultChanged?.(res.lockedPaths || []);
      }
    } catch {
      // ignore initial status error
    }
  }, [project?.id, request, onVaultChanged]);

  React.useEffect(() => {
    loadVault();
  }, [project?.id]);

  async function handleSeal(e) {
    e.preventDefault();
    if (!project?.id || !sealPath.trim() || busy) return;
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      await request("lab-resources", {
        project: project.id,
        op: "r18-front",
        args: { action: "blind-vault", vaultOp: "seal", path: sealPath.trim(), reason: sealReason.trim() },
      });
      setSealPath("");
      setDrawerOpen(false);
      setMsg("已移入工作区外盲法保险库");
      await loadVault();
    } catch (ex) {
      setErr(ex?.message || "封存盲法保留集失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleUnseal(e) {
    e.preventDefault();
    if (!project?.id || !unsealingPath || !approvedBy.trim() || !unsealReason.trim() || busy) return;
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      await request("lab-resources", {
        project: project.id,
        op: "r18-front",
        args: {
          action: "blind-vault",
          vaultOp: "unseal",
          path: unsealingPath,
          approvedBy: approvedBy.trim(),
          rationale: unsealReason.trim(),
        },
      });
      setUnsealingPath("");
      setUnsealReason("");
      setMsg("已完成揭盲审计并原字节恢复");
      await loadVault();
    } catch (ex) {
      setErr(ex?.message || "正式揭盲失败");
    } finally {
      setBusy(false);
    }
  }

  const locked = vault.lockedPaths || [];
  const candidates = vault.candidateFiles || [];

  return h(
    "section",
    {
      "data-blind-vault": "true",
      "data-tour-anchor": "vault",
      "data-tour-spotlight": spotlight ? "true" : undefined,
      className: "sciauto-rail-card space-y-2.5 text-xs",
    },
    h(
      "div",
      { className: "flex items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-2.5 min-w-0" },
        h(VaultShieldEmblem, { sealed: locked.length > 0 }),
        h(
          "div",
          { className: "min-w-0" },
          h("h2", { className: "truncate font-semibold text-foreground" }, "测试集封存"),
        ),
      ),
      h(
        "div",
        { className: "flex items-center gap-1 shrink-0" },
        h(
          "span",
          {
            className: locked.length
              ? "sciauto-chip border border-emerald-500/40 font-mono text-emerald-600"
              : "sciauto-chip font-mono",
          },
          locked.length ? `已封 ${locked.length}` : "0",
        ),
        writable &&
          h(
            "button",
            {
              type: "button",
              "aria-label": drawerOpen ? "收起盲法封存表单" : "新增盲法测试集封存",
              title: drawerOpen ? "收起" : "封存保留测试集",
              onClick: () => setDrawerOpen((v) => !v),
              className: `sciauto-icon-action ${drawerOpen ? "sciauto-icon-action-active" : ""}`.trim(),
            },
            drawerOpen ? h(CloseXSvg, { className: "size-3.5" }) : h(PlusSvg, { className: "size-3.5" }),
          ),
      ),
    ),
    msg && h("p", { role: "status", className: "rounded-lg px-2.5 py-1 sciauto-banner-ok" }, msg),
    err && h("p", { role: "alert", className: "rounded-lg px-2.5 py-1 sciauto-banner-error" }, err),
    writable &&
      candidates.length > 0 &&
      h(
        "div",
        { className: "flex flex-wrap items-center gap-1" },
        candidates.slice(0, 8).map((rel) =>
          h(
            "button",
            {
              key: rel,
              type: "button",
              title: `点击准备封存 ${rel}`,
              onClick: () => {
                setSealPath(rel);
                setDrawerOpen(true);
              },
              className: `sciauto-micro-chip font-mono ${sealPath === rel && drawerOpen ? "border-emerald-500/40 text-emerald-600" : ""}`.trim(),
            },
            h(LockVaultSvg, { className: "size-2.5 inline-block mr-1" }),
            rel,
          ),
        ),
      ),
    writable &&
      drawerOpen &&
      h(
        "form",
        { onSubmit: handleSeal, className: "sciauto-drawer-card space-y-2" },
        h(ProjectPathPickerField, {
          project,
          request,
          mode: "file",
          ariaLabel: "待封存保留集路径",
          required: true,
          placeholder: "选择或输入保留测试集路径（如 data/holdout.csv）",
          value: sealPath,
          onChange: setSealPath,
        }),
        h(
          "div",
          { className: "flex items-center gap-1.5" },
          h("input", {
            "aria-label": "盲法封存原因",
            placeholder: "封存说明…",
            value: sealReason,
            onChange: (e) => setSealReason(e.target.value),
            className: "min-w-0 flex-1 text-xs",
          }),
          h(
            Button,
            { type: "submit", size: "sm", variant: "default", disabled: busy || !sealPath.trim(), className: "rounded-full shrink-0" },
            h(LockVaultSvg, { className: "size-3.5" }),
            "封存",
          ),
        ),
      ),
    locked.length > 0 &&
      h(
        "div",
        { className: "space-y-1.5" },
        locked.map((lp) =>
          h(
            "div",
            { key: lp, className: "sciauto-topo-tile" },
            h(
              "span",
              { className: "inline-flex min-w-0 items-center gap-2 font-mono text-xs text-foreground" },
              h("span", { className: "sciauto-led sciauto-led-ok", "aria-hidden": "true" }),
              h("span", { className: "truncate" }, lp),
            ),
            writable &&
              h(
                "button",
                {
                  type: "button",
                  "aria-label": unsealingPath === lp ? `取消揭盲 ${lp}` : `申请揭盲 ${lp}`,
                  title: unsealingPath === lp ? "取消" : "申请正式揭盲",
                  onClick: () => setUnsealingPath(unsealingPath === lp ? "" : lp),
                  className: `sciauto-icon-action ${unsealingPath === lp ? "sciauto-icon-action-active" : ""}`.trim(),
                },
                h(UnlockVaultSvg, { className: "size-3.5" }),
              ),
          ),
        ),
      ),
    unsealingPath &&
      h(
        "form",
        { onSubmit: handleUnseal, className: "sciauto-drawer-card space-y-2 border-amber-500/40" },
        h("strong", { className: "block font-mono text-amber-500" }, `揭盲审计 · ${unsealingPath}`),
        h(
          "div",
          { className: "sciauto-form-grid" },
          h("input", {
            "aria-label": "揭盲批准人",
            required: true,
            placeholder: "批准人标识",
            value: approvedBy,
            onChange: (e) => setApprovedBy(e.target.value),
            className: "text-xs",
          }),
          h("input", {
            "aria-label": "正式揭盲理由",
            required: true,
            placeholder: "揭盲依据（如主模型已冻结）",
            value: unsealReason,
            onChange: (e) => setUnsealReason(e.target.value),
            className: "text-xs",
          }),
        ),
        h(
          "div",
          { className: "flex justify-end" },
          h(
            Button,
            { type: "submit", size: "sm", variant: "default", disabled: busy || !approvedBy.trim() || !unsealReason.trim(), className: "rounded-full" },
            "确认揭盲",
          ),
        ),
      ),
  );
}
