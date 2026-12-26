#!/usr/bin/env python3
# q2islandmount (desk-226) - attach this headset's own Meta partitions READ-ONLY for the island test.
#   up <dir>  : system_a, system_ext_a, vendor_a, product_a (+ persist) -> <dir>/<name>, ro (loop -r / dm --readonly,
#               mount ro,noload); the loop/dm devices are listed in /run/q2island.loops
#   down      : detaches the devices listed there (the mounts themselves live in the test's private mount namespace)
# Nothing is ever written to a stock partition.
import os, struct, subprocess, sys, tarfile, time


log_lines = []
def L(*a):
    s = " ".join(str(x) for x in a); print(s); log_lines.append(s)
def sh(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()

def find_part(names):
    d = "/dev/disk/by-partlabel"
    for n in names:
        p = os.path.join(d, n)
        if os.path.exists(p): return os.path.realpath(p)
    return None

def parse_lp(dev):
    f = open(dev, "rb")
    f.seek(4096); geo = f.read(4096)
    magic, = struct.unpack_from("<I", geo, 0)
    if magic != 0x616C4467: raise Exception("no LP geometry magic (got %#x)" % magic)
    struct_size, = struct.unpack_from("<I", geo, 4)
    meta_max, slots, lbs = struct.unpack_from("<III", geo, 4 + 4 + 32)
    f.seek(4096 + 4096 * 2)                 # primary metadata, slot 0
    hdr = f.read(256)
    hmagic, major, minor, hsize = struct.unpack_from("<IHHI", hdr, 0)
    if hmagic != 0x414C5030: raise Exception("no LP metadata magic (got %#x)" % hmagic)
    o = 4 + 2 + 2 + 4 + 32
    tables_size, = struct.unpack_from("<I", hdr, o); o += 4 + 32
    desc = []
    for i in range(4):
        desc.append(struct.unpack_from("<III", hdr, o)); o += 12
    f.seek(4096 + 4096 * 2 + hsize); tables = f.read(tables_size)
    (po, pn, ps), (eo, en, es), (go, gn, gs), (bo, bn, bs) = desc
    exts = [struct.unpack_from("<QIQI", tables, eo + i * es) for i in range(en)]
    parts = {}
    for i in range(pn):
        b = tables[po + i * ps: po + (i + 1) * ps]
        name = b[:36].split(b"\0")[0].decode()
        attrs, first, num, grp = struct.unpack_from("<IIII", b, 36)
        parts[name] = [exts[first + k] for k in range(num)]
    L("LP metadata v%d.%d, %d partitions: %s" % (major, minor, pn, " ".join(sorted(parts))))
    return parts

from pathlib import Path
import re, stat
os.environ['DM_DISABLE_UDEV']='1'
ledger=Path('/run/q2island.loops')
apex=Path('/run/q2island.apexloops')
names=('system_a','system_ext_a','vendor_a','odm_a','product_a')
def run(*args, **kw):
    p=subprocess.run(args,text=True,capture_output=True,**kw)
    if p.returncode: raise RuntimeError((args,p.stderr))
    return p.stdout.strip()

def nodes():
    return {(s/'dm/name').read_text().strip():s for s in Path('/sys/class/block').glob('dm-*')}

def release(kind,x):
    if kind=='dm' and x in ['q2ro_'+n for n in names]:
        s=nodes().get(x)
        if s is None: return
        if any((s/'holders').iterdir()) or run('dmsetup','info','-c','--noheadings','-o','open',x)!='0':
            raise RuntimeError('busy '+x)
        run('dmsetup','remove','--noudevsync',x)
    elif kind=='loop' and re.fullmatch('/dev/loop[0-9]+',x):
        b=Path('/sys/class/block')/Path(x).name/'loop/backing_file'
        if not b.exists(): return
        path=b.read_text().strip()
        if path not in [find_part(['persist']),find_part(['modem_a','modem'])] and not re.search(r'/apex/com\.android\.[\w.]+\.apex$',path):
            raise RuntimeError('unexpected loop owner '+path)
        run('losetup','-d',x)
    else: raise RuntimeError('invalid ledger entry')

def down(files=(apex,ledger)):
    failed=False
    for f in files:
        if not f.exists(): continue
        left=[]
        for line in reversed(f.read_text().splitlines()):
            if not line: continue
            kind,x=('loop',line) if f==apex else line.split(' ',1)
            for i in range(10):
                try:
                    release(kind,x)
                    L('released',x)
                    break
                except Exception as e:
                    if i==9:
                        left.append(line)
                        failed=True
                        L('release failed',x,e)
                    else: time.sleep(.4)
        if left: f.write_text('\n'.join(reversed(left))+'\n')
        else: f.unlink()
    return int(failed)

def record(kind,x):
    with ledger.open('a') as f: print(kind,x,file=f)

def mount_ro(dev,mp):
    if run('blockdev','--getro',dev)!='1': raise RuntimeError('not read-only')
    mp.mkdir(exist_ok=True)
    run('mount','-t','ext4','-o','ro,noload',dev,mp)
    if not os.statvfs(mp).f_flag & os.ST_RDONLY: raise RuntimeError('mount not ro')
    L('mounted',mp,dev,'ro,noload')

def up(base):
    if os.path.samefile('/proc/self/ns/mnt','/proc/1/ns/mnt'): raise RuntimeError('namespace')
    if down(): raise RuntimeError('stale ledger busy')
    sup=find_part(['super'])
    lp=parse_lp(sup)
    for key in names:
        name='q2ro_'+key
        if name in nodes(): release('dm',name)
        start=0
        table=[]
        for count,kind,sector,source in lp[key]:
            if kind or source or count<=0: raise RuntimeError('invalid extent')
            table.append(f'{start} {count} linear {sup} {sector}')
            start+=count
        if not table: raise RuntimeError(key)
        record('dm',name)
        run('dmsetup','create','--readonly','--noudevsync',name,input='\n'.join(table)+'\n')
        s=nodes()[name]
        dev=Path('/dev')/s.name
        ident=os.makedev(*map(int,(s/'dev').read_text().split(':')))
        if not dev.exists():
            try: os.mknod(dev,stat.S_IFBLK|0o600,ident)
            except FileExistsError: pass
        if not dev.is_block_device() or dev.stat().st_rdev!=ident: raise RuntimeError('dm identity')
        mount_ro(dev,Path(base)/key)
    dev=run('losetup','-r','-f','--show',find_part(['persist']))
    record('loop',dev)
    mount_ro(dev,Path(base)/'persist')
    return 0

if __name__=='__main__':
    if sys.argv[1:]==['apex-down']: sys.exit(down((apex,)))
    if sys.argv[1:]==['down']: sys.exit(down())
    if sys.argv[1:]==['up','/run/q2island/parts']: sys.exit(up(sys.argv[2]))
    sys.exit(2)

