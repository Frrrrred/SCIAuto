import os
import subprocess
from pathlib import Path
from unittest import TestCase,skipUnless
import local_hosts_view
from local_server import WorkbenchHandler
from preview import LocalRenderer


class HostMediaTests(TestCase):
    def test_desktop_accepts_blob_media_and_keeps_other_origins_out(self):
        policy = dict(rule.strip().split(" ",1) for rule in WorkbenchHandler.policy.split(";"))
        self.assertEqual("blob:",policy["media-src"])
        self.assertEqual("'self'",policy["connect-src"])
        self.assertNotIn("media-src",LocalRenderer.policy)

    @skipUnless(os.environ.get("SCIAUTO_TEST_RENDERER"),"requires the pinned restored renderer")
    def test_uses_original_media_types_and_player(self):
        view=Path(os.environ["SCIAUTO_TEST_RENDERER"])/"views/src/assets"
        self.assertEqual({"aac":"audio/aac","flac":"audio/flac","m4a":"audio/mp4","mp3":"audio/mpeg",
                          "oga":"audio/ogg","ogg":"audio/ogg","wav":"audio/wav","mp4":"video/mp4",
                          "mov":"video/quicktime","webm":"video/webm"},local_hosts_view.media_types(view))
        source=local_hosts_view.media_view(view)
        self.assertIn("w-full max-w-md",source)
        self.assertIn("URL.revokeObjectURL",source)
        self.assertNotIn("fetchFileSource",source)
        self.assertNotIn("/* ORIGINAL",source)

    @skipUnless(os.environ.get("SCIAUTO_TEST_RENDERER"),"requires the pinned restored renderer")
    def test_media_extension_uses_the_basename_and_preserves_dotfiles(self):
        view=Path(os.environ["SCIAUTO_TEST_RENDERER"])/"views/src/assets"
        source=local_hosts_view.media_view(view)
        selectors=source[source.index("const types="):source.index("export async function loadMedia")]
        checks="""import assert from 'node:assert/strict';
        assert.equal(mediaType('folder/X.MP3'),'audio/mpeg');
        for(const name of ['.wav','folder/.mp3','folder.mp4/README','no-extension','end.'])
          assert.ok(!mediaType(name), name);"""
        subprocess.run(["node","--input-type=module"],input=selectors+checks,text=True,check=True)
