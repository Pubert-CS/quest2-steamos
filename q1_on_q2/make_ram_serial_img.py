#!/usr/bin/env python3
"""Build a RAM-ONLY diagnostic boot image (boot with `fastboot boot`, NEVER flash).

Base: verified Q1-Touch boot_a image (kernel + cmdline + ramdisk unchanged except `init` hooks and
one extra /sbin/q2gptfix_boot_a binary inside the ramdisk).

Two RAM-only additions:
1. Late in `init` (in Hook B just before switch_root, after UFS block devices have probed, with a 15x1s retry
   loop — NOT early at t=2.4s before `/sys/class/block` is populated): run `/sbin/q2gptfix_boot_a` to restore
   `boot_a` GPT priority=7 / tries=7 (only the 8-byte attributes field of boot_a's GPT entry, primary + backup,
   CRC32s updated and verified). Fixes the 'slot A retries ran out -> fastboot' loop.
2. Just before switch_root: write a systemd runtime unit + script into tmpfs `/run` (which `init`
   `mount --move`s into the new root's `/run`, so NOTHING persistent is written to /etc or /usr on disk)
   that brings up USB ACM serial (`VID_1D6B&PID_0104`, ttyGS0) with an auto root shell (`agetty -a root`)
   ~10-15s into boot so COM5 is reachable without pressing volume buttons.
"""
import hashlib
import json
import subprocess
from pathlib import Path

import package_boot_a as pba

BASE = Path(__file__).resolve().parent
SRC_IMG = BASE / 'out/boot_a_q1touch_20261225_164323/boot_steamos.img'
SRC_SHA = 'cc13f5b537c5cc8dc43208fa510855b2227cb2ee5a6d7bb3581b9af88ac4edec'
OUT_DIR = BASE / 'out/ram_q1q2_serial'

SERIAL_SH = r"""#!/bin/sh
# Runtime-only USB ACM serial shell for RAM diagnostic boot. Lives in tmpfs /run only.
M=/sys/devices/platform/soc/a600000.ssusb/mode
mountpoint -q /sys/kernel/config || mount -t configfs none /sys/kernel/config
G=/sys/kernel/config/usb_gadget/q1q2ser
if [ ! -d "$G" ]; then
  mkdir -p "$G"
  cd "$G" || exit 1
  echo 0x1d6b > idVendor; echo 0x0104 > idProduct; echo 0x0200 > bcdUSB
  echo 0xEF > bDeviceClass; echo 0x02 > bDeviceSubClass; echo 0x01 > bDeviceProtocol
  mkdir -p strings/0x409 configs/c.1/strings/0x409 functions/acm.usb0
  echo q2-steamos > strings/0x409/serialnumber
  echo "Quest 2 SteamOS" > strings/0x409/product
  echo "q2port" > strings/0x409/manufacturer
  echo "shell" > configs/c.1/strings/0x409/configuration
  echo 500 > configs/c.1/MaxPower
  ln -s functions/acm.usb0 configs/c.1/ 2>/dev/null || true
fi
echo peripheral > "$M" 2>/dev/null || true
sleep 2
UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
for og in /sys/kernel/config/usb_gadget/*; do
  [ "$og" = "$G" ] && continue
  [ -d "$og" ] || continue
  if [ -n "$(cat "$og/UDC" 2>/dev/null)" ]; then
    echo "" > "$og/UDC" 2>/dev/null || true
  fi
done
for try in 1 2 3; do
  echo "$UDC" > "$G/UDC" 2>/dev/null && break
  sleep 1
done
echo "q1q2-serial: bound UDC=$UDC (ttyGS0 root shell)" > /dev/kmsg 2>/dev/null || true
while true; do
  if [ -c /dev/ttyGS0 ]; then
    setsid agetty -a root -L 115200 ttyGS0 xterm-256color >/dev/null 2>&1 || true
  fi
  sleep 2
done
"""


def main():
    raw = SRC_IMG.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SRC_SHA, 'base Q1-Touch boot_a image sha mismatch'
    fix_bin = (BASE / 'build/q2gptfix_boot_a').read_bytes()

    kernel, tail, rd_raw, ps = pba.unpack_boot(raw)
    ents, _ = pba.cpio_entries(rd_raw)
    old_map = {e['name']: e for e in ents}
    assert 'sbin' in old_map or 'sbin/' in old_map, 'sbin dir missing in ramdisk'
    assert 'sbin/q2gptfix_boot_a' not in old_map
    init_old = next(e['payload'] for e in ents if e['name'] == 'init').decode('utf-8')

    # No early GPT hook: at t~2.4s internal UFS `/sys/class/block` is not enumerated yet (observed rc=2).
    anchor_a = 'log() { echo "q2-init: $*" > /dev/kmsg 2>/dev/null; echo "q2-init: $*"; }\n'
    assert init_old.count(anchor_a) == 1
    init_s = init_old

    # Hook B: before switching root -> runtime units in /run (tmpfs, moved to newroot's /run) + late GPT fix
    anchor_b = 'log "switching root (mode=$ROOTMODE); init=$INIT"'
    assert init_s.count(anchor_b) == 1
    hook_b_serial = (
        '# q1q2 RAM-only runtime serial unit (written to tmpfs /run only; zero /etc or /usr writes):\n'
        'mkdir -p /run/systemd/system/multi-user.target.wants\n'
        "cat > /run/q1q2_serial.sh <<'Q1Q2SER_EOF'\n" + SERIAL_SH + "Q1Q2SER_EOF\n"
        'chmod 755 /run/q1q2_serial.sh\n'
        "cat > /run/systemd/system/q1q2-serial.service <<'Q1Q2UNIT_EOF'\n"
        '[Unit]\n'
        'Description=Q1Q2 RAM boot serial shell (tmpfs runtime unit only)\n'
        'After=local-fs.target\n\n'
        '[Service]\n'
        'Type=simple\n'
        'ExecStart=/bin/sh /run/q1q2_serial.sh\n'
        'Restart=always\n'
        'RestartSec=3\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q1Q2UNIT_EOF\n'
        'ln -sf ../q1q2-serial.service /run/systemd/system/multi-user.target.wants/q1q2-serial.service\n'
    )
    hook_b_gpt = (
        '# q1q2 RAM-only late boot_a GPT attr restore (after UFS probe, before switch_root; attr field only):\n'
        'if [ -x /sbin/q2gptfix_boot_a ]; then\n'
        '  for _gq in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do\n'
        '    /sbin/q2gptfix_boot_a > /tmp/q2gptfix_boot.log 2>&1\n'
        '    _grc=$?\n'
        '    [ "$_grc" = 0 ] && break\n'
        '    sleep 1\n'
        '  done\n'
        '  cat /tmp/q2gptfix_boot.log > /dev/kmsg 2>/dev/null || true\n'
        '  log "q1q2 late gptfix rc=${_grc:-na}: $(tail -n 1 /tmp/q2gptfix_boot.log 2>/dev/null)"\n'
        'fi\n'
    )
    hook_b = hook_b_serial + hook_b_gpt + anchor_b
    init_new_s = init_s.replace(anchor_b, hook_b, 1)
    assert '\r' not in init_new_s
    init_new = init_new_s.encode('utf-8')

    new_img = pba.repack_boot(raw, init_new, {}, {'sbin/q2gptfix_boot_a': (fix_bin, 0o100755)})

    # Verify kernel & cmdline & untouched entries byte-identical
    k2, t2, rd2, ps2 = pba.unpack_boot(new_img)
    assert k2 == kernel and t2 == tail and new_img[:16] == raw[:16] and new_img[20:576] == raw[20:576]
    ents2, _ = pba.cpio_entries(rd2)
    m2 = {e['name']: e for e in ents2}
    assert len(m2) == len(old_map) + 1
    assert m2['sbin/q2gptfix_boot_a']['payload'] == fix_bin
    assert m2['init']['payload'] == init_new
    for name, e in old_map.items():
        if name == 'init':
            continue
        assert m2[name]['raw'] == e['raw'], f'entry changed: {name}'

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    img_path = OUT_DIR / 'q1q2_serial_RAM_ONLY.img'
    img_path.write_bytes(new_img)
    sha = hashlib.sha256(new_img).hexdigest()
    mf = {
        'warning': 'RAM ONLY - boot with fastboot boot, NEVER flash this image',
        'base_image_sha256': SRC_SHA,
        'image_sha256': sha,
        'size': len(new_img),
        'gptfix_sha256': hashlib.sha256(fix_bin).hexdigest(),
        'persistent_changes_to_head_disk': 'only boot_a GPT attribute field (prio=7,tries=7) via verified GPT CRC update; misc untouched',
    }
    (OUT_DIR / 'BUILD_INFO.json').write_text(json.dumps(mf, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('BUILT RAM-ONLY serial+gptfix image:', img_path)
    print('  sha256:', sha, 'size:', len(new_img), 'bytes (', round(len(new_img) / 1048576, 2), 'MiB )')
    # syntax check of init and serial script
    bash = r'C:\Program Files\Git\bin\bash.exe'
    (OUT_DIR / 'init').write_bytes(init_new)
    (OUT_DIR / 'q1q2_serial.sh').write_bytes(SERIAL_SH.replace('\n', '\n').encode('utf-8'))
    for sh in ('init', 'q1q2_serial.sh'):
        r = subprocess.run([bash, '-n', sh], cwd=str(OUT_DIR), capture_output=True, text=True)
        assert r.returncode == 0, f'bash -n failed for {sh}: {r.stderr}'
    print('  bash -n OK on both scripts')


if __name__ == '__main__':
    main()
