"""Shared path & sys.path helper for migrated frontend test suites (`frontend/tests/`)."""
from __future__ import annotations

from pathlib import Path
import sys

TESTS_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = TESTS_DIR.parent
REPO_ROOT = FRONTEND_DIR.parent


def resolve_fixture_root() -> Path:
    if (REPO_ROOT / "reports/v5").is_dir():
        return REPO_ROOT
    git_marker = REPO_ROOT / ".git"
    if git_marker.is_file():
        try:
            raw = git_marker.read_text(encoding="utf-8").strip()
            if raw.startswith("gitdir:"):
                gitdir = Path(raw.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (REPO_ROOT / gitdir).resolve()
                common_dir_file = gitdir / "commondir"
                common_git = (gitdir / common_dir_file.read_text(encoding="utf-8").strip()).resolve() if common_dir_file.is_file() else gitdir.parents[1]
                main_repo = common_git.parent
                if (main_repo / "reports/v5").is_dir():
                    return main_repo
        except OSError:
            pass
    return REPO_ROOT


FIXTURE_ROOT = resolve_fixture_root()


def ensure_test_paths() -> tuple[Path, Path]:
    for candidate in (str(TESTS_DIR), str(FRONTEND_DIR), str(REPO_ROOT)):
        if candidate not in sys.path:
            sys.path.insert(0, candidate)
    return REPO_ROOT, FRONTEND_DIR


ensure_test_paths()
