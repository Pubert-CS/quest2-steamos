import os, hashlib, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
SRC = r'C:\Users\shiddypantz677\q2-steamos-setup\src_20261225_121144\quest2-steamos-main\image\src\init\init'
OUT = r'C:\Users\shiddypantz677\q2-steamos-setup\island_fix_2_10\init'
t = open(SRC, encoding='utf-8', newline='').read()
old = '  mkdir -p "$NR/var/lib/q2"\n  if [ ! -s "$NR/var/lib/q2/meta_controllers" ]; then'
assert t.count(old) == 1, f'count={t.count(old)}'
new = '''  mkdir -p "$NR/var/lib/q2"
  # Quest 2 Horizon OS 2.10 build: never run one-time VR benchmark or auto-PC-mode on island hiccup
  touch "$NR/var/lib/q2/nobench" "$NR/var/lib/q2/island_nopc"
  if [ ! -s "$NR/var/lib/q2/meta_controllers" ]; then'''
t2 = t.replace(old, new, 1)
# Preserve LF line endings
t2 = t2.replace('\r\n', '\n')
open(OUT, 'w', encoding='utf-8', newline='\n').write(t2)
b = open(OUT, 'rb').read()
print('init_2_10 written:', len(b), 'bytes, sha256=', hashlib.sha256(b).hexdigest())
