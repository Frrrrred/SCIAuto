<div align="center">

<img src="docs/product/icon-128.png" width="76" alt="SCIAuto">

# SCIAuto

**A local-first AI workbench for research**

Check sources, run Python or R, and write your paper in LaTeX or Typst in one project.

Keep the original data and scripts alongside each figure so you can redraw it during peer review.

<a href="https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r20"><img alt="Windows v1.0.0-r20" src="https://img.shields.io/badge/Windows-v1.0.0--r20-2563eb"></a>
<a href="https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r2"><img alt="Linux amd64" src="https://img.shields.io/badge/Linux-amd64-475569"></a>
<a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-0f766e"></a>

**[Windows offline](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-offline.exe)** · [Linux](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r2/sciauto_1.0.0_amd64.deb) · [Mac preview](release/desktop/MACOS.md#apple-silicon-preview) · [All releases](https://github.com/Frrrrred/SCIAuto/releases) · [中文](README.md)

**Windows r20 · 2026-12-20** If you use R19 in Docker mode, install R20 manually and update the workbench image. For later compatible releases, select **Update** in the lower left. [Release notes](CHANGELOG.md)

[Windows installation, direct Codex access and offline science packages](docs/portable-desktop.md#english) · [Docker setup and reproduction](docs/docker-reproduction.md)

SCIAuto verifies eligible numeric CSV/TSV inputs in chunks. The copy records Python, Conda and CUDA settings for this run. That snapshot cannot establish the original environment, GPU availability or independent reproduction. Local Python runs without an OS sandbox. Run only trusted scripts.

[SCIAutoMemory 1.1.0-r1 (Linux amd64)](https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1) remains a separate download. You can keep an existing compatible service. [Memory setup guide in Chinese](docs/hindsight-local.md) · [Troubleshoot workbench and model connections](docs/docker-reproduction.md#loopback)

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

1. **Open the workbench.** Run the [Windows offline installer](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-offline.exe), choose **Local Python** and check the project folder. Use **One-click setup** for the bundled Python, or select an existing Python 3.11+ interpreter and choose **Save and configure**.
2. **Connect a model.** In **Settings → Model services**, choose a local Codex client signed in with ChatGPT or add a provider. You can also use local Ollama or [connect CC Switch](#models-and-tools).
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
- **Run on a server.** Connect to a standalone workstation, cloud VM or SSH-enabled cloud container. Sync changed data blocks, run scripts, review checkpoints and bring results back to the project.
- **Revise the paper.** Rerun the plotting script, preview the SVG and compile with LaTeX or Typst.

## Models and tools

Switch models in chat and track usage and budgets in Settings. Import research skills or connect your own tools via MCP.

<details>
<summary><strong>Multi-model collaboration, skills and SCIAutoMemory</strong></summary>

Multi-model collaboration respects each channel's permissions. SCIAutoMemory is off by default. Check data retention and model settings before enabling it.

**Parallel review**

Choose the lead model and open Conversation options → Multi-agent to specify an analyst and a separate reviewer. After you approve delegation, both workers receive the objective in parallel. The lead synthesizes the results. Allow at least three model calls. Check task status before retrying a failed branch.

Try `/goal Review statistics and citations in parallel` in a general agent workflow. An explicit parallel request with two recognized independent topics can start two temporary roles under the current delegation permissions. Each sees only the objective and consumes one call. Both use separate contexts on the lead model unless you explicitly choose a reviewer for this task. Sequential instructions, disabled review and specialized workflows skip automatic pairing.

In research conversations, repeated tool failures, stalled operations or high context use may prompt a one-time diagnostic if enough turns remain. You must approve it separately even in automatic mode. The current model receives the diagnostic category and tool labels, with no access to files, tools or chat history.

**Adaptive research teams**

Enter `/goal Review study design, statistics, figures and reproducibility` and enable adaptive teams in conversation options. Set a limit of two to four roles and optionally select up to eight additional models for this submission. Leaving the pool empty restricts all roles to the lead model. Check the routes again before resubmitting.

Independent topics determine the team size. Related topics are combined to stay within the limit. A single topic stays with the lead. Assignment uses research stage preferences, model identity and reasoning settings, then distributes roles across the approved pool. These rules do not estimate prices or benchmark performance. Allow one initial call per role plus lead synthesis. Workers only receive the objective. Keep sensitive material out of it and check file evidence independently.

**Choosing models from past team performance**

Expand the history, output and pricing controls in the adaptive team menu. Opt in for the current goal to use performance history and contribute outcomes. Only models approved for this submission are candidates. Rate a completed role's opinion from 1 to 5 or withdraw the rating. A rerun shows its own answer and usage. A stale page cannot rate a newer answer.

The planner considers opted-in receipts in the last 64 goals for the current project, actor and grant generation. It matches the topic combination, model and route revision over 180 days with a 30-day half-life. Each signal needs at least three valid observations and sufficient recent weight. Human feedback and known delivery outcomes come first, followed by research fit and team distribution. Cost and token use break ties. Revoked access and ambiguous disconnects do not count as delivery failures. A complete response still requires scientific review.

Enter current USD rates per million input and output tokens. Comparisons use measured usage without separate cache discounts. They exclude other service charges. A missing rate disables price comparisons for that topic. Insufficient metering disables token comparisons too. The output target of 256–4096 tokens per role depends on provider support. The ChatGPT Official Codex route does not accept it. It cannot cap spending.

**Import DeepSeek Harness (DSH) resources**

1. In Skills, open import management and select **扫描 DSH** under local discovery. Refresh includes DSH until you stop scanning or switch projects. Discovery never starts the CLI, plugins or MCP servers and sends no model requests.
2. Review the source, address and scope. User and project DSH roots support `<name>/SKILL.md` and flat `<name>.md` skills with a valid name and description and permission for user and model invocation. Shared `.agents/skills` bundles use the existing catalog. DSH discovery adds flat entries and supports `DSH_HOME`, `DSH_BUNDLED_SKILL_DIR` and static absolute custom directories inside the DSH home. Project resources stay in their project.
3. Import the selected versions. Updates require a fresh review. Resolve name conflicts and check the inventory after partial failures. Host imports register only on the host. Project MCP imports also register the matching host trust entry.
4. Probe the connector in Settings, then select it in a research task with a tool-capable model and review tool requests. Docker uses a fully paired host for `http://127.0.0.1:port/mcp` and localhost, with the name and configuration pinned. Rescan on another machine. Check remote HTTPS destinations before sending tool data.

Discovery recognizes a static subset of Cordis configuration and profile package declarations. Standard credential-free Streamable HTTP endpoints at `/mcp` are eligible. Review stdio, authenticated and dynamic servers separately. Native plugins are inventory only. The dedicated DSH text model runs in isolation.

**Collaboration and usage views**

- Submitted instructions appear immediately. The reply updates as the provider delivers text. Scroll up to pause following and use the jump button to resume. Providers that return a single answer show progress until it arrives. You can draft a new instruction while waiting.
- Research turns show the last 12 tool steps, including approvals, execution, completion and failure. The progress view omits raw arguments, tool payloads and private reasoning. Goal tasks show their own phases. A completed tool step does not establish that the research task succeeded.
- Agents and the conversation panel show each branch's status, model, rounds, tools and verification records. The status bar counts branches and does not predict remaining time.
- With two or more team execution records, expand **Model performance** in the conversation. The table compares the latest record for each role by model. The success rate counts confirmed returns and failures only. It cannot measure scientific quality. Token totals require reported input and output. Cost subtotals include only known amounts.
- **Settings → Context and diagnostics** shows recorded parent and child usage. The process retains up to 32 recent child references per chat, 48 rounds per chat and usage for 256 chats. Without a selected chat, the panel covers 24 recent gateway rounds. Cache share divides reported cache reads by inclusive input for rounds reporting both. The last 12 rounds are plotted with gaps for missing or estimated values. These diagnostics cannot replace billing records.

**Project memory and SCIAutoMemory**

SCIAutoMemory is off by default. If you already run a compatible local service, you can keep using it. For a new installation, select SCIAutoMemory in Setup or run `SCIAuto.exe --download-memory` separately. This verifies and imports the Linux amd64 image. [Start the service](docs/hindsight-local.md) and wait for readiness. The project owner can then enable it under **Research memory → SCIAutoMemory**.

SCIAuto uses loopback only and defaults to `127.0.0.1:8888`. For a custom endpoint, set `SCIAUTO_MEMORY_PORT` and, if the service requires a key, `SCIAUTO_MEMORY_API_KEY` before launching the workbench. Existing settings still work. Check the key whenever you change the port.

Open **Memory → Research memory → Memory graph** to load the project's bank statistics and entity co-occurrences on demand. Search and select entities, zoom or pan. The graph shows up to 80 entities and 320 links, with shortened labels. Older records may still be present. Co-occurrence alone cannot establish causation. With the default API port and a detected local SCIAutoMemory control plane, you can open the native console at `127.0.0.1:9999` in your browser. It uses its own permissions and can switch banks. SCIAuto passes no API key to the browser.

Native Mental Models on SCIAutoMemory 1.1.0-r1 cover project overview, methods and reproducibility, and conflicting evidence. Check status, preview, then confirm a single creation or delta refresh. Optional maintenance of one topic permits 1–3 submissions in total. It checks on confirmation, after an approved memory write, or on manual advancement. Changes arriving during a job wait for the next check. Status, evidence and history reads never trigger generation. No scheduler is installed. Disabling the integration or restarting the SCIAuto service revokes future permission. Submitted jobs can still finish.

History shows up to ten prior versions. After a lost receipt, check the SCIAutoMemory service before manually clearing the pause. Pending operation IDs live only until the SCIAuto service restarts. Check for unfinished jobs before opting back in. SCIAutoMemory may call external models and retain older facts. Missing document IDs or unmatched source revisions block adoption. A separately approved Reflect query can help check the evidence.

Refresh to see readiness, documents, facts, pending operations and failures. Preview and confirm each approved note before indexing it. Re-indexing replaces that document in SCIAutoMemory. Recall lists only current, approved local versions. Select a result to add an `@memory` reference to the draft. Blinding and safe mode block requests. Check whether SCIAutoMemory calls external models. Disabling it or removing a local memory leaves the service copy intact.

Docker Desktop installations use the paired host with management permission to reach the local service. Two separate opt-ins reset when SCIAuto restarts.

- **Automatic recall** requires automatic use of the project and each note version. The service receives up to 512 characters of the current draft after credential filtering. Attachments and history are excluded. Returned identifiers rank authorized local notes, up to three notes and 8192 bytes per turn. Local search remains available during outages. Keep sensitive data out of queries.
- **Read-only agent sharing** allows new agents with full read access in ordinary research chats to use up to two automatically selected notes matching their role and objective. Explicit mentions, sandbox copies, resumed agents and formal input reviews are excluded. Re-enabling sharing does not restore old grants.

Explicit long-term preferences can become local memory candidates. Negative findings with verifiable file sources require human review. Candidates never trigger automatic writes to SCIAutoMemory.

**Deep reflection and long-term knowledge**

1. In Research memory → SCIAutoMemory, preview and approve individual notes for indexing. Open deep reflection and ask a specific question about evidence, conflicting observations or follow-up checks.
2. Review the complete question and bank before confirming. Reflect may incur external model charges and draw on older records. Treat the answer as a hypothesis. Missing references, unsupported evidence or mismatched local versions prevent adoption.
3. Verify and edit the proposal before saving a new local knowledge card or updating an existing one. Each revision retains its question, reviewed text and source versions. Cards are excluded from indexing to prevent circular evidence. Automatic use requires a separate grant for each revision.
4. Open long-term knowledge to inspect history, archive or restore. A changed source invalidates its dependent card. Update the indexed note, repeat the question and compare revisions. Restoring appends a new revision. Local history remains available with SCIAutoMemory disabled.

</details>

<details>
<summary><strong>Connect CC Switch aggregation and migrate existing settings</strong></summary>

**Upgrading from r6.** Ordinary proxy routes, legacy manual CC Switch model entries and linked accounts no longer participate in discovery or dispatch. Follow the steps below to select an aggregated model again. Direct channels configured independently in SCIAuto and local Ollama models remain available. If aggregation or authorization changes, dispatch stops without switching providers.

1. Open the app in [CC Switch](https://github.com/farion1231/cc-switch/blob/v4.0.55/docs/user-manual/zh/4-proxy/4.6-aggregation.md) and confirm that Aggregation is active. Set the default provider, publish models and keep CC Switch running. Opening the tab, keeping a saved list or enabling regular routing alone does not activate aggregation.
2. Choose **Settings → Model services → CC Switch → Detect and sync** in SCIAuto. Check Claude Code, Claude Desktop, Codex and Antigravity separately. If the port differs, open **Connection settings**, enter the loopback port and choose **Save and check**. Only enter the local proxy credential for the corresponding app if authentication is required.
3. Choose **Use in chat**. Sending a chat request may incur charges. SCIAuto checks the catalog again before dispatch. Refresh and select the model again after configuration changes.

**Workbench opens but no models appear.** Resolve any host pairing or bridge errors, then choose **Detect and sync**. A listening proxy port alone does not establish that models are published. With no host metadata, enter the actual loopback port to check the supported application catalogs independently. Only verified aggregation IDs are accepted in this mode. Restore host pairing to use unprefixed defaults. The proxy may forward catalog requests upstream.

**Windows loopback timeouts.** Open **Local connection diagnostics** (本机连接诊断) from Setup or Settings → Environment management. The native window checks actual IPv4 loopback listeners for CC Switch, the pairing bridge, the local Python workbench and the Docker workbench port. The Docker check matches the running Compose service to its published port. Remove the rule if you stop using that mapping, as another container could reuse it. A failed connection with a verified listener is eligible for review. Each change requires confirmation and elevation under the same Windows account. One rule allows inbound TCP for one executable and one local port with both addresses restricted to `127.0.0.1`. Other processes on the same computer can reach that port. The tool checks the installed rule and retries from both the helper and the desktop. Failed verification triggers a rollback attempt. Select a saved rule to undo it later, even after the service has stopped. A successful TCP test does not verify model access.

On Windows, test the CC Switch listener and the SCIAuto host bridge separately. A working Docker page can coexist with loopback timeouts. Check the active app and its actual proxy port. If a controlled test confirms an inbound policy issue, ask your administrator to restrict any exception to the relevant executable, TCP port and loopback addresses on both ends. The installer leaves firewall settings unchanged. See the [Windows loopback checks in Chinese](docs/docker-reproduction.md#loopback).

If the Antigravity OpenAI gateway omits members, the host operator may explicitly set `SCIAUTO_AGY_CONFIG` to the absolute local path of a trusted Antigravity `config.json` managed by the current CC Switch installation, then restart the host bridge. This option is off by default. The file is parsed locally for gateway status, address, protocol and published model metadata. Keep the file private. The bridge verifies the active loopback port, `/agy` path and member bindings. A mismatch stops discovery for that app. See [how CC Switch publishes Antigravity catalogs](https://github.com/farion1231/cc-switch/blob/v4.0.56/src-tauri/src/live/project/agy.rs#L152-L195).

**ChatGPT Official as the Codex default** works without additional members. Sign in to Codex with ChatGPT on the CC Switch host, activate Codex aggregation and use automatic discovery. SCIAuto asks the local Codex client for visible models even when the ordinary proxy catalog is empty. Select a model in the ChatGPT Official group. Docker uses the paired host. Account entitlements and service availability determine which candidates can answer.

**First connection on Windows.** The offline installer includes Python. ChatGPT Official also needs a local Codex installation. Expand the diagnostics in CC Switch settings to see where discovery stopped. If necessary, follow the [official CLI guide](https://developers.openai.com/codex/cli/). Sign in with ChatGPT under the same Windows account as CC Switch using `codex login` or the trusted executable's full path. Apply the Codex aggregate, restart SCIAuto and refresh the directory.

Discovery checks standalone installations, the registered desktop app, PATH and native binaries in npm packages. Script shims alone cannot provide a native client. To select a specific installation, set `SCIAUTO_CODEX_EXE` on the host to a trusted, absolute local path to `codex.exe`. Invalid explicit paths stop discovery. Unset the variable and restart to restore automatic lookup. If the configuration is missing, initialize Codex, verify the same `CODEX_HOME` and reapply the aggregate. Keep credentials and configuration files private. Directory discovery never sends a test prompt. Actual inference still depends on account access.

ChatGPT Official uses an ephemeral Codex thread with local global instructions. SCIAuto checks the sign-in type, selected model and aggregate route before dispatch and excludes other Codex conversations. Chat streams progress. Structured planning consumes only final output.

**Official input overhead.** SCIAuto first checks entitlement against the normal Codex catalog. For compatible models it uses a temporary copy of the current route's model definition with a direct tool interface. This removes redundant Codex coding tools, its automatic skills catalog and nested team orchestration. SCIAuto still offers authorized tools, Skills, MCP and attachments. Global instructions, read-only isolation and reasoning settings stay in place. The optional local preflight adds a short process startup. Model definitions can be reused for 30 seconds. Each role gets an independent thread.

Custom catalogs, incompatible capabilities and unavailable optimizations use the standard path before dispatch. Login or route changes abort the request. A turn is never replayed to change modes. To troubleshoot, launch the host with `SCIAUTO_OFFICIAL_CONTEXT=standard`. Unset it and restart to restore automatic selection. SCIAuto leaves Codex and CC Switch configuration files untouched.

**Long conversations and papers.** Within one Official request, repeated long passages from the same role and identical successful tool results with matching names and arguments may refer to text already present in that request. The current question stays literal. Tools still run each time. No new cross-session content cache is created. History labels excerpts from oversized inputs. Select the original attachment again for verbatim review.

**Read selected PDF pages.** Attach one staged PDF to a ChatGPT Official conversation and enter `@pages:2,4-6 Check the methods and results`. Page numbers start at the first physical page, which may differ from printed numbering. Only the selected text is extracted, with page numbers and unread ranges. The local integrity check still reads all bytes for SHA-256. Reselect the attachment for a follow-up about other pages. Select at most 100 pages. Invalid ranges, unreadable selected pages or excessive text stop dispatch. Team goals, `/goal` and other channels do not support page selection.

Without page selection, normal extraction applies. Each attachment requires an independent read check. Papers with the same format and SHA-256 are extracted once per request. Identical, fully extracted long PDF pages across revisions can reference the original file hash and page number. Matching text alone says nothing about changes to figures, layout or the rest of the file. Page and character limits still apply. Attach scans and charts as images.

**Optional turn continuation.** Setting `SCIAUTO_OFFICIAL_CONTINUATION=1` on the host permits brief reuse of read-only ephemeral Codex clients and checks of local sign-in file identity, size and modification time. SCIAuto does not open the sign-in file. A gateway keeps at most two idle clients for 90 seconds, with at most six turns per thread. Only consecutive text turns matching the project, conversation, access generation, pairing, route, model, tools, instructions and full visible history can send an incremental question. Attachments, temporary memory, tool calls, child tasks and edits prevent reuse. By default each request uses an independent temporary thread. Provider cache and usage accounting can differ from bytes sent.

Independent turns can represent repetitive historical measurement logs as a shared template with exact row fields. This preserves units, signs, leading zeros and order. Agents can narrow the initial directory overview for explicit file scopes or public literature queries and reconsider it when the user changes the task.

Each branch receives a self-contained request with tools limited by its permissions. Matching previews can share text while keeping file paths, hashes and each reviewer's conclusions separate. The Official lead can reference repeated task arguments and receipts within a multi-round review request. Savings depend on repetition and provider accounting. Use provider receipts to compare input, output and cache reads.

- **Images and papers.** Choose an image-capable model for PNG, JPEG or WebP (8 MiB each, 12 MiB per turn). SCIAuto extracts readable text from the first 100 PDF pages, DOCX and manuscript sources, up to 96,000 characters per file and 192,000 per turn. Attach page images separately for figures, scans or layout. Check sensitive content before sending. Automatic masking recognizes only some credential formats.
- **Research tools and teams.** Select Skills and MCP connectors for the research turn. A Codex version with dynamic tools can request native SCIAuto tools, Skills and selected connectors. The workbench enforces permissions. Each tool result requires another model turn. Assign different models to analysis, review and synthesis in a team goal. Analysis and review run concurrently. Only the lead receives direct file attachments. Other members may receive task descriptions containing excerpts.

**Online research in chat (R13)**

Choose a tool-capable model, single-agent research and per-action confirmation. Ask for a public topic, the sources and a result limit, then inspect the tool receipt. A partial window can contain valid records. Check the full text separately. Sandbox-only permissions block external search. Quick and single-reply modes omit research tools.

- Native literature search queries Crossref, OpenAlex, Europe PMC and arXiv concurrently. Restrict it with `sources`. Built-in `paper_search` defaults to OpenAlex, arXiv, Semantic Scholar and Europe PMC, trying Crossref once if every default source fails. Explicit lists never expand. Some indexes share a provider.
- Web search uses [Wiby](https://wiby.me/) for independent static sites or Wikipedia when requested. Coverage is limited. Static reading stops at login and verification gates. Check dynamic pages in a browser. Use only public terms. Filters cover a subset of sensitive formats.
- Skills describe procedures and suggest available tools. Review an external connector in Settings, select it for one research turn in the chat menu and approve the requested operation. Reselect after sending or switching projects, chats or models.
- Set `SCIAUTO_USE_SYSTEM_PROXY=1` in the relevant process to use its proxy settings and exclusions for both search paths, or `0` for direct requests. When unset, native reads retain system proxies and built-in paper queries default to direct access. Native proxying requires HTTP CONNECT to the validated public IP. Docker containers have separate network settings.

**Adding providers.** Manage accounts, regions, credentials and model mappings in CC Switch. SCIAuto reads the active aggregate catalog, keeps the upstream model IDs and dispatches by app and protocol. Re-detect and select again when a member alias moves to another account. Unknown or conflicting protocol declarations are skipped with a warning. New application protocols still require an adapter.

**Direct connection.** Add a direct channel under model settings and supply its service URL. The default is OpenAI-compatible Chat Completions. Select Responses, Anthropic Messages, Gemini GenerateContent or Ollama when required. For Chat, Responses and Messages, you can paste the full operation URL. For example, `http://127.0.0.1:8000/v1` and `http://127.0.0.1:8000/v1/chat/completions` target the same Chat service. Chat and Responses accept an empty key on local loopback. Use the appropriate credentials for external services.

If the service has no catalog, enter a model ID manually. Both Chat and Responses accept `deployment=returned-model-id` when the names differ. Confirm manual entries with an actual conversation. Existing direct connections and Harness records remain manageable. New connections are organized by protocol.

**Missing models**　Re-add missing secondary members in the corresponding aggregation settings. For the official default, check Codex sign-in, version and default proxy address. For a connection failure, check the listener and port. Environments without the host's live state require a catalog with recognizable aggregation IDs.

Discovery reads the catalog without sending a test message. SCIAuto does not install CC Switch, change its settings, import provider keys or use login tokens. Failed aggregate requests are never retried on another provider.

**Reasoning effort.** In the composer, open session options. Available levels depend on the catalog declaration and the request format. Default lets the service decide. Some older models have no declaration and show an unverified compatibility notice. Switching to an incompatible route resets the selection to default. Refresh and choose again if the catalog changes before dispatch.

**Direct budgets and usage.** In model settings, edit a direct provider to set USD prices per million input and output tokens. Rates apply to every model in that provider. Use separate providers for different rates. Built-in estimates are available for some families. CC Switch usage is grouped by application, provider and requested model. Missing amounts appear separately. CC Switch manages its own aggregate budgets.

With a daily or monthly limit, the direct gateway reserves an estimate using serialized text size, output ceiling and rates. Concurrent agents share the ledger. Budget periods use UTC. Requests with unpriced attachments, missing rates or no output ceiling stop before dispatch. Explicit refusals release the hold. Timeouts and missing usage can retain a hold for the rest of the budget period. Check the provider's billing records before retrying. The local estimate can differ from the bill.

**R tools.** Ask for a paired analysis in R or a ggplot2 chart to load `sciauto_run_r` on demand. Discovery reports prerequisites. Execution requires project permission and an available project science sandbox or Docker R image.

**Reviewed scripts and recomputation.** Checkpointed Python and R steps show the execution route and per-attempt timeout before approval. Changes invalidate approval. Selective recomputation runs eligible local Python steps and file reads in temporary copies after confirmation. Review R, project sandbox and staged Docker outputs in their original environments. For ordinary scripts in a synchronized SSH copy, refresh files after a lost reply. A missing or mismatched receipt blocks another submission on that copy.

**Figures and papers.** Compare additional figures in batches against verified archived data while their original versions still match. These extra previews are read-only. Multiple sources for an attachment require manual review. Sample matching preserves original identifiers and stops when a recognized unit column changes. File adoption, figure updates and saving a compiled manuscript each require separate confirmation.

**Long conversations.** Opening a chat loads its history. Running goals and tool approvals can refresh independently. List or authorization changes trigger a fresh snapshot of the affected state. ChatGPT Official can reuse identical attachment passages with an unambiguous source. Changed, failed or uncertain reads keep the original output.

**Reading skills on demand.** Call `sciauto_activate_skill` with `slug` and `outline=true` to list headings. Select a unique heading by title, or send its number (e.g. `section="#2"`) with the outline's `sourceSha256`. A missing or ambiguous heading returns an error and the outline. Send only `slug` for the full instructions. Reading instructions grants no MCP or other tool permissions.

**Memory sources.** With project auto-recall enabled, a unique title can match an authorized note version. The conversation shows the selection method and current consent status. “Do not use memory” skips automatic retrieval and SCIAutoMemory ranking for that turn. Remove any explicit `@memory:` references separately. SCIAutoMemory stays off by default.

**Research teams.** A request to review statistics and literature can suggest a division of work. A suggestion alone does not start subagents. Select assignments or explicitly request parallel work, subject to permissions. Usage per delivery includes metered failed attempts. A delivered result still needs scientific review. Check for missing usage or prices before comparing costs.

</details>

## Installation

| Download | When to use it |
| --- | --- |
| **[Windows x64 offline installer](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-offline.exe)** | Recommended for first use. Includes Python 3.13.17. |
| [Windows x64 lightweight installer](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64.exe) | Select an existing Python 3.11+ interpreter. If none is available, choose **Download and configure** to fetch one. |
| [Windows x64 offline portable ZIP](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-offline-quick.zip) | Includes Python. Extract to an empty folder and run `SCIAuto/SCIAuto.exe`. |
| [Windows x64 lightweight portable ZIP](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-quick.zip) | Use Python 3.11+ or download it during setup. Extract and run `SCIAuto/SCIAuto.exe`. |
| [Debian / Ubuntu amd64](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r2/sciauto_1.0.0_amd64.deb) | Requires Python 3.11+ and venv. |

**[Windows v1.0.0-r20](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r20)** requires WebView2. The offline package includes Python for local setup without internet access. It **does not include Docker images**. The first container build usually requires a connection. Cloud models and online searches still need a connection. [Verify the Windows files](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SHA256SUMS)

**Connecting over SSH?** Windows r7 removed Slurm integration. Existing jobs never turn into SSH commands automatically. In Hosts, add a host and paste a login command such as `ssh -p 22022 user@vm.example.org`, a URI such as `ssh://user@[2001:db8::2]:22022`, or a single OpenSSH Host block. Fill the form, review the fields, choose an alias and save. Parsing never runs a command or loads your SSH config. Keep passwords, keys and tokens out of this field.

- Supported options are `-p`, `-l`, one `-J` hop and `-i ~/.ssh/cloud.pem`. Host blocks accept Host, HostName, User, Port, ProxyJump and IdentityFile. With IdentityFile you can keep `IdentitiesOnly yes`. Remove extra options and remote commands. Use a session password, an SSH agent, default keys or a key filename. Windows local mode supports password sign-in without Git.
- If the cloud address or port changes, edit the existing host. Save your work first. Saving the profile disconnects its terminals and remote desktop sessions. Authenticate again and verify the remote copy before submitting work.
- Verify the host fingerprint first. A jump host needs noninteractive authentication. OpenSSH must already trust both endpoints in the runtime running SCIAuto. The app never scans a private endpoint directly through another route. Docker can only use SSH credentials and host records visible inside the container. No personal host directory is mounted automatically.
- The login terminal works without a project transfer. Project operations require a standalone Unix-like host with command execution, a writable home directory and Python 3 via `python3` or `python`. R scripts also require Rscript. For interrupted batch scripts, [review the checkpoint and confirm resumption](docs/program-checkpoints.md#在远程工作站或云主机上续算). Earlier scheduled jobs are no longer submitted or cancelled from the workbench. Existing artifacts and history are preserved.

**Using an Apple Silicon Mac?** [Get the preview and installation guide](release/desktop/MACOS.md#apple-silicon-preview). The DMG includes Python. Drag SCIAuto into Applications to install it. Preview builds are available through GitHub Actions and have yet to be notarized by Apple, so macOS may block them.

**Update.** On a per-user Windows EXE installation with the default application and state paths, select **Update** (更新) to check for and install a newer release. To check without installing, use **Settings → About and updates → Check for updates**. Local Python mode supports one-click updates from R19. Docker mode requires the R20 or later desktop app, a compatible workbench image and a target installer that supports the same handoff. Upgrade portable ZIPs, MSI installations, custom paths and custom container configurations manually.

Save drafts, finish jobs, close terminal sessions and pause scheduled runs first. In Docker mode, keep Docker Desktop and the workbench running. The desktop app checks the release and verifies the offline EXE. The installer keeps the previous images and configuration, builds changed components as needed and restarts services with the original volumes. Image builds may require network access. After the workbench reopens, check the version, components and projects. An installer launch message alone cannot confirm success.

**Docker recovery.** If startup checks fail, the installer tries to restore the previous application, images and settings. If it cannot verify the Docker engine, original volumes or shutdown of the new services, keep all volumes, images and recovery records intact. Restoring the application cannot undo data changes or safely downgrade incompatible data formats.

**Manual upgrades and rollback.** Stop the service from the tray and exit normally. Back up projects, provider settings and `desktop.env`. Protect memory volumes separately. Check SHA256SUMS for the chosen revision before installing. Extract portable ZIPs into fresh directories. For rollback, keep the trusted original installer and pre-upgrade backup and save new work separately. The [R13 source tag](https://github.com/Frrrrred/SCIAuto/tree/v1.0.0-r13) is for reference only.

**Uninstall on Windows.** These options apply only to per-user EXE installations. Save your work and wait for jobs to finish. The uninstaller won’t stop the service or close the tray app for you. Do both before choosing **Settings → Apps → Installed apps → SCIAuto → Uninstall**. Older MSI installations and portable ZIPs retain their separate removal procedures.

- **Uninstall the app only** is the default. It preserves your data and changes.
- **Prepare for reinstallation** records a rebuild request only if the saved local Python configuration is valid. After reinstalling, confirm the request during setup to create a new environment. The previous environment stays in place.
- **Custom** lets you choose independently whether to clear recognized caches, remove startup logs or request an environment rebuild.

All three options preserve projects, credentials, Docker volumes, the current Python environment and files you edited. Custom cleanup can also remove verified retired environments and older component staging files. The Start menu entry **SCIAuto 迁移与空间** offers a space report and offline backup, verification and restore for eligible single-owner projects. Keep the unencrypted snapshot private and store its receipt separately. Restore always creates a new directory.

When changing Windows accounts or computers, choose **跨用户交接** to transfer eligible text files and basic Q&A into a new project. Send the receipt over a separate trusted channel. Review all plaintext for sensitive content before sharing. Use the science component manager to export a dependency list and recreate a candidate from matching offline wheels. To repair a per-user installation, reopen the exact installer you originally used and review missing files before confirming. See the [Windows guide](docs/portable-desktop.md) for limits.

**Reinstalling?** If you kept an edited Docker configuration in `desktop.env`, choose **Yes** to reuse it only if you trust its source. **No** stops the installation and keeps the file intact.

To reuse the settings during an unattended reinstall, run the Windows installer once with `--export-desktop-env-approval=<absolute-path>`. Choose a new local file outside the installation folder. Confirmation exports the approval without installing anything. Run the installer again under the same Windows account with `--quiet --keep-desktop-env-approval=<absolute-path>`. The installer checks the file at the original location and stops if its contents have changed. Approve the updated settings before retrying. Keep the approval file private. It contains no copy of the settings. Existing scripts can still use the legacy option.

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

On Windows, choose **Install Docker Desktop** and follow the license and WSL 2 prompts. Start the local Linux container engine and select **Docker containers** in **Configure SCIAuto Environment**. Normal setup reuses verified images. To rebuild, finish active tasks, back up your projects and choose **Build all four images from scratch** in the wizard. You can also open the wizard from **Settings → Environment → Build images from scratch**.

The clean build downloads base layers and dependencies, then builds the workbench, literature tools, science runner and typesetter locally. You can download SCIAutoMemory separately or build it during a full rebuild. Both options leave startup and activation to you. For offline installation, transfer a [matching research environment bundle](docs/docker-reproduction.md) and the optional memory image separately.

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
