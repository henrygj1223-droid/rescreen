"""Tests for the parts of ReScreen that don't need an iMac. Run: python3 -m unittest discover tests"""

import configparser
import datetime
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
sys.path.insert(0, str(ROOT / "tools"))
import dvdplayer  # noqa: E402
import home  # noqa: E402
import preview  # noqa: E402

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


def cfg_with(text: str = ""):
    with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
        f.write(text)
    return home.load_config(Path(f.name))


class ParseLinks(unittest.TestCase):
    IP = json.dumps([
        {"ifname": "lo", "flags": ["LOOPBACK", "UP"], "addr_info": [{"family": "inet", "local": "127.0.0.1"}]},
        {"ifname": "enp2s0f0", "flags": ["BROADCAST", "UP"],
         "addr_info": [{"family": "inet", "local": "169.254.31.7"}]},
        {"ifname": "wlp3s0", "flags": ["UP"], "addr_info": [{"family": "inet", "local": "192.168.1.40"},
                                                            {"family": "inet", "local": "169.254.9.9"}]},
        {"ifname": "thunderbolt0", "flags": ["UP"], "addr_info": [{"family": "inet", "local": "169.254.2.2"}]},
        {"ifname": "enp9", "flags": ["BROADCAST"], "addr_info": [{"family": "inet", "local": "10.0.0.2"}]},
    ])

    def test_kinds_and_filtering(self):
        links = home.parse_links(self.IP)
        self.assertEqual([(lk.kind, lk.address) for lk in links], [
            ("direct", "169.254.31.7"),
            ("wifi", "192.168.1.40"),          # link-local hidden when a real address exists
            ("thunderbolt", "169.254.2.2"),
        ])

    def test_bad_input(self):
        self.assertEqual(home.parse_links(""), [])
        self.assertEqual(home.parse_links("not json"), [])

    def test_network_text(self):
        links = home.parse_links(self.IP)[:2]
        text = home.network_text(links, "Home", "imac-display")
        self.assertIn("Wi-Fi “Home”  192.168.1.40", text)
        self.assertTrue(text.endswith("imac-display.local"))
        self.assertIn("Wi-Fi network", home.network_text([], "", "x"))


class ParseAvahi(unittest.TestCase):
    def test_resolved_entries(self):
        out = "\n".join([
            "+;enp2s0f0;IPv4;Studio-PC;_nvstream._tcp;local",
            "=;enp2s0f0;IPv6;Studio-PC;_nvstream._tcp;local;studio.local;fe80::1;47989;",
            "=;enp2s0f0;IPv4;Studio-PC;_nvstream._tcp;local;studio.local;169.254.4.4;47989;",
            "=;wlp3s0;IPv6;Mac\\032mini;_nvstream._tcp;local;mini.local;fd00::5;47989;",
        ])
        hosts = home.parse_avahi(out)
        self.assertEqual(hosts["Studio-PC"].address, "169.254.4.4")
        self.assertEqual(hosts["Mac mini"].address, "fd00::5")
        self.assertEqual(len(hosts), 2)

    def test_unescape(self):
        self.assertEqual(home.avahi_unescape("A\\032B\\.C"), "A B.C")


class Wifi(unittest.TestCase):
    def test_parse_nmcli(self):
        out = "\n".join([
            " :Cafe Guest:30::",
            "*:Home\\:Net:82:WPA2",
            " :Home\\:Net:60:WPA2",
            " :Neighbours:41:WPA1 WPA2",
            " ::70:WPA2",                      # hidden network
            " :Back\\\\slash:55:--",
        ])
        nets = home.parse_nmcli_wifi(out)
        self.assertEqual([n.ssid for n in nets], ["Home:Net", "Back\\slash", "Neighbours", "Cafe Guest"])
        self.assertTrue(nets[0].in_use and nets[0].secure and nets[0].signal == 82)
        self.assertFalse(nets[1].secure)
        self.assertFalse(nets[3].secure)

    def test_split_terse(self):
        self.assertEqual(home.split_terse("a\\:b:c\\\\:"), ["a:b", "c\\", ""])

    def test_signal_words(self):
        self.assertEqual([home.signal_words(s) for s in (90, 50, 10)], ["Strong", "Good", "Weak"])


class Commands(unittest.TestCase):
    def test_uxplay_defaults(self):
        cmd = home.uxplay_cmd(cfg_with(), 2560, 1440)
        self.assertEqual(cmd[:3], ["uxplay", "-n", "iMac Display"])
        for flag in ("-nh", "-p", "-fs", "-nohold", "-nofreeze"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("-s") + 1], "2560x1440@60")
        self.assertEqual(cmd[cmd.index("-vsync") + 1], "no")
        self.assertEqual(cmd[cmd.index("-reset") + 1], "2")
        self.assertNotIn("-pin", cmd)

    def test_uxplay_options(self):
        cfg = cfg_with("[display]\nname = Den TV\n[airplay]\npin = 1234\nlow_latency = no\n"
                       "allow_takeover = no\nextra_args = -avdec -vs glimagesink\n")
        cmd = home.uxplay_cmd(cfg, 1920, 1080)
        self.assertEqual(cmd[2], "Den TV")
        self.assertEqual(cmd[cmd.index("-pin") + 1], "1234")
        self.assertNotIn("-vsync", cmd)
        self.assertNotIn("-nohold", cmd)
        # -avdec resets UxPlay's converter, so ReScreen's comes after it
        self.assertEqual(cmd[-5:-2], ["-avdec", "-vs", "glimagesink"])
        self.assertEqual(cmd[-2:], ["-vc", home.fill_converter(1920, 1080)])

    def test_uxplay_pads_the_picture_to_the_screen(self):
        cmd = home.uxplay_cmd(cfg_with(), 1920, 1080)
        conv = cmd[cmd.index("-vc") + 1]
        self.assertTrue(conv.startswith("videoconvert ! "))
        self.assertIn("videoscale add-borders=true", conv)
        self.assertTrue(conv.endswith("video/x-raw,width=1920,height=1080,pixel-aspect-ratio=1/1"))
        self.assertEqual(cmd.count("-vc"), 1)
        # Someone who chose their own converter keeps it
        mine = home.uxplay_cmd(cfg_with("[airplay]\nextra_args = -vc 'videoconvert'\n"), 1920, 1080)
        self.assertEqual(mine[-2:], ["-vc", "videoconvert"])
        self.assertEqual(mine.count("-vc"), 1)
        self.assertNotIn("-vc", home.uxplay_cmd(cfg_with("[airplay]\nextra_args = -v4l2\n"), 1920, 1080))

    def test_uxplay_rejects_bad_pin(self):
        self.assertNotIn("-pin", home.uxplay_cmd(cfg_with("[airplay]\npin = 12a4\n"), 1920, 1080))

    def test_moonlight(self):
        host = home.Host("Studio-PC", "192.168.1.23")
        cmd = home.moonlight_stream_cmd(cfg_with("[moonlight]\nbitrate_kbps = 40000\n"), host, 2560, 1440)
        i = cmd.index("stream")
        self.assertEqual(cmd[i + 1:i + 3], ["192.168.1.23", "Desktop"])
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "2560x1440")
        self.assertEqual(cmd[cmd.index("--bitrate") + 1], "40000")
        self.assertIn("--no-audio-on-host", cmd)
        pair = home.moonlight_pair_cmd(host, "0042")
        self.assertEqual(pair[-4:], ["pair", "192.168.1.23", "--pin", "0042"])


class AirPlayWindow(unittest.TestCase):
    def test_pattern_escapes_the_name(self):
        pat = home.airplay_window_pattern("Sam's iMac (den)")
        self.assertEqual(pat, "^(Sam's iMac \\(den\\)|OpenGL renderer|uxplay|UxPlay)$")
        self.assertTrue(re.fullmatch(pat, "Sam's iMac (den)"))
        self.assertTrue(re.fullmatch(pat, "OpenGL renderer"))
        self.assertFalse(re.fullmatch(pat, "ReScreen"))
        self.assertFalse(re.fullmatch(pat, "Moonlight"))

    def test_parse_geometry(self):
        out = "WINDOW=4194307\nX=0\nY=0\nWIDTH=810\nHEIGHT=1080\nSCREEN=0\n"
        self.assertEqual(home.parse_geometry(out), (0, 0, 810, 1080))
        self.assertIsNone(home.parse_geometry("X=1\nY=2\n"))
        self.assertIsNone(home.parse_geometry(""))

    def test_parse_wmctrl_list(self):
        out = ("0x01000003  0 imac-display ReScreen\n"
               "0x02200001  0 imac-display iMac Display\n"
               "0x02400002 -1 imac-display\n"
               "junk line\n")
        self.assertEqual(home.parse_wmctrl_list(out),
                         [(0x01000003, "ReScreen"), (0x02200001, "iMac Display"), (0x02400002, "")])
        self.assertEqual(home.parse_wmctrl_list(""), [])

    def test_fill_asks_the_window_manager_first_then_takes_over(self):
        cmds, take = home.fill_commands(77, 1920, 1080, attempt=1, taken=False)
        self.assertFalse(take)
        self.assertEqual(cmds[0], ["wmctrl", "-i", "-r", "77", "-b", "add,fullscreen"])
        self.assertEqual(cmds[-1][:5], ["xdotool", "windowmove", "77", "0", "0"])
        self.assertIn("1920", cmds[-1])
        cmds, take = home.fill_commands(77, 1920, 1080, attempt=home.FILL_POLITE_TRIES, taken=False,
                                        have_wmctrl=False)
        self.assertFalse(take)
        self.assertEqual(len(cmds), 1)
        cmds, take = home.fill_commands(77, 1920, 1080, attempt=home.FILL_POLITE_TRIES + 1, taken=False)
        self.assertTrue(take)
        self.assertEqual(cmds[1], ["xdotool", "set_window", "--overrideredirect", "1", "77"])
        self.assertEqual(cmds[0][:2], ["xdotool", "windowunmap"])
        self.assertEqual(cmds[2][:2], ["xdotool", "windowmap"])
        self.assertEqual(cmds[3][1], "windowmove")
        cmds, take = home.fill_commands(77, 1920, 1080, attempt=9, taken=True)
        self.assertFalse(take)
        self.assertEqual([c[1] for c in cmds], ["windowmove"])

    def test_fill_screen_takes_over_a_window_the_manager_keeps_small(self):
        """App.fill_screen against a pretend X server whose window manager ignores
        every move and resize, until the window is taken over."""
        state = {"geo": (555, 0, 810, 1080), "override": False}
        ran = []

        def fake_sh(cmd, timeout=5):
            ran.append(cmd)
            if cmd[:2] == ["xdotool", "getwindowgeometry"]:
                x, y, w, h = state["geo"]
                return 0, f"WINDOW=77\nX={x}\nY={y}\nWIDTH={w}\nHEIGHT={h}\nSCREEN=0\n"
            if cmd[:2] == ["xdotool", "set_window"]:
                state["override"] = True
            if cmd[:2] == ["xdotool", "windowmove"] and state["override"]:
                state["geo"] = (0, 0, 1920, 1080)
            return 0, ""

        app = SimpleNamespace(W=1920, H=1080, fill_tries={}, taken_over=set())
        app.window_geometry = lambda win: home.App.window_geometry(app, win)
        app.log_windows = lambda why: ran.append(["log", why])
        old = home.sh
        home.sh = fake_sh
        try:
            for _ in range(home.FILL_POLITE_TRIES + 3):
                home.App.fill_screen(app, 77)
        finally:
            home.sh = old
        self.assertEqual(state["geo"], (0, 0, 1920, 1080))
        self.assertIn(77, app.taken_over)
        self.assertEqual(sum(1 for c in ran if c[:2] == ["xdotool", "set_window"]), 1)
        self.assertTrue(any(c[0] == "log" for c in ran))


class Keys(unittest.TestCase):
    def test_standby(self):
        a = home.standby_action
        self.assertEqual(a("Up"), "brightness+")
        self.assertEqual(a("XF86AudioRaiseVolume"), "volume+")       # Apple Remote +
        self.assertEqual(a("XF86AudioLowerVolume"), "volume-")
        self.assertEqual(a("3"), "host:3")
        self.assertEqual(a("XF86AudioPlay"), "dvd")                  # Apple Remote play
        self.assertEqual(a("D"), "dvd")
        self.assertEqual(a("XF86MenuKB"), "settings")                # Apple Remote MENU
        self.assertEqual(a("s"), "settings")
        self.assertEqual(a("Return"), "select")
        self.assertEqual(a("XF86Eject"), "eject")
        self.assertEqual(a("p"), "power")
        self.assertEqual(a("c"), "")                                 # the old C key does nothing now
        self.assertEqual(a("0"), "")

    def test_pages(self):
        a = home.nav_action
        self.assertEqual([a(k) for k in ("Up", "XF86AudioRaiseVolume", "Down", "XF86AudioLowerVolume")],
                         ["up", "up", "down", "down"])
        self.assertEqual([a(k) for k in ("XF86Back", "XF86Forward", "Left", "Right")],
                         ["left", "right", "left", "right"])
        self.assertEqual([a(k) for k in ("Return", "XF86AudioPlay", "Escape", "XF86MenuKB", "x")],
                         ["select", "select", "back", "back", ""])


class View(unittest.TestCase):
    def view(self, **kw):
        args = dict(now=datetime.datetime(2026, 12, 6, 9, 5), links=home.demo_links(), hosts=home.demo_hosts(),
                    paired={"Studio-PC"}, streaming="", airplay="ready", moonlight="ok", hostname="imac-display",
                    dvd=home.DvdInfo("Built-in SuperDrive", "none"))
        conf = kw.pop("conf", "")
        args.update(kw)
        return home.make_view(cfg_with(conf), **args)

    def test_clock(self):
        self.assertEqual(self.view().clock, "9:05 AM")
        self.assertEqual(home.format_clock(datetime.datetime(2026, 1, 1, 0, 7), "12h"), "12:07 AM")
        self.assertEqual(home.format_clock(datetime.datetime(2026, 1, 1, 13, 7), "24h"), "13:07")

    def test_cards(self):
        v = self.view()
        self.assertEqual([c.title for c in v.cards], ["AirPlay", "Moonlight", "DVD"])
        self.assertEqual([c.icon for c in v.cards], ["airplay", "moonlight", "dvd"])
        self.assertEqual(v.keys[0], ("S", "Settings"))
        self.assertNotIn("C", [k for k, _ in v.keys])
        moon = [ln.text for ln in v.cards[1].lines]
        self.assertIn("Paired. Connects by itself", moon)
        self.assertIn("Press 2 to pair", moon)
        self.assertNotIn("Thunderbolt", repr(v))

    def test_no_dvd_drive(self):
        v = self.view(dvd=None, links=[])
        self.assertEqual(len(v.cards), 2)
        self.assertEqual(v.status, "Not connected to a network")

    def test_dvd_states(self):
        disc = self.view(dvd=home.DvdInfo("Built-in SuperDrive", "disc", "Planet Earth")).cards[2]
        self.assertEqual(disc.status, "Ready to play")
        self.assertEqual(disc.lines[0].text, "“Planet Earth”")
        playing = self.view(dvd=home.DvdInfo("USB DVD drive", "playing"))
        self.assertEqual(playing.cards[2].status, "Playing")
        self.assertEqual(playing.status, "Playing a DVD")
        self.assertEqual(self.view(dvd=home.DvdInfo("USB DVD drive", "audio")).cards[2].status, "Music CD")
        self.assertIn("Press E", disc.lines[2].text)
        keys = [k for k, _ in self.view(dvd=home.DvdInfo("Built-in SuperDrive", "disc")).keys]
        self.assertIn("E", keys)                                   # the footer says E ejects
        self.assertNotIn("E", [k for k, _ in self.view().keys])    # ...only when there's a disc
        none = self.view(dvd=home.DvdInfo("USB DVD drive", "none", auto_play=False)).cards[2]
        self.assertEqual(none.lines[0].text, "Put a DVD in the drive.")
        self.assertIn("Press D", none.lines[1].text)

    def test_streaming_status(self):
        v = self.view(streaming="Studio-PC")
        self.assertEqual(v.status, "Showing Studio-PC")
        self.assertIn("Showing now", [ln.text for ln in v.cards[1].lines])

    def test_many_hosts(self):
        hosts = [home.Host(f"PC-{i}", f"10.0.0.{i}") for i in range(1, 7)]
        lines = [ln.text for ln in self.view(hosts=hosts).cards[1].lines]
        self.assertIn("and 3 more (keys 4–6)", lines)


class Settings(unittest.TestCase):
    CONF = ("# ReScreen settings.\n\n[display]\n# The name.\nname = Den TV\nclock = 12h\n\n"
            "[airplay]\n# A code\npin =\n\n[moonlight]\nenabled = yes\n")

    def test_set_conf_text_keeps_comments(self):
        out = home.set_conf_text(self.CONF, "display", "name", "Kitchen\nTV")
        self.assertIn("# The name.\nname = Kitchen TV\n", out)
        self.assertIn("# ReScreen settings.", out)
        cp = configparser.ConfigParser(interpolation=None)
        cp.read_string(out)
        self.assertEqual(cp["display"]["name"], "Kitchen TV")

    def test_set_conf_text_adds_keys_and_sections(self):
        out = home.set_conf_text(self.CONF, "display", "sleep_after_minutes", "30")
        self.assertIn("clock = 12h\nsleep_after_minutes = 30\n\n[airplay]", out)
        out = home.set_conf_text(out, "dvd", "auto_play", "no")
        self.assertTrue(out.endswith("[dvd]\nauto_play = no\n"))
        cp = configparser.ConfigParser(interpolation=None)
        cp.read_string(out)
        self.assertEqual(cp["display"]["sleep_after_minutes"], "30")
        self.assertEqual(cp["dvd"]["auto_play"], "no")

    def test_save_setting(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rescreen.conf"
            path.write_text(self.CONF)
            home.save_setting(path, "airplay", "pin", "4821")
            self.assertEqual(home.load_config(path)["airplay"]["pin"], "4821")
            self.assertIn("# A code\npin = 4821\n", path.read_text())

    def test_items(self):
        items = dict(home.settings_items(cfg_with(self.CONF), ssid="Home", has_dvd=True))
        self.assertEqual(items["name"].value, "Den TV")
        self.assertEqual(items["wifi"].value, "Home")
        self.assertEqual(items["pin"].value, "Off")
        self.assertIn("dvd_auto", items)
        self.assertEqual(list(items)[-1], "done")
        items = dict(home.settings_items(cfg_with("[moonlight]\nenabled = no\n"), ssid="", has_dvd=False))
        self.assertEqual(items["wifi"].value, "Not connected")
        self.assertNotIn("dvd_auto", items)
        self.assertNotIn("auto_connect", items)

    def test_updates_and_version(self):
        items = dict(home.settings_items(cfg_with(self.CONF), ssid="Home", has_dvd=True, version="2.1"))
        self.assertEqual(items["updates"].value, "On")
        self.assertEqual(items["version"].value, "2.1")
        self.assertEqual(home.cycle_setting(cfg_with(self.CONF), "updates", 1), ("updates", "automatic", "no"))
        self.assertIn("updates", home.CYCLING)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(home.read_version(Path(d)), "unknown")
            (Path(d) / "VERSION").write_text("v2.1\n")
            self.assertEqual(home.read_version(Path(d)), "2.1")
            (Path(d) / "version").write_text("2.2\n")              # the installed copy wins
            self.assertEqual(home.read_version(Path(d)), "2.2")
            status = Path(d) / "status"
            self.assertEqual(home.update_status(status), "")
            status.write_text("Updating ReScreen to 2.2\n  in the background\n")
            self.assertEqual(home.update_status(status), "Updating ReScreen to 2.2 in the background")

    def test_cycle(self):
        cfg = cfg_with(self.CONF)
        self.assertEqual(home.cycle_setting(cfg, "pin", 1, random.Random(1))[:2], ("airplay", "pin"))
        self.assertRegex(home.cycle_setting(cfg, "pin", 1, random.Random(1))[2], r"^\d{4}$")
        self.assertEqual(home.cycle_setting(cfg_with("[airplay]\npin = 1234\n"), "pin", 1), ("airplay", "pin", ""))
        self.assertEqual(home.cycle_setting(cfg, "sleep", 1), ("display", "sleep_after_minutes", "15"))
        self.assertEqual(home.cycle_setting(cfg, "sleep", -1), ("display", "sleep_after_minutes", "5"))
        self.assertEqual(home.cycle_setting(cfg_with("[display]\nsleep_after_minutes = 0\n"), "sleep", 1),
                         ("display", "sleep_after_minutes", "5"))
        self.assertEqual(home.cycle_setting(cfg, "clock", 1), ("display", "clock", "24h"))
        self.assertEqual(home.cycle_setting(cfg, "dvd_auto", 1), ("dvd", "auto_play", "no"))
        self.assertEqual(home.cycle_setting(cfg, "latency", -1), ("airplay", "low_latency", "no"))
        self.assertIsNone(home.cycle_setting(cfg, "name", 1))


class FakeApp:
    """Records what the pages ask home.App to do."""

    def __init__(self):
        self.cfg = cfg_with()
        self.demo = True
        self.scanner = SimpleNamespace(ssid="Home")
        self.links = home.demo_links()
        self.version = "2.1"
        self.disc = "none"
        self.pages, self.calls = [], []

    def open(self, page):
        self.pages.append(page)

    def close(self, page):
        if page in self.pages:
            self.pages.remove(page)

    def __getattr__(self, name):
        if name in ("change_setting", "rename", "open_wifi", "finish_setup", "join_wifi", "cancel_pairing",
                    "check_for_updates", "airplay_code", "open_stats"):
            return lambda *a, **k: self.calls.append((name, a))
        raise AttributeError(name)

    def dvd_enabled(self):
        return True

    def fan_speeds(self):
        return "CPU 940 \u00b7 Drive 1100 \u00b7 DVD 1200 rpm"

    def network_summary(self):
        return "Connected"

    def scheduled_text(self):
        return ""


def key(keysym, char=""):
    return SimpleNamespace(keysym=keysym, char=char), home.nav_action(keysym)


class Pages(unittest.TestCase):
    def press(self, app, page, *keys):
        for k in keys:
            ev, action = key(*k) if isinstance(k, tuple) else key(k)
            page.key(app, ev, action)

    def test_settings(self):
        app, page = FakeApp(), home.SettingsPage()
        app.open(page)
        self.press(app, page, "Down", "Down", "Return")              # AirPlay code: its own page
        self.assertEqual(app.calls[-1], ("airplay_code", ()))
        self.press(app, page, "XF86AudioLowerVolume", "XF86AudioLowerVolume", "XF86Back")   # remote: sleep, left
        self.assertEqual(app.calls[-1], ("change_setting", ("sleep", -1)))
        self.press(app, page, "Up", "Up", "Up", "Up", "Up", "Return")
        self.assertEqual(app.calls[-1][0], "rename")
        self.assertEqual(page.panel(app).rows[page.sel].label, "Display name")
        self.press(app, page, "XF86MenuKB")
        self.assertEqual(app.pages, [])

    def test_check_for_updates_row(self):
        app, page = FakeApp(), home.SettingsPage()
        ids = [i for i, _ in page.items(app)]
        self.assertEqual(ids[ids.index("version") + 1], "check_updates")
        app.open(page)
        page.sel = ids.index("check_updates")
        self.press(app, page, "Return")
        self.assertEqual(app.calls, [("check_for_updates", ())])
        self.assertEqual(app.pages, [page])                       # the settings stay open underneath

    def test_eject_from_settings(self):
        """The Apple Remote has no eject button, and not every keyboard has one."""
        app, page = FakeApp(), home.SettingsPage()
        self.assertNotIn("eject", [i for i, _ in page.items(app)])
        app.disc = "disc"
        ids = [i for i, _ in page.items(app)]
        self.assertEqual(ids[ids.index("dvd_auto") + 1], "eject")
        ejected = []
        app.eject = lambda: ejected.append(True)
        app.open(page)
        page.sel = ids.index("eject")
        self.press(app, page, "Return")
        self.assertEqual(ejected, [True])
        self.assertEqual(app.pages, [])                            # settings close, so "Ejecting…" shows

    def test_text_entry(self):
        app, got = FakeApp(), []
        page = home.TextPage("Name", [], "iMac", got.append)
        app.open(page)
        self.press(app, page, ("BackSpace",), ("space", " "), ("A", "A"), ("Return",))
        self.assertEqual(got, ["iMa A"])
        self.assertEqual(app.pages, [])
        secret = home.TextPage("Password", [], "", got.append, secret=True)
        self.press(app, secret, ("x", "x"), ("y", "y"))
        self.assertEqual(secret.panel(app).entry, "••")
        self.press(app, secret, ("Tab",))
        self.assertEqual(secret.panel(app).entry, "xy")

    def test_digits_only(self):
        app, got = FakeApp(), []
        page = home.TextPage("Code", [], "", got.append, max_len=4, chars="0123456789",
                             valid=lambda t: len(t) == 4)
        app.open(page)
        self.press(app, page, ("1", "1"), ("a", "a"), ("2", "2"), ("Return",))
        self.assertEqual(page.text, "12")                            # letters don't go in
        self.assertEqual(got, [])                                    # two digits: not yet
        self.press(app, page, ("3", "3"), ("4", "4"), ("5", "5"), ("Return",))
        self.assertEqual(got, ["1234"])                              # four at most

    def test_airplay_code_row(self):
        app, page = FakeApp(), home.SettingsPage()
        app.open(page)
        page.sel = [i for i, _ in page.items(app)].index("pin")
        self.press(app, page, "Return")
        self.assertEqual(app.calls, [("airplay_code", ())])          # Enter: the code's own page
        self.press(app, page, "Right")
        self.assertEqual(app.calls[-1], ("change_setting", ("pin", 1)))   # right: on/off, as before

    def test_choice_and_shortcuts(self):
        app, hits = FakeApp(), []
        page = home.Choice("power", "Power", [], [("Turn Off", lambda: hits.append("off")),
                                                  ("Restart", lambda: hits.append("restart")), ("Cancel", None)],
                           shortcuts={"r": 1})
        app.open(page)
        self.press(app, page, ("r", "r"), "Down", "Down", "Down", "Return")
        self.assertEqual(hits, ["restart"])
        self.assertEqual(app.pages, [])                              # Cancel closes it

    def test_wifi(self):
        app, page = FakeApp(), home.WifiPage()
        app.open(page)
        page.start(app)
        rows = page.panel(app).rows
        self.assertEqual(rows[0].value, "Connected")
        self.assertEqual(rows[-1].label, "Look again")
        self.press(app, page, "Down", "Return")                      # a secure, new network asks for a password
        self.assertIsInstance(app.pages[-1], home.TextPage)
        self.press(app, app.pages[-1], ("p", "p"), ("w", "w"), ("Return",))
        self.assertEqual(app.calls[-1][0], "join_wifi")
        self.assertEqual(app.calls[-1][1][1], "pw")
        self.press(app, page, "Down", "Down", "Return")              # open network: straight in
        self.assertEqual(app.calls[-1][1][0].ssid, "Cafe Guest")
        self.assertEqual(app.calls[-1][1][1], "")

    def test_setup(self):
        app, page = FakeApp(), home.SetupPage()
        app.open(page)
        self.assertEqual(page.panel(app).title, "Welcome to ReScreen")
        self.press(app, page, "Return")
        self.assertIn("Name this display", page.panel(app).title)
        self.press(app, page, "Down", "Return")
        self.assertEqual(app.calls[-1][0], "rename")
        self.press(app, page, "Up", "Return", "Return")              # keep the name, continue (connected)
        self.assertEqual(page.panel(app).title, "You’re all set")
        self.press(app, page, "Escape")
        self.assertEqual(page.step, 2)
        page.go(3)
        self.press(app, page, "Return")
        self.assertEqual(app.calls[-1][0], "finish_setup")


class Drawing(unittest.TestCase):
    SIZES = ((2560, 1440), (1920, 1080))

    def test_cards_fit(self):
        """Card text must end above each card's status line, on both iMac sizes, with and without Pillow."""
        for size in self.SIZES:
            for screen in ("standby", "standby-disc", "standby-nodvd"):
                for art in ((True, False) if HAVE_PIL else (False,)):
                    canvas, view = preview.make(*size, screen=screen, art=art)
                    card_top = canvas.H * 0.4
                    texts = [it for it in canvas.items.values() if it["kind"] == "text"]
                    statuses = [it["box"] for it in texts if it["opts"]["text"] in {c.status for c in view.cards}
                                and it["box"][1] > card_top]
                    self.assertEqual(len(statuses), len(view.cards))
                    body = [it["box"][3] for it in texts
                            if card_top < it["box"][1] < min(b[1] for b in statuses) + 1
                            and it["opts"]["text"] not in {c.status for c in view.cards}]
                    self.assertLess(max(body), min(b[1] for b in statuses), f"{size} {screen}")

    def test_pages_fit(self):
        """Every page fits on the screen: in the iDisplay style, between the menu bar and the dock."""
        for size in self.SIZES:
            sc = min(size[0] / 2560, size[1] / 1440)
            pt = SimpleNamespace(W=size[0], H=size[1], p=lambda v, sc=sc: round(v * sc))
            dock_top = home.desktop.dock_layout(pt, len(home.desktop.APPS))[0][1]
            for style, top, bottom in (("rescreen", 0, size[1]), ("idisplay", pt.p(54 + 58), dock_top)):
                for screen in preview.SCREENS:
                    if screen.startswith("standby") or screen == "splash":
                        continue
                    canvas, view = preview.make(*size, screen=screen, art=False, style=style)
                    boxes = [canvas.bbox(i) for i, it in canvas.items.items() if "pn" in it["tags"]]
                    self.assertGreater(min(b[1] for b in boxes), top, f"{size} {style} {screen}")
                    self.assertLess(max(b[3] for b in boxes), bottom, f"{size} {style} {screen}")
                    svg = canvas.svg()
                    self.assertTrue(svg.startswith("<svg"))

    def test_toast_and_art(self):
        svg = preview.render(1920, 1080, "standby", toast="Volume", level=0.4, art=HAVE_PIL)
        self.assertIn("Volume", svg)
        if HAVE_PIL:
            self.assertIn("data:image/jpeg;base64", svg)            # the wallpaper
            self.assertIn("data:image/png;base64", svg)             # see-through glass and icons

    @unittest.skipUnless(HAVE_PIL, "needs Pillow")
    def test_icons(self):
        art = home.Art(320, 180)
        for kind in home.ICON_COLORS:
            im = art.icon(kind, 64)
            self.assertEqual(im.size, (64, 64))
            self.assertEqual(im.getpixel((0, 0))[3], 0)            # rounded corner is see-through
            self.assertEqual(im.getpixel((32, 32))[3], 255)


class Eject(unittest.TestCase):
    """dvdplayer.eject against a pretend drive."""

    def run_eject(self, ioctl_errors, eject_rc=0, eject_err="", disc_in=None):
        """disc_in(calls) says whether the disc is still in; by default it comes out once asked."""
        import errno as e
        calls = {"ioctl": 0, "eject": [], "slept": 0, "unlocked": 0}
        errors = list(ioctl_errors)

        def fake_ioctl(fd, req, arg):
            if req == dvdplayer.CDROM_LOCKDOOR:
                calls["unlocked"] += 1
                return 0
            calls["ioctl"] += 1
            if errors:
                code = errors.pop(0)
                if code:
                    raise OSError(code, e.errorcode.get(code, "error"))

        def fake_run(cmd, **kw):
            calls["eject"].append(cmd)
            return SimpleNamespace(returncode=eject_rc, stdout="", stderr=eject_err)

        def status(device):
            still = disc_in(calls) if disc_in else False
            return dvdplayer.CDS_DISC_OK if still else dvdplayer.CDS_TRAY_OPEN

        saved = (dvdplayer.os.open, dvdplayer.os.close, dvdplayer.fcntl.ioctl, dvdplayer.subprocess.run)
        dvdplayer.os.open = lambda path, flags: 99
        dvdplayer.os.close = lambda fd: None
        dvdplayer.fcntl.ioctl = fake_ioctl
        dvdplayer.subprocess.run = fake_run
        try:
            result = dvdplayer.eject("/dev/sr0", tries=4, status=status,
                                     sleep=lambda s: calls.__setitem__("slept", calls["slept"] + 1))
        finally:
            dvdplayer.os.open, dvdplayer.os.close, dvdplayer.fcntl.ioctl, dvdplayer.subprocess.run = saved
        return result, calls

    def test_ejects(self):
        (ok, why), calls = self.run_eject([0])
        self.assertTrue(ok)
        self.assertEqual(calls["ioctl"], 1)
        self.assertEqual(calls["unlocked"], 1)                    # unlocked first
        self.assertEqual(calls["eject"], [])

    def test_waits_while_the_drive_is_busy(self):
        import errno as e
        (ok, why), calls = self.run_eject([e.EBUSY, e.EBUSY, 0])
        self.assertTrue(ok)
        self.assertEqual((calls["ioctl"], calls["slept"]), (3, 2))
        self.assertIn("retries", why)

    def test_falls_back_to_the_eject_command(self):
        import errno as e
        (ok, why), calls = self.run_eject([e.EIO])
        self.assertTrue(ok)
        self.assertEqual(calls["eject"], [["eject", "-s", "/dev/sr0"]])
        (ok, why), calls = self.run_eject([e.EBUSY] * 4, eject_rc=1, eject_err="eject: unable to eject")
        self.assertFalse(ok)
        self.assertEqual(calls["ioctl"], 4)
        self.assertIn("stayed busy", why)
        self.assertIn("unable to eject", why)

    def test_a_drive_that_says_yes_but_keeps_the_disc(self):
        # the eject ioctl "works" but the disc stays in; the drive's SCSI eject gets it out
        (ok, why), calls = self.run_eject([0], disc_in=lambda c: not c["eject"])
        self.assertTrue(ok)
        self.assertEqual(why, "with eject -s")
        self.assertEqual(calls["eject"], [["eject", "-s", "/dev/sr0"]])
        # nothing gets it out: say so, with every way tried
        (ok, why), calls = self.run_eject([0], disc_in=lambda c: True)
        self.assertFalse(ok)
        self.assertEqual(calls["eject"], [["eject", "-s", "/dev/sr0"], ["eject", "/dev/sr0"]])
        self.assertIn("the drive said yes, but the disc stayed in", why)
        self.assertIn("eject -s: the disc stayed in", why)

    def test_came_out(self):
        states = iter([dvdplayer.CDS_DRIVE_NOT_READY, dvdplayer.CDS_DISC_OK, dvdplayer.CDS_NO_DISC])
        self.assertTrue(dvdplayer.came_out("/dev/sr0", sleep=lambda s: None, status=lambda d: next(states)))
        self.assertFalse(dvdplayer.came_out("/dev/sr0", seconds=1, sleep=lambda s: None,
                                            status=lambda d: dvdplayer.CDS_DISC_OK))
        self.assertIsNone(dvdplayer.came_out("/dev/sr0", sleep=lambda s: None, status=lambda d: None))


class Drives(unittest.TestCase):
    def test_models(self):
        self.assertEqual(dvdplayer.parse_mac_model("iMac12,1\n"), ("iMac", 12, 1))
        self.assertIsNone(dvdplayer.parse_mac_model("To Be Filled By O.E.M."))
        self.assertTrue(dvdplayer.has_builtin_superdrive("iMac12,2"))
        self.assertTrue(dvdplayer.has_builtin_superdrive("iMac9,1"))
        self.assertFalse(dvdplayer.has_builtin_superdrive("iMac13,1"))
        self.assertFalse(dvdplayer.has_builtin_superdrive("MacBookPro8,1"))

    def test_labels(self):
        built_in = dvdplayer.Drive("/dev/sr0", False, "HL-DT-ST DVDRW GA32N")
        usb = dvdplayer.Drive("/dev/sr1", True, "USB DVD")
        self.assertEqual(dvdplayer.drive_label(built_in, "iMac12,1"), "Built-in SuperDrive")
        self.assertEqual(dvdplayer.drive_label(usb, "iMac12,1"), "USB DVD drive")
        self.assertEqual(dvdplayer.drive_label(built_in, "iMac14,2"), "DVD drive")

    def test_find_drives(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, usb in (("sr1", True), ("sr0", False)):
                real = root / "devices" / ("pci0000:00/usb2/2-1" if usb else "pci0000:00/ata1") / name
                (real / "device").mkdir(parents=True)
                (real / "device" / "model").write_text("DVD  DRIVE \n")
                (root / "block").mkdir(exist_ok=True)
                (root / "block" / name).symlink_to(real)
            (root / "block" / "sda").mkdir()
            drives = dvdplayer.find_drives(root / "block")
            self.assertEqual([(dr.device, dr.usb) for dr in drives], [("/dev/sr0", False), ("/dev/sr1", True)])
            self.assertEqual(drives[0].model, "DVD DRIVE")

    def test_disc_kind(self):
        k = dvdplayer.disc_kind
        self.assertEqual(k(dvdplayer.CDS_NO_DISC, None), "none")
        self.assertEqual(k(dvdplayer.CDS_TRAY_OPEN, None), "open")
        self.assertEqual(k(dvdplayer.CDS_DRIVE_NOT_READY, None), "busy")
        self.assertEqual(k(dvdplayer.CDS_DISC_OK, dvdplayer.CDS_AUDIO), "audio")
        self.assertEqual(k(dvdplayer.CDS_DISC_OK, 101), "disc")
        self.assertEqual(k(dvdplayer.CDS_DISC_OK, 0), "disc")
        self.assertEqual(dvdplayer.disc_state("/nonexistent/sr9"), "unknown")

    def test_pretty_label(self):
        self.assertEqual(dvdplayer.pretty_label("PLANET_EARTH_D1"), "Planet Earth D1")
        self.assertEqual(dvdplayer.pretty_label("Holiday 2009"), "Holiday 2009")
        self.assertEqual(dvdplayer.pretty_label("DVD_VIDEO"), "")


class DvdPlayer(unittest.TestCase):
    def test_menu_keys(self):
        a = lambda k: dvdplayer.dvd_action(k, in_menu=True)  # noqa: E731
        self.assertEqual([a(k) for k in ("XF86AudioRaiseVolume", "XF86AudioLowerVolume", "XF86Back",
                                         "XF86Forward", "Return", "XF86AudioPlay", "XF86MenuKB", "Escape")],
                         ["up", "down", "left", "right", "activate", "activate", "quit", "quit"])

    def test_a_keyboards_volume_keys_in_a_menu(self):
        a = lambda k: dvdplayer.dvd_action(k, in_menu=True, from_remote=False)  # noqa: E731
        self.assertEqual([a(k) for k in ("XF86AudioRaiseVolume", "XF86AudioLowerVolume", "Up", "Down")],
                         ["volume+", "volume-", "up", "down"])

    def test_the_remotes_receiver(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for n, (vendor, product) in enumerate((("05ac", "0250"), ("05ac", "8242"))):     # keyboard, remote
                ids = root / f"event{n}" / "device" / "id"
                ids.mkdir(parents=True)
                (ids / "vendor").write_text(vendor + "\n")
                (ids / "product").write_text(product + "\n")
            self.assertEqual(dvdplayer.find_remote(root), Path("/dev/input/event1"))
            self.assertIsNone(dvdplayer.find_remote(root / "none"))
            rd, wr = os.pipe()
            watch = dvdplayer.RemoteWatch(None)
            self.assertFalse(watch.pressed())                  # no receiver: a volume key is a keyboard's
            watch.path, watch.readable = Path("/dev/input/event1"), True
            threading.Thread(target=watch.read, args=(rd,), daemon=True).start()
            self.assertFalse(watch.pressed())
            os.write(wr, dvdplayer.INPUT_EVENT.pack(0, 0, 4, 4, 0x1e) + dvdplayer.INPUT_EVENT.pack(0, 0, 1, 115, 1))
            for _ in range(100):
                if watch.pressed():
                    break
                time.sleep(0.01)
            self.assertTrue(watch.pressed())                   # + on the remote, just now
            self.assertFalse(watch.pressed(within=0.0))
            os.close(wr)

    def test_film_keys(self):
        a = lambda k: dvdplayer.dvd_action(k, in_menu=False)  # noqa: E731
        self.assertEqual([a(k) for k in ("XF86AudioPlay", "Return", "space", "XF86AudioRaiseVolume", "Down",
                                         "XF86Forward", "XF86Back", "Right", "Left", "XF86MenuKB", "m",
                                         "q", "XF86Eject", "x")],
                         ["pause", "pause", "pause", "volume+", "volume-", "next-chapter", "previous-chapter",
                          "forward", "back", "menu", "menu", "quit", "eject", ""])

    def test_volume_parsers(self):
        self.assertEqual(dvdplayer.parse_wpctl_volume("Volume: 0.40\n"), (40, False))
        self.assertEqual(dvdplayer.parse_wpctl_volume("Volume: 0.35 [MUTED]\n"), (35, True))
        self.assertIsNone(dvdplayer.parse_wpctl_volume("error"))
        self.assertEqual(dvdplayer.parse_amixer_volume("  Front Left: Playback 40 [62%] [-12.00dB] [on]"),
                         (62, False))
        self.assertEqual(dvdplayer.parse_amixer_volume("  Mono: Playback 0 [0%] [off]"), (0, True))


if __name__ == "__main__":
    unittest.main()
