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
    def configure(self, **kw): self.cursor = kw.get("cursor", getattr(self, "cursor", ""))
    def bind(self, event, fn): self.__dict__.setdefault("bindings", {})[event] = fn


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
        self.app.music.feed(["Title: Evening Light"])          # only music: the screen shows Now Playing
        self.app.hotkey_queue.put("brightness+")
        self.app.poll_hotkeys()
        self.assertEqual(len(shown), 1)
        self.app.music.clear()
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

    # -- 3.0: the iDisplay style, iPlay, Statistics, scheduled updates ------------

    def idisplay(self):
        self.app.cfg.set("display", "style", "idisplay")
        self.app.pages.clear()
        self.app.splash_until = 0.0

    def test_style_setting(self):
        self.app.pages.clear()
        self.assertEqual(self.app.style, "rescreen")           # ReScreen's own look by default
        self.assertIsNone(self.app.view().desk)
        self.press("s")
        page = self.app.pages[-1]
        page.sel = [i for i, _ in page.items(self.app)].index("style")
        self.press("Right")
        self.assertEqual(self.app.cfg["display"]["style"], "idisplay")
        self.assertIn("Style: iDisplay", self.app.toast)
        self.assertIsNotNone(self.app.view().desk)              # the desktop, menu bar and dock
        self.app.redraw()
        text = self.drawn_text()
        self.assertIn("iMac Display Ready", text)                # the menu bar: name, status, network
        self.assertIn("Home Network", text)
        self.assertNotIn("Enter opens it", text)                 # no key instructions up there
        self.press("Right")
        self.assertEqual(self.app.cfg["display"]["style"], "rescreen")
        self.assertIsNone(self.app.view().desk)

    def test_dock(self):
        self.idisplay()
        self.app.redraw()
        self.assertIn("iDisplay", self.drawn_text())
        self.press("Right", "Return")                          # Moonlight
        self.assertIsInstance(self.app.pages[-1], home.MoonlightPage)
        self.press("Escape")
        self.assertEqual(self.app.pages, [])
        self.press("Left", "Left")                             # round to Power
        self.assertEqual(home.desktop.APPS[self.app.dock_sel][0], "power")
        self.press("Return")
        self.assertIn("Turn Off", [r.label for r in self.app.pages[-1].panel(self.app).rows])
        self.press("Escape")
        self.press("Up")                                       # up and down: still brightness
        self.assertEqual(self.app.toast, "Brightness")
        self.app.dock_sel = 0
        self.press("XF86AudioPlay")                            # the white Apple Remote's centre button
        self.assertIsInstance(self.app.pages[-1], home.AirPlayPage)

    # -- the mouse -----------------------------------------------------------

    def spot(self, *action):
        """The middle of the place a click does `action` (the screen is drawn afresh first)."""
        self.app.last_drawn = None
        self.app.redraw()
        for x1, y1, x2, y2, act in reversed(self.app.painter.hits):
            if act[:len(action)] == action:
                return (x1 + x2) / 2, (y1 + y2) / 2
        self.fail(f"nothing to click for {action}: {[h[4] for h in self.app.painter.hits]}")

    def click(self, *action):
        x, y = self.spot(*action)
        self.app.on_click(SimpleNamespace(x=x, y=y))

    def test_mouse_on_the_desktop(self):
        self.idisplay()
        settings = [k for k, _ in home.desktop.APPS].index("settings")
        self.assertEqual(self.app.cursor, "none")              # no pointer until the mouse moves
        x, y = self.spot("dock", settings)
        self.app.on_motion(SimpleNamespace(x=x, y=y))
        self.assertEqual(self.app.cursor, "left_ptr")
        self.assertEqual(self.app.dock_hover, settings)        # the icon under the pointer grows
        self.app.redraw()
        self.assertIn("Settings", self.drawn_text())           # ...with its name above it
        self.press("Left")                                     # a key hides the pointer again
        self.assertEqual(self.app.cursor, "none")
        self.assertIsNone(self.app.dock_hover)
        self.click("dock", settings)
        page = self.app.pages[-1]
        self.assertIsInstance(page, home.SettingsPage)
        self.app.on_wheel(1)                                   # the wheel moves down the list
        self.assertEqual(page.sel, 1)
        self.click("row", 0)                                   # Name: a click opens it
        self.assertIsInstance(self.app.pages[-1], home.TextPage)
        self.click("key", "Escape")                            # the red dot closes the window
        self.assertIs(self.app.pages[-1], page)
        self.click("dock", 0)                                  # another app's icon: its window instead
        self.assertEqual(len(self.app.pages), 1)
        self.assertIsInstance(self.app.pages[-1], home.AirPlayPage)
        self.app.pages.clear()
        self.app.blank()
        self.click("dock", settings)                           # a dark screen: the click only wakes it
        self.assertFalse(self.app.blanked)
        self.assertEqual(self.app.pages, [])
        self.app.last_activity -= 5
        self.app.update()
        self.assertEqual(self.app.cursor, "left_ptr")
        self.app.pointer_seen -= 5                             # still for a while: the pointer hides
        self.app.update()
        self.assertEqual(self.app.cursor, "none")

    def test_mouse_in_now_playing(self):
        self.idisplay()
        self.app.open_app("iplay")
        self.app.music.feed(["Title: Evening Light", "Artist: The Quiet Hours"])
        self.click("media", 2)
        self.assertIn("(demo) next", self.app.toast)
        x1, x2 = next(h[4][1:] for h in self.app.painter.hits if h[4][0] == "volume")
        _, y = self.spot("volume")
        self.app.on_click(SimpleNamespace(x=x1 + (x2 - x1) / 4, y=y))
        self.assertAlmostEqual(self.app.volume_level, 0.25, places=2)
        self.app.on_drag(SimpleNamespace(x=x2 + 50, y=y))      # dragged past the end: all the way up
        self.app.on_release(SimpleNamespace(x=x2 + 50, y=y))
        self.assertEqual(self.app.volume_level, 1.0)
        self.assertIsNone(self.app.dragging)

    def test_mouse_in_rescreen_style(self):
        self.app.pages.clear()
        self.click("key", "s")                                 # the [S] Settings hint at the bottom
        self.assertIsInstance(self.app.pages[-1], home.SettingsPage)
        self.click("key", "Escape")
        self.assertEqual(self.app.pages, [])
        self.app.show_power()
        rows = [r.label for r in self.app.pages[-1].panel(self.app).rows]
        self.click("button", rows.index("Cancel"))
        self.assertEqual(self.app.pages, [])
        opened = []
        self.app.open_moonlight = lambda: opened.append(True)
        self.click("key", "m")                                 # the Moonlight card: like pressing M
        self.assertEqual(opened, [True])
        hosts = []
        self.app.host_key = hosts.append
        self.click("key", "2")                                 # a computer in it: like pressing its number
        self.assertEqual(hosts, [2])

    def test_fan_details(self):
        self.app.pages.clear()
        self.press("s")
        page = self.app.pages[-1]
        page.sel = [i for i, _ in page.items(self.app)].index("fan_speeds")
        self.press("Return")
        self.assertEqual(self.title(), "Fans")
        self.assertIn("ReScreen is keeping the hard drive fan quiet", " ".join(self.app.pages[-1].panel(self.app).lines))
        self.press("Return")                                   # OK
        self.assertIs(self.app.pages[-1], page)

    def test_statistics(self):
        self.idisplay()
        self.app.dock_sel = [k for k, _ in home.desktop.APPS].index("stats")
        self.press("Return")
        self.assertEqual(self.title(), "Statistics")
        rows = {r.label: r.value for r in self.app.pages[-1].panel(self.app).rows}
        self.assertEqual(rows["Model"], "iMac (21.5-inch, Mid 2011)")
        self.assertEqual(rows["iDisplay version"], self.app.version)
        self.press("Return")                                   # Internet speed: test it
        self.assertIn("84 Mbps", self.app.pages[-1].panel(self.app).rows[0].value)
        self.app.cfg.set("display", "style", "rescreen")
        self.assertEqual(self.title(), "About this iMac")      # its name in ReScreen's own look

    def test_iplay(self):
        self.idisplay()
        self.app.open_app("iplay")
        self.assertEqual(self.app.media(1).title, "Not playing")
        self.app.music.feed(["==============Audio Metadata=============", "Album: Lakeside Sessions",
                             "Artist: The Quiet Hours", "Title: Evening Light",
                             "audio progress (min:sec): 1:02; remaining: 2:31; track length 3:33"])
        m = self.app.media(1)
        self.assertEqual((m.title, m.artist, m.length), ("Evening Light", "The Quiet Hours", 213))
        self.press("Return")                                   # play/pause
        self.assertIn("(demo) playpause", self.app.toast)
        self.assertFalse(self.app.music.song.playing)
        self.press("Left", "Return")
        self.assertIn("(demo) previous", self.app.toast)
        self.press("XF86AudioNext")
        self.assertIn("(demo) next", self.app.toast)
        self.app.redraw()
        self.assertIn("Evening Light", self.drawn_text())
        self.press("Escape")
        self.assertEqual(self.app.iplay_closed, ("Evening Light", "The Quiet Hours", "Lakeside Sessions"))

    def test_now_playing_opens_with_the_music(self):
        self.app.pages.clear()
        log = self.app.music.log.path
        log.write_text("raop starting\n")
        self.app.music.poll()
        self.app.airplay_live = True

        def say(text):
            with open(log, "a") as f:
                f.write(text + "\n")
            self.app.watch_music()
        say("==============Audio Metadata=============\nArtist: The Quiet Hours\nTitle: Evening Light")
        self.assertIsInstance(self.app.pages[-1], home.NowPlayingPage)
        self.press("Escape")
        say("audio progress (min:sec): 1:30; remaining: 2:03; track length 3:33")
        self.assertEqual(self.app.pages, [])                   # closed: not again for this song
        say("==============Audio Metadata=============\nTitle: Morning Rain")
        self.assertTrue(self.app.pages[-1].auto)               # the next song opens it again
        self.app.airplay_live = False                          # the phone stopped
        self.app.watch_music()
        self.assertEqual(self.app.pages, [])
        self.assertIsNone(self.app.music.song)

    def test_schedule_an_update(self):
        try:
            self.check_for_updates("v9.0")
            self.assertEqual(self.title(), "ReScreen 9.0 is available")
            self.press("Down", "Return")                       # Schedule the update…
            self.assertEqual(self.title(), "Schedule the update")
            self.press("Return")                               # Tonight at 2:00 AM
            self.assertEqual(self.app.pages, [])
            when, tag = home.load_schedule()
            self.assertEqual((home.datetime.datetime.fromtimestamp(when).hour, tag), (2, "9.0"))
            self.assertIn("will install at 2:00 AM", self.app.toast)
            self.press("s")
            items = dict(self.app.pages[-1].items(self.app))
            self.assertEqual(items["check_updates"].value, "Scheduled 2:00 AM")
            self.check_for_updates("v9.0")
            self.assertIn("Cancel the scheduled update", [r.label for r in self.app.pages[-1].panel(self.app).rows])
            self.press("Down", "Return")
            self.assertIsNone(home.load_schedule())
            self.assertIsNone(self.app.scheduled)
        finally:
            self.app.demo = True

    def test_scheduled_time(self):
        now = home.datetime.datetime(2026, 12, 10, 18, 30)
        self.assertEqual(home.next_time_at(2, now), home.datetime.datetime(2026, 12, 11, 2, 0))
        self.assertEqual(home.next_time_at(2, now.replace(hour=1)), home.datetime.datetime(2026, 12, 10, 2, 0))

    @unittest.skipUnless(HAVE_PIL, "needs Pillow")
    def test_draws_with_pillow(self):
        self.assertIsNotNone(self.app.painter.art)
        kinds = {it["kind"] for it in self.app.canvas.items.values()}
        self.assertIn("image", kinds)


if __name__ == "__main__":
    unittest.main()
