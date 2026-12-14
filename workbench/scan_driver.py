"""Read image-only PDF pages inside the offline OCR container (or isolated host fallback)."""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

LANGUAGE = "eng+chi_sim"
REVIEW_BELOW = 75
MAX_EDGE = 2200
PSM = "3"


def _tool_exe(name: str) -> str:
    return shutil.which(name) or name


def render(pdf, page, directory):
    prefix = directory / "page"
    subprocess.run(
        [
            _tool_exe("pdftoppm"),
            "-f",
            str(page),
            "-l",
            str(page),
            "-singlefile",
            "-cropbox",
            "-scale-to",
            str(MAX_EDGE),
            "-gray",
            str(pdf),
            str(prefix),
        ],
        check=True,
        capture_output=True,
    )
    return prefix.with_suffix(".pgm")


def meaningful(row):
    return row["level"] == "5" and bool(row["text"].strip())


def word(row, start, size):
    x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
    width, height = size
    text = row["text"].strip()
    return dict(
        text=text,
        start=start,
        end=start + len(text),
        confidence=float(row["conf"]),
        box=[x / width, y / height, (x + w) / width, (y + h) / height],
    )


def parse(tsv, size, page):
    words = []
    offset = 0
    for row in filter(meaningful, csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)):
        item = word(row, offset, size)
        words.append(item)
        offset = item["end"] + 1
    text = " ".join(w["text"] for w in words)
    return dict(
        page=page,
        text=text,
        words=words,
        review=not words or min(w["confidence"] for w in words) < REVIEW_BELOW,
    )


def recognize(pdf, number, directory):
    from PIL import Image

    image = render(pdf, number, directory)
    with Image.open(image) as raster:
        size = raster.size
    result = subprocess.run(
        [_tool_exe("tesseract"), str(image), "stdout", "-l", LANGUAGE, "--psm", PSM, "tsv"],
        check=True,
        capture_output=True,
    )
    return parse(result.stdout.decode("utf-8"), size, number) | {"width": size[0], "height": size[1]}


def _first_version_line(cmd: list[str]) -> str:
    resolved = [_tool_exe(cmd[0]), *cmd[1:]] if cmd else cmd
    try:
        proc = subprocess.run(resolved, capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return ""
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()
    for line in combined:
        cleaned = line.strip()
        if cleaned:
            return cleaned[:200]
    return ""


def _locate_tessdata_dirs() -> list[Path]:
    dirs: list[Path] = []
    env_pref = os.environ.get("TESSDATA_PREFIX", "").strip()
    if env_pref:
        p = Path(env_pref)
        dirs.extend([p, p / "tessdata"])
    try:
        proc = subprocess.run([_tool_exe("tesseract"), "--list-langs"], capture_output=True, text=True, timeout=8)
        header = ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()
        for line in header[:3]:
            m = re.search(r'"([^"]+)"', line)
            if m:
                dirs.append(Path(m.group(1)))
    except (OSError, subprocess.SubprocessError):
        pass
    tess_bin = shutil.which("tesseract")
    if tess_bin:
        bp = Path(tess_bin).resolve().parent
        dirs.extend([bp / "tessdata", bp.parent / "share" / "tessdata"])
    dirs.extend(
        [
            Path("/usr/share/tesseract-ocr/5/tessdata"),
            Path("/usr/share/tesseract-ocr/4.00/tessdata"),
            Path("/usr/share/tessdata"),
        ]
    )
    seen: set[Path] = set()
    unique: list[Path] = []
    for cand in dirs:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved not in seen and resolved.is_dir():
            seen.add(resolved)
            unique.append(resolved)
    return unique


_TESSDATA_HASH_CACHE: dict[tuple[str, int, int], str] = {}


def _language_model_digests(language: str) -> dict[str, str]:
    langs = [part.strip() for part in str(language or LANGUAGE).split("+") if part.strip()]
    roots = _locate_tessdata_dirs()
    digests: dict[str, str] = {}
    for lang in langs:
        digest_val = "missing"
        for root in roots:
            fp = root / f"{lang}.traineddata"
            if fp.is_file():
                st = fp.stat()
                ck = (str(fp), st.st_size, st.st_mtime_ns)
                cached = _TESSDATA_HASH_CACHE.get(ck)
                if cached is not None:
                    digest_val = cached
                else:
                    with fp.open("rb") as fh:
                        digest_val = hashlib.file_digest(fh, "sha256").hexdigest()
                    if len(_TESSDATA_HASH_CACHE) >= 64:
                        _TESSDATA_HASH_CACHE.pop(next(iter(_TESSDATA_HASH_CACHE)))
                    _TESSDATA_HASH_CACHE[ck] = digest_val
                break
        digests[lang] = digest_val
    return digests


def probe_ocr_tools(language: str = LANGUAGE) -> dict:
    pillow_ver = ""
    try:
        import PIL

        pillow_ver = str(getattr(PIL, "__version__", "") or "")
    except Exception:
        pillow_ver = ""
    return {
        "tesseract": _first_version_line(["tesseract", "--version"]),
        "poppler": _first_version_line(["pdftoppm", "-v"]),
        "pillow": pillow_ver,
        "language": language,
        "languageModels": _language_model_digests(language),
        "psm": PSM,
        "threshold": REVIEW_BELOW,
        "rasterLimit": MAX_EDGE,
    }


def recognize_all(args, directory):
    pdf = directory / "input.pdf"
    pdf.write_bytes(base64.b64decode(args["data"], validate=True))
    pages = []
    total = 0
    for number in args["pages"]:
        page = recognize(pdf, number, directory)
        total += len(page["words"])
        if total > 25000:
            raise ValueError("OCR 词框超过索引容量，请分册导入")
        pages.append(page)
    tools = probe_ocr_tools(LANGUAGE)
    version = tools["tesseract"] or subprocess.check_output(["tesseract", "--version"], text=True).splitlines()[0]
    return dict(
        engine=version,
        poppler=tools["poppler"],
        pillow=tools["pillow"],
        language=LANGUAGE,
        languageModels=tools["languageModels"],
        psm=PSM,
        threshold=REVIEW_BELOW,
        rasterLimit=MAX_EDGE,
        pages=pages,
    )


if __name__ == "__main__":
    try:
        method, args = json.load(sys.stdin)
        if method == "ocr-probe":
            result = probe_ocr_tools((args or {}).get("language") or LANGUAGE)
        else:
            with tempfile.TemporaryDirectory() as directory:
                result = recognize_all(args, Path(directory))
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        result = {"failure": str(error) if isinstance(error, ValueError) else "扫描页渲染或 OCR 失败"}
    print(json.dumps(result))
