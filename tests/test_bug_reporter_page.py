"""Integration tests for pages/2_Bug_Reporter.py using Streamlit AppTest."""
import io
from pathlib import Path
from unittest.mock import patch

import openpyxl
import streamlit as st
from streamlit.testing.v1 import AppTest

from core.ai_client import AIClient

PAGE_PATH = Path(__file__).parent.parent / "pages" / "2_Bug_Reporter.py"


def _fake_result(**overrides):
    report = {
        "title": "Checkout freezes when paying with an expired card",
        "module": "Checkout",
        "severity": "Major",
        "priority": "High",
        "reproducibility": "Always",
        "build_version": "3.2.0",
        "environment": "",
        "preconditions": "Logged in with one item in the cart",
        "steps_to_reproduce": ["Open the cart", "Tap Pay"],
        "expected_result": "An 'expired card' error is shown",
        "actual_result": "The app freezes",
        "test_data": "",
        "related_test_id": "",
        "open_questions": ["Which app version?"],
    }
    report.update(overrides)
    return {"report": report, "usage": {"model": "claude-sonnet-5", "estimated_cost_usd": 0.0012,
                                        "input_tokens": 100, "output_tokens": 50}}


def _write(at, notes="pay with expired card -> freeze", related="", result=None):
    at.text_area(key="bug_notes").set_value(notes).run(timeout=30)
    if related:
        at.text_area(key="bug_related_case").set_value(related).run(timeout=30)
    captured = {}

    def _fake(system_prompt, notes_arg, related_arg=None):
        captured.update(system_prompt=system_prompt, notes=notes_arg, related=related_arg)
        return result or _fake_result()

    with patch.object(AIClient, "write_bug_report", side_effect=_fake):
        at.button(key="write_bug_btn").click().run(timeout=30)
    return captured


def _new_page(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    at = AppTest.from_file(str(PAGE_PATH))
    at.run(timeout=30)
    return at


def test_button_disabled_until_notes_are_entered(monkeypatch):
    at = _new_page(monkeypatch)

    assert not at.exception
    assert at.button(key="write_bug_btn").disabled is True
    assert any("notes" in info.value for info in at.info)


def test_writing_a_report_fills_the_fields_and_preview(monkeypatch):
    at = _new_page(monkeypatch)

    captured = _write(at)

    assert not at.exception
    assert "Never invent steps" in captured["system_prompt"]
    assert captured["notes"] == "pay with expired card -> freeze"
    assert at.text_input(key="bug_title").value == "Checkout freezes when paying with an expired card"
    assert at.selectbox(key="bug_severity").value == "Major"
    assert at.text_area(key="bug_steps").value == "Open the cart\nTap Pay"
    assert any("Which app version?" in w.value for w in at.warning)
    assert any("## Steps to Reproduce" in code.value for code in at.code)


def test_ai_error_is_shown(monkeypatch):
    at = _new_page(monkeypatch)
    at.text_area(key="bug_notes").set_value("notes").run(timeout=30)

    with patch.object(AIClient, "write_bug_report", side_effect=ValueError("Invalid API key.")):
        at.button(key="write_bug_btn").click().run(timeout=30)

    assert any("Invalid API key." in e.value for e in at.error)
    assert [status.proto.expanded for status in at.status if status.state == "error"] == [True]
    assert "bug_draft" not in at.session_state


def test_clearing_a_required_field_disables_downloads(monkeypatch):
    at = _new_page(monkeypatch)
    _write(at)

    calls = []
    real_download_button = st.download_button

    def _spy(*args, **kwargs):
        calls.append((kwargs.get("key"), kwargs.get("disabled")))
        return real_download_button(*args, **kwargs)

    with patch.object(st, "download_button", _spy):
        at.text_input(key="bug_title").set_value("").run(timeout=30)

    assert any("Title" in e.value for e in at.error)
    assert ("download_bug_md", True) in calls
    assert ("download_bug_xlsx", True) in calls


def test_second_report_replaces_edited_fields(monkeypatch):
    at = _new_page(monkeypatch)
    _write(at)
    at.text_input(key="bug_title").set_value("My edited title").run(timeout=30)
    at.selectbox(key="bug_severity").set_value("Trivial").run(timeout=30)
    at.text_area(key="bug_steps").set_value("Edited step").run(timeout=30)
    at.text_area(key="bug_open_questions").set_value("").run(timeout=30)

    second = _fake_result(
        title="Login button does nothing",
        module="Login",
        severity="Minor",
        priority="Low",
        environment="Chrome 140",
        preconditions="On the login page",
        steps_to_reproduce=["Tap Login"],
        expected_result="The home page opens",
        actual_result="Nothing happens",
        test_data="user@example.com",
        related_test_id="TC_LOGIN_001",
        open_questions=["Does it happen on Safari?"],
    )
    _write(at, notes="login button does nothing", result=second)

    report = second["report"]
    for field in ("title", "module", "environment", "test_data", "related_test_id"):
        assert at.text_input(key=f"bug_{field}").value == report[field]
    for field in ("preconditions", "expected_result", "actual_result"):
        assert at.text_area(key=f"bug_{field}").value == report[field]
    assert at.selectbox(key="bug_severity").value == "Minor"
    assert at.selectbox(key="bug_priority").value == "Low"
    assert at.text_area(key="bug_steps").value == "Tap Login"
    assert at.text_area(key="bug_open_questions").value == "Does it happen on Safari?"


def test_related_case_json_is_parsed_and_text_is_kept(monkeypatch):
    at = _new_page(monkeypatch)
    captured = _write(at, related='{"test_id": "TC_PAY_003", "title": "Pay with expired card"}')
    assert captured["related"] == {"test_id": "TC_PAY_003", "title": "Pay with expired card"}

    at = _new_page(monkeypatch)
    captured = _write(at, related="TC_PAY_003 | Pay with expired card")
    assert captured["related"] == "TC_PAY_003 | Pay with expired card"


def test_report_and_edits_survive_switching_pages(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    at = AppTest.from_file(str(PAGE_PATH.parent.parent / "app.py"))
    at.run(timeout=30)
    at.switch_page("pages/2_Bug_Reporter.py").run(timeout=30)
    _write(at)
    at.selectbox(key="bug_severity").set_value("Trivial").run(timeout=30)

    at.switch_page("pages/1_Reviewer.py").run(timeout=30)
    at.switch_page("pages/2_Bug_Reporter.py").run(timeout=30)

    assert not at.exception
    assert at.text_input(key="bug_title").value == "Checkout freezes when paying with an expired card"
    assert at.selectbox(key="bug_severity").value == "Trivial"
    assert at.text_area(key="bug_steps").value == "Open the cart\nTap Pay"
    assert not at.error


def test_answered_open_questions_can_be_cleared(monkeypatch):
    at = _new_page(monkeypatch)
    _write(at)

    at.text_area(key="bug_open_questions").set_value("").run(timeout=30)

    assert not any("Which app version?" in w.value for w in at.warning)
    assert not any("## Open Questions" in code.value for code in at.code)


def test_notes_form_shows_and_exports_reproducibility_and_build(monkeypatch):
    at = _new_page(monkeypatch)
    _write(at)

    assert at.text_input(key="bug_build_version").value == "3.2.0"
    assert at.selectbox(key="bug_reproducibility").value == "Always"
    at.selectbox(key="bug_reproducibility").set_value("Intermittent").run(timeout=30)
    assert any("**Reproducibility:** Intermittent" in code.value for code in at.code)
    assert any("**Build:** 3.2.0" in code.value for code in at.code)


RUN_MAPPING = {
    "mapping": {
        "status": "Status", "actual_result": "Actual", "comment": "Note",
        "test_id": "ID", "title": "Title", "steps": "Steps",
        "module": "", "precondition": "", "test_data": "", "expected_result": "",
        "priority": "", "type": "", "platform": "",
    }
}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _run_xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["ID", "Title", "Steps", "Status", "Actual", "Note"])
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


RUN_ROWS = [
    ["TC_1", "Pay", "1. Pay", "Failed", "Freezes", "on Android"],
    ["TC_2", "Login", "1. Login", "Passed", "OK", ""],
    ["TC_3", "Cart", "1. Open cart", "Không đạt", "Empty", ""],
    ["TC_4", "Search", "1. Search", "Blocked", "", ""],
]


def _upload_run(at, rows=RUN_ROWS, name="run.xlsx", mapping=RUN_MAPPING):
    with patch.object(AIClient, "suggest_column_mapping", return_value=mapping):
        at.file_uploader(key="run_file").upload(name, _run_xlsx(rows), XLSX).run(timeout=30)


def test_run_upload_preselects_failed_values_and_counts_rows(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)

    assert not at.exception
    assert at.multiselect(key="run_failed_values_Status").value == ["Failed", "Không đạt"]
    assert any("**2** failed row(s)" in m.value for m in at.markdown)
    assert at.button(key="write_batch_btn").disabled is False


def test_run_button_disabled_until_status_is_mapped(monkeypatch):
    at = _new_page(monkeypatch)
    mapping = {"mapping": dict(RUN_MAPPING["mapping"], status="")}
    _upload_run(at, mapping=mapping)

    assert any("status" in w.value for w in at.warning)
    assert at.button(key="write_batch_btn").disabled is True


def test_run_changing_status_column_resets_failed_values(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)

    at.selectbox(key="run_mapping_status").select("Note").run(timeout=30)

    assert not at.exception
    assert at.multiselect(key="run_failed_values_Note").value == []


def test_run_writes_reports_and_lists_errors(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)
    responses = [_fake_result(title="Pay freezes"), ValueError("boom")]

    calls = []
    real_download_button = st.download_button

    def _spy(*args, **kwargs):
        calls.append(kwargs.get("key"))
        return real_download_button(*args, **kwargs)

    with patch.object(AIClient, "write_bug_report", side_effect=responses), \
         patch.object(st, "download_button", _spy):
        at.button(key="write_batch_btn").click().run(timeout=30)

    assert not at.exception
    result = at.session_state["batch_result"]
    # Sheet rows: the header is row 1, so TC_1 is row 2 and TC_3 is row 4.
    assert [r["source"] for r in result["reports"]] == ["run.xlsx, row 2"]
    assert result["errors"] == [{"row": 4, "test_id": "TC_3", "error": "boom"}]
    assert any("Row 4 (TC_3): boom" in e.value for e in at.error)
    assert "download_batch_xlsx" in calls and "download_batch_md" in calls


def test_run_all_rows_failing_shows_error_without_downloads(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)

    calls = []
    real_download_button = st.download_button

    def _spy(*args, **kwargs):
        calls.append(kwargs.get("key"))
        return real_download_button(*args, **kwargs)

    with patch.object(AIClient, "write_bug_report", side_effect=ValueError("down")), \
         patch.object(st, "download_button", _spy):
        at.button(key="write_batch_btn").click().run(timeout=30)

    assert any("No bug reports were written" in e.value for e in at.error)
    assert "download_batch_xlsx" not in calls


def test_run_over_the_limit_disables_the_button(monkeypatch):
    at = _new_page(monkeypatch)
    rows = [[f"TC_{i}", "T", "S", "Failed", "A", ""] for i in range(51)]
    _upload_run(at, rows=rows)

    assert at.button(key="write_batch_btn").disabled is True
    assert any("limit is 50" in e.value for e in at.error)


def test_run_new_upload_clears_previous_results(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)
    with patch.object(AIClient, "write_bug_report", return_value=_fake_result()):
        at.button(key="write_batch_btn").click().run(timeout=30)
    assert "batch_result" in at.session_state

    _upload_run(at, name="run2.xlsx")

    assert "batch_result" not in at.session_state


def test_run_same_file_name_with_new_content_resets_results_mapping_and_values(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)
    with patch.object(AIClient, "write_bug_report", return_value=_fake_result()):
        at.button(key="write_batch_btn").click().run(timeout=30)
    assert "batch_result" in at.session_state

    second_rows = [["TC_9", "Pay", "1. Pay", "NG", "Crash", ""], ["TC_10", "Login", "1. Login", "OK", "OK", ""]]
    second_mapping = {"mapping": dict(RUN_MAPPING["mapping"], comment="")}
    _upload_run(at, rows=second_rows, name="run.xlsx", mapping=second_mapping)

    assert not at.exception
    assert "batch_result" not in at.session_state
    assert at.selectbox(key="run_mapping_comment").value == ""
    assert at.multiselect(key="run_failed_values_Status").value == ["NG"]
    assert any("**1** failed row(s)" in m.value for m in at.markdown)


def test_run_results_survive_switching_pages(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    at = AppTest.from_file(str(PAGE_PATH.parent.parent / "app.py"))
    at.run(timeout=30)
    at.switch_page("pages/2_Bug_Reporter.py").run(timeout=30)
    _upload_run(at)
    with patch.object(AIClient, "write_bug_report", return_value=_fake_result()):
        at.button(key="write_batch_btn").click().run(timeout=30)

    at.switch_page("pages/1_Reviewer.py").run(timeout=30)
    calls = []
    real_download_button = st.download_button

    def _spy(*args, **kwargs):
        calls.append(kwargs.get("key"))
        return real_download_button(*args, **kwargs)

    with patch.object(st, "download_button", _spy):
        at.switch_page("pages/2_Bug_Reporter.py").run(timeout=30)

    assert not at.exception
    assert "download_batch_xlsx" in calls
    assert any("run.xlsx" in c.value for c in at.caption)


def _write_batch(at, responses):
    with patch.object(AIClient, "write_bug_report", side_effect=responses):
        at.button(key="write_batch_btn").click().run(timeout=30)


def test_run_shows_the_open_questions_of_each_report(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)
    first = _fake_result(title="Pay freezes")
    first["report"]["open_questions"] = ["Which build was tested?", "Does it happen on iOS?"]
    second = _fake_result(title="Cart is empty")
    second["report"]["open_questions"] = []
    _write_batch(at, [first, second])

    assert not at.exception
    shown = "\n".join(md.value for md in at.markdown)
    assert "Open questions (2)" in "\n".join(e.label for e in at.expander)
    assert "**#1 Pay freezes**" in shown
    assert "- Which build was tested?" in shown and "- Does it happen on iOS?" in shown
    assert "Cart is empty**" not in shown


def test_run_marks_results_that_belong_to_another_selection(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_run(at)
    _write_batch(at, [_fake_result(title="Pay freezes"), _fake_result(title="Cart is empty")])

    assert not any("different selection" in w.value for w in at.warning)

    at.multiselect(key="run_failed_values_Status").set_value(["Failed"]).run(timeout=30)

    assert not at.exception
    assert len(at.session_state["batch_result"]["reports"]) == 2
    assert any("different selection" in w.value for w in at.warning)

    at.multiselect(key="run_failed_values_Status").set_value(["Failed", "Không đạt"]).run(timeout=30)
    assert not any("different selection" in w.value for w in at.warning)


# --- From automated tests (JUnit XML / Playwright JSON) ---

RESULTS_DIR = Path(__file__).parent / "fixtures" / "test_results"
PLAYWRIGHT_TITLES = [
    'login › shows a welcome message: expected "Welcome", got "Hello"',
    "login › slow checkout: Test timeout of 200ms exceeded.",
]


def _upload_report(at, name="playwright.json", data=None):
    data = (RESULTS_DIR / name).read_bytes() if data is None else data
    mime = "application/json" if name.endswith(".json") else "text/xml"
    # Reading a report is offline: any AI call fails the test.
    with patch.object(AIClient, "suggest_column_mapping", side_effect=AssertionError("AI called")), \
         patch.object(AIClient, "write_bug_report", side_effect=AssertionError("AI called")):
        at.file_uploader(key="auto_file").upload(name, data, mime).run(timeout=30)


def _junit_with_failures(count):
    cases = "".join(
        f"<testcase classname='shop.Suite' name='case_{i}'><failure message='boom {i}'/></testcase>"
        for i in range(count)
    )
    return f"<testsuite name='shop.Suite'>{cases}</testsuite>".encode()


def test_auto_lists_the_failed_tests_without_ai(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at)

    assert not at.exception
    assert any("**2** failed" in m.value and "1 flaky" in m.value for m in at.markdown)
    table = at.dataframe[0].value
    assert list(table["Test"]) == ["login › shows a welcome message", "login › slow checkout"]
    assert at.checkbox(key="auto_all").value is True
    assert at.button(key="auto_draft_btn").label == "📝 Create 2 draft(s)"
    assert at.button(key="auto_draft_btn").disabled is False


def test_auto_creates_drafts_offline(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at)

    calls = []
    real_download_button = st.download_button

    def _spy(*args, **kwargs):
        calls.append(kwargs.get("key"))
        return real_download_button(*args, **kwargs)

    with patch.object(AIClient, "write_bug_report", side_effect=AssertionError("AI called")), \
         patch.object(st, "download_button", _spy):
        at.button(key="auto_draft_btn").click().run(timeout=30)

    assert not at.exception
    reports = at.session_state["auto_result"]["reports"]
    assert [r["title"] for r in reports] == PLAYWRIGHT_TITLES
    assert reports[0]["source"].startswith("playwright.json, login.spec.js")
    assert "download_auto_xlsx" in calls and "download_auto_md" in calls
    # The test-run tab keeps its own results.
    assert "batch_result" not in at.session_state


def test_auto_malformed_report_shows_a_clear_error(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at, name="broken.xml", data=b"<testsuites><testsuite name='a'>")

    assert not at.exception
    assert any("not valid XML" in e.value for e in at.error)
    assert not any(b.key == "auto_draft_btn" for b in at.button)


def test_auto_report_without_failures(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at, name="green.xml", data=b"<testsuite name='s'><testcase classname='s' name='ok'/></testsuite>")

    assert not at.exception
    assert any("No failed tests" in s.value for s in at.success)


def test_auto_draft_opens_in_the_notes_tab(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at)
    at.button(key="auto_draft_btn").click().run(timeout=30)

    at.selectbox(key="auto_open_choice").set_value(1).run(timeout=30)
    at.button(key="auto_open_btn").click().run(timeout=30)

    assert not at.exception
    assert at.text_input(key="bug_title").value == PLAYWRIGHT_TITLES[1]
    assert at.text_area(key="bug_steps").value.startswith("Run the automated test login › slow checkout")
    assert any("From notes" in s.value for s in at.success)


def test_auto_writes_with_ai_from_the_failure_details(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at)
    captured = []

    def _fake(system_prompt, notes, related=None):
        captured.append((notes, related))
        return _fake_result(title=f"AI report {len(captured)}")

    with patch.object(AIClient, "write_bug_report", side_effect=_fake):
        at.button(key="auto_ai_btn").click().run(timeout=30)

    assert not at.exception
    assert len(captured) == 2
    notes, related = captured[0]
    assert "An automated test failed: login › shows a welcome message" in notes
    assert 'Expected: "Welcome"' in notes
    assert related["test_id"] == "login.spec.js › login › shows a welcome message [chromium]"
    reports = at.session_state["auto_result"]["reports"]
    assert [r["title"] for r in reports] == ["AI report 1", "AI report 2"]
    assert reports[0]["source"] == "playwright.json, login.spec.js › login › shows a welcome message [chromium]"


def test_auto_ai_errors_name_the_test(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at)

    with patch.object(AIClient, "write_bug_report", side_effect=[_fake_result(), ValueError("boom")]):
        at.button(key="auto_ai_btn").click().run(timeout=30)

    assert any("Test #2 (login.spec.js › login › slow checkout [chromium]): boom" in e.value for e in at.error)


def test_auto_picks_all_failures_or_some_of_them(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at, name="many.xml", data=_junit_with_failures(60))

    assert at.checkbox(key="auto_all").value is True
    assert not any(m.key == "auto_selected" for m in at.multiselect)
    assert at.button(key="auto_draft_btn").disabled is False
    # Writing with AI keeps the batch limit; drafts have none.
    assert at.button(key="auto_ai_btn").disabled is True
    assert any("limit is 50" in c.value for c in at.caption)

    at.button(key="auto_draft_btn").click().run(timeout=30)
    assert len(at.session_state["auto_result"]["reports"]) == 60

    at.checkbox(key="auto_all").uncheck().run(timeout=30)
    assert at.multiselect(key="auto_selected").value == []
    assert at.button(key="auto_draft_btn").disabled is True
    assert any("different selection" in w.value for w in at.warning)

    at.multiselect(key="auto_selected").select("#3 shop.Suite › case_2").run(timeout=30)
    assert at.button(key="auto_draft_btn").label == "📝 Create 1 draft(s)"
    assert at.button(key="auto_ai_btn").disabled is False
    at.button(key="auto_draft_btn").click().run(timeout=30)
    assert [r["related_test_id"] for r in at.session_state["auto_result"]["reports"]] == ["shop.Suite.case_2"]


def test_auto_new_report_clears_previous_drafts(monkeypatch):
    at = _new_page(monkeypatch)
    _upload_report(at)
    at.button(key="auto_draft_btn").click().run(timeout=30)
    assert "auto_result" in at.session_state

    _upload_report(at, name="surefire.xml")

    assert not at.exception
    assert "auto_result" not in at.session_state
    assert at.button(key="auto_draft_btn").label == "📝 Create 2 draft(s)"


def test_auto_drafts_survive_switching_pages(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    at = AppTest.from_file(str(PAGE_PATH.parent.parent / "app.py"))
    at.run(timeout=30)
    at.switch_page("pages/2_Bug_Reporter.py").run(timeout=30)
    _upload_report(at)
    at.button(key="auto_draft_btn").click().run(timeout=30)

    at.switch_page("pages/1_Reviewer.py").run(timeout=30)
    at.switch_page("pages/2_Bug_Reporter.py").run(timeout=30)

    assert not at.exception
    assert [r["title"] for r in at.session_state["auto_result"]["reports"]] == PLAYWRIGHT_TITLES
    assert any("playwright.json" in c.value for c in at.caption)


def test_auto_run_errors_are_shown(monkeypatch):
    at = _new_page(monkeypatch)
    crash = b'{"config": {}, "suites": [], "errors": [{"message": "Error: Cannot find module \'./helpers\'"}]}'
    _upload_report(at, name="crash.json", data=crash)

    assert not at.exception
    assert any("Cannot find module" in w.value for w in at.warning)
    assert not any("No failed tests" in s.value for s in at.success)
