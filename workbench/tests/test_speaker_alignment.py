from unittest import TestCase
from types import SimpleNamespace
from workbench.manuscript_driver import annotate_words,speaker_segments

class SpeakerFixtures(TestCase):
    def test_intervals_are_bounded_and_anonymous_labels_stable(self):
        segments=[SimpleNamespace(start=-.1,end=.4,speaker=9),SimpleNamespace(start=.5,end=.6,speaker=8),SimpleNamespace(start=.7,end=1.2,speaker=9),SimpleNamespace(start=1.3,end=1.4,speaker=4)]
        sorted_result=SimpleNamespace(sort_by_start_time=lambda:segments)
        engine=SimpleNamespace(sample_rate=100,process=lambda _:sorted_result)
        turns=speaker_segments(engine,[0]*100)
        self.assertEqual([(t["speaker"],t["start"],t["end"]) for t in turns],[(1,0,.4),(2,.5,.6),(1,.7,1.)])
        words=[{"start":.29,"end":.51},{"start":.41,"end":.48},{"start":.51,"end":.59}]
        annotate_words(words,turns)
        self.assertEqual([w["speaker"] for w in words],[1,None,2])
