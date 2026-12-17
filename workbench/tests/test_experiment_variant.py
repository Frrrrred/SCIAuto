"""The staged copy must preserve dependency and measurement identities."""
from hashlib import sha256
import json
from unittest import TestCase

from sciauto.contracts import DomainError
from workbench import experiment_variant as variants


class Variant(TestCase):
    def test_only_parameter_owners_and_transitive_consumers_are_selected(self):
        deps = {"independent":set(),"read":set(),"train":{"read"},"plot":{"train"},"export":{"plot"}}
        self.assertEqual(variants.affected(deps,{"train":{}}),{"train","plot","export"})
        self.assertEqual(variants.affected(deps,{}),set(deps))

    def test_variants_do_not_claim_incompatible_scores(self):
        obs = dict(unit="%",metric="accuracy",value=75.0,split="test",datasetPath="data",sample="all",
                   independentUnit="subject",uncertaintyRule="fixed",baseline="control")
        def payload(**kw):
            return json.dumps(obs|kw).encode()
        hashes = {"data":sha256(b"data").hexdigest()}
        def compare(**kw):
            return variants.measure("fit",payload(),payload(**kw),hashes,hashes)
        self.assertEqual(compare(value=73.5)["delta"],"-1.5")
        for change in (dict(sample="other"),dict(split="dev"),dict(unit="cm"),dict(metric="precision"),
                       dict(uncertaintyRule="changed"),dict(baseline="other"),dict(independentUnit="image")):
            self.assertIsNone(compare(**change))
        self.assertIsNone(variants.measure("fit",payload(),payload(),hashes,{"data":"0"*64}))
        for bad in (b'{}',b'{"value": NaN}',b'{"metric": 1, "metric": 2}',b'bad',b' '*(65536+1)):
            with self.assertRaises(DomainError):
                variants.measure("fit",payload(),bad,hashes,hashes)

    def test_inputs_are_rebound_to_the_new_producer_sha(self):
        old={"a":"0"*64,"b":"1"*64}
        self.assertEqual(variants.live_inputs(old,{"b":b"B","c":b"C"}),{"a":"0"*64,"b":sha256(b"B").hexdigest()})
        self.assertEqual(old["b"],"1"*64)
