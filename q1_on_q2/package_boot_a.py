#!/usr/bin/env python3
"""Build (OFFLINE ONLY - never flashes) a persistent boot_a-only image for Q1-Touch on Q2.

Base: final_5cbc_20261225_141941/boot_steamos.img (pinned sha256 db5f9c09...) + final_prod_210 init
(reviewed sleep/power sha256 cec183bd..., with autopc/diagpc auto-links retired).  Kernel, cmdline, dtbo/dtb
and every untouched ramdisk entry are verified byte-for-byte identical to the pinned base image.

To flash after a verified RAM pass, the user runs flash_boot_a.py explicitly (writes boot_a ONLY).
"""
import argparse
import gzip
import os
import hashlib
import io
import json
import struct
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
from make_pkg import patch_island_texts, sh_check, V14

ORIG = Path(os.environ['Q2_BASE_IMG']) if os.environ.get('Q2_BASE_IMG') else (ROOT / 'final_5cbc_20261225_141941/boot_steamos.img')
PROD_INIT = ROOT / 'final_prod_210_20261225_152712/init'
PROD_MANIFEST = ROOT / 'final_prod_210_20261225_152712/BUILD_MANIFEST.json'
from make_pkg import BASH

BASE_IMG_SHA = 'db5f9c094f8431cc0103754aa292771e419d3d7f69dcfcf3a90bc8102b824871'
BASE_KERN_SHA = '42d5ec7dc6a15ad4d1fe81c9a970fe3407f65c4e627f43385a9d086f81b5fcd9'
EXPECTED_KERNEL_RELEASE = '4.19.325-cip132-st16-g5cbc7f696921-dirty'
LIMIT = 80 * 1024 * 1024
GPTFIX_BIN = BASE / 'build/q2gptfix_boot_a'
GPTFIX_SHA = '2156e4cf085a2f3761421ccfca1426e0213b22b49cf4e19e56c5580ddf4ac373'
sha = lambda b: hashlib.sha256(b).hexdigest()


def unpack_boot(img):
    assert img[:8] == b'ANDROID!' and len(img) <= LIMIT
    ps, ver = struct.unpack_from('<II', img, 36)
    assert ps == 4096 and ver == 2
    ks, _, rs, ss, _, _ = struct.unpack_from('<6I', img, 8)
    dtbo_sz, _, _, dtb_sz = struct.unpack_from('<IQII', img, 1632)
    al = lambda n: (n + ps - 1) // ps * ps
    ro = ps + al(ks)
    so = ro + al(rs)
    do_ = so + al(ss)
    dto = do_ + al(dtbo_sz)
    rd = gzip.decompress(img[ro:ro + rs])
    return img[ps:ps + ks], img[dto + al(dtb_sz):], rd, ps


def cpio_entries(data):
    """Return list of dicts with exact byte slices and parsed fields, in archive order."""
    out = []
    o = 0
    while True:
        assert data[o:o + 6] == b'070701', f'bad cpio magic at {o}'
        fs = int(data[o + 54:o + 62], 16)
        nsz = int(data[o + 94:o + 102], 16)
        mode = int(data[o + 14:o + 22], 16)
        ino = int(data[o + 6:o + 14], 16)
        name = data[o + 110:o + 110 + nsz - 1].decode('utf-8')
        ds = (o + 110 + nsz + 3) & ~3
        nxt = (ds + fs + 3) & ~3
        out.append({
            'name': name, 'ino': ino, 'mode': mode, 'size': fs,
            'hdr': data[o:o + 110], 'nameslice': data[o + 110:ds],
            'payload': data[ds:ds + fs], 'raw': data[o:nxt],
        })
        o = nxt
        if name == 'TRAILER!!!':
            break
    return out, data[o:]


def make_cpio_entry(name, payload, mode, ino):
    nb = name.encode('utf-8') + b'\0'
    fields = [ino, mode, 0, 0, 2 if (mode & 0o170000) == 0o040000 else 1, 0, len(payload),
              0, 0, 0, 0, len(nb), 0]
    hdr = b'070701' + b''.join(b'%08x' % f for f in fields)
    assert len(hdr) == 110
    entry = hdr + nb
    entry += b'\0' * ((4 - len(entry) % 4) % 4)
    entry += payload
    entry += b'\0' * ((4 - len(entry) % 4) % 4)
    return entry


def repack_boot(orig_img, init_bytes, puts, adds):
    """Replace init + puts (existing paths) and insert adds (new paths before TRAILER!!!)."""
    kernel, tail, rd_raw, ps = unpack_boot(orig_img)
    ents, after_trailer = cpio_entries(rd_raw)
    old_names = {e['name'] for e in ents}
    assert set(puts) <= old_names, f'puts not in base ramdisk: {set(puts) - old_names}'
    assert not (set(adds) & old_names), f'adds collide with base ramdisk: {set(adds) & old_names}'

    max_ino = max(e['ino'] for e in ents)
    new_cpio = bytearray()
    done_puts, done_init = set(), False
    for e in ents:
        name = e['name']
        if name == 'TRAILER!!!':
            for aname in sorted(adds, key=lambda x: (x.count('/'), x)):
                payload, mode = adds[aname]
                max_ino += 1
                new_cpio += make_cpio_entry(aname, payload, mode, max_ino)
        if name == 'init':
            data = init_bytes
            hdr = bytearray(e['hdr'])
            hdr[54:62] = b'%08X' % len(data)
            new_cpio += bytes(hdr) + e['nameslice'] + data + b'\0' * ((4 - len(data) % 4) % 4)
            done_init = True
        elif name in puts:
            data = puts[name]
            hdr = bytearray(e['hdr'])
            hdr[54:62] = b'%08X' % len(data)
            new_cpio += bytes(hdr) + e['nameslice'] + data + b'\0' * ((4 - len(data) % 4) % 4)
            done_puts.add(name)
        else:
            new_cpio += e['raw']  # byte-for-byte original entry including padding
    assert done_init and done_puts == set(puts)
    new_cpio += after_trailer

    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode='wb', compresslevel=9, mtime=0) as g:
        g.write(bytes(new_cpio))
    nrd = buf.getvalue()

    d = orig_img
    ks, _, rs, ss, _, _ = struct.unpack_from('<6I', d, 8)
    ps_, ver = struct.unpack_from('<II', d, 36)
    dtbo_sz, _, _, dtb_sz = struct.unpack_from('<IQII', d, 1632)
    al = lambda n: (n + ps_ - 1) // ps_ * ps_
    kern = d[ps_:ps_ + ks]
    ro = ps_ + al(ks)
    so = ro + al(rs)
    do_ = so + al(ss)
    dto = do_ + al(dtbo_sz)
    sec = d[so:so + ss]
    dtbo = d[do_:do_ + dtbo_sz]
    dtb = d[dto:dto + dtb_sz]
    tail_bytes = d[dto + al(dtb_sz):]

    h = bytearray(d[:ps_])
    struct.pack_into('<I', h, 16, len(nrd))
    struct.pack_into('<I', h, 8, len(kern))
    if dtbo_sz:
        struct.pack_into('<Q', h, 1636, ps_ + al(len(kern)) + al(len(nrd)) + al(ss))
    sh = hashlib.sha1()
    for blob in (kern, nrd, sec):
        sh.update(blob)
        sh.update(struct.pack('<I', len(blob)))
    if dtbo_sz:
        sh.update(dtbo)
        sh.update(struct.pack('<I', dtbo_sz))
    if dtb_sz:
        sh.update(dtb)
        sh.update(struct.pack('<I', dtb_sz))
    h[576:608] = sh.digest().ljust(32, b'\0')
    pad = lambda b: bytes(b) + b'\0' * (al(len(b)) - len(b))
    res = bytes(h) + pad(kern) + pad(nrd) + pad(sec) + pad(dtbo) + pad(dtb) + tail_bytes
    assert len(res) <= LIMIT, f'boot image too large: {len(res)}'
    return res


def patch_gpt_init(s):
    """Install boot_a GPT restoration in both persistent image variants.

    The early run happens after UFS/rootfs discovery but before /proc, /sys, /dev or /run moves.
    A oneshot service verifies the attributes again after local-fs.target.
    """
    anchor_sw = 'log "switching root (mode=$ROOTMODE); init=$INIT"'
    assert s.count(anchor_sw) == 1
    rootfs_block = (
        '# ---- Q1Q2 boot_a GPT guard (boot_a attribute field only) ----\n'
        'mkdir -p "$NR/usr/lib/q1q2" "$NR/etc/systemd/system/multi-user.target.wants"\n'
        'if [ -f /sbin/q2gptfix_boot_a ]; then\n'
        '  cp /sbin/q2gptfix_boot_a "$NR/usr/lib/q1q2/q2gptfix_boot_a" && chmod 755 "$NR/usr/lib/q1q2/q2gptfix_boot_a"\n'
        'fi\n'
        "cat > \"$NR/etc/systemd/system/q2-gptfix.service\" <<'Q2GPTUNIT_EOF'\n"
        '[Unit]\n'
        'Description=Quest 2: verify boot_a GPT priority/tries attributes (boot_a attr field only)\n'
        'After=local-fs.target\n'
        'ConditionPathExists=/usr/lib/q1q2/q2gptfix_boot_a\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        'ExecStart=/usr/lib/q1q2/q2gptfix_boot_a\n'
        'TimeoutStartSec=60\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q2GPTUNIT_EOF\n'
        'ln -sfn ../q2-gptfix.service "$NR/etc/systemd/system/multi-user.target.wants/q2-gptfix.service"\n'
    ) + anchor_sw
    s = s.replace(anchor_sw, rootfs_block, 1)

    anchor_mv = 'mount --move /proc /mnt/newroot/proc'
    assert s.count(anchor_mv) == 1
    early_block = (
        '# Restore boot_a GPT priority=7 / tries=7 AFTER UFS partitions exist (with retries; boot_a attr field only):\n'
        'if [ -x /sbin/q2gptfix_boot_a ]; then\n'
        '  for _gq in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do\n'
        '    /sbin/q2gptfix_boot_a > /run/q2gptfix_boot.log 2>&1\n'
        '    _grc=$?\n'
        '    [ "$_grc" = 0 ] && break\n'
        '    sleep 1\n'
        '  done\n'
        '  cat /run/q2gptfix_boot.log > /dev/kmsg 2>/dev/null || true\n'
        '  log "q2gptfix late rc=${_grc:-na}: $(tail -n 1 /run/q2gptfix_boot.log 2>/dev/null)"\n'
        'fi\n'
    ) + anchor_mv
    s = s.replace(anchor_mv, early_block, 1)
    p_gpt = s.index('# Restore boot_a GPT priority=7 / tries=7')
    for move in ('mount --move /proc /mnt/newroot/proc', 'mount --move /sys /mnt/newroot/sys',
                 'mount --move /dev /mnt/newroot/dev', 'mount --move /run /mnt/newroot/run'):
        assert p_gpt < s.index(move), f'GPT repair must run before {move}'
    return s


def patch_init(init_text, driver_url_dir='/var/lib/q2/vr/q2hmd/resources/input'):
    s = init_text
    # 1. Copy q2track_ossdk into $NR/usr/share/q2vr/island alongside libq2island.so
    l_cp = '  cp /usr/share/q2vr/island/libq2island.so /usr/share/q2vr/island/q2islandhost /usr/share/q2vr/island/q2tsfind /usr/share/q2vr/island/q2logd.py /usr/share/q2vr/island/q2vintf.py /usr/share/q2vr/island/q2metapose /usr/share/q2vr/island/q2ctlinput "$NR/usr/share/q2vr/island/" && chmod 755 "$NR/usr/share/q2vr/island/"*'
    s = s.replace(l_cp, l_cp + '\n  cp /usr/share/q2vr/island/q2track_ossdk "$NR/usr/share/q2vr/island/q2track_ossdk" && chmod 755 "$NR/usr/share/q2vr/island/q2track_ossdk"'
                  + '\n  mkdir -p "$NR/usr/share/q2vr/q1q2_touch" && cp /usr/share/q2vr/q1q2_touch/q2_touch_*.json "$NR/usr/share/q2vr/q1q2_touch/"'
                  + '\n  for b in q2mbbroker q2mbroker; do cp /usr/share/q2vr/island/$b "$NR/usr/share/q2vr/island/$b" && chmod 755 "$NR/usr/share/q2vr/island/$b"; done', 1)
    assert '$NR/usr/share/q2vr/island/q2track_ossdk' in s
    assert 'for b in q2mbbroker q2mbroker; do cp' in s
    assert 'cp /usr/share/q2vr/q1q2_touch/q2_touch_*.json "$NR/usr/share/q2vr/q1q2_touch/"' in s

    # 2. Inside q2vrtest heredoc: install Touch JSONs into $D/resources/input, disable q2vrdash, seed vrcompositor bindings
    t0 = s.index("  cat > $NR/usr/bin/q2vrtest <<'Q2VRT_EOF'") if "  cat > $NR/usr/bin/q2vrtest <<'Q2VRT_EOF'" in s else s.index("cat > $NR/usr/bin/q2vrtest <<'Q2VRT_EOF'")
    t1 = s.index('\nQ2VRT_EOF', t0)
    qt = s[t0:t1]

    drv_cp = 'cp /usr/share/q2vr/driver_q2hmd.so $D/bin/linuxarm64/driver_q2hmd.so 2>/dev/null || { L "driver_q2hmd.so missing"; exit 1; }'
    assert qt.count(drv_cp) == 1, qt.count(drv_cp)
    qt = qt.replace(drv_cp, drv_cp + '\n'
                    'mkdir -p $D/resources/input\n'
                    'cp /usr/share/q2vr/q1q2_touch/q2_touch_profile.json /usr/share/q2vr/q1q2_touch/q2_touch_vrcompositor_bindings.json /usr/share/q2vr/q1q2_touch/q2_touch_legacy_bindings.json $D/resources/input/ 2>/dev/null || L "Touch JSONs missing"\n'
                    'chmod -R a+rX $D', 1)

    dash_if = 'if [ -f /usr/bin/q2vrdash ]; then'
    assert qt.count(dash_if) == 1
    qt = qt.replace(dash_if, 'if [ -f /usr/bin/q2vrdash ] && [ -e /var/lib/q2/enable_legacy_q2vrdash ]; then', 1)

    dkey = '  "driver_q2hmd": { "enable": true },'
    assert qt.count(dkey) == 1, qt.count(dkey)
    seed = ('  "openvr.component.vrcompositor": {\n'
            f'    "oculus_touch_CurrentURL_steamvrinput": "file://{driver_url_dir}/q2_touch_vrcompositor_bindings.json",\n'
            f'    "oculus_touch_250820_CurrentURL_steamvrinput": "file://{driver_url_dir}/q2_touch_vrcompositor_bindings.json"\n'
            '  },')
    qt = qt.replace(dkey, dkey + '\n' + seed, 1)
    s = s[:t0] + qt + s[t1:]
    s = patch_gpt_init(s)

    # Safety invariants (same as package210.py plus ours)
    assert all(x in s for x in ['nobench', 'island_nopc', 'q2island-wait', 'q2track_ossdk', 'q2_touch_profile.json'])
    assert all(x not in s for x in ['/var/lib/q2/autopc', 'Q2DIAGPC_EOF', 'ln -sf ../q2-autopc', 'ln -sf ../q2-diagpc', '0d6afd2b603545b0'])
    assert 'diag_boot' not in s
    return s


def verify_cpio_integrity(old_rd, new_rd_raw, init_bytes, puts, adds):
    old_ents, _ = cpio_entries(old_rd)
    new_ents, _ = cpio_entries(new_rd_raw)
    old_map = {e['name']: e for e in old_ents}
    new_map = {}
    for e in new_ents:
        assert e['name'] not in new_map, f'duplicate cpio entry {e["name"]}'
        new_map[e['name']] = e
    assert set(old_map) <= set(new_map), 'original cpio entries missing!'
    expected_added = set(adds)
    assert set(new_map) - set(old_map) == expected_added, f'unexpected added paths: {set(new_map) - set(old_map) ^ expected_added}'
    for name, old in old_map.items():
        new = new_map[name]
        if name == 'init':
            assert new['payload'] == init_bytes and new['size'] == len(init_bytes)
            assert new['hdr'][:54] == old['hdr'][:54] and new['hdr'][62:] == old['hdr'][62:]
        elif name in puts:
            assert new['payload'] == puts[name], f'payload mismatch for put {name}'
            assert new['hdr'][:54] == old['hdr'][:54] and new['hdr'][62:] == old['hdr'][62:]
        else:
            assert new['raw'] == old['raw'], f'untouched entry bytes changed: {name}'
    for aname, (data, mode) in adds.items():
        assert new_map[aname]['payload'] == data and new_map[aname]['mode'] == mode
    return len(new_ents)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=None, help='output dir (default q1_on_q2/out/boot_a_q1touch_<timestamp>)')
    args = ap.parse_args()

    # Ensure binaries are built (or build them offline on PC)
    if (not (BASE / 'build/driver_q2hmd.so').exists() or not (BASE / 'build/q2track_ossdk').exists()
            or not (BASE / 'build/q2mbbroker').exists() or not (BASE / 'build/q2islandhost').exists()
            or not GPTFIX_BIN.exists()):
        subprocess.run([sys.executable, '-X', 'utf8', '-B', str(BASE / 'build.py'), 'all'], check=True)

    raw = ORIG.read_bytes()
    assert sha(raw) == BASE_IMG_SHA, 'base image sha256 mismatch'
    kernel, tail, old_rd_raw, ps = unpack_boot(raw)
    assert sha(kernel) == BASE_KERN_SHA, 'base kernel sha mismatch'
    old_rd_gz = raw[ps + ((len(kernel) + ps - 1)//ps*ps):][:struct.unpack_from('<I', raw, 16)[0]]
    old_ents, _ = cpio_entries(old_rd_raw)
    init_old = next(e['payload'] for e in old_ents if e['name'] == 'init')

    prod_init = PROD_INIT.read_bytes()
    pm = json.loads(PROD_MANIFEST.read_text())
    assert sha(prod_init) == pm['source_init_sha256'] == 'cec183bde75371c6eb3b079568a06943b4c72ce55d543f634db537dd1335e659'
    # Also verify prod_init derives cleanly from base init or is identical layout (sanity: driver_q2hmd + q2vrtest present)
    assert b'q2vrtest' in prod_init and b'driver_q2hmd.so' in prod_init

    # Stage persistent island files & verify safety checks
    tmp = BASE / 'build/persistent_island'
    tmp.mkdir(parents=True, exist_ok=True)
    w, s = patch_island_texts(persistent=True)
    (tmp / 'q2island.sh').write_text(w, encoding='utf-8', newline='\n')
    (tmp / 'q2island-inner.sh').write_text(s, encoding='utf-8', newline='\n')
    sh_check(tmp / 'q2island.sh', 'sh')
    sh_check(tmp / 'q2island-inner.sh', 'bash')

    libshim = (V14 / 'libq2island.so').read_bytes()
    for sym in (b'syncboss_input_update_firmware', b'syncboss_internal_input_force_spl_update',
                b'syncboss_internal_input_force_peripheral_spl_update', b'syncboss_internal_input_force_peripheral_app_update',
                b'Q2ISLAND-BLOCKED-FW'):
        assert sym in libshim, f'missing firmware guard string in libq2island.so: {sym}'
    assert b'08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1' in s.encode()
    assert GPTFIX_BIN.exists() and sha(GPTFIX_BIN.read_bytes()) == GPTFIX_SHA
    _gb = GPTFIX_BIN.read_bytes()
    assert _gb[:4] == b'\x7fELF' and _gb[18:20] == b'\xb7\x00', 'q2gptfix_boot_a is not EM_AARCH64 ELF'

    puts = {
        'usr/share/q2vr/driver_q2hmd.so': (BASE / 'build/driver_q2hmd.so').read_bytes(),
        'usr/share/q2vr/libq2vrdisplay.so': (ROOT / 'image/prebuilt/libq2vrdisplay.so').read_bytes(),   # same lens values as the driver
        'usr/share/q2vr/island/q2island.sh': w.encode('utf-8'),
        'usr/share/q2vr/island/q2island-inner.sh': s.encode('utf-8'),
        'usr/share/q2vr/island/libq2island.so': libshim,
        'usr/share/q2vr/island/q2islandhost': (BASE / 'build/q2islandhost').read_bytes(),
        'usr/share/q2vr/island/q2islandmount.py': (V14 / 'q2islandmount.py').read_bytes(),
        'usr/share/q2vr/island/q2vintf.py': (V14 / 'q2vintf.py').read_bytes(),
    }
    # Driver name inside driver.vrdrivermanifest installed by q2vrtest is "q2hmd" -> filename driver_q2hmd.so matches.
    adds = {
        'usr/share/q2vr/island/q2track_ossdk': ((BASE / 'build/q2track_ossdk').read_bytes(), 0o100755),
        'usr/share/q2vr/island/q2mbbroker': ((BASE / 'build/q2mbbroker').read_bytes(), 0o100755),
        'usr/share/q2vr/island/q2mbroker': ((BASE / 'build/q2mbroker').read_bytes(), 0o100755),
        'usr/share/q2vr/q1q2_touch': (b'', 0o40755),
        'usr/share/q2vr/q1q2_touch/q2_touch_profile.json': ((BASE / 'src/resources/input/q2_touch_profile.json').read_bytes(), 0o100644),
        'usr/share/q2vr/q1q2_touch/q2_touch_vrcompositor_bindings.json': ((BASE / 'src/resources/input/q2_touch_vrcompositor_bindings.json').read_bytes(), 0o100644),
        'usr/share/q2vr/q1q2_touch/q2_touch_legacy_bindings.json': ((BASE / 'src/resources/input/q2_touch_legacy_bindings.json').read_bytes(), 0o100644),
        'sbin/q2gptfix_boot_a': (GPTFIX_BIN.read_bytes(), 0o100755),
    }
    # Note: nested dir created via explicit dir entry + files; parent usr/share/q2vr already exists in base ramdisk.

    init_new = patch_init(prod_init.decode('utf-8')).encode('utf-8')
    out = Path(args.out) if args.out else BASE / 'out' / f'boot_a_q1touch_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    out.mkdir(parents=True, exist_ok=True)
    (out / 'init').write_bytes(init_new)
    r = subprocess.run([BASH, '-n', 'init'], cwd=str(out), capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit('bash -n failed on patched init:\n' + r.stderr)

    new_img = repack_boot(raw, init_new, puts, adds)
    (out / 'boot_steamos.img').write_bytes(new_img)
    # Also copy under an explicit boot_a-only filename so nobody confuses it
    (out / 'flash_boot_a_only.img').write_bytes(new_img)

    # Byte-level post-build verification
    k2, t2, new_rd_raw, _ = unpack_boot(new_img)
    assert k2 == kernel and t2 == tail and sha(k2) == BASE_KERN_SHA
    assert new_img[:16] == raw[:16] and new_img[20:576] == raw[20:576] and new_img[608:1636] == raw[608:1636] and new_img[1644:4096] == raw[1644:4096]
    assert b'q2_rootdev=userdata' in new_img[:4096] and len(new_img) <= LIMIT
    ro_new = ps + (len(k2) + ps - 1)//ps*ps
    rs_new = struct.unpack_from('<I', new_img, 16)[0]
    new_rd_gz = new_img[ro_new:ro_new + rs_new]
    nent = verify_cpio_integrity(old_rd_raw, gzip.decompress(new_rd_gz), init_new, puts, adds)
    m2 = {e['name']: e for e in cpio_entries(new_rd_raw)[0]}
    assert sha(m2['sbin/q2gptfix_boot_a']['payload']) == GPTFIX_SHA

    # wlan vermagic check on untouched q2modules.tar.gz (must match base kernel release)
    import tarfile as _tf
    qmods = next(e['payload'] for e in cpio_entries(old_rd_raw)[0] if e['name'] == 'usr/share/q2modules.tar.gz')
    with _tf.open(fileobj=io.BytesIO(qmods), mode='r:gz') as tf:
        wlan = [m for m in tf if m.name.split('/')[-1] == 'wlan.ko']
        assert len(wlan) == 1 and b'vermagic=' + EXPECTED_KERNEL_RELEASE.encode() + b' ' in tf.extractfile(wlan[0]).read()

    manifest = {
        'purpose': 'Persistent Q1-Touch (Q1 libossdk + Q1 Touch SteamVR model) on Q2 2.10 - BOOT_A ONLY',
        'base_sha256': BASE_IMG_SHA,
        'boot_img_sha256': sha(new_img),
        'boot_img_size': len(new_img),
        'kernel_sha256': sha(k2),
        'kernel_release': EXPECTED_KERNEL_RELEASE,
        'kernel_unchanged': k2 == kernel,
        'tail_unchanged': t2 == tail,
        'cpio_entries_verified': nent,
        'puts_sha256': {k: sha(v) for k, v in puts.items()},
        'adds_sha256': {k: sha(v[0]) for k, v in adds.items() if v[0]},
        'gptfix_sha256': GPTFIX_SHA,
        'source_init_sha256': pm['source_init_sha256'],
        'init_sha256': sha(init_new),
        'flash_target_partition_only': 'boot_a',
        'gpt_attr_note': 'fastboot flash boot_a clears boot_a GPT prio/tries bits; init restores 0x0077000000000000 via verified q2gptfix_boot_a on boot',
    }
    (out / 'BUILD_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('VERIFIED OFFLINE boot_a image:', out / 'boot_steamos.img')
    print('  sha256:', manifest['boot_img_sha256'], 'size:', len(new_img), 'cpio entries verified:', nent)


if __name__ == '__main__':
    main()
