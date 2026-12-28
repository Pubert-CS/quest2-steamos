#!/usr/bin/env python3
"""Draws the power menu's pictures (panel, tile highlight, centre dot) and puts them into q2vrdash in image/src/init/init.
Steam's colours: page 171d25, tiles 23262e, text dcdedf, white focus.  Needs Pillow and any sans-serif .ttf:  python tools/make_powermenu.py [font.ttf]"""
import base64, io, re, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
W, H, TW, TH, TX, TY, S = 1580, 480, 340, 300, (50, 430, 810, 1190), 130, 4      # must match PANEL/TILES in q2vrdash; S = supersampling
FONT = sys.argv[1] if len(sys.argv) > 1 else 'C:/Windows/Fonts/segoeui.ttf'

def pic(w, h, draw, colors):
    im = Image.new('RGBA', (w * S, h * S)); draw(ImageDraw.Draw(im))
    im = im.resize((w, h), Image.LANCZOS).quantize(colors, method=Image.Quantize.FASTOCTREE)
    b = io.BytesIO(); im.save(b, 'PNG', optimize=True); return base64.b64encode(b.getvalue()).decode()
def sc(*v): return [x * S for x in v]
def panel(d):
    f = lambda px: ImageFont.truetype(FONT, px * S); fg = (220, 222, 223, 255); w = 9 * S
    d.rounded_rectangle(sc(0, 0, W - 1, H - 1), 8 * S, fill=(23, 29, 37, 250))
    d.text(sc(W / 2, 66), 'Power', font=f(52), fill=fg, anchor='mm')
    for x, name in zip(TX, ('SteamVR menu', 'Shut down', 'Restart', 'Cancel')):
        d.rounded_rectangle(sc(x, TY, x + TW, TY + TH), 6 * S, fill=(35, 38, 46, 255))
        cx, cy, r = x + TW / 2, TY + 115, 48; box = sc(cx - r, cy - r, cx + r, cy + r)
        if name == 'SteamVR menu':
            for dx in (-46, 6):
                for dy in (-46, 6): d.rounded_rectangle(sc(cx + dx, cy + dy, cx + dx + 40, cy + dy + 40), 8 * S, outline=fg, width=w)
        elif name == 'Shut down': d.arc(box, -55, 235, fg, w); d.line(sc(cx, cy - r - 10, cx, cy - 4), fg, w)
        elif name == 'Restart':
            d.arc(box, -20, 285, fg, w); ax, ay = cx + 13, cy - r + 6
            d.polygon(sc(ax - 4, ay - 26, ax + 30, ay - 2, ax - 6, ay + 22), fg)
        else: d.line(sc(cx - 36, cy - 36, cx + 36, cy + 36), fg, w); d.line(sc(cx - 36, cy + 36, cx + 36, cy - 36), fg, w)
        d.text(sc(cx, TY + 235), name, font=f(44), fill=fg, anchor='mm')
def ask(d):
    f = lambda px: ImageFont.truetype(FONT, px * S); fg = (220, 222, 223, 255)
    d.rounded_rectangle(sc(0, 0, W - 1, H - 1), 8 * S, fill=(23, 29, 37, 250))
    d.text(sc(W / 2, 66), 'Connect to SteamVR on your PC?', font=f(52), fill=fg, anchor='mm')
    for x, name in zip(TX[1:3], ('Connect', 'Not now')):
        d.rounded_rectangle(sc(x, TY, x + TW, TY + TH), 6 * S, fill=(35, 38, 46, 255)); cx, cy, w = x + TW / 2, TY + 115, 9 * S
        if name == 'Connect':     # a monitor
            d.rounded_rectangle(sc(cx - 60, cy - 46, cx + 60, cy + 26), 8 * S, outline=fg, width=w)
            d.line(sc(cx, cy + 26, cx, cy + 48), fg, w); d.line(sc(cx - 32, cy + 48, cx + 32, cy + 48), fg, w)
        else: d.line(sc(cx - 36, cy - 36, cx + 36, cy + 36), fg, w); d.line(sc(cx - 36, cy + 36, cx + 36, cy - 36), fg, w)
        d.text(sc(cx, TY + 235), name, font=f(44), fill=fg, anchor='mm')
pics = {'ASK_PNG': pic(W, H, ask, 32), 'PANEL_PNG': pic(W, H, panel, 32),
        'TILE_PNG': pic(TW, TH, lambda d: d.rounded_rectangle(sc(0, 0, TW - 1, TH - 1), 6 * S, fill=(255, 255, 255, 50), outline=(255, 255, 255, 255), width=6 * S), 16),
        'DOT_PNG': pic(64, 64, lambda d: (d.ellipse(sc(2, 2, 61, 61), fill=(0, 0, 0, 150)), d.ellipse(sc(10, 10, 53, 53), fill=(255, 255, 255, 255))), 16)}
p = Path(__file__).resolve().parent.parent / 'image/src/init/init'; s = p.read_text(encoding='utf-8')
for k, v in pics.items():
    s, n = re.subn(r"(?m)^%s = '[^']*'" % k, "%s = '%s'" % (k, v), s); assert n == 1, k + ' not found in init'
    print(k, len(v), 'bytes')
p.write_text(s, encoding='utf-8', newline='\n')
