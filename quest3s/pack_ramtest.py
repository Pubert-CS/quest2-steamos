#!/usr/bin/env python3
"""Make the Quest 3S RAM test image: 3S kernel + this port's Alpine ramdisk + quest3s/init-ramtest.

usage: pack_ramtest.py --stock boot.img --base boot_steamos_desk204_phaseb4_caps_mmu.img --out boot_q3s_ramtest.img
                       [--kernel Image --modules q3smodules.tar.gz] [--firmware <vendor/firmware>] [--add files.tar.gz]...
                       [--steamos q3nbd --base boot_steamos_usb.img]

For `fastboot boot` only, never flash it. The drivers come from the vendor_boot partition on the headset, so
--stock has to be the boot image of the firmware that is installed. With --kernel and --modules (both from one run of
build-quest3s-kernel.yml) our own kernel and drivers take the place of the stock ones.
--steamos makes the image that starts SteamOS from the PC (tools/q3s_serve.py). It takes the compiled quest3s/q3nbd.c, and
--base is then the port's USB image, whose whole ramdisk is used.
--firmware adds the GPU's files from the stock vendor partition, --add unpacks an archive (q3sgputest.tar.gz) over the root.
"""
import argparse, glob, gzip, os, re, struct, tarfile, zlib

PAGE = 4096
up = lambda n: (n + PAGE - 1) // PAGE * PAGE


def newc(name, data, mode, ino):
    nm = name.encode() + b"\0"
    out = b"070701" + b"".join(b"%08X" % v for v in (ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0)) + nm
    out += b"\0" * (-len(out) % 4) + data
    return out + b"\0" * (-len(data) % 4)


def alpine(base, whole=False):
    """The first archive of the Quest 2 base image's ramdisk (the ones after it are Quest 2 tools), or all of them."""
    assert base[:8] == b"ANDROID!" and struct.unpack_from("<I", base, 40)[0] == 2, "--base: not the Quest 2 base image"
    ksz, rsz = struct.unpack_from("<I", base, 8)[0], struct.unpack_from("<I", base, 16)[0]
    rd = base[PAGE + up(ksz):][:rsz]
    z = zlib.decompressobj(31)
    assert z.decompress(rd)[:6] == b"070701", "--base: ramdisk is not a cpio archive"
    return rd if whole else rd[:len(rd) - len(z.unused_data)]


def built(image, modules):
    """Our kernel and its drivers as [(path, data, mode)]; they have to be from the same build."""
    kernel = open(image, "rb").read()
    with tarfile.open(modules) as t:
        ko = [("lib/modules/" + os.path.basename(m.name), t.extractfile(m).read(), 0o100644) for m in t if m.isfile() and m.name.endswith(".ko")]
    ver = re.search(rb"Linux version (\d\S+)", kernel).group(1)
    odd = [n for n, d, _ in ko if b"vermagic=" + ver + b" " not in d]
    assert ko and not odd, f"--modules: not built for {ver.decode()}: {odd[:5]}"
    return kernel, ko


def gpu_firmware(d):
    fw = sorted(glob.glob(os.path.join(d, "a740v3_*")) + glob.glob(os.path.join(d, "gmu_gen70200.bin")))
    assert len(fw) >= 6, "--firmware: the Adreno 740v3 files are not there"
    return [("lib/firmware", b"", 0o40755)] + [("lib/firmware/" + os.path.basename(f), open(f, "rb").read(), 0o100644) for f in fw]


def unpacked(path):
    out = []
    with tarfile.open(path) as t:
        for m in t:
            n = os.path.normpath(m.name).replace("\\", "/")
            assert not n.startswith(("/", "..")), f"--add: {m.name}"
            if m.isdir() and n != ".":
                out.append((n, b"", 0o40755))
            elif m.issym():
                out.append((n, m.linkname.encode(), 0o120777))
            elif m.isfile() or m.islnk():
                out.append((n, t.extractfile(m).read(), 0o100000 | m.mode))
    return out


def steamos(q3nbd):
    here = os.path.dirname(os.path.abspath(__file__))
    port = os.path.join(here, "..", "image")
    text = lambda *f: open(os.path.join(*f), "rb").read().replace(b"\r\n", b"\n")
    return [("lib/modules/modules.load.late", text(here, "modules.load.late"), 0o100644), ("bin/q3nbd", open(q3nbd, "rb").read(), 0o100755), ("etc/q3s", text(here, "steamos-root.sh"), 0o100644),
            ("etc/q3s-watch", text(here, "disk-watch.sh"), 0o100755), ("etc/q3s-sound", text(here, "sound.sh"), 0o100755),
            ("etc/q3s-hardware", text(here, "hardware.sh"), 0o100755), ("etc/q3s-remote", text(here, "remote.py"), 0o100755),
            ("init.q2", text(port, "src", "init", "init"), 0o100755),
            ("usr/share/q2gpu.tar.gz", open(os.path.join(port, "prebuilt", "q2gpu.tar.gz"), "rb").read(), 0o100644)]


def pack(stock, base, init, kernel=None, extra=(), os_=False):
    assert stock[:8] == b"ANDROID!" and struct.unpack_from("<I", stock, 40)[0] == 4, "--stock: not a header v4 boot image"
    ksz = struct.unpack_from("<I", stock, 8)[0]
    kernel = kernel or stock[PAGE:PAGE + ksz]
    assert kernel[56:60] == b"ARMd", "no arm64 kernel in it"
    # The bootloader puts this right behind vendor_boot's LZ4 ramdisk, and the kernel reads on into it as if it were the
    # next LZ4 block. A zero length ends that stream; the kernel then skips the zeros and finds the gzip archives.
    # Files with the same name replace the ones from vendor_boot, so our drivers go where the stock ones are.
    files = b"".join(newc(n, d, m, 0x7001 + i) for i, (n, d, m) in enumerate([("init", init, 0o100755), *extra]))
    rd = b"\0" * 4 + alpine(base, os_) + gzip.compress(files + newc("TRAILER!!!", b"", 0, 0), 6, mtime=0)
    hdr = bytearray(stock[:PAGE])
    struct.pack_into("<II", hdr, 8, len(kernel), len(rd))
    # q2_vrauto=0: Steam does not wait 60 s for SteamVR first. q2_gpudcvs=1: the GPU picks its speed (that crashed a Quest 2)
    # q2_mon=75: the desktop is 2 x 37 degrees wide
    cmd = b"panic=10 loglevel=7" + (b" printk.devkmsg=on systemd.log_target=kmsg q2_rootdev=nbd0 q2_vrauto=0 q2_gpudcvs=1 q2_mon=75" if os_ else b"")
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
    ap.add_argument("--firmware")
    ap.add_argument("--add", action="append", default=[])
    ap.add_argument("--steamos", metavar="q3nbd")
    a = ap.parse_args()
    if bool(a.kernel) != bool(a.modules):
        ap.error("--kernel and --modules go together")
    init = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "init-ramtest"), "rb").read().replace(b"\r\n", b"\n")
    kernel, extra = built(a.kernel, a.modules) if a.kernel else (None, [])
    extra += (gpu_firmware(a.firmware) if a.firmware else []) + [f for t in a.add for f in unpacked(t)]
    extra += steamos(a.steamos) if a.steamos else []
    img = pack(open(a.stock, "rb").read(), open(a.base, "rb").read(), init, kernel, extra, bool(a.steamos))
    with open(a.out, "wb") as f:
        f.write(img)
    print(f"{a.out}: {len(img)} bytes - RAM only: fastboot boot {a.out}")
