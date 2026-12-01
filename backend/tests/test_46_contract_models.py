"""Issue #46 Phase 1, P1-01 delivery 1: the contract models.

The brief (``_orchestration/46/P1-01-BRIEF.md``) and the plan
(``PLANS/2026.11.29-subagent-viewer-phase1-on-main.md`` §3 P1-01, §9 M1 and
the user's answer to Q2) fix the model names, the node kinds, the edge kinds,
and the new optional fields. These tests pin those, and nothing the coder
still chooses (field-level shapes live in ``PLANS/contracts/46-phase1/models.md``).

Delivery 1 adds shapes only, so every existing payload must keep its exact
wire form: today's golden ConversationDetail, tree, and list rows validate and
serialize byte-identical while the new fields are at their defaults.

Each new name is imported inside the test body, so one missing name fails its
own tests only. The tests that fail before the coder's change are strict xfail.
"""

from __future__ import annotations

import enum
import json
import typing
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from backend import models

P1_01 = pytest.mark.xfail(strict=True, reason="46 P1-01")

GOLDENS_API = Path(__file__).resolve().parent / "goldens" / "api"
T0 = "2026-01-01T00:00:00Z"

NEW_MODELS = ("SubagentGraph", "SubagentNode", "WorkflowNode", "SubagentEdge", "Invocation", "Step", "StepsPage")
NODE_KINDS = {"agent", "workflow", "internal", "fork", "continued", "ghost"}
# §9 M1 renamed the SendMessage edge to "messaged"; "continued" is the
# continued-in link (the user's answer to Q2).
EDGE_KINDS = {"spawned", "member", "messaged", "forked", "continued"}

#: (model, field) for every new optional field on an existing model.
NEW_OPTIONAL_FIELDS = [
    ("ContentBlock", "subagent_ref"),
    ("Message", "task_notification"),
    ("Message", "message_id"),
    ("ConversationListItem", "subagent_count"),
    ("ConversationListItem", "internal_run_count"),
    # ConversationListItem must stay a strict subset of ConversationSummary.
    ("ConversationSummary", "subagent_count"),
    ("ConversationSummary", "internal_run_count"),
    ("ConversationDetail", "is_internal"),
    ("ConversationDetail", "internal_kind"),
    ("ConversationDetail", "transcript_state"),
    ("ConversationDetail", "invocations"),
    ("ConversationDetail", "fork_of"),
    ("ConversationDetail", "forks"),
    ("ConversationDetail", "continued_from"),
    ("ConversationDetail", "continued_in"),
]
#: A normal transcript may default to a truthy state such as "present".
DEFAULT_MAY_BE_TRUTHY = {"transcript_state"}


def _model(name: str) -> type[BaseModel]:
    cls = getattr(models, name, None)
    assert cls is not None, f"backend.models has no {name}"
    assert isinstance(cls, type) and issubclass(cls, BaseModel), f"{name} is not a pydantic model"
    return cls


def _field_type(model: str, field: str) -> Any:
    cls = _model(model)
    assert field in cls.model_fields, f"{model} has no field {field!r}"
    return cls.model_fields[field].annotation


def _allowed_values(annotation: Any) -> set[str]:
    """The closed value set of a Literal or a str Enum annotation."""
    if typing.get_origin(annotation) is typing.Literal:
        return set(typing.get_args(annotation))
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return {m.value for m in annotation}
    raise AssertionError(f"kind is not a closed set (Literal or Enum): {annotation!r}")


def _canon(value: Any) -> str:
    # The golden files' own form (backend/tests/goldens/corpus.py:check_golden).
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# --- The new models ---------------------------------------------------------


@P1_01
@pytest.mark.parametrize("name", NEW_MODELS)
def test_new_model_exists(name):
    _model(name)


@P1_01
def test_node_kinds_are_exactly_the_brief_set():
    ann = _field_type("SubagentNode", "kind")
    assert _allowed_values(ann) == NODE_KINDS
    adapter = TypeAdapter(ann)
    for kind in NODE_KINDS:
        adapter.validate_python(kind)
    with pytest.raises(ValidationError):
        adapter.validate_python("bogus")


@P1_01
def test_edge_kinds_are_exactly_the_brief_set():
    ann = _field_type("SubagentEdge", "kind")
    assert _allowed_values(ann) == EDGE_KINDS
    adapter = TypeAdapter(ann)
    for kind in EDGE_KINDS:
        adapter.validate_python(kind)
    with pytest.raises(ValidationError):
        adapter.validate_python("bogus")


@P1_01
def test_node_source_takes_claude_code_and_codex():
    adapter = TypeAdapter(_field_type("SubagentNode", "source"))
    for source in ("CLAUDE_CODE", "CODEX"):
        assert adapter.validate_python(source) is not None
    with pytest.raises(ValidationError):
        adapter.validate_python("NOT_A_SOURCE")


@P1_01
@pytest.mark.parametrize(
    "locator",
    [
        {"session_uuid": "5a6e0000-0000-4000-8000-000000000046", "agent_id": "a46c0de"},
        # A Codex node or a fork node: a conversation locator.
        {"session_uuid": "5a6e0000-0000-4000-8000-000000000046", "agent_id": None},
    ],
    ids=["agent", "conversation"],
)
def test_node_locator_round_trips(locator):
    adapter = TypeAdapter(_field_type("SubagentNode", "locator"))
    dumped = adapter.dump_python(adapter.validate_python(locator), mode="json")
    assert {k: dumped[k] for k in locator} == locator


@P1_01
def test_node_locator_needs_a_session():
    adapter = TypeAdapter(_field_type("SubagentNode", "locator"))
    with pytest.raises(ValidationError):
        adapter.validate_python({"agent_id": "a46c0de"})


@P1_01
def test_edge_example_validates():
    """The §4.4 edge fields of the old plan, the base of the models."""
    from backend.models import SubagentEdge

    example = {
        "kind": "spawned",
        "source": "5a6e0000-0000-4000-8000-000000000046",
        "target": "a46c0de",
        "tool_use_id": "toolu_46",
        "message_uuid": None,
    }
    edge = SubagentEdge.model_validate(example)
    dumped = edge.model_dump(mode="json")
    assert {k: dumped[k] for k in example} == example
    with pytest.raises(ValidationError):
        SubagentEdge.model_validate({**example, "kind": "bogus"})


# --- New optional fields on existing models ---------------------------------


@P1_01
@pytest.mark.parametrize(("model", "field"), NEW_OPTIONAL_FIELDS, ids=lambda v: v)
def test_new_field_is_optional_with_a_default(model, field):
    info = _model(model).model_fields.get(field)
    assert info is not None, f"{model} has no field {field!r}"
    assert not info.is_required(), f"{model}.{field} must have a default"
    if field not in DEFAULT_MAY_BE_TRUTHY:
        assert not info.get_default(call_default_factory=True), f"{model}.{field} default must be empty"


# --- Backward compatibility (passes today; must keep passing) ---------------

#: Today's dump of a minimal instance: every old field with its old default,
#: and no new field while the new fields are at their defaults.
MINIMAL_DUMPS: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    (
        "ContentBlock",
        {"type": "text"},
        {"type": "text", "text": None, "name": None, "input": None, "content": None,
         "source": None, "id": None, "tool_use_id": None},
    ),
    (
        "Message",
        {"uuid": "m1", "sender": "human", "text": "hi", "created_at": T0, "updated_at": T0},
        {"uuid": "m1", "sender": "human", "text": "hi", "content": [], "created_at": T0,
         "updated_at": T0, "truncated": False, "parent_message_uuid": None, "attachments": [],
         "files": [], "files_v2": [], "is_command_marker": False, "is_prelude": False,
         "assistant_canned_response_consumed": False, "slash_command": None, "model": None,
         "model_from_conversation": False, "command_output": None, "command_output_is_error": False,
         "shell_command": None, "shell_output": None, "notice_kind": None},
    ),
    (
        "ConversationListItem",
        {"uuid": "c1", "name": "n", "created_at": T0, "updated_at": T0},
        {"uuid": "c1", "name": "n", "model": "", "created_at": T0, "updated_at": T0,
         "is_starred": False, "message_count": 0, "has_branches": False, "source": "CLAUDE_AI",
         "project_path": None, "project_name": None, "entrypoint": None, "tickets": [],
         "named_keys": [], "pr_keys": [], "organization_id": None, "organization_name": None,
         "subagents": [], "state": None, "machine_id": None, "machine_label": None,
         "machine_labels": []},
    ),
    (
        "ConversationDetail",
        {"uuid": "c1", "name": "n", "created_at": T0, "updated_at": T0},
        {"uuid": "c1", "name": "n", "summary": "", "model": "", "created_at": T0, "updated_at": T0,
         "is_starred": False, "message_count": 0, "human_message_count": 0, "has_branches": False,
         "source": "CLAUDE_AI", "project_path": None, "project_name": None, "entrypoint": None,
         "tickets": [], "named_keys": [], "pr_keys": [], "git_branch": None, "organization_id": None,
         "organization_name": None, "subagents": [], "is_archived": False, "source_name": None,
         "source_home": None, "source_home_abs": None, "notices": [], "parent_uuid": None,
         "state": None, "machine_id": None, "machine_label": None, "machine_labels": [],
         "messages": [], "current_leaf_message_uuid": "", "file_path": None, "compact_markers": [],
         "prelude_hidden_count": 0, "error": None, "sandbox_path": None, "child_uuids": [],
         "subagents_found": [], "agent_id": None, "agent_description": None, "peers": []},
    ),
]


@pytest.mark.parametrize(("model", "given", "expected"), MINIMAL_DUMPS, ids=[m for m, _, _ in MINIMAL_DUMPS])
def test_old_fields_and_defaults_unchanged(model, given, expected):
    assert _model(model).model_validate(given).model_dump(mode="json") == expected


VIEWER_GOLDENS = sorted((GOLDENS_API / "viewer").glob("*.json"))


def test_viewer_goldens_found():
    """Guard: an empty glob would make the round-trip test pass on nothing."""
    assert len(VIEWER_GOLDENS) >= 10


@pytest.mark.parametrize("path", VIEWER_GOLDENS, ids=[p.stem for p in VIEWER_GOLDENS])
def test_golden_detail_and_tree_round_trip_byte_identical(path):
    golden = json.loads(path.read_text(encoding="utf-8"))
    detail = models.ConversationDetail.model_validate(golden["detail"]).model_dump(mode="json")
    tree = models.ConversationTree.model_validate(golden["tree"]).model_dump(mode="json")
    assert _canon(detail) == _canon(golden["detail"])
    assert _canon(tree) == _canon(golden["tree"])


def test_golden_list_rows_round_trip_byte_identical():
    golden = json.loads((GOLDENS_API / "list.json").read_text(encoding="utf-8"))
    rows = [row for query_rows in golden.values() for row in query_rows]
    assert len(rows) >= 10
    for row in rows:
        dumped = models.ConversationListItem.model_validate(row).model_dump(mode="json")
        assert _canon(dumped) == _canon(row), row["uuid"]
