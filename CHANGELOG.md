# Changes

## 2.1 (8 December 2026)

From the bug list.

**Fixed: mobile mirroring still in a separate window** (reported 8 December 2026). An iPhone's or
iPad's screen could show in a window of its own, with the standby screen around it, instead of
filling the screen. ReScreen now asks the window manager to make the AirPlay picture full screen a
few times. If the window stays small, ReScreen takes it over and places it over the whole screen
itself. The picture fills the screen as far as it can without stretching, with black bars at the
sides. If it ever happens again, `home.log` records the window's size and position and what else was
on the screen, to show why.

**New: automatic updates.** Once a day, around 4 in the morning, the iMac checks GitHub for a new
release. If there is one, it waits until nothing is showing, installs it, and restarts the screen.
The standby screen says so while it happens. Settings → *Automatic updates* turns it off, and
Settings → *ReScreen version* shows the version. The log is `/var/log/rescreen-update.log`.

Also: the window manager's messages now go to `home.log`, and the installer ISO is rebuilt, so a
new install starts on 2.1.

## 2.0 (7 December 2026, GitHub release v1.0)

From the first change list.

- AirPlay: the window closes by itself when a device disconnects, and an iPhone's or iPad's picture
  fills the screen (it used to take up less than half).
- A full-screen DVD player with the disc's own menus (VLC, with libdvdcss for copy-protected films),
  in place of Target Display Mode. Its card shows only when the iMac has a DVD drive.
- The Apple Remote works everywhere.
- A new look: frosted standby screen, a setup assistant, settings and Wi-Fi on screen, a Power menu.
- The mouse pointer hides after 2 seconds without movement.
- Made for the 21.5-inch 2011 iMac (iMac12,1) only.
- Published on GitHub, with the installer ISO on the Releases page.
