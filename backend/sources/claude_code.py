"""Claude Code sessions: the JSONL files under ``~/.claude/projects``."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from .base import SourceDescriptor, SyncContext, SyncReport, WatchRoot

if TYPE_CHECKING:
    from backend.store import ConversationStore

DESCRIPTOR = SourceDescriptor(
    id="CLAUDE_CODE",
    label="Claude Code",
    short_label="Code",
    chronological=True,
    has_projects=True,
    has_archive_state=False,
    has_organizations=False,
    refetchable=False,
    messages_change_in_place=False,
    machine_folder="claude-code",
)


class ClaudeCodeAdapter:
    def __init__(self, store: ConversationStore) -> None:
        self._store = store

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def watch_roots(self) -> list[WatchRoot]:
        # agent-*.json: the metas and the isFork side files, which the archive copies (P1-06).
        return [WatchRoot(self._store.claude_dir / "projects", ("*.jsonl", "agent-*.json"), create=True)]

    def discover(self) -> list[Path]:
        # Issue #96: each agent transcript is its own indexed source.
        return [*self._store._discover_claude_code(), *self._store._cc_agent_files()]

    def list_rows(self, *, full_content: bool, include_phantom: bool) -> list[dict[str, Any]]:
        return self._store._get_claude_code_conversations(
            full_content=full_content, include_phantom=include_phantom
        )

    def find(self, uuid: str) -> tuple[dict[str, Any], Path] | None:
        return self._store._find_claude_code(uuid)

    def load_for_index(self, path: Path) -> dict[str, Any] | None:
        from backend.cc_subagents import owner_of, read_agent_conversation

        # An agent file (an internal run too) is never read as a session (§9 H4).
        if path.name.startswith("agent-"):
            owner = owner_of(path, self._store._cc_archive_roots())
            conv = read_agent_conversation(*owner, cached=False) if owner else None
            if conv is not None and owner[1].is_internal:
                conv["internal_kind"] = owner[1].internal_kind
            return conv
        return self._store._load_claude_code_for_index(path)

    def archive_sync(self, ctx: SyncContext) -> SyncReport | None:
        """Copy the session and subagent files into ``machines/<id>/claude-code/projects``.

        Subagent files: every layout, internal runs, journals, and side files (plan P1-06).
        """
        from backend.archive_sync import sync_machine_tree
        from backend.cc_jsonl_io import discover_jsonl_files
        from backend.cc_subagents import iter_archive_files

        claude_dir = self._store.claude_dir
        found: list[Path] = []

        def streams() -> list[Path]:
            found[:] = iter_archive_files(claude_dir)
            return [*discover_jsonl_files(claude_dir), *(p for p in found if p.suffix == ".jsonl")]

        def side_files(_files: list[Path]) -> list[Path]:
            # Claude Code's own small JSON files next to an agent: the meta, the isFork files.
            return [p for p in found if p.suffix == ".json"]

        return sync_machine_tree(
            ctx, data_dir=self._store.data_dir, part="claude-code", label="Claude Code",
            live_root=claude_dir / "projects", mirror="projects",
            streams=streams, side_files=side_files,
        )

    def branch_flag(self, data: dict[str, Any], chat_messages: list[dict[str, Any]]) -> bool:
        # Post-compact duplicate UUIDs poison the parent->children count,
        # and Claude Code has no edit-branch UI.
        return False
