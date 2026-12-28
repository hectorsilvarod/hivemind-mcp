"""Shared Git-backed brain.

Memories are plain Markdown files inside a configurable data directory that is
itself a local Git repository:

* `profile.md` - stable facts and preferences
* `decisions.md` - decisions, including War Room verdicts
* `notes.md` - everything else
* `projects/<slug>.md` - one file per project

Each memory is one Markdown list item with a small HTML comment that carries its
metadata (id, UTC timestamp, source, category). Every write, edit, or delete is
committed to Git, so the history is a full audit log and any change can be undone.
"""

from __future__ import annotations

import os
import re
import secrets
import difflib
import subprocess
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import MAX_ENTRY_CHARS, SOURCES

GIT_NAME = "hivemind-mcp"
GIT_EMAIL = "hivemind@example.com"

_LOCK = threading.RLock()


def _find_block(lines: list[str], block: list[str]) -> int | None:
    n = len(block)
    for i in range(len(lines) - n + 1):
        if lines[i: i + n] == block:
            return i
    return None

_ENTRY_RE = re.compile(
    r"^- \[(?P<id>hm-[0-9a-f]{8})\] (?P<text>.*?) "
    r"<!-- src:(?P<source>[a-z0-9-]+) ts:(?P<ts>\S+) cat:(?P<category>[a-z0-9/_-]+) -->\s*$"
)

_BASE_FILES = {
    "profile.md": "# Profile\n\nStable facts and preferences shared with every AI.\n\n",
    "decisions.md": "# Decisions\n\nDecisions made by you, your AIs, and the AI War Room.\n\n",
    "notes.md": "# Notes\n\nGeneral shared notes.\n\n",
}


class BrainError(ValueError):
    """Raised for invalid brain operations (bad input, missing entry, ...)."""


@dataclass
class Entry:
    id: str
    timestamp: str
    source: str
    category: str
    text: str
    file: str

    def to_dict(self) -> dict:
        return asdict(self)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return slug[:60]


def normalize_source(source: str | None) -> str:
    value = (source or "user").strip().lower().replace(" ", "-").replace("_", "-")
    aliases = {
        "gpt": "chatgpt",
        "openai": "chatgpt",
        "chatgpt-app": "chatgpt",
        "google-gemini": "gemini",
        "xai": "grok",
        "grok-bot": "grok",
        "anthropic": "claude",
        "human": "user",
        "me": "user",
        "dashboard": "user",
        "warroom": "war-room",
        "war-room-council": "war-room",
    }
    value = aliases.get(value, value)
    if value in SOURCES:
        return value
    # Unknown agents are still allowed, but kept to a short safe tag.
    cleaned = re.sub(r"[^a-z0-9-]", "", value)[:32]
    return cleaned or "user"


def normalize_category(category: str | None) -> str:
    value = (category or "notes").strip().lower()
    if value in {"profile", "decisions", "notes"}:
        return value
    if value.startswith("projects/"):
        value = value[len("projects/"):]
    if value.startswith("project:"):
        value = value[len("project:"):]
    if value.endswith(".md"):
        value = value[:-3]
    slug = slugify(value)
    if not slug or slug in {"profile", "decisions", "notes"}:
        return slug or "notes"
    return f"projects/{slug}"


def category_file(category: str) -> str:
    if category in {"profile", "decisions", "notes"}:
        return f"{category}.md"
    return f"{category}.md"  # projects/<slug>


def clean_text(text: str, limit: int = MAX_ENTRY_CHARS) -> str:
    if text is None:
        raise BrainError("Memory text is required.")
    value = " ".join(str(text).replace("<!--", "").replace("-->", "").split())
    if not value:
        raise BrainError("Memory text cannot be empty.")
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def _format_entry(entry: Entry) -> str:
    return (
        f"- [{entry.id}] {entry.text} "
        f"<!-- src:{entry.source} ts:{entry.timestamp} cat:{entry.category} -->\n"
    )


class Brain:
    """Read and write the shared Markdown brain with automatic Git commits."""

    def __init__(self, data_dir: str | os.PathLike):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.ensure_initialized()

    # ------------------------------------------------------------------ git
    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(
            {
                "GIT_AUTHOR_NAME": GIT_NAME,
                "GIT_AUTHOR_EMAIL": GIT_EMAIL,
                "GIT_COMMITTER_NAME": GIT_NAME,
                "GIT_COMMITTER_EMAIL": GIT_EMAIL,
                "GIT_CONFIG_NOSYSTEM": "1",
            }
        )
        result = subprocess.run(
            ["git", "-c", "commit.gpgsign=false", *args],
            cwd=self.data_dir,
            env=env,
            capture_output=True,
            text=True,
        )
        if check and result.returncode != 0:
            raise BrainError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result

    def ensure_initialized(self) -> None:
        with _LOCK:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            (self.data_dir / "projects").mkdir(exist_ok=True)
            (self.data_dir / "war_room").mkdir(exist_ok=True)
            fresh = not (self.data_dir / ".git").exists()
            if fresh:
                self._git("init", "-q", "-b", "main")
            for name, header in _BASE_FILES.items():
                path = self.data_dir / name
                if not path.exists():
                    path.write_text(header, encoding="utf-8")
            tasks = self.data_dir / "tasks.json"
            if not tasks.exists():
                tasks.write_text('{\n  "tasks": []\n}\n', encoding="utf-8")
            keep = self.data_dir / "war_room" / ".gitkeep"
            if not keep.exists():
                keep.write_text("", encoding="utf-8")
            gitignore = self.data_dir / ".gitignore"
            if not gitignore.exists():
                gitignore.write_text(".hivemind.lock\n", encoding="utf-8")
            if self._git("rev-parse", "--verify", "-q", "HEAD", check=False).returncode != 0:
                self._commit("init shared brain")
            elif self._has_changes():
                self._commit("init shared brain files")

    def _has_changes(self) -> bool:
        return bool(self._git("status", "--porcelain").stdout.strip())

    def _commit(self, message: str) -> str | None:
        self._git("add", "-A")
        if not self._git("diff", "--cached", "--quiet", check=False).returncode:
            return None
        self._git("commit", "-q", "-m", message)
        return self._git("rev-parse", "--short", "HEAD").stdout.strip()

    def commit_paths(self, message: str) -> str | None:
        """Commit any pending changes in the data directory (used by tasks/war room)."""
        with _LOCK:
            return self._commit(message)

    # -------------------------------------------------------------- parsing
    def _memory_files(self) -> list[Path]:
        files = [self.data_dir / n for n in ("profile.md", "decisions.md", "notes.md")]
        files += sorted((self.data_dir / "projects").glob("*.md"))
        return [f for f in files if f.exists()]

    def _read_file_entries(self, path: Path) -> list[Entry]:
        rel = path.relative_to(self.data_dir).as_posix()
        entries = []
        for line in path.read_text(encoding="utf-8").splitlines():
            m = _ENTRY_RE.match(line)
            if m:
                entries.append(
                    Entry(
                        id=m["id"],
                        timestamp=m["ts"],
                        source=m["source"],
                        category=m["category"],
                        text=m["text"],
                        file=rel,
                    )
                )
        return entries

    def list_entries(self) -> list[Entry]:
        with _LOCK:
            entries: list[Entry] = []
            for path in self._memory_files():
                entries.extend(self._read_file_entries(path))
            entries.sort(key=lambda e: e.timestamp, reverse=True)
            return entries

    def get(self, entry_id: str) -> Entry:
        for entry in self.list_entries():
            if entry.id == entry_id:
                return entry
        raise BrainError(f"No memory with id {entry_id!r}.")

    # ----------------------------------------------------------------- CRUD
    def _new_id(self) -> str:
        existing = {e.id for e in self.list_entries()}
        while True:
            candidate = "hm-" + secrets.token_hex(4)
            if candidate not in existing:
                return candidate

    def add(self, text: str, source: str = "user", category: str = "notes") -> dict:
        with _LOCK:
            body = clean_text(text)
            src = normalize_source(source)
            cat = normalize_category(category)
            entry = Entry(
                id=self._new_id(),
                timestamp=utc_now(),
                source=src,
                category=cat,
                text=body,
                file=category_file(cat),
            )
            path = self.data_dir / entry.file
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                title = cat.split("/", 1)[-1].replace("-", " ").title()
                path.write_text(f"# Project: {title}\n\n", encoding="utf-8")
            content = path.read_text(encoding="utf-8")
            if content and not content.endswith("\n"):
                content += "\n"
            path.write_text(content + _format_entry(entry), encoding="utf-8")
            commit = self._commit(f"[{src}] add {entry.id} to {cat}")
            return {"entry": entry.to_dict(), "commit": commit}

    def update(self, entry_id: str, text: str, source: str = "user") -> dict:
        with _LOCK:
            entry = self.get(entry_id)
            src = normalize_source(source)
            path = self.data_dir / entry.file
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            new_entry = Entry(**{**entry.to_dict(), "text": clean_text(text), "timestamp": utc_now(), "source": src})
            for i, line in enumerate(lines):
                m = _ENTRY_RE.match(line)
                if m and m["id"] == entry_id:
                    lines[i] = _format_entry(new_entry)
                    break
            path.write_text("".join(lines), encoding="utf-8")
            commit = self._commit(f"[{src}] update {entry_id} in {entry.category}")
            return {"entry": new_entry.to_dict(), "commit": commit}

    def remove(self, entry_id: str, source: str = "user") -> dict:
        with _LOCK:
            entry = self.get(entry_id)
            src = normalize_source(source)
            path = self.data_dir / entry.file
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            kept = [ln for ln in lines if not ((m := _ENTRY_RE.match(ln)) and m["id"] == entry_id)]
            path.write_text("".join(kept), encoding="utf-8")
            commit = self._commit(f"[{src}] delete {entry_id} from {entry.category}")
            return {"removed": entry.to_dict(), "commit": commit}

    # --------------------------------------------------------------- search
    def search(
        self,
        query: str = "",
        source: str | None = None,
        category: str | None = None,
        project: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        terms = [t for t in re.findall(r"[\w'-]+", (query or "").lower()) if t]
        want_source = normalize_source(source) if source else None
        want_cat = normalize_category(project or category) if (project or category) else None
        scored = []
        for entry in self.list_entries():
            if want_source and entry.source != want_source:
                continue
            if want_cat and entry.category != want_cat:
                continue
            haystack = f"{entry.text} {entry.category} {entry.source}".lower()
            if terms:
                hits = sum(1 for t in terms if t in haystack)
                if hits == 0:
                    continue
                score = hits / len(terms)
            else:
                score = 1.0
            scored.append((score, entry))
        scored.sort(key=lambda pair: (pair[0], pair[1].timestamp), reverse=True)
        limit = max(1, min(int(limit or 20), 200))
        return [{**e.to_dict(), "score": round(s, 3)} for s, e in scored[:limit]]

    def read(self, category: str | None = None) -> dict:
        """Return memories grouped by file, optionally for one category/project."""
        want_cat = normalize_category(category) if category else None
        grouped: dict[str, list[dict]] = {}
        for entry in sorted(self.list_entries(), key=lambda e: e.timestamp):
            if want_cat and entry.category != want_cat:
                continue
            grouped.setdefault(entry.file, []).append(entry.to_dict())
        return {"categories": grouped, "count": sum(len(v) for v in grouped.values())}

    def context_for(self, question: str, limit: int = 8) -> list[dict]:
        """Pick brain memories relevant to a question (keyword overlap, then recent)."""
        matches = self.search(question, limit=limit)
        relevant = [m for m in matches if m["score"] > 0]
        if len(relevant) < 3:
            seen = {m["id"] for m in relevant}
            for entry in self.list_entries():
                if entry.category in {"profile", "decisions"} and entry.id not in seen:
                    relevant.append({**entry.to_dict(), "score": 0.0})
                    seen.add(entry.id)
                if len(relevant) >= limit:
                    break
        return relevant[:limit]

    # -------------------------------------------------------------- history
    def history(self, limit: int = 30) -> list[dict]:
        with _LOCK:
            limit = max(1, min(int(limit or 30), 500))
            out = self._git(
                "log",
                f"-n{limit}",
                "--date=iso-strict",
                "--pretty=format:%h%x1f%H%x1f%cI%x1f%s",
            ).stdout
            reverted = set()
            for line in self._git("log", "--pretty=format:%s").stdout.splitlines():
                m = re.match(r"undo: revert (\w+) ", line)
                if m:
                    reverted.add(m.group(1))
            items = []
            for line in out.splitlines():
                if not line:
                    continue
                short, full, date, subject = line.split("\x1f", 3)
                src = None
                m = re.match(r"\[([a-z0-9-]+)\]", subject)
                if m:
                    src = m.group(1)
                items.append(
                    {
                        "commit": short,
                        "full_commit": full,
                        "timestamp": date,
                        "message": subject,
                        "source": src,
                        "is_undo": subject.startswith("undo: "),
                        "undone": short in reverted or full[: len(short)] in reverted,
                    }
                )
            return items

    def _reverse_patch(self, short: str) -> bool:
        """Fallback for adjacent-line conflicts: invert the commit's line changes.

        Added lines are removed only if they are all still present unchanged, and
        removed lines are restored only if they are all still absent. Otherwise
        nothing is changed, so later edits are never silently lost.
        """
        files = self._git("diff", "--name-only", f"{short}^", short).stdout.split()
        plan: list[tuple[Path, list[str]]] = []
        for name in files:
            before = self._git("show", f"{short}^:{name}", check=False)
            after = self._git("show", f"{short}:{name}", check=False)
            path = self.data_dir / name
            if before.returncode != 0 or after.returncode != 0 or not path.exists():
                return False  # file created, deleted, or missing: leave it to git revert
            old = before.stdout.splitlines(keepends=True)
            new = after.stdout.splitlines(keepends=True)
            current = path.read_text(encoding="utf-8").splitlines(keepends=True)
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
                if tag == "equal":
                    continue
                added = new[j1:j2]
                removed = old[i1:i2]
                # Remove the lines this commit added, if they still exist as-is.
                if added:
                    idx = _find_block(current, added)
                    if idx is None:
                        return False
                    del current[idx: idx + len(added)]
                # Put back the lines this commit removed, near their old position.
                if removed:
                    if _find_block(current, removed) is not None:
                        return False
                    anchor = old[i1 - 1] if i1 > 0 else None
                    pos = len(current)
                    if anchor is None:
                        pos = 0
                    else:
                        for k in range(len(current) - 1, -1, -1):
                            if current[k] == anchor:
                                pos = k + 1
                                break
                    current[pos:pos] = removed
            plan.append((path, current))
        for path, lines in plan:
            path.write_text("".join(lines), encoding="utf-8")
        return True

    def undo(self, commit: str | None = None, source: str = "user") -> dict:
        """Revert the last change (or a specific commit) with a new Git commit."""
        with _LOCK:
            if self._has_changes():
                raise BrainError("The brain has uncommitted changes; commit or discard them first.")
            if commit:
                if not re.fullmatch(r"[0-9a-fA-F]{4,40}", commit):
                    raise BrainError("Commit must be a Git commit hash.")
                target = self._git("rev-parse", "--short", "--verify", f"{commit}^{{commit}}", check=False)
                if target.returncode != 0:
                    raise BrainError(f"Unknown commit {commit!r}.")
                short = target.stdout.strip()
            else:
                short = None
                for item in self.history(limit=200):
                    if item["message"].startswith("init shared brain"):
                        continue
                    if item["is_undo"] or item["undone"]:
                        continue
                    short = item["commit"]
                    break
                if not short:
                    raise BrainError("Nothing to undo.")
            subject = self._git("log", "-1", "--pretty=format:%s", short).stdout.strip()
            if subject.startswith("init shared brain"):
                raise BrainError("The initial brain setup commit cannot be undone.")
            parents = self._git("rev-list", "--parents", "-n1", short).stdout.split()
            if len(parents) < 2:
                raise BrainError("The initial commit cannot be undone.")
            result = self._git("revert", "--no-commit", short, check=False)
            if result.returncode != 0:
                self._git("revert", "--abort", check=False)
                self._git("reset", "--hard", "-q", "HEAD", check=False)
                if not self._reverse_patch(short):
                    raise BrainError(
                        f"Could not undo {short}: later changes conflict with it. Undo newer changes first."
                    )
            self._git("add", "-A")
            self._git("commit", "-q", "-m", f"undo: revert {short} ({subject}) [{normalize_source(source)}]")
            new_commit = self._git("rev-parse", "--short", "HEAD").stdout.strip()
            return {"undone_commit": short, "undone_message": subject, "commit": new_commit}

    def stats(self) -> dict:
        entries = self.list_entries()
        by_source: dict[str, int] = {}
        for e in entries:
            by_source[e.source] = by_source.get(e.source, 0) + 1
        return {"entries": len(entries), "by_source": by_source, "commits": len(self.history(limit=500))}
