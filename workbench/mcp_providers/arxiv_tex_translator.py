"""Terminology-Locked arXiv LaTeX -> Chinese/Bilingual Translator & Recompiler (`workbench/mcp_providers/arxiv_tex_translator.py`).

Implements PDF #1 §8 (`arXiv .tar.gz` LaTeX source deep-reading & terminology-locked Chinese PDF compilation):
1. Locks all LaTeX structural invariants (`\\cite*{}`, `\\ref{}`, `\\eqref{}`, `\\label{}`, `\\includegraphics`,
   display environments `equation`/`align`, `$$...$$`, `\\[...\\]`, and inline `$...$`) as immutable tokens.
2. Applies deterministic domain terminology glossary (`glossary: dict[str, str]`) + optional model translation pass,
   verifying 100% byte-exact restoration of every locked math/citation/reference invariant!
3. Writes `<stem>_zh.tex` inside the confined workspace directory ready for `ctex` / `xeCJK` PDF compilation.
"""
from __future__ import annotations
import logging

import hashlib
from pathlib import Path
import re
from typing import Callable

_LATEX_INVARIANT_RE = re.compile(
    r"("
    r"\\begin\{(?:equation\*?|align\*?|gather\*?|multline\*?|tikzpicture|lstlisting|verbatim)\}[\s\S]*?\\end\{(?:equation\*?|align\*?|gather\*?|multline\*?|tikzpicture|lstlisting|verbatim)\}"
    r"|\$\$[\s\S]*?\$\$"
    r"|\\\[[\s\S]*?\\\]"
    r"|\$(?:\\.|[^$\\])+\$"
    r"|\\(?:cite[a-zA-Z*]*|ref|eqref|autoref|cref|Cref|label|includegraphics(?:\[[^\]]*\])?|input|include|bibliography|bibliographystyle)\{[^}]*\}"
    r")"
)


def lock_latex_invariants(tex_source: str) -> tuple[str, dict[str, str]]:
    vault: dict[str, str] = {}
    seq = 0

    def _repl(match: re.Match) -> str:
        nonlocal seq
        seq += 1
        tok = f"<<SCIAUTO_TEX_INV_{seq:05d}>>"
        vault[tok] = match.group(0)
        return tok

    masked = _LATEX_INVARIANT_RE.sub(_repl, str(tex_source or ""))
    return masked, vault


def restore_and_verify_invariants(masked_text: str, vault: dict[str, str]) -> tuple[str, bool, list[str]]:
    missing = [tok for tok in vault if tok not in masked_text]
    restored = str(masked_text or "")
    for tok, orig in vault.items():
        restored = restored.replace(tok, orig)
    all_ok = len(missing) == 0 and all(orig in restored for orig in vault.values())
    return restored, all_ok, missing


def translate_arxiv_tex_source(
    workspace_path: Path | None,
    *,
    tex_path: str = "",
    tex_source: str = "",
    glossary: dict[str, str] | None = None,
    request_fn: Callable | None = None,
    write_output: bool = True,
    compile_pdf: bool = False,
) -> dict:
    from workbench import agent_tools

    rel_in = ""
    if workspace_path is not None and tex_path:
        src_file, rel_in = agent_tools.resolve_workspace_path(workspace_path, tex_path)
        if not src_file.is_file():
            return {"ok": False, "error": f"LaTeX source file not found: {rel_in}"}
        raw_tex = src_file.read_text(encoding="utf-8", errors="replace")
    else:
        raw_tex = str(tex_source or "")
    if not raw_tex.strip():
        return {"ok": False, "error": "Empty LaTeX source"}

    masked, vault = lock_latex_invariants(raw_tex)
    terms = dict(glossary or {})
    working = masked

    if callable(request_fn):
        try:
            glossary_str = ", ".join(f"{k} -> {v}" for k, v in terms.items()) or "preserve standard English technical acronyms"
            _r, blocks = request_fn(
                {
                    "max_tokens": 4096,
                    "messages": [
                        {
                            "role": "user",
                            "content": (
                                "Translate the following LaTeX prose into clear academic Chinese while keeping EVERY "
                                "`<<SCIAUTO_TEX_INV_XXXXX>>` token and LaTeX section command (`\\section`, `\\subsection`, etc.) "
                                f"100% verbatim. Terminology lock: {glossary_str}.\n\n{working}"
                            ),
                        }
                    ],
                }
            )
            cand = "".join(b.get("text", "") for b in (blocks or ()) if isinstance(b, dict) and b.get("type") == "text").strip()
            if cand:
                working = cand
        except Exception as _exc:
            logging.getLogger(__name__).debug("optional request_fn translation failed; falling back to deterministic glossary: %s", _exc)
    else:
        # Deterministic terminology-locked pass when running offline/zero-LLM
        for src_term, dst_term in sorted(terms.items(), key=lambda kv: -len(kv[0])):
            if not src_term or src_term == dst_term:
                continue
            working = re.sub(rf"\b{re.escape(src_term)}\b", f"{dst_term}（{src_term}）", working, flags=re.I)

    restored, invariants_ok, missing = restore_and_verify_invariants(working, vault)
    if not invariants_ok:
        # Fail-safe rollback to deterministic glossary replacement on original masked text so math/citations NEVER corrupt!
        fallback = masked
        for src_term, dst_term in sorted(terms.items(), key=lambda kv: -len(kv[0])):
            if src_term and src_term != dst_term:
                fallback = re.sub(rf"\b{re.escape(src_term)}\b", f"{dst_term}（{src_term}）", fallback, flags=re.I)
        restored, invariants_ok, missing = restore_and_verify_invariants(fallback, vault)

    if not any(pkg in restored for pkg in ("\\usepackage{xeCJK}", "\\usepackage{ctex}", "\\usepackage[UTF8]{ctex}", "\\usepackage{fontspec}")):
        if "\\begin{document}" in restored:
            cjk_preamble = (
                "\\IfFileExists{ctex.sty}{\\usepackage[UTF8]{ctex}}"
                "{\\IfFileExists{fontspec.sty}{\\usepackage{fontspec}"
                "\\IfFontExistsTF{WenQuanYi Micro Hei}{\\setmainfont{WenQuanYi Micro Hei}}{}}{}}"
            )
            restored = restored.replace("\\begin{document}", cjk_preamble + "\n\\begin{document}", 1)

    saved_rel = ""
    if write_output and workspace_path is not None and rel_in:
        p_in = Path(rel_in)
        out_rel = p_in.with_name(f"{p_in.stem}_zh{p_in.suffix}").as_posix()
        out_target, saved_rel = agent_tools.resolve_workspace_path(workspace_path, out_rel)
        out_target.parent.mkdir(parents=True, exist_ok=True)
        out_target.write_text(restored, encoding="utf-8")

    compile_info = None
    if compile_pdf:
        compile_info = _compile_translated_pdf(workspace_path, saved_rel)

    return {
        "ok": True,
        "sourcePath": rel_in,
        "savedPath": saved_rel,
        **({"compile": compile_info} if compile_info is not None else {}),
        "lockedInvariantCount": len(vault),
        "invariantsPreserved": invariants_ok,
        "missingInvariants": missing,
        "sha256": hashlib.sha256(restored.encode("utf-8")).hexdigest(),
        "translatedTex": restored,
    }


def _compile_translated_pdf(workspace_path: Path | None, saved_rel: str) -> dict:
    """Compile the translated `_zh.tex` with XeLaTeX in the `sciauto-typesetter` container and save the PDF beside it.

    Returns an explicit failure (never a silent skip) when there is no saved file or no reachable typesetter.
    """
    import base64

    from workbench import container_rpc

    if workspace_path is None or not saved_rel:
        return {"ok": False, "error": "compile_pdf needs tex_path inside a project (the translation must be saved first)"}
    root = Path(workspace_path).resolve()
    if not container_rpc.can_use_project_sandbox(root, is_typeset=True):
        return {"ok": False, "error": "sciauto-typesetter is not reachable from this process; the .tex was saved but not compiled"}
    res = container_rpc.try_project_sandbox_exec(root, kind="typeset_tex", path=saved_rel, timeout_sec=120)
    if not res or not res.get("ok") or not res.get("pdfBase64"):
        return {"ok": False, "error": "XeLaTeX compilation failed", "log": str((res or {}).get("stderr") or (res or {}).get("stdout") or "")[-2000:]}
    pdf_rel = Path(saved_rel).with_suffix(".pdf").as_posix()
    (root / pdf_rel).write_bytes(base64.b64decode(res["pdfBase64"]))
    return {"ok": True, "pdfPath": pdf_rel, "engine": "sciauto-typesetter-rpc"}
