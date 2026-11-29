"""R130 security (``_orchestration/R130-SECURITY.md``), the backend part: S2 to S4.

- **S2.** The shared-folder push never writes through a symbolic link: no
  path part from ``<shared>/machines/<own>`` down to the file may be a link,
  and the destination folder must resolve inside ``<shared>/machines/<own>``.
  A refused file gives a warning that names the link relative to the shared
  folder; the push goes on with the other files.
- **S3.** The PDF export reads only images from the image cache, with the
  same check as ``GET /api/cc-image``: the resolved path is inside the
  image-cache root and has an allowed image suffix. A path that fails the
  check shows as a missing image, and only a path that passes it falls back
  to the permanent cache.
- **S4.** Bundle import checks free space where it writes the decrypted
  file: the temp folder's volume before the decrypt, and on one volume the
  bundle total plus the temp file.

Some tests failed on the code before the fix (they pin the defects); the
others passed before it and pin what the fix must keep.

Synthetic data and ``tmp_path`` only. The symbolic-link tests skip where the
OS cannot make a link.
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.long_paths import display_path
from backend.tests._machines_env import World, make_world, tree
from backend.tests.test_export_pdf_images import (
    _FIXTURE_PIXELS,
    _FIXTURE_PIXELS_2,
    _FIXTURE_PNG,
    _FIXTURE_PNG_2,
    _extract_image_xobjects,
    _has_pypdf,
    _make_conversation,
)


def _can_symlink() -> bool:
    if sys.platform == "win32":
        return False
    probe = Path(tempfile.mkdtemp(prefix="r130-link-"))
    try:
        (probe / "link").symlink_to(probe / "target")
        return True
    except (OSError, NotImplementedError):
        return False
    finally:
        shutil.rmtree(probe, ignore_errors=True)


needs_symlinks = pytest.mark.skipif(
    not _can_symlink(), reason="this OS cannot make a symbolic link here"
)
needs_pypdf = pytest.mark.skipif(
    not _has_pypdf(), reason="pypdf required to inspect PDF streams"
)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    with make_world(tmp_path, monkeypatch) as w:
        yield w


# ---------------------------------------------------------------------------
# S2. The shared-folder push never writes through a symbolic link
# ---------------------------------------------------------------------------

S_ONE = "a2r130aa-0000-4000-8000-000000000001"
S_TWO = "a2r130aa-0000-4000-8000-000000000002"
SID_CW = "a2r130cc-2222-3333-4444-555566667771"


def _b_sessions(world: World) -> dict[str, Path]:
    """Two Claude Code sessions (two projects) and one Cowork session on B."""
    b = world.b
    one = b.cc_session(S_ONE, "r130oneword", cwd=b.cwd("Source", "personal", "one"))
    two = b.cc_session(S_TWO, "r130twoword", cwd=b.cwd("Source", "personal", "two"))
    b.cowork_session(SID_CW, "r130coworkword")
    return {"one": one, "two": two}


def _b_ready(world: World) -> str:
    """B with sessions, the export rules, and the shared folder; returns B's id."""
    b = world.b
    _b_sessions(world)
    b.sync()
    b.export_all()
    b.write_config(shared_archive_dir=str(world.shared))
    return b.ensure_id()


def _push(world: World) -> Any:
    from backend import machines

    report = machines.sync_shared_folder(world.b.settings(), "refresh", 10)
    assert report is not None
    return report


def _own(world: World, mid: str) -> Path:
    return world.shared / "machines" / mid


def _project(world: World, session: str) -> str:
    b = world.b
    cwd = b.cwd("Source", "personal", "one" if session == S_ONE else "two")
    return b.cc_file(session, cwd).parent.name


def _cowork_rel() -> str:
    return f"cowork/d_a2dep/o_a2org/local_{SID_CW}"


def _shared_names(world: World, mid: str) -> set[str]:
    return set(tree(_own(world, mid)))


def _link_named(report: Any, rel: str) -> list[str]:
    return [w for w in report.warnings if rel in w]


def test_s2_a_push_without_links_is_unchanged(world: World) -> None:
    mid = _b_ready(world)

    report = _push(world)

    names = _shared_names(world, mid)
    assert f"claude-code/projects/{_project(world, S_ONE)}/{S_ONE}.jsonl" in names
    assert f"claude-code/projects/{_project(world, S_TWO)}/{S_TWO}.jsonl" in names
    assert f"{_cowork_rel()}/audit.jsonl" in names
    assert f"{_cowork_rel()}.json" in names
    assert "machine.json" in names
    assert report.warnings == []


@needs_symlinks
@pytest.mark.parametrize("level", ["part", "projects", "project"])
def test_s2_a_folder_link_below_the_own_folder_is_never_written_through(
    world: World, level: str
) -> None:
    mid = _b_ready(world)
    own = _own(world, mid)
    rel = {
        "part": "claude-code",
        "projects": "claude-code/projects",
        "project": f"claude-code/projects/{_project(world, S_ONE)}",
    }[level]
    link = own / rel
    link.parent.mkdir(parents=True, exist_ok=True)
    outside = world.tmp / "outside-target"
    outside.mkdir()
    link.symlink_to(outside, target_is_directory=True)

    report = _push(world)

    assert list(outside.rglob("*")) == [], (
        "the push wrote or made folders through the link"
    )
    assert link.is_symlink(), "the link itself stays; the push only refuses it"
    assert _link_named(report, f"machines/{mid}/{rel}"), report.warnings
    # The push goes on with the files that are not under the link.
    names = _shared_names(world, mid)
    assert f"{_cowork_rel()}/audit.jsonl" in names
    if level == "project":
        assert f"claude-code/projects/{_project(world, S_TWO)}/{S_TWO}.jsonl" in names


@needs_symlinks
@pytest.mark.parametrize(
    "victim_exists", [True, False], ids=["existing-target", "dangling-link"]
)
def test_s2_a_link_at_the_destination_session_file_is_never_written_through(
    world: World, victim_exists: bool
) -> None:
    """Passes today: ``sync_stream`` refuses a session file that resolves outside its folder.

    The fix must keep that. The contract's warning "relative to the shared
    folder" is pinned by the folder-level test above; here a warning that
    names the file's path below the own folder is enough.
    """
    mid = _b_ready(world)
    own = _own(world, mid)
    rel = f"claude-code/projects/{_project(world, S_ONE)}/{S_ONE}.jsonl"
    link = own / rel
    link.parent.mkdir(parents=True)
    victim = world.tmp / "outside-victim" / "victim.jsonl"
    victim.parent.mkdir()
    if victim_exists:
        victim.write_bytes(b"victim bytes\n")
    link.symlink_to(victim)

    report = _push(world)

    if victim_exists:
        assert victim.read_bytes() == b"victim bytes\n"
        assert sorted(p.name for p in victim.parent.iterdir()) == ["victim.jsonl"]
    else:
        assert list(victim.parent.iterdir()) == []
    assert _link_named(report, rel), report.warnings
    names = _shared_names(world, mid)
    assert f"claude-code/projects/{_project(world, S_TWO)}/{S_TWO}.jsonl" in names
    assert f"{_cowork_rel()}/audit.jsonl" in names


@needs_symlinks
def test_s2_a_link_at_a_destination_sidecar_is_never_written_through(
    world: World,
) -> None:
    """The .json sidecar goes through an atomic replace; the link target must stay as it is."""
    mid = _b_ready(world)
    own = _own(world, mid)
    link = own / f"{_cowork_rel()}.json"
    link.parent.mkdir(parents=True)
    victim = world.tmp / "outside-victim" / "victim.json"
    victim.parent.mkdir()
    victim.write_bytes(b'{"victim": true}')
    link.symlink_to(victim)

    _push(world)

    assert victim.read_bytes() == b'{"victim": true}'
    assert sorted(p.name for p in victim.parent.iterdir()) == ["victim.json"]


@needs_symlinks
def test_s2_a_link_at_the_machine_marker_is_never_written_through(world: World) -> None:
    mid = _b_ready(world)
    own = _own(world, mid)
    own.mkdir(parents=True)
    victim = world.tmp / "outside-victim" / "victim.json"
    victim.parent.mkdir()
    victim.write_bytes(b'{"victim": true}')
    (own / "machine.json").symlink_to(victim)

    _push(world)

    assert victim.read_bytes() == b'{"victim": true}'
    assert sorted(p.name for p in victim.parent.iterdir()) == ["victim.json"]


@needs_symlinks
def test_s2_a_link_at_the_lock_file_creates_nothing_outside(world: World) -> None:
    mid = _b_ready(world)
    own = _own(world, mid)
    own.mkdir(parents=True)
    outside = world.tmp / "outside-lock"
    outside.mkdir()
    (own / ".sync.lock").symlink_to(outside / "made-by-the-push")

    _push(world)

    assert list(outside.iterdir()) == []


# ---------------------------------------------------------------------------
# S3. The PDF export reads only images from the image cache
# ---------------------------------------------------------------------------


@pytest.fixture
def pdf_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, Path]]:
    from backend.config import get_settings

    claude_dir = tmp_path / "claude"
    root = claude_dir / "image-cache"
    root.mkdir(parents=True)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("CLAUDE_DIR", str(claude_dir))
    monkeypatch.setenv("CLAUDE_EXPLORER_DATA_DIR", str(data_dir))
    get_settings.cache_clear()  # type: ignore[attr-defined]
    yield {"root": root, "outside": outside, "data_dir": data_dir}
    get_settings.cache_clear()  # type: ignore[attr-defined]


def _embedded(pdf_bytes: bytes, pixels: bytes) -> bool:
    """True when a 2x1 image stream of the PDF holds ``pixels``."""
    return any(
        img["width"] == 2
        and img["height"] == 1
        and (img["pixels"] == pixels or pixels in img["decompressed"])
        for img in _extract_image_xobjects(pdf_bytes)
    )


def _pdf_of_marker(path: str) -> bytes:
    from backend.export import create_pdf

    pdf = create_pdf(_make_conversation(f"Look: [Image: source: {path}]"))
    assert pdf.startswith(b"%PDF")
    return pdf


def _pdf_of_code_run_media(path: str) -> bytes:
    from backend.export import create_pdf
    from backend.models import CodeRun, ContentBlock

    url = "/api/cc-image?path=" + urllib.parse.quote(path, safe="")
    media = ContentBlock(type="image", source={"type": "url", "url": url})
    run = ContentBlock(
        type="code_run",
        id="r130",
        name="REPL",
        code_run=CodeRun(code="r130()", status="completed", media=[media]),
    )
    conv = _make_conversation("")
    conv.messages[0].text = ""
    conv.messages[0].content = [run]
    pdf = create_pdf(conv)
    assert pdf.startswith(b"%PDF")
    return pdf


def _permanent_copy(data_dir: Path, sess: str, n: str, payload: bytes) -> Path:
    from backend import cc_image_cache

    dest = cc_image_cache.cache_dir() / "conv-r130" / f"{sess}--{n}.abcd1234.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    return dest


@needs_pypdf
def test_s3_pdf_a_normal_image_inside_the_root_is_still_embedded(
    pdf_env: dict[str, Path],
) -> None:
    image = pdf_env["root"] / "sess-r130" / "1.png"
    image.parent.mkdir()
    image.write_bytes(_FIXTURE_PNG)

    assert _embedded(_pdf_of_marker(str(image)), _FIXTURE_PIXELS)


@needs_pypdf
def test_s3_pdf_an_image_found_through_the_permanent_cache_is_still_embedded(
    pdf_env: dict[str, Path],
) -> None:
    gone = pdf_env["root"] / "sess-r130" / "4.png"
    _permanent_copy(pdf_env["data_dir"], "sess-r130", "4", _FIXTURE_PNG_2)
    assert not gone.exists()

    assert _embedded(_pdf_of_marker(str(gone)), _FIXTURE_PIXELS_2)


@needs_pypdf
def test_s3_pdf_a_code_mode_image_inside_the_root_is_still_embedded(
    pdf_env: dict[str, Path],
) -> None:
    image = pdf_env["root"] / "sess-r130" / "2.png"
    image.parent.mkdir()
    image.write_bytes(_FIXTURE_PNG)

    assert _embedded(_pdf_of_code_run_media(str(image)), _FIXTURE_PIXELS)


@needs_pypdf
def test_s3_pdf_an_image_outside_the_cache_root_is_not_embedded(
    pdf_env: dict[str, Path],
) -> None:
    image = pdf_env["outside"] / "secret.png"
    image.write_bytes(_FIXTURE_PNG)

    assert not _embedded(_pdf_of_marker(str(image)), _FIXTURE_PIXELS)


@needs_pypdf
def test_s3_pdf_a_file_inside_the_root_without_an_image_suffix_is_not_embedded(
    pdf_env: dict[str, Path],
) -> None:
    # PNG bytes under a .txt name: only the suffix check keeps it out.
    note = pdf_env["root"] / "sess-r130" / "notes.txt"
    note.parent.mkdir()
    note.write_bytes(_FIXTURE_PNG)

    assert not _embedded(_pdf_of_marker(str(note)), _FIXTURE_PIXELS)


@needs_pypdf
def test_s3_pdf_a_dotdot_path_that_leaves_the_root_is_not_embedded(
    pdf_env: dict[str, Path],
) -> None:
    (pdf_env["root"] / "sess-r130").mkdir()
    (pdf_env["outside"] / "secret.png").write_bytes(_FIXTURE_PNG)
    sneaky = f"{pdf_env['root']}/sess-r130/../../../outside/secret.png"
    assert Path(sneaky).is_file()

    assert not _embedded(_pdf_of_marker(sneaky), _FIXTURE_PIXELS)


@needs_pypdf
def test_s3_pdf_a_code_mode_image_outside_the_root_is_not_embedded(
    pdf_env: dict[str, Path],
) -> None:
    image = pdf_env["outside"] / "secret.png"
    image.write_bytes(_FIXTURE_PNG)

    assert not _embedded(_pdf_of_code_run_media(str(image)), _FIXTURE_PIXELS)


@needs_pypdf
def test_s3_pdf_an_outside_path_never_falls_back_to_the_permanent_cache(
    pdf_env: dict[str, Path],
) -> None:
    # The route refuses this path before its fallback; the PDF must too.
    gone = pdf_env["outside"] / "sess-r130" / "5.png"
    _permanent_copy(pdf_env["data_dir"], "sess-r130", "5", _FIXTURE_PNG_2)
    assert not gone.exists()

    assert not _embedded(_pdf_of_marker(str(gone)), _FIXTURE_PIXELS_2)


def test_s3_the_export_image_lookup_refuses_paths_outside_the_cache(
    pdf_env: dict[str, Path],
) -> None:
    # The lookup itself needs no WeasyPrint, so this part of S3 also runs on
    # a runner without it (the PDF tests above skip there). Keep "pdf" out of
    # this test's name: the conftest auto-skip matches it in the node id.
    from backend.exporters.pdf import _resolve_cc_image_path

    image = pdf_env["root"] / "sess-r130" / "1.png"
    image.parent.mkdir()
    image.write_bytes(_FIXTURE_PNG)
    note = image.with_name("notes.txt")
    note.write_bytes(_FIXTURE_PNG)
    outside = pdf_env["outside"] / "secret.png"
    outside.write_bytes(_FIXTURE_PNG)

    assert _resolve_cc_image_path(str(image)) is not None
    assert _resolve_cc_image_path(str(note)) is None
    assert _resolve_cc_image_path(str(outside)) is None
    assert _resolve_cc_image_path(str(image.parent / ".." / ".." / ".." / "outside" / "secret.png")) is None


def test_s3_the_route_still_refuses_an_outside_path_and_a_bad_suffix(
    pdf_env: dict[str, Path],
) -> None:
    from fastapi.testclient import TestClient

    from backend.main import app

    (pdf_env["outside"] / "secret.png").write_bytes(_FIXTURE_PNG)
    note = pdf_env["root"] / "sess-r130" / "notes.txt"
    note.parent.mkdir()
    note.write_bytes(_FIXTURE_PNG)
    inside = pdf_env["root"] / "sess-r130" / "1.png"
    inside.write_bytes(_FIXTURE_PNG)
    client = TestClient(app)

    assert (
        client.get(
            "/api/cc-image", params={"path": str(pdf_env["outside"] / "secret.png")}
        ).status_code
        == 403
    )
    assert client.get("/api/cc-image", params={"path": str(note)}).status_code == 400
    ok = client.get("/api/cc-image", params={"path": str(inside)})
    assert ok.status_code == 200 and ok.content == _FIXTURE_PNG


def test_s3_the_bundle_export_takes_only_image_files_from_the_cache(tmp_path: Path) -> None:
    # The Markdown bundle export has its own check of an image marker path:
    # the same folder and suffix rule as the route and the PDF.
    from backend.exporters.bundle import _image_marker_path_is_safe

    root = tmp_path / "image-cache"
    (root / "sess").mkdir(parents=True)
    png = root / "sess" / "1.png"
    png.write_bytes(_FIXTURE_PNG)
    note = root / "sess" / "notes.txt"
    note.write_bytes(_FIXTURE_PNG)
    outside = tmp_path / "outside.png"
    outside.write_bytes(_FIXTURE_PNG)

    assert _image_marker_path_is_safe(png, root)
    assert not _image_marker_path_is_safe(note, root)
    assert not _image_marker_path_is_safe(outside, root)
    assert not _image_marker_path_is_safe(root / "sess" / ".." / ".." / "outside.png", root)


# ---------------------------------------------------------------------------
# S4. Bundle import checks free space where it writes the decrypted file
# ---------------------------------------------------------------------------

PASS = "synthetic r130 pass"
MARGIN = 1000
PLENTY = 1 << 50


def _encrypted_bundle(world: World) -> Path:
    b = world.b
    b.cc_session(S_ONE, "r130bundleword", cwd=b.cwd("Source", "personal", "one"))
    b.sync()
    b.export_all()
    dest = world.tmp / "b.cebundle"
    b.export(dest, passphrase=PASS)
    return dest


def _sizes(dest: Path) -> tuple[int, int, int]:
    """(encrypted file size, decrypted zip size, total of the manifest files)."""
    from backend import machines
    from backend.tests._machines_env import bundle_manifest

    plain = io.BytesIO()
    with open(dest, "rb") as fh:
        machines._decrypt(fh, plain, PASS)
    zpath = dest.with_suffix(".zip")
    zpath.write_bytes(plain.getvalue())
    _, manifest = bundle_manifest(zpath)
    zpath.unlink()
    return (
        dest.stat().st_size,
        len(plain.getvalue()),
        sum(f["bytes"] for f in manifest["files"]),
    )


class _Space:
    """Fake free space: one value for the temp folder, one for every other path."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, temp: Path) -> None:
        self.temp = os.path.realpath(display_path(os.fspath(temp)))
        self.temp_free = PLENTY
        self.other_free = PLENTY
        real = shutil.disk_usage

        def fake(path: Any) -> Any:
            u = real(path)
            # The code passes the \\?\ form on Windows (long_paths.fs_path).
            p = os.path.realpath(display_path(os.fspath(path)))
            free = (
                self.temp_free
                if (p == self.temp or p.startswith(self.temp + os.sep))
                else self.other_free
            )
            return type(u)(u.total, u.used, free)

        monkeypatch.setattr(shutil, "disk_usage", fake)


@pytest.fixture
def space(world: World, monkeypatch: pytest.MonkeyPatch) -> _Space:
    """The system temp folder at ``<tmp>/systemp``, FREE_SPACE_MARGIN_BYTES small."""
    from backend import machines

    temp = world.tmp / "systemp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(machines, "FREE_SPACE_MARGIN_BYTES", MARGIN)
    return _Space(monkeypatch, temp)


def _no_absolute_path(message: str, world: World) -> None:
    for p in (str(world.tmp), os.path.realpath(world.tmp), tempfile.gettempdir()):
        assert p not in message, message


def _nothing_imported(world: World) -> bool:
    return tree(world.a.data_dir / "machines") == {}


def test_s4_a_short_temp_volume_refuses_the_import_before_the_decrypt(
    world: World, space: _Space, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import machines

    dest = _encrypted_bundle(world)
    enc, _zip, _total = _sizes(dest)
    space.temp_free = enc + MARGIN - 1
    space.other_free = PLENTY
    decrypts: list[int] = []
    real_decrypt = machines._decrypt

    def counting(*args: Any, **kw: Any) -> Any:
        decrypts.append(1)
        return real_decrypt(*args, **kw)

    monkeypatch.setattr(machines, "_decrypt", counting)

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest, passphrase=PASS)

    assert err.value.reason == "too_large"
    assert decrypts == [], (
        "the decrypt ran before the temp folder's free space was checked"
    )
    assert _nothing_imported(world)
    message = str(err.value)
    assert "temp" in message.lower() or "tmp" in message.lower(), message
    _no_absolute_path(message, world)


def test_s4_one_volume_counts_the_decrypted_temp_file_with_the_bundle(
    world: World, space: _Space
) -> None:
    from backend import machines

    dest = _encrypted_bundle(world)
    enc, zsize, total = _sizes(dest)
    assert os.stat(space.temp).st_dev == os.stat(world.a.data_dir).st_dev, (
        "the test needs one volume"
    )
    free = MARGIN + total + zsize - 1
    # Space for the encrypted file and for the bundle alone, not for the bundle plus the temp file.
    assert enc < free - MARGIN and total < free - MARGIN, (enc, zsize, total)
    space.temp_free = space.other_free = free

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest, passphrase=PASS)

    assert err.value.reason == "too_large"
    assert _nothing_imported(world)
    _no_absolute_path(str(err.value), world)


def test_s4_enough_space_everywhere_imports_as_before(
    world: World, space: _Space
) -> None:
    dest = _encrypted_bundle(world)
    enc, zsize, total = _sizes(dest)
    space.temp_free = space.other_free = MARGIN + enc + zsize + total + 1_000_000

    result = world.a.import_(dest, passphrase=PASS)

    assert result.counts["copied"] >= 1
    assert not _nothing_imported(world)


def test_s4_a_short_data_volume_is_still_refused_and_named(
    world: World, space: _Space
) -> None:
    from backend import machines

    dest = _encrypted_bundle(world)
    enc, _zip, _total = _sizes(dest)
    space.temp_free = PLENTY
    space.other_free = enc + MARGIN - 1

    with pytest.raises(machines.BundleError) as err:
        world.a.import_(dest, passphrase=PASS)

    assert err.value.reason == "too_large"
    assert _nothing_imported(world)
    assert "data folder" in str(err.value), str(err.value)
    _no_absolute_path(str(err.value), world)
