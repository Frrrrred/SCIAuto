"""Reference values for the Studio volume viewer. All data are synthetic."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FIXTURE_ROOT as _FIXTURE_ROOT, FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import math
from pathlib import Path
import struct
import tempfile
import unittest

from local_science_studio import inspect_workspace_file

PROJECT=_FIXTURE_ROOT
SAMPLES=PROJECT/"reports/v5/workstation/volumes/samples"


def dicom_bytes(rows,cols,values,*,frames=1):
    def tag(g,e,vr,value):
        if len(value)%2:
            value+=b"\0" if vr=="UI" else b" "
        head=struct.pack("<HH",g,e)+vr.encode()
        if vr in ("OB","OW"):
            head+=b"\0\0"+struct.pack("<I",len(value))
        else:
            head+=struct.pack("<H",len(value))
        return head+value
    elements=[tag(2,16,"UI",b"1.2.840.10008.1.2.1"),
              tag(32,50,"DS",b"10\\20\\30"),tag(32,55,"DS",b"1\\0\\0\\0\\1\\0"),
              tag(40,2,"US",struct.pack("<H",1)),tag(40,4,"CS",b"MONOCHROME2"),
              tag(40,16,"US",struct.pack("<H",rows)),tag(40,17,"US",struct.pack("<H",cols)),
              tag(40,48,"DS",b"2\\3")]
    if frames>1:
        elements.insert(1,tag(24,136,"DS",b"5"))
        elements.insert(6,tag(40,8,"IS",str(frames).encode()))
    for element,num in [(256,16),(257,16),(258,15),(259,1)]:
        elements.append(tag(40,element,"US",struct.pack("<H",num)))
    elements.append(tag(0x7fe0,16,"OW",struct.pack("<"+"h"*len(values),*values)))
    return bytes(128)+b"DICM"+b"".join(elements)


def mapped_mrc(nx=5,big=True):
    order=">" if big else "<"
    h=bytearray(1024)
    struct.pack_into(order+"10i",h,0,3,4,nx,1,0,0,0,10,6,8)
    struct.pack_into(order+"6f",h,40,20,18,32,90,90,90)
    struct.pack_into(order+"3i",h,64,2,3,1)
    struct.pack_into(order+"3f",h,196,6,12,20)
    h[208:212]=b"MAP "
    h[212:214]=b"\x11\x11" if big else b"DD"
    values=[100*x+10*y+z for x in range(nx) for z in range(4) for y in range(3)]
    return bytes(h)+struct.pack(order+"h"*len(values),*values)


def world(meta,pos):
    return [round(row[3]+sum(v*c for v,c in zip(pos,row)),6) for row in meta["affine"][:3]]


class VolumeContracts(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))

    def view(self,name,data,**opts):
        (self.root/name).write_bytes(data)
        return inspect_workspace_file(self.root,name,opts)

    def test_nonsquare_dicom_signed_pixels_and_spacing(self):
        for rows,cols,values in [(2,3,[-8,-3,0,6,12,101]),(3,2,[23,31,45,-4,61,78])]:
            with self.subTest(rows=rows):
                info=self.view("pixel.dcm",dicom_bytes(rows,cols,values))
                self.assertEqual(info["dimensions"],[cols,rows,1])
                self.assertEqual(info["slices"]["xy"],[values[r*cols:(r+1)*cols] for r in range(rows)])
                self.assertEqual(info["spacing"],[3,2,None])
                self.assertEqual(world(info,(1,1,0)),[-13,-22,30])

    def test_both_nifti_files_match_independent_world_coordinate_oracles(self):
        cases=[("非对称场.nii",(3,9,2),[-2.5,6,-5]),("位移对照.nii.gz",(4,8,5),[1.25,4,2.5])]
        for file,(x,y,z),xyz in cases:
            with self.subTest(file=file):
                rec=self.view(file,(SAMPLES/file).read_bytes(),sliceX=x,sliceY=y,sliceZ=z)
                self.assertEqual(rec["unit"],"mm")
                self.assertEqual(world(rec,(x,y,z)),xyz)
                self.assertEqual([rec["slices"][s][r][c] for s,r,c in [("xy",y,x),("xz",z,x),("yz",z,y)]],[224]*3)
                self.assertEqual(rec["selectedValue"],224)

    def test_mrc_permutation_big_endian_physical_axes_and_spacing(self):
        rec=self.view("mapped.mrc",mapped_mrc(),sliceX=3,sliceY=2,sliceZ=1)
        self.assertEqual(rec["dimensions"],[5,3,4])
        self.assertEqual(rec["spacing"],[2,3,4])
        self.assertEqual(world(rec,(3,2,1)),[12,18,24])
        self.assertEqual([rec["slices"][s][r][c] for s,r,c in [("xy",2,3),("xz",1,3),("yz",1,2)]],[321]*3)

    def test_downsampled_coordinates_include_last_original_voxel(self):
        rec=self.view("wide.mrc",mapped_mrc(80,False),sliceY=2,sliceZ=1)
        cols=rec["sampleCoordinates"]["xy"]["cols"]
        self.assertEqual((len(cols),cols[-1]),(64,79))
        self.assertEqual(rec["slices"]["xy"][-1][-1],7921)

    def test_invalid_inputs_have_no_placeholder_slice(self):
        for name in ("bad.dcm","bad.mrc","bad.nii"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.view(name,b"truncated")

    def test_native_multiframe_dicom_preserves_layer_order_and_world_coordinates(self):
        raw=dicom_bytes(2,3,[1,2,3,4,5,6,21,22,23,24,25,26],frames=2)
        result=self.view("layers.dcm",raw,sliceX=2,sliceY=1,sliceZ=1)
        self.assertEqual(result["dimensions"],[3,2,2])
        self.assertEqual(result["spacing"],[3,2,5])
        self.assertEqual(result["selectedValue"],26)
        self.assertEqual(world(result,(2,1,1)),[-16,-22,35])
        self.assertEqual(result["slices"]["xz"][1][2],26)
        self.assertEqual(result["slices"]["yz"][0][1],6)

    def test_staged_volume_identity_is_checked_before_decoding(self):
        from hashlib import sha256
        path=self.root/"same.mrc"
        initial=mapped_mrc()
        expected=sha256(initial).hexdigest()
        path.write_bytes(initial)
        self.assertEqual(inspect_workspace_file(self.root,"same.mrc",expected_sha=expected)["dimensions"],[5,3,4])
        path.write_bytes(mapped_mrc(6))
        with self.assertRaisesRegex(ValueError,"版本已变"):
            inspect_workspace_file(self.root,"same.mrc",expected_sha=expected)
