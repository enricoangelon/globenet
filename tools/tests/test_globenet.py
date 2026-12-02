# Copyright 2026 The Globenet Authors
# SPDX-License-Identifier: BSD-3-Clause
"""Offline tests for tools/globenet.py. Run: python3 -m unittest discover tools/tests"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import globenet  # noqa: E402

DEPS = """
vars = {
  'chromium_git': 'https://chromium.googlesource.com',
  'skia_git': 'https://skia.googlesource.com',
  'angle_revision': 'aaaa',
  'skia_revision': 'bbbb',
}
deps = {
  'src/third_party/angle':
    Var('chromium_git') + '/angle/angle.git' + '@' + Var('angle_revision'),
  'src/third_party/angle/third_party/glmark':
    Var('chromium_git') + '/glmark.git@cccc',
  'src/third_party/skia': {
    'url': '{skia_git}/skia.git@{skia_revision}',
    'condition': 'checkout_skia',
  },
  'src/tools/some_cipd': {'packages': [], 'dep_type': 'cipd'},
  'src/weird': Var('chromium_git') + something_else(),
}
hooks = [{'name': 'x', 'action': ['python3', 'x.py']}]
"""


class DepsTest(unittest.TestCase):
    def test_parse_and_owner(self):
        deps = globenet.parse_deps(DEPS)
        by_prefix = {d.prefix: d for d in deps}
        self.assertEqual(set(by_prefix), {"third_party/angle",
                                          "third_party/angle/third_party/glmark",
                                          "third_party/skia"})
        self.assertEqual(by_prefix["third_party/angle"].repo,
                         "https://chromium.googlesource.com/angle/angle")
        self.assertEqual(by_prefix["third_party/angle"].rev, "aaaa")
        self.assertEqual(by_prefix["third_party/skia"].repo,
                         "https://skia.googlesource.com/skia")
        own = lambda p: (globenet.owning_dep(deps, p) or globenet.Dep("", "", "")).prefix
        self.assertEqual(own("third_party/angle/src/a.cpp"), "third_party/angle")
        self.assertEqual(own("third_party/angle/third_party/glmark/x"),
                         "third_party/angle/third_party/glmark")
        self.assertEqual(own("third_party/angleproject/x"), "")
        self.assertEqual(own("chrome/BUILD.gn"), "")


PATCH = """Subject: example

Some words.

diff --git a/tools/run.py b/tools/run.py
index 1111111111111111111111111111111111111111..2222222222222222222222222222222222222222 100755
--- a/tools/run.py
+++ b/tools/run.py
@@ -1 +1 @@
-a
+b
diff --git a/docs/new.md b/docs/new.md
new file mode 100644
index 0000000000000000000000000000000000000000..3333333333333333333333333333333333333333
--- /dev/null
+++ b/docs/new.md
@@ -0,0 +1 @@
+hello
"""


class PatchParseTest(unittest.TestCase):
    def test_parse(self):
        p = globenet.parse_patch("x.patch", PATCH)
        self.assertEqual(p.header, "Subject: example\n\nSome words.\n\n")
        self.assertEqual(p.files, ["tools/run.py", "docs/new.md"])
        self.assertEqual(p.modes, {"tools/run.py": "100755"})

    def test_rename_rejected(self):
        with self.assertRaises(globenet.ToolError):
            globenet.parse_patch("x.patch", "diff --git a/x b/y\n")

    def test_one_repo_per_patch(self):
        deps = globenet.parse_deps(DEPS)
        mixed = globenet.Patch("m.patch", "", "", files=["chrome/a.cc",
                                                         "third_party/skia/b.cc"])
        with self.assertRaises(globenet.ToolError):
            globenet.patch_prefix(mixed, deps)
        skia = globenet.Patch("s.patch", "", "", files=["third_party/skia/b.cc"])
        self.assertEqual(globenet.patch_prefix(skia, deps), "third_party/skia")


AVAIL_LOG = """\
[12/9000] CXX obj/base/base/foo.o
../../base/mac/foo.mm:12:5: warning: 'UNUserNotificationCenter' is only available on macOS 10.14 or newer [-Wunguarded-availability-new]
../../base/mac/foo.mm:12:5: warning: 'UNUserNotificationCenter' is only available on macOS 10.14 or newer [-Wunguarded-availability-new]
../../base/mac/foo.mm:3:1: note: 'UNUserNotificationCenter' has been marked as being introduced in macOS 10.14 here, but the deployment target is macOS 10.13.0
../../chrome/browser/media/capture.mm:40:3: error: 'SCStream' is only available on macOS 12.3 or newer [-Werror,-Wunguarded-availability]
../../third_party/angle/src/libANGLE/x.mm:7:9: warning: 'newFn' is only available on macOS 10.15 or newer [-Wunguarded-availability-new]
"""


class AvailabilityTest(unittest.TestCase):
    def test_parse(self):
        sites = globenet.parse_availability(AVAIL_LOG.splitlines(True))
        self.assertEqual(sites, {
            ("UNUserNotificationCenter", "10.14"): ["base/mac/foo.mm:12"],
            ("SCStream", "12.3"): ["chrome/browser/media/capture.mm:40"],
            ("newFn", "10.15"): ["third_party/angle/src/libANGLE/x.mm:7"],
        })
        report = globenet.render_availability(sites)
        self.assertIn("| macOS 10.14 | 1 | 1 |", report)
        self.assertIn("`third_party/angle/src`", report)


def _lines(n, changes=None, insert_top=0):
    rows = [f"line {i}" for i in range(1, n + 1)]
    for idx, text in (changes or {}).items():
        rows[idx - 1] = text
    return ("\n".join(["inserted"] * insert_top + rows) + "\n").encode()


class EngineTest(unittest.TestCase):
    """Exercises check/rebase against fake upstream versions of one file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patches_dir = Path(self.tmp.name) / "patches"
        self.patches_dir.mkdir()
        self._saved = globenet.PATCHES_DIR
        globenet.PATCHES_DIR = self.patches_dir
        self.addCleanup(setattr, globenet, "PATCHES_DIR", self._saved)
        self.old = {"chrome/a.cc": _lines(30)}
        self.patch = self._make_patch("globenet/x.patch", self.old,
                                      {"chrome/a.cc": _lines(30, {10: "line 10 globenet"})})

    def _make_patch(self, name, before, after):
        work = Path(self.tmp.name) / ("work-" + name.replace("/", "_"))
        work.mkdir()
        repo = globenet.Scratch(work)
        repo.write(before, {})
        a = repo.commit("before")
        repo.write(after, {})
        b = repo.commit("after")
        text = "Subject: test\n\n" + repo.diff(a, b)
        (self.patches_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (self.patches_dir / name).write_text(text)
        return globenet.parse_patch(name, text)

    def rebase(self, new_files):
        [result] = globenet.rebase_series([self.patch], self.old, new_files)
        return result

    def test_check(self):
        self.assertEqual(globenet.check_series([self.patch], self.old)[0].status, "ok")
        clash = {"chrome/a.cc": _lines(30, {10: "upstream rewrote line 10"})}
        self.assertEqual(globenet.check_series([self.patch], clash)[0].status, "failed")

    def test_same_upstream_is_unchanged(self):
        r = self.rebase(self.old)
        self.assertEqual(r.status, "ok")
        self.assertEqual(r.body, self.patch.body)

    def test_moved_context_is_refreshed(self):
        r = self.rebase({"chrome/a.cc": _lines(30, insert_top=5)})
        self.assertEqual(r.status, "refreshed")
        self.assertIn("@@ -12,7 +12,7 @@", r.body)
        self.assertIn("+line 10 globenet", r.body)

    def test_nearby_upstream_edit_merges(self):
        # Upstream edits a line inside the patch's context: plain `patch`
        # would reject this, a 3-way merge does not.
        r = self.rebase({"chrome/a.cc": _lines(30, {12: "line 12 upstream"})})
        self.assertEqual(r.status, "refreshed")
        self.assertIn(" line 12 upstream", r.body)

    def test_overlap_is_conflict(self):
        r = self.rebase({"chrome/a.cc": _lines(30, {10: "upstream rewrote line 10"})})
        self.assertEqual(r.status, "conflict")
        self.assertIn("chrome/a.cc", r.detail)

    def test_upstreamed_change_is_obsolete(self):
        r = self.rebase({"chrome/a.cc": _lines(30, {10: "line 10 globenet"})})
        self.assertEqual(r.status, "obsolete")

    def test_deleted_file_is_conflict(self):
        r = self.rebase({"chrome/a.cc": None})
        self.assertEqual(r.status, "conflict")


class SeriesFileTest(unittest.TestCase):
    def test_repo_series_loads(self):
        patches = globenet.load_series()
        self.assertTrue(patches, "patches/series is empty")
        for p in patches:
            self.assertTrue(p.header.strip(), f"{p.name} has no description header")


if __name__ == "__main__":
    unittest.main()

