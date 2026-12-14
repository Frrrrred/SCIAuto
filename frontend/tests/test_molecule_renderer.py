from pathlib import Path
import os
import unittest
import renderer

class MoleculeSource(unittest.TestCase):
    def test_original_viewer_exposes_runtime_structure_count(self):
        import local_molecule_view
        root=Path(os.environ.get("SCIAUTO_TEST_RENDERER",renderer.DEFAULT_HOME))
        data=(root/"src/assets/MoleculeViewer-CmnpWh9h.js").read_bytes()
        wire=local_molecule_view.with_structure_info(data)
        self.assertIn(b"sciautoStructureInfo",wire)
        self.assertIn(b"current.structures[0]?.cell.obj?.data",wire)
        self.assertIn(b"managers.structure.measurement.addDistance",wire)

    def test_preview_counts_only_visible_bond_endpoints(self):
        from local_science_studio import _parse_molecule
        atoms=[f"ATOM  {i:5d}  C   GLY A   1    {i:8.3f}{0:8.3f}{0:8.3f}  1.00  0.00           C" for i in range(1,602)]
        view=_parse_molecule("\n".join(atoms+["CONECT    1    2  601"]),".pdb")
        self.assertEqual((view["atomCount"],view["bondCount"]),(601,2))
        self.assertEqual((view["preview"]["drawnAtoms"],view["preview"]["drawnBonds"]),(600,1))
        self.assertEqual(view["bonds"],[[0,1]])

    def test_changed_original_view_fails_closed(self):
        import local_molecule_view
        with self.assertRaises(ValueError):local_molecule_view.with_structure_info(b"changed source")
