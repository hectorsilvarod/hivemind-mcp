"""MCP tool definitions and dispatch (transport-agnostic)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .brain import Brain, BrainError
from .tasks import TaskBoard, TaskError
from .war_room import WarRoom, WarRoomError, availability

SOURCE_ENUM = ["chatgpt", "gemini", "grok", "claude", "user", "war-room"]


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


SOURCE_PROP = {
    "type": "string",
    "description": "Which AI or person is writing: chatgpt, gemini, grok, claude, user, or war-room.",
}
CATEGORY_PROP = {
    "type": "string",
    "description": "Where to store it: profile, decisions, notes, or a project name (stored under projects/).",
}

TOOLS: list[dict] = [
    {
        "name": "brain_read",
        "title": "Read the shared brain",
        "description": "Read shared memories, optionally limited to one category or project (profile, decisions, notes, or a project name).",
        "inputSchema": _schema({"category": CATEGORY_PROP}),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "brain_search",
        "title": "Search the shared brain",
        "description": "Search shared memories by keyword, optionally filtered by source AI, category, or project.",
        "inputSchema": _schema(
            {
                "query": {"type": "string", "description": "Keywords to search for. Empty returns the newest memories."},
                "source": SOURCE_PROP,
                "category": CATEGORY_PROP,
                "project": {"type": "string", "description": "Project name to filter by."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
            }
        ),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "brain_add",
        "title": "Add a memory to the shared brain",
        "description": "Save one concise fact, preference, or decision so every connected AI knows it. Creates a Git commit tagged with the source.",
        "inputSchema": _schema(
            {
                "text": {"type": "string", "description": "One concise memory (long text is trimmed to 1000 characters)."},
                "source": SOURCE_PROP,
                "category": CATEGORY_PROP,
            },
            ["text"],
        ),
    },
    {
        "name": "brain_update",
        "title": "Edit a memory",
        "description": "Replace the text of an existing memory by id. Creates a Git commit.",
        "inputSchema": _schema(
            {"id": {"type": "string"}, "text": {"type": "string"}, "source": SOURCE_PROP},
            ["id", "text"],
        ),
    },
    {
        "name": "brain_remove",
        "title": "Remove a memory",
        "description": "Delete a memory by id. The deletion is a Git commit and can be undone with brain_undo.",
        "inputSchema": _schema({"id": {"type": "string"}, "source": SOURCE_PROP}, ["id"]),
        "annotations": {"destructiveHint": True},
    },
    {
        "name": "brain_history",
        "title": "Show brain history",
        "description": "Show the Git audit log of changes to the shared brain, newest first.",
        "inputSchema": _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 30}}),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "brain_undo",
        "title": "Undo a brain change",
        "description": "Revert the most recent change (or a specific commit) by creating a new Git revert commit.",
        "inputSchema": _schema({"commit": {"type": "string", "description": "Optional commit hash to revert."}, "source": SOURCE_PROP}),
    },
    {
        "name": "task_create",
        "title": "Create a handoff task",
        "description": "Post a question or task to the shared handoff board so other AIs can contribute answers.",
        "inputSchema": _schema(
            {
                "title": {"type": "string"},
                "prompt": {"type": "string"},
                "created_by": SOURCE_PROP,
            },
            ["title", "prompt"],
        ),
    },
    {
        "name": "task_list",
        "title": "List handoff tasks",
        "description": "List shared handoff tasks and their contributions. Filter by status: open, resolved, or all.",
        "inputSchema": _schema({"status": {"type": "string", "enum": ["open", "resolved", "all"], "default": "all"}}),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "task_contribute",
        "title": "Contribute to a handoff task",
        "description": "Add your answer or opinion to an open handoff task.",
        "inputSchema": _schema(
            {"task_id": {"type": "string"}, "agent": SOURCE_PROP, "response": {"type": "string"}},
            ["task_id", "response"],
        ),
    },
    {
        "name": "task_resolve",
        "title": "Resolve a handoff task",
        "description": "Close a handoff task with a final verdict. By default the verdict is saved into decisions.md in the shared brain.",
        "inputSchema": _schema(
            {
                "task_id": {"type": "string"},
                "verdict": {"type": "string"},
                "save_to_brain": {"type": "boolean", "default": True},
                "resolved_by": SOURCE_PROP,
            },
            ["task_id", "verdict"],
        ),
    },
    {
        "name": "war_room_run",
        "title": "Run the AI War Room",
        "description": "Ask several AI models the same question in parallel, have them anonymously critique each other, and synthesize a final verdict. Uses Demo Mode when no API keys are configured.",
        "inputSchema": _schema(
            {
                "question": {"type": "string"},
                "idempotency_key": {"type": "string", "description": "Reuse for retries of one run only."},
                "models": {"type": "array", "items": {"type": "string"}, "description": "Optional model ids, e.g. openai/gpt-4o or gemini:gemini-2.5-flash."},
                "mode": {"type": "string", "enum": ["auto", "demo", "openrouter", "direct"], "default": "auto"},
                "save_to_brain": {"type": "boolean", "default": False},
            },
            ["question"],
        ),
    },
    {
        "name": "war_room_list",
        "title": "List War Room sessions",
        "description": "List past War Room debates, or fetch one full session by session_id.",
        "inputSchema": _schema(
            {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20}, "session_id": {"type": "string"}}
        ),
        "annotations": {"readOnlyHint": True},
    },
]

for tool in TOOLS:
    hints = tool.setdefault("annotations", {})
    hints.setdefault("readOnlyHint", False)
    additive = tool["name"] in {"brain_add", "task_create", "task_contribute"}
    hints["destructiveHint"] = not (hints["readOnlyHint"] or additive)
    hints["openWorldHint"] = tool["name"] == "war_room_run"

TOOL_NAMES = {t["name"] for t in TOOLS}


@dataclass
class Services:
    brain: Brain
    tasks: TaskBoard
    war_room: WarRoom


class ToolInputError(ValueError):
    pass


def _str(args: dict, key: str, default: str | None = None, required: bool = False) -> str | None:
    value = args.get(key, default)
    if value is None:
        if required:
            raise ToolInputError(f"Missing required argument: {key}")
        return None
    if not isinstance(value, str):
        raise ToolInputError(f"Argument {key} must be a string.")
    if required and not value.strip():
        raise ToolInputError(f"Argument {key} cannot be empty.")
    return value


def _bool(args: dict, key: str, default: bool) -> bool:
    value = args.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    raise ToolInputError(f"Argument {key} must be true or false.")


def _int(args: dict, key: str, default: int) -> int:
    value = args.get(key, default)
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ToolInputError(f"Argument {key} must be an integer.") from exc


async def call_tool(services: Services, name: str, arguments: dict | None) -> tuple[Any, bool]:
    """Run a tool. Returns (result, is_error)."""
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        return {"error": "arguments must be an object"}, True
    brain, tasks, war = services.brain, services.tasks, services.war_room
    try:
        if name == "brain_read":
            return brain.read(_str(args, "category")), False
        if name == "brain_search":
            return {
                "results": brain.search(
                    _str(args, "query", "") or "",
                    source=_str(args, "source"),
                    category=_str(args, "category"),
                    project=_str(args, "project"),
                    limit=_int(args, "limit", 20),
                )
            }, False
        if name == "brain_add":
            return brain.add(
                _str(args, "text", required=True),
                source=_str(args, "source", "user") or "user",
                category=_str(args, "category", "notes") or "notes",
            ), False
        if name == "brain_update":
            return brain.update(
                _str(args, "id", required=True),
                _str(args, "text", required=True),
                source=_str(args, "source", "user") or "user",
            ), False
        if name == "brain_remove":
            return brain.remove(_str(args, "id", required=True), source=_str(args, "source", "user") or "user"), False
        if name == "brain_history":
            return {"history": brain.history(_int(args, "limit", 30))}, False
        if name == "brain_undo":
            return brain.undo(_str(args, "commit"), source=_str(args, "source", "user") or "user"), False
        if name == "task_create":
            return tasks.create_task(
                _str(args, "title", required=True),
                _str(args, "prompt", required=True),
                created_by=_str(args, "created_by", "user") or "user",
            ), False
        if name == "task_list":
            return {"tasks": tasks.list_tasks(_str(args, "status", "all"))}, False
        if name == "task_contribute":
            return tasks.add_contribution(
                _str(args, "task_id", required=True),
                _str(args, "agent", "user") or "user",
                _str(args, "response", required=True),
            ), False
        if name == "task_resolve":
            return tasks.resolve_task(
                _str(args, "task_id", required=True),
                _str(args, "verdict", required=True),
                save_to_brain=_bool(args, "save_to_brain", True),
                resolved_by=_str(args, "resolved_by", "user") or "user",
            ), False
        if name == "war_room_run":
            models = args.get("models")
            if models is not None and (not isinstance(models, list) or not all(isinstance(m, str) for m in models)):
                raise ToolInputError("models must be a list of strings.")
            session = await war.run(
                _str(args, "question", required=True),
                models=models or None,
                idempotency_key=_str(args, "idempotency_key"),
                mode=_str(args, "mode", "auto") or "auto",
                save_to_brain=_bool(args, "save_to_brain", False),
            )
            return session, session["status"] == "failed"
        if name == "war_room_list":
            session_id = _str(args, "session_id")
            if session_id:
                return war.get_session(session_id), False
            return {"sessions": war.list_sessions(_int(args, "limit", 20)), "availability": availability().to_dict()}, False
        return {"error": f"Unknown tool: {name}"}, True
    except (BrainError, TaskError, WarRoomError, ToolInputError) as exc:
        return {"error": str(exc)}, True


def to_mcp_result(result: Any, is_error: bool) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(result, indent=2, ensure_ascii=False)}],
        "structuredContent": result if isinstance(result, dict) else {"result": result},
        "isError": is_error,
    }
