#!/usr/bin/env python3
"""Tests of the driver itself (testbed.py): which tests and lines each patch brings.

Run by a `check` line in test-bed/config, so quick and full both run it:
python3 -I test-bed/test_testbed.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("testbed", HERE / "testbed.py")
assert spec and spec.loader
testbed = importlib.util.module_from_spec(spec)
sys.modules["testbed"] = testbed
spec.loader.exec_module(testbed)

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


class StackedPatches(unittest.TestCase):
    """The fork's PR flow: one branch per patch, stacked, each later branch merging the one below.

    pa: P1 (Carried-patch pa) then a fix round F1 (a code fix, no trailer) and F2 (a new test,
    named only by a Carried-tests trailer). pb: P2 (Carried-patch pb) on P1, then a merge of pa.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")
        self.write("a.py", "def f():\n    return 1\n")
        self.commit("base")
        base = self.git("rev-parse", "HEAD").strip()
        self.write("PATCHES.md", f"Base: v0 {base}\n")
        self.write("a.py", "def f():\n    x = 2\n    return x\n")
        self.p1 = self.commit("fix: pa", "Carried-patch: pa", "Carried-tests: tests/test_a.py")
        self.git("branch", "pa")
        self.write("b.py", "def g():\n    return 3\n")
        self.p2 = self.commit("fix: pb", "Carried-patch: pb", "Carried-tests: tests/test_b.py")
        self.git("checkout", "-q", "pa")
        self.write("a.py", "def f():\n    x = 2\n    return x + 1\n")
        self.f1 = self.commit("fix: pa fix round")
        self.write("tests/test_a2.py", "\n")
        self.f2 = self.commit("test: pa fix round test", "Carried-tests: tests/test_a2.py")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge pa", "pa")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True, env=ENV).stdout

    def write(self, name, text):
        (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / name).write_text(text, "utf-8")

    def commit(self, subject, *trailers):
        self.git("add", "-A")
        message = subject + ("\n\n" + "\n".join(trailers) if trailers else "")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def test_every_commit_of_a_patch_brings_its_carried_tests(self):
        patches = testbed.carried_patches(self.repo)
        self.assertEqual(patches["pa"].tests, ("tests/test_a.py", "tests/test_a2.py"))
        self.assertEqual(patches["pb"].tests, ("tests/test_b.py",))

    def test_a_fix_round_belongs_to_the_patch_below_it_not_the_branch_it_was_merged_into(self):
        patches = testbed.carried_patches(self.repo)
        self.assertTrue({self.p1, self.f1, self.f2} <= patches["pa"].commits)
        self.assertNotIn(self.f1, patches["pb"].commits)
        self.assertIn(self.p2, patches["pb"].commits)

    def test_a_line_from_a_fix_round_is_carried(self):
        plan = testbed.Plan([], testbed.carried_patches(self.repo), {})
        self.assertEqual(plan.carried_lines(self.repo, "a.py"), {2, 3})

    def test_the_pr_body_trailer_block_adds_to_its_patch(self):
        body = ("fix(x): title\n\n## Why\n\ntext\n\nCarried-patch: pa\nUpstream-PR: none\n"
                "Carried-tests: tests/test_a.py tests/test_a3.py\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            patches = testbed.carried_patches(self.repo, body)
        self.assertEqual(patches["pa"].tests, ("tests/test_a.py", "tests/test_a2.py", "tests/test_a3.py"))
        self.assertEqual(patches["pb"].tests, ("tests/test_b.py",))
        self.assertIn("tests/test_a2.py", out.getvalue())  # named in a commit only: the squash drops it

    def test_merge_gates_squash_message_is_the_default_body(self):
        message = self.repo / "msg"
        message.write_text("fix(x): t\n\nCarried-patch: pb\nCarried-tests: tests/test_b2.py\n", "utf-8")
        os.environ["MERGE_GATE_MESSAGE_FILE"] = str(message)
        self.addCleanup(os.environ.pop, "MERGE_GATE_MESSAGE_FILE")
        body = testbed.squash_message(None)
        with contextlib.redirect_stdout(io.StringIO()):
            patches = testbed.carried_patches(self.repo, body)
        self.assertEqual(patches["pb"].tests, ("tests/test_b.py", "tests/test_b2.py"))
        self.assertEqual(testbed.squash_message(str(self.repo / "PATCHES.md")), (self.repo / "PATCHES.md").read_text())

    def test_after_the_squash_one_commit_holds_the_patch(self):
        self.git("checkout", "-q", "-b", "squashed", self.p1 + "~1")
        self.git("merge", "-q", "--squash", "main")
        sq = self.commit("fix: pa and pb", "Carried-patch: pa", "Carried-tests: tests/test_a.py tests/test_a2.py")
        patches = testbed.carried_patches(self.repo)
        self.assertEqual(patches["pa"].commits, frozenset({sq}))
        self.assertEqual(patches["pa"].tests, ("tests/test_a.py", "tests/test_a2.py"))

    def config(self, *lines):
        path = self.repo / "bed-config"
        path.write_text("\n".join(["lang py", "test py pytest {tests}", *lines]) + "\n", "utf-8")
        return testbed.read_config(path)

    def plan(self, config):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            plan = testbed.make_plan(self.repo, config, [], {}, strict=False)
        return plan, out.getvalue()

    def test_an_overlay_tied_to_a_patch_waits_while_the_patch_is_not_on_the_branch(self):
        self.write("bed/t_b.py", "\n")
        config = self.config("overlay-for pb bed/t_b.py tests/test_bed_b.py", "overlay bed/t_b.py tests/test_bed_any.py")
        self.git("checkout", "-q", "pa")
        plan, out = self.plan(config)
        self.assertIn("waiting: overlay tests/test_bed_b.py names pb, not on this branch yet; not run", out)
        self.assertEqual(plan.all_tests("py"), ["tests/test_a.py", "tests/test_a2.py", "tests/test_bed_any.py"])
        tree = self.repo / "tree-pa"
        tree.mkdir()
        testbed.scratch_copy(self.repo, tree, config, plan)
        self.assertFalse((tree / "tests/test_bed_b.py").exists())
        self.git("checkout", "-q", "main")
        plan, out = self.plan(config)
        self.assertNotIn("waiting", out)
        self.assertIn("tests/test_bed_b.py", plan.all_tests("py"))

    def test_js_deps_come_from_the_branchs_own_install_not_the_main_checkout(self):
        (self.repo / "app/node_modules/.bin").mkdir(parents=True)
        (self.repo / "app/node_modules/.bin/vitest").write_text("main's\n", "utf-8")
        self.write("app/package.json", "{}\n")
        self.write(".gitignore", "node_modules\n")
        self.commit("app")
        wt = Path(self.tmp.name + "-wt")
        self.git("worktree", "add", "-q", str(wt), "HEAD")
        self.addCleanup(shutil.rmtree, wt, True)
        config = self.config("lang js", "test js vitest {tests}", "js-root app",
                             "js-install mkdir -p app/node_modules && echo \"$HOME\" > app/node_modules/own")
        plan, _ = self.plan(config)
        plan.env = {**os.environ, "HOME": "/nonexistent-bed-home"}
        tree = self.repo / "tree-wt"
        tree.mkdir()
        testbed.scratch_copy(wt, tree, config, plan)
        self.assertFalse((tree / "app/node_modules").is_symlink())
        self.assertEqual((tree / "app/node_modules/own").read_text().strip(), str(Path.home()))
        self.assertFalse((tree / "app/node_modules/.bin/vitest").exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
