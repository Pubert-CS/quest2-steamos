#!/usr/bin/env python3
"""Main-driver boot image for headsets on firmware 2.10: the release's final_prod_210_v14_7fbdc74f_boot_steamos.img with this
repository's init, SteamVR driver and matching display layer.  Kernel, v14 tracker scripts and everything else stay byte for byte.
Never flashes.

Do NOT put image/src/island/ scripts or q2islandhost into a 2.10 v14 image: those images use the tracker scripts in
island_fix_2_10_rev2/v14/ (see docs/BUILDING.md and CHANGES.md).  The image/src/island/ tracking scripts belong with
image/build.sh builds; here only init, driver_q2hmd.so and libq2vrdisplay.so are replaced, and the v14 tracker files are
verified unchanged after packing.

    python tools/package_main_210.py final_prod_210_v14_7fbdc74f_boot_steamos.img out/boot_steamos.img
"""
import hashlib, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'q1_on_q2'))
import package_boot_a_power as p

BASE_SHA = '7fbdc74f9939c635e468a99c2a04646a5c1ec5af28d7320bbe6a10638d8ad938'
ISLAND_UNTOUCHED = (
    'usr/share/q2vr/island/q2island.sh',
    'usr/share/q2vr/island/q2island-inner.sh',
    'usr/share/q2vr/island/q2islandhost',
)


def ramdisk_files(img):
    _, _, rd_raw, _ = p.pba.unpack_boot(img)
    ents, _ = p.pba.cpio_entries(rd_raw)
    return {e['name']: e['payload'] for e in ents}


src, out = Path(sys.argv[1]), Path(sys.argv[2])
src_bytes = src.read_bytes()
if hashlib.sha256(src_bytes).hexdigest() != BASE_SHA:
    sys.exit('not the release image final_prod_210_v14_7fbdc74f_boot_steamos.img')
out.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as t:
    init = Path(t) / 'init'
    init_bytes = p.merge_main_init(p.pba.PROD_INIT.read_bytes()).encode()
    init.write_bytes(init_bytes)
    subprocess.run([
        sys.executable, str(ROOT / 'tools/repack_init.py'),
        '--in', str(src), '--init', str(init), '--out', str(out),
        '--put', f"usr/share/q2vr/driver_q2hmd.so={ROOT / 'image/prebuilt/driver_q2hmd.so'}",
        '--put', f"usr/share/q2vr/libq2vrdisplay.so={ROOT / 'image/prebuilt/libq2vrdisplay.so'}",
    ], check=True)

# Offline verification: init, driver and display layer replaced; kernel and v14 tracker scripts/host untouched.
old_img = src_bytes
new_img = out.read_bytes()
k_old, _, _, _ = p.pba.unpack_boot(old_img)
k_new, _, _, _ = p.pba.unpack_boot(new_img)
assert k_new == k_old, 'kernel changed'
old_rd, new_rd = ramdisk_files(old_img), ramdisk_files(new_img)
assert new_rd['init'] == init_bytes, 'init not the merged init'
assert new_rd['usr/share/q2vr/driver_q2hmd.so'] == (ROOT / 'image/prebuilt/driver_q2hmd.so').read_bytes(), 'driver mismatch'
assert new_rd['usr/share/q2vr/libq2vrdisplay.so'] == (ROOT / 'image/prebuilt/libq2vrdisplay.so').read_bytes(), 'layer mismatch'
for name in ISLAND_UNTOUCHED:
    assert new_rd[name] == old_rd[name], f'v14 tracker file changed (must stay byte-for-byte): {name}'
print(f'VERIFIED main 210 image: init + driver + layer updated, kernel + v14 tracker scripts/host unchanged ({len(new_img)} bytes)')
