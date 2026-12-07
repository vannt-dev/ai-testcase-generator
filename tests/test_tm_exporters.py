"""Tests for core/tm_exporters.py: CSV files in the import formats of test management tools."""
import csv
import io

import pytest

from core.tm_exporters import (
    EXPORT_FORMATS,
    QASE_HEADERS,
    _neutralise,
    export_for_tool,
    export_qase_csv,
    export_testrail_csv,
    export_xray_csv,
    export_zephyr_scale_csv,
    split_steps,
)

LOGIN = {
    "test_id": "TC_LOGIN_001",
    "module": "Login",
    "title": "Log in with phone and OTP",
    "precondition": "The account exists",
    "steps": "1. Enter the phone number\n2. Enter the OTP\n   from the SMS\n3. Tap Log in",
    "test_data": "Phone: 0912345678, OTP: 123456",
    "expected_result": "The Home screen opens",
    "priority": "Medium",
    "type": "Edge case",
    "platform": "Web",
    "covers": ["AC-1", "AC-2"],
}
API = {
    "test_id": "TC_API_001",
    "module": "Orders",
    "title": "Create an order",
    "precondition": "A valid token",
    "steps": "POST /orders with a body",
    "test_data": '{"qty": 1}',
    "expected_result": "201 Created",
    "priority": "High",
    "type": "Negative",
    "platform": "API",
}
RESULT = {"test_cases": [LOGIN, API]}


def _rows(data: bytes, delimiter: str = ",", bom: bool = False) -> list[list[str]]:
    text = data.decode("utf-8")
    assert text.startswith("﻿") == bom
    return list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=delimiter))


def test_split_steps_follows_the_numbering_and_keeps_continuation_lines():
    assert split_steps(LOGIN["steps"]) == ["Enter the phone number", "Enter the OTP\nfrom the SMS", "Tap Log in"]
    assert split_steps("Step 1) Open\n2) Close") == ["Open", "Close"]
    assert split_steps("- Open the app\n- Log in") == ["Open the app", "Log in"]
    assert split_steps("Only one step") == ["Only one step"]
    assert split_steps("  ") == []


def test_testrail_uses_one_row_per_step_with_the_case_fields_on_the_first():
    rows = _rows(export_testrail_csv(RESULT))

    assert rows[0] == [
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
    assert rows[1] == [
        "Log in with phone and OTP",
        "Login",
        "Test Case (Steps)",
        "Functional",
        "Medium",
        "The account exists",
        "AC-1, AC-2",
        "Enter the phone number\nTest data: Phone: 0912345678, OTP: 123456",
        "",
    ]
    # A continuation row leaves the case fields empty, so TestRail adds the step to the case.
    assert rows[2] == ["", "", "", "", "", "", "", "Enter the OTP\nfrom the SMS", ""]
    assert rows[3] == ["", "", "", "", "", "", "", "Tap Log in", "The Home screen opens"]
    assert rows[4][:5] == ["Create an order", "Orders", "Test Case (Steps)", "Functional", "High"]
    assert rows[4][7:] == ['POST /orders with a body\nTest data: {"qty": 1}', "201 Created"]
    assert len(rows) == 5


def test_xray_groups_step_rows_by_issue_id_with_semicolons_and_a_bom():
    rows = _rows(export_xray_csv(RESULT), delimiter=";", bom=True)

    assert rows[0] == [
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
    first = rows[1]
    assert first[:5] == ["1", "Manual", "Log in with phone and OTP", "Medium", "Login"]
    assert "Precondition: The account exists" in first[5]
    assert "Test ID: TC_LOGIN_001" in first[5]
    assert first[6] == "Edge_case;Web;AC-1;AC-2"
    assert first[7:] == ["Enter the phone number", "Phone: 0912345678, OTP: 123456", ""]
    # Continuation rows repeat the Issue Id, Test type and Component and leave the rest empty.
    assert rows[2] == ["1", "Manual", "", "", "Login", "", "", "Enter the OTP\nfrom the SMS", "", ""]
    assert rows[3][7:] == ["Tap Log in", "", "The Home screen opens"]
    assert rows[4][:4] == ["2", "Manual", "Create an order", "High"]
    assert len(rows) == 5


def test_zephyr_scale_puts_the_case_on_the_first_step_row():
    rows = _rows(export_zephyr_scale_csv(RESULT))

    assert rows[0] == [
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
    assert rows[1][:7] == [
        "Log in with phone and OTP",
        "Test ID: TC_LOGIN_001",
        "The account exists",
        "/Login",
        "Draft",
        "Normal",
        "Edge_case,Web,AC-1,AC-2",
    ]
    assert rows[1][7:] == ["Enter the phone number\nTest data: Phone: 0912345678, OTP: 123456", ""]
    assert rows[2] == ["", "", "", "", "", "", "", "Enter the OTP\nfrom the SMS", ""]
    assert rows[3][7:] == ["Tap Log in", "The Home screen opens"]
    assert rows[4][:6] == ["Create an order", "Test ID: TC_API_001", "A valid token", "/Orders", "Draft", "High"]


def test_qase_uses_its_template_header_and_numbered_steps_in_one_cell():
    rows = _rows(export_qase_csv(RESULT))

    assert rows[0] == QASE_HEADERS
    # Qase's current ("Qase.io", V2) format, as in its V2 sample file.
    assert QASE_HEADERS[:3] == ["v2.id", "title", "description"]
    assert QASE_HEADERS[15:18] == ["steps_actions", "steps_result", "steps_data"]
    assert len(QASE_HEADERS) == 26
    records = [dict(zip(rows[0], row)) for row in rows[1:]]
    # One suite row per module first, then the cases that point at it.
    suites = [record for record in records if record["suite_without_cases"] == "1"]
    assert [(s["suite_id"], s["suite"], s["title"]) for s in suites] == [("1", "Login", ""), ("2", "Orders", "")]
    login, api = [record for record in records if record["title"]]
    assert login["suite_id"] == "1" and login["suite"] == "Login"
    assert login["preconditions"] == "The account exists"
    assert login["priority"] == "medium"
    assert login["type"] == "functional"
    assert login["behavior"] == "undefined"
    assert login["layer"] == "e2e"
    assert login["automation"] == "is-not-automated"
    assert login["status"] == "draft"
    assert login["steps_type"] == "classic"
    assert login["tags"] == "Edge case,Web,AC-1,AC-2"
    assert "Test ID: TC_LOGIN_001" in login["description"]
    # One line per step, each step's text quoted with \n for its own line breaks and \" for quotes.
    assert login["steps_actions"] == (
        '1. "Enter the phone number"\n2. "Enter the OTP\\nfrom the SMS"\n3. "Tap Log in"\n'
    )
    assert login["steps_result"] == '1. ""\n2. ""\n3. "The Home screen opens"\n'
    assert login["steps_data"] == '1. "Phone: 0912345678, OTP: 123456"\n2. ""\n3. ""\n'
    assert api["behavior"] == "negative" and api["layer"] == "api" and api["priority"] == "high"
    assert api["steps_actions"] == '1. "POST /orders with a body"\n'
    assert api["steps_data"] == '1. "{\\"qty\\": 1}"\n'


@pytest.mark.parametrize(
    ("value", "written"),
    [
        ("=1+1", "'=1+1"),
        ("@SUM(A1:A2)", "'@SUM(A1:A2)"),
        ("+cmd", "'+cmd"),
        ("-1+cmd|' /C calc'!A0", "'-1+cmd|' /C calc'!A0"),
        ("- bullet", "'- bullet"),
        # A plain number keeps its sign: a phone number, a negative amount.
        ("-1", "-1"),
        ("+84 912 345 678", "+84 912 345 678"),
        ("-2.5", "-2.5"),
        ("Log in", "Log in"),
    ],
)
@pytest.mark.parametrize(
    ("exporter", "delimiter", "bom"),
    [
        (export_testrail_csv, ",", False),
        (export_xray_csv, ";", True),
        (export_zephyr_scale_csv, ",", False),
        (export_qase_csv, ",", False),
    ],
)
def test_cells_that_would_start_a_formula_get_a_leading_quote(value, written, exporter, delimiter, bom):
    case = {**LOGIN, "title": value, "covers": []}

    cells = [cell for row in _rows(exporter({"test_cases": [case]}), delimiter, bom) for cell in row]

    assert written in cells
    if written != value:
        assert value not in cells


def test_a_cell_starting_with_a_tab_or_carriage_return_gets_a_leading_quote():
    # The exporters strip the fields, so these only reach the writer through _neutralise itself.
    assert _neutralise("\tTab first") == "'\tTab first"
    assert _neutralise("\rCR first") == "'\rCR first"
    assert _neutralise("") == ""


def test_a_case_without_steps_still_gets_one_row_with_its_expected_result():
    case = {**LOGIN, "steps": "", "test_data": ""}
    rows = _rows(export_testrail_csv({"test_cases": [case]}))

    assert len(rows) == 2
    assert rows[1][7:] == ["", "The Home screen opens"]


@pytest.mark.parametrize("tool", list(EXPORT_FORMATS))
def test_every_format_has_a_file_name_and_type(tool):
    data, file_name, mime = export_for_tool(tool, RESULT, "testcases_Shop")

    assert data
    assert file_name.startswith("testcases_Shop_") and file_name.endswith(".csv")
    assert mime == "text/csv"
