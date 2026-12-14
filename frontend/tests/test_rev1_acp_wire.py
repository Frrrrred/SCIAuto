"""Tool input JSON-schema union validation and loopback SSE decoding (`test_rev1_acp_wire.py`)."""
import unittest

from sciauto import messages
from workbench import models


class ACPWire(unittest.TestCase):
    def test_sse_tool_use_and_thinking_round_trip(self):
        frames = models.build_agy_sse_frames(
            "claude-opus-5-5",
            "甲乙",
            tool_calls=[{"name": "read_metric", "input": {"k": 1}}],
            input_tokens=9,
            output_tokens=3,
            thinking="step-1",
            stream_mode="live",
        )
        chunks = []
        usage = {}
        reason, blocks = messages.parse_chunks(frames, "ccs-claude--claude-opus-5-5[1m]", lambda _i, t: chunks.append(t), usage)
        self.assertEqual("".join(chunks), "甲乙")
        self.assertEqual((reason, blocks[-1]["name"], blocks[-1]["input"]), ("tool_use", "read_metric", {"k": 1}))
        self.assertEqual(usage, {"input_tokens": 9, "output_tokens": 3})

    def test_tool_union_and_malformed_schema_validation(self):
        schema = {"anyOf": [{"type": "integer"}, {"type": "null"}]}
        for value in (0, None):
            models.checked_tool_input("x", value, schema)
        with self.assertRaises(ValueError):
            models.checked_tool_input("x", [], schema)
        obj_schema = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        }
        models.checked_tool_input("tool", {"name": "read"}, obj_schema)
        for invalid in ({}, {"name": 123}, {"name": "read", "extra": True}):
            with self.assertRaises(ValueError):
                models.checked_tool_input("tool", invalid, obj_schema)
