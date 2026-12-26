"""Clean fresh build of Meta oculus-linux-kernel 5cbc7f696921 (build 5237196.2310.150, exact Horizon OS 2.10 match)
with port config/fragments and user's verified patch recipe:
  - oculus-kernel-fixes.patch via git apply -C1
  - SKIP oculus-syncboss-old-driver.patch (native meta,syncboss-spi V3 driver)
  - all 7 q2-* patches via exact git apply --check + git apply
Runs in local QEMU WHPX VM on a brand-new overlay disk. No timeout on this script.
"""
import os, sys, io, time, tarfile, subprocess, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build\pylib')
import pycdlib

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build'
SRC_REPO = r'C:\Users\shiddypantz677\q2-steamos-setup\src_20261225_121144\quest2-steamos-main'
SHA = '5cbc7f6969214ac13a3cedab15d5000b482ff03a'

# 1. Standalone patches script tarball
kp_script = '''#!/bin/bash
# Standalone Horizon OS 2.10 (build 5237196) kernel patch recipe for oculus-linux-kernel 5cbc7f696921.
set -euo pipefail
P="$1/patches"
echo "Applying oculus-kernel-fixes.patch with -C1"
git apply -C1 --check "$P/oculus-kernel-fixes.patch"
git apply -C1 "$P/oculus-kernel-fixes.patch"
echo "SKIPPED oculus-syncboss-old-driver.patch (retaining native meta,syncboss-spi V3 SyncBoss driver)"
for p in q2-dmabuf-sync-file q2-audio-pinctrl-lpi-include q2-audio-no-pdr q2-bt-hci-qca-ldisc \\
         q2-display-vtotal q2-dsi-panel-entry q2-dfps-trim; do
  git apply --check "$P/$p.patch"
  git apply "$P/$p.patch"
  echo "applied $p.patch"
done
'''

tar_path = os.path.join(BASE, 'port_5cbc_scripts.tar.gz')
with tarfile.open(tar_path, 'w:gz') as tf:
    for sub in ('patches', 'config'):
        tf.add(os.path.join(SRC_REPO, sub), arcname=sub)
    tf.add(os.path.join(SRC_REPO, 'scripts', 'kernel-config.sh'), arcname='scripts/kernel-config.sh')
    b = kp_script.encode('utf-8')
    ti = tarfile.TarInfo('scripts/kernel-patches-5cbc.sh')
    ti.size = len(b); ti.mode = 0o755
    tf.addfile(ti, io.BytesIO(b))

# 2. Fresh overlay disk
qemu_img = os.path.join(BASE, 'qemu', 'qemu-img.exe')
disk = os.path.join(BASE, 'vm_disk_5cbc.qcow2')
base_img = os.path.join(BASE, 'debian-12-genericcloud-amd64.qcow2')
if not os.path.exists(disk):
    r = subprocess.run([qemu_img, 'create', '-f', 'qcow2', '-F', 'qcow2', '-b', base_img, disk, '32G'], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    print('created fresh disk:', disk, flush=True)

build_sh = f'''#!/bin/bash
set -euo pipefail
exec > >(tee -a /root/build.log) 2>&1
echo "=== 5CBC BUILD START $(date -u) ==="
export DEBIAN_FRONTEND=noninteractive
export PATH="/root/toolchain/clang/bin:$PATH"
df -h / || true

apt-get update -y
apt-get install -y --no-install-recommends \\
  build-essential bc bison flex libssl-dev libelf-dev \\
  gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu git curl cpio rsync kmod \\
  python3 dwarves zip file xz-utils ca-certificates libncurses5 libncurses-dev

cd /root
curl -fsSL http://10.0.2.2:18080/files/port_5cbc_scripts.tar.gz -o port_5cbc_scripts.tar.gz
mkdir -p /root/port && tar -xzf port_5cbc_scripts.tar.gz -C /root/port
chmod +x /root/port/scripts/*.sh

curl -fL --retry 3 https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+archive/refs/heads/master-kernel-build-2022/clang-r450784e.tar.gz -o /root/clang.tar.gz
mkdir -p /root/toolchain/clang
tar -xzf /root/clang.tar.gz -C /root/toolchain/clang
/root/toolchain/clang/bin/clang --version | head -n 2

mkdir -p /root/src && cd /root/src
git init -q
git config core.autocrlf false
git remote add origin https://github.com/facebookincubator/oculus-linux-kernel.git
git fetch --depth 1 origin {SHA}
git checkout -q FETCH_HEAD
git log -1 --format='%H %cd %s'
git rev-parse HEAD | grep -qx "{SHA}"

echo "--- applying verified Horizon OS 2.10 patch recipe"
bash /root/port/scripts/kernel-patches-5cbc.sh /root/port

export MAKEVARS="ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- REAL_CC=clang"
bash /root/port/scripts/kernel-config.sh /root/port

echo "--- verifying critical config gates"
grep -E "CONFIG_SYNCBOSS|CONFIG_META_SWD|CONFIG_OCULUS_SWD|CONFIG_BTRFS_FS=|CONFIG_USER_NS=|CONFIG_DEVTMPFS=|CONFIG_ANDROID_PARANOID_NETWORK|CONFIG_SDCARD_FS|CONFIG_QCA_CLD_WLAN" .config || true
grep -q '^CONFIG_SYNCBOSS_SPI=y' .config
grep -q '^CONFIG_META_SWD_SYNCBOSS_NRF52XXX=y' .config
! grep -q '^CONFIG_OCULUS_SWD=y' .config
grep -q '^CONFIG_BTRFS_FS=y' .config
grep -q '^CONFIG_DEVTMPFS=y' .config
grep -q '^CONFIG_USER_NS=y' .config
! grep -q '^CONFIG_ANDROID_PARANOID_NETWORK=y' .config
! grep -q '^CONFIG_SDCARD_FS=y' .config
echo "ALL CONFIG GATES PASSED"

NCPU=$(nproc)
echo "--- building kernel Image with -j$NCPU"
make $MAKEVARS -j"$NCPU" Image

test -f arch/arm64/boot/Image
REL=$(cat include/config/kernel.release)
echo "KERNEL RELEASE: $REL"
echo "native syncboss objects:"
find drivers -name 'syncboss_spi_core.o' -o -name 'syncboss_miscfifo.o' | tee /dev/stderr
grep -a -c 'meta,syncboss-spi' arch/arm64/boot/Image

echo "--- building wlan.ko"
make $MAKEVARS -j"$NCPU" modules_prepare
./scripts/mod/modpost -m -a -o Module.symvers vmlinux
make $MAKEVARS -j"$NCPU" M=drivers/staging/qcacld-3.0 modules
rm -rf /root/modstage
make $MAKEVARS M=drivers/staging/qcacld-3.0 INSTALL_MOD_PATH=/root/modstage INSTALL_MOD_STRIP=1 modules_install
test -n "$(find /root/modstage -name wlan.ko)"
tar -C /root/modstage -czf /root/q2modules.tar.gz lib

echo "--- building audio modules"
AUDIO_RC=0
make $MAKEVARS -j"$NCPU" M=techpack/audio modules KBUILD_EXTRA_SYMBOLS="$PWD/Module.symvers" || AUDIO_RC=$?
echo "audio build rc=$AUDIO_RC"
if [ "$AUDIO_RC" = 0 ]; then
  rm -rf /root/audiostage
  make $MAKEVARS M=techpack/audio INSTALL_MOD_PATH=/root/audiostage INSTALL_MOD_STRIP=1 modules_install
  tar -C /root/audiostage -czf /root/q2audio.tar.gz lib
fi

cp .config /root/kernel.config
cp include/config/kernel.release /root/kernel.release
cp Module.symvers /root/Module.symvers

echo "--- uploading artifacts"
for f in arch/arm64/boot/Image /root/q2modules.tar.gz /root/q2audio.tar.gz /root/kernel.config /root/kernel.release /root/Module.symvers; do
  if [ -f "$f" ]; then
    bn=$(basename "$f")
    curl -fsS --retry 10 --retry-delay 2 -T "$f" "http://10.0.2.2:18080/upload/$bn" && echo "uploaded $bn" || echo "FAILED upload $bn"
  fi
done
echo "=== 5CBC BUILD ALL DONE $(date -u) ===" | tee /root/build_done.txt
curl -fsS --retry 10 --retry-delay 2 -T /root/build_done.txt "http://10.0.2.2:18080/upload/build_done.txt" || true
exit 0
'''
open(os.path.join(BASE, 'run_build_5cbc.sh'), 'w', newline='\n').write(build_sh)

bootstrap = '''#!/bin/bash
export DEBIAN_FRONTEND=noninteractive
apt-get update -y && apt-get install -y curl || true
for i in $(seq 1 40); do
  if curl -fsSL http://10.0.2.2:18080/files/run_build_5cbc.sh -o /root/run_build_5cbc.sh; then break; fi
  sleep 2
done
chmod +x /root/run_build_5cbc.sh
bash /root/run_build_5cbc.sh
echo "RUN_5CBC_EXIT=$?" >> /root/build.log
curl -fsS --retry 5 -T /root/build.log "http://10.0.2.2:18080/upload/build.log" || true
sync
poweroff -f
'''
userdata = '''#cloud-config
hostname: kbuild5
preserve_hostname: false
write_files:
  - path: /root/bootstrap_5cbc.sh
    permissions: '0755'
    content: |
''' + '\n'.join('      ' + l for l in bootstrap.splitlines()) + '''
runcmd:
  - [ bash, /root/bootstrap_5cbc.sh ]
'''

STAMP = time.strftime('%Y%m%d_%H%M%S')
iso_path = os.path.join(BASE, f'seed_5cbc_{STAMP}.iso')
iso = pycdlib.PyCdlib()
iso.new(joliet=3, rock_ridge='1.09', vol_ident='cidata')
b = userdata.encode('utf-8')
iso.add_fp(io.BytesIO(b), len(b), '/USERDAT.;1', rr_name='user-data', joliet_path='/user-data')
meta = f'instance-id: q2-kbuild-5cbc-{STAMP}\nlocal-hostname: kbuild5\n'.encode()
iso.add_fp(io.BytesIO(meta), len(meta), '/METADA.;1', rr_name='meta-data', joliet_path='/meta-data')
iso.write(iso_path)
iso.close()

OUT_DIR = os.path.join(BASE, 'out_5cbc_' + STAMP)
os.makedirs(OUT_DIR, exist_ok=False)
open(os.path.join(BASE, 'latest_5cbc_out_dir.txt'), 'w').write(OUT_DIR + '\n')
serial_log = os.path.join(BASE, f'serial_5cbc_{STAMP}.log')
open(os.path.join(BASE, 'latest_5cbc_serial_log.txt'), 'w').write(serial_log + '\n')

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f'[http] {fmt % args}', flush=True)
    def do_GET(self):
        parts = [p for p in self.path.split('/') if p]
        if len(parts) == 2 and parts[0] == 'files' and parts[1] in ('run_build_5cbc.sh', 'port_5cbc_scripts.tar.gz'):
            data = open(os.path.join(BASE, parts[1]), 'rb').read()
            self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404); self.end_headers()
    def do_PUT(self):
        parts = [p for p in self.path.split('/') if p]
        if len(parts) == 2 and parts[0] == 'upload':
            fn = os.path.basename(parts[1])
            n = int(self.headers.get('Content-Length', '0'))
            dst = os.path.join(OUT_DIR, fn)
            rem = n
            with open(dst, 'wb') as f:
                while rem > 0:
                    ch = self.rfile.read(min(1024*1024, rem))
                    if not ch: break
                    f.write(ch); rem -= len(ch)
            self.send_response(200); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'OK')
            print(f'[upload] saved {fn} ({os.path.getsize(dst)} bytes)', flush=True)
        else:
            self.send_response(400); self.end_headers()

srv = ThreadingHTTPServer(('0.0.0.0', 18080), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print('HTTP server on 18080, out dir:', OUT_DIR, flush=True)

qemu = os.path.join(BASE, 'qemu', 'qemu-system-x86_64.exe')
args = [
    qemu, '-L', os.path.join(BASE, 'qemu', 'share'),
    '-machine', 'pc,accel=whpx', '-cpu', 'host', '-smp', '10', '-m', '8192',
    '-drive', f'file={disk},if=virtio,format=qcow2',
    '-drive', f'file={iso_path},if=ide,media=cdrom,format=raw',
    '-netdev', 'user,id=n0', '-device', 'virtio-net-pci,netdev=n0',
    '-display', 'none', '-vga', 'none', '-monitor', 'none',
    '-serial', f'file:{serial_log}', '-no-reboot',
]
t0 = time.time()
print('Launching 5cbc QEMU...', flush=True)
r = subprocess.run(args)   # no timeout
print(f'QEMU exited rc={r.returncode} after {time.time()-t0:.1f}s', flush=True)
srv.shutdown()
open(os.path.join(OUT_DIR, 'vm_exit.txt'), 'w').write(f'rc={r.returncode} elapsed={time.time()-t0:.1f}s\n')
