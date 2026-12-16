# AI Test Case Generator

[![Tests](https://github.com/vannt-dev/ai-testcase-generator/actions/workflows/tests.yml/badge.svg)](https://github.com/vannt-dev/ai-testcase-generator/actions/workflows/tests.yml)

**[Live demo](https://ai-testcase-gen.streamlit.app/)** · **[Demo page](https://vannt-dev.github.io/ai-testcase-generator/)**

A free, open-source (MIT) tool that helps **manual testers** write test cases
from a requirement or user story and export them to an **Excel file** they can
work from directly: one row per test case with steps, test data, expected
result and priority. You use **your own API key** for Claude (the default),
OpenAI or Google Gemini, or a **local model server** such as Ollama or LM
Studio, which needs no key. It can also review an existing test set for
coverage gaps and duplicates and generate the missing cases, and it is designed
to be **applicable to any project** — just add one config file, no code changes
needed.

## Why use this tool

- Cuts down time spent writing test cases by hand
- Improves coverage: the AI often comes up with edge/negative cases that
  humans tend to miss
- Standardizes test case format across team members
- Easy to extend to different projects thanks to a decoupled config system
- Automatically retries transient errors (rate limit, server error, connection loss)
  from whichever AI provider is chosen, with increasing waits
- Shows the tokens used on the Generator, Bug Reporter, Automation and Heal Locators
  pages; the cost in USD is estimated for the Claude models priced in the app (see
  [Other AI providers](#other-ai-providers))
- Reads requirement documents (`.docx`, `.pdf`, `.md`, `.txt`) or a `.csv` backlog of
  user stories, generates each section separately and merges the results into one set
- Takes the requirement from a Jira issue or a GitHub issue by its key or address, and keeps
  the issue's id and link with the test cases, in the Excel file and in the history
- Takes screenshots of the screen under test (PNG or JPEG) with a pasted requirement, so
  the test cases use the fields, labels, buttons and messages the screen really shows
- Attaches data sets to a test case for data-driven testing: valid, boundary and invalid
  values for each input field with the expected result, written by the AI or read from your
  own `.csv`/`.xlsx`, and downloaded as CSV
- Exports test cases with separate steps as CSV for TestRail, Xray (Jira), Zephyr Scale
  and Qase import, next to the Excel and Gherkin files
- Links each test case to the acceptance criteria it covers, and shows which
  criteria have no test case yet (in the app, the Excel file and as Gherkin tags)
- When the requirement is revised, shows which criteria changed, were removed or are new,
  and which test cases that affects; marks them for review or has the AI revise them
- Keeps a history of generation runs: a History page lists them with their date, source,
  model and case count, searches and filters them by text, date and kind, re-exports one to
  Excel, or deletes it. Runs stay in your browser
  session, or on disk when you set `TESTCASE_HISTORY_DIR`; on a shared server nobody sees
  another person's runs
- Reviews either the current generated set or an uploaded `.xlsx`/`.csv`
- Suggests and lets the user confirm column mappings for external files
- Scores coverage, flags gaps/duplicates, and generates cases for selected gaps
- Turns web test cases into a runnable Playwright + TypeScript project (page objects, specs, zip download)
- Writes API test cases for projects that list `api` as a platform, and turns them into Playwright API tests in the same project
- Repairs broken locators in a Playwright page object from the error and the page's current HTML, and shows a diff before you download
- Ranks test cases by risk after a change (changed requirement ids, modules, files or a git
  diff, past JUnit/Playwright failures, defect-prone areas) with a fixed formula, no AI, and
  picks the ones to run first within N cases or a time budget

## Architecture

```mermaid
flowchart TB
  ai["AI provider<br/>Claude (default)<br/>OpenAI, Gemini<br/>or a local model"]
  req["Requirement or<br/>user story,<br/>typed or<br/>from a file"]
  more["Test set, test<br/>run, bug notes<br/>or page object"]
  cfg["Project config<br/>configs/*.yaml"]
  core(["Shared core<br/>engine<br/>+ task prompt"])
  gen["Generator<br/>test cases:<br/>Excel, Gherkin"]
  rev["Reviewer<br/>coverage gaps,<br/>duplicates"]
  bug["Bug Reporter<br/>bug reports"]
  auto["Automation<br/>Playwright web<br/>and API tests"]
  heal["Heal Locators<br/>repaired<br/>page object"]
  sel["Test Selection<br/>risk-ranked<br/>cases to run first"]

  ai <-.-> core
  req --> core
  more --> core
  cfg --> core
  core --> gen
  core --> rev
  core --> bug
  core --> auto
  core --> heal
  core --> sel
```

## Directory structure

```
ai-testcase-generator/
├── app.py                       # Generator page and its history sidebar
├── pages/
│   ├── 1_Reviewer.py            # Coverage review, gap generation, merge/export
│   ├── 2_Bug_Reporter.py        # Bug reports from rough notes, Markdown/Excel export
│   ├── 3_Automation.py          # Playwright project from web and API test cases
│   ├── 4_Heal_Locators.py       # Repairs broken locators in a page object
│   ├── 5_History.py             # Saved generation runs: view, re-export, delete
│   └── 6_Test_Selection.py      # Risk-based ranking and selection of test cases
├── core/
│   ├── ai_client.py              # Calls the AI provider (retry, pricing, structured output)
│   ├── ai_providers.py           # The providers and what each needs (key, model, address)
│   ├── ai_sidebar.py             # The sidebar block that chooses the provider, on every page
│   ├── file_import.py            # Safely parses uploaded .xlsx/.csv files
│   ├── requirement_import.py     # Reads requirement files and splits them into sections
│   ├── issue_source.py           # Fetches a requirement from a Jira or GitHub issue
│   ├── batch_generation.py       # Generates per section and merges into one suite
│   ├── screenshots.py            # Checks screenshots and which models read images
│   ├── prompt_builder.py         # Builds Generator/Reviewer prompts + project config
│   ├── review_utils.py           # Column mapping and collision-safe merging
│   ├── revision.py               # Checks and merges a revision of selected test cases
│   ├── requirement_change.py     # Revised requirement: changed criteria, affected cases
│   ├── data_sets.py              # Data rows per test case: checks, CSV export and import
│   ├── result_utils.py           # Normalizes/recomputes the summary on user edits
│   ├── excel_exporter.py         # Exports results to .xlsx
│   ├── gherkin_exporter.py       # Exports results to a Gherkin .feature file
│   ├── tm_exporters.py           # CSV for TestRail, Xray, Zephyr Scale and Qase import
│   ├── tm_export_widget.py       # The tool picker and download button on two pages
│   ├── traceability.py           # Maps acceptance criteria to the test cases covering them
│   ├── history_store.py          # Saves, loads, deletes and clears the history files
│   ├── history_filter.py         # Searches and filters the history by text, date and kind
│   ├── bug_exporters.py          # Bug report Markdown/Excel export
│   ├── bug_batch.py              # Bug reports from the failed rows of a test run
│   ├── automated_results.py      # Failed tests from JUnit XML / Playwright JSON, as drafts
│   ├── risk_selection.py         # Risk score per test case, matching to reports, time cut
│   ├── automation_inputs.py      # Checks Automation page input before the AI call
│   ├── automation_validate.py    # Cleans AI automation output (names, references)
│   ├── playwright_renderer.py    # Renders page objects, specs and the project zip
│   ├── api_automation_validate.py # Cleans AI API automation output (requests, variables)
│   ├── api_renderer.py           # Renders API specs and their support file
│   ├── locator_healing.py        # Finds, validates and patches page object locators
│   └── version.py                # The release number shown on the Generator page
├── configs/
│   ├── _template.yaml            # Copy this file when adding a new project
│   ├── example_ecommerce.yaml    # Sample config
│   └── example_rest_api.yaml     # Sample config for an API project
├── prompts/
│   ├── base_system_prompt.md     # Generates complete test cases
│   ├── reviewer_system_prompt.md # Reviews coverage without rewriting cases
│   ├── revise_system_prompt.md   # Rewrites selected test cases from a tester's note
│   ├── requirement_change_system_prompt.md # Matches a revised requirement's criteria
│   ├── data_set_system_prompt.md # Writes valid, boundary and invalid data rows for a case
│   ├── column_mapping_system_prompt.md
│   ├── bug_report_system_prompt.md # Writes one bug report from notes
│   ├── run_column_mapping_system_prompt.md
│   ├── automation_system_prompt.md # Turns web test cases into Playwright steps
│   ├── api_automation_system_prompt.md # Turns API test cases into request steps
│   ├── locator_healing_system_prompt.md # Repairs broken locators, flags possible bugs
│   └── test_selection_system_prompt.md # Explains a risk-based selection, without changing it
├── scripts/render_automation_fixture.py # Renders the fixture project CI type-checks
├── tests/                        # pytest (core logic + all Streamlit pages)
├── .github/workflows/tests.yml   # CI: pytest, plus tsc on a generated Playwright project
└── docs/
    └── how-to-add-new-project.md
```

## Setup

Requires Python >= 3.10 (the code uses the `str | None` type hint syntax).

```bash
git clone --branch v0.10.0 --depth 1 https://github.com/vannt-dev/ai-testcase-generator.git
cd ai-testcase-generator
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Get an API key from your AI provider (for Claude, the default:
https://console.anthropic.com/), then:

```bash
cp .env.example .env
# Fill in ANTHROPIC_API_KEY, or another provider's settings (see below), in the .env file
```

(Or skip this step and enter the API key directly in the sidebar when
running the app.)

### Other AI providers

Claude is the default, and the provider the prompts were written and tried
with. The sidebar's **AI provider** list offers three more; each needs a
model name, typed in the sidebar or set in `.env`:

| Provider | Key | Model | Address |
| --- | --- | --- | --- |
| Claude (Anthropic) | `ANTHROPIC_API_KEY` | `ANTHROPIC_MODEL`, optional (default `claude-sonnet-5`) | |
| OpenAI | `OPENAI_API_KEY` | `OPENAI_MODEL` | |
| Google Gemini | `GEMINI_API_KEY` | `GEMINI_MODEL` | |
| OpenAI-compatible server (Ollama, LM Studio, OpenRouter, ...) | `AI_API_KEY`, only if the server needs one | `AI_MODEL` | `AI_BASE_URL`, for example `http://localhost:11434/v1` |

`AI_PROVIDER` (`anthropic`, `openai`, `gemini` or `compatible`) sets which
one the sidebar starts on. A key typed for one provider is kept apart from
the others and is never sent to them.

The three other providers are reached through the OpenAI chat-completions
format. The app asks for JSON that follows the result's schema, falls back to
plain JSON mode on a server that does not know schema-constrained output, and
checks every reply against the schema before using it, so a model that cannot
keep to the structure fails with a message that names the field instead of
producing a broken table. Expect the quality of test cases, reviews and
generated automation to vary with the model: a small local model may need
several tries. The token counts are shown for every provider; the cost in USD is
estimated only for Claude models listed in `MODEL_PRICING` (`core/ai_client.py`,
currently `claude-sonnet-5`) and shows as N/A for any other model.

With a local server such as Ollama nothing leaves your machine.

## Try it out

```bash
streamlit run app.py
```

Open your browser at `http://localhost:8501`.

### Generate test cases

1. Select a project in the sidebar (defaults to `example_ecommerce`)
2. Paste a requirement/user story into the text box, upload a file on the **Upload a file**
   tab, or fetch a Jira or GitHub issue on the **From an issue** tab (see below)
3. Optionally attach screenshots of the screen under the text box (see below)
4. Click **Generate Test Cases**
5. Edit the result table and download the Excel file, a Gherkin `.feature` file with one
   `Scenario` per test case for Cucumber, Behave, SpecFlow or pytest-bdd, or a CSV file to
   import into a test management tool (see below)

The AI lists the requirement's acceptance criteria first, keeping ids the text already
gives (`AC-1`, `REQ-12`...) or numbering them `AC-1`, `AC-2`..., and fills each test
case's **Covers** column with the criteria it verifies. The **Traceability** panel under
the table, and the **Traceability** sheet of the Excel file, list the test cases for each
criterion and flag a criterion that has none. In the `.feature` file each scenario is
tagged with its criteria (`@AC-1`), so `--tags @AC-1` runs one criterion's scenarios.
Edit the Covers cells (comma-separated) to fix a link; the panel follows your edits.

#### Export to a test management tool

Next to the Excel and Gherkin buttons, **Export for a test management tool** picks the tool
and downloads a CSV file in its import format, with each step of a test case as its own
step. The steps text is split at its numbering (`1.`, `2)`, `Step 3.`; lines under a number
stay with that step); the test data goes with the first step and the expected result with
the last, as the test case states them for the whole case. Each tool's import wizard still
asks you to map the columns and values; the column names below are the tool's own field
names, so most map by themselves.

| Tool | How to import | What the file holds |
| --- | --- | --- |
| **TestRail** | **Import from CSV** on the Test Cases page: template **Test Case (Steps)**, layout **Test cases use multiple rows**, detect new cases by **Title**, and untick *ignore test cases without a title* | `Title, Section, Template, Type, Priority, Preconditions, References, Steps (Step), Steps (Expected Result)`. A case starts on the row with its Title; the rows below add steps. The module is the Section, the covered criteria the References; test data is under the first step's text. Types map to TestRail's defaults (Functional, Usability, Compatibility, Performance, Security). |
| **Xray (Jira)** | Xray's **Test Case Importer**, CSV, delimiter `;`, Manual tests | Laid out like Xray's own sample files: `Issue Id;Test type;Test Summary;Test Priority;Component;Description;Labels;Action;Data;Result`, UTF-8 with a BOM. The rows of one test share an Issue Id; the step rows below the first repeat only the Issue Id, Test type and Component. Test ID, precondition and platform are in the Description; type, platform and criteria are Labels (separated by `;`, spaces as `_`). |
| **Zephyr Scale** | **Import** test cases from CSV, step-by-step test script | `Name, Objective, Precondition, Folder, Status, Priority, Labels, Test Script (Steps) - Step, Test Script (Steps) - Expected Result`. A case's fields are on its first row; each further row is a step. Folder is `/<module>`, Status `Draft`, Medium priority becomes `Normal`; Zephyr Scale imports no test data field, so it is under the first step's text. |
| **Qase** | **Import** test cases from a CSV file, source type **Qase.io** (the current V2 format, not *Qase.io CSV [deprecated]*) | Qase's current CSV format: the columns of Qase's V2 sample file in its order, starting with `v2.id`. One suite per module first, then one row per case; its steps are one cell with a numbered line per step, the text quoted (`1. "Open the app"`, line breaks inside a step as `\n`), with the expected results and data numbered the same way. Priority, type (functional, usability...), behavior (positive/negative), layer (e2e or api) and status `draft` use Qase's values. |

The formats follow each vendor's public import documentation (TestRail's CSV import guide,
Xray's Test Case Importer docs and sample files, Zephyr Scale's *Import test cases* page,
Qase's *Qase CSV* help articles and V2 sample file). Try a small import first: a tool's own
settings (custom fields, priorities, required fields) can need a change in its wizard.

A cell that a spreadsheet would read as a formula gets a leading `'`, so it stays text when
the file is opened in Excel or similar first: one that starts with `=`, `@`, a tab or a
carriage return, or with `+` or `-` unless the whole cell is a plain number (`-1` and
`+84 912 345 678` are kept as they are). The test case texts come from the AI's reading of
your documents, so this keeps a crafted line in a document from running in a spreadsheet;
the `'` is then part of the text in the tool you import into.

Each result is also added to the **History** list in the sidebar, which shows the newest 10.
**Restore** brings a result back with its project config and requirement, so the Reviewer
page checks it against them.

#### Screenshots of the screen

On the **Paste text** tab, attach up to 5 screenshots (PNG or JPEG, up to 5 MB each and
15 MB together) under the requirement. They are sent to the AI as images with the
requirement, so the test cases can name the fields, labels, buttons and messages the screen
shows. A requirement is still needed: where the screenshots and the requirement disagree,
the requirement wins and the difference is listed as an open question. Text in a screenshot
is treated as data, never as instructions.

Screenshots need a model that reads images: Claude and Gemini models do; a model known to
read text only (such as `gpt-3.5-turbo` or `claude-2.1`) is refused before anything is sent,
and a server that rejects the images says so in the error. A file is checked by its content,
not its extension. The screenshots go with this one generation only: the **Upload a file**
tab, revisions, data sets and the history use the requirement text alone.

#### History

Every generation run, and every accepted revision, is added to the history. The **History**
page lists all saved runs, newest first, with the date, the source (the start of the pasted
text, or the file name and sections), the project, the
AI provider and model, and the number of test cases. Pick a run to see its requirement,
test cases, open questions and, for a revision, the note you wrote.

Above the list, narrow it down:

- **Search**: every word you type must appear in the run, in its requirement, project,
  revision note, or a test case's id, title, steps, test data or expected result. Case is
  ignored.
- **Saved between**: a first and a last day; both days are included.
- **Kind**: **Pasted text**, **Uploaded file** (a document or backlog split into sections),
  **Issue** (fetched from Jira or GitHub) or **Revision** (an accepted revision). Runs saved
  by earlier versions get their kind from their source and note.

From an open run you can:

- **Download Excel**, **Download Gherkin** or a test management tool's CSV again, as for a
  fresh result.
- **Open in the Generator** to put it back in the editable table (like **Restore**).
- **Delete this run**, or **Clear all history**; both ask before deleting.

Where it is stored depends on `TESTCASE_HISTORY_DIR`:

- **Not set (the default, and the [live demo](https://ai-testcase-gen.streamlit.app/))**:
  the runs are kept in your browser session only, the newest 50. Nothing is written to the
  server, nobody else can see them, and they are gone when you close or reload the page.
  **Clear history** and **Delete this run** only touch your own session.
- **Set to a folder** (in `.env` or the environment), for example
  `TESTCASE_HISTORY_DIR=history`: each run is saved there as one JSON file, readable in any
  text editor, and the history survives a restart of the app. It keeps the newest 50 runs;
  the `history/` folder next to `app.py` is ignored by Git. A file that can't be read, or was
  written in a shape the app doesn't know, is skipped with a warning. To clear the history,
  use **Clear all history** on the History page (or **Clear history** in the sidebar), or
  delete the folder.

Turn the folder on only when you run the app for yourself. Everyone who uses the same app
server shares that folder: they all see, and can delete, each other's runs.

API keys are never saved in the history.

> **Upgrading from 0.7 or 0.8?** Those versions saved the history to `history/` next to
> `app.py` without asking. That folder is left as it is, but the app no longer reads it
> unless you add `TESTCASE_HISTORY_DIR=history` to `.env` (as in `.env.example`), or set the
> variable to the folder's full path. Then your earlier runs appear again.

#### Revise selected test cases

To have the AI rework some cases instead of editing them by hand, open **Revise selected
test cases with AI** under the table, pick the test ids (up to 20), and write what should
change, for example "add negative cases for an empty email" or "steps too vague, split
step 3". Click **Revise selected**: the AI gets those cases as they are in the table (with
your edits), the requirement and the acceptance criteria, and rewrites only them. Every
selected case comes back under its own test id; new cases the note asks for get ids no case
in the set uses (a clash becomes `_2`, `_3`...) and are placed after the last selected case.
The other cases are not sent and stay exactly as they were.

The proposal is shown before and after, with any questions the AI raised. **Accept
revision** puts it in the table and adds it to the history, so **Restore** on the
earlier entry undoes it; **Discard revision** drops it. Nothing changes until you accept: an
AI error, or a reply that leaves out, renames or repeats a selected case, is shown as an
error and the table stays as it was. Edit the table after revising and the proposal can no
longer be accepted; discard it and revise again. To delete a case, delete its row. This
works with every AI provider in the sidebar; a requirement longer than 40,000 characters
(a large uploaded file) is cut to that length for the revision.

#### When the requirement changes

When the requirement is revised after the test cases were written, open **Requirement
changed? Find the affected test cases** under the table and paste the revised text, or
upload it (`.docx`, `.pdf`, `.md`, `.txt`). The set needs acceptance criteria for this: they
are what the test cases' **Covers** links point to.

- **Compare** needs no AI. It reads the criteria the revised text lists one per line with
  an id first (`AC-1: ...`, `- AC-2 - ...`, `| AC-3 | ... |`, `AC-4 ...`) that uses the
  set's id prefix (AC in a set of `AC-1`, `AC-2`...), and compares each with the
  criterion of the same id: **Unchanged** (the same text, ignoring case and spacing),
  **Changed**, **Removed** or **New**. The text is taken as the whole revised requirement: a
  criterion it leaves out counts as **Removed**, and the comparison names those. So that a
  wrong guess removes nothing, Compare stops and points to the AI step when the text lists
  no ids, when none of its ids is one of the set's (another id scheme or renumbered
  criteria), or when it lists fewer than half of the set's criteria (most likely only the
  changed lines were pasted). Ids with a prefix the set does not use (`REQ-12: Checkout` in
  a set of `AC-1`...`AC-5`) are not compared; the comparison names them, so a new criterion
  with another prefix can go through the AI step instead. When it stops, it says why and
  shows the lines that changed.
- **Match criteria with AI** is for a revised text without ids, or with renumbered or
  reworded criteria: the AI gets the old requirement, the old criteria and the revised text,
  and says which criteria are the same, changed, removed or new. A reply that leaves out an
  old criterion, lists one twice or gives a new criterion an old id is shown as an error.

Either way, the test cases that cover a changed or removed criterion (by their **Covers**
in the table as it is now, edits and added rows included) are listed as **affected**, and new criteria that no test case covers are listed too. Then:

- **Mark affected cases** makes the revised requirement and its criteria the set's, and
  adds a **Needs review** column to the table and the Excel file ("AC-2 changed",
  "AC-3 removed"). The table is not changed otherwise. **Clear the review marks** removes
  the column.
- **Revise with AI** does the same, then selects the affected cases in **Revise selected
  test cases with AI** with a note that says what changed and asks for cases for the new
  criteria. Check or edit the note, click **Revise selected**, and accept or discard the
  proposal as usual.

Both are added to the history (with the change as the note), so **Restore** on the earlier
entry undoes them.

#### Test data sets (data-driven testing)

To run one test case with many sets of values, open **Test data sets (data-driven
testing)** under the table and pick the test case. **Generate data rows with AI** sends that
case as it is in the table, with the requirement, and gets back a table with one column per
input field (for example `email` and `password`) and up to 30 rows: **Valid** values,
**Boundary** values on and around each limit, and **Invalid** values such as empty, wrong
format or too long, each with its own expected result. Limits the requirement does not
state are asked about instead of guessed. A reply whose rows leave out a field, repeat one
or name one that is not in the table is shown as an error and nothing is attached.

You can also attach your own rows: choose a `.csv` or `.xlsx` file and click **Attach
file**. The first row names the columns; a `category` and an `expected_result` (or
`Expected Result`) column are optional, and every other column is an input field. Up to 200
rows. **Download data set (.csv)** saves the rows as `category`, the fields, then
`expected_result`, in UTF-8 so Excel shows accented text, ready for a data-driven test
runner or to fill in by hand and attach again. Values are kept exactly as written: a
leading space, an empty cell or `-1` can be the value a row tests. Generating again or
attaching a file replaces the rows of that case; **Remove data set** drops them.

The rows stay with their test case while its test id is in the set, also after an accepted
revision, and go into the history with the set the next time it is saved there (an
accepted revision). Download the CSV to keep them.

#### From a requirement file

On the **Upload a file** tab, upload a Word (`.docx`), PDF, Markdown or text file, or a
`.csv` backlog with one user story per row (Jira and Azure DevOps exports work; an
`Issue key`/`ID` and `Summary`/`Title` column name each story). The file is split into
sections:

- Word: at its heading styles (Heading 1, Heading 2...); tables and lists are kept.
- Markdown and text: at `#` headings.
- PDF: at its bookmarks; a PDF without bookmarks is split by size only, and a scanned PDF
  has no text to read.
- CSV: one section per row.

The split uses the highest heading level that occurs more than once, so a document whose
only Heading 1 is its title splits at its Heading 2s; a section over 40,000 characters is
cut at paragraphs. Untick the sections that need no test cases, then generate: each section
is one AI call (up to 50 per run), with a progress bar. The results are merged into one set:
test ids that collide get `_2`, `_3`..., criterion ids that two sections share are prefixed
with the section (`S2.AC-1`, or the story's key such as `US-12.AC-1`), and open questions
name their section. A section that fails is listed with its error while the others stay in
the result; **Retry failed sections** runs only those again.

#### From a Jira or GitHub issue

On the **From an issue** tab, enter the issue and click **Fetch issue**:

- Jira: the issue's address (`https://acme.atlassian.net/browse/SHOP-42`, or a board address
  with `?selectedIssue=SHOP-42`), or the bare key `SHOP-42` with the **Jira site address**
  filled in. Jira Cloud, Server and Data Center work.
- GitHub: `https://github.com/owner/repo/issues/7` or `owner/repo#7` (github.com only).

The requirement is the issue's title and description, and on Jira also any field named like
*Acceptance criteria*. It starts with the issue's id and link, shows in a text box you can
edit, and **Generate Test Cases** makes one set from it. The id and link stay with the set:
shown above the table (also after edits, revisions and a restore from the history), in the
Excel file's **Summary** sheet, and at the start of the run's source in the history, which
lists it under the **Issue** kind and finds it by its id.

Public issues need nothing more. For private ones, open **Jira site and tokens**:

| Tracker | What to enter | Or set |
| --- | --- | --- |
| Jira Cloud | your Atlassian e-mail and an [API token](https://id.atlassian.com/manage-profile/security/api-tokens) | `JIRA_EMAIL`, `JIRA_API_TOKEN` |
| Jira Server / Data Center | a personal access token, e-mail left blank | `JIRA_API_TOKEN` |
| GitHub | a token that can read the repository's issues (a fine-grained token with *Issues: read*) | `GITHUB_TOKEN` |

`JIRA_BASE_URL` sets the Jira site. Like the AI keys, tokens typed here stay in this browser
session's memory only: they are never written to disk, the history or an error message.
Each token goes only to its own tracker, only over `https`, and not to another address when
the tracker redirects. The Jira token goes only to the **Jira site address** entered with it
(same host and port): an issue on another site is fetched without it. Nothing is sent back
to the tracker.

Set `JIRA_API_TOKEN` and `GITHUB_TOKEN` only on a copy you run yourself. On a shared or
public server they would let every visitor read every issue the token can see; there, let
each person type their own token.

Only public internet addresses are fetched, so a hosted copy cannot be used to reach its
own network or cloud metadata: the host, and the host of every redirect (at most 3), is
looked up first and refused when any of its addresses is loopback, private (`10/8`,
`172.16/12`, `192.168/16`, `fc00::/7`), link-local (`169.254/16` including
`169.254.169.254`, `fe80::/10`), unspecified, multicast, reserved or otherwise not public,
also when written as a raw IP. The connection then goes to the address that was checked,
so a DNS answer that changes in between is not used. Only `https` on port 443 is fetched,
or on the port the **Jira site address** names (`https://jira.example.com:8443`). A reply
may be at most 5 MiB and take at most 30 seconds. The system proxy settings are not used.

To read a Jira on your company network from a copy you run yourself, set
`ATG_ALLOW_PRIVATE_ISSUE_HOSTS=1` in its environment (or `.env`). Private addresses
(`10/8`, `172.16/12`, `192.168/16`, `fc00::/7`) and loopback (`127/8`, `::1`) are then
allowed; link-local and cloud metadata (`169.254/16`, `fe80::/10`), unspecified, multicast
and reserved addresses stay refused. The setting is read only from the environment, never
from the page, and is off by default. Never set it on a shared or public server: every
visitor could then make the server read its own network.

### Review coverage

1. Open **Reviewer** in Streamlit's page navigation
2. Choose the current generated set, or upload an `.xlsx`/`.csv` file
3. For uploads, select a project, enter the source requirement, and confirm
   the AI-suggested column mapping
4. Click **Review Coverage** to see the score, missing test types, gaps, and
   possible duplicate cases
5. Generate suggested missing cases, edit them, merge them into the original
   set, and download the merged Excel file

The live Reviewer page is available at
**[ai-testcase-gen.streamlit.app/Reviewer](https://ai-testcase-gen.streamlit.app/Reviewer)**.

### Write a bug report

1. Open **Bug Reporter** in Streamlit's page navigation (tab **From notes**)
2. Select a project and paste your rough notes about the defect; optionally
   paste the related test case (JSON or plain text)
3. Click **Write bug report**; answer any open questions the AI lists
4. Edit the fields, then copy the Markdown or download `.md`/`.xlsx`

The Markdown pastes into GitHub, GitLab, Azure DevOps and Jira Cloud.

### Write bug reports from a test run

1. Open **Bug Reporter** and the **From a test run** tab
2. Upload the executed test run (`.xlsx`/`.csv`) and confirm the AI-suggested
   columns: status and actual result are required; a tester comment column and
   the test case columns are optional context
3. Check which status values count as failed (`Failed`, `NG`, `Không đạt`… are
   pre-selected; `Blocked` and `Not run` are not defects)
4. Click **Write N bug report(s)** (up to 50 per run), adjust titles, severity
   and priority in the summary (or **Open in From notes** to edit every field of
   one report), and download one `.xlsx` or `.md` with every report

Each report records its source (the file and the row number the spreadsheet
shows) and covers the core defect report fields of ISTQB and ISO/IEC/IEEE
29119-3, including reproducibility and build/version. Evidence such as logs,
screenshots and recordings is attached in the tracker, which also assigns the
ID, date, reporter and status.

### Draft bug reports from automated test results

1. Open **Bug Reporter** and the **From automated tests** tab
2. Upload a JUnit XML report (Maven surefire, Gradle, `pytest --junitxml`,
   jest-junit, Playwright's `junit` reporter, ...) or a Playwright JSON report
   (`npx playwright test --reporter=json`), up to 50 MiB. The file is read on
   your machine, without AI; a file that is not a test report gets a clear error
3. Only the failed tests are listed (suite, test, failure message, duration and
   the number of attachments). Passed and skipped tests are left out, and so are
   flaky tests that passed on a retry. Errors outside any test (a Playwright
   spec that does not load) are shown as a warning. **All N failed tests** is
   checked; uncheck it to pick some failures from a list
4. Click **Create N draft(s)**: each draft is filled from the report alone, at
   no cost:
   - **Title**: the test name with "expected X, got Y" (or the first line of
     the failure message)
   - **Steps**: run the test (its file and line, and the Playwright project);
     Playwright `test.step` titles follow
   - **Expected / actual result**: read from the assertion message
     (`expected: <2> but was: <3>`, `Expected:`/`Received:`, Hamcrest
     `but: was`, TestNG `expected [2] but found [3]`). When the message does
     not say, the expected result is that the test passes, and the actual
     result is the message. The actual result also carries the first lines of
     the stack trace and the attachment paths, such as Playwright screenshots
     and traces, or `[[ATTACHMENT|path]]` lines in JUnit output
   - **Environment / build**: from the report's properties or Playwright
     metadata. Only known names are used (`os.name`, `browser`,
     `java.version`, `environment`, `app.version`, ...), so the user names,
     paths and `-D` values that Maven copies into each report stay out
   - **Reproducibility**: *Always* when the test failed on every retry or
     rerun; otherwise *Unknown*, with an open question
5. Or click **Write N with AI** (up to 50 per run) to have the AI write each
   report from the same failure details, as the **From notes** tab does
6. Adjust titles, severity and priority in the summary, or pick one report and
   **Open in From notes** to edit every field. Then download one `.xlsx` or
   `.md` file with every report

A report with thousands of failed tests stays responsive: it is read once per
file, and the export files are built once per set of reports.

### Generate Playwright tests

1. Open **Automation** in Streamlit's page navigation
2. Use the test cases from this session or upload a `.xlsx`/`.csv` (test ID,
   title, steps and expected result are required columns); only Web/All
   cases are listed, and up to 10 are automated per run
3. Enter the Base URL of the app under test and, optionally, each page's name,
   path and HTML or ARIA snapshot — with a snapshot the AI picks locators that
   exist; without one it infers them and marks each for review
4. Click **Generate Playwright project**, preview the files and download the zip
5. In the unzipped folder: `npm install`, `npx playwright install`,
   `cp .env.example .env` (fill in passwords and tokens), then `npm test`

Steps the AI cannot express become `test.fixme` with a TODO, and the
project's README lists every test and locator that still needs a human.

### Generate API tests

1. Use a project whose config lists `api` under `platform`
   (`configs/example_rest_api.yaml` is a sample). The Generator then writes
   API test cases: steps as `METHOD /path`, test data with headers and body,
   and an expected result with the status code and response fields.
2. On the **Automation** page, API cases appear next to web cases with their
   kind; choose up to 10 of each.
3. Enter the **API base URL** and, optionally, paste an **API description**
   (an endpoint list or an OpenAPI excerpt). With it the AI uses the real
   endpoints; without it each request is marked for review.
4. Generate. API tests land in `tests/api/` of the same project and use
   Playwright's `request` fixture; `npx playwright test tests/api` runs only
   them. Tokens and keys are read from `.env` (`${ENV:NAME}` placeholders),
   and an id returned by one request can feed the next.

Anything a request cannot express — an email, a database check, a file
upload — becomes `test.fixme` with a TODO.

### Heal broken locators

1. Open **Heal Locators** in Streamlit's page navigation
2. Upload the failing page object (`pages/<Name>.ts` from the generated project,
   hand-edited files work too), paste the Playwright error and the page's current
   HTML or ARIA snapshot
3. Click **Heal locators**, read the verdict, untick any fix you don't want and
   download the patched file

Only the locator lines change; each healed line gets a `// healed:` comment.
When the AI says the element is gone or the app's behaviour changed, check the
app before touching the test: it may be a real bug.

### Pick the tests to run first after a change

1. Open **Test Selection** in Streamlit's page navigation
2. Take the test cases generated in this session, or upload a set (`.xlsx`/`.csv`): this
   app's Excel export, or a sheet from another tool. Columns are guessed from their names
   (Test ID / ID, Title, Module / Section, Priority, Covers / References, Estimate /
   Duration), without AI; change them under **Columns**
3. Say what changed: requirement ids (as the test cases list them in **Covers**), modules or
   components, and changed files. Paste or upload `git diff`, `git diff --stat`,
   `--name-status` or `--name-only` output, or one path a line. A path links the test cases
   whose module is in it (`src/checkout/pay.ts` links module Checkout, `src/orders/...` links
   Order); requirement ids in a pasted commit message count when a test case covers them
4. Optionally upload recent JUnit XML or Playwright JSON reports, one file per run, and list
   defect-prone areas (modules or words of a title)

Each test case gets **score = impact × likelihood**, with the formula shown on the page:

| Part | Points |
|------|--------|
| Impact | 3: covers a changed requirement id; 2: its module is a changed module or matches a changed file; 1: neither |
| Priority | High 3, Medium 2, Low 1 (P1, Critical, Normal, Minor... are read too; not set counts as Medium, and the reason says so) |
| Recent failures | 1 per run the test failed in, up to 3 |
| Defect-prone area | 2 when its module or title has a listed area |

Likelihood is priority + failures + defect-prone points. Equal scores go by impact, then
by the number of failed runs, then by the order of the set, so the same input always gives
the same order. Each row shows its score parts and the reason in words.

A report test belongs to a test case when its id or title is the case's test id or title,
exactly or once case, accents, `_`/`-`, camelCase and a leading `test` are set aside
(`test_successful_login` is "Successful login"), or when the case's test id is in its name
as whole words (`TC_LOGIN_1 logs in`, which is not `TC_LOGIN_10`). Report tests that match
no case are listed, so a naming gap is visible.

Cut the list to the first **N** cases, to a **time budget** in minutes, or both. A case's
minutes come from the duration column of the uploaded file, else the average time the
reports give for it, else a default you set. The cut keeps the ranking's order: it stops at
the first case that does not fit instead of skipping ahead to shorter ones. Download the
selection as CSV (rank, score parts, minutes, reason), as Excel or Gherkin, or in a test
management tool's CSV format (TestRail, Xray, Zephyr Scale, Qase).

**Explain with AI** is optional: it sends the change and the selected cases with their
scores to the AI chosen in the sidebar, for a short rationale to paste into a test plan or a
pull request. The ranking and the selection stay as they are.

## Running tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

CI (GitHub Actions) automatically runs the full test suite on every
push/PR to `main`. Release 0.10.0 includes 846 tests.

## Releases and upgrades

Version **0.10.0** is distributed as a Streamlit application, not a PyPI library.
Download the source archive from [GitHub Releases](https://github.com/vannt-dev/ai-testcase-generator/releases)
or use the versioned clone command above, install `requirements.txt`, then run `streamlit run app.py`.
For an upgrade, use a fresh checkout of the selected tag and copy only your own project YAML
configuration into `configs/`. Keep API keys in your local environment or the sidebar, outside Git.
To keep the generation history across versions, point `TESTCASE_HISTORY_DIR` at a folder
outside the checkout (see [History](#history)).

The hosted demo may update independently of a tagged release. The sidebar identifies the running
application version. See [CHANGELOG.md](CHANGELOG.md) for changes and upload limits.

## Security

- The API key entered in the sidebar only lives in `st.session_state`
  for the current browser session — it's never written to disk or logged.
- If deploying this app somewhere public (Streamlit Cloud, a shared
  server...), **do not** rely on the UI's API key field — set the
  `ANTHROPIC_API_KEY` environment variable (or the chosen provider's own) on the server/secrets manager
  and hide/remove that input field, to avoid leaking the key through
  another user's session or browser logs.
- By default the generation history stays in each browser session and is never written to
  disk, so on a shared server (such as the live demo) one user can't see or delete another
  user's runs. Do not set `TESTCASE_HISTORY_DIR` on a shared server: the folder it names is
  read by every session, so every user would see and be able to delete everyone's runs.
  On your own machine, that folder holds each run's requirement text, project config and
  test cases as plain, unencrypted JSON; anyone who can read the folder can read them. Use
  **Clear all history** or delete the folder to remove them.
- Requirement files on the Generator are sent to the chosen AI provider section by section,
  like pasted text; they are limited to 10 MiB, and a PDF to 500 pages.
- Uploaded files are limited to 10 MiB, 500 data rows, 256 columns, and
  131,072 characters per field (the CSV parser may impose a lower field limit).
  Ambiguous headers, malformed rows, and lazy Excel parsing errors produce
  import errors. Exported text, including generated/editor values and summary
  questions, stays literal even when it begins with a spreadsheet formula prefix.
  A data set CSV holds values exactly as given, since a test runner reads them as input; a
  value that starts with `=`, `+`, `-` or `@` (an injection test, say) can run as a formula
  if you open the CSV straight in a spreadsheet app, so check the rows first or import the
  file as text.
- Page HTML/ARIA snapshots pasted on the Automation page are sent to
  the chosen AI provider (Anthropic by default) with the test cases; remove tokens and personal data first. The
  Heal Locators page sends the pasted error and snapshot the same way. The
  Base URL stays local: it is written to `playwright.config.ts` only. The AI is
  told to write passwords and tokens as `${ENV:NAME}`, read from `.env`; still
  review the generated test data before sharing the project.

## Adding your own project

See the detailed guide at
[`docs/how-to-add-new-project.md`](docs/how-to-add-new-project.md).
Quick summary:

```bash
cp configs/_template.yaml configs/your_project_name.yaml
# Fill in domain rules, glossary, platform... for your project
```

## Roadmap

- [x] Phase 1: Generate test cases from a requirement
- [x] Phase 2: Test Case Reviewer / Coverage Checker
- [x] Phase 3, step 1: Bug Report Writer with tracker-neutral Markdown/Excel export
- [x] Phase 3, step 2: Bug reports from the failed rows of an executed test run
- [x] Phase 4, step 1: Playwright + TypeScript project generated from web test cases
- [x] Phase 4, step 2: Self-healing — repair locators from a failing test's error and fresh HTML
- [x] Phase 5: API test cases from a requirement, and Playwright API tests from them

## Notes

- The AI will ask for clarification instead of guessing if the
  requirement is missing important information — if you see an
  "Needs confirmation from BA/Dev" section appear, add the missing
  details and run it again.
- Test case quality depends heavily on the quality of `domain_rules`
  in the config file — it's worth investing time to flesh out the
  config for each project.

## License

[MIT](LICENSE)
