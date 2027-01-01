#!/usr/bin/env python3
"""The test-bed driver behind `test-bed/quick` and `test-bed/full`, for the carried-patch fork.

Implements the test-bed contract in the agents repo, references/test-kit.md, with the
fork's extensions (test-bed/README.md, "How this bed differs from the template"):
two languages in one bed, tests chosen from the `Carried-tests:` trailers of every
commit of each patch (and the PR body's, with --body-file), spots tied to the patch their `pr<n>-` id names, and mutation limited to
the functions each spot's `Where:` line names. Everything runs in a scratch copy, so
the repo itself is never written.

Exit status: 0 green, 10 a can't-fail survivor or a failing check, 2 could not
run. The wrappers map 10 to 1 and every other non-zero status to 2, so a crash
here (Python exits 1) still reads as "could not run", never as a verdict.

Trap: explained.md matches a survivor's mutant text exactly, line numbers
included, so after an edit above the spot the entry needs the new text and a
fresh approval.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

GREEN, VERDICT, NOT_RUN = 0, 10, 2
LANGS = ("js", "py")
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
TEST_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)+(?:test_[\w.-]+\.py|[\w.-]+\.test\.tsx?))(?![\w/-])")
SPOT_PATCH = re.compile(r"^(pr\d+)-")
STRYKER_CONFIG = "test-bed-stryker.json"
STRYKER_REPORT = "test-bed-stryker-report.json"
VITEST_CONFIG = "test-bed.vitest.config.mts"
STRYKER_SURVIVED = {"Survived", "NoCoverage"}
MUTMUT_SURVIVED = {0, 5, 33}
MUTMUT_NO_TEST_STOP = "could not find any test case for any mutant"
MUTMUT_NO_MATCH = "test-bed-generate-only"
MUTMUT_SKIP_COPY = {".git", "mutants", "node_modules", "apps", "website", "assets", "test-bed"}
DEFAULT_TOOLS = Path.home() / ".local/share/test-bed/hermes-agent"
# Seconds before a hung child stops the bed; both sit far above a normal run.
LOOKUP_TIMEOUT, RUN_TIMEOUT = 600, 6 * 3600


class CannotRun(Exception):
    """The test bed could not run; the message says what was observed."""


@dataclass(frozen=True)
class Config:
    langs: tuple[str, ...]
    tests: dict[str, str]
    checks: tuple[tuple[str | None, str], ...]
    overlays: tuple[tuple[str | None, str, str], ...]  # (patch or None, source, dest)
    env: str
    python: str
    js_root: str
    concurrency: int
    js_concurrency: int
    js_install: str


@dataclass(frozen=True)
class Target:
    """One `Where:` entry: a file, and a function in it or None for the whole file."""

    spot: str
    file: str
    function: str | None

    @property
    def lang(self) -> str:
        return test_lang(self.file)


@dataclass(frozen=True)
class Spot:
    name: str
    patch: str
    targets: tuple[Target, ...]
    check_tests: tuple[str, ...]


@dataclass(frozen=True)
class Patch:
    """One carried patch as it will land: every commit of its PR, and their Carried-tests."""

    id: str
    commits: frozenset[str]
    tests: tuple[str, ...]


@dataclass(frozen=True)
class Mutant:
    """One surviving mutant; `function` is set when the tool names it."""

    file: str
    line: int
    function: str | None
    text: str


@dataclass(frozen=True)
class Survivor:
    spot: str
    mutant: str
    explained: bool


@dataclass
class Plan:
    """What one run does: the spots in play, the carried patches, and the env every command gets."""

    spots: list[Spot]
    patches: dict[str, Patch]
    env: dict[str, str]
    overlay_dests: set[str] = field(default_factory=set)
    blame: dict[str, set[int]] = field(default_factory=dict)
    overlays: tuple[tuple[str | None, str, str], ...] = ()  # those whose patch is carried

    def tests_for(self, spots: list[Spot], lang: str) -> list[str]:
        files: list[str] = []
        for spot in spots:
            for test in [*self.patches[spot.patch].tests, *spot.check_tests]:
                if test_lang(test) == lang and test not in files:
                    files.append(test)
        return files

    def carried_lines(self, repo: Path, file: str) -> set[int]:
        """Lines of `file` at HEAD that a carried patch last changed, in any of its commits (git blame)."""
        if file not in self.blame:
            commits = set().union(*(p.commits for p in self.patches.values()))
            out = git(repo, "blame", "--porcelain", "HEAD", "--", file)
            lines = set()
            for header in re.finditer(r"^([0-9a-f]{40}) \d+ (\d+)(?: \d+)?$", out, re.MULTILINE):
                if header.group(1) in commits:
                    lines.add(int(header.group(2)))
            self.blame[file] = lines
        return self.blame[file]

    def all_tests(self, lang: str) -> list[str]:
        files = [t for p in self.patches.values() for t in p.tests if test_lang(t) == lang]
        files += [d for d in sorted(self.overlay_dests) if test_lang(d) == lang]
        return list(dict.fromkeys(files))


def test_lang(path: str) -> str:
    return "js" if path.endswith(JS_SUFFIXES) else "py"


# ---------------------------------------------------------------- config and cant-fail.md


def read_config(path: Path) -> Config:
    if not path.is_file():
        raise CannotRun(f"{path} is missing")
    langs: list[str] = []
    tests: dict[str, str] = {}
    checks: list[tuple[str | None, str]] = []
    overlays: list[tuple[str | None, str, str]] = []
    single = {"env": "", "python": "", "js-root": "", "concurrency": "4", "js-concurrency": "2", "js-install": ""}
    for raw in path.read_text("utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition(" ")
        value = value.strip()
        if key == "lang":
            langs.append(value)
        elif key == "test":
            lang, _, command = value.partition(" ")
            tests[lang] = command.strip()
        elif key == "check":
            checks.append((None, value))
        elif key == "check-for":
            patch, _, command = value.partition(" ")
            checks.append((patch, command.strip()))
        elif key == "overlay":
            source, _, dest = value.partition(" ")
            overlays.append((None, source, dest.strip()))
        elif key == "overlay-for":
            patch, source, dest = (value.split(None, 2) + ["", ""])[:3]
            if not dest.strip():
                raise CannotRun(f"{path}: `overlay-for <patch> <source> <dest>` expected, got {raw!r}")
            overlays.append((patch, source, dest.strip()))
        elif key in single:
            single[key] = value
        else:
            raise CannotRun(f"{path}: unknown key {key!r} in line {raw!r}")
    bad = [lang for lang in langs if lang not in LANGS]
    if not langs or bad:
        raise CannotRun(f"{path}: lang lines are {langs!r}; expected one or more of {', '.join(LANGS)}")
    missing = [lang for lang in langs if not tests.get(lang)]
    if missing:
        raise CannotRun(f"{path}: a `test <lang> <command>` line is required for {', '.join(missing)}")
    if "js" in langs and not single["js-root"]:
        raise CannotRun(f"{path}: lang js needs a `js-root <dir>` line (where vitest.config.ts lives)")
    return Config(tuple(langs), tests, tuple(checks), tuple(overlays), single["env"], single["python"],
                  single["js-root"], int(single["concurrency"]), int(single["js-concurrency"]), single["js-install"])


def read_spots(path: Path) -> list[Spot]:
    """Every `## <spot-id>` section outside code fences, with its `Where:` and `Check:` lines."""
    if not path.is_file():
        raise CannotRun(f"{path} is missing")
    sections: list[dict] = []
    fenced = False
    for line in path.read_text("utf-8").splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif fenced:
            continue
        elif line.startswith("## "):
            sections.append({"name": line[3:].strip(), "where": [], "check": [], "patch": None})
        elif sections and line.startswith("Patch:"):
            sections[-1]["patch"] = line[6:].strip()
        elif sections and line.startswith("Where:"):
            sections[-1]["where"] += [parse_where(sections[-1]["name"], p) for p in line[6:].split(";")]
        elif sections and line.startswith("Check:"):
            sections[-1]["check"] += TEST_PATH.findall(line)
    spots = []
    for s in sections:
        match = SPOT_PATCH.match(s["name"])
        patch = s["patch"] or (match and match.group(1))
        if not patch:
            raise CannotRun(f"spot {s['name']}: the id must start with the patch it guards (pr<n>-), "
                            "or the section must name it on a Patch: line")
        if not s["where"]:
            raise CannotRun(f"spot {s['name']}: no Where: line")
        spots.append(Spot(s["name"], patch, tuple(s["where"]), tuple(dict.fromkeys(s["check"]))))
    return spots


def parse_where(spot: str, part: str) -> Target:
    file, _, function = (s.strip() for s in part.partition(","))
    if not file:
        raise CannotRun(f"spot {spot}: empty Where entry")
    name = function.removesuffix("()").strip() or None
    return Target(spot, file, name)


# BEGIN portable explained reader
def parse_explained(text, evidence_reader):
    """Return exact heading tails. evidence_reader(basename) returns bytes or None."""
    import hashlib
    import re
    from datetime import datetime

    def david(lines):
        if not any(re.fullmatch(r"Daedalus: \S.*", line) for line in lines):
            return False
        if not any(not line.startswith(("Approved-by:", "Daedalus:")) for line in lines):
            return False
        for line in lines:
            approval = re.fullmatch(r"Approved-by: David (\d{4}-\d{2}-\d{2})", line)
            if approval:
                try:
                    datetime.strptime(approval[1], "%Y-%m-%d")
                except ValueError:
                    continue
                return True
        return False

    identity = r"([a-z][a-z0-9]*(?:-[a-z0-9]+)*)"
    record = re.compile(
        r"Why: \S[^\n]*\n"
        rf"Builder: {identity}\n"
        rf"Reviewer: {identity} dismiss\n"
        r"Daedalus: dismiss\n"
        r"Evidence: ([A-Za-z0-9][A-Za-z0-9_.-]*) sha256:([0-9a-f]{64})"
    )

    def joint(heading, lines):
        match = record.fullmatch("\n".join(lines))
        if not match or not re.fullmatch(r"\S.*?: \S.*", heading):
            return False
        builder, reviewer, name, digest = match.groups()
        if len({who.replace("-", "") for who in (builder, reviewer, "daedalus")}) != 3:
            return False
        try:
            data = evidence_reader(name)
            if data is None or hashlib.sha256(data).hexdigest() != digest:
                return False
            proof = data.decode("utf-8").splitlines()
        except (OSError, UnicodeError):
            return False
        return ([line for line in proof if line.startswith("## ")] == ["## " + heading]
                and any(re.fullmatch(r"Observed: \S.*", line) for line in proof)
                and any(re.fullmatch(r"Control: \S.*", line) for line in proof))

    sections = {}
    current, fence = None, None
    for line in text.split("\n"):
        opener = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence:
            if opener and opener.group(1)[0] == fence[0] and len(opener.group(1)) >= len(fence) \
                    and not line[opener.end():].strip():
                fence = None
            continue
        if opener:
            fence = opener.group(1)
            continue
        if line.startswith("#"):
            current = [] if line.startswith("## ") else None
            if current is not None:
                sections.setdefault(line[3:], []).append(current)
        elif current is not None and line.strip():
            current.append(line)

    approved = set()
    for heading, bodies in sections.items():
        for lines in bodies:
            # Joint fields must never double as a legacy explanation.
            if any(re.match(r"\s*(Builder|Reviewer|Evidence)\s*:", line, re.IGNORECASE) for line in lines):
                valid = len(bodies) == 1 and joint(heading, lines)
            else:
                valid = david(lines)
            if valid:
                approved.add(heading)
                break
    return approved
# END portable explained reader


def read_explained(path: Path, *, repo: Path | None = None) -> set[str]:
    if not path.is_file():
        return set()

    def evidence(name):
        bed = path.parent
        file = bed / "evidence" / name
        if bed.is_symlink() or file.parent.is_symlink() or file.is_symlink() or not file.is_file():
            return None
        data = file.read_bytes()
        if repo is not None:
            # Full ignores untracked files. A local note must not clear HEAD.
            entry = git(repo, "ls-tree", "HEAD", "--", str(file.relative_to(repo)))
            if not entry.startswith(("100644 blob ", "100755 blob ")):
                return None
            blob = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", entry.split()[2]],
                                  capture_output=True, check=False)
            if blob.returncode or blob.stdout != data:
                return None
        return data

    return parse_explained(path.read_text("utf-8"), evidence)


# ---------------------------------------------------------------- git and the patch set


def git(repo: Path, *args: str) -> str:
    run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False,
                         timeout=LOOKUP_TIMEOUT)
    if run.returncode != 0:
        raise CannotRun(f"git {' '.join(args)} failed: {run.stderr.strip()}")
    return run.stdout


def patches_base(repo: Path) -> str:
    """The release commit on PATCHES.md's `Base: <tag> <sha>` line."""
    log = repo / "PATCHES.md"
    match = log.is_file() and re.search(r"^Base: \S+ ([0-9a-f]{40})$", log.read_text("utf-8"), re.MULTILINE)
    if not match:
        raise CannotRun("PATCHES.md has no 'Base: <tag> <commit>' line")
    return match.group(1)


def carried_patches(repo: Path, body: str = "") -> dict[str, Patch]:
    """Patch id -> the commits and `Carried-tests` it lands with, for Base..HEAD.

    A patch lands as one squash commit (homelab fleet-update runbook, 9.1), so before
    the squash it is all its PR's commits: its `Carried-patch:` commit and every commit
    after it on its own branch. A commit belongs to the newest patch commit it descends
    from, so a fix round merged up into a later PR stays with the patch below. The
    patch's tests are the union of its commits' `Carried-tests:`, plus those in `body`'s
    trailer block (the PR body, which becomes the squash's message) for the patch the
    block names."""
    fmt = "%H%x1f%(trailers:key=Carried-patch,valueonly,separator=%x20)%x1f" \
          "%(trailers:key=Carried-tests,valueonly,separator=%x20)%x1e"
    log = git(repo, "log", "--topo-order", f"--format={fmt}", f"{patches_base(repo)}..HEAD")
    # strip("\n"), not strip(): str.strip() counts the \x1f separators as whitespace
    records = [r.strip("\n").split("\x1f") for r in log.split("\x1e") if r.strip()]
    heads = [(sha, pid.strip()) for sha, pid, _ in records if pid.strip()]  # newest first
    below = {sha: set(git(repo, "rev-list", "--ancestry-path", f"{sha}..HEAD").split()) | {sha}
             for sha, _ in heads}
    commits: dict[str, set[str]] = {}
    tests: dict[str, list[str]] = {}
    for sha, _, carried in reversed(records):  # oldest first, so tests keep trailer order
        owner = next((pid for head, pid in heads if sha in below[head]), None)
        if owner:
            commits.setdefault(owner, set()).add(sha)
            tests.setdefault(owner, []).extend(carried.split())
    block = body_trailers(repo, body)
    if block.get("Carried-patch") in tests:
        pid = block["Carried-patch"]
        missing = [t for t in tests[pid] if t not in block.get("Carried-tests", "").split()]
        if missing:
            print(f"warning: {pid}'s commits name {' '.join(missing)} in Carried-tests, but the PR body "
                  "does not, so its squash commit will not")
        tests[pid].extend(block.get("Carried-tests", "").split())
    return {pid: Patch(pid, frozenset(commits[pid]), tuple(dict.fromkeys(tests[pid]))) for pid in commits}


def body_trailers(repo: Path, body: str) -> dict[str, str]:
    """The trailer block at the end of a PR body, as git reads a commit message's, keys joined."""
    if not body.strip():
        return {}
    run = subprocess.run(["git", "-C", str(repo), "interpret-trailers", "--parse", "--unfold"],
                         input=body, capture_output=True, text=True, check=False)
    if run.returncode != 0:
        raise CannotRun(f"git interpret-trailers failed: {run.stderr.strip()}")
    found: dict[str, str] = {}
    for line in run.stdout.splitlines():
        key, _, value = line.partition(":")
        found[key.strip()] = " ".join(filter(None, [found.get(key.strip(), ""), value.strip()]))
    return found


def changed_files(repo: Path, base: str) -> set[str]:
    merge_base = git(repo, "merge-base", base, "HEAD").strip()
    return set(git(repo, "diff", "--name-only", merge_base).split("\n")) - {""}


# ---------------------------------------------------------------- environment and scratch tree


def capture_env(repo: Path, config: Config, home: Path) -> dict[str, str]:
    """The checkout's dev environment (config `env` command), with HOME and HERMES_HOME
    pointed at a fresh temp dir so no test can reach the account's ~/.hermes."""
    env = dict(os.environ)
    if config.env:
        argv = [*shlex.split(config.env), "env", "-0"]
        run = subprocess.run(argv, cwd=repo, capture_output=True, text=True, check=False, timeout=RUN_TIMEOUT)
        if run.returncode != 0:
            raise CannotRun(f"`{config.env}` failed (exit {run.returncode}): {run.stderr[-1500:]}")
        env = dict(item.split("=", 1) for item in run.stdout.split("\0") if "=" in item)
    (home / "hermes").mkdir(parents=True, exist_ok=True)
    env.update(HOME=str(home), HERMES_HOME=str(home / "hermes"), TEST_BED_TOOLS=str(tools_dir()),
               TEST_BED_REPO=str(repo))
    if config.python:
        env["TEST_BED_PYTHON"] = expand(config.python, env)
    return env


def expand(text: str, env: dict[str, str]) -> str:
    return re.sub(r"\$\{?(\w+)\}?", lambda m: env.get(m.group(1), ""), text)


def tools_dir() -> Path:
    return Path(os.environ.get("TEST_BED_TOOLS") or DEFAULT_TOOLS)


def shell(command: str, cwd: Path, env: dict[str, str]) -> int:
    print(f"$ {command}", flush=True)
    return subprocess.run(["bash", "-c", command], cwd=cwd, env=env, check=False, timeout=RUN_TIMEOUT).returncode


def scratch_copy(repo: Path, dest: Path, config: Config, plan: Plan) -> None:
    """Copy the working tree's tracked and unignored files, link each node_modules, apply overlays.

    A checkout without `<js-root>/node_modules` (merge-gate's fresh worktree) gets the
    `js-install` command run in the scratch tree, from the branch's own lockfile, never
    the main checkout's node_modules: another branch's lockfile can differ. It runs with
    the account's HOME so pnpm finds its store; tests still get the throwaway HOME."""
    listing = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    names = [n for n in listing.split("\0") if n and ((repo / n).exists() or (repo / n).is_symlink())]
    if shutil.which("rsync"):
        subprocess.run(["rsync", "-a", "--from0", "--files-from=-", f"{repo}/", f"{dest}/"],
                       input="\0".join(names), text=True, check=True)
    else:
        for name in names:
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / name, dest / name, follow_symlinks=False)
    for where in ("", config.js_root):
        rel = str(Path(where) / "node_modules") if where else "node_modules"
        if (repo / rel).is_dir() and not (dest / rel).exists():
            (dest / rel).symlink_to(repo / rel)
    if config.js_root and config.js_install and not (dest / config.js_root / "node_modules").exists():
        env = {**plan.env, "HOME": str(Path.home())}
        if shell(config.js_install, dest, env) != 0:
            raise CannotRun(f"`{config.js_install}` failed; {config.js_root} has no node_modules to test with")
    for _, source, target in plan.overlays:
        if not (repo / source).is_file():
            raise CannotRun(f"overlay {source} does not exist")
        (dest / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo / source, dest / target)


# ---------------------------------------------------------------- planning


def make_plan(repo: Path, config: Config, spots: list[Spot], env: dict[str, str], strict: bool,
              body: str = "") -> Plan:
    """Tie each spot to its patch. A spot whose patch is not on the branch waits (quick) or
    stops the run (full). A spot whose Check names a test that neither its patch's
    Carried-tests nor an overlay provides stops the run, so the tests that kill mutants are
    the ones the weekly re-apply re-runs."""
    patches = carried_patches(repo, body)
    overlays = []
    for overlay in config.overlays:
        if overlay[0] is None or overlay[0] in patches:
            overlays.append(overlay)
        else:
            print(f"waiting: overlay {overlay[2]} names {overlay[0]}, not on this branch yet; not run")
    dests = {dest for _, _, dest in overlays}
    live = []
    for spot in spots:
        if spot.patch not in patches:
            if strict:
                raise CannotRun(f"spot {spot.name} names {spot.patch}, which has no patch commit on this branch")
            print(f"waiting: spot {spot.name} names {spot.patch}, not on this branch yet; not mutated")
            continue
        stray = [t for t in spot.check_tests if t not in patches[spot.patch].tests and t not in dests]
        if stray:
            raise CannotRun(f"spot {spot.name}: Check names {', '.join(stray)}, which is neither in "
                            f"{spot.patch}'s Carried-tests nor a test-bed overlay")
        live.append(spot)
    off = {t.lang for s in live for t in s.targets} - set(config.langs)
    if off:
        raise CannotRun(f"spots need lang {', '.join(sorted(off))}, which test-bed/config does not list")
    return Plan(live, patches, env, dests, overlays=tuple(overlays))


def check_targets(repo: Path, spots: list[Spot]) -> None:
    """Refuse a `Where:` entry whose file or function no longer exists."""
    for spot in spots:
        for target in spot.targets:
            path = repo / target.file
            if not path.is_file():
                raise CannotRun(f"spot {target.spot}: {target.file} does not exist")
            if target.function and not function_exists(target.lang, path, target.function):
                raise CannotRun(f"spot {target.spot}: no function {target.function} in {target.file}")


def python_functions(source: str) -> set[str]:
    """Top-level functions as `name`, methods as `Class.method`."""
    names: set[str] = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names |= {
                f"{node.name}.{item.name}"
                for item in node.body
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
            }
    return names


def js_span(source: str, name: str) -> tuple[int, int] | None:
    """1-based first and last line of the braced body of JS/TS function `name`."""
    n = re.escape(name)
    heads = (  # most specific first: a bare `name(` line is also how a call statement looks
        rf"function\*?\s+{n}\s*[<(]",
        rf"\b{n}\s*[:=]\s*(async\s+)?(function\b|\(|[A-Za-z_$][\w$]*\s*=>)",
        rf"^[ \t]*((async|static|public|private|protected|get|set)\s+)*{n}\s*[<(]",
    )
    match = next((m for m in (re.search(h, source, re.MULTILINE) for h in heads) if m), None)
    if not match:
        return None
    start = match.end() - 1 if source[match.end() - 1] in "(<" else match.end()
    end = closing_brace(source, body_brace(source, start))
    if end < 0:
        return None
    return source.count("\n", 0, match.start()) + 1, source.count("\n", 0, end) + 1


def body_brace(source: str, start: int) -> int:
    """Index of the `{` that opens the body: the first one outside the parameter list.

    The template took the first `{` after the name, which is a destructured parameter
    or an object return type such as `(): { a: string } {` when one comes first."""
    depth, i = 0, start
    while i < len(source):
        char = source[i]
        if char in "'\"`":
            i = string_end(source, i)
        elif char in "(<":
            depth += 1
        elif char in ")>" and source[i - 1 : i] != "=":
            depth -= 1
        elif char == "{" and depth <= 0:
            if not re.search(r":\s*$", source[start:i]):
                return i
            i = closing_brace(source, i)
            if i < 0:
                return -1
        i += 1
    return -1


def closing_brace(source: str, start: int) -> int:
    """Index of the brace closing the one at `start`, skipping strings and comments."""
    if start < 0:
        return -1
    depth, i = 0, start
    while i < len(source):
        i, depth = scan_step(source, i, depth)
        if depth == 0:
            return i
        i += 1
    return -1


def scan_step(source: str, i: int, depth: int) -> tuple[int, int]:
    char, pair = source[i], source[i : i + 2]
    if pair in ("//", "/*"):
        end = source.find("\n" if pair == "//" else "*/", i + 2)
        return (len(source) if end < 0 else end + len(pair) - 1), depth
    if char in "'\"`":
        return string_end(source, i), depth
    return i, depth + {"{": 1, "}": -1}.get(char, 0)


def string_end(source: str, i: int) -> int:
    quote, i = source[i], i + 1
    while i < len(source) and source[i] != quote:
        i += 2 if source[i] == "\\" else 1
    return i


def function_exists(lang: str, path: Path, name: str) -> bool:
    source = path.read_text("utf-8")
    if lang == "py":
        return name in python_functions(source)
    return js_span(source, name) is not None


def tool_problem(langs: set[str], env: dict[str, str]) -> str:
    """Why a needed mutation tool cannot run here, or ''."""
    tools = tools_dir()
    if "js" in langs and not (tools / "js/node_modules/@stryker-mutator/vitest-runner").is_dir():
        return (f"StrykerJS is missing under {tools}/js; see test-bed/README.md, \"Install the tools\"")
    if "py" in langs and not (tools / "py/mutmut").is_dir():
        return f"mutmut is missing under {tools}/py; see test-bed/README.md, \"Install the tools\""
    if "py" in langs and not env.get("TEST_BED_PYTHON"):
        return "test-bed/config's `python` line gave no interpreter"
    return ""


# ---------------------------------------------------------------- running tests and checks


def run_checks(repo: Path, config: Config, plan: Plan) -> bool:
    """Every carried test, by language, then each `check` line whose patch is carried, in a scratch copy."""
    commands = []
    for lang in config.langs:
        files = plan.all_tests(lang)
        if files:
            commands.append(test_command(config, lang, files))
    commands += [c for patch, c in config.checks if patch is None or patch in plan.patches]
    with tempfile.TemporaryDirectory(prefix="test-bed-") as scratch:
        tree = Path(scratch) / "tree"
        tree.mkdir()
        scratch_copy(repo, tree, config, plan)
        failed = [c for c in commands if shell(c, tree, plan.env) != 0]
    for command in failed:
        print(f"FAILED CHECK: {command}")
    return not failed


def test_command(config: Config, lang: str, files: list[str]) -> str:
    if lang == "js":
        files = [str(Path(f).relative_to(config.js_root)) for f in files]
    return config.tests[lang].replace("{tests}", " ".join(shlex.quote(f) for f in files))


# ---------------------------------------------------------------- StrykerJS


def run_stryker(tree: Path, config: Config, plan: Plan, targets: list[Target], tests: list[str]) -> list[Mutant]:
    root = tree / config.js_root
    mutate = []
    for target in targets:
        rel = str(Path(target.file).relative_to(config.js_root))
        span = target.function and js_span((tree / target.file).read_text("utf-8"), target.function)
        lines = plan.blame[target.file]  # filled by mutate() from the repo, before the copy
        if span:
            lines = {n for n in lines if span[0] <= n <= span[1]}
        mutate += [f"{rel}:{a}-{b}" for a, b in runs(sorted(lines))]
    if not mutate:
        raise CannotRun("no carried line in the StrykerJS targets: " + ", ".join(f"{t.file} {t.function}" for t in targets))
    selected = [str(Path(t).relative_to(config.js_root)) for t in tests]
    (root / VITEST_CONFIG).write_text(vitest_config(selected), "utf-8")
    settings = {
        "testRunner": "vitest",
        "vitest": {"configFile": VITEST_CONFIG, "related": False},
        "mutate": mutate,
        "reporters": ["json", "clear-text"],
        "jsonReporter": {"fileName": STRYKER_REPORT},
        "clearTextReporter": {"reportTests": False, "reportMutants": False},
        "coverageAnalysis": "perTest",
        "inPlace": True,
        "concurrency": config.js_concurrency,
        "tempDirName": ".test-bed-stryker-tmp",
    }
    (root / STRYKER_CONFIG).write_text(json.dumps(settings), "utf-8")
    stryker = tools_dir() / "js/node_modules/.bin/stryker"
    code = subprocess.run([str(stryker), "run", STRYKER_CONFIG], cwd=root, env=plan.env, check=False,
                          timeout=RUN_TIMEOUT).returncode
    report = root / STRYKER_REPORT
    if code != 0 or not report.is_file():
        raise CannotRun(f"StrykerJS stopped before reporting (exit {code})")
    return stryker_survivors(root, config.js_root, json.loads(report.read_text("utf-8")))


def runs(lines: list[int]) -> list[tuple[int, int]]:
    """Sorted line numbers as (first, last) runs of consecutive lines."""
    out: list[tuple[int, int]] = []
    for n in lines:
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def vitest_config(selected: list[str]) -> str:
    """A vitest config for the scratch tree: the desktop app's own test projects, narrowed to `selected`."""
    return (
        "import { defineConfig } from 'vitest/config'\n"
        "import { createUiTestProjects } from './vitest.config.ts'\n\n"
        f"const selected: string[] = {json.dumps(selected)}\n"
        "const [reactUi, uiNode] = createUiTestProjects()\n"
        "const uiFiles = new Set(((reactUi.test?.include ?? []) as string[]).filter(f => !f.includes('*')))\n"
        "const isUi = (f: string) => f.endsWith('.tsx') || uiFiles.has(f)\n"
        "const projects = [\n"
        "  { ...reactUi, test: { ...reactUi.test, include: selected.filter(isUi) } },\n"
        "  { ...uiNode, test: { ...uiNode.test, include: selected.filter(f => !isUi(f)), exclude: [] } }\n"
        "].filter(p => p.test.include.length > 0)\n\n"
        "export default defineConfig({ test: { globalSetup: ['./vitest.run-tmp.ts'], projects } })\n"
    )


def stryker_survivors(root: Path, js_root: str, report: dict) -> list[Mutant]:
    found = []
    for file, entry in report.get("files", {}).items():
        lines = (root / file).read_text("utf-8").splitlines()
        repo_file = str(Path(js_root) / file)
        for m in entry.get("mutants", []):
            if m.get("status") in STRYKER_SURVIVED:
                line = m["location"]["start"]["line"]
                text = f"{repo_file}:{line} {m.get('mutatorName')}: {lines[line - 1].strip()} => {m.get('replacement', '')}"
                found.append(Mutant(repo_file, line, None, text))
    return found


# ---------------------------------------------------------------- mutmut


def run_mutmut(tree: Path, config: Config, plan: Plan, targets: list[Target], tests: list[str]) -> list[Mutant]:
    """Generate mutants for the targets' files, run those in the targets' functions against `tests`."""
    files = sorted({t.file for t in targets})
    wanted = {(t.file, t.function) for t in targets}
    for target in targets:
        if target.function:
            undecorate(tree / target.file, target.function)
    pyproject = tree / "pyproject.toml"
    text = pyproject.read_text("utf-8") if pyproject.is_file() else ""
    entries = sorted(p.name for p in tree.iterdir() if p.name not in MUTMUT_SKIP_COPY)
    roots = sorted({f.split("/", 1)[0] + ("/" if "/" in f else "") for f in files})
    pyproject.write_text(
        re.sub(r"(?ms)^\[tool\.mutmut[^\]]*\].*?(?=^\[|\Z)", "", text)
        + f"\n[tool.mutmut]\nsource_paths = {json.dumps(roots)}\n"
        + f"only_mutate = {json.dumps(files)}\nalso_copy = {json.dumps(entries)}\n"
        + f"pytest_add_cli_args_test_selection = {json.dumps(tests)}\n"
        + 'pytest_add_cli_args = ["-p", "no:cacheprovider", "-q"]\n'
        + f"max_children = {config.concurrency}\n",
        "utf-8",
    )
    mutmut = mutmut_argv(plan.env)
    subprocess.run([*mutmut, "run", MUTMUT_NO_MATCH], cwd=tree, capture_output=True, env=plan.env, check=False,
                   timeout=RUN_TIMEOUT)
    names = {f: [n for n in mutmut_meta(tree, f) if wanted_function(wanted, f, mutmut_function(n))] for f in files}
    chosen = [n for per_file in names.values() for n in per_file]
    empty = [
        f"{f} {fn or 'whole file'}"
        for f, fn in sorted(wanted, key=str)
        if not any(wanted_function({(f, fn)}, f, mutmut_function(n)) for n in names[f])
    ]
    if empty:
        raise CannotRun(f"mutmut made no mutants for {', '.join(empty)}; a spot that mutates nothing proves nothing")
    run = subprocess.run([*mutmut, "run", *chosen], cwd=tree, capture_output=True, text=True, env=plan.env, check=False,
                         timeout=RUN_TIMEOUT)
    print(run.stdout[-3000:])
    no_test = run.returncode != 0 and MUTMUT_NO_TEST_STOP in run.stdout + run.stderr
    if run.returncode != 0 and not no_test:
        raise CannotRun(f"mutmut stopped before testing mutants (exit {run.returncode}):\n"
                        f"{run.stdout[-1500:]}\n{run.stderr[-2000:]}")
    found = []
    for f, per_file in names.items():
        starts = def_lines(Path(original) / f) if (original := plan.env.get("TEST_BED_REPO")) else {}
        for n in per_file:
            if no_test or mutmut_meta(tree, f).get(n) in MUTMUT_SURVIVED:
                diff = mutmut_diff(mutmut, tree, n, plan.env)
                line = starts.get(mutmut_function(n), 1) + mutant_offset(diff)
                found.append(Mutant(f, line, mutmut_function(n), f"{n}: {mutmut_change(diff)}"))
    return found


def undecorate(path: Path, name: str) -> None:
    """Rewrite top-level `@d1 @d2 def name` as `def name` + `name = d1(d2(name))`, in the scratch copy.

    mutmut skips decorated functions, and FastAPI route handlers are all decorated. The
    assignment registers mutmut's trampoline in the handler's place, so the route
    dispatches to each mutant in turn; the decorators still run once, at import."""
    source = path.read_text("utf-8")
    lines = source.splitlines(keepends=True)
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name and node.decorator_list:
            calls = [ast.get_source_segment(source, d) for d in node.decorator_list]
            wrapped = name
            for call in reversed(calls):
                wrapped = f"({call})({wrapped})"
            first = node.decorator_list[0].lineno - 1
            body = lines[node.lineno - 1 : node.end_lineno]
            lines[first : node.end_lineno] = [*body, f"{name} = {wrapped}\n"]
            path.write_text("".join(lines), "utf-8")
            return


def wanted_function(wanted: set, file: str, function: str) -> bool:
    return (file, None) in wanted or (file, function) in wanted


def mutmut_argv(env: dict[str, str]) -> list[str]:
    """mutmut under the checkout's test interpreter, with the tools dir appended to sys.path
    so the interpreter's own pytest and plugins win over the copies mutmut installed."""
    boot = ("import sys; sys.path.append(sys.argv.pop(1)); sys.argv[0] = 'mutmut'; "
            "from mutmut.__main__ import cli; cli()")
    return [env["TEST_BED_PYTHON"], "-c", boot, str(tools_dir() / "py")]


def mutmut_diff(mutmut: list[str], tree: Path, name: str, env: dict[str, str]) -> str:
    """`mutmut show`: a unified diff of the function's source, line 1 being its `def` line."""
    return subprocess.run([*mutmut, "show", name], cwd=tree, capture_output=True, text=True, env=env, check=False,
                          timeout=LOOKUP_TIMEOUT).stdout


def mutant_offset(diff: str) -> int:
    """Lines from the function's `def` line to the first line the mutant changes."""
    line = None
    for row in diff.splitlines():
        hunk = re.match(r"@@ -(\d+)", row)
        if hunk:
            line = int(hunk.group(1))
        elif line is not None and not row.startswith(("---", "+++")):
            if row.startswith("-"):
                return line - 1
            if not row.startswith("+"):
                line += 1
    return 0


def def_lines(path: Path) -> dict[str, int]:
    """Function name (`Class.method` for methods) -> line of its `def` keyword, decorators excluded."""
    found: dict[str, int] = {}
    for node in ast.parse(path.read_text("utf-8")).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found[node.name] = node.lineno
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    found[f"{node.name}.{item.name}"] = item.lineno
    return found


def mutmut_change(diff: str) -> str:
    """The lines a mutant changes, as `before => after`."""
    lines = [line for line in diff.splitlines() if not line.startswith(("---", "+++"))]
    before = " ".join(line[1:].strip() for line in lines if line.startswith("-"))
    after = " ".join(line[1:].strip() for line in lines if line.startswith("+"))
    return f"{before} => {after}"


def mutmut_meta(tree: Path, file: str) -> dict:
    meta = tree / "mutants" / f"{file}.meta"
    if not meta.is_file():
        raise CannotRun(f"mutmut generated no mutants for {file}")
    return json.loads(meta.read_text("utf-8"))["exit_code_by_key"]


def mutmut_function(name: str) -> str:
    """`pkg.mod.x_func__mutmut_3` -> `func`; `pkg.mod.xǁCǁm__mutmut_1` -> `C.m`."""
    mangled = name.rsplit(".", 1)[1].split("__mutmut_", 1)[0]
    return mangled[2:] if mangled.startswith("x_") else ".".join(mangled.split("ǁ")[1:])


# ---------------------------------------------------------------- mutation and verdicts


def mutate(repo: Path, config: Config, plan: Plan, spots: list[Spot]) -> list[Mutant]:
    """Survivors of the spots' functions, per language, each against its spots' tests only."""
    found: list[Mutant] = []
    for lang in config.langs:
        lang_spots = [s for s in spots if any(t.lang == lang for t in s.targets)]
        targets = [t for s in lang_spots for t in s.targets if t.lang == lang]
        if not targets:
            continue
        for target in targets:
            plan.carried_lines(repo, target.file)
        tests = plan.tests_for(lang_spots, lang)
        if not tests:
            raise CannotRun(f"no {lang} tests for spots {', '.join(s.name for s in lang_spots)}")
        with tempfile.TemporaryDirectory(prefix="test-bed-") as scratch:
            tree = Path(scratch) / "tree"
            tree.mkdir()
            scratch_copy(repo, tree, config, plan)
            print(f"mutating {lang}: " + ", ".join(f"{t.file} {t.function or 'whole file'}" for t in targets))
            print(f"  against: {' '.join(tests)}")
            if lang == "js":
                found += run_stryker(tree, config, plan, targets, tests)
            else:
                found += run_mutmut(tree, config, plan, targets, tests)
    return found


def spot_of(repo: Path, mutant: Mutant, targets: list[Target]) -> str | None:
    for target in targets:
        if target.file == mutant.file and covers(repo, target, mutant):
            return target.spot
    return None


def covers(repo: Path, target: Target, mutant: Mutant) -> bool:
    if target.function is None:
        return True
    if mutant.function is not None:
        return mutant.function.split("::")[-1] == target.function.split("::")[-1]
    span = js_span((repo / target.file).read_text("utf-8"), target.function)
    return span is not None and span[0] <= mutant.line <= span[1]


def classify(repo: Path, plan: Plan, mutants: list[Mutant], targets: list[Target],
             explained: set) -> tuple[list[Survivor], int]:
    """A survivor blocks when it sits in a spot's function AND on a line a carried patch
    changed. Upstream's own lines in the same function are reported, not counted."""
    survivors, other = [], 0
    for mutant in mutants:
        spot = spot_of(repo, mutant, targets)
        if spot is None or mutant.line not in plan.carried_lines(repo, mutant.file):
            other += 1
            print(f"survivor (report only, {'upstream line' if spot else 'outside the spots'}): {mutant.text}")
            continue
        ok = f"{spot}: {mutant.text}" in explained
        survivors.append(Survivor(spot, mutant.text, ok))
        print(f"{'EXPLAINED' if ok else 'CANT-FAIL SURVIVOR'} [{spot}] {mutant.text}")
    return survivors, other


def prepare(repo: Path, home: Path, strict: bool, body: str = "") -> tuple[Config, Plan, set]:
    bed = repo / "test-bed"
    config = read_config(bed / "config")
    spots = read_spots(bed / "cant-fail.md")
    env = capture_env(repo, config, home)
    plan = make_plan(repo, config, spots, env, strict, body)
    check_targets(repo, plan.spots)
    problem = tool_problem({t.lang for s in plan.spots for t in s.targets}, env)
    if problem:
        raise CannotRun(problem)
    return config, plan, read_explained(bed / "explained.md", repo=repo)


def quick(repo: Path, base: str, home: Path, body: str = "") -> int:
    config, plan, explained = prepare(repo, home, strict=False, body=body)
    touched = changed_files(repo, base)
    if not run_checks(repo, config, plan):
        return VERDICT
    hit = [
        Spot(s.name, s.patch, tuple(t for t in s.targets if t.file in touched), s.check_tests)
        for s in plan.spots
        if any(t.file in touched for t in s.targets)
    ]
    if not hit:
        print(f"test bed: no can't-fail spot in the files changed since {base}")
        return GREEN
    print("spots: " + ", ".join(s.name for s in hit))
    targets = [t for s in hit for t in s.targets]
    survivors, _ = classify(repo, plan, mutate(repo, config, plan, hit), targets, explained)
    blocking = [s for s in survivors if not s.explained]
    print(f"test bed quick: {len(blocking)} unexplained can't-fail survivor(s)")
    return VERDICT if blocking else GREEN


def full(repo: Path, state: Path, home: Path) -> int:
    """Every check, then mutation of every spot. Only the carried patches' spots are ever
    mutated: Hermes at large is upstream's to test."""
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        raise CannotRun("uncommitted changes; full records a result for HEAD, so commit first")
    config, plan, explained = prepare(repo, home, strict=True)
    checks_ok = run_checks(repo, config, plan)
    mutants = mutate(repo, config, plan, plan.spots) if checks_ok else []
    targets = [t for s in plan.spots for t in s.targets]
    survivors, other = classify(repo, plan, mutants, targets, explained)
    passed = checks_ok and all(s.explained for s in survivors)
    head = git(repo, "rev-parse", "HEAD").strip()
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    out = state / Path(common).parent.name / f"{head}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "head": head,
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": "pass" if passed else "fail",
        "cant_fail_survivors": [{"spot": s.spot, "mutant": s.mutant, "explained": s.explained} for s in survivors],
        "other_survivors": other,
    }
    out.write_text(json.dumps(record, indent=2) + "\n", "utf-8")
    print(f"test bed full: {record['status']}, wrote {out}")
    return GREEN if passed else VERDICT


def squash_message(body_file: str | None) -> str:
    """The PR text the patch lands with: --body-file, else the squash message merge-gate
    writes for its checks (MERGE_GATE_MESSAGE_FILE), else none."""
    path = body_file or os.environ.get("MERGE_GATE_MESSAGE_FILE")
    if not path:
        return ""
    if not Path(path).is_file():
        raise CannotRun(f"PR body file {path} does not exist")
    return Path(path).read_text("utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="test-bed")
    commands = parser.add_subparsers(dest="command", required=True)
    quick_args = commands.add_parser("quick")
    quick_args.add_argument("--base", required=True)
    quick_args.add_argument("--body-file", help="the PR body or squash message; its trailer block adds to "
                            "the patch it names (default: $MERGE_GATE_MESSAGE_FILE, when set)")
    commands.add_parser("full")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)
    repo = Path(__file__).resolve().parent.parent
    state = Path(os.environ.get("TEST_BED_STATE") or Path.home() / ".local/state/test-bed")
    try:
        with tempfile.TemporaryDirectory(prefix="test-bed-home-") as home:
            if args.command == "quick":
                body = squash_message(args.body_file)
                return quick(repo, args.base, Path(home), body)
            return full(repo, state, Path(home))
    except CannotRun as problem:
        print(f"test bed NOT RUN: {problem}", file=sys.stderr)
        return NOT_RUN


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
