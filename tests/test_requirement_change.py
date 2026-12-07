"""Tests for core/requirement_change.py: a revised requirement and the test cases it affects."""
import pytest

from core.requirement_change import (
    CHANGED,
    NEW,
    REMOVED,
    UNCHANGED,
    RequirementChangeError,
    compare_criteria,
    compare_requirement,
    comparison_from_reply,
    no_comparison_reason,
    parse_criteria,
    requirement_diff,
    revision_note,
)


def _case(test_id: str, covers: list[str]) -> dict:
    return {"test_id": test_id, "title": f"Case {test_id}", "covers": covers}


RESULT = {
    "acceptance_criteria": [
        {"id": "AC-1", "text": "The user logs in with a phone number and an OTP."},
        {"id": "AC-2", "text": "A wrong OTP shows an error."},
        {"id": "AC-3", "text": "The OTP expires after 5 minutes."},
    ],
    "test_cases": [
        _case("TC_001", ["AC-1"]),
        _case("TC_002", ["AC-2"]),
        _case("TC_003", ["AC-2", "AC-3"]),
        _case("TC_004", []),
    ],
}

REVISED = """Login with OTP

Acceptance criteria:
- AC-1: The user logs in with a phone number and an OTP
- AC-2: A wrong OTP shows an error and clears the field.
- AC-4: After 3 wrong OTPs the account is locked for 15 minutes.
"""


def test_parse_criteria_reads_ids_in_the_usual_layouts():
    text = """
Intro text that is not a criterion.
AC-1: Plain colon
* **AC-2** - Bold id with a dash
| AC3 | A table row |
1. AC_4) Numbered item
- [x] REQ-12 - Checklist with another prefix
FR-3.2 Space only
Step 1: not a criterion
AC-1: A second line for the same id is ignored
"""
    assert parse_criteria(text, ["AC-1", "AC-2", "AC-3"]) == [
        {"id": "AC-1", "text": "Plain colon"},
        {"id": "AC-2", "text": "Bold id with a dash"},
        {"id": "AC-3", "text": "A table row"},
        {"id": "AC_4", "text": "Numbered item"},
        {"id": "REQ-12", "text": "Checklist with another prefix"},
        {"id": "FR-3.2", "text": "Space only"},
    ]


def test_parse_criteria_accepts_the_prefix_of_the_old_ids():
    assert parse_criteria("LOGIN-7: Remember me", ["LOGIN-1"]) == [{"id": "LOGIN-7", "text": "Remember me"}]
    assert parse_criteria("LOGIN-7: Remember me", []) == []


def test_compare_criteria_marks_each_one():
    old = [{"id": "AC-1", "text": "A."}, {"id": "AC-2", "text": "B"}, {"id": "AC-3", "text": "C"}]
    new = [{"id": "ac1", "text": "a"}, {"id": "AC-4", "text": "D"}, {"id": "AC-2", "text": "B2"}]

    rows = compare_criteria(old, new)

    assert [(row["id"], row["status"]) for row in rows] == [
        ("AC-1", UNCHANGED),
        ("AC-4", NEW),
        ("AC-2", CHANGED),
        ("AC-3", REMOVED),
    ]
    assert rows[2]["old_text"] == "B" and rows[2]["new_text"] == "B2"


def test_compare_requirement_finds_the_affected_cases_and_new_criteria():
    comparison = compare_requirement(RESULT, REVISED)

    statuses = {row["id"]: row["status"] for row in comparison["criteria"]}
    assert statuses == {"AC-1": UNCHANGED, "AC-2": CHANGED, "AC-4": NEW, "AC-3": REMOVED}
    # In table order, each with the criteria that changed under it.
    assert comparison["affected"] == {"TC_002": ["AC-2"], "TC_003": ["AC-2", "AC-3"]}
    assert comparison["uncovered_new"] == ["AC-4"]
    by_id = {row["id"]: row for row in comparison["criteria"]}
    assert by_id["AC-3"]["test_ids"] == ["TC_003"]
    assert comparison["new_criteria"] == [
        {"id": "AC-1", "text": "The user logs in with a phone number and an OTP"},
        {"id": "AC-2", "text": "A wrong OTP shows an error and clears the field."},
        {"id": "AC-4", "text": "After 3 wrong OTPs the account is locked for 15 minutes."},
    ]


def test_a_new_criterion_a_case_already_cites_is_not_uncovered():
    result = {**RESULT, "test_cases": RESULT["test_cases"] + [_case("TC_005", ["AC-4"])]}

    comparison = compare_requirement(result, REVISED)

    assert comparison["uncovered_new"] == []


def test_without_old_criteria_or_listed_ids_there_is_no_deterministic_comparison():
    assert compare_requirement({"test_cases": RESULT["test_cases"]}, REVISED) is None
    assert compare_requirement(RESULT, "Users log in with an OTP. Wrong codes show an error.") is None
    assert "lists no criteria with ids" in no_comparison_reason(RESULT, "Users log in with an OTP.")


FIVE = {
    "acceptance_criteria": [{"id": f"AC-{n}", "text": f"Criterion {n}"} for n in range(1, 6)],
    "test_cases": [_case(f"TC_00{n}", [f"AC-{n}"]) for n in range(1, 6)],
}


def test_ids_that_match_none_of_the_sets_give_no_deterministic_comparison():
    # Another id scheme: nothing may be marked removed, nor REQ-12 adopted as a criterion.
    text = "REQ-12: Checkout\nThe cart is paid by card."
    assert compare_requirement(FIVE, text) is None
    reason = no_comparison_reason(FIVE, text)
    assert "REQ-12" in reason and "AC-1" in reason and "Match criteria with AI" in reason


def test_ids_with_another_prefix_than_the_sets_are_left_out():
    text = "REQ-12: Checkout\n" + "\n".join(f"AC-{n}: Criterion {n}" for n in range(1, 6))
    text += "\nNFR-1: Works offline"

    comparison = compare_requirement(FIVE, text)

    assert [row["id"] for row in comparison["criteria"]] == ["AC-1", "AC-2", "AC-3", "AC-4", "AC-5"]
    assert {row["status"] for row in comparison["criteria"]} == {UNCHANGED}
    assert comparison["affected"] == {}
    # Named, so that a real new criterion with another prefix is not lost without a word.
    assert comparison["ignored"] == ["REQ-12", "NFR-1"]
    assert compare_requirement(FIVE, text.replace("\nNFR-1: Works offline", ""))["ignored"] == ["REQ-12"]


def test_a_partial_paste_gives_no_deterministic_comparison():
    # Only the changed line: the other four criteria must not look removed.
    text = "AC-2: Criterion 2, now with a limit"
    assert compare_requirement(FIVE, text) is None
    reason = no_comparison_reason(FIVE, text)
    assert "only 1 of the set's 5 criteria" in reason and "whole revised requirement" in reason
    # Half of them or more listed: the ones left out count as removed.
    text = "\n".join(f"AC-{n}: Criterion {n}" for n in (1, 2, 4))
    statuses = {row["id"]: row["status"] for row in compare_requirement(FIVE, text)["criteria"]}
    assert statuses == {
        "AC-1": UNCHANGED,
        "AC-2": UNCHANGED,
        "AC-4": UNCHANGED,
        "AC-3": REMOVED,
        "AC-5": REMOVED,
    }
    assert no_comparison_reason(FIVE, text) == ""


def test_an_ai_comparison_is_checked_and_shaped_like_the_deterministic_one():
    reply = {
        "criteria": [
            {"id": "AC-1", "text": "Reworded but the same", "status": "unchanged"},
            {"id": "AC-2", "text": "A wrong OTP shows an error and clears the field.", "status": "changed"},
            {"id": "AC-4", "text": "Lock after 3 wrong OTPs.", "status": "new"},
        ],
        "removed": ["AC-3"],
    }

    comparison = comparison_from_reply(RESULT, reply)

    assert comparison["affected"] == {"TC_002": ["AC-2"], "TC_003": ["AC-2", "AC-3"]}
    assert comparison["uncovered_new"] == ["AC-4"]
    # An unchanged criterion keeps its old wording.
    assert comparison["new_criteria"][0] == {
        "id": "AC-1",
        "text": "The user logs in with a phone number and an OTP.",
    }


@pytest.mark.parametrize(
    "reply, message",
    [
        ({"criteria": [{"id": "AC-1", "text": "x", "status": "unchanged"}], "removed": ["AC-2"]}, "left out AC-3"),
        (
            {
                "criteria": [
                    {"id": "AC-1", "text": "x", "status": "unchanged"},
                    {"id": "AC-1", "text": "y", "status": "changed"},
                ],
                "removed": ["AC-2", "AC-3"],
            },
            "more than once",
        ),
        ({"criteria": [{"id": "AC-9", "text": "x", "status": "changed"}], "removed": []}, "no such criterion"),
        ({"criteria": [{"id": "AC-1", "text": "x", "status": "new"}], "removed": []}, "old id AC-1"),
        ({"criteria": [{"id": "AC-1", "text": "x", "status": "maybe"}], "removed": []}, "unknown status"),
        ({"criteria": [], "removed": ["AC-7"]}, "not an old criterion"),
    ],
)
def test_an_ai_comparison_that_does_not_add_up_is_rejected(reply, message):
    with pytest.raises(RequirementChangeError, match=message):
        comparison_from_reply(RESULT, reply)


def test_requirement_diff_lists_removed_and_added_lines():
    old = "Title\n\nAC-1: one\nAC-2: two\n"
    new = "Title\nAC-1: one\nAC-2: two, changed\nAC-3: three\n"

    assert requirement_diff(old, new) == ["- AC-2: two", "+ AC-2: two, changed", "+ AC-3: three"]


def test_the_revision_note_names_changed_removed_and_new_criteria():
    note = revision_note(compare_requirement(RESULT, REVISED))

    assert "AC-2 now says: A wrong OTP shows an error and clears the field." in note
    assert "AC-3 was removed" in note
    assert "AC-4: After 3 wrong OTPs" in note
    assert "AC-1" not in note
