"""Isolated subprocess worker for safe PDF section extraction (`python -I -m workbench._pdf_section_worker`).

Reads raw PDF bytes from stdin (never opening arbitrary filesystem paths inside the parser),
enforces decompression caps against PDF bombs, and outputs structured JSON sections to stdout.
"""
from __future__ import annotations

import io
import json
import re
import sys

MAX_PDF_BYTES = 20 * 1024 * 1024
HEADING_RE = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*|[IVX]+)\.?\s+)?"
    r"(abstract|introduction|background|related\s+work|preliminaries|method|methods|methodology|"
    r"experimental\s+setup|experiments|results|results\s+and\s+discussion|discussion|"
    r"limitations|conclusion|conclusions|acknowledg(?:e)?ments|references|appendix)\s*$",
    re.I,
)


def _fallback_extract_pages(raw: bytes) -> list[str]:
    text_chunks: list[str] = []
    for m in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", raw):
        s = m.group(1).replace(rb"\(", b"(").replace(rb"\)", b")").replace(rb"\\", b"\\")
        text_chunks.append(s.decode("latin-1", errors="replace"))
    return ["\n".join(text_chunks)] if text_chunks else [""]


def extract_from_bytes(raw: bytes, *, max_pages: int = 35, max_chars: int = 64000, max_sections: int = 40) -> dict:
    if not raw.startswith(b"%PDF-"):
        return {"ok": False, "error": "Not a valid PDF byte stream"}
    if len(raw) > MAX_PDF_BYTES:
        return {"ok": False, "error": "PDF exceeds 20 MiB safety limit"}

    page_texts: list[str] | None = None
    try:
        import pypdf
        import pypdf.filters as _filters

        for attr in ("ZLIB_MAX_OUTPUT_LENGTH", "LZW_MAX_OUTPUT_LENGTH"):
            if hasattr(_filters, attr):
                setattr(_filters, attr, 8 * 1024 * 1024)
        reader = pypdf.PdfReader(io.BytesIO(raw), strict=False)
        total_pages = len(reader.pages)
        cap_pages = min(total_pages, max(1, min(int(max_pages), 100)))
        page_texts = [(reader.pages[i].extract_text() or "") for i in range(cap_pages)]
    except ImportError:
        page_texts = _fallback_extract_pages(raw)
        total_pages = len(page_texts)
        cap_pages = total_pages
    except Exception as exc:
        return {"ok": False, "error": f"PDF parse error: {str(exc)[:180]}"}

    sections: list[dict] = []
    cur = {"heading": "Preamble", "startPage": 1, "endPage": 1, "lines": []}
    used_chars = 0
    truncated = False

    for p_idx in range(cap_pages):
        page_num = p_idx + 1
        txt = page_texts[p_idx]
        for raw_line in txt.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            m = HEADING_RE.match(line)
            if m and len(sections) < max_sections:
                if cur["lines"]:
                    sections.append(
                        {
                            "heading": cur["heading"],
                            "startPage": cur["startPage"],
                            "endPage": cur["endPage"],
                            "text": "\n".join(cur["lines"]),
                        }
                    )
                cur = {"heading": m.group(1).title(), "startPage": page_num, "endPage": page_num, "lines": []}
                continue
            if used_chars + len(line) > max_chars:
                truncated = True
                break
            cur["lines"].append(line)
            cur["endPage"] = page_num
            used_chars += len(line) + 1
        if truncated:
            break

    if cur["lines"]:
        sections.append(
            {
                "heading": cur["heading"],
                "startPage": cur["startPage"],
                "endPage": cur["endPage"],
                "text": "\n".join(cur["lines"]),
            }
        )

    return {
        "ok": True,
        "pageCount": total_pages,
        "scannedPages": cap_pages,
        "truncated": truncated,
        "sections": sections,
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    raw = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    out = extract_from_bytes(
        raw,
        max_pages=int(args.get("max_pages") or 35),
        max_chars=int(args.get("max_chars") or 64000),
        max_sections=int(args.get("max_sections") or 40),
    )
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
