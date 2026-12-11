"""Tests for Statistics (files/stats.py) on a pretend iMac's files, and the speed test against a
pretend service. Run: python3 -m unittest discover tests"""

import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
import stats  # noqa: E402

CPUINFO = "".join(f"processor\t: {i}\nmodel name\t: Intel(R) Core(TM) i5-2400S CPU @ 2.50GHz\n\n" for i in range(4))
MEMINFO = "MemTotal:        8058680 kB\nMemFree:          912000 kB\nMemAvailable:    5200000 kB\n"


class InfoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.root = Path(self.tmp.name)
        for path, text in (("sys/class/dmi/id/product_name", "iMac12,1\n"), ("proc/cpuinfo", CPUINFO),
                           ("proc/meminfo", MEMINFO), ("proc/uptime", "11520.5 40000.1\n"),
                           ("etc/os-release", 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\n'),
                           ("hwmon/hwmon0/name", "coretemp\n"), ("hwmon/hwmon0/temp1_input", "48000\n"),
                           ("hwmon/hwmon1/name", "radeon\n"), ("hwmon/hwmon1/temp1_input", "55000\n")):
            (r / path).parent.mkdir(parents=True, exist_ok=True)
            (r / path).write_text(text)

    def tearDown(self):
        self.tmp.cleanup()

    def test_rows(self):
        rows = dict(stats.info("iDisplay", "3.0", "Wi-Fi “Home”", "CPU 940 rpm", root=self.root,
                               hwmon=self.root / "hwmon"))
        self.assertEqual(rows["Model"], "iMac (21.5-inch, Mid 2011)")
        self.assertEqual(rows["Processor"], "Intel Core i5-2400S @ 2.50GHz (4 threads)")
        self.assertEqual(rows["Memory"], "8 GB · 5.3 GB free")
        self.assertEqual(rows["Temperatures"], "Processor 48 °C · Graphics 55 °C")
        self.assertEqual(rows["Fans"], "CPU 940 rpm")
        self.assertEqual(rows["System"], "Debian 13, trixie")
        self.assertEqual(rows["Running for"], "3 hours, 12 minutes")
        self.assertEqual(rows["iDisplay version"], "3.0")

    def test_missing_files(self):
        empty = self.root / "nothing"
        self.assertEqual(stats.model(empty), "Unknown")
        self.assertEqual(stats.memory(empty), "Unknown")
        self.assertEqual(stats.uptime(empty), "Unknown")
        self.assertEqual(stats.temperatures(empty), "Unknown")

    def test_sizes(self):
        self.assertEqual(stats.size_text(212e9), "212 GB")
        self.assertEqual(stats.size_text(1.5e12), "1.5 TB")
        self.assertEqual(stats.size_text(5e9), "5 GB")
        self.assertEqual(stats.memory_text(8058680), "8 GB")


class Response:
    def __init__(self, status, size):
        self.status, self.reason = status, "OK" if status == 200 else "Too Many Requests"
        self.body = io.BytesIO(b"\0" * size)

    def read(self, n=-1):
        return self.body.read(n)


class Service:
    """A pretend speed-test service: every byte takes the same time on the pretend clock."""

    def __init__(self, clock, mbit=80.0, status=200):
        self.clock, self.mbit, self.status = clock, mbit, status
        self.requests = []
        self.next = None

    def request(self, method, url, body=None, headers=None):
        self.requests.append((method, url))
        size = int(url.split("bytes=")[1]) if "bytes=" in url else 0
        self.clock.t += 0.02 + (len(body or b"") + size) * 8 / (self.mbit * 1e6)
        self.next = Response(self.status, size)

    def getresponse(self):
        return self.next

    def close(self):
        pass


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class SpeedTest(unittest.TestCase):
    def test_measures(self):
        clock = Clock()
        service = Service(clock)
        said = []
        r = stats.speed_test(said.append, connect=lambda: service, clock=clock)
        self.assertAlmostEqual(r["ping"], 20, delta=1)
        self.assertGreater(r["up"], 50)
        self.assertLess(r["up"], 90)
        self.assertIn("Testing download…", said)
        self.assertEqual(sum(1 for m, _ in service.requests if m == "POST"), stats.UP_BYTES // stats.UP_PIECE)
        self.assertIn("↑", stats.result_text(r))

    def test_slow_upload_stops(self):
        clock = Clock()
        service = Service(clock, mbit=0.5)
        r = stats.speed_test(connect=lambda: service, clock=clock)
        posts = sum(1 for m, _ in service.requests if m == "POST")
        self.assertLess(posts, stats.UP_BYTES // stats.UP_PIECE)
        self.assertAlmostEqual(r["up"], 0.5, delta=0.1)

    def test_service_says_no(self):
        clock = Clock()
        with self.assertRaises(stats.http.client.HTTPException):
            stats.speed_test(connect=lambda: Service(clock, status=429), clock=clock)


if __name__ == "__main__":
    unittest.main()
