import capstone, struct, re, sys,io
from elftools.elf.elffile import ELFFile
b=open('tracker.elf','rb').read()
e=ELFFile(io.BytesIO(b))
cs=capstone.Cs(capstone.CS_ARCH_ARM64,capstone.CS_MODE_ARM)
cs.skipdata=True
sec=e.get_section_by_name('.text')
a=sec['sh_addr']; end=a+sec['sh_size'];d=a-sec['sh_offset']
rel={v['r_offset']:v['r_addend'] for v in e.get_section_by_name('.rela.dyn').iter_relocations()}
ds=e.get_section_by_name('.dynsym')
plt={0x3d59f0+i*16:ds.get_symbol(v['r_info_sym']).name for i,v in enumerate(e.get_section_by_name('.rela.plt').iter_relocations())}
def dis(start,n):
 for i in cs.disasm(b[start-d:start-d+n*4],start):
    t=i.op_str
    if t.startswith('#0x') and int(t[1:],16) in plt: t=plt[int(t[1:],16)]
    print('%x'%i.address,i.mnemonic,t)
def refs(target):
 for j in range(a,end,4):
    op=struct.unpack_from('<I',b,j-d)[0]
    if (op & 0x1f000000)!=0x10000000: continue
    imm=(((op>>5)&0x7ffff)<<2)|((op>>29)&3)
    if imm>=1<<20: imm-=1<<21
    if op&0x80000000:
        page=(j&~4095)+(imm<<12)
        if page!=target&~4095: continue
        for k in range(j+4,j+56,4):
            y=struct.unpack_from('<I',b,k-d)[0]
            if (y>>5)&31!=op&31:continue
            if ((y&0xffc00000)==0x91000000 and page+((y>>10)&4095)==target) or ((y&0xffc00000)==0xf9400000 and page+8*((y>>10)&4095)==target):
                print('ref',hex(target),hex(j),hex(k))
    elif j+imm==target: print('ref',hex(target),hex(j))
def find(t):
 print('target',hex(t))
 refs(t)
 for k,x in rel.items():
    if x==t:
        print('rel',hex(k))
        refs(k)
def literal(s): find(b.index(s.encode()))
if __name__=='__main__':
 for arg in sys.argv[1:]:
    if arg.startswith('@'):find(int(arg[1:],16))
    elif ':' in arg:
        x,y=arg.split(':');dis(int(x,16),int(y))
    else:literal(arg)

