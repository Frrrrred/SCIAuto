"""Synthetic MRC previews must never reuse statistics from another source."""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from frontend.tests.test_remediation_volumes import mapped_mrc
import local_science_studio as studio
from local_science_studio import inspect_workspace_file
from workbench import science_volumes, volume_decode
from workbench.plot_data import DataError


class VolumeIdentity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.root / "跨帧 测试.mrc"
        self.before = mapped_mrc(big=False)
        self.after = self.before[:1024] + struct.pack("<60h", *([17] * 60))

    def inspect(self, raw, *, sha=None):
        self.file.write_bytes(raw)
        return inspect_workspace_file(self.root, self.file.name, {"_cacheKey": "same"}, expected_sha=sha)

    def test_content_versions_cannot_share_statistics(self):
        one = self.inspect(self.before)
        two = self.inspect(self.after)
        self.assertNotEqual(one["sourceSha256"], two["sourceSha256"])
        self.assertEqual(two["selectedValue"], 17)
        self.assertEqual(two["stats"]["mean"], 17)
        self.assertEqual(self.file.read_bytes(), self.after)

    def test_stream_verified_version_and_cache_identity(self):
        with patch.object(volume_decode, "LIMIT", 1024):
            sha = hashlib.sha256(self.before).hexdigest()
            self.inspect(self.before, sha=sha)
            with self.assertRaises(DataError):
                self.inspect(self.after, sha=sha)
            current = hashlib.sha256(self.after).hexdigest()
            result = self.inspect(self.after, sha=current)
            self.assertEqual(result["stats"]["mean"], 17)
            self.assertTrue(result["streamed"])
            self.assertEqual(result["sourceSha256"], current)
            self.assertEqual(self.file.read_bytes(), self.after)

    def test_unpinned_stream_same_metadata_overwrite_cannot_reuse_statistics(self):
        original = self.before[:1024] + struct.pack("<60h", *([13] * 60))
        version = (7, 42, len(original), 123, 456)
        with patch.object(volume_decode, "LIMIT", 1024), patch.object(studio, "_stream_version", return_value=version):
            first = self.inspect(original)
            self.assertEqual((first["selectedValue"], first["stats"]["mean"]), (13, 13))
            with self.file.open("r+b") as stream:
                stream.seek(1024)
                stream.write(self.after[1024:])
            second = inspect_workspace_file(self.root, self.file.name)
            self.assertEqual((second["selectedValue"], second["stats"]["mean"]), (17, 17))
            self.assertNotIn("sourceSha256", second)

    def test_verified_stream_reuses_exact_frame_statistics_for_a_different_slice(self):
        raw = self.before[:1024] + struct.pack("<60h", *range(60))
        sha = hashlib.sha256(raw).hexdigest()
        compute = science_volumes._compute_exact_frame_stats
        with patch.object(volume_decode, "LIMIT", 1024), patch.object(science_volumes, "_compute_exact_frame_stats", wraps=compute) as scan:
            first = self.inspect(raw, sha=sha)
            second = inspect_workspace_file(self.root, self.file.name, {"sliceX":0}, expected_sha=sha)
            self.assertNotEqual(first["selectedValue"], second["selectedValue"])
            self.assertEqual(second["stats"]["mean"], 29.5)
            self.assertEqual(scan.call_count, 1)

    def test_stream_cannot_publish_invalid_physical_transform(self):
        raw = bytearray(self.before)
        struct.pack_into("<f", raw, 196, float("inf"))
        with patch.object(volume_decode, "LIMIT", 1024), self.assertRaises(DataError):
            self.inspect(raw)

    def test_unscaled_integer_nifti_rejects_only_the_unsafe_frame_before_json_rounding(self):
        # The unsafe value is outside all three central slices. Never trust just the preview samples.
        target = self.root / "精度 验证.nii"
        for code, fmt, unsafe in [(1024, "q", -(2**53+1)), (1280, "Q", 2**53+1)]:
            header = bytearray(352)
            struct.pack_into("<i", header, 0, 348)
            struct.pack_into("<8h", header, 40, 4, 4, 4, 4, 2, 1, 1, 1)
            struct.pack_into("<hh", header, 70, code, 64)
            struct.pack_into("<8f", header, 76, *([1] * 8))
            struct.pack_into("<fff", header, 108, 352, 1, 0)
            header[344:348] = b"n+1\0"
            safe = (2**53 - 1) * (-1 if unsafe < 0 else 1)
            data = bytes(header) + struct.pack("<128" + fmt, *([safe] * 64 + [unsafe] + [3] * 63))
            target.write_bytes(data)
            for limit in (2048, 1024):
                with self.subTest(code=code, limit=limit), patch.object(volume_decode, "LIMIT", limit):
                    result = inspect_workspace_file(self.root, target.name, {"frame": 0})
                    self.assertEqual(result["selectedValue"], safe)
                    self.assertEqual(result["slices"]["xy"][0][0], safe)
                    with self.assertRaisesRegex(DataError, "安全整数"):
                        inspect_workspace_file(self.root, target.name, {"frame": 1})
                    self.assertEqual(target.read_bytes(), data)

    def test_change_during_a_mapped_read_cannot_poison_a_pinned_source(self):
        original = self.before[:1024] + struct.pack("<60h", *([13] * 60))
        sha = hashlib.sha256(original).hexdigest()
        verify = studio._verify_stream_sha

        def change_after_verification(stream, digest):
            verify(stream, digest)
            self.file.write_bytes(self.after)
            os.utime(self.file, (1_700_000_000, 1_700_000_000))

        with patch.object(volume_decode, "LIMIT", 1024):
            with patch.object(studio, "_verify_stream_sha", change_after_verification), self.assertRaises(DataError):
                self.inspect(original, sha=sha)
            restored = self.inspect(original, sha=sha)
            self.assertEqual(restored["selectedValue"], 13)
            self.assertEqual(restored["stats"]["mean"], 13)

    def test_nonfinite_voxels_keep_their_distinct_readouts_without_tainting_statistics(self):
        header = bytearray(self.before[:1024])
        struct.pack_into("<i", header, 12, 2)
        data = struct.pack("<60f", float("nan"), float("inf"), -float("inf"), *([17] * 57))
        self.file.write_bytes(header + data)
        for y, expected in enumerate(("NaN", "+Inf", "-Inf")):
            opts = {"sliceX": 0, "sliceY": y, "sliceZ": 0}
            result = inspect_workspace_file(self.root, self.file.name, opts)
            self.assertEqual(result["selectedValue"], expected)
            self.assertEqual(result["slices"]["xy"][y][0], expected)
            self.assertEqual(result["stats"]["finiteCount"], 57)
            self.assertEqual(result["stats"]["mean"], 17)
            json.dumps(result, allow_nan=False)
        self.assertEqual(self.file.read_bytes(), header + data)
