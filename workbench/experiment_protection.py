"""Check declared DAG writes against project-wide experiment evidence.

History is scoped for display, but files are shared across sessions. Only
return the caller's own declarations. This does not sandbox arbitrary code.
"""
from contextlib import closing, contextmanager
from functools import lru_cache
import os
from pathlib import Path
import sqlite3
import stat

from sciauto.contracts import DomainError
from . import experiment_comparison as comparison, goal_plan, project_recovery_records, rule_files


class ProtectionError(DomainError):
    """Recovery must not convert a failed integrity check into a stale checkpoint."""


@contextmanager
def _checked():
    try:
        yield
    except ProtectionError:
        raise
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        raise ProtectionError("experiment_protection_unavailable",
                              "无法核对实验版本或写入路径，已暂停执行。请检查工程记录和输出声明。",
                              http_status=409) from None


def _has_history(db):
    table = db.execute("SELECT type FROM sqlite_master WHERE name='experiment_versions' COLLATE NOCASE").fetchone()
    if not table:
        return False
    if table[0] != "table":
        raise ValueError
    return bool(db.execute("SELECT 1 FROM experiment_versions LIMIT 1").fetchone())


def _history(db):
    # Bound each record in SQLite, even for a damaged DB. Do not truncate the
    # history to the visible page or retain all historical snapshots in memory.
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    for row in cursor.execute("""SELECT
            CASE WHEN length(CAST(id AS BLOB))=64 THEN id END AS id,
            CASE WHEN length(CAST(scope AS BLOB))=64 THEN scope END AS scope,
            CASE WHEN fingerprint IS NULL THEN NULL
                 WHEN length(CAST(fingerprint AS BLOB))=64 THEN fingerprint ELSE -1 END AS fingerprint,
            CASE WHEN length(CAST(checksum AS BLOB))=64 THEN checksum END AS checksum,
            CASE WHEN typeof(body)='text' AND length(CAST(body AS BLOB))<=1048576 THEN body END AS body
            FROM experiment_versions"""):
        if not comparison.is_digest(row["scope"]):
            raise ValueError
        yield project_recovery_records.decode(row, row["scope"])["snapshot"]


def _require_evidence(snapshot, nodes):
    if snapshot["status"] not in ("verified", "changed"):
        raise ValueError
    if not comparison.is_digest(snapshot["workflowRevision"]):
        raise ValueError
    if not any(n["outputs"] for n in nodes) or not any(n["inputs"] for n in nodes):
        raise ValueError


def _files(snapshot):
    nodes = snapshot["nodes"]
    if not isinstance(nodes, list):
        raise ValueError
    if snapshot["status"] in ("incomplete", "failed", "unverified") and not nodes:
        return
    _require_evidence(snapshot, nodes)
    for node in nodes:
        for group in (node["inputs"], node["outputs"]):
            for path, digest in group.items():
                if not comparison.public_path(path) or not comparison.is_digest(digest):
                    raise ValueError
                yield path


def _target(root, raw):
    if raw == "*":
        return "*", None
    path = raw.strip().replace("\\", "/")
    parts = [part for part in path.split("/") if part not in ("", ".")]
    if path.startswith("/") or not parts or not all(map(rule_files.valid_component, parts)):
        raise ValueError
    identities = _identities(root, parts)
    return "/".join(parts), identities[-1] if len(identities) == len(parts) else None


def _redirected(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _identities(root, parts):
    """Match OS aliases by file ID, including directory write scopes."""
    path = root
    result = []
    for part in parts:
        path = path / part
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            break
        if _redirected(info):
            raise ValueError
        result.append((info.st_dev, info.st_ino))
    return result


def _contracts(meta, step):
    for item in (meta, step):
        for field in ("outputs", "writeScope"):
            paths = item.get(field, [])
            if not isinstance(paths, list):
                raise ValueError
            for path in paths:
                yield path, path


def _writes(state, step, *, resolved=False):
    from . import dag_executor as dag

    meta = state["tasks"][step["id"]]
    yield from _contracts(meta, step)
    if step["tool"] in ("sciauto_write_file", "sciauto_edit_file"):
        action = step if resolved else dag._resolved_step(step, state, preview=True)
        path = action["args"]["path"]
        if resolved or not dag._DATAFLOW_REF_RE.search(path):
            # An upstream value can be private file content. Only return the
            # declaration visible in this workflow, never the bound value.
            yield step["args"]["path"], path
    elif step["tool"] in ("sciauto_compile_manuscript", "sciauto_notebook_cell", "sciauto_persistent_notebook_cell"):
        for path in goal_plan.infer_step_write_scope(step, meta):
            yield path, path
    # The scheduler also treats Python and other scripts as "*" writers for
    # serialization. That fallback is not an explicit output declaration.


def _key(path):
    return os.path.normcase(path).replace("\\", "/")


def _matches(identities, names, links, historical):
    key = _key(historical)
    for original, destination in names:
        if goal_plan.scopes_conflict([destination], [key]):
            yield original
    if links:
        for identity in identities(historical):
            yield from links.get(identity, ())


def _destinations(root, declarations):
    names, links = [], {}
    for label, raw in set(declarations):
        path, identity = _target(root, raw)
        names.append((label, _key(path)))
        if identity:
            links.setdefault(identity, []).append(label)
    return names, links


def _scan(db, root, declarations, revision):
    if not _has_history(db):
        return [], False
    names, links = _destinations(root, declarations)
    if not names and revision is None:
        return [], False
    hits = set()
    bound = False
    # One bounded cache per check. A later wave or transaction must stat anew.
    identities = lru_cache(maxsize=512)(lambda name: _identities(root, name.split("/")))
    for snapshot in _history(db):
        for historical in _files(snapshot):
            hits.update(_matches(identities, names, links, historical))
            if snapshot["workflowRevision"] == revision:
                bound = True
    return sorted(hits), bound


def conflicts(db, root, state):
    """Read-only preview. Unresolved bindings are checked again at their wave."""
    with _checked():
        paths = (path for step in state["pending"] for path in _writes(state, step))
        return _scan(db, Path(root), paths, None)[0]


def _require(db, root, paths, revision=None):
    hits, bound = _scan(db, root, paths, revision)
    if hits or bound:
        raise ProtectionError("experiment_protected",
                              "本次操作会改变历史实验的文件或原流程。请保留原件，另建草稿并使用新输出路径。",
                              http_status=409)


def dispatch(db, root, state, step):
    """Run after the claim and before commit, using the exact resolved step."""
    with _checked():
        _require(db, root, _writes(state, step, resolved=True))


def preflight(root, state, *, revision=None, checkpoint_only=False):
    """Before a wave, a gate, or the retirement of a version-bound checkpoint."""
    with _checked():
        root = Path(root)
        path = root / ".sciauto" / "project.sqlite3"
        try:
            if _redirected(path.parent.lstat()):
                raise ValueError
            info = path.lstat()
        except FileNotFoundError:
            return  # Standalone DAGs have only a node receipt database.
        if _redirected(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError
        paths = () if checkpoint_only else (p for step in state["pending"] for p in _writes(state, step))
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            _require(db, root, paths, revision)
