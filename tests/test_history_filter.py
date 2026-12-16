"""Tests for core/history_filter.py: search and filter the generation history."""
import time
from datetime import date

from core.history_filter import (
    KIND_FILE,
    KIND_ISSUE,
    KIND_PASTED,
    KIND_REVISION,
    entry_kind,
    filter_entries,
)


def _entry(
    entry_id: str,
    timestamp: str = "2026-11-05 10:00:00",
    excerpt: str = "As a user I log in with my phone",
    requirement: str = "As a user I log in with my phone and an OTP.",
    project: str = "Shop",
    cases: list[dict] | None = None,
    **extra,
) -> dict:
    entry = {
        "id": entry_id,
        "timestamp": timestamp,
        "project_name": project,
        "requirement_excerpt": excerpt,
        "requirement_text": requirement,
        "test_case_count": len(cases or []),
        "result": {"test_cases": cases or []},
        "config": {"project_name": project},
    }
    entry.update(extra)
    return entry


def _case(title: str, steps: str = "1. Open the page", expected: str = "It opens") -> dict:
    return {"test_id": "TC_001", "title": title, "steps": steps, "expected_result": expected}


def _ids(entries: list[dict]) -> list[str]:
    return [entry["id"] for entry in entries]


def test_no_filter_keeps_every_entry_in_order():
    entries = [_entry("a"), _entry("b"), _entry("c")]

    assert _ids(filter_entries(entries)) == ["a", "b", "c"]


def test_the_kind_is_saved_or_worked_out_for_older_entries():
    assert entry_kind(_entry("a", kind=KIND_FILE)) == KIND_FILE
    assert entry_kind(_entry("a", kind=KIND_ISSUE)) == KIND_ISSUE
    assert entry_kind(_entry("a", note="Add negative cases")) == KIND_REVISION
    assert entry_kind(_entry("a", excerpt="spec.docx: 3 of 4 section(s)")) == KIND_FILE
    assert entry_kind(_entry("a")) == KIND_PASTED
    # An unknown saved kind is not trusted: the entry is judged by its other fields.
    assert entry_kind(_entry("a", kind="something else")) == KIND_PASTED


def test_text_search_looks_in_the_requirement_project_note_and_case_text():
    entries = [
        _entry("requirement", requirement="Reset the PASSWORD by email."),
        _entry("project", project="Checkout"),
        _entry("note", note="Split step three"),
        _entry("title", cases=[_case("Login with an expired OTP")]),
        _entry("steps", cases=[_case("x", steps="1. Tap Forgot password")]),
        _entry("expected", cases=[_case("x", expected="A toast says Saved")]),
        _entry("none"),
    ]

    assert _ids(filter_entries(entries, query="password")) == ["requirement", "steps"]
    assert _ids(filter_entries(entries, query="checkout")) == ["project"]
    assert _ids(filter_entries(entries, query="step three")) == ["note"]
    assert _ids(filter_entries(entries, query="expired otp")) == ["title"]
    assert _ids(filter_entries(entries, query="toast")) == ["expected"]


def test_every_word_of_the_query_must_match_somewhere_in_the_entry():
    entries = [
        _entry("both", requirement="Login page", cases=[_case("Empty email shows an error")]),
        _entry("one", requirement="Login page"),
    ]

    assert _ids(filter_entries(entries, query="  login   EMAIL ")) == ["both"]
    assert _ids(filter_entries(entries, query="")) == ["both", "one"]


def test_search_ignores_case_in_any_language():
    entries = [_entry("vi", requirement="Đăng nhập bằng số điện thoại")]

    assert _ids(filter_entries(entries, query="ĐĂNG NHẬP")) == ["vi"]


def test_a_date_range_keeps_the_days_at_both_ends():
    entries = [
        _entry("nov1", timestamp="2026-11-01 23:59:59"),
        _entry("nov2", timestamp="2026-11-02 00:00:00"),
        _entry("nov3", timestamp="2026-11-03 12:00:00"),
        _entry("nov4", timestamp="2026-11-04 08:00:00"),
    ]

    assert _ids(filter_entries(entries, date_from=date(2026, 11, 2), date_to=date(2026, 11, 3))) == [
        "nov2",
        "nov3",
    ]
    assert _ids(filter_entries(entries, date_from=date(2026, 11, 3))) == ["nov3", "nov4"]
    assert _ids(filter_entries(entries, date_to=date(2026, 11, 1))) == ["nov1"]


def test_an_entry_without_a_readable_date_is_left_out_only_when_dates_are_filtered():
    entries = [_entry("odd", timestamp="yesterday"), _entry("ok")]

    assert _ids(filter_entries(entries, date_from=date(2026, 1, 1))) == ["ok"]
    assert _ids(filter_entries(entries)) == ["odd", "ok"]


def test_kinds_filter_keeps_only_the_chosen_kinds():
    entries = [
        _entry("pasted"),
        _entry("file", excerpt="spec.pdf: 2 of 2 section(s)"),
        _entry("revision", note="Add a case"),
    ]

    assert _ids(filter_entries(entries, kinds=[KIND_REVISION, KIND_FILE])) == ["file", "revision"]
    assert _ids(filter_entries(entries, kinds=[])) == ["pasted", "file", "revision"]


def test_all_filters_combine():
    entries = [
        _entry("match", timestamp="2026-11-02 09:00:00", note="otp cases"),
        _entry("wrong-kind", timestamp="2026-11-02 09:00:00", requirement="otp"),
        _entry("wrong-day", timestamp="2026-10-02 09:00:00", note="otp cases", requirement="Pay"),
        _entry("wrong-text", timestamp="2026-11-02 09:00:00", note="email", requirement="Pay"),
    ]

    found = filter_entries(
        entries,
        query="otp",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 30),
        kinds=[KIND_REVISION],
    )
    assert _ids(found) == ["match"]


def test_entries_with_missing_or_odd_fields_do_not_break_the_search():
    odd = {"id": "odd", "timestamp": "2026-11-02 09:00:00", "result": {"test_cases": [None, {"title": 5}]}}

    assert _ids(filter_entries([odd], query="5")) == ["odd"]
    assert _ids(filter_entries([odd], query="anything")) == []


def test_a_long_history_is_searched_quickly():
    requirement = "As a shopper I pay by card. " * 1500  # about 40,000 characters, the limit
    cases = [_case(f"Case {n}", steps="1. Add to cart\n2. Pay\n3. Check the receipt") for n in range(60)]
    entries = [_entry(f"e{n}", requirement=requirement, cases=cases) for n in range(500)]
    entries.append(_entry("needle", requirement="Refund a gift card"))

    start = time.perf_counter()
    found = filter_entries(entries, query="gift refund", date_from=date(2026, 1, 1))
    elapsed = time.perf_counter() - start

    assert _ids(found) == ["needle"]
    assert elapsed < 2.0
