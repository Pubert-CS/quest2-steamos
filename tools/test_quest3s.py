#!/usr/bin/env python3
"""Quest 3S RAM test image: the packer writes a boot image that reads back right, and the driver loop in
quest3s/init-ramtest loads a list that is out of order and stops when a driver can't load.
usage: test_quest3s.py [modules.load modules.dep]   (with files of a firmware: also runs the loop on the real list)"""
import gzip, os, struct, subprocess, sys, tempfile, zlib

R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(R, "quest3s"))
import pack_ramtest as p

INIT = open(os.path.join(R, "quest3s", "init-ramtest"), encoding="utf-8").read()


def test_pack():
    kernel = b"\0" * 56 + b"ARMd" + os.urandom(5000)
    stock = bytearray(4096); stock[:8] = b"ANDROID!"
    struct.pack_into("<II", stock, 8, len(kernel), 777); struct.pack_into("<I", stock, 40, 4)
    first = gzip.compress(p.newc("bin/x", b"abc", 0o100755, 1) + p.newc("TRAILER!!!", b"", 0, 0), mtime=0)
    rd = first + gzip.compress(b"quest 2 tools")
    base = bytearray(4096); base[:8] = b"ANDROID!"
    struct.pack_into("<I", base, 8, 10); struct.pack_into("<I", base, 16, len(rd)); struct.pack_into("<I", base, 40, 2)
    img = p.pack(bytes(stock) + kernel.ljust(p.up(len(kernel)), b"\0"), bytes(base) + b"k".ljust(4096, b"\0") + rd, b"#!/bin/sh\n")
    ksz, rsz = struct.unpack_from("<II", img, 8)
    assert img[4096:4096 + ksz] == kernel
    r = img[4096 + p.up(ksz):][:rsz]
    assert r.startswith(first) and b"quest 2 tools" not in gzip.decompress(r)
    ours = zlib.decompress(r[len(first):], 31)
    assert ours[:6] == b"070701" and b"init\0" in ours and b"#!/bin/sh\n" in ours and b"TRAILER!!!" in ours


def load(order, deps):
    """Run the loop with a fake insmod that refuses a driver until everything it needs is loaded."""
    loop = INIT[INIT.index("cd /lib/modules;"):INIT.index('cd /; L "')].replace("cd /lib/modules;", "")
    with tempfile.TemporaryDirectory() as d:
        open(d + "/modules.load.recovery", "w", newline="\n").write("\n".join(order) + "\n")
        open(d + "/deps", "w", newline="\n").write("".join(f"{m}:{' '.join(x)}\n" for m, x in deps.items()))
        fake = 'insmod() { for x in $(sed -n "s/^$1://p" deps); do case " $ok " in *" $x "*) ;; *) return 1;; esac; done; ok="$ok $1"; }\nok=""\n'
        r = subprocess.run(["sh", "-c", fake + loop + 'echo "$ok"; echo "$left"'], cwd=d, capture_output=True, text=True, timeout=100)
        assert r.returncode == 0, r.stderr
        ok, left = r.stdout.split("\n")[:2]
        return ok.split(), left.split()


def test_loop():
    ok, left = load(["c.ko", "b.ko", "x.ko", "a.ko"], {"a.ko": [], "b.ko": ["a.ko"], "c.ko": ["b.ko"], "x.ko": ["gone.ko"]})
    assert ok == ["a.ko", "b.ko", "c.ko"] and left == ["x.ko"], (ok, left)
    assert load(["a.ko"], {"a.ko": []}) == (["a.ko"], [])


test_pack(); test_loop()
if len(sys.argv) > 2:
    order = open(sys.argv[1]).read().split()
    deps = {l.split(":")[0].split("/")[-1]: [x.split("/")[-1] for x in l.split(":")[1].split()] for l in open(sys.argv[2]) if ":" in l}
    ok, left = load(order, {m: deps[m] for m in order})
    print(f"firmware list: {len(ok)} of {len(order)} load, left: {left}")
    assert not left
print("quest3s: ok")
