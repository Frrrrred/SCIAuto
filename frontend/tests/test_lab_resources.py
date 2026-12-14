import os
from pathlib import Path
import unittest
from local_shell import laboratory
from local_laboratory import page
from renderer import DEFAULT_HOME


class LaboratoryResources(unittest.TestCase):
    def test_restored_examples_preserve_structured_mentions_and_domains(self):
        home=Path(os.environ.get("SCIAUTO_TEST_RENDERER",DEFAULT_HOME))
        if not (home/"views/src/assets").is_dir():self.skipTest("需要本机已经恢复的原版界面")
        source=laboratory(home/"views/src/assets")
        self.assertIn('"software:python": {',source)
        self.assertIn("Xo =",source)
        self.assertIn("examplesByKey",source)
        detail=page(home/"views/src/assets")
        self.assertIn("复制案例",detail)
        self.assertIn("用这句开始",detail)
        self.assertIn("@[",source)
