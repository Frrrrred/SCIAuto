from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_backend import Library
from workbench.project import Project
import local_members


class OfficePreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.project = self.lib.create("文档")
        self.other = self.lib.create("对照")
        self.folder = Path(self.project["workdir"])
        self.file = self.folder / "文档.rtf"
        self.file.write_bytes(br"{\rtf1 Preview marker}")
        self.key = self.project["id"]
        self.item, = self.lib.members(self.key,"")["items"]

    def test_only_preview_is_pdf_and_download_remains_original(self):
        pdf = b"%PDF-1.4\ntrial"
        with patch("local_office.convert",side_effect=lambda folder,source,authorize:(folder/"preview.pdf").write_bytes(pdf)):
            with self.lib.host_office_pdf(self.key,self.item) as transfer:
                self.assertEqual(pdf,b"".join(transfer.chunks()))
                self.assertEqual(len(pdf),transfer.size)
        with self.lib.host_download(self.key,self.item) as original:
            self.assertEqual(self.file.read_bytes(),b"".join(original.chunks()))

    def test_converter_discovery_and_archive_entry_limit(self):
        import os
        import zipfile
        import local_office as office
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{"ProgramFiles":tmp}):
            root=Path(tmp)
            with self.assertRaisesRegex(office.PreviewError,"未找到"):office.program()
            installed=root/"LibreOffice/program/soffice.com"
            installed.parent.mkdir(parents=True)
            installed.touch()
            self.assertEqual(installed,office.program())
            archive=root/"test.odt"
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("mimetype","application/vnd.oasis.opendocument.text")
                for i in range(4095):z.writestr(str(i),b"")
            office.check_package(archive)
            with zipfile.ZipFile(archive,"a") as z:z.writestr("last",b"")
            with self.assertRaisesRegex(office.PreviewError,"过大"):office.check_package(archive)

    def test_limits_and_format_errors_keep_original(self):
        import local_office as office
        content = self.file.read_bytes()
        with patch.object(office,"INPUT_LIMIT",len(content)-1), self.assertRaisesRegex(office.PreviewError,"32 MiB"):
            with self.lib.host_office_pdf(self.key,self.item): pass
        def output(folder,source,authorize):
            (folder/"preview.pdf").write_bytes(b"%PDF-test")
        with patch.object(office,"convert",output), patch.object(office,"INPUT_LIMIT",len(content)):
            with patch.object(office,"OUTPUT_LIMIT",9),self.lib.host_office_pdf(self.key,self.item) as data:
                self.assertEqual(b"%PDF-test",b"".join(data.chunks()))
            with patch.object(office,"OUTPUT_LIMIT",8),self.assertRaisesRegex(office.PreviewError,"过大"):
                with self.lib.host_office_pdf(self.key,self.item): pass
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            (folder/"preview.pdf").write_bytes(b"aPDF-bad")
            with self.assertRaises(office.PreviewError),office.pdf_transfer(folder,lambda:None):pass
        self.assertEqual(content,self.file.read_bytes())

    def test_office_package_bounds_and_container_signatures(self):
        import zipfile
        import local_office as office
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            file=root/"preview.xlsx"
            with zipfile.ZipFile(file,"w") as z:z.writestr("[Content_Types].xml",b"1234")
            with patch.object(office,"EXPANDED_LIMIT",4):office.check_format(file,"xlsx")
            with patch.object(office,"EXPANDED_LIMIT",3),self.assertRaises(office.PreviewError):office.check_package(file)
            with zipfile.ZipFile(file,"w") as z:z.writestr("fake","")
            with self.assertRaises(office.PreviewError):office.check_package(file)
            file.write_bytes(b"not a document")
            for extension in ("doc","rtf","xlsx"):
                with self.subTest(ext=extension),self.assertRaises(office.PreviewError):office.check_format(file,extension)
            file.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1"));office.check_format(file,"doc")
            office.check_format(self.file,"rtf")

    def test_output_must_exist_even_on_success_and_exit_code_must_be_zero(self):
        import local_office as office
        for code in (1,0):
            with tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp)
                (folder/"preview.pdf").write_bytes(b"%PDF-result")
                with patch.object(office,"program",return_value=Path("soffice.com")),patch.object(office.local_office_process,"run",return_value=code) as runner:
                    if code:
                        with self.assertRaises(office.PreviewError):office.convert(folder,self.file,lambda:None)
                    else:
                        office.convert(folder,self.file,lambda:None)
                        self.assertIn("pdf:writer_pdf_Export",runner.call_args.args[0])
                        self.assertIn("DisableMacrosExecution",(folder/"profile/user/registrymodifications.xcu").read_text())

    def test_refuse_non_office_and_directory(self):
        import local_office as office
        for name in ("notes.txt","folder.docx"):
            path=self.folder/name
            if name.endswith("txt"):path.touch()
            else:path.mkdir()
            item=next(r for r in self.lib.members(self.key,"")["items"] if r["name"]==name)
            with patch.object(office,"copy_member") as copy, self.assertRaisesRegex(office.PreviewError,"请选择"):
                with self.lib.host_office_pdf(self.key,item):pass
            copy.assert_not_called()

    def test_conversion_checks_cancellation_and_missing_output(self):
        import local_office as office
        for result, expected in ((1,"无法转换"),(0,"无法转换"),(TimeoutError(),"超时")):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as directory:
                folder=Path(directory)
                args={"side_effect":result} if isinstance(result,BaseException) else {"return_value":result}
                with patch.object(office,"program",return_value=Path("soffice.com")),patch.object(office.local_office_process,"run",**args),self.assertRaisesRegex(office.PreviewError,expected):
                    office.convert(folder,self.file,lambda:None)
        with self.assertRaises(ConnectionAbortedError):
            with self.lib.host_office_pdf(self.key,self.item,connected=lambda:(_ for _ in ()).throw(ConnectionAbortedError())):pass

    def test_refused_before_opening_converter(self):
        import local_office
        (Path(self.other["workdir"])/self.file.name).write_bytes(self.file.read_bytes())
        with patch.object(local_office,"convert") as run:
            with self.assertRaises(PermissionError),self.lib.host_office_pdf(self.other["id"],self.item):pass
            self.file.write_bytes(b"changed")
            with self.assertRaises(PermissionError),self.lib.host_office_pdf(self.key,self.item):pass
            run.assert_not_called()

    def test_revoke_during_conversion_discards_result_and_closes_temp(self):
        import local_office
        with Project.open(self.folder) as project:
            owner=project.enter()
            sid="S-1-5-21-514-515-516-1014"
            grant_fixture(project, owner,sid,"reader")
            lease=lease_fixture(project, sid)
            item,=local_members.listing(project,lease,self.lib.member_key,"")["items"]
            paths=[]
            def convert(folder,source,authorize):
                paths.append(folder)
                (folder/"preview.pdf").write_bytes(b"%PDF-1.7")
                expire_fixture(project, owner,sid)
            with patch.object(local_office,"convert",convert),self.assertRaises(PermissionError):
                with local_office.preview(project,lease,self.lib.member_key,item):pass
            self.assertFalse(paths[0].exists())
