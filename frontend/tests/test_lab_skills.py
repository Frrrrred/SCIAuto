"""Project-bound laboratory catalogue, version and file behavior."""
from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library


class LaboratoryTests(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.one = self.lib.create("光谱")
        self.two = self.lib.create("统计")
        self.folder = self.install(self.one, "measure", "name: 星图\ndomain: computing\nstages: [data, verification]\nversion: 1.2")
        self.install(self.two, "measure", "name: 对照")
        self.install(self.one, "private", "user-invocable: false")

    def install(self, project, slug, fields):
        folder = Path(project["workdir"]) / ".agents/skills" / slug
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\n{fields}\n---\n# 校准\n\n校准说明。\n", encoding="utf8")
        return folder

    def item(self):
        rows = self.lib.lab_catalog(self.one["id"])["items"]
        self.assertEqual(["measure"], [row["slug"] for row in rows])
        return rows[0]

    def test_catalog_and_detail_read_current_source(self):
        item = self.item()
        self.assertTrue(item["installed"])
        self.assertEqual(("星图", "computing", ["data", "verification"]), (item["label"], item["domain"], item["stages"]))
        detail = self.lib.lab_detail(self.one["id"], "measure", item["stamp"])
        self.assertEqual(("1.2", "", "校准说明。"), (detail["version"], detail["license"], detail["overview"]))
        self.assertEqual(["SKILL.md"], [f["name"] for f in detail["files"]])

    def test_optional_skill_directory_still_requires_current_lease(self):
        import local_home_skills
        from workbench.project import Project

        project = self.lib.create("可选目录")
        root = Path(project["workdir"])
        with Project.open(root) as opened:
            lease = opened.enter()
            for parent_exists in (False, True):
                if parent_exists:
                    (root / ".agents").mkdir()
                self.assertEqual([], local_home_skills.catalog(opened, lease, self.lib.member_key))
            opened.leave(lease)
            with self.assertRaises(PermissionError):
                local_home_skills.catalog(opened, lease, self.lib.member_key)

    def test_skill_directory_case_change_is_reported(self):
        from local_members import ChangedPath

        directory = self.folder.parent
        directory.rename(directory.with_name("Skills"))
        with self.assertRaises(ChangedPath):
            self.lib.subagents(self.one["id"])

    def test_agent_reads_whole_markdown_and_counts_regular_files(self):
        folder = self.folder / "references"
        folder.mkdir()
        (folder / "lines.txt").write_bytes(b"421 nm")
        manifest = self.folder / "SKILL.md"
        body = "# 校准表\n\n第一段。\n\n第二段 **完整正文**。"
        manifest.write_text("---\nname: 星图\n---\n" + body, encoding="utf8")
        scope = self.one["id"], "measure", self.item()["stamp"]
        detail = self.lib.lab_detail(*scope)
        self.assertEqual(body,detail["body"])
        self.assertEqual(2,detail["fileCount"])
        self.assertEqual(manifest.stat().st_size+6,detail["sizeBytes"])
        from unittest.mock import patch
        with patch("local_lab_skills.FILE_LIMIT", 1):
            partial = self.lib.lab_detail(*scope)
        self.assertTrue(partial["truncated"])
        self.assertIsNone(partial["fileCount"])
        self.assertIsNone(partial["sizeBytes"])
        self.assertEqual(body,partial["body"])

    def test_markdown_preserves_body_separators_and_unclosed_frontmatter(self):
        from local_lab_skills import skill_markdown
        body = "# 方法\n\n---\n\n**参考**\n"
        markdown = "---\nname: 光谱\n---\n" + body
        self.assertEqual(body, skill_markdown(markdown.replace("\n", "\r\n")))
        self.assertEqual(body, skill_markdown(body))
        self.assertEqual("---\nname: 光谱", skill_markdown("---\nname: 光谱"))

    def test_files_are_bound_to_project_package_and_current_member(self):
        extra = self.folder / "notes"
        extra.mkdir()
        path = extra / "说明.txt"
        path.write_text("真实内容", encoding="utf8")
        stamp = self.item()["stamp"]
        scope = (self.one["id"], "measure", stamp)
        detail = self.lib.lab_detail(*scope)
        item = next(f for f in detail["files"] if f["name"] == "说明.txt")
        self.assertEqual("真实内容", self.lib.lab_file(*scope, item)["text"])
        with self.assertRaises(PermissionError):
            self.lib.lab_file(self.two["id"], "measure", stamp, item)
        outside = self.lib.members(self.one["id"], "")["folder"]
        with self.assertRaises(PermissionError):
            self.lib.lab_file(*scope, outside)
        path.write_text("已经更新", encoding="utf8")
        with self.assertRaises(PermissionError):
            self.lib.lab_file(*scope, item)

    def test_locked_file_blocks_incomplete_detail(self):
        import local_members
        child = self.folder / "notes.txt"
        child.touch()
        stamp = self.item()["stamp"]
        handle = local_members.root_open(str(child), 0xc0000000, 0, None, 3, 0, None)
        self.assertNotEqual(handle, local_members.wt.HANDLE(-1).value)
        try:
            with self.assertRaises(OSError):
                self.lib.lab_detail(self.one["id"], "measure", stamp)
        finally:
            local_members.close_handle(handle)

    def test_empty_project_overview_and_missing_optional_metadata(self):
        from local_lab_skills import fields_list, overview
        empty = self.lib.create("空目录")
        self.assertEqual([], self.lib.lab_catalog(empty["id"])["items"])
        for text, expected in (("", ""), ("# 标题", "# 标题"), ("第一段\n\n第二段", "第一段"), ("---\n未闭合", "---\n未闭合")):
            self.assertEqual(expected, overview(text))
        self.assertEqual(["design", "data"], fields_list("['design', 'data', ]"))
        self.assertEqual([], fields_list(""))
        row = self.lib.lab_catalog(self.two["id"])["items"][0]
        self.assertEqual(("", [], ""), (row["domain"], row["stages"], row["author"]))

    def test_detail_marks_exact_file_limit_and_rejects_old_generation(self):
        from unittest.mock import patch
        from workbench.project import Project
        key = self.one["id"]
        stamp = self.item()["stamp"]
        with patch("local_lab_skills.FILE_LIMIT", 1):
            self.assertFalse(self.lib.lab_detail(key, "measure", stamp)["truncated"])
            (self.folder / "extra.txt").write_text("more", encoding="utf8")
            detail = self.lib.lab_detail(key, "measure", stamp)
            self.assertTrue(detail["truncated"])
            self.assertEqual(1, len(detail["files"]))
        scope = (key, "measure", stamp)
        for invalid in (None, {"path":".agents/skills/measure-copy/entry"}):
            with self.subTest(invalid=invalid), self.assertRaises(PermissionError):
                self.lib.lab_file(*scope, invalid)
        import local_home_skills, local_lab_skills
        secret = self.lib.member_key
        with Project.open(Path(self.one["workdir"])) as project:
            owner = project.enter()
            reader = "S-1-5-21-513-514-515-1014"
            grant_fixture(project, owner, reader, "reader")
            lease = lease_fixture(project, reader)
            info, _ = local_home_skills.skill(project, lease, secret, "measure")
            expire_fixture(project, owner, reader)
            with self.assertRaises(PermissionError):
                local_lab_skills.detail(project, lease, secret, "measure", info["stamp"])
            grant_fixture(project, owner, reader, "reader")
            with self.assertRaises(PermissionError):
                local_lab_skills.detail(project, lease_fixture(project, reader), secret, "measure", info["stamp"])

    def test_changed_manifest_hidden_and_builtin_skills_are_refused(self):
        stamp = self.item()["stamp"]
        (self.folder / "SKILL.md").write_text("new", encoding="utf8")
        with self.assertRaises(PermissionError):
            self.lib.lab_detail(self.one["id"], "measure", stamp)
        for slug in ("private", "compact", "goal"):
            with self.subTest(slug=slug), self.assertRaises(PermissionError):
                self.lib.lab_detail(self.one["id"], slug, stamp)
