"""Tests for the boot screen following Settings -> Style (files/style.py). Run: python3 -m unittest discover tests"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
import style  # noqa: E402


class Plymouth:
    """A pretend plymouth-set-default-theme."""

    def __init__(self, theme="spinner", code=0):
        self.theme, self.code, self.calls = theme, code, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if len(cmd) == 1:
            return SimpleNamespace(returncode=0, stdout=self.theme + "\n", stderr="")
        if self.code == 0:
            self.theme = cmd[-1]
        return SimpleNamespace(returncode=self.code, stdout="", stderr="no space left")


class StyleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.conf, self.themes = d / "rescreen.conf", d / "themes"
        for theme in ("spinner", "idisplay"):
            (self.themes / theme).mkdir(parents=True)
            (self.themes / theme / f"{theme}.plymouth").write_text("[Plymouth Theme]\n")
        style.LOG = d / "style.log"
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)
        self.tmp.cleanup()

    def write(self, value):
        self.conf.write_text(f"[display]\nname = iMac\nstyle = {value}\n")

    def test_follows_the_style(self):
        p = Plymouth()
        self.write("idisplay")
        self.assertEqual(style.sync(self.conf, True, run=p, themes=self.themes), 0)
        self.assertIn(["plymouth-set-default-theme", "-R", "idisplay"], p.calls)
        self.assertEqual(p.theme, "idisplay")
        self.write("rescreen")
        style.sync(self.conf, True, run=p, themes=self.themes)
        self.assertEqual(p.theme, "spinner")

    def test_nothing_to_do(self):
        p = Plymouth()
        self.conf.write_text("[display]\nname = iMac\n")         # no style yet: ReScreen's own
        style.sync(self.conf, True, run=p, themes=self.themes)
        self.assertEqual(p.calls, [["plymouth-set-default-theme"]])

    def test_installer_skips_the_rebuild(self):
        p = Plymouth()
        self.write("idisplay")
        style.sync(self.conf, False, run=p, themes=self.themes)
        self.assertIn(["plymouth-set-default-theme", "idisplay"], p.calls)

    def test_theme_missing_or_failing(self):
        p = Plymouth()
        self.write("idisplay")
        (self.themes / "idisplay" / "idisplay.plymouth").unlink()
        self.assertEqual(style.sync(self.conf, True, run=p, themes=self.themes), 0)
        self.assertEqual(p.theme, "spinner")
        (self.themes / "idisplay" / "idisplay.plymouth").write_text("")
        self.assertEqual(style.sync(self.conf, True, run=Plymouth(code=1), themes=self.themes), 1)
        self.assertIn("no space left", style.LOG.read_text())

    def test_theme_files(self):
        theme = ROOT / "files" / "plymouth" / "idisplay"
        text = (theme / "idisplay.plymouth").read_text()
        self.assertIn("ModuleName=two-step", text)
        self.assertIn("ImageDir=/usr/share/plymouth/themes/idisplay", text)
        self.assertTrue((theme / "watermark.png").exists())
        self.assertEqual(len(list(theme.glob("throbber-*.png"))), 36)


if __name__ == "__main__":
    unittest.main()
