"""Tests for the automatic updater (files/update.py). Run: python3 -m unittest discover tests"""

import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
import update  # noqa: E402


class Versions(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(update.norm(" v2.1\n"), "2.1")
        self.assertEqual(update.norm("V3"), "3")

    def test_is_newer(self):
        self.assertTrue(update.is_newer("v2.1", "unknown"))
        self.assertTrue(update.is_newer("v2.1", "2.0"))
        self.assertTrue(update.is_newer("v2.10", "2.9"))
        self.assertFalse(update.is_newer("v2.1", "2.1"))
        self.assertFalse(update.is_newer("2.1", "v2.1"))
        self.assertFalse(update.is_newer("v2.1", "2.2"))          # don't go back to an older release
        self.assertTrue(update.is_newer("v2.1-fix", "2.1"))      # names that aren't numbers: just different
        self.assertFalse(update.is_newer("", "2.1"))

    def test_installed_version(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "version"
            self.assertEqual(update.installed_version(f), "unknown")
            f.write_text("2.1\n")
            self.assertEqual(update.installed_version(f), "2.1")

    def test_settings(self):
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / "rescreen.conf"
            self.assertEqual(update.load_settings(conf), (True, update.DEFAULT_REPO))   # no file
            conf.write_text("[display]\nname = X\n")
            self.assertEqual(update.load_settings(conf), (True, update.DEFAULT_REPO))   # older file
            conf.write_text("[updates]\nautomatic = no\nrepository = someone/fork\n")
            self.assertEqual(update.load_settings(conf), (False, "someone/fork"))


class Releases(unittest.TestCase):
    def test_parse_release(self):
        self.assertEqual(update.parse_release(json.dumps({"tag_name": "v2.1", "name": "x"}).encode()), "v2.1")
        for bad in (b"not json", b"{}", json.dumps({"tag_name": "../etc"}).encode(),
                    json.dumps({"tag_name": ""}).encode(), json.dumps({"tag_name": 5}).encode()):
            with self.assertRaises(update.UpdateError):
                update.parse_release(bad)

    def make_release(self, top: str, files: dict[str, str]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for name, text in files.items():
                data = text.encode()
                info = tarfile.TarInfo(f"{top}/{name}")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    def test_download_unpacks_the_release(self):
        archive = self.make_release("rescreen-2.1", {"install.sh": "echo hi\n", "files/home.py": "# home\n",
                                                     "files/VERSION": "2.1\n"})
        urls = []
        old = update.fetch
        update.fetch = lambda url, timeout=30: urls.append(url) or archive
        try:
            with tempfile.TemporaryDirectory() as d:
                src = update.download("me/rescreen", "v2.1", Path(d))
                self.assertEqual(src.name, "rescreen-2.1")
                self.assertTrue((src / "install.sh").is_file())
        finally:
            update.fetch = old
        self.assertEqual(urls, ["https://github.com/me/rescreen/archive/refs/tags/v2.1.tar.gz"])

    def test_download_refuses_something_else(self):
        archive = self.make_release("other", {"README.md": "hello\n"})
        old = update.fetch
        update.fetch = lambda url, timeout=30: archive
        try:
            with tempfile.TemporaryDirectory() as d, self.assertRaises(update.UpdateError):
                update.download("me/rescreen", "v2.1", Path(d))
        finally:
            update.fetch = old


class Waiting(unittest.TestCase):
    def test_waits_until_the_screen_is_free(self):
        answers = iter(["AirPlay", "AirPlay", "a DVD", ""])
        t = [0.0]
        slept = []
        free = update.wait_until_free(3600, busy=lambda: next(answers),
                                      sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)),
                                      clock=lambda: t[0])
        self.assertTrue(free)
        self.assertEqual(len(slept), 3)

    def test_gives_up(self):
        t = [0.0]
        free = update.wait_until_free(300, busy=lambda: "Moonlight",
                                      sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
        self.assertFalse(free)


class Main(unittest.TestCase):
    def run_main(self, argv, *, automatic=True, installed="2.0", tag="v2.1"):
        calls = []
        saved = {k: getattr(update, k) for k in ("load_settings", "installed_version", "latest_release", "log")}
        update.load_settings = lambda: (automatic, "me/rescreen")
        update.installed_version = lambda: installed
        update.latest_release = lambda repo: calls.append(repo) or tag
        update.log = lambda msg: calls.append(msg)
        try:
            return update.main(argv), calls
        finally:
            for k, v in saved.items():
                setattr(update, k, v)

    def test_off(self):
        rc, calls = self.run_main([], automatic=False)
        self.assertEqual(rc, 0)
        self.assertNotIn("me/rescreen", calls)          # didn't even ask GitHub

    def test_up_to_date(self):
        rc, calls = self.run_main(["--check"], installed="2.1")
        self.assertEqual(rc, 0)
        self.assertTrue(any("up to date" in c for c in calls))

    def test_asked_in_the_settings(self):
        # Settings -> Check for updates installs even with automatic updates off
        rc, calls = self.run_main(["--asked"], automatic=False)
        self.assertTrue(any("2.0 -> 2.1" in c for c in calls))
        if update.os.geteuid() != 0:
            self.assertEqual(rc, 2)                      # (stops at "run this as root" in a test)

    def test_one_update_at_a_time(self):
        with tempfile.TemporaryDirectory() as d:
            first = update.lock(Path(d) / "lock")
            self.assertIsNotNone(first)
            self.assertIsNone(update.lock(Path(d) / "lock"))     # the nightly one finds it taken
            first.close()
            again = update.lock(Path(d) / "lock")
            self.assertIsNotNone(again)
            again.close()

    def test_check_finds_an_update(self):
        rc, calls = self.run_main(["--check"], automatic=False)
        self.assertEqual(rc, 10)
        self.assertTrue(any("2.0 -> 2.1" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
