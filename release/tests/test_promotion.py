"""Acceptance cases for promoting an already verified candidate."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from release import promotion

class LocalTargets:
    """Two independent stores for registry descriptors and GitHub assets."""
    identity = "local/test@v1.0.0"

    def __init__(self):
        self.images, self.assets, self.writes = {}, {}, []
        self.release = None
        self.interrupt = None

    def image(self, target):
        return self.images.get(target)

    def put_image(self, target, archive):
        self.writes.append(target)
        if target in self.images:
            raise AssertionError("overwriting an image")
        self.images[target] = archive.read_text()
        if self.interrupt == target:
            raise ConnectionError("lost reply after the registry committed")

    def inspect_release(self):
        return self.release, dict(self.assets)

    def remove_starter(self,name):
        assert self.release=="draft" and self.assets[name] is None
        del self.assets[name]

    def create(self):
        self.writes.append("create")
        self.release = "draft"

    def upload(self, path):
        self.writes.append(path.name)
        if path.name in self.assets:
            raise AssertionError("overwriting an asset")
        self.assets[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()

    def publish(self):
        self.writes.append("publish")
        self.release = "published"

class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote=LocalTargets()
        self.commit="2"*40
        self.release={"sourceCommit":self.commit,"version":"1.0.0","images":{}}
        for role,suffix in promotion.ROLES.items():
            repo="local/source/sciauto-"+suffix
            dg="sha256:"+hashlib.sha256(role.encode()).hexdigest()
            file=role+".oci.tar"
            (self.root/file).write_text(dg)
            self.release["images"][role]=dict(repository=repo,archive=file,ref=repo+"@"+dg)
        (self.root/"release.json").write_text(json.dumps(self.release))
        self.assets={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.iterdir()}
        self.mapping=promotion.targets(self.release,"localhost:5000/one")

    def promote(self, remote=None):
        promotion.transfer(self.root,self.mapping,self.assets,remote or self.remote,self.root.parent/(self.root.name+".progress"),self.commit)

    def test_conflict_anywhere_means_zero_writes(self):
        self.remote.images[self.mapping[-1]["target"]]="sha256:"+"f"*64
        with self.assertRaises(ValueError):self.promote()
        self.assertFalse(self.remote.writes)
        self.remote.images.clear()
        self.remote.release="draft"
        self.remote.assets["unlisted.bin"]="1"*64
        with self.assertRaises(ValueError):self.promote()
        self.assertFalse(self.remote.writes)

    def test_resume_after_uncertain_side_effect_and_repeat(self):
        self.addCleanup((self.root.parent/(self.root.name+".progress")).unlink,missing_ok=True)
        self.remote.interrupt=self.mapping[2]["target"]
        with self.assertRaises(ConnectionError):self.promote()
        self.remote.interrupt=None
        self.promote()
        self.assertEqual(len(self.remote.images),8)
        self.assertEqual(self.remote.assets,self.assets)
        self.assertEqual(self.remote.release,"published")
        writes=self.remote.writes.copy()
        self.promote()
        self.assertEqual(self.remote.writes,writes)
        self.assertEqual(len(set(writes)),len(writes))

    def test_only_empty_draft_starter_can_be_recovered(self):
        self.addCleanup((self.root.parent/(self.root.name+".progress")).unlink,missing_ok=True)
        self.remote.release="published"
        self.remote.assets=dict(self.assets,**{"release.json":None})
        with self.assertRaisesRegex(ValueError,"incomplete"):
            self.promote()
        self.assertFalse(self.remote.writes)
        self.remote.release="draft"
        self.promote()
        self.assertEqual(self.remote.assets,self.assets)
        self.assertEqual(self.remote.writes.count("release.json"),1)

    def test_existing_attachment_mismatch_blocks_all_images(self):
        self.remote.release="draft"
        self.remote.assets["release.json"]="0"*64
        with self.assertRaisesRegex(ValueError,"Conflicting"):
            self.promote()
        self.assertEqual(self.remote.writes,[])

    def test_unlisted_file_and_unaccepted_manifest_rejected_before_copy(self):
        name=self.root/"release.json"
        record=dict(self.release,sha256={p:sha for p,sha in self.assets.items() if p!="release.json"})
        name.write_text(json.dumps(record))
        sha=hashlib.sha256(name.read_bytes()).hexdigest()
        (self.root/"unexpected").write_text("unlisted")
        with self.assertRaisesRegex(ValueError,"allowlist"),promotion.frozen(self.root,self.commit,sha):
            self.fail()
        with self.assertRaisesRegex(ValueError,"accepted SHA"),promotion.frozen(self.root,self.commit,"0"*64):
            self.fail()

    def test_two_prefixes_keep_the_same_descriptors(self):
        other=promotion.targets(self.release,"registry.example/owner/fork")
        self.assertEqual([r["digest"] for r in self.mapping],[r["digest"] for r in other])
        self.assertFalse({r["target"] for r in self.mapping}&{r["target"] for r in other})
