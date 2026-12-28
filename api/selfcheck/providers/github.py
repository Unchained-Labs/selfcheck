"""GitHub / GitHub Enterprise provider. Read-only, except `send_review`."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from ..config import get_settings
from .base import LineComment, PullMeta, PullRef, PullSummary, RepoRef
from .http import ReadOnlyClient, ReviewClient


def _api_base(host: str) -> str:
    if host in ("github.com", "www.github.com"):
        return "https://api.github.com"
    return f"https://{host}/api/v3"


class GitHubProvider:
    name = "github"

    def __init__(self, host: str) -> None:
        self.host = host
        token = get_settings().token_for(host)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "selfcheck/0.1",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._headers = headers
        self._client = ReadOnlyClient(_api_base(host), headers)
        self._token = token

    async def fetch_meta(self, ref: PullRef) -> PullMeta:
        path = f"/repos/{quote(ref.namespace)}/{quote(ref.project)}/pulls/{ref.number}"
        pr = await self._client.get_json(path)

        state = "merged" if pr.get("merged_at") else pr.get("state", "unknown")
        base = pr.get("base") or {}
        head = pr.get("head") or {}

        commits: list[dict] = []
        try:
            raw_commits = await self._client.get_json(f"{path}/commits", params={"per_page": 100})
            for c in raw_commits:
                commit = c.get("commit") or {}
                author = commit.get("author") or {}
                commits.append(
                    {
                        "sha": c.get("sha", ""),
                        "message": commit.get("message", ""),
                        "author": author.get("name", ""),
                        "date": author.get("date", ""),
                    }
                )
        except Exception:
            pass

        return PullMeta(
            title=pr.get("title") or "",
            description=pr.get("body") or "",
            author=((pr.get("user") or {}).get("login")) or "",
            state=state,
            draft=bool(pr.get("draft")),
            base_ref=base.get("ref", ""),
            head_ref=head.get("ref", ""),
            base_sha=base.get("sha", ""),
            head_sha=head.get("sha", ""),
            clone_url=((base.get("repo") or {}).get("clone_url")) or "",
            head_clone_url=((head.get("repo") or {}).get("clone_url")) or "",
            changed_files=int(pr.get("changed_files") or 0),
            additions=int(pr.get("additions") or 0),
            deletions=int(pr.get("deletions") or 0),
            provider_updated_at=pr.get("updated_at") or "",
            web_url=pr.get("html_url") or "",
            commits=commits,
            labels=[lbl.get("name", "") for lbl in (pr.get("labels") or [])],
            assignees=[u.get("login", "") for u in (pr.get("assignees") or []) if u],
            reviewers=[u.get("login", "") for u in (pr.get("requested_reviewers") or []) if u],
        )

    async def fetch_diff(self, ref: PullRef, meta: PullMeta) -> str:
        path = f"/repos/{quote(ref.namespace)}/{quote(ref.project)}/pulls/{ref.number}"
        resp = await self._client.get(path, headers={"Accept": "application/vnd.github.v3.diff"})
        resp.raise_for_status()
        return resp.text

    async def list_open_pulls(
        self, repo: RepoRef, limit: int = 50, reviewers: Sequence[str] = ()
    ) -> list[PullSummary]:
        if reviewers:
            return await self._list_awaiting(repo, limit, reviewers)
        pulls = await self._client.get_json(
            f"/repos/{quote(repo.namespace)}/{quote(repo.project)}/pulls",
            params={"state": "open", "sort": "created", "direction": "desc",
                    "per_page": min(limit, 100)},
        )
        return [_summary(p, repo.full_path) for p in pulls]

    async def _list_awaiting(
        self, repo: RepoRef, limit: int, reviewers: Sequence[str]
    ) -> list[PullSummary]:
        """Open PRs whose review is requested from any of `reviewers`.

        GitHub drops someone from this once they have reviewed. A user also
        matches through a team they are on.
        """
        found: dict[str, None] = {}
        for who in reviewers:
            qualifier = "team-review-requested" if "/" in who else "review-requested"
            q = f"is:pr is:open archived:false {qualifier}:{who}"
            if repo.project:
                q += f" repo:{repo.full_path}"
            page = await self._client.get_json(
                "/search/issues",
                params={"q": q, "sort": "created", "order": "desc", "per_page": min(limit, 100)},
            )
            for item in page["items"]:
                path = item["repository_url"].split("/repos/", 1)[1]
                found[f"{path}/pulls/{item['number']}"] = None
        # Search results carry neither the head commit nor the target branch.
        return [
            _summary(await self._client.get_json(f"/repos/{pull}"), pull.rsplit("/pulls/", 1)[0])
            for pull in found
        ]

    async def whoami(self) -> str:
        return (await self._client.get_json("/user"))["login"]

    async def send_review(
        self, ref: PullRef, *, event: str, body: str, comments: list[LineComment], head_sha: str
    ) -> None:
        payload: dict[str, Any] = {"commit_id": head_sha, "event": event.upper(), "body": body}
        payload["comments"] = [_review_comment(c) for c in comments]
        path = f"/repos/{quote(ref.namespace)}/{quote(ref.project)}/pulls/{ref.number}/reviews"
        async with ReviewClient(_api_base(self.host), self._headers) as client:
            await client.write("POST", path, payload)

    def authenticated_clone_url(self, host: str, clone_url: str) -> str:
        if not clone_url or not self._token:
            return clone_url
        return clone_url.replace("https://", f"https://x-access-token:{self._token}@", 1)

    async def aclose(self) -> None:
        await self._client.aclose()


def _summary(p: dict, path: str) -> PullSummary:
    return PullSummary(
        number=int(p["number"]),
        title=p.get("title") or "",
        author=((p.get("user") or {}).get("login")) or "",
        draft=bool(p.get("draft")),
        base_ref=((p.get("base") or {}).get("ref")) or "",
        head_sha=((p.get("head") or {}).get("sha")) or "",
        created_at=p.get("created_at") or "",
        updated_at=p.get("updated_at") or "",
        web_url=p.get("html_url") or "",
        path=path,
    )


def _review_comment(c: LineComment) -> dict[str, Any]:
    new = c.side == "new"
    side = "RIGHT" if new else "LEFT"
    out: dict[str, Any] = {"path": c.new_path, "body": c.body, "side": side,
                           "line": c.new_line if new else c.old_line}
    if c.start_line:
        out |= {"start_line": c.start_line, "start_side": side}
    return out
