import argparse
from dataclasses import asdict
import json
import sys

from .catalog import fetch_catalog
from .windows_manager import WindowsManager


def main():
    parser = argparse.ArgumentParser(prog="sciauto")
    commands = parser.add_subparsers(dest="action", required=True)
    models = commands.add_parser("models", help="list the models published by the selected local model gateway")
    models.add_argument("--manager-exe", required=True)
    models.add_argument("--manager-sha256", required=True)
    models.add_argument("--port", type=int, default=15721)
    arguments = parser.parse_args()
    with WindowsManager(arguments.manager_exe, arguments.manager_sha256, arguments.port) as owner:
        catalog = fetch_catalog(owner)
        result = {"server_pid": owner.pid, "port": owner.port, "models": [asdict(row) for row in catalog]}
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
