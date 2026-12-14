from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from local_backend import Library
import local_members
import local_host_files as files
from workbench.project import Project


class HostFiles(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib=Library(self.root,[])
        self.key=self.lib.create("星图")["id"]
        self.path=self.root/"星图"

    def item(self,path):
        folder,_,name=path.rpartition("/")
        return next(row for row in self.lib.members(self.key,folder)["items"] if row["name"]==name)

    def transfer(self,item):
        with self.lib.host_download(self.key,item) as download:
            data=b"".join(download.chunks())
            self.assertEqual(len(data),download.size)
            return download.name,data

    def test_preview_preserves_utf8_boundary_and_attachment_limit(self):
        text="a"*(65536-1)+"星辰"
        (self.path/"夜.txt").write_text(text,encoding="utf8")
        item=self.item("夜.txt")
        result=self.lib.host_preview(self.key,item)
        self.assertEqual((text[:-2],True,len(text.encode())),(result["text"],result["truncated"],result["size"]))
        with self.assertRaises(ValueError):self.lib.select_member(self.key,item)
        self.assertEqual(("夜.txt",text.encode()),self.transfer(item))

    def test_folder_zip_preserves_binary_unicode_and_empty_folders(self):
        folder=self.path/"资料"
        (folder/"空").mkdir(parents=True)
        binary=bytes(range(256))*513
        (folder/"光谱.bin").write_bytes(binary)
        with zipfile.ZipFile(io.BytesIO(self.transfer(self.item("资料"))[1])) as z:
            self.assertEqual({"空/","光谱.bin"},set(z.namelist()))
            self.assertEqual(binary,z.read("光谱.bin"))
        item=self.item("资料/光谱.bin")
        self.assertEqual(("光谱.bin",binary),self.transfer(dict(item,name="伪造.txt")))
        self.assertEqual("binary",self.lib.host_preview(self.key,item)["kind"])

    def test_index_counts_directories_and_reports_the_bound(self):
        (self.path/"观测").mkdir()
        (self.path/"观测/星.txt").touch()
        index=self.lib.host_index(self.key)
        self.assertEqual({"观测","观测/星.txt"},{row["path"] for row in index["items"]})
        self.assertFalse(index["truncated"])
        with patch.object(files,"INDEX_LIMIT",1):
            limited=self.lib.host_index(self.key)
            self.assertEqual(len(limited["items"]),1)
            self.assertTrue(limited["truncated"])
        with patch.object(files,"INDEX_LIMIT",2):
            self.assertFalse(self.lib.host_index(self.key)["truncated"])

    def test_filtered_entries_use_the_scan_budget_and_recheck_access_in_batches(self):
        folder=self.path/"目录";folder.mkdir()
        item=self.item("目录")
        filtered=[("link",local_members.REPARSE)]*33
        with patch.object(local_members,"entries",return_value=filtered),patch.object(files,"INDEX_SCAN_LIMIT",32):
            self.assertEqual(self.lib.host_index(self.key),{"items":[],"truncated":True})
        with patch.object(local_members,"entries",return_value=filtered),patch.object(files,"ZIP_SCAN_LIMIT",32):
            with self.assertRaises(files.ScanLimit):self.transfer(item)
        with patch.object(local_members,"entries",return_value=filtered),patch.object(files,"INDEX_SCAN_LIMIT",33):
            self.assertEqual(self.lib.host_index(self.key),{"items":[],"truncated":False})
        calls=[]
        tick=files.scan_budget(32,lambda:calls.append("authorize"))
        for _ in range(31):tick()
        self.assertEqual(calls,[])
        tick()
        self.assertEqual(calls,["authorize"])
        with self.assertRaises(files.ScanLimit):tick()

    def test_cancelled_index_stops_scanning_filtered_entries(self):
        inspected=[]
        def filtered_entries(fd):
            for ordinal in range(80):
                inspected.append(ordinal)
                yield "link",local_members.REPARSE
        def check_connection():
            if inspected:
                raise ConnectionAbortedError("客户端已取消")
        with patch.object(local_members,"entries",filtered_entries),self.assertRaises(ConnectionAbortedError):
            self.lib.host_index(self.key,connected=check_connection)
        self.assertEqual(len(inspected),32)

    def test_other_project_and_stale_ref_are_denied_before_export(self):
        other=self.lib.create("月相")["id"]
        for path in (self.path,self.root/"月相"):(path/"记录.txt").write_text("x")
        item=self.item("记录.txt")
        with self.assertRaises(PermissionError),self.lib.host_download(other,item):pass
        (self.path/"记录.txt").write_text("changed")
        with self.assertRaises(PermissionError):self.lib.host_preview(self.key,item)

    def test_empty_exact_long_and_invalid_text(self):
        for raw in (b"",b"X"*65536,b"a"*65537,b"A\x00B",b"x\xff",b"\xef\xbb\xbfhello"):
            (self.path/"测试.txt").write_bytes(raw)
            item=self.item("测试.txt")
            view=self.lib.host_preview(self.key,item)
            self.assertEqual(view["size"],len(raw))
            if raw in (b"A\x00B",b"x\xff"):self.assertEqual(view["kind"],"binary")
            else:
                self.assertEqual(view["text"],raw[:65536].decode("utf-8-sig"))
                self.assertEqual(view["truncated"],len(raw)>65536)
            self.assertEqual(self.transfer(item),("测试.txt",raw))

    def test_windows_unicode_text_and_pdf_identification(self):
        for encoding,prefix in (("utf-16-le",b"\xff\xfe"),("utf-16-be",b"\xfe\xff")):
            raw=prefix+"望远镜".encode(encoding)
            (self.path/"笔记.txt").write_bytes(raw)
            self.assertEqual(self.lib.host_preview(self.key,self.item("笔记.txt"))["text"],"望远镜")
        (self.path/"双页.pdf").write_bytes(b"%PDF-1.4\n")
        self.assertEqual(self.lib.host_preview(self.key,self.item("双页.pdf")),{"kind":"pdf","size":9})

    def test_revocation_after_preview_read_prevents_publication(self):
        (self.path/"光谱").write_bytes(b"abc")
        secret=self.lib.member_key
        with Project.open(self.path) as project:
            owner=project.enter();sid="S-1-5-21-513-514-515-1014"
            grant_fixture(project, owner,sid,"reader");lease=lease_fixture(project, sid)
            item,=local_members.listing(project,lease,secret,"")["items"]
            decode=files.text_preview
            def revoke(data,size):
                expire_fixture(project, owner,sid)
                return decode(data,size)
            with patch.object(files,"text_preview",revoke),self.assertRaises(PermissionError):
                files.preview(project,lease,secret,item)

    def test_supported_raster_signatures_and_large_image_fallback(self):
        import base64
        for raw,mime in [(b"\x89PNG\r\n\x1a\n","image/png"),(b"\xff\xd8\xff","image/jpeg"),
                         (b"GIF87a","image/gif"),(b"GIF89a","image/gif"),(b"RIFF0000WEBP","image/webp")]:
            raw+=b"\x00data"
            (self.path/"图").write_bytes(raw)
            item=self.item("图")
            self.assertEqual(self.lib.host_preview(self.key,item),
                             {"kind":"image","mime":mime,"size":len(raw),"base64":base64.b64encode(raw).decode()})
            with patch.object(files,"IMAGE_LIMIT",len(raw)-1):
                self.assertEqual("binary",self.lib.host_preview(self.key,item)["kind"])
            with patch.object(files,"IMAGE_LIMIT",len(raw)):
                self.assertEqual("image",self.lib.host_preview(self.key,item)["kind"])
        for raw in (b"RIFF0000WAVE",b"xxxx0000WEBP"):
            self.assertIsNone(files.image_type(raw))

    def test_zip_limits_fail_before_publishing_and_empty_zip_is_valid(self):
        folder=self.path/"资料";folder.mkdir()
        with zipfile.ZipFile(io.BytesIO(self.transfer(self.item("资料"))[1])) as archive:
            self.assertEqual(archive.namelist(),[])
        (folder/"x").write_bytes(b"abc")
        item=self.item("资料")
        for entries,size in ((0,3),(1,2)):
            with patch.multiple(files,ZIP_ENTRIES=entries,ZIP_BYTES=size):
                with self.assertRaises(ValueError):self.transfer(item)
        with patch.multiple(files,ZIP_ENTRIES=1,ZIP_BYTES=3):
            with zipfile.ZipFile(io.BytesIO(self.transfer(item)[1])) as z:self.assertEqual(z.read("x"),b"abc")
        (folder/"y").write_bytes(b"y")
        with patch.object(files,"ZIP_BYTES",3),self.assertRaises(ValueError):
            self.transfer(item)
        with self.assertRaises(ValueError):self.lib.host_preview(self.key,item)
        with self.assertRaises(ValueError):self.transfer(self.lib.members(self.key,"")["folder"])

    def test_zip_and_index_exclude_child_projects_and_linked_objects(self):
        folder=self.path/"资料";folder.mkdir()
        with Project.create(folder/"子工程"):pass
        (folder/"子工程/保密.txt").write_text("private")
        (self.path/"单独.txt").write_text("private")
        os.link(self.path/"单独.txt",folder/"链接.txt")
        (folder/"公开.txt").touch()
        with zipfile.ZipFile(io.BytesIO(self.transfer(self.item("资料"))[1])) as z:
            self.assertEqual(z.namelist(),["公开.txt"])
        self.assertEqual({r["path"] for r in self.lib.host_index(self.key)["items"]},{"资料","资料/公开.txt"})

    def test_stream_revocation_stops_next_chunk_and_regrant_requires_new_ticket(self):
        (self.path/"光谱").write_bytes(b"x"*(files.CHUNK+1))
        secret=self.lib.member_key
        with Project.open(self.path) as p:
            owner=p.enter();sid="S-1-5-21-513-514-515-1014"
            grant_fixture(p, owner,sid,"reader");lease=lease_fixture(p, sid)
            item,=local_members.listing(p,lease,secret,"")["items"]
            with files.download(p,lease,secret,item) as transfer:
                chunks=transfer.chunks()
                self.assertEqual(len(next(chunks)),files.CHUNK)
                expire_fixture(p, owner,sid)
                with self.assertRaises(PermissionError):next(chunks)
            grant_fixture(p, owner,sid,"reader");fresh=lease_fixture(p, sid)
            with self.assertRaises(PermissionError):files.preview(p,fresh,secret,item)
            new_item,=local_members.listing(p,fresh,secret,"")["items"]
            self.assertTrue(files.preview(p,fresh,secret,new_item)["truncated"])

    def test_temporarily_locked_file_can_be_skipped_by_index_but_blocks_complete_zip(self):
        folder=self.path/"资料";folder.mkdir()
        child=folder/"正在写入.txt";child.touch()
        item=self.item("资料")
        handle=local_members.root_open(str(child),0xc0000000,0,None,3,0,None)
        self.assertNotEqual(handle,local_members.wt.HANDLE(-1).value)
        try:
            self.assertEqual([r["path"] for r in self.lib.host_index(self.key)["items"]],["资料"])
            with self.assertRaises(OSError):self.transfer(item)
        finally:local_members.close_handle(handle)
