"""Every tracked path stays short enough for a Windows checkout.

Git on Windows cannot create a file whose full path passes MAX_PATH (260
characters) unless core.longpaths is on. The CI checkout folder adds about 37
characters, and a user may clone deeper, so a tracked path must stay at or
under MAX_TRACKED_PATH. On 2026-12-02 a Cowork fixture of 229 characters broke
every Windows job on main.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

MAX_TRACKED_PATH = 200
REPO = Path(__file__).resolve().parents[2]


def test_no_tracked_path_is_longer_than_the_limit() -> None:
    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True
    ).stdout.decode("utf-8")
    too_long = sorted((p for p in out.split("\0") if len(p) > MAX_TRACKED_PATH), key=len, reverse=True)
    assert not too_long, f"{len(too_long)} tracked path(s) over {MAX_TRACKED_PATH} characters: {too_long[:3]}"
