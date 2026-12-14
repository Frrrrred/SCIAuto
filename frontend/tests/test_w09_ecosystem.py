import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import local_installed_skills as installed
from workbench import agent_tools, paper2agent_factory as factory, ub_quality_and_memory as ub

class Ecosystem(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.ctx=agent_tools.ToolContext(project_path=self.root,chat_id="offline",job_id="0"*32)
    def test_skill_inventory_nested_duplicate_reference_and_content_cost(self):
        for rel,size in [("a/short",8),("b/deep/long",800),("b/nature-shared",40)]:
            p=self.root/rel/"SKILL.md"
            p.parent.mkdir(parents=True)
            name="nature-shared" if "nature" in rel else "solver"
            flags="user-invocable: false\n" if "nature" in rel else ""
            p.write_text(f"---\nname: {name}\ndescription: shared\n{flags}---\n"+"a"*size,"utf8")
        lib=SimpleNamespace(external_skill_roots=[self.root/"a",self.root/"b"],member_key=b"fixture")
        rows=installed.rows(lib,None)
        self.assertEqual(len(rows),2)
        self.assertEqual(len({r["slug"] for r in rows}),2)
        self.assertEqual(len({r["cost"]["bodyTokens"] for r in rows}),2)
        self.assertEqual([r["name"] for r in installed.references(lib,None)],["nature-shared"])
    def test_static_checks_all_sources_and_includes_last_hazard(self):
        for n in range(60):(self.root/f"a{n:02d}.py").write_text("N=4\n")
        (self.root/"z61.py").write_text("import random\nx=random.random()\n")
        r=ub._tool_quality_gate(self.ctx,{"path":"."})
        self.assertEqual(r["scan"]["scannedFiles"],61)
        self.assertTrue(any(w['file']=='z61.py' for w in r['numericalWarnings']))
        self.assertFalse(r['passedGate'])
    def test_test_results_are_measured_and_bound_to_file(self):
        for name,val in [('a',1),('b',2)]:
            (self.root/(name+'.py')).write_text('def fit():\n    return '+str(val)+'\n')
        empty=ub._tool_quality_gate(self.ctx,{"run_tests":True})
        self.assertFalse(empty['passedGate'])
        self.assertEqual(empty['unitTests']['executed'],0)
        (self.root/'test_a.py').write_text('import unittest\nfrom a import fit\nclass T(unittest.TestCase):\n    def test_one(self):self.assertEqual(fit(),1)\n')
        r=ub._tool_quality_gate(self.ctx,{"run_tests":True})
        self.assertEqual(r['unitTests']['passedCount'],1)
        fn={x['file']:x for x in r['functions'] if x['function']=='fit'}
        self.assertTrue(fn['a.py']['tested'])
        self.assertFalse(fn['b.py']['tested'])
    def test_paper_only_reports_no_mcp_and_empty_input_fails(self):
        p=self.root/'paper.md';p.write_text('# Calibration\nstep_size = 0.15\n')
        args={"workflow":"paper-to-skill","paper_path":"paper.md","name":"sample"}
        r=factory.run_paper2agent(self.ctx,args)
        self.assertIn('0.15',(self.root/r['skillPath']).read_text('utf8'))
        self.assertIsNone(r['mcpSelfTestPassed'])
        p.write_text('')
        with self.assertRaises(ValueError):factory.run_paper2agent(self.ctx,args)

    def test_coverage_starts_after_discovery_and_resolves_one_line_bodies(self):
        (self.root/"target.py").write_text("def collected(): return 7\ndef counted(): return 9\n")
        (self.root/"test_result.py").write_text(
            "import unittest\nfrom target import counted,collected\ncollected()\n"
            "class T(unittest.TestCase):\n    def test_actual(self): self.assertEqual(counted(),9)\n"
            "    def test_parts(self):\n        for i in range(2):\n            with self.subTest(i=i): self.skipTest('fixture')\n"
            "class S(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls): raise unittest.SkipTest('class fixture')\n"
            "    def test_hidden(self): self.fail()\n")
        nested=self.root/"other"
        (nested/".sciauto").mkdir(parents=True)
        (nested/".sciauto/project.sqlite3").touch()
        (nested/"__init__.py").touch()
        (nested/"test_nested.py").write_text("raise ValueError('nested project imported')")
        r=ub._tool_quality_gate(self.ctx,{"path":"target.py","run_tests":True})
        by_name={v["function"]:v for v in r["functions"]}
        self.assertFalse(by_name["collected"]["tested"])
        self.assertTrue(by_name["counted"]["tested"])
        self.assertEqual(r["unitTests"]["discovered"],3)
        self.assertEqual(r["unitTests"]["executed"],2)
        self.assertEqual(r["unitTests"]["passedCount"],1)
        self.assertEqual(r["unitTests"]["subtests"]["skipped"],2)
        self.assertIn("skipped",r["unitTests"]["fixtureEvents"])
        (self.root/"other_target.py").write_text("def absent(): return 7\n")
        no=ub._tool_quality_gate(self.ctx,{"path":"other_target.py","run_tests":True})
        self.assertTrue(no["unitTests"]["passed"])
        self.assertFalse(no["targetExecutionObserved"])
        self.assertFalse(no["passedGate"])

    def test_seeded_generator_does_not_cover_other_calls(self):
        import ast
        src = "# np.random.seed(42)\nimport numpy as np\na=np.random.default_rng(123)\nb=np.random.default_rng()\nc=np.random.rand()\n"
        warnings=ub._scan_numerical_hazards("example.py",src,ast.parse(src))
        self.assertEqual(sorted(w["line"] for w in warnings),[4,5])

    def test_runtime_extracts_actual_pdf_text(self):
        import fitz
        from unittest.mock import patch
        pdf=self.root/"parameters.pdf"
        with fitz.open() as document:
            document.new_page().insert_text((72,72),"step_size = 0.15")
            document.save(pdf)
        with patch.object(factory,"select_python_runtime",wraps=factory.select_python_runtime) as selected:
            sections=factory._extract_paper_sections(pdf)
            self.assertEqual(sections["parameters"],[{"name":"step_size","value":"0.15"}])
            selected.assert_called_once()


    def test_package_publish_retries_transient_windows_directory_lock(self):
        from unittest.mock import patch
        paper = self.root/"paper.md"
        paper.write_text("# Study\nx = 2\n")
        original = Path.rename
        attempts = []
        def rename(path, destination):
            attempts.append(str(destination))
            if len(attempts)==1:
                error = PermissionError("temporary file handle")
                error.winerror = 5
                raise error
            return original(path, destination)
        with patch.object(Path, "rename", rename):
            out = factory.run_paper2agent(self.ctx, {"name":"locked","workflow":"paper-to-skill","paper_path":"paper.md"})
        self.assertEqual(len(attempts), 2)
        self.assertTrue((self.root/out["skillPath"]).is_file())

    def test_generated_mcp_schema_and_dependency_version(self):
        import subprocess
        src = self.root/"repo"/"solver"
        src.mkdir(parents=True)
        (src/"__init__.py").touch()
        coefficient = src/"coeff.py"
        coefficient.write_text("GAIN = 2\n")
        (src/"core.py").write_text("from .coeff import GAIN\n"
            "def score(xs: list[float], *, weights: dict[str,int]):\n"
            "    return sum(xs)*weights['w']*GAIN\n")
        (self.root/"__init__.py").touch()
        (self.root/"core.py").write_bytes((src/"core.py").read_bytes())
        for selected in ("repo", "repo/solver/core.py", "core.py"):
            with self.subTest(selected=selected):
                coefficient = (self.root if selected=="core.py" else src)/"coeff.py"
                coefficient.write_text("GAIN = 2\n")
                result = factory.run_paper2agent(self.ctx, {"name":selected.replace("/","-"),"workflow":"repo-to-mcp","code_path":selected})
                def call():
                    messages = [{"id":1,"method":"tools/list"},{"id":2,"method":"tools/call",
                        "params":{"name":"score","arguments":{"xs":[1.5,2.5],"weights":{"w":3}}}}]
                    cp = subprocess.run([result["pythonRuntime"],"-I","-B",str(self.root/result["mcpServerPath"])],
                        input="".join(json.dumps(dict(m,jsonrpc="2.0"))+"\n" for m in messages),
                        text=True,capture_output=True,check=True,timeout=12)
                    return [json.loads(line)["result"] for line in cp.stdout.splitlines()]
                catalogue, reply = call()
                props = catalogue["tools"][0]["inputSchema"]["properties"]
                self.assertEqual(props["xs"], {"type":"array","items":{"type":"number"}})
                self.assertEqual(props["weights"], {"type":"object","additionalProperties":{"type":"integer"}})
                self.assertEqual(json.loads(reply["content"][0]["text"])["result"],24)
                import os, py_compile
                timestamp = coefficient.stat()
                py_compile.compile(str(coefficient),doraise=True)
                coefficient.write_text("GAIN = 3\n")
                os.utime(coefficient, ns=(timestamp.st_atime_ns,timestamp.st_mtime_ns))
                self.assertTrue(call()[1]["isError"])
                regenerated = factory.run_paper2agent(self.ctx, {"name":selected.replace("/","-"),"workflow":"repo-to-mcp","code_path":selected})
                result = regenerated
                self.assertEqual(json.loads(call()[1]["content"][0]["text"])["result"],36)

    def test_manifest_same_size_same_mtime_invalidates_prior_stamp(self):
        import os
        p=self.root/"entry/SKILL.md"
        p.parent.mkdir()
        p.write_text("---\nname: demo\ndescription: common\n---\nversion A\n")
        lib=SimpleNamespace(external_skill_roots=[self.root],member_key=b"fixture")
        row=installed.rows(lib,None)[0]
        st=p.stat()
        p.write_bytes(p.read_bytes().replace(b"version A",b"version B"))
        os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
        with self.assertRaises(installed.SkillUnavailable):
            installed.lookup(lib,None,row["slug"],preview_stamp=row["stamp"])
