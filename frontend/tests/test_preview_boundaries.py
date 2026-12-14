"""Small synthetic inputs exercise resource checks at the public parser boundaries."""
import gzip
from importlib.util import find_spec
import io
import struct
import sys
import unittest
import zipfile
from unittest.mock import PropertyMock, patch

from workbench import archive_budget, array_decode, ooxml_parts, science_molecules, science_volumes, volume_decode
from test_remediation_volumes import dicom_bytes


def archive(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as writer:
        for name, data in entries:
            writer.writestr(name, data)
    return buf.getvalue()


def nifti():
    header = bytearray(352)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, 3, 2, 2, 1, 1, 1, 1, 1)
    struct.pack_into("<hh", header, 70, 4, 16)
    struct.pack_into("<8f", header, 76, *([1] * 8))
    struct.pack_into("<fff", header, 108, 352, -2, 10)
    header[344:348] = b"n+1\0"
    return bytes(header) + struct.pack("<4h", -2, 0, 3, 4)


class PreviewBoundaries(unittest.TestCase):
    def test_zip_directory_rejected_before_zipfile(self):
        raw = archive([("one", b"x"), ("two", b"y")])
        real_budget = archive_budget.ArchiveBudget
        def small(**opts):
            return real_budget(members=1)
        for extension in (".docx", ".pptx", ".npz"):
            with self.subTest(extension=extension), patch.object(archive_budget, "ArchiveBudget", small), \
                    patch.object(array_decode, "ArchiveBudget", small), \
                    patch.object(zipfile, "ZipFile", side_effect=AssertionError("premature ZipFile")):
                with self.assertRaisesRegex(ValueError, "目录超限"):
                    if extension == ".npz":
                        array_decode.decode(raw, extension, {})
                    else:
                        science_molecules.parse_office_or_drawio(raw, extension)

    @unittest.skipUnless(find_spec("numpy"), "requires NumPy")
    def test_npz_includes_non_array_files_in_expansion_budget(self):
        import numpy as np
        array = io.BytesIO()
        np.save(array, np.array([[12, 31]], dtype="i2"))
        value = array.getvalue()
        raw = archive([("values.npy", value), ("notice", b"abc")])
        for extra in (2, 3):
            limit = len(value) + extra
            with patch.object(array_decode, "ArchiveBudget", return_value=archive_budget.ArchiveBudget(expanded=limit)):
                if extra == 2:
                    with self.assertRaisesRegex(ValueError, "展开字节超限"):
                        array_decode.decode(raw, ".npz", {})
                else:
                    result = array_decode.decode(raw, ".npz", {})
                    self.assertEqual(result["dataset"], "values.npy")

    def test_shared_office_text_and_nodes_and_repeated_part(self):
        slides = b'<p xmlns:r="urn:r"><sldId r:id="a"/><sldId r:id="b"/></p>'
        rels = b'<rels><r Id="a" Target="slides/a.xml"/><r Id="b" Target="slides/b.xml"/></rels>'
        page = b"<slide><p><t>abc</t></p></slide>"
        def bundle(relationships):
            return archive([("ppt/presentation.xml", slides), ("ppt/_rels/presentation.xml.rels", relationships),
                            ("ppt/slides/a.xml", page), ("ppt/slides/b.xml", page)])
        view = science_molecules.parse_office_or_drawio
        self.assertEqual([s["lines"] for s in view(bundle(rels), ".pptx")["slides"]], [["abc"], ["abc"]])
        with patch.object(ooxml_parts, "MAX_NODES", 11), self.assertRaisesRegex(ValueError, "节点"):
            view(bundle(rels), ".pptx")
        with patch.object(ooxml_parts, "MAX_OUTPUT_CHARS", 37), self.assertRaisesRegex(ValueError, "文本超限"):
            view(bundle(rels), ".pptx")
        with self.assertRaisesRegex(ValueError, "重复"):
            view(bundle(rels.replace(b"slides/b.xml", b"slides/a.xml")), ".pptx")
        doc = archive([("word/document.xml", b"<doc><p><t>abc</t></p><p><t>DEF</t></p></doc>")])
        with patch.object(ooxml_parts, "MAX_OUTPUT_CHARS", 3):
            self.assertEqual(view(doc, ".docx", {"maxParagraphs":1})["totalParagraphs"], 2)
            with self.assertRaisesRegex(ValueError, "文本超限"):
                view(doc, ".docx")

    @unittest.skipUnless(find_spec("pydicom") and find_spec("numpy"), "requires pydicom and NumPy")
    def test_dicom_budget_before_pixels_and_native_calibration(self):
        import pydicom
        raw = dicom_bytes(20, 10, [1])
        with patch.object(volume_decode, "PEAK_LIMIT", 2 * len(raw) + 10), \
                patch.object(pydicom.dataset.Dataset, "pixel_array", new_callable=PropertyMock) as allocation:
            with self.assertRaisesRegex(ValueError, "pixel data exceeds"):
                volume_decode.dicom(raw)
            allocation.assert_not_called()
        ds = pydicom.dcmread(io.BytesIO(dicom_bytes(2, 2, [-2, 0, 3, 4])))
        ds.RescaleSlope, ds.RescaleIntercept = -2.0, 10.0
        for uid in (pydicom.uid.ExplicitVRLittleEndian, pydicom.uid.DeflatedExplicitVRLittleEndian):
            ds.file_meta.TransferSyntaxUID = uid
            stream = io.BytesIO()
            ds.save_as(stream)
            result = science_volumes.inspect(stream.getvalue(), "dicom", {"sliceX":0,"sliceY":0})
            self.assertEqual(result["selectedValue"], 14)
            self.assertEqual(result["stats"]["mean"], 7.5)
            self.assertEqual(result["spacing"][:2], [3, 2])

    @unittest.skipUnless(find_spec("pydicom") and find_spec("numpy"), "requires pydicom and NumPy")
    def test_compressed_frame_and_scaled_statistics(self):
        import numpy as np
        import pydicom
        ds = pydicom.dcmread(io.BytesIO(dicom_bytes(2, 2, [1, 2, 3, 4])))
        ds.compress(pydicom.uid.RLELossless, generate_instance_uid=False)
        stream = io.BytesIO()
        ds.save_as(stream)
        voxels, _ = volume_decode.dicom(stream.getvalue())
        self.assertEqual(int(voxels.max()), 4)
        ds.Rows = 1
        stream = io.BytesIO()
        ds.save_as(stream)
        with patch.object(pydicom.dataset.Dataset, "pixel_array", new_callable=PropertyMock) as allocation:
            with self.assertRaisesRegex(ValueError, "RLE length"):
                volume_decode.dicom(stream.getvalue())
            allocation.assert_not_called()
        stats = science_volumes._compute_exact_frame_stats(np.array([0, 1, 2]), 1e308, 0)
        self.assertEqual((stats["finiteCount"], stats["mean"]), (2, 5e307))

    @unittest.skipUnless(find_spec("PIL") and find_spec("pydicom") and find_spec("numpy"), "requires Pillow, pydicom and NumPy")
    def test_jpeg_frame_geometry_checked_before_codec(self):
        import pydicom
        from pydicom.encaps import encapsulate
        from PIL import Image
        ds = pydicom.dcmread(io.BytesIO(dicom_bytes(32, 32, [7] * 1024)))
        ds.BitsAllocated = ds.BitsStored = 8
        ds.HighBit, ds.PixelRepresentation = 7, 0
        for fmt, syntax, options in (("JPEG", pydicom.uid.JPEGBaseline8Bit, {}),
                                     ("JPEG2000", pydicom.uid.JPEG2000Lossless, {"no_jp2":True})):
            frame = io.BytesIO()
            Image.new("L", (32, 32), 7).save(frame, format=fmt, **options)
            ds.file_meta.TransferSyntaxUID = syntax
            ds.PixelData = encapsulate([frame.getvalue()])
            ds["PixelData"].is_undefined_length = True
            ds.Rows = 32
            stream = io.BytesIO()
            ds.save_as(stream)
            pixels, _ = volume_decode.dicom(stream.getvalue())
            self.assertEqual((pixels.shape, int(pixels.max())), ((32, 32, 1), 7))
            ds.Rows = 16
            stream = io.BytesIO()
            ds.save_as(stream)
            with patch.object(pydicom.dataset.Dataset, "pixel_array", new_callable=PropertyMock) as allocation:
                with self.assertRaisesRegex(ValueError, "Encoded DICOM frame"):
                    volume_decode.dicom(stream.getvalue())
                allocation.assert_not_called()

    @unittest.skipUnless(find_spec("nibabel") and find_spec("numpy"), "requires nibabel and NumPy")
    def test_nifti_native_fallback_gzip_and_mapped_values(self):
        import nibabel
        import numpy as np
        raw = nifti()
        for module in (nibabel, None):
            with patch.dict(sys.modules, nibabel=module):
                for content in (raw, gzip.compress(raw)):
                    array, meta = volume_decode.decode(content, "nifti")
                    self.assertEqual(array.dtype.itemsize, 2)
                    view = science_volumes._render_volume_slices(array,meta,{"sliceX":0,"sliceY":0})
                    self.assertEqual((view["selectedValue"],view["stats"]["mean"]), (14,7.5))
                self.assertEqual(science_volumes.inspect_mmap(raw, "nifti", {"sliceX":0,"sliceY":0})["selectedValue"], 14)
                bad = bytearray(raw)
                struct.pack_into("<h", bad, 42, 20)
                with patch.object(np, "ndarray", side_effect=AssertionError("premature voxel allocation")):
                    with self.assertRaisesRegex(ValueError, "payload"):
                        volume_decode.nifti(bytes(bad))
                for position, value in ((42, 0), (72, 32)):
                    bad = bytearray(raw)
                    struct.pack_into("<h", bad, position, value)
                    with self.assertRaisesRegex(ValueError, "Invalid NIfTI"):
                        volume_decode.nifti(bytes(bad))
