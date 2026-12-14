"""L2 Application Services (`workbench/services/`):
- `spill_store`: Disk-backed oversized tool output interception (`SpillStore`) + line-slice recovery.
- `context_slots`: Prefix-pinned KV Prompt-Cache slot registry + turn-tail ephemeral slot.
- `turn_orchestrator`: Reversible outbound secret masking, admitted-pool 429/503 failover, and dynamic turn envelope.
- `async_jobs`: Bounded background job bus with instant receipts, persisted status, and completion wakeups.
"""
