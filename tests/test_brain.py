import subprocess

import pytest

from hivemind.brain import Brain, BrainError


@pytest.fixture
def brain(tmp_path):
    return Brain(tmp_path / "brain")


def git_log(brain):
    return subprocess.check_output(["git", "log", "--pretty=format:%s"], cwd=brain.data_dir, text=True).splitlines()


def test_initializes_git_repo_and_files(brain):
    for name in ("profile.md", "decisions.md", "notes.md", "tasks.json", ".git"):
        assert (brain.data_dir / name).exists()
    assert (brain.data_dir / "projects").is_dir()
    assert (brain.data_dir / "war_room").is_dir()
    assert git_log(brain)[0].startswith("init shared brain")


def test_add_creates_entry_and_commit(brain):
    result = brain.add("Prefers plain English explanations.", source="chatgpt", category="profile")
    entry = result["entry"]
    assert entry["id"].startswith("hm-")
    assert entry["timestamp"].endswith("Z")
    assert entry["source"] == "chatgpt"
    assert entry["category"] == "profile"
    assert result["commit"]
    assert git_log(brain)[0] == f"[chatgpt] add {entry['id']} to profile"
    text = (brain.data_dir / "profile.md").read_text()
    assert "Prefers plain English explanations." in text
    assert f"[{entry['id']}]" in text


def test_project_category_creates_project_file(brain):
    entry = brain.add("Use a dark theme.", source="gemini", category="My Cool App")["entry"]
    assert entry["category"] == "projects/my-cool-app"
    assert (brain.data_dir / "projects" / "my-cool-app.md").exists()


def test_source_aliases_and_unknown_sources(brain):
    assert brain.add("a", source="OpenAI")["entry"]["source"] == "chatgpt"
    assert brain.add("b", source="Grok Bot")["entry"]["source"] == "grok"
    assert brain.add("c", source="Some Agent!")["entry"]["source"] == "some-agent"


def test_text_is_capped_and_single_line(brain):
    entry = brain.add("word " * 500 + "\n\nnewline", source="user")["entry"]
    assert len(entry["text"]) <= 1000
    assert "\n" not in entry["text"]
    with pytest.raises(BrainError):
        brain.add("   ")


def test_update_and_remove(brain):
    entry = brain.add("old text", source="user")["entry"]
    updated = brain.update(entry["id"], "new text", source="claude")
    assert updated["entry"]["text"] == "new text"
    assert git_log(brain)[0].startswith("[claude] update")
    removed = brain.remove(entry["id"], source="grok")
    assert removed["removed"]["id"] == entry["id"]
    assert git_log(brain)[0].startswith("[grok] delete")
    with pytest.raises(BrainError):
        brain.get(entry["id"])


def test_undo_last_change(brain):
    a = brain.add("first", source="user")["entry"]
    b = brain.add("second", source="gemini")["entry"]
    result = brain.undo()
    assert result["undone_message"].startswith("[gemini] add")
    ids = {e.id for e in brain.list_entries()}
    assert a["id"] in ids and b["id"] not in ids
    assert git_log(brain)[0].startswith("undo: revert")
    # A second undo steps back past the already-undone change.
    brain.undo()
    assert a["id"] not in {e.id for e in brain.list_entries()}


def test_undo_specific_commit_and_delete_restore(brain):
    a = brain.add("keep me", source="user")
    brain.add("other", source="user")
    brain.remove(a["entry"]["id"])
    assert a["entry"]["id"] not in {e.id for e in brain.list_entries()}
    brain.undo()  # undo the delete
    assert a["entry"]["id"] in {e.id for e in brain.list_entries()}
    brain.undo(a["commit"])  # undo the original add
    assert a["entry"]["id"] not in {e.id for e in brain.list_entries()}


def test_undo_errors(brain):
    with pytest.raises(BrainError):
        brain.undo()
    with pytest.raises(BrainError):
        brain.undo("zzzz")
    with pytest.raises(BrainError):
        brain.undo("not a hash!")


def test_history_lists_sources(brain):
    brain.add("hello", source="chatgpt")
    history = brain.history()
    assert history[0]["source"] == "chatgpt"
    assert history[0]["message"].startswith("[chatgpt] add")
    assert history[-1]["message"].startswith("init shared brain")


def test_search_keyword_and_filters(brain):
    brain.add("Likes pixel art dashboards", source="chatgpt", category="profile")
    brain.add("Pixel art must be sharp", source="gemini", category="profile")
    brain.add("Deploy on Friday", source="grok", category="Launch Plan")
    hits = brain.search("pixel")
    assert len(hits) == 2
    assert len(brain.search("pixel", source="gemini")) == 1
    assert brain.search("pixel", source="gemini")[0]["source"] == "gemini"
    assert len(brain.search("", project="launch plan")) == 1
    assert len(brain.search("", category="profile")) == 2
    assert brain.search("nonexistentword") == []


def test_read_groups_by_file(brain):
    brain.add("x", category="profile")
    brain.add("y", category="notes")
    data = brain.read()
    assert data["count"] == 2
    assert "profile.md" in data["categories"]
    assert brain.read("notes")["count"] == 1


def test_context_for_prefers_relevant(brain):
    brain.add("The launch plan uses a blue logo", category="notes")
    brain.add("Unrelated cooking note", category="notes")
    ctx = brain.context_for("What color is the launch logo?")
    assert ctx and "blue logo" in ctx[0]["text"]


def test_persists_across_instances(brain):
    brain.add("persisted", source="user")
    again = Brain(brain.data_dir)
    assert any(e.text == "persisted" for e in again.list_entries())
