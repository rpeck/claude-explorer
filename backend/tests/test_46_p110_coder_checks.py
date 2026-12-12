"""The coder's own checks of #46 P1-10 (the cache and the list path).

The tester's tests are in ``test_46_cache_list.py``. These pin the parts
that the implementation chose: the list counts from the membership cache,
no agent-file open on a warm list, invalidation, the deprecated
``include_subagents`` list, and the graph cache on the evidence revision.
Synthetic data only: the checked-in ``fixtures/subagents`` set.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from backend import cc_subagent_graph, cc_subagents
from backend.long_paths import display_path, fs_path
from backend.store import ConversationStore

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "subagents"
CASES = [c for c in json.loads((FIXTURES / "cases.json").read_text()) if c["session"]]
OLD = 1_700_000_000_000_000_000  # an mtime well in the past: no stamp is racy


def _age(root: Path) -> None:
    for d, dirs, files in os.walk(fs_path(root), topdown=False):
        for name in [*files, *dirs, ""]:
            os.utime(os.path.join(d, name), ns=(OLD, OLD), follow_symlinks=os.utime not in os.supports_follow_symlinks)


@pytest.fixture
def claude(tmp_path: Path) -> Path:
    claude = tmp_path / "claude"
    shutil.copytree(fs_path(FIXTURES / "projects"), fs_path(claude / "projects"))
    _age(claude)
    return claude


def _rows(claude: Path, **kw: Any) -> dict[str, Any]:
    store = ConversationStore(data_dir=claude.parent / "data", claude_dir=claude)
    return {r.uuid: r for r in store.list_conversations(source="CLAUDE_CODE", include_phantom=True, **kw)}


def test_counts_match_the_manifest(claude: Path) -> None:
    """models.md §3.3: current, legacy, and workflow transcripts; an unknown layout is only a diagnostic."""
    rows = _rows(claude)
    for case in CASES:
        row = rows[case["session"]]
        agents = [a for a, layout in case["agents"].items() if layout != "unknown"]
        assert (row.subagent_count, row.internal_run_count) == (len(agents), len(case["internal"])), case["name"]


def test_a_warm_list_opens_no_agent_file(claude: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real_open = builtins.open

    def spy(file: Any, *a: Any, **k: Any) -> Any:
        name = str(display_path(file)) if isinstance(file, str | Path) else ""
        if "/subagents/" in name.replace("\\", "/") or Path(name).name.startswith("agent-"):
            opened.append(name)
        return real_open(file, *a, **k)

    first = {u: (r.subagent_count, r.internal_run_count) for u, r in _rows(claude).items()}
    cc_subagents._legacy_owner_cache.clear()  # as a new process: only the SQLite cache is warm
    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    again = {u: (r.subagent_count, r.internal_run_count) for u, r in _rows(claude).items()}
    assert again == first
    assert opened == []


def _session(claude: Path, case: str) -> Path:
    c = next(c for c in CASES if c["name"] == case)
    return claude / "projects" / c["project"] / f"{c['session']}.jsonl"


def test_changes_show_on_the_next_list(claude: Path) -> None:
    current = _session(claude, "current_tool_use_id")
    legacy = _session(claude, "legacy")
    _rows(claude)  # warm
    sub = current.parent / current.stem / "subagents"
    (sub / "agent-a46000300000000ff.jsonl").write_bytes((sub / "agent-a4600030000000001.jsonl").read_bytes())
    (sub / "agent-acompact-46000300000000ff.jsonl").write_bytes(b"")
    # The legacy file names another session, in place: same size, same inode.
    agent = legacy.parent / "agent-4600101.jsonl"
    text = agent.read_text()
    agent.write_text(text.replace(legacy.stem, _session(claude, "chat_only").stem))
    rows = _rows(claude)
    assert (rows[current.stem].subagent_count, rows[current.stem].internal_run_count) == (2, 1)
    assert rows[legacy.stem].subagent_count == 0
    assert rows[_session(claude, "chat_only").stem].subagent_count == 1


def test_include_subagents_lists_every_layout_and_no_internal_run(claude: Path) -> None:
    rows = _rows(claude, include_subagents=True)
    for name in ("legacy", "workflow", "internal_mixed", "live"):
        case = next(c for c in CASES if c["name"] == name)
        assert sorted(a.agent_id for a in rows[case["session"]].subagents) == sorted(case["agents"]), name
    malformed = next(c for c in CASES if c["name"] == "malformed")
    assert "a4600150000000003" not in {a.agent_id for a in rows[malformed["session"]].subagents}  # unknown layout
    assert _rows(claude)[CASES[0]["session"]].subagents == []


def test_the_graph_is_cached_on_the_evidence_revision(claude: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session(claude, "nested")
    builds: list[Path] = []
    real_build = cc_subagent_graph._build

    def counting(f: Path, *args: Any, **kw: Any) -> Any:
        builds.append(f)
        return real_build(f, *args, **kw)

    monkeypatch.setattr(cc_subagent_graph, "_build", counting)
    first = cc_subagent_graph.build_graph(session)
    assert cc_subagent_graph.build_graph(session) == first
    assert len(builds) == 1
    meta = next((session.parent / session.stem / "subagents").glob("*.meta.json"))
    replaced = meta.with_suffix(".tmp")
    replaced.write_bytes(meta.read_bytes())
    os.utime(replaced, ns=(OLD, OLD))
    os.replace(replaced, meta)  # same bytes and mtime: only the inode changes
    cc_subagent_graph.build_graph(session)
    assert len(builds) == 2
