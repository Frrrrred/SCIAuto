"""Run one real new task in the installed workbench. Never use the checkout."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from workbench import agent_tools


def test_selection(expected, selected):
    code = "import json, sys\nvalue = 7\n"
    if selected:
        code += "import numpy as np\nvalue = int(np.dot([2,3],[4,5]))\n"
    code += "print(json.dumps([sys.executable, value]))"
    with TemporaryDirectory() as folder:
        ctx = agent_tools.ToolContext(project_path=Path(folder).resolve(), chat_id="test", job_id="task")
        result = agent_tools._tool_run_python(ctx, dict(code=code, use_docker=False, timeout_sec=60))
        if not result["ok"] or result["transport"] != "host":
            raise ValueError("Workbench did not complete a local task")
        observed, value = json.loads(result["stdout"])
        if Path(observed) != expected or value != (23 if selected else 7):
            raise ValueError("Workbench used the wrong interpreter or calculation")


if __name__ == "__main__":
    if not Path(agent_tools.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise ValueError("Expected installed workbench")
    test_selection(Path(sys.argv[1]), sys.argv[2] == "selected")
