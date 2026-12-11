#!/usr/bin/env python3
"""Make the pictures in docs/images from the real drawing code.

Draws each screen with tools/preview.py (as a 21.5-inch iMac shows it,
1920 x 1080), photographs the SVG with a headless Chromium-family browser,
and saves JPEGs, cropped to the part that matters.

    python3 tools/screenshots.py [--out docs/images]

Needs Pillow and one of: chromium, chromium-browser, google-chrome, brave-browser.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "files"))
import home  # noqa: E402
import preview  # noqa: E402

W, H = 1920, 1080
BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave-browser")

# name: (screen, crop, toast, level[, style])
# crop: "full", "page" (the panel), "window" (an iDisplay window) or "card:N"
SHOTS = {
    "standby": ("standby", "full", "", None),
    "standby-disc": ("standby-disc", "full", "", None),
    "dvd-card": ("standby-disc", "card:2", "", None),
    "volume": ("standby", "full", "Volume", 0.45),
    "setup": ("setup", "page", "", None),
    "setup-network": ("setup-network", "page", "", None),
    "settings": ("settings", "page", "", None),
    "settings-fans": ("settings-fans", "page", "", None),
    "update": ("update", "page", "", None),
    "wifi": ("wifi", "page", "", None),
    "password": ("password", "page", "", None),
    "pair": ("pair", "page", "", None),
    "power": ("power", "page", "", None),
    "message": ("message", "page", "", None),
    "idisplay": ("standby", "full", "", None, "idisplay"),
    "iplay": ("nowplaying", "window", "", None, "idisplay"),
    "stats": ("stats", "window", "", None, "idisplay"),
}


def photograph(svg: str, browser: str, tmp: Path, name: str):
    from PIL import Image
    src, png = tmp / f"{name}.svg", tmp / f"{name}.png"
    src.write_text(svg, encoding="utf-8")
    subprocess.run([browser, "--headless", "--disable-gpu", "--hide-scrollbars", f"--window-size={W},{H}",
                    f"--screenshot={png}", src.as_uri()], check=True, capture_output=True, timeout=120)
    return Image.open(png).convert("RGB")


def crop_box(canvas, crop: str, margin: int = 36) -> tuple[int, int, int, int]:
    if crop == "full":
        return (0, 0, W, H)
    if crop.startswith("card:"):
        painter = home.Painter(canvas, W, H, home.font_table(lambda n: True), preview.text_width)
        x1, y1, x2, y2 = painter.card_boxes(3)[int(crop[5:])]
    else:
        boxes = [canvas.bbox(i) for i, it in canvas.items.items() if "pn" in it["tags"]]
        x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x2, y2 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        if crop == "window":               # the window's edge and its title bar
            s = min(W / 2560, H / 1440)
            pad, bar = round(44 * s), round(58 * s)
            return (max(0, x1 - pad - 24), max(0, y1 - pad - bar - 24), min(W, x2 + pad + 24),
                    min(H, y2 + pad + 30))
        margin += 40                       # the panel reaches past its text
    return (max(0, x1 - margin), max(0, y1 - margin), min(W, x2 + margin), min(H, y2 + margin))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(HERE.parent / "docs" / "images"))
    ap.add_argument("only", nargs="*", help="just these pictures")
    a = ap.parse_args()
    browser = next((b for b in BROWSERS if shutil.which(b)), None)
    if not browser:
        sys.exit("Needs a Chromium-family browser: " + ", ".join(BROWSERS))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        for name, (screen, crop, toast, level, *style) in SHOTS.items():
            if a.only and name not in a.only:
                continue
            canvas, _ = preview.make(W, H, screen=screen, toast=toast, level=level,
                                     style=style[0] if style else "rescreen")
            im = photograph(canvas.svg(), browser, Path(t), name).crop(crop_box(canvas, crop))
            im.save(out / f"{name}.jpg", quality=90, optimize=True, progressive=True)
            print(f"{out / name}.jpg  {im.width}x{im.height}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
