import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from local_backend import Library
import local_manuscript_package as packages


class TypstManuscript(unittest.TestCase):
    def setUp(self):
        self.library=Library(Path(self.enterContext(TemporaryDirectory())),[])
        project=self.library.create("星图")
        self.folder=Path(project["workdir"])
        self.scope=(project["id"],self.library.new_chat(project["id"])["id"])
        self.package={"folder":"book","entry":"report.typ","files":{"sections/data.typ":"#let n=19","data/values.csv":"19\n"}}

    def save(self,base):
        return self.library.save_draft(*self.scope,"typ",base,{"source":"#include \"sections/data.typ\"","package":self.package})["rev"]

    def test_source_versions_follow_only_selected_inputs(self):
        self.assertEqual(1,self.save(0))
        self.package["files"]["sections/data.typ"]="#let n=37"
        self.assertEqual(2,self.save(1))
        for rev,n in ((1,19),(2,37)):
            with patch("local_research.engine",return_value=dict(ok=True,pdf=str(n),sync="")) as compiler:
                self.library.compile_draft(*self.scope,"typ",rev)
                package=compiler.call_args.args[1]["package"]
                self.assertEqual(("report.typ",f"#let n={n}"),(package["entry"],package["files"]["sections/data.typ"]))
            self.assertEqual(str(n),self.library.saved_build(*self.scope,"typ",rev)["pdf"])
        self.assertEqual(0,self.library.research_desk(*self.scope,"tex")["rev"])

    def test_imported_large_manuscript_saves_and_replays_on_disk(self):
        root = self.folder / "large.typ"
        raw = "x"*70000
        root.write_text(raw, encoding="utf-8")
        item = next(e for e in self.library.members(self.scope[0], "")["items"] if e["name"] == root.name)
        opened = self.library.import_draft(*self.scope, item, "typ")
        changed = raw[:-1]+"z"
        payload = {"source":changed,"workspace":opened["workspace"]}
        rev = opened.get("rev", 0)
        result = self.library.save_draft(*self.scope, "typ", rev, payload)
        self.assertEqual(changed, root.read_text(encoding="utf-8"))
        self.assertEqual(result, self.library.save_draft(*self.scope, "typ", rev, payload))
        moved = root.with_name("renamed.typ")
        root.rename(moved)
        with self.assertRaises(Exception) as error:
            self.library.save_draft(*self.scope, "typ", rev, payload)
        self.assertEqual(type(error.exception).__name__, "ChangedFile")
        self.assertFalse(root.exists())
        self.assertEqual(changed, moved.read_text(encoding="utf-8"))

    def test_replay_cannot_change_selected_manuscript(self):
        from local_edit_conflict import ChangedFile
        tokens = []
        for name in ("first.typ", "second.typ"):
            (self.folder/name).write_text("input", encoding="utf-8")
            item = next(e for e in self.library.members(self.scope[0],"")["items"] if e["name"]==name)
            tokens.append(self.library.import_draft(*self.scope,item,"typ")["workspace"])
        self.library.save_draft(*self.scope, "typ", 0, {"source":"X", "workspace":tokens[1]})
        with self.assertRaises(ChangedFile):
            self.library.save_draft(*self.scope, "typ", 0, {"source":"X", "workspace":tokens[0]})
        self.assertEqual("input", (self.folder/"first.typ").read_text(encoding="utf-8"))

    def test_utf8_limit_and_companion_save(self):
        limit=packages.MAX_TEXT_ELASTIC
        exact="北"*(limit//3)+"x"*(limit%3)
        packages.check_source(exact,max_bytes=packages.source_limit("typ"))
        with self.assertRaises(ValueError):
            packages.check_source(exact+"z",max_bytes=packages.source_limit("typ"))
        self.package["files"]["sections/data.typ"]="x"*70000
        self.assertEqual(1,self.save(0))
        with self.assertRaises(ValueError):
            self.library.save_draft(*self.scope,"typ",1,{"source":exact+"z","allowLarge":True})
        from local_server import request_limit
        self.assertGreater(request_limit(("project","chat","kind","base","content")),6*(limit+packages.MAX_BYTES))

    def test_format_specific_member_limits(self):
        self.assertEqual(65536,packages.content_size("rows.csv","x"*65536,"typ"))
        for name,value,kind in (("rows.csv","x"*65537,"typ"),("fig.png","!","typ"),("a.tex","text","typ"),("data.csv","1","tex")):
            with self.subTest(name=name,kind=kind),self.assertRaises(ValueError):packages.content_size(name,value,kind)
        wrong=self.package|{"entry":"main.tex"}
        with self.assertRaises(ValueError):packages.normalize(wrong,"typ")

    def test_selected_typst_member_is_utf8_and_csv_is_text(self):
        for name,raw in (("chapter.typ","北方"),("values.csv","北,11\n")):
            (self.folder/name).write_bytes(raw.encode("utf-8-sig"))
            item=next(e for e in self.library.members(self.scope[0],"")["items"] if e["name"]==name)
            self.assertEqual({"path":name,"value":raw},self.library.import_draft(*self.scope,item,"typ-member"))

    def test_uncompiled_version_has_its_own_status(self):
        self.save(0)
        with self.assertRaisesRegex(ValueError,"v1.*尚未编译"):self.library.saved_build(*self.scope,"typ",1)
        with self.assertRaises(KeyError):self.library.saved_build(*self.scope,"typ",7)

    def test_typst_primary_diagnostic_keeps_child_path(self):
        from workbench.manuscript_driver import typst_diagnostic,WORK
        names={"report.typ","left/part.typ","right/part.typ"}
        def diagnostic(path):
            error=ValueError("unknown variable")
            error.diagnostic=f"error: unknown variable\n  ┌─ {path}:2:3\nhelp: while including\n  ┌─ report.typ:8:1\n"
            return typst_diagnostic(error,names)
        for name in ("left/part.typ","right/part.typ"):
            self.assertEqual({"line":2,"file":name,"message":"unknown variable"},diagnostic(name))
            self.assertEqual(name,diagnostic(str(WORK/name))["file"])
        self.assertIsNone(diagnostic("absent.typ")["line"])
        self.assertIsNone(typst_diagnostic(ValueError("unknown"),names)["line"])
