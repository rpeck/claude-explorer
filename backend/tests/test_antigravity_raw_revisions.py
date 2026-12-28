"""#170 G8c: the copier keeps the old bytes of this machine's own raw ``.pb`` copies.

G8b copies an older IDE's ``conversations/<id>.pb`` to
``antigravity/<home_key>/raw/<id>.pb`` and overwrites the copy when the source
changes, so the old bytes were lost (guiding principle 2). The G8c brief:

- Before the copier replaces ``raw/<id>.pb``, the old bytes go to a revision
  ``<id>.rev-<n>.pb`` (``n`` from 1 up) in a side folder that no reader lists,
  for example ``<home_key>/.sync/raw/``. The same bytes never make a second
  revision; a source that is gone or empty changes nothing.
- The copy keeps the source's modification time.
- The list and search still show one row with the notice; no revision is a row.
- A bundle and a shared-folder push carry ``raw/<id>.pb`` but no revision.

The brief does not fix the side folder, so :func:`revisions` finds a revision
by its name ``<id>.rev-<n>.pb`` anywhere under the home's archive except
``raw/`` itself. Synthetic data only (``antigravity_fake``).
"""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

from backend.sources.antigravity import UNREADABLE
from backend.tests import antigravity_fake as af
from backend.tests._machines_env import (
    World,
    bundle_manifest,
    fs_rglob,
    make_world,
    tree,
)
from backend.tests.test_antigravity_machines_raw import (
    RAW_CASES,
    _a_raw,
    _bundle,
    _copy,
    _exists,
    _key,
    _raw_rel,
    _read,
    _rows,
    _shared_sync,
)

OLD = af.RAW_PB
NEW = af.raw_pb("newerpbbytes8c")
THIRD = af.raw_pb("thirdpbbytes8c")
REV_RE = re.compile(r"(?P<id>.+)\.rev-(?P<n>[1-9][0-9]*)\.pb")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _home(world: World) -> Path:
    """B's CLI home with the G8b raw cases (``RAW_WITH_ROW``, ``RAW_ONLY``)."""
    home = af.build_antigravity_home(world.b.root / "gemini", "cli")
    af.write_raw_cases(home)
    return home


def _archive(world: World, home: Path) -> Path:
    return world.b.data_dir / "antigravity" / _key(home)


def _copy_path(world: World, home: Path, conv: str = af.RAW_ONLY) -> Path:
    return world.b.data_dir / _raw_rel(home, conv)


def _source(home: Path, conv: str = af.RAW_ONLY) -> Path:
    return home / "conversations" / f"{conv}.pb"


def _change(world: World, home: Path, data: bytes, conv: str = af.RAW_ONLY) -> None:
    """Write ``data`` as the source ``.pb`` and run one copier pass."""
    af.write_raw_conversation(home, conv, data)
    _copy(world.b, home)


def revisions(archive: Path, conv: str = af.RAW_ONLY) -> dict[int, bytes]:
    """``n -> bytes`` of every ``<conv>.rev-<n>.pb`` under ``archive``, except in ``raw/`` itself."""
    from backend.long_paths import fs_path

    raw = fs_path(archive / "raw")
    out: dict[int, bytes] = {}
    for path in fs_rglob(archive, f"{conv}.rev-*.pb"):
        m = REV_RE.fullmatch(path.name)
        if m is None or m["id"] != conv or path.parent == raw:
            continue
        assert int(m["n"]) not in out, f"two revisions {m['n']} of {conv}"
        out[int(m["n"])] = path.read_bytes()
    return out


def _with_one_revision(world: World) -> Path:
    """B's home copied, then ``RAW_ONLY`` changed to ``NEW`` and copied again."""
    home = _home(world)
    _copy(world.b, home)
    _change(world, home, NEW)
    assert revisions(_archive(world, home)) == {1: OLD}, "the old bytes are not a revision"
    return home


# ---------------------------------------------------------------------------
# A guard on today's behavior (no coder code)
# ---------------------------------------------------------------------------


def test_the_first_copy_has_the_source_bytes_and_no_revision(world: World) -> None:
    home = _home(world)
    _copy(world.b, home)
    _copy(world.b, home)
    archive = _archive(world, home)
    for conv in RAW_CASES:
        assert _read(_copy_path(world, home, conv)) == OLD, conv
        assert revisions(archive, conv) == {}, conv


# ---------------------------------------------------------------------------
# The copier
# Before G8c: the copy is overwritten and no revision exists.
# ---------------------------------------------------------------------------


def test_a_changed_source_makes_rev_1_with_the_old_bytes(world: World) -> None:
    home = _home(world)
    _copy(world.b, home)
    af.write_raw_conversation(home, af.RAW_ONLY, NEW)
    when = 1_780_000_000_000_000_000
    os.utime(_source(home), ns=(when, when))
    _copy(world.b, home)

    copy = _copy_path(world, home)
    assert _read(copy) == NEW
    assert os.stat(copy).st_mtime_ns == when, "the copy keeps the source's modification time"
    archive = _archive(world, home)
    assert revisions(archive) == {1: OLD}
    assert revisions(archive, af.RAW_WITH_ROW) == {}, "an unchanged source makes no revision"
    assert sorted(p.name for p in (archive / "raw").iterdir()) == sorted(f"{c}.pb" for c in RAW_CASES), (
        "raw/ holds only the copies"
    )


def test_a_second_change_makes_rev_2_and_the_same_bytes_make_none(world: World) -> None:
    home = _with_one_revision(world)
    archive = _archive(world, home)
    _copy(world.b, home)  # the same bytes again
    assert revisions(archive) == {1: OLD}

    _change(world, home, THIRD)
    _copy(world.b, home)
    assert _read(_copy_path(world, home)) == THIRD
    assert revisions(archive) == {1: OLD, 2: NEW}

    # Back to bytes that a revision holds: THIRD becomes rev-3; NEW (rev-2) never twice.
    _change(world, home, NEW)
    _change(world, home, THIRD)
    _change(world, home, NEW)
    assert _read(_copy_path(world, home)) == NEW
    assert revisions(archive) == {1: OLD, 2: NEW, 3: THIRD}


def test_a_truncated_source_keeps_the_longer_bytes_as_a_revision(world: World) -> None:
    home = _home(world)
    _copy(world.b, home)
    short = OLD[: len(OLD) // 2]
    _change(world, home, short)

    assert _read(_copy_path(world, home)) == short
    assert revisions(_archive(world, home)) == {1: OLD}


@pytest.mark.parametrize("how", ["gone", "empty"], ids=["gone", "empty"])
def test_a_source_that_is_gone_or_empty_changes_nothing(world: World, how: str) -> None:
    home = _with_one_revision(world)
    archive = _archive(world, home)
    before = tree(archive)
    if how == "gone":
        _source(home).unlink()
    else:
        _source(home).write_bytes(b"")
    _copy(world.b, home)
    _copy(world.b, home)

    assert tree(archive) == before
    assert _read(_copy_path(world, home)) == NEW
    assert revisions(archive) == {1: OLD}


# ---------------------------------------------------------------------------
# The list and search
# Before G8c: no revision exists (the precondition fails).
# ---------------------------------------------------------------------------


def test_the_list_and_search_show_one_row_with_the_notice_and_no_revision(world: World) -> None:
    home = _with_one_revision(world)
    _change(world, home, THIRD)
    assert len(revisions(_archive(world, home))) == 2

    rows = _rows(world.b)
    assert set(RAW_CASES) <= set(rows)  # Machine.rows refuses a duplicate row
    assert [u for u in rows if "rev" in u] == [], "a revision is a row"
    for conv in RAW_CASES:
        assert UNREADABLE in rows[conv].notices, (conv, rows[conv].notices)
        assert rows[conv].human_message_count == 0, conv
    assert rows[af.RAW_ONLY].name == f"Antigravity conversation {af.RAW_ONLY[:8]}"
    assert not [r for r in world.b.store().list_conversations(show_archived=True) if ".rev-" in r.uuid]

    text = world.b.detail_text(af.RAW_ONLY)
    for word in (af.RAW_WORD, "newerpbbytes8c", "thirdpbbytes8c"):
        assert word not in text, word
        assert world.b.hits(word) == set(), word  # neither the copy nor a revision is indexed


# ---------------------------------------------------------------------------
# The revisions do not leave the machine
# Before G8c: no revision exists (the precondition fails).
# ---------------------------------------------------------------------------


def _no_revision_in(paths: Iterable[str]) -> list[str]:
    """The paths that are a ``.pb`` revision or lie in a ``.sync`` side folder."""
    return [p for p in paths if (".rev-" in p and p.endswith(".pb")) or "/.sync/" in f"/{p}"]


def test_a_bundle_carries_the_raw_copy_but_no_revision(world: World) -> None:
    home = _with_one_revision(world)
    world.b.write_rules(mode="export", allow=[{}])

    dest = _bundle(world, "g8c.cebundle")
    paths = [f["path"] for f in bundle_manifest(dest)[1]["files"]]
    assert _raw_rel(home, af.RAW_ONLY) in paths
    assert _no_revision_in(paths) == []
    assert _no_revision_in(f.path for f in world.b.preview().files) == []

    world.a.import_(dest)
    assert _read(_a_raw(world, home, af.RAW_ONLY)) == NEW
    foreign = world.a.foreign(world.b.machine_id)
    assert [p for p in tree(foreign) if p.endswith(".pb") and ".rev-" in p] == [], "B's revision is not on A"


def test_a_push_carries_the_raw_copy_but_no_revision(world: World) -> None:
    home = _with_one_revision(world)
    world.b.write_rules(mode="export", allow=[{}])
    world.b.write_config(shared_archive_dir=str(world.shared))

    _shared_sync(world.b)

    b_folder = world.shared / "machines" / world.b.machine_id
    assert _exists(b_folder / _raw_rel(home, af.RAW_ONLY))
    assert _read(b_folder / _raw_rel(home, af.RAW_ONLY)) == NEW
    assert _no_revision_in(tree(world.shared)) == []
    signed = json.loads(base64.b64decode(json.loads(_read(b_folder / "signed-manifest.json"))["manifest"]))
    listed = [f["path"] for f in signed["files"]]
    assert _raw_rel(home, af.RAW_ONLY) in listed
    assert _no_revision_in(listed) == []
