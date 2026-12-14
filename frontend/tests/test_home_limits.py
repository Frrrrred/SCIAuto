"""Boundary checks for Windows member identity and the home transport budget."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from hashlib import sha256
import ctypes
import json
import os
import tempfile

from local_backend import Library
import local_home, local_members, local_home_skills
from workbench import scoped_handles


class HomeLimitsTests(TestCase):
    def test_fingerprint_is_canonical_for_unicode_nested_objects(self):
        first={"name":"星","text":"DATA"}
        expected=sha256(json.dumps(["m","测",None,[first]],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        self.assertEqual(expected,local_home.fingerprint("m","测",None,[dict(reversed(first.items()))]))

    def test_paths_include_exact_boundaries_and_ordinary_spaces(self):
        pieces=["a"*254,"b"*252,"c"*200,"d"*191]
        path="/".join(pieces)
        self.assertEqual(900,len(path))
        self.assertEqual(pieces,local_members.parts(path))
        self.assertEqual(32,len(local_members.parts("/".join(["a"]*32))))
        self.assertEqual(["a b","x"*255],local_members.parts("a b/"+"x"*255))
        for value in (None,path+"x","/".join(["a"]*33),"x"*256,"name ","name.","a\x01b"):
            with self.subTest(path=value),self.assertRaises(ValueError):
                local_members.parts(value)

    def test_root_open_failure_and_native_unicode_string_length(self):
        with patch.object(scoped_handles,"root_open",return_value=ctypes.c_void_p(-1).value),self.assertRaises(OSError):
            local_members.root_fd(SimpleNamespace(path=Path("missing")))
        def reject(_handle,_access,attributes,*_flags):
            obj=ctypes.cast(attributes,ctypes.POINTER(local_members.ObjectAttributes)).contents
            name=obj.name.contents
            self.assertEqual(6,name.length)
            self.assertEqual(8,name.maximum)
            return -1073741772
        with patch.object(scoped_handles,"relative_open",reject),patch.object(local_members.msvcrt,"get_osfhandle",return_value=1),self.assertRaises(OSError):
            local_members.child_fd(1,"星图x")

    def test_exact_text_limit_and_changed_byte_count(self):
        limit=local_members.LIMIT
        stat=SimpleNamespace(st_size=limit)
        with patch.object(os,"read",return_value=b"a"*limit) as read:
            self.assertEqual(limit,len(local_members.read_text(1,stat)))
            read.assert_called_once_with(1,limit+1)
        for data in (b"x",b"\x00"*limit):
            with patch.object(os,"read",return_value=data),self.assertRaises(ValueError):
                local_members.read_text(1,stat)

    def test_project_distinguishes_reparse_and_internal_object(self):
        for flags,key in ((0x400,"other"),(0x10,"1-2")):
            stat=SimpleNamespace(st_dev=1,st_ino=2,st_file_attributes=flags,st_nlink=1)
            with patch.object(os,"fstat",return_value=stat),self.assertRaises(PermissionError):
                local_members.member_info(0,SimpleNamespace(control_key=key))

    def test_directory_listing_is_ordered_and_validates_count_before_publish(self):
        project=SimpleNamespace(check=lambda lease:None)
        lease=SimpleNamespace(project="p",sid="s",generation=2)
        @contextmanager
        def scoped(project,path):
            self.assertNotIn(path,(".","..",".sciauto","junction"))
            yield 0,"key",path in ("","zdir"),SimpleNamespace(st_size=0,st_mtime_ns=1)
        with patch.object(local_members,"scoped",scoped):
            def browse(names):
                with patch.object(local_members,"entries",return_value=iter(names)):
                    return local_members.listing(project,lease,b"k","")
            rows=browse([(".",0),("..",0),(".sciauto",0),("junction",0x400),("a",0),("zdir",0)])
            self.assertEqual(["zdir","a"],[r["name"] for r in rows["items"]])
            self.assertEqual(4096,len(browse([(str(i),0) for i in range(4096)])["items"]))
            with self.assertRaises(ValueError):
                browse([(str(i),0) for i in range(4097)])

    def test_prompt_and_attachment_count_boundaries(self):
        f=lambda text,files:local_home.context_prompt(None,None,b"k",text,None,files)
        text="x"*65536
        self.assertEqual(text,f(text,[]))
        self.assertEqual(12,f("",[{"name":"n","text":"x"}]*12).count("【附件"))
        for value,files in ((text+"x",[]),(" ",[]),(None,[]),("x",{}),("x",[{}]*13)):
            with self.assertRaises(ValueError):
                f(value,files)
        for intent in (None,"","z"*32):
            with self.assertRaises(ValueError):
                local_home.start(None,"","v","m",intent,"x",None,[])

    def test_root_folder_and_skill_metadata(self):
        lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())),[])
        key=lib.create("边界")["id"]
        folder=lib.members(key,"")["folder"]
        with lib.selected(key) as (p,lease,_):
            self.assertEqual(".",local_members.consume(p,lease,lib.member_key,folder,True))
        self.assertEqual({},local_home_skills.metadata("---\nname: incomplete\n"))
        self.assertEqual({},local_home_skills.metadata("body"))
        self.assertEqual({"name":"x"},local_home_skills.metadata("---\r\nname: x\r\n---\r\n"))

    def test_invalid_draft_is_refused_before_opening_a_selected_directory(self):
        with patch.object(local_members,"consume",side_effect=AssertionError("read before validation")):
            for text in (" ", "x"*65537):
                with self.subTest(size=len(text)),self.assertRaises(ValueError):
                    local_home.context_prompt(None,None,b"key",text,{"ticket":"old"},[])

    def test_combined_material_and_empty_skill_only_request_fail_validation(self):
        for text, items in (("x", [{"name":"外部.txt","text":"x"*65536}]),
                            ("", [{"skill":"unused","stamp":"unused"}])):
            with self.subTest(items=len(items)),self.assertRaises(ValueError):
                local_home.context_prompt(None,None,b"key",text,None,items)
