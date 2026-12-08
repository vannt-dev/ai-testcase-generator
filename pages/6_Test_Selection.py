"""
Risk-based test selection: rank a test case set against a change and pick the
cases to run first. The ranking is a fixed formula (core.risk_selection) and
needs no AI; "Explain with AI" only writes a short rationale for it.
"""
import hashlib
import json

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from core.ai_client import AIClient
from core.ai_sidebar import ai_client_options, render_ai_settings
from core.automated_results import ReportParseError, parse_test_results
from core.excel_exporter import export_to_excel
from core.file_import import FileImportError, parse_uploaded_rows
from core.gherkin_exporter import export_to_gherkin
from core.prompt_builder import TEST_SELECTION_PROMPT_PATH, load_base_prompt
from core.risk_selection import (
    DEFAULT_MINUTES,
    MAPPED_FIELDS,
    build_change,
    cases_from_rows,
    formula_markdown,
    guess_mapping,
    known_requirement_ids,
    rank_tests,
    report_history,
    select_tests,
    selection_csv,
    selection_result,
)
from core.tm_export_widget import render_tm_export

load_dotenv()

SESSION_SOURCE = "This session's Generator result"
UPLOAD_SOURCE = "An uploaded file"
MAX_DIFF_BYTES = 2 * 1024 * 1024
UNMATCHED_SHOWN = 10
FIELD_LABELS = {
    "test_id": "Test ID", "module": "Module", "title": "Title", "precondition": "Precondition",
    "steps": "Steps", "test_data": "Test data", "expected_result": "Expected result",
    "priority": "Priority", "type": "Type", "platform": "Platform",
    "covers": "Covers (requirement ids)", "duration": "Duration (minutes, or 1h 30m, 90s)",
}

st.set_page_config(page_title="Test Selection — AI Test Case Generator", page_icon="🎯", layout="wide")
st.title("🎯 Risk-based Test Selection")
st.caption(
    "Rank test cases by risk after a change and pick the ones to run first. "
    "The ranking is a fixed formula, worked out here without AI."
)

with st.sidebar:
    st.header("⚙️ Configuration")
    render_ai_settings()


def _file_id(uploaded) -> str:
    return f"{uploaded.name}:{hashlib.sha256(uploaded.getvalue()).hexdigest()}"


def _uploaded_cases() -> tuple[list[dict], str]:
    uploaded = st.file_uploader(
        "Test cases (.xlsx or .csv): this app's Excel export, or any sheet with a test id or title column",
        type=["xlsx", "csv"], key="sel_cases_file",
    )
    if uploaded is None:
        return [], ""
    try:
        rows, _ = parse_uploaded_rows(uploaded)
    except FileImportError as e:
        st.error(str(e))
        return [], ""
    headers = [header for header in rows[0] if str(header).strip()]
    file_id = _file_id(uploaded)
    dropped = any(f"sel_map_{field}" not in st.session_state for field in MAPPED_FIELDS)
    if st.session_state.get("sel_mapped_file") != file_id or dropped:
        # A new file, or the pickers' state was dropped while the page was left: guess every
        # column again from its headers (no AI).
        st.session_state["sel_mapped_file"] = file_id
        for field, header in guess_mapping(headers).items():
            st.session_state[f"sel_map_{field}"] = header
    options = [""] + headers
    with st.expander("Columns", expanded=False):
        st.caption("Guessed from the column names. Leave a field empty when the file has no such column.")
        columns = st.columns(3)
        mapping = {}
        for number, field in enumerate(MAPPED_FIELDS):
            if st.session_state.get(f"sel_map_{field}") not in options:
                st.session_state[f"sel_map_{field}"] = ""
            mapping[field] = columns[number % 3].selectbox(FIELD_LABELS[field], options, key=f"sel_map_{field}")
    if not (mapping["test_id"] or mapping["title"]):
        st.warning("Pick the column with the test id or the title under **Columns**.")
        return [], ""
    return cases_from_rows(rows, mapping), uploaded.name.rsplit(".", 1)[0]


@st.cache_data(max_entries=4, show_spinner="Reading the test reports...")
def _reports_and_history(key: tuple, _files: list[tuple[str, bytes]], _cases: list[dict]) -> tuple:
    """
    (errors [(file name, message)], number of reports read, history or None). Cached by `key`:
    the files' names and content hashes and the case table's hash, so changing another widget
    does not read and match the reports again.
    """
    errors, reports = [], []
    for name, data in _files:
        try:
            reports.append(parse_test_results(name, data))
        except ReportParseError as e:
            errors.append((name, str(e)))
    return errors, len(reports), report_history(_cases, reports) if reports else None


def _parsed_history(uploads, cases: list[dict]) -> tuple[int, dict | None]:
    """The reports' history for the cases; a broken report is named and left out."""
    files = [(uploaded.name, uploaded.getvalue()) for uploaded in uploads or []]
    if not files:
        return 0, None
    cases_hash = hashlib.sha256(json.dumps(cases, sort_keys=True, default=str).encode()).hexdigest()
    key = (tuple((name, hashlib.sha256(data).hexdigest()) for name, data in files), cases_hash)
    errors, count, history = _reports_and_history(key, files, cases)
    for name, message in errors:
        st.error(f"{name}: {message}")
    return count, history


def _ranking_table(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "Rank": row["rank"], "Test ID": row["test_id"], "Title": row["title"], "Module": row["module"],
            "Score": row["score"], "Impact": row["impact"], "Likelihood": row["likelihood"],
            "Priority pts": row["priority_points"], "Failure pts": row["failure_points"],
            "Defect pts": row["defect_points"], "Minutes": row["minutes"], "Reason": row["reason"],
        }
        for row in rows
    ])


# --- 1. Test cases ---

st.subheader("1. Test cases")
source = st.radio("Test cases from", [SESSION_SOURCE, UPLOAD_SOURCE], key="sel_source", horizontal=True)
criteria: list = []
if source == SESSION_SOURCE:
    session_result = st.session_state.get("last_result") or {}
    cases = list(session_result.get("test_cases") or [])
    criteria = list(session_result.get("acceptance_criteria") or [])
    file_stem = str(st.session_state.get("last_project_name") or "project").replace(" ", "_")
    if cases:
        st.caption(f"{len(cases)} test case(s) from the Generator.")
    else:
        st.info("No test cases generated yet this session. Generate a set on the Generator page, "
                "or upload one here.")
else:
    cases, file_stem = _uploaded_cases()

# --- 2. The change ---

st.subheader("2. What changed")
col_ids, col_modules = st.columns(2)
requirement_ids = col_ids.text_input(
    "Changed requirement ids", key="sel_req_ids", placeholder="AC-2, REQ-14",
    help="Ids the test cases list in their Covers column, separated by commas.",
)
modules = col_modules.text_input(
    "Changed modules or components", key="sel_modules", placeholder="Checkout, User Profile",
)
files_text = st.text_area(
    "Changed files, a git diff or a commit message",
    key="sel_files", height=120,
    help="Paste `git diff`, `git diff --stat`, `git diff --name-status` or `--name-only` output, or one "
         "path a line. A path links the test cases whose module is in it (src/checkout/... links "
         "module Checkout); requirement ids in the text count when a test case covers them.",
)
diff_file = st.file_uploader("Or upload a diff or patch", type=["diff", "patch", "txt"], key="sel_diff_file")
change_texts = [files_text]
if diff_file is not None:
    data = diff_file.getvalue()
    if len(data) > MAX_DIFF_BYTES:
        st.error(f"{diff_file.name} is larger than {MAX_DIFF_BYTES // (1024 * 1024)} MiB; paste the --stat output.")
    else:
        # Read apart from the pasted text: in a diff only the file headers name files.
        change_texts.append(data.decode("utf-8", errors="replace"))
change = build_change(requirement_ids, modules, change_texts, known_requirement_ids(cases))
if change["files"]:
    shown = ", ".join(change["files"][:10]) + (" ..." if len(change["files"]) > 10 else "")
    st.caption(f"{len(change['files'])} changed file(s): {shown}")

# --- 3. Risk signals ---

st.subheader("3. Risk signals")
report_files = st.file_uploader(
    "Recent automated test results (JUnit .xml or Playwright .json, one file per run)",
    type=["xml", "json"], accept_multiple_files=True, key="sel_reports",
)
defect_areas = st.text_area(
    "Defect-prone areas", key="sel_defect_areas", height=80,
    help="Modules or words, one a line or separated by commas. A test case whose module or title "
         "has them counts as defect-prone.",
)
report_count, history = _parsed_history(report_files, cases)
if history:
    matched = len(history["cases"])
    st.caption(f"{report_count} run(s) read: {matched} test case(s) matched by name.")
    if history["unmatched"]:
        names = ", ".join(history["unmatched"][:UNMATCHED_SHOWN])
        more = len(history["unmatched"]) - UNMATCHED_SHOWN
        st.caption(
            f"{len(history['unmatched'])} report test(s) match no test case: {names}"
            + (f" and {more} more" if more > 0 else "")
            + ". A report test matches by its id or title, exactly or with case and separators set "
              "aside, or when a test id (such as TC_LOGIN_001) is in its name."
        )

if not cases:
    st.stop()

# --- 4. Ranking ---

st.subheader("4. Ranking")
st.markdown(formula_markdown())
ranked = rank_tests(cases, change, history, defect_areas)
st.dataframe(_ranking_table(ranked), hide_index=True, width="stretch")

# --- 5. Selection ---

st.subheader("5. Run first")
col_n, col_budget, col_default = st.columns(3)
top_n = col_n.number_input("First N test cases (0: no limit)", min_value=0, step=1, value=0, key="sel_top_n")
budget = col_budget.number_input(
    "Time budget in minutes (0: no limit)", min_value=0.0, step=5.0, value=0.0, key="sel_budget",
)
default_minutes = col_default.number_input(
    "Minutes for a test case with no duration", min_value=0.0, step=1.0, value=DEFAULT_MINUTES,
    key="sel_default_minutes",
    help="Durations come from the file's duration column, else the average time in the reports.",
)
selection = select_tests(ranked, int(top_n), float(budget), float(default_minutes))
st.session_state["sel_selection"] = selection
chosen = selection["rows"]
summary = f"Selected {len(chosen)} of {len(ranked)} test case(s), about {selection['minutes']:g} minutes"
if selection["assumed"]:
    summary += f" ({selection['assumed']} at the default {default_minutes:g} min)"
summary += "."
if selection["stopped_by"] == "time budget":
    next_row = ranked[len(chosen)]
    summary += (f" The time budget stops before {next_row['test_id']}: the cut keeps the ranking's "
                "order and does not skip ahead to shorter cases.")
elif selection["stopped_by"] == "top N":
    summary += f" Cut at the first {int(top_n)}."
(st.success if chosen else st.warning)(summary)

result = selection_result(chosen, criteria)
stem = f"selected_tests_{file_stem or 'project'}"
col_csv, col_excel, col_gherkin, col_tool = st.columns(4)
col_csv.download_button(
    "⬇️ Download selection (CSV)", data=selection_csv(chosen), file_name=f"{stem}.csv", mime="text/csv",
    disabled=not chosen, key="sel_csv_download",
    help="Rank, test id, score, its parts and the reason for each selected test case.",
)
col_excel.download_button(
    "⬇️ Download selected test cases (Excel)", data=export_to_excel(result), file_name=f"{stem}.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", disabled=not chosen,
    key="sel_excel_download",
)
col_gherkin.download_button(
    "⬇️ Download Gherkin (.feature)", data=export_to_gherkin(result, feature_name=file_stem or "project"),
    file_name=f"{stem}.feature", mime="text/plain", disabled=not chosen, key="sel_gherkin_download",
)
render_tm_export(col_tool, result, stem, disabled=not chosen, key="sel_tm")

# --- 6. Explain with AI ---

st.subheader("6. Rationale (optional)")
signature = (tuple(row["test_id"] for row in chosen), repr(change), defect_areas)
if st.button(
    "🤖 Explain with AI", key="sel_explain_btn", disabled=not chosen,
    help="Sends the change and the selected test cases with their scores to the AI for a short "
         "rationale. The ranking and the selection stay as they are.",
):
    try:
        client = AIClient(**ai_client_options())
        with st.spinner("Writing the rationale..."):
            reply = client.explain_test_selection(
                load_base_prompt(TEST_SELECTION_PROMPT_PATH), change, chosen, len(ranked), selection["minutes"],
            )
    except ValueError as e:
        st.error(f"Error calling the AI: {e}")
    else:
        st.session_state["sel_rationale"] = {"text": reply["rationale"], "signature": signature}
rationale = st.session_state.get("sel_rationale")
if rationale:
    st.info(rationale["text"])
    if rationale["signature"] != signature:
        st.caption("The selection changed after this rationale was written.")
