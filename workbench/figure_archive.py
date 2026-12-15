"""Portable, versioned replay of a scientific SVG and its manual editor changes."""
import base64
import difflib
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path
from uuid import UUID, uuid5
from . import plot_data, science_plot


def digest(data):
    return hashlib.sha256(data).hexdigest()


def initial_version(image, head, edits):
    return uuid5(UUID(image), "legacy initial figure").hex if edits else head


def edit_source(original, edited):
    # Character offsets refer to this exact, regenerated SVG, before any patch.
    changes = [[a, b, edited[c:d]] for tag, a, b, c, d in
               difflib.SequenceMatcher(None, original, edited).get_opcodes() if tag != "equal"]
    return {"baseSha256": digest(original.encode()), "replacements": changes}


def apply_edits(svg, edit):
    if digest(svg.encode()) != edit["baseSha256"]:
        raise ValueError("手工编辑所用的底图不符")
    for start, end, value in reversed(edit["replacements"]):
        svg = svg[:start] + value + svg[end:]
    return svg


def driver(recipe):
    raw = Path(science_plot.__file__).read_bytes()
    if digest(raw) != recipe["codeSha256"]:
        raise ValueError("缺少与原记录一致的科学绘图程序")
    algorithm = raw.decode("utf8").replace("from .plot_data import DataError,MAX_ROWS",
                                          f"DataError=ValueError\nMAX_ROWS={plot_data.MAX_ROWS}")
    from inspect import getsource
    return "\n".join([algorithm, "import hashlib,json,sys,platform", getsource(digest), getsource(apply_edits),
        'job=json.load(sys.stdin); data=job["data"]', '_,svg=calculate(data["pairs"],data["settings"])',
        'print(json.dumps(dict(svg=apply_edits(svg,json.loads(job["source"])),python=platform.python_version())))'])


def encoded_package(manifest, files):
    manifest = dict(manifest, files={name: digest(content) for name, content in files.items()})
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for name, content in files.items():
            bundle.writestr(name, content)
    content = stream.getvalue()
    return {"name": f'SCIAuto-{manifest["image"][:8]}-{manifest["version"][:8]}.figure',
            **{key: manifest[key] for key in ("project", "chat", "image", "version")},
            "sha256": digest(content), "base64": base64.b64encode(content).decode("ascii")}
