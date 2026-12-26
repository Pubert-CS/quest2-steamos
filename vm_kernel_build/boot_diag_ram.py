import os, sys, time, subprocess, json
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

SER = '1WMHHA69DN3026'
BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
IMG = open(os.path.join(BASE, 'latest_diag_boot.txt')).read().strip()

def run(a, t=120):
    r = subprocess.run(a, capture_output=True, text=True, timeout=t)
    return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()

rc, out = run(['fastboot', 'devices', '-l'], 10)
assert SER in out and 'fastboot' in out, f'not in fastboot: {out}'
rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
assert 'current-slot: a' in out, out
rc, out = run(['fastboot', '-s', SER, 'getvar', 'unlocked'], 15)
assert 'unlocked: yes' in out, out

print('Booting diag image via fastboot boot (RAM-only, no flash write)...', flush=True)
t0 = time.time()
rc, out = run(['fastboot', '-s', SER, 'boot', IMG], 120)
print(f'fastboot boot rc={rc} ({time.time()-t0:.1f}s):\n{out}', flush=True)

# Poll up to 180 s for USB serial device and Q2LOGS drive letter
ps = r'''
$ports = @(Get-PnpDevice -PresentOnly -Class Ports -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -match 'USB Serial|CDC' } | Select-Object -ExpandProperty FriendlyName)
$vols = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.FileSystemLabel -eq 'Q2LOGS' } | Select-Object -ExpandProperty DriveLetter)
@{ Ports = $ports; Q2LOGS = $vols } | ConvertTo-Json -Compress
'''
found_p = None; found_d = None
t1 = time.time()
while time.time() - t1 < 180:
    r = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True, timeout=30)
    try:
        j = json.loads(r.stdout.strip() or '{}')
        ports = j.get('Ports') or []
        if isinstance(ports, str): ports = [ports]
        vols = j.get('Q2LOGS') or []
        if isinstance(vols, str): vols = [vols]
    except Exception:
        ports, vols = [], []
    if ports and not found_p:
        print(f'[{time.time()-t0:.1f}s] USB serial ports seen: {ports}', flush=True)
    if ports and not found_p:
        for p in ports:
            import re
            m = re.search(r'\((COM\d+)\)', p)
            if m: found_p = m.group(1)
    if vols and not found_d:
        found_d = vols[0] + ':\\'
        print(f'[{time.time()-t0:.1f}s] Q2LOGS drive seen: {found_d}', flush=True)
    if found_p and found_d:
        break
    time.sleep(4)

info = {'com': found_p, 'q2logs': found_d, 'elapsed': time.time() - t0}
open(os.path.join(BASE, 'diag_usb_info.json'), 'w').write(json.dumps(info, indent=2))
print('RESULT:', json.dumps(info), flush=True)
