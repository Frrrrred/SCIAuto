import os
from pathlib import Path
import unittest

import local_alignment_view as view
import renderer


class AlignmentRenderer(unittest.TestCase):
    def test_original_canvas_and_hover_are_retained(self):
        root = Path(os.environ.get("SCIAUTO_TEST_RENDERER",renderer.DEFAULT_HOME))
        module = view.with_selection((root/"src"/view.VIEWER).read_bytes())
        for part in (b"ref:r,...selection.events", b"selection.overlay", b"selection.details",
                     b"onPointerMove:t=>", b"fillText(", b"export{Oi as SequenceViewer}"):
            self.assertIn(part, module)

    def test_unknown_viewer_fails_closed(self):
        with self.assertRaises(ValueError):
            view.with_selection(b"other edition")
