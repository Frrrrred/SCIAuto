"""Large table verification must bind the very same bytes to the preview and receipt."""
import csv
import hashlib
import io
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools, table_precision


class Bounded(io.BytesIO):
    def read(self, size=-1):
        if not 0 < size <= 65536:
            raise AssertionError("unexpected whole-file read")
        return super().read(min(17, size))


class StreamedTable(TestCase):
    def read(self, raw, ext=".csv", size=None, decimals=None):
        source = Bounded(raw)
        name = "observations"+ext
        with patch.object(agent_tools,"MAX_READ_BYTES",8):
            out = agent_tools._read_member(source,len(raw) if size is None else size,Path(name),name,
                                           dict(display_decimals=decimals))
        self.assertFalse(source.closed)
        return out

    def test_same_preview_digest_and_precision_across_chunk_boundaries(self):
        for ext, sep in ((".csv",","),(".tsv","\t")):
            raw=("\ufeff编号,组别,测量值\r\n"+'001,"A\n一",0.125\r\n'*1000).replace(",",sep).encode()
            result=self.read(raw,ext,decimals=2)
            reference=table_precision.inspect(raw,ext,250,2)
            self.assertEqual({key:result[key] for key in reference},reference)
            self.assertEqual(result["sourceSha256"],hashlib.sha256(raw).hexdigest())
            self.assertTrue(result["dataUsable"])
            self.assertEqual(result["rows"],1000)
            self.assertEqual(result["preview"][1][0],"001")

    def test_damaged_tail_and_drift_never_return_partial_success(self):
        raw=b"id,y\n"+b"1,2\n"*500
        for suffix in (b"2\n",b'2,"\n',b"2,\x00\n",b"3,\xff\n",b'4,"'+b"a\n"*140000+b'"\n'):
            with self.assertRaises((ValueError,csv.Error)):
                self.read(raw+suffix)
        for size in (len(raw)-1,len(raw)+1):
            with self.assertRaises(ValueError):
                self.read(raw,size=size)

    def test_other_formats_and_excessive_sizes_keep_the_limit(self):
        raw=b"id,y\n1,23\n"
        for ext in (".pdf",".xlsx",".docx",".sav",".zsav"):
            with self.assertRaises(ValueError):
                self.read(raw,ext)
        with self.assertRaises(ValueError):
            self.read(raw,size=(32<<20)+1)
        with self.assertRaises(ValueError):
            self.read(b"%PDF-1.4\n2\n")

    def test_large_generated_csv_has_a_complete_read_receipt(self):
        raw = b"id,x\n"+b"000009,7\n"*1000000
        result = agent_tools._read_member(io.BytesIO(raw),len(raw),Path("a.csv"),"a.csv",{})
        self.assertEqual(result["rows"],1000000)
        self.assertEqual(result["sourceSha256"],hashlib.sha256(raw).hexdigest())
        self.assertEqual(len(result["sample"]),24)
