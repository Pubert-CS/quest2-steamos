"""Host HTTP server + QEMU WHPX VM runner for kernel build."""
import os, sys, time, subprocess, threading, shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build'
STAMP = time.strftime('%Y%m%d_%H%M%S')
OUT_DIR = os.path.join(BASE, 'out_' + STAMP)
os.makedirs(OUT_DIR, exist_ok=False)
open(os.path.join(BASE, 'latest_out_dir.txt'), 'w').write(OUT_DIR + '\n')
serial_log = os.path.join(BASE, f'serial_{STAMP}.log')
open(os.path.join(BASE, 'latest_serial_log.txt'), 'w').write(serial_log + '\n')

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f'[http] {self.address_string()} {fmt % args}', flush=True)
    def do_GET(self):
        parts = [p for p in self.path.split('/') if p]
        if len(parts) == 2 and parts[0] == 'files' and parts[1] in ('run_build.sh', 'port_scripts.tar.gz'):
            p = os.path.join(BASE, parts[1])
            data = open(p, 'rb').read()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404); self.end_headers()
    def do_PUT(self):
        parts = [p for p in self.path.split('/') if p]
        if len(parts) == 2 and parts[0] == 'upload':
            fn = os.path.basename(parts[1])
            n = int(self.headers.get('Content-Length', '0'))
            dst = os.path.join(OUT_DIR, fn)
            remaining = n
            with open(dst, 'wb') as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024*1024, remaining))
                    if not chunk: break
                    f.write(chunk); remaining -= len(chunk)
            self.send_response(200)
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'OK')
            print(f'[upload] saved {fn} ({os.path.getsize(dst)} bytes)', flush=True)
        else:
            self.send_response(400); self.end_headers()

srv = ThreadingHTTPServer(('0.0.0.0', 18080), Handler)
th = threading.Thread(target=srv.serve_forever, daemon=True)
th.start()
print('HTTP server listening on 18080, out dir:', OUT_DIR, flush=True)

qemu = os.path.join(BASE, 'qemu', 'qemu-system-x86_64.exe')
share = os.path.join(BASE, 'qemu', 'share')
disk = os.path.join(BASE, 'vm_disk.qcow2')
seed = os.path.join(BASE, 'seed.iso')

args = [
    qemu,
    '-L', share,
    '-machine', 'pc,accel=whpx',
    '-cpu', 'host',
    '-smp', '8',
    '-m', '8192',
    '-drive', f'file={disk},if=virtio,format=qcow2',
    '-drive', f'file={seed},if=ide,media=cdrom,format=raw',
    '-netdev', 'user,id=n0',
    '-device', 'virtio-net-pci,netdev=n0',
    '-display', 'none',
    '-vga', 'none',
    '-monitor', 'none',
    '-serial', f'file:{serial_log}',
    '-no-reboot',
]

print('Launching QEMU...', flush=True)
t0 = time.time()
try:
    r = subprocess.run(args, timeout=3600)
    print(f'QEMU exited with rc={r.returncode} after {time.time()-t0:.1f}s', flush=True)
except Exception as e:
    print('QEMU failed:', repr(e), flush=True)
finally:
    srv.shutdown()
    open(os.path.join(OUT_DIR, 'vm_exit.txt'), 'w').write(f'elapsed={time.time()-t0:.1f}s\n')
