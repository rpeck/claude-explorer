"""Export router."""

import asyncio
import io
import logging
import re
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from ..cc_subagents import AGENT_ID_PATTERN
from ..deps import get_store
from ..export import (
    conversation_to_markdown,
    create_markdown_bundle,
    create_markdown_zip,
    create_pdf,
    sanitize_filename,
    without_code_runs,
)
from ..store import ConversationStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=["export"])


def _load(store: ConversationStore, uuid: str, agent_id: str | None):
    """The session, or its subagent transcript ``agent_id`` (issue #96)."""
    if agent_id is None:
        return store.get_conversation(uuid)
    return store.get_agent_conversation(uuid, agent_id, internal=True)  # internal runs export (IR3)


def _file_stem(conversation, agent_id: str | None) -> str:
    """The export file name; an agent transcript's name holds its id (issue #96)."""
    stem = sanitize_filename(conversation.name)
    return f"{stem}-{agent_id}" if agent_id else stem


def _content_disposition(filename: str) -> str:
    """An ASCII ``filename`` plus an RFC 5987 ``filename*`` with the UTF-8 name.

    HTTP headers are Latin-1, so a title with an em dash, an emoji, or CJK
    text in a plain ``filename`` raised UnicodeEncodeError (HTTP 500).
    """
    ascii_name = re.sub(r"[^\x20-\x7e]", "_", filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


# WeasyPrint PDF renders take 2-10s for typical conversations and can
# spike higher on very long ones with many images. 30s is a generous
# ceiling that surfaces pathological cases as a 504 (frontend Task A5
# turns this into a toast) rather than hanging the request indefinitely.
#
# Concurrency note: ``asyncio.to_thread`` uses the event loop's default
# ThreadPoolExecutor (~32 workers). For the V1 single-user local-hosted
# deployment model this is fine. If telemetry ever shows concurrent PDF
# renders in the wild, swap to a dedicated bounded executor to prevent
# CPU/RAM exhaustion from timeout-and-abandoned render threads.
PDF_RENDER_TIMEOUT_SECONDS = 30.0

#: Issue #96: export one subagent transcript of the session instead.
_AGENT_ID_QUERY = Query(
    None,
    pattern=AGENT_ID_PATTERN,
    description="Export this subagent transcript of the session (issue #96).",
)


@router.get(
    "/conversations/{uuid}/export/markdown",
    summary="Export a conversation as a Markdown document",
    responses={200: {"content": {"text/markdown": {}}}},
)
async def export_markdown(
    uuid: str,
    include_tools: bool = True,
    include_code_mode: bool = Query(
        False,
        description="When true, Code Mode runs are in the export (issue #90; the Show Code Mode toggle).",
    ),
    include_compact: bool = Query(
        False,
        description=(
            "When false (default), /compact summaries collapse to a "
            "single-line indicator and the trigger row is dropped. "
            "When true, both render verbatim. Mirrors the user "
            "preference 'export.includeCompactContent'."
        ),
    ),
    agent_id: str | None = _AGENT_ID_QUERY,
    store: ConversationStore = Depends(get_store),
) -> Response:
    """Export a conversation as Markdown."""
    conversation = _load(store, uuid, agent_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not include_code_mode:
        conversation = without_code_runs(conversation)

    content = conversation_to_markdown(
        conversation, include_tools, include_compact=include_compact
    )
    filename = f"{_file_stem(conversation, agent_id)}.md"

    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.get(
    "/conversations/{uuid}/export/markdown-bundle",
    summary="Export a conversation as a self-contained Markdown+images zip",
    responses={200: {"content": {"application/zip": {}}}},
)
async def export_markdown_bundle(
    uuid: str,
    include_tools: bool = True,
    include_code_mode: bool = Query(
        False,
        description="When true, Code Mode runs are in the export (issue #90; the Show Code Mode toggle).",
    ),
    include_compact: bool = Query(
        False,
        description=(
            "When false (default), /compact summaries collapse to a "
            "single-line indicator and the trigger row is dropped. "
            "When true, both render verbatim. Mirrors the user "
            "preference 'export.includeCompactContent'."
        ),
    ),
    dialect: Literal["commonmark", "obsidian"] = Query(
        "commonmark",
        description="Markdown dialect: 'commonmark' for ![alt](path), 'obsidian' for ![[path]] wikilinks",
    ),
    agent_id: str | None = _AGENT_ID_QUERY,
    store: ConversationStore = Depends(get_store),
) -> Response:
    """Issue #4 — Bundle a conversation as a self-contained zip
    (Markdown + ``images/`` directory).

    Replaces the dangling ``/api/...`` image URLs in the plain
    Markdown export with bundled copies under ``images/<filename>``,
    so the user can email the zip to a colleague who doesn't have
    Claude Explorer running.

    Currently bundles Claude Code images (inline base64 + on-disk
    ``[Image: source: <path>]`` markers). Desktop ``Message.files[]``
    previews require an authenticated proxy fetch and remain
    out-of-scope; the bundled .md surfaces them as a footnote.
    """
    conversation = _load(store, uuid, agent_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not include_code_mode:
        conversation = without_code_runs(conversation)

    bundle = create_markdown_bundle(
        conversation,
        include_tools=include_tools,
        include_compact=include_compact,
        dialect=dialect,
    )
    filename = f"{_file_stem(conversation, agent_id)}.zip"
    return Response(
        content=bundle,
        media_type="application/zip",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.get(
    "/conversations/{uuid}/export/pdf",
    summary="Export a conversation as a PDF (WeasyPrint; 30s timeout)",
    responses={
        200: {"content": {"application/pdf": {}}},
        504: {"description": "PDF render exceeded the configured timeout"},
    },
)
async def export_pdf(
    uuid: str,
    include_tools: bool = True,
    include_code_mode: bool = Query(
        False,
        description="When true, Code Mode runs are in the export (issue #90; the Show Code Mode toggle).",
    ),
    include_compact: bool = Query(
        False,
        description=(
            "When false (default), /compact summaries collapse to a "
            "single-line indicator and the trigger row is dropped. "
            "When true, both render verbatim. Mirrors the user "
            "preference 'export.includeCompactContent'."
        ),
    ),
    agent_id: str | None = _AGENT_ID_QUERY,
    store: ConversationStore = Depends(get_store),
) -> Response:
    """Export a conversation as PDF.

    WeasyPrint renders are CPU-bound (CFFI to libpango/libcairo, which
    releases the GIL during the heavy native work) and take 2-10s for
    typical conversations. Running ``create_pdf`` directly inside the
    async route handler would pin the event loop for the full render
    and queue every other request behind it. We offload to a worker
    thread via ``asyncio.to_thread`` and bound the wait with
    ``asyncio.timeout`` so a runaway render returns ``504`` instead of
    hanging the client indefinitely.

    Cancellation caveat: ``asyncio.timeout`` cancels the awaiting task
    but cannot kill the worker thread. The thread keeps running until
    WeasyPrint returns; its result and the captured ``conversation`` /
    HTML buffer are then GC'd. We do not own any tempfile or BytesIO
    handle at this layer, so there is no caller-side cleanup needed on
    the timeout path.
    """
    conversation = _load(store, uuid, agent_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not include_code_mode:
        conversation = without_code_runs(conversation)

    try:
        async with asyncio.timeout(PDF_RENDER_TIMEOUT_SECONDS):
            pdf_bytes = await asyncio.to_thread(
                create_pdf, conversation, include_tools, include_compact
            )
    except TimeoutError:
        raise HTTPException(
            status_code=504,
            detail=(
                f"PDF render exceeded {PDF_RENDER_TIMEOUT_SECONDS:.0f}s timeout. "
                "Try exporting as Markdown instead."
            ),
        )
    except RuntimeError:
        # Council code-review B1 (2026-05-21): do NOT leak raw
        # exception text to the client. WeasyPrint RuntimeError
        # messages frequently embed local file paths
        # (``/Users/<name>/.claude-explorer/...``), library
        # internals (cairo / pango), and other server-side detail —
        # CWE-200 information disclosure for a portfolio-piece app.
        # Log the real exception server-side (`exc_info=True`) so
        # operators can still diagnose; return a static
        # user-actionable message mirroring the timeout branch
        # above so the frontend toast tells the user the recovery
        # path (try Markdown export).
        logger.exception("PDF export failed for conversation %s", uuid)
        raise HTTPException(
            status_code=500,
            detail=(
                "PDF export failed due to an internal error. "
                "Try exporting as Markdown instead, or check the "
                "server logs for details."
            ),
        )

    filename = f"{_file_stem(conversation, agent_id)}.pdf"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.get(
    "/export/all/markdown",
    summary="Export all conversations as a Markdown zip archive",
    responses={200: {"content": {"application/zip": {}}}},
)
async def export_all_markdown(
    include_code_mode: bool = Query(False, description="When true, Code Mode runs are in the export (issue #90)."),
    include_compact: bool = Query(
        False,
        description=(
            "When false (default), /compact summaries collapse to a "
            "single-line indicator and the trigger row is dropped. "
            "When true, both render verbatim. Mirrors the user "
            "preference 'export.includeCompactContent'."
        ),
    ),
    store: ConversationStore = Depends(get_store),
) -> StreamingResponse:
    """Export all conversations as a ZIP of Markdown files.

    Empty-corpus contract (C6 (c)): the route never 404s on an empty
    data dir. The fresh-install state (no fetches yet) is a legitimate
    user path — clicking "Export all" before the first fetch should
    download a self-explanatory zip (single README) instead of an
    error. ``create_markdown_zip([])`` owns that stub.
    """
    # Get all conversations with full details
    conversations = []
    for summary in store.list_conversations():
        detail = store.get_conversation(summary.uuid)
        if detail:
            conversations.append(detail if include_code_mode else without_code_runs(detail))

    zip_bytes = create_markdown_zip(conversations, include_compact=include_compact)

    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="conversations.zip"'},
    )