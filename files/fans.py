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

When the drive doesn't report its temperature but every disk is solid-state (an SSD, which hardly
warms up), the fan follows the processor and graphics chip instead. A spinning disk without a
thermometer leaves the fan to the SMC.

If the iMac's fan driver (applesmc) or the drive's thermometer (drivetemp) isn't there a minute after
startup, this service asks the kernel to load it, notes what the kernel said in the log, and looks
again every 30 seconds: it never gives up while the computer is an Apple one.

The fan also goes back to the SMC when a temperature can't be read any more, when the Fans setting
is "The iMac's own", and whenever this service stops: on its own, through systemd's
`ExecStopPost=fans.py --release` (which runs after a crash too), and through systemd's watchdog if
it ever hangs. The processor and DVD drive fans always stay under the SMC's own control: their
sensors work, and the SMC keeps them slow while the iMac is cool.

Every 30 minutes the log (/var/log/rescreen-fans.log) notes the temperatures and all fans' speeds.
`fans.py --status` shows them now. /run/rescreen-fans.status says what the service is doing, for
Settings -> Fan speeds.
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SMC = Path("/sys/devices/platform/applesmc.768")
HWMON = Path("/sys/class/hwmon")
CONF = Path(os.environ.get("RESCREEN_CONF", "/etc/rescreen.conf"))
LOG = Path("/var/log/rescreen-fans.log")
LOG_MAX = 512 * 1024
STATUS = Path("/run/rescreen-fans.status")
DMI = Path("/sys/class/dmi/id")
BLOCK = Path("/sys/block")
MODULES = Path("/sys/module")
IOPORTS = Path("/proc/ioports")
SMC_PORTS = (0x300, 0x31F)  # where applesmc talks to the SMC

CHECK_SECONDS = 3
SUMMARY_SECONDS = 30 * 60
WAIT_SECONDS = 60           # at startup, for the drivers to appear
RETRY_SECONDS = 30          # after that, how often it looks again for what's missing
RELOAD_SECONDS = 300        # how often it asks the kernel again for a missing driver
SLOW_LOAD_SECONDS = 20      # a driver that takes longer than this to fail is waiting for hardware that doesn't answer
MODPROBE_SECONDS = 600      # applesmc retries a silent SMC for minutes; modprobe waits for it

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


def set_status(state: str, why: str = "", rpm: int | None = None, advice: str = "",
               kernel: list[str] | None = None) -> None:
    """What the service is doing, for the settings page (which can't read the log or the kernel's messages):
    quiet (ReScreen steers the fan), imac (the iMac's own control), waiting, stopped or none; what to do about
    it, and what the kernel said."""
    data = {"state": state, "why": why, "rpm": rpm, "time": int(time.time())}
    if advice:
        data["advice"] = advice
    if kernel:
        data["kernel"] = kernel
    with contextlib.suppress(OSError):
        STATUS.write_text(json.dumps(data) + "\n")


def read_status(path: Path | None = None) -> dict | None:
    try:
        data = json.loads((path or STATUS).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def describe_status(st: dict | None) -> str:
    """The service's status in words, for the settings page."""
    if st is None:
        return "The fan service isn't running, so the iMac runs its fans by itself."
    state, why, rpm = st.get("state"), st.get("why", ""), st.get("rpm")
    if state == "quiet":
        return f"ReScreen is keeping the hard drive fan quiet ({rpm} rpm)."
    if state == "waiting":
        return f"The iMac runs its fans by itself for now, because {why}. ReScreen keeps trying."
    if state == "imac":
        return f"The iMac runs its fans by itself, because {why}."
    if state == "none":
        return "This computer has no Apple fan controller."
    return "The fan service is stopped, so the iMac runs its fans by itself."


def is_apple(dmi: Path = DMI) -> bool:
    """An Apple computer (so it has an SMC, even while its driver isn't loaded)."""
    words = " ".join(read_text(dmi / f) or "" for f in ("sys_vendor", "board_vendor", "product_name")).lower()
    return "apple" in words or re.search(r"\b(imac|macmini|macbook|macpro)", words) is not None


def solid_state(block: Path = BLOCK) -> bool:
    """Every built-in disk is solid-state: no spinning disk for the hard drive fan to cool."""
    spins = []
    with contextlib.suppress(OSError):
        for d in sorted(block.iterdir()):
            if d.name.startswith("nvme"):
                spins.append(0)
            elif re.fullmatch(r"(sd|hd|vd)[a-z]+", d.name) and read_int(d / "removable") != 1:
                spins.append(read_int(d / "queue" / "rotational"))
    return bool(spins) and all(s == 0 for s in spins)


def load_driver(name: str, fresh: bool = False) -> str:
    """Ask the kernel to load a driver; fresh: unload it first, so it starts again. Returns "" or what went wrong."""
    try:
        if fresh:
            subprocess.run(["modprobe", "-r", name], capture_output=True, text=True, timeout=MODPROBE_SECONDS)
        r = subprocess.run(["modprobe", name], capture_output=True, text=True, timeout=MODPROBE_SECONDS)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return "" if r.returncode == 0 else (r.stderr.strip() or f"exit {r.returncode}")


def port_user(ioports: Path = IOPORTS) -> str:
    """Who holds the SMC's I/O ports, from /proc/ioports (root sees the addresses): "" when nobody does."""
    for line in (read_text(ioports) or "").splitlines():
        m = re.match(r"\s*([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:\s*(.+)", line)
        if not m:
            continue
        start, end, name = int(m.group(1), 16), int(m.group(2), 16), m.group(3).strip()
        # Skip the bus's whole window and the firmware's reservations: drivers share those. That includes the SMC's
        # own entry, named after its ACPI device (APP0001:00 on the friend's iMac), which applesmc's ports go inside.
        if (name.startswith(("PCI Bus", "pnp ", "ACPI")) or end - start > 0xFF
                or re.fullmatch(r"[A-Z]{3,4}[0-9A-F]{4}:\d+", name)):
            continue
        if start <= SMC_PORTS[1] and end >= SMC_PORTS[0]:
            return name
    return ""


SMC_RESET = ("Resetting the fan chip usually fixes that: turn the iMac off, unplug its power cord, wait 15 "
             "seconds, plug it back in, wait 5 seconds, then turn the iMac on.")


def explain_smc(said: str, kernel: list[str], loaded: bool, ports: str) -> tuple[str, str]:
    """Why applesmc isn't there, in words, from what modprobe and the kernel said: (why, what to do)."""
    text = " ".join(kernel[-4:] + [said]).lower()
    other = ports if ports and ports != "applesmc" else ""
    if "ret=-6" in text or (other and not text.strip()):
        # applesmc couldn't have the SMC's ports (-6), or it said nothing and someone else has them.
        return f"another driver{f' ({other})' if other else ''} is using the fan chip's connection", ""
    if "not found in directory" in text or "module applesmc not found" in text:
        return ("the fan driver isn't there for the Linux that's running",
                "Restarting the iMac usually fixes that.")
    if "supported laptop not found" in text or "ret=-19" in text:
        return "Linux doesn't recognise this iMac as a Mac", ""
    if re.search(r"\bfail|ret=-(5|110|16)\b|input/output error|timed out", text):
        return "the iMac's fan chip (its SMC) isn't answering", SMC_RESET
    if loaded:
        return "the fan driver started but found no fans", SMC_RESET
    return "the iMac's fan controller (applesmc) isn't there", ""


def page_lines(st: dict | None, smc: Path | None, hwmon: Path = HWMON) -> list[str]:
    """Settings -> Fan speeds: what the service is doing, what to do about it, what the kernel said, and each fan."""
    lines = [describe_status(st)]
    if st and st.get("advice"):
        lines += ["", st["advice"]]
    if st and st.get("kernel"):
        lines += ["", "What Linux said:"] + [str(ln)[:110] for ln in st["kernel"][-4:]]
    return lines + [""] + status(smc, hwmon, sensors=False).splitlines()


def plain(line: str) -> str:
    """A kernel message without its timestamp."""
    return re.sub(r"^\[\s*[\d.]+\]\s*", "", line).strip()


def kernel_says(word: str) -> list[str]:
    """The kernel's last few messages about `word`, for the log."""
    try:
        r = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if word in ln.lower()][-8:]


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
        for d in sorted(smc.parent.glob("applesmc.*")):
            if (d / "fan1_input").exists():
                return d
        for d in sorted(hwmon.glob("hwmon*")):
            if "applesmc" in (read_text(d / "name"), read_text(d / "device" / "name")):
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
        return "\n".join(lines + ["Fans: not found (the applesmc driver isn't running)."])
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

def readiness(smc: Path | None, temps: dict[str, float], block: Path) -> tuple[Fan | None, str, bool]:
    """(the hard drive fan ReScreen can steer, a note, whether the problem is for good).
    The fan is None when it can't be steered yet; then the note says why."""
    if smc is None:
        return None, "the iMac's fan controller (applesmc) isn't there", False
    fan = next((f for f in find_fans(smc) if f.kind == "hdd"), None)
    if fan is None:
        return None, "there's no hard drive fan", True
    if not (fan.min and fan.max and 0 < fan.min < fan.max <= 10000):
        return None, f"the hard drive fan's speed range ({fan.min}-{fan.max}) looks wrong", True
    if "drive" in temps:
        return fan, "", False
    if temps and solid_state(block):
        return fan, ("the drive doesn't report its temperature, but it's solid-state, so the fan follows the "
                     "processor and graphics chip"), False
    return None, "the drive doesn't report its temperature", False


def run(smc_path: Path = SMC, hwmon: Path = HWMON, conf: Path = CONF, *, sleep=time.sleep,
        clock=time.monotonic, checks: int | None = None, dmi: Path = DMI, block: Path = BLOCK,
        load=load_driver, kernel=kernel_says, modules: Path = MODULES, ioports: Path = IOPORTS) -> int:
    """Watch and steer until stopped. `checks` limits the loop, for tests: each check of the
    temperatures counts, and so does each look for a missing driver or thermometer."""
    notify("READY=1")       # now: a service of Type=notify that ends before saying so counts as failed
    start = clock()
    smc: Path | None = None
    ctl: Controller | None = None
    writer: FanWriter | None = None
    next_load: dict[str, float] = {}        # when to ask the kernel again for a missing driver
    reported: dict[str, tuple] = {}         # what it said last time (logged when it changes)
    smc_why, advice, said_lines = "", "", []    # why applesmc isn't there, what to do, the kernel's words
    # A driver being loaded, in a thread of its own: (name, unloaded first, thread, its answer, when it started).
    # When the SMC doesn't answer, applesmc keeps trying for minutes, and systemd's watchdog must hear from the
    # service meanwhile, or it restarts the service in the middle (as 3.1 and 3.2 did).
    job: tuple | None = None
    waiting, shown = "", False              # what it's waiting for (logged once); the hardware logged
    owner, last_why, next_summary, n = None, "", clock(), 0
    try:
        while checks is None or n < checks:
            n += 1
            if ctl is None:
                if job is not None:
                    name, fresh, thread, answer, began = job
                    took = clock() - began
                    if thread.is_alive():
                        # Still loading. Say so, and keep the watchdog fed.
                        if name == "applesmc" and took >= SLOW_LOAD_SECONDS:
                            minutes = max(1, round(took / 60))
                            set_status("waiting", "the iMac's fan chip (its SMC) isn't answering: Linux has "
                                       f"been waiting for it for {minutes} minute{'s' if minutes > 1 else ''}",
                                       advice=SMC_RESET)
                        else:
                            set_status("waiting", f"ReScreen is asking Linux for the {name} driver, which takes "
                                       "a few minutes if the hardware doesn't answer")
                        notify("WATCHDOG=1")
                        if checks is None or n < checks:
                            sleep(2)
                        continue
                    job = None
                    said = answer.get("said", "")
                    next_load[name] = clock() + RELOAD_SECONDS
                    lines = kernel(name[:8])
                    if name == "applesmc":
                        smc_why, advice = explain_smc(said, lines, (modules / name).exists(), port_user(ioports))
                        said_lines = [plain(ln) for ln in lines[-3:]] + ([said] if said else [])
                        if took >= SLOW_LOAD_SECONDS and find_smc(smc_path, hwmon) is None:
                            if "another driver" not in smc_why:
                                smc_why, advice = "the iMac's fan chip (its SMC) isn't answering", SMC_RESET
                            said_lines.append(f"(Linux tried for {took:.0f} seconds.)")
                    if reported.get(name) != (said, tuple(lines[-3:])):
                        reported[name] = (said, tuple(lines[-3:]))
                        log(f"Asked the kernel to {'reload' if fresh else 'load'} the {name} driver: "
                            + (said or "done") + f" (after {took:.0f} seconds).")
                        for line in lines:
                            log("  kernel: " + line)
                        if name == "applesmc" and port_user(ioports):
                            log(f"  The fan chip's ports are held by: {port_user(ioports)}")
                    notify("WATCHDOG=1")
                    continue                # and look again at once
                # Find the fan controller, the hard drive fan and the drive's thermometer.
                smc, temps = find_smc(smc_path, hwmon), read_temps(hwmon)
                if smc is None and not is_apple(dmi):
                    log("No Apple fan controller (applesmc) found, and this isn't an Apple computer, "
                        "so there's nothing to do.")
                    set_status("none")
                    return 0
                fan, note, for_good = readiness(smc, temps, block)
                early = clock() - start < WAIT_SECONDS
                if fan is not None and (not note or not early):
                    if not shown:
                        log("Fans: " + "; ".join(f"{f.n} {f.label} {f.min}-{f.max} rpm" for f in find_fans(smc)))
                        log(f"Temperatures: {describe_temps(temps) or 'none found'}")
                        sensors = smc_temps(smc)
                        if sensors:
                            log("SMC sensors: " + ", ".join(f"{k} {v:.0f}" for k, v in sensors))
                        shown = True
                    if note:
                        log(note[0].upper() + note[1:] + ".")
                    release_all(smc)
                    ctl, writer = Controller(fan.min, fan.max, set(temps)), FanWriter(smc, fan)
                    owner = None
                elif for_good:
                    log(f"The iMac keeps control of all its fans, because {note}.")
                    set_status("imac", note)
                    return 0
                else:
                    if not early:
                        want = "applesmc" if smc is None else "drivetemp"
                        if clock() >= next_load.get(want, 0.0):
                            # Ask again (unloaded first if it's there without its files, so it starts afresh),
                            # in a thread: this can take minutes.
                            fresh = (modules / want).exists()
                            answer: dict = {}
                            thread = threading.Thread(
                                target=lambda w=want, f=fresh, a=answer: a.update(said=load(w, f)), daemon=True)
                            set_status("waiting", f"ReScreen is asking Linux for the {want} driver")
                            job = (want, fresh, thread, answer, clock())
                            thread.start()
                            thread.join(0.5)    # a quick answer, straight away
                            notify("WATCHDOG=1")
                            continue
                        if smc is None and smc_why:
                            note = smc_why
                        if note != waiting:
                            log(f"The iMac runs its fans by itself for now, because {note}. "
                                f"ReScreen looks again every {RETRY_SECONDS} seconds.")
                            waiting = note
                    if early:
                        set_status("waiting", "ReScreen's fan control is starting")
                    elif smc is None:
                        set_status("waiting", note, advice=advice, kernel=said_lines)
                    else:
                        set_status("waiting", note)
                    notify("WATCHDOG=1")
                    if checks is None or n < checks:
                        sleep(2 if early else RETRY_SECONDS)
                    continue

            # Steer the hard drive fan.
            assert smc is not None and writer is not None
            rpm, why = ctl.decide(read_temps(hwmon), quiet_setting(conf))
            try:
                writer.set(rpm)
            except OSError as e:
                with contextlib.suppress(OSError):
                    release_all(smc)
                note = f"the hard drive fan couldn't be set ({e.strerror or e})"
                if note != waiting:
                    log(f"Couldn't set the hard drive fan ({e.strerror or e}); the iMac keeps control. "
                        f"ReScreen tries again in {RETRY_SECONDS} seconds.")
                    waiting = note
                set_status("waiting", note)
                ctl, writer = None, None
                notify("WATCHDOG=1")
                if checks is None or n < checks:
                    sleep(RETRY_SECONDS)
                continue
            waiting = ""
            now_owner = "ReScreen" if rpm is not None else "the iMac"
            if now_owner != owner or (rpm is None and why != last_why):
                log(f"Hard drive fan: {rpm} rpm, ReScreen's control ({why})" if rpm is not None
                    else f"Hard drive fan: the iMac's own control, because {why}")
                owner, last_why = now_owner, why
            if rpm is not None:
                set_status("quiet", why, rpm)
            else:
                set_status("imac", why)
            if clock() >= next_summary:
                log(status(smc, hwmon, sensors=False).replace("\n", "; "))
                next_summary = clock() + SUMMARY_SECONDS
            notify("WATCHDOG=1")
            if checks is None or n < checks:
                sleep(CHECK_SECONDS)
    finally:
        if smc is not None:
            with contextlib.suppress(OSError):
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
        if (read_status() or {}).get("state") != "none":
            set_status("stopped")
        return 0

    def stop(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    return run()


if __name__ == "__main__":
    sys.exit(main())
