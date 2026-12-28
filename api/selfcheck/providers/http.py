"""HTTP clients for the forges.

Everything selfcheck does on its own goes through :class:`ReadOnlyClient`. It
refuses any verb other than GET/HEAD, so a bug elsewhere in selfcheck cannot
turn into a comment, approval, merge, or label change on someone's pull request.

:class:`ReviewClient` is the one exception, for a review a person chose to send.
It can reach the review endpoints listed in REVIEW_WRITES and no others.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

SAFE_METHODS = frozenset({"GET", "HEAD"})


# Submit a review, nothing else: no merge, close, label, edit or push.
REVIEW_WRITES = re.compile(
    r"POST /repos/[^/?#]+/[^/?#]+/pulls/\d+/reviews"
    r"|POST /projects/[^/?#]+/merge_requests/\d+/(?:draft_notes(?:/bulk_publish)?|approve)"
    r"|DELETE /projects/[^/?#]+/merge_requests/\d+/draft_notes/\d+"
)


class ReviewNotSent(RuntimeError):
    """The forge refused (part of) a review, or never answered."""


class WriteAttemptBlocked(RuntimeError):
    """Raised when something tries to send a mutating request to a forge."""


class ReadOnlyClient:
    def __init__(self, base_url: str, headers: dict[str, str], timeout: float = 30.0) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
        )

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        verb = method.upper()
        if verb not in SAFE_METHODS:
            raise WriteAttemptBlocked(
                f"selfcheck is read-only; refused to send {verb} {url}"
            )
        return await self._client.request(verb, url, **kwargs)

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def get_json(self, url: str, **kwargs: Any) -> Any:
        resp = await self.get(url, **kwargs)
        resp.raise_for_status()
        return resp.json()

    async def get_text(self, url: str, **kwargs: Any) -> str:
        resp = await self.get(url, **kwargs)
        resp.raise_for_status()
        return resp.text

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> ReadOnlyClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()


class ReviewClient(ReadOnlyClient):
    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        verb = method.upper()
        if REVIEW_WRITES.fullmatch(f"{verb} {url}"):
            # A redirected POST can silently become a GET, which would look like success.
            return await self._client.request(verb, url, follow_redirects=False, **kwargs)
        return await super().request(method, url, **kwargs)

    async def write(self, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
        try:
            resp = await self.request(method, url, json=payload)
        except httpx.TransportError as exc:
            raise ReviewNotSent(
                f"no answer from the forge ({type(exc).__name__}). It may have gone through:"
                " check there before sending again"
            ) from exc
        if not resp.is_success:
            hint = ""
            if resp.status_code in (401, 403):
                hint = (" Sending needs a token that can write: `repo` or Pull requests:"
                        " Read and write on GitHub, `api` on GitLab.")
            raise ReviewNotSent(f"the forge said {resp.status_code}: {resp.text[:500]}{hint}")
        return resp.json() if resp.content else None
