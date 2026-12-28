#!/usr/bin/env python3
"""Scan Git-tracked files for secrets and personal information.

Only the file, line number, and rule name are printed, never the matched value.
Private terms can be supplied from outside the source tree.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

RULES = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    "provider API key": re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|sk-or-v1-[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{30,}|xai-[A-Za-z0-9]{16,})\b"),
    "AWS access key": re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    "email address": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "personal home path": re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+"),
    "workspace path": re.compile(r"/workspace/[A-Za-z0-9._-]+"),
    "phone number": re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)"),
    "private IP address": re.compile(
        r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
        r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
    ),
    "assigned credential": re.compile(
        r"""(?i)["']?(?:password|refresh_token|access_token|api_key|client_secret)["']?\s*[:=]\s*["'][A-Za-z0-9_+/=.-]{20,}["']"""
    ),
    "long opaque credential": re.compile(r"\b[A-Za-z0-9_-]{40,}\b"),
}

# Placeholder addresses that are safe to publish.
ALLOWED_EMAILS = {"user" + "@" + "example.com", "hivemind" + "@" + "example.com"}

FORBIDDEN_FILES = [
    ".env",
    "*.log",
    "*token*",
    "*secret*",
    "tasks.json",
    "profile.md",
    "decisions.md",
    "notes.md",
    "wr-*.json",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deny-file", type=Path, help="File with extra private terms, one per line.")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    output = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    files = [name for name in output.decode().split("\0") if name]
    if not files:
        print("No tracked files found. Stage or commit files before scanning.", file=sys.stderr)
        return 2

    denied = []
    if location := os.getenv("HIVEMIND_DENY_FILE"):
        denied.extend(line.strip().casefold() for line in Path(location).read_text().splitlines())
    if args.deny_file:
        denied += [line.strip().casefold() for line in args.deny_file.read_text().splitlines() if line.strip()]

    if not any(denied):
        print("WARNING: No external deny terms loaded. Personal names are NOT checked. "
              "Set HIVEMIND_DENY_FILE or use --deny-file.", file=sys.stderr)

    hits = 0

    def report(name: str, line: int, rule: str) -> None:
        nonlocal hits
        hits += 1
        print(f"{name}:{line}: {rule}")

    for name in files:
        if any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(Path(name).name, p) for p in FORBIDDEN_FILES):
            report(name, 0, "forbidden runtime file")
        content = subprocess.check_output(["git", "show", f":{name}"], cwd=root).decode("utf-8", errors="replace")
        for number, line in enumerate(content.splitlines(), 1):
            for rule, pattern in RULES.items():
                for match in pattern.finditer(line):
                    if rule == "email address" and match.group(0).lower() in ALLOWED_EMAILS:
                        continue
                    if rule == "long opaque credential":
                        value = match.group(0)
                        if not (any(c.isdigit() for c in value) and any(c.isalpha() for c in value)):
                            continue
                    report(name, number, rule)
            folded = line.casefold()
            for term in denied:
                if term and term in folded:
                    report(name, number, "private term")

    print(f"Scanned {len(files)} tracked files: {hits} hits.")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
