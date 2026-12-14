"""Compatibility at the real archive publication boundary and generated desktop entry."""
import io
import secrets
import tempfile
import unittest
import zipfile
from pathlib import Path

from release import report_privacy
from workbench.research_contracts import export_evidence_bundle, verify_evidence_bundle


class PublicResearchDocuments(unittest.TestCase):
    def test_regular_links_and_example_headers_roundtrip_unchanged(self):
        text = ('Read http://localhost:43123/#results and http://127.0.0.1:48123/#methods.\n'
                'http://localhost:43123/#materials-and-methods and http://localhost:43123/#Section-2\n'
                'http://localhost:43123/manual.html#handling-missing-observations-in-a-table\n'
                'http://localhost:43123/manual.html#%E7%BB%93%E6%9E%9C and http://localhost:43123/#实验结果\n'
                'http://localhost:43123/manual.html#section-' + 'a' * 35 + '\n'
                'Use the header "Authorization: Bearer YOUR_KEY" or Authorization: Bearer YOUR_API_KEY.\n')
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            original = text.encode()
            (root/'notes.md').write_bytes(original)
            self.assertEqual(report_privacy.redact(text), text)
            bundle = root / export_evidence_bundle(root)['bundlePath']
            self.assertTrue(verify_evidence_bundle(bundle)['ok'])
            with zipfile.ZipFile(bundle) as archive:
                self.assertEqual(archive.read('workspace/notes.md'), original)
            previous = bundle.read_bytes()
            marker = secrets.token_urlsafe(32)
            (root/'notes.md').write_bytes(original + b'\nAuthorization: Bearer ' + marker.encode())
            with self.assertRaises(report_privacy.CredentialDetected):
                export_evidence_bundle(root)
            self.assertEqual(bundle.read_bytes(), previous)
            self.assertFalse(list(bundle.parent.glob('*.partial')))

    def test_placeholders_cross_chunk_edges_in_nested_documents(self):
        for codec in ('utf8', 'utf-16-le', 'utf-16-be'):
            header = 'Authorization: Bearer YOUR_KEY'.encode(codec)
            content = b' ' * (1024*1024 - len(header) + 4) + header + ' '.encode(codec)
            outer = io.BytesIO()
            with zipfile.ZipFile(outer, 'w', zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('instructions.txt', content)
            outer.seek(0)
            with self.subTest(codec=codec):
                report_privacy.check_stream(outer)

    def test_only_complete_examples_and_known_issued_values(self):
        for suffix in ('-variant', '_extra', '.part'):
            with self.assertRaises(report_privacy.CredentialDetected):
                report_privacy.check_bytes(('Authorization: Bearer YOUR_KEY'+suffix).encode())
        from unittest.mock import patch
        # Include previous opaque shapes from an issuer unknown to this process.
        for synthetic in ("Ax3z", "Ax3z"*4, "Ax3z"*12, "Ax3z"*40, "a"*43, "study-" + "a"*37):
            with self.assertRaises(report_privacy.CredentialDetected):
                report_privacy.check_bytes(("http://localhost:43123/#"+synthetic).encode())
        self.enterContext(patch.object(report_privacy, "_issued", set()))
        with patch('secrets.token_urlsafe', return_value='figures'):
            marker = report_privacy.issue_bootstrap()
        self.assertNotIn(marker, report_privacy.redact('http://localhost:43123/#'+marker))
        with self.assertRaises(report_privacy.CredentialDetected):
            report_privacy.check_bytes(('http://localhost:43123/#'+marker).encode())

class DesktopEntry(unittest.TestCase):
    def test_startup_status_is_visible_before_modules_run(self):
        import os
        from html.parser import HTMLParser
        import local_assets
        import renderer

        class InitialStatus(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tag = None
                self.words = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if attrs.get("role") == "status" and "hidden" not in attrs:
                    self.tag = tag

            def handle_endtag(self, tag):
                if tag == self.tag:
                    self.tag = None

            def handle_data(self, data):
                if self.tag:
                    self.words.append(data.strip())

        parser = InitialStatus()
        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if not (home/"module-index.json").is_file():
            self.skipTest("requires the restored local renderer")
        parser.feed(local_assets.product_files(home)["index.html"].decode("utf8"))
        self.assertIn("SCIAuto", " ".join(parser.words))
