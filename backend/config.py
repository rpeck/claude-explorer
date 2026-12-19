"""Configuration settings for the backend.

V1 rename: the canonical user data directory is ``~/.claude-explorer/``
(matching the ``claude-explorer`` CLI command). The legacy name
``~/.claude-exporter/`` is kept readable for one release via the
:func:`migrate_legacy_data_dir` function that ``backend.main`` invokes
at FastAPI lifespan startup, BEFORE :func:`get_settings` caches.

Environment variables also follow the rename: ``CLAUDE_EXPLORER_*`` are
canonical; legacy ``CLAUDE_EXPORTER_*`` are read as fallbacks with a
single deprecation warning emitted on first read per variable.
"""

import json
import logging
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path

import platformdirs
from pydantic import BaseModel, Field

from backend.long_paths import display_path, has_trailing_dot_or_space, real_path

log = logging.getLogger(__name__)


#: Canonical data directory name. Matches the ``claude-explorer`` CLI.
CANONICAL_HOME_DIR_NAME = ".claude-explorer"
#: Legacy data directory name. Read only as a fallback during V1 migration.
LEGACY_HOME_DIR_NAME = ".claude-exporter"


def canonical_home_dir() -> Path:
    """Return ``~/.claude-explorer/`` (the V1 canonical app dir)."""
    return Path.home() / CANONICAL_HOME_DIR_NAME


ANTIGRAVITY_HOMES_ENV = "CLAUDE_EXPLORER_ANTIGRAVITY_HOMES"


def default_antigravity_homes() -> list[Path]:
    """The CLI home, the desktop apps' home, and the older IDE home (plan A5)."""
    gemini = Path.home() / ".gemini"
    return [gemini / "antigravity-cli", gemini / "antigravity", gemini / "antigravity-ide"]


def _env_antigravity_homes() -> list[Path] | None:
    """The homes in ``CLAUDE_EXPLORER_ANTIGRAVITY_HOMES`` (``os.pathsep``-separated), or None."""
    parts = [p for p in os.environ.get(ANTIGRAVITY_HOMES_ENV, "").split(os.pathsep) if p]
    return [Path(p) for p in parts] or None


def files_dir_for(data_dir: Path) -> Path:
    """Where attachments live for a given conversations data directory.

    The default layout puts ``conversations/`` and ``files/`` side by side
    under ``~/.claude-explorer/``. Any other data directory keeps its
    ``files/`` inside it. The fetchers write here and the attachments
    route reads here, so both must use this one rule.
    """
    if data_dir.name == "conversations":
        return data_dir.parent / "files"
    return data_dir / "files"


def legacy_home_dir() -> Path:
    """Return ``~/.claude-exporter/`` (the pre-V1 app dir)."""
    return Path.home() / LEGACY_HOME_DIR_NAME


# Track which legacy CLAUDE_EXPORTER_* env vars we've already warned about
# so we don't spam the log on every read. One warning per var per process.
_warned_legacy_env: set[str] = set()


def read_env(canonical_name: str, legacy_name: str | None = None) -> str | None:
    """Read an env var by its canonical name, with optional legacy fallback.

    Returns the canonical value if set; otherwise the legacy value (with a
    one-shot deprecation warning logged). Returns ``None`` if neither is
    set. Empty strings are treated the same as unset to match the previous
    ``os.environ.get`` + truthiness pattern used throughout the codebase.
    """
    val = os.environ.get(canonical_name)
    if val:
        return val
    if legacy_name is None:
        return None
    legacy_val = os.environ.get(legacy_name)
    if not legacy_val:
        return None
    if legacy_name not in _warned_legacy_env:
        _warned_legacy_env.add(legacy_name)
        log.warning(
            "Env var %s is deprecated; use %s instead. Falling back for now; "
            "support will be removed in the next release.",
            legacy_name,
            canonical_name,
        )
    return legacy_val


def migrate_legacy_data_dir() -> None:
    """One-time migration of ``~/.claude-exporter/`` -> ``~/.claude-explorer/``.

    Called once from the FastAPI lifespan handler at startup, BEFORE
    :func:`get_settings` is invoked for the first time. Skip via
    ``CLAUDE_EXPLORER_SKIP_DATA_DIR_MIGRATION=1`` (or the legacy
    ``CLAUDE_EXPORTER_SKIP_DATA_DIR_MIGRATION=1``) for tests.

    Cases handled:

    * Neither exists: no-op (fresh install — the data dir is created
      lazily by callers using the canonical name).
    * Only canonical exists: no-op (already migrated, or fresh V1 install).
    * Only legacy exists: rename legacy -> canonical via :func:`shutil.move`.
      ``shutil.move`` is ``os.rename`` on the same filesystem (atomic)
      and a copy+remove on cross-filesystem moves (non-atomic but
      reliable).
    * Both exist: warn and prefer the canonical. The legacy dir is left
      untouched so the user can inspect / merge / delete manually.

    Idempotent and safe to call multiple times. Failures (permission
    errors, etc.) are logged at ERROR but do NOT crash startup — the
    legacy fallback in :class:`Settings` keeps the app usable while the
    user resolves the issue.
    """
    if read_env(
        "CLAUDE_EXPLORER_SKIP_DATA_DIR_MIGRATION",
        "CLAUDE_EXPORTER_SKIP_DATA_DIR_MIGRATION",
    ) == "1":
        log.info("Data-dir migration skipped via env var.")
        return

    legacy = legacy_home_dir()
    new = canonical_home_dir()

    if not legacy.exists():
        # Fresh install or already-migrated — nothing to do.
        return

    if new.exists():
        log.warning(
            "Both %s and %s exist. Preferring %s; the legacy directory has "
            "been left in place for manual inspection. Once you're confident "
            "your data has been migrated, you may delete %s.",
            legacy, new, new, legacy,
        )
        return

    # Only legacy exists — perform the rename.
    try:
        shutil.move(str(legacy), str(new))
    except OSError as exc:
        log.error(
            "Failed to migrate data dir %s -> %s: %s. The app will continue "
            "to read from the legacy path via the Settings fallback, but "
            "please move it manually when possible.",
            legacy, new, exc,
        )
        return

    log.info("Migrated data dir %s -> %s", legacy, new)


_TICKET_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _ticket_keys(raw: object) -> dict[str, list[str]]:
    """``{"linear": [...], "jira": [...]}`` with valid upper-case prefixes; anything else is dropped."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[str]] = {}
    for system in ("linear", "jira"):
        keys = raw.get(system)
        if isinstance(keys, list):
            valid = sorted({k.strip().upper() for k in keys if isinstance(k, str)} - {""})
            valid = [k for k in valid if _TICKET_KEY_RE.match(k)]
            if valid:
                out[system] = valid
    return out


_TICKET_HOST_RES = {
    "jira": re.compile(r"^[A-Za-z0-9-]+\.atlassian\.net$"),
    "linear": re.compile(r"^[A-Za-z0-9_-]+$"),
}


def _ticket_hosts(raw: object) -> dict[str, str]:
    """``{"jira": "<site>.atlassian.net", "linear": "<workspace>"}``; an invalid value is dropped."""
    if not isinstance(raw, dict):
        return {}
    return {
        system: raw[system].strip().lower()
        for system, rx in _TICKET_HOST_RES.items()
        if isinstance(raw.get(system), str) and rx.match(raw[system].strip())
    }


class Settings(BaseModel):
    """Application settings."""

    data_dir: Path
    # Root directory for Claude Code session JSONLs. The reader walks
    # ``claude_dir / "projects" / <encoded-cwd> / <uuid>.jsonl``. Override
    # via the CLAUDE_DIR env var (set by the Playwright fixture-mode
    # runner) so contributors without ~/.claude/projects on disk can run
    # the e2e suite against committed synthetic fixtures.
    claude_dir: Path
    # Root directory for the Claude Desktop application's user data. The
    # Cowork reader walks
    # ``claude_desktop_app_dir / "local-agent-mode-sessions" / <deployment>
    # / <org> / local_<uuid>/audit.jsonl`` plus the sibling
    # ``local_<uuid>.json`` sidecar.
    #
    # Override precedence (matches ``claude_dir``):
    #   1. ``CLAUDE_DESKTOP_APP_DIR`` env var (Playwright fixture mode)
    #   2. ``config.json`` ``claude_desktop_app_dir`` key
    #   3. ``platformdirs.user_data_path("Claude")`` (cross-platform default;
    #      e.g. ``~/Library/Application Support/Claude`` on macOS,
    #      ``~/.local/share/Claude`` on Linux,
    #      ``%APPDATA%/Claude`` on Windows).
    claude_desktop_app_dir: Path
    # Root directory of the OpenAI Codex CLI (rollouts, ``session_index.jsonl``,
    # ``state_5.sqlite``). Explorer only reads it. Precedence matches
    # ``claude_dir``: ``CODEX_HOME`` env var, then ``config.json``
    # ``codex_home``, then ``~/.codex``. The supervised watcher has no shell
    # environment, so ``config.json`` is the reliable place for a custom home.
    # The default serves direct ``Settings(...)`` calls; it still reads
    # ``CODEX_HOME`` first, so the test isolation fixture applies to them.
    codex_home: Path = Field(
        default_factory=lambda: Path(
            os.environ.get("CODEX_HOME") or Path.home() / ".codex"
        )
    )
    # Issue #170: the Antigravity homes, in order. Explorer only reads them,
    # and a missing home is not an error. Precedence: the variable
    # ``CLAUDE_EXPLORER_ANTIGRAVITY_HOMES``, then ``config.json``
    # ``antigravity_homes`` (a list of strings), then the defaults.
    antigravity_homes: list[Path] = Field(
        default_factory=lambda: _env_antigravity_homes() or default_antigravity_homes()
    )
    # Layer 1 of PLANS/2026.05.18-config-corruption-safe-mode.md.
    #
    # Set to a one-line, human-readable description of WHY the config
    # parse failed when any present ``config.json`` candidate didn't load
    # cleanly. ``None`` when every present config parsed (or when no
    # config file exists — absence is not corruption).
    #
    # Wire-format note: surfaced verbatim in ``AppConfig`` so the
    # frontend banner can render the path + exception name directly. If
    # multiple candidates fail (canonical AND legacy both corrupt), they
    # are joined with `` | `` in load-order. Format per failure:
    # ``f"{path}: {type(exc).__name__}: {exc}"``.
    #
    # Invariant pinned by the L1 test slab
    # (``test_settings_corrupt_reason.py``): set even when a later
    # candidate parses cleanly. The "premature break" Critic-pin test
    # ensures ``data_dir`` still resolves from the working candidate;
    # this field surfaces the broken one to the user so the silent
    # data-dir orphaning failure mode can't recur.
    config_corrupt_reason: str | None = None
    # Plan D13: the resolved ``data_dir`` that the user allowed Explorer to
    # write in although a cloud client syncs it (``config.json`` only, never
    # an env var). A moved ``data_dir`` no longer matches, so the gate closes
    # again. See ``backend/write_gate.py``.
    allow_writes_in_cloud_sync: str | None = None
    # Issue #93: the Linear and Jira key prefixes that count as tickets in
    # text and branches (``config.json`` "ticket_keys"); empty = off.
    ticket_keys: dict[str, list[str]] = {}
    # Issue #93: {"jira": "<site>.atlassian.net", "linear": "<workspace>"}; the
    # "Open in Jira/Linear" link uses it instead of the URLs in messages.
    ticket_hosts: dict[str, str] = {}
    # Issue #92: the shared sync folder (``config.json`` only, absolute).
    # Each machine writes only ``machines/<its id>/`` there.
    shared_archive_dir: Path | None = None
    # D13 for the shared folder: the resolved shared folder that the user
    # allowed Explorer to write in although a cloud client syncs it.
    allow_writes_in_shared_archive: str | None = None

    @classmethod
    def load(cls) -> "Settings":
        """Load settings from environment or config file.

        Defaults to ``~/.claude-explorer/conversations``. If that dir
        doesn't exist but the legacy ``~/.claude-exporter/conversations``
        does (e.g., the lifespan migration has not yet run, or the user
        invoked a CLI before the server started), we fall back to the
        legacy path so the app is never staring at an empty default
        directory while the user's real data sits next door.
        """
        env_data_dir = read_env(
            "CLAUDE_EXPLORER_DATA_DIR", "CLAUDE_EXPORTER_DATA_DIR"
        )
        env_claude_dir = os.environ.get("CLAUDE_DIR")
        env_claude_desktop_app_dir = os.environ.get("CLAUDE_DESKTOP_APP_DIR")
        env_codex_home = os.environ.get("CODEX_HOME")

        # Check config file (used as fallback for fields not set via env).
        # Prefer the canonical location; fall back to the legacy location
        # for users whose lifespan migration has not yet renamed the dir.
        config_data_dir: Path | None = None
        config_claude_dir: Path | None = None
        config_claude_desktop_app_dir: Path | None = None
        config_codex_home: Path | None = None
        config_antigravity_homes: list[Path] | None = None
        allow_writes_in_cloud_sync: str | None = None
        ticket_keys: dict[str, list[str]] = {}
        ticket_hosts: dict[str, str] = {}
        shared_archive_dir: Path | None = None
        allow_writes_in_shared_archive: str | None = None
        # Layer 1 (2026-05-18): accumulate per-candidate parse failures.
        # Joined with `` | `` into ``config_corrupt_reason`` at the bottom
        # of ``load``. The list is empty in the happy path (no parse
        # failures), which collapses to ``None`` for the field — keeping
        # the wire-format optionality cleanly representable.
        corruption_reasons: list[str] = []
        for config_path in (
            canonical_home_dir() / "config.json",
            legacy_home_dir() / "config.json",
        ):
            if not config_path.exists():
                continue
            # Hunt-config-parse (2026-05-18 broad sweep): a corrupt
            # config.json (editor crash mid-save, truncated JSON, non-dict
            # root) MUST NOT crash boot — otherwise the user has no UI to
            # recover and is stuck deciphering a stack trace. Catch
            # JSONDecodeError + OSError (TOCTOU between exists() and open(),
            # permission denied) + TypeError (subscript on non-dict root)
            # + ValueError (catches UnicodeDecodeError on non-UTF-8 files,
            # flagged by Python Expert Council 2026-05-19 as a Windows-
            # path-default-encoding gap). We do NOT catch bare ``Exception``
            # (catalog #4).
            #
            # Council Critic 2026-05-18 §2: ``break`` on error would
            # silently default when a valid legacy config sits right next
            # door. On parse failure we ``continue`` to the next candidate
            # so the legacy fallback still works — AND (Layer 1) we
            # record the failure in ``corruption_reasons`` so the
            # corruption surfaces to the UI banner even when fallback
            # succeeds.
            try:
                # ``encoding="utf-8"`` is explicit so cross-platform
                # behavior is identical: on Windows the default would be
                # CP1252 and a valid UTF-8 config with non-ASCII bytes
                # in (e.g.) a directory path would raise
                # UnicodeDecodeError before reaching the JSON parser.
                with open(config_path, encoding="utf-8") as f:
                    parsed = json.load(f)
                if not isinstance(parsed, dict):
                    log.warning(
                        "Config file %s root is not a JSON object; ignoring.",
                        config_path,
                    )
                    corruption_reasons.append(
                        f"{config_path}: root is not a JSON object"
                    )
                    continue
                if "data_dir" in parsed:
                    config_data_dir = Path(parsed["data_dir"])
                if "claude_dir" in parsed:
                    config_claude_dir = Path(parsed["claude_dir"])
                if "claude_desktop_app_dir" in parsed:
                    config_claude_desktop_app_dir = Path(
                        parsed["claude_desktop_app_dir"]
                    )
                if "codex_home" in parsed:
                    config_codex_home = Path(parsed["codex_home"])
                homes = parsed.get("antigravity_homes")
                if isinstance(homes, list) and homes and all(isinstance(h, str) and h for h in homes):
                    config_antigravity_homes = [Path(h) for h in homes]
                elif homes is not None:
                    log.warning("config.json antigravity_homes must be a list of paths; ignored.")
                if isinstance(parsed.get("allow_writes_in_cloud_sync"), str):
                    allow_writes_in_cloud_sync = parsed["allow_writes_in_cloud_sync"]
                ticket_keys = _ticket_keys(parsed.get("ticket_keys"))
                ticket_hosts = _ticket_hosts(parsed.get("ticket_hosts"))
                shared = parsed.get("shared_archive_dir")
                if isinstance(shared, str) and shared:
                    # W3: the normal form, also when config.json has the \\?\ form.
                    shared_archive_dir = Path(display_path(shared))  # checked (and logged) below
                if isinstance(parsed.get("allow_writes_in_shared_archive"), str):
                    allow_writes_in_shared_archive = parsed["allow_writes_in_shared_archive"]
                break
            except (json.JSONDecodeError, OSError, TypeError, ValueError) as exc:
                log.warning(
                    "Failed to parse config %s: %s. "
                    "Using defaults; fix the file and restart to apply.",
                    config_path,
                    exc,
                )
                # Reason format: path-first so the banner can render the
                # actionable "fix this exact file" line; exception class
                # name preserves the JSONDecodeError "line N column N"
                # detail that's the most actionable signal for the user.
                corruption_reasons.append(
                    f"{config_path}: {type(exc).__name__}: {exc}"
                )
                continue

        # Default data dir: canonical first; legacy as last-resort
        # fallback so a startup that bypassed migration still finds data.
        default_data_dir = canonical_home_dir() / "conversations"
        legacy_data_dir = legacy_home_dir() / "conversations"
        if (
            env_data_dir is None
            and config_data_dir is None
            and not default_data_dir.exists()
            and legacy_data_dir.exists()
        ):
            chosen_default = legacy_data_dir
        else:
            chosen_default = default_data_dir

        data_dir = (
            Path(env_data_dir)
            if env_data_dir
            else config_data_dir
            if config_data_dir
            else chosen_default
        )
        claude_dir = (
            Path(env_claude_dir)
            if env_claude_dir
            else config_claude_dir
            if config_claude_dir
            else Path.home() / ".claude"
        )
        # Cowork app dir: env → config → platformdirs default.
        # ``platformdirs.user_data_path("Claude")`` resolves to the
        # platform-correct Claude Desktop user-data directory
        # (``~/Library/Application Support/Claude`` on macOS, etc.).
        claude_desktop_app_dir = (
            Path(env_claude_desktop_app_dir)
            if env_claude_desktop_app_dir
            else config_claude_desktop_app_dir
            if config_claude_desktop_app_dir
            else platformdirs.user_data_path("Claude")
        )
        # Issue #92, S4: the same rule as PUT /api/machines/shared-folder. A
        # shared folder in or around the data folder would let the copy reach
        # the archive itself, so the setting is ignored.
        if shared_archive_dir is not None and not _shared_dir_ok(shared_archive_dir, data_dir):
            log.warning(
                "config.json shared_archive_dir %s is ignored: it must be an absolute "
                "folder outside the data folder %s, and no name in it may end in a dot "
                "or a space.", shared_archive_dir, data_dir,
            )
            shared_archive_dir = None
        codex_home = (
            Path(env_codex_home)
            if env_codex_home
            else config_codex_home
            if config_codex_home
            else Path.home() / ".codex"
        )
        return cls(
            data_dir=data_dir,
            claude_dir=claude_dir,
            claude_desktop_app_dir=claude_desktop_app_dir,
            codex_home=codex_home,
            antigravity_homes=(
                _env_antigravity_homes() or config_antigravity_homes or default_antigravity_homes()
            ),
            allow_writes_in_cloud_sync=allow_writes_in_cloud_sync,
            ticket_keys=ticket_keys,
            ticket_hosts=ticket_hosts,
            shared_archive_dir=shared_archive_dir,
            allow_writes_in_shared_archive=allow_writes_in_shared_archive,
            config_corrupt_reason=(
                " | ".join(corruption_reasons) if corruption_reasons else None
            ),
        )


def _shared_dir_ok(shared: Path, data_dir: Path) -> bool:
    """An absolute folder outside the data folder, also after ``realpath`` (#92, S4).

    No name in it may end in a dot or a space.
    """
    if not shared.is_absolute():
        return False
    # Windows drops a trailing dot or space of a name ("C:\\data." is "C:\\data"), but the
    # \\?\ form that real_path resolves keeps it, so such a name is refused on every platform.
    if has_trailing_dot_or_space(shared):
        return False
    # W4: both forms of a Windows path (with or without the \\?\ prefix) give one answer.
    pairs = (
        (Path(display_path(shared)), Path(display_path(data_dir))),
        (Path(real_path(shared)), Path(real_path(data_dir))),
    )
    for s, d in pairs:
        if s == d or s.is_relative_to(d) or d.is_relative_to(s):
            return False
    return True


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings.load()
