#!/usr/bin/env python3
"""ReScreen DVD player: plays the disc in the iMac's SuperDrive, or in a USB DVD
drive, full screen. home.py starts it when a DVD goes in (or on D / Play).

It uses VLC (libvlc, through python3-vlc), because VLC shows a DVD's own menus.
Copy-protected DVDs (most films) also need libdvdcss; install.sh sets it up.

Keys work on a keyboard and on the Apple Remote (the hid_appleir driver):

  In the DVD's menu   arrows, or + - and the back/forward buttons   move
                      Enter, Play/Pause or the centre button        choose
                      MENU or Esc                                   leave the DVD
  During the film     Play/Pause, space, centre button              pause / play
                      + - (keyboard: up/down)                       volume
                      back/forward buttons                          previous / next chapter
                      keyboard left/right                           10 seconds back / forward
                      MENU or M                                     the DVD's menu
                      Esc or Q                                      stop
                      Eject (keyboard) or E                         stop and eject the disc

Exit codes: 0 stopped or finished, 2 disc ejected or taken out,
3 couldn't play the disc, 4 it's a music CD, 1 anything else.

    python3 dvdplayer.py [--device /dev/sr0]

The drive, disc and volume helpers here are also used by home.py, so this file
must import without VLC or Tk installed.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Drives and discs (Linux <linux/cdrom.h>)

CDROMEJECT = 0x5309
CDROM_LOCKDOOR = 0x5329
CDROM_DRIVE_STATUS = 0x5326
CDROM_DISC_STATUS = 0x5327
CDSL_CURRENT = 0x7FFFFFFF
CDS_NO_INFO, CDS_NO_DISC, CDS_TRAY_OPEN, CDS_DRIVE_NOT_READY, CDS_DISC_OK = 0, 1, 2, 3, 4
CDS_AUDIO, CDS_MIXED = 100, 105

EXIT_DONE, EXIT_ERROR, EXIT_EJECTED, EXIT_CANT_PLAY, EXIT_MUSIC_CD, EXIT_STUCK = 0, 1, 2, 3, 4, 5
# EXIT_STUCK: E was pressed during the film, but the disc didn't come out


@dataclass(frozen=True)
class Drive:
    device: str     # /dev/sr0
    usb: bool       # plugged in over USB (otherwise built in)
    model: str


def find_drives(sys_block: Path = Path("/sys/block")) -> list[Drive]:
    """Optical drives the kernel knows about, built-in ones first."""
    drives = []
    for path in sorted(sys_block.glob("sr[0-9]*")):
        try:
            model = " ".join((path / "device" / "model").read_text().split())
        except OSError:
            model = ""
        usb = "/usb" in os.path.realpath(path)
        drives.append(Drive(f"/dev/{path.name}", usb, model))
    return sorted(drives, key=lambda d: d.usb)


def parse_mac_model(product: str) -> tuple[str, int, int] | None:
    """'iMac12,1' -> ('iMac', 12, 1)."""
    m = re.fullmatch(r"\s*([A-Za-z]+)(\d+),(\d+)\s*", product or "")
    return (m.group(1), int(m.group(2)), int(m.group(3))) if m else None


def mac_model() -> str:
    try:
        return Path("/sys/class/dmi/id/product_name").read_text().strip()
    except OSError:
        return ""


def has_builtin_superdrive(product: str) -> bool:
    """iMacs up to the 2011 models (iMac12,1 and iMac12,2) have a slot-loading
    SuperDrive; from the late-2012 iMac13,1 on they have none."""
    m = parse_mac_model(product)
    return m is not None and m[0] == "iMac" and m[1] <= 12


def drive_label(drive: Drive, product: str) -> str:
    if drive.usb:
        return "USB DVD drive"
    return "Built-in SuperDrive" if has_builtin_superdrive(product) else "DVD drive"


def disc_kind(drive_status: int, disc_status: int | None) -> str:
    """What is in the drive: none, open, busy (spinning up), audio (a music CD) or disc."""
    if drive_status == CDS_NO_DISC:
        return "none"
    if drive_status == CDS_TRAY_OPEN:
        return "open"
    if drive_status == CDS_DRIVE_NOT_READY:
        return "busy"
    if drive_status != CDS_DISC_OK:
        return "unknown"
    if disc_status in (CDS_AUDIO, CDS_MIXED):
        return "audio"
    if disc_status == CDS_NO_DISC:
        return "none"
    return "disc"


def disc_state(device: str) -> str:
    """disc_kind() for a real drive, or 'unknown' if it can't be read (no permission)."""
    try:
        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return "unknown"
    try:
        drive = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)
        disc = fcntl.ioctl(fd, CDROM_DISC_STATUS, 0) if drive == CDS_DISC_OK else None
        return disc_kind(drive, disc)
    except OSError:
        return "unknown"
    finally:
        os.close(fd)


def pretty_label(label: str) -> str:
    """A disc's volume label, made readable: 'THE_BIG_FILM_WS' -> 'The Big Film Ws'."""
    text = " ".join(label.replace("_", " ").split())
    if not text or text.upper() in ("DVD VIDEO", "DVD", "DVDVOLUME", "VIDEO TS", "CDROM"):
        return ""
    return text.title() if text.isupper() else text


def disc_label(device: str) -> str:
    try:
        r = subprocess.run(["blkid", "-o", "value", "-s", "LABEL", device],
                           capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return ""
    return pretty_label(r.stdout.strip()) if r.returncode == 0 else ""


def drive_status(device: str) -> int | None:
    """The drive's CDS_ state, or None if it can't be asked."""
    try:
        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        return fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)
    except OSError:
        return None
    finally:
        os.close(fd)


def came_out(device: str, seconds: float = 4.0, sleep=time.sleep, status=drive_status) -> bool | None:
    """After an eject: True once the drive has no disc (or an open tray), False if the disc is
    still in after `seconds`, None if the drive can't say."""
    steps = int(seconds / 0.5)
    for i in range(steps + 1):
        s = status(device)
        if s is None:
            return None
        if s in (CDS_NO_DISC, CDS_TRAY_OPEN):
            return True
        if i < steps:
            sleep(0.5)
    return False


def eject(device: str, tries: int = 8, wait: float = 0.5, sleep=time.sleep,
          status=drive_status) -> tuple[bool, str]:
    """Eject the disc. Returns (ejected, how, or what went wrong).

    The kernel refuses (EBUSY) while another program still has the drive open, for
    example a DVD player that is closing, so that is retried for a few seconds.

    A drive can also accept the command and keep the disc, so each way is checked: the
    disc must really be out. If it isn't, util-linux's eject sends the drive's own SCSI
    commands (eject -s), then tries every way it knows (plain eject)."""
    problems: list[str] = []
    asked = False
    for attempt in range(tries):
        try:
            fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as e:
            problems.append(f"open: {e.strerror}")
            break
        err = None
        try:
            with contextlib.suppress(OSError):
                fcntl.ioctl(fd, CDROM_LOCKDOOR, 0)          # unlocked, in case a player locked it
            fcntl.ioctl(fd, CDROMEJECT, 0)
            asked = True
        except OSError as e:
            err = e
        finally:
            os.close(fd)
        if asked:
            out = came_out(device, sleep=sleep, status=status)
            if out is not False:
                return True, f"after {attempt} retries" if attempt else ""
            problems.append("CDROMEJECT: the drive said yes, but the disc stayed in")
            break
        if err.errno != errno.EBUSY:
            problems.append(f"CDROMEJECT: {err.strerror}")
            break
        if attempt == tries - 1:
            problems.append("CDROMEJECT: the drive stayed busy")
        else:
            sleep(wait)
    for cmd in (["eject", "-s", device], ["eject", device]):
        name = " ".join(cmd[:-1])
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as e:
            problems.append(f"{name}: {e}")
            continue
        if r.returncode != 0:
            problems.append(f"{name}: " + ((r.stderr or r.stdout).strip() or f"exit {r.returncode}"))
            continue
        if came_out(device, sleep=sleep, status=status) is not False:
            return True, f"with {name}"
        problems.append(f"{name}: the disc stayed in")
    return False, "; ".join(problems)


def have_libdvdcss() -> bool:
    import ctypes.util
    return ctypes.util.find_library("dvdcss") is not None


# ---------------------------------------------------------------------------
# System volume (PipeWire's wpctl, or ALSA's amixer)

SINK = "@DEFAULT_AUDIO_SINK@"


def parse_wpctl_volume(text: str) -> tuple[int, bool] | None:
    """`wpctl get-volume` prints 'Volume: 0.40' or 'Volume: 0.40 [MUTED]'."""
    m = re.search(r"Volume:\s*([0-9.]+)(\s*\[MUTED\])?", text or "")
    if not m:
        return None
    try:
        return round(float(m.group(1)) * 100), bool(m.group(2))
    except ValueError:
        return None


def parse_amixer_volume(text: str) -> tuple[int, bool] | None:
    """amixer prints lines like '  Front Left: Playback 40 [62%] [-12.00dB] [on]'."""
    m = re.search(r"\[(\d+)%\](?:.*?\[(on|off)\])?", text or "")
    return (int(m.group(1)), m.group(2) == "off") if m else None


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def read_volume() -> float | None:
    """The speakers' volume, 0 to 1 (None when muted or unknown)."""
    parsed = None
    if shutil.which("wpctl"):
        rc, out = _run(["wpctl", "get-volume", SINK])
        parsed = parse_wpctl_volume(out) if rc == 0 else None
    elif shutil.which("amixer"):
        rc, out = _run(["amixer", "get", "Master"])
        parsed = parse_amixer_volume(out) if rc == 0 else None
    return None if parsed is None or parsed[1] else parsed[0] / 100


def set_volume(level: float) -> float | None:
    """Set the speakers' volume, 0 to 1 (Now Playing's slider). Returns the level it's at afterwards."""
    pct = max(0, min(100, round(level * 100)))
    if shutil.which("wpctl"):
        _run(["wpctl", "set-mute", SINK, "0"])
        _run(["wpctl", "set-volume", SINK, f"{pct}%"])
    elif shutil.which("amixer"):
        _run(["amixer", "set", "Master", f"{pct}%", "unmute"])
    else:
        return None
    return read_volume()


def change_volume(step: str) -> tuple[str, float | None]:
    """step is '+', '-' or 'mute' (toggle). Returns text for the screen and the
    level from 0 to 1 (None when muted or unknown)."""
    parsed = None
    if shutil.which("wpctl"):
        if step == "mute":
            _run(["wpctl", "set-mute", SINK, "toggle"])
        else:
            _run(["wpctl", "set-mute", SINK, "0"])
            _run(["wpctl", "set-volume", "-l", "1.0", SINK, f"5%{step}"])
        rc, out = _run(["wpctl", "get-volume", SINK])
        parsed = parse_wpctl_volume(out) if rc == 0 else None
    elif shutil.which("amixer"):
        args = ["toggle"] if step == "mute" else [f"5%{step}", "unmute"]
        rc, out = _run(["amixer", "set", "Master", *args])
        parsed = parse_amixer_volume(out) if rc == 0 else None
    if parsed is None:
        return "Volume can't be changed", None
    pct, muted = parsed
    return ("Muted", None) if muted else (f"Volume {pct}%", pct / 100)


# ---------------------------------------------------------------------------
# Keys

MENU_KEYS = {"XF86MenuKB", "Menu", "m", "M"}
PLAY_KEYS = {"XF86AudioPlay", "XF86AudioPause", "space", "Return", "KP_Enter"}


VOLUME_KEYS = {"XF86AudioRaiseVolume", "XF86AudioLowerVolume"}


def dvd_action(keysym: str, in_menu: bool, from_remote: bool = True) -> str:
    """What a key does in the player. The Apple Remote has no up/down buttons, so in a DVD menu its
    + and - move up and down (as Front Row did). They give the same keys as a keyboard's volume keys,
    which always change the volume: from_remote says which it was."""
    k = keysym
    if k in ("Escape", "q", "Q"):
        return "quit"
    if k in ("XF86Eject", "e", "E"):
        return "eject"
    if k == "XF86AudioMute":
        return "mute"
    if in_menu and not (k in VOLUME_KEYS and not from_remote):
        if k in ("Up", "KP_Up", "XF86AudioRaiseVolume"):
            return "up"
        if k in ("Down", "KP_Down", "XF86AudioLowerVolume"):
            return "down"
        if k in ("Left", "KP_Left", "XF86Back", "XF86AudioPrev"):
            return "left"
        if k in ("Right", "KP_Right", "XF86Forward", "XF86AudioNext"):
            return "right"
        if k in PLAY_KEYS:
            return "activate"
        if k in MENU_KEYS:
            return "quit"
        return ""
    if k in PLAY_KEYS:
        return "pause"
    if k in ("XF86AudioRaiseVolume", "Up", "KP_Up"):
        return "volume+"
    if k in ("XF86AudioLowerVolume", "Down", "KP_Down"):
        return "volume-"
    if k in ("XF86Forward", "XF86AudioNext", "Next"):
        return "next-chapter"
    if k in ("XF86Back", "XF86AudioPrev", "Prior"):
        return "previous-chapter"
    if k in ("Right", "KP_Right"):
        return "forward"
    if k in ("Left", "KP_Left"):
        return "back"
    if k in MENU_KEYS:
        return "menu"
    return ""


# ---------------------------------------------------------------------------
# The player

def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "dvd:", msg, flush=True)


# The Apple Remote's receiver inside the iMac (USB 05ac:8240-8243 or 1440), and the kernel's input event
APPLE_IR = {"8240", "8241", "8242", "8243", "1440"}
INPUT_EVENT = struct.Struct("llHHi")       # struct input_event: time, type, code, value
EV_KEY = 1


def find_remote(sys_input: Path = Path("/sys/class/input")) -> Path | None:
    """The Apple Remote receiver's event device (/dev/input/eventN), if the iMac has one."""
    with contextlib.suppress(OSError):
        for d in sorted(sys_input.glob("event*")):
            ids = d / "device" / "id"
            with contextlib.suppress(OSError):
                if ((ids / "vendor").read_text().strip().lower() == "05ac"
                        and (ids / "product").read_text().strip().lower() in APPLE_IR):
                    return Path("/dev/input") / d.name
    return None


class RemoteWatch:
    """Notes when an Apple Remote button was last pressed, by reading its receiver alongside X: its + and -
    give the same keys as a keyboard's volume keys, and only the receiver tells them apart.
    (The installer's udev rule, 70-rescreen-remote.rules, lets the person at the screen read it.)"""

    def __init__(self, path: Path | None):
        self.path, self.last = path, -1e9
        self.readable = False
        if path is None:
            return
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError as e:
            log(f"Apple Remote receiver {path}: can't read it ({e.strerror}); in DVD menus, the volume keys "
                "move up and down, for the remote")
            return
        self.readable = True
        threading.Thread(target=self.read, args=(fd,), daemon=True).start()

    def read(self, fd: int) -> None:
        size = INPUT_EVENT.size
        while True:
            try:
                data = os.read(fd, size * 32)
            except OSError:
                return
            if not data:
                return
            for i in range(0, len(data) - size + 1, size):
                _, _, kind, _, value = INPUT_EVENT.unpack_from(data, i)
                if kind == EV_KEY and value in (1, 2):      # pressed, or held
                    self.last = time.monotonic()

    def pressed(self, within: float = 0.4) -> bool:
        """A remote button was pressed just now. Without a readable receiver: True if the iMac has one."""
        if not self.readable:
            return self.path is not None
        return time.monotonic() - self.last < within


class Player:
    START_TIMEOUT = 40      # seconds for a disc to start (a cold SuperDrive is slow)

    def __init__(self, root, device: str):
        import tkinter as tk

        import vlc
        self.vlc, self.root, self.device = vlc, root, device
        self.code: int | None = None
        root.configure(bg="black")
        root.attributes("-fullscreen", True)
        self.video = tk.Frame(root, bg="black", highlightthickness=0, borderwidth=0)
        self.video.pack(fill="both", expand=True)
        self.label = tk.Label(root, text="Starting the DVD…", fg="#d0d0d0", bg="black",
                              font=("Inter", -max(18, root.winfo_screenheight() // 40)))
        self.label.place(relx=0.5, rely=0.5, anchor="center")
        root.update_idletasks()

        self.instance = vlc.Instance(["--no-video-title-show", "--quiet"])
        if self.instance is None:
            raise RuntimeError("VLC didn't start (libvlc_new failed)")
        self.player = self.instance.media_player_new()
        self.player.set_media(self.instance.media_new(f"dvd://{device}"))
        self.player.video_set_key_input(False)       # keys come to this window, not VLC's
        self.player.video_set_mouse_input(False)
        self.player.set_xwindow(self.video.winfo_id())

        self.started = time.monotonic()
        self.playing_since = 0.0
        self.in_menu = False
        self.menu_hint_shown = False
        self.paused = False
        self.last_disc_check = 0.0
        self.remote = RemoteWatch(find_remote())

        root.bind("<KeyPress>", self.on_key)
        root.protocol("WM_DELETE_WINDOW", lambda: self.finish(EXIT_DONE, "window closed"))
        root.after(400, root.focus_force)
        self.player.play()
        log(f"playing {device}")
        root.after(250, self.poll)

    # -- on-screen messages (VLC draws them over the film) ------------------

    def osd(self, text: str, ms: int = 1800) -> None:
        M, p = self.vlc.VideoMarqueeOption, self.player
        try:
            p.video_set_marquee_int(M.Enable, 1)
            p.video_set_marquee_int(M.Size, 22)          # in DVD pixels (720 x 480/576)
            p.video_set_marquee_int(M.Color, 0xFFFFFF)
            p.video_set_marquee_int(M.Opacity, 235)
            p.video_set_marquee_int(M.Position, 8)       # bottom centre
            p.video_set_marquee_int(M.Y, 28)
            p.video_set_marquee_int(M.Timeout, ms)
            p.video_set_marquee_string(M.Text, text)
        except Exception:
            pass

    # -- state --------------------------------------------------------------

    def title_is_menu(self) -> bool:
        try:
            title = self.player.get_title()
        except Exception:
            return False
        if title == 0:
            return True
        try:
            titles = list(self.player.get_full_title_descriptions() or [])
            return 0 <= title < len(titles) and bool(titles[title].flags & 1)
        except Exception:
            return False

    def poll(self) -> None:
        if self.code is not None:
            return
        S = self.vlc.State
        state = self.player.get_state()
        now = time.monotonic()
        if state == S.Error:
            self.finish(EXIT_CANT_PLAY, "VLC reported an error")
            return
        if state == S.Ended:
            self.finish(EXIT_DONE, "the disc ended")
            return
        if state in (S.Playing, S.Paused):
            if not self.playing_since:
                self.playing_since = now
                self.label.place_forget()
        elif not self.playing_since and now - self.started > self.START_TIMEOUT:
            self.finish(EXIT_CANT_PLAY, f"still {state} after {self.START_TIMEOUT}s")
            return

        if self.playing_since:
            menu = self.title_is_menu()
            if menu and not self.in_menu and not self.menu_hint_shown:
                self.osd("Arrows (or the remote's + -) choose   ·   MENU leaves the DVD", 4500)
                self.menu_hint_shown = True
            self.in_menu = menu

        if now - self.last_disc_check > 1.0:
            self.last_disc_check = now
            if disc_state(self.device) in ("none", "open"):
                self.finish(EXIT_EJECTED, "the disc was taken out")
                return
        self.root.after(250, self.poll)

    # -- keys ---------------------------------------------------------------

    def on_key(self, event) -> None:
        k = event.keysym
        if self.in_menu and k in VOLUME_KEYS and self.remote.readable:
            # The remote's + or -, or a keyboard's volume key? Give the receiver's own reading a moment.
            self.root.after(80, lambda: self.act(dvd_action(k, True, self.remote.pressed())))
            return
        self.act(dvd_action(k, self.in_menu, self.remote.pressed()))

    def act(self, action: str) -> None:
        if not action or self.code is not None:
            return
        p, N = self.player, self.vlc.NavigateMode
        if action == "quit":
            self.finish(EXIT_DONE, "stopped")
        elif action == "eject":
            self.finish(EXIT_EJECTED, "eject", eject_disc=True)
        elif action in ("up", "down", "left", "right", "activate"):
            p.navigate(getattr(N, action))
        elif action == "pause":
            self.paused = not self.paused
            p.set_pause(1 if self.paused else 0)
            self.osd("Paused" if self.paused else "Playing", 0 if self.paused else 1200)
        elif action in ("volume+", "volume-", "mute"):
            text, level = change_volume({"volume+": "+", "volume-": "-", "mute": "mute"}[action])
            if level is None and text != "Muted":
                text = self.vlc_volume(action)          # the speakers' volume can't be changed: VLC's own
            log(f"{action}: {text}")
            self.osd(text, 1200)
        elif action == "next-chapter":
            p.next_chapter()
            self.osd("Next chapter", 1200)
        elif action == "previous-chapter":
            p.previous_chapter()
            self.osd("Previous chapter", 1200)
        elif action in ("forward", "back"):
            t = p.get_time()
            if t >= 0:
                p.set_time(max(0, t + (10_000 if action == "forward" else -10_000)))
                self.osd("Forward 10 seconds" if action == "forward" else "Back 10 seconds", 900)
        elif action == "menu":
            p.set_title(0)                               # title 0 is the DVD's menu
            self.osd("DVD menu   ·   MENU again leaves the DVD", 2500)
            self.menu_hint_shown = True

    def vlc_volume(self, action: str) -> str:
        p = self.player
        try:
            if action == "mute":
                p.audio_toggle_mute()
                return "Muted" if p.audio_get_mute() else "Sound on"
            v = max(0, min(100, p.audio_get_volume() + (10 if action == "volume+" else -10)))
            p.audio_set_volume(v)
            return f"Volume {v}%"
        except Exception as e:  # noqa: BLE001
            log(f"VLC's volume: {e}")
            return "Volume can't be changed"

    def finish(self, code: int, why: str, eject_disc: bool = False) -> None:
        if self.code is not None:
            return
        self.code = code
        log(f"exit {code}: {why}")
        try:
            self.player.stop()
            self.player.release()
            self.instance.release()
        except Exception:
            pass
        if eject_disc:
            ok, why = eject(self.device)
            log("ejected" + (f" ({why})" if why else "") if ok else f"couldn't eject: {why}")
            if not ok:
                self.code = EXIT_STUCK
        self.root.destroy()


def main() -> int:
    ap = argparse.ArgumentParser(description="ReScreen DVD player")
    ap.add_argument("--device", help="the drive, e.g. /dev/sr0 (default: the first one found)")
    a = ap.parse_args()
    device = a.device or next((d.device for d in find_drives()), "")
    if not device:
        log("no DVD drive found")
        return EXIT_CANT_PLAY
    kind = disc_state(device)
    if kind == "audio":
        log("that's a music CD")
        return EXIT_MUSIC_CD
    if kind in ("none", "open"):
        log("no disc in the drive")
        return EXIT_EJECTED
    if not have_libdvdcss():
        log("libdvdcss isn't installed: copy-protected DVDs won't play")

    # VLC draws from its own threads into this program's window: Xlib must be
    # told before anything else opens the display.
    try:
        import ctypes
        ctypes.CDLL("libX11.so.6").XInitThreads()
    except OSError:
        pass
    import tkinter as tk
    try:
        import vlc  # noqa: F401
    except ImportError:
        log("python3-vlc isn't installed")
        return EXIT_CANT_PLAY
    root = tk.Tk(className="rescreen-dvd")
    root.title("ReScreen DVD")
    try:
        player = Player(root, device)
    except Exception as e:
        log(f"couldn't start VLC: {e}")
        root.destroy()
        return EXIT_CANT_PLAY
    root.mainloop()
    return EXIT_ERROR if player.code is None else player.code


if __name__ == "__main__":
    sys.exit(main())
