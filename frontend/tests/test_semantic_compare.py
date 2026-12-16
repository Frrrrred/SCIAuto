"""Consent-driven row matching in paired, in-memory workflow output snapshots."""
import hashlib
import json
from unittest import TestCase
from unittest.mock import patch

import local_semantic_compare as compare


KEYS = dict(id="sample", group="arm", time="visit")
CSV = "report.csv"
OLD = b"sample,arm,visit,y,z\n001,A,0,2,0\n1,A,0,3,0\n001,A,1,9,0\n001,B,0,5,0\n"
NEW = b"y,sample,visit,arm,note\n5,001,0,B,x\n6,001,1,A,x\n2,001,0,A,x\n7,1,2,A,x\n"


class Aligned(TestCase):
    def test_unit_change_blocks_numeric_inference_in_both_views(self):
        from local_recompute_compare import _table
        for label in ("unit", "单位", "mass_unit"):
            header = ("sample,mass,"+label+"\n").encode()
            old = header + b"A,1000,mg\nB,12,g\n"
            new = header + b"A,1,g\nB,13,g\n"
            aligned = compare.inspect(old,new,CSV,{"id":"sample"})
            self.assertEqual(aligned["status"], "blocked")
            self.assertIn("单位", aligned["notice"])
            self.assertNotIn("changes", aligned)
            reordered = header+b"B,13,g\nA,999,mg\n"
            stable = compare.inspect(old,reordered,CSV,{"id":"sample"})
            self.assertEqual([item["delta"] for item in stable["changes"]], ["1","-1"])
            raw = _table(CSV, old, new)
            self.assertIn("单位",raw["notice"])
            self.assertFalse(any(c.get("delta") for c in raw["changes"]))
            no_units = b"sample,mass\nA,1\nB,13\n"
            self.assertEqual(compare.inspect(old,no_units,CSV,{"id":"sample"})["status"], "blocked")

    def test_small_table_does_not_pin_unrelated_archive_contents_while_paused(self):
        import gc, io, zipfile
        import local_workflow_recompute as workflow
        released = []
        class Bundle(bytes):
            def __del__(self):
                released.append(True)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("unrelated.dat", b"x" * (1<<20))
            archive.writestr("before/" + CSV, OLD)
            archive.writestr("after/" + CSV, NEW)
        digest = dict(beforeSha256=hashlib.sha256(OLD).hexdigest(), afterSha256=hashlib.sha256(NEW).hexdigest())
        scan = compare.Scan()
        self.addCleanup(scan.close)
        bundle = Bundle(buf.getvalue())
        left, right = (workflow._table_bytes(bundle, CSV, digest, side) for side in ("before","after"))
        del bundle
        with patch.object(compare, "BATCH_ROWS", 1):
            paused = compare.inspect(left, right, CSV, KEYS, scan=scan,
                                     progress=lambda stage,n:"pause" if stage=="matching" and n else None)
        self.assertEqual(paused["status"],"paused")
        gc.collect()
        self.assertEqual(released,[True])
        self.assertEqual(scan.run(None), compare.inspect(OLD,NEW,CSV,KEYS))

    def test_cold_start_rechecks_pairs_and_never_trusts_prior_counts(self):
        old = b'id,x\n001,"a\nb"\n002,q\n003,z\n'
        new = b'x,id\n"a\nb",001\nv,004\ne,003\nq,002\n'
        full = compare.inspect(old,new,CSV,dict(id="id"),temporary=True)
        with patch.object(compare,"BATCH_ROWS",1):
            scan = compare.Scan()
            self.addCleanup(scan.close)
            reply = compare.inspect(old,new,CSV,dict(id="id"),temporary=True,scan=scan,
                progress=lambda stage,n:"pause" if stage=="matching" and n==3 else None)
            self.assertEqual(reply["status"],"paused")
            hint = scan.positions(3)
            scan.close()
        self.assertEqual(hint, b"\x01\0\0\0"+bytes(4)+b"\x03\0\0\0")
        def restart(data, packed=hint):
            return compare.inspect(old,data,CSV,dict(id="id"),temporary=True,scan=compare.Scan(packed))
        with patch.object(compare,"_match",wraps=compare._match) as real:
            self.assertEqual(restart(new),full)
            self.assertEqual([args.args[2] for args in real.call_args_list],[2,4])
        for data, packed in ((new,hint[::-1]),(new,hint[8:]+hint[4:]),(new,hint+bytes(12)),
                              (new+b'q,001\n',hint),(new+b'q,004\n',hint)):
            blocked=restart(data,packed)
            self.assertEqual(blocked["status"],"blocked")
            self.assertNotIn("matchedRows",blocked)

    def test_pause_during_matching_releases_consumed_source_bytes(self):
        import gc
        released = []
        class Snapshot(bytes):
            def __del__(self):
                released.append(True)
        scan = compare.Scan()
        self.addCleanup(scan.close)
        with patch.object(compare,"BATCH_ROWS",1):
            result = compare.inspect(Snapshot(OLD), NEW, CSV, KEYS, temporary=True, scan=scan,
                                     progress=lambda stage,n:"pause" if stage=="matching" and n else None)
        self.assertEqual(result["status"],"paused")
        gc.collect()
        self.assertEqual(released, [True])
        self.assertEqual(scan.run(None),compare.inspect(OLD,NEW,CSV,KEYS,temporary=True))

    def test_near_capacity_uses_existing_pages_without_lowering_the_memory_limit(self):
        raw = b"id,x\n"+b"".join(f"{i},Y\n".encode() for i in range(1000))
        with patch.object(compare,"INDEX_PAGES",6):
            out = compare.inspect(raw, raw, CSV, {"id":"id"})
            self.assertEqual(out.get("matchedRows"), 1000, out.get("notice"))
            duplicate = compare.inspect(raw,raw+b"11,A\n",CSV, {"id":"id"})
            self.assertIn("12、1001", duplicate["notice"])
            missing = compare.inspect(raw,b"id,x\n9,Z\n0,Y\n",CSV, {"id":"id"})
            self.assertEqual(missing["removed"][0], dict(row=2,key=["1"]))
            self.assertEqual(missing["removedRows"],998)

    def test_resume_keeps_csv_prefetch_and_duplicate_detection_across_quoted_lines(self):
        rows = [f'{i},"visit\n{i}"\r\n'.encode() for i in range(9)]
        header = b"\xef\xbb\xbfid,note\r\n"
        before = header+b"".join(rows)
        for tail in (b"", rows[-1]):
            after = header+b"".join(reversed(rows))+tail
            expected = compare.inspect(before,after,CSV,{"id":"id"})
            scan = compare.Scan()
            self.addCleanup(scan.close)
            with patch.object(compare,"BATCH_ROWS",3):
                paused = compare.inspect(before,after,CSV,{"id":"id"},progress=lambda stage,n:"pause" if n==3 else None,scan=scan)
                self.assertEqual(paused["status"],"paused")
                again = scan.run(lambda stage,n:"pause" if stage=="matching" and n==3 else None)
                self.assertEqual(again["status"],"paused")
                self.assertEqual(scan.run(None),expected)

    def test_matching_reordered_keys_does_not_rewrite_old_index_pages(self):
        statements = []
        connect = compare.sqlite3.connect
        def trace(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db
        data = b"id,y\nA,1\nB,2\nC,3\nD,4\n"
        for temporary in (False, True):
            with patch.object(compare.sqlite3, "connect", trace):
                out = compare.inspect(data, b"id,y\nD,4\nB,3\nE,1\n", CSV, {"id":"id"}, temporary=temporary)
            self.assertEqual(out["removed"], [dict(row=1,key=["A"]), dict(row=3,key=["C"])])
            self.assertEqual(out["added"], [dict(row=3,key=["E"])])
            self.assertEqual(out["changes"][0]["beforeRow"], 2)
            self.assertFalse(any(q.upper().startswith("UPDATE ") for q in statements))

    def test_duplicate_in_new_table_after_sparse_removals_reports_first_new_position(self):
        before = b"id,y\nX,1\nY,2\nZ,3\n"
        for temporary in (False, True):
            for duplicate, first in ((b"Z,2\n",1),(b"N,3\n",2)):
                result = compare.inspect(before, b"id,y\nZ,1\nN,2\nY,9\n"+duplicate, CSV, {"id":"id"}, temporary=temporary)
                self.assertIn(f"新表第 {first}、4 条", result["notice"])
                self.assertNotIn("removedRows", result)

    def test_header_preview_does_not_select_roles_or_return_observations(self):
        view = compare.inspect(OLD, NEW, CSV, None)
        self.assertEqual(view["status"], "fields")
        self.assertIsNone(view["keys"])
        self.assertEqual(view["columns"], ["sample","arm","visit","y"])
        self.assertEqual(view["removedColumns"], ["z"])
        self.assertEqual(view["addedColumns"], ["note"])
        self.assertEqual(view["beforeSha256"], hashlib.sha256(OLD).hexdigest())
        self.assertEqual(view["afterSha256"], hashlib.sha256(NEW).hexdigest())
        self.assertNotIn("changes", view)

    def test_joint_identifier_preserves_zeros_and_reports_visit_transitions_separately(self):
        view = compare.inspect(OLD, NEW, CSV, KEYS)
        self.assertEqual(view["status"], "compared")
        self.assertEqual(view["keys"], KEYS)
        self.assertEqual((view["beforeRows"],view["afterRows"],view["matchedRows"]), (4,4,3))
        self.assertEqual((view["changedRows"],view["changedCells"],view["movedRows"]), (1,1,3))
        self.assertEqual((view["addedRows"],view["removedRows"]), (1,1))
        self.assertEqual(view["added"], [dict(key=["1","A","2"],row=4)])
        self.assertEqual(view["removed"], [dict(key=["1","A","0"],row=2)])
        self.assertEqual(view["changes"], [dict(key=["001","A","1"], beforeRow=3, afterRow=2, column="y",
                                                before="9", after="6", delta="-3")])
        self.assertFalse(view["truncated"])
        self.assertEqual(json.loads(json.dumps(view)), view)

    def test_row_and_column_permutations_never_change_observations(self):
        old = b"id,g,t,y\nA,B,0,2\nA,B,1,3\n"
        new = b"g,t,y,id\nB,1,3,A\nB,0,2,A\n"
        view = compare.inspect(old, new, CSV, dict(id="id",time="t"))
        self.assertEqual(view["matchedRows"],2)
        self.assertEqual(view["movedRows"],2)
        self.assertEqual(view["changedRows"],0)
        self.assertEqual(view["addedRows"],0)
        self.assertEqual(view["removedRows"],0)

    def test_ambiguous_or_missing_keys_discard_all_provisional_results(self):
        data = b"id,y\nA,1\nB,3\n"
        for bad, reason in [(b"A,2\n","重复"),(b" ,2\n","为空"),(b",2\n","为空"),(b"X\n","格式")]:
            for left,right,side in ((data+bad,data,"旧表"),(data,data+bad,"新表")):
                view = compare.inspect(left,right,CSV,dict(id="id"))
                self.assertEqual(view["status"],"blocked")
                self.assertIn(reason,view["notice"])
                self.assertIn(side,view["notice"])
                self.assertNotIn("matchedRows",view)
                self.assertNotIn("changes",view)
        self.assertIn("重复",compare.inspect(OLD,NEW,CSV,dict(id="sample"))["notice"])
        duplicate = b"id,y\nC,9\nC,7\n"
        self.assertIn("重复",compare.inspect(data,duplicate,CSV,dict(id="id"))["notice"])

    def test_invalid_mappings_cannot_guess_or_ignore_missing_columns(self):
        for option in ({}, [], dict(id="sample",group="sample"), dict(id="z"), dict(id="note"),
                       dict(id=""), dict(id="sample", time="missing"), dict(id="sample",unknown="arm"),
                       dict(id=True), dict(id="sample", time=1),dict(id="sample", group=None)):
            self.assertEqual(compare.inspect(OLD, NEW, CSV, option)["status"], "blocked", option)
        for before in [b"id,id\n1,2\n", b"\xff,Y\n", b"X,\0\n", b""]:
            self.assertEqual(compare.inspect(before, NEW, CSV, None)["status"],"blocked")
        self.assertEqual(compare.inspect(OLD,NEW,"table.dat",None)["status"],"blocked")
        with patch.object(compare, "MAX_TABLE_BYTES", len(OLD)-1):
            self.assertEqual(compare.inspect(OLD,OLD,CSV,None)["status"],"blocked")
        with patch.object(compare, "MAX_TABLE_BYTES", len(OLD)):
            self.assertEqual(compare.inspect(OLD,OLD,CSV,None)["status"],"fields")

    def test_no_case_folding_whitespace_trimming_unicode_folding_or_date_guessing(self):
        data = "id,t,y\nA,1,1\nA ,1,2\na,1,3\nA,01,4\nＡ,1,0\nNA,1,0\n".encode()
        view = compare.inspect(data,data,CSV,dict(id="id",group="",time="t"))
        self.assertEqual(view["matchedRows"],6)
        self.assertEqual(view["keys"],dict(id="id",time="t"))
        self.assertEqual(view["changedRows"],0)

    def test_quoted_multiline_values_and_composite_delimiter_collisions(self):
        old = b'\xef\xbb\xbfid\tarm\tvalue\tobs\r\n"x|y"\tz\t9007199254740992.1\t"line\nend"\r\nx\t"y|z"\t0\t\r\n'
        new = old.replace(b"992.1",b"992.3").replace(b"0\t\r",b"0\t1\r")
        view = compare.inspect(old,new,"table.TSV",dict(id="id",group="arm"))
        self.assertEqual((view["matchedRows"],view["changedCells"]),(2,2))
        self.assertEqual(view["changes"][0]["delta"],"0.2")
        self.assertIsNone(view["changes"][1]["delta"])

    def test_bounded_examples_never_truncate_totals_or_accept_a_bad_tail(self):
        lines = [f"{i},A,2,4\n".encode() for i in range(30)]
        old = b"id,g,a,b\n"+b"".join(lines)
        new = old.replace(b",2,4",b",5,8")
        with patch.object(compare,"SAMPLES",2):
            result = compare.inspect(old,new,CSV,dict(id="id"))
            self.assertEqual(result["changedRows"],30)
            self.assertEqual(result["changedCells"],60)
            self.assertEqual(len(result["changes"]),2)
            self.assertTrue(result["truncated"])
            self.assertEqual(compare.inspect(old,new+lines[0],CSV,dict(id="id"))["status"],"blocked")
            data = compare.inspect(old,new.replace(b",A,",b",B,"),CSV,dict(id="id",group="g"))
            self.assertEqual((data["addedRows"],data["removedRows"]),(30,30))
            self.assertEqual((len(data["added"]),len(data["removed"])),(2,2))
            self.assertTrue(data["truncated"])

    def test_headers_only_missing_metrics_and_overlong_values_are_explicit(self):
        view = compare.inspect(b"id\n",b"id\n1\n",CSV,dict(id="id"))
        self.assertEqual(view["addedRows"],1)
        self.assertEqual(view["comparedColumns"],0)
        for size in (256,257):
            old = b"id,y\nx,"+b"1"*size+b"\n"
            changed = compare.inspect(old,b"id,y\nx,0\n",CSV,dict(id="id"))
            self.assertEqual(changed["changedCells"],1)
            self.assertEqual(changed["truncated"],size>256)

    def test_identifier_length_never_truncates_or_confuses_distinct_long_ids(self):
        for size in (256,257):
            table = b"id,y\n"+b"A"*size+b",2\n"
            result = compare.inspect(table,table,CSV,dict(id="id"))
            self.assertEqual(result["status"],"blocked" if size>256 else "compared")
            if size==257:
                self.assertNotIn("matchedRows",result)
                self.assertIn("256",result["notice"])

    def test_compact_paged_index_accepts_sparse_reordered_observations_within_a_small_budget(self):
        fields = ["id","arm","time"]+[f"value{i}" for i in range(16)]
        rows = [f"{i//4:04d},{'AB'[i//2%2]},{i%2}"+","*16 for i in range(1000)]
        def encode(lines):
            return ("\n".join([",".join(fields),*lines])+"\n").encode()
        before = encode(rows)
        rows[751] += "0"
        with patch.object(compare,"INDEX_PAGES",14):
            view = compare.inspect(before,encode(reversed(rows)),CSV,dict(id="id",group="arm",time="time"))
        self.assertEqual(view["status"],"compared",view.get("notice"))
        self.assertEqual((view["matchedRows"],view["movedRows"],view["changedCells"]),(1000,1000,1))
        self.assertEqual(view["changes"],[dict(key=["0187","B","1"],column="value15",beforeRow=752,
            afterRow=249,before="",after="0",delta=None)])

    def test_cross_batch_duplicates_and_missing_keys_discard_every_partial_count(self):
        data = b"id,y\n"+b"".join(f"{i},1\n".encode() for i in range(5000))
        empty = b"id,y\n"
        for old,new,side in ((data+b"0,2\n",data,"旧表"),(data,data+b"0,2\n","新表"),
                             (empty,data+b"0,2\n","新表")):
            result = compare.inspect(old,new,CSV,dict(id="id"))
            self.assertEqual(result["status"],"blocked")
            self.assertIn(side+"第 1、5001 条",result["notice"])
            self.assertNotIn("changedRows",result)
        for bad in [b",1\n",b"42,\0\n",b"4\0,3\n",b"44\n"]:
            result = compare.inspect(data,data+bad,CSV,dict(id="id"))
            self.assertEqual(result["status"],"blocked")
            self.assertNotIn("changes",result)

    def test_batches_limit_both_row_count_and_packed_byte_size(self):
        rows = [(i,b"k",b"x"*width) for i,width in enumerate((0,0,0,1,5,5,1,3),1)]
        with patch.object(compare,"BATCH_ROWS",3), patch.object(compare,"BATCH_BYTES",6):
            batches = list(compare._batches(rows))
        self.assertEqual([[pos for key,pos,value in batch] for batch in batches],[[1,2,3],[4],[5],[6],[7,8]])

    def test_ephemeral_index_matches_exact_results_without_raw_keys_or_cells_in_sql(self):
        statements = []
        connect = compare.sqlite3.connect
        def open_index(name):
            db = connect(name)
            db.set_trace_callback(statements.append)
            self.assertEqual(name,"")
            return db
        for old,new in [(OLD,NEW),(NEW,OLD)]:
            expected = compare.inspect(old,new,CSV,KEYS)
            with patch.object(compare.sqlite3,"connect",side_effect=open_index):
                actual = compare.inspect(old,new,CSV,KEYS,temporary=True)
            self.assertEqual(actual.pop("indexMode"),"temporary")
            self.assertEqual(actual,expected)
        log = "\n".join(statements).lower()
        self.assertNotIn(b"001\x00A\x000".hex(),log)
        self.assertNotIn("x'39'",log)
        self.assertIn("insert",log)
        for bad in [1,"on",None,{}]:
            with patch.object(compare.sqlite3,"connect",side_effect=AssertionError("unexpected index")):
                self.assertEqual(compare.inspect(OLD,NEW,CSV,KEYS,temporary=bad)["status"],"blocked")

    def test_memory_pressure_never_enables_disk_implicitly(self):
        raw = b"id,value\n"+b"".join(f"{i},2\n".encode() for i in range(1000))
        with patch.object(compare,"INDEX_PAGES",2):
            self.assertEqual(compare.inspect(raw,raw,CSV,dict(id="id"))["status"],"blocked")
            self.assertEqual(compare.inspect(raw,raw,CSV,dict(id="id"),temporary=True)["matchedRows"],1000)
        for old,new in ((OLD+OLD.splitlines(keepends=True)[1],NEW),(OLD,NEW+NEW.splitlines(keepends=True)[1])):
            blocked = compare.inspect(old,new,CSV,KEYS,temporary=True)
            self.assertEqual(blocked["status"],"blocked")
            self.assertNotIn("matchedRows",blocked)

    def test_temporary_cap_is_independent_and_recovery_returns_exact_counts(self):
        data=b"id,y\n"+b"".join(f"{i},1\n".encode() for i in range(1000))
        with patch.object(compare,"TEMP_INDEX_PAGES",2):
            failed=compare.inspect(data,data,CSV,dict(id="id"),temporary=True)
            self.assertEqual(failed["status"],"blocked")
            self.assertNotIn("matchedRows",failed)
            self.assertEqual(compare.inspect(data,data,CSV,dict(id="id"))["matchedRows"],1000)
        self.assertEqual(compare.inspect(data,data,CSV,dict(id="id"),temporary=True)["matchedRows"],1000)

    def test_hashed_key_collision_cannot_cross_associate_two_distinct_observations(self):
        with patch.object(compare._PrivateRows,"token",return_value=123):
            bad=compare.inspect(b"id,y\n001,9\n",b"id,y\n1,11\n",CSV,dict(id="id"),temporary=True)
            self.assertEqual(bad["status"],"blocked")
            self.assertNotIn("changes",bad)

    def test_temporary_index_keeps_only_integer_addresses_and_positions_in_sql(self):
        from contextlib import closing
        with closing(compare.sqlite3.connect('')) as db:
            private = compare._PrivateRows()
            rows = ((n, str(n).encode(), b"private-value") for n in range(1,10001))
            list(compare._index(db, rows, private))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM items").fetchone()[0], 10000)
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(items)")], ["k","old"])
            self.assertEqual(db.execute("SELECT DISTINCT typeof(k),typeof(old) FROM items").fetchall(),
                             [("integer","integer")])
            self.assertLess(db.execute("PRAGMA page_count").fetchone()[0], 75)

    def test_one_address_cannot_pair_different_keys_even_after_a_saved_prefix(self):
        old, new = b"id,v\n001,7\n002,2\n", b"id,v\n001,7\n003,2\n"
        import struct
        token = compare._PrivateRows.token
        def collide(index, key):
            return token(index, b"002" if key==b"003" else key)
        with patch.object(compare._PrivateRows, "token", collide):
            valid = compare.inspect(old,old,CSV,{"id":"id"},temporary=True,
                                    scan=compare.Scan(struct.pack("<I",1)))
            self.assertEqual(valid["matchedRows"],2)
            self.assertEqual(valid["changedCells"],0)
            result = compare.inspect(old,new,CSV,{"id":"id"},temporary=True,
                                     scan=compare.Scan(struct.pack("<I",1)))
        self.assertEqual(result["status"],"blocked")
        self.assertIn("不符",result["notice"])
        self.assertNotIn("matchedRows",result)

    def test_new_only_address_collision_does_not_claim_a_confirmed_duplicate(self):
        old, new = b"id,v\n001,7\n", b"id,v\n003,3\n004,4\n"
        def collide(index, key):
            return 1 if key == b"001" else 2
        with patch.object(compare._PrivateRows, "token", collide):
            result = compare.inspect(old,new,CSV,{"id":"id"},temporary=True)
        self.assertEqual(result["status"],"blocked")
        self.assertIn("索引地址冲突",result["notice"])
        self.assertNotIn("matchedRows",result)

    def test_temporary_duplicate_across_batches_and_sparse_removals_have_original_positions(self):
        old = b"id,v\n"+b"".join(f"{i},1\n".encode() for i in range(5000))
        out = compare.inspect(old+b"0,9\n",old,CSV,{"id":"id"},temporary=True)
        self.assertIn("1、5001",out["notice"])
        out = compare.inspect(old,b"id,v\n2,9\n4999,2\n",CSV,{"id":"id"},temporary=True)
        self.assertEqual(out["removedRows"],4998)
        self.assertEqual([row["row"] for row in out["removed"][:3]], [1,2,4])
        self.assertEqual(out["removed"][-1],dict(row=41,key=["40"]))

    def test_memory_cap_returns_no_incomplete_result(self):
        raw = b"id,value\n"+b"".join(f"{i},2\n".encode() for i in range(1000))
        with patch.object(compare,"INDEX_PAGES",2):
            view = compare.inspect(raw,raw,CSV,dict(id="id"))
            self.assertEqual(view["status"],"blocked")
            self.assertIn("索引",view["notice"])
            self.assertNotIn("changedRows",view)
