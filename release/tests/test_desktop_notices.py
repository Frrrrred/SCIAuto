"""Verify redistribution notices, HACL license bundling, and Debian Policy §12.5 copyright entry."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from release.desktop import package_unix


class DesktopNoticesTest(unittest.TestCase):
    def test_notice_document_covers_bundled_stacks_and_resolves_hacl_license(self):
        repo = Path(__file__).resolve().parents[2]
        notices = (repo / "THIRD_PARTY_NOTICES.md").read_text("utf-8")
        self.assertIn("third_party/hacl/CPython-LICENSE", notices)
        self.assertTrue((repo / "third_party/hacl/CPython-LICENSE").is_file())
        for expected in (
            "PSF-derived",
            "DejaVu",
            "STIX",
            "OpenBLAS",
            "libquadmath",
            "HarfBuzz",
            "Tectonic",
            "THIRD_PARTY_SOURCES.json",
            "Microsoft.Web.WebView2",
            "Copyright (C) Microsoft Corporation. All rights reserved.",
            "SIL OPEN FONT LICENSE Version 1.1",
        ):
            self.assertIn(expected, notices)
        self.assertTrue((repo / "third_party/webview2/LICENSE.txt").is_file())
        self.assertTrue((repo / "frontend/open_shell/fonts/OFL-1.1.txt").is_file())

    def test_stage_bundles_hacl_license_and_debian_copyright_is_policy_compliant(self):
        repo = Path(__file__).resolve().parents[2]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            (rt / "third_party/hacl").mkdir(parents=True)
            (rt / "LICENSE").write_bytes((repo / "LICENSE").read_bytes())
            (rt / "THIRD_PARTY_NOTICES.md").write_bytes((repo / "THIRD_PARTY_NOTICES.md").read_bytes())
            (rt / "third_party/hacl/CPython-LICENSE").write_bytes(
                (repo / "third_party/hacl/CPython-LICENSE").read_bytes()
            )
            (rt / "runtime.tsv").write_text("", "utf-8")
            (rt / "compose.json").write_text("{}", "utf-8")
            (rt / "workbench.oci.tar").write_bytes(b"tar")
            (rt / "components.json").write_text(
                json.dumps(
                    {
                        "version": "1.0.0",
                        "platform": "linux/amd64",
                        "images": {"workbench": {"archive": "workbench.oci.tar"}},
                    }
                ),
                "utf-8",
            )
            dest = root / "staged"
            ver = package_unix.stage(rt, dest, "amd64")
            self.assertEqual(ver, "1.0.0")
            self.assertEqual(
                (dest / "third_party/hacl/CPython-LICENSE").read_bytes(),
                (repo / "third_party/hacl/CPython-LICENSE").read_bytes(),
            )
            copyright_text = package_unix.debian_copyright(rt)
            self.assertTrue(
                copyright_text.startswith(
                    "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
                )
            )
            self.assertIn("License: MIT", copyright_text)
            self.assertIn("Permission is hereby granted, free of charge", copyright_text)
            self.assertIn("/opt/sciauto/THIRD_PARTY_NOTICES.md", copyright_text)
            self.assertIn("/opt/sciauto/third_party/hacl/CPython-LICENSE", copyright_text)


if __name__ == "__main__":
    unittest.main()
