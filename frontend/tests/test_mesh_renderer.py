import os
from pathlib import Path
import unittest

import local_mesh_view as mesh
import renderer


class MeshRenderer(unittest.TestCase):
    def test_patches_the_original_ready_state_and_toolbar(self):
        root = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        original = (root / "src" / mesh.VIEWER).read_bytes()
        result = mesh.with_measurements(original)
        self.assertIn(b"meshSummary(e,t.getSize(new W).toArray())", result)
        self.assertIn("网格测量".encode(), result)
        self.assertIn(b"scene.setSpin", result)
        for invalid in (b"", original + original, original.replace(b"icon:c,label:_?l():s()", b"changed")):
            with self.assertRaises(ValueError):
                mesh.with_measurements(invalid)
