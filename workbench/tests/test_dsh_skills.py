"""No real DSH home, secrets or host executables are consulted."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from sciauto.contracts import DomainError
from workbench import dsh_skills as skills


class DshSkills(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home, self.project = self.base / "home", self.base / "project"
        self.root = self.home / ".dsh"
        self.user = self.root / "skills"
        self.original_dirs = skills._configured_dirs
        self.custom = self.enterContext(patch.object(skills, "_configured_dirs", return_value=()))

    def write(self, path, name="paper-review", flags="", body="核验合成试验"):
        path.parent.mkdir(parents=True, exist_ok=True)
        text = f"---\nname: {name}\ndescription: 核验\nversion: 2\nlicense: Apache-2.0\n{flags}---\n{body}"
        path.write_bytes(text.encode())
        return text

    def scan(self):
        return skills.scan(self.home, self.project)

    def test_priority_and_layouts(self):
        self.write(self.user / "plain.md", "plain")
        self.write(self.user / "paper-review/SKILL.md")
        self.write(self.home / ".agents/skills/shared.md", "shared")
        self.write(self.home / ".agents/skills/not-ours/SKILL.md", "not-ours")
        self.write(self.project / ".dsh/skills/paper-review.md")
        self.write(self.project / ".agents/skills/test.md", "test")
        self.write(self.user / "nested/child/SKILL.md", "skip")
        self.write(self.user / ".system/skip/SKILL.md", "skip")
        self.write(self.user / ".hidden.md", "hidden")
        rows = self.scan()
        self.assertEqual([(s["slug"],s["dshScope"]) for s in rows],
                         [("paper-review","project-dsh"),("test","project-agents"),
                          ("paper-review","user-dsh"),("plain","user-dsh"),("shared","user-agents")])
        self.assertTrue(all(r["sourceEcosystem"] == "dsh" and r["cost"]["bodyTokens"] > 0 for r in rows))
        self.assertEqual(rows[0]["description"], "核验")

    def test_flat_skill_does_not_scoop_up_neighbors(self):
        raw = self.write(self.user / "paper-review.md")
        self.write(self.user / "sibling.md", "sibling")
        row = self.scan()[0]
        package = skills.pack(row)
        self.assertEqual(package, skills.pack(row))
        with ZipFile(BytesIO(package)) as archive:
            self.assertEqual(archive.namelist(), ["paper-review/SKILL.md"])
            self.assertEqual(archive.read(archive.namelist()[0]), raw.encode())

    def test_flat_manifest_named_skill_is_not_a_bundle(self):
        self.write(self.user / "SKILL.md")
        self.write(self.user / "references/other.md")
        with ZipFile(BytesIO(skills.pack(self.scan()[0]))) as archive:
            self.assertEqual(archive.namelist(), ["paper-review/SKILL.md"])

    def test_project_only_scan_does_not_consult_host_state(self):
        self.write(self.user / "other.md","other")
        self.write(self.project / ".dsh/skills/test.md","test")
        self.write(self.project / ".agents/skills/installed/SKILL.md","installed")
        with patch.object(Path, "home", side_effect=AssertionError("host read")):
            self.assertEqual([s["slug"] for s in skills.scan(self.home, self.project, project_only=True)], ["test"])
            self.assertEqual(skills.scan(self.home, project_only=True), [])

    def test_resource_budget_and_sensitive_names(self):
        folder = self.user / "paper-review"
        self.write(folder / "SKILL.md")
        self.write(folder / "references/credentials.md", "private")
        row = self.scan()[0]
        with ZipFile(BytesIO(skills.pack(row))) as archive:
            self.assertEqual(archive.namelist(), ["paper-review/SKILL.md"])
        for i in range(9):
            (folder / "references" / f"file{i}.md").write_bytes(b"x" * 65536)
        with self.assertRaises(DomainError):
            skills.pack(row)

    def test_bundle_preserves_bounded_resources_only(self):
        folder = self.user / "paper-review"
        self.write(folder / "SKILL.md")
        for name in ("scripts/check.py", "references/setup.md", "credentials.json", "assets/private.key",
                     "scripts/key.py", "scripts/.local.py", "scripts/nested/run.py", "unknown/other.py"):
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("api_key='never-share'" if name == "scripts/key.py" else "test")
        with ZipFile(BytesIO(skills.pack(self.scan()[0]))) as archive:
            self.assertEqual(set(archive.namelist()), {"paper-review/SKILL.md", "paper-review/references/setup.md",
                                                       "paper-review/scripts/check.py","paper-review/scripts/nested/run.py"})

    def test_custom_and_bundled_roots_never_escape_explicit_scope(self):
        custom = self.root / "custom"
        outside = self.base / "forbidden"
        bundled = self.home / "packaged"
        for path, name in [(outside,"forbidden"),(custom,"custom"),(bundled,"bundled")]:
            self.write(path / f"{name}.md", name)
        self.custom.return_value = [str(custom), str(outside), str(self.root/".."/"forbidden"),"relative"]
        with patch.dict(os.environ, DSH_BUNDLED_SKILL_DIR=str(bundled), DSH_HOME=str(self.root)):
            self.assertEqual([s["slug"] for s in self.scan()], ["custom"])
            with patch.object(Path, "home", return_value=self.home):
                self.assertEqual([s["slug"] for s in self.scan()], ["custom","bundled"])

    def test_literal_profile_and_utf8_multiline_description(self):
        directory = self.root / "local skills"
        path = directory / "methods.md"
        text = self.write(path, "methods").replace("description: 核验", "description: >-\n  科研方法\n  核验")
        path.write_text(text,encoding="utf-8-sig")
        profile = "- id: skill-filesystem\n  config:\n    customSkillDirs: ['%s']\n"
        (self.root/"cordis.yml").write_text(profile % directory.as_posix(),encoding="utf8")
        with patch.object(skills,"_configured_dirs",self.original_dirs):
            row, = self.scan()
            self.assertEqual((row["description"], row["dshScope"]),("科研方法 核验","custom"))

    def test_missing_or_dead_directories_and_input_limits(self):
        self.assertEqual(self.scan(), [])
        self.write(self.user / "a.md", "a")
        self.write(self.user / "b.md", "b")
        with patch.object(skills, "_MAX_SKILLS", 1):
            self.assertEqual([s["slug"] for s in self.scan()], ["a"])
        with patch.object(os, "scandir", side_effect=PermissionError):
            self.assertEqual(self.scan(), [])
        with patch.object(os.path, "samestat", return_value=False):
            self.assertEqual(self.scan(), [])
        self.custom.return_value = [str(self.user)]
        self.assertEqual(len(self.scan()), 2)

    def test_host_environment_only_applies_to_the_real_home(self):
        other = self.base / "other"
        self.write(other / "skills/article.md", "article")
        with patch.dict(os.environ, DSH_HOME=str(other), DSH_BUNDLED_SKILL_DIR=""):
            self.assertEqual(skills.home_root(self.home), self.root)
            self.assertFalse(self.scan())
            with patch.object(Path, "home", return_value=self.home):
                self.assertEqual(skills.home_root(self.home), other)
                self.assertEqual(self.scan()[0]["slug"], "article")
                for unsafe in ("./elsewhere", str(other/".."/"elsewhere"), str(other.anchor)):
                    with patch.dict(os.environ, DSH_HOME=unsafe):
                        self.assertIsNone(skills.home_root(self.home))

    def test_changed_skill_requires_new_preview(self):
        manifest = self.user / "paper-review.md"
        self.write(manifest)
        row = self.scan()[0]
        self.write(manifest, body="different revision")
        with self.assertRaises(DomainError):
            skills.pack(row)

    def test_unchanged_literal_document_is_lossless(self):
        path = self.user / "paper-review.md"
        original = (self.write(path)+"\n").replace("\n","\r\n").encode()
        path.write_bytes(original)
        with ZipFile(BytesIO(skills.pack(self.scan()[0]))) as archive:
            self.assertEqual(archive.read("paper-review/SKILL.md"), original)

    def test_comments_invalid_document_and_private_paths(self):
        path = self.user / "paper-review.md"
        raw = self.write(path,flags="# example\n")
        path.write_text(raw.replace("核验", "C:\\private\\config"),encoding="utf8")
        (self.user/"broken.md").write_bytes(b"---\nname: broken\n")
        row, = self.scan()
        self.assertEqual(row["description"], "")
        self.assertEqual(skills.scan(Path("."), Path("."), project_only=True), [])

    def test_unsafe_unsupported_and_invalid_entries_omitted(self):
        for i, flags in enumerate(("user-invocable: false", "disable-model-invocation: true", "scope: team",
                                   "token: never-share", "disable-model-invocation: true # blocked", "name: duplicate")):
            self.write(self.user / f"a{i}.md", f"a{i}", flags+"\n")
        self.write(self.user / "oversize.md","oversize",body="X"*65537)
        self.write(self.user / "bad.md","../bad")
        self.write(self.user / "nul.md","nul",body="\x00")
        (self.user / "notes.md").write_text("private unrelated notes")
        (self.user / "invalid.md").write_bytes(b"\xff")
        (self.user / "copy.md").hardlink_to(self.user / "bad.md")
        self.assertFalse(self.scan())

    def test_reparse_entries_and_hardlinks_rejected(self):
        single = self.user / "paper-review.md"
        self.write(single)
        with patch.object(skills, "is_reparse_point", side_effect=lambda p: p == self.root):
            self.assertFalse(self.scan())
        (self.user / "alias.md").hardlink_to(single)
        with patch.object(Path, "open", side_effect=AssertionError("hardlink opened")):
            self.assertFalse(self.scan())
