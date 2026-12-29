#!/usr/bin/env python3
"""A window with the desktop of the SteamOS that runs on a Quest 3S; mouse and keyboard work in it.

    q3s_remote.py

Goes over the headset's USB cable (tools/q3s_serve.py has to be running; quest3s/remote.py is the other end).
What you type, passwords too, goes to the headset only and is not saved here.
"""
import socket
import struct
import threading
import time
import tkinter
import zlib

import q3s_serve

BAND = 64
SCALE = 2   # the headset's 1832 x 1920 at half size


def pixels(bgrx):
    """BGRX as the headset has it -> RGB."""
    rgb = bytearray(len(bgrx) // 4 * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgrx[2::4], bgrx[1::4], bgrx[0::4]
    return rgb


class Remote:
    def __init__(self):
        self.link = None
        self.window = tkinter.Tk()
        self.window.title('Quest 3S - waiting for the desktop')
        self.window.resizable(False, False)
        self.label = tkinter.Label(self.window, borderwidth=0, background='black', width=90, height=40)
        self.label.pack()
        self.new = None
        self.window.bind('<Motion>', lambda e: self.send(f'm {e.x * SCALE} {e.y * SCALE}'))
        self.window.bind('<ButtonPress>', lambda e: self.send(f'b {e.num} 1'))
        self.window.bind('<ButtonRelease>', lambda e: self.send(f'b {e.num} 0'))
        self.window.bind('<MouseWheel>', lambda e: [self.send(f'b {4 if e.delta > 0 else 5} {down}') for down in (1, 0)])
        self.window.bind('<KeyPress>', lambda e: self.send(f'k {e.keysym} 1') or 'break')
        self.window.bind('<KeyRelease>', lambda e: self.send(f'k {e.keysym} 0') or 'break')
        self.window.bind('<FocusOut>', lambda e: [self.send(f'k {k} 0') for k in ('Shift_L', 'Control_L', 'Alt_L')])
        threading.Thread(target=self.receive, daemon=True).start()
        self.show()

    def send(self, line):
        try:
            if self.link:
                self.link.sendall(line.encode() + b'\n')
        except OSError:
            pass

    def receive(self):
        while True:
            link = q3s_serve.find(q3s_serve.PORT + 2)
            try:
                size = q3s_serve.receive(link, 4)
                if not size:
                    raise OSError
                width, height = struct.unpack('>HH', size)
                rgb = bytearray(width * height * 3)
                self.link = link
                while True:
                    link.sendall(b'f\n')
                    changed = False
                    while True:
                        number, length = struct.unpack('>HI', q3s_serve.receive(link, 6))
                        if number == 0xffff:
                            break
                        band = pixels(zlib.decompress(q3s_serve.receive(link, length)))
                        at = number * BAND * width * 3
                        rgb[at:at + len(band)] = band
                        changed = True
                    if changed:
                        self.new = b'P6 %d %d 255\n' % (width, height) + rgb
                    time.sleep(0.05)
            except (OSError, TypeError, struct.error):   # the headset restarted
                self.link = None
                link.close()
                time.sleep(1)

    def show(self):
        if self.new:
            data, self.new = self.new, None
            self.picture = tkinter.PhotoImage(data=data).subsample(SCALE)
            self.label.configure(image=self.picture, width=self.picture.width(), height=self.picture.height())
            self.window.title('Quest 3S')
        self.window.after(50, self.show)


if __name__ == '__main__':
    Remote().window.mainloop()
