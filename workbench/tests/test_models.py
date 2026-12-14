from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest

from sciauto.catalog import PublishedModel
from sciauto.windows_manager import ManagerIdentityError, WindowsManager
from workbench.models import Endpoint, Preferences, Catalogue, ChoiceError, message_body, upstream
from workbench.project import Project


SOL = PublishedModel("ccs-claude-openai--gpt-6.1-sol","gpt-6.1-sol（ClawsGO · ChatGPT）")
OTHER = PublishedModel("model-b", "Second")
PROFILE = Endpoint(str(Path(tempfile.gettempdir()) / "fixture.exe"), "a"*64, 15721)


class CatalogueContract(unittest.TestCase):
    def test_missing_model_service_is_reported_by_the_model_layer(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"not-installed.exe"
            with self.assertRaises(ManagerIdentityError):
                WindowsManager(path, "a"*64, 15721)

    def test_endpoint_port_bounds_and_source_identity(self):
        for port in (1, 65535):
            with self.subTest(port=port):
                self.assertEqual(port, Endpoint(PROFILE.image, PROFILE.digest, port).port)
        for port in (True, 0, 65536):
            with self.subTest(port=port), self.assertRaises(ValueError):
                Endpoint(PROFILE.image, PROFILE.digest, port)
        for image, digest in (("relative.exe", PROFILE.digest), (PROFILE.image, "bad")):
            with self.subTest(image=image), self.assertRaises(ValueError):
                Endpoint(image, digest, 1)

    def test_reconfiguring_same_source_keeps_default_and_changed_source_resets_it(self):
        with tempfile.TemporaryDirectory() as folder:
            prefs = Preferences(Path(folder) / "profile")
            cat = Catalogue(PROFILE, (1, 2), (OTHER, SOL))
            prefs.configure(PROFILE)
            prefs.set_default(OTHER, cat)
            prefs.configure(PROFILE)
            self.assertEqual(OTHER, prefs.default(cat))
            different = Endpoint(PROFILE.image, "b" * 64, PROFILE.port)
            prefs.configure(different)
            with self.assertRaises(ChoiceError):
                prefs.set_default(OTHER, cat)
            self.assertEqual(SOL, prefs.default(Catalogue(different, (1, 2), cat.items)))

    def test_changed_endpoint_cannot_dispatch_a_frozen_request(self):
        from workbench.models import Manager
        with tempfile.TemporaryDirectory() as folder:
            prefs=Preferences(Path(folder)/"profile")
            prefs.configure(PROFILE)
            manager=Manager(prefs)
            prefs.configure(Endpoint(PROFILE.image,"b"*64,PROFILE.port))
            with self.assertRaises(ChoiceError),manager.admit(PROFILE):
                self.fail("sent through withdrawn endpoint")
    def test_default_save_reload_and_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            prefs = Preferences(Path(temp) / "app")
            prefs.configure(PROFILE)
            with self.assertRaises(ChoiceError):
                prefs.set_default(OTHER, Catalogue(PROFILE, (1,2), (SOL,)))
            catalog = Catalogue(PROFILE, (1,2), (OTHER, SOL))
            self.assertEqual(SOL, prefs.default(catalog))
            prefs.set_default(OTHER, catalog)
            reopened = Preferences(Path(temp) / "app")
            self.assertEqual(OTHER, reopened.default(catalog))
            with self.assertRaises(ChoiceError):
                reopened.default(Catalogue(PROFILE,(1,2),(SOL,)))
            with self.assertRaises(ChoiceError):
                catalog.match(OTHER.id, "changed")

    def test_only_known_model_has_reasoning_options(self):
        for model in (SOL, OTHER):
            body = message_body(model, [{"role":"user","content":"fixture"}])
            self.assertEqual(model.id,body["model"])
            self.assertEqual(model == SOL,"thinking" in body)
            self.assertEqual(model == SOL,"output_config" in body)
        self.assertEqual("gpt-6.1-sol",upstream(SOL))
        self.assertEqual("model-b",upstream(OTHER))
