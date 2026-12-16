"""Exercise the installed POSIX launcher against fixture-only interpreter and Docker commands."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from release.desktop import local_setup as setup


class ProfileCLI(unittest.TestCase):
    def test_only_the_mode_and_port_leave_the_read_only_profile_command(self):
        state = Path(self.enterContext(TemporaryDirectory()))
        path = state / "setup-profile.json"
        for key, mode in (("basePython","local-python"), ("venvPython","local-python"),
                          ("composeFile","local-docker"), ("imagesBuilt","local-docker")):
            original = json.dumps({key:"private", "port":"57678", "custom":{"mode":"other"}}).encode()
            path.write_bytes(original)
            output = StringIO()
            with patch.object(sys, "argv", ["setup", "launch-profile", "--state", str(state)]), redirect_stdout(output):
                self.assertEqual(setup._cli(), 0)
            self.assertEqual(output.getvalue().strip(), mode + ":57678")
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(state.iterdir()), [path])

    def test_untrusted_profile_values_cannot_output_shell_data(self):
        state = Path(self.enterContext(TemporaryDirectory()))
        path = state / "setup-profile.json"
        for raw in (b"[]", b"{}", b'{"mode":"local-python:56789"}', b"{"):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                setup._launch_profile(state)
        for value in ("１２３４", "1\n2", "port:9999", 5.3, True):
            path.write_text(json.dumps({"mode":"local-docker","port":value}), encoding="utf8")
            self.assertEqual(setup._launch_profile(state), "local-docker:invalid")


def _shell():
    if shell := shutil.which("sh"):
        return shell
    if os.name == "nt" and (git := shutil.which("git")):
        shell = Path(git).resolve().parents[1] / "bin/sh.exe"
        if shell.is_file():
            return str(shell)
    return None


@unittest.skipUnless(_shell(), "requires a POSIX shell")
class LauncherProfile(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.root / "test state"
        self.state.mkdir()
        self.profile = self.state / "setup-profile.json"
        (self.state / "compose.active.json").write_text("{}", encoding="utf8")
        (self.root / "architecture").write_text("amd64", encoding="ascii")
        for name in ("launch.sh", "local_setup.py"):
            source = Path(setup.__file__).with_name(name)
            (self.root / name).write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
        (self.root / "bin").mkdir()
        (self.root / "components.json").write_text('{"schemaVersion":2}', encoding="ascii")
        self.apply_fixture()
        for name in ("python3", "python3.11", "python3.12", "python3.13"):
            self.command(name, r"""
[ "$NO_PYTHON" != 1 ] || exit 1
case "$1" in
  -Ic) exit 0 ;;
esac
case "$3" in
  launch-profile)
    result=$("$REAL_PYTHON" -I "$@") || exit 1
    printf '%s' "$result" | tr -d '\r' ;;
  start-python|stop-python|ensure-docker)
    echo "$3" >> calls
    if [ "$3" = ensure-docker ] && [ -f replacement.json ]; then
      cp replacement.json "$SCIAUTO_DESKTOP_STATE/setup-profile.json" || exit 1
    fi
    if [ "$3" = ensure-docker ]; then
      out=$("$REAL_PYTHON" -IB apply.py "$@") || exit 1
      printf '%s' "$out" | tr -d '\r'
    fi ;;
  *) exit 91 ;;
esac
""")
        self.command("docker", r"""
case " $* " in
  *" info "*) echo info >> calls; echo linux/amd64 ;;
  *" compose version "*) exit 0 ;;
  *" up "*) echo "up:$SCIAUTO_WEB_PORT" >> calls ;;
  *" exec "*) echo "http://127.0.0.1:$EXPECTED_PORT/#fixture" ;;
  *" down "*) echo down >> calls ;;
  *) exit 92 ;;
esac
""")
        self.command("sleep", "exit 93\n")

    def command(self, name, content):
        path = self.root / "bin" / name
        path.write_bytes(("#!/bin/sh\n" + content).encode("ascii"))
        path.chmod(0o755)

    def launch(self, profile, *args, expected=57678, override="", no_python=False, success=True):
        original = json.dumps(profile, indent=2).encode()
        self.profile.write_bytes(original)
        calls = self.root / "calls"
        calls.write_bytes(b"")
        env = {k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","TEMP","TMP") if k in os.environ}
        env.update(HOME=".", SCIAUTO_APP_ROOT=".", SCIAUTO_DESKTOP_STATE=self.state.name,
                   SCIAUTO_WEB_PORT=override, EXPECTED_PORT=str(expected), NO_PYTHON=str(int(no_python)),
                   DOCKER_HOST="unix:///stub", REAL_PYTHON=Path(sys.executable).as_posix(),
                   TEST_SHELL=Path(_shell()).as_posix())
        result = subprocess.run([_shell(), "-c", 'PATH="$PWD/bin:/usr/bin:/bin" exec sh launch.sh --quiet "$@"',
                                 "test", *args], cwd=self.root, env=env, capture_output=True, timeout=20)
        self.assertEqual(result.returncode == 0, success, (result.returncode, result.stderr, calls.read_bytes()))
        replacement = self.root / "replacement.json"
        self.assertEqual(replacement.read_bytes() if replacement.exists() else original, self.profile.read_bytes())
        return calls.read_text(encoding="ascii").splitlines()

    def test_legacy_python_profiles_never_touch_stale_compose(self):
        for key in ("venvPython", "basePython"):
            self.assertEqual(self.launch({key:"python"}, "--check"), ["start-python"])
            self.assertEqual(self.launch({key:"python"}, "--stop"), ["stop-python"])

    def test_locked_python_start_uses_latest_port_and_opens_the_returned_url(self):
        # Simulate another configuration finishing between discovery and the locked
        # start. Use the real CLI and profile reader, with no install, stop or server.
        (self.root / "components.json").write_bytes(b'{"wheelSHA256":"test"}')
        profile = dict(mode="local-python", port=57678, basePython="bin/python3", venvPython="bin/python3",
                       projectsDir=".", wheelSHA256="test")
        (self.root / "replacement.json").write_text(json.dumps(dict(profile, port=58678)), encoding="ascii")
        (self.root / "start.py").write_text("""
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
import local_setup as runtime
def launch(state, profile, port, timeout):
    with Path("calls").open("a") as log:
        print("start", port, file=log)
    return f"http://127.0.0.1:{port}/#fixture"
def no_install(**kwargs):
    raise AssertionError("unexpected install")
runtime.provision_local_python_env = no_install
runtime.stop_local_python_workbench = lambda *a, **kw: None
runtime._launch_local_python_workbench = launch
sys.argv = sys.argv[2:]
sys.exit(runtime._cli())
""", encoding="ascii")
        self.command("python3", r"""
[ "$1" != "-Ic" ] || exit 0
result=$("$REAL_PYTHON" -IB start.py "$@") || exit 1
if [ "$3" = launch-profile ]; then
  cp replacement.json "$SCIAUTO_DESKTOP_STATE/setup-profile.json" || exit 1
fi
printf '%s' "$result" | tr -d '\r'
""")
        for opener in ("open", "xdg-open"):
            self.command(opener, 'echo "open $1" >> calls\n')
        for args, override, port in (([], "", 58678), ([], "58111", 58111), (["--port=58222"], "58111", 58222)):
            calls = self.launch(profile, "--open-browser", *args, override=override)
            self.assertEqual(calls, [f"start {port}", f"open http://127.0.0.1:{port}/#fixture"])

    def test_saved_port_and_explicit_overrides_reach_compose_and_browser_probe(self):
        profile = dict(roles=["workbench"],port=57678)
        for override, args, expected in (("",[],57678), ("58000",[],58000), ("58000",["--port=59000"],59000)):
            commands = self.launch(profile, "--check", *args, expected=expected, override=override)
            self.assertEqual(commands, ["info", "ensure-docker", "up:"+str(expected)])
        profile.update(mode="local-docker",note="local-python")
        self.assertEqual(self.launch(profile, "--stop"), ["info","down"])

    def test_port_changed_during_docker_ensure_is_used_by_compose_and_browser_probe(self):
        profile = dict(mode="local-docker", port=57678)
        (self.root / "replacement.json").write_text(json.dumps(dict(profile, port=58678)), encoding="ascii")
        self.assertEqual(self.launch(profile, "--check", expected=58678), ["info", "ensure-docker", "up:58678"])

    def apply_fixture(self):
        # The fake CLI only substitutes image preparation and the Docker binary.
        # A second interpreter tries to acquire the actual state lock during up.
        (self.root / "apply.py").write_text("""
import json, os, subprocess, sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
import local_setup as setup
state = Path(os.environ["SCIAUTO_DESKTOP_STATE"])
if sys.argv[1] == "contender":
    ticks = iter((0,46))
    setup.time.monotonic = lambda: next(ticks)
    try:
        with setup._local_service_lock(state):
            print("unlocked")
    except RuntimeError:
        print("locked")
else:
    def ready(**kwargs):
        return {"profile":json.loads((state / "setup-profile.json").read_bytes())}
    setup.ensure_local_docker_ready = ready
    os.getuid = lambda: 42
    start = subprocess.run
    def fake(command, **kwargs):
        assert command[0].replace(chr(92), "/").endswith("/bin/docker"),command
        return start([os.environ["TEST_SHELL"], "bin/docker", *command[1:]], **kwargs)
    setup.subprocess.run = fake
    sys.argv = sys.argv[2:]
    sys.exit(setup._cli())
""",encoding="ascii")
        self.command("id", "echo 42\n")

    def test_competing_configuration_cannot_enter_during_compose_up(self):
        self.command("docker", r"""
case " $* " in
  *" info "*) echo linux/amd64 ;;
  *" compose version "*) exit 0 ;;
  *" up "*) "$REAL_PYTHON" -IB apply.py contender >> calls ;;
  *" exec "*) echo "http://127.0.0.1:$EXPECTED_PORT/#fixture" ;;
  *) exit 92 ;;
esac
""")
        self.assertEqual(self.launch(dict(mode="local-docker",port=57678),"--check"),["ensure-docker","locked"])

    def test_no_python_still_supports_saved_generated_docker_configuration(self):
        profile = dict(mode="local-docker",port=57678,imagesBuilt=True)
        self.assertEqual(self.launch(profile, "--check", no_python=True), ["info", "up:57678"])
        (self.root / "installation_check.py").touch()
        self.assertEqual(self.launch(profile, "--check", no_python=True, success=False), [])

    def test_missing_python_or_bad_port_cannot_redirect_a_legacy_python_profile(self):
        profile = dict(venvPython="legacy", port="invalid")
        self.assertEqual(self.launch(profile, "--check", no_python=True, success=False), [])
        self.assertEqual(self.launch(profile, "--check", success=False), [])
        self.assertEqual(self.launch(profile, "--stop"), ["stop-python"])

    def test_unknown_or_conflicting_profiles_do_not_dispatch_to_either_runtime(self):
        for profile in ({"mode":"remote"}, {"roles":[],"basePython":"python"}, {"mode":"local-docker","port":65536}):
            self.assertEqual(self.launch(profile, "--check", success=False), [])
