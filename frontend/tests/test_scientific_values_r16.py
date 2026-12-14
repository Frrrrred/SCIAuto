"""Calibrated file reads, full-frame statistics and unit-preserving summaries."""
import json
from decimal import Decimal
import unittest
from workbench import compaction,csv_figure,science_sequences,science_volumes
import local_science_studio as studio


class ScientificValues(unittest.TestCase):
    def test_nifti_scale_agrees_with_normal_reader(self):
        import struct
        header=bytearray(352)
        struct.pack_into("<i",header,0,348)
        struct.pack_into("<8h",header,40,3,3,4,5,1,1,1,1)
        struct.pack_into("<hh",header,70,4,16)
        struct.pack_into("<8f",header,76,*([1]*8))
        struct.pack_into("<fff",header,108,352,2,10)
        header[344:348]=b"n+1\0"
        raw=bytes(header)+struct.pack("<60h",*([3]*60))
        for result in (science_volumes.inspect(raw,"nifti",{}),science_volumes.inspect_mmap(raw,"nifti",{})):
            self.assertEqual((result["selectedValue"],result["stats"]["mean"]),(16,16))

    def test_full_frame_statistics_keep_isolated_signed_extrema(self):
        import numpy as np
        frame=np.zeros((203,207,209),dtype="i1")
        frame[1,1,1]=99
        frame[3,1,1]=-11
        result=science_volumes._render_volume_slices(frame,{},{"sliceX":1,"sliceY":1,"sliceZ":1},strided_stats=True)
        stats=result["stats"]
        self.assertEqual((stats["min"],stats["max"],stats["finiteCount"],result["selectedValue"]),(-11,99,frame.size,99))
        self.assertAlmostEqual(stats["mean"],88/frame.size)

    def test_csv_extremes_and_sampling(self):
        for number in ("1e-34","1e100"):
            report,figure=csv_figure.prepare("j",[{"name":"a.csv","text":"v\n"+number} ],{"attachment":"a.csv","column":"v"})
            self.assertEqual(Decimal(json.loads(report)["mean"]),Decimal(number))
            self.assertIn("<circle",figure[2])
        values=[Decimal(0)]*5000
        values[3]=Decimal(17)
        self.assertIn("4: 17",csv_figure.plot(values,"v"))

    def test_rates_cannot_share_evidence(self):
        for left,right in (("1/h","1/s"),("/h","/s"),("g per week","g per day"),("每周","每日")):
            for unit,expected in ((right,False),(left,True)):
                tool={"callId":"measurement","isError":False,"value":json.dumps({"ok":True,"stdout":"rate=2.5 "+unit})}
                record={"role":"assistant","turn":"t","tool":tool,"content":"rate=2.5 "+left}
                out=compaction.build_scientific_compaction_state([record])["state"]["keyNumbers"]
                self.assertEqual(out[0]["verified"],expected,(left,unit))

    def test_mass_denominator_and_structured_statistics(self):
        def state(claim, tool):
            return compaction.build_scientific_compaction_state(
                [{"role": "assistant", "turn": "t", "content": claim, "tool": tool}])["state"]
        for observed, expected in (("mg kg-1", True), ("mg/kg", True), ("mg kg⁻¹", True),
                                   ("mg L-1", False), ("mg", False), ("mg unknown-1", False)):
            tool = {"callId": "c", "value": json.dumps({"ok": True, "stdout": "dose=5 " + observed})}
            with self.subTest(observed=observed):
                self.assertIs(state("dose=5 mg kg-1", tool)["keyNumbers"][0]["verified"], expected)
        args = {"attachment": "d.csv", "column": "mean=99"}
        raw, _ = csv_figure.prepare("j", [{"name": "d.csv", "text": "mean=99\n2\n3"}], args)
        tool = {"name": csv_figure.NAME, "callId": "csv", "value": raw}
        result = state("mean=2.5; sum=5; rows=2; mean=99", tool)
        self.assertEqual([v["verified"] for v in result["keyNumbers"]], [True, True, True, False])
        self.assertEqual(result["activeDatasets"][0]["sha256"], json.loads(raw)["inputSha256"])
        for card in (dict(tool, name="other"), dict(tool, isError=True),
                     dict(tool, value=json.dumps(dict(json.loads(raw), mean="expected 2.5")))):
            self.assertFalse(state("mean=2.5", card)["keyNumbers"][0]["verified"])

    def test_notebook_decimal_results(self):
        from workbench import column_notebook
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        def execute(book, guard):
            namespace = {}
            for idx, cell in enumerate(book["cells"], 1):
                with redirect_stdout(StringIO()) as out:
                    exec(cell["source"], namespace)
                cell.update(execution_count=idx, outputs=[dict(name="stdout", text=out.getvalue())])
            book["metadata"]["sciauto"] = {"kernelExited": True}
            return book
        cases = [("0.1\n0\n0", "0.0333333333333"), ("1e-13\n0\n0", "0.0000000000000333333333333"),
                 ("0.3\n0\n0", "0.1"), ("1e100\n1\n-1e100", "0.333333333333")]
        for rows, mean in cases:
            files, args = [{"name": "d.csv", "text": "x\n" + rows}], {"attachment": "d.csv", "column": "x"}
            with self.subTest(rows=rows), patch.object(column_notebook, "run_kernel", execute):
                result, _ = column_notebook.prepare(files, args, lambda: None)
                self.assertEqual(result["mean"], mean)
                self.assertEqual(json.loads(csv_figure.prepare("job", files, args)[0])["sum"], result["sum"])

    def test_reproduction_binds_target_and_current_input(self):
        import hashlib
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from workbench.academic_closures import generate_rigor_repro_bundle
        digest = lambda b: hashlib.sha256(b).hexdigest()
        code = "print('A')"
        target = "sciauto_run_python:sha256:" + digest(code.encode())
        call = dict(tool="sciauto_run_python", args={"code": code}, inputs={"d.csv": digest(b"x")},
                    result={"ok": True, "exitCode": 0})
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "d.csv")
            path.write_bytes(b"x")
            def status(command, receipt):
                return generate_rigor_repro_bundle(Path(tmp), target_command=command, publish=False,
                    execution={"run":"A", "digest":digest(b"A"), "executions":[receipt]})["status"]
            self.assertEqual(status("python different_B.py", call), "prepared_not_run")
            self.assertEqual(status(target, call), "run_evidence_verified")
            self.assertEqual(status(target, dict(call, inputs=None)), "prepared_not_run")
            path.write_bytes(b"changed")
            self.assertEqual(status(target, call), "prepared_not_run")

    def test_cif_loop_values_follow_headers_across_lines(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from workbench.plot_data import DataError
        header = "data_sites\nloop_\n" + "\n".join(
            "_atom_site." + key for key in ("label_atom_id", "type_symbol", "Cartn_x", "Cartn_y", "Cartn_z")
        ) + "\n"
        oxygen, silicon = "'oxygen one' O 1 2 3", "Si1 Si 4 5 6"
        expected = [("oxygen one", "O", 1, 2, 3), ("Si1", "Si", 4, 5, 6)]
        with TemporaryDirectory() as directory:
            file = Path(directory, "sample.cif")
            for body in (oxygen + "\n" + silicon, oxygen + " " + silicon,
                         "'oxygen one' O\n1 2 3 Si1 Si 4\n5 6 # end"):
                file.write_text(header + body, encoding="utf-8")
                atoms = studio.inspect_workspace_file(directory, file.name)["atoms"]
                self.assertEqual([(a["name"], a["element"], a["x"], a["y"], a["z"]) for a in atoms], expected)
            for body in ("", oxygen + "\nSi1 Si", "'unfinished"):
                file.write_text(header + body, encoding="utf-8")
                with self.assertRaises(DataError):
                    studio.inspect_workspace_file(directory, file.name)

    def test_fractional_cif_and_deep_tree_json(self):
        cif="data_a\n_cell_length_a 10\n_cell_length_b 10\n_cell_length_c 10\n_cell_angle_alpha 90\n_cell_angle_beta 90\n_cell_angle_gamma 90\nloop_\n_atom_site_label\n_atom_site_type_symbol\n_atom_site_fract_x\n_atom_site_fract_y\n_atom_site_fract_z\nC1 C 0.5(1) 0.25 0\n"
        atoms=studio._parse_cif_molecule(cif,{})[0]
        self.assertAlmostEqual(atoms[0]["x"],5.)
        self.assertAlmostEqual(atoms[0]["y"],2.5)
        text="("*600+"A"+"".join(",B"+str(i)+")" for i in range(600))+";"
        result=json.loads(json.dumps(science_sequences.newick(text)))
        self.assertEqual(result["leafCount"],601)

    def test_stream_threshold_reaches_real_sparse_peak(self):
        import tempfile,struct
        from pathlib import Path
        n=646
        header=bytearray(1024)
        for fmt,offset,values in (("<4i",0,(n,n,n,0)),("<3i",64,(1,2,3)),("<3i",28,(n,n,n)),("<3f",40,(n,n,n)),("<3f",52,(90,90,90))):
            struct.pack_into(fmt,header,offset,*values)
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/"peak.mrc"
            with file.open("wb") as stream:
                stream.write(header);stream.truncate(1024+n**3)
                stream.seek(1024+n*n+n+1);stream.write(bytes([99]))
            sample=studio.inspect_workspace_file(folder,file.name,{"sliceX":1,"sliceY":1,"sliceZ":1})
            self.assertTrue(sample["streamed"])
            self.assertEqual((sample["selectedValue"],sample["stats"]["max"]),(99,99))
            self.assertEqual(sample["stats"]["mean"],99/n**3)
