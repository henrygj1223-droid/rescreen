"""Statistics: everything about this Mac, and an internet speed test.

info() reads the computer's details from Linux's own files (/proc, /sys, /etc/os-release), quickly
enough to refresh every few seconds while the page is open. speed_test() measures the internet
connection against Cloudflare's public speed-test service (speed.cloudflare.com), only when asked.
"""

from __future__ import annotations

import http.client
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

import fans

MODELS = {
    "iMac12,1": "iMac (21.5-inch, Mid 2011)",
    "iMac12,2": "iMac (27-inch, Mid 2011)",
    "iMac11,1": "iMac (27-inch, Late 2009)",
    "iMac11,2": "iMac (21.5-inch, Mid 2010)",
    "iMac11,3": "iMac (27-inch, Mid 2010)",
    "iMac13,1": "iMac (21.5-inch, Late 2012)",
    "iMac13,2": "iMac (27-inch, Late 2012)",
}
SPEED_HOST = "speed.cloudflare.com"
DOWN_BYTES = 25_000_000
UP_PIECE = 1 << 21             # uploaded in 2 MiB pieces, so a slow line stops after MAX_SECONDS too
UP_BYTES = 4 * UP_PIECE
MAX_SECONDS = 12.0


def read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def size_text(n: float) -> str:
    """Bytes as people say them: 8 GB, 512 MB (powers of 1000, like the Mac's own About window)."""
    for unit, k in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6)):
        if n >= k:
            v = n / k
            return f"{v:.0f} {unit}" if v >= 10 else f"{v:.1f} {unit}".replace(".0 ", " ")
    return f"{n / 1e3:.0f} KB"


def memory_text(n_kib: int) -> str:
    """Installed memory, in the binary gigabytes it's sold in: 7.7 GiB of usable RAM is 8 GB."""
    gib = n_kib / 1024 ** 2
    return f"{round(gib)} GB" if gib >= 3 else f"{gib:.1f} GB"


def model(root: Path = Path("/")) -> str:
    raw = read(root / "sys/class/dmi/id/product_name")
    return MODELS.get(raw, raw or "Unknown")


def processor(root: Path = Path("/")) -> str:
    name, cores = "", 0
    for line in read(root / "proc/cpuinfo").splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "model name":
            name = name or value.strip()
            cores += 1
    name = " ".join(name.replace("(R)", "").replace("(TM)", "").replace("CPU ", "").split())
    return f"{name} ({cores} threads)" if name and cores else (name or "Unknown")


def memory(root: Path = Path("/")) -> str:
    vals = {}
    for line in read(root / "proc/meminfo").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            vals[key] = int(parts[0])
    if "MemTotal" not in vals:
        return "Unknown"
    free = vals.get("MemAvailable", vals.get("MemFree", 0))
    return f"{memory_text(vals['MemTotal'])} · {size_text(free * 1024)} free"


def graphics(root: Path = Path("/"), run=subprocess.run) -> str:
    if shutil.which("lspci") and root == Path("/"):
        try:
            out = run(["lspci", "-mm"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        for line in out.splitlines():
            if '"VGA compatible controller"' in line or '"Display controller"' in line:
                fields = [f for f in line.split('"') if f.strip()]
                if len(fields) >= 4:
                    vendor = fields[2].replace("Advanced Micro Devices, Inc. [AMD/ATI]", "AMD")
                    name = fields[3]
                    if "[" in name and "]" in name:
                        name = name[name.rfind("[") + 1:name.rfind("]")]
                    return f"{vendor} {name}".replace("NVIDIA Corporation", "NVIDIA")
    for card in sorted((root / "sys/class/drm").glob("card[0-9]")):
        driver = card / "device" / "driver"
        if driver.exists():
            return {"radeon": "AMD Radeon", "amdgpu": "AMD Radeon", "nouveau": "NVIDIA GeForce",
                    "i915": "Intel graphics"}.get(os.path.basename(os.path.realpath(driver)), "Unknown")
    return "Unknown"


def storage(path: str = "/") -> str:
    try:
        u = shutil.disk_usage(path)
    except OSError:
        return "Unknown"
    return f"{size_text(u.free)} free of {size_text(u.total)}"


def system(root: Path = Path("/")) -> str:
    pretty = ""
    for line in read(root / "etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            pretty = line.split("=", 1)[1].strip().strip('"')
    kernel = platform.release().split("-")[0] if root == Path("/") else ""
    return " · ".join(s for s in (pretty.replace("GNU/Linux ", "").replace(" (", ", ").rstrip(")"),
                                        f"Linux {kernel}" if kernel else "") if s) or "Unknown"


def uptime(root: Path = Path("/")) -> str:
    try:
        secs = float(read(root / "proc/uptime").split()[0])
    except (ValueError, IndexError):
        return "Unknown"
    days, rest = divmod(int(secs), 86400)
    hours, rest = divmod(rest, 3600)
    mins = rest // 60
    parts = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours or days:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if not days:
        parts.append(f"{mins} minute{'s' if mins != 1 else ''}")
    return ", ".join(parts)


def temperatures(hwmon: Path = fans.HWMON) -> str:
    t = fans.read_temps(hwmon)
    names = (("cpu", "Processor"), ("gpu", "Graphics"), ("drive", "Drive"))
    return " · ".join(f"{label} {t[k]:.0f} °C" for k, label in names if k in t) or "Unknown"


def info(product: str, version: str, network: str, fan_speeds: str | None,
         root: Path = Path("/"), hwmon: Path = fans.HWMON) -> list[tuple[str, str]]:
    """(label, value) rows about this Mac."""
    rows = [("Model", model(root)), ("Processor", processor(root)), ("Memory", memory(root)),
            ("Graphics", graphics(root)), ("Storage", storage("/" if root == Path("/") else str(root))),
            ("Temperatures", temperatures(hwmon))]
    if fan_speeds:
        rows.append(("Fans", fan_speeds))
    rows += [("Network", network), ("System", system(root)), ("Running for", uptime(root)),
             (f"{product} version", version)]
    return rows


# -- the speed test ----------------------------------------------------------------

def mbps(nbytes: int, seconds: float) -> float:
    return nbytes * 8 / max(seconds, 1e-6) / 1e6


def speed_text(v: float) -> str:
    return f"{v:.0f} Mbps" if v >= 10 else f"{v:.1f} Mbps"


def answer(conn) -> http.client.HTTPResponse:
    r = conn.getresponse()
    if r.status != 200:
        r.read()
        raise http.client.HTTPException(f"the speed-test service answered {r.status} {r.reason}")
    return r


def speed_test(progress: Callable[[str], None] = lambda s: None,
               connect=lambda: http.client.HTTPSConnection(SPEED_HOST, timeout=15),
               clock=time.monotonic) -> dict[str, float]:
    """Ping (ms), download and upload (Mbit/s). Raises OSError or http.client.HTTPException."""
    result: dict[str, float] = {}
    conn = connect()
    try:
        progress("Testing the response time…")
        times = []
        for _ in range(6):
            t = clock()
            conn.request("GET", "/__down?bytes=0")
            answer(conn).read()
            times.append(clock() - t)
        result["ping"] = sorted(times[1:])[len(times[1:]) // 2] * 1000      # the first one sets up the link

        progress("Testing download…")
        conn.request("GET", f"/__down?bytes={DOWN_BYTES}")
        r = answer(conn)
        got, t = 0, clock()
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            got += len(chunk)
            took = clock() - t
            if took > 0.5:
                progress(f"Download: {speed_text(mbps(got, took))}…")
            if took > MAX_SECONDS:
                break
        result["down"] = mbps(got, clock() - t)
        conn.close()

        progress("Testing upload…")
        conn = connect()
        body = os.urandom(1 << 16) * (UP_PIECE >> 16)     # incompressible
        sent, t = 0, clock()
        while sent < UP_BYTES:
            conn.request("POST", "/__up", body=body, headers={"Content-Type": "application/octet-stream"})
            answer(conn).read()
            sent += len(body)
            took = clock() - t
            progress(f"Upload: {speed_text(mbps(sent, took))}…")
            if took > MAX_SECONDS:
                break
        result["up"] = mbps(sent, clock() - t)
    finally:
        conn.close()
    return result


def result_text(r: dict[str, float]) -> str:
    return (f"↓ {speed_text(r['down'])}   ↑ {speed_text(r['up'])}   ·   "
            f"{r['ping']:.0f} ms")
