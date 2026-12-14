"""Behavioral regressions for array attachments in the Studio right pane."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FIXTURE_ROOT as _FIXTURE_ROOT, FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scipy.io import savemat
from local_backend import Library
import local_science_studio as studio
from workbench import science_arrays
from workbench.plot_data import DataError

SAMPLES = _FIXTURE_ROOT/"reports/v5/workstation/arrays/samples"


def saved(a):
    out = io.BytesIO()
    np.save(out, a)
    return out.getvalue()


def preview(raw, extension=".npy", **options):
    result = science_arrays.inspect(raw, extension, options)
    return json.loads(json.dumps(result, allow_nan=False))


class TestArrayViewer(unittest.TestCase):
    def test_all_sixty_observations_against_coordinate_oracle(self):
        raw = (SAMPLES/"observations.npy").read_bytes()
        special = {(0,0,1,2):"NaN", (1,0,1,1):"+Inf", (1,2,0,4):"-Inf", (0,1,0,0):0}
        for i in range(2):
            for j in range(3):
                d = preview(raw, index=[i,j])
                for r in range(2):
                    for c in range(5):
                        self.assertEqual(d["slice"][r][c],special.get((i,j,r,c),1000*i+100*j+10*r+c+0.25))
                self.assertEqual(d["nanCount"],3)
                self.assertEqual(sum(d["nonfinite"].values()),sum(isinstance(x,str) for row in d["slice"] for x in row))
        self.assertEqual(preview(raw,index=[1])["slice"],preview(raw,index=[0,1])["slice"])

    def test_byte_order_and_layout_independently(self):
        a = np.arange(60).reshape(2,3,2,5)+0.25
        for order in ("C","F"):
            for endian in ("<",">"):
                d=preview(saved(a.astype(endian+"f8", order=order)),index=[1,2])
                self.assertEqual((d["order"],d["dtype"],d["slice"]),(order,endian+"f8",a[1,2].tolist()))

    def test_npz_coordinates_and_reset_to_new_rank(self):
        raw=(SAMPLES/"pair.npz").read_bytes()
        for i in (0,1):
            d=preview(raw,".npz",dataset="calibration.npy",index=[i])
            self.assertEqual((d["shape"],d["dtype"],d["order"]),([2,3,5],">i2","F"))
            self.assertEqual(d["slice"],[[100*i+10*r+c-95 for c in range(5)] for r in range(3)])
        self.assertEqual(preview(raw,".npz",dataset="measurements.npy")["index"],[0,0])
        with self.assertRaises(DataError):
            preview(raw,".npz",dataset="missing")

    def test_mixed_npz_and_mat_default_to_real_data_and_explain_unsupported_member(self):
        n=io.BytesIO()
        np.savez(n,labels=["sample A"],signal=[13,29])
        m=io.BytesIO()
        savemat(m,{"phasor":np.array([1+2j]),"signal":[13,29],"mask":np.array([[True,False]])})
        for raw,ext,valid,unsupported in ((n.getvalue(),".npz","signal.npy","labels.npy"),
                                            (m.getvalue(),".mat","signal","phasor")):
            d=preview(raw,ext)
            self.assertEqual((d["dataset"],d["slice"]),(valid,[[13,29]]))
            error=preview(raw,ext,dataset=unsupported)
            self.assertFalse(error["ok"])
            self.assertIn(valid,error["arrays"])
            self.assertNotIn("slice",error)
        mask=preview(m.getvalue(),".mat",dataset="mask")
        self.assertEqual((mask["dtype"],mask["slice"],mask["levels"]),("|b1",[[True,False]],[[1,0]]))

    def test_empty_scalar_singleton_and_invalid_indices(self):
        self.assertEqual(preview(saved(np.empty((0,3))))["slice"],[])
        self.assertEqual(preview(saved(np.array(17)))["slice"],[[17]])
        raw=(SAMPLES/"single-axis.npy").read_bytes()
        self.assertEqual(preview(raw,index=[1,0])["slice"][2][4],124)
        for wrong in ([2,0],[1,1],[-1,0],[True,0],[0,0,0],["1",0]):
            with self.assertRaises(DataError):
                preview(raw,index=wrong)

    def test_whole_file_statistics_and_sampled_coordinates(self):
        data=np.arange(80*90,dtype=float).reshape(80,90)
        data[4,4]=np.nan
        result=preview(saved(data),index=[0])
        rows,cols=result["sampleCoordinates"].values()
        self.assertEqual((rows[-1],cols[-1],result["slice"][-1][-1]),(79,89,7199))
        self.assertEqual((result["nanCount"],result["statsScope"],result["nonfiniteScope"]),(1,"dataset","displayed"))
        self.assertAlmostEqual(result["stats"]["mean"],np.nanmean(data))
        d=preview(saved(np.array([np.nan,np.inf,-np.inf])))
        self.assertEqual(d["stats"],{"min":None,"max":None,"mean":None})
        self.assertEqual(d["levels"],[[None,None,None]])

    def test_exact_integer_readout_and_color_scale(self):
        d=preview(saved(np.array([2**60,2**60+1],dtype="int64")))
        self.assertEqual(d["slice"],[[str(2**60),str(2**60+1)]])
        self.assertEqual(d["levels"],[[0,1]])
        extreme=preview(saved(np.array([-1.7e308,0,1.7e308])))
        self.assertEqual(extreme["levels"],[[0,0.5,1]])

    def test_reject_truncation_and_unsupported_types(self):
        for name in ("structured.npy","truncated.npy"):
            with self.assertRaises(DataError):
                preview((SAMPLES/name).read_bytes())

    def test_attachment_digest_and_authorized_file_handle(self):
        raw=(SAMPLES/"observations.npy").read_bytes()
        sha=hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            library = Library(Path(folder), [])
            info = library.create("arrays")
            path = Path(info["workdir"]) / "data.npy"
            path.write_bytes(raw)
            with self.assertRaisesRegex(DataError, "版本"):
                studio.inspect_workspace_file(path.parent, path.name, expected_sha="0"*64)
            item = next(row for row in library.members(info["id"], "")["items"] if row["name"] == path.name)
            item["sha256"] = sha
            self.assertTrue(item["ticket"])
            with library.selected(info["id"]) as (project, lease, _):
                with patch.object(Path, "open", side_effect=AssertionError("reopened pathname")):
                    result = studio.inspect_project_member(project, lease, library.member_key, item, {"index": [1, 0]})
                    self.assertEqual(result["slice"][0][0], 1000.25)
                    with patch.object(project, "check", side_effect=[None, PermissionError("lease expired")]) as check:
                        with self.assertRaisesRegex(PermissionError, "expired"):
                            studio.inspect_project_member(project, lease, library.member_key, item)
                        self.assertEqual(check.call_count, 2)
