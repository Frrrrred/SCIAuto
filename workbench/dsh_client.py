"""One isolated, text-only DeepSeek Harness SDK turn, using the installed CLI."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

from .codex_stdio import Client, Unavailable
from .identity import attach_win_job_kill_on_close, terminate_process_tree


# Pinned to the upstream sdk-minimal Cordis profile. New plugins require review.
_DISABLED = (
    "session-log-deepseek plugin-package-inventory-deepseek llm-retry "
    "tool-fs working-directory-context mcp-resources terminal-bash terminal-pwsh "
    "persistent-bash persistent-pwsh image-offload compaction-basic"
).split()
_PLUGINS = {name: "dsh-" + name for name in (
    "sdk-app-startup sdk-jsonrpc-server deepseek-llm-api-extensions deepseek-auth "
    "llm-deepseek sandbox filesystem attachment-local working-directory session-projection "
    "token-meter sandbox-policy subprocess pty timer llm session session-title system-prompt "
    "tools tool-registry-native agent jobs agent-loop sessions session-data-persisted "
    "session-checkpoint-policy"
).split() + _DISABLED}
_PLUGINS.update({
    "sdk-app-startup": "dsh-sdk-app", "llm-deepseek": "dsh-llm-deepseek-api-key",
    "sandbox": "dsh-sandbox-local", "filesystem": "dsh-fs-local",
    "image-offload": "dsh-compaction-image-offload", "subprocess": "dsh-subprocess-local",
    "pty": "dsh-terminal", "terminal-pwsh": "dsh-terminal-bash", "timer": "cordis-plugin-timer",
    "session": "dsh-session-store", "jobs": "dsh-jobs-local",
    "persistent-bash": "dsh-tool-bash-persistent", "persistent-pwsh": "dsh-tool-pwsh-persistent",
    "sessions": "dsh-session-persistence-jsonl",
})
_OVERLAY = "".join(f"- id: {name}\n  disabled: true\n" for name in _DISABLED) + (
    "- id: sandbox-policy\n  config:\n    mode: read-only\n"
    "- id: system-prompt\n  config:\n    personaPrefix: SCIAuto research assistant\n"
    "- id: llm-deepseek\n  config:\n    defaultContextWindow: 1000000\n"
)
_CONFIG_ERROR = "无法确认 DeepSeek Harness 安全配置，已停止，未提供密钥。"
_TURN_ERROR = "DeepSeek Harness 未完成纯文本请求，请检查模型、密钥和 SDK 版本。"


def _find(name):
    # Do not search the working directory, run command wrappers or rely on PATHEXT.
    for folder in os.get_exec_path():
        path = Path(folder) / name
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            if path.resolve().parent != Path.cwd().resolve():
                return str(path.resolve())
    return None


def executable():
    if os.name != "nt":
        return _find("dsh")
    return _find("dsh.exe") or (_find("node_modules/@deepseek-ai/dsh/lib/bin.js") if _find("node.exe") else None)


def _command():
    path = executable()
    if path and path.endswith(".js"):
        node = _find("node.exe")
        if node:
            return [node, path]
    elif path:
        return [path]
    raise ValueError("请先安装官方 DeepSeek Harness，并确保可通过 PATH 找到 dsh。")


def _environment(home, command):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(dict.fromkeys(("HOME", "USERPROFILE", "DSH_HOME", "APPDATA", "LOCALAPPDATA",
                              "XDG_CONFIG_HOME", "TMP", "TEMP", "TMPDIR"), str(home)))
    env.update(PATH=str(Path(command[0]).parent), DEEPSEEK_BASE_URL="https://api.deepseek.com")
    return env


_CONFIG = {
    "sdk-app-startup": {"profile: sdk-minimal"},
    "sdk-jsonrpc-server": {"maxTokensAsSuccess: false"},
    "llm-deepseek": {"apiKeyEnv: DEEPSEEK_API_KEY", "streamIdleTimeoutMs: 172800000",
                     "defaultContextWindow: 1000000"},
    "sandbox-policy": {"mode: read-only", "workspaceRoot: !!js process.cwd()"},
    "session-title": {"fallbackMaxWords: 5", "fallbackMaxBytes: 40", "maxTitleBytes: 80"},
    "system-prompt": {"includeHarnessIdentity: false", "includeRuntimeContext: false",
                      "personaPrefix: SCIAuto research assistant"},
    "sessions": {"root: !!js dshHomePath('sessions')", "compression: none"},
}


def _plugin_ok(name, lines):
    package = "@deepseek-ai/" + _PLUGINS[name]
    names = {f"  name: '{package}'", f'  name: "{package}"'}
    if len(names.intersection(lines)) != 1:
        return False
    if name in _DISABLED:
        fields = [line for line in lines if not line.startswith("    ")]
        return _disabled_ok(set(fields) - names, fields) and not any("!!js" in line for line in lines)
    expected = {"    " + value for value in _CONFIG.get(name, ())}
    if expected:
        expected.add("  config:")
    if name == "sdk-jsonrpc-server":
        inline = "  inject: [sdkAppStartup, loader]"
        expected.update((inline,) if inline in lines else ("  inject:", "    - sdkAppStartup", "    - loader"))
    return len(lines) == len(expected) + 1 and set(lines) - names == expected


def _disabled_ok(fields, lines):
    return len(lines) == len(fields) + 1 and fields in ({"  disabled: true"}, {"  disabled: true", "  config:"})


def _profile_ok(dump):
    # Accept only the flat SDK plugin list. No YAML tags are evaluated here.
    rows = {}
    row = None
    for line in dump.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("- id: "):
            name = line[6:]
            if name not in _PLUGINS or name in rows:
                return False
            row = rows[name] = []
        elif row is None:
            return False
        else:
            row.append(line)
    return rows.keys() == _PLUGINS.keys() and all(_plugin_ok(k, v) for k, v in rows.items())


def _rpc(client, number, method, params, deadline):
    client.send(dict(jsonrpc="2.0", id=number, method=method, params=params))
    while True:
        msg = client.next_message(deadline)
        if "id" in msg:
            if ("method" in msg or "error" in msg or msg["id"] != number
                    or not isinstance(msg.get("result"), dict)):
                raise Unavailable()
            return msg["result"]
        if number == 2:
            if len(client.pending) >= 64:
                raise Unavailable()
            client.pending.append(msg)


def _events(client, deadline, sid):
    while True:
        msg = client.notification(deadline)
        if "id" in msg or "error" in msg or msg.get("jsonrpc") != "2.0":
            raise Unavailable()
        params = msg.get("params", {})
        if params.get("sessionId") != sid:
            continue
        if msg.get("method") == "session.status" and params.get("status") == "idle":
            yield "idle", {}
        if msg.get("method") == "session.event":
            event = params["event"]
            yield event["type"], event.get("data", {})


def _final_text(data):
    blocks = data.get("message", data)["content"]
    if any(block["type"].startswith("tool") for block in blocks):
        raise Unavailable()
    return "".join(block["text"] for block in blocks if block["type"] == "text")


def _accepted_events(events, mid):
    accepted = False
    for kind, data in events:
        if kind.startswith(("tool/", "approval/")):
            raise Unavailable()
        if kind == "agent/inbox/spliced":
            accepted = any(item.get("id") == mid for item in data["inserted"])
        elif accepted:
            yield kind, data


def _answer(events, mid):
    completed = False
    answer = ""
    for kind, data in _accepted_events(events, mid):
        if kind == "assistant/message":
            if completed:
                raise Unavailable()
            answer = _final_text(data)
        elif kind == "turn/end":
            completed = data["reason"]["kind"] == "completed"
            if not completed:
                raise Unavailable()
        elif kind == "idle":
            if completed and answer.strip():
                return answer
            break
    raise Unavailable()


def _turn(client, slug, text, deadline):
    _rpc(client, 1, "initialize", dict(cwd=str(client.cwd), provider="deepseek-official", model=slug,
                                       approvalRequests=True), deadline)
    sid = str(uuid.uuid4())
    prompt = dict(sessionId=sid, contentBlocks=[dict(type="text", text=text)])
    mid = _rpc(client, 2, "session/prompt", prompt, deadline).get("messageId")
    if not isinstance(mid, str) or not mid:
        raise Unavailable()
    return _answer(_events(client, deadline, sid), mid)


def _run(root, command, slug, api_key, text, cancelled):
    home, cwd = root / "home", root / "empty"
    home.mkdir()
    cwd.mkdir()
    env = _environment(home, command)
    overlay = root / "text-only.yml"
    overlay.write_text(_OVERLAY, encoding="utf-8")
    command = [*command, "--profile", "sdk-minimal", "--patch", str(overlay)]
    opts = dict(cwd=cwd, start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    check = subprocess.run([*command, "--dump-config"], stdin=subprocess.DEVNULL,
                           capture_output=True, env=env, timeout=15, **opts)
    if (check.returncode or check.stderr.strip() or any(cwd.iterdir())
            or not _profile_ok(check.stdout.decode("utf-8"))):
        raise ValueError(_CONFIG_ERROR)
    if cancelled():
        raise ConnectionAbortedError()
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=dict(env, DEEPSEEK_API_KEY=api_key), **opts) as proc:
        job = attach_win_job_kill_on_close(proc)
        client = Client(proc, cwd, cancelled)
        try:
            return _turn(client, slug, text, time.monotonic() + 100)
        finally:
            client.stop.set()
            terminate_process_tree(proc, job_ctx=job)
            client.reader.join(timeout=1)


def stream(slug, api_key, text, reply, cancelled):
    if cancelled():
        raise ConnectionAbortedError()
    if not re.fullmatch(r"deepseek-[a-zA-Z0-9_.-]{1,90}", slug) or not api_key or not text.strip():
        raise ValueError("请提供有效的 DeepSeek 模型、专用密钥和纯文本内容。")
    command = _command()
    try:
        with tempfile.TemporaryDirectory(prefix="sciauto-dsh-") as root:
            answer = _run(Path(root), command, slug, api_key, text, cancelled)
        if api_key in answer:
            raise Unavailable()
    except ConnectionAbortedError:
        raise
    except (OSError, subprocess.SubprocessError, Unavailable, KeyError, AttributeError, TypeError, UnicodeError):
        raise ValueError(_TURN_ERROR) from None
    if cancelled():
        raise ConnectionAbortedError()
    reply.append("text", answer)
    reply.finish(True)
