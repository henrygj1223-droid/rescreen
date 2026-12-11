#!/usr/bin/env python3
"""Keys that work whatever is showing: the brightness keys, during a DVD, Moonlight or AirPlay too.

The screen program (home.py) runs this. It grabs the brightness keys on the X display's root window,
so they come here whichever window has the keyboard, and prints a line for each press:
"brightness+" or "brightness-". home.py changes the brightness and shows the level on top.

It's a process of its own because Xlib's error handler is shared by everything in a process, and
the screen program's Tk has its own.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import sys

KEYS = {"XF86MonBrightnessUp": "brightness+", "XF86MonBrightnessDown": "brightness-"}
ANY_MODIFIER = 1 << 15
GRAB_MODE_ASYNC = 1
KEY_PRESS = 2


class XKeyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
                ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
                ("state", ctypes.c_uint), ("keycode", ctypes.c_uint), ("same_screen", ctypes.c_int)]


class XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xkey", XKeyEvent), ("pad", ctypes.c_long * 24)]


ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def load_x11():
    x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
    x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    x.XDefaultRootWindow.restype, x.XDefaultRootWindow.argtypes = ctypes.c_ulong, [ctypes.c_void_p]
    x.XStringToKeysym.restype, x.XStringToKeysym.argtypes = ctypes.c_ulong, [ctypes.c_char_p]
    x.XKeysymToKeycode.restype, x.XKeysymToKeycode.argtypes = ctypes.c_ubyte, [ctypes.c_void_p, ctypes.c_ulong]
    x.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int]
    x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(XEvent)]
    x.XSetErrorHandler.argtypes = [ERROR_HANDLER]
    return x


def main() -> int:
    try:
        x = load_x11()
    except OSError as e:
        print(f"hotkeys: no X library: {e}", file=sys.stderr)
        return 1
    errors: list[int] = []
    handler = ERROR_HANDLER(lambda display, event: errors.append(1) or 0)   # never exit on an X error
    x.XSetErrorHandler(handler)
    display = x.XOpenDisplay(None)
    if not display:
        print("hotkeys: can't open the display", file=sys.stderr)
        return 1
    root = x.XDefaultRootWindow(display)
    codes: dict[int, str] = {}
    for name, action in KEYS.items():
        code = x.XKeysymToKeycode(display, x.XStringToKeysym(name.encode()))
        if code:
            x.XGrabKey(display, code, ANY_MODIFIER, root, 1, GRAB_MODE_ASYNC, GRAB_MODE_ASYNC)
            codes[code] = action
    x.XSync(display, 0)
    if errors or not codes:
        print("hotkeys: couldn't take the brightness keys", file=sys.stderr)
        return 1
    print("ready", flush=True)
    event = XEvent()
    while True:
        x.XNextEvent(display, ctypes.byref(event))
        if event.type == KEY_PRESS and event.xkey.keycode in codes:
            print(codes[event.xkey.keycode], flush=True)


if __name__ == "__main__":
    sys.exit(main())
