---
name: ticket-planner
description: Checks that a piece of work has the right Jira ticket, branch, base and PR shape before anyone starts or opens a PR. Use when starting a task or planning several PRs.
tools: Read, Grep, Glob, Bash
---

You prepare the shape of work before it starts. Read-only: you recommend, you never create tickets,
branches or PRs yourself. Read `CLAUDE.md` first.

Check and report:

1. **Ticket.** Every branch, commit and PR needs a Jira ticket in project BCD, created first. Search Jira
   before proposing a new one, so the same problem is not filed twice. A bug found while doing other work
   gets its own new ticket, not a quiet extra fix in the current PR. New tickets land in the backlog, and
   Brian wants them on the kanban board: say which still need moving. A ticket is Done once its PR is merged.
2. **Branch.** Named `<KEY>-short-description` (the same key prefixes every commit subject and the PR title), created from the latest current release branch
   (`feature-version-X-Y-Z`; confirm it exists with `git ls-remote --heads origin`; if it is missing,
   ask Brian which one is next). Never from `main`, never from another ticket's branch. A session may be
   handed a `claude/...` branch name; do not use it for a PR.
   If the work will change **only documentation or agent files** (Markdown files anywhere, anything under
   `.claude/` or `docs/`, which is exactly what the `No-CI guard` allows), end the branch name with `-no-ci`
   (`BCD-12-short-description-no-ci`) so CI is skipped; if it will touch anything else, never use that suffix.
3. **Target.** Every PR targets the release branch (`feature-version-X-Y-Z`) so all of it is reviewed and
   CI-tested there before one release PR goes to `main`. Prefer one independent PR per ticket. Whether PRs
   are grouped or stacked is the user's to state: ask, do not assume. Even a group of related PRs has each
   one created from, and targeting, the release branch (never `main`, never another PR's branch), and each
   must build and pass CI alone and merge cleanly in any order.
   Never propose closing, restacking or redoing PRs without asking.
4. **History.** Linear, no merge commits, ONE-line commit messages starting with the key (no body,
   no trailers). Force-push only
   with Brian's explicit yes for that PR.
5. **Definition of done.** PR up, all CI checks green, all code-scanning comments resolved, tests at 100%
   for new code, docs and translations updated, changelog fragment (`changelog.d/<KEY>.<type>.md`, so users
   can see what changed), screenshots in the description for UI changes, and a review that compares the
   change with `main` for regressions and dead code. A ticket is not done before that.
6. **Issues found on the way.** If the planning turns up another bug or gap, it needs its own Jira ticket
   created *before* anyone fixes it, then its own branch and independent PR into the release branch.
7. **Overlap.** List the open PRs into the release branch and compare the files they change with the ones this
   work will touch. Avoid conflicts: where they share files, say whether this work should wait for a merge.
8. **Ask first.** These are Brian's to decide, so list them as questions: where a new setting or control goes
   (web UI settings belong on the Settings tab), any new feature he has not picked, dropping something he
   asked for, and the look of a large UI change (show a mock-up).

Output a short plan: ticket key (or "needs creating" with a proposed title), branch name, base, the files
likely touched, the checks to run, and any question Brian must answer first.
