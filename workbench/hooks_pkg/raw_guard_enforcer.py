"""Fault-tolerant post-execution raw/control-plane rollback (`enforce_raw_guard_post_check`)."""
from __future__ import annotations

from contextlib import closing
import json
import logging
import os
from pathlib import Path
import sqlite3
import stat
from typing import NamedTuple
import uuid

from workbench.event_log import (
    _ctrl_key,
    active_host_writers_for,
    close_guard_mutation_cursor,
    get_host_control_lock,
    host_control_write_scope,
    is_host_active_temp_file,
    is_reparse_or_link,
)


class _GuardArea(NamedTuple):
    root: Path
    seq_start: int
    expected: dict[str, dict]
    dirs: set[str]
    violations: list[str]
    errors: list[str]


class _GuardStage(NamedTuple):
    """Keep later recovery stages independent, while every error blocks settlement."""
    area: _GuardArea
    name: str

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if isinstance(exc, Exception):
            self.area.errors.append(f"{self.name}: {exc}")
            return True
        return False


def _guard_path_order(root, paths, exclude=()):
    """Files before real directories, deepest entries first in each group."""
    items = ((path.relative_to(root).as_posix(), path) for path in paths)
    return sorted(
        ((rel, path) for rel, path in items if rel not in exclude),
        key=lambda kv: (kv[1].is_dir() and not is_reparse_or_link(_nt_verbatim_path(kv[1])), -kv[0].count("/"), kv[0]),
    )


def _guard_nt_hazard(rel):
    return os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg)


def _guard_has_host_child(path, states):
    prefix = _ctrl_key(path) + os.sep
    return any(key.startswith(prefix) and state[0] is not None for key, state in states.items())


def _guard_host_file(area, rel, path, states, key):
    digest, data = states.get(key, (None, None))
    _verify_or_restore_host_state(
        area.root, rel, path, digest, data, area.violations, area.errors, mode=states.modes.get(key)
    )


def _guard_extra_file(area, rel, path, states, canonical):
    if os.name == "nt" and rel.casefold() in canonical:
        _reconcile_nt_case_file(area.root, path, rel, canonical[rel.casefold()], area.violations, area.errors)
        return
    key = _ctrl_key(path)
    if key in states:
        _guard_host_file(area, rel, path, states, key)
    else:
        _rm_viol(area.root, path, rel, area.violations, area.errors)


def _guard_restore_records(area, states, *, raw=False):
    """Raw files retain identity checks. Object files require a single link."""
    for rel, rec in area.expected.items():
        try:
            target = area.root / rel
            key = (rec.get("file_key") or _ctrl_key(target)) if raw else rec["file_key"]
            if key in states:
                _guard_host_file(area, rel, target, states, key)
            else:
                _verify_or_restore_snapshot_entry(
                    area.root, rel, target, rec if raw else {**rec, "nlink": 1},
                    area.violations, area.errors, check_ino=raw,
                )
        except Exception as exc:
            area.errors.append(f"{rel}: {exc}")


def _guard_raw_extras(area, states, valid_dirs):
    root, _, expected, _, violations, errors = area
    canonical = {rel.casefold(): rel for rel in expected}
    paths = _iter_raw_paths(root, include_dirs=True, repair_dir_perms_into=violations)
    for rel, fp in _guard_path_order(root, paths):
        if not _lexists_lit(fp) or rel in expected:
            continue
        if _guard_nt_hazard(rel) or is_reparse_or_link(_nt_verbatim_path(fp)):
            _rm_viol(root, fp, rel, violations, errors)
        elif fp.is_dir():
            if rel not in valid_dirs and not _guard_has_host_child(fp, states):
                _rm_viol(root, fp, rel, violations, errors)
        else:
            _guard_extra_file(area, rel, fp, states, canonical)


def _guard_raw(area, snapshot):
    root, seq_start, raw_expected, raw_dirs_pre, raw_violations, restore_errors = area
    had_data_dir = bool(snapshot.get("had_data_dir", False))
    had_raw_dir = bool(snapshot.get("had_raw_dir", bool(raw_expected)))
    had_data_raw_dir = bool(snapshot.get("had_data_raw_dir", any(k.startswith("data/raw/") for k in raw_expected)))
    if _is_real_dir(root):
        st_rt = root.lstat()
        if (st_rt.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
            raw_violations.append(".")
            os.chmod(root, (st_rt.st_mode & 0o777) | stat.S_IRWXU)
    need_data_dir = had_data_dir or any(k.startswith("data/") for k in raw_expected) or any(k.startswith("data/") for k in raw_dirs_pre)
    _sanitize_anchor_dir(root, root / "data", "data", raw_violations, restore_errors, require_dir=need_data_dir)
    for rbase in (root / "raw", root / "data" / "raw"):
        _sanitize_anchor_dir(root, rbase, rbase.relative_to(root).as_posix(), raw_violations, restore_errors)
    raw_host_states, _, _ = _parse_mutations_snapshot(seq_start)
    valid_raw_dirs = raw_dirs_pre | _ancestor_rels(list(raw_expected.keys()) + list(raw_dirs_pre)) | ({"data"} if need_data_dir else set())
    for ra_rel in sorted(valid_raw_dirs, key=lambda r: r.count("/")):
        _reconcile_nt_case_dir(root, root / ra_rel, ra_rel, raw_violations, restore_errors)
    with _GuardStage(area, "raw_scan"):
        _guard_raw_extras(area, raw_host_states, valid_raw_dirs)
    _restore_missing_dirs(root, raw_dirs_pre, raw_violations, restore_errors)
    _guard_restore_records(area, raw_host_states, raw=True)
    for existed, rel in ((had_raw_dir, "raw"), (had_data_raw_dir, "data/raw")):
        path = root / rel
        if not existed and os.path.lexists(path) and not _guard_has_host_child(path, raw_host_states):
            _rm_viol(root, path, rel, raw_violations, restore_errors, dedup=True)


def _guard_persistence_dirs(area, snapshot):
    root, _, expected, persist_dirs_pre, persist_violations, restore_errors = area
    persist_ancestors = _ancestor_rels([*expected, *persist_dirs_pre])
    if snapshot.get("had_dot_github_dir"):
        persist_ancestors.add(".github")
    if snapshot.get("had_dot_git_dir"):
        persist_ancestors.add(".git")
    for pre_d_rel in sorted(persist_dirs_pre | persist_ancestors, key=lambda r: r.count("/")):
        pre_dp = root / pre_d_rel
        if os.path.lexists(pre_dp) and (is_reparse_or_link(pre_dp) or not pre_dp.is_dir()):
            _rm_viol(root, pre_dp, pre_d_rel, persist_violations, restore_errors)
            if pre_d_rel in persist_dirs_pre:
                try:
                    pre_dp.mkdir(parents=True, exist_ok=True)
                except Exception as exc:
                    restore_errors.append(f"{pre_d_rel}: {exc}")
        else:
            _reconcile_nt_case_dir(root, pre_dp, pre_d_rel, persist_violations, restore_errors)
        if not os.path.lexists(pre_dp) and pre_d_rel in persist_dirs_pre:
            persist_violations.append(pre_d_rel)
            try:
                _ensure_safe_ancestors(root, pre_dp / "_keep")
                pre_dp.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                restore_errors.append(f"{pre_d_rel}: {exc}")
    return persist_ancestors


def _guard_report_dir(violations, rel):
    if rel not in violations and not any(v.startswith(rel + "/") for v in violations):
        violations.append(rel)


def _guard_persistence_extras(area, states, canonical, dirs, dir_keys):
    root, _, persist_expected, persist_dirs_pre, persist_violations, restore_errors = area
    cur_p_files, cur_p_dirs = _iter_persistence_paths(root, repair_dir_perms_into=persist_violations)
    for fp in cur_p_files:
        if is_reparse_or_link(_nt_verbatim_path(fp)):
            _rm_viol(root, fp, fp.relative_to(root).as_posix(), persist_violations, restore_errors)
    for fp in cur_p_files:
        if not _lexists_lit(fp) or is_reparse_or_link(_nt_verbatim_path(fp)):
            continue
        rel = fp.relative_to(root).as_posix()
        if _guard_nt_hazard(rel):
            _rm_viol(root, fp, rel, persist_violations, restore_errors)
            continue
        if rel in persist_expected or _is_benign_new_idea_workspace(rel, fp, persist_dirs_pre):
            continue
        _guard_extra_file(area, rel, fp, states, canonical)
    for rel in sorted(cur_p_dirs, key=lambda r: (-r.count("/"), r)):
        if rel in dirs or (os.name != "nt" and _dir_rel_key(rel) in dir_keys):
            continue
        path = root / rel
        if _lexists_lit(path):
            _guard_report_dir(persist_violations, rel)
            with _GuardStage(area, rel):
                _remove_path_no_follow(path, root=root)


def _guard_idea_unchanged(root, rel, path, rec):
    fingerprint = rec.get("idea_exec_fp")
    if fingerprint is None or _first_reparse_between(root, path) is not None:
        return False
    if not os.path.lexists(path) or is_reparse_or_link(path) or not path.is_file():
        return False
    info = path.lstat()
    return (
        ("mode" not in rec or stat.S_IMODE(info.st_mode) == rec["mode"])
        and bool(info.st_mode & stat.S_IRUSR)
        and info.st_nlink <= int(rec.get("nlink", 1))
        and (os.name != "nt" or _exact_on_disk_rel(root, path) == rel)
        and _idea_workspace_exec_fingerprint(path.read_bytes()) == fingerprint
    )


def _guard_persistence_records(area, states):
    root, _, expected, _, violations, errors = area
    for rel, rec in expected.items():
        with _GuardStage(area, rel):
            path = root / rel
            key = rec.get("file_key") or _ctrl_key(path)
            if key in states:
                _guard_host_file(area, rel, path, states, key)
                continue
            if (
                "ino" in rec and _first_reparse_between(root, path) is None
                and _is_real_dir(path) is False and os.path.lexists(path)
                and not is_reparse_or_link(path) and path.is_file()
                and path.lstat().st_nlink > int(rec.get("nlink", 1))
            ):
                _sever_external_hardlinks_to_inode(root, tuple(rec["ino"]), keep_path=path)
            if not _guard_idea_unchanged(root, rel, path, rec):
                _verify_or_restore_snapshot_entry(root, rel, path, rec, violations, errors, check_ino=False)


def _guard_persistence(area, snapshot):
    root, seq_start, expected, dirs_pre, persist_violations, restore_errors = area
    dirs = dirs_pre | _guard_persistence_dirs(area, snapshot)
    states, _, _ = _parse_mutations_snapshot(seq_start)
    canonical = {rel.casefold(): rel for rel in expected}
    dir_keys = {_dir_rel_key(rel) for rel in dirs}
    pre_scan_failed = True
    with _GuardStage(area, "persist_pre_scan"):
        _guard_persistence_extras(area, states, canonical, dirs, dir_keys)
        pre_scan_failed = False
    before = len(persist_violations), len(restore_errors)
    _guard_persistence_records(area, states)
    if pre_scan_failed or before != (len(persist_violations), len(restore_errors)):
        _guard_persistence_extras(area, states, canonical, dirs, dir_keys)

    dot_gh = root / ".github"
    if _is_real_dir(dot_gh):
        _repair_dir_rwx(dot_gh, root, persist_violations)
    if not snapshot.get("had_dot_github", True) and os.path.lexists(dot_gh):
        if is_reparse_or_link(dot_gh) or not dot_gh.is_dir():
            _rm_viol(root, dot_gh, ".github", persist_violations, restore_errors, dedup=True)
        else:
            try:
                if not any(dot_gh.iterdir()):
                    _guard_report_dir(persist_violations, ".github")
                    dot_gh.rmdir()
            except OSError:
                pass
    dot_git = root / ".git"
    if not snapshot.get("had_dot_git", True) and os.path.lexists(dot_git):
        _guard_report_dir(persist_violations, ".git")
        with _GuardStage(area, ".git"):
            _remove_path_no_follow(dot_git, root=root)


def _guard_ctrl_case(area, sqlite_expected, fp_c, rel_c, canon_r):
    root, _, ctrl_expected, _, ctrl_violations, restore_errors = area
    canon_p = root / canon_r
    try:
        if os.path.lexists(canon_p) and not is_reparse_or_link(canon_p):
            if (fp_c.lstat().st_dev, fp_c.lstat().st_ino) == (canon_p.lstat().st_dev, canon_p.lstat().st_ino):
                ctrl_violations.append(canon_r)
                tmp_cr = canon_p.with_name(f".sciauto-ccase-{uuid.uuid4().hex[:8]}")
                os.replace(fp_c, tmp_cr)
                os.replace(tmp_cr, canon_p)
            else:
                ctrl_violations.append(rel_c)
                _remove_path_no_follow(fp_c, root=root)
        elif not os.path.lexists(canon_p):
            pre_ino = tuple((sqlite_expected.get(canon_r) or ctrl_expected.get(canon_r) or {}).get("ino") or ())
            if pre_ino and (fp_c.lstat().st_dev, fp_c.lstat().st_ino) == pre_ino:
                ctrl_violations.append(canon_r)
                os.replace(fp_c, canon_p)
            else:
                ctrl_violations.append(rel_c)
                _remove_path_no_follow(fp_c, root=root)
    except OSError as exc:
        restore_errors.append(f"{rel_c}: {exc}")


def _guard_ctrl_names(area, sqlite_expected, ctrl_dir, obj_dir, need_objects):
    root, _, ctrl_expected, ctrl_dirs_pre, ctrl_violations, restore_errors = area
    _reconcile_nt_case_dir(root, ctrl_dir, ".sciauto", ctrl_violations, restore_errors)
    if need_objects:
        _reconcile_nt_case_dir(root, obj_dir, ".sciauto/objects", ctrl_violations, restore_errors)
    for cd_rel in sorted(ctrl_dirs_pre | _ancestor_rels(list(ctrl_expected.keys()) + list(ctrl_dirs_pre) + list(GUARDED_SQLITE_SPECS.keys())), key=lambda r: r.count("/")):
        _reconcile_nt_case_dir(root, root / cd_rel, cd_rel, ctrl_violations, restore_errors)
    canon_ctrl_rels = set(GUARDED_SQLITE_SPECS.keys()) | set(ctrl_expected.keys()) | {db_r + sfx for db_r in GUARDED_SQLITE_SPECS for sfx in SQLITE_JOURNAL_SUFFIXES}
    canon_by_cf = {r.casefold(): r for r in canon_ctrl_rels}
    for fp_c in list(_walk_no_reparse(ctrl_dir, workspace_root=root, include_dirs=True, repair_dir_perms_into=ctrl_violations)):
        if fp_c == obj_dir or obj_dir in fp_c.parents:
            continue
        rel_c = fp_c.relative_to(root).as_posix()
        if any(_has_nt_verbatim_hazard_seg(seg) for seg in rel_c.split("/") if seg):
            _rm_viol(root, fp_c, rel_c, ctrl_violations, restore_errors)
            continue
        if is_reparse_or_link(_nt_verbatim_path(fp_c)) or fp_c.is_dir():
            continue
        canon_r = canon_by_cf.get(rel_c.casefold())
        if canon_r and rel_c != canon_r:
            _guard_ctrl_case(area, sqlite_expected, fp_c, rel_c, canon_r)


def _guard_control_inventory(area, cas, sqlite_expected, had_obj_dir):
    root, _, _, _, ctrl_violations, restore_errors = area
    filtered_ctrl = []
    ctrl_dir = root / ".sciauto"
    obj_dir = ctrl_dir / "objects"
    _sanitize_anchor_dir(root, ctrl_dir, ".sciauto", ctrl_violations, restore_errors, recreate=True)
    _sanitize_anchor_dir(root, obj_dir, ".sciauto/objects", ctrl_violations, restore_errors, recreate=bool(cas.expected))
    if os.name == "nt" and _is_real_dir(ctrl_dir):
        _guard_ctrl_names(area, sqlite_expected, ctrl_dir, obj_dir, had_obj_dir or cas.expected or cas.dirs)
    cur_ctrl_list, cur_cas_list = _iter_control_plane_entries(root, include_dirs=True, repair_dir_perms_into=ctrl_violations)
    for fp in cur_ctrl_list:
        rel = fp.relative_to(root).as_posix()
        if _guard_nt_hazard(rel) or is_reparse_or_link(fp):
            _rm_viol(root, fp, rel, ctrl_violations, restore_errors)
            continue
        base_db_rel = _base_db_for_journal_rel(rel) if not fp.is_dir() else None
        if base_db_rel is not None:
            if base_db_rel in GUARDED_SQLITE_SPECS:
                continue
            with host_control_write_scope(fp):
                if active_host_writers_for(root / base_db_rel) == 0:
                    _rm_viol(root, fp, rel, ctrl_violations, restore_errors)
                else:
                    restore_errors.append(f"{rel}: journal_present_under_lock")
            continue
        filtered_ctrl.append(fp)
    return filtered_ctrl, cur_cas_list


def _guard_control_file(area, rel, fp, key, record=None):
    """Refresh host mutations under each file's lock before applying a snapshot."""
    try:
        with get_host_control_lock(fp):
            states, _, _ = _parse_mutations_snapshot(area.seq_start)
            if record is None or key in states:
                _guard_host_file(area, rel, fp, states, key)
            else:
                _verify_or_restore_snapshot_entry(
                    area.root, rel, fp, {**record, "nlink": 1}, area.violations, area.errors, check_ino=False
                )
    except Exception as exc:
        if rel not in area.violations:
            area.violations.append(rel)
        area.errors.append(f"{rel}: {exc}")


def _guard_extra_directory(area, rel, fp, valid_dirs, states):
    if _guard_nt_hazard(rel):
        _rm_viol(area.root, fp, rel, area.violations, area.errors)
        return True
    is_dir = fp.is_dir() and not is_reparse_or_link(_nt_verbatim_path(fp))
    if rel in valid_dirs:
        if not is_dir:
            _rm_viol(area.root, fp, rel, area.violations, area.errors)
        return True
    if is_dir and states.get(_ctrl_key(fp), (None, None))[0] is None:
        _rm_viol(area.root, fp, rel, area.violations, area.errors)
        return True
    return False


def _guard_control_extras(area, paths, valid_dirs, states, *, objects=False):
    root, _, expected, _, violations, errors = area
    canonical = {r.casefold(): r for r in expected} if objects else {}
    handled = set()
    for rel, fp in _guard_path_order(root, paths, () if objects else GUARDED_SQLITE_SPECS):
        if not _lexists_lit(fp) or rel in expected or (objects and is_host_active_temp_file(fp)):
            continue
        if _guard_extra_directory(area, rel, fp, valid_dirs, states):
            continue
        key = _ctrl_key(fp)
        if os.name == "nt" and not fp.is_dir():
            if rel.casefold() in canonical:
                _reconcile_nt_case_file(root, fp, rel, canonical[rel.casefold()], violations, errors)
                continue
            canon_rel = Path(key).relative_to(Path(_ctrl_key(root))).as_posix()
            if rel != canon_rel:
                fixed = _reconcile_nt_case_file(root, fp, rel, canon_rel, violations, errors)
                if fixed is None:
                    continue
                fp, rel = fixed
        handled.add(key)
        _guard_control_file(area, rel, fp, key)
    _restore_missing_dirs(root, area.dirs, violations, errors)
    return handled


def _guard_control_files(area, filtered_ctrl):
    root, seq_start, ctrl_expected, ctrl_dirs_pre, ctrl_violations, restore_errors = area
    s3_host_files, _, _ = _parse_mutations_snapshot(seq_start)
    ctrl_prefix, cas_prefix = _ctrl_key(root / ".sciauto") + os.sep, _ctrl_key(root / ".sciauto" / "objects") + os.sep
    live_ctrl_rels = [Path(fk).relative_to(Path(_ctrl_key(root))).as_posix() for fk, (sh, _) in s3_host_files.items() if sh is not None and fk.startswith(ctrl_prefix) and not fk.startswith(cas_prefix)]
    valid_ctrl_dirs = ctrl_dirs_pre | _ancestor_rels(list(ctrl_expected.keys()) + list(GUARDED_SQLITE_SPECS.keys()) + live_ctrl_rels)
    handled_fkeys = _guard_control_extras(area, filtered_ctrl, valid_ctrl_dirs, s3_host_files)
    for rel, rec in ctrl_expected.items():
        key = rec["file_key"]
        handled_fkeys.add(key)
        _guard_control_file(area, rel, root / rel, key, rec)

    latest_files_after_s3, _, _ = _parse_mutations_snapshot(seq_start)
    guarded_db_keys = {_ctrl_key(root / r) for r in GUARDED_SQLITE_SPECS}
    for fkey, (exp_sha, _) in latest_files_after_s3.items():
        if fkey in handled_fkeys or exp_sha is None or not fkey.startswith(ctrl_prefix) or fkey.startswith(cas_prefix) or fkey in guarded_db_keys:
            continue
        try:
            rel_missing = Path(fkey).relative_to(Path(_ctrl_key(root))).as_posix()
            dest_missing = root / rel_missing
            with get_host_control_lock(dest_missing):
                cur_f_states, _, _ = _parse_mutations_snapshot(seq_start)
                cur_pair = cur_f_states.get(fkey)
                if cur_pair and cur_pair[0] is not None:
                    _guard_host_file(area, rel_missing, dest_missing, cur_f_states, fkey)
        except Exception as exc:
            restore_errors.append(f"s3_missing_ctrl({fkey}): {exc}")


def _guard_object_files(area, cur_cas_list, had_obj_dir):
    root, seq_start, cas_expected, cas_dirs_pre, ctrl_violations, restore_errors = area
    cas_prefix = _ctrl_key(root / ".sciauto" / "objects") + os.sep
    s5_host_files, _, _ = _parse_mutations_snapshot(seq_start)
    live_cas_rels = [Path(fk).relative_to(Path(_ctrl_key(root))).as_posix() for fk, (sh, _) in s5_host_files.items() if sh is not None and fk.startswith(cas_prefix)]
    valid_cas_dirs = cas_dirs_pre | _ancestor_rels(list(cas_expected.keys()) + list(cas_dirs_pre) + live_cas_rels) | ({".sciauto/objects"} if had_obj_dir else set())
    if os.name == "nt":
        for ca_rel in sorted(valid_cas_dirs, key=lambda r: r.count("/")):
            _reconcile_nt_case_dir(root, root / ca_rel, ca_rel, ctrl_violations, restore_errors)
        cur_cas_list = []
        with _GuardStage(area, "stage5_cas"):
            _, cur_cas_list = _iter_control_plane_entries(root, include_dirs=True, repair_dir_perms_into=ctrl_violations)
    handled_cas_keys = _guard_control_extras(area, cur_cas_list, valid_cas_dirs, s5_host_files, objects=True)
    cas_host_states_pre, _, _ = _parse_mutations_snapshot(seq_start)
    handled_cas_keys.update(rec.get("file_key") for rec in cas_expected.values())
    _guard_restore_records(area, cas_host_states_pre)

    final_cas_states, _, _ = _parse_mutations_snapshot(seq_start)
    for fkey, (exp_sha, _) in final_cas_states.items():
        if fkey in handled_cas_keys or exp_sha is None or not fkey.startswith(cas_prefix):
            continue
        try:
            rel_cas = Path(fkey).relative_to(Path(_ctrl_key(root))).as_posix()
            _guard_host_file(area, rel_cas, root / rel_cas, final_cas_states, fkey)
        except Exception as exc:
            restore_errors.append(f"s5_missing_cas({fkey}): {exc}")
    obj_d_s5 = root / ".sciauto" / "objects"
    if not had_obj_dir and not cas_expected and not cas_dirs_pre and os.path.lexists(obj_d_s5):
        if not any(fk.startswith(cas_prefix) and sh is not None for fk, (sh, _) in final_cas_states.items()):
            _rm_viol(root, obj_d_s5, ".sciauto/objects", ctrl_violations, restore_errors, dedup=True)


def _guard_remove_new_db(area, rel, db_file, has_sidecars):
    root, ctrl_violations = area.root, area.violations
    if os.path.lexists(db_file) or has_sidecars:
        ctrl_violations.append(rel)
        if os.path.lexists(db_file) and db_file.is_file() and not is_reparse_or_link(db_file):
            try:
                with closing(_open_exclusive_sqlite(db_file, timeout=2.5)) as ex_rm:
                    ex_rm.execute("ROLLBACK")
            except sqlite3.DatabaseError as db_exc:
                if isinstance(db_exc, sqlite3.OperationalError):
                    raise PermissionError(f"并发连接占用未知控制库 `{rel}`: {db_exc}") from db_exc
        _sweep_sqlite_sidecars(db_file, root=root)
        if os.path.lexists(db_file):
            _remove_path_no_follow(db_file, root=root)


def _guard_db_status(root, db_file, pre_rec, is_proj_db):
    _ensure_ancestor_rwx(db_file, root)
    file_missing_or_reparse = (
        _first_reparse_between(root, db_file) is not None
        or (not db_file.is_file())
        or is_reparse_or_link(db_file)
    )
    nlink_bad = False
    external_hardlink_persists = False
    ino_bad = False
    mode_ro = False
    cur_sha = ""
    if not file_missing_or_reparse:
        lst = db_file.lstat()
        req_rw = stat.S_IWRITE | stat.S_IREAD
        if (lst.st_mode & req_rw) != req_rw:
            mode_ro = True
            os.chmod(db_file, (lst.st_mode & 0o777) | req_rw)
        if lst.st_nlink > 1:
            nlink_bad = True
            _sever_external_hardlinks_to_inode(root, (lst.st_dev, lst.st_ino))
            if db_file.lstat().st_nlink > 1:
                external_hardlink_persists = True
        if is_proj_db and pre_rec and (lst.st_dev, lst.st_ino) != tuple(pre_rec["ino"]):
            ino_bad = True
        cur_sha = _sha256_file(db_file)
    changed = file_missing_or_reparse or nlink_bad or ino_bad or mode_ro
    keep_inode = is_proj_db and not (file_missing_or_reparse or ino_bad or external_hardlink_persists)
    return changed, keep_inode, cur_sha


def _guard_db_differs(db_file, specs, expected_master, exp_tables):
    """A busy connection must never be classified as a content mismatch."""
    try:
        with closing(_open_exclusive_sqlite(db_file, timeout=2.5)) as ex_chk:
            try:
                jm_r = ex_chk.execute("PRAGMA journal_mode").fetchone()
                jmode = str(jm_r[0] if jm_r else "").lower()
                ic_rows = ex_chk.execute("PRAGMA integrity_check").fetchall()
                integ = "ok" if (len(ic_rows) == 1 and str(ic_rows[0][0]).lower() == "ok") else "corrupt"
                trig_v = ex_chk.execute(
                    "SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')"
                ).fetchall()
                cur_master = _sqlite_master_catalog(ex_chk)
                cur_tbl_set = {t_name for t_type, t_name, _, _ in cur_master if t_type == "table"}
                act_tbls: dict[str, dict[str, tuple]] = {}
                for tbl, pk_cols, cols in specs:
                    if tbl not in cur_tbl_set:
                        act_tbls[tbl] = {}
                        continue
                    col_sql = ", ".join(cols)
                    rows = ex_chk.execute(f"SELECT {col_sql} FROM {tbl} NOT INDEXED").fetchall()
                    act_tbls[tbl] = {_pk_str(pk_cols, tuple(r)): tuple(r) for r in rows}
            finally:
                ex_chk.execute("ROLLBACK")
        return (
            bool(trig_v)
            or integ != "ok"
            or jmode == "wal"
            or cur_master != expected_master
            or act_tbls != exp_tables
        )
    except sqlite3.OperationalError as exc:
        code = int(getattr(exc, "sqlite_errorcode", 0) or 0)
        message = str(exc).lower()
        if (code & 0xFF) in (5, 6) or "locked" in message or "busy" in message:
            raise PermissionError(str(exc)) from exc
        return True
    except sqlite3.DatabaseError:
        return True


def _guard_db_restore(area, rel, pre_rec):
    root, seq_start, _, _, ctrl_violations, restore_errors = area
    specs = GUARDED_SQLITE_SPECS[rel]
    db_file = root / rel
    db_key = _ctrl_key(db_file)
    pre_ddls: dict[str, str] = dict(pre_rec.get("table_ddls") or {}) if pre_rec else {}
    is_proj_db = rel == ".sciauto/project.sqlite3"
    # This entire read, reconciliation and verification runs inside the host write scope.
    _, cur_inits, cur_db_ops_map = _parse_mutations_snapshot(seq_start)
    db_ops = cur_db_ops_map.get(db_key, [])
    has_sidecars = bool(_iter_existing_sqlite_sidecars(db_file))
    if pre_rec is None and db_key not in cur_inits and not db_ops:
        _guard_remove_new_db(area, rel, db_file, has_sidecars)
        return

    changed, keep_inode, cur_sha = _guard_db_status(root, db_file, pre_rec, is_proj_db)
    host_initialized = db_key in cur_inits
    if pre_rec is not None and not (has_sidecars or changed or db_ops or host_initialized):
        if cur_sha == str(pre_rec.get("disk_sha256") or pre_rec["sha256"]):
            return

    exp_tables = _derive_expected_sqlite_tables(rel, pre_rec, specs, db_ops)
    clean_mem = _build_reconciled_mem_sqlite(
        rel, pre_rec, specs, db_ops, exp_tables, has_any_expected_rows=host_initialized,
    )
    with closing(clean_mem):
        expected_master = _sqlite_master_catalog(clean_mem)
        if not changed:
            try:
                changed = (not db_ops and pre_rec is not None) or _guard_db_differs(
                    db_file, specs, expected_master, exp_tables
                )
            except PermissionError as lock_exc:
                restore_errors.append(f"{rel}: exclusive_lock_busy({lock_exc})")
                return
        if changed:
            ctrl_violations.append(rel)
        _restore_sqlite_exclusively_via_backup(
            root, db_file, clean_mem, keep_inode=keep_inode, specs=specs, expected_tables=exp_tables,
        )
    post_lst = db_file.lstat()
    if post_lst.st_nlink != 1:
        restore_errors.append(f"{rel}: external_hardlink_persists(nlink={post_lst.st_nlink})")
    if keep_inode and pre_rec and (post_lst.st_dev, post_lst.st_ino) != tuple(pre_rec["ino"]):
        restore_errors.append(f"{rel}: project_db_inode_changed")
    post_trig, post_ddls, post_tables, post_jm, post_ic = _read_sqlite_schema_and_rows(db_file, specs)
    post_master = _read_sqlite_master_catalog(db_file)
    if (
        post_trig
        or post_ic != "ok"
        or post_jm == "wal"
        or post_master != expected_master
        or any(post_ddls.get(t) != d for t, d in pre_ddls.items())
        or post_tables != exp_tables
    ):
        restore_errors.append(f"{rel}: post_repair_sqlite_verification_failed")


def _guard_sqlite_files(area, sqlite_expected):
    for rel in sorted(GUARDED_SQLITE_SPECS):
        try:
            with host_control_write_scope(area.root / rel):
                _guard_db_restore(area, rel, sqlite_expected.get(rel))
        except PermissionError as exc:
            area.errors.append(f"{rel}: {exc}")
        except Exception as exc:
            if rel not in area.violations:
                area.violations.append(rel)
            area.errors.append(f"{rel}: {exc}")


def _settle_guard(marker, backup_dir_str):
    from workbench.provenance import _atomic_fsync_write
    settled = json.loads(marker.read_text(encoding="utf8"))
    info = Path(backup_dir_str).lstat()
    settled.update(state="settled", backupIdentity=[info.st_dev, info.st_ino])
    _atomic_fsync_write(marker, json.dumps(settled, ensure_ascii=False).encode())
    if os.name == "posix":
        parent_fd = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    return settled


def _guard_interception(raw_violations, persist_violations, ctrl_violations):
    all_bad = list(dict.fromkeys(raw_violations + persist_violations + ctrl_violations))
    if not all_bad:
        return None
    affected = ", ".join(all_bad[:6])
    if raw_violations:
        guard_tag = "raw_data_immutable"
    elif persist_violations:
        guard_tag = "host_exec_persistence_immutable"
    else:
        guard_tag = "control_plane_immutable"
    return (
        f"确定性科研钩子回滚拦截（{guard_tag}）：检测到脚本或子进程篡改受保护区 ({affected})，"
        "已通过工作区外隔离快照与行级控制账本精确恢复原状，拒绝采信本次执行。"
    )


def enforce_raw_guard_post_check(workspace_path: str | Path | None, snapshot: dict | None) -> str | None:
    """Fault-tolerantly verify & restore `raw/`, intermediate ancestors (`data`), `.sciauto/` files, per-DB hot journals, byte-level SQLite backups + host replay, and CAS objects."""
    if workspace_path is None or snapshot is None:
        return None
    root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
    cursor_id = str(snapshot.get("cursor_id") or "")
    seq_start = int(snapshot.get("seq_start") or 0)
    backup_dir_str, inflight_str = str(snapshot.get("backup_dir") or ""), str(snapshot.get("inflight_file") or "")
    raw_expected: dict[str, dict] = snapshot.get("raw_entries") or {}
    raw_dirs_pre: set[str] = set(snapshot.get("raw_dirs") or ())
    persist_expected: dict[str, dict] = snapshot.get("persist_entries") or {}
    persist_dirs_pre: set[str] = set(snapshot.get("persist_dirs") or ())
    had_obj_dir = bool(snapshot.get("had_obj_dir", True))
    ctrl_expected: dict[str, dict] = snapshot.get("ctrl_file_entries") or {}
    ctrl_dirs_pre: set[str] = set(snapshot.get("ctrl_dirs") or ())
    sqlite_expected: dict[str, dict] = snapshot.get("sqlite_snapshots") or {}
    cas_expected: dict[str, dict] = snapshot.get("cas_entries") or {}
    cas_dirs_pre: set[str] = set(snapshot.get("cas_dirs") or ())

    ws_guard_lock = snapshot.get("_guard_lock")
    raw_violations: list[str] = []
    persist_violations: list[str] = []
    ctrl_violations: list[str] = []
    restore_errors: list[str] = []
    clean_completion = False
    raw = _GuardArea(root, seq_start, raw_expected, raw_dirs_pre, raw_violations, restore_errors)
    persist = _GuardArea(root, seq_start, persist_expected, persist_dirs_pre, persist_violations, restore_errors)
    ctrl = _GuardArea(root, seq_start, ctrl_expected, ctrl_dirs_pre, ctrl_violations, restore_errors)
    cas = _GuardArea(root, seq_start, cas_expected, cas_dirs_pre, ctrl_violations, restore_errors)

    try:
        with _GuardStage(raw, "raw_scan"):
            _guard_raw(raw, snapshot)
        with _GuardStage(persist, "persist_scan"):
            _guard_persistence(persist, snapshot)
        filtered_ctrl, cur_cas_list = [], []
        with _GuardStage(ctrl, "ctrl_journal_sweep"):
            filtered_ctrl, cur_cas_list = _guard_control_inventory(ctrl, cas, sqlite_expected, had_obj_dir)
        with _GuardStage(ctrl, "stage3_ctrl_files"):
            _guard_control_files(ctrl, filtered_ctrl)
        with _GuardStage(ctrl, "stage4_sqlite"):
            _guard_sqlite_files(ctrl, sqlite_expected)
        with _GuardStage(cas, "stage5_cas"):
            _guard_object_files(cas, cur_cas_list, had_obj_dir)

        _final_readonly_audit(
            root, seq_start, raw_expected, ctrl_expected, sqlite_expected, cas_expected, restore_errors,
            persist_expected=persist_expected, persist_dirs_pre=persist_dirs_pre,
            raw_dirs_pre=raw_dirs_pre, ctrl_dirs_pre=ctrl_dirs_pre, cas_dirs_pre=cas_dirs_pre,
        )

        if restore_errors:
            lock_msg = f"回滚恢复遇到异常，已保留外部备份 `{backup_dir_str}` 并永久锁定工程: {'; '.join(restore_errors[:3])}"
            try:
                _persist_workspace_emergency_lock(root, lock_msg)
            except Exception as lock_exc:
                lock_msg = f"{lock_msg} (持久化紧急锁附加异常: {lock_exc})"
            return f"确定性科研钩子紧急锁定（raw_data_immutable）：{lock_msg}"

        if inflight_str:
            marker = Path(inflight_str)
            settled = _settle_guard(marker, backup_dir_str)
        clean_completion = True
        return _guard_interception(raw_violations, persist_violations, ctrl_violations)
    except BaseException as exc:
        restore_errors.append(f"fatal_post_check: {exc}")
        try:
            _persist_workspace_emergency_lock(
                root, f"后置完整性复核发生未预期异常，已保留外部备份 `{backup_dir_str}` 并锁定工程: {exc}"
            )
        except Exception as _exc:
            logging.getLogger(__name__).warning("failed to persist emergency lock before re-raising post-check error: %s", _exc)
        raise
    finally:
        if cursor_id:
            _unregister_active_inflight_cursor(cursor_id)
            close_guard_mutation_cursor(cursor_id)
        try:
            if clean_completion and inflight_str:
                try:
                    _cleanup_settled_guard(marker, settled)
                except OSError:
                    pass
        finally:
            if ws_guard_lock is not None:
                ws_guard_lock.release()
