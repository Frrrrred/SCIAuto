# Third-Party Notices & Open-Source Attribution

**SCIAuto** is released under the permissive, commercial-friendly **[MIT License](LICENSE)**.

All application source code authored for SCIAuto is original MIT-licensed work, accompanied by the verified third-party cryptographic primitive listed in Section 1. Lightweight desktop installers (`Windows x64` `.exe` and `Debian/Ubuntu amd64` `.deb`) ship the pure-Python SCIAuto runtime wheel alongside local environment setup scripts and local Docker build recipes (`workbench`, `science`, `typesetter`, `paper`) rather than pre-built multi-hundred-MB OCI archives; upstream runtime components, fonts, and system packages used when building optional isolated container roles locally are attributed below and indexed in `THIRD_PARTY_SOURCES.json`. No proprietary desktop renderer bundles (`sciauto-renderer-1.1.5`), `AGPL-3.0` source code, or `CC BY-NC*` text/code assets are included.

---

## 1. Embedded Third-Party Source & UI Runtime Components

The Apple Silicon preview includes CPython from [Astral's python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261211). The distribution retains its license files under `SCIAuto.app/Contents/Resources/python/`. The [runtime manifest](release/desktop/python-macos-arm64.json) records the source archive, version, size and SHA-256 digest.

Desktop builds with a populated `desktopTools` manifest include the original [pypdf 5.9.0](https://pypi.org/project/pypdf/5.9.0/) (BSD-3-Clause) and [tzdata 2026.6](https://pypi.org/project/tzdata/2026.6/) (Apache-2.0) wheels under `release/desktop/tools/`. Each archive retains its copyright and license files in `*.dist-info/licenses/`. These packages support offline PDF verification and time-zone conversions.

| Directory / File | Upstream Project | License | Purpose |
| :--- | :--- | :--- | :--- |
| `third_party/hacl/` | CPython / HACL* Verified Cryptographic Library | Apache-2.0 / MIT / PSF-2.0 (full text bundled at `third_party/hacl/CPython-LICENSE`) | Constant-time verified SHA-2 / HMAC / AEAD primitives for frozen worker verification |
| `third_party/webview2/` | Microsoft `Microsoft.Web.WebView2` (`1.0.2903.40`, `net462` Core/WinForms + `win-x64` `WebView2Loader.dll`) | BSD-3-Clause (full text bundled at `third_party/webview2/LICENSE.txt` and reproduced verbatim below) | Standalone Windows native desktop application window hosting Evergreen WebView2 Runtime |
| `frontend/open_shell/fonts/` | Vercel `Geist` Sans (`1.3.1`) & JetBrains `JetBrains Mono` (`2.304`) Variable WOFF2 Fonts | SIL Open Font License 1.1 (`OFL-1.1`, full text bundled at `frontend/open_shell/fonts/OFL-1.1.txt` and reproduced verbatim below) | Offline UI Latin typography (`geist-latin.woff2`) and monospace code typography (`jetbrains-mono-latin.woff2`) |

---

## 2. Optional Local-Build Container & Runtime Ecosystem Components

When a user selects local Docker deployment in the SCIAuto Setup Wizard, isolated Debian 13 (`trixie`) container roles (`workbench`, `science`, `typesetter`, `paper`) are built locally on the user's host without pulling private cloud images. Each locally built container preserves full per-package copyright notices under `/usr/share/doc/<package>/copyright` and Python wheel metadata/licenses under `/usr/local/lib/python3.12/site-packages/*.dist-info/`:

| Component | Upstream | License & Bundled Runtime Terms | Role & Location |
| :--- | :--- | :--- | :--- |
| **CPython** (`3.12`) | Python Software Foundation | PSF-2.0 (`/usr/local/lib/python3.12/LICENSE.txt`) | Base Python runtime across all four container roles |
| **Tectonic** (`0.17.0`) | `tectonic-typesetting/tectonic` | **MIT** (see verbatim notice below); statically links `HarfBuzz` (Old-MIT), `FreeType` (FTL), `ICU` (Unicode-3.0), `Graphite2` (MPL-2.0 / LGPL-2.1+), `libpng` (PNG Reference Library License), `zlib` (Zlib), and TLS/crypto crates (Apache-2.0 / ISC / MIT). Container TeX Live macros/fonts (`LPPL`, `GPL`), `Latin Modern` (GUST Font License), `DejaVu`, and `WenQuanYi` (`GPL-2.0+` with font embedding exception) retain notices under `/usr/share/doc/*/copyright`. | Self-contained TeX engine in `workbench` and `typesetter` |
| **Typst** (`typst==0.15.2`) | `typst/typst` & `messense/typst-py` | Apache-2.0 | Isolated manuscript compiler in `typesetter` |
| **Matplotlib** (`3.10.1`) | Matplotlib Development Team | **PSF-derived** Matplotlib License, plus bundled `DejaVu` fonts (Bitstream Vera / Arev / Public Domain), `STIX` fonts (SIL Open Font License 1.1), `FreeType` (FTL), and `Qhull` permissive notices under `site-packages/matplotlib/` and `.dist-info/licenses/` | Scientific plotting in `science` and `typesetter` |
| **NumPy** (`2.2.6`) & **SciPy** (`1.15.2`) | NumPy & SciPy Developers | **BSD-3-Clause**, plus wheel-bundled `OpenBLAS` (BSD-3-Clause), `PocketFFT`/`SuperLU`/`ARPACK`/`Qhull` permissive notices, GCC Runtime Library Exception, and `libgfortran` / `libquadmath` (`LGPL-2.1+`) shared libraries under `numpy.libs/`, `scipy.libs/`, and `.dist-info/licenses/` | Numerical & statistical computing in `science` and `typesetter` |
| **Pandas** (`2.2.3`), **SymPy** (`1.14.0`), **pypdf** (`5.4.0`) | Scientific Python Ecosystem | BSD-3-Clause (`site-packages/*.dist-info/`) | Tabular analysis, symbolic math, and PDF verification |
| **Debian 13 System Packages & R Runtime** (`r-base 4.5.0-3`, `bash 5.2.37-2`, `gcc-14`/`libgfortran5 14.2.0-19`, etc.) | Debian Project & Upstream Authors | Respective upstream licenses (`GPL-2.0+`, `GPL-3.0+`, `LGPL-2.1+`, `BSD`, `MIT`, `Apache-2.0`, etc.; invoked solely as isolated OS processes/system libraries, never linked into SCIAuto MIT code). Full copyright files reside at `/usr/share/doc/*/copyright`; exact binary-to-source mappings (348 binary packages to 275 source package versions) and corresponding source retrieval instructions are provided in `THIRD_PARTY_SOURCES.json`. | Base OS & statistical runtime across the four isolated OCI roles |
| `Xenova/bge-small-zh-v1.5` | BAAI / Xenova ONNX | MIT | Optional user-supplied semantic memory weights (`workbench/memory_weights/source.json`; defaults to local character-trigram cosine when absent) |
| **SCIAutoMemory** · Hindsight API and control plane 1.1.0 | [Vectorize AI](https://github.com/vectorize-io/hindsight/tree/v1.1.0) | MIT | Optional [separate image](docs/hindsight-local.md). SCIAuto packages a local service and modifies console labels. The installer does not bundle model weights, account data or images. |
| BGE Small English v1.5 | [BAAI](https://huggingface.co/BAAI/bge-small-en-v1.5) | MIT | SCIAutoMemory offline embedding weights |
| MS MARCO MiniLM L6 v2 | [cross-encoder](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2) | Apache-2.0 | SCIAutoMemory offline reranking weights |

### Tectonic `0.17.0` MIT License Notice

> Copyright (c) 2016-2024 the Tectonic Project contributors.
> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.

### `Microsoft.Web.WebView2` (`1.0.2903.40`) BSD-3-Clause License Notice

> Copyright (C) Microsoft Corporation. All rights reserved.
>
> Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:
> - Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
> - Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
> - The name of Microsoft Corporation, or the names of its contributors may not be used to endorse or promote products derived from this software without specific prior written permission.
>
> THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

### `Geist` Sans (`1.3.1`) & `JetBrains Mono` (`2.304`) — SIL OPEN FONT LICENSE Version 1.1

> Copyright (c) 2023 Vercel, Inc. (Geist Sans Variable Font)
> Copyright (c) 2020 JetBrains s.r.o. (JetBrains Mono Variable Font)
>
> This Font Software is licensed under the SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007 (`https://openfontlicense.org`). Permission is hereby granted, free of charge, to any person obtaining a copy of the Font Software, to use, study, copy, merge, embed, modify, redistribute, and sell modified and unmodified copies of the Font Software, subject to the conditions of the SIL Open Font License 1.1: (1) Neither the Font Software nor any of its individual components, in Original or Modified Versions, may be sold by itself; (2) Original or Modified Versions of the Font Software may be bundled, redistributed and/or sold with any software, provided that each copy contains the above copyright notice and this license (full text bundled at `frontend/open_shell/fonts/OFL-1.1.txt`); (3) No Modified Version of the Font Software may use the Reserved Font Name(s) unless explicit written permission is granted by the corresponding Copyright Holder; (4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font Software shall not be used to promote, endorse or advertise any Modified Version, except to acknowledge contribution(s) or with explicit written permission; (5) The Font Software, modified or unmodified, in part or in whole, must be distributed entirely under this license. THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.

---

### Optional OpenSSH client for Windows x64

Windows builds with `SCIAutoOpenSSH.zip` include unmodified `ssh.exe`, `ssh-keyscan.exe`, and
`libcrypto.dll` from [Microsoft Win32-OpenSSH 10.4.0.0p1-Preview](https://github.com/PowerShell/Win32-OpenSSH/releases/tag/10.4.0.0p1-Preview).
The archive and the per-user client directory both contain the upstream `LICENSE.txt` and `NOTICE.txt`
with copyright, redistribution terms and acknowledgments. The SSH server is excluded.

## 3. Permissive Open-Source Architectural & Methodological Acknowledgments (MIT / Apache-2.0)

SCIAuto's harness protocols, 12 original MIT built-in skills (`sciauto/builtin_skills/`), 10 specialist toolpacks, and research MCP server (`workbench/research_mcp_server.py`) incorporate clean-room designs inspired by the following **MIT / Apache-2.0** open-source projects:

- **DeepSeek Harness & `dsh-superagent-prototype`** (`deepseek-ai/deepseek-harness`, `deepseek-ai/dsh-superagent-prototype`, **MIT**): fail-closed session checkpoints, spill policy, dead-CoT leakage taxonomy, and attention-first human decision panels.
- **OpenAGS `paper-search-mcp`** (`openags/paper-search-mcp`, **MIT**): multi-source scholarly search coverage, TTL query caching, verified PDF magic-byte/title checks, and subprocess-isolated PDF section extraction concepts.
- **Feynman** (`Companion-Inc/feynman`, **MIT**, [reviewed revision a9f5f41](https://github.com/Companion-Inc/feynman/blob/a9f5f41cac6030b8b8482d8086538dbbfe275848/LICENSE); independent SCIAuto implementation): `/autoresearch` baseline-locked trial ledger with automatic revert on regression, multi-source citation corroboration, blinded PRISMA screening, and pre-submission provenance release gates.
- **CLI-Anything** (`HKUDS/CLI-Anything`, **Apache-2.0**): `--json` + `--dry-run` + substance-verified scientific CLI wrapper conventions.
- **Magpie** (`yetone/magpie`, **MIT**): single-index progressive `Skill Router`, cache-safe on-demand `find_tools` / `call_tool`, and hand-edit hash immunity for user notes.
- **Everything Claude Code** (`affaan-m/ECC`, **MIT**) & **Superpowers** (`obra/superpowers`, **MIT**): inline plan-canvas review gates, Epoch-bound approval ledgers, 3-fix debugging circuit breakers, and TDD verification gates.
- **TokenEconomizer** (`microsoft/TokenEconomizer`, **MIT**): Prompt-Cache quiet windows, exponential-decay micro-skill promotion, and loop-guard envelopes.
- **Hindsight** (`vectorize-io/hindsight`, **MIT**) & **ai-memory** (`akitaonrails/ai-memory`, **MIT**): evidence-count (`proof_count`) belief consolidation, RRF multi-arm recall, and progressive session briefs.
- **gstack Office Hours** (`garrytan/gstack`, **MIT**) & **Andrej Karpathy Skills** (`multica-ai/andrej-karpathy-skills`, **MIT**): single-question premise gates, diff-cited spec reviews, and surgical minimal-code principles.
- **dsh-context** (`bowenliang123/dsh-context`, **Apache-2.0**, [reviewed revision 5af8eb8](https://github.com/bowenliang123/dsh-context/blob/5af8eb86a9292dad9f4b3067f770d79d2a256eed/LICENSE)) & **Scientify** (`tsingyuai/scientify`, **MIT** per `package.json`, arXiv:2604.12243): category-level token attribution, `Chosen/Rejected/Fallback` route cards, atomic equation-to-code audits, and manuscript release gates.

*(Note: Non-permissive external works studied during research — such as `AGPL-3.0` or `CC BY-NC*` repositories — are strictly excluded under SCIAuto's license firewall; zero source code, schemas, or prompt text from those repositories is copied or distributed in SCIAuto.)*
