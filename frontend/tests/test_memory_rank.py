from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch
from workbench import memory_rank as rank
from workbench import memory_encoder
import local_memory_search as search


class Ranking(TestCase):
    def test_direction_and_disposition_are_independent(self):
        self.assertEqual(rank.stance("升高压力使流量减少"), (-1, 0))
        self.assertEqual(rank.stance("设定完成后，可以保留"), (0, 1))
        self.assertTrue(rank.compatible((0,1), "频率增长"))
        self.assertFalse(rank.compatible((0,1), "排除"))
        self.assertFalse(rank.compatible((1,0), "逐渐下降"))
        self.assertTrue(rank.compatible((1,0), "并未下降"))

    def test_windows_overlap_tail_and_uninformative_heading(self):
        text = "中"*323
        self.assertEqual(list(rank.passages(text)), [text[:320], text[256:]])
        def parts(heading,body,direction):
            return list(rank.candidates(dict(heading=heading,body=body),direction))
        self.assertEqual(parts("标题\n重复的中性摘要","数量下降", (1,0)), [])
        self.assertEqual(parts("数量下降","数目增加", (1,0)), ["数目增加"])
        self.assertEqual(parts("目录","A\nB", (0,0)), ["目录","A","B"])
        self.assertFalse(search.literal_match("低温抑制降解",dict(heading="研究",body="低温抑制降解的预期被推翻，实测反而更快。"),rank.stance("低温抑制降解")))

    def test_absolute_and_relative_cutoff_ties_empty_and_order(self):
        self.assertEqual(rank.relevant([]), [])
        self.assertEqual(rank.relevant([None, .599, .600, .605]), [3,2])
        self.assertEqual(rank.relevant([.96,.90,.87,.90]), [0,1,3])

    def test_worker_errors_and_slots(self):
        args=["docker","run"]
        with patch.object(search,"SLOTS") as slots, patch.object(search,"encode",side_effect=ValueError):
            slots.acquire.return_value=False
            with self.assertRaises(OSError):search.semantic_scores("q", [])
            slots.release.assert_not_called()
            slots.acquire.return_value=True
            with self.assertRaises(ValueError):search.semantic_scores("q", [])
            slots.release.assert_called_once()
        with patch.object(search.subprocess,"run",side_effect=[subprocess.TimeoutExpired(args,45),None]) as run:
            with self.assertRaises(subprocess.TimeoutExpired):search.encode("q", [])
            command=run.call_args_list[0].args[0]
            self.assertIn("--network=none", command)
            self.assertIn("--pull=never", command)
            self.assertIn("--read-only", command)
            self.assertEqual(run.call_args_list[1].args[0][-1],command[command.index("--name")+1])
        with patch.object(search.subprocess,"run",return_value=subprocess.CompletedProcess(args,0,b"[null, 0.92]")):
            self.assertEqual(search.encode("q",["a","b"]),[None,.92])

    def test_batch_passages_take_the_best_by_document(self):
        class Vectors(list):
            def __matmul__(self, vector):return list(self)
        class Encoder:
            def vectors(self, texts):return Vectors([{"Q":1,"A":0,"B":.6,"C":.3}.get(t,.5) for t in texts])
        with patch.dict(sys.modules,memory_rank=rank):
            docs=[dict(heading="A",body="B\nC"),dict(heading="",body="C"),dict(heading="",body="")]
            self.assertEqual(memory_encoder.scores("Q",docs,Encoder()),[.6,.3,None])

