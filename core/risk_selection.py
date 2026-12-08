"""
Risk-based test selection: which test cases to run first after a change.

Each test case gets a score, impact x likelihood, from a fixed formula (see
`formula_markdown`), with no AI:

- impact: the case covers a changed requirement id (through its `covers` links),
  or its module is a changed module or matches a changed file path, or neither;
- likelihood: its priority, the runs it failed in across the JUnit / Playwright
  reports given (see core.automated_results), and whether it is in an area the
  user marked as defect-prone.

The ranked list can then be cut to the first N cases or to a time budget, using
the case's own duration estimate, the time the reports give for it, or a default.
"""
from __future__ import annotations

import csv
import functools
import io
import math
import re
import unicodedata

from core.excel_exporter import COLUMNS, COVERS_COLUMN
from core.result_utils import TEST_CASE_FIELDS, build_edited_result, parse_covers
from core.tm_exporters import _neutralise

IMPACT_REQUIREMENT = 3
IMPACT_MODULE = 2
IMPACT_NONE = 1
PRIORITY_POINTS = {"High": 3, "Medium": 2, "Low": 1}
DEFAULT_PRIORITY = "Medium"
FAILURE_POINTS_CAP = 3
DEFECT_PRONE_POINTS = 2
DEFAULT_MINUTES = 5.0

# The fields an uploaded file can fill: the test case's own, its criteria and a duration.
MAPPED_FIELDS = TEST_CASE_FIELDS + ("covers", "duration")

_PRIORITY_ALIASES = {
    "high": "High", "highest": "High", "critical": "High", "blocker": "High", "urgent": "High",
    "p0": "High", "p1": "High",
    "medium": "Medium", "normal": "Medium", "major": "Medium", "p2": "Medium",
    "low": "Low", "lowest": "Low", "minor": "Low", "trivial": "Low", "p3": "Low", "p4": "Low",
}

# Header names each field is guessed from, besides the field name and the app's own Excel labels.
_HEADER_ALIASES = {
    "test_id": ["id", "caseid", "testcaseid", "key"],
    "module": ["section", "component", "feature", "area", "suite", "folder"],
    "title": ["title", "name", "summary", "testcase", "testcasename"],
    "precondition": ["preconditions"],
    "steps": ["steps", "step"],
    "test_data": ["data"],
    "expected_result": ["expected", "expectedresults"],
    "priority": [],
    "type": ["testtype"],
    "platform": [],
    "covers": ["references", "refs", "requirement", "requirements", "requirementid", "requirementids",
               "acceptancecriteria"],
    "duration": ["estimate", "estimatedduration", "estimatedtime", "estimatedminutes", "durationmin",
                 "durationminutes", "minutes", "time"],
}

_TERM_SEPARATOR = re.compile(r"[,;\n]+")
_ID_SEPARATOR = re.compile(r"[,;\s]+")
_ID_IN_TEXT = re.compile(r"\b[A-Za-z]{1,10}[-_ ]?\d+(?:\.\d+)*\b")
_DIFF_GIT = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_DIFF_FILE = re.compile(r"^(\+\+\+|---) (.+?)(?:\t.*)?$")
_STAT = re.compile(r"^\s*(\S[^|]*?)\s+\|\s+(?:\d+|Bin\b)")
_NAME_STATUS = re.compile(r"^[AMDRCTUX]\d*\t(.+)$")
_PLAIN_PATH = re.compile(r"[\w./\\@+~-]+")
_FILE_SUFFIX = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_CLOCK = re.compile(r"(\d+):(\d{1,2})(?::(\d{1,2}))?")
_UNITS = re.compile(r"(?:\d+(?:\.\d+)?\s*[a-z]+\s*)+")
_UNIT_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)")
_UNIT_MINUTES = {
    "h": 60, "hr": 60, "hrs": 60, "hour": 60, "hours": 60,
    "m": 1, "min": 1, "mins": 1, "minute": 1, "minutes": 1,
    "s": 1 / 60, "sec": 1 / 60, "secs": 1 / 60, "second": 1 / 60, "seconds": 1 / 60,
}


def formula_markdown() -> str:
    """The scoring formula as shown in the UI, from the same weights the code uses."""
    points = ", ".join(f"{name} {value}" for name, value in PRIORITY_POINTS.items())
    return (
        "**Score = impact × likelihood**, worked out without AI.\n\n"
        f"- **Impact**: {IMPACT_REQUIREMENT} when the test case covers a changed requirement id; "
        f"{IMPACT_MODULE} when its module is a changed module or matches a changed file path; "
        f"{IMPACT_NONE} otherwise.\n"
        f"- **Likelihood** = priority ({points}; not set counts as {DEFAULT_PRIORITY}) "
        f"+ recent failures (1 per run it failed in, up to {FAILURE_POINTS_CAP}) "
        f"+{DEFECT_PRONE_POINTS} when it is in a defect-prone area.\n"
        "- Equal scores: higher impact first, then more failed runs, then table order."
    )


# --- text helpers ---

def _tokens(text) -> list[str]:
    """Lower-case words without accents, split at camelCase and between letters and digits."""
    text = str(text or "").replace("đ", "d").replace("Đ", "D")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub(r"([^\W\d_])(\d)", r"\1 \2", text)
    text = re.sub(r"(\d)([^\W\d_])", r"\1 \2", text)
    return re.sub(r"[\W_]+", " ", text).casefold().split()


def normalise_name(text) -> str:
    """
    A test name to compare: words as `_tokens` gives them, without a leading "test" word
    ("test_successful_login"); one followed by a number is kept, as in the id TEST_001.
    """
    return _normalise_text(str(text or ""))


# Report names repeat across runs: each is worked out once.
@functools.lru_cache(maxsize=65536)
def _normalise_text(text: str) -> str:
    words = _tokens(text)
    if len(words) > 1 and words[0] == "test" and not words[1].isdigit():
        words = words[1:]
    return " ".join(words)


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _words(text) -> set[str]:
    """The words of a module, area or title, plurals as singulars ("orders" is "order")."""
    return {_singular(word) for word in _tokens(text)}


def _path_words(path: str) -> set[str]:
    path = _FILE_SUFFIX.sub("", path.strip())
    return {word for part in re.split(r"[/\\]+", path) for word in _words(part)}


def _overlap(first: set[str], second: set[str]) -> bool:
    """One set of words holds the other: "profile" and "User Profile" are the same area."""
    return bool(first) and bool(second) and (first <= second or second <= first)


def _id_key(value: str) -> str:
    """"AC-1", "ac1" and "AC_1" are the same requirement."""
    return re.sub(r"[\s_-]+", "", str(value)).upper()


def _terms(text: str, separator=_TERM_SEPARATOR) -> list[str]:
    terms = (" ".join(part.split()) for part in separator.split(str(text or "")))
    return list(dict.fromkeys(term for term in terms if term))


# --- the change ---

def parse_changed_files(text: str) -> list[str]:
    """
    The file paths a pasted change names, in order: a unified or git diff (its file
    headers), `git diff --stat`, `git diff --name-status` or `--name-only`, or one path a line.
    """
    paths: list[str] = []
    lines = str(text or "").splitlines()
    is_diff = any(_DIFF_GIT.match(line) or line.startswith("+++ ") for line in lines)
    pending_old = ""
    for line in lines:
        if is_diff:
            git = _DIFF_GIT.match(line)
            header = _DIFF_FILE.match(line)
            if git:
                paths.append(git.group(2))
            elif header and header.group(1) == "---":
                pending_old = header.group(2)
            elif header:
                new = header.group(2)
                path = pending_old if new == "/dev/null" else new
                paths.append(re.sub(r"^[ab]/", "", path))
            continue
        stat = _STAT.match(line)
        name_status = _NAME_STATUS.match(line)
        if stat:
            paths.append(stat.group(1).strip())
        elif name_status:
            paths.append(name_status.group(1).split("\t")[-1].strip())
        else:
            candidate = line.strip()
            if _PLAIN_PATH.fullmatch(candidate) and ("/" in candidate or _FILE_SUFFIX.search(candidate)):
                paths.append(candidate)
    return list(dict.fromkeys(path for path in paths if path and path != "/dev/null"))


def known_requirement_ids(cases: list[dict]) -> list[str]:
    """Every requirement id the cases cover, in order."""
    return list(dict.fromkeys(item for case in cases for item in parse_covers(case.get("covers"))))


def build_change(requirement_ids: str = "", modules: str = "", files: str | list[str] = "",
                 known_ids=()) -> dict:
    """
    The change to rank against: {"requirement_ids", "modules", "files"}. Typed ids are kept
    (spelled as the cases spell them when they cover one); a requirement id the pasted files
    or diff text mention (a commit message, say) is added when a case covers it. `files` is
    one text or several (pasted paths and an uploaded diff), each read on its own.
    """
    texts = [files] if isinstance(files, str) else list(files)
    known = {_id_key(item): item for item in known_ids}
    ids: dict[str, str] = {}
    for item in _terms(requirement_ids, _ID_SEPARATOR):
        ids.setdefault(_id_key(item), known.get(_id_key(item), item))
    for text in texts:
        for match in _ID_IN_TEXT.finditer(str(text or "")):
            key = _id_key(match.group(0))
            if key in known:
                ids.setdefault(key, known[key])
    paths = [path for text in texts for path in parse_changed_files(text)]
    return {"requirement_ids": list(ids.values()), "modules": _terms(modules), "files": list(dict.fromkeys(paths))}


# --- test reports ---

class ReportMatcher:
    """
    Finds the test case an automated test (an entry of a parsed report's "tests") belongs to:

    - "exact": its id, its name or the last title of its name is a case's test id or title;
    - "normalised": the same once case, accents, separators, camelCase and a leading "test"
      are set aside ("test_successful_login" is "Successful login");
    - "id in name": a case's test id (one with a digit) appears in its name as whole words
      ("TC_LOGIN_1 logs in"), the longest id first, so TC_LOGIN_10 is not TC_LOGIN_1. Only
      ids with both letters and digits are searched for: a bare number would match too much.

    At each step the first case in table order wins.
    """

    def __init__(self, cases: list[dict]):
        self._exact: tuple[dict, dict] = ({}, {})
        self._normalised: tuple[dict, dict] = ({}, {})
        # Ids searched for inside names, by their words: {words: (length of the id, position)}.
        self._contained: dict[tuple[str, ...], tuple[int, int]] = {}
        for position, case in enumerate(cases):
            for slot, field in enumerate(("test_id", "title")):
                value = str(case.get(field) or "").strip()
                if not value:
                    continue
                self._exact[slot].setdefault(value, position)
                normalised = normalise_name(value)
                if normalised:
                    self._normalised[slot].setdefault(normalised, position)
                    # Only an id with a letter and a digit is searched for inside names.
                    words = normalised.split()
                    if field == "test_id" and any(w.isdigit() for w in words) and not all(
                        w.isdigit() for w in words
                    ):
                        self._contained.setdefault(tuple(words), (len(normalised), position))
        self._longest = max((len(words) for words in self._contained), default=0)

    def match(self, test: dict) -> tuple[int, str] | None:
        """(position of the case in the list, how it matched), or None."""
        name = str(test.get("name") or "").strip()
        test_id = str(test.get("test_id") or "").strip()
        keys = [key for key in dict.fromkeys([test_id, name, name.rsplit(" › ", 1)[-1].strip()]) if key]
        for lookup in self._exact:
            for key in keys:
                if key in lookup:
                    return lookup[key], "exact"
        normalised = [normalise_name(key) for key in keys]
        for lookup in self._normalised:
            for key in normalised:
                if key and key in lookup:
                    return lookup[key], "normalised"
        # Every run of words in the names that is a case's id; the longest id wins, then the
        # earliest case (a dict lookup per run of words, not a scan of every id per test).
        best = None
        for key in normalised:
            words = key.split()
            for size in range(1, min(self._longest, len(words)) + 1):
                for start in range(len(words) - size + 1):
                    found = self._contained.get(tuple(words[start:start + size]))
                    if found is not None and (best is None or (-found[0], found[1]) < (-best[0], best[1])):
                        best = found
        if best is not None:
            return best[1], "id in name"
        return None


def report_history(cases: list[dict], reports: list[dict]) -> dict:
    """
    What the reports (each one run, as core.automated_results.parse_test_results gives it)
    say about each case: {"runs": number of reports, "cases": {position: {"runs",
    "failed_runs", "durations" (seconds), "matched_by"}}, "unmatched": names of report tests
    that match no case}. A skipped test did not run; a case matched by several tests of one
    report counts one run, failed when any of them failed.
    """
    matcher = ReportMatcher(cases)
    per_case: dict[int, dict] = {}
    unmatched: dict[str, None] = {}
    for report in reports:
        this_run: dict[int, bool] = {}
        for test in report.get("tests", []):
            if test.get("status") == "skipped":
                continue
            found = matcher.match(test)
            if found is None:
                unmatched.setdefault(str(test.get("name") or test.get("test_id") or ""))
                continue
            position, how = found
            entry = per_case.setdefault(position, {"runs": 0, "failed_runs": 0, "durations": [], "matched_by": []})
            if how not in entry["matched_by"]:
                entry["matched_by"].append(how)
            if test.get("duration") is not None:
                entry["durations"].append(float(test["duration"]))
            this_run[position] = this_run.get(position, False) or test.get("status") == "failed"
        for position, failed in this_run.items():
            per_case[position]["runs"] += 1
            per_case[position]["failed_runs"] += int(failed)
    return {"runs": len(reports), "cases": per_case, "unmatched": list(unmatched)}


# --- ranking ---

def parse_minutes(value) -> float | None:
    """
    A duration in minutes: a number ("5", 2.5), with units ("1h 30m", "90s", "10 min"), or a
    clock ("2:30" is 2.5 minutes, "01:00:00" an hour). None when missing or not a duration.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) and value >= 0 else None
    text = str(value).strip().casefold()
    if _NUMBER.fullmatch(text):
        return float(text.replace(",", "."))
    clock = _CLOCK.fullmatch(text)
    if clock:
        first, second, third = (int(part) if part else 0 for part in clock.groups())
        return first * 60 + second + third / 60 if clock.group(3) else first + second / 60
    if text and _UNITS.fullmatch(text):
        total = 0.0
        for number, unit in _UNIT_PART.findall(text):
            if unit not in _UNIT_MINUTES:
                return None
            total += float(number) * _UNIT_MINUTES[unit]
        return total
    return None


def _priority(value) -> tuple[str, str]:
    """(High, Medium or Low, a note when the value was not one of them)."""
    text = str(value or "").strip()
    if not text:
        return DEFAULT_PRIORITY, f"priority not set (counted as {DEFAULT_PRIORITY})"
    known = _PRIORITY_ALIASES.get(re.sub(r"\s+", "", text).casefold())
    if known is None:
        return DEFAULT_PRIORITY, f"priority '{text}' unknown (counted as {DEFAULT_PRIORITY})"
    return known, f"priority {known}"


def _runs_note(failed: int, runs: int) -> str:
    plural = "s" if runs != 1 else ""
    return f"failed in {failed} of {runs} run{plural}" if failed else (
        f"passed in all {runs} runs" if runs > 1 else "passed in 1 run"
    )


def rank_tests(cases: list[dict], change: dict | None = None, history: dict | None = None,
               defect_areas: str = "") -> list[dict]:
    """
    Every case with its score and the parts of it, best first. Each row: {"rank", "position",
    "test_id", "title", "module", "priority", "impact", "priority_points", "failed_runs", "runs",
    "failure_points", "defect_area", "defect_points", "likelihood", "score", "minutes",
    "minutes_source", "reason", "case"}.
    """
    change = change or {}
    changed_ids = {_id_key(item) for item in change.get("requirement_ids", [])}
    module_terms = [(term, _words(term)) for term in change.get("modules", [])]
    file_words = [(path, _path_words(path)) for path in change.get("files", [])]
    has_change = bool(changed_ids or module_terms or file_words)
    areas = [(term, _words(term)) for term in _terms(defect_areas)]
    history_cases = (history or {}).get("cases", {})

    rows = []
    for position, case in enumerate(cases):
        test_id = str(case.get("test_id") or "").strip() or f"(row {position + 1})"
        module = str(case.get("module") or "").strip()
        title = str(case.get("title") or "").strip()
        module_words, title_words = _words(module), _words(title)

        covered = [item for item in parse_covers(case.get("covers")) if _id_key(item) in changed_ids]
        changed_term = next((term for term, words in module_terms if _overlap(words, module_words)), None)
        changed_path = next((path for path, words in file_words if module_words and module_words <= words), None)
        if covered:
            impact, impact_note = IMPACT_REQUIREMENT, "covers changed " + ", ".join(covered)
        elif changed_term is not None:
            impact, impact_note = IMPACT_MODULE, f"module {module} is in the change"
        elif changed_path is not None:
            impact, impact_note = IMPACT_MODULE, f"module {module} matches changed file {changed_path}"
        else:
            impact, impact_note = IMPACT_NONE, "not linked to the change" if has_change else "no change given"
        reasons = [impact_note]

        priority, priority_note = _priority(case.get("priority"))
        reasons.append(priority_note)

        seen = history_cases.get(position)
        runs = seen["runs"] if seen else 0
        failed_runs = seen["failed_runs"] if seen else 0
        if runs:
            reasons.append(_runs_note(failed_runs, runs))

        area = next(
            (term for term, words in areas if _overlap(words, module_words) or (words and words <= title_words)),
            None,
        )
        if area is not None:
            reasons.append(f"defect-prone area: {area}")

        minutes, source = parse_minutes(case.get("duration")), "test case"
        if minutes is None and seen and seen["durations"]:
            minutes, source = round(sum(seen["durations"]) / len(seen["durations"]) / 60, 2), "report"
        if minutes is None:
            source = ""

        priority_points = PRIORITY_POINTS[priority]
        failure_points = min(failed_runs, FAILURE_POINTS_CAP)
        defect_points = DEFECT_PRONE_POINTS if area is not None else 0
        likelihood = priority_points + failure_points + defect_points
        rows.append({
            "rank": 0, "position": position, "test_id": test_id, "title": title, "module": module,
            "priority": str(case.get("priority") or "").strip(), "impact": impact,
            "priority_points": priority_points, "failed_runs": failed_runs, "runs": runs,
            "failure_points": failure_points, "defect_area": area or "", "defect_points": defect_points,
            "likelihood": likelihood, "score": impact * likelihood, "minutes": minutes,
            "minutes_source": source, "reason": "; ".join(reasons), "case": case,
        })
    rows.sort(key=lambda row: (-row["score"], -row["impact"], -row["failed_runs"], row["position"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def select_tests(rows: list[dict], top_n: int = 0, budget_minutes: float = 0,
                 default_minutes: float = DEFAULT_MINUTES) -> dict:
    """
    The first rows of the ranking, up to `top_n` cases and `budget_minutes` (0 means no limit).
    The cut keeps the ranking's order: it stops at the first case that does not fit, rather
    than skipping it for smaller ones further down. A case with no duration takes
    `default_minutes`. Returns {"rows", "minutes", "assumed" (cases on the default),
    "stopped_by" ("top N", "time budget" or "")}.
    """
    selected, total, assumed, stopped = [], 0.0, 0, ""
    for row in rows:
        if top_n and len(selected) >= top_n:
            stopped = "top N"
            break
        minutes = row.get("minutes")
        guessed = minutes is None
        minutes = default_minutes if guessed else minutes
        if budget_minutes and total + minutes > budget_minutes + 1e-9:
            stopped = "time budget"
            break
        selected.append(row)
        total += minutes
        assumed += int(guessed)
    return {"rows": selected, "minutes": round(total, 2), "assumed": assumed, "stopped_by": stopped}


# --- import and export ---

def _header_key(header) -> str:
    return re.sub(r"[\W_]+", "", str(header or "")).casefold()


def guess_mapping(headers: list[str]) -> dict[str, str]:
    """
    {field: header} for MAPPED_FIELDS, guessed from the header names alone (the app's own
    Excel export, field names and common tool names such as Section, References or Estimate).
    A field with no likely header maps to "". Each header is used once.
    """
    labels = {field: label for field, label, _ in COLUMNS + [COVERS_COLUMN]}
    by_key = {}
    for header in headers:
        by_key.setdefault(_header_key(header), header)
    mapping, used = {}, set()
    for field in MAPPED_FIELDS:
        names = [field, labels.get(field, "")] + _HEADER_ALIASES.get(field, [])
        found = next(
            (by_key[_header_key(name)] for name in names
             if name and _header_key(name) in by_key and by_key[_header_key(name)] not in used),
            "",
        )
        if found:
            used.add(found)
        mapping[field] = found
    return mapping


def cases_from_rows(rows: list[dict], mapping: dict[str, str]) -> list[dict]:
    """Uploaded rows as test cases with the mapped fields; `covers` as a list, rows left blank dropped."""
    def value(row: dict, field: str) -> str:
        column = mapping.get(field) or ""
        cell = row.get(column) if column else None
        return "" if cell is None else str(cell).strip()

    cases = []
    for row in rows:
        case = {field: value(row, field) for field in TEST_CASE_FIELDS}
        case["covers"] = parse_covers(row.get(mapping["covers"])) if mapping.get("covers") else []
        case["duration"] = value(row, "duration")
        if any(case[field] for field in TEST_CASE_FIELDS) or case["covers"]:
            cases.append(case)
    return cases


CSV_HEADERS = [
    "Rank", "Test ID", "Title", "Module", "Priority", "Score", "Impact", "Likelihood",
    "Priority points", "Failure points", "Failed runs", "Runs", "Defect-prone points",
    "Minutes", "Minutes from", "Reason",
]


def selection_csv(rows: list[dict]) -> bytes:
    """The selection with its score breakdown, as CSV (UTF-8 with a BOM, for spreadsheets)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_HEADERS)
    for row in rows:
        minutes = "" if row["minutes"] is None else f"{row['minutes']:g}"
        values = [
            row["rank"], row["test_id"], row["title"], row["module"], row["priority"], row["score"],
            row["impact"], row["likelihood"], row["priority_points"], row["failure_points"],
            row["failed_runs"], row["runs"], row["defect_points"], minutes, row["minutes_source"],
            row["reason"],
        ]
        writer.writerow([_neutralise(str(value)) for value in values])
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def selection_result(rows: list[dict], acceptance_criteria: list | None = None) -> dict:
    """The selected cases, in rank order, as a test case set the Excel and tool exporters take."""
    cases = []
    for row in rows:
        case = row["case"]
        cleaned = {field: str(case.get(field) or "").strip() for field in TEST_CASE_FIELDS}
        cleaned["covers"] = parse_covers(case.get("covers"))
        cases.append(cleaned)
    return build_edited_result({"acceptance_criteria": list(acceptance_criteria or [])}, cases)
