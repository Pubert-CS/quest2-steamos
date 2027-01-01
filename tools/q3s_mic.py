#!/usr/bin/env python3
"""Makes this PC's microphone the microphone of the SteamOS that runs on a Quest 3S, for as long as this program runs.

    q3s_mic.py            Windows' standard microphone
    q3s_mic.py <file>     raw sound from a file instead (48 kHz, one channel, 16 bit), for tests

Goes over the headset's USB cable (tools/q3s_serve.py has to be running; quest3s/mic.py is the other end). Nothing is saved.
The headset's own microphones are locked by Meta's TrustZone program (docs/Quest3S-Drivers.md).
"""
import ctypes
import sys
import time

import q3s_serve

RATE, PART = 48000, 960   # 10 ms in bytes


def file(name):
    """A file at the speed of a microphone."""
    with open(name, 'rb') as f:
        begin, n = time.monotonic(), 0
        while data := f.read(PART):
            yield data
            n += 1
            time.sleep(max(0, begin + n * .01 - time.monotonic()))


class Header(ctypes.Structure):   # WAVEHDR
    _fields_ = [('data', ctypes.c_void_p), ('length', ctypes.c_uint32), ('recorded', ctypes.c_uint32), ('user', ctypes.c_size_t),
                ('flags', ctypes.c_uint32), ('loops', ctypes.c_uint32), ('next', ctypes.c_void_p), ('reserved', ctypes.c_size_t)]


def microphone():
    """Windows' own recording functions, with 8 buffers of 10 ms in a circle."""
    wave, handle, size = ctypes.WinDLL('winmm'), ctypes.c_void_p(), ctypes.sizeof(Header)
    sound = (ctypes.c_uint16 * 9)(1, 1, RATE & 0xffff, RATE >> 16, 2 * RATE & 0xffff, 2 * RATE >> 16, 2, 16, 0)   # WAVEFORMATEX
    bad = wave.waveInOpen(ctypes.byref(handle), ctypes.c_uint(-1), ctypes.byref(sound), None, None, 0)
    if bad:
        sys.exit(f'Windows gives no microphone (error {bad}): is one connected, and allowed for desktop apps in the privacy settings?')
    memory = [ctypes.create_string_buffer(PART) for _ in range(8)]
    heads = [Header(ctypes.addressof(m), PART) for m in memory]
    try:
        for h in heads:
            wave.waveInPrepareHeader(handle, ctypes.byref(h), size)
            wave.waveInAddBuffer(handle, ctypes.byref(h), size)
        wave.waveInStart(handle)
        while True:
            for m, h in zip(memory, heads):
                while not h.flags & 1:   # WHDR_DONE
                    time.sleep(.002)
                yield m.raw[:h.recorded]
                wave.waveInAddBuffer(handle, ctypes.byref(h), size)
    finally:
        wave.waveInReset(handle)
        for h in heads:
            wave.waveInUnprepareHeader(handle, ctypes.byref(h), size)
        wave.waveInClose(handle)


def main():
    link = q3s_serve.find(q3s_serve.PORT + 4, 20)
    if not link:
        sys.exit('no Quest 3S with SteamOS on the cable')
    print('The headset hears the microphone of this PC now. Ctrl+C ends it.', flush=True)
    try:
        for data in file(sys.argv[1]) if len(sys.argv) > 1 else microphone():
            link.sendall(data)
    except KeyboardInterrupt:
        pass
    except OSError:
        sys.exit('the headset is gone')


if __name__ == '__main__':
    main()
