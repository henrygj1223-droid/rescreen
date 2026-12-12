#!/usr/bin/env python3
"""Draw ReScreen's screens to SVG files, without Tk or an iMac.

It runs the real drawing code (home.Painter, and home.Art for the wallpaper,
glass and icons when Pillow is installed) against a stand-in canvas, so the
picture shows what the iMac will show. Text is measured with the Inter font
files when this computer has them (otherwise estimated), so line breaks can
differ slightly from the real screen.

    python3 tools/preview.py out.svg [--size 2560x1440] [--screen NAME] [--toast TEXT]

Screens: standby, standby-disc, standby-nodvd, settings, settings-fans, update, setup, setup-name,
setup-network, setup-done, wifi, password, power, pair, message, fans-missing, nowplaying, stats, airplay-app,
moonlight-app, dvd-app, schedule, splash. --style idisplay draws them in the iDisplay style.
"""

from __future__ import annotations

import argparse
import base64
import configparser
import datetime
import functools
import html
import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "files"))
import home  # noqa: E402

NARROW = set("iljtfrI.,:;'!|() ")
WIDE = set("mwMWOQGDHN@%")
CSS_WEIGHT = {"Inter Light": 300, "Inter Medium": 500, "Inter SemiBold": 600}


def css_weight(font) -> int:
    family, weight = font[0], font[2]
    if weight == "bold":
        return 700
    # Tk asks fontconfig for "medium" weight when a font is "normal", so plain
    # "Inter" shows as Inter Medium on the iMac.
    return CSS_WEIGHT.get(family, 500)


@functools.lru_cache(maxsize=None)
def _font_file(css: int) -> str:
    pattern = {300: "Inter:style=Light", 500: "Inter:style=Medium", 600: "Inter:style=SemiBold",
               700: "Inter:style=Bold"}[css]
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}|%{family}", pattern], capture_output=True, text=True,
                             timeout=5).stdout
    except OSError:
        return ""
    file, _, family = out.partition("|")
    return file if "Inter" in family else ""


@functools.lru_cache(maxsize=None)
def _pil_font(css: int, size: int):
    file = _font_file(css)
    if not file:
        return None
    try:
        from PIL import ImageFont
        return ImageFont.truetype(file, size)
    except (ImportError, OSError):
        return None


def text_width(text: str, font) -> float:
    size = abs(font[1])
    f = _pil_font(css_weight(font), size)
    if f is not None:
        return f.getlength(text)
    w = 0.0
    for ch in text:
        w += 0.32 if ch in NARROW else 0.82 if ch in WIDE else 0.64 if ch.isupper() or ch.isdigit() else 0.54
    return w * size * (1.06 if css_weight(font) >= 600 else 1.0)


def line_height(font) -> float:
    size = abs(font[1])
    f = _pil_font(css_weight(font), size)
    if f is not None:
        a, d = f.getmetrics()
        return a + d
    return size * 1.21


def wrap(text: str, font, width: float) -> list[str]:
    if not width:
        return text.split("\n")
    lines = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            trial = f"{line} {word}" if line else word
            if line and text_width(trial, font) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    return lines


class SvgImage:
    def __init__(self, im):
        self.w, self.h = im.size
        buf = io.BytesIO()
        if im.mode == "RGBA":
            im.save(buf, "PNG")
            mime = "image/png"
        else:
            im.convert("RGB").save(buf, "JPEG", quality=88)
            mime = "image/jpeg"
        self.href = f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode()


ANCHOR_DX = {"nw": 0, "w": 0, "sw": 0, "n": 0.5, "center": 0.5, "s": 0.5, "ne": 1, "e": 1, "se": 1}
ANCHOR_DY = {"nw": 0, "n": 0, "ne": 0, "w": 0.5, "center": 0.5, "e": 0.5, "sw": 1, "s": 1, "se": 1}


class SvgCanvas:
    """Just enough of Tk's Canvas API for home.Painter."""

    def __init__(self, width: int, height: int):
        self.W, self.H = width, height
        self.items: dict[int, dict] = {}
        self.order: list[int] = []
        self.next_id = 1

    def _add(self, kind, coords, opts) -> int:
        tags = opts.pop("tags", ())
        if isinstance(tags, str):
            tags = (tags,)
        item = self.next_id
        self.next_id += 1
        self.items[item] = {"kind": kind, "coords": list(coords), "opts": opts, "tags": set(tags)}
        self.order.append(item)
        if kind == "text":
            self._layout_text(self.items[item])
        return item

    def create_rectangle(self, *c, **o): return self._add("rect", c, o)
    def create_oval(self, *c, **o): return self._add("oval", c, o)
    def create_line(self, *c, **o): return self._add("line", c, o)

    def create_polygon(self, *c, **o):
        pts = c[0] if len(c) == 1 else c
        return self._add("poly", pts, o)

    def create_text(self, x, y, **o): return self._add("text", (x, y), o)

    def create_image(self, x, y, **o):
        img = o["image"]
        a = o.get("anchor", "center")
        x1, y1 = x - img.w * ANCHOR_DX[a], y - img.h * ANCHOR_DY[a]
        return self._add("image", (x1, y1, x1 + img.w, y1 + img.h), o)

    def _layout_text(self, it) -> None:
        o = it["opts"]
        font = o["font"]
        lines = wrap(o["text"], font, o.get("width", 0))
        widths = [text_width(ln, font) for ln in lines]
        w = max(widths)
        lh = line_height(font)
        h = lh * len(lines)
        x, y = it["coords"]
        a = o.get("anchor", "center")
        x1, y1 = x - w * ANCHOR_DX[a], y - h * ANCHOR_DY[a]
        it["lines"], it["widths"], it["box"], it["lh"] = lines, widths, [x1, y1, x1 + w, y1 + h], lh

    def bbox(self, item):
        it = self.items[item]
        if it["kind"] == "text":
            return tuple(round(v) for v in it["box"])
        xs, ys = it["coords"][0::2], it["coords"][1::2]
        return (min(xs), min(ys), max(xs), max(ys))

    def delete(self, tag) -> None:
        if tag == "all":
            self.items.clear()
            self.order.clear()

    def move(self, tag, dx, dy) -> None:
        for it in self.items.values():
            if tag in it["tags"]:
                it["coords"] = [v + (dy if i % 2 else dx) for i, v in enumerate(it["coords"])]
                if "box" in it:
                    b = it["box"]
                    it["box"] = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]

    def find_withtag(self, tag) -> tuple[int, ...]:
        return tuple(i for i in self.order if tag in self.items[i]["tags"])

    def tag_lower(self, item, below) -> None:
        self.order.remove(item)
        self.order.insert(self.order.index(below), item)

    def svg(self) -> str:
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.W}" height="{self.H}" '
               f'viewBox="0 0 {self.W} {self.H}">']
        for item in self.order:
            it = self.items[item]
            o, c = it["opts"], it["coords"]
            fill = o.get("fill") or "none"
            stroke = o.get("outline") or "none"
            sw = o.get("width", 1) if it["kind"] != "text" else 0
            if it["kind"] == "rect":
                out.append(f'<rect x="{c[0]}" y="{c[1]}" width="{c[2]-c[0]}" height="{c[3]-c[1]}" '
                           f'fill="{fill}" stroke="{stroke}"/>')
            elif it["kind"] == "oval":
                out.append(f'<ellipse cx="{(c[0]+c[2])/2}" cy="{(c[1]+c[3])/2}" rx="{(c[2]-c[0])/2}" '
                           f'ry="{(c[3]-c[1])/2}" fill="{fill}"/>')
            elif it["kind"] == "line":
                out.append(f'<line x1="{c[0]}" y1="{c[1]}" x2="{c[2]}" y2="{c[3]}" stroke="{fill}" '
                           f'stroke-width="{sw}"/>')
            elif it["kind"] == "poly":
                pts = list(zip(c[0::2], c[1::2]))
                d = smooth_path(pts) if o.get("smooth") else "M" + " L".join(f"{x},{y}" for x, y in pts) + "Z"
                out.append(f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
            elif it["kind"] == "image":
                img = o["image"]
                out.append(f'<image x="{c[0]}" y="{c[1]}" width="{img.w}" height="{img.h}" href="{img.href}"/>')
            else:
                font = o["font"]
                size = abs(font[1])
                x1, y1 = it["box"][0], it["box"][1]
                bw = it["box"][2] - it["box"][0]
                centre = o.get("justify") == "center"
                f = _pil_font(css_weight(font), size)
                ascent = f.getmetrics()[0] if f else size * 0.97
                spans = "".join(
                    f'<tspan x="{x1 + ((bw - wd) / 2 if centre else 0):.1f}" '
                    f'y="{y1 + i * it["lh"] + ascent:.1f}">{html.escape(ln)}</tspan>'
                    for i, (ln, wd) in enumerate(zip(it["lines"], it["widths"])))
                out.append(f'<text style="white-space:pre" font-family="Inter, \'DejaVu Sans\', sans-serif" font-size="{size}" '
                           f'font-weight="{css_weight(font)}" fill="{o.get("fill")}">{spans}</text>')
        out.append("</svg>")
        return "\n".join(out)


def smooth_path(pts) -> str:
    """Tk's smooth=True: a quadratic spline through the midpoints of each edge."""
    n = len(pts)
    mid = [((pts[i][0] + pts[(i + 1) % n][0]) / 2, (pts[i][1] + pts[(i + 1) % n][1]) / 2) for i in range(n)]
    d = [f"M{mid[-1][0]},{mid[-1][1]}"]
    for i in range(n):
        d.append(f"Q{pts[i][0]},{pts[i][1]} {mid[i][0]},{mid[i][1]}")
    return " ".join(d) + "Z"


class FakeScanner:
    ssid = "Home Network"
    moonlight_ok = True


class FakeApp:
    """What the pages ask of home.App."""

    def __init__(self, cfg: configparser.ConfigParser, dvd: bool = True):
        self.cfg, self.demo, self._dvd = cfg, True, dvd
        self.version = home.read_version(Path(__file__).resolve().parent.parent / "files")
        self.disc = "none"
        self.scanner = FakeScanner()
        self.links = home.demo_links()

    def dvd_enabled(self) -> bool:
        return self._dvd

    def fan_speeds(self) -> str:
        return "CPU 940 \u00b7 Drive 1100 \u00b7 DVD 1200 rpm"

    def network_summary(self) -> str:
        return f"Connected to “{self.scanner.ssid}” over Wi-Fi."

    def background(self, fn, done):
        pass

    scheduled = None

    def scheduled_text(self) -> str:
        return ""

    def open_in(self, app: str, page):
        page.app = app
        self.open(page)
        return page

    @property
    def style(self) -> str:
        return home.style_of(self.cfg)

    @property
    def product(self) -> str:
        return home.STYLES[self.style]

    # for the iDisplay apps' pages
    hosts = home.demo_hosts()
    paired = {"Studio-PC"}
    session_host, session_kind = None, ""
    airplay_on = uxplay_ok = True
    airplay_live = False
    speed, speed_running = "\u2193 84 Mbps   \u2191 12 Mbps   \u00b7   18 ms", False
    stats_rows = [("Model", "iMac (21.5-inch, Mid 2011)"), ("Processor", "Intel Core i5-2400S (4 threads)"),
                  ("Memory", "8 GB \u00b7 5.2 GB free"), ("Graphics", "AMD Radeon HD 6750M"),
                  ("Storage", "212 GB free of 500 GB"),
                  ("Temperatures", "Processor 48 \u00b0C \u00b7 Graphics 55 \u00b0C \u00b7 Drive 38 \u00b0C"),
                  ("Fans", "CPU 940 \u00b7 Drive 1100 \u00b7 DVD 1200 rpm"),
                  ("Network", "Connected to \u201cHome Network\u201d over Wi-Fi."),
                  ("System", "Debian 13, trixie \u00b7 Linux 6.12"), ("Running for", "3 hours, 12 minutes")]

    def session_alive(self) -> bool:
        return False

    def dvd_info(self):
        return home.DvdInfo("Built-in SuperDrive", "disc", "Planet Earth") if self._dvd else None

    def media(self, sel: int):
        import desktop
        return desktop.Media("Evening Light", "The Quiet Hours", "Lakeside Sessions", playing=True, position=83,
                             length=214, volume=0.6, selected=sel)


SCREENS = ["standby", "standby-disc", "standby-nodvd", "settings", "settings-fans", "update", "airplay-code",
           "airplay-code-type", "setup", "setup-name", "setup-network",
           "setup-done", "wifi", "password", "power", "pair", "message", "fans-missing",
           "nowplaying", "stats", "airplay-app", "moonlight-app", "dvd-app", "schedule", "splash"]


def page_for(screen: str, app: FakeApp):
    if screen == "settings":
        pg = home.SettingsPage()
        pg.sel = 1
        return pg
    if screen == "settings-fans":
        pg = home.SettingsPage()
        pg.sel = [i for i, _ in pg.items(app)].index("fans")
        return pg
    if screen.startswith("setup"):
        pg = home.SetupPage()
        pg.step = {"setup": 0, "setup-name": 1, "setup-network": 2, "setup-done": 3}[screen]
        return pg
    if screen == "wifi":
        pg = home.WifiPage()
        pg.found((home.demo_wifi(), ""))
        pg.sel = 2
        return pg
    if screen == "password":
        pg = home.TextPage("Password for “Neighbours”", ["Type the network's password."], "", print,
                           secret=True, icon="wifi", ok="Join")
        pg.text = "correcthorse"
        return pg
    if screen == "power":
        return home.Choice("power", "Power", [], [("Turn Off", None), ("Restart", None),
                                                  ("Restart into macOS…", None), ("Cancel", None)],
                           icon="power")
    if screen == "pair":
        return home.PairPage(home.Host("MacBook-Air", "169.254.88.12"), "4817")
    if screen == "fans-missing":
        st = {"state": "waiting", "why": "the iMac's fan chip (its SMC) isn't answering", "advice": home.fans.SMC_RESET,
              "kernel": ["applesmc: send_byte(0x10, 0x0300) fail: 0x40", "applesmc: driver init failed (ret=-5)!",
                         "modprobe: ERROR: could not insert 'applesmc': Input/output error"]}
        return home.message("Fans", home.fans.page_lines(st, None, Path("/nonexistent")), icon="settings")
    if screen == "message":
        return home.message("Couldn't play this disc",
                            ["The disc may be scratched or dirty, or not a DVD film.",
                             "A DVD from another region of the world may not play in this drive.",
                             "Details: ~/.local/state/rescreen/dvd.log"], icon="dvd")
    if screen in ("airplay-code", "airplay-code-type"):
        app.cfg["airplay"]["pin"] = "4321"
        shown = []
        app.open, app.close = shown.append, lambda page: None
        home.App.airplay_code(app)                                   # the real screen
        if screen == "airplay-code":
            return shown[-1]
        shown[-1].choices[1][1]()                                    # Type your own code...
        shown[-1].text = "24"
        return shown[-1]
    if screen == "nowplaying":
        return home.NowPlayingPage()
    if screen == "stats":
        return home.StatsPage()
    if screen == "airplay-app":
        return home.AirPlayPage()
    if screen == "moonlight-app":
        return home.MoonlightPage()
    if screen == "dvd-app":
        return home.DvdPage()
    if screen == "schedule":
        shown = []
        app.open = shown.append
        home.App.schedule_menu(app, "3.2")
        return shown[-1]
    if screen == "update":
        app.pages = []
        app.version = "2.3"
        shown = []
        app.open, app.close = shown.append, lambda page: None
        saved, home.log = home.log, lambda msg: None
        try:
            home.App.update_checked(app, None, ("ok", "v2.4"))      # the real screen, with GitHub's answer
        finally:
            home.log = saved
        return shown[-1]
    return None


def make(width: int, height: int, screen: str = "standby", toast: str = "", level: float | None = None,
         art: bool = True, style: str = "rescreen", selected: int = 0):
    """Draw a screen. Returns (canvas, view)."""
    cfg = home.load_config(Path("/nonexistent"))
    cfg.set("display", "style", style)
    app = FakeApp(cfg, dvd=screen != "standby-nodvd")
    page = page_for(screen, app)
    dvd = None
    if screen != "standby-nodvd":
        dvd = home.DvdInfo("Built-in SuperDrive", "disc" if screen == "standby-disc" else "none",
                           "Planet Earth" if screen == "standby-disc" else "")
    view = home.make_view(cfg, now=datetime.datetime(2026, 12, 7, 14, 32), links=home.demo_links(),
                          hosts=home.demo_hosts(), paired={"Studio-PC"}, streaming="", airplay="ready",
                          moonlight="ok", hostname="imac-display", dvd=dvd, ssid="Home Network",
                          panel=page.panel(app) if page else None, toast=toast, toast_level=level)
    if page is not None and view.panel is not None and not view.panel.app:
        view.panel.app = getattr(page, "app", "")
    if style == "idisplay" or screen == "splash":
        view.desk = home.make_desk(view, product="iDisplay", selected=selected, running=("airplay",),
                                   disc="Planet Earth" if screen == "standby-disc" else None,
                                   splash=0.25 if screen == "splash" else None)
    canvas = SvgCanvas(width, height)
    use_art = None
    if art:
        try:
            use_art = home.Art(width, height)
        except ImportError:
            use_art = None
    painter = home.Painter(canvas, width, height, home.font_table(lambda name: True), text_width,
                           use_art, SvgImage if use_art else None)
    painter.draw(view)
    return canvas, view


def render(width: int, height: int, screen: str = "standby", toast: str = "", level: float | None = None,
           art: bool = True, style: str = "rescreen", selected: int = 0) -> str:
    return make(width, height, screen, toast, level, art, style, selected)[0].svg()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--size", default="2560x1440")
    ap.add_argument("--screen", choices=SCREENS, default="standby")
    ap.add_argument("--toast", default="")
    ap.add_argument("--level", type=float, default=None, help="for --toast: a bar from 0 to 1")
    ap.add_argument("--plain", action="store_true", help="draw as if Pillow weren't installed")
    ap.add_argument("--style", choices=list(home.STYLES), default="rescreen", help="Settings -> Style")
    ap.add_argument("--dock", type=int, default=0, help="iDisplay: the dock's chosen app (0 = AirPlay)")
    a = ap.parse_args()
    w, h = (int(v) for v in a.size.split("x"))
    Path(a.out).write_text(render(w, h, a.screen, a.toast, a.level, not a.plain, a.style, a.dock),
                           encoding="utf-8")
    print(f"Wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
