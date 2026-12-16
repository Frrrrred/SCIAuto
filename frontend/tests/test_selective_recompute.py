"""End-to-end local recomputation. Only synthetic inputs and reviewed scripts."""
import base64
import hashlib
import io
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import zipfile

from frontend.tests import test_workflow_delivery as base, test_research_impact as impact
from local_backend import Library
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag

UPDATED = base.SOURCE.replace(b"3,8", b"3,12")
OLD = b"x,y\n1,3\n2,5\n3,7\n"
NEW = b"x,y\n1,3\n2,5\n3,9\n"


class StaticInputs(TestCase):
    """Probe code as inert text. No imports, file access or script execution."""
    def scan(self, code):
        from workbench import workflow_evidence
        step = dict(id="fit", tool="sciauto_run_python", args=dict(code=code))
        workflow_evidence._check_python_reads(step, {"data/x.csv": "digest"})

    def test_undeclared_literals_and_dynamic_reads_are_distinct(self):
        from workbench.workflow_evidence import DependencyIssue
        cases = [
            ("open(file='missing.csv', mode='r')", "undeclared_input"),
            ("from pathlib import Path as P\np=P('missing.csv')\np.open()", "undeclared_input"),
            ("import pandas as pd\npd.read_csv('missing.csv')", "undeclared_input"),
            ("import pandas as pd\npd.read_json(path_or_buf='missing.json')", "undeclared_input"),
            ("from pandas import read_json as load\nload(source)", "dynamic_input"),
            ("import numpy as np\nreader=np.fromfile\nreader(file='missing.bin')", "undeclared_input"),
            ("from numpy import fromfile as binary\nbinary(paths[i])", "dynamic_input"),
            ("from engine import read_matrix as parse\nparse('missing.xyz')", "unsupported_reader"),
            ("import engine\nread=engine.load_table\nread('missing.xyz')", "unsupported_reader"),
            ("import engine\nengine.open_dataset('missing.zarr')", "unsupported_reader"),
            ("import pandas as pd\ngetattr(pd, reader)('missing.json')", "unsupported_reader"),
            ("from pathlib import Path\nread=Path('missing.txt').read_text\nread()", "unsupported_reader"),
            ("import pandas as pd\nread=getattr(pd, 'read_json')\nread('missing.json')", "undeclared_input"),
            ("import pandas as pd\ngetattr(pd, 'read_json')('missing.json')", "undeclared_input"),
            ("from numpy import load as read\nread('missing.npy')", "undeclared_input"),
            ("import pandas as pd\nreader=pd.read_csv\nreader('missing.csv')", "undeclared_input"),
            ("opener=open\nopener('missing.txt')", "undeclared_input"),
            ("p='data/x.csv'\ndef load(p):\n    return open(p)\nload('hidden.csv')", "dynamic_input"),
            ("import pandas as pd\nframe.to_csv('prior.csv',mode='a')\npd.read_csv('prior.csv')",
             "undeclared_input"),
            ("import pandas as pd\nframe.to_csv('prior.csv',mode=setting)\npd.read_csv('prior.csv')",
             "dynamic_input"),
            ("import pandas as pd\nwith open('missing.csv') as f:\n    pd.read_csv(f)", "undeclared_input"),
            ("import pandas as pd\nwith open('data/x.csv') as f:\n    f='prior.csv'\n    pd.read_csv(f)",
             "undeclared_input"),
            ("import os\nopen(os.getenv('DATA'))", "dynamic_input"),
            ("from vendor import open as stream\nimport pandas as pd\npd.read_csv(stream('prior.csv'))",
             "dynamic_input"),
            ("def export():\n    open('prior.csv', 'w')\nopen('prior.csv')", "undeclared_input"),
            ("def load(p=open('prior.csv')):\n    pass", "undeclared_input"),
            ("open(paths[i], 'rb')", "dynamic_input"),
            ("p='data/x.csv'\nif switch: p='different.csv'\nopen(p)", "dynamic_input"),
            ("if switch: open('prior.csv','w')\nopen('prior.csv')", "undeclared_input"),
            ("with open('other.csv','w') as out:\n    if switch: open('prior.csv','w')\nopen('prior.csv')",
             "undeclared_input"),
            ("open('future.csv')\nopen('future.csv','w')", "undeclared_input"),
        ]
        for code, reason in cases:
            with self.subTest(code=code):
                with self.assertRaises(DependencyIssue) as issue:
                    self.scan(code)
                self.assertEqual(issue.exception.issue["reason"], reason)

    def test_unsupported_programs_never_get_full_dependency_credit(self):
        from workbench import workflow_evidence
        for tool in ("sciauto_run_r", "sciauto_run_command", "sciauto_notebook_cell",
                     "sciauto_persistent_notebook_cell"):
            with self.subTest(tool=tool):
                step = dict(id="fit", tool=tool, args=dict(code="read.csv('hidden.csv')"))
                with self.assertRaises(workflow_evidence.DependencyIssue) as issue:
                    workflow_evidence._check_python_reads(step, {"data/x.csv": "digest"})
                self.assertEqual(issue.exception.issue, dict(node="fit", reason="unsupported_program"))

    def test_non_files_and_known_outputs_do_not_require_more_inputs(self):
        for code in (
            "import io, pandas as pd\nbuf = io.StringIO('not-a-file')\npd.read_csv(buf)",
            "import pandas as pd\nwith open('data/x.csv') as f:\n    pd.read_csv(f)",
            "from pathlib import Path\nimport pandas as pd\npd.read_csv(Path('data/x.csv').open())",
            "import pandas as pd\nreader=pd.read_csv\nframe=reader('data/x.csv')",
            "import io, pandas as pd\npd.read_json(io.StringIO('[1, 2]'))",
            "from numpy import fromfile as binary\nbinary(file='data/x.csv')",
            "import json\nwith open('data/x.csv') as f:\n    json.load(f)",
            "import pandas as pd\nframe.to_json('fresh.json')\npd.read_json(path_or_buf='fresh.json')",
            "import pandas as pd\ndef load_table():\n    return pd.read_csv('data/x.csv')\nload_table()",
            "p='data/x.csv'\ndef load(p):\n    p='data/x.csv'\n    return open(p)\nopen(p)",
            "import os\nseed=int(os.getenv('SEED','42'))\nopen('data/x.csv')",
            "import pandas as pd\nframe.to_csv('fresh.csv')\npd.read_csv('fresh.csv')",
            "from importlib.resources import files\nfiles('pkg').joinpath('refs.txt').read_text()",
            "from pathlib import Path\np=Path('data')/'x.csv'\nwith p.open(mode='rb') as f: pass",
            "import os\np=os.path.join('data','x.csv')\nopen(p)",
            "from pathlib import Path\np=Path('fresh.txt')\np.write_text('ok')\np.read_text()",
            "open('fresh.txt', mode='wb').write(b'abc')",
        ):
            with self.subTest(code=code):
                self.scan(code)


class PackageReview(TestCase):
    def test_large_preflight_preserves_every_group_under_the_guarded_log_limit(self):
        from itertools import combinations, islice
        from types import SimpleNamespace
        from workbench import runtime_paths, workflow_recompute as runs
        from workbench.tools_pkg.execution_receipt import _SCIENTIFIC_DISTRIBUTIONS
        stamp=runtime_paths.python_launcher_stamp()
        groups=list(islice(combinations(sorted(_SCIENTIFIC_DISTRIBUTIONS.values()),14),48))
        nodes=[dict(packages=group,launcherStamp=stamp) for group in groups]
        def launch(*args,stdin_bytes,**kwargs):
            lines=stdin_bytes.decode().splitlines()
            text="".join(hashlib.sha256(s.encode()).hexdigest()+("v"+"a"*16)*14+"\n" for s in lines)
            return dict(process=(0,text[:12000],""),python_startup=SimpleNamespace(version="3.11.16"))
        with patch.object(agent_tools,"_host_has_real_scancel",return_value=False), \
                patch.object(agent_tools,"_host_python",side_effect=launch):
            _,results=runs._probe_packages(SimpleNamespace(path=Path.cwd()),lambda:None,nodes)
        self.assertEqual(set(results),{",".join(group) for group in groups})
        self.assertTrue(all(value==hashlib.sha256(group.encode()).hexdigest()+("v"+"a"*16)*14
                            for group,value in results.items()))

    def test_mixed_dependency_drift_names_only_the_changed_distribution(self):
        from workbench import workflow_recompute as runs
        node = dict(id="analysis",packages=["numpy","pandas"],packageRevision="a"*64,
                    packageProofs="v"+"1"*16+"v"+"2"*16,downstream=["plot"])
        for flag, label in (("m","缺失"), ("v","版本变化")):
            changed = "b"*64+"v"+"1"*16+flag+"3"*16
            with patch.object(runs,"_probe_packages",return_value=("3.11.16",{"numpy,pandas":changed})):
                with self.assertRaisesRegex(DomainError,"pandas.*"+label+".*plot") as error:
                    runs._check_environment(None,None,[node],{"analysis":{}})
                self.assertNotIn("numpy",str(error.exception))
        with patch.object(runs,"_probe_packages",return_value=("3.11.16",{"numpy,pandas":"a"*64})):
            with self.assertRaisesRegex(DomainError,"无法核验"):
                runs._check_environment(None,None,[node],{"analysis":{}})

    def test_an_intermediate_edited_before_consumption_cannot_be_silently_replaced(self):
        from types import SimpleNamespace
        from workbench import workflow_recompute as runs
        steps = ["compute","review"]
        state = dict(tasks={k:{} for k in steps}, retryActions={k:{"args":{}} for k in steps})
        rows = [dict(id="compute",inputs={},outputs={"data.csv":"a"*64}),
                dict(id="review",inputs={"data.csv":"b"*64},outputs={})]
        trace = dict(rows=rows, dependencies={k:set() for k in steps})
        def describe(project, state, row):
            return {}, dict(id=row["id"],inputs=list(row["inputs"]),outputs=list(row["outputs"]))
        with patch.object(runs, "_node",side_effect=describe),patch.object(runs,"_validate_paths"):
            with self.assertRaisesRegex(DomainError, "review.*data.csv.*重算"):
                runs._branch(SimpleNamespace(path=None),state,trace,set(steps))
            rows[1]["inputs"]["data.csv"]="a"*64
            _,nodes,_=runs._branch(SimpleNamespace(path=None),state,trace,set(steps))
            self.assertEqual([n["id"] for n in nodes],steps)

    def test_batch_checks_later_dependencies_once_and_fails_on_partial_receipts(self):
        from types import SimpleNamespace
        from workbench import runtime_paths, workflow_recompute as runs
        stamp = runtime_paths.python_launcher_stamp()
        project = SimpleNamespace(path=Path.cwd())
        nodes = [dict(id=name, packages=[group], launcherStamp=stamp, packageRevision=rev*64)
                 for name,group,rev in [("first","numpy","a"),("second","numpy","a"),("plot","pandas","b")]]
        nodes.append(dict(id="read"))
        runs._package_impact(nodes, {"first":set(), "second":set(), "plot":{"second"}, "read":{"plot"}})
        self.assertEqual(nodes[0]["downstream"],[])
        self.assertEqual(nodes[1]["downstream"],["plot","read"])
        original = {n["id"]:{"version":"3.11.16"} for n in nodes}
        def check(out,version="3.11.16",rc=0):
            reply = dict(process=(rc,out,""),python_startup=SimpleNamespace(version=version))
            with patch.object(agent_tools,"_host_has_real_scancel",return_value=False), \
                    patch.object(agent_tools,"_host_python",return_value=reply) as launch:
                try:
                    runs._check_environment(project,lambda:None,nodes,original)
                finally:
                    launch.assert_called_once()
                    self.assertEqual(launch.call_args.kwargs["stdin_bytes"],b"numpy\npandas")
        good = "a"*64+"\n"+"b"*64+"\n"
        check(good)
        for version,rc in [(None,0),("3.11.16",1)]:
            with self.assertRaisesRegex(DomainError,"未能核对"):
                check(good,version,rc)
        with self.assertRaisesRegex(DomainError,"plot.*pandas.*read"):
            check(good.replace("b","c"))
        with self.assertRaisesRegex(DomainError,"3.11.16.*3.12.1"):
            check(good, "3.12.1")
        for partial in ("", "a"*64, good+"stray\n"):
            with self.assertRaisesRegex(DomainError,"未能核对"):
                check(partial)


class Selective(TestCase):
    setUp = base.Delivery.setUp
    rpc = base.Delivery.rpc
    plot = impact.Impact.plot
    save = impact.Impact.save

    def test_same_environment_preflight_and_receipt_even_without_scientific_imports(self):
        self.prepare()
        with patch.object(agent_tools, "_host_python", side_effect=AssertionError("preview ran code")):
            plan = self.preview()
        node = plan["nodes"][0]
        self.assertEqual(node["execution"]["transport"], "host")
        self.assertEqual(node["execution"]["timeoutSec"], 30)
        self.assertTrue(node["originalVersion"])
        self.assertEqual(node["launcherStamp"], node["execution"]["identity"])
        result = self.approve(plan)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(self.retrieve(result["id"],True)["base64"]))) as z:
            manifest = json.loads(z.read("manifest.json"))
        self.assertEqual(manifest["executions"][0]["timeoutSec"], 30)
        self.assertEqual(manifest["executions"][0]["version"], node["originalVersion"])
        self.unchanged()

    def test_before_first_script_version_drift_blocks_even_without_package_imports(self):
        from workbench import workflow_recompute as runs
        self.prepare()
        plan = self.preview()
        with patch.object(runs, "_probe_batch", return_value=("0.0.1", {})), \
                patch.object(agent_tools, "execute_tool", side_effect=AssertionError("executed unverified script")):
            with self.assertRaisesRegex(DomainError, "版本"):
                self.approve(plan)
        self.unchanged()

    def test_recompute_preflight_blocks_replaced_launcher_and_sandbox_policy_before_review(self):
        self.prepare()
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected run")):
            with patch("workbench.runtime_paths.python_launcher_stamp", return_value="f"*64):
                with self.assertRaisesRegex(DomainError, "解释器文件"):
                    self.preview()
            with patch("workbench.tool_permissions.sandbox_required", return_value=True):
                with self.assertRaisesRegex(DomainError, "沙箱"):
                    self.preview()
        self.unchanged()

    def prepare(self, code=base.CODE):
        (self.root / "unrelated.csv").write_bytes(b"a,b\n1,1\n")
        nodes = [
            dict(id="means", tool="sciauto_run_python", inputs=["series.csv"], outputs=["means.csv"],
                 args=dict(code=code, checkpoint_id="average", use_docker=False)),
            dict(id="keep", tool="sciauto_read_file", args=dict(path="unrelated.csv")),
            dict(id="verify", after=["means"], tool="sciauto_read_file", args=dict(path="means.csv"))]
        self.rpc("workflow-create", nodes=nodes)
        review = self.rpc("workflow-node", nodeOp="resume_workflow")["programReview"]
        approval = dict(reviewId=review["reviewId"], workflowRevision=review["workflowRevision"], nodes=["means"])
        flow = self.rpc("workflow-node", nodeOp="resume_workflow", workflowRevision=review["workflowRevision"],
                        programApproval=approval)["topology"]
        self.assertEqual(flow["status"], "complete", flow)
        self.revision = flow["workflowRevision"]
        self.checkpoint = self.root / ".sciauto/workflows/series.json"
        self.original = self.checkpoint.read_bytes()
        self.src.write_bytes(UPDATED)

    def preview(self):
        return self.rpc("workflow-recompute-preview", workflowRevision=self.revision)["plan"]

    def approve(self, plan):
        approval = dict(reviewId=plan["reviewId"], nodes=[r["id"] for r in plan["nodes"]])
        return self.rpc("workflow-recompute", workflowRevision=self.revision, approval=approval)["result"]

    def retrieve(self, key, download=False):
        return self.rpc("workflow-recompute-result", workflowRevision=self.revision,
                        resultId=key, download=download)

    def unchanged(self):
        self.assertEqual(self.output.read_bytes(), OLD)
        self.assertEqual(self.checkpoint.read_bytes(), self.original)

    def test_unrecorded_python_input_cannot_get_a_clean_receipt_or_selective_plan(self):
        # The branch is dormant for this synthetic run. Never create or open its unlisted file.
        self.prepare(base.CODE + "if len(groups) > 20:\n    Path('unlisted.csv').read_text()\n")
        self.src.write_bytes(base.SOURCE)
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected replay")):
            result = self.rpc(verifyFiles=True, includeImpact=True, resultsOnly=True, workflowRevision=self.revision)
            self.assertEqual(result["evidence"]["status"], "unverified")
            self.assertNotIn("impact", result)
            self.assertEqual(result["evidence"]["dependencyIssues"],
                             [dict(node="means", reason="undeclared_input", line=len(base.CODE.splitlines()) + 2)])
            batch = self.lib.lab_resources(self.pid, "r18-front", dict(
                action="workflow-results-batch", chat=self.chat,
                flows=[dict(workflowId="series", workflowRevision=self.revision)]))["results"][0]
            self.assertIsNotNone(batch)
            self.assertEqual(batch["evidence"]["dependencyIssues"], result["evidence"]["dependencyIssues"])
            self.assertNotIn("impact", batch)
            self.assertNotIn("unlisted.csv", json.dumps(batch))
            self.assertNotIn("unlisted.csv", json.dumps(result))
            self.src.write_bytes(UPDATED)
            with self.assertRaisesRegex(DomainError, "未声明"):
                self.preview()
            self.unchanged()

    def test_interpreter_change_since_original_run_stops_before_recompute(self):
        from workbench import runtime_paths
        self.prepare()
        with patch.object(runtime_paths,"execution_python",return_value=str(self.src)), \
                patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected execution")):
            with self.assertRaisesRegex(DomainError, "解释器"):
                self.preview()
        self.unchanged()

    def test_opaque_read_blocks_impact_and_recompute_without_exposing_arguments(self):
        self.prepare(base.CODE + "if not groups:\n    custom.read_matrix('private.matrix')\n")
        self.src.write_bytes(base.SOURCE)
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected replay")):
            result = self.rpc(verifyFiles=True, includeImpact=True, resultsOnly=True, workflowRevision=self.revision)
            self.assertEqual(result["evidence"]["status"], "unverified")
            self.assertEqual(result["evidence"]["dependencyIssues"],
                             [dict(node="means", reason="unsupported_reader", line=len(base.CODE.splitlines())+2)])
            self.assertNotIn("impact", result)
            self.assertNotIn("private.matrix", json.dumps(result))
            self.src.write_bytes(UPDATED)
            with self.assertRaisesRegex(DomainError, "读取方式"):
                self.preview()
        self.unchanged()

    def test_declared_file_scope_survives_recheck_and_a_changed_input(self):
        self.prepare()
        changed = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(changed["status"], "changed")
        self.assertEqual(changed["dependencyCoverage"], "declared_files")
        self.src.write_bytes(base.SOURCE)
        verified = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["dependencyCoverage"], "declared_files")
        self.unchanged()

    def test_package_preflight_is_confirmed_guarded_and_stops_before_script(self):
        self.prepare(base.CODE+"\nif False: import numpy\n")
        launch = agent_tools._run_guarded_process
        with patch.object(agent_tools, "_run_guarded_process", wraps=launch) as probe:
            plan = self.preview()
            probe.assert_not_called()
            with patch("workbench.tool_permissions.sandbox_required", return_value=True):
                with self.assertRaises((PermissionError, DomainError)):
                    self.approve(plan)
            probe.assert_not_called()
        plan = self.preview()
        def drift(*args, **kwargs):
            rc, out, err = launch(*args, **kwargs)
            return rc, "a"*64+"\n", err
        with patch.object(agent_tools, "_run_guarded_process", side_effect=drift) as probe, \
                patch.object(agent_tools, "execute_tool", side_effect=AssertionError("ran user code")):
            with self.assertRaisesRegex(DomainError, "means.*依赖包.*numpy.*verify.*未运行"):
                self.approve(plan)
            probe.assert_called_once()
            self.assertNotIn(b"series.csv", probe.call_args.kwargs["stdin_bytes"])
            with self.assertRaises(DomainError):
                self.approve(plan)
            probe.assert_called_once()
        self.assertEqual(plan["nodes"][0]["downstream"], ["verify"])
        self.assertNotIn("lastRecompute",self.rpc())
        self.unchanged()

    def test_package_revision_is_bound_to_real_run_and_drift_blocks_publication(self):
        from workbench import workflow_recompute
        self.prepare(base.CODE+"\nif False: import numpy\n")
        plan = self.preview()
        node = plan["nodes"][0]
        self.assertEqual(node["packages"],["numpy"])
        self.assertRegex(node["packageProofs"],"^[mv][0-9a-f]{16}$")
        self.assertRegex(node["packageRevision"],"^[0-9a-f]{64}$")
        execute = workflow_recompute._execute
        def changed(*args):
            result = execute(*args)
            if "runtime" in result:
                self.assertEqual(result["runtime"]["packageRevision"], node["packageRevision"])
                result["runtime"]["packageRevision"] = "a"*64
            return result
        with patch.object(workflow_recompute,"_execute",side_effect=changed):
            with self.assertRaisesRegex(DomainError, "依赖包"):
                self.approve(plan)
        self.unchanged()
        self.assertNotIn("lastRecompute",self.rpc())
        self.assertEqual(self.approve(self.preview())["nodes"],["means","verify"])
        self.unchanged()

    def test_unexpected_python_version_cannot_publish_a_comparison(self):
        from workbench import workflow_recompute
        self.prepare()
        plan = self.preview()
        run = workflow_recompute._execute

        def changed(*args, **kwargs):
            result = run(*args, **kwargs)
            if result.get("runtime"):
                result["runtime"]["version"] = "0.0.0"
            return result

        with patch.object(workflow_recompute,"_execute",side_effect=changed):
            with self.assertRaisesRegex(DomainError, "解释器"):
                self.approve(plan)
        self.unchanged()
        self.assertFalse(self.rpc().get("lastRecompute"))

    def test_dynamic_read_requires_review_without_claiming_an_input_changed(self):
        self.prepare(base.CODE + "open('series.csv' if groups else 'series.csv').close()\n")
        report = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(report["status"], "unverified")
        self.assertEqual(report["dependencyIssues"][0]["reason"], "dynamic_input")
        with self.assertRaisesRegex(DomainError, "动态"):
            self.preview()
        self.unchanged()

    def test_declared_aliases_imports_and_reading_fresh_output_can_still_recompute(self):
        self.prepare(base.CODE + """
from pathlib import Path as P
source = P('.') / 'series.csv'
copy = source
assert copy.read_bytes()
assert P('means.csv').read_text()
from io import StringIO
assert StringIO('no-file.csv').read()
""")
        result = self.approve(self.preview())
        self.assertEqual(result["nodes"], ["means", "verify"])
        self.unchanged()

    def test_parameter_mismatch_has_a_safe_reason_and_never_reaches_review(self):
        self.prepare()
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        for section in ("tasks", "retryActions"):
            state[section]["means"]["args"]["use_docker"] = True
        dag.save_workflow_state(self.root, state)
        self.revision = dag.workflow_revision(state)
        report = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(report["status"], "unverified")
        self.assertEqual(report["dependencyIssues"], [dict(node="means", reason="definition_changed")])
        with self.assertRaisesRegex(DomainError, "参数"):
            self.preview()

    def test_preview_and_cancel_never_dispatch_and_confirmation_is_bound_to_current_bytes(self):
        self.prepare()
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected dispatch")):
            plan = self.preview()
            self.assertEqual([n["id"] for n in plan["nodes"]], ["means", "verify"])
            self.assertEqual(plan["kept"], ["keep"])
            self.assertEqual(plan["protectedFiles"], ["means.csv"])
            self.assertEqual(plan["nodes"][0]["code"], base.CODE)
            self.assertNotIn("lastRecompute", self.rpc())
            with self.assertRaises(DomainError):
                self.rpc("workflow-recompute", workflowRevision=self.revision)
            with self.assertRaises(DomainError):
                self.approve(dict(plan, nodes=plan["nodes"][:1]))
            plan = self.preview()
            self.src.write_bytes(UPDATED + b"4,8\n")
            with self.assertRaises(DomainError):
                self.approve(plan)
            self.unchanged()

    def test_only_affected_steps_run_once_and_original_figure_and_paper_survive_reopen(self):
        self.prepare()
        image = self.plot()
        self.save(image)
        plan = self.preview()
        self.assertEqual(plan["figures"][0]["version"], image["version"])
        recorded = []
        real = agent_tools.execute_tool
        def observe(ctx, tool, args):
            recorded.append(tool)
            self.assertNotEqual(Path(ctx.project_path).resolve(), self.root)
            self.assertFalse((ctx.project_path / "unrelated.csv").exists())
            if tool == "sciauto_read_file":
                self.assertEqual((ctx.project_path / "means.csv").read_bytes(), NEW)
            return real(ctx, tool, args)
        with patch.object(agent_tools, "execute_tool", side_effect=observe):
            result = self.approve(plan)
            with self.assertRaises(DomainError):
                self.approve(plan)
        self.assertEqual(recorded, ["sciauto_run_python", "sciauto_read_file"])
        self.unchanged()
        self.assertEqual(result["nodes"], ["means", "verify"])
        self.assertEqual(result["kept"], ["keep"])
        self.lib = Library(self.home / "projects", [])
        key = result["id"]
        self.assertEqual(self.rpc()["lastRecompute"]["id"], key)
        self.assertEqual(self.retrieve(key)["result"], result)
        self.assertEqual(self.lib.vector_image(self.pid, image["id"])["svg"], image["svg"])
        desk = self.lib.research_desk(self.pid, self.chat, "typ")
        self.assertEqual(desk["rev"], 1)
        self.assertEqual(base64.b64decode(desk["package"]["files"]["chart.svg"]), image["svg"].encode())
        self.assertEqual(self.rpc()["evidence"]["status"], "changed")
        table, = result["comparison"]["tables"]
        self.assertEqual(str(table["changes"][0]["delta"]), "2")
        chart, = result["comparison"]["figures"]
        self.assertEqual(chart["status"], "changed")
        stats = {r["name"]:r for r in chart["stats"]}
        self.assertEqual(float(stats["slope"]["after"]), 3)
        self.assertEqual(float(stats["slope"]["before"]), 2)
        self.assertNotEqual(chart["oldSvg"], chart["newSvg"])
        raw = base64.b64decode(self.retrieve(key, True)["base64"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), result["archiveSha256"])
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.read("before/means.csv"), OLD)
            self.assertEqual(z.read("after/means.csv"), NEW)
            self.assertEqual(z.read("figures/" + image["id"] + "/after.svg"), base64.b64decode(chart["newSvg"]))
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["inputs"]["series.csv"], hashlib.sha256(UPDATED).hexdigest())
            self.assertNotIn("private output", json.dumps(manifest))
            self.assertNotIn("unrelated.csv", z.namelist())
            for rel, digest in manifest["files"].items():
                self.assertEqual(hashlib.sha256(z.read(rel)).hexdigest(), digest)

    def test_failed_script_after_writing_output_leaves_no_new_result(self):
        self.prepare(base.CODE + "\nif groups[3][-1] == 12: raise RuntimeError('synthetic failure')\n")
        plan = self.preview()
        with self.assertRaises(DomainError):
            self.approve(plan)
        self.unchanged()
        self.assertNotIn("lastRecompute", self.rpc())

    def test_ordinary_absolute_write_outside_the_copy_is_rejected(self):
        sentinel = self.home / "original.txt"
        sentinel.write_text("keep", encoding="utf-8")
        self.prepare(base.CODE + f"\nif groups[3][-1] == 12: Path({str(sentinel)!r}).write_text('changed')\n")
        plan = self.preview()
        with self.assertRaises(DomainError):
            self.approve(plan)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
        self.unchanged()
        self.assertNotIn("lastRecompute", self.rpc())

    def test_altered_stored_result_does_not_survive_archive_verification(self):
        self.prepare()
        key = self.approve(self.preview())["id"]
        with self.lib.selected(self.pid) as (project, lease, jobs):
            with project.transaction(write=True) as db:
                db.execute("""UPDATE workflow_comparisons SET summary=json_set(summary,
                    '$.comparison.tables[0].changes[0].delta','9999') WHERE id=?""", (key,))
        with self.assertRaises(DomainError):
            self.retrieve(key)

    def test_stale_figure_or_sandbox_policy_never_starts_a_local_script(self):
        self.prepare()
        image = self.plot()
        plan = self.preview()
        self.lib.save_vector(self.pid, image["id"], image["version"], image["svg"].replace("#2563a5", "red"))
        with patch.object(agent_tools, "execute_tool") as execute:
            with self.assertRaises(DomainError):
                self.approve(plan)
            plan = self.preview()
            with patch("workbench.tool_permissions.sandbox_required", return_value=True):
                with self.assertRaises((PermissionError, DomainError)):
                    self.approve(plan)
        execute.assert_not_called()

    def test_confirmed_numeric_input_is_checked_in_original_and_staged_project(self):
        self.src.write_bytes(base.SOURCE+b"2,5\n"*320)
        with patch("workbench.tool_permissions.MAX_INSPECTED_SCRIPT_BYTES", 1024):
            self.prepare()
            self.src.write_bytes(UPDATED+b"2,5\n"*320)
            plan = self.preview()
            self.assertEqual(plan["largeReferences"],["series.csv"])
            result = self.approve(plan)
            self.assertEqual(result["nodes"],["means","verify"])
            self.assertEqual(self.src.read_bytes(),UPDATED+b"2,5\n"*320)
            self.assertEqual(self.output.read_bytes(),OLD)

    def test_oversized_script_reference_warns_before_confirmation_and_preserves_policy(self):
        self.prepare()
        large = b"x,y\n"+b"1,2\n"*(1<<20)
        self.output.write_bytes(large)
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected dispatch")):
            plan = self.preview()
            self.assertEqual(plan["largeReferences"],["means.csv"])
            with self.assertRaises(PermissionError):
                self.approve(plan)
        self.assertEqual(self.output.read_bytes(),large)
        self.assertEqual(self.checkpoint.read_bytes(),self.original)
        self.assertNotIn("lastRecompute",self.rpc())

    def test_missing_current_output_is_regenerated_only_in_the_comparison(self):
        self.prepare()
        saved = self.root / "saved.csv"
        self.output.rename(saved)
        plan = self.preview()
        self.assertEqual(plan["protectedFiles"], [])
        result = self.approve(plan)
        self.assertIsNone(result["outputs"][0]["beforeSha256"])
        self.assertTrue(result["comparison"]["partial"])
        self.assertEqual(result["outputs"][0]["afterSha256"], hashlib.sha256(NEW).hexdigest())
        self.assertFalse(self.output.exists())
        self.assertEqual(saved.read_bytes(), OLD)

    def test_stop_between_review_and_approval_or_publication_revokes_the_grant(self):
        self.prepare()
        current = ["a"*64]
        with patch("workbench.program_recovery.stop_generation", side_effect=lambda:current[0]):
            plan = self.preview()
            current[0] = "b"*64
            with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("dispatched after stop")) as send:
                with self.assertRaises((DomainError,PermissionError)):
                    self.approve(plan)
                send.assert_not_called()
            plan = self.preview()
            real = agent_tools.execute_tool
            def stop(ctx,tool,args):
                result = real(ctx,tool,args)
                if tool=="sciauto_read_file":
                    current[0] = "c"*64
                return result
            with patch.object(agent_tools,"execute_tool",side_effect=stop):
                with self.assertRaises((DomainError,PermissionError)):
                    self.approve(plan)
        self.assertNotIn("lastRecompute",self.rpc())
        self.unchanged()

    def test_input_change_during_execution_prevents_publication(self):
        self.prepare()
        plan = self.preview()
        real = agent_tools.execute_tool
        def edit(ctx, tool, args):
            result = real(ctx, tool, args)
            if tool == "sciauto_run_python":
                self.src.write_bytes(UPDATED + b"5,6\n")
            return result
        with patch.object(agent_tools, "execute_tool", side_effect=edit), self.assertRaises(DomainError):
            self.approve(plan)
        self.assertNotIn("lastRecompute", self.rpc())
        self.unchanged()

    def two_scripts(self, second):
        nodes = [dict(id="means", tool="sciauto_run_python", inputs=["series.csv"], outputs=["means.csv"],
                      args=dict(code=base.CODE, checkpoint_id="average", use_docker=False)), second]
        self.rpc("workflow-create", nodes=nodes)
        reply = self.rpc("workflow-node", nodeOp="resume_workflow")
        for _ in nodes:
            review = reply["programReview"]
            approval = dict(reviewId=review["reviewId"], workflowRevision=review["workflowRevision"],
                            nodes=[n["id"] for n in review["nodes"]])
            reply = self.rpc("workflow-node", nodeOp="resume_workflow", workflowRevision=review["workflowRevision"],
                             programApproval=approval)
        self.assertEqual(reply["topology"]["status"], "complete")
        self.revision = reply["topology"]["workflowRevision"]
        self.src.write_bytes(UPDATED)

    def test_kept_writer_cannot_supply_a_different_nodes_previous_result(self):
        self.two_scripts(dict(id="final", tool="sciauto_run_python", outputs=["means.csv"],
                         args=dict(code="open('means.csv','w').write('later writer')",
                                   checkpoint_id="last", use_docker=False)))
        with self.assertRaises(DomainError):
            self.preview()
        self.assertEqual(self.output.read_text(), "later writer")

    def test_downstream_python_receives_the_fresh_output_in_a_new_copy(self):
        self.two_scripts(dict(id="sum", tool="sciauto_run_python", after=["means"], inputs=["means.csv"],
                         outputs=["total.txt"], args=dict(checkpoint_id="total", use_docker=False,
                         code="import csv\nrows=csv.DictReader(open('means.csv'))\n"
                              "open('total.txt','w').write(str(sum(int(row['y']) for row in rows)))")))
        plan = self.preview()
        result = self.approve(plan)
        self.assertEqual(result["nodes"], ["means", "sum"])
        raw = base64.b64decode(self.retrieve(result["id"], True)["base64"])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(archive.read("before/total.txt"), b"15")
            self.assertEqual(archive.read("after/total.txt"), b"17")
        self.assertEqual((self.root / "total.txt").read_bytes(), b"15")

    def test_confirmed_correction_follows_only_reviewed_output_into_archive(self):
        self.prepare()
        manual = OLD.replace(b"3,7", b"3,700")
        self.output.write_bytes(manual)

        def run(paths):
            plan = self.preview()
            approval = dict(reviewId=plan["reviewId"], nodes=["means", "verify"], manualCorrections=paths)
            return self.rpc("workflow-recompute", workflowRevision=self.revision, approval=approval)["result"]

        for invalid in (["series.csv"], ["means.csv"] * 2, "means.csv", [None]):
            with self.assertRaises(DomainError):
                run(invalid)
        result = run(["means.csv"])
        reply = self.retrieve(result["id"], True)
        self.assertTrue(self.retrieve(result["id"])["result"]["outputs"][0]["manualCorrection"])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(reply["base64"]))) as archive:
            self.assertTrue(json.loads(archive.read("manifest.json"))["outputBaselines"][0]["manualCorrection"])
            self.assertEqual(archive.read("before/means.csv"), manual)
        self.assertEqual(self.output.read_bytes(), manual)
        self.assertEqual(self.checkpoint.read_bytes(), self.original)

    def test_manually_changed_baseline_is_labelled_and_never_used_to_recreate_old_plot(self):
        self.prepare()
        self.plot()
        manual = OLD.replace(b"3,7", b"3,700")
        self.output.write_bytes(manual)
        plan = self.preview()
        self.assertEqual(plan["modifiedOutputs"], ["means.csv"])
        baseline = dict(path="means.csv",source="working",producer="means",consumers=["verify"],
                        recordedSha256=hashlib.sha256(OLD).hexdigest(),workingSha256=hashlib.sha256(manual).hexdigest())
        self.assertEqual(plan["outputBaselines"], [baseline])
        result = self.approve(plan)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(self.retrieve(result["id"], True)["base64"]))) as archive:
            self.assertEqual(json.loads(archive.read("manifest.json"))["outputBaselines"],[baseline])
            self.assertEqual(archive.read("before/means.csv"),manual)
        self.assertEqual(result["outputs"][0]["recordedSha256"], hashlib.sha256(OLD).hexdigest())
        self.assertEqual(result["comparison"]["figures"][0]["status"], "unavailable")
        self.assertEqual(result["comparison"]["tables"][0]["changes"][0]["delta"], "-691")
        self.assertEqual(self.output.read_bytes(), manual)
        with self.lib.selected(self.pid) as (project, lease, _):
            with project.transaction() as db:
                row = db.execute("PRAGMA foreign_key_list(workflow_comparisons)").fetchone()
                self.assertEqual(row["on_delete"], "CASCADE")

    def test_temporary_inputs_and_read_receipts_are_bound_to_the_approved_bytes(self):
        from workbench import workflow_recompute as runs
        self.prepare()
        original_stage = runs._stage
        def replace(root, node, available):
            original_stage(root, node, available)
            if node["id"] == "means":
                (root / "series.csv").write_bytes(base.SOURCE)
        with patch.object(runs, "_stage", side_effect=replace), self.assertRaises(DomainError):
            self.approve(self.preview())
        real = agent_tools.execute_tool
        def stale(ctx, name, args):
            actual = real(ctx, name, args)
            if name == "sciauto_read_file":
                return json.dumps(dict(json.loads(actual), sourceSha256="a"*64))
            return actual
        with patch.object(agent_tools, "execute_tool", side_effect=stale), self.assertRaises(DomainError):
            self.approve(self.preview())
        self.assertNotIn("lastRecompute", self.rpc())
        self.unchanged()

    def test_old_confirmation_wrong_chat_and_expired_approval_never_dispatch(self):
        self.prepare()
        other = self.lib.new_chat(self.pid)["id"]
        with patch.object(agent_tools, "execute_tool") as execute:
            with self.assertRaises(DomainError):
                self.rpc("workflow-recompute-preview", workflowRevision="0"*64)
            with self.assertRaises(DomainError):
                self.lib.lab_resources(self.pid, "r18-front", dict(action="workflow-recompute-preview",
                    chat=other, workflowId="series", workflowRevision=self.revision))
            plan = self.preview()
            with patch("workbench.program_review.time.monotonic", return_value=1e14), self.assertRaises(DomainError):
                self.approve(plan)
            self.src.write_bytes(base.SOURCE)
            with self.assertRaises(DomainError):
                self.preview()
            execute.assert_not_called()

    def test_changed_original_after_preview_rejects_confirmation(self):
        self.prepare()
        plan = self.preview()
        self.output.write_bytes(b"x,y\n1,33\n")
        with patch.object(agent_tools, "execute_tool") as execute, self.assertRaises(DomainError):
            self.approve(plan)
        execute.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"x,y\n1,33\n")
