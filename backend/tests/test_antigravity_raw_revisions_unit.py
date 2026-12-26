"""#170 G8c: the coder's unit tests. The copier keeps the old bytes of ``raw/<id>.pb``.

Before a changed source replaces the copy, the old bytes go to
``<home_key>/.sync/raw/<id>.rev-<n>.pb``, which no reader lists and no bundle
carries. Synthetic homes only.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend import machines
from backend.antigravity import copier
from backend.antigravity.copier import sync_home
from backend.archive_sync import SyncReport, home_key
from backend.sources.antigravity import ARCHIVE_DIR
from backend.tests import antigravity_fake as af

CONV = af.RAW_ONLY


@pytest.fixture
def ide(tmp_path: Path) -> Path:
    home = tmp_path / "gemini" / "antigravity-ide"
    home.mkdir(parents=True)
    af.write_raw_cases(home)
    return home


@pytest.fixture
def archive(tmp_path: Path, ide: Path) -> Path:
    return tmp_path / "data" / ARCHIVE_DIR / home_key(ide)


def run(home: Path, archive: Path) -> SyncReport:
    report = SyncReport()
    sync_home(home, archive, report)
    assert not report.warnings
    return report


def revisions(archive: Path) -> dict[str, bytes]:
    side = archive / copier.SIDE_DIR / copier.RAW_DIR
    return {p.name: p.read_bytes() for p in sorted(side.glob("*"))} if side.is_dir() else {}


def source(ide: Path) -> Path:
    return ide / "conversations" / f"{CONV}.pb"


def test_each_change_keeps_the_old_bytes_once(ide: Path, archive: Path) -> None:
    run(ide, archive)
    assert revisions(archive) == {}
    second, third = af.raw_pb("second"), af.raw_pb("third")
    source(ide).write_bytes(second)
    stamp = 1_700_000_000_000_000_000
    os.utime(source(ide), ns=(stamp, stamp))
    run(ide, archive)
    copy = archive / copier.RAW_DIR / f"{CONV}.pb"
    assert copy.read_bytes() == second and copy.stat().st_mtime_ns == stamp
    assert revisions(archive) == {f"{CONV}.rev-1.pb": af.RAW_PB}
    assert not run(ide, archive).wrote_any  # the same bytes: no new revision
    source(ide).write_bytes(third)
    run(ide, archive)
    source(ide).write_bytes(af.RAW_PB)  # back to bytes a revision holds already
    run(ide, archive)
    assert revisions(archive) == {f"{CONV}.rev-1.pb": af.RAW_PB, f"{CONV}.rev-2.pb": second,
                                  f"{CONV}.rev-3.pb": third}
    assert copy.read_bytes() == af.RAW_PB


def test_a_cut_source_keeps_the_longer_bytes_and_a_gone_one_changes_nothing(ide: Path, archive: Path) -> None:
    run(ide, archive)
    source(ide).write_bytes(af.RAW_PB[:10])
    run(ide, archive)
    assert revisions(archive) == {f"{CONV}.rev-1.pb": af.RAW_PB}
    for gone in (lambda: source(ide).write_bytes(b""), lambda: source(ide).unlink()):
        gone()
        assert not run(ide, archive).wrote_any
        assert (archive / copier.RAW_DIR / f"{CONV}.pb").read_bytes() == af.RAW_PB[:10]
        assert revisions(archive) == {f"{CONV}.rev-1.pb": af.RAW_PB}


def test_the_revisions_never_leave_the_machine(ide: Path, archive: Path) -> None:
    run(ide, archive)
    source(ide).write_bytes(b"newer bytes")
    run(ide, archive)
    assert revisions(archive)
    paths = [p for s in machines._antigravity_sessions(archive.parent.parent) for p, _ in s.files]
    assert f"{ARCHIVE_DIR}/{archive.name}/{copier.RAW_DIR}/{CONV}.pb" in paths
    assert not [p for p in paths if "/.sync/" in p or ".rev-" in p]
    assert not machines.valid_relpath(f"{ARCHIVE_DIR}/{archive.name}/.sync/raw/{CONV}.rev-1.pb")
