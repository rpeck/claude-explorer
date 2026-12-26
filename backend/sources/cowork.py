"""Cowork: local sessions of Claude Desktop, and remote tasks that the fetcher saves."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from .base import SourceDescriptor, SyncContext, SyncReport, WatchRoot

if TYPE_CHECKING:
    from backend.store import ConversationStore

DESCRIPTOR = SourceDescriptor(
    id="CLAUDE_COWORK",
    label="Claude Cowork",
    short_label="Cowork",
    chronological=True,
    has_projects=False,
    has_archive_state=True,
    # Remote tasks carry the workspace of their fetch.
    has_organizations=True,
    refetchable=False,
    messages_change_in_place=False,
    machine_folder="cowork",
)


class CoworkAdapter:
    def __init__(self, store: ConversationStore) -> None:
        self._store = store

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def watch_roots(self) -> list[WatchRoot]:
        # The local root only: the remote archive changes through the fetch.
        # The sidecar (``local_<id>.json``, a sibling of the session folder)
        # holds the title and the archive state. An inner agent transcript is
        # its own index entry (issue #46).
        return [WatchRoot(self._store.cowork_root, ("audit.jsonl", "local_*.json", "agent-*.jsonl"), create=True)]

    def discover(self) -> list[Path]:
        return self._store._discover_cowork()

    def list_rows(self, *, full_content: bool, include_phantom: bool) -> list[dict[str, Any]]:
        return self._store._cowork_rows(full_content)

    def find(self, uuid: str) -> tuple[dict[str, Any], Path] | None:
        return self._store._find_cowork(uuid)

    def load_for_index(self, path: Path) -> dict[str, Any] | None:
        copies = self._store._cowork_copies(path.parent) if path.name == "audit.jsonl" else []
        return self._store._load_cowork_for_index(path, *copies)

    def archive_sync(self, ctx: SyncContext) -> SyncReport | None:
        """Copy the local sessions into ``machines/<id>/cowork``; remote tasks are
        already in the archive (``cowork-remote``).

        Each session's inner Claude Code transcripts (sessions, agents, internal
        runs) and the agents' metas come too (issue #46), each contained in its project.
        """
        from backend.archive_sync import sync_machine_tree
        from backend.cc_subagents import _real_path_in
        from backend.cowork_reader import iter_cowork_session_dirs
        from backend.cowork_subagents import inner_transcript_files
        from backend.long_paths import fs_path

        root = self._store.cowork_root

        def streams() -> list[Path]:
            out: list[Path] = []
            for d in iter_cowork_session_dirs(root):
                if fs_path(d / "audit.jsonl").is_file():
                    out.append(d / "audit.jsonl")
                out.extend(inner_transcript_files(d))
            return out

        def side_files(files: list[Path]) -> list[Path]:
            sidecars = [a.parent.with_suffix(".json") for a in files if a.name == "audit.jsonl"]
            # A meta that resolves outside its folder is never copied (containment).
            metas = [m for p in files if p.name.startswith("agent-")
                     for m in [p.with_suffix(".meta.json")] if _real_path_in(m, m.parent)]
            # fs_path: an inner meta path often passes MAX_PATH on Windows.
            return [s for s in (*sidecars, *metas) if fs_path(s).is_file()]

        return sync_machine_tree(
            ctx, data_dir=self._store.data_dir, part="cowork", label="Cowork",
            live_root=root, mirror=None, streams=streams, side_files=side_files,
        )

    def branch_flag(self, data: dict[str, Any], chat_messages: list[dict[str, Any]]) -> bool:
        # A Cowork session is one chronological stream: its messages have no
        # parent links, so a parent->children count reads every row as branched.
        return False
