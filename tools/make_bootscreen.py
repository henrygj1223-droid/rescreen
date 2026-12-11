#!/usr/bin/env python3
"""Make the iDisplay boot screen's pictures (files/plymouth/idisplay/*.png).

They're drawn by the same code as the screen itself (files/desktop.py): the iDisplay
picture with its name on the screen (watermark.png), and the loading circle turning
(throbber-0001.png to -0036.png, about 1.2 seconds a turn). Sized for the 21.5-inch
iMac's 1920x1080 screen: Plymouth doesn't resize them. Run it again after changing
the drawing; the pictures are kept in the repository.

    python3 tools/make_bootscreen.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "files"))
import desktop  # noqa: E402

OUT = ROOT / "files" / "plymouth" / "idisplay"
SCALE = 1080 / 1440        # the desktop is drawn for 2560x1440; the iMac's screen is 1920x1080
WIDTH = round(760 * SCALE)  # as wide as on the desktop's own loading screen
SPIN = round(84 * SCALE)
FRAMES = 36


def font_file() -> str:
    for pattern in ("Inter:style=SemiBold", "Inter:style=Bold", "DejaVu Sans:style=Bold"):
        out = subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True).stdout
        if out:
            return out
    raise SystemExit("No font found for the name (fc-match)")


def main() -> int:
    from PIL import ImageDraw, ImageFont
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()
    art = desktop.DesktopArt(1920, 1080)
    img = art.monitor(WIDTH)
    x1, y1, x2, y2 = desktop.DesktopArt.monitor_screen(WIDTH)
    font = ImageFont.truetype(font_file(), round(104 * SCALE))
    ImageDraw.Draw(img).text(((x1 + x2) / 2, (y1 + y2) / 2), "iDisplay", font=font, fill=(255, 255, 255, 255),
                             anchor="mm")
    img.save(OUT / "watermark.png", optimize=True)
    for i in range(FRAMES):
        art.spinner(SPIN, i / FRAMES).save(OUT / f"throbber-{i + 1:04d}.png", optimize=True)
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
