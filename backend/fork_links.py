"""Fork and continuation links of Claude Code and Codex conversations (issue #46, P1-27).

Plan ``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-27, §8.2,
§10; the audit ``PLANS/contracts/46-phase1/audit.md`` §2.2 and §3. Exact
evidence only, never time, title, or position:

- **Claude Code fork:** ``/branch`` writes ``forkedFrom: {sessionId,
  messageUuid}`` on every copied record. The source is that ``sessionId``
  (all copied records must agree); the fork point is the ``messageUuid`` of
  the last record that carries one.
- **Claude Code continuation:** a ``{type: "continued-in", sessionId,
  timestamp, continuedInSessionId}`` record (the last one wins).
- **Codex fork:** ``forked_from_id`` with no spawn evidence, as
  :func:`backend.codex.subagents.subagent_parent` classifies it (§10 H5).
  Codex has no continuation record.

Each conversation gives one :class:`LinkEvidence` (from its own file or list
row). A :class:`LinkIndex` over a set of them answers both directions, so a
detail needs no scan of the sessions once the evidence is cached.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import orjson

from .long_paths import fs_path, glob
from .models import (
    ConversationLink,
    SubagentEdge,
    SubagentGraph,
    SubagentNode,
    TranscriptLocator,
)

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
#: Bump when :func:`read_cc_evidence` changes: cached evidence of other code is never used.
_EVIDENCE_VERSION = "1"
_CACHE_KIND = "fork_links"

TitleOf = Callable[[str], "str | None"]


@dataclass(frozen=True)
class LinkEvidence:
    """What one conversation's own file says about its links."""

    uuid: str
    #: The conversation this one was forked from.
    fork_of: str | None = None
    #: The fork point in the source (a source message uuid), when known.
    fork_point: str | None = None
    #: This conversation's own copy of the fork point, when known.
    fork_start: str | None = None
    #: The conversation that this one's ``continued-in`` record names.
    continued_in: str | None = None
    #: For the order of a source's forks (oldest first).
    created_at: str | None = None


def _uuid(value: Any, own: str) -> str | None:
    return value if isinstance(value, str) and _UUID_RE.fullmatch(value) and value != own else None


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def read_cc_evidence(path: Path) -> LinkEvidence:
    """The links of one Claude Code session file ``<project>/<uuid>.jsonl``.

    Parses only the first dated row and the rows whose bytes name
    ``forkedFrom`` or ``continued-in``. An unreadable file has no links.
    """
    def rows() -> Iterator[dict[str, Any]]:
        dated = False
        with open(fs_path(path), "rb") as f:
            for line in f:
                if dated and b'"forkedFrom"' not in line and b'"continued-in"' not in line:
                    continue
                try:
                    row = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    dated = dated or _str(row.get("timestamp")) is not None
                    yield row

    try:
        return _evidence_of(path.stem, rows())
    except OSError:
        return LinkEvidence(path.stem)


def _evidence_of(own: str, rows: Iterable[dict[str, Any]]) -> LinkEvidence:
    sources: set[Any] = set()
    point = start = target = created = None
    for row in rows:
        if created is None:
            created = _str(row.get("timestamp"))
        fork = row.get("forkedFrom")
        if isinstance(fork, dict):
            sources.add(fork.get("sessionId"))
            point, start = _str(fork.get("messageUuid")), _str(row.get("uuid"))
        if row.get("type") == "continued-in":
            target = _uuid(row.get("continuedInSessionId"), own) or target
    # Copied records that name two sources are not exact evidence of either.
    source = _uuid(next(iter(sources)), own) if len(sources) == 1 else None
    return LinkEvidence(own, fork_of=source, fork_point=point if source else None,
                        fork_start=start if source else None, continued_in=target, created_at=created)


def cc_evidence(paths: Iterable[Path]) -> list[LinkEvidence]:
    """:func:`read_cc_evidence` of each session file, cached per file in ``summary_cache``.

    The stamp is the file's ``(inode, mtime_ns, size)``, so a changed file is read again.
    """
    from . import cc_subagents  # the summary-cache accessor and the fingerprint

    paths = [p for p in paths if _UUID_RE.fullmatch(p.stem)]
    cache = cc_subagents._cache()
    stamps = {str(p): f"{_EVIDENCE_VERSION}:{cc_subagents._fingerprint(p)}" for p in paths}
    hits = cache.get_entries(_CACHE_KIND, list(stamps)) if cache is not None else {}
    out, fresh = [], {}
    for p in paths:
        hit = hits.get(str(p))
        if hit is not None and hit[0] == stamps[str(p)]:
            out.append(LinkEvidence(**orjson.loads(hit[1])))
            continue
        evidence = read_cc_evidence(p)
        out.append(evidence)
        fresh[str(p)] = (stamps[str(p)], orjson.dumps(asdict(evidence)))
    if cache is not None:
        cache.put_entries(_CACHE_KIND, fresh)
    return out


def keep_evidence(path: Path, fp: tuple[int, int, int], rows: Iterable[dict[str, Any]]) -> None:
    """Cache the evidence of a session file from its rows, just read. ``fp``: its fingerprint before the read."""
    from . import cc_subagents

    cache = cc_subagents._cache()
    if cache is None or not _UUID_RE.fullmatch(path.stem):
        return
    stamp = f"{_EVIDENCE_VERSION}:{fp}"
    hit = cache.get_entries(_CACHE_KIND, [str(path)]).get(str(path))
    if hit is None or hit[0] != stamp:
        cache.put_entries(_CACHE_KIND, {str(path): (stamp, orjson.dumps(asdict(_evidence_of(path.stem, rows))))})


def project_evidence(session_file: Path) -> list[LinkEvidence]:
    """The evidence of every session file in ``session_file``'s project folder.

    shortcut: only this folder (``/branch`` and ``continued-in`` keep the
    cwd, so their sessions land here); a link to an archive copy in another
    folder is missed, never wrong. P1-29 can pass a whole-archive index.
    """
    return cc_evidence(glob(session_file.parent, "*.jsonl"))


def codex_evidence(row: dict[str, Any]) -> LinkEvidence | None:
    """The links of a Codex list row (``subagent_parent``/``subagent_kind`` from P1-09)."""
    from .codex.subagents import FORK

    own = row.get("uuid")
    if not isinstance(own, str) or not own:
        return None
    fork_of = _uuid(row.get("subagent_parent"), own) if row.get("subagent_kind") == FORK else None
    return LinkEvidence(own, fork_of=fork_of, created_at=_str(row.get("created_at")))


class LinkIndex:
    """Both directions of the links among a set of conversations.

    A link needs both ends in the set: a link that cannot open is not shown.
    """

    def __init__(self, evidence: Iterable[LinkEvidence | None]) -> None:
        self._by_uuid = {e.uuid: e for e in evidence if e is not None}
        self._forks: dict[str, list[LinkEvidence]] = {}
        self._continued_from: dict[str, str] = {}
        for e in sorted(self._by_uuid.values(), key=lambda e: (e.created_at or "", e.uuid)):
            if e.fork_of in self._by_uuid:
                self._forks.setdefault(e.fork_of, []).append(e)
            if e.continued_in in self._by_uuid:
                # shortcut: two sessions continued in one target keep the first; none seen yet.
                self._continued_from.setdefault(e.continued_in, e.uuid)

    def with_evidence(self, extra: Iterable[LinkEvidence | None]) -> LinkIndex:
        """A new index with ``extra`` added; ``extra`` wins for a uuid that both hold."""
        return LinkIndex([*self._by_uuid.values(), *extra])

    def fork_of(self, uuid: str) -> LinkEvidence | None:
        """This conversation's own evidence when it is a fork of a known source."""
        e = self._by_uuid.get(uuid)
        return e if e is not None and e.fork_of in self._by_uuid else None

    def forks(self, uuid: str) -> list[LinkEvidence]:
        """The evidence of each fork of ``uuid``, oldest first."""
        return self._forks.get(uuid, [])

    def continued_in(self, uuid: str) -> str | None:
        e = self._by_uuid.get(uuid)
        return e.continued_in if e is not None and e.continued_in in self._by_uuid else None

    def continued_from(self, uuid: str) -> str | None:
        return self._continued_from.get(uuid)

    def links(self, uuid: str, title_of: TitleOf | None = None) -> dict[str, Any]:
        """``fork_of``, ``forks``, ``continued_from``, ``continued_in`` of ``ConversationDetail``.

        Each link opens the other conversation at the fork point when it is
        known: the source's message for ``fork_of``, the fork's copy for ``forks``.
        """
        title = title_of or (lambda _u: None)
        fork = self.fork_of(uuid)
        before, after = self.continued_from(uuid), self.continued_in(uuid)
        return {
            "fork_of": ConversationLink(uuid=fork.fork_of, title=title(fork.fork_of), message_uuid=fork.fork_point)
            if fork is not None and fork.fork_of else None,
            "forks": [ConversationLink(uuid=e.uuid, title=title(e.uuid), message_uuid=e.fork_start)
                      for e in self.forks(uuid)],
            "continued_from": ConversationLink(uuid=before, title=title(before)) if before else None,
            "continued_in": ConversationLink(uuid=after, title=title(after)) if after else None,
        }


def add_link_nodes(graph: SubagentGraph, index: LinkIndex, owners: Iterable[str],
                   title_of: TitleOf | None = None) -> SubagentGraph:
    """Add a ``fork`` node and a ``forked`` edge for each fork of each owner, and a
    ``continued`` node and edge for its continuation. In place; returns ``graph``.

    ``owners``: the graph's conversations (the root; for Codex also each member thread).
    """
    title = title_of or (lambda _u: None)
    have = {graph.session_uuid, *(n.id for n in graph.agents)}

    def node(uuid: str, kind: str, start: str | None) -> bool:
        if uuid in have:
            return False
        have.add(uuid)
        graph.agents.append(SubagentNode(id=uuid, kind=kind, source=graph.source, title=title(uuid),
                                         locator=TranscriptLocator(session_uuid=uuid, message_uuid=start)))
        return True

    for owner in list(owners):
        for e in index.forks(owner):
            if node(e.uuid, "fork", e.fork_start):
                graph.edges.append(SubagentEdge(kind="forked", source=owner, target=e.uuid, message_uuid=e.fork_point))
        target = index.continued_in(owner)
        if target and node(target, "continued", None):
            graph.edges.append(SubagentEdge(kind="continued", source=owner, target=target))
    return graph
