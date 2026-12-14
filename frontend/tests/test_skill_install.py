"""Install a selected local ZIP into a synthetic registered Windows project."""
from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

from local_backend import Library
import local_skill_package as package

MANIFEST = b"---\nname: Spectral Review\ndescription: local comparison\n---\n# Calibration\n"

def archive(rows):
    data = BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as stream:
        for name, content in rows:
            stream.writestr(name, content)
    return base64.b64encode(data.getvalue()).decode("ascii")


class InstallTests(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.project = self.lib.create("合成观测")
        self.key = self.project["id"]
        self.path = Path(self.project["workdir"])
        self.data = archive([("bundle/SKILL.md", MANIFEST),("bundle/refs/star.txt", b"421 nm"),("other.md",b"outside")])

    def test_preview_then_publish_and_read_after_restart(self):
        info = self.lib.inspect_skill(self.key, self.data)
        self.assertEqual(("Spectral Review","spectral-review",2,len(MANIFEST)+6), (info["name"],info["slug"],info["files"],info["totalBytes"]))
        self.assertFalse((self.path/".agents").exists())
        result = self.lib.install_skill(self.key, self.data, info["ticket"])
        self.assertEqual("spectral-review",result["slug"])
        root = self.path/".agents/skills/spectral-review"
        self.assertEqual(MANIFEST,(root/"SKILL.md").read_bytes())
        self.assertEqual(b"421 nm",(root/"refs/star.txt").read_bytes())
        self.assertFalse((root/"other.md").exists())
        lib = Library(self.path.parent,[])
        row, = lib.lab_catalog(self.key)["items"]
        self.assertEqual(result["slug"],row["slug"])
        self.assertFalse(any(self.path.glob(".sciauto/install-*")))

    def test_ticket_binds_project_bytes_and_concurrent_publish_preserves_original(self):
        token = self.lib.inspect_skill(self.key,self.data)["ticket"]
        other = self.lib.create("独立工程")["id"]
        with self.assertRaises(PermissionError):
            self.lib.install_skill(other,self.data,token)
        changed = archive([("SKILL.md", MANIFEST+b"changed")])
        with self.assertRaises(PermissionError):
            self.lib.install_skill(self.key,changed,token)
        def install(_):
            try: return self.lib.install_skill(self.key,self.data,token)["slug"]
            except FileExistsError: return "exists"
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(["exists","spectral-review"],pool.map(install,range(2)))
        with self.assertRaises(FileExistsError):
            self.lib.install_skill(self.key,changed,self.lib.inspect_skill(self.key,changed)["ticket"])
        self.assertEqual(MANIFEST,(self.path/".agents/skills/spectral-review/SKILL.md").read_bytes())
        self.assertFalse(any(self.path.glob(".sciauto/install-*")))

    def test_grant_rechecked_at_publish_and_reader_cannot_stage(self):
        from workbench.project import Project
        import local_skill_store as store
        with Project.open(self.path) as p:
            owner=p.enter()
            sid="S-1-5-21-513-514-515-1014"
            grant_fixture(p, owner,sid,"reader")
            parsed=package.parse(self.data)
            with self.assertRaises(PermissionError):
                store.install(p,lease_fixture(p, sid),parsed)
            grant_fixture(p, owner,sid,"editor")
            editor=lease_fixture(p, sid)
            original=store.copy_files
            def revoke(stage,files):
                original(stage,files)
                expire_fixture(p, owner,sid)
            with patch.object(store,"copy_files",side_effect=revoke),self.assertRaises(PermissionError):
                store.install(p,editor,parsed)
            grant_fixture(p, owner,sid,"editor")
            with self.assertRaises(PermissionError):
                store.install(p,editor,parsed)
        self.assertFalse((self.path/".agents").exists())
        self.assertFalse(any(self.path.glob(".sciauto/install-*")))

    def test_nested_project_and_incomplete_copy_leave_no_visible_skill(self):
        import local_skill_store as store
        from workbench.project import Project
        (self.path/".agents").mkdir()
        with Project.create(self.path/".agents/skills"):
            with self.assertRaises(PermissionError):
                self.lib.install_skill(self.key,self.data,self.lib.inspect_skill(self.key,self.data)["ticket"])
        self.assertFalse((self.path/".agents/skills/spectral-review").exists())
        token=self.lib.inspect_skill(self.key,self.data)["ticket"]
        from workbench import file_handles
        with patch.object(file_handles,"write_file",return_value=False),self.assertRaises(OSError):
            self.lib.install_skill(self.key,self.data,token)
        self.assertFalse(any(self.path.glob(".sciauto/install-*")))

    def test_archive_limits_and_exact_boundaries(self):
        encoded=self.data
        raw=base64.b64decode(encoded)
        with patch.object(package,"ARCHIVE_BYTES",len(raw)):
            self.assertEqual(raw,package.contents(encoded))
        with patch.object(package,"ARCHIVE_BYTES",len(raw)-1),self.assertRaises(package.PackageError):
            package.contents(encoded)
        for value in (None, "!", "AAAAAA"):
            with self.subTest(value=value),self.assertRaises(package.PackageError):
                package.contents(value)
        with patch.object(package,"MAX_FILES",1):
            self.assertEqual({"SKILL.md"},set(package.parse(archive([("SKILL.md",MANIFEST),(".note","x")])).files))
            with self.assertRaises(package.PackageError):
                package.parse(archive([("SKILL.md",MANIFEST),(".note","x"),(".other","x")]))
        for key,limit in (("MAX_FILES",1),("EXPANDED_BYTES",len(MANIFEST)+5)):
            with patch.object(package,key,limit),self.assertRaises(package.PackageError):
                package.parse(encoded)
        with patch.object(package,"MAX_FILES",2),patch.object(package,"EXPANDED_BYTES",len(MANIFEST)+6):
            self.assertEqual(2,len(package.parse(encoded).files))
        with patch.object(package.members,"LIMIT",len(MANIFEST)-1),self.assertRaises(package.PackageError):
            package.parse(encoded)
        with patch.object(package.members,"LIMIT",len(MANIFEST)):
            self.assertEqual("spectral-review",package.parse(encoded).slug)

    def test_selector_uses_shallowest_manifest_and_filters_hidden_names(self):
        data=archive([("./wrap/SKILL.md",MANIFEST),("wrap/sub/SKILL.md",MANIFEST),("wrap/.x","hidden"),
                      ("__MACOSX/track","hidden"),("wrap/data/",""),("wrap/data/blank",""),("ignored","outside")])
        result=package.parse(data)
        self.assertEqual({"SKILL.md","sub/SKILL.md","data/blank"},set(result.files))
        for name in ("../note","/note","a//b"):
            with self.subTest(name=name),self.assertRaises(package.PackageError):
                package.visible_file(ZipInfo(name))
        with self.assertRaises(package.PackageError):
            package.parse(archive([("skill.md",MANIFEST)]))
        for name in ("compact","goal","NUL","中文","a"*64):
            with self.subTest(name=name),self.assertRaises(package.PackageError):
                package.manifest_fields(("---\nname: "+name+"\n---\n").encode())
        for extra in (b"user-invocable: false", b"name: a\x00b"):
            with self.assertRaises(package.PackageError):
                package.manifest_fields(b"---\nname: abc\n"+extra+b"\n---\n")
        self.assertEqual("a-b",package.manifest_fields(b"---\nname: _A!!!__B---\n---\n")[1])

    def test_long_names_respect_actual_installed_path_and_ticket_generation(self):
        from workbench.project import Project
        long_name=b"a"*63
        pth="/".join(["a"*200]*4+["b"*40+".txt"])
        data=archive([("SKILL.md",b"---\nname: "+long_name+b"\n---\n"),(pth,b"value")])
        with self.assertRaises(ValueError):
            package.parse(data)
        with Project.open(self.path) as p:
            owner=p.enter()
            sid="S-1-5-21-513-514-515-1014"
            grant_fixture(p, owner,sid,"editor")
            parsed=package.parse(self.data)
            previous=parsed.preview(b"key",lease_fixture(p, sid))["ticket"]
            expire_fixture(p, owner,sid)
            grant_fixture(p, owner,sid,"editor")
            self.assertNotEqual(previous,parsed.preview(b"key",lease_fixture(p, sid))["ticket"])

    def test_member_flags_and_legacy_chinese_filename(self):
        info=ZipInfo("test")
        info.flag_bits=1
        with self.assertRaises(package.PackageError):
            package.check_member(info)
        info.flag_bits=0
        info.compress_type=14
        with self.assertRaises(package.PackageError):
            package.check_member(info)
        info.compress_type=0
        info.create_system=0
        info.external_attr=package.members.REPARSE
        with self.assertRaises(package.PackageError):
            package.check_member(info)
        for codec in ("gbk","utf8"):
            legacy="观测".encode(codec).decode("cp437")
            self.assertEqual("观测",package.entry_name(ZipInfo(legacy)))
        info=ZipInfo("来源")
        info.flag_bits=0x800
        self.assertEqual("来源",package.entry_name(info))

    def test_invalid_manifest_and_members_rejected_before_install(self):
        link = ZipInfo("link")
        link.create_system=3
        link.external_attr=0o120777<<16
        for rows in ([("note", b"")], [("SKILL.md",b"no name")], [("SKILL.md",MANIFEST),("REF/a","1"),("ref/A","2")],
                     [("SKILL.md",MANIFEST),(link,"child")], [("SKILL.md",MANIFEST),("CON.txt","data")],
                     [("SKILL.md",MANIFEST),("a","file"),("a/b","also file")]):
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                self.lib.inspect_skill(self.key,archive(rows))
        with self.assertRaises(ValueError):
            self.lib.inspect_skill(self.key,"not a zip")
        self.assertFalse((self.path/".agents").exists())
