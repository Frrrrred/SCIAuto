from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from local_backend import Library
import local_vectors as vectors
from workbench.project import Busy


class VectorGallery(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.first=self.lib.create("光谱")["id"]
        self.second=self.lib.create("成像")["id"]

    def test_create_edit_copy_reopen_and_scope(self):
        image=self.lib.new_vector(self.first,"a"*32,"采样 → 分析 → 验证")
        self.assertIn("<rect",image["svg"])
        self.assertIn("分析",image["svg"])
        self.assertEqual(image,self.lib.new_vector(self.first,"a"*32,"采样 → 分析 → 验证"))
        changed=image["svg"].replace("采样","观测")
        updated=self.lib.save_vector(self.first,image["id"],image["version"],changed)
        with self.assertRaises(Busy):self.lib.save_vector(self.first,image["id"],image["version"],image["svg"])
        self.assertEqual(updated,Library(self.lib.root,[]).vector_image(self.first,image["id"]))
        self.assertEqual([],self.lib.vectors(self.second)["items"])
        with self.assertRaises(KeyError):self.lib.vector_image(self.second,image["id"])
        with self.assertRaises(ValueError):self.lib.new_vector(self.first,"a"*32,"另一个提示")
        self.assertEqual(1,len(self.lib.vectors(self.first)["items"]))

    def test_native_text_and_local_arrowheads_round_trip(self):
        fragment='<defs><marker id="arrow" markerWidth="5" markerHeight="5" refX="1" refY="2" orient="auto"><path d="M1 1L3 2"/></marker></defs><text xml:space="preserve" text-decoration="underline"> x </text><path marker-end="url(#arrow)" />'
        source=f'<svg xmlns="{vectors.SVG}">{fragment}</svg>'
        self.assertEqual(source,vectors.valid_svg(source))
        with self.assertRaises(ValueError):
            vectors.valid_svg(source.replace("url(#arrow)","url(https://example.invalid/a)"))

    def test_only_passive_graphics(self):
        for child in ('<script/>','<image href="https://example.invalid/test"/>',
                      '<path onclick="x"/>','<foreignObject/>','<rect style="fill:url(https://example.invalid)"/>',
                      '<style/>','<use href="#x"/>','<a/>','<g xmlns="other"/>'):
            with self.subTest(child=child),self.assertRaises(ValueError):
                vectors.valid_svg('<svg xmlns="http://www.w3.org/2000/svg">'+child+'</svg>')
        with self.assertRaises(ValueError):vectors.valid_svg('<!DOCTYPE svg><svg/>')

    def test_revocation_rejects_read_and_write(self):
        with self.lib.selected(self.first) as (p,lease,_):
            old=vectors.create(p,lease,"1"*32,"光谱")
            p.leave(lease)
            with self.assertRaises(PermissionError):vectors.read(p,lease,old["id"])
            with self.assertRaises(PermissionError):vectors.save(p,lease,old["id"],old["version"],old["svg"])
