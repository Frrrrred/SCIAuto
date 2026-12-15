<div align="center">

<img src="docs/product/icon-128.png" width="76" alt="SCIAuto">

# SCIAuto

**A local-first AI workbench for research**

Check sources, run Python or R, and write your paper in LaTeX or Typst in one project.

Keep the original data and scripts alongside each figure so you can redraw it during peer review.

<a href="https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r6"><img alt="Windows v1.0.0-r6" src="https://img.shields.io/badge/Windows-v1.0.0--r6-2563eb"></a>
<a href="https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r2"><img alt="Linux amd64" src="https://img.shields.io/badge/Linux-amd64-475569"></a>
<a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-0f766e"></a>

**[Windows offline](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe)** · [Linux](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r2/sciauto_1.0.0_amd64.deb) · [Mac preview](release/desktop/MACOS.md#apple-silicon-preview) · [All releases](https://github.com/Frrrrred/SCIAuto/releases) · [中文](README.md)

**Windows r6** adds direct setup when the CC Switch proxy is off. See your question immediately and follow the reply and tool progress as they arrive. Reconnecting the preview does not resubmit your question.

[Quick start](#quick-start) · [Workflow](#research-workflow) · [Models](#models-and-tools) · [Install](#installation)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/product/workbench-dark.png">
  <img src="docs/product/workbench.png" width="49%" alt="A literature review project with the conversation menu open. Choose whether to review a plan before execution.">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/product/ecosystem-and-review-dark.png">
  <img src="docs/product/ecosystem-and-review-light.png" width="49%" alt="Browse research skills and import tools from Claude, Codex or Antigravity.">
</picture>

<sub>View full size &nbsp; <a href="docs/product/workbench.png">Plan review</a> · <a href="docs/product/ecosystem-and-review-light.png">Research skills</a></sub>

</div>

## Quick start

1. **Open the workbench.** Run the [Windows offline installer](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe), choose **Local Python** and check the project folder. Use **One-click setup** for the bundled Python, or select an existing Python 3.11+ interpreter and choose **Save and configure**.
2. **Connect a model.** Add a provider in **Settings → Model services**, use a local Ollama model or [connect CC Switch](#models-and-tools).
3. **Try an analysis.** In your project chat, open **Conversation options**, choose **Single agent** and send the example below.

> **A reviewer asks,** “Group A looks slower. How much of the difference remains if you set aside the slowest run?”

```text
Run times in seconds
A: 8, 9, 10, 9, 14
B: 6, 8, 7, 9, 10

Use Python's standard
library to plot all runs
and mark both means.
Compare the means with
and without the 14 s run.
Save the script, results
table and SVG plot.
```

In this example, group A takes **2 seconds** longer on average. Set aside the 14-second run and the gap drops to **1 second**.

## Research workflow

- **Check the source.** Find a paper by title or DOI and compare the figure caption with the methods.
- **Review the plan.** Use `/plan` to draft an analysis, leave comments and approve the revision.
- **Track the run.** Follow Python or R progress and [resume interrupted batch jobs](docs/program-checkpoints.md) from saved checkpoints.
- **Review changes.** Check which figures and manuscripts depend on the data in **Research results**. Open the workflow, preview the affected steps and confirm the rerun. Compare outputs before you adopt them. Adoption backs up the working files so you can restore them from **Result versions**.
- **Compare samples.** Match rows across tables by sample ID, group and time point. To resume after restarting, explicitly save local progress each time. Saving recovery records is off by default.
- **Run on a server.** Sync your project over SSH, transferring only changed data blocks. Submit jobs to a remote workstation or Slurm cluster, follow progress and logs, and bring results back to the project.
- **Revise the paper.** Rerun the plotting script, preview the SVG and compile with LaTeX or Typst.

## Models and tools

Switch models in chat and track usage and budgets in Settings. Import research skills or connect your own tools via MCP.

<details>
<summary><strong>Local preview beyond r6 · CC Switch accounts, parallel review and Hindsight</strong></summary>

**Use existing API accounts**

1. On the local desktop, open Settings → Model services → CC Switch → Choose provider. Review the destination, protocol and model IDs for each account. Models with identical names have separate channel IDs.
2. Authorize each trusted destination individually. Enter model IDs or leave the field empty to fetch its catalog. The grant applies to the local service until revoked or the service stops. SCIAuto reads the selected static key at authorization and request time without saving a copy. Reauthorize after endpoint or key changes.
3. Send a test to make one potentially billable request containing only `Reply with OK.`. Choose the model for chat to send real conversation context to that provider.

Only configurations with a clear endpoint and static API key can be linked. Use supported CC Switch routes for managed sign-ins, or configure a separate API provider for unsupported formats. SCIAuto leaves the global provider unchanged.

**Parallel review**

Choose the lead model and open Conversation options → Multi-agent to specify an analyst and a separate reviewer. After you approve delegation, both workers receive the objective in parallel. The lead synthesizes the results. Allow at least three model calls. Check task status before retrying a failed branch.

**Project memory and Hindsight**

Project owners can enable a running [local Hindsight service](https://github.com/hindsightai/hindsight) under Research memory → Hindsight. This integration is off by default and uses loopback only. The default port is 8888. Set `SCIAUTO_HINDSIGHT_PORT` and optionally `SCIAUTO_HINDSIGHT_API_KEY` before launching SCIAuto. Installation and startup remain under your control.

Refresh to see readiness, documents, facts, pending operations and failures. Preview and confirm each approved note before indexing it. Re-indexing replaces that document in Hindsight. Recall lists only current, approved local versions. Select a result to add an `@memory` reference to the draft. Blinding and safe mode block requests. Check whether Hindsight calls external models. Disabling it or removing a local memory leaves the service copy intact.

</details>

<details>
<summary><strong>Connect CC Switch</strong></summary>

In **Settings → Model services → CC Switch**, choose **Detect and sync**. Check the active mode for the corresponding app in [CC Switch](https://github.com/farion1231/cc-switch).

**Windows r6 · Direct providers and streaming chat**　SCIAuto recognizes six proxy-capable apps and 13 independent clients. Access depends on forwarding, the provider and account permissions.

- **Direct and client-managed configurations** can stay in their current mode. Open direct setup in SCIAuto and choose Messages, Chat Completions, Responses, Gemini or Ollama. Check the endpoint, supply an independent API key when required and add each account separately. Review suggested model IDs before adding them. They may belong to a different provider.
- **Subscriptions** remain under the original client or CC Switch. Use routing only for accounts that support it. Refresh after switching accounts. Client sign-ins do not serve as API keys. Clients such as DeepSeek Harness maintain their own model lists.
- **Chat** displays the submitted prompt immediately, followed by public text and tool progress as they arrive. Providers that return a single response show the text on completion.

**Using a local proxy**　Open the Routing tab for the app in CC Switch and start routing. Selecting the tab alone does not enable the proxy. In SCIAuto, detect and sync, pick a model and select **Use in chat**.

**Routing works without Aggregation.** Each application publishes its own catalog. Models shown in a provider's settings or usage history may be absent from that catalog. Detection makes no test chat requests.

- **Published models** — Use automatic detection or enter the local port in **Connection settings** and choose **Save and check**. Active apps on that port are checked separately. If authentication is required, select the app and enter its local proxy credential. Keep upstream API keys and account tokens out of this field.
- **Empty or incomplete list** — In **Connection settings**, fill in a recent candidate or add a proxy model manually. Check the app, protocol and exact request ID, save, then select **Use in chat**. Claude Code uses Messages. For Codex, choose Responses or Chat Completions as supported by the route. Manual entries are unverified. Actual use may incur charges.
- **Changed provider or port** — Restore the previous route or remove stale entries, save, then add them again after checking the new destination. Older keys with ambiguous scope need to be assigned again. Resetting automatic detection clears manual settings.

Suggestions are limited to 12 recent successful request IDs matching the app and provider of the current local route within 30 days. You can enter an ID without a history. For Direct mode with no local proxy, add a separate provider under **Model services**. SCIAuto does not install CC Switch, change its settings, enable Aggregation or import upstream logins.

</details>

## Installation

| Download | When to use it |
| --- | --- |
| **[Windows x64 offline installer](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe)** | Recommended for first use. Includes Python 3.13.17. |
| [Windows x64 lightweight installer](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64.exe) | Select an existing Python 3.11+ interpreter. If none is available, choose **Download and configure** to fetch one. |
| [Windows x64 offline portable ZIP](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline-quick.zip) | Includes Python. Extract to an empty folder and run `SCIAuto/SCIAuto.exe`. |
| [Windows x64 lightweight portable ZIP](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-quick.zip) | Use Python 3.11+ or download it during setup. Extract and run `SCIAuto/SCIAuto.exe`. |
| [Debian / Ubuntu amd64](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r2/sciauto_1.0.0_amd64.deb) | Requires Python 3.11+ and venv. |

**[Windows v1.0.0-r6](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r6)** requires WebView2. The offline installer sets up the local workbench without internet access. Cloud models and online searches still need a connection. [Verify the Windows files](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SHA256SUMS)

**Connecting over SSH?** Windows local mode supports password sign-in without Git. If OpenSSH is missing, use the offline setup and recheck option in host settings. Confirm the host fingerprint with your administrator before connecting. For interrupted remote batch scripts, [check the last saved batch and confirm resumption](docs/program-checkpoints.md#在远程工作站或-slurm-上续算).

**Using an Apple Silicon Mac?** [Get the preview and installation guide](release/desktop/MACOS.md#apple-silicon-preview). The DMG includes Python. Drag SCIAuto into Applications to install it. Preview builds are available through GitHub Actions and have yet to be notarized by Apple, so macOS may block them.

**Upgrade or roll back.** Back up projects and settings, then stop the service and exit from the system tray before running the new installer. Extract portable builds into a fresh folder. To roll back, keep a separate copy of any new work and use [Windows v1.0.0-r5](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r5) with your pre-upgrade backup. Keep a separate copy of the new provider settings. Saving them in r5 may remove independent Responses channels because r5 cannot read them.

**Reinstalling?** Uninstalling preserves projects and any edited Docker settings in `desktop.env`. Choose **Yes** to reuse that file only if you trust its source. **No** stops the installation and keeps the file intact. For an unattended reinstall, independently verify the file’s SHA-256 before passing `--quiet --keep-desktop-env=<64-hex-digit-digest>`.

<details>
<summary><strong>Install and start on Linux</strong></summary>

Run these commands in the download directory.

```bash
sudo apt install \
  python3 python3-venv \
  ./sciauto_1.0.0_amd64.deb
sciauto --configure \
  --mode=local-python
sciauto
```

</details>

<details>
<summary><strong>Add R, typesetting tools or Docker</strong></summary>

In Local Python mode on Windows or Apple Silicon Mac, open **Settings → Environment**. Select a missing tool and choose **Install**. SCIAuto checks again when setup finishes.

For isolated runs, choose **Install Docker Desktop** and follow the license and WSL 2 prompts. Once the engine is ready, select **Docker containers** in **Configure SCIAuto Environment**. The first build needs internet access.

</details>

<details>
<summary><strong>Run from source</strong></summary>

In the repository root, run `python -m frontend.local_server` with Python 3.11+ or start the containers with `docker compose up --build -d`.

This diagram shows an early version of the architecture.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/product/architecture-dark.svg">
  <img src="docs/product/architecture-light.svg" width="100%" alt="Early design diagram of the desktop app, model connections and execution environments.">
</picture>

</details>

**Data and upgrades** · Projects live in a local folder or Docker volume. External models and tools may receive project content. Back up projects and settings before upgrading or switching environments.

---

<div align="center">

[Changelog](CHANGELOG.md) · [Report an issue](https://github.com/Frrrrred/SCIAuto/issues) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [MIT license](LICENSE)

<sub>SCIAuto · Vibe Research</sub>

</div>
