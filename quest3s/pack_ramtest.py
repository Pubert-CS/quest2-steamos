#!/usr/bin/env python3
"""Make the Quest 3S RAM test image: 3S kernel + this port's Alpine ramdisk + quest3s/init-ramtest.

usage: pack_ramtest.py --stock boot.img --base boot_steamos_desk204_phaseb4_caps_mmu.img --out boot_q3s_ramtest.img
                       [--kernel Image --modules q3smodules.tar.gz]

For `fastboot boot` only, never flash it. The drivers come from the vendor_boot partition on the headset, so
--stock has to be the boot image of the firmware that is installed. With --kernel and --modules (both from one run of
build-quest3s-kernel.yml) our own kernel and drivers take the place of the stock ones.
"""
import argparse, gzip, os, re, struct, tarfile, zlib

PAGE = 4096
up = lambda n: (n + PAGE - 1) // PAGE * PAGE


def newc(name, data, mode, ino):
    nm = name.encode() + b"\0"
    out = b"070701" + b"".join(b"%08X" % v for v in (ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0)) + nm
    out += b"\0" * (-len(out) % 4) + data
    return out + b"\0" * (-len(data) % 4)


def alpine(base):
    """The first archive of the Quest 2 base image's ramdisk (the ones after it are Quest 2 tools)."""
    assert base[:8] == b"ANDROID!" and struct.unpack_from("<I", base, 40)[0] == 2, "--base: not the Quest 2 base image"
    ksz, rsz = struct.unpack_from("<I", base, 8)[0], struct.unpack_from("<I", base, 16)[0]
    rd = base[PAGE + up(ksz):][:rsz]
    z = zlib.decompressobj(31)
    assert z.decompress(rd)[:6] == b"070701", "--base: ramdisk is not a cpio archive"
    return rd[:len(rd) - len(z.unused_data)]


def built(image, modules):
    """Our kernel and its drivers as [(file name, data)]; they have to be from the same build."""
    kernel = open(image, "rb").read()
    with tarfile.open(modules) as t:
        ko = [(os.path.basename(m.name), t.extractfile(m).read()) for m in t if m.isfile() and m.name.endswith(".ko")]
    ver = re.search(rb"Linux version (\d\S+)", kernel).group(1)
    odd = [n for n, d in ko if b"vermagic=" + ver + b" " not in d]
    assert ko and not odd, f"--modules: not built for {ver.decode()}: {odd[:5]}"
    return kernel, ko


def pack(stock, base, init, kernel=None, drivers=()):
    assert stock[:8] == b"ANDROID!" and struct.unpack_from("<I", stock, 40)[0] == 4, "--stock: not a header v4 boot image"
    ksz = struct.unpack_from("<I", stock, 8)[0]
    kernel = kernel or stock[PAGE:PAGE + ksz]
    assert kernel[56:60] == b"ARMd", "no arm64 kernel in it"
    # The bootloader puts this right behind vendor_boot's LZ4 ramdisk, and the kernel reads on into it as if it were the
    # next LZ4 block. A zero length ends that stream; the kernel then skips the zeros and finds the gzip archives.
    # Files with the same name replace the ones from vendor_boot, so our drivers go where the stock ones are.
    files = newc("init", init, 0o100755, 0x7001)
    files += b"".join(newc("lib/modules/" + n, d, 0o100644, 0x7002 + i) for i, (n, d) in enumerate(drivers))
    rd = b"\0" * 4 + alpine(base) + gzip.compress(files + newc("TRAILER!!!", b"", 0, 0), 9, mtime=0)
    hdr = bytearray(stock[:PAGE])
    struct.pack_into("<II", hdr, 8, len(kernel), len(rd))
    cmd = b"panic=10 loglevel=7"
    hdr[44:44 + 1536] = cmd.ljust(1536, b"\0")
    struct.pack_into("<I", hdr, 1580, 0)   # no boot signature
    return bytes(hdr) + kernel.ljust(up(len(kernel)), b"\0") + rd.ljust(up(len(rd)), b"\0")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stock", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--kernel")
    ap.add_argument("--modules")
    a = ap.parse_args()
    if bool(a.kernel) != bool(a.modules):
        ap.error("--kernel and --modules go together")
    init = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "init-ramtest"), "rb").read().replace(b"\r\n", b"\n")
    img = pack(open(a.stock, "rb").read(), open(a.base, "rb").read(), init,
               *(built(a.kernel, a.modules) if a.kernel else ()))
    with open(a.out, "wb") as f:
        f.write(img)
    print(f"{a.out}: {len(img)} bytes - RAM only: fastboot boot {a.out}")
