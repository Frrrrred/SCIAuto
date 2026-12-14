from codecs import BOM_UTF8
import unittest
from workbench.file_diff import changes, encoded


class LineChanges(unittest.TestCase):
    def test_mixed_endings_bom_and_missing_final_newline(self):
        old=BOM_UTF8+b"a\r\nb\nc\r"
        self.assertEqual(old,encoded(old,"a\nb\nc\n"))
        self.assertEqual(BOM_UTF8+b"a\r\nb\nd",encoded(old,"a\nb\nd"))
        rows=changes(b"a\r\n",b"a")["lines"]
        self.assertEqual([("del","\r\n"),("add","")],[(r["type"],r["ending"]) for r in rows])

    def test_repeated_lines_empty_files_and_literal_text(self):
        d=changes(b"r\nr\n<old>\n",b"r\nr\n<new>\n")
        self.assertEqual(["ctx","ctx","del","add"],[r["type"] for r in d["lines"]])
        self.assertEqual((1,1),(d["added"],d["removed"]))
        for a,b in [(b"",b""),(b"",b"\n"),(b"x",b"")]:
            d=changes(a,b)
            def stream(excluded):
                return "".join(r["text"]+r["ending"] for r in d["lines"] if r["type"]!=excluded).encode()
            self.assertEqual((a,b),(stream("add"),stream("del")))

    def test_exact_byte_limit_and_invalid_input(self):
        value="水"*21845+"a"
        self.assertEqual(65536,len(encoded(b"",value)))
        for value in (value+"b",None,"\x00","x"*65537):
            with self.assertRaises(ValueError):encoded(b"",value)
