"""Shared task handoff board.

Lets consumer AI apps (ChatGPT, Gemini, Grok, Claude) collaborate over MCP
without any API keys: one AI creates a task, others add their contributions,
and whoever resolves it can save the winning verdict into `decisions.md`.

Tasks live in `tasks.json` inside the brain data directory and are Git-tracked.
"""

from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path

from .brain import Brain, BrainError, normalize_source, utc_now
from .config import MAX_TASK_TEXT_CHARS

STATUSES = ("open", "resolved")
_LOCK = threading.RLock()


class TaskError(ValueError):
    """Raised for invalid task operations."""


def _clean(value: str | None, field: str, limit: int = MAX_TASK_TEXT_CHARS) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise TaskError(f"{field} cannot be empty.")
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


class TaskBoard:
    def __init__(self, brain: Brain):
        self.brain = brain
        self.path: Path = brain.data_dir / "tasks.json"

    # ------------------------------------------------------------- storage
    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {"tasks": []}
        except (ValueError, RecursionError) as exc:
            raise TaskError("Unreadable task board. Restore it from history before writing.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("tasks"), list) or not all(
            isinstance(t, dict) and isinstance(t.get("id"), str) for t in data["tasks"]
        ):
            raise TaskError("Invalid task board. Restore it from history before writing.")
        return data

    def _save(self, data: dict, message: str) -> str | None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        return self.brain.commit_paths(message)

    def _find(self, data: dict, task_id: str) -> dict:
        for task in data["tasks"]:
            if task.get("id") == task_id:
                return task
        raise TaskError(f"No task with id {task_id!r}.")

    # ------------------------------------------------------------- actions
    def create_task(self, title: str, prompt: str, created_by: str = "user") -> dict:
        with _LOCK:
            data = self._load()
            existing = {t.get("id") for t in data["tasks"]}
            task_id = "task-" + secrets.token_hex(3)
            while task_id in existing:
                task_id = "task-" + secrets.token_hex(3)
            agent = normalize_source(created_by)
            task = {
                "id": task_id,
                "title": _clean(title, "Title", 200),
                "prompt": _clean(prompt, "Prompt"),
                "created_by": agent,
                "created_at": utc_now(),
                "status": "open",
                "contributions": [],
                "verdict": None,
                "resolved_by": None,
                "resolved_at": None,
                "saved_entry_id": None,
            }
            data["tasks"].append(task)
            commit = self._save(data, f"[{agent}] create {task_id}")
            return {"task": task, "commit": commit}

    def list_tasks(self, status: str | None = None) -> list[dict]:
        with _LOCK:
            tasks = self._load()["tasks"]
        if status and status != "all":
            if status not in STATUSES:
                raise TaskError(f"Unknown status {status!r}. Use open, resolved, or all.")
            tasks = [t for t in tasks if t.get("status") == status]
        return sorted(tasks, key=lambda t: t.get("created_at", ""), reverse=True)

    def get_task(self, task_id: str) -> dict:
        with _LOCK:
            return self._find(self._load(), task_id)

    def add_contribution(self, task_id: str, agent: str, response: str) -> dict:
        with _LOCK:
            data = self._load()
            task = self._find(data, task_id)
            if task.get("status") != "open":
                raise TaskError(f"Task {task_id} is already resolved.")
            who = normalize_source(agent)
            contribution = {
                "agent": who,
                "response": _clean(response, "Response"),
                "timestamp": utc_now(),
            }
            task.setdefault("contributions", []).append(contribution)
            commit = self._save(data, f"[{who}] contribute to {task_id}")
            return {"task": task, "contribution": contribution, "commit": commit}

    def resolve_task(
        self,
        task_id: str,
        verdict: str,
        save_to_brain: bool = True,
        resolved_by: str = "user",
    ) -> dict:
        with _LOCK:
            data = self._load()
            task = self._find(data, task_id)
            if task.get("status") != "open":
                raise TaskError(f"Task {task_id} is already resolved.")
            who = normalize_source(resolved_by)
            task["status"] = "resolved"
            task["verdict"] = _clean(verdict, "Verdict")
            task["resolved_by"] = who
            task["resolved_at"] = utc_now()
            saved = None
            if save_to_brain:
                try:
                    saved = self.brain.add(
                        f"Decision on '{task['title']}': {task['verdict']}",
                        source=who,
                        category="decisions",
                    )["entry"]
                except BrainError as exc:  # pragma: no cover - defensive
                    raise TaskError(str(exc)) from exc
                task["saved_entry_id"] = saved["id"]
            commit = self._save(data, f"[{who}] resolve {task_id}")
            return {"task": task, "saved_to_brain": saved, "commit": commit}
