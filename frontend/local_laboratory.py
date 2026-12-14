"""Compose the installed laboratory presenters around the local project catalogue."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from local_shell import between

UI = Path(__file__).parent / "ui"


def chinese_labels(source, names):
    result = []
    for name in sorted(names):
        block = between(source, "  " + name + " = (e = {}", "\n  },")
        default = re.search(r": (\w+)\(e\);\s*$", block)[1]
        value = re.search(r"\b" + default + r" = \(\) =>\s*(`[^`]*`)", source)[1]
        result.append(f"const {name} = () => {value};")
    return "\n".join(result)


def icon_arrays(view):
    source = (view / "Icon-DdgLJzVm.js").read_text(encoding="utf8")
    arrays = between(source, "var i = [", ",\n  _ = e()")
    return arrays + ";\n" + source[source.index("export {"):].replace("  v as t,\n", "")


def taxonomy(view):
    source = (view / "UserMessage-HsfeQJE3.js").read_text(encoding="utf8")
    data = between(source, "var fm = [", ",\n  Em =") + ";"
    labels = set(re.findall(r"label: (\w+) \}", between(data, "  _m = {", "  vm = {")))
    for start, end in (("  gm = {", "  _m = {"), ("  vm = {", "  ym = ")):
        labels.update(re.findall(r": (\w+)[, }]", between(data, start, end)))
    icons = between(source, "var Re = [", ",\n  ht =")
    imports = between(source, "import {\n  a as de,", 'import { t as T }')
    imports = "\n".join(line for line in imports.splitlines() if "useObjectUrl-" not in line and "t as ye," not in line)
    imports = imports.replace("Icon-DdgLJzVm.js", "sciauto-lab-icons.js")
    # Only the two icon arrays from toolMeta are needed for browser and verification.
    tool_meta = (view / "toolMeta-CS6cf7cM.js").read_text(encoding="utf8")
    extras = []
    for local, original in (("oe","p"), ("le","I")):
        match = re.search(r"(?:var |  )" + original + r" = (\[\n.*?\n  \])[,;]", tool_meta, re.S)
        extras.append(f"const {local} = {match[1]};")
    kinds="const "+between(source,"  J = {",",\n  $p = {").strip()+";"
    order="const "+between(source,"  Jp = [",",\n  U = {").strip()+";"
    domains="const "+between(source,"  em = {",",\n  nm =").strip()+";"
    labels.update(re.findall(r"label: ([\w$]+) \}",kinds+domains))
    return "\n".join([imports, icons + ";", *extras, chinese_labels(source, labels), data,kinds,order,domains,
                      "export {J as resourceCategories,tm as resourceDomains};",
                      "export {ym as groups,bm as domains,xm as stages,wm as icon,Tm as domain,O as allIcon};"])


def detail_presenters(source):
    tabs = between(source, "function qV(", "function YV(").replace("q.use", "Z.use")
    dialog = between(source, "      (0, K.jsx)(fn, {\n        open: e !== null,", "                n &&")
    dialog = (dialog.strip().replace("teamId: t", "scope, request")
.replace("cT()", "c.error").replace("f(e)", "fName(e)") + "]})})})")
    overview = between(source, "function ZV(", "function QV(")
    gallery = between(overview, "      t.images.length", "      (0, K.jsxs)(`dl`")
    avatar = between(overview, "              (0, K.jsx)(`img`", "              (0, K.jsx)(`span`")
    overview = overview.replace(gallery, "").replace(avatar, "").replace("e.author })", 'e.author || "未提供" })')
    overview = overview.replace("      (0, K.jsxs)(`div`, {\n        className: `space-y-2`", "      t.prompts.length > 0 && (0, K.jsxs)(`div`, {\n        className: `space-y-2`")
    return tabs + "\n" + overview, dialog


def skills_view(view):
    lab = (view / "lab-D_dTk_NI.js").read_text(encoding="utf8")
    detail = (view / "SkillDetailDialog-DEQmWSTt.js").read_text(encoding="utf8")
    layout = between(lab, "function Zo(", "function $o(")
    card = between(lab, "function ps({ skill:", "var ms =").replace("onClick: i,", "onClick: i, role:'button', tabIndex:0, onKeyDown:e=>openCard(e,i),")
    card = card.replace("src: B(e.avatarUrl),", "hidden: true,")
    listing = between(lab, "    M = (e) => v.length", "    K = O.find")
    listing = listing.replace("W(re())", "W(i.error)").replace("onInstall: () => k(e)", "onInstall: undefined")
    template = (UI / "lab-skills.in.js").read_text(encoding="utf8")
    labels = "Cn Ut Mt Y tr Pn xt en fn".split()
    presentations, dialog = detail_presenters(detail)
    return (template.replace("/* CHINESE_LABELS */", chinese_labels(lab, labels))
            .replace("/* DETAIL_PRESENTERS */", presentations)
            .replace("originalDetailDialog()", dialog)
            .replace("/* BROWSER_LAYOUT */", layout + card)
            .replace("/* ORIGINAL_LIST */", listing)
            .replace("/* DETAIL_ROW */", between(detail, "function QV(", "export {").replace("K.js", "Q.js")))


def install_view(view):
    source = (view / "SkillDetailDialog-DEQmWSTt.js").read_text(encoding="utf8")
    cards = between(source, "function WV(", "function KV(")
    size_source = (view / "format-D0IyyjyW.js").read_text(encoding="utf8")
    cards += between(size_source,"function Ze(","function Qe(").replace("function Ze(", "function tn(")
    icon = "const " + between(source, "  Yn = [", "\n  ],").strip() + "\n  ];"
    start = source.rindex("                (0, K.jsxs)(`div`, {",0,source.index("                      icon: Yn,"))
    end = source.index("                (0, K.jsxs)(`div`, {\n                  className: `space-y-2 border-t",start+1)
    section = source[start:end].strip().removesuffix(",").replace("HV[D]()", "D")
    section = section.replace("onClick: () => w.current?.click(),", "disabled: ee.isPending, onClick: () => w.current?.click(),")
    return (UI / "skill-install.in.js").read_text(encoding="utf8").replace("/* ORIGINAL_PACKAGE */",icon+cards).replace("/* UPLOAD_SECTION */",section)


def example_bubble(view):
    source=(view/"UserMessage-HsfeQJE3.js").read_text(encoding="utf8")
    bubble=between(source,"function Im({ text: e","\nexport {")
    old=between(bubble,"          children: i(e).map","\n        }),\n        a &&")
    bubble=bubble.replace(old,'          children: parseExample(e).map((part,key)=>R.jsx("span",{className:part.type==="resource"?"text-chip-accent":undefined,children:part.type==="text"?part.text:part.label},key)),')
    return 'const U=(()=>{const z=React,R=Q,p=classes,ne=u,Om=480,km="16px",Am="14px";'+chinese_labels(source,["A","Tt"])+bubble+"return Im;})();"


def resource_detail(lab):
    detail=between(lab,"function es({","var ns =")
    detail=detail.replace("onOpenChange: t, onStart: n })","onOpenChange: t, onStart: n,error })")
    detail=detail.replace("ts, { resource: e, onStart: n }","ts, { resource:e,onStart:n,error }")
    detail=detail.replace("function ts({ resource: e, onStart: n })","function ts({resource:e,onStart:n,error})")
    detail=detail.replace("i = t(),",'i = "zh",').replace("label: Eo(),",'label: "原版"+Eo(),')
    detail=detail.replace("(0, Q.jsx)(we, {",'error && Q.jsx("p",{role:"alert",className:"px-6",children:error}), (0, Q.jsx)(we, {')
    footer="children: (0, Q.jsx)(u, { onClick: () => n(`${a} `), children: Ka() }),"
    detail=detail.replace(footer, 'children: Q.jsxs("div",{className:"flex flex-wrap items-center gap-2",children:[Q.jsx("span",{className:"mr-auto rounded-full bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-600 dark:text-emerald-400",children:"智能体科研工作流已就绪"}),Q.jsx(u,{variant:"outline",onClick:()=>n({research:I(e),title:typeof e.name==="object"?A(e.name):(e.name||I(e)),prompt:a}),children:"在工程会话中运行"}),Q.jsx(u,{onClick:()=>n(a+" "),children:Ka()})]}),')
    return detail.replace("(0, Q.jsx)(U, { text: t,", "Q.jsx(CopyExample,{text:t}), (0, Q.jsx)(U, { text: t,")


def resource_browser(lab):
    helpers=between(lab,"var ns = (e) => !!Xo[I(e)]","function cs(")
    state=between(lab,"    [a, s] = (0, Z.useState)(`all`),","    v = (e) => {")
    body=between(lab,"    y = (t) => M(t.category) === e,","function ls(")
    body=body.replace("onOpen: () => _(t),",'onOpen: () => {fail("");_(t);},')
    body=body.replace("(0, Q.jsx)(es, {",'!g && error && (0,Q.jsx)("p",{role:"alert",children:error}), (0, Q.jsx)(es, {error,')
    body=body.replace("onOpenChange: (e) => !e && _(null),",'onOpenChange: open => {if(!open){fail("");_(null);}},')
    return helpers+'function ResourceGroup({group:e,onViewChange:t,onUse}){const [error,fail]=Z.useState("");let '+state+'v=async text=>{try{fail(await onUse(text)||"");}catch(problem){fail(problem.message);}},'+body


def page(view):
    lab = (view / "lab-D_dTk_NI.js").read_text(encoding="utf8")
    original = between(lab, "  return (0, Q.jsx)(`div`, {\n    ref: r,", "var gs = hs;")
    original = original.replace("fs, { onViewChange: a }", "SkillTab, { projects, initialProject, request, onUse, onViewChange: a }")
    original = original.replace("cs, { group: e, onViewChange: a }", "ResourceGroup, { group:e,onUse,onViewChange:a }")
    original = original.replace("onValueChange: (e) => n(e)", "onValueChange: changeTab")
    labels = chinese_labels(lab, "pi Pr Gr ni wi Fi X Ki ro ho Eo Lo wa Fa Ka".split())
    template = (UI / "lab-page.in.js").read_text(encoding="utf8")
    template = template.replace("/* ORIGINAL_RESOURCE_DETAIL */", example_bubble(view) + resource_detail(lab))
    built = template.replace("/* ORIGINAL_RESOURCE_BROWSER */", labels + "\n" + resource_browser(lab)).replace("/* ORIGINAL_TABS */", original)
    built = built.replace("export function Laboratory(", "function BaseLaboratory(")
    return built + "\n" + (UI/"ub-panel.js").read_text("utf8") + "\n" + (UI/"paper2agent-workshop.js").read_text("utf8")


_STATUS_CACHE: dict[tuple, tuple[float, dict]] = {}


def invalidate_runtime_status():
    """Keep stale probes already in flight from repopulating the new cache."""
    global _STATUS_CACHE
    _STATUS_CACHE = {}


def _probe_science_python_modules(py_exe: str) -> dict[str, bool]:
    if not py_exe:
        return {"typst": False, "pyreadstat": False}
    try:
        if Path(py_exe).resolve() == Path(sys.executable).resolve():
            import importlib.util

            return {
                "typst": importlib.util.find_spec("typst") is not None,
                "pyreadstat": importlib.util.find_spec("pyreadstat") is not None,
            }
    except OSError:
        pass
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    probe_code = (
        "import importlib.util, json; "
        "print(json.dumps({"
        "'typst': importlib.util.find_spec('typst') is not None, "
        "'pyreadstat': importlib.util.find_spec('pyreadstat') is not None"
        "}))"
    )
    try:
        proc = subprocess.run(
            [py_exe, "-I", "-B", "-c", probe_code],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=cflags,
        )
        if proc.returncode == 0:
            parsed = json.loads((proc.stdout or "").strip() or "{}")
            return {
                "typst": bool(parsed.get("typst")),
                "pyreadstat": bool(parsed.get("pyreadstat")),
            }
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return {"typst": False, "pyreadstat": False}


def _safe_role_image(runtime_paths_mod, role: str) -> str | None:
    try:
        return runtime_paths_mod.resolve_role_image(role)["image"]
    except ValueError:
        return None


def _image_matches_cached(ref: str | None, tags: set[str], ids: set[str], digests: set[str]) -> bool:
    if not ref:
        return False
    if ref in tags or ref in ids or ref in digests:
        return True
    if "@sha256:" in ref:
        tag_part, sha_hex = ref.rsplit("@sha256:", 1)
        bare_sha = "sha256:" + sha_hex
        if (tag_part and tag_part in tags) or bare_sha in ids or any(d.endswith("@" + bare_sha) for d in digests):
            return True
    return False


def _probe_runtime():
    from workbench import capability_matrix, process_monitor, runtime_paths

    container, services = process_monitor.diagnostic_runtime()
    if container:
        reports = capability_matrix.inspect_services(services)
        science = reports.get("science-runner")
        tools = reports.get("typesetter", {}).get("capabilities", {})
        sci_py = runtime_paths.locate_science_python()
        web_modules = _probe_science_python_modules(sci_py)
        if science:
            r_ready = science.get("capabilities", {}).get("Rscript", False)
            spss_ready = science.get("pythonModules", {}).get("pyreadstat", False)
        else:
            r_ready = bool(runtime_paths.find_tool("Rscript"))
            spss_ready = web_modules["pyreadstat"]
        return _runtime_summary(
            sci_py, True, r_ready, tools.get("xelatex") or bool(runtime_paths.find_tool("xelatex")),
            tools.get("typst") or web_modules["typst"], spss_ready, bool(shutil.which("tesseract")),
        )

    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cli_info = runtime_paths.resolve_container_cli()
    cli = cli_info["cli"]
    ready = False
    tags: set[str] = set()
    image_ids: set[str] = set()
    digests: set[str] = set()
    if cli_info["source"] != "missing":
        try:
            res = subprocess.run(
                [*cli, "images", "--digests", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}} {{.Repository}}@{{.Digest}}"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=cflags,
            )
            if res.returncode == 0:
                ready = True
                for row in res.stdout.splitlines():
                    parts = row.strip().split()
                    if not parts:
                        continue
                    tags.add(parts[0])
                    if len(parts) >= 2:
                        image_ids.add(parts[1])
                    if len(parts) >= 3 and not parts[2].endswith("<none>"):
                        digests.add(parts[2])
        except (OSError, subprocess.SubprocessError):
            ready = False

    sci_py = runtime_paths.locate_science_python()
    py_mods = _probe_science_python_modules(sci_py)
    fallback = os.environ.get("SCIAUTO_DISABLE_HOST_FALLBACK") != "1"

    tex_role = _safe_role_image(runtime_paths, "tex_links")
    comp_role = _safe_role_image(runtime_paths, "manuscript_compiler")
    spss_role = _safe_role_image(runtime_paths, "spss_reader")
    ocr_role = _safe_role_image(runtime_paths, "ocr")
    speech_role = _safe_role_image(runtime_paths, "speech")
    r_role = _safe_role_image(runtime_paths, "r_kernel")

    tex_ready = _image_matches_cached(tex_role, tags, image_ids, digests) or (
        fallback and tex_role is not None and bool(runtime_paths.find_tool("xelatex"))
    )
    typst_ready = _image_matches_cached(comp_role, tags, image_ids, digests) or (
        fallback and comp_role is not None and py_mods["typst"]
    )
    spss_ready = _image_matches_cached(spss_role, tags, image_ids, digests) or (
        fallback and spss_role is not None and py_mods["pyreadstat"]
    )
    ocr_asr_ready = (
        _image_matches_cached(ocr_role, tags, image_ids, digests)
        or _image_matches_cached(speech_role, tags, image_ids, digests)
        or (fallback and ocr_role is not None and bool(shutil.which("tesseract")))
    )
    r_ready = (
        _image_matches_cached(r_role, tags, image_ids, digests)
        or any("r-irkernel" in t for t in tags)
        or (fallback and r_role is not None and bool(runtime_paths.find_tool("Rscript")))
    )
    return _runtime_summary(sci_py, ready, r_ready, tex_ready, typst_ready, spss_ready, ocr_asr_ready)


def _runtime_summary(sci_py, ready, r_ready, tex_ready, typst_ready, spss_ready, ocr_asr_ready):
    from workbench import runtime_paths
    from workbench.science_precision import _locate_drawio_exe

    return {
        "pythonReady": bool(sci_py and Path(sci_py).is_file()),
        "condaResearchSciReady": runtime_paths.is_science_conda_ready(),
        "drawioReady": bool(_locate_drawio_exe()),
        "agyReady": bool(shutil.which("agy") or shutil.which("agy.exe")),
        "codexReady": bool(shutil.which("codex") or shutil.which("codex.exe")),
        "nodeReady": bool(shutil.which("node")),
        "dockerReady": ready,
        "rReady": r_ready,
        "texTypstReady": tex_ready and typst_ready,
        "spssReady": spss_ready,
        "ocrAsrReady": ocr_asr_ready,
    }


def _cached_probe_runtime():
    import time
    from workbench import process_monitor
    from workbench.science_precision import _locate_drawio_exe

    if getattr(subprocess.run, "__module__", "") != "subprocess" or getattr(shutil.which, "__module__", "") != "shutil":
        return _probe_runtime()
    cache = _STATUS_CACHE
    drawio_hit = _locate_drawio_exe()
    ckey = (
        process_monitor.diagnostic_runtime(),
        os.environ.get("PATH", ""),
        os.environ.get("SCIAUTO_PYTHON", ""),
        os.environ.get("SCIAUTO_CONTAINER_CLI", ""),
        os.environ.get("DOCKER_HOST", ""),
        os.environ.get("SCIAUTO_IMAGES_MANIFEST", ""),
        os.environ.get("SCIAUTO_DISABLE_HOST_FALLBACK", ""),
        os.environ.get("SCIAUTO_DRAWIO_EXE", ""),
        str(drawio_hit or ""),
    )
    now = time.monotonic()
    hit = cache.get(ckey)
    if hit is not None and (now - hit[0]) < 20.0:
        return dict(hit[1])
    res = _probe_runtime()
    if len(cache) >= 8:
        cache.clear()
    cache[ckey] = (now, res)
    return dict(res)


_PHASES = {"harness-verify":"verified", "harness-begin":"executing",
           "harness-submit":"pending_acceptance", "harness-stop":"blocked"}
_EXPORTS = {"pptx":"sciauto_export_ppt", "patent":"sciauto_export_patent",
            "references":"sciauto_verify_references", "preview":"sciauto_humanize_prose"}
_MANUAL = {"pptx": (("title", "slides"), "releases/academic_presentation.pptx"),
           "patent": (("invention_title", "summary", "claims"), "releases/patent_disclosure.docx")}
_TOOLS = {"paper2agent":"sciauto_paper2agent", "ub-quality":"sciauto_quality_gate"}


def _text(args, name, default=""):
    value = args.get(name)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须为文本")
    return value.strip()


def _required(args, name):
    value = _text(args, name)
    if not value:
        raise ValueError(f"请填写 {name}")
    return value


def _phases(args):
    phases = args.get("phases")
    if not isinstance(phases, list) or not phases:
        raise ValueError("请提供阶段列表")
    for phase in phases:
        if not isinstance(phase, dict):
            raise ValueError("阶段声明须为对象")
        for key in ("inputs", "outputs", "dependsOn"):
            values = phase.get(key, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError(f"阶段 {key} 须为文本列表")
    return phases


def _review(args):
    revision = args.get("revision")
    digest = args.get("digest")
    # The controller's None defaults select the latest revision. UI actions must
    # match the exact revision that was displayed, including the first one.
    if type(revision) is not int or revision < 1 or not isinstance(digest, str) or not digest:
        raise PermissionError("缺少计划修订或摘要，请重新审阅")
    return revision, digest


def _phase(root, package, op, args):
    from workbench import builtin_harness as h

    phase = _required(args, "phaseId")
    if phase not in package["tasks"]:
        raise ValueError("未知工程计划或阶段")
    observation = _text(args, "observation")
    verify = op == "harness-verify"
    if verify and not observation:
        raise ValueError("请填写实际核验的行为和结果")
    owner = package.get("chatId") or "product-user"
    if op == "harness-stop":
        owner = package["tasks"][phase].get("writer") or owner
    return h.set_phase_status(root, package["taskId"], phase, _PHASES[op], writer=owner,
                              run_id=args.get("runId"), human_note=observation if verify else "", note=observation)


def _reviewed_action(root, tid, op, args):
    from workbench import builtin_harness as h
    from workbench.event_log import get_workspace_guard_lock

    revision, digest = _review(args)
    if op in ("harness-approve", "harness-revise"):
        options = dict(actor="user", expected_revision=revision, expected_digest=digest)
        message = _text(args, "message")
        if op == "harness-approve":
            return h.approve_package(root, tid, message=message or "用户界面审核批准执行", **options)
        decision = args.get("decision", "revise")
        if decision not in ("reject", "revise"):
            raise ValueError("未知计划修订操作")
        return h.reject_or_revise_package(root, tid, decision=decision, message=message or "请修订计划细节", **options)
    with get_workspace_guard_lock(root):
        package = h.get_package(root, tid)
        if not package or package.get("kind") != "project-harness-state":
            raise ValueError("仅可操作本机原生契约")
        h.check_review(root, package, revision, digest)
        if op == "harness-replan":
            return h.self_audit_replan(root, tid, blocker_reason=_text(args,"reason"),
                                       lessons=[_text(args,"lesson")], revised_phases=_phases(args))
        return _phase(root, package, op, args)


def _new_plan(scope, tid, args):
    from workbench import builtin_harness, harness_chat

    project, lease, jobs = scope
    goal = _required(args,"goal")
    chat = _text(args,"chat") or None
    if chat:
        with project.transaction() as db:
            jobs._chat(db, lease, chat)
    suggested = "phases" not in args
    phases = harness_chat.suggested(goal, tid) if suggested else _phases(args)
    return builtin_harness.create_package(project.path, tid, goal=goal, chat_id=chat, phases=phases,
                                          namespace_collisions=suggested)


def _plans(library, scope, op, args):
    from workbench import builtin_harness, research_contracts, harness_rules

    project, lease, _ = scope
    if op == "harness-list":
        project.check(lease)
        return {
            "packages": builtin_harness.list_packages(project.path),
            "rules": harness_rules.RULES, "ruleTriggers": harness_rules.TRIGGERS,
            "contracts": list(research_contracts.RESEARCHFLOW_CONTRACTS.values()),
            "specialists": [{"id":k, "role":v["role"]} for k,v in research_contracts.SPECIALIST_ROLES.items()],
            "reviewerModel": library.observed_reviewer(project.path),
        }
    project.check(lease,"write")
    tid = _required(args,"taskId")
    package = _new_plan(scope, tid, args) if op == "harness-init" else _reviewed_action(project.path, tid, op, args)
    return {"ok": True, "package": package}


def _receipt_digest(state, path, args):
    from workbench.plot_data import DataError

    if not state or state["status"] != "complete":
        raise DataError("缺少当前会话已完成的正式科研运行")
    outputs = state.get("outputs")
    receipt = outputs.get("evidenceBundle") if isinstance(outputs, dict) else None
    if not isinstance(receipt, dict) or receipt.get("bundlePath") != path:
        raise DataError("科研运行归档回执不匹配")
    digest = receipt.get("runEvidenceDigest")
    if not digest or args.get("runEvidenceDigest", digest) != digest:
        raise DataError("科研运行归档回执不匹配")
    return digest


def _run_bundle(scope, args):
    import local_goal_store as store
    from workbench import agent_tools, research_contracts
    from workbench.plot_data import DataError

    project, lease, jobs = scope
    chat = _required(args, "chat")
    identity = _required(args, "runId")
    path = f"releases/goal-{identity}-evidence-v2.zip"
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, chat)
        state = next((r for r in store.rows(db, chat, lease) if r["id"] == identity), None)
        digest = _receipt_digest(state, path, args)
        target, _ = agent_tools.resolve_workspace_path(project.path, path)
        if not target.is_file():
            raise DataError("科研运行归档文件缺失")
        result = research_contracts.verify_evidence_bundle(target, expected_run_digest=digest)
        if result.get("ok") is not True:
            raise DataError("科研运行归档验证失败")
        return {**result, "kind":"run-bundle", "runId":identity, "bundlePath":path,
                "selfVerified":True, "scientificVerified":True}

def _manual_export(ctx, kind, args):
    from workbench import academic_deliverables, agent_tools
    from workbench.plot_data import DataError

    fields, output = _MANUAL.get(kind, ((), None))
    if not fields or not all(args.get(key) for key in fields):
        raise DataError("请先选择当前工程的来源文件")
    tool = _EXPORTS[kind]
    schema = next(x for x in academic_deliverables.SCHEMAS if x["name"] == tool)
    allowed = schema["input_schema"]["properties"].keys() - {"source_path", "expected_sha"}
    params = {key:value for key,value in args.items() if key in allowed}
    params.setdefault("output_path", output)
    return dict(json.loads(agent_tools.execute_tool(ctx, tool, params)), contentOrigin="user-provided")


def _bind_source(root, path, fd, size):
    import hashlib
    from workbench.tool_capabilities import check

    check("sciauto_verify_references", root)
    if Path(path).suffix.lower() not in {".pdf",".md",".txt",".tex",".typ",".bib"} or size > 32*1024*1024:
        raise ValueError("请选择不超过 32 MiB 的受支持论文或文稿")
    with os.fdopen(os.dup(fd),"rb") as stream:
        return {"ok": True, "sha256":hashlib.file_digest(stream,"sha256").hexdigest()}


def _export_parameters(kind, path, args):
    if kind == "references":
        params = {"bib_path":path}
    elif kind == "preview":
        params = {"path":path, "mode":"preview"}
    else:
        params = {"source_path":path}
        if args.get("output_path"):
            params["output_path"] = args["output_path"]
    if args.get("expected_sha"):
        params["expected_sha"] = args["expected_sha"]
    return params


def _selected_export(library, scope, ctx, kind, args):
    import local_members
    from workbench import agent_tools
    from workbench.event_log import get_workspace_guard_lock
    from workbench.project import Busy

    project, lease, _ = scope
    item = args["item"]
    if not isinstance(item, dict) or not item.get("path"):
        raise ValueError("请先选择当前工程的来源文件")
    try:
        with get_workspace_guard_lock(project.path), local_members.checked_member(
                project, lease, library.member_key, item) as (fd, directory, stat):
            if directory:
                raise ValueError("请选择文件")
            if kind == "bind-source":
                return _bind_source(project.path, item["path"], fd, stat.st_size)
            params = _export_parameters(kind, item["path"], args)
            return json.loads(agent_tools.execute_tool(ctx, _EXPORTS[kind], params))
    except local_members.ChangedReference as error:
        raise Busy("所选文件已变化，请重新选择当前版本") from error


def _export(library, scope, kind, args):
    from uuid import uuid4
    from workbench import agent_tools, research_contracts

    project, lease, _ = scope
    formal = kind == "repro-bundle" and "runId" in args
    mode = "read" if formal or kind in ("references","preview","bind-source") else "write"
    project.check(lease, mode)
    if formal:
        return _run_bundle(scope, args)
    if kind in ("repro-bundle", "project-snapshot"):
        return research_contracts.export_evidence_bundle(project.path, args.get("output_path"),
                                                          contract=args.get("contract") or "workflow")
    ctx = agent_tools.ToolContext(project_path=project.path, chat_id="", job_id=uuid4().hex,
                                  guard=lambda:project.check(lease, mode))
    if "item" not in args:
        return _manual_export(ctx, kind, args)
    return _selected_export(library, scope, ctx, kind, args)


def _tool(library, scope, op, args):
    import local_paper2agent
    from workbench import agent_tools
    from workbench.event_log import get_workspace_guard_lock

    project, lease, _ = scope
    if op == "paper2agent-mount":
        return local_paper2agent.mount(library, project, lease, args)
    project.check(lease,"write")
    ctx = agent_tools.ToolContext(project_path=project.path, chat_id="", job_id="",
                                  guard=lambda:project.check(lease,"write"))
    with get_workspace_guard_lock(project.path):
        result = json.loads(agent_tools.execute_tool(ctx, _TOOLS[op], args))
        if op == "paper2agent" and result.get("ok"):
            result["mountOffer"] = local_paper2agent.offer(library, project, lease, result)
        return result


def _inspect(library, scope, op, args):
    import local_science_studio
    project, lease, _ = scope
    return local_science_studio.inspect_project_member(
        project, lease, library.member_key, args.get("item"), options=args.get("options"))


def _project(library, key):
    return key if key and key != "default" else library.ensure_default_project()["id"]


def _launch(library, key, args):
    resource_id = _required(args, "resource")
    if len(resource_id) > 160:
        raise ValueError("资源标识过长")
    title = (_text(args, "title") or resource_id)[:160]
    sample_prompt = _text(args, "prompt")[:2000]
    target_key = _project(library, key)
    draft_info = library.draft_models(target_key)
    chosen_model = draft_info.get("recommended")
    created_chat = library.new_chat(target_key)["id"]
    if chosen_model:
        library.choose_stage(target_key, created_chat, draft_info["version"], chosen_model, "balanced",
                             {"model": None, "stage": "balanced"})
        effort = "high" if any(m["id"] == chosen_model and m.get("supportsEffort") for m in draft_info["items"]) else "default"
        library.set_options(target_key, created_chat, draft_info["version"], chosen_model, {"mode": "research", "effort": effort})
    draft_text = (
        sample_prompt
        if sample_prompt and not sample_prompt.startswith("@[")
        else f"请在当前科研工程中调用并使用资源「{title}」（`{resource_id}`），结合 Python/R/文献检索工具完成可复现分析并展示结果。"
    )
    return {
        "project": target_key,
        "chat": created_chat,
        "model": chosen_model,
        "resource": resource_id,
        "title": title,
        "draft": draft_text,
        "ready": True,
    }



_HANDLERS = {
    **dict.fromkeys((*_PHASES, "harness-init", "harness-approve", "harness-revise", "harness-list", "harness-replan"), _plans),
    **dict.fromkeys((*_TOOLS, "paper2agent-mount"), _tool),
    "science-inspect": _inspect,
    "export-deliverable": _export,
}


def operate(library, key, op, args):
    if op == "status":
        return _cached_probe_runtime()
    if not isinstance(op, str) or not isinstance(args, dict):
        raise ValueError("实验室资源操作和参数无效")
    if op == "launch":
        return _launch(library, key, args)
    handler = _HANDLERS.get(op)
    if handler is None:
        raise ValueError("未知的实验室资源操作")
    if op == "export-deliverable":
        op = _text(args,"kind","project-snapshot")
        if op not in (*_EXPORTS, "bind-source", "project-snapshot", "repro-bundle"):
            raise ValueError("未知的学术交付操作")
    with library.selected(_project(library, key)) as scope:
        return handler(library, scope, op, args)
