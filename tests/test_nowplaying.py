"""Tests for Now Playing (files/nowplaying.py): UxPlay's song lines, its cover and remote files,
and asking the phone to play or pause. Run: python3 -m unittest discover tests"""

import http.server
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
import nowplaying  # noqa: E402

# What UxPlay 1.71 prints when a song starts (its own words).
SONG = """raop_rtp_mirror starting
==============Audio Metadata=============
Album: Lakeside Sessions
Artist: The Quiet Hours
Title: Evening Light
==========================================
audio progress (min:sec): 1:02; remaining: 2:31; track length 3:33
"""


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class NowPlayingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.log, self.cover, self.remote = d / "uxplay.log", d / "cover", d / "remote"
        self.clock = Clock()
        self.np = nowplaying.NowPlaying(self.log, self.cover, self.remote, clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def append(self, text):
        with open(self.log, "a") as f:
            f.write(text)

    def test_song_from_the_log(self):
        self.append("old output, from before\n")
        self.assertFalse(self.np.poll())                     # starts at the end of the log
        self.append(SONG)
        self.assertTrue(self.np.poll())
        s = self.np.song
        self.assertEqual((s.title, s.artist, s.album), ("Evening Light", "The Quiet Hours", "Lakeside Sessions"))
        self.assertEqual((s.position, s.length), (62, 213))
        self.clock.t += 10
        self.assertEqual(self.np.position(), 72)              # the time moves on by itself
        self.np.toggled()                                     # paused
        self.clock.t += 10
        self.assertEqual(self.np.position(), 72)
        self.clock.t += 1000
        self.np.toggled()
        self.assertEqual(self.np.position(), 72)
        self.clock.t += 1000
        self.assertEqual(self.np.position(), 213)             # never past the end
        self.assertFalse(self.np.poll())                      # nothing new

    def test_half_a_line_waits(self):
        self.log.write_text("")
        self.np.poll()
        self.append("Title: Half")
        self.assertFalse(self.np.poll())
        self.append(" a Song\n")
        self.assertTrue(self.np.poll())
        self.assertEqual(self.np.song.title, "Half a Song")

    def test_a_new_log(self):
        self.append(SONG)
        self.np.poll()
        self.log.unlink()                                     # UxPlay restarted: the log starts again
        self.append("Title: Second Song\n")
        self.assertTrue(self.np.poll())
        self.assertEqual(self.np.song.title, "Second Song")

    def test_cover_picture(self):
        self.assertEqual(self.np.cover(), ("", 0.0))
        self.cover.write_bytes(b"\x89PNG" + b"\0" * 60)       # UxPlay's 1x1 placeholder
        self.assertEqual(self.np.cover(), ("", 0.0))
        self.cover.write_bytes(b"\xff\xd8" + b"\0" * 5000)
        path, stamp = self.np.cover()
        self.assertEqual(path, str(self.cover))
        self.assertGreater(stamp, 0)

    def test_remote_file(self):
        self.assertIsNone(self.np.remote())
        self.remote.write_text("F1A2B3C4D5E6F7A8\n1986535575\n")
        self.assertEqual(self.np.remote(), ("F1A2B3C4D5E6F7A8", "1986535575"))
        self.remote.write_text("nonsense\n")
        self.assertIsNone(self.np.remote())

    def test_finding_the_phone(self):
        out = ("+;wlan0;IPv6;iTunes_Ctrl_F1A2B3C4D5E6F7A8;_dacp._tcp;local\n"
               "=;wlan0;IPv6;iTunes_Ctrl_F1A2B3C4D5E6F7A8;_dacp._tcp;local;Phone.local;fe80::1;3689;\"txtvers=1\"\n"
               "=;wlan0;IPv4;iTunes_Ctrl_F1A2B3C4D5E6F7A8;_dacp._tcp;local;Phone.local;192.168.1.23;3689;\"txtvers=1\"\n"
               "=;wlan0;IPv4;iTunes_Ctrl_0000000000000000;_dacp._tcp;local;Other.local;192.168.1.99;3689;\"\"\n")
        self.assertEqual(nowplaying.parse_dacp_services(out, "F1A2B3C4D5E6F7A8"), ("192.168.1.23", 3689))
        self.assertEqual(nowplaying.parse_dacp_services(out, "f1a2b3c4d5e6f7a8"), ("192.168.1.23", 3689))
        self.assertIsNone(nowplaying.parse_dacp_services(out, "ABCDABCDABCDABCD"))


class Phone(http.server.BaseHTTPRequestHandler):
    """A pretend phone's remote-control service."""
    seen: list = []

    def do_GET(self):
        Phone.seen.append((self.path, self.headers.get("Active-Remote")))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


class SendTest(unittest.TestCase):
    def test_play_pause_reaches_the_phone(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Phone)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            port = server.server_address[1]
            out = f"=;lo;IPv4;iTunes_Ctrl_F1A2B3C4D5E6F7A8;_dacp._tcp;local;Phone.local;127.0.0.1;{port};\"\"\n"
            run = lambda cmd, **kw: SimpleNamespace(stdout=out, returncode=0)  # noqa: E731
            Phone.seen = []
            ok, why = nowplaying.send("playpause", ("F1A2B3C4D5E6F7A8", "1986535575"), run=run)
            self.assertTrue(ok, why)
            self.assertEqual(Phone.seen, [("/ctrl-int/1/playpause", "1986535575")])
            nowplaying.send("next", ("F1A2B3C4D5E6F7A8", "1986535575"), run=run)
            self.assertEqual(Phone.seen[-1][0], "/ctrl-int/1/nextitem")
        finally:
            server.shutdown()
            server.server_close()

    def test_phone_not_found(self):
        run = lambda cmd, **kw: SimpleNamespace(stdout="", returncode=0)  # noqa: E731
        ok, why = nowplaying.send("playpause", ("F1A2B3C4D5E6F7A8", "1"), run=run)
        self.assertFalse(ok)
        self.assertIn("wasn't found", why)


if __name__ == "__main__":
    unittest.main()
