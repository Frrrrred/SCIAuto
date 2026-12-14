---
name: sciauto-dag-orchestration
description: Orchestrate multi-step research via ReAct thinking + parallel recoverable DAG workflows, 4-condition Multi-Agent admission, and project-configured Process.md clean-window relay.
license: MIT
domain: computing
version: 1.1.0
author: SCIAuto Open Source
---

# ReAct + Recoverable DAG Workflow & Context Hygiene

## Core Architecture
**ReAct thinks; DAG executes.** Use iterative reasoning to formulate hypotheses and decompose dependencies, then dispatch multi-step execution through `sciauto_dag_workflow` rather than ad-hoc sequential tool loops.

## Execution Rules

1. **Disjoint-`writeScope` Wave Parallelism**
   - Declare explicit workspace `writeScope` paths on compute and file-writing DAG nodes (`sim/branch_a.json`, `sim/branch_b.json`).
   - Independent ready nodes with disjoint `writeScope` execute concurrently in waves; overlapping writes serialize automatically.
2. **Cascading `stale` Invalidation & Incremental Recovery**
   - When an upstream parameter or script changes, use `sciauto_dag_workflow(action="rerun_node", ...)` to archive prior snapshots, mark transitive downstream nodes `stale`, and recompute only the affected subgraph.
3. **Strict 4-Condition Multi-Agent Admission Gate**
   - Delegate subagents ONLY for: (1) `parallel_independent` (`>= 2` independent branches), (2) `spec_coverage` (multi-angle verification against missed edge cases), (3) `deadlock_pivot` (confirmed repeated failure/stall), or (4) `clean_context_window` (high context occupancy or large raw inputs). Otherwise execute directly in the main loop.
4. **Project-configured `Process.md` relay**
   - Read the current project policy. Refresh at the soft threshold. At the hard threshold, continue only when automatic relay is enabled and the depth limit permits it. Treat missing utilization as unknown.
   - Keep `Process.md` (`docs/HANDOFF.md`) within 40-70 lines covering completed verified items, key decisions & negative findings, and open todos / DAG handles.
