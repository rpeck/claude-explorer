""".claude/hooks/require-green-checks.py: the project's Claude Code Stop hook.

At the end of each turn, it blocks the stop once while a worktree that this
session changed has checked changes that no green run of scripts/check.py
covers. It reads the session's transcript to know those worktrees: another
agent's worktree, which this session never touched, is not its business. It
uses its own project's check.py, never a worktree's: a worktree can hold an
untrusted pull request (2026-10-24).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / ".claude" / "hooks" / "require-green-checks.py"
SETTINGS = REPO / ".claude" / "settings.json"
CHECK = REPO / "scripts" / "check.py"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
}
GREEN_RUN = (
    "import runpy, sys; m = runpy.run_path('scripts/check.py'); "
    "ok = m['Step']('ok', [sys.executable, '-c', 'pass']); "
    "sys.exit(m['main']([], sections={'python': [ok], 'frontend': [ok]}))"
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=ENV)


def _transcript(path: Path, *calls: tuple[str, dict]) -> Path:
    """A transcript in Claude Code's JSONL form, with these tool calls."""
    lines = [json.dumps({"type": "user", "message": {"role": "user", "content": "go"}})]
    for name, tool_input in calls:
        lines.append(json.dumps({
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "tool_use", "name": name, "input": tool_input}]},
        }))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _edit(path: Path) -> tuple[str, dict]:
    return ("Edit", {"file_path": str(path), "old_string": "a", "new_string": "b"})


def _cd(path: Path) -> tuple[str, dict]:
    return ("Bash", {"command": f"cd {path} && git status --short", "description": "status"})


def _stop(cwd: Path, transcript: Path | None = None, **extra) -> subprocess.CompletedProcess:
    event = {"hook_event_name": "Stop", "cwd": str(cwd), "stop_hook_active": False, **extra}
    if transcript is not None:
        event["transcript_path"] = str(transcript)
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(event),
        capture_output=True, text=True, env=ENV, timeout=120, check=False,  # 60 s ran out once under load 200+
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "scripts").mkdir(parents=True)
    shutil.copy(CHECK, r / "scripts" / "check.py")
    (r / "backend").mkdir()
    (r / "backend" / "code.py").write_text("x = 1\n", encoding="utf-8")
    _git(r, "init", "-q", "-b", "main")
    _git(r, "add", ".")
    _git(r, "commit", "-q", "-m", "init")
    return r


def _configured_hook() -> list[str]:
    """The Stop hook's argument vector, as .claude/settings.json gives it to Claude Code."""
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    (hook,) = [h for entry in settings["hooks"]["Stop"] for h in entry["hooks"]]
    # Exec form (`args` set): no shell, so it is the same on Windows, where
    # Claude Code uses Git Bash or PowerShell. The docs prefer it for a hook
    # with a path placeholder.
    assert "args" in hook, "use exec form: command plus args"
    return [hook["command"], *(a.replace("${CLAUDE_PROJECT_DIR}", str(REPO)) for a in hook["args"])]


def test_the_project_settings_run_the_hook(tmp_path: Path, repo: Path) -> None:
    """Run the hook exactly as configured. It must block, not crash."""
    argv = _configured_hook()
    # Not `python3` from PATH: on macOS that can be Xcode's Python 3.9, where
    # check.py fails to import (exit 1, which Claude Code does not block on),
    # and on Windows it is often missing or the Microsoft Store stub.
    assert argv[0] == "uv" and argv[1:5] == ["run", "--no-project", "--python", ">=3.11"]
    assert argv[-1].endswith("require-green-checks.py")
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    transcript = _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py"))
    event = {"hook_event_name": "Stop", "cwd": str(repo), "stop_hook_active": False, "transcript_path": str(transcript)}
    result = subprocess.run(
        [shutil.which(argv[0]) or argv[0], *argv[1:]], input=json.dumps(event),
        capture_output=True, text=True, env=ENV, timeout=120, check=False,
    )
    assert result.returncode == 2, result.stderr
    assert "backend/code.py" in result.stderr


def test_a_malformed_marker_blocks_and_does_not_crash(tmp_path: Path, repo: Path) -> None:
    """A crash (exit 1) does not block in Claude Code, so it would let an
    untested turn end. A marker that is not a JSON object counts as no run."""
    marker = repo / subprocess.run(
        ["git", "rev-parse", "--git-path", "check-passed.json"],
        cwd=repo, capture_output=True, text=True, check=True, env=ENV,
    ).stdout.strip()
    marker.write_text("[1]", encoding="utf-8")
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    result = _stop(repo, _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py")))
    assert result.returncode == 2, result.stderr
    assert "backend/code.py" in result.stderr


def _hook_beside(tmp_path: Path, check_text: str) -> Path:
    """A copy of the hook in a temp project, beside this check.py text.

    The hook loads the check.py two folders above itself, so this is how a
    test gives it a check.py that fails.
    """
    project = tmp_path / "project"
    (project / ".claude" / "hooks").mkdir(parents=True)
    (project / "scripts").mkdir()
    hook = project / ".claude" / "hooks" / HOOK.name
    shutil.copy(HOOK, hook)
    (project / "scripts" / "check.py").write_text(check_text, encoding="utf-8")
    return hook


def _stop_with(hook: Path, repo: Path, transcript: Path) -> subprocess.CompletedProcess:
    event = {"hook_event_name": "Stop", "cwd": str(repo), "stop_hook_active": False,
             "transcript_path": str(transcript)}
    return subprocess.run(
        [sys.executable, str(hook)], input=json.dumps(event),
        capture_output=True, text=True, env=ENV, timeout=120, check=False,  # 60 s ran out once under load 200+
    )


def test_an_unexpected_error_blocks_and_names_it(tmp_path: Path, repo: Path) -> None:
    """Any other failure inside check.py must also block, with the reason."""
    hook = _hook_beside(
        tmp_path,
        CHECK.read_text(encoding="utf-8")
        + "\n\ndef unverified_changes():\n    raise RuntimeError('boom')\n",
    )
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    result = _stop_with(hook, repo, _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py")))
    assert result.returncode == 2, result.stderr
    assert "boom" in result.stderr


def test_a_check_script_that_does_not_load_blocks(tmp_path: Path, repo: Path) -> None:
    hook = _hook_beside(tmp_path, "this is not python(\n")
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    result = _stop_with(hook, repo, _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py")))
    assert result.returncode == 2, result.stderr
    assert "does not load" in result.stderr


def test_a_clean_repo_may_stop(repo: Path) -> None:
    assert _stop(repo).returncode == 0


def test_changed_code_blocks_the_stop_once(tmp_path: Path, repo: Path) -> None:
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    transcript = _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py"))
    result = _stop(repo, transcript)
    assert result.returncode == 2
    assert "backend/code.py" in result.stderr
    assert _stop(repo, transcript, stop_hook_active=True).returncode == 0


def test_outside_git_and_without_the_protocol(tmp_path: Path, repo: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _stop(plain).returncode == 0
    (repo / "scripts" / "check.py").unlink()
    _git(repo, "commit", "-qam", "no script")
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    assert _stop(repo).returncode == 0, "a worktree without scripts/check.py is not checked"


def test_a_worktree_that_this_session_worked_in_blocks(tmp_path: Path, repo: Path) -> None:
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    (wt / "backend" / "code.py").write_text("x = 3\n", encoding="utf-8")
    result = _stop(repo, _transcript(tmp_path / "t.jsonl", _cd(wt)))
    assert result.returncode == 2
    assert str(wt) in result.stderr


def test_another_agents_worktree_does_not_block(tmp_path: Path, repo: Path) -> None:
    """Another agent can be in the middle of a change in its own worktree."""
    wt = tmp_path / "other-agent"
    _git(repo, "worktree", "add", "-q", "-b", "other", str(wt))
    (wt / "backend" / "code.py").write_text("half done\n", encoding="utf-8")
    transcript = _transcript(tmp_path / "t.jsonl", _cd(repo), ("Read", {"file_path": str(wt / "backend" / "code.py")}))
    assert _stop(repo, transcript).returncode == 0


def test_without_a_transcript_only_the_cwd_worktree_counts(tmp_path: Path, repo: Path) -> None:
    wt = tmp_path / "other-agent"
    _git(repo, "worktree", "add", "-q", "-b", "other", str(wt))
    (wt / "backend" / "code.py").write_text("half done\n", encoding="utf-8")
    assert _stop(repo).returncode == 0
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    assert _stop(repo).returncode == 2


def test_an_edit_outside_every_worktree_is_ignored(tmp_path: Path, repo: Path) -> None:
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    outside = tmp_path / "notes.md"
    assert _stop(repo, _transcript(tmp_path / "t.jsonl", _edit(outside))).returncode == 0


def test_a_green_run_lets_it_stop(tmp_path: Path, repo: Path) -> None:
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run([sys.executable, "-c", GREEN_RUN], cwd=repo, check=True, capture_output=True, env=ENV)
    assert _stop(repo, _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py"))).returncode == 0


def test_the_hook_never_runs_a_worktrees_script(tmp_path: Path, repo: Path) -> None:
    canary = tmp_path / "ran"
    script = repo / "scripts" / "check.py"
    # Early in the module: the script exits in main(), before any line at its
    # end, and code above `from __future__` is a SyntaxError.
    future = "from __future__ import annotations\n"
    source = script.read_text(encoding="utf-8")
    assert future in source
    script.write_text(source.replace(future, future + f"open({str(canary)!r}, 'w').close()\n", 1), encoding="utf-8")
    _git(repo, "commit", "-qam", "script with a side effect")
    (repo / "backend" / "code.py").write_text("x = 2\n", encoding="utf-8")
    assert _stop(repo, _transcript(tmp_path / "t.jsonl", _edit(repo / "backend" / "code.py"))).returncode == 2
    assert not canary.exists(), "the hook ran the worktree's check.py"


@pytest.mark.parametrize(
    ("command", "windows", "expected"),
    [
        ("cd /a/wt && ls", False, ["/a/wt"]),
        ("cd '/a/my wt'; ls", False, ["/a/my wt"]),
        # Windows (CI ran `cd C:\...\wt`, and POSIX quoting removed the backslashes)
        (r"cd C:\a\wt && ls", True, [r"C:\a\wt"]),
        (r'cd "C:\a\my wt" && ls', True, [r"C:\a\my wt"]),
        ("cd C:/a/wt && ls", True, ["C:/a/wt"]),
        ("cd /c/a/wt && ls", True, ["C:/a/wt"]),  # the Git Bash form
        ("cd /c && ls", True, ["C:/"]),
    ],
)
def test_cd_targets_on_each_platform(command: str, windows: bool, expected: list[str]) -> None:
    import runpy

    hook = runpy.run_path(str(HOOK))
    assert hook["_cd_targets"](command, windows=windows) == expected
