import os
from pathlib import Path
import unittest
import renderer


class VolumeRenderer(unittest.TestCase):
    def test_ready_view_displays_loaded_header_dimensions(self):
        import local_volume_view as volume
        root=Path(os.environ.get("SCIAUTO_TEST_RENDERER",renderer.DEFAULT_HOME))
        source=(root/"src"/volume.VIEWER).read_bytes()
        result=volume.with_dimensions(source)
        with self.assertRaises(ValueError):
            volume.with_dimensions(source + source)
        self.assertIn(b"r.nv.volumes[0].hdr.dims.slice(1,4)",result)
        self.assertIn("体素维度".encode(),result)
        self.assertIn(b"o.loadFromArrayBuffer(e.slice(0),t)",result)
        self.assertIn(b"o.onLocationChange=",result)

    def test_changed_viewer_is_rejected(self):
        import local_volume_view as volume
        with self.assertRaises(ValueError):
            volume.with_dimensions(b"unrecognized viewer")
