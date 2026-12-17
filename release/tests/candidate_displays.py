"""Run a pinned Windows quick ZIP at all five desktop sizes with the real local backend.

python -B -m release.tests.candidate_displays --archive PACKAGE --sha256 SHA256 --output NEW_DIRECTORY
Add --lineage for C5 evidence and downstream impact checks, including the changed-input stage.
Use --reuse for C5.2 to include those checks and assess the draft without executing it.
Use --variant for C5.3 to add a fifth session running only the approved temporary copy.
Use --snapshot for C5.4 to compare the approved, executed and reopened input and environment evidence.
Use --legacy-c41 only to check a previous package that predates expandable comparisons.
The window comes from the distribution. CSS viewports and DPR are emulated in WebView2.
No OS resolution or system scaling changes are made.
"""
import argparse
import json
import os
from pathlib import Path
import struct

from . import candidate_experiments as runner
from .test_workbench_visual import SIZES
from .webview_probe import compile_probe


def _png_size(path):
    with path.open("rb") as stream:
        header = stream.read(24)
    if len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
        raise AssertionError("Not a PNG screenshot")
    return struct.unpack(">II", header[16:])


def validate_display(captures, phase, viewport):
    ui = phase["ui"]
    if ui["rail"] != 252 or ui["viewport"] != list(viewport):
        raise AssertionError("Unexpected viewport or rail")
    if not ui["steps"] or ui["hitChecks"] != ui["steps"]:
        raise AssertionError("Missing control hit checks")
    width, height, scale = viewport
    expected = (round(width*scale), round(height*scale))
    for name, digest in phase["captures"].items():
        path = captures/name
        if _png_size(path) != expected:
            raise AssertionError(f"Wrong screenshot dimensions for {name}")
        if runner.checksum(path) != digest:
            raise AssertionError(f"Wrong screenshot digest for {name}")


def _case(root, archive, expected, host, size, **checks):
    dest = root/str(size[0])
    dest.mkdir()
    receipt = runner.run(dest, archive, expected, host, viewport=size, **checks)
    for phase in receipt["stages"]:
        validate_display(dest/phase["stage"]/"captures", phase, size)
    return dict(viewport=size, shots=sum(len(p["captures"]) for p in receipt["stages"]),
                controls=sum(len(p["ui"]["hitChecks"]) for p in receipt["stages"]),
                receipt=f"{size[0]}/receipt.json", sha256=runner.checksum(dest/"receipt.json"))


def run(root, archive, expected, *, legacy=False, lineage=False, reuse=False, variant=False, snapshot=False):
    variant = variant or snapshot
    reuse = reuse or variant
    lineage = lineage or reuse
    if legacy and lineage:
        raise ValueError("A legacy C4.1 package has no lineage controls")
    if os.name != "nt":
        raise RuntimeError("Windows WebView2 is required")
    if runner.checksum(archive) != expected:
        raise ValueError("Candidate digest mismatch")
    root.mkdir(parents=True, exist_ok=False)
    host = compile_probe(root, "CandidateWindow")
    cases = []
    for size in SIZES:
        print("WebView2 viewport and DPR", *size, flush=True)
        cases.append(_case(root, archive, expected, host, size, inspect_digests=not legacy, inspect_lineage=lineage,
                           inspect_reuse=reuse, inspect_variant=variant, inspect_snapshot=snapshot))
    report = dict(source="Packaged SCIAuto window, wheel and local HTTP, WebView2 CDP viewport/DPR emulation",
                  packageSha256=expected, driverSha256=runner.checksum(host), expandedDigests=not legacy,
                  lineage=lineage, reuse=reuse, variant=variant, snapshot=snapshot, cases=cases)
    (root/"displays.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--legacy-c41", action="store_true")
    mode.add_argument("--lineage", action="store_true")
    mode.add_argument("--reuse", action="store_true")
    mode.add_argument("--variant", action="store_true")
    mode.add_argument("--snapshot", action="store_true")
    options = parser.parse_args()
    run(options.output.resolve(), options.archive.resolve(strict=True), options.sha256,
        legacy=options.legacy_c41, lineage=options.lineage, reuse=options.reuse,
        variant=options.variant, snapshot=options.snapshot)
