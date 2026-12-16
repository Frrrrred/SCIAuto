"""Compatibility import for desktop extensions using the original module name."""
import sys
from workbench import mcp_stream

sys.modules[__name__] = mcp_stream
