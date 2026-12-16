"""
AI Test Case Generator — MVP UI (Streamlit)

Run: streamlit run app.py
"""
import os
import re
import time
from datetime import datetime

import streamlit as st
import pandas as pd
from pathlib import Path
from dotenv import load_dotenv

from core.prompt_builder import (
    DATA_SET_PROMPT_PATH,
    REQUIREMENT_CHANGE_PROMPT_PATH,
    REVISE_PROMPT_PATH,
    ProjectConfigError,
    build_system_prompt,
    estimate_prompt_size_warning,
    list_available_configs,
    load_project_config,
)
from core.ai_client import AIClient
from core.ai_sidebar import ai_client_options, render_ai_settings
from core.data_sets import (
    MAX_AI_ROWS,
    data_set_from_file,
    data_set_from_reply,
    data_set_records,
    data_set_to_csv,
)
from core.batch_generation import MAX_SECTIONS_PER_RUN, generate_section, merge_section_results
from core.excel_exporter import export_to_excel
from core.gherkin_exporter import export_to_gherkin
from core.history_filter import KIND_FILE, KIND_ISSUE, KIND_PASTED, KIND_REVISION
from core import issue_source
from core.tm_export_widget import render_tm_export
from core.history_store import (
    DEFAULT_KEEP,
    clear_entries,
    history_dir,
    load_entries,
    new_entry_id,
    save_entry,
)
from core.requirement_import import (
    MAX_REQUIREMENT_CHARS,
    SUPPORTED_SUFFIXES,
    RequirementImportError,
    Section,
    read_requirement_file,
)
from core.requirement_change import (
    CHANGED,
    NEW,
    REMOVED,
    UNCHANGED,
    compare_requirement,
    comparison_from_reply,
    no_comparison_reason,
    requirement_diff,
    revision_note,
)
from core.revision import apply_revision, revisable_ids
from core.screenshots import (
    MAX_SCREENSHOT_BYTES,
    MAX_SCREENSHOTS,
    ScreenshotError,
    read_screenshots,
)
from core.version import __version__
from core.result_utils import (
    PLATFORM_OPTIONS,
    build_edited_result,
    find_incomplete_rows,
    normalize_edited_records,
    records_for_editor,
)
from core.traceability import build_traceability

load_dotenv()

st.set_page_config(page_title="AI Test Case Generator", page_icon="🧪", layout="wide")

CONFIGS_DIR = Path("configs")
# With TESTCASE_HISTORY_DIR set, each generation is saved as a JSON file there and survives a
# restart. Without it (None), the history stays in this browser session: on a shared server,
# a folder would show every visitor's runs to everyone.
HISTORY_DIR = history_dir()
MAX_HISTORY_ENTRIES = 10  # shown in the sidebar; the History page shows them all
MAX_STORED_HISTORY_ENTRIES = DEFAULT_KEEP  # kept on disk, or in the session
# Selected cases per revision, so the rewrite and any new cases fit in one reply.
MAX_REVISION_CASES = 20

def _clear_result_widgets() -> None:
    """Forget the table edits and any revision of the set that is about to be replaced."""
    for key in (
        "test_case_editor", "pending_revision", "revise_selection", "revise_note", "data_set_case",
        "requirement_change",
    ):
        st.session_state.pop(key, None)


st.title("🧪 AI Test Case Generator")
st.caption("Automatically generate test cases from a requirement — built for manual testers")

# ---------- Sidebar ----------
with st.sidebar:
    st.caption(f"Version {__version__}")
    st.header("⚙️ Configuration")

    available_configs = list_available_configs(CONFIGS_DIR)
    if not available_configs:
        st.error("No config files found in the configs/ directory")
        st.stop()

    selected_config = st.selectbox("Select project", available_configs)

    render_ai_settings()

    st.divider()
    try:
        config = load_project_config(CONFIGS_DIR / f"{selected_config}.yaml")
    except ProjectConfigError as error:
        st.error(str(error))
        st.stop()
    st.markdown(f"**Project:** {config.get('project_name')}")
    st.markdown(f"**Platform:** {', '.join(config.get('platform', []))}")
    with st.expander("View config details"):
        st.json(config)

    if "history" not in st.session_state:
        # A new session starts from the history saved by earlier ones, when saving is on.
        loaded, load_warnings = (
            load_entries(HISTORY_DIR, MAX_HISTORY_ENTRIES) if HISTORY_DIR else ([], [])
        )
        st.session_state["history"] = loaded
        st.session_state["history_load_warnings"] = load_warnings
    history = st.session_state["history"]
    history_warnings = list(st.session_state.get("history_load_warnings", []))
    if st.session_state.get("history_file_warning"):
        history_warnings.append(st.session_state["history_file_warning"])
    if history or history_warnings or HISTORY_DIR is None:
        st.divider()
        st.subheader("🕘 History")
        if HISTORY_DIR is None:
            st.caption(
                "Runs are kept for this browser session only, so nobody else sees them. To "
                "keep them on disk when you run the app yourself, set `TESTCASE_HISTORY_DIR` "
                "(see the README)."
            )
        else:
            st.caption("The newest runs. The History page lists every saved run.")
        for warning in history_warnings:
            st.warning(warning)
        newest = list(enumerate(history))[-MAX_HISTORY_ENTRIES:]
        for index, entry in reversed(newest):
            label = (
                f"{entry['timestamp']} · {entry['project_name']} · "
                f"{entry['test_case_count']} test cases"
            )
            with st.expander(label):
                st.caption(entry["requirement_excerpt"])
                if st.button(
                    "↩️ Restore this result", key=f"restore_history_{entry.get('id', index)}"
                ):
                    _clear_result_widgets()
                    st.session_state["last_result"] = entry["result"]
                    st.session_state["last_project_name"] = entry["project_name"]
                    # Restore the config/requirement too, so the Reviewer page
                    # reviews this entry's test cases against *its* project
                    # config and requirement, not the most recent generation's.
                    st.session_state["last_config"] = entry["config"]
                    st.session_state["last_requirement_text"] = entry["requirement_text"]
                    st.rerun()

        clearable = bool(history or history_warnings)  # an empty session list: nothing to clear
        if clearable and not st.session_state.get("confirm_clear_history"):
            if st.button("🗑️ Clear history", key="clear_history"):
                st.session_state["confirm_clear_history"] = True
                st.rerun()
        elif clearable:
            st.warning("Delete every saved history entry? This can't be undone.")
            confirm_column, cancel_column = st.columns(2)
            if confirm_column.button("Yes, delete all", key="clear_history_confirm", type="primary"):
                st.session_state.pop("confirm_clear_history", None)
                try:
                    if HISTORY_DIR:
                        clear_entries(HISTORY_DIR)
                except OSError as error:
                    st.session_state["history_file_warning"] = (
                        f"Couldn't delete the history files in {HISTORY_DIR}: {error}"
                    )
                else:
                    st.session_state["history"] = []
                    st.session_state["history_load_warnings"] = []
                    st.session_state.pop("history_file_warning", None)
                st.rerun()
            if cancel_column.button("Cancel", key="clear_history_cancel"):
                st.session_state.pop("confirm_clear_history", None)
                st.rerun()

# ---------- Main ----------
def _store_result(
    result: dict,
    config: dict,
    requirement_text: str,
    excerpt: str,
    note: str = "",
    kind: str = KIND_PASTED,
) -> None:
    """
    Make `result` the current set and add it to the history (`note`: a revision's note;
    `kind`: how it was made, for the History page's filter).
    """
    _clear_result_widgets()
    st.session_state["last_result"] = result
    st.session_state["last_project_name"] = config["project_name"]
    st.session_state["last_config"] = config
    st.session_state["last_requirement_text"] = requirement_text

    entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "project_name": config["project_name"],
        "requirement_excerpt": excerpt,
        "test_case_count": len(result.get("test_cases", [])),
        "result": result,
        "config": config,
        "requirement_text": requirement_text,
        "kind": kind,
    }
    if note:
        entry["note"] = note
    history = st.session_state.setdefault("history", [])
    try:
        if HISTORY_DIR:
            entry_id = save_entry(HISTORY_DIR, entry, keep=MAX_STORED_HISTORY_ENTRIES)
        else:
            entry_id = new_entry_id(history[-1].get("id") if history else None)
    except OSError as error:
        # The result is still shown and kept for this session; it just won't survive a restart.
        message = f"Couldn't save this result to the history folder {HISTORY_DIR}: {error}"
        st.session_state["history_file_warning"] = message
        st.warning(message)
    else:
        entry["id"] = entry_id
        st.session_state.pop("history_file_warning", None)

    history.append(entry)
    del history[:-MAX_STORED_HISTORY_ENTRIES]


def _new_client() -> AIClient | None:
    try:
        return AIClient(**ai_client_options())
    except ValueError as e:
        st.error(str(e))
        return None


def _run_sections(batch: dict, keys: list[str]) -> None:
    """
    Generate the given sections of the uploaded file one by one. Each result
    or error is kept in the batch as soon as it arrives, so a failure or an
    interrupted run never loses a finished section; the merged suite then
    becomes the current set.
    """
    client = _new_client()
    if client is None:
        return
    config = batch["config"]
    system_prompt = build_system_prompt(config)
    prompt_warning = estimate_prompt_size_warning(system_prompt)
    if prompt_warning:
        st.warning(prompt_warning)

    sections = [Section(**section) for section in batch["sections"]]
    chosen = [section for section in sections if section.key in keys]
    progress = st.progress(0.0, text="Starting...")
    start_time = time.time()
    for number, section in enumerate(chosen, start=1):
        progress.progress(
            (number - 1) / len(chosen), text=f"Section {number} of {len(chosen)}: {section.title}"
        )
        result, error = generate_section(
            client, system_prompt, section, number, len(chosen), batch["source_name"]
        )
        if error:
            batch["errors"][section.key] = error
        else:
            batch["results"][section.key] = result
            batch["errors"].pop(section.key, None)
    elapsed = time.time() - start_time
    progress.progress(1.0, text=f"Done in {elapsed:.1f}s")

    if not batch["results"]:
        st.error("No section produced test cases. See the errors below.")
        return
    merged = merge_section_results(sections, batch["results"])
    done = [section for section in sections if section.key in batch["results"]]
    requirement = "\n\n".join(f"{section.title}\n{section.text}" for section in done)
    _store_result(
        merged,
        config,
        requirement,
        f"{batch['source_name']}: {len(done)} of {len(sections)} section(s)",
        kind=KIND_FILE,
    )


def _revise_selected(result: dict, test_cases: list[dict], selected_ids: list[str], note: str) -> None:
    """
    Ask the AI to rewrite the selected cases as the note says and keep the
    merged set as a proposal. Any error is shown and leaves the table as it is.
    """
    client = _new_client()
    if client is None:
        return
    selected_cases = [case for case in test_cases if case["test_id"] in selected_ids]
    system_prompt = build_system_prompt(st.session_state["last_config"], REVISE_PROMPT_PATH)
    with st.status("AI is revising the selected test cases...", expanded=False) as status:
        try:
            reply = client.revise_test_cases(
                system_prompt,
                st.session_state.get("last_requirement_text", ""),
                result.get("acceptance_criteria", []),
                selected_cases,
                note,
                [case["test_id"] for case in test_cases if case["test_id"]],
                MAX_REQUIREMENT_CHARS,
            )
            outcome = apply_revision(test_cases, selected_ids, reply)
        except ValueError as e:
            # Open the box: the message below says the table was not changed.
            status.update(label="Revision failed", state="error", expanded=True)
            st.error(f"Could not revise the test cases: {e} The table was not changed.")
            return
        status.update(label="Revision ready: review it below", state="complete")
    st.session_state["pending_revision"] = {
        "base": test_cases,
        "before": selected_cases,
        "outcome": outcome,
        "note": note,
        "open_questions": reply.get("open_questions", []),
        "usage": reply.get("usage", {}),
    }


def _render_revision(result: dict, test_cases: list[dict]) -> None:
    """Select cases, describe the change, then accept or discard the AI's rewrite."""
    prefill = st.session_state.pop("revise_prefill", None)
    if prefill:
        # Set by "Revise with AI" of a requirement change, before these widgets are drawn.
        st.session_state["revise_selection"] = prefill["selection"]
        st.session_state["revise_note"] = prefill["note"]
    with st.expander(
        "✍️ Revise selected test cases with AI",
        expanded="pending_revision" in st.session_state or bool(prefill),
    ):
        st.caption(
            "Pick test cases, say what should change (for example \"add negative cases for an "
            "empty email\" or \"steps too vague, split step 3\"), and the AI rewrites only "
            "those. Their ids stay the same, new cases get new ids, and nothing changes until "
            "you accept."
        )
        options = revisable_ids(test_cases)
        if len(options) < len(test_cases):
            st.caption("Rows with an empty or repeated test id cannot be selected.")
        # A selected id that an edit removed from the table is dropped, not kept as stale state.
        kept = [test_id for test_id in st.session_state.get("revise_selection", []) if test_id in options]
        st.session_state["revise_selection"] = kept
        selected_ids = st.multiselect(
            "Test cases to revise",
            options,
            key="revise_selection",
            max_selections=MAX_REVISION_CASES,
        )
        note = st.text_area(
            "What should change?",
            key="revise_note",
            height=100,
            placeholder="E.g.: Add negative cases for an empty email. Step 3 is too vague: split it.",
        )
        if st.button(
            "✨ Revise selected",
            key="revise_btn",
            disabled=not selected_ids or not note.strip(),
        ):
            _revise_selected(result, test_cases, selected_ids, note.strip())

        pending = st.session_state.get("pending_revision")
        if not pending:
            return
        outcome = pending["outcome"]
        changes = {test_id: "Revised" for test_id in outcome["revised_ids"]}
        changes.update({test_id: "Added" for test_id in outcome["added_ids"]})
        st.markdown(
            f"**Proposed revision:** {len(outcome['revised_ids'])} revised, "
            f"{len(outcome['added_ids'])} added. Note: _{pending['note']}_"
        )
        st.caption("Before")
        st.dataframe(
            pd.DataFrame(records_for_editor(pending["before"])), width="stretch", hide_index=True
        )
        st.caption("After")
        st.dataframe(
            pd.DataFrame(
                [
                    {"change": changes[case["test_id"]], **case}
                    for case in records_for_editor(outcome["test_cases"])
                    if case["test_id"] in changes
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        for question in pending["open_questions"]:
            st.markdown(f"- ❓ {question}")
        stale = pending["base"] != test_cases
        if stale:
            st.warning(
                "The table changed after this revision was made. Discard it and revise again."
            )
        accept_column, discard_column = st.columns(2)
        if accept_column.button(
            "✅ Accept revision", key="accept_revision_btn", type="primary", disabled=stale
        ):
            revised = build_edited_result(result, outcome["test_cases"])
            questions = revised["summary"]["open_questions"] + pending["open_questions"]
            revised["summary"]["open_questions"] = list(dict.fromkeys(questions))
            revised["usage"] = dict(pending["usage"])
            _store_result(
                revised,
                st.session_state["last_config"],
                st.session_state.get("last_requirement_text", ""),
                f"Revised {len(outcome['revised_ids'])} test case(s): {pending['note'][:150]}",
                note=pending["note"],
                kind=KIND_REVISION,
            )
            st.rerun()
        if discard_column.button("🗑️ Discard revision", key="discard_revision_btn"):
            st.session_state.pop("pending_revision", None)
            st.rerun()


def _attach_data_set(result: dict, test_id: str, data_set: dict | None) -> None:
    """Attach `data_set` to a test case of the current set (None removes it); the table is kept."""
    data_sets = dict(result.get("data_sets") or {})
    if data_set is None:
        data_sets.pop(test_id, None)
    else:
        data_sets[test_id] = data_set
    # A new dict, so a history entry that shares the old one is not changed behind its back.
    st.session_state["last_result"] = {**result, "data_sets": data_sets}


def _generate_data_set(result: dict, test_case: dict) -> bool:
    """Ask the AI for data rows for one case and attach them; an error is shown, nothing changes."""
    client = _new_client()
    if client is None:
        return False
    system_prompt = build_system_prompt(st.session_state["last_config"], DATA_SET_PROMPT_PATH)
    with st.status(f"AI is writing data rows for {test_case['test_id']}...", expanded=False) as status:
        try:
            reply = client.generate_data_set(
                system_prompt,
                st.session_state.get("last_requirement_text", ""),
                test_case,
                MAX_AI_ROWS,
                MAX_REQUIREMENT_CHARS,
            )
            data_set = data_set_from_reply(reply)
        except ValueError as e:
            status.update(label="Data set failed", state="error", expanded=True)
            st.error(f"Could not write the data set: {e}")
            return False
        status.update(label="Data set ready", state="complete")
    data_set["usage"] = dict(reply.get("usage") or {})
    _attach_data_set(result, test_case["test_id"], data_set)
    return True


def _render_data_sets(result: dict, test_cases: list[dict]) -> None:
    """Data-driven testing: data rows per test case, written by the AI or read from a CSV."""
    data_sets = build_edited_result(result, test_cases).get("data_sets", {})
    with st.expander("🧮 Test data sets (data-driven testing)", expanded=bool(data_sets)):
        st.caption(
            "Attach a table of concrete data rows to a test case: valid, boundary and invalid "
            "values for each input field, each with its expected result. The AI can write it, "
            "or you can attach a .csv/.xlsx of rows (a category and an expected_result column "
            "are optional; every other column is an input field). Download it as CSV for a "
            "data-driven test runner or to fill in by hand."
        )
        options = revisable_ids(test_cases)
        if not options:
            st.caption("Give each test case its own test id to attach data rows.")
            return
        if data_sets:
            st.caption(
                "Attached: "
                + ", ".join(f"{test_id} ({len(data_sets[test_id]['rows'])} rows)" for test_id in data_sets)
            )
        if st.session_state.get("data_set_case") not in options:
            st.session_state.pop("data_set_case", None)
        test_id = st.selectbox("Test case", options, key="data_set_case")
        test_case = next(case for case in test_cases if case["test_id"] == test_id)
        current = data_sets.get(test_id)

        if st.button(
            "✨ Generate data rows with AI" + (" (replaces the attached rows)" if current else ""),
            key="data_set_generate_btn",
        ):
            if _generate_data_set(result, test_case):
                st.rerun()
        uploaded = st.file_uploader(
            "Or attach your own data rows (.csv, .xlsx)",
            type=["csv", "xlsx"],
            key="data_set_file",
        )
        if st.button("📎 Attach file", key="data_set_attach_btn", disabled=uploaded is None):
            try:
                data_set = data_set_from_file(uploaded)
            except ValueError as e:
                st.error(f"Could not attach the file: {e}")
            else:
                _attach_data_set(result, test_id, data_set)
                st.rerun()

        if not current:
            return
        st.markdown(
            f"**{len(current['rows'])} data rows** for {test_id}, from {current.get('source', 'AI')}"
        )
        st.dataframe(pd.DataFrame(data_set_records(current)), width="stretch", hide_index=True)
        for question in current.get("open_questions", []):
            st.markdown(f"- ❓ {question}")
        usage = current.get("usage") or {}
        if usage:
            cost = usage.get("estimated_cost_usd")
            st.caption(
                f"Tokens: {usage.get('input_tokens', 0):,} in, {usage.get('output_tokens', 0):,} "
                "out" + (f", about ${cost:.6f}" if cost is not None else "")
            )
        download_column, remove_column = st.columns(2)
        download_column.download_button(
            "⬇️ Download data set (.csv)",
            data=data_set_to_csv(current),
            file_name=f"testdata_{re.sub(r'[^A-Za-z0-9_.-]+', '_', test_id)}.csv",
            mime="text/csv",
            key="data_set_download_btn",
        )
        if remove_column.button("🗑️ Remove data set", key="data_set_remove_btn"):
            _attach_data_set(result, test_id, None)
            st.rerun()


def _revised_requirement_text() -> str:
    """The revised requirement: the uploaded document if there is one, else the pasted text."""
    uploaded = st.session_state.get("change_file")
    if uploaded is not None:
        sections = read_requirement_file(uploaded, MAX_REQUIREMENT_CHARS)
        return "\n\n".join(f"{section.title}\n{section.text}" for section in sections)
    return str(st.session_state.get("change_text") or "")


def _compare_with_ai(result: dict, revised_text: str) -> dict | None:
    """The optional AI step: match the criteria by meaning. An error is shown; None then."""
    client = _new_client()
    if client is None:
        return None
    system_prompt = build_system_prompt(
        st.session_state["last_config"], REQUIREMENT_CHANGE_PROMPT_PATH
    )
    with st.status("AI is comparing the two requirements...", expanded=False) as status:
        try:
            reply = client.compare_requirements(
                system_prompt,
                st.session_state.get("last_requirement_text", ""),
                result.get("acceptance_criteria", []),
                revised_text,
                MAX_REQUIREMENT_CHARS,
            )
            comparison = comparison_from_reply(result, reply)
        except ValueError as e:
            status.update(label="Comparison failed", state="error", expanded=True)
            st.error(f"Could not compare the requirements: {e} Nothing was changed.")
            return None
        status.update(label="Comparison ready", state="complete")
    comparison["open_questions"] = reply.get("open_questions", [])
    comparison["usage"] = reply.get("usage", {})
    return comparison


def _adopt_revised_requirement(result: dict, test_cases: list[dict], change: dict) -> None:
    """
    Make the revised requirement and its criteria the current set's, and mark the affected
    cases for review. Kept in the history like a revision, so Restore undoes it.
    """
    comparison = change["comparison"]
    adopted = build_edited_result(result, test_cases)
    adopted["acceptance_criteria"] = [dict(item) for item in comparison["new_criteria"]]
    marks = dict(adopted.get("needs_review") or {})
    reasons = {row["id"]: row["status"].lower() for row in comparison["criteria"]}
    for test_id, criterion_ids in comparison["affected"].items():
        marks[test_id] = "; ".join(f"{item} {reasons[item]}" for item in criterion_ids)
    adopted["needs_review"] = marks
    questions = adopted["summary"]["open_questions"] + comparison.get("open_questions", [])
    adopted["summary"]["open_questions"] = list(dict.fromkeys(questions))
    changed = sum(row["status"] != UNCHANGED for row in comparison["criteria"])
    note = (
        f"Requirement revised: {changed} criteria changed, removed or new; "
        f"{len(comparison['affected'])} test case(s) marked for review."
    )
    _store_result(
        adopted, st.session_state["last_config"], change["text"], note, note=note, kind=KIND_REVISION
    )


def _render_requirement_change(result: dict, test_cases: list[dict]) -> None:
    """A revised requirement: which criteria changed, which cases that touches, and what to do."""
    marks = result.get("needs_review") or {}
    with st.expander(
        "📝 Requirement changed? Find the affected test cases",
        expanded="requirement_change" in st.session_state,
    ):
        st.caption(
            "Paste or upload the whole revised requirement. Its acceptance criteria are "
            "compared with the ones this set was written against (and the Covers in the table "
            "as it is now): the test cases that cover a changed or removed criterion are "
            "affected, and new criteria with no test case are listed. When the revised text "
            "lists its criteria with the set's ids (AC-1: ...), the comparison needs no AI; "
            "otherwise the AI can match them by meaning."
        )
        if marks:
            st.caption(
                "Marked for review: " + ", ".join(f"{key} ({value})" for key, value in marks.items())
            )
            if st.button("Clear the review marks", key="change_clear_marks_btn"):
                # Keep the table's edits: they become the set, then the editor starts afresh.
                st.session_state["last_result"] = {
                    **build_edited_result(result, test_cases),
                    "needs_review": {},
                }
                st.session_state.pop("test_case_editor", None)
                st.rerun()
        if not result.get("acceptance_criteria"):
            st.info(
                "This set has no acceptance criteria to compare with, so the affected test cases "
                "can't be traced. Generate the set again from the revised requirement instead."
            )
            return
        st.text_area("Revised requirement", key="change_text", height=150)
        st.file_uploader(
            "Or upload it (.docx, .pdf, .md, .txt)", type=["docx", "pdf", "md", "txt"], key="change_file"
        )
        compare_column, ai_column = st.columns(2)
        compare = compare_column.button("🔍 Compare", key="change_compare_btn")
        with_ai = ai_column.button(
            "✨ Match criteria with AI",
            key="change_ai_btn",
            help="For a revised text whose criteria have no ids, or were renumbered or reworded. "
            "The AI says which criteria are the same, changed, removed or new; the affected "
            "test cases are then found from the Covers links as before.",
        )
        if compare or with_ai:
            _run_comparison(result, test_cases, with_ai)

        change = st.session_state.get("requirement_change")
        if change:
            _render_comparison(result, test_cases, change)


def _run_comparison(result: dict, test_cases: list[dict], with_ai: bool) -> None:
    """Compare the set with the revised requirement; keep the outcome, or say why there is none."""
    st.session_state.pop("requirement_change", None)
    try:
        revised_text = _revised_requirement_text().strip()
    except RequirementImportError as e:
        st.error(str(e))
        return
    if not revised_text:
        st.warning("Paste or upload the revised requirement first.")
        return
    if len(revised_text) > MAX_REQUIREMENT_CHARS:
        st.error(
            f"The revised requirement is too long ({len(revised_text):,} characters, limit "
            f"{MAX_REQUIREMENT_CHARS:,})."
        )
        return
    # The set as the table shows it: Covers edited there, and rows added there, count.
    edited = build_edited_result(result, test_cases)
    if with_ai:
        comparison = _compare_with_ai(edited, revised_text)
    else:
        comparison = compare_requirement(edited, revised_text)
        if comparison is None:
            st.warning(no_comparison_reason(edited, revised_text))
            diff = requirement_diff(st.session_state.get("last_requirement_text", ""), revised_text)
            if diff:
                st.caption("Lines that changed in the requirement:")
                st.code("\n".join(diff), language="diff")
    if comparison is not None:
        st.session_state["requirement_change"] = {
            "text": revised_text,
            "comparison": comparison,
            "base": test_cases,
            "by_ai": with_ai,
        }


def _render_comparison(result: dict, test_cases: list[dict], change: dict) -> None:
    """The criteria that changed, the affected cases, and the buttons to mark or revise them."""
    comparison = change["comparison"]
    counts = {status: 0 for status in (CHANGED, REMOVED, NEW, UNCHANGED)}
    for row in comparison["criteria"]:
        counts[row["status"]] += 1
    st.markdown(
        f"**Criteria: {counts[CHANGED]} changed, {counts[REMOVED]} removed, {counts[NEW]} new, "
        f"{counts[UNCHANGED]} unchanged**" + (" (matched by the AI)" if change["by_ai"] else "")
    )
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Criterion": row["id"],
                    "Status": row["status"],
                    "Before": row["old_text"],
                    "After": row["new_text"],
                    "Test IDs": ", ".join(row["test_ids"]),
                }
                for row in comparison["criteria"]
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    removed = [row["id"] for row in comparison["criteria"] if row["status"] == REMOVED]
    if removed and not change["by_ai"]:
        st.caption(
            ", ".join(removed)
            + (" is" if len(removed) == 1 else " are")
            + " not in the revised text, so counted as removed. If you pasted only part of the "
            "requirement, paste all of it and compare again."
        )
    if comparison.get("ignored"):
        st.caption(
            "Not compared, since this set's criteria use other id prefixes: "
            + ", ".join(comparison["ignored"])
            + ". If one is a new criterion, use **Match criteria with AI**, or give it the "
            "set's prefix."
        )
    affected = comparison["affected"]
    if affected:
        st.warning(
            "Affected test cases: "
            + ", ".join(f"{test_id} ({', '.join(ids)})" for test_id, ids in affected.items())
        )
    else:
        st.success("No test case covers a changed or removed criterion.")
    if comparison["uncovered_new"]:
        st.warning("New criteria with no test case: " + ", ".join(comparison["uncovered_new"]))
    for question in comparison.get("open_questions", []):
        st.markdown(f"- ❓ {question}")
    diff = requirement_diff(st.session_state.get("last_requirement_text", ""), change["text"])
    if diff:
        st.caption("Lines that changed in the requirement:")
        st.code("\n".join(diff), language="diff")

    stale = change["base"] != test_cases
    if stale:
        st.warning("The table changed after this comparison. Compare again.")
    st.caption(
        "**Mark affected cases** keeps the table as it is, makes the revised requirement and "
        "its criteria the set's, and adds a Needs review column (also in the Excel file). "
        "**Revise with AI** does the same, then selects the affected test cases (up to "
        f"{MAX_REVISION_CASES}) in **Revise selected test cases with AI** with a note that "
        "describes the change and asks for cases for the new criteria; you check the AI's "
        "proposal there before it replaces anything."
    )
    mark_column, revise_column, discard_column = st.columns(3)
    if mark_column.button("🏷️ Mark affected cases", key="change_mark_btn", type="primary", disabled=stale):
        _adopt_revised_requirement(result, test_cases, change)
        st.rerun()
    if revise_column.button(
        "✍️ Revise with AI",
        key="change_revise_btn",
        disabled=stale or not affected,
        help=None
        if affected
        else "No test case is affected. To add cases for the new criteria, select related "
        "cases in Revise selected test cases with AI.",
    ):
        selection = [test_id for test_id in affected if test_id in revisable_ids(test_cases)]
        note = revision_note(comparison)
        _adopt_revised_requirement(result, test_cases, change)
        # Filled in when the revision box is drawn on the next run: its widgets exist by now.
        st.session_state["revise_prefill"] = {
            "selection": selection[:MAX_REVISION_CASES],
            "note": note,
        }
        st.rerun()
    if discard_column.button("Discard", key="change_discard_btn"):
        st.session_state.pop("requirement_change", None)
        st.rerun()


paste_tab, upload_tab, issue_tab = st.tabs(
    ["📋 Paste text", "📄 Upload a file", "🔗 From an issue"]
)

with paste_tab:
    requirement_text = st.text_area(
        "📋 Paste your Requirement / User Story / Jira ticket here",
        height=250,
        placeholder="E.g.: As a user, I want to log in with my phone number and OTP so that...",
    )
    screenshot_files = st.file_uploader(
        "🖼️ Screenshots of the screen (optional)",
        type=["png", "jpg", "jpeg"],
        accept_multiple_files=True,
        key="requirement_screenshots",
        help=f"Up to {MAX_SCREENSHOTS} PNG or JPEG images, "
        f"{MAX_SCREENSHOT_BYTES // 1024 // 1024} MB each. They are sent to the AI with the "
        "requirement, so the test cases can use the fields, labels, buttons and messages they "
        "show. Needs a model that reads images.",
    )
    screenshots: list[dict] = []
    screenshot_error = ""
    try:
        screenshots = read_screenshots(screenshot_files)
    except ScreenshotError as e:
        screenshot_error = str(e)
        st.error(screenshot_error)
    if screenshots:
        for column, shot in zip(st.columns(len(screenshots)), screenshots):
            try:
                column.image(shot["data"], caption=shot["name"], width=160)
            except Exception:  # a damaged file: no preview, the AI provider decides
                column.caption(f"{shot['name']} (no preview)")

    generate_btn = st.button("🚀 Generate Test Cases", type="primary", key="generate_btn")

with upload_tab:
    uploaded = st.file_uploader(
        "Requirement document (.docx, .pdf, .md, .txt) or a backlog of user stories (.csv)",
        type=list(SUPPORTED_SUFFIXES),
        key="requirement_file",
        help="Documents are split at their headings, a CSV backlog one story per row. Each "
        "section is sent to the AI on its own and the results are merged into one set.",
    )
    sections: list[Section] = []
    if uploaded is not None:
        try:
            sections = read_requirement_file(uploaded, MAX_REQUIREMENT_CHARS)
        except RequirementImportError as e:
            st.error(str(e))

    if sections:
        st.caption(
            f"{len(sections)} section(s) found in {uploaded.name}. Untick the ones that need no "
            f"test cases (table of contents, revision history...); up to {MAX_SECTIONS_PER_RUN} "
            "per run, one AI call each."
        )
        picked = st.data_editor(
            pd.DataFrame(
                [
                    {"generate": True, "section": section.title, "characters": len(section.text)}
                    for section in sections
                ]
            ),
            key=f"section_picker_{uploaded.name}_{len(sections)}",
            width="stretch",
            hide_index=True,
            disabled=["section", "characters"],
            column_config={
                "generate": st.column_config.CheckboxColumn("Generate"),
                "section": st.column_config.TextColumn("Section"),
                "characters": st.column_config.NumberColumn("Characters"),
            },
        )
        chosen_keys = [
            section.key for section, keep in zip(sections, picked["generate"].tolist()) if keep
        ]
        too_many = len(chosen_keys) > MAX_SECTIONS_PER_RUN
        if too_many:
            st.warning(
                f"{len(chosen_keys)} sections are ticked; generate at most {MAX_SECTIONS_PER_RUN} "
                "per run."
            )
        if st.button(
            f"🚀 Generate test cases for {len(chosen_keys)} section(s)",
            type="primary",
            key="generate_sections_btn",
            disabled=not chosen_keys or too_many,
        ):
            st.session_state["section_batch"] = {
                "source_name": uploaded.name,
                "sections": [vars(section).copy() for section in sections],
                "config": config,
                "results": {},
                "errors": {},
            }
            _run_sections(st.session_state["section_batch"], chosen_keys)

    batch = st.session_state.get("section_batch")
    if batch and batch["errors"]:
        titles = {section["key"]: section["title"] for section in batch["sections"]}
        st.error(
            f"{len(batch['errors'])} section(s) of {batch['source_name']} failed; the others are "
            "kept in the result."
        )
        for key, error in batch["errors"].items():
            st.markdown(f"- **{titles.get(key, key)}**: {error}")
        if st.button("🔁 Retry failed sections", key="retry_sections_btn"):
            _run_sections(batch, list(batch["errors"]))
            st.rerun()

# Where each tracker setting is kept for the session, and the variable it falls back to.
_TRACKER_FIELDS = {
    "jira_site": ("issue_jira_site", "JIRA_BASE_URL"),
    "jira_email": ("issue_jira_email", "JIRA_EMAIL"),
    "jira_token": ("issue_jira_token", "JIRA_API_TOKEN"),
    "github_token": ("issue_github_token", "GITHUB_TOKEN"),
}


def _tracker_field(name: str, label: str, help_text: str, password: bool = False) -> None:
    """A tracker setting, kept in the session only (like the AI keys) so it follows the user."""
    slot, env = _TRACKER_FIELDS[name]
    value = st.text_input(
        label,
        value=st.session_state.get(slot, ""),
        type="password" if password else "default",
        placeholder=f"from {env}" if os.environ.get(env) else "",
        help=f"{help_text} Can be left blank if the {env} environment variable is set.",
    )
    st.session_state[slot] = value.strip()


def _tracker_settings() -> dict:
    """The tracker settings typed in this session, or else the environment's."""
    return {
        name: st.session_state.get(slot) or os.environ.get(env, "").strip()
        for name, (slot, env) in _TRACKER_FIELDS.items()
    }


with issue_tab:
    st.caption(
        "Fetch a requirement from a Jira issue or a GitHub issue. The issue's id and link stay "
        "with the test cases: shown with the result, in the Excel file and in the history."
    )
    issue_reference = st.text_input(
        "Issue key or address",
        key="issue_reference",
        placeholder="SHOP-42, https://acme.atlassian.net/browse/SHOP-42, "
        "https://github.com/owner/repo/issues/7 or owner/repo#7",
    )
    with st.expander("🔑 Jira site and tokens (for private issues)"):
        _tracker_field(
            "jira_site",
            "Jira site address",
            "For a bare key such as SHOP-42, for example https://acme.atlassian.net.",
        )
        _tracker_field(
            "jira_email",
            "Jira e-mail (Jira Cloud)",
            "Your Atlassian account e-mail, with an API token. Leave blank on Jira Server or "
            "Data Center, which use a personal access token alone.",
        )
        _tracker_field(
            "jira_token",
            "Jira API token or personal access token",
            "Only for issues that are not public. Sent only to the Jira site address above.",
            password=True,
        )
        _tracker_field(
            "github_token",
            "GitHub token",
            "Only for private repositories; read access to issues is enough.",
            password=True,
        )
        st.caption(
            "⚠️ Tokens entered here are only kept in this browser session's memory (never "
            "written to disk or to the history). Each is sent only to its own tracker over "
            "https: the Jira token only to the Jira site address above. The `JIRA_API_TOKEN` "
            "and `GITHUB_TOKEN` variables are for a copy you run yourself: on a shared or "
            "public server they would let every visitor read every issue the token can see."
        )

    if st.button("🔎 Fetch issue", key="fetch_issue_btn"):
        try:
            fetched = issue_source.fetch_issue(issue_reference, **_tracker_settings())
        except issue_source.IssueSourceError as error:
            st.session_state.pop("fetched_issue", None)
            st.error(str(error))
        else:
            st.session_state["fetched_issue"] = fetched
            st.session_state["issue_requirement_text"] = fetched["text"]

    fetched_issue = st.session_state.get("fetched_issue")
    if fetched_issue:
        # The text box's own state is dropped while another page is open: fill it again.
        st.session_state.setdefault("issue_requirement_text", fetched_issue["text"])
        st.markdown(f"Fetched **[{fetched_issue['id']}]({fetched_issue['url']})**")
        st.text_area(
            "Requirement from the issue (edit it before generating if needed)",
            key="issue_requirement_text",
            height=250,
        )
    generate_issue_btn = st.button(
        "🚀 Generate Test Cases",
        type="primary",
        key="generate_issue_btn",
        disabled=not fetched_issue,
    )


def _generate(
    requirement_text: str,
    screenshots: list[dict],
    screenshot_error: str = "",
    source: dict | None = None,
) -> None:
    """One AI call for one requirement, pasted or from an issue (`source`: its id and link)."""
    if not requirement_text.strip():
        st.warning("Please enter a requirement first.")
        st.stop()

    if len(requirement_text) > MAX_REQUIREMENT_CHARS:
        st.error(
            f"Requirement is too long ({len(requirement_text):,} characters, limit "
            f"{MAX_REQUIREMENT_CHARS:,}). Split it into smaller parts, or save it as a file "
            "and use **Upload a file**, which generates each section separately."
        )
        st.stop()

    if screenshot_error:
        st.warning("Fix or remove the screenshots first (see the message above).")
        st.stop()

    client = _new_client()
    if client is None:
        st.stop()

    system_prompt = build_system_prompt(config)
    prompt_warning = estimate_prompt_size_warning(system_prompt)
    if prompt_warning:
        st.warning(prompt_warning)

    start_time = time.time()
    with st.status("AI is analyzing the requirement and generating test cases...", expanded=False) as status:
        try:
            # Screenshots only when there are some: the call stays plain text without them.
            image_args = {"images": screenshots} if screenshots else {}
            result = client.generate_test_cases(system_prompt, requirement_text, **image_args)
        except ValueError as e:
            status.update(label="Generation failed", state="error", expanded=True)
            st.error(f"Error calling the AI: {e}")
            st.stop()
        elapsed = time.time() - start_time
        status.update(label=f"Done in {elapsed:.1f}s", state="complete")

    st.session_state.pop("section_batch", None)
    if source:
        result = {**result, "requirement_source": dict(source)}
    _store_result(
        result,
        config,
        requirement_text,
        requirement_text.strip()[:200],
        kind=KIND_ISSUE if source else KIND_PASTED,
    )


if generate_btn:
    _generate(requirement_text, screenshots, screenshot_error)

if generate_issue_btn and st.session_state.get("fetched_issue"):
    issue = st.session_state["fetched_issue"]
    _generate(
        st.session_state.get("issue_requirement_text", ""),
        [],
        source={key: issue[key] for key in ("tracker", "id", "url", "title")},
    )

# ---------- Display results ----------
if "last_result" in st.session_state:
    result = st.session_state["last_result"]
    test_cases = result.get("test_cases", [])
    requirement_source = result.get("requirement_source")
    if requirement_source:
        st.markdown(
            f"📌 Requirement from **[{requirement_source['id']}]({requirement_source['url']})**"
        )

    if not test_cases:
        st.warning("The AI did not generate any test cases — the requirement may be missing information.")
    else:
        st.subheader("✏️ Edit test cases")
        st.caption("You can edit cells directly, add or delete rows before downloading the Excel file.")

        df = pd.DataFrame(records_for_editor(test_cases))
        needs_review = result.get("needs_review") or {}
        if needs_review:
            # Shown, not edited: the marks follow their test id (Clear them below).
            df["needs_review"] = [
                needs_review.get(str(case.get("test_id") or "").strip(), "") for case in test_cases
            ]
        edited_df = st.data_editor(
            df,
            key="test_case_editor",
            width="stretch",
            hide_index=True,
            num_rows="dynamic",
            column_config={
                "priority": st.column_config.SelectboxColumn(
                    "Priority", options=["High", "Medium", "Low"], required=True
                ),
                "type": st.column_config.SelectboxColumn(
                    "Type",
                    options=[
                        "Positive", "Negative", "Edge case", "UI/UX",
                        "Compatibility", "Performance", "Security",
                    ],
                    required=True,
                ),
                "platform": st.column_config.SelectboxColumn(
                    "Platform", options=PLATFORM_OPTIONS, required=True
                ),
                "needs_review": st.column_config.TextColumn(
                    "Needs review",
                    disabled=True,
                    help="Marked when a requirement change touched a criterion this case covers.",
                ),
                "covers": st.column_config.TextColumn(
                    "Covers",
                    help="The acceptance criteria this test case verifies, separated by commas "
                    "(for example AC-1, AC-3).",
                ),
            },
        )
        edited_test_cases = normalize_edited_records(edited_df.to_dict("records"))
        edited_result = build_edited_result(result, edited_test_cases)
        summary = edited_result["summary"]

        st.success(f"Current dataset has {len(edited_test_cases)} test cases.")

        with st.expander("View stats by type", expanded=True):
            st.metric("Total test cases", summary.get("total", len(test_cases)))
            for k, v in summary.get("by_type", {}).items():
                if v:
                    st.write(f"**{k}**: {v}")

        trace = build_traceability(edited_result)
        if trace["criteria"]:
            uncovered = [row["id"] for row in trace["criteria"] if not row["test_ids"]]
            unknown = [row["id"] for row in trace["criteria"] if not row["listed"]]
            label = f"Traceability: {len(trace['criteria']) - len(uncovered)} of "                 f"{len(trace['criteria'])} acceptance criteria covered"
            with st.expander(label, expanded=bool(uncovered)):
                if uncovered:
                    st.warning("No test case covers: " + ", ".join(uncovered))
                if unknown:
                    st.caption(
                        "Cited by a test case but not in the criteria list: " + ", ".join(unknown)
                    )
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Criterion": row["id"],
                                "Description": row["text"],
                                "Test IDs": ", ".join(row["test_ids"]),
                            }
                            for row in trace["criteria"]
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )

        incomplete_rows = find_incomplete_rows(edited_test_cases)
        if incomplete_rows:
            st.error(
                "Cannot export yet: the following rows are missing required data: "
                + ", ".join(map(str, incomplete_rows))
            )

        excel_bytes = export_to_excel(edited_result)
        export_project_name = st.session_state.get("last_project_name", "project")
        export_disabled = bool(incomplete_rows) or not edited_test_cases
        export_file_stem = f"testcases_{export_project_name.replace(' ', '_')}"
        excel_column, gherkin_column, tool_column = st.columns(3)
        excel_column.download_button(
            "⬇️ Download Excel",
            data=excel_bytes,
            file_name=f"{export_file_stem}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            disabled=export_disabled,
        )
        gherkin_column.download_button(
            "⬇️ Download Gherkin (.feature)",
            data=export_to_gherkin(edited_result, feature_name=export_project_name),
            file_name=f"{export_file_stem}.feature",
            mime="text/plain",
            disabled=export_disabled,
            help="One Scenario per test case: precondition as Given, steps as When, "
            "expected result as Then. Tagged with test id, module, priority, type, platform "
            "and the acceptance criteria it covers.",
        )
        render_tm_export(
            tool_column, edited_result, export_file_stem, export_disabled, key="export"
        )

        _render_revision(result, edited_test_cases)
        _render_data_sets(result, edited_test_cases)
        _render_requirement_change(result, edited_test_cases)

    summary = result.get("summary", {})
    open_questions = summary.get("open_questions", [])
    if open_questions:
        st.divider()
        st.subheader("❓ Needs confirmation from BA/Dev")
        for q in open_questions:
            st.markdown(f"- {q}")

    usage = result.get("usage", {})
    if usage:
        st.divider()
        st.subheader("📊 Token usage & estimated cost")
        usage_cols = st.columns(5)
        usage_cols[0].metric("New input", f"{usage.get('input_tokens', 0):,}")
        usage_cols[1].metric("Output", f"{usage.get('output_tokens', 0):,}")
        usage_cols[2].metric(
            "Cache write", f"{usage.get('cache_creation_input_tokens', 0):,}"
        )
        usage_cols[3].metric(
            "Cache hit", f"{usage.get('cache_read_input_tokens', 0):,}"
        )
        estimated_cost = usage.get("estimated_cost_usd")
        usage_cols[4].metric(
            "Estimated (USD)",
            f"${estimated_cost:.6f}" if estimated_cost is not None else "N/A",
        )
        if usage.get("provider", "anthropic") != "anthropic":
            # Prices are only kept for Claude; another provider's bill is its own to read.
            st.caption(
                f"Model: {usage.get('model', 'N/A')}. Cost is not estimated for this provider; "
                "see its own pricing."
            )
        else:
            st.caption(
                f"Model: {usage.get('model', 'N/A')}. Cost is an estimate based on "
                "Claude API pricing and may differ from your actual invoice."
            )
            if estimated_cost is None:
                st.caption(
                    f"⚠️ No pricing found for model `{usage.get('model', 'N/A')}` in "
                    "`MODEL_PRICING` (core/ai_client.py), so cost could not be estimated."
                )
