"""Run bundle transfers against a disposable engine double. Never contact Docker."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr, redirect_stdout

from release.desktop import environment_bundle as bundle, local_setup


def encoded(value):
    return json.dumps(value, sort_keys=True).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(entries):
    stream = io.BytesIO()
    with tarfile.open(mode="w", fileobj=stream) as tar:
        for name, data in entries:
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return stream.getvalue()


def image(digest, modern, *, env=(), platform="linux/amd64", extra=()):
    layer = archive([("file", digest.encode())])
    os_name, arch = platform.split("/")
    cfg = encoded({"os": os_name, "architecture": arch,
                   "config": {"Labels": {"io.sciauto.role-input": digest}, "Env": list(env)},
                   "rootfs": {"type": "layers", "diff_ids": ["sha256:" + sha(layer)]}})
    config = sha(cfg) + ".json"
    layer_path = sha(layer) + "/layer.tar"
    entries = []
    engine_id = "sha256:" + sha(cfg)
    if modern:
        def blob(data, media):
            entries.append(("blobs/sha256/" + sha(data), data))
            return {"digest": "sha256:" + sha(data), "size": len(data), "mediaType": media}
        config_desc, layer_desc = blob(cfg, "config"), blob(layer, "layer")
        config, layer_path = (entries[i][0] for i in (0, 1))
        body = blob(encoded({"schemaVersion": 2, "config": config_desc, "layers": [layer_desc]}), "manifest")
        root = blob(encoded({"schemaVersion": 2, "manifests": [body]}), "index")
        engine_id = root["digest"]
        root["annotations"] = {"io.containerd.image.name": "unrelated:latest"}
        entries += [("index.json", encoded({"schemaVersion": 2, "manifests": [root]})),
                    ("oci-layout", b'{"imageLayoutVersion":"1.0.0"}')]
    else:
        entries += [(config, cfg), (layer_path, layer)]
    entries += [("manifest.json", encoded([{"Config":config, "Layers":[layer_path], "RepoTags":None}])),
                ("repositories", encoded({"unrelated":{"latest":sha(layer)}}))]
    return engine_id, archive(entries + list(extra))


class FakeEngine:
    def __init__(self):
        self.images = {}
        self.archives = {}
        self.loaded = []
        self.stages = []

    def inspect(self, name):
        return self.images.get(name)

    def save(self, image_id, output):
        output.write(self.archives[image_id])

    def load(self, writer):
        stream = io.BytesIO()
        writer(stream)
        stream.seek(0)
        with tarfile.open(fileobj=stream) as tar:
            self.assert_clean(tar)
            manifest, = json.load(tar.extractfile("manifest.json"))
            name, = manifest["RepoTags"]
            cfg = tar.extractfile(manifest["Config"]).read()
            labels = json.loads(cfg)["config"]["Labels"]
            self.stages.append(name)
            self.images[name] = bundle.Image("sha256:" + sha(cfg), "linux/amd64", labels["io.sciauto.role-input"])
            self.loaded.append(self.images[name])

    @staticmethod
    def assert_clean(tar):
        assert "repositories" not in tar.getnames()
        for key in ("manifest.json","index.json"):
            if key in tar.getnames():
                assert b"unrelated" not in tar.extractfile(key).read()

    def tag(self, source, tag):
        assert tag not in self.images
        assert source.startswith("sha256:")
        self.images[tag] = next(item for item in self.images.values() if item.id == source)

    def untag(self, name):
        assert name in self.stages
        self.images.pop(name, None)


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.path = self.root / "new"
        self.source = FakeEngine()
        self.target = FakeEngine()
        self.tags = {role:local_setup.local_image_tag(role) for role in local_setup.CANONICAL_ROLES}
        wheel = "sciauto-1.0.0-py3-none-any.whl"
        (self.runtime / wheel).write_bytes(b"fixture")
        self.components = {"version":"1.0.0","applicationCommit":"c"*40,"platform":"linux/amd64",
                           "wheel":wheel,"wheelSHA256":sha(b"fixture"),"roles":{}}
        for role, tag in self.tags.items():
            digest = sha(role.encode())
            key, content = image(digest, role != "workbench")
            self.source.images[tag] = bundle.Image(key, "linux/amd64", digest)
            self.source.archives[key] = content
            self.components["roles"][role] = {"inputSHA256":digest,"localTag":tag}
        (self.runtime/"components.json").write_bytes(encoded(self.components))

    def export(self, roles=None):
        return bundle.export_bundle(self.runtime, self.path, self.source, roles)

    def restore(self, digest, roles=None):
        return bundle.import_bundle(self.runtime, self.path, self.target, digest, roles)

    def test_clean_host_mixed_formats_and_second_import_is_read_only(self):
        exported = self.export()
        digest = sha((self.path/"environment-lock.json").read_bytes())
        self.assertEqual(exported["sha256"], digest)
        self.assertEqual(set(self.path.iterdir()), {self.path/"environment-lock.json",
                                                   *(self.path/(role+".tar") for role in self.tags)})
        result = self.restore(digest)
        self.assertEqual(result, {"action":"import","sha256":digest,"roles":list(self.tags)})
        self.assertEqual(set(self.target.images), set(self.tags.values()))
        self.assertEqual(len(self.target.loaded), 4)
        self.assertEqual(result, self.restore(digest))
        self.assertEqual(len(self.target.loaded), 4)
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertEqual(sha((self.path/"environment-lock.json").read_bytes()), digest)

    def test_partial_selection_rejects_missing_roles_without_fallback(self):
        digest = self.export("paper,science")["sha256"]
        with self.assertRaises(ValueError):
            self.restore(digest, "typesetter")
        self.assertFalse(self.target.loaded)
        self.assertEqual(self.restore(digest, "paper")["roles"], ["workbench","paper"])
        self.assertEqual(set(self.target.images), {self.tags["workbench"], self.tags["paper"]})

    def test_tampered_lock_tar_and_runtime_fail_before_any_import(self):
        digest = self.export()["sha256"]
        with self.assertRaises(ValueError):
            self.restore("0"*64)
        file = self.runtime/"components.json"
        file.write_bytes(encoded(self.components | {"version":"2.0.0"}))
        with self.assertRaises(ValueError):
            self.restore(digest)
        file.write_bytes(encoded(self.components))
        path = self.path/"typesetter.tar"
        data = path.read_bytes()
        path.write_bytes(data[:-1]+b"!")
        with self.assertRaises(ValueError):
            self.restore(digest)
        self.assertFalse(self.target.loaded)

    def test_even_a_trusted_checksum_requires_the_same_build_and_supported_schema(self):
        self.export("workbench")
        path = self.path/"environment-lock.json"
        original = json.loads(path.read_bytes())
        for changes in ({"schemaVersion":2}, {"release":original["release"] | {"applicationCommit":"d"*40}}):
            payload = encoded(original | changes)
            path.write_bytes(payload)
            with self.assertRaises(ValueError):
                self.restore(sha(payload))
        self.assertFalse(self.target.loaded)

    def test_existing_image_with_same_label_but_different_identity_is_not_replaced(self):
        digest = self.export()["sha256"]
        tag = self.tags["science"]
        existing = bundle.Image("sha256:"+"a"*64,"linux/amd64",sha(b"science"))
        self.target.images[tag] = existing
        with self.assertRaises(ValueError):
            self.restore(digest)
        self.assertEqual(self.target.images, {tag:existing})
        self.assertFalse(self.target.loaded)

    def test_reject_untrusted_or_wrong_image_even_if_the_tag_matches(self):
        tag = self.tags["workbench"]
        for i, options in enumerate([{"env":["MODEL_API_KEY=secret-sentinel"]},
                                     {"platform":"linux/arm64"}, {"extra":[("manifest.json", b"[]")]}]):
            key, content = image(sha(b"workbench"),False,**options)
            self.source.images[tag] = bundle.Image(key,"linux/amd64",sha(b"workbench"))
            self.source.archives[key] = content
            self.path = self.root / ("broken"+str(i))
            with self.assertRaises(ValueError) as error:
                self.export("workbench")
            self.assertNotIn("secret-sentinel",str(error.exception))
            self.assertFalse((self.path/"environment-lock.json").exists())

    def test_failed_load_does_not_publish_any_role_and_cleanup_is_scoped(self):
        digest = self.export()["sha256"]
        load = self.target.load
        def wrong_image(writer):
            load(writer)
            if len(self.target.loaded) == 2:
                self.target.images[self.target.stages[-1]] = bundle.Image("sha256:"+"a"*64,"linux/amd64","b"*64)
        with patch.object(self.target,"load",wrong_image), self.assertRaises(ValueError):
            self.restore(digest)
        self.assertFalse(self.target.images)

    def test_transfer_rechecks_snapshot_after_validation_and_preserves_unrelated_tags(self):
        digest = self.export()["sha256"]
        path = self.path/"paper.tar"
        original = path.read_bytes()
        load = self.target.load
        def changed(writer):
            load(writer)
            path.write_bytes(original[:-1]+b"!")
        with patch.object(self.target,"load",changed), self.assertRaises(ValueError):
            self.restore(digest)
        self.assertEqual(len(self.target.loaded),1)
        self.assertFalse(self.target.images)

    def test_staging_name_cannot_be_rebound_to_publish_or_delete_a_foreign_image(self):
        digest = self.export("paper")["sha256"]
        load = self.target.load
        replacement = bundle.Image("sha256:"+"7"*64, "linux/amd64", "e"*64)
        def swap(writer):
            load(writer)
            if len(self.target.loaded)==2:
                self.target.images[self.target.stages[0]]=replacement
        with patch.object(self.target,"load",swap), self.assertRaises(ValueError):
            self.restore(digest)
        self.assertEqual(self.target.images,{self.target.stages[0]:replacement})

    def test_docker_does_not_expose_registry_errors_or_lose_local_endpoint(self):
        host = "npipe:////./pipe/dockerDesktopLinuxEngine" if os.name=="nt" else "unix:///var/run/docker.sock"
        outputs = [subprocess.CompletedProcess([],0,b"linux/x86_64",b""),
                   subprocess.CompletedProcess([],1,b"",b"Error: No such image"),
                   subprocess.CompletedProcess([],1,b"",b"secret-sentinel")]
        with patch("subprocess.run",side_effect=outputs) as run:
            engine = bundle.Docker("docker", host, "linux/amd64")
            self.assertIsNone(engine.inspect("fixture"))
            with self.assertRaises(ValueError) as error:
                engine.inspect("fixture")
            self.assertNotIn("secret-sentinel",str(error.exception))
            for call in run.call_args_list:
                self.assertEqual(call.args[0][:3],["docker","--host",host])
                self.assertNotIn("DOCKER_CONTEXT",call.kwargs["env"])

    def test_windows_command_contract_and_import_receipt(self):
        digest = self.export()["sha256"]
        host="npipe:////./pipe/dockerDesktopLinuxEngine"
        output=io.StringIO()
        with patch.object(bundle,"Docker",return_value=self.target) as created,redirect_stdout(output):
            bundle.main(["import",str(self.path),"--runtime",str(self.runtime),"--sha256",digest,
                         "--roles","workbench,paper","--docker-bin","docker.exe","--docker-host",host])
        created.assert_called_once_with("docker.exe",host,"linux/amd64")
        self.assertEqual(json.loads(output.getvalue()),{"action":"import","sha256":digest,"roles":["workbench","paper"]})

    def test_verify_cli_is_offline_and_does_not_require_a_python_installation_layout(self):
        digest = self.export()["sha256"]
        script = Path(bundle.__file__).resolve()
        result = subprocess.run([sys.executable,"-I","-S","-B",str(script),"verify",str(self.path),
                                 "--runtime",str(self.runtime),"--sha256",digest],cwd=self.root,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)["roles"],list(self.tags))

    def test_refuse_remote_contexts_and_require_trust_before_docker(self):
        with patch("subprocess.run",side_effect=AssertionError("Docker should not be called")):
            for host in ("tcp://localhost:2375","ssh://worker","unix://remote/socket","npipe:////remote/pipe/x"):
                with self.assertRaises(ValueError):
                    bundle.Docker("docker", host, "linux/amd64")
            with self.assertRaises((ValueError,SystemExit)),redirect_stderr(io.StringIO()):
                bundle.main(["export",str(self.path),"--runtime",str(self.runtime)])
