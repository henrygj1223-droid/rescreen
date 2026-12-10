#!/usr/bin/env python3
"""ReScreen's fan control: keeps the iMac's hard drive fan quiet.

The iMac's SMC (its System Management Controller, a chip of its own) runs the three fans by itself,
from its own temperature sensors. On a 2011 iMac the hard drive fan follows a sensor that belongs
to the original hard drive. When the drive has been replaced, by an SSD for example, that sensor is
gone and the SMC runs the fan flat out, at about 6,300 rpm, all the time.

This service reads the drive's own temperature instead (the kernel's drivetemp module asks the
drive) and sets the hard drive fan from it:

- 45 °C or cooler: the fan's minimum, the speed Apple chose for it (about 1,100 rpm).
- 45 to 55 °C: faster and faster, up to the fan's maximum.
- The fan also speeds up when the processor passes 75 °C or the graphics chip 72 °C.
- At 58 °C for the drive, 92 °C for the processor or 86 °C for the graphics chip, the fan goes back
  to the SMC's own control. ReScreen takes it again once that has cooled by 5 °C.

The fan also goes back to the SMC when a temperature can't be read any more, when the Fans setting
is "The iMac's own", and whenever this service stops: on its own, through systemd's
`ExecStopPost=fans.py --release` (which runs after a crash too), and through systemd's watchdog if
it ever hangs. The processor and DVD drive fans always stay under the SMC's own control: their
sensors work, and the SMC keeps them slow while the iMac is cool.

Every 30 minutes the log (/var/log/rescreen-fans.log) notes the temperatures and all fans' speeds.
`fans.py --status` shows them now.
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import os
import re
import signal
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path

SMC = Path("/sys/devices/platform/applesmc.768")
HWMON = Path("/sys/class/hwmon")
CONF = Path(os.environ.get("RESCREEN_CONF", "/etc/rescreen.conf"))
LOG = Path("/var/log/rescreen-fans.log")
LOG_MAX = 512 * 1024

CHECK_SECONDS = 3
SUMMARY_SECONDS = 30 * 60
WAIT_SECONDS = 60           # at startup, for the drivers to appear

# °C: (quiet up to, full speed at, back to the SMC at), for each kind of temperature.
LIMITS = {"drive": (45, 55, 58), "cpu": (75, 88, 92), "gpu": (72, 82, 86)}
COOL_AGAIN = 5              # °C under the limit before ReScreen takes the fan again
STEP_DOWN = 150             # rpm: slows down by at most this much per check; speeds up at once
MISSES = 3                  # checks in a row without a reading before a temperature counts as lost
PLAUSIBLE = (1.0, 120.0)    # °C: anything else is a broken reading

SOURCES = {"drivetemp": "drive", "nvme": "drive", "coretemp": "cpu", "k10temp": "cpu",
           "radeon": "gpu", "amdgpu": "gpu", "nouveau": "gpu"}
NAMES = {"drive": "drive", "cpu": "processor", "gpu": "graphics chip"}
FAN_NAMES = {"cpu": "CPU", "hdd": "Drive", "odd": "DVD"}
APPLE_WORDS = {"auto", "automatic", "apple", "imac", "off", "no", "smc"}


def log(msg: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    with contextlib.suppress(OSError):
        if LOG.exists() and LOG.stat().st_size > LOG_MAX:
            LOG.replace(LOG.with_name(LOG.name + ".old"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def notify(state: str) -> None:
    """Tell systemd how we're doing (READY=1, WATCHDOG=1), when it's listening."""
    addr = os.environ.get("NOTIFY_SOCKET", "")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    with contextlib.suppress(OSError), socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.connect(addr)
        s.sendall(state.encode())


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip().strip("\0").strip()
    except OSError:
        return None


def read_int(path: Path) -> int | None:
    text = read_text(path)
    try:
        return int(text) if text is not None else None
    except ValueError:
        return None


def is_quiet(mode: str) -> bool:
    """The [fans] mode setting: anything but the iMac's own control means quiet."""
    return mode.strip().lower() not in APPLE_WORDS


def quiet_setting(conf: Path = CONF) -> bool:
    cp = configparser.ConfigParser(interpolation=None)
    with contextlib.suppress(configparser.Error, OSError, UnicodeDecodeError):
        cp.read(conf, encoding="utf-8")
    return is_quiet(cp.get("fans", "mode", fallback="quiet"))


# ---------------------------------------------------------------------------
# The hardware

def find_smc(smc: Path = SMC, hwmon: Path = HWMON) -> Path | None:
    """The folder with the SMC's fan files (fan1_input...), or None on other computers."""
    if (smc / "fan1_input").exists():
        return smc
    with contextlib.suppress(OSError):
        for d in sorted(hwmon.glob("hwmon*")):
            if read_text(d / "name") == "applesmc":
                for c in (d, d / "device"):
                    if (c / "fan1_input").exists():
                        return c
    return None


@dataclass
class Fan:
    n: int
    label: str
    min: int | None
    max: int | None

    @property
    def kind(self) -> str:
        label = self.label.lower()
        if re.search(r"hdd|hard", label):
            return "hdd"
        if re.search(r"odd|optical", label):
            return "odd"
        return "cpu" if "cpu" in label else label

    def file(self, smc: Path, what: str) -> Path:
        return smc / f"fan{self.n}_{what}"


def find_fans(smc: Path) -> list[Fan]:
    fans = []
    for p in smc.glob("fan*_input"):
        m = re.fullmatch(r"fan(\d+)_input", p.name)
        if m:
            n = int(m.group(1))
            fans.append(Fan(n, read_text(smc / f"fan{n}_label") or f"Fan {n}",
                            read_int(smc / f"fan{n}_min"), read_int(smc / f"fan{n}_max")))
    return sorted(fans, key=lambda f: f.n)


def fan_speeds(smc: Path | None = None) -> str:
    """For the settings page, e.g. "CPU 940 · Drive 1100 · DVD 1200 rpm"; "" without Apple fans."""
    smc = smc or find_smc()
    if smc is None:
        return ""
    parts = []
    for f in find_fans(smc):
        rpm = read_int(f.file(smc, "input"))
        parts.append(f"{FAN_NAMES.get(f.kind, f.label)} {rpm if rpm is not None else '?'}")
    return " · ".join(parts) + " rpm" if parts else ""


def read_temps(hwmon: Path = HWMON) -> dict[str, float]:
    """The hottest working reading of each kind: drive, cpu and gpu (°C)."""
    out: dict[str, float] = {}
    with contextlib.suppress(OSError):
        for d in hwmon.glob("hwmon*"):
            kind = SOURCES.get(read_text(d / "name") or "")
            if kind is None:
                continue
            for t in d.glob("temp*_input"):
                v = read_int(t)
                if v is not None and PLAUSIBLE[0] <= v / 1000 <= PLAUSIBLE[1]:
                    out[kind] = max(out.get(kind, v / 1000), v / 1000)
    return out


def smc_temps(smc: Path) -> list[tuple[str, float]]:
    """The SMC's own sensors, by their SMC key (TC0P, TG0D...), for the log."""
    out = []
    for p in smc.glob("temp*_input"):
        m = re.fullmatch(r"temp(\d+)_input", p.name)
        v = read_int(p)
        if m and v is not None:
            out.append((int(m.group(1)), read_text(smc / f"temp{m.group(1)}_label") or "?", v / 1000))
    return [(label, v) for _, label, v in sorted(out)]


def release_all(smc: Path) -> int:
    """Hand every fan back to the SMC's own control. Returns how many were ReScreen's."""
    n = 0
    for p in smc.glob("fan*_manual"):
        with contextlib.suppress(OSError):
            if read_int(p):
                n += 1
            p.write_text("0")
    return n


class FanWriter:
    """Puts one fan under ReScreen's control at a given speed, or gives it back."""

    def __init__(self, smc: Path, fan: Fan):
        self.smc, self.fan = smc, fan
        self.manual = False
        self.written: int | None = None

    def set(self, rpm: int | None) -> None:
        if rpm is None:
            if self.manual:
                self.fan.file(self.smc, "manual").write_text("0")
                self.manual, self.written = False, None
            return
        if rpm != self.written:
            self.fan.file(self.smc, "output").write_text(str(rpm))
            self.written = rpm
        if not self.manual:
            self.fan.file(self.smc, "manual").write_text("1")
            self.fan.file(self.smc, "output").write_text(str(rpm))   # again, in case the SMC moved it
            self.manual = True


# ---------------------------------------------------------------------------
# The decisions

def level(kind: str, temp: float) -> float:
    """0 at the quiet temperature or below, 1 at full speed."""
    quiet, full, _ = LIMITS[kind]
    return max(0.0, min(1.0, (temp - quiet) / (full - quiet)))


class Controller:
    """Decides the hard drive fan's speed from the temperatures. No files: easy to test."""

    def __init__(self, low: int, high: int, watch: set[str]):
        self.low, self.high = low, high
        self.watch = set(watch)            # the kinds read at startup; losing one gives the fan back
        self.last: dict[str, float] = {}
        self.misses = dict.fromkeys(self.watch, 0)
        self.rpm: int | None = None        # None: the SMC's own control
        self.hot = False

    def decide(self, temps: dict[str, float], quiet: bool = True) -> tuple[int | None, str]:
        """(rpm, why), or (None, why) to give the fan back to the SMC."""
        for k in self.watch:
            if k in temps:
                self.last[k], self.misses[k] = temps[k], 0
            else:
                self.misses[k] += 1
        if not quiet:
            return self.give_back("the Fans setting is “The iMac's own”")
        lost = sorted(k for k in self.watch if self.misses[k] >= MISSES or k not in self.last)
        if lost:
            return self.give_back(f"the {NAMES[lost[0]]}'s temperature can't be read")
        now = {k: self.last[k] for k in self.watch}
        margin = COOL_AGAIN if self.hot else 0
        for k in sorted(now):
            if now[k] >= LIMITS[k][2] - margin:
                self.hot = True
                return self.give_back(f"the {NAMES[k]} is at {now[k]:.0f} °C")
        self.hot = False
        want = round(self.low + max(level(k, t) for k, t in now.items()) * (self.high - self.low))
        if self.rpm is not None and want < self.rpm:
            want = max(want, self.rpm - STEP_DOWN)
        self.rpm = max(self.low, min(self.high, want))
        return self.rpm, describe_temps(now)

    def give_back(self, why: str) -> tuple[None, str]:
        self.rpm = None
        return None, why


def describe_temps(temps: dict[str, float]) -> str:
    return ", ".join(f"{NAMES[k]} {temps[k]:.0f} °C" for k in ("drive", "cpu", "gpu") if k in temps)


def status(smc: Path | None, hwmon: Path = HWMON, sensors: bool = True) -> str:
    lines = [f"Temperatures: {describe_temps(read_temps(hwmon)) or 'none found'}"]
    if smc is None:
        return "\n".join(lines + ["No Apple fan controller (applesmc) on this computer."])
    for f in find_fans(smc):
        who = "ReScreen" if read_int(f.file(smc, "manual")) else "the iMac"
        lines.append(f"Fan {f.n} ({f.label}): {read_int(f.file(smc, 'input'))} rpm, "
                     f"{f.min}-{f.max} rpm, controlled by {who}")
    found = smc_temps(smc) if sensors else []
    if found:
        lines.append("SMC sensors: " + ", ".join(f"{k} {v:.0f}" for k, v in found))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The service

def run(smc_path: Path = SMC, hwmon: Path = HWMON, conf: Path = CONF, *, sleep=time.sleep,
        clock=time.monotonic, checks: int | None = None) -> int:
    """Watch and steer until stopped. `checks` limits the loop, for tests."""
    notify("READY=1")       # now: a service of Type=notify that ends before saying so counts as failed
    deadline = clock() + WAIT_SECONDS
    while True:
        smc, temps = find_smc(smc_path, hwmon), read_temps(hwmon)
        if (smc is not None and "drive" in temps) or clock() >= deadline:
            break
        notify("WATCHDOG=1")
        sleep(2)
    if smc is None:
        log("No Apple fan controller (applesmc) found, so there's nothing to do.")
        return 0
    release_all(smc)
    fans = find_fans(smc)
    log("Fans: " + "; ".join(f"{f.n} {f.label} {f.min}-{f.max} rpm" for f in fans))
    log(f"Temperatures: {describe_temps(temps) or 'none found'}")
    sensors = smc_temps(smc)
    if sensors:
        log("SMC sensors: " + ", ".join(f"{k} {v:.0f}" for k, v in sensors))
    fan = next((f for f in fans if f.kind == "hdd"), None)
    if fan is None:
        log("There's no hard drive fan, so the iMac keeps control of all its fans.")
        return 0
    if not (fan.min and fan.max and 0 < fan.min < fan.max <= 10000):
        log(f"The hard drive fan's speed range ({fan.min}-{fan.max}) looks wrong, so the iMac keeps control.")
        return 0
    if "drive" not in temps:
        log("The drive doesn't report its temperature, so the iMac keeps control of its fan.")
        return 0

    ctl = Controller(fan.min, fan.max, set(temps))
    writer = FanWriter(smc, fan)
    owner, last_why, next_summary, n = None, "", clock(), 0
    try:
        while checks is None or n < checks:
            n += 1
            rpm, why = ctl.decide(read_temps(hwmon), quiet_setting(conf))
            try:
                writer.set(rpm)
            except OSError as e:
                log(f"Couldn't set the hard drive fan ({e.strerror or e}); the iMac keeps control.")
                return 1
            now_owner = "ReScreen" if rpm is not None else "the iMac"
            if now_owner != owner or (rpm is None and why != last_why):
                log(f"Hard drive fan: {rpm} rpm, ReScreen's control ({why})" if rpm is not None
                    else f"Hard drive fan: the iMac's own control, because {why}")
                owner, last_why = now_owner, why
            if clock() >= next_summary:
                log(status(smc, hwmon, sensors=False).replace("\n", "; "))
                next_summary = clock() + SUMMARY_SECONDS
            notify("WATCHDOG=1")
            if checks is None or n < checks:
                sleep(CHECK_SECONDS)
    finally:
        release_all(smc)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Keep the iMac's hard drive fan quiet.")
    ap.add_argument("--release", action="store_true", help="give every fan back to the iMac's own control")
    ap.add_argument("--status", action="store_true", help="show the temperatures and fan speeds")
    args = ap.parse_args(argv)
    if args.status:
        print(status(find_smc()))
        return 0
    if args.release:
        smc = find_smc()
        if smc is not None and release_all(smc):
            log("Stopped; the fans are the iMac's own again.")
        return 0

    def stop(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    return run()


if __name__ == "__main__":
    sys.exit(main())
