"""
Failed tests from automated test reports: JUnit XML (Maven surefire, pytest
--junitxml, jest-junit, Playwright's junit reporter, ...) and Playwright's JSON
reporter. Parsing is offline and needs no AI; passed, skipped and flaky tests
(passed on a retry) are left out of the failures, and every test is listed with
its status and time in "tests". draft_report turns one failure into a bug
report draft with the fields of the Bug Reporter.
"""
import json
import re
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

MAX_REPORT_BYTES = 50 * 1024 * 1024
MAX_MESSAGE_CHARS = 4000
MAX_VALUE_CHARS = 500
STACK_HEAD_LINES = 10
MAX_LINE_CHARS = 300
TITLE_LIMIT = 100

# Report properties copied into the draft. Surefire writes every JVM system property
# (user names, home folders, class paths, -D secrets), so only these known names are used.
ENVIRONMENT_KEYS = (
    "environment", "env", "stage", "os.name", "os.version", "os.arch", "platform", "device",
    "browser", "browser.name", "browser.version", "browsername", "browserversion", "java.version",
    "python.version", "python", "node.version", "node", "base_url", "baseurl", "base.url", "locale",
)
BUILD_KEYS = (
    "build_version", "build.version", "buildversion", "app.version", "app_version", "appversion",
    "build.number", "build_number", "buildnumber", "build", "version", "release",
)
# Playwright annotations that only steer the run; they say nothing about the defect.
RUN_ANNOTATIONS = {"skip", "fixme", "slow", "fail"}

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# A stack frame line: Java/JavaScript "at ...", Python 'File "...", line 3'.
_FRAME = re.compile(r'^[ \t]+at [^\n]+$|^[ \t]*File "[^"\n]+", line \d+', re.MULTILINE)
_ATTACHMENT = re.compile(r"\[\[ATTACHMENT\|([^\]\r\n]+)\]\]")
# JUnit 4/5 and AssertJ on one line: expected: <2> but was: <3>
_PAIR_ANGLE = re.compile(r"expected:?\s*<(?P<expected>.*?)>\s*,?\s*but\s+was:?\s*<(?P<actual>.*?)>", re.IGNORECASE | re.DOTALL)
# TestNG: expected [2] but found [3]
_PAIR_SQUARE = re.compile(r"expected\s*\[(?P<expected>.*?)\]\s*but\s+found\s*\[(?P<actual>.*?)\]", re.IGNORECASE | re.DOTALL)
# AssertJ and Hamcrest on two lines: "expected: 2" / "but was: 3", "Expected: is <2>" / "but: was <3>"
_PAIR_LINES = re.compile(
    r"^[ \t]*expected:[ \t]*(?P<expected>\S.*?)[ \t]*\r?\n[ \t]*but(?: was)?:[ \t]*(?:was )?(?P<actual>\S.*?)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
# Jest and Playwright: "Expected: 25" / "Received: 30", "Expected string: ..." / "Received string: ..."
_EXPECTED_LINE = re.compile(r"^[ \t]*Expected(?: [a-z]+)?:[ \t]*(?P<value>\S.*?)[ \t]*$", re.MULTILINE)
_RECEIVED_LINE = re.compile(r"^[ \t]*Received(?: [a-z]+)?:[ \t]*(?P<value>\S.*?)[ \t]*$", re.MULTILINE)


class ReportParseError(ValueError):
    """A test report that cannot be read, with a message for the UI."""


def parse_test_results(name: str, data: bytes) -> dict:
    """
    Read a .xml (JUnit) or .json (Playwright) report. Returns {"format", "failures", "counts",
    "run_errors", "tests"}; each failure is a dict (see _failure), run_errors are the first lines
    of errors outside any test (a spec that does not load), and tests lists every test in the
    report as {"name", "test_id", "suite", "status", "duration"} with status "passed", "failed",
    "skipped" or "flaky" (passed on a retry) and the duration in seconds (None when not given).
    Raises ReportParseError with a user-facing message.
    """
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in ("xml", "json"):
        raise ReportParseError(
            f"Unsupported file type '.{suffix}'. Upload a JUnit XML (.xml) or Playwright JSON (.json) report."
        )
    if len(data) > MAX_REPORT_BYTES:
        raise ReportParseError(f"The report is larger than the {MAX_REPORT_BYTES // (1024 * 1024)} MiB limit.")
    if not data.strip():
        raise ReportParseError("The report is empty.")
    return _parse_junit(data) if suffix == "xml" else _parse_playwright(data)


# --- text helpers ---

def _clean(text) -> str:
    text = "" if text is None else str(text)
    return _ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return _cut(line.strip(), MAX_MESSAGE_CHARS)
    return ""


def _head(text: str) -> str:
    lines = [_cut(line.rstrip(), MAX_LINE_CHARS) for line in text.splitlines() if line.strip()]
    return "\n".join(lines[:STACK_HEAD_LINES])


def _before_frames(text: str) -> str:
    """The message part of a trace: the lines before the first stack frame."""
    match = _FRAME.search(text)
    return (text[: match.start()] if match else text).strip()


def _expected_actual(text: str) -> tuple[str, str]:
    for pattern in (_PAIR_ANGLE, _PAIR_SQUARE, _PAIR_LINES):
        match = pattern.search(text)
        if match:
            return _cut(match["expected"].strip(), MAX_VALUE_CHARS), _cut(match["actual"].strip(), MAX_VALUE_CHARS)
    expected, received = _EXPECTED_LINE.search(text), _RECEIVED_LINE.search(text)
    if expected and received:
        return _cut(expected["value"], MAX_VALUE_CHARS), _cut(received["value"], MAX_VALUE_CHARS)
    return "", ""


def _pick(properties: dict, keys: tuple[str, ...]) -> list[tuple[str, str]]:
    lowered = {}
    for key, value in properties.items():
        lowered.setdefault(str(key).strip().lower(), (str(key).strip(), _cut(str(value).strip(), MAX_VALUE_CHARS)))
    return [lowered[key] for key in keys if key in lowered and lowered[key][1]]


def _environment(properties: dict, prefix: list[str] | None = None) -> str:
    parts = list(prefix or []) + [f"{key}: {value}" for key, value in _pick(properties, ENVIRONMENT_KEYS)]
    return "; ".join(parts)


def _build(properties: dict) -> str:
    found = _pick(properties, BUILD_KEYS)
    return found[0][1] if found else ""


def _duration(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def _milliseconds(value) -> float | None:
    duration = _duration(value)
    return None if duration is None else duration / 1000


def _failure(**fields) -> dict:
    failure = {
        "index": 0, "suite": "", "name": "", "test_id": "", "kind": "failure", "message": "",
        "details": "", "stack_head": "", "expected": "", "actual": "", "duration": None,
        "attachments": [], "properties": {}, "environment": "", "build_version": "", "steps": [],
        "annotations": [], "location": "", "project": "", "runs": 1,
    }
    failure.update(fields)
    return failure


# --- JUnit XML ---

def _no_dtd(*_args) -> None:
    raise ReportParseError(
        "The XML report declares a DTD (<!DOCTYPE ...>), which test reports never need; it is refused for safety."
    )


def _read_xml(data: bytes) -> Element:
    """Parse with expat directly so a DTD (and with it any entity expansion) is refused up front."""
    builder = TreeBuilder()
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = _no_dtd
    parser.EntityDeclHandler = _no_dtd
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(data, True)
    except expat.ExpatError as error:
        raise ReportParseError(
            f"The file is not valid XML (line {error.lineno}, column {error.offset + 1}): "
            f"{expat.ErrorString(error.code)}."
        ) from error
    return builder.close()


def _local(tag: str) -> str:
    return tag.rsplit(":", 1)[-1]


def _properties(element: Element) -> dict:
    found = {}
    for child in element:
        if _local(child.tag) != "properties":
            continue
        for prop in child:
            if _local(prop.tag) == "property" and prop.get("name"):
                found[prop.get("name")] = prop.get("value", prop.text or "")
    return found


def _parse_junit(data: bytes) -> dict:
    root = _read_xml(data)
    if _local(root.tag) not in ("testsuites", "testsuite"):
        raise ReportParseError(
            f"The XML file is not a JUnit report: its root element is <{root.tag}>, not <testsuites> or <testsuite>."
        )
    failures, counts, tests = [], {"total": 0, "failed": 0, "skipped": 0, "passed": 0}, []

    def walk(element: Element, suite: str, properties: dict) -> None:
        for child in element:
            tag = _local(child.tag)
            if tag == "testsuite":
                walk(child, child.get("name", "") or suite, {**properties, **_properties(child)})
            elif tag == "testcase":
                counts["total"] += 1
                failure = _junit_case(child, suite, properties)
                if failure is None:
                    skipped = any(_local(c.tag) == "skipped" for c in child)
                    counts["skipped" if skipped else "passed"] += 1
                    flaky = any(_local(c.tag) in ("flakyFailure", "flakyError") for c in child)
                    status = "skipped" if skipped else "flaky" if flaky else "passed"
                else:
                    counts["failed"] += 1
                    failure["index"] = len(failures)
                    failures.append(failure)
                    status = "failed"
                name, test_id = _junit_identity(child)
                tests.append(_test_entry(name, test_id, suite or child.get("classname", "").strip(),
                                         status, _duration(child.get("time"))))

    if _local(root.tag) == "testsuite":
        # A bare <testsuite> root (surefire): walk it as the only child of a <testsuites>.
        holder = Element("testsuites")
        holder.append(root)
        walk(holder, "", {})
    else:
        walk(root, root.get("name", ""), _properties(root))
    return {"format": "JUnit XML", "failures": failures, "counts": counts, "run_errors": [], "tests": tests}


def _test_entry(name: str, test_id: str, suite: str, status: str, duration: float | None) -> dict:
    return {"name": name, "test_id": test_id, "suite": suite, "status": status, "duration": duration}


def _junit_identity(case: Element) -> tuple[str, str]:
    """The test's name, and its id: the class name and the name (the name alone if it has both)."""
    name = case.get("name", "").strip() or "(unnamed test)"
    classname = case.get("classname", "").strip()
    return name, name if not classname or name.startswith(classname) else f"{classname}.{name}"


def _junit_case(case: Element, suite: str, suite_properties: dict) -> dict | None:
    problem = next((c for c in case if _local(c.tag) in ("failure", "error")), None)
    if problem is None:
        # flakyFailure/flakyError alone mean the test passed on a rerun.
        return None
    reruns = sum(1 for c in case if _local(c.tag) in ("rerunFailure", "rerunError"))
    message_attr = _clean(problem.get("message", ""))
    body = _clean(problem.text or "")
    details = _cut((message_attr.strip() or _before_frames(body)), MAX_MESSAGE_CHARS)
    output = "\n".join(_clean(c.text or "") for c in case if _local(c.tag) in ("system-out", "system-err"))
    attachments = list(dict.fromkeys(path.strip() for path in _ATTACHMENT.findall(output)))
    expected, actual = _expected_actual(message_attr + "\n" + body)

    name, test_id = _junit_identity(case)
    classname = case.get("classname", "").strip()
    location = case.get("file", "").strip()
    if location and case.get("line"):
        location += f":{case.get('line')}"
    return _failure(
        suite=suite or classname,
        name=name,
        test_id=test_id,
        kind=_local(problem.tag),
        message=_first_line(details),
        details=details,
        stack_head=_head(body) or _head(message_attr),
        expected=expected,
        actual=actual,
        duration=_duration(case.get("time")),
        attachments=attachments,
        properties={k: _cut(str(v), MAX_VALUE_CHARS) for k, v in _properties(case).items()},
        environment=_environment(suite_properties),
        build_version=_build(suite_properties),
        location=location,
        runs=1 + reruns,
    )


# --- Playwright JSON ---

def _parse_playwright(data: bytes) -> dict:
    try:
        report = json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError as error:
        raise ReportParseError("The JSON report is not UTF-8 text.") from error
    except json.JSONDecodeError as error:
        raise ReportParseError(
            f"The file is not valid JSON (line {error.lineno}, column {error.colno}): {error.msg}."
        ) from error
    if not isinstance(report, dict) or not isinstance(report.get("suites"), list):
        raise ReportParseError(
            "The JSON file is not a Playwright JSON report: it has no \"suites\" list. "
            "Create one with `npx playwright test --reporter=json`."
        )
    config = report.get("config") if isinstance(report.get("config"), dict) else {}
    metadata = config.get("metadata") if isinstance(config.get("metadata"), dict) else {}
    projects = {
        p.get("name", ""): p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        for p in config.get("projects", []) if isinstance(p, dict)
    }
    version = str(config.get("version", "")).strip()
    failures, tests = [], []
    counts = {"total": 0, "failed": 0, "skipped": 0, "passed": 0, "flaky": 0}

    def walk(suite: dict, file: str, titles: list[str]) -> None:
        file = file or str(suite.get("file", "") or suite.get("title", ""))
        for spec in _dicts(suite.get("specs")):
            for test in _dicts(spec.get("tests")):
                counts["total"] += 1
                status = test.get("status")
                name, test_id = _playwright_identity(spec, test, file, titles)
                results = _dicts(test.get("results"))
                tests.append(_test_entry(
                    name, test_id, file,
                    {"skipped": "skipped", "flaky": "flaky", "unexpected": "failed"}.get(status, "passed"),
                    _milliseconds(results[-1].get("duration")) if results else None,
                ))
                if status == "skipped":
                    counts["skipped"] += 1
                elif status == "flaky":
                    counts["passed"] += 1
                    counts["flaky"] += 1
                elif status == "unexpected":
                    counts["failed"] += 1
                    project = str(test.get("projectName", "") or "")
                    properties = {**metadata, **projects.get(project, {})}
                    prefix = ([f"Playwright {version}"] if version else []) + (
                        [f"project: {project}"] if project else []
                    )
                    failure = _playwright_test(spec, test, file, titles, properties, prefix)
                    failure["index"] = len(failures)
                    failures.append(failure)
                else:
                    counts["passed"] += 1
        for child in _dicts(suite.get("suites")):
            walk(child, file, titles + [str(child.get("title", ""))])

    for top in _dicts(report["suites"]):
        walk(top, "", [])
    run_errors = [_first_line(_clean(error.get("message", ""))) for error in _dicts(report.get("errors"))]
    return {
        "format": "Playwright JSON",
        "failures": failures,
        "counts": counts,
        "run_errors": [error for error in run_errors if error],
        "tests": tests,
    }


def _dicts(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _step_titles(steps) -> list[str]:
    titles = []
    for step in _dicts(steps):
        title = _cut(_clean(step.get("title", "")).strip(), MAX_LINE_CHARS)
        if title:
            titles.append(title)
        titles.extend(_step_titles(step.get("steps")))
    return titles


def _playwright_identity(spec: dict, test: dict, file: str, titles: list[str]) -> tuple[str, str]:
    """The test's name (describe titles and its own, joined by " › ") and its id (file, name, project)."""
    name = " › ".join([t for t in titles if t] + [str(spec.get("title", "")).strip() or "(unnamed test)"])
    spec_file = str(spec.get("file", "") or file)
    project = str(test.get("projectName", "") or "")
    return name, f"{spec_file} › {name}" + (f" [{project}]" if project else "")


def _playwright_test(spec: dict, test: dict, file: str, titles: list[str], properties: dict, prefix) -> dict:
    results = _dicts(test.get("results"))
    last = results[-1] if results else {}
    error = last.get("error") if isinstance(last.get("error"), dict) else {}
    if not error:
        error = next((e for e in _dicts(last.get("errors")) if e.get("message")), {})
    message = _clean(error.get("message", "")).strip()
    if not message and last.get("status") == "passed":
        message = "The test was expected to fail, but it passed."
    details = _cut(message, MAX_MESSAGE_CHARS)
    stack = _clean(error.get("stack", "")) or message
    expected, actual = _expected_actual(message)

    attachments = []
    for result in results:
        for item in _dicts(result.get("attachments")):
            # Only the name or path: an inline body can be a whole screenshot or trace.
            path = str(item.get("path", "") or "").strip()
            label = path or f"{item.get('name', 'attachment')} (embedded in the report)"
            if label not in attachments:
                attachments.append(label)

    annotations = []
    for item in _dicts(test.get("annotations")) + _dicts(last.get("annotations")):
        kind = str(item.get("type", "")).strip()
        if not kind or kind in RUN_ANNOTATIONS:
            continue
        text = f"{kind}: {_clean(item.get('description', '')).strip()}".rstrip(": ")
        if text not in annotations:
            annotations.append(text)

    name, test_id = _playwright_identity(spec, test, file, titles)
    spec_file = str(spec.get("file", "") or file)
    project = str(test.get("projectName", "") or "")
    location = f"{spec_file}:{spec['line']}" if spec_file and spec.get("line") else spec_file
    failed_runs = [r for r in results if r.get("status") not in ("passed", "skipped")]
    return _failure(
        suite=file,
        name=name,
        test_id=test_id,
        kind=str(last.get("status", "") or "failed"),
        message=_first_line(details),
        details=details,
        stack_head=_head(stack),
        expected=expected,
        actual=actual,
        duration=_milliseconds(last.get("duration")),
        attachments=attachments,
        environment=_environment(properties, prefix),
        build_version=_build(properties),
        steps=_step_titles(last.get("steps")),
        annotations=annotations,
        location=location,
        project=project,
        runs=max(len(failed_runs), 1),
    )


# --- drafts ---

def failure_label(failure: dict) -> str:
    """Unique, readable name for one failure in a list (the index keeps equal names apart)."""
    label = f"#{failure['index'] + 1} {failure['suite']} › {failure['name']}" if failure["suite"] else (
        f"#{failure['index'] + 1} {failure['name']}"
    )
    return label + (f" [{failure['project']}]" if failure["project"] else "")


def _title(failure: dict) -> str:
    if failure["expected"] and failure["actual"]:
        title = f"{failure['name']}: expected {failure['expected']}, got {failure['actual']}"
    elif failure["message"]:
        title = f"{failure['name']}: {failure['message']}"
    else:
        title = f"{failure['name']} fails"
    return _cut(" ".join(title.split()), TITLE_LIMIT)


def _evidence(failure: dict) -> str:
    blocks = []
    if failure["details"] and (failure["expected"] or "\n" in failure["details"]):
        blocks.append("Failure message:\n" + failure["details"])
    if failure["stack_head"] and failure["stack_head"] != failure["details"]:
        blocks.append("Stack trace (first lines):\n" + failure["stack_head"])
    if failure["duration"] is not None:
        blocks.append(f"Failed after {failure['duration']:g} s.")
    if failure["attachments"]:
        blocks.append("Attachments:\n" + "\n".join(f"- {path}" for path in failure["attachments"]))
    return "\n\n".join(blocks)


def draft_report(failure: dict, source_name: str = "") -> dict:
    """A bug report draft with the Bug Reporter's fields, built from the failure alone (no AI)."""
    where = f" ({failure['location']})" if failure["location"] else ""
    project = f" in project {failure['project']}" if failure["project"] else ""
    # Without a file location the full id (class + method) is what finds the test.
    subject = failure["name"] if failure["location"] else failure["test_id"]
    steps = [f"Run the automated test {subject}{where}{project}"] + failure["steps"]

    actual = failure["actual"] or failure["message"] or f"The test ended with a {failure['kind']} and no message."
    evidence = _evidence(failure)
    reproducibility = "Always" if failure["runs"] > 1 else "Unknown"
    test_data = failure["annotations"] + [f"{key}: {value}" for key, value in failure["properties"].items()]

    questions = []
    if not failure["build_version"]:
        questions.append("Which build or app version was tested?")
    if not failure["environment"]:
        questions.append("Which environment (OS, browser, device, server) did the test run on?")
    if reproducibility == "Unknown":
        questions.append("Does the test fail on every run, or only sometimes?")

    return {
        "title": _title(failure),
        "module": failure["suite"] or "Automated tests",
        "severity": "Major",
        "priority": "Medium",
        "reproducibility": reproducibility,
        "build_version": failure["build_version"],
        "environment": failure["environment"],
        "preconditions": "",
        "steps_to_reproduce": steps,
        "expected_result": failure["expected"] or f"The automated test {failure['test_id']} passes.",
        "actual_result": actual + (f"\n\n{evidence}" if evidence else ""),
        "test_data": "\n".join(test_data),
        "related_test_id": failure["test_id"],
        "open_questions": questions,
        "source": f"{source_name}, {failure['test_id']}" if source_name else failure["test_id"],
    }


def notes_for_failure(failure: dict) -> str:
    """The failure as notes for the Bug Reporter's AI writer (write_bug_report), unchanged otherwise."""
    lines = [f"An automated test failed: {failure['name']}"]
    if failure["suite"]:
        lines.append(f"Suite: {failure['suite']}")
    if failure["location"]:
        lines.append(f"Location: {failure['location']}")
    if failure["expected"] and failure["actual"]:
        lines.append(f"Expected: {failure['expected']}\nReceived: {failure['actual']}")
    if failure["details"]:
        lines.append("Failure message:\n" + failure["details"])
    if failure["steps"]:
        lines.append("Test steps:\n" + "\n".join(f"- {step}" for step in failure["steps"]))
    if failure["stack_head"]:
        lines.append("Stack trace (first lines):\n" + failure["stack_head"])
    for label, key in (("Environment", "environment"), ("Build", "build_version")):
        if failure[key]:
            lines.append(f"{label}: {failure[key]}")
    if failure["runs"] > 1:
        lines.append(f"It failed in all {failure['runs']} runs (retries included).")
    if failure["attachments"]:
        lines.append("Attachments:\n" + "\n".join(f"- {path}" for path in failure["attachments"]))
    return "\n\n".join(lines)
