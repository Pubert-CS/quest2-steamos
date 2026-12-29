#!/usr/bin/env python3
"""Main-driver boot image for headsets on firmware 2.10: the release's final_prod_210_v14_7fbdc74f_boot_steamos.img with this
repository's init, SteamVR driver, matching display layer and pose reader (q2metapose), GPU driver (/opt/q2gpu), plus the charging screen (q2charge) and the boot_a slot repair: "fastboot flash boot_a" clears the
slot's priority, and without the repair the headset can end up in fastboot.  Never flashes.

Everything else stays byte for byte, checked after packing: the kernel, and the v14 tracker scripts and q2islandhost
(island_fix_2_10_rev2/v14/).  Do NOT put the image/src/island/ scripts or
q2islandhost into a 2.10 image; they belong to image/build.sh builds
(docs/BUILDING.md).

    python tools/package_main_210.py final_prod_210_v14_7fbdc74f_boot_steamos.img out/boot_steamos.img

Writes BUILD_MANIFEST.json next to the image (q1_on_q2/flash_boot_a.py wants it).
"""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'q1_on_q2'))
import package_boot_a_power as p
import q2apps_bundle
pba = p.pba

src, out = Path(sys.argv[1]), Path(sys.argv[2])
raw = src.read_bytes()
if p.sha(raw) != '7fbdc74f9939c635e468a99c2a04646a5c1ec5af28d7320bbe6a10638d8ad938':
    sys.exit('not the release image final_prod_210_v14_7fbdc74f_boot_steamos.img')
prod, gptfix = pba.PROD_INIT.read_bytes(), pba.GPTFIX_BIN.read_bytes()
assert p.sha(prod) == json.loads(pba.PROD_MANIFEST.read_text())['source_init_sha256'] and p.sha(gptfix) == pba.GPTFIX_SHA

init = pba.patch_gpt_init(p.merge_main_init(prod)).encode()
puts = {'usr/share/q2vr/' + n: (ROOT / 'image/prebuilt' / n).read_bytes() for n in ('driver_q2hmd.so', 'libq2vrdisplay.so', 'island/q2metapose')}
puts['usr/share/q2gpu.tar.gz'] = (ROOT / 'image/prebuilt/q2gpu.tar.gz').read_bytes()   # desk-439: the GPU driver with patches/turnip-q2-syncmerge.py
puts['usr/share/q2gpu-android.tar.gz'] = (ROOT / 'image/prebuilt/q2gpu-android.tar.gz').read_bytes()   # with tools/fix_android_gbm.py
puts['usr/share/q2vr/island/q2logd.py'] = (ROOT / 'image/src/island/q2logd.py').read_bytes()   # desk-450: receives the tracker's log lines, not part of v14
adds = {p.NTSYNC: ((ROOT / 'image/prebuilt' / Path(p.NTSYNC).name).read_bytes(), 0o100644),   # desk-451: thread waits of Windows games in the kernel
        **q2apps_bundle.adds(),   # desk-455: Quest-style menu, vibration, q2update, boot logo
        'sbin/q2gptfix_boot_a': (gptfix, 0o100755), 'usr/bin/q2charge': ((ROOT / 'image/prebuilt/q2charge').read_bytes(), 0o100755),
        'usr/share/q2vr/libq2vdec.so': ((ROOT / 'image/prebuilt/libq2vdec.so').read_bytes(), 0o100755),   # desk-441: PC VR
        **{'usr/share/q2vr/' + n: ((ROOT / 'image/src/pcvr' / n).read_bytes(), 0o100644) for n in ('q2pcvr_se2.spv', 'q2pcvr_layered.spv')}}
img = pba.repack_boot(raw, init, puts, adds)
(k0, t0, rd0, _), (k1, t1, rd1, _) = pba.unpack_boot(raw), pba.unpack_boot(img)
assert k0 == k1 and t0 == t1
print('ntsync.ko: %d kernel functions match' % p.check_module.check(k1, adds[p.NTSYNC][0]))
pba.verify_cpio_integrity(rd0, rd1, init, puts, adds)   # every file not in puts/adds is unchanged

out.parent.mkdir(parents=True, exist_ok=True)
out.write_bytes(img)
(out.parent / 'BUILD_MANIFEST.json').write_text(json.dumps({
    'purpose': 'main driver, firmware 2.10 - BOOT_A ONLY', 'base_sha256': p.sha(raw), 'boot_img_sha256': p.sha(img), 'boot_img_size': len(img),
    'kernel_sha256': p.sha(k1), 'init_sha256': p.sha(init), 'source_init_sha256': p.sha(prod), 'gptfix_sha256': pba.GPTFIX_SHA,
    'puts_sha256': {n: p.sha(b) for n, b in puts.items()}, 'flash_target_partition_only': 'boot_a'}, indent=2) + '\n', newline='\n')
print(f'wrote {out}: {len(img)} bytes, sha256 {p.sha(img)}')
