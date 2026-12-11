"""What's playing over AirPlay, for the Now Playing screen (iPlay in the iDisplay style).

UxPlay (1.71) tells us about music in three ways:
- In its output, which goes to uxplay.log: a line "==============Audio Metadata=============", then
  "Album: ...", "Artist: ...", "Title: ..." for each song, and
  "audio progress (min:sec): 1:02; remaining: 2:31; track length 3:33" when a song starts or jumps.
- With -ca <file>: the song's cover picture, written to that file (a 1x1 placeholder at first).
- With -dacp <file>: two lines, the phone's DACP-ID and Active-Remote. With them the phone can be
  asked to play, pause or skip: it offers a "remote control" service, _dacp._tcp, named
  iTunes_Ctrl_<DACP-ID>, which takes GET /ctrl-int/1/playpause with an Active-Remote header.

UxPlay's output only reaches the log line by line if it runs under `stdbuf -oL`, so home.py does that.
"""

from __future__ import annotations

import http.client
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

HEADER = "Audio Metadata"
FIELD = re.compile(r"^(Title|Artist|Album): (.*)$")
PROGRESS = re.compile(r"audio progress \(min:sec\):\s*(\d+):(\d+);\s*remaining:\s*(\d+):(\d+);"
                      r"\s*track length\s*(\d+):(\d+)")
COMMANDS = {"playpause": "playpause", "next": "nextitem", "previous": "previtem"}
MIN_COVER_BYTES = 200          # UxPlay's placeholder (a 1x1 PNG) is smaller than this


@dataclass
class Song:
    title: str = ""
    artist: str = ""
    album: str = ""
    position: float = 0.0      # seconds, at `stamp`
    length: float = 0.0
    stamp: float = 0.0         # time.monotonic() when position was right
    playing: bool = True


class LogFollower:
    """The lines added to a log file since the last look. Starts at the end of the file."""

    def __init__(self, path: Path):
        self.path = path
        self.pos: int | None = None
        self.ino = 0

    def new_lines(self, limit: int = 1 << 20) -> list[str]:
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        if self.pos is None:
            self.pos, self.ino = st.st_size, st.st_ino
            return []
        if st.st_ino != self.ino or st.st_size < self.pos:      # a new log was started
            self.pos, self.ino = 0, st.st_ino
        if st.st_size == self.pos:
            return []
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(min(limit, st.st_size - self.pos))
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            if len(data) >= limit:              # one enormous line: skip it
                self.pos += len(data)
            return []
        self.pos += end + 1
        return data[:end].decode("utf-8", "replace").splitlines()


class NowPlaying:
    """Follows UxPlay's log for songs, and knows where the cover picture is."""

    def __init__(self, log_path: Path, cover_path: Path, dacp_path: Path, clock=time.monotonic):
        self.log = LogFollower(log_path)
        self.cover_path, self.dacp_path, self.clock = cover_path, dacp_path, clock
        self.song: Song | None = None

    def poll(self) -> bool:
        """Read UxPlay's new output. True if the song changed."""
        return self.feed(self.log.new_lines())

    def feed(self, lines: list[str]) -> bool:
        changed = False
        for line in lines:
            line = line.rstrip("\r")
            if HEADER in line:
                self.song = Song(stamp=self.clock())
                changed = True
                continue
            m = FIELD.match(line.strip())
            if m:
                if self.song is None:
                    self.song = Song(stamp=self.clock())
                setattr(self.song, m.group(1).lower(), m.group(2).strip())
                changed = True
                continue
            m = PROGRESS.search(line)
            if m:
                pm, ps, _, _, lm, ls = (int(g) for g in m.groups())
                if self.song is None:
                    self.song = Song()
                self.song.position, self.song.length = pm * 60 + ps, lm * 60 + ls
                self.song.stamp, self.song.playing = self.clock(), True
                changed = True
        return changed

    def position(self) -> float:
        s = self.song
        if s is None:
            return 0.0
        pos = s.position + (self.clock() - s.stamp if s.playing else 0.0)
        return min(pos, s.length) if s.length else pos

    def toggled(self) -> None:
        """We asked the phone to play or pause: keep the time right."""
        s = self.song
        if s is not None:
            s.position, s.stamp, s.playing = self.position(), self.clock(), not s.playing

    def clear(self) -> None:
        self.song = None

    def cover(self) -> tuple[str, float]:
        """(path, modified time) of the cover picture, or ("", 0) if there's none."""
        try:
            st = os.stat(self.cover_path)
        except OSError:
            return "", 0.0
        if st.st_size < MIN_COVER_BYTES:
            return "", 0.0
        return str(self.cover_path), st.st_mtime

    def remote(self) -> tuple[str, str] | None:
        return read_dacp(self.dacp_path)


def read_dacp(path: Path) -> tuple[str, str] | None:
    """(DACP-ID, Active-Remote) from UxPlay's -dacp file, or None."""
    try:
        lines = [ln.strip() for ln in path.read_text(errors="replace").splitlines() if ln.strip()]
    except OSError:
        return None
    if len(lines) < 2 or not re.fullmatch(r"[0-9A-Fa-f]{8,32}", lines[0]) or not lines[1].isdigit():
        return None
    return lines[0], lines[1]


def parse_dacp_services(text: str, dacp_id: str) -> tuple[str, int] | None:
    """The phone's remote-control address in `avahi-browse -rpt _dacp._tcp` output (IPv4 first)."""
    want = f"iTunes_Ctrl_{dacp_id}".lower()
    found: list[tuple[int, str, int]] = []
    for line in text.splitlines():
        parts = line.split(";")
        if len(parts) < 9 or parts[0] != "=" or parts[3].lower() != want:
            continue
        try:
            port = int(parts[8])
        except ValueError:
            continue
        found.append((0 if parts[2] == "IPv4" else 1, parts[7], port))
    if not found:
        return None
    _, address, port = min(found)
    return address, port


def send(command: str, remote: tuple[str, str], run=subprocess.run, timeout: float = 4) -> tuple[bool, str]:
    """Ask the phone to play/pause ("playpause"), skip ("next") or go back ("previous")."""
    dacp_id, active = remote
    try:
        r = run(["avahi-browse", "-rpt", "_dacp._tcp"], capture_output=True, text=True, timeout=8)
        out = r.stdout
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"avahi-browse: {e}"
    where = parse_dacp_services(out, dacp_id)
    if where is None:
        return False, "the phone's remote control wasn't found on the network"
    address, port = where
    if ":" in address and not address.startswith("["):
        address = address.split("%")[0]
    try:
        conn = http.client.HTTPConnection(address, port, timeout=timeout)
        conn.request("GET", f"/ctrl-int/1/{COMMANDS[command]}", headers={"Active-Remote": active})
        status = conn.getresponse().status
        conn.close()
    except (OSError, http.client.HTTPException) as e:
        return False, f"{address}:{port}: {e}"
    return (200 <= status < 300), f"HTTP {status}"
