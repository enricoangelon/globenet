#!/usr/bin/env python3
# Copyright 2026 The Globenet Authors
# SPDX-License-Identifier: BSD-3-Clause
"""Globenet patch-series tool.

Globenet is upstream Chromium plus the patches listed in patches/series and
the new files under overlay/. This tool keeps that series healthy as Chromium
moves on. It needs only Python 3.9+ and git.

Commands that work anywhere (no Chromium checkout needed; they download only
the files the patches touch):

  latest               newest Chromium version on a release channel
  check                does the series apply cleanly to a Chromium version?
  rebase               3-way rebase the series onto another Chromium version

Commands for a full Chromium checkout (macOS build host):

  fetch                check out Chromium at the pinned version (depot_tools)
  apply                copy the overlay and apply the series, one commit each
  export               write those commits back to patches/ after you edit them
  reset                drop every Globenet commit from the checkout

Build helpers:

  availability-report  turn clang -Wunguarded-availability output into a
                       worklist of APIs that are newer than macOS 10.13
"""

from __future__ import annotations

import argparse
import ast
import base64
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCHES_DIR = ROOT / "patches"
SERIES_FILE = PATCHES_DIR / "series"
OVERLAY_DIR = ROOT / "overlay"
VERSION_FILE = ROOT / "chromium_version.txt"

CHROMIUM_SRC_URL = "https://chromium.googlesource.com/chromium/src"
VERSION_API = ("https://versionhistory.googleapis.com/v1/chrome/platforms/mac/"
               "channels/{channel}/versions?pageSize=1")
CHANNELS = ("stable", "extended", "beta", "dev", "canary")
USER_AGENT = "globenet-patch-tool"

# Every commit this tool makes in a checkout starts with this prefix; that is
# how apply/export/reset find them again.
COMMIT_PREFIX = "[globenet] "
OVERLAY_SUBJECT = COMMIT_PREFIX + "overlay"

_BOT = "Globenet Patch Tool"
_BOT_EMAIL = "patch-tool@globenet.invalid"
GIT_ENV = {
    "GIT_AUTHOR_NAME": _BOT,
    "GIT_AUTHOR_EMAIL": _BOT_EMAIL,
    "GIT_COMMITTER_NAME": _BOT,
    "GIT_COMMITTER_EMAIL": _BOT_EMAIL,
    # rebase_series() reads git's messages, so keep them in English.
    "LC_ALL": "C",
    "LANGUAGE": "",
}
GIT_CONFIG = [
    "-c", "core.autocrlf=false",
    "-c", "core.quotePath=false",
    "-c", "commit.gpgsign=false",
    "-c", "init.defaultBranch=main",
    "-c", "advice.detachedHead=false",
    "-c", "merge.conflictStyle=diff3",
]
# One diff format everywhere, so a refreshed patch only differs from the old
# one where the code really moved.
DIFF_ARGS = [
    "--no-color", "--no-ext-diff", "--no-renames", "--binary", "--full-index",
    "--diff-algorithm=myers", "--indent-heuristic", "-U3", "-O/dev/null",
]

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+\.\d+$")


class ToolError(Exception):
    pass


# --------------------------------------------------------------------------
# small helpers

def log(msg: str = "") -> None:
    print(msg, file=sys.stderr, flush=True)


def git(args, cwd, *, check=True, isolated=False, input_bytes=None):
    env = dict(os.environ, **GIT_ENV)
    if isolated:
        # Scratch repos must not pick up the user's diff/merge settings.
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_NOSYSTEM"] = "1"
    proc = subprocess.run(["git", *GIT_CONFIG, *args], cwd=cwd, env=env,
                          input=input_bytes, capture_output=True)
    if check and proc.returncode != 0:
        raise ToolError("git %s failed in %s:\n%s" % (
            " ".join(args), cwd,
            (proc.stderr or proc.stdout).decode(errors="replace").strip()))
    return proc


def out(proc) -> str:
    return proc.stdout.decode(errors="replace")


def version_key(version: str) -> tuple:
    if not VERSION_RE.match(version):
        raise ToolError(f"not a Chromium version: {version!r}")
    return tuple(int(x) for x in version.split("."))


def read_pinned_version() -> str:
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    version_key(version)
    return version


# --------------------------------------------------------------------------
# patches and the series

_DIFF_HEADER_RE = re.compile(r"^diff --git (\S+) (\S+)$", re.M)
_INDEX_MODE_RE = re.compile(r"^index [0-9a-f]+\.\.[0-9a-f]+ (\d{6})$")
_OLD_MODE_RE = re.compile(r"^old mode (\d{6})$")


@dataclass
class Patch:
    name: str               # path relative to patches/
    header: str             # free text before the first "diff --git"
    body: str               # the diff itself
    files: list = field(default_factory=list)   # src-relative paths
    modes: dict = field(default_factory=dict)   # path -> pre-image mode

    @property
    def path(self) -> Path:
        return PATCHES_DIR / self.name


def parse_patch(name: str, text: str) -> Patch:
    start = re.search(r"^diff --git ", text, re.M)
    if not start:
        raise ToolError(f"{name}: no 'diff --git' section found")
    header, body = text[:start.start()], text[start.start():]
    patch = Patch(name=name, header=header, body=body)
    current = None
    for line in body.splitlines():
        if line.startswith("diff --git "):
            if line.startswith('diff --git "'):
                raise ToolError(f"{name}: quoted paths are not supported: {line}")
            m = _DIFF_HEADER_RE.match(line)
            if not m or not m.group(1).startswith("a/") or not m.group(2).startswith("b/"):
                raise ToolError(f"{name}: unexpected diff header: {line}")
            a, b = m.group(1)[2:], m.group(2)[2:]
            if a != b:
                raise ToolError(f"{name}: renames are not supported ({a} -> {b}); "
                                "regenerate the patch with --no-renames")
            current = a
            patch.files.append(a)
            continue
        if current is None:
            continue
        m = _INDEX_MODE_RE.match(line) or _OLD_MODE_RE.match(line)
        if m:
            patch.modes[current] = m.group(1)
    return patch


def load_patch(name: str) -> Patch:
    path = PATCHES_DIR / name
    if not path.is_file():
        raise ToolError(f"series lists {name}, but {path} does not exist")
    with open(path, encoding="utf-8", newline="") as f:
        return parse_patch(name, f.read())


def read_series() -> list:
    names = []
    for raw in SERIES_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            names.append(line)
    if len(set(names)) != len(names):
        raise ToolError("patches/series lists a patch twice")
    return names


def load_series() -> list:
    return [load_patch(n) for n in read_series()]


def write_patch(patch: Patch, body: str) -> None:
    patch.path.parent.mkdir(parents=True, exist_ok=True)
    with open(patch.path, "w", encoding="utf-8", newline="") as f:
        f.write(patch.header + body)


def overlay_files() -> list:
    if not OVERLAY_DIR.is_dir():
        return []
    return sorted(p.relative_to(OVERLAY_DIR).as_posix()
                  for p in OVERLAY_DIR.rglob("*") if p.is_file())


# --------------------------------------------------------------------------
# DEPS: which repository owns a path

@dataclass
class Dep:
    prefix: str   # src-relative directory, e.g. third_party/angle
    repo: str     # e.g. https://chromium.googlesource.com/angle/angle
    rev: str      # commit


class _Unsupported(Exception):
    pass


def _eval_deps_node(node):
    """Evaluates the small Python subset DEPS files use, without exec()."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Dict):
        result = {}
        for k, v in zip(node.keys, node.values):
            if k is None:
                raise _Unsupported("dict unpacking")
            try:
                result[_eval_deps_node(k)] = _eval_deps_node(v)
            except _Unsupported:
                result[_eval_deps_node(k)] = None
        return result
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval_deps_node(e) for e in node.elts]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _eval_deps_node(node.left) + _eval_deps_node(node.right)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("Var", "Str") and len(node.args) == 1
            and not node.keywords):
        arg = _eval_deps_node(node.args[0])
        return "{%s}" % arg if node.func.id == "Var" else arg
    raise _Unsupported(type(node).__name__)


def parse_deps(text: str) -> list:
    scope = {}
    for stmt in ast.parse(text).body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
                and stmt.targets[0].id in ("vars", "deps")):
            scope[stmt.targets[0].id] = _eval_deps_node(stmt.value)
    variables = scope.get("vars") or {}

    def expand(s: str) -> str:
        for _ in range(10):
            new = re.sub(r"\{(\w+)\}",
                         lambda m: str(variables.get(m.group(1), m.group(0))), s)
            if new == s:
                break
            s = new
        return s

    deps = []
    for key, value in (scope.get("deps") or {}).items():
        if not isinstance(key, str) or not key.startswith("src/"):
            continue
        url = value
        if isinstance(value, dict):
            if value.get("dep_type", "git") != "git":
                continue
            url = value.get("url")
        if not isinstance(url, str):
            continue
        url = expand(url)
        if "@" not in url:
            continue
        repo, rev = url.rsplit("@", 1)
        if repo.endswith(".git"):
            repo = repo[:-4]
        deps.append(Dep(prefix=key[len("src/"):].rstrip("/"), repo=repo, rev=rev))
    deps.sort(key=lambda d: len(d.prefix), reverse=True)
    return deps


def owning_dep(deps: list, path: str):
    for dep in deps:
        if path.startswith(dep.prefix + "/"):
            return dep
    return None


def patch_prefix(patch: Patch, deps: list) -> str:
    """The repository a patch belongs to ('' = chromium/src itself)."""
    prefixes = {(owning_dep(deps, f).prefix if owning_dep(deps, f) else "")
                for f in patch.files}
    if len(prefixes) != 1:
        shown = ", ".join(sorted(p or "chromium/src" for p in prefixes))
        raise ToolError(f"{patch.name} touches more than one repository ({shown}); "
                        "split it so each patch stays in one repository")
    return prefixes.pop()


# --------------------------------------------------------------------------
# downloading single files from Gitiles

def http_get(url: str, retries: int = 5):
    """Returns the body, or None on 404."""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=90) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise ToolError(f"GET {url}: HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == retries - 1:
                raise ToolError(f"GET {url}: {e}")
        time.sleep(2 * 2 ** attempt)
    raise ToolError(f"GET {url}: giving up")


def gitiles_file(repo: str, rev: str, path: str):
    url = "%s/+/%s/%s?format=TEXT" % (
        repo, urllib.parse.quote(rev, safe="/"), urllib.parse.quote(path))
    data = http_get(url)
    return None if data is None else base64.b64decode(data)


class Upstream:
    """One Chromium release, read file by file from chromium.googlesource.com."""

    def __init__(self, version: str):
        version_key(version)
        self.version = version
        self.src_rev = f"refs/tags/{version}"
        deps_text = gitiles_file(CHROMIUM_SRC_URL, self.src_rev, "DEPS")
        if deps_text is None:
            raise ToolError(f"Chromium {version} has no tag on chromium.googlesource.com")
        self.deps = parse_deps(deps_text.decode("utf-8"))

    def fetch(self, path: str):
        dep = owning_dep(self.deps, path)
        if dep is None:
            return gitiles_file(CHROMIUM_SRC_URL, self.src_rev, path)
        return gitiles_file(dep.repo, dep.rev, path[len(dep.prefix) + 1:])

    def fetch_many(self, paths) -> dict:
        paths = sorted(set(paths))
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return dict(zip(paths, pool.map(self.fetch, paths)))


# --------------------------------------------------------------------------
# the engine: a scratch repo that holds only the files the series touches

class Scratch:
    def __init__(self, path: Path):
        self.path = path
        self.git(["init", "-q"])

    def git(self, args, check=True):
        return git(args, self.path, check=check, isolated=True)

    def write(self, files: dict, modes: dict) -> None:
        for rel, data in files.items():
            target = self.path / rel
            if data is None:
                if target.exists():
                    target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.git(["add", "-A"])
        for rel, mode in modes.items():
            if mode == "100755" and files.get(rel) is not None:
                self.git(["update-index", "--chmod=+x", "--", rel])

    def commit(self, message: str) -> str:
        self.git(["commit", "-q", "--allow-empty", "--no-verify", "-m", message])
        return out(self.git(["rev-parse", "HEAD"])).strip()

    def apply(self, patch: Patch):
        return self.git(["apply", "--index", "--whitespace=nowarn", str(patch.path)],
                        check=False)

    def diff(self, a: str, b: str) -> str:
        return out(self.git(["diff", *DIFF_ARGS, "--src-prefix=a/",
                             "--dst-prefix=b/", a, b]))


def _all_modes(patches) -> dict:
    modes = {}
    for p in patches:
        for f, m in p.modes.items():
            modes.setdefault(f, m)
    return modes


@dataclass
class Result:
    patch: str
    status: str            # ok | refreshed | conflict | obsolete | failed
    detail: str = ""
    body: str = ""


def check_series(patches, files: dict) -> list:
    """Applies the series strictly (no 3-way) on top of `files`."""
    results = []
    with tempfile.TemporaryDirectory(prefix="globenet-check-") as tmp:
        repo = Scratch(Path(tmp))
        repo.write(files, _all_modes(patches))
        repo.commit("upstream")
        for p in patches:
            proc = repo.apply(p)
            if proc.returncode == 0:
                repo.commit(COMMIT_PREFIX + p.name)
                results.append(Result(p.name, "ok"))
            else:
                results.append(Result(p.name, "failed",
                                      proc.stderr.decode(errors="replace").strip()))
    return results


def rebase_series(patches, old_files: dict, new_files: dict) -> list:
    """Replays every patch onto `new_files` with a real 3-way merge.

    The series is first applied to `old_files` (the version it was written
    for), one commit per patch, and then each commit is cherry-picked onto the
    new upstream. Git sees the full before/after of upstream's changes, so
    moved context and nearby edits merge on their own; only real overlaps
    come back as conflicts.
    """
    results = []
    with tempfile.TemporaryDirectory(prefix="globenet-rebase-") as tmp:
        repo = Scratch(Path(tmp))
        modes = _all_modes(patches)
        repo.write(old_files, modes)
        base_old = repo.commit("upstream (old)")
        commits = []
        for p in patches:
            proc = repo.apply(p)
            if proc.returncode != 0:
                raise ToolError(
                    f"{p.name} does not apply to the version it is pinned to; "
                    f"run 'check' and fix it first:\n"
                    f"{proc.stderr.decode(errors='replace').strip()}")
            commits.append(repo.commit(COMMIT_PREFIX + p.name))

        repo.git(["checkout", "-q", "-B", "upstream", base_old])
        repo.write(new_files, modes)
        repo.commit("upstream (new)")

        for p, sha in zip(patches, commits):
            proc = repo.git(["cherry-pick", sha], check=False)
            if proc.returncode == 0:
                body = repo.diff("HEAD~1", "HEAD")
                status = "ok" if body == p.body else "refreshed"
                results.append(Result(p.name, status, body=body))
                continue
            text = (out(proc) + proc.stderr.decode(errors="replace"))
            conflicted = out(repo.git(["diff", "--name-only", "--diff-filter=U"],
                                      check=False)).split()
            if conflicted:
                results.append(Result(p.name, "conflict",
                                      "conflicts in " + ", ".join(conflicted)))
                repo.git(["cherry-pick", "--abort"], check=False)
            elif "empty" in text or "nothing to commit" in text:
                results.append(Result(p.name, "obsolete",
                                      "upstream already contains this change"))
                repo.git(["cherry-pick", "--skip"], check=False)
            else:
                results.append(Result(p.name, "failed", text.strip()))
                repo.git(["cherry-pick", "--abort"], check=False)
    return results


# --------------------------------------------------------------------------
# commands: latest / check / rebase

def latest_version(channel: str) -> str:
    data = http_get(VERSION_API.format(channel=channel))
    if data is None:
        raise ToolError(f"no versions for channel {channel}")
    version = json.loads(data)["versions"][0]["version"]
    version_key(version)
    return version


def cmd_latest(args) -> int:
    version = latest_version(args.channel)
    if args.only_if_newer and version_key(version) <= version_key(read_pinned_version()):
        return 0
    print(version)
    return 0


def _overlay_problems(upstream: Upstream) -> list:
    problems = []
    paths = overlay_files()
    for rel in paths:
        if owning_dep(upstream.deps, rel):
            problems.append(f"overlay/{rel}: lies inside a DEPS repository; "
                            "overlay files must live in chromium/src")
    for rel, data in upstream.fetch_many(paths).items():
        if data is not None:
            problems.append(f"overlay/{rel}: Chromium {upstream.version} already has "
                            "this file. The overlay may only add new files; "
                            "change existing files with a patch.")
    return problems


def cmd_check(args) -> int:
    version = args.version or read_pinned_version()
    patches = load_series()
    log(f"Checking {len(patches)} patches and {len(overlay_files())} overlay files "
        f"against Chromium {version}...")
    upstream = Upstream(version)
    for p in patches:
        patch_prefix(p, upstream.deps)
    files = upstream.fetch_many(f for p in patches for f in p.files)
    results = check_series(patches, files)
    problems = _overlay_problems(upstream)
    for r in results:
        print(f"  {r.status:>6}  {r.patch}")
        if r.detail:
            print("          " + r.detail.replace("\n", "\n          "))
    for problem in problems:
        print(f"  ERROR   {problem}")
    bad = [r for r in results if r.status != "ok"]
    if bad or problems:
        print(f"\n{len(bad)} patch(es) and {len(problems)} overlay file(s) need attention.")
        return 1
    print(f"\nAll patches apply to Chromium {version}.")
    return 0


def render_report(from_v, to_v, results) -> str:
    icon = {"ok": "unchanged", "refreshed": "refreshed (context moved)",
            "conflict": "**CONFLICT**", "obsolete": "**obsolete**",
            "failed": "**FAILED**"}
    lines = [f"## Patch rebase: Chromium {from_v} → {to_v}", "",
             "| Patch | Result | Detail |", "|---|---|---|"]
    for r in results:
        detail = r.detail.replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| `{r.patch}` | {icon[r.status]} | {detail} |")
    bad = [r for r in results if r.status in ("conflict", "obsolete", "failed")]
    lines.append("")
    if bad:
        lines += [f"{len(bad)} patch(es) need a person. Fix them in a checkout of "
                  f"Chromium {to_v} (see docs/MAINTAINING.md), then export."]
    else:
        lines += ["Every patch applies. This only proves the patches still "
                  "*apply*; a macOS build is what proves they still *work*."]
    return "\n".join(lines) + "\n"


def cmd_rebase(args) -> int:
    from_v = args.from_version or read_pinned_version()
    to_v = args.to_version
    patches = load_series()
    paths = sorted({f for p in patches for f in p.files})
    log(f"Rebasing {len(patches)} patches ({len(paths)} files) from "
        f"{from_v} to {to_v}...")
    old_up, new_up = Upstream(from_v), Upstream(to_v)
    for p in patches:
        patch_prefix(p, new_up.deps)
    results = rebase_series(patches, old_up.fetch_many(paths), new_up.fetch_many(paths))
    problems = _overlay_problems(new_up)
    report = render_report(from_v, to_v, results)
    if problems:
        report += "\n### Overlay\n\n" + "\n".join(f"- {p}" for p in problems) + "\n"
    print(report)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    bad = [r for r in results if r.status not in ("ok", "refreshed")]
    if bad or problems:
        return 1
    if args.write:
        by_name = {p.name: p for p in patches}
        for r in results:
            if r.status == "refreshed":
                write_patch(by_name[r.patch], r.body)
        VERSION_FILE.write_text(to_v + "\n", encoding="utf-8")
        log(f"Wrote refreshed patches and pinned Chromium {to_v}.")
    return 0


# --------------------------------------------------------------------------
# commands for a full checkout: fetch / apply / export / reset

def run(cmd, cwd, dry_run=False):
    log("$ " + " ".join(cmd) + (f"    (in {cwd})" if cwd else ""))
    if not dry_run:
        subprocess.run(cmd, cwd=cwd, check=True)


def cmd_fetch(args) -> int:
    version = args.version or read_pinned_version()
    root = Path(args.dir).expanduser().resolve()
    if not args.dry_run:
        if not shutil.which("gclient"):
            raise ToolError("gclient not found: install depot_tools and put it on PATH "
                            "(https://chromium.googlesource.com/chromium/tools/depot_tools)")
        root.mkdir(parents=True, exist_ok=True)
    if not (root / ".gclient").exists():
        run(["gclient", "config", "--name", "src", "--unmanaged",
             CHROMIUM_SRC_URL + ".git"], root, args.dry_run)
    run(["gclient", "sync", "--nohooks", "--no-history", "--delete_unversioned_trees",
         "--revision", f"src@refs/tags/{version}"], root, args.dry_run)
    run(["gclient", "runhooks"], root, args.dry_run)
    log(f"\nChromium {version} is in {root / 'src'}")
    return 0


def checkout_version(src: Path) -> str:
    fields = dict(line.split("=", 1) for line in
                  (src / "chrome" / "VERSION").read_text().split() if "=" in line)
    return "{MAJOR}.{MINOR}.{BUILD}.{PATCH}".format(**fields)


def checkout_deps(src: Path) -> list:
    return parse_deps((src / "DEPS").read_text(encoding="utf-8"))


def globenet_commits(repo: Path) -> list:
    """Globenet commits on top of HEAD, oldest first: [(sha, subject)]."""
    head = out(git(["log", "-1", "--format=%s", "HEAD"], repo)).strip()
    if COMMIT_PREFIX not in head:
        return []
    proc = git(["log", "-n", "5000", "--format=%H%x00%s", "HEAD"], repo)
    found = []
    for line in out(proc).splitlines():
        sha, subject = line.split("\0", 1)
        if subject.startswith(COMMIT_PREFIX):
            found.append((sha, subject))
        elif subject.startswith(("fixup! " + COMMIT_PREFIX, "squash! " + COMMIT_PREFIX,
                                 "amend! " + COMMIT_PREFIX)):
            raise ToolError(f"{repo}: unsquashed '{subject}'. Run "
                            "'git rebase -i --autosquash <base>' there first.")
        else:
            break
    return list(reversed(found))


def require_src(path: str) -> Path:
    src = Path(path).expanduser().resolve()
    if not (src / "chrome" / "VERSION").is_file() or not (src / "DEPS").is_file():
        raise ToolError(f"{src} is not a Chromium src directory")
    return src


def require_clean(repo: Path) -> None:
    dirty = out(git(["status", "--porcelain", "--untracked-files=no"], repo)).strip()
    if dirty:
        raise ToolError(f"{repo} has uncommitted changes:\n{dirty}")


def cmd_apply(args) -> int:
    src = require_src(args.dir)
    pinned = read_pinned_version()
    have = checkout_version(src)
    if have != pinned and not args.force:
        raise ToolError(f"checkout is Chromium {have}, the series is pinned to {pinned} "
                        "(use --force to try anyway)")
    deps = checkout_deps(src)
    patches = load_series()
    owners = {p.name: patch_prefix(p, deps) for p in patches}

    applied = defaultdict(set)   # repo prefix -> patch names already committed
    for prefix in {"", *owners.values()}:
        repo = src / prefix
        require_clean(repo)
        for _, subject in globenet_commits(repo):
            applied[prefix].add(subject[len(COMMIT_PREFIX):])

    if "overlay" not in applied[""]:
        added = []
        for rel in overlay_files():
            if owning_dep(deps, rel):
                raise ToolError(f"overlay/{rel} lies inside a DEPS repository")
            dest = src / rel
            if dest.exists():
                raise ToolError(f"overlay/{rel} would overwrite {dest}. The overlay "
                                "may only add files; use a patch to change existing ones.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(OVERLAY_DIR / rel, dest)
            added.append(rel)
        if added:
            git(["add", "--", *added], src)
            git(["commit", "-q", "--no-verify", "-m", OVERLAY_SUBJECT], src)
            log(f"overlay: added {len(added)} file(s)")

    for p in patches:
        prefix = owners[p.name]
        if p.name in applied[prefix]:
            log(f"skip   {p.name} (already applied)")
            continue
        repo = src / prefix
        strip = 1 + (len(prefix.split("/")) if prefix else 0)
        proc = git(["apply", "--index", "--3way", f"-p{strip}", str(p.path)], repo,
                   check=False)
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout).decode(errors="replace").strip()
            raise ToolError(
                f"{p.name} did not apply cleanly in {repo}:\n{msg}\n\n"
                "Fix the files (conflict markers if any), then:\n"
                f"  git -C {repo} add -u && git -C {repo} commit -m "
                f"'{COMMIT_PREFIX}{p.name}'\n"
                f"  {sys.argv[0]} apply --dir {src}    # continues with the rest\n"
                f"  {sys.argv[0]} export --dir {src}   # saves your fix into patches/")
        git(["commit", "-q", "--no-verify", "-m", COMMIT_PREFIX + p.name], repo)
        log(f"apply  {p.name}")
    log(f"\nSeries applied to {src}")
    return 0


def _repos_with_commits(src: Path) -> list:
    repos = [""]
    for dep in checkout_deps(src):
        if (src / dep.prefix / ".git").exists():
            repos.append(dep.prefix)
    return [(prefix, globenet_commits(src / prefix)) for prefix in repos]


def cmd_export(args) -> int:
    src = require_src(args.dir)
    series = read_series()
    exported, new = 0, []
    for prefix, commits in _repos_with_commits(src):
        repo = src / prefix
        for sha, subject in commits:
            if subject == OVERLAY_SUBJECT:
                continue
            name = subject[len(COMMIT_PREFIX):].strip()
            if not name.endswith(".patch") or ".." in name or name.startswith("/"):
                raise ToolError(f"{repo}: commit {sha[:12]} has a bad patch name "
                                f"'{name}' (want e.g. globenet/legacy-mac/foo.patch)")
            pre = f"{prefix}/" if prefix else ""
            body = out(git(["diff", *DIFF_ARGS, f"--src-prefix=a/{pre}",
                            f"--dst-prefix=b/{pre}", f"{sha}~1", sha], repo))
            if not body:
                raise ToolError(f"{name}: commit {sha[:12]} is empty")
            path = PATCHES_DIR / name
            if path.exists():
                patch = load_patch(name)
            else:
                patch = Patch(name=name, header=f"Subject: TODO: say what {name} "
                              "does and why\n\n", body="")
            if body != patch.body:
                write_patch(patch, body)
                exported += 1
                log(f"wrote  {name}")
            if name not in series:
                new.append(name)
    if new:
        with open(SERIES_FILE, "a", encoding="utf-8") as f:
            f.writelines(n + "\n" for n in new)
        log("added to series: " + ", ".join(new))
    log(f"\n{exported} patch file(s) updated.")
    return 0


def cmd_reset(args) -> int:
    src = require_src(args.dir)
    for prefix, commits in _repos_with_commits(src):
        if not commits:
            continue
        repo = src / prefix
        if not args.force:
            require_clean(repo)
        git(["reset", "-q", "--hard", f"{commits[0][0]}~1"], repo)
        log(f"reset  {prefix or 'src'}: dropped {len(commits)} commit(s)")
    return 0


# --------------------------------------------------------------------------
# availability-report

_AVAIL_RE = re.compile(
    r"^(?P<file>[^\s:][^:]*):(?P<line>\d+):(?P<col>\d+): (?:warning|error): "
    r"'(?P<sym>[^']+)' is only available on macOS (?P<ver>[\d.]+) or newer"
    r".*\[(?P<flag>[^\]]*unguarded-availability[^\]]*)\]\s*$")


def parse_availability(lines) -> dict:
    """{(symbol, version): sorted [file:line]} from clang output."""
    sites = defaultdict(set)
    for line in lines:
        m = _AVAIL_RE.match(line.rstrip("\n"))
        if not m:
            continue
        path = os.path.normpath(m.group("file"))
        while path.startswith("../"):
            path = path[3:]
        sites[(m.group("sym"), m.group("ver"))].add(f"{path}:{m.group('line')}")
    return {k: sorted(v) for k, v in sites.items()}


def _area(site: str) -> str:
    parts = site.split(":", 1)[0].split("/")
    depth = 3 if parts[0] == "third_party" else 2
    return "/".join(parts[:depth]) if len(parts) > depth else os.path.dirname(site)


def render_availability(sites: dict, limit: int = 15) -> str:
    if not sites:
        return "No -Wunguarded-availability diagnostics found.\n"
    nsites = sum(len(v) for v in sites.values())
    lines = ["# macOS 10.13 availability worklist", "",
             f"{len(sites)} APIs newer than the deployment target, used at "
             f"{nsites} places.", "", "## By macOS version", "",
             "| Introduced in | APIs | Call sites |", "|---|---|---|"]
    by_ver = defaultdict(list)
    for (sym, ver), where in sites.items():
        by_ver[ver].append((sym, where))
    vkey = lambda v: tuple(int(x) for x in v.split("."))
    for ver in sorted(by_ver, key=vkey):
        n = sum(len(w) for _, w in by_ver[ver])
        lines.append(f"| macOS {ver} | {len(by_ver[ver])} | {n} |")
    areas = defaultdict(int)
    for where in sites.values():
        for s in where:
            areas[_area(s)] += 1
    lines += ["", "## By area (one patch per area keeps rebases small)", "",
              "| Area | Call sites |", "|---|---|"]
    for area, n in sorted(areas.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| `{area}` | {n} |")
    lines += ["", "## APIs", ""]
    for ver in sorted(by_ver, key=vkey):
        lines += [f"### macOS {ver}", ""]
        for sym, where in sorted(by_ver[ver], key=lambda sw: (-len(sw[1]), sw[0])):
            lines.append(f"- `{sym}` ({len(where)})")
            lines += [f"  - `{s}`" for s in where[:limit]]
            if len(where) > limit:
                lines.append(f"  - ...and {len(where) - limit} more")
        lines.append("")
    return "\n".join(lines) + "\n"


def cmd_availability_report(args) -> int:
    lines = []
    for name in args.logs:
        with open(name, encoding="utf-8", errors="replace") as f:
            lines.extend(f)
    print(render_availability(parse_availability(lines)), end="")
    return 0


# --------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="globenet.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("latest", help="newest Chromium version on a channel")
    p.add_argument("--channel", default="stable", choices=CHANNELS)
    p.add_argument("--only-if-newer", action="store_true",
                   help="print nothing unless it is newer than chromium_version.txt")
    p.set_defaults(func=cmd_latest)

    p = sub.add_parser("check", help="verify the series applies to a version")
    p.add_argument("--version", help="default: chromium_version.txt")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("rebase", help="3-way rebase the series to another version")
    p.add_argument("--to", dest="to_version", required=True)
    p.add_argument("--from", dest="from_version", help="default: chromium_version.txt")
    p.add_argument("--write", action="store_true",
                   help="on success, rewrite patches/ and chromium_version.txt")
    p.add_argument("--report", help="also write the markdown report here")
    p.set_defaults(func=cmd_rebase)

    p = sub.add_parser("fetch", help="check out Chromium with depot_tools")
    p.add_argument("--dir", required=True, help="gclient root (src/ goes inside)")
    p.add_argument("--version", help="default: chromium_version.txt")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_fetch)

    for name, func, text in (("apply", cmd_apply, "apply overlay + series to a checkout"),
                             ("export", cmd_export, "write checkout commits to patches/"),
                             ("reset", cmd_reset, "drop Globenet commits from a checkout")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--dir", required=True, help="the Chromium src directory")
        if name in ("apply", "reset"):
            p.add_argument("--force", action="store_true")
        p.set_defaults(func=func)

    p = sub.add_parser("availability-report",
                       help="worklist from -Wunguarded-availability build output")
    p.add_argument("logs", nargs="+")
    p.set_defaults(func=cmd_availability_report)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ToolError as e:
        log(f"error: {e}")
        return 2
    except subprocess.CalledProcessError as e:
        log(f"error: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
