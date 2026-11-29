"""D2 (issue #92): pairing. The trust fields of GET /api/machines, the
``PUT /api/machines/{machine_id}/trust`` route, and the CLI.

Contract: ``_orchestration/D2-SIGNING.md`` S4.

- ``GET /api/machines`` gains ``this_fingerprint`` and, per machine,
  ``fingerprint``, ``require_key``, and ``key_changed`` (``{fingerprint, seen}``
  or null). The first call makes this machine's key (S1).
- ``PUT /api/machines/{id}/trust`` with ``{"require", "fingerprint"}`` follows
  the ``POST /api/shutdown`` rules (the header
  ``X-Claude-Explorer-Action: machines`` and the Origin check, 403), the
  corrupt-config gate (503), and no cloud-sync gate. A fingerprint that
  differs from the key it would accept gives 409.
- ``claude-explorer machine fingerprint`` and
  ``claude-explorer machine trust <id> --fingerprint <fp> [--require | --no-require]``.

Some tests failed on the code before D2 (they pin the new rules); the
others pin what D2 must keep. Synthetic data and tmp homes only.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.tests._machines_env import World, make_world, tree
from backend.tests.test_machine_signing import (
    B_LABEL,
    FP_RE,
    KEY_FILE,
    TRUST_FILE,
    _b_third_session,
    _b_two_sessions,
    _copies,
    _export,
    fingerprint_of,
    foreign_key,
    fp_of,
    key_path,
    plant_key,
    raw_public,
    trust,
)

H = {"X-Claude-Explorer-Action": "machines"}
EVIL = {**H, "Origin": "https://evil.example.com"}
OTHER_ID = "d2ffffff-0000-4000-8000-00000000000c"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


def _client(m: Any) -> TestClient:
    from backend.main import app

    m.activate()
    return TestClient(app)


def _row(body: dict[str, Any], mid: str) -> dict[str, Any]:
    [row] = [r for r in body["machines"] if r["machine_id"] == mid]
    return row


def _a_knows_b(world: World) -> str:
    """A imports one signed bundle of B; returns B's fingerprint."""
    _b_two_sessions(world)
    world.a.import_(_export(world, "b1.cebundle"))
    return fp_of(world.b)


def _put_trust(
    world: World, fingerprint: str, require: bool = True, headers: dict[str, str] = H
) -> Any:
    return _client(world.a).put(
        f"/api/machines/{world.b.machine_id}/trust",
        json={"require": require, "fingerprint": fingerprint},
        headers=headers,
    )


def _trust_bytes(m: Any) -> bytes | None:
    path = m.explorer_home / TRUST_FILE
    return path.read_bytes() if path.exists() else None


# ---------------------------------------------------------------------------
# GET /api/machines
# ---------------------------------------------------------------------------


def test_get_machines_makes_the_key_and_shows_this_fingerprint(world: World) -> None:
    world.a.ensure_id()
    assert not key_path(world.a).exists()

    r = _client(world.a).get("/api/machines")

    assert r.status_code == 200, r.text
    assert key_path(world.a).is_file()
    assert FP_RE.fullmatch(r.json()["this_fingerprint"])
    assert r.json()["this_fingerprint"] == fp_of(world.a)


def test_get_machines_shows_the_recorded_key_of_another_machine(world: World) -> None:
    fp = _a_knows_b(world)

    r = _client(world.a).get("/api/machines")

    row = _row(r.json(), world.b.machine_id)
    assert row["fingerprint"] == fp
    assert row["require_key"] is False
    assert row["key_changed"] is None


def test_a_machine_without_signed_data_has_no_fingerprint(world: World) -> None:
    from backend.archive_sync import write_machine_marker

    world.a.ensure_id()
    write_machine_marker(
        world.a.data_dir / "machines" / OTHER_ID, OTHER_ID, "Old laptop"
    )

    r = _client(world.a).get("/api/machines")

    row = _row(r.json(), OTHER_ID)
    assert row["fingerprint"] is None
    assert row["require_key"] is False
    assert row["key_changed"] is None


def test_get_machines_shows_a_changed_key_until_the_user_pairs_again(
    world: World,
) -> None:
    old = _a_knows_b(world)
    impostor = foreign_key()
    plant_key(world.b, impostor)
    new = fingerprint_of(raw_public(impostor))
    _b_third_session(world)
    world.a.import_(_export(world, "b2.cebundle"))

    row = _row(_client(world.a).get("/api/machines").json(), world.b.machine_id)

    assert row["fingerprint"] == new
    assert row["key_changed"]["fingerprint"] == old
    assert row["key_changed"]["seen"]

    r = _put_trust(world, new, require=False)

    assert r.status_code == 200, r.text
    row = _row(_client(world.a).get("/api/machines").json(), world.b.machine_id)
    assert row["fingerprint"] == new
    assert row["key_changed"] is None
    assert trust(world.a)[world.b.machine_id]["changed"] is None


# ---------------------------------------------------------------------------
# PUT /api/machines/{id}/trust
# ---------------------------------------------------------------------------


def test_put_trust_with_the_shown_fingerprint_saves_require(world: World) -> None:
    fp = _a_knows_b(world)

    on = _put_trust(world, fp, require=True)

    assert on.status_code == 200, on.text
    assert trust(world.a)[world.b.machine_id]["require"] is True
    assert trust(world.a)[world.b.machine_id]["fingerprint"] == fp
    row = _row(_client(world.a).get("/api/machines").json(), world.b.machine_id)
    assert row["require_key"] is True

    off = _put_trust(world, fp, require=False)

    assert off.status_code == 200, off.text
    assert trust(world.a)[world.b.machine_id]["require"] is False


def test_put_trust_with_another_fingerprint_is_409(world: World) -> None:
    _a_knows_b(world)
    before = _trust_bytes(world.a)
    assert before is not None
    stale = fingerprint_of(raw_public(foreign_key()))

    r = _put_trust(world, stale, require=True)

    assert r.status_code == 409, r.text
    assert _trust_bytes(world.a) == before


@pytest.mark.parametrize("case", ["no_header", "wrong_header", "foreign_origin"])
def test_put_trust_is_refused_without_the_header_or_from_a_foreign_origin(
    world: World, case: str
) -> None:
    fp = _a_knows_b(world)
    before = tree(world.a.explorer_home)
    headers = {
        "no_header": {},
        "wrong_header": {"X-Claude-Explorer-Action": "shutdown"},
        "foreign_origin": EVIL,
    }[case]

    r = _put_trust(world, fp, headers=headers)

    assert r.status_code == 403, r.text
    assert tree(world.a.explorer_home) == before


def test_put_trust_is_503_while_the_config_is_corrupt(world: World) -> None:
    fp = _a_knows_b(world)
    world.a.write_corrupt_config()
    before = _trust_bytes(world.a)

    r = _put_trust(world, fp)

    assert r.status_code == 503, r.text
    assert _trust_bytes(world.a) == before


def test_put_trust_works_while_the_data_folder_cloud_gate_is_closed(
    world: World,
) -> None:
    # The trust file is not in data_dir, so the cloud-sync gate does not apply.
    from backend.tests._machines_env import Machine

    d = Machine(
        "d", world.tmp / "machine-d", world.a.mp, world.tmp / "machine-d" / "codex"
    )
    (d.home / "Dropbox").mkdir()
    d.data_dir = d.home / "Dropbox" / "explorer" / "conversations"
    d.data_dir.mkdir(parents=True)
    raw = raw_public(foreign_key())
    fp = fingerprint_of(raw)
    d.explorer_home.mkdir(parents=True, exist_ok=True)
    (d.explorer_home / TRUST_FILE).write_text(
        json.dumps(
            {
                OTHER_ID: {
                    "fingerprint": fp,
                    # A real key: the reader treats a record with a bad key as no record.
                    "public_key": base64.b64encode(raw).decode("ascii"),
                    "first_seen": "2026-11-29T10:00:00+00:00",
                    "require": False,
                    "changed": None,
                }
            }
        ),
        encoding="utf-8",
    )

    r = _client(d).put(
        f"/api/machines/{OTHER_ID}/trust",
        json={"require": True, "fingerprint": fp},
        headers=H,
    )

    assert r.status_code == 200, r.text
    assert trust(d)[OTHER_ID]["require"] is True


def test_pairing_after_a_refused_key_accepts_the_new_key_and_clears_changed(
    world: World,
) -> None:
    old = _a_knows_b(world)
    assert _put_trust(world, old, require=True).status_code == 200
    impostor = foreign_key()
    plant_key(world.b, impostor)
    new = fingerprint_of(raw_public(impostor))
    _b_third_session(world)
    dest = _export(world, "b2.cebundle")
    from backend import machines

    with pytest.raises(machines.BundleError):
        world.a.import_(dest)
    row = _row(_client(world.a).get("/api/machines").json(), world.b.machine_id)
    assert row["key_changed"]["fingerprint"] == new

    r = _put_trust(world, new, require=True)

    assert r.status_code == 200, r.text
    rec = trust(world.a)[world.b.machine_id]
    assert rec["fingerprint"] == new
    assert rec["require"] is True
    assert rec["changed"] is None
    result = world.a.import_(dest)
    assert result.fingerprint == new
    assert result.key_warning is None
    assert len(_copies(world, "d2d2d2d2-0000-4000-8000-000000000003")) == 1


# ---------------------------------------------------------------------------
# The CLI
# ---------------------------------------------------------------------------


def _cli(m: Any, *args: str) -> Any:
    from click.testing import CliRunner

    from cli.main import main

    m.activate()
    return CliRunner().invoke(main, ["machine", *args])


def test_cli_machine_fingerprint_prints_this_machines_fingerprint(world: World) -> None:
    _b_two_sessions(world)
    _export(world)

    result = _cli(world.b, "fingerprint")

    assert result.exit_code == 0, result.output
    assert fp_of(world.b) in result.output
    assert world.b.explorer_home.joinpath(KEY_FILE).is_file()
    assert "PRIVATE KEY" not in result.output


def test_cli_machine_trust_sets_and_clears_require(world: World) -> None:
    fp = _a_knows_b(world)
    mid = world.b.machine_id

    on = _cli(world.a, "trust", mid, "--fingerprint", fp, "--require")

    assert on.exit_code == 0, on.output
    assert trust(world.a)[mid]["require"] is True

    off = _cli(world.a, "trust", mid, "--fingerprint", fp, "--no-require")

    assert off.exit_code == 0, off.output
    assert trust(world.a)[mid]["require"] is False


def test_cli_machine_trust_refuses_another_fingerprint(world: World) -> None:
    _a_knows_b(world)
    before = _trust_bytes(world.a)
    stale = fingerprint_of(raw_public(foreign_key()))

    result = _cli(
        world.a, "trust", world.b.machine_id, "--fingerprint", stale, "--require"
    )

    assert result.exit_code != 0
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert _trust_bytes(world.a) == before


def test_cli_machine_trust_refuses_a_corrupt_config(world: World) -> None:
    fp = _a_knows_b(world)
    world.a.write_corrupt_config()
    before = _trust_bytes(world.a)

    result = _cli(
        world.a, "trust", world.b.machine_id, "--fingerprint", fp, "--require"
    )

    assert result.exit_code == 1, result.output
    assert _trust_bytes(world.a) == before


def test_the_label_in_the_warning_is_the_machines_label(world: World) -> None:
    # A guard for the warning tests: B's label reaches A's archive.
    _b_two_sessions(world)
    world.a.import_(_export(world, "b1.cebundle"))

    assert (
        _row(_client(world.a).get("/api/machines").json(), world.b.machine_id)["label"]
        == B_LABEL
    )
