"""No test reads a real Antigravity home (issue #170, plan A5 and A12).

The root ``conftest.py`` fixture ``_isolate_antigravity_homes`` points
``CLAUDE_EXPLORER_ANTIGRAVITY_HOMES`` at one empty temp folder for every test
of every suite. ``Settings.antigravity_homes`` reads, in order: that variable
(paths separated by ``os.pathsep``), then ``antigravity_homes`` in
``config.json``, then the three default homes under ``Path.home()``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.tests._platform_home import patch_home

REPO_ROOT = Path(__file__).resolve().parents[2]
VAR = "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES"


def _real_home() -> Path:
    """The user's home from the OS account, not from HOME (a test can change HOME)."""
    if sys.platform == "win32":
        return Path(os.environ.get("USERPROFILE") or Path.home())
    import pwd

    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def _assert_isolated(value: str | None, base: Path) -> Path:
    assert value, f"{VAR} is not set"
    assert os.pathsep not in value, f"{VAR} must name exactly one folder: {value!r}"
    path = Path(value)
    assert path.is_dir(), path
    assert not any(path.iterdir()), f"the isolated folder is not empty: {path}"
    assert Path(os.path.realpath(path)).is_relative_to(os.path.realpath(base)), path
    assert not Path(os.path.realpath(path)).is_relative_to(os.path.realpath(_real_home() / ".gemini"))
    return path


# ---------------------------------------------------------------------------
# The fixture is active
# ---------------------------------------------------------------------------


def test_the_variable_names_one_empty_folder_in_the_test_temp_area(tmp_path_factory: pytest.TempPathFactory) -> None:
    _assert_isolated(os.environ.get(VAR), tmp_path_factory.getbasetemp())


PROBE = '''
import os
from pathlib import Path


def test_probe():
    value = os.environ.get("CLAUDE_EXPLORER_ANTIGRAVITY_HOMES")
    assert value, "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES is not set"
    path = Path(value)
    assert path.is_dir() and not any(path.iterdir()), path
    assert ".gemini" not in path.parts, path
'''


def test_the_root_conftest_isolates_a_test_outside_backend(tmp_path: Path) -> None:
    """Load the root conftest.py as a plugin into a probe run that starts with no variable."""
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_probe.py").write_text(PROBE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != VAR}
    out = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "conftest",
            "-c", str(tmp_path / "pytest.ini"), "--rootdir", str(tmp_path), str(tmp_path / "test_probe.py"),
        ],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=False,
    )
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    assert "1 passed" in out.stdout, out.stdout[-2000:]


def test_settings_read_the_isolated_folder() -> None:
    from backend.config import get_settings

    get_settings.cache_clear()
    assert get_settings().antigravity_homes == [Path(os.environ[VAR])]


# ---------------------------------------------------------------------------
# Settings.antigravity_homes: the order of the three sources
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A fake user home, and no variable."""
    from backend import config

    home = patch_home(monkeypatch, tmp_path / "home")
    home.mkdir()
    monkeypatch.delenv(VAR, raising=False)
    config.get_settings.cache_clear()
    yield home
    config.get_settings.cache_clear()


def _write_config(home: Path, body: dict) -> None:
    path = home / ".claude-explorer" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body), encoding="utf-8")


def test_the_defaults_are_the_three_homes_under_the_user_home_in_order(isolated_home: Path) -> None:
    from backend.config import Settings

    gemini = isolated_home / ".gemini"
    assert Settings.load().antigravity_homes == [
        gemini / "antigravity-cli", gemini / "antigravity", gemini / "antigravity-ide",
    ]


def test_a_missing_default_home_is_not_an_error_and_is_not_created(isolated_home: Path) -> None:
    from backend.config import Settings, get_settings

    assert len(Settings.load().antigravity_homes) == 3
    assert len(get_settings().antigravity_homes) == 3
    assert not (isolated_home / ".gemini").exists()


def test_config_json_is_read_when_the_variable_is_unset(isolated_home: Path) -> None:
    from backend.config import Settings

    a, b = isolated_home / "cfg-a", isolated_home / "cfg-b"
    _write_config(isolated_home, {"antigravity_homes": [str(a), str(b)]})
    assert Settings.load().antigravity_homes == [a, b]


def test_the_variable_wins_over_config_json_and_keeps_its_order(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.config import Settings

    _write_config(isolated_home, {"antigravity_homes": [str(isolated_home / "cfg")]})
    b, a = isolated_home / "env-b", isolated_home / "env-a"
    monkeypatch.setenv(VAR, os.pathsep.join([str(b), str(a)]))
    assert Settings.load().antigravity_homes == [b, a]


def test_every_entry_is_a_path(isolated_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import Settings

    assert all(isinstance(p, Path) for p in Settings.load().antigravity_homes)
    monkeypatch.setenv(VAR, str(isolated_home / "one"))
    homes = Settings.load().antigravity_homes
    assert isinstance(homes, list) and all(isinstance(p, Path) for p in homes)
