"""Create RAM-only diagnostic boot image (fastboot boot only, does NOT flash).
Same kernel, cmdline, modules, island scripts as verified 5cbc boot_steamos.img, plus a systemd service
that starts q2usbpc ~30 s after multi-user.target and keeps it available if Windows suspends/drops USB state.
"""
import os, sys, time, subprocess, hashlib
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
REPO = os.path.join(BASE, 'src_20261225_121144', 'quest2-steamos-main')
SRC_IMG = os.path.join(BASE, 'final_5cbc_20261225_141941', 'boot_steamos.img')
SRC_INIT = os.path.join(BASE, 'island_fix_2_10', 'init')

DEST = os.path.join(BASE, 'diag_boot_' + time.strftime('%Y%m%d_%H%M%S'))
os.makedirs(DEST, exist_ok=False)

t = open(SRC_INIT, encoding='utf-8', newline='').read().replace('\r\n', '\n')
# Anchor right before the switch_root log / exec handover: find line 'log "switching root' which we saw in kmsg:
# earlier kmsg had: q2-init: switching root (mode=rw); init=/usr/lib/systemd/systemd
import re
m = re.search(r'(?m)^.*log "switching root \(mode=.*$', t)
assert m, 'could not find switch_root log anchor line in init'
anchor = m.group(0)

extra = '''# --- DIAGNOSTIC BOOT ONLY (RAM-only fastboot boot): keep PC log/serial mode available automatically ---
mkdir -p "$NR/etc/systemd/system/multi-user.target.wants"
cat > "$NR/etc/systemd/system/q2-diagpc.service" <<'Q2DIAGPC_EOF'
[Unit]
Description=Quest 2 diagnostic: PC log + serial mode auto-available (RAM test boot only)
After=multi-user.target
[Service]
Type=simple
ExecStart=/bin/sh -c 'sleep 30; while true; do /usr/bin/q2usbpc; sleep 3; done'
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
Q2DIAGPC_EOF
ln -sf ../q2-diagpc.service "$NR/etc/systemd/system/multi-user.target.wants/q2-diagpc.service"
touch "$NR/var/lib/q2/autopc"
# --- END DIAGNOSTIC BOOT BLOCK ---
'''
t2 = t.replace(anchor, extra + anchor, 1)
init_diag = os.path.join(DEST, 'init_diag')
open(init_diag, 'w', encoding='utf-8', newline='\n').write(t2)

out_img = os.path.join(DEST, 'diag_boot.img')
r = subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'repack_init.py'),
                    '--in', SRC_IMG, '--init', init_diag, '--out', out_img], capture_output=True, text=True, timeout=300)
print(r.stdout, r.stderr)
assert r.returncode == 0

# Verify kernel bytes identical to verified 5cbc image
a = open(SRC_IMG, 'rb').read(); b = open(out_img, 'rb').read()
import struct
ks_a = struct.unpack_from('<I', a, 8)[0]; ps = struct.unpack_from('<I', a, 36)[0]
ks_b = struct.unpack_from('<I', b, 8)[0]
assert ks_a == ks_b and a[ps:ps+ks_a] == b[ps:ps+ks_b], 'kernel changed in diag image!'
assert a[64:64+512] == b[64:64+512], 'cmdline changed in diag image!'
assert len(b) <= 80*1024*1024
sha = hashlib.sha256(b).hexdigest()
open(os.path.join(DEST, 'diag_manifest.json'), 'w').write(__import__('json').dumps({'img': out_img, 'sha256': sha, 'size': len(b)}, indent=2))
open(os.path.join(BASE, 'latest_diag_boot.txt'), 'w').write(out_img + '\n')
print('DIAG IMAGE OK:', out_img, len(b), 'sha256=', sha)
