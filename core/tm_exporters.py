"""
Exports a test case set as CSV files that test management tools import, with each
step as its own step (action, test data, expected result):

- TestRail: the CSV import wizard with the "Test Case (Steps)" template and test cases
  that use multiple rows: a row with a Title starts a case, the rows below it add steps.
- Xray (Jira): the Test Case Importer for Manual tests, laid out as Xray's own sample
  files: ";" separated, UTF-8 with a BOM, rows grouped by an "Issue Id".
- Zephyr Scale: the CSV import with the "Test Script (Steps)" fields, one step per row,
  the case's fields on its first row.
- Qase: the current Qase CSV format ("V2", first column "v2.id"), laid out as Qase's own
  V2 sample file: all steps of a case in one cell, one numbered line per step with its
  text quoted.

Cells come from AI output over uploaded documents, and these files are often opened in a
spreadsheet first: a cell that would start a formula there gets a leading "'" (see
`_neutralise`).

Every tool's import wizard maps the columns and values again before importing, so the
column names follow each tool's field names but can be remapped there.

The generated test case keeps its steps as one text ("1. ...\\n2. ..."): it is split into
steps at the numbering. The test data goes with the first step and the expected result
with the last, as the generated case states them for the case as a whole.
"""
from __future__ import annotations

import csv
import io
import json
import re

from core.result_utils import parse_covers

_NUMBERED = re.compile(r"^\s*(?:step\s*)?\d+\s*[.)]\s*", re.IGNORECASE)
_BULLET = re.compile(r"^\s*[-*•]\s+")
# A sign followed by a plain number ("-1", "+84 912 345 678") is not a formula to neutralise.
_PLAIN_NUMBER = re.compile(r"[+-]\d[\d .,]*")
_FORMULA_START = ("=", "@", "\t", "\r", "+", "-")

# The generator's types, as the closest of each tool's default types.
_TESTRAIL_TYPES = {
    "UI/UX": "Usability",
    "Compatibility": "Compatibility",
    "Performance": "Performance",
    "Security": "Security",
}
_QASE_TYPES = {
    "UI/UX": "usability",
    "Compatibility": "compatibility",
    "Performance": "performance",
    "Security": "security",
}
_QASE_BEHAVIOR = {"Positive": "positive", "Negative": "negative"}
_ZEPHYR_PRIORITIES = {"High": "High", "Medium": "Normal", "Low": "Low"}

TESTRAIL_HEADERS = [
    "Title",
    "Section",
    "Template",
    "Type",
    "Priority",
    "Preconditions",
    "References",
    "Steps (Step)",
    "Steps (Expected Result)",
]
XRAY_HEADERS = [
    "Issue Id",
    "Test type",
    "Test Summary",
    "Test Priority",
    "Component",
    "Description",
    "Labels",
    "Action",
    "Data",
    "Result",
]
ZEPHYR_SCALE_HEADERS = [
    "Name",
    "Objective",
    "Precondition",
    "Folder",
    "Status",
    "Priority",
    "Labels",
    "Test Script (Steps) - Step",
    "Test Script (Steps) - Expected Result",
]
# Qase's CSV columns in their order, as in Qase's V2 ("Qase.io") sample file. The V1 file
# (first column "id") is marked deprecated in Qase's import dialog. Both sample files name
# the expected results column "steps_result", though the help text says "steps_results".
QASE_HEADERS = [
    "v2.id",
    "title",
    "description",
    "preconditions",
    "postconditions",
    "tags",
    "priority",
    "severity",
    "type",
    "behavior",
    "automation",
    "status",
    "is_flaky",
    "layer",
    "steps_type",
    "steps_actions",
    "steps_result",
    "steps_data",
    "milestone_id",
    "milestone",
    "suite_id",
    "suite_parent_id",
    "suite",
    "suite_without_cases",
    "parameters",
    "is_muted",
]


def split_steps(text: str) -> list[str]:
    """
    The steps of a test case's steps text. Numbered lines ("1.", "2)", "Step 3.") start
    a step, and lines that follow one belong to it; without numbering, each line (or
    bullet) is a step.
    """
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if any(_NUMBERED.match(line) for line in lines):
        steps: list[str] = []
        for line in lines:
            if _NUMBERED.match(line) or not steps:
                steps.append(_NUMBERED.sub("", line, count=1))
            else:
                steps[-1] += "\n" + line
        return steps
    return [_BULLET.sub("", line) for line in lines]


def _text(case: dict, field: str) -> str:
    value = case.get(field)
    return "" if value is None else str(value).strip()


def _steps(case: dict) -> list[dict]:
    """[{"action", "data", "expected"}], at least one: data on the first, expected on the last."""
    steps = [{"action": action, "data": "", "expected": ""} for action in split_steps(case.get("steps"))]
    if not steps:
        steps = [{"action": "", "data": "", "expected": ""}]
    steps[0]["data"] = _text(case, "test_data")
    steps[-1]["expected"] = _text(case, "expected_result")
    return steps


def _with_data(step: dict) -> str:
    """The action with its test data under it, for a tool whose steps have no data field."""
    if not step["data"]:
        return step["action"]
    return "\n".join(part for part in (step["action"], f"Test data: {step['data']}") if part)


def _labels(case: dict) -> list[str]:
    """Type, platform and covered criteria, as labels without spaces (Jira refuses spaces)."""
    values = [_text(case, "type"), _text(case, "platform"), *parse_covers(case.get("covers"))]
    return [re.sub(r"\s+", "_", value) for value in values if value]


def _description(case: dict) -> str:
    lines = [f"Test ID: {_text(case, 'test_id')}"]
    if _text(case, "precondition"):
        lines.append(f"Precondition: {_text(case, 'precondition')}")
    if _text(case, "platform"):
        lines.append(f"Platform: {_text(case, 'platform')}")
    return "\n".join(lines)


def _neutralise(value: str) -> str:
    """
    A cell a spreadsheet would read as a formula, with a leading "'" so it stays text: one
    that starts with "=", "@", a tab or a carriage return, or with "+" or "-" unless the
    whole cell is a plain number ("-1" and "+84 912 345 678" are kept as they are).
    """
    if value.startswith(_FORMULA_START) and not _PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value


def _csv(headers: list[str], rows: list[list[str]], delimiter: str = ",", bom: bool = False) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter)
    writer.writerow(headers)
    writer.writerows([[_neutralise(cell) for cell in row] for row in rows])
    return buffer.getvalue().encode("utf-8-sig" if bom else "utf-8")


def export_testrail_csv(result: dict) -> bytes:
    """TestRail: import with "Test cases use multiple rows" and Title to detect new cases."""
    rows = []
    for case in result.get("test_cases", []):
        for number, step in enumerate(_steps(case)):
            case_fields = (
                [
                    _text(case, "title"),
                    _text(case, "module"),
                    "Test Case (Steps)",
                    _TESTRAIL_TYPES.get(_text(case, "type"), "Functional"),
                    _text(case, "priority"),
                    _text(case, "precondition"),
                    ", ".join(parse_covers(case.get("covers"))),
                ]
                if number == 0
                else [""] * 7
            )
            rows.append(case_fields + [_with_data(step), step["expected"]])
    return _csv(TESTRAIL_HEADERS, rows)


def export_xray_csv(result: dict) -> bytes:
    """Xray Test Case Importer: Manual tests, step rows grouped by Issue Id."""
    rows = []
    for issue_id, case in enumerate(result.get("test_cases", []), start=1):
        for number, step in enumerate(_steps(case)):
            first = number == 0
            rows.append(
                [
                    str(issue_id),
                    "Manual",
                    _text(case, "title") if first else "",
                    _text(case, "priority") if first else "",
                    _text(case, "module"),
                    _description(case) if first else "",
                    ";".join(_labels(case)) if first else "",
                    step["action"],
                    step["data"],
                    step["expected"],
                ]
            )
    return _csv(XRAY_HEADERS, rows, delimiter=";", bom=True)


def export_zephyr_scale_csv(result: dict) -> bytes:
    """Zephyr Scale: one row per step, the case's fields on the first row only."""
    rows = []
    for case in result.get("test_cases", []):
        for number, step in enumerate(_steps(case)):
            case_fields = (
                [
                    _text(case, "title"),
                    f"Test ID: {_text(case, 'test_id')}",
                    _text(case, "precondition"),
                    "/" + _text(case, "module") if _text(case, "module") else "",
                    "Draft",
                    _ZEPHYR_PRIORITIES.get(_text(case, "priority"), _text(case, "priority")),
                    ",".join(_labels(case)),
                ]
                if number == 0
                else [""] * 7
            )
            rows.append(case_fields + [_with_data(step), step["expected"]])
    return _csv(ZEPHYR_SCALE_HEADERS, rows)


def _numbered(values: list[str]) -> str:
    """
    Qase's V2 step cell, as in its sample file: one line per step, '1. "text"', the text
    quoted and escaped like a JSON string (its own line breaks as \\n, quotes as \\").
    """
    return "".join(
        f"{number}. {json.dumps(value, ensure_ascii=False)}\n" for number, value in enumerate(values, 1)
    )


def export_qase_csv(result: dict) -> bytes:
    """Qase CSV (V2): a suite row per module first, then one row per case with numbered steps."""
    cases = result.get("test_cases", [])
    suite_ids: dict[str, int] = {}
    for case in cases:
        module = _text(case, "module")
        if module and module not in suite_ids:
            suite_ids[module] = len(suite_ids) + 1

    rows = []
    for module, suite_id in suite_ids.items():
        record = dict.fromkeys(QASE_HEADERS, "")
        record.update(suite_id=str(suite_id), suite=module, suite_without_cases="1")
        rows.append([record[header] for header in QASE_HEADERS])
    for case in cases:
        steps = _steps(case)
        module = _text(case, "module")
        record = dict.fromkeys(QASE_HEADERS, "")
        record.update(
            title=_text(case, "title"),
            description=f"Test ID: {_text(case, 'test_id')}",
            preconditions=_text(case, "precondition"),
            tags=",".join(
                value
                for value in (_text(case, "type"), _text(case, "platform"), *parse_covers(case.get("covers")))
                if value
            ),
            priority=_text(case, "priority").lower() or "undefined",
            type=_QASE_TYPES.get(_text(case, "type"), "functional"),
            behavior=_QASE_BEHAVIOR.get(_text(case, "type"), "undefined"),
            automation="is-not-automated",
            status="draft",
            is_flaky="no",
            layer="api" if _text(case, "platform") == "API" else "e2e",
            steps_type="classic",
            steps_actions=_numbered([step["action"] for step in steps]),
            steps_result=_numbered([step["expected"] for step in steps]),
            steps_data=_numbered([step["data"] for step in steps]),
            suite_id=str(suite_ids[module]) if module else "",
            suite=module,
            is_muted="no",
        )
        rows.append([record[header] for header in QASE_HEADERS])
    return _csv(QASE_HEADERS, rows)


# Tool -> (button label, exporter, file name suffix).
EXPORT_FORMATS = {
    "testrail": ("TestRail (CSV)", export_testrail_csv, "testrail"),
    "xray": ("Xray for Jira (CSV)", export_xray_csv, "xray"),
    "zephyr_scale": ("Zephyr Scale (CSV)", export_zephyr_scale_csv, "zephyr_scale"),
    "qase": ("Qase (CSV)", export_qase_csv, "qase"),
}


def export_for_tool(tool: str, result: dict, file_stem: str) -> tuple[bytes, str, str]:
    """(file content, file name, MIME type) of `result` in `tool`'s import format."""
    _, exporter, suffix = EXPORT_FORMATS[tool]
    return exporter(result), f"{file_stem}_{suffix}.csv", "text/csv"
