# Contribing to Development of Blink Clip Downloader

## We welcome community contributions!

If you have ideas for improvements, bug fixes, or new features,
feel free to open a pull request with the changes and it will
be reviewed by the repository owner and if accepted, it will
be merged into the main branch and a new release will be cut
with the contributions included. Make sure to include what the
contribution does and how it can improve the overall app.

Please note that this app is meant for home assistant OS,
not the containerized version or any other version of Home Assistant.
However, the app may work just fine with the other version types
but the main target of this app is the home assistant operating
system.

## Instructions for contributions

To contribute, fork the repository, make your changes and then
push them up. Then create a pull request and your changes will be
reviewed and approved or rejected.

CI scans every pull request with SonarCloud. If your change introduces new
SonarCloud issues, the `SonarCloud Issues` job fails and lists each one (rule,
file and line, message) in its log and summary, along with any security
hotspots still to review, so there is no need to open sonarcloud.io to see what
to fix. (Pull requests from forks cannot use the repository's SonarCloud token,
so that job is skipped for them.)

Every branch, commit and pull request carries a Jira key from the project's BCD
project (`BCD-12-short-name`, `BCD-12 Short message`), and a commit message is
one line. A pull request is based on and targets the current release branch
(`feature-version-X-Y-Z`), never `main` and never another pull request's branch,
so it can be merged on its own. If you find another problem while working, open
or ask for a separate ticket and pull request for it. A branch that changes only
documentation (Markdown files, `.claude/` or `docs/`) ends in `-no-ci`
(`BCD-12-short-name-no-ci`) so CI is skipped; use it for nothing else.

Every pull request that changes more than CI files adds a **changelog
fragment**: one small file under `changelog.d/`, named `<TICKET>.<type>.md`
(for example `changelog.d/BCD-82.bug.md`). `<type>` is `feature`, `notice` (something
to know before updating), `improvement`, `bug`, `dependency` or `release`, and the file
holds one line of at most 220 characters in plain words; the detail belongs in the pull
request. Do not
edit `blink_clip_downloader/CHANGELOG.md` yourself: the fragments are assembled
into it at release time, which is what stops every pull request from conflicting
with the one merged before it. The `Changelog` check fails a pull request into a
release branch that has none; `changelog.d/README.md` has the details, and a
pull request that truly needs no entry can carry the `skip-changelog` label.
Before the release pull request into `main`, assemble the fragments once the last
pull request has merged (`python3 scripts/ci/changelog_fragments.py build`, then
`release` and `versions`, committed on the release branch). The check on the release
pull request only warns while fragments are left, because pull requests keep merging
into the release branch after an assembly; `build.yaml` refuses to publish an image
for a release that has any, because Home Assistant shows `CHANGELOG.md` and not
`changelog.d/` when users update.

To assemble the fragments before merging the release pull request, comment
`@claude assemble the changelog` on it (owner or collaborators with write access
only): a workflow builds them into `CHANGELOG.md` and commits the result to the
release branch, then starts CI on that commit. If that is not working, run
`python3 scripts/assemble_changelog.py` from a checkout of the release branch: it
lists the fragments it found, asks before building and checks the result; add
`--commit` to commit it as one line, then merge that branch into the release
branch with a pull request. `changelog.d/README.md` has the details.

Two more checks run on every pull request and report under the repository's
Security > Code scanning tab: **CodeQL** (security and code quality analysis of
the Python and TypeScript code and of the workflow files) and **Workflow
security**, which runs [zizmor](https://docs.zizmor.sh) over `.github/workflows`
and fails on any finding. Run the same audit locally with
`uvx --no-build zizmor@1.34.0 .github/workflows`. Actions are pinned to a full
commit SHA with the version in a trailing comment, jobs ask for the least
permission they need, and a checkout does not keep its credentials. CodeQL runs
as a workflow, so GitHub's "default setup" for code scanning has to stay off.

## Local testing without a Home Assistant OS install

Running `docker run` against the built image directly fails with
`FileNotFoundError: Options file not found: /data/options.json` — under real
HA OS, the Supervisor writes that file and bind-mounts `/data`/`/share`
before starting the container; a bare `docker run` doesn't do either. Use
`blink_clip_downloader/local-test/run.sh` instead: it builds the image and
runs it with local `data`/`share` directories mounted the same way HA would.
First run creates `local-test/data/options.json` from
`local-test/options.json.example` for you to fill in with real Blink
credentials; re-run the script after editing it. Ingress and
Supervisor/Core-API-dependent features (HA notifications, `watch_ha_events`)
aren't available this way, but the web UI (`http://localhost:8099`),
polling/downloads, and AI analysis all work identically. This is a quick
inner-dev-loop check, not a substitute for testing on a real HA OS VM before
opening a PR.
