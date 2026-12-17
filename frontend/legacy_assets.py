"""Optional source-tree renderer adapter, excluded from the desktop distribution."""
import json
from pathlib import Path
import re

import local_shell
from local_assets import HERE, OPEN_SHELL_DIR, _brand_icon_assets, _compact_generated_js

CHAT = "chat-CKT6hMyg.js"
SIDEBAR = "sidebar-dwq0w3K0.js"
JSX = "jsx-runtime-DE3RlOCf.js"
STYLES = ("index-BX0A8zDO.css", "_shell-CZ01yID_.css", "chat-DE_nphcM.css", "ChatInput-rzh0CrrH.css", "images-6soyzzwJ.css","ChatFilePreview-BSvQugUh.css")

section = local_shell.between


def personal_labels(code, source):
    import local_desktop_view
    restored = dict(local_desktop_view.labels(source))
    labels = json.loads((HERE/"ui/desktop-labels.json").read_bytes())
    for original in ("当前团队没有可用的主机", "在矢量图编辑器里修改文字、颜色、形状与布局，下载 SVG 或导出 PNG。在任务中使用图像生成功能，作品也会进入团队画廊，方便随时找到并继续使用。"):
        personal = original.replace("当前团队没有可用的主机","没有可用的个人主机").replace("团队画廊","工程图库")
        code = code.replace(original, personal)
        for old, new in zip(restored[original], labels[personal], strict=True):
            code = code.replace(old, new)
    return code


def presentation(view):
    import local_editor
    chat = (view / CHAT).read_text(encoding="utf8")
    entry = (view / "index-DQmpoj2f.js").read_text(encoding="utf8")
    react = section(entry, "var jt = t((e) => {", "function Ft()")
    imports_dom = ('import {t} from "./rolldown-runtime-hePW80VL.js";\n'
           'import {n as u} from "./jsx-runtime-DE3RlOCf.js";\n'
           'import {t as f} from "./react-dom-CBIAH_7q.js";\n')
    dom = f"{imports_dom}{react}\nexport const createRoot = Pt().createRoot;"
    text = "var " + section(chat, "$t = () => `早上好`", ",\n  G = e(u(), 1)").strip() + ";"
    cards = section(chat, "function qv(", "function Cy(")
    heading = "const " + section(chat, "Pe = (0, K.jsxs)(`h1`", ",\n    Fe = ") + ";"
    home = section(chat, "  return e\n    ? (0, K.jsx)(Mv,", "function Iy()")
    project = section(chat, "  return (0, K.jsxs)(`div`, {\n    className: `flex min-h-0 flex-1`", "      e &&\n        l &&")
    title = section(chat, "function Nv(", "function Pv(")
    imports = (HERE / "ui/presenters.in.js").read_text(encoding="utf8")
    imports=imports.replace("/* ORIGINAL_PROJECT_CARDS */",section(chat,"function Lv(","function zv(")+section(chat,"function zv(","\n}")+"\n}")
    result = imports.replace("/* ORIGINAL_STARTERS */", text + cards + section(chat, "function Py()", "function Fy("))
    result = result.replace("/* ORIGINAL_HANDOFF */",local_editor.handoff(view,chat))
    result = result.replace("/* ORIGINAL_HOME */", heading + "\n" + home)
    result = result.replace("/* ORIGINAL_PROJECT */", project + "e && !e.personal && K.jsx(ProjectOverview,{project:e})]});\n}\n" + title)
    result = re.sub("clawsgo", "SCIAuto", result, flags=re.I)
    result = result.replace("认识 SCIAuto 自有模型", "原版模型指南").replace("SCIAuto Science · 自有模型","原版模型参考")
    result = re.sub(r"SCIAuto\s+Science", "SCIAuto", result, flags=re.I)
    result = personal_labels(result, chat)
    return {"sciauto-react.js": dom, "sciauto-presenters.js": result}


def dependencies(names, graph):
    selected = set()
    pending = list(names)
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        selected.add(name)
        pending.extend("assets/" + ref[2:] for ref in graph[name] if ref.startswith("./"))
    return selected


def font_path(ref):
    name = ref.removeprefix("/assets/")
    if not re.fullmatch(r"[\w.-]+\.(woff2?|ttf|otf)", name):
        raise ValueError(f"Unexpected stylesheet asset: {ref}")
    return "assets/" + name


def math_plugin_module(view):
    markdown = (view / "markdown-ClScI5lU.js").read_text(encoding="utf8")
    imports = "\n".join([
        section(markdown, "import {\n  A as ve,", 'import { t as Ie } from "./platform-DfkQbzFd.js";'),
        'import { c as Re } from "./katex-DWOHUIcL.js";',
        "const nt = typeof DOMParser !== 'undefined' ? new DOMParser() : null;",
    ])
    body = section(markdown, "function rt(e, t) {", "var yt = vt()")
    return imports + "\n" + body + "\nexport const mathPlugin = vt({ singleDollarTextMath: true });\n"


def conversation_module(view):
    markdown = (view / "markdown-ClScI5lU.js").read_text(encoding="utf8")
    styles = section(markdown, "  Yf = u(", "\n  );")
    classes = " ".join(re.findall(r"`([^`]*)`", styles))
    code = (HERE / "ui/conversation.js").read_text(encoding="utf8")
    code = code.replace('"" /* ORIGINAL_MARKDOWN_CLASSES */', json.dumps(classes))
    code = code.replace("/* ORIGINAL_MATH_PLUGIN_IMPORT */", 'import { mathPlugin } from "./sciauto-math-plugin.js";')
    code = code.replace("null /* ORIGINAL_STREAMDOWN_PLUGINS */", "{ math: mathPlugin }")
    return code


def add_static_files(base,files):
    for icon in (base/"file-icons").iterdir():
        if icon.suffix==".svg" or icon.name=="LICENSES.txt":
            files["file-icons/"+icon.name]=icon.read_bytes()
    pdf_worker="assets/pdf.worker.min-CLrFZWeq.mjs"
    files[pdf_worker]=(base/pdf_worker).read_bytes()
    for asset in (base/"pdfjs").rglob("*"):
        if asset.is_file():
            files[asset.relative_to(base).as_posix()]=asset.read_bytes()
    for location in ("showcase/shots","resource-logos"):
        for picture in (base / location).glob("*.webp"):
            files[picture.relative_to(base).as_posix()] = picture.read_bytes()


def add_manuscript_controls(generated):
    for module in ("tex-labels","label-navigation","save-build","compile-options","document-devices"):
        generated["sciauto-"+module+".js"]=(HERE/("ui/"+module+".js")).read_text(encoding="utf8")


def add_rule_editor(generated):
    generated["sciauto-rule-editor.js"] = (OPEN_SHELL_DIR / "store/rule-editor.js").read_text(encoding="utf8")
    generated["sciauto-live-execution-hud.js"] = (HERE / "ui/live-execution-hud.js").read_text(
        encoding="utf8"
    ).replace("../open_shell/store/rule-editor.js", "./sciauto-rule-editor.js")


def product_files(home):
    import local_agent_skills
    import local_alignment_view
    import local_array_view
    import local_connector_view
    import local_conversation
    import local_desktop_view
    import local_editor
    import local_git_renderer
    import local_hosts_view
    import local_laboratory
    import local_mesh_view
    import local_molecule_view
    import local_panels
    import local_point_view
    import local_subagent_view
    import local_ticket_view
    import local_tree_view
    import local_vnc_view
    import local_volume_view
    view = home / "views/src/assets"
    base = home / "src"
    graph = json.loads((home / "module-index.json").read_bytes())
    generated = presentation(view)
    generated.update(local_editor.modules(view))
    generated["sciauto-shell.js"] = local_shell.module(view)
    generated["sciauto-command.js"] = local_shell.search_module(view)
    generated["sciauto-lab-resources.js"] = local_shell.laboratory(view)
    generated["sciauto-lab-icons.js"] = local_laboratory.icon_arrays(view)
    generated["sciauto-lab-taxonomy.js"] = local_laboratory.taxonomy(view)
    generated["sciauto-use-read.js"] = (HERE / "ui/use-read.js").read_text(encoding="utf8")
    generated["sciauto-lab-skills.js"] = local_laboratory.skills_view(view)
    generated["sciauto-lab.js"] = local_laboratory.page(view)
    generated["sciauto-skill-install.js"] = local_laboratory.install_view(view)
    generated["sciauto-templates.js"] = local_panels.image_library(view)
    generated["sciauto-images.js"] = local_panels.images(view)
    generated["sciauto-image-references.js"] = (HERE/"ui/image-references.js").read_text(encoding="utf8")
    generated["sciauto-vectors.js"] = local_panels.vectors(view)
    generated["sciauto-pdf-markup.js"]=(HERE/"ui/pdf-markup.js").read_text(encoding="utf8")
    generated["sciauto-scan-receipts.js"]=(HERE/"ui/scan-receipts.js").read_text(encoding="utf8")
    add_manuscript_controls(generated)
    generated["sciauto-project-bibtex.js"]=(HERE/"ui/project-bibtex.js").read_text(encoding="utf8")
    generated["sciauto-manuscript-files.js"]=(HERE/"ui/manuscript-files.js").read_text(encoding="utf8")
    generated["sciauto-git-original.js"]=local_git_renderer.module(view)
    generated["sciauto-proposal.js"]=(HERE/"ui/proposal.js").read_text("utf8")
    generated["sciauto-tickets.js"]=(HERE/"ui/tickets.js").read_text("utf8")
    generated["sciauto-ticket-thread.js"]=(HERE/"ui/ticket-thread.js").read_text("utf8")
    generated["sciauto-ticket-form.js"]=local_ticket_view.form(view)
    generated["sciauto-edit-rounds.js"]=(HERE/"ui/edit-rounds.js").read_text("utf8")
    generated["sciauto-checkpoint-history.js"]=(HERE/"ui/checkpoint-history.js").read_text("utf8")
    generated["sciauto-git-snapshots.js"]=(HERE/"ui/git-snapshots.js").read_text("utf8").replace(
        "./checkpoint-history.js", "./sciauto-checkpoint-history.js")
    generated["sciauto-git-view.js"]=(HERE/"ui/git-view.js").read_text("utf8")
    generated["sciauto-research.js"]=(HERE/"ui/research.js").read_text(encoding="utf8")
    generated["sciauto-public-literature.js"]=(HERE/"ui/public-literature.js").read_text(encoding="utf8")
    generated["sciauto-paper-shelf.js"]=(HERE/"ui/paper-shelf.js").read_text(encoding="utf8")
    generated["sciauto-review-evidence.js"]=(HERE/"ui/review-evidence.js").read_text(encoding="utf8")
    generated["sciauto-project-reading.js"]=(HERE/"ui/project-reading.js").read_text(encoding="utf8")
    generated["sciauto-paper-attachments.js"]=(HERE/"ui/paper-attachments.js").read_text(encoding="utf8")
    generated["sciauto-jsx-runtime.js"] = (
        'export * from "./jsx-runtime-DE3RlOCf.js";\n'
        'import {t as _sciautoReactDom} from "./react-dom-CBIAH_7q.js";\n'
        "export const createPortal = (vnode, container, key) => _sciautoReactDom().createPortal(vnode, container, key);\n"
    )
    generated["sciauto-button-primitive.js"] = 'export * from "./button-4oBJJClv.js";\n'
    generated["figure-package.js"] = (HERE/"ui/figure-package.js").read_text(encoding="utf8")
    generated["sciauto-panel-redraw.js"] = (HERE/"ui/panel-redraw.js").read_text(encoding="utf8")
    generated["sciauto-icons.js"] = (HERE/"ui/icons.js").read_text(encoding="utf8")
    generated["sciauto-mrc-volume.js"] = (HERE/"ui/mrc-volume.mjs").read_text(encoding="utf8")
    generated["sciauto-science-viewers.js"] = (HERE/"ui/science-viewers.js").read_text(encoding="utf8")
    generated["sciauto-harness-board.js"] = (HERE/"ui/harness-board.js").read_text(encoding="utf8")
    generated["sciauto-notebook-widgets.js"] = (HERE/"ui/notebook-widgets.js").read_text(encoding="utf8")
    generated["sciauto-notebook-images.js"] = (HERE/"ui/notebook-images.js").read_text(encoding="utf8")
    generated["sciauto-notebook.js"] = (HERE/"ui/notebook.js").read_text(encoding="utf8")
    generated["sciauto-python-analysis.js"] = (HERE/"ui/python-analysis.js").read_text(encoding="utf8")
    generated["sciauto-data-clean.js"] = (HERE/"ui/data-clean.js").read_text(encoding="utf8")
    generated["sciauto-sav-dictionary.js"] = (HERE/"ui/sav-dictionary.js").read_text(encoding="utf8")
    generated["sciauto-data-figures.js"] = (HERE/"ui/data-figures.js").read_text(encoding="utf8")
    generated["sciauto-replay.js"] = (HERE/"ui/replay.js").read_text(encoding="utf8")
    generated["sciauto-gallery.js"] = local_panels.gallery(view)
    generated["sciauto-connectors.js"] = local_connector_view.module(view)
    generated["sciauto-dynamic-mcp.js"] = (HERE / "ui/dynamic-mcp.js").read_text(encoding="utf8")
    generated["sciauto-subagents.js"] = local_subagent_view.module(view)
    generated["sciauto-subagent-lanes.js"] = (HERE / "open_shell/subagents-open.js").read_text(encoding="utf8")
    generated["sciauto-agent.js"] = local_panels.agent(view)
    generated["sciauto-agent-instructions.js"] = local_panels.instructions(view)
    generated["sciauto-instruction-editor.js"] = (HERE/"ui/instruction-editor.mjs").read_text(encoding="utf8")
    generated["sciauto-agent-skills.js"] = local_agent_skills.build(view)
    generated["sciauto-thumbnails.js"], thumbnails = local_panels.thumbnails(home)
    generated["sciauto-navigation.js"] = (HERE / "ui/navigation.js").read_text(encoding="utf8")
    generated["sciauto-goals.js"] = (HERE / "ui/goals.js").read_text(encoding="utf8")
    generated["sciauto-command-card.js"] = (HERE / "ui/command-card.js").read_text(encoding="utf8")
    generated["sciauto-edit-conflict.js"] = (HERE / "ui/edit-conflict.js").read_text(encoding="utf8")
    generated["sciauto-file-changes.js"] = (HERE / "ui/file-changes.js").read_text(encoding="utf8")
    generated["sciauto-review-comments.js"] = (HERE / "ui/review-comments.js").read_text(encoding="utf8")
    generated["sciauto-quota-observation.js"] = (HERE / "ui/quota-observation.js").read_text(encoding="utf8")
    generated["sciauto-context-meter.js"] = (HERE / "ui/context-meter.js").read_text(encoding="utf8")
    generated["sciauto-original-diff.js"] = local_conversation.diff_body(view)
    generated["sciauto-terminal-body.js"] = local_conversation.terminal_body(view)
    generated["sciauto-studio-workspace.js"] = (HERE / "ui/studio-workspace.js").read_text(encoding="utf8")
    generated["sciauto-event-stream.js"] = (HERE / "ui/event-stream.js").read_text(encoding="utf8")
    generated["sciauto-context-rail.js"] = (HERE / "ui/context-rail.js").read_text(encoding="utf8")
    generated["sciauto-context-rail-ext.js"] = (HERE / "ui/context-rail-ext.js").read_text(encoding="utf8")
    generated["sciauto-side-chat.js"] = (HERE / "ui/side-chat.js").read_text(encoding="utf8")
    generated["sciauto-dag-workflow.js"] = (HERE / "ui/dag-workflow.js").read_text(encoding="utf8")
    generated["experiment-history.js"] = (HERE / "ui/experiment-history.js").read_text(encoding="utf8")
    generated["program-progress.js"] = (HERE / "ui/program-progress.js").read_text(encoding="utf8")
    generated["program-review.js"] = (HERE / "ui/program-review.js").read_text(encoding="utf8")
    generated["workflow-recompute.js"] = (HERE / "ui/workflow-recompute.js").read_text(encoding="utf8")
    for module in ("workflow-versions.js", "workflow-publication.js", "semantic-comparison.js"):
        generated[module] = (HERE / "ui" / module).read_text(encoding="utf8")
    generated["sciauto-process-monitor.js"] = (HERE / "ui/process-monitor.js").read_text(encoding="utf8")
    generated["environment-checks.js"] = (HERE / "ui/environment-checks.js").read_text(encoding="utf8")
    generated["mac-typst.js"] = (HERE / "ui/mac-typst.js").read_text(encoding="utf8")
    generated["science-packages.js"] = (HERE / "ui/science-packages.js").read_text(encoding="utf8")
    generated["local-proxy.js"] = (HERE / "ui/local-proxy.js").read_text(encoding="utf8")
    generated["sciauto-terminal-drawer.js"] = (HERE / "ui/terminal-drawer.js").read_text(encoding="utf8")
    generated["sciauto-prose-craft.js"] = (HERE / "ui/prose-craft.js").read_text(encoding="utf8")
    generated["sciauto-model-picker.js"] = (HERE / "ui/model-picker.js").read_text(encoding="utf8")
    generated["sciauto-ecosystem-manager.js"] = (HERE / "ui/ecosystem-manager.js").read_text(encoding="utf8")
    generated["sciauto-release-center.js"] = (HERE / "ui/release-center.js").read_text(encoding="utf8")
    generated["sciauto-studio-primitives.js"] = (HERE / "ui/studio-primitives.js").read_text(encoding="utf8")
    generated["sciauto-tabs.js"] = (OPEN_SHELL_DIR / "components/tabs.js").read_text(encoding="utf8")
    generated["sciauto-mission-and-automations.js"] = (HERE / "ui/mission-and-automations.js").read_text(
        encoding="utf8"
    ).replace("../open_shell/components/tabs.js", "./sciauto-tabs.js")
    add_rule_editor(generated)
    generated["sciauto-generative-artifacts.js"] = (HERE / "ui/generative-artifacts.js").read_text(encoding="utf8")
    generated["sciauto-inline-selection-edit.js"] = (HERE / "ui/inline-selection-edit.js").read_text(encoding="utf8")
    generated["sciauto-split-diff-reviewer.js"] = (HERE / "ui/split-diff-reviewer.js").read_text(encoding="utf8")
    generated["sciauto-app.js"] = (HERE / "ui/app.js").read_text(encoding="utf8")
    generated["sciauto-file-tabs.js"] = local_conversation.preview_tabs(view)
    generated["sciauto-hosts.js"] = local_hosts_view.module(view)
    generated["sciauto-molecule-input.js"] = (HERE/"ui/molecule-input.mjs").read_text("utf8")
    generated["sciauto-array-index.js"] = (HERE/"ui/array-index.mjs").read_text("utf8")
    generated["sciauto-mesh-metrics.js"] = (HERE/"ui/mesh-metrics.mjs").read_text("utf8")
    generated["sciauto-point-cloud.js"] = (HERE/"ui/point-cloud.mjs").read_text("utf8")
    generated["sciauto-point-inspector.js"] = (HERE/"ui/point-inspector.js").read_text("utf8")
    generated["sciauto-alignment.js"] = (HERE/"ui/alignment.js").read_text("utf8")
    generated["sciauto-alignment-selection.js"] = (HERE/"ui/alignment-selection.mjs").read_text("utf8")
    generated["sciauto-tree-folding.js"] = (HERE/"ui/tree-folding.mjs").read_text("utf8")
    generated["sciauto-tree-branches.js"] = (HERE/"ui/tree-branches.js").read_text("utf8")
    generated["sciauto-molecule.js"] = (HERE/"ui/molecule.js").read_text("utf8")
    generated["sciauto-host-move.js"] = (HERE/"ui/host-move.js").read_text("utf8")
    generated["sciauto-host-copy.js"] = (HERE/"ui/host-copy.js").read_text("utf8")
    generated["sciauto-host-delete.js"] = (HERE/"ui/host-delete.js").read_text("utf8")
    generated["sciauto-host-rename.js"] = (HERE/"ui/host-rename.js").read_text("utf8")
    generated["sciauto-host-create.js"] = (HERE/"ui/host-create.js").read_text("utf8")
    generated["sciauto-host-watch.js"] = (HERE/"ui/host-watch.mjs").read_text(encoding="utf8")
    generated["sciauto-host-icons.js"] = local_hosts_view.file_icons(view)
    generated["sciauto-host-pdf.js"] = local_hosts_view.pdf_view(view)
    generated["sciauto-host-media.js"] = local_hosts_view.media_view(view)
    generated["sciauto-actions.js"] = local_conversation.actions(view)
    generated["sciauto-session-menu.js"] = local_conversation.menu(view)
    generated["sciauto-tool-permissions.js"] = local_conversation.permission_card(view)
    generated["sciauto-math-plugin.js"] = math_plugin_module(view)
    generated["sciauto-conversation.js"] = conversation_module(view)
    generated["sciauto-chat-state.js"] = (HERE / "ui/chat-state.mjs").read_text(encoding="utf8")
    for name in ("sciauto-model-picker.js", "sciauto-session-menu.js"):
        generated[name] = generated[name].replace('"./chat-state.mjs"', '"./sciauto-chat-state.js"')
    generated = {key: re.sub(r"(?:SCIAuto|ClawsGO)\s+Science", "SCIAuto", code, flags=re.I) for key, code in generated.items()}
    generated = {key:local_desktop_view.localize(code) for key,code in generated.items()}
    for name in ("terminal","migration","preferences","completion","downloads"):
        generated["sciauto-"+name+".js"]=(HERE/("ui/"+name+".js")).read_text(encoding="utf8")
    generated["sciauto-vnc.js"]=local_vnc_view.module(view)
    generated["sciauto-gui.js"]=(HERE/"ui/desktop.js").read_text(encoding="utf8")
    generated = {key: re.sub(r"(?:SCIAuto|ClawsGO)\s+Science", "SCIAuto", code, flags=re.I) for key, code in generated.items()}
    generated.update(local_desktop_view.modules(view,generated))
    generated = {key: re.sub(r"(?:SCIAuto|ClawsGO)\s+Science", "SCIAuto", code, flags=re.I) for key, code in generated.items()}
    generated = {key: code.replace("./studio-primitives.js", "./sciauto-studio-primitives.js") for key, code in generated.items()}
    generated = {key: _compact_generated_js(code) for key, code in generated.items()}
    seeds = {
        f"assets/{ref}"
        for code in generated.values()
        for ref in re.findall(r'(?:from\s+|import\s*\(\s*)["\']\./([^"\']+\.(?:js|mjs))["\']', code)
        if ref not in generated
    }
    lazy = {"assets/highlighted-body-OFNGDK62-CGMlbNdB.js", "assets/mermaid-GHXKKRXX-BYAtlK50.js"}
    lazy.update({"assets/jspdf.es.min-CBsa6tRe.js","assets/svg2pdf.es.min-IpeffnCp.js"})
    lazy.add("assets/markdown-Cimd5fb3.js")
    lazy.add(local_molecule_view.VIEWER)
    lazy.add(local_alignment_view.VIEWER)
    lazy.add(local_volume_view.VIEWER)
    lazy.add(local_mesh_view.VIEWER)
    lazy.add(local_array_view.VIEWER)
    lazy.update(local_volume_view.LAZY_DECODERS)
    paths = dependencies(seeds | lazy, graph)
    excluded_entries = {"assets/index-DQmpoj2f.js", "assets/api-D7kQW_Ut.js"}
    dyn_pat = re.compile(rb'import\(\s*["\'`]\./([^"\'`]+\.(?:js|mjs))["\'`]\s*\)')
    dyn_queue = list(paths)
    dyn_added = set()
    while dyn_queue:
        cur_mod = dyn_queue.pop()
        cur_file = base / cur_mod
        if not cur_file.is_file():
            continue
        for dyn_ref in dyn_pat.findall(cur_file.read_bytes()):
            cand = "assets/" + dyn_ref.decode("ascii", "ignore")
            if cand in excluded_entries or cand in paths or not (base / cand).is_file():
                continue
            closure = dependencies({cand}, graph) if cand in graph else {cand}
            for dep in closure:
                if dep not in excluded_entries and dep not in paths and (base / dep).is_file():
                    paths.add(dep)
                    dyn_added.add(dep)
                    dyn_queue.append(dep)
    files = {name: (base / name).read_bytes() for name in paths} | thumbnails
    for dyn_name in dyn_added:
        if b"clawsgo" in files[dyn_name].lower():
            files[dyn_name] = re.sub(b"clawsgo", b"sciauto", files[dyn_name], flags=re.I)
    for name in ("assets/SvgEditor-BGpeHitJ.js","assets/svgExport-Yygh6tBp.js"):
        files[name]=re.sub(b"clawsgo",b"sciauto",files[name],flags=re.I)
    files[local_molecule_view.VIEWER]=local_molecule_view.with_structure_info(files[local_molecule_view.VIEWER])
    files[local_alignment_view.VIEWER]=local_alignment_view.with_selection(files[local_alignment_view.VIEWER])
    files[local_alignment_view.VIEWER]=local_tree_view.with_tree_folds(files[local_alignment_view.VIEWER])
    files[local_volume_view.VIEWER]=local_volume_view.with_dimensions(files[local_volume_view.VIEWER])
    files[local_array_view.VIEWER]=local_array_view.with_source_index(files[local_array_view.VIEWER])
    files[local_mesh_view.VIEWER]=local_mesh_view.with_measurements(files[local_mesh_view.VIEWER])
    files[local_mesh_view.VIEWER]=local_point_view.with_point_inspector(files[local_mesh_view.VIEWER])
    file_types="assets/fileTypes-CPgo7aTH.js"
    files[file_types]=files[file_types].replace(b"application/vnd.clawsgo.",b"application/vnd.sciauto.")
    for name in ("editor.worker-DwcOiOeP.js","json.worker-fO_hOLCP.js","css.worker-BD9HbRGW.js","html.worker-DsMmVtuG.js","ts.worker-DpaaFKhy.js"):
        path="assets/"+name
        files[path]=(base/path).read_bytes()
    editor="assets/CodeEditor-Xd16dZwI.js"
    files[editor]=files[editor].replace(b"clawsgo",b"sciauto")
    files[editor]=files[editor].replace(b"k.current?.(e)",b"k.current?.(e,t)")
    provider="assets/monacoTypst-Bo7F6YWR.js"
    files[provider]=files[provider].replace(b"for(let e of i.getValue().matchAll",b"if(!e?.labels)for(let e of i.getValue().matchAll")
    add_static_files(base,files)
    sidebar = "assets/" + SIDEBAR
    files[sidebar] = (view / SIDEBAR).read_text(encoding="utf8").replace("clawsgo_sidebar_", "sciauto_sidebar_").encode()
    editor_styles=("editor-8AbsNvUX.css","toggleHighContrast--ixms01u.css","CodeEditor-B9w0_Otm.css")
    for name in (*STYLES,*editor_styles,"SvgEditor-CYIGedcP.css","xtermTheme-BrP-ENHg.css"):
        css = (view / name).read_text(encoding="utf8")
        if name in editor_styles:css=css.replace("clawsgo","sciauto")
        files["assets/" + name] = css.encode()
        for ref in re.findall(r'url\(["\']?(/assets/[^)"\']+)', css):
            path = font_path(ref)
            files[path] = (base / path).read_bytes()
    files.update({"assets/" + name: code.encode() for name, code in generated.items()})
    html = (home / "views/src/index.html").read_text(encoding="utf8")
    root = re.search(r'<div\s+id="root"\s*>\s*</div>', html)
    if not root:
        raise ValueError("Original renderer mount point is missing")
    mount_element = ('<div id="root"><main aria-live="polite" style="padding:1.5rem;font:1rem system-ui">'
                     '<p id="sciauto-startup" role="status">正在打开 SCIAuto…</p>'
                     '<div style="display:flex;gap:0.5rem;margin-top:0.75rem">'
                     '<button id="sciauto-reload" type="button" hidden>重新加载工作台</button>'
                     '<button id="sciauto-safe-reset" type="button" hidden>重置本地界面状态并恢复</button>'
                     '</div>'
                     '<noscript>请启用 JavaScript 后重新加载。</noscript></main></div>')
    links = "".join(f'<link rel="stylesheet" href="/assets/{name}">' for name in (*STYLES,*editor_styles))
    files["assets/sciauto-hosts.css"] = (HERE/"ui/hosts.css").read_bytes()
    files["assets/sciauto-theme.css"] = (HERE/"ui/sciauto-theme.css").read_bytes()
    links += '<link rel="stylesheet" href="/assets/SvgEditor-CYIGedcP.css"><link rel="stylesheet" href="/assets/sciauto-hosts.css">'
    links += '<link rel="stylesheet" href="/assets/xtermTheme-BrP-ENHg.css">'
    links += '<link rel="stylesheet" href="/assets/sciauto-theme.css">'
    fonts_dir = OPEN_SHELL_DIR / "fonts"
    if fonts_dir.is_dir():
        for font_file in sorted(fonts_dir.glob("*.woff2")):
            files[f"assets/{font_file.name}"] = font_file.read_bytes()
    icon_links = (
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        '<link rel="icon" href="/favicon.ico" sizes="any">'
        '<link rel="apple-touch-icon" href="/app-icon.png">'
        '<link rel="preload" href="/assets/geist-latin.woff2" as="font" type="font/woff2" crossorigin>'
        '<link rel="preload" href="/assets/jetbrains-mono-latin.woff2" as="font" type="font/woff2" crossorigin>'
    )
    files.update(_brand_icon_assets())
    raw_title = re.search(r"<title>([^<]+)</title>", html)[1]
    title = re.sub(r"(?:SCIAuto|ClawsGO)\s+Science", "SCIAuto", raw_title, flags=re.I).replace("ClawsGO", "SCIAuto")
    files["index.html"] = (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                           f'<title>{title}</title>{icon_links}{links}</head><body>{mount_element}'
                           '<script type="module">import("/assets/sciauto-app.js").catch((err)=>{'
                           'const status=document.getElementById("sciauto-startup");'
                           'if(status){status.setAttribute("role","alert");status.textContent="工作台界面加载遇到异常："+(err&&err.message?err.message:"资源不可用");'
                           'const retry=document.getElementById("sciauto-reload");if(retry){retry.hidden=false;retry.onclick=()=>location.reload();}'
                           'const reset=document.getElementById("sciauto-safe-reset");if(reset){reset.hidden=false;reset.onclick=()=>{try{localStorage.clear();}catch(e){}location.href="/";};}}});</script></body></html>').encode()
    return files
