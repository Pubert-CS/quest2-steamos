#!/usr/bin/env python3
"""Makes image/prebuilt/q2logo.gz, the picture shown while SteamOS starts:  python tools/make_bootlogo.py [picture.png]
Without a picture it draws the headset and "SteamOS on Quest 2".  Needs Pillow and, for the text, any sans-serif .ttf (FONT)."""
import gzip, struct, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
FONT, BIG, S = 'C:/Windows/Fonts/segoeui.ttf', 900, 4   # BIG = longest side: about half the view; S = supersampling

def ours():
    im = Image.new('RGB', (900 * S, 560 * S)); d = ImageDraw.Draw(im); fg = (220, 222, 223)
    sc = lambda *v: [x * S for x in v]; f = lambda px: ImageFont.truetype(FONT, px * S)
    d.arc(sc(250, 20, 650, 320), 180, 360, fg, 14 * S)                                                      # strap
    d.rounded_rectangle(sc(230, 150, 670, 340), 70 * S, fill=(0, 0, 0), outline=fg, width=14 * S)              # visor
    for x in (290, 610): d.ellipse(sc(x - 12, 290, x + 12, 314), fill=(102, 192, 244))                       # cameras
    d.text(sc(450, 430), 'SteamOS', font=f(92), fill=fg, anchor='mm'); d.text(sc(450, 515), 'on Quest 2', font=f(40), fill=(139, 146, 154), anchor='mm')
    return im.resize((900, 560), Image.LANCZOS)

im = Image.open(sys.argv[1]).convert('RGBA') if len(sys.argv) > 1 else ours().convert('RGBA')
im = Image.alpha_composite(Image.new('RGBA', im.size, (0, 0, 0, 255)), im).convert('RGB'); im.thumbnail((BIG, BIG))
out = Path(__file__).resolve().parent.parent / 'image/prebuilt/q2logo.gz'
out.write_bytes(gzip.compress(struct.pack('<HH', *im.size) + im.tobytes(), 9, mtime=0)); print(out, im.size, out.stat().st_size, 'bytes')
