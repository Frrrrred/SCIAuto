import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from local_backend import Library
from workbench import request_scope, toolpack_router
from workbench.parallel_subagents import reviewer_policy
from workbench.models import ChoiceError

class LiveInputs(unittest.TestCase):
    def test_window_measurement_and_zero(self):
        for window in (1000,None):
            for text,n in (("",0),("x"*3200,842)):
                stats=toolpack_router.compute_context_anatomy(model_window=window,system_text=text)
                self.assertEqual(n,stats["totalEstimatedTokens"])
                self.assertEqual(n/10 if window else None,stats["utilizationPct"])
                self.assertIs(stats["shouldAutoCompact"],(n>=800) if window else None)
    def test_out_of_order_scopes_do_not_replace_newer_sample(self):
        with TemporaryDirectory() as d:
            lib=Library(Path(d),[]);key=lib.create("sampling")["id"];chat=lib.new_chat(key)["id"]
            with lib.selected(key) as (project,lease,_):
                model=SimpleNamespace(window_label="1000")
                def sent(n):
                    request_scope.sampled({"model":"synthetic","system":"x"*n,"messages":[]})
                with patch("workbench.request_scope.time.time_ns",return_value=100):
                    with request_scope.scope(project,lease,chat,"old",model):
                        with request_scope.scope(project,lease,chat,"new",model):
                            sent(3200)
                        sent(38)
                with project.transaction() as db:
                    row=db.execute("SELECT job,stats FROM context_samples WHERE chat=?",(chat,)).fetchone()
                self.assertEqual("new",row[0]);self.assertEqual(84.2,json.loads(row[1])["utilizationPct"])
    def test_reviewer_revocation_fails_before_dispatch(self):
        model=SimpleNamespace(id="local-x",display_name="X")
        cat=SimpleNamespace(items=[model])
        policy={"mode":"model","model":"local-x"}
        self.assertEqual(policy,reviewer_policy(policy,cat))
        with self.assertRaises(ChoiceError): reviewer_policy(policy,SimpleNamespace(items=[]))
