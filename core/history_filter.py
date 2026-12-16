"""
Search and filter the generation history: by words in the requirement, the
project, a revision's note or the test cases; by the day a run was saved; and
by its kind (pasted text, an uploaded file, a Jira or GitHub issue, an accepted revision).

Everything is worked out from the entries themselves, with no AI call and no
index to keep in step: the history holds at most a few hundred runs.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, datetime

KIND_PASTED = "Pasted text"
KIND_FILE = "Uploaded file"
KIND_ISSUE = "Issue"
KIND_REVISION = "Revision"
KINDS = (KIND_PASTED, KIND_FILE, KIND_ISSUE, KIND_REVISION)

# The source a run from an uploaded file is saved with: "<file name>: 3 of 4 section(s)".
_FILE_EXCERPT = re.compile(r": \d+ of \d+ section\(s\)$")
# The test case fields a search looks in.
_CASE_FIELDS = (
    "test_id",
    "module",
    "title",
    "precondition",
    "steps",
    "test_data",
    "expected_result",
)


def entry_kind(entry: dict) -> str:
    """How the run was made: saved with newer entries, worked out from older ones."""
    kind = entry.get("kind")
    if kind in KINDS:
        return kind
    if entry.get("note"):
        return KIND_REVISION
    if _FILE_EXCERPT.search(str(entry.get("requirement_excerpt") or "")):
        return KIND_FILE
    return KIND_PASTED


def entry_date(entry: dict) -> date | None:
    """The day the run was saved, from its "YYYY-MM-DD HH:MM:SS" timestamp; None if unreadable."""
    try:
        return datetime.strptime(str(entry.get("timestamp") or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _search_text(entry: dict) -> str:
    """Every searchable text of the entry, case-folded, one line per value."""
    parts = [
        entry.get("project_name"),
        entry.get("requirement_excerpt"),
        entry.get("requirement_text"),
        entry.get("note"),
    ]
    result = entry.get("result")
    cases = result.get("test_cases") if isinstance(result, dict) else None
    for case in cases if isinstance(cases, list) else []:
        if isinstance(case, dict):
            parts.extend(case.get(field) for field in _CASE_FIELDS)
    return "\n".join(str(part) for part in parts if part is not None).casefold()


def filter_entries(
    entries: Iterable[dict],
    query: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    kinds: Iterable[str] | None = None,
) -> list[dict]:
    """
    The entries that match every filter given, in the order they came.

    `query`: each word must appear somewhere in the entry (any case). `date_from` and
    `date_to` include their own day; with either set, an entry whose date can't be read is
    left out. `kinds`: the kinds to keep (empty or None keeps every kind).
    """
    words = query.casefold().split()
    wanted_kinds = set(kinds or ())
    dated = date_from is not None or date_to is not None
    found = []
    for entry in entries:
        # The cheap checks first, so the text is only searched for entries still in.
        if wanted_kinds and entry_kind(entry) not in wanted_kinds:
            continue
        if dated:
            day = entry_date(entry)
            if day is None or (date_from and day < date_from) or (date_to and day > date_to):
                continue
        if words:
            text = _search_text(entry)
            if not all(word in text for word in words):
                continue
        found.append(entry)
    return found
