import unittest

from workbench.goal_plan import schedule


class GoalDependencies(unittest.TestCase):
    def test_consumer_requires_actual_completed_producer(self):
        graph = {"read":{"title":"read","after":[]}, "plot":{"title":"plot","after":["read"]}}
        action = [{"id":"plot","tool":"chart"}]
        with self.assertRaisesRegex(ValueError,"依赖"):
            schedule(graph,[],action)
        self.assertEqual(action,schedule(graph,["read"],action))

    def test_rejects_completed_task_and_unregistered_tool_independently(self):
        graph = {"read":{"title":"read","after":[]}}
        read = {"id":"read","tool":"inspect"}
        with self.assertRaises(ValueError):
            schedule(graph, ["read"], [read])
        with self.assertRaises(ValueError):
            schedule(graph, [], [dict(read, tool="unknown")])
