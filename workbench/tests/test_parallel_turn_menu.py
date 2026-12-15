"""Test the actual chat tool menu and the empty-prompt refresh after a pack activation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import research_turn, toolpack_router as router, turns

PARALLEL = "sciauto_delegate_parallel"
REQUEST = "让多智能体并行检查实验方法和绘图结果。"


def names(menu):
    return [tool["name"] for tool in menu]


class ParallelTurnMenu(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for store in (router._SESSION_PACK_TTL, router._SESSION_STICKY_PACKS,
                      router._SESSION_PACK_BASE_TTL, router._SESSION_LAST_TOUCH_TS):
            self.enterContext(patch.dict(store, clear=True))
        self.opts = dict(effort="default", mode="research", chatId="test-chat",
                         projectId="test-project", workspacePath=str(self.root))

    def menu(self, prompt, **options):
        body = {"messages": [{"role": "user", "content":prompt}]}
        return turns.configure(body, self.opts | options).get("tools", [])

    def test_parallel_request_grows_default_menu_once_and_survives_refresh(self):
        base = names(self.menu("解释这个概念。"))
        self.assertNotIn(PARALLEL, base)
        active = self.menu(REQUEST)
        self.assertEqual(names(active).count(PARALLEL), 1)
        self.assertEqual([t for t in names(active) if t != PARALLEL], base)
        self.assertEqual(self.menu("继续。"), active)
        refresh = self.opts | dict(toolpacks=["fast_tools"])
        after = names(research_turn.offered([], options=refresh, prompt=""))
        self.assertIn("sciauto_batch_search", after)
        self.assertEqual(after.count(PARALLEL), 1)

    def test_plan_offers_read_only_parallel_without_granting_write_access(self):
        plan = names(self.menu("Use parallel subagents", mode="plan"))
        self.assertIn(PARALLEL, plan)
        self.assertNotIn("sciauto_write_file", plan)
        self.assertNotIn(PARALLEL, names(self.menu(REQUEST, mode="solo")))
        self.assertNotIn(PARALLEL, names(self.menu(REQUEST, mode="quick")))
        with patch("workbench.process_monitor.project_safe_mode", return_value=True):
            self.assertNotIn(PARALLEL, names(self.menu(REQUEST)))

    def test_scope_is_limited_to_requesting_chat_and_project(self):
        self.assertIn(PARALLEL, names(self.menu(REQUEST)))
        self.assertNotIn(PARALLEL, names(self.menu("继续", chatId="another")))
        self.assertNotIn(PARALLEL, names(self.menu("继续", workspacePath=str(self.root/"other"))))
        self.assertNotIn(PARALLEL, names(self.menu("继续", workspacePath="")))
        self.assertIn(PARALLEL, names(self.menu("请并行分析", workspacePath="")))
        self.assertNotIn(PARALLEL, names(self.menu("继续", workspacePath="", projectId="separate")))

    def test_explicit_non_cached_turn_is_not_sticky(self):
        self.assertIn(PARALLEL, names(self.menu(REQUEST, cacheStable=False)))
        self.assertNotIn(PARALLEL, names(self.menu("说明方法", cacheStable=False)))
        self.assertNotIn(PARALLEL, names(self.menu("继续")))

    def test_idle_dialog_returns_to_lean_menu(self):
        self.assertIn(PARALLEL, names(self.menu(REQUEST)))
        for _ in range(router.DEFAULT_STICKY_TTL_TURNS):
            router.advance_session_pack_window(self.opts["chatId"], project_id=self.opts["projectId"],
                                               workspace_path=self.root)
        self.assertNotIn(PARALLEL, names(self.menu("继续")))
