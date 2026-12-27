#!/usr/bin/env python3
"""Runs q2charge, built for this machine, on made-up /proc, /sys and /dev (Linux): what is on the screen when, tap and hold.
    test_q2charge.py [picture.ppm]   also saves the battery picture as the left eye sees it"""
import os, struct, subprocess, sys, tempfile, time
from pathlib import Path
R = Path(__file__).resolve().parent.parent
W, H = 1920, 3664; EH = H // 2
tmp = Path(tempfile.mkdtemp()); exe = tmp / 'q2charge'
subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-result', '-Wno-format-truncation', '-o', exe, R / 'image/src/charge/q2charge.c'], check=True)
def put(p, v): f = tmp / p; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(str(v))
put('proc/bus/input/devices', 'N: Name="gpio-keys"\nH: Handlers=event1 \n\nN: Name="qpnp_pon"\nP: x\nH: Handlers=kbd event7 \nB: KEY=1\n\nN: Name="z"\nH: Handlers=event2\n')
bl = tmp / 'sys/class/backlight/panel0/brightness'
put('sys/class/backlight/panel0/brightness', 120); put('sys/class/backlight/panel0/max_brightness', 255)
gauge = 'sys/class/power_supply/bq27z561-0/capacity'; put(gauge, 64)
os.makedirs(tmp / 'dev/input'); os.mkfifo(tmp / 'dev/input/event7')
with open(tmp / 'dev/mem', 'wb') as f: f.truncate(W * H * 4)
key = os.open(tmp / 'dev/input/event7', os.O_RDWR)
press = lambda v: os.write(key, struct.pack('=qqHHi', 0, 0, 1, 116, v) + struct.pack('=qqHHi', 0, 0, 0, 0, 0))
lit = lambda: int((bl.read_text().split() or [0])[0])   # a plain file keeps the rest of a longer old value
def picture():
    with open(tmp / 'dev/mem', 'rb') as f: d = memoryview(f.read()).cast('I')
    eye = lambda e: [[d[(e * EH + EH - 1 - x) * W + y] & 0xffffff for x in range(EH)] for y in range(W)]     # -r 270, as the panels sit
    return eye(0), eye(1)
flag = tmp / 'flag'
p = subprocess.Popen([exe, flag, '270'], env=dict(os.environ, Q2CHARGE_ROOT=str(tmp)))
try:
    t0 = time.monotonic(); time.sleep(1.5)
    a, b = picture(); assert lit() == 120 and a == b
    used = [(x, y) for y, l in enumerate(a) for x, c in enumerate(l) if c]
    xs, ys = [x for x, _ in used], [y for _, y in used]
    assert abs(min(xs) + max(xs) - EH) < 60 and abs(min(ys) + max(ys) - W) < 80, 'not in the middle'
    row = a[W // 2 - 60]; x0 = EH // 2 - 170; assert all(row[x0:x0 + 200]) and not any(row[EH // 2 + 60:EH // 2 + 160]), 'filled to 64 %'
    if len(sys.argv) > 1: open(sys.argv[1], 'wb').write(b'P6 480 420 255\n' + b''.join(c.to_bytes(3, 'big') for l in a[W // 2 - 200:W // 2 + 220] for c in l[EH // 2 - 240:EH // 2 + 240]))
    time.sleep(max(0, t0 + 4.3 - time.monotonic())); assert lit() == 120
    time.sleep(1.7); assert lit() == 0, 'dark again after 5 s'
    bl.write_text('77'); time.sleep(1.3); assert lit() == 0
    put(gauge, 7); press(1); time.sleep(.2); press(0); time.sleep(.6)
    assert lit() == 120 and not flag.exists() and p.poll() is None, 'a tap only shows the battery'
    a, _ = picture(); assert any(0xff3020 in l for l in a), 'red when nearly empty'
    time.sleep(5.2); assert lit() == 0
    press(1); time.sleep(1.1); assert lit() == 120 and not flag.exists(); press(0); time.sleep(.8); assert not flag.exists() and p.poll() is None
    press(1); assert p.wait(3) == 0 and flag.exists() and lit() == 120, 'held: boots'
    a, _ = picture(); assert not any(map(any, a))
finally: p.kill()
print('ok: q2charge')
