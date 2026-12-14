import os
from pathlib import Path
import unittest

import renderer
from local_tree_view import with_tree_folds


class TreeRenderer(unittest.TestCase):
    def test_original_tree_path_scale_and_leaf_titles_remain(self):
        root=Path(os.environ.get("SCIAUTO_TEST_RENDERER",renderer.DEFAULT_HOME))
        viewer=with_tree_folds((root/"src/assets/SequenceViewer-BkuViMGg.js").read_bytes())
        for part in (b"branchMarker(e,t",b"Si(e,t,folds)",b"strokeLinecap:`square`",b'`M${gi} ${22-p}h${S*u}`',b"t.length===null?t.name:"):
            self.assertIn(part,viewer)

    def test_unknown_renderer_is_rejected(self):
        with self.assertRaises(ValueError):
            with_tree_folds(b"other renderer")
