"""GitLab (SaaS or self-managed) provider. Read-only, except `send_review`."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from ..config import get_settings
from .base import LineComment, PullMeta, PullRef, PullSummary, RepoRef
from .http import ReadOnlyClient, ReviewClient, ReviewNotSent


class GitLabProvider:
    name = "gitlab"

    def __init__(self, host: str) -> None:
        self.host = host
        token = get_settings().token_for(host)
        headers = {"User-Agent": "selfcheck/0.1"}
        if token:
            # PRIVATE-TOKEN covers PATs; project/group tokens work the same way.
            headers["PRIVATE-TOKEN"] = token
        self._headers = headers
        self._client = ReadOnlyClient(f"https://{host}/api/v4", headers)
        self._token = token

    def _project_path(self, ref: PullRef) -> str:
        return quote(f"{ref.namespace}/{ref.project}", safe="")

    async def _optional_json(self, path: str, *, default=None, **kwargs):
        """GET something we can do without.

        Fine-grained GitLab tokens grant permissions per resource, so a token
        that reads merge requests fine may still 403 on the project or commit
        endpoints. Those are enrichment, not essentials.
        """
        try:
            return await self._client.get_json(path, **kwargs)
        except Exception:
            return {} if default is None else default

    async def fetch_meta(self, ref: PullRef) -> PullMeta:
        proj = self._project_path(ref)
        mr = await self._client.get_json(f"/projects/{proj}/merge_requests/{ref.number}")

        diff_refs = mr.get("diff_refs") or {}
        state = mr.get("state", "unknown")
        if state == "opened":
            state = "open"

        # `/projects/:id` is a separate permission on a fine-grained token, and
        # plenty of tokens that can read a merge request cannot read it. The
        # only thing we want from it is the clone URL, which the host and path
        # already determine — so never let it fail the whole fetch.
        fallback_clone = f"https://{self.host}/{ref.full_path}.git"
        target_repo = await self._optional_json(f"/projects/{proj}")
        target_clone = target_repo.get("http_url_to_repo") or fallback_clone

        # The source may be a fork. If we cannot see it, the target clone is
        # still correct: both forges publish the MR head as a ref on the target
        # repo, which is what workspace.py fetches.
        head_clone = target_clone
        source_id = mr.get("source_project_id")
        if source_id and source_id != mr.get("target_project_id"):
            src = await self._optional_json(f"/projects/{source_id}")
            head_clone = src.get("http_url_to_repo") or head_clone

        raw_commits = await self._optional_json(
            f"/projects/{proj}/merge_requests/{ref.number}/commits",
            params={"per_page": 100},
            default=[],
        )
        commits = [
            {
                "sha": c.get("id", ""),
                "message": c.get("message", "") or c.get("title", ""),
                "author": c.get("author_name", ""),
                "date": c.get("created_at", ""),
            }
            for c in raw_commits
        ]

        return PullMeta(
            title=mr.get("title") or "",
            description=mr.get("description") or "",
            author=((mr.get("author") or {}).get("username")) or "",
            state=state,
            draft=bool(mr.get("draft") or mr.get("work_in_progress")),
            base_ref=mr.get("target_branch", ""),
            head_ref=mr.get("source_branch", ""),
            base_sha=diff_refs.get("base_sha", "") or diff_refs.get("start_sha", ""),
            head_sha=diff_refs.get("head_sha", "") or mr.get("sha", ""),
            clone_url=target_clone,
            head_clone_url=head_clone,
            changed_files=int((mr.get("changes_count") or "0").rstrip("+") or 0)
            if isinstance(mr.get("changes_count"), str)
            else int(mr.get("changes_count") or 0),
            provider_updated_at=mr.get("updated_at") or "",
            web_url=mr.get("web_url") or "",
            commits=commits,
            labels=list(mr.get("labels") or []),
            assignees=[u.get("username", "") for u in (mr.get("assignees") or []) if u],
            reviewers=[u.get("username", "") for u in (mr.get("reviewers") or []) if u],
        )

    async def fetch_diff(self, ref: PullRef, meta: PullMeta) -> str:
        """GitLab has no plain-diff endpoint, so rebuild a unified diff from
        the JSON `changes` payload."""
        proj = self._project_path(ref)
        payload = await self._client.get_json(
            f"/projects/{proj}/merge_requests/{ref.number}/changes",
            params={"access_raw_diffs": "true"},
        )
        chunks: list[str] = []
        for change in payload.get("changes") or []:
            old_path = change.get("old_path") or change.get("new_path") or ""
            new_path = change.get("new_path") or old_path
            a = "/dev/null" if change.get("new_file") else f"a/{old_path}"
            b = "/dev/null" if change.get("deleted_file") else f"b/{new_path}"
            header = [f"diff --git a/{old_path} b/{new_path}"]
            if change.get("new_file"):
                header.append("new file mode " + (change.get("b_mode") or "100644"))
            elif change.get("deleted_file"):
                header.append("deleted file mode " + (change.get("a_mode") or "100644"))
            elif change.get("renamed_file"):
                header.append(f"rename from {old_path}")
                header.append(f"rename to {new_path}")
            body = change.get("diff") or ""
            if not body.strip():
                # Binary or otherwise diff-less change.
                chunks.append("\n".join(header) + "\nBinary files differ\n")
                continue
            header.append(f"--- {a}")
            header.append(f"+++ {b}")
            chunks.append("\n".join(header) + "\n" + (body if body.endswith("\n") else body + "\n"))
        return "".join(chunks)

    async def list_open_pulls(
        self, repo: RepoRef, limit: int = 50, reviewers: Sequence[str] = ()
    ) -> list[PullSummary]:
        """Open MRs of `repo`, or only those with one of `reviewers` on them.

        GitLab keeps someone listed as a reviewer after they have reviewed.
        """
        if not reviewers:
            return await self._list_open(repo, limit, {})
        if teams := [r for r in reviewers if "/" in r]:
            raise ValueError(f"GitLab reviewers are people, not groups: {', '.join(teams)}")
        found: dict[str, PullSummary] = {}
        for who in reviewers:  # the API takes one reviewer per request
            for pr in await self._list_open(repo, limit, {"reviewer_username": who}):
                found[pr.web_url] = pr
        return list(found.values())

    async def _list_open(
        self, repo: RepoRef, limit: int, extra: dict[str, str]
    ) -> list[PullSummary]:
        """Open MRs of a project, of every project under a group, or of the host.

        A wakeup URL does not say which it is, and GitLab answers 404 for a
        group path on the project endpoint, so fall back to the group one.
        """
        path = quote(repo.full_path, safe="")
        params = {"state": "opened", "order_by": "created_at", "sort": "desc",
                  "per_page": min(limit, 100), **extra}
        try:
            if repo.project:
                mrs = await self._client.get_json(f"/projects/{path}/merge_requests", params=params)
            else:
                mrs = await self._client.get_json(
                    "/merge_requests", params={**params, "scope": "all", "non_archived": "true"},
                )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404 or not repo.project:
                raise
            try:
                # Subgroups are included by default.
                mrs = await self._client.get_json(
                    f"/groups/{path}/merge_requests", params={**params, "non_archived": "true"},
                )
            except httpx.HTTPStatusError as group_exc:
                if group_exc.response.status_code != 404:
                    raise
                raise LookupError(
                    f"{repo.full_path} is neither a project nor a group on {self.host}, "
                    "or the token cannot see it"
                ) from exc
        return [
            PullSummary(
                number=int(m["iid"]),
                title=m.get("title") or "",
                author=((m.get("author") or {}).get("username")) or "",
                draft=bool(m.get("draft") or m.get("work_in_progress")),
                base_ref=m.get("target_branch") or "",
                head_sha=m.get("sha") or "",
                created_at=m.get("created_at") or "",
                updated_at=m.get("updated_at") or "",
                web_url=m.get("web_url") or repo.pull_url(int(m["iid"])),
                path=_mr_project_path(m) or repo.full_path,
            )
            for m in mrs
        ]

    async def whoami(self) -> str:
        return (await self._client.get_json("/user"))["username"]

    async def send_review(
        self, ref: PullRef, *, event: str, body: str, comments: list[LineComment], head_sha: str
    ) -> None:
        """Write the review as draft notes, which only you can see, then publish
        them together: a comment GitLab refuses leaves nothing half-posted."""
        mr = f"/projects/{self._project_path(ref)}/merge_requests/{ref.number}"
        drafts = f"{mr}/draft_notes"
        async with ReviewClient(f"https://{self.host}/api/v4", self._headers) as client:
            # Publishing sends every draft you have on the MR, so do not sweep up
            # ones you were still writing on GitLab.
            if await client.get_json(drafts):
                raise ReviewNotSent(
                    "you already have unpublished draft comments on this merge request;"
                    " submit or delete them on GitLab first"
                )
            approve = event == "approve"
            if approve:
                # GitLab answers a second approval with a bare 401, as if the token were bad.
                approvals = await client.get_json(f"{mr}/approvals")
                if approvals.get("user_has_approved"):
                    if not body and not comments:
                        raise ReviewNotSent("you have already approved this merge request")
                    approve = False
                elif approvals.get("user_can_approve") is False:
                    raise ReviewNotSent("GitLab does not let you approve this merge request:"
                                        " its approval rules or your role rule it out."
                                        " You can still comment")
            refs = (await client.get_json(mr)).get("diff_refs") or {}
            notes: list[dict[str, Any]] = [
                {"note": _inert(c.body), "position": _position(c, refs)} for c in comments
            ]
            if body:
                notes.append({"note": _inert(body)})
            created: list[int] = []
            try:
                for note in notes:
                    created.append((await client.write("POST", drafts, note))["id"])
                if approve:
                    await client.write("POST", f"{mr}/approve", {"sha": head_sha})
            except ReviewNotSent:
                for draft in created:
                    with contextlib.suppress(ReviewNotSent):
                        await client.write("DELETE", f"{drafts}/{draft}")
                raise
            if not created:
                return
            state = {"request_changes": {"reviewer_state": "requested_changes"},
                     "comment": {"reviewer_state": "reviewed"}}.get(event, {})
            try:
                await client.write("POST", f"{drafts}/bulk_publish", state)
            except ReviewNotSent as exc:
                done = "Approved, but the" if approve else "The"
                raise ReviewNotSent(
                    f"{done} comments are still unpublished drafts on the merge request: {exc}"
                ) from exc

    def authenticated_clone_url(self, host: str, clone_url: str) -> str:
        if not clone_url or not self._token:
            return clone_url
        return clone_url.replace("https://", f"https://oauth2:{self._token}@", 1)

    async def aclose(self) -> None:
        await self._client.aclose()


def _mr_project_path(mr: dict) -> str:
    """`group/sub/project` for an MR, from `references.full` or its web URL."""
    full = ((mr.get("references") or {}).get("full")) or ""
    if "!" in full:
        return full.rsplit("!", 1)[0]
    web = urlparse(mr.get("web_url") or "").path
    if "/-/merge_requests/" in web:
        return web.split("/-/merge_requests/", 1)[0].strip("/")
    return ""


def _position(c: LineComment, refs: dict) -> dict[str, Any]:
    out: dict[str, Any] = {
        "position_type": "text", "old_path": c.old_path, "new_path": c.new_path,
        **{k: refs.get(k) for k in ("base_sha", "start_sha", "head_sha")},
    }
    # Added lines have only a new number, removed ones only an old, others both.
    if c.old_line is not None:
        out["old_line"] = c.old_line
    if c.new_line is not None:
        out["new_line"] = c.new_line
    return out


def _inert(text: str) -> str:
    """Escape lines GitLab would run as quick actions. Findings are model output
    about someone else's code: a line saying `/merge` must stay text."""
    safe = re.sub(r"(?m)^([ \t]*)/(?=[A-Za-z])", r"\1\\/", text)
    # An escaped line would corrupt a one-click suggestion, so show it as plain code.
    return safe if safe == text else safe.replace("```suggestion", "```")
