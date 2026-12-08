#!/usr/bin/env bash
# Build the ReScreen installer ISO from Debian's official netinst image.
#
#   ./build-iso.sh                                   # downloads the current Debian 13 netinst
#   ./build-iso.sh path/to/debian-13.x.y-amd64-netinst.iso
#
# Output: dist/rescreen-installer-debian-<version>-amd64.iso
#
# The ISO is Debian's own installer with three things added:
#   * a first boot-menu entry, "Install ReScreen next to macOS";
#   * that entry's answers file (iso/preseed.cfg), baked into a copy of the installer's initrd;
#   * this folder at /rescreen, whose install.sh runs at the end of the installation.
# Debian's own menu entries are untouched.
#
# Needs: xorriso, cpio, gzip, curl, and gpg to check Debian's signature.
# Set XORRISO=/path/to/xorriso to use a copy that isn't on PATH. Runs as a normal user.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
XORRISO="${XORRISO:-xorriso}"
MIRROR="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd"
DEBIAN_CD_KEY="DF9B9C49EAA9298432589D76DA87E80D6294BE9B"   # Debian CD signing key

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die()  { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

for tool in $XORRISO cpio gzip curl md5sum; do
    command -v "${tool%% *}" >/dev/null || die "$tool is needed (e.g. sudo apt install xorriso cpio gzip curl)"
done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# ---------------------------------------------------------------------------
if [ $# -ge 1 ]; then
    ISO_IN="$(readlink -f "$1")"
    [ -f "$ISO_IN" ] || die "No such file: $1"
else
    say "Getting the current Debian 13 netinst image"
    cache="$HERE/dist/cache"
    mkdir -p "$cache"
    curl -fsSL "$MIRROR/SHA512SUMS" -o "$cache/SHA512SUMS"
    curl -fsSL "$MIRROR/SHA512SUMS.sign" -o "$cache/SHA512SUMS.sign"
    if command -v gpg >/dev/null; then
        export GNUPGHOME="$work/gnupg"
        mkdir -m 700 "$GNUPGHOME"
        gpg --batch --quiet --keyserver hkps://keyring.debian.org --recv-keys "$DEBIAN_CD_KEY" ||
            die "Couldn't fetch Debian's signing key to check the download"
        gpg --batch --quiet --verify "$cache/SHA512SUMS.sign" "$cache/SHA512SUMS" ||
            die "Debian's checksum list has a bad signature"
        echo "Checksum list signed by the Debian CD signing key."
    else
        echo "gpg not found: checking the download against the checksum list only."
    fi
    name="$(grep -o 'debian-13\.[0-9.]*-amd64-netinst\.iso' "$cache/SHA512SUMS" | head -n1)"
    [ -n "$name" ] || die "Couldn't find a Debian 13 netinst image on $MIRROR"
    if [ ! -f "$cache/$name" ]; then
        curl -fL --retry 3 -o "$cache/$name.part" "$MIRROR/$name"
        mv "$cache/$name.part" "$cache/$name"
    fi
    (cd "$cache" && grep " $name\$" SHA512SUMS | sha512sum -c -) || die "Download is damaged; delete $cache/$name and retry"
    ISO_IN="$cache/$name"
fi

version="$(basename "$ISO_IN" | grep -o '13\.[0-9]*\.[0-9]*' || echo 13)"
OUT="$HERE/dist/rescreen-installer-debian-$version-amd64.iso"
mkdir -p "$HERE/dist"

# ---------------------------------------------------------------------------
say "Reading $(basename "$ISO_IN")"
orig="$work/orig"
mkdir -p "$orig"
"$XORRISO" -osirrox on -indev "$ISO_IN" \
    -extract /boot/grub/grub.cfg "$orig/grub.cfg" \
    -extract /isolinux/menu.cfg "$orig/menu.cfg" \
    -extract /isolinux/gtk.cfg "$orig/gtk.cfg" \
    -extract /install.amd/initrd.gz "$orig/initrd.gz" \
    -extract /install.amd/gtk/initrd.gz "$orig/initrd-gtk.gz" \
    -extract /md5sum.txt "$orig/md5sum.txt" 2>/dev/null
grep -q "^menuentry" "$orig/grub.cfg" || die "Unexpected boot menu layout in this ISO"

stage="$work/stage"     # every file that is new or changed, at its path in the ISO
mkdir -p "$stage/boot/grub" "$stage/isolinux" "$stage/install.amd/gtk" "$stage/rescreen"

say "Adding the answers file to copies of the installer's initrd"
mkdir -p "$work/pre"
cp "$HERE/iso/preseed.cfg" "$work/pre/preseed.cfg"
add_preseed() {  # add_preseed IN.gz OUT.gz
    gzip -dc "$1" > "$work/initrd"
    (cd "$work/pre" && echo preseed.cfg | cpio --quiet -H newc -o -A -F "$work/initrd")
    gzip -9 -n -c "$work/initrd" > "$2"
    rm -f "$work/initrd"
}
add_preseed "$orig/initrd.gz" "$stage/install.amd/initrd-rescreen.gz"
add_preseed "$orig/initrd-gtk.gz" "$stage/install.amd/gtk/initrd-rescreen.gz"

say "Adding the boot menu entries"
# UEFI (how Macs boot): GRUB. Our entries go first, so they're highlighted.
# Text mode is the default: on 2011 iMacs the graphical installer's display
# fails with "Cannot run in framebuffer mode. Please specify busIDs".
cat > "$work/entries.grub" <<'EOF'
menuentry --hotkey=r 'Install ReScreen next to macOS' {
    set background_color=black
    linux    /install.amd/vmlinuz vga=788 --- quiet
    initrd   /install.amd/initrd-rescreen.gz
}
menuentry 'Install ReScreen next to macOS (graphical, may not start on iMacs)' {
    set background_color=black
    linux    /install.amd/vmlinuz vga=788 --- quiet
    initrd   /install.amd/gtk/initrd-rescreen.gz
}
EOF
awk -v entries="$work/entries.grub" '
    /^menuentry/ && !done { while ((getline line < entries) > 0) print line; done = 1 }
    { print }' "$orig/grub.cfg" > "$stage/boot/grub/grub.cfg"

# BIOS / legacy boot: isolinux.
cat > "$stage/isolinux/rescreen.cfg" <<'EOF'
label rescreen
	menu label Install ^ReScreen next to macOS
	menu default
	kernel /install.amd/vmlinuz
	append vga=788 initrd=/install.amd/initrd-rescreen.gz --- quiet
label rescreengui
	menu label Install ReScreen next to macOS (graphical)
	kernel /install.amd/vmlinuz
	append vga=788 initrd=/install.amd/gtk/initrd-rescreen.gz --- quiet
EOF
sed 's/^include gtk\.cfg$/include rescreen.cfg\ninclude gtk.cfg/' "$orig/menu.cfg" > "$stage/isolinux/menu.cfg"
grep -v '^[[:space:]]*menu default$' "$orig/gtk.cfg" > "$stage/isolinux/gtk.cfg"
grep -q 'include rescreen.cfg' "$stage/isolinux/menu.cfg" || die "Couldn't add the BIOS menu entry"

say "Adding ReScreen"
cp -r "$HERE/install.sh" "$HERE/README.md" "$HERE/files" "$stage/rescreen/"
mkdir -p "$stage/rescreen/iso" && cp "$HERE/iso/preseed.cfg" "$stage/rescreen/iso/"

# Keep the installer's "check the disc for defects" option working.
(cd "$stage" && find . -type f -print0 | sort -z | xargs -0 md5sum) > "$work/new.md5"
awk 'NR == FNR { changed[$2] = 1; next } !($2 in changed)' "$work/new.md5" "$orig/md5sum.txt" > "$stage/md5sum.txt"
cat "$work/new.md5" >> "$stage/md5sum.txt"

# ---------------------------------------------------------------------------
say "Writing $(basename "$OUT")"
maps=()
while IFS= read -r -d '' f; do
    maps+=(-map "$f" "/${f#"$stage"/}")
done < <(find "$stage" -type f -print0)
rm -f "$OUT"
"$XORRISO" -indev "$ISO_IN" -outdev "$OUT" "${maps[@]}" -boot_image any replay 2>&1 |
    grep -Ev '^xorriso : UPDATE|^Drive current|^Media current|^Media status|^Media summary|^Added to ISO' || true
[ -s "$OUT" ] || die "xorriso didn't write the ISO"

(cd "$(dirname "$OUT")" && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")
say "Done"
echo "  $OUT"
echo "  $(du -h "$OUT" | cut -f1), SHA-256 in $(basename "$OUT").sha256"
echo
echo "Write it to a USB stick with balenaEtcher (or dd), then start the iMac holding the Option key."
