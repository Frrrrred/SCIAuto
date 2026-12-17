"""Exercise the packaged experiment history on Windows, with offline RPC receipts."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from release.tests.test_workbench_visual import HERE, SIZES, bundle, render


CASES = ("compare", "reference", "blocked", "template")


def capture(output, sizes=SIZES, cases=CASES):
    with tempfile.TemporaryDirectory() as directory:
        site = Path(directory) / "site"
        bundle(site)
        shutil.copyfile(HERE / "c4_probe.mjs", site / "workbench_probe.mjs")
        for case in cases:
            if case not in CASES:
                raise ValueError(case)
            (site / "scenario.mjs").write_text("export default " + json.dumps(case), encoding="utf8")
            dest = output / case
            try:
                result = render(site, dest, sizes)
            except AssertionError as error:
                if error.args and isinstance(error.args[0], bytes):
                    raise AssertionError(error.args[0].decode("utf8", errors="replace")) from None
                raise
            if result != [[w, h, scale, case, 252] for w, h, scale in sizes]:
                raise AssertionError(result)
            pictures = {f"{w}.png":check_image(dest / f"{w}.png", w, h, scale) for w, h, scale in sizes}
            evidence = {"runtime":"WebView2", "rpc":"synthetic", "viewports":result, "sha256":pictures}
            (dest / "receipt.json").write_text(json.dumps(evidence, indent=2), encoding="utf8")
            yield case, result


def check_image(path, width, height, scale):
    data = path.read_bytes()
    header = data[:24]
    if header[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"No valid PNG at {path}")
    size = (int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big"))
    if size != (round(width * scale), round(height * scale)):
        raise AssertionError(f"Unexpected capture size {size} for {path}")
    return sha256(data).hexdigest()


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class ExperimentVisual(unittest.TestCase):
    def test_history_with_long_paths_and_invalidation(self):
        with tempfile.TemporaryDirectory() as directory:
            results = dict(capture(Path(directory), (SIZES[0], SIZES[2])))
            self.assertEqual(tuple(results), CASES)
