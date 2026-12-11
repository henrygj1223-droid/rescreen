"""Runs home.App itself (in demo mode) against a stand-in for Tk, pressing keys
the way someone at the iMac would. Run: python3 -m unittest discover tests"""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
sys.path.insert(0, str(ROOT / "tools"))
import home  # noqa: E402
import preview  # noqa: E402

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


class FakeRoot:
    def __init__(self):
        self.after_calls = []
        self.bindings = {}

    def configure(self, **kw): pass
    def attributes(self, *a): pass
    def winfo_screenwidth(self): return 1920
    def winfo_screenheight(self): return 1080
    def bind(self, event, fn): self.bindings[event] = fn
    def protocol(self, *a): pass
    def after(self, ms, fn): self.after_calls.append(fn)
    def focus_force(self): pass
    def focus_get(self): return self
    def winfo_id(self): return 1
    def wm_frame(self): return "0x2"
    def destroy(self): pass


class FakeCanvas(preview.SvgCanvas):
    def __init__(self, root, width, height, **kw):
        super().__init__(width, height)

    def pack(self, **kw): pass
    def configure(self, **kw): pass


class FakeFont:
    def __init__(self, root=None, font=None):
        self.f = font

    def measure(self, text):
        return preview.text_width(text, self.f)


def fake_tk_modules():
    tk = types.ModuleType("tkinter")
    tk.Tk, tk.Canvas, tk.TclError = FakeRoot, FakeCanvas, Exception
    font = types.ModuleType("tkinter.font")
    font.families = lambda root=None: ["Inter", "DejaVu Sans"]
    font.Font = FakeFont
    tk.font = font
    imagetk = types.ModuleType("PIL.ImageTk")
    imagetk.PhotoImage = lambda im, master=None: preview.SvgImage(im)
    return {"tkinter": tk, "tkinter.font": font, "PIL.ImageTk": imagetk}


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {k: sys.modules.get(k) for k in ("tkinter", "tkinter.font", "PIL.ImageTk")}
        sys.modules.update(fake_tk_modules())
        self.old = home.STATE_DIR, home.SETUP_DONE, home.CONF_PATH
        home.STATE_DIR = Path(self.tmp.name)
        home.SETUP_DONE = home.STATE_DIR / "setup-done"
        home.CONF_PATH = home.STATE_DIR / "rescreen.conf"
        home.CONF_PATH.write_text((ROOT / "files" / "rescreen.conf").read_text()
                                  .replace("@NAME@", "iMac Display").replace("@MACOS_MODE@", "grub"))
        os.environ["RESCREEN_SETUP"] = "1"
        self.app = home.App(FakeRoot(), home.load_config(home.CONF_PATH), demo=True)
        self.app.scanner.join(2)
        self.app.drives.join(2)
        self.app.update()

    def tearDown(self):
        os.environ.pop("RESCREEN_SETUP", None)
        home.STATE_DIR, home.SETUP_DONE, home.CONF_PATH = self.old
        for k, v in self.saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        self.tmp.cleanup()

    def press(self, *keys):
        for k in keys:
            char = k if len(k) == 1 else " " if k == "space" else ""
            self.app.on_key(SimpleNamespace(keysym=k, char=char))

    def title(self):
        return self.app.pages[-1].panel(self.app).title if self.app.pages else ""

    def drawn_text(self):
        return " ".join(it["opts"]["text"] for it in self.app.canvas.items.values() if it["kind"] == "text")

    def test_setup_then_standby(self):
        self.assertEqual(self.title(), "Welcome to ReScreen")
        self.assertIn("Welcome to ReScreen", self.drawn_text())
        self.press("Return")                                   # Continue
        self.assertEqual(self.title(), "Name this display")
        self.press("Down", "Return")                           # Choose a different name...
        self.assertIsInstance(self.app.pages[-1], home.TextPage)
        for _ in range(20):
            self.press("BackSpace")
        self.press(*"Den", "space", *"iMac", "Return")
        self.assertEqual(self.app.cfg["display"]["name"], "Den iMac")
        self.assertTrue(self.app.uxplay_restart)
        self.assertEqual(self.title(), "Connect to your network")
        self.press("Return")                                   # Continue (the demo is connected)
        self.assertEqual(self.title(), "You’re all set")
        self.press("XF86AudioPlay")                            # Apple Remote play button selects
        self.assertEqual(self.app.pages, [])
        self.app.update()
        text = self.drawn_text()
        self.assertIn("Den iMac", text)
        self.assertIn("AirPlay", text)
        self.assertIn("Built-in SuperDrive", text)

    def test_settings_and_saving(self):
        self.app.pages.clear()
        self.app.demo = False                                  # really write the settings file
        try:
            self.press("XF86MenuKB")                           # Apple Remote MENU opens settings
            self.assertEqual(self.title(), "Settings")
            self.press("Down", "Down", "Return")               # AirPlay code
            self.assertEqual(self.title(), "AirPlay code")
            self.press("Return")                               # Make up a new code
            pin = self.app.cfg["airplay"]["pin"]
            self.assertRegex(pin, r"^\d{4}$")
            self.assertEqual(home.load_config(home.CONF_PATH)["airplay"]["pin"], pin)
            self.assertIn("# Optional 4-digit code", home.CONF_PATH.read_text())   # comments kept
            self.press("Down", "Down", "Right")                # screen sleep: 10 -> 15
            self.assertEqual(home.load_config(home.CONF_PATH)["display"]["sleep_after_minutes"], "15")
            self.assertEqual(self.app.sleep_after, 15 * 60)
            self.press("Escape")
            self.assertEqual(self.app.pages, [])
        finally:
            self.app.demo = True

    def test_type_your_own_airplay_code(self):
        self.app.pages.clear()
        self.press("s", "Down", "Down", "Return")              # Settings -> AirPlay code
        self.press("Down", "Return")                           # Type your own code...
        self.assertEqual(self.title(), "Type an AirPlay code")
        self.press(*"2468", "Return")
        self.assertEqual(self.app.cfg["airplay"]["pin"], "2468")
        self.assertTrue(self.app.uxplay_restart)               # UxPlay restarts with the new code
        self.assertEqual(self.title(), "Settings")
        self.press("Return")                                   # and it can be turned off again
        self.assertIn("The code now: 2468.", self.app.pages[-1].panel(self.app).lines)
        self.press("Down", "Down", "Return")                   # Turn the code off
        self.assertEqual(self.app.cfg["airplay"]["pin"], "")

    def test_brightness_keys_over_a_picture(self):
        shown = []
        self.app.show_overlay = lambda text, level: shown.append((text, level))
        self.app.hotkey_queue.put("brightness+")
        self.app.poll_hotkeys()
        self.assertEqual(shown, [])                            # standby screen: its own toast shows it
        self.assertIn("Brightness", self.app.toast)
        self.app.airplay_live = True                           # an AirPlay picture covers it
        self.app.hotkey_queue.put("brightness-")
        self.app.poll_hotkeys()
        self.assertEqual(shown, [("Brightness", 0.7)])         # so the indicator goes on top
        waiting = len(self.app.root.after_calls)
        self.app.hotkey_queue.put("ended")                     # hotkeys.py stopped: stop listening
        self.app.poll_hotkeys()
        self.assertEqual(len(self.app.root.after_calls), waiting)

    def test_wifi_from_settings(self):
        self.app.pages.clear()
        self.press("s", "Down", "Return")
        self.assertEqual(self.title(), "Choose a Wi-Fi network")
        self.press("Down", "Down", "Down", "Return")           # Cafe Guest: open network
        self.assertEqual(self.title(), "Joining “Cafe Guest”…")
        for fn in list(self.app.root.after_calls):
            fn()
        self.assertEqual(self.title(), "Settings")
        self.assertIn("Connected to", self.app.toast)

    def check_for_updates(self, latest, started=(0, "", "")):
        """Settings -> Check for updates, with GitHub's answer and sudo's result made up."""
        calls = []

        def fake_latest(repo):
            calls.append(repo)
            if isinstance(latest, Exception):
                raise latest
            return latest
        saved = home.update.latest_release, home.sh_full
        home.update.latest_release = fake_latest
        home.sh_full = lambda cmd, timeout=5: calls.append(cmd) or started
        self.app.pages.clear()
        self.app.demo = False
        try:
            self.press("s")
            page = self.app.pages[-1]
            page.sel = [i for i, _ in page.items(self.app)].index("check_updates")
            self.press("Return")
            self.assertEqual(self.title(), "Checking for updates…")
            for t, _, _ in list(self.app.jobs):
                t.join(5)
            for fn in list(self.app.root.after_calls):
                fn()
        finally:
            home.update.latest_release, home.sh_full = saved
        return calls

    def test_check_for_updates_finds_one(self):
        try:
            calls = self.check_for_updates("v9.0")
            self.assertEqual(calls[0], "henrygj1223-droid/rescreen")
            self.assertEqual(self.title(), "ReScreen 9.0 is available")
            saved = home.sh_full
            home.sh_full = lambda cmd, timeout=5: calls.append(cmd) or (0, "", "")
            try:
                self.press("Return")                               # Install now
            finally:
                home.sh_full = saved
            self.assertEqual(calls[-1], home.UPDATE_NOW)
            self.assertEqual(self.app.pages, [])                   # the standby screen shows the progress
            self.assertIn("Updating ReScreen to 9.0", self.app.toast)
        finally:
            self.app.demo = True

    def test_check_for_updates_up_to_date(self):
        try:
            self.check_for_updates("v" + self.app.version)
            self.assertEqual(self.title(), "ReScreen is up to date")
            self.press("Return")
            self.assertEqual(self.title(), "Settings")             # OK goes back to the settings
        finally:
            self.app.demo = True

    def test_check_for_updates_offline(self):
        try:
            self.check_for_updates(home.update.UpdateError("https://api.github.com/…: Temporary failure"))
            self.assertEqual(self.title(), "Couldn't check for updates")
            self.assertIn("Temporary failure", " ".join(self.app.pages[-1].panel(self.app).lines))
        finally:
            self.app.demo = True

    def test_update_that_cant_start(self):
        try:
            self.check_for_updates("v9.0")
            saved = home.sh_full
            home.sh_full = lambda cmd, timeout=5: (1, "", "sudo: a password is required")
            try:
                self.press("Return")
            finally:
                home.sh_full = saved
            self.assertEqual(self.title(), "Couldn't start the update")
            self.assertIn("update.py --now", " ".join(self.app.pages[-1].panel(self.app).lines))
        finally:
            self.app.demo = True

    def test_power_and_macos(self):
        self.app.pages.clear()
        self.press("p")
        self.assertEqual([r.label for r in self.app.pages[-1].panel(self.app).rows],
                         ["Turn Off", "Restart", "Restart into macOS…", "Cancel"])
        self.press("o")
        self.assertEqual(self.title(), "Restart into macOS?")
        self.press("Escape", "Escape")
        self.assertEqual(self.app.pages, [])

    def test_volume_and_brightness(self):
        self.app.pages.clear()
        self.press("XF86AudioRaiseVolume")
        self.assertEqual((self.app.toast, self.app.toast_level), ("Volume", 0.4))
        self.press("Up")
        self.assertEqual(self.app.toast, "Brightness")
        self.assertIn("Brightness", self.drawn_text())

    def test_dvd_auto_play(self):
        self.app.pages.clear()
        self.assertIsNotNone(self.app.dvd_info())
        self.app.drives.state, self.app.drives.title = "disc", "Planet Earth"
        self.app.update()
        self.assertIn("(demo) dvd", self.app.toast)          # it tried to start the player
        self.assertIn("“Planet Earth”", self.drawn_text())
        self.app.dvd_ended(0, 60)                              # stopped by the viewer:
        self.assertTrue(self.app.dvd_done)                     # no auto-play again until it comes out
        self.app.drives.state = "none"
        self.app.update()
        self.assertFalse(self.app.dvd_done)

    def test_dvd_error_message(self):
        self.app.pages.clear()
        self.app.dvd_ended(3, 5)
        self.assertEqual(self.title(), "Couldn't play this disc")
        self.press("Return")
        self.assertEqual(self.app.pages, [])

    def test_disc_stuck_after_e_in_a_film(self):
        self.app.pages.clear()
        self.app.dvd_ended(home.dvdplayer.EXIT_STUCK, 30)
        self.assertEqual(self.title(), "Couldn't eject the disc")
        self.assertIn("dvd.log", " ".join(self.app.pages[-1].panel(self.app).lines))
        self.app.pages.clear()
        self.app.ejected((False, "eject -s: the disc stayed in"))      # E on the standby screen
        self.assertEqual(self.title(), "Couldn't eject the disc")
        self.app.pages.clear()
        self.app.ejected((True, "with eject -s"))
        self.assertEqual(self.app.pages, [])

    @unittest.skipUnless(HAVE_PIL, "needs Pillow")
    def test_draws_with_pillow(self):
        self.assertIsNotNone(self.app.painter.art)
        kinds = {it["kind"] for it in self.app.canvas.items.values()}
        self.assertIn("image", kinds)


if __name__ == "__main__":
    unittest.main()
