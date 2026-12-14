"""Sign nested CPython code before sealing the app. Only submit the final DMG."""
from dataclasses import dataclass
import base64
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
from uuid import UUID


@dataclass(frozen=True)
class Distribution:
    identity: str
    team: str
    profile: str
    keychain: str

    def keychain_args(self) -> list[str]:
        return ["--keychain", self.keychain] if self.keychain else []


def _run(*argv, timeout=180, capture=False):
    return subprocess.run(list(argv), check=True, text=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None).stdout


def _fingerprint(identities: str, team: str) -> str:
    pattern = rf'^\s*\d+\)\s+([A-Fa-f0-9]{{40}})\s+"Developer ID Application: [^"\n]+ \({team}\)"\s*$'
    found = re.findall(pattern, identities, re.MULTILINE)
    if len(found) != 1:
        raise ValueError("Expected one Developer ID Application identity for the requested team")
    return found[0].upper()


def _check_identity(config: Distribution) -> None:
    args = [config.keychain] if config.keychain else []
    identities = _run("security", "find-identity", "-v", "-p", "codesigning", *args, capture=True)
    if _fingerprint(identities, config.team) != config.identity:
        raise ValueError("No valid Developer ID Application certificate for the requested fingerprint and team")


def configuration(identity: str | None = None) -> Distribution | None:
    """Preview only when all release settings are absent. Signing requires explicit consent."""
    required = os.environ.get("SCIAUTO_REQUIRE_NOTARIZATION")
    values = [identity if identity is not None else os.environ.get("SCIAUTO_SIGNING_IDENTITY"),
              os.environ.get("SCIAUTO_TEAM_ID"), os.environ.get("SCIAUTO_NOTARY_PROFILE"),
              os.environ.get("SCIAUTO_NOTARY_KEYCHAIN")]
    if required is None and all(value is None for value in values):
        return None
    if required != "1":
        raise ValueError("Set SCIAUTO_REQUIRE_NOTARIZATION=1 for a signed and notarized distribution")
    fingerprint, team, profile, keychain = (v or "" for v in values)
    config = Distribution(fingerprint.upper(), team, profile, keychain)
    _validate(config)
    _check_identity(config)
    return config


def _validate(config: Distribution):
    fingerprint, team = config.identity, config.team
    if not re.fullmatch("[0-9A-Fa-f]{40}", fingerprint) or not re.fullmatch("[A-Z0-9]{10}", team):
        raise ValueError("Expected a certificate SHA-1 fingerprint and a ten-character Apple Team ID")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", config.profile):
        raise ValueError("Expected a keychain profile for notarytool")
    keychain = Path(config.keychain)
    if config.keychain and not (keychain.is_absolute() and keychain.is_file()):
        raise ValueError("Expected an absolute path to the temporary keychain")


# Read actual file magic, including universal and byte-swapped Mach-O. Avoid
# signing text scripts and symlink aliases that point at a signed binary.
_MACHO = {bytes.fromhex(magic) for magic in (
    "cffaedfe", "cefaedfe", "feedface", "feedfacf", "cafebabe", "cafebabf", "bebafeca", "bfbafeca")}


def _mach_files(root: Path):
    for directory, _, names in os.walk(root):
        for name in sorted(names):
            path = Path(directory) / name
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            with path.open("rb") as source:
                if source.read(4) in _MACHO:
                    yield path


def _verify(path, config, *, bundle=False):
    options = ["--deep"] if bundle else []
    if config:
        # The Developer ID Application leaf OID, team and leaf certificate
        # are all checked on the result, including each nonstandard code path.
        requirement = ('anchor apple generic and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
                       f'and certificate leaf[subject.OU] = "{config.team}" and certificate leaf = H"{config.identity}"')
        options.append("-R=" + requirement)
    _run("codesign", "--verify", "--strict", "--all-architectures", *options, path)


def _sign(path, config, *, entitlements=None, bundle=False, image=False):
    flags = ["--timestamp", *config.keychain_args()] if config else ["--timestamp=none"]
    if not image:
        flags.extend(["--options", "runtime"])
    if entitlements:
        flags.extend(["--entitlements", entitlements])
    _run("codesign", "--force", "--sign", config.identity if config else "-", *flags, path)
    _verify(path, config, bundle=bundle)


def sign_python(root: Path, config: Distribution | None) -> int:
    root = root.resolve(strict=True)
    interpreter = (root / "bin/python3").resolve(strict=True)
    binaries = list(_mach_files(root))
    if interpreter not in binaries:
        raise ValueError("Expected the bundled Python interpreter to be a Mach-O inside the app")
    binaries.remove(interpreter)
    for binary in binaries:
        _sign(binary, config)
    # The venv imports external extension modules such as Typst, with a
    # different Team ID. This exception belongs only to that interpreter.
    with tempfile.TemporaryDirectory() as tmp:
        entitlements = Path(tmp) / "python.plist"
        entitlements.write_bytes(plistlib.dumps({"com.apple.security.cs.disable-library-validation": True}))
        _sign(interpreter, config, entitlements=entitlements)
    return len(binaries) + 1


def sign_app(app: Path, config: Distribution | None) -> None:
    _sign(app, config, bundle=True)


def _notarize(dmg: Path, config: Distribution) -> str:
    response = _run("xcrun", "notarytool", "submit", dmg, "--keychain-profile", config.profile,
                    *config.keychain_args(), "--output-format", "json", "--wait", "--timeout", "20m",
                    timeout=1500, capture=True)
    answer = json.loads(response)
    submission = str(UUID(answer.get("id", "")))
    if answer.get("status") != "Accepted":
        raise ValueError(f"Apple did not accept submission {submission}. Inspect the notarytool log.")
    _run("xcrun", "stapler", "staple", dmg)
    _run("xcrun", "stapler", "validate", dmg)
    return submission


def finish_image(dmg: Path, app: Path, config: Distribution | None) -> dict | None:
    if not config:
        return None
    _sign(dmg, config, image=True)
    submission = _notarize(dmg, config)
    _verify(dmg, config)
    _run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", "--verbose=2", dmg)
    _run("spctl", "--assess", "--type", "execute", "--verbose=2", app)
    with dmg.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(id=submission, status="Accepted", sha256=digest, teamId=config.team,
                stapled=True, appGatekeeper=True, dmgGatekeeper=True)


_RUNNER = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="workflow_dispatch",
               GITHUB_REPOSITORY="Frrrrred/SCIAuto", GITHUB_REF="refs/heads/main",
               RUNNER_OS="macOS", RUNNER_ARCH="ARM64", SCIAUTO_RUNNER="github-hosted",
               SCIAUTO_SIGNING_ENVIRONMENT="production")
_SECRETS = ("APPLE_CERTIFICATE_P12_BASE64", "APPLE_CERTIFICATE_PASSWORD", "APPLE_TEAM_ID",
            "APPLE_API_KEY_P8_BASE64", "APPLE_API_ISSUER_ID", "APPLE_API_KEY_ID")


def _check_payload(output: Path):
    root = Path(os.getenv("RUNNER_TEMP", ""))
    if not root.is_absolute() or output != root / "mac-build" or output.is_symlink():
        raise ValueError("Expected a build directory in RUNNER_TEMP")
    if not (output / "prepared").is_dir() or (output / "dist").exists():
        raise ValueError("Expected a prepared payload and no previous package")
    if not re.fullmatch("[0-9a-f]{40}", os.getenv("GITHUB_SHA", "")):
        raise ValueError("Missing reviewed commit")
    if not re.fullmatch("[0-9a-f]{64}", os.getenv("SCIAUTO_PREPARED_SHA256", "")):
        raise ValueError("Missing digest from the isolated preparation job")


def _check_runner(output: Path):
    # GitHub enforces environment approval before the job receives secrets.
    if sys.platform != "darwin" or any(os.getenv(k) != v for k, v in _RUNNER.items()):
        raise ValueError("Expected a manual production build on the main branch and a GitHub-hosted Mac")
    _check_payload(output)
    if not all(os.getenv(key, "").strip() for key in _SECRETS):
        raise ValueError("Missing Apple production credentials")
    if not re.fullmatch("[A-Z0-9]{10}", os.environ["APPLE_TEAM_ID"]):
        raise ValueError("Invalid Apple team")


def _clean_environment():
    keys = {"PATH", "HOME", "LANG", "TMPDIR", "USER", "LOGNAME", "DEVELOPER_DIR", "SDKROOT",
            "NO_PROXY", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE", "RUNNER_TEMP"}
    return {k: v for k, v in os.environ.items() if k in keys}


def _private(*args):
    # subprocess exceptions normally include the full command line, which
    # can contain import passwords. Do not expose it in the runner logs.
    try:
        return subprocess.run(list(args), check=True, text=True, timeout=120,
                              capture_output=True, env=_clean_environment()).stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise RuntimeError(f"Apple credential step failed ({args[0]} {args[1]})") from None


def _decode(path, key):
    data = base64.b64decode("".join(os.environ[key].split()), validate=True)
    if not data:
        raise ValueError(f"Empty {key}")
    path.write_bytes(data)


def _import(keychain, password, profile, team):
    with tempfile.TemporaryDirectory(dir=keychain.parent) as folder:
        cert = Path(folder) / "identity.p12"
        key = Path(folder) / "notary.p8"
        _decode(cert, "APPLE_CERTIFICATE_P12_BASE64")
        _decode(key, "APPLE_API_KEY_P8_BASE64")
        _private("security", "import", cert, "-k", keychain, "-f", "pkcs12",
                 "-P", os.environ["APPLE_CERTIFICATE_PASSWORD"], "-T", "/usr/bin/codesign")
        _private("security", "set-key-partition-list", "-S", "apple-tool:,apple:", "-k", password, keychain)
        listing = _private("security", "find-identity", "-v", "-p", "codesigning", keychain)
        identity = _fingerprint(listing, team)
        _private("xcrun", "notarytool", "store-credentials", profile, "--keychain", keychain,
                 "--key", key, "--issuer", os.environ["APPLE_API_ISSUER_ID"],
                 "--key-id", os.environ["APPLE_API_KEY_ID"])
    return identity


def _package_stage(output, mode, **options):
    # Never import modules from the downloaded payload or a user site directory.
    env = dict(_clean_environment(), SCIAUTO_PREPARED_SHA256=os.environ["SCIAUTO_PREPARED_SHA256"], **options)
    subprocess.run([sys.executable, "-IBS", Path(__file__).with_name("mac_builder.py"),
                    output, os.environ["GITHUB_SHA"], mode], env=env, check=True, umask=0o022)


def build_on_runner(output: Path):
    _check_runner(output)
    _package_stage(output, "--verify-only")
    team = os.environ["APPLE_TEAM_ID"]
    with tempfile.TemporaryDirectory(prefix="sciauto-sign-", dir=output.parent) as folder:
        keychain = Path(folder) / "build.keychain-db"
        password = secrets.token_hex(32)
        profile = "sciauto-" + secrets.token_hex(10)
        _private("security", "create-keychain", "-p", password, keychain)
        try:
            _private("security", "set-keychain-settings", "-lut", "3600", keychain)
            _private("security", "unlock-keychain", "-p", password, keychain)
            fingerprint = _import(keychain, password, profile, team)
            _package_stage(output, "--package-only", SCIAUTO_REQUIRE_NOTARIZATION="1",
                           SCIAUTO_SIGNING_IDENTITY=fingerprint, SCIAUTO_TEAM_ID=team,
                           SCIAUTO_NOTARY_KEYCHAIN=str(keychain), SCIAUTO_NOTARY_PROFILE=profile)
        finally:
            _private("security", "delete-keychain", keychain)


def _stop(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    build_on_runner(Path(sys.argv[1]))
