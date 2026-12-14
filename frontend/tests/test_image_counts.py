"""Batch quantity, atomic publication and backwards-compatible gallery reads."""
from base64 import b64encode
import hashlib
import json
import unittest
from unittest.mock import patch

import local_images
from local_backend import Library
from test_image_references import sample, upload
from test_project_images import ProjectImageTests as _Single
setup = _Single.setUp
del _Single


class QuantityTests(unittest.TestCase):
    setUp = setup

    def run_batch(self, count, refs=None):
        return self.lib.generate_image_batch(self.project, self.intent, "quantity", count, refs or [])

    def fixture(self, pictures):
        def receive(owner, body, dispatch, **kwargs):
            dispatch(lambda: None)
            return json.dumps({"data": [{"b64_json": b64encode(raw).decode()} for raw in pictures]}).encode()
        return patch.object(local_images.local_openai_images, "generate", side_effect=receive)

    def test_all_quantities_in_order_independent_ids_and_idempotency(self):
        for count in range(1, 5):
            self.intent = str(count) * 32
            pictures = [sample(color, size=(1024,1024)) for color in ["red","blue","green","black"][:count]]
            refs = [upload(sample())]
            with self.fixture(pictures) as provider:
                first = self.run_batch(count, refs)
                self.assertEqual(first, self.run_batch(count, refs))
                with self.assertRaises(ValueError): self.run_batch(4 if count==1 else 1, refs)
                provider.assert_called_once()
                self.assertEqual(count, provider.call_args.args[1]["n"])
            lib = Library(self.lib.root, [])
            rows = lib.image_gallery(self.project)["items"][:count]
            self.assertEqual(count, len({row["id"] for row in rows}))
            for row, raw in zip(rows,pictures,strict=True):
                self.assertEqual(hashlib.sha256(raw).hexdigest(),row["sha256"])
                self.assertEqual(b64encode(raw).decode(), lib.image_data(self.project,row["id"])["png"])
                with self.assertRaises(KeyError):lib.image_data(self.other,row["id"])

    def test_bad_quantity_has_no_job_or_dispatch(self):
        with self.fixture([]) as provider:
            for invalid in [0,5,True,False,1.5,"2",None]:
                with self.subTest(invalid=invalid),self.assertRaises(ValueError):self.run_batch(invalid)
            self.assertEqual([],self.lib.image_gallery(self.project)["items"])
            provider.assert_not_called()

    def test_bad_batch_never_publishes_a_partial_gallery(self):
        for i,pictures in enumerate(([self.png],[self.png,self.png,self.png],[self.png,b"BAD"])):
            self.intent=str(i)*32
            with self.fixture(pictures) as provider:
                row=self.run_batch(2)
                self.assertEqual("unknown",row["state"])
                self.assertEqual(row,self.run_batch(2))
                provider.assert_called_once()
            self.assertEqual(i+1,len(self.lib.image_gallery(self.project)["items"]))
            with self.assertRaises(KeyError):self.lib.image_data(self.project,self.intent)

    def test_single_legacy_schema_and_incomplete_publication(self):
        with self.lib.selected(self.project) as (proj,lease,_):
            gallery=local_images.Gallery(proj,lease)
            gallery.reserve(self.intent,"legacy")
            with gallery.access() as db:self.assertFalse(local_images.batches.exists(db))
            with self.assertRaises(KeyError):gallery.read(self.intent+".2")
            gallery.reserve("b"*32,"pair",count=2)
            with self.assertRaises(ValueError):gallery.publish_many("b"*32,[self.png])
            with self.assertRaises(KeyError):gallery.read("b"*32+".2")
            self.assertEqual("pending",gallery.list()[0]["state"])
