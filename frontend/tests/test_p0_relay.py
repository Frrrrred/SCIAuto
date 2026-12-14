import json
import sqlite3
import unittest
from types import SimpleNamespace
from workbench import process_handoff


class RelayPolicy(unittest.TestCase):
    def test_t12_capacity_source_depth_and_document(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from workbench import research_turn, handoff_policy
        from unittest.mock import patch
        opts = dict(autoHandoff=True,softWatermarkPct=60,hardWatermarkPct=80,maxRelayDepth=2,relayDepth=2)
        with TemporaryDirectory() as td:
            root=Path(td)
            task=SimpleNamespace(id="turn",model=SimpleNamespace(window_label="unknown"),turn={"handoffPolicy":opts},project_path=root)
            with patch("workbench.request_scope.current_sample",return_value=None):
                self.assertIsNone(research_turn._live_utilization_ratio(task,{},[]))
                self.assertFalse(research_turn._evaluate_step_watermarks(task,{},[],SimpleNamespace())["settle_now"])
            self.assertFalse(handoff_policy.can_continue({},opts))
            self.assertFalse(handoff_policy.can_continue({},dict(opts,autoHandoff=False,relayDepth=0)))
            process_handoff.auto_maintain_process_md(root,policy=dict(opts,observation="unknown"))
            doc=(root/"Process.md").read_text("utf8")
            for token in ("未知","unknown","60%","80%","2/2","上限"):
                self.assertIn(token,doc)

    def test_t12_project_cutoff_and_override(self):
        from workbench.handoff_policy import effective, save
        from contextlib import closing
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertFalse(effective(db,{})["autoHandoff"])
            db.execute("CREATE TABLE handoff_project_defaults(id PRIMARY KEY)")
            self.assertTrue(effective(db,{})["autoHandoff"])
            self.assertFalse(effective(db,{"version":"old","autoHandoff":False})["autoHandoff"])
            out=save(db,{},{"autoHandoff":False,"softWatermarkPct":60,"hardWatermarkPct":80})
            self.assertEqual([60,80,False],[out[k] for k in ("softWatermarkPct","hardWatermarkPct","autoHandoff")])
