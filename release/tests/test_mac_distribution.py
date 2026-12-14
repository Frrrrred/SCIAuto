"""Check the publishing boundary without contacting Apple."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from release.tests import mac_install


class DistributionCheck(TestCase):
    def setUp(self):
        self.dist = Path(self.enterContext(TemporaryDirectory()))
        self.file = self.dist / "notarization.json"
        self.image = self.dist / "SCIAuto.dmg"
        self.digest = "f" * 64
        self.good = dict(status="Accepted", sha256=self.digest, nestedMachO=3, stapled=True, appGatekeeper=True,
                         dmgGatekeeper=True, id="549bafb2-0df1-47b6-a5db-761343b4a5f3", teamId="A123456789")
        self.run = self.enterContext(mock.patch.object(mac_install, "run"))

    def test_missing_rejected_or_wrong_receipt_stops_before_install(self):
        with self.assertRaises((RuntimeError, FileNotFoundError)):
            mac_install.check_distribution(self.image, self.digest, signed=True)
        for key, bad in [("status","Invalid"), ("sha256","0"*64), ("stapled",False),
                         ("appGatekeeper",False), ("dmgGatekeeper",False), ("nestedMachO",0)]:
            self.file.write_text(json.dumps(dict(self.good, **{key: bad})))
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                mac_install.check_distribution(self.image, self.digest, signed=True)
        self.run.assert_not_called()

    def test_preview_cannot_claim_notarization(self):
        self.assertEqual(mac_install.check_distribution(self.image, self.digest, signed=False), "preview")
        self.file.write_text(json.dumps(self.good))
        with self.assertRaises(RuntimeError):
            mac_install.check_distribution(self.image, self.digest, signed=False)
        self.run.assert_not_called()

    def test_real_distribution_requires_live_stapler_and_gatekeeper_checks(self):
        self.file.write_text(json.dumps(self.good))
        self.assertEqual(mac_install.check_distribution(self.image, self.digest, signed=True), "notarized")
        self.assertEqual(self.run.call_args_list[0].args, ("xcrun","stapler","validate",self.image))
        self.assertIn("spctl", self.run.call_args_list[1].args)
        self.run.side_effect = RuntimeError("Rejected")
        with self.assertRaisesRegex(RuntimeError, "Rejected"):
            mac_install.check_distribution(self.image, self.digest, signed=True)
