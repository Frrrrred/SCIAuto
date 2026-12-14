"""Dynamic remediation regression suite for Stage 4 `engines` (Issues 07 and 08)."""
from __future__ import annotations
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402

import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = _REPO_PATH
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library
import local_laboratory
import local_scan_index as scans
from workbench import column_notebook, plot_data, research_engine, runtime_paths, scan_driver


def _make_cmd_shim(folder: Path, stem: str, py_script: Path) -> Path:
    if os.name == "nt":
        shim = folder / f"{stem}.cmd"
        shim.write_text(
            f'@echo off\r\n"{sys.executable}" -I -B "{py_script}" %*\r\n',
            encoding="utf-8",
        )
        return shim
    shim = folder / stem
    shim.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -I -B "{py_script}" "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return shim


def _minimal_pdf_bytes() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    import io

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class DynamicEnginesTests(unittest.TestCase):
    def test_07_manifest_defaults_do_not_import_release_verifier_and_match_roles(self):
        manifest = runtime_paths.load_image_manifest()
        self.assertEqual(
            manifest["science_notebook"],
            column_notebook.resolve_notebook_runtime()["image"],
        )
        self.assertEqual(
            manifest["manuscript_compiler"],
            research_engine.image_for("compile", {"kind": "typ"}),
        )
        self.assertEqual(
            manifest["tex_links"],
            research_engine.image_for("compile", {"kind": "tex"}),
        )
        self.assertEqual(
            manifest["ocr"],
            research_engine.image_for("ocr", {}),
        )
        col_src = Path(column_notebook.__file__).read_text(encoding="utf-8")
        self.assertNotIn("verify_linux_notebook", col_src)

    def test_07_cli_recorder_tracks_overrides_endpoints_missing_roles_and_provenance(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        log_file = tmp / "cli_calls.jsonl"
        recorder = tmp / "fake_docker.py"
        custom_tex = "sha256:" + ("a1" * 32)
        custom_nb = "sha256:" + ("b2" * 32)
        custom_ocr = "sha256:" + ("c3" * 32)
        cid = "d4" * 32
        recorder.write_text(
            f"""import json, os, pathlib, sys
log = pathlib.Path({str(log_file)!r})
argv = sys.argv[1:]
subcmd = next((a for idx, a in enumerate(argv) if not a.startswith("-") and (idx == 0 or argv[idx - 1] not in ("--host", "-H", "--url"))), "")
stdin_data = sys.stdin.buffer.read().decode("utf-8", errors="replace") if subcmd in ("run", "start") else ""
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": argv, "stdin_len": len(stdin_data)}}) + "\\n")
if "images" in argv:
    print("sciauto-typesetting-font-links:test {custom_tex}")
    print("sciauto-science-python-base:test {custom_nb}")
    sys.exit(0)
if "inspect" in argv and "image" in argv:
    target = argv[-3] if "--format" in argv else argv[-1]
    if target in ({custom_tex!r}, {custom_nb!r}, {custom_ocr!r}):
        print(target)
        sys.exit(0)
    sys.stderr.write("Error: No such image: " + target + "\\n")
    sys.exit(1)
if "create" in argv:
    print({cid!r})
    sys.exit(0)
if "start" in argv:
    book = json.loads(stdin_data)
    book["cells"][0]["execution_count"] = 1
    book["cells"][1]["execution_count"] = 2
    book["cells"][1]["outputs"] = [{{"output_type": "stream", "name": "stdout", "text": ['{{"rows": 2, "sum": "8", "mean": "4", "min": "3", "max": "5"}}\\n']}}]
    book["metadata"]["sciauto"] = {{"kernelExited": True, "python": "3.12.8", "packages": {{}}}}
    print(json.dumps(book))
    sys.exit(0)
if "rm" in argv:
    print({cid!r})
    sys.exit(0)
if "run" in argv:
    payload = json.loads(stdin_data)
    method = payload[0]
    if method == "compile":
        print(json.dumps({{"ok": True, "pdf": "cGRm", "sync": "", "engine": "XeTeX 3.14", "steps": ["xelatex"]}}))
    elif method == "ocr":
        print(json.dumps({{
            "engine": "tesseract 5.5.0",
            "poppler": "pdftoppm version 24.08.0",
            "pillow": "11.0.0",
            "language": "eng+chi_sim",
            "languageModels": {{"eng": "11" * 32, "chi_sim": "22" * 32}},
            "psm": "3",
            "threshold": 75,
            "rasterLimit": 2200,
            "pages": [{{"page": 1, "text": "alpha", "words": [], "review": True, "width": 200, "height": 200}}],
        }}))
    sys.exit(0)
sys.exit(1)
""",
            encoding="utf-8",
        )
        cli_shim = _make_cmd_shim(tmp, "custom-docker", recorder)
        manifest_file = tmp / "custom-images.json"
        manifest_file.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "images": {
                        "science_notebook": custom_nb,
                        "manuscript_compiler": "sha256:" + ("e5" * 32),
                        "tex_links": "sha256:" + ("f6" * 32),
                        "ocr": custom_ocr,
                        "spss_reader": plot_data.IMAGE,
                    },
                }
            ),
            encoding="utf-8",
        )
        env_override = {
            "SCIAUTO_CONTAINER_CLI": f'"{sys.executable}" -I -B "{recorder}"',
            "DOCKER_HOST": "unix:///run/user/1000/docker.sock",
            "SCIAUTO_IMAGES_MANIFEST": str(manifest_file),
            "SCIAUTO_IMAGE_TEX_LINKS": custom_tex,
            "SCIAUTO_DISABLE_HOST_FALLBACK": "1",
        }
        with patch.dict(os.environ, env_override, clear=False):
            # POSIX vs Windows endpoint resolution when SCIAUTO_CONTAINER_CLI is unset
            posix_rt = runtime_paths.resolve_container_cli(
                env={"DOCKER_HOST": ""},
                os_name="posix",
                which_fn=lambda name: "/usr/bin/docker" if name == "docker" else None,
            )
            self.assertEqual(posix_rt["cli"], ["/usr/bin/docker"])
            self.assertEqual(posix_rt["endpoint"], "unix:///var/run/docker.sock")

            win_rt = runtime_paths.resolve_container_cli(
                env={"DOCKER_HOST": ""},
                os_name="nt",
                which_fn=lambda name: r"C:\Docker\docker.exe" if name == "docker" else None,
                pipe_exists_fn=lambda p: "dockerDesktopLinuxEngine" in p,
            )
            self.assertEqual(
                win_rt["cli"],
                [r"C:\Docker\docker.exe", "--host", "npipe:////./pipe/dockerDesktopLinuxEngine"],
            )

            # 1. Compile uses custom CLI + DOCKER_HOST + per-role env override (overriding manifest)
            comp = research_engine.run("compile", {"kind": "tex", "source": "x"})
            self.assertTrue(comp["ok"])
            self.assertEqual(comp["sandbox"]["backend"], "container")
            self.assertEqual(comp["sandbox"]["image"], custom_tex)
            self.assertEqual(comp["sandbox"]["role"], "tex_links")
            self.assertEqual(comp["sandbox"]["endpoint"], "unix:///run/user/1000/docker.sock")
            self.assertIn("SCIAUTO_IMAGE_TEX_LINKS", comp["sandbox"]["imageSource"])

            # 2. Column notebook uses custom CLI + DOCKER_HOST + manifest science_notebook digest across create/start/rm
            summary, nb_raw = column_notebook.prepare(
                [{"name": "a.csv", "text": "x\n3\n5"}],
                {"attachment": "a.csv", "column": "x"},
                lambda: None,
            )
            self.assertEqual(summary["sum"], "8")
            nb_doc = json.loads(nb_raw)
            self.assertEqual(nb_doc["metadata"]["sciauto"]["image"], custom_nb)
            self.assertEqual(nb_doc["metadata"]["sciauto"]["endpoint"], "unix:///run/user/1000/docker.sock")

            # Verify recorded subprocess calls all used custom CLI + configured endpoint + isolation flags
            recorded = [json.loads(line)["argv"] for line in log_file.read_text(encoding="utf-8").splitlines()]
            self.assertGreaterEqual(len(recorded), 4)
            run_call = recorded[0]
            self.assertEqual(run_call[:2], ["--host", "unix:///run/user/1000/docker.sock"])
            self.assertIn("--network", run_call)
            self.assertEqual(run_call[run_call.index("--network") + 1], "none")
            self.assertIn("--read-only", run_call)
            self.assertIn(custom_tex, run_call)

            nb_calls = recorded[1:4]
            self.assertTrue(all(c[:2] == ["--host", "unix:///run/user/1000/docker.sock"] for c in nb_calls))
            self.assertIn(custom_nb, nb_calls[0])

            # 3. Missing role in explicit custom manifest raises explicit error instead of silent fallback
            with self.assertRaisesRegex(ValueError, "speech"):
                research_engine.run("audio", {"clips": []})

        # 4. Real host LaTeX compilation fallback when container CLI is absent and xelatex is installed
        import shutil as _shutil
        if _shutil.which("xelatex"):
            with patch.dict(
                os.environ,
                {
                    "SCIAUTO_CONTAINER_CLI": str(tmp / "missing-container-cli"),
                    "SCIAUTO_DISABLE_HOST_FALLBACK": "0",
                },
                clear=False,
            ):
                real_tex = research_engine.run(
                    "compile",
                    {
                        "kind": "tex",
                        "source": "\\documentclass{article}\n\\begin{document}\nSCIAuto Engine Host Compile\n\\end{document}\n",
                    },
                )
                self.assertTrue(real_tex["ok"], real_tex)
                self.assertTrue(base64.b64decode(real_tex["pdf"]).startswith(b"%PDF-"))
                self.assertEqual(real_tex["sandbox"]["backend"], "host")
                self.assertEqual(real_tex["sandbox"]["role"], "tex_links")

    def test_07_laboratory_probe_runs_typst_in_selected_science_python_and_rejects_mismatched_images(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        fake_py_script = tmp / "fake_python.py"
        marker_file = tmp / "typst_enabled.flag"
        probe_log = tmp / "py_probe.log"
        fake_py_script.write_text(
            f"""import json, pathlib, sys
pathlib.Path({str(probe_log)!r}).write_text("probed", encoding="utf-8")
has_typst = pathlib.Path({str(marker_file)!r}).is_file()
print(json.dumps({{"typst": has_typst, "pyreadstat": False}}))
""",
            encoding="utf-8",
        )
        py_shim = _make_cmd_shim(tmp, "fake-sci-python", fake_py_script)

        fake_cli_script = tmp / "unmatched_docker.py"
        fake_cli_script.write_text(
            'import sys\nif "images" in sys.argv:\n    print("unrelated:tag sha256:' + ("99" * 32) + '")\n',
            encoding="utf-8",
        )
        cli_shim = _make_cmd_shim(tmp, "unmatched-docker", fake_cli_script)

        env_probe = {
            "SCIAUTO_PYTHON": str(py_shim),
            "SCIAUTO_CONTAINER_CLI": str(cli_shim),
            "SCIAUTO_DISABLE_HOST_FALLBACK": "0",
        }
        with patch.dict(os.environ, env_probe, clear=False), patch.object(
            local_laboratory.shutil, "which", side_effect=lambda b: "/usr/bin/xelatex" if b == "xelatex" else None
        ):
            status_without_typst = local_laboratory._probe_runtime()
            self.assertTrue(probe_log.is_file(), "Typst probe must execute selected SCIAUTO_PYTHON")
            self.assertTrue(status_without_typst["dockerReady"])
            self.assertFalse(status_without_typst["texTypstReady"])
            self.assertFalse(status_without_typst["spssReady"])

            marker_file.write_text("1", encoding="utf-8")
            status_with_typst = local_laboratory._probe_runtime()
            self.assertTrue(status_with_typst["texTypstReady"])

    def test_08_ocr_driver_and_scan_index_bind_backend_tools_tessdata_archive_and_stale_guard(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        bin_dir = tmp / "ocr_bin"
        tessdata_dir = tmp / "tessdata"
        bin_dir.mkdir()
        tessdata_dir.mkdir()
        eng_model = tessdata_dir / "eng.traineddata"
        chi_model = tessdata_dir / "chi_sim.traineddata"
        eng_model.write_bytes(b"ENG-MODEL-V1")
        chi_model.write_bytes(b"CHI-MODEL-V1")
        tess_ver_file = tmp / "tess_version.txt"
        tess_ver_file.write_text("tesseract 5.4.1", encoding="utf-8")
        word_file = tmp / "ocr_word.txt"
        word_file.write_text("42.50", encoding="utf-8")

        # Local fake pdftoppm (writes a valid 10x10 PGM image via Pillow) & fake tesseract
        pdftoppm_py = tmp / "fake_pdftoppm.py"
        pdftoppm_py.write_text(
            """import pathlib, sys
from PIL import Image
args = sys.argv[1:]
if "-v" in args or "--version" in args:
    sys.stderr.write("pdftoppm version 24.08.0\\n")
    sys.exit(0)
prefix = pathlib.Path(args[-1])
Image.new("L", (100, 80), color=255).save(prefix.with_suffix(".pgm"))
""",
            encoding="utf-8",
        )
        tesseract_py = tmp / "fake_tesseract.py"
        tesseract_py.write_text(
            f"""import pathlib, sys
args = sys.argv[1:]
ver = pathlib.Path({str(tess_ver_file)!r}).read_text(encoding="utf-8").strip()
word = pathlib.Path({str(word_file)!r}).read_text(encoding="utf-8").strip()
if "--version" in args:
    print(ver)
    sys.exit(0)
if "--list-langs" in args:
    td = {str(tessdata_dir)!r}
    print(f'List of available languages in "{{td}}" (2):')
    print("chi_sim")
    print("eng")
    sys.exit(0)
print("level\\tpage_num\\tblock_num\\tpar_num\\tline_num\\tword_num\\tleft\\ttop\\twidth\\theight\\tconf\\ttext")
print(f"5\\t1\\t1\\t1\\t1\\t1\\t10\\t20\\t30\\t16\\t88.5\\t{{word}}")
""",
            encoding="utf-8",
        )
        _make_cmd_shim(bin_dir, "pdftoppm", pdftoppm_py)
        _make_cmd_shim(bin_dir, "tesseract", tesseract_py)

        # Missing container CLI forces real isolated host fallback through scan_driver.py!
        env_ocr = {
            "SCIAUTO_CONTAINER_CLI": str(tmp / "nonexistent-docker-cli"),
            "SCIAUTO_DISABLE_HOST_FALLBACK": "0",
            "TESSDATA_PREFIX": str(tessdata_dir),
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
        }
        lib = Library(tmp / "home", [])
        proj = lib.create("OCR动态索引")
        pid = proj["id"]
        cid = lib.new_chat(pid)["id"]
        pdf_path = Path(proj["workdir"]) / "scan.pdf"
        pdf_path.write_bytes(_minimal_pdf_bytes())
        item = [m for m in lib.members(pid, "")["items"] if m["name"] == "scan.pdf"][0]

        real_run = research_engine.run
        ocr_calls = []

        def counting_engine(method, args):
            if method == "ocr":
                ocr_calls.append(method)
            return real_run(method, args)

        with patch.dict(os.environ, env_ocr, clear=False), patch(
            "local_research.engine", side_effect=counting_engine
        ):
            # Note: counting_engine wraps real_run; expose real_run marker so live environment probing runs!
            counting_engine.__wrapped__ = real_run
            first = lib.index_paper(pid, cid, item)
            self.assertEqual(first["pages"], 1)
            self.assertEqual(len(ocr_calls), 1)
            self.assertEqual(len(lib.paper_search(pid, cid, "42.50")["hits"]), 1)

            # Same environment -> cache hit, 0 new OCR calls!
            lib.index_paper(pid, cid, item)
            self.assertEqual(len(ocr_calls), 1)

            desk_scans = lib.research_desk(pid, cid, "tex")["scans"]
            self.assertEqual(len(desk_scans), 1)
            self.assertTrue(desk_scans[0]["current"])
            self.assertFalse(desk_scans[0]["needsRebuild"])
            self.assertEqual(desk_scans[0]["runtime"]["backend"], "host")
            self.assertEqual(
                desk_scans[0]["languageModels"]["eng"],
                hashlib.sha256(b"ENG-MODEL-V1").hexdigest(),
            )

            # Mutate language model file -> invalidates cache, rebuilds from original PDF, archives old receipt!
            eng_model.write_bytes(b"ENG-MODEL-V2-UPDATED")
            word_file.write_text("99.75", encoding="utf-8")
            lib.index_paper(pid, cid, item)
            self.assertEqual(len(ocr_calls), 2)
            self.assertEqual(len(lib.paper_search(pid, cid, "99.75")["hits"]), 1)
            self.assertEqual(len(lib.paper_search(pid, cid, "42.50")["hits"]), 0)

            # Mutate legacy receipt to remove runtime backend -> marked needsRebuild and rebuilt on next index
            db_file = Path(proj["workdir"]) / ".sciauto" / "project.sqlite3"
            with closing(sqlite3.connect(db_file)) as db, db:
                cur_at, cur_raw = db.execute("SELECT at, result FROM research_scans").fetchone()
                legacy_payload = json.loads(cur_raw)
                legacy_payload.pop("runtime", None)
                db.execute("UPDATE research_scans SET result=?", (json.dumps(legacy_payload),))

            legacy_state = lib.research_desk(pid, cid, "tex")["scans"][0]
            self.assertFalse(legacy_state["current"])
            self.assertTrue(legacy_state["needsRebuild"])

            word_file.write_text("108.25", encoding="utf-8")
            lib.index_paper(pid, cid, item)
            self.assertEqual(len(ocr_calls), 3)
            self.assertEqual(len(lib.paper_search(pid, cid, "108.25")["hits"]), 1)

            # Stale in-flight job guard: older stale OCR payload cannot overwrite current persisted scan
            with closing(sqlite3.connect(db_file)) as db, db:
                db.row_factory = sqlite3.Row
                before_row = scans.cached(db, first["sha"])
                stale_payload = json.loads(before_row["result"])
                stale_payload["engine"] = "tesseract 4.0.0-stale"
                stale_payload["recipe"] = "stale-recipe"
                stale_payload["pages"][0]["text"] = "STALE_OVERWRITE"
                scans.persist(
                    db,
                    first["sha"],
                    ["STALE_OVERWRITE"],
                    stale_payload,
                    base_at="1999-01-01T00:00:00+00:00",
                )
                after_pages = json.loads(
                    db.execute("SELECT pages FROM research_pdfs WHERE sha=?", (first["sha"],)).fetchone()[0]
                )
                archived_count = db.execute("SELECT COUNT(*) FROM research_scan_archive").fetchone()[0]
            self.assertEqual(after_pages, ["108.25"])
            self.assertGreaterEqual(archived_count, 2)


if __name__ == "__main__":
    unittest.main()
