"""Continuous protection for two independent Claude Code on-disk surfaces.

This module runs two cooperating ``watchdog`` observers inside the
same backend process. The module name covers BOTH jobs; a reader who
skims past the top will miss the second:

  * **(A) Image-cache mirror.** Watches ``~/.claude/image-cache/`` and
    copies new files into ``~/.claude-explorer/cc-images/<sess>/...``
    BEFORE Claude Code rotates them off disk. Without this, the
    conversation JSONL keeps the ``[Image: source: ...]`` marker but
    the underlying file is gone, so the viewer breaks.
  * **(B) Projects JSONL drift detector.** Watches
    ``~/.claude/projects/*/*.jsonl`` for live append-edits. On each
    debounced batch, runs the search-index drift pass
    (``search_index.update_drifted_files``) and the summary-cache
    upsert in the same iteration so search results and the
    conversation list reflect the new turns within ~debounce + I/O
    (default 2 s) instead of waiting up to 600 s for the backstop
    poll.

Both observers share one periodic backstop poll (default 600 s,
overridable via ``CLAUDE_EXPLORER_CC_WATCHER_INTERVAL_SEC``) that
re-runs the full ``scan_once`` walk as a correctness net against OS
event misses (FSEvents coalescing under load, inotify queue overflow,
sandboxed/NFS Pythons that fall back to ``PollingObserver``).

Installed OS launchers (launchd plist, systemd user unit, Windows
Task Scheduler launcher at ``~/.claude-explorer/cc-watcher.py``) bake
``from backend.cc_watcher import run_watcher`` into the supervised
script body at install time. If this module ever moves again, the
launcher template in ``cli/watcher.py:_build_watcher_inline_script``
must be updated in the same commit and every installed user must
re-run ``claude-explorer install-watcher``.

Details of each observer follow.

Claude Code drops image attachments into ``~/.claude/image-cache/<sess>/<N>.<ext>``
and rotates them off disk on its own schedule (often within minutes
of the conversation ending). The conversation JSONL keeps the
``[Image: source: ...]`` marker intact, so the explorer's viewer
breaks the moment CC reaps the file.

The eager fetch-time path (`backend.cc_image_cache.cache_all_markers`)
and the lazy request-time path (`/api/cc-image` Option B) only catch
images that are referenced by a conversation we've already read. New
images that CC writes between reads can be rotated before any read
ever sees them.

This watcher closes that gap with an **event-driven primary +
backstop poll**:

  * ``watchdog`` (FSEvents on macOS, inotify on Linux,
    ReadDirectoryChangesW on Windows) gives us per-file create/modify
    events with ~sub-second latency and ~zero idle CPU. Events fire
    into ``handle_one_path``, which delegates to the same
    ``copy_marker_image_to_cache`` the eager and lazy paths use.
  * A periodic backstop poll (default 600s — ten minutes) re-runs
    the full ``scan_once`` walk to catch anything events missed.
    Documented edge cases for missed events: FSEvents coalescing
    under extreme load; inotify watch-queue overflow; sandboxed/NFS
    Pythons where the OS-native backend isn't available
    (watchdog falls back to ``PollingObserver`` automatically — we
    log which backend got selected so misconfigurations are
    diagnosable).

The destination layout is unchanged:
``~/.claude-explorer/cc-images/<sess>/<sess>--<N>.<sha8>.<ext>``.
For CC sessions the conversation UUID equals the session UUID equals
the parent dir name in the live tree, so the destination layout
matches what the eager and lazy paths produce.

A SECOND observer watches ``~/.claude/projects/`` for ``*.jsonl``
edits (per PLANS/SEARCH_INDEX_FRESHNESS.md). On event, the changed
path is queued and a debounce ``threading.Timer`` (default 2 s,
overridable via ``CLAUDE_EXPLORER_SEARCH_DRIFT_DEBOUNCE_SEC``) is
reset. When the timer fires, ``update_drifted_files`` runs once
covering every queued path. Without debouncing, CC's append-only
write pattern (5–20 ``on_modified`` events per user message) would
trigger 5–20 redundant SQL upserts in rapid succession. Search
freshness drops from up to 600 s (backstop poll) to ~debounce + I/O.

At most one drift pass runs at a time in the process
(``_run_drift_single_flight``). An event or a backstop scan during a
pass makes that pass run once more when it ends; it never starts a
second pass. Without this, a slow pass let the passes pile up: on
2026-11-11 the watcher grew from 27 to 77 threads in 8 minutes.

The watcher is best-effort: any error is logged and swallowed so a
transient I/O failure never crashes the backend.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .cc_image_cache import copy_marker_image_to_cache
from .config import get_settings, read_env

if TYPE_CHECKING:
    from .archive_sync import SyncReason
    from .sources.base import WatchRoot

logger = logging.getLogger(__name__)


def _resolve_interval() -> float:
    """Backstop-poll interval in seconds. Overridable via
    ``CLAUDE_EXPLORER_CC_WATCHER_INTERVAL_SEC`` (legacy
    ``CLAUDE_EXPORTER_CC_WATCHER_INTERVAL_SEC`` honored for one release).

    Default 600s (10 min). With event-driven capture handling the
    latency-critical path, the backstop only exists for correctness
    against the rare OS-event miss; longer intervals are fine.

    History: original 5s, bumped to 60s (08e9458) as wakeup-cost
    optimization, reverted to 5s for V1 ("data integrity > idle CPU"
    — citing an anecdotal report of an image rotated off disk within
    hours of creation), bumped back to 60s with empirical evidence
    that CC's rotation cadence is not seconds-scale, then bumped
    again to 600s once the watchdog migration moved the fast path
    onto FSEvents/inotify/RDCW. The env var meaning is now "backstop
    poll interval"; users overriding it pre-migration get the same
    behavior just at a less critical timer.
    """
    raw = read_env(
        "CLAUDE_EXPLORER_CC_WATCHER_INTERVAL_SEC",
        "CLAUDE_EXPORTER_CC_WATCHER_INTERVAL_SEC",
    )
    if raw:
        try:
            return max(1.0, float(raw))
        except ValueError:
            logger.warning(
                "Bad CC watcher interval %r; using default", raw
            )
    return 600.0


# Public name preserved for backward compat with anything reading it
# (the install-watcher launcher script captures this at install time).
SCAN_INTERVAL_SEC = _resolve_interval()
ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

# Per-process record of source paths we've already attempted to cache
# (regardless of whether the destination already existed). CC writes
# new files with incrementing slot numbers rather than modifying in
# place, so path uniqueness is sufficient — we never need to re-hash a
# file we've already processed.
_seen: set[Path] = set()


def _live_image_cache_root() -> Path:
    """Where Claude Code stores image-cache files. Honors CLAUDE_DIR."""
    return get_settings().claude_dir / "image-cache"


def handle_one_path(path: Path) -> bool:
    """Process a single candidate image-cache file.

    Idempotent: if the path is already in ``_seen`` (from any earlier
    event or scan), return False without doing any work. Otherwise
    copy via :func:`copy_marker_image_to_cache` and mark seen.

    Returns True iff a NEW file was successfully cached on this call.
    Used by:
      * :func:`scan_once` (one call per file in the rglob walk)
      * the watchdog event handler
        (:class:`_ImageCacheEventHandler`) — one call per OS event
    """
    if path in _seen:
        return False
    if not path.is_file():
        return False
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        _seen.add(path)
        return False
    sess = path.parent.name
    try:
        copy_marker_image_to_cache(str(path), sess)
    except Exception:
        logger.exception("watcher: failed to cache %s", path)
        # Don't add to _seen so a transient error retries next pass.
        return False
    _seen.add(path)
    return True


def scan_once() -> int:
    """Walk every file under ``~/.claude/image-cache/`` and ensure it
    has been copied into the permanent cache. Returns the count of
    paths newly handled this pass (i.e. not in ``_seen`` before).

    Used by:
      * :func:`run_watcher` (initial warm pass + periodic backstop)
      * the ``claude-explorer warm-cc-cache`` CLI command
      * the FastAPI lifespan task that fires once at startup

    Side effect: also runs the search-index drift-detection pass
    (:func:`backend.search_index.update_drifted_files`). Co-locating
    the two passes here means the backstop catches both
    image-cache and search-index drift in one shot. Failures in
    each pass are isolated by their own try/except so an
    image-cache error can't break search and vice versa.
    """
    # At each scan: this process can run for weeks, and an old file must be idle first.
    from backend.old_derived_files import remove_old_derived_files

    remove_old_derived_files()

    # Images captured while the cloud-sync gate was closed move into
    # cc-images/ once the user opts in (plan D13).
    try:
        from backend.cc_image_cache import move_pending_images

        move_pending_images()
    except Exception:
        logger.exception("watcher: moving the pending images failed")

    root = _live_image_cache_root()
    handled = 0
    if root.exists():
        for path in root.rglob("*"):
            if handle_one_path(path):
                handled += 1
        if handled:
            logger.info(
                "CC image watcher backstop: handled %d new path(s)",
                handled,
            )

    # Search-index drift pass. Isolated from the image-cache pass —
    # any error here is logged and swallowed; image-cache continues to
    # run regardless. It shares the single-flight gate with the
    # event-driven passes: if one runs, it runs once more for the
    # backstop, and this call does not wait for it (2026-11-11).
    def _backstop_drift_pass() -> None:
        _archive_sync_pass("backstop")
        try:
            from backend.search_index import get_search_index, update_drifted_files
            from backend.store import ConversationStore

            idx = get_search_index()
            if idx is not None and idx.is_ready():
                updated = update_drifted_files(ConversationStore(), index=idx)
                if updated:
                    logger.info(
                        "search index drift pass: re-indexed %d file(s)", updated
                    )
        except Exception:
            logger.exception("watcher: search-index drift pass failed")

    _run_drift_single_flight(_backstop_drift_pass)

    # Summary-cache drift pass. Walks every CC session JSONL on
    # disk and refreshes any rows whose mtime or size has changed
    # since the cache was last stamped. Co-located with the FTS5
    # drift pass on purpose — both stores live in the same SQLite
    # file, both want the same answer to "what has changed since
    # last scan." Lazy read-through from /api/conversations still
    # catches files modified between backstop poll intervals.
    #
    # Cleanup pass also drops cache rows whose paths no longer exist
    # — analogous to the FTS5 cleanup in update_drifted_files.
    #
    # Isolated try/except so any failure here doesn't break the
    # image-cache or search-index passes.
    try:
        import os

        from backend.claude_code_reader import (
            _read_summaries_parallel,
            discover_jsonl_files,
        )
        from backend.long_paths import fs_path
        from backend.summary_cache import get_summary_cache

        cache = get_summary_cache()
        if cache is not None:
            # Honor CLAUDE_DIR via get_settings() rather than walking
            # the import-time DEFAULT_CLAUDE_DIR — important for tests
            # and for users with a non-standard claude_dir env var
            # (the FTS5 drift pass goes through ConversationStore for
            # the same reason).
            claude_dir = get_settings().claude_dir
            live_paths = list(discover_jsonl_files(claude_dir))
            stat_index: dict = {}
            for p in live_paths:
                try:
                    stat_index[p] = os.stat(fs_path(p))
                except OSError:
                    continue

            # Drop rows whose underlying files have disappeared.
            cleaned = cache.delete_missing(
                {str(p) for p in stat_index}
            )

            # Re-read only the drifted files (mtime or size mismatch).
            # get_many returns ONLY fresh rows, so the difference is
            # exactly the drifted-or-uncached set.
            cached = cache.get_many(live_paths, stat_index)
            drifted = [p for p in live_paths if p not in cached]
            if drifted:
                fresh = _read_summaries_parallel(drifted)
                refreshed = cache.upsert_many(fresh, stat_index)
                logger.info(
                    "summary cache drift pass: refreshed %d row(s)"
                    "%s",
                    refreshed,
                    f"; dropped {cleaned} stale row(s)" if cleaned else "",
                )
            elif cleaned:
                logger.info(
                    "summary cache drift pass: dropped %d stale row(s)",
                    cleaned,
                )
    except Exception:
        logger.exception("watcher: summary-cache drift pass failed")

    return handled


def reset_seen_for_tests() -> None:
    """Test hook: clear the process-level _seen set so back-to-back
    scans re-process the same paths. Production code should never call
    this."""
    _seen.clear()


# ---------------------------------------------------------------------------
# Event-driven path
# ---------------------------------------------------------------------------

# Imported lazily so a missing watchdog wheel (extremely unusual on
# supported platforms — it ships wheels for everything ≥ Python 3.7)
# doesn't break the polling fallback. See _try_start_observer.

def _build_event_handler():
    """Return a watchdog FileSystemEventHandler that funnels events
    through :func:`handle_one_path`. Lazy import so test environments
    without watchdog can still exercise the polling path.

    Handles ``on_created`` AND ``on_modified`` because some editors /
    file copy operations fire either or both. ``on_moved`` covers the
    "atomic rename into cache" pattern. The shared ``_seen`` memo
    plus ``handle_one_path``'s idempotency means redundant events
    are cheap.
    """
    from watchdog.events import FileSystemEventHandler

    class _ImageCacheEventHandler(FileSystemEventHandler):
        def _handle(self, src: str) -> None:
            try:
                handle_one_path(Path(src))
            except Exception:
                logger.exception("watcher event handler failed for %s", src)

        def on_created(self, event) -> None:  # type: ignore[no-untyped-def]
            if not event.is_directory:
                self._handle(event.src_path)

        def on_modified(self, event) -> None:  # type: ignore[no-untyped-def]
            if not event.is_directory:
                self._handle(event.src_path)

        def on_moved(self, event) -> None:  # type: ignore[no-untyped-def]
            if not event.is_directory and getattr(event, "dest_path", None):
                self._handle(event.dest_path)

    return _ImageCacheEventHandler()


def _try_start_observer():
    """Build and start a watchdog Observer on the live image-cache
    root. Returns the started Observer or None on any failure
    (missing wheel, sandboxed Python, NFS mount, etc.). The caller
    falls back to polling-only if None.
    """
    try:
        from watchdog.observers import Observer
    except ImportError:
        logger.warning(
            "CC image watcher: watchdog not installed; falling back "
            "to pure polling. Install with `pip install watchdog`."
        )
        return None

    root = _live_image_cache_root()
    # We need the dir to exist BEFORE Observer.schedule, otherwise
    # we'd silently fail to register a watch. Create it eagerly; CC
    # will populate it on first paste / tool result.
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.exception(
            "CC image watcher: failed to create %s; events disabled", root,
        )
        return None

    handler = _build_event_handler()
    observer = Observer()
    # Do not inherit the library default. watchdog picks a different
    # backend per platform (FSEvents, inotify, ReadDirectoryChangesW),
    # and a non-daemon observer keeps the interpreter alive at exit.
    # Windows CI hung at shutdown on exactly this.
    observer.daemon = True
    observer.schedule(handler, str(root), recursive=True)
    try:
        observer.start()
    except Exception:
        logger.exception(
            "CC image watcher: Observer failed to start; falling back "
            "to pure polling",
        )
        return None

    backend_name = type(observer).__name__
    logger.info(
        "CC image watcher: event-driven Observer started (%s) on %s",
        backend_name, root,
    )
    return observer


# ---------------------------------------------------------------------------
# Projects-dir event-driven search-index drift
# ---------------------------------------------------------------------------
#
# Per PLANS/SEARCH_INDEX_FRESHNESS.md. The image-cache observer above
# fires sub-second on the latency-critical image-protection path; this
# block is the analogous fast-path for the FTS5 search index, watching
# ``~/.claude/projects/`` for ``*.jsonl`` modifications.
#
# Design notes:
#
#   * CC writes JSONL append-only as the user types. A single user
#     message can fire 5–20 ``on_modified`` events in rapid succession.
#     A naive "run drift on every event" wiring would batter the SQL
#     writer with redundant upserts. So events queue into a needs-
#     reindex set and reset a ``threading.Timer``; when the timer
#     fires we run ``update_drifted_files`` once.
#
#   * The Timer pattern is simpler than asyncio coordination here:
#     watchdog's Observer runs in its own background thread, so an
#     asyncio.Queue would force us to schedule a wakeup on the main
#     event loop from inside a different thread. A bare Timer thread
#     is the path of least resistance and matches how the image-cache
#     handler also calls back into module-level state from the
#     watchdog thread.
#
#   * The debounce default (2 s) is tunable via
#     ``CLAUDE_EXPLORER_SEARCH_DRIFT_DEBOUNCE_SEC``. Tests set it
#     to 0.2 s so they don't wait real wall-clock seconds.


def _resolve_search_drift_debounce() -> float:
    """Debounce window in seconds for the projects-dir drift timer.

    Default 2 s. Override via
    ``CLAUDE_EXPLORER_SEARCH_DRIFT_DEBOUNCE_SEC``. Clamped to a
    floor of 0.05 s so a misconfiguration can't reduce the debounce
    to a per-event fire.
    """
    raw = read_env("CLAUDE_EXPLORER_SEARCH_DRIFT_DEBOUNCE_SEC")
    if raw:
        try:
            return max(0.05, float(raw))
        except ValueError:
            logger.warning(
                "Bad CLAUDE_EXPLORER_SEARCH_DRIFT_DEBOUNCE_SEC %r; "
                "using default 2.0", raw,
            )
    return 2.0


# Module-level debounce state. The Timer is reset on every JSONL event
# inside the debounce window; the needs-reindex set tracks which paths
# we still need to consider (currently only used for diagnostics — the
# drift scan re-stats every live path on its own).
_drift_lock = threading.Lock()
_drift_timer: threading.Timer | None = None
# The last timer started, kept after it fires, so the test drain can wait
# for a pass that is still running.
_drift_last_timer: threading.Timer | None = None
_drift_pending: set[Path] = set()
_drift_shutdown = False
# Single-flight (2026-11-11): at most one drift pass runs at a time. A
# request during a pass sets ``_drift_rerun``, and the running pass runs
# once more when it ends. Before this, each event during a pass started
# one more pass on a new Timer thread. On the real index a pass took
# minutes, and the watcher went from 27 to 77 threads in 8 minutes: each
# waited for the write lock and held an open read connection.
_drift_running = False
_drift_rerun = False


def _run_drift_single_flight(run_pass: Callable[[], None]) -> bool:
    """Run ``run_pass`` unless a drift pass already runs in this process.

    If one runs, ask it to run once more, and return False at once: the
    caller's thread does not wait. Else run ``run_pass``, then again for
    each request that came during it, and return True.

    ``run_pass`` must log its own errors, so that a failed pass does not
    drop the reruns that wait for it.
    """
    global _drift_running, _drift_rerun
    with _drift_lock:
        if _drift_shutdown:
            return False
        if _drift_running:
            _drift_rerun = True
            return False
        _drift_running = True
        _drift_rerun = False
    try:
        while True:
            run_pass()
            with _drift_lock:
                if _drift_rerun and not _drift_shutdown:
                    _drift_rerun = False
                    continue
                _drift_running = False
                return True
    except BaseException:
        with _drift_lock:
            _drift_running = False
            _drift_rerun = False
        raise


def _watch_root_entry(source_id: str) -> WatchRoot:
    """The one watch root of a source adapter."""
    from backend.sources.registry import get_adapter
    from backend.store import ConversationStore

    (root,) = get_adapter(source_id, ConversationStore()).watch_roots()
    return root


def _watch_root(source_id: str) -> Path:
    return _watch_root_entry(source_id).path


def _live_projects_root() -> Path:
    """Where Claude Code stores per-project session JSONLs."""
    return _watch_root("CLAUDE_CODE")


def _live_cowork_root() -> Path:
    """Where Claude Desktop stores Cowork local-agent-mode sessions."""
    return _watch_root("CLAUDE_COWORK")


def _extra_watch_roots() -> list[WatchRoot]:
    """The watch roots of every adapter, except the two that have their own
    observer above (their start functions are a test seam)."""
    from backend.sources.registry import get_adapters
    from backend.store import ConversationStore

    own = {_live_projects_root(), _live_cowork_root()}
    roots = [
        root
        for adapter in get_adapters(ConversationStore())
        for root in adapter.watch_roots()
        if root.path not in own
    ]
    # Issue #92: a change by another machine in the shared folder starts a pass,
    # which pulls it. Another tool's folder: never create it.
    from backend.sources.base import WatchRoot as _WatchRoot

    shared = get_settings().shared_archive_dir
    if shared is not None:
        roots.append(_WatchRoot(shared, ("*.jsonl", "*.json"), create=False))
    return roots


def _fire_drift_pass() -> None:
    """Timer callback: run the search-index drift pass once for every
    path queued since the last fire.

    Resolves ``update_drifted_files`` through the module attribute (not
    a top-of-file ``from x import y``) so tests can monkeypatch the
    function and have the patched version actually run. Same pattern
    ``scan_once`` uses for its own drift call.

    Each pass runs on a new Timer thread, and the pass opens a read
    connection for that thread. The connection closes when the thread
    ends (``backend/sqlite_read_conns.py``). Before 2026-11-08 each pass
    leaked one: the supervised watcher hit the open-file limit after
    about 30 hours, and every later drift pass failed with EMFILE.

    At most one pass runs (:func:`_run_drift_single_flight`). A Timer that
    fires during a pass only asks that pass to run once more, and its
    thread ends at once.
    """
    global _drift_timer

    # Snapshot + clear the pending set under the lock so a concurrent
    # event handler doesn't see a half-drained queue.
    with _drift_lock:
        if _drift_shutdown:
            return
        _drift_pending.clear()
        _drift_timer = None

    _run_drift_single_flight(_event_drift_pass)


def _archive_sync_pass(reason: SyncReason) -> None:
    """Copy each source into the archive with no wait for the lock (plan §4.3).

    The drift pass that follows indexes what it wrote. When another writer
    holds the lock, try again after the debounce. Logs its own errors.
    """
    try:
        from backend.store import ConversationStore
        from backend.write_gate import run_archive_syncs, sync_busy

        store = ConversationStore()
        if sync_busy(run_archive_syncs(store, reason, 0)):
            _schedule_drift(store.data_dir)
    except Exception:
        logger.exception("watcher: archive copy (%s) failed", reason)


def _event_drift_pass() -> None:
    """One event-driven search-index drift pass. Logs its own errors."""
    _archive_sync_pass("watcher")
    try:
        from backend import search_index as si
        from backend.store import ConversationStore

        idx = si.get_search_index()
        # Run even when not ready: the same call is what makes the
        # index ready (build_full_index reuses this codepath for its
        # warm-start drift absorption). For event-driven fires after
        # startup, idx.is_ready() is virtually always True; we still
        # call so the cleanup pass for deleted JSONLs runs.
        si.update_drifted_files(ConversationStore(), index=idx)
    except Exception:
        logger.exception(
            "search-index drift pass failed (event-driven path)"
        )


def _schedule_drift(path: Path) -> None:
    """Queue a path for the debounced drift pass. Resets the timer."""
    global _drift_timer, _drift_last_timer
    debounce = _resolve_search_drift_debounce()
    with _drift_lock:
        if _drift_shutdown:
            return
        _drift_pending.add(path)
        if _drift_timer is not None:
            _drift_timer.cancel()
        _drift_timer = threading.Timer(debounce, _fire_drift_pass)
        # Daemon=True so a leaked timer doesn't block Python interpreter
        # shutdown if `shutdown_projects_drift` somehow isn't called.
        _drift_timer.daemon = True
        _drift_timer.start()
        _drift_last_timer = _drift_timer


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    # Case-insensitive, as the suffix check before the patterns was.
    name = name.casefold()
    return any(fnmatch.fnmatchcase(name, pat.casefold()) for pat in patterns)


def _build_root_event_handler(patterns: tuple[str, ...], label: str):
    """Return a watchdog FileSystemEventHandler that queues a debounced
    drift pass for each file whose name matches one of ``patterns``.

    Other files are ignored (Claude Code drops ``.log``/``.tmp`` files in
    the projects tree; a Cowork session holds ``outputs/`` and
    ``uploads/``), so unrelated writes do not hammer the SQL writer.
    Directory events are skipped: the per-file events follow.
    """
    from watchdog.events import FileSystemEventHandler

    class _RootEventHandler(FileSystemEventHandler):
        def _maybe_queue(self, src: str) -> None:
            path = Path(src)
            if not _matches(path.name, patterns):
                return
            try:
                _schedule_drift(path)
            except Exception:
                logger.exception(
                    "%s event handler failed to schedule drift for %s", label, src,
                )

        def on_created(self, event) -> None:  # type: ignore[no-untyped-def]
            if not event.is_directory:
                self._maybe_queue(event.src_path)

        def on_modified(self, event) -> None:  # type: ignore[no-untyped-def]
            if not event.is_directory:
                self._maybe_queue(event.src_path)

        def on_moved(self, event) -> None:  # type: ignore[no-untyped-def]
            if not event.is_directory and getattr(event, "dest_path", None):
                self._maybe_queue(event.dest_path)

    return _RootEventHandler()


def _build_projects_event_handler():
    """Drift handler for ``*.jsonl`` files under the projects root."""
    return _build_root_event_handler(_watch_root_entry("CLAUDE_CODE").patterns, "projects")


def _build_cowork_event_handler():
    """Drift handler for ``audit.jsonl`` and the session sidecar under the
    cowork root. A sidecar-only change (a rename, the archive state) once
    waited for the backstop scan."""
    return _build_root_event_handler(_watch_root_entry("CLAUDE_COWORK").patterns, "cowork")


def _try_start_root_observer(root: WatchRoot, label: str):  # type: ignore[no-untyped-def]
    """Build and start a watchdog Observer on one watch root.

    Returns the started Observer or None on any failure (missing wheel,
    sandboxed Python, NFS mount, etc.). The caller continues with the
    backstop-poll-only path if None.

    A root with ``create=True`` is made first, so the watch registers on a
    brand-new install. A root with ``create=False`` lives in another tool's
    home, which Explorer never changes: a missing one is skipped, and the
    backstop tries again.
    """
    try:
        from watchdog.observers import Observer
    except ImportError:
        logger.warning(
            "search-index watcher: watchdog not installed; %s freshness "
            "falls back to the 600 s backstop poll.", label,
        )
        return None

    if root.create:
        try:
            root.path.mkdir(parents=True, exist_ok=True)
        except Exception:
            logger.exception(
                "search-index watcher: failed to create %s; %s events disabled",
                root.path, label,
            )
            return None
    elif not root.path.is_dir():
        logger.info(
            "search-index watcher: %s is missing; the backstop checks again", root.path,
        )
        return None

    handler = _build_root_event_handler(root.patterns, label)
    observer = Observer()
    # Do not inherit the library default. watchdog picks a different
    # backend per platform (FSEvents, inotify, ReadDirectoryChangesW),
    # and a non-daemon observer keeps the interpreter alive at exit.
    # Windows CI hung at shutdown on exactly this.
    observer.daemon = True
    observer.schedule(handler, str(root.path), recursive=True)
    try:
        observer.start()
    except Exception:
        logger.exception(
            "search-index watcher: %s Observer failed to start; falling "
            "back to backstop-poll-only freshness", label,
        )
        return None

    logger.info(
        "search-index watcher: %s Observer started (%s) on %s",
        label, type(observer).__name__, root.path,
    )
    return observer


def _try_start_projects_observer():
    """Start the Observer on the live projects root, or return None."""
    return _try_start_root_observer(_watch_root_entry("CLAUDE_CODE"), "projects-dir")


def _try_start_cowork_observer():
    """Start the Observer on the live cowork root, or return None."""
    return _try_start_root_observer(_watch_root_entry("CLAUDE_COWORK"), "cowork-dir")


def _start_extra_observers(observers: dict[Path, object]) -> None:
    """Start an Observer on each other watch root that has none yet.

    ``run_watcher`` calls it at start and after each backstop scan, so a
    root that did not exist yet (``create=False``) gets its watch later.
    """
    try:
        roots = _extra_watch_roots()
    except Exception:
        logger.exception("search-index watcher: cannot list the watch roots")
        return
    for root in roots:
        if root.path in observers:
            continue
        observer = _try_start_root_observer(root, str(root.path))
        if observer is not None:
            observers[root.path] = observer


def shutdown_projects_drift() -> None:
    """Cancel any pending debounce Timer + flag shutdown so a fresh
    event right at this moment doesn't re-schedule.

    Called from ``run_watcher``'s cleanup branch AND from test
    teardown via the ``reset_projects_drift_for_tests`` hook.
    """
    global _drift_timer, _drift_shutdown
    with _drift_lock:
        _drift_shutdown = True
        if _drift_timer is not None:
            _drift_timer.cancel()
            _drift_timer = None
        _drift_pending.clear()


def reset_projects_drift_for_tests() -> None:
    """Test hook: clear ALL projects-drift state.

    Cancels any pending Timer (defense-in-depth — pytest shouldn't
    leak Timer threads across tests) and re-arms the module so the
    next test's event traffic is processed normally.

    Production code MUST NOT call this.
    """
    global _drift_last_timer, _drift_running, _drift_rerun
    _rearm_projects_drift()
    with _drift_lock:
        _drift_last_timer = None
        _drift_running = False
        _drift_rerun = False


def _rearm_projects_drift() -> None:
    """Accept events again after a ``shutdown_projects_drift``.

    ``run_watcher`` calls it at start (the uvicorn ``--reload`` path can
    leave ``_drift_shutdown`` set). It leaves the single-flight state as
    it is: a pass that still runs must keep the gate.
    """
    global _drift_timer, _drift_shutdown, _drift_pending
    with _drift_lock:
        if _drift_timer is not None:
            _drift_timer.cancel()
            _drift_timer = None
        _drift_pending = set()
        _drift_shutdown = False


def _drain_projects_drift_for_tests() -> None:
    """Test hook: synchronously fire any pending drift work.

    Cancels the pending Timer (if any) and invokes ``_fire_drift_pass``
    inline. Used by tests that don't want to sleep past the debounce
    window AGAIN after they've already waited for it (handles the
    race where the Timer scheduling thread hasn't quite woken yet).

    It also waits for a timer that already fired: such a timer clears the
    pending state first and only then runs the pass. On a slow machine the
    drain once returned before that pass called the drift function, and a
    test read 0 calls (Windows CI, 2026-10-21).

    Production code MUST NOT call this.
    """
    global _drift_timer
    with _drift_lock:
        had_pending = bool(_drift_pending) or _drift_timer is not None
        if _drift_timer is not None:
            _drift_timer.cancel()
            _drift_timer = None
        started = _drift_last_timer
    if started is not None and started is not threading.current_thread():
        started.join(timeout=10.0)
    if had_pending:
        _fire_drift_pass()


def _wait_drift_idle_for_tests(timeout: float = 30.0) -> bool:
    """Test hook: cancel pending drift work, and wait until no drift pass runs.

    A pass that one test started (a Timer that fired, or a route that starts
    a pass) can still run when the next test begins. That test's
    ``scan_once`` then only asks the running pass to run once more, returns
    at once, and finds its own file not yet indexed (CI, 2026-12-20).
    Returns False if a pass still runs after ``timeout`` seconds.

    Production code MUST NOT call this.
    """
    global _drift_timer
    with _drift_lock:
        if _drift_timer is not None:
            _drift_timer.cancel()
            _drift_timer = None
        _drift_pending.clear()
        started = _drift_last_timer
    if started is not None and started is not threading.current_thread():
        started.join(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        with _drift_lock:
            if not _drift_running:
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


async def run_watcher(stop_event: asyncio.Event) -> None:
    """Run the watcher until ``stop_event`` is set.

    Lifecycle:
      1. Eager initial :func:`scan_once` — catch anything already on
         disk before the Observer is even started.
      2. Start a watchdog Observer for sub-second event-driven
         capture. If that fails for any reason (missing wheel,
         sandboxed Python, mount type without inotify support,
         etc.) we keep going with poll-only — strictly worse
         latency, same correctness.
      3. Periodic backstop loop: every ``SCAN_INTERVAL_SEC`` seconds
         (default 600s = 10 min) run :func:`scan_once` again to
         catch any events the OS dropped or coalesced.
      4. On ``stop_event``, cleanly stop the Observer (with a
         bounded join timeout) and return.

    Spawned as a background task by FastAPI's lifespan hook, and as
    the supervised process started by ``claude-explorer install-watcher``.
    """
    logger.info(
        "CC image watcher starting; backstop_interval=%.0fs root=%s",
        SCAN_INTERVAL_SEC,
        _live_image_cache_root(),
    )

    # Eager first pass before events start, so any pre-existing files
    # are captured even if events would have missed them on launch.
    try:
        scan_once()
    except Exception:
        logger.exception("CC image watcher initial scan failed")

    observer = _try_start_observer()
    # Re-arm the projects-drift module state in case a prior watcher
    # invocation left _drift_shutdown=True (e.g., the dev-reload path
    # in uvicorn `--reload`). It keeps the single-flight state.
    _rearm_projects_drift()
    projects_observer = _try_start_projects_observer()
    # Cowork Observer: same shared debounce + drift pipeline as
    # projects_observer, just watching a different root for Cowork
    # audit.jsonl appends.
    cowork_observer = _try_start_cowork_observer()
    # The other sources' roots, keyed by path. A missing root that the
    # watcher must not create gets its watch after a later backstop scan.
    extra_observers: dict[Path, object] = {}
    _start_extra_observers(extra_observers)

    cancelled = False
    try:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=SCAN_INTERVAL_SEC
                )
                # If we exit the wait without TimeoutError, stop_event was set.
                break
            except TimeoutError:
                pass
            try:
                scan_once()
            except Exception:
                logger.exception("CC image watcher backstop scan failed")
            _start_extra_observers(extra_observers)
    except asyncio.CancelledError:
        # Lifespan teardown (or any caller) called ``task.cancel()``.
        # Mark and re-raise after the finally cleanup so the parent
        # gather sees CancelledError, but the finally MUST be allowed
        # to run first to stop the watchdog observers.
        cancelled = True
        raise
    finally:
        # Cleanup MUST run even when the task is cancelled mid-loop:
        # without the try/finally, ``asyncio.CancelledError`` unwinds
        # the stack past these lines and we leak the Observer threads.
        #
        # ``observer.stop()`` is non-blocking — it signals the
        # watchdog event-loop thread to exit on its next iteration.
        # ``observer.join()`` is what actually blocks (waiting for
        # the thread to die). Strategy:
        #
        #   * Cooperative path (``stop_event`` was set, no
        #     CancelledError): do a bounded synchronous join via
        #     ``asyncio.to_thread`` so we know the threads are gone
        #     by the time we return. This is the uvicorn graceful-
        #     reload path: callers want crisp lifecycle ordering.
        #
        #   * Cancellation path (``task.cancel()``): call
        #     ``observer.stop()`` but DO NOT join. We set
        #     ``observer.daemon = True`` explicitly at every start
        #     site, so the threads die with the process on every
        #     platform. We don't need
        #     to wait for them, and waiting would block the
        #     lifespan-shutdown ``asyncio.gather`` for up to
        #     ``join_timeout`` per observer. Skipping the join
        #     keeps shutdown latency at O(milliseconds).
        #
        # If a future caller needs deterministic Observer teardown
        # on cancellation, raise this back into design — but the
        # only current callers are the lifespan teardown (which has
        # its own hard cap) and the install-watcher script (which
        # uses cooperative shutdown via stop_event, not cancel).
        if cancelled:
            # Best-effort stop, no join. Errors are logged and
            # swallowed: a transient stop() failure shouldn't block
            # process shutdown.
            if observer is not None:
                try:
                    observer.stop()
                except Exception:
                    logger.exception(
                        "CC image watcher Observer stop failed during cancel"
                    )
            if projects_observer is not None:
                try:
                    projects_observer.stop()
                except Exception:
                    logger.exception(
                        "search-index watcher Observer stop failed during cancel"
                    )
            if cowork_observer is not None:
                try:
                    cowork_observer.stop()
                except Exception:
                    logger.exception(
                        "search-index watcher cowork Observer stop failed during cancel"
                    )
            for path, extra in extra_observers.items():
                try:
                    extra.stop()  # type: ignore[attr-defined]
                except Exception:
                    logger.exception("search-index watcher Observer stop failed for %s", path)
        else:
            def _shutdown_observers_sync() -> None:
                join_timeout = 0.5
                if observer is not None:
                    try:
                        observer.stop()
                        observer.join(timeout=join_timeout)
                    except Exception:
                        logger.exception(
                            "CC image watcher Observer shutdown failed"
                        )
                if projects_observer is not None:
                    try:
                        projects_observer.stop()
                        projects_observer.join(timeout=join_timeout)
                    except Exception:
                        logger.exception(
                            "search-index watcher projects Observer shutdown failed"
                        )
                if cowork_observer is not None:
                    try:
                        cowork_observer.stop()
                        cowork_observer.join(timeout=join_timeout)
                    except Exception:
                        logger.exception(
                            "search-index watcher cowork Observer shutdown failed"
                        )
                for path, extra in extra_observers.items():
                    try:
                        extra.stop()  # type: ignore[attr-defined]
                        extra.join(timeout=join_timeout)  # type: ignore[attr-defined]
                    except Exception:
                        logger.exception(
                            "search-index watcher Observer shutdown failed for %s", path
                        )

            try:
                await asyncio.to_thread(_shutdown_observers_sync)
            except asyncio.CancelledError:
                # Cooperative shutdown was racing a cancel; treat as
                # cancellation from here (we already called stop()
                # via the to_thread but didn't get to join). Re-raise
                # after the debounce-timer cleanup below.
                cancelled = True
                raise
            except Exception:
                logger.exception(
                    "CC image watcher: asyncio.to_thread observer shutdown failed"
                )

        # Cancel any in-flight debounce Timer so a pending event scheduled
        # just before shutdown doesn't fire drift afterwards.
        shutdown_projects_drift()

        logger.info(
            "CC image watcher stopped (via %s)",
            "cancel" if cancelled else "cooperative",
        )
