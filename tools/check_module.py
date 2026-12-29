#!/usr/bin/env python3
"""Does this kernel accept this module?  Compares the release and the version (CRC) of every kernel function the module uses with the
kernel itself; the packers do this, because a module that doesn't fit is only refused on the headset.

    python tools/check_module.py boot_steamos.img image/prebuilt/ntsync-RELEASE.ko
"""
import re, struct, sys, zlib


def check(kernel, ko):
    """kernel: the raw arm64 Image (or gzip).  Returns the number of functions checked, or raises ValueError."""
    if kernel[:2] == b'\x1f\x8b': kernel = zlib.decompressobj(31).decompress(kernel)
    release = re.search(rb'Linux version (\S+)', kernel).group(1)
    wanted = re.search(rb'vermagic=(\S+)', ko).group(1)
    if release != wanted: raise ValueError('module for %s, kernel is %s' % (wanted.decode(), release.decode()))
    uses, i = {}, ko.index(b'module_layout\0') - 8      # __versions: 8 bytes CRC, 56 bytes name; module_layout comes first
    while re.match(rb'[A-Za-z_]\w*\0', ko[i + 8:i + 64]):
        uses[ko[i + 8:i + 64].split(b'\0')[0]] = struct.unpack_from('<Q', ko, i)[0]; i += 64

    def name(entry):       # __ksymtab: two 32-bit distances, each from its own place: to the function, to its name
        at = entry + 4 + struct.unpack_from('<i', kernel, entry + 4)[0]
        m = re.compile(rb'[A-Za-z_]\w*(?=\0)').match(kernel, at) if 0 < at < len(kernel) else None
        return m and m.group()
    for m in re.finditer(rb'(?<=\0)module_layout\0', kernel):
        text = m.start()
        entry = next((e for e in range((max(12, text - (4 << 20)) + 3) & ~3, min(len(kernel) - 16, text + (4 << 20)), 4)
                      if struct.unpack_from('<i', kernel, e)[0] == text - e and name(e - 12) and name(e + 4)), 0)
        if entry: break
    else: raise ValueError('list of exported functions not found in the kernel')
    first = last = entry - 4
    while name(first - 8): first -= 8
    while name(last): last += 8
    place = {name(e): last + (e - first) // 2 for e in range(first, last, 8)}      # their CRCs, 32 bit each, come right after
    bad = [n.decode() for n, crc in uses.items() if n not in place or struct.unpack_from('<I', kernel, place[n])[0] != crc & 0xffffffff]
    if bad or len(uses) < 2: raise ValueError('other versions in this kernel: ' + ', '.join(bad))
    return len(uses)


def kernel_of(image):
    return image[4096:4096 + struct.unpack_from('<I', image, 8)[0]] if image[:8] == b'ANDROID!' else image


if __name__ == '__main__':
    try: print('ok: %d functions match' % check(kernel_of(open(sys.argv[1], 'rb').read()), open(sys.argv[2], 'rb').read()))
    except ValueError as e: sys.exit('%s: %s' % (sys.argv[2], e))
