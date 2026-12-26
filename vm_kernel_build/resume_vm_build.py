"""Resume incremental kernel build on existing vm_disk.qcow2 with a new cloud-init instance-id.
No explicit timeout on this script when run in background.
"""
import os, sys, time, subprocess, threading, io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build\pylib')
import pycdlib

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build'
STAMP = time.strftime('%Y%m%d_%H%M%S')
OUT_DIR = os.path.join(BASE, 'out_' + STAMP)
os.makedirs(OUT_DIR, exist_ok=False)
open(os.path.join(BASE, 'latest_out_dir.txt'), 'w').write(OUT_DIR + '\n')
serial_log = os.path.join(BASE, f'serial_{STAMP}.log')
open(os.path.join(BASE, 'latest_serial_log.txt'), 'w').write(serial_log + '\n')

resume_sh = r'''#!/bin/bash
set -euo pipefail
exec > >(tee -a /root/build.log) 2>&1
echo "=== RESUME BUILD START $(date -u) ==="
export PATH="/root/toolchain/clang/bin:$PATH"
export DEBIAN_FRONTEND=noninteractive
export MAKEVARS="ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- REAL_CC=clang"

cd /root/src
# Sanity: .config exists with required gates and old syncboss patch is NOT applied
grep -q '^CONFIG_SYNCBOSS_SPI=y' .config
! grep -q '^CONFIG_OCULUS_SWD=y' .config
grep -q 'meta,syncboss-spi' drivers/staging/oculus/mcu/syncboss/syncboss_spi_core.c
echo "Existing tree & .config verified (patches applied, native syncboss intact)."

/root/toolchain/clang/bin/clang --version | head -n 1
NCPU=$(nproc)
echo "--- resuming kernel Image build with -j$NCPU"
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
echo "=== BUILD ALL DONE $(date -u) ===" | tee /root/build_done.txt
curl -fsS --retry 10 --retry-delay 2 -T /root/build_done.txt "http://10.0.2.2:18080/upload/build_done.txt" || true
exit 0
'''
open(os.path.join(BASE, 'resume_build.sh'), 'w', newline='\n').write(resume_sh)

bootstrap = '''#!/bin/bash
export DEBIAN_FRONTEND=noninteractive
for i in $(seq 1 30); do
  if curl -fsSL http://10.0.2.2:18080/files/resume_build.sh -o /root/resume_build.sh; then break; fi
  sleep 2
done
chmod +x /root/resume_build.sh
bash /root/resume_build.sh
echo "RESUME_EXIT=$?" >> /root/build.log
curl -fsS --retry 5 -T /root/build.log "http://10.0.2.2:18080/upload/build.log" || true
sync
poweroff -f
'''
userdata = f'''#cloud-config
hostname: kbuild
preserve_hostname: true
write_files:
  - path: /root/resume_bootstrap.sh
    permissions: '0755'
    content: |
''' + '\n'.join('      ' + l for l in bootstrap.splitlines()) + '''
runcmd:
  - [ bash, /root/resume_bootstrap.sh ]
'''
open(os.path.join(BASE, 'resume_userdata.yaml'), 'w').write(userdata)

iso_path = os.path.join(BASE, 'seed_resume.iso')
iso = pycdlib.PyCdlib()
iso.new(joliet=3, rock_ridge='1.09', vol_ident='cidata')
b = userdata.encode('utf-8')
iso.add_fp(io.BytesIO(b), len(b), '/USERDAT.;1', rr_name='user-data', joliet_path='/user-data')
meta = f'instance-id: q2-kbuild-resume-{STAMP}\nlocal-hostname: kbuild\n'.encode()
iso.add_fp(io.BytesIO(meta), len(meta), '/METADA.;1', rr_name='meta-data', joliet_path='/meta-data')
iso.write(iso_path)
iso.close()
print('wrote seed_resume.iso, instance-id q2-kbuild-resume-' + STAMP, flush=True)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f'[http] {fmt % args}', flush=True)
    def do_GET(self):
        parts = [p for p in self.path.split('/') if p]
        if len(parts) == 2 and parts[0] == 'files' and parts[1] == 'resume_build.sh':
            data = open(os.path.join(BASE, 'resume_build.sh'), 'rb').read()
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
print('HTTP server listening on 18080, out dir:', OUT_DIR, flush=True)

qemu = os.path.join(BASE, 'qemu', 'qemu-system-x86_64.exe')
args = [
    qemu, '-L', os.path.join(BASE, 'qemu', 'share'),
    '-machine', 'pc,accel=whpx', '-cpu', 'host', '-smp', '8', '-m', '8192',
    '-drive', f'file={os.path.join(BASE, "vm_disk.qcow2")},if=virtio,format=qcow2',
    '-drive', f'file={iso_path},if=ide,media=cdrom,format=raw',
    '-netdev', 'user,id=n0', '-device', 'virtio-net-pci,netdev=n0',
    '-display', 'none', '-vga', 'none', '-monitor', 'none',
    '-serial', f'file:{serial_log}', '-no-reboot',
]
t0 = time.time()
print('Launching QEMU (resume)...', flush=True)
r = subprocess.run(args)   # NO timeout!
print(f'QEMU exited rc={r.returncode} after {time.time()-t0:.1f}s', flush=True)
srv.shutdown()
open(os.path.join(OUT_DIR, 'vm_exit.txt'), 'w').write(f'rc={r.returncode} elapsed={time.time()-t0:.1f}s\n')
