import unittest

from renderer_inventory import classify


class Sources(unittest.TestCase):
    def test_original_and_replaced_bytes_remain_distinct(self):
        self.assertEqual("original",classify("assets/a","same",{"assets/a":"same"},{},{}))
        self.assertEqual("adapted",classify("assets/a","new",{"assets/a":"old"},{},{}))

    def test_new_name_requires_build_evidence(self):
        self.assertEqual("assembled",classify("assets/sciauto-x.js","a",{},{"a":{}},{}))
        self.assertEqual("cdn",classify("image-templates/x.webp","a",{},{},{"image-templates/x.webp":"a"}))
        with self.assertRaises(ValueError):classify("assets/sciauto-x.js","a",{},{},{})
        with self.assertRaises(ValueError):classify("image-templates/x.webp","b",{},{},{"image-templates/x.webp":"a"})
