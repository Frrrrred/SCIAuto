"""A workbench review is a decision about the same inputs used by the tool and contract."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from local_backend import Library
from rpc.evolution_rpc import _handle_release_gate
from workbench import agent_tools, manuscript_scope, research_contracts
from workbench.scientific_engines_pack import _h_release


class ManuscriptReview(unittest.TestCase):
    def test_scoped_review_shared_across_consumers_and_input_changes(self):
        lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())),[])
        project=lib.create("Review")
        pid=project["id"]
        chat=lib.new_chat(pid)["id"]
        root=Path(project["workdir"])
        def write(path,text):
            (root/path).write_bytes(text.encode())
            return hashlib.sha256(text.encode()).hexdigest()
        text="The second task ended sooner."
        quote="The measured difference was negative."
        doi="10.1000/synthetic"
        checksum=write("source.txt",f"DOI: {doi}\nMethods\n{quote}\n")
        manuscript="= Proof\n"+text
        paper=write("paper.typ",manuscript)
        package=write("README.md","Release inventory for the synthetic check.")
        fig=write("f.svg",'<svg xmlns="http://www.w3.org/2000/svg"><circle r="1"/></svg>')
        write("run.json",json.dumps(dict(totalBenchmarks=2,reportedBenchmarks=2)))
        write("analysis.py","print(1)")
        manifest=dict(manuscriptPath="paper.typ",codePath="analysis.py",runMetaPath="run.json",
            claimInventory=[dict(id="delta",text=text,tier="verified_literature",
                evidence=dict(path="source.txt",paperId=doi,sha256=checksum,quote=quote))],
            figuresManifest=[dict(path="f.svg",sha256=fig)],contributions=[dict(type="theory",claimIds=["delta"])])
        sha=write("manifest.json",json.dumps(manifest))
        args=dict(manifestPath="manifest.json",chat=chat)
        scope=_handle_release_gate(lib,pid,args)["bodyReview"]
        decision=dict(action="review-release-source",version=scope["version"],subject="claim:delta",
                      decision="supports",reason="Synthetic comparator matches the recorded direction.",base=0)
        _handle_release_gate(lib,pid,args|decision)
        for changed in (False,True):
            if changed:write("analysis.py","print(2)")
            ui=_handle_release_gate(lib,pid,args)
            with lib.selected(pid) as (proj,lease,_):
                ctx=agent_tools.ToolContext(project_path=root,chat_id=chat,job_id="",lease=lease,guard=lambda:proj.check(lease))
                ctx.host_project=proj
                model=_h_release(ctx,dict(manifest_path="manifest.json"))
                inputs,version=manuscript_scope.supplemental_inputs(root,manifest,sha)
                state=dict(manifest,id="release1",done=["write"],manifestSha=version,manuscriptText=manuscript,
                           contractArtifacts={"paper.typ":dict(run="release1",step="write",call="w",sha=paper),
                                              "README.md":dict(run="release1",step="write",call="w2",sha=package)})
                contract=research_contracts.validate_contract_completion(root,"release",state,review_ctx=ctx,integrity_inputs=inputs)
            self.assertEqual(ui["bodyReview"]["version"],model["bodyReview"]["version"])
            self.assertEqual([ui["passed"],model["passed"],contract["ok"]],[not changed]*3,contract)
            if changed:
                self.assertEqual(ui["bodyReview"]["priorVersions"][0]["version"],scope["version"])
                with self.assertRaises(ValueError):_handle_release_gate(lib,pid,args|decision)
