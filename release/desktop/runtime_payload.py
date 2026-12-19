"""Read one verified snapshot for slim desktop packagers, including cross-host builds."""
import hashlib
import json
from pathlib import Path

if __package__:
    from .local_setup import ROLE_DOCKERFILE
else:
    from local_setup import ROLE_DOCKERFILE


# Current releases ship these at the runtime root. Older manifests predate
# individual helpers, so never copy a loose file without a declared digest.
ROOT_HELPERS = (
    ("scienceBundleSHA256", "science_bundle.py"),
    ("environmentBundleSHA256", "environment_bundle.py"),
    ("installationCheckSHA256", "installation_check.py"),
    ("upgradePreflightSHA256", "upgrade_preflight.py"),
    ("trialServerSHA256", "trial_server.py"),
)


def _declared_digests(manifest):
    for key, path in (*ROOT_HELPERS, ("hindsightRecipeSHA256", "docker-recipe/Dockerfile.hindsight")):
        if key in manifest:
            if not manifest[key]:
                raise ValueError(f"Missing {path} digest")
            yield path, manifest[key]


def _recipe_files(manifest, strict):
    roles = manifest["roles"]
    if strict and set(roles) != set(ROLE_DOCKERFILE):
        raise ValueError("Missing or unknown Docker role in components.json")
    for role, row in roles.items():
        name = ROLE_DOCKERFILE.get(role)
        if not name or row.get("dockerfile") != name:
            raise ValueError(f"Wrong Dockerfile for {role}")
        yield name, row.get("dockerfileSHA256")


def _wheel_name(manifest, strict):
    wheel = manifest["wheel"]
    if (not wheel.endswith(".whl") or any(c in wheel for c in "/\\:") or
            strict and wheel != f"sciauto-{manifest['version']}-py3-none-any.whl"):
        raise ValueError("Invalid wheel name in components.json")
    return wheel


def _digests(manifest, windows):
    schema = manifest.get("schemaVersion", 1)
    if type(schema) is not int or schema not in (1, 2):
        raise ValueError("Unsupported schemaVersion in components.json")
    strict = schema == 2
    checks = {_wheel_name(manifest, strict): manifest.get("wheelSHA256"),
              "local_setup.py": manifest.get("localSetupSHA256"),
              "install_runtime.py": manifest.get("installRuntimeSHA256"),
              **dict(_recipe_files(manifest, strict)),
              **dict(_declared_digests(manifest))}
    if windows:
        if manifest.get("trayIcon", "SCIAutoTray.ico") != "SCIAutoTray.ico":
            raise ValueError("Invalid SCIAutoTray.ico mapping")
        checks["SCIAutoTray.ico"] = manifest.get("trayIconSHA256")
    if "unixLauncherSHA256" in manifest and not checks["local_setup.py"]:
        raise ValueError("Missing local_setup.py digest for paired launcher")
    if strict and not all(checks.values()):
        raise ValueError("Missing SHA-256 in components.json")
    # Earlier v2 builds did not include the Docker context filter digest.
    checks[".dockerignore"] = manifest.get("dockerignoreSHA256")
    return checks


def slim_payload(runtime: Path, manifest: dict, *, windows: bool) -> dict[str, bytes]:
    """Only use checked bytes. An older Unix runtime may not have recorded digests."""
    checks = _digests(manifest, windows)
    files = {name: (runtime / name).read_bytes() for name in
             ("components.json", "LICENSE", "THIRD_PARTY_NOTICES.md", "third_party/hacl/CPython-LICENSE")}
    if json.loads(files["components.json"]) != manifest:
        raise ValueError("components.json changed while packaging")
    for name, expected in checks.items():
        data = (runtime / name).read_bytes()
        if expected is not None and hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"{name} differs from the runtime manifest")
        files[name] = data
    return files


def materialize(dest: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
