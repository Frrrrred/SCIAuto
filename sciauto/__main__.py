import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys

from .catalog import fetch_catalog
from .windows_manager import WindowsManager


def _unique(pairs):
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError("Duplicate release manifest key")
    return data


def _entries(text):
    if text.lstrip().startswith("{"):
        files = json.loads(text, object_pairs_hook=_unique).get("sha256")
        if not isinstance(files, dict):
            raise ValueError("Expected a release manifest with a sha256 file map")
        yield from files.items()
        return
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        row = re.fullmatch(r"([a-fA-F0-9]{64}) [ *](.+)", line)
        if not row:
            raise ValueError("Expected SHA256SUMS entries with a filename")
        yield row[2], row[1]


def _read_record(image, path):
    if not path.is_file() or path.samefile(image):
        raise ValueError("Select a separate trusted checksum file")
    with path.open("rb") as stream:
        raw = stream.read((1 << 20) + 1)
    if len(raw) > 1 << 20:
        raise ValueError("Checksum file exceeds 1 MiB")
    return raw.decode("utf-8-sig")


def _trusted_digest(image, path):
    """Only use the explicitly selected, independently obtained release record."""
    text = _read_record(image, path)
    name = Path(image).name.casefold()
    if path.name.casefold() == name+".sha256" and re.fullmatch("[a-fA-F0-9]{64}", text.strip()):
        return text.strip().lower()
    hits = [value for key, value in _entries(text) if key.casefold() == name]
    if len(hits) != 1 or not isinstance(hits[0], str) or not re.fullmatch("[a-fA-F0-9]{64}", hits[0]):
        raise ValueError("Expected one matching executable name and SHA-256")
    return hits[0].lower()


def main():
    parser = argparse.ArgumentParser(prog="sciauto")
    commands = parser.add_subparsers(dest="action", required=True)
    models = commands.add_parser("models", help="list the models published by the selected local model gateway")
    models.add_argument("--manager-exe", required=True)
    trust = models.add_mutually_exclusive_group(required=True)
    trust.add_argument("--manager-sha256")
    trust.add_argument("--manager-sha256-file", type=Path, metavar="FILE",
                       help="independently trusted SHA256SUMS, release.json or <executable>.sha256")
    models.add_argument("--port", type=int, default=15721)
    arguments = parser.parse_args()
    expected = arguments.manager_sha256
    if arguments.manager_sha256_file is not None:
        expected = _trusted_digest(arguments.manager_exe, arguments.manager_sha256_file)
    with WindowsManager(arguments.manager_exe, expected, arguments.port) as owner:
        catalog = fetch_catalog(owner)
        result = {"server_pid": owner.pid, "port": owner.port, "models": [asdict(row) for row in catalog]}
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
