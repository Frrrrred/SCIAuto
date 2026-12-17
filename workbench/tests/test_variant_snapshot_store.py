"""Offline verification of versioned environment and input isolation evidence."""
from contextlib import closing
from io import BytesIO
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from workbench import dag_receipts, experiment_io, experiment_variant_store as store
from workbench.tests import test_experiment_variant_store as base


class SnapshotStore(TestCase):
    action = base.VariantStore.action

    def setUp(self):
        base.VariantStore.setUp(self)
        self.conn = self.enterContext(closing(sqlite3.connect(self.db)))
        self.env = dict(schemaVersion=1, launcherStamp="1"*64, launcherPathSha256="2"*64,
                        executableSha256="3"*64, pythonVersion="3.12.14", platform="win32",
                        condaStatus="absent", condaCount=0, condaSha256=None,
                        cudaVisibility="configured", cudaConfigSha256="4"*64)
        self.plan = experiment_io.describe({"cases":9,"original":len(self.before)},["cases"],["original"])
        self.receipt = dict(node="calculate", transport="host", language="python", version="3.12.14",
                            inputSha256="5"*64, launcherStamp="1"*64, launcherPathSha256="2"*64)

    def make(self, *, env=None, plan=None, receipt=None, drop=(), bad_hash=False, extra_run=False, drift=None):
        result, raw = base.build(self.identity, before=self.before)
        with ZipFile(BytesIO(raw)) as archive:
            payload = {k:archive.read(k) for k in archive.namelist()}
        manifest = json.loads(payload.pop("manifest.json"))
        result.pop("archiveSha256")
        facts = self.env | (env or {})
        facts["environmentSha256"] = "f"*64 if bad_hash else dag_receipts.digest(facts)
        result.update(environment=facts, isolation=self.plan | (plan or {}))
        executions = [self.receipt | (receipt or {})]
        manifest.update(environment=facts, isolation=result["isolation"],
                        steps=[dict(id="calculate", tool="sciauto_run_python")],
                        executions=executions*2 if extra_run else executions)
        if drift == "environment":
            changed = dict(self.env, cudaVisibility="disabled")
            result[drift] = dict(changed,environmentSha256=dag_receipts.digest(changed))
        if drift == "isolation":
            result[drift] = dict(self.plan,inputBytes=10)
        for where, key in drop:
            (result if where=="result" else manifest).pop(key)
        payload["comparison.json"] = json.dumps(result).encode()
        manifest.update(files={k:base.sha(v) for k,v in payload.items()},comparisonSha256=dag_receipts.digest(result))
        raw = BytesIO()
        with ZipFile(raw,"w") as archive:
            archive.writestr("manifest.json",json.dumps(manifest))
            for name, body in payload.items():
                archive.writestr(name, body)
        return dict(result, archiveSha256=base.sha(raw.getvalue())), raw.getvalue()

    def test_legacy_and_redacted_v1_read_without_probing_local_launcher(self):
        present = dict(condaStatus="present", condaCount=3, condaSha256="e"*64, pythonVersion=None)
        with patch("workbench.experiment_environment.capture", side_effect=AssertionError("local probe")):
            for row in (base.build(self.identity,before=self.before), self.make(), self.make(env=present)):
                with self.subTest(keys=set(row[0])):
                    store.append(self.conn,self.scope,self.identity,*row)
                    self.assertEqual(store.recent(self.conn,self.scope,self.identity), [row[0]])
                    self.conn.rollback()

    def test_inconsistent_or_partial_evidence_refused_even_after_outer_rehash(self):
        cases = [dict(drop=[(where,key)]) for where in ("result","manifest") for key in ("environment","isolation")]
        cases += [dict(drift="environment"),dict(drift="isolation"),
                  dict(drop=[("manifest","executions")]),dict(drop=[("manifest","steps")]),
                  dict(extra_run=True),dict(bad_hash=True)]
        cases += [dict(plan={key:value}) for key,value in (
            ("inputBytes",-1),("inputBytes",True),("inputBytes",(8<<30)+1),("originalBytes",1),
            ("originalBytes",float(len(self.before))),("schemaVersion",True),("policy","any"),
            ("chunkBytes",0),("digest","sha1"),("rawPath","private"))]
        cases += [dict(env={key:value}) for key,value in (
            ("executableSha256","wrong"),("schemaVersion",True),("platform","other-host"),
            ("condaStatus","unverified"),("condaCount",False),("condaCount",1),("condaSha256","c"*64),
            ("condaStatus","present"),("cudaVisibility","unsafe"),("cudaConfigSha256",None),
            ("pythonVersion","3.11.4"),("pythonVersion","custom"),("launcherPath","private"))]
        cases += [dict(receipt={key:value}) for key,value in (
            ("launcherStamp","0"*64),("launcherPathSha256","1"*64),("language","r"),
            ("transport","remote"),("node","another"),("inputSha256",None))]
        store.append(self.conn,self.scope,self.identity,*self.make())
        key = (self.scope,self.identity["workflowId"],self.identity["workflowRevision"],self.identity["versionId"])
        for change in cases:
            result, raw = self.make(**change)
            token = dag_receipts.digest(["sciauto.experiment-variant.v1",key,(key[0],key[3]),result])
            self.conn.execute("UPDATE experiment_variants SET summary=?,bundle=?,checksum=?",
                              (json.dumps(result),raw,token))
            with self.subTest(change=change),self.assertRaises(ValueError):
                store.download(self.conn,self.scope,self.identity,result["id"])
