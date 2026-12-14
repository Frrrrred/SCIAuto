# Contributing to SCIAuto

Thank you for contributing to **SCIAuto**! All contributions are licensed under the **[MIT License](LICENSE)**.

---

## 1. Architectural Guardrails

Before submitting a pull request, ensure your change upholds SCIAuto's core invariants:

1. **Zero Paid Cloud Relay (`a6apiCount === 0`)**: Never add paid cloud relay endpoints or telemetry phones-home. All model calls route strictly through user-owned local gateways (CC Switch, Claude Code, Codex, Antigravity).
2. **Permissive License Purity (MIT / Apache-2.0 Only)**: Never vendor proprietary frontend bundles, `AGPL-3.0` code, or `CC BY-NC*` assets. Standalone checkouts build cleanly from `frontend/open_shell/` and `frontend/ui/`.
3. **Dual-Platform Parity (Windows 11 + POSIX/Linux)**: Guard any Win32-only modules (`winreg`, `msvcrt`, `_winapi`, `ctypes.wintypes`) inside runtime platform checks (`if os.name == "nt":`) and use `getattr(subprocess, "CREATE_NO_WINDOW", 0)`.
4. **Core Tool Budget (`<= 20` Default Tools)**: Keep unmounted default `offered_tools()` at or below 20 tools; register specialized capabilities as progressive toolpacks in `workbench/toolpack_router.py`.
5. **Dynamic Evolution Over Hardcoded Rules**: Prefer configurable thresholds, provenance-verified state transitions, and executable invariants over static regex stubs or `sleep infinity` container placeholders.

---

## 2. Local Verification Checklist

Run the following checks from the repository root before opening a pull request:

```bash
# 1. Architectural, POSIX-guard, secret, and license invariant linter
python tools/lint_sciauto_arch.py

# 2. Clean-room MIT Open Shell standalone build & security suite
python -B -m unittest -v frontend/tests/test_r18_open_shell.py

# 3. Core & R18 workbench behavioral suites
python -B -m unittest -v \
  workbench/tests/test_r18_dag_and_multiagent.py \
  workbench/tests/test_r18_watermark_handoff.py \
  workbench/tests/test_r18_evolution_and_metabolism.py \
  workbench/tests/test_r18_academic_and_mcp.py \
  workbench/tests/test_r18_docker_compose_and_oss.py \
  workbench/tests/test_r16_p5_posix_docker_and_release.py

# 4. Frontend ESM state & UI suites
node --test \
  frontend/test_r12_ui_modules.mjs \
  frontend/test_r14_context_rail_plan_persona.mjs \
  frontend/test_r14_memory_and_agents_rail.mjs \
  frontend/test_r15_dynamic_ui_and_sse.mjs \
  frontend/test_r16_ux_dag_and_controls.mjs

# 5. Multi-container Docker Compose schema validation
docker compose -f docker-compose.yml config -q
```
