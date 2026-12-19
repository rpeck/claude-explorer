"""Pydantic models for the API."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, SerializerFunctionWrapHandler, model_serializer

from .session_state import SessionState
from .sources.ids import SourceId

# Issue #90. How an inner call was linked to its Code Mode script.
LinkSource = Literal["transcript_field", "hook_log", "exclusive_window", "caller_field"]


class CodeRunCall(BaseModel):
    """One tool call that a Code Mode script made."""

    id: str
    name: str
    input: dict[str, Any] | None = None
    result: str = ""
    is_error: bool = False
    refused: bool = False
    code_run_parent: str
    link_source: LinkSource
    # The earlier calls whose output is in this call's input (backend/code_run_flow.py).
    inputs_from: list[int] = Field(default_factory=list)


class CodeRun(BaseModel):
    """A Code Mode run: Claude Code ``REPL`` or Codex ``exec`` (issue #90)."""

    language: str = "javascript"
    code: str = ""
    line_count: int = 0
    description: str | None = None
    status: Literal["completed", "failed", "terminated", "running", "unknown"] = "unknown"
    background: bool = False
    # What went back to the model: the returned value, the output, the error.
    result: str | None = None
    stdout: str | None = None
    stderr: str | None = None
    error: str | None = None
    refused: str | None = None
    # Claude Code's note when it cut a long output; it names the file with the uncut text.
    uncut_output_note: str | None = None
    inner_calls: list[CodeRunCall] = Field(default_factory=list)
    # The calls whose output is in what the run returned to the model.
    returned_from: list[int] = Field(default_factory=list)
    # Images and documents (base64 ``image`` and ``document`` blocks) that went back with the run.
    media: list["ContentBlock"] = Field(default_factory=list)


# Issue #90: left out of the JSON when empty, so other blocks keep their shape.
_CODE_MODE_FIELDS = ("code_run", "from_code_mode", "ambiguous_with", "peer_ref", "subagent_ref")


class PeerRef(BaseModel):
    """The other side of a message between sessions (issue #91).

    ``link_state``: "linked" (the other session is in the archive), "not_in_archive",
    or "unknown" (the search index cannot answer).
    """

    kind: Literal["sent", "received", "idle_notice"]
    #: The Claude Code key. None for Codex and for idle notices.
    msg_id: str | None = None
    #: The other side: a session name, or a Codex agent path such as "/root".
    name: str | None = None
    conversation_uuid: str | None = None
    #: None for a link at session level only.
    message_uuid: str | None = None
    title: str | None = None
    link_state: Literal["linked", "not_in_archive", "unknown"] = "unknown"
    #: Claude Code received: ``origin.fromMode``.
    mode: str | None = None
    #: Received only: "Sent because of", the sender's prompt that led to the send.
    because_text: str | None = None
    because_message_uuid: str | None = None
    #: Idle notice only: the asker's own message that holds the notify_when_idle send.
    notify_message_uuid: str | None = None


class PeerSession(BaseModel):
    """One entry of the "Messages with:" row (issue #91)."""

    conversation_uuid: str | None = None
    name: str | None = None
    title: str | None = None
    link_state: Literal["linked", "not_in_archive", "unknown"] = "unknown"


# ---------------------------------------------------------------------------
# Issue #46 Phase 1: subagents, internal runs, forks, and continuations.
# The contract: PLANS/contracts/46-phase1/models.md. Every field that this
# issue adds to an older model is left out of the JSON at its default
# (``exclude_if`` or the models' own serializers), so today's output is unchanged.
# ---------------------------------------------------------------------------


def _omit_none(value: Any) -> bool:
    return value is None


def _omit_empty(value: Any) -> bool:
    """False and [] (and None): the default of a flag or a list."""
    return value is None or value is False or value == []


#: Where the values of an invocation came from (plan §4.3). Never added together.
UsageSource = Literal["tool_result", "task_notification"]
#: The outcomes the backend knows. A new raw status text passes through as itself,
#: so ``outcome`` is a plain ``str``. "launched" shows as "launched; completion not observed".
KNOWN_OUTCOMES: tuple[str, ...] = ("completed", "failed", "killed", "interrupted", "launched", "unknown")
TranscriptState = Literal["present", "missing"]
#: ``compact``: Claude Code ``acompact-*`` and Codex compact threads. ``aside_question``: Claude Code.
InternalKind = Literal["compact", "aside_question"]
SubagentNodeKind = Literal["agent", "workflow", "internal", "fork", "continued", "ghost"]
SubagentEdgeKind = Literal["spawned", "member", "messaged", "forked", "continued"]


class InvocationUsage(BaseModel):
    """The usage that one invocation reports. ``None`` = unknown, never 0."""

    total_tokens: int | None = None
    tool_uses: int | None = None
    duration_ms: int | None = None
    source: UsageSource | None = None


class Invocation(BaseModel):
    """One Agent/Task call, Codex ``spawn_agent`` call, or SendMessage to an agent (plan §4.3)."""

    tool_use_id: str
    prompt_id: str | None = None
    #: ``spawn``: the call that started the agent. ``message``: a SendMessage to it.
    kind: Literal["spawn", "message"]
    #: One of ``KNOWN_OUTCOMES``, or the raw status text if it is new.
    outcome: str = "unknown"
    usage: InvocationUsage | None = None


class TaskNotification(BaseModel):
    """A Claude Code ``<task-notification>`` row for a known agent, parsed before #76's tag strip."""

    #: ``<task-id>``: the agent id.
    task_id: str
    tool_use_id: str | None = None
    #: ``<status>``, raw.
    status: str
    summary: str | None = None
    result: str | None = None
    usage: InvocationUsage | None = None


class TranscriptLocator(BaseModel):
    """Names a transcript, or a message in it (plan §4.5). ``agent_id`` None = the session itself."""

    session_uuid: str
    agent_id: str | None = None
    message_uuid: str | None = None


class SubagentRef(BaseModel):
    """The link on an Agent, Task, SendMessage, Workflow, or Codex ``spawn_agent`` block (plan §4.6).

    The target fields are set only for a verified link, never from a description or a prompt.
    """

    agent_type: str | None = None
    description: str | None = None
    #: This call's own invocation: its outcome and usage.
    invocation: Invocation | None = None
    agent_id: str | None = None
    run_id: str | None = None
    #: Codex: the child thread.
    conversation_uuid: str | None = None
    #: The target agent's meta has ``isFork: true`` (the "forked" badge, plan §10 U-m).
    is_fork: bool | None = Field(default=None, exclude_if=_omit_none)
    #: ``missing`` for a ghost: the call names an agent whose transcript is gone.
    transcript_state: TranscriptState | None = Field(default=None, exclude_if=_omit_none)
    #: The agent's final report: the text of the paired tool result, when the files hold it.
    result: str | None = Field(default=None, exclude_if=_omit_none)


class ConversationLink(BaseModel):
    """A link to another conversation: a fork or a continuation, before or after."""

    uuid: str
    title: str | None = None
    #: The fork point, when it is known.
    message_uuid: str | None = None


# ---------------------------------------------------------------------------


class ContentBlock(BaseModel):
    """A content block within a message.

    Anthropic content-block linking (``id`` and ``tool_use_id``) is
    preserved through the parse — the MCP ``get_messages`` tool surfaces
    these so an external caller can pair parallel tool_use calls to
    their tool_result back-references. Both fields are optional because
    legacy fixtures and non-tool blocks don't carry them.
    """

    type: str  # text | tool_use | tool_result | image
    text: str | None = None
    name: str | None = None  # for tool_use
    input: dict[str, Any] | None = None  # for tool_use
    content: list["ContentBlock"] | None = None  # for tool_result
    # for type == "image": Claude Code's inline base64 shape is
    # {"type": "image", "source": {"type": "base64", "media_type": "...", "data": "..."}}.
    # claude.ai sometimes uses {"type": "image", "source": {"type": "url", "url": "..."}}.
    source: dict[str, Any] | None = None
    # Anthropic content-block IDs. ``id`` is set on ``tool_use`` blocks;
    # ``tool_use_id`` is the back-reference on the matching
    # ``tool_result`` block. Pair calls to results by matching these
    # — positional adjacency is NOT reliable (parallel calls return
    # out of order, some may be missing).
    id: str | None = None
    tool_use_id: str | None = None
    # Issue #90. ``code_run`` is set on a block of type "code_run".
    # ``from_code_mode`` marks a tool call that a script made but that has no
    # exact link; ``ambiguous_with`` names the runs that were open (Codex).
    code_run: CodeRun | None = None
    from_code_mode: bool | None = None
    ambiguous_with: list[str] | None = None
    # Issue #91: a SendMessage call or a Codex agent message, and its other side.
    peer_ref: PeerRef | None = None
    # Issue #46: the agent, workflow, or Codex child that this call names.
    subagent_ref: SubagentRef | None = None

    @model_serializer(mode="wrap")
    def _drop_empty_code_mode_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for key in _CODE_MODE_FIELDS:
            if data.get(key) is None:
                data.pop(key, None)
        return data


CodeRun.model_rebuild()  # resolves ``media: list["ContentBlock"]``


class Message(BaseModel):
    """A single message in a conversation.

    Pydantic↔TS contract note (Task B, 2026-05-18): fields with
    Pydantic defaults below (``content``, ``attachments``, ``files``,
    ``files_v2``, ``is_command_marker``, ``is_prelude``,
    ``assistant_canned_response_consumed``) are ALWAYS emitted on
    the wire — the default is applied at construction so the JSON
    key is always present. The frontend ``Message`` interface in
    ``frontend/src/lib/types.ts`` marks several of these as optional
    (``?:``) to keep frontend mock construction friction-free; this
    is a defensive-direction lie (TS wider than runtime). Consumers
    using ``?? false`` / ``?? []`` are safe. Do NOT remove the
    Pydantic defaults to "match TS optionality" — that would change
    the wire shape and require a coordinated TS+BE update.
    """

    uuid: str
    sender: Literal["human", "assistant"]
    text: str
    content: list[ContentBlock] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    truncated: bool = False
    parent_message_uuid: str | None = None
    attachments: list[Any] = Field(default_factory=list)
    files: list[Any] = Field(default_factory=list)
    # claude.ai sometimes ships a v2 array alongside the legacy `files`
    # with overlapping entries. Renderers dedupe by file_uuid.
    files_v2: list[Any] = Field(default_factory=list)
    # CC-only flags (V1 polish, 2026-05-12). Pydantic v2 default is
    # `extra='ignore'`, so these MUST be declared on the model or the
    # backend's `_collapse_local_command_triplets` / fold / prelude-flag
    # passes silently lose their output before it reaches the frontend.
    #   * `is_command_marker`: set by the triplet collapser on the synthetic
    #     `"Session: /foo"` user message that replaces a CC slash-command
    #     triplet. Frontend can style muted.
    #   * `is_prelude`: set by `_flag_leading_prelude_markers` on each
    #     leading `is_command_marker` row. Frontend hides by default.
    #   * `assistant_canned_response_consumed`: set by
    #     `_fold_canned_assistant_responses_into_marker` when CC's literal
    #     `"No response requested."` reply was absorbed into the marker.
    #     Carried for debugging / future UI surfacing; renderers currently
    #     ignore it.
    is_command_marker: bool = False
    is_prelude: bool = False
    assistant_canned_response_consumed: bool = False
    # The slash-command name (e.g. "/coding", "/plan") for command-marker
    # rows, or None for any other message. Surfaced by the
    # `_collapse_local_command_triplets` pass; the frontend renders a
    # muted `<SlashCommandBadge command="/coding" />` above the body when
    # this is set. V1 polish round 3, 2026-05-12: paired with the args-
    # preservation change that puts the user's real prompt text into
    # `Message.text` when the command carried `<command-args>`.
    slash_command: str | None = None
    # Issue #52. `model`: the model of an assistant reply. Claude Code and
    # Cowork read it from the row ("<synthetic>" for a row that Claude Code
    # made itself); Desktop and Codex record one model for the conversation,
    # so the store fills it from there and sets `model_from_conversation`.
    model: str | None = None
    model_from_conversation: bool = False
    # The output of a local slash command, on the command's marker, without
    # tags or ANSI codes. `command_output_is_error`: it came from stderr.
    command_output: str | None = None
    command_output_is_error: bool = False
    # A `!` shell command and its output (stdout and stderr), as one message.
    shell_command: str | None = None
    shell_output: str | None = None
    # A notice that Claude Code (or Antigravity, #170) wrote into the session, not the user.
    notice_kind: (
        Literal[
            "task-notification", "bash-notification", "scheduled-task", "system-reminder",
            "system-message", "checkpoint",
        ]
        | None
    ) = None
    # Issue #91: a message from another session (shown without its envelope),
    # or an idle notice. Left out of the JSON when None.
    peer_ref: PeerRef | None = None
    # Issue #46, left out of the JSON when None. ``task_notification``: a
    # notification row of a known agent. ``message_id``: the Anthropic
    # ``message.id`` of an assistant row (parallel calls share it).
    task_notification: TaskNotification | None = None
    message_id: str | None = None

    @model_serializer(mode="wrap")
    def _drop_empty_peer_ref(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for key in ("peer_ref", "task_notification", "message_id"):
            if data.get(key) is None:
                data.pop(key, None)
        return data


class SubagentSummary(BaseModel):
    """Summary of a subagent conversation."""

    uuid: str
    agent_id: str
    name: str
    model: str = ""
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class ConversationListItem(BaseModel):
    """Slim per-row payload for the sidebar list.

    Returned by ``/api/conversations``. Strips ``summary``,
    ``human_message_count``, and ``git_branch`` from the full
    ``ConversationSummary`` shape — those three fields stay on
    ``ConversationSummary`` (and therefore ``ConversationDetail``) for
    the MCP server, the per-conversation detail endpoint, and the
    server-side ``?search=`` matcher that runs on the full shape
    BEFORE this projection.

    Invariant: this model MUST be a strict subset of
    ``ConversationSummary``. The router builds instances via
    ``model_validate(..., from_attributes=True)`` against an existing
    ``ConversationSummary``, so a field added here that does not exist
    on the source model would silently fall back to its default value
    on every row. Enforced by
    ``test_conversation_list_item_split.test_list_item_is_strict_subset_of_summary``.
    """

    uuid: str
    name: str
    model: str = ""
    created_at: datetime
    updated_at: datetime
    is_starred: bool = False
    message_count: int = 0
    has_branches: bool = False
    source: SourceId = "CLAUDE_AI"
    project_path: str | None = None  # For Claude Code sessions
    project_name: str | None = None  # Short name extracted from project_path
    entrypoint: str | None = None  # Issue #93
    tickets: list[str] = Field(default_factory=list)  # Issue #93
    named_keys: list[str] = Field(default_factory=list)  # Issue #93
    pr_keys: list[str] = Field(default_factory=list)  # Issue #93
    # Multi-org metadata (cowork-multi-org C3). Null for legacy untagged
    # JSONs that haven't been re-fetched yet.
    organization_id: str | None = None
    organization_name: str | None = None
    subagents: list[SubagentSummary] = Field(default_factory=list)
    #: Issue #91: Running, Open, Ended (backend/session_state.py). None for Desktop.
    state: SessionState | None = None
    # Issue #92: see ConversationSummary.
    machine_id: str | None = None
    machine_label: str | None = None
    machine_labels: list[str] = Field(default_factory=list)
    #: Issue #170: see ConversationSummary (the source badge).
    source_interface: str | None = Field(default=None, exclude_if=_omit_none)
    # Issue #46: see ConversationSummary.
    subagent_count: int | None = Field(default=None, exclude_if=_omit_none)
    internal_run_count: int | None = Field(default=None, exclude_if=_omit_none)

    def model_post_init(self, context: Any, /) -> None:
        """Compute project_name from project_path after initialization.

        Kept in sync with ``ConversationSummary.model_post_init`` — the
        router projects from a fully-initialized ``ConversationSummary``,
        which has already populated ``project_name`` if applicable, so
        in the normal flow this is a no-op. The fallback is here so the
        invariant holds when callers construct ``ConversationListItem``
        directly (tests, future code paths).
        """
        if self.project_path and not self.project_name:
            path = self.project_path.rstrip("/")
            self.project_name = path.split("/")[-1] if "/" in path else path


class ConversationSummary(BaseModel):
    """Summary of a conversation for list views."""

    uuid: str
    name: str
    # `summary` is Desktop-only auto-generated text and intentionally NOT
    # surfaced in the sidebar UI. It is STRIPPED from the
    # `/api/conversations` wire format by the `ConversationListItem`
    # projection in the router (see backend/routers/conversations.py),
    # but stays on this base model because two public contracts read it:
    #   * MCP `export_session` threads it through to the sliced
    #     ConversationDetail copy (mcp_server/server.py line ~633), and
    #     past iterations of mcp_server/SPEC.md called this out as
    #     schema-stable;
    #   * `/api/conversations?search=` matches against it server-side
    #     (backend/store.py:list_conversations, see "summary_match").
    # See PLANS/SPLIT_CONVERSATION_SCHEMA.md for the audit + split.
    summary: str = ""
    model: str = ""
    created_at: datetime
    updated_at: datetime
    is_starred: bool = False
    message_count: int = 0
    # `human_message_count` is consumed by the MCP server's
    # `list_sessions` tool output (mcp_server/SPEC.md, schema-stable
    # public contract). Stripped from the sidebar wire format by the
    # `ConversationListItem` projection but kept on this model so the
    # MCP path keeps working.
    human_message_count: int = 0
    has_branches: bool = False
    source: SourceId = "CLAUDE_AI"
    project_path: str | None = None  # For Claude Code sessions
    project_name: str | None = None  # Short name extracted from project_path
    #: Issue #93: the launcher (CC "entrypoint", Codex "originator"); None for Desktop.
    entrypoint: str | None = None
    #: Issue #93: the ticket keys of the session, from the search index; [] when it cannot answer.
    tickets: list[str] = Field(default_factory=list)
    #: Issue #93: the keys of title, message, and branch references (the header "Tickets:").
    named_keys: list[str] = Field(default_factory=list)
    #: Issue #93: the keys of the session's valid GitHub pr-link records (the header "PRs:").
    pr_keys: list[str] = Field(default_factory=list)
    # `git_branch` is read by the conversation-detail page (see
    # `frontend/src/routes/ConversationPage.tsx` "Details" disclosure).
    # `ConversationDetail extends ConversationSummary`, so this field
    # MUST stay on the base model — splitting it out would require
    # rewriting the detail-page render path. Stripped from the sidebar
    # list wire format by the `ConversationListItem` projection.
    git_branch: str | None = None  # For Claude Code sessions
    # Multi-org metadata (cowork-multi-org C3). Null for legacy untagged
    # JSONs that haven't been re-fetched yet — UI surfaces these under the
    # "Untagged (re-fetch to assign workspace)" group.
    organization_id: str | None = None
    organization_name: str | None = None
    subagents: list[SubagentSummary] = Field(default_factory=list)  # Nested agent conversations
    # D8 (Cowork, 2026-05-25): Cowork sidecar.isArchived. False for
    # Desktop + Claude Code; never user-actionable from the explorer
    # UI (read-only mirror of Desktop's archive state). The store
    # default-hides archived sessions from the sidebar; clients pass
    # ``?show_archived=true`` to override.
    is_archived: bool = False
    # Plan §4.5 (Codex, N8). The other sources leave them None or empty.
    #: The name that Codex gave the session.
    source_name: str | None = None
    #: The Codex home, shown as ``~/...`` (D14).
    source_home: str | None = None
    #: The absolute Codex home, for the UI copy button only. MCP never returns it.
    source_home_abs: str | None = None
    #: Issue #170: the Antigravity interface of the home, "CLI" or "desktop". None (left
    #: out of the JSON) for the other sources.
    source_interface: str | None = Field(default=None, exclude_if=_omit_none)
    #: Warnings and states that the viewer shows above the messages.
    notices: list[str] = Field(default_factory=list)
    #: The parent thread of a subagent or fork.
    parent_uuid: str | None = None
    #: Issue #91: Running, Open, Ended (backend/session_state.py). None for Desktop.
    state: SessionState | None = None
    # Issue #92: the machine that the shown copy came from (None for Desktop).
    machine_id: str | None = None
    #: Its shown label: the local name, its own label, or "Machine <id8>".
    machine_label: str | None = None
    #: Every machine that holds the session with the same prefix, the shown copy first.
    machine_labels: list[str] = Field(default_factory=list)
    # Issue #46 (Claude Code and Codex). None = unknown, left out of the JSON.
    #: Agent transcripts and Codex subagent threads; internal runs never count here.
    subagent_count: int | None = Field(default=None, exclude_if=_omit_none)
    #: Claude Code ``acompact-*`` and ``aside_question-*``, and Codex compact threads.
    internal_run_count: int | None = Field(default=None, exclude_if=_omit_none)

    def model_post_init(self, context: Any, /) -> None:
        """Compute project_name from project_path after initialization."""
        if self.project_path and not self.project_name:
            # Extract just the folder name from the full path
            # e.g., /Users/you/Source/my-project -> my-project
            path = self.project_path.rstrip("/")
            self.project_name = path.split("/")[-1] if "/" in path else path


class SubagentFound(BaseModel):
    """One agent transcript of a session (issue #96)."""

    agent_id: str
    agent_description: str | None = None


class CompactMarker(BaseModel):
    """A /compact event extracted from a Claude Code conversation."""

    message_uuid: str
    summary_text: str
    timestamp: str
    kind: Literal["auto", "manual"]
    user_prompt: str | None = None


class ConversationDetail(ConversationSummary):
    """Full conversation detail including messages."""

    messages: list[Message] = Field(default_factory=list)
    current_leaf_message_uuid: str = ""
    file_path: str | None = None  # Path to the source file (JSON or JSONL)
    compact_markers: list[CompactMarker] = Field(default_factory=list)
    # CC-only count of leading `is_prelude` messages. Frontend uses this to
    # decide whether to render the "Session prelude: N earlier /exit runs"
    # affordance above the message stream. 0 for Desktop conversations and
    # any CC conversation whose first message is not a slash-command marker.
    prelude_hidden_count: int = 0
    # D9 (Cowork, 2026-05-25): sidecar.error, a plain string the
    # Cowork harness writes when a session ended unexpectedly. None
    # when the session ended cleanly. Detail view renders an alert
    # banner above the message stream when non-null. None for
    # Desktop + Claude Code (those don't surface a session-fault
    # field).
    error: str | None = None
    # D10 (Cowork, 2026-05-25): sidecar.cwd, the VM sandbox path
    # (e.g. /sessions/<vm>) the Cowork agent ran under. Rendered as
    # plain text labeled "Sandbox path" in the detail view. Distinct
    # from project_path (which is also set to cwd on Cowork for
    # CC-parity, but the Cowork detail view prefers the labeled
    # sandbox_path render).
    sandbox_path: str | None = None
    #: Codex: the forks and subagents of this thread, oldest first. Detail only.
    child_uuids: list[str] = Field(default_factory=list)
    #: Issue #96: the agent transcripts of a Claude Code session. Session detail only.
    subagents_found: list[SubagentFound] = Field(default_factory=list)
    #: Issue #96: set on an agent transcript; ``uuid`` is then the session's (plan §4.5).
    agent_id: str | None = None
    #: The ``description`` of the agent's meta file, when it has one.
    agent_description: str | None = None
    #: Issue #91: the sessions that this one exchanged messages with. Detail only.
    peers: list[PeerSession] = Field(default_factory=list)
    # Issue #46. Each is left out of the JSON at its default (False, None, []).
    #: An internal run (opened by the agent route); ``internal_kind`` says which.
    is_internal: bool = Field(default=False, exclude_if=_omit_empty)
    internal_kind: InternalKind | None = Field(default=None, exclude_if=_omit_none)
    #: Agent route: "missing" for a ghost ("Transcript not on disk"). None on a session.
    transcript_state: TranscriptState | None = Field(default=None, exclude_if=_omit_none)
    #: Agent route: every invocation of this agent, oldest first.
    invocations: list[Invocation] = Field(default_factory=list, exclude_if=_omit_empty)
    #: The conversation this one was forked from ("Forked from"), and its forks ("Forks").
    fork_of: ConversationLink | None = Field(default=None, exclude_if=_omit_none)
    forks: list[ConversationLink] = Field(default_factory=list, exclude_if=_omit_empty)
    #: Claude Code ``continued-in`` links: "Continued from" and "Continued in".
    continued_from: ConversationLink | None = Field(default=None, exclude_if=_omit_none)
    continued_in: ConversationLink | None = Field(default=None, exclude_if=_omit_none)


class SubagentNode(BaseModel):
    """One node of the Subagents tab (plan §4.2, §4.4; issue #46).

    ``kind``: ``agent`` (started by an Agent or Task call, or a Codex
    subagent thread), ``workflow`` (an agent of a workflow run), ``internal``,
    ``fork``, ``continued``, or ``ghost`` (a call result names it, no transcript).
    """

    #: The node key, used by edges and ``focus``: the agent id, or for a Codex,
    #: fork, or continued node the conversation uuid.
    id: str
    kind: SubagentNodeKind
    source: SourceId
    #: ``session_uuid`` is the owning session; ``agent_id`` is None for a
    #: conversation node (Codex, fork, continued).
    locator: TranscriptLocator
    title: str | None = None
    agent_type: str | None = None
    description: str | None = None
    model: str | None = None
    internal_kind: InternalKind | None = None
    caller_kind: Literal["session", "agent", "workflow", "unknown"] = "unknown"
    caller_id: str | None = None
    tool_use_id: str | None = None
    link_quality: Literal["exact", "prompt_match", "ambiguous", "unresolved"] = "unresolved"
    #: The candidate tool_use ids of an ``ambiguous`` link.
    link_candidates: list[str] = Field(default_factory=list)
    invocations: list[Invocation] = Field(default_factory=list)
    started_at: datetime | None = None
    last_write_at: datetime | None = None
    #: ``partial`` until the caller's transcript is read (decision R10′).
    evidence: Literal["complete", "partial"] = "complete"
    transcript_state: TranscriptState = "present"
    workflow_run_id: str | None = None
    workflow_phase: str | None = None


class WorkflowNode(BaseModel):
    """One workflow run (plan §4.4)."""

    run_id: str
    name: str | None = None
    summary: str | None = None
    tool_use_id: str | None = None
    agent_ids: list[str] = Field(default_factory=list)


class SubagentEdge(BaseModel):
    """``spawned`` and ``member`` are topology (a forest under the root). ``messaged``,
    ``forked``, and ``continued`` are drawn on top and never used for the layout."""

    kind: SubagentEdgeKind
    #: A node id, a workflow ``run_id``, or the graph's ``session_uuid`` (the root).
    source: str
    target: str
    tool_use_id: str | None = None
    message_uuid: str | None = None


class SubagentDiagnostic(BaseModel):
    """Something the graph could not use: a skipped file, a parse failure, a conflict."""

    code: str
    detail: str | None = None
    node_id: str | None = None
    # A file that stopped parsing keeps its last valid copy (plan T1'): the two fingerprints.
    stale: bool = Field(default=False, exclude_if=_omit_empty)
    kept_fingerprint: str | None = Field(default=None, exclude_if=_omit_none)
    current_fingerprint: str | None = Field(default=None, exclude_if=_omit_none)


class SubagentGraph(BaseModel):
    """``GET /api/conversations/{uuid}/subagents`` (issue #46)."""

    #: The root: the Claude Code session, or the root thread of a Codex tree.
    session_uuid: str
    source: SourceId
    agents: list[SubagentNode] = Field(default_factory=list)
    workflows: list[WorkflowNode] = Field(default_factory=list)
    edges: list[SubagentEdge] = Field(default_factory=list)
    diagnostics: list[SubagentDiagnostic] = Field(default_factory=list)


class Step(BaseModel):
    """One tool call of a transcript (plan §4.7)."""

    locator: TranscriptLocator
    tool_use_id: str
    position: int
    prompt_id: str | None = None
    name: str
    input_summary: str | None = None
    #: The child ``agent_id`` (Agent, Task), ``run_id`` (Workflow), or Codex thread uuid.
    target: str | None = None
    #: The ``message.id``; None = never grouped (always None for Codex).
    parallel_group: str | None = None
    result_state: Literal["present", "missing"] = "missing"
    #: None = no flag in the file ("no error reported").
    is_error: bool | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    elapsed_ms: int | None = None
    turn_index: int | None = None
    #: Set on the one summary item of a batch larger than a page: its call count.
    batch_size: int | None = None


class TokenTotals(BaseModel):
    """Transcript-derived tokens (models.md "Token formula"). None = no record reports it."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_creation_input_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    total_tokens: int | None = None


class StepAggregates(BaseModel):
    """For the whole transcript, not the page."""

    calls_by_tool: dict[str, int] = Field(default_factory=dict)
    error_count: int = 0
    tokens: TokenTotals = Field(default_factory=TokenTotals)


class StepsCoverage(BaseModel):
    #: Assistant record groups on the active branch, and those with a usage object.
    records: int = 0
    records_with_usage: int = 0


class StepsPage(BaseModel):
    """``GET /api/conversations/{uuid}/steps`` (plan §4.7)."""

    items: list[Step] = Field(default_factory=list)
    cursor_before: str | None = None
    cursor_after: str | None = None
    total_count: int = 0
    aggregates: StepAggregates = Field(default_factory=StepAggregates)
    coverage: StepsCoverage = Field(default_factory=StepsCoverage)
    diagnostics: list[SubagentDiagnostic] = Field(default_factory=list)


class PeerGraphSession(BaseModel):
    """One session of the Messages tab (issue #91)."""

    #: ``index_key(uuid, agent_id)``; "name:<peer name>" for a peer not in the archive.
    key: str
    uuid: str | None = None
    agent_id: str | None = None
    title: str | None = None
    name: str | None = None
    source: SourceId | None = None
    project_name: str | None = None
    project_path: str | None = None
    state: SessionState | None = None
    updated_at: datetime | None = None
    in_archive: bool = True
    #: The hop count from the center (0 = the center); None in the active scope.
    hop: int | None = None
    #: The session that the search reached this one from.
    via_key: str | None = None
    #: The other side of this session's first message, when this session received it.
    derived_parent_key: str | None = None


class PeerGraphMessage(BaseModel):
    """One message between two sessions of the Messages tab (issue #91)."""

    msg_id: str | None = None
    kind: Literal["message", "idle_notice", "subagent"] = "message"
    from_key: str
    to_key: str
    from_message_uuid: str | None = None
    to_message_uuid: str | None = None
    timestamp: datetime | None = None
    text: str | None = None


class PeerGraph(BaseModel):
    """The sessions and messages of the Messages tab (issue #91)."""

    scope: Literal["active", "hops"]
    center_key: str | None = None
    #: None = the whole connected group ("all").
    hops: int | None = None
    subagents: bool = False
    sessions: list[PeerGraphSession] = Field(default_factory=list)
    messages: list[PeerGraphMessage] = Field(default_factory=list)


class MessageNode(BaseModel):
    """A node in the message tree."""

    message: Message
    children: list["MessageNode"] = Field(default_factory=list)


class ConversationTree(BaseModel):
    """Full message tree with all branches."""

    uuid: str
    root_messages: list[MessageNode] = Field(default_factory=list)
    active_path: list[str] = Field(default_factory=list)


class SnippetFragment(BaseModel):
    """One contiguous piece of a search-result snippet.

    Wire-format addition (PLANS/PERFORMANCE_PHASE_2.md §Workstream A):
    the FTS5 fast path returns a list of these so the frontend can
    render highlights without parsing inline HTML and without a
    DOMPurify-style sanitizer dependency. Each fragment is either
    plain text (``mark=False``) or a highlighted match
    (``mark=True``); concatenating ``fragment.text`` in order
    reconstructs the rendered snippet.

    Invariants the producer (FTS5 snippet() parser) maintains:
      * Non-empty ``text`` per fragment.
      * Adjacent fragments alternate marked / unmarked (a
        consumer can rely on no two consecutive marks).
      * The concatenation equals the parent ``MessageSnippet.snippet``
        for any snippet produced by the fast path.
    """

    text: str
    mark: bool


class MessageSnippet(BaseModel):
    """A snippet from a message matching a search.

    Legacy fields ``snippet``, ``match_start``, ``match_end`` stay
    populated on every code path so consumers that haven't switched
    to ``fragments`` keep working (MCP, older frontends, the JSON
    API contract). The new optional ``fragments`` field is populated
    by the FTS5 fast path (``context_size="snippet"``) and is None
    on the linear-scan fallback and on ``context_size="full"``
    responses.
    """

    message_uuid: str
    sender: str
    snippet: str
    match_start: int
    match_end: int
    created_at: datetime | None = None
    # Optional structured highlight fragments (Phase-2 A). When
    # populated, ``"".join(f.text for f in fragments) == snippet``.
    # When None, the legacy ``snippet`` + ``match_start`` + ``match_end``
    # triple is the authoritative highlight signal.
    fragments: list[SnippetFragment] | None = None


class SearchResult(BaseModel):
    """Search result with matching messages."""

    conversation_uuid: str
    conversation_name: str
    conversation_updated_at: datetime
    conversation_created_at: datetime
    project_name: str | None = None
    matching_messages: list[MessageSnippet] = Field(default_factory=list)
    #: Issue #96: a hit inside an agent transcript of the session
    #: ``conversation_uuid``. The locator is (conversation_uuid, agent_id, message_uuid).
    agent_id: str | None = None
    agent_description: str | None = None


class SearchResponse(BaseModel):
    """Wrapped /api/search response with total-match disclosure.

    Wire-format change (PLANS/SEARCH_TOOL_AWARENESS_AND_LIMIT_DISCLOSURE.md
    §B): /api/search now returns this envelope instead of a bare
    ``list[SearchResult]``. The new fields tell the UI (and MCP
    consumers) when the route-level LIMIT clipped the result set so
    they can render "Showing first N of M" instead of silently
    truncating.

    Field semantics:
      * ``results``: the per-conversation rollup. Same shape as the
        legacy bare-list response — clients that want to ignore
        truncation can read ``response.results`` and proceed.
      * ``total_messages_matched``: the exact ``COUNT(*)`` from the
        FTS5 MATCH under the same WHERE clauses as the snippet
        query. Message-level, not conversation-level: FTS5's COUNT
        is naturally at the row (message) level, and "Showing 1,000
        of 12,400 matches" is more honest than "Showing 47 of 200
        conversations" when the difference is what got truncated.
      * ``returned_messages``: the actual number of MessageSnippet
        rows in ``results``, capped at the route-level LIMIT (1000
        for HTTP, 5000 for MCP).
      * ``truncated``: derived as ``returned_messages <
        total_messages_matched``. Carried explicitly so callers don't
        have to recompute.
    """

    results: list[SearchResult] = Field(default_factory=list)
    total_messages_matched: int = 0
    returned_messages: int = 0
    truncated: bool = False
    # Issue #90, #80 option B: the archive holds at least one Code Mode run,
    # for the whole archive, not this query or its scope. The Search Pane
    # names "hidden Code Mode runs" on an empty result when it is true.
    has_code_runs: bool = False


class Org(BaseModel):
    """A workspace (org) the user has access to.

    Wire shape mirrored by the frontend `Org` interface in
    `frontend/src/lib/types.ts`. `name` is nullable because the
    upstream credentials JSON may omit it for legacy entries (see
    `backend/routers/orgs.py:get_orgs`).
    """

    org_id: str
    name: str | None = None
    is_primary: bool


class OrgsResponse(BaseModel):
    """Wrapped `/api/orgs` response.

    Three-state contract documented at
    `backend/routers/orgs.py` module docstring. Pre-Task-B the
    router returned a raw `dict`, leaving the wire shape undocumented
    in the OpenAPI schema; the frontend `OrgsResponse` interface in
    `frontend/src/lib/types.ts` was the only spec. This Pydantic
    model makes BE the single source of truth so the next field
    addition lands in OpenAPI automatically.
    """

    authenticated: bool
    orgs: list[Org] = Field(default_factory=list)


class ShutdownResponse(BaseModel):
    """``POST /api/shutdown`` accepted: the server stops in a moment.

    See ``backend/routers/shutdown.py`` and UX.md → "Quit (power button)".
    """

    status: Literal["stopping"] = "stopping"


class AccountResponse(BaseModel):
    """``/api/account``: the Anthropic account the credentials belong to.

    The sidebar footer shows it, as claude.ai and Claude Desktop do.

    * ``authenticated=False``: no credentials file; every other field is
      ``None``.
    * ``authenticated=True`` with identity fields set: the lookup succeeded.
    * ``authenticated=True`` with ``error`` set: credentials exist but the
      identity lookup failed (expired session, offline). ``org_name`` still
      comes from the credentials file.

    Mirrored by ``AccountResponse`` in ``frontend/src/lib/types.ts``.
    """

    authenticated: bool
    account_uuid: str | None = None
    email: str | None = None
    full_name: str | None = None
    display_name: str | None = None
    org_name: str | None = None
    error: str | None = None


class CloudSyncGate(BaseModel):
    """The closed cloud-sync gate (plan D13), for the banner and the consent dialog."""

    #: The cloud-sync provider, for example "iCloud Drive".
    provider: str
    #: The resolved write target inside the synced folder.
    folder: str
    #: ``Settings.data_dir``; the consent route takes it back as ``data_dir``.
    data_dir: str


class AppConfig(BaseModel):
    """Application configuration for the frontend.

    Lightweight: returned by `/api/config`, polled on every page load.
    Anything that requires walking the conversation directory belongs
    on `AppConfigStats` (served by `/api/config/stats`).
    """

    data_dir: str
    # Layer 3 of PLANS/2026.05.18-config-corruption-safe-mode.md.
    #
    # Mirrors ``Settings.config_corrupt_reason`` onto the wire so the
    # frontend banner can render the failure reason verbatim. ``None``
    # when ``config.json`` parsed cleanly (or was absent — fresh
    # install isn't corruption).
    #
    # Always present in the response (Pydantic emits the key even
    # when the value is None) so the frontend's optional-chaining
    # read works without a key-existence check. External API
    # consumers that ignore unknown fields are unaffected.
    config_corrupt_reason: str | None = None
    #: The installed release (``mcp_server.__version__``), for the Settings
    #: page's About section.
    version: str
    #: The home folder of the user that runs the server, so the web page can
    #: show project paths as ``~/...`` (PLANS/2026.10.26-list-project-key.md).
    #: A browser has no other way to know it.
    home_dir: str
    #: Set while the cloud-sync gate is closed, else ``None``.
    cloud_sync_gate: CloudSyncGate | None = None


class AppConfigStats(AppConfig):
    """`AppConfig` plus stats that require disk I/O.

    Returned by `/api/config/stats`. Slow on cold cache (~2.5s for ~600
    conversations); call only from screens where the user is willing to
    wait (Settings).
    """

    conversation_count: int


# ---------------------------------------------------------------------------
# Fetch pipeline contracts (council D1 — moved here from
# backend/routers/fetch.py so models.py is the single source of truth for
# wire shapes mirrored by frontend/src/lib/types.ts and api.ts).
# ---------------------------------------------------------------------------


class FetchStatus(BaseModel):
    """Status response for fetch operations.

    Returned by ``GET /api/fetch/status``. Frontend ``getFetchStatus``
    in ``lib/api.ts`` re-declares this shape inline; this model is
    the wire-contract source of truth.
    """

    has_credentials: bool
    credentials_path: str
    output_dir: str
    existing_count: int
    credentials_age_days: int | None = None
    #: True while a fetch or refresh runs. An ``EventSource`` cannot read
    #: the 409 status, so the web page asks here why its stream failed.
    fetch_in_progress: bool = False


class FetchProgress(BaseModel):
    """Progress update during fetch.

    The ``type`` field is a closed ``Literal`` union mirroring the
    frontend ``FetchProgress.type`` in
    ``frontend/src/components/fetch/FetchToast.tsx``. Pre-Task-B
    (2026-05-18) the field was bare ``str``; the frontend had a
    narrow union but the backend would have happily emitted an
    undocumented variant. Tightening locks the contract on both ends.

    Note: SSE events are constructed as raw dicts in
    ``_build_error_event`` and similar helpers, not via this model
    (the dicts carry ``kind`` and ``retryable`` fields that aren't
    part of this base contract). Do NOT pipe SSE dicts through
    ``FetchProgress.model_dump()`` — that would strip the extra
    fields and break the frontend. The model is the contract spec;
    the SSE dict is the wire payload.
    """

    type: Literal[
        "start",
        "progress",
        "complete",
        "error",
        # Build-9: combined capture+fetch pipeline events.
        "capture_start",
        "capture_waiting_login",
        "capture_done",
    ]
    message: str
    current: int = 0
    total: int = 0
    conversation_name: str | None = None
    #: On ``complete``: Cowork tasks archived, and tasks whose download
    #: failed. A failure makes the frontend show a warning toast.
    cowork_tasks_fetched: int | None = None
    cowork_tasks_failed: int | None = None
    #: ``"cowork"`` on the remote Cowork step's progress frames. Their
    #: ``current``/``total`` count the tasks of one workspace from 1, not
    #: the chat phase's cumulative counts. ``"codex"`` on the frame that
    #: says the archive copy was skipped, because another writer held the lock.
    phase: Literal["cowork", "codex"] | None = None


class ForceRefetchResponse(BaseModel):
    """Response shape for ``POST /api/fetch/conversation/{uuid}``.

    Council code-review B6+D1 (2026-05-21): pre-council the route
    returned a bare ``dict`` with no ``response_model=``, so OpenAPI
    documented the response as ``{}``. The Pydantic model surfaces
    the wire contract in /docs and pins it for the FE
    ``forceRefetchConversation`` caller.
    """

    uuid: str
    status: Literal["refetched"]
    name: str