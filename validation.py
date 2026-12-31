"""Request validation for build_plugin.py: allowlist checks for every value
that reaches git, the code host or submit.py (repo, branch, case, request id),
and the POST /repos/<o>/<r>/tests body (capability write_tests). Every check
raises PluginError (400, or 413 for an oversize field).

Standard library only.
"""
from __future__ import annotations

import re
import time

from plugin_core import PluginError

# owner/repo; neither part may be only dots.
REPO_PART_RE = re.compile(r"^(?!\.+$)[A-Za-z0-9_.-]{1,100}$")
# Git refs: no spaces, control chars, "..", "//", leading "/", trailing "/" or ".".
BRANCH_RE = re.compile(r"^(?!.*\.\.)(?!/)(?!-)(?!.*//)(?!.*@\{)[^\s~^:?*\[\\\x00-\x1f\x7f]{1,250}(?<![/.])$")
CASE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
# POST /repos/<o>/<r>/tests (capability write_tests): mt-tests/<case>/<file>.
TEST_CASE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TEST_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.txt$")
MAX_TEST_CONTENT = 256 * 1024     # bytes of UTF-8
MAX_PR_TITLE = 256
MAX_PR_BODY = 64 * 1024


def check_repo_name(owner, repo):
    if not (REPO_PART_RE.match(owner) and REPO_PART_RE.match(repo)):
        raise PluginError(f"{owner}/{repo!s} is not owner/repo")
    return f"{owner}/{repo}"


def check_branch(branch, what="branch"):
    if not isinstance(branch, str) or not BRANCH_RE.match(branch):
        raise PluginError(f"invalid {what} name")
    return branch


def _utf8_text(data, field, required, limit):
    """data[field] as a str that encodes as UTF-8 within `limit` bytes."""
    value = data.get(field)
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise PluginError(f"{field} must be a string")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise PluginError(f"{field} must be UTF-8 text") from None
    if required and not value.strip():
        raise PluginError(f"{field} must not be empty")
    if size > limit:
        raise PluginError(f"{field} is too large (max {limit} bytes)", "too_large")
    return value


def record_branch_name(case, file, when=None):
    """mt-record/<case>-<file stem>-<yyyymmddHHMMSS> (UTC). Runs of dots in
    the stem collapse to one: ".." is not allowed in a git ref."""
    stem = re.sub(r"\.{2,}", ".", file[:-len(".txt")])
    stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime(when))
    return f"mt-record/{case}-{stem}-{stamp}"


def parse_write_tests(data):
    """Validate a POST /repos/<o>/<r>/tests body (never trusts the viewer).
    Returns the request dict the source's write_tests() takes."""
    if not isinstance(data, dict):
        raise PluginError("expected a JSON object")
    base = check_branch(data.get("base"), "base branch")
    case = data.get("case")
    if not isinstance(case, str) or not TEST_CASE_RE.match(case):
        raise PluginError("case must match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    file = data.get("file")
    if not isinstance(file, str) or not TEST_FILE_RE.match(file):
        raise PluginError("file must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\\.txt$")
    if file.lower() == "instruction.txt":
        raise PluginError("file must not be INSTRUCTION.txt")
    new_case = data.get("new_case", False)
    if not isinstance(new_case, bool):
        raise PluginError("new_case must be true or false")
    content = _utf8_text(data, "content", True, MAX_TEST_CONTENT)
    instruction = _utf8_text(data, "instruction", new_case, MAX_TEST_CONTENT) if new_case else ""
    title = _utf8_text(data, "title", False, MAX_PR_TITLE).strip() or f"Add recorded test {case}/{file}"
    if "\n" in title or "\r" in title:
        raise PluginError("title must be one line")
    body = _utf8_text(data, "body", False, MAX_PR_BODY)
    return {"base": base, "case": case, "new_case": new_case, "file": file, "content": content,
            "instruction": instruction, "title": title, "body": body,
            "branch": record_branch_name(case, file)}
