"""Send a review to GitHub or GitLab, because a person pressed Send.

Nothing automatic may call this: not the scheduler, not a wakeup, not an engine.
A test holds that line.
"""

from __future__ import annotations

from typing import Any

from . import db, service
from .exporting import note_comment
from .providers import LineComment, get_provider


class CannotSend(ValueError):
    pass


async def send_review(
    review_id: str, *, event: str, head_sha: str, body: str = "", note_ids: list[str] | None = None
) -> dict[str, Any]:
    review = service.get_review(review_id)
    if review["provider"] == "local":
        raise CannotSend("a local branch has nowhere to send a review")
    body = body.strip()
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
    files = (await service.fetch_diff_payload(review_id))["files"] if wanted else []
    for note in (by_id[i] for i in wanted):
        placed = place(files, note, head_sha)
        if placed:
            comments.append(placed)
        else:
            loose.append(note_comment(note, with_location=True))
    body = "\n\n".join(filter(None, [body, *loose]))

    provider = get_provider(service.review_ref(review), review["url"])
    try:
        await provider.send_review(
            service.review_ref(review), event=event, body=body, comments=comments,
            head_sha=head_sha,
        )
    finally:
        await provider.aclose()
    db.log_event(review_id, "", "sent", event, {"head_sha": head_sha, "notes": len(wanted)})
    return {"inline": len(comments), "in_body": len(loose), "last_sent": last_sent(review_id)}


def last_sent(review_id: str) -> dict[str, Any] | None:
    row = db.get_conn().execute(
        "SELECT message, data, created_at FROM events WHERE review_id=? AND kind='sent'"
        " ORDER BY id DESC LIMIT 1", (review_id,),
    ).fetchone()
    if row is None:
        return None
    return {"event": row["message"], "created_at": row["created_at"],
            "head_sha": db.jload(row["data"], {}).get("head_sha", "")}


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
