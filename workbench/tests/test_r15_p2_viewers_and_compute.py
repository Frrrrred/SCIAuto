"""R15 Phase P2 TDD suite:
1. Streaming >256MiB MRC volumes & NPY arrays via mmap/slice without full-file RAM read.
2. Complex64/128 magnitude/phase array views, PDB altLoc & multi-MODEL conformers, V3000 & multi-SDF, .cif/.mmcif,
   spatial-hash O(N) bonding (>300 atoms), and iterative deep Newick trees (depth > 400).
3. >256-row CSV/XLSX plotting, scientific notation (1.25e-9, 6.626e-34), and >64KiB / >4096-node valid_svg.
4. >32 Notebook cells, >192KiB Notebook PNGs, >768KiB kernel frames, and extended ipywidgets models.
5. >4MiB PDFs, .cls/.sty/.bst/.svg/.eps manuscript packages, draft PDF on undefined citations, venue-aware citation_audit,
   and >60s chunked WAV audio support.
6. Parameterized Slurm jobs (MIXED shared nodes, custom script/GPUs/CPUs/mem/walltime, multi-job history), opt-in ~/.ssh/config,
   8MiB MCP limit, dynamic MCP tools/list + tools/call, and persistent stdio MCP client pooling.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import wave
import zlib

import numpy as np
from scipy.io import savemat

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gpu_slurm
import local_manuscript_package
import local_mcp
import local_mcp_agent_bridge
import local_mcp_stream
import local_science_studio as studio
import local_ssh_transport
import local_vectors
from workbench import (
    array_decode,
    citation_audit,
    csv_figure,
    figure_tables,
    goal_artifacts,
    interactive_book,
    interactive_kernel,
    manuscript_driver,
    notebook_png,
    notebook_widget_channel,
    plot_data,
    science_arrays,
    science_sequences,
    science_volumes,
)


def _write_sparse_mrc(path: Path, nx: int, ny: int, nz: int) -> None:
    """Create a >260 MiB sparse float32 MRC file on disk without allocating 260 MiB in Python RAM."""
    header = bytearray(1024)
    struct.pack_into("<4i", header, 0, nx, ny, nz, 2)  # mode 2 = float32
    struct.pack_into("<3i", header, 28, nx, ny, nz)
    struct.pack_into("<6f", header, 40, float(nx), float(ny), float(nz), 90.0, 90.0, 90.0)
    struct.pack_into("<3i", header, 64, 1, 2, 3)
    header[208:212] = b"MAP "
    header[212:216] = b"\x44\x44\x00\x00"
    total_bytes = nx * ny * nz * 4
    mid_z = nz // 2
    mid_y = ny // 2
    mid_x = nx // 2
    mid_offset = 1024 + ((mid_z * ny + mid_y) * nx + mid_x) * 4
    with path.open("wb") as f:
        f.write(header)
        f.seek(1024 + total_bytes - 1)
        f.write(b"\x00")
        f.seek(mid_offset)
        f.write(struct.pack("<f", 42.5))


def _write_sparse_npy(path: Path, shape: tuple[int, int, int]) -> None:
    """Create a >260 MiB float64 .npy file on disk with a known sentinel value in slice [0]."""
    hdr_dict = f"{{'descr': '<f8', 'fortran_order': False, 'shape': {shape!r}, }}"
    raw_hdr = hdr_dict.encode("latin1")
    pad_len = (64 - ((10 + len(raw_hdr) + 1) % 64)) % 64
    padded = raw_hdr + (b" " * pad_len) + b"\n"
    prefix = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(padded)) + padded
    total_bytes = shape[0] * shape[1] * shape[2] * 8
    with path.open("wb") as f:
        f.write(prefix)
        f.seek(len(prefix) + total_bytes - 1)
        f.write(b"\x00")
        f.seek(len(prefix))
        f.write(struct.pack("<d", 99.75))


class R15P2ViewersAndStructuresTests(unittest.TestCase):
    def test_streaming_large_mrc_and_npy_exceeding_256mib(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            mrc_p = ws / "cryoem_large.mrc"
            # 256 * 256 * 1050 * 4 bytes = ~275.25 MiB > 256 MiB
            _write_sparse_mrc(mrc_p, 256, 256, 1050)
            self.assertGreater(mrc_p.stat().st_size, 260 * 1024 * 1024)
            vol = studio.inspect_workspace_file(ws, "cryoem_large.mrc")
            self.assertTrue(vol["ok"])
            self.assertEqual(vol["dimensions"], [256, 256, 1050])
            self.assertAlmostEqual(vol["selectedValue"], 42.5, places=4)

            npy_p = ws / "field_large.npy"
            # 35 * 1024 * 1024 * 8 bytes = 280 MiB > 256 MiB
            _write_sparse_npy(npy_p, (35, 1024, 1024))
            self.assertGreater(npy_p.stat().st_size, 260 * 1024 * 1024)
            arr = studio.inspect_workspace_file(ws, "field_large.npy", {"index": [0]})
            self.assertTrue(arr["ok"])
            self.assertEqual(arr["shape"], [35, 1024, 1024])
            self.assertAlmostEqual(arr["slice"][0][0], 99.75, places=4)

    def test_complex_arrays_pdb_altloc_models_v3000_cif_and_deep_newick(self):
        # 1. Complex128 NPY & MAT magnitude/phase views
        c_arr = np.array([[3.0 + 4.0j, 0.0 + 1.0j]], dtype=np.complex128)
        buf = io.BytesIO()
        np.save(buf, c_arr)
        c_raw = buf.getvalue()
        mag_view = science_arrays.inspect(c_raw, ".npy", {"complexView": "magnitude"})
        self.assertAlmostEqual(mag_view["slice"][0][0], 5.0, places=5)
        self.assertEqual(mag_view["complexView"], "magnitude")
        phase_view = science_arrays.inspect(c_raw, ".npy", {"complexView": "phase"})
        self.assertAlmostEqual(phase_view["slice"][0][1], np.pi / 2, places=5)

        mat_buf = io.BytesIO()
        savemat(mat_buf, {"phasor": c_arr, "signal": [[1.0, 2.0]]})
        mat_c = science_arrays.inspect(mat_buf.getvalue(), ".mat", {"dataset": "phasor", "complexView": "magnitude"})
        self.assertAlmostEqual(mat_c["slice"][0][0], 5.0, places=5)

        # 2. Multi-MODEL + altLoc A/B PDB
        pdb_txt = "\n".join([
            "MODEL        1",
            "ATOM      1  CA AGLY A   1       1.000   0.000   0.000  0.50 10.00           C",
            "ATOM      2  CA BGLY A   1       9.000   0.000   0.000  0.50 10.00           C",
            "ENDMDL",
            "MODEL        2",
            "ATOM      1  CA AGLY A   1       2.500   0.000   0.000  0.50 10.00           C",
            "ENDMDL",
        ])
        m1_a = studio._parse_molecule(pdb_txt, ".pdb")
        self.assertEqual(m1_a["modelCount"], 2)
        self.assertEqual(m1_a["availableAltLocs"], ["A", "B"])
        self.assertAlmostEqual(m1_a["atoms"][0]["x"], 1.0)
        m1_b = studio._parse_molecule(pdb_txt, ".pdb", {"altLoc": "B", "model": 1})
        self.assertAlmostEqual(m1_b["atoms"][0]["x"], 9.0)
        m2_a = studio._parse_molecule(pdb_txt, ".pdb", {"model": 2})
        self.assertAlmostEqual(m2_a["atoms"][0]["x"], 2.5)

        # 3. V3000 + multi-SDF
        v3000_sdf = "\n".join([
            "Mol1", "  SCIAuto", "",
            "  0  0  0     0  0            999 V3000",
            "M  V30 BEGIN CTAB",
            "M  V30 COUNTS 2 1 0 0 0",
            "M  V30 BEGIN ATOM",
            "M  V30 1 C 0.0 0.0 0.0 0",
            "M  V30 2 O 1.2 0.0 0.0 0",
            "M  V30 END ATOM",
            "M  V30 BEGIN BOND",
            "M  V30 1 2 1 2",
            "M  V30 END BOND",
            "M  V30 END CTAB",
            "M  END",
            "$$$$",
            "Mol2", "  SCIAuto", "",
            "  0  0  0     0  0            999 V3000",
            "M  V30 BEGIN CTAB",
            "M  V30 COUNTS 1 0 0 0 0",
            "M  V30 BEGIN ATOM",
            "M  V30 1 N 5.0 0.0 0.0 0",
            "M  V30 END ATOM",
            "M  V30 END CTAB",
            "M  END",
            "$$$$",
        ])
        sdf0 = studio._parse_molecule(v3000_sdf, ".sdf", {"moleculeIndex": 0})
        self.assertEqual(sdf0["moleculeCount"], 2)
        self.assertEqual(sdf0["atomCount"], 2)
        self.assertEqual(sdf0["bondOrders"], [2])
        sdf1 = studio._parse_molecule(v3000_sdf, ".sdf", {"moleculeIndex": 1})
        self.assertEqual(sdf1["atoms"][0]["element"], "N")

        # 4. mmCIF / CIF support + >300 atoms spatial-hash bonding
        cif_txt = "\n".join([
            "data_test",
            "loop_",
            "_atom_site.group_PDB",
            "_atom_site.id",
            "_atom_site.type_symbol",
            "_atom_site.label_atom_id",
            "_atom_site.label_comp_id",
            "_atom_site.auth_asym_id",
            "_atom_site.Cartn_x",
            "_atom_site.Cartn_y",
            "_atom_site.Cartn_z",
            *[f"ATOM {i} C CA GLY A {i * 1.5:.3f} 0.000 0.000" for i in range(1, 421)],
        ])
        self.assertEqual(studio.detect_scientific_category("structure.cif"), "molecule")
        cif_mol = studio._parse_molecule(cif_txt, ".cif")
        self.assertEqual(cif_mol["atomCount"], 420)
        self.assertEqual(cif_mol["bondCount"], 419)

        # 5. Iterative Newick parser at depth 450 (> 180)
        deep_nwk = "(" * 450 + "Leaf0:0.1" + "".join(f",Leaf{i}:0.1)" for i in range(1, 451)) + ";"
        tree = science_sequences.newick(deep_nwk)
        self.assertEqual(tree["leafCount"], 451)


class R15P2PlotNotebookAndManuscriptTests(unittest.TestCase):
    def test_large_csv_xlsx_plots_scientific_notation_and_large_svg(self):
        # 1. >256 rows (1200 rows) + scientific notation in plot_data & csv_figure
        csv_lines = ["time,signal"] + [f"{i},{1.25e-9 * (i + 1):.6e}" for i in range(1200)]
        csv_bytes = ("\n".join(csv_lines) + "\n").encode("utf-8")
        pd_res = plot_data.read(csv_bytes, "exp.csv", ("time", "signal"), max_rows=50000)
        self.assertEqual(pd_res["rows"], 1200)
        self.assertEqual(len(pd_res["pairs"]), 1200)

        rep_json, (_job, _cap, svg_str) = csv_figure.prepare(
            "a" * 32,
            [{"name": "exp.csv", "text": csv_bytes.decode("utf-8")}],
            {"attachment": "exp.csv", "column": "signal"},
        )
        rep = json.loads(rep_json)
        self.assertEqual(rep["rows"], 1200)

        # 2. Planck-scale physical constants (1e-34) in goal_artifacts
        phys_csv = "group,energy_j\nphoton_a,6.626e-34\nphoton_a,3.313e-34\nphoton_b,1.0e+30\n"
        tbl = goal_artifacts.table(phys_csv, {"group": "group", "value": "energy_j"})
        svg_g = goal_artifacts.chart(tbl)
        self.assertTrue(goal_artifacts.verify(phys_csv, {"group": "group", "value": "energy_j"}, tbl, svg_g)["passed"])

        # 3. >64KiB and >4096-node valid_svg in local_vectors
        circles = "".join(
            f'<circle cx="{i % 500}" cy="{i // 10}" r="2" fill="#2563a5"/>' for i in range(5200)
        )
        big_svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="600" viewBox="0 0 600 600">{circles}</svg>'
        self.assertGreater(len(big_svg.encode("utf-8")), 100 * 1024)
        self.assertEqual(local_vectors.valid_svg(big_svg), big_svg)

    def test_notebook_cells_large_png_and_extended_widgets(self):
        # 1. >32 Notebook cells in interactive_book
        import sqlite3
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        interactive_book.setup(db)
        for rev in range(45):
            interactive_book.modify(db, "add", {"revision": rev, "code": f"x_{rev} = {rev}"})
        final_rev, cells = interactive_book.contents(db)
        self.assertEqual(final_rev, 45)
        self.assertEqual(len(cells), 45)
        db.close()

        # 2. >192KiB PNG in notebook_png
        def _png_chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        w, h = 512, 512
        # Uncompressed random-like scanlines so zlib output exceeds 240 KiB (> 192 KiB)
        rng = np.random.default_rng(42)
        raw_pixels = rng.integers(0, 256, size=(h, 1 + w * 3), dtype=np.uint8)
        raw_pixels[:, 0] = 0
        idat = zlib.compress(raw_pixels.tobytes(), level=0)
        png_bytes = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + _png_chunk(b"IDAT", idat)
            + _png_chunk(b"IEND", b"")
        )
        self.assertGreater(len(png_bytes), 250 * 1024)
        b64_png = base64.b64encode(png_bytes).decode("ascii")
        self.assertEqual(notebook_png.decode_png(b64_png), png_bytes)

        # 3. Extended widget models in notebook_widget_channel
        for kind, state in (
            ("FloatSliderModel", {"value": 0.25, "min": 0.0, "max": 1.0, "step": 0.05, "description": "lr"}),
            ("CheckboxModel", {"value": True, "description": "normalize"}),
            ("IntRangeSliderModel", {"value": [10, 50], "min": 0, "max": 100, "step": 1, "description": "window"}),
            ("SelectMultipleModel", {"index": [0, 2], "_options_labels": ["A", "B", "C"], "description": "arms"}),
            ("TextModel", {"value": "exp_01", "description": "tag"}),
        ):
            self.assertIn(kind, notebook_widget_channel.SUPPORTED)
            cv = notebook_widget_channel.control_view("cid1", "ctrl", {"model_name": kind, "state": state})
            self.assertEqual(cv["type"], kind)

    def test_manuscript_templates_draft_warnings_venue_citation_and_long_audio(self):
        # 1. .cls, .sty, .bst, .svg, .eps allowed in local_manuscript_package
        pkg = local_manuscript_package.normalize(
            {
                "folder": "",
                "entry": "main.tex",
                "files": {
                    "nature.cls": "\\ProvidesClass{nature}\n",
                    "si.sty": "\\ProvidesPackage{si}\n",
                    "naturemag.bst": "ENTRY { author } {} {}\n",
                    "figs/diagram.svg": base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'/>").decode("ascii"),
                    "figs/curve.eps": base64.b64encode(b"%!PS-Adobe-3.0 EPSF-3.0\n").decode("ascii"),
                },
            },
            "tex",
        )
        self.assertIn("nature.cls", pkg["files"])

        # 2. Draft PDF returned with warnings when allowDraftWarnings=True
        with tempfile.TemporaryDirectory() as folder, patch("workbench.manuscript_driver.WORK", Path(folder)):
            (Path(folder) / "main.pdf").write_bytes(b"%PDF-1.4 draft")
            import gzip
            (Path(folder) / "main.synctex.gz").write_bytes(gzip.compress(b"SyncTeX Version:1\nInput:1:./main.tex\n"))
            warn_out = SimpleNamespace(
                returncode=0,
                stdout="LaTeX Warning: Citation 'smith2026' on page 1 undefined on input line 12.\n",
            )
            with patch("workbench.manuscript_driver.call", return_value=warn_out), patch(
                "workbench.manuscript_driver.latex_steps", return_value=[["xelatex"]]
            ):
                res_draft = manuscript_driver.compile_source(
                    {"kind": "tex", "source": "\\documentclass{article}\\begin{document}\\cite{smith2026}\\end{document}", "allowDraftWarnings": True}
                )
            self.assertTrue(res_draft["ok"])
            self.assertTrue(res_draft["pdf"])
            self.assertTrue(res_draft.get("warnings"))

            # >60s (95s) 16kHz mono PCM WAV accepted by read_clip
            wav_buf = io.BytesIO()
            with wave.open(wav_buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * (16000 * 95))
            samples = manuscript_driver.read_clip(base64.b64encode(wav_buf.getvalue()).decode("ascii"))
            self.assertEqual(len(samples), 16000 * 95 * 2)

        # 3. Venue-aware citation_audit (conference paper without volume/issue still verifies!)
        def fake_fetch(_url: str):
            return {
                "message": {
                    "DOI": "10.1145/1234567.1234568",
                    "type": "proceedings-article",
                    "title": ["Attention Is All You Need"],
                    "author": [{"given": "Ashish", "family": "Vaswani"}],
                    "published-print": {"date-parts": [[2017]]},
                    "container-title": ["Advances in Neural Information Processing Systems"],
                    "page": "5998-6008",
                }
            }

        row = citation_audit.verify(
            {
                "key": "vaswani2017",
                "doi": "10.1145/1234567.1234568",
                "title": "Attention Is All You Need",
                "author": "Ashish Vaswani",
                "year": "2017",
                "booktitle": "Advances in Neural Information Processing Systems",
                "pages": "5998-6008",
            },
            fake_fetch,
        )
        self.assertEqual(row["status"], "verified", f"Conference proceedings falsely flagged incomplete: {row}")
        self.assertTrue(
            citation_audit.complete(
                {
                    "ok": True,
                    "fieldAuditVersion": citation_audit.AUDIT_VERSION,
                    "total": 1,
                    "verifiedCount": 1,
                    "flaggedKeys": [],
                    "results": [row],
                }
            )
        )


class R15P2ParameterizedSlurmAndDynamicMcpTests(unittest.TestCase):
    def test_parameterized_slurm_mixed_node_custom_resources_and_ssh_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_slurm(*args):
                if args[0] == "scontrol":
                    return "NodeName=gpu08 State=MIXED CPUAlloc=8 CfgTRES=cpu=64,mem=256G,gres/gpu=8 Gres=gpu:a100:8 Partitions=gpu AllocTRES=cpu=8,gres/gpu=2"
                if args[0] == "sinfo":
                    return "gpu08|gpu*|mix|up"
                if args[0] == "squeue":
                    return "101"
                if args[0] == "sbatch":
                    # Verify parameterized flags were forwarded
                    joined = " ".join(args)
                    assert "--cpus-per-task=8" in joined, joined
                    assert "--mem=32G" in joined, joined
                    assert "--gres=gpu:2" in joined, joined
                    assert "--time=04:00:00" in joined, joined
                    return "8801"
                return ""

            with patch.object(gpu_slurm, "command", side_effect=fake_slurm):
                rec = gpu_slurm.submit(
                    root,
                    {
                        "node": "gpu08",
                        "partition": "gpu",
                        "allowMixed": True,
                        "allowMultiple": True,
                        "gpus": 2,
                        "cpus": 8,
                        "mem": "32G",
                        "walltime": "04:00:00",
                        "script": "#!/bin/bash\nset -eu\npython3 train_ddp.py --epochs 50\n",
                        "sessionScope": "sess_1",
                    },
                )
                self.assertEqual(rec["jobId"], "8801")
                self.assertEqual(rec["idleCheck"]["state"], "MIXED")
                self.assertEqual(rec["resources"], {"gpus": 2, "cpus": 8, "mem": "32G", "walltime": "04:00:00"})

        # Opt-in ~/.ssh/config support in local_ssh_transport.arguments
        with patch("pathlib.Path.is_file", return_value=True):
            argv_default, _ = local_ssh_transport.arguments({"hostName": "cluster.edu", "port": 22, "user": "alice"}, "")
            self.assertIn("none", argv_default)
            argv_cfg, _ = local_ssh_transport.arguments(
                {"hostName": "cluster.edu", "port": 22, "user": "alice", "useSshConfig": True}, ""
            )
            self.assertNotIn("none", argv_cfg)

    def test_dynamic_mcp_tools_list_and_arbitrary_tool_call(self):
        self.assertGreaterEqual(local_mcp.LIMIT, 8 * 1024 * 1024)
        self.assertGreaterEqual(local_mcp_stream.LIMIT, 8 * 1024 * 1024)

        fake_session = MagicMock()

        def fake_exchange(method, params=None, notify=False):
            if method == "initialize":
                return {"protocolVersion": local_mcp.VERSION, "capabilities": {"tools": {}}, "serverInfo": {"name": "chem-mcp", "version": "1.2"}}
            if method == "notifications/initialized":
                return None
            if method == "tools/list":
                return {
                    "tools": [
                        {
                            "name": "dock_ligand",
                            "description": "Dock SMILES against target pocket",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"smiles": {"type": "string"}, "exhaustiveness": {"type": "integer"}},
                                "required": ["smiles"],
                            },
                        }
                    ]
                }
            if method == "tools/call":
                return {"content": [{"type": "text", "text": json.dumps({"affinity_kcal": -9.4, "pose": params["arguments"]["smiles"]})}], "isError": False}
            raise AssertionError(method)

        fake_session.exchange.side_effect = fake_exchange
        detailed = local_mcp.directory(fake_session, include_schemas=True)
        self.assertEqual(detailed["toolSchemas"][0]["name"], "dock_ligand")
        call_res = local_mcp.call_tool_session(fake_session, "dock_ligand", {"smiles": "CCO", "exhaustiveness": 8})
        self.assertFalse(call_res["isError"])
        self.assertIn("-9.4", call_res["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
