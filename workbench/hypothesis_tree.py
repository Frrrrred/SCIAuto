"""Clean-Room MIT 5-State `HypothesisThoughtTree` (`workbench/hypothesis_tree.py`).

Clean-room hypothesis DAG / tree state machine (zero AGPL code; pure MIT design):
- Valid states: `unverified`, `investigating`, `verified`, `falsified`, `needs_revisit`
- Core invariant: transitioning any parent node to `falsified` automatically cascades
  `needs_revisit` across all dependent descendant nodes that had not yet been independently falsified!
"""
from __future__ import annotations

from collections import Counter, deque
from copy import deepcopy
from functools import wraps
import hashlib
from pathlib import Path
import time
from uuid import uuid4

from sciauto import fs_atomic
from workbench.event_log import host_control_write_scope, record_host_file_digest

VALID_STATES = frozenset({"unverified", "investigating", "verified", "falsified", "needs_revisit"})


def _serialized(fn):
    @wraps(fn)
    def mutate(self,*args,**kwargs):
        with fs_atomic.cross_process_lock(self.store_path.with_suffix(".mutation")):
            return fn(self,*args,**kwargs)
    return mutate


def message_source(project,lease,chat,source):
    if not source:return None
    from .jobs import Jobs
    if project is None or not chat or not lease:raise ValueError("引文须关联当前会话")
    with project.transaction() as db:
        project.authorize(db,lease,"read")
        Jobs._chat(db,lease,chat)
        row=db.execute("""SELECT m.job,m.n,m.role,m.text FROM messages m JOIN jobs j ON m.job=j.id
            WHERE j.chat=? AND j.actor=? AND j.generation=? AND m.n=?""",(chat,lease.sid,lease.generation,source.get("messageId"))).fetchone()
        quote=source.get("quote")
        if not row or not isinstance(quote,str) or not quote.strip() or quote not in row[3]:
            raise ValueError("原消息或引文无法定位")
        return dict(messageId=row[1],job=row[0],role=row[2],chat=chat,quote=quote,sha256=hashlib.sha256(row[3].encode()).hexdigest())


def _dependents(nodes):
    children = {node["id"]: [] for node in nodes}
    for node in nodes:
        for parent in node.get("premises") or (node.get("parentId"),):
            if parent is not None:
                children[parent].append(node["id"])
    return children


class HypothesisThoughtTree:
    def __init__(self, workspace_path: str | Path) -> None:
        self.root = Path(workspace_path).resolve()
        self.store_path = self.root / ".sciauto" / "hypothesis_tree.json"

    def _load(self) -> dict:
        data = fs_atomic.read_json_state(self.store_path, lambda: {"nodes": []})
        if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
            raise ValueError("假设树的节点记录无效，原文件已保留")
        return data

    def _save(self, state: dict) -> None:
        def _rec(dest: Path, raw: bytes) -> None:
            record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)

        with host_control_write_scope(self.store_path):
            fs_atomic.atomic_write_json(self.store_path, state, on_written=_rec)

    @_serialized
    def add_node(self, *, title: str, parent_id: str | None = None, state: str = "unverified", rationale: str = "", source=None, premises=()) -> dict:
        st_clean = str(state or "unverified").strip().lower()
        if st_clean not in VALID_STATES:
            raise ValueError(f"非法假设节点状态: {state!r}")
        cur = self._load()
        nodes = list(cur["nodes"])
        if parent_id and not any(n["id"] == parent_id for n in nodes):
            raise KeyError(f"父假设节点不存在: {parent_id}")
        node = {
            "id": f"hyp_{uuid4().hex[:10]}",
            "parentId": parent_id,
            "title": str(title or "").strip()[:240],
            "state": st_clean,
            "rationale": str(rationale or "").strip()[:600],
            "evidence": "",
            "updatedMs": int(time.time() * 1000),
        }
        known={n["id"] for n in nodes}
        if any(p not in known for p in premises):
            raise ValueError("未知前提")
        node.update(sources=[source] if source else [], premises=list(dict.fromkeys([*([parent_id] if parent_id else []),*premises])))
        nodes.append(node)
        cur["nodes"] = nodes
        self._save(cur)
        return node

    @_serialized
    def transition_node(self, node_id: str, *, new_state: str, evidence: str = "") -> dict:
        st_clean = str(new_state or "").strip().lower()
        if st_clean not in VALID_STATES:
            raise ValueError(f"非法目标状态: {new_state!r}")
        cur = self._load()
        by_id = {n["id"]: n for n in cur["nodes"]}
        if node_id not in by_id:
            raise KeyError(f"未找到假设节点: {node_id}")
        now_ms = int(time.time() * 1000)
        target = by_id[node_id]
        cur.setdefault("history",[]).append(deepcopy(target))
        corrected=bool(evidence and target.get("evidence") and evidence!=target["evidence"])
        target["state"] = st_clean
        if evidence:
            target["evidence"] = str(evidence).strip()[:600]
        target["updatedMs"] = now_ms

        cascaded: list[str] = []
        if st_clean == "falsified" or corrected:
            children = _dependents(by_id.values())
            queue = deque([node_id])
            visited = {node_id}
            while queue:
                for key in children[queue.popleft()]:
                    if key in visited:
                        continue
                    visited.add(key)
                    child = by_id[key]
                    cur["history"].append(deepcopy(child))
                    if child["state"] != "falsified":
                        child.update(state="needs_revisit", updatedMs=now_ms)
                    cascaded.append(key)
                    queue.append(key)

        self._save(cur)
        return {"ok": True, "node": target, "cascadedNeedsRevisit": cascaded}

    @_serialized
    def restate(self, canonical, alias):
        cur=self._load()
        nodes={n["id"]:n for n in cur["nodes"]}
        if canonical==alias or not {canonical,alias} <= nodes.keys():
            raise ValueError("请选择两个不同假设")
        original,other=nodes[canonical],nodes[alias]
        from graphlib import TopologicalSorter
        parents=lambda n: n.get("premises", [n["parentId"]] if n.get("parentId") else [])
        combined=list(dict.fromkeys([*parents(original),*parents(other)]))
        graph={key:[canonical if p==alias else p for p in (combined if key==canonical else parents(n))]
               for key,n in nodes.items() if key!=alias}
        list(TopologicalSorter(graph).static_order())
        cur.setdefault("history",[]).extend([deepcopy(original),deepcopy(other)])
        original.setdefault("sources",[]).extend(other.get("sources",[]))
        original.setdefault("restatements",[]).append(alias)
        if original["state"]!=other["state"] and "falsified" in (original["state"],other["state"]):
            dirty={canonical}
            for key in TopologicalSorter(graph).static_order():
                if key in dirty or dirty.intersection(graph[key]):
                    dirty.add(key)
                    if key!=canonical:cur["history"].append(deepcopy(nodes[key]))
                    if key==canonical or nodes[key]["state"]!="falsified":nodes[key]["state"]="needs_revisit"
        for key,premises in graph.items():
            nodes[key]["premises"]=premises
            if nodes[key].get("parentId")==alias: nodes[key]["parentId"]=canonical
        cur["nodes"]=[n for n in cur["nodes"] if n["id"]!=alias]
        self._save(cur)
        return self.snapshot()

    def snapshot(self) -> dict:
        cur = self._load()
        nodes = cur["nodes"]
        counts = Counter(node["state"] for node in nodes)
        return dict(ok=True, nodes=nodes, counts={s: counts[s] for s in sorted(VALID_STATES)},
                    history=cur.get("history", []), dependents=_dependents(nodes))
