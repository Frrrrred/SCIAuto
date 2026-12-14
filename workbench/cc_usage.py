"""Compatibility alias shim — wire usage observer & ledger consolidated into `workbench.telemetry`."""
from .telemetry import ForwardedReply, observe_cc_reply as observe, relay_cc_reply as relay

__all__ = ["ForwardedReply", "observe", "relay"]
