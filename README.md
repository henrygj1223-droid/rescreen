# ReScreen

ReScreen turns a 2011 21.5-inch iMac (iMac12,1) into a screen for your other devices, and into a DVD
player. It is Debian 13 Linux set up as a one-purpose appliance, installed next to macOS High
Sierra. It starts straight into a full-screen standby screen, with no desktop and no login, and
shows whatever a Mac, iPhone, iPad or PC sends it.

![The standby screen](docs/images/standby.jpg)

The [user guide](docs/ReScreen-User-Guide.pdf) explains everything on the iMac, with pictures. This
page covers installing, updating and building ReScreen.

## What it does

- **Power on:** ReScreen starts by itself. The first time, a short setup assistant asks for a name and
  a network.
- **Standby screen:** clock, the iMac's name and status, a card for each way to use it, and the network.
- **A device connects:** its picture fills the screen, with black bars if its shape differs from the
  iMac's. The mouse pointer hides itself. When the device stops, the standby screen comes back.
- **A DVD goes in:** it plays full screen, with the disc's own menus. Ejecting it, or stopping it,
  brings the standby screen back. The DVD card only appears when the iMac has a DVD drive.
- **Apple Remote:** works everywhere: settings, setup, DVD menus, play/pause and volume.
- **Settings on screen:** name, Wi-Fi, an AirPlay code, picture smoothness, screen sleep, clock, and more.
  Press <kbd>S</kbd>, or <kbd>MENU</kbd> on the remote.
- **Nothing showing for 10 minutes:** the screen turns off. A key, the mouse, the remote, a device or a disc wakes it.
- **A mouse works too:** click settings, buttons and the keys shown at the bottom of a page; the wheel
  scrolls lists. In the iDisplay style, click an app in the dock to open it and a window's red dot to
  close it. The pointer only shows while the mouse is in use.
- **Quiet fans:** the hard drive fan follows the drive's own temperature, so it doesn't race when the
  drive's original sensor is gone (as after an SSD upgrade). See [Fans](#fans).
- **Music:** music sent over AirPlay shows *Now Playing*: the cover, the song, back, play/pause and
  skip (sent to the phone over DACP), the volume, and where the song is.
- **About this iMac:** the iMac's parts, temperatures, fans and network, and an internet speed test.
- **Updates:** automatic at night, or Settings → *Check for updates*: install now, or schedule it.
- **Two styles:** ReScreen's own (the default, pictured above), or *iDisplay* (Settings → *Style*): a
  desktop with a menu bar (the open app, the display's name and status, the network, date and time),
  a dock of apps (AirPlay, Moonlight, DVD Player, iPlay, Statistics, Software Update, Settings, Power)
  and windows, and its own start-up screen. All its pictures and icons are drawn by ReScreen's own code.

## What can connect

| What | How | Delay | Connection |
|---|---|---|---|
| Any Mac (Intel or Apple silicon), iPhone, iPad | **AirPlay**, built in: *Screen Mirroring → iMac Display*. Mirror, or use as an extra screen | Small but noticeable. Fine for documents, slides and video, not games | Same Wi-Fi, or an Ethernet cable straight into the iMac |
| Windows, Linux or Mac | **Moonlight** on the iMac, **Sunshine** (free) on the computer. The iMac's keyboard and mouse control the computer | Lowest. Best for mouse work | Same network, or an Ethernet cable straight into the iMac |
| DVD films | The iMac's own SuperDrive slot, or a USB DVD drive | None | None |

The picture always comes over a network link; the iMac has no video-cable input. Without a router,
plug an Ethernet cable from the computer straight into the iMac (a Mac without an Ethernet port
needs a USB-C Ethernet adapter). After 10–20 seconds the standby screen shows *Direct cable*.

## What you need

- A **21.5-inch iMac from 2011 (iMac12,1)**. ReScreen is made and tested for this model. Other
  2011 iMacs may work but aren't supported.
- **macOS High Sierra** on it, if you want to keep macOS. ReScreen installs next to it.
- **30 GB of free disk space**, not in a partition (see step 2 below).
- A **USB stick** of 2 GB or more. It will be erased.
- An **Ethernet cable** to your router, for the installation. The built-in Wi-Fi works afterwards.
- Optional: an Apple Remote (white or aluminium), a USB keyboard and mouse.

## 1. Get the ISO

Download `rescreen-installer-debian-13.8.0-amd64.iso` and its `.sha256` file from the
[ReScreen 3.0 release](https://github.com/henrygj1223-droid/rescreen/releases/tag/v3.0), or build it yourself (see [Building the ISO](#building-the-iso)). The ISO is not
stored in the repository itself.

That ISO installs ReScreen 3.0. From then on the iMac installs newer versions by itself (see
[Updating an existing install](#updating-an-existing-install)).

To check the download, put both files in one folder and run, in that folder:

```bash
shasum -a 256 -c rescreen-installer-debian-13.8.0-amd64.iso.sha256
```

(On Linux, `sha256sum -c` instead of `shasum -a 256 -c`.) It should print `OK`.

## 2. Make room for ReScreen

In macOS, open **Terminal**:

```bash
diskutil list
```

Find your macOS volume (usually `disk0s2`, "Macintosh HD") and its size. Shrink it by 30 GB.
For example, if it is 999.3 GB:

```bash
sudo diskutil resizeVolume disk0s2 969G
```

On an APFS disk (High Sierra on an SSD), use `sudo diskutil apfs resizeContainer disk0s2 969G`
instead. 30 GB is plenty; 20 GB is the minimum. ReScreen stores nothing of yours, so more doesn't help.

## 3. Write the ISO to a USB stick

This erases the stick. Pick the right disk: writing to the wrong one erases it.

**Easiest, on any computer:** [balenaEtcher](https://etcher.balena.io). Choose the ISO, choose the
stick, click *Flash*.

**On a Mac, in Terminal:**

```bash
diskutil list
```

Find the stick: it's marked *external, physical*, and its size matches. Below, replace `N` with its
number (for `/dev/disk4`, N is 4).

```bash
diskutil unmountDisk /dev/diskN
```

```bash
sudo dd if=rescreen-installer-debian-13.8.0-amd64.iso of=/dev/rdiskN bs=4m
```

It shows nothing until it's done, a few minutes later. Press Ctrl+T to see how far it got.

```bash
diskutil eject /dev/diskN
```

If macOS then says it can't read the disk, click *Ignore*: that's normal for this stick.

**On Linux:**

```bash
lsblk
```

Find the stick by its size, for example `sdb`. Use the whole disk (`/dev/sdb`), not a partition (`/dev/sdb1`):

```bash
sudo dd if=rescreen-installer-debian-13.8.0-amd64.iso of=/dev/sdX bs=4M status=progress conv=fsync
```

**On Windows:** [Rufus](https://rufus.ie). Choose the stick and the ISO, click *Start*, and when it
asks, choose **Write in DD Image mode**.

## 4. Install

1. Plug the iMac into your router with Ethernet. The built-in Wi-Fi can't work inside the
   installer, because its firmware isn't included.
2. Plug in the stick. Turn the iMac on holding **⌥ Option**, and pick **EFI Boot** (the USB stick).
3. Choose **Install ReScreen next to macOS**, the first item in the menu. The installer runs in text
   mode: arrow keys move, Tab reaches the buttons, Enter confirms, Space ticks a box. Don't use the
   graphical entry: on 2011 iMacs it fails with a screen of `Cannot run in framebuffer mode` errors.
   Nothing is written when that happens; hold the power button and start again.
4. Answer the few questions: language, country, keyboard, time zone, and a **password** for the `imac`
   account. You need that account for maintenance and SSH.
5. **Disk step:** **Guided - use the largest continuous free space** is already selected. Press Enter.
   **If that choice isn't in the list, stop:** there is no free space, so go back to step 2 above.
   Never pick "use entire disk", which erases macOS.

   ![The disk step](docs/images/installer-disk-step.png)

6. The summary must show your macOS partitions unchanged. They have no **f** (format) mark. The new
   partitions (ESP, `ext4 /`, `swap`) must all sit in the space that was free. Choose **Finish
   partitioning and write changes to disk**. The next question starts on **No**: press ← or Tab to
   select **Yes**, then Enter.
7. Wait 20–40 minutes. Debian installs, then ReScreen installs itself during the long "Running
   preseed" step near the end. That step downloads Moonlight, the DVD player and the Wi-Fi firmware.
   If it shows a red screen saying a preseeded command failed, press Enter to continue, and see
   [Troubleshooting](#troubleshooting).
8. When it says the installation is complete, remove the USB stick and press Continue.

The iMac restarts into ReScreen and the setup assistant appears. If it starts macOS instead, see
[Troubleshooting](#troubleshooting).

**macOS stays.** If High Sierra's disk is HFS+ (a hard disk), the boot menu lists **macOS High Sierra**
for 3 seconds at power-on. On either kind of disk, the Power menu (<kbd>P</kbd>) has
**Restart into macOS…**. To come back, restart the iMac from macOS.

**Without the ISO:** install Debian 13 yourself (netinst, no desktop, with "SSH server"), copy this
folder over, run `sudo bash ./install.sh`, and restart.

## Updating an existing install

**Automatic updates (2.1 and later).** Once a day, around 4 in the morning, the iMac asks GitHub for
the newest [release](https://github.com/henrygj1223-droid/rescreen/releases). If it's newer than what's
installed, the iMac waits until nothing is showing (no AirPlay, Moonlight or DVD), installs it, and
restarts the screen. The standby screen says so while it happens. Only releases are installed, never
unfinished work on the main branch. Settings → *Automatic updates* turns it off, and Settings →
*ReScreen version* shows the version. By hand, on the iMac:

```bash
sudo python3 /usr/local/lib/rescreen/update.py --check
```

```bash
sudo python3 /usr/local/lib/rescreen/update.py --now
```

`--check` only says whether there's an update; `--now` installs it straight away. What happened is in
`/var/log/rescreen-update.log`.

**From the settings (2.4 and later).** Settings → *Check for updates* asks GitHub for the newest
release. If there's a newer one, *Install now* starts `rescreen-update-now.service` (the display user
may start that one service through sudo, nothing else), which installs it straight away, even with
automatic updates off, and restarts the screen once nothing is showing. A lock keeps it and the nightly
update from running at the same time.

**By hand.** Needed once to get from 2.0 to 2.1. The [update guide](docs/ReScreen-Update-Guide.pdf) walks through it step by step (on the iMac
straight from GitHub, from another computer, or with a USB stick) and lists what to try afterwards.

**On the iMac itself:** plug in a keyboard, press Ctrl+Option+fn+F2, log in as `imac`, and run:

```bash
wget --output-document=update.tar.gz https://github.com/henrygj1223-droid/rescreen/archive/main.tar.gz
```

```bash
tar xzf update.tar.gz
```

```bash
sudo bash rescreen-main/install.sh
```

```bash
sudo reboot
```

**Or from another computer** on the same network, in the folder that contains this one (`rescreen`):

```bash
tar -C rescreen --exclude=__pycache__ -cz install.sh files | ssh imac@imac-display.local 'mkdir -p rescreen && tar -C rescreen -xz'
```

```bash
ssh -t imac@imac-display.local 'sudo bash rescreen/install.sh && sudo reboot'
```

It asks for the `imac` password, takes a few minutes, and restarts. Your settings in
`/etc/rescreen.conf` are kept. The setup assistant appears once after an update from a version
without it; press Enter through it or choose *Skip setup*.

Installer options: `sudo ./install.sh --help`. `--no-dvdcss` skips libdvdcss (see [DVDs](#dvds)).

### Publishing an update

1. Make the change, run `python3 -m unittest discover tests`, and add a line to [CHANGELOG.md](CHANGELOG.md).
2. Put the new version number in `files/VERSION` (for example `2.2`).
3. Commit and push.
4. Make a release whose tag is that number with a `v` in front:

```bash
gh release create v2.2 --title "ReScreen 2.2" --notes "What changed"
```

The iMac installs it within a day, the next time nothing is showing. Pushing to `main` without a
release changes nothing on the iMac.

## Using it

Everything is in the [user guide](docs/ReScreen-User-Guide.pdf). In short:

**Mac:** Control Center → Screen Mirroring → *iMac Display*. For an extra screen instead of a copy,
**System Settings → Displays**, select it, **Use as: Extended display**.

**iPhone or iPad:** Control Center → Screen Mirroring → *iMac Display*. The picture fills the screen
as far as it can without stretching, with black bars at the sides.

**Any computer with Moonlight:**
1. Install **Sunshine** (free, from LizardByte) on the computer. Open `https://localhost:47990` there
   and create a login.
2. On the iMac, press the computer's number on the standby screen. A 4-digit code appears.
3. In Sunshine's page, open the **PIN** tab and type the code. You only do this once.
4. From then on, the iMac shows that computer by itself whenever it finds it. To stop, press
   **Ctrl+Option+Shift+Q** on the iMac's keyboard.

For an *extra* screen instead of a copy, give the computer a virtual display: Apollo (a Sunshine
fork) does this on Windows, BetterDisplay on a Mac.

**DVD:** slide a disc in. It plays by itself. <kbd>M</kbd> or the remote's MENU shows the disc's menu;
<kbd>Esc</kbd> or MENU in the menu stops it; <kbd>E</kbd> or ⏏ ejects (with the remote: MENU, then
*Eject the disc*).

### Keys on the standby screen

| Key | Apple Remote | Does |
|---|---|---|
| S | MENU | Settings: name, Wi-Fi, AirPlay code, picture, screen sleep, clock, style, Moonlight, DVDs, updates |
| 1–9 | | Show that Moonlight computer, or pair with it the first time |
| M | | The full Moonlight app, to add a computer by its address |
| D | ▶❚❚ | Play the DVD in the drive |
| E or ⏏ | | Eject the disc |
| ↑ ↓ or the brightness keys | | Screen brightness (the brightness keys work during a film, Moonlight or AirPlay too) |
| Volume keys | + − | Volume (in a DVD's menu, the remote's + − move up and down; a keyboard's volume keys still change the volume) |
| P | | Power menu: turn off, restart, restart into macOS |
| Ctrl+Option+fn+F2 | | Text screen for maintenance (log in as `imac`). Ctrl+Option+fn+F1 comes back |

In the settings and other menus: ↑ ↓ (remote + −) move, ← → (remote ◀◀ ▶▶) change a value,
Enter (remote centre or ▶❚❚) chooses, Esc (remote MENU) goes back. In the iDisplay style, ← → choose
an app in the dock and Enter opens it; the other keys work as above. A mouse can click instead of
pressing: rows, buttons, the key hints at the bottom of a page, the dock and a window's red dot.

### Settings

Most settings are on screen. A few rarely needed ones are only in `/etc/rescreen.conf` (extra options
for UxPlay and Moonlight, Moonlight's frame rate and quality, AirPlay, Moonlight or DVDs off
completely). Each is explained in the file. Edit it over SSH or from the text screen with
`sudo nano /etc/rescreen.conf`, then `sudo reboot`.

## DVDs

DVDs play with VLC's engine, through `files/dvdplayer.py`. ReScreen shows the DVD card only when the
iMac has a DVD drive: the built-in SuperDrive, or a USB one plugged in.

Most shop-bought DVD films are copy-protected (CSS). To play them, the installer builds
**libdvdcss** from Debian's `libdvd-pkg`. Whether you may use libdvdcss depends on the laws where
you live. To leave it out, install with `--no-dvdcss`; unprotected discs still play. Music CDs don't
play.

## Troubleshooting

- **It starts macOS instead of ReScreen:** hold ⌥ Option at power-on and pick **EFI Boot**. To fix it
  for good: at the startup chooser, highlight EFI Boot and press Control+Enter. If that doesn't hold,
  start macOS Recovery (⌘R at power-on), open Terminal, run `diskutil list`, and find the 1 GB "EFI"
  partition after Macintosh HD, for example `disk0s4`. Mount it with `diskutil mount disk0s4`, which
  prints where it went, for example `/Volumes/NO NAME`. Then:

  ```bash
  bless --mount "/Volumes/NO NAME" --setBoot --file "/Volumes/NO NAME/EFI/debian/grubx64.efi" --shortform
  ```

- **The installer said a preseeded command failed:** ReScreen's own setup hit a problem. Continue
  anyway. Once the iMac restarts, open the text screen (Ctrl+Option+fn+F2), log in as `imac`, and
  read `/var/log/rescreen-install.log`. To try again: `sudo bash /root/rescreen-installer/install.sh`.
- **Wi-Fi:** choose a network in Settings → Wi-Fi. If none are listed, the firmware didn't download
  during setup: plug in Ethernet and run the installer again.
- **A DVD won't play:** clean it and try again. A disc from another region may not play. If
  `dvd.log` says libdvdcss is missing, plug in Ethernet and run the installer again.
- **The Apple Remote does nothing:** check its battery, and restart once after an update (the remote's
  driver loads at start-up).
- **AirPlay picture glitches:** set `extra_args = -avdec` under `[airplay]` to decode on the CPU instead
  of the graphics chip. For Moonlight: `extra_args = --video-decoder software`.
- **Sound out of step with the picture:** Settings → AirPlay picture → *Smoothest*.
- **Black or garbled screen after start-up:** at the boot menu, press `e` on the first entry, add
  `nomodeset` to the line starting with `linux`, and press F10. If that starts, it's a graphics driver
  problem. The Radeon chips in these iMacs also often fail with age, which shows up as stripes or
  freezes in macOS too.
- **Logs:** `/home/rescreen/.local/state/rescreen/`: `home.log` (the screen), `uxplay.log`,
  `moonlight.log`, `dvd.log`. ReScreen's setup, and every update since: `/var/log/rescreen-install.log`.
  Automatic updates: `/var/log/rescreen-update.log`. Fan control: `/var/log/rescreen-fans.log`.
  The start-up screen following the style: `/var/log/rescreen-style.log`.

## Fans

A 2011 iMac's SMC (its System Management Controller) runs the fans by itself. The hard drive fan
follows a sensor that belongs to the original hard drive: once the drive is replaced, the sensor is
gone and the fan runs at about 6,300 rpm. `files/fans.py` (the `rescreen-fans` service) reads the
drive's own temperature through the kernel's `drivetemp` module instead, and sets that fan:

| Drive | Hard drive fan |
|---|---|
| 45 °C or cooler | Its minimum, the speed Apple set for it (about 1,100 rpm) |
| 45 to 55 °C | Faster and faster, up to its maximum |
| 58 °C | Back to the SMC's own control, until the drive has cooled by 5 °C |

A solid-state drive that doesn't report its temperature (every built-in disk non-rotational in
`/sys/block`) gets a fan that follows the processor and graphics chip instead. A spinning disk without
a thermometer leaves the fan to the SMC.

It also speeds up when the processor passes 75 °C or the graphics chip 72 °C, and goes back to the
SMC at 92 °C or 86 °C. The fan goes back to the SMC as well when a temperature can't be read, when
Settings → *Fans* is set to *The iMac's own* (`[fans] mode = auto` in `/etc/rescreen.conf`), and
whenever the service stops, crashes or hangs (systemd runs `fans.py --release` afterwards, and its
watchdog catches a hang). The processor and DVD drive fans are never touched.

If the fan driver (`applesmc`) or the drive's thermometer (`drivetemp`) is missing a minute after
startup, the service runs `modprobe` for it in the background (and again every 5 minutes: a silent SMC
keeps `applesmc` trying for minutes, and the service must keep answering systemd's watchdog), copies the kernel's messages
about it into the log, and looks again every 30 seconds; it only stops for good on a computer that
isn't an Apple one. For a missing `applesmc` it also works out why (the SMC not answering, the driver
missing for the running kernel, another driver on the SMC's ports) and shows that, with what to do,
on the *Fan speeds* page. An SMC that doesn't answer is reset by unplugging the iMac for 15 seconds.

Settings → *Fan speeds* shows all three fans; choosing it shows what the service is doing and why
(from `/run/rescreen-fans.status`). On the iMac, `python3 /usr/local/lib/rescreen/fans.py --status`
shows the temperatures, the fans, and the SMC's own sensors; `/var/log/rescreen-fans.log` notes every
change of control and, every 30 minutes, the temperatures and speeds.

## Status

ReScreen runs on a 21.5-inch 2011 iMac (iMac12,1), next to macOS High Sierra. What changed in each
version, and which reported problems it fixes, is in [CHANGELOG.md](CHANGELOG.md). If something
doesn't work, the logs above say what happened.

Every change is also checked on a normal Linux PC:
- `python3 -m unittest discover tests`: 148 tests. They cover the parsers, the settings file, the
  pages and their keys (in both styles), the drive and disc checks, ejecting, the DVD player's keys, how the AirPlay
  picture is made to fill the screen, the updater, Check for updates and scheduled updates, the fan control on a pretend
  iMac (its fan and temperature files, including hot, unreadable and missing ones), Now Playing (UxPlay's song lines,
  and play/pause reaching a pretend phone), About this iMac and the speed test, the start-up screen following the
  style, and the whole screen program running in demo mode against a stand-in for Tk, with keys pressed and the mouse
  clicked, rolled and dragged as someone at the iMac would.
- `tools/preview.py` draws the real drawing code to an image; the pictures in `docs/images` come from it.
- In a UEFI virtual machine, the ISO boots, starts the installer, asks only the expected questions,
  and pre-selects the free space, leaving the EFI and macOS partitions alone.

Thunderbolt: the `thunderbolt_net` module is loaded, so a Thunderbolt cable to another computer can
act like a direct Ethernet cable, where the hardware allows it.

## Building the ISO

On any Linux computer with `xorriso`, `cpio`, `gzip`, `curl` and `gpg`:

```bash
./build-iso.sh
```

It downloads the current Debian 13 netinst image and checks Debian's signature. Then it adds the
ReScreen menu entry, the installer answers (`iso/preseed.cfg`) and this folder's `install.sh` and
`files/`. The ISO and its SHA-256 checksum go to `dist/`. Debian's own menu entries still work as
usual. To use an image you already have: `./build-iso.sh debian-13.x.y-amd64-netinst.iso`.

To publish a build, attach the ISO and its `.sha256` file to a GitHub release. They are too big for
the repository, and `.gitignore` keeps them out.

## Pictures and the user guide

The pictures come from the real drawing code, so they match the iMac:

```bash
python3 tools/screenshots.py
```

It needs Pillow, the Inter font and a Chromium-family browser. The guide is `docs/guide.html`;
print it to PDF with:

```bash
chromium --headless --no-pdf-header-footer --print-to-pdf=docs/ReScreen-User-Guide.pdf docs/guide.html
```

The update guide is `docs/update.html`, printed the same way to `docs/ReScreen-Update-Guide.pdf`.

The iDisplay style's start-up screen (`files/plymouth/idisplay/`) is drawn by the same code:
`python3 tools/make_bootscreen.py`.

## Files

| Path | What it is |
|---|---|
| `install.sh` | Sets ReScreen up. The ISO runs it automatically; or run it yourself on Debian 13 |
| `build-iso.sh` | Builds the installer ISO from Debian's netinst image, into `dist/` |
| `iso/preseed.cfg` | The installer's answers, and the questions it still asks |
| `files/home.py` | The screen: standby, setup assistant, settings, Wi-Fi, power menu; starts AirPlay, Moonlight and DVDs |
| `files/dvdplayer.py` | The full-screen DVD player (VLC), and the drive and disc checks |
| `files/session.sh` | Starts the full-screen session (screen blanking, pointer hiding, window manager) |
| `files/hotkeys.py` | The brightness keys, whatever is showing (a film, Moonlight, AirPlay) |
| `files/desktop.py` | The iDisplay style: its desktop, dock, windows, icons and Now Playing, all drawn in code |
| `files/nowplaying.py` | Music over AirPlay: the song from UxPlay's output, its cover, and play/pause/skip (DACP) |
| `files/stats.py` | About this iMac (Statistics), and the internet speed test |
| `files/style.py`, `files/rescreen-style.path`, `files/rescreen-style.service` | The start-up screen follows Settings → *Style* |
| `files/plymouth/idisplay/` | The iDisplay start-up screen (a Plymouth theme) |
| `files/kbdconfig` | The window manager's keyboard shortcuts: none, so every key reaches what's showing |
| `files/bash_profile` | Starts the session when the display user logs in on the iMac's screen |
| `files/rescreen.conf` | Settings template; becomes `/etc/rescreen.conf` |
| `files/grub-macos` | Boot menu entry for macOS High Sierra |
| `files/firstboot.sh`, `files/rescreen-firstboot.service` | First start-up: network setup, and a Moonlight retry if its download failed |
| `files/update.py`, `files/rescreen-update.service`, `files/rescreen-update.timer` | Automatic updates from GitHub releases, once a day |
| `files/rescreen-update-now.service` | An update asked for in Settings → *Check for updates* |
| `files/fans.py`, `files/rescreen-fans.service` | Fan control: keeps the hard drive fan quiet ([Fans](#fans)) |
| `files/VERSION` | This version's number; the iMac shows it in Settings |
| `CHANGELOG.md` | What changed in each version |
| `tools/preview.py` | Draws any screen to an SVG image on any computer |
| `tools/screenshots.py` | Makes the pictures in `docs/images` |
| `tools/make_bootscreen.py` | Makes the iDisplay start-up screen's pictures |
| `tests/` | Tests that don't need an iMac: `python3 -m unittest discover tests` |
| `docs/ReScreen-User-Guide.pdf` | The user guide; `docs/guide.html` is its source |
| `docs/ReScreen-Update-Guide.pdf` | How to update an iMac that already runs ReScreen; `docs/update.html` is its source |
| `docs/style.css` | The look of both guides |
| `docs/images/` | Pictures of the screens and the installer |
