"""Probe: does the archive copy work for a Claude Code session whose path is long?

On Windows without long-path support, a whole path has at most 259 characters
(MAX_PATH 260). The archive copy puts each session under
``<data_dir>/machines/<id>/claude-code/projects/<folder>/``, a longer root than
``~/.claude/projects/<folder>/``. This script makes synthetic sessions whose
source paths have the given lengths, runs the archive copy, removes the
sources, and reports for each one whether its copy exists and whether the
list still shows it.

Usage: python scripts/probe_long_paths.py <empty test root> [source lengths...]
Every folder is under the test root; nothing else on the machine is read or
written. Synthetic data only.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    lengths = [int(a) for a in sys.argv[2:]] or [200, 230, 250]
    home, claude, data = root / "h", root / "c", root / "d"
    for d in (home, claude, data):
        d.mkdir(parents=True, exist_ok=True)
    os.environ.update({
        "USERPROFILE": str(home), "HOME": str(home),
        "CLAUDE_DIR": str(claude), "CLAUDE_EXPLORER_DATA_DIR": str(data),
        "CODEX_HOME": str(root / "x"), "CLAUDE_DESKTOP_APP_DIR": str(root / "a"),
    })
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

    sessions = []
    for target in lengths:
        sid = str(uuid.uuid4())
        fixed = len(str(claude / "projects")) + 2 + len(sid) + len(".jsonl")
        folder = "-lp-" + "x" * max(1, target - fixed - 4)
        src = claude / "projects" / folder / f"{sid}.jsonl"
        src.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "type": "user", "uuid": str(uuid.uuid4()), "parentUuid": None, "sessionId": sid,
            "cwd": "C:\\synthetic\\long-path-probe", "timestamp": "2026-11-28T10:00:00Z",
            "message": {"role": "user", "content": f"long path probe {target}"},
        }
        src.write_text(json.dumps(rec) + "\n", encoding="utf-8")
        sessions.append((target, sid, src))

    from backend.deps import get_store
    from backend.write_gate import run_archive_syncs

    store = get_store()
    reports = run_archive_syncs(store, "cli", 10.0)
    warnings = [w for r in reports for w in (r.warnings or [])]

    def listed() -> set[str]:
        return {c.uuid for c in store.list_conversations()}

    before = listed()
    machines = data / "machines"
    # On Windows, walk with the extended-length form, so a copy longer than 259 characters is seen.
    walk_root = "\\\\?\\" + str(machines) if sys.platform == "win32" else str(machines)
    copies = {}
    for folder, _dirs, files in os.walk(walk_root):
        for name in files:
            if name.endswith(".jsonl"):
                full = os.path.join(folder, name)
                copies[name[: -len(".jsonl")]] = Path(full.removeprefix("\\\\?\\"))
    for _, _, src in sessions:
        src.unlink()
    store = get_store()
    after = {c.uuid for c in store.list_conversations()}

    out = {
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "long_paths_enabled": _long_paths_enabled(),
        "data_dir_len": len(str(data)),
        "warnings": warnings,
        "sessions": [
            {
                "source_len": len(str(src)),
                "copy_len": len(str(copies[sid])) if sid in copies else None,
                "expected_copy_len": len(str(machines / ("0" * 36) / "claude-code" / "projects"
                                             / src.parent.name / src.name)),
                "copied": sid in copies,
                "listed_with_source": sid in before,
                "listed_after_source_deleted": sid in after,
            }
            for _, sid, src in sessions
        ],
    }
    print(json.dumps(out, indent=2))


def _long_paths_enabled() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            return int(winreg.QueryValueEx(k, "LongPathsEnabled")[0])
    except OSError:
        return None


if __name__ == "__main__":
    main()
