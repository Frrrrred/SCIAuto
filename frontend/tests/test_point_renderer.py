from pathlib import Path
import os
import unittest
import renderer
import local_mesh_view
from local_point_view import with_point_inspector


class PointRenderer(unittest.TestCase):
    def test_connects_to_original_ascii_and_binary_loaders_and_scene(self):
        source = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME)) / "src" / local_mesh_view.VIEWER
        original = local_mesh_view.with_measurements(source.read_bytes())
        result = with_point_inspector(original)
        self.assertIn(b"PointInspector,{root:y.pointRoot,controls:y.scene.controls}", result)
        self.assertIn(b"r=e.pointColors?'float32':n.color.type", result)
        self.assertIn(b"function l(e,t){let n=i(t)", result)
        self.assertIn(b"function m(e,t){let n=i(t)", result)
        for invalid in (b"", original + original, original.replace(b"...Nm(e)", b"changed")):
            with self.assertRaises(ValueError):
                with_point_inspector(invalid)
