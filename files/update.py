#!/usr/bin/env python3
"""ReScreen's automatic updater.

rescreen-update.timer runs this as root once a day. It asks GitHub for the newest
ReScreen release. If that's newer than the installed version, it waits until
nothing is showing, installs it with the release's own install.sh, and restarts
the screen. Only releases are installed, never unfinished work on the main branch.

Turn it off on the iMac (Settings -> Automatic updates), or with
    automatic = no
under [updates] in /etc/rescreen.conf.

By hand:
    sudo python3 /usr/local/lib/rescreen/update.py --check   # is there an update?
    sudo python3 /usr/local/lib/rescreen/update.py --now     # install it now, even if
                                                              # automatic updates are off

Settings -> Check for updates on the iMac starts rescreen-update-now.service, which runs
this with --asked: install now, then restart the screen once nothing is showing.
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

LIB = Path("/usr/local/lib/rescreen")
CONF = Path("/etc/rescreen.conf")
VERSION_FILE = LIB / "version"
STATUS = Path("/run/rescreen-update")            # shown on the standby screen
LOCK = Path("/run/rescreen-update.lock")         # held while installing: one update at a time
LOG = Path("/var/log/rescreen-update.log")
WORK = Path("/var/cache/rescreen-update")
DEFAULT_REPO = "henrygj1223-droid/rescreen"
AIRPLAY_PORT = 7000
USER_AGENT = "ReScreen-updater"

WAIT_TO_INSTALL = 4 * 3600      # how long to wait for a free screen before installing
WAIT_TO_RESTART = 12 * 3600     # ...and before restarting the screen afterwards
CHECK_EVERY = 60


class UpdateError(Exception):
    pass


def log(msg: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    with contextlib.suppress(OSError):
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


# ---------------------------------------------------------------------------
# Versions

def norm(version: str) -> str:
    """'v2.1', 'V2.1 ' and '2.1' are the same version."""
    return version.strip().lstrip("vV")


def installed_version(path: Path = VERSION_FILE) -> str:
    try:
        return norm(path.read_text(encoding="utf-8")) or "unknown"
    except OSError:
        return "unknown"


def is_newer(latest: str, installed: str) -> bool:
    """Anything other than the installed version counts as newer: the latest release is
    by definition the one to have. (Numbers are compared when both are numbers, so an
    install made from newer, unreleased code isn't replaced by an older release.)"""
    a, b = norm(latest), norm(installed)
    if not a or a == b:
        return False
    try:
        return tuple(int(x) for x in a.split(".")) > tuple(int(x) for x in b.split("."))
    except ValueError:
        return True


def load_settings(path: Path = CONF) -> tuple[bool, str]:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_dict({"updates": {"automatic": "yes", "repository": DEFAULT_REPO}})
    with contextlib.suppress(configparser.Error):
        cp.read(path, encoding="utf-8")
    try:
        automatic = cp.getboolean("updates", "automatic")
    except ValueError:
        automatic = True
    repo = cp.get("updates", "repository").strip() or DEFAULT_REPO
    return automatic, repo


# ---------------------------------------------------------------------------
# GitHub

def fetch(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise UpdateError(f"{url}: HTTP {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"{url}: {getattr(e, 'reason', e)}") from e


def parse_release(data: bytes) -> str:
    try:
        tag = json.loads(data)["tag_name"]
    except (ValueError, KeyError, TypeError) as e:
        raise UpdateError("GitHub's answer didn't name a release") from e
    if not isinstance(tag, str) or not tag.strip() or "/" in tag or ".." in tag:
        raise UpdateError(f"Unexpected release name {tag!r}")
    return tag.strip()


def latest_release(repo: str) -> str:
    return parse_release(fetch(f"https://api.github.com/repos/{repo}/releases/latest"))


def source_dir(root: Path) -> Path:
    """The folder inside an unpacked release that holds install.sh and files/home.py."""
    for d in [root, *sorted(p for p in root.iterdir() if p.is_dir())]:
        if (d / "install.sh").is_file() and (d / "files" / "home.py").is_file():
            return d
    raise UpdateError("The download doesn't contain ReScreen's install.sh")


def download(repo: str, tag: str, work: Path) -> Path:
    data = fetch(f"https://github.com/{repo}/archive/refs/tags/{tag}.tar.gz", timeout=300)
    archive = work / "release.tar.gz"
    archive.write_bytes(data)
    out = work / "src"
    out.mkdir()
    try:
        with tarfile.open(archive) as tf:
            tf.extractall(out, filter="data")
    except (tarfile.TarError, OSError) as e:
        raise UpdateError(f"Couldn't unpack the download: {e}") from e
    return source_dir(out)


# ---------------------------------------------------------------------------
# Is the screen in use?

def run(cmd: list[str], timeout: float = 10) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def screen_busy() -> str:
    """What's using the screen right now, or "" if nothing is."""
    rc, out = run(["ss", "-Htn", "state", "established", f"( sport = :{AIRPLAY_PORT} )"])
    if rc == 0 and out.strip():
        return "AirPlay"
    if run(["pgrep", "-f", "dvdplayer.py"])[0] == 0:
        return "a DVD"
    if run(["pgrep", "-f", "com.moonlight_stream.Moonlight"])[0] == 0:
        return "Moonlight"
    return ""


def wait_until_free(limit: float, busy=screen_busy, sleep=time.sleep, clock=time.monotonic) -> bool:
    end = clock() + limit
    said = ""
    while True:
        what = busy()
        if not what:
            return True
        if what != said:
            log(f"Waiting: {what} is showing")
            said = what
        if clock() >= end:
            return False
        sleep(CHECK_EVERY)


# ---------------------------------------------------------------------------

@contextlib.contextmanager
def status(text: str):
    set_status(text)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            STATUS.unlink()


def set_status(text: str) -> None:
    with contextlib.suppress(OSError):
        STATUS.write_text(text + "\n", encoding="utf-8")
        STATUS.chmod(0o644)


def lock(path: Path | None = None):
    """An open, locked file while this is the only update installing; None if another one is.

    The nightly update and one asked for in the settings could otherwise run at the same time.
    The lock goes when the file is closed, or when this program ends."""
    f = open(path or LOCK, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def install(src: Path) -> bool:
    log(f"Installing from {src} (its output is in /var/log/rescreen-install.log)")
    try:
        r = subprocess.run(["bash", str(src / "install.sh")], cwd=src, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3 * 3600)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"The installer didn't run: {e}")
        return False
    if r.returncode != 0:
        log(f"The installer stopped with an error (exit {r.returncode}); see /var/log/rescreen-install.log")
        return False
    return True


def restart_screen() -> None:
    log("Restarting the screen with the new version")
    run(["systemctl", "restart", "getty@tty1"], timeout=60)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install the newest ReScreen release from GitHub.")
    ap.add_argument("--check", action="store_true", help="only say whether there's an update (exit 10 if so)")
    ap.add_argument("--now", action="store_true",
                    help="install now: don't wait for the screen to be free, even if automatic updates are off")
    ap.add_argument("--asked", action="store_true",
                    help="asked for in the settings: install now, even if automatic updates are off, "
                         "and restart the screen once nothing is showing")
    a = ap.parse_args(argv)

    automatic, repo = load_settings()
    if not (automatic or a.check or a.now or a.asked):
        log("Automatic updates are off (Settings, or [updates] in /etc/rescreen.conf)")
        return 0
    installed = installed_version()
    try:
        tag = latest_release(repo)
    except UpdateError as e:
        log(f"Couldn't check for updates: {e}")
        return 1
    if not is_newer(tag, installed):
        log(f"ReScreen {installed} is up to date (newest release: {tag})")
        return 0
    log(f"Update available: ReScreen {installed} -> {norm(tag)}")
    if a.check:
        return 10
    if os.geteuid() != 0:
        print("Run this as root: sudo python3 " + __file__, file=sys.stderr)
        return 2
    held = lock()
    if held is None:
        log("Another update is already being installed")
        return 0
    if a.asked:
        log("Asked for in the settings")

    with status(f"Updating ReScreen to {norm(tag)} in the background"):
        if not (a.now or a.asked) and not wait_until_free(WAIT_TO_INSTALL):
            log("The screen stayed busy; trying again next time")
            return 0
        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as t:
            try:
                src = download(repo, tag, Path(t))
            except UpdateError as e:
                log(f"Couldn't download the update: {e}")
                return 1
            if not install(src):
                return 1
        # Record the release itself, so a release whose VERSION file wasn't bumped
        # doesn't get installed again every day.
        with contextlib.suppress(OSError):
            VERSION_FILE.write_text(norm(tag) + "\n", encoding="utf-8")
        log(f"Installed ReScreen {norm(tag)}")
        set_status("ReScreen restarts to finish updating when nothing is showing")
        if not a.now and not wait_until_free(WAIT_TO_RESTART):
            log("The screen stayed busy; the new version starts at the next restart")
            return 0
    restart_screen()
    return 0


if __name__ == "__main__":
    sys.exit(main())
