"""R8 Phase 3 behavioral tests: Persistent Jupyter kernel bridge, raw IEEE-754 Excel precision audit, draw.io editable diagram export, panel box-select redraw, and 8-category scientific studio viewers."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

ROOT = _REPO_PATH
FRONTEND = _FE_PATH
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from workbench import agent_tools, toolpack_router


def _build_precision_xlsx(dest: Path):
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        '</Types>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheets><sheet name="DoseCalibration" sheetId="1" r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></sheets>'
        '</workbook>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0"/></numFmts>'
        '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="164" applyNumberFormat="1"/></cellXfs>'
        '</styleSheet>'
    )
    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="2" uniqueCount="2">'
        '<si><t>Sample</t></si><si><t>DoseRatio</t></si></sst>'
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2"><v>0.180000370370367</v></c>'
        '<c r="B2" s="1"><f>A2/3</f><v>0.060000123456789</v></c></row>'
        '</sheetData></worksheet>'
    )
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/styles.xml", styles)
        zf.writestr("xl/sharedStrings.xml", shared)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)


def _build_mrc_volume(dest: Path, nx=8, ny=8, nz=6):
    header = bytearray(1024)
    count = nx * ny * nz
    vals = [round(12.5 * i / max(1, count - 1), 5) for i in range(count)]
    struct.pack_into("<10i", header, 0, nx, ny, nz, 2, 0, 0, 0, nx, ny, nz)
    struct.pack_into("<6f", header, 40, nx * 1.25, ny * 1.25, nz * 1.25, 90.0, 90.0, 90.0)
    struct.pack_into("<3i", header, 64, 1, 2, 3)
    struct.pack_into("<3f", header, 76, min(vals), max(vals), sum(vals) / len(vals))
    header[208:212] = b"MAP "
    header[212:216] = b"\x44\x44\x00\x00"
    dest.write_bytes(bytes(header) + struct.pack(f"<{count}f", *vals))


def _build_npy_file(dest: Path, shape=(4, 6, 4)):
    total = 1
    for dim in shape:
        total *= dim
    hdr_dict = f"{{'descr': '<f8', 'fortran_order': False, 'shape': {shape!r}, }}"
    raw_hdr = hdr_dict.encode("latin1")
    pad_len = (64 - ((10 + len(raw_hdr) + 1) % 64)) % 64
    padded = raw_hdr + (b" " * pad_len) + b"\n"
    prefix = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(padded)) + padded
    payload = struct.pack(f"<{total}d", *[float(i) for i in range(total)])
    dest.write_bytes(prefix + payload)


class TestR8DeepScience(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.workdir = self.tmp / "science_proj"
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.ctx = agent_tools.ToolContext(project_path=self.workdir, chat_id="chat_sci", job_id="3" * 32)

    def tearDown(self):
        try:
            from workbench import science_precision
            science_precision.shutdown_persistent_kernels()
        except Exception:
            pass

    def test_persistent_notebook_kernel_shares_variables_and_widget_state_across_turns(self):
        offered = toolpack_router.offered_tools(prompt="使用持久内核和 widget 分析电镜数据", options={"mode": "research"})
        offered_names = {t["name"] for t in offered}
        self.assertIn("sciauto_persistent_notebook_cell", offered_names)
        self.assertIn("sciauto_inspect_table_precision", offered_names)
        self.assertIn("sciauto_drawio_diagram", offered_names)

        r1 = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_persistent_notebook_cell",
                {
                    "notebook_path": "live_stem.ipynb",
                    "code": "shared_dose = [12.5, 25.0, 37.5]\nprint('INIT_LEN=', len(shared_dose))",
                    "widgets": {"defocus_nm": -45.0},
                },
            )
        )
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(r1["executionCount"], 1)
        self.assertIn("INIT_LEN= 3", r1["stdout"])

        r2 = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_persistent_notebook_cell",
                {
                    "notebook_path": "live_stem.ipynb",
                    "code": "print('MEAN_DOSE=', sum(shared_dose)/len(shared_dose), 'DEFOCUS=', SCIAUTO_WIDGETS.get('defocus_nm'))",
                    "widgets": {"defocus_nm": -60.0},
                },
            )
        )
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(r2["executionCount"], 2)
        self.assertIn("MEAN_DOSE= 25.0", r2["stdout"])
        self.assertIn("DEFOCUS= -60.0", r2["stdout"])
        self.assertTrue((self.workdir / "live_stem.ipynb").is_file())

    def test_excel_ieee754_raw_precision_and_formula_audit_catches_display_rounding(self):
        xlsx_path = self.workdir / "calibration.xlsx"
        _build_precision_xlsx(xlsx_path)
        res = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_inspect_table_precision",
                {"path": "calibration.xlsx"},
            )
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "xlsx-precision")
        cells = res["sheets"][0]["cells"]
        b2 = next(c for c in cells if c["ref"] == "B2")
        self.assertEqual(b2["formula"], "A2/3")
        self.assertAlmostEqual(float(b2["rawValue"]), 0.060000123456789, places=12)
        self.assertEqual(b2["numberFormat"], "0.0")
        self.assertGreaterEqual(len(res["precisionWarnings"]), 1)
        self.assertEqual(res["precisionWarnings"][0]["cell"], "B2")

        # Scientific-notation format 0.00E+00 must NOT false-positive on exact 1.23e-5, and MUST detect rounding on 1.56e-5 with 0.0E+00
        from workbench import science_precision
        disp_exact, eff_exact = science_precision._simulate_excel_display(1.23e-5, "0.00E+00")
        self.assertEqual(disp_exact, "1.23E-05")
        self.assertAlmostEqual(eff_exact, 1.23e-5, places=12)
        disp_round, eff_round = science_precision._simulate_excel_display(1.26e5, "0.0E+00")
        self.assertEqual(disp_round, "1.3E+05")
        self.assertAlmostEqual(eff_round, 1.3e5, places=5)

    def test_drawio_editable_diagram_and_panel_selective_redraw(self):
        diag = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_drawio_diagram",
                {
                    "path": "figures/workflow.drawio",
                    "title": "4D-STEM Reconstruction Pipeline",
                    "nodes": [
                        {"id": "n1", "label": "Raw Diffraction Cube"},
                        {"id": "n2", "label": "Ptychographic Phase Retrieval"},
                        {"id": "n3", "label": "Atomic Potential Map"},
                    ],
                    "edges": [
                        {"source": "n1", "target": "n2", "label": "FFT"},
                        {"source": "n2", "target": "n3", "label": "TV Prior"},
                    ],
                },
            )
        )
        self.assertTrue(diag["ok"], diag)
        self.assertTrue((self.workdir / "figures" / "workflow.drawio").is_file())
        self.assertTrue((self.workdir / "figures" / "workflow.svg").is_file())
        drawio_xml = (self.workdir / "figures" / "workflow.drawio").read_text(encoding="utf-8")
        self.assertIn("<mxGraphModel", drawio_xml)
        self.assertEqual(len(self.ctx.figures), 1)

        svg_src = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">'
            '<g id="panel-a" data-panel="A"><text id="title-a" x="20" y="24">Panel A Raw</text>'
            '<path id="curve-a" d="M20,150 L180,60" stroke="#64748b" stroke-width="2" fill="none"/></g>'
            '<g id="panel-b" data-panel="B"><text id="title-b" x="220" y="24">Panel B Residual</text>'
            '<circle id="pt-b" cx="280" cy="100" r="5" fill="#16a34a"/></g>'
            '</svg>'
        )
        (self.workdir / "figures" / "dual_panel.svg").write_text(svg_src, encoding="utf-8")
        redraw = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_panel_redraw",
                {
                    "path": "figures/dual_panel.svg",
                    "target_id": "panel-a",
                    "box": {"x": 10, "y": 10, "width": 180, "height": 170},
                    "changes": {"stroke": "#dc2626", "label_replace": {"from": "Panel A Raw", "to": "Panel A Denoised"}},
                    "note": "将面板 A 曲线改为高对比红色并更新标题",
                },
            )
        )
        self.assertTrue(redraw["ok"], redraw)
        updated_svg = (self.workdir / "figures" / "dual_panel.svg").read_text(encoding="utf-8")
        self.assertIn("Panel A Denoised", updated_svg)
        self.assertIn("#dc2626", updated_svg)
        self.assertIn("Panel B Residual", updated_svg)
        self.assertIn("#16a34a", updated_svg)

        # Box-only selection inside a Matplotlib-style wrapper <g id="figure_1"> with <path> + translate() MUST NOT leak into sibling panel!
        mpl_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="420pt" height="200pt" viewBox="0 0 420 200">'
            '<g id="figure_1">'
            '<g id="axes_1"><path d="M 20 140 L 160 50" stroke="#334155" fill="none"/></g>'
            '<g id="axes_2" transform="translate(220, 0)"><path d="M 10 150 L 150 40" stroke="#0f766e" fill="none"/></g>'
            '</g></svg>'
        )
        (self.workdir / "figures" / "mpl_panels.svg").write_text(mpl_svg, encoding="utf-8")
        box_only = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_panel_redraw",
                {
                    "path": "figures/mpl_panels.svg",
                    "box": {"x": 225, "y": 20, "width": 170, "height": 150},
                    "changes": {"stroke": "#e11d48"},
                },
            )
        )
        self.assertTrue(box_only["ok"], box_only)
        mpl_after = (self.workdir / "figures" / "mpl_panels.svg").read_text(encoding="utf-8")
        self.assertIn('id="axes_1"><path d="M 20 140 L 160 50" stroke="#334155" fill="none"/></g>', mpl_after, "Unselected sibling panel must stay byte-for-byte untouched!")
        self.assertIn("#e11d48", mpl_after)

    def test_all_eight_scientific_viewer_categories_parse_accurately(self):
        import local_science_studio

        _build_mrc_volume(self.workdir / "cryoem.mrc", nx=8, ny=8, nz=6)
        v_mrc = local_science_studio.inspect_workspace_file(self.workdir, "cryoem.mrc", {"sliceZ": 2})
        self.assertEqual(v_mrc["category"], "volume")
        self.assertEqual(v_mrc["dimensions"], [8, 8, 6])
        self.assertEqual(len(v_mrc["slices"]["xy"]), 8)

        (self.workdir / "water.pdb").write_text(
            "ATOM      1  O   HOH A   1       0.000   0.000   0.000  1.00 10.00           O\n"
            "ATOM      2  H1  HOH A   1       0.957   0.000   0.000  1.00 10.00           H\n"
            "ATOM      3  H2  HOH A   1      -0.240   0.927   0.000  1.00 10.00           H\n"
            "END\n",
            encoding="utf-8",
        )
        v_pdb = local_science_studio.inspect_workspace_file(self.workdir, "water.pdb")
        self.assertEqual(v_pdb["category"], "molecule")
        self.assertEqual(v_pdb["atomCount"], 3)
        self.assertGreaterEqual(len(v_pdb["bonds"]), 2)

        (self.workdir / "scan.ply").write_text(
            "ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
            "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
            "0.0 0.0 0.0 255 0 0\n1.0 2.0 0.5 0 255 0\n2.0 1.0 1.5 0 0 255\n",
            encoding="utf-8",
        )
        v_ply = local_science_studio.inspect_workspace_file(self.workdir, "scan.ply")
        self.assertEqual(v_ply["category"], "point-cloud")
        self.assertEqual(v_ply["vertexCount"], 3)

        (self.workdir / "part.stl").write_text(
            "solid part\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 2 0 0\nvertex 0 3 0\nendloop\nendfacet\nendsolid part\n",
            encoding="utf-8",
        )
        v_stl = local_science_studio.inspect_workspace_file(self.workdir, "part.stl")
        self.assertEqual(v_stl["category"], "mesh")
        self.assertEqual(v_stl["triangleCount"], 1)
        self.assertAlmostEqual(v_stl["surfaceArea"], 3.0, places=5)

        _build_npy_file(self.workdir / "diffraction.npy", shape=(4, 6, 4))
        v_npy = local_science_studio.inspect_workspace_file(self.workdir, "diffraction.npy", {"index": [1]})
        self.assertEqual(v_npy["category"], "array")
        self.assertEqual(v_npy["shape"], [4, 6, 4])

        (self.workdir / "spike.fasta").write_text(">seq1\nACGTACGT\n>seq2\nACGTATGT\n", encoding="utf-8")
        v_fa = local_science_studio.inspect_workspace_file(self.workdir, "spike.fasta")
        self.assertEqual(v_fa["category"], "alignment")
        self.assertEqual(v_fa["sequenceCount"], 2)

        (self.workdir / "clade.nwk").write_text("((Human:0.12,Chimp:0.11)98:0.08,Gorilla:0.19);\n", encoding="utf-8")
        v_nwk = local_science_studio.inspect_workspace_file(self.workdir, "clade.nwk")
        self.assertEqual(v_nwk["category"], "tree")
        self.assertEqual(v_nwk["leafCount"], 3)

        _build_precision_xlsx(self.workdir / "sheet.xlsx")
        v_xlsx = local_science_studio.inspect_workspace_file(self.workdir, "sheet.xlsx")
        self.assertEqual(v_xlsx["category"], "office")
        self.assertGreaterEqual(len(v_xlsx["precisionWarnings"]), 1)

    def test_uploaded_staged_attachment_resolves_to_uploads_path(self):
        import local_science_studio
        import subprocess

        uploads_dir = self.workdir / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        staged_mrc = uploads_dir / "9a9c7510-cryoem_stem_map.mrc"
        _build_mrc_volume(staged_mrc, nx=6, ny=6, nz=4)

        # Bare filename lookup falls back safely to uploads/<sha8>-<name> when root file does not exist
        v_staged = local_science_studio.inspect_workspace_file(self.workdir, "cryoem_stem_map.mrc")
        self.assertEqual(v_staged["category"], "volume")
        self.assertEqual(v_staged["path"], "uploads/9a9c7510-cryoem_stem_map.mrc")
        self.assertEqual(v_staged["dimensions"], [6, 6, 4])

        # Frontend resolveScienceTargetPath extracts stagedPath or 工程内路径 from committed SQLite message file records
        node_check = (
            "import assert from 'node:assert/strict';"
            "import { registerHooks } from 'node:module';"
            "registerHooks({ resolve(s, c, n) {"
            "  if (s === './sciauto-mrc-volume.js') return n('./mrc-volume.mjs', c);"
            "  if (s.includes('jsx-runtime') || s.includes('button-')) {"
            "    return { url: 'data:text/javascript,export const n=()=>({createElement:()=>{}}); export const t=\"Btn\";', shortCircuit: true };"
            "  }"
            "  return n(s, c);"
            "} });"
            "const m = await import('./frontend/ui/science-viewers.js');"
            "assert.equal(typeof m.resolveScienceTargetPath, 'function');"
            "assert.equal(m.resolveScienceTargetPath({ name: 'cryoem_stem_map.mrc', path: 'cryoem_stem_map.mrc', text: '[工程内路径: uploads/9a9c7510-cryoem_stem_map.mrc | 类型: binary]' }), 'uploads/9a9c7510-cryoem_stem_map.mrc');"
            "assert.equal(m.resolveScienceTargetPath({ name: 'cryoem_stem_map.mrc', stagedPath: 'uploads/9a9c7510-cryoem_stem_map.mrc', path: 'cryoem_stem_map.mrc' }), 'uploads/9a9c7510-cryoem_stem_map.mrc');"
            "assert.equal(m.resolveScienceTargetPath({ name: 'cryoem_stem_map.mrc', path: 'data/cryoem_stem_map.mrc', text: '[工程内路径: uploads/old.mrc]' }), 'data/cryoem_stem_map.mrc');"
        )
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", node_check],
            cwd=str(_REPO_PATH),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
