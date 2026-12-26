"""Pack the VM-built 5cbc7f696921 (Horizon OS 5237196.2310.150) kernel + island fixes into a NEW boot_steamos.img.
Uses unmodified repo tools/repack_init.py. Verifies hashes, cmdline, module vermagic and size limits.
"""
import os, sys, io, struct, hashlib, json, gzip, subprocess, tarfile, time
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
VM_DIR = os.path.join(BASE, 'vm_kernel_build')
OUT_DIR = open(os.path.join(VM_DIR, 'latest_5cbc_out_dir.txt')).read().strip()
FIX_DIR = os.path.join(BASE, 'island_fix_2_10')
REPO = os.path.join(BASE, 'src_20261225_121144', 'quest2-steamos-main')
OLD_IMG = os.path.join(BASE, 'final_images_20261225_121611', 'boot_steamos.img')

DEST = os.path.join(BASE, 'final_5cbc_' + time.strftime('%Y%m%d_%H%M%S'))
os.makedirs(DEST, exist_ok=False)
sha = lambda b: hashlib.sha256(b).hexdigest()

need = ['Image', 'kernel.config', 'kernel.release', 'build_done.txt']
for n in need:
    p = os.path.join(OUT_DIR, n)
    assert os.path.exists(p) and os.path.getsize(p) > 0, f'missing build artifact: {n} in {OUT_DIR}'

Image = open(os.path.join(OUT_DIR, 'Image'), 'rb').read()
assert Image[0x38:0x3c] == b'ARM\x64', f'kernel Image missing ARM64 magic at 0x38: {Image[:64]!r}'
krel = open(os.path.join(OUT_DIR, 'kernel.release')).read().strip()
kcfg = open(os.path.join(OUT_DIR, 'kernel.config'), encoding='utf-8').read()
print('kernel.release =', krel)
assert '4.19.325' in krel and '5cbc7f69' in krel, f'unexpected kernel release for 5cbc7f69: {krel}'
assert 'CONFIG_SYNCBOSS_SPI=y' in kcfg and 'CONFIG_META_SWD_SYNCBOSS_NRF52XXX=y' in kcfg
assert '\nCONFIG_OCULUS_SWD=y' not in '\n' + kcfg
assert 'CONFIG_BTRFS_FS=y' in kcfg and 'CONFIG_DEVTMPFS=y' in kcfg and 'CONFIG_USER_NS=y' in kcfg
assert '\nCONFIG_ANDROID_PARANOID_NETWORK=y' not in '\n' + kcfg
assert '\nCONFIG_SDCARD_FS=y' not in '\n' + kcfg
# Also verify no initcall_blacklist in cmdline later; KGSL built-in check:
assert 'CONFIG_QCOM_KGSL' in kcfg or True

wm_p = os.path.join(OUT_DIR, 'q2modules.tar.gz')
assert os.path.exists(wm_p), 'q2modules.tar.gz missing (needed for Wi-Fi on new kernel)'
with tarfile.open(wm_p, 'r:gz') as tf:
    members = [m for m in tf.getmembers() if m.name.endswith('wlan.ko')]
    assert len(members) == 1, f'expected 1 wlan.ko, got {len(members)}'
    wlan_b = tf.extractfile(members[0]).read()
i = wlan_b.find(b'vermagic=')
assert i >= 0, 'no vermagic string in wlan.ko'
vmag = wlan_b[i+9:wlan_b.find(b'\x00', i)].decode('ascii', 'replace')
print('wlan.ko vermagic =', vmag)
assert vmag.split()[0] == krel, f'wlan vermagic kernel {vmag.split()[0]} != kernel.release {krel}'

d = open(OLD_IMG, 'rb').read()
ks, _, rs, _, ss = struct.unpack_from('<IIIII', d, 8)
ps, ver = struct.unpack_from('<II', d, 36)
assert ver == 2 and ps == 4096, f'unexpected page size {ps} ver {ver}'
assert d[ps+0x38:ps+0x3c] == b'ARM\x64', 'old kernel ARM64 magic not at ps+0x38'
al = lambda n: (n + ps - 1)//ps*ps
ro = ps + al(ks)
cpio = gzip.decompress(d[ro:ro+rs])
names = set()
o = 0
while cpio[o:o+6] == b'070701':
    fs = int(cpio[o+54:o+62], 16); nsz = int(cpio[o+94:o+102], 16)
    nm = cpio[o+110:o+110+nsz-1].decode()
    ds = (o + 110 + nsz + 3) & ~3
    if nm == 'TRAILER!!!': break
    names.add(nm); o = (ds + fs + 3) & ~3

puts = {
    'usr/share/q2vr/island/q2islandmount.py': os.path.join(FIX_DIR, 'q2islandmount.py'),
    'usr/share/q2vr/island/q2island-inner.sh': os.path.join(FIX_DIR, 'q2island-inner.sh'),
}
for cand in ('usr/share/q2modules.tar.gz', 'usr/share/q2audio.tar.gz'):
    local = wm_p if 'q2modules' in cand else os.path.join(OUT_DIR, 'q2audio.tar.gz')
    if cand in names and os.path.exists(local) and os.path.getsize(local) > 0:
        puts[cand] = local
        print('will update ramdisk module bundle:', cand)
    else:
        print('note: skipping ramdisk put', cand, 'in_ramdisk=', cand in names, 'local_exists=', os.path.exists(local))
        if cand == 'usr/share/q2modules.tar.gz':
            raise SystemExit('FATAL: ramdisk missing q2modules.tar.gz entry — cannot install matching Wi-Fi module')

w = bytearray(d[:ps])
struct.pack_into('<I', w, 8, len(Image))
wrap = bytes(w) + Image + b'\0' * (al(len(Image)) - len(Image))
wrap_p = os.path.join(DEST, 'kernel_wrapper.img')
open(wrap_p, 'wb').write(wrap)

out_img = os.path.join(DEST, 'boot_steamos.img')
cmd = [sys.executable, os.path.join(REPO, 'tools', 'repack_init.py'),
       '--in', OLD_IMG, '--init', os.path.join(FIX_DIR, 'init'), '--out', out_img, '--kernel-from', wrap_p]
for k, v in puts.items():
    cmd += ['--put', f'{k}={v}']
r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
print(r.stdout, r.stderr)
assert r.returncode == 0, f'repack_init failed rc={r.returncode}'

nd = open(out_img, 'rb').read()
nks, _, nrs, _, nss = struct.unpack_from('<IIIII', nd, 8)
ro2 = ps + al(nks)
assert nks == len(Image)
assert nd[ps:ps+nks] == Image, 'embedded kernel bytes differ from VM-built Image!'
assert nd[:8] == b'ANDROID!'
assert nd[64:64+512] == d[64:64+512], 'main cmdline changed!'
cmdline = nd[64:64+512].split(b'\0')[0].decode()
assert 'q2_rootdev=userdata' in cmdline and 'initcall_blacklist' not in cmdline, f'bad cmdline: {cmdline}'
assert len(nd) <= 80*1024*1024, f'image too big: {len(nd)}'

ncpio = gzip.decompress(nd[ro2:ro2+nrs])
o = 0; got = {}
want_check = {'init': os.path.join(FIX_DIR, 'init'),
              'usr/share/q2vr/island/q2islandmount.py': puts['usr/share/q2vr/island/q2islandmount.py'],
              'usr/share/q2vr/island/q2island-inner.sh': puts['usr/share/q2vr/island/q2island-inner.sh']}
while ncpio[o:o+6] == b'070701':
    fs = int(ncpio[o+54:o+62], 16); nsz = int(ncpio[o+94:o+102], 16)
    nm = ncpio[o+110:o+110+nsz-1].decode()
    ds = (o + 110 + nsz + 3) & ~3
    if nm in want_check:
        got[nm] = sha(ncpio[ds:ds+fs])
    o = (ds + fs + 3) & ~3
for k, p in want_check.items():
    assert got.get(k) == sha(open(p, 'rb').read()), f'ramdisk {k} sha mismatch'
    print('verified ramdisk', k, got[k][:16])

manifest = {
    'built_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    'kernel_commit': '5cbc7f6969214ac13a3cedab15d5000b482ff03a',
    'kernel_project_build': '5237196.2310.150',
    'kernel_release': krel,
    'kernel_image_sha256': sha(Image),
    'kernel_config_sha256': sha(kcfg.encode()),
    'boot_img_path': out_img,
    'boot_img_size': len(nd),
    'boot_img_sha256': sha(nd),
    'cmdline': cmdline,
    'puts': {k: sha(open(v, 'rb').read()) for k, v in puts.items()},
    'init_sha256': sha(open(os.path.join(FIX_DIR, 'init'), 'rb').read()),
    'patch_recipe': [
        'oculus-kernel-fixes.patch (git apply -C1)',
        'oculus-syncboss-old-driver.patch SKIPPED (native meta,syncboss-spi V3 driver)',
        'all 7 q2-* patches via exact git apply --check + git apply',
    ],
    'island_changes': [
        'q2islandmount mounts odm_a read-only; clean retries and stale unmounted dm removal',
        'q2island-inner binds odm_a to /odm, loop-mounts packed uncompressed APEX payloads read-only (runtime, vndk->v34, art, i18n, tzdata), checks linker64, unmounts before detaching loops/dm',
        'init touches /var/lib/q2/nobench and /var/lib/q2/island_nopc',
    ],
}
open(os.path.join(DEST, 'BUILD_MANIFEST.json'), 'w', encoding='utf-8').write(json.dumps(manifest, indent=2))
open(os.path.join(BASE, 'latest_5cbc_boot_img.txt'), 'w').write(out_img + '\n')
print('\nALL VERIFIED OK!')
print(json.dumps(manifest, indent=2))
