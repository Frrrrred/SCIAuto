"""Content-addressed hook script trust store and pre/post/lifecycle hook runners."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from workbench.event_log import (
    _ctrl_key,
    cross_process_file_lock,
    get_host_control_lock,
    get_host_vault_root,
    get_or_create_dpapi_secret,
    get_workspace_guard_lock,
    host_control_write_scope,
    is_reparse_or_link,
    record_host_file_digest,
)
from workbench.tool_capabilities import SUBPROCESS_TOOL_NAMES


def _trust_store_path(workspace_path: Path) -> Path:
    meta = Path(workspace_path).resolve() / ".sciauto"
    meta.mkdir(parents=True, exist_ok=True)
    return meta / "hook_trust.json"


def _vault_trust_paths(root: Path) -> tuple[Path, Path]:
    from workbench.provenance import workspace_vault_dir

    vdir = workspace_vault_dir(root)
    return vdir / "hook_trust_vault.json", vdir / "hook_trust.lock"


def _compute_hook_trust_mac(root: Path, records: dict, *, allow_create: bool) -> str:
    key = get_or_create_dpapi_secret("hook_trust_mac.dpapi", label="SCIAutoHookTrust", allow_create=allow_create)
    canon = json.dumps(records or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    msg = f"hook-trust-v2|{_ctrl_key(root)}|{canon}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def _read_verified_vault_trust_records(root: Path, vault_store: Path) -> dict:
    if not vault_store.is_file():
        return {}
    try:
        raw_obj = json.loads(vault_store.read_text(encoding="utf-8"))
        records = raw_obj.get("trustedScripts")
        stored_mac = str(raw_obj.get("mac") or "")
        if not isinstance(records, dict) or not stored_mac:
            raise HookTrustError("宿主钩子授信保险库格式损坏")
        exp_mac = _compute_hook_trust_mac(root, records, allow_create=False)
    except FileNotFoundError as exc:
        raise HookTrustError(f"宿主钩子授信密钥缺失，拒绝验证钩子授信: {exc}") from exc
    except HookTrustError:
        raise
    except Exception as exc:
        raise HookTrustError(f"读取宿主钩子授信保险库失败: {exc}") from exc
    if not hmac.compare_digest(stored_mac, exp_mac):
        raise HookTrustError("宿主钩子授信保险库 HMAC 校验失败")
    return dict(records)


def trust_hook_script(workspace_path: str | Path, rel_script_path: str, *, approved_by: str = "user") -> str:
    from workbench.provenance import _atomic_fsync_write

    root = Path(workspace_path).resolve()
    rel = str(rel_script_path or "").replace("\\", "/").lstrip("/")
    vault_store, vault_lock = _vault_trust_paths(root)
    with get_workspace_guard_lock(root), cross_process_file_lock(vault_lock):
        lock_msg = _is_workspace_emergency_locked(root)
        if lock_msg:
            raise PermissionError(f"工程处于紧急完整性锁定状态，拒绝修改钩子授信: {lock_msg}")
        script_file = root / rel
        if (
            _first_reparse_between(root, script_file) is not None
            or root not in script_file.resolve().parents
            or not script_file.is_file()
            or is_reparse_or_link(script_file)
        ):
            raise FileNotFoundError(f"待授信钩子脚本不存在或越界: {rel}")
        digest = _sha256_file(script_file)
        # Authoritative source is ONLY the DPAPI-HMAC-protected vault file (NEVER workspace `.sciauto/hook_trust.json`!)
        records = _read_verified_vault_trust_records(root, vault_store) if vault_store.is_file() else {}
        records[rel] = {
            "sha256": digest,
            "approvedBy": str(approved_by or "user"),
            "trustedAtMs": int(time.time() * 1000),
        }
        mac = _compute_hook_trust_mac(root, records, allow_create=True)
        vault_bytes = (
            json.dumps({"version": 2, "trustedScripts": records, "mac": mac}, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        _atomic_fsync_write(vault_store, vault_bytes)

        mirror_bytes = (json.dumps({"trustedScripts": records}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        store_file = _trust_store_path(root)
        with host_control_write_scope(store_file):
            _atomic_restore_from_bytes(root, mirror_bytes, store_file)
            record_host_file_digest(store_file, hashlib.sha256(mirror_bytes).hexdigest(), mirror_bytes)
        return digest


def _load_trusted_hook_bytes(workspace_path: str | Path, rel_script_path: str, declared_sha256: str = "") -> tuple[str, bytes]:
    root = Path(workspace_path).resolve()
    rel = str(rel_script_path or "").replace("\\", "/").lstrip("/")
    vault_store, vault_lock = _vault_trust_paths(root)
    with get_workspace_guard_lock(root), cross_process_file_lock(vault_lock):
        lock_msg = _is_workspace_emergency_locked(root)
        if lock_msg:
            raise HookTrustError(f"工程处于紧急完整性锁定状态，拒绝加载钩子: {lock_msg}")
        script_file = root / rel
        if (
            _first_reparse_between(root, script_file) is not None
            or root not in script_file.resolve().parents
            or not script_file.is_file()
            or is_reparse_or_link(script_file)
        ):
            raise HookTrustError(f"钩子脚本不存在或越出工程目录: {rel}")
        script_bytes = script_file.read_bytes()
        actual_sha = hashlib.sha256(script_bytes).hexdigest()
        if declared_sha256 and actual_sha != declared_sha256.strip().lower():
            raise HookTrustError(f"钩子脚本 `{rel}` 内容已被修改（SHA-256 失配），授信已自动失效，请重新审核授信。")
        if not vault_store.is_file():
            raise HookTrustError(f"钩子脚本 `{rel}` 尚未经过宿主安全保险库授信")
        vault_records = _read_verified_vault_trust_records(root, vault_store)
        v_rec = vault_records.get(rel)
        if not isinstance(v_rec, dict) or v_rec.get("sha256") != actual_sha:
            raise HookTrustError(f"钩子脚本 `{rel}` 未在宿主授信保险库登记或哈希失配，拒绝执行")

        store_file = _trust_store_path(root)
        with get_host_control_lock(store_file):
            if (
                _first_reparse_between(root, store_file) is not None
                or not store_file.is_file()
                or is_reparse_or_link(store_file)
            ):
                raise HookTrustError(f"钩子脚本 `{rel}` 工程内授信镜像缺失或异常")
            try:
                ws_data = json.loads(store_file.read_text(encoding="utf-8"))
            except Exception as exc:
                raise HookTrustError(f"钩子授信文件解析失败: {exc}") from exc
        ws_rec = (ws_data.get("trustedScripts") or {}).get(rel)
        if not isinstance(ws_rec, dict) or ws_rec.get("sha256") != actual_sha:
            raise HookTrustError(f"钩子脚本 `{rel}` 的磁盘内容与已授信哈希不一致，拒绝执行")
        return actual_sha, script_bytes


def verify_hook_script_trust(workspace_path: str | Path, rel_script_path: str, declared_sha256: str = "") -> str:
    actual_sha, _ = _load_trusted_hook_bytes(workspace_path, rel_script_path, declared_sha256)
    return actual_sha


def _mentions_host_vault(text: str) -> bool:
    low = str(text or "").casefold()
    if not low:
        return False
    if ".sciauto_blind_vault" in low or "sciauto_blind_vault_dir" in low:
        return True
    try:
        vroot = str(get_host_vault_root()).casefold()
        if vroot and (vroot in low or vroot.replace("\\", "/") in low):
            return True
    except (OSError, RuntimeError, ValueError):
        pass
    return False


def _deny_hook(guard: str, reason: str) -> dict:
    return {"allowed": False, "guard": guard, "reason": reason}


def run_pre_tool_hooks(workspace_path: str | Path | None, tool_name: str, args: dict, *, reviewed_tables=None) -> dict:
    if workspace_path is not None:
        lock_msg = _is_workspace_emergency_locked(Path(workspace_path).resolve())
        if lock_msg:
            return _deny_hook("raw_data_immutable", lock_msg)
    candidates = _extract_path_candidates(args, tool_name=tool_name)
    for cand in candidates:
        if _mentions_host_vault(cand):
            return _deny_hook("control_plane_immutable", f"确定性科研钩子拦截（control_plane_immutable）：严禁访问宿主安全保险库路径 `{cand}`。")
        if tool_name not in WRITE_TOOL_NAMES and _aliases_protected_inode(cand, workspace_path, only_blind=True) == "blind_data_locked":
            return _deny_hook("blind_data_locked", f"确定性科研钩子拦截（blind_data_locked）：路径 `{cand}` 通过硬链接或重解析点指向未揭盲盲法文件，严禁读取。")
    if tool_name in SUBPROCESS_TOOL_NAMES:
        from workbench import tool_permissions as _tp

        review = {"tool_name":tool_name,"reviewed_tables":reviewed_tables} if reviewed_tables else {}
        sub_check_chunks: list[str] = [_tp._collect_subprocess_source_text(args, workspace_path=workspace_path, **review)]
        for k in ("code", "script", "command", "cmd", "source"):
            val = args.get(k)
            if isinstance(val, str) and val:
                sub_check_chunks.append(val)
            elif isinstance(val, (list, tuple)):
                sub_check_chunks.extend(str(x) for x in val if x)
        if isinstance(args.get("argv"), (list, tuple)):
            sub_check_chunks.extend(str(x) for x in args["argv"] if x)
        if _mentions_host_vault(" ".join(sub_check_chunks)):
            return _deny_hook("control_plane_immutable", "确定性科研钩子拦截（control_plane_immutable）：严禁子进程访问或修改宿主安全保险库目录。")
    if tool_name in WRITE_TOOL_NAMES:
        for cand in candidates:
            if _is_raw_protected_rel(cand, workspace_path):
                return _deny_hook("raw_data_immutable", f"确定性科研钩子拦截（raw_data_immutable）：原始数据路径 `{cand}` 为只读保护区，严禁覆写或修改。")
            if _is_control_plane_protected_rel(cand, workspace_path):
                return _deny_hook("control_plane_immutable", f"确定性科研钩子拦截（control_plane_immutable）：系统控制面路径 `{cand}`（`.sciauto/`）严禁智能体覆写或篡改。")
            if _is_host_exec_persistence_rel(cand, workspace_path):
                return _deny_hook("host_exec_persistence_immutable", f"确定性科研钩子拦截（host_exec_persistence_immutable）：禁止写入宿主持久化自动执行路径 `{cand}`（如 `.git/`、`.vscode/`、`.github/workflows/`、`.envrc`）。")
            aliased_guard = _aliases_protected_inode(cand, workspace_path)
            if aliased_guard:
                return _deny_hook(aliased_guard, f"确定性科研钩子拦截（{aliased_guard}）：路径 `{cand}` 通过硬链接或重解析点指向受保护区文件，严禁写入。")
        if tool_name in SUBPROCESS_TOOL_NAMES:
            joined = " ".join(sub_check_chunks)
            if re.search(r"(?:^|[\s\"'/\\])(?:\.sciauto)(?:[/\\]|[\"'\s]|$)", joined, re.I) and re.search(
                r"(?:>|rm\b|del\b|mv\b|move\b|cp\b|copy\b|tee\b|set-content\b|out-file\b|open\s*\(|write_text|write_bytes|rmtree|unlink|sqlite3\b|createjunction|mklink|--inplace|-i\b)",
                joined, re.I,
            ):
                return _deny_hook("control_plane_immutable", "确定性科研钩子拦截（control_plane_immutable）：禁止通过命令行或脚本改写 `.sciauto/` 控制面。")
            if re.search(
                r"(?:^|[\s\"'/\\])(?:\.git[/\\](?:hooks|config)|\.vscode|\.devcontainer|\.husky|\.github[/\\](?:workflows|actions)|\.envrc|\.rprofile|\.renviron|\.pre-commit-config|\.code-workspace)(?:[/\\]|[\"'\s]|$)",
                joined, re.I,
            ) and re.search(
                r"(?:>|rm\b|del\b|mv\b|move\b|cp\b|copy\b|tee\b|set-content\b|out-file\b|open\s*\(|write_text|write_bytes|writeLines|cat\s*\(|sink\s*\(|createjunction|mklink)",
                joined, re.I,
            ):
                return _deny_hook("host_exec_persistence_immutable", "确定性科研钩子拦截（host_exec_persistence_immutable）：禁止子进程或脚本改写宿主持久化自动执行配置。")
            if tool_name in ("sciauto_run_command", "terminal") and re.search(
                r"(?:>\s*['\"]?(?:\./)?(?:raw|data[/\\]raw)(?:[/\\]|[\"'\s]|$)"
                r"|\b(?:rm|del|mv|move|tee|set-content|out-file|ln|mklink|createjunction)\b[^\n;|&]*['\"\s/\\](?:raw|data[/\\]raw)(?:[/\\]|[\"'\s]|$)"
                r"|\b(?:cp|copy)\b[^\n;|&]+\s+['\"]?(?:\./)?(?:raw|data[/\\]raw)(?:[/\\]|[\"'\s]|$)"
                r"|(?:--inplace|-i\b)[^\n;|&]*(?:raw|data[/\\]raw))",
                joined, re.I,
            ):
                return _deny_hook("raw_data_immutable", "确定性科研钩子拦截（raw_data_immutable）：禁止通过命令行或内联脚本改写原始数据目录。")
    if workspace_path is not None:
        custom = run_lifecycle_hooks(workspace_path, event="PreToolUse", context={"tool": tool_name, "args": args})
        if not custom["allowed"]:
            return custom
    return {"allowed": True, "guard": None, "reason": ""}


def _collect_workspace_bib_keys(root: Path) -> set[str]:
    keys: set[str] = set()
    for bib in _walk_no_reparse(root):
        if not bib.is_file() or not bib.name.lower().endswith(".bib"):
            continue
        if any(p.startswith(".") for p in bib.relative_to(root).parts):
            continue
        try:
            txt = bib.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        keys.update(m.group(1).strip() for m in _BIB_KEY_RE.finditer(txt))
    return keys


def run_post_tool_hooks(workspace_path: str | Path | None, tool_name: str, args: dict) -> list[dict]:
    advisories: list[dict] = []
    if workspace_path is None or tool_name not in ("sciauto_write_file", "sciauto_edit_file", "sciauto_compile_manuscript"):
        return advisories
    root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
    raw_p = str(args.get("path") or "").strip()
    if not raw_p or "\x00" in raw_p:
        return advisories
    norm_s = _strip_win32_extended_prefix(raw_p).replace("/", "\\") if os.name == "nt" else raw_p.replace("\\", "/")
    cand_p = Path(norm_s)
    cand_targets: list[Path] = []
    if cand_p.is_absolute():
        cand_targets.append(cand_p)
        if os.name != "nt" and norm_s.startswith("/"):
            cand_targets.append(root / norm_s.lstrip("/"))
    elif os.name == "nt" and norm_s.startswith("\\") and not norm_s.startswith("\\\\"):
        if root.drive:
            cand_targets.append(Path(root.drive + norm_s))
        cand_targets.append(root / norm_s.lstrip("\\"))
    else:
        cand_targets.append(root / cand_p)
    if os.name == "nt":
        for rt in list(cand_targets):
            w32_rt = _nt_win32_equiv_path(rt)
            if w32_rt not in cand_targets:
                cand_targets.append(w32_rt)

    target: Path | None = None
    rel = ""
    for raw_target in cand_targets:
        if _first_reparse_between(root, raw_target) is not None:
            continue
        op_raw = _nt_verbatim_path(raw_target)
        if not os.path.lexists(op_raw) or is_reparse_or_link(op_raw) or not op_raw.is_file():
            continue
        try:
            cand_res = Path(_strip_win32_extended_prefix(str(raw_target.resolve())))
        except OSError:
            continue
        rel_parts = _rel_under_root_ci_safe(cand_res, root)
        if rel_parts:
            target = cand_res
            rel = "/".join(rel_parts)
            break
    if target is None or not rel:
        return advisories

    name_low = target.name.lower()
    if name_low in ENV_MANIFEST_NAMES:
        advisories.append(
            {
                "guard": "env_lock_guard",
                "severity": "warning",
                "path": rel,
                "message": f"检测到环境依赖清单 `{rel}` 变更，后续安装新包须经人工点名复核。",
            }
        )

    try:
        src = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return advisories

    if name_low.endswith((".py", ".r")):
        if _UNSEEDED_RNG_RE.search(src) and not _SEED_SET_RE.search(src):
            advisories.append(
                {
                    "guard": "rng_seed_audit",
                    "severity": "warning",
                    "path": rel,
                    "message": f"`{rel}` 含有随机采样调用但未检测到显式随机种子固定（建议设置 seed / default_rng）。",
                }
            )

    if name_low.endswith(".tex"):
        cited = {k.strip() for m in _TEX_CITE_RE.finditer(src) for k in m.group(1).split(",") if k.strip()}
        if cited:
            bib_keys = _collect_workspace_bib_keys(root)
            missing = sorted(cited - bib_keys)
            if missing:
                advisories.append(
                    {
                        "guard": "citation_bib_verify",
                        "severity": "warning",
                        "path": rel,
                        "missingKeys": missing,
                        "message": f"`{rel}` 引用了工程 `.bib` 中不存在的条目: {', '.join(missing[:8])}",
                    }
                )

    post_lh = run_lifecycle_hooks(root, event="PostToolUse", context={"tool": tool_name, "path": rel})
    if not post_lh["allowed"]:
        guard_id = str(post_lh.get("guard") or "custom_post_hook")
        if guard_id.startswith("custom_hook_guard:"):
            raise PermissionError(post_lh["reason"])
        advisories.append(
            {
                "guard": guard_id,
                "severity": "blocker",
                "path": rel,
                "message": post_lh["reason"],
            }
        )
    return advisories


def run_lifecycle_hooks(workspace_path: str | Path, *, event: str, context: dict | None = None) -> dict:
    from workbench import agent_tools

    if event not in ALLOWED_EVENTS:
        raise ValueError(f"未知生命周期钩子事件: {event!r}")
    root = Path(workspace_path).resolve()
    # Acquire `ws_guard_lock` BEFORE reading `hooks.json` or verifying trust (`A1 P0-2`: zero TOCTOU race!)
    with get_workspace_guard_lock(root):
        lock_msg = _is_workspace_emergency_locked(root)
        if lock_msg:
            return {
                "allowed": False,
                "guard": "raw_data_immutable",
                "reason": lock_msg,
                "executed": 0,
                "results": [],
            }
        from workbench.process_monitor import project_safe_mode
        if project_safe_mode(root):
            return {"allowed":True,"executed":0,"results":[],"reason":"safe_mode"}
        cfg_file = root / ".sciauto" / "hooks.json"
        with get_host_control_lock(cfg_file):
            if (
                _first_reparse_between(root, cfg_file) is not None
                or not cfg_file.is_file()
                or is_reparse_or_link(cfg_file)
            ):
                return {"allowed": True, "executed": 0, "results": []}
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))

        hook_specs = [
            spec
            for spec in (cfg.get("hooks") or [])
            if isinstance(spec, dict) and spec.get("event") == event and str(spec.get("script") or "").strip()
        ]
        if not hook_specs:
            return {"allowed": True, "executed": 0, "results": []}

        if agent_tools._blind_locks_require_docker(root):
            return {"allowed":False,"guard":"blind_holdout_guard","executed":0,"results":[],
                    "reason":"工程盲态禁止宿主生命周期脚本"}
        results = []
        for spec in hook_specs:
            rel_script = str(spec.get("script") or "").strip()
            _, verified_bytes = _load_trusted_hook_bytes(root, rel_script, str(spec.get("trustSha256") or ""))
            payload_bytes = json.dumps({"event": event, "context": context or {}}, ensure_ascii=False).encode("utf-8")
            timeout_sec = max(1, min(int(spec.get("timeoutSec") or 15), 60))
            snap = capture_raw_guard_snapshot(root)
            try:
                with tempfile.TemporaryDirectory(prefix="sciauto-hook-exec-", ignore_cleanup_errors=True) as exec_dir:
                    runner_file = Path(exec_dir) / "hook_runner.py"
                    runner_file.write_bytes(verified_bytes)
                    # Strict allowlisted environment + `-I -B` + Job Object `KILL_ON_JOB_CLOSE` kills any grandchild processes!
                    env = {
                        "PATH": os.environ.get("PATH", ""),
                        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                        "WINDIR": os.environ.get("WINDIR", ""),
                        "TEMP": exec_dir,
                        "TMP": exec_dir,
                        "HOME": exec_dir,
                        "PYTHONUTF8": "1",
                        "SCIAUTO_WORKSPACE_ROOT": str(root),
                    }
                    rc, out_txt, err_txt = agent_tools._run_guarded_process(
                        [sys.executable, "-I", "-B", str(runner_file)],
                        exec_dir,
                        lambda: None,
                        timeout_sec,
                        stdin_bytes=payload_bytes,
                        custom_env=env,
                        policy_root=root,
                    )
            finally:
                guard_viol = enforce_raw_guard_post_check(root, snap)
            if guard_viol:
                return {
                    "allowed": False,
                    "guard": f"custom_hook_guard:{rel_script}",
                    "reason": guard_viol,
                    "executed": len(results) + 1,
                    "results": results,
                }
            results.append({"script": rel_script, "exitCode": rc, "output": (out_txt or err_txt or "").strip()[:400]})
            if rc == 2:
                return {
                    "allowed": False,
                    "guard": f"custom_hook:{rel_script}",
                    "reason": (err_txt or out_txt or f"自定义钩子 {rel_script} 阻断执行").strip()[:400],
                    "executed": len(results),
                    "results": results,
                }
        return {"allowed": True, "executed": len(results), "results": results}
