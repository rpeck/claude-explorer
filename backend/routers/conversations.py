"""Conversations router."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from ..cc_steps import DEFAULT_LIMIT
from ..cc_subagents import AGENT_ID_PATTERN
from ..deps import get_store
from ..models import (
    ConversationDetail,
    ConversationListItem,
    ConversationTree,
    StepsPage,
    SubagentGraph,
)
from ..responses import OrjsonResponse
from ..sources.ids import SourceFilter
from ..store import ConversationStore

router = APIRouter(prefix="/conversations", tags=["conversations"])


# OrjsonResponse on the list endpoint cuts serialization of the ~1 MB
# sidebar payload from ~500 ms (Pydantic-via-stdlib-json) to ~30 ms.
# orjson handles datetimes natively, so the response models need no
# special shape handling.
#
# The list endpoint serializes the SKINNY `ConversationListItem` shape
# (backend/models.py) — `summary`, `human_message_count`, and `git_branch`
# are intentionally dropped from each row to shrink the wire payload.
# The router still asks the store for the FULL `ConversationSummary[]`
# because the server-side `?search=` filter inside
# `store.list_conversations` matches against `summary`. The skinny
# projection happens AFTER the filter / sort / subagent expansion, so
# search behavior is unchanged. See PLANS/SPLIT_CONVERSATION_SCHEMA.md.
@router.get(
    "",
    response_model=list[ConversationListItem],
    response_class=OrjsonResponse,
    summary="List conversations with optional filtering, sorting, and search",
)
async def list_conversations(
    search: str | None = Query(None, description="Search in name/summary"),
    starred: bool | None = Query(None, description="Filter by starred status"),
    model: str | None = Query(None, description="Filter by model"),
    source: SourceFilter = Query(  # noqa: B008  (ruff treats only a bare Literal as immutable)
        "all", description="Filter by source (all, CLAUDE_AI, CLAUDE_CODE)"
    ),
    sort: Literal["updated_at", "created_at", "name", "project"] = Query(
        "updated_at", description="Sort field"
    ),
    sort_order: Literal["asc", "desc"] = Query(
        "desc", description="Sort order (asc or desc)"
    ),
    include_phantom: bool = Query(
        False, description="Include phantom sessions (local command artifacts)"
    ),
    include_subagents: bool = Query(
        False, description="Include subagent session details in response"
    ),
    organization_id: str | None = Query(
        None, description="Filter by organization (workspace) UUID"
    ),
    show_archived: bool = Query(
        False,
        description=(
            "Include archived sessions (currently only meaningful for "
            "CLAUDE_COWORK; Desktop + CC have no archived flag). When "
            "false (default), Cowork sessions with sidecar.isArchived "
            "true are hidden."
        ),
    ),
    store: ConversationStore = Depends(get_store),
) -> list[ConversationListItem]:
    """List all conversations with optional filtering."""
    full = store.list_conversations(
        search=search,
        starred=starred,
        model=model,
        source=source,
        sort=sort,
        sort_order=sort_order,
        include_phantom=include_phantom,
        include_subagents=include_subagents,
        organization_id=organization_id,
        show_archived=show_archived,
    )
    # Pydantic v2 from_attributes=True projects the fuller
    # ConversationSummary into the skinny ConversationListItem without
    # copying the dropped fields (summary, human_message_count,
    # git_branch). The cost is microseconds per row at ~1k rows —
    # well inside the post-Phase-1 ~80 ms warm budget.
    return [
        ConversationListItem.model_validate(s, from_attributes=True)
        for s in full
    ]


@router.get(
    "/{uuid}",
    response_model=ConversationDetail,
    response_class=OrjsonResponse,
    summary="Get a single conversation, optionally on a specific branch",
)
async def get_conversation(
    uuid: str,
    leaf: str | None = Query(None, description="Override active branch leaf UUID"),
    store: ConversationStore = Depends(get_store),
) -> OrjsonResponse:
    """Get a single conversation by UUID, optionally on a specific branch.

    W3+W4 (2026-05-23): the route bypasses FastAPI's default Pydantic
    encoder by returning ``OrjsonResponse(content=cached_dict)``
    directly. The dict cache in :func:`backend.store.get_conversation_dict`
    saves the ~186 ms Pydantic rebuild on warm hits, AND the
    OrjsonResponse layer saves the ~70 ms stdlib-json encode.

    ``response_model=ConversationDetail`` is kept ON THE DECORATOR
    purely for OpenAPI schema generation — FastAPI skips its serialization
    pipeline whenever the handler returns a Response object directly.
    """
    conversation = store.get_conversation_dict(uuid, leaf_override=leaf)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return OrjsonResponse(content=conversation)


@router.get(
    "/{uuid}/subagents",
    response_model=SubagentGraph,
    response_class=OrjsonResponse,
    summary="Get the subagent graph of a conversation",
)
async def get_subagent_graph(
    uuid: str,
    resolve: str | None = Query(
        None, pattern=AGENT_ID_PATTERN,
        description="A node (agent id, workflow run id, Codex thread uuid) whose ancestry to read",
    ),
    store: ConversationStore = Depends(get_store),
) -> OrjsonResponse:
    """Issue #46 (P1-13): the ``SubagentGraph`` of the session.

    Any Codex thread of a tree gives its root's graph; Desktop gives an empty
    graph. ``resolve`` must name a node of this graph (else 404): the agent is
    found through the graph, never from a path built from the request.
    """
    # P1-29: pass the store's fork-link index here (links=...); None reads the project folder.
    graph = store.subagent_graph(uuid, resolve, links=None)
    if graph is None:
        raise HTTPException(status_code=404, detail="Conversation or agent not found")
    return OrjsonResponse(content=graph.model_dump(mode="json"))


@router.get(
    "/{uuid}/steps",
    response_model=StepsPage,
    response_class=OrjsonResponse,
    summary="Get one page of the tool calls of a conversation or one of its agents",
)
async def get_steps(
    uuid: str,
    agent_id: str | None = Query(None, pattern=AGENT_ID_PATTERN, description="The agent; none = the root's own calls"),
    cursor: str | None = Query(None, max_length=32, description="A page's cursor_before or cursor_after"),
    limit: int = Query(DEFAULT_LIMIT, description="Items per page (1 to 200)"),
    from_: Literal["end"] | None = Query(None, alias="from", description="end: the last page first"),
    batch: str | None = Query(None, max_length=200, description="Page the calls of this one batch (parallel_group)"),
    store: ConversationStore = Depends(get_store),
) -> OrjsonResponse:
    """Issue #46 (P1-13): the ``StepsPage`` (models.md §4.12-§4.14). A bad cursor is 400."""
    try:
        page = store.steps_page(uuid, agent_id, cursor=cursor, limit=limit, from_end=from_ == "end", batch=batch)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad steps cursor") from None
    if page is None:
        raise HTTPException(status_code=404, detail="Conversation or agent not found")
    return OrjsonResponse(content=page.model_dump(mode="json"))


@router.get(
    "/{uuid}/subagents/{agent_id}",
    response_model=ConversationDetail,
    response_class=OrjsonResponse,
    summary="Get one subagent transcript (or internal run, or ghost) of a session",
)
async def get_subagent_transcript(
    uuid: str,
    agent_id: str = Path(..., pattern=AGENT_ID_PATTERN),
    store: ConversationStore = Depends(get_store),
) -> OrjsonResponse:
    """Issue #96: the agent transcript, ``ConversationDetail``-shaped.

    ``uuid`` is the session's and ``agent_id`` is set (plan §4.5). The agent
    is found only through the session's discovery and graph, never from a
    path built from the request; an unknown agent, or a file outside the
    session's project directory, gives 404. Issue #46: an internal run opens
    with ``is_internal``; a ghost gives 200 with ``transcript_state: "missing"``.
    """
    detail = store.get_agent_conversation_dict(uuid, agent_id, internal=True)
    if detail is None:
        raise HTTPException(status_code=404, detail="Subagent transcript not found")
    return OrjsonResponse(content=detail)


@router.get(
    "/{uuid}/tree",
    response_model=ConversationTree,
    summary="Get the full message tree for a conversation (all branches)",
)
async def get_conversation_tree(
    uuid: str,
    store: ConversationStore = Depends(get_store),
) -> ConversationTree:
    """Get the full message tree for a conversation."""
    try:
        tree = store.get_conversation_tree(uuid)
        if not tree:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return tree
    except RecursionError:
        raise HTTPException(
            status_code=422,
            detail="Conversation has too many messages for tree visualization"
        )