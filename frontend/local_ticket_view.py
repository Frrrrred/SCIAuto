"""Reuse the packaged settings dialog and ticket form with the local transport."""
import json
import re
from pathlib import Path
from local_shell import between


def template(source, name):
    block = between(source, "  " + name + " = (e = {}", "\n  },")
    symbol = re.search(r": ([\w$]+)\(e\);\s*$", block)[1]
    return re.search(r"\b" + re.escape(symbol) + r" = \(\) =>\s*`([^`]+)`", source)[1]


def form(view):
    source = (view / "ChatSettings-yhCdRTsc.js").read_text("utf8")
    original = between(source, "function Cj(", "function Tj(")
    original = original.replace("(T.add({ title: MA(), type: `success` }), n(e.id));","n(e.id);")
    original = original.replace("          onError: Fe,\n","")
    definitions = {key:template(source,name) for key,name in
                   (("enterprise","Hk"),("usage","$k"),("feedback","uA"))}
    adapter = (Path(__file__).parent/"ui/ticket-form.in.js").read_text("utf8")
    return adapter.replace("/* ORIGINAL_TEMPLATES */",json.dumps(definitions,ensure_ascii=False)).replace("/* ORIGINAL_FORM */",original)

