import sys
from pathlib import Path
prefix,rest=Path('aidl.py').read_text().split('rel={',1)
exec(prefix.replace("tracker.elf",sys.argv.pop(1)+'.elf'))
ds=e.get_section_by_name('.dynsym')
rel={}
s=e.get_section_by_name('.rela.dyn').data()
def sleb():
    global p
    x=i=0
    while True:
        c=s[p];p+=1
        x|=(c&127)<<i;i+=7
        if c<128:return x-(1<<i) if c&64 else x
if s[:4]==b'APS2':
    p=4;n=sleb();off=sleb();ad=0
    while n:
        sz=sleb();g=sleb();n-=sz
        if g&2:delta=sleb()
        if g&1:info=sleb()
        if g&8 and g&4:dad=sleb()
        for _ in range(sz):
            off+=delta if g&2 else sleb()
            if not g&1:info=sleb()
            if g&8: ad+=dad if g&4 else sleb()
            else:ad=0
            rel[off]=ds.get_symbol(info>>32).name if info>>32 else ad
else:
    for r in e.get_section_by_name('.rela.dyn').iter_relocations():
        rel[r['r_offset']]=ds.get_symbol(r['r_info_sym']).name if r['r_info_sym'] else r['r_addend']
sec2=e.get_section_by_name('.data.rel.ro')
dat=sec2.data()
for z in range(0,sec2['sh_size']-7,8):
    x=struct.unpack_from('<Q',dat,z)[0]
    if x:rel.setdefault(sec2['sh_addr']+z,x)
def vt(addr,n):
    for k in range(addr,addr+n*8,8):
        x=rel.get(k,0)
        print(hex(k),hex(k-addr),hex(x) if type(x)==int else x[:115])
pltbase=e.get_section_by_name('.plt')['sh_addr']+32
exec(('plt={'+rest.split('plt={',1)[1]).split("if __name__")[0].replace('0x3d59f0','pltbase'))
for arg in sys.argv[1:]:
    if arg.startswith('='):exec(arg[1:])
    elif arg.startswith('@'):find(int(arg[1:],16))
    elif ':' in arg:
        x,y=arg.split(':');dis(int(x,16),int(y))
    else:literal(arg)
