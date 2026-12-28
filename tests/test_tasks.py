import json
import subprocess

import pytest

from hivemind.brain import Brain
from hivemind.tasks import TaskBoard, TaskError


@pytest.fixture
def board(tmp_path):
    return TaskBoard(Brain(tmp_path / "brain"))


def test_full_lifecycle_saves_verdict_to_brain(board):
    created = board.create_task("Pick a database", "Which database should the side project use?", created_by="chatgpt")
    task = created["task"]
    assert task["status"] == "open"
    assert task["created_by"] == "chatgpt"

    board.add_contribution(task["id"], "gemini", "SQLite is simplest for a single user.")
    board.add_contribution(task["id"], "grok", "Postgres if it grows to many users.")
    listed = board.list_tasks("open")
    assert len(listed) == 1 and len(listed[0]["contributions"]) == 2

    resolved = board.resolve_task(task["id"], "Start with SQLite.", save_to_brain=True, resolved_by="user")
    assert resolved["task"]["status"] == "resolved"
    assert resolved["saved_to_brain"]["category"] == "decisions"
    decisions = (board.brain.data_dir / "decisions.md").read_text()
    assert "Start with SQLite." in decisions
    assert "Pick a database" in decisions
    assert board.list_tasks("open") == []
    assert len(board.list_tasks("resolved")) == 1

    stored = json.loads((board.brain.data_dir / "tasks.json").read_text())
    assert stored["tasks"][0]["saved_entry_id"] == resolved["saved_to_brain"]["id"]

    log = subprocess.check_output(["git", "log", "--pretty=format:%s"], cwd=board.brain.data_dir, text=True)
    assert f"[user] resolve {task['id']}" in log
    assert f"[gemini] contribute to {task['id']}" in log


def test_resolve_without_saving(board):
    task = board.create_task("T", "P")["task"]
    result = board.resolve_task(task["id"], "Verdict", save_to_brain=False)
    assert result["saved_to_brain"] is None
    assert "Verdict" not in (board.brain.data_dir / "decisions.md").read_text()


def test_errors(board):
    task = board.create_task("T", "P")["task"]
    with pytest.raises(TaskError):
        board.add_contribution("task-missing", "gemini", "x")
    with pytest.raises(TaskError):
        board.create_task("", "P")
    board.resolve_task(task["id"], "done")
    with pytest.raises(TaskError):
        board.add_contribution(task["id"], "gemini", "late")
    with pytest.raises(TaskError):
        board.resolve_task(task["id"], "again")
    with pytest.raises(TaskError):
        board.list_tasks("weird")


def test_undo_reverts_task_change(board):
    task = board.create_task("T", "P")["task"]
    board.add_contribution(task["id"], "claude", "idea")
    board.brain.undo()
    assert board.get_task(task["id"])["contributions"] == []


@pytest.mark.parametrize("broken", ["{", "null", '{"tasks":[null]}'])
def test_preserve_damaged_board(board, broken):
    board.path.write_text(broken)
    with pytest.raises(TaskError):
        board.create_task("Example", "Question")
    assert board.path.read_text() == broken
