# Changelog fragments

Every pull request adds **its own small file here** instead of a line in
`blink_clip_downloader/CHANGELOG.md`. Two pull requests then never touch the same
lines, so merging one no longer makes the next one conflict. **Do not edit
`CHANGELOG.md` in a pull request** (the one exception is the empty heading `start` adds when the
version moves, below).

## The file

Name it `<TICKET>.<type>.md`, for example `BCD-82.bug.md`:

| Type         | Written under in CHANGELOG.md |
| ------------ | ----------------------------- |
| `bug`        | Bug fixes                     |
| `dependency` | Dependency Updates            |
| `release`    | Release Workflow              |

A second entry of the same type for one ticket is `BCD-82.bug.2.md`.

The file holds the text of the entry. Leave out the leading `- ` and the ticket
key; both are added from the file name. Write it as you would have written the
bullet, in the style of the entries already in `CHANGELOG.md`. It may run to
several lines or paragraphs, but no line may start with `#`.

```text
fixed the Library's clip player on phones, where Fullscreen could not be tapped. ...
```

becomes

```text
- BCD-75: fixed the Library's clip player on phones, where Fullscreen could not be tapped. ...
```

## What CI checks

The `Changelog` workflow validates every file in this directory on every pull
request. A pull request into a `feature-version-*` branch must also add one, with
three exceptions: it changes only files under `.github/`, it carries the
`skip-changelog` label, or it is the release assembly (it deletes fragments).

## When the version moves

Whoever bumps the version (see `CLAUDE.md`'s **Versioning**) also runs, from the repository
root:

```bash
python3 scripts/ci/changelog_fragments.py start            # version from config.yaml
python3 scripts/ci/changelog_fragments.py start --version 6.2.6
```

It adds an empty `## <version>` heading above the newest one in `CHANGELOG.md` (running it
again does nothing), so the section exists from the first commit of the release and the gate
described below never fails for a missing heading. This is the one change a pull request makes
to `CHANGELOG.md`. The `Changelog` workflow checks it: a pull request into a `feature-version-*`
branch that changes the version in `config.yaml` fails unless `CHANGELOG.md` has that version's
heading, and says to run `start`. Pull requests that do not move the version are never asked.
`build` (below) later writes the entries into that heading.

## At release time

From the repository root, once, on the release branch:

```bash
python3 scripts/ci/changelog_fragments.py build            # version from config.yaml
python3 scripts/ci/changelog_fragments.py build --version 6.2.5
```

This writes the fragments into `CHANGELOG.md` under `## <version>` (adding to the
section if it already exists), in ticket-number order, and deletes the fragment
files. Commit the result. Run it again and it has nothing to do.

**Do this before the release pull request to `main` is merged, and before the release is
published.** Home Assistant shows `CHANGELOG.md` when the add-on is updated; a fragment
left in this directory is never shown to anyone. Two checks stop that from happening
quietly (6.2.4 shipped with 20 fragments unassembled, which is why they exist):

```bash
python3 scripts/ci/changelog_fragments.py release          # the gate, runnable locally
```

It fails if any fragment is still here, or if the first `## ` section of `CHANGELOG.md` is
not the version in `config.yaml` or has no entries, and its message gives the exact `build --version`
command to run. The version always comes from `config.yaml`, so bump the add-on's version first;
`python3 scripts/ci/changelog_fragments.py versions` fails when any other place that holds the
version (`pyproject.toml`, `__version__`, the About dialog, the npm files) still says something else. The `Changelog` workflow runs both on
every pull request into `main` with `--advisory`, and `build.yaml` runs it (strict) before
building the image for a published release.

On the release pull request `release --advisory` does not fail for fragments that are still
here: it tries `build` in memory and prints a `::warning` with the command to run, because
pull requests keep merging into the release branch after any assembly. It still fails for
what `build` could not fix (a malformed or already-written fragment, a missing or empty
section for the version). A warning there means: assemble, then publish.

### Release checklist

1. Bump the version in every place (`CLAUDE.md`'s **Versioning**) and run `start`.
2. When the last pull request has merged into the release branch, run
   `python3 scripts/ci/changelog_fragments.py build`, then `release` and `versions`
   (all three must pass), and commit the result as its own change. If anything merges
   afterwards, run `build` again.
3. Open the release pull request into `main`. The `Changelog` check should show no warning.
4. Publish the release; `build.yaml` builds the image.

No workflow does step 2 for you: a push made with `GITHUB_TOKEN` does not start CI.

A fragment whose entry is already a bullet in `CHANGELOG.md` is an error (it would
be written twice); if you move an entry here, delete its old bullet from
`CHANGELOG.md` in the same pull request.

Check the files locally with `python3 scripts/ci/changelog_fragments.py check`.
