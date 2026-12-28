"""Send a review to GitHub or GitLab, because a person pressed Send.

Nothing automatic may call this: not the scheduler, not a wakeup, not an engine.
A test holds that line.
"""

from __future__ import annotations

import re
from typing import Any

from . import db, service
from .config import get_settings
from .exporting import note_comment
from .providers import LineComment, get_provider

# A review goes out under a person's name, so it never says what helped write it.
_TOOLS = (
    r"claude|anthropic|opus|sonnet|haiku|openai|chat-?gpt|gpt-?\d|codex|copilot|cursor[ -]agent"
    r"|gemini|llama|mistral|qwen|deepseek|selfcheck|llms?|language model|as an ai"
    r"|ai[ -](?:generated|assisted|review(?:er)?|model|agent|assistant)"
)
_BY = (r"(?:generated|created|written|reviewed|drafted|made|posted|produced|powered|assisted)"
       r"\s+(?:with|by|using|via)\b")


class CannotSend(ValueError):
    pass


def _tool(models: set[str]) -> str:
    # Only versioned names: an engine may report its model as "auto", an ordinary word.
    names = "|".join([_TOOLS, *(re.escape(m) for m in sorted(models) if re.search(r"\d", m))])
    return rf"(?<![a-z])(?:{names})(?![a-z])"


def without_footer(text: str, tool: str) -> str:
    """Drop whole lines that only credit a tool: "Generated with …", "Co-Authored-By: …"."""
    line = rf"^(?:[^\w\n]|_)*(?:{_BY}|co-authored-by:)[^\n]{{0,40}}?{tool}[^\n]{{0,80}}$\n?"
    return re.sub(line, "", text, flags=re.I | re.M).strip()


def names_tool(text: str, tool: str, subject: str) -> str:
    """The first mention of a tool in `text`, or "". A tool the change itself is
    about (it is in `subject`) may be discussed, but never credited."""
    credit = re.search(rf"{_BY}[^\n]{{0,40}}?{tool}", text, re.I)
    if credit:
        return credit.group()
    return next((m.group() for m in re.finditer(tool, text, re.I)
                 if m.group().lower() not in subject), "")


async def _check_account(provider: Any, host: str) -> None:
    allowed = get_settings().send_as
    if not allowed:
        return
    want = allowed.get(host.lower())
    if not want:
        raise CannotSend(f"SELFCHECK_SEND_AS names no account for {host}")
    who = await provider.whoami()
    if who.lower() != want.lower():
        raise CannotSend(f"this token posts to {host} as {who}, not {want}; nothing was sent")


async def send_review(
    review_id: str, *, event: str, head_sha: str, body: str = "", note_ids: list[str] | None = None
) -> dict[str, Any]:
    review = service.get_review(review_id)
    if review["provider"] == "local":
        raise CannotSend("a local branch has nowhere to send a review")
    tool = _tool({r["model"] for r in service.list_runs(review_id) if r["model"]})
    body = without_footer(body, tool)
    if event != "approve" and not body:
        raise CannotSend("write a message to go with it")

    by_id = {n["id"]: n for n in service.list_notes(review_id)}
    wanted = list(dict.fromkeys(note_ids or []))
    if any(i not in by_id for i in wanted):
        raise CannotSend("the notes changed since you opened this; look again before sending")

    review = await service.sync_review(review_id)
    if review["head_sha"] != head_sha:
        raise CannotSend("new commits landed since you looked; check them before sending")

    comments: list[LineComment] = []
    loose: list[str] = []
    notes = [{**by_id[i], "body": without_footer(by_id[i]["body"], tool)} for i in wanted]
    files = (await service.fetch_diff_payload(review_id))["files"] if wanted or body else []
    subject = "\n".join([review["title"], *(f["path"] for f in files), *(
        ln["content"] for f in files for h in f["hunks"] for ln in h["lines"])]).lower()
    for where, text in [("the message", body), *(
            (f"the note “{n['title']}”", note_comment(n, with_location=True)) for n in notes)]:
        if found := names_tool(text, tool, subject):
            raise CannotSend(f"{where} mentions “{found}”. A review never says what helped write"
                             " it: reword it, or leave it out. Nothing was sent")
    for note in notes:
        placed = place(files, note, head_sha)
        if placed:
            comments.append(placed)
        else:
            loose.append(note_comment(note, with_location=True))
    body = "\n\n".join(filter(None, [body, *loose]))

    provider = get_provider(service.review_ref(review), review["url"])
    try:
        await _check_account(provider, review["host"])
        await provider.send_review(
            service.review_ref(review), event=event, body=body, comments=comments,
            head_sha=head_sha,
        )
    finally:
        await provider.aclose()
    db.log_event(review_id, "", "sent", event, {"head_sha": head_sha, "notes": len(wanted)})
    return {"inline": len(comments), "in_body": len(loose), "last_sent": last_sent(review_id)}


def last_sent_by_review() -> dict[str, dict[str, Any]]:
    """The newest review sent for each PR, by review id."""
    rows = db.get_conn().execute(
        "SELECT review_id, message, data, created_at FROM events WHERE id IN"
        " (SELECT MAX(id) FROM events WHERE kind='sent' GROUP BY review_id)"
    ).fetchall()
    return {r["review_id"]: {"event": r["message"], "created_at": r["created_at"],
                             "head_sha": db.jload(r["data"], {}).get("head_sha", "")}
            for r in rows}


def last_sent(review_id: str) -> dict[str, Any] | None:
    return last_sent_by_review().get(review_id)


def place(files: list[dict[str, Any]], note: dict[str, Any], head_sha: str) -> LineComment | None:
    """Where a note goes in the diff, or None if a forge would not accept it there:
    both refuse a comment on a line outside the diff."""
    end = note["line_end"] or note["line_start"]
    if not end or note["stale"] or note["anchor_sha"] not in ("", head_sha):
        return None
    side = note["side"]
    for f in files:
        if note["file_path"] not in (f["path"], f[f"{side}_path"]):
            continue
        for hunk in f["hunks"]:
            lines = {ln[f"{side}_line"]: ln for ln in hunk["lines"] if ln[f"{side}_line"]}
            if end not in lines:
                continue
            start = note["line_start"]
            return LineComment(
                body=note_comment(note), old_path=f["old_path"], new_path=f["new_path"],
                old_line=lines[end]["old_line"], new_line=lines[end]["new_line"], side=side,
                start_line=start if start and start < end and start in lines else None,
            )
    return None
