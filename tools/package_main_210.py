#!/usr/bin/env python3
"""Main-driver boot image for headsets on firmware 2.10: the release's final_prod_210_v14_7fbdc74f_boot_steamos.img with this
repository's init and SteamVR driver.  Kernel, tracker scripts (v14) and everything else stay byte for byte.  Never flashes.

    python tools/package_main_210.py final_prod_210_v14_7fbdc74f_boot_steamos.img out/boot_steamos.img
"""
import hashlib, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'q1_on_q2'))
import package_boot_a_power as p

src, out = Path(sys.argv[1]), Path(sys.argv[2])
if hashlib.sha256(src.read_bytes()).hexdigest() != '7fbdc74f9939c635e468a99c2a04646a5c1ec5af28d7320bbe6a10638d8ad938':
    sys.exit('not the release image final_prod_210_v14_7fbdc74f_boot_steamos.img')
out.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as t:
    init = Path(t) / 'init'
    init.write_bytes(p.merge_main_init(p.pba.PROD_INIT.read_bytes()).encode())
    sys.exit(subprocess.run([sys.executable, ROOT / 'tools/repack_init.py', '--in', src, '--init', init, '--out', out,
                             '--put', f"usr/share/q2vr/driver_q2hmd.so={ROOT / 'image/prebuilt/driver_q2hmd.so'}"]).returncode)
