"""Shared UI resources used by both the workbench builder and desktop packaging."""

SHARED_OPEN_UI = tuple("""
    icons.js event-stream.js chat-state.mjs dag-workflow.js experiment-history.js experiment-lineage.js experiment-reuse.js experiment-variant.js
    program-progress.js program-review.js workflow-recompute.js workflow-versions.js workflow-publication.js semantic-comparison.js context-rail-ext.js dynamic-mcp.js
    side-chat.js process-monitor.js environment-checks.js environment-build.js mac-typst.js science-packages.js local-proxy.js terminal-drawer.js prose-craft.js model-picker.js
    ecosystem-manager.js release-center.js preferences-transfer.js studio-primitives.js mission-and-automations.js live-execution-hud.js
    generative-artifacts.js inline-selection-edit.js split-diff-reviewer.js review-comments.js member-picker.js
    harness-board.js figure-package.js sav-dictionary.js python-analysis.js tex-labels.js save-build.js
    notebook-widgets.js mrc-volume.mjs molecule-input.mjs point-cloud.mjs mesh-metrics.mjs
    alignment-selection.mjs tree-folding.mjs array-index.mjs host-watch.mjs quota-observation.js checkpoint-history.js
""".split())
WORKBENCH_UI_FILES = frozenset((*SHARED_OPEN_UI, "brand-logo.svg", "sciauto-theme.css"))
