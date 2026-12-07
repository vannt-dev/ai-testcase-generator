"""The Generator's "requirement changed" flow, with AIClient mocked (no real API calls)."""
import copy
import io
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pandas as pd
import streamlit as st
from streamlit.testing.v1 import AppTest

from core.ai_client import AIClient
from core.excel_exporter import export_to_excel
from tests.test_app import FAKE_RESULT

APP_PATH = Path(__file__).parent.parent / "app.py"

REVISED = """OTP login, version 2
AC-1: Log in with a phone number and an OTP
AC-2: A wrong OTP shows an error and clears the field
AC-4: Lock the account after 3 wrong OTPs
"""


def _result() -> dict:
    result = copy.deepcopy(FAKE_RESULT)
    base = result["test_cases"][0]
    result["test_cases"] = [
        dict(base, test_id="TC_001", covers=["AC-1"]),
        dict(base, test_id="TC_002", title="Wrong OTP", covers=["AC-2"]),
        dict(base, test_id="TC_003", title="Expired OTP", covers=["AC-3"]),
    ]
    result["acceptance_criteria"] = [
        {"id": "AC-1", "text": "Log in with a phone number and an OTP"},
        {"id": "AC-2", "text": "A wrong OTP shows an error"},
        {"id": "AC-3", "text": "The OTP expires after 5 minutes"},
    ]
    result["summary"]["total"] = 3
    return result


def _generated(monkeypatch, result: dict | None = None) -> AppTest:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    with patch.object(AIClient, "generate_test_cases", return_value=result or _result()):
        at = AppTest.from_file(str(APP_PATH))
        at.run(timeout=30)
        at.text_area[0].set_value("OTP login, version 1").run(timeout=30)
        at.button[0].click().run(timeout=30)
    return at


def _compare(at: AppTest, text: str = REVISED) -> AppTest:
    at.text_area(key="change_text").set_value(text).run(timeout=30)
    with patch.object(AIClient, "compare_requirements") as ai:
        at.button(key="change_compare_btn").click().run(timeout=30)
    assert ai.call_count == 0  # the ids in the text are enough: no AI call
    return at


def test_compare_lists_changed_criteria_affected_cases_and_new_criteria(monkeypatch):
    at = _compare(_generated(monkeypatch))

    assert not at.exception
    comparison = at.session_state["requirement_change"]["comparison"]
    assert comparison["affected"] == {"TC_002": ["AC-2"], "TC_003": ["AC-3"]}
    assert comparison["uncovered_new"] == ["AC-4"]
    assert any("1 changed, 1 removed, 1 new, 1 unchanged" in m.value for m in at.markdown)
    warnings = [w.value for w in at.warning]
    assert any("Affected test cases: TC_002 (AC-2), TC_003 (AC-3)" in w for w in warnings)
    assert any("New criteria with no test case: AC-4" in w for w in warnings)
    # A criterion left out of the text counts as removed: the UI says so.
    assert any("AC-3 is not in the revised text" in c.value for c in at.caption)
    # Nothing changes until the user picks an action.
    assert at.session_state["last_result"]["acceptance_criteria"][2]["id"] == "AC-3"


def test_marking_adopts_the_revised_requirement_and_marks_the_cases(monkeypatch):
    at = _compare(_generated(monkeypatch))

    at.button(key="change_mark_btn").click().run(timeout=30)

    assert not at.exception
    result = at.session_state["last_result"]
    assert result["needs_review"] == {"TC_002": "AC-2 changed", "TC_003": "AC-3 removed"}
    assert [item["id"] for item in result["acceptance_criteria"]] == ["AC-1", "AC-2", "AC-4"]
    assert at.session_state["last_requirement_text"] == REVISED.strip()
    assert "requirement_change" not in at.session_state
    history = at.session_state["history"]
    assert len(history) == 2 and history[-1]["note"].startswith("Requirement revised")
    assert history[-1]["kind"] == "Revision"

    sheet = openpyxl.load_workbook(io.BytesIO(export_to_excel(result)))["Test Cases"]
    headers = [cell.value for cell in sheet[1]]
    column = headers.index("Needs review") + 1
    assert [sheet.cell(row=row, column=column).value for row in (2, 3, 4)] == [
        None,
        "AC-2 changed",
        "AC-3 removed",
    ]

    at.button(key="change_clear_marks_btn").click().run(timeout=30)
    assert not at.exception
    assert at.session_state["last_result"]["needs_review"] == {}


def test_revise_with_ai_prefills_the_revision_with_the_affected_cases(monkeypatch):
    at = _compare(_generated(monkeypatch))

    at.button(key="change_revise_btn").click().run(timeout=30)

    assert not at.exception
    assert at.multiselect(key="revise_selection").value == ["TC_002", "TC_003"]
    note = at.text_area(key="revise_note").value
    assert "AC-2 now says: A wrong OTP shows an error and clears the field" in note
    assert "AC-3 was removed" in note
    assert "AC-4: Lock the account after 3 wrong OTPs" in note
    # The revision then sends the revised requirement and criteria.
    reply = {"revised": [], "added": [], "open_questions": [], "usage": {}}
    with patch.object(AIClient, "revise_test_cases", return_value=reply) as revise:
        at.button(key="revise_btn").click().run(timeout=30)
    assert revise.call_args.args[1] == REVISED.strip()
    assert [item["id"] for item in revise.call_args.args[2]] == ["AC-1", "AC-2", "AC-4"]


def test_a_text_without_ids_needs_the_ai_and_shows_the_changed_lines(monkeypatch):
    at = _compare(_generated(monkeypatch), "Users log in with an OTP.\nWrong codes lock the account.")

    assert not at.exception
    assert "requirement_change" not in at.session_state
    assert any("lists no criteria with ids" in w.value for w in at.warning)
    assert any("+ Wrong codes lock the account." in code.value for code in at.code)


def test_the_ai_match_is_checked_before_it_is_shown(monkeypatch):
    at = _generated(monkeypatch)
    at.text_area(key="change_text").set_value("Users log in with an OTP; codes expire.").run(timeout=30)
    reply = {
        "criteria": [
            {"id": "AC-1", "text": "Log in with an OTP", "status": "unchanged"},
            {"id": "AC-3", "text": "Codes expire after 2 minutes", "status": "changed"},
        ],
        "removed": ["AC-2"],
        "open_questions": ["Was the wrong-OTP error dropped on purpose?"],
        "usage": {},
    }
    with patch.object(AIClient, "compare_requirements", return_value=reply) as ai:
        at.button(key="change_ai_btn").click().run(timeout=30)

    assert not at.exception
    assert ai.call_args.args[1] == "OTP login, version 1"
    assert ai.call_args.args[3] == "Users log in with an OTP; codes expire."
    comparison = at.session_state["requirement_change"]["comparison"]
    assert comparison["affected"] == {"TC_002": ["AC-2"], "TC_003": ["AC-3"]}
    assert any("matched by the AI" in m.value for m in at.markdown)
    assert any("Was the wrong-OTP error dropped on purpose?" in m.value for m in at.markdown)


def test_an_ai_match_that_leaves_out_a_criterion_is_rejected(monkeypatch):
    at = _generated(monkeypatch)
    at.text_area(key="change_text").set_value("Something new").run(timeout=30)
    reply = {"criteria": [{"id": "AC-1", "text": "x", "status": "unchanged"}], "removed": [], "usage": {}}
    with patch.object(AIClient, "compare_requirements", return_value=reply):
        at.button(key="change_ai_btn").click().run(timeout=30)

    assert not at.exception
    assert "requirement_change" not in at.session_state
    assert any("left out AC-2, AC-3" in e.value for e in at.error)


def test_a_set_without_criteria_says_why_nothing_can_be_traced(monkeypatch):
    result = _result()
    result["acceptance_criteria"] = []
    at = _generated(monkeypatch, result)

    assert not at.exception
    assert any("no acceptance criteria to compare with" in info.value for info in at.info)


def test_the_comparison_uses_the_table_as_edited(monkeypatch):
    """Covers edited in the table, and a row added there, count for the affected cases."""
    real_editor = st.data_editor

    def edited_table(data, **kwargs):
        table = real_editor(data, **kwargs).copy()
        table.loc[table["test_id"] == "TC_003", "covers"] = "AC-3, AC-2"
        added = table[table["test_id"] == "TC_001"].copy()
        added["test_id"], added["covers"] = "TC_010", "AC-2"
        return pd.concat([table, added], ignore_index=True)

    at = _generated(monkeypatch)
    with patch.object(st, "data_editor", side_effect=edited_table):
        at = _compare(at)
        comparison = at.session_state["requirement_change"]["comparison"]
        assert comparison["affected"] == {
            "TC_002": ["AC-2"],
            "TC_003": ["AC-2", "AC-3"],
            "TC_010": ["AC-2"],
        }
        at.button(key="change_mark_btn").click().run(timeout=30)

    assert not at.exception
    assert at.session_state["last_result"]["needs_review"] == {
        "TC_002": "AC-2 changed",
        "TC_003": "AC-2 changed; AC-3 removed",
        "TC_010": "AC-2 changed",
    }


def test_a_partial_paste_is_not_compared_without_the_ai(monkeypatch):
    at = _compare(_generated(monkeypatch), "AC-2: A wrong OTP shows an error and clears the field")

    assert not at.exception
    assert "requirement_change" not in at.session_state
    assert any("whole revised requirement" in w.value for w in at.warning)


def test_ids_that_match_none_of_the_sets_are_not_compared_without_the_ai(monkeypatch):
    at = _compare(_generated(monkeypatch), "REQ-12: Checkout\nPay by card.")

    assert not at.exception
    assert "requirement_change" not in at.session_state
    assert any("REQ-12" in w.value and "AC-1" in w.value for w in at.warning)


def test_ids_with_another_prefix_are_named_as_not_compared(monkeypatch):
    at = _compare(_generated(monkeypatch), REVISED + "NFR-1: Works offline\n")

    assert not at.exception
    assert at.session_state["requirement_change"]["comparison"]["ignored"] == ["NFR-1"]
    assert any("Not compared" in c.value and "NFR-1" in c.value for c in at.caption)
