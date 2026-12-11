#!/usr/bin/env python3
"""ReScreen: the iMac's own screen, and the supervisor for everything it shows.

Runs full screen inside the kiosk X session (see session.sh). It
  * keeps UxPlay running, so any Mac, iPhone or iPad can AirPlay to the iMac,
    and closes the AirPlay picture as soon as the device disconnects;
  * finds computers running Sunshine and shows them with Moonlight;
  * plays DVDs from the SuperDrive (or a USB DVD drive) with dvdplayer.py;
  * shows the time, how to connect and the network while nothing is showing;
  * has a first-start setup assistant and a settings screen (name, Wi-Fi, ...);
  * works with the keyboard and with the Apple Remote;
  * turns the panel off when idle and back on when a picture arrives.

Set RESCREEN_DEMO=1 to run it with made-up data and no side effects
(and RESCREEN_SETUP=1 to see the setup assistant).
"""

from __future__ import annotations

import configparser
import datetime
import json
import os
import queue
import random
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dvdplayer  # noqa: E402  (drive, disc and volume helpers; VLC itself only loads in the player)
import fans  # noqa: E402  (fan speeds for the settings page; fans.py itself runs as a service)
import update  # noqa: E402  (Check for updates asks GitHub the way the updater does; it installs as root)
import desktop  # noqa: E402  (the iDisplay style: Settings -> Style)
import nowplaying  # noqa: E402  (music over AirPlay)
import stats  # noqa: E402  (About this iMac / Statistics, and the speed test)

CONF_PATH = Path(os.environ.get("RESCREEN_CONF", "/etc/rescreen.conf"))
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "rescreen"
SETUP_DONE = STATE_DIR / "setup-done"
LIB_DIR = Path(__file__).resolve().parent
# Written by the automatic updater (update.py) while it works, shown on the standby screen.
UPDATE_STATUS = Path("/run/rescreen-update")
UPDATE_NOW = ["sudo", "-n", "/usr/bin/systemctl", "start", "--no-block", "rescreen-update-now.service"]
MOONLIGHT_APP_ID = "com.moonlight_stream.Moonlight"
MOONLIGHT = shlex.split(os.environ.get("RESCREEN_MOONLIGHT", f"flatpak run {MOONLIGHT_APP_ID}"))
DEMO = os.environ.get("RESCREEN_DEMO") == "1"

AIRPLAY_PORT = 7000      # fixed, because UxPlay is started with -p (legacy ports)
AIRPLAY_GRACE = 1.0      # seconds without a connection before the AirPlay picture is closed
SCAN_SECONDS = 4         # how often to look at the network and for Sunshine computers
DRIVE_SECONDS = 2        # how often to look in the DVD drive
HOST_LINGER = 15         # seconds a computer stays listed after it stops answering
MACOS_GRUB_ENTRY = "rescreen-macos"
SLEEP_CHOICES = [5, 10, 15, 30, 60, 0]

# Colours. Text sits on frosted glass over a dark wallpaper.
TEXT = "#ffffff"
SOFT = "#e4e8f0"
MUTED = "#aeb6c6"
DIM = "#8790a4"
ACCENT = "#5aaaff"
GOOD = "#34d158"
WARN = "#ffc83d"
BAD = "#ff6b61"
# Fills drawn over the picture: (red, green, blue, opacity 0-255)
GLASS = (255, 255, 255, 30)
KEYCAP = (255, 255, 255, 44)
BADGE = (255, 255, 255, 40)
BUTTON = (255, 255, 255, 30)
GROUP = (255, 255, 255, 20)
FIELD = (255, 255, 255, 26)
SELECT = (10, 132, 255, 255)
HUD = (24, 26, 34, 220)
TRACK = (255, 255, 255, 60)
FILL = (255, 255, 255, 240)
# Without Pillow (python3-pil) everything is drawn flat, in these
BG = "#0f1526"
DIM_BG = "#0b0f1a"
CARD = "#1b2236"
EDGE = "#2c354b"
PANEL = "#1e2331"
SEPARATOR = "#3a4052"

DEFAULTS = {
    "display": {"name": "iMac Display", "sleep_after_minutes": "10", "clock": "12h", "style": "rescreen"},
    "airplay": {"enabled": "yes", "pin": "", "low_latency": "yes", "allow_takeover": "yes", "extra_args": ""},
    "moonlight": {"enabled": "yes", "auto_connect": "yes", "app": "Desktop", "fps": "60",
                  "bitrate_kbps": "", "audio_on_imac": "yes", "extra_args": ""},
    "dvd": {"enabled": "yes", "auto_play": "yes"},
    "macos": {"mode": "none"},
    "updates": {"automatic": "yes", "repository": "henrygj1223-droid/rescreen"},
    "fans": {"mode": "quiet"},
}


def schedule_file() -> Path:
    return STATE_DIR / "update-scheduled"


def load_schedule(path: Path | None = None) -> tuple[float, str] | None:
    """A scheduled update: (when, as a Unix time; the version), or None."""
    try:
        when, tag = (path or schedule_file()).read_text().split()
        return float(when), tag
    except (OSError, ValueError):
        return None


def next_time_at(hour: int, now: datetime.datetime) -> datetime.datetime:
    """The next time the clock says hour:00 (tonight at 2 AM: the coming 2 AM)."""
    t = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return t if t > now else t + datetime.timedelta(days=1)


def read_version(lib: Path = LIB_DIR) -> str:
    """ReScreen's version: the installed copy's version file, or VERSION next to the source."""
    for f in (lib / "version", lib / "VERSION"):
        try:
            text = f.read_text(encoding="utf-8").strip().lstrip("vV")
        except OSError:
            continue
        if text:
            return text
    return "unknown"


def update_status(path: Path = UPDATE_STATUS) -> str:
    try:
        return " ".join(path.read_text(encoding="utf-8").split())[:120]
    except OSError:
        return ""


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def load_config(path: Path = CONF_PATH) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_dict(DEFAULTS)
    try:
        cp.read(path, encoding="utf-8")
    except configparser.Error as e:
        log(f"Ignoring broken settings file {path}: {e}")
    return cp


def set_conf_text(text: str, section: str, key: str, value: str) -> str:
    """Change one setting in the text of rescreen.conf, keeping comments and layout."""
    value = " ".join(str(value).splitlines()).strip()
    lines = text.splitlines()
    current, sec_start, sec_end = None, -1, -1
    for i, line in enumerate(lines):
        m = re.match(r"\s*\[(.+)\]\s*$", line)
        if m:
            if current == section:
                sec_end = i
            current = m.group(1).strip()
            if current == section:
                sec_start, sec_end = i, -1
        elif current == section and re.match(rf"\s*{re.escape(key)}\s*[=:]", line):
            lines[i] = f"{key} = {value}"
            return "\n".join(lines) + "\n"
    if sec_start < 0:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [f"[{section}]", f"{key} = {value}"]
        return "\n".join(lines) + "\n"
    end = len(lines) if sec_end < 0 else sec_end
    last = end - 1
    while last > sec_start and not lines[last].strip():
        last -= 1
    lines.insert(last + 1, f"{key} = {value}")
    return "\n".join(lines) + "\n"


def save_setting(path: Path, section: str, key: str, value: str) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    with open(path, "w", encoding="utf-8") as f:     # in place: the folder (/etc) isn't writable
        f.write(set_conf_text(text, section, key, value))


def sh(cmd: list[str], timeout: float = 5) -> tuple[int, str]:
    """Run a command, returning (exit code, stdout). Never raises."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def sh_full(cmd: list[str], timeout: float = 5) -> tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "it took too long"
    except (OSError, subprocess.SubprocessError) as e:
        return 127, "", str(e)


# ---------------------------------------------------------------------------
# Reading the system (pure parsers are kept separate so they can be tested)

@dataclass(frozen=True)
class Link:
    kind: str      # network, direct, thunderbolt, wifi
    ifname: str
    address: str


LINK_LABELS = {"network": "Ethernet", "direct": "Direct cable", "thunderbolt": "Thunderbolt cable", "wifi": "Wi-Fi"}


def parse_links(ip_json: str) -> list[Link]:
    """Turn `ip -j -4 addr show` output into the connections worth showing."""
    try:
        data = json.loads(ip_json or "[]")
    except ValueError:
        return []
    links = []
    for itf in data:
        name = itf.get("ifname", "")
        if name == "lo" or "UP" not in itf.get("flags", []):
            continue
        addrs = [a.get("local", "") for a in itf.get("addr_info", [])
                 if a.get("family") == "inet" and a.get("local")]
        routable = [a for a in addrs if not a.startswith("169.254.")]
        for addr in routable or addrs:
            if name.startswith("thunderbolt"):
                kind = "thunderbolt"
            elif name.startswith("wl"):
                kind = "wifi"
            elif addr.startswith("169.254."):
                kind = "direct"
            else:
                kind = "network"
            links.append(Link(kind, name, addr))
    return links


@dataclass(frozen=True)
class Host:
    name: str
    address: str


_AVAHI_ESCAPE = re.compile(r"\\(\d{3}|.)")


def avahi_unescape(s: str) -> str:
    return _AVAHI_ESCAPE.sub(lambda m: chr(int(m.group(1))) if len(m.group(1)) == 3 else m.group(1), s)


def parse_avahi(text: str) -> dict[str, Host]:
    """Parse `avahi-browse -prt _nvstream._tcp` output into {computer name: Host}."""
    hosts: dict[str, Host] = {}
    for line in text.splitlines():
        f = line.split(";")
        if len(f) < 9 or f[0] != "=":
            continue
        proto, name, addr = f[2], avahi_unescape(f[3]), f[7]
        if proto == "IPv4":
            hosts[name] = Host(name, addr)
        elif name not in hosts and addr and not addr.lower().startswith("fe80"):
            hosts[name] = Host(name, addr)
    return hosts


def parse_brightness(text: str) -> str:
    """`brightnessctl -m` prints device,class,current,percent,max."""
    parts = text.strip().splitlines()[0].split(",") if text.strip() else []
    return parts[3] if len(parts) >= 5 else ""


@dataclass(frozen=True)
class WifiNet:
    ssid: str
    signal: int
    secure: bool
    in_use: bool
    profile: str = ""       # a saved NetworkManager profile for it, if any


def split_terse(line: str) -> list[str]:
    """Split a line of `nmcli -t` output: fields are separated by ':', and
    ':' and '\\' inside a field are escaped with a backslash."""
    fields, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    fields.append("".join(cur))
    return fields


def parse_nmcli_wifi(text: str) -> list[WifiNet]:
    """Parse `nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list`: one entry
    per network name (the strongest), the connected one first, then by signal."""
    best: dict[str, WifiNet] = {}
    for line in text.splitlines():
        f = split_terse(line)
        if len(f) < 4 or not f[1]:
            continue                       # hidden networks have no name
        try:
            sig = int(f[2])
        except ValueError:
            sig = 0
        net = WifiNet(f[1], sig, f[3].strip() not in ("", "--"), f[0].strip() == "*")
        old = best.get(net.ssid)
        if old is None or (net.in_use and not old.in_use) or (net.in_use == old.in_use and net.signal > old.signal):
            best[net.ssid] = net
    return sorted(best.values(), key=lambda n: (not n.in_use, -n.signal, n.ssid.lower()))


def signal_words(signal: int) -> str:
    return "Strong" if signal >= 67 else "Good" if signal >= 45 else "Weak"


def airplay_connected() -> bool:
    rc, out = sh(["ss", "-Htn", "state", "established", f"( sport = :{AIRPLAY_PORT} )"])
    return rc == 0 and bool(out.strip())


def moonlight_installed() -> bool:
    if "RESCREEN_MOONLIGHT" in os.environ:
        return shutil.which(MOONLIGHT[0]) is not None
    return shutil.which("flatpak") is not None and sh(["flatpak", "info", MOONLIGHT_APP_ID], timeout=30)[0] == 0


# ---------------------------------------------------------------------------
# Commands for the streaming programs

def uxplay_cmd(cfg: configparser.ConfigParser, width: int, height: int) -> list[str]:
    a = cfg["airplay"]
    cmd = ["uxplay", "-n", cfg["display"]["name"], "-nh", "-p", "-fs",
           "-s", f"{width}x{height}@60", "-fps", "60",
           # When a device goes away without saying so (asleep, out of range),
           # notice after about 6 seconds and close its picture instead of
           # leaving the last frame frozen on screen.
           "-reset", "2", "-nofreeze"]
    if a.getboolean("low_latency"):
        cmd += ["-vsync", "no"]
    if a.getboolean("allow_takeover"):
        cmd += ["-nohold"]
    pin = a.get("pin", "").strip()
    if re.fullmatch(r"\d{4}", pin):
        cmd += ["-pin", pin]
    elif pin:
        log(f"Ignoring AirPlay pin '{pin}': it must be 4 digits")
    extra = shlex.split(a.get("extra_args", ""))
    cmd += extra
    # Last, because -avdec (a troubleshooting option) resets UxPlay's converter.
    if not {"-vc", "-v4l2"} & set(extra):
        cmd += ["-vc", fill_converter(width, height)]
    return cmd


def uxplay_audio_options(state: Path) -> list[str]:
    """-ca and -dacp, if this UxPlay has them: the song's cover picture, and the phone's remote
    control (both for Now Playing). Asked once: an option UxPlay doesn't know would stop it."""
    rc, out = sh(["uxplay", "-h"], timeout=5)
    opts = []
    if re.search(r"^\s*-ca\b", out, re.M):
        opts += ["-ca", str(state / "airplay-cover")]
    if re.search(r"^\s*-dacp\b", out, re.M):
        opts += ["-dacp", str(state / "airplay-remote")]
    return opts


def fill_converter(width: int, height: int) -> str:
    """UxPlay's video converter, extended to pad every picture to the whole screen.

    A video window starts at the size of the picture. An iPhone held upright sends a
    narrow picture (about 500 x 1080), and on the iMac its window stayed that size
    in the corner, with the standby screen beside it, whatever the window manager
    was asked. So the picture itself is made screen-sized first: scaled to fit
    without stretching and centred, with black bars (videoscale's add-borders).
    The window then starts out covering the screen. A Mac's 1920 x 1080 picture
    passes through unchanged."""
    return (f"videoconvert ! videoscale add-borders=true ! "
            f"video/x-raw,width={width},height={height},pixel-aspect-ratio=1/1")


# UxPlay titles its picture window with the AirPlay name. GStreamer's own
# default titles are a fallback, in case a video sink doesn't take the name.
AIRPLAY_WINDOW_TITLES = ("OpenGL renderer", "uxplay", "UxPlay")


def ere_escape(text: str) -> str:
    """Escape text for a POSIX extended regular expression (what xdotool uses)."""
    return re.sub(r"([.\[\]{}()\\*+?^$|])", r"\\\1", text)


def airplay_window_pattern(name: str) -> str:
    return "^(" + "|".join(ere_escape(t) for t in (name, *AIRPLAY_WINDOW_TITLES)) + ")$"


def parse_geometry(out: str) -> tuple[int, int, int, int] | None:
    """Parse `xdotool getwindowgeometry --shell` into (x, y, width, height)."""
    vals = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    try:
        return int(vals["X"]), int(vals["Y"]), int(vals["WIDTH"]), int(vals["HEIGHT"])
    except (KeyError, ValueError):
        return None


def parse_wmctrl_list(out: str) -> list[tuple[int, str]]:
    """Parse `wmctrl -l` (the window manager's list of windows) into (window id, title)."""
    wins = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and parts[0].startswith("0x"):
            try:
                wins.append((int(parts[0], 16), parts[3] if len(parts) > 3 else ""))
            except ValueError:
                pass
    return wins


# How many times (about 0.4 s apart) to ask the window manager to make the AirPlay
# picture full screen before ReScreen takes the window over and places it itself.
FILL_POLITE_TRIES = 3


def fill_commands(win: int, width: int, height: int, attempt: int, taken: bool,
                  have_wmctrl: bool = True) -> tuple[list[list[str]], bool]:
    """The commands that make UxPlay's picture window cover the screen, and whether
    they take the window over.

    First ask the window manager: full-screen state, then move and size. Some window
    managers keep a picture window at the picture's own size anyway (an iPhone or an
    upright iPad then shows in a small window beside the standby screen). If it still
    isn't full screen after a few tries, take the window away from the window manager
    (override-redirect: it's no longer managed) and place it ourselves. The picture keeps
    its shape, centred, with black bars."""
    w = str(win)
    place = ["xdotool", "windowmove", w, "0", "0", "windowsize", w, str(width), str(height), "windowraise", w]
    if taken:
        return [place], False                   # keep it full, e.g. after the device turns sideways
    if attempt <= FILL_POLITE_TRIES:
        cmds = [["wmctrl", "-i", "-r", w, "-b", "add,fullscreen"]] if have_wmctrl else []
        return cmds + [place], False
    return [["xdotool", "windowunmap", "--sync", w],
            ["xdotool", "set_window", "--overrideredirect", "1", w],
            ["xdotool", "windowmap", "--sync", w],
            place], True


def moonlight_stream_cmd(cfg: configparser.ConfigParser, host: Host, width: int, height: int) -> list[str]:
    m = cfg["moonlight"]
    cmd = MOONLIGHT + ["stream", host.address, m.get("app", "Desktop") or "Desktop",
                       "--display-mode", "fullscreen", "--resolution", f"{width}x{height}",
                       "--fps", m.get("fps", "60") or "60",
                       # "never": Moonlight doesn't grab the whole keyboard, so the iMac's brightness
                       # keys still work. Every other key still goes to the computer: the window
                       # manager has no shortcuts of its own (files/kbdconfig).
                       "--absolute-mouse", "--capture-system-keys", "never"]
    cmd.append("--no-audio-on-host" if m.getboolean("audio_on_imac") else "--audio-on-host")
    bitrate = m.get("bitrate_kbps", "").strip()
    if bitrate.isdigit():
        cmd += ["--bitrate", bitrate]
    return cmd + shlex.split(m.get("extra_args", ""))


def moonlight_pair_cmd(host: Host, pin: str) -> list[str]:
    return MOONLIGHT + ["pair", host.address, "--pin", pin]


# ---------------------------------------------------------------------------
# Keys. The Apple Remote (hid_appleir) sends XF86MenuKB, XF86AudioPlay,
# XF86AudioRaiseVolume / LowerVolume (+ -), XF86Back / XF86Forward (the side
# buttons) and Return (the centre button of the aluminium remote).

NAV_KEYS = {
    "up": {"Up", "KP_Up", "XF86AudioRaiseVolume"},
    "down": {"Down", "KP_Down", "XF86AudioLowerVolume"},
    "left": {"Left", "KP_Left", "XF86Back", "XF86AudioPrev"},
    "right": {"Right", "KP_Right", "XF86Forward", "XF86AudioNext"},
    "select": {"Return", "KP_Enter", "space", "XF86AudioPlay", "XF86AudioPause"},
    "back": {"Escape", "XF86MenuKB", "Menu"},
}


def nav_action(keysym: str) -> str:
    """What a key does on a settings or setup page."""
    for action, keys in NAV_KEYS.items():
        if keysym in keys:
            return action
    return ""


def standby_action(keysym: str) -> str:
    """What a key does on the standby screen."""
    k = keysym
    if k in ("Up", "KP_Up", "XF86MonBrightnessUp"):
        return "brightness+"
    if k in ("Down", "KP_Down", "XF86MonBrightnessDown"):
        return "brightness-"
    if k == "XF86AudioRaiseVolume":
        return "volume+"
    if k == "XF86AudioLowerVolume":
        return "volume-"
    if k == "XF86AudioMute":
        return "mute"
    if len(k) == 1 and k in "123456789":
        return f"host:{k}"
    low = k.lower() if len(k) == 1 else k
    if low == "m":
        return "moonlight"
    if low == "d" or k in ("XF86AudioPlay", "XF86AudioPause"):
        return "dvd"
    if k in ("Return", "KP_Enter"):
        return "select"
    if low == "s" or k in ("XF86MenuKB", "Menu"):
        return "settings"
    if low == "p" or k == "XF86PowerOff":
        return "power"
    if low == "e" or k == "XF86Eject":
        return "eject"
    return ""


# ---------------------------------------------------------------------------
# What the screen shows (plain data, built by make_view and the pages)

# Not every Apple keyboard has an Eject key (newer ones have a lock key there),
# and the Apple Remote has none, so E and Settings -> Eject the disc work too.
EJECT_HINT = "Press E or \u23cf to take it out, or use Settings."
DISC_IN = ("disc", "audio", "busy")

@dataclass
class Line:
    text: str
    color: str = TEXT
    size: int = 30
    weight: str = "normal"
    number: str = ""        # shown in a small badge to the left
    indent: bool = False    # line up with text that follows a badge
    gap: int = 18           # space below, in 1440p pixels


@dataclass
class CardView:
    title: str
    subtitle: str
    icon: str
    lines: list[Line]
    status: str
    status_color: str


@dataclass
class Row:
    label: str
    value: str = ""
    chevron: bool = False   # opens another page


@dataclass
class Panel:
    kind: str
    title: str
    lines: list[str] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    selected: int = 0
    icon: str = ""
    style: str = "buttons"  # buttons (a column of buttons) or list (settings rows)
    big: str = ""           # a pairing code
    entry: str | None = None  # text being typed
    keys: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""
    max_rows: int = 8
    media: desktop.Media | None = None   # Now Playing
    app: str = ""                         # the app (iDisplay style) whose window this is


@dataclass
class DvdInfo:
    drive: str              # Built-in SuperDrive, USB DVD drive
    state: str              # none, open, busy, disc, audio, unknown, playing
    title: str = ""
    auto_play: bool = True


@dataclass
class View:
    name: str
    status: str
    status_color: str
    clock: str
    date: str
    cards: list[CardView]
    footer: str
    keys: list[tuple[str, str]]
    panel: Panel | None = None
    toast: str = ""
    toast_level: float | None = None
    desk: desktop.Desk | None = None      # the iDisplay style's desktop, instead of the standby screen


STYLES = {"rescreen": "ReScreen", "idisplay": "iDisplay"}


def make_desk(v: View, *, product: str, selected: int, running: tuple[str, ...], disc: str | None,
              splash: float | None, hover: int | None = None) -> desktop.Desk:
    """What the iDisplay desktop shows besides the View (whose name, status and network go in the
    menu bar): the open window's name, the dock, a disc."""
    name = (desktop.WINDOW_TITLES.get(v.panel.app or v.panel.kind) or v.panel.title) if v.panel else product
    return desktop.Desk(product, selected, running, name, disc, splash, hover)


def style_of(cfg: configparser.ConfigParser) -> str:
    s = cfg["display"].get("style", "rescreen").strip().lower()
    return s if s in STYLES else "rescreen"


NAV_HINT = [("\u2191\u2193", "Choose"), ("Enter", "Select"), ("Esc", "Back")]
REMOTE_HINT = "Apple Remote:  + \u2212 choose   \u00b7   centre or Play selects   \u00b7   MENU goes back"


def format_clock(now: datetime.datetime, style: str) -> str:
    if style.strip().lower() == "24h":
        return f"{now.hour}:{now.minute:02d}"
    h = now.hour % 12 or 12
    return f"{h}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}"


def network_text(links: list[Link], ssid: str, hostname: str) -> str:
    if not links:
        return "Not connected. Plug in an Ethernet cable, or press S to choose a Wi-Fi network."
    parts = []
    for link in links:
        label = LINK_LABELS.get(link.kind, link.kind)
        if link.kind == "wifi" and ssid:
            label = f"Wi-Fi \u201c{ssid}\u201d"
        parts.append(f"{label}  {link.address}")
    return "   \u00b7   ".join(parts + [f"{hostname}.local"])


def make_view(cfg: configparser.ConfigParser, *, now: datetime.datetime, links: list[Link],
              hosts: list[Host], paired: set[str], streaming: str, airplay: str, moonlight: str,
              hostname: str, dvd: DvdInfo | None = None, ssid: str = "", panel: Panel | None = None,
              toast: str = "", toast_level: float | None = None) -> View:
    """Build everything the standby screen shows.

    airplay:   ready | live | starting | off | missing
    moonlight: ok | missing | off | checking
    streaming: name of the computer Moonlight is showing, or ""
    dvd:       None when there's no DVD drive (or DVDs are turned off)
    """
    name = cfg["display"]["name"]

    # AirPlay card
    a_lines = [
        Line("Open Control Center, then Screen Mirroring.", number="1"),
        Line(f"Choose \u201c{name}\u201d.", number="2", gap=26),
        Line("A Mac can also use it as an extra screen: choose \u201cUse As Separate Display\u201d.",
             color=MUTED, size=26),
    ]
    pin = cfg["airplay"].get("pin", "").strip()
    if re.fullmatch(r"\d{4}", pin) and airplay in ("ready", "live", "starting"):
        a_lines.append(Line(f"Code  {pin}", color=ACCENT, size=40, weight="semibold"))
    a_status = {
        "ready": ("Ready", GOOD),
        "live": ("Showing a screen", ACCENT),
        "starting": ("Starting\u2026", WARN),
        "off": ("Turned off in settings", DIM),
        "missing": ("UxPlay isn't installed", BAD),
    }.get(airplay, ("Starting\u2026", WARN))
    cards = [CardView("AirPlay", "Mac, iPhone and iPad", "airplay", a_lines, *a_status)]

    # Moonlight card
    m_lines: list[Line] = []
    if moonlight == "ok":
        if hosts:
            m_lines.append(Line("Run Sunshine on the computer, then press its number.", gap=26))
        for i, host in enumerate(hosts[:3], start=1):
            m_lines.append(Line(host.name, weight="semibold", number=str(i), gap=2))
            if host.name == streaming:
                hint = "Showing now"
            elif host.name in paired:
                hint = "Paired. Connects by itself" if cfg["moonlight"].getboolean("auto_connect") \
                    else f"Paired. Press {i} to show it"
            else:
                hint = f"Press {i} to pair"
            m_lines.append(Line(hint, color=MUTED, size=26, indent=True))
        if len(hosts) > 3:
            m_lines.append(Line(f"and {len(hosts) - 3} more (keys 4\u2013{min(len(hosts), 9)})",
                                color=MUTED, size=26))
        if not hosts:
            m_lines += [Line("Run Sunshine on the computer you want to show.", gap=26),
                        Line("Use the same network, or connect an Ethernet cable straight to this iMac.",
                             color=MUTED, size=26)]
    if moonlight == "missing":
        m_status = ("Moonlight isn't installed", BAD)
    elif moonlight == "off":
        m_status = ("Turned off in settings", DIM)
    elif moonlight == "checking":
        m_status = ("Starting\u2026", WARN)
    elif streaming:
        m_status = (f"Showing {streaming}", ACCENT)
    elif hosts:
        m_status = (f"{len(hosts)} computer{'s' if len(hosts) != 1 else ''} found", GOOD)
    else:
        m_status = ("Looking for computers\u2026", DIM)
    cards.append(CardView("Moonlight", "Windows, Linux and Mac", "moonlight", m_lines, *m_status))

    # DVD card
    if dvd is not None:
        slot = "Slide a DVD into the slot." if dvd.drive == "Built-in SuperDrive" else "Put a DVD in the drive."
        if dvd.state == "playing":
            d_lines = [Line("Playing now.")]
            d_status = ("Playing", ACCENT)
        elif dvd.state == "disc":
            d_lines = [Line(f"\u201c{dvd.title}\u201d" if dvd.title else "A disc is in the drive.",
                            size=34, weight="semibold", gap=22),
                       Line("Press D, or Play on the Apple Remote.", number="\u25b6"),
                       Line(EJECT_HINT, color=MUTED, size=26)]
            d_status = ("Ready to play", GOOD)
        elif dvd.state == "audio":
            d_lines = [Line("That's a music CD. ReScreen plays DVD films."),
                       Line(EJECT_HINT, color=MUTED, size=26)]
            d_status = ("Music CD", WARN)
        elif dvd.state == "busy":
            d_lines = [Line("Reading the disc\u2026")]
            d_status = ("Reading the disc\u2026", WARN)
        else:
            d_lines = [Line(slot, number="1"),
                       Line("It plays by itself." if dvd.auto_play
                            else "Press D, or Play on the Apple Remote.", number="2", gap=26),
                       Line("MENU on the remote shows the disc's menu.", color=MUTED, size=26)]
            d_status = (("Can't read the drive", WARN) if dvd.state == "unknown" else ("No disc", DIM))
        cards.append(CardView("DVD", dvd.drive, "dvd", d_lines, *d_status))

    # Header status
    if streaming:
        status = (f"Showing {streaming}", ACCENT)
    elif airplay == "live":
        status = ("Showing AirPlay", ACCENT)
    elif dvd is not None and dvd.state == "playing":
        status = ("Playing a DVD", ACCENT)
    elif not links:
        status = ("Not connected to a network", WARN)
    else:
        status = ("Ready", GOOD)

    keys = [("S", "Settings"), ("M", "Moonlight"), ("\u2191\u2193", "Brightness"), ("P", "Power")]
    if dvd is not None and dvd.state in DISC_IN:
        keys.insert(2, ("E", "Eject"))
    return View(name=name, status=status[0], status_color=status[1],
                clock=format_clock(now, cfg["display"].get("clock", "12h")),
                date=f"{now:%A}, {now:%B} {now.day}", cards=cards,
                footer=network_text(links, ssid, hostname), keys=keys,
                panel=panel, toast=toast, toast_level=toast_level)


# -- settings ---------------------------------------------------------------

def on_off(v: bool) -> str:
    return "On" if v else "Off"


def settings_items(cfg: configparser.ConfigParser, *, ssid: str, has_dvd: bool,
                   version: str = "", has_disc: bool = False,
                   fan_speeds: str | None = None, scheduled: str = "") -> list[tuple[str, Row]]:
    """The rows of the settings page, as (id, Row). fan_speeds is None on a computer that isn't an Apple one
    ("" when its fans can't be found)."""
    d, a, m = cfg["display"], cfg["airplay"], cfg["moonlight"]
    pin = a.get("pin", "").strip()
    try:
        mins = int(float(d.get("sleep_after_minutes", "10")))
    except ValueError:
        mins = 10
    items = [
        ("name", Row("Display name", d["name"], True)),
        ("wifi", Row("Wi-Fi", ssid or "Not connected", True)),
        ("pin", Row("AirPlay code", f"Code {pin}" if re.fullmatch(r"\d{4}", pin) else "Off")),
        ("latency", Row("AirPlay picture", "Lowest delay" if a.getboolean("low_latency") else "Smoothest")),
        ("sleep", Row("Turn screen off", f"After {mins} minutes" if mins else "Never")),
    ]
    if fan_speeds is not None:      # near the top, where it shows without scrolling
        items += [("fans", Row("Fans", "Quiet" if fans.is_quiet(cfg["fans"].get("mode", "quiet"))
                               else "The iMac's own")),
                  ("fan_speeds", Row("Fan speeds", fan_speeds or "Not found", True))]
    items += [
        ("clock", Row("Clock", "24-hour" if d.get("clock", "12h").strip().lower() == "24h" else "12-hour")),
        ("style", Row("Style", STYLES[style_of(cfg)])),
    ]
    if m.getboolean("enabled"):
        items += [("auto_connect", Row("Moonlight: connect by itself", on_off(m.getboolean("auto_connect")))),
                  ("moon_sound", Row("Moonlight sound", "iMac speakers" if m.getboolean("audio_on_imac")
                                     else "The computer"))]
    if has_dvd:
        items.append(("dvd_auto", Row("Play DVDs when inserted", on_off(cfg["dvd"].getboolean("auto_play")))))
        if has_disc:
            items.append(("eject", Row("Eject the disc")))
    items += [("about", Row("About this iMac", "", True)),
              ("updates", Row("Automatic updates", on_off(cfg["updates"].getboolean("automatic")))),
              ("version", Row(f"{STYLES[style_of(cfg)]} version", version)),
              ("check_updates", Row("Check for updates", scheduled, True)),
              ("setup", Row("Run setup again", "", True)), ("done", Row("Done"))]
    return items


CYCLING = {"pin", "latency", "sleep", "clock", "style", "auto_connect", "moon_sound", "dvd_auto", "updates", "fans"}


def cycle_setting(cfg: configparser.ConfigParser, item: str, step: int,
                  rng: random.Random | None = None) -> tuple[str, str, str] | None:
    """The (section, key, new value) for changing a setting by one step (+1 or -1)."""
    def yn(section, key):
        return (section, key, "no" if cfg[section].getboolean(key) else "yes")
    if item == "pin":
        if re.fullmatch(r"\d{4}", cfg["airplay"].get("pin", "").strip()):
            return ("airplay", "pin", "")
        return ("airplay", "pin", f"{(rng or random.SystemRandom()).randrange(10000):04d}")
    if item == "latency":
        return yn("airplay", "low_latency")
    if item == "sleep":
        try:
            cur = int(float(cfg["display"].get("sleep_after_minutes", "10")))
        except ValueError:
            cur = 10
        i = SLEEP_CHOICES.index(cur) if cur in SLEEP_CHOICES else 1
        return ("display", "sleep_after_minutes", str(SLEEP_CHOICES[(i + step) % len(SLEEP_CHOICES)]))
    if item == "clock":
        return ("display", "clock", "12h" if cfg["display"].get("clock", "12h").strip().lower() == "24h" else "24h")
    if item == "style":
        return ("display", "style", "rescreen" if style_of(cfg) == "idisplay" else "idisplay")
    if item == "auto_connect":
        return yn("moonlight", "auto_connect")
    if item == "moon_sound":
        return yn("moonlight", "audio_on_imac")
    if item == "dvd_auto":
        return yn("dvd", "auto_play")
    if item == "updates":
        return yn("updates", "automatic")
    if item == "fans":
        return ("fans", "mode", "auto" if fans.is_quiet(cfg["fans"].get("mode", "quiet")) else "quiet")
    return None


# ---------------------------------------------------------------------------
# Pictures made with Pillow: the wallpaper, frosted glass and the icons.

def hex_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def flatten(rgba: tuple[int, int, int, int], over: str = "#1a2031") -> str:
    """The solid colour a see-through fill looks like over a dark background."""
    r, g, b, a = rgba
    br, bg, bb = hex_rgb(over)
    k = a / 255
    return "#%02x%02x%02x" % (round(r * k + br * (1 - k)), round(g * k + bg * (1 - k)), round(b * k + bb * (1 - k)))


ICON_COLORS = {
    "airplay": ((92, 176, 255), (12, 104, 245)),
    "moonlight": ((150, 128, 255), (84, 58, 214)),
    "dvd": ((255, 176, 64), (255, 84, 70)),
    "settings": ((158, 162, 176), (92, 96, 110)),
    "wifi": ((88, 186, 255), (16, 112, 240)),
    "power": ((255, 120, 110), (214, 48, 60)),
    "rescreen": ((96, 208, 255), (44, 116, 240)),
    "pair": ((150, 128, 255), (84, 58, 214)),
    "message": ((158, 162, 176), (92, 96, 110)),
    "stats": ((96, 222, 150), (22, 140, 92)),
}


class Art:
    """Draws with Pillow. Slow-ish on a 2011 iMac, so the Painter caches every picture."""

    SMALL = (192, 108)                 # the wallpaper is made this size, then enlarged
    BASE = (8, 12, 28)
    BLOBS = [                          # (x, y, radius, colour), in fractions of the screen
        (0.08, 0.05, 0.55, (34, 74, 196)),
        (0.95, 0.12, 0.50, (104, 50, 172)),
        (0.80, 1.02, 0.60, (12, 102, 138)),
        (0.12, 1.00, 0.48, (120, 40, 104)),
        (0.52, 0.52, 0.34, (34, 82, 190)),
    ]

    def __init__(self, width: int, height: int):
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
        self.Image, self.ImageChops, self.ImageDraw, self.ImageFilter = Image, ImageChops, ImageDraw, ImageFilter
        self.LANCZOS = Image.Resampling.LANCZOS
        self.BICUBIC = Image.Resampling.BICUBIC
        self.W, self.H = width, height
        self._wall = None
        self._dim = None

    # -- wallpaper ------------------------------------------------------------

    def _field(self, blur: float, darken: float):
        Image, ImageDraw, ImageFilter = self.Image, self.ImageDraw, self.ImageFilter
        w, h = self.SMALL
        img = Image.new("RGB", (w, h), self.BASE)
        for x, y, r, col in self.BLOBS:
            rr = r * w
            mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask).ellipse([x * w - rr, y * h - rr * 0.8, x * w + rr, y * h + rr * 0.8], fill=165)
            img = Image.composite(Image.new("RGB", (w, h), col), img, mask.filter(ImageFilter.GaussianBlur(rr * 0.42)))
        img = img.filter(ImageFilter.GaussianBlur(blur))
        # Darker at the edges, so white text stays easy to read
        vignette = Image.radial_gradient("L").resize((w, h), self.BICUBIC).point(lambda v: round(min(255, v) * 0.62))
        img = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, vignette)
        if darken:
            img = Image.blend(img, Image.new("RGB", (w, h), (4, 6, 12)), darken)
        return img

    def _enlarge(self, small):
        big = small.resize((self.W, self.H), self.BICUBIC)
        noise = self.Image.effect_noise((self.W, self.H), 3.5)        # hides colour banding
        return self.ImageChops.add(big, self.Image.merge("RGB", (noise, noise, noise)), 1.0, -128)

    def wallpaper(self):
        if self._wall is None:
            self._wall = self._enlarge(self._field(blur=6, darken=0))
        return self._wall

    def dimmed(self):
        """The wallpaper behind settings and setup pages: blurred further and darker."""
        if self._dim is None:
            self._dim = self._enlarge(self._field(blur=12, darken=0.45))
        return self._dim

    # -- shapes ---------------------------------------------------------------

    def round_mask(self, w: int, h: int, r: float, k: int = 4):
        """A smooth-edged rounded rectangle. Only the corners need smoothing:
        one is drawn k times larger, shrunk, and mirrored into the others."""
        Image = self.Image
        r = int(round(max(0, min(r, w / 2, h / 2))))
        m = Image.new("L", (w, h), 255)
        if r == 0:
            return m
        big = Image.new("L", (r * k, r * k), 0)
        self.ImageDraw.Draw(big).pieslice([0, 0, 2 * r * k - 1, 2 * r * k - 1], 180, 270, fill=255)
        corner = big.resize((r, r), self.LANCZOS)
        T = Image.Transpose
        m.paste(corner, (0, 0))
        m.paste(corner.transpose(T.FLIP_LEFT_RIGHT), (w - r, 0))
        m.paste(corner.transpose(T.FLIP_TOP_BOTTOM), (0, h - r))
        m.paste(corner.transpose(T.ROTATE_180), (w - r, h - r))
        return m

    def ring_mask(self, w: int, h: int, r: float, b: int):
        outer = self.round_mask(w, h, r)
        inner = self.Image.new("L", (w, h), 0)
        if w > 2 * b and h > 2 * b:
            inner.paste(self.round_mask(w - 2 * b, h - 2 * b, max(0, r - b)), (b, b))
        return self.ImageChops.subtract(outer, inner)

    def _shadows(self, img, boxes, r: float, offset: float, blur: float, strength: float) -> None:
        k = 4
        m = self.Image.new("L", (img.width // k, img.height // k), 0)
        d = self.ImageDraw.Draw(m)
        for x1, y1, x2, y2 in boxes:
            d.rounded_rectangle([x1 / k, (y1 + offset) / k, x2 / k, (y2 + offset) / k], radius=r / k, fill=255)
        m = m.filter(self.ImageFilter.GaussianBlur(blur / k)).resize(img.size, self.BICUBIC)
        img.paste((0, 0, 0), (0, 0, img.width, img.height), m.point(lambda v: round(v * strength)))

    def _glass(self, img, src, box, r: float, tint=(255, 255, 255), top=0.15, bottom=0.08, border=0.20):
        """Frosted glass: the picture behind, lightened (more at the top), with a fine light edge."""
        Image = self.Image
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        region = src.crop(box)
        flat = Image.new("RGB", (w, h), tint)
        grad = Image.linear_gradient("L").resize((w, h), self.BICUBIC)
        glass = Image.composite(Image.blend(region, flat, bottom), Image.blend(region, flat, top), grad)
        img.paste(glass, (x1, y1), self.round_mask(w, h, r))
        ring = self.ring_mask(w, h, r, max(1, round(r / 20)))
        img.paste(Image.new("RGB", (w, h), (255, 255, 255)), (x1, y1), ring.point(lambda v: round(v * border)))

    def icon(self, kind: str, size: int):
        """An app-style icon: a rounded square with a colour gradient and a white symbol."""
        Image, ImageDraw = self.Image, self.ImageDraw
        k = 4
        S = size * k
        top, bottom = ICON_COLORS.get(kind, ICON_COLORS["message"])
        grad = Image.linear_gradient("L").resize((S, S))
        tile = Image.composite(Image.new("RGB", (S, S), bottom), Image.new("RGB", (S, S), top), grad)
        g = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(g)

        def box(x1, y1, x2, y2):
            return [x1 * S, y1 * S, x2 * S, y2 * S]

        if kind == "airplay":
            d.rounded_rectangle(box(0.17, 0.20, 0.83, 0.67), radius=0.07 * S, outline=255, width=round(0.065 * S))
            d.polygon([(0.5 * S, 0.47 * S), (0.24 * S, 0.86 * S), (0.76 * S, 0.86 * S)], fill=0)
            d.polygon([(0.5 * S, 0.54 * S), (0.32 * S, 0.80 * S), (0.68 * S, 0.80 * S)], fill=255)
        elif kind in ("moonlight", "pair"):
            d.ellipse(box(0.20, 0.20, 0.80, 0.80), fill=255)
            d.ellipse(box(0.36, 0.08, 0.92, 0.64), fill=0)
        elif kind == "dvd":
            d.ellipse(box(0.17, 0.17, 0.83, 0.83), fill=255)
            d.ellipse(box(0.36, 0.36, 0.64, 0.64), fill=150)
            d.ellipse(box(0.435, 0.435, 0.565, 0.565), fill=0)
        elif kind == "wifi":
            for i, r in enumerate((0.36, 0.25, 0.14)):
                d.arc(box(0.5 - r, 0.66 - r, 0.5 + r, 0.66 + r), 225, 315, fill=255, width=round(0.065 * S))
            d.ellipse(box(0.455, 0.615, 0.545, 0.705), fill=255)
        elif kind == "power":
            d.arc(box(0.24, 0.26, 0.76, 0.78), 300, 240, fill=255, width=round(0.07 * S))
            d.rounded_rectangle(box(0.465, 0.17, 0.535, 0.50), radius=0.035 * S, fill=255)
        elif kind == "settings":
            import math
            cx = cy = 0.5 * S
            for i in range(8):
                a = math.radians(i * 45)
                ca, sa = math.cos(a), math.sin(a)
                pts = []
                for along, across in ((0.18, -0.06), (0.35, -0.05), (0.35, 0.05), (0.18, 0.06)):
                    pts.append((cx + (ca * along - sa * across) * S, cy + (sa * along + ca * across) * S))
                d.polygon(pts, fill=255)
            d.ellipse(box(0.22, 0.22, 0.78, 0.78), fill=255)
            d.ellipse(box(0.39, 0.39, 0.61, 0.61), fill=0)
        elif kind == "stats":
            pts = [(0.16, 0.70), (0.32, 0.54), (0.46, 0.62), (0.62, 0.34), (0.84, 0.42)]
            d.line([(x * S, y * S) for x, y in pts], fill=255, width=round(0.07 * S), joint="curve")
            for x, y in pts:
                d.ellipse(box(x - 0.045, y - 0.045, x + 0.045, y + 0.045), fill=255)
        elif kind == "rescreen":
            d.rounded_rectangle(box(0.15, 0.18, 0.85, 0.66), radius=0.06 * S, fill=255)
            d.rectangle(box(0.21, 0.24, 0.79, 0.56), fill=0)
            d.polygon([(0.43 * S, 0.66 * S), (0.57 * S, 0.66 * S), (0.60 * S, 0.80 * S), (0.40 * S, 0.80 * S)],
                      fill=255)
            d.rounded_rectangle(box(0.32, 0.79, 0.68, 0.84), radius=0.02 * S, fill=255)
        else:                                      # message: an exclamation mark in a circle
            d.ellipse(box(0.2, 0.2, 0.8, 0.8), outline=255, width=round(0.065 * S))
            d.rounded_rectangle(box(0.465, 0.32, 0.535, 0.56), radius=0.03 * S, fill=255)
            d.ellipse(box(0.46, 0.61, 0.54, 0.69), fill=255)
        white = Image.new("RGB", (S, S), (255, 255, 255))
        tile = Image.composite(white, tile, g)
        out = tile.convert("RGBA")
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=0.225 * S, fill=255)
        out.putalpha(mask)
        return out.resize((size, size), self.LANCZOS)

    # -- what the Painter asks for --------------------------------------------

    def standby(self, boxes, r: float, icons):
        """Wallpaper with frosted cards (and their icons) on it."""
        img = self.wallpaper().copy()
        src = img.copy()
        self._shadows(img, boxes, r, offset=r * 0.5, blur=r * 1.3, strength=0.45)
        for box in boxes:
            self._glass(img, src, box, r)
        for x, y, size, kind in icons:
            ic = self.icon(kind, size)
            img.paste(ic, (x, y), ic)
        return img

    def panel(self, box, r: float):
        """A page's frosted panel with its shadow, as a see-through image
        (margin pixels bigger than box on every side)."""
        Image = self.Image
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        m = self.panel_margin(r)
        out = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
        sh = Image.new("L", out.size, 0)
        self.ImageDraw.Draw(sh).rounded_rectangle([m, m + r * 0.4, m + w, m + h + r * 0.4], radius=r, fill=255)
        out.putalpha(sh.filter(self.ImageFilter.GaussianBlur(m / 2.6)).point(lambda v: round(v * 0.55)))
        region = self.dimmed().crop(box)
        region = Image.blend(region, Image.new("RGB", (w, h), (40, 44, 58)), 0.55)
        grad = Image.linear_gradient("L").resize((w, h), self.BICUBIC)
        white = Image.new("RGB", (w, h), (255, 255, 255))
        region = Image.composite(Image.blend(region, white, 0.02), Image.blend(region, white, 0.07), grad)
        out.paste(region, (m, m), self.round_mask(w, h, r))
        ring = self.ring_mask(w, h, r, max(1, round(r / 22)))
        edge = Image.new("RGBA", (w, h), (255, 255, 255, 255))
        layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
        layer.paste(edge, (m, m), ring.point(lambda v: round(v * 0.16)))
        return Image.alpha_composite(out, layer)

    @staticmethod
    def panel_margin(r: float) -> int:
        return round(r * 1.8)

    def pill(self, w: int, h: int, r: int, rgba):
        mask = self.round_mask(w, h, r).point(lambda v: v * rgba[3] // 255)
        out = self.Image.new("RGBA", (w, h), tuple(rgba[:3]) + (0,))
        out.putalpha(mask)
        return out


# ---------------------------------------------------------------------------
# Drawing (works on a Tk canvas, or anything with the same create_*/bbox API)

def font_table(available: Callable[[str], bool]) -> dict[str, tuple[str, str]]:
    """Map each weight name to a (font family, Tk weight). Inter comes as one
    family per weight ("Inter Light", "Inter SemiBold", ...)."""
    if available("Inter"):
        return {
            "light": ("Inter Light", "normal") if available("Inter Light") else ("Inter", "normal"),
            "normal": ("Inter", "normal"),
            "medium": ("Inter Medium", "normal") if available("Inter Medium") else ("Inter", "normal"),
            "semibold": ("Inter SemiBold", "normal") if available("Inter SemiBold") else ("Inter", "bold"),
            "bold": ("Inter", "bold"),
        }
    fam = "DejaVu Sans" if available("DejaVu Sans") else "TkDefaultFont"
    return {"light": (fam, "normal"), "normal": (fam, "normal"), "medium": (fam, "normal"),
            "semibold": (fam, "bold"), "bold": (fam, "bold")}


class Painter:
    def __init__(self, canvas, width: int, height: int, fonts: dict[str, tuple[str, str]], measure,
                 art: Art | None = None, to_image: Callable | None = None):
        self.c = canvas
        self.W, self.H = width, height
        self.fonts = fonts
        self.measure = measure          # measure(text, font) -> width in pixels
        self.art = art if to_image else None
        self.to_image = to_image        # Pillow image -> something canvas.create_image takes
        self.s = min(width / 2560, height / 1440)
        self.small: dict = {}
        self.big: dict = {}
        # What a mouse click does where (the iDisplay style): (x1, y1, x2, y2, action), last on top
        self.hits: list[tuple[float, float, float, float, tuple]] = []

    def p(self, v: float) -> int:
        return round(v * self.s)

    def hit(self, x1, y1, x2, y2, action: tuple) -> None:
        self.hits.append((x1, y1, x2, y2, action))

    def hit_at(self, x: float, y: float) -> tuple | None:
        for x1, y1, x2, y2, action in reversed(self.hits):
            if x1 <= x <= x2 and y1 <= y <= y2:
                return action
        return None

    def font(self, size: float, weight: str = "normal"):
        family, w = self.fonts.get(weight) or self.fonts["normal"]
        return (family, -max(9, round(size * self.s)), w)

    def text(self, x, y, text, size=30, color=TEXT, weight="normal", anchor="nw", width=0, **kw):
        opts = dict(text=text, fill=color, font=self.font(size, weight), anchor=anchor, **kw)
        if width:
            opts["width"] = max(1, round(width))
        return self.c.create_text(round(x), round(y), **opts)

    def bottom(self, item) -> int:
        return self.c.bbox(item)[3]

    def round_rect(self, x1, y1, x2, y2, r, **kw):
        x1, y1, x2, y2, r = (round(v) for v in (x1, y1, x2, y2, r))
        pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
               x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
        return self.c.create_polygon(pts, smooth=True, **kw)

    def picture(self, key, make, big: bool = False):
        cache = self.big if big else self.small
        if key not in cache:
            cache[key] = self.to_image(make())
        return cache[key]

    def image(self, x, y, key, make, anchor="nw", big=False, **kw):
        return self.c.create_image(round(x), round(y), image=self.picture(key, make, big), anchor=anchor, **kw)

    def pill(self, x1, y1, x2, y2, r, rgba, **kw):
        """A rounded, possibly see-through, shape."""
        x1, y1 = round(x1), round(y1)
        w, h = max(1, round(x2) - x1), max(1, round(y2) - y1)
        r = max(0, min(round(r), w // 2, h // 2))
        if self.art:
            return self.image(x1, y1, ("pill", w, h, r, rgba), lambda: self.art.pill(w, h, r, rgba), **kw)
        if r * 2 >= min(w, h) and w == h:
            return self.c.create_oval(x1, y1, x1 + w, y1 + h, fill=flatten(rgba), outline="", **kw)
        return self.round_rect(x1, y1, x1 + w, y1 + h, r, fill=flatten(rgba), outline="", **kw)

    def dot(self, x, y, r, color: str, **kw):
        return self.pill(x - r, y - r, x + r, y + r, r, hex_rgb(color) + (255,), **kw)

    def icon(self, x, y, size, kind, **kw):
        if self.art:
            return self.image(x, y, ("icon", kind, size), lambda: self.art.icon(kind, size), **kw)
        top, bottom = ICON_COLORS.get(kind, ICON_COLORS["message"])
        return self.round_rect(x, y, x + size, y + size, size * 0.225, fill="#%02x%02x%02x" % bottom,
                               outline="", **kw)

    # -- whole screens --------------------------------------------------------

    def draw(self, v: View) -> None:
        self.c.delete("all")
        self.hits = []
        if len(self.small) > 150:
            self.small.clear()
        if len(self.big) > 3:
            self.big.clear()
        if v.desk is not None:
            desktop.draw(self, v)
            return
        if v.panel is not None:
            self.page(v.panel)
        else:
            self.standby(v)
        if v.toast:
            self.toast(v.toast, v.toast_level)

    def black(self) -> None:
        """Nothing but black, behind an AirPlay picture that doesn't cover the whole screen."""
        self.c.delete("all")
        self.hits = []
        self.c.create_rectangle(0, 0, self.W, self.H, fill="#000000", outline="")

    def card_boxes(self, n: int) -> list[tuple[int, int, int, int]]:
        p = self.p
        top, bottom = p(586), p(1252)
        gap = p(44)
        avail = self.W - 2 * p(140)
        cw = min(p(760), (avail - gap * (n - 1)) / n) if n else 0
        x = (self.W - (cw * n + gap * (n - 1))) / 2
        return [(round(x + i * (cw + gap)), top, round(x + i * (cw + gap) + cw), bottom) for i in range(n)]

    def standby(self, v: View) -> None:
        p, W = self.p, self.W
        boxes = self.card_boxes(len(v.cards))
        pad, icon_px, radius = p(50), p(84), p(34)
        icons = [(b[0] + pad, b[1] + pad, icon_px, c.icon) for b, c in zip(boxes, v.cards)]
        if self.art:
            self.image(0, 0, ("standby", tuple(boxes), tuple(icons)),
                       lambda: self.art.standby(boxes, radius, icons), big=True)
        else:
            self.c.create_rectangle(0, 0, W, self.H, fill=BG, outline="")
            for b in boxes:
                self.round_rect(*b, radius, fill=CARD, outline=EDGE, width=max(1, p(2)))
            for x, y, size, kind in icons:
                self.icon(x, y, size, kind)

        cx = W / 2
        self.text(cx, p(148), v.date, 38, SOFT, "medium", anchor="n")
        self.text(cx, p(190), v.clock, 200, TEXT, "light", anchor="n")
        self.status_capsule(cx, p(488), v)
        for b, card in zip(boxes, v.cards):
            if card.icon in ("moonlight", "dvd"):
                self.hit(*b, ("key", card.icon[0]))     # a click on the card: like pressing M or D
            self.card(b, card, pad, icon_px)
        y = p(1352)
        self.text(p(140), y, v.footer, 25, MUTED, anchor="w")
        self.key_hints(v.keys, y, right=W - p(140))

    def status_capsule(self, cx, cy, v: View) -> None:
        p = self.p
        name_font, stat_font = self.font(30, "semibold"), self.font(30)
        r = p(9)
        nw, sw = self.measure(v.name, name_font), self.measure(v.status, stat_font)
        w = p(34) + 2 * r + p(16) + nw + p(22) + sw + p(34)
        h = p(68)
        x1 = cx - w / 2
        self.pill(x1, cy - h / 2, x1 + w, cy + h / 2, h / 2, GLASS)
        x = x1 + p(34)
        self.dot(x + r, cy, r, v.status_color)
        x += 2 * r + p(16)
        self.text(x, cy, v.name, 30, TEXT, "semibold", anchor="w")
        self.text(x + nw + p(22), cy, v.status, 30, MUTED, anchor="w")

    def card(self, box, card: CardView, pad: int, icon_px: int) -> None:
        p = self.p
        x1, y1, x2, y2 = box
        tx = x1 + pad + icon_px + p(26)
        mid = y1 + pad + icon_px / 2
        self.text(tx, mid + p(4), card.title, 44, TEXT, "semibold", anchor="sw")
        self.text(tx, mid + p(8), card.subtitle, 26, MUTED, anchor="nw", width=x2 - pad - tx)
        x, inner = x1 + pad, (x2 - x1) - 2 * pad
        y = y1 + pad + icon_px + p(42)
        badge = p(46)
        indent = badge + p(20)
        host = None                                     # Moonlight: (its number, where it starts)

        def host_ends(bottom) -> None:                  # a click on a computer presses its number
            if host and card.icon == "moonlight" and host[0].isdigit():
                self.hit(x, host[1] - p(8), x + inner, bottom + p(8), ("key", host[0]))
        for ln in card.lines:
            if ln.number:
                host_ends(y - p(ln.gap))
                host = (ln.number, y)
                self.pill(x, y, x + badge, y + badge, p(12), BADGE)
                self.text(x + badge / 2, y + badge / 2, ln.number, 23, TEXT, "semibold", anchor="center")
                t = self.text(x + indent, y + p(5), ln.text, ln.size, ln.color, ln.weight, width=inner - indent)
                y = max(self.bottom(t), y + badge) + p(ln.gap)
            else:
                if host and not ln.indent:              # past the computer's own lines
                    host_ends(y)
                    host = None
                lx = x + (indent if ln.indent else 0)
                t = self.text(lx, y, ln.text, ln.size, ln.color, ln.weight, width=inner - (lx - x))
                y = self.bottom(t) + p(ln.gap)
        host_ends(y)
        sy = y2 - pad - p(12)
        self.dot(x + p(9), sy, p(9), card.status_color)
        self.text(x + p(30), sy, card.status, 28, TEXT, "medium", anchor="w")

    def key_hints(self, keys, y, right=None, center=None, **kw) -> None:
        """Keycaps with labels, e.g. [S] Settings, lined up to the right or centred."""
        p = self.p
        kf, lf = self.font(23, "semibold"), self.font(25)
        parts = []
        for key, label in keys:
            kw_ = max(p(44), self.measure(key, kf) + p(26))
            parts.append((key, label, kw_, self.measure(label, lf)))
        gap_in, gap_out = p(12), p(38)
        total = sum(k + gap_in + lw for _, _, k, lw in parts) + gap_out * (len(parts) - 1)
        x = (right - total) if right is not None else (center - total / 2)
        for key, label, kw_, lw in parts:
            if desktop.hint_key(key):
                self.hit(x - p(8), y - p(28), x + kw_ + gap_in + lw + p(8), y + p(28), ("key", desktop.hint_key(key)))
            self.pill(x, y - p(22), x + kw_, y + p(22), p(10), KEYCAP, **kw)
            self.text(x + kw_ / 2, y, key, 23, TEXT, "semibold", anchor="center", **kw)
            self.text(x + kw_ + gap_in, y, label, 25, MUTED, anchor="w", **kw)
            x += kw_ + gap_in + lw + gap_out

    def toast(self, text: str, level: float | None) -> None:
        p = self.p
        w = max(p(520), self.measure(text, self.font(32, "semibold")) + p(110))
        h = p(150) if level is not None else p(104)
        x1, y1 = (self.W - w) / 2, self.H - p(470)
        self.pill(x1, y1, x1 + w, y1 + h, p(30), HUD)
        if level is None:
            self.text(self.W / 2, y1 + h / 2, text, 32, TEXT, "semibold", anchor="center")
            return
        self.text(self.W / 2, y1 + p(50), text, 32, TEXT, "semibold", anchor="center")
        bx1, bx2, by = x1 + p(56), x1 + w - p(56), y1 + p(100)
        self.pill(bx1, by, bx2, by + p(12), p(6), TRACK)
        fill_w = (bx2 - bx1) * max(0.0, min(1.0, level))
        if fill_w >= p(12):
            self.pill(bx1, by, bx1 + fill_w, by + p(12), p(6), FILL)

    # -- pages (settings, setup, messages) --------------------------------------

    def page(self, pn: Panel) -> None:
        c, p, W, H = self.c, self.p, self.W, self.H
        mark = len(self.hits)
        if self.art:
            self.image(0, 0, ("dim",), self.art.dimmed, big=True)
        else:
            c.create_rectangle(0, 0, W, H, fill=DIM_BG, outline="")
        pw = p(1180 if pn.style == "list" else 1040 if pn.media is None else 1320)
        pad = p(64)
        x1 = (W - pw) / 2
        inner = pw - 2 * pad
        cx = W / 2
        items = []
        y = pad
        if pn.media is not None:
            y = desktop.media_panel(self, pn, pn.media, x1, y, pw, pad)
            items = list(c.find_withtag("pn"))[:1]
        else:
            if pn.icon:
                s = p(112)
                items.append(self.icon(cx - s / 2, y, s, pn.icon, tags="pn"))
                y += s + p(30)
            t = self.text(cx, y, pn.title, 46, TEXT, "semibold", anchor="n", width=inner, justify="center",
                          tags="pn")
            items.append(t)
            y = self.bottom(t) + p(18)
        for line in pn.lines:
            if not line:
                y += p(14)
                continue
            t = self.text(cx, y, line, 29, MUTED, anchor="n", width=inner, justify="center", tags="pn")
            y = self.bottom(t) + p(12)
        if pn.big:
            y += p(10)
            t = self.text(cx, y, pn.big, 150, ACCENT, "light", anchor="n", tags="pn")
            y = self.bottom(t) + p(4)
        if pn.entry is not None:
            y += p(26)
            fh = p(86)
            fx = x1 + pad
            self.pill(fx, y, fx + inner, y + fh, p(18), FIELD, tags="pn")
            self.text(fx + p(28), y + fh / 2, pn.entry, 34, TEXT, anchor="w", tags="pn")
            cx_ = fx + p(28) + self.measure(pn.entry, self.font(34)) + p(4)
            self.pill(cx_, y + p(20), cx_ + max(2, p(3)), y + fh - p(20), 1, SELECT, tags="pn")
            y += fh
        if pn.rows:
            y += p(38)
            y = (self.list_rows if pn.style == "list" else self.button_rows)(pn, x1 + pad, y, inner)
        if pn.keys:
            y += p(46)
            self.key_hints(pn.keys, y + p(22), center=cx, tags="pn")
            y += p(44)
        if pn.note:
            y += p(20)
            t = self.text(cx, y, pn.note, 23, DIM, anchor="n", width=inner, justify="center", tags="pn")
            y = self.bottom(t)
        height = y + pad
        oy = round((H - height) / 2)
        c.move("pn", 0, oy)
        box = (round(x1), oy, round(x1 + pw), oy + round(height))
        self.hits[mark:] = [(hx1, hy1 + oy, hx2, hy2 + oy, act) for hx1, hy1, hx2, hy2, act in self.hits[mark:]]
        self.hits.insert(mark, (*box, ("window",)))
        r = p(36)
        if self.art:
            m = Art.panel_margin(r)
            under = self.image(box[0] - m, box[1] - m, ("panel", box, r), lambda: self.art.panel(box, r))
        else:
            under = self.round_rect(*box, r, fill=PANEL, outline=EDGE, width=max(1, p(2)))
        c.tag_lower(under, items[0])

    def button_rows(self, pn: Panel, x, y, inner) -> int:
        p = self.p
        bw, bh = min(inner, p(640)), p(80)
        bx = x + (inner - bw) / 2
        for i, row in enumerate(pn.rows):
            sel = i == pn.selected
            self.hit(bx, y, bx + bw, y + bh, ("button", i))
            self.pill(bx, y, bx + bw, y + bh, p(20), SELECT if sel else BUTTON, tags="pn")
            self.text(bx + bw / 2, y + bh / 2, row.label, 31, TEXT, "medium" if sel else "normal",
                      anchor="center", tags="pn")
            y += bh + p(16)
        return y - p(16)

    def list_rows(self, pn: Panel, x, y, inner) -> int:
        p = self.p
        rh = p(76)
        n = len(pn.rows)
        top = 0 if n <= pn.max_rows else max(0, min(pn.selected - pn.max_rows // 2, n - pn.max_rows))
        shown = pn.rows[top:top + pn.max_rows]
        h = rh * len(shown)
        self.pill(x, y, x + inner, y + h, p(24), GROUP, tags="pn")
        for j, row in enumerate(shown):
            i = top + j
            ry = y + j * rh
            self.hit(x, ry, x + inner, ry + rh, ("row", i))
            sel = i == pn.selected
            if sel:
                self.pill(x + p(6), ry + p(5), x + inner - p(6), ry + rh - p(5), p(18), SELECT, tags="pn")
            elif j > 0 and i - 1 != pn.selected:
                self.c.create_line(x + p(30), ry, x + inner - p(30), ry, fill=SEPARATOR, width=1, tags="pn")
            self.text(x + p(32), ry + rh / 2, row.label, 30, TEXT, anchor="w", tags="pn")
            vx = x + inner - p(32)
            if row.chevron:
                self.text(vx, ry + rh / 2 - p(2), "\u203a", 40, TEXT if sel else DIM, anchor="e", tags="pn")
                vx -= p(36)
            if row.value:
                self.text(vx, ry + rh / 2, row.value, 29, TEXT if sel else MUTED, anchor="e", tags="pn")
        if top > 0:
            self.text(x + inner / 2, y - p(8), "\u25b2", 18, DIM, anchor="s", tags="pn")
            self.hit(x + inner / 2 - p(60), y - p(34), x + inner / 2 + p(60), y, ("scroll", -1))
        if top + len(shown) < n:
            self.text(x + inner / 2, y + h + p(6), "\u25bc", 18, DIM, anchor="n", tags="pn")
            self.hit(x + inner / 2 - p(60), y + h, x + inner / 2 + p(60), y + h + p(34), ("scroll", 1))
        return y + h


# ---------------------------------------------------------------------------
# Background work

class Child:
    """A supervised program with its own process group and log file."""

    def __init__(self, name: str):
        self.name = name
        self.proc: subprocess.Popen | None = None
        self.started = 0.0

    def start(self, cmd: list[str]) -> bool:
        path = STATE_DIR / f"{self.name}.log"
        try:
            if path.exists() and path.stat().st_size > 5_000_000:
                path.unlink()
            with open(path, "ab") as logf:
                logf.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} {shlex.join(cmd)}\n".encode())
                logf.flush()
                self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=logf,
                                             stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            log(f"Could not start {self.name}: {e}")
            self.proc = None
            return False
        self.started = time.monotonic()
        log(f"Started {self.name} (pid {self.proc.pid})")
        return True

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self, timeout: float = 3) -> None:
        if not self.alive():
            return
        assert self.proc is not None
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                self.proc.wait(timeout)
                return
            except subprocess.TimeoutExpired:
                continue


class Scanner(threading.Thread):
    """Watches network addresses, the Wi-Fi network name and Sunshine computers
    without blocking the screen."""

    def __init__(self, cfg: configparser.ConfigParser, demo: bool):
        super().__init__(daemon=True, name="scanner")
        self.cfg, self.demo = cfg, demo
        self._lock = threading.Lock()
        self._links: list[Link] = []
        self._hosts: dict[str, Host] = {}
        self._seen: dict[str, float] = {}
        self.ssid = ""
        self.moonlight_ok: bool | None = None

    def snapshot(self) -> tuple[list[Link], list[Host]]:
        with self._lock:
            hosts = sorted(self._hosts.values(), key=lambda h: h.name.lower())
            return list(self._links), hosts

    def run(self) -> None:
        if self.demo:
            with self._lock:
                self._links, self._hosts = demo_links(), {h.name: h for h in demo_hosts()}
            self.ssid = "Home Network"
            self.moonlight_ok = True
            return
        enabled = self.cfg["moonlight"].getboolean("enabled")
        self.moonlight_ok = enabled and moonlight_installed()
        checked = time.monotonic()
        while True:
            # Moonlight may still be downloading on first start-up; look again now and then.
            if enabled and not self.moonlight_ok and time.monotonic() - checked > 60:
                self.moonlight_ok = moonlight_installed()
                checked = time.monotonic()
            try:
                links = parse_links(sh(["ip", "-j", "-4", "addr", "show"])[1])
                ssid = ""
                if any(link.kind == "wifi" for link in links):
                    out = sh(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                              "--rescan", "no"])[1]
                    ssid = next((n.ssid for n in parse_nmcli_wifi(out) if n.in_use), "")
                found = {}
                if self.moonlight_ok:
                    found = parse_avahi(sh(["avahi-browse", "-prt", "_nvstream._tcp"], timeout=10)[1])
                now = time.monotonic()
                with self._lock:
                    self._links = links
                    self.ssid = ssid
                    for name, host in found.items():
                        self._hosts[name] = host
                        self._seen[name] = now
                    for name in [n for n, t in self._seen.items() if now - t > HOST_LINGER]:
                        self._seen.pop(name, None)
                        self._hosts.pop(name, None)
            except Exception:
                log("Scanner error:\n" + traceback.format_exc())
            time.sleep(SCAN_SECONDS)


class DriveWatcher(threading.Thread):
    """Looks in the DVD drive every couple of seconds (a slow SuperDrive must
    never hold up the screen)."""

    def __init__(self, demo: bool):
        super().__init__(daemon=True, name="drive")
        self.demo = demo
        self.model = "iMac12,1" if demo else dvdplayer.mac_model()
        self._lock = threading.Lock()
        self.drive: dvdplayer.Drive | None = None
        self.state = "none"
        self.title = ""

    def snapshot(self) -> tuple[dvdplayer.Drive | None, str, str]:
        with self._lock:
            return self.drive, self.state, self.title

    def run(self) -> None:
        if self.demo:
            with self._lock:
                self.drive, self.state, self.title = dvdplayer.Drive("/dev/sr0", False, "DEMO"), "none", ""
            return
        while True:
            try:
                drives = dvdplayer.find_drives()
                drive = drives[0] if drives else None
                state = dvdplayer.disc_state(drive.device) if drive else "none"
                title = self.title if state == "disc" and self.state == "disc" else ""
                if state == "disc" and self.state != "disc" and drive:
                    title = dvdplayer.disc_label(drive.device)
                with self._lock:
                    self.drive, self.state, self.title = drive, state, title
            except Exception:
                log("Drive watcher error:\n" + traceback.format_exc())
            time.sleep(DRIVE_SECONDS)


class PairedStore:
    """Names of computers this iMac has paired with in Moonlight."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.names = set(json.loads(path.read_text()))
        except (OSError, ValueError):
            self.names = set()

    def __contains__(self, name: str) -> bool:
        return name in self.names

    def _save(self) -> None:
        try:
            self.path.write_text(json.dumps(sorted(self.names)))
        except OSError as e:
            log(f"Could not save paired computers: {e}")

    def add(self, name: str) -> None:
        self.names.add(name)
        self._save()

    def discard(self, name: str) -> None:
        self.names.discard(name)
        self._save()


def wifi_scan() -> tuple[list[WifiNet], str]:
    """Look for Wi-Fi networks (takes a few seconds). Returns (networks, problem)."""
    rc, out = sh(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                  "--rescan", "yes"], timeout=30)
    if rc != 0:
        rc2, devs = sh(["nmcli", "-t", "-f", "TYPE", "device"])
        if rc2 == 0 and "wifi" not in devs.split():
            return [], ("This iMac's Wi-Fi isn't working. Its firmware may be missing: "
                        "run the installer again while connected with a cable.")
        return [], "Couldn't look for Wi-Fi networks. Is NetworkManager running?"
    saved = {}
    rc, out2 = sh(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"])
    for line in out2.splitlines() if rc == 0 else []:
        f = split_terse(line)
        if len(f) >= 2 and f[1] == "802-11-wireless":
            rc3, ssid = sh(["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", "id", f[0]])
            if rc3 == 0 and ssid.strip():
                saved[ssid.strip()] = f[0]
    nets = [WifiNet(n.ssid, n.signal, n.secure, n.in_use, saved.get(n.ssid, "")) for n in parse_nmcli_wifi(out)]
    return nets, ""


def wifi_join(net: WifiNet, password: str) -> tuple[bool, str]:
    if net.profile and not password:
        cmd = ["nmcli", "--wait", "40", "connection", "up", "id", net.profile]
    else:
        cmd = ["nmcli", "--wait", "40", "device", "wifi", "connect", net.ssid]
        if password:
            cmd += ["password", password]
    rc, out, err = sh_full(cmd, timeout=50)
    if rc == 0:
        return True, ""
    msg = (err or out).strip().splitlines()
    text = msg[-1] if msg else f"nmcli failed (exit {rc})"
    if "Secrets were required" in text or "802-1x" in text or "psk" in text.lower():
        text = "The password wasn't accepted."
    return False, re.sub(r"^Error:\s*", "", text)


def demo_links() -> list[Link]:
    return [Link("wifi", "wlp3s0", "192.168.1.40"), Link("direct", "enp2s0f0", "169.254.31.7")]


def demo_hosts() -> list[Host]:
    return [Host("Studio-PC", "192.168.1.23"), Host("MacBook-Air", "169.254.88.12")]


def demo_wifi() -> list[WifiNet]:
    return [WifiNet("Home Network", 82, True, True, "rescreen-wifi"), WifiNet("Home Network 5G", 64, True, False),
            WifiNet("Neighbours", 41, True, False), WifiNet("Cafe Guest", 30, False, False)]


# ---------------------------------------------------------------------------
# Pages: what's drawn over the standby screen, and what keys do there

def fake_key(keysym: str):
    """A key press made by a mouse click, for the pages' key handlers."""
    return types.SimpleNamespace(keysym=keysym, char=keysym if len(keysym) == 1 else "", state=0)


class Page:
    kind = ""

    def panel(self, app: App) -> Panel:
        raise NotImplementedError

    def key(self, app: App, event, action: str) -> None:
        pass


class Choice(Page):
    """A title, some text and a column of buttons."""

    def __init__(self, kind: str, title: str, lines: list[str], choices: list[tuple[str, Callable | None]],
                 icon: str = "message", back: Callable | None = None, shortcuts: dict[str, int] | None = None,
                 selected: int = 0):
        self.kind, self.title, self.lines, self.choices = kind, title, lines, choices
        self.icon, self.back, self.shortcuts, self.sel = icon, back, shortcuts or {}, selected

    def content(self, app: App) -> tuple[str, str, list[str], list[tuple[str, Callable | None]]]:
        return self.icon, self.title, self.lines, self.choices

    def panel(self, app: App) -> Panel:
        icon, title, lines, choices = self.content(app)
        self.sel = max(0, min(self.sel, len(choices) - 1))
        keys = NAV_HINT if len(choices) > 1 else [("Enter", "OK")]
        return Panel(self.kind, title, lines, [Row(label) for label, _ in choices], self.sel, icon=icon,
                     keys=keys, note=REMOTE_HINT if self.kind == "setup" else "")

    def key(self, app: App, event, action: str) -> None:
        choices = self.content(app)[3]
        ch = (getattr(event, "char", "") or "").lower()
        if action == "up":
            self.sel = max(0, self.sel - 1)
        elif action == "down":
            self.sel = min(len(choices) - 1, self.sel + 1)
        elif action == "select" and choices:
            self.choose(app, choices, self.sel)
        elif action == "back":
            if self.back is not None:
                self.back()
            else:
                app.close(self)
        elif ch and ch in self.shortcuts:
            self.choose(app, choices, self.shortcuts[ch])

    def choose(self, app: App, choices, i: int) -> None:
        fn = choices[i][1]
        if fn is None:
            app.close(self)
        else:
            fn()


def message(title: str, lines: list[str], icon: str = "message") -> Choice:
    return Choice("message", title, lines, [("OK", None)], icon=icon)


class Busy(Page):
    kind = "busy"

    def __init__(self, title: str, lines: list[str] | None = None, icon: str = ""):
        self.title, self.lines, self.icon = title, lines or [], icon

    def panel(self, app: App) -> Panel:
        return Panel("busy", self.title, self.lines, icon=self.icon)


class PairPage(Page):
    kind = "pair"

    def __init__(self, host: Host, pin: str):
        self.host, self.pin = host, pin

    def panel(self, app: App) -> Panel:
        return Panel("pair", f"Pair with {self.host.name}",
                     [f"On {self.host.name}, open Sunshine's web page (https://localhost:47990), "
                      "go to the PIN tab and type this code. You only do this once."],
                     big=" ".join(self.pin), icon="pair", keys=[("Esc", "Cancel")])

    def key(self, app: App, event, action: str) -> None:
        if action == "back":
            app.cancel_pairing()


class TextPage(Page):
    """Typing a name or a password."""
    kind = "text"

    def __init__(self, title: str, lines: list[str], initial: str, done: Callable[[str], None],
                 secret: bool = False, icon: str = "", max_len: int = 63, ok: str = "Save",
                 chars: str = "", valid: Callable[[str], bool] | None = None):
        self.title, self.lines, self.text, self.done = title, lines, initial, done
        self.secret, self.icon, self.max_len, self.ok = secret, icon, max_len, ok
        self.chars, self.valid = chars, valid      # chars: the only characters allowed ("" = any)
        self.reveal = False

    def panel(self, app: App) -> Panel:
        shown = "\u2022" * len(self.text) if self.secret and not self.reveal else self.text
        keys = [("Enter", self.ok), ("Esc", "Cancel")]
        if self.secret:
            keys.insert(1, ("Tab", "Hide" if self.reveal else "Show"))
        return Panel("text", self.title, self.lines, entry=shown, icon=self.icon, keys=keys)

    def key(self, app: App, event, action: str) -> None:
        k, ch = event.keysym, getattr(event, "char", "") or ""
        if k in ("Return", "KP_Enter"):
            value = self.text if self.secret else self.text.strip()
            if value and (self.valid is None or self.valid(value)):
                app.close(self)
                self.done(value)
        elif k in ("Escape", "XF86MenuKB"):
            app.close(self)
        elif k == "BackSpace":
            self.text = self.text[:-1]
        elif k == "Tab" and self.secret:
            self.reveal = not self.reveal
        elif ch and ch.isprintable() and len(self.text) < self.max_len and (not self.chars or ch in self.chars):
            self.text += ch


class WifiPage(Page):
    kind = "wifi"

    def __init__(self, then: Callable[[], None] | None = None):
        self.then = then
        self.nets: list[WifiNet] | None = None
        self.problem = ""
        self.sel = 0

    def start(self, app: App) -> None:
        self.nets, self.problem = None, ""
        if app.demo:
            self.found((demo_wifi(), ""))
        else:
            app.background(wifi_scan, self.found)

    def found(self, result) -> None:
        self.nets, self.problem = result
        self.sel = 0

    def panel(self, app: App) -> Panel:
        if self.nets is None:
            return Panel("wifi", "Wi-Fi", ["Looking for networks\u2026"], icon="wifi", keys=[("Esc", "Back")])
        if self.problem or not self.nets:
            rows = [Row("Look again"), Row("Back")]
            self.sel = min(self.sel, 1)
            return Panel("wifi", "Wi-Fi", [self.problem or "No Wi-Fi networks found."], rows, self.sel,
                         icon="wifi", keys=NAV_HINT)
        rows = []
        for n in self.nets:
            value = "Connected" if n.in_use else signal_words(n.signal) + ("" if n.secure else " \u00b7 no password")
            rows.append(Row(n.ssid, value, n.secure and not n.in_use and not n.profile))
        rows.append(Row("Look again"))
        self.sel = max(0, min(self.sel, len(rows) - 1))
        return Panel("wifi", "Choose a Wi-Fi network", [], rows, self.sel, icon="wifi", style="list",
                     keys=NAV_HINT, max_rows=7)

    def key(self, app: App, event, action: str) -> None:
        if self.nets is None:
            if action == "back":
                app.close(self)
            return
        count = (len(self.nets) + 1) if self.nets and not self.problem else 2
        if action == "up":
            self.sel = max(0, self.sel - 1)
        elif action == "down":
            self.sel = min(count - 1, self.sel + 1)
        elif action == "back":
            app.close(self)
        elif action == "select":
            if not self.nets or self.problem:
                if self.sel == 0:
                    self.start(app)
                else:
                    app.close(self)
            elif self.sel == len(self.nets):
                self.start(app)
            else:
                self.pick(app, self.nets[self.sel])

    def pick(self, app: App, net: WifiNet) -> None:
        if net.in_use:
            app.close(self)
            if self.then:
                self.then()
            return
        if net.secure and not net.profile:
            app.open(TextPage(f"Password for \u201c{net.ssid}\u201d", ["Type the network's password."], "",
                              lambda pw: app.join_wifi(net, pw, self), secret=True, icon="wifi", ok="Join"))
        else:
            app.join_wifi(net, "", self)


class SettingsPage(Page):
    kind = "settings"

    def __init__(self):
        self.sel = 0

    def items(self, app: App) -> list[tuple[str, Row]]:
        return settings_items(app.cfg, ssid=app.scanner.ssid, has_dvd=app.dvd_enabled(), version=app.version,
                              has_disc=app.disc in DISC_IN, fan_speeds=app.fan_speeds(),
                              scheduled=app.scheduled_text())

    def panel(self, app: App) -> Panel:
        items = self.items(app)
        self.sel = max(0, min(self.sel, len(items) - 1))
        return Panel("settings", "Settings", [], [row for _, row in items], self.sel, icon="settings",
                     style="list", keys=[("\u2191\u2193", "Choose"), ("\u2190\u2192", "Change"),
                                         ("Enter", "Select"), ("Esc", "Close")], note=REMOTE_HINT, max_rows=9)

    def key(self, app: App, event, action: str) -> None:
        items = self.items(app)
        item = items[self.sel][0] if items else ""
        if action == "up":
            self.sel = max(0, self.sel - 1)
        elif action == "down":
            self.sel = min(len(items) - 1, self.sel + 1)
        elif action == "back":
            app.close(self)
        elif action == "select" and item == "pin":
            app.airplay_code()
        elif action in ("left", "right") and item in CYCLING:
            app.change_setting(item, -1 if action == "left" else 1)
        elif action in ("select", "right"):
            if item in CYCLING:
                app.change_setting(item, 1)
            elif item == "name":
                app.rename()
            elif item == "wifi":
                app.open_wifi()
            elif item == "eject":
                app.close(self)
                app.eject()
            elif item == "check_updates":
                app.check_for_updates()
            elif item == "about":
                app.open_stats()
            elif item == "fan_speeds":
                app.show_fans()
            elif item == "setup":
                app.close(self)
                app.open(SetupPage())
            elif item == "done":
                app.close(self)


class ListPage(Page):
    """Rows to choose from, like the settings: an app's own page."""
    kind = "list"
    title = ""
    icon = ""

    def __init__(self):
        self.sel = 0

    def items(self, app: App) -> list[tuple[str, Row]]:
        raise NotImplementedError

    def lines(self, app: App) -> list[str]:
        return []

    def heading(self, app: App) -> str:
        return self.title

    def panel(self, app: App) -> Panel:
        items = self.items(app)
        self.sel = max(0, min(self.sel, len(items) - 1))
        return Panel(self.kind, self.heading(app), self.lines(app), [row for _, row in items], self.sel,
                     icon=self.icon, style="list", keys=[("\u2191\u2193", "Choose"), ("Enter", "Select"),
                                                         ("Esc", "Close")], max_rows=8, app=self.kind)

    def key(self, app: App, event, action: str) -> None:
        items = self.items(app)
        item = items[self.sel][0] if items else ""
        if action == "up":
            self.sel = max(0, self.sel - 1)
        elif action == "down":
            self.sel = min(len(items) - 1, self.sel + 1)
        elif action == "back" or (action == "select" and item == "done"):
            app.close(self)
        elif action in ("select", "left", "right"):
            self.act(app, item, action)

    def act(self, app: App, item: str, action: str) -> None:
        pass


class AirPlayPage(ListPage):
    """iDisplay: the AirPlay app. Its name, its code, its picture."""
    kind, title, icon = "airplay", "AirPlay", "airplay"

    def lines(self, app: App) -> list[str]:
        name = app.cfg["display"]["name"]
        if not app.airplay_on:
            return ["AirPlay is turned off in /etc/rescreen.conf."]
        if not app.uxplay_ok:
            return ["UxPlay isn't installed. Run the installer again with an internet connection."]
        state = "Showing a screen now." if app.airplay_live else "Ready."
        return [f"{state} On a Mac, iPhone or iPad: Control Center \u2192 Screen Mirroring \u2192 \u201c{name}\u201d."]

    def items(self, app: App) -> list[tuple[str, Row]]:
        rows = dict(settings_items(app.cfg, ssid="", has_dvd=False))
        return [("name", rows["name"]), ("pin", rows["pin"]), ("latency", rows["latency"]), ("done", Row("Done"))]

    def act(self, app: App, item: str, action: str) -> None:
        if item == "name" and action != "left":
            app.rename()
        elif item == "pin":
            if action == "select":
                app.airplay_code()
            else:
                app.change_setting("pin", -1 if action == "left" else 1)
        elif item == "latency":
            app.change_setting("latency", -1 if action == "left" else 1)


class MoonlightPage(ListPage):
    """iDisplay: the Moonlight app. The computers it found, and its settings."""
    kind, title, icon = "moonlight", "Moonlight", "moonlight"

    def lines(self, app: App) -> list[str]:
        if not app.cfg["moonlight"].getboolean("enabled"):
            return ["Moonlight is turned off in /etc/rescreen.conf."]
        if app.scanner.moonlight_ok is False:
            return ["Moonlight isn't installed. Run the installer again with an internet connection."]
        if not app.hosts:
            return ["Looking for computers\u2026 Run Sunshine on the computer you want to show, on the same "
                    "network or with an Ethernet cable straight to this iMac."]
        return ["Choose a computer to show it. The first time, it pairs: type the code shown into Sunshine."]

    def items(self, app: App) -> list[tuple[str, Row]]:
        out: list[tuple[str, Row]] = []
        streaming = app.session_host.name if app.session_kind == "stream" and app.session_alive() and \
            app.session_host else ""
        for i, host in enumerate(app.hosts[:9], start=1):
            state = "Showing" if host.name == streaming else "Paired" if host.name in app.paired else "Pair"
            out.append((f"host:{i}", Row(host.name, state, True)))
        rows = dict(settings_items(app.cfg, ssid="", has_dvd=False))
        out += [(k, rows[k]) for k in ("auto_connect", "moon_sound") if k in rows]
        out += [("full", Row("Open the full Moonlight app", "", True)), ("done", Row("Done"))]
        return out

    def act(self, app: App, item: str, action: str) -> None:
        if item.startswith("host:") and action == "select":
            app.close(self)
            app.host_key(int(item[5:]))
        elif item in ("auto_connect", "moon_sound"):
            app.change_setting(item, -1 if action == "left" else 1)
        elif item == "full" and action == "select":
            app.close(self)
            app.open_moonlight()


class DvdPage(Choice):
    """iDisplay: the DVD Player app. Play, eject, and whether discs play by themselves."""

    def __init__(self):
        super().__init__("dvd", "DVD Player", [], [], icon="dvd")

    def content(self, app: App):
        info = app.dvd_info()
        close = ("Close", None)
        if info is None:
            return "dvd", "No DVD drive", ["This iMac has no DVD drive, or DVDs are turned off."], [close]
        auto = app.cfg["dvd"].getboolean("auto_play")
        toggle = (f"Play when inserted: {on_off(auto)}", lambda: app.change_setting("dvd_auto", 1))

        def play() -> None:
            app.close(self)
            app.play_dvd()

        def eject() -> None:
            app.close(self)
            app.eject()
        if info.state == "playing":
            return "dvd", "Playing", ["The film is playing."], [("Eject", eject), close]
        if info.state == "disc":
            title = f"\u201c{info.title}\u201d" if info.title else "A DVD is in the drive"
            return "dvd", title, [info.drive], [("Play", play), ("Eject", eject), toggle, close]
        if info.state == "audio":
            return "dvd", "That's a music CD", ["The DVD Player plays DVD films."], [("Eject", eject), close]
        if info.state == "busy":
            return "dvd", "Reading the disc\u2026", [info.drive], [("Eject", eject), close]
        slot = "Slide a DVD into the slot." if info.drive == "Built-in SuperDrive" else "Put a DVD in the drive."
        return "dvd", "No disc", [f"{slot} {'It plays by itself.' if auto else 'Then choose Play.'}"], [toggle, close]


class NowPlayingPage(Page):
    """Music over AirPlay: the song, its cover, and buttons the phone obeys."""
    kind = "iplay"

    def __init__(self, auto: bool = False):
        self.sel = 1                    # play/pause
        self.auto = auto                # opened by itself when the music started

    def panel(self, app: App) -> Panel:
        return Panel("iplay", "Now Playing", [], media=app.media(self.sel), app="iplay",
                     keys=[("\u2190\u2192", "Choose"), ("Enter", "Select"), ("\u2191\u2193", "Volume"),
                           ("Esc", "Close")])

    def key(self, app: App, event, action: str) -> None:
        k = getattr(event, "keysym", "")
        if k == "XF86AudioNext":
            app.media_command("next")
        elif k == "XF86AudioPrev":
            app.media_command("previous")
        elif k in ("XF86AudioPlay", "XF86AudioPause", "space"):
            app.media_command("playpause")
        elif action == "left":
            self.sel = max(0, self.sel - 1)
        elif action == "right":
            self.sel = min(2, self.sel + 1)
        elif action == "select":
            app.media_command(("previous", "playpause", "next")[self.sel])
        elif action in ("up", "down"):
            app.volume("+" if action == "up" else "-")
        elif action == "back":
            app.iplay_closed = app.song_key()
            app.close(self)


class StatsPage(ListPage):
    """About this iMac (iDisplay: Statistics): everything about this Mac, and a speed test."""
    kind, icon = "stats", "stats"

    def heading(self, app: App) -> str:
        return "Statistics" if app.style == "idisplay" else "About this iMac"

    def items(self, app: App) -> list[tuple[str, Row]]:
        out = [("speed", Row("Internet speed", app.speed or "Test it", not app.speed_running))]
        out += [(f"info:{i}", Row(label, value)) for i, (label, value) in enumerate(app.stats_rows)]
        if not app.stats_rows:
            out.append(("info:", Row("Reading\u2026")))
        return out + [("done", Row("Done"))]

    def act(self, app: App, item: str, action: str) -> None:
        if item == "speed" and action == "select":
            app.run_speed_test()


class SetupPage(Choice):
    """The setup assistant, shown the first time ReScreen starts."""

    def __init__(self):
        super().__init__("setup", "", [], [], icon="rescreen")
        self.step = 0
        self.back = self.go_back

    def go(self, step: int) -> None:
        self.step, self.sel = step, 0

    def go_back(self) -> None:
        if self.step > 0:
            self.go(self.step - 1)

    def content(self, app: App):
        name = app.cfg["display"]["name"]
        if self.step == 0:
            what = ("Mirror a Mac, iPhone or iPad with AirPlay, show a PC with Moonlight, or watch a DVD."
                    if app.dvd_enabled() else
                    "Mirror a Mac, iPhone or iPad with AirPlay, or show a PC with Moonlight.")
            return ("rescreen", "Welcome to ReScreen",
                    ["This iMac is now a screen for your other devices.", what, "",
                     "Use the arrow keys and Enter, or the Apple Remote."],
                    [("Continue", lambda: self.go(1)), ("Skip setup", lambda: app.finish_setup(self))])
        if self.step == 1:
            return ("airplay", "Name this display",
                    ["Macs, iPhones and iPads show this name when you choose a screen to mirror to."],
                    [(f"Keep \u201c{name}\u201d", lambda: self.go(2)),
                     ("Choose a different name\u2026", lambda: app.rename(then=lambda: self.go(2)))])
        if self.step == 2:
            summary = app.network_summary()
            wifi = ("Choose a Wi-Fi network\u2026", lambda: app.open_wifi(then=lambda: self.go(3)))
            cont = ("Continue", lambda: self.go(3))
            connected = bool(app.links)
            return ("wifi", "Connect to your network",
                    [summary, "AirPlay and Moonlight need the iMac on the same network as your devices."],
                    [cont, wifi] if connected else [wifi, ("Continue without a network", lambda: self.go(3))])
        lines = [f"To show a screen, choose \u201c{name}\u201d in Screen Mirroring on a Mac, iPhone or iPad."]
        if app.dvd_enabled():
            lines.append("To watch a DVD, slide it into the iMac.")
        lines.append("Press S, or MENU on the Apple Remote, to change settings at any time.")
        return ("rescreen", "You\u2019re all set", lines, [("Start using ReScreen", lambda: app.finish_setup(self))])


# ---------------------------------------------------------------------------
# On top of everything

class Overlay:
    """A small level indicator above whatever is showing: a film, Moonlight or an AirPlay picture.

    The standby screen is underneath those, so its own toasts can't be seen then. This is a window
    of its own that no window manager places (override-redirect), shown on top for a moment."""

    def __init__(self, root, width: int, height: int, font: tuple[str, str]):
        import tkinter as tk
        self.root, self.font = root, font
        self.w, self.h = int(width * 0.24), int(height * 0.075)
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.withdraw()
        self.win.geometry(f"{self.w}x{self.h}+{(width - self.w) // 2}+{int(height * 0.84)}")
        self.canvas = tk.Canvas(self.win, width=self.w, height=self.h, bg="#1c1c1e",
                                highlightthickness=0, borderwidth=0)
        self.canvas.pack()
        self.job = None

    def show(self, text: str, level: float) -> None:
        c, w, h = self.canvas, self.w, self.h
        c.delete("all")
        pad = h * 0.32
        c.create_text(pad, h / 2, text=text, anchor="w", fill="#ffffff",
                      font=(self.font[0], -int(h * 0.3), self.font[1]))
        x1, x2, bh = w * 0.46, w - pad, h * 0.14
        c.create_rectangle(x1, h / 2 - bh / 2, x2, h / 2 + bh / 2, fill="#48484a", outline="")
        c.create_rectangle(x1, h / 2 - bh / 2, x1 + (x2 - x1) * max(0.0, min(1.0, level)), h / 2 + bh / 2,
                           fill="#ffffff", outline="")
        self.win.deiconify()
        self.win.lift()
        if self.job is not None:
            self.root.after_cancel(self.job)
        self.job = self.root.after(1600, self.hide)

    def hide(self) -> None:
        self.job = None
        self.win.withdraw()


# ---------------------------------------------------------------------------
# The full-screen app

class App:
    def __init__(self, root, cfg: configparser.ConfigParser, demo: bool = False):
        import tkinter as tk
        import tkinter.font as tkfont

        self.root, self.cfg, self.demo = root, cfg, demo
        root.configure(bg="#000000")
        root.attributes("-fullscreen", True)
        self.W, self.H = root.winfo_screenwidth(), root.winfo_screenheight()
        self.canvas = tk.Canvas(root, width=self.W, height=self.H, bg="#000000", highlightthickness=0,
                                borderwidth=0)
        self.canvas.pack(fill="both", expand=True)
        try:
            self.canvas.configure(cursor="none")
        except tk.TclError:
            pass

        families = set(tkfont.families(root))
        fc_ok = shutil.which("fc-list") is not None

        def available(name: str) -> bool:
            if fc_ok:
                return sh(["fc-list", "-q", name])[0] == 0
            return name in families
        fonts_cache: dict = {}

        def measure(text, font):
            if font not in fonts_cache:
                fonts_cache[font] = tkfont.Font(root=root, font=font)
            return fonts_cache[font].measure(text)

        art, to_image = None, None
        try:
            from PIL import ImageTk
            art = Art(self.W, self.H)

            def to_image(im):
                return ImageTk.PhotoImage(im, master=root)
        except ImportError:
            log("Pillow (python3-pil, python3-pil.imagetk) isn't installed: drawing a plain screen")
        self.fonts = font_table(available)
        self.painter = Painter(self.canvas, self.W, self.H, self.fonts, measure, art, to_image)

        d = cfg["display"]
        self.sleep_after = max(0.0, d.getfloat("sleep_after_minutes", fallback=10.0)) * 60
        self.airplay_on = cfg["airplay"].getboolean("enabled")
        self.uxplay_ok = demo or shutil.which("uxplay") is not None
        self.macos_mode = cfg["macos"].get("mode", "none").strip().lower()
        self.hostname = socket.gethostname()

        self.uxplay = Child("uxplay")
        self.uxplay_backoff, self.uxplay_next = 2.0, 0.0
        self.uxplay_restart = False                # settings changed: restart when nothing is showing
        self.session: Child | None = None          # Moonlight (stream, pair, app) or the DVD player
        self.session_kind = ""
        self.session_host: Host | None = None
        self.paired = PairedStore(STATE_DIR / "paired.json")
        if demo:
            self.paired.names = {"Studio-PC"}
        self.suppressed: set[str] = set()          # don't auto-connect again until it goes away
        self.scanner = Scanner(cfg, demo)
        self.scanner.start()
        self.drives = DriveWatcher(demo)
        self.drives.start()
        self.drive: dvdplayer.Drive | None = None
        self.disc, self.disc_title = "none", ""
        self.disc_seen = False                     # the drive has been looked at once
        self.dvd_done = False                      # don't auto-play again until the disc comes out

        self.links: list[Link] = []
        self.hosts: list[Host] = []
        self.airplay_live = False
        self.airplay_window = 0                    # X window of UxPlay's picture, while one shows
        self.airplay_lost = 0.0                    # when the AirPlay connection went away
        self.xdotool_ok = shutil.which("xdotool") is not None
        self.version = read_version()
        self.fans_read: tuple[float, str | None] = (-1e9, None)
        self.dock_sel = 0                          # iDisplay: the dock's chosen app
        self.dock_hover: int | None = None         # ...and the one under the mouse pointer
        self.dragging: tuple | None = None         # the volume slider, while the mouse button is down
        self.drag_sent = 0.0
        self.cursor = "none"
        self.pointer_seen = -1e9                   # when the mouse last moved
        self.apple: bool | None = None             # an Apple computer (so it has an SMC for its fans)
        self.music = nowplaying.NowPlaying(STATE_DIR / "uxplay.log", STATE_DIR / "airplay-cover",
                                           STATE_DIR / "airplay-remote")
        self.iplay_closed: tuple | None = None    # the song whose Now Playing was closed: not again
        self.volume_level: float | None = None
        self.uxplay_audio: list[str] | None = None
        self.stats_rows: list[tuple[str, str]] = []
        self.stats_at = -1e9
        self.speed, self.speed_running = "", False
        self.scheduled = None if demo else load_schedule()
        self.splash_until = 0.0
        if style_of(cfg) == "idisplay" and not demo:
            self.splash_until = time.monotonic() + 2.8     # the loading screen
            root.after(90, self.animate_splash)
        self.overlay: Overlay | None = None
        self.hotkeys: subprocess.Popen | None = None
        self.hotkey_queue: queue.Queue[str] = queue.Queue()
        if not demo:
            self.start_hotkeys()
        self.airplay_since = 0.0                   # when the current AirPlay connection started
        self.airplay_noted = False                 # the window list was logged for this connection
        self.fill_tries: dict[int, int] = {}       # AirPlay windows not yet full screen: tries so far
        self.taken_over: set[int] = set()          # AirPlay windows ReScreen places itself
        self.pages: list[Page] = []
        self.jobs: list[tuple[threading.Thread, list, Callable]] = []
        self.toast, self.toast_level, self.toast_until = "", None, 0.0
        self.blanked = False
        self.last_activity = time.monotonic()
        self.last_drawn = ""

        if (not SETUP_DONE.exists() and not demo) or os.environ.get("RESCREEN_SETUP") == "1":
            self.pages.append(SetupPage())

        root.bind("<KeyPress>", self.on_key)
        # The mouse: it wakes the screen; in the iDisplay style it also clicks, points and scrolls
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Button-4>", lambda e: self.on_wheel(-1))
        self.canvas.bind("<Button-5>", lambda e: self.on_wheel(1))
        self.canvas.bind("<MouseWheel>", lambda e: self.on_wheel(-1 if getattr(e, "delta", 0) > 0 else 1))
        root.protocol("WM_DELETE_WINDOW", self.quit)
        signal.signal(signal.SIGTERM, lambda *_: root.after(0, self.quit))
        signal.signal(signal.SIGINT, lambda *_: root.after(0, self.quit))
        root.after(200, self.tick)
        root.after(500, root.focus_force)
        log(f"ReScreen {self.version} started")
        if not demo:
            root.after(3000, self.note_window_manager)

    # -- main loop ---------------------------------------------------------

    def tick(self) -> None:
        try:
            self.update()
        except Exception:
            log("Error:\n" + traceback.format_exc())
        # Look more often while an AirPlay picture is up, to close it quickly when the device leaves.
        self.root.after(400 if self.airplay_window else 1000, self.tick)

    def session_alive(self) -> bool:
        return self.session is not None and self.session.alive()

    def update(self) -> None:
        now = time.monotonic()
        if self.cursor != "none" and now - self.pointer_seen > 3 and not self.dragging:
            self.pointer(False)

        # Keep the AirPlay receiver running
        if self.airplay_on and self.uxplay_ok and not self.demo:
            if self.uxplay_restart and not self.airplay_live:
                self.uxplay_restart = False
                self.restart_uxplay("settings changed")
            if not self.uxplay.alive():
                if self.uxplay.proc is not None:
                    ran = now - self.uxplay.started
                    self.uxplay_backoff = 2.0 if ran > 60 else min(self.uxplay_backoff * 2, 30.0)
                    log(f"UxPlay stopped (exit {self.uxplay.proc.returncode}); "
                        f"restarting in {self.uxplay_backoff:.0f}s")
                    self.uxplay.proc = None
                    self.uxplay_next = now + self.uxplay_backoff
                if now >= self.uxplay_next:
                    self.uxplay.start(self.uxplay_command())
            self.watch_airplay(now)

        # A Moonlight session or the DVD player ended
        if self.session is not None and not self.session.alive():
            self.session_ended()

        # Network and computers
        links, hosts = self.scanner.snapshot()
        if [(link.kind, link.address) for link in links] != [(link.kind, link.address) for link in self.links]:
            if self.links or links:
                self.activity()          # something was plugged in or out: wake up and show it
            self.links = links
        self.hosts = hosts
        present = {h.name for h in hosts}
        self.suppressed &= present

        # Show a paired computer as soon as it appears
        m = self.cfg["moonlight"]
        if (m.getboolean("enabled") and m.getboolean("auto_connect") and self.scanner.moonlight_ok
                and not self.session_alive() and not self.airplay_live and not self.pages
                and not self.demo):
            for host in hosts:
                if host.name in self.paired and host.name not in self.suppressed:
                    self.start_stream(host)
                    break

        self.watch_drive()

        # Sleep and wake
        busy = self.airplay_live or self.session_alive()
        top = self.pages[-1].kind if self.pages else ""
        if busy:
            self.activity()
        elif (not self.blanked and self.sleep_after and top not in ("pair", "busy", "text")
              and now - self.last_activity > self.sleep_after):
            self.pages = [pg for pg in self.pages if pg.kind not in ("power", "message", "macos")]
            self.blank()
        if not busy and not self.blanked and self.root.focus_get() is None:
            self.root.focus_force()

        # Music over AirPlay: Now Playing
        if not self.demo:
            self.watch_music()

        # An update scheduled in Software Update
        if self.scheduled and not self.demo and time.time() >= self.scheduled[0]:
            tag = self.scheduled[1]
            self.cancel_schedule()
            log(f"Installing {tag}, as scheduled")
            self.install_update(tag)

        # Statistics stay fresh while they show
        if self.pages and self.pages[-1].kind == "stats" and now - self.stats_at > 4:
            self.refresh_stats()

        # The automatic updater says what it's doing
        note = "" if self.demo else update_status().replace("ReScreen", self.product)
        if note and not (self.toast and self.toast != note and now <= self.toast_until):
            self.flash(note, 3)
        if self.toast and now > self.toast_until:
            self.toast, self.toast_level = "", None
        self.redraw()

    def note_window_manager(self) -> None:
        rc, out = sh(["wmctrl", "-m"])
        log("Window manager: " + (" / ".join(out.splitlines()[:2]) if rc == 0 else "none answering"))

    def view(self) -> View:
        if self.airplay_on:
            airplay = ("missing" if not self.uxplay_ok else "live" if self.airplay_live
                       else "ready" if self.uxplay.alive() or self.demo else "starting")
        else:
            airplay = "off"
        if not self.cfg["moonlight"].getboolean("enabled"):
            moonlight = "off"
        elif self.scanner.moonlight_ok is None:
            moonlight = "checking"
        else:
            moonlight = "ok" if self.scanner.moonlight_ok else "missing"
        streaming = (self.session_host.name if self.session_kind == "stream" and self.session_alive()
                     and self.session_host else "")
        panel = self.pages[-1].panel(self) if self.pages else None
        if panel is not None and not panel.app:
            panel.app = getattr(self.pages[-1], "app", "")
        v = make_view(self.cfg, now=datetime.datetime.now(), links=self.links, hosts=self.hosts,
                      paired=self.paired.names, streaming=streaming, airplay=airplay,
                      moonlight=moonlight, hostname=self.hostname, dvd=self.dvd_info(),
                      ssid=self.scanner.ssid, panel=panel, toast=self.toast, toast_level=self.toast_level)
        if self.style == "idisplay":
            v.desk = self.desk(v)
        return v

    # -- the iDisplay style ------------------------------------------------

    @property
    def style(self) -> str:
        return style_of(self.cfg)

    @property
    def product(self) -> str:
        return STYLES[self.style]

    def desk(self, v: View) -> desktop.Desk:
        running = []
        if self.airplay_live:
            running.append("airplay")
        if self.session_alive():
            running.append("dvd" if self.session_kind == "dvd" else "moonlight")
        if self.music.song is not None:
            running.append("iplay")
        disc = (self.disc_title or "") if self.dvd_enabled() and self.disc in ("disc", "audio") else None
        now = time.monotonic()
        splash = (now * 1.1) % 1.0 if now < self.splash_until else None
        return make_desk(v, product=self.product, selected=self.dock_sel, running=tuple(running), disc=disc,
                         splash=splash, hover=self.dock_hover)

    def animate_splash(self) -> None:
        self.redraw()
        if time.monotonic() < self.splash_until:
            self.root.after(90, self.animate_splash)

    def desk_key(self, keysym: str) -> bool:
        """The desktop's own keys: choose an app in the dock, and open it."""
        n = len(desktop.APPS)
        if keysym in ("Left", "KP_Left", "XF86Back", "XF86AudioPrev"):
            self.dock_sel = (self.dock_sel - 1) % n
        elif keysym in ("Right", "KP_Right", "XF86Forward", "XF86AudioNext"):
            self.dock_sel = (self.dock_sel + 1) % n
        elif keysym in ("Return", "KP_Enter", "XF86AudioPlay", "XF86AudioPause"):   # the white remote's centre: ▶❚❚
            self.open_app(desktop.APPS[self.dock_sel][0])
        else:
            return False
        return True

    # -- the mouse ---------------------------------------------------------
    # The painter notes what a click does where (Painter.hits). A click on a row or a button chooses it
    # and presses Enter; a click on a key hint presses that key; the wheel moves up and down a list.

    def pointer(self, on: bool) -> None:
        """Show the arrow while the mouse is in use; it hides again when the mouse is still or a key is pressed."""
        want = "left_ptr" if on else "none"
        if on:
            self.pointer_seen = time.monotonic()
        if want != self.cursor:
            self.cursor = want
            try:
                self.canvas.configure(cursor=want)
            except Exception:  # noqa: BLE001  (an old Tk without that cursor)
                pass

    def mouse_used(self) -> bool:
        """The mouse was moved or clicked. False if that only woke the screen."""
        was_blank = self.blanked
        self.activity()
        self.pointer(True)
        return not was_blank

    def on_motion(self, event) -> None:
        if not self.mouse_used():
            return
        act = self.painter.hit_at(event.x, event.y)
        hover = act[1] if act and act[0] == "dock" else None
        if hover != self.dock_hover:
            self.dock_hover = hover
            self.redraw()

    def on_click(self, event) -> None:
        if not self.mouse_used():
            return
        self.splash_until = 0.0
        act = self.painter.hit_at(event.x, event.y)
        if act is not None:
            self.click(act, event.x)
        self.redraw()

    def click(self, act: tuple, x: float = 0.0) -> None:
        what = act[0]
        page = self.pages[-1] if self.pages else None
        if what == "key":
            self.handle_key(fake_key(act[1]))
        elif what == "dock":
            if isinstance(page, (SetupPage, Busy)):
                return                  # finish the set-up first
            self.dock_sel = act[1]
            self.pages = []             # like the keys: one app's window at a time
            self.open_app(desktop.APPS[act[1]][0])
        elif what == "disc" and page is None:
            self.open_app("dvd")
        elif what in ("row", "button") and page is not None and hasattr(page, "sel"):
            page.sel = act[1]
            page.key(self, fake_key("Return"), "select")
        elif what == "media" and isinstance(page, NowPlayingPage):
            page.sel = act[1]
            page.key(self, fake_key("Return"), "select")
        elif what == "scroll" and page is not None:
            page.key(self, fake_key("Down" if act[1] > 0 else "Up"), "down" if act[1] > 0 else "up")
        elif what == "volume":
            self.dragging = act
            self.drag_volume(x, final=False)

    def on_drag(self, event) -> None:
        if self.dragging:
            self.pointer(True)
            self.drag_volume(event.x, final=False)
            self.redraw()

    def on_release(self, event) -> None:
        if self.dragging:
            self.drag_volume(event.x, final=True)
            self.dragging = None
            self.redraw()

    def drag_volume(self, x: float, final: bool) -> None:
        """The volume slider in Now Playing follows the mouse."""
        _, x1, x2 = self.dragging
        level = max(0.0, min(1.0, (x - x1) / max(1, x2 - x1)))
        self.volume_level = level
        now = time.monotonic()
        if self.demo or (not final and now - self.drag_sent < 0.08):
            return
        self.drag_sent = now
        got = dvdplayer.set_volume(level)
        if final:
            self.volume_level = got

    def on_wheel(self, step: int) -> None:
        if not self.mouse_used() or not self.pages:
            return
        page = self.pages[-1]
        page.key(self, fake_key("Down" if step > 0 else "Up"), "down" if step > 0 else "up")
        self.redraw()

    def open_app(self, kind: str) -> None:
        if kind == "airplay":
            self.open(AirPlayPage())
        elif kind == "moonlight":
            self.open(MoonlightPage())
        elif kind == "dvd":
            self.open(DvdPage())
        elif kind == "iplay":
            self.open_now_playing()
        elif kind == "stats":
            self.open_stats()
        elif kind == "update":
            self.check_for_updates()
        elif kind == "settings":
            self.show_settings()
        elif kind == "power":
            self.show_power()

    # -- music over AirPlay ------------------------------------------------

    def song_key(self) -> tuple | None:
        s = self.music.song
        return None if s is None else (s.title, s.artist, s.album)

    def watch_music(self) -> None:
        changed = self.music.poll()
        if not self.airplay_live:
            if self.music.song is not None:
                self.music.clear()
                self.pages = [pg for pg in self.pages if not (pg.kind == "iplay" and getattr(pg, "auto", False))]
            return
        s = self.music.song
        if (changed and s is not None and (s.title or s.artist) and not self.airplay_window and not self.pages
                and self.song_key() != self.iplay_closed):
            log(f"Now playing: {s.title} \u2014 {s.artist}")
            self.open_now_playing(auto=True)

    def open_now_playing(self, auto: bool = False) -> None:
        self.volume_level = 0.6 if self.demo else dvdplayer.read_volume()
        self.open(NowPlayingPage(auto))

    def media(self, sel: int) -> desktop.Media:
        s = self.music.song
        if s is None or not (s.title or s.artist):
            name = self.cfg["display"]["name"]
            return desktop.Media("Not playing", f"Play music on an iPhone, iPad or Mac, and choose \u201c{name}\u201d "
                                 "for AirPlay.", playing=False, volume=self.volume_level, controls=False, selected=sel)
        path, stamp = self.music.cover()
        return desktop.Media(s.title, s.artist, s.album, path, stamp, s.playing, round(self.music.position()),
                             s.length, self.volume_level, self.demo or self.music.remote() is not None, sel)

    def media_command(self, cmd: str) -> None:
        """Ask the phone to play/pause, skip or go back (DACP)."""
        if self.demo:
            if cmd == "playpause":
                self.music.toggled()
            self.flash(f"(demo) {cmd}")
            return
        remote = self.music.remote()
        if remote is None:
            self.flash("Use the device that's playing")
            return
        if cmd == "playpause":
            self.music.toggled()

        def done(result: object) -> None:
            ok, why = result if isinstance(result, tuple) else (False, "no answer")
            if not ok:
                log(f"Now Playing: {cmd} didn't reach the device: {why}")
                self.flash("The device didn't answer")
        self.background(lambda: nowplaying.send(cmd, remote), done)

    # -- statistics --------------------------------------------------------

    def open_stats(self) -> None:
        self.open(StatsPage())
        self.refresh_stats()

    def refresh_stats(self) -> None:
        self.stats_at = time.monotonic()
        if self.demo:
            self.stats_rows = [("Model", "iMac (21.5-inch, Mid 2011)"), ("Processor", "Intel Core i5-2400S (4 threads)"),
                               ("Memory", "8 GB \u00b7 5.2 GB free"), ("Graphics", "AMD Radeon HD 6750M"),
                               ("Storage", "212 GB free of 500 GB"),
                               ("Temperatures", "Processor 48 \u00b0C \u00b7 Graphics 55 \u00b0C \u00b7 Drive 38 \u00b0C"),
                               ("Fans", self.fan_speeds() or ""), ("Network", self.network_summary()),
                               ("System", "Debian 13, trixie \u00b7 Linux 6.12"), ("Running for", "3 hours, 12 minutes"),
                               (f"{self.product} version", self.version)]
            return
        args = (self.product, self.version, self.network_summary(), self.fan_speeds())

        def got(rows: object) -> None:
            if isinstance(rows, list):
                self.stats_rows = rows
        self.background(lambda: stats.info(*args), got)

    def run_speed_test(self) -> None:
        if self.speed_running:
            return
        if self.demo:
            self.speed = stats.result_text({"down": 84.2, "up": 11.6, "ping": 18})
            return
        self.speed_running, self.speed = True, "Starting\u2026"

        def progress(text: str) -> None:
            self.speed = text             # from the test's thread: one assignment, safe

        def test() -> tuple[str, object]:
            try:
                return "ok", stats.speed_test(progress)
            except Exception as e:  # noqa: BLE001  (say so on screen)
                return "error", f"{type(e).__name__}: {e}"

        def done(result: object) -> None:
            self.speed_running = False
            kind, value = result if isinstance(result, tuple) else ("error", "no answer")
            if kind == "ok" and isinstance(value, dict):
                self.speed = stats.result_text(value)
                log(f"Speed test: {self.speed}")
            else:
                self.speed = "Couldn't test: check the network"
                log(f"Speed test failed: {value}")
        self.background(test, done)

    # -- scheduled updates -------------------------------------------------

    def scheduled_text(self) -> str:
        if not self.scheduled:
            return ""
        when = datetime.datetime.fromtimestamp(self.scheduled[0])
        return f"Scheduled {format_clock(when, self.cfg['display'].get('clock', '12h'))}"

    def schedule_update(self, new: str, when: datetime.datetime) -> None:
        self.pages = []
        self.scheduled = (when.timestamp(), new)
        if not self.demo:
            try:
                schedule_file().write_text(f"{when.timestamp():.0f} {new}\n")
            except OSError as e:
                log(f"Couldn't save the scheduled update: {e}")
        log(f"Update to {new} scheduled for {when:%Y-%m-%d %H:%M}")
        self.flash(f"{self.product} {new} will install at {format_clock(when, self.cfg['display'].get('clock', '12h'))}", 4)

    def cancel_schedule(self) -> None:
        self.scheduled = None
        if not self.demo:
            schedule_file().unlink(missing_ok=True)

    def schedule_menu(self, new: str) -> None:
        now = datetime.datetime.now()
        clock = self.cfg["display"].get("clock", "12h")
        tonight = next_time_at(2, now)
        hour = now.replace(second=0, microsecond=0) + datetime.timedelta(hours=1)
        self.open_in("update", Choice("schedule", "Schedule the update",
                                      [f"{self.product} {new} installs at the time you choose, while the iMac is on. "
                                       "The screen restarts by itself once nothing is showing."],
                                      [(f"Tonight at {format_clock(tonight, clock)}", lambda: self.schedule_update(new, tonight)),
                                       (f"In an hour ({format_clock(hour, clock)})", lambda: self.schedule_update(new, hour)),
                                       ("Cancel", None)], icon="rescreen"))

    def open_in(self, app: str, page: Page) -> Page:
        """Open a page as part of an app (its window title in the iDisplay style)."""
        page.app = app  # type: ignore[attr-defined]
        self.open(page)
        return page

    def redraw(self) -> None:
        if self.airplay_window:
            if self.last_drawn != "black":
                self.painter.black()
                self.last_drawn = "black"
            return
        v = self.view()
        key = repr(v)
        if key == self.last_drawn:
            return
        try:
            self.painter.draw(v)
        except Exception:
            if self.painter.art is None:
                raise
            log("Drawing with Pillow failed; drawing a plain screen instead:\n" + traceback.format_exc())
            self.painter.art = None
            self.painter.small.clear()
            self.painter.big.clear()
            self.painter.draw(v)
        self.last_drawn = key

    # -- AirPlay -----------------------------------------------------------

    def uxplay_command(self) -> list[str]:
        if self.uxplay_audio is None:
            self.uxplay_audio = uxplay_audio_options(STATE_DIR)
            log("UxPlay's audio options: " + (" ".join(self.uxplay_audio) or "none (an older UxPlay)"))
        cmd = uxplay_cmd(self.cfg, self.W, self.H) + self.uxplay_audio
        # Its output goes to a file, where C programs keep it back in big pieces; line by line,
        # Now Playing sees a new song straight away.
        return (["stdbuf", "-oL", "-eL"] + cmd) if shutil.which("stdbuf") else cmd

    def restart_uxplay(self, why: str) -> None:
        log(f"Restarting UxPlay ({why})")
        self.uxplay.stop()
        self.uxplay.proc = None
        self.uxplay_backoff, self.uxplay_next = 2.0, 0.0

    def watch_airplay(self, now: float) -> None:
        """Make the AirPlay picture fill the screen while a device is connected,
        and close it as soon as the device disconnects."""
        live = airplay_connected()
        if live and not self.airplay_live:
            self.airplay_since, self.airplay_noted = now, False
            log("An AirPlay device connected")
        self.airplay_live = live
        win = self.find_airplay_window(now) if (live or self.airplay_window) else 0
        if live:
            self.airplay_lost = 0.0
            if win and win != self.airplay_window:
                log(f"AirPlay picture window: {win:#x}")
            self.airplay_window = win
            if win:
                self.fill_screen(win)
            elif not self.airplay_noted and now - self.airplay_since > 4:
                self.airplay_noted = True
                self.log_windows("No AirPlay picture window found yet (normal while only sound is playing)")
            return
        if not win:
            self.airplay_window, self.airplay_lost = 0, 0.0
            return
        if not self.airplay_lost:
            self.airplay_lost = now
        elif now - self.airplay_lost >= AIRPLAY_GRACE:
            log("The AirPlay device disconnected: closing its picture")
            sh(["xdotool", "windowunmap", str(win)])
            self.restart_uxplay("the device disconnected and its picture was still up")
            self.uxplay.start(self.uxplay_command())
            self.airplay_window, self.airplay_lost = 0, 0.0
            self.fill_tries.clear()
            self.taken_over.clear()
            self.root.focus_force()

    def own_windows(self) -> set[int]:
        own = {self.root.winfo_id()}
        try:
            own.add(int(self.root.wm_frame(), 16))
        except (ValueError, TypeError):
            pass
        return own

    def find_airplay_window(self, now: float = 0.0) -> int:
        """UxPlay's picture window: by its title (the AirPlay name), or else, after a
        couple of seconds, the newest window the window manager knows about that
        isn't ReScreen's own (nothing else opens windows while AirPlay is showing)."""
        if not self.xdotool_ok:
            return 0
        own = self.own_windows()
        rc, out = sh(["xdotool", "search", "--onlyvisible", "--name",
                      airplay_window_pattern(self.cfg["display"]["name"])])
        found = [int(w) for w in out.split() if w.isdigit() and int(w) not in own] if rc == 0 else []
        if found:
            return found[-1]
        if (self.airplay_live and now - self.airplay_since > 2 and not self.session_alive()
                and shutil.which("wmctrl")):
            rc, out = sh(["wmctrl", "-l"])
            others = [w for w, _ in parse_wmctrl_list(out) if w not in own] if rc == 0 else []
            if others:
                if others[-1] not in self.fill_tries and others[-1] not in self.taken_over:
                    log(f"Found the AirPlay picture by elimination: window {others[-1]:#x}")
                return others[-1]
        return 0

    def window_geometry(self, win: int) -> tuple[int, int, int, int] | None:
        rc, out = sh(["xdotool", "getwindowgeometry", "--shell", str(win)])
        return parse_geometry(out) if rc == 0 else None

    def fill_screen(self, win: int) -> None:
        """UxPlay asks the window manager for full screen, but if that doesn't take,
        its window stays the size of the picture. Make it cover the screen (see
        fill_commands); the picture keeps its shape, centred, with black bars."""
        geo = self.window_geometry(win)
        if geo is None or geo == (0, 0, self.W, self.H):
            return
        tries = self.fill_tries.get(win, 0) + 1
        self.fill_tries[win] = tries
        if tries == 1:
            log(f"AirPlay picture window is {geo[2]}x{geo[3]} at {geo[0]},{geo[1]}: making it full screen")
        cmds, take = fill_commands(win, self.W, self.H, tries, win in self.taken_over,
                                   have_wmctrl=shutil.which("wmctrl") is not None)
        if take:
            self.log_windows(f"The window manager kept the AirPlay picture at {geo[2]}x{geo[3]}: "
                             "taking the window over")
            self.taken_over.add(win)
        for cmd in cmds:
            rc, _ = sh(cmd, timeout=3)
            if rc != 0:
                log(f"  {' '.join(cmd[:2])} failed ({rc})")
        if take:
            log(f"  AirPlay picture window is now {self.window_geometry(win)}")

    def log_windows(self, why: str) -> None:
        """Write what the window manager and X know about the windows on screen to the
        log, once per connection, so a picture that won't fill the screen can be explained."""
        log(why)
        rc, out = sh(["wmctrl", "-m"])
        log("  window manager: " + (" / ".join(out.split("\n")[:2]).strip() if rc == 0 else "none answering"))
        rc, out = sh(["wmctrl", "-l", "-G"])
        for line in out.splitlines()[:12] if rc == 0 else []:
            log("  managed: " + line)
        rc, out = sh(["xdotool", "search", "--onlyvisible", "--name", "."])
        for w in out.split()[:12] if rc == 0 else []:
            name = sh(["xdotool", "getwindowname", w])[1].strip()
            log(f"  visible: {int(w):#x} {name!r} {self.window_geometry(int(w))}")

    # -- DVDs ----------------------------------------------------------------

    def dvd_enabled(self) -> bool:
        return self.drive is not None and self.cfg["dvd"].getboolean("enabled")

    def fan_speeds(self) -> str | None:
        """The fans' speeds for the settings page (read at most every few seconds): "" when an Apple computer's
        fans can't be found, None on other computers."""
        if self.demo:
            return "CPU 940 \u00b7 Drive 1100 \u00b7 DVD 1200 rpm"
        now = time.monotonic()
        if now - self.fans_read[0] > 3:
            if self.apple is None:
                self.apple = fans.is_apple()
            text = fans.fan_speeds()
            self.fans_read = (now, text if text or self.apple else None)
        return self.fans_read[1]

    def show_fans(self) -> None:
        """Settings -> Fan speeds: what the fan service is doing, the temperatures and each fan."""
        if self.demo:
            lines = ["ReScreen is keeping the hard drive fan quiet (1100 rpm).", "",
                     "Temperatures: drive 38 \u00b0C, processor 45 \u00b0C, graphics chip 60 \u00b0C",
                     "Fan 1 (ODD): 1200 rpm", "Fan 2 (HDD): 1100 rpm, controlled by ReScreen", "Fan 3 (CPU): 940 rpm"]
        else:
            smc = fans.find_smc()
            lines = [fans.describe_status(fans.read_status()), ""]
            lines += fans.status(smc, sensors=False).splitlines()
            if smc is None:
                lines += ["", "If this stays, the fan log helps: /var/log/rescreen-fans.log"]
        self.open(message("Fans", lines, icon="settings"))

    def dvd_info(self) -> DvdInfo | None:
        if not self.dvd_enabled():
            return None
        assert self.drive is not None
        state = "playing" if self.session_kind == "dvd" and self.session_alive() else self.disc
        return DvdInfo(dvdplayer.drive_label(self.drive, self.drives.model), state, self.disc_title,
                       self.cfg["dvd"].getboolean("auto_play"))

    def watch_drive(self) -> None:
        drive, state, title = self.drives.snapshot()
        if drive != self.drive:
            if drive is not None and self.drive is None and self.disc_seen:
                self.activity()
            self.drive = drive
        inserted = state == "disc" and self.disc != "disc" and self.disc_seen
        if state != self.disc:
            log(f"DVD drive: {state}" + (f" ({title})" if title else ""))
        if state in ("none", "open"):
            self.dvd_done = False
        self.disc, self.disc_title = state, title
        self.disc_seen = self.disc_seen or drive is not None
        if inserted:
            self.activity()
            if (self.dvd_enabled() and self.cfg["dvd"].getboolean("auto_play") and not self.dvd_done
                    and not self.session_alive() and not self.airplay_live and not self.pages):
                self.play_dvd()

    def play_dvd(self) -> None:
        if not self.dvd_enabled():
            self.flash("There's no DVD drive")
            return
        assert self.drive is not None
        if self.session_alive():
            self.flash("Playing a DVD" if self.session_kind == "dvd" else "Close Moonlight first")
            return
        if self.disc == "audio":
            self.open(message("That's a music CD", ["ReScreen plays DVD films. Press E or \u23cf to take "
                                                    "the CD out."], icon="dvd"))
            return
        if self.disc == "busy":
            self.flash("Reading the disc\u2026")
            return
        if self.disc != "disc" and not self.demo:
            self.flash("Put a DVD in first")
            return
        log(f"Playing the DVD in {self.drive.device}")
        self.start_session("dvd", None, [sys.executable, str(LIB_DIR / "dvdplayer.py"),
                                          "--device", self.drive.device], log_name="dvd")

    # -- updates ------------------------------------------------------------

    def check_for_updates(self) -> None:
        """Settings -> Check for updates: ask GitHub for the newest release, and offer to install it."""
        already = update_status()
        if already:
            self.open_in("update", message("Already updating", [already.replace("ReScreen", self.product) + "."],
                                           icon="rescreen"))
            return
        page = self.open_in("update", Busy("Checking for updates\u2026",
                                           [f"Asking GitHub for the newest version of {self.product}."],
                                           icon="rescreen"))
        repo = self.cfg["updates"].get("repository", "").strip() or update.DEFAULT_REPO

        def ask() -> tuple[str, str]:
            if self.demo:
                time.sleep(0.6)
                return ("ok", "v9.9")
            try:
                return ("ok", update.latest_release(repo))
            except update.UpdateError as e:
                return ("error", str(e))
            except Exception as e:  # noqa: BLE001  (anything at all: say so on screen)
                return ("error", f"{type(e).__name__}: {e}")
        self.background(ask, lambda result: self.update_checked(page, result))

    def update_checked(self, page: Page, result: object) -> None:
        self.close(page)
        kind, value = result if isinstance(result, tuple) else ("error", "no answer")
        if kind != "ok":
            log(f"Couldn't check for updates: {value}")
            self.open_in("update", message("Couldn't check for updates",
                                           ["The iMac couldn't reach GitHub, where new versions come from. Check its "
                                            "network connection, then try again.", f"Details: {value}"],
                                           icon="rescreen"))
            return
        if not update.is_newer(value, self.version):
            log(f"Checked for updates: {self.version} is the newest ({value})")
            if self.scheduled:
                self.cancel_schedule()                 # nothing left to install
            self.open_in("update", message(f"{self.product} is up to date",
                                           [f"This iMac has version {self.version}, the newest."], icon="rescreen"))
            return
        new = update.norm(value)
        log(f"Checked for updates: {new} is available")
        lines = [f"This iMac has version {self.version}.",
                 "Installing takes 10 to 20 minutes. Then the screen restarts by itself, once nothing is "
                 "showing. Your settings are kept."]
        choices: list[tuple[str, Callable | None]] = [("Update now", lambda: self.install_update(new))]
        if self.scheduled:
            lines.append(f"{self.scheduled_text()}.")
            choices.append(("Cancel the scheduled update", lambda: (self.cancel_schedule(), self.close(chosen))))
        else:
            choices.append(("Schedule the update\u2026", lambda: (self.close(chosen), self.schedule_menu(new))))
        choices.append(("Not now", None))
        chosen = self.open_in("update", Choice("update", f"{self.product} {new} is available", lines, choices,
                                               icon="rescreen"))

    def install_update(self, new: str) -> None:
        self.pages = []
        if self.demo:
            self.flash(f"(demo) installing {new}")
            return
        rc, _, err = sh_full(UPDATE_NOW, timeout=20)
        if rc != 0:
            log(f"Couldn't start the update: exit {rc} {err.strip()}")
            self.open(message("Couldn't start the update",
                              ["Try again after the next restart. Or, on the text screen (Control-Option-fn-F2), "
                               "type: sudo python3 /usr/local/lib/rescreen/update.py --now",
                               f"Details: {err.strip() or f'exit {rc}'}"], icon="rescreen"))
            return
        log(f"Installing {new}, as asked in the settings")
        self.cancel_schedule()
        self.flash(f"Updating {self.product} to {new}\u2026", 4)

    def eject(self) -> None:
        if self.drive is None:
            log("Eject: there's no DVD drive")
            self.flash("There's no DVD drive")
            return
        device = self.drive.device
        log(f"Ejecting the disc in {device}")
        if self.session_kind == "dvd" and self.session_alive():
            assert self.session is not None
            self.session.stop()                # waits until the player has let go of the drive
        self.flash("Ejecting\u2026", 2)
        if not self.demo:
            self.background(lambda: dvdplayer.eject(device), self.ejected)

    def ejected(self, result: object) -> None:
        ok, why = result if isinstance(result, tuple) else (False, "no answer")
        if ok:
            log("The disc was ejected" + (f" ({why})" if why else ""))
            return
        log(f"Couldn't eject the disc: {why}")
        self.stuck_disc("home.log")

    def stuck_disc(self, details: str) -> None:
        self.open(message("Couldn't eject the disc", [
            "The drive didn't let go of it. Wait a few seconds and press E again.",
            "If it stays in: restart the iMac and hold down the mouse or trackpad button as it starts. "
            "The disc comes out.",
            f"Details: ~/.local/state/rescreen/{details}"], icon="dvd"))

    def dvd_ended(self, rc: int | None, ran: float) -> None:
        if rc == dvdplayer.EXIT_DONE:
            self.dvd_done = True
        elif rc == dvdplayer.EXIT_EJECTED:
            pass
        elif rc == dvdplayer.EXIT_STUCK:
            self.stuck_disc("dvd.log")             # E during the film; the player tried every way
        elif rc == dvdplayer.EXIT_MUSIC_CD:
            self.open(message("That's a music CD", ["ReScreen plays DVD films."], icon="dvd"))
        elif rc == dvdplayer.EXIT_CANT_PLAY:
            self.dvd_done = True
            lines = ["The disc may be scratched or dirty, or not a DVD film."]
            if not dvdplayer.have_libdvdcss():
                lines.append("Most films are copy-protected and need libdvdcss, which isn't installed. "
                             "Run the installer again with an internet connection.")
            else:
                lines.append("A DVD from another region of the world may not play in this drive.")
            lines.append("Details: ~/.local/state/rescreen/dvd.log")
            self.open(message("Couldn't play this disc", lines, icon="dvd"))
        elif rc is not None and rc < 0:
            pass                                   # stopped by ReScreen itself (eject key)
        else:
            self.dvd_done = True
            self.open(message("The DVD player stopped", [f"It ended unexpectedly (exit {rc}).",
                                                          "Details: ~/.local/state/rescreen/dvd.log"], icon="dvd"))

    # -- screen power ------------------------------------------------------

    def activity(self) -> None:
        self.last_activity = time.monotonic()
        if self.blanked:
            self.blanked = False
            if not self.demo:
                sh(["xset", "dpms", "force", "on"])
            log("Screen on")

    def blank(self) -> None:
        self.blanked = True
        if not self.demo:
            sh(["xset", "dpms", "force", "off"])
        log("Screen off (idle)")

    # -- pages -------------------------------------------------------------

    def open(self, page: Page) -> None:
        self.pages.append(page)
        if isinstance(page, WifiPage):
            page.start(self)

    def close(self, page: Page) -> None:
        if page in self.pages:
            self.pages.remove(page)

    def background(self, fn: Callable[[], object], done: Callable[[object], None]) -> None:
        """Run fn in a thread, then done(result) back on the screen's thread."""
        box: list = []
        t = threading.Thread(target=lambda: box.append(fn()), daemon=True)
        t.start()
        self.jobs.append((t, box, done))
        if len(self.jobs) == 1:
            self.root.after(150, self.check_jobs)

    def check_jobs(self) -> None:
        still = []
        for t, box, done in self.jobs:
            if t.is_alive():
                still.append((t, box, done))
                continue
            try:
                done(box[0] if box else None)
            except Exception:
                log("Error:\n" + traceback.format_exc())
        self.jobs = still
        if still:
            self.root.after(150, self.check_jobs)
        self.redraw()

    def network_summary(self) -> str:
        if not self.links:
            return "This iMac isn't connected to a network yet."
        wifi = next((lk for lk in self.links if lk.kind == "wifi"), None)
        if wifi and self.scanner.ssid:
            return f"Connected to \u201c{self.scanner.ssid}\u201d over Wi-Fi."
        if wifi:
            return "Connected over Wi-Fi."
        return "Connected with a cable."

    def finish_setup(self, page: Page) -> None:
        self.close(page)
        if not self.demo:
            try:
                SETUP_DONE.parent.mkdir(parents=True, exist_ok=True)
                SETUP_DONE.write_text(time.strftime("%Y-%m-%d %H:%M:%S\n"))
            except OSError as e:
                log(f"Could not save that setup is done: {e}")

    def show_settings(self) -> None:
        self.open(SettingsPage())

    def airplay_code(self) -> None:
        """Settings -> AirPlay code: make one up, type your own, or turn it off."""
        pin = self.cfg["airplay"].get("pin", "").strip()
        current = pin if re.fullmatch(r"\d{4}", pin) else ""

        def use(code: str) -> None:
            self.close(page)
            if self.save("airplay", "pin", code):
                self.flash(f"AirPlay code {code}" if code else "AirPlay code off")

        def type_one() -> None:
            self.close(page)
            self.open(TextPage("Type an AirPlay code", ["Any four digits. Devices type it the first time they connect."],
                               current, use, icon="airplay", max_len=4, chars="0123456789",
                               valid=lambda t: re.fullmatch(r"\d{4}", t) is not None))
        choices: list[tuple[str, Callable | None]] = [
            ("Make up a new code", lambda: use(f"{random.SystemRandom().randrange(10000):04d}")),
            ("Type your own code\u2026", type_one)]
        if current:
            choices.append(("Turn the code off", lambda: use("")))
        choices.append(("Cancel", None))
        page = Choice("pin", "AirPlay code",
                      [f"The code now: {current}." if current else "There's no code now: anyone nearby can connect.",
                       "With a code, devices must type it the first time they connect."], choices, icon="airplay")
        self.open(page)

    def rename(self, then: Callable[[], None] | None = None) -> None:
        def done(name: str) -> None:
            if self.save("display", "name", name[:63]) and then:
                then()
        self.open(TextPage("Name this display", ["Macs, iPhones and iPads show this name in Screen Mirroring."],
                           self.cfg["display"]["name"], done, icon="airplay"))

    def open_wifi(self, then: Callable[[], None] | None = None) -> None:
        self.open(WifiPage(then))

    def join_wifi(self, net: WifiNet, password: str, page: WifiPage) -> None:
        busy = Busy(f"Joining \u201c{net.ssid}\u201d\u2026", icon="wifi")
        self.open(busy)

        def done(result) -> None:
            ok, why = result
            self.close(busy)
            if ok:
                self.close(page)
                self.flash(f"Connected to \u201c{net.ssid}\u201d")
                self.scanner.ssid = net.ssid
                if page.then:
                    page.then()
            else:
                self.open(message(f"Couldn't join \u201c{net.ssid}\u201d", [why], icon="wifi"))
        if self.demo:
            self.root.after(800, lambda: done((True, "")))
            return
        self.background(lambda: wifi_join(net, password), done)

    def change_setting(self, item: str, step: int) -> None:
        change = cycle_setting(self.cfg, item, step)
        if change:
            self.save(*change)

    def save(self, section: str, key: str, value: str) -> bool:
        if not self.demo:
            try:
                save_setting(CONF_PATH, section, key, value)
            except OSError as e:
                self.open(message("Couldn't save the setting",
                                  [f"{CONF_PATH}: {e.strerror or e}.",
                                   "Run the installer again to fix the file's permissions."]))
                return False
        self.cfg.set(section, key, value)
        log(f"Setting {section}.{key} = {value!r}")
        if section == "display" and key == "sleep_after_minutes":
            self.sleep_after = max(0.0, self.cfg["display"].getfloat("sleep_after_minutes", fallback=10.0)) * 60
        if (section, key) in (("display", "name"), ("airplay", "pin"), ("airplay", "low_latency")):
            self.uxplay_restart = True
        if (section, key) == ("display", "style"):
            self.flash(f"Style: {self.product}")
        return True

    # -- keys --------------------------------------------------------------

    def on_key(self, event) -> None:
        was_blank = self.blanked
        self.activity()
        self.pointer(False)             # typing hides the mouse pointer...
        self.dock_hover = None          # ...and shows the keys' choice in the dock again
        if was_blank:
            return                      # the first key only wakes the screen
        self.handle_key(event)

    def handle_key(self, event) -> None:
        self.splash_until = 0.0         # a key ends the loading screen
        if self.pages:
            self.pages[-1].key(self, event, nav_action(event.keysym))
        elif not (self.style == "idisplay" and self.desk_key(event.keysym)):
            self.standby_key(standby_action(event.keysym))
        self.redraw()

    def standby_key(self, action: str) -> None:
        if action in ("brightness+", "brightness-"):
            self.brightness(action[-1])
        elif action in ("volume+", "volume-", "mute"):
            self.volume({"volume+": "+", "volume-": "-", "mute": "mute"}[action])
        elif action.startswith("host:"):
            self.host_key(int(action[5:]))
        elif action == "moonlight":
            self.open_moonlight()
        elif action == "dvd":
            self.play_dvd()
        elif action == "select":
            if self.dvd_enabled() and self.disc == "disc":
                self.play_dvd()
            else:
                self.show_settings()
        elif action == "settings":
            self.show_settings()
        elif action == "power":
            self.show_power()
        elif action == "eject":
            self.eject()

    def flash(self, text: str, seconds: float = 2.5, level: float | None = None) -> None:
        self.toast, self.toast_level, self.toast_until = text, level, time.monotonic() + seconds

    def brightness(self, sign: str) -> float | None:
        """One step brighter (+) or darker (-). Returns the new level, 0 to 1, if it worked."""
        if self.demo:
            self.flash("Brightness", level=0.7)
            return 0.7
        rc, _ = sh(["brightnessctl", "-q", "set", f"10%{sign}"])
        rc2, out = sh(["brightnessctl", "-m"])
        pct = parse_brightness(out) if rc == 0 and rc2 == 0 else ""
        if pct.endswith("%") and pct[:-1].isdigit():
            self.flash("Brightness", level=int(pct[:-1]) / 100)
            return int(pct[:-1]) / 100
        self.flash("Brightness can't be changed on this iMac")
        return None

    # -- the brightness keys, whatever is showing (hotkeys.py) ----------------

    def start_hotkeys(self) -> None:
        try:
            self.hotkeys = subprocess.Popen([sys.executable, str(Path(__file__).resolve().parent / "hotkeys.py")],
                                            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        except OSError as e:
            log(f"Brightness keys: couldn't start hotkeys.py: {e}")
            return
        out = self.hotkeys.stdout

        def read() -> None:
            for line in out:
                self.hotkey_queue.put(line.strip())
            self.hotkey_queue.put("ended")
        threading.Thread(target=read, daemon=True).start()
        self.root.after(100, self.poll_hotkeys)

    def poll_hotkeys(self) -> None:
        while True:
            try:
                what = self.hotkey_queue.get_nowait()
            except queue.Empty:
                break
            if what in ("brightness+", "brightness-"):
                self.hotkey(what)
            elif what == "ready":
                log("Brightness keys: they work whatever is showing")
            elif what == "ended":
                log("Brightness keys: hotkeys.py stopped; they work on the standby screen only")
                return
        self.root.after(100, self.poll_hotkeys)

    def hotkey(self, what: str) -> None:
        was_blank = self.blanked
        self.activity()
        if was_blank:
            self.redraw()
            return                      # the first key only wakes the screen
        level = self.brightness(what[-1])
        if level is not None and self.showing_something():
            self.show_overlay("Brightness", level)
        self.redraw()

    def showing_something(self) -> bool:
        """Is a film, Moonlight or an AirPlay picture covering the standby screen? (Not music alone:
        then the screen shows Now Playing.)"""
        return (self.session_alive() or bool(self.airplay_window)
                or (self.airplay_live and self.music.song is None))

    def show_overlay(self, text: str, level: float) -> None:
        try:
            if self.overlay is None:
                self.overlay = Overlay(self.root, self.W, self.H, self.fonts["medium"])
            self.overlay.show(text, level)
        except Exception as e:  # noqa: BLE001  (an indicator isn't worth stopping for)
            log(f"Couldn't show the {text.lower()} indicator: {e}")

    def volume(self, step: str) -> None:
        if self.demo:
            self.volume_level = 0.4
            self.flash("Volume", level=0.4)
            return
        text, level = dvdplayer.change_volume(step)
        self.volume_level = level
        self.flash("Volume" if level is not None else text, level=level)

    def system(self, cmd: list[str]) -> None:
        if self.demo:
            self.pages = []
            self.flash("(demo) " + " ".join(cmd[2:]))
            return
        self.shutdown_children()
        rc, _ = sh(cmd, timeout=20)
        if rc != 0:
            self.pages = [message("That didn't work", [f"`{' '.join(cmd)}` failed (exit {rc})."])]
            self.redraw()

    # -- power and macOS ---------------------------------------------------

    def show_power(self) -> None:
        choices: list[tuple[str, Callable | None]] = [("Turn Off", lambda: self.power("poweroff")),
                                                      ("Restart", lambda: self.power("reboot"))]
        shortcuts = {"p": 0, "r": 1}
        if self.macos_mode in ("grub", "option"):
            shortcuts["o"] = len(choices)
            choices.append(("Restart into macOS\u2026", self.ask_macos))
        choices.append(("Cancel", None))
        self.open(Choice("power", "Power", [], choices, icon="power", shortcuts=shortcuts))

    def power(self, verb: str) -> None:
        self.pages = [Busy("Turning off\u2026" if verb == "poweroff" else "Restarting\u2026", icon="power")]
        self.redraw()
        self.root.after(300, lambda: self.system(["sudo", "-n", "/usr/bin/systemctl", verb]))

    def ask_macos(self) -> None:
        if self.macos_mode == "grub":
            lines = ["The iMac restarts into macOS High Sierra.", "To come back to ReScreen, restart it again."]
        else:
            lines = ["Hold the Option key from the moment the screen goes dark until the disks appear, "
                     "then pick your macOS disk.", "To come back to ReScreen, restart it again."]
        self.open(Choice("macos", "Restart into macOS?", lines,
                         [("Restart into macOS", self.restart_into_macos), ("Cancel", None)], icon="power"))

    def restart_into_macos(self) -> None:
        self.pages = [Busy("Restarting into macOS\u2026", icon="power")]
        self.redraw()

        def go() -> None:
            if self.macos_mode == "grub" and not self.demo:
                rc, _ = sh(["sudo", "-n", "/usr/sbin/grub-reboot", MACOS_GRUB_ENTRY], timeout=20)
                if rc != 0:
                    self.pages = [message("Couldn't set up the restart",
                                          ["grub-reboot failed. Restart and hold the Option key to pick macOS "
                                           "instead."])]
                    self.redraw()
                    return
            self.system(["sudo", "-n", "/usr/bin/systemctl", "reboot"])
        self.root.after(300, go)

    # -- Moonlight and the DVD player --------------------------------------

    def start_session(self, kind: str, host: Host | None, cmd: list[str], log_name: str = "moonlight") -> bool:
        if self.demo:
            self.flash(f"(demo) {kind} {host.name if host else ''}")
            return False
        child = Child(log_name)
        if not child.start(cmd):
            self.open(message("That didn't start", [f"See ~/.local/state/rescreen/{log_name}.log on the iMac."]))
            return False
        self.session, self.session_kind, self.session_host = child, kind, host
        return True

    def host_key(self, n: int) -> None:
        if n > len(self.hosts):
            return
        host = self.hosts[n - 1]
        if self.session_alive():
            self.flash("Something is already showing")
            return
        self.suppressed.discard(host.name)
        if host.name in self.paired:
            self.start_stream(host)
        else:
            pin = f"{random.SystemRandom().randrange(10000):04d}"
            if self.start_session("pair", host, moonlight_pair_cmd(host, pin)) or self.demo:
                self.open(PairPage(host, pin))

    def cancel_pairing(self) -> None:
        if self.session_kind == "pair" and self.session_alive():
            self.session_kind = "cancelled"
            assert self.session is not None
            self.session.stop()
        self.pages = [pg for pg in self.pages if pg.kind != "pair"]

    def start_stream(self, host: Host) -> None:
        log(f"Showing {host.name} ({host.address})")
        self.start_session("stream", host, moonlight_stream_cmd(self.cfg, host, self.W, self.H))

    def open_moonlight(self) -> None:
        if not self.scanner.moonlight_ok:
            self.flash("Moonlight isn't installed")
        elif self.session_alive():
            self.flash("Something is already showing")
        else:
            self.start_session("app", None, MOONLIGHT)

    def session_ended(self) -> None:
        assert self.session is not None and self.session.proc is not None
        rc = self.session.proc.returncode
        ran = time.monotonic() - self.session.started
        kind, host = self.session_kind, self.session_host
        self.session, self.session_kind, self.session_host = None, "", None
        log(f"{'DVD player' if kind == 'dvd' else 'Moonlight ' + kind} ended (exit {rc}, {ran:.0f}s)")
        if kind == "dvd":
            self.dvd_ended(rc, ran)
        elif kind == "pair" and host:
            self.pages = [pg for pg in self.pages if pg.kind != "pair"]
            if rc == 0:
                self.paired.add(host.name)
                self.start_stream(host)
            else:
                self.open(message("Pairing didn't finish",
                                  [f"Check that you typed the code in Sunshine on {host.name}, then press its "
                                   "number to try again."], icon="pair"))
        elif kind == "stream" and host:
            self.suppressed.add(host.name)
            if rc != 0 and ran < 15:
                self.paired.discard(host.name)
                self.open(message(f"Couldn't show {host.name}",
                                  ["Moonlight couldn't connect. If this iMac was removed in Sunshine, "
                                   "press the computer's number to pair again.",
                                   "Details: ~/.local/state/rescreen/moonlight.log"], icon="moonlight"))

    # -- exit --------------------------------------------------------------

    def shutdown_children(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.uxplay.stop()
        if self.hotkeys is not None and self.hotkeys.poll() is None:
            self.hotkeys.terminate()

    def quit(self) -> None:
        self.shutdown_children()
        self.root.destroy()


def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    import tkinter as tk
    root = tk.Tk(className="rescreen")
    # Not the AirPlay name: UxPlay finds its own picture window by that name to make
    # it full screen, and would find this window instead.
    root.title("ReScreen")
    app = App(root, cfg, demo=DEMO)
    log(f"ReScreen started on a {app.W}x{app.H} screen")
    try:
        root.mainloop()
    finally:
        app.shutdown_children()
    return 0


if __name__ == "__main__":
    sys.exit(main())
