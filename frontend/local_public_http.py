"""Compatibility facade aliasing canonical `sciauto.public_http`."""
import sys

from sciauto import public_http as _public_http

sys.modules[__name__] = _public_http
