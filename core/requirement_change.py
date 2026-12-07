"""
When a requirement is revised: which acceptance criteria changed, were removed
or are new, and which test cases of the current set that touches, through the
`covers` links of the traceability data.

The comparison is deterministic when the revised text lists its criteria with
ids ("AC-1: ...", "- REQ-2 - ...", "| FR-3 | ... |"): each listed criterion is
matched to the old one with the same id and their texts are compared. The text
is taken as the whole revised requirement, so the deterministic path is refused
when it looks otherwise (see `_listed_criteria`). When it is refused, an optional AI step proposes the same comparison and
`comparison_from_reply` checks it before anything uses it.
"""
from __future__ import annotations

import difflib
import re

from core.traceability import build_traceability

UNCHANGED = "Unchanged"
CHANGED = "Changed"
REMOVED = "Removed"
NEW = "New"

# The id prefixes accepted at the start of a line even when the old set never used them.
_COMMON_PREFIXES = ("AC", "REQ", "FR", "NFR", "BR")
_LEADING_MARKUP = re.compile(r"^[\s>*_#|•·-]*(?:\d+[.)]\s+)?(?:\[[ xX]\]\s*)?[\s*_]*")
_ID_TOKEN = re.compile(r"([A-Za-z]{1,8})[-_ ]?(\d+(?:\.\d+)*[a-z]?)\b")
_SEPARATOR = re.compile(r"^[\s*_]*(?:[:.)|–—-]+|\s)\s*")


class RequirementChangeError(ValueError):
    """An AI comparison that cannot be used; the message says why, for the UI."""


def _id_key(criterion_id: str) -> str:
    """"AC-1", "ac1" and "AC_1" are the same criterion."""
    return re.sub(r"[\s_-]+", "", str(criterion_id)).upper()


def _same_text(first: str, second: str) -> bool:
    """Equal once case, spacing and a closing full stop are set aside."""

    def norm(text: str) -> str:
        return " ".join(str(text).split()).casefold().rstrip(" .;")

    return norm(first) == norm(second)


def _old_criteria(result: dict) -> list[dict]:
    criteria, seen = [], set()
    for item in result.get("acceptance_criteria") or []:
        criterion_id = " ".join(str(item.get("id") or "").split())
        if criterion_id and _id_key(criterion_id) not in seen:
            seen.add(_id_key(criterion_id))
            criteria.append({"id": criterion_id, "text": str(item.get("text") or "").strip()})
    return criteria


def parse_criteria(text: str, known_ids: list[str] | None = None) -> list[dict]:
    """
    The criteria a requirement lists one per line with an id first, in order:
    [{"id", "text"}]. An id is one of `known_ids` (spelled as there, whatever the
    case or dashes in the text) or starts with a known id's prefix or a common one
    (AC, REQ, FR, NFR, BR). The first line of an id wins; lines without an id
    are left out.
    """
    known = {_id_key(criterion_id): criterion_id for criterion_id in known_ids or []}
    prefixes = {re.match(r"[A-Za-z]*", criterion_id).group(0).upper() for criterion_id in known.values()}
    prefixes = {prefix for prefix in prefixes if prefix} | set(_COMMON_PREFIXES)

    criteria, seen = [], set()
    for line in str(text or "").splitlines():
        body = _LEADING_MARKUP.sub("", line)
        token = _ID_TOKEN.match(body)
        if not token:
            continue
        prefix, number = token.group(1), token.group(2)
        key = _id_key(prefix + number)
        if key not in known and prefix.upper() not in prefixes:
            continue
        rest = body[token.end():]
        separator = _SEPARATOR.match(rest)
        if not separator:
            continue
        criterion_text = rest[separator.end():].strip().strip("|").strip().strip("*_").strip()
        if not criterion_text or key in seen:
            continue
        seen.add(key)
        criterion_id = known.get(key) or " ".join(token.group(0).split())
        criteria.append({"id": criterion_id, "text": criterion_text})
    return criteria


def compare_criteria(old: list[dict], new: list[dict]) -> list[dict]:
    """
    One row per criterion: {"id", "status", "old_text", "new_text"}. The rows
    follow the new list (Unchanged, Changed or New), then the old criteria the
    new list no longer has (Removed).
    """
    old_by_key = {_id_key(item["id"]): item for item in old}
    new_keys = set()
    rows = []
    for item in new:
        key = _id_key(item["id"])
        new_keys.add(key)
        before = old_by_key.get(key)
        if before is None:
            rows.append({"id": item["id"], "status": NEW, "old_text": "", "new_text": item["text"]})
            continue
        status = UNCHANGED if _same_text(before["text"], item["text"]) else CHANGED
        rows.append(
            {"id": before["id"], "status": status, "old_text": before["text"], "new_text": item["text"]}
        )
    for item in old:
        if _id_key(item["id"]) not in new_keys:
            rows.append({"id": item["id"], "status": REMOVED, "old_text": item["text"], "new_text": ""})
    return rows


def _id_prefix(criterion_id: str) -> str:
    return re.match(r"[A-Za-z]*", str(criterion_id)).group(0).upper()


def _listed_criteria(result: dict, revised_text: str) -> tuple[list[dict], list[dict], str]:
    """
    The set's criteria, the ones the revised text lists, and why they cannot be compared
    without the AI ("" when they can). The text is taken as the whole revised requirement,
    so a criterion it leaves out counts as removed. To keep a wrong guess from removing
    criteria, the comparison is refused when:

    - the text lists no criteria with ids;
    - none of its ids is one of the set's (another id scheme, or renumbered criteria);
    - it lists fewer than half of the set's criteria (most likely a part of the text).

    Ids with a prefix the set does not use ("REQ-12: Checkout" in a set of AC-1..AC-5) are
    left out: they are headings or other references, not the set's criteria.
    """
    old = _old_criteria(result)
    if not old:
        return old, [], "This set has no acceptance criteria to compare with."
    listed = parse_criteria(revised_text, [item["id"] for item in old])
    if not listed:
        return old, [], (
            "The revised text lists no criteria with ids (such as \"AC-1: ...\"), so they "
            "can't be matched without the AI. Use **Match criteria with AI**, or add the ids "
            "to the text."
        )
    prefixes = {_id_prefix(item["id"]) for item in old} - {""}
    new = [item for item in listed if not prefixes or _id_prefix(item["id"]) in prefixes]
    old_keys = {_id_key(item["id"]) for item in old}
    kept = [item["id"] for item in new if _id_key(item["id"]) in old_keys]
    if not kept:
        return old, [], (
            "None of the ids the revised text lists ("
            + ", ".join(item["id"] for item in listed)
            + ") is one of the set's ("
            + ", ".join(item["id"] for item in old)
            + "), so the criteria can't be matched without the AI. Use **Match criteria with "
            "AI**, or use the set's ids in the text."
        )
    if 2 * len(kept) < len(old):
        return old, [], (
            f"The revised text lists only {len(kept)} of the set's {len(old)} criteria ("
            + ", ".join(kept)
            + "). Criteria it leaves out would count as removed, so paste the whole revised "
            "requirement, or use **Match criteria with AI**."
        )
    return old, new, ""


def compare_requirement(result: dict, revised_text: str) -> dict | None:
    """
    The deterministic comparison of the set's criteria with the ones the revised
    text lists by id; None when they can't be compared without the AI, for the
    reason `no_comparison_reason` gives (the AI step can then match them by meaning).
    "ignored" lists the ids left out for their prefix, for the UI to name.
    """
    old, new, reason = _listed_criteria(result, revised_text)
    if reason:
        return None
    comparison = impact(result, compare_criteria(old, new))
    compared = {_id_key(item["id"]) for item in new}
    comparison["ignored"] = [
        item["id"]
        for item in parse_criteria(revised_text, [item["id"] for item in old])
        if _id_key(item["id"]) not in compared
    ]
    return comparison


def no_comparison_reason(result: dict, revised_text: str) -> str:
    """Why `compare_requirement` gives None, as a message for the UI; "" when it does not."""
    return _listed_criteria(result, revised_text)[2]


def impact(result: dict, rows: list[dict]) -> dict:
    """
    What the comparison `rows` mean for the set's test cases:

    {"criteria": rows, each with "test_ids" (the cases that cover it),
     "affected": {test_id: [ids of its changed or removed criteria]} in table order,
     "uncovered_new": [ids of new criteria that no case covers yet],
     "new_criteria": the revised list of criteria [{"id", "text"}]}
    """
    trace = {_id_key(row["id"]): row["test_ids"] for row in build_traceability(result)["criteria"]}
    affected: dict[str, list[str]] = {}
    criteria = []
    for row in rows:
        test_ids = list(trace.get(_id_key(row["id"]), []))
        criteria.append({**row, "test_ids": test_ids})
        if row["status"] in (CHANGED, REMOVED):
            for test_id in test_ids:
                affected.setdefault(test_id, []).append(row["id"])
    order = [str(case.get("test_id") or "").strip() for case in result.get("test_cases", [])]
    affected = {
        test_id: affected[test_id]
        for test_id in sorted(affected, key=lambda item: order.index(item) if item in order else len(order))
    }
    return {
        "criteria": criteria,
        "affected": affected,
        "uncovered_new": [row["id"] for row in criteria if row["status"] == NEW and not row["test_ids"]],
        "new_criteria": [
            {"id": row["id"], "text": row["new_text"]} for row in criteria if row["status"] != REMOVED
        ],
    }


def comparison_from_reply(result: dict, reply: dict) -> dict:
    """
    Check the AI's comparison and turn it into the same shape as the deterministic
    one. `reply`: {"criteria": [{"id", "text", "status"}], "removed": [ids]} with
    status "unchanged", "changed" or "new". Every old criterion must be accounted
    for once, as kept or removed; a new criterion must not take an old id. Raises
    RequirementChangeError otherwise.
    """
    old = _old_criteria(result)
    old_by_key = {_id_key(item["id"]): item for item in old}
    seen: dict[str, str] = {}
    rows = []
    for item in reply.get("criteria", []):
        criterion_id = " ".join(str(item.get("id") or "").split())
        key = _id_key(criterion_id)
        status = str(item.get("status") or "").lower()
        if not criterion_id or key in seen:
            raise RequirementChangeError(
                f"The AI listed {criterion_id or 'a criterion without an id'} more than once."
            )
        seen[key] = status
        before = old_by_key.get(key)
        text = str(item.get("text") or "").strip()
        if status == "new":
            if before is not None:
                raise RequirementChangeError(
                    f"The AI gave the new criterion the old id {before['id']}."
                )
            rows.append({"id": criterion_id, "status": NEW, "old_text": "", "new_text": text})
        elif status in ("unchanged", "changed"):
            if before is None:
                raise RequirementChangeError(
                    f"The AI called {criterion_id} {status}, but the set has no such criterion."
                )
            # An unchanged criterion keeps its old wording, so the table does not drift.
            new_text = before["text"] if status == "unchanged" else text
            rows.append(
                {
                    "id": before["id"],
                    "status": UNCHANGED if status == "unchanged" else CHANGED,
                    "old_text": before["text"],
                    "new_text": new_text,
                }
            )
        else:
            raise RequirementChangeError(f"The AI gave {criterion_id} an unknown status: {status!r}.")
    for criterion_id in reply.get("removed", []):
        key = _id_key(criterion_id)
        before = old_by_key.get(key)
        if before is None or key in seen:
            raise RequirementChangeError(
                f"The AI removed {criterion_id}, which is not an old criterion or is also kept."
            )
        seen[key] = "removed"
        rows.append({"id": before["id"], "status": REMOVED, "old_text": before["text"], "new_text": ""})
    missing = [item["id"] for item in old if _id_key(item["id"]) not in seen]
    if missing:
        raise RequirementChangeError("The AI left out " + ", ".join(missing) + ".")
    return impact(result, rows)


def requirement_diff(old_text: str, new_text: str) -> list[str]:
    """The lines removed ("- ...") and added ("+ ...") between two requirement texts."""
    old_lines = [line.rstrip() for line in str(old_text or "").splitlines() if line.strip()]
    new_lines = [line.rstrip() for line in str(new_text or "").splitlines() if line.strip()]
    return [
        line
        for line in difflib.ndiff(old_lines, new_lines)
        if line.startswith(("- ", "+ "))
    ]


def revision_note(comparison: dict) -> str:
    """A note for the revision step asking to update the affected cases (and cover new criteria)."""
    lines = ["The requirement was revised. Update these test cases to match it:"]
    for row in comparison["criteria"]:
        if row["status"] == CHANGED:
            lines.append(f"- {row['id']} now says: {row['new_text']}")
        elif row["status"] == REMOVED:
            lines.append(
                f"- {row['id']} was removed (it said: {row['old_text']}); drop it from covers, "
                "and say in open questions when a case no longer has a purpose."
            )
    new_rows = [row for row in comparison["criteria"] if row["id"] in comparison["uncovered_new"]]
    if new_rows:
        lines.append("Also add test cases for the new criteria:")
        lines.extend(f"- {row['id']}: {row['new_text']}" for row in new_rows)
    return "\n".join(lines)
