"""Build the bundled workbench or an explicitly selected local renderer."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time

import renderer
from workbench_ui import SHARED_OPEN_UI, WORKBENCH_UI_FILES

HERE = Path(__file__).resolve().parent
_LAST_BUILD = (None, None)


_REGEX_KEYWORDS = frozenset(
    {"return", "throw", "case", "delete", "void", "typeof", "instanceof", "in", "of", "await", "yield", "else", "do"}
)
_ID_CONT_RE = re.compile(r"[\w$]")


def _compact_generated_js(code: str) -> str:
    """Lexically strip JS comments, blank lines, and redundant indentation while preserving literals & intra-line tokens."""
    n = len(code)
    i = 0
    out: list[str] = []
    prev_can_div = False
    tpl_brace_stack: list[int] = []
    while i < n:
        ch = code[i]
        if ch in (" ", "\t", "\r"):
            j = i + 1
            while j < n and code[j] in (" ", "\t", "\r"):
                j += 1
            if out and out[-1] != "\n" and (j >= n or code[j] != "\n"):
                out.append(" ")
            i = j
            continue
        if ch == "\n":
            if out and out[-1] != "\n":
                out.append("\n")
            i += 1
            continue
        if ch == "/":
            nxt = code[i + 1] if i + 1 < n else ""
            if nxt == "/":
                i += 2
                while i < n and code[i] != "\n":
                    i += 1
                continue
            if nxt == "*":
                end = code.find("*/", i + 2)
                if end < 0:
                    break
                has_nl = "\n" in code[i + 2 : end]
                i = end + 2
                if has_nl:
                    if out and out[-1] != "\n":
                        out.append("\n")
                elif out and out[-1] not in (" ", "\n"):
                    out.append(" ")
                continue
            if not prev_can_div:
                j = i + 1
                in_cls = False
                valid_re = False
                while j < n and code[j] != "\n":
                    rc = code[j]
                    if rc == "\\":
                        j += 2
                        continue
                    if rc == "[":
                        in_cls = True
                    elif rc == "]":
                        in_cls = False
                    elif rc == "/" and not in_cls:
                        j += 1
                        while j < n and code[j].isalpha():
                            j += 1
                        valid_re = True
                        break
                    j += 1
                if valid_re:
                    out.append(code[i:j])
                    prev_can_div = True
                    i = j
                    continue
            out.append("/")
            prev_can_div = False
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            j = i + 1
            while j < n:
                sc = code[j]
                if sc == "\\":
                    j += 2
                    continue
                j += 1
                if sc == quote:
                    break
            out.append(code[i:j])
            prev_can_div = True
            i = j
            continue
        if ch == "`" or (ch == "}" and tpl_brace_stack and tpl_brace_stack[-1] == 0):
            if ch == "}":
                tpl_brace_stack.pop()
            j = i + 1
            while j < n:
                tc = code[j]
                if tc == "\\":
                    j += 2
                    continue
                if tc == "`":
                    j += 1
                    out.append(code[i:j])
                    prev_can_div = True
                    i = j
                    break
                if tc == "$" and j + 1 < n and code[j + 1] == "{":
                    j += 2
                    out.append(code[i:j])
                    tpl_brace_stack.append(0)
                    prev_can_div = False
                    i = j
                    break
                j += 1
            else:
                out.append(code[i:])
                i = n
            continue
        if ch == "{":
            if tpl_brace_stack:
                tpl_brace_stack[-1] += 1
            out.append("{")
            prev_can_div = False
            i += 1
            continue
        if ch == "}":
            if tpl_brace_stack and tpl_brace_stack[-1] > 0:
                tpl_brace_stack[-1] -= 1
            out.append("}")
            prev_can_div = False
            i += 1
            continue
        if _ID_CONT_RE.match(ch):
            j = i + 1
            while j < n and _ID_CONT_RE.match(code[j]):
                j += 1
            word = code[i:j]
            out.append(word)
            prev_can_div = word not in _REGEX_KEYWORDS
            i = j
            continue
        out.append(ch)
        prev_can_div = ch in (")", "]")
        i += 1
    return "".join(out).strip() + "\n"


def cached_manifest_for(root):
    try:
        path, files = _LAST_BUILD
        return dict(files) if Path(root).resolve() == path else None
    except OSError:
        return None


def product_files(home):
    """Source-tree compatibility for explicitly requested renderer workspaces."""
    from legacy_assets import product_files as build_legacy
    return build_legacy(home)


def prune_local_builds(folder, active_target, keep=2):
    """Keep at most `keep` newest published build directories in local-builds (always keeping `active_target`)."""
    import shutil
    try:
        active_resolved = active_target.resolve()
        scored = []
        for d in folder.iterdir():
            try:
                if not re.fullmatch(r"[a-f0-9]{64}", d.name) or renderer._has_linked_ancestor(d) or not d.is_dir():
                    continue
                resolved = d.resolve()
                scored.append(((1 if resolved == active_resolved else 0, d.stat().st_mtime_ns), resolved, d))
            except OSError:
                continue
    except OSError:
        return
    if len(scored) <= keep:
        return
    scored.sort(key=lambda item: item[0], reverse=True)
    for _, resolved, stale in scored[max(1, keep):]:
        if resolved == active_resolved:
            continue
        shutil.rmtree(stale, ignore_errors=True)


OPEN_SHELL_DIR = HERE / "open_shell"


def _brand_icon_assets() -> dict[str, bytes]:
    import struct

    files: dict[str, bytes] = {"favicon.svg": (HERE / "ui/brand-logo.svg").read_bytes()}
    tray_ico_bytes = (HERE.parent / "release/SCIAutoTray.ico").read_bytes()
    files["favicon.ico"] = tray_ico_bytes
    _, _ico_kind, _ico_count = struct.unpack_from("<HHH", tray_ico_bytes, 0)
    if _ico_kind != 1 or _ico_count < 1:
        raise ValueError("Invalid SCIAutoTray.ico header")
    _, _, _, _, _, _, _png_sz, _png_off = struct.unpack_from("<BBBBHHII", tray_ico_bytes, 6 + 16 * (_ico_count - 1))
    app_png = tray_ico_bytes[_png_off : _png_off + _png_sz]
    if not app_png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("SCIAutoTray.ico final frame must be PNG")
    files["app-icon.png"] = app_png
    return files


_OPEN_STYLES = (
    "styles/tokens.css", "styles/open-shell.css", "styles/hindsight.css",
    "styles/team-visual.css", "styles/model-visual.css",
)
_OPEN_SUBMODULE_DIRS = ("api", "store", "router", "components", "gates", "workspaces")
_RELATIVE_JS = re.compile(r"""(\b(?:from\s+|import\s*(?:\(\s*)?))(["'])(\.{1,2}/[\w./-]+\.m?js)\2""")


def _open_fonts():
    return sorted((OPEN_SHELL_DIR / "fonts").glob("*.woff2"))


def _open_modules():
    modules = {
        "open_shell/jsx-runtime.js": "sciauto-jsx-runtime.js",
        "open_shell/button-primitive.js": "sciauto-button-primitive.js",
        "open_shell/subagents-open.js": "sciauto-subagents.js",
        "open_shell/terminal-open.js": "sciauto-terminal.js",
        "open_shell/open-workbench.js": "sciauto-open-app.js",
    }
    for name in SHARED_OPEN_UI:
        modules["ui/" + name] = f"sciauto-{Path(name).stem}.js"
    for folder in _OPEN_SUBMODULE_DIRS:
        for source in sorted((OPEN_SHELL_DIR / folder).glob("*.js")):
            modules[f"open_shell/{folder}/{source.name}"] = f"sciauto-open-{folder}-{source.name}"
    if len(modules) != len(set(modules.values())):
        raise ValueError("工作台存在重复的模块输出路径")
    return modules


def _compile_open_module(source, modules):
    import posixpath

    def rewrite(match):
        prefix, quote, specifier = match.groups()
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), specifier))
        name = modules.get(target)
        return f"{prefix}{quote}./{name}{quote}" if name else match[0]

    text = (HERE / source).read_text(encoding="utf8")
    return _compact_generated_js(_RELATIVE_JS.sub(rewrite, text)).encode("utf8")


def open_shell_files() -> dict[str, bytes]:
    """Resolve imports against the same module manifest used to emit the flat asset directory."""
    modules = _open_modules()
    files = {f"assets/{name}": _compile_open_module(source, modules) for source, name in modules.items()}
    files["assets/sciauto-open-shell.css"] = b"\n".join((OPEN_SHELL_DIR / name).read_bytes() for name in _OPEN_STYLES)
    files["assets/sciauto-theme.css"] = (HERE / "ui/sciauto-theme.css").read_bytes()
    for font_file in _open_fonts():
        files[f"assets/{font_file.name}"] = font_file.read_bytes()
    files.update(_brand_icon_assets())
    icon_links = (
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        '<link rel="icon" href="/favicon.ico" sizes="any">'
        '<link rel="apple-touch-icon" href="/app-icon.png">'
        '<link rel="preload" href="/assets/geist-latin.woff2" as="font" type="font/woff2" crossorigin>'
        '<link rel="preload" href="/assets/jetbrains-mono-latin.woff2" as="font" type="font/woff2" crossorigin>'
    )
    style_links = (
        '<link rel="stylesheet" href="/assets/sciauto-open-shell.css">'
        '<link rel="stylesheet" href="/assets/sciauto-theme.css">'
    )
    mount_element = (
        '<div id="root"><main class="sciauto-boot" aria-live="polite">'
        '<strong><img src="/favicon.svg" width="44" height="44" alt="">SCIAuto</strong>'
        '<p id="sciauto-startup" role="status"><span class="sciauto-env-wave" aria-hidden="true">'
        '<span></span></span>正在加载工作台…</p>'
        '<div class="sciauto-boot-actions">'
        '<button id="sciauto-reload" class="sciauto-btn sciauto-btn-default sciauto-btn-sm" type="button" hidden>重新加载</button>'
        '<button id="sciauto-safe-reset" class="sciauto-btn sciauto-btn-outline sciauto-btn-sm" type="button" hidden>返回工作台</button>'
        "</div>"
        "<noscript>请启用 JavaScript。</noscript></main></div>"
    )
    build_id = renderer.tree_id({name: renderer.sha(data) for name, data in files.items()})
    files["index.html"] = (
        '<!doctype html><html lang="zh-CN" class="dark"><head><meta charset="utf-8">'
        f'<meta name="sciauto-build" content="{build_id}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>SCIAuto</title>{icon_links}{style_links}</head><body>{mount_element}"
        '<script type="module">import("/assets/sciauto-open-app.js").catch((err)=>{'
        'const status=document.getElementById("sciauto-startup");'
        'if(status){status.setAttribute("role","alert");status.textContent="工作台资源加载失败。请重新加载，若刚更新过应用，请保存其他窗口的草稿后重启。";'
        'const retry=document.getElementById("sciauto-reload");if(retry){retry.hidden=false;retry.onclick=()=>location.reload();}'
        'const reset=document.getElementById("sciauto-safe-reset");if(reset){reset.hidden=false;reset.onclick=()=>{location.pathname="/";};}}});</script></body></html>'
    ).encode("utf8")
    return files


def _compute_open_shell_stamp() -> str:
    # An in-place upgrade can preserve both file lengths and timestamps.
    # Restrict reads to build inputs, excluding bytecode and nearby developer files.
    candidates = [
        HERE.parent / "release/SCIAutoTray.ico",
        HERE / "local_assets.py",
        HERE / "workbench_ui.py",
    ]
    candidates.extend(OPEN_SHELL_DIR / name for name in _OPEN_STYLES)
    candidates.extend(HERE / "ui" / name for name in WORKBENCH_UI_FILES)
    candidates.extend(HERE / name for name in _open_modules() if name.startswith("open_shell/"))
    candidates.extend(_open_fonts())
    return renderer.tree_id({p.relative_to(HERE.parent).as_posix(): renderer.sha(p.read_bytes()) for p in candidates})


def _recent_builds(stamp_file):
    try:
        cached = json.loads(stamp_file.read_bytes())
    except (ValueError, OSError, RecursionError):
        return []
    if not isinstance(cached, dict):
        return []
    # Same two generations as the existing on-disk builds. Never nest history.
    return [dict(stamp=row["stamp"], expected=row["expected"])
            for row in (cached, cached.get("previous"))
            if isinstance(row, dict) and isinstance(row.get("stamp"), str)
            and isinstance(row.get("expected"), dict) and "index.html" in row["expected"]]


def _verify_bundle(target, expected):
    global _LAST_BUILD
    if renderer.inventory(target) != expected:
        raise ValueError("Local renderer build differs")
    _LAST_BUILD = (target.resolve(), expected)
    return target


def _publish_bundle(folder: Path, stamp_file: Path, source_stamp: str | None, builder) -> Path:
    recent = _recent_builds(stamp_file) if source_stamp is not None else []
    for row in recent:
        if row["stamp"] == source_stamp:
            expected = row["expected"]
            target = renderer.checked_target(folder, renderer.tree_id(expected))
            if target.is_dir():
                return _verify_bundle(target, expected)
    files = builder()
    expected = {name: renderer.sha(data) for name, data in files.items()}
    target = renderer.checked_target(folder, renderer.tree_id(expected))
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            stage = Path(tmp) / "site"
            for name, data in files.items():
                path = stage / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(data)
            publish(stage, target)
    _verify_bundle(target, expected)
    if source_stamp is not None:
        try:
            latest = {"stamp": source_stamp, "expected": expected}
            if recent and recent[0]["stamp"] != source_stamp:
                latest["previous"] = recent[0]
            stamp_file.write_text(json.dumps(latest), encoding="utf-8")
        except OSError:
            pass
    prune_local_builds(folder, target, keep=2)
    return target


def _compute_source_stamp(home: Path) -> str:
    h = hashlib.sha256()
    candidates = [
        HERE.parent / "release/SCIAutoTray.ico",
        HERE / "legacy_assets.py",
        HERE / "open_shell/store/rule-editor.js",
        home / "module-index.json",
        home / "baseline.json",
        home / "views/baseline.json",
    ]
    for image in sorted((home / "offline-media/image-templates").glob("*.webp")):
        if not image.is_symlink() and image.is_file():
            h.update(image.name.encode() + hashlib.sha256(image.read_bytes()).digest())
    for p in sorted(HERE.glob("local_*.py")):
        candidates.append(p)
    ui_dir = HERE / "ui"
    if ui_dir.is_dir():
        for p in sorted(ui_dir.rglob("*")):
            if p.is_file():
                candidates.append(p)
    for p in candidates:
        try:
            st = p.stat()
            h.update(f"{p.name}:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
        except OSError:
            h.update(f"{p.name}:missing\n".encode("utf-8"))
    return h.hexdigest()


def build(home=None):
    """Use the bundled workbench unless a caller explicitly provides another UI."""
    import os
    if os.environ.get("SCIAUTO_UI_MODE", "").strip().lower() != "open":
        dist = os.environ.get("SCIAUTO_DIST_DIR", "").strip()
        if dist:
            dist_path = Path(dist).resolve()
            if (dist_path / "index.html").is_file():
                return dist_path
            raise ValueError("SCIAUTO_DIST_DIR 需指向含 index.html 的构建目录；从渲染器生成时请清除此变量")

        renderer_dir = os.environ.get("SCIAUTO_RENDERER_DIR", "").strip()
        # Desktop wheels omit the source-only renderer and its dependencies.
        if home is not None and not (HERE / "legacy_assets.py").is_file():
            raise ValueError("安装版仅支持内置工作台或通过 SCIAUTO_DIST_DIR 指定已构建的页面。")
        if (renderer_dir or home is not None) and (HERE / "legacy_assets.py").is_file():
            workspace = Path(renderer_dir or home).resolve()
            if not (workspace / "module-index.json").is_file():
                if renderer_dir:
                    raise ValueError("SCIAUTO_RENDERER_DIR 需指向含 module-index.json 的有效渲染目录")
                raise ValueError(f"SCIAUTO 渲染目录缺少 module-index.json: {workspace}")
            folder = renderer.cache_path(workspace, "local-builds")
            return _publish_bundle(folder, folder / ".sciauto-input-stamp.json",
                                   _compute_source_stamp(workspace), lambda: product_files(workspace))

    open_anchor = OPEN_SHELL_DIR.parent.parent / ".open-shell-origin"
    folder = renderer.cache_path(open_anchor, "open-builds")
    return _publish_bundle(folder, folder / ".sciauto-open-stamp.json", _compute_open_shell_stamp(), open_shell_files)


def publish(stage,target):
    for attempt in range(5):
        try:
            stage.rename(target)
            return
        except (FileExistsError,PermissionError):
            if target.is_dir():
                return
            if attempt==4:
                raise
            time.sleep(0.1 * (attempt+1))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    print(renderer.export_cache_path(build(parser.parse_args().workspace)))
