# AGENTS.md — MonkeyTester-Plugin-Build-GitHub

## Purpose
`build-github`, a MonkeyTester build plugin for app repos on GitHub (github.com or GitHub
Enterprise Server): a GitHub-only copy of MonkeyTester-Plugin-Build-Local. It implements `BUILD_PLUGIN_API.md` (contract
`monkeytester-build-plugin`, kept in the MonkeyTester repo) and builds an app repo's branch on
its own host (Android and iOS on a Mac, Android only on Linux), then uploads the result to the
viewer. See README.md (setup, configuration, API) and SECURITY.md (threat model).

The one route that writes to GitHub is `POST /repos/<owner>/<repo>/tests` (optional capability
`write_tests`, contract_version stays 1): it opens a PR that adds a test recorded on the viewer's
Devices page (new `mt-record/...` branch, ONE commit via the git data API, never overwrites a file,
never merges). Forge calls go through `sources/github.py` (`api()` + the config token); no local
clone. Builds keep working with a read-only token; this route needs Contents + Pull requests write.
Keep its request/response/error codes identical to MonkeyTester-Plugin-Build-Local and the viewer's
`BUILD_PLUGIN_API.md`.

## Setup (do this first)
README.md → **Install** is the single source for dependencies. The code is Python 3.10+,
standard library only. With Nix, `nix run .` starts the plugin on :8095 and `nix run .#tests`
runs the tests.

## Tests
`nix run .#tests`, or `python3 -m unittest discover -s tests -v`. They use a fake GitHub and a fake
viewer in-process, so no real forge or viewer is contacted. GitHub here is a product feature (the
code host the plugin builds from), not where this repo is hosted.
`tests/fake_github.py` also fakes the write endpoints (git trees/commits/refs, pulls); only a repo's
`writers` may write, so the read-only-token path (403 `forbidden`) is covered.

## Keeping documentation up to date

Documentation is part of every change, not a follow-up.

- Any change to behavior, endpoints, request/response shapes, config keys, environment variables, ports, CLI flags, step syntax, setup or test commands must update the affected docs (README.md, SECURITY.md) in the same PR. A PR that changes such behavior without updating the docs is incomplete.
- Before opening a PR, re-read the docs that cover the code you touched and fix anything that is now stale, including examples and tables.
- Update this AGENTS.md yourself whenever the setup, test commands, workflow or project facts it states change. Do it as part of the change; never ask the user whether to update it.
- In the PR description, list the doc files you updated, or say why no doc change was needed.
- If the change affects anything the MonkeyTester website documentation describes (setup, ports, step syntax, plugins, security), add a "Website docs" line to the PR description naming what must change there; otherwise write "Website docs: no change".

## Hosting and review workflow
This repo isn't tied to one code host: it can live on GitHub, Gitea/Forgejo, GitLab, Bitbucket or a
mirror. Find the host from the remote you were asked to work against (`git remote -v`, usually
`origin`) and use that host's tools; the docs never assume one.

| Remote host | Review is called | CLI |
|---|---|---|
| github.com or GitHub Enterprise | pull request | `gh pr create` |
| Gitea / Forgejo | pull request | `tea pr create` |
| GitLab | merge request | `glab mr create` |
| Bitbucket | pull request | web UI or REST API |

- `master` changes only through a reviewed PR/MR that a maintainer merges. Never push to `master`
  and never merge your own PR/MR.
- Work on a feature branch in its own git worktree, based on the remote's `master`.
- CI is in `.github/workflows/`, which both GitHub Actions and Gitea Actions run. Its test job runs the same command as `nix run .#tests`; on a host without Actions, run that locally before opening the PR/MR.
- In docs, name sibling repos (e.g. MonkeyTester-Plugin-AI) instead of linking a host URL, link
  files in this repo with relative paths, and stick to CommonMark plus GFM tables and code
  fences (no host-only syntax such as `> [!NOTE]` callouts or `#123` autolinks).
