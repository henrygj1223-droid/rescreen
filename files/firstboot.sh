#!/bin/bash
# ReScreen first-boot setup, run by rescreen-firstboot.service at every boot
# until its work is done (then it does nothing):
#   1. network profiles for NetworkManager (done once);
#   2. Moonlight, if downloading it during installation failed (retried each boot).
set -u
STATE=/var/lib/rescreen
mkdir -p "$STATE"
log() { echo "rescreen-firstboot: $*"; }

nm_ready() {
    local _
    for _ in $(seq 1 90); do
        nmcli general status >/dev/null 2>&1 && return 0
        sleep 1
    done
    return 1
}

if [ ! -e "$STATE/network-configured" ]; then
    nm_ready || { log "NetworkManager isn't running; will try again next boot"; exit 1; }

    # Any wired port (Ethernet, or Thunderbolt networking where the kernel
    # supports it): use the network's DHCP if there is one; with a cable straight
    # to a computer, fall back to a self-assigned 169.254.x.x address, as Macs
    # and PCs do.
    nmcli connection delete rescreen-wired >/dev/null 2>&1 || true
    opts=(con-name rescreen-wired
        connection.autoconnect yes connection.autoconnect-priority 10 connection.multi-connect multiple
        match.interface-name "en* eth* thunderbolt*"
        ipv4.method auto ipv4.link-local fallback ipv4.dhcp-timeout 2147483647 ipv4.may-fail yes
        ipv6.method auto ipv6.may-fail yes)
    if nmcli connection add type ethernet "${opts[@]}" >/dev/null 2>&1 ||
       nmcli connection add type ethernet ifname '*' "${opts[@]}" >/dev/null; then
        log "wired network profile created"
    else
        log "couldn't create the wired network profile; set it up with: sudo nmtui"
    fi

    # Wi-Fi set up in Debian's installer lived in /etc/network/interfaces; move it over.
    old=/etc/network/interfaces.before-rescreen
    if [ -f "$old" ]; then
        ssid="$(awk '$1=="wpa-ssid"{ $1=""; sub(/^ +/, ""); print; exit }' "$old")"
        psk="$(awk '$1=="wpa-psk"{ $1=""; sub(/^ +/, ""); print; exit }' "$old")"
        if [ -n "$ssid" ] && ! nmcli -t -f NAME connection show | grep -qx rescreen-wifi; then
            nmcli connection add type wifi con-name rescreen-wifi ssid "$ssid" \
                wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$psk" >/dev/null &&
                log "moved Wi-Fi network $ssid to NetworkManager"
        fi
    fi
    touch "$STATE/network-configured"
fi

if [ -e "$STATE/want-moonlight" ] && ! flatpak info com.moonlight_stream.Moonlight >/dev/null 2>&1; then
    if nm-online -q -t 180; then
        log "installing Moonlight from Flathub"
        flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo &&
            flatpak install --system -y --noninteractive flathub com.moonlight_stream.Moonlight &&
            log "Moonlight installed"
    else
        log "no internet connection; will try installing Moonlight again next boot"
    fi
fi
exit 0
