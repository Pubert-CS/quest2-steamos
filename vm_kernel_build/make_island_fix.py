"""Generate Horizon OS 2.10 compatible q2islandmount.py and q2island-inner.sh into a NEW folder.
Pristine repo sources are read-only here. Every safety block (firmware hide, swd cover, preload check, watchdog) is kept.
"""
import os, sys, hashlib, shutil, subprocess, ast
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

SRC = r'C:\Users\shiddypantz677\q2-steamos-setup\src_20261225_121144\quest2-steamos-main\image\src\island'
OUT = r'C:\Users\shiddypantz677\q2-steamos-setup\island_fix_2_10'
os.makedirs(OUT, exist_ok=True)

def rep_once(text, old, new, label):
    n = text.count(old)
    assert n == 1, f'{label}: expected 1 match, got {n}'
    return text.replace(old, new, 1)

# ---------------- 1. q2islandmount.py ----------------
mp = open(os.path.join(SRC, 'q2islandmount.py'), encoding='utf-8').read()

mp = rep_once(mp,
'''    for name in ("system_a", "system_ext_a", "vendor_a", "product_a"):
        if name in parts:
            blk = attach(sup, name, parts[name])
            if blk: mount_ro(blk, name)''',
'''    # Horizon OS 2.10: odm is its own logical partition (odm_a in super LP), NOT a real dir in vendor_a
    for name in ("system_a", "system_ext_a", "vendor_a", "odm_a", "product_a"):
        if name in parts:
            # Clean up an unmounted leftover dm node with our name from a previous aborted run (never mounted ones)
            dmn = "q2ro_" + name
            rc_m, mounts_txt = sh("cat /proc/mounts")
            if dmn not in mounts_txt:
                sh("dmsetup remove %s 2>/dev/null" % dmn)
            blk = attach(sup, name, parts[name])
            if blk: mount_ro(blk, name)''',
'mount up list')

mp = rep_once(mp,
'''def down():
    try: lines = open("/run/q2island.loops").read().split("\\n")
    except OSError: return 0
    for l in reversed([x for x in lines if x]):
        kind, x = l.split(" ", 1)
        rc, out = sh("dmsetup remove %s" % x if kind == "dm" else "losetup -d %s" % x)
        L("released", x, "ok" if rc == 0 else out)
    os.remove("/run/q2island.loops"); return 0''',
'''def down():
    try: lines = open("/run/q2island.loops").read().split("\\n")
    except OSError: return 0
    for l in reversed([x for x in lines if x]):
        kind, x = l.split(" ", 1)
        cmd = ("dmsetup remove %s" % x) if kind == "dm" else ("losetup -d %s" % x)
        for attempt in range(8):
            rc, out = sh(cmd)
            if rc == 0:
                L("released", x, "ok"); break
            time.sleep(0.5)
        else:
            L("released", x, "still busy (left for namespace exit):", out)
    try: os.remove("/run/q2island.loops")
    except OSError: pass
    return 0''',
'down retry')

open(os.path.join(OUT, 'q2islandmount.py'), 'w', encoding='utf-8', newline='\n').write(mp)

# ---------------- 2. q2island-inner.sh ----------------
inner = open(os.path.join(SRC, 'q2island-inner.sh'), encoding='utf-8').read()

# 2a. cleanup(): unmount R before detaching loops/dm, and detach apex loops too
inner = rep_once(inner,
'''  umount -R -l $R 2>/dev/null
  python3 /usr/bin/q2islandmount down >> $O/run.txt 2>&1''',
'''  # Kill any process still rooted inside $R so non-lazy unmount releases loop/dm holders before detach
  for d in /proc/[0-9]*; do [ "$(readlink $d/root 2>/dev/null)" = "$R" ] && kill -KILL ${d#/proc/} 2>/dev/null; done
  umount -R $R 2>/dev/null || umount -R -l $R 2>/dev/null
  if [ -f /run/q2island.apexloops ]; then
    for lp in $(tac /run/q2island.apexloops 2>/dev/null); do
      n=0; while [ $n -lt 8 ]; do losetup -d $lp 2>/dev/null && break; sleep 0.5; n=$((n+1)); done
    done
    rm -f /run/q2island.apexloops
  fi
  python3 /usr/bin/q2islandmount down >> $O/run.txt 2>&1''',
'cleanup order')

# Also clean $R on abort BEFORE calling cleanup? cleanup handles it.
# 2b. mounts: odm_a real mount instead of vendor_a/odm symlink; packed APEX loop mounts
inner = rep_once(inner,
'''mount --bind $P/vendor_a/odm $R/odm; [ -d $P/product_a ] && mount --bind $P/product_a $R/product
[ -d $P/persist ] && { mount --bind $P/persist $R/persist; mount --bind $P/persist $R/mnt/vendor/persist; }
for d in $R/system/apex/* $R/vendor/apex/*; do
  n=$(basename "$d"); if [ -d "$d" ]; then mkdir -p $R/apex/$n && mount --bind "$d" $R/apex/$n; else log "apex $n is a packed file - skipped"; fi
done
VNDK=$(grep -h '^ro.vndk.version=' $R/vendor/build.prop 2>/dev/null | head -1 | cut -d= -f2)
if [ -d $R/apex/com.android.vndk.current ] && [ -n "$VNDK" ]; then mkdir -p $R/apex/com.android.vndk.v$VNDK; mount --bind $R/apex/com.android.vndk.current $R/apex/com.android.vndk.v$VNDK; fi
log "apex: $(ls $R/apex | tr '\\n' ' ') (vndk $VNDK)"''',
'''# Horizon OS 2.10: mount the real odm_a partition (vendor_a/odm is an absolute symlink odm -> /odm which would point outside R)
if [ -d "$P/odm_a" ] && [ -n "$(ls -A $P/odm_a 2>/dev/null)" ]; then
  mount --bind "$P/odm_a" "$R/odm" || abort "bind odm_a"
  log "  odm: bound from odm_a partition ($(ls $R/odm/bin/hw 2>/dev/null | wc -l) hw binaries)"
elif [ -d "$P/vendor_a/odm" ] && [ ! -L "$P/vendor_a/odm" ]; then
  mount --bind "$P/vendor_a/odm" "$R/odm"; log "  odm: bound from vendor_a/odm directory"
fi
[ -d "$P/product_a" ] && [ -n "$(ls -A $P/product_a 2>/dev/null)" ] && mount --bind "$P/product_a" "$R/product"
[ -d $P/persist ] && { mount --bind $P/persist $R/persist; mount --bind $P/persist $R/mnt/vendor/persist; }

# Packed APEX (.apex zip with uncompressed 4K-aligned apex_payload.img): loop-mount payload read-only at its offset.
# Provides /apex/com.android.runtime/bin/linker64 (target of /system/bin/linker64 symlink!), VNDK libs, ART, i18n, tzdata.
: > /run/q2island.apexloops
APEX_LOOP_PY=$(cat <<'PYAPEX'
import sys, zipfile, struct, subprocess, os
path, tgt = sys.argv[1], sys.argv[2]
try:
    with zipfile.ZipFile(path) as z:
        info = z.getinfo('apex_payload.img')
        comp = info.compress_type
        with open(path, 'rb') as f:
            f.seek(info.header_offset); hdr = f.read(30)
    if comp != 0: print('compressed payload (skip direct loop)', file=sys.stderr); sys.exit(2)
    nlen, elen = struct.unpack_from('<HH', hdr, 26)
    doff = info.header_offset + 30 + nlen + elen
    if doff % 4096 != 0: print('payload not 4096-aligned', file=sys.stderr); sys.exit(3)
    os.makedirs(tgt, exist_ok=True)
    r = subprocess.run(['losetup', '-r', '-f', '--show', '-o', str(doff), '--sizelimit', str(info.file_size), path],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print('losetup failed:', r.stderr, file=sys.stderr); sys.exit(4)
    lp = r.stdout.strip().splitlines()[-1].strip()
    for opts in ('ro,noload', 'ro'):
        m = subprocess.run(['mount', '-t', 'ext4', '-o', opts, lp, tgt], capture_output=True, text=True)
        if m.returncode == 0:
            with open('/run/q2island.apexloops', 'a') as af: af.write(lp + '\\n')
            print('mounted packed apex payload at', tgt, '(loop', lp + ')')
            sys.exit(0)
    subprocess.run(['losetup', '-d', lp])
    print('mount payload failed:', m.stderr, file=sys.stderr); sys.exit(5)
except Exception as e:
    print('apex mount exception:', e, file=sys.stderr); sys.exit(6)
PYAPEX
)
# Directory (already decompressed) APEXes first
for d in $R/system/apex/* $R/vendor/apex/*; do
  n=$(basename "$d")
  if [ -d "$d" ] && [ -z "$APEX_SKIP_DIR" ]; then
    case "$n" in com.android.vndk.current*) continue ;; esac
    mkdir -p "$R/apex/$n" && mount --bind "$d" "$R/apex/$n" 2>/dev/null
  fi
done
# Needed packed APEXes (loop-mounted read-only, zero RAM extraction)
for pair in \\
  "$R/system/apex/com.android.runtime.apex|com.android.runtime" \\
  "$R/system/apex/com.android.art.apex|com.android.art" \\
  "$R/system/apex/com.android.i18n.apex|com.android.i18n" \\
  "$R/system/apex/com.android.tzdata.apex|com.android.tzdata" \\
  "$P/vendor_a/apex/com.android.vndk.current.on_vendor.apex|com.android.vndk.current" \\
  "$R/vendor/apex/com.android.vndk.current.on_vendor.apex|com.android.vndk.current" \\
  "$R/system/apex/com.android.vndk.current.apex|com.android.vndk.current"; do
  f=${pair%%|*}; n=${pair#*|}
  [ -f "$f" ] || continue
  if [ -n "$(ls -A $R/apex/$n 2>/dev/null)" ]; then continue; fi
  python3 -c "$APEX_LOOP_PY" "$f" "$R/apex/$n" >> $O/run.txt 2>&1 || log "apex packed mount skipped/failed: $n ($f)"
done
VNDK=$(grep -h '^ro.vndk.version=' $R/vendor/build.prop 2>/dev/null | head -1 | cut -d= -f2)
if [ -d $R/apex/com.android.vndk.current ] && [ -n "$VNDK" ]; then
  mkdir -p $R/apex/com.android.vndk.v$VNDK
  mount --bind $R/apex/com.android.vndk.current $R/apex/com.android.vndk.v$VNDK || abort "bind vndk.v$VNDK"
fi
log "apex: $(ls $R/apex | tr '\\n' ' ') (vndk $VNDK)"''',
'apex + odm mounts')

# 2c. Sanity gate: /system/bin/linker64 must exist inside chroot before starting services
inner = rep_once(inner,
'''APX=$(for a in $R/apex/*/lib64; do echo -n ":${a#$R}"; done)''',
'''if [ ! -e "$R/system/bin/linker64" ]; then abort "linker64 still missing after apex mounts - check packed apex mount logs above"; fi
log "  linker64 present inside chroot: $R/system/bin/linker64"
# Optional generated linker config (tmpfs RAM only, read-only partitions never touched)
mkdir -p $R/linkerconfig && mount -t tmpfs tmpfs $R/linkerconfig 2>/dev/null && \\
  /usr/bin/env -i LD_LIBRARY_PATH=/system/lib64:/apex/com.android.runtime/lib64/bionic /usr/bin/chroot $R /system/bin/linkerconfig >/dev/null 2>&1 || true
APX=$(for a in $R/apex/*/lib64; do [ -d "$a" ] && echo -n ":${a#$R}"; done)''',
'linker64 gate')

out_p = os.path.join(OUT, 'q2island-inner.sh')
open(out_p, 'w', encoding='utf-8', newline='\n').write(inner)
ast.parse(open(os.path.join(OUT, 'q2islandmount.py'), encoding='utf-8').read())
print('q2islandmount.py AST OK')

for fn in os.listdir(OUT):
    p = os.path.join(OUT, fn)
    b = open(p, 'rb').read()
    print(fn, len(b), 'sha256=', hashlib.sha256(b).hexdigest())
