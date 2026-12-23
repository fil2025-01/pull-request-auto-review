"""Building review and approval bodies from findings. Pure functions, no I/O."""

from __future__ import annotations

import re


def commentable_lines(diff: str) -> dict[str, set[int]]:
    """RIGHT-side lines GitHub accepts inline comments on: added or context lines inside a hunk."""
    lines: dict[str, set[int]] = {}
    path, new = None, 0
    for raw in diff.splitlines():
        if raw.startswith("diff --git"):
            path = None
        elif raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else None
        elif m := re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", raw):
            new = int(m.group(1))
        elif path and raw[:1] in (" ", "+"):
            lines.setdefault(path, set()).add(new)
            new += 1
    return lines


SEVERITY_WORDS = {"must-fix": "Must fix", "should-fix": "Should fix", "minor": "Small thing, optional"}
VERDICT_WORDS = {
    "addressed": "Fixed",
    "pushback_accepted": "OK, no change needed",
    "not_addressed": "Not fixed yet",
    "needs_human": "Needs a person to decide",
}


def comment_body(finding: dict) -> str:
    tag = SEVERITY_WORDS.get(finding["severity"], finding["severity"])
    if finding.get("pre_existing"):
        tag += ", was already there before this PR"
    return f"**{finding['title']}** _({tag})_\n\n{finding['body']}"


def reply_body(verdict: str, reply: str) -> str:
    return f"**{VERDICT_WORDS.get(verdict, verdict)}**\n\n{reply}"


def private_notes(out: dict) -> str:
    """The review pass's summary, requirement checklist and release steps. Kept in the draft for me,
    never posted: developers read the line comments, not a long review body."""
    parts = [out.get("summary", "")]
    if out.get("ticket_coverage"):
        parts += [f"- {c['requirement']}: {c['status']}. {c['note']}" for c in out["ticket_coverage"]]
    if out.get("before_release", "").strip():
        parts.append(f"Before release: {out['before_release'].strip()}")
    return "\n".join(p for p in parts if p)


def split_findings(findings: list[dict], diff: str) -> tuple[list[dict], list[dict]]:
    allowed = commentable_lines(diff)
    inline, outside = [], []
    for f in findings:
        (inline if f["line"] in allowed.get(f["path"], set()) else outside).append(f)
    return inline, outside


def marker(pr: dict, round_no: int) -> str:
    return f"<!-- auto-review sha={pr['headRefOid']} round={round_no} -->"


def review_payload(pr: dict, round_no: int, inline: list[dict], outside: list[dict], note: str = "") -> dict:
    """A review whose visible body holds only what can't sit on a line: a one-line note (e.g. why
    approval is held back) and comments on lines this PR didn't change. The hidden marker is always
    there; it records the round for the next run."""
    body = [note] if note else []
    body += [f"- `{f['path']}:{f['line']}`: {comment_body(f)}" for f in outside]
    body.append(marker(pr, round_no))
    return {
        "commit_id": pr["headRefOid"],
        "event": "COMMENT",
        "body": "\n\n".join(body),
        "comments": [{"path": f["path"], "line": f["line"], "side": "RIGHT", "body": comment_body(f)} for f in inline],
    }


def approval(pr: dict, round_no: int, note: str) -> dict:
    body = f"{note}\n\n{marker(pr, round_no)}"
    return {"commit_id": pr["headRefOid"], "event": "APPROVE", "body": body}
