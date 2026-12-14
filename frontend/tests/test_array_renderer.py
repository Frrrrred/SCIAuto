import unittest
from pathlib import Path
import local_array_view
import renderer


class ArrayReadoutTests(unittest.TestCase):
    def test_original_readout_receives_the_source_shape(self):
        original = (renderer.DEFAULT_HOME / "src" / local_array_view.VIEWER).read_bytes()
        result = local_array_view.with_source_index(original)
        self.assertIn(b"sourceIndex(e.shape,n.index(r,s,a)).join(", result)
        self.assertIn(b'from "./sciauto-array-index.js"', result)

    def test_changed_or_ambiguous_readout_refuses_to_build(self):
        for source in (b"no match", b"n.index(r,s,a).join(" * 2):
            with self.assertRaises(ValueError):
                local_array_view.with_source_index(source)
