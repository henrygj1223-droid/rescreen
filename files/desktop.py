"""The iDisplay style: a desktop with a menu bar and a dock, and each function an app in a window.

ReScreen has two looks, chosen in Settings -> Style. Its own (the default) is drawn by home.py.
This one was asked for by the iMac's owner in December 2026: like a classic Mac desktop, with the
name iDisplay. Every picture here is drawn by this code (the wallpaper, the icons, the iDisplay
picture, the windows and the spinner), so nothing is copied from anyone.

home.py's Painter calls draw() with the View when the style is iDisplay. The drawing works on a
Tk canvas, and on tools/preview.py's stand-in canvas, which makes the same pictures as SVG.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

# The apps in the dock, in order: (id, name)
APPS = [("airplay", "AirPlay"), ("moonlight", "Moonlight"), ("dvd", "DVD Player"), ("iplay", "iPlay"),
        ("stats", "Statistics"), ("update", "Software Update"), ("settings", "Settings"), ("power", "Power")]
APP_NAMES = dict(APPS)

# Window titles for pages that aren't an app's own
WINDOW_TITLES = {"settings": "Settings", "wifi": "Wi-Fi", "power": "Power", "pair": "Moonlight",
                 "update": "Software Update", "pin": "AirPlay", "setup": "Welcome", "macos": "Power",
                 "stats": "Statistics", "airplay": "AirPlay", "moonlight": "Moonlight", "dvd": "DVD Player",
                 "iplay": "iPlay", "schedule": "Software Update"}

# ReScreen's own look (home.py), for Now Playing there
TEXT, MUTED, DIM = "#ffffff", "#aeb6c6", "#8790a4"

# Light windows
INK = "#1d1d1f"
INK2 = "#5b5b62"
INK3 = "#8e8e94"
BLUE = "#2a7cf5"
LINE = "#d9d9de"
WHITE = "#ffffff"
MENU_INK = "#16161a"
ICON_FOR = {"rescreen": "update", "pair": "moonlight", "message": "message", "busy": "message"}


def hint_key(cap: str) -> str | None:
    """The key a click on a key hint ([Esc] Back, [S] Settings) presses, if it's one key."""
    named = {"Esc": "Escape", "Enter": "Return", "Tab": "Tab", "Space": "space"}
    if cap in named:
        return named[cap]
    return cap.lower() if len(cap) == 1 and cap.isalnum() else None


@dataclass
class Desk:
    """What the desktop shows, besides the View's own fields."""
    product: str                                  # iDisplay
    selected: int                                 # the dock's chosen app
    running: tuple[str, ...] = ()                 # apps with a dot under them
    menu_app: str = "iDisplay"                    # bold, next to the logo: the open window's name
    disc: str | None = None                       # a disc on the desktop: its name ("" = no name)
    splash: float | None = None                   # the loading screen: the spinner's turn, 0 to 1
    hover: int | None = None                      # the dock icon under the mouse pointer


@dataclass
class Media:
    """What's playing over AirPlay (the iPlay app, and Now Playing in ReScreen's own look)."""
    title: str
    artist: str = ""
    album: str = ""
    art: str = ""                                 # cover picture's path ("" = none)
    art_stamp: float = 0.0                        # its modification time: a new picture redraws
    playing: bool = True
    position: float = 0.0                         # seconds
    length: float = 0.0
    volume: float | None = None                   # the iMac's own volume, 0 to 1
    controls: bool = True                         # the phone can be told play/pause/next
    selected: int = 1                             # 0 previous, 1 play/pause, 2 next


# ---------------------------------------------------------------------------
# Pictures (Pillow)

def _mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


class DesktopArt:
    """Draws the iDisplay pictures with Pillow. The Painter caches what it gets."""

    HORIZON = 0.70

    def __init__(self, width: int, height: int, seed: int = 11):
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
        self.Image, self.ImageChops, self.ImageDraw, self.ImageFilter = Image, ImageChops, ImageDraw, ImageFilter
        self.LANCZOS = Image.Resampling.LANCZOS
        self.BICUBIC = Image.Resampling.BICUBIC
        self.W, self.H = width, height
        self.seed = seed
        self._wall = None
        self._soft = None

    # -- the wallpaper: hills over a still lake at dusk ------------------------

    def _sky(self, w: int, h: int):
        Image = self.Image
        hz = self.HORIZON * h
        stops = [(0.0, (22, 58, 138)), (0.35, (52, 104, 186)), (0.62, (118, 158, 212)),
                 (0.82, (182, 196, 220)), (1.0, (232, 206, 190))]
        col = Image.new("RGB", (1, h))
        for y in range(h):
            t = min(1.0, y / hz)
            for (t1, c1), (t2, c2) in zip(stops, stops[1:]):
                if t <= t2:
                    col.putpixel((0, y), _mix(c1, c2, (t - t1) / (t2 - t1)))
                    break
        sky = col.resize((w, h), self.BICUBIC)
        # The glow where the sun went down, low on the left
        glow = Image.new("L", (w, h), 0)
        self.ImageDraw.Draw(glow).ellipse([-0.35 * w, hz - 0.20 * h, 0.75 * w, hz + 0.16 * h], fill=210)
        glow = glow.filter(self.ImageFilter.GaussianBlur(0.09 * w))
        sky = Image.composite(Image.new("RGB", (w, h), (250, 168, 104)), sky, glow)
        band = Image.new("L", (w, h), 0)
        self.ImageDraw.Draw(band).rectangle([0, hz - 0.035 * h, w, hz + 0.01 * h], fill=120)
        band = band.filter(self.ImageFilter.GaussianBlur(0.02 * h))
        return Image.composite(Image.new("RGB", (w, h), (255, 196, 150)), sky, band)

    def _ridge(self, w: int, h: int, rng: random.Random, peaks, wobble: float, step: int = 2):
        """A hill line: points (x, y) above the horizon."""
        hz = self.HORIZON * h
        waves = [(rng.uniform(1.5, 7.0), rng.uniform(0, 6.3), rng.uniform(0.3, 1.0)) for _ in range(6)]
        pts = []
        for x in range(-step, w + 2 * step, step):
            u = x / w
            y = 0.0
            for cx, height, left, right in peaks:
                s = left if u < cx else right
                y = max(y, height * math.exp(-((u - cx) / s) ** 2))
            y += wobble * sum(a * math.sin(2 * math.pi * f * u + ph) for f, ph, a in waves) / 3
            pts.append((x, hz - max(0.0, y) * h))
        return pts

    def _fill_ridge(self, img, pts, top, bottom, haze_to=None, haze: float = 0.0):
        Image, w, h = self.Image, img.width, img.height
        hz = self.HORIZON * h
        k = 3                                   # drawn bigger, then shrunk: smooth edges
        mask = Image.new("L", (w * k, h * k), 0)
        self.ImageDraw.Draw(mask).polygon([(x * k, y * k) for x, y in pts + [(w + 4, hz + 2), (-4, hz + 2)]],
                                          fill=255)
        mask = mask.resize((w, h), self.LANCZOS)
        ys = [y for _, y in pts]
        y0 = max(0, int(min(ys)))
        grad = Image.new("RGB", (1, h))
        for y in range(h):
            t = max(0.0, min(1.0, (y - y0) / max(1.0, hz - y0)))
            c = _mix(top, bottom, t)
            if haze_to is not None:
                c = _mix(c, haze_to, haze * t * t)
            grad.putpixel((0, y), c)
        img.paste(grad.resize((w, h)), (0, 0), mask)

    def landscape(self, w: int, h: int):
        Image, ImageDraw, ImageFilter = self.Image, self.ImageDraw, self.ImageFilter
        rng = random.Random(self.seed)
        hz = round(self.HORIZON * h)
        img = self._sky(w, h)
        horizon_col = img.getpixel((w // 2, hz - 2))
        # Far hills, pale with distance; the big hill on the right; low hills on the left
        far = self._ridge(w, h, rng, [(0.30, 0.050, 0.30, 0.22), (0.62, 0.070, 0.16, 0.20)], 0.006)
        self._fill_ridge(img, far, (150, 158, 204), (176, 176, 206), horizon_col, 0.5)
        big = self._ridge(w, h, rng, [(0.78, 0.205, 0.30, 0.17), (0.98, 0.15, 0.10, 0.2)], 0.008)
        self._fill_ridge(img, big, (92, 104, 168), (66, 78, 140), horizon_col, 0.35)
        # light on the slope facing the glow
        shine = Image.new("L", (w, h), 0)
        ImageDraw.Draw(shine).polygon([(0.38 * w, hz), (0.78 * w, hz - 0.205 * h), (0.80 * w, hz)], fill=60)
        img.paste((214, 164, 150), (0, 0, w, h), shine.filter(ImageFilter.GaussianBlur(0.05 * w)).point(
            lambda v: v // 2))
        near = self._ridge(w, h, rng, [(0.10, 0.032, 0.14, 0.20), (0.36, 0.020, 0.12, 0.12)], 0.003)
        self._fill_ridge(img, near, (58, 62, 112), (46, 50, 96))
        # The shore: a thin dark line
        ImageDraw.Draw(img).rectangle([0, hz - 1, w, hz + 1], fill=(40, 44, 86))

        # The lake: the land and sky above, mirrored and smeared, a little darker
        above = img.crop((0, 2 * hz - h, w, hz)) if 2 * hz > h else img.crop((0, 0, w, hz)).resize((w, h - hz))
        mirror = above.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        mirror = mirror.resize((w, max(1, (h - hz) // 7)), self.BICUBIC).resize((w, h - hz), self.BICUBIC)
        mirror = mirror.filter(ImageFilter.GaussianBlur(1.2))
        deep = Image.linear_gradient("L").resize((w, h - hz))
        water = Image.composite(Image.new("RGB", (w, h - hz), (30, 56, 120)), mirror, deep.point(lambda v: v * 3 // 5))
        water = Image.blend(water, Image.new("RGB", water.size, (20, 34, 80)), 0.12)
        img.paste(water, (0, hz))
        # Ripples: thin light streaks, closer together near the shore
        ripple = Image.new("L", (w, h - hz), 0)
        d = ImageDraw.Draw(ripple)
        for _ in range(int(w * 0.35)):
            t = rng.random() ** 1.8
            y = round(t * (h - hz))
            x = rng.uniform(-0.1, 1.0) * w
            d.line([(x, y), (x + rng.uniform(0.01, 0.12) * w * (0.4 + t), y)], fill=rng.randint(14, 34),
                   width=1 if t < 0.5 else 2)
        img.paste((236, 222, 230), (0, hz), ripple.filter(ImageFilter.GaussianBlur(0.4)))
        return img

    def _grain(self, img):
        noise = self.Image.effect_noise(img.size, 3.0)
        return self.ImageChops.add(img, self.Image.merge("RGB", (noise, noise, noise)), 1.0, -128)

    def wallpaper(self):
        if self._wall is None:
            small = self.landscape(max(320, self.W // 2), max(180, self.H // 2))
            self._wall = self._grain(small.resize((self.W, self.H), self.BICUBIC))
        return self._wall

    def softened(self):
        """The wallpaper, blurred: what frosted glass shows through."""
        if self._soft is None:
            self._soft = self.wallpaper().filter(self.ImageFilter.GaussianBlur(max(6, self.W / 90)))
        return self._soft

    # -- shapes ---------------------------------------------------------------

    def _rounded(self, w: int, h: int, r: float, k: int = 3):
        big = self.Image.new("L", (w * k, h * k), 0)
        self.ImageDraw.Draw(big).rounded_rectangle([0, 0, w * k - 1, h * k - 1], radius=r * k, fill=255)
        return big.resize((w, h), self.LANCZOS)

    def _frost(self, img, box, r: float, tint, amount: float, edge: int = 0):
        x1, y1, x2, y2 = (round(v) for v in box)
        w, h = x2 - x1, y2 - y1
        region = self.softened().crop((x1, y1, x2, y2))
        region = self.Image.blend(region, self.Image.new("RGB", (w, h), tint), amount)
        img.paste(region, (x1, y1), self._rounded(w, h, r) if r else None)
        if edge:
            ring = self._rounded(w, h, r)
            inner = self.Image.new("L", (w, h), 0)
            inner.paste(self._rounded(w - 2, h - 2, max(0, r - 1)), (1, 1))
            ring = self.ImageChops.subtract(ring, inner)
            img.paste((255, 255, 255), (x1, y1), ring.point(lambda v: v * edge // 255))

    def _shadow(self, img, box, r: float, blur: float, strength: float, dy: float = 0):
        k = 4
        m = self.Image.new("L", (img.width // k, img.height // k), 0)
        x1, y1, x2, y2 = box
        self.ImageDraw.Draw(m).rounded_rectangle([x1 / k, (y1 + dy) / k, x2 / k, (y2 + dy) / k],
                                                 radius=r / k, fill=255)
        m = m.filter(self.ImageFilter.GaussianBlur(blur / k)).resize(img.size, self.BICUBIC)
        img.paste((0, 0, 0), (0, 0, img.width, img.height), m.point(lambda v: round(v * strength)))

    def desktop(self, menu_h: int, dock_box, dock_r: float):
        """The wallpaper with the menu bar and the dock's glass shelf on it."""
        img = self.wallpaper().copy()
        self._frost(img, (0, 0, self.W, menu_h), 0, (246, 246, 250), 0.74)
        self.ImageDraw.Draw(img).line([(0, menu_h - 1), (self.W, menu_h - 1)], fill=(150, 152, 166))
        self._shadow(img, dock_box, dock_r, blur=dock_r * 1.2, strength=0.30, dy=dock_r * 0.25)
        self._frost(img, dock_box, dock_r, (232, 236, 246), 0.42, edge=110)
        return img

    def window(self, w: int, h: int, r: float, bar: int):
        """A light window with a title bar, and its shadow (margin m on every side)."""
        Image, ImageDraw = self.Image, self.ImageDraw
        m = self.margin(r)
        out = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
        sh = Image.new("L", out.size, 0)
        ImageDraw.Draw(sh).rounded_rectangle([m, m + r * 0.6, m + w, m + h + r * 0.6], radius=r, fill=255)
        out.putalpha(sh.filter(self.ImageFilter.GaussianBlur(m / 2.4)).point(lambda v: round(v * 0.55)))
        body = Image.new("RGB", (w, h), (236, 236, 239))
        top = Image.linear_gradient("L").resize((w, bar))
        tb = Image.composite(Image.new("RGB", (w, bar), (212, 212, 217)), Image.new("RGB", (w, bar), (240, 240, 243)),
                             top)
        body.paste(tb, (0, 0))
        d = ImageDraw.Draw(body)
        d.line([(0, bar - 1), (w, bar - 1)], fill=(186, 186, 192))
        # the three buttons: close (Esc), and two that only look the part
        rr = bar * 0.2
        for i, (col, edge) in enumerate((((255, 96, 88), (222, 70, 64)), ((255, 190, 46), (222, 160, 30)),
                                         ((40, 200, 66), (28, 166, 50)))):
            cx, cy = bar * 0.55 + i * bar * 0.62, bar / 2
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=col, outline=edge)
        mask = self._rounded(w, h, r)
        layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
        layer.paste(body, (m, m), mask)
        ring = self.ImageChops.subtract(mask, self._inset(mask, w, h, r))
        layer.paste((150, 150, 158, 255), (m, m), ring.point(lambda v: v * 3 // 4))
        return Image.alpha_composite(out, layer)

    def _inset(self, mask, w, h, r):
        inner = self.Image.new("L", (w, h), 0)
        inner.paste(self._rounded(w - 2, h - 2, max(0, r - 1)), (1, 1))
        return inner

    @staticmethod
    def margin(r: float) -> int:
        return round(r * 2.4)

    def rounded_picture(self, path: str, size: int, r: float):
        """A cover picture, cropped square and given round corners."""
        Image = self.Image
        im = Image.open(path).convert("RGB")
        s = min(im.size)
        im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2))
        im = im.resize((size, size), self.LANCZOS).convert("RGBA")
        im.putalpha(self._rounded(size, size, r))
        return im

    def blank_cover(self, size: int, r: float, dark: bool = False):
        """No cover picture: a soft gradient with the iPlay note."""
        img = self.icon("iplay", size, plain=True)
        base = self.Image.new("RGBA", (size, size), (0, 0, 0, 0))
        grad = self.Image.linear_gradient("L").resize((size, size))
        top, bottom = ((70, 78, 104), (34, 38, 56)) if dark else ((236, 239, 246), (196, 204, 222))
        tile = self.Image.composite(self.Image.new("RGB", (size, size), bottom),
                                    self.Image.new("RGB", (size, size), top), grad).convert("RGBA")
        tile.putalpha(self._rounded(size, size, r))
        base = self.Image.alpha_composite(base, tile)
        ic = img.resize((size // 2, size // 2), self.LANCZOS)
        base.paste(ic, (size // 4, size // 4), ic)
        return base

    # -- icons ------------------------------------------------------------------

    def _vgrad(self, S: int, top, bottom):
        g = self.Image.linear_gradient("L").resize((S, S))
        return self.Image.composite(self.Image.new("RGB", (S, S), bottom), self.Image.new("RGB", (S, S), top), g)

    def _rgrad(self, S: int, inner, outer):
        g = self.Image.radial_gradient("L").resize((S, S))
        return self.Image.composite(self.Image.new("RGB", (S, S), outer), self.Image.new("RGB", (S, S), inner), g)

    def icon(self, kind: str, size: int, plain: bool = False):
        """A dock icon, size x size, with room for its own shadow."""
        Image, ImageDraw, ImageFilter = self.Image, self.ImageDraw, self.ImageFilter
        kind = ICON_FOR.get(kind, kind)
        k = 4
        S = size * k
        pad = round(S * 0.07)
        box = [pad, round(pad * 0.6), S - pad, S - round(pad * 1.4)]
        bw = box[2] - box[0]
        round_kinds = ("dvd", "iplay", "update")
        shape = Image.new("L", (S, S), 0)
        sd = ImageDraw.Draw(shape)
        if kind in round_kinds:
            sd.ellipse(box, fill=255)
        else:
            sd.rounded_rectangle(box, radius=bw * 0.225, fill=255)

        body = Image.new("RGB", (S, S), (0, 0, 0))
        glyph = Image.new("L", (S, S), 0)
        g = ImageDraw.Draw(glyph)

        def b(x1, y1, x2, y2):
            return [box[0] + x1 * bw, box[1] + y1 * bw, box[0] + x2 * bw, box[1] + y2 * bw]

        def pt(x, y):
            return (box[0] + x * bw, box[1] + y * bw)

        glyph_color = (255, 255, 255)
        if kind == "airplay":
            body = self._vgrad(S, (104, 190, 255), (18, 98, 226))
            g.rounded_rectangle(b(0.17, 0.20, 0.83, 0.66), radius=0.07 * bw, outline=255, width=round(0.068 * bw))
            g.polygon([pt(0.5, 0.46), pt(0.23, 0.86), pt(0.77, 0.86)], fill=0)
            g.polygon([pt(0.5, 0.54), pt(0.31, 0.81), pt(0.69, 0.81)], fill=255)
        elif kind == "moonlight":
            body = self._vgrad(S, (58, 52, 140), (14, 14, 52))
            g.ellipse(b(0.22, 0.20, 0.78, 0.76), fill=255)
            g.ellipse(b(0.38, 0.10, 0.92, 0.64), fill=0)
            for x, y, r in ((0.70, 0.70, 0.022), (0.80, 0.30, 0.016), (0.24, 0.24, 0.014), (0.62, 0.84, 0.012)):
                g.ellipse(b(x - r, y - r, x + r, y + r), fill=255)
            glyph_color = (255, 238, 176)
        elif kind == "dvd":
            body = self._rgrad(S, (250, 250, 252), (170, 174, 184))
            sheen = Image.new("RGB", (S, S), (0, 0, 0))
            sh = ImageDraw.Draw(sheen)
            for i, col in enumerate(((255, 120, 160), (255, 214, 90), (90, 220, 160), (90, 170, 255),
                                     (190, 120, 255), (255, 120, 160))):
                sh.pieslice(b(0, 0, 1, 1), -100 + i * 60, -40 + i * 60, fill=col)
            sheen = sheen.filter(ImageFilter.GaussianBlur(bw * 0.06))
            body = Image.blend(body, sheen, 0.22)
            ring = ImageDraw.Draw(body)
            ring.ellipse(b(0.30, 0.30, 0.70, 0.70), fill=(226, 228, 234), outline=(176, 180, 190), width=round(bw * 0.01))
            ring.ellipse(b(0.40, 0.40, 0.60, 0.60), fill=(200, 204, 212))
            sd.ellipse(b(0.455, 0.455, 0.545, 0.545), fill=0)        # the hole
            glyph_color = None
        elif kind == "iplay":
            body = self._rgrad(S, (238, 240, 244), (150, 154, 164))  # the silver rim
            inner = Image.new("L", (S, S), 0)
            ImageDraw.Draw(inner).ellipse(b(0.07, 0.07, 0.93, 0.93), fill=255)
            blue = self._vgrad(S, (96, 186, 255), (10, 64, 196))
            body.paste(blue, (0, 0), inner)
            swoosh = Image.new("L", (S, S), 0)
            ImageDraw.Draw(swoosh).ellipse(b(-0.3, 0.42, 1.3, 1.4), fill=70)
            body.paste((140, 210, 255), (0, 0), self.ImageChops.multiply(swoosh, inner).filter(
                ImageFilter.GaussianBlur(bw * 0.03)))
            # two beamed notes
            g.ellipse(b(0.25, 0.60, 0.45, 0.76), fill=255)
            g.ellipse(b(0.55, 0.52, 0.75, 0.68), fill=255)
            g.rectangle(b(0.405, 0.27, 0.455, 0.68), fill=255)
            g.rectangle(b(0.705, 0.19, 0.755, 0.60), fill=255)
            g.polygon([pt(0.405, 0.27), pt(0.755, 0.19), pt(0.755, 0.30), pt(0.405, 0.38)], fill=255)
        elif kind == "stats":
            body = self._vgrad(S, (58, 62, 74), (18, 20, 26))
            grid = ImageDraw.Draw(body)
            for i in range(1, 5):
                y = box[1] + bw * (0.18 + i * 0.15)
                grid.line([(box[0] + bw * 0.12, y), (box[0] + bw * 0.88, y)], fill=(40, 92, 66), width=max(1, k))
            pts = [pt(0.12, 0.70), pt(0.26, 0.58), pt(0.38, 0.64), pt(0.52, 0.36), pt(0.64, 0.46),
                   pt(0.76, 0.28), pt(0.88, 0.34)]
            g.line(pts, fill=255, width=round(0.05 * bw), joint="curve")
            for p in pts:
                rr = 0.025 * bw
                g.ellipse([p[0] - rr, p[1] - rr, p[0] + rr, p[1] + rr], fill=255)
            glyph_color = (92, 236, 140)
        elif kind == "update":
            body = self._vgrad(S, (120, 206, 255), (24, 104, 224))
            w_ = round(0.075 * bw)
            g.arc(b(0.18, 0.18, 0.82, 0.82), 300, 240, fill=255, width=w_)
            g.polygon([pt(0.68, 0.10), pt(0.80, 0.33), pt(0.55, 0.30)], fill=255)
            g.rectangle(b(0.465, 0.30, 0.535, 0.56), fill=255)
            g.polygon([pt(0.36, 0.52), pt(0.64, 0.52), pt(0.5, 0.70)], fill=255)
        elif kind == "settings":
            body = self._vgrad(S, (214, 216, 222), (132, 136, 146))
            cx, cy = pt(0.5, 0.5)
            for i in range(10):
                a = math.radians(i * 36)
                ca, sa = math.cos(a), math.sin(a)
                pts = [(cx + (ca * al - sa * ac) * bw, cy + (sa * al + ca * ac) * bw)
                       for al, ac in ((0.20, -0.07), (0.37, -0.055), (0.37, 0.055), (0.20, 0.07))]
                g.polygon(pts, fill=255)
            g.ellipse(b(0.20, 0.20, 0.80, 0.80), fill=255)
            g.ellipse(b(0.36, 0.36, 0.64, 0.64), fill=0)
            g.ellipse(b(0.43, 0.43, 0.57, 0.57), fill=255)
            glyph_color = (78, 82, 92)
        elif kind == "power":
            body = self._vgrad(S, (255, 128, 116), (206, 40, 52))
            g.arc(b(0.24, 0.26, 0.76, 0.78), 300, 240, fill=255, width=round(0.075 * bw))
            g.rounded_rectangle(b(0.462, 0.16, 0.538, 0.50), radius=0.038 * bw, fill=255)
        elif kind == "wifi":
            body = self._vgrad(S, (104, 190, 255), (18, 98, 226))
            for r in (0.36, 0.25, 0.14):
                g.arc(b(0.5 - r, 0.68 - r, 0.5 + r, 0.68 + r), 225, 315, fill=255, width=round(0.07 * bw))
            g.ellipse(b(0.452, 0.632, 0.548, 0.728), fill=255)
        elif kind == "idisplay":
            body = self._vgrad(S, (110, 196, 255), (30, 110, 230))
            g.rounded_rectangle(b(0.16, 0.20, 0.84, 0.64), radius=0.05 * bw, fill=255)
            g.rectangle(b(0.22, 0.26, 0.78, 0.56), fill=0)
            g.polygon([pt(0.44, 0.64), pt(0.56, 0.64), pt(0.59, 0.78), pt(0.41, 0.78)], fill=255)
            g.rounded_rectangle(b(0.32, 0.77, 0.68, 0.82), radius=0.02 * bw, fill=255)
        else:                                       # message: ! in a circle
            body = self._vgrad(S, (214, 216, 222), (132, 136, 146))
            g.ellipse(b(0.2, 0.2, 0.8, 0.8), outline=255, width=round(0.07 * bw))
            g.rounded_rectangle(b(0.462, 0.32, 0.538, 0.56), radius=0.03 * bw, fill=255)
            g.ellipse(b(0.457, 0.61, 0.543, 0.695), fill=255)
            glyph_color = (60, 62, 70)

        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        if not plain:
            shadow = shape.filter(ImageFilter.GaussianBlur(S * 0.025)).point(lambda v: round(v * 0.45))
            shadow = self.ImageChops.offset(shadow, 0, round(S * 0.022))
            img.paste((0, 0, 0, 255), (0, 0), shadow)
        body = body.convert("RGBA")
        if glyph_color is not None:
            gs = glyph.filter(ImageFilter.GaussianBlur(S * 0.012)).point(lambda v: round(v * 0.35))
            body.paste((0, 0, 0, 255), (0, round(S * 0.012)), gs)
            body.paste(glyph_color + (255,), (0, 0), glyph)
        # gloss: light on the top half
        gloss = Image.new("L", (S, S), 0)
        ImageDraw.Draw(gloss).ellipse([box[0] - bw * 0.25, box[1] - bw * 0.62, box[2] + bw * 0.25,
                                       box[1] + bw * 0.50], fill=255)
        fade = Image.linear_gradient("L").resize((S, S)).point(lambda v: max(0, 255 - v * 2))
        gloss = self.ImageChops.multiply(gloss, fade).point(lambda v: round(v * 0.30))
        body.paste((255, 255, 255, 255), (0, 0), self.ImageChops.multiply(gloss, shape))
        # a fine darker edge
        edge = self.ImageChops.subtract(shape, shape.filter(ImageFilter.MinFilter(max(3, (k * 2) | 1))))
        body.paste((0, 0, 0, 255), (0, 0), edge.point(lambda v: round(v * 0.22)))
        cut = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        cut.paste(body, (0, 0), shape)
        img = Image.alpha_composite(img, cut)
        return img.resize((size, size), self.LANCZOS)

    # -- the iDisplay picture ------------------------------------------------------

    @staticmethod
    def monitor_screen(w: int) -> tuple[int, int, int, int]:
        """Where the screen is in monitor(w): the box text can go in."""
        return round(0.040 * w), round(0.040 * w), round(0.960 * w), round(0.562 * w)

    @staticmethod
    def monitor_height(w: int) -> int:
        return round(0.955 * w)

    def monitor(self, w: int):
        """An all-in-one display on its stand, front on. The screen is left dark."""
        Image, ImageDraw, ImageFilter = self.Image, self.ImageDraw, self.ImageFilter
        k = 2
        W = w * k
        H = self.monitor_height(w) * k
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        def grad_shape(poly_or_box, top, bottom, rounded=0.0, horizontal=False):
            mask = Image.new("L", (W, H), 0)
            d = ImageDraw.Draw(mask)
            if isinstance(poly_or_box[0], tuple):
                d.polygon(poly_or_box, fill=255)
                ys = [p[1] for p in poly_or_box]
                xs = [p[0] for p in poly_or_box]
                bx = (min(xs), min(ys), max(xs), max(ys))
            else:
                d.rounded_rectangle(poly_or_box, radius=rounded, fill=255)
                bx = poly_or_box
            x1, y1, x2, y2 = (round(v) for v in bx)
            gw, gh = max(1, x2 - x1), max(1, y2 - y1)
            lin = Image.linear_gradient("L")
            if horizontal:
                lin = lin.rotate(90, expand=True)
            g = Image.composite(Image.new("RGB", (gw, gh), bottom), Image.new("RGB", (gw, gh), top),
                                lin.resize((gw, gh)))
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            layer.paste(g, (x1, y1))
            out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            out.paste(layer, (0, 0), mask)
            return out

        u = W
        # the foot's shadow on the table
        shadow = Image.new("L", (W, H), 0)
        ImageDraw.Draw(shadow).ellipse([0.24 * u, 0.915 * u, 0.76 * u, 0.955 * u], fill=150)
        img.paste((0, 0, 0, 255), (0, 0), shadow.filter(ImageFilter.GaussianBlur(0.012 * u)))
        # stand: the neck, then the foot
        img = Image.alpha_composite(img, grad_shape([(0.385 * u, 0.70 * u), (0.615 * u, 0.70 * u),
                                                     (0.600 * u, 0.905 * u), (0.400 * u, 0.905 * u)],
                                                    (150, 154, 162), (214, 217, 223)))
        img = Image.alpha_composite(img, grad_shape([0.30 * u, 0.896 * u, 0.70 * u, 0.928 * u],
                                                    (240, 241, 244), (176, 179, 186), rounded=0.012 * u))
        # body: aluminium all round, black glass in front of the screen
        img = Image.alpha_composite(img, grad_shape([0, 0, u, 0.735 * u], (226, 228, 232), (194, 197, 203),
                                                    rounded=0.028 * u))
        img = Image.alpha_composite(img, grad_shape([0.004 * u, 0.004 * u, 0.996 * u, 0.602 * u],
                                                    (22, 22, 26), (10, 10, 12), rounded=0.025 * u))
        sx1, sy1, sx2, sy2 = (v * k for v in self.monitor_screen(w))
        img = Image.alpha_composite(img, grad_shape([sx1, sy1, sx2, sy2], (12, 14, 22), (4, 4, 8)))
        d = ImageDraw.Draw(img)
        d.line([(0.004 * u, 0.602 * u), (0.996 * u, 0.602 * u)], fill=(150, 152, 158, 255), width=k)
        # a reflection across the glass
        glare = Image.new("L", (W, H), 0)
        ImageDraw.Draw(glare).polygon([(0.004 * u, 0.004 * u), (0.56 * u, 0.004 * u), (0.004 * u, 0.48 * u)],
                                      fill=26)
        glass = Image.new("L", (W, H), 0)
        ImageDraw.Draw(glass).rounded_rectangle([0.004 * u, 0.004 * u, 0.996 * u, 0.602 * u],
                                                radius=0.025 * u, fill=255)
        img.paste((255, 255, 255, 255), (0, 0), self.ImageChops.multiply(glare, glass))
        return img.resize((w, self.monitor_height(w)), self.LANCZOS)

    def spinner(self, size: int, turn: float = 0.0, color=(238, 238, 242)):
        """Twelve spokes, brightest at the top: the loading circle."""
        Image, ImageDraw = self.Image, self.ImageDraw
        k = 4
        S = size * k
        alpha_all = Image.new("L", (S, S), 0)
        for i in range(12):
            a = math.radians(i * 30 - 90)
            age = (turn * 12 - i) % 12                 # 0: the brightest spoke
            alpha = round(255 * (1.0 - 0.75 * age / 12))
            spoke = Image.new("L", (S, S), 0)
            d = ImageDraw.Draw(spoke)
            r1, r2, wd = 0.26 * S, 0.47 * S, 0.085 * S
            c = S / 2
            x1, y1 = c + math.cos(a) * r1, c + math.sin(a) * r1
            x2, y2 = c + math.cos(a) * r2, c + math.sin(a) * r2
            d.line([(x1, y1), (x2, y2)], fill=alpha, width=round(wd))
            for x, y in ((x1, y1), (x2, y2)):
                d.ellipse([x - wd / 2, y - wd / 2, x + wd / 2, y + wd / 2], fill=alpha)
            alpha_all = self.ImageChops.lighter(alpha_all, spoke)
        img = Image.new("RGBA", (S, S), color + (0,))
        img.putalpha(alpha_all)
        return img.resize((size, size), self.LANCZOS)


# ---------------------------------------------------------------------------
# Drawing on the canvas (pt is home.Painter)

def art(pt) -> DesktopArt | None:
    if pt.art is None:
        return None
    if getattr(pt, "desk_art", None) is None:
        pt.desk_art = DesktopArt(pt.W, pt.H)
    return pt.desk_art


def dock_layout(pt, n: int) -> tuple[tuple[int, int, int, int], int, int, list[int]]:
    """The dock's shelf box, icon size, the icons' top y, and each icon's left x."""
    p = pt.p
    size, gap, pad = p(112), p(26), p(22)
    w = n * size + (n - 1) * gap + 2 * pad + p(30)            # a little extra before Power
    x1 = (pt.W - w) / 2
    y2 = pt.H - p(14)
    y1 = y2 - size - 2 * pad + p(10)
    xs = []
    x = x1 + pad
    for i in range(n):
        if i == n - 1:
            x += p(30)
        xs.append(round(x))
        x += size + gap
    return (round(x1), round(y1), round(x1 + w), round(y2)), size, round(y1 + pad - p(14)), xs


def shadow_text(pt, x, y, text, size, color=WHITE, weight="normal", anchor="nw", **kw):
    """White text over the wallpaper, with a soft dark copy underneath so it reads anywhere."""
    pt.text(x + pt.p(2), y + pt.p(3), text, size, "#1a2342", weight, anchor=anchor, **kw)
    return pt.text(x, y, text, size, color, weight, anchor=anchor, **kw)


def draw(pt, v) -> None:
    d: Desk = v.desk
    c, p, W, H = pt.c, pt.p, pt.W, pt.H
    a = art(pt)
    if d.splash is not None:
        splash(pt, d)
        return
    menu_h = p(54)
    dock_box, size, iy, xs = dock_layout(pt, len(APPS))
    dock_r = p(30)
    if a:
        pt.image(0, 0, ("desk", menu_h, dock_box), lambda: a.desktop(menu_h, dock_box, dock_r), big=True)
    else:
        c.create_rectangle(0, 0, W, H * 0.7, fill="#5a86c8", outline="")
        c.create_rectangle(0, H * 0.7, W, H, fill="#2f4f8e", outline="")
        c.create_rectangle(0, 0, W, menu_h, fill="#ededf2", outline="")
        pt.round_rect(*dock_box, dock_r, fill="#c9d1e3", outline="#e8ecf5")

    menu_bar(pt, d, v, menu_h)
    if d.disc is not None:
        disc_icon(pt, d.disc, menu_h)

    # the dock: the chosen app (keys) or the one under the pointer is bigger, with its name
    half_gap = p(13)
    named = None
    for i, ((kind, name), x) in enumerate(zip(APPS, xs)):
        pt.hit(x - half_gap, dock_box[1] - p(30), x + size + half_gap, H, ("dock", i))
        sel = i == d.hover if d.hover is not None else (i == d.selected and v.panel is None)
        s = round(size * 1.22) if sel else size
        ix = x - (s - size) / 2
        iy_ = iy - (s - size) - (p(8) if sel else 0)
        dock_icon(pt, ix, iy_, s, kind)
        if kind in d.running:
            pt.dot(x + size / 2, dock_box[3] - p(9), p(5), "#1b1b22")
        if sel:
            named = (x + size / 2, iy_ - p(18), name)

    if v.panel is not None:
        window(pt, v.panel, menu_h, dock_box[1])
    if named:
        label(pt, *named)                   # over a window, if one is open
    if v.toast:
        pt.toast(v.toast, v.toast_level)


def dock_icon(pt, x, y, s, kind, **kw):
    a = art(pt)
    if a:
        return pt.image(x, y, ("dicon", kind, s), lambda: a.icon(kind, s), **kw)
    return pt.icon(x, y, s, ICON_FOR.get(kind, kind) if kind not in ("iplay", "stats", "update") else "message",
                   **kw)


def label(pt, cx, bottom, text):
    p = pt.p
    f = pt.font(26, "medium")
    w = pt.measure(text, f) + p(36)
    h = p(46)
    pt.pill(cx - w / 2, bottom - h, cx + w / 2, bottom, p(12), (28, 30, 38, 200))
    pt.text(cx, bottom - h / 2, text, 26, WHITE, "medium", anchor="center")


def menu_bar(pt, d: Desk, v, menu_h: int) -> None:
    p = pt.p
    y = menu_h / 2
    # the logo: a little display
    x = p(30)
    pt.round_rect(x, y - p(13), x + p(34), y + p(9), p(4), fill=MENU_INK, outline="")
    pt.c.create_rectangle(x + p(3), y - p(10), x + p(31), y + p(5), fill="#9db8e8", outline="")
    pt.c.create_polygon(x + p(14), y + p(9), x + p(20), y + p(9), x + p(22), y + p(15), x + p(12), y + p(15),
                        fill=MENU_INK, outline="")
    x += p(58)
    t = pt.text(x, y, d.menu_app, 26, MENU_INK, "bold", anchor="w")
    x = pt.c.bbox(t)[2] + p(44)
    # the display's name and what it's doing
    t = pt.text(x, y, v.name, 25, MENU_INK, "medium", anchor="w")
    x = pt.c.bbox(t)[2] + p(24)
    r = p(7)
    pt.dot(x + r, y, r, v.status_color)
    t = pt.text(x + 2 * r + p(10), y, v.status, 25, "#2c2c34", anchor="w")
    left = pt.c.bbox(t)[2] + p(44)
    # date and time; before them, the network, as much of it as fits
    right = pt.W - p(30)
    t = pt.text(right, y, f"{v.date}   {v.clock}", 26, MENU_INK, "medium", anchor="e")
    right = pt.c.bbox(t)[0] - p(40)
    sep = "   \u00b7   "
    parts = v.footer.split(sep)
    f = pt.font(24)
    while parts and pt.measure(sep.join(parts), f) > right - left:
        parts.pop()
    if parts:
        pt.text(right, y, sep.join(parts), 24, "#2c2c34", anchor="e")


def disc_icon(pt, title: str, menu_h: int) -> None:
    p = pt.p
    s = p(120)
    x = pt.W - p(70) - s
    y = menu_h + p(46)
    dock_icon(pt, x, y, s, "dvd")
    shadow_text(pt, x + s / 2, y + s + p(8), title or "DVD", 24, WHITE, "medium", anchor="n",
                width=p(260), justify="center")
    pt.hit(x - p(20), y - p(10), x + s + p(20), y + s + p(60), ("disc",))


def splash(pt, d: Desk) -> None:
    """The loading screen: black, the iDisplay picture, and the loading circle below it."""
    p = pt.p
    a = art(pt)
    pt.c.create_rectangle(0, 0, pt.W, pt.H, fill="#000000", outline="")
    mw = p(760)
    mh = DesktopArt.monitor_height(mw)
    x, y = (pt.W - mw) / 2, (pt.H - mh) / 2 - p(110)
    if a:
        pt.image(x, y, ("monitor", mw), lambda: a.monitor(mw))
    sx1, sy1, sx2, sy2 = DesktopArt.monitor_screen(mw)
    pt.text(x + (sx1 + sx2) / 2, y + (sy1 + sy2) / 2, d.product, 104, WHITE, "semibold", anchor="center")
    spinner(pt, pt.W / 2, y + mh + p(150), p(84), d.splash or 0.0)


def spinner(pt, cx, cy, size, turn: float, tags="spin") -> None:
    """The loading circle, drawn with lines so it can turn without Pillow."""
    p = pt.p
    lead = int(turn * 12) % 12
    for i in range(12):
        ang = math.radians(i * 30 - 90)
        age = (lead - i) % 12
        shade = round(238 * (1.0 - 0.72 * age / 11))
        col = "#%02x%02x%02x" % (shade, shade, min(255, shade + 4))
        r1, r2 = 0.26 * size, 0.47 * size
        pt.c.create_line(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1, cx + math.cos(ang) * r2,
                         cy + math.sin(ang) * r2, fill=col, width=max(2, round(0.085 * size)),
                         capstyle="round", tags=tags)


# -- windows ----------------------------------------------------------------------

def window(pt, pn, top: int, bottom: int) -> None:
    """A page (settings, a message, an app) as a light window over the desktop."""
    c, p, W = pt.c, pt.p, pt.W
    mark = len(pt.hits)                 # the window's click areas, moved with it below
    media = getattr(pn, "media", None)
    ww = p(1240 if pn.style == "list" else 1000 if media is None else 900)
    bar = p(58)
    pad = p(44)
    inner = ww - 2 * pad
    x1 = (W - ww) / 2
    cx = W / 2
    items = []
    y = bar + pad - p(8)
    top_y = y
    title = WINDOW_TITLES.get(pn.app or pn.kind, "") if pn.style != "list" else pn.title
    if media is not None:
        y = media_window(pt, pn, media, x1, y, ww, pad)
    else:
        if pn.style != "list":
            if pn.icon:
                s = p(104)
                items.append(dock_icon(pt, cx - s / 2, y, s, pn.icon, tags="pn"))
                y += s + p(20)
            t = pt.text(cx, y, pn.title, 40, INK, "semibold", anchor="n", width=inner, justify="center", tags="pn")
            y = pt.bottom(t) + p(16)
        for line in pn.lines:
            if not line:
                y += p(12)
                continue
            t = pt.text(cx, y, line, 28, INK2, anchor="n", width=inner, justify="center", tags="pn")
            y = pt.bottom(t) + p(10)
        if pn.big:
            y += p(8)
            t = pt.text(cx, y, pn.big, 140, BLUE, "light", anchor="n", tags="pn")
            y = pt.bottom(t)
        if pn.entry is not None:
            y += p(24)
            fh = p(80)
            fx = x1 + pad
            pt.round_rect(fx, y, fx + inner, y + fh, p(12), fill=WHITE, outline="#b9b9c2", width=max(1, p(2)),
                          tags="pn")
            pt.text(fx + p(24), y + fh / 2, pn.entry, 32, INK, anchor="w", tags="pn")
            caret = fx + p(24) + pt.measure(pn.entry, pt.font(32)) + p(4)
            c.create_rectangle(caret, y + p(18), caret + max(2, p(3)), y + fh - p(18), fill=BLUE, outline="",
                               tags="pn")
            y += fh
        if pn.rows:
            if y > top_y:
                y += p(30)
            y = (list_rows if pn.style == "list" else button_rows)(pt, pn, x1 + pad, y, inner)
    if pn.keys:
        y += p(38)
        key_hints(pt, pn.keys, y + p(20), cx)
        y += p(40)
    if pn.note:
        y += p(14)
        t = pt.text(cx, y, pn.note, 22, INK3, anchor="n", width=inner, justify="center", tags="pn")
        y = pt.bottom(t)
    height = y + pad - p(8)
    room = bottom - top
    oy = round(top + max(p(10), (room - height) / 2))
    c.move("pn", 0, oy)
    box = (round(x1), oy, round(x1 + ww), oy + round(height))
    pt.hits[mark:] = [(hx1, hy1 + oy, hx2, hy2 + oy, act) for hx1, hy1, hx2, hy2, act in pt.hits[mark:]]
    pt.hits.insert(mark, (*box, ("window",)))           # under the rest: a click on nothing does nothing
    rr = bar * 0.2
    close_x, close_y = box[0] + bar * 0.55, oy + bar / 2
    pt.hit(close_x - rr * 1.8, close_y - rr * 1.8, close_x + rr * 1.8, close_y + rr * 1.8, ("key", "Escape"))
    r = p(20)
    a = art(pt)
    if a:
        m = a.margin(r)
        under = pt.image(box[0] - m, box[1] - m, ("window", box, r, bar), lambda: a.window(box[2] - box[0],
                                                                                         box[3] - box[1], r, bar))
    else:
        under = pt.round_rect(*box, r, fill="#ececef", outline="#9a9aa2")
        c.create_line(box[0], box[1] + bar, box[2], box[1] + bar, fill="#bdbdc4", tags="pnbar")
        for i, col in enumerate(("#ff6058", "#ffbe2e", "#28c842")):
            pt.dot(box[0] + bar * 0.55 + i * bar * 0.62, close_y, rr, col)
    first = c.find_withtag("pn")
    if first:
        c.tag_lower(under, first[0])
    if title:
        pt.text(cx, oy + bar / 2, title, 26, "#3a3a40", "semibold", anchor="center")


def key_hints(pt, keys, y, cx) -> None:
    p = pt.p
    kf, lf = pt.font(22, "semibold"), pt.font(24)
    parts = [(k, lb, max(p(42), pt.measure(k, kf) + p(24)), pt.measure(lb, lf)) for k, lb in keys]
    gap_in, gap_out = p(10), p(34)
    total = sum(kw + gap_in + lw for _, _, kw, lw in parts) + gap_out * (len(parts) - 1)
    x = cx - total / 2
    for k, lb, kw, lw in parts:
        if hint_key(k):
            pt.hit(x - p(6), y - p(26), x + kw + gap_in + lw + p(6), y + p(26), ("key", hint_key(k)))
        pt.round_rect(x, y - p(20), x + kw, y + p(20), p(8), fill="#fbfbfc", outline="#c4c4cc", tags="pn")
        pt.text(x + kw / 2, y, k, 22, INK, "semibold", anchor="center", tags="pn")
        pt.text(x + kw + gap_in, y, lb, 24, INK2, anchor="w", tags="pn")
        x += kw + gap_in + lw + gap_out


def button_rows(pt, pn, x, y, inner) -> int:
    p = pt.p
    bw, bh = min(inner, p(600)), p(72)
    bx = x + (inner - bw) / 2
    for i, row in enumerate(pn.rows):
        sel = i == pn.selected
        pt.hit(bx, y, bx + bw, y + bh, ("button", i))
        if sel:
            pt.pill(bx, y, bx + bw, y + bh, p(14), (42, 124, 245, 255), tags="pn")
        else:
            pt.round_rect(bx, y, bx + bw, y + bh, p(14), fill=WHITE, outline="#c4c4cc", width=max(1, p(2)),
                          tags="pn")
        pt.text(bx + bw / 2, y + bh / 2, row.label, 29, WHITE if sel else INK, "medium" if sel else "normal",
                anchor="center", tags="pn")
        y += bh + p(14)
    return y - p(14)


def list_rows(pt, pn, x, y, inner) -> int:
    p = pt.p
    rh = p(70)
    n = len(pn.rows)
    top = 0 if n <= pn.max_rows else max(0, min(pn.selected - pn.max_rows // 2, n - pn.max_rows))
    shown = pn.rows[top:top + pn.max_rows]
    h = rh * len(shown)
    pt.round_rect(x, y, x + inner, y + h, p(14), fill=WHITE, outline="#cfcfd6", width=max(1, p(2)), tags="pn")
    for j, row in enumerate(shown):
        i = top + j
        ry = y + j * rh
        pt.hit(x, ry, x + inner, ry + rh, ("row", i))
        sel = i == pn.selected
        if sel:
            pt.pill(x + p(5), ry + p(4), x + inner - p(5), ry + rh - p(4), p(10), (42, 124, 245, 255), tags="pn")
        elif j > 0 and i - 1 != pn.selected:
            pt.c.create_line(x + p(26), ry, x + inner - p(26), ry, fill=LINE, width=1, tags="pn")
        pt.text(x + p(28), ry + rh / 2, row.label, 28, WHITE if sel else INK, anchor="w", tags="pn")
        vx = x + inner - p(28)
        if row.chevron:
            pt.text(vx, ry + rh / 2 - p(2), "›", 38, WHITE if sel else INK3, anchor="e", tags="pn")
            vx -= p(32)
        if row.value:
            pt.text(vx, ry + rh / 2, row.value, 27, WHITE if sel else INK2, anchor="e", tags="pn")
    if top > 0:
        pt.text(x + inner / 2, y - p(6), "▲", 16, INK3, anchor="s", tags="pn")
        pt.hit(x + inner / 2 - p(60), y - p(30), x + inner / 2 + p(60), y, ("scroll", -1))
    if top + len(shown) < n:
        pt.text(x + inner / 2, y + h + p(4), "▼", 16, INK3, anchor="n", tags="pn")
        pt.hit(x + inner / 2 - p(60), y + h, x + inner / 2 + p(60), y + h + p(30), ("scroll", 1))
    return y + h


# -- what's playing ---------------------------------------------------------------

def fmt_time(s: float) -> str:
    s = max(0, int(s))
    return f"{s // 60}:{s % 60:02d}"


def cover(pt, x, y, size, m: Media, r, tags="pn", dark: bool = False):
    a = art(pt)
    if a is None:
        return pt.round_rect(x, y, x + size, y + size, r, fill="#c8cede", outline="", tags=tags)
    if m.art:
        key = ("cover", m.art, m.art_stamp, size)

        def make():
            try:
                return a.rounded_picture(m.art, size, r)
            except Exception:   # noqa: BLE001  (a broken picture shows the blank one)
                return a.blank_cover(size, r, dark)
        return pt.image(x, y, key, make, tags=tags)
    return pt.image(x, y, ("blankcover", size, dark), lambda: a.blank_cover(size, r, dark), tags=tags)


def slider(pt, x1, x2, y, level, light: bool, tags="pn", knob=True):
    p = pt.p
    track = (0, 0, 0, 40) if light else (255, 255, 255, 60)
    fill = (42, 124, 245, 255) if light else (255, 255, 255, 240)
    pt.pill(x1, y - p(5), x2, y + p(5), p(5), track, tags=tags)
    fx = x1 + (x2 - x1) * max(0.0, min(1.0, level))
    if fx - x1 >= p(10):
        pt.pill(x1, y - p(5), fx, y + p(5), p(5), fill, tags=tags)
    if knob:
        pt.dot(fx, y, p(13), "#ffffff", tags=tags)
        if light:
            pt.c.create_oval(fx - p(13), y - p(13), fx + p(13), y + p(13), outline="#b8b8c0", tags=tags)


def controls(pt, cx, y, m: Media, ink: str, sel_fill, tags="pn"):
    """Previous, play/pause and next, with the chosen one ringed."""
    p = pt.p
    gap = p(150)
    for i, dx in enumerate((-gap, 0, gap)):
        x = cx + dx
        big = i == 1
        r = p(54) if big else p(40)
        if m.controls:
            pt.hit(x - r, y - r, x + r, y + r, ("media", i))
        if m.controls and i == m.selected:
            pt.pill(x - r, y - r, x + r, y + r, r, sel_fill, tags=tags)
        col = ink if m.controls else "#9a9aa2"
        if i == 1:
            if m.playing:
                for bx in (-p(15), p(7)):
                    pt.c.create_rectangle(x + bx, y - p(22), x + bx + p(10), y + p(22), fill=col, outline="", tags=tags)
            else:
                pt.c.create_polygon(x - p(14), y - p(24), x - p(14), y + p(24), x + p(24), y, fill=col, outline="",
                                    tags=tags)
        else:
            sgn = -1 if i == 0 else 1
            for off in (0, p(20)):
                tip = x + sgn * (p(18) - off) + sgn * p(4)
                back = tip - sgn * p(22)
                pt.c.create_polygon(back, y - p(15), back, y + p(15), tip, y, fill=col, outline="", tags=tags)


def media_window(pt, pn, m: Media, x1, y, ww, pad) -> int:
    """iPlay: a big cover, the song, the buttons under the cover, the volume, and where the song is."""
    p = pt.p
    cx = x1 + ww / 2
    size = p(520)
    cover(pt, cx - size / 2, y, size, m, p(18))
    y += size + p(30)
    t = pt.text(cx, y, m.title or "Not playing", 36, INK, "semibold", anchor="n", width=ww - 2 * pad,
                justify="center", tags="pn")
    y = pt.bottom(t) + p(6)
    sub = " — ".join(s for s in (m.artist, m.album) if s)
    if sub:
        t = pt.text(cx, y, sub, 27, INK2, anchor="n", width=ww - 2 * pad, justify="center", tags="pn")
        y = pt.bottom(t)
    y += p(70)
    controls(pt, cx, y, m, INK, (42, 124, 245, 60))
    y += p(90)
    if m.volume is not None:
        vx1, vx2 = x1 + pad + p(50), x1 + ww - pad - p(50)
        pt.text(vx1 - p(16), y, "\U0001f508", 24, INK3, anchor="e", tags="pn")
        slider(pt, vx1, vx2, y, m.volume, True)
        pt.hit(vx1 - p(24), y - p(26), vx2 + p(24), y + p(26), ("volume", vx1, vx2))
        pt.text(vx2 + p(16), y, "\U0001f50a", 24, INK3, anchor="w", tags="pn")
        y += p(60)
    px1, px2 = x1 + pad, x1 + ww - pad
    if m.length > 0:
        slider(pt, px1, px2, y, m.position / m.length, True, knob=False)
        y += p(30)
        pt.text(px1, y, fmt_time(m.position), 22, INK3, anchor="nw", tags="pn")
        pt.text(px2, y, "-" + fmt_time(m.length - m.position), 22, INK3, anchor="ne", tags="pn")
        y += p(30)
    return y


def media_panel(pt, pn, m: Media, x1, y, pw, pad) -> int:
    """Now Playing in ReScreen's own look: the cover on the left, the song on the right."""
    p = pt.p
    size = p(400)
    cover(pt, x1 + pad, y, size, m, p(20), dark=True)
    tx = x1 + pad + size + p(50)
    tw = pw - 2 * pad - size - p(50)
    ty = y + p(10)
    t = pt.text(tx, ty, "Now Playing", 26, MUTED, "medium", tags="pn")
    ty = pt.bottom(t) + p(16)
    t = pt.text(tx, ty, m.title or "Not playing", 44, TEXT, "semibold", width=tw, tags="pn")
    ty = pt.bottom(t) + p(10)
    for s in (m.artist, m.album):
        if s:
            t = pt.text(tx, ty, s, 30, MUTED, width=tw, tags="pn")
            ty = pt.bottom(t) + p(6)
    ty = max(ty + p(40), y + size - p(150))
    controls(pt, tx + p(150) + p(54), ty, m, TEXT, (255, 255, 255, 46))
    ty += p(90)
    if m.length > 0:
        slider(pt, tx, tx + tw, ty, m.position / m.length, False, knob=False)
        pt.text(tx, ty + p(18), fmt_time(m.position), 22, DIM, tags="pn")
        pt.text(tx + tw, ty + p(18), "-" + fmt_time(m.length - m.position), 22, DIM, anchor="ne", tags="pn")
    return max(y + size, ty + p(50))
