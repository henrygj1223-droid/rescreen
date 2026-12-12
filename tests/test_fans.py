"""Tests for the fan control (files/fans.py), on a pretend iMac. Run: python3 -m unittest discover tests"""

import contextlib
import io
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
import fans  # noqa: E402
import home  # noqa: E402

# A 2011 iMac's three fans, as applesmc shows them (labels are padded with spaces).
RANGES = {"ODD": (1100, 2400), "HDD": (1100, 6300), "CPU": (940, 2700)}


class Imac:
    """A pretend iMac: applesmc's fan files and the hwmon thermometers, in a temporary folder."""

    def __init__(self, root: Path, drive=38, cpu=45, gpu=60, labels=("ODD", "HDD", "CPU"), drivetemp=True,
                 rotational=1):
        self.root = root
        self.smc = root / "applesmc.768"
        self.hwmon = root / "hwmon"
        self.conf = root / "rescreen.conf"
        self.dmi = root / "dmi"
        self.block = root / "block"
        self.loaded: list[str] = []
        self.on_load = None
        self.said = ""                                               # what modprobe says
        self.load_takes = 0                                          # seconds the pretend modprobe takes
        self.gate = None                                             # or it waits for this Event
        self.on_sleep = None
        self.kernel_lines = lambda word: [f"[    4.2] {word}: probe of {word}.768 failed with error -5"]
        self.modules = root / "modules"                              # /sys/module: the loaded drivers
        self.modules.mkdir()
        self.ioports = root / "ioports"
        self.ioports.write_text("0000-0cf7 : PCI Bus 0000:00\n  0060-0060 : keyboard\n  0300-031f : pnp 00:05\n")
        self.dmi.mkdir()
        (self.dmi / "sys_vendor").write_text("Apple Inc.\n")
        (self.dmi / "product_name").write_text("iMac12,1\n")
        for name, rot, removable in (("sda", rotational, 0), ("sr0", 1, 1)):
            (self.block / name / "queue").mkdir(parents=True)
            (self.block / name / "queue" / "rotational").write_text(f"{rot}\n")
            (self.block / name / "removable").write_text(f"{removable}\n")
        self.smc.mkdir()
        for n, label in enumerate(labels, 1):
            lo, hi = RANGES.get(label, (1000, 3000))
            for what, value in (("label", label.ljust(12)), ("input", hi if label == "HDD" else lo),
                                ("min", lo), ("max", hi), ("manual", 0), ("output", lo)):
                (self.smc / f"fan{n}_{what}").write_text(f"{value}\n")
        for n, (key, value) in enumerate((("TA0P", 30000), ("TG0D", 61000), ("TH0O", 0)), 1):
            (self.smc / f"temp{n}_label").write_text(key + "\n")
            (self.smc / f"temp{n}_input").write_text(f"{value}\n")
        sources = [("coretemp", [cpu, cpu - 2]), ("radeon", [gpu]), ("acpitz", [99])]
        if drivetemp:
            sources.append(("drivetemp", [drive]))
        for i, (name, temps) in enumerate(sources):
            d = self.hwmon / f"hwmon{i}"
            d.mkdir(parents=True)
            (d / "name").write_text(name + "\n")
            for j, t in enumerate(temps, 1):
                (d / f"temp{j}_input").write_text(f"{t * 1000}\n")

    def set_temp(self, source: str, value) -> None:
        for d in self.hwmon.iterdir():
            if (d / "name").read_text().strip() == source:
                (d / "temp1_input").write_text(f"{value * 1000}\n" if value is not None else "")

    def fan(self, n: int, what: str) -> str:
        return (self.smc / f"fan{n}_{what}").read_text().strip()

    def run(self, checks: int, each=None):
        """Run the service for `checks` checks; `each(i)` runs between them. Returns (exit, seen, log)."""
        now, seen = [0.0], []

        def sleep(s):
            if s == fans.CHECK_SECONDS:
                seen.append((self.fan(2, "manual"), self.fan(2, "output")))
                if each:
                    each(len(seen))
            now[0] += s
            if self.on_sleep:
                self.on_sleep(now[0])

        def load(name, fresh=False):
            self.loaded.append(name + (" afresh" if fresh else ""))
            if self.gate is not None:
                self.gate.wait(10)
            now[0] += self.load_takes
            if self.on_load:
                self.on_load(name)
            return self.said
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fans.run(self.smc, self.hwmon, self.conf, sleep=sleep, clock=lambda: now[0], checks=checks,
                            dmi=self.dmi, block=self.block, load=load, kernel=lambda word: self.kernel_lines(word),
                            modules=self.modules, ioports=self.ioports)
        return code, seen, out.getvalue()

    def add_drivetemp(self, value=40) -> None:
        d = self.hwmon / "hwmon9"
        d.mkdir()
        (d / "name").write_text("drivetemp\n")
        (d / "temp1_input").write_text(f"{value * 1000}\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        saved = fans.LOG, fans.STATUS
        fans.LOG, fans.STATUS = self.root / "fans.log", self.root / "fans.status"
        self.addCleanup(lambda: (setattr(fans, "LOG", saved[0]), setattr(fans, "STATUS", saved[1])))

    def imac(self, **kw) -> Imac:
        d = self.root / f"imac{len(list(self.root.glob('imac*')))}"
        d.mkdir()
        return Imac(d, **kw)


class Decisions(unittest.TestCase):
    def ctl(self, watch=("drive", "cpu", "gpu")):
        return fans.Controller(1100, 6300, set(watch))

    def test_quiet_when_cool(self):
        self.assertEqual(self.ctl().decide({"drive": 38, "cpu": 45, "gpu": 60})[0], 1100)

    def test_faster_as_the_drive_warms(self):
        self.assertEqual(self.ctl().decide({"drive": 50, "cpu": 45, "gpu": 60})[0], 3700)
        self.assertEqual(self.ctl().decide({"drive": 55, "cpu": 45, "gpu": 60})[0], 6300)

    def test_the_processor_and_graphics_chip_count_too(self):
        self.assertEqual(self.ctl().decide({"drive": 38, "cpu": 88, "gpu": 60})[0], 6300)
        self.assertEqual(self.ctl().decide({"drive": 38, "cpu": 45, "gpu": 77})[0], 3700)

    def test_speeds_up_at_once_and_slows_gently(self):
        c = self.ctl()
        self.assertEqual(c.decide({"drive": 55, "cpu": 45, "gpu": 60})[0], 6300)
        self.assertEqual(c.decide({"drive": 38, "cpu": 45, "gpu": 60})[0], 6300 - fans.STEP_DOWN)
        self.assertEqual(c.decide({"drive": 38, "cpu": 45, "gpu": 60})[0], 6300 - 2 * fans.STEP_DOWN)
        self.assertEqual(c.decide({"drive": 55, "cpu": 45, "gpu": 60})[0], 6300)

    def test_hot_gives_the_fan_back_until_it_cools(self):
        c = self.ctl()
        rpm, why = c.decide({"drive": 58, "cpu": 45, "gpu": 60})
        self.assertIsNone(rpm)
        self.assertIn("drive is at 58", why)
        self.assertIsNone(c.decide({"drive": 54, "cpu": 45, "gpu": 60})[0])      # not cool enough yet
        self.assertEqual(c.decide({"drive": 52, "cpu": 45, "gpu": 60})[0], 4740)   # 70% of the way up
        self.assertIsNone(self.ctl().decide({"drive": 38, "cpu": 92, "gpu": 60})[0])
        rpm, why = self.ctl().decide({"drive": 38, "cpu": 45, "gpu": 86})
        self.assertIsNone(rpm)
        self.assertIn("graphics chip", why)

    def test_a_lost_temperature_gives_the_fan_back(self):
        c = self.ctl()
        self.assertEqual(c.decide({"drive": 38, "cpu": 45, "gpu": 60})[0], 1100)
        for _ in range(fans.MISSES - 1):                      # a missed reading or two: carry on
            self.assertEqual(c.decide({"cpu": 45, "gpu": 60})[0], 1100)
        rpm, why = c.decide({"cpu": 45, "gpu": 60})
        self.assertIsNone(rpm)
        self.assertIn("drive's temperature", why)
        self.assertEqual(c.decide({"drive": 38, "cpu": 45, "gpu": 60})[0], 1100)
        # only what was there at the start counts: no graphics chip, no problem
        self.assertEqual(self.ctl(("drive", "cpu")).decide({"drive": 38, "cpu": 45})[0], 1100)

    def test_the_setting(self):
        rpm, why = self.ctl().decide({"drive": 38, "cpu": 45, "gpu": 60}, quiet=False)
        self.assertIsNone(rpm)
        self.assertIn("Fans setting", why)
        self.assertTrue(fans.is_quiet("quiet"))
        self.assertTrue(fans.is_quiet(""))
        for word in ("auto", "Apple", " off ", "no"):
            self.assertFalse(fans.is_quiet(word))


class Hardware(Base):
    def test_reads_temperatures(self):
        m = self.imac(drive=38, cpu=45, gpu=60)
        self.assertEqual(fans.read_temps(m.hwmon), {"drive": 38, "cpu": 45, "gpu": 60})
        m.set_temp("radeon", 0)                  # broken readings don't count
        m.set_temp("drivetemp", 255)
        self.assertEqual(fans.read_temps(m.hwmon), {"cpu": 45})
        m.set_temp("drivetemp", None)
        self.assertEqual(fans.read_temps(m.hwmon), {"cpu": 45})

    def test_finds_the_fans(self):
        m = self.imac()
        self.assertEqual(fans.find_smc(m.smc, m.hwmon), m.smc)
        found = fans.find_fans(m.smc)
        self.assertEqual([(f.n, f.kind, f.min, f.max) for f in found],
                         [(1, "odd", 1100, 2400), (2, "hdd", 1100, 6300), (3, "cpu", 940, 2700)])
        self.assertEqual(fans.fan_speeds(m.smc), "DVD 1100 · Drive 6300 · CPU 940 rpm")
        self.assertIn("TG0D 61", fans.status(m.smc, m.hwmon))
        # newer kernels: found through /sys/class/hwmon
        link = m.hwmon / "hwmon9"
        link.mkdir()
        (link / "name").write_text("applesmc\n")
        (link / "device").symlink_to(m.smc)
        self.assertEqual(fans.find_smc(self.root / "nowhere", m.hwmon), link / "device")
        self.assertIsNone(fans.find_smc(self.root / "nowhere", self.root / "nowhere"))

    def test_release(self):
        m = self.imac()
        (m.smc / "fan2_manual").write_text("1\n")
        self.assertEqual(fans.release_all(m.smc), 1)
        self.assertEqual([m.fan(n, "manual") for n in (1, 2, 3)], ["0", "0", "0"])

    def test_settings_file(self):
        conf = self.root / "rescreen.conf"
        self.assertTrue(fans.quiet_setting(conf))                   # no file: quiet, the default
        conf.write_text("[fans]\nmode = auto\n")
        self.assertFalse(fans.quiet_setting(conf))
        conf.write_text("this isn't a settings file")
        self.assertTrue(fans.quiet_setting(conf))


class Service(Base):
    def test_keeps_the_drive_fan_quiet(self):
        m = self.imac()
        code, seen, out = m.run(3)
        self.assertEqual(code, 0)
        self.assertEqual(seen, [("1", "1100")] * 2)
        self.assertEqual(m.fan(2, "manual"), "0")                   # back to the iMac when it stops
        self.assertEqual((m.fan(1, "manual"), m.fan(3, "manual")), ("0", "0"))   # never touched
        self.assertIn("ReScreen's control (drive 38", out)
        self.assertIn("SMC sensors: TA0P 30, TG0D 61, TH0O 0", out)
        self.assertIn("Fan 2 (HDD): 6300 rpm, 1100-6300 rpm, controlled by ReScreen", fans.LOG.read_text())
        st = fans.read_status()
        self.assertEqual((st["state"], st["rpm"]), ("quiet", 1100))
        self.assertEqual(fans.describe_status(st), "ReScreen is keeping the hard drive fan quiet (1100 rpm).")

    def test_gives_the_fan_back_when_hot(self):
        m = self.imac()
        temps = {2: 60, 3: 55, 4: 38}      # hot; cooler but not cool enough; cool
        code, seen, out = m.run(6, each=lambda i: m.set_temp("drivetemp", temps[i]) if i in temps else None)
        self.assertEqual([s[0] for s in seen], ["1", "1", "0", "0", "1"])
        self.assertIn("because the drive is at 60", out)
        self.assertEqual(m.fan(2, "manual"), "0")

    def test_gives_the_fan_back_when_the_setting_says_so(self):
        m = self.imac()
        code, seen, out = m.run(3, each=lambda i: m.conf.write_text("[fans]\nmode = auto\n"))
        self.assertEqual([s[0] for s in seen], ["1", "0"])
        self.assertIn("Fans setting", out)

    def test_leaves_the_fans_alone_without_a_drive_temperature(self):
        m = self.imac(drivetemp=False)                              # a spinning disk with no thermometer
        code, seen, out = m.run(40)
        self.assertEqual((code, seen), (0, []))
        self.assertEqual(m.loaded, ["drivetemp"])                   # it asked for the driver, once
        self.assertIn("Asked the kernel to load the drivetemp driver", out)
        self.assertIn("because the drive doesn't report its temperature. ReScreen looks again", out)
        self.assertEqual(out.count("looks again"), 1)               # said once, not every 30 seconds
        self.assertEqual(m.fan(2, "manual"), "0")
        self.assertEqual(fans.read_status()["state"], "waiting")

    def test_the_thermometer_turns_up_later(self):
        m = self.imac(drivetemp=False)
        m.on_load = lambda name: m.add_drivetemp(40)                # loading drivetemp makes it appear
        code, seen, out = m.run(34)
        self.assertEqual(seen[-1], ("1", "1100"))
        self.assertIn("ReScreen's control (drive 40", out)

    def test_a_solid_state_drive_without_a_thermometer(self):
        m = self.imac(drivetemp=False, rotational=0)
        code, seen, out = m.run(40)
        self.assertEqual(seen[-1], ("1", "1100"))                   # quiet: the fan follows the processor
        self.assertIn("it's solid-state", out)

    def test_the_fan_driver_turns_up_later(self):
        m = self.imac()
        hidden = m.root / "hidden"
        m.smc.rename(hidden)                                        # applesmc isn't loaded
        m.on_load = lambda name: hidden.rename(m.smc) if name == "applesmc" else None
        code, seen, out = m.run(34)
        self.assertEqual(m.loaded, ["applesmc"])
        self.assertIn("kernel: [    4.2] applesmc: probe", out)     # what the kernel said, in the log
        self.assertEqual(seen[-1], ("1", "1100"))

    def test_waits_for_a_missing_fan_driver(self):
        m = self.imac()
        m.smc.rename(m.root / "hidden")
        m.kernel_lines = lambda word: ["[    3.9] applesmc: send_byte(0x10, 0x0300) fail: 0x40",
                                       "[    3.9] applesmc: driver init failed (ret=-5)!"]
        m.said = "modprobe: ERROR: could not insert 'applesmc': Input/output error"
        code, seen, out = m.run(40)
        self.assertEqual((code, seen), (0, []))
        self.assertIn("because the iMac's fan chip (its SMC) isn't answering", out)
        st = fans.read_status()
        self.assertIn("ReScreen keeps trying", fans.describe_status(st))
        self.assertEqual(st["advice"], fans.SMC_RESET)                   # what to do, on the screen
        self.assertEqual(st["kernel"], ["applesmc: send_byte(0x10, 0x0300) fail: 0x40",
                                        "applesmc: driver init failed (ret=-5)!",
                                        "modprobe: ERROR: could not insert 'applesmc': Input/output error"])
        lines = fans.page_lines(st, None, m.hwmon)
        self.assertIn("unplug its power cord", " ".join(lines))
        self.assertIn("What Linux said:", lines)
        self.assertIn("Fans: not found (the applesmc driver isn't running).", lines)

    def test_a_fan_chip_that_doesnt_answer(self):
        m = self.imac()
        m.smc.rename(m.root / "hidden")
        m.kernel_lines = lambda word: []                            # applesmc says nothing until it gives up
        m.load_takes = 150                                          # ...after minutes of trying
        code, seen, out = m.run(40)
        st = fans.read_status()
        self.assertIn("fan chip (its SMC) isn't answering", st["why"])
        self.assertEqual(st["advice"], fans.SMC_RESET)
        self.assertIn("(Linux tried for 150 seconds.)", st["kernel"])
        self.assertIn("(after 150 seconds)", out)

    def test_keeps_saying_its_alive_while_the_driver_loads(self):
        m = self.imac()
        m.smc.rename(m.root / "hidden")
        m.gate = threading.Event()
        said = []

        def look(now):                                              # while modprobe is still at it
            if now > 100 and not m.gate.is_set():
                said.append(fans.read_status())
                m.gate.set()
        m.on_sleep = look
        notes = []
        saved = fans.notify
        fans.notify = notes.append
        try:
            m.run(80)
        finally:
            fans.notify = saved
            m.gate.set()
        self.assertIn("Linux has been waiting for it for 1 minute", said[0]["why"])
        self.assertEqual(said[0]["advice"], fans.SMC_RESET)
        self.assertGreater(notes.count("WATCHDOG=1"), 40)           # systemd heard from it all along

    def test_asks_for_the_driver_again_later(self):
        m = self.imac()
        m.smc.rename(m.root / "hidden")
        (m.modules / "applesmc").mkdir()                                 # loaded, but without its files
        code, seen, out = m.run(45)
        self.assertEqual(m.loaded, ["applesmc afresh", "applesmc afresh"])   # every 5 minutes, unloaded first
        self.assertEqual(out.count("Asked the kernel"), 1)              # the same answer isn't logged again

    def test_why_the_fan_driver_is_missing(self):
        e = fans.explain_smc
        self.assertEqual(e("", ["applesmc: driver init failed (ret=-5)!"], False, "")[1], fans.SMC_RESET)
        self.assertIn("isn't there for the Linux that's running",
                      e("modprobe: FATAL: Module applesmc not found in directory /lib/modules/6.12", [], False, "")[0])
        self.assertIn("doesn't recognise", e("", ["applesmc: supported laptop not found!"], False, "")[0])
        self.assertIn("another driver (it87)", e("", [], False, "it87")[0])
        self.assertIn("another driver (it87)", e("", ["applesmc: driver init failed (ret=-6)!"], False, "it87")[0])
        # The friend's iMac (3.3): the SMC took the command but never answered, 100 times over.
        said = ["applesmc: #KEY: read data[0] fail", "applesmc: driver init failed (ret=-5)!"]
        self.assertEqual(e("modprobe: ERROR: could not insert 'applesmc': Input/output error", said, False,
                           "APP0001:00"), ("the iMac's fan chip (its SMC) isn't answering", fans.SMC_RESET))
        self.assertIn("found no fans", e("", [], True, "")[0])
        self.assertIn("isn't there", e("", [], False, "")[0])
        ports = self.root / "ioports"
        ports.write_text("0000-0cf7 : PCI Bus 0000:00\n  0300-031f : pnp 00:05\n    0300-031f : applesmc\n")
        self.assertEqual(fans.port_user(ports), "applesmc")
        ports.write_text("0000-0cf7 : PCI Bus 0000:00\n  0290-029f : pnp 00:05\n")
        self.assertEqual(fans.port_user(ports), "")
        ports.write_text("0000-0cf7 : PCI Bus 0000:00\n  0300-031f : APP0001:00\n")    # the SMC's own entry
        self.assertEqual(fans.port_user(ports), "")

    def test_leaves_the_fans_alone_without_a_drive_fan(self):
        m = self.imac(labels=("ODD", "CPU"))
        code, seen, out = m.run(3)
        self.assertEqual((code, seen), (0, []))
        self.assertIn("no hard drive fan", out)

    def test_not_an_imac(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            now = [0.0]
            code = fans.run(self.root / "no-smc", self.root / "no-hwmon", self.root / "conf",
                            sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0], checks=1,
                            dmi=self.root / "no-dmi")
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out.getvalue())

    def test_a_write_that_fails_gives_the_fan_back(self):
        m = self.imac()
        (m.smc / "fan2_output").unlink()
        (m.smc / "fan2_output").mkdir()                             # can't be written
        code, seen, out = m.run(3)
        self.assertEqual(code, 0)
        self.assertEqual(m.fan(2, "manual"), "0")
        self.assertIn("Couldn't set the hard drive fan", out)
        self.assertEqual(out.count("Couldn't set"), 1)              # tries again, quietly
        self.assertEqual(fans.read_status()["state"], "waiting")

    def test_what_kind_of_computer(self):
        m = self.imac(rotational=0)
        self.assertTrue(fans.is_apple(m.dmi))
        self.assertFalse(fans.is_apple(self.root / "nothing"))
        self.assertTrue(fans.solid_state(m.block))                  # the DVD drive doesn't count
        (m.block / "sda" / "queue" / "rotational").write_text("1\n")
        self.assertFalse(fans.solid_state(m.block))
        self.assertFalse(fans.solid_state(self.root / "nothing"))
        self.assertIn("isn't running", fans.describe_status(None))


class SettingsPage(unittest.TestCase):
    def cfg(self, text=""):
        cfg = home.load_config(Path("/nonexistent"))
        cfg.read_string(text)
        return cfg

    def test_rows(self):
        ids = [i for i, _ in home.settings_items(self.cfg(), ssid="", has_dvd=False)]
        self.assertNotIn("fans", ids)                               # not an iMac: no fan rows
        rows = dict(home.settings_items(self.cfg(), ssid="", has_dvd=False, fan_speeds="CPU 940 rpm"))
        self.assertEqual(rows["fans"].value, "Quiet")
        self.assertEqual(rows["fan_speeds"].value, "CPU 940 rpm")
        rows = dict(home.settings_items(self.cfg("[fans]\nmode = auto\n"), ssid="", has_dvd=False, fan_speeds=""))
        self.assertEqual(rows["fans"].value, "The iMac's own")
        self.assertEqual(rows["fan_speeds"].value, "Not found")          # an iMac whose fans can't be found
        ids = [i for i, _ in home.settings_items(self.cfg(), ssid="", has_dvd=True, fan_speeds="")]
        self.assertLess(ids.index("fan_speeds"), 8)                     # shows without scrolling
        self.assertTrue(rows["fan_speeds"].chevron)                     # choosing it explains

    def test_change(self):
        self.assertEqual(home.cycle_setting(self.cfg(), "fans", 1), ("fans", "mode", "auto"))
        self.assertEqual(home.cycle_setting(self.cfg("[fans]\nmode = auto\n"), "fans", -1), ("fans", "mode", "quiet"))
        self.assertIn("fans", home.CYCLING)


if __name__ == "__main__":
    unittest.main()
