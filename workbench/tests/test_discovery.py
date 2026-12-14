from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import hashlib

from workbench import models
from sciauto.windows_manager import ManagerIdentityError


class InstalledManagerTests(TestCase):
    def setUp(self):
        self.image = Path(self.enterContext(TemporaryDirectory())) / "cc-switch.exe"
        self.image.write_bytes(b"release one")

    def discover(self, listeners):
        from workbench.discovery import installed_endpoint
        with patch("workbench.discovery.registered_images", return_value={self.image}), \
             patch("workbench.discovery.WindowsTCP") as tcp:
            tcp.return_value.loopback_images.return_value = listeners
            return installed_endpoint()

    def test_moves_port_and_tracks_new_installed_build(self):
        first = self.discover([(self.image, 30101)])
        self.assertEqual(first, models.Endpoint(str(self.image), hashlib.sha256(b"release one").hexdigest(), 30101))
        self.image.write_bytes(b"release two")
        second = self.discover([(self.image, 30102)])
        self.assertEqual(second.digest, hashlib.sha256(b"release two").hexdigest())
        self.assertEqual(second.port, 30102)

    def test_missing_or_ambiguous_service_is_not_chosen(self):
        for listeners in ([], [(self.image.with_name("other.exe"), 30101)],
                          [(self.image, 30101), (self.image, 30102)]):
            with self.subTest(listeners=listeners), self.assertRaises(ManagerIdentityError):
                self.discover(listeners)

    def test_registry_matches_product_publisher_and_existing_absolute_file(self):
        from workbench import discovery
        from unittest.mock import MagicMock
        entry = MagicMock()
        with patch.object(discovery.winreg,"OpenKey",return_value=entry), patch.object(discovery.winreg,"QueryValueEx") as query:
            for name,publisher,location,expected in (
                ("CC Switch","ccswitch",str(self.image.parent),self.image),
                ("Other","ccswitch",str(self.image.parent),None),
                ("CC Switch","unknown",str(self.image.parent),None),
                ("CC Switch","ccswitch","relative",None),
                ("CC Switch","ccswitch",str(self.image.parent/"absent"),None),
            ):
                values={"DisplayName":name,"Publisher":publisher,"InstallLocation":location}
                query.side_effect=lambda handle,field:(values[field],1)
                self.assertEqual(discovery.registered_image(object(),"registered"),expected)

    def test_registry_view_uses_read_access_and_the_number_of_subkeys(self):
        from unittest.mock import MagicMock, call
        from workbench import discovery
        registry=discovery.winreg
        root=MagicMock()
        view=registry.KEY_WOW64_64KEY
        with patch.object(registry,"OpenKey",return_value=root) as opened, \
             patch.object(registry,"QueryInfoKey",return_value=(2,0,0)), \
             patch.object(registry,"EnumKey",side_effect=["other","installed"]) as enumerated, \
             patch.object(discovery,"registered_image",side_effect=[None,self.image]) as found:
            self.assertEqual(list(discovery.view_images(view)),[None,self.image])
            opened.assert_called_once_with(registry.HKEY_LOCAL_MACHINE,discovery.UNINSTALL,0,registry.KEY_READ | view)
            self.assertEqual(enumerated.call_args_list,[call(root,0),call(root,1)])
            self.assertEqual(found.call_args_list,[call(root,"other"),call(root,"installed")])

    def test_selects_only_listening_ipv4_loopback_processes(self):
        from sciauto.windows_manager import WindowsTCP
        tcp=WindowsTCP()
        rows=[(2,"0.0.0.0",1200,"0.0.0.0",0,1),(5,"127.0.0.1",1201,"127.0.0.1",2,1),
              (2,"127.0.0.1",1202,"0.0.0.0",0,2)]
        with patch.object(tcp,"tcp_rows",return_value=rows),patch.object(tcp,"process_path",return_value=self.image) as lookup:
            self.assertEqual(list(tcp.loopback_images()),[(self.image,1202)])
            lookup.assert_called_once_with(2)

    def test_explicit_endpoint_stays_pinned(self):
        endpoint = models.Endpoint(str(self.image), "1"*64, 30105)
        with self.assertRaises(models.ChoiceError):
            models.Manager().catalogue(endpoint)
        self.enterContext(patch.object(models.route_policy,"is_registered_endpoint",side_effect=lambda value:value==endpoint))
        with patch("workbench.models.WindowsManager") as verifier, patch("workbench.models.fetch_catalog",return_value=()), \
             patch("workbench.models.process_key",return_value=(10,20)):
            self.assertEqual(models.Manager().catalogue(endpoint).endpoint, endpoint)
            verifier.assert_called_once_with(endpoint.image,endpoint.digest,30105)
