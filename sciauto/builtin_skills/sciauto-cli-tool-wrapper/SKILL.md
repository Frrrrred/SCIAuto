---
name: sciauto-cli-tool-wrapper
description: Wrap recurring analysis paths and scientific software into deterministic JSON CLIs with dry-run flags, magic-byte output checks, and 3-fix circuit breakers.
license: MIT
domain: computing
version: 2.0.0
author: SCIAuto Open Source
---

# Deterministic Scientific CLI Wrapper & Debugging Circuit Breaker

## When to Activate
Activate when encapsulating repeated debugging/analysis scripts into reusable project tools, wrapping domain software for Agent execution, or debugging stubborn multi-round failures.

## Core Protocol

1. **Turn Repeated Paths into Deterministic Project CLIs**
   - Expose `--json` structured output, `--project <dir>`, `--dry-run` preflight preview, and clear `--help` examples; error messages must name the exact corrective flag or next command.
   - Use exclusive file locking before state writes so parallel DAG workers never corrupt shared JSON/HDF5 manifests.

2. **Substance Verification Over `exit 0`**
   - Never treat `returncode == 0` alone as success: verify output file existence, non-zero size, format magic bytes (`%PDF-`, PNG signature, valid JSON/NPZ/Parquet schema), and finite numerical ranges (`NaN`/`Inf` check).

3. **Three-Fix Debugging Circuit Breaker**
   - Follow `Reproduce -> Isolate Root Cause -> Single Falsifiable Fix -> E2E Verify`.
   - If **3 consecutive fix attempts** on the same defect fail, **stop patching immediately**, audit the underlying premise/architecture, and escalate a clear root-cause + alternative-route brief to the human checkpoint.
