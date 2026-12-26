"""Flash the verified 5cbc7f696921 SteamOS boot image to boot_a ONLY and run fastboot continue.
Waits up to 8 minutes for the headset to appear in fastboot. Never touches boot_b or any other partition.
"""
import os, sys, json, time, subprocess, hashlib
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

SER = '1WMHHA69DN3026'
BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
IMG = open(os.path.join(BASE, 'latest_5cbc_boot_img.txt')).read().strip()
MANIFEST = json.load(open(os.path.join(os.path.dirname(IMG), 'BUILD_MANIFEST.json')))
EXP_SHA = MANIFEST['boot_img_sha256']

ts = time.strftime('%Y%m%d_%H%M%S')
LOG_DIR = os.path.join(BASE, f'flash_5cbc_{ts}')
os.makedirs(LOG_DIR, exist_ok=False)

sha256_file = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()

def run(a, t=120):
    r = subprocess.run(a, capture_output=True, text=True, timeout=t)
    return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()

res = {'ok': False, 'log_dir': LOG_DIR, 'img': IMG, 'expected_sha256': EXP_SHA}
try:
    h = sha256_file(IMG)
    sz = os.path.getsize(IMG)
    assert h == EXP_SHA, f'image sha {h} != manifest {EXP_SHA}'
    assert sz == MANIFEST['boot_img_size'] and sz <= 80 * 1024 * 1024
    print(f'Image verified: {IMG}\n  size={sz} sha256={h}\n  kernel={MANIFEST["kernel_release"]} (commit {MANIFEST["kernel_commit"][:12]})', flush=True)

    print('Waiting up to 8 minutes for headset in fastboot mode (Volume Down + Power)...', flush=True)
    t0 = time.time()
    seen = False
    while time.time() - t0 < 480:
        try:
            rc, out = run(['fastboot', 'devices', '-l'], 10)
            if SER in out and 'fastboot' in out:
                seen = True
                break
        except Exception:
            pass
        time.sleep(2)
    assert seen, 'headset did not appear in fastboot within 8 minutes'
    print(f'Fastboot detected after {time.time()-t0:.1f}s', flush=True)

    for key, want in (('current-slot', 'current-slot: a'), ('unlocked', 'unlocked: yes')):
        rc, out = run(['fastboot', '-s', SER, 'getvar', key], 15)
        print(f'getvar {key}: {out}', flush=True)
        assert want in out, f'{key} check failed: {out}'

    rc, out = run(['fastboot', '-s', SER, 'flash', 'boot_a', IMG], 120)
    print('flash boot_a output:\n' + out, flush=True)
    open(os.path.join(LOG_DIR, 'flash_boot_a_output.txt'), 'w', encoding='utf-8').write(out)
    assert rc == 0 and 'OKAY' in out and 'FAILED' not in out, f'flash failed rc={rc}: {out}'
    assert 'boot_b' not in out, f'flash output mentioned boot_b: {out}'

    rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
    assert 'current-slot: a' in out, out

    rc, out = run(['fastboot', '-s', SER, 'continue'], 60)
    print('fastboot continue output:\n' + out, flush=True)
    open(os.path.join(LOG_DIR, 'continue_output.txt'), 'w', encoding='utf-8').write(out)
    assert 'OKAY' in out or 'Resuming boot' in out, f'continue unexpected output: {out}'
    res['ok'] = True
finally:
    open(os.path.join(LOG_DIR, 'result.json'), 'w', encoding='utf-8').write(json.dumps(res, indent=2))

print('FLASH BOOT_A (5cbc Horizon OS 2.10 kernel) + CONTINUE OK', flush=True)
