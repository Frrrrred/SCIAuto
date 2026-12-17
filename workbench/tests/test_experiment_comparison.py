"""Cross-version comparisons use only bounded, receipt-bound observations."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import identity


OBSERVATION = dict(metric="accuracy", unit="%", value=80.2, split="test", datasetPath="data.json",
                   sample="fixed", independentUnit="subject", uncertaintyRule="fixed cohort", baseline="reference")


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Comparison(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = SimpleNamespace(path=self.root, key=identity.directory_key(self.root))
        (self.root / "data.json").write_bytes(b"[2,3]")

    def freeze(self, observation=None, *, name="result.json", **fields):
        from workbench import experiment_comparison as cmp
        data = observation if isinstance(observation,bytes) else json.dumps(observation or OBSERVATION).encode()
        (self.root/name).write_bytes(data)
        node = dict(id="eval",tool="sciauto_run_python",inputs={"data.json":digest(b"[2,3]")},
                    outputs={name:digest(data)},parameters={"seed":1},argsSha256="b"*64,
                    runtime={"version":"3.12.14"},codeSha256="c"*64)
        node.update(fields)
        return dict(reusable=True, fingerprint="f"*64,nodes=[node],metrics=cmp.collect_metrics(self.project,[node]))

    def compare(self,left,right):
        from workbench import experiment_comparison as cmp
        return cmp.compare(left,right)

    def test_receipt_bound_decimal_difference_survives_file_change_without_reading_worktree(self):
        left = self.freeze()
        right = self.freeze(dict(OBSERVATION,value=80.3,extra="private-text"))
        (self.root/"result.json").unlink()
        result = self.compare(left,right)
        metric, = result["metrics"]
        self.assertEqual((metric["metric"],metric["unit"],metric["delta"]),("accuracy","%","0.1"))
        self.assertEqual((metric["before"],metric["after"],metric["reason"]),("80.2","80.3",""))
        self.assertNotIn("private-text",str((result,right["metrics"])))
        self.assertEqual([row["field"] for row in result["differences"]],["outputs.result.json"])
        self.assertFalse(result["truncated"])

    def test_every_identity_dimension_is_required_for_a_delta(self):
        left = self.freeze()
        for key,value in (("unit","ratio"),("independentUnit","cell"),("sample","other"),("split","train"),
                          ("uncertaintyRule","bootstrap"),("baseline","control"),("baselineVersion",1),
                          ("datasetPath","other.csv"),("metric","loss")):
            with self.subTest(key=key):
                right=self.freeze({**OBSERVATION,key:value},inputs={"data.json":digest(b"[2,3]"),
                                                                   "other.csv":digest(b"[2,3]")})
                metrics=self.compare(left,right)["metrics"]
                self.assertTrue(metrics)
                self.assertTrue(all(item["delta"] is None and item["reason"] for item in metrics))
        changed=self.freeze(inputs={"data.json":digest(b"[2,4]")})
        item,=self.compare(left,changed)["metrics"]
        self.assertIsNone(item["delta"])
        self.assertIn("数据",item["reason"])

    def test_version_type_and_missing_identity_are_not_equivalent(self):
        left=self.freeze(dict(OBSERVATION,baselineVersion=1))
        for value in ("1", True, -1, None, "", 1.0):
            right=self.freeze(dict(OBSERVATION,baselineVersion=value))
            with self.subTest(version=value):
                self.assertTrue(all(m["delta"] is None for m in self.compare(left,right)["metrics"]))
        right=self.freeze(dict(OBSERVATION,baselineVersion=1))
        self.assertEqual(self.compare(left,right)["metrics"][0]["delta"],"0.0")
        ignored={k:v for k,v in OBSERVATION.items() if k!="sample"}
        self.assertTrue(all(m["delta"] is None for m in self.compare(self.freeze(ignored),self.freeze(ignored))["metrics"]))

    def test_invalid_bytes_size_and_duplicates_are_never_comparable_even_against_themselves(self):
        raw=json.dumps(OBSERVATION).encode()
        for bad in (raw[:-1]+b',"value": 99}',raw[:-1]+b',"other":{"a":0,"a":3}}',b"["*1200+b"]"*1200,
                    b"null",b"\xff",raw+b" "*1024**2, b"{}",
                    raw.replace(b"80.2",b"9"*65),raw.replace(b"80.2",b"0."+b"1"*63),
                    *(raw.replace(b"80.2",x) for x in (b"1e999",b"NaN",b"-Infinity",b"true",b'"12"',b"null"))):
            with self.subTest(head=bad[-18:]):
                snap=self.freeze(bad)
                result=self.compare(snap,snap)
                self.assertFalse(any(m["delta"] is not None for m in result["metrics"]))

    def test_disambiguate_nodes_but_never_choose_one_of_several_same_name_results(self):
        left=self.freeze()
        other=self.freeze(id="other")
        unmatched=self.compare(left,other)["metrics"]
        self.assertEqual({row["node"] for row in unmatched},{"eval","other"})
        self.assertTrue(all("仅一侧" in row["reason"] for row in unmatched))
        right=left|{"metrics":left["metrics"]*2}
        metric,=self.compare(left,right)["metrics"]
        self.assertIsNone(metric["after"])
        self.assertIsNone(metric["delta"])
        self.assertIn("不唯一",metric["reason"])
        self.assertEqual([r["field"] for r in self.compare(left,other)["differences"]],["node","node"])

    def test_bad_second_source_only_blocks_the_affected_metric_or_node(self):
        from workbench import experiment_comparison as cmp
        original=self.freeze()
        other=self.freeze(id="other",name="other.json")
        loss=self.freeze(dict(OBSERVATION,metric="loss"),name="loss.json")
        nodes=original["nodes"]+other["nodes"]
        outputs=nodes[0]["outputs"]
        outputs.update(loss["nodes"][0]["outputs"])
        baseline=original|dict(nodes=nodes,metrics=cmp.collect_metrics(self.project,nodes))
        no_baseline={k:v for k,v in OBSERVATION.items() if k!="baseline"}
        for bad,known in ((dict(OBSERVATION,value="oops"),True),(no_baseline,True),(b"{",False)):
            with self.subTest(invalid=bad):
                damaged=self.freeze(bad,name="extra.json")
                extra=nodes[0]|dict(outputs=outputs|damaged["nodes"][0]["outputs"])
                updated=[extra,nodes[1]]
                mixed=baseline|dict(nodes=updated,metrics=cmp.collect_metrics(self.project,updated))
                result=self.compare(baseline,mixed)
                rows={(row["node"],row["metric"]):row for row in result["metrics"]}
                self.assertIsNone(rows["eval","accuracy"]["delta"])
                self.assertIn("不完整",rows["eval","accuracy"]["reason"])
                self.assertEqual(rows["eval","loss"]["delta"],"0.0" if known else None)
                self.assertEqual(rows["other","accuracy"]["delta"],"0.0")

    def test_mismatched_output_or_dataset_binding_in_a_snapshot_cannot_supply_a_value(self):
        left=self.freeze()
        for change in (dict(outputs={}),dict(inputs={})):
            right=left|dict(nodes=[left["nodes"][0]|change])
            comparisons=self.compare(left,right)["metrics"]
            self.assertTrue(all(r["delta"] is None and r["reason"] for r in comparisons))
        corrupt=left|dict(metrics=[left["metrics"][0]|{"value":"not-a-number"}])
        self.assertNotIn("not-a-number",str(self.compare(left,corrupt)))
        flagged=left|dict(metrics=[left["metrics"][0]|{"issue":"invalid"}])
        row,=self.compare(flagged,left)["metrics"]
        self.assertIsNone(row["delta"])
        self.assertIn("不完整",row["reason"])

    def test_json_budget_includes_non_metric_files_and_disables_partial_pairs(self):
        snapshot=self.freeze()
        outputs=snapshot["nodes"][0]["outputs"]|{f"z{i}.json":digest(b"{}") for i in range(32)}
        for path in outputs:
            if path.startswith("z"):
                (self.root/path).write_bytes(b"{}")
        full=self.freeze(outputs=outputs)
        result=self.compare(snapshot,full)
        self.assertTrue(result["truncated"])
        metric,=result["metrics"]
        self.assertIsNone(metric["delta"])
        self.assertIn("超限",metric["reason"])

    def test_json_limit_is_inclusive_and_an_extra_byte_cannot_match_the_prefix(self):
        raw=json.dumps(OBSERVATION).encode().ljust(65536)
        full=self.freeze(raw)
        self.assertEqual(full["metrics"][0]["value"],"80.2")
        extended=self.freeze(raw+b" ",outputs={"result.json":digest(raw)})
        self.assertNotIn("80.2",str(extended["metrics"]))

    def test_sampling_identity_requires_nonempty_bounded_text(self):
        left=self.freeze(dict(OBSERVATION,sample="x"*512))
        self.assertEqual(self.compare(left,left)["metrics"][0]["delta"],"0.0")
        for text in ("  ", "x"*513, 42):
            invalid=self.freeze(dict(OBSERVATION,sample=text))
            self.assertNotIn("80.2",str(invalid["metrics"]))
        protected=self.freeze(dict(OBSERVATION,datasetPath="credentials.json"),inputs={"credentials.json":"f"*64})
        self.assertNotIn("80.2",str(protected["metrics"]))

    def test_only_safe_runtime_metadata_can_cross_the_projection(self):
        expected=dict(language="python",transport="host",timeoutSec=30,launcherStamp="d"*64)
        entries=self.compare(self.freeze(),self.freeze(runtime=expected))["differences"]
        self.assertEqual({row["field"][8:]:row["after"] for row in entries if row["after"] is not None},expected)
        unsafe=self.freeze(runtime=dict(language="private-lang",transport="private-host",timeoutSec=True))
        self.assertNotIn("private-",str(self.compare(self.freeze(),unsafe)))

    def test_finite_floats_and_real_node_ids_are_not_filtered_as_private_free_text(self):
        original=self.freeze(id="tokenize")
        changed=self.freeze(id="tokenize",parameters={"threshold":1e21,"epochs":2**53,"seed":False})
        result=self.compare(original,changed)
        fields={row["field"]:row["after"] for row in result["differences"]}
        self.assertEqual(fields,{"parameters.seed":False,"parameters.threshold":1e21})
        self.assertEqual(result["metrics"][0]["node"],"tokenize")

    def test_credential_shaped_node_is_rejected_before_any_projection(self):
        with self.assertRaises(ValueError):
            self.freeze(id="ghp_"+"x"*24)

    def test_missing_node_evidence_cannot_mark_a_duplicate_even_with_matching_fingerprint(self):
        snapshot=self.freeze()
        self.assertFalse(self.compare(snapshot,snapshot|dict(nodes=[]))["duplicate"])

    def test_blank_or_secret_metric_labels_and_private_paths_never_leave_collection(self):
        for name in (" secret ", "private-data", "sk-12345678", "accuracy\nspoof", "x"*49, 1,
                     "import os", "/home/user/data.csv"):
            with self.subTest(name=name):
                snap=self.freeze(dict(OBSERVATION,metric=name))
                self.assertFalse(any(row.get("value") for row in snap["metrics"]))
        snap=self.freeze(dict(OBSERVATION,unit="/home/user/data.csv"))
        self.assertNotIn("/home/user",str(snap["metrics"]))
        marker="ghp_"+"x"*24
        snap=self.freeze(dict(OBSERVATION,metric=marker))
        self.assertNotIn(marker,str(snap["metrics"]))
        self.assertNotIn(marker,str(self.compare(self.freeze(),self.freeze(name=marker+".json"))))
        for path in ("../out.json",".git/out.json","dir/private-key.json","secrets.json","log\\report.json"):
            with self.subTest(path=path):
                snap=self.freeze(outputs={path:"0"*64})
                self.assertNotIn(path,str(self.compare(self.freeze(),snap)["differences"]))

    def test_wrong_file_hash_missing_input_or_noncomputing_writer_cannot_supply_a_measurement(self):
        for overrides in ({"outputs":{"result.json":"a"*64}},{"inputs":{}},{"inputs":{"data.json":"bad"}},
                          {"outputs":{"missing.json":"a"*64}},{"tool":"sciauto_write_file"}):
            with self.subTest(fields=overrides):
                snap=self.freeze(**overrides)
                self.assertFalse(any(m["delta"] is not None for m in self.compare(snap,snap)["metrics"]))

    def test_private_paths_hardlinks_and_blind_locks_cannot_be_read(self):
        from workbench import experiment_comparison as cmp
        private=self.freeze(name="credentials.json")
        self.assertNotIn("80.2",str(private["metrics"]))
        snapshot=self.freeze()
        with patch("workbench.hooks._list_blind_locks_readonly",side_effect=[[],["result.json"]]):
            with self.assertRaises(PermissionError):
                cmp.collect_metrics(self.project,snapshot["nodes"])
        os.link(self.root/"result.json",self.root/"alias.json")
        self.assertNotIn("80.2",str(cmp.collect_metrics(self.project,snapshot["nodes"])))

    def test_duplicate_requires_verified_fingerprint_and_both_candidates(self):
        left=self.freeze()
        self.assertTrue(self.compare(left,left)["duplicate"])
        for update in ({"reusable":False},{"fingerprint":None},{"fingerprint":"0"*64}):
            self.assertFalse(self.compare(left,left|update)["duplicate"])
        self.assertFalse(self.compare(left|{"fingerprint":"x"},left|{"fingerprint":"x"})["duplicate"])

    def test_differences_are_bounded_and_never_copy_commands_secrets_or_raw_parameters(self):
        left=self.freeze()
        right=self.freeze(parameters={"lr":0.2,"seed":2,"api_key":"private-value","steps":"private-steps"},
                          runtime={"version":"3.13.2","environmentSha256":"e"*64,"launcherStamp":"private-stamp",
                                   "stdout":"private-log"},codeSha256="a"*64,argsSha256="d"*64,
                          inputs={"data.json":"e"*64,".env":"a"*64,"credentials.json":"b"*64},code="private-code")
        rows=self.compare(left,right)["differences"]
        fields={r["field"]:r for r in rows}
        self.assertTrue({"parameters.lr","parameters.seed","runtime.version","runtime.environmentSha256",
                         "inputs.data.json","codeSha256","argsSha256"}<=set(fields))
        self.assertEqual(fields["parameters.seed"]["after"],2)
        for secret in ("private-",".env'","api_key","credentials.json"):
            self.assertNotIn(secret,str(rows))
        extra=self.freeze(inputs={f"part-{i}.csv":"f"*64 for i in range(1000)})
        result=self.compare(left,extra)
        self.assertTrue(result["truncated"])
        self.assertLess(len(result["differences"]),1000)
