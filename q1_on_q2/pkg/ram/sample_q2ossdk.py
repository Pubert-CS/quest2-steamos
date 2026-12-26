#!/usr/bin/env python3
# Host-side 50 Hz sampler of /dev/shm/q2ossdk -> JSON-lines trace for live button/stick verification.
import json, os, struct, sys, time

secs = float(sys.argv[1]) if len(sys.argv) > 1 else 50.0
out_path = sys.argv[2] if len(sys.argv) > 2 else '/run/q1q2/btn_trace.jsonl'
p = '/dev/shm/q2ossdk'
t0 = time.monotonic()
next_t = t0
with open('/run/q1q2/btn_trace.started', 'w') as sf:
    sf.write(str(time.time()))
with open(out_path, 'w', encoding='utf-8') as f:
    while time.monotonic() - t0 < secs:
        now = time.monotonic()
        row = None
        if os.path.exists(p):
            try:
                with open(p, 'rb') as fp:
                    d = fp.read(0x220)
                if len(d) == 0x220 and struct.unpack_from('<I', d, 0)[0] == 0x4f533251:
                    s0 = struct.unpack_from('<I', d, 8)[0]
                    hp_valid, hp_st = struct.unpack_from('<II', d, 0x30)
                    row = [round((now - t0) * 1000.0, 1), s0, hp_valid, hp_st]
                    for off in (0xa0, 0x140):
                        ident = struct.unpack_from('<Q', d, off)[0]
                        conn, btn = struct.unpack_from('<II', d, off + 8)
                        tg, gr, sx, sy, batt = struct.unpack_from('<5f', d, off + 0x10)
                        typ, hand, tp = struct.unpack_from('<III', d, off + 0x24)
                        cst = struct.unpack_from('<I', d, off + 0x34)[0]
                        row += [ident, conn, btn, round(tg, 3), round(gr, 3), round(sx, 3), round(sy, 3),
                                tp, cst, typ, hand]
            except Exception:
                row = None
        if row is not None:
            f.write(json.dumps(row) + '\n')
            f.flush()
        next_t += 0.02
        dt = next_t - time.monotonic()
        if dt > 0:
            time.sleep(dt)
        elif dt < -0.5:
            next_t = time.monotonic()
