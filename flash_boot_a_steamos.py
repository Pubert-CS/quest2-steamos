import os, sys, json, time, subprocess, hashlib

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
SER = '1WMHHA69DN3026'
BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
FINAL_DIR = open(os.path.join(BASE, 'latest_final_images.txt')).read().strip()
IMG = os.path.join(FINAL_DIR, 'boot_steamos.img')
EXP_SHA = '8cf9eb2a3435c92428415e104e529e00b0ca4d2abaf22736081533e4c741580e'

ts = time.strftime('%Y%m%d_%H%M%S')
LOG_DIR = os.path.join(BASE, f'flash_boot_{ts}')
os.makedirs(LOG_DIR, exist_ok=False)

def sha256(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()

def run(a, t=120):
    r = subprocess.run(a, capture_output=True, text=True, timeout=t)
    return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()

res = {'ok': False, 'log_dir': LOG_DIR}
try:
    h = sha256(IMG)
    assert h == EXP_SHA, f'boot_steamos.img sha {h} != {EXP_SHA}'
    sz = os.path.getsize(IMG)
    assert sz <= 80 * 1024 * 1024
    print(f'Image verified: {IMG} ({sz} bytes, sha256={h})')

    rc, out = run(['fastboot', 'devices', '-l'], 10)
    print('fastboot devices:', out)
    assert SER in out and 'fastboot' in out, 'not in fastboot'

    rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
    assert 'current-slot: a' in out, out
    rc, out = run(['fastboot', '-s', SER, 'getvar', 'unlocked'], 15)
    assert 'unlocked: yes' in out, out

    rc, out = run(['fastboot', '-s', SER, 'flash', 'boot_a', IMG], 120)
    print('flash boot_a output:\n' + out)
    open(os.path.join(LOG_DIR, 'flash_boot_a_output.txt'), 'w', encoding='utf-8').write(out)
    assert rc == 0 and 'OKAY' in out and 'FAILED' not in out, f'flash failed rc={rc}'
    # Ensure flash only mentioned boot_a, never boot_b
    assert "'boot_b'" not in out and 'boot_b' not in out, f'flash output mentioned boot_b: {out}'

    rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
    assert 'current-slot: a' in out, out
    log_after = out
    print('post-flash current-slot:', out)

    rc, out = run(['fastboot', '-s', SER, 'continue'], 30)
    print('fastboot continue output:\n' + out)
    open(os.path.join(LOG_DIR, 'continue_output.txt'), 'w', encoding='utf-8').write(out)
    assert 'OKAY' in out or 'Resuming boot' in out, f'continue unexpected output: {out}'
    res['ok'] = True
finally:
    open(os.path.join(LOG_DIR, 'result.json'), 'w', encoding='utf-8').write(json.dumps(res, indent=2))

print('BOOT_A FLASH + CONTINUE OK')

# pyserial availability check for optional serial log access later
try:
    import serial
    print('pyserial available:', serial.__version__)
except Exception as e:
    print('pyserial not installed:', e)
