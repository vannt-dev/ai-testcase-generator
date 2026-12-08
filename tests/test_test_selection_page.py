"""Integration tests for pages/6_Test_Selection.py using Streamlit AppTest (AI always mocked)."""
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.ai_client import AIClient

PAGE_PATH = Path(__file__).parent.parent / "pages" / "6_Test_Selection.py"


def _case(test_id, title, module, priority, covers):
    return {
        "test_id": test_id, "module": module, "title": title, "precondition": "", "steps": "1. Do it",
        "test_data": "", "expected_result": "It works", "priority": priority, "type": "Positive",
        "platform": "Web", "covers": covers,
    }


SESSION_RESULT = {
    "acceptance_criteria": [{"id": "AC-1", "text": "Log in"}, {"id": "AC-2", "text": "Pay by card"}],
    "test_cases": [
        _case("TC_LOGIN_001", "Log in with a password", "Login", "High", ["AC-1"]),
        _case("TC_PAY_001", "Pay by card", "Checkout", "Medium", ["AC-2"]),
        _case("TC_SEARCH_001", "Search by name", "Search", "Low", []),
    ],
    "summary": {"total": 3, "by_type": {}, "open_questions": []},
}

CSV_SET = (
    b"Test ID,Test Title,Module,Priority,Covers,Estimate\n"
    b"TC_1,Log in,Login,High,AC-1,10\n"
    b"TC_2,Pay by card,Checkout,Low,AC-2,20\n"
    b"TC_3,Refund,Checkout,Medium,,30\n"
    b"TC_4,Search,Search,Low,,5\n"
)


def _junit(*cases) -> bytes:
    body = "".join(
        f'<testcase classname="suite" name="{name}" time="{time}">'
        + ("<failure message='boom'>boom</failure>" if failed else "")
        + "</testcase>"
        for name, failed, time in cases
    )
    return f'<testsuite name="suite">{body}</testsuite>'.encode()


def _new_page(monkeypatch, session_result=None) -> AppTest:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    at = AppTest.from_file(str(PAGE_PATH))
    if session_result is not None:
        at.session_state["last_result"] = session_result
        at.session_state["last_project_name"] = "Shop"
    at.run(timeout=30)
    return at


def _upload_set(at: AppTest, data: bytes = CSV_SET, name: str = "set.csv") -> AppTest:
    at.radio(key="sel_source").set_value("An uploaded file").run(timeout=30)
    at.file_uploader(key="sel_cases_file").upload(name, data, "text/csv").run(timeout=30)
    return at


def _selected_ids(at: AppTest) -> list[str]:
    return [row["test_id"] for row in at.session_state["sel_selection"]["rows"]]


def test_without_a_session_result_the_page_says_where_to_start(monkeypatch):
    at = _new_page(monkeypatch)

    assert not at.exception
    assert any("Generator" in info.value for info in at.info)
    assert "sel_selection" not in at.session_state


def test_session_cases_are_ranked_by_the_changed_requirement(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    at.text_input(key="sel_req_ids").set_value("AC-2").run(timeout=30)

    assert not at.exception
    assert _selected_ids(at) == ["TC_PAY_001", "TC_LOGIN_001", "TC_SEARCH_001"]
    first = at.session_state["sel_selection"]["rows"][0]
    assert first["score"] == 6 and "covers changed AC-2" in first["reason"]
    assert any("Score = impact × likelihood" in md.value for md in at.markdown)
    assert len(at.dataframe) >= 1


def test_uploaded_set_with_a_diff_and_a_time_budget(monkeypatch):
    at = _upload_set(_new_page(monkeypatch))

    at.text_area(key="sel_files").set_value("M\tsrc/checkout/refund.ts").run(timeout=30)
    at.number_input(key="sel_budget").set_value(50.0).run(timeout=30)

    assert not at.exception
    # TC_3 (2 x Medium = 4), TC_1 (1 x High = 3), then TC_2 (2 x Low = 2) would pass 50 minutes.
    assert _selected_ids(at) == ["TC_3", "TC_1"]
    assert at.session_state["sel_selection"]["minutes"] == 40
    assert any("time budget" in s.value for s in at.success)


def test_top_n_cut_and_downloads(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    at.number_input(key="sel_top_n").set_value(1).run(timeout=30)

    assert _selected_ids(at) == ["TC_LOGIN_001"]
    labels = [button.label for button in at.get("download_button")]
    assert any("CSV" in label and "selection" in label.lower() for label in labels)
    assert any("Excel" in label for label in labels)
    assert any("TestRail" in label for label in labels)


def test_junit_reports_raise_the_tests_that_failed_and_list_unmatched_ones(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    reports = [
        ("run1.xml", _junit(("test_search_by_name", True, "60"), ("TC_LOGIN_001", False, "30"),
                            ("someOtherTest", True, "1")), "text/xml"),
        ("run2.xml", _junit(("test_search_by_name", True, "120")), "text/xml"),
    ]
    at.file_uploader(key="sel_reports").set_value(reports).run(timeout=30)

    assert not at.exception
    rows = {row["test_id"]: row for row in at.session_state["sel_selection"]["rows"]}
    assert rows["TC_SEARCH_001"]["failed_runs"] == 2
    assert rows["TC_SEARCH_001"]["minutes"] == 1.5
    # Low (1) + 2 failures = 3, ties High (3) of TC_LOGIN_001 and wins on failed runs.
    assert _selected_ids(at)[0] == "TC_SEARCH_001"
    assert any("someOtherTest" in caption.value for caption in at.caption)


def test_a_broken_report_is_named_and_the_ranking_still_shows(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    at.file_uploader(key="sel_reports").upload("bad.xml", b"<testsuite><testcase", "text/xml").run(timeout=30)

    assert not at.exception
    assert any("bad.xml" in error.value for error in at.error)
    assert len(at.session_state["sel_selection"]["rows"]) == 3


def test_defect_prone_area_moves_a_case_up(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    at.text_area(key="sel_defect_areas").set_value("search").run(timeout=30)

    rows = {row["test_id"]: row for row in at.session_state["sel_selection"]["rows"]}
    assert rows["TC_SEARCH_001"]["defect_points"] == 2


def test_explain_with_ai_shows_the_rationale_and_keeps_the_ranking(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)
    at.text_input(key="sel_req_ids").set_value("AC-2").run(timeout=30)
    before = _selected_ids(at)

    with patch.object(
        AIClient, "explain_test_selection",
        return_value={"rationale": "Run TC_PAY_001 first: it covers the changed AC-2.", "usage": {}},
    ) as ai:
        at.button(key="sel_explain_btn").click().run(timeout=30)

    assert not at.exception
    assert ai.call_count == 1
    system_prompt, change, rows, total, _minutes = ai.call_args.args
    assert "Do not change, re-rank" in system_prompt
    assert change["requirement_ids"] == ["AC-2"]
    assert [row["test_id"] for row in rows] == before and total == 3
    assert _selected_ids(at) == before
    assert any("Run TC_PAY_001 first" in info.value for info in at.info)


def test_explain_with_ai_error_is_shown(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    with patch.object(AIClient, "explain_test_selection", side_effect=ValueError("Rate limit exceeded")):
        at.button(key="sel_explain_btn").click().run(timeout=30)

    assert any("Rate limit exceeded" in error.value for error in at.error)
    assert len(_selected_ids(at)) == 3


def test_an_uploaded_diff_links_the_module_of_its_files(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)
    diff = b"diff --git a/src/checkout/card.ts b/src/checkout/card.ts\n--- a/src/checkout/card.ts\n+++ b/src/checkout/card.ts\n"

    at.file_uploader(key="sel_diff_file").upload("change.diff", diff, "text/x-diff").run(timeout=30)

    assert not at.exception
    rows = {row["test_id"]: row for row in at.session_state["sel_selection"]["rows"]}
    assert "matches changed file src/checkout/card.ts" in rows["TC_PAY_001"]["reason"]
    assert _selected_ids(at)[0] == "TC_PAY_001"


def test_a_budget_smaller_than_the_first_case_selects_nothing_without_errors(monkeypatch):
    at = _upload_set(_new_page(monkeypatch))

    at.number_input(key="sel_budget").set_value(1.0).run(timeout=30)

    assert not at.exception
    assert _selected_ids(at) == []
    assert any("Selected 0 of 4" in w.value for w in at.warning)
    assert at.button(key="sel_explain_btn").disabled is True


def test_columns_are_guessed_again_when_their_widgets_were_dropped(monkeypatch):
    at = _upload_set(_new_page(monkeypatch))
    assert at.session_state["sel_map_test_id"] == "Test ID"

    # Leaving the upload (another source) drops the column pickers' state.
    at.radio(key="sel_source").set_value("This session's Generator result").run(timeout=30)
    at.radio(key="sel_source").set_value("An uploaded file").run(timeout=30)
    at.file_uploader(key="sel_cases_file").set_value(("set.csv", CSV_SET, "text/csv")).run(timeout=30)

    assert not at.exception
    assert at.session_state["sel_map_test_id"] == "Test ID"
    assert len(_selected_ids(at)) == 4


def test_pasted_paths_and_an_uploaded_diff_both_count(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)
    diff = b"diff --git a/src/checkout/card.ts b/src/checkout/card.ts\n+++ b/src/checkout/card.ts\n"

    at.text_area(key="sel_files").set_value("src/search/index.ts").run(timeout=30)
    at.file_uploader(key="sel_diff_file").upload("change.diff", diff, "text/x-diff").run(timeout=30)

    rows = {row["test_id"]: row for row in at.session_state["sel_selection"]["rows"]}
    assert "src/search/index.ts" in rows["TC_SEARCH_001"]["reason"]
    assert "src/checkout/card.ts" in rows["TC_PAY_001"]["reason"]


def test_gherkin_download_is_offered(monkeypatch):
    at = _new_page(monkeypatch, SESSION_RESULT)

    assert any("Gherkin" in button.label for button in at.get("download_button"))


def test_reports_are_not_read_again_when_another_widget_changes(monkeypatch):
    from core import risk_selection

    at = _new_page(monkeypatch, SESSION_RESULT)
    report = _junit(("test_search_by_name", True, "7"), ("cache_check_unique_name", False, "1"))
    with patch.object(risk_selection, "report_history", wraps=risk_selection.report_history) as history:
        at.file_uploader(key="sel_reports").upload("cache.xml", report, "text/xml").run(timeout=30)
        at.text_area(key="sel_defect_areas").set_value("search").run(timeout=30)
        at.number_input(key="sel_top_n").set_value(2).run(timeout=30)

    assert not at.exception
    assert history.call_count == 1
    rows = {row["test_id"]: row for row in at.session_state["sel_selection"]["rows"]}
    assert rows["TC_SEARCH_001"]["failed_runs"] == 1
