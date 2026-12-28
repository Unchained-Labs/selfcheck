# The read-only promise

selfcheck writes to a forge in exactly one case: you open **Send**, read what is
about to go out, and press the button. Everything else only reads. That is easy
to say and easy to get wrong, so here is how it is kept. The test suite asserts each point.

1. **Forge traffic.** Every GitHub and GitLab call — metadata, diffs, PR lists
   for wakeups — goes through `ReadOnlyClient`, which raises on any verb other
   than `GET`/`HEAD`.
   **Send** uses a separate `ReviewClient` whose allowlist holds the endpoints
   that submit a review and nothing else: it cannot merge, close, label or edit.
   Wakeups, watches and engines have no path to it. With a read-only token, the
   forge refuses a send as well.
2. **Git.** `workspace._git` refuses any subcommand outside a fixed allowlist;
   `push`, `commit`, `tag` and friends are not on it. Every mirror's push URL
   is pinned to `selfcheck://read-only`.
3. **Credentials.** Tokens reach git through `GIT_ASKPASS`, never a URL, and
   are stripped from every engine's environment.
4. **The engines.** Each runs in its most restrictive mode
   ([table](engines.md)); the API engines only get three read-only tools that
   refuse any path outside the checkout, symlinks included.
5. **The checkout.** Worktrees are `chmod`'ed read-only before an engine sees
   them.
6. **Local branches.** Read with `rev-parse`, `log`, `diff`, `merge-base`;
   reviewed from selfcheck's own mirror. The source repository is not written.
7. **Leaving selfcheck.** A note leaves only when you copy or send it. A send is
   pinned to the commit you looked at and refused if new commits landed; on
   GitLab, lines that would run as quick actions (`/merge`) are escaped.
8. **Your name on it.** `SELFCHECK_SEND_AS` pins the account a review may be sent
   from; with any other token it is refused. A review never credits a tool:
   "Generated with …" lines are removed, and text that still names an AI tool or
   model is refused, unless the change itself is about that tool.

Found a way around any of this? Please report it privately — see
[SECURITY.md](https://github.com/Unchained-Labs/selfcheck/blob/main/SECURITY.md).
