"""Tests for core/risk_selection.py: risk-based ranking and selection of test cases."""
import csv
import io

import pytest

from core.excel_exporter import export_to_excel
from core.file_import import parse_uploaded_rows
from core.risk_selection import (
    DEFECT_PRONE_POINTS,
    FAILURE_POINTS_CAP,
    IMPACT_MODULE,
    IMPACT_NONE,
    IMPACT_REQUIREMENT,
    PRIORITY_POINTS,
    ReportMatcher,
    build_change,
    cases_from_rows,
    formula_markdown,
    guess_mapping,
    normalise_name,
    parse_changed_files,
    parse_minutes,
    rank_tests,
    report_history,
    select_tests,
    selection_csv,
    selection_result,
)


def _case(test_id, title="", module="", priority="Medium", covers=None, **extra):
    return {"test_id": test_id, "title": title, "module": module, "priority": priority,
            "covers": covers or [], **extra}


def _report(*tests):
    """A parsed report with only the fields the selection reads."""
    return {"tests": [
        {"name": name, "test_id": test_id or name, "suite": "", "status": status, "duration": duration}
        for name, test_id, status, duration in tests
    ]}


def _by_id(rows):
    return {row["test_id"]: row for row in rows}


# --- impact ---

def test_a_case_covering_a_changed_requirement_has_the_highest_impact():
    cases = [_case("TC1", covers=["AC-1"]), _case("TC2", covers=["AC-2"])]

    rows = _by_id(rank_tests(cases, build_change(requirement_ids="ac1", known_ids=["AC-1", "AC-2"])))

    assert rows["TC1"]["impact"] == IMPACT_REQUIREMENT
    assert "covers changed AC-1" in rows["TC1"]["reason"]
    assert rows["TC2"]["impact"] == IMPACT_NONE
    assert "not linked to the change" in rows["TC2"]["reason"]


def test_a_case_in_a_changed_module_has_module_impact():
    cases = [_case("TC1", module="User Profile"), _case("TC2", module="Checkout")]

    rows = _by_id(rank_tests(cases, build_change(modules="profile")))

    assert rows["TC1"]["impact"] == IMPACT_MODULE
    assert "module User Profile is in the change" in rows["TC1"]["reason"]
    assert rows["TC2"]["impact"] == IMPACT_NONE


def test_a_changed_file_path_links_the_module_by_whole_words():
    cases = [_case("TC1", module="Checkout"), _case("TC2", module="Order"), _case("TC3", module="Cart")]

    change = build_change(files="M\tsrc/checkout/PaymentForm.tsx\nM\tsrc/orders/list.ts\nM\tsrc/cartography.ts")
    rows = _by_id(rank_tests(cases, change))

    assert rows["TC1"]["impact"] == IMPACT_MODULE
    assert "matches changed file src/checkout/PaymentForm.tsx" in rows["TC1"]["reason"]
    # "orders" is the plural of the module's word.
    assert rows["TC2"]["impact"] == IMPACT_MODULE
    # "cartography" contains "cart" but is another word.
    assert rows["TC3"]["impact"] == IMPACT_NONE


def test_requirement_ids_in_a_pasted_commit_message_count_when_a_case_covers_them():
    cases = [_case("TC1", covers=["AC-3"]), _case("TC2", covers=["AC-30"])]

    change = build_change(files="Fix rounding for AC-3 (refs JIRA-12)\n\nM\tsrc/money.ts",
                          known_ids=["AC-3", "AC-30"])

    assert change["requirement_ids"] == ["AC-3"]
    rows = _by_id(rank_tests(cases, change))
    assert rows["TC1"]["impact"] == IMPACT_REQUIREMENT
    assert rows["TC2"]["impact"] == IMPACT_NONE


def test_requirement_impact_wins_over_module_impact():
    cases = [_case("TC1", module="Checkout", covers=["AC-1"])]

    rows = rank_tests(cases, build_change(requirement_ids="AC-1", modules="Checkout"))

    assert rows[0]["impact"] == IMPACT_REQUIREMENT


def test_no_change_gives_every_case_the_base_impact():
    rows = rank_tests([_case("TC1", covers=["AC-1"], module="Login")], build_change())

    assert rows[0]["impact"] == IMPACT_NONE
    assert "no change given" in rows[0]["reason"]


# --- likelihood ---

@pytest.mark.parametrize(
    "priority, points",
    [("High", 3), ("high", 3), ("P1", 3), ("Critical", 3), ("Medium", 2), ("Normal", 2), ("Low", 1),
     ("P3", 1)],
)
def test_priority_points(priority, points):
    row = rank_tests([_case("TC1", priority=priority)])[0]

    assert row["priority_points"] == points
    assert row["likelihood"] == points


def test_missing_or_unknown_priority_counts_as_medium_and_says_so():
    rows = _by_id(rank_tests([_case("TC1", priority=""), _case("TC2", priority="Blocker-ish")]))

    assert rows["TC1"]["priority_points"] == PRIORITY_POINTS["Medium"]
    assert "priority not set (counted as Medium)" in rows["TC1"]["reason"]
    assert rows["TC2"]["priority_points"] == PRIORITY_POINTS["Medium"]
    assert "priority 'Blocker-ish' unknown (counted as Medium)" in rows["TC2"]["reason"]


def test_failed_runs_add_points_up_to_the_cap():
    cases = [_case("TC1", title="Login works"), _case("TC2", title="Logout works")]
    reports = [
        _report(("Login works", "", "failed", 1.0), ("Logout works", "", "passed", 1.0)) for _ in range(5)
    ]

    rows = _by_id(rank_tests(cases, history=report_history(cases, reports)))

    assert rows["TC1"]["failed_runs"] == 5
    assert rows["TC1"]["runs"] == 5
    assert rows["TC1"]["failure_points"] == FAILURE_POINTS_CAP
    assert "failed in 5 of 5 runs" in rows["TC1"]["reason"]
    assert rows["TC2"]["failure_points"] == 0
    assert "passed in all 5 runs" in rows["TC2"]["reason"]


def test_defect_prone_area_matches_the_module_or_title_words():
    cases = [
        _case("TC1", module="Payment"),
        _case("TC2", title="Refund to the original card"),
        _case("TC3", title="Payments page loads"),
        _case("TC4", module="Search"),
    ]

    rows = _by_id(rank_tests(cases, defect_areas="payment\nrefund"))

    assert rows["TC1"]["defect_points"] == DEFECT_PRONE_POINTS
    assert "defect-prone area: payment" in rows["TC1"]["reason"]
    assert rows["TC2"]["defect_points"] == DEFECT_PRONE_POINTS
    assert rows["TC3"]["defect_points"] == DEFECT_PRONE_POINTS
    assert rows["TC4"]["defect_points"] == 0


def test_score_is_impact_times_likelihood():
    cases = [_case("TC1", module="Payment", priority="High", covers=["AC-1"], title="Pay")]
    reports = [_report(("Pay", "", "failed", 2.0))]

    row = rank_tests(
        cases, build_change(requirement_ids="AC-1"), report_history(cases, reports), defect_areas="Payment"
    )[0]

    assert row["likelihood"] == 3 + 1 + DEFECT_PRONE_POINTS
    assert row["score"] == IMPACT_REQUIREMENT * row["likelihood"]


def test_formula_text_uses_the_same_weights_as_the_code():
    text = formula_markdown()

    assert f"{IMPACT_REQUIREMENT}" in text and f"{IMPACT_MODULE}" in text
    assert f"up to {FAILURE_POINTS_CAP}" in text
    assert f"+{DEFECT_PRONE_POINTS}" in text


# --- ordering ---

def test_ranking_is_by_score_then_impact_then_table_order():
    cases = [
        _case("A", priority="Low"),                      # 1 x 1 = 1
        _case("B", priority="High", module="Checkout"),  # 2 x 3 = 6
        _case("C", priority="Medium", covers=["AC-1"]),  # 3 x 2 = 6, higher impact than B
        _case("D", priority="High"),                     # 1 x 3 = 3
        _case("E", priority="High"),                     # same as D, later in the table
        _case("F", priority="Low", module="Checkout"),   # 2 x 1 = 2
    ]

    rows = rank_tests(cases, build_change(requirement_ids="AC-1", modules="Checkout"))

    assert [row["test_id"] for row in rows] == ["C", "B", "D", "E", "F", "A"]
    assert [row["rank"] for row in rows] == [1, 2, 3, 4, 5, 6]


def test_equal_score_and_impact_prefers_the_case_that_failed_more():
    # Both score 3: High and never failed, against Low and failed in 2 runs.
    cases = [_case("A", title="a", priority="High"), _case("B", title="b", priority="Low")]
    reports = [_report(("a", "", "passed", 1.0), ("b", "", "failed", 1.0)) for _ in range(2)]

    rows = rank_tests(cases, history=report_history(cases, reports))

    assert [row["score"] for row in rows] == [3, 3]
    assert [row["test_id"] for row in rows] == ["B", "A"]


def test_ranking_is_the_same_on_every_call():
    cases = [_case(f"TC{i}", priority=["High", "Low", "Medium"][i % 3]) for i in range(30)]

    first = [row["test_id"] for row in rank_tests(cases)]

    assert all([row["test_id"] for row in rank_tests(cases)] == first for _ in range(5))


def test_cases_with_missing_fields_are_ranked_without_errors():
    cases = [{"title": "No id"}, {"test_id": "TC2"}, {}]

    rows = rank_tests(cases, build_change(requirement_ids="AC-1", modules="x", files="src/x.ts"),
                      defect_areas="x")

    assert len(rows) == 3
    assert rows[0]["test_id"] == "(row 1)"
    assert all(row["minutes"] is None for row in rows)


# --- matching report tests to test cases ---

def test_match_by_exact_test_id_or_title():
    matcher = ReportMatcher([_case("TC_LOGIN_001", title="Successful login"), _case("TC2", title="Log out")])

    assert matcher.match({"name": "TC_LOGIN_001", "test_id": "TC_LOGIN_001"}) == (0, "exact")
    assert matcher.match({"name": "Log out", "test_id": "auth.Log out"}) == (1, "exact")
    # Playwright: the last title of "describe › test".
    assert matcher.match({"name": "auth › Successful login", "test_id": "a.spec.ts › auth › Successful login"}) == (
        0, "exact"
    )


def test_match_by_normalised_name():
    matcher = ReportMatcher([_case("TC1", title="Successful login"), _case("TC2", title="Đăng xuất")])

    assert matcher.match({"name": "test_successful_login", "test_id": "tests.test_auth.test_successful_login"}) == (
        0, "normalised"
    )
    assert matcher.match({"name": "successfulLogin", "test_id": "AuthTest.successfulLogin"}) == (0, "normalised")
    assert matcher.match({"name": "dang xuat", "test_id": "dang xuat"}) == (1, "normalised")


def test_match_by_test_id_inside_the_name_needs_whole_words():
    matcher = ReportMatcher([_case("TC_LOGIN_1", title="A"), _case("TC_LOGIN_10", title="B")])

    assert matcher.match({"name": "test_TC_LOGIN_10_valid", "test_id": "x"}) == (1, "id in name")
    assert matcher.match({"name": "[TC_LOGIN_1] logs in", "test_id": "x"}) == (0, "id in name")
    assert matcher.match({"name": "TC_LOGIN_100 other", "test_id": "x"}) is None


def test_an_id_without_digits_is_not_searched_inside_names():
    matcher = ReportMatcher([_case("Login", title="Some title")])

    assert matcher.match({"name": "login › shows a welcome message", "test_id": "x"}) is None


def test_report_history_counts_runs_failures_and_durations_and_lists_unmatched():
    cases = [_case("TC1", title="Login works"), _case("TC2", title="Logout works")]
    reports = [
        _report(("Login works", "", "failed", 30.0), ("Unknown test", "", "failed", 1.0)),
        _report(("Login works", "", "passed", 90.0), ("Logout works", "", "skipped", 0.0)),
    ]

    history = report_history(cases, reports)

    assert history["runs"] == 2
    assert history["cases"][0] == {"runs": 2, "failed_runs": 1, "durations": [30.0, 90.0], "matched_by": ["exact"]}
    # A skipped test did not run.
    assert 1 not in history["cases"]
    assert history["unmatched"] == ["Unknown test"]


def test_a_case_matched_twice_in_one_run_counts_one_run():
    cases = [_case("TC_1", title="x")]
    reports = [_report(("TC_1 chromium", "", "failed", 1.0), ("TC_1 firefox", "", "passed", 1.0))]

    history = report_history(cases, reports)

    assert history["cases"][0]["runs"] == 1
    assert history["cases"][0]["failed_runs"] == 1


# --- durations ---

@pytest.mark.parametrize(
    "value, minutes",
    [("5", 5.0), (5, 5.0), ("2.5", 2.5), ("1h 30m", 90.0), ("90s", 1.5), ("1m 30s", 1.5), ("10 min", 10.0),
     ("2:30", 2.5), ("01:00:00", 60.0), ("", None), (None, None), ("soon", None), ("-3", None)],
)
def test_parse_minutes(value, minutes):
    assert parse_minutes(value) == minutes


def test_minutes_come_from_the_case_then_the_reports():
    cases = [_case("TC1", title="A", duration="4"), _case("TC2", title="B"), _case("TC3", title="C")]
    reports = [_report(("A", "", "passed", 600.0), ("B", "", "passed", 60.0)),
               _report(("B", "", "passed", 180.0))]

    rows = _by_id(rank_tests(cases, history=report_history(cases, reports)))

    assert (rows["TC1"]["minutes"], rows["TC1"]["minutes_source"]) == (4.0, "test case")
    assert (rows["TC2"]["minutes"], rows["TC2"]["minutes_source"]) == (2.0, "report")
    assert (rows["TC3"]["minutes"], rows["TC3"]["minutes_source"]) == (None, "")


# --- the cut ---

def _rows(*minutes):
    return [{"test_id": f"T{i}", "minutes": value} for i, value in enumerate(minutes, start=1)]


def test_top_n_takes_the_first_n():
    selection = select_tests(_rows(1, 1, 1, 1), top_n=2)

    assert [row["test_id"] for row in selection["rows"]] == ["T1", "T2"]
    assert selection["stopped_by"] == "top N"


def test_time_budget_stops_at_the_first_test_that_does_not_fit():
    selection = select_tests(_rows(10, 15, 30, 1), budget_minutes=40)

    # T3 would go over 40 minutes; T4 is not taken after it, the selection keeps the ranking's order.
    assert [row["test_id"] for row in selection["rows"]] == ["T1", "T2"]
    assert selection["minutes"] == 25
    assert selection["stopped_by"] == "time budget"


def test_time_budget_exact_fit_is_included():
    selection = select_tests(_rows(10, 30, 5), budget_minutes=40)

    assert [row["test_id"] for row in selection["rows"]] == ["T1", "T2"]
    assert selection["minutes"] == 40


def test_missing_durations_use_the_default_and_are_counted():
    selection = select_tests(_rows(None, 2, None), budget_minutes=100, default_minutes=7)

    assert selection["minutes"] == 16
    assert selection["assumed"] == 2
    assert selection["stopped_by"] == ""


def test_no_limits_select_everything_and_both_limits_apply():
    assert len(select_tests(_rows(1, 2, 3))["rows"]) == 3
    both = select_tests(_rows(1, 1, 1, 1), top_n=3, budget_minutes=2)
    assert [row["test_id"] for row in both["rows"]] == ["T1", "T2"]
    assert both["stopped_by"] == "time budget"


# --- change parsing ---

def test_changed_files_from_a_git_diff():
    text = (
        "diff --git a/src/checkout/pay.ts b/src/checkout/pay.ts\n"
        "index 1..2 100644\n--- a/src/checkout/pay.ts\n+++ b/src/checkout/pay.ts\n"
        "@@ -1 +1 @@\n-old\n+new\n"
        "diff --git a/docs/new.md b/docs/new.md\nnew file mode 100644\n--- /dev/null\n+++ b/docs/new.md\n"
    )

    assert parse_changed_files(text) == ["src/checkout/pay.ts", "docs/new.md"]


def test_changed_files_from_stat_name_status_and_plain_lists():
    stat = " src/cart/Cart.tsx    | 12 ++++++---\n src/api/orders.py |  3 +-\n 2 files changed, 9 insertions(+)\n"
    name_status = "M\tsrc/a.ts\nR100\tsrc/old.ts\tsrc/new.ts\nD\tsrc/gone.ts\n"
    plain = "src/profile/avatar.ts\nREADME.md\n"

    assert parse_changed_files(stat) == ["src/cart/Cart.tsx", "src/api/orders.py"]
    assert parse_changed_files(name_status) == ["src/a.ts", "src/new.ts", "src/gone.ts"]
    assert parse_changed_files(plain) == ["src/profile/avatar.ts", "README.md"]


def test_build_change_keeps_typed_ids_and_modules():
    change = build_change(requirement_ids="AC-1, AC-2;REQ-9\nAC-1", modules="Checkout, Search\n")

    assert change["requirement_ids"] == ["AC-1", "AC-2", "REQ-9"]
    assert change["modules"] == ["Checkout", "Search"]
    assert change["files"] == []


def test_normalise_name():
    assert normalise_name("test_TC_LOGIN_001_validLogin") == "tc login 001 valid login"
    assert normalise_name("  Đăng   nhập!  ") == "dang nhap"


# --- import and export ---

def test_mapping_is_guessed_from_the_apps_own_excel_export_and_keeps_covers():
    result = {
        "acceptance_criteria": [{"id": "AC-1", "text": "x"}],
        "test_cases": [{
            "test_id": "TC1", "module": "Login", "title": "Log in", "precondition": "", "steps": "1. Go",
            "test_data": "", "expected_result": "In", "priority": "High", "type": "Positive",
            "platform": "Web", "covers": ["AC-1", "AC-2"],
        }],
        "summary": {"total": 1, "by_type": {}, "open_questions": []},
    }

    class Upload:
        name = "set.xlsx"

        @staticmethod
        def getvalue():
            return export_to_excel(result)

    rows, _ = parse_uploaded_rows(Upload())
    mapping = guess_mapping(list(rows[0]))
    cases = cases_from_rows(rows, mapping)

    assert mapping["test_id"] == "Test ID" and mapping["covers"] == "Covers" and mapping["duration"] == ""
    assert cases[0]["covers"] == ["AC-1", "AC-2"]
    assert cases[0]["priority"] == "High"
    assert cases[0]["steps"] == "1. Go"


def test_mapping_guesses_common_tool_headers_and_reads_durations():
    headers = ["ID", "Title", "Section", "Priority", "References", "Estimate", "Other"]
    mapping = guess_mapping(headers)

    assert mapping["test_id"] == "ID"
    assert mapping["module"] == "Section"
    assert mapping["covers"] == "References"
    assert mapping["duration"] == "Estimate"
    cases = cases_from_rows([{"ID": "C1", "Title": "t", "Section": "s", "Priority": "Low",
                              "References": "AC-1; AC-2", "Estimate": "1m 30s", "Other": "x"}], mapping)
    assert cases[0]["duration"] == "1m 30s"
    assert cases[0]["covers"] == ["AC-1", "AC-2"]
    assert cases[0]["expected_result"] == ""


def test_selection_csv_has_the_breakdown_and_neutralises_formulas():
    cases = [_case("=HYPERLINK(1)", title="-cmd", module="Checkout", priority="High")]
    rows = rank_tests(cases, build_change(modules="Checkout"))

    text = selection_csv(rows).decode("utf-8-sig")
    records = list(csv.reader(io.StringIO(text)))

    assert records[0][:6] == ["Rank", "Test ID", "Title", "Module", "Priority", "Score"]
    assert "Reason" in records[0]
    assert records[1][1] == "'=HYPERLINK(1)"
    assert records[1][2] == "'-cmd"
    assert records[1][5] == str(IMPACT_MODULE * 3)


def test_selection_result_is_a_set_the_exporters_take_in_rank_order():
    cases = [_case("TC1", priority="Low"), _case("TC2", priority="High")]
    rows = rank_tests(cases)

    result = selection_result(rows)

    assert [case["test_id"] for case in result["test_cases"]] == ["TC2", "TC1"]
    assert result["summary"]["total"] == 2
    assert export_to_excel(result)[:2] == b"PK"


def test_change_files_can_come_from_several_texts():
    diff = "diff --git a/src/cart/a.ts b/src/cart/a.ts\n--- a/src/cart/a.ts\n+++ b/src/cart/a.ts\n"

    change = build_change(files=["src/checkout/pay.ts\nAC-7 fixed", diff], known_ids=["AC-7"])

    assert change["files"] == ["src/checkout/pay.ts", "src/cart/a.ts"]
    assert change["requirement_ids"] == ["AC-7"]


def test_a_test_id_like_test_001_is_not_matched_by_its_number_alone():
    matcher = ReportMatcher([_case("TEST_001", title="Open the shop"), _case("123", title="Close it")])

    assert normalise_name("TEST_001") == "test 001"
    assert matcher.match({"name": "loads 001 items", "test_id": "x"}) is None
    assert matcher.match({"name": "has 123 rows", "test_id": "x"}) is None
    assert matcher.match({"name": "TEST_001 opens the shop", "test_id": "x"}) == (0, "id in name")


def test_every_export_format_takes_a_sparse_uploaded_selection():
    from core.gherkin_exporter import export_to_gherkin
    from core.tm_exporters import EXPORT_FORMATS, export_for_tool

    cases = cases_from_rows([{"ID": "C1", "Title": ""}, {"ID": "", "Title": "Only a title"}],
                            guess_mapping(["ID", "Title"]))
    result = selection_result(rank_tests(cases))

    for tool in EXPORT_FORMATS:
        data, _, _ = export_for_tool(tool, result, "stem")
        assert data
    assert export_to_excel(result)[:2] == b"PK"
    assert export_to_gherkin(result, feature_name="x")
    assert export_to_excel(selection_result([]))[:2] == b"PK"
    assert selection_csv([]).decode("utf-8-sig").startswith("Rank,")


def test_report_history_is_fast_on_large_sets():
    import time

    cases = [_case(f"TC_LOGIN_{i}", title=f"Case {i}") for i in range(3000)]
    tests = [(f"suite › TC_LOGIN_{i} login works", "", "passed" if i % 3 else "failed", 1.0)
             for i in range(4000)]
    tests += [(f"suite › other check number {i}", "", "passed", 1.0) for i in range(2000)]
    reports = [_report(*tests) for _ in range(3)]

    started = time.perf_counter()
    history = report_history(cases, reports)
    elapsed = time.perf_counter() - started

    # About 0.4 s on a quiet machine, 1.4 s on a busy one; scanning every id for every test
    # took 40-50 s. 10 s leaves room for slow CI runners and still catches that path.
    assert elapsed < 10.0, f"report_history took {elapsed:.1f} s"
    assert len(history["cases"]) == 3000
    assert history["cases"][0]["matched_by"] == ["id in name"]
    assert history["cases"][3]["failed_runs"] == 3
    assert len(history["unmatched"]) == 2000 + 1000
