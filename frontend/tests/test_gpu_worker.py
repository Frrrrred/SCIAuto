import hashlib,json,os,tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
import gpu_worker as worker

class GPUWorker(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root/"files").mkdir()
        self.write(b"sample,count\na,-8\nb,3\nc,7\n")
        self.enterContext(patch.dict(os.environ,{"SLURM_JOB_ID":"123","SLURMD_NODENAME":"node03"}))
        self.enterContext(patch.object(worker.socket,"gethostname",return_value="node03"))
    def write(self,raw):
        (self.root/"files/counts.csv").write_bytes(raw)
        proof={"files":{"counts.csv":hashlib.sha256(raw).hexdigest()},"source":"fixture"}
        (self.root/"receipt.json").write_text(json.dumps(proof))
    def test_rejects_headnode_before_loading_driver(self):
        with patch.object(worker.socket,"gethostname",return_value="headnode"),patch.object(worker,"Cuda") as cuda,self.assertRaises(ValueError):
            worker.run(self.root,"node03")
        cuda.assert_not_called()
    def test_unexpected_result_is_never_published_or_substituted(self):
        with patch.object(worker.Cuda,"__init__",return_value=None),patch.object(worker.Cuda,"reduce",return_value=((0,0,0),{})),self.assertRaises(ValueError):
            worker.run(self.root,"node03")
        self.assertFalse((self.root/"gpu-result.json").exists())
    def test_published_receipt_preserves_input_and_does_not_replace_existing_file(self):
        with patch.object(worker.Cuda,"__init__",return_value=None),patch.object(worker.Cuda,"reduce",return_value=((2,-8,7),{"device":"fixture"})):
            worker.run(self.root,"node03")
            artifact=self.root/"gpu-result.json";raw=artifact.read_bytes()
            with self.assertRaises(FileExistsError):worker.run(self.root,"node03")
        self.assertEqual(raw,artifact.read_bytes())
        receipt=json.loads(raw)
        self.assertEqual(receipt["statistics"],dict(rows=3,total=2,minimum=-8,maximum=7,mean=2/3))
        self.assertEqual(receipt["execution"]["slurmJobId"],"123")
    def test_rejects_changed_or_unrepresentable_input(self):
        (self.root/"files/counts.csv").write_text("sample,count\na,7")
        with self.assertRaises(ValueError):worker.inputs(self.root)
        for raw in (b"count\n",b"other\n7\n",b"count\n2147483648\n",b"count\n-2147483649\n"):
            self.write(raw)
            with self.assertRaises(ValueError):worker.inputs(self.root)
