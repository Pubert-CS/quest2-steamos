#!/usr/bin/env python3
"""Make GBM in the Quest 2's prebuilt Android Mesa work (q2gpu-android.tar.gz or a bare dri_gbm.so).

gbm_dri.c starts "zink" through kopper, but Mesa's Android build compiles kopper as a stub that always returns NULL, so
gbm_create_device failed and no Android window in Lepton could get a buffer.  Zink works through the DRI3 path.
Same change as build-q2gpu-android.yml makes in the source, for the driver that is already built:
both "mov w3, #1" (DRI_SCREEN_KOPPER) before driCreateNewScreen3 become "mov w3, wzr" (DRI_SCREEN_DRI3).
"""
import gzip
import io
import struct
import sys
import tarfile

OLD, NEW = struct.pack('<I', 0x52800023), struct.pack('<I', 0x2A1F03E3)
FIRST, GAP = 0xAA28, 0xAC      # .text address of the first one, distance to the second
MEMBER = './vendor/lib64/gbm/dri_gbm.so'


def text_offset(data, address):
    phoff, = struct.unpack_from('<Q', data, 32)
    size, count = struct.unpack_from('<HH', data, 54)
    for i in range(count):
        kind, _, offset, vaddr, _, filesz = struct.unpack_from('<IIQQQQ', data, phoff + i * size)
        if kind == 1 and vaddr <= address < vaddr + filesz:
            return offset + address - vaddr
    raise ValueError('address is in no segment')


def fix(data):
    if data[:4] != b'\x7fELF':
        raise ValueError('not an ELF file')
    start = text_offset(data, FIRST)
    found = {data[p:p + 4] for p in (start, start + GAP)}
    if found == {NEW}:
        return data
    if found != {OLD}:
        raise ValueError('unknown dri_gbm.so build, nothing changed')
    out = bytearray(data)
    for p in (start, start + GAP):
        out[p:p + 4] = NEW
    return bytes(out)


def fix_tar(raw):
    out, seen = io.BytesIO(), False
    with tarfile.open(fileobj=io.BytesIO(raw)) as src, tarfile.open(fileobj=out, mode='w', format=tarfile.GNU_FORMAT) as dst:
        for member in src:
            data = src.extractfile(member).read() if member.isfile() else None
            if member.name == MEMBER:
                data, seen = fix(data), True
            dst.addfile(member, io.BytesIO(data) if data is not None else None)
    if not seen:
        raise ValueError(MEMBER + ' missing')
    return gzip.compress(out.getvalue(), 9, mtime=0)


if __name__ == '__main__':
    path = sys.argv[1]
    raw = open(path, 'rb').read()
    done = fix_tar(raw) if raw[:2] == b'\x1f\x8b' else fix(raw)
    if len(sys.argv) > 2 or done != raw:
        open(sys.argv[2] if len(sys.argv) > 2 else path, 'wb').write(done)
    print('ok')
