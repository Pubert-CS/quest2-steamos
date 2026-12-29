#!/usr/bin/python3
"""/opt/q3s/remote (q3s-remote.service): the desktop's picture to tools/q3s_remote.py on the PC, its mouse and keys back.

On the USB cable only. No password: whoever holds the cable has the root shell on the serial port anyway.
From the PC, lines: "f" = send a picture, "m x y", "b button down", "k keysym down".
A picture: width, height (first time only), then for every band of rows that changed: number, length, zlib data; then 0xffff 0.
"""
import ctypes
import mmap
import socket
import struct
import threading
import time
import zlib

BAND = 64
PICTURE = '/tmp/q3sfb/Xvfb_screen0'   # an XWD file: header, colours, then the pixels (BGRX)


def bands(old, new, pitch):
    """The bands of rows in new that differ from old, as (number, bytes)."""
    step = BAND * pitch
    return [(i // step, new[i:i + step]) for i in range(0, len(new), step) if new[i:i + step] != old[i:i + step]]


def serve(link, x, xt, display):
    with open(PICTURE, 'rb') as f:
        head = struct.unpack('>25I', f.read(100))
        start, width, height, pitch = head[0] + head[19] * 12, head[4], head[5], head[12]
        picture = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    link.sendall(struct.pack('>HH', width, height))
    wanted = threading.Semaphore(0)

    def pictures():   # beside the keys: a key's release that waits for a picture would make the key repeat
        old = b''
        while True:
            wanted.acquire()
            new = picture[start:start + pitch * height]
            out = b''.join(struct.pack('>HI', i, len(z)) + z for i, z in ((i, zlib.compress(b, 1)) for i, b in bands(old, new, pitch)))
            old = new
            try:
                link.sendall(out + struct.pack('>HI', 0xffff, 0))
            except OSError:
                return
    threading.Thread(target=pictures, daemon=True).start()
    x.XAutoRepeatOff(display)   # the PC sends the repeats of a held key itself
    for line in link.makefile('r'):
        what, *n = line.split()
        if what == 'f':
            wanted.release()
        elif what == 'm':
            xt.XTestFakeMotionEvent(display, -1, int(n[0]), int(n[1]), 0)
        elif what == 'b':
            xt.XTestFakeButtonEvent(display, int(n[0]), int(n[1]), 0)
        elif what == 'k':
            name = 'comma' if n[0] == 'less' else n[0]   # X finds < on a key that US keyboards lack
            code = x.XKeysymToKeycode(display, x.XStringToKeysym(name.encode()))
            if code:
                if n[1] == '1':
                    xt.XTestFakeKeyEvent(display, code, 0, 0)   # a repeat is a new press
                xt.XTestFakeKeyEvent(display, code, int(n[1]), 0)
        x.XFlush(display)


def main():
    x, xt = ctypes.CDLL('libX11.so.6'), ctypes.CDLL('libXtst.so.6')
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XStringToKeysym.restype = ctypes.c_ulong
    x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x.XFlush.argtypes = x.XAutoRepeatOff.argtypes = [ctypes.c_void_p]
    xt.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
    xt.XTestFakeButtonEvent.argtypes = xt.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    door = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    door.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'usb0')
    door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    door.bind(('::', 10811))
    door.listen(1)
    while True:
        link, _ = door.accept()
        display = x.XOpenDisplay(None)
        with link:
            if not display:   # the desktop is not up yet; the PC tries again
                time.sleep(1)
                continue
            try:
                serve(link, x, xt, display)
            except (OSError, ValueError):   # the PC closed the window
                pass


if __name__ == '__main__':
    main()
