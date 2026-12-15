import base64
import io
import json
import unittest
import zipfile
from unittest.mock import patch
import test_data_figures
from workbench import figure_archive as archive


class FigureVersionTests(unittest.TestCase):
    def test_builtin_edits_accept_ordered_changes_and_reject_overlap(self):
        from local_figure_archive import apply_builtin_edits
        base = "本机 图件 v1"
        valid = archive.edit_source(base, "本机 新图件 v2")
        self.assertEqual("本机 新图件 v2", apply_builtin_edits(base, json.dumps(valid)))
        valid["replacements"] = [[0, 2, "a"], [1, 3, "b"]]
        with self.assertRaisesRegex(ValueError, "区间"):
            apply_builtin_edits(base, json.dumps(valid))
    def test_edit_program_reconstructs_the_version(self):
        original = '<svg><text x="1">old</text></svg>'
        changed = '<svg><text x="1" font-size="24">new</text></svg>'
        edits = archive.edit_source(original, changed)
        self.assertEqual(archive.apply_edits(original, edits), changed)
        self.assertEqual(archive.apply_edits(original, archive.edit_source(original, original)), original)
        with self.assertRaises(ValueError):
            archive.apply_edits(original + " ", edits)

    def test_legacy_snapshot_preserves_current_identity(self):
        self.assertEqual(archive.initial_version("a"*32, "b"*32, []), "b"*32)
        old = archive.initial_version("a"*32, "b"*32, ["b"*32])
        self.assertNotEqual(old, "b"*32)
        self.assertEqual(old, archive.initial_version("a"*32, "c"*32, ["b"*32, "c"*32]))


class VersionArchive(unittest.TestCase):
    setUp=test_data_figures.DataFigures.setUp
    render=test_data_figures.DataFigures.render

    def test_native_xlsx_to_editable_archive_does_not_discover_a_container(self):
        from workbench.tests.test_xlsx_precision import workbook
        raw=workbook('<c r="A1" t="str"><v>dose</v></c><c r="B1" t="str"><v>effect</v></c>'+
                     ''.join(f'</row><row><c r="A{i+1}"><v>{i}</v></c><c r="B{i+1}"><v>{2*i+1}</v></c>'
                             for i in (1,2,3)))
        path=self.file.with_suffix(".xlsx")
        path.write_bytes(raw)
        item=next(row for row in self.lib.members(self.key,"")["items"] if row["name"]==path.name)
        with patch("workbench.plot_data.resolve_spss_runtime",side_effect=AssertionError("unexpected container discovery")):
            meta=self.lib.data_fields(self.key,self.chat,item)
            chart=self.lib.data_figure(self.key,self.chat,item,meta["sha256"],"d"*32,
                                       self.spec|{"x":"dose","y":"effect"})
            record=self.lib.science_version(self.key,self.chat,chart["id"],None)
            package=self.lib.figure_package(self.key,self.chat,chart["id"],record["version"])
        self.assertEqual(record["sourceData"]["status"],"current")
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(package["base64"]))) as z:
            self.assertEqual(z.read("original.xlsx"),raw)
            stats=json.loads(z.read("manifest.json"))["analysis"]["statistics"]
            self.assertEqual((stats["n"],stats["slope"],stats["intercept"]),(3,"2","1"))

    def test_chart_status_follows_source_bytes_not_just_its_filename(self):
        image=self.render()["id"]
        def read():
            return self.lib.science_version(self.key,self.chat,image,None)["sourceData"]
        original=self.file.read_bytes()
        live=read()
        self.assertEqual((live["path"],live["sha256"],live["status"]),("test.csv",self.digest,"current"))
        self.assertEqual(live["stats"]["slope"],"2")
        from workbench import file_evidence
        with patch.object(file_evidence,"AUTO_BYTES",len(original)):
            self.assertEqual(read()["status"],"current")
        with patch.object(file_evidence,"AUTO_BYTES",len(original)-1), patch("hashlib.file_digest") as digest:
            self.assertEqual(read()["status"],"deferred")
            digest.assert_not_called()
        self.file.write_bytes(original.replace(b"1",b"9"))
        self.assertEqual(read()["status"],"changed")
        self.file.write_bytes(original)
        self.assertEqual(read()["status"],"current")
        from workbench import hooks
        with patch.object(hooks,"_list_blind_locks_readonly",return_value=["test.csv"]):
            self.assertEqual(read()["status"],"unavailable")

    def test_selected_snapshot_and_package(self):
        image=self.render(method="mean-sd")["id"]
        head=self.lib.vector_image(self.key,image)
        old=head["version"]
        modified=head["svg"].replace("#596b80","#885511")
        self.assertNotEqual(head["svg"],modified)
        new=self.lib.save_vector(self.key,image,old,modified)["version"]
        history=self.lib.science_version(self.key,self.chat,image,new)
        self.assertEqual([dict(version=old,parent=None),dict(version=new,parent=old)],history["versions"])
        self.assertEqual(head["svg"],self.lib.science_version(self.key,self.chat,image,old)["svg"])
        self.file.write_bytes(b"edited original")
        for version,svg in ((old,head["svg"]),(new,modified)):
            with patch("workbench.panel_code.render", side_effect=AssertionError("unexpected container")):
                package=self.lib.figure_package(self.key,self.chat,image,version)
                self.assertEqual(package["sha256"], archive.digest(base64.b64decode(package["base64"])))
                self.assertEqual([package[k] for k in ("project","chat","image","version")],
                                 [self.key,self.chat,image,version])
                replay = self.lib.science_replay(self.key,self.chat,image,version)
            self.assertEqual(archive.digest(svg.encode()), replay["svgSha256"])
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(package["base64"]))) as z:
                manifest=json.loads(z.read("manifest.json"))
                self.assertEqual(version,manifest["version"])
                self.assertFalse(manifest["recovered"])
                self.assertEqual("builtin-science", manifest["environment"]["backend"])
                self.assertEqual(svg.encode(),z.read("figure.svg"))
                self.assertEqual(self.digest,archive.digest(z.read("original.csv")))
                self.assertEqual(set(z.namelist()) - {"manifest.json"}, set(manifest["files"]))
                for filename, expected in manifest["files"].items():
                    self.assertEqual(expected, archive.digest(z.read(filename)))
        with self.assertRaises(KeyError):self.lib.science_version(self.key,self.chat,image,"9"*32)
        with self.assertRaises(KeyError):self.lib.figure_package(self.key,self.lib.new_chat(self.key)["id"],image,old)
        with self.lib.selected(self.key) as (project,lease,_):
            with project.transaction(write=True) as db:
                db.execute("UPDATE plot_edit_sources SET parent='wrong' WHERE version=?",(new,))
        with self.assertRaisesRegex(ValueError,"父版本"):self.lib.science_version(self.key,self.chat,image,new)

    def test_refuse_changed_recomputation(self):
        image=self.render()["id"]
        with patch("workbench.science_plot.calculate",return_value=({}, "wrong")):
            with self.assertRaisesRegex(ValueError,"底图|复算结果"):
                self.lib.figure_package(self.key,self.chat,image,None)

    def test_export_rejects_statistics_disagreeing_with_reproduced_svg(self):
        image=self.render()["id"]
        with self.lib.selected(self.key) as (project,lease,_):
            with project.transaction(write=True) as db:
                db.execute("UPDATE data_figures SET stats=? WHERE id=?",(json.dumps({"slope":"999"}),image))
        with self.assertRaisesRegex(ValueError,"统计"):
            self.lib.figure_package(self.key,self.chat,image,None)

    def test_reject_damaged_archived_program_and_input(self):
        image=self.render()["id"]
        for column,message in (("driver_sha","驱动"),("data_sha","输入")):
            with self.lib.selected(self.key) as (project,lease,_):
                with project.transaction(write=True) as db:
                    prior=db.execute("SELECT "+column+" FROM plot_version_programs WHERE image=?",(image,)).fetchone()[0]
                    db.execute("UPDATE plot_version_programs SET "+column+"='wrong' WHERE image=?",(image,))
            with self.assertRaisesRegex(ValueError,message):self.lib.figure_package(self.key,self.chat,image,None)
            with self.lib.selected(self.key) as (project,lease,_):
                with project.transaction(write=True) as db:
                    db.execute("UPDATE plot_version_programs SET "+column+"=? WHERE image=?",(prior,image))

    def test_archived_driver_revision_uses_fixed_isolated_renderer(self):
        from workbench import panel_code
        image = self.render()["id"]
        with self.lib.selected(self.key) as (project, lease, _):
            with project.transaction(write=True) as db:
                driver = db.execute("SELECT driver FROM plot_version_programs WHERE image=?", (image,)).fetchone()[0]
                previous = "# earlier formatter revision\n" + driver
                db.execute("UPDATE plot_version_programs SET driver=?, driver_sha=? WHERE image=?",
                           (previous, archive.digest(previous.encode()), image))
        head = self.lib.vector_image(self.key, image)
        package = self.lib.figure_package(self.key, self.chat, image, head["version"])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(package["base64"]))) as z:
            env = json.loads(z.read("manifest.json"))["environment"]
            self.assertEqual("isolated-container", env["backend"])
            self.assertEqual(panel_code.IMAGE, env["image"])
            self.assertEqual(panel_code.LIMITS, env["limits"])
            self.assertEqual(previous.encode(), z.read("render.py"))
            self.assertEqual(head["svg"].encode(), z.read("figure.svg"))

    def test_legacy_recovery_and_parent_guard(self):
        image=self.render()["id"]
        head=self.lib.vector_image(self.key,image)
        with self.lib.selected(self.key) as (project,lease,_):
            with project.transaction(write=True) as db:
                db.execute("DELETE FROM plot_version_programs WHERE image=?",(image,))
        old=head["version"]
        new=self.lib.save_vector(self.key,image,old,head["svg"].replace("#2563a5","red"))["version"]
        detail=self.lib.science_version(self.key,self.chat,image,new)
        self.assertTrue(detail["recovered"])
        self.assertEqual(old,detail["parent"])
        self.assertIn("svgSha256",self.lib.science_replay(self.key,self.chat,image,old))
        with self.lib.selected(self.key) as (project,lease,_):
            with project.transaction(write=True) as db:
                db.execute("UPDATE plot_sources SET content=X'31'")
        with self.assertRaisesRegex(ValueError,"原始输入摘要"):self.lib.figure_package(self.key,self.chat,image,new)
