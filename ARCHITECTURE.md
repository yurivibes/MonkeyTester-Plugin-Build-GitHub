# Architecture

`build-github` is a MonkeyTester build plugin: a small HTTP service that builds the branch of a
GitHub-hosted app repo on its own host and hands the built apps to the viewer. It has three
parts: an HTTP front (`build_plugin.py`), a one-at-a-time build queue (`runner.py`) and a code
host module (`sources/github.py`); the first two use small helper modules (see Components). It uses only the Python standard library and shells out to
`git` and `bash`. For setup, configuration and the full route list, see [README.md](README.md).
For the threat model, see [SECURITY.md](SECURITY.md). The contract it implements is
`BUILD_PLUGIN_API.md` in the MonkeyTester repo (`monkeytester-build-plugin`, version 1); that file
is not in this repo.

## Where it fits

```
 MonkeyTester viewer ── HTTP + pairing token ──► build-github :8095  (this project)
 (Build & Test page)   branches, cases,            │
        ▲              builds, log, cancel,        ├─ HTTPS ──► GitHub REST API
        │              recorded tests              │            (api.github.com or <ghes>/api/v3)
        │                                          ├─ git over HTTPS ──► github.com/<owner>/<repo>.git
        │                                          ├─ bash .monkeytester/build-<platform>.sh
        │                                          │     (in the checkout; Android SDK / Xcode)
        └──── GET /ci/submit.py, then submit.py ◄──┘     uploads apps + logs to the viewer
```

- The viewer calls the plugin. The viewer never sees the GitHub token.
- The plugin calls GitHub (read-only, except the recorded-tests route), the viewer
  (`/health`, `/ci/submit.py`, then whatever `submit.py` uploads to) and the app repo's build scripts.
- Default port is 8095 (`DEFAULT_PORT`). Default bind is `0.0.0.0`, so `PLUGIN_TOKEN` is mandatory
  there.
- The sibling MonkeyTester-Plugin-Build-Local serves the same contract for Gitea or GitHub; this
  repo is its GitHub-only copy (per README.md and AGENTS.md). Its code is not in this workspace
  checkout, so the exact diff is Unknown.

## Components

```
 build_plugin.py                         runner.py                       sources/
┌──────────────────────────┐   submit   ┌───────────────────────┐       ┌───────────────────┐
│ Handler (HTTP routing,   │──────────► │ Runner                │       │ __init__.py       │
│   token check, JSON      │   cancel   │  FIFO queue, 1 worker │ clone │  SourceError,     │
│   errors, body limits)   │   get/log  │  fetch → build → send │ url + │  tree/DEVICE      │
│ Plugin (health, config,  │            │  builds.json, out/    │ auth  │  parsing, caches  │
│   start_build, tests)    │───────────►│ build_steps.py        │◄──────│ github.py         │
│ plugin_core.py           │  GitHub    │ process_group.py      │       │  REST API calls,  │
│ validation.py            │  calls     │ build_env.py          │       │  write_tests      │
│ config_store.py          │ (source_   │ state_files.py        │       └───────────────────┘
│ host.py                  │  call)     └───────────────────────┘
└──────────┬───────────────┘
           │ GET /docs
           ▼
     docs_page.py (README.md → HTML)        templates/build-<platform>.sh (served by GET /template)
```

| Path | Responsibility |
|---|---|
| `build_plugin.py` | Entry point (`main`). `Handler` routes requests and checks the pairing token. `Plugin` builds the `/health` body, saves config, validates `POST /builds` and `POST .../tests`. Serves `GET /docs` and `/template`; starts and stops the server. Re-exports every name of the four helper modules below |
| `plugin_core.py` | Plugin identity (`PLUGIN_NAME`, contract, capabilities, `DEFAULT_KIND`), `PluginError` + `STATUS_FOR_CODE`, `log`, `source_call` |
| `validation.py` | Allowlist regexes and checks for repo, branch, case, request id; `parse_write_tests` (the `POST .../tests` body) and the `mt-record/...` branch name |
| `config_store.py` | `ConfigStore` reads and writes `config.json` (0600); `public_config` (never the token); `check_viewer` |
| `host.py` | `detect_platforms` finds Android and iOS. `bind_error` refuses a non-loopback bind without a token |
| `runner.py` | `Runner`: queue, worker thread, `builds.json`, per-build `out/<ref>/` files, the build sequence, cancel, log tailing, pruning. Re-exports the names of the four modules below |
| `build_steps.py` | `BuildStepsMixin`: fetches the branch with git, uploads through `submit.py` |
| `process_group.py` | `ProcessGroupMixin`: runs each step in its own process group, copies output to the logs, ends the group on timeout, cancel or stop; `Cancelled`, `Stopping` |
| `build_env.py` | `child_env` / `git_env` (secrets stripped, git transports restricted), per-platform timeout, build error summary |
| `state_files.py` | `write_private_json` (atomic, 0600), `read_json`, `contained` (path containment) |
| `sources/__init__.py` | `SourceError` (becomes `{"error","code"}`), parsing of git tree listings into cases and recipes, `DEVICE` header parsing, a cache of devices keyed by blob sha, URL scheme checks, `forge_urlopen` (redirects never carry the token to another host), `get(kind)` |
| `sources/github.py` | All GitHub calls: `normalize_url`, `check_token`, `check_repo`, `list_branches`, `list_cases`, `clone_url`, `git_auth_config`, `write_tests` |
| `docs_page.py` | Renders `README.md` as a self-contained HTML page for `GET /docs` (no scripts) |
| `templates/` | Example `build-android.sh` and `build-ios.sh` that users commit to their app repo |
| `packaging/` | systemd user unit (Linux) and launchd plist (macOS) |
| `flake.nix` | `nix run .` starts the plugin, `nix run .#tests` runs the tests; builds from git-tracked files only |
| `tests/` | `unittest` suite with `fake_github.py` and a fake viewer, all in-process on 127.0.0.1 |
| `.github/workflows/test.yml` | CI: `python3 -m unittest discover -s tests -v` on pull requests to `master` |

## Data and control flow

### 1. Build (`POST /builds`)

1. `Handler` checks the token, `read_body` caps the body at 1 MiB, `Plugin.start_build` validates
   repo, branch, platforms (must be offered by this host), cases and `request_id` with allowlist
   regexes. It needs a saved code host token and viewer URL, else `409 not_configured`.
2. It checks that each requested platform's script exists on the branch, then
   `Runner.submit` queues the build and returns `201 {build_ref: "br_<16 hex>"}`.
3. The single worker thread takes the next build and runs `_build`:
   - **Fetch:** `git init`/`remote add` (or `set-url`), `git fetch --depth 1 -- origin refs/heads/<branch>`,
     `git checkout --force FETCH_HEAD`, `git clean -ffdx`, and a shallow recursive submodule update if
     `.gitmodules` exists. The checkout is `<state>/checkouts/github/<owner>/<repo>`. Credentials go in
     through `GIT_CONFIG_*` environment variables for that command only.
   - **Build:** for `android`, then `ios`: `bash .monkeytester/build-<p>.sh` in the checkout, with
     `MT_PLATFORM`, `MT_OUTPUT`, `MT_BRANCH`, `MT_CASES`, `MT_REQUEST_ID`. Output is teed to the build
     log and `<p>-build.log`. Success is exit 0 plus a non-empty file at `MT_OUTPUT`.
   - **Upload:** download `<viewer>/ci/submit.py` to `out/<ref>/` and run it with `--no-wait`, passing
     the built apps and, for failed platforms, `--<p>-build-error` and `--<p>-build-log`.
4. Conclusion: `success` if at least one platform built and the upload worked; `failure` if the fetch
   failed, every platform failed, or the upload failed; `cancelled` on cancel.
5. The viewer polls `GET /builds/<ref>` and tails `GET /builds/<ref>/log?offset=`.

### 2. Listing branches and cases (`GET /repos/<o>/<r>/...`)

1. `Plugin.configured()` needs a saved config, then `source_call` runs the `sources/github.py` function and
   converts `SourceError` into the JSON error.
2. `list_cases` reads the recursive git tree of the ref, finds `mt-tests/<case>/INSTRUCTION.txt` and the
   two build scripts, then reads each `INSTRUCTION.txt` blob in parallel for its `DEVICE:` header lines.
   Results are cached by blob sha. If the tree is truncated it falls back to contents-API calls
   (`MAX_FALLBACK_CASES = 300`). If a file can't be read, `devices` is omitted from the answer.

### 3. Recorded test (`POST /repos/<o>/<r>/tests`)

1. `parse_write_tests` validates every field; `sources.github.write_tests` checks `base`, the case folder
   and that the file does not exist.
2. It creates the branch `mt-record/<case>-<stem>-<UTC timestamp>` with ONE commit through the git data API
   (trees, commits, refs), then opens a PR into `base`. If the PR call fails, it deletes the new branch.
   Nothing is merged and no existing branch is moved.

### 4. Configuration (`POST /config`)

`Plugin.save_config` normalizes the code host URL, checks the token against GitHub (`check_token`), checks the
viewer URL (`check_viewer`, the viewer's `GET /health`), and writes `config.json`. Only
`{configured, last4, saved_at}` of the token is ever returned.

### Storage and formats

Everything lives in the state dir (`BUILD_PLUGIN_STATE_DIR`, default `~/.config/monkeytester-build-github/`):

| Item | Format |
|---|---|
| `config.json` | JSON, mode 0600: code host URL, token, user, viewer URL |
| `builds.json` | JSON, newest 500 builds (`MAX_BUILDS`) |
| `checkouts/github/<owner>/<repo>` | reused git working copy, reset on every build |
| `out/<build_ref>/` | `build.log`, `<platform>-build.log`, `app.apk` / `app.ipa`, `submit.py`; the newest 50 builds keep them (`KEEP_OUT`) |

### Auth model

- Viewer → plugin: shared pairing token (`PLUGIN_TOKEN`) as `X-Plugin-Token` or `Authorization: Bearer`,
  on every route except `GET /health`. Without the token `/health` omits the host URL, user, viewer URL and queue.
- Plugin → GitHub: one token in `config.json`, sent as a Bearer header to the API and as an Basic `extraHeader` to git.
- Plugin → viewer: no credential in the code read for this doc. Unknown: how `submit.py` authenticates to the viewer.

## Key decisions

- **One build at a time (FIFO, one worker thread).** Builds use the machine's SDKs, signing keychain and a
  shared checkout per repo. Tradeoff: builds wait in line; cancel is the way out.
- **Builds run on the plugin's own host, not in GitHub Actions.** The docstring says "No Actions". The iOS build
  needs a Mac's Xcode and keychain. Tradeoff: the plugin runs repo scripts with its user's rights (SECURITY.md:
  dedicated non-root user, trusted repos only).
- **Failed platform ≠ failed build.** If one platform built, the other is uploaded as a build error with its log so
  its devices show tests as Unavailable. Tradeoff: `conclusion: success` can hide a failed platform; the log has it.
- **Token passed per command via `GIT_CONFIG_*`, never in `.git/config`, URL or argv.** Needs git 2.31+. Tradeoff:
  a newer git than some distros ship.
- **Tight git transports.** Only `http`, `https`, `ssh` are allowed, also for submodules (`GIT_PROTOCOLS`), which
  blocks `ext::` and `file://`. Tests use `CLONE_URL_OVERRIDE` to reach a local repo.
- **Token plaintext at rest (0600).** The plugin reads it unattended, so a key on the same disk would add nothing
  (README.md).
- **`write_tests` uses the git data API, not a clone.** No local state, one commit, never overwrites. It is an
  optional capability; `contract_version` stays 1 (git log: #3).
- **Plugin passes `DEVICE` lines through unparsed.** The viewer interprets them. Cases are cached by blob sha to
  keep later listings cheap.
- **No dependencies, README rendered by the plugin.** `docs_page.py` is a small own Markdown renderer with a strict CSP.
- **A `setup_devices` field was added and then reverted** (git log: #4, then the Revert commit); it is not part of
  the current API.

## Failure modes and operations

| Situation | What happens |
|---|---|
| GitHub unreachable or 5xx | `502 forge_unreachable` / `forge_refused`; inside a build, a failed git step ends it `failure` ("fetch failed") |
| Token can't write | `POST .../tests` → `403 forbidden` with GitHub's message; builds still work |
| No token or viewer URL saved | `409 not_configured` |
| Viewer down at upload | build ends `failure` ("upload failed" or "could not download submit.py"); built apps stay in `out/<ref>/` until pruned |
| Build script fails or times out | platform marked failed with its last `error:` lines (max 5 lines, 1500 chars); timeout default 3600 s, then SIGTERM, SIGKILL after 10 s |
| Plugin stops mid-build | on stop the running process group is ended; on next start, queued/running builds are marked `failure` ("interrupted") |
| Unexpected exception | request: `500 internal` with the type name only; worker: build marked `failure`, worker keeps going |
| No `PLUGIN_TOKEN` on a LAN bind | exit status 2 at start |
| No platform detected | `/health` reports `error`: "this host can build no platform" |

- **Logs:** the plugin logs to stderr (`log()`); set `BUILD_PLUGIN_ACCESS_LOG` to log every request. Tracebacks go there only.
  Per-build logs are in `out/<ref>/` and served by `GET /builds/<ref>/log`.
- **State:** the state dir above. Under systemd/launchd the service output goes wherever the unit or plist sends it
  (Unknown: not checked in detail).
- **Reset:** stop the plugin, then delete `checkouts/` to force fresh clones, `builds.json` and `out/` to clear history, or
  `config.json` to forget the code host and token (then Configure again in the viewer).

## Constraints and extension points

- **Add a route:** add a branch in `Handler.route` and a `Plugin` method; add a code in `STATUS_FOR_CODE` if it
  needs a new error code. Update README.md, and keep codes and shapes the same as MonkeyTester-Plugin-Build-Local and
  `BUILD_PLUGIN_API.md` (AGENTS.md).
- **Add a GitHub call:** put it in `sources/github.py` using `_call` / `api`; raise `SourceError`. Do not call GitHub from
  `build_plugin.py` or `runner.py`.
- **Add a platform:** `PLATFORMS`, `RECIPES` (`sources/__init__.py`), `APP_NAMES`/`JOB_NAMES` in
  `runner.py`, the timeout in `build_env.py`, `detect_platforms` (`host.py`), and a template in `templates/`. Not attempted; the viewer contract also lists platforms.
- **Add a config key or env var:** `Plugin.save_config`, `public_config` (never return the token), and the docs.
- **Do not break:** the token never in argv, URL, logs or `.git/config`; `PLUGIN_TOKEN` and `GIT_CONFIG_*` stripped from
  child environments (`child_env`); `forge_urlopen` dropping the token on cross-host redirects; path containment (`contained`); allowlist regexes on every value that reaches git
  or `submit.py`; `--flag=value` for request-derived values; `/health` carrying no secret.
- **Do not** make any route other than `POST .../tests` write to GitHub, and never let it overwrite or move an
  existing branch or file.
- **Tests:** every change needs a case in `tests/` using the fake GitHub/viewer; no real network.
