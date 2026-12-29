#!/usr/bin/env python3
"""Makes image/prebuilt/q2logo.gz, what is shown while SteamOS starts:  python tools/make_bootlogo.py [picture]
A GIF or WebP that moves is played over and over; anything else Pillow can read stands still.  See-through parts are black.
Without a picture it takes image/prebuilt/q2logo.gif.  Every frame gets the time of the first one.  Needs Pillow.
The format is described in image/src/bootlogo/q2logo.c."""
import gzip, re, struct, sys
from pathlib import Path
from PIL import Image, ImageChops, ImageFilter, ImageSequence
BIG, SOFT = 900, 0.7   # longest side in pixels (about half the view); how much hard edges are softened (0 = not at all)

def pack(src):
    im = Image.open(src); fr = []
    for f in ImageSequence.Iterator(im):
        f = f.convert('RGBA'); f = Image.alpha_composite(Image.new('RGBA', f.size, (0, 0, 0, 255)), f).convert('RGB'); f.thumbnail((BIG, BIG))
        fr.append(f.filter(ImageFilter.GaussianBlur(SOFT)) if SOFT else f)
    w, h = fr[0].size; out = []; n = len(fr) if len(fr) > 1 else 0
    for a, b in zip(fr, fr[1:] + fr[:1]) if n else ():
        r, g, bl = ImageChops.difference(a, b).split(); d = ImageChops.lighter(ImageChops.lighter(r, g), bl).tobytes(); px = b.tobytes()
        for y in range(h):
            for m in re.finditer(rb'[^\0]+(?:\0{1,2}[^\0]+)*', d[y * w:y * w + w]):
                at = y * w + m.start(); c = m.end() - m.start(); out += struct.pack('<II', at, c), px[at * 3:(at + c) * 3]
        out.append(bytes(8))
    out = b''.join(out); im.seek(0); ms = int(im.info.get('duration') or 100) if n else 0
    return struct.pack('<4HI', w, h, n, ms, len(out)) + fr[0].tobytes() + out, (w, h), len(fr), ms

if __name__ == '__main__':
    P = Path(__file__).resolve().parent.parent / 'image/prebuilt'; raw, size, n, ms = pack(sys.argv[1] if len(sys.argv) > 1 else P / 'q2logo.gif')
    (P / 'q2logo.gz').write_bytes(gzip.compress(raw, 9, mtime=0)); print(size, n, 'frames', ms, 'ms each,', len(raw), 'bytes in memory,', (P / 'q2logo.gz').stat().st_size, 'in the image')
