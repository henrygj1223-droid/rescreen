#!/bin/sh
# ReScreen X session. startx runs this from ~/.bash_profile when the display
# user is logged in automatically on the first console.

STATE="${XDG_STATE_HOME:-$HOME/.local/state}/rescreen"
mkdir -p "$STATE"
LOG="$STATE/home.log"
if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 2000000 ]; then
    mv -f "$LOG" "$LOG.old"
fi

# X must never blank the screen by itself: ReScreen decides when the panel
# sleeps. DPMS stays enabled (with no timeouts) so "xset dpms force off" works
# and any key press turns the panel back on.
xset s off
xset s noblank
xset dpms 0 0 0
xset +dpms

# Hide the mouse pointer over AirPlay pictures and DVDs: it shows while the
# mouse moves and hides again 2 seconds after it stops. (Debian 13 names the
# program unclutter-xfixes; plain "unclutter" is the older one.) The standby
# screen hides the pointer all the time by itself.
if command -v unclutter-xfixes >/dev/null 2>&1; then
    unclutter-xfixes --timeout 2 --jitter 3 --start-hidden &
elif command -v unclutter >/dev/null 2>&1; then
    unclutter -idle 2 -root &
fi

# Every window full screen, no title bars. The newest window (an AirPlay or
# Moonlight picture) sits on top of the standby screen and disappears with it.
# No keyboard shortcuts of its own (its defaults include Alt+C to close a
# window): every key goes to whatever is showing. Its complaints go to the log too.
KBD=/usr/local/lib/rescreen/kbdconfig
[ -f "$KBD" ] || KBD=/dev/null
matchbox-window-manager -use_titlebar no -use_cursor yes -kbdconfig "$KBD" 2>>"$LOG" &

exec python3 /usr/local/lib/rescreen/home.py >>"$LOG" 2>&1
