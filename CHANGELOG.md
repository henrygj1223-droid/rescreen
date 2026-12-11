# Changes

## 3.0 (10 December 2026)

From the second bug list. ReScreen's own look stays the default; everything new works in both styles.
- **Settings → Style: ReScreen or iDisplay** ("New Name: iDisplay", "New UI like classic Mac OS",
  "An option to pick between the original style and the new one"). iDisplay is a desktop: a menu bar
  (the open app and its keys; AirPlay's status, the network, date and time), a dock of apps (AirPlay,
  Moonlight, DVD Player, iPlay, Statistics, Software Update, Settings, Power; ← → choose, Enter or
  the remote's centre opens) and light windows with title bars. The product's name shows as iDisplay.
  Every picture in it, the desktop's lake at dusk and each icon, is drawn by `files/desktop.py` with
  Pillow: nothing is copied from Apple or from the pictures on the list.
- **A loading screen** ("the iDisplay image with a loading circle below it"). In the iDisplay style the
  iMac starts with a Plymouth theme of that picture (`files/plymouth/idisplay`, made by
  `tools/make_bootscreen.py`), and the screen shows it again for a moment when it starts. The theme
  follows the style: `rescreen-style.path` notices `/etc/rescreen.conf` change and
  `rescreen-style.service` runs `style.py`, which sets the theme and rebuilds the initial RAM disk
  when the style and the theme differ. ReScreen's own style keeps Debian's spinner.
- **Software Update** ("its own app ... schedule an update, or update now"). It checks as soon as it
  opens. *Update now*, or *Schedule the update…* for tonight at 2:00 AM or in an hour; the settings
  show the time, and *Cancel the scheduled update* undoes it. Also in Settings → *Check for updates*.
- **iPlay / Now Playing** ("an AirPlay speaker app, iPod style"). When music plays over AirPlay, a
  window opens by itself with the cover, the song, back / play-pause / skip, a volume slider and the
  song's progress. UxPlay now runs with `-ca` (the cover) and `-dacp` (the phone's remote-control
  keys), under `stdbuf` so its song lines reach `uxplay.log` straight away; `nowplaying.py` reads
  them, and sends the buttons to the phone (DACP, found with `avahi-browse`). Closed, it stays
  closed until the next song.
- **Statistics / About this iMac** ("a statistics app: speed test, and Mac info"). Model, processor,
  memory, graphics, free space, temperatures, fans, network, Debian and how long it's been on,
  refreshed every 4 seconds, and an internet speed test (Cloudflare's speed-test service: response
  time, then up to 12 seconds each of download and upload). The installer now adds `pciutils`, to
  name the graphics chip.
- Tests for all of it (133 in all), including every screen fitting between the menu bar and the dock.

## 2.5 (10 December 2026)

From the second bug list.
- **Ejecting checks that the disc came out** ("When I press the keys, it just says ejecting on the
  screen, but the disc does not pop out", 9 December 2026). Before, a drive that answered yes to the
  eject request was believed. Now ReScreen unlocks the drive, asks it, then watches for up to 4
  seconds for the disc to leave. If it's still in, it sends the drive's own SCSI eject (`eject -s`),
  then plain `eject`, checking after each. If nothing works, the screen says so, also when
  <kbd>E</kbd> was pressed during a film (the DVD player now exits with code 5 then). Every attempt
  is in `home.log` or `dvd.log`.
- **Type your own AirPlay code** (9 December 2026). Settings → *AirPlay code*, <kbd>Enter</kbd>:
  *Make up a new code*, *Type your own code…* (four digits), or *Turn the code off*. ← → still
  switch it on and off.
- **The brightness keys work during a DVD, Moonlight and AirPlay** ("Make it easier to adjust the
  brightness", 10 December 2026), with a level bar on top of the picture. `hotkeys.py` takes the two
  keys for the whole screen. Moonlight no longer grabs the whole keyboard (`--capture-system-keys
  never`), so they reach it there too, and the window manager now has no keyboard shortcuts of its
  own (its defaults closed the window on <kbd>Alt</kbd>+<kbd>C</kbd>).

## 2.4 (9 December 2026)

**New: Settings → Check for updates.** It asks GitHub for the newest release. If there's a newer one,
*Install now* installs it straight away (even with automatic updates off), while the standby screen
shows the progress; the screen restarts by itself once nothing is showing. If the iMac can't reach
GitHub, it says so.
- `rescreen-update-now.service` runs `update.py --asked`; the display user may start it through sudo,
  and nothing else new.
- The updater now holds a lock while installing, so the nightly update and one asked for in the
  settings never run at the same time.

## 2.3 (9 December 2026)

**New: fan control** ("Fan controller to keep the fan speeds down", reported 8 December 2026).
- The hard drive fan follows the drive's own temperature (read through the kernel's `drivetemp`
  module): its minimum, about 1,100 rpm, up to 45 °C; full speed at 55 °C. On a 2011 iMac the SMC
  steers this fan from a sensor that belongs to the original hard drive, and runs it flat out when
  that sensor is gone, as after an SSD upgrade.
- It also speeds up when the processor or graphics chip get warm.
- It goes back to the iMac's own control when anything gets hot (drive 58 °C, processor 92 °C,
  graphics chip 86 °C), when a temperature can't be read, and whenever the service stops, crashes or
  hangs. The processor and DVD drive fans stay with the iMac's own control.
- Settings → *Fans* (Quiet, or The iMac's own) and Settings → *Fan speeds*.
- Notes in `/var/log/rescreen-fans.log`; `fans.py --status` shows temperatures and speeds.

## 2.2 (9 December 2026)

From the bug list.

**Fixed: mobile mirroring still in a separate window** (reported 8 December 2026, with a photo).
2.1's fix didn't help: an iPhone's picture still showed in a narrow window at the left, with the
standby screen beside it. ReScreen now has UxPlay make every picture the size of the screen before it
is shown: scaled to fit without stretching, centred, with black bars. UxPlay's window then starts out
covering the screen, whatever the window manager does. Tested on a virtual screen with and without
a window manager, upright and sideways.

**Fixed: disc will not eject** (reported 9 December 2026).
- *E* ejects, and the DVD card and the bottom of the standby screen now say so. Newer Apple
  keyboards have a lock key where the Eject key used to be, and the Apple Remote has none.
- Settings → *Eject the disc* appears while a disc is in, so the remote can eject too.
- Ejecting waits for the DVD player to let go of the drive, retries for a few seconds, then tries
  the system's eject command.
- The drive no longer pulls an ejected disc back into the slot (`dev.cdrom.autoclose` off).
- If the disc still won't come out, ReScreen says so, with the Mac's own way out: hold the mouse
  button while the iMac starts. `home.log` records each attempt.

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
