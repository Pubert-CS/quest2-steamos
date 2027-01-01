#!/usr/bin/python3
"""/opt/q3s/mic (q3s-mic.service): sound that tools/q3s_mic.py sends from the PC becomes SteamOS's microphone "q3s_mic".

On the USB cable only. 48 kHz, one channel, 16 bit. What no program reads is thrown away, so nothing is heard late.
"""
import fcntl
import os
import socket

PIPE = '/run/q3s-mic'   # PipeWire's module-pipe-source has the other end (steamos-root.sh)


def pour(link, pipe):
    """Until the PC stops. Half a sample is kept for the next turn, or all that follows would be noise."""
    left = b''
    while data := link.recv(1920):
        data = left + data
        even = len(data) & ~1
        try:
            done = os.write(pipe, data[:even])   # the pipe takes up to 4096 bytes whole or not at all
            assert not done & 1
        except BlockingIOError:   # nobody listens
            pass
        left = data[even:]


def main():
    pipe = os.open(PIPE, os.O_RDWR | os.O_NONBLOCK)
    fcntl.fcntl(pipe, 1031, 8192)   # F_SETPIPE_SZ: 85 ms at most
    door = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    door.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'usb0')
    door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    door.bind(('::', 10813))
    door.listen(1)
    while True:
        link, _ = door.accept()
        link.settimeout(5)   # the PC sends without a break
        with link:
            try:
                pour(link, pipe)
            except OSError:
                pass


if __name__ == '__main__':
    main()
