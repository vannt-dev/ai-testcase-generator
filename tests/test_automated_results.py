"""Tests for core/automated_results.py: failed tests from JUnit XML and Playwright JSON reports."""
import json
import time
from pathlib import Path

import pytest

from core.automated_results import (
    MAX_REPORT_BYTES,
    ReportParseError,
    draft_report,
    failure_label,
    notes_for_failure,
    parse_test_results,
)
from core.bug_exporters import missing_required_fields

FIXTURES = Path(__file__).parent / "fixtures" / "test_results"
BUG_REPORT_KEYS = {
    "title", "module", "severity", "priority", "reproducibility", "build_version", "environment",
    "preconditions", "steps_to_reproduce", "expected_result", "actual_result", "test_data",
    "related_test_id", "open_questions",
}


def _parse(name: str) -> dict:
    return parse_test_results(name, (FIXTURES / name).read_bytes())


def _by_name(result: dict, name: str) -> dict:
    return next(failure for failure in result["failures"] if failure["name"] == name)


# --- Maven surefire (JUnit 5) ---

def test_surefire_lists_failures_and_errors_only():
    result = _parse("surefire.xml")

    assert result["format"] == "JUnit XML"
    # Passed, skipped and flaky (passed on rerun) tests are left out.
    assert [f["name"] for f in result["failures"]] == ["appliesDiscountCode", "placesOrderWithoutAddress"]
    assert result["counts"] == {"total": 6, "failed": 2, "skipped": 1, "passed": 3}


def test_surefire_lists_every_test_with_status_and_duration():
    tests = _parse("surefire.xml")["tests"]

    assert [(t["name"], t["status"]) for t in tests] == [
        ("addsItemToCart", "passed"),
        ("appliesDiscountCode", "failed"),
        ("placesOrderWithoutAddress", "failed"),
        ("paysWithSavedCard", "flaky"),
        ("paysWithGiftCard", "skipped"),
        ("showsOrderSummary", "passed"),
    ]
    first = tests[0]
    assert first["test_id"] == "com.example.shop.CheckoutTest.addsItemToCart"
    assert first["suite"] == "com.example.shop.CheckoutTest"
    assert first["duration"] == pytest.approx(0.004)


def test_surefire_failure_fields():
    failure = _by_name(_parse("surefire.xml"), "appliesDiscountCode")

    assert failure["suite"] == "com.example.shop.CheckoutTest"
    assert failure["message"] == "expected: <90.00> but was: <100.00>"
    assert failure["expected"] == "90.00"
    assert failure["actual"] == "100.00"
    assert failure["duration"] == pytest.approx(0.012)
    assert failure["attachments"] == ["target/screenshots/appliesDiscountCode.png"]
    assert failure["runs"] == 2
    head = failure["stack_head"].splitlines()
    assert head[0] == "org.opentest4j.AssertionFailedError: expected: <90.00> but was: <100.00>"
    assert len(head) == 10
    # Plain output is not copied, only the attachment lines are read from it.
    assert "SAVE10" not in json.dumps(failure)


def test_surefire_error_has_its_message_and_no_expected_value():
    failure = _by_name(_parse("surefire.xml"), "placesOrderWithoutAddress")

    assert failure["kind"] == "error"
    assert failure["message"].startswith('Cannot invoke "com.example.shop.Address.getCity()"')
    assert failure["expected"] == "" and failure["actual"] == ""
    assert failure["runs"] == 1


def test_surefire_environment_keeps_only_known_properties():
    failure = _by_name(_parse("surefire.xml"), "appliesDiscountCode")

    assert failure["environment"] == "os.name: Linux; os.arch: amd64; java.version: 17.0.9"
    assert failure["build_version"] == "2.4.1"
    text = json.dumps(failure)
    for secret in ("s3cret", "/home/runner", "user.name", "java.class.path"):
        assert secret not in text


# --- pytest --junitxml ---

def test_pytest_report():
    result = _parse("pytest.xml")

    assert result["counts"] == {"total": 4, "failed": 2, "skipped": 1, "passed": 1}
    failure = _by_name(result, "test_total_adds_prices")
    assert failure["suite"] == "shop"
    assert failure["test_id"] == "tests.test_cart.test_total_adds_prices"
    assert failure["message"] == "assert 30 == 25"
    assert failure["properties"] == {"requirement": "REQ-12"}
    assert "E       assert 30 == 25" in failure["stack_head"]
    # pytest does not say which side of == is the expected one: no guess.
    assert failure["expected"] == "" and failure["actual"] == ""
    assert failure["environment"] == ""
    assert _by_name(result, "test_checkout_raises")["message"] == "KeyError: 'payment_method'"


# --- Jest (jest-junit) ---

def test_jest_report_reads_the_message_from_the_body():
    result = _parse("jest-junit.xml")

    assert result["counts"] == {"total": 5, "failed": 2, "skipped": 1, "passed": 2}
    failure = _by_name(result, "cart totals adds the item prices")
    assert failure["suite"] == "cart totals"
    assert failure["message"] == "Error: expect(received).toBe(expected) // Object.is equality"
    assert (failure["expected"], failure["actual"]) == ("25", "30")
    assert failure["test_id"] == "cart totals adds the item prices"
    # The message is the part before the stack frames; the frames are in the stack head.
    assert failure["details"].endswith("Received: 30")
    assert "at Object.toBe" in failure["stack_head"]
    timeout = _by_name(result, "checkout submits the order")
    assert timeout["message"].startswith('thrown: "Exceeded timeout of 5000 ms')
    assert timeout["duration"] == pytest.approx(5.003)


# --- Playwright ---

def test_playwright_json_lists_every_test_with_status_and_duration():
    tests = _parse("playwright.json")["tests"]

    assert [(t["name"], t["status"]) for t in tests] == [
        ("login › shows a welcome message", "failed"),
        ("login › passes", "passed"),
        ("login › skipped one", "skipped"),
        ("login › flaky", "flaky"),
        ("login › slow checkout", "failed"),
    ]
    assert tests[1]["test_id"] == "login.spec.js › login › passes [chromium]"
    assert tests[1]["suite"] == "login.spec.js"
    # The last attempt's time, in seconds.
    assert tests[3]["duration"] == pytest.approx(0.004)


def test_playwright_json_report():
    result = _parse("playwright.json")

    assert result["format"] == "Playwright JSON"
    assert [f["name"] for f in result["failures"]] == ["login › shows a welcome message", "login › slow checkout"]
    assert result["counts"] == {"total": 5, "failed": 2, "skipped": 1, "passed": 2, "flaky": 1}

    failure = result["failures"][0]
    assert failure["suite"] == "login.spec.js"
    assert failure["project"] == "chromium"
    assert failure["location"] == "login.spec.js:5"
    assert failure["message"] == "Error: expect(received).toBe(expected) // Object.is equality"
    assert "\x1b" not in json.dumps(failure)
    assert (failure["expected"], failure["actual"]) == ('"Welcome"', '"Hello"')
    assert failure["steps"] == ["Open the login page", "Sign in as demo user"]
    assert failure["annotations"] == ["issue: JIRA-42"]
    assert failure["runs"] == 2
    assert any(path.endswith(".png") for path in failure["attachments"])
    assert "Playwright 1.65.0" in failure["environment"]
    assert "project: chromium" in failure["environment"]
    assert "environment: staging" in failure["environment"]
    assert failure["build_version"] == "4.2.0"
    assert "login.spec.js:10:21" in failure["stack_head"]

    timeout = result["failures"][1]
    assert timeout["message"] == "Test timeout of 200ms exceeded."
    assert timeout["kind"] == "timedOut"


def test_playwright_junit_report_reads_attachments_and_assertion():
    result = _parse("playwright-junit.xml")

    assert [f["name"] for f in result["failures"]] == ["login › shows a welcome message", "login › slow checkout"]
    failure = result["failures"][0]
    assert (failure["expected"], failure["actual"]) == ('"Welcome"', '"Hello"')
    assert failure["attachments"][0].endswith(".png")
    assert len(failure["attachments"]) == 4
    assert failure["properties"] == {"issue": "JIRA-42"}


# --- Drafts ---

@pytest.mark.parametrize(
    "name", ["surefire.xml", "pytest.xml", "jest-junit.xml", "playwright.json", "playwright-junit.xml"]
)
def test_every_failure_makes_a_complete_draft(name):
    for failure in _parse(name)["failures"]:
        report = draft_report(failure, source_name=name)

        assert BUG_REPORT_KEYS <= set(report)
        assert missing_required_fields(report) == []
        assert report["severity"] in ("Critical", "Major", "Minor", "Trivial")
        assert report["priority"] in ("High", "Medium", "Low")
        assert report["reproducibility"] in ("Always", "Intermittent", "Once", "Unknown")
        assert len(report["title"]) <= 100
        assert all(isinstance(step, str) and step for step in report["steps_to_reproduce"])
        assert report["source"].startswith(name)


def test_draft_from_a_playwright_failure():
    failure = _parse("playwright.json")["failures"][0]
    report = draft_report(failure, source_name="playwright.json")

    assert report["title"] == 'login › shows a welcome message: expected "Welcome", got "Hello"'
    assert report["module"] == "login.spec.js"
    assert report["expected_result"] == '"Welcome"'
    assert report["actual_result"].startswith('"Hello"')
    assert "Stack trace (first lines):" in report["actual_result"]
    assert ".png" in report["actual_result"]
    assert report["steps_to_reproduce"][1:] == ["Open the login page", "Sign in as demo user"]
    assert "login.spec.js:5" in report["steps_to_reproduce"][0]
    assert report["reproducibility"] == "Always"
    assert report["build_version"] == "4.2.0"
    assert report["test_data"] == "issue: JIRA-42"
    assert report["related_test_id"] == "login.spec.js › login › shows a welcome message [chromium]"
    assert not any("build" in q.lower() for q in report["open_questions"])


def test_draft_without_build_or_environment_asks_for_them():
    failure = _by_name(_parse("pytest.xml"), "test_total_adds_prices")
    report = draft_report(failure)

    assert report["expected_result"] == "The automated test tests.test_cart.test_total_adds_prices passes."
    assert report["actual_result"].startswith("assert 30 == 25")
    assert report["build_version"] == "" and report["environment"] == ""
    assert report["reproducibility"] == "Unknown"
    assert len(report["open_questions"]) == 3
    assert report["test_data"] == "requirement: REQ-12"
    assert report["source"] == "tests.test_cart.test_total_adds_prices"
    assert report["steps_to_reproduce"] == ["Run the automated test tests.test_cart.test_total_adds_prices"]


def test_long_titles_are_cut_under_100_characters():
    failure = _by_name(_parse("surefire.xml"), "placesOrderWithoutAddress")
    report = draft_report(failure)

    assert len(report["title"]) <= 100
    assert report["title"].endswith("…")


def test_label_and_ai_notes():
    failure = _parse("playwright.json")["failures"][0]

    assert failure_label(failure) == "#1 login.spec.js › login › shows a welcome message [chromium]"
    notes = notes_for_failure(failure)
    assert "An automated test failed" in notes
    assert 'Expected: "Welcome"' in notes and 'Received: "Hello"' in notes
    assert "Open the login page" in notes


# --- Malformed and hostile input ---

@pytest.mark.parametrize(
    "name, data, words",
    [
        ("report.xml", b"", "empty"),
        ("report.xml", b"<testsuites><testsuite name='a'><testcase name='x'>", "not valid XML"),
        ("report.xml", b"<html><body>Report</body></html>", "not a JUnit"),
        ("report.json", b"{\"suites\": [", "not valid JSON"),
        ("report.json", b"{\"tests\": []}", "not a Playwright"),
        ("report.json", b"[1, 2]", "not a Playwright"),
        ("report.json", b"\xff\xfe\x00{", "UTF-8"),
        ("report.txt", b"<testsuites/>", "Unsupported file type"),
        ("report.xml", b"plain text", "not valid XML"),
    ],
)
def test_malformed_files_give_a_clear_error(name, data, words):
    with pytest.raises(ReportParseError, match=words):
        parse_test_results(name, data)


def test_xml_with_a_dtd_is_refused():
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
        b"<testsuites><testsuite name='a'><testcase name='x'><failure message='&lol2;'/></testcase>"
        b"</testsuite></testsuites>"
    )
    with pytest.raises(ReportParseError, match="DTD"):
        parse_test_results("bomb.xml", bomb)


def test_doctype_text_inside_cdata_is_fine():
    data = (
        b"<testsuite name='ui'><testcase classname='ui' name='renders'><failure message='bad page'>"
        b"<![CDATA[<!DOCTYPE html><html><body>Oops</body></html>]]></failure></testcase></testsuite>"
    )
    result = parse_test_results("ui.xml", data)

    assert result["failures"][0]["stack_head"] == "<!DOCTYPE html><html><body>Oops</body></html>"


def test_files_over_the_limit_are_refused():
    with pytest.raises(ReportParseError, match="MiB"):
        parse_test_results("big.xml", b" " * (MAX_REPORT_BYTES + 1))


def test_odd_durations_never_fail_the_file():
    data = (
        b"<testsuite name='s'>"
        b"<testcase classname='s' name='a' time='1,234.5'><failure message='x'/></testcase>"
        b"<testcase classname='s' name='b' time='soon'><failure message='y'/></testcase>"
        b"<testcase classname='s' name='c'><error/></testcase>"
        b"</testsuite>"
    )
    failures = parse_test_results("s.xml", data)["failures"]

    assert [f["duration"] for f in failures] == [1234.5, None, None]
    assert failures[2]["message"] == ""
    assert missing_required_fields(draft_report(failures[2])) == []


def test_nested_suites_and_suite_properties_are_inherited():
    data = (
        b"<testsuites><testsuite name='outer'><properties><property name='browser' value='firefox'/>"
        b"</properties><testsuite name='inner'><testcase classname='inner' name='t'>"
        b"<failure message='boom'/></testcase></testsuite></testsuite></testsuites>"
    )
    failure = parse_test_results("n.xml", data)["failures"][0]

    assert failure["suite"] == "inner"
    assert failure["environment"] == "browser: firefox"


def test_thousands_of_testcases_parse_quickly():
    cases = []
    for index in range(6000):
        if index % 3 == 0:
            cases.append(
                f"<testcase classname='big.Suite{index % 40}' name='case_{index}' time='0.01'>"
                f"<failure message='expected: &lt;{index}&gt; but was: &lt;0&gt;' type='AssertionError'>"
                f"AssertionError\n\tat big.Suite.case_{index}(Suite.java:{index})</failure></testcase>"
            )
        else:
            cases.append(f"<testcase classname='big.Suite' name='case_{index}' time='0.01'/>")
    data = ("<testsuites><testsuite name='big'>" + "".join(cases) + "</testsuite></testsuites>").encode()

    started = time.perf_counter()
    result = parse_test_results("big.xml", data)
    elapsed = time.perf_counter() - started

    assert result["counts"]["failed"] == 2000
    assert result["counts"]["total"] == 6000
    assert elapsed < 5


def test_playwright_errors_outside_tests_are_kept():
    report = {
        "config": {"version": "1.65.0"},
        "suites": [],
        "errors": [{"message": "\x1b[31mError: Cannot find module './helpers'\x1b[39m\nRequire stack:\n- a.spec.ts"}],
    }
    result = parse_test_results("crash.json", json.dumps(report).encode())

    assert result["failures"] == []
    assert result["run_errors"] == ["Error: Cannot find module './helpers'"]
    assert parse_test_results("pytest.xml", (FIXTURES / "pytest.xml").read_bytes())["run_errors"] == []
