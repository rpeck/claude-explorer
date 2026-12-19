"""#170 G0: ``Settings.antigravity_homes`` (variable, then config.json, then defaults)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from backend import config
from backend.config import ANTIGRAVITY_HOMES_ENV, Settings
from backend.tests._platform_home import patch_home


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake user home with no Antigravity variable set."""
    user = patch_home(monkeypatch, tmp_path / "user")
    user.mkdir()
    monkeypatch.delenv(ANTIGRAVITY_HOMES_ENV, raising=False)
    config.get_settings.cache_clear()
    yield user
    config.get_settings.cache_clear()


def _write_config(user: Path, data: dict) -> None:
    (user / ".claude-explorer").mkdir(exist_ok=True)
    (user / ".claude-explorer" / "config.json").write_text(json.dumps(data), encoding="utf-8")


def test_default_homes_are_under_the_home_in_order(home: Path) -> None:
    gemini = home / ".gemini"
    expected = [gemini / "antigravity-cli", gemini / "antigravity", gemini / "antigravity-ide"]
    assert Settings.load().antigravity_homes == expected
    assert Settings(data_dir=home / "d", claude_dir=home, claude_desktop_app_dir=home).antigravity_homes == expected


def test_config_json_list_wins_over_the_defaults(home: Path) -> None:
    _write_config(home, {"antigravity_homes": [str(home / "a"), str(home / "b")]})
    assert Settings.load().antigravity_homes == [home / "a", home / "b"]


@pytest.mark.parametrize("value", ["/x", [], [1], [""]], ids=["str", "empty", "int", "blank"])
def test_bad_config_value_falls_back_to_the_defaults(home: Path, value: object) -> None:
    _write_config(home, {"antigravity_homes": value})
    assert Settings.load().antigravity_homes[0] == home / ".gemini" / "antigravity-cli"


def test_variable_wins_over_config_json(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_config(home, {"antigravity_homes": [str(home / "a")]})
    monkeypatch.setenv(ANTIGRAVITY_HOMES_ENV, os.pathsep.join([str(home / "x"), "", str(home / "y")]))
    assert Settings.load().antigravity_homes == [home / "x", home / "y"]
    assert Settings(data_dir=home / "d", claude_dir=home, claude_desktop_app_dir=home).antigravity_homes == [
        home / "x", home / "y",
    ]


def test_missing_home_is_not_an_error(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ANTIGRAVITY_HOMES_ENV, str(home / "nowhere"))
    assert config.get_settings().antigravity_homes == [home / "nowhere"]
