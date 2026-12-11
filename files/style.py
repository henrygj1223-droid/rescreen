#!/usr/bin/env python3
"""Keep the boot screen in step with Settings -> Style.

ReScreen's own style boots with Debian's "spinner" theme. The iDisplay style boots with "idisplay":
the iDisplay picture with a loading circle below it. Changing the boot theme rebuilds the initial
RAM disk, which takes about a minute and needs root, so this runs as a service:
rescreen-style.path starts rescreen-style.service whenever /etc/rescreen.conf changes, and this
does nothing unless the style and the boot theme differ. The installer runs it with --no-initramfs
(it rebuilds the RAM disk itself afterwards).
"""

from __future__ import annotations

import argparse
import configparser
import fcntl
import shutil
import subprocess
import sys
import time
from pathlib import Path

CONF = Path("/etc/rescreen.conf")
THEMES_DIR = Path("/usr/share/plymouth/themes")
THEMES = {"rescreen": "spinner", "idisplay": "idisplay"}
LOG = Path("/var/log/rescreen-style.log")
LOCK = Path("/run/rescreen-style.lock")


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def wanted(conf: Path = CONF) -> str:
    """The boot theme for the style in the settings."""
    cfg = configparser.ConfigParser()
    try:
        cfg.read(conf, encoding="utf-8")
    except (OSError, configparser.Error):
        pass
    style = cfg.get("display", "style", fallback="rescreen").strip().lower()
    return THEMES.get(style, THEMES["rescreen"])


def current(run=subprocess.run) -> str:
    try:
        return run(["plymouth-set-default-theme"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def sync(conf: Path, initramfs: bool, run=subprocess.run, themes: Path = THEMES_DIR) -> int:
    for _ in range(3):              # the style may change again while the RAM disk is rebuilt
        theme, now = wanted(conf), current(run)
        if theme == now:
            return 0
        if not (themes / theme / f"{theme}.plymouth").exists():
            log(f"The boot theme {theme!r} isn't installed; keeping {now!r}")
            return 0
        cmd = ["plymouth-set-default-theme"] + (["-R"] if initramfs else []) + [theme]
        log(f"Boot screen: {now or '?'} -> {theme}")
        try:
            r = run(cmd, capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as e:
            log(f"  failed: {e}")
            return 1
        if r.returncode != 0:
            log(f"  failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}")
            return 1
        if not initramfs:
            return 0
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-initramfs", action="store_true", help="set the theme only (the installer rebuilds later)")
    ap.add_argument("--conf", type=Path, default=CONF)
    a = ap.parse_args(argv)
    if not shutil.which("plymouth-set-default-theme"):
        return 0
    try:
        held = open(LOCK, "w")
        fcntl.flock(held, fcntl.LOCK_EX)          # one at a time
    except OSError:
        held = None
    try:
        return sync(a.conf, not a.no_initramfs)
    finally:
        if held is not None:
            held.close()


if __name__ == "__main__":
    sys.exit(main())
