"""Host-state snapshot verification, NTFS case reconciliation, and readonly tree audit."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import uuid

from workbench.event_log import (
    _ctrl_key,
    active_host_writers_for,
    is_host_active_temp_file,
    is_reparse_or_link,
)


def _verify_or_restore_host_state(
    root: Path,
    rel: str,
    target_path: Path,
    h_sha: str | None,
    h_bytes: bytes | None,
    violations: list[str],
    restore_errors: list[str],
    mode=None,
) -> None:
    """Fault-tolerantly verify a file touched by the host (`h_sha` / `h_bytes`), failing closed into `restore_errors` if unrecoverable."""
    try:
        mid_rep = _ensure_ancestor_rwx(target_path, root) or _first_reparse_between(root, target_path)
        if h_sha is None:
            if mid_rep is not None:
                violations.append(rel)
                if mid_rep != root and root in mid_rep.parents:
                    _remove_path_no_follow(mid_rep, root=root)
                return
            if os.path.lexists(_nt_verbatim_path(target_path)):
                violations.append(rel)
                _remove_path_no_follow(target_path, root=root)
            return
        op_target = _nt_verbatim_path(target_path)
        exists_now = mid_rep is None and os.path.lexists(op_target)
        valid = False
        if exists_now and not is_reparse_or_link(op_target) and op_target.is_file():
            lst = op_target.lstat()
            if (
                (stat.S_IMODE(lst.st_mode) == mode if mode is not None else (lst.st_mode & stat.S_IRUSR) != 0)
                and not (os.name == "nt" and _exact_on_disk_rel(root, target_path) != rel)
                and lst.st_nlink == 1
                and _sha256_file(target_path) == h_sha
            ):
                valid = True
        if not valid:
            violations.append(rel)
            if h_bytes is not None and hashlib.sha256(h_bytes).hexdigest() == h_sha:
                _atomic_restore_from_bytes(root, h_bytes, target_path)
                if mode is not None:
                    os.chmod(target_path, mode, follow_symlinks=False)
                if (
                    _first_reparse_between(root, target_path) is not None
                    or (os.name == "nt" and _exact_on_disk_rel(root, target_path) != rel)
                    or _sha256_file(target_path) != h_sha
                    or target_path.lstat().st_nlink != 1
                    or (mode is not None and stat.S_IMODE(target_path.lstat().st_mode) != mode)
                ):
                    restore_errors.append(f"{rel}: host_file_post_restore_verify_failed")
            else:
                restore_errors.append(f"{rel}: host_file_state_unrecoverable")
    except Exception as exc:
        if rel not in violations:
            violations.append(rel)
        restore_errors.append(f"{rel}: {exc}")


def _verify_or_restore_snapshot_entry(
    root: Path,
    rel: str,
    target_path: Path,
    rec: dict,
    violations: list[str],
    restore_errors: list[str],
    *,
    check_ino: bool = False,
) -> None:
    """Fault-tolerantly verify an untouched snapshot file (`sha256`, `nlink`, optional `ino`) and restore from backup."""
    try:
        mid_rep = _ensure_ancestor_rwx(target_path, root) or _first_reparse_between(root, target_path)
        op_target = _nt_verbatim_path(target_path)
        bad = False
        if (
            mid_rep is not None
            or not os.path.lexists(op_target)
            or is_reparse_or_link(op_target)
            or not op_target.is_file()
        ):
            bad = True
        else:
            lst = op_target.lstat()
            max_nlink = int(rec.get("nlink", 1))
            if (
                ("mode" not in rec and (lst.st_mode & stat.S_IRUSR) == 0)
                or ("mode" in rec and stat.S_IMODE(lst.st_mode) != rec["mode"])
                or (os.name == "nt" and _exact_on_disk_rel(root, target_path) != rel)
                or lst.st_nlink > max_nlink
                or (check_ino and "ino" in rec and (lst.st_dev, lst.st_ino) != tuple(rec["ino"]))
                or _sha256_file(target_path) != rec["sha256"]
            ):
                bad = True
        if bad:
            violations.append(rel)
            _atomic_restore_from_backup(
                root,
                Path(rec["backup_file"]),
                target_path,
                expected_sha256=rec["sha256"],
                inline_bytes=rec.get("inline_bytes"),
                preserve_inode=False,
                mode=rec.get("mode"),
            )
    except Exception as exc:
        if rel not in violations:
            violations.append(rel)
        restore_errors.append(f"{rel}: {exc}")


def _dir_rel_key(rel_posix: str) -> str:
    if os.name == "nt":
        return "/".join(seg.rstrip(". ").casefold() for seg in str(rel_posix).split("/") if seg)
    return str(rel_posix)


def _reconcile_nt_case_dir(
    root: Path, canon_dp: Path, canon_rel: str, violations: list[str], restore_errors: list[str]
) -> None:
    """Restore case-renamed directory in-place on NTFS, or delete `FileCaseSensitiveInformation` / trailing-dot impostor (`A1b-3`)."""
    if os.name != "nt" or not canon_dp.parent.is_dir() or is_reparse_or_link(canon_dp.parent):
        return
    try:
        with os.scandir(canon_dp.parent) as cit:
            for ce in list(cit):
                ce_p = Path(ce.path)
                if ce.name != canon_dp.name and ce.name.rstrip(". ").casefold() == canon_dp.name.rstrip(". ").casefold():
                    violations.append(canon_rel)
                    if _has_nt_verbatim_hazard_seg(ce.name) or is_reparse_or_link(_nt_verbatim_path(ce_p)) or not ce.is_dir(follow_symlinks=False):
                        _remove_path_no_follow(ce_p, root=root)
                    elif os.path.lexists(canon_dp):
                        if (ce_p.lstat().st_dev, ce_p.lstat().st_ino) == (canon_dp.lstat().st_dev, canon_dp.lstat().st_ino):
                            tmp_c = canon_dp.with_name(f".sciauto-dcase-{uuid.uuid4().hex[:8]}")
                            os.replace(ce_p, tmp_c)
                            os.replace(tmp_c, canon_dp)
                        else:
                            _remove_path_no_follow(ce_p, root=root)
                    else:
                        os.replace(ce_p, canon_dp)
    except Exception as exc:
        restore_errors.append(f"{canon_rel}: {exc}")


def _exact_on_disk_rel(root: Path, target: Path) -> str | None:
    """Return the exact on-disk relative POSIX path from `root` to `target` via `os.scandir` (PEP 235 exact-case audit!)."""
    try:
        rel_parts = target.relative_to(root).parts
    except ValueError:
        return None
    cur = root
    actual: list[str] = []
    for seg in rel_parts:
        if not cur.is_dir() or is_reparse_or_link(cur):
            return None
        matched: str | None = None
        seg_cf = seg.casefold()
        with os.scandir(cur) as it:
            for ent in it:
                if ent.name == seg:
                    matched = ent.name
                    break
                if matched is None and ent.name.casefold() == seg_cf:
                    matched = ent.name
        if matched is None:
            return None
        actual.append(matched)
        cur = cur / matched
    return "/".join(actual)


def _reconcile_nt_case_file(
    root: Path, fp: Path, rel: str, canon_rel: str, violations: list[str], restore_errors: list[str]
) -> tuple[Path, str] | None:
    """Restore case-renamed file in-place on NTFS, or delete `FileCaseSensitiveInformation` / trailing-dot / device impostor returning `None` (`A1b-1/3`)."""
    if any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
        violations.append(rel)
        try:
            _remove_path_no_follow(fp, root=root)
        except Exception as exc:
            restore_errors.append(f"{rel}: {exc}")
        return None
    canon_p = root / canon_rel
    same_ino = False
    try:
        if os.path.lexists(canon_p) and not is_reparse_or_link(canon_p):
            same_ino = (fp.lstat().st_dev, fp.lstat().st_ino) == (canon_p.lstat().st_dev, canon_p.lstat().st_ino)
    except OSError:
        same_ino = False
    if same_ino:
        violations.append(canon_rel)
        try:
            _ensure_ancestor_rwx(fp, root)
            try:
                os.chmod(fp, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            tmp_fc = canon_p.with_name(f".sciauto-fcase-{uuid.uuid4().hex[:8]}")
            os.replace(fp, tmp_fc)
            os.replace(tmp_fc, canon_p)
            return canon_p, canon_rel
        except Exception as exc:
            restore_errors.append(f"{rel}: {exc}")
            return fp, rel
    violations.append(rel)
    try:
        _remove_path_no_follow(fp, root=root)
    except Exception as exc:
        restore_errors.append(f"{rel}: {exc}")
    return None


def _ancestor_rels(rel_paths) -> set[str]:
    out: set[str] = set()
    for rel in rel_paths:
        parts = [p for p in str(rel).split("/") if p]
        for idx in range(1, len(parts)):
            out.add("/".join(parts[:idx]))
    return out


def _audit_sqlite_stat_ok(root: Path, db_f: Path, db_rel: str, restore_errors: list[str]) -> tuple[bool, list]:
    if (
        _first_reparse_between(root, db_f) is not None
        or not os.path.lexists(db_f)
        or is_reparse_or_link(db_f)
        or not db_f.is_file()
        or (os.name == "nt" and _exact_on_disk_rel(root, db_f) != db_rel)
        or db_f.lstat().st_nlink != 1
        or (db_f.lstat().st_mode & (stat.S_IWRITE | stat.S_IREAD)) != (stat.S_IWRITE | stat.S_IREAD)
    ):
        restore_errors.append(f"final_audit_sqlite_stat:{db_rel}")
        return False, []
    sidecars = list(_iter_existing_sqlite_sidecars(db_f))
    for sfx, _side_f in sidecars:
        restore_errors.append(f"final_audit_sqlite_sidecar:{db_rel}{sfx}")
    return True, sidecars


def _audit_host_tree_file(
    root: Path,
    root_key_path: Path,
    fp: Path,
    rel: str,
    final_host_files: dict,
    seen_fkeys: set[str] | None,
    stray_tag: str,
    mismatch_tag: str,
    restore_errors: list[str],
) -> None:
    fkey = _ctrl_key(fp)
    st_pair = final_host_files.get(fkey)
    canon_rel = Path(fkey).relative_to(root_key_path).as_posix()
    if (
        not st_pair
        or st_pair[0] is None
        or (seen_fkeys is not None and fkey in seen_fkeys)
        or (os.name == "nt" and _exact_on_disk_rel(root, fp) != canon_rel)
    ):
        restore_errors.append(f"{stray_tag}:{rel}")
    elif (not fp.is_file() or not _matches_host_mode(fp, final_host_files.modes.get(fkey))
          or fp.lstat().st_nlink > 1 or _sha256_file(fp) != st_pair[0]):
        restore_errors.append(f"{mismatch_tag}:{rel}")
    elif seen_fkeys is not None:
        seen_fkeys.add(fkey)


def _matches_host_mode(path, mode):
    bits = path.lstat().st_mode
    return stat.S_IMODE(bits) == mode if mode is not None else bool(bits & stat.S_IRUSR)


def _final_readonly_audit(
    root: Path,
    seq_start: int,
    raw_expected: dict[str, dict],
    ctrl_expected: dict[str, dict],
    sqlite_expected: dict[str, dict],
    cas_expected: dict[str, dict],
    restore_errors: list[str],
    persist_expected: dict[str, dict] | None = None,
    persist_dirs_pre: set[str] | None = None,
    raw_dirs_pre: set[str] | None = None,
    ctrl_dirs_pre: set[str] | None = None,
    cas_dirs_pre: set[str] | None = None,
) -> None:
    """Final bidirectional read-only pass before setting `clean_completion=True`."""
    final_host_files, final_inits, final_db_ops = _parse_mutations_snapshot(seq_start)
    for anc in (root, root / "raw", root / "data", root / "data" / "raw", root / ".sciauto", root / ".sciauto" / "objects"):
        if os.path.lexists(anc):
            rel_anc = "." if anc == root else anc.relative_to(root).as_posix()
            if is_reparse_or_link(anc):
                restore_errors.append(f"final_audit_reparse:{rel_anc}")
            elif anc.is_dir() and (anc.lstat().st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                restore_errors.append(f"final_audit_dir_mode:{rel_anc}")

    for db_rel, specs in GUARDED_SQLITE_SPECS.items():
        try:
            db_f = root / db_rel
            db_k = _ctrl_key(db_f)
            pre_r = sqlite_expected.get(db_rel)
            d_ops = final_db_ops.get(db_k, [])
            if pre_r is None and db_k not in final_inits and not d_ops:
                if os.path.lexists(db_f):
                    restore_errors.append(f"final_audit_unexpected_sqlite:{db_rel}")
                continue
            if pre_r is not None:
                ok_st, sidecars_f = _audit_sqlite_stat_ok(root, db_f, db_rel, restore_errors)
                if not ok_st:
                    continue
                if not sidecars_f and not d_ops and db_k not in final_inits and _sha256_file(db_f) == str(pre_r.get("disk_sha256") or pre_r["sha256"]):
                    continue
            exp_t, exp_master = _derive_expected_sqlite_state(db_rel, pre_r, specs, d_ops, force_init=(db_k in final_inits))
            h_init = (db_k in final_inits) or any(bool(m) for m in exp_t.values()) or bool(d_ops)
            if pre_r is None and not h_init:
                if os.path.lexists(db_f):
                    restore_errors.append(f"final_audit_unexpected_sqlite:{db_rel}")
                continue
            if pre_r is None and not _audit_sqlite_stat_ok(root, db_f, db_rel, restore_errors)[0]:
                continue
            trig_v, cur_ddls, act_tbls, jmode, integ = _read_sqlite_schema_and_rows(db_f, specs)
            cur_master = _read_sqlite_master_catalog(db_f)
            pre_ddls = dict(pre_r.get("table_ddls") or {}) if pre_r else {}
            if trig_v or integ != "ok" or jmode == "wal" or cur_master != exp_master or any(cur_ddls.get(t) != d for t, d in pre_ddls.items()) or act_tbls != exp_t:
                restore_errors.append(f"final_audit_sqlite_mismatch:{db_rel}")
        except Exception as exc:
            restore_errors.append(f"final_audit_sqlite_error({db_rel}): {exc}")

    groups_to_check: list[tuple[str, dict[str, dict]]] = [("raw", raw_expected), ("ctrl", ctrl_expected), ("cas", cas_expected)]
    if persist_expected is not None:
        groups_to_check.append(("persist", persist_expected))

    for group_name, exp_map in groups_to_check:
        for rel, rec in exp_map.items():
            try:
                fkey = rec.get("file_key") or _ctrl_key(root / rel)
                exp_sha, max_nlink = (final_host_files[fkey][0], 1) if fkey in final_host_files else (rec["sha256"], int(rec.get("nlink", 1)) if group_name in ("raw", "persist") else 1)
                target = root / rel
                if exp_sha is None:
                    if _first_reparse_between(root, target) is not None or os.path.lexists(_nt_verbatim_path(target)):
                        restore_errors.append(f"final_audit_unexpected_present:{rel}")
                elif _first_reparse_between(root, target) is not None or not os.path.lexists(target) or is_reparse_or_link(target) or not target.is_file() or (os.name == "nt" and _exact_on_disk_rel(root, target) != rel):
                    restore_errors.append(f"final_audit_missing:{rel}")
                elif (fkey not in final_host_files and "mode" in rec and stat.S_IMODE(target.lstat().st_mode) != rec["mode"]
                      or fkey in final_host_files and final_host_files.modes.get(fkey) is not None
                      and stat.S_IMODE(target.lstat().st_mode) != final_host_files.modes[fkey]
                      or "mode" not in rec and (target.lstat().st_mode & stat.S_IRUSR) == 0
                      or target.lstat().st_nlink > max_nlink):
                    restore_errors.append(f"final_audit_mismatch:{rel}")
                elif _sha256_file(target) != exp_sha:
                    idea_exp_fp = rec.get("idea_exec_fp") if group_name == "persist" else None
                    if not (idea_exp_fp is not None and _idea_workspace_exec_fingerprint(target.read_bytes()) == idea_exp_fp):
                        restore_errors.append(f"final_audit_mismatch:{rel}")
            except Exception as exc:
                restore_errors.append(f"final_audit_error({rel}): {exc}")

    try:
        root_key_path = Path(_ctrl_key(root))
        live_host_rels = [Path(fk).relative_to(root_key_path).as_posix() for fk, (sh, _) in final_host_files.items() if sh is not None and fk.startswith(str(root_key_path) + os.sep)]
        valid_raw_dirs = (raw_dirs_pre or set()) | _ancestor_rels(list(raw_expected.keys()) + list(raw_dirs_pre or ()) + [r for r in live_host_rels if r.startswith(("raw/", "data/raw/"))])
        valid_ctrl_dirs = (ctrl_dirs_pre or set()) | _ancestor_rels(list(ctrl_expected.keys()) + list(ctrl_dirs_pre or ()) + list(GUARDED_SQLITE_SPECS.keys()) + [r for r in live_host_rels if r.startswith(".sciauto/") and not r.startswith(".sciauto/objects/")])
        valid_cas_dirs = (cas_dirs_pre or set()) | _ancestor_rels(list(cas_expected.keys()) + list(cas_dirs_pre or ()) + [r for r in live_host_rels if r.startswith(".sciauto/objects/")])

        seen_raw_fkeys: set[str] = set()
        for fp in _iter_raw_paths(root, include_dirs=True):
            rel = fp.relative_to(root).as_posix()
            if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
                restore_errors.append(f"final_audit_verbatim_hazard:{rel}")
            elif is_reparse_or_link(_nt_verbatim_path(fp)):
                restore_errors.append(f"final_audit_stray_reparse:{rel}")
            elif fp.is_dir():
                if (fp.lstat().st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                    restore_errors.append(f"final_audit_dir_mode:{rel}")
                elif rel not in valid_raw_dirs:
                    restore_errors.append(f"final_audit_stray_raw_dir:{rel}")
            elif rel not in raw_expected:
                _audit_host_tree_file(root, root_key_path, fp, rel, final_host_files, seen_raw_fkeys, "final_audit_stray_raw", "final_audit_host_raw_mismatch", restore_errors)

        if persist_expected is not None:
            cur_pf, cur_pd = _iter_persistence_paths(root)
            seen_persist_fkeys: set[str] = set()
            for fp in cur_pf:
                rel = fp.relative_to(root).as_posix()
                if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
                    restore_errors.append(f"final_audit_verbatim_hazard:{rel}")
                elif is_reparse_or_link(_nt_verbatim_path(fp)):
                    restore_errors.append(f"final_audit_persist_reparse:{rel}")
                elif rel not in persist_expected and not _is_benign_new_idea_workspace(rel, fp, persist_dirs_pre):
                    _audit_host_tree_file(root, root_key_path, fp, rel, final_host_files, seen_persist_fkeys, "final_audit_stray_persist", "final_audit_host_persist_mismatch", restore_errors)
            if persist_dirs_pre is not None:
                persist_anc = _ancestor_rels(persist_expected.keys())
                for d_rel in sorted(cur_pd):
                    dp_chk = root / d_rel
                    if dp_chk.is_dir() and not is_reparse_or_link(dp_chk) and (dp_chk.lstat().st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                        restore_errors.append(f"final_audit_dir_mode:{d_rel}")
                    if d_rel not in persist_dirs_pre and d_rel not in persist_anc:
                        restore_errors.append(f"final_audit_stray_persist_dir:{d_rel}")

        cur_ctrl, cur_cas = _iter_control_plane_entries(root, include_dirs=True)
        seen_ctrl_fkeys: set[str] = set()
        for fp in cur_ctrl:
            rel = fp.relative_to(root).as_posix()
            if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
                restore_errors.append(f"final_audit_verbatim_hazard:{rel}")
                continue
            if is_reparse_or_link(_nt_verbatim_path(fp)):
                restore_errors.append(f"final_audit_ctrl_reparse:{rel}")
                continue
            base_db = _base_db_for_journal_rel(rel) if not fp.is_dir() else None
            if base_db is not None:
                if active_host_writers_for(root / base_db) == 0:
                    restore_errors.append(f"final_audit_stray_journal:{rel}")
                continue
            if fp.is_dir():
                if (fp.lstat().st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                    restore_errors.append(f"final_audit_dir_mode:{rel}")
                elif rel not in valid_ctrl_dirs:
                    restore_errors.append(f"final_audit_stray_ctrl_dir:{rel}")
                continue
            if os.name == "nt":
                if _exact_on_disk_rel(root, fp) != rel:
                    restore_errors.append(f"final_audit_ctrl_case:{rel}")
                    continue
                if rel.casefold() in _GUARDED_DB_BY_CF and rel not in GUARDED_SQLITE_SPECS:
                    restore_errors.append(f"final_audit_sqlite_case:{rel}")
                    continue
            if rel not in GUARDED_SQLITE_SPECS and rel not in ctrl_expected and not is_host_active_temp_file(fp):
                _audit_host_tree_file(root, root_key_path, fp, rel, final_host_files, seen_ctrl_fkeys, "final_audit_stray_ctrl", "final_audit_host_ctrl_mismatch", restore_errors)

        for fp in cur_cas:
            rel = fp.relative_to(root).as_posix()
            if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
                restore_errors.append(f"final_audit_verbatim_hazard:{rel}")
            elif is_reparse_or_link(_nt_verbatim_path(fp)):
                restore_errors.append(f"final_audit_cas_reparse:{rel}")
            elif fp.is_dir():
                if (fp.lstat().st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                    restore_errors.append(f"final_audit_dir_mode:{rel}")
                elif rel not in valid_cas_dirs:
                    restore_errors.append(f"final_audit_stray_cas_dir:{rel}")
            elif rel not in cas_expected and not is_host_active_temp_file(fp):
                _audit_host_tree_file(root, root_key_path, fp, rel, final_host_files, None, "final_audit_stray_cas", "final_audit_host_cas_mismatch", restore_errors)

        for fkey_h, (exp_h_sha, _) in final_host_files.items():
            try:
                rel_h = Path(fkey_h).relative_to(root_key_path).as_posix()
            except ValueError:
                continue
            dest_h = root / rel_h
            mid_rep_h = _first_reparse_between(root, dest_h)
            if exp_h_sha is None:
                if mid_rep_h is not None or os.path.lexists(_nt_verbatim_path(dest_h)):
                    restore_errors.append(f"final_audit_host_deleted_still_present:{rel_h}")
            else:
                op_dest_h = _nt_verbatim_path(dest_h)
                if mid_rep_h is not None or not os.path.lexists(op_dest_h) or is_reparse_or_link(op_dest_h) or not op_dest_h.is_file() or (os.name == "nt" and _exact_on_disk_rel(root, dest_h) != rel_h):
                    restore_errors.append(f"final_audit_host_missing:{rel_h}")
                elif not _matches_host_mode(op_dest_h, final_host_files.modes.get(fkey_h)) or op_dest_h.lstat().st_nlink > 1 or _sha256_file(dest_h) != exp_h_sha:
                    restore_errors.append(f"final_audit_host_sha_mismatch:{rel_h}")
    except Exception as exc:
        restore_errors.append(f"final_audit_reenum_error: {exc}")


def _rm_viol(
    root: Path, fp: Path, rel: str, viols: list[str], restore_errors: list[str], *, dedup: bool = False
) -> None:
    if not dedup or rel not in viols:
        viols.append(rel)
    try:
        _remove_path_no_follow(fp, root=root)
    except Exception as exc:
        restore_errors.append(f"{rel}: {exc}")


def _restore_missing_dirs(root: Path, dirs_pre: set[str], viols: list[str], restore_errors: list[str]) -> None:
    for d_rel in sorted(dirs_pre, key=lambda r: r.count("/")):
        dp = root / d_rel
        if not os.path.lexists(dp) or is_reparse_or_link(dp) or not dp.is_dir():
            if d_rel not in viols:
                viols.append(d_rel)
            try:
                if os.path.lexists(dp):
                    _remove_path_no_follow(dp, root=root)
                _ensure_safe_ancestors(root, dp / "_keep")
                dp.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                restore_errors.append(f"{d_rel}: {exc}")


def _sanitize_anchor_dir(
    root: Path, d: Path, rel: str, viols: list[str], restore_errors: list[str], *, require_dir: bool = True, recreate: bool = False
) -> None:
    if not os.path.lexists(d):
        return
    if is_reparse_or_link(d) or (require_dir and not d.is_dir()):
        viols.append(rel)
        try:
            _remove_path_no_follow(d, root=root)
            if recreate:
                d.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            restore_errors.append(f"{rel}: {exc}")
    elif d.is_dir():
        st_d = d.lstat()
        if (st_d.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
            viols.append(rel)
            os.chmod(d, (st_d.st_mode & 0o777) | stat.S_IRWXU)


