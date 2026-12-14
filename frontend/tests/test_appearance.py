from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library
from workbench.project import Busy


class AppearanceTests(TestCase):
    def test_reopen_and_concurrent_edit(self):
        with TemporaryDirectory() as temp:
            library = Library(Path(temp), [])
            initial = library.appearance()
            self.assertEqual({"theme":"dark","version":None},initial)
            self.assertFalse(library.personal_path.exists())
            first = library.set_appearance("light",None)
            reopened = Library(Path(temp), [])
            self.assertEqual(first,reopened.appearance())
            with self.assertRaises(Busy):
                reopened.set_appearance("dark",None)
            with self.assertRaises(ValueError):
                reopened.set_appearance("unknown",first["version"])
            self.assertEqual("system",reopened.set_appearance("system",first["version"])["theme"])

