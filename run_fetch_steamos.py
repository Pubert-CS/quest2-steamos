import os, sys, subprocess, time

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
DL = open(os.path.join(BASE, 'latest_download_dir.txt')).read().strip()
root = open(os.path.join(BASE, 'latest_src_dir.txt')).read().strip()
CAIBX = os.path.join(DL, 'raucb_extracted', 'rootfs.img.caibx')
OUT_DIR = os.path.join(BASE, 'steamos_rootfs_' + time.strftime('%Y%m%d_%H%M%S'))
os.makedirs(OUT_DIR, exist_ok=False)
OUT_IMG = os.path.join(OUT_DIR, 'disk.img')
assert not os.path.exists(OUT_IMG), 'refusing to overwrite existing disk.img'
LOG_P = os.path.join(OUT_DIR, 'fetch.log')

open(os.path.join(BASE, 'latest_rootfs_out.txt'), 'w').write(OUT_DIR + '\n')
script = os.path.join(root, 'steamos-install', 'steamos_fetch.py')
cmd = [sys.executable, script, '--caibx', CAIBX, '--out', OUT_IMG, '--workers', '16']
print('Running:', cmd, flush=True)
with open(LOG_P, 'w', encoding='utf-8', buffering=1) as lf:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    for line in p.stdout:
        # steamos_fetch prints \r progress without newline; keep log clean-ish
        parts = line.split('\r')
        for part in parts:
            if part.strip():
                lf.write(part.strip() + '\n')
    rc = p.wait()
    lf.write(f'EXIT_CODE={rc}\n')
print('Fetch exit code:', rc, 'log:', LOG_P, flush=True)
sys.exit(rc)
