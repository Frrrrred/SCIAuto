"""Bind the installed agent skill list and custom skill detail to project data."""
from pathlib import Path

from local_shell import between

UI = Path(__file__).parent / "ui"


def list_markup(source):
    panel = between(source, "function dQ(", "var fQ = ")
    layout = between(panel, "  return (0, Q.jsxs)(`div`, {", "      (0, Q.jsx)(\n        Ht,")
    for first, stop, binding in [
        ("              s.length > 1 &&", "\n            ],\n          }),\n        ],", "              selector,"),
        ("                            e.kind === `official` &&", "                            (0, Q.jsxs)(`span`, {", ""),
        ("                            n\n                              ? (0, Q.jsx)(`span`, {", "                          ],\n                        }),\n                      ],", "                            skillBadge(t),\n"),
        ("                u &&\n                  (d", "\n              ],\n            }),", ""),
    ]:
        layout = layout.replace(between(layout, first, stop), binding)
    return (layout.replace("onClick: () => w(!0),", "disabled: !p.data?.canInstall, onClick: () => w(true),")
            .replace("e.kind === `official` ? D(t.slug) : k(e.skill)", "k(t)")
            .replace("`${e.kind}/${t.slug}`", "t.slug")
            .replace("p.isError", "p.isError || !project")
            .replace("children: Nt()", "children: p.error || '选择工程以查看已登记的技能'")
            + "    ],\n  });")


def detail_markup(source):
    panel = between(source, "function uQ(", "function dQ(")
    panel = panel.replace("hostId: e, skill: t, onOpenChange: n", "project, request, skill: t, onOpenChange: n, onFiles")
    panel = panel.replace("Lt(e, t?.slug ?? null)", 'useRead(request, "lab-detail", {project,slug:t.slug,stamp:t.stamp})')
    panel = panel.replace("children: kt()", "children: r.error").replace("children: yk()", 'children: t.scope === "host" ? "当前主机的工程均可使用。" : yk()')
    panel = panel.replace("String(r.data.fileCount)", 'r.data.fileCount ?? "未统计"')
    panel = panel.replace("lQ(r.data.sizeBytes)", 'r.data.sizeBytes == null ? "未统计" : lQ(r.data.sizeBytes)')
    options = between(panel, "                              plugins: Gn,", "                              children: r.data.body,")
    panel = panel.replace(options, "").replace("jsx)(Or, {", "jsx)(SkillInstructions, {origin:r.data.origin,").replace("children: r.data.body", "text: r.data.body")
    return panel.replace("children: Qk(),", "children: [Qk(), fileButton(onFiles)],")


def build(view):
    source = (view / "DesktopDownloadProgramDialog-CKlVRmxh.js").read_text(encoding="utf8")
    row = between(source, "function DZ(", "function kZ(")
    row = row.replace("onClick: n,", 'onClick: n, role: "button", tabIndex: 0, onKeyDown: event=>activate(event,n),')
    parts = [between(source, "function CZ(", "function wZ("), between(source, "function TZ(", "function EZ("),
             row, between(source, "function lQ(", "function uQ("), detail_markup(source)]
    return ((UI / "agent-skills.in.js").read_text(encoding="utf8")
            .replace("/* ORIGINAL_PARTS */", "\n".join(parts))
            .replace("/* ORIGINAL_LIST */", list_markup(source)))
