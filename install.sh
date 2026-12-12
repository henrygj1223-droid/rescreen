#!/usr/bin/env bash
# ReScreen installer.
#
# Turns a fresh, minimal Debian 13 ("trixie") install on a 2011 iMac into a
# display appliance: it starts straight into a full-screen standby screen and
# shows whatever a computer sends it over AirPlay or Moonlight.
#
# Run it as root from the folder it lives in:
#     sudo ./install.sh [--name "iMac Display"] [--no-moonlight] [--no-wifi] [--no-dvdcss]
#
# The ReScreen installer ISO runs it automatically at the end of Debian's own
# setup (with --in-installer, inside the new system before its first boot).
#
# It is safe to run again (for example after copying a newer version).
set -euo pipefail

NAME="iMac Display"
NAME_GIVEN=0
WITH_MOONLIGHT=1
WITH_WIFI=1
WITH_DVDCSS=1
IN_INSTALLER=0

usage() {
    cat <<'EOF'
Usage: sudo ./install.sh [options]

  --name "NAME"     Name shown in AirPlay menus and on screen (default: iMac Display)
  --no-moonlight    Skip Moonlight (low-latency streaming from Sunshine computers)
  --no-wifi         Don't download firmware for the iMac's built-in Wi-Fi
  --no-dvdcss       Don't build libdvdcss (needed for most copy-protected DVD films;
                    whether you may use it depends on your country's laws)
  --in-installer    Running inside Debian's installer (set by the ReScreen ISO)
  -h, --help        Show this help
EOF
}

ARGS="$*"
while [ $# -gt 0 ]; do
    case "$1" in
        --name) NAME="$(printf '%s' "${2:?--name needs a value}" | tr -d '\r\n')"; NAME_GIVEN=1; shift 2 ;;
        --no-moonlight) WITH_MOONLIGHT=0; shift ;;
        --no-wifi) WITH_WIFI=0; shift ;;
        --no-dvdcss) WITH_DVDCSS=0; shift ;;
        --in-installer) IN_INSTALLER=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FILES="$HERE/files"
KIOSK_USER=rescreen
LIB=/usr/local/lib/rescreen
CONF=/etc/rescreen.conf

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
say "Checking this computer"

[ "$(id -u)" -eq 0 ] || die "Run this as root:  sudo ./install.sh   (or: su -c ./install.sh)"
# Run by hand (an update), keep a copy of everything it prints, for when
# something goes wrong. Inside Debian's installer, the preseed already does.
if [ "$IN_INSTALLER" = 0 ]; then
    printf '\n===== %s: install.sh %s =====\n' "$(date '+%F %T')" "$ARGS" >> /var/log/rescreen-install.log
    exec > >(tee -a /var/log/rescreen-install.log) 2>&1
fi
[ -f "$FILES/home.py" ] || die "Can't find $FILES/home.py. Run install.sh from inside the rescreen folder."
command -v apt-get >/dev/null || die "This needs Debian."
[ "$(dpkg --print-architecture)" = amd64 ] || die "This needs 64-bit Debian (amd64)."
# Inside Debian's installer the new system isn't running yet: services can be
# enabled but not started. Network profiles and any Moonlight retry happen at
# first boot (rescreen-firstboot.service) either way.
if [ "$IN_INSTALLER" = 0 ] && systemd-detect-virt --chroot >/dev/null 2>&1; then
    IN_INSTALLER=1
fi
[ "$IN_INSTALLER" = 1 ] && echo "Running inside Debian's installer."

# shellcheck disable=SC1091
. /etc/os-release
if [ "${ID:-}" != debian ] || [ "${VERSION_ID:-}" != 13 ]; then
    warn "ReScreen is made for Debian 13 (trixie); this is ${PRETTY_NAME:-unknown}. Continuing anyway."
fi
product="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
case "$product" in
    iMac12,1) echo "Found a 21.5-inch iMac, 2011 ($product)." ;;
    iMac12,2) echo "Found a 27-inch iMac, 2011 ($product)." ;;
    *) warn "This computer says it is '${product:-unknown}', not a 2011 iMac. Continuing anyway." ;;
esac

# ---------------------------------------------------------------------------
say "Turning on Debian's firmware and contrib sections"

export DEBIAN_FRONTEND=noninteractive
# Inside Debian's installer the USB stick is still listed as a software source
# ("deb cdrom:"), and apt can't read it from here, so "apt-get update" fails.
# The installer only switches that line off after this script has run.
if [ -f /etc/apt/sources.list ]; then
    sed -i 's/^\([[:space:]]*deb\(-src\)\{0,1\}[[:space:]]\{1,\}\(\[[^]]*\][[:space:]]\{1,\}\)\{0,1\}cdrom:\)/#\1/' /etc/apt/sources.list
fi
apt-get update
apt-get install -y python3

python3 - <<'PY'
import pathlib, re
want = ["main", "contrib", "non-free-firmware"]

old = pathlib.Path("/etc/apt/sources.list")
if old.exists():
    out = []
    for line in old.read_text().splitlines():
        s = line.strip()
        if re.match(r"deb(-src)?\s", s) and "cdrom:" not in s and " main" in s:
            parts = s.split()
            parts += [c for c in want if c not in parts]
            line = " ".join(parts)
        out.append(line)
    old.write_text("\n".join(out) + "\n")

new = pathlib.Path("/etc/apt/sources.list.d/debian.sources")
if new.exists():
    def fix(m):
        comps = m.group(1).split()
        return "Components: " + " ".join(comps + [c for c in want if c not in comps])
    new.write_text(re.sub(r"^Components:[ \t]*(.*)$", fix, new.read_text(), flags=re.M))
PY
apt-get update

# ---------------------------------------------------------------------------
say "Installing the display software (this takes a while)"

PKGS=(
    # Display session
    xserver-xorg-core xserver-xorg-input-libinput xserver-xorg-video-radeon xinit x11-xserver-utils
    libgl1-mesa-dri matchbox-window-manager unclutter-xfixes python3-tk fonts-inter fonts-dejavu-core
    xdotool wmctrl python3-pil python3-pil.imagetk pciutils
    # The iMac's Radeon graphics and hardware video decoding
    firmware-amd-graphics mesa-va-drivers mesa-vdpau-drivers vainfo intel-microcode
    # AirPlay receiver
    uxplay avahi-daemon avahi-utils
    gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav
    gstreamer1.0-gl gstreamer1.0-x gstreamer1.0-pulseaudio gstreamer1.0-alsa
    # Sound through the iMac's speakers
    pipewire-audio wireplumber
    # Networking, power and boot
    network-manager polkitd dbus-user-session sudo iproute2 brightnessctl plymouth plymouth-themes
)
[ "$WITH_MOONLIGHT" = 1 ] && PKGS+=(flatpak)
apt-get install -y "${PKGS[@]}"

# DVD player: VLC's engine (it shows a DVD's menus), without the VLC app itself.
apt-get install -y --no-install-recommends python3-vlc vlc-bin vlc-plugin-base vlc-plugin-video-output eject

# Most DVD films are copy-protected (CSS). libdvdcss reads them; Debian can't
# ship it, so libdvd-pkg downloads its source from VideoLAN and builds it here.
if [ "$WITH_DVDCSS" = 1 ]; then
    say "Setting up libdvdcss, for copy-protected DVDs"
    echo "libdvd-pkg libdvd-pkg/first-install note" | debconf-set-selections
    echo "libdvd-pkg libdvd-pkg/post-invoke_hook-install boolean true" | debconf-set-selections
    if apt-get install -y libdvd-pkg && dpkg-reconfigure -f noninteractive libdvd-pkg; then
        echo "libdvdcss is installed."
    else
        warn "libdvdcss didn't build. DVDs without copy protection still play; run this installer again later."
    fi
fi

# The 2011 iMac's Wi-Fi chip (Broadcom BCM4331) needs firmware that Debian
# can't ship; this package downloads it from Broadcom's driver files.
has_bcm4331() {
    local d
    for d in /sys/bus/pci/devices/*; do
        [ "$(cat "$d/vendor" 2>/dev/null)" = 0x14e4 ] && [ "$(cat "$d/device" 2>/dev/null)" = 0x4331 ] && return 0
    done
    return 1
}
if [ "$WITH_WIFI" = 1 ] && has_bcm4331; then
    say "Getting firmware for the built-in Wi-Fi"
    apt-get install -y firmware-b43-installer || warn "Wi-Fi firmware didn't install. Wired Ethernet still works."
fi

install -d /var/lib/rescreen
if [ "$WITH_MOONLIGHT" = 1 ]; then
    touch /var/lib/rescreen/want-moonlight
    say "Installing Moonlight from Flathub"
    if flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo &&
       flatpak install --system -y --noninteractive flathub com.moonlight_stream.Moonlight; then
        echo "Moonlight installed."
    else
        warn "Moonlight didn't install now; it will be retried automatically at each start-up."
    fi
fi

# ---------------------------------------------------------------------------
say "Creating the display user and installing ReScreen"

if ! id "$KIOSK_USER" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash --comment "ReScreen display" "$KIOSK_USER"
fi
passwd -l "$KIOSK_USER" >/dev/null   # no password: it only ever logs in by itself on the iMac's screen
for g in video audio render cdrom; do
    getent group "$g" >/dev/null && usermod -aG "$g" "$KIOSK_USER"
done
KIOSK_HOME="$(getent passwd "$KIOSK_USER" | cut -d: -f6)"

# While this runs, the settings file may change: the boot screen catches up at the end.
[ "$IN_INSTALLER" != 1 ] && systemctl stop rescreen-style.path >/dev/null 2>&1 || true

install -d -m 0755 "$LIB"
install -m 0755 "$FILES/home.py" "$LIB/home.py"
install -m 0755 "$FILES/dvdplayer.py" "$LIB/dvdplayer.py"
install -m 0755 "$FILES/hotkeys.py" "$LIB/hotkeys.py"
# The iDisplay style (Settings -> Style), music over AirPlay, and About this iMac
install -m 0644 "$FILES/desktop.py" "$LIB/desktop.py"
install -m 0644 "$FILES/nowplaying.py" "$LIB/nowplaying.py"
install -m 0644 "$FILES/stats.py" "$LIB/stats.py"
# ...and its boot screen, which follows the style (style.py, as root)
install -m 0755 "$FILES/style.py" "$LIB/style.py"
install -m 0644 "$FILES/rescreen-style.path" /etc/systemd/system/rescreen-style.path
install -m 0644 "$FILES/rescreen-style.service" /etc/systemd/system/rescreen-style.service
THEME=/usr/share/plymouth/themes/idisplay
install -d -m 0755 "$THEME"
install -m 0644 "$FILES"/plymouth/idisplay/* "$THEME/"
for t in "$THEME"/throbber-*.png; do cp "$t" "${t/throbber-/animation-}"; done
for f in bullet capslock entry keyboard keymap-render lock bgrt-fallback; do
    # the small pictures for password prompts, from Debian's own spinner theme
    if [ -f "/usr/share/plymouth/themes/spinner/$f.png" ]; then
        cp "/usr/share/plymouth/themes/spinner/$f.png" "$THEME/"
    fi
done
install -m 0644 "$FILES/kbdconfig" "$LIB/kbdconfig"
install -m 0755 "$FILES/session.sh" "$LIB/session.sh"
install -m 0755 "$FILES/firstboot.sh" "$LIB/firstboot.sh"
install -m 0644 "$FILES/rescreen-firstboot.service" /etc/systemd/system/rescreen-firstboot.service
# Automatic updates: once a day, install the newest ReScreen release from GitHub.
install -m 0755 "$FILES/update.py" "$LIB/update.py"
install -m 0644 "$FILES/rescreen-update.service" /etc/systemd/system/rescreen-update.service
install -m 0644 "$FILES/rescreen-update.timer" /etc/systemd/system/rescreen-update.timer
# ...and when asked for, in Settings -> Check for updates.
install -m 0644 "$FILES/rescreen-update-now.service" /etc/systemd/system/rescreen-update-now.service
# Fan control: keeps the hard drive fan quiet (see fans.py).
install -m 0755 "$FILES/fans.py" "$LIB/fans.py"
install -m 0644 "$FILES/rescreen-fans.service" /etc/systemd/system/rescreen-fans.service
[ -f "$FILES/VERSION" ] && install -m 0644 "$FILES/VERSION" "$LIB/version"
install -m 0644 -o "$KIOSK_USER" -g "$KIOSK_USER" "$FILES/bash_profile" "$KIOSK_HOME/.bash_profile"

# Is there a macOS install to offer in the Power menu ("Restart into macOS")?
MACOS_MODE=none
if blkid -t TYPE=hfsplus -o device >/dev/null 2>&1; then
    MACOS_MODE=grub
elif blkid -t TYPE=apfs -o device >/dev/null 2>&1; then
    MACOS_MODE=option
fi
echo "macOS on this disk: $(case $MACOS_MODE in grub) echo "yes (HFS+), the Power menu restarts straight into it" ;;
    option) echo "yes (APFS), the Power menu restarts and you hold Option to pick it" ;; *) echo "not found" ;; esac)"

set_conf() {  # set_conf SECTION KEY VALUE  (keeps comments and other settings)
    python3 - "$CONF" "$1" "$2" "$3" <<'PY'
import re, sys
path, section, key, value = sys.argv[1:]
lines = open(path, encoding="utf-8").read().splitlines()
current = None
for i, line in enumerate(lines):
    m = re.match(r"\s*\[(.+)\]\s*$", line)
    if m:
        current = m.group(1).strip()
    elif current == section and re.match(rf"\s*{re.escape(key)}\s*[=:]", line):
        lines[i] = f"{key} = {value}"
        break
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
}

if [ ! -f "$CONF" ]; then
    cp "$FILES/rescreen.conf" "$CONF"
    set_conf display name "$NAME"
    set_conf macos mode "$MACOS_MODE"
    chmod 0644 "$CONF"
    echo "Settings written to $CONF"
else
    [ "$NAME_GIVEN" = 1 ] && set_conf display name "$NAME"
    echo "Kept your existing settings in $CONF"
fi
# The settings screen saves changes here itself.
chown "$KIOSK_USER:$KIOSK_USER" "$CONF"
chmod 0644 "$CONF"

# ...and lets you pick a Wi-Fi network, which NetworkManager allows only for
# users that polkit says may.
install -d /etc/polkit-1/rules.d
cat > /etc/polkit-1/rules.d/50-rescreen.rules <<EOF
// ReScreen: the display user may choose Wi-Fi networks from the settings screen.
polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 && subject.user === "$KIOSK_USER") {
        return polkit.Result.YES;
    }
});
EOF
chmod 0644 /etc/polkit-1/rules.d/50-rescreen.rules

# The display user may power off, restart, restart into macOS, and start an update
# of ReScreen from its releases - nothing else.
cat > /etc/sudoers.d/rescreen <<EOF
# ReScreen: let the display screen turn the iMac off, restart it, restart into macOS,
# or install a new ReScreen release now (Settings -> Check for updates).
$KIOSK_USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot, /usr/sbin/grub-reboot rescreen-macos, /usr/bin/systemctl start --no-block rescreen-update-now.service
EOF
chmod 0440 /etc/sudoers.d/rescreen
visudo -cf /etc/sudoers.d/rescreen >/dev/null || { rm -f /etc/sudoers.d/rescreen; die "sudoers rule was invalid"; }

# ---------------------------------------------------------------------------
say "Starting ReScreen automatically at power-on"

install -d /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/rescreen-autologin.conf <<'EOF'
# ReScreen: log the display user in on the iMac's screen without a password prompt.
[Service]
ExecStart=
ExecStart=-/sbin/agetty -o '-p -f -- \\u' --noclear --autologin rescreen %I $TERM
EOF
for dm in gdm3 gdm lightdm sddm xdm lxdm; do
    systemctl disable "$dm.service" >/dev/null 2>&1 || true
done
systemctl set-default multi-user.target >/dev/null
# An appliance shouldn't fall asleep; the screen turns itself off instead.
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null
[ "$IN_INSTALLER" = 1 ] || systemctl daemon-reload

# ---------------------------------------------------------------------------
say "Setting up networking"

install -d /etc/NetworkManager/conf.d
cat > /etc/NetworkManager/conf.d/rescreen.conf <<'EOF'
# ReScreen: NetworkManager handles every network port, using the rescreen-* profiles.
[main]
no-auto-default=*

[ifupdown]
managed=false
EOF

# NetworkManager takes over at the next start-up; until then the current
# connection (maybe your SSH session) keeps working. The network profiles are
# created at first boot by rescreen-firstboot.service.
systemctl enable NetworkManager >/dev/null 2>&1 || true
rm -f /var/lib/rescreen/network-configured

# Debian's installer configures the network in /etc/network/interfaces; hand it to NetworkManager.
if grep -Eq '^[[:space:]]*(auto|allow-hotplug|iface)[[:space:]]+[^l[:space:]]' /etc/network/interfaces 2>/dev/null; then
    [ -e /etc/network/interfaces.before-rescreen ] ||
        cp /etc/network/interfaces /etc/network/interfaces.before-rescreen
    cat > /etc/network/interfaces <<'EOF'
# Networking is handled by NetworkManager (set up by ReScreen).
# The old version of this file is /etc/network/interfaces.before-rescreen

source /etc/network/interfaces.d/*

auto lo
iface lo inet loopback
EOF
fi

# The iMac's infrared receiver, for the Apple Remote; networking over a
# Thunderbolt cable, where the hardware allows it; and for the fan control, the
# iMac's fan controller (applesmc) and the drives' own thermometers (drivetemp).
printf '%s\n' hid_appleir thunderbolt_net applesmc drivetemp > /etc/modules-load.d/rescreen.conf

# The iMac's SuperDrive loads discs through a slot. When a program opens a drive
# whose "tray" is open, the kernel closes the tray first (dev.cdrom.autoclose);
# on a slot-loading drive that pulls a disc that was just ejected back in.
cat > /etc/udev/rules.d/60-rescreen-cdrom.rules <<'EOF'
# ReScreen: never pull an ejected disc back into the slot.
ACTION=="add", SUBSYSTEM=="block", KERNEL=="sr[0-9]*", RUN+="/bin/sh -c 'echo 0 > /proc/sys/dev/cdrom/autoclose'"
EOF
if [ "$IN_INSTALLER" != 1 ] && [ -w /proc/sys/dev/cdrom/autoclose ]; then
    echo 0 > /proc/sys/dev/cdrom/autoclose || true
fi

# The Apple Remote's + and - give the same keys as a keyboard's volume keys. In a DVD menu the
# remote's move up and down (it has no arrow buttons) while a keyboard's change the volume, so the
# DVD player reads the remote's receiver to tell them apart: let the person at the screen read it.
cat > /etc/udev/rules.d/70-rescreen-remote.rules <<'EOF'
# ReScreen: the Apple Remote's receiver can be read by the person at the screen (the DVD player).
SUBSYSTEM=="input", KERNEL=="event*", ATTRS{idVendor}=="05ac", ATTRS{idProduct}=="8240|8241|8242|8243|1440", TAG+="uaccess"
EOF
if [ "$IN_INSTALLER" != 1 ]; then
    udevadm control --reload >/dev/null 2>&1 || true
    udevadm trigger --action=change --subsystem-match=input >/dev/null 2>&1 || true
fi

systemctl enable avahi-daemon rescreen-firstboot.service rescreen-update.timer rescreen-fans.service \
    rescreen-style.path >/dev/null
if [ "$IN_INSTALLER" != 1 ]; then
    systemctl start rescreen-update.timer >/dev/null 2>&1 || true
    # (not applesmc: if the iMac's fan chip doesn't answer, loading it takes minutes; fans.py asks for it,
    # in the background)
    modprobe drivetemp >/dev/null 2>&1 || true
    # restart: an update brings a new fans.py. It gives the fans back to the iMac while it restarts.
    # (reset-failed: an older version could give up after failing a few times.)
    systemctl reset-failed rescreen-fans.service >/dev/null 2>&1 || true
    systemctl restart rescreen-fans.service >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------------------
say "Setting up the boot menu"

install -d /etc/default/grub.d
timeout=1
[ "$MACOS_MODE" = grub ] && timeout=3
cat > /etc/default/grub.d/rescreen.cfg <<EOF
# ReScreen: quiet boot with a splash screen. GRUB_DEFAULT=saved lets the
# Power menu's "Restart into macOS" pick macOS for one boot only.
GRUB_DEFAULT=saved
GRUB_TIMEOUT=$timeout
GRUB_TIMEOUT_STYLE=menu
GRUB_CMDLINE_LINUX_DEFAULT="quiet splash loglevel=3"
EOF
if [ "$MACOS_MODE" = grub ]; then
    install -m 0755 "$FILES/grub-macos" /etc/grub.d/40_rescreen_macos
else
    rm -f /etc/grub.d/40_rescreen_macos
fi
# The boot screen: Debian's spinner, or the iDisplay picture (Settings -> Style).
python3 "$LIB/style.py" --no-initramfs || plymouth-set-default-theme spinner >/dev/null 2>&1 || true
update-initramfs -u
update-grub
grub-set-default 0
[ "$IN_INSTALLER" != 1 ] && systemctl start rescreen-style.path >/dev/null 2>&1 || true

# ---------------------------------------------------------------------------
say "All set"
cat <<EOF

  Version:        $(cat "$LIB/version" 2>/dev/null || echo unknown)
  AirPlay name:   $(sed -n 's/^name *= *//p' "$CONF" | head -n1)
  macOS:          $MACOS_MODE (Power menu: Restart into macOS)
  Settings:       $CONF
  Logs:           $KIOSK_HOME/.local/state/rescreen/

EOF
if [ "$IN_INSTALLER" = 0 ]; then
    printf 'Restart the iMac to start ReScreen:\n\n    sudo reboot\n\n'
fi
